"""Run, before a push, what continuous integration's Validation check would most likely fail on for the change.

    python -B .claude/skills/implement-change/scripts/local_checks.py --base origin/<branch>
        [--title-file <file>] [--body-file <file>]

It fetches the base and sweeps the repository's text for each statement the change renames or removes, then runs the
validation runner, `tests/run_validation.py`, from the top of the repository:

    pre-push       `--pre-push` against the base, which the runner reads as `origin/<GITHUB_BASE_REF>`. For a narrow
                   change it is the `--changed` selection: the policy checks, the static checks of each kind of file
                   changed (for Python the format, lint, and every type check), and each suite the change reaches
                   whole, the suites `CHANGE_REACHES` in `tests/validation/job_selection.py` adds among them. For a
                   wide one, which the runner names and says why, it is the policy checks, those static checks, and
                   the suites that read or run a changed file, the fault corpus among them for a changed Python file,
                   on capped workers, and continuous integration runs the rest. With
                   --title-file and --body-file, the title and body checks read those files
    windows-types  the type-check jobs that read a Python file changed since the base, committed, uncommitted, or
                   untracked, named as `pull_request.py type-checks` names them, or every type check for a change that
                   reaches them all, with ejryan89-skill-core's `type_check_roots.PLATFORM_VARIABLE` set to win32, so
                   mypy checks the code as Windows' legs do, which a check on macOS or Linux otherwise never does

Both run whatever the other's result, so one run names every failure. Each run writes to this process's standard output
as it goes, between its RUN line and the line of its result, and starts in a process tree of its own, which ends
whatever it started once it is done. Each is given GITHUB_BASE_REF and its own variables, which its RUN line names,
beyond this process's environment as `bounded_process.run_bounded` hands it to every command, with prompts off and git's
repository-selecting variables removed; a rerun in a shell that sets one of those for itself gets it. The runner
selects what runs and decides when a change is wide; this script reads nothing of its selection.

The sweep reads the change since the merge base with the base, committed and uncommitted, as `git diff --merge-base`
gives it, through ejryan89-skill-core's `unified_diff.read_files`, and takes from it each statement
ejryan89-skill-core's `removed_statements.py` names: a deleted or renamed file's old path, a removed public identifier
in more than one part, a long option a script declares, a printed upper-case word, and an `Exit status:` code, each as
that module says, the statements the documentation-drift reviewer's hits are taken from too. It searches, with one `git
grep` for their fixed strings, the tracked text under `docs/`, `agents/`, and `.github/`, the Markdown at the top, every
`SKILL.md` and file under a `references/` folder, and the docstrings of every Python file but a suite, leaving out
SWEEP_LEFT_OUT: the fixtures, which are other repositories, the runtime-prompt samples, which their tool writes again,
and the upgrade notes and evaluation results, which are records. A line the change itself adds is left out. Each line
that still states one is a STATEMENT line for the author to judge, never a failure: the old statement may be history or
another thing's of the same name. A file it cannot read is a FAILED line, never one that states nothing; a Python file
that does not parse gives no hit, since only its docstrings are read.

Every line of its own is one fact:

    BASE <remote>/<branch> <sha>    the base's tip after the fetch, which the changed files are read from
    STATEMENT <file>:<line> <kind> <text> <changed file>
                                    a line that may still state what the change renamed or removed: its kind (path,
                                    identifier, option, word, or exit), the old text, and the changed file it was
                                    removed from, <line> numbered as git numbers it, at LF alone; nothing is
                                    printed when no line does
    UNSWEPT <path> <why>            a changed path the diff reader refuses as one that could name a file outside
                                    the checkout, so the sweep read no statement from it, or a file holding such a
                                    line whose path a line cannot print as it is, so no STATEMENT names it; printed
                                    before the STATEMENT lines
    RUN <name> <command>            a run starting, and its command: every variable the run is given beyond this
                                    process's environment, then the interpreter and its arguments, each word quoted
                                    by `shlex.quote`, so the line run in Bash from the top of the repository starts
                                    the run again with the same words and variables
    SKIPPED <name> <why>            a run not owed: no changed file is one a type check reads
    PASSED <name>                   the run passed
    NOT_PASSED <name> <status>      the run failed with that exit status, or `timeout` when it ran past RUN_SECONDS
    READY                           every run passed
    NOT_READY <count>               how many runs did not pass
    FAILED <reason>                 the script could not finish, such as an interpreter of another minor version than
                                    the Python floor's, or one without one of DEVELOPMENT_TOOLS, each refused before
                                    the base is fetched

Exit status:
  0  every run passed: READY
  1  a run did not pass, NOT_READY, or a last line FAILED <reason>
  2  a usage error, such as a base on a remote other than origin
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main
from python_floor import MINIMUM_PYTHON

import argparse
import ast
import importlib.util
import shlex
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from typing import IO

import versions
from bounded_process import non_interactive_environment, run_bounded
from flat_text import flat_text, prints_as_is, single_line
from git_client import GitClient, GitError
from job_tree import process_tree
from pull_request import (
    VALIDATION_COMMAND,
    Base,
    PullRequestError,
    base_argument,
    changed_files,
    configured_paths,
    fetched_base,
    run_command,
    top_of,
)
from python_reader import PythonRefused, parse
from removed_statements import Statement, added_lines, search_terms, stated_at, statements
from suite_names import is_suite_name
from type_check_roots import (
    JOB_PREFIX,
    MYPY_PATH_REFUSAL,
    PLATFORM_VARIABLE,
    every_job_reasons,
    file_type_check_jobs,
    imported_folders,
    strict_type_check_areas,
)
from unified_diff import FileDiff, read_files
from working_tree_changes import NO_REFRESH

# The messages that name a command's exit status without its output, with the reason.
REASON_ALLOWED = {
    "run_check": "NOT_PASSED names the runner's exit status as the line its contract gives; the runner's own output, "
    "its reason, is streamed to this process's output above the line as it runs"
}
# The functions that print an exit status as a field of a line, as the number alone, with the reason.
EXIT_FIELD_ALLOWED = {
    "run_check": "NOT_PASSED's <status> is one field, whose form the docstring and SKILL.md give; the runner's own "
    "output above the line says what ended the run"
}
# The one remote the runner compares with, as `origin/<GITHUB_BASE_REF>`.
RUNNER_REMOTE = "origin"
# The development tools the runner starts from the interpreter that runs it, which requirements/requirements-dev.txt
# installs: pytest for the suites, and ruff and mypy for the static checks.
DEVELOPMENT_TOOLS = ("pytest", "ruff", "mypy")
INDIRECTION_ALLOWED = {
    "missing_tools": (
        "asks this interpreter for each of DEVELOPMENT_TOOLS by its name, without importing it, so an interpreter that "
        "lacks one is refused before any run starts it"
    ),
}
# The variable that names the base branch to the runner, as continuous integration sets it on a pull request.
BASE_VARIABLE = "GITHUB_BASE_REF"
# The platform whose type checks only Windows' legs run, as mypy's --platform and sys.platform spell it.
WINDOWS = "win32"
# What PLATFORM_VARIABLE holds for a run that type-checks as on the platform it runs on: empty, which the runner reads
# as unset, so neither the run nor its printed command rerun in a shell that sets the variable checks another platform.
NATIVE = ""
# Seconds a run may take before it is ended: longer than a whole local run of the runner takes.
RUN_SECONDS = 4 * 60 * 60.0
# The tracked text the sweep reads, as git pathspecs from the top of the repository, and what it leaves out of them.
SWEPT = (
    ":(top,glob)*.md",
    ":(top)docs/",
    ":(top)agents/",
    ":(top).github/",
    ":(top,glob)**/SKILL.md",
    ":(top,glob)**/references/**",
    ":(top,glob)**/*.py",
)
# The fixtures, other repositories' trees a test reads, whose statements are no one's to keep here.
FIXTURES_LEFT_OUT = ":(top,exclude)tests/fixtures/"
SWEEP_LEFT_OUT = (
    FIXTURES_LEFT_OUT,
    ":(top,exclude)docs/runtime-prompts/",
    ":(top,exclude)docs/upgrade-notes.md",
    ":(top,exclude)docs/skill-evaluations.md",
)


@dataclass(frozen=True)
class Check:
    """One run of the runner: its name on the lines, its arguments after the runner's command, and the variables it is
    given beyond this process's environment."""

    name: str
    arguments: tuple[str, ...]
    variables: tuple[tuple[str, str], ...] = ()


def origin_base(value: str) -> Base:
    """--base: a branch of origin, which is the remote the runner reads the base from."""
    base = base_argument(value)
    if base.remote != RUNNER_REMOTE:
        raise argparse.ArgumentTypeError(
            f"{value!r} is on {base.remote}; the validation runner compares with {RUNNER_REMOTE}, so give "
            f"{RUNNER_REMOTE}/<branch>"
        )
    return base


def pre_push_check(title_file: Path | None, body_file: Path | None) -> Check:
    """The runner's --pre-push selection, given the title and body files when there are any, each from the folder this
    script was started in, since the runner starts from the top of the repository."""
    files = [
        *(["--pr-title", str(title_file.absolute())] if title_file else []),
        *(["--pr-body", str(body_file.absolute())] if body_file else []),
    ]
    return Check("pre-push", ("--pre-push", *files), ((PLATFORM_VARIABLE, NATIVE),))


def windows_check(top: Path, changed: Sequence[str]) -> Check | None:
    """The type-check jobs the changed files reach, as `pull_request.py type-checks` names them, run as on Windows, or
    None when no changed file is one a type check reads."""
    imported = configured_paths(top, imported_folders, MYPY_PATH_REFUSAL)
    if every_job_reasons(changed, imported):
        jobs = [JOB_PREFIX]
    else:
        strict = configured_paths(top, strict_type_check_areas, "[tool.validation] mypy-strict is not a list of paths")
        jobs = file_type_check_jobs(top, changed, strict)
        if not jobs:
            return None
        # Refuses a job name `pull_request.py type-checks` could not print, so the two name the same jobs.
        run_command(jobs)
    selection = tuple(argument for job in jobs for argument in ("-k", job))
    return Check("windows-types", selection, ((PLATFORM_VARIABLE, WINDOWS),))


def run_variables(check: Check, branch: str) -> tuple[tuple[str, str], ...]:
    """Every variable the run is given beyond this process's environment: the base branch the runner compares with,
    then the check's own."""
    return ((BASE_VARIABLE, branch), *check.variables)


def run_words(check: Check) -> list[str]:
    """The run's command: this interpreter, the runner, and the check's arguments."""
    return [sys.executable, *VALIDATION_COMMAND.split()[1:], *check.arguments]


def shown(check: Check, branch: str) -> str:
    """The run's command as Bash reads it from the top of the repository: each of its variables as an assignment, then
    its words, each quoted by `shlex.quote`, so Bash expands nothing in a path. A value or word whose quoted form a line
    cannot print as it is, such as one holding a line break, a control character, or an invisible character, is a
    PullRequestError, before any run starts, since the RUN line run as printed would name another file."""
    variables = run_variables(check, branch)
    words = run_words(check)
    texts = (*(value for _, value in variables), *words)
    broken = [text for text in texts if not prints_as_is(shlex.quote(text))]
    if broken:
        raise PullRequestError(
            f"the {check.name} run's command holds a character a line shows only as a space or an escape, or ends in "
            f"whitespace a line drops, so its RUN line would name another file: {flat_text(broken[0])}"
        )
    assignments = [f"{name}={shlex.quote(value)}" for name, value in variables]
    return " ".join([*assignments, *(shlex.quote(word) for word in words)])


def output_stream() -> IO[bytes]:
    """Where each run writes, its output and its errors together, in the order it wrote them."""
    return sys.stdout.buffer


def run_check(check: Check, top: Path, branch: str, command: str) -> str:
    """Run `check` from `top`, its output on this process's, after its RUN line, which prints `command`, and return its
    result line."""
    environment = non_interactive_environment()
    environment.update(run_variables(check, branch))
    print(single_line(f"RUN {check.name} {command}"), flush=True)
    stream = output_stream()
    try:
        finished = run_bounded(
            run_words(check),
            RUN_SECONDS,
            stdout=stream,
            stderr=stream,
            cwd=top,
            env=environment,
            tree=process_tree(),
        )
    except subprocess.TimeoutExpired:
        return f"NOT_PASSED {check.name} timeout"
    except OSError as exc:
        raise PullRequestError(f"cannot start the validation runner: {flat_text(str(exc))}") from exc
    finally:
        stream.flush()
    return f"PASSED {check.name}" if finished.returncode == 0 else f"NOT_PASSED {check.name} {finished.returncode}"


def python_version() -> tuple[int, int, int]:
    """The running interpreter's version, without its release level."""
    return sys.version_info[:3]


def missing_tools() -> list[str]:
    """Each of DEVELOPMENT_TOOLS this interpreter cannot import, in their order."""
    return [name for name in DEVELOPMENT_TOOLS if importlib.util.find_spec(name) is None]


def local_checks(git: GitClient, repository: Path, options: argparse.Namespace) -> int:
    """Refuse an interpreter of another minor version than the floor's, or that lacks a development tool, then fetch
    the base, run each check, print a line for each, and return the exit status."""
    version, floor = python_version(), versions.text(MINIMUM_PYTHON[:2])
    if version[:2] != MINIMUM_PYTHON[:2]:
        raise PullRequestError(
            f"the interpreter {sys.executable} is Python {versions.text(version)}, and the local checks run on "
            f"Python {floor}, the floor continuous integration runs every pull request on; make an environment with "
            f"`python{floor} -m venv <folder>`, or `py -{floor} -m venv <folder>` on Windows, and set it up as "
            '"Development environment" in .github/CONTRIBUTING.md says'
        )
    missing = missing_tools()
    if missing:
        raise PullRequestError(
            f"the interpreter {sys.executable} has no {', '.join(missing)}, which validation runs from it; start "
            'local_checks.py with the development environment\'s interpreter, as "Development environment" in '
            ".github/CONTRIBUTING.md says"
        )
    base: Base = options.base
    top = top_of(git, repository)
    commit = fetched_base(git, repository, base)
    print(single_line(f"BASE {base} {commit}"), flush=True)
    for line in statement_lines(git, top, commit):
        print(single_line(line), flush=True)
    changed = changed_files(git, top, commit)
    windows = windows_check(top, changed)
    checks = [pre_push_check(options.title_file, options.body_file), *([windows] if windows else [])]
    # Every command is printed as it runs, so one no RUN line can carry is refused before the first run.
    commands = [shown(check, base.branch) for check in checks]
    results = []
    for check, command in zip(checks, commands, strict=True):
        results.append(run_check(check, top, base.branch, command))
        print(single_line(results[-1]), flush=True)
        if check.name == "pre-push" and windows is None:
            print("SKIPPED windows-types no changed file is one a type check reads", flush=True)
    failed = [result for result in results if not result.startswith("PASSED ")]
    print(single_line(f"NOT_READY {len(failed)}" if failed else "READY"), flush=True)
    return 1 if failed else 0


def change_diff(git: GitClient, top: Path, commit: str) -> str:
    """The change since the merge base with `commit`, committed and uncommitted, but the fixtures, as a unified diff
    with renames found and git's own `a/` and `b/` prefixes whatever the configuration sets."""
    arguments = [
        *NO_REFRESH,
        "diff",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        "--find-renames",
        "--src-prefix=a/",
        "--dst-prefix=b/",
        "--merge-base",
        commit,
        "--",
        ":(top)",
        FIXTURES_LEFT_OUT,
    ]
    try:
        return git.output(arguments, directory=top)
    except GitError as exc:
        raise PullRequestError(f"git diff: {flat_text(str(exc))}") from exc


def text_of(path: Path) -> str:
    """A file's text as the sweep reads it, or a PullRequestError naming a file it cannot read, so an unreadable file
    is never read as one that states nothing."""
    try:
        return path.read_bytes().decode("utf-8", errors="replace")
    except OSError as exc:
        raise PullRequestError(f'cannot read "{path}": {flat_text(str(exc))}') from exc


def docstring_lines(source: str) -> frozenset[int] | None:
    """The lines a Python module's docstrings span, its own, its classes', and its functions', or None when it does
    not parse."""
    try:
        tree = parse(source)
    except PythonRefused:
        return None
    lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) and node.body:
            first = node.body[0]
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                lines.update(range(first.lineno, (first.end_lineno or first.lineno) + 1))
    return frozenset(lines)


def swept_files(git: GitClient, top: Path, found: list[Statement]) -> list[str]:
    """Each tracked file SWEPT names, SWEEP_LEFT_OUT aside, that holds one of the statements' search terms in the
    checkout, by its path from the top. The terms reach git grep on its stdin, so no command line limits them, and it
    exits 1 when nothing matches, which is no hit, not a failure."""
    arguments = ["grep", "--no-color", "-l", "-z", "-I", "-F", "-f", "-", "--", *SWEPT, *SWEEP_LEFT_OUT]
    patterns = "".join(f"{term}\n" for term in search_terms(found)).encode("utf-8")
    try:
        listed = git.quiet_output(arguments, directory=top, input_bytes=patterns)
    except GitError as exc:
        raise PullRequestError(f"git grep: {flat_text(str(exc))}") from exc
    return sorted(name for name in (listed or "").split("\0") if name)


def statement_lines(git: GitClient, top: Path, commit: str) -> list[str]:
    """An UNSWEPT line for each changed path the diff reader refuses, whose statements are not read, then for each file
    holding a hit whose path a line cannot print as it is, which the agent would edit by its printed path, then a
    STATEMENT line for each line of the repository's text that may still state what the change renamed or removed."""

    def new_text(file: FileDiff) -> str:
        return "" if file.new is None else text_of(top / file.new)

    try:
        files, refused = read_files(change_diff(git, top, commit), top)
        found = statements(files, new_text)
        added = {file.new: frozenset(added_lines(file)) for file in files if file.new is not None}
    except ValueError as exc:  # a hunk header numbering past any file, which statements.added_lines refuses
        raise PullRequestError(f"git diff: {flat_text(str(exc))}") from exc
    lines = [f"UNSWEPT {path} a path the diff reader refuses, so its statements were not read" for path in refused]
    if not found:
        return lines
    hit_lines: list[str] = []
    for name in swept_files(git, top, found):
        text = text_of(top / name)
        skipped = added.get(name, frozenset())
        if name.endswith(".py"):
            if is_suite_name(name.rsplit("/", 1)[-1]):
                continue
            docstrings = docstring_lines(text)
            if docstrings is None:
                continue
            hits = stated_at(text, found, skipped, within=docstrings)
        else:
            hits = stated_at(text, found, skipped)
        if hits and not prints_as_is(name):
            lines.append(
                f"UNSWEPT {name} holds a line that may state what the change renamed or removed, but its path holds a "
                "character a line shows only as a space or an escape, or ends in whitespace a line drops, so no "
                "STATEMENT can name it"
            )
            continue
        hit_lines.extend(
            f"STATEMENT {name}:{number} {statement.kind} {statement.text} {statement.source}"
            for number, _, statement in hits
        )
    return lines + hit_lines


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run what continuous integration's Validation check would fail on for the change, before a push."
    )
    parser.add_argument("--repository", type=Path, default=Path(), help="the checkout (default: here)")
    parser.add_argument("--base", type=origin_base, required=True, help="a branch of origin, such as origin/main")
    parser.add_argument("--title-file", type=Path, help="the pull request's title file, for the title check")
    parser.add_argument("--body-file", type=Path, help="the pull request's body file, for the body checks")
    return parser


def main(arguments: Sequence[str] | None = None, git: GitClient | None = None) -> int:
    options = build_parser().parse_args(arguments)
    try:
        return local_checks(git or GitClient(), options.repository, options)
    except PullRequestError as exc:
        print(f"FAILED {flat_text(str(exc))}", flush=True)
        return 1


if __name__ == "__main__":
    run_main(main)
