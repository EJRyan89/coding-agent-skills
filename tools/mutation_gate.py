"""Mutate the lines a pull request changes in its Python modules and report the mutants its suites leave alive.

Usage:
  python -B tools/mutation_gate.py [--base REF] [--minutes N]
      [select FOLDER | reach FOLDER --shard N | deal FOLDER | leg FOLDER [--shard N] | join FOLDER
       | unrun FOLDER]

The `Mutation` workflow runs it once a pull request is ready, when it opens or reopens other than as a draft and when a
draft is marked ready, never on a push to it, where requirements/requirements-mutation.txt installs mutmut and
coverage.py; it is not a required check, and it calls no model and reads no secret. Without a step it runs a whole run
in one process, as one leg on this platform. The workflow splits the run across jobs, each step handing on files in
FOLDER: `select`, on Linux, since mutmut refuses Windows, makes the mutants and writes them to mutants.json, with each
leg's reaching suites dealt into reach shards by what each is expected to cost there, a long suite in the shards
Validation runs it in, as dealt_reach deals them, and step outputs listing, as a JSON list of their numbers, each leg's
reach shards; `reach`, on each leg's platform, measures the reach of its shard's suites, unmutated, for at most
REACH_MINUTES, and writes it to reach-<platform>-<shard>.json before its first suite and after each, marked as not ended
until its last write; `deal`, after every reach shard, reads their records, a shard that left none read as having
measured none of its suites, and a suite dealt in shards as measured only when each of them was, as joined_suites joins
them, and deals each leg's mutants into shards by what each costs when it survives every suite planned for it, as
dealt_mutants deals them, into deal.json, with step outputs listing each leg's shards; `leg`, on Linux and on Windows,
runs that platform's leg of them, or with --shard that shard's share of the deal on the reach its leg's reach shards
recorded, its mutants taking the whole cap, never running mutmut, and writes its outcomes to outcomes-<platform>.json,
or outcomes-<platform>-<shard>.json, replacing the file whole before its reach pass, after it, and after each mutant,
each mutant not yet reached written as not run and the record marked as not ended until its last write, so a step that
failed, was cancelled, or ran past its own time limit partway leaves the outcomes it reached for its upload, which runs
whatever the step did; a runner's shutdown, or a job past its own time limit, runs no later step, the upload included,
so its shard leaves no record; and `join` reports them, reading each leg's whole record, or each shard the deal deals
and no other, joined into the leg's, a record not ended, or a shard that left none, read as a step stopped before its
end, whose mutants it had not reached did not run, as is a leg with neither a deal nor a record, which a deal step that
stopped leaves. The Linux leg runs every module's mutants, and the Windows leg those of each module whose behavior
differs on Windows by design, as runs_on_windows selects it: one of PLATFORM_MODULES, one holding a PLATFORM_ALLOWED
table, one importing one of PLATFORM_MODULES, or one whose code reads the platform in any expression: a token of any
kind the platform policy's PLATFORM_TOKENS catalogues, such as sys.platform, msvcrt, or creationflags, or one of
PLATFORM_VALUES, such as os.altsep. A mutant either leg killed counts as killed, and the summary names the legs that ran
each module and each mutant one leg alone killed, so a mutant whose effect shows only on Windows is judged where it
shows. It mutates the lines the pull request's commits add or
change since the base (`origin/<GITHUB_BASE_REF>`, or origin/main, unless --base names another), as `git diff -U0` names
them, in each module under deployer/, tools/, a skill's scripts/, or a repository skill's scripts/, in each validation
policy directly under tests/validation/, whose fixture suite, tests/validation/test_<module>.py, reaches it as any suite
reaches a module, and in each validation program directly under tests/, such as tests/run_validation.py, beside its own
suite, leaving out suites, conftest.py, the suites' own fixtures elsewhere under tests/, and deleted files. mutmut's
operators make the mutants, string literals included, each one mutation of the whole module, and mutmut's own line
filter (the `covered_lines` of its `create_mutations`) makes them only of a node that starts on a changed line. Each
mutant's text renders only the top-level statement holding its node, between the module's text before and after it, as
mutant_texts makes it, so making a long module's many mutants takes time in their count rather than their count times
its length. mutants.json records each mutant as its change, the span of the module's text it replaces and the text it
puts there, as change_of finds it, so the record too grows with the mutants' count rather than with it times the
module's length. A step that runs mutants rebuilds each from its module's text in its worktrees, which must be the text
the selection's SHA-256 of it records, or it stops before any suite runs; a selection that records a mutant as the
module's whole text, as an earlier release of the gate wrote it, stops a step that reads it, which names the rerun that
makes one it reads. The gate keeps a mutant only when the first line it changes is a changed line too, so a mutation
anchored on an expression that starts on an unchanged line, such as removing an argument from a call that opens above
the change, is left out. A changed module whose changed lines yield no mutant is named in the summary, never left out of
it. A merge train's select step makes no mutants: when the pull request's head branch, which it reads from the event
payload GITHUB_EVENT_PATH names, never from an expression, is a branch of the base repository and starts with
MERGE_TRAIN_BRANCH, it writes an empty selection, adds the step output `merge_train=true`, on which the workflow's deal
and join skip, and names the train, since each of its members had its own gate and it adds no lines of its own. A
fork's branch named the same way is no train, since anyone can name one.

mutmut's own runner is not used: it records which tests reach a function only inside its pytest process and finds a
mutant by a module name it derives from the file's path, while the suites here reach most modules through the
subprocesses they start (deploy.py, a skill's script) and import a skill's or a tool's module by its bare name. So the
gate runs the suites as the validation runner does, `python -B -m pytest <suite> --basetemp <folder>`, with a base
folder of its own for its temporary folders, from the root of a throwaway git worktree at HEAD, one worktree per worker,
with the mutant written into the worktree's copy of the module, where every process the suite starts imports it.

Which suites run against a mutant is measured, not guessed. The suites that reach the changed modules, as
`job_selection.reached_suites` selects them for `--changed`, each run once unmutated under coverage.py, which records
the statements of the changed modules each suite executes, in its own process or in one it started with the environment
passed on, each process starting its measurement from the reach run's configuration file, as COVERAGE_PROCESS_START
names it; the gate's own coverage steps and suite runs are never measured. coverage.py records a statement by its first
line, and the lines its report names executed, missing, or excluded are the first lines of all the module's statements,
so each line up to the next of them belongs to the statement above it, and a mutant on a continuation line of a
multi-line statement is reached when that statement ran. coverage.py's `test_function` dynamic context records, too,
which test functions ran each statement, and a process the suite started records, as its static context, the
PYTEST_CURRENT_TEST pytest gave it: the node id of the test running when it started, and the phase. `coverage json
--show-contexts` reports them, which the gate matches to the node ids `pytest --collect-only` lists for the suite. A
mutant then runs the suites that executed its statement, fastest first, until one fails: of each suite, only the tests
that ran the statement, when its own test functions, or processes they started while they ran, alone did, and the whole
suite when anything else ran it too, since a set-up, a fixture, an import, or a process started outside a test's call
phase records no test of its own; a context naming no collected test of the suite, or a test function name more than one
collected class holds, which an inherited test method would be, and a suite pytest cannot list run whole as well. The
mutant is killed, or timed out when a suite runs past three times its unmutated time, unless the stop cut that
bound short, which leaves the mutant not run. Each process a suite's run starts,
unmutated or mutated, may hold at most MEMORY_BOUND bytes of data on Linux, as platform_support.memory_bounded bounds
it, and commit at most as many on Windows, as the job object of platform_support.process_tree bounds it, so a mutant
that allocates without end fails its suite with a MemoryError, which kills it, rather than exhausting the runner; macOS
bounds no process's data, so there a suite is bounded by its time alone. Every command a suite's run or its reach
starts begins in a process group of its own, so a Ctrl-C that stops a local run reaches the gate alone, and the suites
it was running end as they would have, their outcomes recorded, while the mutants it had not started stay not run. A
timeout on a CI
leg is read as timed out unconfirmed, which judges nothing, since a runner's load can stretch a suite past its limit as
surely as a mutant that makes a loop endless; only a local run that times out on the mutant too confirms it, under that
run's own measured limits. A whole run in one process, without a step, runs on this machine, so its own timeouts stand
as timed out. Each leg step refuses a HEAD that is not the commit the select step recorded. A mutant every one of those
suites passes survived. A mutant in a statement no measured suite executed is not reached, and a suite that fails
unmutated, or whose coverage data `coverage combine` or `coverage json` fails or times out on, or whose report holds no
files object,
is left out and named with the step and its output, never read as a suite that reached nothing; so is one that left
coverage data in its reach folder once its tests were listed, which a process it started wrote after `coverage
combine` read the rest, or a reach folder that could not be removed, which such a process makes, as late_data and
coverage_reach read them. Each folder a suite's processes can write into is removed afterwards as
TemporaryDirectory removes one, and one that cannot be is logged with its entries and left behind rather than ending
the leg. The Bash and PowerShell
suites run no Python module and are not used.

A line outside every function's body runs when the module is imported, which records no test function, so it would run
every reaching suite whole. A mutant of a module-level assignment, such as a table or a compiled pattern, changes only
the value its names are bound to, so when only the module's functions read those names (no read at import, in a
decorator, a default, or an annotation, none as an attribute, a parameter, a `global`, or a string, and no other Python
file of the checkout naming one), it runs, of each suite, the tests that ran a line reading one, when only the suite's
own tests ran each such line it ran, and the whole suite otherwise. A suite that ran no reading line cannot
tell the mutant apart and is left out, unless no suite ran one, when every reaching suite runs whole, which still kills
a mutant that breaks the import.

A sanction table, a module-level assignment to one name ending in _ALLOWED such as FSOPS_ALLOWED, makes no mutant: no
suite of its module reads it, and the validation policy that owns it, which the gate does not run, fails an entry that
does not match what the module holds, so its mutants would all survive and spend the run. The policy is the module
under tests/validation, not a suite, that binds the table's name as a string to a module-level name ending in
ALLOWANCE, as FSOPS_ALLOWANCE = "FSOPS_ALLOWED"; the summary names each table skipped and its policy, and a changed
table no policy reads stops the gate, since nothing would check it.

The body of a policy's own check, a test method of a unittest.TestCase class in a module under tests/validation, makes
no mutant either, unless another file constructs the class, as own_checks reads them: validation runs the check on the
repository, which the gate does not, and no suite runs it, so its mutants would all be left not reached. Running the
policy instead would kill only a mutant that breaks the check outright, since a check a mutant weakens still passes on a
repository that meets it. The summary names each check skipped. The rest of the module, the functions the check calls
included, keeps its mutants.

When no changed line yields a mutant, no suite runs. Otherwise each leg is bounded by --minutes (DEFAULT_MINUTES). A
shard the workflow runs measures no reach, since its leg's reach shards measured it, so its mutants take the whole cap,
and a suite its reach shard left unmeasured or saw fail is its leg's as if the leg had measured it; a run of a whole
leg, as a local run is, first runs the reach pass, over the suites that reach a module with a mutant, for at most
REACH_SHARE of the cap, and the mutants then run from one queue that takes one mutant from each module in turn, each
module's in line order, so a module late in the list starts as soon as the first. Past the cap no suite starts, and
every suite's bound is clipped to what is left before the stop, STOP_GRACE_MINUTES past the cap, which the workflow sets
each leg step's own time limit beyond, so a suite still running at the cap ends before its step does and the step's
record reaches its upload; a suite the stop cuts short judged nothing, so its mutant is not run. The stop holds a local
run, `unrun` and a whole run alike, too: a local run that left a mutant not run so has still ended, and `unrun` resumes
only a run that stopped before its end, so its local file is removed to run those mutants again. The reach pass gives
each suite at most what its share left, so its suites and their coverage steps end long before the stop. A mutant the
cap leaves untested is counted as not run, and a suite whose reach the cap left unmeasured, one the reach pass's share
left no time to start or whose unmutated run reached the time it left, is named; a suite that failed is named with its
reason however late it ended. A mutant not run leaves the run unfinished, which is no verdict, and so do a leg's
unmeasured suites, and its suites that failed unmutated, while a mutant that leg ran survived or went unreached, since
one of them might have killed it, on a CI leg as in a local run. Once a local run completed the leg, its own such suites
hold open only the mutants it ran, since a survivor the CI leg judged with every suite and the local run never ran keeps
the CI leg's verdict. A mutant killed on either leg keeps its verdict, so such suites beside only killed mutants leave
the run finished, and the summary says so beside their names. An unfinished run's summary says so on its first line,
naming each module's mutants not run and how many of them lie on lines that run at import, in a sentence for each cause,
with its own advice: a leg step that stopped before its end, as LegRun.stopped records it, a local run that stopped
before its end, or a cap, which alone leaves mutants not run where a step reached its end; then each leg's count of
unmeasured suites and of the mutants they leave open, with the run that measures them as its advice, since a smaller
change measures the same suites; then each leg's suites that failed unmutated and the mutants they leave open; then each
module's mutants a CI leg timed out on with no local run to confirm it, which leave the run unfinished too, and each
module's line names the cause of its own mutants not run. The summary's table
counts confirmed and unconfirmed timeouts apart, and each module's kill ratio is its killed and confirmed timed-out
mutants over every mutant it judged. Any exit but a pass whose output shows a MemoryError raised, as MEMORY_ERROR reads
its lines, kills a mutant, the log saying so; otherwise pytest's exit for a failed test kills a mutant, and so does its
interrupted exit when it failed to collect a test module, as a mutant that breaks an import does, or its usage error
then, which it exits with instead when the run named the module's tests by node id, or when it failed to import a
conftest.py, as a mutant that breaks a module the root conftest.py imports makes it, and its internal error when a
SystemExit ended its import of a test module, as skill_roots.MissingSibling does when a mutant breaks a
`sibling_scripts` call, since pytest lets that exception end its run rather than collecting it as a failed module.
pytest heads a module it failed to collect with a line of its own, which the gate reads wherever it lies in the first
COLLECTION_SCAN_LIMIT bytes of the output, since a run that named many tests puts a usage-error line for each before it;
a heading past that bound is not read, so its mutant errors. Two stated limits: a line of that form that a conftest.py,
a plugin, or a test whose output pytest does not capture prints before the run is interrupted reads as a kill, which no
code here prints, and so does a module whose import the environment breaks in the mutant's run alone, as a transient
OSError would. Any other exit, an interruption, another internal error, a usage error such as a node id it cannot
resolve or a file it cannot find, no test collected, or one pytest does not document, such as a signal's, judges
nothing: the mutant runs against the next suite, and is errored when none killed it, which leaves the run unfinished
too, naming each such mutant. Each exit pytest and coverage.py document is read, as TESTS_FAILED_EXIT and the tables
beside it say, or named in NOT_READ with why. The log, and a reach's reason for a suite that failed unmutated or a
coverage step that failed, give an exit with the signal or the Windows status that ended the process beside it, as
`pytest exited -9 (status SIGKILL)`, and a program's own exit as its number alone.

Once a leg's reach is known, before its mutants run, the deal step, or a whole leg's run after its reach pass,
estimates what they need: each mutant at its first suite's unmutated seconds, shared out by the count of that suite's
tests it runs when it runs only some, summed by module, in worker-seconds, against the cap's time left times the
workers, or, in the deal step, every shard's cap times LEG_WORKERS. When they need more, the step's log gets a warning
annotation naming the modules to move into pull requests of their own, the costliest first, until the rest fit, and each
whose changed lines alone need more, whose change is split; the leg's record keeps the estimate, and an unfinished run's
summary repeats the advice under its first line. A finished run's summary leaves it out, since the estimate was then
wrong.

A finished run that made mutants leaves its verdict for the next run of its pull request: its join, given the run's
address and ref by GitHub Actions' variables and at the commit the select step made the mutants at, writes the run's
address, its selection, the git object name of each file of the tree it tested, and its summary to
VERDICT_FOLDER/VERDICT_FILE in FOLDER, and names the cache key the workflow saves it under as the step output
`verdict`. The select step reads the one the workflow restored there and carries it, making mutants it then does not
run, when carry_problem finds nothing against it: the same base, mutmut release, module texts, changed lines,
mutants, tables, and legs, the same suites reaching the mutated modules, and no file changed since the verdict's tree
that is one of GATE_FILES, the gate's own module or one it imports, directly or through others, or that reaches one of
those suites, as `job_selection.reached_suites` selects them, without the suites that read the whole tree as text and
execute none of it. A test change that reaches such a suite, as a kill
commit does, runs the mutants, since it can change which die; one that reaches none cannot change what the gate would
run. A run that carries a verdict deals no shard, and its join reports the verdict's summary under a first line naming
the run it came from; it leaves no verdict of its own, so the next run is held to the tree the verdict tested. A
missing or unreadable verdict carries nothing, and the log says why the mutants run.

`unrun`, on a contributor's machine, completes a CI run's leg of this platform from FOLDER, which holds the run's
mutants.json and every needed leg's or shard's outcomes, as the run's artifacts hold them, in FOLDER or in a folder
directly inside it, as `gh run download` puts each artifact in one of its own: it runs again, in worktrees of HEAD,
each mutant no leg killed or confirmed timing out that the leg left not run, errored, or timed out, and, while suites
of the leg's reach went unmeasured or failed unmutated, each it left surviving or unreached. HEAD must be the commit
the select step's checkout held, as the selection records it, since that commit's suites judged the leg's other
mutants, and each module it runs must be the text the mutants were made from, as the selection's SHA-256 of it
records, or it stops. The leg's own outcomes stay as it wrote them; the local run's record, written to
local-<platform>.json in FOLDER, holds its places, its own failed and unmeasured suites, and its outcome of each mutant
it ran, which the report reads in place of the leg's at those places and no other, so a mutant it leaves untested is
still not run. The step replaces that
record whole before its reach pass, after it, and after each mutant, each mutant not yet reached written as not run and
the record marked as not ended until its last write, so a run stopped partway, by Ctrl-C or by the machine, keeps the
outcomes it reached, which the join reads, naming the local run as stopped before its end; a record that names no end
was written whole at its end. read_local holds each place to one the leg's own outcome left without a verdict, and each
local outcome to the local run's suites. It then reports as the join does, and exits as the join does. A local run's
record beside the leg's that ended stops it, and so does a leg of another platform. One that did not end is resumed:
the step runs again only the places that run left without a verdict, not run or errored, and, while it listed a suite
as failed unmutated or left its reach unmeasured, those it left surviving or unreached, which that suite might have
killed, and keeps every other outcome it reached, which the record names as kept, since a suite the resumed run lists
as failed or unmeasured may have judged one of them. The record it writes as it goes, and at its end, joins both runs:
their caps, seconds, and runs summed, the most workers either used, the resumed run's unmeasured suites, since every
outcome a suite left unmeasured could still change is the resumed run's, and the suites either run lists as failed
unmutated, but one the resumed run judged a mutant with. Each record names the commit it ran at, and the join refuses
one of another commit than the selection's; a record written before records named one reads as before, but one that
did not end is not resumed.

While the mutants run, the log gets a line for each one a suite ran against and each one no suite reached, with its
outcome, module, line, and mutation. The report, each module's changed lines, counts, and kill ratio, each changed
module with no mutant, each surviving mutant by its line, the mutation, and the suites it ran against, each with the
count of its tests that ran when not all of them did, and each mutant not reached by its line and the mutation, said to
lie in a statement no suite executed only where every suite was measured, and otherwise beside the count of suites on
each leg whose reach went unmeasured or that failed unmutated, any of which may execute it, goes to
stdout and to the step summary GITHUB_STEP_SUMMARY names. A pull request that changes no such module writes one line
saying so. The join's and `unrun`'s summary ends with a line naming the commit the run tested: the select step records
the pull request's head the checked-out commit merges, its second parent, as pull_request_head reads it, so the line
names that head, merged into the base as the commit the run checked out, which a later push leaves behind; a commit
that merges none, as on a branch, is named alone. The line is kept out of the verdict a later run carries, since that
run names its own. A run, or its join, unfinished on any leg ends after its summary and an error annotation repeating
its first line, which names each leg step that stopped before its end. A step cannot run when the join finds no
selection, a run file twice, a leg's whole record beside its shards', a shard the deal does not deal, a shard's
record with no deal, a deal of another commit, leg, module, or count of mutants than the selection's, or a record
that is not as its step writes it, such as a leg's or a shard's naming another leg or shard, another deal, or leaving
out a module it had mutants for, or a local run's naming another leg, a leg that ran no mutant, a place outside a
module's mutants, a module the leg does not run, or a place whose leg outcome was a verdict, or a selection's mutant
recorded as its module's whole text, the reach or leg step is given a shard the selection or the deal does not deal,
a reach shard's record names another leg, shard, count of shards, or commit, or a suite its shard was not dealt, the
leg step or `unrun` finds a module whose text is not the selection's, `unrun` finds no leg of this platform, a completed
one, or a HEAD that is not the commit the run tested, mutmut no longer makes the mutant its canary expects on the
canary's line alone, the reach run no longer measures its canary suite's own process and the process the suite's test
starts, each line named with that test, which a missing coverage.py .pth file would cause, a changed sanction table is
one no policy reads, or a git command fails.

Exit status:
  0  the gate ran to its end, whatever survived, or select, reach, deal, or leg wrote its file
  1  the run was unfinished on any leg, a step could not run, or a last line FAILED <reason>
  2  a usage error
"""

from __future__ import annotations

import sys
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import ast
import bisect
import contextlib
import difflib
import functools
import hashlib
import importlib
import importlib.metadata
import io
import itertools
import math
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import tokenize
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from typing import Any, BinaryIO, TypeVar, override

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests" / "validation"))

import file_presence
import json_reader
import json_writer
import private_folder
import python_reader
import whole_number
from bounded_process import run_bounded
from dealing import deal
from duplication import SANCTION_SUFFIX
from flat_text import flat_text
from fsops_platform import PLATFORM_ALLOWANCE, platform_tokens_named
from git_client import GitClient, output_line
from job_pool import append_step_summary, worker_count
from job_selection import (
    host_job_seconds,
    imported_names,
    importers,
    python_imports,
    reached_suites,
    recorded_job_seconds,
)
from name_lists import listed_name, listed_names
from path_containment import relative_within, resolved_path
from path_keys import path_order
from process_exit import stated_exit
from suite_discovery import (
    PYTEST_ENVIRONMENT,
    RECORDED_TEST_SECONDS,
    labelled_options,
    labelled_shard,
    pytest_base,
    pytest_command,
    shard_count,
    shard_label,
)
from suite_names import is_suite_name
from text_lines import program_lines, text_lines
from type_check_roots import REPOSITORY_SKILLS
from typed_fields import FieldError, FieldReader
from validation_support import import_aliases, literal_lookups, qualified_name, repository_files

from deployer import platform_support

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MINUTES = 40
# The share of a whole leg's run, such as a local one, its reach pass may take, so the mutants always get the rest;
# a shard the workflow runs reads the reach its leg's reach shards measured, and gives its mutants the whole cap.
REACH_SHARE = 0.5
# A mutant's suite times out at this many times its unmutated seconds, and never sooner than the floor, so a mutant
# that makes a loop endless is killed rather than waited on.
SUITE_TIME_FACTOR = 3
MINIMUM_SUITE_SECONDS = 60.0
# Each leg's reaching suites run once unmutated under coverage in reach shards of their own, before any mutant runs,
# each shard capped at an hour. The select step deals them by what each is expected to cost there, as reach_cost gives
# it, into one shard for each REACH_FILL of what an hour of LEG_WORKERS workers holds, which leaves room for a suite
# that runs longer than expected, and at most MAX_REACH_SHARDS, the most either leg needs when a change reaches every
# suite: a reach shard holds a hosted runner every pull request's checks wait for.
REACH_MINUTES = 60
# The cores of the hosted runners the legs run on, whose workers each leg starts one of per core.
LEG_WORKERS = 4
REACH_FILL = 0.8
MAX_REACH_SHARDS = 4
# How long past the cap a suite already running may go on: every suite's bound is clipped to what is left before
# this stop, which .github/workflows/mutation.yml sets each leg's "Run the mutants" step's own time limit beyond,
# so the step ends, and its record is uploaded, before its job's time limit, which would run no later step.
STOP_GRACE_MINUTES = 8
# The most entries of a scratch folder left behind that its log line names.
SCRATCH_ENTRIES_SHOWN = 10
# The name of a reach's coverage data file, which coverage.py suffixes with `.` and each measured process's own
# name for the file that process writes, and `coverage combine` reads and deletes.
COVERAGE_DATA = "data"
# The most data, in bytes, each process of a suite's run may hold where platform_support.memory_bounded bounds it, on
# Linux, and the most it may commit where platform_support.process_tree's job object bounds it, on Windows, the
# unmutated reach run's as well as a mutant's, so a suite that needs more fails unmutated and is named. A
# mutant that allocates without end then fails its suite with a MemoryError instead of exhausting the runner, whose
# memory a leg's workers and every process their suites start share, and stopping the leg with every outcome it held.
MEMORY_BOUND = 2 << 30
# A line of a suite's output that shows a MemoryError raised, which Python raises at an allocation the bound refuses:
# pytest's `E` line of a failed test, its INTERNALERROR line when its own process ran out, its short summary of a test
# that failed or errored on one, or a traceback's last line, as a process the suite started prints it in the captured
# output. Each holds the exception's name alone or before its message, so a test whose source or name only mentions
# MemoryError, which pytest quotes indented or after `>`, is not read as one. A process ended by a signal with no such
# line still errors: RLIMIT_DATA, and a Windows job's limit, refuse an allocation rather than sending one, so that is a
# stated limit, not a form the bound produces; so is a Windows process that cannot commit memory past the job's limit
# for something other than an allocation Python makes, such as its stack's growth, which ends with a Windows status and
# no such line, so its run reads as errored. Two more stated limits: the end read back may start mid-line, so a line
# cut just before the name reads as one that raised it, which turns only an exit that would otherwise error into a
# kill; and an interpreter that aborts with a fatal error while out of memory prints no such line, so its run reads as
# errored.
MEMORY_ERROR = re.compile(rb"^(?:E +|INTERNALERROR> *|(?:FAILED|ERROR) .* - )?MemoryError(?::.*)?\r?$", re.MULTILINE)
# The reason the log gives for such a kill.
MEMORY_REASON = (
    f"a process ran out of memory, as one past the {MEMORY_BOUND >> 30} GiB each process of the suite may hold on "
    "Linux or commit on Windows does, so the mutant made it allocate without end"
)
# How much of a command's output is read back: the start and the end of a mutant's run, the start of a coverage step's,
# and the end of an unmutated suite's run, each run written to a file so that a long traceback cannot push its summary
# or its MemoryError past the limit.
OUTPUT_LIMIT = 4096
# How much of a failed coverage step's or unmutated suite's output its reason quotes: the end of it, where coverage.py
# names its error and pytest gives its summary of the tests that failed.
STEP_OUTPUT_CHARACTERS = 300
# What `coverage json` prints, exiting 1, when the combined data holds no line of a file its include list names: the
# suite ran, measured, and executed no line of the changed modules. `coverage combine`'s "No data to combine" instead
# means no measured process started, so the measurement itself failed, and stays a failed step.
NO_DATA_TO_REPORT = "No data to report."
# coverage.py's exit for an error, as coverage/cmdline.py names it ERR, which `coverage json` exits with when it prints
# NO_DATA_TO_REPORT. A coverage step that exits anything but 0 fails, but for that one.
COVERAGE_ERROR_EXIT = 1

KILLED = "killed"
TIMED_OUT = "timed out"
# A CI leg's timeout no local run confirmed: a runner's load can stretch a suite past its limit as surely as a mutant
# that makes a loop endless, so it judges nothing until a local run times out on the mutant too. No leg writes it; the
# report reads a CI leg's timeout so.
UNCONFIRMED = "timed out unconfirmed"
SURVIVED = "survived"
NOT_REACHED = "not reached"
NOT_RUN = "not run"
# A mutant a suite ran against ended with neither a pass nor a test failure, so that suite judged nothing.
ERRORED = "errored"
PASSED = "passed"
# pytest's exits that judge a mutant, as pytest.ExitCode numbers them and "Exit codes" in pytest's reference documents
# them: a test failed, or the run was interrupted, or ended in a usage error, either of which kills the mutant only
# when collecting a test module failed, as a mutant that breaks an import or the syntax does, or importing a
# conftest.py did, as a mutant that breaks a module the root conftest.py imports does; pytest reports a failed module,
# then exits with the usage error when the run named the module's tests by node id, since it then finds none of them,
# and a conftest.py it could not import with the usage error alone. Its internal error kills the mutant when
# COLLECTION_EXIT_FRAME shows a SystemExit ended the import of a test module. Any nonzero exit whose output shows a
# MemoryError raised, as MEMORY_ERROR reads it, kills the mutant too. Every other exit judges nothing: an interruption,
# another internal error, a usage error such as a node id it cannot resolve, each of UNJUDGED_EXITS, each NOT_READ
# names, and every exit pytest does not document, which a process's end gives instead: a signal's on POSIX, which
# subprocess reads as its negative number, as a kill or a Ctrl-C sends it, and a Windows status, such as an access
# violation's. Python itself exits 1 for an exception raised before pytest's main runs, and 2 for an error in its own
# command line, which read as pytest's: a stated limit, since every module a mutant changes is imported only once
# pytest's main runs, the root conftest.py's imports included, and the gate's command line is its own.
TESTS_FAILED_EXIT = 1
COLLECTION_EXITS = frozenset({2, 4})
INTERNAL_ERROR_EXIT = 3
# pytest's exits that judge no mutant, each with what it means, which the log gives beside the exit.
UNJUDGED_EXITS = {5: "no test collected"}
# The catalogues this module decides, each with the test that holds every entry of it, which ejryan89-skill-core's
# catalogue_tests.py reads.
CATALOGUE_TESTS = {
    "the exit codes pytest and coverage.py document": (
        "tests/tools/test_mutation_gate.py::test_every_documented_exit_is_read_or_named_not_read_and_never_both"
    ),
}
# Each exit pytest or coverage.py documents that the gate gives no reading of its own, by the program and the exit,
# with why. Every other documented exit is read: pytest's 0, TESTS_FAILED_EXIT, COLLECTION_EXITS, INTERNAL_ERROR_EXIT,
# and UNJUDGED_EXITS, where a mutant runs, and coverage.py's 0 and COVERAGE_ERROR_EXIT in a reach. Elsewhere pytest's 0
# alone is read: a suite that exits anything else unmutated fails unmutated, and one pytest lists with anything else
# runs whole. tools/mutation_gate.py starts no other program whose exit it reads: mutmut makes the mutants inside the
# gate's process, through mutmut_mutants, and GitClient reads every git command's exit.
NOT_READ = {
    "pytest 6": "MAX_WARNINGS_ERROR, which pytest exits with only past a --max-warnings or max_warnings the gate never "
    "sets: PYTEST_ENVIRONMENT empties PYTEST_ADDOPTS and pyproject.toml names neither; were it to come, the mutant's "
    "run errors, as any exit the gate does not read does",
    "coverage 2": "FAIL_UNDER, which only a report command exits with, when its total falls below a fail_under, which "
    "coverage_settings never sets; were it to come, `coverage json` fails as a step, as any exit but 0 does",
}
# The line pytest's report heads each test module it failed to collect with, the module's path between runs of
# underscores, as its section separator writes it. It is read wherever it lies in the first COLLECTION_SCAN_LIMIT bytes
# of the output, never only in its start: pytest writes its usage error's lines on stderr at once, one `ERROR: found no
# collectors for <node id>` line for each test a run named, and its report on its buffered stdout after them, so a
# run that named enough tests puts this line well past the first OUTPUT_LIMIT bytes. pytest prints this line for a
# module whose import raised and for no file it cannot find or node id it cannot resolve, each of which prints its own
# usage error, which judges nothing. Two stated limits. A line of this form that a conftest.py, a plugin, or a test
# whose output pytest does not capture, as under --capture=no, prints before the run is interrupted reads as a kill; no
# code here prints one. And a test module whose import the environment breaks in the mutant's run alone, such as by a
# transient OSError, reads as a kill, as such a conftest.py's does under CONFTEST_ERROR.
COLLECTION_ERROR = re.compile(rb"_+ ERROR collecting .+ _+\r?\n")
# What turns color off in every process of a suite's run, over a FORCE_COLOR or NO_COLOR the environment holds: pytest
# reads PY_COLORS before either, and Python, which colors a traceback, reads PYTHON_COLORS before either. A colored
# line, wrapped in escape codes, would not match COLLECTION_ERROR, CONFTEST_ERROR, or MEMORY_ERROR, each of which reads
# a line whole, so its mutant would error rather than be killed.
NO_COLOR_ENVIRONMENT = {"PY_COLORS": "0", "PYTHON_COLORS": "0"}
# How many bytes from the start of a suite's output are read for COLLECTION_ERROR, a line at a time, each line read at
# most OUTPUT_LIMIT bytes, a longer one in pieces of which only the first can match, so a suite that floods its
# output is read in bounded time and memory. Each test a run names puts a line of a few hundred bytes before the
# heading, so this holds thousands of them, more than any suite here holds. A heading past it is not read, so its
# mutant is errored, never killed.
COLLECTION_SCAN_LIMIT = 4 << 20
# What the log of an errored run adds when its output ran past COLLECTION_SCAN_LIMIT with no heading in the part read.
COLLECTION_SCAN_CUT = (
    f"; no failed collection's heading in the first {COLLECTION_SCAN_LIMIT >> 20} MiB of its output, the rest of "
    "which was not read"
)
# The line pytest opens its output with when importing a conftest.py raised an Exception, whatever its kind. Two
# stated limits. A SystemExit raised there ends Python with exit 1 and prints no such line, so it reads as a test
# failure, and a KeyboardInterrupt ends it by a signal, which errors. An Exception the environment raises at the root
# conftest.py's import after the unmutated run passed, such as a transient OSError, reads as a kill, as a failed
# collection does.
CONFTEST_ERROR = re.compile(rb"^ImportError while loading conftest '", re.MULTILINE)
# The frame of pytest's own import of a test module, as the traceback of its internal error prints it. pytest collects
# any other exception that import raises as a failed module, but lets a SystemExit or a KeyboardInterrupt end its run,
# and only a SystemExit ends it with an internal error, so that exit with this frame is a SystemExit raised while a test
# module was imported: skill_roots.MissingSibling, which `sibling_scripts` raises when a mutant breaks its call, or any
# other exit at import. The unmutated suite collected, so the mutant raised it. The frame is read in the start and the
# end of the output; a traceback so deep that it lies between them, or a line the stderr pytest writes after the
# traceback cuts where its stdout's buffer filled, reads as errored, a stated limit. Three more, none of which any
# module the gate mutates meets: a KeyboardInterrupt raised at import ends the run as an interruption with no collection
# error, and an os._exit there ends pytest with no traceback, so each reads as errored; and a SystemExit raised outside
# a test module's import whose message holds a line reading as this frame, which pytest prefixes with INTERNALERROR> as
# it does every line of the message, reads as a kill. MissingSibling's message is one line. A pytest.exit at import is
# collected as a failed module, an Exception in pytest's terms, and kills as any failed collection does.
COLLECTION_EXIT_FRAME = re.compile(
    rb'^INTERNALERROR> +File "[^"\r\n]*", line \d+, in importtestmodule\r?$', re.MULTILINE
)

# A mutant mutmut's operators must make, checked before every run, so a release that stops making it fails the gate
# rather than reporting fewer mutants.
CANARY_SOURCE = "def add(a):\n    return a + 1\n"
CANARY_MUTANT = "def add(a):\n    return a - 1\n"
# The canary's mutant must be made when its line is asked for and not when only another line is, so a release that
# stops honoring the line filter fails the gate rather than mutating whole modules again.
CANARY_LINE = frozenset({2})
CANARY_OTHER_LINE = frozenset({1})
# A suite whose reach every reach pass checks first: its test runs parent() in the suite's own process and child() in a
# process it starts, so a coverage.py release, an install layout, or an interpreter that no longer starts measuring
# from COVERAGE_PROCESS_START, or no longer names a child's lines with the test that started it, fails the gate rather
# than leaving every mutant not reached.
MEASUREMENT_MODULE = "canary.py"
MEASUREMENT_SOURCE = (
    "import sys\n\n\ndef parent():\n    return 1\n\n\ndef child():\n    return 2\n\n\n"
    'if __name__ == "__main__":\n    print(child())\n'
)
MEASUREMENT_SUITE = "test_canary.py"
MEASUREMENT_TESTS = (
    "import subprocess\nimport sys\nfrom pathlib import Path\n\nimport canary\n\n\n"
    "def test_canary():\n    assert canary.parent() == 1\n"
    '    subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("canary.py"))], check=True)\n'
)
# coverage.py's warnings name what a measured process did not import; a suite that checks a child's stderr would read
# them as its child's output, so none is printed.
COVERAGE_WARNINGS = (
    "no-data-collected",
    "module-not-imported",
    "module-not-measured",
    "module-not-python",
    "include-ignored",
    "already-imported",
    "couldnt-parse",
    "no-ctracer",
    "no-sysmon",
)
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.MULTILINE)
# The folder of the validation policies, each of which names the sanction table it reads as a module-level string
# bound to a name ending in POLICY_TABLE_SUFFIX, such as FSOPS_ALLOWANCE = "FSOPS_ALLOWED".
POLICY_FOLDER = "tests/validation"
POLICY_TABLE_SUFFIX = "ALLOWANCE"
# The folder of the validation programs, the runner and the known-failure check, each beside its own suite.
VALIDATION_FOLDER = "tests"
# The legs, each a runner of one platform, by the name platform_support.PLATFORM_NAME gives it. The Linux leg runs
# every module's mutants and the Windows leg those runs_on_windows selects.
LINUX_LEG = "Linux"
WINDOWS_LEG = "Windows"
LEGS = (LINUX_LEG, WINDOWS_LEG)
# What a suite's reach costs beyond its recorded seconds, as the reach jobs' logs show it: each run of a suite starts
# its processes under coverage.py and has its data combined and reported and its tests listed, a time no suite is too
# short to need, and coverage.py slows what the suite runs, more on Windows, where each process a suite starts costs
# more.
REACH_START_SECONDS = 6.0
REACH_SLOWDOWN = {LINUX_LEG: 1.25, WINDOWS_LEG: 1.6}
# A suite expected to cost more than this is measured in the shards Validation runs it in, each part dealt on its own,
# since a long suite's cost varies most and one worker measures it alone: at a quarter of the hour, one that takes
# three times what it is expected to still ends inside it.
REACH_PART_SECONDS = 15 * 60.0
# The modules a module's behavior differs on Windows through by design: the platform seam, and the ejryan89-skill-core
# modules CLAUDE.md names as its exceptions, which find a program, hold a process tree, probe a process, hold every
# ctypes binding, name a reserved device, probe a link or a junction, key a path by asking each directory on it whether
# it folds case, hint how to install the PDF tool, hold a file lock, rename refusing an existing destination, wait
# for a file another process replaces, and place a per-user folder in the runtime or temporary directory.
PLATFORM_MODULES = frozenset(
    {
        "platform_support",
        "executable_locator",
        "job_tree",
        "process_identity",
        "ctypes_bindings",
        "device_names",
        "link_probe",
        "path_keys",
        "pdf_tool",
        "file_lock",
        "refusing_rename",
        "atomic_file",
        "private_folder",
    }
)
# The values Python gives each platform its own of, which PLATFORM_TOKENS does not catalogue, since reading them is
# portable: the path, search-path, and line separators, the alternative separator only Windows has, and the null
# device, read from os or os.path.
PLATFORM_VALUES = frozenset(
    {
        *(f"os.{name}" for name in ("sep", "altsep", "pathsep", "linesep", "devnull")),
        *(f"os.path.{name}" for name in ("sep", "altsep", "pathsep", "devnull")),
    }
)
# The files the steps of a run split across jobs hand on, in the folder each step is given: the selection, a whole
# leg's outcomes, one shard's, and a local run's that completed a leg.
MUTANTS_FILE = "mutants.json"
# The branch a merge train's pull request is opened from, `chore/merge-train-<n>`, as the worktree of its kind and
# name is: its members each had their own gate, and it adds no lines of its own, so its run has nothing to judge.
MERGE_TRAIN_BRANCH = "chore/merge-train-"
OUTCOMES_FILE = "outcomes-{leg}.json"
SHARD_FILE = "outcomes-{leg}-{shard}.json"
LOCAL_FILE = "local-{leg}.json"
REACH_FILE = "reach-{leg}-{shard}.json"
DEAL_FILE = "deal.json"
STATUSES = (KILLED, TIMED_OUT, SURVIVED, NOT_REACHED, NOT_RUN, ERRORED)
# Why a leg left a mutant not run: its leg step stopped before its end, the local run that ran it again did, or a cap,
# the leg's or the local run's, cut the run short, which is the one cause a step that reached its end leaves; and how
# each module's line names the cause.
STEP_STOPPED = "step stopped"
LOCAL_STOPPED = "local run stopped"
CAPPED = "capped"
NOT_RUN_CAUSES = (STEP_STOPPED, LOCAL_STOPPED, CAPPED)
CUT_BY = {
    STEP_STOPPED: "A leg step that stopped before its end",
    LOCAL_STOPPED: "A local run that stopped before its end",
    CAPPED: "The cap",
}
# A leg's mutants are dealt into shards, each a job of its own with its own cap, at most MAX_SHARDS, so a small
# change runs as one job and a large one in a shard's share of the time.
MAX_SHARDS = 8
# The deal step deals each leg's mutants by what each costs when it survives every suite planned for it, into one
# shard for each MUTANT_FILL of what a leg's cap of LEG_WORKERS workers holds, at most MAX_SHARDS and at most one a
# mutant: a mutant a suite kills ends sooner, so a shard so dealt ends early rather than late.
MUTANT_FILL = 0.8
# The least a mutant weighs in the deal: one no suite reaches costs nothing, but each shard the count names must hold a
# mutant, which a positive weight on every mutant ensures, since an empty shard is then always the lightest.
MUTANT_FLOOR_SECONDS = 1.0
# Where a finished run's join leaves its verdict for the next run of the pull request, under the folder it was given,
# and where the select step finds the one the workflow restored.
VERDICT_FOLDER = "verdict"
VERDICT_FILE = "verdict.json"
# The gate's own module, and the files whose change runs the gate again whatever suite they reach: its lock, its
# workflow, and pytest's configuration, which every suite reads and no import or name shows.
GATE_MODULE = "tools/mutation_gate.py"
GATE_FILES = ("requirements/requirements-mutation.txt", ".github/workflows/mutation.yml", "pyproject.toml")


# Commands whose program the commands reader cannot read, by the scope that starts them, and why.
COMMANDS_ALLOWED = {
    "run_suite": "starts pytest as the runner does, through suite_discovery.pytest_command",
    "measured_reach": "starts pytest as the runner does, through suite_discovery.pytest_command",
    "suite_tests": "starts pytest as the runner does, through suite_discovery.pytest_command",
}
INDIRECTION_ALLOWED = {
    "mutmut_mutants": "imports mutmut's mutation module and libcst, which only the Mutation workflow installs, at the "
    "call, so the type check and every other run of this module import nothing of mutmut or libcst",
}


class RecordError(RuntimeError):
    """A selection or a leg's run the join cannot read as the step that wrote it writes it, which stops the join."""


class OlderRecordError(RecordError):
    """A record an earlier release of the gate wrote, which this one does not read. `fault` says so without the step
    its message ends with, for a run that is itself the step."""

    def __init__(self, fault: str, step: str) -> None:
        super().__init__(f"{fault}: {step}")
        self.fault = fault


class RecordFieldError(FieldError, RecordError):
    """A record's field of a kind its step does not write."""


READ = FieldReader(RecordFieldError)


@dataclass(frozen=True)
class Change:
    """What a mutant changes in its module's text: the characters from `start` up to `end` replaced by `text`, so its
    record grows with the mutation rather than with the module's length."""

    start: int
    end: int
    text: str

    def applied(self, source: str) -> str:
        """The module's text with the change made in it."""
        return source[: self.start] + self.text + source[self.end :]


@dataclass(frozen=True)
class Mutant:
    module: str
    line: int
    before: str
    after: str
    # The mutant as its change to the text the selection's digest names, which a leg rebuilds it from.
    change: Change
    # Whether the mutant's line runs when the module is imported, outside every function's body.
    at_import: bool = False
    # For a mutant of a module-level assignment whose names only the module's functions read, the lines that read
    # them; None when what the mutant changes is not bounded by such lines.
    readers: frozenset[int] | None = None


@dataclass(frozen=True)
class Reach:
    """A suite's unmutated run: its seconds, the lines of each changed module it executed, and, for each line only
    the suite's own tests executed, those tests' node ids; a line it executed that `tests` leaves out runs the
    whole suite."""

    seconds: float
    lines: Mapping[str, frozenset[int]]
    tests: Mapping[str, Mapping[int, frozenset[str]]] = field(default_factory=dict)
    # How many tests pytest listed for the suite, 0 when it could not list them, which runs it whole.
    collected: int = 0
    # Why the reach misses what a process the suite started ran, as coverage_reach finds it, which measure_reach
    # names the suite as failed with; empty when nothing shows it does.
    late: str = ""


@dataclass(frozen=True)
class ReachTimedOut:
    """A suite's unmutated run that reached the time limit its reach was given, which alone of the reach's ends the
    limit causes: its coverage steps have bounds of their own, and a failure says why in a string. measure_reach gives
    each suite what the reach pass's share of the run has left, so there this is the cap leaving the suite's reach
    unmeasured, and the measurement canary, which gives its suite a fixed limit, names it as timed out unmutated."""


REACH_TIMED_OUT = ReachTimedOut()


@dataclass(frozen=True)
class Outcome:
    mutant: Mutant
    status: str
    suites: tuple[str, ...] = ()
    # How many of each suite's tests ran, in the order of `suites`, 0 for a whole suite; a suite past the end ran whole.
    tests: tuple[int, ...] = ()


@dataclass(frozen=True)
class SelectedModule:
    """A changed module: how many lines the pull request adds or changes in it, the mutants of those lines, each
    sanction table holding one with the policy that reads it, whether the Windows leg runs its mutants too, the SHA-256
    of the text the mutants were made from, by which a step that runs them checks it rebuilds them from it, and each of
    its own checks whose body holds a changed line, which made no mutant, by its class and method."""

    module: str
    lines: int
    mutants: tuple[Mutant, ...]
    tables: tuple[tuple[str, str], ...]
    windows: bool
    digest: str = ""
    checks: tuple[str, ...] = ()


@dataclass(frozen=True)
class Carried:
    """An earlier run's finished verdict a run carries instead of running its mutants: the run, the commit it tested,
    and its summary."""

    run: str
    head: str
    summary: str


@dataclass(frozen=True)
class Selected:
    """What a run mutates: the base it diffs against, the mutmut release that made the mutants, each module, the
    commit the select step's checkout held, whose suites the legs run, which a local run must run at too, the suites
    that reach a module with a mutant, as reaching_suites selects them, the earlier verdict the run carries, if it
    carries one, the pull request's head that commit merges, as pull_request_head reads it, empty when it merges
    none, and, for each leg with a mutant to run, its reaching suites dealt into reach shards and those no shard
    measures, as dealt_reach deals them."""

    base: str
    mutmut: str
    modules: tuple[SelectedModule, ...]
    head: str = ""
    suites: tuple[str, ...] = ()
    carried: Carried | None = None
    pull_head: str = ""
    reach: dict[str, tuple[tuple[str, ...], ...]] = field(default_factory=dict)
    unmeasurable: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # Each needed leg's deal of its mutants into shards, as the deal step's record holds it, which a step reads beside
    # the selection: the selection's own record never holds it, so it takes no part in comparing two selections.
    dealt: dict[str, tuple[int, dict[str, list[int]]]] = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class LocalRun:
    """A run on a contributor's machine of the mutants a CI leg left without a verdict, which completes that leg's
    record: its cap, its seconds and workers, the places in each module's list of the mutants it ran, the suites that
    failed unmutated or whose reach its cap left unmeasured there, its outcome of each mutant it ran, in the order of
    the places, and whether it reached its end, which a record it writes as it goes does not, so the mutants it had not
    reached are not run. The CI leg's own outcomes stay as the leg wrote them. A run that resumed one that stopped
    before its end, as resumed_run joins them, counts its `runs`, and names in `kept` each module's places whose
    outcome an earlier run reached, which its own failed and unmeasured suites did not judge. `head` is the commit it
    ran at, as the selection records it, or empty in a record written before the step recorded one."""

    minutes: int
    seconds: float
    workers: int
    mutants: dict[str, list[int]]
    failed_suites: dict[str, str]
    unmeasured_suites: list[str]
    outcomes: dict[str, list[Outcome]] = field(default_factory=dict)
    ended: bool = True
    kept: dict[str, list[int]] = field(default_factory=dict)
    runs: int = 1
    head: str = ""


@dataclass
class LegRun:
    """One leg's run: its cap, its seconds and workers, each module's outcomes in the order of its mutants, the
    suites that failed unmutated or whose reach its cap left unmeasured, each module's estimated worker-seconds of
    mutant runs and the worker-seconds the cap left for them once the reach pass ended, the local run that
    completed it, if one did, and whether the leg is itself a run on this machine, the whole gate in one process,
    whose timeouts confirm themselves. Every leg the leg step writes is a CI leg's, and no record holds the flag. A
    shard's run holds the outcomes of its share of the leg's mutants alone, `shard` numbering it from 1 of `shards`; a
    whole leg's, or one joined from its shards, has `shard` 0, and its workers and estimates are its shards' summed,
    its seconds the longest shard's, and its suites each shard's. `stopped` names each shard, 0 for the whole leg,
    whose step stopped before its end, leaving a record written as it went or none, so the mutants it had not reached
    are not run; a leg with no record at all has `minutes` 0. `dealt` names, for a leg joined from its shards, each
    module's shard that ran the mutant at each place, so a mutant not run is put down to its own shard's stop or cap;
    a run of one step, a whole leg's or a shard's, has none, its own `shard` having run every place."""

    name: str
    minutes: int
    seconds: float
    workers: int
    outcomes: dict[str, list[Outcome]]
    failed_suites: dict[str, str]
    unmeasured_suites: list[str]
    needed: dict[str, float] = field(default_factory=dict)
    available: float = 0.0
    local: LocalRun | None = None
    confirms: bool = False
    shard: int = 0
    shards: int = 1
    stopped: tuple[int, ...] = ()
    dealt: dict[str, list[int]] = field(default_factory=dict)

    @property
    def open_suites(self) -> list[str]:
        """The suites whose reach went unmeasured where the leg's open mutants last ran: the local run's when one
        completed the leg, since it ran again every mutant those of the CI run could have killed."""
        return self.local.unmeasured_suites if self.local else self.unmeasured_suites

    @property
    def failed_open(self) -> dict[str, str]:
        """The suites that failed unmutated where the leg's open mutants last ran, each with why: the local run's when
        one completed the leg, since it ran again every mutant those of the CI run could have killed. Such a suite ran
        against no mutant, so it might have killed one that survived or that no measured suite reached, as an
        unmeasured suite might."""
        return self.local.failed_suites if self.local else self.failed_suites


@dataclass
class ReachRun:
    """One reach shard's run of a leg's reaching suites, unmutated under coverage: the leg, the shard, from 1, of
    `shards`, the commit it measured at, each suite's reach it measured, the suites that failed unmutated, each with
    why, and those its cap left unmeasured, and whether its step reached its end, which a record it writes as it goes
    does not, so a suite of the shard it names no outcome of is unmeasured."""

    leg: str
    shard: int
    shards: int
    head: str
    reach: dict[str, Reach]
    failed_suites: dict[str, str]
    unmeasured_suites: list[str]
    ended: bool = True


def judged_outcomes(leg: LegRun) -> dict[str, list[Outcome]]:
    """Each module's outcomes as the report reads a leg: the local run's at each place it ran, and the leg's own at
    every other, a CI leg's timeout read as UNCONFIRMED, since only a run on this machine confirms one: a local run
    that completed the leg, or a leg that is itself such a run."""
    local = leg.local
    found = {}
    for module, outcomes in leg.outcomes.items():
        ran = dict(zip(local.mutants.get(module, ()), local.outcomes.get(module, ()), strict=True)) if local else {}
        found[module] = [
            ran[place]
            if place in ran
            else replace(outcome, status=UNCONFIRMED)
            if outcome.status == TIMED_OUT and not leg.confirms
            else outcome
            for place, outcome in enumerate(outcomes)
        ]
    return found


def verdict(outcomes: Sequence[Outcome]) -> Outcome:
    """One mutant's outcome from each leg that ran it: killed or timed out when any leg's suites failed on it, a timeout
    counting only once a local run confirmed it, not run when none did and a leg left it untested, timed out
    unconfirmed when a CI leg's suite ran past its limit and no local run confirmed it, or errored when a leg's suite
    ended with neither a pass nor a test failure, any of which that leg might have killed, survived when a leg's suites
    all passed, and not reached when no leg's suites executed its statement."""
    for status in (KILLED, TIMED_OUT, NOT_RUN, UNCONFIRMED, ERRORED, SURVIVED, NOT_REACHED):
        for outcome in outcomes:
            if outcome.status == status:
                return outcome
    raise ValueError("no leg ran the mutant")


@dataclass
class ModuleReport:
    module: str
    # How many lines the pull request adds or changes in the module.
    lines: int
    # Each sanction table holding a changed line, which made no mutant, with the policy that reads it.
    tables: tuple[tuple[str, str], ...] = ()
    # Each leg that ran the module's mutants, in LEGS order, with its outcome of each, in the order of the mutants.
    legs: dict[str, list[Outcome]] = field(default_factory=dict)
    # Each of the module's own checks whose body holds a changed line, which made no mutant, as SelectedModule holds it.
    checks: tuple[str, ...] = ()

    @property
    def outcomes(self) -> list[Outcome]:
        """Each mutant's verdict over the legs that ran it."""
        return [verdict(found) for found in zip(*self.legs.values(), strict=True)]

    @property
    def cut_short(self) -> bool:
        return any(outcome.status == NOT_RUN for outcome in self.outcomes)

    def ran(self, index: int) -> dict[str, Outcome]:
        """Each leg's outcome of the module's mutant at `index`."""
        return {leg: outcomes[index] for leg, outcomes in self.legs.items()}


@dataclass
class Report:
    base: str
    mutmut: str
    modules: list[ModuleReport]
    legs: list[LegRun]


# Makes a module's mutants, each as the module's whole text, of the nodes that start on the given lines.
Generator = Callable[[str, str, frozenset[int]], list[str]]
# Runs a suite in a worktree within a time limit, only the tests whose node ids it is given when it is given any, and
# says whether they passed, failed (KILLED), or timed out.
SuiteRunner = Callable[[Path, str, float, Sequence[str]], str]
# Runs a suite unmutated in a worktree, measuring the changed modules, and gives its Reach, REACH_TIMED_OUT when the
# suite reached the time limit it was given, or why it has none.
ReachRunner = Callable[[Path, str, Sequence[str], float], "Reach | ReachTimedOut | str"]
Clock = Callable[[], float]
T = TypeVar("T")
# A module's count of changed lines, the mutants of those lines, each changed sanction table with its policy, and each
# changed check of its own.
Selection = tuple[int, list[Mutant], tuple[tuple[str, str], ...], tuple[str, ...]]


def is_gate_module(path: str) -> bool:
    """Whether the gate mutates a changed file: a Python module under deployer/ or tools/, in a skill's or a
    repository skill's scripts/, a validation policy directly under POLICY_FOLDER, or a validation program directly
    under tests/, such as tests/run_validation.py, that is not a suite or a conftest.py. A policy's or a program's
    mutants run, as any module's do, against the suites that executed their lines, its own suite,
    test_<module>.py beside it, among them. The other modules under tests/ are the suites' own fixtures, which those
    suites alone use."""
    pure = PurePosixPath(path)
    if pure.suffix != ".py" or is_suite_name(pure.name) or pure.name == "conftest.py":
        return False
    parts = pure.parts
    return (
        parts[0] in ("deployer", "tools")
        or pure.parent.as_posix() in (VALIDATION_FOLDER, POLICY_FOLDER)
        or (parts[0] == "skills" and len(parts) > 3 and parts[2] == "scripts")
        or (parts[:2] == PurePosixPath(REPOSITORY_SKILLS).parts and len(parts) > 4 and parts[3] == "scripts")
    )


def branches_on_platform(tree: ast.Module) -> bool:
    """Whether a module's code reads the platform: names a token of any kind the platform policy's PLATFORM_TOKENS
    catalogues, as that policy reads it (a qualified name such as `sys.platform` in any expression, a comparison, a
    method call on it, a `match` subject, an assignment, a subscript, or an argument alike, one named through a
    literal lookup by name or `hasattr`, a platform module imported, a keyword only one platform's subprocess takes, a
    Windows environment name, a platform command or path, or a program's Windows extension), or reads one of
    PLATFORM_VALUES, directly or through a lookup by a literal name in any form literal_lookups reads, as
    `vars(os)["sep"]`. Each name is read through the module's imports. A value read from the platform may
    decide what the module does anywhere it flows, and a test of whether a name exists decides on the platform too, so
    every read counts. A token in a comment, a docstring, or a test case is not read."""
    if platform_tokens_named(tree):
        return True
    aliases = import_aliases(tree)

    def platform_value(node: ast.AST) -> bool:
        if isinstance(node, (ast.Name, ast.Attribute)):
            return qualified_name(node, aliases) in PLATFORM_VALUES
        if isinstance(node, ast.ImportFrom):
            return not node.level and any(f"{node.module}.{alias.name}" in PLATFORM_VALUES for alias in node.names)
        return any(
            f"{qualified_name(lookup.receiver, aliases)}.{literal}" in PLATFORM_VALUES
            for lookup, literal in literal_lookups(
                node, lambda function: [qualified_name(function, aliases)], tests=True
            )
        )

    # ast.walk reaches every Name and Attribute, so `os.sep` inside `os.sep.join(parts)` is read on its own.
    return any(platform_value(node) for node in ast.walk(tree))


def runs_on_windows(module: str, source: str) -> bool:
    """Whether the Windows leg runs a module's mutants as well as the Linux leg: the module is one of PLATFORM_MODULES,
    holds a PLATFORM_ALLOWED table, imports one of PLATFORM_MODULES, or its own code reads the platform, as
    branches_on_platform reads it. Its behavior then differs on Windows by design, as a drive letter or a share a
    path's key folds, a name NTFS folds, an 8.3 name, a junction, or a process tree, so a mutant whose effect shows
    only there survives Linux however well it is tested."""
    tree = python_reader.parse(source)
    return (
        PurePosixPath(module).stem in PLATFORM_MODULES
        or any(sanction_table(statement) == PLATFORM_ALLOWANCE for statement in tree.body)
        or bool(imported_names(tree) & PLATFORM_MODULES)
        or branches_on_platform(tree)
    )


def changed_modules(root: Path, base: str, git: GitClient) -> list[str]:
    """The modules the gate mutates among the files the commits since the merge base with `base` change, deleted
    files left out."""
    names = git.names(["diff", "--name-only", "--no-renames", "--diff-filter=d", f"{base}...HEAD"], directory=root)
    return sorted(name for name in names if is_gate_module(name))


INT_PARSE_ALLOWED = {
    "changed_lines": "git writes a hunk header's numbers, and a diff prefixes each line of a file's text",
}


def changed_lines(diff: str) -> set[int]:
    """The new side's line numbers each hunk of a zero-context diff adds or changes."""
    lines: set[int] = set()
    for match in HUNK.finditer(diff):
        start, count = int(match.group(1)), int(match.group(2) or "1")
        lines.update(range(start, start + count))
    return lines


def describe(original: str, mutated: str) -> tuple[int, str, str]:
    """The first line a mutant changes, and that line's text before and after, each flattened to one line."""
    old, new = text_lines(original), text_lines(mutated)
    for tag, first, last, new_first, new_last in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag != "equal":
            return first + 1, flat_text(" ".join(old[first:last])), flat_text(" ".join(new[new_first:new_last]))
    raise ValueError("the mutant is the module unchanged")


def change_of(source: str, mutated: str) -> Change:
    """The shortest change that turns a module's text into a mutant's: what lies between the longest text they start
    with and the longest they end with, which do not overlap. Each is found by halving its length, comparing whole
    slices rather than a character at a time, so a long module's many mutants take time in their count.

    bisect does the halving over each length from one up, the first that differs being one past the longest shared:
    the function holds no loop of its own, so none of its mutants can run without end."""
    shortest = min(len(source), len(mutated))
    start = bisect.bisect_left(range(1, shortest + 1), True, key=lambda size: source[:size] != mutated[:size])
    end = bisect.bisect_left(
        range(1, shortest - start + 1),
        True,
        key=lambda size: source[len(source) - size :] != mutated[len(mutated) - size :],
    )
    return Change(start, len(source) - end, mutated[start : len(mutated) - end])


def function_body_lines(tree: ast.Module) -> frozenset[int]:
    """The lines of every function's body, which run when the function is called rather than at import."""
    lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            lines.update(range(node.body[0].lineno, (node.body[-1].end_lineno or node.body[-1].lineno) + 1))
    return frozenset(lines)


def top_statement(tree: ast.Module, line: int) -> ast.stmt | None:
    """The statement of the module's body that holds a line, or None for a line between them, such as a decorator's,
    which no assignment holds."""
    for statement in tree.body:
        if statement.lineno <= line <= (statement.end_lineno or statement.lineno):
            return statement
    return None


def bound_names(statement: ast.stmt) -> frozenset[str]:
    """The names a module-level assignment binds, or none when it is not one or also stores into an attribute or an
    item, which changes an object some other name holds."""
    if isinstance(statement, ast.Assign):
        targets = statement.targets
    elif isinstance(statement, ast.AnnAssign) and statement.value is not None:
        targets = [statement.target]
    else:
        return frozenset()
    names = set()
    for node in (node for target in targets for node in ast.walk(target)):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif not isinstance(node, ast.Tuple | ast.List | ast.Starred | ast.expr_context):
            return frozenset()
    return frozenset(names)


def sanction_table(statement: ast.stmt | None) -> str | None:
    """The name a module-level sanction table binds, an assignment to one name ending in SANCTION_SUFFIX, such as
    FSOPS_ALLOWED; None for any other statement."""
    if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
        target = statement.targets[0]
    elif isinstance(statement, ast.AnnAssign):
        target = statement.target
    else:
        return None
    return target.id if isinstance(target, ast.Name) and target.id.endswith(SANCTION_SUFFIX) else None


def changed_tables(tree: ast.Module, changed: frozenset[int]) -> list[str]:
    """The sanction tables of a module's body that hold a changed line, in line order."""
    return [
        name
        for statement in tree.body
        if (name := sanction_table(statement))
        and any(statement.lineno <= line <= (statement.end_lineno or statement.lineno) for line in changed)
    ]


def policy_tables(tree: Path) -> dict[str, str]:
    """Each sanction table name a validation policy reads, with the policy's path: a module under POLICY_FOLDER, not a
    suite, that binds the name as a string at module level to a name ending in POLICY_TABLE_SUFFIX."""
    found: dict[str, str] = {}
    for path in file_presence.matching(tree / POLICY_FOLDER, "*.py"):
        if is_suite_name(path.name):
            continue
        for statement in python_reader.parse(path.read_bytes().decode("utf-8"), str(path)).body:
            if (
                isinstance(statement, ast.Assign)
                and isinstance(statement.value, ast.Constant)
                and isinstance(statement.value.value, str)
                and statement.value.value.endswith(SANCTION_SUFFIX)
                and any(
                    isinstance(target, ast.Name) and target.id.endswith(POLICY_TABLE_SUFFIX)
                    for target in statement.targets
                )
            ):
                found.setdefault(statement.value.value, f"{POLICY_FOLDER}/{path.name}")
    return found


def unread_tables(module: str, tables: Iterable[str], policies: Mapping[str, str]) -> str | None:
    """Why the gate cannot run when a changed sanction table is one no policy reads, which no mutant of it would be
    checked by; None when a policy reads each."""
    unread = [name for name in tables if name not in policies]
    if not unread:
        return None
    names = ", ".join(unread)
    return (
        f"{module} changes {names}, which no validation policy under {POLICY_FOLDER} reads, so the gate would leave "
        f"it unchecked: add the policy that reads it, or rename the table so its name does not end in {SANCTION_SUFFIX}"
    )


def own_checks(module: str, tree: ast.Module, elsewhere: str) -> dict[str, range]:
    """The lines of the body of each check of a validation policy that no suite runs, by its class and method: the test
    methods of a module-level class whose base is `unittest.TestCase`, in a module of POLICY_FOLDER, which only a
    validation run starts. `elsewhere` is the text of every other Python file: a class one of them constructs has a
    suite that runs its checks, so it has none here, and neither does one with another base, such as PullRequestChecks,
    whose checks the suites start through the runner."""
    if PurePosixPath(module).parent != PurePosixPath(POLICY_FOLDER):
        return {}
    aliases = import_aliases(tree)
    return {
        f"{policy.name}.{check.name}": range(check.body[0].lineno, (check.end_lineno or check.lineno) + 1)
        for policy in tree.body
        if isinstance(policy, ast.ClassDef)
        and [qualified_name(base, aliases) for base in policy.bases] == ["unittest.TestCase"]
        and not re.search(rf"\b{policy.name}\(", elsewhere)
        for check in policy.body
        if isinstance(check, ast.FunctionDef) and check.name.startswith("test")
    }


class NameReaders(ast.NodeVisitor):
    """The lines that load any of some names, and whether any load runs at import: outside a function's body, in a
    decorator, a default, or an annotation."""

    def __init__(self, names: frozenset[str]) -> None:
        self.names = names
        self.lines: set[int] = set()
        # The lines of the loads that run at import.
        self.at_import: set[int] = set()
        self.depth = 0

    @override
    def visit_Name(self, node: ast.Name) -> None:
        if node.id in self.names and isinstance(node.ctx, ast.Load):
            (self.lines if self.depth else self.at_import).add(node.lineno)

    def visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda) -> None:
        for part in [*getattr(node, "decorator_list", ()), node.args, getattr(node, "returns", None)]:
            if part is not None:
                self.visit(part)
        self.depth += 1
        for statement in node.body if isinstance(node.body, list) else [node.body]:
            self.visit(statement)
        self.depth -= 1

    visit_FunctionDef = visit_AsyncFunctionDef = visit_Lambda = visit_function


def docstrings(tree: ast.Module) -> set[int]:
    """The ids of the module's, its classes', and its functions' docstring nodes, which no code reads by name."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def reached_otherwise(tree: ast.Module, source: str, names: frozenset[str]) -> bool:
    """Whether the module may reach a name other than by loading it as a variable: as an attribute, a parameter, a
    keyword, an import alias, a `global` statement, or a string, such as `globals()` or `getattr` would take."""
    loaded = {(node.lineno, node.col_offset) for node in ast.walk(tree) if isinstance(node, ast.Name)}
    # A lone CR ends a line of Python, so tokenize reads it as the parser does only through universal newlines.
    for token in tokenize.generate_tokens(io.StringIO(source, newline=None).readline):
        if token.type == tokenize.NAME and token.string in names and token.start not in loaded:
            return True
    words = re.compile(rf"\b(?:{'|'.join(map(re.escape, sorted(names)))})\b")
    skipped = docstrings(tree)
    return any(
        isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in skipped
        and words.search(node.value)
        for node in ast.walk(tree)
    )


def name_readers(
    tree: ast.Module, source: str, statement: ast.stmt, mentioned_elsewhere: Callable[[str], bool]
) -> frozenset[int] | None:
    """For a statement of the module's body that assigns, the lines that read a name it binds, when only the module's
    functions read them: none at import, nothing reached any other way, and no other file of the repository naming
    one, which an import of it or a test of the table would. None otherwise.

    The mutant changes only the value the names are bound to, so only a line that reads one can tell it apart, and the
    tests that ran those lines are the tests that can kill it."""
    names = bound_names(statement)
    if not names or any(mentioned_elsewhere(name) for name in names) or reached_otherwise(tree, source, names):
        return None
    readers = NameReaders(names)
    readers.visit(tree)
    return None if readers.at_import else frozenset(readers.lines)


def module_mutants(
    module: str,
    source: str,
    changed: frozenset[int],
    generate: Generator,
    mentioned_elsewhere: Callable[[str], bool] = lambda name: True,
) -> list[Mutant]:
    """Every distinct mutant of a module whose first changed line is one the pull request changed, in line order, each
    marked when its line runs at import, with the lines that read what a module-level assignment binds.

    A line of a sanction table makes none: the module's suites never read the table, and the validation policy that
    owns it, which the gate does not run, fails an entry that does not match what the module holds."""
    if not changed:
        return []
    tree = python_reader.parse(source)
    bodies = function_body_lines(tree)
    # Each statement's readers, by its first line, since every mutant of a table shares them.
    readers: dict[int, frozenset[int] | None] = {}
    mutants = []
    for text in dict.fromkeys(generate(module, source, changed)):
        if text == source:
            continue
        line, before, after = describe(source, text)
        if line in changed:
            # A line in a function's body lies in a top statement that defines a function or a class, which binds
            # no name an assignment would, so it gets no readers.
            statement = top_statement(tree, line)
            if sanction_table(statement):
                continue
            if statement and statement.lineno not in readers:
                readers[statement.lineno] = name_readers(tree, source, statement, mentioned_elsewhere)
            found = readers[statement.lineno] if statement else None
            mutants.append(Mutant(module, line, before, after, change_of(source, text), line not in bodies, found))
    return sorted(mutants, key=lambda mutant: mutant.line)


def mutmut_mutants(module: str, source: str, lines: frozenset[int]) -> list[str]:
    """Each mutant mutmut's operators make of a module's nodes that start on `lines`, as the module's whole text with
    that one mutation.

    mutmut reads its configuration, [tool.mutmut] in pyproject.toml, from the working directory, so the mutants are
    made from the repository's root."""
    file_mutation = importlib.import_module("mutmut.mutation.file_mutation")
    with contextlib.chdir(REPOSITORY_ROOT):
        tree, mutations, _, _ = file_mutation.create_mutations(module, source, covered_lines=set(lines))
    if not mutations:
        return []
    return mutant_texts(source, tree, mutations, importlib.import_module("libcst").CSTNode)


def descendants(node: Any) -> Iterator[Any]:
    """A libcst node and every node under it."""
    pending = [node]
    while pending:
        found = pending.pop()
        yield found
        pending.extend(found.children)


def mutant_texts(source: str, tree: Any, mutations: Sequence[Any], node_type: type) -> list[str]:
    """Each mutation of a module's libcst tree as the module's whole text: the top-level statement holding the node it
    replaces rendered alone with the replacement, between the module's text before and after that statement.

    Rebuilding and rendering the whole module for each mutation takes time in the module's length times its mutations,
    which a large change to a long module made outlast the select job's limit.
    libcst renders a top-level statement alone as it renders it in its module, since no enclosing block indents it,
    so the texts are the same where the module renders whole back to its text and so do its header, statements, and
    footer, each alone. A module where either does not, such as one whose last line ends in a lone CR, which libcst
    renders whole without it, makes every mutant whole, as mutmut would; and so does a mutation of a node no statement
    holds, or one that leaves its statement something other than a node, such as the sentinel for a statement
    removed."""
    statements = list(tree.body)
    pieces = [tree.code_for_node(statement) for statement in statements]
    head = "".join(tree.code_for_node(line) for line in tree.header)
    foot = "".join(tree.code_for_node(line) for line in tree.footer)
    spliced = head + "".join(pieces) + foot == source and tree.code == source
    owners = {id(node): index for index, statement in enumerate(statements) for node in descendants(statement)}
    starts = list(itertools.accumulate(map(len, pieces), initial=len(head)))
    texts = []
    for mutation in mutations:
        index = owners.get(id(mutation.original_node)) if spliced else None
        replaced = (
            None if index is None else statements[index].deep_replace(mutation.original_node, mutation.mutated_node)
        )
        if index is None or not isinstance(replaced, node_type):
            texts.append(tree.deep_replace(mutation.original_node, mutation.mutated_node).code)
        else:
            texts.append(source[: starts[index]] + tree.code_for_node(replaced) + source[starts[index + 1] :])
    return texts


def generator_problem(generate: Generator) -> str | None:
    """Why the generator cannot be trusted, or None when it makes the canary's mutant on its line and only there."""
    if CANARY_MUTANT not in generate("canary.py", CANARY_SOURCE, CANARY_LINE):
        return f"the mutant generator no longer turns {CANARY_SOURCE.strip()!r} into {CANARY_MUTANT.strip()!r}"
    if CANARY_MUTANT in generate("canary.py", CANARY_SOURCE, CANARY_OTHER_LINE):
        return "the mutant generator mutated a line it was not given, so it no longer keeps to the changed lines"
    return None


def left_entries(folder: Path) -> str:
    """What a scratch folder that could not be removed still holds, each entry by name and modification time, at most
    SCRATCH_ENTRIES_SHOWN of them, or why it cannot be listed."""
    try:
        entries = sorted(folder.iterdir(), key=path_order)
        shown = [
            f"{listed_name(entry.name, str)} "
            f"(modified {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(entry.lstat().st_mtime))})"
            for entry in entries[:SCRATCH_ENTRIES_SHOWN]
        ]
    except OSError as error:
        return f"its entries cannot be listed: {error}"
    more = len(entries) - len(shown)
    return "its entries: " + ", ".join(shown) + (f", and {more} more" if more else "")


def scratch_removal(scratch: tempfile.TemporaryDirectory[str]) -> str | None:
    """Remove a scratch folder as TemporaryDirectory removes one, retrying an entry Windows refuses to delete as
    read-only, and give None; or, when that fails, as it does when a process a run started writes into the folder
    while it is removed, log the folder left behind with its entries and give the error, rather than ending the run
    and every outcome it held."""
    try:
        scratch.cleanup()
    except OSError as error:
        print(f"left {scratch.name} behind: {error}; {left_entries(Path(scratch.name))}", flush=True)
        return str(error)
    return None


@contextlib.contextmanager
def scratch_folder(prefix: str) -> Iterator[Path]:
    """A folder of its own in the temporary directory private_folder judged, removed afterwards by scratch_removal."""
    scratch = tempfile.TemporaryDirectory(prefix=prefix, dir=private_folder.temporary_directory())
    try:
        yield Path(scratch.name)
    finally:
        scratch_removal(scratch)


def measurement_problem(reach: ReachRunner) -> str | None:
    """Why the reach run cannot be trusted, or None when it measured the canary suite's own process and the process its
    test started, and named each one's line with that test. The canary is judged by those lines alone, so a reach
    marked late, which a suite's measure_reach names as failed, never refuses a run whose canary's lines were named."""
    expected = frozenset({f"{MEASUREMENT_SUITE}::test_canary"})
    with scratch_folder("mutation-canary-") as tree:
        # The texts are ASCII, so their bytes are the same in every encoding a locale could choose.
        (tree / MEASUREMENT_MODULE).write_bytes(MEASUREMENT_SOURCE.encode())
        (tree / MEASUREMENT_SUITE).write_bytes(MEASUREMENT_TESTS.encode())
        result = reach(tree, MEASUREMENT_SUITE, [MEASUREMENT_MODULE], MINIMUM_SUITE_SECONDS)
    if isinstance(result, ReachTimedOut):
        result = "timed out unmutated"
    if isinstance(result, str):
        return f"the reach run's canary suite {result}, so no suite's reach can be measured"
    tests = result.tests.get(MEASUREMENT_MODULE, {})
    # parent()'s and child()'s return lines.
    for line, where in ((5, "the suite's own process"), (9, "a process its test started")):
        if tests.get(line) != expected:
            return f"the reach run no longer names the line {where} ran with the canary suite's test"
    return None


def suite_environment() -> dict[str, str]:
    """This process's environment for a suite or a coverage step: no bytecode written, so a mutant the same size as the
    module and written within the same second is never read from a stale cache, and no coverage measurement, which a
    process inheriting COVERAGE_PROCESS_START starts from coverage.py's .pth file, importing the installed
    coverage.py before `-m coverage` is resolved. pytest runs as the runner starts it, with PYTEST_ENVIRONMENT, so no
    option or plugin of the user's environment deselects or hides a test and leaves a mutant surviving, and with
    NO_COLOR_ENVIRONMENT, so no FORCE_COLOR of the user's wraps a line the gate reads whole in escape codes."""
    environment = {key: value for key, value in os.environ.items() if not key.startswith("COVERAGE_PROCESS_")}
    return {**environment, **PYTEST_ENVIRONMENT, **NO_COLOR_ENVIRONMENT, "PYTHONDONTWRITEBYTECODE": "1"}


def collection_heading(output: BinaryIO) -> bool | None:
    """Whether a line of a suite's output is COLLECTION_ERROR whole: True when one is, False when the output holds
    none, and None when none lies in its first COLLECTION_SCAN_LIMIT bytes and more follows them, which are not read.
    Each line is read at most OUTPUT_LIMIT bytes, a longer one in pieces of which only the first, which starts the
    line, is matched."""
    output.seek(0)
    scanned = 0
    at_line_start = True
    while piece := output.readline(OUTPUT_LIMIT):
        if scanned >= COLLECTION_SCAN_LIMIT:
            return None
        if at_line_start and COLLECTION_ERROR.fullmatch(piece):
            return True
        scanned += len(piece)
        at_line_start = piece.endswith(b"\n")
    return False


def run_suite(tree: Path, suite: str, timeout: float, tests: Sequence[str] = ()) -> str:
    """Run one suite in a worktree, or only its tests named by node id, stopping at the first failure, with every
    process it starts ended after it and each bounded to MEMORY_BOUND bytes of data where the platform bounds it:
    passed on pytest's exit 0, killed on any other exit whose output shows a MemoryError raised, which logs that
    reason, and on its exit for a failed test or for a test module it failed to collect, whose heading
    collection_heading finds in its output, an interruption or, when the run named tests, a usage error, or for a
    conftest.py it failed to import, a usage error, or for a SystemExit that ended a test module's import, an
    internal error, timed out past `timeout`, and errored on any other exit, which judges nothing and logs pytest's
    exit, with what it means when UNJUDGED_EXITS names it or the termination status stated_exit names, and the start of
    its output, with COLLECTION_SCAN_CUT when the heading's search stopped at its bound. The node ids go to pytest in
    an argument file, which no command line's length limits."""
    with scratch_folder("mutation-tests-") as temporary:
        target = suite
        if tests:
            listed = temporary / "tests.txt"
            listed.write_text("".join(f"{test}\n" for test in tests), encoding="utf-8")
            target = f"@{listed}"
        try:
            # Both streams go to one file in the order pytest wrote them, whose start and end are read back: pytest
            # names a conftest.py it failed to import and its own error at the start, and a MemoryError that ended it
            # at the end, however long its traceback. A failed collection's heading follows the usage error's lines
            # pytest writes for each named test, so it is read wherever it lies, as COLLECTION_ERROR says.
            with pytest_base() as basetemp, (temporary / "suite-output").open("w+b") as written:
                finished = run_bounded(
                    platform_support.memory_bounded(
                        pytest_command(target, "-x", "-q", basetemp=basetemp), MEMORY_BOUND
                    ),
                    timeout,
                    stdout=written,
                    stderr=written,
                    cwd=tree,
                    env=suite_environment(),
                    tree=platform_support.process_tree(memory_limit=MEMORY_BOUND, own_group=True),
                )
                size = written.seek(0, os.SEEK_END)
                written.seek(0)
                start = written.read(OUTPUT_LIMIT)
                written.seek(max(0, size - OUTPUT_LIMIT))
                end = written.read()
                # True on a failed collection, False on none, and None when the heading's search stopped at its bound.
                collection_failed: bool | None = False
                if finished.returncode in COLLECTION_EXITS:
                    collection_failed = CONFTEST_ERROR.search(start) is not None or collection_heading(written)
        except subprocess.TimeoutExpired:
            return TIMED_OUT
    if finished.returncode == 0:
        return PASSED
    if MEMORY_ERROR.search(start) or MEMORY_ERROR.search(end):
        print(f"{KILLED:<11} {suite}: pytest exited {stated_exit(finished.returncode)}: {MEMORY_REASON}", flush=True)
        return KILLED
    collection_exited = finished.returncode == INTERNAL_ERROR_EXIT and any(
        COLLECTION_EXIT_FRAME.search(part) for part in (start, end)
    )
    if finished.returncode == TESTS_FAILED_EXIT or collection_failed or collection_exited:
        return KILLED
    # The log is where the summary sends a reader to see why: pytest names its error at the start of its output.
    output = flat_text(start.decode("utf-8", "replace"))[:STEP_OUTPUT_CHARACTERS]
    meaning = UNJUDGED_EXITS.get(finished.returncode)
    exited = stated_exit(finished.returncode) + (f" ({meaning})" if meaning else "")
    cut = COLLECTION_SCAN_CUT if collection_failed is None else ""
    print(f"{ERRORED:<11} {suite}: pytest exited {exited}: {output}{cut}", flush=True)
    return ERRORED


def coverage_settings(folder: Path, files: Iterable[Path]) -> str:
    """coverage.py's configuration for one reach run: data in its own folder, one file per measured process, and each
    line recorded with the test function that ran it, or, in a process the suite started, with the test pytest was
    running when it started.

    Every process, the suite's own included, reads this file when it starts, as COVERAGE_PROCESS_START names it, so
    each expands PYTEST_CURRENT_TEST from the environment it was started with: unset in the suite's own process, and
    the node id and phase of the running test in a child. coverage.py's `patch = subprocess` is not used, since it
    hands each child the parent's configuration already expanded, which takes precedence over the file."""
    return "\n".join(
        [
            "[run]",
            f"data_file = {folder / COVERAGE_DATA}",
            "parallel = true",
            "dynamic_context = test_function",
            "context = ${PYTEST_CURRENT_TEST-}",
            "include =",
            *(f"    {file}" for file in files),
            f"disable_warnings = {', '.join(COVERAGE_WARNINGS)}",
            "",
        ]
    )


def executed_statements(entry: Mapping[str, Iterable[int]], last: int) -> Iterator[tuple[int, range]]:
    """Each statement a coverage.py JSON report's entry for a module says ran, as its first line and all its lines, up
    to the module's last.

    coverage.py records a statement by its first line alone, and the lines it reports executed, missing, or excluded
    are the first lines of all its statements, so each line from an executed statement's first line up to the next
    statement's belongs to it: a continuation line of a multi-line call, argument list, or literal among them."""
    executed = {int(line) for line in entry.get("executed_lines", ())}
    starts = executed | {int(line) for key in ("missing_lines", "excluded_lines") for line in entry.get(key, ())}
    for start, end in itertools.pairwise([*sorted(starts), max([last, *starts]) + 1]):
        if start in executed:
            yield start, range(start, end)


def statement_lines(entry: Mapping[str, Iterable[int]], last: int) -> frozenset[int]:
    """Every line of each statement a coverage.py JSON report's entry for a module says ran, up to the module's last."""
    return frozenset(line for _, lines in executed_statements(entry, last) for line in lines)


def module_entries(
    report: Mapping[str, object], tree: Path, modules: Sequence[str]
) -> Iterator[tuple[str, Mapping[str, Any], int]]:
    """Each changed module's entry in a coverage.py JSON report and the module's line count, its file named by any
    path into the worktree."""
    files = report.get("files")
    for name, entry in files.items() if isinstance(files, dict) else ():
        # pathlib joins an absolute name as itself, so a name relative to the worktree and a path into it alike.
        path, root = resolved_path(tree / name), resolved_path(tree)
        relative = relative_within(path, root)
        if relative is None:
            continue
        module = relative.as_posix()
        if module in modules and isinstance(entry, dict):
            yield module, entry, len((tree / module).read_bytes().splitlines())


def executed_lines(report: Mapping[str, object], tree: Path, modules: Sequence[str]) -> dict[str, frozenset[int]]:
    """The lines of each module a coverage.py JSON report says ran, every line of a multi-line statement included."""
    lines = {module: frozenset[int]() for module in modules}
    for module, entry, last in module_entries(report, tree, modules):
        lines[module] = statement_lines(entry, last)
    return lines


def collected_tests(listing: str, suite: str) -> list[str]:
    """The node ids of a suite's tests that `pytest <suite> --collect-only -q` lists."""
    return [line for line in program_lines(listing) if line.startswith(f"{suite}::")]


def context_tests(contexts: Iterable[str], suite: str, collected: Sequence[str]) -> frozenset[str] | None:
    """The node ids of the suite's tests that coverage.py's `test_function` contexts for a statement name, or None
    when the statement must run the whole suite.

    A context names a test function by its module's import name and its qualified name. A process the suite started
    names, instead, the node id of the test pytest was running when it started and the phase, and only the call phase
    is that test's alone: a set-up or a tear-down may be a fixture's that other tests share. The empty context is code
    that ran outside every test function: at import, in a set-up or a fixture, or in a process started outside a test,
    and only the whole suite repeats it. A test method a class inherits is named by the class that defines it, so a
    context whose function name more than one collected class holds, or one that names no collected test of this
    suite, runs the whole suite too."""
    stem = PurePosixPath(suite).stem
    listed = set(collected)
    named: dict[str, list[str]] = {}
    for test in collected:
        named.setdefault(test.removeprefix(f"{suite}::").split("[", 1)[0].replace("::", "."), []).append(test)
    functions = Counter(name.rpartition(".")[2] for name in named)
    found: set[str] = set()
    for context in contexts:
        started = context.removesuffix(" (call)")
        if started != context and started in listed:
            found.add(started)
            continue
        module, _, name = context.partition(f"{stem}.")
        if module and not module.endswith("."):
            return None
        if name not in named or functions[name.rpartition(".")[2]] != 1:
            return None
        found.update(named[name])
    return frozenset(found) or None


def executed_tests(
    report: Mapping[str, object], tree: Path, modules: Sequence[str], suite: str, collected: Sequence[str]
) -> dict[str, dict[int, frozenset[str]]]:
    """For each line of each module whose statement a `coverage json --show-contexts` report says only the suite's own
    tests ran, in their functions or in processes their calls started, those tests' node ids."""
    tests: dict[str, dict[int, frozenset[str]]] = {module: {} for module in modules}
    for module, entry, last in module_entries(report, tree, modules):
        contexts = entry.get("contexts")
        recorded = contexts if isinstance(contexts, dict) else {}
        for start, lines in executed_statements(entry, last):
            found = context_tests(recorded.get(str(start), ()), suite, collected)
            if found is not None:
                tests[module].update(dict.fromkeys(lines, found))
    return tests


def _line_numbers(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(line, int) and not isinstance(line, bool) for line in value)


def _report_entry_problem(name: object, entry: object) -> str | None:
    """Why one module's entry of a coverage.py JSON report is not one executed_statements and executed_tests read, or
    None: its line lists hold whole numbers and its contexts map a line to the names of the contexts that ran it."""
    if not isinstance(name, str) or not isinstance(entry, dict):
        return "holds a files entry that is not a module's object"
    for key in ("executed_lines", "missing_lines", "excluded_lines"):
        if key in entry and not _line_numbers(entry[key]):
            return f"holds a {key} that is not a list of line numbers"
    contexts = entry.get("contexts", {})
    if not isinstance(contexts, dict) or not all(
        isinstance(line, str) and isinstance(names, list) and all(isinstance(each, str) for each in names)
        for line, names in contexts.items()
    ):
        return "holds contexts that do not map a line to the names of its contexts"
    return None


def read_report(path: Path) -> dict[str, Any] | str:
    """The coverage.py JSON report `coverage json` wrote at `path`, or why it cannot be read: it cannot be read or
    parsed, holds no files object, or holds a module's entry of another shape than coverage.py writes."""
    try:
        recorded = json_reader.read_file(path)
    except (OSError, ValueError) as exc:  # unreadable, not UTF-8, not JSON, or nested past the reader's limit
        return f"cannot be read: {exc}"
    if not isinstance(recorded, dict) or not isinstance(recorded.get("files"), dict):
        return "holds no files object"
    for name, entry in recorded["files"].items():
        problem = _report_entry_problem(name, entry)
        if problem is not None:
            return problem
    return recorded


def output_end(output: bytes) -> str:
    """The end of what a failed step printed, on one line and at most STEP_OUTPUT_CHARACTERS long, or "" when it
    printed nothing."""
    return flat_text(output.decode("utf-8", "replace"))[-STEP_OUTPUT_CHARACTERS:]


def late_data(folder: Path) -> str | None:
    """Why a reach misses what a process its suite started ran, or None when nothing shows it does: coverage data
    files left in the reach folder once the collection ended, which a measured process wrote after `coverage combine`
    read and deleted every one there, or a listing of the folder that failed, which cannot show there are none."""
    try:
        names = sorted(entry.name for entry in folder.iterdir() if entry.name.startswith(f"{COVERAGE_DATA}."))
    except OSError as error:
        return (
            f"left its reach folder unlisted, so coverage data written after {code('coverage combine')} cannot be "
            + (f"ruled out: {error}")
        )
    if not names:
        return None
    return (
        f"left coverage data a process it started wrote after {code('coverage combine')}, so its reach misses what "
        f"that process ran: {code(listed_names(names, line=str))}"
    )


def coverage_reach(tree: Path, suite: str, modules: Sequence[str], timeout: float) -> Reach | ReachTimedOut | str:
    """Run a suite, or the one shard of it a name shard_label gives stands for, dealt as Validation deals it, unmutated
    under coverage.py and give the lines of the changed modules it executed and the tests that ran each,
    REACH_TIMED_OUT when the suite ran past `timeout`, or why not. A Reach is marked late, as late_data finds it, when
    a measured process wrote coverage data into the reach folder after `coverage combine` read it, or when the folder
    could not be removed afterwards, as a process still writing into it makes it, since what that process ran is
    missing from the reach either way."""
    scratch = tempfile.TemporaryDirectory(prefix="mutation-reach-", dir=private_folder.temporary_directory())
    try:
        result = measured_reach(Path(scratch.name), tree, suite, modules, timeout)
        late = late_data(Path(scratch.name)) if isinstance(result, Reach) else None
    finally:
        left = scratch_removal(scratch)
    if not isinstance(result, Reach):
        return result
    if late:
        return replace(result, late=late)
    if left:
        return replace(
            result, late=f"left its reach folder behind, which a process it started wrote into after its run: {left}"
        )
    return result


def measured_reach(
    folder: Path, tree: Path, suite: str, modules: Sequence[str], timeout: float
) -> Reach | ReachTimedOut | str:
    """coverage_reach's run of the suite and its coverage steps, with `folder` holding its data."""
    python = [sys.executable, "-B", "-m"]
    path, _ = labelled_shard(suite)
    settings = folder / "coveragerc"
    settings.write_text(coverage_settings(folder, (tree / module for module in modules)), encoding="utf-8")
    rcfile = f"--rcfile={settings}"
    # coverage.py's .pth file starts the measurement of the suite's process, and of each process it starts, from
    # the file. A test that runs the gate has its own PYTEST_CURRENT_TEST left out, so the suite's process gets
    # no static context.
    measured = {key: value for key, value in suite_environment().items() if key != "PYTEST_CURRENT_TEST"}
    measured["COVERAGE_PROCESS_START"] = str(settings)
    started = time.monotonic()
    try:
        # Both streams go to one file in the order pytest wrote them, and only its end is read back, where pytest
        # gives its summary however long the output before it.
        with pytest_base() as basetemp, (folder / "suite-output").open("w+b") as written:
            finished = run_bounded(
                platform_support.memory_bounded(
                    pytest_command(path, "-q", *labelled_options(suite), basetemp=basetemp), MEMORY_BOUND
                ),
                timeout,
                stdout=written,
                stderr=written,
                cwd=tree,
                env=measured,
                tree=platform_support.process_tree(memory_limit=MEMORY_BOUND, own_group=True),
            )
            written.seek(max(0, written.seek(0, os.SEEK_END) - OUTPUT_LIMIT))
            end = written.read()
    except subprocess.TimeoutExpired:
        return REACH_TIMED_OUT
    seconds = time.monotonic() - started
    if finished.returncode != 0:
        output = output_end(end)
        ended = stated_exit(finished.returncode)
        return f"failed unmutated with exit code {ended}" + (f": {code(output)}" if output else "")
    report = folder / "report.json"
    for command in (["combine", rcfile, "-q"], ["json", rcfile, "-q", "--show-contexts", "-o", str(report)]):
        step = f"coverage {command[0]}"
        try:
            done = run_bounded(
                [*python, "coverage", *command],
                MINIMUM_SUITE_SECONDS,
                cwd=tree,
                env=suite_environment(),
                output_limit=OUTPUT_LIMIT,
                tree=platform_support.process_tree(own_group=True),
            )
        except subprocess.TimeoutExpired:
            return f"timed out in {code(step)}"
        if done.returncode != 0:
            output = output_end(done.stderr + done.stdout)
            if command[0] == "json" and done.returncode == COVERAGE_ERROR_EXIT and output == NO_DATA_TO_REPORT:
                return Reach(seconds, {module: frozenset[int]() for module in modules})
            return f"failed in {code(step)} with exit code {stated_exit(done.returncode)}" + (
                f": {code(output)}" if output else ""
            )
    reason = file_presence.refusal_reason(report)
    if reason == file_presence.MISSING:
        return f"failed in {code('coverage json')}, which wrote no report"
    if reason is not None:
        return f"failed in {code('coverage json')}, whose report {reason}"
    recorded = read_report(report)
    if isinstance(recorded, str):
        return f"failed in {code('coverage json')}, whose report {recorded}"
    collected = suite_tests(tree, path, folder / "collected.txt")
    return Reach(
        seconds,
        executed_lines(recorded, tree, modules),
        executed_tests(recorded, tree, modules, path, collected) if collected else {},
        len(collected),
    )


def suite_tests(tree: Path, suite: str, listing: Path) -> list[str]:
    """The node ids of a suite's tests, or none when pytest cannot list them, which runs the whole suite against every
    mutant. The listing is written to a file, so no output limit cuts it short."""
    try:
        with pytest_base() as basetemp, listing.open("wb") as output:
            finished = run_bounded(
                pytest_command(suite, "--collect-only", "-q", basetemp=basetemp),
                MINIMUM_SUITE_SECONDS,
                stdout=output,
                cwd=tree,
                env=suite_environment(),
                output_limit=OUTPUT_LIMIT,
                tree=platform_support.process_tree(own_group=True),
            )
    except subprocess.TimeoutExpired:
        return []
    if finished.returncode != 0:
        return []
    return collected_tests(listing.read_text(encoding="utf-8", errors="replace"), suite)


# The cleanup whose git results are left unread, with the reason.
RESULT_DISCARD_ALLOWED = {
    "worktrees": "removes the throwaway worktrees in a finally block, where a failure raised would replace the run's "
    "own outcome; they lie in a temporary directory that is deleted afterwards, so any later git worktree prune drops "
    "the record of one whose removal failed",
}

# The messages that name a command's exit status without its output, with the reason.
REASON_ALLOWED = {
    "run_suite": "a kill for memory names pytest's exit status with MEMORY_REASON, which words the MemoryError line "
    "MEMORY_ERROR found in pytest's output, the reason that output gave; every other failure prints the start of the "
    "output itself",
}


@contextlib.contextmanager
def worktrees(root: Path, count: int, folder: Path, git: GitClient) -> Iterator[list[Path]]:
    """`count` throwaway worktrees of HEAD under `folder`, removed afterwards whatever a suite left in them."""
    made: list[Path] = []
    try:
        for index in range(count):
            path = folder / f"tree-{index + 1}"
            git.output(["worktree", "add", "--detach", "--quiet", str(path), "HEAD"], directory=root)
            made.append(path)
        yield made
    finally:
        for path in made:
            git.run(["worktree", "remove", "--force", str(path)], directory=root)
        git.run(["worktree", "prune"], directory=root)


class Workers:
    """The worktrees, each lent to one task at a time, and the threads that run the tasks."""

    def __init__(self, trees: Sequence[Path], clock: Clock = time.monotonic) -> None:
        self.free: queue.Queue[Path] = queue.Queue()
        for tree in trees:
            self.free.put(tree)
        self.count = len(trees)
        self.clock = clock
        self.lock = threading.Lock()

    @contextlib.contextmanager
    def tree(self) -> Iterator[Path]:
        tree = self.free.get()
        try:
            yield tree
        finally:
            self.free.put(tree)

    def map(self, task: Callable[[Path, int], T], items: int) -> list[T]:
        """Each task's result, in order, each run with a worktree no other task holds meanwhile."""

        def lent(index: int) -> T:
            with self.tree() as tree:
                return task(tree, index)

        with ThreadPoolExecutor(max_workers=self.count) as pool:
            return list(pool.map(lent, range(items)))


def measure_reach(
    workers: Workers,
    suites: Sequence[str],
    modules: Sequence[str],
    deadline: float,
    reach: ReachRunner,
    done: Callable[[str, Reach | str | None], None] | None = None,
) -> tuple[dict[str, Reach], dict[str, str], list[str]]:
    """Each suite's unmutated reach, the longest-recorded suites first, and the suites that failed unmutated, each with
    why, and those the reach pass's share of the run left unmeasured: each it left no time to start, and each whose run
    reached the time that share left it. Only REACH_TIMED_OUT is the cap's; a failure is named whenever it ends. Each
    suite's reach, failure, or None for one left unmeasured is handed to `done` as soon as it is known."""
    recorded = host_job_seconds()

    def seconds(suite: str) -> float:
        path, shard = labelled_shard(suite)
        return recorded.get(path, 0.0) / (shard[1] if shard else 1)

    ordered = sorted(suites, key=lambda suite: (-seconds(suite), suite))

    def measure(tree: Path, index: int) -> Reach | str | None:
        left = deadline - workers.clock()
        found: Reach | str | None = None
        if left > 0:
            result = reach(tree, ordered[index], modules, left)
            if not isinstance(result, ReachTimedOut):
                found = result.late if isinstance(result, Reach) and result.late else result
                print(f"reach {ordered[index]}: {found if isinstance(found, str) else 'measured'}", flush=True)
        if done:
            done(ordered[index], found)
        return found

    results = dict(zip(ordered, workers.map(measure, len(ordered)), strict=True))
    measured = {suite: result for suite, result in results.items() if isinstance(result, Reach)}
    failed = {suite: result for suite, result in results.items() if isinstance(result, str)}
    return measured, failed, [suite for suite, result in results.items() if result is None]


def covering_suites(mutant: Mutant, reach: Mapping[str, Reach]) -> list[str]:
    """The suites that executed a mutant's line unmutated, fastest first."""
    found = [suite for suite, measured in reach.items() if mutant.line in measured.lines.get(mutant.module, ())]
    return sorted(found, key=lambda suite: (reach[suite].seconds, suite))


def suite_selection(mutant: Mutant, measured: Reach) -> list[str] | None:
    """The node ids of a suite's tests to run against a mutant, none for the whole suite, or None when the suite ran
    none of the lines that read what the mutant's module-level assignment binds.

    The tests are those that ran the mutant's line when only the suite's own tests did, else, for a mutant
    with readers, those that ran a reading line, when only the suite's own tests ran each reading line it
    ran."""
    tests = measured.tests.get(mutant.module, {})
    if mutant.line in tests:
        return sorted(tests[mutant.line])
    if mutant.readers is None:
        return []
    # A suite is asked only once it executed the mutant's line, so it holds the module.
    executed = measured.lines[mutant.module]
    found: set[str] = set()
    for line in sorted(mutant.readers & executed):
        if line not in tests:
            return []
        found.update(tests[line])
    return sorted(found) if found else None


def suite_plan(mutant: Mutant, reach: Mapping[str, Reach]) -> list[tuple[str, list[str]]]:
    """Each suite to run against a mutant, fastest first, with the tests of it to run, none for the whole suite.

    A suite that ran no line reading what a module-level assignment binds cannot tell the mutant apart, so it is left
    out when another suite ran one. When none did, every suite that reached the line runs whole, which still kills a
    mutant that breaks the import."""
    planned = [(suite, suite_selection(mutant, reach[suite])) for suite in covering_suites(mutant, reach)]
    if any(tests is not None for _, tests in planned):
        return [(suite, tests) for suite, tests in planned if tests is not None]
    return [(suite, []) for suite, _ in planned]


def try_mutant(
    tree: Path, mutant: Mutant, reach: Mapping[str, Reach], deadline: float, run: SuiteRunner, clock: Clock
) -> Outcome:
    """Write a mutant into a worktree, run the suites that reach its line until one fails, each with the tests
    `suite_plan` selects, and put the module back. A suite that errored judged nothing, so the next one runs, and the
    mutant errored when no later suite killed it. Each suite's bound is clipped to what is left before the stop, and
    a suite timed out within a bound so clipped was cut short by the stop, which judges nothing: the mutant is not
    run."""
    plan = suite_plan(mutant, reach)
    if not plan:
        return Outcome(mutant, NOT_REACHED)
    path = tree / mutant.module
    original = path.read_bytes()
    path.write_text(mutant.change.applied(original.decode("utf-8")), encoding="utf-8", newline="")
    ran: list[str] = []
    tests: list[int] = []
    errored = False
    stop = stop_deadline(deadline)
    try:
        for suite, selected in plan:
            now = clock()
            if now >= deadline:
                return Outcome(mutant, NOT_RUN, tuple(ran), tuple(tests))
            bound = max(MINIMUM_SUITE_SECONDS, SUITE_TIME_FACTOR * reach[suite].seconds)
            timeout = min(bound, stop - now)
            result = run(tree, suite, timeout, selected)
            if result == TIMED_OUT and timeout < bound:
                return Outcome(mutant, NOT_RUN, tuple(ran), tuple(tests))
            ran.append(suite)
            tests.append(len(selected))
            if result == ERRORED:
                errored = True
            elif result != PASSED:
                return Outcome(mutant, result, tuple(ran), tuple(tests))
        return Outcome(mutant, ERRORED if errored else SURVIVED, tuple(ran), tuple(tests))
    finally:
        path.write_bytes(original)


def module_problem(tree: Path, chosen: SelectedModule) -> str | None:
    """Why a module's mutants cannot be rebuilt from its text in a worktree, or None when they can: they are rebuilt
    from the text they were made from, as the selection's SHA-256 of it records, which must lie in the worktree, and
    the select step records no change past that text's end."""
    if not chosen.digest:
        return f"{MUTANTS_FILE} records no digest of {chosen.module}, so it cannot be checked"
    text = (tree / chosen.module).read_bytes()
    if hashlib.sha256(text).hexdigest() != chosen.digest:
        return (
            f"{chosen.module} at HEAD is not the text the run made its mutants from: check out the commit the run "
            "tested"
        )
    length = len(text.decode("utf-8"))
    if any(mutant.change.end > length for mutant in chosen.mutants):
        return f"{MUTANTS_FILE} records a change of {chosen.module} past the end of the text it was made from"
    return None


def queue_order(selected: Iterable[Sequence[Mutant]]) -> list[Mutant]:
    """Every module's mutants in one queue, one from each module in turn, so no module waits for another's to finish."""
    return [mutant for turn in itertools.zip_longest(*selected) for mutant in turn if mutant is not None]


def try_mutants(
    workers: Workers,
    mutants: Sequence[Mutant],
    reach: Mapping[str, Reach],
    deadline: float,
    run: SuiteRunner,
    done: Callable[[int, Outcome], None] | None = None,
) -> list[Outcome]:
    """Each mutant's outcome, those the deadline leaves untested or the stop cuts short counted as not run, each handed
    to `done` with its
    place in `mutants` as soon as it is known."""

    def attempt(tree: Path, index: int) -> Outcome:
        mutant = mutants[index]
        if workers.clock() >= deadline:
            return Outcome(mutant, NOT_RUN)
        outcome = try_mutant(tree, mutant, reach, deadline, run, workers.clock)
        if outcome.suites or outcome.status == NOT_REACHED:
            print(f"{outcome.status:<11} {mutant.module}:{mutant.line} {mutant.before} -> {mutant.after}", flush=True)
        if done:
            done(index, outcome)
        return outcome

    return workers.map(attempt, len(mutants))


def placed_outcomes(
    order: Sequence[Mutant], reached: Mapping[int, Outcome], modules: Sequence[str]
) -> dict[str, list[Outcome]]:
    """Each module's outcomes in the order of its mutants, from the queue `order` and the outcomes `reached` holds by
    their place in it, a mutant not yet reached counted as not run; the queue keeps each module's mutants in order."""
    found: dict[str, list[Outcome]] = {module: [] for module in modules}
    for index, mutant in enumerate(order):
        found[mutant.module].append(reached.get(index, Outcome(mutant, NOT_RUN)))
    return found


def run_deadline(started: float, minutes: int) -> float:
    """When the run's cap is reached, in the clock's seconds."""
    return started + minutes * 60


def stop_deadline(deadline: float) -> float:
    """When the run's stop is reached, STOP_GRACE_MINUTES past its cap `deadline`, in the clock's seconds."""
    return deadline + STOP_GRACE_MINUTES * 60


def reach_deadline(started: float, deadline: float) -> float:
    """When the reach pass stops starting suites: once it has taken its share of the run."""
    return started + REACH_SHARE * (deadline - started)


def estimated_seconds(mutant: Mutant, reach: Mapping[str, Reach]) -> float:
    """What a mutant's run is estimated to take: its first suite's unmutated seconds, shared out by the count of that
    suite's tests the mutant runs when it runs only some, and nothing for a mutant no suite reached. A mutant every
    suite passes runs each of them, so the estimate is what a mutant the first suite kills at its last test costs."""
    plan = suite_plan(mutant, reach)
    return suite_share(reach[plan[0][0]], plan[0][1]) if plan else 0.0


def suite_share(measured: Reach, tests: Sequence[str]) -> float:
    """A suite's unmutated seconds, shared out by the count of its tests a mutant runs when it runs only some."""
    # The tests a mutant runs are among those pytest listed, so their share is at most the whole suite.
    return measured.seconds * len(tests) / measured.collected if tests and measured.collected else measured.seconds


def planned_seconds(mutant: Mutant, reach: Mapping[str, Reach]) -> float:
    """What a mutant costs when it survives: each suite planned for it, each its share as suite_share gives it, and
    nothing for a mutant no suite reached."""
    return sum(suite_share(reach[suite], tests) for suite, tests in suite_plan(mutant, reach))


def dealt_mutants(
    leg: str, selected: Selected, reach: Mapping[str, Reach], minutes: int = DEFAULT_MINUTES
) -> tuple[int, dict[str, list[int]]]:
    """How many shards a leg's mutants are dealt into, and the shard, from 1, that runs each of a module's mutants in
    the order of its places: each weighed by its planned_seconds, the heaviest first onto the lightest as dealing.deal
    deals Validation's, into one shard for each MUTANT_FILL of what `minutes` of LEG_WORKERS workers hold, at least
    one, at most MAX_SHARDS, and at most one a mutant, each holding at least one, since each mutant weighs at least
    MUTANT_FLOOR_SECONDS."""
    modules = leg_modules(leg, selected)
    # A name of a mutant that sorts its module's places in order, for deal's tie on equal seconds.
    names = {
        (chosen.module, place): f"{chosen.module}\0{place:09}"
        for chosen in modules
        for place in range(len(chosen.mutants))
    }
    cost = {
        names[chosen.module, place]: planned_seconds(mutant, reach)
        for chosen in modules
        for place, mutant in enumerate(chosen.mutants)
    }
    held = minutes * 60 * LEG_WORKERS * MUTANT_FILL
    count = min(MAX_SHARDS, len(cost), max(1, math.ceil(sum(cost.values()) / held)))
    weights = {name: max(seconds, MUTANT_FLOOR_SECONDS) for name, seconds in cost.items()}
    shards = deal(list(cost), count, weights)
    return count, {
        chosen.module: [shards[names[chosen.module, place]] + 1 for place in range(len(chosen.mutants))]
        for chosen in modules
    }


def left_worker_seconds(deadline: float, now: float, workers: int) -> float:
    """The worker-seconds a leg's cap leaves from `now`: its time left, none once the cap is past, times its
    workers."""
    return max(0.0, deadline - now) * workers


def modules_to_split(needed: Mapping[str, float], available: float) -> list[str]:
    """The modules to move out of the pull request, the costliest first, until what the rest need fits in what the
    leg has; none when every module fits."""
    left = sum(needed.values())
    moved: list[str] = []
    for module, seconds in sorted(needed.items(), key=lambda item: (-item[1], item[0])):
        if left <= available:
            break
        moved.append(module)
        left -= seconds
    return moved


def worker_minutes(seconds: float) -> str:
    return f"{seconds / 60:.0f} worker-{'minute' if round(seconds / 60) == 1 else 'minutes'}"


def too_large_line(leg: LegRun) -> str | None:
    """What a leg's estimate says when its mutants need more worker-seconds than its cap left once the reach pass
    ended: each module to move into a pull request of its own, and each whose changed lines alone need more, whose
    change is split; None when they fit."""
    moved = modules_to_split(leg.needed, leg.available)
    if not moved:
        return None
    named = {module: f"`{module}` ({worker_minutes(leg.needed[module])})" for module in moved}
    alone = [named[module] for module in moved if leg.needed[module] > leg.available]
    move = [named[module] for module in moved if leg.needed[module] <= leg.available]
    advice = []
    if move:
        own = "a pull request of its own" if len(move) == 1 else "pull requests of their own"
        advice.append(f"move {', '.join(move)} into {own}")
    if alone:
        advice.append(f"split the change to {', '.join(alone)}, whose changed lines alone need more than that")
    return (
        f"Too large for the {leg.name} leg's cap: its mutants were estimated to need "
        f"{worker_minutes(sum(leg.needed.values()))} once its reach was measured, each at its first suite's unmutated "
        f"time, and its cap left {worker_minutes(leg.available)}, so {' and '.join(advice)}."
    )


def counts(outcomes: Iterable[Outcome]) -> dict[str, int]:
    found = dict.fromkeys((KILLED, TIMED_OUT, UNCONFIRMED, SURVIVED, NOT_REACHED, NOT_RUN, ERRORED), 0)
    for outcome in outcomes:
        found[outcome.status] += 1
    return found


def kill_ratio(found: Mapping[str, int]) -> str:
    """Killed and confirmed timed-out mutants over every mutant tested, as a percentage and the counts it is made of;
    an unconfirmed timeout judged nothing, so it is in neither."""
    killed = found[KILLED] + found[TIMED_OUT]
    tested = killed + found[SURVIVED]
    return f"{100 * killed / tested:.0f}% ({killed} of {tested})" if tested else "none tested"


def code(text: str) -> str:
    """Text as a Markdown code span, fenced by one more backtick than the longest run of them it holds."""
    fence = "`" * (max((len(run) for run in re.findall("`+", text)), default=0) + 1)
    padding = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{padding}{text}{padding}{fence}"


def suite_names(outcome: Outcome) -> str:
    """The suites a mutant ran against on a leg, each with the count of its tests that ran when not all of them did."""
    which = "ran the line" if outcome.mutant.readers is None else "ran the line or read a name it binds"
    named = []
    for index, suite in enumerate(outcome.suites):
        count = outcome.tests[index] if index < len(outcome.tests) else 0
        noun = "test" if count == 1 else "tests"
        named.append(f"`{suite}`" + (f" ({count} {noun} that {which})" if count else ""))
    return ", ".join(named)


def survivor_lines(module: ModuleReport) -> list[str]:
    """Each mutant no leg killed and some leg's suites all passed, with those suites, by the leg that ran them."""
    survivors = [index for index, outcome in enumerate(module.outcomes) if outcome.status == SURVIVED]
    if not survivors:
        return []
    noun = "mutant" if len(survivors) == 1 else "mutants"
    lines = ["", f"### `{module.module}`: {len(survivors)} surviving {noun}", ""]
    for index in survivors:
        mutant = module.outcomes[index].mutant
        passed = "; ".join(
            f"{suite_names(outcome)} on {leg}"
            for leg, outcome in module.ran(index).items()
            if outcome.status == SURVIVED
        )
        lines.append(f"- Line {mutant.line}: {code(mutant.before)} became {code(mutant.after)}; passed {passed}")
    return lines


def leg_kill_lines(module: ModuleReport) -> list[str]:
    """Each mutant one leg killed that another leg's suites passed or did not reach, which counts as killed, with the
    leg and the suite that killed it, so that a mutant only Windows kills reads as killed with its leg named."""
    lines = []
    for index, outcome in enumerate(module.outcomes):
        ran = module.ran(index)
        others = [
            f"{found.status} on {leg}"
            for leg, found in ran.items()
            if found.status in (SURVIVED, NOT_REACHED, ERRORED, UNCONFIRMED)
        ]
        if outcome.status in (KILLED, TIMED_OUT) and others:
            killer = next(leg for leg, found in ran.items() if found is outcome)
            mutant = outcome.mutant
            lines.append(
                f"- Line {mutant.line}: {code(mutant.before)} became {code(mutant.after)}; "
                f"{outcome.status} on {killer} "
                f"by `{outcome.suites[-1]}`, {', '.join(others)}"
            )
    if not lines:
        return []
    noun = "mutant" if len(lines) == 1 else "mutants"
    return [
        "",
        f"### `{module.module}`: {len(lines)} {noun} killed on one leg alone, which counts as killed",
        "",
        *lines,
    ]


def unjudged_lines(module: ModuleReport, status: str, heading: str) -> list[str]:
    """Each mutant whose verdict is `status`, one no suite judged, under `heading`, with the suites it ran against, by
    the leg that left it so."""
    found = [index for index, outcome in enumerate(module.outcomes) if outcome.status == status]
    if not found:
        return []
    noun = "mutant" if len(found) == 1 else "mutants"
    lines = ["", f"### `{module.module}`: {len(found)} {heading.format(noun=noun)}", ""]
    for index in found:
        mutant = module.outcomes[index].mutant
        ran = "; ".join(
            f"{suite_names(outcome)} on {leg}" for leg, outcome in module.ran(index).items() if outcome.status == status
        )
        lines.append(f"- Line {mutant.line}: {code(mutant.before)} became {code(mutant.after)}; ran {ran}")
    return lines


def errored_lines(module: ModuleReport) -> list[str]:
    """Each mutant no leg killed and some leg's suite ended with neither a pass nor a test failure on, with the suites
    it ran against, by the leg that ran them."""
    return unjudged_lines(module, ERRORED, "errored {noun}, which no suite judged")


def unconfirmed_lines(module: ModuleReport) -> list[str]:
    """Each mutant no leg killed that a CI leg's suite ran past its limit on, which no local run confirmed, with the
    suites it ran against, by the leg that ran them."""
    return unjudged_lines(module, UNCONFIRMED, "{noun} timed out in CI with no local run to confirm it")


def unread_suites(report: Report, module: ModuleReport, place: int) -> str:
    """How many suites hold no measured reach on each leg that ran a module's mutant at `place`, unmeasured or failed
    unmutated, in the run that judged it there: the local run where it ran the mutant again, else the leg's own; empty
    when every suite was measured."""
    counted = []
    for leg in report.legs:
        if leg.name not in module.legs:
            continue
        local = leg.local
        judged = local if local and place in local.mutants.get(module.module, ()) else leg
        count = len({*judged.unmeasured_suites, *judged.failed_suites})
        if count:
            counted.append(f"{count} {'suite' if count == 1 else 'suites'} on {leg.name}")
    return ", ".join(counted)


def unreached_lines(report: Report, module: ModuleReport) -> list[str]:
    """Each of a module's mutants whose statement no suite with a measured reach executed, by its line and the mutation,
    so that its author need not infer the line from the gaps between the mutants that ran, with the count of suites on
    each leg whose reach is not known, any of which may execute it; only without one does no suite execute it."""
    unreached = {
        place: outcome.mutant for place, outcome in enumerate(module.outcomes) if outcome.status == NOT_REACHED
    }
    if not unreached:
        return []
    noun = "mutant" if len(unreached) == 1 else "mutants"
    lines = ["", f"### `{module.module}`: {len(unreached)} {noun} not reached", ""]
    for place, mutant in unreached.items():
        unread = unread_suites(report, module, place)
        reason = (
            f"no measured suite executed its statement; not measured: {unread}"
            if unread
            else "no suite executed its statement"
        )
        lines.append(f"- Line {mutant.line}: {code(mutant.before)} became {code(mutant.after)}; {reason}")
    return lines


def empty_selection_line(module: ModuleReport) -> str:
    """Why a changed module has no mutant, said so that a selection empty by mistake is seen."""
    if not module.lines:
        return f"`{module.module}` keeps no line this pull request added or changed, so it has nothing to mutate."
    noun = "line" if module.lines == 1 else "lines"
    return (
        f"`{module.module}`: mutmut made no mutant on the {module.lines} {noun} this pull request changed, so none ran."
    )


def table_line(module: ModuleReport) -> str:
    """The sanction tables whose changed lines made no mutant, each named with the validation policy that holds it."""
    held = ", ".join(f"`{name}` (`{policy}`)" for name, policy in module.tables)
    return (
        f"`{module.module}`: the changed lines of its sanction tables made no mutant, since the validation policy "
        f"that reads each holds it, not the module's suites: {held}."
    )


def check_line(module: ModuleReport) -> str:
    """The checks of a policy's own whose changed lines made no mutant, each by its class and method."""
    return (
        f"`{module.module}`: the changed lines of its own checks made no mutant, since validation runs each on the "
        f"repository and no suite does: {', '.join(f'`{check}`' for check in module.checks)}."
    )


def step_name(leg: str, shard: int) -> str:
    """A leg step by name: a shard's as shard 7 of the Linux leg, a whole leg's as the Linux leg."""
    return f"shard {shard} of the {leg} leg" if shard else f"the {leg} leg"


def local_step_name(leg: str) -> str:
    return f"the local run on {leg}"


def not_run_cause(leg: LegRun, module: str, place: int) -> tuple[str, str]:
    """Why the leg left the mutant at a module's place not run, with the step that left it when a stop did: the local
    run that ran it again, when one did, which stopped before its end or met its cap, else the leg step, or the shard
    step that ran it, which stopped before its end, or reached it and met its cap, the one cause a step that ended
    leaves a mutant not run by."""
    local = leg.local
    if local is not None and place in local.mutants.get(module, ()):
        return (CAPPED, "") if local.ended else (LOCAL_STOPPED, local_step_name(leg.name))
    dealt = leg.dealt.get(module)
    shard = dealt[place] if dealt else leg.shard
    return (STEP_STOPPED, step_name(leg.name, shard)) if shard in leg.stopped else (CAPPED, "")


def left_not_run(report: Report, module: ModuleReport) -> dict[str, dict[int, list[tuple[str, str]]]]:
    """Each cause, in NOT_RUN_CAUSES order, that left any of a module's mutants not run, as not_run_cause gives it, with
    the place of each such mutant and each leg, in the module's order, that cause left it not run on, beside the step
    that did. A mutant two legs left not run for two causes is under each."""
    legs = {leg.name: leg for leg in report.legs}
    found: dict[str, dict[int, list[tuple[str, str]]]] = {cause: {} for cause in NOT_RUN_CAUSES}
    for index, outcome in enumerate(module.outcomes):
        if outcome.status != NOT_RUN:
            continue
        for name, ran in module.ran(index).items():
            if ran.status == NOT_RUN:
                cause, step = not_run_cause(legs[name], module.module, index)
                found[cause].setdefault(index, []).append((name, step))
    return {cause: places for cause, places in found.items() if places}


def not_run_part(module: ModuleReport, places: Mapping[int, Sequence[tuple[str, str]]]) -> str:
    """How many of a module's mutants one cause left not run, on which legs, and how many of them run at import."""
    at_import = sum(module.outcomes[index].mutant.at_import for index in places)
    return (
        f"{len(places)} of the {len(module.outcomes)} mutants of `{module.module}` did not run on "
        + legs_named(module, {name for left in places.values() for name, _ in left})
        + (f" ({at_import} on lines that run at import)" if at_import else "")
    )


def not_run_sentences(report: Report) -> list[str]:
    """A sentence for each cause that left mutants not run, each naming only its own mutants, with its own advice: the
    leg steps that stopped before their end, the local runs that did, and a leg's cap; then each leg's count of suites
    whose reach was not measured where they leave a mutant open, as left_open counts them, which a smaller change would
    not shorten, so its advice is the run that measures them, as run_again words it, the legs it words alike in one
    sentence."""
    parts: dict[str, list[str]] = {cause: [] for cause in NOT_RUN_CAUSES}
    unmeasured: dict[str, list[str]] = {}
    steps: set[str] = set()
    for module in report.modules:
        for cause, places in left_not_run(report, module).items():
            parts[cause].append(not_run_part(module, places))
            steps.update(step for left in places.values() for _, step in left)
    for leg in report.legs:
        count, opened = len(leg.open_suites), left_open(report, leg)
        if count and opened:
            # A local run took the cap it was given, so only a longer one measures more.
            local = leg.confirms or leg.local
            advice = run_again(leg) + (" with a longer `--minutes`" if local else ", which measures them there")
            unmeasured.setdefault(advice, []).append(
                f"the reach of {count} {'suite' if count == 1 else 'suites'} was not measured {where_ran(leg)}, which "
                f"leaves {opened} {'mutant' if opened == 1 else 'mutants'} that survived or no measured suite reached "
                "open there"
            )
    sentences = []
    if parts[STEP_STOPPED]:
        named = [name for name in stopped_steps(report.legs) if name in steps]
        sentences.append(
            stop_sentence(named, parts[STEP_STOPPED], f"Read {pronoun(named, 'its', 'their')} log, and rerun the gate.")
        )
    if parts[LOCAL_STOPPED]:
        named = [local_step_name(leg.name) for leg in report.legs if local_step_name(leg.name) in steps]
        sentences.append(
            stop_sentence(
                named,
                parts[LOCAL_STOPPED],
                f"Read {pronoun(named, 'its', 'their')} output, then run the `unrun` step again"
                + pronoun(named, ", which resumes it.", " on each one's platform, which resumes it."),
            )
        )
    if parts[CAPPED]:
        sentences.append(
            f"a leg's cap cut the run short: {'; '.join(parts[CAPPED])}. Split the pull request, or move its "
            "module-level tables into the functions that use them, until it finishes."
        )
    for advice, legs in unmeasured.items():
        sentences.append(f"{'; '.join(legs)}. {advice[0].upper()}{advice[1:]}.")
    return [sentence if index == 0 else sentence[0].upper() + sentence[1:] for index, sentence in enumerate(sentences)]


def pronoun(named: Sequence[str], one: str, more: str) -> str:
    return one if len(named) == 1 else more


def stop_sentence(named: Sequence[str], parts: Sequence[str], advice: str) -> str:
    """The sentence naming the steps that stopped before their end and the mutants they had not reached."""
    return (
        f"{' and '.join(named)} stopped before {pronoun(named, 'its', 'their')} end, so the mutants "
        f"{pronoun(named, 'it', 'they')} had not reached did not run: {'; '.join(parts)}. {advice}"
    )


def unfinished_line(report: Report) -> str | None:
    """The line that leads the summary of a run the cap or a stop cut short or a suite left unjudged: the sentence of
    each cause that left mutants not run, as not_run_sentences words them, then each module's errored mutants and
    unconfirmed timeouts; None for a finished run."""
    errored: list[str] = []
    unconfirmed: list[str] = []
    for module in report.modules:
        for status, named, kept in ((ERRORED, "errored", errored), (UNCONFIRMED, "timed out", unconfirmed)):
            found = [index for index, outcome in enumerate(module.outcomes) if outcome.status == status]
            if found:
                kept.append(
                    f"{len(found)} of the {len(module.outcomes)} mutants of `{module.module}` {named} on "
                    + legs_leaving(module, found, status)
                )
    sentences = not_run_sentences(report)
    failed = failed_open_parts(report)
    if failed:
        advice = list(dict.fromkeys(["rerun the gate", *failed.values()]))
        sentences.append(
            "A suite that failed unmutated ran against no mutant, so it might have killed one that survived or that "
            f"no measured suite reached: {'; '.join(failed)}. Fix what the log shows each suite failed on, then "
            f"{', or '.join(advice)}."
        )
    if errored:
        sentences.append(
            f"A suite ended with neither a pass nor a test failure, so it judged nothing: {'; '.join(errored)}. Rerun "
            "the gate, and fix what its log shows the suite stopped on."
        )
    if unconfirmed:
        sentences.append(
            f"A CI timeout may be the runner's load rather than the mutant, so it judged nothing until a local run "
            f"confirms it: {'; '.join(unconfirmed)}. Run the gate's `unrun` step on each such leg's platform."
        )
    return f"**Unfinished, so not a verdict:** {' '.join(sentences)}" if sentences else None


def where_ran(leg: LegRun) -> str:
    """Where a leg's open mutants last ran, as a sentence names it."""
    return f"in the local run on {leg.name}" if leg.local else f"on {leg.name}"


def run_again(leg: LegRun) -> str:
    """What runs a leg's open mutants again on a contributor's machine, by the run that left them: a whole local run
    leaves no folder for the unrun step to complete, and the step refuses a leg whose local run ended until its file is
    removed, and resumes one that stopped before its end."""
    if leg.confirms:
        return "rerun the gate"
    if leg.local is None:
        return "run the gate's `unrun` step on each such leg's platform"
    if leg.local.ended:
        return f"remove `{local_name(leg.name)}` from the run's folder and run the `unrun` step again"
    return "run the `unrun` step again to resume the local run"


def failed_open_parts(report: Report) -> dict[str, str]:
    """For each leg whose suites that failed unmutated, where its open mutants last ran, leave a mutant open, as
    left_open counts them, those suites and that count, with what runs those mutants again, as run_again words it."""
    parts = {}
    for leg in report.legs:
        opened = left_open(report, leg)
        if leg.failed_open and opened:
            names = ", ".join(f"`{suite}`" for suite in leg.failed_open)
            part = (
                f"{names} {where_ran(leg)} {'leaves' if len(leg.failed_open) == 1 else 'leave'} {opened} "
                f"{'mutant' if opened == 1 else 'mutants'} that survived or no measured suite reached open"
            )
            parts[part] = run_again(leg)
    return parts


def stopped_steps(legs: Iterable[LegRun]) -> list[str]:
    """Each leg step that stopped before its end, by name, as step_name names it."""
    return [step_name(leg.name, shard) for leg in legs for shard in sorted(leg.stopped)]


def left_open(report: Report, leg: LegRun) -> int:
    """How many mutants a leg ran whose verdict a suite whose reach it left unmeasured, or one that failed unmutated on
    it, could still change: each that survived or that no measured suite reached, over every leg. A mutant killed or
    timed out on any leg keeps that verdict whatever another suite would do, and one not run is counted as such.

    Once a local run completed the leg, the suites that leave mutants open are its own, as open_suites and failed_open
    give them, and they ran against only the places it ran: a survivor the CI leg judged with every suite, which the
    local run never ran, keeps the CI leg's verdict, so it is not counted."""
    local = leg.local
    return sum(
        outcome.status in (SURVIVED, NOT_REACHED)
        for module in report.modules
        if leg.name in module.legs
        for place, outcome in enumerate(module.outcomes)
        if local is None or place in local.mutants.get(module.module, ())
    )


def legs_leaving(module: ModuleReport, indices: Iterable[int], status: str) -> str:
    """The legs that left any of a module's mutants at `indices` with `status`, in LEGS order."""
    return legs_named(
        module, {leg for index in indices for leg, outcome in module.ran(index).items() if outcome.status == status}
    )


def legs_named(module: ModuleReport, legs: Collection[str]) -> str:
    """Those of a module's legs among `legs`, in LEGS order."""
    return " and ".join(leg for leg in module.legs if leg in legs)


def leg_line(leg: LegRun) -> str:
    """A leg's workers and time, its shards' when it ran in more than one, and those of the local run that completed
    it, if one did."""
    line = (
        f"{leg.name}, which left no record of its mutants"
        if not leg.minutes
        else f"{leg.name}, {leg.workers} workers ran for {leg.seconds / 60:.0f} of its {leg.minutes} minutes"
        if leg.shards == 1
        else f"{leg.name}, {leg.shards} shards of {leg.workers} workers in all ran for at most "
        f"{leg.seconds / 60:.0f} of each one's {leg.minutes} minutes"
    )
    if leg.stopped and leg.minutes:
        line += f", {' and '.join(stopped_steps([leg]))} stopping before its end"
    if leg.local is None:
        return line
    local = leg.local
    count = sum(len(places) for places in local.mutants.values())
    spent = f"{local.seconds / 60:.0f} of {'its' if local.runs == 1 else 'their'} {local.minutes} minutes"
    return (
        f"{line}, and a local run on {leg.name} then ran the {count} {'mutant' if count == 1 else 'mutants'} it left "
        + "without a verdict, "
        + (
            f"{local.workers} workers for {spent}"
            if local.runs == 1
            else f"in {local.runs} runs of at most {local.workers} workers for {spent}"
        )
        + ("" if local.ended else ", stopping before its end")
    )


def suite_lines(report: Report, leg: LegRun) -> list[str]:
    """The summary's lines naming a leg's suites whose reach went unmeasured where its open mutants last ran, and the
    suites that failed unmutated on the leg and in the local run that completed it."""
    lines = []
    if leg.open_suites:
        names = ", ".join(f"`{suite}`" for suite in leg.open_suites)
        closed = (
            ""
            if left_open(report, leg)
            else " No mutant it ran survived or went unreached, so they leave no verdict open."
        )
        where = f"the local run on {leg.name}" if leg.local else leg.name
        lines += [
            "",
            f"The cap left these suites' reach unmeasured on {where}, so no mutant ran against them there: "
            f"{names}.{closed}",
        ]
    # A suite that failed where the leg's open mutants last ran leaves them open, as left_open counts them.
    closed = (
        "" if left_open(report, leg) else " No mutant it ran survived or went unreached, so it leaves no verdict open."
    )
    for suite, reason in leg.failed_suites.items():
        note = "" if leg.local else closed
        lines += ["", f"`{suite}` {reason} on {leg.name}, so no mutant ran against it there.{note}"]
    for suite, reason in leg.local.failed_suites.items() if leg.local else ():
        lines += ["", f"`{suite}` {reason} in the local run on {leg.name}, so no mutant ran against it there.{closed}"]
    return lines


def windows_rule_line() -> str:
    """The summary's line saying which modules each leg runs, naming each of PLATFORM_MODULES."""
    seam = sorted(PLATFORM_MODULES - {"platform_support"})
    named = ", ".join(f"`{name}`" for name in seam[:-1]) + f", or `{seam[-1]}`"
    return (
        "- The Linux leg runs every module's mutants, and the Windows leg those of each module that is or imports "
        f"`deployer/platform_support.py`, {named}, holds a `PLATFORM_ALLOWED` table, or reads a platform name in any "
        "expression, such as `sys.platform`, `msvcrt`, `creationflags`, or `os.altsep`; a mutant either leg killed "
        "counts as killed."
    )


def summary(report: Report) -> str:
    """The Markdown the run's summary page shows: a first line saying so when a cap cut the run short, then each
    module's legs, changed lines, counts, and kill ratio, each module with no mutant, then each surviving mutant, each
    mutant one leg alone killed, and each mutant not reached. An unfinished run's first line is followed by each leg's
    estimate that its mutants needed more than its cap left, naming the modules to split."""
    unfinished = unfinished_line(report)
    too_large = [advice for leg in report.legs if (advice := too_large_line(leg))] if unfinished else []
    ran = (
        f"- On {'; on '.join(leg_line(leg) for leg in report.legs)}; a mutant ran against the suites that executed its "
        "statement unmutated, fastest first, until one failed."
        if report.legs
        else "- No leg ran, since no changed line made a mutant."
    )
    lines = [
        *([unfinished, ""] if unfinished else []),
        *(line for advice in too_large for line in (advice, "")),
        "## Mutation gate",
        "",
        f"- Modules changed since `{report.base}`: {len(report.modules)}; mutants made by mutmut {report.mutmut} on "
        "the lines the pull request changed.",
        ran,
        windows_rule_line(),
        "",
        "| Module | Legs | Changed lines | Mutants | Killed | Timed out | Timed out unconfirmed | Survived "
        "| Not reached | Not run | Errored | Kill ratio |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for module in report.modules:
        found = counts(module.outcomes)
        cells = [", ".join(module.legs) or "none", str(module.lines), str(len(module.outcomes))]
        cells += [*(str(found[status]) for status in found), kill_ratio(found)]
        lines.append(f"| `{module.module}` | {' | '.join(cells)} |")
    for module in report.modules:
        if module.tables:
            lines += ["", table_line(module)]
        if module.checks:
            lines += ["", check_line(module)]
        if not (module.tables or module.checks or module.outcomes):
            lines += ["", empty_selection_line(module)]
    for module in report.modules:
        for cause, places in left_not_run(report, module).items():
            where = legs_named(module, {name for left in places.values() for name, _ in left})
            lines += ["", f"{CUT_BY[cause]} cut `{module.module}` short on {where}: {len(places)} mutants did not run."]
    for leg in report.legs:
        lines += suite_lines(report, leg)
    for module in report.modules:
        lines += survivor_lines(module) + errored_lines(module) + unconfirmed_lines(module)
        lines += leg_kill_lines(module) + unreached_lines(report, module)
    return "\n".join(lines) + "\n"


def no_module_line(base: str) -> str:
    return (
        f"**Mutation gate:** no Python module under `deployer/`, `tools/`, a skill's `scripts/`, or "
        f"`{POLICY_FOLDER}/`, and no validation program directly under `{VALIDATION_FOLDER}/`, changed since "
        f"`{base}`, so no mutant ran.\n"
    )


def other_sources(tree: Path, module: str) -> str:
    """The text of every Python file in a worktree but one module, read so that a name the module binds can be looked
    for in them; a byte that does not decode is replaced."""
    files = [path for path in file_presence.matching(tree, "**/*.py") if path.relative_to(tree).as_posix() != module]
    return "\n".join(path.read_bytes().decode("utf-8", "replace") for path in files)


def named_in(text: str, name: str) -> bool:
    """Whether text holds a name as a whole word."""
    return re.search(rf"\b{re.escape(name)}\b", text) is not None


def leg_modules(leg: str, selected: Selected) -> list[SelectedModule]:
    """The modules with a mutant whose mutants a leg runs: every one on Linux, and on Windows those runs_on_windows
    selects."""
    return [chosen for chosen in selected.modules if chosen.mutants and (leg != WINDOWS_LEG or chosen.windows)]


def needed_legs(selected: Selected) -> list[str]:
    """The legs with a mutant to run, in LEGS order; none when the run carries an earlier verdict."""
    return [] if selected.carried else [leg for leg in LEGS if leg_modules(leg, selected)]


def leg_shards(leg: str, selected: Selected) -> int:
    """How many shards a leg's mutants are dealt into: as many as the deal step's deal counts, one when the selection
    was read without a deal, and none when the leg has no mutant."""
    if not leg_modules(leg, selected):
        return 0
    return selected.dealt[leg][0] if leg in selected.dealt else 1


def dealt_shards(leg: str, selected: Selected) -> dict[str, list[int]]:
    """The shard, from 1, that runs each of a module's mutants, in the order of its places: the deal step's, as
    dealt_mutants deals them by cost, or, for a selection read without a deal, the one shard that holds them all."""
    modules = leg_modules(leg, selected)
    if leg in selected.dealt:
        places = selected.dealt[leg][1]
        return {chosen.module: list(places[chosen.module]) for chosen in modules}
    return {chosen.module: [1] * len(chosen.mutants) for chosen in modules}


def shard_places(leg: str, selected: Selected, shard: int) -> dict[str, list[int]]:
    """The places of each module's mutants that shard `shard`, from 1, of a leg runs, as dealt_shards deals them."""
    found: dict[str, list[int]] = {}
    for module, shards in dealt_shards(leg, selected).items():
        places = [place for place, dealt in enumerate(shards) if dealt == shard]
        if places:
            found[module] = places
    return found


def shard_modules(leg: str, selected: Selected, shard: int) -> list[SelectedModule]:
    """The modules a shard runs, each holding only its share of the module's mutants."""
    places = shard_places(leg, selected, shard)
    return [
        replace(chosen, mutants=tuple(chosen.mutants[place] for place in places[chosen.module]))
        for chosen in leg_modules(leg, selected)
        if chosen.module in places
    ]


def outcomes_name(leg: str) -> str:
    return OUTCOMES_FILE.format(leg=leg.casefold())


def shard_name(leg: str, shard: int) -> str:
    return SHARD_FILE.format(leg=leg.casefold(), shard=shard)


def local_name(leg: str) -> str:
    return LOCAL_FILE.format(leg=leg.casefold())


def reach_name(leg: str, shard: int) -> str:
    return REACH_FILE.format(leg=leg.casefold(), shard=shard)


def reach_shard_suites(leg: str, selected: Selected, shard: int) -> tuple[str, ...]:
    """The suites the selection deals to reach shard `shard`, from 1, of a leg; a shard it never dealt stops the
    step or the read."""
    shards = selected.reach.get(leg, ())
    if not 1 <= shard <= len(shards):
        raise RecordError(
            f"the selection deals the {leg} leg's reach into {len(shards)} shards, so it has no shard {shard}"
        )
    return shards[shard - 1]


def unwritten_reach(leg: str, selected: Selected, shard: int) -> ReachRun:
    """The run of a reach shard, from 1, of a leg whose step left no record, as one stopped before its first suite:
    every suite dealt to it unmeasured."""
    suites = reach_shard_suites(leg, selected, shard)
    return ReachRun(leg, shard, len(selected.reach[leg]), selected.head, {}, {}, list(suites), ended=False)


def joined_shards(leg: str, selected: Selected, shards: Sequence[LegRun]) -> LegRun:
    """A leg's run from each of its shards' runs, in shard order: each module's outcomes at the places of its
    mutants, the shard that ran each place, the shards' workers and estimates summed, their longest time, and each
    one's suites, a suite one shard left unmeasured counted as the leg's, since a mutant that shard ran survived
    without it."""
    placed: dict[str, dict[int, Outcome]] = {chosen.module: {} for chosen in leg_modules(leg, selected)}
    dealt: dict[str, dict[int, int]] = {module: {} for module in placed}
    for index, run in enumerate(shards, start=1):
        for module, places in shard_places(leg, selected, index).items():
            placed[module].update(zip(places, run.outcomes[module], strict=True))
            dealt[module].update(dict.fromkeys(places, index))
    needed: dict[str, float] = {}
    for run in shards:
        for module, seconds in run.needed.items():
            needed[module] = needed.get(module, 0.0) + seconds
    return LegRun(
        leg,
        max(run.minutes for run in shards),
        max(run.seconds for run in shards),
        sum(run.workers for run in shards),
        # The shards' places cover each module's mutants once each, so every place holds an outcome.
        {module: [found[place] for place in range(len(found))] for module, found in placed.items()},
        {suite: reason for run in shards for suite, reason in run.failed_suites.items()},
        sorted({suite for run in shards for suite in run.unmeasured_suites}),
        needed,
        sum(run.available for run in shards),
        shards=len(shards),
        stopped=tuple(shard for run in shards for shard in run.stopped),
        dealt={module: [found[place] for place in range(len(found))] for module, found in dealt.items()},
    )


def unwritten_shard(leg: str, selected: Selected, shard: int) -> LegRun:
    """The run of a shard, from 1, of a leg whose step left no record, as one stopped before its first: each of its
    mutants not run, no cap read, and nothing measured. joined_shards counts the shards it joins, so the run names no
    count of its own."""
    outcomes = {
        chosen.module: [Outcome(mutant, NOT_RUN) for mutant in chosen.mutants]
        for chosen in shard_modules(leg, selected, shard)
    }
    return LegRun(leg, 0, 0.0, 0, outcomes, {}, [], shard=shard, stopped=(shard,))


def joined(selected: Selected, legs: Sequence[LegRun]) -> Report:
    """The report of a run from its selection and each leg's run, the legs in LEGS order: each module's outcomes are
    those of every leg that ran it, as judged_outcomes reads them."""
    ordered = sorted(legs, key=lambda leg: LEGS.index(leg.name) if leg.name in LEGS else len(LEGS))
    judged = {leg.name: judged_outcomes(leg) for leg in ordered}
    modules = [
        ModuleReport(
            chosen.module,
            chosen.lines,
            chosen.tables,
            {leg.name: judged[leg.name][chosen.module] for leg in ordered if chosen.module in leg.outcomes},
            chosen.checks,
        )
        for chosen in selected.modules
    ]
    return Report(selected.base, selected.mutmut, modules, ordered)


def mutant_record(mutant: Mutant) -> dict[str, Any]:
    readers = None if mutant.readers is None else sorted(mutant.readers)
    return {
        "line": mutant.line,
        "before": mutant.before,
        "after": mutant.after,
        "start": mutant.change.start,
        "end": mutant.change.end,
        "replacement": mutant.change.text,
        "at_import": mutant.at_import,
        "readers": readers,
    }


def selection_record(selected: Selected) -> dict[str, Any]:
    """A selection as the select step hands it to the legs and the join."""
    return {
        "base": selected.base,
        "mutmut": selected.mutmut,
        "head": selected.head,
        "pull_head": selected.pull_head,
        "suites": list(selected.suites),
        "carried": None if selected.carried is None else carried_record(selected.carried),
        "reach": {leg: [list(shard) for shard in shards] for leg, shards in selected.reach.items()},
        "unmeasurable": {leg: list(suites) for leg, suites in selected.unmeasurable.items()},
        "modules": [
            {
                "module": chosen.module,
                "lines": chosen.lines,
                "tables": [list(table) for table in chosen.tables],
                "checks": list(chosen.checks),
                "windows": chosen.windows,
                "digest": chosen.digest,
                "mutants": [mutant_record(mutant) for mutant in chosen.mutants],
            }
            for chosen in selected.modules
        ],
    }


def carried_record(carried: Carried) -> dict[str, Any]:
    return {"run": carried.run, "head": carried.head, "summary": carried.summary}


def read_carried(value: object, where: str) -> Carried:
    found = READ.json_object(value, where, required=("run", "head", "summary"))
    return Carried(
        READ.string(found["run"], f"{where}.run"),
        READ.hex_digest(found["head"], f"{where}.head", 40, 64),
        READ.string(found["summary"], f"{where}.summary"),
    )


def read_record(path: Path, fields: Sequence[str] | None = None) -> dict[str, Any]:
    """The object a step wrote to `path`, holding exactly `fields` when they are given; a file that cannot be read as
    one stops the join."""
    try:
        record = json_reader.read_file(path)
    except (OSError, ValueError) as error:
        raise RecordError(f"{path.name} cannot be read: {error}") from error
    return READ.json_object(record, path.name, required=fields)


def at_least(minimum: int) -> Callable[[object, str], int]:
    """A reader of an integer of at least `minimum`, for an array's items."""
    return lambda value, where: READ.integer(value, where, minimum=minimum)


def read_mutant(module: str, value: object, where: str) -> Mutant:
    """A mutant as mutant_record writes it. One recorded as its module's whole mutated text, as the gate wrote each
    before it recorded a mutant's change, stops the read, naming the step that makes a selection this gate reads."""
    if isinstance(value, dict) and "source" in value:
        raise OlderRecordError(
            f"{where} records the mutant as its module's whole text, as an earlier release of the gate wrote it, "
            "not as its change",
            "run the Mutation workflow again to make mutants this gate reads",
        )
    found = READ.json_object(
        value, where, required=("line", "before", "after", "start", "end", "replacement", "at_import", "readers")
    )
    readers = READ.optional(READ.array, found["readers"], f"{where}.readers", at_least(1))
    start = READ.integer(found["start"], f"{where}.start", minimum=0)
    return Mutant(
        module,
        READ.integer(found["line"], f"{where}.line", minimum=1),
        READ.string(found["before"], f"{where}.before", empty=True),
        READ.string(found["after"], f"{where}.after", empty=True),
        Change(
            start,
            READ.integer(found["end"], f"{where}.end", minimum=start),
            READ.string(found["replacement"], f"{where}.replacement", empty=True),
        ),
        READ.boolean(found["at_import"], f"{where}.at_import"),
        None if readers is None else frozenset(readers),
    )


def read_table(value: object, where: str) -> tuple[str, str]:
    """A sanction table's name and the policy that reads it."""
    pair = READ.array(value, where, READ.string)
    if len(pair) != 2:
        raise READ.fail(where, "an array of a table's name and its policy", f"an array of {len(pair)} items")
    return pair[0], pair[1]


def read_selected_module(value: object, where: str) -> SelectedModule:
    entry = READ.json_object(
        value, where, required=("module", "lines", "tables", "windows", "digest", "mutants"), optional=("checks",)
    )
    module = READ.string(entry["module"], f"{where}.module")
    # The select step records every module's digest; a selection made without one reads back as empty, which a
    # local run refuses.
    digest = "" if entry["digest"] == "" else READ.hex_digest(entry["digest"], f"{where}.digest", 64)
    return SelectedModule(
        module,
        READ.integer(entry["lines"], f"{where}.lines", minimum=0),
        tuple(READ.array(entry["mutants"], f"{where}.mutants", functools.partial(read_mutant, module))),
        tuple(READ.array(entry["tables"], f"{where}.tables", read_table)),
        READ.boolean(entry["windows"], f"{where}.windows"),
        digest,
        # A selection written before the select step left a policy's own checks unmutated names none.
        tuple(READ.array(entry.get("checks", []), f"{where}.checks", READ.string)),
    )


def read_selection(path: Path) -> Selected:
    """The selection the select step wrote; a field of a kind the step does not write stops the join."""
    return read_selected(read_record(path), path.name)


def read_leg_name(value: str, where: str) -> str:
    """A leg's name as a key of a record's object at `where`."""
    if value not in LEGS:
        legs = ", ".join(f'"{leg}"' for leg in LEGS)
        raise READ.fail(f"{where}.{value}", f"a leg, one of {legs}", f'"{value}"')
    return value


def read_suites_of(suites: Collection[str]) -> Callable[[object, str], str]:
    """A reader of a suite the selection names, for an array's items."""

    def read(value: object, where: str) -> str:
        suite = READ.string(value, where)
        if suite not in suites:
            raise READ.fail(where, "a suite of the selection", suite)
        return suite

    return read


def read_parts_of(suites: Collection[str]) -> Callable[[object, str], str]:
    """A reader of a suite the selection names, or of one shard of one by the name shard_label gives it, for an array's
    items."""

    def read(value: object, where: str) -> str:
        label = READ.string(value, where)
        try:
            suite, shard = labelled_shard(label)
        except ValueError as error:
            raise READ.fail(where, "a suite of the selection or a shard of one", str(error)) from error
        # Only the form shard_label writes names a shard, so one shard never goes by two names.
        if suite not in suites or (shard and (shard[1] == 1 or shard_label(suite, shard[0] - 1, shard[1]) != label)):
            raise READ.fail(where, "a suite of the selection", label)
        return label

    return read


def read_reach_deal(
    reach: object, unmeasurable: object, where: str, suites: Collection[str]
) -> tuple[dict[str, tuple[tuple[str, ...], ...]], dict[str, tuple[str, ...]]]:
    """Each leg's reach shards and its unmeasurable suites as selection_record writes them: at most MAX_REACH_SHARDS
    shards of at least one suite each, every suite one of the selection's, dealt whole or as every shard of one count,
    and none dealt twice or both dealt and named unmeasurable, so each suite's reach is measured once."""
    dealt: dict[str, tuple[tuple[str, ...], ...]] = {}
    for leg, shards in READ.json_object(reach, f"{where}.reach").items():
        at = f"{where}.reach.{read_leg_name(leg, f'{where}.reach')}"
        listed = READ.array(shards, at)
        if len(listed) > MAX_REACH_SHARDS:
            raise READ.fail(at, f"at most {MAX_REACH_SHARDS} shards", str(len(listed)))
        found = []
        for index, shard in enumerate(listed):
            named = tuple(READ.array(shard, f"{at}[{index}]", read_parts_of(suites)))
            if not named:
                raise READ.fail(f"{at}[{index}]", "a shard of at least one suite", "none")
            found.append(named)
        dealt[leg] = tuple(found)
    named_unmeasurable: dict[str, tuple[str, ...]] = {}
    for leg, listed in READ.json_object(unmeasurable, f"{where}.unmeasurable").items():
        at = f"{where}.unmeasurable.{read_leg_name(leg, f'{where}.unmeasurable')}"
        named_unmeasurable[leg] = tuple(READ.array(listed, at, read_suites_of(suites)))
    for leg in LEGS:
        counted = Counter(
            [suite for shard in dealt.get(leg, ()) for suite in shard] + list(named_unmeasurable.get(leg, ()))
        )
        twice = sorted(suite for suite, count in counted.items() if count > 1)
        if twice:
            raise READ.fail(f"{where}.reach.{leg}", "a deal of each suite once", f"{twice[0]} twice")
        counts: dict[str, set[int]] = {}
        for label in counted:
            suite, shard = labelled_shard(label)
            counts.setdefault(suite, set()).add(shard[1] if shard else 1)
        for suite, split in counts.items():
            wanted = [shard_label(suite, index, count) for count in split if count > 1 for index in range(count)]
            missing = [label for label in wanted if label not in counted]
            if len(split) > 1 or missing:
                raise READ.fail(
                    f"{where}.reach.{leg}",
                    f"a deal of {suite} whole or as every shard of one count",
                    f"none of {missing[0]}" if len(split) == 1 else "more than one of these",
                )
    return dealt, named_unmeasurable


def read_selected(value: object, where: str) -> Selected:
    """A selection as selection_record writes it, read at `where`. One written before the select step dealt the
    suites' reach, whose legs measured it themselves, stops the read, naming the run that makes one this gate reads."""
    if isinstance(value, dict) and "reach" not in value:
        raise OlderRecordError(
            f"{where} records no deal of the suites' reach, as an earlier release of the gate wrote it",
            "run the Mutation workflow again to make a selection this gate reads",
        )
    record = READ.json_object(
        value,
        where,
        required=("base", "mutmut", "head", "suites", "carried", "modules", "reach", "unmeasurable"),
        optional=("pull_head",),
    )
    modules = tuple(READ.array(record["modules"], f"{where}.modules", read_selected_module))
    # The select step records the commit it ran at; a selection made without one reads back as empty, which a local
    # run refuses. Git names a commit by SHA-1, or by SHA-256 in a repository that uses it.
    head = "" if record["head"] == "" else READ.hex_digest(record["head"], f"{where}.head", 40, 64)
    # The pull request's head that commit merges, empty when it merges none; a selection written before the select
    # step recorded it names none.
    pulled = record.get("pull_head", "")
    pull_head = "" if pulled == "" else READ.hex_digest(pulled, f"{where}.pull_head", 40, 64)
    seen: set[str] = set()
    for index, chosen in enumerate(modules):
        # A leg's outcomes are keyed by module, so a module listed twice would give both entries one list.
        if chosen.module in seen:
            raise READ.fail(f"{where}.modules[{index}].module", "a module no earlier entry names", chosen.module)
        seen.add(chosen.module)
    suites = tuple(READ.array(record["suites"], f"{where}.suites", READ.string))
    reach, unmeasurable = read_reach_deal(record["reach"], record["unmeasurable"], where, frozenset(suites))
    return Selected(
        READ.string(record["base"], f"{where}.base"),
        READ.string(record["mutmut"], f"{where}.mutmut"),
        modules,
        head,
        suites,
        READ.optional(read_carried, record["carried"], f"{where}.carried"),
        pull_head,
        reach,
        unmeasurable,
    )


@dataclass(frozen=True)
class Verdict:
    """A finished run's verdict as its join leaves it for the next run of the pull request: the run, the selection it
    judged, whose head is the commit it tested, the git object name of each file of that commit's tree, and the
    run's summary."""

    run: str
    selected: Selected
    files: Mapping[str, str]
    summary: str


def verdict_record(verdict: Verdict) -> dict[str, Any]:
    return {
        "run": verdict.run,
        "selection": selection_record(verdict.selected),
        "files": dict(verdict.files),
        "summary": verdict.summary,
    }


def read_verdict(path: Path) -> Verdict:
    """The verdict an earlier run's join left; one that is not as verdict_record writes it, or whose selection records
    no commit or carried a verdict itself, stops the read, which carries nothing."""
    record = read_record(path, ("run", "selection", "files", "summary"))
    selected = read_selected(record["selection"], f"{path.name}.selection")
    if not selected.head or selected.carried:
        raise RecordError(f"{path.name}.selection is not one a run tested at a recorded commit")
    files = READ.json_object(record["files"], f"{path.name}.files")
    return Verdict(
        READ.string(record["run"], f"{path.name}.run"),
        selected,
        {name: READ.hex_digest(entry, f"{path.name}.files.{name}", 40, 64) for name, entry in files.items()},
        READ.string(record["summary"], f"{path.name}.summary"),
    )


def tree_files(root: Path, git: GitClient) -> dict[str, str]:
    """Each file of HEAD's tree, by its path from the root, with the git object name of its content."""
    listing = git.output(["ls-tree", "-r", "-z", "--full-tree", "HEAD"], directory=root)
    files = {}
    for entry in filter(None, listing.split("\0")):
        about, _, path = entry.partition("\t")
        files[path] = about.split()[2]
    return files


def selection_difference(earlier: Selected, selected: Selected) -> str | None:
    """What a selection makes otherwise than the one an earlier run judged, other than the commit it is made at: its
    base, its mutmut release, a module's text, changed lines, mutants, tables, checks, or legs, or the suites that reach
    the modules with a mutant; None when it makes the same."""
    if (earlier.base, earlier.mutmut) != (selected.base, selected.mutmut):
        return f"its base and mutmut release were `{earlier.base}` and {earlier.mutmut}"
    before = {chosen.module: chosen for chosen in earlier.modules}
    now = {chosen.module: chosen for chosen in selected.modules}
    differing = sorted(module for module in before.keys() | now.keys() if before.get(module) != now.get(module))
    if differing:
        return f"the mutants of {', '.join(f'`{module}`' for module in differing)} are not the ones it judged"
    if earlier.suites != selected.suites:
        return "the suites that reach the mutated modules are not the ones it ran"
    return None


def carry_problem(verdict: Verdict, selected: Selected, files: Mapping[str, str], root: Path) -> str | None:
    """Why a run cannot carry an earlier run's verdict, or None when it can: it can when it makes the same mutants of
    the same module texts, reached by the same suites, as selection_difference compares them, and no file that changed
    between the tree the verdict tested and this one is one of GATE_FILES, the gate's own module or one it imports,
    directly or through others, or reaches a suite that reaches a mutated module, as `job_selection.reached_suites`
    selects the suites a change reaches, the selection the gate trusts to choose the suites it runs."""
    difference = selection_difference(verdict.selected, selected)
    if difference:
        return difference
    changed = sorted(path for path in verdict.files.keys() | files.keys() if verdict.files.get(path) != files.get(path))
    if not changed:
        return None
    named = [path for path in changed if path in GATE_FILES]
    if named:
        return f"{', '.join(f'`{path}`' for path in named)} changed, which the gate runs by"
    listed = [path.relative_to(root).as_posix() for path in repository_files(root)]
    if GATE_MODULE in importers(changed, python_imports(root, listed)):
        return f"`{GATE_MODULE}` or a module it imports changed"
    reached = sorted(set(reaching_suites(root, changed)) & set(selected.suites))
    if reached:
        return f"a change since reaches {', '.join(f'`{suite}`' for suite in reached)}, which reach the mutants"
    return None


def outcome_record(outcome: Outcome) -> dict[str, Any]:
    return {"status": outcome.status, "suites": list(outcome.suites), "tests": list(outcome.tests)}


def leg_record(leg: LegRun) -> dict[str, Any]:
    """A leg's run as the leg step hands it to the join, each outcome by its mutant's place in the selection, and
    whether the step reached its end, which a record it writes as it goes does not."""
    return {
        "leg": leg.name,
        "shard": leg.shard,
        "shards": leg.shards,
        "ended": not leg.stopped,
        "minutes": leg.minutes,
        "seconds": leg.seconds,
        "workers": leg.workers,
        "failed_suites": leg.failed_suites,
        "unmeasured_suites": leg.unmeasured_suites,
        "needed": leg.needed,
        "available": leg.available,
        "outcomes": {module: [outcome_record(outcome) for outcome in found] for module, found in leg.outcomes.items()},
    }


def deal_record(selected: Selected, dealt: Mapping[str, tuple[int, Mapping[str, list[int]]]]) -> dict[str, Any]:
    """The deal step's deal of each needed leg's mutants into shards, as dealt_mutants deals them, at the selection's
    commit."""
    return {
        "head": selected.head,
        "legs": {leg: {"shards": count, "places": dict(places)} for leg, (count, places) in dealt.items()},
    }


def read_deal(path: Path, selected: Selected) -> dict[str, tuple[int, dict[str, list[int]]]]:
    """The deal the deal step wrote: a deal at another commit than the selection's, one that leaves out a leg with a
    mutant to run or deals one with none, deals a module's mutants other than one each, or deals no mutant to a
    shard it counts stops the read."""
    record = read_record(path, ("head", "legs"))
    # A selection of no module records no commit, and so does its deal; any other deal names one.
    unnamed = record["head"] == "" and not selected.modules
    head = "" if unnamed else READ.hex_digest(record["head"], f"{path.name}.head", 40, 64)
    if head != selected.head:
        raise RecordError(
            f"{path.name} dealt the mutants at {head or 'no commit'}, and the selection records "
            f"{selected.head or 'no commit'}"
        )
    legs = READ.json_object(record["legs"], f"{path.name}.legs")
    needed = needed_legs(selected)
    for leg in needed:
        if leg not in legs:
            raise RecordError(f"{path.name} deals no shard of the {leg} leg, whose mutants the selection runs")
    for leg in legs:
        if leg not in needed:
            raise RecordError(f"{path.name} deals the {leg} leg, which runs none of the selection's mutants")
    dealt: dict[str, tuple[int, dict[str, list[int]]]] = {}
    for leg in needed:
        at = f"{path.name}.legs.{leg}"
        entry = READ.json_object(legs[leg], at, required=("shards", "places"))
        count = READ.integer(entry["shards"], f"{at}.shards", minimum=1, maximum=MAX_SHARDS)
        places = READ.json_object(entry["places"], f"{at}.places")
        modules = leg_modules(leg, selected)
        for module in places:
            if module not in {chosen.module for chosen in modules}:
                raise RecordError(f"{path.name} deals {module}, whose mutants the {leg} leg does not run")
        found: dict[str, list[int]] = {}
        for chosen in modules:
            listed = READ.array(
                places.get(chosen.module, []),
                f"{at}.places.{chosen.module}",
                functools.partial(READ.integer, minimum=1, maximum=count),
            )
            if len(listed) != len(chosen.mutants):
                raise RecordError(
                    f"{path.name} deals {len(listed)} of {chosen.module}'s mutants on the {leg} leg, not one for each "
                    f"of its {len(chosen.mutants)}"
                )
            found[chosen.module] = listed
        used = {shard for listed in found.values() for shard in listed}
        empty = [shard for shard in range(1, count + 1) if shard not in used]
        if empty:
            raise RecordError(f"{path.name} deals no mutant to shard {empty[0]} of the {leg} leg")
        dealt[leg] = (count, found)
    return dealt


def joined_parts(parts: Sequence[Reach]) -> Reach:
    """A suite's reach from the reach of each of its shards, every one measured: each line any of them ran; a line's
    tests from all that ran it, only where each names the tests that did, since one that ran it outside its tests'
    own functions leaves the line to the whole suite, as the suite's one run would; and their seconds together."""
    lines: dict[str, frozenset[int]] = {}
    tests: dict[str, dict[int, frozenset[str]]] = {}
    for module in dict.fromkeys(module for part in parts for module in part.lines):
        ran = [(part.lines.get(module, frozenset[int]()), part.tests.get(module, {})) for part in parts]
        lines[module] = frozenset().union(*(executed for executed, _ in ran))
        tests[module] = {
            line: frozenset().union(*(named[line] for executed, named in ran if line in executed))
            for line in sorted(lines[module])
            if all(line in named for executed, named in ran if line in executed)
        }
    # A shard pytest could list no test for names none, so its lines run the whole suite, and the count is no test's.
    return Reach(sum(part.seconds for part in parts), lines, tests, min(part.collected for part in parts))


def joined_suites(run: ReachRun, dealt: Iterable[str]) -> ReachRun:
    """A run whose suites are named as they were `dealt`, a long one by its shards, with each named by its own path: a
    suite dealt in shards is measured only when each of them is, failed when any failed, naming the shard, and
    unmeasured otherwise."""
    parts: dict[str, list[str]] = {}
    for label in dealt:
        parts.setdefault(labelled_shard(label)[0], []).append(label)
    reach: dict[str, Reach] = {}
    failed: dict[str, str] = {}
    unmeasured = []
    for suite, labels in parts.items():
        broken = [label for label in labels if label in run.failed_suites]
        if broken == [suite]:
            failed[suite] = run.failed_suites[suite]
        elif broken:
            shard = broken[0].removeprefix(suite).strip(" []")
            failed[suite] = f"in its {shard} {run.failed_suites[broken[0]]}"
        elif all(label in run.reach for label in labels):
            measured = [run.reach[label] for label in labels]
            reach[suite] = measured[0] if labels == [suite] else joined_parts(measured)
        else:
            unmeasured.append(suite)
    return replace(run, reach=reach, failed_suites=failed, unmeasured_suites=unmeasured)


def joined_reach(folder: Path, selected: Selected, leg: str) -> ReachRun:
    """A leg's reach from each of its reach shards' records in `folder`, a shard with none read as unwritten_reach
    reads it: every suite each measured, each one's failed and unmeasured suites, a suite dealt in shards joined as
    joined_suites joins it, and the suites the selection names unmeasurable, as one run of shard 0 that reached its end
    only if every shard did."""
    runs = []
    for shard in range(1, len(selected.reach.get(leg, ())) + 1):
        path = folder / reach_name(leg, shard)
        present = file_presence.is_present(path)
        runs.append(read_reach(path, selected, leg, shard) if present else unwritten_reach(leg, selected, shard))
    whole = ReachRun(
        leg,
        0,
        len(runs),
        selected.head,
        {suite: measured for run in runs for suite, measured in run.reach.items()},
        {suite: reason for run in runs for suite, reason in run.failed_suites.items()},
        [suite for run in runs for suite in run.unmeasured_suites],
        all(run.ended for run in runs),
    )
    joined = joined_suites(whole, (label for shard in selected.reach.get(leg, ()) for label in shard))
    return replace(joined, unmeasured_suites=[*joined.unmeasured_suites, *selected.unmeasurable.get(leg, ())])


def measured_record(measured: Reach) -> dict[str, Any]:
    """A suite's reach as a reach shard hands it on: its seconds, the count of tests pytest listed, each changed
    module's lines it executed, and, for each line only the suite's own tests executed, those tests, each line by its
    number in decimal."""
    return {
        "seconds": measured.seconds,
        "collected": measured.collected,
        "lines": {module: sorted(lines) for module, lines in measured.lines.items()},
        "tests": {
            module: {str(line): sorted(tests) for line, tests in sorted(by_line.items())}
            for module, by_line in measured.tests.items()
        },
    }


def reach_record(run: ReachRun) -> dict[str, Any]:
    """A reach shard's run as the reach step hands it to the deal, the legs, and the join, and whether the step
    reached its end, which a record it writes as it goes does not."""
    return {
        "leg": run.leg,
        "shard": run.shard,
        "shards": run.shards,
        "head": run.head,
        "ended": run.ended,
        "reach": {suite: measured_record(measured) for suite, measured in run.reach.items()},
        "failed_suites": run.failed_suites,
        "unmeasured_suites": run.unmeasured_suites,
    }


def local_record(leg: str, local: LocalRun) -> dict[str, Any]:
    """A local run as the unrun step writes it beside the record of the leg it completed, whether it reached its end,
    which a record it writes as it goes does not, and, for one that resumed a stopped run, the places it kept."""
    return {
        "leg": leg,
        "ended": local.ended,
        "minutes": local.minutes,
        "seconds": local.seconds,
        "workers": local.workers,
        "mutants": local.mutants,
        "failed_suites": local.failed_suites,
        "unmeasured_suites": local.unmeasured_suites,
        "outcomes": {
            module: [outcome_record(outcome) for outcome in found] for module, found in local.outcomes.items()
        },
        "kept": local.kept,
        "runs": local.runs,
        "head": local.head,
    }


def read_outcome(mutant: Mutant, value: object, where: str) -> Outcome:
    """A mutant's outcome in a shape try_mutant writes: a mutant a suite killed, outlasted, or passed names the suites
    it ran, at least one, as does one a suite ran against and left errored; one no suite reached names none; one the
    cap left names those it ran first; and no suite has more than one count of tests. Any other shape stops the join,
    so no mutant reads as killed unless a suite killed it; read_leg also refuses a suite its leg judged nothing with."""
    entry = READ.json_object(value, where, required=("status", "suites", "tests"))
    status = READ.one_of(entry["status"], f"{where}.status", STATUSES)
    suites = tuple(READ.array(entry["suites"], f"{where}.suites", READ.string))
    tests = tuple(READ.array(entry["tests"], f"{where}.tests", at_least(0)))
    if status in (KILLED, TIMED_OUT, SURVIVED, ERRORED) and not suites:
        article = "an" if status == ERRORED else "a"
        raise READ.fail(f"{where}.suites", f"the suites {article} {status} mutant ran, at least one", "an empty array")
    if status == NOT_REACHED and suites:
        raise READ.fail(f"{where}.suites", "empty for a mutant no suite reached", f"an array of {len(suites)} items")
    if len(tests) > len(suites):
        raise READ.fail(
            f"{where}.tests", f"an array of at most {len(suites)} items, one for each suite", f"{len(tests)} items"
        )
    return Outcome(mutant, status, suites, tests)


def read_outcomes(
    path: Path, value: object, mutants: Mapping[str, Sequence[Mutant]], who: str
) -> dict[str, list[Outcome]]:
    """Each module's outcomes, given the mutants at their places; a record that leaves out a module the leg or the
    shard `who` names runs, holds one it does not, or holds a count of outcomes that is not the module's count of
    mutants stops the join."""
    found = READ.json_object(value, f"{path.name}.outcomes")
    missing = [module for module in mutants if module not in found]
    if missing:
        raise RecordError(
            f"{path.name} holds no outcomes of {listed_names(missing, line=str)}, so its mutants have no verdict"
        )
    outcomes: dict[str, list[Outcome]] = {}
    for module, entries in found.items():
        if module not in mutants:
            raise RecordError(f"{path.name} holds outcomes of {module}, whose mutants the {who} does not run")
        where = f"{path.name}.outcomes.{module}"
        listed = READ.array(entries, where)
        if len(listed) != len(mutants[module]):
            raise RecordError(f"{path.name} holds {len(listed)} outcomes of {module}, not one for each of its mutants")
        outcomes[module] = [
            read_outcome(mutant, entry, f"{where}[{index}]")
            for index, (mutant, entry) in enumerate(zip(mutants[module], listed, strict=True))
        ]
    return outcomes


def read_leg(path: Path, selected: Selected, leg: str, shard: int = 0) -> LegRun:
    """The run the leg step of `leg` wrote, the whole leg's or, when `shard` names one, that shard's, each outcome given
    the mutant at its place in the selection; a record that names another leg or another shard, or a deal of the leg
    into another count of shards than the selection's, whose outcomes are not one for each mutant of each module the
    leg or the shard runs, or one of whose outcomes names a suite the same record lists as failed unmutated or left
    unmeasured, which ran against no mutant, stops the join."""
    fields = (
        "leg",
        "shard",
        "shards",
        "ended",
        "minutes",
        "seconds",
        "workers",
        "failed_suites",
        "unmeasured_suites",
        "needed",
        "available",
        "outcomes",
    )
    record = read_record(path, fields)
    name = READ.one_of(record["leg"], f"{path.name}.leg", LEGS)
    if name != leg:
        raise RecordError(f"{path.name} holds the {name} leg's run, not the {leg} leg's")
    number = READ.integer(record["shard"], f"{path.name}.shard", minimum=0)
    if number != shard:
        held, wanted = (f"shard {value} of the leg" if value else "the whole leg" for value in (number, shard))
        raise RecordError(f"{path.name} holds the {leg} leg's run of {held}, not of {wanted}")
    count = READ.integer(record["shards"], f"{path.name}.shards", minimum=1)
    dealt = leg_shards(leg, selected) if shard else 1
    if count != dealt:
        raise RecordError(f"{path.name} deals the {leg} leg into {count} shards, not the {dealt} its selection deals")
    modules = shard_modules(leg, selected, shard) if shard else leg_modules(leg, selected)
    mutants = {chosen.module: chosen.mutants for chosen in modules}
    needed = READ.json_object(record["needed"], f"{path.name}.needed")
    run = LegRun(
        name,
        # The cap, which --minutes holds to at least 1; a leg with nothing to run writes no worker.
        READ.integer(record["minutes"], f"{path.name}.minutes", minimum=1),
        READ.number(record["seconds"], f"{path.name}.seconds"),
        READ.integer(record["workers"], f"{path.name}.workers", minimum=0),
        read_outcomes(path, record["outcomes"], mutants, f"{leg} leg's shard {shard}" if shard else f"{leg} leg"),
        read_failed(record["failed_suites"], f"{path.name}.failed_suites"),
        READ.array(record["unmeasured_suites"], f"{path.name}.unmeasured_suites", READ.string),
        {module: READ.number(seconds, f"{path.name}.needed.{module}") for module, seconds in needed.items()},
        READ.number(record["available"], f"{path.name}.available"),
        shard=shard,
        shards=count,
        stopped=() if READ.boolean(record["ended"], f"{path.name}.ended") else (shard,),
    )
    refuse_unjudged_suites(path.name, "leg", run.outcomes, run.failed_suites, run.unmeasured_suites)
    return run


def read_measured(value: object, where: str, modules: Collection[str]) -> Reach:
    """A suite's reach as measured_record writes it: its lines only of modules the leg mutates, and its tests only at
    lines it executed, each named by its number in decimal."""
    entry = READ.json_object(value, where, required=("seconds", "collected", "lines", "tests"))
    seconds = READ.number(entry["seconds"], f"{where}.seconds")
    if seconds < 0:
        raise READ.fail(f"{where}.seconds", "a number of at least 0", str(seconds))
    lines: dict[str, frozenset[int]] = {}
    for module, listed in READ.json_object(entry["lines"], f"{where}.lines").items():
        if module not in modules:
            raise READ.fail(f"{where}.lines.{module}", "a module the leg mutates", module)
        lines[module] = frozenset(READ.array(listed, f"{where}.lines.{module}", at_least(1)))
    tests: dict[str, dict[int, frozenset[str]]] = {}
    for module, by_line in READ.json_object(entry["tests"], f"{where}.tests").items():
        executed = lines.get(module, frozenset())
        found: dict[int, frozenset[str]] = {}
        for key, named in READ.json_object(by_line, f"{where}.tests.{module}").items():
            at = f"{where}.tests.{module}.{key}"
            line = whole_number.parse(key)
            # measured_record writes a line as str() does, so a number written any other way is not its key.
            if line is None or str(line) != key or line not in executed:
                raise READ.fail(at, "a line the suite executed", key)
            found[line] = frozenset(READ.array(named, at, READ.string))
        tests[module] = found
    return Reach(seconds, lines, tests, READ.integer(entry["collected"], f"{where}.collected", minimum=0))


def read_reach(path: Path, selected: Selected, leg: str, shard: int) -> ReachRun:
    """The run the reach step of reach shard `shard`, from 1, of `leg` wrote: a record that names another leg, another
    shard, another count of shards than the selection deals, or another commit than the selection's, a suite the
    selection does not deal the shard or one it names twice, or a line of a module the leg does not mutate stops the
    read, and one that reached its end naming no outcome of a suite dealt to it too. A suite a record written as the
    step went names no outcome of is unmeasured."""
    suites = reach_shard_suites(leg, selected, shard)
    fields = ("leg", "shard", "shards", "head", "ended", "reach", "failed_suites", "unmeasured_suites")
    record = read_record(path, fields)
    name = READ.one_of(record["leg"], f"{path.name}.leg", LEGS)
    if name != leg:
        raise RecordError(f"{path.name} holds the {name} leg's reach, not the {leg} leg's")
    number = READ.integer(record["shard"], f"{path.name}.shard", minimum=1)
    if number != shard:
        raise RecordError(f"{path.name} holds shard {number} of the {leg} leg's reach, not shard {shard}")
    count = READ.integer(record["shards"], f"{path.name}.shards", minimum=1)
    dealt = len(selected.reach[leg])
    if count != dealt:
        raise RecordError(
            f"{path.name} deals the {leg} leg's reach into {count} shards, not the {dealt} its selection deals"
        )
    head = READ.hex_digest(record["head"], f"{path.name}.head", 40, 64)
    if head != selected.head:
        raise RecordError(f"{path.name} measured the reach at {head}, not {selected.head}, the selection's")
    modules = frozenset(chosen.module for chosen in leg_modules(leg, selected))
    named: set[str] = set()

    def once(suite: str, where: str) -> str:
        if suite not in suites:
            raise READ.fail(where, "a suite of the shard", suite)
        if suite in named:
            raise READ.fail(where, "a suite the record names once", "it twice")
        named.add(suite)
        return suite

    reach = {
        once(suite, f"{path.name}.reach.{suite}"): read_measured(value, f"{path.name}.reach.{suite}", modules)
        for suite, value in READ.json_object(record["reach"], f"{path.name}.reach").items()
    }
    failed = read_failed(record["failed_suites"], f"{path.name}.failed_suites")
    for suite in failed:
        once(suite, f"{path.name}.failed_suites.{suite}")
    unmeasured = READ.array(record["unmeasured_suites"], f"{path.name}.unmeasured_suites", READ.string)
    for index, suite in enumerate(unmeasured):
        once(suite, f"{path.name}.unmeasured_suites[{index}]")
    ended = READ.boolean(record["ended"], f"{path.name}.ended")
    left = [suite for suite in suites if suite not in named]
    if left and ended:
        raise RecordError(f"{path.name} ended without measuring {left[0]}, which its shard was dealt")
    return ReachRun(leg, shard, count, head, reach, failed, [*unmeasured, *left], ended)


def refuse_unjudged_suites(
    where: str,
    who: str,
    outcomes: Mapping[str, Sequence[Outcome]],
    failed: Mapping[str, str],
    unmeasured: Sequence[str],
    kept: Mapping[str, Collection[int]] | None = None,
) -> None:
    """Stop the join at an outcome naming a suite its own run lists as failed unmutated or left unmeasured, which ran
    against no mutant there; an outcome at an index `kept` names for its module is an earlier run's, which the lists do
    not describe."""
    unjudged = {**dict.fromkeys(failed, "failed_suites"), **dict.fromkeys(unmeasured, "unmeasured_suites")}
    for module, found in outcomes.items():
        for index, outcome in enumerate(found):
            if kept and index in kept.get(module, ()):
                continue
            for suite in outcome.suites:
                if suite in unjudged:
                    raise READ.fail(
                        f"{where}.outcomes.{module}[{index}].suites",
                        f"suites the {who} ran, none of them in its {unjudged[suite]}",
                        f"{suite}, which {where}.{unjudged[suite]} lists",
                    )


def left_without_verdict(leg: LegRun) -> frozenset[str]:
    """The statuses of a CI leg's outcomes a local run may run again: not run, errored, or timed out, and, while a
    suite's reach went unmeasured on the leg or a suite failed unmutated there, survived or not reached, which that
    suite might have killed, as resumable_places reads a local run's."""
    judged_without = leg.unmeasured_suites or leg.failed_suites
    return frozenset({NOT_RUN, ERRORED, TIMED_OUT, *((SURVIVED, NOT_REACHED) if judged_without else ())})


def read_failed(value: object, where: str) -> dict[str, str]:
    """The suites a run lists as failed unmutated, each with why."""
    failed = READ.json_object(value, where)
    return {suite: READ.string(reason, f"{where}.{suite}") for suite, reason in failed.items()}


def read_local(value: object, where: str, leg: LegRun) -> LocalRun:
    """The local run the unrun step wrote beside a leg's record, with its outcome of each mutant it ran. A record
    naming another leg, a module the leg holds no outcomes
    of, a place past the end of a module's outcomes, a place named twice, a place whose CI outcome left_without_verdict
    does not let a local run replace, a count of outcomes that is not the count of places, or an outcome naming a
    suite the local run judged nothing with stops the join, so a local outcome stands only where the CI leg left no
    verdict. A record that names no end was written whole at its end, as the step wrote every record before it wrote
    one as it went, so it reads as ended; one that names no runs or kept places ran once, and one that names no head
    was written before the step recorded the commit it ran at, which read_run then cannot hold it to. A kept place
    must be one of its module's places, named once, and the outcome there an earlier run's, which the record's own
    suites do not judge."""
    fields = ("leg", "minutes", "seconds", "workers", "mutants", "failed_suites", "unmeasured_suites", "outcomes")
    found = READ.json_object(value, where, required=fields, optional=("ended", "kept", "runs", "head"))
    name = READ.one_of(found["leg"], f"{where}.leg", LEGS)
    if name != leg.name:
        raise RecordError(f"{where} holds a local run of the {name} leg, not of the {leg.name} leg")
    places = READ.json_object(found["mutants"], f"{where}.mutants")
    listed = READ.json_object(found["outcomes"], f"{where}.outcomes")
    if set(listed) != set(places):
        raise RecordError(f"{where}.outcomes holds {sorted(listed)}, not the modules {where}.mutants names")
    replaceable = left_without_verdict(leg)
    mutants: dict[str, list[int]] = {}
    outcomes: dict[str, list[Outcome]] = {}
    for module, named in places.items():
        if module not in leg.outcomes:
            raise RecordError(f"{where}.mutants names {module}, whose mutants the leg does not run")
        ci = leg.outcomes[module]
        at = READ.array(named, f"{where}.mutants.{module}", at_least(0))
        if any(place >= len(ci) for place in at) or len(set(at)) != len(at):
            raise RecordError(f"{where}.mutants.{module} names {at}, not distinct places among its {len(ci)} mutants")
        judged = [place for place in at if ci[place].status not in replaceable]
        if judged:
            raise RecordError(
                f"{where}.mutants.{module} names {judged}, whose CI outcomes "
                f"({', '.join(ci[place].status for place in judged)}) left no mutant without a verdict"
            )
        entries = READ.array(listed[module], f"{where}.outcomes.{module}")
        if len(entries) != len(at):
            raise RecordError(f"{where}.outcomes.{module} holds {len(entries)} outcomes, not one for each place")
        mutants[module] = at
        outcomes[module] = [
            read_outcome(ci[place].mutant, entry, f"{where}.outcomes.{module}[{index}]")
            for index, (place, entry) in enumerate(zip(at, entries, strict=True))
        ]
    kept: dict[str, list[int]] = {}
    for module, named in READ.json_object(found.get("kept", {}), f"{where}.kept").items():
        at = READ.array(named, f"{where}.kept.{module}", at_least(0))
        if module not in mutants or not set(at) <= set(mutants[module]) or len(set(at)) != len(at):
            raise RecordError(f"{where}.kept.{module} names {at}, not distinct places among {where}.mutants.{module}")
        kept[module] = at
    local = LocalRun(
        READ.integer(found["minutes"], f"{where}.minutes", minimum=1),
        READ.number(found["seconds"], f"{where}.seconds"),
        READ.integer(found["workers"], f"{where}.workers", minimum=1),
        mutants,
        read_failed(found["failed_suites"], f"{where}.failed_suites"),
        READ.array(found["unmeasured_suites"], f"{where}.unmeasured_suites", READ.string),
        outcomes,
        READ.boolean(found.get("ended", True), f"{where}.ended"),
        kept,
        READ.integer(found.get("runs", 1), f"{where}.runs", minimum=1),
        "" if found.get("head", "") == "" else READ.hex_digest(found["head"], f"{where}.head", 40, 64),
    )
    refuse_unjudged_suites(
        where,
        "local run",
        local.outcomes,
        local.failed_suites,
        local.unmeasured_suites,
        {module: {mutants[module].index(place) for place in at} for module, at in kept.items()},
    )
    return local


def pull_request_head(root: Path, git: GitClient) -> str:
    """The pull request's head HEAD merges: its second parent when it has exactly two, as the merge of a pull request's
    head into its base that a pull request's run checks out does, and empty otherwise, as for a commit on a branch."""
    commits = output_line(git.output(["rev-list", "--parents", "--max-count=1", "HEAD"], directory=root)).split()
    return commits[2] if len(commits) == 3 else ""


def tested_line(selected: Selected) -> str:
    """The paragraph that names the commit a run tested, after its summary: the pull request's head and the merge the
    run checked out, so a reader can tell a later push from it, or the commit alone; none without a recorded commit."""
    if not selected.head:
        return ""
    if not selected.pull_head:
        return f"\n**Tested:** `{selected.head}`.\n"
    return (
        f"\n**Tested:** the pull request's head `{selected.pull_head}`, merged into `{selected.base}` as "
        f"`{selected.head}`; a later push to the pull request is not judged here.\n"
    )


def reaching_suites(root: Path, modules: Sequence[str]) -> list[str]:
    """The Python suites that reach the modules, as `job_selection.reached_suites` selects them for --changed, each by
    its path from the root, but for the suites that read the whole tree without executing it, which no mutant can
    change, so a later change that only they read carries the verdict; the Bash and PowerShell suites run no Python
    module."""
    return [
        suite.relative_to(root).as_posix()
        for suite in reached_suites(root, list(modules), whole_tree=False)
        if suite.suffix.casefold() == ".py"
    ]


def reach_cost(leg: str, seconds: float) -> float:
    """What one run of a suite, or of one shard of it, recorded at `seconds` is expected to cost a leg's reach."""
    return REACH_START_SECONDS + REACH_SLOWDOWN[leg] * seconds


def validation_shards(root: Path, suite: str) -> int:
    """How many shards Validation runs a suite of a checkout in."""
    return shard_count(root / suite, RECORDED_TEST_SECONDS.get(suite, {}))


def dealt_reach(
    leg: str, suites: Sequence[str], seconds: Mapping[str, float], shards_of: Callable[[str], int]
) -> tuple[tuple[tuple[str, ...], ...], tuple[str, ...]]:
    """A leg's reaching suites dealt into its reach shards by what reach_cost expects of their recorded `seconds`, a
    suite with none recorded read as MINIMUM_SUITE_SECONDS, each shard's in name order, the heaviest first onto the
    lightest as dealing.deal deals Validation's, and those no shard measures: one shard for each REACH_FILL of what
    REACH_MINUTES of LEG_WORKERS workers hold, at most MAX_REACH_SHARDS, and none when no suite is dealt.

    A suite expected to cost more than REACH_PART_SECONDS is dealt as the shards `shards_of` says Validation runs it
    in, each by the name shard_label gives it, and measured by none when one of them is expected past REACH_MINUTES."""
    limit = REACH_MINUTES * 60
    cost: dict[str, float] = {}
    unmeasurable = []
    for suite in suites:
        recorded = seconds.get(suite, MINIMUM_SUITE_SECONDS)
        count = shards_of(suite) if reach_cost(leg, recorded) > REACH_PART_SECONDS else 1
        each = reach_cost(leg, recorded / count)
        if each > limit:
            unmeasurable.append(suite)
        elif count == 1:
            cost[suite] = each
        else:
            cost.update((shard_label(suite, index, count), each) for index in range(count))
    if not cost:
        return (), tuple(sorted(unmeasurable))
    # Each part weighs at most an hour, less than a shard holds, so no shard is dealt none.
    count = min(MAX_REACH_SHARDS, math.ceil(sum(cost.values()) / (limit * LEG_WORKERS * REACH_FILL)))
    shards = deal(list(cost), count, cost)
    dealt = tuple(tuple(sorted(part for part in cost if shards[part] == index)) for index in range(count))
    return dealt, tuple(sorted(unmeasurable))


@dataclass(frozen=True)
class Result:
    """A run's summary, whether every mutant ran and every suite's reach was measured, and the line naming the commit
    it tested, which follows the summary but is kept out of the verdict a later run carries, since that run tests its
    own commit."""

    text: str
    finished: bool = True
    tested: str = ""


@dataclass
class Gate:
    """One run's settings and the runners it calls, which a test replaces."""

    root: Path
    base: str
    minutes: int
    workers: int
    git: GitClient
    generate: Generator = mutmut_mutants
    reach: ReachRunner = coverage_reach
    run: SuiteRunner = run_suite
    clock: Clock = time.monotonic
    measure: Callable[[ReachRunner], str | None] = measurement_problem
    recorded: Callable[[], Mapping[str, Mapping[str, float]]] = recorded_job_seconds

    def select(self, tree: Path, modules: Sequence[str]) -> dict[str, Selection]:
        """Each module's count of changed lines, the mutants of those lines, the sanction tables holding one, each with
        the policy that reads it, and its own checks holding one; a changed table no policy reads stops the run."""
        policies = policy_tables(tree)
        selected = {}
        for module in modules:
            diff = self.git.output(
                [
                    "diff",
                    "-U0",
                    "--no-color",
                    "--no-ext-diff",
                    "--no-textconv",
                    "--end-of-options",
                    f"{self.base}...HEAD",
                    "--",
                    module,
                ],
                directory=self.root,
            )
            lines = frozenset(changed_lines(diff))
            source = (tree / module).read_bytes().decode("utf-8")
            parsed = python_reader.parse(source)
            tables = changed_tables(parsed, lines)
            problem = unread_tables(module, tables, policies)
            if problem:
                raise RuntimeError(problem)
            others = other_sources(tree, module)
            checks = {name: body for name, body in own_checks(module, parsed, others).items() if lines & set(body)}
            mutated = lines.difference(*checks.values())
            selected[module] = (
                len(lines),
                module_mutants(
                    module, source, mutated, self.generate, functools.cache(functools.partial(named_in, others))
                ),
                tuple((name, policies[name]) for name in tables),
                tuple(checks),
            )
        return selected

    def version(self) -> str:
        """The mutmut release that makes the mutants, or what stands in for it in a test."""
        return importlib.metadata.version("mutmut") if self.generate is mutmut_mutants else "(a test's generator)"

    def choose(self, tree: Path, modules: Sequence[str]) -> Selected:
        """Each changed module's selection, as `select` makes it, marked when the Windows leg runs it too."""
        selected = self.select(tree, modules)
        chosen = []
        for module, (lines, mutants, tables, checks) in selected.items():
            text = (tree / module).read_bytes()
            windows = runs_on_windows(module, text.decode("utf-8"))
            digest = hashlib.sha256(text).hexdigest()
            chosen.append(SelectedModule(module, lines, tuple(mutants), tables, windows, digest, checks))
        mutated = [entry.module for entry in chosen if entry.mutants]
        suites = tuple(reaching_suites(self.root, mutated)) if mutated else ()
        made = Selected(self.base, self.version(), tuple(chosen), suites=suites)
        seconds = self.recorded()
        reach: dict[str, tuple[tuple[str, ...], ...]] = {}
        unmeasurable: dict[str, tuple[str, ...]] = {}
        for leg in LEGS:
            modules = [entry.module for entry in leg_modules(leg, made)]
            if modules:
                # The Linux leg runs every module with a mutant, whose reaching suites are the selection's.
                reaching = suites if modules == mutated else tuple(reaching_suites(self.root, modules))
                reach[leg], unmeasurable[leg] = dealt_reach(
                    leg, reaching, seconds.get(leg, {}), functools.partial(validation_shards, self.root)
                )
        return replace(made, reach=reach, unmeasurable=unmeasurable)

    def mutate(self, trees: Sequence[Path], modules: Sequence[str], started: float) -> Report:
        """Select the mutants of the changed lines, then run every module's mutants as one leg, this platform's."""
        selected = self.choose(trees[0], modules)
        # The whole run in one process runs on this machine, so its timeouts confirm themselves, as a local run's do.
        ran = self.run_leg(platform_support.PLATFORM_NAME, trees, selected.modules, started)
        return joined(selected, [replace(ran, confirms=True)])

    def run_leg(
        self,
        name: str,
        trees: Sequence[Path],
        modules: Sequence[SelectedModule],
        started: float,
        progress: Callable[[LegRun], None] | None = None,
        recorded: ReachRun | None = None,
    ) -> LegRun:
        """Measure the reach of the suites that reach a module with a mutant, then test the mutants from one queue
        until the cap, handing `progress` the run so far once the measurement canary passes, before the reach pass,
        after it, and after each mutant, every mutant not yet reached counted as not run, so a leg stopped before its
        end leaves what it reached, and one the canary refused, which ran nothing, leaves no record."""
        deadline = run_deadline(started, self.minutes)
        workers = Workers(trees, self.clock)
        mutated = [chosen.module for chosen in modules if chosen.mutants]
        # Each mutant is rebuilt from its module's text in the worktrees, so a text that is not the one the mutants
        # were made from stops the leg before any suite runs, and before it leaves a record.
        problem = next(filter(None, (module_problem(trees[0], chosen) for chosen in modules if chosen.mutants)), None)
        if problem:
            raise RuntimeError(problem)
        order = queue_order(chosen.mutants for chosen in modules)
        reach: dict[str, Reach] = {}
        failed: dict[str, str] = {}
        unmeasured: list[str] = []
        needed: dict[str, float] = {}
        available = 0.0
        reached: dict[int, Outcome] = {}
        # Outcomes arrive from every worker's thread; the lock keeps each record whole and each later than the last.
        lock = threading.Lock()

        def hand_on(index: int | None = None, outcome: Outcome | None = None) -> None:
            if progress is None:
                return
            with lock:
                if index is not None and outcome is not None:
                    reached[index] = outcome
                progress(
                    LegRun(
                        name,
                        self.minutes,
                        self.clock() - started,
                        len(trees),
                        placed_outcomes(order, reached, mutated),
                        failed,
                        unmeasured,
                        needed,
                        available,
                    )
                )

        if recorded is not None:
            # The reach steps measured the leg's reach, so the mutants take the whole cap.
            reach, failed, unmeasured = recorded.reach, recorded.failed_suites, recorded.unmeasured_suites
        elif mutated:
            problem = self.measure(self.reach)
            if problem:
                raise RuntimeError(problem)
        # The first record waits for the measurement canary, so a run it refuses, which ran nothing, leaves none.
        hand_on()
        if mutated and recorded is None:
            suites = reaching_suites(self.root, mutated)
            reach, failed, unmeasured = measure_reach(
                workers, suites, mutated, reach_deadline(started, deadline), self.reach
            )
        needed = {
            chosen.module: sum(estimated_seconds(mutant, reach) for mutant in chosen.mutants)
            for chosen in modules
            if chosen.mutants
        }
        available = left_worker_seconds(deadline, self.clock(), len(trees))
        too_large = too_large_line(LegRun(name, self.minutes, 0.0, len(trees), {}, {}, [], needed, available))
        if too_large:
            # A workflow command, which puts the estimate on the run's annotations while the mutants still run.
            print(f"::warning title=Mutation gate too large::{too_large}", flush=True)
        hand_on()
        outcomes = try_mutants(workers, order, reach, deadline, self.run, hand_on)
        found = placed_outcomes(order, dict(enumerate(outcomes)), mutated)
        seconds = self.clock() - started
        return LegRun(name, self.minutes, seconds, len(trees), found, failed, unmeasured, needed, available)

    def selection(self) -> Selected:
        """The select step: the mutants of the changed lines of each changed module, made in the checkout itself, none
        when no module changed."""
        modules = changed_modules(self.root, self.base, self.git)
        if not modules:
            return Selected(self.base, self.version(), ())
        problem = generator_problem(self.generate)
        if problem:
            raise RuntimeError(problem)
        head = output_line(self.git.output(["rev-parse", "HEAD"], directory=self.root))
        return replace(self.choose(self.root, modules), head=head, pull_head=pull_request_head(self.root, self.git))

    def leg(
        self,
        selected: Selected,
        shard: int = 0,
        record: Callable[[LegRun], None] | None = None,
        reach: ReachRun | None = None,
    ) -> LegRun:
        """The leg step: this platform's leg of the mutants the select step made, or the share of them that shard
        `shard`, from 1, runs when it names one, as the selection's deal deals them, run in worktrees of HEAD, which
        must be the commit the select step's checkout held, as every job of the workflow checks out the same one. On
        `reach`, the leg's reach as its reach steps recorded it, the mutants take the whole cap and nothing is
        measured; without it, the leg measures its own reach first. Once the measurement canary passes, or at once on
        `reach`, `record` is handed the run so far, marked as stopped before its end, before the reach pass, after it,
        and after each mutant, so a step stopped before its end leaves what it reached for its caller to have
        written."""
        name = platform_support.PLATFORM_NAME
        count = leg_shards(name, selected)
        if shard > count:
            raise RuntimeError(f"the selection deals the {name} leg into {count} shards, so it has no shard {shard}")
        modules = shard_modules(name, selected, shard) if shard else leg_modules(name, selected)
        shards = count if shard else 1
        started = self.clock()
        if not modules:
            return LegRun(name, self.minutes, 0.0, 0, {}, {}, [])
        self.require_head(selected, "this leg's suites would judge them at another commit")
        with (
            scratch_folder("mutation-gate-") as temporary,
            worktrees(self.root, self.workers, Path(temporary), self.git) as trees,
        ):
            ran = self.run_leg(
                name,
                trees,
                modules,
                started,
                None
                if record is None
                else lambda run: record(replace(run, shard=shard, shards=shards, stopped=(shard,))),
                reach,
            )
        return replace(ran, shard=shard, shards=shards)

    def require_head(self, selected: Selected, consequence: str) -> None:
        """Stop a step whose HEAD is not the commit the select step made the mutants at, saying the `consequence`."""
        if not selected.head:
            raise RuntimeError(f"{MUTANTS_FILE} records no commit the select step made its mutants at")
        head = output_line(self.git.output(["rev-parse", "HEAD"], directory=self.root))
        if head != selected.head:
            raise RuntimeError(
                f"HEAD is {head}, not {selected.head}, the commit the select step made the mutants at, so {consequence}"
            )

    def reach_step(self, selected: Selected, shard: int, record: Callable[[ReachRun], None] | None = None) -> ReachRun:
        """The reach step: the unmutated reach of the suites the select step dealt reach shard `shard`, from 1, of this
        platform's leg, measured in worktrees of HEAD, which must be the commit the select step's checkout held, for
        REACH_MINUTES from the step's start. Once the measurement canary passes, `record` is handed the run so far,
        marked as stopped before its end, before the first suite and after each, so a step stopped before its end
        leaves what it measured for its caller to have written."""
        name = platform_support.PLATFORM_NAME
        suites = reach_shard_suites(name, selected, shard)
        self.require_head(selected, "this shard's suites would measure their reach at another commit")
        count = len(selected.reach[name])
        modules = [chosen.module for chosen in leg_modules(name, selected)]
        started = self.clock()
        problem = self.measure(self.reach)
        if problem:
            raise RuntimeError(problem)
        measured: dict[str, Reach] = {}
        failed: dict[str, str] = {}
        unmeasured: list[str] = []
        # Suites end on every worker's thread; the lock keeps each record whole and each later than the last.
        lock = threading.Lock()

        def hand_on(suite: str | None = None, result: Reach | str | None = None) -> None:
            if record is None:
                return
            with lock:
                if isinstance(result, Reach) and suite:
                    measured[suite] = result
                elif isinstance(result, str) and suite:
                    failed[suite] = result
                elif suite:
                    unmeasured.append(suite)
                record(
                    ReachRun(name, shard, count, selected.head, dict(measured), dict(failed), list(unmeasured), False)
                )

        hand_on()
        with (
            scratch_folder("mutation-gate-") as temporary,
            worktrees(self.root, self.workers, Path(temporary), self.git) as trees,
        ):
            reach, failures, left = measure_reach(
                Workers(trees, self.clock), suites, modules, started + REACH_MINUTES * 60, self.reach, hand_on
            )
        return ReachRun(name, shard, count, selected.head, reach, failures, left)

    def report(self) -> Result:
        """The summary of one run, one line when no module changed, else every module's mutants tested, and whether
        the cap let it finish."""
        modules = changed_modules(self.root, self.base, self.git)
        if not modules:
            return Result(no_module_line(self.base))
        problem = generator_problem(self.generate)
        if problem:
            raise RuntimeError(problem)
        started = self.clock()
        with (
            scratch_folder("mutation-gate-") as temporary,
            worktrees(self.root, self.workers, Path(temporary), self.git) as trees,
        ):
            report = self.mutate(trees, modules, started)
        return Result(summary(report), unfinished_line(report) is None)

    def carry(self, selected: Selected, path: Path) -> Carried | None:
        """The earlier verdict at `path` when carry_problem finds nothing against carrying it, saying in the log
        which run it came from, or why the mutants run instead; a missing or unreadable verdict carries nothing."""
        if not file_presence.is_present(path):
            print("No earlier finished verdict of this pull request was found, so the mutants run", flush=True)
            return None
        try:
            verdict = read_verdict(path)
        except RecordError as error:
            # This run is the one an older record's step asks for, so it prints the fault without the step.
            fault = error.fault if isinstance(error, OlderRecordError) else error
            print(f"The earlier verdict cannot be read, so the mutants run: {fault}", flush=True)
            return None
        problem = carry_problem(verdict, selected, tree_files(self.root, self.git), self.root)
        if problem:
            print(f"The mutants run, rather than carry {verdict.run}'s verdict, since {problem}", flush=True)
            return None
        print(f"Carried forward the verdict of {verdict.run}, which judged these mutants", flush=True)
        return Carried(verdict.run, verdict.selected.head, verdict.summary)

    def unrun(self, folder: Path, record: Callable[[LocalRun], None] | None = None) -> LegRun:
        """The unrun step: this platform's leg of a CI run, as `folder` holds the run's selection and every leg's
        outcomes, completed by running here each mutant `unjudged` finds the leg left without a verdict, in worktrees
        of HEAD, which must be the commit the run tested, as must each module's text be the one the mutants were made
        from. The leg's own outcomes stay as it wrote them, and the local run's are kept beside them, which the report
        reads in place of the leg's at the places it ran, so a mutant this run leaves untested is still not run. Once
        the measurement canary passes, `record` is handed the local run so far, marked as not ended, before the reach
        pass, after it, and after each mutant, so a run stopped before its end leaves what it reached for its caller to
        have written, and one the canary refused leaves nothing for a later run to stop at.

        A local run beside the leg's record that stopped before its end is resumed, as resumable_places selects what it
        left and resumed_run joins the two runs, and one that ended stops the step."""
        selected, legs = read_run(folder)
        name = platform_support.PLATFORM_NAME
        leg = next((found for found in legs if found.name == name), None)
        if leg is None:
            others = ", ".join(found.name for found in legs) or "no leg"
            raise RuntimeError(f"the {name} leg ran no mutant of this run, so none is left to run here: {others} did")
        earlier = leg.local
        if earlier is not None and earlier.ended:
            raise RuntimeError(
                f"{local_name(name)} already completes the {name} leg: remove it to run the leg's mutants anew"
            )
        if earlier is not None and not earlier.head:
            raise RuntimeError(
                f"{local_name(name)} holds a local run of the {name} leg that stopped before its end and names no "
                "commit it ran at, so it cannot be resumed: remove it to run the leg's mutants anew"
            )
        if not selected.head:
            raise RuntimeError(f"{MUTANTS_FILE} records no commit the run tested, so its suites cannot be matched")
        head = output_line(self.git.output(["rev-parse", "HEAD"], directory=self.root))
        if head != selected.head:
            raise RuntimeError(
                f"HEAD is {head}, not {selected.head}, the commit the run tested, whose suites judged its other "
                f"mutants: check that commit out, fetching it with `git fetch origin {selected.head}` if this clone "
                "lacks it, and run the step there"
            )
        places = resumable_places(earlier) if earlier else unjudged(joined(selected, legs), leg)
        modules = []
        for chosen in leg_modules(name, selected):
            if chosen.module not in places:
                continue
            mutants = tuple(chosen.mutants[place] for place in places[chosen.module])
            modules.append(replace(chosen, mutants=mutants))
        left = f"{sum(map(len, places.values()))} mutants of the {name} leg are left without a verdict"
        print(
            left + (f", by the local run in {local_name(name)}, which this run resumes" if earlier else ""), flush=True
        )
        if not modules:
            return leg if earlier is None else replace(leg, local=replace(earlier, ended=True))

        def local(run: LegRun, ended: bool) -> LocalRun:
            ran = self.local_run(run, places, selected.head, ended)
            return ran if earlier is None else resumed_run(earlier, ran)

        started = self.clock()
        with (
            scratch_folder("mutation-gate-") as temporary,
            worktrees(self.root, self.workers, Path(temporary), self.git) as trees,
        ):
            ran = self.run_leg(
                name,
                trees,
                modules,
                started,
                None if record is None else lambda run: record(local(run, False)),
            )
        return replace(leg, local=local(ran, True))

    def local_run(self, ran: LegRun, places: dict[str, list[int]], head: str, ended: bool) -> LocalRun:
        """The local run of a leg's mutants at `places` from the leg run that ran them at the commit `head`, under this
        gate's cap."""
        return LocalRun(
            self.minutes,
            ran.seconds,
            ran.workers,
            places,
            ran.failed_suites,
            ran.unmeasured_suites,
            ran.outcomes,
            ended,
            head=head,
        )


def unjudged(report: Report, leg: LegRun) -> dict[str, list[int]]:
    """The places of each module's mutants a leg left without a verdict that running them again on its platform could
    give: each no leg killed or confirmed outlasting whose outcome on the leg left_without_verdict names, a CI timeout
    among them, which the report reads as UNCONFIRMED."""
    statuses = {UNCONFIRMED if status == TIMED_OUT else status for status in left_without_verdict(leg)}
    found = {}
    for module in report.modules:
        places = [
            place
            for place, (outcome, judged) in enumerate(zip(module.legs.get(leg.name, ()), module.outcomes, strict=False))
            if outcome.status in statuses and judged.status not in (KILLED, TIMED_OUT)
        ]
        if places:
            found[module.module] = places
    return found


def resumable_places(local: LocalRun) -> dict[str, list[int]]:
    """The places of each module's mutants a run resuming `local`, which stopped before its end, runs again: each it
    left without a verdict, not run or errored, and, while it listed a suite as failed unmutated or left its reach
    unmeasured, each it left surviving or unreached, which that suite might have killed. Every other outcome it reached
    stands: a kill or a timeout, or a survivor or an unreached mutant every reaching suite judged."""
    statuses = {
        NOT_RUN,
        ERRORED,
        *((SURVIVED, NOT_REACHED) if local.unmeasured_suites or local.failed_suites else ()),
    }
    found = {}
    for module, places in local.mutants.items():
        again = [
            place for place, outcome in zip(places, local.outcomes[module], strict=True) if outcome.status in statuses
        ]
        if again:
            found[module] = again
    return found


def resumed_run(earlier: LocalRun, ran: LocalRun) -> LocalRun:
    """The local run of a leg's mutants that `ran`, resuming `earlier`, makes with it: `earlier`'s places, each with
    the resumed run's outcome where it ran it and `earlier`'s, kept, elsewhere; both runs' caps, seconds, and runs
    summed and the most workers either used; the resumed run's unmeasured suites, since each outcome they might change,
    a survivor or an unreached mutant, is its own, as resumable_places runs again those of a run that left one; the
    suites either lists as failed unmutated, the resumed run's reason first, but those the resumed run judged a mutant
    with, which no kept outcome they might change is left beside, since resumable_places runs again every survivor and
    unreached mutant of a run that listed one; and the resumed run's commit and whether it ended."""
    outcomes: dict[str, list[Outcome]] = {}
    kept: dict[str, list[int]] = {}
    for module, places in earlier.mutants.items():
        again = dict(zip(ran.mutants.get(module, ()), ran.outcomes.get(module, ()), strict=True))
        outcomes[module] = [
            again.get(place, outcome) for place, outcome in zip(places, earlier.outcomes[module], strict=True)
        ]
        if left := [place for place in places if place not in again]:
            kept[module] = left
    judged = {suite for found in ran.outcomes.values() for outcome in found for suite in outcome.suites}
    failed = {suite: reason for suite, reason in earlier.failed_suites.items() if suite not in judged}
    return LocalRun(
        earlier.minutes + ran.minutes,
        earlier.seconds + ran.seconds,
        max(earlier.workers, ran.workers),
        dict(earlier.mutants),
        {**failed, **ran.failed_suites},
        list(ran.unmeasured_suites),
        outcomes,
        ran.ended,
        kept,
        earlier.runs + ran.runs,
        ran.head,
    )


def is_run_file(name: str) -> bool:
    """Whether a file name is one a step of a run writes that the join reads: the selection, the deal, a leg's or a
    shard's outcomes, or a local run's."""
    return name in (MUTANTS_FILE, DEAL_FILE) or (name.endswith(".json") and name.startswith(("outcomes-", "local-")))


def run_files(folder: Path) -> dict[str, Path]:
    """The files a run's steps wrote, by name, in `folder` or in a folder directly inside it whose name is no run
    file's, as `gh run download` puts each artifact in a folder of its own, named after the artifact; a name found
    twice stops it, since either could be the run's. Something of another kind under a run file's name, or one a stat
    cannot examine, stops it too, named as file_presence.refusal_reason words it, so it never reads as a file the job
    never wrote; a link to nothing is nothing there."""
    found: dict[str, Path] = {}
    places = (
        [
            folder,
            *sorted(
                (
                    path
                    for path in folder.iterdir()
                    if not is_run_file(path.name) and file_presence.is_directory(path, other_is_absent=True)
                ),
                key=path_order,
            ),
        ]
        if file_presence.is_directory(folder)
        else []
    )
    for place in places:
        for path in sorted(place.iterdir(), key=path_order):
            if not is_run_file(path.name):
                continue
            reason = file_presence.refusal_reason(path)
            if reason == file_presence.MISSING:
                continue
            if reason is not None:
                raise RuntimeError(f"{path} {reason}, so it is no record the run wrote")
            if path.name in found:
                raise RuntimeError(f"{folder} holds {path.name} twice, at {found[path.name]} and {path}")
            found[path.name] = path
    return found


def read_leg_files(files: Mapping[str, Path], selected: Selected, name: str) -> LegRun:
    """A needed leg's run: its whole record when the leg ran in one job, else each of its shards' records joined, every
    shard the selection deals named and no other, a shard whose step left no record read as stopped before its first,
    its mutants not run, as a runner's shutdown leaves one, since it runs no later step, and a leg with no deal and no
    record read as one such shard, as a deal job that stopped leaves every leg unrun; a whole record beside a shard's,
    a shard's record the selection does not deal, or a shard's record without the deal stops it, since a mutant would
    then have two verdicts, or none of its own."""
    prefix = shard_name(name, 0).removesuffix("0.json")
    shards = sorted(found for found in files if found.startswith(prefix))
    whole = files.get(outcomes_name(name))
    if whole and shards:
        raise RecordError(
            f"{whole.name} holds the whole {name} leg's run beside its shards' {listed_names(shards, line=str)}"
        )
    if whole:
        return read_leg(whole, selected, name)
    if name not in selected.dealt and shards:
        raise RecordError(f"the deal job wrote no {DEAL_FILE}, so the {name} leg's shards have no deal: read its log")
    dealt = [shard_name(name, shard) for shard in range(1, leg_shards(name, selected) + 1)]
    stray = sorted(set(shards) - set(dealt))
    if stray:
        raise RecordError(
            f"{listed_names(stray, line=str)} names a shard of the {name} leg its selection does not deal"
        )
    runs = [
        read_leg(files[found], selected, name, shard) if found in files else unwritten_shard(name, selected, shard)
        for shard, found in enumerate(dealt, start=1)
    ]
    return joined_shards(name, selected, runs)


def read_run(folder: Path) -> tuple[Selected, list[LegRun]]:
    """The select step's mutants, each needed leg's outcomes, as read_leg_files reads them, in `folder` or the folders
    directly inside it, and the local run that completed a leg, if one did. A missing file, the selection's or a
    leg's that had mutants to run, stops it, since that leg's mutants then have no verdict, and so does a leg's file
    that read_leg refuses, such as one naming another leg or leaving out a module, and a local run's of a leg that ran
    no mutant, or of another commit than the selection's, whose outcomes this run's suites did not judge."""
    files = run_files(folder)
    if MUTANTS_FILE not in files:
        raise RuntimeError(f"the select job wrote no {MUTANTS_FILE}, so no leg ran: read that job's log")
    selected = read_selection(files[MUTANTS_FILE])
    if DEAL_FILE in files:
        selected = replace(selected, dealt=read_deal(files[DEAL_FILE], selected))
    legs = []
    needed = needed_legs(selected)
    for name in needed:
        leg = read_leg_files(files, selected, name)
        local = files.get(local_name(name))
        if local:
            leg.local = read_local(read_record(local), local.name, leg)
            if leg.local.head and leg.local.head != selected.head:
                raise RecordError(
                    f"{local.name} holds a local run at {leg.local.head}, not at {selected.head or 'no commit'}, the "
                    "commit this run tested: remove it to run the leg's mutants anew"
                )
        legs.append(leg)
    stray = sorted(found for found in files if found.startswith("local-") and found not in map(local_name, needed))
    if stray:
        raise RecordError(f"{listed_names(stray, line=str)} holds a local run of a leg that ran no mutant of this run")
    return selected, legs


def join(folder: Path) -> Result:
    """The join step: the summary of the select step's mutants and each leg's outcomes in `folder`, as read_run reads
    them, and whether the run finished, or, for a run that carries an earlier verdict, that verdict's summary under a
    line naming the run it came from."""
    selected, legs = read_run(folder)
    tested = tested_line(selected)
    if selected.carried:
        return Result(carried_line(selected.carried) + "\n" + selected.carried.summary, tested=tested)
    if not selected.modules:
        return Result(no_module_line(selected.base), tested=tested)
    report = joined(selected, legs)
    return Result(summary(report), unfinished_line(report) is None, tested)


def carried_line(carried: Carried) -> str:
    """The line that leads a carried verdict's summary, naming the run that judged the mutants."""
    return (
        f"**Carried forward from {carried.run}:** no mutant ran, since this run makes the same mutants of the same "
        f"module texts as that run judged at `{carried.head}`, and nothing changed since reaches a suite that reaches "
        "them, or the gate. That run's summary follows.\n"
    )


def run_address(environment: Mapping[str, str]) -> str | None:
    """The address of the workflow run, attempt included, from the variables GitHub Actions sets; None outside one."""
    names = ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT")
    server, repository, run, attempt = (environment.get(name, "") for name in names)
    if not all((server, repository, run, attempt)):
        return None
    return f"{server}/{repository}/actions/runs/{run}/attempts/{attempt}"


def save_verdict(gate: Gate, folder: Path, result: Result, environment: Mapping[str, str]) -> None:
    """After a finished join, leave the run's verdict in `folder`'s VERDICT_FOLDER for the next run of the pull request
    to carry, and name its cache key as the step output `verdict`; a run that carried a verdict, made no mutant, ran
    outside GitHub Actions, or whose checkout is not the commit the select step made the mutants at leaves none."""
    selected, _ = read_run(folder)
    address = run_address(environment)
    ref = environment.get("GITHUB_REF", "")
    if not result.finished or selected.carried or not needed_legs(selected) or not address or not ref:
        return
    head = output_line(gate.git.output(["rev-parse", "HEAD"], directory=gate.root))
    if head != selected.head:
        print(f"No verdict is left for the next run: HEAD is {head}, not {selected.head}, which the run tested")
        return
    verdict = Verdict(address, selected, tree_files(gate.root, gate.git), result.text)
    json_writer.write(folder / VERDICT_FOLDER / VERDICT_FILE, verdict_record(verdict))
    key = f"mutation-verdict-{ref}-{environment['GITHUB_RUN_ID']}-{environment['GITHUB_RUN_ATTEMPT']}"
    append_step_outputs(environment, {"verdict": key})


def append_step_outputs(environment: Mapping[str, str], outputs: Mapping[str, str]) -> None:
    """Write each output to the file GITHUB_OUTPUT names, where a later job's condition reads it."""
    path = environment.get("GITHUB_OUTPUT")
    if path:
        with Path(path).open("a", encoding="utf-8") as output:
            output.write("".join(f"{name}={value}\n" for name, value in outputs.items()))


def merge_train(environment: Mapping[str, str]) -> str:
    """The pull request's head branch when it is a merge train's, a branch of the base repository starting with
    MERGE_TRAIN_BRANCH, read from the event payload GITHUB_EVENT_PATH names, or empty, as it is outside GitHub Actions,
    where no payload is named. Anyone can name a fork's branch like a train, and only a collaborator can push a branch
    to the base repository, so a head in another repository, or in a fork GitHub no longer has, whose repository the
    payload holds as null, is no train. GitHub writes a pull request's payload for every run, its head branch and each
    repository's full name as text, so a payload that cannot be read, or that holds none of them as text, stops the
    select step: it is not the payload of a pull request's run."""
    named = environment.get("GITHUB_EVENT_PATH")
    if not named:
        return ""
    path = Path(named)
    try:
        event = json_reader.read_file(path)
    except (OSError, ValueError) as error:
        raise RecordError(f"the event payload {path.name} cannot be read: {error}") from error
    pull_request = READ.json_object(READ.json_object(event, path.name).get("pull_request"), f"{path.name}.pull_request")
    head = READ.json_object(pull_request.get("head"), f"{path.name}.pull_request.head")
    branch = READ.string(head.get("ref"), f"{path.name}.pull_request.head.ref")
    base = READ.json_object(pull_request.get("base"), f"{path.name}.pull_request.base")
    base_repository = READ.json_object(base.get("repo"), f"{path.name}.pull_request.base.repo")
    base_name = READ.string(base_repository.get("full_name"), f"{path.name}.pull_request.base.repo.full_name")
    if "repo" not in head:
        raise READ.fail(f"{path.name}.pull_request.head.repo", "an object or null", "nothing")
    if head["repo"] is None:
        return ""
    head_repository = READ.json_object(head["repo"], f"{path.name}.pull_request.head.repo")
    head_name = READ.string(head_repository.get("full_name"), f"{path.name}.pull_request.head.repo.full_name")
    return branch if head_name == base_name and branch.startswith(MERGE_TRAIN_BRANCH) else ""


def select_step(gate: Gate, folder: Path, environment: Mapping[str, str]) -> None:
    """Write the selection to `folder`, carrying the earlier verdict `folder`'s VERDICT_FOLDER holds when carry_problem
    finds nothing against it, and, as step outputs, the shards of each leg, as a JSON list of their numbers, empty for
    a leg with no mutant to run; for a merge train, as merge_train names one, an empty selection, no shard, and the
    output `merge_train=true`."""
    train = merge_train(environment)
    if train:
        folder.mkdir(parents=True, exist_ok=True)
        json_writer.write(folder / MUTANTS_FILE, selection_record(Selected(gate.base, gate.version(), ())))
        append_step_outputs(environment, {**{f"{leg.casefold()}_reach": "[]" for leg in LEGS}, "merge_train": "true"})
        print(
            f"{train} is a merge train, whose members each had their own gate and which adds no lines of its own, "
            "so it makes no mutants",
            flush=True,
        )
        return
    selected = gate.selection()
    if needed_legs(selected):
        selected = replace(selected, carried=gate.carry(selected, folder / VERDICT_FOLDER / VERDICT_FILE))
    folder.mkdir(parents=True, exist_ok=True)
    json_writer.write(folder / MUTANTS_FILE, selection_record(selected))
    legs = needed_legs(selected)
    reach = {leg: list(range(1, len(selected.reach.get(leg, ())) + 1)) if leg in legs else [] for leg in LEGS}
    append_step_outputs(
        environment, {f"{leg.casefold()}_reach": f"[{', '.join(map(str, reach[leg]))}]" for leg in LEGS}
    )
    for chosen in selected.modules:
        ran = [leg for leg in legs if chosen in leg_modules(leg, selected)]
        print(f"{chosen.module}: {len(chosen.mutants)} mutants, run on {', '.join(ran) or 'no leg'}", flush=True)
    for leg in legs:
        count = len(reach[leg])
        print(f"The {leg} leg's reach runs in {count} {'shard' if count == 1 else 'shards'}", flush=True)
        for suite in selected.unmeasurable.get(leg, ()):
            print(f"The {leg} leg never measures {suite}, expected past {REACH_MINUTES} minutes", flush=True)


def deal_step(gate: Gate, folder: Path, environment: Mapping[str, str]) -> None:
    """Write the deal of each needed leg's mutants into shards, from the selection and the leg's reach records in
    `folder`, as dealt_mutants deals them under the gate's cap, and, as step outputs, the shards of each leg, as a JSON
    list of their numbers, empty for a leg with no mutant to run; a leg whose mutants need more than MAX_SHARDS shards'
    caps hold puts too_large_line's advice on the run's annotations."""
    selected = read_selection(folder / MUTANTS_FILE)
    dealt: dict[str, tuple[int, dict[str, list[int]]]] = {}
    for leg in needed_legs(selected):
        reach = joined_reach(folder, selected, leg).reach
        dealt[leg] = dealt_mutants(leg, selected, reach, gate.minutes)
        needed = {
            chosen.module: sum(estimated_seconds(mutant, reach) for mutant in chosen.mutants)
            for chosen in leg_modules(leg, selected)
        }
        held = float(MAX_SHARDS * gate.minutes * 60 * LEG_WORKERS)
        too_large = too_large_line(LegRun(leg, gate.minutes, 0.0, LEG_WORKERS, {}, {}, [], needed, held))
        if too_large:
            # A workflow command, which puts the estimate on the run's annotations before any mutant runs.
            print(f"::warning title=Mutation gate too large::{too_large}", flush=True)
    json_writer.write(folder / DEAL_FILE, deal_record(selected, dealt))
    shards = {leg: list(range(1, dealt[leg][0] + 1)) if leg in dealt else [] for leg in LEGS}
    append_step_outputs(environment, {leg.casefold(): f"[{', '.join(map(str, shards[leg]))}]" for leg in LEGS})
    for leg in dealt:
        count = len(shards[leg])
        print(f"The {leg} leg runs in {count} {'shard' if count == 1 else 'shards'}", flush=True)


def parse_arguments(argv: Sequence[str] | None, environment: Mapping[str, str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Mutate a pull request's changed lines and report the survivors.")
    parser.add_argument(
        "--base",
        default=f"origin/{environment.get('GITHUB_BASE_REF') or 'main'}",
        help="the branch the pull request merges into (default: origin/$GITHUB_BASE_REF, or origin/main)",
    )
    parser.add_argument(
        "--minutes",
        type=whole_number.argument(1),
        default=DEFAULT_MINUTES,
        help=f"the cap on a leg (default: {DEFAULT_MINUTES})",
    )
    steps = parser.add_subparsers(dest="step", metavar="step", help="one step of a run split across jobs")
    for name, text in (
        ("select", "make the mutants and write them to the folder"),
        (
            "reach",
            "measure the reach of the suites the select step dealt one reach shard of this platform's leg, and write "
            "it to reach-<leg>-<shard>.json beside them",
        ),
        (
            "deal",
            "deal each leg's mutants into shards by what each costs, from the folder's reach records, and write the "
            "deal to deal.json beside them",
        ),
        ("leg", "run this platform's leg of the folder's mutants and write its outcomes beside them"),
        ("join", "report the folder's mutants and every leg's outcomes"),
        (
            "unrun",
            "run here the mutants this platform's leg of a CI run left without a verdict, from the run's mutants and "
            "outcomes in the folder, at the commit the run tested, write its outcomes to local-<leg>.json beside the "
            "leg's, and report as the join does",
        ),
    ):
        step = steps.add_parser(name, help=text)
        step.add_argument("folder", type=Path, help="the folder the steps hand on")
        if name == "leg":
            step.add_argument(
                "--shard",
                type=whole_number.argument(1),
                default=0,
                help="run only this shard, from 1, of the leg, as the select step deals it (default: the whole leg)",
            )
        if name == "reach":
            step.add_argument(
                "--shard",
                type=whole_number.argument(1),
                required=True,
                help="the reach shard, from 1, of the leg, as the select step deals it",
            )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None, environment: Mapping[str, str] = os.environ) -> int:
    arguments = parse_arguments(argv, environment)
    gate = Gate(REPOSITORY_ROOT, arguments.base, arguments.minutes, worker_count(environment), GitClient())
    if arguments.step == "select":
        select_step(gate, arguments.folder, environment)
        return 0
    if arguments.step == "leg":
        # Every write replaces the file whole, so a step stopped between two leaves the last for its upload.
        name = platform_support.PLATFORM_NAME
        written = arguments.folder / (shard_name(name, arguments.shard) if arguments.shard else outcomes_name(name))
        selected = read_selection(arguments.folder / MUTANTS_FILE)
        reach = None
        if arguments.shard:
            # A shard runs its share of the deal on the reach its leg's reach steps recorded.
            selected = replace(selected, dealt=read_deal(arguments.folder / DEAL_FILE, selected))
            reach = joined_reach(arguments.folder, selected, name)
        leg = gate.leg(selected, arguments.shard, lambda run: json_writer.write(written, leg_record(run)), reach)
        json_writer.write(written, leg_record(leg))
        return 0
    if arguments.step == "deal":
        deal_step(gate, arguments.folder, environment)
        return 0
    if arguments.step == "reach":
        # Every write replaces the file whole, so a step stopped between two leaves the last for its upload.
        written = arguments.folder / reach_name(platform_support.PLATFORM_NAME, arguments.shard)
        run = gate.reach_step(
            read_selection(arguments.folder / MUTANTS_FILE),
            arguments.shard,
            lambda progress: json_writer.write(written, reach_record(progress)),
        )
        json_writer.write(written, reach_record(run))
        return 0
    if arguments.step == "unrun":
        # Every write replaces the file whole, so a run stopped between two leaves the last.
        local = arguments.folder / local_name(platform_support.PLATFORM_NAME)
        completed = gate.unrun(
            arguments.folder, lambda run: json_writer.write(local, local_record(platform_support.PLATFORM_NAME, run))
        )
        if completed.local:
            json_writer.write(local, local_record(completed.name, completed.local))
    result = join(arguments.folder) if arguments.step in ("join", "unrun") else gate.report()
    print(result.text + result.tested, end="", flush=True)
    append_step_summary(environment, result.text + result.tested)
    if arguments.step == "join":
        save_verdict(gate, arguments.folder, result, environment)
    if result.finished:
        return 0
    # A workflow command, which puts the summary's first line on the run's annotations.
    summary = result.text.split("\n", 1)[0]
    print(f"::error title=Mutation gate unfinished::{summary}", flush=True)
    return 1


if __name__ == "__main__":
    run_main(main)
