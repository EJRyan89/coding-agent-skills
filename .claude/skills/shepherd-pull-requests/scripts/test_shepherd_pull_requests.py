from __future__ import annotations

import contextlib
import dataclasses
import importlib
import io
import itertools
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "skills" / "ejryan89-skill-core" / "scripts"))
# The validation runner's pool, whose own reports the log tests judge, and the repository root its imports need.
sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tests" / "validation"))
# The git fixture template the repository-skill and tools suites share.
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tests" / "tools"))

import premerge_review
import shepherd_pull_requests as shepherd
import whole_number
from fixture_template import FixtureTemplate, repository_shape
from git_client import GitClient, GitError, GitResult, subcommand, subprocess_runner
from git_worktrees import list_worktrees
from github_client import Backoff, CommandResult, GitHubClient, GitHubError
from review_records import RecordError
from test_pattern_shapes import assert_known_shapes, assert_matched_alike, short_texts
from tree_removal import remove_tree

# Imported by name, since mypy checks this folder from inside it, where the deployer the pool imports does not resolve;
# the runner, whose report the script reads, likewise.
job_pool = importlib.import_module("job_pool")
run_validation = importlib.import_module("tests.run_validation")

GIT_CONFIG: Mapping[str, str] = MappingProxyType({"init.defaultBranch": "main"})
REPOSITORY = "owner/repo"
REMOTE_URL = "https://github.com/owner/repo"
HEAD = "a" * 40
OTHER = "b" * 40
RUN = 7001
# The title-and-body workflow's run and its one job, which every fixture head carries beside Validation's run.
TEXT_RUN = 8001
TEXT_JOB = 8101
TEXT_CHECK = "Pull request title and body"
RULE = "=" * 70
DASHES = "-" * 70
PREFIX = "Windows shard 1/4, Python 3.11\tUNKNOWN STEP\t2026-10-16T05:51:51.7718573Z "
VALIDATION_STEP = "Run repository validation"
# No waits between retries, so a read that fails transiently fails at once.
NO_WAIT = Backoff(base=0.0, transient_base=0.0)
# The fields gh 2.102.0 lists for each command's --json, written out here rather than read from the script, so a
# field the script misspells is refused as gh refuses it.
GH_JSON_FIELDS: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "pr list": frozenset(
            [
                "additions",
                "assignees",
                "author",
                "autoMergeRequest",
                "baseRefName",
                "baseRefOid",
                "body",
                "changedFiles",
                "closed",
                "closedAt",
                "closingIssuesReferences",
                "comments",
                "commits",
                "createdAt",
                "deletions",
                "files",
                "fullDatabaseId",
                "headRefName",
                "headRefOid",
                "headRepository",
                "headRepositoryOwner",
                "id",
                "isCrossRepository",
                "isDraft",
                "labels",
                "latestReviews",
                "maintainerCanModify",
                "mergeCommit",
                "mergeStateStatus",
                "mergeable",
                "mergedAt",
                "mergedBy",
                "milestone",
                "number",
                "potentialMergeCommit",
                "projectCards",
                "projectItems",
                "reactionGroups",
                "reviewDecision",
                "reviewRequests",
                "reviews",
                "state",
                "statusCheckRollup",
                "title",
                "updatedAt",
                "url",
            ]
        ),
        "run list": frozenset(
            [
                "attempt",
                "conclusion",
                "createdAt",
                "databaseId",
                "displayTitle",
                "event",
                "headBranch",
                "headSha",
                "name",
                "number",
                "startedAt",
                "status",
                "updatedAt",
                "url",
                "workflowDatabaseId",
                "workflowName",
            ]
        ),
        "run view": frozenset(
            [
                "attempt",
                "conclusion",
                "createdAt",
                "databaseId",
                "displayTitle",
                "event",
                "headBranch",
                "headSha",
                "jobs",
                "name",
                "number",
                "startedAt",
                "status",
                "updatedAt",
                "url",
                "workflowDatabaseId",
                "workflowName",
            ]
        ),
    }
)
# A branch name and a step name holding a C1 control and a line separator, which GitHub returns as they are, and
# what each line prints for them.
ODD_BRANCH = "fix/odd\x85name\u2028here"
FLAT_BRANCH = "fix/odd name here"
ODD_STEP = "Run\x85repository\u2028validation"
# A folder's name holding line separators that would start a fact line of its own, and what each line prints for it:
# flat_text's form, each run of whitespace one space.
ODD_FOLDER = "odd\u2028 \u2028MERGED #1 worktree"
FLAT_FOLDER = "odd MERGED #1 worktree"


def check_run(name: str, run: int = RUN, **fields: str) -> dict[str, Any]:
    """A check run as gh lists it in a rollup, every member present: a Validation leg in progress unless `fields`
    says otherwise."""
    return {
        "__typename": "CheckRun",
        "name": name,
        "workflowName": "Validation",
        "status": "IN_PROGRESS",
        "conclusion": "",
        "startedAt": "2026-10-16T05:00:00Z",
        "detailsUrl": f"https://github.com/{REPOSITORY}/actions/runs/{run}/job/9",
        **fields,
    }


# A head's checks as `gh pr list --json number,statusCheckRollup` listed them for an open pull request of this
# repository on 2026-11-02 (gh 2.102.0), with the repository written owner/repo and only some of the legs kept: a
# Validation run that failed, a newer one running, the CodeQL and Mutation workflows' jobs, and the check code
# scanning's app adds, which no workflow reports, so gh lists it with an empty workflowName and its own URL.
RECORDED_ROLLUP: tuple[Mapping[str, str], ...] = tuple(
    MappingProxyType(entry)
    for entry in (
        {
            "__typename": "CheckRun",
            "completedAt": "0001-01-01T00:00:00Z",
            "conclusion": "",
            "detailsUrl": "https://github.com/owner/repo/actions/runs/41539269343/job/125598963406",
            "name": "Windows shard 1/6, Python 3.11",
            "startedAt": "2026-11-02T22:40:43Z",
            "status": "IN_PROGRESS",
            "workflowName": "Validation",
        },
        {
            "__typename": "CheckRun",
            "completedAt": "2026-11-02T22:26:47Z",
            "conclusion": "SUCCESS",
            "detailsUrl": "https://github.com/owner/repo/actions/runs/41537251904/job/125592126808",
            "name": "Analyze (actions)",
            "startedAt": "2026-11-02T22:26:18Z",
            "status": "COMPLETED",
            "workflowName": "CodeQL",
        },
        {
            "__typename": "CheckRun",
            "completedAt": "2026-11-02T22:31:35Z",
            "conclusion": "SUCCESS",
            "detailsUrl": "https://github.com/owner/repo/actions/runs/41537256370/job/125592698147",
            "name": "Mutation gate mutants",
            "startedAt": "2026-11-02T22:27:29Z",
            "status": "COMPLETED",
            "workflowName": "Mutation",
        },
        {
            "__typename": "CheckRun",
            "completedAt": "2026-11-02T22:34:45Z",
            "conclusion": "FAILURE",
            "detailsUrl": "https://github.com/owner/repo/actions/runs/41537256430/job/125592138924",
            "name": "Windows shard 2/6, Python 3.11",
            "startedAt": "2026-11-02T22:26:58Z",
            "status": "COMPLETED",
            "workflowName": "Validation",
        },
        {
            "__typename": "CheckRun",
            "completedAt": "0001-01-01T00:00:00Z",
            "conclusion": "",
            "detailsUrl": "https://github.com/owner/repo/actions/runs/41539269343/job/125598963205",
            "name": "Linux shard 2/2, Python 3.11",
            "startedAt": "2026-11-02T22:40:43Z",
            "status": "IN_PROGRESS",
            "workflowName": "Validation",
        },
        {
            "__typename": "CheckRun",
            "completedAt": "2026-11-02T22:40:50Z",
            "conclusion": "SUCCESS",
            "detailsUrl": "https://github.com/owner/repo/actions/runs/41539269343/job/125598962863",
            "name": "Known-failure issues",
            "startedAt": "2026-11-02T22:40:43Z",
            "status": "COMPLETED",
            "workflowName": "Validation",
        },
        {
            "__typename": "CheckRun",
            "completedAt": "2026-11-02T22:35:01Z",
            "conclusion": "FAILURE",
            "detailsUrl": "https://github.com/owner/repo/actions/runs/41537256430/job/125596181735",
            "name": "Validation",
            "startedAt": "2026-11-02T22:34:48Z",
            "status": "COMPLETED",
            "workflowName": "Validation",
        },
        {
            "__typename": "CheckRun",
            "completedAt": "2026-11-02T22:26:42Z",
            "conclusion": "SUCCESS",
            "detailsUrl": "https://github.com/owner/repo/runs/125592303498",
            "name": "CodeQL",
            "startedAt": "2026-11-02T22:26:38Z",
            "status": "COMPLETED",
            "workflowName": "",
        },
    )
)
# The recorded check no workflow reports, which every head of this repository carries.
CODE_SCANNING = RECORDED_ROLLUP[-1]


def text_check(state: str = "SUCCESS", run: int = TEXT_RUN, job: int = TEXT_JOB) -> dict[str, Any]:
    """The title-and-body workflow's one check run in a rollup, as gh lists it: running while PENDING."""
    finished = {} if state == "PENDING" else {"status": "COMPLETED", "conclusion": state}
    url = f"https://github.com/{REPOSITORY}/actions/runs/{run}/job/{job}"
    return check_run(TEXT_CHECK, run, workflowName=TEXT_CHECK, detailsUrl=url, **finished)


def rollup(state: str = "SUCCESS", run: int = RUN, text: str = "SUCCESS") -> list[dict[str, Any]]:
    """A head's checks: the legs, and the required check once they finished; PENDING has the legs running alone.
    Each holds code scanning's check, as every recorded head does, and the title-and-body check in `text`'s state,
    unless that is MISSING."""
    scanning = dict(CODE_SCANNING)
    texts = [] if text == "MISSING" else [text_check(text)]
    if state == "PENDING":
        return [check_run("Validation on Linux", run), scanning, *texts]
    if state == "MISSING":
        analyze = check_run("Analyze (python)", run, workflowName="CodeQL", status="COMPLETED", conclusion="SUCCESS")
        return [analyze, scanning, *texts]
    required = check_run("Validation", run, status="COMPLETED", conclusion=state, startedAt="2026-10-16T06:00:00Z")
    return [
        check_run("Validation on Linux", run, status="COMPLETED", conclusion="SUCCESS"),
        required,
        scanning,
        *texts,
    ]


def pull(
    number: int,
    *,
    state: str = "SUCCESS",
    merge: str = "CLEAN",
    armed: bool = True,
    draft: bool = False,
    files: Sequence[str] = ("docs/a.md",),
    head: str = HEAD,
    run: int = RUN,
    cross: bool = False,
    branch: str | None = None,
    base: str = "main",
    text: str = "SUCCESS",
    renamed: Sequence[str] = (),
) -> dict[str, Any]:
    return {
        "number": number,
        "headRefName": branch or f"fix/topic-{number}",
        "headRefOid": head,
        "isCrossRepository": cross,
        "isDraft": draft,
        "mergeStateStatus": merge,
        "autoMergeRequest": {"mergeMethod": "SQUASH"} if armed else None,
        # gh's listing holds a pull request's first 100 files, each by the path its change leaves, and the kind of
        # its change; changedFiles counts them all.
        "files": [{"path": path, "changeType": "RENAMED" if path in renamed else "MODIFIED"} for path in files[:100]],
        "changedFiles": len(files),
        "statusCheckRollup": rollup(state, run, text),
        "body": "",
        "baseRefName": base,
    }


def job(name: str, conclusion: str, failed_step: str | None = VALIDATION_STEP, number: int = 1) -> dict[str, Any]:
    steps = [{"name": "Check out source", "conclusion": "success"}]
    if failed_step:
        steps.append({"name": failed_step, "conclusion": "failure"})
    return {"name": name, "conclusion": conclusion, "databaseId": number, "steps": steps}


def run_view(
    jobs: Sequence[dict[str, Any]], *, head: str = HEAD, attempt: int = 1, conclusion: str = "failure"
) -> dict[str, Any]:
    required = {"name": "Validation", "conclusion": "failure", "databaseId": 99, "steps": []}
    return {
        "headSha": head,
        "attempt": attempt,
        "conclusion": conclusion,
        "status": "completed",
        "jobs": [*jobs, required],
    }


def failed_log(*blocks: tuple[str, Sequence[str]], extra: Sequence[str] = ()) -> str:
    """A leg's --log-failed output: the runner's FAILED blocks and its closing line, each with GitHub's prefixes."""
    lines = ["ok    0.3s tests/tools/test_checkout.py", *extra]
    for label, body in blocks:
        lines += ["", RULE, f"FAILED {label}", DASHES, *body]
    lines += [
        "",
        "Shard 1/4: 25 policy checks and 146 suite jobs in 228s: validation FAILED (1 suite jobs failed).",
        "##[error]Process completed with exit code 1.",
    ]
    return "\n".join(PREFIX + line for line in lines) + "\n"


MYPY_BLOCK = (
    "static type check (mypy skills/review-insights/scripts)",
    [
        "Command failed with exit code 1: mypy.EXE --config-file pyproject.toml .",
        'test_review_guidance.py:298: error: Argument 2 has incompatible type "object"  [arg-type]',
        "",
        "Found 1 error in 1 file (checked 8 source files)",
    ],
)
SILENT_BLOCK = (
    "skills/update-coding-agent-skills/scripts/test_update.sh",
    ["Command failed with exit code 4: bash.exe -c set -euo pipefail; bash test_update.sh", "", ""],
)
TERMINATED_BLOCK = (
    "tests/deployer/test_agents.py [shard 2/3]",
    [
        "Ended before its first line of output on each of 2 attempts, a termination rather than a failed check:",
        "  python.exe was ended with status 0xC0000142 before its first line of output: python.exe -B test_agents.py",
    ],
)
GALLERY_BLOCK = (
    "tests/validation/test_toolchain.py",
    ["Command failed with exit code 1: python -B test_toolchain.py", "Unable to resolve package source 'x'."],
)

SUITE_COMMAND = ["python.exe", "-B", "tests/x.py"]
# A termination whose command names a package gallery, as a suite that installs from one would.
ENDING_NAMING_A_SERVICE = (
    "pwsh.exe was ended with status 0xC0000142 before its first line of output: pwsh.exe -File install.ps1 "
    "-Source powershellgallery.com"
)


def ended() -> None:
    raise job_pool.Terminated("0xC0000142", SUITE_COMMAND)


def failed() -> None:
    raise AssertionError(f"Command failed with exit code 1: {' '.join(SUITE_COMMAND)}\nE   assert 1 == 2\n\n1 failed")


def exited_silently() -> None:
    raise AssertionError(f"Command failed with exit code 4: {' '.join(SUITE_COMMAND)}\n\n")


def pool_report(*attempts: Callable[[], None]) -> str:
    """The report the validation runner's own pool gives a suite whose attempts run in turn, one per start."""
    remaining = iter(attempts)
    suite = job_pool.Job("tests/x.py", "tests/x.py", 1, lambda: next(remaining)())
    with contextlib.redirect_stdout(io.StringIO()):
        failures = job_pool.run_jobs([suite], verbose=False, workers=1).failures
    return str(failures[0].report)


class StubGh:
    """gh as the tick calls it: the open and merged listings, each run, the runs on a head, each job's failed log,
    the writes, and, from `checkout`'s real commits, the comparisons and trees the pre-merge review reads."""

    def __init__(
        self,
        pulls: Sequence[dict[str, Any]] = (),
        *,
        runs: Mapping[int, dict[str, Any]] | None = None,
        logs: Mapping[int, str] | None = None,
        merged: Sequence[dict[str, Any]] = (),
        failing: Sequence[str] = (),
        pages: Mapping[int, Any] | None = None,
        moved: Mapping[int, Any] | None = None,
    ) -> None:
        self.pulls = list(pulls)
        # Each pull request's files as GitHub's files endpoint lists them, every page: a list of paths, or the raw
        # value --slurp prints for a shape the shepherd must refuse.
        self.pages = dict(pages or {})
        # The head a pull request's own endpoint answers when a push landed after the listing, or the raw answer it
        # gives in a shape the shepherd must refuse.
        self.moved = dict(moved or {})
        self.runs = dict(runs or {})
        self.logs = dict(logs or {})
        self.merged = list(merged)
        self.failing = tuple(failing)
        self.calls: list[list[str]] = []
        self.requested: dict[str, set[str]] = {}
        # The checkout whose commits GitHub's comparisons and trees are read from, and gh's stderr when every
        # comparison fails instead.
        self.checkout: Path | None = None
        self.compare_failure: str | None = None

    def __call__(self, command: Sequence[str]) -> CommandResult:
        self.calls.append(list(command))
        arguments = list(command[1:])
        verb = " ".join(arguments[:2])
        if verb in self.failing:
            return CommandResult(1, "", f"{verb} refused (HTTP 422)")
        if "--json" in arguments:
            fields = arguments[arguments.index("--json") + 1].split(",")
            unknown = [name for name in fields if name not in GH_JSON_FIELDS.get(verb, frozenset())]
            if unknown:
                return CommandResult(1, "", f'Unknown JSON field: "{unknown[0]}"')
            self.requested.setdefault(verb, set()).update(fields)
        if verb == "pr list":
            state = arguments[arguments.index("--state") + 1]
            return CommandResult(0, json.dumps(limited(arguments, self.pulls if state == "open" else self.merged)), "")
        if verb == "run list":
            self.check_run_list(arguments)
            commit = arguments[arguments.index("--commit") + 1]
            fields = arguments[arguments.index("--json") + 1].split(",")
            listed = [
                {key: {"databaseId": number, "attempt": run.get("attempt", 1)}[key] for key in fields}
                for number, run in self.runs.items()
                if run["headSha"] == commit
            ]
            return CommandResult(
                0, json.dumps(limited(arguments, sorted(listed, key=lambda run: -run["databaseId"]))), ""
            )
        if verb == "run view" and "--log-failed" in arguments:
            return CommandResult(0, self.logs[int(arguments[arguments.index("--job") + 1])], "")
        if verb == "run view":
            return CommandResult(0, json.dumps(self.runs[int(arguments[2])]), "")
        if verb in ("pr merge", "pr update-branch", "run rerun"):
            return CommandResult(0, "", "")
        if arguments[:3] == ["api", "--paginate", "--slurp"]:
            match = re.fullmatch(rf"repos/{REPOSITORY}/pulls/(\d+)/files\?per_page=100", arguments[3])
            if match is None or len(arguments) != 4:
                raise AssertionError(f"unexpected gh api call: {command}")
            listed = self.pages[int(match.group(1))]
            # A page's file is its path, or GitHub's entry for it whole, as for a renamed file.
            if not isinstance(listed, list) or not all(isinstance(path, (str, dict)) for path in listed):
                return CommandResult(0, json.dumps(listed), "")
            entries: list[str | dict[str, Any]] = [*listed]
            files = [{"filename": path, "status": "modified"} if isinstance(path, str) else path for path in entries]
            slurped = [files[start : start + 100] for start in range(0, len(files), 100)]
            return CommandResult(0, json.dumps(slurped), "")
        if verb.startswith((f"api repos/{REPOSITORY}/compare/", f"api repos/{REPOSITORY}/git/trees/")):
            return self.commits(arguments[1:])
        if verb.startswith("api repos/"):
            match = re.fullmatch(rf"repos/{REPOSITORY}/pulls/(\d+)", arguments[1])
            if match is None or len(arguments) != 2:
                raise AssertionError(f"unexpected gh api call: {command}")
            number = int(match.group(1))
            listed_head = next(item["headRefOid"] for item in self.pulls if item["number"] == number)
            answer = self.moved.get(number, listed_head)
            return CommandResult(0, json.dumps({"head": {"sha": answer}} if isinstance(answer, str) else answer), "")
        raise AssertionError(f"unexpected gh call: {command}")

    def commits(self, arguments: Sequence[str]) -> CommandResult:
        """GitHub's comparison of two commits, or a commit's recursive tree, read from the checkout; a commit it does
        not hold is GitHub's 404."""
        if self.checkout is None or len(arguments) != 1:
            raise AssertionError(f"unexpected gh api call: {arguments}")
        compare = re.fullmatch(rf"repos/{REPOSITORY}/compare/(\w+)\.\.\.(\w+)(?:\?per_page=1)?", arguments[0])
        tree = re.fullmatch(rf"repos/{REPOSITORY}/git/trees/(\w+)\?recursive=1", arguments[0])
        if compare is not None and self.compare_failure is not None:
            return CommandResult(1, "", self.compare_failure)
        found: dict[str, Any]
        try:
            if compare is not None:
                base, head = compare.groups()
                found = {
                    "merge_base_commit": {"sha": git("merge-base", base, head, directory=self.checkout)},
                    "files": compared(self.checkout, base, head),
                }
            elif tree is not None:
                listed = git("ls-tree", "-r", "--full-tree", tree.group(1), directory=self.checkout)
                entries = [line.split("\t", 1) for line in listed.splitlines()]
                found = {
                    "tree": [{"path": path, "mode": meta.split()[0]} for meta, path in entries],
                    "truncated": False,
                }
            else:
                raise AssertionError(f"unexpected gh api call: {arguments}")
        except subprocess.CalledProcessError:
            return CommandResult(1, "", "gh: Not Found (HTTP 404)")
        return CommandResult(0, json.dumps(found), "")

    @staticmethod
    def check_run_list(arguments: Sequence[str]) -> None:
        """The runs on a head are the required check's workflow's pull request runs, as gh filters them."""
        for option, value in (("--workflow", "Validation"), ("--event", "pull_request"), ("--repo", REPOSITORY)):
            if arguments[arguments.index(option) + 1] != value:
                raise AssertionError(f"gh run list without {option} {value}: {arguments}")

    def writes(self) -> list[list[str]]:
        return [call[1:] for call in self.calls if " ".join(call[1:3]) in ("pr merge", "pr update-branch", "run rerun")]


def compared(checkout: Path, base: str, head: str) -> list[dict[str, str]]:
    """The files GitHub's comparison of `base...head` lists, each with the blob it leaves, read from the checkout."""
    files = []
    for line in git("diff", "--raw", "--no-abbrev", "-M", f"{base}...{head}", directory=checkout).splitlines():
        meta, *paths = line.split("\t")
        _, _, old, new, status = meta.split(" ")
        kind = {"A": "added", "D": "removed", "R": "renamed"}.get(status[0], "modified")
        entry = {"filename": paths[-1], "status": kind, "sha": old if kind == "removed" else new}
        if kind == "renamed":
            entry["previous_filename"] = paths[0]
        files.append(entry)
    return files


def limited(arguments: Sequence[str], items: list[Any]) -> list[Any]:
    """The first items a gh listing given `--limit` prints, as gh cuts a listing at its limit."""
    if "--limit" not in arguments:
        raise AssertionError(f"a gh listing without --limit: {arguments}")
    return items[: int(arguments[arguments.index("--limit") + 1])]


def git(*arguments: str, directory: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(directory), *arguments], check=True, capture_output=True, text=True, encoding="utf-8"
    ).stdout.strip()


def build_hub(root: Path) -> None:
    """A bare `origin.git` and a `hub` on main whose origin URL names a GitHub repository and fetches from it."""
    origin, hub = root / "origin.git", root / "hub"
    subprocess.run(["git", "init", "--bare", "-q", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", str(hub)], check=True)
    (hub / "README.md").write_text("hub\n", encoding="utf-8")
    git("add", "README.md", directory=hub)
    git("commit", "-q", "-m", "first", directory=hub)
    git("remote", "add", "origin", REMOTE_URL, directory=hub)
    git("config", f"url.{origin.as_posix()}.insteadOf", REMOTE_URL, directory=hub)
    git("push", "-q", "origin", "main", directory=hub)
    git("fetch", "-q", "origin", directory=hub)


# Building the hub and its origin starts eight git processes, so each process builds them once and each test gets a
# copy, whose insteadOf names the copy's own origin.
HUB_TEMPLATE = FixtureTemplate("shepherd", build_hub)


class FixtureTemplateTests(unittest.TestCase):
    git_config = GIT_CONFIG

    def test_a_copy_matches_a_fresh_build_and_a_push_from_it_reaches_only_its_own_origin(self) -> None:
        fresh, copied = (Path(os.path.realpath(tempfile.mkdtemp(prefix="shepherd-template-"))) for _ in range(2))
        self.addCleanup(remove_tree, fresh)
        self.addCleanup(remove_tree, copied)
        build_hub(fresh)
        HUB_TEMPLATE.copy(copied)
        repositories = ["origin.git", "hub"]
        self.assertEqual(repository_shape(fresh, repositories), repository_shape(copied, repositories))
        template_main = git("rev-parse", "main", directory=HUB_TEMPLATE.root / "origin.git")
        git("commit", "-q", "--allow-empty", "-m", "only in this copy", directory=copied / "hub")
        git("push", "-q", "origin", "main", directory=copied / "hub")
        pushed = git("rev-parse", "HEAD", directory=copied / "hub")
        self.assertEqual(pushed, git("rev-parse", "main", directory=copied / "origin.git"))
        self.assertEqual(template_main, git("rev-parse", "main", directory=HUB_TEMPLATE.root / "origin.git"))


class FixtureTestCase(unittest.TestCase):
    """A hub on main whose origin URL names a GitHub repository and fetches from a bare repository beside it."""

    git_config = GIT_CONFIG

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        # The long form of the path, which is the one git prints, where Windows gives the temporary folder a short one.
        self.root = Path(os.path.realpath(temporary.name))
        self.origin = self.root / "origin.git"
        self.hub = self.root / "hub"
        HUB_TEMPLATE.copy(self.root)

    def advance_origin(self) -> str:
        """Push a commit to origin's main from a second clone, and return it."""
        clone = self.root / "clone"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(clone)], check=True)
        (clone / "next.md").write_text("next\n", encoding="utf-8")
        git("add", "next.md", directory=clone)
        git("commit", "-q", "-m", "next", directory=clone)
        git("push", "-q", "origin", "main", directory=clone)
        return git("rev-parse", "HEAD", directory=clone)

    def branches_behind_and_current(self) -> tuple[str, str]:
        """Advance origin's main past the hub's first commit, fetch it, and return the first commit and the new main."""
        first = git("rev-parse", "HEAD", directory=self.hub)
        after = self.advance_origin()
        git("fetch", "-q", "origin", directory=self.hub)
        return first, after

    def push_branch(self, commit: str, branch: str) -> None:
        git("push", "-q", "origin", f"{commit}:refs/heads/{branch}", directory=self.hub)

    def tick(self, gh: StubGh, *, directory: Path | None = None, dry_run: bool = False) -> tuple[int, list[str]]:
        lines: list[str] = []
        client = GitHubClient(gh, backoff=NO_WAIT, sleeper=lambda _: None)
        status = shepherd.tick(GitClient(), client, directory or self.hub, dry_run=dry_run, emit=lines.append)
        return status, lines

    def line(self, lines: Sequence[str], prefix: str) -> str:
        found = [line for line in lines if line.startswith(prefix)]
        self.assertEqual(1, len(found), f"one {prefix!r} line in {lines}")
        return found[0]


class HubTest(FixtureTestCase):
    def test_a_tick_in_the_hub_fast_forwards_main_to_origin(self) -> None:
        before = git("rev-parse", "HEAD", directory=self.hub)
        after = self.advance_origin()
        status, lines = self.tick(StubGh())
        self.assertEqual(0, status)
        self.assertEqual(after, git("rev-parse", "HEAD", directory=self.hub))
        self.assertEqual(
            f'HUB "{self.hub.as_posix()}" fast-forwarded {before[:7]} to {after[:7]}', self.line(lines, "HUB ")
        )
        self.assertEqual(["REPOSITORY owner/repo"], [line for line in lines if line.startswith("REPOSITORY")])
        self.assertEqual("REMAINING 0", lines[-1])

    def shadowed_tick(self, kind: str) -> None:
        """A tick fast-forwards the hub to origin's main though a branch or a tag named origin/main, which comes
        before refs/remotes/origin/main in git's reading of the short name, points at a commit the hub could
        fast-forward to."""
        head = git("rev-parse", "HEAD", directory=self.hub)
        tree = git("rev-parse", "HEAD^{tree}", directory=self.hub)
        shadow = git("commit-tree", tree, "-p", head, "-m", "shadow", directory=self.hub)
        git(kind, "origin/main", shadow, directory=self.hub)
        after = self.advance_origin()
        status, lines = self.tick(StubGh())
        self.assertEqual(0, status)
        self.assertEqual(after, git("rev-parse", "HEAD", directory=self.hub))
        self.assertEqual(
            f'HUB "{self.hub.as_posix()}" fast-forwarded {head[:7]} to {after[:7]}', self.line(lines, "HUB ")
        )

    def test_a_branch_that_shadows_origin_s_main_never_redirects_the_fast_forward(self) -> None:
        self.shadowed_tick("branch")

    def test_a_tag_that_shadows_origin_s_main_never_redirects_the_fast_forward(self) -> None:
        self.shadowed_tick("tag")

    def test_a_ref_that_shadows_a_pruned_remote_tracking_ref_never_redirects_the_fast_forward(self) -> None:
        # With origin's main gone, the fetch prunes refs/remotes/origin/main, and git reads even that full name as the
        # first of these a session may make from any worktree.
        head = git("rev-parse", "HEAD", directory=self.hub)
        tree = git("rev-parse", "HEAD^{tree}", directory=self.hub)
        shadow = git("commit-tree", tree, "-p", head, "-m", "shadow", directory=self.hub)
        git("update-ref", "-d", "refs/heads/main", directory=self.origin)
        for planted in (
            "refs/refs/remotes/origin/main",
            "refs/tags/refs/remotes/origin/main",
            "refs/heads/refs/remotes/origin/main",
        ):
            with self.subTest(planted=planted):
                git("update-ref", planted, shadow, directory=self.hub)
                status, lines = self.tick(StubGh())
                self.assertEqual(1, status)
                self.assertIn("not fast-forwarded: could not read refs/remotes/origin/main (", self.line(lines, "HUB "))
                self.assertEqual(head, git("rev-parse", "HEAD", directory=self.hub))
                git("update-ref", "-d", planted, directory=self.hub)

    def test_a_tag_named_like_the_hub_s_branch_never_stops_its_fast_forward(self) -> None:
        # git symbolic-ref --short names the branch heads/main beside a tag main, which is not main.
        before = git("rev-parse", "HEAD", directory=self.hub)
        git("tag", "main", directory=self.hub)
        after = self.advance_origin()
        status, lines = self.tick(StubGh())
        self.assertEqual(0, status)
        self.assertEqual(after, git("rev-parse", "HEAD", directory=self.hub))
        self.assertEqual("refs/heads/main", git("symbolic-ref", "HEAD", directory=self.hub))
        self.assertEqual(
            f'HUB "{self.hub.as_posix()}" fast-forwarded {before[:7]} to {after[:7]}', self.line(lines, "HUB ")
        )
        self.assertEqual([], [line for line in lines if line.startswith("HUB_DIFFERS")])
        git("switch", "-q", "-c", "side", directory=self.hub)
        git("tag", "side", directory=self.hub)
        self.assertEqual(
            "not fast-forwarded: it is on side, not main", shepherd.fast_forward(GitClient(), self.hub, True)
        )

    def test_a_hub_already_at_origin_is_current(self) -> None:
        head = git("rev-parse", "HEAD", directory=self.hub)
        _, lines = self.tick(StubGh())
        self.assertEqual(f'HUB "{self.hub.as_posix()}" current at {head[:7]}', self.line(lines, "HUB "))

    def test_a_dry_run_reads_origin_and_moves_nothing(self) -> None:
        before = git("rev-parse", "HEAD", directory=self.hub)
        tracking = git("rev-parse", "origin/main", directory=self.hub)
        after = self.advance_origin()
        status, lines = self.tick(StubGh(), dry_run=True)
        self.assertEqual(0, status)
        self.assertEqual("DRY_RUN the hub is not fetched, and nothing is armed, disarmed, updated, or rerun", lines[0])
        self.assertEqual(
            f'HUB "{self.hub.as_posix()}" would fast-forward {before[:7]} to {after[:7]}', self.line(lines, "HUB ")
        )
        self.assertEqual(before, git("rev-parse", "HEAD", directory=self.hub))
        self.assertEqual(tracking, git("rev-parse", "origin/main", directory=self.hub))

    def test_a_dry_run_names_an_origin_with_no_main(self) -> None:
        # git ls-remote exits 0 and prints nothing when the remote has no such branch.
        output = GitClient.output

        def no_main(client: GitClient, arguments: Sequence[str], **options: Any) -> str:
            return "" if arguments[0] == "ls-remote" else output(client, arguments, **options)

        with mock.patch.object(GitClient, "output", no_main):
            _, lines = self.tick(StubGh(), dry_run=True)
        self.assertTrue(self.line(lines, "HUB ").endswith("not fast-forwarded: origin has no main"), lines)

    def test_a_tick_in_a_linked_worktree_leaves_the_hub_to_its_own_session(self) -> None:
        before = git("rev-parse", "HEAD", directory=self.hub)
        self.advance_origin()
        worktree = self.root / "hub-worktree"
        git("worktree", "add", "-q", "-b", "fix/elsewhere", str(worktree), directory=self.hub)
        status, lines = self.tick(StubGh(), directory=worktree)
        self.assertEqual(0, status)
        self.assertIn("not fast-forwarded: this tick runs in the linked worktree", self.line(lines, "HUB "))
        self.assertIn(f'"{worktree.as_posix()}"', self.line(lines, "HUB "))
        self.assertEqual(before, git("rev-parse", "HEAD", directory=self.hub))

    def test_a_hub_off_main_or_with_a_tracked_change_is_not_fast_forwarded(self) -> None:
        self.advance_origin()
        (self.hub / "README.md").write_text("edited\n", encoding="utf-8")
        status, lines = self.tick(StubGh())
        self.assertEqual(1, status)
        self.assertTrue(self.line(lines, "HUB ").endswith("not fast-forwarded: it has uncommitted changes"))
        git("checkout", "-q", "README.md", directory=self.hub)
        git("switch", "-q", "-c", "side", directory=self.hub)
        status, lines = self.tick(StubGh(), dry_run=True)
        self.assertEqual(1, status)
        self.assertTrue(self.line(lines, "HUB ").endswith("not fast-forwarded: it is on side, not main"))

    def test_a_fetch_that_fails_is_named_for_the_shepherd(self) -> None:
        output = GitClient.output

        def refuse_fetch(client: GitClient, arguments: Sequence[str], **options: Any) -> str:
            if arguments[0] == "fetch":
                raise GitError("fatal: unable to access origin", returncode=128)
            return output(client, arguments, **options)

        with mock.patch.object(GitClient, "output", refuse_fetch):
            status, lines = self.tick(StubGh())
        self.assertEqual(1, status)
        self.assertTrue(self.line(lines, "HUB ").endswith("not fast-forwarded: fatal: unable to access origin"))
        self.assertEqual("REMAINING 0", lines[-1])

    def test_a_git_that_printed_nothing_is_named_by_its_exit_status(self) -> None:
        real = GitClient.run
        for code, stated in (
            (3, "3"),
            (-15, "-15 (status SIGTERM)"),
            (3_221_225_477, "3221225477 (status 0xC0000005)"),
        ):
            for failing, line in (
                ("show-ref", f"could not read refs/remotes/origin/main (git show-ref exited {stated})"),
                ("merge", f"git merge --ff-only exited {stated}"),
            ):

                def run(
                    client: GitClient,
                    arguments: Sequence[str],
                    failing: str = failing,
                    code: int = code,
                    **options: Any,
                ) -> GitResult:
                    return GitResult(code, "", "") if arguments[0] == failing else real(client, arguments, **options)

                with self.subTest(code=code, failing=failing), mock.patch.object(GitClient, "run", run):
                    self.assertEqual(f"not fast-forwarded: {line}", shepherd.fast_forward(GitClient(), self.hub, False))

    def test_a_hub_whose_main_diverged_names_git_s_refusal(self) -> None:
        self.advance_origin()
        (self.hub / "local.md").write_text("local\n", encoding="utf-8")
        git("add", "local.md", directory=self.hub)
        git("commit", "-q", "-m", "local", directory=self.hub)
        local = git("rev-parse", "HEAD", directory=self.hub)
        status, lines = self.tick(StubGh())
        self.assertEqual(1, status)
        line = self.line(lines, "HUB ")
        self.assertTrue(line.startswith(f'HUB "{self.hub.as_posix()}" not fast-forwarded: '), line)
        self.assertGreater(len(line), len(f'HUB "{self.hub.as_posix()}" not fast-forwarded: '))
        self.assertEqual(local, git("rev-parse", "HEAD", directory=self.hub))

    def test_the_fast_forward_never_replaces_a_file_the_hub_ignores_and_names_it(self) -> None:
        before = git("rev-parse", "HEAD", directory=self.hub)
        self.advance_origin()
        exclude = self.hub / ".git" / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text("/next.md\n", encoding="utf-8")
        (self.hub / "next.md").write_text("the user's own\n", encoding="utf-8")
        status, lines = self.tick(StubGh())
        self.assertEqual("the user's own\n", (self.hub / "next.md").read_text(encoding="utf-8"))
        self.assertEqual((1, before), (status, git("rev-parse", "HEAD", directory=self.hub)))
        line = self.line(lines, "HUB ")
        self.assertTrue(line.startswith(f'HUB "{self.hub.as_posix()}" not fast-forwarded: '), line)
        self.assertIn("next.md", line)

    def test_a_clean_hub_on_main_differs_in_nothing_whether_behind_or_not(self) -> None:
        self.advance_origin()
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run):
                status, lines = self.tick(StubGh(), dry_run=dry_run)
                self.assertEqual(0, status)
                self.assertEqual([], [line for line in lines if line.startswith("HUB_DIFFERS")])

    def test_a_write_to_the_hub_is_named_at_the_next_tick_from_the_hub_or_a_worktree(self) -> None:
        worktree = self.root / "hub-worktree"
        git("worktree", "add", "-q", "-b", "fix/elsewhere", str(worktree), directory=self.hub)
        (self.hub / "stray.md").write_text("stray\n", encoding="utf-8")
        for directory in (self.hub, worktree):
            with self.subTest(directory=directory):
                status, lines = self.tick(StubGh(), directory=directory, dry_run=True)
                self.assertEqual(1, status)
                self.assertEqual(
                    f'HUB_DIFFERS "{self.hub.as_posix()}" it has 1 uncommitted or untracked path: stray.md',
                    self.line(lines, "HUB_DIFFERS"),
                )

    def test_a_hub_off_main_is_named_whatever_its_hub_line_says(self) -> None:
        git("switch", "-q", "-c", "side", directory=self.hub)
        status, lines = self.tick(StubGh())
        self.assertEqual(1, status)
        self.assertEqual(
            f'HUB_DIFFERS "{self.hub.as_posix()}" it is on side, not main', self.line(lines, "HUB_DIFFERS")
        )

    def test_a_commit_made_in_the_hub_is_named_ahead_and_never_behind(self) -> None:
        self.advance_origin()
        (self.hub / "local.md").write_text("local\n", encoding="utf-8")
        git("add", "local.md", directory=self.hub)
        git("commit", "-q", "-m", "local", directory=self.hub)
        status, lines = self.tick(StubGh())
        self.assertEqual(1, status)
        self.assertEqual(
            f'HUB_DIFFERS "{self.hub.as_posix()}" it is 1 commit ahead of origin/main', self.line(lines, "HUB_DIFFERS")
        )

    def test_a_tick_works_on_the_repository_git_fetches_from_whatever_the_configured_url_names(self) -> None:
        # The rewrite sends git to GitHub, which a test never reaches, so only the checkout is read.
        git("config", "--unset", f"url.{self.origin.as_posix()}.insteadOf", directory=self.hub)
        for configured, base, rewritten, expected in (
            (REMOTE_URL, "https://github.com/second/", "https://github.com/owner/", "second/repo"),
            ("gh:owner/repo", "git@github.com:", "gh:", "owner/repo"),
        ):
            with self.subTest(configured=configured):
                git("remote", "set-url", "origin", configured, directory=self.hub)
                git("config", f"url.{base}.insteadOf", rewritten, directory=self.hub)
                self.assertEqual(expected, shepherd.locate(GitClient(), self.hub).repository)

    def test_an_origin_with_more_than_one_url_is_refused_before_github_is_asked(self) -> None:
        # `git config --get` answers the last URL, while git fetches from the first.
        git("config", "--add", "remote.origin.url", "https://github.com/other/repo", directory=self.hub)
        gh = StubGh([pull(12)])
        status, lines = self.tick(gh)
        self.assertEqual(1, status)
        self.assertEqual(
            [
                "FAILED origin has more than one URL, https://github.com/owner/repo and "
                "https://github.com/other/repo, so which repository it names cannot be told; "
                "keep one with git config --replace-all remote.origin.url <url>"
            ],
            lines,
        )
        self.assertEqual([], gh.calls)

    def test_the_command_a_refused_origin_names_leaves_one_url_and_the_tick_goes_on(self) -> None:
        # The command is run as printed, with the URL to keep in place of `<url>`.
        kept = "https://github.com/owner/repo"
        for second in ("https://github.com/other/repo", kept, f"{kept}-fork"):
            with self.subTest(second=second):
                git("config", "--add", "remote.origin.url", second, directory=self.hub)
                failed = self.line(self.tick(StubGh())[1], "FAILED")
                program, *arguments = shlex.split(failed.partition("; keep one with ")[2])
                self.assertEqual(("git", "<url>"), (program, arguments.pop()))
                git(*arguments, kept, directory=self.hub)
                self.assertEqual(kept, git("config", "--get-all", "remote.origin.url", directory=self.hub))
                status, lines = self.tick(StubGh())
                self.assertEqual(0, status, lines)

    def test_an_origin_url_holding_credentials_is_named_with_them_redacted(self) -> None:
        # Each FAILED line reaches the agent's transcript, so a token in a URL's userinfo is never printed.
        git("config", "--add", "remote.origin.url", "https://user:SECRETTOK@github.com/other/repo", directory=self.hub)
        status, lines = self.tick(StubGh([pull(12)]))
        self.assertEqual(1, status)
        self.assertEqual(
            [
                "FAILED origin has more than one URL, https://github.com/owner/repo and "
                "https://<credentials>@github.com/other/repo, so which repository it names cannot be told; "
                "keep one with git config --replace-all remote.origin.url <url>"
            ],
            lines,
        )

    def test_a_hub_with_no_origin_is_refused_before_github_is_asked(self) -> None:
        git("remote", "remove", "origin", directory=self.hub)
        gh = StubGh([pull(12)])
        status, lines = self.tick(gh)
        self.assertEqual((1, [f"FAILED {self.hub.as_posix()} has no origin remote"]), (status, lines))
        self.assertEqual([], gh.calls)

    def test_an_origin_on_another_host_holding_a_token_is_named_with_it_redacted(self) -> None:
        git("remote", "set-url", "origin", "https://SECRETTOK@gitlab.example/o/r", directory=self.hub)
        status, lines = self.tick(StubGh())
        self.assertEqual(1, status)
        self.assertEqual(["FAILED origin names no GitHub repository: https://<credentials>@gitlab.example/o/r"], lines)

    def test_a_hub_with_no_origin_main_or_on_a_detached_head_is_named(self) -> None:
        git("update-ref", "-d", "refs/remotes/origin/main", directory=self.hub)
        status, lines = self.tick(StubGh(), dry_run=True)
        self.assertEqual(1, status)
        self.assertEqual(
            f'HUB_DIFFERS "{self.hub.as_posix()}" git holds no origin/main to compare it with',
            self.line(lines, "HUB_DIFFERS"),
        )
        git("fetch", "-q", "origin", directory=self.hub)
        git("switch", "-q", "--detach", directory=self.hub)
        status, lines = self.tick(StubGh(), dry_run=True)
        self.assertEqual(1, status)
        self.assertEqual(
            f'HUB_DIFFERS "{self.hub.as_posix()}" it is on a detached HEAD, not main', self.line(lines, "HUB_DIFFERS")
        )

    def test_a_hub_git_cannot_read_is_named_with_git_s_reason(self) -> None:
        output = GitClient.output

        # The fast-forward's own status, which leaves untracked files out, is read; only hub_state's is refused.
        def refuse_status(client: GitClient, arguments: Sequence[str], **options: Any) -> str:
            if subcommand(arguments) == "status" and "--untracked-files=no" not in arguments:
                raise GitError("fatal: index file corrupt", returncode=128)
            return output(client, arguments, **options)

        with mock.patch.object(GitClient, "output", refuse_status):
            status, lines = self.tick(StubGh(), dry_run=True)
        self.assertEqual(1, status)
        self.assertEqual(
            f'HUB_DIFFERS "{self.hub.as_posix()}" could not be read: fatal: index file corrupt',
            self.line(lines, "HUB_DIFFERS"),
        )

    def differing(self, lines: Sequence[str]) -> list[str]:
        return [line for line in lines if line.startswith("HUB_DIFFERS")]

    def test_the_first_tick_after_a_record_of_version_one_names_nothing_and_the_next_compares(self) -> None:
        # Version 1 held a removed hub guard's opt-in, so its settings are not compared: the tick replaces it.
        earlier = '{"version": 1, "guarded": true, "opted_in": true, "settings": {}}'
        (self.hub / ".git" / "hub-state.json").write_text(earlier, encoding="utf-8")
        status, lines = self.tick(StubGh())
        self.assertEqual((0, []), (status, self.differing(lines)))
        git("config", "alias.sneak", "!true", directory=self.hub)
        status, lines = self.tick(StubGh())
        self.assertEqual(1, status)
        self.assertEqual(
            [
                f'HUB_DIFFERS "{self.hub.as_posix()}" its git configuration changed since the previous tick: '
                "alias.sneak added"
            ],
            self.differing(lines),
        )

    def test_a_change_to_the_hub_s_configuration_since_the_previous_tick_is_named_once(self) -> None:
        self.tick(StubGh())
        git("config", "core.hooksPath", "elsewhere", directory=self.hub)
        git("config", "alias.st", "status", directory=self.hub)
        status, lines = self.tick(StubGh())
        self.assertEqual(1, status)
        self.assertEqual(
            [
                f'HUB_DIFFERS "{self.hub.as_posix()}" its git configuration changed since the previous tick: alias.st '
                "added, core.hookspath added"
            ],
            self.differing(lines),
        )
        status, lines = self.tick(StubGh())
        self.assertEqual((0, []), (status, self.differing(lines)))

    def test_a_changed_setting_keyed_by_a_url_holding_a_token_is_named_with_it_redacted(self) -> None:
        self.tick(StubGh())
        git("config", "url.https://SECRETTOK@example.invalid/.insteadOf", "gh:", directory=self.hub)
        status, lines = self.tick(StubGh())
        self.assertEqual(1, status)
        self.assertEqual(
            [
                f'HUB_DIFFERS "{self.hub.as_posix()}" its git configuration changed since the previous tick: '
                "url.https://<credentials>@example.invalid/.insteadof added"
            ],
            self.differing(lines),
        )
        self.assertNotIn("SECRETTOK", "\n".join(lines))

    def test_a_dry_run_from_a_worktree_names_a_change_and_leaves_the_record_for_the_hub_s_tick(self) -> None:
        worktree = self.root / "hub-worktree"
        git("worktree", "add", "-q", "-b", "fix/elsewhere", str(worktree), directory=self.hub)
        self.tick(StubGh())
        git("config", "alias.st", "status", directory=worktree)
        expected = [
            f'HUB_DIFFERS "{self.hub.as_posix()}" its git configuration changed since the previous tick: alias.st added'
        ]
        for _ in range(2):
            status, lines = self.tick(StubGh(), directory=worktree, dry_run=True)
            self.assertEqual((1, expected), (status, self.differing(lines)))
        status, lines = self.tick(StubGh())
        self.assertEqual((1, expected), (status, self.differing(lines)))

    def test_a_worktree_branch_s_upstream_written_in_the_shared_configuration_is_not_named(self) -> None:
        worktree = self.root / "hub-worktree"
        git("worktree", "add", "-q", "-b", "fix/elsewhere", str(worktree), directory=self.hub)
        self.tick(StubGh())
        git("push", "-q", "-u", "origin", "HEAD", directory=worktree)
        self.assertEqual("origin", git("config", "--local", "--get", "branch.fix/elsewhere.remote", directory=self.hub))
        status, lines = self.tick(StubGh())
        self.assertEqual((0, []), (status, self.differing(lines)))

    def test_a_hook_added_changed_or_removed_in_the_hub_since_the_previous_tick_is_named_once(self) -> None:
        hooks = self.hub / ".git" / "hooks"
        hooks.mkdir(exist_ok=True)
        (hooks / "pre-push").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        status, lines = self.tick(StubGh())
        self.assertEqual((0, []), (status, self.differing(lines)), "a first tick has no previous one to compare with")
        (hooks / "pre-commit").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (hooks / "pre-push").unlink()
        status, lines = self.tick(StubGh())
        self.assertEqual(1, status)
        self.assertEqual(
            [
                f'HUB_DIFFERS "{self.hub.as_posix()}" its git hooks or info files changed since the previous tick: '
                "hooks/pre-commit added, hooks/pre-push removed"
            ],
            self.differing(lines),
        )
        status, lines = self.tick(StubGh())
        self.assertEqual((0, []), (status, self.differing(lines)))
        if sys.platform != "win32":  # Windows keeps no executable bit
            (hooks / "pre-commit").chmod(0o755)
            status, lines = self.tick(StubGh())
            self.assertEqual(
                [
                    f'HUB_DIFFERS "{self.hub.as_posix()}" its git hooks or info files changed since the previous '
                    "tick: hooks/pre-commit changed"
                ],
                self.differing(lines),
                "git runs a hook only when it is executable",
            )

    def test_an_info_file_changed_in_the_hub_since_the_previous_tick_is_named_once_from_a_worktree_too(self) -> None:
        worktree = self.root / "hub-worktree"
        git("worktree", "add", "-q", "-b", "fix/elsewhere", str(worktree), directory=self.hub)
        self.tick(StubGh())
        info = self.hub / ".git" / "info"
        info.mkdir(exist_ok=True)
        (self.hub / "stray.md").write_text("stray\n", encoding="utf-8")
        with (info / "exclude").open("a", encoding="utf-8") as exclude:
            exclude.write("stray.md\n")
        (info / "attributes").write_text("* -diff\n", encoding="utf-8")
        expected = [
            f'HUB_DIFFERS "{self.hub.as_posix()}" its git hooks or info files changed since the previous tick: '
            "info/attributes added, info/exclude changed"
        ]
        status, lines = self.tick(StubGh(), directory=worktree)
        self.assertEqual((1, expected), (status, self.differing(lines)), "the excluded file itself is not named")
        status, lines = self.tick(StubGh())
        self.assertEqual((0, []), (status, self.differing(lines)))

    def test_a_configuration_git_cannot_read_is_named_beside_the_work_tree_s_differences(self) -> None:
        names = GitClient.names
        (self.hub / "stray.md").write_text("stray\n", encoding="utf-8")

        def refuse_config(client: GitClient, arguments: Sequence[str], **options: Any) -> list[str]:
            if arguments[0] == "config":
                raise GitError("fatal: bad config line 1", returncode=128)
            return names(client, arguments, **options)

        with mock.patch.object(GitClient, "names", refuse_config):
            status, lines = self.tick(StubGh(), dry_run=True)
        self.assertEqual(1, status)
        self.assertEqual(
            [
                f'HUB_DIFFERS "{self.hub.as_posix()}" it has 1 uncommitted or untracked path: stray.md',
                f'HUB_DIFFERS "{self.hub.as_posix()}" could not be read: fatal: bad config line 1',
            ],
            self.differing(lines),
        )

    def test_a_hub_neither_check_can_read_for_one_reason_is_named_once(self) -> None:
        output = GitClient.output

        # hub_state's status and its configuration read are refused; the fast-forward's own status, which leaves
        # untracked files out, is read.
        def refuse_both(client: GitClient, arguments: Sequence[str], **options: Any) -> str:
            if subcommand(arguments) in {"status", "config"} and "--untracked-files=no" not in arguments:
                raise GitError("fatal: index file corrupt", returncode=128)
            return output(client, arguments, **options)

        with mock.patch.object(GitClient, "output", refuse_both):
            status, lines = self.tick(StubGh(), dry_run=True)
        self.assertEqual(1, status)
        self.assertEqual(
            [f'HUB_DIFFERS "{self.hub.as_posix()}" could not be read: fatal: index file corrupt'],
            self.differing(lines),
        )

    def test_a_hub_neither_check_can_read_for_different_reasons_is_named_for_each(self) -> None:
        output = GitClient.output
        reasons = {"status": "fatal: index file corrupt", "config": "fatal: bad config line 1"}

        def refuse_both(client: GitClient, arguments: Sequence[str], **options: Any) -> str:
            reason = reasons.get(subcommand(arguments) or "")
            if reason is not None and "--untracked-files=no" not in arguments:
                raise GitError(reason, returncode=128)
            return output(client, arguments, **options)

        with mock.patch.object(GitClient, "output", refuse_both):
            status, lines = self.tick(StubGh(), dry_run=True)
        self.assertEqual(1, status)
        self.assertEqual(
            [
                f'HUB_DIFFERS "{self.hub.as_posix()}" could not be read: fatal: index file corrupt',
                f'HUB_DIFFERS "{self.hub.as_posix()}" could not be read: fatal: bad config line 1',
            ],
            self.differing(lines),
        )

    def test_a_checkout_whose_origin_is_not_on_github_fails(self) -> None:
        git("remote", "set-url", "origin", self.origin.as_posix(), directory=self.hub)
        status, lines = self.tick(StubGh())
        self.assertEqual(1, status)
        self.assertEqual(["FAILED origin names no GitHub repository: " + self.origin.as_posix()], lines)

    def test_a_directory_outside_a_checkout_fails(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        status, lines = self.tick(StubGh(), directory=outside)
        self.assertEqual(1, status)
        self.assertEqual([f"FAILED {outside.as_posix()} is not in a git checkout"], lines)

    def test_a_checkout_git_cannot_read_fails_naming_git_not_as_no_checkout(self) -> None:
        (self.hub / ".git" / "config").write_text("[core\nbogus\n", encoding="utf-8")
        status, lines = self.tick(StubGh())
        self.assertEqual(1, status)
        self.assertEqual(1, len(lines), lines)
        self.assertTrue(lines[0].startswith(f"FAILED git could not read the checkout at {self.hub.as_posix()}: "))
        self.assertIn("bad config line 1", lines[0])


class ReaderTest(unittest.TestCase):
    """What the shepherd reads from gh's answers and a pull request's paths, which needs no hub."""

    def test_files_that_cannot_be_read_whole_are_an_incomplete_answer(self) -> None:
        files = [f"docs/page-{index}.md" for index in range(150)]
        for case, pages, moved in (("short pages", files[:149], {}), ("a moved head", files, {11: "c" * 40})):
            with self.subTest(case=case):
                gh = StubGh([pull(11, files=files)], pages={11: pages}, moved=moved)
                client = GitHubClient(gh, backoff=NO_WAIT, sleeper=lambda _: None)
                with self.assertRaises(GitHubError) as context:
                    shepherd.read_pulls(client, REPOSITORY)
                self.assertEqual("incomplete", context.exception.kind)

    def test_a_cut_open_listing_is_an_incomplete_answer(self) -> None:
        client = GitHubClient(StubGh([pull(10), pull(11)]), backoff=NO_WAIT, sleeper=lambda _: None)
        with mock.patch.object(shepherd, "OPEN_LISTED", 1), self.assertRaises(GitHubError) as context:
            shepherd.read_pulls(client, REPOSITORY)
        self.assertEqual("incomplete", context.exception.kind)

    def test_the_merged_listing_asks_for_the_newest_merged_pull_requests_of_the_repository(self) -> None:
        gh = StubGh(merged=[{"number": 9, "headRefName": "fix/old", "headRefOid": "b" * 40}])
        client = GitHubClient(gh, backoff=NO_WAIT, sleeper=lambda _: None)
        self.assertEqual([shepherd.Merged(9, "fix/old", "b" * 40)], shepherd.read_merged(client, REPOSITORY))
        self.assertEqual(
            [
                [
                    "gh",
                    "pr",
                    "list",
                    "--repo",
                    REPOSITORY,
                    "--state",
                    "merged",
                    "--json",
                    "number,headRefName,headRefOid",
                    "--limit",
                    str(shepherd.MERGED_LISTED + 1),
                ]
            ],
            gh.calls,
        )

    def test_the_required_check_is_pending_while_its_legs_run_and_missing_without_them(self) -> None:
        self.assertEqual(shepherd.Check("PENDING", RUN), shepherd.required_check(rollup("PENDING")))
        self.assertEqual(shepherd.Check("MISSING", None), shepherd.required_check(rollup("MISSING")))
        self.assertEqual(shepherd.Check("FAILURE", RUN, 1.0, 9), shepherd.required_check(rollup("FAILURE")))
        self.assertEqual(shepherd.Check("MISSING", None), shepherd.required_check(None))

    def test_a_rerun_of_the_required_check_in_the_same_run_is_read_by_its_latest_start(self) -> None:
        # The first attempt passed, the rerun after it failed, and gh may list either first.
        passed = check_run("Validation", status="COMPLETED", conclusion="SUCCESS", startedAt="2026-10-16T05:00:00Z")
        failed = check_run("Validation", status="COMPLETED", conclusion="FAILURE", startedAt="2026-10-16T07:00:00Z")
        running = check_run("Validation", startedAt="2026-10-16T08:00:00Z")
        for listed in ([passed, failed], [failed, passed]):
            with self.subTest(first=listed[0]["conclusion"]):
                self.assertEqual(shepherd.Check("FAILURE", RUN, 1.0, 9), shepherd.required_check(listed))
        for listed in ([failed, running], [running, failed]):
            with self.subTest(first=listed[0]["status"]):
                self.assertEqual("PENDING", shepherd.required_check(listed).state)
        self.assertEqual(shepherd.Check("MISSING", None), shepherd.required_check([]))
        self.assertEqual(shepherd.Check("MISSING", None), shepherd.required_check(None))

    def test_a_run_id_past_the_digit_limit_or_in_other_digits_is_malformed(self) -> None:
        # The pattern's `\d` admits an Arabic-Indic three, which is no run id either.
        for run in ("1" * 5000, chr(0x0663)):
            url = f"https://github.com/o/r/actions/runs/{run}/job/2"
            with self.subTest(run=run[:4]), self.assertRaises(GitHubError) as raised:
                shepherd.run_of({"detailsUrl": url})
            self.assertEqual(
                ("malformed", f"GitHub returned a run id that is not at most {whole_number.DIGIT_LIMIT} ASCII digits"),
                (raised.exception.kind, str(raised.exception)),
            )
        self.assertEqual(RUN, shepherd.run_of({"detailsUrl": f"https://github.com/o/r/actions/runs/{RUN}/job/2"}))
        self.assertIsNone(shepherd.run_of({"detailsUrl": None}))

    def test_other_test_paths_hold_nothing(self) -> None:
        self.assertIsNone(shepherd.holding_path(["tests/validation_notes.md", "tests/run_validation.pyc", "x.py"]))
        self.assertEqual("tests/validation/x.py", shepherd.holding_path(["a", "tests/validation/x.py"]))


class ListingTest(FixtureTestCase):
    def test_each_open_pull_request_that_is_not_a_draft_gets_one_line_oldest_first(self) -> None:
        gh = StubGh([pull(12), pull(11, draft=True), pull(10, state="PENDING"), pull(13, state="MISSING")])
        status, lines = self.tick(gh)
        self.assertEqual(0, status)
        self.assertEqual(
            [
                "PR #10 fix/topic-10 CLEAN auto-merge on head aaaaaaa Validation PENDING title-and-body SUCCESS none",
                "PR #12 fix/topic-12 CLEAN auto-merge on head aaaaaaa Validation SUCCESS title-and-body SUCCESS none",
                "PR #13 fix/topic-13 CLEAN auto-merge on head aaaaaaa Validation MISSING title-and-body SUCCESS none",
            ],
            [line for line in lines if line.startswith("PR ")],
        )
        self.assertEqual("REMAINING 3", lines[-1])
        self.assertEqual([], gh.writes())
        listing = next(call for call in gh.calls if call[1:3] == ["pr", "list"])
        self.assertEqual(REPOSITORY, listing[listing.index("--repo") + 1])

    def test_auto_merge_is_armed_as_a_squash_where_it_is_unarmed(self) -> None:
        gh = StubGh([pull(10, armed=False), pull(11)])
        _, lines = self.tick(gh)
        self.assertEqual([["pr", "merge", "10", "--repo", REPOSITORY, "--auto", "--squash"]], gh.writes())
        self.assertTrue(
            self.line(lines, "PR #10 ").endswith(
                "auto-merge off head aaaaaaa Validation SUCCESS title-and-body SUCCESS armed"
            )
        )
        self.assertTrue(self.line(lines, "PR #11 ").endswith(" none"))

    def test_more_open_pull_requests_than_one_tick_lists_ends_the_tick_naming_the_cap(self) -> None:
        gh = StubGh([pull(10), pull(11), pull(12)])
        with mock.patch.object(shepherd, "OPEN_LISTED", 2):
            status, lines = self.tick(gh)
        self.assertEqual(1, status)
        self.assertEqual(
            "FAILED cannot list the open pull requests: more than 2 are open, more than one tick lists", lines[-1]
        )
        self.assertEqual([], gh.writes())
        listing = next(call for call in gh.calls if call[1:3] == ["pr", "list"])
        self.assertEqual("3", listing[listing.index("--limit") + 1])

    def test_exactly_as_many_open_pull_requests_as_one_tick_lists_are_all_judged(self) -> None:
        with mock.patch.object(shepherd, "OPEN_LISTED", 2):
            status, lines = self.tick(StubGh([pull(10), pull(11)]))
        self.assertEqual((0, "REMAINING 2"), (status, lines[-1]))

    def test_a_listing_that_fails_ends_the_tick(self) -> None:
        status, lines = self.tick(StubGh(failing=["pr list"]))
        self.assertEqual(1, status)
        self.assertTrue(lines[-1].startswith("FAILED cannot list the open pull requests: "), lines)

    def test_a_write_that_fails_is_named_for_its_pull_request_and_the_tick_goes_on(self) -> None:
        gh = StubGh([pull(10, armed=False), pull(11, armed=False)], failing=["pr merge"])
        status, lines = self.tick(gh)
        self.assertEqual(1, status)
        self.assertEqual(
            ["PR_FAILED #10 arm pr merge refused (HTTP 422)", "PR_FAILED #11 arm pr merge refused (HTTP 422)"],
            [line for line in lines if line.startswith("PR_FAILED")],
        )
        self.assertEqual("REMAINING 2", lines[-1])


class FieldTest(FixtureTestCase):
    def full_tick(self) -> tuple[int, list[str], StubGh]:
        """A tick that makes every gh request that names --json fields: both listings, a run, and the runs on a head."""
        gh = StubGh(
            [pull(20, state="FAILURE")],
            runs={RUN: run_view([job("Windows shard 2/4", "failure")])},
            logs={1: failed_log(TERMINATED_BLOCK)},
            merged=[{"number": 5, "headRefName": "fix/done", "headRefOid": OTHER}],
        )
        status, lines = self.tick(gh, dry_run=True)
        return status, lines, gh

    def test_every_field_the_tick_requests_is_one_gh_lists(self) -> None:
        git("worktree", "add", "-q", "-b", "fix/done", str(self.root / "done"), directory=self.hub)
        status, lines, gh = self.full_tick()
        self.assertEqual(0, status, lines)
        self.assertEqual({"pr list", "run list", "run view"}, set(gh.requested))
        for verb, fields in gh.requested.items():
            with self.subTest(verb=verb):
                self.assertLessEqual(fields, GH_JSON_FIELDS[verb])

    def test_a_misspelt_field_fails_the_tick_as_gh_refuses_it(self) -> None:
        misspelt = (
            ("PULL_FIELDS", "headRefOid", "headRefOID", "FAILED cannot list the open pull requests: "),
            ("RUN_FIELDS", "headSha", "headSHA", "PR_FAILED #20 judge "),
        )
        for constant, name, wrong, failure in misspelt:
            replaced = getattr(shepherd, constant).replace(name, wrong)
            with self.subTest(constant=constant), mock.patch.object(shepherd, constant, replaced):
                status, lines, _ = self.full_tick()
                self.assertEqual(1, status)
                self.assertTrue(any(line.startswith(failure) and wrong in line for line in lines), lines)


class AdmissionTest(FixtureTestCase):
    def fork_beside_own(self) -> StubGh:
        """An unarmed pull request from another repository that is behind, red, and changes the runner, beside an
        unarmed one from this repository that is behind and green."""
        fork = pull(30, armed=False, cross=True, merge="BEHIND", state="FAILURE", files=("tests/run_validation.py",))
        return StubGh(
            [fork, pull(31, armed=False, merge="BEHIND")],
            runs={RUN: run_view([job("Windows shard 2/4", "failure")])},
            logs={1: failed_log(TERMINATED_BLOCK)},
        )

    def test_a_pull_request_from_another_repository_is_never_armed_and_is_named(self) -> None:
        gh = self.fork_beside_own()
        status, lines = self.tick(gh)
        self.assertEqual(1, status)
        self.assertEqual(
            "NOT_ADMITTED #30 fix/topic-30 head aaaaaaa from another repository", self.line(lines, "NOT_ADMITTED ")
        )
        self.assertEqual(
            "PR #30 fix/topic-30 BEHIND auto-merge off head aaaaaaa Validation FAILURE title-and-body SUCCESS none",
            self.line(lines, "PR #30 "),
        )
        self.assertFalse(any(line.startswith(("HOLD", "JUDGED", "RERUN", "DEFECT")) for line in lines), lines)
        self.assertFalse(any(call[1:3] == ["run", "view"] for call in gh.calls))
        self.assertFalse(any("30" in write for write in gh.writes()), gh.writes())

    def test_a_pull_request_onto_another_branch_is_never_armed_updated_or_reviewed_and_is_named(self) -> None:
        other = pull(32, armed=False, merge="BEHIND", state="FAILURE", base="release/v1")
        gh = StubGh(
            [other, pull(33, armed=False, merge="BEHIND")],
            runs={RUN: run_view([job("Windows shard 2/4", "failure")])},
            logs={1: failed_log(TERMINATED_BLOCK)},
        )
        status, lines = self.tick(gh)
        self.assertEqual(1, status)
        self.assertEqual(
            "NOT_ADMITTED #32 fix/topic-32 head aaaaaaa onto release/v1", self.line(lines, "NOT_ADMITTED ")
        )
        self.assertFalse(any(line.startswith(("JUDGED", "RERUN", "DEFECT")) for line in lines), lines)
        self.assertFalse(any("32" in write for write in gh.writes()), gh.writes())
        self.assertIn(["pr", "merge", "33", "--repo", REPOSITORY, "--auto", "--squash"], gh.writes())

    def test_a_pull_request_from_this_repository_is_still_armed_and_updated(self) -> None:
        gh = self.fork_beside_own()
        _, lines = self.tick(gh)
        self.assertEqual(
            [
                ["pr", "merge", "31", "--repo", REPOSITORY, "--auto", "--squash"],
                ["pr", "update-branch", "31", "--repo", REPOSITORY],
            ],
            gh.writes(),
        )
        self.assertTrue(self.line(lines, "PR #31 ").endswith(" armed,updated"))

    def test_a_dry_run_names_it_and_would_arm_only_this_repository_s(self) -> None:
        status, lines = self.tick(self.fork_beside_own(), dry_run=True)
        self.assertEqual(1, status)
        self.assertTrue(self.line(lines, "NOT_ADMITTED #30 ").endswith(" from another repository"))
        self.assertTrue(self.line(lines, "PR #30 ").endswith(" none"))
        self.assertTrue(self.line(lines, "PR #31 ").endswith(" would-arm,would-update"))

    def test_an_armed_green_pull_request_from_another_repository_holds_no_update(self) -> None:
        # Armed by hand, or by a shepherd from before admission; behind main or current, it merges nothing here.
        for merge in ("BEHIND", "CLEAN"):
            with self.subTest(merge=merge):
                gh = StubGh([pull(5, cross=True, merge=merge), pull(7, merge="BEHIND")])
                _, lines = self.tick(gh)
                self.assertEqual([["pr", "update-branch", "7", "--repo", REPOSITORY]], gh.writes())
                self.assertTrue(self.line(lines, "PR #7 ").endswith(" updated"))
                self.assertTrue(self.line(lines, "PR #5 ").endswith(" none"))


class ConflictTest(FixtureTestCase):
    def test_a_pull_request_in_conflict_with_main_is_named_for_its_owner_and_not_updated(self) -> None:
        gh = StubGh([pull(15, merge="DIRTY"), pull(16, merge="BEHIND")])
        status, lines = self.tick(gh)
        self.assertEqual(1, status)
        self.assertEqual(
            "CONFLICT #15 fix/topic-15 head aaaaaaa merge origin/main and resolve", self.line(lines, "CONFLICT ")
        )
        self.assertEqual(
            "PR #15 fix/topic-15 DIRTY auto-merge on head aaaaaaa Validation SUCCESS title-and-body SUCCESS none",
            self.line(lines, "PR #15 "),
        )
        self.assertEqual([["pr", "update-branch", "16", "--repo", REPOSITORY]], gh.writes())
        self.assertLess(lines.index(self.line(lines, "PR #15 ")), lines.index(self.line(lines, "CONFLICT ")))

    def test_a_dry_run_names_the_conflict_too(self) -> None:
        status, lines = self.tick(StubGh([pull(15, merge="DIRTY")]), dry_run=True)
        self.assertEqual(1, status)
        self.assertTrue(self.line(lines, "CONFLICT #15 ").endswith(" merge origin/main and resolve"))


class HoldTest(FixtureTestCase):
    def held(self, number: int, reason: str = "owes an evaluate-skill citation", **fields: Any) -> dict[str, Any]:
        return {**pull(number, **fields), "body": f"## Summary\n\nA change.\n\nShepherd-hold: {reason}\n"}

    def test_a_held_pull_request_is_not_armed_but_is_judged_and_the_others_are_armed_and_updated(self) -> None:
        held = self.held(20, armed=False, merge="BEHIND", state="FAILURE")
        gh = StubGh(
            [held, pull(21, armed=False, merge="BEHIND")],
            runs={RUN: run_view([job("Windows shard 2/4", "failure")])},
            logs={1: failed_log(TERMINATED_BLOCK)},
        )
        status, lines = self.tick(gh)
        self.assertEqual(0, status, lines)
        self.assertEqual('HELD #20 fix/topic-20 "owes an evaluate-skill citation"', self.line(lines, "HELD "))
        self.assertTrue(self.line(lines, "PR #20 ").endswith(" Validation FAILURE title-and-body SUCCESS rerun"))
        self.line(lines, "JUDGED #20 ")
        self.assertEqual(
            [
                ["run", "rerun", str(RUN), "--repo", REPOSITORY, "--failed"],
                ["pr", "merge", "21", "--repo", REPOSITORY, "--auto", "--squash"],
                ["pr", "update-branch", "21", "--repo", REPOSITORY],
            ],
            gh.writes(),
        )

    def test_an_armed_pull_request_that_is_held_is_disarmed(self) -> None:
        gh = StubGh([self.held(20)])
        _, lines = self.tick(gh)
        self.assertEqual([["pr", "merge", "20", "--repo", REPOSITORY, "--disable-auto"]], gh.writes())
        self.assertTrue(
            self.line(lines, "PR #20 ").endswith(
                " auto-merge on head aaaaaaa Validation SUCCESS title-and-body SUCCESS disarmed"
            )
        )
        gh = StubGh([self.held(20)])
        _, lines = self.tick(gh, dry_run=True)
        self.assertEqual([], gh.writes())
        self.assertTrue(self.line(lines, "PR #20 ").endswith(" would-disarm"))

    def test_a_disarm_that_fails_is_named(self) -> None:
        status, lines = self.tick(StubGh([self.held(20)], failing=["pr merge"]))
        self.assertEqual(1, status)
        self.assertEqual("PR_FAILED #20 disarm pr merge refused (HTTP 422)", self.line(lines, "PR_FAILED "))

    def test_a_listing_whose_pull_request_has_no_body_ends_the_tick_and_arms_nothing(self) -> None:
        for body in ("absent", None):
            with self.subTest(body=body):
                listed = pull(20, armed=False)
                if body == "absent":
                    del listed["body"]
                else:
                    listed["body"] = body
                gh = StubGh([listed])
                status, lines = self.tick(gh)
                self.assertEqual(1, status)
                self.assertEqual(
                    "FAILED cannot list the open pull requests: GitHub returned a pull request without its body",
                    lines[-1],
                )
                self.assertEqual([], gh.writes())

    def test_only_a_line_of_its_own_holds_and_its_reason_is_flattened(self) -> None:
        self.assertIsNone(shepherd.hold_of("Do not add a Shepherd-hold: line yet"))
        self.assertEqual("no reason given", shepherd.hold_of("Text\nShepherd-hold:\n"))
        self.assertEqual("waits on #1 then #2", shepherd.hold_of("Shepherd-hold:  waits on #1\x85then #2  "))
        # A pull request from another repository is not admitted, held or not.
        _, lines = self.tick(StubGh([self.held(20, cross=True)]))
        self.assertFalse(any(line.startswith("HELD") for line in lines), lines)

    def test_a_hold_line_after_a_lone_cr_holds_the_pull_request_unarmed(self) -> None:
        # Markdown ends a line at a lone CR, so the hold is a line of its own.
        self.assertEqual("owes a citation", shepherd.hold_of("## Summary\rShepherd-hold: owes a citation\r"))
        held = {**pull(20, armed=False), "body": "## Summary\r\rA change.\rShepherd-hold: owes a citation\r"}
        gh = StubGh([held, pull(21, armed=False)])
        _, lines = self.tick(gh)
        self.assertEqual('HELD #20 fix/topic-20 "owes a citation"', self.line(lines, "HELD "))
        self.assertEqual([["pr", "merge", "21", "--repo", REPOSITORY, "--auto", "--squash"]], gh.writes())


class FlatTextTest(FixtureTestCase):
    def test_every_branch_path_and_step_from_github_is_flattened_onto_its_line(self) -> None:
        first, after = self.branches_behind_and_current()
        self.push_branch(after, ODD_BRANCH + "-3")
        gh = StubGh(
            [
                pull(21, state="FAILURE", branch=ODD_BRANCH, files=("tests/validation/odd\u2028name.py",)),
                pull(22, merge="DIRTY", branch=ODD_BRANCH + "-2"),
                pull(23, head=first, branch=ODD_BRANCH + "-3"),
            ],
            runs={RUN: run_view([job("Windows shard 1/4", "timed_out", ODD_STEP)])},
        )
        status, lines = self.tick(gh, dry_run=True)
        self.assertEqual(1, status)
        self.assertEqual("HOLD #21 changes tests/validation/odd name.py", self.line(lines, "HOLD "))
        self.assertEqual(
            f"PR #21 {FLAT_BRANCH} CLEAN auto-merge on head aaaaaaa Validation FAILURE title-and-body SUCCESS none",
            self.line(lines, "PR #21 "),
        )
        self.assertEqual(
            f'DEFECT #21 {FLAT_BRANCH} leg "Windows shard 1/4" check "the leg\'s time limit in Run repository '
            'validation"',
            self.line(lines, "DEFECT "),
        )
        self.assertEqual(
            f"CONFLICT #22 {FLAT_BRANCH}-2 head aaaaaaa merge origin/main and resolve", self.line(lines, "CONFLICT ")
        )
        self.assertEqual(
            f"OUT_OF_STEP #23 {FLAT_BRANCH}-3 head {first[:7]} branch {after[:7]}", self.line(lines, "OUT_OF_STEP ")
        )
        for line in lines:
            self.assertEqual([line], line.splitlines(), repr(line))
            self.assertIsNone(re.search(r"[\x00-\x1f\x7f-\x9f]", line), repr(line))

    def test_a_merged_worktree_path_a_line_cannot_print_as_it_is_is_flattened_onto_its_own_line(self) -> None:
        worktree = self.root / ODD_FOLDER
        git("worktree", "add", "-q", "-b", ODD_BRANCH, str(worktree), directory=self.hub)
        head = git("rev-parse", "HEAD", directory=worktree)
        merged = [{"number": 9, "headRefName": ODD_BRANCH, "headRefOid": head}]
        _, lines = self.tick(StubGh(merged=merged), dry_run=True)
        self.assertEqual(
            [f'MERGED_UNPRINTABLE #9 worktree "{(self.root / FLAT_FOLDER).as_posix()}"'],
            [line for line in lines if line.startswith("MERGED")],
        )
        self.assert_one_line_each(lines)

    def test_a_hub_s_path_and_branch_are_flattened_onto_its_hub_lines(self) -> None:
        # git takes a line separator in a folder's name and in a branch's; the hub is on such a branch, and the record
        # of the previous tick, whose path hub_state names as it is, cannot be read.
        root = self.root / ODD_FOLDER
        HUB_TEMPLATE.copy(root)
        hub = root / "hub"
        git("switch", "-q", "-c", ODD_BRANCH, directory=hub)
        (hub / ".git" / "hub-state.json").write_text("not a record\n", encoding="utf-8")
        flat = (self.root / FLAT_FOLDER / "hub").as_posix()
        line = f'HUB "{flat}" not fast-forwarded: it is on {FLAT_BRANCH}, not main'
        self.assertEqual((line, True), shepherd.hub_line(GitClient(), shepherd.locate(GitClient(), hub), True))
        status, lines = self.tick(StubGh(), directory=hub, dry_run=True)
        self.assertEqual(1, status)
        self.assertEqual(line, self.line(lines, "HUB "))
        differing = [line for line in lines if line.startswith("HUB_DIFFERS")]
        self.assertEqual(f'HUB_DIFFERS "{flat}" it is on {FLAT_BRANCH}, not main', differing[0])
        self.assertTrue(
            differing[1].startswith(
                f'HUB_DIFFERS "{flat}" its record of the previous tick, {flat}/.git/hub-state.json, could not be read: '
            ),
            differing,
        )
        self.assertEqual(2, len(differing), differing)
        self.assert_one_line_each(lines)

    def test_a_linked_worktree_s_path_is_flattened_onto_the_hub_line(self) -> None:
        worktree = self.root / ODD_FOLDER
        git("worktree", "add", "-q", "-b", "fix/elsewhere", str(worktree), directory=self.hub)
        _, lines = self.tick(StubGh(), directory=worktree, dry_run=True)
        self.assertIn(f'linked worktree "{(self.root / FLAT_FOLDER).as_posix()}", so', self.line(lines, "HUB "))
        self.assert_one_line_each(lines)

    def test_a_line_separator_in_origin_s_url_prints_no_repository_line(self) -> None:
        # A GitHub repository's name holds no line separator, so a URL holding one names none, and the tick stops
        # on one FAILED line before any REPOSITORY line.
        git("remote", "set-url", "origin", "https://github.com/owner/re\u2028REPOSITORY forged", directory=self.hub)
        status, lines = self.tick(StubGh())
        self.assertEqual(
            (1, ["FAILED origin names no GitHub repository: https://github.com/owner/re REPOSITORY forged"]),
            (status, lines),
        )

    def assert_one_line_each(self, lines: Sequence[str]) -> None:
        for line in lines:
            self.assertEqual([line], line.splitlines(), repr(line))
            self.assertIsNone(re.search(r"[\x00-\x1f\x7f-\x9f]", line), repr(line))


def legs_finished(finished: int, legs: int, run: int = RUN) -> list[dict[str, Any]]:
    """A head's checks while its run's legs run, `finished` of `legs` of them done."""
    return [
        check_run(f"Windows shard {index}/{legs}", run, status="COMPLETED", conclusion="SUCCESS")
        if index <= finished
        else check_run(f"Windows shard {index}/{legs}", run)
        for index in range(1, legs + 1)
    ]


class UpdateTest(FixtureTestCase):
    def test_one_behind_pull_request_is_updated_the_one_furthest_along_by_a_merge(self) -> None:
        gh = StubGh([pull(14, merge="BEHIND"), pull(11, merge="BEHIND", state="PENDING"), pull(13, merge="BEHIND")])
        _, lines = self.tick(gh)
        self.assertEqual([["pr", "update-branch", "13", "--repo", REPOSITORY]], gh.writes())
        self.assertTrue(self.line(lines, "PR #13 ").endswith(" updated"))
        self.assertTrue(self.line(lines, "PR #11 ").endswith(" next-tick"))
        self.assertTrue(self.line(lines, "PR #14 ").endswith(" next-tick"))
        self.assertFalse(any("--rebase" in call for call in gh.calls))

    def test_among_pending_checks_the_one_with_more_legs_finished_is_updated(self) -> None:
        behind = [pull(number, merge="BEHIND", state="PENDING") for number in (21, 22, 23)]
        behind[0]["statusCheckRollup"] = legs_finished(1, 4)
        behind[1]["statusCheckRollup"] = legs_finished(3, 4)
        behind[2]["statusCheckRollup"] = legs_finished(3, 4)
        gh = StubGh(behind)
        _, lines = self.tick(gh)
        self.assertEqual([["pr", "update-branch", "22", "--repo", REPOSITORY]], gh.writes())
        self.assertEqual(
            ["next-tick", "updated", "next-tick"],
            [self.line(lines, f"PR #{number} ").rsplit(" ", 1)[1] for number in (21, 22, 23)],
        )
        self.assertEqual(0.75, shepherd.required_check(legs_finished(3, 4)).progress)
        # The required check's own entry is no leg, even while it runs.
        running = check_run("Validation")
        self.assertEqual(
            shepherd.Check("PENDING", RUN, 0.75, 9), shepherd.required_check([*legs_finished(3, 4), running])
        )
        self.assertEqual(shepherd.Check("PENDING", RUN, 0.0, 9), shepherd.required_check([running]))
        ended = {**running, "status": "COMPLETED", "conclusion": ""}
        self.assertEqual(shepherd.Check("UNKNOWN", RUN, 1.0, 9), shepherd.required_check([ended]))
        self.assertEqual(
            shepherd.Check("NEUTRAL", RUN, 1.0, 9), shepherd.required_check([{**ended, "conclusion": "neutral"}])
        )

    def test_nothing_is_updated_while_an_armed_current_pull_request_is_green_or_pending(self) -> None:
        for state in ("SUCCESS", "PENDING"):
            with self.subTest(state=state):
                gh = StubGh([pull(12, state=state), pull(13, merge="BEHIND"), pull(14, merge="BEHIND")])
                _, lines = self.tick(gh)
                self.assertEqual([], gh.writes())
                self.assertTrue(self.line(lines, "PR #13 ").endswith(" next-tick"))
                self.assertTrue(self.line(lines, "PR #14 ").endswith(" next-tick"))
        # An unarmed one is armed by the same tick, so it merges next too.
        gh = StubGh([pull(12, armed=False), pull(13, merge="BEHIND")])
        self.tick(gh)
        self.assertEqual([["pr", "merge", "12", "--repo", REPOSITORY, "--auto", "--squash"]], gh.writes())

    def test_a_current_pull_request_that_cannot_merge_next_does_not_stop_the_update(self) -> None:
        held = {**pull(12), "body": "Shepherd-hold: owes a citation"}
        gh = StubGh(
            [held, pull(15, merge="DIRTY"), pull(16, state="MISSING"), pull(17, armed=False), pull(18, merge="BEHIND")],
            failing=["pr merge"],
        )
        _, lines = self.tick(gh)
        self.assertEqual(
            [["pr", "update-branch", "18", "--repo", REPOSITORY]],
            [call for call in gh.writes() if call[1] == "update-branch"],
        )
        self.assertTrue(self.line(lines, "PR #18 ").endswith(" updated"))

    def test_a_current_green_pull_request_github_blocks_is_named_and_holds_no_update(self) -> None:
        # Both required checks passed and the branch is current, so only something else GitHub requires, such as an
        # unresolved review conversation, keeps it from merging: it is not the one that merges next.
        gh = StubGh([pull(12, merge="BLOCKED"), pull(13, merge="BEHIND")])
        status, lines = self.tick(gh)
        self.assertEqual(1, status)
        self.assertEqual([["pr", "update-branch", "13", "--repo", REPOSITORY]], gh.writes())
        self.assertEqual(
            "MERGE_BLOCKED #12 fix/topic-12 head aaaaaaa both required checks passed",
            self.line(lines, "MERGE_BLOCKED "),
        )
        self.assertTrue(self.line(lines, "PR #13 ").endswith(" updated"))

    def test_a_blocked_pull_request_whose_branch_cannot_print_as_it_is_is_named_unprintable_after_it(self) -> None:
        # The skill messages the session holding the branch for a MERGE_BLOCKED line, which a printed name would miss.
        hidden = "fix/zero" + chr(0x200D) + "width"
        status, lines = self.tick(StubGh([pull(12, merge="BLOCKED", branch=hidden)]))
        self.assertEqual(1, status)
        blocked = self.line(lines, "MERGE_BLOCKED #12 ")
        self.assertEqual("UNPRINTABLE_BRANCH #12 fix/zero" + chr(92) + "u200dwidth", lines[lines.index(blocked) + 1])

    def test_a_blocked_pull_request_whose_required_check_runs_still_merges_next(self) -> None:
        # GitHub blocks a merge while a required check runs, so that pull request still merges once it passes.
        for state, text in (("PENDING", "SUCCESS"), ("SUCCESS", "PENDING")):
            with self.subTest(state=state, text=text):
                gh = StubGh([pull(12, merge="BLOCKED", state=state, text=text), pull(13, merge="BEHIND")])
                status, lines = self.tick(gh)
                self.assertEqual(0, status)
                self.assertEqual([], gh.writes())
                self.assertFalse(any(line.startswith("MERGE_BLOCKED") for line in lines))
                self.assertTrue(self.line(lines, "PR #13 ").endswith(" next-tick"))

    def test_a_held_pull_request_github_blocks_is_not_named_blocked(self) -> None:
        held = {**pull(12, merge="BLOCKED", armed=False), "body": "Shepherd-hold: owes a citation"}
        status, lines = self.tick(StubGh([held]))
        self.assertEqual(0, status)
        self.assertFalse(any(line.startswith("MERGE_BLOCKED") for line in lines))

    def test_a_behind_pull_request_that_is_not_armed_is_not_updated(self) -> None:
        held = {**pull(10, merge="BEHIND"), "body": "Shepherd-hold: owes a citation"}
        gh = StubGh([held, pull(11, merge="BEHIND", armed=False)], failing=["pr merge"])
        _, lines = self.tick(gh)
        self.assertEqual([], [call for call in gh.writes() if call[1] == "update-branch"])
        self.assertTrue(self.line(lines, "PR #10 ").endswith(" none"))
        self.assertTrue(self.line(lines, "PR #11 ").endswith(" none"))

    def test_a_behind_pull_request_whose_check_is_red_or_missing_is_not_updated(self) -> None:
        gh = StubGh(
            [pull(10, merge="BEHIND", state="MISSING"), pull(11, merge="BEHIND", state="CANCELLED")],
            runs={RUN: run_view([], conclusion="cancelled", attempt=2)},
        )
        _, lines = self.tick(gh)
        self.assertEqual([], [call for call in gh.writes() if call[1] == "update-branch"])
        self.assertTrue(self.line(lines, "PR #10 ").endswith(" none"))

    def test_a_pull_request_changing_the_policies_holds_every_other_update_but_its_own(self) -> None:
        gh = StubGh(
            [
                pull(10, merge="BEHIND"),
                pull(11, merge="BEHIND", files=("docs/a.md", "tests/validation/job_selection.py")),
                pull(12, merge="BEHIND"),
            ]
        )
        _, lines = self.tick(gh)
        self.assertEqual("HOLD #11 changes tests/validation/job_selection.py", self.line(lines, "HOLD "))
        self.assertEqual([["pr", "update-branch", "11", "--repo", REPOSITORY]], gh.writes())
        self.assertTrue(self.line(lines, "PR #10 ").endswith(" held"))
        self.assertTrue(self.line(lines, "PR #12 ").endswith(" held"))

    def test_a_pull_request_changing_the_runner_holds_the_updates_too(self) -> None:
        gh = StubGh([pull(10, merge="BEHIND"), pull(11, files=("tests/run_validation.py",))])
        _, lines = self.tick(gh)
        self.assertEqual("HOLD #11 changes tests/run_validation.py", self.line(lines, "HOLD "))
        self.assertEqual([], gh.writes())
        self.assertTrue(self.line(lines, "PR #10 ").endswith(" held"))

    def test_a_pull_request_whose_merge_state_is_unknown_is_updated_when_git_shows_it_behind(self) -> None:
        first, after = self.branches_behind_and_current()
        self.push_branch(first, "fix/topic-41")
        self.push_branch(after, "fix/topic-42")
        gh = StubGh(
            [
                pull(41, merge="UNKNOWN", head=first),
                # Neither may merge next, so neither stops the update.
                pull(42, merge="UNKNOWN", head=after, state="MISSING"),
                pull(43, merge="UNKNOWN", head="c" * 40, state="MISSING"),
            ]
        )
        status, lines = self.tick(gh)
        self.assertEqual(0, status)
        self.assertEqual([["pr", "update-branch", "41", "--repo", REPOSITORY]], gh.writes())
        self.assertEqual(
            f"PR #41 fix/topic-41 UNKNOWN auto-merge on head {first[:7]} Validation SUCCESS title-and-body SUCCESS "
            "updated",
            self.line(lines, "PR #41 "),
        )
        self.assertTrue(self.line(lines, "PR #42 ").endswith(" none"))
        self.assertTrue(self.line(lines, "PR #43 ").endswith(" none"))

    def test_a_dry_run_reads_an_unknown_merge_state_from_the_fetched_heads(self) -> None:
        first, _ = self.branches_behind_and_current()
        gh = StubGh([pull(41, merge="UNKNOWN", head=first)])
        _, lines = self.tick(gh, dry_run=True)
        self.assertEqual([], gh.writes())
        self.assertTrue(self.line(lines, "PR #41 ").endswith(" would-update"))

    def test_a_holding_path_past_the_first_hundred_files_gh_lists_holds_the_updates(self) -> None:
        files = [f"docs/page-{index}.md" for index in range(150)]
        files[120] = "tests/validation/job_selection.py"
        gh = StubGh([pull(10, merge="BEHIND"), pull(11, files=files)], pages={11: files})
        _, lines = self.tick(gh)
        self.assertEqual("HOLD #11 changes tests/validation/job_selection.py", self.line(lines, "HOLD "))
        self.assertEqual([], gh.writes())
        self.assertTrue(self.line(lines, "PR #10 ").endswith(" held"))

    def test_a_pull_request_renaming_a_file_out_of_a_holding_path_holds_the_updates(self) -> None:
        # gh's listing names a renamed file by the path it leaves alone, so the earlier path is read from GitHub's
        # files endpoint, which names both.
        for held, moved in (
            ("tests/validation/job_selection.py", "tools/job_selection.py"),
            ("tests/run_validation.py", "tools/run_validation.py"),
        ):
            with self.subTest(held=held):
                renamed = {"filename": moved, "previous_filename": held, "status": "renamed"}
                gh = StubGh(
                    [pull(10, merge="BEHIND"), pull(11, files=("docs/a.md", moved), renamed=(moved,))],
                    pages={11: ["docs/a.md", renamed]},
                )
                _, lines = self.tick(gh)
                self.assertEqual(f"HOLD #11 changes {held}", self.line(lines, "HOLD "))
                self.assertEqual([], gh.writes())
                self.assertTrue(self.line(lines, "PR #10 ").endswith(" held"))

    def test_a_copy_or_a_rename_outside_the_holding_paths_holds_nothing(self) -> None:
        for case, entry in (
            ("a rename", {"filename": "docs/b.md", "previous_filename": "docs/a.md", "status": "renamed"}),
            (
                "a copy of a policy",
                {"filename": "tools/x.py", "previous_filename": "tests/validation/x.py", "status": "copied"},
            ),
        ):
            with self.subTest(case=case):
                # The listing names a rename, so the tick reads the pages, which judge the entry.
                gh = StubGh(
                    [pull(10, merge="BEHIND"), pull(11, files=(entry["filename"],), renamed=(entry["filename"],))],
                    pages={11: [entry]},
                )
                _, lines = self.tick(gh)
                self.assertEqual([], [line for line in lines if line.startswith("HOLD ")])
                self.assertFalse(self.line(lines, "PR #10 ").endswith(" held"), lines)

    def test_a_pull_request_whose_pages_still_list_fewer_files_than_it_changes_ends_the_tick(self) -> None:
        files = [f"docs/page-{index}.md" for index in range(150)]
        gh = StubGh([pull(10, merge="BEHIND"), pull(11, files=files)], pages={11: files[:149]})
        status, lines = self.tick(gh)
        self.assertEqual(1, status)
        self.assertEqual(
            "FAILED cannot list the open pull requests: pull request #11 lists 149 of the 150 files it changes",
            lines[-1],
        )
        self.assertEqual([], gh.writes())

    def test_a_cut_listing_whose_files_cannot_be_read_whole_ends_the_tick_with_no_write(self) -> None:
        files = [f"docs/page-{index}.md" for index in range(150)]
        # Each case's file pages, its pull request's own answer by number, and the refusal it ends the tick with.
        cases: dict[str, tuple[Any, dict[int, Any], str]] = {
            "pages not a list": (
                {"files": "docs/a.md"},
                {},
                "GitHub returned a pull request's file pages that are not a list",
            ),
            "entry without its filename": (
                [[{"filename": path} for path in files[:100]], [{"status": "added"}]],
                {},
                "GitHub returned a pull request file without its filename",
            ),
            "head moved": (
                files,
                {11: "c" * 40},
                "pull request #11 moved from aaaaaaa to ccccccc while its files were read",
            ),
            "a page that is not a list of objects": (
                [["docs/a.md"]],
                {},
                "GitHub returned a pull request's files that is not a list of objects",
            ),
            "a filename that is not text": (
                [[{"filename": 5}]],
                {},
                "GitHub returned a pull request file without its filename",
            ),
            "an empty filename": ([[{"filename": ""}]], {}, "GitHub returned a pull request file without its filename"),
            "a file without its status": (
                [[{"filename": "tools/x.py"}]],
                {},
                "GitHub returned a pull request file without its status",
            ),
            "a status that is not text": (
                [[{"filename": "tools/x.py", "status": ["renamed"]}]],
                {},
                "GitHub returned a pull request file whose status is not text",
            ),
            "a status GitHub does not name": (
                [[{"filename": "tools/x.py", "status": "moved"}]],
                {},
                "GitHub returned a pull request file whose status GitHub does not name",
            ),
            "a renamed file without its earlier path": (
                [[{"filename": "tools/x.py", "status": "renamed"}]],
                {},
                "GitHub returned a renamed pull request file without its previous_filename",
            ),
            "an earlier path that is not text": (
                [[{"filename": "tools/x.py", "status": "renamed", "previous_filename": 5}]],
                {},
                "GitHub returned a renamed pull request file without its previous_filename",
            ),
            "an empty earlier path": (
                [[{"filename": "tools/x.py", "status": "renamed", "previous_filename": ""}]],
                {},
                "GitHub returned a renamed pull request file without its previous_filename",
            ),
            "head without its sha": (files, {11: {"head": {}}}, "GitHub returned a pull request without its head"),
            "an empty head sha": (files, {11: ""}, "GitHub returned a pull request without its head"),
            "a head that is not an object": (
                files,
                {11: {"head": "aaaaaaa"}},
                "GitHub returned a pull request without its head",
            ),
            "a pull request that is not an object": (
                files,
                {11: []},
                "GitHub returned a pull request without its head",
            ),
        }
        for case, (pages, moved, reason) in cases.items():
            with self.subTest(case=case):
                gh = StubGh(
                    [pull(10, merge="BEHIND", armed=False), pull(11, files=files)], pages={11: pages}, moved=moved
                )
                status, lines = self.tick(gh)
                self.assertEqual(1, status)
                self.assertEqual(f"FAILED cannot list the open pull requests: {reason}", lines[-1])
                self.assertEqual([], gh.writes())

    def test_a_pull_request_the_tick_does_not_admit_has_no_files_read_past_the_listing(self) -> None:
        files = [f"docs/page-{index}.md" for index in range(150)]
        files[120] = "tests/validation/job_selection.py"
        for case, listed in (
            ("from a fork", pull(11, files=files, cross=True)),
            ("onto another branch", pull(11, files=files, base="release")),
        ):
            with self.subTest(case=case):
                # Pages that would refuse: a fork's author controls them, and they must not end the tick.
                gh = StubGh([pull(10, merge="BEHIND"), listed], pages={11: files[:149]})
                status, lines = self.tick(gh)
                self.assertNotIn("FAILED", " ".join(lines))
                self.assertEqual([], [call for call in gh.calls if call[1] == "api"])
                self.assertEqual([], [line for line in lines if line.startswith("HOLD ")])
                self.assertEqual([["pr", "update-branch", "10", "--repo", REPOSITORY]], gh.writes())
                self.assertTrue(any(line.startswith("NOT_ADMITTED #11 ") for line in lines), lines)
                self.assertEqual(1, status)

    def test_a_listing_that_holds_every_file_reads_no_page(self) -> None:
        # Every kind of change gh's listing names but a rename leaves the file at the one path the listing names.
        for change in ("ADDED", "CHANGED", "COPIED", "DELETED", "MODIFIED"):
            with self.subTest(change=change):
                listed = pull(11, files=[f"docs/page-{index}.md" for index in range(100)])
                for entry in listed["files"]:
                    entry["changeType"] = change
                gh = StubGh([listed])
                self.tick(gh)
                self.assertEqual([], [call for call in gh.calls if call[1] == "api"])


class TextCheckTest(FixtureTestCase):
    """The required check of the pull request's title and body, beside Validation: read from the newest run of its
    workflow on the head, named on the pull request's line, and a red one judged as the author's to fix, never rerun."""

    def test_its_state_is_named_on_the_pull_requests_line(self) -> None:
        for text in ("SUCCESS", "PENDING", "MISSING"):
            with self.subTest(text=text):
                gh = StubGh([pull(50, text=text)])
                status, lines = self.tick(gh)
                self.assertEqual(0, status)
                self.assertEqual(
                    f"PR #50 fix/topic-50 CLEAN auto-merge on head aaaaaaa Validation SUCCESS title-and-body {text} "
                    "none",
                    self.line(lines, "PR #50 "),
                )
                self.assertFalse(any(line.startswith("DEFECT") for line in lines))

    def test_a_red_check_is_a_defect_named_by_its_first_failing_check_and_never_rerun(self) -> None:
        log = failed_log(extra=["FAIL: test_the_pull_request_title_opens_with_a_known_type (x.Title)"])
        gh = StubGh([pull(51, text="FAILURE")], logs={TEXT_JOB: log})
        status, lines = self.tick(gh)
        self.assertEqual(1, status)
        self.assertEqual(
            f'DEFECT #51 fix/topic-51 leg "{TEXT_CHECK}" check "test_the_pull_request_title_opens_with_a_known_type"',
            self.line(lines, "DEFECT "),
        )
        self.assertEqual([], gh.writes())
        self.assertIn(
            ["run", "view", "--repo", REPOSITORY, "--job", str(TEXT_JOB), "--log-failed"], [c[1:] for c in gh.calls]
        )
        self.assertFalse(any(line.startswith(("RERUN", "JUDGED")) for line in lines))

    def test_a_red_check_whose_log_names_no_check_is_still_the_authors(self) -> None:
        gh = StubGh([pull(52, text="FAILURE")], logs={TEXT_JOB: "##[error]The base changed.\n"})
        status, lines = self.tick(gh)
        self.assertEqual(1, status)
        self.assertEqual(
            f'DEFECT #52 fix/topic-52 leg "{TEXT_CHECK}" check "its log names no check"', self.line(lines, "DEFECT ")
        )
        self.assertEqual([], gh.writes())

    def test_a_red_check_whose_url_names_no_job_is_still_a_defect(self) -> None:
        listed = pull(54, text="FAILURE")
        jobless = f"https://github.com/{REPOSITORY}/actions/runs/{TEXT_RUN}"
        listed["statusCheckRollup"] = [
            {**entry, "detailsUrl": jobless} if entry.get("workflowName") == TEXT_CHECK else entry
            for entry in listed["statusCheckRollup"]
        ]
        gh = StubGh([listed])
        status, lines = self.tick(gh)
        self.assertEqual(1, status)
        self.assertEqual(
            f'DEFECT #54 fix/topic-54 leg "{TEXT_CHECK}" check "the check names no job"', self.line(lines, "DEFECT ")
        )
        self.assertEqual([], [call for call in gh.calls if call[1:3] == ["run", "view"]])
        self.assertEqual([], gh.writes())
        self.assertFalse(any(line.startswith(("RERUN", "JUDGED")) for line in lines))

    def test_a_log_that_cannot_be_read_fails_the_judgement_alone(self) -> None:
        gh = StubGh([pull(53, text="FAILURE")], failing=["run view"])
        status, lines = self.tick(gh)
        self.assertEqual(1, status)
        self.assertTrue(self.line(lines, "PR_FAILED #53 judge ").startswith("PR_FAILED #53 judge "))
        self.assertFalse(any(line.startswith("DEFECT") for line in lines))

    def test_the_newest_run_of_its_workflow_is_the_one_read(self) -> None:
        older = text_check("FAILURE", TEXT_RUN - 1, TEXT_JOB - 1)
        self.assertEqual(
            shepherd.Check("SUCCESS", TEXT_RUN, 1.0, TEXT_JOB),
            shepherd.required_check([older, text_check("SUCCESS"), *rollup(text="MISSING")], TEXT_CHECK),
        )
        self.assertEqual(
            shepherd.Check("PENDING", TEXT_RUN, 0.0, TEXT_JOB),
            shepherd.required_check([older, text_check("PENDING")], TEXT_CHECK),
        )
        self.assertEqual(shepherd.Check("MISSING", None), shepherd.required_check(rollup(text="MISSING"), TEXT_CHECK))
        # Validation's state is read from its own workflow's runs alone.
        self.assertEqual("SUCCESS", shepherd.required_check(rollup(text="FAILURE")).state)

    def test_a_behind_pull_request_with_a_red_check_is_not_updated_nor_holds_another(self) -> None:
        gh = StubGh(
            [pull(54, text="FAILURE"), pull(55, merge="BEHIND"), pull(56, merge="BEHIND", text="FAILURE")],
            logs={TEXT_JOB: failed_log()},
        )
        _, lines = self.tick(gh)
        self.assertEqual([["pr", "update-branch", "55", "--repo", REPOSITORY]], gh.writes())
        self.assertTrue(self.line(lines, "PR #56 ").endswith(" none"))
        # A missing one, as on a pull request opened before the workflow, is updated, which brings the workflow in.
        gh = StubGh([pull(57, merge="BEHIND", text="MISSING")])
        self.tick(gh)
        self.assertEqual([["pr", "update-branch", "57", "--repo", REPOSITORY]], gh.writes())


class OutOfStepTest(FixtureTestCase):
    def test_a_recorded_head_behind_its_branch_is_named_and_neither_judged_nor_updated(self) -> None:
        first, after = self.branches_behind_and_current()
        self.push_branch(after, "fix/topic-44")
        self.push_branch(first, "fix/topic-45")
        gh = StubGh(
            [pull(44, merge="BEHIND", state="FAILURE", head=first), pull(45, merge="BEHIND", head=first)],
            runs={RUN: run_view([job("Windows shard 2/4", "cancelled", None)], head=first)},
        )
        status, lines = self.tick(gh)
        self.assertEqual(1, status)
        self.assertEqual(
            f"OUT_OF_STEP #44 fix/topic-44 head {first[:7]} branch {after[:7]}", self.line(lines, "OUT_OF_STEP ")
        )
        self.assertEqual([["pr", "update-branch", "45", "--repo", REPOSITORY]], gh.writes())
        self.assertTrue(self.line(lines, "PR #44 ").endswith(" none"))
        self.assertFalse(any(line.startswith(("JUDGED", "RERUN", "WOULD_RERUN", "DEFECT")) for line in lines))
        self.assertFalse(any(call[1:3] == ["run", "view"] for call in gh.calls))

    def test_a_stale_head_whose_branch_a_line_cannot_print_as_it_is_is_named_unprintable_after_it(self) -> None:
        # The skill messages the session holding the OUT_OF_STEP branch, which would be looked for by another name.
        hidden = "fix/zero" + chr(0x200D) + "width"
        shown = "fix/zero" + chr(92) + "u200dwidth"
        first, after = self.branches_behind_and_current()
        self.push_branch(after, hidden)
        status, lines = self.tick(StubGh([pull(47, merge="BEHIND", head=first, branch=hidden)]))
        self.assertEqual(1, status)
        stale = self.line(lines, "OUT_OF_STEP #47 ")
        self.assertEqual(f"OUT_OF_STEP #47 {shown} head {first[:7]} branch {after[:7]}", stale)
        self.assertEqual(f"UNPRINTABLE_BRANCH #47 {shown}", lines[lines.index(stale) + 1])
        self.assertEqual(1, sum(line.startswith("UNPRINTABLE_BRANCH") for line in lines))

    def test_a_branch_from_another_repository_is_not_compared_with_origin_s(self) -> None:
        first, after = self.branches_behind_and_current()
        self.push_branch(after, "fix/topic-46")
        _, lines = self.tick(StubGh([pull(46, head=first, cross=True)]), dry_run=True)
        self.line(lines, "NOT_ADMITTED #46 ")
        self.assertFalse(any(line.startswith("OUT_OF_STEP") for line in lines))

    def test_origin_s_branches_that_cannot_be_read_end_the_tick(self) -> None:
        missing = "https://github.com/owner/missing"
        git("remote", "set-url", "origin", missing, directory=self.hub)
        git("config", f"url.{(self.root / 'missing.git').as_posix()}.insteadOf", missing, directory=self.hub)
        status, lines = self.tick(StubGh([pull(47)]), dry_run=True)
        self.assertEqual(1, status)
        self.assertTrue(lines[-1].startswith("FAILED cannot read origin's branches: "), lines)


class ShapeTest(unittest.TestCase):
    """What GitHub returns in a shape the shepherd does not know is the malformed error naming it, never a verdict."""

    @override
    def setUp(self) -> None:
        self.commands: list[list[str]] = []

    def malformed(self, reason: str, call: Callable[..., object], *arguments: object) -> None:
        with self.assertRaises(GitHubError) as raised:
            call(*arguments)
        self.assertEqual(("malformed", f"GitHub returned {reason}"), (raised.exception.kind, str(raised.exception)))

    def test_a_pull_request_member_of_another_kind_is_malformed(self) -> None:
        listed = pull(20)
        check = rollup("FAILURE")[1]
        cases = {
            "number": (True, "a pull request whose number is not an integer"),
            "number ": ("20", "a pull request whose number is not an integer"),
            "number  ": (None, "a pull request without its number, branch, or head"),
            "headRefName ": (None, "a pull request without its number, branch, or head"),
            "headRefOid ": (None, "a pull request without its number, branch, or head"),
            "headRefName": (["fix/topic-20"], "a pull request whose headRefName is not text"),
            "headRefOid": (7, "a pull request whose headRefOid is not text"),
            "files": ("docs/a.md", "a pull request's files that is not a list of objects"),
            "files ": ([{"additions": 1}], "a pull request file without its path"),
            "files  ": ([{"path": "docs/a.md"}], "a pull request file without its changeType"),
            "files   ": ([{"path": "docs/a.md", "changeType": None}], "a pull request file without its changeType"),
            "files    ": (
                [{"path": "docs/a.md", "changeType": ["RENAMED"]}],
                "a pull request file whose changeType is not text",
            ),
            "files     ": (
                [{"path": "docs/a.md", "changeType": "MOVED"}],
                "a pull request file whose changeType GitHub does not name",
            ),
            "isDraft": ("true", "a pull request whose isDraft is not a boolean"),
            "isCrossRepository": (1, "a pull request whose isCrossRepository is not a boolean"),
            "autoMergeRequest": ("SQUASH", "a pull request whose autoMergeRequest is not an object"),
            "mergeStateStatus": ({"state": "CLEAN"}, "a pull request whose mergeStateStatus is not text"),
            "body": (["Closes #1"], "a pull request whose body is not text"),
            "statusCheckRollup": ("FAILURE", "a check rollup that is not a list of objects"),
            "statusCheckRollup ": ([{**check, "name": 5}], "a check whose name is not text"),
            "statusCheckRollup  ": ([{**check, "detailsUrl": 1}], "a check whose detailsUrl is not text"),
            "statusCheckRollup   ": ([{**check, "conclusion": {"value": 1}}], "a check whose conclusion is not text"),
        }
        for key, (value, reason) in cases.items():
            with self.subTest(member=key, value=value):
                self.malformed(reason, shepherd.pull_of, {**listed, key.strip(): value})

    def test_a_pull_request_without_its_admission_or_draft_member_is_malformed(self) -> None:
        reason = "a pull request without its isCrossRepository or isDraft"
        for key in ("isCrossRepository", "isDraft"):
            with self.subTest(member=key, value=None):
                self.malformed(reason, shepherd.pull_of, {**pull(20), key: None})
            with self.subTest(member=key, value="absent"):
                listed = pull(20)
                del listed[key]
                self.malformed(reason, shepherd.pull_of, listed)
        found = shepherd.pull_of(pull(20, cross=True, draft=True))
        self.assertEqual((True, True), (found.cross_repository, found.draft))

    def test_null_auto_merge_and_status_checks_and_an_empty_body_read_as_none(self) -> None:
        found = shepherd.pull_of({**pull(20, armed=False), "statusCheckRollup": None, "body": ""})
        self.assertEqual((False, shepherd.Check("MISSING", None), None), (found.armed, found.check, found.hold))

    def test_a_pull_request_member_the_listing_leaves_out_or_nulls_is_malformed_never_a_default(self) -> None:
        # Each member pull_of reads, written out here rather than read from PULL_FIELDS, with what an absent member
        # and a null one are refused as, or None where GitHub reports null for "none" and null reads as none.
        unpinned = "a pull request without its number, branch, or head"
        admission = "a pull request without its isCrossRepository or isDraft"
        files = "a pull request's files that is not a list of objects"
        catalogue: dict[str, tuple[str, str | None]] = {
            "number": (unpinned, unpinned),
            "headRefName": (unpinned, unpinned),
            "headRefOid": (unpinned, unpinned),
            "isCrossRepository": (admission, admission),
            "isDraft": (admission, admission),
            "mergeStateStatus": (
                "a pull request without its mergeStateStatus",
                "a pull request without its mergeStateStatus",
            ),
            "autoMergeRequest": ("a pull request without its autoMergeRequest", None),
            "files": (files, files),
            "statusCheckRollup": ("a pull request without its statusCheckRollup", None),
            "body": ("a pull request without its body", "a pull request without its body"),
            "baseRefName": ("a pull request without its baseRefName", "a pull request without its baseRefName"),
            "changedFiles": ("a pull request without its changedFiles", "a pull request without its changedFiles"),
        }
        self.assertEqual(set(catalogue), set(shepherd.PULL_FIELDS.split(",")))
        for key, (absent, null) in catalogue.items():
            with self.subTest(member=key, value="absent"):
                listed = pull(20, armed=False)
                del listed[key]
                self.malformed(absent, shepherd.pull_of, listed)
            with self.subTest(member=key, value=None):
                if null is None:
                    shepherd.pull_of({**pull(20, armed=False), key: None})
                else:
                    self.malformed(null, shepherd.pull_of, {**pull(20, armed=False), key: None})

    def test_a_nameless_leg_is_named_so(self) -> None:
        nameless = {
            key: value for key, value in job("unused", "failure", failed_step="Set up job").items() if key != "name"
        }
        found = shepherd.pull_of(pull(20, state="FAILURE"))
        judged = shepherd.judge(
            self.client(run_view([nameless]), [{"databaseId": RUN, "attempt": 1}]), "owner/repo", found, RUN
        )
        self.assertEqual((1, "unnamed leg", "service"), (judged.attempt, judged.leg, judged.reason))

    def test_a_check_run_member_the_rollup_leaves_out_is_malformed_never_a_default(self) -> None:
        # Each member required_check reads of a check run, written out here: those GitHub never reports empty are
        # refused empty too; gh reports an unfinished conclusion and an unstarted start as text it may leave empty.
        catalogue = {
            "__typename": False,
            "name": False,
            "workflowName": False,
            "status": False,
            "detailsUrl": False,
            "conclusion": True,
            "startedAt": True,
        }
        for key, empty_reads in catalogue.items():
            refused = [None, "absent", *([] if empty_reads else [""])]
            for value in refused:
                with self.subTest(member=key, value=value):
                    entry = check_run("Validation", status="COMPLETED", conclusion="SUCCESS")
                    if value == "absent":
                        del entry[key]
                    else:
                        entry[key] = value
                    self.malformed(f"a check without its {key}", shepherd.required_check, [entry])
            if empty_reads:
                with self.subTest(member=key, value=""):
                    shepherd.required_check([{**check_run("Validation"), key: ""}])

    def test_a_check_whose_status_is_missing_is_malformed_not_pending(self) -> None:
        # Read as PENDING, it would let the shepherd update the branch and ask for the pre-merge review.
        for value in ("absent", None):
            with self.subTest(value=value):
                entry = check_run("Validation")
                if value == "absent":
                    del entry["status"]
                else:
                    entry["status"] = value
                self.malformed("a check without its status", shepherd.required_check, [entry])

    def test_a_newer_run_missing_its_url_or_workflow_never_hides_behind_an_older_passing_run(self) -> None:
        older = rollup("SUCCESS", run=5)
        self.assertEqual(shepherd.Check("SUCCESS", 5, 1.0, 9), shepherd.required_check(older))
        newer = check_run("Validation", 6, status="COMPLETED", conclusion="FAILURE")
        self.assertEqual("FAILURE", shepherd.required_check([*older, newer]).state)
        for key in ("detailsUrl", "workflowName"):
            with self.subTest(member=key):
                cut = {name: value for name, value in newer.items() if name != key}
                self.malformed(f"a check without its {key}", shepherd.required_check, [*older, cut])
        nameless = {**newer, "detailsUrl": "https://github.com/owner/repo/checks/6"}
        self.malformed("a Validation check whose URL names no run", shepherd.required_check, [*older, nameless])
        oversized = text_check("FAILURE", TEXT_RUN, TEXT_JOB)
        oversized["detailsUrl"] = f"https://github.com/{REPOSITORY}/actions/runs/{TEXT_RUN}/job/{'9' * 4301}"
        self.malformed("a job id that is too long", shepherd.required_check, [oversized], TEXT_CHECK)

    def test_the_recorded_rollup_reads_its_newest_validation_run(self) -> None:
        # The newer run's legs are running and one of them finished; without them, the older run's required check.
        recorded = [dict(entry) for entry in RECORDED_ROLLUP]
        self.assertEqual(shepherd.Check("PENDING", 41539269343, 1 / 3), shepherd.required_check(recorded))
        found = shepherd.pull_of({**pull(20), "statusCheckRollup": recorded})
        self.assertEqual(shepherd.Check("PENDING", 41539269343, 1 / 3), found.check)
        older = [entry for entry in recorded if "/41539269343/" not in entry["detailsUrl"]]
        self.assertEqual(shepherd.Check("FAILURE", 41537256430, 1.0, 125596181735), shepherd.required_check(older))

    def test_a_check_no_workflow_reports_neither_satisfies_nor_blocks_the_required_check(self) -> None:
        # The recorded code scanning check, under its own name and under the required check's, with each URL an app
        # may give a check run, never an Actions run's page: the required check reads as it would without it.
        urls: dict[str, str | None] = {
            "its check run": CODE_SCANNING["detailsUrl"],
            "a checks page": "https://github.com/owner/repo/checks/6",
            "another host's Actions path": "https://ci.example.com/owner/repo/actions/runs/6",
            "empty": "",
            "null": None,
        }
        for name in ("CodeQL", shepherd.REQUIRED_CHECK):
            for conclusion in ("SUCCESS", "FAILURE"):
                for form, url in urls.items():
                    entry = {**CODE_SCANNING, "name": name, "conclusion": conclusion, "detailsUrl": url}
                    for state in ("SUCCESS", "FAILURE", "PENDING", "MISSING"):
                        with self.subTest(name=name, conclusion=conclusion, url=form, state=state):
                            alone = shepherd.required_check(rollup(state))
                            self.assertEqual(alone, shepherd.required_check([entry, *rollup(state)]))
        absent = {key: value for key, value in CODE_SCANNING.items() if key != "detailsUrl"}
        self.malformed("a check without its detailsUrl", shepherd.required_check, [absent])

    def test_an_empty_workflow_on_an_actions_run_page_is_malformed_never_passed_over(self) -> None:
        # Passed over, a newer run whose workflowName gh left empty would leave the older passing run to be read.
        older = rollup("SUCCESS", run=5)
        for page in ("/actions/runs/6", "/actions/runs/6/job/9", "/actions/runs/6?pr=20", "/actions/runs/6#step"):
            for name in (shepherd.REQUIRED_CHECK, "Validation on Linux", "Analyze (python)"):
                with self.subTest(page=page, name=name):
                    newer = check_run(name, 6, workflowName="", detailsUrl=f"https://github.com/owner/repo{page}")
                    self.malformed("a check without its workflowName", shepherd.required_check, [*older, newer])

    def test_a_commit_status_is_passed_over_and_a_check_of_another_kind_is_malformed(self) -> None:
        status = {"__typename": "StatusContext", "context": "ci/other", "state": "FAILURE"}
        self.assertEqual(shepherd.Check("SUCCESS", RUN, 1.0, 9), shepherd.required_check([status, *rollup("SUCCESS")]))
        other = {**check_run("Validation"), "__typename": "Annotation"}
        self.malformed("a check of a kind the shepherd does not know, 'Annotation'", shepherd.required_check, [other])

    def test_an_empty_branch_head_or_base_is_malformed(self) -> None:
        # An empty branch matched no branch on origin, so out_of_step read the pull request as in step.
        unpinned = "a pull request without its number, branch, or head"
        for key, reason in (
            ("headRefName", unpinned),
            ("headRefOid", unpinned),
            ("baseRefName", "a pull request without its baseRefName"),
        ):
            with self.subTest(member=key):
                self.malformed(reason, shepherd.pull_of, {**pull(20), key: ""})

    def test_an_empty_merge_state_is_malformed(self) -> None:
        # GitHub's merge states have no empty member; read as one, it would skip is_behind's ancestry probe.
        self.malformed(
            "a pull request without its mergeStateStatus", shepherd.pull_of, {**pull(20), "mergeStateStatus": ""}
        )

    def test_a_run_or_leg_member_that_decides_a_rerun_is_malformed_absent_or_null(self) -> None:
        failed = job("Linux shard 1/4", "failure", failed_step="Set up job")
        found = shepherd.pull_of(pull(20, state="FAILURE"))
        for value in ("absent", None):
            with self.subTest(member="attempt", value=value):
                run = run_view([failed])
                if value == "absent":
                    del run["attempt"]
                else:
                    run["attempt"] = value
                client = self.client(run, [{"databaseId": RUN, "attempt": 1}])
                self.malformed("a workflow run without its attempt", shepherd.judge, client, "owner/repo", found, RUN)
            with self.subTest(member="conclusion", value=value):
                run = run_view([failed])
                leg = dict(failed)
                if value == "absent":
                    del run["conclusion"]
                    del leg["conclusion"]
                else:
                    run["conclusion"] = leg["conclusion"] = value
                client = self.client(run, [{"databaseId": RUN, "attempt": 1}])
                self.malformed(
                    "a workflow run without its conclusion", shepherd.judge, client, "owner/repo", found, RUN
                )
                client = self.client(run_view([leg]), [{"databaseId": RUN, "attempt": 1}])
                self.malformed("a job without its conclusion", shepherd.judge, client, "owner/repo", found, RUN)

    def test_a_failed_validation_leg_reads_its_log_by_the_job_id(self) -> None:
        failed = job("Linux shard 1/4", "failure", number=8)
        found = shepherd.pull_of(pull(20, state="FAILURE"))
        shepherd.judge(self.client(run_view([failed]), [{"databaseId": RUN, "attempt": 1}]), "owner/repo", found, RUN)
        logs = [command for command in self.commands if "--log-failed" in command]
        self.assertEqual(
            [["run", "view", "--repo", "owner/repo", "--job", "8", "--log-failed"]], [log[-7:] for log in logs]
        )

    def client(self, run: object = None, runs: Sequence[object] = ()) -> GitHubClient:
        """gh answering a run view with `run`, a run listing with `runs`, and a failed leg's log with nothing."""

        def answer(command: Sequence[str]) -> CommandResult:
            self.commands.append(list(command))
            if "--log-failed" in command:
                return CommandResult(0, "", "")
            return CommandResult(0, json.dumps(run if "view" in command else list(runs)), "")

        return GitHubClient(answer, backoff=NO_WAIT)

    def test_a_workflow_run_member_of_another_kind_is_malformed(self) -> None:
        failed = job("Linux shard 1/4", "failure")
        cases: list[tuple[dict[str, Any], str]] = [
            ({"jobs": None}, "a workflow run's jobs that is not a list of objects"),
            ({"jobs": []}, "a workflow run that lists no jobs"),
            ({"headSha": 5}, "a workflow run whose headSha is not text"),
            ({"headSha": None}, "a workflow run without its head"),
            ({"attempt": "2"}, "a workflow run whose attempt is not an integer"),
            ({"attempt": True}, "a workflow run whose attempt is not an integer"),
            ({"conclusion": ["failure"]}, "a workflow run whose conclusion is not text"),
            ({"jobs": [{**failed, "conclusion": {"value": 1}}]}, "a job whose conclusion is not text"),
            ({"jobs": [{**failed, "name": 5}]}, "a job whose name is not text"),
            ({"jobs": [{**failed, "steps": "Validate"}]}, "a job's steps that is not a list of objects"),
            ({"jobs": [{**failed, "steps": [{"name": 3, "conclusion": "success"}]}]}, "a step whose name is not text"),
            (
                {"jobs": [{**failed, "steps": [{"name": "Run repository validation", "conclusion": 0}]}]},
                "a step whose conclusion is not text",
            ),
            ({"jobs": [{**failed, "databaseId": "8"}]}, "a job whose databaseId is not an integer"),
            ({"jobs": [{**failed, "databaseId": True}]}, "a job whose databaseId is not an integer"),
            ({"jobs": [{**failed, "databaseId": None}]}, "a failed job without its id"),
        ]
        for change, reason in cases:
            with self.subTest(change=change):
                run = {**run_view([failed]), **change}
                found = shepherd.pull_of(pull(20, state="FAILURE"))
                self.malformed(
                    reason,
                    shepherd.judge,
                    self.client(run, [{"databaseId": RUN, "attempt": 1}]),
                    "owner/repo",
                    found,
                    RUN,
                )

    def test_a_merged_listing_of_another_shape_is_malformed(self) -> None:
        merged = {"number": 5, "headRefName": "fix/done", "headRefOid": HEAD}
        for listing, reason in (
            (["5"], "a merged pull request listing that is not a list of objects"),
            ([{**merged, "number": "5"}], "a merged pull request whose number is not an integer"),
            ([{**merged, "number": True}], "a merged pull request whose number is not an integer"),
            ([{**merged, "headRefName": ["fix/done"]}], "a merged pull request whose headRefName is not text"),
            ([{**merged, "headRefOid": 7}], "a merged pull request whose headRefOid is not text"),
            ([{"headRefName": "fix/done"}], "a merged pull request without its number or branch"),
        ):
            with self.subTest(listing=listing):
                self.malformed(reason, shepherd.read_merged, self.client(runs=listing), "o/r")
        found = shepherd.read_merged(self.client(runs=[merged, {"number": 6, "headRefName": "fix/two"}]), "o/r")
        self.assertEqual([shepherd.Merged(5, "fix/done", HEAD), shepherd.Merged(6, "fix/two", "")], found)

    def test_a_run_listing_of_another_shape_is_malformed(self) -> None:
        unread = "a workflow run without its integer id or its attempt"
        cases: list[tuple[list[object], str]] = [
            (["7001"], "a workflow run listing that is not a list of objects"),
            ([{"databaseId": "7001", "attempt": 1}], unread),
            ([{"databaseId": True, "attempt": 1}], unread),
            # The attempts count the head's reruns, so one GitHub leaves out or gives of another kind is never a first.
            ([{"databaseId": 7001}], unread),
        ]
        attempts: tuple[object, ...] = (0, None, "2", True)
        cases += [([{"databaseId": 7001, "attempt": attempt}], unread) for attempt in attempts]
        for listing, reason in cases:
            with self.subTest(listing=listing):
                self.malformed(reason, shepherd.head_runs, self.client(runs=listing), "o/r", HEAD)
        self.assertEqual((0, 0), shepherd.head_runs(self.client(runs=[]), "o/r", HEAD))
        listed = [{"databaseId": 7002, "attempt": 1}, {"databaseId": 7001, "attempt": 3}]
        self.assertEqual((7002, 2), shepherd.head_runs(self.client(runs=listed), "o/r", HEAD))


class JudgementTest(FixtureTestCase):
    def red(
        self,
        jobs: Sequence[dict[str, Any]],
        logs: Mapping[int, str] | None = None,
        *,
        attempt: int = 1,
        conclusion: str = "failure",
        head: str = HEAD,
        dry_run: bool = False,
        state: str = "FAILURE",
    ) -> tuple[int, list[str], StubGh]:
        gh = StubGh(
            [pull(20, state=state)],
            runs={RUN: run_view(jobs, head=head, attempt=attempt, conclusion=conclusion)},
            logs=logs,
        )
        status, lines = self.tick(gh, dry_run=dry_run)
        return status, lines, gh

    def assert_rerun(self, lines: Sequence[str], gh: StubGh, reason: str, leg: str) -> None:
        self.assertEqual(f"JUDGED #20 run {RUN} attempt 1 head aaaaaaa current", self.line(lines, "JUDGED "))
        self.assertEqual(f'RERUN #20 run {RUN} {reason} leg "{leg}"', self.line(lines, "RERUN "))
        self.assertEqual([["run", "rerun", str(RUN), "--repo", REPOSITORY, "--failed"]], gh.writes())
        self.assertTrue(self.line(lines, "PR #20 ").endswith(" rerun"))

    def test_a_red_run_on_a_superseded_head_is_no_failure(self) -> None:
        status, lines, gh = self.red([job("Validation on Linux", "failure")], head=OTHER)
        self.assertEqual(0, status)
        self.assertEqual(
            f"JUDGED #20 run {RUN} attempt 1 head bbbbbbb superseded by aaaaaaa", self.line(lines, "JUDGED ")
        )
        self.assertEqual([], gh.writes())
        self.assertFalse(any(line.startswith(("RERUN", "DEFECT")) for line in lines))
        self.assertFalse(any("--log-failed" in call for call in gh.calls))

    def test_a_cancelled_run_a_newer_run_on_the_same_head_replaced_is_superseded(self) -> None:
        for attempt in (1, 2):
            with self.subTest(attempt=attempt):
                cancelled = run_view([job("Windows shard 1/4", "cancelled", None)], conclusion="cancelled")
                gh = StubGh(
                    [pull(20, state="CANCELLED")],
                    runs={
                        RUN: {**cancelled, "attempt": attempt},
                        RUN + 1: run_view([job("Windows shard 1/4", "success", None)], conclusion="success"),
                    },
                )
                status, lines = self.tick(gh)
                self.assertEqual(0, status)
                self.assertEqual(
                    f"JUDGED #20 run {RUN} attempt {attempt} head aaaaaaa superseded by run {RUN + 1}",
                    self.line(lines, "JUDGED "),
                )
                self.assertEqual([], gh.writes())
                self.assertFalse(any(line.startswith(("RERUN", "DEFECT")) for line in lines))

    def test_the_newest_run_on_a_head_decides_its_check(self) -> None:
        newer_pending = [*rollup("CANCELLED"), *rollup("PENDING", RUN + 1)]
        self.assertEqual(shepherd.Check("PENDING", RUN + 1), shepherd.required_check(newer_pending))
        # A rerun of the older run starts its required check after the newer run's.
        older = [{**entry, "startedAt": "2026-10-17"} for entry in rollup("CANCELLED")]
        self.assertEqual(
            shepherd.Check("SUCCESS", RUN + 1, 1.0, 9), shepherd.required_check([*older, *rollup(run=RUN + 1)])
        )
        entry = {**pull(20), "statusCheckRollup": newer_pending}
        gh = StubGh([entry])
        status, lines = self.tick(gh)
        self.assertEqual(0, status)
        self.assertTrue(self.line(lines, "PR #20 ").endswith(" Validation PENDING title-and-body SUCCESS none"))
        self.assertFalse(any(call[1:3] == ["run", "view"] for call in gh.calls))

    def test_a_termination_is_rerun(self) -> None:
        status, lines, gh = self.red([job("Windows shard 2/4", "failure")], {1: failed_log(TERMINATED_BLOCK)})
        self.assertEqual(0, status)
        self.assert_rerun(lines, gh, "termination", "Windows shard 2/4")

    def test_a_suite_that_exited_with_no_output_is_rerun(self) -> None:
        _, lines, gh = self.red([job("Windows shard 1/4", "failure")], {1: failed_log(SILENT_BLOCK)})
        self.assert_rerun(lines, gh, "silent-exit", "Windows shard 1/4")

    def test_a_cancelled_leg_is_rerun(self) -> None:
        _, lines, gh = self.red([job("Windows shard 3/4", "cancelled", None)])
        self.assert_rerun(lines, gh, "cancelled", "Windows shard 3/4")

    def test_a_cancelled_run_with_no_failed_leg_is_rerun(self) -> None:
        _, lines, gh = self.red([], conclusion="cancelled", state="SKIPPED")
        self.assert_rerun(lines, gh, "cancelled", "the run")

    def test_a_failed_setup_step_is_a_service_failure(self) -> None:
        _, lines, gh = self.red([job("Windows shard 4/4", "failure", "Install validation tools")])
        self.assert_rerun(lines, gh, "service", "Windows shard 4/4")
        self.assertFalse(any("--log-failed" in call for call in gh.calls))

    def test_a_package_gallery_failure_in_the_log_is_a_service_failure(self) -> None:
        _, lines, gh = self.red([job("Validation on Linux", "failure")], {1: failed_log(GALLERY_BLOCK)})
        self.assert_rerun(lines, gh, "service", "Validation on Linux")

    def test_a_required_check_that_failed_with_every_leg_passed_is_a_service_failure(self) -> None:
        _, lines, gh = self.red([job("Windows shard 1/4", "success", None)])
        self.assert_rerun(lines, gh, "service", "Validation")

    def test_a_failing_check_is_a_defect_naming_the_pull_request_the_leg_and_the_check(self) -> None:
        status, lines, gh = self.red([job("Windows shard 4/4, Python 3.11", "failure")], {1: failed_log(MYPY_BLOCK)})
        self.assertEqual(1, status)
        self.assertEqual(
            'DEFECT #20 fix/topic-20 leg "Windows shard 4/4, Python 3.11" '
            'check "static type check (mypy skills/review-insights/scripts)"',
            self.line(lines, "DEFECT "),
        )
        self.assertEqual([], gh.writes())

    def test_a_branch_a_line_cannot_print_as_it_is_is_named_unprintable_once_after_its_lines(self) -> None:
        # The skill messages the session whose worktree holds the printed branch, which would name another branch.
        hidden = "fix/zero" + chr(0x200D) + "width"
        shown = "fix/zero" + chr(92) + "u200dwidth"
        gh = StubGh(
            [pull(20, state="FAILURE", merge="DIRTY", branch=hidden), pull(21, merge="DIRTY")],
            runs={RUN: run_view([job("Windows shard 4/4, Python 3.11", "failure")])},
            logs={1: failed_log(MYPY_BLOCK)},
        )
        status, lines = self.tick(gh)
        self.assertEqual(1, status)
        conflict = self.line(lines, "CONFLICT #20 ")
        defect = self.line(lines, "DEFECT #20 ")
        self.assertTrue(conflict.startswith(f"CONFLICT #20 {shown} head "), conflict)
        self.assertTrue(defect.startswith(f"DEFECT #20 {shown} leg "), defect)
        self.assertEqual([f"UNPRINTABLE_BRANCH #20 {shown}"], [line for line in lines if "UNPRINTABLE" in line])
        self.assertEqual(lines.index(conflict) + 1, lines.index(f"UNPRINTABLE_BRANCH #20 {shown}"))
        self.assertTrue(self.line(lines, "CONFLICT #21 ").startswith("CONFLICT #21 fix/topic-21 head "))

    def test_a_failed_policy_check_is_a_defect_naming_it(self) -> None:
        policy = ["", RULE, "FAIL: test_skill_grants (tests.validation.skill_grants.Test.test_skill_grants)", DASHES]
        _, lines, _ = self.red([job("Validation on Linux", "failure")], {1: failed_log(SILENT_BLOCK, extra=policy)})
        self.assertEqual(
            'DEFECT #20 fix/topic-20 leg "Validation on Linux" check "test_skill_grants"', self.line(lines, "DEFECT ")
        )

    def test_one_defect_among_rerun_cases_is_a_defect_and_reruns_nothing(self) -> None:
        jobs = [job("Windows shard 1/4", "failure", number=1), job("Windows shard 2/4", "failure", number=2)]
        logs = {1: failed_log(TERMINATED_BLOCK), 2: failed_log(SILENT_BLOCK, MYPY_BLOCK)}
        _, lines, gh = self.red(jobs, logs)
        self.assertEqual(
            'DEFECT #20 fix/topic-20 leg "Windows shard 2/4" '
            'check "static type check (mypy skills/review-insights/scripts)"',
            self.line(lines, "DEFECT "),
        )
        self.assertEqual([], gh.writes())

    def test_a_timed_out_leg_or_a_log_with_no_report_is_a_defect(self) -> None:
        _, lines, _ = self.red([job("Windows shard 1/4", "timed_out")])
        self.assertEqual(
            f'DEFECT #20 fix/topic-20 leg "Windows shard 1/4" check "the leg\'s time limit in {VALIDATION_STEP}"',
            self.line(lines, "DEFECT "),
        )
        _, lines, _ = self.red(
            [job("Windows shard 1/4", "failure")], {1: PREFIX + "Traceback (most recent call last):\n"}
        )
        self.assertEqual(
            f'DEFECT #20 fix/topic-20 leg "Windows shard 1/4" check "{VALIDATION_STEP}"', self.line(lines, "DEFECT ")
        )

    def test_a_suite_whose_retry_failed_is_a_defect(self) -> None:
        retried = ("tests/x.py", pool_report(ended, failed).split("\n"))
        status, lines, gh = self.red([job("Windows shard 2/4", "failure")], {1: failed_log(retried)})
        self.assertEqual(1, status)
        self.assertEqual(
            'DEFECT #20 fix/topic-20 leg "Windows shard 2/4" check "tests/x.py"', self.line(lines, "DEFECT ")
        )
        self.assertEqual([], gh.writes())

    def test_a_rerun_case_on_a_head_already_rerun_is_left_to_judgment(self) -> None:
        status, lines, gh = self.red(
            [job("Windows shard 2/4", "failure")], {1: failed_log(TERMINATED_BLOCK)}, attempt=2
        )
        self.assertEqual(1, status)
        self.assertEqual(
            f'RERUN_SPENT #20 run {RUN} attempt 2 termination leg "Windows shard 2/4"', self.line(lines, "RERUN_SPENT ")
        )
        self.assertEqual([], gh.writes())

    def test_a_rerun_case_on_a_head_an_earlier_run_of_which_was_rerun_is_left_to_judgment(self) -> None:
        # An edit of the body or title starts a new run on the same head at attempt 1; the rerun its earlier run had
        # still spends the head's one.
        failed = [job("Windows shard 2/4", "failure")]
        gh = StubGh(
            [pull(20, state="FAILURE")],
            runs={RUN - 1: run_view(failed, attempt=2), RUN: run_view(failed)},
            logs={1: failed_log(TERMINATED_BLOCK)},
        )
        status, lines = self.tick(gh)
        self.assertEqual(1, status)
        self.assertEqual(
            f'RERUN_SPENT #20 run {RUN} attempt 1 termination leg "Windows shard 2/4"', self.line(lines, "RERUN_SPENT ")
        )
        self.assertEqual([], gh.writes())
        # Without the earlier rerun, the newest run's failure is the head's first and is rerun.
        gh = StubGh(
            [pull(20, state="FAILURE")],
            runs={RUN - 1: run_view(failed), RUN: run_view(failed)},
            logs={1: failed_log(TERMINATED_BLOCK)},
        )
        status, lines = self.tick(gh)
        self.assertEqual(0, status)
        self.assert_rerun(lines, gh, "termination", "Windows shard 2/4")

    def test_a_rerun_case_on_a_head_with_more_runs_than_are_listed_is_left_to_judgment(self) -> None:
        # Past the listing's cut, the runs whose reruns cannot be counted might have spent the head's one.
        failed = [job("Windows shard 2/4", "failure")]
        runs = {RUN - offset: run_view(failed) for offset in range(shepherd.RUNS_LISTED + 1)}
        gh = StubGh([pull(20, state="FAILURE")], runs=runs, logs={1: failed_log(TERMINATED_BLOCK)})
        status, lines = self.tick(gh)
        self.assertEqual(1, status)
        self.assertEqual(
            f'RERUN_SPENT #20 run {RUN} attempt 1 termination leg "Windows shard 2/4"', self.line(lines, "RERUN_SPENT ")
        )
        self.assertEqual([], gh.writes())

    def test_a_spent_rerun_whose_branch_a_line_cannot_print_as_it_is_is_named_unprintable_after_it(self) -> None:
        # The skill treats a spent rerun it reads as the change's as a defect, messaging the session holding the branch.
        hidden = "fix/zero" + chr(0x200D) + "width"
        gh = StubGh(
            [pull(20, state="FAILURE", branch=hidden)],
            runs={RUN: run_view([job("Windows shard 2/4", "failure")], attempt=2)},
            logs={1: failed_log(TERMINATED_BLOCK)},
        )
        status, lines = self.tick(gh)
        self.assertEqual(1, status)
        spent = self.line(lines, "RERUN_SPENT #20 ")
        self.assertEqual(f'RERUN_SPENT #20 run {RUN} attempt 2 termination leg "Windows shard 2/4"', spent)
        self.assertEqual("UNPRINTABLE_BRANCH #20 fix/zero" + chr(92) + "u200dwidth", lines[lines.index(spent) + 1])
        self.assertEqual([], gh.writes())

    def test_a_validation_check_naming_no_run_ends_the_tick(self) -> None:
        # Its run cannot be ordered against the head's other runs, so the listing is malformed: read as run 0, it hid a
        # newer run and fed the update gate.
        entry = pull(20, state="FAILURE", armed=False)
        for check in entry["statusCheckRollup"]:
            check["detailsUrl"] = "https://github.com/owner/repo/runs/5"
        gh = StubGh([entry])
        status, lines = self.tick(gh)
        self.assertEqual(1, status)
        self.assertEqual(
            "FAILED cannot list the open pull requests: GitHub returned a Validation check whose URL names no run",
            lines[-1],
        )
        self.assertEqual([], gh.writes())

    def test_a_judgment_that_cannot_read_the_run_is_named(self) -> None:
        status, lines = self.tick(StubGh([pull(20, state="FAILURE")], failing=["run view"]))
        self.assertEqual(1, status)
        self.assertTrue(self.line(lines, "PR_FAILED ").startswith("PR_FAILED #20 judge "))

    def test_a_dry_run_judges_and_writes_nothing(self) -> None:
        gh = StubGh(
            [pull(20, state="FAILURE", armed=False), pull(21, merge="BEHIND")],
            runs={RUN: run_view([job("Windows shard 2/4", "failure")])},
            logs={1: failed_log(TERMINATED_BLOCK)},
        )
        status, lines = self.tick(gh, dry_run=True)
        self.assertEqual(0, status)
        self.assertEqual([], gh.writes())
        self.assertEqual(
            f'WOULD_RERUN #20 run {RUN} termination leg "Windows shard 2/4"', self.line(lines, "WOULD_RERUN ")
        )
        self.assertTrue(self.line(lines, "PR #20 ").endswith(" would-arm,would-rerun"))
        self.assertTrue(self.line(lines, "PR #21 ").endswith(" would-update"))


class SourceTest(unittest.TestCase):
    """The runner's report wording and the workflow's step names the script reads, held to their sources."""

    def runner_log(self, verbose: bool = False) -> str:
        """A leg's log of the runner's own report: a failed policy check, a failed suite, and the closing line, as a
        run with -v, which every CI leg passes, prints it when verbose."""

        class Policy(unittest.TestCase):
            def test_policy(self) -> None:
                self.fail("a policy failed")

        out = io.StringIO()
        result = run_validation.run_policies(unittest.TestSuite([Policy("test_policy")]), verbose, out)
        suite = job_pool.Job("tests/x.py", "tests/x.py", 1, lambda: None)
        failures = [job_pool.Failure(suite, "Command failed with exit code 1: python -B tests/x.py\nE   boom")]
        run = run_validation.Run("Full run.", "1/4", {}, 1.0)
        run_validation.report_run(result, job_pool.PoolResult(failures, []), 1, run, out, {})
        return "".join(PREFIX + line + "\n" for line in out.getvalue().split("\n"))

    def test_the_runner_s_report_is_read_as_the_script_reads_it(self) -> None:
        for verbose in (False, True):
            with self.subTest(verbose=verbose):
                lines = shepherd.log_lines(self.runner_log(verbose))
                # A verbose run's status line for the failed check, `FAIL <seconds>s <id>`, is not its failure header.
                self.assertEqual(verbose, any(line.startswith("FAIL ") and "test_policy" in line for line in lines))
                self.assertEqual("test_policy", shepherd.first_failing_check(lines))
                blocks = shepherd.failure_blocks(lines)
                self.assertEqual(["tests/x.py"], [label for label, _ in blocks])
                self.assertEqual("E   boom", [line for line in blocks[0][1] if line][-1])
                self.assertTrue(any(shepherd.CLOSING.search(line) for line in lines), lines)

    def test_a_passing_job_s_noted_block_is_never_read_as_a_failure(self) -> None:
        # The runner prints a passing job's notes between rules too, under NOTED, before any failed job's block.
        out = io.StringIO()
        result = run_validation.run_policies(unittest.TestSuite(), False, out)
        failed = job_pool.Job("tests/x.py", "tests/x.py", 1, lambda: None)
        failures = [job_pool.Failure(failed, "Command failed with exit code 1: python -B tests/x.py\nE   boom")]
        notes = {"tests/a.py": ["FAILED a volume stays attached", "ERROR: busy"]}
        run = run_validation.Run("Full run.", "1/4", {}, 1.0)
        run_validation.report_run(result, job_pool.PoolResult(failures, [], notes), 1, run, out, {})
        self.assertIn("\nNOTED tests/a.py\n", out.getvalue())
        lines = shepherd.log_lines("".join(PREFIX + line + "\n" for line in out.getvalue().split("\n")))
        self.assertEqual("tests/x.py", shepherd.first_failing_check(lines))
        blocks = shepherd.failure_blocks(lines)
        self.assertEqual(["tests/x.py"], [label for label, _ in blocks])
        self.assertEqual("E   boom", [line for line in blocks[0][1] if line][-1])

    def test_the_validation_steps_are_the_workflow_s_steps_that_run_the_runner(self) -> None:
        # The runner's steps, and the known-failure issues' query, which runs as a program of its own.
        workflow = (Path(__file__).resolve().parents[4] / ".github" / "workflows" / "validate.yml").read_text("utf-8")
        steps = re.split(r"^\s*- name: ", workflow, flags=re.MULTILINE)[1:]
        programs = ("tests/run_validation.py", "tests/known_failure_issues.py")
        running = {step.split("\n", 1)[0].strip() for step in steps if any(program in step for program in programs)}
        self.assertEqual(shepherd.VALIDATION_STEPS, running)


class LogTest(unittest.TestCase):
    def test_log_lines_drop_github_s_prefixes_and_terminal_escapes(self) -> None:
        text = PREFIX + "\x1b[31mFAIL\x1b[0m one\n2026-10-16T05:51:51Z two\nthree\twith a tab\n"
        self.assertEqual(["FAIL one", "two", "three\twith a tab"], shepherd.log_lines(text))

    def test_a_log_line_is_read_whole_through_a_character_github_ends_no_line_at(self) -> None:
        # A job log ends a line at LF, or CRLF, never at a line separator a path or a message may hold.
        self.assertEqual(["FAIL a\u2028b", "next"], shepherd.log_lines(PREFIX + "FAIL a\u2028b\r\nnext\n"))

    def test_a_block_ends_at_the_next_rule_or_the_closing_line(self) -> None:
        lines = shepherd.log_lines(failed_log(SILENT_BLOCK, MYPY_BLOCK))
        blocks = shepherd.failure_blocks(lines)
        self.assertEqual([SILENT_BLOCK[0], MYPY_BLOCK[0]], [label for label, _ in blocks])
        self.assertEqual(["silent-exit", None], [shepherd.block_reason(body) for _, body in blocks])

    def test_the_pool_s_termination_on_every_attempt_is_a_termination(self) -> None:
        report = pool_report(ended, ended)
        self.assertEqual("termination", shepherd.block_reason(shepherd.log_lines(report)))

    def test_the_pool_s_failed_retry_is_judged_by_the_retry_s_report(self) -> None:
        self.assertIsNone(shepherd.block_reason(shepherd.log_lines(pool_report(ended, failed))))
        self.assertEqual("silent-exit", shepherd.block_reason(shepherd.log_lines(pool_report(ended, exited_silently))))

    def test_a_lone_retry_note_is_read_without_its_failure_line(self) -> None:
        ending = (
            f"python.exe was ended with status 0xC0000142 before its first line of output: {' '.join(SUITE_COMMAND)}"
        )
        self.assertIsNone(shepherd.block_reason([f"{shepherd.RETRIED}{ending}"]))

    def test_a_retry_that_failed_with_an_empty_report_is_judged_by_that_report_alone(self) -> None:
        # The ending's command names a service marker, which only the retry's own report may decide on.
        body = [f"{shepherd.RETRIED}{ENDING_NAMING_A_SERVICE}", shepherd.RETRY_FAILED, ""]
        self.assertIsNone(shepherd.block_reason(body))

    def test_a_retried_block_is_not_a_failure(self) -> None:
        lines = shepherd.log_lines(
            failed_log(extra=["", RULE, "RETRIED tests/x.py", DASHES, "Ended before its first line of output"])
        )
        self.assertEqual([], shepherd.failure_blocks(lines))


class MergedTest(FixtureTestCase):
    def test_the_worktrees_are_read_through_skill_core(self) -> None:
        with mock.patch.object(shepherd, "list_worktrees", wraps=list_worktrees) as listed:
            status, _ = self.tick(StubGh(), dry_run=True)
        self.assertEqual(0, status)
        listed.assert_called_once()

    def test_a_worktree_whose_branch_merged_is_named_for_retirement(self) -> None:
        done, busy, reused = (self.root / name for name in ("done", "busy", "reused"))
        git("worktree", "add", "-q", "-b", "fix/done", str(done), directory=self.hub)
        git("worktree", "add", "-q", "-b", "fix/busy", str(busy), directory=self.hub)
        git("worktree", "add", "-q", "-b", "fix/topic-30", str(reused), directory=self.hub)
        pushed = self.commit_in(done, "done")
        open_head = self.commit_in(reused, "reused")
        merged = [
            {"number": 5, "headRefName": "fix/done", "headRefOid": OTHER},
            {"number": 8, "headRefName": "fix/done", "headRefOid": pushed},
            {"number": 6, "headRefName": "fix/topic-30", "headRefOid": open_head},
            {"number": 7, "headRefName": "main"},
        ]
        status, lines = self.tick(StubGh([pull(30)], merged=merged), dry_run=True)
        self.assertEqual(0, status)
        self.assertEqual(
            [f'MERGED #8 worktree "{done.as_posix()}" branch fix/done'],
            [line for line in lines if line.startswith("MERGED")],
        )

    def test_only_an_open_pull_request_of_this_repository_holds_a_merged_worktree_s_line_back(self) -> None:
        done = self.add_worktree("done", "fix/done")
        pushed = self.commit_in(done, "done")
        merged = [{"number": 8, "headRefName": "fix/done", "headRefOid": pushed}]
        line = f'MERGED #8 worktree "{done.as_posix()}" branch fix/done'
        # An open pull request naming the worktree's branch, or holding its head, by each draft state.
        openings = {"its branch's name": ("fix/done", OTHER), "its head": ("fix/elsewhere", pushed)}
        for (how, (branch, head)), cross, draft in itertools.product(openings.items(), (True, False), (False, True)):
            with self.subTest(how=how, cross=cross, draft=draft):
                opened = pull(40, cross=cross, draft=draft, branch=branch, head=head)
                _, lines = self.tick(StubGh([opened], merged=merged), dry_run=True)
                found = [each for each in lines if each.startswith("MERGED")]
                self.assertEqual([] if not cross else [line], found, lines)

    def commit_in(self, directory: Path, name: str) -> str:
        (directory / f"{name}.md").write_text(f"{name}\n", encoding="utf-8")
        git("add", f"{name}.md", directory=directory)
        git("commit", "-q", "-m", name, directory=directory)
        return git("rev-parse", "HEAD", directory=directory)

    def add_worktree(self, name: str, branch: str) -> Path:
        path = self.root / name
        git("worktree", "add", "-q", "-b", branch, str(path), directory=self.hub)
        return path

    def merged_lines(self, gh: StubGh) -> list[str]:
        status, lines = self.tick(gh, dry_run=True)
        self.assertEqual(0, status, lines)
        return [line for line in lines if line.startswith("MERGED")]

    def test_a_worktree_whose_path_or_branch_a_line_cannot_print_as_it_is_is_named_for_retirement_by_hand(self) -> None:
        # repo-cleanup would be handed the escaped path or branch, which names another folder or branch, or none.
        joined = self.add_worktree("zero" + chr(0x200D) + "width", "fix/joined")
        marked = self.add_worktree("marked", "fix/grapheme" + chr(0x034F) + "joiner")
        spaced = self.add_worktree("two  spaces", "fix/spaced")
        plain = self.add_worktree("plain", "fix/plain")
        merged = [
            {"number": number, "headRefName": branch, "headRefOid": self.commit_in(path, branch.replace("/", "-"))}
            for number, path, branch in (
                (31, joined, "fix/joined"),
                (32, marked, "fix/grapheme" + chr(0x034F) + "joiner"),
                (33, spaced, "fix/spaced"),
                (34, plain, "fix/plain"),
            )
        ]
        self.assertEqual(
            sorted(
                [
                    f'MERGED_UNPRINTABLE #31 worktree "{self.root.as_posix()}/zero\\u200dwidth"',
                    f'MERGED_UNPRINTABLE #32 worktree "{marked.as_posix()}"',
                    f'MERGED_UNPRINTABLE #33 worktree "{self.root.as_posix()}/two spaces"',
                    f'MERGED #34 worktree "{plain.as_posix()}" branch fix/plain',
                ]
            ),
            sorted(self.merged_lines(StubGh(merged=merged))),
        )

    def test_a_worktree_on_another_branch_is_matched_by_the_merged_head_commit(self) -> None:
        carried, unrelated, fresh, reopened = (
            self.add_worktree(name, f"claude/{name}") for name in ("carried", "unrelated", "fresh", "reopened")
        )
        pushed = self.commit_in(carried, "carried")
        self.commit_in(unrelated, "unrelated")
        again = self.commit_in(reopened, "reopened")
        main = git("rev-parse", "main", directory=self.hub)
        # GitHub's update-branch merge on the pushed branch, which the worktree never pulled.
        tree = git("rev-parse", f"{pushed}^{{tree}}", directory=self.hub)
        updated = git("commit-tree", tree, "-p", pushed, "-p", main, "-m", "Merge main", directory=self.hub)
        merged = [
            {"number": 9, "headRefName": "fix/pushed", "headRefOid": updated},
            {"number": 11, "headRefName": "fix/reopened", "headRefOid": again},
            {"number": 12, "headRefName": "fix/never-fetched", "headRefOid": "c" * 40},
        ]
        self.assertEqual(
            [f'MERGED #9 worktree "{carried.as_posix()}" branch claude/carried'],
            self.merged_lines(StubGh([pull(31, head=again)], merged=merged)),
        )
        self.assertNotIn(fresh.as_posix(), " ".join(self.merged_lines(StubGh(merged=merged))))

    def assert_a_reused_name_is_not_named(self, own_commit: bool) -> None:
        """A worktree created on a merged branch's name, at main's head or with a commit of its own, is never named,
        and the same worktree at the head that pull request merged is."""
        reused = self.add_worktree("reused", "fix/reused")
        if own_commit:
            self.commit_in(reused, "reused")
        main = git("rev-parse", "main", directory=self.hub)
        tree = git("rev-parse", f"{main}^{{tree}}", directory=self.hub)
        # The head the earlier pull request of that name merged, which the new branch never held.
        earlier = git("commit-tree", tree, "-p", main, "-m", "earlier", directory=self.hub)
        merged = [{"number": 14, "headRefName": "fix/reused", "headRefOid": earlier}]
        self.assertEqual([], self.merged_lines(StubGh(merged=merged)))
        git("reset", "-q", "--hard", earlier, directory=reused)
        self.assertEqual(
            [f'MERGED #14 worktree "{reused.as_posix()}" branch fix/reused'], self.merged_lines(StubGh(merged=merged))
        )

    def test_a_detached_worktree_whose_pull_request_s_branch_is_not_local_names_no_branch(self) -> None:
        detached = self.add_worktree("detached", "fix/detached")
        head = self.commit_in(detached, "detached")
        git("switch", "-q", "--detach", directory=detached)
        git("branch", "-q", "-D", "fix/detached", directory=self.hub)
        merged = [{"number": 40, "headRefName": "fix/detached", "headRefOid": head}]
        status, lines = self.tick(StubGh(merged=merged), dry_run=True)
        self.assertEqual(0, status)
        self.assertEqual(f'MERGED #40 worktree "{detached.as_posix()}"', self.line(lines, "MERGED "))

    def test_a_worktree_at_main_that_reuses_a_merged_branch_s_name_is_not_named(self) -> None:
        self.assert_a_reused_name_is_not_named(own_commit=False)

    def test_a_worktree_with_its_own_commit_that_reuses_a_merged_branch_s_name_is_not_named(self) -> None:
        self.assert_a_reused_name_is_not_named(own_commit=True)

    def test_a_worktree_that_reuses_the_name_of_a_merged_head_git_does_not_hold_is_not_named(self) -> None:
        unfetched = self.add_worktree("unfetched", "fix/unfetched")
        merged = [{"number": 16, "headRefName": "fix/unfetched", "headRefOid": "c" * 40}]
        self.assertNotIn(unfetched.as_posix(), " ".join(self.merged_lines(StubGh(merged=merged))))

    def test_a_local_branch_that_reuses_a_merged_branch_s_name_is_not_named_for_deletion(self) -> None:
        carried = self.add_worktree("carried", "claude/carried")
        pushed = self.commit_in(carried, "carried")
        git("branch", "fix/carried", "main", directory=self.hub)
        merged = [{"number": 17, "headRefName": "fix/carried", "headRefOid": pushed}]
        self.assertEqual(
            [f'MERGED #17 worktree "{carried.as_posix()}" branch claude/carried'],
            self.merged_lines(StubGh(merged=merged)),
        )

    def test_a_local_branch_the_merged_head_follows_through_update_merges_is_named(self) -> None:
        carried = self.add_worktree("carried", "claude/carried")
        pushed = self.commit_in(carried, "carried")
        main = git("rev-parse", "main", directory=self.hub)
        tree = git("rev-parse", f"{pushed}^{{tree}}", directory=self.hub)
        updated = git("commit-tree", tree, "-p", pushed, "-p", main, "-m", "Merge main", directory=self.hub)
        git("branch", "fix/pushed", pushed, directory=self.hub)
        merged = [{"number": 18, "headRefName": "fix/pushed", "headRefOid": updated}]
        self.assertEqual(
            [f'MERGED #18 worktree "{carried.as_posix()}" branch claude/carried branch fix/pushed'],
            self.merged_lines(StubGh(merged=merged)),
        )

    def test_the_local_branches_of_several_carrying_pull_requests_are_named_newest_first(self) -> None:
        both = self.add_worktree("both", "claude/both")
        pushed = self.commit_in(both, "both")
        git("branch", "fix/first", pushed, directory=self.hub)
        git("branch", "fix/second", pushed, directory=self.hub)
        merged = [
            {"number": 19, "headRefName": "fix/first", "headRefOid": pushed},
            {"number": 20, "headRefName": "fix/second", "headRefOid": pushed},
        ]
        self.assertEqual(
            [f'MERGED #20 worktree "{both.as_posix()}" branch claude/both branch fix/second branch fix/first'],
            self.merged_lines(StubGh(merged=merged)),
        )

    def test_a_worktree_matched_by_commit_names_the_pull_request_s_local_branch_too(self) -> None:
        both = self.add_worktree("both", "claude/both")
        pushed = self.commit_in(both, "both")
        git("branch", "fix/both", pushed, directory=self.hub)
        merged = [{"number": 10, "headRefName": "fix/both", "headRefOid": pushed}]
        self.assertEqual(
            [f'MERGED #10 worktree "{both.as_posix()}" branch claude/both branch fix/both'],
            self.merged_lines(StubGh(merged=merged)),
        )
        # A head branch another worktree has checked out is that worktree's to name.
        holder = self.add_worktree("holder", "fix/held")
        git("reset", "-q", "--hard", pushed, directory=holder)
        merged = [{"number": 13, "headRefName": "fix/held", "headRefOid": pushed}]
        self.assertEqual(
            [
                f'MERGED #13 worktree "{both.as_posix()}" branch claude/both',
                f'MERGED #13 worktree "{holder.as_posix()}" branch fix/held',
            ],
            self.merged_lines(StubGh(merged=merged)),
        )

    def test_no_worktree_is_named_while_git_does_not_hold_origin_s_main(self) -> None:
        # Origin's main moved since the last fetch, so the commits it gained would count as each merged head's own.
        carried = self.add_worktree("carried", "claude/carried")
        pushed = self.commit_in(carried, "carried")
        newer = self.advance_origin()
        merged = [{"number": 9, "headRefName": "fix/pushed", "headRefOid": pushed}]
        status, lines = self.tick(StubGh(merged=merged), dry_run=True)
        self.assertEqual(1, status)
        self.assertEqual([], [line for line in lines if line.startswith("MERGED ")])
        self.assertEqual(
            f"MERGED_FAILED git does not hold origin's main {newer[:7]}, so a merged head's own commits cannot be told "
            "from main's; fetch origin in the hub",
            self.line(lines, "MERGED_FAILED "),
        )

    def answering(self, word: str, answer: GitResult) -> GitClient:
        """Real git, but `answer` for the command that holds `word`."""

        def run(command: Sequence[str], timeout: float) -> GitResult:
            return answer if word in command else subprocess_runner(command, timeout)

        return GitClient(run)

    def test_each_lookup_names_a_git_failure_instead_of_reading_it_as_absent(self) -> None:
        broken = GitResult(128, "", "fatal: bad config line 1 in file .git/config\n")
        head = git("rev-parse", "HEAD", directory=self.hub)
        for name, call in (
            ("the origin URL", lambda: shepherd.locate(self.answering("--get-all", broken), self.hub)),
            ("the hub's branch", lambda: shepherd.fast_forward(self.answering("symbolic-ref", broken), self.hub, True)),
            ("origin's main", lambda: shepherd.own_history(self.answering("--verify", broken), self.hub, [head], head)),
        ):
            with self.subTest(name), self.assertRaises(GitError) as raised:
                call()
            self.assertIn("bad config line 1", str(raised.exception))

    def test_a_hub_on_a_detached_head_is_named_so(self) -> None:
        git("switch", "--quiet", "--detach", directory=self.hub)
        self.assertEqual(
            "not fast-forwarded: it is on a detached HEAD, not main", shepherd.fast_forward(GitClient(), self.hub, True)
        )

    def test_checking_the_hub_for_uncommitted_changes_never_writes_its_index(self) -> None:
        # A file whose timestamp moved but whose content did not: a status with optional locks refreshes its index
        # entry and writes the index back under its lock, which a commit in the hub at that moment needs.
        readme = self.hub / "README.md"
        moved = readme.stat().st_mtime + 5
        os.utime(readme, (moved, moved))
        index = self.hub / ".git" / "index"
        before = (index.read_bytes(), index.stat().st_mtime_ns)
        head = git("rev-parse", "HEAD", directory=self.hub)
        self.assertEqual(f"current at {head[:7]}", shepherd.fast_forward(GitClient(), self.hub, True))
        self.assertEqual(before, (index.read_bytes(), index.stat().st_mtime_ns))

    def test_an_untracked_file_in_the_hub_never_stops_its_fast_forward(self) -> None:
        self.advance_origin()
        (self.hub / "stray.md").write_text("stray\n", encoding="utf-8")
        happened = shepherd.fast_forward(GitClient(), self.hub, False)
        self.assertTrue(happened.startswith("fast-forwarded"), happened)

    def test_a_pull_is_behind_only_when_git_answers_that_main_is_no_ancestor(self) -> None:
        unknown = dataclasses.replace(shepherd.pull_of(pull(10)), merge_state="UNKNOWN")
        for answer, behind in (
            (GitResult(1, "", ""), True),
            (GitResult(0, "", ""), False),
            (GitResult(1, "", "warning: ignoring broken ref refs/heads/main\n"), False),
            (GitResult(128, "", "fatal: Not a valid commit name"), False),
        ):
            with self.subTest(answer=answer):
                self.assertEqual(
                    behind, shepherd.is_behind(self.answering("merge-base", answer), self.hub, unknown, "a" * 40)
                )

    def test_a_merged_head_s_own_commits_are_refused_without_origin_s_main(self) -> None:
        head = git("rev-parse", "HEAD", directory=self.hub)
        with self.assertRaises(shepherd.ShepherdError) as raised:
            shepherd.own_history(GitClient(), self.hub, [head], None)
        self.assertEqual(
            "origin has no main, so a merged head's own commits cannot be told from main's", str(raised.exception)
        )
        self.assertEqual({}, shepherd.own_history(GitClient(), self.hub, [], None))

    def test_a_worktree_an_open_draft_carries_is_never_named(self) -> None:
        reused = self.add_worktree("reused", "fix/reused")
        merged = [{"number": 6, "headRefName": "fix/reused", "headRefOid": OTHER}]
        status, lines = self.tick(StubGh([pull(40, draft=True, branch="fix/reused")], merged=merged), dry_run=True)
        self.assertEqual(0, status, lines)
        self.assertNotIn(reused.as_posix(), " ".join(lines))
        self.assertEqual("REMAINING 0", lines[-1])

    def test_a_merged_listing_that_fails_is_named(self) -> None:
        gh = StubGh()
        original = gh.__call__

        def refuse_merged(command: Sequence[str]) -> CommandResult:
            if "merged" in command:
                return CommandResult(1, "", "HTTP 403: forbidden")
            return original(command)

        lines: list[str] = []
        client = GitHubClient(refuse_merged, backoff=NO_WAIT, sleeper=lambda _: None)
        status = shepherd.tick(GitClient(), client, self.hub, dry_run=True, emit=lines.append)
        self.assertEqual(1, status)
        self.assertTrue(self.line(lines, "MERGED_FAILED ").startswith("MERGED_FAILED HTTP 403"))
        self.assertEqual("REMAINING 0", lines[-1])


REPORT = "reviews/pull requests/review.md"


def reviewed(
    head: str,
    version: int | None = 1,
    verdict: str = "APPROVE",
    report: str | None = REPORT,
    *,
    base: str | None = None,
) -> premerge_review.Reviewed:
    """A review of `head` on the base commit `base`, which a migrated legacy review (version None) never records."""
    return premerge_review.Reviewed(head, base, verdict, version, report)


class PremergeReviewTest(FixtureTestCase):
    """The pre-merge review step, with the archive's latest review of each pull request given by a fake reader."""

    def review_tick(
        self, gh: StubGh, records: Mapping[int, premerge_review.Reviewed | Exception]
    ) -> tuple[int, list[str], list[str]]:
        opened: list[str] = []

        def reviews(repository: str) -> premerge_review.Reader:
            opened.append(repository)

            def read(number: int) -> premerge_review.Reviewed | None:
                found = records.get(number)
                if isinstance(found, Exception):
                    raise found
                return found

            return read

        lines: list[str] = []
        gh.checkout = self.hub
        client = GitHubClient(gh, backoff=NO_WAIT, sleeper=lambda _: None)
        status = shepherd.tick(GitClient(), client, self.hub, dry_run=True, emit=lines.append, reviews=reviews)
        return status, lines, opened

    def commit(self, name: str, *, start: str | None = None) -> str:
        """A commit adding `name` on `start`, or on the commit checked out, left checked out on a detached HEAD."""
        if start is not None:
            git("checkout", "-q", "--detach", start, directory=self.hub)
        (self.hub / name).write_text(f"{name}\n", encoding="utf-8")
        git("add", name, directory=self.hub)
        git("commit", "-q", "-m", name, directory=self.hub)
        return git("rev-parse", "HEAD", directory=self.hub)

    def stack(self) -> tuple[str, str, str]:
        """Main's first commit, a lower branch's commit on it, and an upper branch's commit on that, whose review
        read it on the lower branch's commit, as review-prs records a stacked pull request."""
        first = git("rev-parse", "HEAD", directory=self.hub)
        lower = self.commit("lower.md", start=first)
        upper = self.commit("upper.md")
        return first, lower, upper

    def squash(self, lower: str, onto: str) -> str:
        """The squash merge of the lower branch onto `onto`: one commit with the lower branch's change, pushed as
        origin's main."""
        git("checkout", "-q", "--detach", onto, directory=self.hub)
        git("checkout", "-q", lower, "--", ".", directory=self.hub)
        git("commit", "-q", "-m", "lower (squashed)", directory=self.hub)
        squashed = git("rev-parse", "HEAD", directory=self.hub)
        self.push_branch(squashed, "main")
        git("checkout", "-q", "main", directory=self.hub)
        return squashed

    def compares(self, gh: StubGh) -> list[str]:
        return [call[-1] for call in gh.calls if call[1:2] == ["api"] and "/compare/" in call[-1]]

    def topic(self) -> tuple[str, str, str]:
        """A branch's own commit on the hub's first commit, a merge of origin's newer main into it, and another
        commit of its own after that merge."""
        first, after = self.branches_behind_and_current()
        git("checkout", "-q", "-b", "topic", first, directory=self.hub)
        (self.hub / "own.md").write_text("own\n", encoding="utf-8")
        git("add", "own.md", directory=self.hub)
        git("commit", "-q", "-m", "own", directory=self.hub)
        own = git("rev-parse", "HEAD", directory=self.hub)
        git("merge", "-q", "--no-edit", after, directory=self.hub)
        merged = git("rev-parse", "HEAD", directory=self.hub)
        (self.hub / "more.md").write_text("more\n", encoding="utf-8")
        git("add", "more.md", directory=self.hub)
        git("commit", "-q", "-m", "more", directory=self.hub)
        more = git("rev-parse", "HEAD", directory=self.hub)
        git("checkout", "-q", "main", directory=self.hub)
        return own, merged, more

    def test_each_head_is_named_reviewed_carried_or_due_and_due_ones_get_one_set_of_arguments(self) -> None:
        own, merged, more = self.topic()
        gh = StubGh([pull(20, head=own), pull(21, head=own), pull(22, head=merged), pull(23, head=more), pull(24)])
        first = git("rev-parse", "main", directory=self.hub)
        records = {
            21: reviewed(own, base=first),
            22: reviewed(own, 2, "CHANGES_REQUESTED", base=first),
            23: reviewed(own, None),
            24: reviewed(HEAD, None, report=None),
        }
        status, lines, opened = self.review_tick(gh, records)
        self.assertEqual(0, status, lines)
        self.assertEqual([REPOSITORY], opened)
        self.assertEqual(
            [
                f"REVIEW_DUE #20 fix/topic-20 head {own[:7]} first",
                f'REVIEWED #21 fix/topic-21 head {own[:7]} v1 APPROVE report "{REPORT}"',
                f'REVIEWED #22 fix/topic-22 head {merged[:7]} v2 CHANGES_REQUESTED report "{REPORT}" carried from '
                f"{own[:7]}",
                f"REVIEW_DUE #23 fix/topic-23 head {more[:7]} since {own[:7]} legacy",
                f"REVIEWED #24 fix/topic-24 head {HEAD[:7]} legacy APPROVE report none",
                "REVIEW_ARGUMENTS --pull owner/repo#20 --re-review owner/repo#23 --scope auto",
            ],
            [line for line in lines if line.startswith("REVIEW")],
        )
        # After the PR lines, and before the count.
        self.assertGreater(lines.index(self.line(lines, "REVIEW_DUE #20 ")), lines.index(self.line(lines, "PR #24 ")))
        self.assertEqual("REMAINING 5", lines[-1])
        self.assertEqual([], gh.writes())

    def test_first_reviews_alone_take_no_scope(self) -> None:
        _, lines, _ = self.review_tick(StubGh([pull(20)]), {})
        self.assertEqual("REVIEW_ARGUMENTS --pull owner/repo#20", self.line(lines, "REVIEW_ARGUMENTS "))

    def test_a_head_that_is_out_of_step_in_conflict_red_missing_or_from_another_repository_is_not_reviewed(
        self,
    ) -> None:
        first, after = self.branches_behind_and_current()
        self.push_branch(after, "fix/topic-30")
        pulls = [
            pull(30, head=first),
            pull(31, merge="DIRTY"),
            pull(32, state="MISSING"),
            pull(33, cross=True),
            pull(34, state="CANCELLED"),
        ]
        runs = {RUN: run_view([job("Windows shard 2/4", "failure")])}
        _, lines, opened = self.review_tick(StubGh(pulls, runs=runs, logs={1: failed_log()}), {})
        self.assertEqual([], [line for line in lines if line.startswith("REVIEW")])
        self.assertEqual([], opened, "the archive is not opened when no head is to be reviewed")

    def test_a_pending_or_held_head_is_reviewed(self) -> None:
        held = {**pull(41), "body": "Shepherd-hold: owes a citation\n"}
        _, lines, _ = self.review_tick(StubGh([pull(40, state="PENDING"), held]), {})
        self.assertEqual(
            "REVIEW_ARGUMENTS --pull owner/repo#40 --pull owner/repo#41", self.line(lines, "REVIEW_ARGUMENTS ")
        )

    def test_an_unreadable_archive_or_record_is_named_and_changes_no_exit_status(self) -> None:
        unreadable = premerge_review.ReviewUnread("Review JSON payload hash mismatch")
        status, lines, _ = self.review_tick(StubGh([pull(50), pull(51)]), {50: unreadable})
        self.assertEqual(0, status, lines)
        self.assertEqual("REVIEW_UNREAD #50 Review JSON payload hash mismatch", self.line(lines, "REVIEW_UNREAD "))
        self.assertEqual("REVIEW_ARGUMENTS --pull owner/repo#51", self.line(lines, "REVIEW_ARGUMENTS "))

        def refused(repository: str) -> premerge_review.Reader:
            raise premerge_review.ReviewUnread(f"the code-review configuration does not configure {repository}")

        lines = []
        client = GitHubClient(StubGh([pull(50)]), backoff=NO_WAIT, sleeper=lambda _: None)
        status = shepherd.tick(GitClient(), client, self.hub, dry_run=True, emit=lines.append, reviews=refused)
        self.assertEqual(0, status, lines)
        self.assertEqual(
            ["REVIEW_UNREAD the code-review configuration does not configure owner/repo"],
            [line for line in lines if line.startswith("REVIEW")],
        )

    def test_a_retarget_whose_merge_base_moved_is_due(self) -> None:
        # GitHub retargets the upper pull request to main once the lower one merges, with no new head. A squash
        # merge leaves the lower branch's commit out of main, so the diff on main holds its change too.
        _, lower, upper = self.stack()
        self.squash(lower, git("rev-parse", "main", directory=self.hub))
        gh = StubGh([pull(60, head=upper)])
        status, lines, _ = self.review_tick(gh, {60: reviewed(upper, base=lower)})
        self.assertEqual(0, status, lines)
        self.assertEqual(
            [
                f"REVIEW_DUE #60 fix/topic-60 head {upper[:7]} since {upper[:7]} v1",
                "REVIEW_ARGUMENTS --re-review owner/repo#60 --scope auto",
            ],
            [line for line in lines if line.startswith("REVIEW")],
        )
        self.assertEqual(2, len(self.compares(gh)), "two merge bases decide it")

    def test_a_retargeted_head_s_review_due_follows_its_latest_version_and_is_named_by_its_new_one(self) -> None:
        # The upper pull request is retargeted with no new head, each time after a review of that head: the review due
        # is named by the head and the version it follows, so the second retarget's review is another review, with a
        # retry of its own, and the record review-prs writes at the same head is a new version, which the REVIEWED
        # line names and the relay keys on. Main moving alone leaves the line, and so the spent retry, as it was.
        _, lower, upper = self.stack()
        tip = self.squash(lower, git("rev-parse", "main", directory=self.hub))
        due = {}
        for version in (1, 2):
            _, lines, _ = self.review_tick(StubGh([pull(65, head=upper)]), {65: reviewed(upper, version, base=lower)})
            due[version] = self.line(lines, "REVIEW_DUE ")
        self.assertEqual(
            {
                1: f"REVIEW_DUE #65 fix/topic-65 head {upper[:7]} since {upper[:7]} v1",
                2: f"REVIEW_DUE #65 fix/topic-65 head {upper[:7]} since {upper[:7]} v2",
            },
            due,
        )
        _, lines, _ = self.review_tick(StubGh([pull(65, head=upper)]), {65: reviewed(upper, 3, base=tip)})
        self.assertEqual(
            f'REVIEWED #65 fix/topic-65 head {upper[:7]} v3 APPROVE report "{REPORT}"', self.line(lines, "REVIEWED ")
        )
        self.advance_origin()
        _, lines, _ = self.review_tick(StubGh([pull(65, head=upper)]), {65: reviewed(upper, 2, base=lower)})
        self.assertEqual(due[2], self.line(lines, "REVIEW_DUE "))

    def test_a_retarget_that_left_its_merge_base_is_reviewed(self) -> None:
        # A merge of the lower branch keeps its commit in main, so the upper pull request's diff on main is the one
        # its review read on the lower branch.
        first, lower, upper = self.stack()
        git("checkout", "-q", "--detach", first, directory=self.hub)
        git("merge", "-q", "--no-ff", "--no-edit", lower, directory=self.hub)
        self.push_branch(git("rev-parse", "HEAD", directory=self.hub), "main")
        git("checkout", "-q", "main", directory=self.hub)
        gh = StubGh([pull(61, head=upper)])
        _, lines, _ = self.review_tick(gh, {61: reviewed(upper, base=lower)})
        self.assertEqual(
            [f'REVIEWED #61 fix/topic-61 head {upper[:7]} v1 APPROVE report "{REPORT}"'],
            [line for line in lines if line.startswith("REVIEW")],
        )

    def test_a_head_moved_only_by_merges_is_due_when_its_changes_on_main_grew(self) -> None:
        # The upper branch merged main in before the lower one was squash-merged onto that main and the upper pull
        # request retargeted: every commit since its reviewed head that main lacks is a merge, yet its diff on main
        # now holds the lower branch's change, which the squash left out of what the upper branch merged.
        _, lower, upper = self.stack()
        newer = self.advance_origin()
        git("fetch", "-q", "origin", directory=self.hub)
        self.squash(lower, newer)
        git("checkout", "-q", "--detach", upper, directory=self.hub)
        git("merge", "-q", "--no-edit", newer, directory=self.hub)
        merged = git("rev-parse", "HEAD", directory=self.hub)
        git("checkout", "-q", "main", directory=self.hub)
        _, lines, _ = self.review_tick(StubGh([pull(62, head=merged)]), {62: reviewed(upper, base=lower)})
        self.assertEqual(
            [
                f"REVIEW_DUE #62 fix/topic-62 head {merged[:7]} since {upper[:7]} v1",
                "REVIEW_ARGUMENTS --re-review owner/repo#62 --scope auto",
            ],
            [line for line in lines if line.startswith("REVIEW")],
        )

    def test_a_review_of_the_head_on_main_s_tip_is_reviewed_without_a_comparison(self) -> None:
        tip = git("rev-parse", "main", directory=self.hub)
        gh = StubGh([pull(63)])
        _, lines, _ = self.review_tick(gh, {63: reviewed(HEAD, base=tip)})
        self.assertEqual(
            f'REVIEWED #63 fix/topic-63 head {HEAD[:7]} v1 APPROVE report "{REPORT}"', self.line(lines, "REVIEWED ")
        )
        self.assertEqual([], self.compares(gh))

    def test_a_reviewed_head_whose_branch_a_line_cannot_print_as_it_is_is_named_unprintable_after_it(self) -> None:
        # The skill tells the session holding the REVIEWED branch its verdict; it would be looked for by another name.
        tip = git("rev-parse", "main", directory=self.hub)
        hidden = "fix/hangul" + chr(0x3164) + "filler"
        shown = "fix/hangul" + chr(92) + "u3164filler"
        _, lines, _ = self.review_tick(
            StubGh([pull(64, branch=hidden), pull(66)]), {64: reviewed(HEAD, base=tip), 66: reviewed(HEAD, base=tip)}
        )
        self.assertEqual(
            [
                f'REVIEWED #64 {shown} head {HEAD[:7]} v1 APPROVE report "{REPORT}"',
                f"UNPRINTABLE_BRANCH #64 {shown}",
                f'REVIEWED #66 fix/topic-66 head {HEAD[:7]} v1 APPROVE report "{REPORT}"',
            ],
            [line for line in lines if line.startswith(("REVIEW", "UNPRINTABLE"))],
        )

    def test_a_comparison_that_fails_or_cannot_be_made_is_due(self) -> None:
        own, _, _ = self.topic()
        first = git("rev-parse", "main", directory=self.hub)
        cases = {
            "a refused call": ("gh: Validation Failed (HTTP 422)", first),
            "a base GitHub does not hold": (None, "c" * 40),
        }
        for name, (failure, base) in cases.items():
            with self.subTest(name):
                gh = StubGh([pull(64, head=own)])
                gh.compare_failure = failure
                _, lines, _ = self.review_tick(gh, {64: reviewed(own, base=base)})
                self.assertEqual(
                    [
                        f"REVIEW_DUE #64 fix/topic-64 head {own[:7]} since {own[:7]} v1",
                        "REVIEW_ARGUMENTS --re-review owner/repo#64 --scope auto",
                    ],
                    [line for line in lines if line.startswith("REVIEW")],
                )
                self.assertNotEqual([], self.compares(gh))

    def test_a_github_failure_every_comparison_meets_is_named_and_starts_no_review(self) -> None:
        own, _, _ = self.topic()
        first = git("rev-parse", "main", directory=self.hub)
        gh = StubGh([pull(64, head=own), pull(65, head=own)])
        gh.compare_failure = "HTTP 401: Bad credentials"
        _, lines, _ = self.review_tick(gh, {64: reviewed(own, base=first)})
        review = [line for line in lines if line.startswith("REVIEW")]
        self.assertEqual(
            [f"REVIEW_DUE #65 fix/topic-65 head {own[:7]} first", "REVIEW_ARGUMENTS --pull owner/repo#65"],
            [line for line in review if not line.startswith("REVIEW_UNCOMPARED")],
        )
        uncompared = self.line(review, "REVIEW_UNCOMPARED ")
        self.assertTrue(uncompared.startswith(f"REVIEW_UNCOMPARED #64 fix/topic-64 head {own[:7]} "), uncompared)
        self.assertIn("Bad credentials", uncompared)
        self.assertNotEqual([], self.compares(gh))

    def test_with_no_base_to_read_only_a_legacy_review_of_the_head_covers_it(self) -> None:
        gh = StubGh()
        client = GitHubClient(gh, backoff=NO_WAIT, sleeper=lambda _: None)
        records = {
            70: reviewed(HEAD, base="b" * 40),
            71: reviewed("c" * 40, base="b" * 40),
            72: reviewed(HEAD, None),
        }
        heads = [premerge_review.Head(number, f"fix/topic-{number}", HEAD) for number in records]
        lines = premerge_review.review_lines(client, None, REPOSITORY, heads, records.get)
        self.assertEqual(
            [
                f"REVIEW_DUE #70 fix/topic-70 head {HEAD[:7]} since {HEAD[:7]} v1",
                f"REVIEW_DUE #71 fix/topic-71 head {HEAD[:7]} since ccccccc v1",
                f'REVIEWED #72 fix/topic-72 head {HEAD[:7]} legacy APPROVE report "{REPORT}"',
                "REVIEW_ARGUMENTS --re-review owner/repo#70 --re-review owner/repo#71 --scope auto",
            ],
            lines,
        )
        self.assertEqual([], gh.calls)


class ArchiveReaderTest(unittest.TestCase):
    """The reader over a code-review configuration and archive written under a temporary folder."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(os.path.realpath(temporary.name))
        self.config = self.root / "config.json"
        patched = mock.patch.dict(os.environ, {"CODE_REVIEW_CONFIG": str(self.config)})
        patched.start()
        self.addCleanup(patched.stop)

    def configure(self, repository: str = "Owner/Repo") -> None:
        reviews = self.root / "reviews"
        config = {
            "schema_version": 1,
            "default_repository_set": "primary",
            "repository_sets": {"primary": [repository]},
            "repositories": {
                repository.lower(): {
                    "reviewer": {
                        "id": "generic",
                        "protocol_version": 1,
                        "trusted_ref": None,
                        "scope": "generic",
                        "manifest_path": None,
                    },
                    "checkout_path": str(self.root / "checkout"),
                }
            },
            "archive_root": str(reviews / "archive"),
            "local_mirror_root": None,
            "summary_root": str(reviews / "summaries"),
            "dashboard_file": str(reviews / "dashboard.md"),
            "runtime": "auto",
            "verdict_policy": {"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3},
            "dashboard": {},
        }
        self.config.write_text(json.dumps(config), encoding="utf-8")

    def test_a_missing_or_invalid_configuration_is_unread(self) -> None:
        with self.assertRaisesRegex(premerge_review.ReviewUnread, "^cannot read the code-review configuration: "):
            premerge_review.archive_reader(REPOSITORY)
        self.config.write_text("{", encoding="utf-8")
        with self.assertRaisesRegex(premerge_review.ReviewUnread, "^cannot read the code-review configuration: "):
            premerge_review.archive_reader(REPOSITORY)

    def test_a_repository_the_configuration_does_not_name_is_unread(self) -> None:
        self.configure("owner/other")
        with self.assertRaisesRegex(
            premerge_review.ReviewUnread, "^the code-review configuration does not configure owner/repo$"
        ):
            premerge_review.archive_reader(REPOSITORY)

    def test_a_pull_request_with_no_review_reads_as_none_whatever_the_identity_s_case(self) -> None:
        self.configure()
        self.assertIsNone(premerge_review.archive_reader(REPOSITORY)(20))

    def test_a_review_reads_as_its_head_verdict_and_version_and_an_unreadable_one_is_unread(self) -> None:
        self.configure()
        read = premerge_review.archive_reader(REPOSITORY)
        base = "b" * 40
        found = {
            "head_sha": HEAD,
            "base_sha": base,
            "verdict": "COMMENT",
            "version": 3,
            "source": "record",
            "report": REPORT,
        }
        with mock.patch.object(premerge_review, "reviewed_head", return_value=found) as latest:
            self.assertEqual(reviewed(HEAD, 3, "COMMENT", base=base), read(20))
        with mock.patch.object(premerge_review, "reviewed_head", return_value={**found, "report": None}):
            self.assertEqual(reviewed(HEAD, 3, "COMMENT", None, base=base), read(20))
        legacy = {**found, "base_sha": None, "version": None, "source": "legacy"}
        with mock.patch.object(premerge_review, "reviewed_head", return_value=legacy):
            self.assertEqual(reviewed(HEAD, None, "COMMENT"), read(20))
        self.assertEqual((self.root / "reviews" / "archive", REPOSITORY, 20), latest.call_args.args)
        failing = mock.patch.object(
            premerge_review,
            "reviewed_head",
            side_effect=RecordError("Review JSON payload hash mismatch"),
        )
        with failing, self.assertRaisesRegex(premerge_review.ReviewUnread, "^Review JSON payload hash mismatch$"):
            read(20)


class MainTest(unittest.TestCase):
    def test_main_runs_one_tick_from_the_working_directory(self) -> None:
        with mock.patch.object(shepherd, "tick", return_value=0) as tick:
            self.assertEqual(0, shepherd.main(["--dry-run"]))
        self.assertIs(True, tick.call_args.kwargs["dry_run"])
        git_client, github_client, directory = tick.call_args.args
        self.assertIsInstance(git_client, GitClient)
        self.assertIsInstance(github_client, GitHubClient)
        self.assertEqual(Path.cwd(), directory)
        self.assertIs(print, tick.call_args.kwargs["emit"])
        self.assertIs(premerge_review.archive_reader, tick.call_args.kwargs["reviews"])
        with mock.patch.object(shepherd, "tick", return_value=1) as tick:
            self.assertEqual(1, shepherd.main([]))
        self.assertIs(False, tick.call_args.kwargs["dry_run"])

    def test_the_review_step_finds_skill_core_and_the_code_review_core_on_its_own(self) -> None:
        # A clean interpreter, with neither on sys.path, imports the step. Its own two statements put the code-review
        # core in front of skill-core, each at its folder in this checkout, ahead of the folder the step was found in;
        # the core's modules put skill-core in front again as they load, which leaves that order behind them.
        scripts = Path(premerge_review.__file__).resolve().parent
        skills = scripts.parents[3] / "skills"
        probe = "import sys; sys.path.insert(0, sys.argv[1]); import premerge_review; print(*sys.path, sep='\\n')"
        ran = subprocess.run(
            [sys.executable, "-B", "-I", "-c", probe, str(scripts)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(0, ran.returncode, ran.stderr)
        path = ran.stdout.splitlines()
        core = str(skills / "ejryan89-code-review-core" / "scripts")
        self.assertIn(core, path)
        self.assertEqual(
            [core, str(skills / "ejryan89-skill-core" / "scripts"), str(scripts)],
            path[path.index(core) : path.index(str(scripts)) + 1],
        )

    def test_an_unknown_argument_is_a_usage_error(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            shepherd.main(["--rebase"])
        self.assertEqual(2, raised.exception.code)


def link_folder(target: Path, link: Path) -> None:
    """A real link to a folder: a junction on Windows, which needs no privilege, else a symbolic link."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def test_a_folder_and_a_link_to_it_are_one_path_in_either_order(tmp_path: Path) -> None:
    target, other = tmp_path / "hub", tmp_path / "other"
    target.mkdir()
    other.mkdir()
    link = tmp_path / "linked hub"
    link_folder(target, link)
    assert shepherd.same_path(link, target)
    assert shepherd.same_path(target, link)
    assert not shepherd.same_path(link, other)


def test_no_pattern_reads_a_run_of_a_pull_request_s_body_again() -> None:
    assert_known_shapes({}, shepherd)


def test_a_hold_line_s_reason_is_read_as_the_earlier_pattern_read_it() -> None:
    earlier = re.compile(r"Shepherd-hold:[ \t]*(.*?)[ \t]*")
    assert_matched_alike(earlier, shepherd.HOLD_LINE, "fullmatch", short_texts("a: \t", 6, ("Shepherd-hold:",)))
