"""The fault corpus's runs of a fault a command meets after its first step: one later git command that fails, and a
disk that is full once the command has changed some of its files. No check before the first change can tell either, so
these runs are held to what the command says, where fault_check.judged holds the others to a refusal that changed
nothing.

A later git fault runs a driver once with git as it is, to read the git commands it starts, then once for each after
the first, which fails alone. A command that repeats an earlier one's words in the same folder is left out, unless what
the watched folders hold changed in between, by the run or by a program it started, git included; the names tempfile
makes up and the names of Git's objects are set aside. A run that starts no git command fails, since none of its later
ones could. Each run must reach its fault and end with a code its docstring names, no traceback, and git's reason in
its output, whatever its exit, since a run that reads a failed command as nothing to report ends as an unfaulted one
does; and a run that exits nonzero says what it had changed. A driver names the git subcommands whose failure its
command leaves out of its output in unnamed_git, and those whose failure leaves a change unsaid in unsaid_git, each
with why.

A full disk refuses the replace or the removal of one file of a driver's `changes`, each but the first in turn. The run
must refuse as fault_check.judged says, and name each listed file it had changed.
"""

from __future__ import annotations

import ast
import re
import subprocess
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any

import exit_status_table
import fault_check
import git_client
from fault_check import TRACEBACK, changed_names, judged, less_lock_files, prepared, run_entry, runs_of, shown, tree
from fault_table import FAULTS, GIT_EXIT, LATER_GIT, WRITE_FAILS, Driver, Fixture
from validation_support import parse_python

# The groups the runs make a suite of each, by how an entry point's path starts, the first that matches; REPOSITORYS
# holds every other one, so a new entry point is in one group. Together, or with the tools whose every run builds
# repositories or plugins among the rest, they would be the corpus's longest suite.
SHIPPED, BUILDERS, TOOLS, REPOSITORYS = "shipped", "builders", "tools", "repository's"
GROUPS = {
    SHIPPED: ("skills/", "deploy.py"),
    BUILDERS: ("tools/runtime_prompts.py", "tools/skill_evals.py", "tools/plugin_"),
    TOOLS: ("tools/",),
}
Run = tuple[Driver, str, str | None]
# Git's reason as the runner gives it, with GitClient's words before it, and a name that stands whole, no part of a
# longer one.
REASON = re.compile(r"(?:git [\w-]+ failed[^\n]*?)?(?:fatal: )?bad config line 1 in file \.git/config")
WHOLE = r"(?<![\w.-]){}(?![\w-]|\.\w)"


def group_of(entry: str) -> str:
    return next((group for group, starts in GROUPS.items() if entry.startswith(starts)), REPOSITORYS)


def runs(group: str) -> list[Run]:
    """The runs of both faults of one group's entry points."""
    return [run for run in runs_of(LATER_GIT, WRITE_FAILS) if group_of(run[0].entry) == group]


def check(driver: Driver, fault: str, path: str | None) -> None:
    """Run one command under one of the two faults and fail with what is wrong with how its runs ended."""
    problems = later_git_runs(driver) if path is None else full_disk_run(driver, path)
    assert problems == [], f"{driver.name} under {fault} ({FAULTS[fault]}): " + "\n\n".join(problems)


def docstring_of(driver: Driver) -> str:
    return ast.get_docstring(parse_python(fault_check.REPOSITORY / driver.entry)) or ""


def run_once(
    driver: Driver, fault: str, target: str | None = None, failing: list[str] | None = None
) -> tuple[subprocess.CompletedProcess[str], dict[str, Any], list[str]]:
    """One run of the driver's command in a fixture of its own: how it ended, the runner's record, and each watched
    entry it changed, below the fixture where it lies there."""
    with prepared(driver) as (fixture, repository):
        values = fixture.values()
        watched = watched_by(driver, fixture)
        before = {str(each): tree(each) for each in watched}
        finished, record = run_entry(
            repository / driver.entry,
            [argument.format(**values) for argument in driver.arguments],
            fault,
            Path(target.format(**values)) if target else None,
            fixture,
            fault_check.environment(fixture, driver),
            repository,
            more={
                "failing": failing,
                "watched": [str(each) for each in watched],
                **fault_check.gh_answers(driver, fault),
            },
        )
        after = less_lock_files(before, {str(each): tree(each) for each in watched}, fixture.home, fixture.work)
        return finished, record, [shown(name, fixture.root) for name in changed_names(before, after, None)]


def watched_by(driver: Driver, fixture: Fixture) -> list[Path]:
    """What a run is compared over: the home, the work folder, and the outputs and changed files the driver names."""
    named = (Path(each.format(**fixture.values())) for each in (*driver.outputs, *driver.changes))
    return [fixture.home, fixture.work, *named]


def ending(finished: subprocess.CompletedProcess[str], record: Mapping[str, Any], problems: list[str]) -> str:
    """A run's problems, with what it printed."""
    return (
        f"{'; '.join(problems)}\nexit {record['exit']}\nstdout:\n{finished.stdout[-2000:]}\n"
        f"stderr:\n{finished.stderr[-2000:]}"
    )


def later_git_runs(driver: Driver) -> list[str]:
    """What is wrong with the runs of a driver's command in which one git command after the first fails, and each
    entry of its unnamed_git and unsaid_git that no run needed."""
    docstring = docstring_of(driver)
    unfaulted = run_once(driver, LATER_GIT)[1]
    found = [] if unfaulted["git"] else ["it starts no git command, so none of its later ones fails"]
    needed: dict[str, set[str]] = {"unnamed_git": set(), "unsaid_git": set()}
    for command in unfaulted["git"][1:]:
        finished, record, changed = run_once(driver, LATER_GIT, failing=command)
        name = git_client.subcommand(command[2:]) or ""
        output = finished.stdout + finished.stderr
        problems = ended_badly(docstring, output, record, unfaulted["stopped"])
        if not fault_check.named(output, fault_check.evidence(GIT_EXIT, None)):
            needed["unnamed_git"].add(name)
            if name not in driver.unnamed_git:
                problems.append("its output never names git's reason")
        if record["exit"] != 0 and (left := unsaid(changed, output)):
            needed["unsaid_git"].add(name)
            if name not in driver.unsaid_git:
                problems.append(f"it does not say it changed {left}")
        if problems:
            found.append(f"with `git {' '.join(command[2:])}` failing: {ending(finished, record, problems)}")
    for table, used in needed.items():
        found += [f"no run needs the driver's {table} entry {name!r}" for name in set(getattr(driver, table)) - used]
    return found


def ended_badly(docstring: str, output: str, record: Mapping[str, Any], stops: str | None) -> list[str]:
    """What is wrong with a run's end whatever its fault left: a fault never reached, a stop the unfaulted run does
    not meet too, a code its docstring does not name, or a traceback."""
    problems = [] if record["reached"] else ["it never reached the fault"]
    if record["stopped"]:
        problems += [] if record["stopped"] == stops else [f"the harness stopped it: {record['stopped']}"]
    elif record["exit"] not in exit_status_table.exit_table(docstring):
        problems.append(f"it exited {record['exit']}, which its exit table does not name")
    return [*problems, "it printed a traceback"] if TRACEBACK in output else problems


def unsaid(changed: Collection[str], output: str) -> list[str]:
    """Each changed entry the output does not name, git's reason and the words that lead to it set aside, since they
    name the command and the file git read, not what the run changed. An entry is named by its whole name, or by that of
    a changed file beside it with another ending, so a report's Markdown is named with the JSON beside it. One mention
    names every changed entry of that name, as the name of a branch does its ref and its log."""
    output = REASON.sub("", output)
    named = {name for name in changed if re.search(WHOLE.format(re.escape(Path(name).name)), output)}
    beside = {Path(name).with_suffix("") for name in named}
    return [name for name in changed if Path(name).with_suffix("") not in beside]


def full_disk_run(driver: Driver, path: str) -> list[str]:
    """What is wrong with the run in which a listed file cannot be replaced or removed. A refusal gap the driver names
    for it excuses the files the refusal leaves out, and is itself a problem once it leaves none out."""
    finished, record, changed = run_once(driver, WRITE_FAILS, target=path)
    problems = judged(docstring_of(driver), WRITE_FAILS, Path(path), finished, record)
    name = Path(path).name
    # The refused file's own path is set aside, since it can hold the name of a file beside it.
    said = re.sub(rf"\S*{re.escape(name)}", "", finished.stdout + finished.stderr)
    left = unsaid(changed, said)
    gap = driver.refusal_gap(WRITE_FAILS, path)
    if left and not gap:
        problems.append(f"it does not say it changed {left} before {name} could not be")
    elif gap and not left:
        problems.append(f"its refusal gap is closed, so the driver's refusal_gaps entry goes: {gap}")
    return [ending(finished, record, problems)] if problems else []
