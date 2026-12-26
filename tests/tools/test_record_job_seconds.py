"""Regression suite for tools/record_job_seconds.py, over fixture logs with gh replaced by a stub runner."""

from __future__ import annotations

import contextlib
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import atomic_file
from github_client import CommandResult, GitHubClient
from json_writer import JsonWriteRefused
from markdown_sections import markdown_section

from tools import record_job_seconds

LEG_1 = "Windows shard 1/4, Python 3.11\tRun repository validation\t2026-10-10T06:17:04.4226827Z "
LEG_2 = "Windows shard 2/4, Python 3.11\tUNKNOWN STEP\t2026-10-10T06:17:05.0000000Z "
LEG_3 = "Windows shard 3/4, Python 3.11\tRun repository validation\t2026-10-10T06:17:07.0000000Z "
LEG_4 = "Windows shard 4/4, Python 3.11\tRun repository validation\t2026-10-10T06:17:08.0000000Z "
LATEST = "Windows shard 1/4, Python 3.x\tUNKNOWN STEP\t2026-10-10T06:17:06.0000000Z "
LINUX_1 = "Linux shard 1/2, Python 3.11\tRun repository validation\t2026-10-10T06:17:09.0000000Z "
LINUX_2 = "Linux shard 2/2, Python 3.11\tUNKNOWN STEP\t2026-10-10T06:17:09.5000000Z "
MACOS_1 = "macOS shard 1/2, Python 3.11\tRun repository validation\t2026-10-10T06:17:09.6000000Z "
MACOS_2 = "macOS shard 2/2, Python 3.11\tRun repository validation\t2026-10-10T06:17:09.7000000Z "
# The job that ran every job on Linux unsharded before Linux was dealt: one leg of one.
UNSHARDED = "Validation on Linux\tRun repository validation\t2026-10-09T06:17:09.0000000Z "
# The job beside the legs, which runs none.
AGGREGATE = "Validation\tRequire every leg to pass\t2026-10-10T06:17:10.0000000Z "
# Lines as gh prints them: the leg, the step, then the timestamp before each line the runner wrote.
LOG = "\n".join(
    [
        f"{LEG_1}Shard 1/4: 16 of 64 policy checks and 2 of 5 suite jobs.",
        f"{LEG_1}ok    0.4s static format check (ruff format --check)",
        f"{LEG_1}ok   55.7s skills/update-coding-agent-skills/scripts/test_update.sh",
        f"{LEG_1}ok   12.0s tests/deployer/test_render.py [shard 1/3]",
        f"{LEG_2}ok    9.5s tests/deployer/test_render.py [shard 2/3]",
        f"{LEG_2}ok    8.0s tests/deployer/test_render.py [shard 3/3]",
        f"{LEG_2}ok    3.2s static type check (mypy skills/ejryan89-skill-core/scripts)",
        # The weekly run's second interpreter reports the same job again, so it counts at its mean.
        f"{LATEST}ok    4.2s static type check (mypy skills/ejryan89-skill-core/scripts)",
        f"{LEG_2}Ran 12 tests in 0.402s",
        f"{LEG_2}OK",
        f"{LEG_2}test_ok (Tests.test_ok) ... ok",
        f"{LEG_2}    ok 3.0s a line a suite printed, indented",
        f"{LEG_2}Shard 2/4: 16 policy checks and 3 suite jobs in 82s: validation passed.",
        f"{LEG_3}Shard 3/4: 16 policy checks and 0 suite jobs in 1s: validation passed.",
        f"{LEG_4}Shard 4/4: 16 policy checks and 0 suite jobs in 1s: validation passed.",
        # The Linux legs' seconds are Linux's, never added to a Windows leg's.
        f"{LINUX_1}ok    2.0s tests/deployer/test_render.py [shard 1/3]",
        f"{LINUX_2}ok    1.5s tests/deployer/test_render.py [shard 2/3]",
        f"{LINUX_2}ok    1.0s tests/deployer/test_render.py [shard 3/3]",
        f"{LINUX_1}ok    9.0s static type check (mypy skills/ejryan89-skill-core/scripts)",
        f"{LINUX_2}ok    7.0s skills/update-coding-agent-skills/scripts/test_update.sh",
        # The macOS legs' seconds are macOS's, never added to another platform's.
        f"{MACOS_1}ok    3.0s tests/deployer/test_render.py [shard 1/3]",
        f"{MACOS_2}ok    1.0s tests/deployer/test_render.py [shard 2/3]",
        f"{MACOS_2}ok    1.0s tests/deployer/test_render.py [shard 3/3]",
        f"{MACOS_1}ok    4.0s static type check (mypy skills/ejryan89-skill-core/scripts)",
        f"{MACOS_2}ok    6.0s skills/update-coding-agent-skills/scripts/test_update.sh",
        f"{AGGREGATE}ok    1.0s a line the aggregate job printed",
    ]
)
LEGS = (LEG_1, LEG_2, LEG_3, LEG_4)
LINUX_LEGS = (LINUX_1, LINUX_2)
MACOS_LEGS = (MACOS_1, MACOS_2)
WINDOWS_SECONDS = {
    "static format check (ruff format --check)": 0.4,
    "skills/update-coding-agent-skills/scripts/test_update.sh": 55.7,
    "tests/deployer/test_render.py": 29.5,
    "static type check (mypy skills/ejryan89-skill-core/scripts)": 3.7,
}
LINUX_SECONDS = {
    "tests/deployer/test_render.py": 4.5,
    "static type check (mypy skills/ejryan89-skill-core/scripts)": 9.0,
    "skills/update-coding-agent-skills/scripts/test_update.sh": 7.0,
}
MACOS_SECONDS = {
    "tests/deployer/test_render.py": 5.0,
    "static type check (mypy skills/ejryan89-skill-core/scripts)": 4.0,
    "skills/update-coding-agent-skills/scripts/test_update.sh": 6.0,
}
SLOWEST_SHARDS = {
    "Linux": {"tests/deployer/test_render.py": 2.0},
    "Windows": {"tests/deployer/test_render.py": 12.0},
    "macOS": {"tests/deployer/test_render.py": 3.0},
}
# The table's slowest shards when no suite of a run was sharded.
NO_SHARDS: dict[str, dict[str, float]] = {"Linux": {}, "Windows": {}, "macOS": {}}
# The legs as the workflow named them before the Linux job joined the required check.
OLD_LEGS = tuple(
    f"Shard {index}/4 on Python 3.11\tRun repository validation\t2026-10-09T06:17:0{index}.0000000Z "
    for index in range(1, 5)
)
# The Linux legs as the workflow named them before they were named as the Windows legs are.
OLD_LINUX_LEGS = tuple(
    f"Validation on Linux, shard {index}/2\tRun repository validation\t2026-10-09T06:17:0{index}.0000000Z "
    for index in range(1, 3)
)


def log_of(
    seconds: dict[str, float],
    legs: Sequence[str] = LEGS,
    linux_legs: Sequence[str] = LINUX_LEGS,
    linux: dict[str, float] | None = None,
    macos_legs: Sequence[str] = MACOS_LEGS,
) -> str:
    """A log reporting each job on the Windows legs in turn, at `linux`'s seconds (a tenth of the Windows seconds when
    None) on the Linux legs in turn, and at a fifth of the Windows seconds on the macOS legs in turn, and a closing
    line from every leg."""
    linux = {name: value / 10 for name, value in seconds.items()} if linux is None else linux
    macos = {name: value / 5 for name, value in seconds.items()}
    lines = [
        f"{platform_legs[index % len(platform_legs)]}ok {value:5.1f}s {name}"
        for platform_legs, jobs in ((legs, seconds), (linux_legs, linux), (macos_legs, macos))
        if platform_legs
        for index, (name, value) in enumerate(jobs.items())
    ]
    return "\n".join([*lines, *(f"{leg}validation passed." for leg in (*legs, *linux_legs, *macos_legs))])


def both(seconds: dict[str, float]) -> dict[str, dict[str, float]]:
    """The table's seconds for a log_of log: the Windows seconds, a tenth of them on Linux, and a fifth on macOS."""
    return {
        "Linux": {name: round(value / 10, 1) for name, value in seconds.items()},
        "Windows": seconds,
        "macOS": {name: round(value / 5, 1) for name, value in seconds.items()},
    }


class Stub:
    """gh's answers by command, recording each command it is given."""

    def __init__(self, answers: dict[str, str | int]) -> None:
        self.answers = answers
        self.commands: list[list[str]] = []

    def __call__(self, command: Sequence[str]) -> CommandResult:
        self.commands.append(list(command))
        joined = " ".join(command)
        for prefix, answer in self.answers.items():
            if joined.startswith(prefix):
                if isinstance(answer, int):
                    return CommandResult(answer, "", "HTTP 404: Not Found")
                return CommandResult(0, answer, "")
        raise AssertionError(f"unexpected command: {joined}")


SUCCESS = json.dumps({"workflowName": "Validation", "status": "completed", "conclusion": "success"})


def run_record(arguments: list[str], stub: Stub, directory: Path) -> tuple[int, str, str, Path]:
    """Run the command with directory as its checkout, returning its exit code, its output, its errors, and the
    table."""
    output, errors = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
        code = record_job_seconds.main(arguments, client=GitHubClient(runner=stub), root=directory)
    return code, output.getvalue(), errors.getvalue(), directory / record_job_seconds.TABLE_PATH


def runs_stub(logs: dict[int, str]) -> Stub:
    answers: dict[str, str | int] = {}
    for run, log in logs.items():
        answers[f"gh run view {run} --json"] = SUCCESS
        answers[f"gh run view {run} --log"] = log
    return Stub(answers)


class ParseTests(unittest.TestCase):
    def test_a_suites_shards_are_summed_and_a_job_reported_twice_counts_at_its_mean_on_each_platform(self) -> None:
        self.assertEqual(
            {"Windows": WINDOWS_SECONDS, "Linux": LINUX_SECONDS, "macOS": MACOS_SECONDS},
            record_job_seconds.job_seconds_from_log(LOG),
        )

    def test_a_job_the_pool_retried_is_recorded_under_its_own_name(self) -> None:
        # The note job_pool.py puts after a job it started once more after a termination is no part of the job's name,
        # so the retried shard's seconds join its suite's and the entry names a job validation runs.
        retried = "\n".join(
            [
                f"{LEG_1}ok   12.0s tests/deployer/test_render.py [shard 1/3] (retried after status 0x80000004)",
                f"{LEG_2}ok    9.5s tests/deployer/test_render.py [shard 2/3]",
                f"{LEG_3}ok    5.0s skills/update-coding-agent-skills/scripts/test_update.sh "
                "(retried after status 0xC0000142)",
                f"{LINUX_1}ok    2.0s tests/deployer/test_render.py (retried after status SIGKILL)",
            ]
        )
        self.assertEqual(
            {
                "Windows": {
                    "tests/deployer/test_render.py": 21.5,
                    "skills/update-coding-agent-skills/scripts/test_update.sh": 5.0,
                },
                "Linux": {"tests/deployer/test_render.py": 2.0},
            },
            record_job_seconds.job_seconds_from_log(retried),
        )
        # A label that only resembles the note keeps it.
        self.assertEqual("tests/a.py (retried)", record_job_seconds.job_name("tests/a.py (retried)"))

    def test_a_job_reported_twice_counts_at_its_mean_when_one_report_carries_the_retry_note(self) -> None:
        # A weekly run's second interpreter reports a job again; when the pool retried one of the two, the reports are
        # still one job's, so they count at their mean, never added as if they were two of a suite's shards.
        for retried in ("", " (retried after status 0x80000004)"):
            with self.subTest(retried=retried):
                log = "\n".join(
                    [
                        f"{LINUX_1}ok   10.0s tests/a.py",
                        f"{LINUX_2}ok   12.0s tests/a.py{retried}",
                        f"{LEG_1}ok    4.0s tests/b.py [shard 1/2]",
                        f"{LATEST}ok    6.0s tests/b.py [shard 1/2]{retried}",
                        f"{LEG_2}ok    3.0s tests/b.py [shard 2/2]",
                    ]
                )
                self.assertEqual(
                    {"Linux": {"tests/a.py": 11.0}, "Windows": {"tests/b.py": 8.0}},
                    record_job_seconds.job_seconds_from_log(log),
                )

    def test_a_sharded_suite_s_slowest_shard_is_read_on_each_platform_and_no_other_job_s(self) -> None:
        self.assertEqual(SLOWEST_SHARDS, record_job_seconds.slowest_shards_from_log(LOG))
        # A platform whose suites all ran whole has no shard to name, and one the log lacks is left out.
        self.assertEqual({"Linux": {}}, record_job_seconds.slowest_shards_from_log(f"{LINUX_1}ok 5.0s tests/a.py"))

    def test_a_shard_reported_twice_counts_at_its_mean_among_its_suite_s_shards(self) -> None:
        # As in the seconds: a weekly run's second interpreter reports a shard again, and one of the two may be retried.
        log = "\n".join(
            [
                f"{LEG_1}ok    4.0s tests/b.py [shard 1/3]",
                f"{LATEST}ok    8.0s tests/b.py [shard 1/3] (retried after status 0x80000004)",
                f"{LEG_2}ok    7.0s tests/b.py [shard 2/3]",
                f"{LEG_3}ok    0.0s tests/b.py [shard 3/3]",
            ]
        )
        self.assertEqual({"Windows": {"tests/b.py": 7.0}}, record_job_seconds.slowest_shards_from_log(log))

    def test_the_table_is_written_in_name_order_whatever_the_order_found(self) -> None:
        text = record_job_seconds.render_table(
            [9, 7],
            record_job_seconds.Recorded(
                {
                    "Windows": {"tests/b.py": 2.0, "static lint check": 1.5, "tests/a.py": 3.0},
                    "Linux": {"tests/a.py": 0.5},
                },
                {"Windows": {"tests/b.py": 1.2, "tests/a.py": 1.6}, "Linux": {}},
            ),
        )
        self.assertEqual(
            '{\n  "runs": [\n    7,\n    9\n  ],\n  "seconds": {\n    "Linux": {\n      "tests/a.py": 0.5\n    },\n'
            '    "Windows": {\n      "static lint check": 1.5,\n      "tests/a.py": 3.0,\n      "tests/b.py": 2.0\n'
            '    }\n  },\n  "slowest_shards": {\n    "Linux": {},\n    "Windows": {\n      "tests/a.py": 1.6,\n'
            '      "tests/b.py": 1.2\n    }\n  }\n}\n',
            text,
        )

    def test_a_time_json_cannot_hold_is_refused_at_the_table_by_name(self) -> None:
        for seconds in (float("nan"), float("inf")):
            with (
                self.subTest(seconds=seconds),
                self.assertRaisesRegex(JsonWriteRefused, "^the value holds NaN or an infinity"),
            ):
                record_job_seconds.render_table(
                    [7], record_job_seconds.Recorded({"Linux": {"tests/a.py": seconds}}, {})
                )

    def test_only_a_leg_s_three_field_ok_line_counts(self) -> None:
        # A line with the leg and the text but no step, and a line with a step but no leg, are no leg's result.
        log = "\n".join(
            [
                "Windows shard 1/4, Python 3.11\t2026-10-10T06:17:04Z ok   5.0s tests/a.py",
                "Another job\tRun repository validation\t2026-10-10T06:17:04Z ok   6.0s tests/a.py",
                f"{LEG_1}ok   1.0s tests/b.py",
            ]
        )
        self.assertEqual({"Windows": {"tests/b.py": 1.0}}, record_job_seconds.job_seconds_from_log(log))

    def test_seconds_in_other_digits_or_past_a_float_are_no_ok_line(self) -> None:
        # A digit class matched an Arabic-Indic digit, which float() reads, and 400 digits read as an infinity the
        # table's writer then refused with no handler.
        log = "\n".join(
            [
                f"{LEG_1}ok   {'9' * 400}s tests/a.py",
                f"{LEG_1}ok   \u0663.0s tests/a.py",
                f"{LEG_1}ok   1.{'9' * 400}s tests/a.py",
                f"{LEG_1}ok   {'1' * 10}s tests/a.py",
                f"{LEG_1}ok   1.{'1' * 10}s tests/a.py",
                f"{LEG_1}ok   1.0s tests/b.py",
            ]
        )
        self.assertEqual({"Windows": {"tests/b.py": 1.0}}, record_job_seconds.job_seconds_from_log(log))

    def test_seconds_of_nine_digits_on_each_side_of_the_point_are_read(self) -> None:
        log = f"{LEG_1}ok   {'1' * 9}.{'0' * 8}5s tests/a.py"
        self.assertEqual({"Windows": {"tests/a.py": 111111111.0}}, record_job_seconds.job_seconds_from_log(log))

    def test_seconds_keep_one_decimal_and_a_job_that_rounds_to_zero_is_dropped(self) -> None:
        log = "\n".join(
            [
                # Reported twice, the job counts at its mean, 1.25, which the table keeps to one decimal.
                f"{LEG_1}ok   1.0s tests/a.py",
                f"{LATEST}ok   1.5s tests/a.py",
                # Its mean, a thirtieth of a second, rounds to zero: a job's seconds are above zero or not recorded.
                f"{LEG_2}ok   0.1s tests/b.py",
                f"{LEG_3}ok   0.0s tests/b.py",
                f"{LEG_4}ok   0.0s tests/b.py",
                # Every job of a platform rounds to zero, so the platform has no seconds.
                f"{LINUX_1}ok   0.0s tests/b.py",
            ]
        )
        self.assertEqual({"Windows": {"tests/a.py": 1.2}}, record_job_seconds.job_seconds_from_log(log))

    def test_the_platforms_recorded_are_those_the_deal_reads(self) -> None:
        # Pinned against the literals: the platforms the deployer supports, by the names platform_support gives them.
        self.assertEqual(("Linux", "Windows", "macOS"), record_job_seconds.PLATFORMS)

    def test_a_job_takes_its_median_across_the_runs_that_report_it_on_its_platform(self) -> None:
        per_run = {
            1: {"Windows": {"tests/a.py": 10.0, "tests/b.py": 5.0}, "Linux": {"tests/a.py": 1.0}},
            2: {"Windows": {"tests/a.py": 80.0, "tests/b.py": 6.0}, "Linux": {"tests/a.py": 3.0}},
            3: {"Windows": {"tests/a.py": 12.0, "tests/b.py": 7.0}, "Linux": {"tests/a.py": 2.0}},
        }
        self.assertEqual(
            {"Windows": {"tests/a.py": 12.0, "tests/b.py": 6.0}, "Linux": {"tests/a.py": 2.0}},
            record_job_seconds.combine(per_run),
        )
        # An even count takes the middle pair's mean, rounded to the table's tenth.
        for second, expected in ((12.0, 11.0), (10.4, 10.2)):
            self.assertEqual(
                {"Linux": {"tests/a.py": expected}},
                record_job_seconds.combine({1: {"Linux": {"tests/a.py": 10.0}}, 2: {"Linux": {"tests/a.py": second}}}),
            )

    def test_a_job_seen_in_some_runs_takes_the_median_of_the_runs_that_have_it(self) -> None:
        per_run = {
            1: {"Windows": {"tests/a.py": 10.0}, "Linux": {"tests/new.py": 9.0}},
            2: {"Windows": {"tests/a.py": 20.0, "tests/new.py": 40.0}, "Linux": {}},
            3: {"Windows": {"tests/a.py": 30.0, "tests/new.py": 60.0}, "Linux": {"tests/new.py": 5.0}},
        }
        self.assertEqual(
            {"Windows": {"tests/a.py": 20.0, "tests/new.py": 50.0}, "Linux": {"tests/new.py": 7.0}},
            record_job_seconds.combine(per_run),
        )

    def test_a_job_the_newest_run_does_not_report_is_left_out(self) -> None:
        # A suite renamed after run 2, or removed: the old name is in the older runs only.
        per_run = {
            1: {"Windows": {"tests/old.py": 10.0, "tests/kept.py": 1.0}},
            2: {"Windows": {"tests/old.py": 12.0, "tests/kept.py": 2.0}},
            3: {"Windows": {"tests/renamed.py": 11.0, "tests/kept.py": 3.0}},
        }
        self.assertEqual(
            {"Windows": {"tests/renamed.py": 11.0, "tests/kept.py": 2.0}}, record_job_seconds.combine(per_run)
        )

    def test_a_median_keeps_one_decimal_and_a_run_without_the_platform_is_passed_over(self) -> None:
        per_run: dict[int, dict[str, dict[str, float]]] = {
            1: {"Windows": {"tests/a.py": 9.0}},
            2: {"Windows": {"tests/a.py": 1.0}, "Linux": {"tests/a.py": 1.0}},
            3: {"Windows": {"tests/a.py": 1.5}, "Linux": {"tests/a.py": 1.5}},
        }
        # Linux's median, 1.25, is of the two runs that report Linux, kept to one decimal.
        self.assertEqual(
            {"Windows": {"tests/a.py": 1.5}, "Linux": {"tests/a.py": 1.2}}, record_job_seconds.combine(per_run)
        )

    def test_the_newest_run_is_the_highest_id_whatever_the_order_given(self) -> None:
        per_run: dict[int, dict[str, dict[str, float]]] = {
            9: {"Linux": {"tests/new.py": 1.0}},
            3: {"Linux": {"tests/old.py": 1.0}},
            5: {"Linux": {}},
        }
        self.assertEqual({"Linux": {"tests/new.py": 1.0}}, record_job_seconds.combine(per_run))

    def test_a_log_is_complete_only_when_it_reports_every_leg_of_each_platform_s_matrix(self) -> None:
        self.assertEqual("", record_job_seconds.leg_problem(LOG))
        self.assertEqual("", record_job_seconds.leg_problem(log_of({"tests/a.py": 1.0})))
        self.assertEqual(
            "lacks Windows leg 3/4, 4/4", record_job_seconds.leg_problem(log_of({"tests/a.py": 1.0}, LEGS[:2]))
        )
        gap = log_of({"tests/a.py": 1.0}, (LEG_1, *LEGS[2:]))
        self.assertEqual("lacks Windows leg 2/4", record_job_seconds.leg_problem(gap))
        self.assertEqual("lacks Windows leg 1/4", record_job_seconds.leg_problem(log_of({"tests/a.py": 1.0}, LEGS[1:])))
        self.assertEqual(
            "lacks Linux leg 1/2",
            record_job_seconds.leg_problem(log_of({"tests/a.py": 1.0}, linux_legs=LINUX_LEGS[1:])),
        )
        self.assertEqual(
            "lacks Linux leg 2/2",
            record_job_seconds.leg_problem(log_of({"tests/a.py": 1.0}, linux_legs=LINUX_LEGS[:1])),
        )
        self.assertEqual(
            "names no one set of Linux legs", record_job_seconds.leg_problem(log_of({"tests/a.py": 1.0}, linux_legs=()))
        )
        self.assertEqual(
            "names no one set of Linux legs; names no one set of Windows legs; names no one set of macOS legs",
            record_job_seconds.leg_problem("no leg\tstep\ttext"),
        )
        # The unsharded job and the Linux legs in one log are two sets of Linux legs.
        self.assertEqual(
            "names no one set of Linux legs",
            record_job_seconds.leg_problem(f"{log_of({'tests/a.py': 1.0})}\n{UNSHARDED}ok 1.0s tests/a.py"),
        )
        # The aggregate job is no leg.
        self.assertEqual(set(), record_job_seconds.legs_seen(f"{AGGREGATE}ok 1.0s x"))

    def test_a_leg_under_the_name_it_had_before_the_rename_is_a_leg(self) -> None:
        old = log_of({"tests/a.py": 4.0, "tests/b.py": 2.5}, OLD_LEGS)
        windows = {leg for leg in record_job_seconds.legs_seen(old) if leg[0] == "Windows"}
        self.assertEqual({("Windows", index, 4) for index in range(1, 5)}, windows)
        self.assertEqual("", record_job_seconds.leg_problem(old))
        self.assertEqual(both({"tests/a.py": 4.0, "tests/b.py": 2.5}), record_job_seconds.job_seconds_from_log(old))
        self.assertEqual(
            "lacks Windows leg 4/4", record_job_seconds.leg_problem(log_of({"tests/a.py": 1.0}, OLD_LEGS[:3]))
        )
        self.assertEqual(("Windows", 2, 4), record_job_seconds.leg_of("Windows shard 2/4, Python 3.x"))
        self.assertEqual(("Windows", 3, 4), record_job_seconds.leg_of("Shard 3/4 on Python 3.11"))
        self.assertEqual(("Linux", 2, 2), record_job_seconds.leg_of("Linux shard 2/2, Python 3.11"))
        self.assertEqual(("Linux", 2, 2), record_job_seconds.leg_of("Validation on Linux, shard 2/2"))
        self.assertEqual(("macOS", 1, 2), record_job_seconds.leg_of("macOS shard 1/2, Python 3.11"))
        self.assertIsNone(record_job_seconds.leg_of("MacOS shard 1/2, Python 3.11"))

    def test_a_linux_leg_under_the_name_it_had_before_its_rename_is_a_leg(self) -> None:
        old = log_of({"tests/a.py": 40.0}, linux_legs=OLD_LINUX_LEGS)
        linux = {leg for leg in record_job_seconds.legs_seen(old) if leg[0] == "Linux"}
        self.assertEqual({("Linux", 1, 2), ("Linux", 2, 2)}, linux)
        self.assertEqual("", record_job_seconds.leg_problem(old))
        self.assertEqual(both({"tests/a.py": 40.0}), record_job_seconds.job_seconds_from_log(old))
        self.assertEqual(
            "lacks Linux leg 2/2",
            record_job_seconds.leg_problem(log_of({"tests/a.py": 1.0}, linux_legs=OLD_LINUX_LEGS[:1])),
        )

    def test_the_unsharded_linux_job_before_linux_was_dealt_is_its_one_leg(self) -> None:
        old = log_of({"tests/a.py": 40.0}, linux_legs=(UNSHARDED,), linux={"tests/a.py": 4.0})
        self.assertEqual(("Linux", 1, 1), record_job_seconds.leg_of("Validation on Linux"))
        self.assertIn(("Linux", 1, 1), record_job_seconds.legs_seen(old))
        self.assertEqual("", record_job_seconds.leg_problem(old))
        self.assertEqual(
            {"Windows": {"tests/a.py": 40.0}, "Linux": {"tests/a.py": 4.0}, "macOS": {"tests/a.py": 8.0}},
            record_job_seconds.job_seconds_from_log(old),
        )


class MainTests(unittest.TestCase):
    def run_main(self, arguments: list[str], stub: Stub) -> tuple[int, str, str, Path]:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return run_record(arguments, stub, Path(directory.name))

    def test_a_named_run_rewrites_the_table_from_its_logs(self) -> None:
        stub = Stub({"gh run view 38 --json": SUCCESS, "gh run view 38 --log": LOG})
        code, output, _, table = self.run_main(["38"], stub)
        self.assertEqual(0, code)
        # The run's state is asked for by the three fields it is judged by, as gh names them.
        self.assertIn(["gh", "run", "view", "38", "--json", "workflowName,status,conclusion"], stub.commands)
        self.assertEqual(
            {
                "runs": [38],
                "seconds": {"Linux": LINUX_SECONDS, "Windows": WINDOWS_SECONDS, "macOS": MACOS_SECONDS},
                "slowest_shards": SLOWEST_SHARDS,
            },
            json.loads(table.read_text(encoding="utf-8")),
        )
        self.assertIn(
            "Recorded Linux 3 jobs and policy checks, 20.5 seconds; Windows 4 jobs and policy checks, 89.3 seconds; "
            "macOS 3 jobs and policy checks, 15.0 seconds, as the median of 1 run (38) in",
            output,
        )
        # Line feeds on every platform, so a rerun on another machine changes only the seconds.
        self.assertNotIn(b"\r", table.read_bytes())

    @unittest.skipIf(
        sys.platform == "win32", "a symbolic link needs a privilege there, and only work on this repository runs this"
    )
    def test_a_link_at_a_folder_on_the_way_to_the_table_is_refused_and_nothing_is_written_through_it(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root, elsewhere = Path(directory.name) / "checkout", Path(directory.name) / "elsewhere"
        (root / "tests").mkdir(parents=True)
        elsewhere.mkdir()
        (root / "tests" / "validation").symlink_to(elsewhere, target_is_directory=True)
        stub = Stub({"gh run view 38 --json": SUCCESS, "gh run view 38 --log": LOG})
        with self.assertRaisesRegex(OSError, "validation is a link, which a write of a tracked file never goes"):
            run_record(["38"], stub, root)
        self.assertEqual([], list(elsewhere.iterdir()))

    @unittest.skipIf(
        sys.platform == "win32", "a symbolic link needs a privilege there, and only work on this repository runs this"
    )
    def test_a_link_to_nothing_in_the_tables_place_is_replaced_and_never_followed(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        folder = Path(directory.name)
        nowhere = folder / "nowhere.json"
        (folder / record_job_seconds.TABLE_PATH).parent.mkdir(parents=True)
        (folder / record_job_seconds.TABLE_PATH).symlink_to(nowhere)
        stub = Stub({"gh run view 38 --json": SUCCESS, "gh run view 38 --log": LOG})
        code, _, _, table = run_record(["38"], stub, folder)
        self.assertEqual(0, code)
        self.assertFalse(table.is_symlink())
        self.assertEqual(atomic_file.TRACKED_FILE_MODE, stat.S_IMODE(table.stat().st_mode))
        self.assertEqual([38], json.loads(table.read_text(encoding="utf-8"))["runs"])
        self.assertFalse(os.path.lexists(nowhere))

    def test_named_runs_are_combined_by_median_and_recorded_by_id(self) -> None:
        stub = runs_stub(
            {
                30: log_of({"tests/a.py": 10.0, "tests/b.py": 4.0}),
                20: log_of({"tests/a.py": 90.0, "tests/b.py": 6.0}),
                10: log_of({"tests/a.py": 14.0, "tests/b.py": 5.0}),
            }
        )
        code, output, _, table = self.run_main(["30", "20", "10", "20"], stub)
        self.assertEqual(0, code)
        self.assertEqual(
            {
                "runs": [10, 20, 30],
                "seconds": both({"tests/a.py": 14.0, "tests/b.py": 5.0}),
                "slowest_shards": NO_SHARDS,
            },
            json.loads(table.read_text(encoding="utf-8")),
        )
        self.assertIn(
            "Recorded Linux 2 jobs and policy checks, 1.9 seconds; Windows 2 jobs and policy checks, 19.0 seconds; "
            "macOS 2 jobs and policy checks, 3.8 seconds, as the median of 3 runs (10, 20, 30) in",
            output,
        )
        self.assertFalse(any(command[:3] == ["gh", "run", "list"] for command in stub.commands))

    def test_the_slowest_shard_recorded_is_the_median_of_each_run_s_slowest_whatever_the_shard_count(self) -> None:
        # The slowest shard is another shard from run to run, and the newest run deals the suite in more of them.
        shards = {
            1: {"tests/a.py [shard 1/2]": 50.0, "tests/a.py [shard 2/2]": 90.0},
            2: {"tests/a.py [shard 1/2]": 70.0, "tests/a.py [shard 2/2]": 40.0},
            3: {"tests/a.py [shard 1/3]": 30.0, "tests/a.py [shard 2/3]": 60.0, "tests/a.py [shard 3/3]": 20.0},
        }
        stub = runs_stub({run: log_of(seconds) for run, seconds in shards.items()})
        code, _, _, table = self.run_main(["1", "2", "3"], stub)
        self.assertEqual(0, code)
        recorded = json.loads(table.read_text(encoding="utf-8"))
        self.assertEqual(both({"tests/a.py": 70.0}), recorded["slowest_shards"])
        self.assertEqual(both({"tests/a.py": 110.0}), recorded["seconds"])

    def test_a_job_some_runs_lack_takes_the_median_of_the_runs_that_have_it(self) -> None:
        stub = runs_stub(
            {
                1: log_of({"tests/a.py": 10.0}),
                2: log_of({"tests/a.py": 20.0, "tests/new.py": 8.0}),
                3: log_of({"tests/a.py": 30.0, "tests/new.py": 12.0}),
            }
        )
        code, _, _, table = self.run_main(["1", "2", "3"], stub)
        self.assertEqual(0, code)
        seconds = json.loads(table.read_text(encoding="utf-8"))["seconds"]
        self.assertEqual(both({"tests/a.py": 20.0, "tests/new.py": 10.0}), seconds)

    def test_runs_from_both_sides_of_the_legs_rename_are_combined(self) -> None:
        stub = runs_stub(
            {
                1: log_of({"tests/a.py": 10.0, "tests/b.py": 3.0}, OLD_LEGS),
                2: log_of({"tests/a.py": 30.0, "tests/b.py": 5.0}, OLD_LEGS),
                3: log_of({"tests/a.py": 20.0, "tests/b.py": 4.0}),
                4: log_of({"tests/a.py": 50.0, "tests/b.py": 9.0}),
                5: log_of({"tests/a.py": 40.0, "tests/b.py": 6.0}),
            }
        )
        code, output, errors, table = self.run_main(["1", "2", "3", "4", "5"], stub)
        self.assertEqual((0, ""), (code, errors))
        self.assertEqual(
            {
                "runs": [1, 2, 3, 4, 5],
                "seconds": both({"tests/a.py": 30.0, "tests/b.py": 5.0}),
                "slowest_shards": NO_SHARDS,
            },
            json.loads(table.read_text(encoding="utf-8")),
        )
        self.assertIn("as the median of 5 runs (1, 2, 3, 4, 5)", output)

    def test_runs_from_both_sides_of_the_linux_legs_split_are_combined(self) -> None:
        unsharded = (UNSHARDED,)
        stub = runs_stub(
            {
                1: log_of({"tests/a.py": 10.0}, linux_legs=unsharded, linux={"tests/a.py": 1.0, "tests/gone.py": 1.0}),
                2: log_of({"tests/a.py": 10.0}, linux_legs=unsharded, linux={"tests/a.py": 3.0}),
                3: log_of({"tests/a.py": 10.0}, linux={"tests/a.py": 2.0}),
            }
        )
        code, _, errors, table = self.run_main(["1", "2", "3"], stub)
        self.assertEqual((0, ""), (code, errors))
        self.assertEqual(
            {"Linux": {"tests/a.py": 2.0}, "Windows": {"tests/a.py": 10.0}, "macOS": {"tests/a.py": 2.0}},
            json.loads(table.read_text(encoding="utf-8"))["seconds"],
        )

    def test_runs_from_both_sides_of_the_linux_legs_rename_are_combined(self) -> None:
        stub = runs_stub(
            {
                1: log_of({"tests/a.py": 10.0}, linux_legs=OLD_LINUX_LEGS, linux={"tests/a.py": 1.0}),
                2: log_of({"tests/a.py": 10.0}, linux_legs=OLD_LINUX_LEGS, linux={"tests/a.py": 3.0}),
                3: log_of({"tests/a.py": 10.0}, linux={"tests/a.py": 2.0}),
            }
        )
        code, _, errors, table = self.run_main(["1", "2", "3"], stub)
        self.assertEqual((0, ""), (code, errors))
        self.assertEqual(
            {"Linux": {"tests/a.py": 2.0}, "Windows": {"tests/a.py": 10.0}, "macOS": {"tests/a.py": 2.0}},
            json.loads(table.read_text(encoding="utf-8"))["seconds"],
        )

    def test_a_job_renamed_or_removed_after_the_older_runs_is_not_recorded(self) -> None:
        stub = runs_stub(
            {
                1: log_of({"tests/old.py": 10.0, "tests/gone.py": 3.0, "tests/kept.py": 5.0}),
                2: log_of({"tests/renamed.py": 11.0, "tests/kept.py": 7.0}),
            }
        )
        code, _, _, table = self.run_main(["1", "2"], stub)
        self.assertEqual(0, code)
        seconds = json.loads(table.read_text(encoding="utf-8"))["seconds"]
        self.assertEqual(both({"tests/renamed.py": 11.0, "tests/kept.py": 6.0}), seconds)

    def test_without_runs_the_latest_successful_main_push_runs_are_read(self) -> None:
        stub = runs_stub({43: LOG, 42: LOG, 41: LOG})
        stub.answers["gh run list"] = json.dumps([{"databaseId": 43}, {"databaseId": 42}, {"databaseId": 41}])
        code, output, _, table = self.run_main([], stub)
        self.assertEqual(0, code)
        self.assertEqual([41, 42, 43], json.loads(table.read_text(encoding="utf-8"))["runs"])
        self.assertIn("as the median of 3 runs (41, 42, 43)", output)
        listing = stub.commands[0]
        # The default count is pinned here against the literal, not the constant under test.
        for option, value in (
            ("--workflow", "validate.yml"),
            ("--branch", "main"),
            ("--event", "push"),
            ("--status", "success"),
            ("--limit", "6"),  # one more than the count, so a cut shows
        ):
            self.assertEqual(value, listing[listing.index(option) + 1])

    def test_a_listing_with_more_runs_than_the_count_keeps_the_newest(self) -> None:
        listed = json.dumps([{"databaseId": number} for number in (9, 8, 7)])
        asked: list[list[str]] = []

        def run(arguments: Sequence[str]) -> CommandResult:
            asked.append(list(arguments))
            return CommandResult(0, listed, "")

        self.assertEqual([9, 8], record_job_seconds.latest_runs(GitHubClient(run), 2))
        self.assertEqual(
            [
                [
                    "gh",
                    "run",
                    "list",
                    "--workflow",
                    "validate.yml",
                    "--branch",
                    "main",
                    "--event",
                    "push",
                    "--status",
                    "success",
                    "--json",
                    "databaseId",
                    "--limit",
                    "3",
                ]
            ],
            [[Path(part).stem if index == 0 else part for index, part in enumerate(call)] for call in asked],
        )

    def test_count_sets_how_many_of_the_latest_runs_are_listed(self) -> None:
        stub = runs_stub({50: LOG})
        stub.answers["gh run list"] = json.dumps([{"databaseId": 50}])
        code, _, _, _ = self.run_main(["--count", "1"], stub)
        self.assertEqual(0, code)
        self.assertEqual("2", stub.commands[0][stub.commands[0].index("--limit") + 1])
        # int() read "1_0" as 10 and an Arabic-Indic three as 3, as a count and as a run's ID.
        for option, value in (
            ("--count", "0"),
            ("--count", "-2"),
            ("--count", "1_0"),
            ("--count", chr(0x0663)),
            ("runs", "0"),
            ("runs", "3_8"),
            ("runs", chr(0x0663)),
        ):
            stub = Stub({})
            arguments = [f"--count={value}"] if option == "--count" else ["--", value]
            with self.subTest(option=option, value=ascii(value)), self.assertRaises(SystemExit) as raised:
                run_record(arguments, stub, Path(self.enterContext(tempfile.TemporaryDirectory())))
            self.assertEqual(2, raised.exception.code)
            self.assertEqual([], stub.commands)

    def test_one_refused_run_among_good_ones_refuses_the_record(self) -> None:
        stub = runs_stub({1: LOG, 3: LOG})
        stub.answers["gh run view 2 --json"] = json.dumps(
            {"workflowName": "Validation", "status": "completed", "conclusion": "failure"}
        )
        code, _, errors, table = self.run_main(["1", "2", "3"], stub)
        self.assertEqual((2, False), (code, table.exists()))
        self.assertIn("run 2 is 'Validation', completed, failure", errors)

    def test_a_successful_run_whose_log_lacks_a_leg_is_refused(self) -> None:
        # A rerun of one failed leg ends successful but may log only the legs of its last attempt.
        stub = runs_stub({7: log_of({"tests/a.py": 1.0, "tests/b.py": 2.0}, LEGS[:3])})
        code, _, errors, table = self.run_main(["7"], stub)
        self.assertEqual((2, False), (code, table.exists()))
        self.assertIn("run 7's log lacks Windows leg 4/4", errors)

    def test_a_successful_run_whose_log_lacks_a_platform_is_refused(self) -> None:
        stub = runs_stub({7: log_of({"tests/a.py": 1.0}, linux_legs=())})
        code, _, errors, table = self.run_main(["7"], stub)
        self.assertEqual((2, False), (code, table.exists()))
        self.assertIn("run 7's log names no one set of Linux legs", errors)

    def test_a_pull_requests_own_run_whose_macos_legs_skipped_is_refused(self) -> None:
        # A pull request's own run skips the macOS legs, so its log has none of them, only the scope job that said so,
        # which is no leg; the record is taken from main's push runs, where they run.
        log = log_of({"tests/a.py": 1.0}, macos_legs=())
        stub = runs_stub({7: f"Legs to run\tSay whether the macOS legs run\tmacos=false\n{log}"})
        code, _, errors, table = self.run_main(["7"], stub)
        self.assertEqual((2, False), (code, table.exists()))
        self.assertIn("run 7's log names no one set of macOS legs", errors)

    def test_a_run_whose_log_gh_no_longer_holds_refuses_the_record_and_names_the_run(self) -> None:
        stub = runs_stub({1: LOG})
        stub.answers["gh run view 2 --json"] = SUCCESS
        stub.answers["gh run view 2 --log"] = 1
        code, _, errors, table = self.run_main(["1", "2"], stub)
        self.assertEqual((2, False), (code, table.exists()))
        self.assertIn("ERROR: cannot read the validate runs", errors)
        self.assertIn("Not Found", errors)

    def test_a_run_gh_cannot_read_or_with_no_passing_jobs_writes_nothing(self) -> None:
        code, _, errors, table = self.run_main(["5"], Stub({"gh run view 5": 1}))
        self.assertEqual((2, False), (code, table.exists()))
        self.assertIn("ERROR: cannot read the validate runs", errors)
        code, _, errors, table = self.run_main([], Stub({"gh run list": "[]"}))
        self.assertEqual((2, False), (code, table.exists()))
        self.assertIn("no successful push run of validate.yml on main", errors)
        # Every leg ran, and none printed a job's seconds, as a run without -v does.
        nothing = "\n".join(f"{leg}nothing printed" for leg in (*LEGS, *LINUX_LEGS, *MACOS_LEGS))
        quiet = Stub({"gh run view 6 --json": SUCCESS, "gh run view 6 --log": nothing})
        code, _, errors, table = self.run_main(["6"], quiet)
        self.assertEqual((2, False), (code, table.exists()))
        self.assertIn(
            "run 6's Linux and Windows and macOS legs reported no passing jobs; run validation with -v", errors
        )
        # One platform's legs printed theirs and the other's did not.
        half = log_of({"tests/a.py": 1.0}, linux={})
        code, _, errors, table = self.run_main(
            ["4"], Stub({"gh run view 4 --json": SUCCESS, "gh run view 4 --log": half})
        )
        self.assertEqual((2, False), (code, table.exists()))
        self.assertIn("run 4's Linux legs reported no passing jobs", errors)

    def test_an_answer_missing_a_field_is_runs_it_could_not_read_with_exit_2(self) -> None:
        cases = {
            "a listed run without its ID": ([], {"gh run list": json.dumps([{"id": 43}])}, "gh run list[0] must be "),
            "a listed run ID that is text": (
                [],
                {"gh run list": json.dumps([{"databaseId": "43"}])},
                "gh run list[0].databaseId must be an integer",
            ),
            "a listed run that is no object": ([], {"gh run list": json.dumps([43])}, "gh run list[0] must be "),
            "a run's state that is no object": (["7"], {"gh run view 7 --json": "[]"}, "gh run view 7 must be "),
        }
        for name, (arguments, answers, message) in cases.items():
            with self.subTest(name):
                code, output, errors, table = self.run_main(arguments, Stub(dict(answers)))
                self.assertEqual((2, "", False), (code, output, table.exists()), errors)
                self.assertTrue(errors.startswith(f"ERROR: cannot read the validate runs: {message}"), errors)

    def test_the_table_it_writes_is_the_one_validation_reads(self) -> None:
        self.assertEqual(Path("tests/validation/job_seconds.json"), record_job_seconds.TABLE_PATH)
        self.assertTrue((record_job_seconds.REPOSITORY_ROOT / record_job_seconds.TABLE_PATH).is_file())

    def test_the_release_procedure_refreshes_the_table_before_tagging(self) -> None:
        text = (record_job_seconds.REPOSITORY_ROOT / "docs" / "releasing.md").read_text(encoding="utf-8")
        before_tagging = markdown_section(text, "## Before tagging")
        assert before_tagging is not None
        self.assertIn("python -B tools/record_job_seconds.py", before_tagging)
        self.assertIn("python -B tools/record_job_seconds.py --legs", before_tagging)


@pytest.mark.parametrize(
    "job",
    [
        "Shard 1/4, Python 3.11",
        "Windows shard 1/4 on Python 3.11",
        "windows shard 1/4, Python 3.11",
        "linux shard 1/2, Python 3.11",
        "Linux shard 1/2",
        "Linux shard 1/2, Python",
        "Linux shard 1/2 Python 3.11",
        "Validation on Linux shard 1/2",
        "validation on Linux, shard 1/2",
        "Linux shard 1/2 on Python 3.11",
        "Validation on Linux, shard 1/2, Python 3.11",
        "Validation on Windows",
        "Validation",
        "Shard 1/4 on 3.11",
    ],
)
def test_a_near_miss_of_a_shape_the_workflow_gave_its_legs_is_no_leg(job: str) -> None:
    # Only the shapes the workflow gave its legs: a near miss is no leg.
    assert record_job_seconds.leg_of(job) is None


@pytest.mark.parametrize(
    "log",
    [
        pytest.param(f"{AGGREGATE}ok    1.0s tests/a.py", id="the aggregate job"),
        pytest.param(
            "Shard 1/4, Python 3.11\tRun repository validation\t2026-10-10T06:17:04Z ok 1.0s tests/a.py",
            id="a near miss of a leg",
        ),
        pytest.param("", id="empty"),
    ],
)
def test_a_run_whose_log_names_no_leg_by_any_name_is_refused_for_that_cause(log: str, tmp_path: Path) -> None:
    code, _, errors, table = run_record(["8"], runs_stub({8: log}), tmp_path)
    assert (code, table.exists()) == (2, False)
    assert "run 8's log names no job as a leg" in errors
    # The message names the shapes it looked for, and blames no missing -v.
    assert "`Windows shard <n>/<count>, Python <version>`" in errors
    assert "`Shard <n>/<count> on Python <version>`" in errors
    assert "`Linux shard <n>/<count>, Python <version>`" in errors
    assert "`Validation on Linux, shard <n>/<count>`" in errors
    assert "`Validation on Linux`" in errors
    assert "-v" not in errors


@pytest.mark.parametrize(
    "state",
    [
        pytest.param({"workflowName": "Validation", "status": "completed", "conclusion": "failure"}, id="failure"),
        # A cancelled leg ends the run as cancelled.
        pytest.param({"workflowName": "Validation", "status": "completed", "conclusion": "cancelled"}, id="cancelled"),
        pytest.param({"workflowName": "Validation", "status": "in_progress", "conclusion": ""}, id="in progress"),
        pytest.param(
            {"workflowName": "Deployment Smoke Test", "status": "completed", "conclusion": "success"},
            id="another workflow",
        ),
        # A run from before the workflow was renamed carries its old name.
        pytest.param({"workflowName": "Validate", "status": "completed", "conclusion": "success"}, id="the old name"),
    ],
)
def test_a_run_that_did_not_pass_or_is_another_workflow_is_refused_and_the_table_is_left_alone(
    state: dict[str, str], tmp_path: Path
) -> None:
    stub = Stub({"gh run view 9 --json": json.dumps(state)})
    code, _, errors, table = run_record(["9"], stub, tmp_path)
    assert code == 2
    assert "record from completed, successful Validation runs" in errors
    assert not table.exists()
    assert not any("--log" in command for command in stub.commands)


def api_job(name: str, waited: int, ran: int, start: int = 0) -> dict[str, object]:
    """One job as GitHub's jobs endpoint lists it: created `start` minutes into an hour, then started and completed
    after `waited` and `ran` minutes more."""
    created, started = start, start + waited
    minutes = {"created_at": created, "started_at": started, "completed_at": started + ran}
    return {"name": name, **{key: f"2026-12-25T10:{minute:02}:00Z" for key, minute in minutes.items()}}


def legs_of(linux: tuple[int, int], windows: tuple[int, int], macos: tuple[int, int]) -> list[dict[str, object]]:
    """A run's jobs: one Linux leg, two Windows legs, the second a minute shorter, and one macOS leg, each at its
    platform's minutes waited and ran, beside the job that requires them."""
    waited, ran = windows
    return [
        api_job("Linux shard 1/1, Python 3.14", *linux),
        api_job("Windows shard 1/2, Python 3.14", waited, ran),
        api_job("Windows shard 2/2, Python 3.14", waited, ran - 1),
        api_job("macOS shard 1/1, Python 3.14", *macos),
        api_job("Validation", 0, 1, start=58),
    ]


LISTING = "gh run list --workflow validate.yml --status success --json databaseId,attempt,headBranch"
MAIN_LISTING = f"{LISTING} --branch main --event push --limit"
PULL_LISTING = f"{LISTING} --event pull_request --limit"
CLOSING = "Pull requests' own runs are left out: they start no macOS leg, and their legs wait for runners too."


def listed(run: int, branch: str = "main", attempt: int = 1) -> dict[str, object]:
    return {"databaseId": run, "attempt": attempt, "headBranch": branch}


def legs_stub(
    main: Sequence[dict[str, object]], pulls: Sequence[dict[str, object]], jobs: dict[int, list[dict[str, object]]]
) -> Stub:
    """gh's two listings, and each run's jobs on two pages, as `--slurp` gives them."""
    answers: dict[str, str | int] = {MAIN_LISTING: json.dumps(main), PULL_LISTING: json.dumps(pulls)}
    for run, listing in jobs.items():
        command = f"gh api --paginate --slurp repos/{{owner}}/{{repo}}/actions/runs/{run}/jobs?per_page=100"
        answers[command] = json.dumps([{"jobs": listing[:2]}, {"jobs": listing[2:]}])
    return Stub(answers)


def test_the_legs_report_gives_each_platform_s_wait_run_time_and_last_finishes_for_trains_and_main(
    tmp_path: Path,
) -> None:
    train = "chore/merge-train-"
    stub = legs_stub(
        [listed(20)],
        # A pull request's own run lies between the trains.
        [listed(12, f"{train}3"), listed(99, "fix/one"), listed(11, f"{train}2"), listed(10, f"{train}1")],
        {
            20: legs_of((0, 10), (0, 20), (1, 19)),
            # Its Windows legs end last at 22 minutes.
            12: legs_of((0, 15), (2, 20), (0, 18)),
            # Its macOS leg ends last at 32.
            11: legs_of((1, 16), (0, 24), (12, 20)),
            # A Windows and a macOS leg both end at 22, so each platform finished last.
            10: legs_of((4, 17), (0, 22), (3, 19)),
        },
    )
    code, output, errors, table = run_record(["--legs"], stub, tmp_path)
    assert (code, errors) == (0, "")
    assert output.splitlines() == [
        "merge trains, 3 runs",
        "  Linux: waited 1.0 minutes at the median, 4.0 at most; ran 16.0, 17.0 at most; finished last in 0",
        "  Windows: waited 0.0 minutes at the median, 2.0 at most; ran 21.5, 24.0 at most; finished last in 2",
        "  macOS: waited 3.0 minutes at the median, 12.0 at most; ran 19.0, 20.0 at most; finished last in 2",
        "main, 1 run",
        "  Linux: waited 0.0 minutes at the median, 0.0 at most; ran 10.0, 10.0 at most; finished last in 0",
        "  Windows: waited 0.0 minutes at the median, 0.0 at most; ran 19.5, 20.0 at most; finished last in 1",
        "  macOS: waited 1.0 minutes at the median, 1.0 at most; ran 19.0, 19.0 at most; finished last in 1",
        CLOSING,
    ]
    assert not table.exists()


def test_the_legs_report_names_each_run_it_leaves_out_and_reads_no_jobs_of_a_rerun(tmp_path: Path) -> None:
    whole = legs_of((0, 10), (0, 20), (0, 15))
    stub = legs_stub([listed(22), listed(21, attempt=2), listed(20)], [], {22: whole, 20: whole[:3]})
    code, output, _, _ = run_record(["--legs"], stub, tmp_path)
    assert code == 0
    assert output.splitlines() == [
        "merge trains, 0 runs",
        "main, 1 run",
        "  Linux: waited 0.0 minutes at the median, 0.0 at most; ran 10.0, 10.0 at most; finished last in 0",
        "  Windows: waited 0.0 minutes at the median, 0.0 at most; ran 19.5, 20.0 at most; finished last in 1",
        "  macOS: waited 0.0 minutes at the median, 0.0 at most; ran 15.0, 15.0 at most; finished last in 0",
        "  left out run 21, which passed on attempt 2",
        "  left out run 20, whose job list names no one set of macOS legs",
        CLOSING,
    ]


def test_the_legs_report_reads_the_newest_ten_runs_of_each_kind_or_count(tmp_path: Path) -> None:
    trains = [listed(run, f"chore/merge-train-{run}") for run in range(130, 100, -1)]
    mains = [listed(run) for run in range(230, 200, -1)]
    jobs = {run: legs_of((0, 1), (0, 2), (0, 3)) for run in (*range(101, 131), *range(201, 231))}
    for arguments, count in (([], 10), (["--count", "2"], 2)):
        stub = legs_stub(mains, trains, jobs)
        code, output, _, _ = run_record(["--legs", *arguments], stub, tmp_path)
        assert code == 0
        assert [line for line in output.splitlines() if line.endswith(" runs")] == [
            f"merge trains, {count} runs",
            f"main, {count} runs",
        ]
        read = [int(command[-1].split("/runs/")[1].split("/")[0]) for command in stub.commands if command[1] == "api"]
        assert read == [*range(130, 130 - count, -1), *range(230, 230 - count, -1)]
        # Trains are found among the pull requests' newest runs, since GitHub lists no branch by its start.
        listings = [" ".join(command) for command in stub.commands if command[1] == "run"]
        assert listings == [f"{PULL_LISTING} 301", f"{MAIN_LISTING} {count + 1}"]


def test_a_leg_github_says_started_before_it_was_created_waited_for_nothing(tmp_path: Path) -> None:
    jobs = legs_of((0, 10), (0, 20), (0, 15))
    jobs[0]["created_at"] = "2026-12-25T10:01:00Z"
    _, output, _, _ = run_record(["--legs"], legs_stub([listed(20)], [], {20: jobs}), tmp_path)
    assert "  Linux: waited 0.0 minutes at the median, 0.0 at most; ran 10.0" in output


def test_a_leg_s_time_with_an_offset_or_a_fraction_is_read_as_the_moment_it_names(tmp_path: Path) -> None:
    jobs = legs_of((0, 10), (0, 20), (0, 15))
    # Four minutes after the leg was created at 10:00Z, and sixteen and a half after that.
    jobs[0].update({"started_at": "2026-12-25T12:04:00+02:00", "completed_at": "2026-12-25T10:20:30.5Z"})
    code, output, errors, _ = run_record(["--legs"], legs_stub([listed(20)], [], {20: jobs}), tmp_path)
    assert (code, errors) == (0, "")
    assert "  Linux: waited 4.0 minutes at the median, 4.0 at most; ran 16.5, 16.5 at most" in output


@pytest.mark.parametrize(
    ("job", "reason"),
    [
        ({"created_at": None}, "created_at"),
        ({"started_at": "2026-12-25"}, "started_at"),
        ({"started_at": "2026-12-25T10:01:00"}, "started_at"),
        ({"completed_at": "2026-12-25T10:61:00Z"}, "completed_at"),
        ({"name": 3}, "name"),
    ],
)
def test_a_job_of_another_shape_ends_the_legs_report_as_runs_it_could_not_read(
    job: dict[str, object], reason: str, tmp_path: Path
) -> None:
    jobs = legs_of((0, 10), (0, 20), (0, 15))
    jobs[0].update(job)
    code, output, errors, _ = run_record(["--legs"], legs_stub([listed(20)], [], {20: jobs}), tmp_path)
    assert (code, output) == (2, "")
    assert errors.startswith("ERROR: cannot read the validate runs: ")
    assert reason in errors


def test_the_legs_report_takes_no_run_ids() -> None:
    stub = Stub({})
    errors = io.StringIO()
    with contextlib.redirect_stderr(errors), pytest.raises(SystemExit) as raised:
        record_job_seconds.main(["--legs", "7"], client=GitHubClient(runner=stub))
    assert raised.value.code == 2
    assert "--legs reads the newest runs, so it takes no run IDs" in errors.getvalue()
    assert stub.commands == []
