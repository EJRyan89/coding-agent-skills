"""Fixture tests for tests/validation/job_selection.py.

Each policy fails on a violating input and passes on a conforming one.
"""

from __future__ import annotations

import ast
import contextlib
import fnmatch
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Iterable, Iterator
from pathlib import Path
from types import ModuleType
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "malformed_input"))

import change_scan
import executable_locator
import file_presence
import job_selection
import reader_scan
from git_client import MISSING_GIT, GitError, GitResult
from job_pool import UNSPLIT_SUITE_WEIGHT, Job
from job_selection import (
    CHANGE_SCAN_SUITE,
    CORPUS_SUITE,
    CROSS_SKILL_SUITE,
    FORMAT_JOB,
    JOB_SECONDS,
    LINT_JOB,
    MARKDOWN_SHELL_JOB,
    POWERSHELL_JOB,
    READER_SCAN_SUITE,
    REFUSAL_SCAN_SUITE,
    REVIEW_PIPELINE_MODULES,
    ROUTING_SUITE,
    SHELL_JOB,
    SOURCE_TREE_AUDIT_SUITE,
    WHOLE_TREE_SUITES,
    JobTable,
    change_reach_problems,
    changed_jobs,
    changed_paths,
    changed_static_jobs,
    changed_suites,
    documentation_jobs,
    job_seconds,
    leg_jobs,
    leg_policies,
    outgrown_notes,
    pre_push_direct_suites,
    pre_push_jobs,
    pre_push_wide_reason,
    reached_suite_patterns,
    shard_time_problems,
    shared_suffixes,
    slowest_shards,
    stale_job_seconds_problems,
    suites_naming,
)
from suite_discovery import regression_suites
from suite_names import is_suite_name
from validation_support import REPOSITORY_ROOT, relative, repository_files, write_fixture_tree

from deployer import platform_support
from tests import test_known_failure_issues, test_pull_request_base
from tools import audit_areas, outside_review_runs, release_notes
from tools.release_notes import ReleaseNotesError


@contextlib.contextmanager
def git_not_on_path() -> Iterator[None]:
    """PATH names a folder that does not exist and no link folder is searched, so the real locator finds no git and
    the real client raises its own failure."""
    nowhere = str(Path(__file__).resolve().parent / "no git here")
    with mock.patch.dict(os.environ, {"PATH": nowhere}), mock.patch.object(executable_locator, "link_folders", list):
        yield


def timed_out(command: list[str], timeout: float) -> GitResult:
    """The real runner's failure when git does not finish within the client's time limit."""
    raise GitError(f"{' '.join(command)} did not finish within {timeout:g} seconds", kind="timeout")


# Prints the note on a job far over its record, from the modules under the checkout given as the first argument.
NOTE_FROM = """
import sys
from pathlib import Path
checkout = Path(sys.argv[1])
folders = (checkout, checkout / "tests" / "validation", checkout / "skills" / "ejryan89-skill-core" / "scripts")
sys.path[:0] = map(str, folders)
import job_selection
assert Path(job_selection.__file__).is_relative_to(checkout), job_selection.__file__
table = job_selection.JobTable({"Linux": {"tests/test_a.py": 1.0}}, {})
print(*job_selection.outgrown_notes({"tests/test_a.py": 90.0}, "Linux", table)["tests/test_a.py"])
"""


def fixture_job(label: str, weight: float) -> Job:
    return Job(label, label.split(" [")[0], weight, lambda: None)


def policy_fixture(names: str) -> unittest.TestSuite:
    """A policy check named test_<letter> for each letter, nested as the runner loads them: a suite per module holding
    a suite per class."""
    checks = {f"test_{name}": lambda self: None for name in names}
    return unittest.TestSuite(
        [unittest.defaultTestLoader.loadTestsFromTestCase(type("Policies", (unittest.TestCase,), checks))]
    )


def policy_names(leg: unittest.TestSuite) -> list[str]:
    """The method names of a leg's policy checks, in name order."""
    return sorted(test.id().rsplit(".", 1)[-1] for test in job_selection.flatten(leg))


def policy_id(policies: unittest.TestSuite, name: str) -> str:
    """The ID the runner prints and the table records for the fixture's check of that method name."""
    (found,) = [test.id() for test in job_selection.flatten(policies) if test.id().endswith(f".{name}")]
    return found


# job_selection.python_imports as the module defines it, which checkout_imports calls for every read it makes.
READ_PYTHON_IMPORTS = job_selection.python_imports
# What READ_PYTHON_IMPORTS returned for this checkout, by the names it was asked for, in this process.
CHECKOUT_IMPORTS: dict[tuple[str, ...], dict[str, set[str]]] = {}


def checkout_imports(root: Path, names: Iterable[str]) -> dict[str, set[str]]:
    """job_selection.python_imports, read once a process for this checkout: the tests that select in this repository
    each parse every Python file it holds, which took most of the suite's time, and its files do not change while the
    suite runs. Any other root, a fixture tree's among them, is read on every call, and each answer is a copy, so no
    test sees what another changed."""
    listed = list(names)
    if root != REPOSITORY_ROOT:
        return READ_PYTHON_IMPORTS(root, listed)
    key = tuple(listed)
    if key not in CHECKOUT_IMPORTS:
        CHECKOUT_IMPORTS[key] = READ_PYTHON_IMPORTS(root, listed)
    return {name: set(imported) for name, imported in CHECKOUT_IMPORTS[key].items()}


@pytest.fixture(autouse=True, scope="module")
def imports_read_once_for_the_checkout() -> Iterator[None]:
    with mock.patch.object(job_selection, "python_imports", checkout_imports):
        yield


def test_a_module_loaded_by_a_literal_name_is_imported_by_each_part_of_it() -> None:
    source = (
        'import importlib\nimportlib.import_module("tools.worktrees")\n__import__("deployer")\n'
        'importlib.import_module(name="tests.job_pool")\nimportlib.import_module(computed)\nopen("notes")\n'
    )
    assert job_selection.imported_names(ast.parse(source)) == {
        *("importlib", "tools", "worktrees", "deployer", "tests", "job_pool")
    }


def test_a_fixture_tree_s_imports_are_read_on_every_call_and_the_checkout_s_once(tmp_path: Path) -> None:
    assert job_selection.python_imports is checkout_imports
    module = tmp_path / "a.py"
    module.write_text("import os\n", encoding="utf-8")
    assert job_selection.python_imports(tmp_path, ["a.py"]) == {"a.py": {"os"}}
    module.write_text("import sys\n", encoding="utf-8")
    assert job_selection.python_imports(tmp_path, ["a.py"]) == {"a.py": {"sys"}}
    assert ("a.py",) not in CHECKOUT_IMPORTS
    names = ["tests/validation/job_selection.py"]
    with mock.patch(f"{__name__}.READ_PYTHON_IMPORTS", wraps=READ_PYTHON_IMPORTS) as read:
        CHECKOUT_IMPORTS.pop(tuple(names), None)
        first = job_selection.python_imports(REPOSITORY_ROOT, names)
        first[names[0]].clear()
        second = job_selection.python_imports(REPOSITORY_ROOT, names)
    assert read.call_count == 1
    assert "validation_support" in second[names[0]]
    assert second == READ_PYTHON_IMPORTS(REPOSITORY_ROOT, names)


# Measured seconds for some of LegFixtures.JOBS, by name: a sharded suite's are the sum over its shards.
MEASURED = {"skills/a/scripts/test_a.sh": 40.0, "tests/test_big.py": 6.0, "tests/test_one.py": 3.5}


# A path under each fixture folder a suite lists by a glob, with that suite, named here apart from the rows that add it.
FIXTURE_SAMPLES = (
    ("tests/fixtures/captured-output/codex/new-sample.json", "tests/tools/test_captured_samples.py"),
    (
        "tests/fixtures/audit-skill/deterministic-prose/new-skill/after.md",
        "tests/audit-skill/test_audit_skill_corpus.py",
    ),
    ("tests/fixtures/runtime-canary/deploy-meta/new-skill.json", "tests/tools/test_runtime_canary.py"),
    ("tests/fixtures/skill-evals/review-repository/new-case/scenario.json", "tests/tools/test_skill_evals.py"),
    ("tests/fixtures/skill-evals/review-repository/new-case/base/tools/new_tool.py", "tests/tools/test_skill_evals.py"),
)


class LegFixtures(unittest.TestCase):
    JOBS = (
        fixture_job("static shell checks", UNSPLIT_SUITE_WEIGHT),
        fixture_job("skills/a/scripts/test_a.sh", UNSPLIT_SUITE_WEIGHT),
        fixture_job("tests/test_big.py [shard 1/3]", 9),
        fixture_job("tests/test_big.py [shard 2/3]", 9),
        fixture_job("tests/test_big.py [shard 3/3]", 9),
        fixture_job("tests/test_small.py", 4),
        fixture_job("tests/test_one.py", 1),
        fixture_job("tests/test_two.py", 2),
    )

    def test_the_legs_together_run_every_job_once_whatever_the_order_given(self) -> None:
        labels = sorted(job.label for job in self.JOBS)
        for count in range(1, len(self.JOBS) + 2):
            with self.subTest(count=count):
                for seconds in ({}, MEASURED):
                    legs = [
                        sorted(job.label for job in leg_jobs(list(self.JOBS), index, count, seconds))
                        for index in range(count)
                    ]
                    self.assertEqual(labels, sorted(label for leg in legs for label in leg))
                    # The same leg gets the same jobs from any order, so every leg of a run agrees on the dealing.
                    shuffled = [*self.JOBS[3:], *reversed(self.JOBS[:3])]
                    self.assertEqual(
                        legs,
                        [
                            sorted(job.label for job in leg_jobs(shuffled, index, count, seconds))
                            for index in range(count)
                        ],
                    )

    def test_the_heaviest_job_goes_onto_the_lightest_leg_and_an_unsplit_job_counts_as_a_few_tests(self) -> None:
        # An unsplit job's weight of 1,000 only marks it as unsplit; dealt at that weight it would fill a leg alone. At
        # its leg cost the 12-test job goes first, the unsplit job onto the other leg, then the 6-test jobs each onto
        # the lighter leg, the lower index on a tie.
        jobs = [
            fixture_job("static lint check", UNSPLIT_SUITE_WEIGHT),
            fixture_job("tests/test_twelve.py", 12),
            fixture_job("tests/test_six.py [shard 1/2]", 6),
            fixture_job("tests/test_six.py [shard 2/2]", 6),
        ]
        self.assertEqual(
            [
                ["tests/test_twelve.py", "tests/test_six.py [shard 2/2]"],
                ["static lint check", "tests/test_six.py [shard 1/2]"],
            ],
            [[job.label for job in leg_jobs(jobs, index, 2, {})] for index in range(2)],
        )

    def test_a_leg_left_to_the_table_deals_by_its_own_platform_s_seconds(self) -> None:
        # The same three jobs, ranked one way on Windows and the other on Linux: each platform's heaviest goes first
        # onto a leg of its own, so the leg it gets alone names the platform whose seconds dealt it.
        jobs = [fixture_job(name, 1) for name in ("tests/test_a.py", "tests/test_b.py", "tests/test_c.py")]
        table = {
            "Windows": {"tests/test_a.py": 90.0, "tests/test_b.py": 20.0, "tests/test_c.py": 30.0},
            "Linux": {"tests/test_a.py": 5.0, "tests/test_b.py": 70.0, "tests/test_c.py": 6.0},
        }
        expected = {
            "Windows": [["tests/test_a.py"], ["tests/test_b.py", "tests/test_c.py"]],
            "Linux": [["tests/test_b.py"], ["tests/test_a.py", "tests/test_c.py"]],
        }
        for platform, legs in expected.items():
            with (
                self.subTest(platform=platform),
                mock.patch.object(job_selection, "recorded_job_seconds", return_value=table),
                mock.patch.object(platform_support, "PLATFORM_NAME", platform),
            ):
                self.assertEqual(legs, [[job.label for job in leg_jobs(jobs, index, 2)] for index in range(2)])

    def test_the_recorded_table_is_the_host_platform_s_when_a_leg_is_dealt(self) -> None:
        recorded = job_selection.recorded_job_seconds()
        self.assertEqual(sorted(platform_support.SUPPORTED_PLATFORMS.values()), sorted(recorded))
        self.assertIn(platform_support.PLATFORM_NAME, recorded)
        self.assertEqual(recorded[platform_support.PLATFORM_NAME], job_selection.host_job_seconds())
        table = {"Windows": {"tests/test_a.py": 9.0}, "Linux": {"tests/test_a.py": 1.0}}
        for platform, expected in (("Windows", 9.0), ("Linux", 1.0)):
            with (
                self.subTest(platform=platform),
                mock.patch.object(job_selection, "recorded_job_seconds", return_value=table),
                mock.patch.object(platform_support, "PLATFORM_NAME", platform),
            ):
                self.assertEqual({"tests/test_a.py": expected}, job_selection.host_job_seconds())

    def test_a_measured_cost_moves_a_job_to_a_lighter_leg(self) -> None:
        jobs = [
            fixture_job("skills/a/scripts/test_a.sh", UNSPLIT_SUITE_WEIGHT),
            fixture_job("tests/test_twelve.py", 12),
            fixture_job("tests/test_six.py [shard 1/2]", 6),
            fixture_job("tests/test_six.py [shard 2/2]", 6),
        ]

        def legs(seconds: dict[str, float]) -> list[list[str]]:
            return [[job.label for job in leg_jobs(jobs, index, 2, seconds)] for index in range(2)]

        # Counted, the Bash suite is ten typical tests and shares a leg with a shard of the six-test suite.
        self.assertEqual(
            [
                ["tests/test_twelve.py", "tests/test_six.py [shard 2/2]"],
                ["skills/a/scripts/test_a.sh", "tests/test_six.py [shard 1/2]"],
            ],
            legs({}),
        )
        # Measured at 30 seconds it outweighs everything else, so it goes first onto a leg of its own; the suites with
        # no entry keep their counted cost of half a second a test. The six-test suite's measured 4 seconds are 2 a
        # shard, still lighter than the twelve-test suite's counted 6, so both shards join it on the other leg.
        self.assertEqual(
            [
                ["skills/a/scripts/test_a.sh"],
                ["tests/test_twelve.py", "tests/test_six.py [shard 1/2]", "tests/test_six.py [shard 2/2]"],
            ],
            legs({"skills/a/scripts/test_a.sh": 30.0, "tests/test_six.py": 4.0}),
        )

    def test_policy_checks_with_nothing_recorded_are_dealt_one_each_in_turn_by_id(self) -> None:
        policies = policy_fixture("edcba")
        legs = [policy_names(leg_policies(policies, index, 2, {})) for index in range(2)]
        self.assertEqual([["test_a", "test_c", "test_e"], ["test_b", "test_d"]], legs)
        self.assertEqual([3, 2], [leg_policies(policies, index, 2, {}).countTestCases() for index in range(2)])
        self.assertEqual([], list(leg_policies(policies, 5, 6, {})))

    def test_the_legs_together_run_every_policy_check_once_at_every_count(self) -> None:
        policies = policy_fixture("abcdefg")
        names = [f"test_{name}" for name in "abcdefg"]
        # Some recorded, heavy and light, and some not, so every weight the deal reads is in play.
        recorded = {policy_id(policies, "test_b"): 40.0, policy_id(policies, "test_e"): 0.1}
        for count in range(1, len(names) + 3):
            for seconds in ({}, recorded):
                with self.subTest(count=count, recorded=bool(seconds)):
                    legs = [policy_names(leg_policies(policies, index, count, seconds)) for index in range(count)]
                    self.assertEqual(names, sorted(name for leg in legs for name in leg))
                    # Every leg deals alike from the checks in any order, so the legs agree on the deal.
                    reordered = unittest.TestSuite(reversed(list(job_selection.flatten(policies))))
                    self.assertEqual(
                        legs, [policy_names(leg_policies(reordered, index, count, seconds)) for index in range(count)]
                    )

    def test_a_recorded_heavy_policy_check_moves_to_a_lighter_leg(self) -> None:
        policies = policy_fixture("abcdef")
        # Unrecorded, the two heavy checks a and c fall to the same leg by turn.
        self.assertEqual(
            [["test_a", "test_c", "test_e"], ["test_b", "test_d", "test_f"]],
            [policy_names(leg_policies(policies, index, 2, {})) for index in range(2)],
        )
        # Recorded, the heaviest goes first onto a leg of its own, the next onto the other, and each light check onto
        # the lighter leg, so c leaves a's leg.
        seconds = {policy_id(policies, "test_a"): 60.0, policy_id(policies, "test_c"): 50.0}
        self.assertEqual(
            [["test_a"], ["test_b", "test_c", "test_d", "test_e", "test_f"]],
            [policy_names(leg_policies(policies, index, 2, seconds)) for index in range(2)],
        )

    def test_an_unrecorded_policy_check_is_still_dealt_at_one_typical_test(self) -> None:
        policies = policy_fixture("abc")
        seconds = {policy_id(policies, "test_a"): 0.2, policy_id(policies, "test_b"): 0.3}
        # c, unrecorded, weighs half a second, more than either recorded check, so it goes first onto a leg alone.
        self.assertEqual(
            [["test_c"], ["test_a", "test_b"]],
            [policy_names(leg_policies(policies, index, 2, seconds)) for index in range(2)],
        )

    def test_policy_checks_left_to_the_table_deal_by_their_own_platform_s_seconds(self) -> None:
        policies = policy_fixture("abc")
        table = {
            "Windows": {policy_id(policies, "test_b"): 90.0},
            "Linux": {policy_id(policies, "test_c"): 90.0},
        }
        expected = {"Windows": [["test_b"], ["test_a", "test_c"]], "Linux": [["test_c"], ["test_a", "test_b"]]}
        for platform, legs in expected.items():
            with (
                self.subTest(platform=platform),
                mock.patch.object(job_selection, "recorded_job_seconds", return_value=table),
                mock.patch.object(platform_support, "PLATFORM_NAME", platform),
            ):
                self.assertEqual(legs, [policy_names(leg_policies(policies, index, 2)) for index in range(2)])


class JobSecondsFixtures(unittest.TestCase):
    def write_table(self, text: str) -> Path:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "job_seconds.json"
        path.write_text(text, encoding="utf-8")
        return path

    def test_the_table_reads_each_platform_s_seconds_by_job_name(self) -> None:
        path = self.write_table(
            '{"runs": [7, 9], "seconds": {"Linux": {"tests/test_a.py": 1.5}, '
            '"Windows": {"static lint check": 2.5, "tests/test_a.py": 12}, "macOS": {"tests/test_a.py": 3}}, '
            '"slowest_shards": {"Linux": {}, "Windows": {"tests/test_a.py": 7}, "macOS": {}}}\n'
        )
        self.assertEqual(
            {
                "Linux": {"tests/test_a.py": 1.5},
                "Windows": {"static lint check": 2.5, "tests/test_a.py": 12.0},
                "macOS": {"tests/test_a.py": 3.0},
            },
            job_seconds(path),
        )
        self.assertEqual({"Linux": {}, "Windows": {"tests/test_a.py": 7.0}, "macOS": {}}, slowest_shards(path))
        self.assertTrue(JOB_SECONDS.is_file())
        recorded = job_seconds(JOB_SECONDS)
        # Pinned against the literals, not the platforms the reader takes from platform_support.
        self.assertEqual(["Linux", "Windows", "macOS"], sorted(recorded))
        # macOS's legs are measured at the first refresh from push runs that hold them; until then each of its suites
        # is dealt by its test count.
        self.assertTrue(recorded["Linux"] and recorded["Windows"])

    def outgrown(self, platform: str, took: dict[str, float], recorded: float, slowest: float | None) -> list[str]:
        """The labels outgrown_notes names on `platform`, where tests/test_a.py is recorded at `recorded` seconds and,
        when given, its slowest shard at `slowest`."""
        shards = {} if slowest is None else {"tests/test_a.py": slowest}
        others: dict[str, dict[str, float]] = {name: {} for name in ("Linux", "Windows", "macOS") if name != platform}
        table = JobTable({**others, platform: {"tests/test_a.py": recorded}}, {**others, platform: shards})
        return list(outgrown_notes(took, platform, table))

    def test_a_job_far_over_its_recorded_seconds_is_named_with_both_numbers_and_what_to_run(self) -> None:
        # What merge train 39's own run took on Windows, where the suite's tests had been skipped until then.
        link = "tests/malformed_input/test_faults_link.py"
        table = JobTable({"Linux": {link: 219.6}, "Windows": {link: 3.8}, "macOS": {}}, {"Windows": {}})
        self.assertEqual(
            {
                link: [
                    "took 290 seconds on Windows, over 4 times the 3.8 tests/validation/job_seconds.json records: once "
                    "the change that slowed it is on main, run `python -B tools/record_job_seconds.py` with the IDs "
                    "of main's runs that hold it"
                ]
            },
            outgrown_notes({link: 289.7}, "Windows", table),
        )
        # The same seconds are what the suite takes on Linux, and a platform is judged by its own record alone.
        self.assertEqual({}, outgrown_notes({link: 289.7}, "Linux", table))
        self.assertEqual({}, outgrown_notes({link: 289.7}, "macOS", table))

    @staticmethod
    def link_folder(target: Path, link: Path) -> None:
        """A real link to a folder: a junction on Windows, which needs no privilege, else a symbolic link."""
        if sys.platform == "win32":
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
        else:
            link.symlink_to(target, target_is_directory=True)

    def test_the_note_names_the_table_from_a_checkout_reached_through_a_link(self) -> None:
        # A path that is not the resolved one, as Windows' short name for the temporary folder is.
        with tempfile.TemporaryDirectory() as temporary:
            link = Path(temporary).resolve() / "linked checkout"
            self.link_folder(REPOSITORY_ROOT, link)
            noted = subprocess.run(
                [sys.executable, "-B", "-c", NOTE_FROM, str(link)], capture_output=True, encoding="utf-8", check=False
            )
        self.assertEqual(0, noted.returncode, noted.stderr)
        self.assertIn("over 4 times the 1.0 tests/validation/job_seconds.json records: once", noted.stdout)

    def test_a_slow_runner_s_job_is_named_only_past_both_the_factor_and_the_minute(self) -> None:
        suite = "tests/test_a.py"
        for took, recorded, named in (
            (400.0, 100.0, False),
            (400.1, 100.0, True),
            (61.0, 1.0, False),
            (61.1, 1.0, True),
            # As far over as hosted runners took a job in main's runs, by a minute or more and by less.
            (156.4, 55.2, False),
            (59.6, 11.8, False),
        ):
            with self.subTest(took=took, recorded=recorded):
                self.assertEqual([suite] if named else [], self.outgrown("Windows", {suite: took}, recorded, None))

    def test_a_shard_is_held_to_its_suites_slowest_or_else_to_its_share_of_the_suites_seconds(self) -> None:
        shard = "tests/test_a.py [shard 2/4]"
        self.assertEqual([], self.outgrown("Linux", {shard: 400.0}, 200.0, 100.0))
        self.assertEqual([shard], self.outgrown("Linux", {shard: 401.0}, 200.0, 100.0))
        self.assertEqual([], self.outgrown("Linux", {shard: 200.0}, 200.0, None))
        self.assertEqual([shard], self.outgrown("Linux", {shard: 201.0}, 200.0, None))
        # Each note names the record it was held to.
        for slowest in ({"tests/test_a.py": 50.0}, {}):
            table = JobTable({"Linux": {"tests/test_a.py": 200.0}}, {"Linux": slowest})
            ((note,),) = outgrown_notes({"tests/test_new.py": 900.0, shard: 300.0}, "Linux", table).values()
            held = "for its suite's slowest shard" if slowest else "for its suite, shared among its shards"
            self.assertIn(f"over 4 times the 50.0 tests/validation/job_seconds.json records {held}: once", note)
        # A suite that runs whole is held to its whole seconds, though an earlier run dealt it in shards.
        self.assertEqual([], self.outgrown("Linux", {"tests/test_a.py": 401.0}, 200.0, 100.0))

    def test_a_table_from_one_run_is_refused_with_the_step_that_rewrites_it(self) -> None:
        path = self.write_table('{"run": 7, "seconds": {"tests/test_a.py": 1}}\n')
        with self.assertRaisesRegex(ValueError, r'one run under "run"; rerun tools/record_job_seconds\.py'):
            job_seconds(path)

    def test_a_table_of_one_platform_s_seconds_by_job_name_is_refused_with_the_step_that_rewrites_it(self) -> None:
        path = self.write_table('{"runs": [7], "seconds": {"tests/test_a.py": 1}, "slowest_shards": {}}\n')
        with self.assertRaisesRegex(ValueError, r"by job name alone; rerun tools/record_job_seconds\.py"):
            job_seconds(path)

    def test_a_table_with_no_slowest_shards_is_refused_with_the_step_that_rewrites_it(self) -> None:
        path = self.write_table('{"runs": [7], "seconds": {"Linux": {}, "Windows": {}, "macOS": {}}}\n')
        with self.assertRaisesRegex(ValueError, r'no "slowest_shards"; rerun tools/record_job_seconds\.py'):
            job_seconds(path)

    def test_a_suite_whose_slowest_process_nears_the_time_limit_is_refused_on_that_platform(self) -> None:
        # Pinned against literals: 720 seconds is 60% of the 20 minutes a job's program may run.
        shards = {
            "tests/test_capped.py": 18,
            "tests/test_near.py": 9,
            "tests/test_far.py": 9,
            "tests/test_whole.sh": 1,
            "tests/test_brief.sh": 1,
        }
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        write_fixture_tree(
            root,
            {
                "tests/test_capped.py": "".join(f"def test_{number}(): ...\n" for number in range(200)),
                "tests/test_near.py": "".join(f"def test_{number}(): ...\n" for number in range(72)),
                "tests/test_whole.sh": "true\n",
            },
        )
        seconds = {
            "Windows": {
                "tests/test_capped.py": 9000.0,
                "tests/test_near.py": 3000.0,
                "tests/test_far.py": 3000.0,
                "tests/test_whole.sh": 720.1,
                "tests/test_brief.sh": 720.0,
            },
            "Linux": {
                "tests/test_capped.py": 900.0,
                "tests/test_near.py": 900.0,
                "tests/test_far.py": 900.0,
                "tests/test_whole.sh": 5.0,
                "tests/test_brief.sh": 5.0,
            },
        }
        slowest = {
            "Windows": {"tests/test_capped.py": 800.0, "tests/test_near.py": 720.1, "tests/test_far.py": 720.0},
            "Linux": {"tests/test_capped.py": 100.0, "tests/test_near.py": 100.0, "tests/test_far.py": 100.0},
        }
        past = "seconds on Windows, past 720 of the 1200 a job may run, so a slow runner can end it"
        then = "Then remove this entry, which the next record measures again"
        self.assertEqual(
            (
                [
                    f"job_seconds.json records tests/test_capped.py's slowest shard at 800.0 {past}. Split its slowest "
                    f"test, raise MAXIMUM_SHARDS, or move part of it to a suite of its own. {then}",
                    f"job_seconds.json records tests/test_near.py's slowest shard at 720.1 {past}. Split its slowest "
                    f"test, or record its seconds in RECORDED_TEST_SECONDS, which gives it a shard of its own. {then}",
                    f"job_seconds.json records tests/test_whole.sh at 720.1 {past}. Move part of it to a suite of its "
                    f"own, since no shard count splits a shell suite or a single test. {then}",
                ],
                [],
            ),
            shard_time_problems(shards, seconds, slowest, root),
        )

    def test_a_suite_s_recorded_tests_decide_the_step_its_refusal_names(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, {"tests/test_a.py": "def test_one(): ...\ndef test_two(): ...\n"})
            for recorded, count, step in (
                ({}, 1, "or record its seconds in RECORDED_TEST_SECONDS"),
                ({"tests/test_a.py": {"test_one": 800.0}}, 2, "since each of its tests already runs on a shard"),
            ):
                table = {"Windows": {"tests/test_a.py": 800.0}}
                with self.subTest(count=count):
                    problems, _ = shard_time_problems({"tests/test_a.py": count}, table, table, root, recorded)
                    self.assertEqual([True], [step in problem for problem in problems])

    def test_a_suite_with_no_measured_process_is_named_as_skipped_and_never_refused_by_its_total(self) -> None:
        # A suite's seconds are its shards' total, which says nothing of one shard's: a suite dealt in shards since the
        # record, or whose entry a fix removed, waits for the next record, as does a new suite.
        shards = {"tests/test_new.py": 1, "tests/test_split.py": 9, "tests/test_kept.py": 2, "tests/test_whole.py": 1}
        seconds = {
            "Linux": {"tests/test_split.py": 5000.0, "tests/test_kept.py": 90.0, "tests/test_whole.py": 9.0},
            "Windows": {"tests/test_split.py": 5000.0, "tests/test_kept.py": 90.0},
        }
        slowest = {"Linux": {"tests/test_kept.py": 50.0}, "Windows": {"tests/test_kept.py": 50.0}}
        self.assertEqual(
            (
                [],
                [
                    "tests/test_new.py on Linux, Windows",
                    "tests/test_split.py on Linux, Windows",
                    "tests/test_whole.py on Windows",
                ],
            ),
            shard_time_problems(shards, seconds, slowest),
        )

    def test_a_suite_dealt_whole_since_the_record_is_held_to_its_total_and_never_to_an_old_shard(self) -> None:
        # One process now runs what the shards ran between them.
        for total, shard, refused in ((1500.0, 100.0, True), (90.0, 800.0, False)):
            with self.subTest(total=total), tempfile.TemporaryDirectory() as temporary:
                write_fixture_tree(Path(temporary), {"tests/test_a.py": "def test_one(): ...\n"})
                problems, skipped = shard_time_problems(
                    {"tests/test_a.py": 1},
                    {"Windows": {"tests/test_a.py": total}},
                    {"Windows": {"tests/test_a.py": shard}},
                    Path(temporary),
                )
                self.assertEqual((refused, []), (bool(problems), skipped))
                if refused:
                    self.assertIn("records tests/test_a.py at 1500.0 seconds on Windows", problems[0])

    def test_the_policy_prints_each_suite_it_skipped_and_none_when_it_judged_them_all(self) -> None:
        # What the policy judges is given here, so it lists this suite alone rather than counting every suite's tests.
        suite = Path(__file__).resolve()
        for skipped, expected in (
            ([], ""),
            (
                ["tests/test_a.py on Linux", "tests/test_b.py on Linux, Windows"],
                "VALIDATION NOTE: no recorded slowest shard, so not held to the time limit: tests/test_a.py on Linux; "
                "tests/test_b.py on Linux, Windows\n",
            ),
        ):
            output = io.StringIO()
            policy = job_selection.JobSelectionPolicies("test_no_suite_s_slowest_shard_nears_the_time_limit")
            with (
                self.subTest(skipped=skipped),
                mock.patch.object(job_selection, "regression_suites", return_value=[suite]),
                mock.patch.object(job_selection, "shard_time_problems", return_value=([], skipped)) as judged,
                contextlib.redirect_stdout(output),
            ):
                policy.test_no_suite_s_slowest_shard_nears_the_time_limit()
                self.assertEqual(expected, output.getvalue())
                self.assertEqual({relative(suite)}, set(judged.call_args.args[0]))

    def test_an_entry_for_a_job_that_no_longer_runs_is_stale_on_either_platform(self) -> None:
        names = {"tests/test_kept.py", "static lint check", "tests/test_new.py"}
        seconds = {
            "Windows": {"tests/test_kept.py": 3.0, "tests/test_gone.py": 4.0, "static lint check": 1.0},
            "Linux": {"tests/test_kept.py": 1.0, "tests/test_renamed.py": 2.0},
        }
        problems = stale_job_seconds_problems(seconds, names)
        self.assertEqual(2, len(problems))
        self.assertIn("tests/test_renamed.py on Linux", problems[0])
        self.assertIn("tests/test_gone.py on Windows", problems[1])
        self.assertIn("tools/record_job_seconds.py", problems[0])
        kept = {"Windows": {"tests/test_kept.py": 3.0}, "Linux": {"tests/test_kept.py": 1.0}}
        self.assertEqual([], stale_job_seconds_problems(kept, {"tests/test_kept.py"}))

    def test_the_policy_modules_are_the_runner_s(self) -> None:
        # Pinned against literals, not the reader of the runner's list.
        modules = job_selection.policy_modules()
        # The runner's first module, duplication, included: the list read is every module, from the first.
        self.assertLessEqual({"duplication", "job_selection", "pull_request_title", "workflows"}, modules)
        self.assertNotIn("run_validation", modules)
        self.assertNotIn("test_job_selection", modules)

    def test_a_policy_check_s_entry_is_held_to_its_module(self) -> None:
        modules = frozenset({"job_selection", "workflows"})
        current = "job_selection.JobSelectionPolicies.test_measured_job_seconds_name_jobs_that_run"
        # A check since renamed is never looked up by the deal, and the next refresh drops it, so it passes.
        renamed = "workflows.WorkflowPolicies.test_renamed"
        # A module the runner no longer runs, and a name with no module part at all, are stale.
        gone = "removed_module.Policies.test_x"
        bare = "job_selection"
        seconds = {"Linux": {current: 2.0, renamed: 3.0, gone: 4.0, bare: 1.0}, "Windows": {}, "macOS": {}}
        self.assertEqual(
            [
                f"job_seconds.json records {name} on Linux, which no validation job or policy check runs; rerun "
                "tools/record_job_seconds.py on a completed main run, or remove the entry"
                for name in (bare, gone)
            ],
            stale_job_seconds_problems(seconds, {"tests/test_kept.py"}, modules),
        )
        # Without the policy modules every one of them is stale, as before policy checks were recorded.
        self.assertEqual(4, len(stale_job_seconds_problems(seconds, {"tests/test_kept.py"})))


def table_text(runs: str = "[7]", windows: str = "{}", slowest: str = "{}") -> str:
    """A table well formed but for what a case puts in place of its runs, its Windows seconds, or its Windows slowest
    shards."""
    return (
        f'{{"runs": {runs}, "seconds": {{"Linux": {{}}, "Windows": {windows}, "macOS": {{}}}}, '
        f'"slowest_shards": {{"Linux": {{}}, "Windows": {slowest}, "macOS": {{}}}}}}'
    )


NOT_JSON = "cannot be read as JSON: "
OBJECT_OF = 'must be an object of "runs", "seconds", and "slowest_shards"'
NO_SLOWEST = 'records no "slowest_shards"; rerun tools/record_job_seconds.py'
RUNS = "they are a list of distinct run IDs, at least one"
ABOVE_ZERO = "a job's seconds are a finite number above zero"


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("not json", NOT_JSON),
        ("[]", OBJECT_OF),
        ('{"runs": [7]}', OBJECT_OF),
        ('{"seconds": {}, "slowest_shards": {}}', OBJECT_OF),
        ('{"runs": [7], "seconds": [], "slowest_shards": {}}', OBJECT_OF),
        ('{"runs": [7], "seconds": {}, "slowest_shards": []}', OBJECT_OF),
        ('{"runs": [7], "seconds": {}, "slowest_shards": {}, "extra": 1}', OBJECT_OF),
        ('{"runs": [7], "seconds": {}}', NO_SLOWEST),
        *(
            (table_text(runs), RUNS)
            for runs in ("[]", "7", "[7, 7]", '["7"]', "[true]", "[0]", "[[7]]", '[7, {"id": 9}]')
        ),
        *((table_text(f"[{run}]"), NOT_JSON) for run in ("NaN", "9" * 5000)),
        (table_text(windows="[]"), "records seconds by job name alone"),
        (table_text(slowest="[]"), "records slowest shards by job name alone"),
        (
            table_text().replace("macOS", "Darwin"),
            "records seconds for ['Darwin', 'Linux', 'Windows']; it records each",
        ),
        (table_text().replace('"macOS": {}}, ', '"macOS": {}, "Darwin": {}}, '), "records seconds for ['Darwin', "),
        (table_text().replace(', "macOS": {}}}', "}}"), "records slowest shards for ['Linux', 'Windows']; it records"),
        *(
            (table_text(**{key: f'{{"tests/test_a.py": {value}}}'}), ABOVE_ZERO)
            for key in ("windows", "slowest")
            for value in ('"12"', "0", "-1", "true", "null")
        ),
        *(
            (table_text(windows=f'{{"tests/test_a.py": {value}}}'), NOT_JSON)
            for value in ("NaN", "Infinity", "-Infinity", "1e999", '1, "tests/test_a.py": 1')
        ),
        ("[" * 100_000 + "]" * 100_000, NOT_JSON),
    ],
    ids=lambda text: text if len(text) <= 170 else f"{text[:20]}...({len(text)} characters)",
)
def test_a_malformed_table_is_refused_for_its_own_fault(tmp_path: Path, text: str, reason: str) -> None:
    path = tmp_path / "job_seconds.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=rf"\Ajob_seconds\.json .*{re.escape(reason)}"):
        job_seconds(path)


def test_a_table_that_is_not_utf8_is_refused_by_name(tmp_path: Path) -> None:
    path = tmp_path / "job_seconds.json"
    path.write_bytes(b'{"runs": [7], "seconds": {"Linux": {"\xff": 1}, "Windows": {}}}')
    with pytest.raises(ValueError, match=r"\Ajob_seconds.json cannot be read as JSON: "):
        job_seconds(path)


@pytest.mark.parametrize(
    ("path", "folder"),
    [
        ("skills/alpha/scripts/alpha.py", "skills/alpha/scripts"),
        ("skills/alpha/SKILL.md", "skills/alpha/scripts"),
        (".claude/skills/beta/scripts/beta.py", ".claude/skills/beta/scripts"),
        ("skills/alpha/", "skills/alpha/scripts"),
        ("skills/alpha", None),
        ("skills", None),
        ("skillset/alpha/scripts/alpha.py", None),
        ("docs/skills/alpha.md", None),
    ],
)
def test_a_path_names_the_scripts_folder_of_the_skill_it_sits_in(path: str, folder: str | None) -> None:
    assert job_selection.skill_scripts_folder(path) == folder


def test_a_changed_skill_file_reaches_the_suites_in_its_skills_scripts_folder_alone(tmp_path: Path) -> None:
    tree = {
        "skills/a/SKILL.md": "# a\n",
        "skills/a/scripts/test_a.sh": "true\n",
        "skills/a/scripts/nested/test_nested.sh": "true\n",
        "skills/a/scripts-old/test_old.sh": "true\n",
        "skills/ab/scripts/test_ab.sh": "true\n",
        "skills/a/test_beside.sh": "true\n",
    }
    for name, text in tree.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    suites = [tmp_path / name for name in sorted(tree) if "/test_" in name]
    selected = changed_suites(tmp_path, ["skills/a/SKILL.md"], suites, list(tree))
    assert [suite.relative_to(tmp_path).as_posix() for suite in selected] == [
        "skills/a/scripts/nested/test_nested.sh",
        "skills/a/scripts/test_a.sh",
    ]


class JobSelectionFixtures(unittest.TestCase):
    def test_suites_that_name_a_changed_document_still_run(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            by_path, by_name, unrelated = root / "test_path.py", root / "test_name.py", root / "test_other.py"
            by_path.write_text("SOURCE = 'docs/skills.md'\n", encoding="utf-8")
            by_name.write_text("open('README.md')\n", encoding="utf-8")
            unrelated.write_text("pass\n", encoding="utf-8")
            self.assertEqual(
                [by_path, by_name], suites_naming(["docs/skills.md", "README.md"], [by_path, by_name, unrelated])
            )
            self.assertEqual([], suites_naming(["docs/other.md"], [by_path, by_name, unrelated]))

    def test_a_suite_names_a_file_by_any_end_of_its_path_no_other_file_s_path_ends_with(self) -> None:
        files = ["out/codex/version.txt", "out/copilot/version.txt", "out/codex/skills.json"]
        shared = shared_suffixes(files)
        self.assertEqual(frozenset({"version.txt"}), shared)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            suites = {name: root / f"test_{name}.py" for name in ("tail", "name", "other", "path")}
            suites["tail"].write_text("sample('codex/version.txt')\n", encoding="utf-8")
            suites["name"].write_text("sample('version.txt')\n", encoding="utf-8")
            suites["other"].write_text("sample('copilot/version.txt')\n", encoding="utf-8")
            suites["path"].write_text("SAMPLE = 'out/codex/version.txt'\n", encoding="utf-8")
            listed = list(suites.values())
            self.assertEqual([suites["tail"], suites["path"]], suites_naming(["out/codex/version.txt"], listed, shared))
            self.assertEqual([suites["other"]], suites_naming(["out/copilot/version.txt"], listed, shared))

    def test_a_suite_names_a_file_by_a_path_it_joins_from_its_parts(self) -> None:
        files = ["skills/demo/SKILL.md", "skills/other/SKILL.md"]
        sources = {
            "joined": 'TEXT = (ROOT / "skills" / "demo" / "SKILL.md").read_text()\n',
            "tail": 'TEXT = (SKILLS / "demo/SKILL.md").read_text()\n',
            "quotes": "TEXT = (ROOT / 'skills'/'demo' / 'SKILL.md').read_text()\n",
            "lines": 'PATH = (\n    ROOT\n    / "skills"\n    / "demo"\n    / "SKILL.md"\n)\n',
            "another": 'TEXT = (ROOT / "skills" / "other" / "SKILL.md").read_text()\n',
            "name alone": 'TEXT = (folder / "SKILL.md").read_text()\n',
            "apart": 'PARTS = ("demo", "SKILL.md")\n',
        }
        with tempfile.TemporaryDirectory() as temporary:
            suites = {name: Path(temporary) / f"test_{name}.py" for name in sources}
            for name, source in sources.items():
                suites[name].write_text(source, encoding="utf-8")
            self.assertEqual(
                [suites[name] for name in ("joined", "tail", "quotes", "lines")],
                suites_naming(["skills/demo/SKILL.md"], list(suites.values()), shared_suffixes(files)),
            )

    def test_changed_files_include_commits_uncommitted_untracked_and_both_sides_of_a_rename(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository with spaces"
            root.mkdir()

            def git(*arguments: str) -> None:
                subprocess.run(["git", "-C", str(root), *arguments], check=True, capture_output=True)

            for name in ("skills/a/tool.py", "docs/kept.md", "docs/edited.md"):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(f"{name}\n", encoding="utf-8")
            git("init", "-q", "-b", "main")
            git("add", ".")
            git("commit", "-q", "-m", "base")
            git("switch", "-q", "-c", "work")
            git("mv", "skills/a/tool.py", "docs/tool.md")
            git("commit", "-q", "-m", "move")
            (root / "docs" / "edited.md").write_text("changed\n", encoding="utf-8")
            (root / "docs" / "new.md").write_text("new\n", encoding="utf-8")
            # A name git would quote and escape on a line of its own is read as itself.
            (root / "docs" / "café notes.md").write_text("new\n", encoding="utf-8")
            # The AppleDouble sidecars macOS writes beside a file on a FAT or exFAT volume are no change, beside a
            # tracked file or an untracked one; a `._` file with no sibling is the checkout's own.
            sidecar = b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        \x00\x02"
            for name in ("._kept.md", "._new.md", "._alone.md"):
                (root / "docs" / name).write_bytes(sidecar)
            self.assertEqual(
                [
                    "docs/._alone.md",
                    "docs/café notes.md",
                    "docs/edited.md",
                    "docs/new.md",
                    "docs/tool.md",
                    "skills/a/tool.py",
                ],
                changed_paths(root, "main"),
            )
            for base, directory, command in (
                ("no-such-base", root, "git diff -z --name-only --no-renames no-such-base...HEAD failed: "),
                ("main", Path(temporary), "git diff -z --name-only --no-renames main...HEAD failed: "),
            ):
                with self.subTest(base=base), self.assertRaisesRegex(ReleaseNotesError, re.escape(command)):
                    changed_paths(directory, base)

    def test_a_touched_unchanged_file_is_no_change_and_the_listing_leaves_the_index_as_it_was(self) -> None:
        # changed: the listing ran a working-tree git diff, which refreshes each entry whose stat data moved and
        # writes the index back under its lock, so a commit made in the checkout during the listing failed on it.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository with spaces"
            (root / "docs").mkdir(parents=True)
            kept = root / "docs" / "kept.md"
            kept.write_text("kept\n", encoding="utf-8")
            for arguments in (("init", "-q", "-b", "main"), ("add", "."), ("commit", "-q", "-m", "base")):
                subprocess.run(["git", "-C", str(root), *arguments], check=True, capture_output=True)
            moved = kept.stat().st_mtime + 7
            os.utime(kept, (moved, moved))
            index = root / ".git" / "index"
            before = index.read_bytes()
            self.assertEqual([], changed_paths(root, "main"))
            self.assertEqual(before, index.read_bytes(), "the listing wrote the index")

    def test_a_working_tree_listing_git_cannot_read_fails_naming_what_was_listed_and_git_s_reason(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository with spaces"
            root.mkdir()
            for arguments in (("init", "-q", "-b", "main"), ("commit", "-q", "--allow-empty", "-m", "base")):
                subprocess.run(["git", "-C", str(root), *arguments], check=True, capture_output=True)
            real = release_notes.CLIENT.runner

            def corrupt(command: list[str], timeout: float) -> GitResult:
                # Only the working tree's listing fails: the committed leg, from the merge base, reads.
                if "diff.autoRefreshIndex=false" in command:
                    return GitResult(128, "", "fatal: index file corrupt\n")
                return real(command, timeout)

            with (
                mock.patch.object(release_notes.CLIENT, "runner", corrupt),
                self.assertRaises(ReleaseNotesError) as raised,
            ):
                changed_paths(root, "main")
            self.assertEqual(
                "listing the working tree's changes failed: fatal: index file corrupt", str(raised.exception)
            )

    def test_a_committed_listing_cut_short_in_its_last_name_fails_rather_than_naming_what_it_was_cut_to(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository with spaces"
            root.mkdir()
            for arguments in (("init", "-q", "-b", "main"), ("commit", "-q", "--allow-empty", "-m", "base")):
                subprocess.run(["git", "-C", str(root), *arguments], check=True, capture_output=True)
            real = release_notes.CLIENT.runner

            def cut(command: list[str], timeout: float) -> GitResult:
                # Only the committed leg, from the merge base, is cut short in its last name.
                if "--name-only" in command:
                    return GitResult(0, "docs/guide.md\0skills/alp", "")
                return real(command, timeout)

            with (
                mock.patch.object(release_notes.CLIENT, "runner", cut),
                self.assertRaises(ReleaseNotesError) as raised,
            ):
                changed_paths(root, "main")
            self.assertTrue(str(raised.exception).startswith("git diff printed a listing this cannot read:"))
            self.assertIn("skills/alp", str(raised.exception))

    def test_changed_files_are_the_checkouts_whatever_repository_git_dir_names(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            checkout, other = Path(temporary) / "checkout", Path(temporary) / "another repository"
            for root, name in ((checkout, "docs/mine.md"), (other, "skills/a/theirs.py")):
                root.mkdir()

                def git(*arguments: str, root: Path = root) -> None:
                    subprocess.run(["git", "-C", str(root), *arguments], check=True, capture_output=True)

                git("init", "-q", "-b", "main")
                git("commit", "-q", "--allow-empty", "-m", "base")
                git("switch", "-q", "-c", "work")
                (root / name).parent.mkdir(parents=True)
                (root / name).write_text(f"{name}\n", encoding="utf-8")
                git("add", ".")
                git("commit", "-q", "-m", "change")
            with mock.patch.dict(os.environ, {"GIT_DIR": str(other / ".git")}):
                self.assertEqual(["docs/mine.md"], changed_paths(checkout, "main"))
            # A git that cannot run at all cannot tell either: the real helper's git missing, or out of time.
            for failing, reason in (
                (git_not_on_path(), MISSING_GIT),
                (mock.patch.object(release_notes.CLIENT, "runner", timed_out), "did not finish within "),
            ):
                with self.subTest(reason=reason), failing, self.assertRaisesRegex(ReleaseNotesError, reason):
                    changed_paths(checkout, "main")

    @staticmethod
    def documentation_failures(files: dict[str, str], changed: list[str]) -> dict[str, str]:
        """Run the jobs a documentation-only change to `changed` selects in a fixture repository; failures by label."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository with spaces"
            for name, text in files.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text, encoding="utf-8")
            subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True)
            failures: dict[str, str] = {}
            for job in documentation_jobs(root, changed, []):
                try:
                    job.run()
                except AssertionError as error:
                    failures[job.label] = str(error)
            return failures

    def test_a_documentation_only_change_with_a_violating_powershell_fence_fails(self) -> None:
        unused = "function Get-Answer {\n    $unused = 1\n    'answer'\n}\n"
        failures = self.documentation_failures(
            {"docs/install.md": f"# Install\n\n```powershell\n{unused}```\n\n```bash\necho ready\n```\n"},
            ["docs/install.md"],
        )
        self.assertEqual([POWERSHELL_JOB], list(failures))
        # The fence opens on line 3, so the fragment's second line is the file's fifth.
        self.assertIn("docs/install.md:5: PSUseDeclaredVarsMoreThanAssignments (Warning)", failures[POWERSHELL_JOB])

    def test_a_documentation_only_change_with_a_violating_bash_fence_fails(self) -> None:
        failures = self.documentation_failures(
            {"README.md": "# Read me\n\n```powershell\nGet-Date\n```\n\nThen:\n\n```bash\ncd 'some folder'\nls\n```\n"},
            ["README.md"],
        )
        self.assertEqual([MARKDOWN_SHELL_JOB], list(failures))
        self.assertIn("README.md:10:1: warning:", failures[MARKDOWN_SHELL_JOB])
        self.assertIn("[SC2164]", failures[MARKDOWN_SHELL_JOB])
        self.assertIn("never suppress", failures[MARKDOWN_SHELL_JOB])

    def test_a_documentation_only_change_runs_the_fence_checks_only_when_markdown_changed(self) -> None:
        def labels(paths: list[str], suites: list[Path]) -> list[str]:
            # By name, so a suite split into shards appears once.
            return list(dict.fromkeys(job.name for job in documentation_jobs(REPOSITORY_ROOT, paths, suites)))

        # This suite names docs/releasing.md and not the issue template configuration, so only a change to the
        # first runs it.
        naming = REPOSITORY_ROOT / "tests" / "validation" / "test_upgrade_notes.py"
        # No Markdown changed, so no fence can have changed; the Python, type, and skill-script checks never run,
        # since a documentation-only change cannot reach Python or skills/.
        self.assertEqual([], labels([".github/ISSUE_TEMPLATE/config.yml"], [naming]))
        self.assertEqual(
            [POWERSHELL_JOB, MARKDOWN_SHELL_JOB, "tests/validation/test_upgrade_notes.py"],
            labels(["docs/releasing.md", ".github/ISSUE_TEMPLATE/config.yml"], [naming]),
        )
        self.assertEqual([POWERSHELL_JOB, MARKDOWN_SHELL_JOB], labels(["docs/GUIDE.MD"], [naming]))

    def test_a_documentation_only_change_runs_the_suites_that_read_it_by_a_walk(self) -> None:
        # Neither suite names the document, and a fault only they find would fail the next full run on main.
        def suites(path: str) -> set[str]:
            return {job.name for job in documentation_jobs(REPOSITORY_ROOT, [path], regression_suites())}

        self.assertLessEqual({ROUTING_SUITE, CROSS_SKILL_SUITE}, suites("docs/context-probe.md"))
        prompt = suites("docs/runtime-prompts/review-prs/new-role.txt")
        self.assertLessEqual({ROUTING_SUITE, SOURCE_TREE_AUDIT_SUITE, CORPUS_SUITE}, prompt)
        self.assertNotIn(CROSS_SKILL_SUITE, prompt)


# A repository tree for ChangedSelectionFixtures, by path.
CHANGED_TREE = {
    "skills/a/SKILL.md": "# a\n",
    "skills/a/scripts/tool.py": "import helper\n",
    "skills/a/scripts/helper.py": "VALUE = 1\n",
    "skills/a/scripts/test_tool.sh": "bash tool.sh\n",
    "skills/b/SKILL.md": "# b\n",
    "skills/b/scripts/test_b.py": "from importlib import import_module\nimport_module('tool')\n",
    "deploy-meta/a.json": "{}\n",
    "tests/deployer/test_rendering_locking.py": "pass\n",
    "tests/deployer/test_bundles_dependencies.py": "pass\n",
    "tests/deployer/test_plan.py": "pass\n",
    "tests/validation/test_toolchain.py": "pass\n",
    "tests/validation/test_upgrade_notes.py": "pass\n",
    "tests/deployer/test_check.py": "pass\n",
    "tests/tools/test_names_the_skill_file.py": "open('skills/a/SKILL.md')\n",
    "tests/tools/test_names_any_skill_file.py": "open('SKILL.md')\n",
    "tests/tools/test_unrelated.py": "import os\n",
    "tests/fixtures/repo/test_fixture.py": "import helper\n",
}


class ChangedSelectionFixtures(unittest.TestCase):
    """What --changed selects: the static checks a changed file's kind reaches, and the suites that name, import, or
    share a skill with a changed file, with those CHANGE_REACHES adds."""

    def selected(self, paths: list[str]) -> list[str]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository with spaces"
            for name, text in CHANGED_TREE.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text, encoding="utf-8")
            suites = [
                root / name
                for name in sorted(CHANGED_TREE)
                if "/test_" in name and not name.startswith("tests/fixtures/")
            ]
            return [
                suite.relative_to(root).as_posix() for suite in changed_suites(root, paths, suites, list(CHANGED_TREE))
            ]

    def test_a_skill_script_reaches_its_importers_its_skill_and_the_rendering_suite(self) -> None:
        # helper.py is imported by tool.py, which test_b.py imports by import_module; test_tool.sh shares their skill.
        # The fixture tree's suite is a review input, never run.
        self.assertEqual(
            [
                "skills/a/scripts/test_tool.sh",
                "skills/b/scripts/test_b.py",
                # The check suite reads every skill's scripts for the one that lists worktrees.
                "tests/deployer/test_check.py",
                "tests/deployer/test_rendering_locking.py",
            ],
            self.selected(["skills/a/scripts/helper.py"]),
        )

    def test_a_shared_file_name_matches_by_path_alone(self) -> None:
        # Two files are named SKILL.md, so a suite that names only the bare name does not run for either.
        self.assertEqual(
            [
                "skills/a/scripts/test_tool.sh",
                "tests/deployer/test_rendering_locking.py",
                "tests/tools/test_names_the_skill_file.py",
            ],
            self.selected(["skills/a/SKILL.md"]),
        )

    def test_a_changed_suite_runs_and_a_floor_reaches_the_floor_suites(self) -> None:
        self.assertEqual(["tests/tools/test_unrelated.py"], self.selected(["tests/tools/test_unrelated.py"]))
        self.assertEqual(
            [
                "tests/deployer/test_check.py",
                "tests/validation/test_toolchain.py",
                "tests/validation/test_upgrade_notes.py",
            ],
            self.selected(["tests/validation/toolchain.py"]),
        )
        self.assertEqual(
            [
                "tests/deployer/test_bundles_dependencies.py",
                "tests/deployer/test_check.py",
                "tests/deployer/test_plan.py",
                "tests/deployer/test_rendering_locking.py",
            ],
            self.selected(["deploy.py"]),
        )
        self.assertEqual([], self.selected(["LICENSE"]))

    def test_a_development_dependency_bump_reaches_every_python_suite_and_no_shell_suite(self) -> None:
        # The pins and their lock set the pytest every Python suite runs on, and the floors the floor suites read.
        python_suites = sorted(
            name
            for name in CHANGED_TREE
            if "/test_" in name and name.endswith(".py") and not name.startswith("tests/fixtures/")
        )
        for path in ("requirements/requirements-dev.in", "requirements/requirements-dev.txt"):
            with self.subTest(path=path):
                self.assertEqual(python_suites, self.selected([path]))

    def test_a_skill_metadata_change_reaches_the_suites_that_deploy_it(self) -> None:
        # No suite names the metadata file or imports it; the deployer reads it when it renders and resolves skills.
        self.assertEqual(
            ["tests/deployer/test_bundles_dependencies.py", "tests/deployer/test_rendering_locking.py"],
            self.selected(["deploy-meta/a.json"]),
        )

    def direct(self, paths: list[str]) -> list[str]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository with spaces"
            for name, text in CHANGED_TREE.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text, encoding="utf-8")
            suites = [
                root / name
                for name in sorted(CHANGED_TREE)
                if "/test_" in name and not name.startswith("tests/fixtures/")
            ]
            found = pre_push_direct_suites(root, paths, suites, list(CHANGED_TREE))
            return [suite.relative_to(root).as_posix() for suite in found]

    def test_a_wide_pre_push_run_keeps_the_suites_that_read_or_run_a_changed_file(self) -> None:
        # test_b.py reaches helper.py only through tool.py, so it does not read helper.py; tool.py's suite neighbours
        # are not its readers either. The rendering suite renders and runs every file of a shipped skill, and the
        # rendering and bundles suites read every skill's metadata, and the check suite every skill's scripts, which
        # CHANGE_REACHES's rows say for them.
        check, rendering = "tests/deployer/test_check.py", "tests/deployer/test_rendering_locking.py"
        self.assertEqual([check, rendering], self.direct(["skills/a/scripts/helper.py"]))
        self.assertEqual(["skills/b/scripts/test_b.py", check, rendering], self.direct(["skills/a/scripts/tool.py"]))
        self.assertEqual([rendering, "tests/tools/test_names_the_skill_file.py"], self.direct(["skills/a/SKILL.md"]))
        self.assertEqual(
            ["tests/deployer/test_bundles_dependencies.py", rendering], self.direct(["deploy-meta/a.json"])
        )
        self.assertEqual(["tests/tools/test_unrelated.py"], self.direct(["tests/tools/test_unrelated.py"]))
        # The floor suites read the floor a file sets as data.
        floors = [
            "tests/deployer/test_check.py",
            "tests/validation/test_toolchain.py",
            "tests/validation/test_upgrade_notes.py",
        ]
        self.assertEqual(floors, self.direct(["tests/validation/toolchain.py"]))
        # The deployer's suites, and every Python suite for the root conftest.py, are the near-full run a wide change
        # leaves to continuous integration, though CHANGE_REACHES adds them.
        self.assertEqual([], self.direct(["deployer/plan.py"]))
        self.assertEqual([], self.direct(["conftest.py"]))

    def test_a_wide_pre_push_run_keeps_a_suite_reaching_a_change_through_its_own_skill_s_modules_alone(self) -> None:
        # test_tool.py runs helper.py through tool.py, a module of the same skill, so it runs the change. test_b.py
        # reaches it only through skill a's tool.py, and test_c.py imports skill b's own tool.py, which shares the name
        # but imports skill b's helper; neither runs the change through its own skill's modules. test_bridge.py, in
        # skill a, and tests/tools/test_bridge.py reach it only through tools/bridge.py, a module outside any skill.
        tree = {
            "tools/bridge.py": "import helper\n",
            "skills/a/scripts/test_bridge.py": "import bridge\n",
            "tests/tools/test_bridge.py": "import bridge\n",
            "skills/a/scripts/helper.py": "VALUE = 1\n",
            "skills/a/scripts/tool.py": "import helper\n",
            "skills/a/scripts/test_tool.py": "import tool\n",
            "skills/a/scripts/test_other.py": "import os\n",
            "skills/b/scripts/test_b.py": "import tool\n",
            "skills/b/scripts/tool.py": "import support\n",
            "skills/b/scripts/support.py": "VALUE = 2\n",
            "skills/b/scripts/test_c.py": "import tool\n",
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository with spaces"
            for name, text in tree.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text, encoding="utf-8")
            suites = [root / name for name in sorted(tree) if "/test_" in name]
            found = pre_push_direct_suites(root, ["skills/a/scripts/helper.py"], suites, list(tree))
            self.assertEqual(["skills/a/scripts/test_tool.py"], [suite.relative_to(root).as_posix() for suite in found])

    def test_a_change_in_a_folder_most_suites_reach_or_over_the_share_is_wide(self) -> None:
        def jobs(*names: str) -> list[Job]:
            return [fixture_job(name, 1) for name in names]

        every = jobs("a", "b", "c", "d", "e")
        seconds = {"a": 10.0, "b": 10.0, "c": 10.0, "d": 10.0, "e": 10.0}
        for path, place in (
            ("deployer/pipeline.py", "deployer"),
            ("deploy.py", "deploy.py"),
            ("skills/ejryan89-skill-core/scripts/flat_text.py", "skills/ejryan89-skill-core"),
        ):
            with self.subTest(path=path):
                self.assertEqual(
                    f"{path} is in {place}, which most suites reach",
                    pre_push_wide_reason([path], jobs("a"), every, seconds),
                )
        # Two of five equal jobs are 40 percent, at the bound; three are over it.
        self.assertIsNone(pre_push_wide_reason(["skills/a/scripts/tool.py"], jobs("a", "b"), every, seconds))
        self.assertEqual(
            "its selection is 60% of the recorded seconds of every job, over 40%",
            pre_push_wide_reason(["skills/a/scripts/tool.py"], jobs("a", "b", "c"), every, seconds),
        )
        # A folder whose name only starts like one is not it.
        self.assertIsNone(pre_push_wide_reason(["deployers/x.py", "deploy.pyc"], jobs("a"), every, seconds))

    def test_the_static_checks_follow_the_kind_of_file_changed(self) -> None:
        jobs = [
            fixture_job(label, UNSPLIT_SUITE_WEIGHT)
            for label in (SHELL_JOB, POWERSHELL_JOB, MARKDOWN_SHELL_JOB, FORMAT_JOB, LINT_JOB, "type a", "type b")
        ]

        def labels(paths: list[str]) -> list[str]:
            return [job.label for job in changed_static_jobs(paths, jobs, {"type a", "type b"})]

        self.assertEqual([], labels(["LICENSE", "source.json"]))
        self.assertEqual([POWERSHELL_JOB, MARKDOWN_SHELL_JOB], labels(["docs/GUIDE.MD"]))
        self.assertEqual([SHELL_JOB, POWERSHELL_JOB], labels(["skills/a/scripts/run.sh", "tools/x.ps1"]))
        self.assertEqual([FORMAT_JOB, LINT_JOB, "type a", "type b"], labels(["skills/a/scripts/tool.py"]))
        self.assertEqual([FORMAT_JOB, LINT_JOB, "type a", "type b"], labels(["pyproject.toml"]))
        # The development dependencies pin the ruff and mypy the format, lint, and type checks run.
        for path in ("requirements/requirements-dev.in", "requirements/requirements-dev.txt"):
            with self.subTest(path=path):
                self.assertEqual([FORMAT_JOB, LINT_JOB, "type a", "type b"], labels([path]))
        self.assertEqual([], labels(["docs/requirements-dev.txt"]))

    def test_a_reach_that_matches_nothing_is_reported(self) -> None:
        files = [
            "skills/a/scripts/tool.py",
            "deploy-meta/a.json",
            "deployer/tools.py",
            "deploy.py",
            "skills/ejryan89-skill-core/scripts/pdf_tool.py",
            "skills/ejryan89-skill-core/scripts/python_floor.py",
            "tests/validation/toolchain.py",
            "conftest.py",
            "pyproject.toml",
            "skills/a/SKILL.md",
            ".claude/skills/b/SKILL.md",
            "agents/c.md",
            "tests/validation/policy.py",
            *REVIEW_PIPELINE_MODULES,
            "tools/tool.py",
            ".claude/skills/b/scripts/b.py",
            "tests/fixtures/captured-output/codex/sample.json",
            "tests/fixtures/audit-skill/family/case/after.md",
            "tests/fixtures/runtime-canary/source.json",
            "tests/fixtures/skill-evals/a/case/scenario.json",
            "source.json",
            ".claude-plugin/marketplace.json",
            ".claude/skills/audit-repository/SKILL.md",
            ".claude/skills/review-repository/SKILL.md",
            "skills/review-document/SKILL.md",
            "skills/review-insights/SKILL.md",
            "tests/fixtures/reader-outputs/alpha.read.txt",
            "tools/reader_outputs.py",
            "docs/runtime-prompts/a/role.txt",
            "docs/guide.md",
            ".claude/skills/audit-repository/scripts/audit_repository.py",
            "tests/test_a.py",
            "tests/tools/test_a.py",
            "tests/malformed_input/readers_a.py",
            "requirements/requirements-dev.in",
            "requirements/requirements-dev.txt",
        ]
        suites = [
            "tests/deployer/test_rendering_locking.py",
            "tests/deployer/test_bundles_dependencies.py",
            "tests/deployer/test_check.py",
            "tests/validation/test_toolchain.py",
            "tests/validation/test_upgrade_notes.py",
            "tests/malformed_input/test_faults.py",
            "tests/validation/test_entry_point_floor.py",
            "tests/test_known_failure_issues.py",
            "tests/test_pull_request_base.py",
            ".claude/skills/review-repository/scripts/test_review_repository.py",
            "tests/ai-config/test_cross_skill_contracts.py",
            "tests/malformed_input/test_malformed_input.py",
            "tests/malformed_input/test_write_refusals.py",
            "tests/malformed_input/test_change_places.py",
            "tests/tools/test_worktrees.py",
            "tests/tools/test_checkout_trust.py",
            "tests/tools/test_checkout.py",
            "tests/test_run_validation.py",
            "tests/audit-skill/test_audit_skill_runtime_needs.py",
            "skills/audit-skill/scripts/test_skill_inventory_source_tree.py",
            "tests/tools/test_captured_samples.py",
            "tests/audit-skill/test_audit_skill_corpus.py",
            "tests/tools/test_runtime_canary.py",
            "tests/tools/test_skill_evals.py",
            "tests/tools/test_trigger_scenarios.py",
            "tests/tools/test_plugin_build.py",
            "tests/tools/test_plugin_canary.py",
            "tests/tools/test_plugin_release.py",
            "tests/tools/test_runtime_prompts.py",
            "tests/tools/test_reader_outputs.py",
            "tests/malformed_input/test_reader_output_records.py",
            "tests/tools/test_mutation_gate_sanctions.py",
            "tests/tools/test_mutation_gate_validation_modules.py",
            "tests/tools/test_audit_areas.py",
            "tests/tools/test_outside_review.py",
            "tests/tools/test_outside_review_runs.py",
        ]
        self.assertEqual([], change_reach_problems(files, suites))
        self.assertEqual(
            [
                "CHANGE_REACHES names requirements/requirements-dev.txt, which matches no repository file",
                "CHANGE_REACHES adds tests/validation/test_toolchain.py, which matches no regression suite",
                # The lock reaches the Python suites too, in the row beside the root conftest.py.
                "CHANGE_REACHES names requirements/requirements-dev.txt, which matches no repository file",
            ],
            change_reach_problems(files[:-1], [suite for suite in suites if "toolchain" not in suite]),
        )

    def test_a_change_to_a_shipped_skill_script_selects_the_rendering_suite_in_this_repository(self) -> None:
        names = {job.name for job in changed_jobs(REPOSITORY_ROOT, ["skills/repo-cleanup/scripts/repo_cleanup.py"])}
        self.assertLessEqual(
            {
                "tests/deployer/test_rendering_locking.py",
                "skills/repo-cleanup/scripts/test_repo_cleanup.py",
                FORMAT_JOB,
                LINT_JOB,
            },
            names,
        )
        self.assertNotIn("tests/deployer/test_plan.py", names)

    def test_any_change_selects_the_review_routing_suite_that_reads_the_whole_tree_in_this_repository(self) -> None:
        # The routing suite reads every tracked file, and each trust-boundary module's imports, and names none of
        # them, so neither a file's name nor an import reaches it.
        routing = ".claude/skills/review-repository/scripts/test_review_repository.py"
        for path in ("skills/dotnet-dependencies/scripts/sdk_why.py", "docs/dotnet.md", "tools/new_module.py"):
            with self.subTest(path=path):
                self.assertIn(routing, {job.name for job in changed_jobs(REPOSITORY_ROOT, [path])})

    def test_a_skill_agent_metadata_or_policy_change_selects_the_cross_skill_suite_in_this_repository(self) -> None:
        # The cross-skill suite reads every skill's SKILL.md, every agent, every skill's metadata, every validation
        # policy module, and every document under docs/ and skills/ by a glob, naming none of them.
        contracts = "tests/ai-config/test_cross_skill_contracts.py"
        for path in (
            "skills/repo-cleanup/SKILL.md",
            ".claude/skills/implement-change/SKILL.md",
            "agents/code-review-reviewer.md",
            "deploy-meta/repo-cleanup.json",
            "tests/validation/upgrade_notes.py",
            "docs/context-probe.md",
            "docs/dotnet.md",
            "skills/audit-ai-config/references/report-schema.md",
        ):
            with self.subTest(path=path):
                self.assertIn(contracts, {job.name for job in changed_jobs(REPOSITORY_ROOT, [path])})
        self.assertNotIn(contracts, {job.name for job in changed_jobs(REPOSITORY_ROOT, ["skills/repo-cleanup/x.txt"])})

    def test_a_deployer_change_before_a_push_runs_the_reduced_selection_in_this_repository(self) -> None:
        paths = ["deployer/pipeline.py"]
        full = {job.name for job in changed_jobs(REPOSITORY_ROOT, paths)}
        jobs, reason = pre_push_jobs(REPOSITORY_ROOT, paths)
        names = {job.name for job in jobs}
        self.assertEqual("deployer/pipeline.py is in deployer, which most suites reach", reason)
        self.assertLess(names, full)
        self.assertLessEqual(
            {
                ".claude/skills/review-repository/scripts/test_review_repository.py",
                "static type check (mypy --strict deployer)",
                FORMAT_JOB,
                LINT_JOB,
            },
            names,
        )
        # The fault corpus runs every entry point as a program, so it stays though it reads no changed file directly.
        self.assertIn("tests/malformed_input/test_faults_stat.py", names)
        self.assertIn("tests/malformed_input/test_faults_stat.py", full)

    def test_a_wide_pre_push_run_keeps_the_fault_corpus_for_any_python_change_in_this_repository(self) -> None:
        # The fault corpus imports none of the entry points it runs, so neither an import nor a name reaches it, and
        # a wide change to an entry point's refusal would otherwise meet it first in continuous integration.
        faults = {
            relative(suite)
            for suite in regression_suites()
            if fnmatch.fnmatchcase(relative(suite), "tests/malformed_input/test_faults*.py")
        }
        self.assertIn("tests/malformed_input/test_faults_missing.py", faults)
        # The floor suite starts every entry point as a program too, under an older Python's version.
        faults.add("tests/validation/test_entry_point_floor.py")
        files = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in repository_files(REPOSITORY_ROOT)]
        suites = regression_suites()
        for paths in (
            ["skills/ejryan89-skill-core/scripts/console.py"],
            ["tools/release_notes.py", "skills/ejryan89-skill-core/scripts/flat_text.py"],
            ["deployer/pipeline.py"],
            ["tools/new_entry_point.py"],
        ):
            with self.subTest(paths=paths):
                direct = {relative(suite) for suite in pre_push_direct_suites(REPOSITORY_ROOT, paths, suites, files)}
                self.assertLessEqual(faults, direct)
        # A change to no Python file runs no entry point differently, so the corpus is left to the other ways in.
        for paths in (["docs/guide.md"], ["skills/repo-cleanup/SKILL.md"], ["deploy-meta/repo-cleanup.json"]):
            with self.subTest(paths=paths):
                direct = {relative(suite) for suite in pre_push_direct_suites(REPOSITORY_ROOT, paths, suites, files)}
                self.assertFalse(faults & direct)

    def test_a_wide_pre_push_run_keeps_the_suites_that_read_a_changed_skill_metadata_or_floor_in_this_repository(
        self,
    ) -> None:
        # The rendering suite deploys this repository and runs every shipped entry point as a program, the bundles
        # suite reads every skill's metadata, and the floor suites read each floor a file sets: none imports or names
        # the file it reads, so CHANGE_REACHES's rows are their only way in.
        rendering = "tests/deployer/test_rendering_locking.py"
        bundles = "tests/deployer/test_bundles_dependencies.py"
        floors = {
            "tests/deployer/test_check.py",
            "tests/validation/test_toolchain.py",
            "tests/validation/test_upgrade_notes.py",
        }
        files = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in repository_files(REPOSITORY_ROOT)]
        suites = regression_suites()
        for paths, expected in (
            (
                ["skills/ejryan89-skill-core/scripts/flat_text.py", "skills/repo-cleanup/scripts/new_entry.py"],
                {rendering},
            ),
            (["deployer/plan.py", "skills/audit-skill/SKILL.md"], {rendering}),
            (["skills/ejryan89-skill-core/SKILL.md"], {rendering}),
            (["deployer/plan.py", "deploy-meta/dotnet-dependencies.json"], {rendering, bundles}),
            (["skills/ejryan89-skill-core/scripts/pdf_tool.py"], floors),
            (["skills/ejryan89-skill-core/scripts/python_floor.py"], floors),
            (["tests/validation/toolchain.py"], floors),
            (["requirements/requirements-dev.in"], floors),
        ):
            with self.subTest(paths=paths):
                direct = {relative(suite) for suite in pre_push_direct_suites(REPOSITORY_ROOT, paths, suites, files)}
                self.assertLessEqual(expected, direct)
        # A deployer change reaches the deployer's suites through the harness, and the root conftest.py every Python
        # suite: both the near-full run a wide change leaves to continuous integration.
        for paths, left in (
            (["deployer/plan.py"], "tests/deployer/test_abrupt_termination.py"),
            (["conftest.py"], "skills/dotnet-dependencies/scripts/test_ask_sdk.py"),
        ):
            with self.subTest(paths=paths):
                self.assertIn(left, {job.name for job in changed_jobs(REPOSITORY_ROOT, paths)})
                direct = {relative(suite) for suite in pre_push_direct_suites(REPOSITORY_ROOT, paths, suites, files)}
                self.assertNotIn(left, direct)

    def test_a_narrow_change_before_a_push_runs_the_whole_changed_selection_in_this_repository(self) -> None:
        paths = ["skills/repo-cleanup/scripts/repo_cleanup.py"]
        jobs, reason = pre_push_jobs(REPOSITORY_ROOT, paths)
        self.assertIsNone(reason)
        self.assertEqual(
            sorted(job.label for job in changed_jobs(REPOSITORY_ROOT, paths)), sorted(job.label for job in jobs)
        )

    def test_a_wide_pre_push_run_keeps_the_cross_skill_suite_for_a_review_module_it_reads_by_a_built_name(self) -> None:
        files = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in repository_files(REPOSITORY_ROOT)]
        suites = regression_suites()
        for path in REVIEW_PIPELINE_MODULES:
            with self.subTest(path=path):
                direct = pre_push_direct_suites(REPOSITORY_ROOT, [path], suites, files)
                self.assertIn(CROSS_SKILL_SUITE, {relative(suite) for suite in direct})

    def test_a_wide_pre_push_run_keeps_the_runtime_suite_for_a_snapshot_manifest_change_it_runs_through_its_skill(
        self,
    ) -> None:
        # test_review_runtime_validation.py imports review_runtime, which imports snapshot_manifest, in the same skill.
        path = "skills/ejryan89-code-review-core/scripts/snapshot_manifest.py"
        files = [relative(file) for file in repository_files(REPOSITORY_ROOT)]
        direct = pre_push_direct_suites(REPOSITORY_ROOT, [path], regression_suites(), files)
        self.assertIn(
            "skills/ejryan89-code-review-core/scripts/test_review_runtime_validation.py",
            {relative(suite) for suite in direct},
        )

    def test_every_validation_program_the_cross_skill_suite_reads_reaches_it(self) -> None:
        # The row is held to the suite's own globs, tests/*.py and tests/validation/*.py, from which its walk of what
        # Validation runs, for a model it must never start, takes every module but the suites.
        modules = [
            relative(path)
            for path in [
                *file_presence.matching(REPOSITORY_ROOT / "tests", "*.py"),
                *file_presence.matching(REPOSITORY_ROOT / "tests" / "validation", "*.py"),
            ]
            if not is_suite_name(path.name)
        ]
        self.assertIn("tests/known_failure_issues.py", modules)
        for module in [*modules, "tests/new_program.py"]:
            with self.subTest(module=module):
                self.assertIn(CROSS_SKILL_SUITE, reached_suite_patterns([module]))

    def test_every_document_the_cross_skill_suite_reads_reaches_it(self) -> None:
        # The row is held to the suite's own globs, **/*.md under docs/ and skills/, and to a document in a new folder.
        documents = [
            relative(path)
            for top in ("docs", "skills")
            for path in file_presence.matching(REPOSITORY_ROOT / top, "**/*.md")
        ]
        self.assertIn("docs/context-probe.md", documents)
        for document in [*documents, "docs/new/guide.md"]:
            with self.subTest(document=document):
                self.assertIn(CROSS_SKILL_SUITE, reached_suite_patterns([document]))

    def test_every_risky_file_the_outside_review_suite_looks_for_selects_it(self) -> None:
        # The suite asserts that each file WHOLE_PARTS names exists, and names none of them itself. A new script there
        # is on no list yet, so the row takes the folders they lie in.
        suite = "tests/tools/test_outside_review_runs.py"
        files = [relative(path) for path in repository_files(REPOSITORY_ROOT)]
        suites = regression_suites()
        self.assertTrue(outside_review_runs.RISKY)
        for path in [*sorted(outside_review_runs.RISKY), "skills/repo-cleanup/scripts/new_mod.py"]:
            with self.subTest(path=path):
                self.assertIn(suite, reached_suite_patterns([path]))
                self.assertNotIn(suite, reached_suite_patterns([path], whole_tree=False))
        path = "skills/curate-agent-memory/scripts/memory_audit.py"
        self.assertIn(suite, {job.name for job in changed_jobs(REPOSITORY_ROOT, [path])})
        self.assertIn(suite, {relative(s) for s in pre_push_direct_suites(REPOSITORY_ROOT, [path], suites, files)})

    def test_audit_repository_s_script_selects_each_suite_that_runs_it_through_its_loader(self) -> None:
        # tools/audit_areas.py loads the script from its file, so no import leads from it to the suites that run it.
        for whole_tree in (True, False):
            with self.subTest(whole_tree=whole_tree):
                self.assertLessEqual(
                    {
                        "tests/tools/test_audit_areas.py",
                        "tests/tools/test_outside_review.py",
                        "tests/tools/test_outside_review_runs.py",
                    },
                    reached_suite_patterns([relative(audit_areas.SCRIPT)], whole_tree=whole_tree),
                )

    def test_a_change_to_audit_skill_s_scripts_selects_the_cross_skill_suite_that_runs_its_review_input(self) -> None:
        # The cross-skill suite runs audit-skill's review_input.py, and through it skill_inventory.py, as core's suite
        # condition, a process it imports nothing of, so it reaches them by naming each, narrow and wide runs alike.
        files = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in repository_files(REPOSITORY_ROOT)]
        suites = regression_suites()
        for path in ("skills/audit-skill/scripts/review_input.py", "skills/audit-skill/scripts/skill_inventory.py"):
            with self.subTest(path=path):
                self.assertIn(CROSS_SKILL_SUITE, {job.name for job in changed_jobs(REPOSITORY_ROOT, [path])})
                direct = pre_push_direct_suites(REPOSITORY_ROOT, [path], suites, files)
                self.assertIn(CROSS_SKILL_SUITE, {relative(suite) for suite in direct})

    def test_a_new_module_selects_the_suites_that_scan_the_code_for_readers_and_refusals_in_this_repository(
        self,
    ) -> None:
        # The reader and refusal scans find their modules by a glob and read each one's syntax tree, so a new module
        # is neither imported nor named by them, yet a reader it calls or a refusal it catches fails them.
        scans = {READER_SCAN_SUITE, REFUSAL_SCAN_SUITE}
        files = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in repository_files(REPOSITORY_ROOT)]
        suites = regression_suites()
        for path in (
            "tools/new_reader.py",
            "deployer/new_reader.py",
            "skills/repo-cleanup/scripts/new_reader.py",
            ".claude/skills/implement-change/scripts/new_reader.py",
            "tests/validation/new_policy.py",
            "tests/new_program.py",
        ):
            with self.subTest(path=path):
                self.assertLessEqual(scans, {job.name for job in changed_jobs(REPOSITORY_ROOT, [path])})
                direct = pre_push_direct_suites(REPOSITORY_ROOT, [path], suites, files)
                self.assertLessEqual(scans, {relative(suite) for suite in direct})
        for path in ("docs/guide.md", "skills/repo-cleanup/SKILL.md", "tools/sub/README.md"):
            with self.subTest(path=path):
                self.assertFalse(scans & reached_suite_patterns([path]))

    def test_every_module_the_scans_read_reaches_them(self) -> None:
        # The row is held to reader_scan's own walk, which the refusal scan shares, rather than to a copy of it.
        scans = {READER_SCAN_SUITE, REFUSAL_SCAN_SUITE}
        modules = [path.relative_to(REPOSITORY_ROOT).as_posix() for _, path in reader_scan.code_files(REPOSITORY_ROOT)]
        self.assertTrue(modules)
        for module in modules:
            with self.subTest(module=module):
                self.assertLessEqual(scans, reached_suite_patterns([module]))

    def test_a_new_skill_script_selects_the_suite_that_scans_it_for_file_changes_in_this_repository(self) -> None:
        # The change-places scan finds each shipped skill's script module by a glob and reads its syntax tree, so a
        # new module that changes a file fails it, though the suite neither imports nor names the module.
        files = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in repository_files(REPOSITORY_ROOT)]
        suites = regression_suites()
        path = "skills/repo-cleanup/scripts/new_mod.py"
        self.assertIn(CHANGE_SCAN_SUITE, {job.name for job in changed_jobs(REPOSITORY_ROOT, [path])})
        direct = pre_push_direct_suites(REPOSITORY_ROOT, [path], suites, files)
        self.assertIn(CHANGE_SCAN_SUITE, {relative(suite) for suite in direct})
        for path in (".claude/skills/implement-change/scripts/new_mod.py", "skills/a/SKILL.md"):
            with self.subTest(path=path):
                self.assertNotIn(CHANGE_SCAN_SUITE, reached_suite_patterns([path]))

    def test_a_new_tool_or_policy_module_selects_the_suites_that_read_every_one_in_this_repository(self) -> None:
        # The worktrees, checkout-trust, and checkout suites read the syntax tree of each module tools/ holds, and the
        # runner's suite imports each module beside the policies, finding each by a glob, so a new module is neither
        # imported nor named by them, yet one that starts git itself, takes a root argument of its own type, or that
        # the runner's list leaves out fails them.
        files = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in repository_files(REPOSITORY_ROOT)]
        suites = regression_suites()
        for path, readers in (
            (
                "tools/new_tool.py",
                {"tests/tools/test_worktrees.py", "tests/tools/test_checkout_trust.py", "tests/tools/test_checkout.py"},
            ),
            ("tests/validation/new_policy.py", {"tests/test_run_validation.py"}),
        ):
            with self.subTest(path=path):
                self.assertLessEqual(readers, {job.name for job in changed_jobs(REPOSITORY_ROOT, [path])})
                direct = pre_push_direct_suites(REPOSITORY_ROOT, [path], suites, files)
                self.assertLessEqual(readers, {relative(suite) for suite in direct})
                self.assertFalse(readers & reached_suite_patterns([path], whole_tree=False))
        for path in ("docs/tools.md", "skills/repo-cleanup/scripts/new_mod.py", "deployer/new_mod.py"):
            with self.subTest(path=path):
                self.assertFalse(
                    {
                        "tests/tools/test_worktrees.py",
                        "tests/tools/test_checkout_trust.py",
                        "tests/tools/test_checkout.py",
                        "tests/test_run_validation.py",
                    }
                    & reached_suite_patterns([path])
                )

    def test_every_module_the_tools_and_policy_list_suites_read_reaches_them(self) -> None:
        # The rows are held to the suites' own globs, tools/*.py and tests/validation/*.py, read here as they read them.
        for folder, readers in (
            (
                "tools",
                {"tests/tools/test_worktrees.py", "tests/tools/test_checkout_trust.py", "tests/tools/test_checkout.py"},
            ),
            ("tests/validation", {"tests/test_run_validation.py"}),
        ):
            modules = [
                path.relative_to(REPOSITORY_ROOT).as_posix()
                for path in file_presence.matching(REPOSITORY_ROOT / folder, "*.py")
            ]
            self.assertTrue(modules)
            for module in modules:
                with self.subTest(module=module):
                    self.assertLessEqual(readers, reached_suite_patterns([module]))

    def test_every_module_the_change_scan_reads_reaches_it(self) -> None:
        # The row is held to change_scan's own walk rather than to a copy of it.
        modules = [
            path.relative_to(REPOSITORY_ROOT).as_posix()
            for walk in (change_scan.skill_modules, change_scan.tool_modules)
            for _, path in walk(REPOSITORY_ROOT)
        ]
        self.assertTrue(modules)
        for module in modules:
            with self.subTest(module=module):
                self.assertIn(CHANGE_SCAN_SUITE, reached_suite_patterns([module]))

    def test_a_skill_file_its_metadata_or_an_agent_selects_the_runtime_needs_suite_in_this_repository(self) -> None:
        # The runtime-needs suite runs audit-skill on every shipped skill a glob finds and derives each one's needs from
        # its SKILL.md, scripts, metadata, and the agents it names, so it neither imports nor names a changed one.
        suite = "tests/audit-skill/test_audit_skill_runtime_needs.py"
        files = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in repository_files(REPOSITORY_ROOT)]
        suites = regression_suites()
        for path in (
            "skills/repo-cleanup/SKILL.md",
            "skills/repo-cleanup/scripts/new_script.sh",
            "skills/repo-cleanup/scripts/new_mod.py",
            # audit-skill's tools reads every file of the skill and of each skill it depends on for a model or effort
            # a subagent starts on, and fails on a document that is not UTF-8 text, as the suite runs it.
            "skills/repo-cleanup/references/new.md",
            "skills/ejryan89-code-review-core/references/specialists.json",
            "deploy-meta/repo-cleanup.json",
            "agents/new-agent.md",
        ):
            with self.subTest(path=path):
                self.assertIn(suite, {job.name for job in changed_jobs(REPOSITORY_ROOT, [path])})
                direct = pre_push_direct_suites(REPOSITORY_ROOT, [path], suites, files)
                self.assertIn(suite, {relative(found) for found in direct})
                self.assertNotIn(suite, reached_suite_patterns([path], whole_tree=False))
        for path in ("docs/guide.md", ".claude/skills/implement-change/SKILL.md", "tools/new_tool.py"):
            with self.subTest(path=path):
                self.assertNotIn(suite, reached_suite_patterns([path]))

    def test_every_file_the_runtime_needs_suite_reads_reaches_it(self) -> None:
        # The row is held to the suite's glob of shipped skills, every file of whose folders audit-skill's tools reads,
        # and the metadata and agents it reads beside them, read here as they read them.
        suite = "tests/audit-skill/test_audit_skill_runtime_needs.py"
        folders = [path.parent for path in (REPOSITORY_ROOT / "skills").glob("*/SKILL.md")]
        read = [
            *(path for folder in folders for path in file_presence.matching(folder, "**/*") if path.is_file()),
            *file_presence.matching(REPOSITORY_ROOT / "deploy-meta", "*.json"),
            *file_presence.matching(REPOSITORY_ROOT / "agents", "*.md"),
        ]
        self.assertTrue(any(path.parent.name == "references" for path in read))
        for path in read:
            with self.subTest(path=relative(path)):
                self.assertIn(suite, reached_suite_patterns([relative(path)]))

    def test_any_skill_file_its_metadata_an_agent_or_a_prompt_sample_selects_the_source_tree_audit_suite(self) -> None:
        # The source-tree audit suite runs audit-skill's scan and tools on every skill this source ships or keeps,
        # which a glob finds, so it neither imports nor names a changed reference document, data file, or script of
        # another skill, such as a model or effort a reviewer setting in review-repository's specialists.json pins.
        suite = "skills/audit-skill/scripts/test_skill_inventory_source_tree.py"
        files = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in repository_files(REPOSITORY_ROOT)]
        suites = regression_suites()
        for path in (
            ".claude/skills/review-repository/references/specialists.json",
            ".claude/skills/implement-change/scripts/new_mod.py",
            "skills/ejryan89-code-review-core/references/specialists.json",
            "skills/repo-cleanup/SKILL.md",
            "skills/repo-cleanup/scripts/new_mod.py",
            "deploy-meta/repo-cleanup.json",
            "agents/new-agent.md",
            "docs/runtime-prompts/review-prs/new-role.txt",
        ):
            with self.subTest(path=path):
                self.assertIn(suite, {job.name for job in changed_jobs(REPOSITORY_ROOT, [path])})
                direct = pre_push_direct_suites(REPOSITORY_ROOT, [path], suites, files)
                self.assertIn(suite, {relative(found) for found in direct})
                self.assertNotIn(suite, reached_suite_patterns([path], whole_tree=False))
        for path in ("docs/guide.md", "tools/new_tool.py", "tests/fixtures/skill-evals/review-prs/a/scenario.json"):
            with self.subTest(path=path):
                self.assertNotIn(suite, reached_suite_patterns([path]))
        # The whole audit-skill suite, which held the source-tree tests before, is left to what imports or names a
        # change, or sits in audit-skill.
        self.assertNotIn(
            "skills/audit-skill/scripts/test_skill_inventory.py",
            reached_suite_patterns([".claude/skills/review-repository/references/specialists.json"]),
        )

    def test_every_file_the_source_tree_audit_suite_reads_reaches_it(self) -> None:
        # The row is held to the suite's glob of the skills this source ships or keeps, every file of whose folders
        # audit-skill's scan and tools read, and the metadata, agents, and prompt samples they read beside them.
        suite = "skills/audit-skill/scripts/test_skill_inventory_source_tree.py"
        folders = [
            path.parent
            for root in (REPOSITORY_ROOT / "skills", REPOSITORY_ROOT / ".claude" / "skills")
            for path in root.glob("*/SKILL.md")
        ]
        read = [
            *(path for folder in folders for path in file_presence.matching(folder, "**/*") if path.is_file()),
            *file_presence.matching(REPOSITORY_ROOT / "deploy-meta", "*.json"),
            *file_presence.matching(REPOSITORY_ROOT / "agents", "*.md"),
            *(
                path
                for path in file_presence.matching(REPOSITORY_ROOT / "docs" / "runtime-prompts", "**/*")
                if path.is_file()
            ),
        ]
        self.assertTrue(any(relative(path).startswith(".claude/skills/") for path in read))
        self.assertTrue(any(relative(path).startswith("docs/runtime-prompts/") for path in read))
        for path in read:
            with self.subTest(path=relative(path)):
                self.assertIn(suite, reached_suite_patterns([relative(path)]))

    def test_a_module_the_gate_mutates_or_a_policy_selects_the_sanction_table_suite_in_this_repository(self) -> None:
        # The sanction-table suite walks every module the mutation gate mutates for a *_ALLOWED table and reads the
        # policies' names for them, so a new module or policy is neither imported nor named by it.
        suite = "tests/tools/test_mutation_gate_sanctions.py"
        files = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in repository_files(REPOSITORY_ROOT)]
        suites = regression_suites()
        for path in (
            "tools/new_tool.py",
            "deployer/new_mod.py",
            "skills/repo-cleanup/scripts/new_mod.py",
            ".claude/skills/implement-change/scripts/new_mod.py",
            "tests/validation/new_policy.py",
            "tests/new_program.py",
        ):
            with self.subTest(path=path):
                self.assertIn(suite, {job.name for job in changed_jobs(REPOSITORY_ROOT, [path])})
                direct = pre_push_direct_suites(REPOSITORY_ROOT, [path], suites, files)
                self.assertIn(suite, {relative(found) for found in direct})
                self.assertNotIn(suite, reached_suite_patterns([path], whole_tree=False))
        # A helper below tests/ reaches it too, since a pattern whose * crosses folders cannot tell a program directly
        # under tests/ from one below it.
        for path in ("docs/guide.md", "skills/repo-cleanup/SKILL.md"):
            with self.subTest(path=path):
                self.assertNotIn(suite, reached_suite_patterns([path]))
        # The gate's whole suite, which its row does not add, is left to what imports or names a change.
        self.assertNotIn("tests/tools/test_mutation_gate.py", reached_suite_patterns(["skills/a/scripts/new_mod.py"]))

    def test_every_module_the_sanction_table_suite_reads_reaches_it(self) -> None:
        # The row is held to the suite's own walk of its folders, the programs' and the policies' among them, read here
        # as they are.
        suite = "tests/tools/test_mutation_gate_sanctions.py"
        modules = [
            *(
                path
                for folder in ("deployer", "tools", "skills", ".claude/skills")
                for path in file_presence.matching(REPOSITORY_ROOT / folder, "**/*.py")
            ),
            *file_presence.matching(REPOSITORY_ROOT / "tests", "*.py"),
            *file_presence.matching(REPOSITORY_ROOT / "tests" / "validation", "*.py"),
        ]
        self.assertTrue(modules)
        for module in modules:
            with self.subTest(module=relative(module)):
                self.assertIn(suite, reached_suite_patterns([relative(module)]))

    def test_a_fixture_change_selects_the_suite_that_lists_its_folder_in_this_repository(self) -> None:
        # Each suite lists its fixture folder by a glob, so a new or changed fixture is neither imported nor named.
        files = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in repository_files(REPOSITORY_ROOT)]
        suites = regression_suites()
        for path, suite in FIXTURE_SAMPLES:
            with self.subTest(path=path):
                self.assertIn(suite, {job.name for job in changed_jobs(REPOSITORY_ROOT, [path])})
                direct = pre_push_direct_suites(REPOSITORY_ROOT, [path], suites, files)
                self.assertIn(suite, {relative(found) for found in direct})
        listing = {suite for _, suite in FIXTURE_SAMPLES}
        for path in ("tests/fixtures/claude-imports/new.json", "docs/guide.md", "tools/new_tool.py"):
            with self.subTest(path=path):
                self.assertFalse(listing & reached_suite_patterns([path]))

    def test_every_fixture_a_listing_suite_reads_reaches_it(self) -> None:
        # The rows are held to each suite's own walk of its folder, read here as they read it.
        for path, suite in FIXTURE_SAMPLES:
            folder = REPOSITORY_ROOT.joinpath(*path.split("/")[:3])
            fixtures = [found for found in file_presence.matching(folder, "**/*") if found.is_file()]
            self.assertTrue(fixtures, folder)
            for fixture in fixtures:
                with self.subTest(path=relative(fixture)):
                    self.assertIn(suite, reached_suite_patterns([relative(fixture)]))

    def test_a_new_suite_or_reader_table_selects_the_captured_sample_suite_in_this_repository(self) -> None:
        # The captured-sample suite reads every suite and reader table under tests/ by a glob for the samples each
        # names, so a sample named only by a new or changed one is held by a file it neither imports nor names.
        suite = "tests/tools/test_captured_samples.py"
        files = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in repository_files(REPOSITORY_ROOT)]
        suites = regression_suites()
        for path in ("tests/test_new.py", "tests/deployer/test_new.py", "tests/malformed_input/readers_new.py"):
            with self.subTest(path=path):
                self.assertIn(suite, {job.name for job in changed_jobs(REPOSITORY_ROOT, [path])})
                direct = pre_push_direct_suites(REPOSITORY_ROOT, [path], suites, files)
                self.assertIn(suite, {relative(found) for found in direct})
                self.assertNotIn(suite, reached_suite_patterns([path], whole_tree=False))
        for path in ("docs/guide.md", "skills/a/scripts/test_a.py", "tools/new_tool.py"):
            with self.subTest(path=path):
                self.assertNotIn(suite, reached_suite_patterns([path]))

    def test_every_module_the_captured_sample_suite_reads_reaches_it(self) -> None:
        # The row is held to the suite's own globs, tests/**/test_*.py and tests/malformed_input/readers_*.py.
        suite = "tests/tools/test_captured_samples.py"
        tests = REPOSITORY_ROOT / "tests"
        modules = [*tests.rglob("test_*.py"), *(tests / "malformed_input").glob("readers_*.py")]
        self.assertTrue(modules)
        for module in modules:
            with self.subTest(module=relative(module)):
                self.assertIn(suite, reached_suite_patterns([relative(module)]))

    def test_a_new_validation_program_or_policy_module_selects_the_validation_module_suite_in_this_repository(
        self,
    ) -> None:
        # The validation-module suite lists the programs directly under tests/ and the modules beside the policies by
        # a glob and holds each to the gate and to its own suite, so a new one is neither imported nor named by it.
        suite = "tests/tools/test_mutation_gate_validation_modules.py"
        files = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in repository_files(REPOSITORY_ROOT)]
        suites = regression_suites()
        for path in ("tests/new_program.py", "tests/validation/new_helper.py"):
            with self.subTest(path=path):
                self.assertIn(suite, {job.name for job in changed_jobs(REPOSITORY_ROOT, [path])})
                direct = pre_push_direct_suites(REPOSITORY_ROOT, [path], suites, files)
                self.assertIn(suite, {relative(found) for found in direct})
                self.assertNotIn(suite, reached_suite_patterns([path], whole_tree=False))
        for path in ("docs/guide.md", "tools/new_tool.py", "skills/a/scripts/new_mod.py"):
            with self.subTest(path=path):
                self.assertNotIn(suite, reached_suite_patterns([path]))

    def test_every_module_the_validation_module_suite_reads_reaches_it(self) -> None:
        # The row is held to the suite's own globs, tests/*.py and tests/validation/*.py.
        suite = "tests/tools/test_mutation_gate_validation_modules.py"
        modules = [
            *file_presence.matching(REPOSITORY_ROOT / "tests", "*.py"),
            *file_presence.matching(REPOSITORY_ROOT / "tests" / "validation", "*.py"),
        ]
        self.assertTrue(modules)
        for module in modules:
            with self.subTest(module=relative(module)):
                self.assertIn(suite, reached_suite_patterns([relative(module)]))

    def test_every_skill_agent_metadata_and_fixture_file_a_suite_builds_from_reaches_it(self) -> None:
        # The plugin suites build this repository's plugins from every shipped skill's files, metadata, and agents, the
        # trigger suite reads each shipped skill's description, the runtime-prompt suite renders its samples from the
        # evaluation fixtures and the reviewers' instructions, and two suites read every skill's scripts for a name.
        # None names what it reads, so each row is held to the files in those places, listed here. The mutation gate's
        # reach leaves the suites out, but for the check suite and a file that sets a tool floor, which it runs.
        floors = {f"skills/ejryan89-skill-core/scripts/{name}.py" for name in ("pdf_tool", "python_floor")}
        plugins = tuple(f"tests/tools/test_plugin_{name}.py" for name in ("build", "canary", "release"))
        trigger = "tests/tools/test_trigger_scenarios.py"
        for suites, patterns in (
            (plugins, ("skills/**/*", "agents/*.md", "deploy-meta/*.json", ".claude-plugin/*", "source.json")),
            ((trigger,), ("skills/*/SKILL.md", "tests/fixtures/skill-evals/*/*/scenario.json")),
            (
                ("tests/tools/test_runtime_prompts.py",),
                (
                    "tests/fixtures/skill-evals/**/*",
                    ".claude/skills/audit-repository/**/*",
                    ".claude/skills/review-repository/**/*",
                    "skills/ejryan89-code-review-core/**/*",
                    "skills/review-document/**/*",
                    "skills/review-insights/**/*",
                ),
            ),
            (("tests/deployer/test_check.py", "tests/tools/test_reader_outputs.py"), ("skills/*/scripts/*.py",)),
        ):
            for pattern in patterns:
                read = [relative(path) for path in file_presence.matching(REPOSITORY_ROOT, pattern) if path.is_file()]
                with self.subTest(pattern=pattern):
                    self.assertTrue(read)
                    self.assertEqual([], [path for path in read if not set(suites) <= reached_suite_patterns([path])])
                    text_alone = [path for path in read if path not in floors]
                    self.assertFalse(set(suites) & reached_suite_patterns(text_alone, whole_tree=False))
        # The whole evaluation suite, one of the longest, is left to what imports or names a change.
        self.assertNotIn("tests/tools/test_skill_evals.py", reached_suite_patterns(["skills/a/SKILL.md"]))
        for path in ("docs/guide.md", "tools/new_tool.py", ".claude/skills/a/SKILL.md"):
            with self.subTest(path=path):
                self.assertFalse({*plugins, trigger} & reached_suite_patterns([path]))

    def test_the_mutation_gate_s_reach_leaves_out_the_whole_tree_rows(self) -> None:
        # A suite that reads the tree as text executes no mutant, so only --changed's reach adds it for any change.
        for path in (
            "docs/guide.md",
            "skills/a/SKILL.md",
            "tests/validation/policy.py",
            "tools/new_reader.py",
            "skills/repo-cleanup/scripts/new_mod.py",
            "deploy-meta/a.json",
            "agents/a.md",
            "tests/fixtures/captured-output/codex/sample.json",
            "tests/fixtures/runtime-canary/source.json",
            "tests/fixtures/skill-evals/a/case/scenario.json",
        ):
            with self.subTest(path=path):
                self.assertTrue(set(WHOLE_TREE_SUITES) & reached_suite_patterns([path]))
                self.assertFalse(set(WHOLE_TREE_SUITES) & reached_suite_patterns([path], whole_tree=False))
        # A row that adds one beside suites that run the changed file keeps it: the check suite runs the tool floors.
        for path in ("tests/validation/toolchain.py", "requirements/requirements-dev.in"):
            with self.subTest(path=path):
                self.assertIn("tests/deployer/test_check.py", reached_suite_patterns([path], whole_tree=False))

    def test_a_change_to_the_root_conftest_or_pytest_s_settings_selects_every_python_suite_and_no_shell_suite(
        self,
    ) -> None:
        python_suites = {relative(suite) for suite in regression_suites() if suite.suffix == ".py"}
        # pyproject.toml holds the options and strict mode pytest runs every Python suite under.
        for changed in ("conftest.py", "pyproject.toml"):
            with self.subTest(changed=changed):
                names = {job.name for job in changed_jobs(REPOSITORY_ROOT, [changed])}
                self.assertLessEqual(python_suites, names)
                self.assertNotIn("skills/update-coding-agent-skills/scripts/test_update_fixture.sh", names)

    def test_a_captured_sample_selects_the_suites_that_name_it_within_the_captured_output(self) -> None:
        names = {
            job.name for job in changed_jobs(REPOSITORY_ROOT, ["tests/fixtures/captured-output/codex/version.txt"])
        }
        self.assertLessEqual({"tests/deployer/test_check.py", "tests/tools/test_runtime_command_lines.py"}, names)

    def test_each_live_file_the_audit_skill_corpus_scans_selects_its_suite(self) -> None:
        # The corpus suite scans, in this repository, each skill a runtime-prompt-shape or unguarded-subagent entry
        # names, with the samples and agents it reads, which corpus.json names and the suite never does.
        corpus = json.loads((REPOSITORY_ROOT / "tests/fixtures/audit-skill/corpus.json").read_text(encoding="utf-8"))
        live = [
            *(f"skills/{entry['skill']}/SKILL.md" for entry in corpus["runtime-prompt-shape"].values()),
            *(entry["sample"] for entry in corpus["runtime-prompt-shape"].values()),
            *(f"deploy-meta/{entry['skill']}.json" for entry in corpus["runtime-prompt-shape"].values()),
            *(entry["path"] for entry in corpus["unguarded-subagent"].values()),
            *(f"agents/{entry['agent']}.md" for entry in corpus["unguarded-subagent"].values()),
            *(f"deploy-meta/{name}.json" for name in corpus["unguarded-subagent"]),
            *(
                f"deploy-meta/{dependency}.json"
                for entry in corpus["unguarded-subagent"].values()
                for dependency in entry["skill_deps"]
            ),
        ]
        self.assertTrue(live)
        for path in live:
            with self.subTest(path=path):
                self.assertTrue((REPOSITORY_ROOT / path).is_file())
                self.assertIn(CORPUS_SUITE, reached_suite_patterns([path]))

    def test_a_change_to_a_skills_metadata_selects_the_deployer_suites_that_read_it_in_this_repository(self) -> None:
        names = {job.name for job in changed_jobs(REPOSITORY_ROOT, ["deploy-meta/review-prs.json"])}
        self.assertLessEqual(
            {"tests/deployer/test_rendering_locking.py", "tests/deployer/test_bundles_dependencies.py"}, names
        )
        self.assertNotIn("tests/deployer/test_plan.py", names)


@pytest.mark.parametrize("suite", [test_known_failure_issues, test_pull_request_base], ids=lambda suite: suite.__name__)
def test_a_change_to_a_module_a_program_loads_runs_the_suite_that_pins_what_it_loads(suite: ModuleType) -> None:
    # Each suite starts its program in a process of its own, so its imports do not show what the program loads.
    label = relative(Path(suite.__file__ or ""))
    assert [path for path in suite.LOADED if label not in reached_suite_patterns([path])] == []
    # The import that both lists missed, in a folder whose every change is wide.
    files = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in repository_files(REPOSITORY_ROOT)]
    changed = ["skills/ejryan89-skill-core/scripts/executable_locator.py"]
    direct = pre_push_direct_suites(REPOSITORY_ROOT, changed, regression_suites(), files)
    assert label in [relative(found) for found in direct]
