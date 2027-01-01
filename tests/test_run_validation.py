"""Regression tests for tests/run_validation.py: what its options select, the usage errors it refuses before any
check runs, the pull request it gives the checks that judge one, and how it reports a retried, a terminated, or a
failed job. Each reads main's output through the stream and the environment it is given."""

from __future__ import annotations

import argparse
import ast
import contextlib
import functools
import importlib
import inspect
import io
import os
import re
import shlex
import sys
import tempfile
import unittest
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent / "validation"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))

import executable_locator
import file_presence
import job_selection
import known_failures
import workflows
from git_client import MISSING_GIT
from job_pool import Failure, Job, PoolResult, Retry
from job_selection import MARKDOWN_SHELL_JOB, PRE_PUSH_WORKERS, flatten
from suite_names import is_suite_name
from validation_support import REPOSITORY_ROOT, PullRequest, PullRequestChecks

from deployer import platform_support
from tests import run_validation
from tests.run_validation import documentation_only, is_documentation, main, parse_arguments, shard_option
from tools import record_job_seconds


@contextlib.contextmanager
def git_not_on_path() -> Iterator[None]:
    """PATH names a folder that does not exist and no link folder is searched, so the real locator finds no git and
    the real client raises its own failure."""
    nowhere = str(Path(__file__).resolve().parent / "no git here")
    with mock.patch.dict(os.environ, {"PATH": nowhere}), mock.patch.object(executable_locator, "link_folders", list):
        yield


class DocumentationDecision(unittest.TestCase):
    def test_documentation_paths_are_classified(self) -> None:
        for path in (
            "docs/skills.md",
            "docs/new/guide.md",
            "README.md",
            ".github/CONTRIBUTING.md",
            ".github/SECURITY.md",
            "CLAUDE.md",
            "AGENTS.md",
            ".github/ISSUE_TEMPLATE/bug.md",
            ".github/pull_request_template.md",
        ):
            with self.subTest(path=path):
                self.assertTrue(is_documentation(path))
        for path in (
            "skills/repo-cleanup/SKILL.md",
            "skills/README.md",
            "agents/code-review-reviewer.md",
            ".claude/skills/change-skill/SKILL.md",
            ".agents/skills/change-skill/SKILL.md",
            ".github/workflows/validate.yml",
            "tests/run_validation.py",
            "deployer/source.py",
            "source.json",
            "docs",
            "LICENSE",
            "readme.md",
        ):
            with self.subTest(path=path):
                self.assertFalse(is_documentation(path))

    def test_only_a_change_that_is_all_documentation_skips_the_suites(self) -> None:
        self.assertEqual(
            (True, "all 2 changed files are documentation"), documentation_only(["README.md", "docs/skills.md"])
        )
        for paths, reason in (
            (None, "could not be determined"),
            ([], "no changed files"),
            (
                ["docs/skills.md", "skills/repo-cleanup/SKILL.md"],
                "1 changed files are not documentation, such as skills/",
            ),
        ):
            with self.subTest(paths=paths):
                only, why = documentation_only(paths)
                self.assertFalse(only)
                self.assertIn(reason, why)


class KnownFailureIssuesOption(unittest.TestCase):
    def test_the_runner_never_asks_github_since_its_own_program_does(self) -> None:
        # tests/known_failure_issues.py asks, importing tests/validation/known_failures.py and none of the runner's
        # other policy modules; the runner's old option
        # is a usage error, so no run of the runner's process reads GitHub.
        error = io.StringIO()
        with (
            mock.patch.object(known_failures, "open_issue_problems") as asked,
            self.assertRaises(SystemExit) as raised,
        ):
            main(["--known-failure-issues"], errors=error)
        self.assertEqual(2, raised.exception.code)
        self.assertIn("unrecognized arguments: --known-failure-issues", error.getvalue())
        asked.assert_not_called()


class PullRequestBodyOption(unittest.TestCase):
    def test_a_body_that_does_not_exist_is_a_usage_error_before_any_check_runs(self) -> None:
        missing = REPOSITORY_ROOT / "tests" / "no such body.md"
        error = io.StringIO()
        with (
            mock.patch.object(run_validation, "tool_versions") as versions,
            self.assertRaises(SystemExit) as raised,
        ):
            main(["--pr-body", str(missing)], errors=error)
        self.assertEqual(2, raised.exception.code)
        self.assertIn(f"--pr-body does not exist: {missing}", error.getvalue())
        versions.assert_not_called()

    def test_a_title_that_does_not_exist_is_a_usage_error_before_any_check_runs(self) -> None:
        missing = REPOSITORY_ROOT / "tests" / "no such title.txt"
        error = io.StringIO()
        with (
            mock.patch.object(run_validation, "tool_versions") as versions,
            self.assertRaises(SystemExit) as raised,
        ):
            main(["--pr-title", str(missing)], errors=error)
        self.assertEqual(2, raised.exception.code)
        self.assertIn(f"--pr-title does not exist: {missing}", error.getvalue())
        versions.assert_not_called()

    def test_a_folder_given_as_a_title_or_body_is_named_not_a_file_and_a_link_to_nothing_as_not_there(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary) / "title.txt"
            folder.mkdir()
            cases = [(folder, "is not a file")]
            if sys.platform != "win32":  # a symbolic link to a file needs a privilege on Windows
                link = Path(temporary) / "body.md"
                link.symlink_to(Path(temporary) / "nowhere.md")
                cases.append((link, "does not exist"))
            for path, wording in cases:
                for option in ("--pr-title", "--pr-body"):
                    error = io.StringIO()
                    with (
                        self.subTest(option=option, path=path.name),
                        mock.patch.object(run_validation, "tool_versions") as versions,
                        self.assertRaises(SystemExit) as raised,
                    ):
                        main([option, str(path)], errors=error)
                    self.assertEqual(2, raised.exception.code)
                    self.assertIn(f"{option} {wording}: {path}", error.getvalue())
                    versions.assert_not_called()

    def test_a_title_or_body_whose_stat_fails_is_a_usage_error_naming_the_failure_never_a_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "title.txt"
            path.write_text("fix: a title\n", encoding="utf-8")
            real_stat = os.stat

            def stat(target: Any, *arguments: Any, **keywords: Any) -> Any:
                if Path(target) == path:
                    raise PermissionError(13, "Permission denied", str(path))
                return real_stat(target, *arguments, **keywords)

            for option in ("--pr-title", "--pr-body"):
                error = io.StringIO()
                with (
                    self.subTest(option=option),
                    mock.patch.object(run_validation, "tool_versions") as versions,
                    mock.patch.object(os, "stat", stat),
                    self.assertRaises(SystemExit) as raised,
                ):
                    main([option, str(path)], errors=error)
                self.assertEqual(2, raised.exception.code)
                self.assertIn(f"{option} cannot be examined: {path}: Permission denied", error.getvalue())
                versions.assert_not_called()

    def test_the_body_and_the_title_reach_each_check_that_judges_the_pull_request(self) -> None:
        body, title = REPOSITORY_ROOT / "tests" / "run_validation.py", REPOSITORY_ROOT / "conftest.py"
        loaded: list[unittest.TestSuite] = []

        def policies_run(policies: unittest.TestSuite, *_: object) -> unittest.TestResult:
            loaded.append(policies)
            return unittest.TestResult()

        with (
            mock.patch.object(run_validation, "tool_versions", return_value={}),
            mock.patch.object(run_validation, "report_prerequisite_problems", return_value=False),
            mock.patch.object(run_validation, "all_jobs", return_value=[]),
            mock.patch.object(run_validation, "run_policies", side_effect=policies_run),
            mock.patch.object(run_validation, "run_beside", side_effect=lambda run, *_: (run(), PoolResult([], []))),
        ):
            code = main(
                [
                    *(
                        "-k",
                        "*PullRequestTitlePolicies.*",
                        "-k",
                        "*UpgradeNotesPolicies.*",
                        "-k",
                        "*SilentRevertPolicies.*",
                    ),
                    *("--pr-body", str(body), "--pr-title", str(title)),
                ],
                out=io.StringIO(),
                environment={},
            )
        self.assertEqual(0, code)
        checks = [check for check in flatten(loaded[0]) if isinstance(check, PullRequestChecks)]
        self.assertEqual(
            {"PullRequestTitlePolicies", "SilentRevertPolicies", "UpgradeNotesPolicies"},
            {type(check).__name__ for check in checks},
        )
        for check in checks:
            with self.subTest(check=check.id()):
                self.assertEqual(PullRequest(body, title), check.pull_request)

    def test_a_check_constructed_without_a_pull_request_judges_no_body_and_no_title(self) -> None:
        check = PullRequestChecks()
        self.assertEqual(PullRequest(), check.pull_request)
        self.assertIsNone(check.pull_request.body_text())
        self.assertIsNone(check.pull_request.title_text())

    def test_a_title_and_body_saved_with_a_byte_order_mark_are_judged_as_typed(self) -> None:
        # A Windows editor may save the mark before the text, which a utf-8 read keeps at the head of the title.
        with tempfile.TemporaryDirectory() as temporary:
            title, body = Path(temporary) / "title.txt", Path(temporary) / "body.md"
            title.write_bytes(b"\xef\xbb\xbffix(deployer): keep a thing\n")
            body.write_bytes(b"\xef\xbb\xbf## Summary\n")
            pull_request = PullRequest(body, title)
            self.assertEqual("fix(deployer): keep a thing\n", pull_request.title_text())
            self.assertEqual("## Summary\n", pull_request.body_text())


class ShardOption(unittest.TestCase):
    def test_a_shard_is_an_index_from_one_up_to_its_count(self) -> None:
        self.assertEqual((1, 1), shard_option("1/1"))
        self.assertEqual((2, 4), shard_option("2/4"))
        self.assertEqual((4, 4), shard_option("4/4"))
        for text in ("0/4", "5/4", "2/0", "2", "2/4/8", "-1/4", " 2/4", "a/b", "02/4"):
            with self.subTest(text=text), self.assertRaises(argparse.ArgumentTypeError):
                shard_option(text)

    def test_a_shard_outside_its_count_is_a_usage_error_before_any_check_runs(self) -> None:
        error = io.StringIO()
        with mock.patch.object(run_validation, "tool_versions") as versions, self.assertRaises(SystemExit) as raised:
            main(["--shard", "5/4"], errors=error)
        self.assertEqual(2, raised.exception.code)
        self.assertIn("argument --shard: expected <index>/<count>", error.getvalue())
        versions.assert_not_called()


def recording_pool(calls: list[tuple[int, list[Job]]]) -> Any:
    """A pool that records the worker count and the jobs it was given, and runs nothing."""

    def pool(_policies: object, jobs: list[Job], _verbose: bool, count: int) -> tuple[Any, PoolResult]:
        calls.append((count, jobs))
        return unittest.TestResult(), PoolResult([], [])

    return pool


class StartOrder(unittest.TestCase):
    """The order main starts the selected suite jobs in, seen through the real pool on one worker."""

    MANY = "tests/test_many.py"
    FAULTS = "tests/malformed_input/test_faults_stat.py"
    SINGLE = "tests/test_single.py"

    def started(self, argv: list[str], *, table: mock.Mock) -> tuple[int, list[str]]:
        """main's exit code and the labels of the jobs in the order they started, with `table` as the recorded seconds:
        a suite of one test in two shards, a suite of one test, and, given last, a suite of many tests."""
        order: list[str] = []
        sharded = f"{self.FAULTS} [shard 1/2]", f"{self.FAULTS} [shard 2/2]"
        labels = [
            *((label, self.FAULTS, 1) for label in sharded),
            (self.SINGLE, self.SINGLE, 1),
            (self.MANY, self.MANY, 200),
        ]
        jobs = [Job(label, name, weight, functools.partial(order.append, label)) for label, name, weight in labels]
        with (
            mock.patch.object(run_validation, "tool_versions", return_value={}),
            mock.patch.object(run_validation, "report_prerequisite_problems", return_value=False),
            mock.patch.object(run_validation, "all_jobs", return_value=jobs),
            mock.patch.object(job_selection, "recorded_job_seconds", table),
        ):
            code = main(
                ["-k", self.MANY, "-k", self.FAULTS, "-k", self.SINGLE, *argv],
                out=io.StringIO(),
                errors=io.StringIO(),
                environment={"VALIDATION_JOBS": "1"},
            )
        return code, order

    def recorded(self, seconds: dict[str, float]) -> mock.Mock:
        return mock.Mock(return_value={platform_support.PLATFORM_NAME: seconds})

    def test_a_suite_of_one_long_test_starts_before_a_suite_of_many_short_ones(self) -> None:
        table = self.recorded({self.MANY: 12.0, self.FAULTS: 20.0, self.SINGLE: 261.0})
        shards = [f"{self.FAULTS} [shard {index}/2]" for index in (1, 2)]
        self.assertEqual((0, [self.SINGLE, self.MANY, *shards]), self.started([], table=table))

    def test_a_leg_starts_a_shard_by_its_share_of_its_suite_though_the_other_shards_run_on_other_legs(self) -> None:
        # Each leg gets one 50-second shard of the 100-second suite beside a longer job. Counted as its whole suite, for
        # want of the shard on the other leg, it would start first.
        table = self.recorded({self.MANY: 60.0, self.FAULTS: 100.0, self.SINGLE: 55.0})
        legs = [self.started(["--shard", f"{index}/2"], table=table) for index in (1, 2)]
        self.assertEqual(
            [(0, [self.MANY, f"{self.FAULTS} [shard 2/2]"]), (0, [self.SINGLE, f"{self.FAULTS} [shard 1/2]"])], legs
        )

    def test_a_table_that_cannot_be_read_leaves_the_order_to_the_test_counts_and_fails_no_run(self) -> None:
        table = mock.Mock(side_effect=ValueError("job_seconds.json cannot be read as JSON"))
        shards = [f"{self.FAULTS} [shard {index}/2]" for index in (1, 2)]
        self.assertEqual((0, [self.MANY, *shards, self.SINGLE]), self.started([], table=table))


class SelectionOptions(unittest.TestCase):
    """What -k and --changed select, read through the stream and the environment main is given."""

    def run_main(self, argv: list[str], **patches: Any) -> tuple[int, str, str, list[list[Job]]]:
        """main's exit code, output, error output, and the jobs it gave the pool, with the tools and the files the
        checks read held still and the named functions of this module replaced."""
        started: list[list[Job]] = []

        def pool_runs(_policies: object, jobs: list[Job], *_: object) -> tuple[unittest.TestResult, PoolResult]:
            started.append(jobs)
            return unittest.TestResult(), PoolResult([], [])

        printed, error = io.StringIO(), io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(run_validation, "tool_versions", return_value={}))
            stack.enter_context(mock.patch.object(run_validation, "report_prerequisite_problems", return_value=False))
            stack.enter_context(mock.patch.object(run_validation, "run_beside", side_effect=pool_runs))
            for name, replacement in patches.items():
                stack.enter_context(mock.patch.object(run_validation, name, replacement))
            code = main(argv, out=printed, errors=error, environment={})
        return code, printed.getvalue(), error.getvalue(), started

    def test_a_pattern_matching_no_policy_check_and_no_suite_is_a_usage_error_before_any_job_starts(self) -> None:
        unmatched = Job("tests/test_other.py", "tests/test_other.py", 1, lambda: None)
        code, _, error, started = self.run_main(
            ["-k", "zz names nothing"], all_jobs=mock.Mock(return_value=[unmatched])
        )
        self.assertEqual(2, code)
        self.assertEqual("No policy check or suite matches zz names nothing.\n", error)
        self.assertEqual([], started)

    def test_a_pattern_matching_nothing_beside_one_that_matches_is_a_usage_error_naming_it(self) -> None:
        suite = Job("tests/test_other.py", "tests/test_other.py", 1, lambda: None)
        for argv in (
            ["-k", "test_other", "-k", "zz names nothing"],
            ["-k", "PullRequestTitlePolicies", "-k", "zz names nothing", "-k", "yy?names*nothing"],
        ):
            with self.subTest(argv=argv):
                code, _, error, started = self.run_main(argv, all_jobs=mock.Mock(return_value=[suite]))
                self.assertEqual(2, code)
                unmatched = argv[3::2]
                self.assertEqual("".join(f"No policy check or suite matches {name}.\n" for name in unmatched), error)
                self.assertEqual([], started)

    def test_a_run_without_a_pattern_that_selects_nothing_is_a_usage_error_naming_how_it_selected(self) -> None:
        # The policy modules always hold checks, so only a run with none of them reaches the refusal without -k.
        code, _, error, started = self.run_main(
            ["--changed"],
            POLICY_MODULES=(),
            changed_paths=mock.Mock(return_value=["LICENSE"]),
            changed_jobs=mock.Mock(return_value=[]),
        )
        self.assertEqual(2, code)
        self.assertEqual(
            "No policy check or suite job is selected: Changed files: 1 files changed since origin/main. Running the "
            "policy checks and the 0 static checks and suites they reach; pass --full to run every suite.\n",
            error,
        )
        self.assertEqual([], started)

    def test_a_leg_dealt_no_policy_check_and_no_suite_job_is_a_usage_error_never_a_pass(self) -> None:
        # One suite job and no policy check across two legs leaves one leg with nothing, which would pass empty.
        suite = Job("suite x.py", "suite x.py", 1, print)
        outcomes = {
            shard: self.run_main(["-k", "suite x.py", "--shard", shard], all_jobs=mock.Mock(return_value=[suite]))
            for shard in ("1/2", "2/2")
        }
        refused = [shard for shard, (code, *_) in outcomes.items() if code == 2]
        self.assertEqual(1, len(refused))
        code, printed, error, started = outcomes[refused[0]]
        self.assertEqual([], started)
        self.assertNotIn("validation passed", printed)
        self.assertEqual(
            f"Shard {refused[0]} is dealt no policy check and no suite job: Selected by -k suite x.py. "
            f"Shard {refused[0]}: 0 of 0 policy checks and 0 of 1 suite jobs.\n",
            error,
        )
        (other,) = set(outcomes) - set(refused)
        code, printed, error, started = outcomes[other]
        self.assertEqual((0, "", [[suite]]), (code, error, started))
        self.assertIn("validation passed", printed)

    def test_no_continuous_integration_leg_is_dealt_nothing_so_none_meets_the_refusal(self) -> None:
        # CI never passes -k, so each leg loads every policy check and is dealt its share of them. Each leg of every
        # job in validate.yml whose step runs this runner, read from its matrix, gets at least one check.
        tree = workflows.read_workflow((REPOSITORY_ROOT / ".github" / "workflows" / "validate.yml").read_text("utf-8"))
        assert isinstance(tree, dict)
        jobs = tree["jobs"]
        assert isinstance(jobs, dict)
        shards: dict[str, list[str]] = {}
        for name, job in jobs.items():
            assert isinstance(job, dict)
            steps = job.get("steps")
            runs = isinstance(steps, list) and any(
                isinstance(step, dict) and "tests/run_validation.py" in str(step.get("run", "")) for step in steps
            )
            if not runs:
                continue
            strategy = job.get("strategy")
            matrix = strategy.get("matrix") if isinstance(strategy, dict) else None
            legs = matrix.get("shard") if isinstance(matrix, dict) else None
            assert isinstance(legs, list), f"the {name} job runs the validation without a shard matrix"
            shards[name] = [str(leg) for leg in legs]
        self.assertEqual({"suite", "linux", "macos"}, set(shards))
        loader = run_validation.PolicyLoader(PullRequest())
        policies = unittest.TestSuite(loader.loadTestsFromModule(module) for module in run_validation.POLICY_MODULES)
        for shard in sorted({leg for legs in shards.values() for leg in legs}):
            with self.subTest(shard=shard):
                checks, _, _ = run_validation.deal_to_leg(policies, [], shard_option(shard))
                self.assertGreater(checks.countTestCases(), 0)

    def test_every_pattern_matching_a_policy_check_or_a_suite_runs(self) -> None:
        suite = Job("tests/test_other.py", "tests/test_other.py", 1, lambda: None)
        code, printed, error, started = self.run_main(
            ["-k", "test_other", "-k", "PullRequestTitlePolicies"], all_jobs=mock.Mock(return_value=[suite])
        )
        self.assertEqual((0, ""), (code, error))
        self.assertEqual([[suite]], started)
        self.assertRegex(printed, r"\ARunning [1-9][0-9]* policy checks beside 1 suite jobs ")

    def test_a_documentation_only_change_runs_the_jobs_it_reaches_and_says_why(self) -> None:
        fence = Job(MARKDOWN_SHELL_JOB, MARKDOWN_SHELL_JOB, 1, print)
        naming = Job("tests/test_names.py", "tests/test_names.py", 1, print)
        selection = mock.Mock(return_value=[fence, naming])
        every = mock.Mock()
        code, printed, _, started = self.run_main(
            [],
            changed_paths=mock.Mock(return_value=["README.md", "docs/skills.md"]),
            documentation_jobs=selection,
            all_jobs=every,
            regression_suites=mock.Mock(return_value=[]),
        )
        self.assertEqual(0, code)
        selection.assert_called_once_with(REPOSITORY_ROOT, ["README.md", "docs/skills.md"], [])
        every.assert_not_called()
        self.assertEqual([[fence, naming]], started)
        self.assertIn(
            "Documentation only: all 2 changed files are documentation since origin/main. Running the policy checks, "
            "the 1 Markdown fence checks, and the 1 suites that name or read a changed file; pass --full to run every "
            "suite.",
            printed,
        )

    def test_full_runs_every_job_without_reading_the_change(self) -> None:
        every = [Job("tests/test_a.py", "tests/test_a.py", 1, print)]
        paths, selection = mock.Mock(return_value=["README.md"]), mock.Mock()
        code, printed, _, started = self.run_main(
            ["--full"], changed_paths=paths, documentation_jobs=selection, all_jobs=mock.Mock(return_value=every)
        )
        self.assertEqual(0, code)
        paths.assert_not_called()
        selection.assert_not_called()
        self.assertEqual([every], started)
        self.assertIn("Full validation: --full was given.", printed)

    def test_changed_runs_the_jobs_the_changed_files_reach(self) -> None:
        reached = Job("tests/deployer/test_rendering_locking.py", "tests/deployer/test_rendering_locking.py", 1, print)
        paths = ["skills/a/scripts/tool.py"]
        selection = mock.Mock(return_value=[reached])
        code, printed, _, started = self.run_main(
            ["--changed"], changed_paths=mock.Mock(return_value=paths), changed_jobs=selection
        )
        self.assertEqual(0, code)
        selection.assert_called_once_with(REPOSITORY_ROOT, paths)
        self.assertEqual([[reached]], started)
        self.assertIn("Changed files: 1 files changed since origin/main.", printed)

    def test_pre_push_runs_the_changed_selection_of_a_narrow_change_on_every_worker(self) -> None:
        reached = Job("skills/a/scripts/test_tool.py", "skills/a/scripts/test_tool.py", 1, print)
        paths = ["skills/a/scripts/tool.py"]
        selection = mock.Mock(return_value=([reached], None))
        calls: list[tuple[int, list[Job]]] = []
        code, printed, _, _ = self.run_main(
            ["--pre-push"],
            changed_paths=mock.Mock(return_value=paths),
            pre_push_jobs=selection,
            worker_count=mock.Mock(return_value=16),
            run_beside=recording_pool(calls),
        )
        self.assertEqual(0, code)
        selection.assert_called_once_with(REPOSITORY_ROOT, paths)
        self.assertEqual([(16, [reached])], calls)
        self.assertIn(
            "Before a push: 1 files changed since origin/main, a narrow change. Running the policy checks and the 1 "
            "static checks and suites --changed selects.",
            printed,
        )

    def test_pre_push_runs_the_reduced_selection_of_a_wide_change_on_capped_workers_and_names_each_job(self) -> None:
        kept = [Job(name, name, 1, print) for name in ("static lint check (ruff check)", "tests/deployer/test_plan.py")]
        selection = mock.Mock(return_value=(kept, "deployer/plan.py is in deployer, which most suites reach"))
        for configured, expected in ((16, PRE_PUSH_WORKERS), (2, 2)):
            calls: list[tuple[int, list[Job]]] = []
            with self.subTest(configured=configured):
                code, printed, _, _ = self.run_main(
                    ["--pre-push"],
                    changed_paths=mock.Mock(return_value=["deployer/plan.py"]),
                    pre_push_jobs=selection,
                    worker_count=mock.Mock(return_value=configured),
                    run_beside=recording_pool(calls),
                )
                self.assertEqual(0, code)
                # The recorded seconds set the order; which jobs run, and on how many workers, is what this holds.
                started = [(count, sorted(jobs, key=lambda job: job.label)) for count, jobs in calls]
                self.assertEqual([(expected, kept)], started)
                self.assertIn(
                    "Before a push: 1 files changed since origin/main, a wide change: deployer/plan.py is in deployer, "
                    "which most suites reach. Running the policy checks and the 2 static checks and suites that read "
                    f"or run a changed file, on at most {PRE_PUSH_WORKERS} workers; continuous integration runs the "
                    "rest.\n"
                    "  static lint check (ruff check)\n  tests/deployer/test_plan.py\n",
                    printed,
                )

    def test_pre_push_refuses_a_change_it_cannot_determine_rather_than_run_every_job(self) -> None:
        # Every job is a full run, which no session runs before a push; the base to fetch is named instead.
        every, selection = mock.Mock(), mock.Mock()
        with git_not_on_path():
            code, _, error, started = self.run_main(["--pre-push"], pre_push_jobs=selection, all_jobs=every)
        self.assertEqual(2, code)
        selection.assert_not_called()
        every.assert_not_called()
        self.assertEqual([], started)
        self.assertEqual(
            "run_validation.py: error: --pre-push cannot tell the files changed since origin/main "
            f"({MISSING_GIT}); fetch origin/main and run it again\n",
            error,
        )

    def test_changed_runs_everything_when_the_changed_files_cannot_be_determined(self) -> None:
        # The real git, missing from PATH and the link folders, cannot tell; the run says why and runs every job.
        every = [Job("tests/test_a.py", "tests/test_a.py", 1, print)]
        for argv, line in (
            (["--changed"], "the files changed since origin/main could not be determined"),
            ([], "the changed files could not be determined"),
        ):
            selection = mock.Mock()
            with self.subTest(argv=argv), git_not_on_path():
                code, printed, _, started = self.run_main(
                    argv, changed_jobs=selection, documentation_jobs=selection, all_jobs=mock.Mock(return_value=every)
                )
            self.assertEqual(0, code)
            selection.assert_not_called()
            self.assertEqual([every], started)
            self.assertIn(f"Full validation: {line} ({MISSING_GIT}).", printed)

    def test_changed_with_a_pattern_or_full_is_a_usage_error(self) -> None:
        for argv, message in (
            (["--changed", "-k", "deployer"], "argument --changed: not allowed with argument -k"),
            (["--changed", "--full"], "argument --full: not allowed with argument --changed"),
            (["--full", "-k", "deployer"], "argument --full: not allowed with argument -k"),
            (["--pre-push", "-k", "deployer"], "argument --pre-push: not allowed with argument -k"),
            (["--pre-push", "--changed"], "argument --changed: not allowed with argument --pre-push"),
        ):
            with self.subTest(argv=argv):
                error = io.StringIO()
                with self.assertRaises(SystemExit) as raised:
                    parse_arguments(argv, error)
                self.assertEqual(2, raised.exception.code)
                self.assertIn(message, error.getvalue())


class PullRequestOnlySelection(unittest.TestCase):
    """--pr-title or --pr-body alone runs the checks that judge the pull request and no suite, as the title-and-body
    workflow's job does; with an option that selects jobs or a leg, as pull_request_only reads them, the run selects as
    it would without them, and --no-pr-checks, which CI's legs pass on a pull request, leaves those checks out of any
    selection. Read from the command lines the workflows run, every such check runs in that job, given the body and the
    title, and none in a leg, so a check added later or a changed command line cannot leave one out of both, or run it
    in a leg without the body, where it would read the branch's commits in its place."""

    PULL_REQUEST_CHECKS = frozenset(
        {
            "KnownFailurePullRequestPolicies",
            "PullRequestBodyPolicies",
            "PullRequestTitlePolicies",
            "SilentRevertPolicies",
            "UpgradeNotesPolicies",
        }
    )
    LIMITED = (
        "Pull request checks only: KnownFailurePullRequestPolicies, PullRequestBodyPolicies, PullRequestTitlePolicies, "
        "SilentRevertPolicies, UpgradeNotesPolicies, since"
    )
    EVERY = (Job("tests/test_a.py", "tests/test_a.py", 1, print),)

    def run_main(self, argv: list[str], **patches: Any) -> tuple[set[str], list[list[Job]], str]:
        """The policy check classes main loaded, the jobs it gave the pool, and its output, with the tools held still,
        every job one suite, and the named functions of this module replaced."""
        checks, started, printed = self.run_main_checks(argv, **patches)
        return {type(check).__name__ for check in checks}, started, printed

    def run_main_checks(self, argv: list[str], **patches: Any) -> tuple[list[unittest.TestCase], list[list[Job]], str]:
        """As run_main, with each policy check main loaded rather than its class's name."""
        loaded: list[unittest.TestSuite] = []
        started: list[list[Job]] = []

        def pool_runs(run: Any, jobs: list[Job], *_: object) -> tuple[unittest.TestResult, PoolResult]:
            started.append(jobs)
            return run(), PoolResult([], [])

        def policies_run(policies: unittest.TestSuite, *_: object) -> unittest.TestResult:
            loaded.append(policies)
            return unittest.TestResult()

        printed = io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(run_validation, "tool_versions", return_value={}))
            stack.enter_context(mock.patch.object(run_validation, "report_prerequisite_problems", return_value=False))
            stack.enter_context(mock.patch.object(run_validation, "all_jobs", return_value=list(self.EVERY)))
            stack.enter_context(mock.patch.object(run_validation, "run_policies", side_effect=policies_run))
            stack.enter_context(mock.patch.object(run_validation, "run_beside", side_effect=pool_runs))
            for name, replacement in patches.items():
                stack.enter_context(mock.patch.object(run_validation, name, replacement))
            code = main(argv, out=printed, errors=io.StringIO(), environment={})
        self.assertEqual(0, code)
        return list(flatten(loaded[0])), started, printed.getvalue()

    def pull_request_files(self) -> list[list[str]]:
        body, title = REPOSITORY_ROOT / "tests" / "run_validation.py", REPOSITORY_ROOT / "conftest.py"
        return [
            ["--pr-title", str(title)],
            ["--pr-body", str(body)],
            ["--pr-title", str(title), "--pr-body", str(body)],
        ]

    def test_a_title_or_a_body_alone_runs_only_the_pull_request_checks_and_says_so(self) -> None:
        for files in self.pull_request_files():
            with self.subTest(files=files[::2]):
                checks, started, printed = self.run_main(files)
                self.assertEqual(self.PULL_REQUEST_CHECKS, checks)
                self.assertEqual([[]], started)
                self.assertIn(self.LIMITED, printed)

    def test_no_pr_checks_leaves_the_pull_request_checks_out_of_any_other_selection(self) -> None:
        # CI's legs on a pull request pass it, since the title-and-body workflow judges the pull request on each edit;
        # without a body the checks would read the branch's commits in its place and fail a body-only upgrade note.
        checks, started, _ = self.run_main(["-k", "*", "--no-pr-checks"])
        self.assertTrue(checks)
        self.assertEqual(set(), checks & self.PULL_REQUEST_CHECKS)
        self.assertEqual(1, len(started[0]))
        checks, _, _ = self.run_main(["-k", "*"])
        self.assertLess(self.PULL_REQUEST_CHECKS, checks)

    def test_no_pr_checks_with_a_title_or_a_body_is_a_usage_error(self) -> None:
        for files in self.pull_request_files():
            with self.subTest(files=files[::2]):
                error = io.StringIO()
                with self.assertRaises(SystemExit) as raised:
                    parse_arguments(["--no-pr-checks", *files], error)
                self.assertEqual(2, raised.exception.code)
                self.assertIn(f"argument --no-pr-checks: not allowed with argument {files[0]}", error.getvalue())

    def test_a_pattern_keeps_its_own_selection(self) -> None:
        for files in self.pull_request_files():
            with self.subTest(files=files[::2]):
                checks, started, printed = self.run_main(["-k", "*", *files])
                self.assertLess(self.PULL_REQUEST_CHECKS, checks)
                self.assertEqual(1, len(started[0]))
                self.assertNotIn("Pull request checks only", printed)

    @staticmethod
    def policy_classes() -> set[type[unittest.TestCase]]:
        """Every test case class the policy modules hold that has a check to run, found without the runner's list."""
        loader = unittest.TestLoader()
        return {
            found
            for module in run_validation.POLICY_MODULES
            for found in vars(module).values()
            if isinstance(found, type) and issubclass(found, unittest.TestCase) and loader.getTestCaseNames(found)
        }

    @staticmethod
    def job_lines(workflow: str, job: str, step: str | None = None) -> list[str]:
        """The script lines of a job's step, by its name, or of its one step with a script."""
        tree = workflows.read_workflow(
            (REPOSITORY_ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8")
        )
        steps = workflows._steps(workflows._mapping(tree, "jobs", job))
        scripted = [found for found in steps if "run" in found and (step is None or found.get("name") == step)]
        assert len(scripted) == 1, (workflow, job, step)
        return workflows._script_lines(scripted[0])

    def test_the_pull_request_checks_are_every_policy_class_that_judges_the_pull_request(self) -> None:
        judging = {found.__name__ for found in self.policy_classes() if issubclass(found, PullRequestChecks)}
        self.assertEqual(self.PULL_REQUEST_CHECKS, judging)
        self.assertEqual(judging, {check.__name__ for check in run_validation.PULL_REQUEST_POLICIES})

    def test_the_title_and_body_job_runs_every_pull_request_check_given_the_body_and_the_title(self) -> None:
        (command,) = [
            line
            for line in self.job_lines("pull-request-text.yml", "title-and-body", "Check the title and the body")
            if "run_validation" in line
        ]
        program, *argv = shlex.split(command)
        self.assertEqual(["python", "-B", "tests/run_validation.py"], [program, *argv[:2]])
        with tempfile.TemporaryDirectory() as folder:
            argv = [argument.replace("$RUNNER_TEMP", folder) for argument in argv[2:]]
            title, body = Path(folder) / "pull-request-title.txt", Path(folder) / "pull-request-body.md"
            title.write_text("ci: a title", encoding="utf-8")
            body.write_text("a body", encoding="utf-8")
            checks, started, _ = self.run_main_checks(argv)
        self.assertEqual([[]], started)
        loader = unittest.TestLoader()
        expected = {
            (found.__name__, name)
            for found in self.policy_classes()
            if issubclass(found, PullRequestChecks)
            for name in loader.getTestCaseNames(found)
        }
        self.assertEqual(expected, {(type(check).__name__, check._testMethodName) for check in checks})
        for check in checks:
            with self.subTest(check=check.id()):
                self.assertIsInstance(check, PullRequestChecks)
                assert isinstance(check, PullRequestChecks)
                self.assertEqual(PullRequest(body, title), check.pull_request)

    def test_no_validation_leg_runs_a_pull_request_check_on_a_pull_request_and_each_runs_every_other(self) -> None:
        every_other = {found.__name__ for found in self.policy_classes() if not issubclass(found, PullRequestChecks)}
        for job in workflows.LEG_JOBS:
            with self.subTest(job=job):
                lines = self.job_lines("validate.yml", job, workflows.VALIDATION_STEP)
                start = next(line for line in lines if line.startswith("$arguments = @("))
                branch = lines.index(next(line for line in lines if "-ne 'pull_request'" in line))
                self.assertTrue(lines[branch + 1].startswith("else {"), lines[branch + 1])
                program, script, *argv = re.findall(r"'([^']*)'", start)
                self.assertEqual(["-B", "tests/run_validation.py"], [program, script])
                self.assertIn("$env:SHARD", start)
                argv = [*argv, "1/1", *re.findall(r"'([^']*)'", lines[branch + 1])]
                checks, _, _ = self.run_main(argv, deal_to_leg=lambda policies, jobs, _: (policies, jobs, "Shard 1/1."))
                self.assertEqual(every_other, checks)

    def test_only_a_check_that_judges_the_pull_request_reads_it(self) -> None:
        for found in self.policy_classes():
            if issubclass(found, PullRequestChecks):
                continue
            node = ast.parse(inspect.getsource(found)).body[0]
            with self.subTest(policy=found.__name__):
                self.assertEqual([], pull_request_reads(node))

    def test_a_read_of_the_pull_request_is_found(self) -> None:
        reading = ast.parse("class C:\n    def test_a(self):\n        return self.pull_request.body\n").body[0]
        building = ast.parse("class C:\n    def test_a(self):\n        return PullRequest()\n").body[0]
        neither = ast.parse("class C:\n    def test_a(self):\n        return self.other\n").body[0]
        self.assertEqual(["self.pull_request at line 3"], pull_request_reads(reading))
        self.assertEqual(["PullRequest at line 3"], pull_request_reads(building))
        self.assertEqual([], pull_request_reads(neither))

    def test_changed_pre_push_full_and_a_shard_keep_their_own_selection(self) -> None:
        reached = [Job("tests/test_b.py", "tests/test_b.py", 1, print)]
        for option, patches, jobs in (
            (["--changed"], {"changed_jobs": mock.Mock(return_value=reached)}, reached),
            (["--pre-push"], {"pre_push_jobs": mock.Mock(return_value=(reached, None))}, reached),
            (["--full"], {}, self.EVERY),
            (["--shard", "1/1"], {"deal_to_leg": lambda policies, jobs, _: (policies, jobs, "Shard 1/1.")}, self.EVERY),
        ):
            for files in self.pull_request_files():
                with self.subTest(option=option, files=files[::2]):
                    checks, started, printed = self.run_main(
                        [*option, *files], changed_paths=mock.Mock(return_value=["deployer/tools.py"]), **patches
                    )
                    self.assertLess(self.PULL_REQUEST_CHECKS, checks)
                    self.assertEqual(list(jobs), started[0])
                    self.assertNotIn("Pull request checks only", printed)


def pull_request_reads(node: ast.AST) -> list[str]:
    """Each read of the pull request a class makes: its own `self.pull_request`, or a PullRequest it builds."""
    found = []
    for child in ast.walk(node):
        if isinstance(child, ast.Attribute) and child.attr == "pull_request":
            if isinstance(child.value, ast.Name) and child.value.id == "self":
                found.append(f"self.pull_request at line {child.lineno}")
        elif isinstance(child, ast.Name) and child.id == "PullRequest":
            found.append(f"PullRequest at line {child.lineno}")
    return found


def check_fixture() -> unittest.TestSuite:
    """A policy check of each outcome a check that runs to a verdict has, nested as the runner loads them. A skip and an
    expected failure, which no policy check may hold, are driven on the result directly instead."""

    def fails(_: unittest.TestCase) -> None:
        raise AssertionError("a problem")

    def raises(_: unittest.TestCase) -> None:
        raise OSError("a crash")

    def subtest_fails(case: unittest.TestCase) -> None:
        for value in (1, 2):
            with case.subTest(value=value):
                case.assertEqual(1, value)

    def passes(_: unittest.TestCase) -> None:
        pass

    checks = {"test_fails": fails, "test_raises": raises, "test_subtest_fails": subtest_fails, "test_passes": passes}
    case = type("Checks", (unittest.TestCase,), checks)
    return unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromTestCase(case)])


def status_lines(printed: str) -> dict[str, str]:
    """Each status line's word by the method name of the check it names, from a run's output; the seconds are the
    clock's, so only their shape is read."""
    found = (re.fullmatch(r"(ok|FAIL) +[0-9]+\.[0-9]s (\S+)", line) for line in printed.splitlines())
    return {match.group(2).rsplit(".", 1)[-1]: match.group(1) for match in found if match}


class PolicySeconds(unittest.TestCase):
    """A verbose run prints each policy check's seconds in the line the pool prints for a job, which
    tools/record_job_seconds.py reads into tests/validation/job_seconds.json, so the legs are dealt by them."""

    def test_a_verbose_run_opens_its_report_with_each_timed_check_s_status_by_its_id(self) -> None:
        printed = io.StringIO()
        result = run_validation.run_policies(check_fixture(), True, printed)
        self.assertEqual(4, result.testsRun)
        self.assertEqual(
            {"test_fails": "FAIL", "test_raises": "FAIL", "test_subtest_fails": "FAIL", "test_passes": "ok"},
            status_lines(printed.getvalue()),
        )
        lines = printed.getvalue().splitlines()
        # The status lines open the block, each naming its check by ID, and unittest's own report follows unchanged.
        self.assertEqual("Policy checks:", lines[0])
        self.assertTrue(all(re.match(r"(ok|FAIL) ", line) for line in lines[1:5]), lines)
        self.assertTrue(any(line.endswith(f" {__name__}.Checks.test_passes") for line in lines[1:5]), lines)
        self.assertIn(f"test_passes ({__name__}.Checks.test_passes) ... ok", lines)

    def test_a_skip_or_an_expected_failure_gets_no_status_line_and_an_unexpected_pass_fails(self) -> None:
        # Driven as unittest drives a result: a check skipped by a decorator is never timed, one that skips itself or
        # fails as expected is timed but reaches no verdict, and one that passes when expected to fail is a failure.
        checks = {test.id().rsplit(".", 1)[-1]: test for test in flatten(check_fixture())}
        decorated, skipped, expected, unexpected = (
            checks[name] for name in ("test_passes", "test_fails", "test_raises", "test_subtest_fails")
        )
        # At verbosity 0 the result writes nothing to its stream as it records.
        result = run_validation.TimedPolicyResult(io.StringIO(), False, 0)
        result.addSkip(decorated, "skipped by a decorator")
        result.addDuration(skipped, 1.0)
        result.addSkip(skipped, "skipped itself")
        try:
            raise AssertionError("a known problem")
        except AssertionError:
            result.addDuration(expected, 2.0)
            result.addExpectedFailure(expected, sys.exc_info())
        result.addDuration(unexpected, 3.0)
        result.addUnexpectedSuccess(unexpected)
        self.assertEqual([f"FAIL    3.0s {unexpected.id()}"], run_validation.policy_seconds_lines(result))

    def test_a_check_whose_class_could_not_be_set_up_gets_no_status_line(self) -> None:
        def set_up_class(_: type) -> None:
            raise OSError("no fixture")

        def never_runs(_: unittest.TestCase) -> None:
            pass

        broken = type(
            "Broken", (unittest.TestCase,), {"setUpClass": classmethod(set_up_class), "test_never_runs": never_runs}
        )
        printed = io.StringIO()
        result = run_validation.run_policies(unittest.defaultTestLoader.loadTestsFromTestCase(broken), True, printed)
        self.assertEqual(1, len(result.errors))
        self.assertEqual({}, status_lines(printed.getvalue()))
        self.assertIn("ERROR: setUpClass", printed.getvalue())

    def test_every_policy_check_the_runner_loads_is_under_a_policy_module_and_named_once(self) -> None:
        # job_selection holds a table entry to its policy module by the runner's list read as syntax; this holds that
        # reading to the checks the runner loads, so the two never drift apart, and each check's ID names it alone.
        loader = run_validation.PolicyLoader(PullRequest())
        policies = unittest.TestSuite(loader.loadTestsFromModule(module) for module in run_validation.POLICY_MODULES)
        names = [test.id() for test in flatten(policies)]
        self.assertTrue(names)
        self.assertEqual(len(names), len(set(names)))
        modules = job_selection.policy_modules()
        self.assertEqual(sorted(modules), sorted(module.__name__ for module in run_validation.POLICY_MODULES))
        self.assertEqual([], [name for name in names if name.split(".", 1)[0] not in modules])

    def test_a_policy_check_s_line_carries_the_seconds_unittest_measured(self) -> None:
        checks = {test.id().rsplit(".", 1)[-1]: test for test in flatten(check_fixture())}
        passes, fails = checks["test_passes"], checks["test_fails"]
        # At verbosity 0 the result writes nothing to its stream as it records.
        result = run_validation.TimedPolicyResult(io.StringIO(), False, 0)
        result.addDuration(passes, 12.34)
        result.addSuccess(passes)
        result.addDuration(fails, 0.4)
        try:
            raise AssertionError("a problem")
        except AssertionError:
            result.addFailure(fails, sys.exc_info())
        lines = run_validation.policy_seconds_lines(result)
        self.assertEqual([f"ok   12.3s {passes.id()}", f"FAIL    0.4s {fails.id()}"], lines)
        # The recorder reads the passing check's line under its ID, and the failed one's not at all.
        leg = "Windows shard 2/6, Python 3.14\tRun repository validation\t2026-12-10T06:17:04.4226827Z "
        log = "".join(f"{leg}{line}\n" for line in lines)
        self.assertEqual({"Windows": {passes.id(): 12.3}}, record_job_seconds.job_seconds_from_log(log))

    def test_a_quiet_run_prints_no_status_line(self) -> None:
        printed = io.StringIO()
        run_validation.run_policies(check_fixture(), False, printed)
        self.assertEqual({}, status_lines(printed.getvalue()))
        # Its block is unittest's quiet report alone, a mark for each check, ending with the report's own line end.
        self.assertRegex(printed.getvalue(), r"\APolicy checks:\n[.FE]{4}\n")
        self.assertTrue(printed.getvalue().endswith(")\n") and not printed.getvalue().endswith("\n\n"))

    def test_a_verbose_run_s_block_ends_with_unittest_s_report(self) -> None:
        printed = io.StringIO()
        run_validation.run_policies(check_fixture(), True, printed)
        self.assertTrue(printed.getvalue().endswith(")\n") and not printed.getvalue().endswith("\n\n"))

    def test_dash_v_and_verbose_ask_for_the_status_lines(self) -> None:
        self.assertEqual(
            [True, True, False],
            [parse_arguments(argv).verbose for argv in (["-v"], ["--verbose"], [])],
        )


class TerminationReport(unittest.TestCase):
    """main's report of a retried job and a terminated one, read through the stream and the environment main is
    given. This check runs beside the pool, which starts each job from os.environ and prints to sys.stdout, so it
    changes neither."""

    def test_a_retry_and_a_termination_reach_the_output_and_the_step_summary(self) -> None:
        ended = "bash.exe was ended with status 0x80000004 before its first line of output: bash.exe -c 'x'"
        retried, terminated = (Job(label, label, 1, lambda: None) for label in ("suite b.sh", "suite a.sh"))
        pool = PoolResult(
            [
                Failure(
                    terminated, f"Ended before its first line of output on each of 2 attempts:\n  {ended}", False, True
                )
            ],
            [Retry(retried, ended, "passed")],
        )
        stdout, environment = sys.stdout, dict(os.environ)
        seen: list[tuple[bool, bool]] = []

        def pool_runs(*_: object) -> tuple[unittest.TestResult, PoolResult]:
            # What a pool job would start from and print to, at the moment the pool runs.
            seen.append((sys.stdout is stdout, dict(os.environ) == environment))
            return unittest.TestResult(), pool

        printed = io.StringIO()
        with tempfile.TemporaryDirectory() as temporary:
            summary = Path(temporary) / "step summary.md"
            with (
                mock.patch.object(run_validation, "tool_versions", return_value={}),
                mock.patch.object(run_validation, "report_prerequisite_problems", return_value=False),
                mock.patch.object(run_validation, "all_jobs", return_value=[retried, terminated]),
                mock.patch.object(run_validation, "run_beside", side_effect=pool_runs),
            ):
                code = main(
                    ["-k", "suite ?.sh"], out=printed, environment={**environment, "GITHUB_STEP_SUMMARY": str(summary)}
                )
            text = summary.read_text(encoding="utf-8")
        self.assertEqual(1, code)
        self.assertEqual([(True, True)], seen)
        self.assertIs(stdout, sys.stdout)
        self.assertEqual(environment, dict(os.environ))
        self.assertIn(f"\nRETRIED suite b.sh\n{'-' * 70}\n{ended}\nStarted once more, it passed.\n", printed.getvalue())
        self.assertIn(
            f"\nFAILED suite a.sh\n{'-' * 70}\n"
            f"Ended before its first line of output on each of 2 attempts:\n  {ended}\n",
            printed.getvalue(),
        )
        self.assertTrue(
            text.endswith(
                "**validation FAILED**\n- Failed: `suite a.sh`\n\n  ```text\n"
                f"  Ended before its first line of output on each of 2 attempts:\n    {ended}\n  ```\n\n"
                f"- Retried once: `suite b.sh`\n\n  ```text\n  {ended}\n  Started once more, it passed.\n  ```\n\n"
            ),
            text,
        )


class PolicyModules(unittest.TestCase):
    def test_the_policy_modules_are_every_module_beside_the_policies_that_defines_a_check(self) -> None:
        # Each module in tests/validation/ that is not a suite and defines a test case with a check of its own runs in
        # this process; a policy module missing from the list would never run, and a list entry with no check is dead.
        loader = unittest.TestLoader()
        defining = set()
        for path in file_presence.matching(REPOSITORY_ROOT / "tests" / "validation", "*.py"):
            if is_suite_name(path.name):
                continue
            module = importlib.import_module(path.stem)
            checks = [
                value
                for value in vars(module).values()
                if isinstance(value, type)
                and issubclass(value, unittest.TestCase)
                and value.__module__ == module.__name__
                and loader.getTestCaseNames(value)
            ]
            if checks:
                defining.add(module.__name__)
        self.assertEqual(sorted(defining), sorted(module.__name__ for module in run_validation.POLICY_MODULES))


class RunnerFailures(unittest.TestCase):
    """What ends a run other than its checks: a report a console cannot encode, and a setting the runner cannot use.
    Each reads through the stream and the environment main is given, so neither changes what the pool reads."""

    def test_a_report_the_console_cannot_encode_still_ends_with_its_closing_line_and_step_summary(self) -> None:
        job = Job("suite x.py", "suite x.py", 1, lambda: None)
        report = "Command failed with exit code 1: python x.py\nAssertionError: '\ufffd' != 'e'\n"
        pool = PoolResult([Failure(job, report)], [])
        written = io.BytesIO()
        console = io.TextIOWrapper(written, encoding="cp1252", errors="strict", newline="\n")
        with tempfile.TemporaryDirectory() as temporary:
            summary = Path(temporary) / "step summary.md"
            with (
                mock.patch.object(run_validation, "tool_versions", return_value={}),
                mock.patch.object(run_validation, "report_prerequisite_problems", return_value=False),
                mock.patch.object(run_validation, "all_jobs", return_value=[job]),
                mock.patch.object(run_validation, "run_beside", return_value=(unittest.TestResult(), pool)),
            ):
                code = main(["-k", "suite x.py"], out=console, environment={"GITHUB_STEP_SUMMARY": str(summary)})
            console.flush()
            self.assertEqual(1, code)
            self.assertIn("- Failed: `suite x.py`", summary.read_text(encoding="utf-8"))
        printed = written.getvalue().decode("cp1252")
        self.assertIn("AssertionError: '\\ufffd' != 'e'", printed)
        self.assertIn("validation FAILED (0 policy checks and 1 suite jobs failed).", printed)

    def test_the_closing_line_counts_the_failed_policy_checks_beside_the_failed_suite_jobs(self) -> None:
        class Failing(unittest.TestCase):
            def test_fails(self) -> None:
                self.fail("boom")

            def test_raises(self) -> None:
                raise OSError("denied")

        policies = unittest.TestResult()
        unittest.TestSuite([Failing("test_fails"), Failing("test_raises")]).run(policies)
        job = Job("suite x.py", "suite x.py", 1, lambda: None)
        printed = io.StringIO()
        with (
            mock.patch.object(run_validation, "tool_versions", return_value={}),
            mock.patch.object(run_validation, "report_prerequisite_problems", return_value=False),
            mock.patch.object(run_validation, "all_jobs", return_value=[job]),
            mock.patch.object(run_validation, "run_beside", return_value=(policies, PoolResult([], []))),
        ):
            code = main(["-k", "suite x.py"], out=printed, environment={})
        self.assertEqual(1, code)
        self.assertIn("validation FAILED (2 policy checks and 0 suite jobs failed).", printed.getvalue())

    def test_a_run_of_only_the_pull_request_checks_needs_no_validation_tool_and_any_other_run_does(self) -> None:
        # The pull request checks read text and git alone, so the job that runs them installs no ShellCheck, PowerShell,
        # or PSScriptAnalyzer; a run that selects suites still stops while one is missing.
        passing = (unittest.TestResult(), PoolResult([], []))
        with tempfile.TemporaryDirectory() as temporary:
            title = Path(temporary) / "title.txt"
            title.write_text("ci: a title\n", encoding="utf-8")
            for arguments, expected in (
                (["--pr-title", str(title)], 0),
                (["--pr-title", str(title), "-k", "suite x.py"], 2),
                (["-k", "suite x.py"], 2),
            ):
                job = Job("suite x.py", "suite x.py", 1, print)
                with (
                    self.subTest(arguments=arguments),
                    mock.patch.object(run_validation, "tool_versions", return_value={}) as versions,
                    mock.patch.object(run_validation, "report_prerequisite_problems", return_value=True) as problems,
                    mock.patch.object(run_validation, "all_jobs", return_value=[job]),
                    mock.patch.object(run_validation, "run_beside", return_value=passing),
                ):
                    code = main(arguments, out=io.StringIO(), errors=io.StringIO(), environment={})
                    self.assertEqual(expected, code)
                    self.assertEqual(expected == 2, problems.called)
                    self.assertEqual(expected == 2, versions.called)

    def test_a_worker_count_that_is_not_a_whole_number_is_a_usage_error_before_any_check_runs(self) -> None:
        error = io.StringIO()
        with mock.patch.object(run_validation, "tool_versions") as versions:
            self.assertEqual(2, main([], errors=error, environment={"VALIDATION_JOBS": "four"}))
        self.assertIn("VALIDATION_JOBS must be a whole number of workers, not 'four'", error.getvalue())
        versions.assert_not_called()

    def test_a_table_the_legs_cannot_be_dealt_from_is_a_usage_error(self) -> None:
        error = io.StringIO()
        with (
            mock.patch.object(run_validation, "tool_versions", return_value={}),
            mock.patch.object(run_validation, "report_prerequisite_problems", return_value=False),
            mock.patch.object(run_validation, "all_jobs", return_value=[Job("suite x.py", "suite x.py", 1, print)]),
            mock.patch.object(
                run_validation, "deal_to_leg", side_effect=ValueError("job_seconds.json cannot be read as JSON")
            ),
        ):
            code = main(["-k", "suite x.py", "--shard", "1/2"], out=io.StringIO(), errors=error)
        self.assertEqual(2, code)
        self.assertIn("the legs cannot be dealt: job_seconds.json cannot be read as JSON", error.getvalue())
