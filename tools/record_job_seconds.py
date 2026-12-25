"""Record what each validation job and policy check took on CI's runners, from several completed validate runs' logs,
or report how long the workflow's legs waited and ran.

Usage:
  python tools/record_job_seconds.py [--count N] [RUN_ID ...]
  python tools/record_job_seconds.py --legs [--count N]

tests/run_validation.py deals its jobs and its policy checks across the validate workflow's legs on each platform by
that platform's table in tests/validation/job_seconds.json, so each leg gets about the same seconds of work; a job's
cost differs between platforms by up to an order of magnitude, so each platform's legs, Windows, Linux, and macOS, are
dealt by their own platform's seconds.
One run's job times differ a lot from the next run's, so this script rewrites that table from several runs and takes
each job's median on each platform: it reads the logs of every leg of each run through `gh run view --log`, takes each
`ok <seconds>s <job>` line the runner printed on a leg, a job's from the pool and a policy check's, named by its
unittest ID, from the policy report, with the pool's note on a job it retried left off the job's name, and sums a
suite's shards under the suite's path. It also records each sharded suite's slowest shard, the median across the runs of
each run's slowest, which validation holds to a share of the time a job may run. A line whose seconds round to none
records nothing, so a policy check that took under a twentieth of a second is dealt as one with no entry. A Windows leg
is read under its name or the one it had before the Linux job joined the required check, and a Linux leg under its name,
the one it had before it was named as the Windows legs are, or as the one leg of the job that ran every job unsharded
before Linux was dealt, and a macOS leg under its name, so the median spans each rename. A job a run reports more than
once on a platform, as a weekly run's second interpreter and second validation step do, counts at its mean within that
run.
RUN_ID names the runs to read; without any, the latest successful push runs of validate.yml on main are read,
DEFAULT_RUN_COUNT of them or --count. The newest run decides which jobs each platform's table names: a job it does not
report, such as a suite since renamed or removed, is left out, and a job it reports that older runs lack takes the
median of the runs that have it. A run that is not a completed, successful run of the Validation workflow is refused,
since a failed or cancelled run leaves jobs out; so is a successful run whose log names no job as a leg under any
name, one whose log lacks a platform or a leg, as a rerun of one failed leg can leave, and a run whose log gh cannot
read, such as one past the retention period. One refused run refuses the record and the table is left alone. The
release procedure in docs/releasing.md runs it before tagging, and a pull request that changes how many legs a
platform has runs it too, as its "Validation legs" step says, so the legs are rebalanced from main's push runs, never
by a pull request's live timings.

With --legs it writes nothing. It reads the newest successful merge train runs and main push runs, DEFAULT_LEG_RUNS of
each or --count, and prints for each platform how long its legs waited for a runner, how long they ran, and in how many
runs one of them was the last to finish. It names each run it leaves out: one that passed only when run again, whose
legs' times are not one run's, and one that lacks a leg. It recommends no leg count: the platforms' legs share one
limit on the account's concurrent jobs, so the best count depends on how many pull requests are open.

Exit status:
  0  the table was written, or the legs were reported
  1  a last line FAILED <reason>
  2  a usage error, or an ERROR: line when the runs could not be read
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import functools
import re
import statistics
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import atomic_file
import json_writer
import whole_number
from github_client import GitHubClient, GitHubError, subprocess_runner
from text_lines import program_lines
from typed_fields import FieldError, FieldReader

from deployer import platform_support
from tools.mutation_gate import MERGE_TRAIN_BRANCH

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
TABLE_PATH = Path("tests/validation/job_seconds.json")
WORKFLOW_FILE = "validate.yml"
WORKFLOW_NAME = "Validation"
# The runs the table is taken from when none are named: five, so the median ignores the two slowest and the two fastest
# readings of a job (a contended runner, a cold cache) while the runs stay recent enough that their logs are still held
# and their jobs are the ones the next release runs.
DEFAULT_RUN_COUNT = 5
# The runs of each kind --legs reads: about a day's, so one slow runner moves no median.
DEFAULT_LEG_RUNS = 10
# The newest successful pull request runs --legs looks for merge trains among, since GitHub lists no branch by how it
# starts.
PULL_REQUEST_RUNS = 300
# The line job_pool.status_line writes, which the pool prints for each job and the runner for each policy check, read
# here for one that passed, after the timestamp gh puts before every log line: its seconds in
# ASCII digits, at most SECONDS_DIGITS before the point, since a regular expression's digit class also matches every
# Unicode decimal digit and a float of more digits than that is an infinity no JSON file can hold.
SECONDS_DIGITS = 9
OK_LINE = re.compile(rf"^\S+ ok +([0-9]{{1,{SECONDS_DIGITS}}}(?:\.[0-9]{{1,{SECONDS_DIGITS}}})?)s (.+?)\s*$")
# The note job_pool.py puts after the label of a job it started once more after a termination, as in
# `ok 12.0s tests/a.py [shard 1/3] (retried after status 0x80000004)`: no part of the job's name.
RETRY_NOTE = re.compile(r" \(retried after status [^()]+\)$")
# Reads gh's answers; one of another shape raises FieldError, which main ends as runs it could not read.
READ = FieldReader()
SHARD_SUFFIX = re.compile(r" \[shard \d+/\d+\]$")
# A leg's name in the log, from the workflow's matrix job names, by platform: on Windows `Windows shard <shard>, Python
# <version>`, and before the Linux job joined the required check, `Shard <shard> on Python <version>`; on Linux
# `Linux shard <shard>, Python <version>`, and before it was named as the Windows legs are, `Validation on Linux,
# shard <shard>`; on macOS `macOS shard <shard>, Python <version>`. So the median of the latest runs spans each
# rename.
LEG_NAMES = (
    ("Windows", re.compile(r"^Windows shard (\d+)/(\d+), Python ")),
    ("Windows", re.compile(r"^Shard (\d+)/(\d+) on Python ")),
    ("Linux", re.compile(r"^Linux shard (\d+)/(\d+), Python ")),
    ("Linux", re.compile(r"^Validation on Linux, shard (\d+)/(\d+)$")),
    ("macOS", re.compile(r"^macOS shard (\d+)/(\d+), Python ")),
)
# Before Linux was dealt, one job of this name ran every job there unsharded: one leg of one.
UNSHARDED_LEGS = {"Validation on Linux": "Linux"}
LEG_SHAPES = (
    "`Windows shard <n>/<count>, Python <version>`, `Shard <n>/<count> on Python <version>`, "
    "`Linux shard <n>/<count>, Python <version>`, `Validation on Linux, shard <n>/<count>`, `Validation on Linux`, or "
    "`macOS shard <n>/<count>, Python <version>`"
)
# The platforms the table records, one table each: those the deployer supports, by the names the deal reads.
PLATFORMS = tuple(sorted(platform_support.SUPPORTED_PLATFORMS.values()))


INT_PARSE_ALLOWED = {
    "leg_of": "the validate workflow names each job with its shard and their count",
    "reported_seconds": "OK_LINE admits ASCII digits alone, at most SECONDS_DIGITS on each side of the point",
}


def leg_of(job: str) -> tuple[str, int, int] | None:
    """The leg's platform, its index, and the matrix's count when the job is named as a leg, else None."""
    if job in UNSHARDED_LEGS:
        return UNSHARDED_LEGS[job], 1, 1
    for platform, pattern in LEG_NAMES:
        found = pattern.match(job)
        if found:
            return platform, int(found.group(1)), int(found.group(2))
    return None


def job_name(label: str) -> str:
    """The job's name from the label an ok line reports: without the pool's retry note or a suite's shard."""
    return SHARD_SUFFIX.sub("", RETRY_NOTE.sub("", label))


@dataclass(frozen=True)
class Recorded:
    """One run's seconds, or the table's: by platform and by job name, each job's, a suite's summed over its shards, and
    each sharded suite's slowest shard's."""

    seconds: Mapping[str, Mapping[str, float]]
    slowest_shards: Mapping[str, Mapping[str, float]]


def reported_seconds(log: str) -> dict[tuple[str, str], float]:
    """The seconds of each platform's jobs, a suite's shards apart, by platform and label, from the legs' lines of `gh
    run view --log` output, whose lines are `<job>\\t<step>\\t<text>`: the mean of a job's reports, retried or not."""
    reported: defaultdict[tuple[str, str], list[float]] = defaultdict(list)
    for line in program_lines(log):
        fields = line.split("\t", 2)
        leg = leg_of(fields[0]) if len(fields) == 3 else None
        found = OK_LINE.match(fields[-1]) if leg else None
        if leg and found:
            reported[leg[0], RETRY_NOTE.sub("", found.group(2))].append(float(found.group(1)))
    return {job: sum(seconds) / len(seconds) for job, seconds in reported.items()}


def job_seconds_from_log(log: str) -> dict[str, dict[str, float]]:
    """Each platform's job seconds by name, a suite's shards summed under its path."""
    totals: defaultdict[str, defaultdict[str, float]] = defaultdict(lambda: defaultdict(float))
    for (platform, label), seconds in reported_seconds(log).items():
        totals[platform][job_name(label)] += seconds
    rounded = {
        platform: {name: round(seconds, 1) for name, seconds in jobs.items() if round(seconds, 1) > 0}
        for platform, jobs in totals.items()
    }
    return {platform: jobs for platform, jobs in rounded.items() if jobs}


def slowest_shards_from_log(log: str) -> dict[str, dict[str, float]]:
    """The seconds of each sharded suite's slowest shard by its path, on each platform the log reports a job of."""
    slowest: dict[str, dict[str, float]] = {}
    for (platform, label), seconds in reported_seconds(log).items():
        suites = slowest.setdefault(platform, {})
        if SHARD_SUFFIX.search(label) and round(seconds, 1) > 0:
            suites[job_name(label)] = max(suites.get(job_name(label), 0), round(seconds, 1))
    return slowest


def legs_seen(log: str) -> set[tuple[str, int, int]]:
    """Each leg a log has a line from, as its platform, its index, and the matrix's count."""
    return {leg for leg in (leg_of(line.split("\t", 1)[0]) for line in program_lines(log)) if leg}


def leg_problem(log: str) -> str:
    """What a log lacks of each platform's legs, or an empty string when it reports every leg of every platform."""
    return missing_legs(legs_seen(log))


def missing_legs(seen: set[tuple[str, int, int]]) -> str:
    """What the legs `seen` lack of each platform's, each as leg_of gives it, or an empty string when they lack none."""
    problems = []
    for platform in PLATFORMS:
        counts = {count for found, _, count in seen if found == platform}
        if len(counts) != 1:
            problems.append(f"names no one set of {platform} legs")
            continue
        (count,) = counts
        missing = [f"{index}/{count}" for index in range(1, count + 1) if (platform, index, count) not in seen]
        if missing:
            problems.append(f"lacks {platform} leg {', '.join(missing)}")
    return "; ".join(problems)


def combine(per_run: Mapping[int, Mapping[str, Mapping[str, float]]]) -> dict[str, dict[str, float]]:
    """Each platform's job medians across the runs that report the job there, for the jobs the newest run (highest ID)
    reports on that platform."""
    newest = per_run[max(per_run)]
    return {
        platform: {
            name: round(
                statistics.median(
                    seconds[platform][name] for seconds in per_run.values() if name in seconds.get(platform, {})
                ),
                1,
            )
            for name in jobs
        }
        for platform, jobs in newest.items()
    }


def in_name_order(seconds: Mapping[str, Mapping[str, float]]) -> dict[str, dict[str, float]]:
    return {platform: dict(sorted(jobs.items())) for platform, jobs in sorted(seconds.items())}


def render_table(runs: Sequence[int], recorded: Recorded) -> str:
    """The table's text: the runs it came from, oldest first, then each platform's seconds by job name and its slowest
    shards by suite, the platforms and the names in name order."""
    table = {
        "runs": sorted(runs),
        "seconds": in_name_order(recorded.seconds),
        "slowest_shards": in_name_order(recorded.slowest_shards),
    }
    return json_writer.dumps(table, indent=2) + "\n"


def latest_runs(client: GitHubClient, count: int) -> list[int]:
    """The `count` newest successful push runs on main. GitHub lists the newest first, so a listing cut at `count`
    leaves out only older runs, which the table is not taken from."""
    arguments = ["run", "list", "--workflow", WORKFLOW_FILE, "--branch", "main", "--event", "push", "--status"]
    runs = client.capped_list([*arguments, "success", "--json", "databaseId"], count).items
    if not runs:
        raise GitHubError(f"no successful push run of {WORKFLOW_FILE} on main was found", kind="not_found")
    return [_run_id(run, f"gh run list[{index}]") for index, run in enumerate(runs)]


def _run_id(run: object, path: str) -> int:
    """The run's ID from one item of `gh run list --json databaseId`, or FieldError for an item of another shape."""
    return READ.integer(READ.json_object(run, path, required=("databaseId",))["databaseId"], f"{path}.databaseId")


def run_seconds(client: GitHubClient, run: int) -> Recorded:
    """The run's seconds, once it is known to be a completed, successful run of the Validation workflow whose log
    reports every leg."""
    state = READ.json_object(
        client.json(["run", "view", str(run), "--json", "workflowName,status,conclusion"]), f"gh run view {run}"
    )
    found = (state.get("workflowName"), state.get("status"), state.get("conclusion"))
    if found != (WORKFLOW_NAME, "completed", "success"):
        raise GitHubError(
            f"run {run} is {found[0]!r}, {found[1]}, {found[2] or 'no conclusion'}; record from completed, "
            f"successful {WORKFLOW_NAME} runs",
            kind="refused",
        )
    log = client.run(["run", "view", str(run), "--log"]).stdout
    if not legs_seen(log):
        raise GitHubError(
            f"run {run}'s log names no job as a leg, {LEG_SHAPES}; record from runs of the validate workflow's legs",
            kind="refused",
        )
    problem = leg_problem(log)
    if problem:
        raise GitHubError(
            f"run {run}'s log {problem}, as a rerun of a failed leg leaves; record from runs whose every leg on each "
            "platform ran in one attempt",
            kind="refused",
        )
    seconds = job_seconds_from_log(log)
    silent = [platform for platform in PLATFORMS if platform not in seconds]
    if silent:
        raise GitHubError(
            f"run {run}'s {' and '.join(silent)} legs reported no passing jobs; run validation with -v, as the "
            "validate workflow does",
            kind="refused",
        )
    return Recorded(seconds, slowest_shards_from_log(log))


@dataclass(frozen=True)
class Leg:
    """One leg of a run: the minutes it waited for a runner and then ran, and when it ended."""

    platform: str
    waited: float
    ran: float
    ended: datetime


@dataclass(frozen=True)
class ListedRun:
    run: int
    attempt: int
    branch: str


def listed_runs(client: GitHubClient, arguments: Sequence[str], limit: int) -> list[ListedRun]:
    """The `limit` newest successful validate runs `arguments` select, newest first."""
    command = ["run", "list", "--workflow", WORKFLOW_FILE, "--status", "success"]
    command += ["--json", "databaseId,attempt,headBranch", *arguments]
    runs = []
    for index, item in enumerate(client.capped_list(command, limit).items):
        path = f"gh run list[{index}]"
        run = READ.json_object(item, path, required=("databaseId", "attempt", "headBranch"))
        runs.append(
            ListedRun(
                READ.integer(run["databaseId"], f"{path}.databaseId"),
                READ.integer(run["attempt"], f"{path}.attempt"),
                READ.string(run["headBranch"], f"{path}.headBranch"),
            )
        )
    return runs


def _moment(value: object, path: str) -> datetime:
    """A time as GitHub's API writes one, `2026-12-25T10:00:00Z`."""
    text = READ.string(value, path)
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        raise READ.fail(path, "a time as YYYY-MM-DDTHH:MM:SSZ", repr(text)) from None


def run_legs(client: GitHubClient, run: int) -> tuple[list[Leg], str]:
    """The legs of a finished run, and what they lack of each platform's, as missing_legs gives it."""
    endpoint = f"repos/{{owner}}/{{repo}}/actions/runs/{run}/jobs?per_page=100"
    # --slurp wraps the pages in one array.
    pages = READ.array(client.json(["api", "--paginate", "--slurp", endpoint]), f"run {run}'s job pages")
    legs = []
    seen = set()
    for number, page in enumerate(pages):
        where = f"run {run}'s job pages[{number}]"
        jobs = READ.array(READ.json_object(page, where).get("jobs"), f"{where}.jobs", READ.json_object)
        for index, job in enumerate(jobs):
            path = f"{where}.jobs[{index}]"
            leg = leg_of(READ.string(job.get("name"), f"{path}.name"))
            if leg is None:
                continue
            seen.add(leg)
            created, started, ended = (
                _moment(job.get(field), f"{path}.{field}") for field in ("created_at", "started_at", "completed_at")
            )
            # GitHub's two clocks can put a start a moment before its creation, which is no wait.
            waited = max(0.0, (started - created).total_seconds() / 60)
            legs.append(Leg(leg[0], waited, (ended - started).total_seconds() / 60, ended))
    return legs, missing_legs(seen)


def legs_report(client: GitHubClient, title: str, runs: Sequence[ListedRun]) -> list[str]:
    """The report's lines for one kind of run: each platform's, then each run left out and why."""
    read: list[list[Leg]] = []
    left_out = []
    for listed in runs:
        if listed.attempt != 1:
            left_out.append(f"  left out run {listed.run}, which passed on attempt {listed.attempt}")
            continue
        legs, problem = run_legs(client, listed.run)
        if problem:
            left_out.append(f"  left out run {listed.run}, whose job list {problem}")
        else:
            read.append(legs)
    lines = [f"{title}, {len(read)} run{'' if len(read) == 1 else 's'}"]
    for platform in PLATFORMS if read else ():
        waited = [leg.waited for legs in read for leg in legs if leg.platform == platform]
        ran = [leg.ran for legs in read for leg in legs if leg.platform == platform]
        last = sum(
            any(leg.platform == platform and leg.ended == max(each.ended for each in legs) for leg in legs)
            for legs in read
        )
        lines.append(
            f"  {platform}: waited {statistics.median(waited):.1f} minutes at the median, {max(waited):.1f} at most; "
            f"ran {statistics.median(ran):.1f}, {max(ran):.1f} at most; finished last in {last}"
        )
    return [*lines, *left_out]


def report_legs(client: GitHubClient, count: int) -> list[str]:
    """Each platform's waits, run times, and last finishes over the `count` newest merge train runs and main runs."""
    pulls = listed_runs(client, ["--event", "pull_request"], PULL_REQUEST_RUNS)
    trains = [run for run in pulls if run.branch.startswith(MERGE_TRAIN_BRANCH)][:count]
    main_runs = listed_runs(client, ["--branch", "main", "--event", "push"], count)
    return [
        *legs_report(client, "merge trains", trains),
        *legs_report(client, "main", main_runs),
        "Pull requests' own runs are left out: they start no macOS leg, and their legs wait for runners too.",
    ]


def main(arguments: list[str] | None = None, client: GitHubClient | None = None, root: Path = REPOSITORY_ROOT) -> int:
    parser = argparse.ArgumentParser(
        description="Record each validation job's median seconds on each platform from validate runs."
    )
    parser.add_argument(
        "--legs",
        action="store_true",
        help="write nothing; print how long each platform's legs waited and ran, and how often one finished last",
    )
    parser.add_argument(
        "runs",
        nargs="*",
        type=whole_number.argument(1),
        help="the runs' IDs; the latest successful main push runs if none",
    )
    parser.add_argument(
        "--count",
        type=whole_number.argument(1),
        help=f"how many of the latest runs to read when none are named (default {DEFAULT_RUN_COUNT}), or with --legs "
        f"how many of each kind (default {DEFAULT_LEG_RUNS})",
    )
    options = parser.parse_args(arguments)
    if options.legs and options.runs:
        parser.error("--legs reads the newest runs, so it takes no run IDs")
    client = client or GitHubClient(runner=functools.partial(subprocess_runner, cwd=REPOSITORY_ROOT))
    try:
        if options.legs:
            print("\n".join(report_legs(client, options.count or DEFAULT_LEG_RUNS)))
            return 0
        runs = sorted(set(options.runs)) if options.runs else latest_runs(client, options.count or DEFAULT_RUN_COUNT)
        per_run = {run: run_seconds(client, run) for run in runs}
    except (GitHubError, FieldError) as error:
        print(f"ERROR: cannot read the validate runs: {error}", file=sys.stderr)
        return 2
    seconds = combine({run: recorded.seconds for run, recorded in per_run.items()})
    slowest = combine({run: recorded.slowest_shards for run, recorded in per_run.items()})
    # Replaced through a copy beside it, so a symbolic link in its place, a link to nothing included, is replaced
    # itself and never followed to create or change the file it leads to, and a link at a folder on the way raises
    # OSError before anything is written.
    atomic_file.replace_tracked(root, TABLE_PATH, render_table(runs, Recorded(seconds, slowest)))
    named = ", ".join(str(run) for run in sorted(runs))
    platforms = "; ".join(
        f"{platform} {len(jobs)} jobs and policy checks, {sum(jobs.values()):.1f} seconds"
        for platform, jobs in sorted(seconds.items())
    )
    print(
        f"Recorded {platforms}, as the median of {len(runs)} run{'s' if len(runs) != 1 else ''} ({named}) in "
        f"{TABLE_PATH.name}."
    )
    return 0


if __name__ == "__main__":
    run_main(main)
