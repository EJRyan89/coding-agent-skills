"""Which jobs a run selects: every job, or on the documentation path the fence checks and the suites that name or
read a changed file, with --changed the static checks and suites a change reaches, and -k's name patterns; and which of
them one leg of a run split across CI runners takes.
"""

from __future__ import annotations

import ast
import fnmatch
import functools
import math
import re
import unittest
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import json_reader
from dealing import deal
from flat_text import flat_text
from git_client import GitError, nul_fields
from job_pool import COMMAND_TIMEOUT_SECONDS, NEAR_LIMIT_SECONDS, UNSPLIT_SUITE_WEIGHT, Job
from path_containment import posix_within
from python_checks import static_format_check, static_lint_check, type_check_jobs
from python_names import loaded_module
from shell_targets import static_markdown_shell_check, static_powershell_check, static_shell_check
from suite_discovery import (
    FIXTURE_ROOT,
    RECORDED_TEST_SECONDS,
    labelled_shard,
    policy_module_files,
    regression_suites,
    shorter_process_advice,
    suite_jobs,
)
from type_check_roots import DEVELOPMENT_DEPENDENCIES, PYTHON_CHECK_FILES, REPOSITORY_SKILLS
from validation_notes import note_line
from validation_support import REPOSITORY_ROOT, UnreadablePython, parse_python, relative, repository_files
from working_tree_changes import changed_since

from deployer import platform_support
from tools.release_notes import CLIENT, ReleaseNotesError, git_output

POWERSHELL_JOB = "static PowerShell checks (PSScriptAnalyzer on .ps1 files and PowerShell fences)"
MARKDOWN_SHELL_JOB = "static Markdown shell checks (ShellCheck on Bash fences outside skills/ and tests/)"
SHELL_JOB = "static shell checks (bash -n and ShellCheck on skill scripts)"
FORMAT_JOB = "static format check (ruff format --check)"
LINT_JOB = "static lint check (ruff check)"
# The suites that read the whole tree by a walk or a glob, which CHANGE_REACHES adds for a change they read: the review
# routing suite reads every tracked file and each trust-boundary module's imports, the cross-skill suite every
# skill's SKILL.md, agent, skill's metadata, validation policy, and document under docs/ and skills/, the
# outside-review suite each file WHOLE_PARTS in tools/outside_review_runs.py names, for whether it is there, the reader
# and refusal scans the syntax tree of each module under SCANNED_CODE, which tests/malformed_input/reader_scan.py's
# code_files walks and the refusal scan shares, and the change-places scan that of each shipped skill's script module
# under SKILL_SCRIPTS and each module tools/ holds, which tests/malformed_input/change_scan.py walks; the worktrees,
# checkout-trust, and checkout suites read the syntax tree of each module tools/ holds, the first for a command a tool
# starts itself, the second for a deployment into a canary home, and the third for a tool's root argument, and the
# runner's suite imports each module beside the policies to hold the runner's list of them; the runtime-needs suite runs
# audit-skill's tools on every shipped skill,
# which reads every file of the skill and of each skill it depends on, and derives each one's needs from its SKILL.md,
# scripts, and metadata and the agents it names; the source-tree audit suite runs audit-skill's scan and tools on every
# skill this source ships or keeps, each of which reads every file of the skill, its metadata, the agents it names, and
# its runtime prompt samples; the sanction-table suite reads each module the mutation gate mutates under its four
# folders for a *_ALLOWED table and the policies for the tables they read, and the validation-module suite lists the
# programs directly under tests/ and the modules beside the policies; the captured-sample suite lists its fixture
# folder, and every suite and reader table under tests/ for the samples each names; the audit-skill corpus suite lists
# its fixture folder and runs audit-skill's scan on the skills its corpus.json names, as the source-tree audit suite
# does on every skill; the skill-evaluation suite, which starts no model, lists its fixture folder and loads and judges
# each scenario there; the runtime-canary suite, which starts none either, deploys its fixture folder; and the
# reader-output suite runs every recorded reader on its forms through tools/reader_outputs.py and reads its records
# and reproductions, so a change to an ejryan89-skill-core module a reader imports, which the suite's own imports
# reach only through the tool, runs it. The plugin, trigger, runtime-prompt, check, and reader-tool suites read the
# skills' files their rows in CHANGE_REACHES name.
ROUTING_SUITE = ".claude/skills/review-repository/scripts/test_review_repository.py"
CROSS_SKILL_SUITE = "tests/ai-config/test_cross_skill_contracts.py"
OUTSIDE_REVIEW_SUITE = "tests/tools/test_outside_review_runs.py"
READER_SCAN_SUITE = "tests/malformed_input/test_malformed_input.py"
REFUSAL_SCAN_SUITE = "tests/malformed_input/test_write_refusals.py"
CHANGE_SCAN_SUITE = "tests/malformed_input/test_change_places.py"
TOOLS_SCAN_SUITES = (
    "tests/tools/test_worktrees.py",
    "tests/tools/test_checkout_trust.py",
    "tests/tools/test_checkout.py",
)
POLICY_LIST_SUITE = "tests/test_run_validation.py"
RUNTIME_NEEDS_SUITE = "tests/audit-skill/test_audit_skill_runtime_needs.py"
SOURCE_TREE_AUDIT_SUITE = "skills/audit-skill/scripts/test_skill_inventory_source_tree.py"
SANCTION_TABLE_SUITE = "tests/tools/test_mutation_gate_sanctions.py"
VALIDATION_MODULE_SUITE = "tests/tools/test_mutation_gate_validation_modules.py"
CAPTURED_SAMPLE_SUITE = "tests/tools/test_captured_samples.py"
CORPUS_SUITE = "tests/audit-skill/test_audit_skill_corpus.py"
RUNTIME_CANARY_SUITE = "tests/tools/test_runtime_canary.py"
SKILL_EVALUATION_SUITE = "tests/tools/test_skill_evals.py"
READER_OUTPUT_SUITE = "tests/malformed_input/test_reader_output_records.py"
PLUGIN_SUITES = (
    "tests/tools/test_plugin_build.py",
    "tests/tools/test_plugin_canary.py",
    "tests/tools/test_plugin_release.py",
)
TRIGGER_SUITE = "tests/tools/test_trigger_scenarios.py"
LOADED_MODULE_SUITES = ("tests/test_known_failure_issues.py", "tests/test_pull_request_base.py")
RUNTIME_PROMPT_SUITE = "tests/tools/test_runtime_prompts.py"
SCRIPT_NAME_SUITES = ("tests/deployer/test_check.py", "tests/tools/test_reader_outputs.py")
SKILL_SCRIPTS = "skills/*/scripts/*.py"
SCANNED_CODE = (
    "tools/*.py",
    "deployer/*.py",
    SKILL_SCRIPTS,
    ".claude/skills/*/scripts/*.py",
    # The validation programs directly under tests/ and the policies under tests/validation/: a * crosses folders, so
    # this pattern takes every module under tests/ as well.
    "tests/*.py",
)
# The rows that add nothing but those suites leave them out of the mutation gate's reach, and of the reach that decides
# whether a later change keeps its verdict: those rows stand for reading a file as text or a syntax tree, which no
# mutant changes. Where such a suite imports or names a mutated module, or a row adds it beside suites that run the
# changed file, as the check suite beside the toolchain suite, that keeps it there.
# Limit: a fixture the captured-sample, corpus, runtime-canary, skill-evaluation, trigger, or runtime-prompt suite
# reads, or a skill's file the runtime-needs or source-tree audit suite runs audit-skill on, a plugin suite builds a
# plugin from, or the runtime-prompt suite renders a prompt from, is data a suite runs its module on, so a change to it
# can change which of that module's mutants die, yet keeps the verdict, as it did before these rows.
WHOLE_TREE_SUITES = (
    ROUTING_SUITE,
    CROSS_SKILL_SUITE,
    OUTSIDE_REVIEW_SUITE,
    READER_SCAN_SUITE,
    REFUSAL_SCAN_SUITE,
    CHANGE_SCAN_SUITE,
    *TOOLS_SCAN_SUITES,
    POLICY_LIST_SUITE,
    RUNTIME_NEEDS_SUITE,
    SOURCE_TREE_AUDIT_SUITE,
    SANCTION_TABLE_SUITE,
    VALIDATION_MODULE_SUITE,
    CAPTURED_SAMPLE_SUITE,
    CORPUS_SUITE,
    RUNTIME_CANARY_SUITE,
    SKILL_EVALUATION_SUITE,
    *PLUGIN_SUITES,
    TRIGGER_SUITE,
    RUNTIME_PROMPT_SUITE,
    *SCRIPT_NAME_SUITES,
)
# Where one string literal ends and the next begins in a path a suite joins with `/`, on one line or several.
JOINED_LITERALS = re.compile(r"""["']\s*/\s*["']""")
# The folders skills sit in: a change anywhere in a skill reaches the suites in its scripts/.
SKILL_PARENTS = ("skills", REPOSITORY_SKILLS)
# The review pipeline's modules the cross-skill suite reads by a name it builds, reading their source as one text.
REVIEW_PIPELINE_MODULES = tuple(
    f"skills/ejryan89-code-review-core/scripts/{name}.py"
    for name in (
        "review_pipeline",
        "review_run",
        "review_batches",
        "review_snapshot",
        "review_reviewer_setup",
        "review_dispatch",
        "review_reporting",
    )
)
# What a change reaches beyond the suites that name, import, or sit in the skill of a changed file, as pairs of
# changed-path patterns and the suite patterns they add, both fnmatch patterns over repository-relative paths, where *
# crosses folders. A suite pattern is matched against the suites alone, so it names a folder or a suite and never
# restates the suite-name rule. The deployer renders and deploys every shipped skill's files in its rendering suite; it
# reads each skill's metadata, its dependencies, agents, tools, runtime support, and selection, in the rendering suite
# and the bundles-and-dependencies suite; the deployer's suites run deploy.py and every module behind it; and the files
# that set a tool floor are read by the toolchain, upgrade-note, and check suites; and the root conftest.py sets up
# every Python suite, whose git it isolates and whose shards it deals, pyproject.toml holds the options and strict mode
# pytest runs every Python suite under, and the development dependencies pin the pytest that runs every Python suite;
# and a suite that reads the whole tree by a walk or a glob, such as the review routing
# suite, the cross-skill suite, the reader, refusal, and change-places scans, the scans of tools/, the runner's suite
# for the policy modules, the runtime-needs, source-tree audit, sanction-table, and validation-module suites, and the
# captured-sample, corpus, runtime-canary, and skill-evaluation suites, reads a changed file it never names. --changed
# and a documentation-only run add them, so no contributor has to remember them.
CHANGE_REACHES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("skills/*",), ("tests/deployer/test_rendering_locking.py",)),
    (
        ("deploy-meta/*",),
        ("tests/deployer/test_rendering_locking.py", "tests/deployer/test_bundles_dependencies.py"),
    ),
    (("deployer/*", "deploy.py"), ("tests/deployer/*",)),
    (
        (
            "deployer/tools.py",
            "skills/ejryan89-skill-core/scripts/pdf_tool.py",
            "skills/ejryan89-skill-core/scripts/python_floor.py",
            "tests/validation/toolchain.py",
            "requirements/requirements-dev.in",
            "requirements/requirements-dev.txt",
        ),
        (
            "tests/validation/test_toolchain.py",
            "tests/validation/test_upgrade_notes.py",
            "tests/deployer/test_check.py",
        ),
    ),
    (("conftest.py", "pyproject.toml", *DEVELOPMENT_DEPENDENCIES), ("*.py",)),
    # The fault corpus runs every entry point as a program, importing none of them, and so does the floor suite, under
    # an older Python's version.
    (
        ("*.py",),
        ("tests/malformed_input/test_faults*.py", "tests/validation/test_entry_point_floor.py"),
    ),
    # Each of these suites starts a program that runs with continuous integration's token in a process of its own, and
    # pins every module it loads, all of them in these folders.
    (("skills/ejryan89-skill-core/scripts/*.py", "deployer/*.py", "tests/*.py", "tools/*.py"), LOADED_MODULE_SUITES),
    (("*",), (ROUTING_SUITE,)),
    (
        (
            # Every document under docs/ and skills/, each SKILL.md among them, which a * crossing folders takes.
            "docs/*.md",
            "skills/*.md",
            ".claude/skills/*/SKILL.md",
            "agents/*.md",
            "deploy-meta/*.json",
            # What Validation runs, which the suite reads for a model it must never start: the programs directly under
            # tests/ and the policies under tests/validation/, which a * crossing folders both takes.
            "tests/*.py",
            *REVIEW_PIPELINE_MODULES,
        ),
        (CROSS_SKILL_SUITE,),
    ),
    # The outside-review suite looks for each risky file tools/outside_review_runs.py names, all in these folders.
    (("deployer/*.py", SKILL_SCRIPTS), (OUTSIDE_REVIEW_SUITE,)),
    # tools/audit_areas.py loads this script from its file, so no import leads from it to the suites that run it there.
    (
        (".claude/skills/audit-repository/scripts/audit_repository.py",),
        ("tests/tools/test_audit_areas.py", "tests/tools/test_outside_review.py", OUTSIDE_REVIEW_SUITE),
    ),
    (SCANNED_CODE, (READER_SCAN_SUITE, REFUSAL_SCAN_SUITE)),
    ((SKILL_SCRIPTS,), (CHANGE_SCAN_SUITE,)),
    (("tools/*.py",), (*TOOLS_SCAN_SUITES, CHANGE_SCAN_SUITE)),
    (("tests/validation/*.py",), (POLICY_LIST_SUITE,)),
    (("skills/*", "deploy-meta/*.json", "agents/*.md"), (RUNTIME_NEEDS_SUITE,)),
    # The folders the source-tree audit suite globs for skills are the ones skills sit in.
    (
        (*(f"{parent}/*" for parent in SKILL_PARENTS), "deploy-meta/*.json", "agents/*.md", "docs/runtime-prompts/*"),
        (SOURCE_TREE_AUDIT_SUITE, CORPUS_SUITE),
    ),
    (
        ("deployer/*.py", "tools/*.py", "skills/*.py", ".claude/skills/*.py", "tests/*.py"),
        (SANCTION_TABLE_SUITE,),
    ),
    (("tests/*.py",), (VALIDATION_MODULE_SUITE,)),
    # The captured-sample suite reads every suite and reader table under tests/, whose globs tests/*.py holds.
    (("tests/fixtures/captured-output/*", "tests/*.py"), (CAPTURED_SAMPLE_SUITE,)),
    (("tests/fixtures/audit-skill/*",), (CORPUS_SUITE,)),
    (("tests/fixtures/runtime-canary/*",), (RUNTIME_CANARY_SUITE,)),
    (("tests/fixtures/skill-evals/*",), (SKILL_EVALUATION_SUITE,)),
    # The trigger suite holds the committed trigger scenarios to the skills' descriptions, apart from the evaluation
    # suite, one of the longest, so a change to a SKILL.md runs a suite of seconds.
    (("skills/*/SKILL.md", "tests/fixtures/skill-evals/*"), (TRIGGER_SUITE,)),
    # The plugin suites build this source's plugins, each from every file of the skills it holds.
    (("skills/*", "deploy-meta/*.json", "agents/*.md", "source.json", ".claude-plugin/*"), PLUGIN_SUITES),
    # The runtime-prompt suite renders the prompts these skills' scripts write, over the evaluation fixtures.
    (
        (
            "tests/fixtures/skill-evals/*",
            ".claude/skills/audit-repository/*",
            ".claude/skills/review-repository/*",
            "skills/ejryan89-code-review-core/*",
            "skills/review-document/*",
            "skills/review-insights/*",
        ),
        (RUNTIME_PROMPT_SUITE,),
    ),
    # The check suite reads each skill's scripts for the one that lists worktrees, and the reader-tool suite lists them
    # for the ones review-repository's reader-change reviewer reads.
    ((SKILL_SCRIPTS,), SCRIPT_NAME_SUITES),
    (
        ("tests/fixtures/reader-outputs/*", "skills/ejryan89-skill-core/scripts/*.py", "tools/reader_outputs.py"),
        (READER_OUTPUT_SUITE,),
    ),
)
# --pre-push, the run the implement-change repository skill's local_checks.py makes before every push, runs the
# --changed selection when the change is narrow. A change is wide when a changed file sits in one of
# PRE_PUSH_WIDE_PLACES, which most suites import, or when its selection holds more than PRE_PUSH_WIDE_SHARE of the
# recorded seconds of every job: a deployer module's selection measured 65% of them, an ejryan89-skill-core module's
# 53% to 99%, a shipped skill's script 24%, and a documentation change 18%, so the bound falls in the gap between them.
# A wide change runs only the jobs continuous integration most often failed for a change whose author left them to it,
# the static checks of each kind of file changed and the suites that read or run a changed file, on at most
# PRE_PUSH_WORKERS workers, so no session's run takes the whole machine; continuous integration runs the rest.
PRE_PUSH_WIDE_PLACES = ("deployer", "deploy.py", "skills/ejryan89-skill-core")
# The suite patterns CHANGE_REACHES adds that a wide change leaves to continuous integration, each the near-full run the
# wide mode exists to avoid: the deployer's suites, which run a deployer change through the harness, a deployer
# selection measured at 65% of every job's seconds, and every Python suite, which a root conftest.py or a development
# dependency reaches. Every other pattern CHANGE_REACHES adds is kept, since its suites read the changed file as text
# or data or run it as a program, which neither an import nor a name shows, so a row added later is kept too.
PRE_PUSH_LEFT_OUT = ("tests/deployer/*", "*.py")
PRE_PUSH_WIDE_SHARE = 0.4
PRE_PUSH_WORKERS = 4
# What each job and policy check took on CI's runners, by platform and then by name (a suite's path, summed over its
# shards, a static check's label, or a policy check's unittest ID), the median across several completed validate
# runs' logs. A job's cost differs between the platforms by up to an order of magnitude, so each platform's legs are
# dealt, and each run's pool starts its jobs, by that platform's seconds. tools/record_job_seconds.py writes it, and the
# release procedure refreshes it, so the legs are dealt by measured seconds that change only when the file does, never
# by a run's live timings.
JOB_SECONDS = Path(__file__).resolve().with_name("job_seconds.json")
# A leg notes a passing job that ran past both of these against its record, which is then out of date: the legs, and the
# mutation gate's reach pass, are dealt by it. The two leave a slow hosted runner alone: in the runs of main they
# were chosen from, a job recorded at under fifteen seconds took up to five times that, no other job over its record by
# a minute took three times it, and a suite whose tests had begun to run on a platform took seventy times it.
OUTGROWN_FACTOR = 4
OUTGROWN_SECONDS = 60
# A job the table does not name yet, such as a new suite, is dealt and started by its count instead: its typical tests,
# or for an unsplit job UNSPLIT_JOB_COST of them, at TYPICAL_TEST_SECONDS each; a policy check the table does not name,
# such as a new one or one the recorder dropped for rounding to no seconds, counts as one typical test. An unsplit job's
# weight only marks it as one, so dealt at that weight it would fill a leg alone. On a four-core runner the static
# checks took 2 to 10 seconds each, and the Python suites 0.495 seconds a counted test (2026-10-10).
UNSPLIT_JOB_COST = 10
TYPICAL_TEST_SECONDS = 0.5


def markdown_jobs(root: Path) -> list[Job]:
    """The static jobs that read fences in Markdown, which a documentation-only change can reach."""
    return [
        Job(POWERSHELL_JOB, POWERSHELL_JOB, UNSPLIT_SUITE_WEIGHT, functools.partial(static_powershell_check, root)),
        Job(
            MARKDOWN_SHELL_JOB,
            MARKDOWN_SHELL_JOB,
            UNSPLIT_SUITE_WEIGHT,
            functools.partial(static_markdown_shell_check, root),
        ),
    ]


def documentation_jobs(root: Path, paths: list[str], suites: list[Path]) -> list[Job]:
    """What a documentation-only change runs: the fence checks when Markdown changed, the suites naming a file, and the
    suites CHANGE_REACHES adds for one."""
    fences = markdown_jobs(root) if any(path.casefold().endswith(".md") for path in paths) else []
    named, reached = suites_naming(paths, suites), reached_suite_patterns(paths)
    return [*fences, *suite_jobs([suite for suite in suites if suite in named or is_reached(root, suite, reached)])]


def static_jobs() -> list[Job]:
    """The static checks: the shell, fence, format, lint, and type checks."""
    return [
        Job(SHELL_JOB, SHELL_JOB, UNSPLIT_SUITE_WEIGHT, static_shell_check),
        *markdown_jobs(REPOSITORY_ROOT),
        Job(FORMAT_JOB, FORMAT_JOB, UNSPLIT_SUITE_WEIGHT, static_format_check),
        Job(LINT_JOB, LINT_JOB, UNSPLIT_SUITE_WEIGHT, static_lint_check),
        *type_check_jobs(),
    ]


def all_jobs() -> list[Job]:
    return [*static_jobs(), *suite_jobs(regression_suites())]


def changed_static_jobs(paths: list[str], jobs: list[Job], type_checks: set[str]) -> list[Job]:
    """The static checks that read a changed file's kind: the fence checks for Markdown, the PowerShell analyzer for a
    PowerShell script, the shell check for a Bash script, and for Python, its configuration, or the development
    dependencies that pin its checkers, the format and lint
    checks and every type check in type_checks, since a module's callers sit in other type-check roots."""
    suffixes = {PurePosixPath(path).suffix.casefold() for path in paths}
    labels = set()
    if ".md" in suffixes:
        labels |= {POWERSHELL_JOB, MARKDOWN_SHELL_JOB}
    if ".ps1" in suffixes:
        labels.add(POWERSHELL_JOB)
    if suffixes & {".sh", ".bash"}:
        labels.add(SHELL_JOB)
    if ".py" in suffixes or any(path in PYTHON_CHECK_FILES for path in paths):
        labels |= {FORMAT_JOB, LINT_JOB, *type_checks}
    return [job for job in jobs if job.label in labels]


def module_name(path: str) -> str:
    """The name a Python file is imported by: its stem, or its folder's name for a package's __init__.py."""
    pure = PurePosixPath(path)
    return pure.parent.name if pure.name == "__init__.py" else pure.stem


def imported_names(tree: ast.Module) -> set[str]:
    """Every name a module imports by, each part of a dotted name counted, so `from deployer import tools` imports
    deployer and tools; an import_module or __import__ of a string literal counts as an import."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(part for alias in node.names for part in alias.name.split("."))
        elif isinstance(node, ast.ImportFrom):
            names.update((node.module or "").split("."))
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Call) and (loaded := loaded_module(node)) is not None:
            names.update(loaded.split("."))
    return names


def python_imports(root: Path, names: Iterable[str]) -> dict[str, set[str]]:
    """What each Python file outside the fixture trees imports, by its repository-relative name. A file no policy can
    read imports nothing here; the policies that read it report it."""
    imports: dict[str, set[str]] = {}
    for name in names:
        if not name.endswith(".py") or posix_within(name, FIXTURE_ROOT.as_posix(), strict=True):
            continue
        try:
            imports[name] = imported_names(parse_python(root / name))
        except UnreadablePython:
            imports[name] = set()
    return imports


def importers(changed: Iterable[str], imports: Mapping[str, set[str]]) -> set[str]:
    """The changed Python files and every Python file that imports one, directly or through others, matched by module
    name: a name two files share reaches the importers of both, which only runs more."""
    reached = {path for path in changed if path.endswith(".py")}
    frontier = set(reached)
    while frontier:
        names = {module_name(path) for path in frontier}
        frontier = {path for path, imported in imports.items() if path not in reached and imported & names}
        reached |= frontier
    return reached


def skill_scripts_folder(path: str) -> str | None:
    """The scripts folder of the skill a path sits in, or None outside a skill."""
    for parent in SKILL_PARENTS:
        if posix_within(path, parent, strict=True):
            skill, inside, _ = path.removeprefix(f"{parent}/").partition("/")
            return f"{parent}/{skill}/scripts" if inside else None
    return None


def reached_suite_patterns(paths: list[str], *, whole_tree: bool = True) -> set[str]:
    """The suite patterns CHANGE_REACHES adds for the changed paths, its rows that add only WHOLE_TREE_SUITES left out
    unless `whole_tree`."""
    return {
        suite
        for changed, suites in CHANGE_REACHES
        if (whole_tree or not set(suites) <= set(WHOLE_TREE_SUITES))
        and any(fnmatch.fnmatchcase(path, pattern) for path in paths for pattern in changed)
        for suite in suites
    }


def is_reached(root: Path, suite: Path, patterns: Iterable[str]) -> bool:
    label = suite.relative_to(root).as_posix()
    return any(fnmatch.fnmatchcase(label, pattern) for pattern in patterns)


def changed_suites(
    root: Path, paths: list[str], suites: list[Path], files: list[str], *, whole_tree: bool = True
) -> list[Path]:
    """The suites a change reaches: a changed suite; a suite that imports a changed module, directly or through
    others; a suite that names a changed file or one of those importers, by path or by an end of its path no other
    path in files ends with; a suite in the scripts/ of a skill one of them sits in; and the suites CHANGE_REACHES
    adds, as reached_suite_patterns reads it."""
    affected = set(paths) | importers(paths, python_imports(root, files))
    named = suites_naming(sorted(affected), suites, shared_suffixes(files))
    skills = {folder for path in affected if (folder := skill_scripts_folder(path))}
    reached = reached_suite_patterns(paths, whole_tree=whole_tree)
    selected = []
    for suite in suites:
        label = suite.relative_to(root).as_posix()
        if (
            label in affected
            or suite in named
            or any(posix_within(label, folder, strict=True) for folder in skills)
            or is_reached(root, suite, reached)
        ):
            selected.append(suite)
    return selected


def reached_suites(root: Path, paths: list[str], *, whole_tree: bool = True) -> list[Path]:
    """The suites the changed paths reach, as --changed selects them; tools/mutation_gate.py runs those that reach a
    changed module against its mutants, asking with `whole_tree` false, since a whole-tree suite executes none."""
    files = [path.relative_to(root).as_posix() for path in repository_files(root)]
    return changed_suites(root, paths, regression_suites(root), files, whole_tree=whole_tree)


def changed_jobs(root: Path, paths: list[str]) -> list[Job]:
    """What --changed runs beside the policy checks: the static checks and the suites the changed paths reach."""
    type_checks = {job.label for job in type_check_jobs()}
    return [*changed_static_jobs(paths, static_jobs(), type_checks), *suite_jobs(reached_suites(root, paths))]


def selection_seconds(jobs: list[Job], seconds: Mapping[str, float]) -> float:
    """What `jobs` take in all, in seconds, each weighed as leg_cost weighs it."""
    return sum(leg_cost(job, seconds) for job in jobs)


def pre_push_wide_reason(
    paths: list[str], selected: list[Job], every: list[Job], seconds: Mapping[str, float]
) -> str | None:
    """Why a change whose --changed selection is `selected`, of `every` job, is too wide to run whole before a push,
    weighed by `seconds`, or None for a change narrow enough."""
    for path in paths:
        place = next((place for place in PRE_PUSH_WIDE_PLACES if posix_within(path, place)), None)
        if place is not None:
            return f"{path} is in {place}, which most suites reach"
    whole = selection_seconds(every, seconds)
    share = selection_seconds(selected, seconds) / whole if whole else 0.0
    if share > PRE_PUSH_WIDE_SHARE:
        return f"its selection is {share:.0%} of the recorded seconds of every job, over {PRE_PUSH_WIDE_SHARE:.0%}"
    return None


def pre_push_direct_suites(root: Path, paths: list[str], suites: list[Path], files: list[str]) -> list[Path]:
    """The suites that read or run a changed file: a changed suite, one that imports a changed module itself, one in a
    changed module's skill `scripts/` that imports it through other modules of that folder, as `importers` follows them
    over that folder's files alone, one that names a changed file, by path or by an end of its path no other path in
    `files` ends with, and each suite CHANGE_REACHES adds for the change, but for the patterns in PRE_PUSH_LEFT_OUT. A
    suite that reaches a change only through another skill's modules, a module outside a skill, the skill it shares, or
    a PRE_PUSH_LEFT_OUT pattern is left out, and so, a stated limit, is one that runs an importer of a changed module by
    its path without importing it."""
    changed = {module_name(path) for path in paths if path.endswith(".py")}
    labels = {suite: suite.relative_to(root).as_posix() for suite in suites}
    imports = python_imports(root, labels.values())
    named = suites_naming(paths, suites, shared_suffixes(files))
    kept = reached_suite_patterns(paths) - set(PRE_PUSH_LEFT_OUT)
    within_skill: set[str] = set()
    for folder in {folder for path in paths if path.endswith(".py") and (folder := skill_scripts_folder(path))}:
        inside = python_imports(root, [name for name in files if posix_within(name, folder, strict=True)])
        within_skill |= importers([path for path in paths if posix_within(path, folder, strict=True)], inside)
    return [
        suite
        for suite in suites
        if labels[suite] in paths
        or is_reached(root, suite, kept)
        or suite in named
        or imports.get(labels[suite], set()) & changed
        or labels[suite] in within_skill
    ]


def pre_push_jobs(root: Path, paths: list[str]) -> tuple[list[Job], str | None]:
    """What --pre-push runs, and why the change is wide, or None: the --changed selection for a narrow change, and for
    a wide one the static checks of each kind of file changed and pre_push_direct_suites."""
    selected = changed_jobs(root, paths)
    reason = pre_push_wide_reason(paths, selected, all_jobs(), host_job_seconds())
    if reason is None:
        return selected, None
    files = [path.relative_to(root).as_posix() for path in repository_files(root)]
    type_checks = {job.label for job in type_check_jobs()}
    direct = pre_push_direct_suites(root, paths, regression_suites(root), files)
    return [*changed_static_jobs(paths, static_jobs(), type_checks), *suite_jobs(direct)], reason


def change_reach_problems(files: list[str], suites: list[str]) -> list[str]:
    """Report a CHANGE_REACHES pattern that matches no repository file or no regression suite, such as one a rename
    left behind, which would quietly add nothing."""
    problems = []
    for changed, reached in CHANGE_REACHES:
        problems += [
            f"CHANGE_REACHES names {pattern}, which matches no repository file"
            for pattern in changed
            if not any(fnmatch.fnmatchcase(name, pattern) for name in files)
        ]
        problems += [
            f"CHANGE_REACHES adds {pattern}, which matches no regression suite"
            for pattern in reached
            if not any(fnmatch.fnmatchcase(name, pattern) for name in suites)
        ]
    return problems


def changed_paths(root: Path, base: str) -> list[str]:
    """Files changed since the merge base with `base`, plus uncommitted and untracked ones, each as git names it, read
    NUL-separated so a name git would quote is read as itself.

    Renames count as a deletion and an addition, so moving a file out of skills/ is still a change to skills/. An
    untracked AppleDouble sidecar macOS writes on a FAT, exFAT, or SMB volume, or `.DS_Store` Finder writes, is no
    change, as `changed_since` reads them. Raises ReleaseNotesError naming why when git cannot run or cannot tell, or
    a listing is cut short.
    """
    committed = git_output(root, "diff", "-z", "--name-only", "--no-renames", f"{base}...HEAD")
    try:
        paths = {name for name in nul_fields(committed, "git diff") if name}
    except GitError as exc:
        raise ReleaseNotesError(flat_text(str(exc))) from exc
    try:
        paths.update(change.path for change in changed_since(CLIENT, root, "HEAD"))
    except GitError as exc:
        raise ReleaseNotesError(f"listing the working tree's changes failed: {flat_text(str(exc))}") from exc
    return sorted(paths)


def path_ends(path: str) -> list[str]:
    """Each end of a repository path, a run of its last components, from its file name to the whole path."""
    parts = path.split("/")
    return ["/".join(parts[index:]) for index in range(len(parts) - 1, -1, -1)]


def shared_suffixes(files: Iterable[str]) -> frozenset[str]:
    """The ends of a path, as path_ends gives them, that the paths of several of `files` end with."""
    counts = Counter(end for name in files for end in path_ends(name))
    return frozenset(end for end, count in counts.items() if count > 1)


def suites_naming(paths: list[str], suites: list[Path], shared: frozenset[str] = frozenset()) -> list[Path]:
    """The suites whose source names a changed file, by path or by an end of its path, as path_ends gives them, that
    shared does not hold: shared_suffixes holds an end several files' paths have, such as SKILL.md or version.txt,
    which then matches by a longer end alone, such as codex/version.txt for a suite that names a captured sample
    within the folder it reads. A path a suite joins from string literals with `/`, such as
    `ROOT / "skills" / "a" / "SKILL.md"`, is read as the one path they make; a path a suite makes any other way, such
    as with a variable or a glob, names no file here and needs a row in CHANGE_REACHES."""
    names = {end for path in paths for end in path_ends(path) if end == path or end not in shared}
    named = []
    for suite in suites:
        source = JOINED_LITERALS.sub("/", suite.read_text(encoding="utf-8"))
        if any(name in source for name in names):
            named.append(suite)
    return named


def name_patterns(patterns: list[str]) -> list[str]:
    """unittest's -k rule: a pattern without a wildcard matches as a substring."""
    return [pattern if any(character in pattern for character in "*?[") else f"*{pattern}*" for pattern in patterns]


@dataclass(frozen=True)
class JobTable:
    """The table's measured seconds by platform: each job's or policy check's by its name or ID, and the slowest
    shard's of each suite that ran in shards, by its path."""

    seconds: dict[str, dict[str, float]]
    slowest_shards: dict[str, dict[str, float]]


def job_seconds(path: Path = JOB_SECONDS) -> dict[str, dict[str, float]]:
    return job_table(path).seconds


def slowest_shards(path: Path = JOB_SECONDS) -> dict[str, dict[str, float]]:
    return job_table(path).slowest_shards


def job_table(path: Path = JOB_SECONDS) -> JobTable:
    """The table tools/record_job_seconds.py writes: a JSON object of the runs it came from, the seconds, and the
    slowest shards, each of the two an object for each platform the deployer supports, each value a finite number above
    zero. A file that cannot be read, is not UTF-8 JSON, nests past the parser's depth, repeats a key, or holds NaN or
    Infinity is refused by name, as ValueError.

    A table of an earlier shape, which records one run under "run", seconds by job name alone, or no slowest shards, is
    refused rather than read: the release step that writes it rewrites it whole, so a reader of both would only keep
    the old shape alive.
    """
    try:
        table = json_reader.loads(path.read_text(encoding="utf-8"))
    # ValueError covers the decode errors, UnicodeError, an over-long integer, and what json_reader refuses: a repeated
    # key, NaN or Infinity, a number too large for a float, and nesting too deep
    except (OSError, ValueError) as error:
        raise ValueError(f"{path.name} cannot be read as JSON: {error}") from error
    if isinstance(table, dict) and "run" in table and "runs" not in table:
        raise ValueError(
            f'{path.name} records one run under "run"; rerun tools/record_job_seconds.py to record the "runs"'
        )
    if isinstance(table, dict) and set(table) == {"runs", "seconds"}:
        raise ValueError(
            f'{path.name} records no "slowest_shards"; rerun tools/record_job_seconds.py to record each suite\'s'
        )
    if not (
        isinstance(table, dict)
        and set(table) == {"runs", "seconds", "slowest_shards"}
        and isinstance(table["seconds"], dict)
        and isinstance(table["slowest_shards"], dict)
    ):
        raise ValueError(
            f'{path.name} must be an object of "runs", "seconds", and "slowest_shards", the last two objects by '
            "platform"
        )
    runs = table["runs"]
    if not (
        isinstance(runs, list)
        and runs
        and all(isinstance(run, int) and not isinstance(run, bool) and run > 0 for run in runs)
        # Distinct only once each is an integer: a list or an object among them cannot be put in a set.
        and len(set(runs)) == len(runs)
    ):
        raise ValueError(f'{path.name} records "runs" as {runs!r}; they are a list of distinct run IDs, at least one')
    return JobTable(
        platform_seconds(path, table["seconds"], "seconds"),
        platform_seconds(path, table["slowest_shards"], "slowest shards"),
    )


def platform_seconds(path: Path, seconds: dict[str, Any], kind: str) -> dict[str, dict[str, float]]:
    """One of the table's two objects by platform, each of them holding seconds by name."""
    platforms = sorted(platform_support.SUPPORTED_PLATFORMS.values())
    if any(not isinstance(value, dict) for value in seconds.values()):
        raise ValueError(
            f"{path.name} records {kind} by job name alone; rerun tools/record_job_seconds.py to record each "
            f"platform's, under {', '.join(platforms)}"
        )
    if sorted(seconds) != platforms:
        raise ValueError(f"{path.name} records {kind} for {sorted(seconds)}; it records each of {platforms}")
    for platform, jobs in seconds.items():
        for name, value in jobs.items():
            # json_reader refuses a float past the largest one, such as 1e999; the bound keeps the rule whole here.
            if isinstance(value, bool) or not isinstance(value, int | float) or not 0 < value < math.inf:
                raise ValueError(
                    f"{path.name} records {name} on {platform} at {value!r}; a job's seconds are a finite number "
                    "above zero"
                )
    return {platform: {name: float(value) for name, value in jobs.items()} for platform, jobs in seconds.items()}


@functools.cache
def recorded_job_seconds() -> dict[str, dict[str, float]]:
    return job_seconds()


def host_job_seconds() -> dict[str, float]:
    """The recorded seconds of the platform this process runs on, by which its legs are dealt."""
    return recorded_job_seconds()[platform_support.PLATFORM_NAME]


def leg_cost(job: Job, seconds: Mapping[str, float]) -> float:
    """What a job counts for, dealt to a leg or started in the pool, in seconds: its suite's measured seconds, shared
    among the suite's shards when its label names one, or without a measurement its count at TYPICAL_TEST_SECONDS a
    test."""
    if job.name in seconds:
        _, shard = labelled_shard(job.label)
        return seconds[job.name] / (shard[1] if shard else 1)
    return (UNSPLIT_JOB_COST if job.weight == UNSPLIT_SUITE_WEIGHT else job.weight) * TYPICAL_TEST_SECONDS


def flatten(suite: unittest.TestSuite) -> Iterable[unittest.TestCase]:
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flatten(item)
        else:
            yield item


def leg_jobs(jobs: list[Job], index: int, count: int, seconds: Mapping[str, float] | None = None) -> list[Job]:
    """The jobs leg `index` (from 0) of `count` runs, dealt as conftest.py deals a suite's tests: the heaviest first
    onto the leg with the least so far, by label on a tie, each weighed by leg_cost from `seconds` (when None, the
    host platform's table in JOB_SECONDS). The legs run every job exactly once between them, and each leg's share
    depends only on the jobs and the table, never on their order, so legs that select alike deal alike."""
    measured = host_job_seconds() if seconds is None else seconds
    legs = deal([job.label for job in jobs], count, {job.label: leg_cost(job, measured) for job in jobs})
    return [job for job in jobs if legs[job.label] == index]


def start_order(jobs: list[Job]) -> list[Job]:
    """`jobs` in the order the pool starts them: the longest first, each weighed by leg_cost from the host platform's
    table in JOB_SECONDS, so no long job is left to run alone at the end."""
    try:
        seconds = host_job_seconds()
    except ValueError:
        # The order changes no verdict, so a table that cannot be read fails the policy checks that read it, not this.
        seconds = {}
    return sorted(jobs, key=lambda job: -leg_cost(job, seconds))


def leg_policies(
    policies: unittest.TestSuite, index: int, count: int, seconds: Mapping[str, float] | None = None
) -> unittest.TestSuite:
    """The policy checks leg `index` (from 0) of `count` runs, dealt as leg_jobs deals the jobs: the heaviest first
    onto the leg with the least so far, by test ID on a tie, each weighed by its seconds in `seconds` (when None, the
    host platform's table in JOB_SECONDS) under its test ID, or TYPICAL_TEST_SECONDS when it has none. With none
    recorded every check weighs alike, so they go one each to the legs in turn, by test ID. The legs run every check
    exactly once between them. They run beside the pool rather than in it, so they are dealt apart from the jobs."""
    measured = host_job_seconds() if seconds is None else seconds
    checks = list(flatten(policies))
    names = [check.id() for check in checks]
    legs = deal(names, count, {name: measured.get(name, TYPICAL_TEST_SECONDS) for name in names})
    return unittest.TestSuite(check for check in checks if legs[check.id()] == index)


def outgrown_notes(
    took: Mapping[str, float], platform: str = platform_support.PLATFORM_NAME, table: JobTable | None = None
) -> dict[str, list[str]]:
    """A note, by its label, on each job of `took` that ran past both OUTGROWN_FACTOR times its record in `table` (when
    None, JOB_SECONDS) and OUTGROWN_SECONDS over it. One shard is held to its suite's slowest shard or, when none is
    recorded, to its share of the suite's seconds. A job with no record gets no note."""
    table = job_table() if table is None else table
    found: dict[str, list[str]] = {}
    for label, seconds in took.items():
        suite, shard = labelled_shard(label)
        whole = table.seconds.get(platform, {}).get(suite)
        if whole is None:
            continue
        expected, kind = whole, ""
        if shard:
            slowest = table.slowest_shards.get(platform, {}).get(suite)
            expected = whole / shard[1] if slowest is None else slowest
            kind = " for its suite, shared among its shards" if slowest is None else " for its suite's slowest shard"
        if seconds > OUTGROWN_FACTOR * expected and seconds > OUTGROWN_SECONDS + expected:
            found[label] = [
                f"took {seconds:.0f} seconds on {platform}, over {OUTGROWN_FACTOR} times the {expected:.1f} "
                f"{relative(JOB_SECONDS)} records{kind}: once the change that slowed it is on main, run "
                "`python -B tools/record_job_seconds.py` with the IDs of main's runs that hold it"
            ]
    return found


def policy_modules(root: Path = REPOSITORY_ROOT) -> frozenset[str]:
    """The names of the modules whose policy checks the runner runs, from POLICY_MODULES in the runner: the first part
    of each check's ID."""
    return frozenset(path.stem for path in policy_module_files(root)[1:])


def stale_job_seconds_problems(
    seconds: Mapping[str, Mapping[str, float]], names: set[str], modules: frozenset[str] = frozenset()
) -> list[str]:
    """Report a measured entry on any platform that names no job a full run selects, such as a suite since renamed or
    removed, and is not a policy check's ID under one of the policy `modules`, as `<module>.<class>.<check>` is. A
    policy check's ID is held to its module alone: the deal never looks a stale one up, and the next refresh, which
    rewrites the table from main's newest run, drops a renamed check's old ID, where a refusal would fail every leg of
    the pull request that renamed it. No job's name is under a module: a suite's is a path, and a static check's label
    opens with "static "."""
    return [
        f"{JOB_SECONDS.name} records {name} on {platform}, which no validation job or policy check runs; rerun "
        "tools/record_job_seconds.py on a completed main run, or remove the entry"
        for platform, jobs in sorted(seconds.items())
        for name in sorted(set(jobs) - names)
        if name.split(".", 1)[0] not in modules or "." not in name
    ]


def shard_time_problems(
    shards: Mapping[str, int],
    seconds: Mapping[str, Mapping[str, float]],
    slowest: Mapping[str, Mapping[str, float]],
    root: Path = REPOSITORY_ROOT,
    recorded: Mapping[str, Mapping[str, float]] = RECORDED_TEST_SECONDS,
) -> tuple[list[str], list[str]]:
    """Report each suite of `shards`, which gives each suite's shard count, whose slowest process took more than
    NEAR_LIMIT_SECONDS on a platform: its slowest shard, or the whole suite when it runs in one process. Then name
    each suite the table gives no such seconds for, with the platforms it lacks them on, since a sharded suite's
    `seconds` are its shards' total and say nothing of one shard's."""
    problems: list[str] = []
    unmeasured: list[str] = []
    for suite, count in sorted(shards.items()):
        lacking = []
        for platform in sorted(seconds):
            measured = (seconds if count == 1 else slowest).get(platform, {}).get(suite)
            if measured is None:
                lacking.append(platform)
            elif measured > NEAR_LIMIT_SECONDS:
                named = suite if count == 1 else f"{suite}'s slowest shard"
                advice = shorter_process_advice(root / suite, recorded.get(suite, {}))
                problems.append(
                    f"{JOB_SECONDS.name} records {named} at {measured} seconds on {platform}, past "
                    f"{NEAR_LIMIT_SECONDS} of the {COMMAND_TIMEOUT_SECONDS} a job may run, so a slow runner can end "
                    f"it. {advice}. Then remove this entry, which the next record measures again"
                )
        if lacking:
            unmeasured.append(f"{suite} on {', '.join(lacking)}")
    return problems, unmeasured


class JobSelectionPolicies(unittest.TestCase):
    def test_measured_job_seconds_name_jobs_that_run(self) -> None:
        self.assertEqual(
            [], stale_job_seconds_problems(job_seconds(), {job.name for job in all_jobs()}, policy_modules())
        )
        suites = {relative(suite) for suite in regression_suites()}
        self.assertEqual([], stale_job_seconds_problems(slowest_shards(), suites))

    def test_no_suite_s_slowest_shard_nears_the_time_limit(self) -> None:
        shards = Counter(job.name for job in suite_jobs(regression_suites()))
        problems, unmeasured = shard_time_problems(shards, job_seconds(), slowest_shards())
        if unmeasured:
            skipped = "; ".join(unmeasured)
            print(note_line(f"no recorded slowest shard, so not held to the time limit: {skipped}"))
        self.assertEqual([], problems)

    def test_each_change_reach_names_files_and_suites_that_exist(self) -> None:
        files = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in repository_files(REPOSITORY_ROOT)]
        suites = [suite.relative_to(REPOSITORY_ROOT).as_posix() for suite in regression_suites()]
        self.assertEqual([], change_reach_problems(files, suites))
