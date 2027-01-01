"""Run the complete repository validation suite.

Usage: python -B tests/run_validation.py [options], which --help lists

It runs every regression suite under tests/ and each skill's scripts/ in one pool of worker processes, the longest
first by its recorded seconds, and the policy checks in this process while the pool works, printing their report when
they finish. The policies live in tests/validation/, one module per family, each with its fixture tests beside it as
tests/validation/test_<module>.py, which run in the pool as regression suites. Each Python suite runs as
`python -B -m pytest <suite> --basetemp <folder>`, with a base folder of its own for its temporary folders, from the
repository root, where pytest loads the root conftest.py, and a large one is split into shards, each its own pytest
process that conftest.py's --suite-shard deals the suite's tests to, so no single suite sets the length of the run.
-k selects the policy checks whose name, and the suites whose path, matches a pattern, and a pattern that matches none
of either, alone or beside one that does, is a usage error rather than a run that passes without it. -k selects by name,
so an option that selects by the change, such as --changed, is a usage error beside it. VALIDATION_JOBS sets the number
of workers.

When every changed file is documentation, it runs the policy checks and only the suites that name a changed file or that
job_selection.CHANGE_REACHES adds for one, and, when a changed file is Markdown, the PowerShell analyzer and the
ShellCheck check of Markdown Bash fences; anything else, or a change it cannot determine, runs everything. --full always
runs everything.

--changed, an optional local check of a change, runs the policy checks, the static checks that read a changed file's
kind, and the suites the change reaches: a changed suite, a suite that imports a changed module directly or through
others, one that names a changed file or such an importer, one in the skill a changed file sits in, and the suites
job_selection.CHANGE_REACHES adds, such as the deployer's rendering suite for a shipped skill's files and the floor
suites for a tool floor. A change it cannot determine runs everything.

--pre-push, the run the implement-change repository skill's local_checks.py makes before every push, runs the --changed
selection for a narrow change. For a wide one, a change to the deployer or ejryan89-skill-core, which most suites
import, or one whose selection holds more than job_selection.PRE_PUSH_WIDE_SHARE of the recorded seconds of every job,
it runs the policy checks, the static checks of each kind of file changed, and the suites that read or run a changed
file, as job_selection.pre_push_direct_suites selects them, on at most job_selection.PRE_PUSH_WORKERS workers; it names
each job it runs and says continuous integration runs the rest. A
change it cannot determine is a usage error naming the base, since running everything instead would be the full local
run no session makes.

--pr-body names a file holding the pull request's body, whose `## Upgrade note` the upgrade-notes check reads beside the
notes merged into origin/main since the last tag, and whose `## Forms considered` the forms-considered check holds
filled for a fix; the title-and-body workflow passes the body this way. Without it, the check reads the notes in the
commit messages since that tag on HEAD, the branch's own included. --pr-title names a file holding the pull request's
title, which the title check holds to the typed prefix; that workflow passes it the same way, and without it the check
passes. Given with none of the options that select jobs or a leg, which pull_request_only names, either one limits the
run to the checks that judge the pull request, PULL_REQUEST_POLICIES, starts no suite, and needs none of the validation
tools, since those checks read text and git alone, so the local check of a title and a body is never a full run, and
that workflow's job is one such run. --no-pr-checks leaves PULL_REQUEST_POLICIES out of any other run, and is refused
beside --pr-title or --pr-body: CI's legs pass it on a pull request, whose title and body that workflow judges on each
edit, since without a body the checks would read the branch's commits in its place.

--shard 2/4 runs the second of four legs, as CI's runners do: once -k or the documentation path has selected the
policy checks and suite jobs, tests/validation/job_selection.py deals them across the legs the same way on every leg,
by the seconds tests/validation/job_seconds.json records for each on the leg's platform, so the legs together run
exactly what one run would, each once. At its end a leg notes each passing suite job that took far longer than those
seconds, which are then out of date, and never fails for it. A leg dealt no policy check and no suite job, as one of two
legs is when -k selects a single suite job, is a usage error rather than a pass that ran nothing.

-v prints a line for each suite job as it finishes and, at the head of the policy checks' report, one for each policy
check, each `ok <seconds>s <name>` or `FAIL <seconds>s <name>`, a policy check named by its unittest ID; CI passes -v,
and tools/record_job_seconds.py reads those lines from its logs into tests/validation/job_seconds.json.

The one check that reads GitHub, whether each issue the malformed-input known failures, PENDING, or a refusal gap names
is open, is not run here: tests/known_failure_issues.py runs it alone, importing tests/validation/known_failures.py and
none of this runner's other policy modules, and CI runs that in a job of its own, the only job whose command is given
the run's token, so no policy, no suite, and no process a suite starts holds it.

The policy checks run on the main thread while the pool's thread starts jobs from os.environ and prints each result
to sys.stdout, so no policy check swaps a standard stream or changes the environment, and
suite_discovery.pool_shared_state_problems holds the rule. main takes its streams and environment as parameters, which
its suite, tests/test_run_validation.py, passes, and it constructs each check that judges the pull request with the
--pr-body and --pr-title files it was given rather than setting them anywhere a check reads.

Exit status:
  0  every selected policy check and suite job passed
  1  a policy check or suite job failed, or a last line FAILED <reason> when the runner itself crashed
  2  a usage error, such as a -k pattern that matches nothing, -k beside an option that selects by the change,
     --pre-push when the files changed since the base cannot be determined, an empty selection or a leg dealt nothing, a
     VALIDATION_JOBS that is no worker count, or legs that cannot be dealt; or a missing prerequisite
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import fnmatch
import io
import os
import time
import unittest
from collections.abc import Mapping
from typing import Any, NamedTuple, NoReturn, TextIO, cast, override

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent / "validation"))

import duplication
import entry_point_floor
import exit_tables
import file_presence
import folded_ranges
import fsops_platform
import job_selection
import kinds_table
import known_failures
import language_readers
import line_numbering
import literal_escapes
import markdown_links
import one_helper
import pull_request_body
import pull_request_title
import python_checks
import refusal_steps
import repository_hygiene
import runtime_tables
import shell_targets
import silent_reverts
import skill_grants
import skill_layout
import skill_scripts
import suite_discovery
import toolchain
import tree_readers
import upgrade_notes
import workarounds
import workflows
from dealing import shard_of
from job_pool import (
    OUTPUT_LOCK,
    Job,
    PoolResult,
    append_step_summary,
    run_beside,
    status_line,
    step_summary,
    worker_count,
)
from job_selection import (
    MARKDOWN_SHELL_JOB,
    POWERSHELL_JOB,
    PRE_PUSH_WORKERS,
    all_jobs,
    changed_jobs,
    changed_paths,
    documentation_jobs,
    flatten,
    leg_jobs,
    leg_policies,
    name_patterns,
    outgrown_notes,
    pre_push_jobs,
    start_order,
)
from suite_discovery import regression_suites
from toolchain import report_prerequisite_problems, tool_versions
from validation_support import REPOSITORY_ROOT, PullRequest, PullRequestChecks

from deployer import tools
from tools.release_notes import ReleaseNotesError

INDIRECTION_ALLOWED = {
    "POLICY_MODULES": "lists the policy modules whose checks the runner runs in this process, each read as a whole",
    "PULL_REQUEST_POLICIES": "finds each policy module's own PullRequestChecks classes, so a pull request check added "
    "to a policy module runs without a second list of them",
}
# The modules whose policy checks run in this process while the pool runs the suites. Each policy module's fixture
# tests run in the pool as the regression suite beside it.
POLICY_MODULES = (
    duplication,
    entry_point_floor,
    exit_tables,
    folded_ranges,
    fsops_platform,
    job_selection,
    kinds_table,
    known_failures,
    language_readers,
    line_numbering,
    literal_escapes,
    markdown_links,
    one_helper,
    pull_request_body,
    pull_request_title,
    python_checks,
    refusal_steps,
    repository_hygiene,
    runtime_tables,
    shell_targets,
    silent_reverts,
    skill_grants,
    skill_layout,
    skill_scripts,
    suite_discovery,
    toolchain,
    tree_readers,
    upgrade_notes,
    workarounds,
    workflows,
)

# Documentation no regression suite executes. A suite that names one of these files still runs when it changes.
# Markdown under skills/, agents/, or .claude/ is skill and agent behavior, not documentation.
DOCUMENTATION_DIRECTORIES = ("docs/", ".github/ISSUE_TEMPLATE/")
DOCUMENTATION_FILES = {
    "README.md",
    ".github/CONTRIBUTING.md",
    ".github/SECURITY.md",
    "CLAUDE.md",
    "AGENTS.md",
    ".github/pull_request_template.md",
}

# The policy checks that judge the pull request, each policy module's own PullRequestChecks class, which a run given
# only --pr-title or --pr-body limits itself to.
PULL_REQUEST_POLICIES = tuple(
    check
    for module in POLICY_MODULES
    for check in vars(module).values()
    if isinstance(check, type)
    and issubclass(check, PullRequestChecks)
    and check is not PullRequestChecks
    and check.__module__ == module.__name__
)


def is_documentation(path: str) -> bool:
    return path in DOCUMENTATION_FILES or path.startswith(DOCUMENTATION_DIRECTORIES)


def documentation_only(paths: list[str] | None) -> tuple[bool, str]:
    """Whether every changed file is documentation, and why. Anything uncertain is not."""
    if paths is None:
        return False, "the changed files could not be determined"
    if not paths:
        return False, "no changed files were found"
    others = [path for path in paths if not is_documentation(path)]
    if others:
        return False, f"{len(others)} changed files are not documentation, such as {others[0]}"
    return True, f"all {len(paths)} changed files are documentation"


def shard_option(text: str) -> tuple[int, int]:
    """--shard's `<index>/<count>`, the index counted from 1."""
    try:
        return shard_of(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"expected {error}") from error


def deal_to_leg(
    policies: unittest.TestSuite, jobs: list[Job], shard: tuple[int, int]
) -> tuple[unittest.TestSuite, list[Job], str]:
    """This leg's policy checks and jobs, and the line that says what share of the selection it runs."""
    index, count = shard
    leg_checks, leg_suites = leg_policies(policies, index - 1, count), leg_jobs(jobs, index - 1, count)
    line = (
        f"Shard {index}/{count}: {leg_checks.countTestCases()} of {policies.countTestCases()} policy checks and "
        f"{len(leg_suites)} of {len(jobs)} suite jobs."
    )
    return leg_checks, leg_suites, line


class PolicyLoader(unittest.TestLoader):
    """unittest's loader, but for constructing each check that judges the pull request with the one the run names."""

    def __init__(self, pull_request: PullRequest, *, without_pull_request_checks: bool = False) -> None:
        super().__init__()
        self.pull_request = pull_request
        self.without_pull_request_checks = without_pull_request_checks

    @override
    def loadTestsFromTestCase(self, testCaseClass: type[unittest.TestCase]) -> unittest.TestSuite:
        if not issubclass(testCaseClass, PullRequestChecks):
            return super().loadTestsFromTestCase(testCaseClass)
        if self.without_pull_request_checks:
            return self.suiteClass([])
        names = self.getTestCaseNames(testCaseClass)
        return self.suiteClass([testCaseClass(name, self.pull_request) for name in names])


class TimedPolicyResult(unittest.TextTestResult):
    """unittest's text result, also keeping the seconds unittest measured for each check it ran, by test ID in the
    order they finished, and which of them passed."""

    def __init__(self, *arguments: Any, **options: Any) -> None:
        # Constructed by TextTestRunner with its stream, descriptions, verbosity, and durations.
        super().__init__(*arguments, **options)
        self.seconds: dict[str, float] = {}
        self.passed: set[str] = set()

    @override
    def addDuration(self, test: unittest.TestCase, elapsed: float) -> None:
        super().addDuration(test, elapsed)
        self.seconds[test.id()] = elapsed

    @override
    def addSuccess(self, test: unittest.TestCase) -> None:
        super().addSuccess(test)
        self.passed.add(test.id())


def policy_seconds_lines(result: TimedPolicyResult) -> list[str]:
    """A status line for each check unittest timed, in the order they finished: FAIL for one that failed, raised, had a
    subtest fail, or passed when expected to fail, and ok for one that passed. A check that was skipped or failed as
    expected gets none; nor does one unittest never timed, such as one a decorator skips or whose class's setUpClass
    raised, whose report the block holds."""
    # A failed subtest is reported under its own test case, a check never constructed under the setUpClass holder.
    failed = {
        getattr(test, "test_case", test).id()
        for test in [*(test for test, _ in result.failures + result.errors), *result.unexpectedSuccesses]
    }
    return [
        status_line(name in failed, seconds, name)
        for name, seconds in result.seconds.items()
        if name in failed or name in result.passed
    ]


def run_policies(policies: unittest.TestSuite, verbose: bool, out: TextIO | io.TextIOBase) -> unittest.TestResult:
    """Run the policy checks into a buffer and print their report in one block once they finish, opening, when
    verbose, with each check's status line."""
    report = io.StringIO()
    runner = unittest.TextTestRunner(stream=report, verbosity=2 if verbose else 1, resultclass=TimedPolicyResult)
    result = cast(TimedPolicyResult, runner.run(policies))
    lines = "".join(f"{line}\n" for line in policy_seconds_lines(result)) if verbose else ""
    with OUTPUT_LOCK:
        print(f"Policy checks:\n{lines}{report.getvalue()}", end="", file=out, flush=True)
    return result


class Encodable(io.TextIOBase):
    """A text stream that writes what the stream it wraps cannot encode as backslash escapes, so a report quoting what
    a suite printed, a replacement character included, reaches its closing line on a legacy code page."""

    def __init__(self, stream: TextIO | io.TextIOBase) -> None:
        super().__init__()
        self.stream = stream

    @override
    def write(self, text: str) -> int:
        encoding = getattr(self.stream, "encoding", None) or "utf-8"
        self.stream.write(text.encode(encoding, "backslashreplace").decode(encoding))
        return len(text)

    @override
    def flush(self) -> None:
        # A stream that is gone, as a test's is once the test ends, has nothing left to flush.
        if not self.stream.closed:
            self.stream.flush()


class UsageParser(argparse.ArgumentParser):
    """An argument parser that writes a usage error to the stream it is given, so the runner's own checks read the
    error without swapping sys.stderr beside the pool."""

    def __init__(self, *, errors: TextIO | None = None, **options: Any) -> None:
        super().__init__(**options)
        self.errors = errors

    @override
    def error(self, message: str) -> NoReturn:
        stream = sys.stderr if self.errors is None else self.errors
        self.print_usage(stream)
        stream.write(f"{self.prog}: error: {message}\n")
        raise SystemExit(2)


def parse_arguments(argv: list[str] | None, errors: TextIO | None = None) -> argparse.Namespace:
    parser = UsageParser(errors=errors, description="Run the repository's policy checks and regression suites.")
    parser.add_argument(
        "-k",
        dest="patterns",
        action="append",
        default=[],
        metavar="PATTERN",
        help="run only the policy checks whose name, and the suites whose path, match; repeatable",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="list each suite as it finishes and each policy check with its seconds once they finish",
    )
    reach = parser.add_mutually_exclusive_group()
    reach.add_argument("--full", action="store_true", help="run every suite even when only documentation changed")
    reach.add_argument(
        "--changed",
        action="store_true",
        help="run the policy checks and the static checks and suites the files changed since the base reach",
    )
    reach.add_argument(
        "--pre-push",
        action="store_true",
        help="before a push: --changed's selection of a narrow change, or of a wide one the jobs that read or run it",
    )
    parser.add_argument(
        "--pr-body",
        type=Path,
        metavar="FILE",
        help="a file holding the pull request body, whose ## Upgrade note the upgrade-notes check reads",
    )
    parser.add_argument(
        "--pr-title",
        type=Path,
        metavar="FILE",
        help="a file holding the pull request title, which the title check holds to the typed prefix",
    )
    parser.add_argument(
        "--no-pr-checks",
        action="store_true",
        help="leave the checks that judge the pull request out, as CI's legs do on a pull request, where the title "
        "and body workflow runs them",
    )
    parser.add_argument(
        "--shard",
        type=shard_option,
        metavar="INDEX/COUNT",
        help="run leg INDEX of COUNT: a share of the selected policy checks and suites, dealt alike on every leg",
    )
    arguments = parser.parse_args(argv)
    if arguments.changed and arguments.patterns:
        parser.error("argument --changed: not allowed with argument -k, which selects by name instead")
    if arguments.pre_push and arguments.patterns:
        parser.error("argument --pre-push: not allowed with argument -k, which selects by name instead")
    if arguments.full and arguments.patterns:
        parser.error("argument --full: not allowed with argument -k, which selects by name instead")
    if arguments.no_pr_checks:
        given = [
            option for option, path in (("--pr-title", arguments.pr_title), ("--pr-body", arguments.pr_body)) if path
        ]
        if given:
            parser.error(f"argument --no-pr-checks: not allowed with argument {given[0]}, which those checks read")
    for option, path in (("--pr-body", arguments.pr_body), ("--pr-title", arguments.pr_title)):
        problem = file_problem(option, path)
        if problem is not None:
            parser.error(problem)
    return arguments


def file_problem(option: str, path: Path | None) -> str | None:
    """Why an option's file cannot be read as one, or None when it is a file or the option was not given: a path where
    nothing is, a link to nothing included, as not there, something else as not a file, and one whose stat fails as
    that, each named as itself."""
    if path is None:
        return None
    try:
        present = file_presence.is_present(path)
    except file_presence.NotAFile:
        return f"{option} is not a file: {path}"
    except OSError as error:
        return f"{option} cannot be examined: {path}: {error.strerror or error}"
    return None if present else f"{option} does not exist: {path}"


def pull_request_only(arguments: argparse.Namespace) -> bool:
    """Whether the run checks only the pull request: --pr-title or --pr-body was given, and nothing that selects the
    run's jobs or its leg."""
    given = arguments.pr_title is not None or arguments.pr_body is not None
    selecting = arguments.patterns or arguments.changed or arguments.pre_push or arguments.full or arguments.shard
    return given and not selecting


def select_jobs(arguments: argparse.Namespace, base: str) -> tuple[list[Job], str]:
    """The jobs a run without -k selects and the line that says why: every job with --full; with --changed the static
    checks and suites the change since base reaches; otherwise, when every changed file is documentation, the fence
    checks and the suites that name or read a changed file; and every job when the changed files cannot be
    determined."""
    paths, unknown = (None, "") if arguments.full else read_changed_paths(base)
    if arguments.changed:
        if paths is None:
            return all_jobs(), f"Full validation: the files changed since {base} could not be determined{unknown}."
        jobs = changed_jobs(REPOSITORY_ROOT, paths)
        return jobs, (
            f"Changed files: {len(paths)} files changed since {base}. Running the policy checks and the "
            f"{len({job.name for job in jobs})} static checks and suites they reach; pass --full to run every suite."
        )
    only, reason = (False, "--full was given") if arguments.full else documentation_only(paths)
    if not only or paths is None:
        return all_jobs(), f"Full validation: {reason}{unknown}."
    jobs = documentation_jobs(REPOSITORY_ROOT, paths, regression_suites())
    fences = [job.label for job in jobs if job.label in (POWERSHELL_JOB, MARKDOWN_SHELL_JOB)]
    suites = sorted({job.name for job in jobs if job.label not in fences})
    return jobs, (
        f"Documentation only: {reason} since {base}. Running the policy checks, "
        + (f"the {len(fences)} Markdown fence checks, " if fences else "")
        + f"and the {len(suites)} suites that name or read a changed file; pass --full to run every suite."
    )


def read_changed_paths(base: str) -> tuple[list[str] | None, str]:
    """The files changed since base, or None and why, in parentheses after a space, when they cannot be determined."""
    try:
        return changed_paths(REPOSITORY_ROOT, base), ""
    except ReleaseNotesError as error:
        return None, f" ({error})"


class UndeterminedChange(Exception):
    """--pre-push could not tell the files changed since the base, so it runs nothing."""


def pre_push_selection(base: str) -> tuple[list[Job], str, bool]:
    """--pre-push's jobs, the lines that say why, and whether the change is wide; UndeterminedChange, naming the base,
    when the changed files cannot be determined."""
    paths, unknown = read_changed_paths(base)
    if paths is None:
        raise UndeterminedChange(
            f"--pre-push cannot tell the files changed since {base}{unknown}; fetch {base} and run it again"
        )
    jobs, reason = pre_push_jobs(REPOSITORY_ROOT, paths)
    count = len({job.name for job in jobs})
    changed = f"Before a push: {len(paths)} files changed since {base}"
    if reason is None:
        return (
            jobs,
            (
                f"{changed}, a narrow change. Running the policy checks and the {count} static checks and suites "
                "--changed selects."
            ),
            False,
        )
    listed = "".join(f"\n  {name}" for name in dict.fromkeys(job.name for job in jobs))
    return (
        jobs,
        (
            f"{changed}, a wide change: {reason}. Running the policy checks and the {count} static checks and suites "
            f"that read or run a changed file, on at most {PRE_PUSH_WORKERS} workers; continuous integration runs "
            "the rest."
            f"{listed}"
        ),
        True,
    )


class Run(NamedTuple):
    """What a run's report says besides its results: how its jobs were chosen, its leg, its tools, and its seconds."""

    mode: str
    leg: str | None
    versions: dict[str, tuple[int, ...] | None]
    seconds: float


def report_run(
    policy_result: unittest.TestResult,
    pool: PoolResult,
    jobs: int,
    run: Run,
    out: TextIO | io.TextIOBase,
    environment: Mapping[str, str],
) -> bool:
    """Print each passing job's notes, with one more on a leg for each job far over its recorded seconds, each retried
    and failed job, and the closing line to out, append the step summary to the file environment names, and return
    whether the run passed."""
    failures, retries, notes, seconds = pool
    if run.leg:
        outgrown = outgrown_notes(seconds)
        notes = {label: [*notes.get(label, []), *outgrown.get(label, [])] for label in sorted({*notes, *outgrown})}
    # Each note is indented, so no line a suite wrote starts a line a reader of the log takes for the runner's own.
    for label, kept in notes.items():
        print(
            f"\n{'=' * 70}\nNOTED {label}\n{'-' * 70}\n" + "\n".join(f"  {note}" for note in kept), file=out, flush=True
        )
    retried = {retry.job.label: f"{retry.ending}\nStarted once more, it {retry.result}." for retry in retries}
    for label, note in retried.items():
        print(f"\n{'=' * 70}\nRETRIED {label}\n{'-' * 70}\n{note}", file=out, flush=True)
    for failure in failures:
        print(f"\n{'=' * 70}\nFAILED {failure.job.label}\n{'-' * 70}\n{failure.report}", file=out, flush=True)
    passed = policy_result.wasSuccessful() and not failures
    failed_policies = policy_result.failures + policy_result.errors
    print(
        f"\n{f'Shard {run.leg}: ' if run.leg else ''}{policy_result.testsRun} policy checks and {jobs} suite jobs in "
        f"{run.seconds:.0f}s: "
        + (
            "validation passed."
            if passed
            else f"validation FAILED ({len(failed_policies)} policy checks and {len(failures)} suite jobs failed)."
        ),
        file=out,
    )
    failed = [f"policy {test.id().rsplit('.', 1)[-1]}" for test, _ in failed_policies]
    failed += [failure.job.label for failure in failures]
    details = {
        failure.job.label: failure.report
        for failure in failures
        if failure.raised or failure.terminated or failure.timed_out
    }
    summary = step_summary(
        tools.python_version(),
        run.versions,
        run.mode,
        policy_result.testsRun,
        jobs,
        run.seconds,
        failed,
        details,
        run.leg,
        retried,
        notes,
    )
    append_step_summary(environment, summary)
    return passed


def chosen_jobs(
    arguments: argparse.Namespace, base: str, workers: int, out: TextIO | io.TextIOBase, errors: TextIO
) -> tuple[list[Job], str, int] | None:
    """The jobs a run without -k selects, the lines that say why, printed to out, and the workers to run them on, at
    most PRE_PUSH_WORKERS for a wide change's reduced selection; None, once the refusal is printed to errors, for a
    --pre-push run that cannot tell what changed."""
    if not arguments.pre_push:
        jobs, mode = select_jobs(arguments, base)
        print(mode, file=out, flush=True)
        return jobs, mode, workers
    try:
        jobs, mode, wide = pre_push_selection(base)
    except UndeterminedChange as error:
        print(f"run_validation.py: error: {error}", file=errors)
        return None
    print(mode, file=out, flush=True)
    return jobs, mode, min(workers, PRE_PUSH_WORKERS) if wide else workers


def base_of(environment: Mapping[str, str]) -> str:
    """The base a run compares with: origin's branch GITHUB_BASE_REF names, as continuous integration sets it on a pull
    request, or origin/main."""
    return f"origin/{environment.get('GITHUB_BASE_REF') or 'main'}"


def unmatched_patterns(patterns: list[str], policies: unittest.TestSuite, jobs: list[Job]) -> list[str]:
    """The -k patterns, each as given, that match no loaded policy check's ID and no selected suite job's name:
    unittest keeps a check any one pattern matches, so a pattern beside one that matches would otherwise drop out."""
    names = [*(check.id() for check in flatten(policies)), *(job.name for job in jobs)]
    return [
        given
        for given, pattern in zip(patterns, name_patterns(patterns), strict=True)
        if not any(fnmatch.fnmatchcase(name, pattern) for name in names)
    ]


def main(
    argv: list[str] | None = None,
    *,
    out: TextIO | io.TextIOBase | None = None,
    errors: TextIO | None = None,
    environment: Mapping[str, str] | None = None,
) -> int:
    """Run the validation. Its own output goes to out, a usage error or an empty selection to errors, and it reads the
    base branch, the worker count, and the step summary's path from environment: sys.stdout, sys.stderr, and
    os.environ unless given."""
    out = Encodable(sys.stdout if out is None else out)
    errors = sys.stderr if errors is None else errors
    environment = os.environ if environment is None else environment
    arguments = parse_arguments(argv, errors)
    try:
        workers = worker_count(environment)
    except ValueError as error:
        print(f"run_validation.py: error: {error}", file=errors)
        return 2
    limited = pull_request_only(arguments)
    # The pull request checks read text and git alone, so a run of only them needs none of the validation tools, and
    # the job that runs them on each edit of a pull request installs none.
    versions = {} if limited else tool_versions()
    if not limited and report_prerequisite_problems(versions):
        return 2
    started = time.perf_counter()
    patterns = name_patterns(arguments.patterns)
    loader = PolicyLoader(
        PullRequest(arguments.pr_body, arguments.pr_title), without_pull_request_checks=arguments.no_pr_checks
    )
    if patterns:
        loader.testNamePatterns = patterns
    if limited:
        policies = unittest.TestSuite(loader.loadTestsFromTestCase(check) for check in PULL_REQUEST_POLICIES)
    else:
        policies = unittest.TestSuite(loader.loadTestsFromModule(module) for module in POLICY_MODULES)
    if limited:
        jobs = []
        mode = (
            f"Pull request checks only: {', '.join(check.__name__ for check in PULL_REQUEST_POLICIES)}, since "
            "--pr-title or --pr-body was given with no -k, --changed, --pre-push, --full, or --shard; no suite runs."
        )
        print(mode, file=out, flush=True)
    elif patterns:
        jobs = [job for job in all_jobs() if any(fnmatch.fnmatchcase(job.name, pattern) for pattern in patterns)]
        mode = f"Selected by -k {' '.join(arguments.patterns)}."
    else:
        chosen = chosen_jobs(arguments, base_of(environment), workers, out, errors)
        if chosen is None:
            return 2
        jobs, mode, workers = chosen
    unmatched = unmatched_patterns(arguments.patterns, policies, jobs)
    if unmatched:
        print("".join(f"No policy check or suite matches {pattern}.\n" for pattern in unmatched), end="", file=errors)
        return 2
    # Whatever chose the run, one that holds nothing would pass empty.
    if not policies.countTestCases() and not jobs:
        print(f"No policy check or suite job is selected: {mode}", file=errors)
        return 2
    leg = f"{arguments.shard[0]}/{arguments.shard[1]}" if arguments.shard else None
    if arguments.shard:
        try:
            policies, jobs, share = deal_to_leg(policies, jobs, arguments.shard)
        except ValueError as error:
            print(f"run_validation.py: error: the legs cannot be dealt: {error}", file=errors)
            return 2
        mode = f"{mode} {share}"
        # A leg dealt nothing, as one of two legs of a single suite job is, would pass having run nothing.
        if not policies.countTestCases() and not jobs:
            print(f"Shard {leg} is dealt no policy check and no suite job: {mode}", file=errors)
            return 2
        print(share, file=out, flush=True)

    print(
        f"Running {policies.countTestCases()} policy checks beside {len(jobs)} suite jobs on {workers} workers.",
        file=out,
        flush=True,
    )
    policy_result, pool = run_beside(
        lambda: run_policies(policies, arguments.verbose, out), start_order(jobs), arguments.verbose, workers
    )
    passed = report_run(
        policy_result,
        pool,
        len(jobs),
        Run(mode, leg, versions, time.perf_counter() - started),
        out,
        environment,
    )
    return 0 if passed else 1


if __name__ == "__main__":
    # ejryan89-skill-core's runner writes UTF-8, so a report quoting what a suite printed, its replacement characters
    # included, ends with its closing line and its step summary on any console, and a crash of the runner itself prints
    # its FAILED line on stdout and then its traceback on stderr.
    run_main(main, errors="backslashreplace", traceback_requested=lambda: True)
