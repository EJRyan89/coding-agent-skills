"""Regression tests for local_checks.py: what it runs, with what environment, and what it prints of each run."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import IO, Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "skills" / "ejryan89-skill-core" / "scripts"))
# The folder removal the repository-skill and tools suites share.
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tests" / "tools"))
# The repository's top, for the deployer's Bash lookup.
sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

import local_checks
from bounded_process import Finished
from git_client import GitClient, GitError, GitResult, subprocess_runner
from markdown_sections import markdown_section
from tree_removal import remove_tree

# The one Git Bash lookup. This folder's type check runs mypy from the folder, where the deployer is no package.
from deployer import platform_support  # type: ignore[import-not-found]  # checked from this folder: no deployer

GIT_CONFIG: Mapping[str, str] = MappingProxyType({"init.defaultBranch": "main"})
# The guide the refusal of an interpreter without the development tools sends a contributor to.
CONTRIBUTING = Path(__file__).resolve().parents[4] / ".github" / "CONTRIBUTING.md"
# The literals the script's lines are pinned against, independent of the constants that build them. The interpreter is
# this one, as Bash reads it quoted; the round trip through Bash holds the quoting itself.
INTERPRETER = shlex.quote(sys.executable)
RUNNER = f"{INTERPRETER} -B tests/run_validation.py"
PRE_PUSH_COMMAND = f"GITHUB_BASE_REF=main VALIDATION_MYPY_PLATFORM='' {RUNNER} --pre-push"
WINDOWS_VARIABLES = "GITHUB_BASE_REF=main VALIDATION_MYPY_PLATFORM=win32"
# A stand-in for the runner that prints, as JSON, the command line it was started with, the interpreter that runs it,
# and the variables the script gives a run.
RUNNER_STAND_IN = """import json, os, sys
names = ("GITHUB_BASE_REF", "VALIDATION_MYPY_PLATFORM")
seen = {"argv": sys.orig_argv, "executable": sys.executable, "variables": {n: os.environ.get(n) for n in names}}
print(json.dumps(seen))
"""
SKILL_JOB = "static type check (mypy skills/alpha/scripts)"
SHARED_JOB = "static type check (mypy deployer, tools, deploy.py, tests, conftest.py)"
STRICT_TESTS_JOB = "static type check (mypy --strict tests)"
PYPROJECT = (
    '[tool.validation]\nmypy-strict = ["tests"]\n\n'
    '[tool.mypy]\nmypy_path = ["$MYPY_CONFIG_FILE_DIR/skills/core/scripts"]\n'
)
FILES = (
    "skills/alpha/SKILL.md",
    "skills/alpha/scripts/run.py",
    "skills/core/SKILL.md",
    "skills/core/scripts/shared.py",
    "tests/unit/test_gate.py",
    "docs/guide.md",
)


def git(directory: Path, *arguments: str) -> str:
    result = subprocess.run(["git", "-C", str(directory), *arguments], capture_output=True, text=True, encoding="utf-8")
    if result.returncode != 0:
        raise AssertionError(f"git {' '.join(arguments)} failed: {result.stderr}")
    return result.stdout.strip()


class Run:
    """One command the script started: what it ran, from where, with which environment, and where its output went."""

    def __init__(self, command: Sequence[str], cwd: Path | None, env: Mapping[str, str] | None, stdout: object) -> None:
        self.command = list(command)
        self.cwd = cwd
        self.env = dict(env or {})
        self.stdout = stdout


def bash() -> str:
    """The Bash the printed commands are for: Git Bash on Windows, as validation requires."""
    found: str | None = platform_support.find_bash()
    if found is None:
        raise AssertionError(f"{platform_support.BASH_MISSING} Bash reruns the printed commands")
    return found


class ClonedRepository(unittest.TestCase):
    """A clone of a bare origin whose main holds a skill, a shared skill mypy_path lists, a suite, and a document; each
    test changes some of them and runs the script with the runner's process start replaced."""

    git_config = GIT_CONFIG
    # The interpreter the script believes runs it: the floor, since the suite also runs on the latest release.
    python: tuple[int, int, int] = (3, 14, 0)

    @override
    def setUp(self) -> None:
        self.temporary = Path(tempfile.mkdtemp(prefix="local-checks-test-")).resolve()
        self.addCleanup(remove_tree, self.temporary)
        origin = self.temporary / "origin.git"
        git(self.temporary, "init", "--quiet", "--bare", str(origin))
        self.root = self.temporary / "work tree"
        git(self.temporary, "clone", "--quiet", str(origin), str(self.root))
        self.write("pyproject.toml", PYPROJECT)
        for name in FILES:
            self.write(name, f"# {name}\n")
        git(self.root, "add", "--all")
        git(self.root, "commit", "--quiet", "-m", "base")
        git(self.root, "push", "--quiet", "origin", "main")
        git(self.root, "switch", "--quiet", "-c", "feat/change")
        self.runs: list[Run] = []
        self.statuses: list[int | None] = []

    def write(self, name: str, text: str) -> None:
        path = self.root.joinpath(*name.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def fake_run(self, command: Sequence[str], timeout: float, **options: Any) -> Finished:
        """Record the run, and end it with the next of self.statuses, 0 once they run out, or as a timeout for None."""
        self.assertGreater(timeout, 0)
        self.runs.append(Run(command, options.get("cwd"), options.get("env"), options.get("stdout")))
        self.assertIs(options.get("stdout"), options.get("stderr"))
        self.assertIsNotNone(options.get("tree"))
        status = self.statuses.pop(0) if self.statuses else 0
        if status is None:
            raise subprocess.TimeoutExpired(list(command), timeout)
        return Finished(status, b"", b"")

    def run_script(
        self, *arguments: str, git_client: GitClient | None = None, base: str = "origin/main"
    ) -> tuple[int, list[str]]:
        output = io.StringIO()
        with (
            mock.patch.object(local_checks, "python_version", return_value=self.python),
            mock.patch.object(local_checks, "run_bounded", side_effect=self.fake_run),
            mock.patch.object(local_checks, "output_stream", return_value=io.BytesIO()),
            contextlib.redirect_stdout(output),
        ):
            code = local_checks.main(["--repository", str(self.root), "--base", base, *arguments], git_client)
        return code, output.getvalue().splitlines()

    def base_line(self) -> str:
        return f"BASE origin/main {git(self.root, 'rev-parse', 'origin/main')}"

    def based(self, files: Mapping[str, str]) -> None:
        """Write `files` and make them part of the base: committed on the branch and pushed as origin's main."""
        for name, text in files.items():
            self.write(name, text)
        git(self.root, "add", "--all")
        git(self.root, "commit", "--quiet", "-m", "based")
        git(self.root, "push", "--quiet", "origin", "HEAD:main")


class LocalChecksTests(ClonedRepository):
    def test_a_python_change_runs_the_changed_selection_then_its_type_checks_as_on_windows(self) -> None:
        self.write("skills/alpha/scripts/run.py", "# changed\n")
        git(self.root, "commit", "--quiet", "-am", "change")
        self.write("tests/unit/test_new.py", "")
        windows = f"{RUNNER} -k '{SKILL_JOB}' -k '{SHARED_JOB}' -k '{STRICT_TESTS_JOB}'"
        self.assertEqual(
            (
                0,
                [
                    self.base_line(),
                    f"RUN pre-push {PRE_PUSH_COMMAND}",
                    "PASSED pre-push",
                    f"RUN windows-types {WINDOWS_VARIABLES} {windows}",
                    "PASSED windows-types",
                    "READY",
                ],
            ),
            self.run_script(),
        )
        changed, types = self.runs
        self.assertEqual([sys.executable, "-B", "tests/run_validation.py", "--pre-push"], changed.command)
        self.assertEqual(
            [
                sys.executable,
                "-B",
                "tests/run_validation.py",
                "-k",
                SKILL_JOB,
                "-k",
                SHARED_JOB,
                "-k",
                STRICT_TESTS_JOB,
            ],
            types.command,
        )
        self.assertEqual({self.root}, {changed.cwd, types.cwd})
        # The runner compares with origin/<branch>, as GITHUB_BASE_REF names it in continuous integration.
        self.assertEqual("main", changed.env["GITHUB_BASE_REF"])
        # Empty, which the runner reads as unset: the platform it runs on.
        self.assertEqual("", changed.env["VALIDATION_MYPY_PLATFORM"])
        self.assertEqual("win32", types.env["VALIDATION_MYPY_PLATFORM"])

    def test_a_shared_module_runs_every_type_check_as_on_windows(self) -> None:
        self.write("skills/core/scripts/shared.py", "# changed\n")
        code, lines = self.run_script()
        self.assertEqual(0, code)
        self.assertIn(
            f"RUN windows-types {WINDOWS_VARIABLES} {RUNNER} -k 'static type check'",
            lines,
        )
        self.assertEqual(
            [sys.executable, "-B", "tests/run_validation.py", "-k", "static type check"], self.runs[1].command
        )

    def test_a_change_no_type_check_reads_runs_the_changed_selection_alone(self) -> None:
        self.write("docs/guide.md", "# changed\n")
        self.assertEqual(
            (
                0,
                [
                    self.base_line(),
                    f"RUN pre-push {PRE_PUSH_COMMAND}",
                    "PASSED pre-push",
                    "SKIPPED windows-types no changed file is one a type check reads",
                    "READY",
                ],
            ),
            self.run_script(),
        )
        self.assertEqual(1, len(self.runs))

    def test_an_inherited_platform_never_reaches_the_native_run(self) -> None:
        self.write("skills/alpha/scripts/run.py", "# changed\n")
        with mock.patch.dict("os.environ", {"VALIDATION_MYPY_PLATFORM": "linux", "GITHUB_BASE_REF": "other"}):
            self.assertEqual(0, self.run_script()[0])
        self.assertEqual("", self.runs[0].env["VALIDATION_MYPY_PLATFORM"])
        self.assertEqual("main", self.runs[0].env["GITHUB_BASE_REF"])
        self.assertEqual("win32", self.runs[1].env["VALIDATION_MYPY_PLATFORM"])

    def test_the_title_and_body_files_are_checked_in_the_changed_run(self) -> None:
        files = self.temporary / "files"
        files.mkdir()
        title, body = files / "title.txt", files / "body.md"
        title.write_text("feat: x\n", encoding="utf-8")
        body.write_text("Body\n", encoding="utf-8")
        code, lines = self.run_script("--title-file", str(title), "--body-file", str(body))
        self.assertEqual(0, code)
        # Quoted as the system's temporary folder needs, since it may hold a space.
        words = f"--pr-title {shlex.quote(str(title))} --pr-body {shlex.quote(str(body))}"
        self.assertIn(f"RUN pre-push {PRE_PUSH_COMMAND} {words}", lines)
        self.assertEqual(
            [
                sys.executable,
                "-B",
                "tests/run_validation.py",
                "--pre-push",
                "--pr-title",
                str(title),
                "--pr-body",
                str(body),
            ],
            self.runs[0].command,
        )

    def test_a_title_or_body_path_a_line_prints_as_it_is_inside_its_quotes_is_run(self) -> None:
        # Two spaces, a trailing space, and an accented letter print as they are inside the quotes the RUN line gives.
        files = self.temporary / "caf\u00e9  files"
        files.mkdir()
        title, body = files / "title.txt ", files / "body.md"
        title.write_text("feat: x\n", encoding="utf-8")
        body.write_text("Body\n", encoding="utf-8")
        code, lines = self.run_script("--title-file", str(title), "--body-file", str(body))
        self.assertEqual(0, code, lines)
        words = f"--pr-title {shlex.quote(str(title))} --pr-body {shlex.quote(str(body))}"
        self.assertIn(f"RUN pre-push {PRE_PUSH_COMMAND} {words}", lines)
        self.assertEqual(["--pr-title", str(title), "--pr-body", str(body)], self.runs[0].command[-4:])

    def test_a_base_branch_a_line_cannot_print_as_it_is_is_a_failure_before_any_run(self) -> None:
        # The RUN line's GITHUB_BASE_REF assignment, run as printed, would name another branch.
        branch = "release/zero" + chr(0x200D) + "width"
        git(self.root, "push", "--quiet", "origin", f"main:{branch}")
        self.write("docs/guide.md", "# changed\n")
        code, lines = self.run_script(base=f"origin/{branch}")
        self.assertEqual(1, code)
        self.assertEqual(
            "FAILED the pre-push run's command holds a character a line shows only as a space or an escape, or ends in "
            "whitespace a line drops, so its RUN line would name another file: release/zero" + chr(92) + "u200dwidth",
            lines[-1],
        )
        self.assertEqual([], self.runs)

    def test_a_relative_title_or_body_is_read_from_the_caller_s_folder_not_the_top_of_the_repository(self) -> None:
        caller = self.temporary / "caller folder"
        caller.mkdir()
        (caller / "title.txt").write_text("feat: x\n", encoding="utf-8")
        (caller / "body.md").write_text("Body\n", encoding="utf-8")
        with contextlib.chdir(caller):
            code, lines = self.run_script("--title-file", "title.txt", "--body-file", "body.md")
        self.assertEqual(0, code)
        title, body = caller / "title.txt", caller / "body.md"
        # The caller's folder holds a space, so each path is in single quotes.
        self.assertIn(f"RUN pre-push {PRE_PUSH_COMMAND} --pr-title '{title}' --pr-body '{body}'", lines)
        self.assertEqual(["--pr-title", str(title), "--pr-body", str(body)], self.runs[0].command[-4:])

    def test_each_printed_command_rerun_in_bash_starts_the_run_again_with_its_words_and_variables(self) -> None:
        # A base other than main, inherited values of both variables, and paths Bash would expand or split unquoted.
        git(self.root, "push", "--quiet", "origin", "main:release/staging")
        self.write("skills/alpha/scripts/run.py", "# changed\n")
        files = self.temporary / "files $HOME"
        files.mkdir()
        title, body = files / "title $USER.txt", files / "body 'quoted' `x`.md"
        title.write_text("feat: x\n", encoding="utf-8")
        body.write_text("Body\n", encoding="utf-8")
        inherited = {"GITHUB_BASE_REF": "other", "VALIDATION_MYPY_PLATFORM": "linux"}
        with mock.patch.dict("os.environ", inherited):
            code, lines = self.run_script(
                "--title-file", str(title), "--body-file", str(body), base="origin/release/staging"
            )
        self.assertEqual(0, code)
        printed = [line.split(" ", 2) for line in lines if line.startswith("RUN ")]
        self.assertEqual(["pre-push", "windows-types"], [name for _, name, _ in printed])
        self.assertEqual(
            [["--pre-push", "--pr-title", str(title), "--pr-body", str(body)], "release/staging"],
            [self.runs[0].command[3:], self.runs[0].env["GITHUB_BASE_REF"]],
        )
        stand_in = self.temporary / "rerun"
        (stand_in / "tests").mkdir(parents=True)
        (stand_in / "tests" / "run_validation.py").write_text(RUNNER_STAND_IN, encoding="utf-8")
        for (_, name, command), run in zip(printed, self.runs, strict=True):
            with self.subTest(run=name):
                rerun = subprocess.run(
                    [bash(), "-c", command],
                    cwd=stand_in,
                    env={**os.environ, **inherited, "USER": "someone", "HOME": "/elsewhere"},
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    check=False,
                    timeout=60,
                )
                self.assertEqual(0, rerun.returncode, rerun.stderr)
                seen = json.loads(rerun.stdout)
                self.assertEqual(run.command[1:], seen["argv"][1:])
                self.assertTrue(Path(run.command[0]).samefile(seen["executable"]), seen["executable"])
                self.assertEqual({variable: run.env.get(variable) for variable in seen["variables"]}, seen["variables"])

    def test_a_command_no_run_line_can_print_as_it_is_is_a_failure_before_any_run(self) -> None:
        # Run as printed, the command would name another file: a line break splits it, an invisible character escapes.
        self.write("docs/guide.md", "# changed\n")
        for name, shown in (
            ("title\nnext.txt", "title next.txt"),
            ("title" + chr(0x200D) + "next.txt", "title" + chr(92) + "u200dnext.txt"),
            ("title" + chr(0x3164) + "next.txt", "title" + chr(92) + "u3164next.txt"),
        ):
            with self.subTest(name=ascii(name)):
                code, lines = self.run_script("--title-file", str(self.temporary / name))
                self.assertEqual(1, code)
                self.assertEqual(
                    "FAILED the pre-push run's command holds a character a line shows only as a space or an escape, "
                    "or ends in whitespace a line drops, so its RUN line would name another file: "
                    f"{self.temporary / shown}",
                    lines[-1],
                )
                self.assertEqual([], self.runs)

    def test_each_run_that_fails_is_named_with_its_status_and_every_run_still_runs(self) -> None:
        self.write("skills/alpha/scripts/run.py", "# changed\n")
        self.statuses = [1, None]
        code, lines = self.run_script()
        self.assertEqual(1, code)
        self.assertEqual(
            ["NOT_PASSED pre-push 1", "NOT_PASSED windows-types timeout", "NOT_READY 2"],
            [line for line in lines if line.startswith(("NOT_", "PASSED", "READY"))],
        )
        self.assertEqual(2, len(self.runs))

    def test_a_run_s_status_is_one_field_whatever_ended_it(self) -> None:
        self.write("skills/alpha/scripts/run.py", "# changed\n")
        self.statuses = [-15, 3_221_225_477]
        code, lines = self.run_script()
        self.assertEqual(1, code)
        self.assertEqual(
            [
                "NOT_PASSED pre-push -15",
                "NOT_PASSED windows-types 3221225477",
                "NOT_READY 2",
            ],
            [line for line in lines if line.startswith(("NOT_", "PASSED", "READY"))],
        )

    def test_a_runner_that_cannot_start_is_a_failure_to_report(self) -> None:
        self.write("docs/guide.md", "# changed\n")

        def missing(command: Sequence[str], timeout: float, **options: Any) -> Finished:
            raise FileNotFoundError(2, "No such file or directory", command[0])

        output = io.StringIO()
        with (
            mock.patch.object(local_checks, "python_version", return_value=self.python),
            mock.patch.object(local_checks, "run_bounded", side_effect=missing),
            mock.patch.object(local_checks, "output_stream", return_value=io.BytesIO()),
            contextlib.redirect_stdout(output),
        ):
            code = local_checks.main(["--repository", str(self.root), "--base", "origin/main"])
        lines = output.getvalue().splitlines()
        self.assertEqual(1, code)
        self.assertRegex(lines[-1], r"^FAILED cannot start the validation runner: .*No such file or directory")

    def test_a_pyproject_the_type_checks_cannot_read_is_a_failure_before_any_run(self) -> None:
        # The base holds the configuration, since a changed pyproject.toml reaches every type check unread.
        pyproject = self.root / "pyproject.toml"
        for text, reason in (
            ("[tool.mypy\n", f'FAILED cannot read "{pyproject}": '),
            (
                '[tool.mypy]\nmypy_path = "skills"\n',
                "FAILED pyproject.toml: [tool.mypy] mypy_path is not a list of paths",
            ),
            (
                '[tool.validation]\nmypy-strict = "tests"\n\n[tool.mypy]\nmypy_path = []\n',
                "FAILED pyproject.toml: [tool.validation] mypy-strict is not a list of paths",
            ),
        ):
            with self.subTest(text=text):
                self.runs.clear()
                self.write("pyproject.toml", text)
                git(self.root, "commit", "--quiet", "-am", "configuration")
                git(self.root, "push", "--quiet", "origin", "HEAD:main")
                self.write("skills/alpha/scripts/run.py", f"# changed for {text!r}\n")
                code, lines = self.run_script()
                self.assertEqual(1, code)
                self.assertEqual(self.base_line(), lines[0])
                self.assertTrue(lines[-1].startswith(reason), lines)
                self.assertEqual([], self.runs)

    def test_a_job_name_no_single_quotes_can_hold_is_a_failure_before_any_run(self) -> None:
        self.write("skills/al'pha/SKILL.md", "# al'pha\n")
        self.write("skills/al'pha/scripts/run.py", "# changed\n")
        code, lines = self.run_script()
        self.assertEqual(1, code)
        self.assertEqual(
            "FAILED a type-check job's name holds a single quote: static type check (mypy skills/al'pha/scripts)",
            lines[-1],
        )
        self.assertEqual([], self.runs)

    def test_a_base_that_cannot_be_fetched_runs_nothing(self) -> None:
        def runner(command: Sequence[str], timeout: float) -> GitResult:
            if "fetch" in command:
                raise GitError("fatal: unable to access the remote", kind="git", returncode=128)
            return subprocess_runner(command, timeout)

        code, lines = self.run_script(git_client=GitClient(runner=runner))
        self.assertEqual(1, code)
        self.assertEqual(["FAILED cannot fetch main from origin: fatal: unable to access the remote"], lines)
        self.assertEqual([], self.runs)

    def test_an_interpreter_without_a_development_tool_is_refused_before_the_base_is_fetched(self) -> None:
        fetched: list[Sequence[str]] = []

        def runner(command: Sequence[str], timeout: float) -> GitResult:
            fetched.extend([command] if "fetch" in command else [])
            return subprocess_runner(command, timeout)

        with mock.patch.object(local_checks, "DEVELOPMENT_TOOLS", ("pytest", "no_such_development_tool", "mypy")):
            code, lines = self.run_script(git_client=GitClient(runner=runner))
        self.assertEqual(1, code)
        self.assertEqual(
            [
                f"FAILED the interpreter {sys.executable} has no no_such_development_tool, which validation runs from "
                "it; start local_checks.py with the development environment's interpreter, as \"Development "
                'environment" in .github/CONTRIBUTING.md says'
            ],
            lines,
        )
        self.assertEqual(([], []), (fetched, self.runs))

    def test_an_interpreter_of_another_minor_version_is_refused_before_the_base_is_fetched(self) -> None:
        fetched: list[Sequence[str]] = []

        def runner(command: Sequence[str], timeout: float) -> GitResult:
            fetched.extend([command] if "fetch" in command else [])
            return subprocess_runner(command, timeout)

        for version, shown in (((3, 15, 0), "3.15.0"), ((3, 15, 2), "3.15.2"), ((4, 14, 0), "4.14.0")):
            with self.subTest(version=version):
                self.python = version
                code, lines = self.run_script(git_client=GitClient(runner=runner))
                self.assertEqual(1, code)
                self.assertEqual(
                    [
                        f"FAILED the interpreter {sys.executable} is Python {shown}, and the local checks run on "
                        "Python 3.14, the floor continuous integration runs every pull request on; make an environment "
                        "with `python3.14 -m venv <folder>`, or `py -3.14 -m venv <folder>` on Windows, and set it up "
                        'as "Development environment" in .github/CONTRIBUTING.md says'
                    ],
                    lines,
                )
        self.assertEqual(([], []), (fetched, self.runs))

    def test_every_patch_release_of_the_floor_s_minor_version_runs_the_checks(self) -> None:
        for version in ((3, 14, 0), (3, 14, 11)):
            with self.subTest(version=version):
                self.python = version
                code, lines = self.run_script()
                self.assertEqual((0, "READY"), (code, lines[-1]))

    def test_the_version_judged_is_the_running_interpreter_s(self) -> None:
        self.assertEqual(sys.version_info[:3], local_checks.python_version())

    def test_the_development_tools_are_the_ones_validation_runs_from_its_interpreter(self) -> None:
        self.assertEqual(("pytest", "ruff", "mypy"), local_checks.DEVELOPMENT_TOOLS)

    def test_the_development_environment_puts_its_interpreter_first_on_path_on_macos_and_linux(self) -> None:
        """The refusal sends a contributor to "Development environment", which on macOS and Linux, where no `python`
        is provided, has the environment the dependencies go into put first on PATH before a runtime starts, as the
        repository skills' `python` needs, there and in its Linux subsection."""
        section = markdown_section(CONTRIBUTING.read_text(encoding="utf-8"), "## Development environment")
        assert section is not None
        for words in (
            "On macOS and Linux, put that environment first on `PATH` before you start Claude Code, Codex, or Copilot",
            "`source ~/.venvs/coding-agent-skills/bin/activate`",
            "One environment serves the hub and every worktree",
            "refuses an interpreter that lacks them",
            "put the environment first on `PATH` before you start a runtime in the checkout",
        ):
            with self.subTest(words=words):
                self.assertIn(words, " ".join(section.split()))

    def test_a_base_on_another_remote_is_a_usage_error(self) -> None:
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors), self.assertRaises(SystemExit) as exited:
            local_checks.main(["--repository", str(self.root), "--base", "upstream/main"])
        self.assertEqual(2, exited.exception.code)
        self.assertIn("the validation runner compares with origin, so give origin/<branch>", errors.getvalue())


SWEEP_SCRIPT = '''"""Sweep the folder.

    python tools/sweep.py [--dry-run]

Prints NOT_READY when work is left.

Exit status:
  0  done
  1  work is left
  3  a timeout
"""


def run_check(parser, path):
    """Check one path."""
    parser.add_argument("--dry-run")
    print(f"NOT_READY {path}")
    return 0
'''
SWEEP_CHANGED = '''"""Sweep the folder.

    python tools/sweep.py [--check]

Prints UNFINISHED when work is left.

Exit status:
  0  done
  1  work is left
"""


def run_checks(parser, path):
    """Check one path."""
    parser.add_argument("--check")
    print(f"UNFINISHED {path}")
    return 0
'''
GUIDE = (
    "# Guide\n\nRun `python tools/sweep.py --dry-run` first.\n\n"
    "It prints `NOT_READY` and exits 3 on a timeout.\n\nCall `run_check` for one path.\n"
)
GUIDE_CHANGED = (
    "# Guide\n\nRun `python tools/sweep.py --check` first.\n\n"
    "It prints `UNFINISHED` on work left.\n\nCall `run_checks` for one path.\n"
)
SKILL = "# Alpha\n\nIt calls `run_check` from `tools/sweep.py`.\n"
SKILL_CHANGED = "# Alpha\n\nIt calls `run_checks` from `tools/sweep.py`.\n"


class ChangeDiffTests(ClonedRepository):
    def test_the_change_s_diff_leaves_the_index_as_it_was_and_holds_no_touched_unchanged_file(self) -> None:
        # changed: the diff ran against the working tree with the index's refresh on, which writes the index back
        # under its lock, so a commit made in the checkout during the read failed on it.
        self.write("docs/new.md", "new\n")
        git(self.root, "add", "docs/new.md")
        module = self.root.joinpath(*FILES[0].split("/"))
        moved = module.stat().st_mtime + 7
        os.utime(module, (moved, moved))
        index = self.root / ".git" / "index"
        before = index.read_bytes()
        diff = local_checks.change_diff(GitClient(), self.root, "origin/main")
        self.assertEqual(before, index.read_bytes(), "the diff wrote the index")
        self.assertIn("+++ b/docs/new.md", diff)
        self.assertNotIn(FILES[0], diff)


class StatementSweepTests(ClonedRepository):
    """The sweep, from a base that holds a script, a guide stating its option, its printed word, its exit code, and a
    function, and a skill naming the function."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.based({"tools/sweep.py": SWEEP_SCRIPT, "docs/guide.md": GUIDE, "skills/alpha/SKILL.md": SKILL})

    def statements(self, git_client: GitClient | None = None) -> tuple[int, list[str], list[str]]:
        """The exit status, the STATEMENT lines, and every other line."""
        code, lines = self.run_script(git_client=git_client)
        return (
            code,
            [line for line in lines if line.startswith("STATEMENT ")],
            [line for line in lines if not line.startswith("STATEMENT ")],
        )

    def test_a_change_that_leaves_documents_stating_the_old_forms_names_each_line_and_still_passes(self) -> None:
        self.write("tools/sweep.py", SWEEP_CHANGED)
        git(self.root, "commit", "--quiet", "-am", "rename")
        code, lines = self.run_script()
        self.assertEqual(
            [
                self.base_line(),
                "STATEMENT docs/guide.md:3 option --dry-run tools/sweep.py",
                "STATEMENT docs/guide.md:5 exit 3 tools/sweep.py",
                "STATEMENT docs/guide.md:5 word NOT_READY tools/sweep.py",
                "STATEMENT docs/guide.md:7 identifier run_check tools/sweep.py",
                "STATEMENT skills/alpha/SKILL.md:3 identifier run_check tools/sweep.py",
            ],
            lines[:6],
        )
        # A hit is the author's to judge: the result is the runs' alone.
        self.assertEqual((0, "READY"), (code, lines[-1]))

    def test_a_change_that_updates_every_statement_prints_none(self) -> None:
        self.write("tools/sweep.py", SWEEP_CHANGED)
        self.write("docs/guide.md", GUIDE_CHANGED)
        self.write("skills/alpha/SKILL.md", SKILL_CHANGED)
        code, found, rest = self.statements()
        self.assertEqual((0, [], self.base_line()), (code, found, rest[0]))

    def test_a_markdown_line_after_a_lone_cr_is_named_and_left_out_as_git_numbers_it(self) -> None:
        # git numbers a line at LF alone, as it numbers the change's added lines and as the drift reviewer's cited lines
        # are read, so a lone CR, where Markdown also ends a line, moves no number.
        stale = "# Sweeping\rCall `run_check` first.\n\nCall `run_check` again.\n"
        self.based({"docs/carriage.md": stale})
        self.write("tools/sweep.py", SWEEP_CHANGED)
        self.write("docs/guide.md", GUIDE_CHANGED)
        self.write("skills/alpha/SKILL.md", SKILL_CHANGED)
        named = [
            "STATEMENT docs/carriage.md:1 identifier run_check tools/sweep.py",
            "STATEMENT docs/carriage.md:3 identifier run_check tools/sweep.py",
        ]
        self.assertEqual(named, self.statements()[1])
        # The line the change adds is line 4 as git numbers it, and only it is left out.
        self.write("docs/carriage.md", stale + "Call `run_check` last.\n")
        self.assertEqual(named, self.statements()[1])

    def test_a_line_the_change_adds_a_record_a_sample_and_a_fixture_are_left_out(self) -> None:
        stale = "Call `run_check` from `tools/sweep.py`.\n"
        self.based(
            {
                "docs/upgrade-notes.md": stale,
                "docs/skill-evaluations.md": stale,
                "docs/runtime-prompts/alpha/role.txt": stale,
                "tests/fixtures/repo/README.md": stale,
            }
        )
        self.write("tools/sweep.py", SWEEP_CHANGED)
        self.write("docs/guide.md", GUIDE_CHANGED + "\n`run_check` was renamed `run_checks`.\n")
        self.write("skills/alpha/SKILL.md", SKILL_CHANGED)
        self.assertEqual([], self.statements()[1])

    def test_a_python_file_states_one_only_in_a_docstring_and_a_suite_or_unparsed_file_never(self) -> None:
        self.based(
            {
                "tools/caller.py": '"""Calls run_check."""\n\nNAME = "run_check"\n\n\nclass Caller:\n'
                '    """Wraps run_check."""\n',
                "tools/test_caller.py": '"""Tests run_check."""\n',
                "tools/broken.py": '"""Calls run_check."""\ndef (\n',
            }
        )
        self.write("tools/sweep.py", SWEEP_CHANGED)
        self.write("docs/guide.md", GUIDE_CHANGED)
        self.write("skills/alpha/SKILL.md", SKILL_CHANGED)
        self.assertEqual(
            [
                "STATEMENT tools/caller.py:1 identifier run_check tools/sweep.py",
                "STATEMENT tools/caller.py:7 identifier run_check tools/sweep.py",
            ],
            self.statements()[1],
        )

    def test_each_swept_place_is_read_and_a_binary_file_is_not(self) -> None:
        stale = "Call `run_check` for one path.\n"
        self.based(
            {
                "README.md": stale,
                "agents/helper.md": stale,
                ".github/guide.md": stale,
                "skills/alpha/references/notes.txt": stale,
                "docs/latin.md": "",
                "docs/blob.dat": "",
            }
        )
        (self.root / "docs" / "latin.md").write_bytes(b"Latin-1 \xe9t\xe9: call `run_check`.\n")
        (self.root / "docs" / "blob.dat").write_bytes(b"\0call run_check\n")
        git(self.root, "commit", "--quiet", "-am", "bytes")
        git(self.root, "push", "--quiet", "origin", "HEAD:main")
        self.write("tools/sweep.py", SWEEP_SCRIPT.replace("run_check", "run_checks"))
        self.assertEqual(
            [
                "STATEMENT .github/guide.md:1 identifier run_check tools/sweep.py",
                "STATEMENT README.md:1 identifier run_check tools/sweep.py",
                "STATEMENT agents/helper.md:1 identifier run_check tools/sweep.py",
                "STATEMENT docs/guide.md:7 identifier run_check tools/sweep.py",
                "STATEMENT docs/latin.md:1 identifier run_check tools/sweep.py",
                "STATEMENT skills/alpha/SKILL.md:3 identifier run_check tools/sweep.py",
                "STATEMENT skills/alpha/references/notes.txt:1 identifier run_check tools/sweep.py",
            ],
            self.statements()[1],
        )

    def test_only_a_python_file_s_docstring_lines_state_one_wherever_its_suites_sit(self) -> None:
        self.based(
            {
                "test_root.py": '"""Tests run_check."""\n',
                "tools/after.py": '"""Sweeps."""\nNAME = "run_check"\n',
                "tools/assigned.py": 'NAME = "run_check"\n',
                "tools/multi.py": '"""Sweeps.\n\nCalls run_check.\n"""\n',
                "tools/notes.py": '"""Notes."""\n',
                "tools/sub/test_nested.py": '"""Tests run_check."""\n',
                "tools/viewer.py": '"""Shows run_check."""\n',
            }
        )
        self.write("tools/sweep.py", SWEEP_CHANGED)
        self.write("docs/guide.md", GUIDE_CHANGED)
        self.write("skills/alpha/SKILL.md", SKILL_CHANGED)
        self.write("tools/notes.py", '"""Notes: run_check is now run_checks."""\n')
        self.assertEqual(
            [
                "STATEMENT tools/multi.py:3 identifier run_check tools/sweep.py",
                "STATEMENT tools/viewer.py:1 identifier run_check tools/sweep.py",
            ],
            self.statements()[1],
        )

    def test_a_word_the_changed_script_still_holds_is_no_statement(self) -> None:
        # The docstring still says the script prints NOT_READY, so dropping one print of it removes no statement.
        self.write("tools/sweep.py", SWEEP_SCRIPT.replace('print(f"NOT_READY {path}")', 'print(f"done {path}")'))
        self.assertEqual([], self.statements()[1])

    def test_a_statement_no_swept_file_holds_prints_none_and_passes(self) -> None:
        self.based({"tools/lonely.py": "def lonely_helper():\n    return 0\n"})
        self.write("tools/lonely.py", "def solo_helper():\n    return 0\n")
        code, found, rest = self.statements()
        self.assertEqual((0, [], "READY"), (code, found, rest[-1]))

    def test_a_renamed_file_s_old_path_a_document_states_is_named(self) -> None:
        git(self.root, "mv", "tools/sweep.py", "tools/sweeper.py")
        git(self.root, "commit", "--quiet", "-m", "rename")
        found = self.statements()[1]
        self.assertIn("STATEMENT docs/guide.md:3 path tools/sweep.py tools/sweeper.py", found)
        self.assertIn("STATEMENT skills/alpha/SKILL.md:3 path tools/sweep.py tools/sweeper.py", found)

    def test_a_fixture_s_change_states_nothing(self) -> None:
        # A fixture is another repository's tree a test reads: what it stops printing is no statement of this one's.
        self.based(
            {
                "tests/fixtures/repo/tools/planted.py": 'print("PLANTED_WORD")\n',
                "docs/fixtures.md": "`planted.py` prints PLANTED_WORD.\n",
            }
        )
        self.write("tests/fixtures/repo/tools/planted.py", 'print("OTHER_WORD")\n')
        self.assertEqual([], self.statements()[1])

    def test_a_deleted_script_s_statements_are_each_named_where_a_document_keeps_them(self) -> None:
        # A deleted file's new text is empty, so each option and word its removed lines held is a statement.
        git(self.root, "rm", "--quiet", "tools/sweep.py")
        found = [line for line in self.statements()[1] if line.startswith("STATEMENT docs/guide.md:")]
        self.assertEqual(
            [
                "STATEMENT docs/guide.md:3 path tools/sweep.py tools/sweep.py",
                "STATEMENT docs/guide.md:3 option --dry-run tools/sweep.py",
                "STATEMENT docs/guide.md:5 exit 3 tools/sweep.py",
                "STATEMENT docs/guide.md:5 word NOT_READY tools/sweep.py",
                "STATEMENT docs/guide.md:7 identifier run_check tools/sweep.py",
            ],
            found,
        )

    def test_a_path_the_diff_reader_refuses_is_named_unswept(self) -> None:
        diff = "diff --git a/x b/x\nrename from ../outside.py\nrename to tools/inside.py\n"
        diff += "diff --git a/tools/sweep.py b/tools/sweep.py\n--- a/tools/sweep.py\n+++ b/tools/sweep.py\n"
        diff += "@@ -14 +14 @@\n-def run_check(parser, path):\n+def run_checks(parser, path):\n"
        with mock.patch.object(local_checks, "change_diff", return_value=diff):
            code, lines = self.run_script()
        self.assertEqual(0, code)
        self.assertEqual(
            [
                self.base_line(),
                "UNSWEPT ../outside.py a path the diff reader refuses, so its statements were not read",
                "STATEMENT docs/guide.md:7 identifier run_check tools/sweep.py",
                "STATEMENT skills/alpha/SKILL.md:3 identifier run_check tools/sweep.py",
            ],
            lines[:4],
        )

    def test_a_file_whose_path_a_line_cannot_print_as_it_is_is_named_unswept_never_a_statement(self) -> None:
        # The agent edits the file a STATEMENT names by its printed path, which would name another file.
        stale = "Call `run_check` for one path.\n"
        # A file the sweep reads but finds no such line in, as in code outside a docstring, needs nothing, and two
        # spaces print as they are.
        hidden = "docs/zero" + chr(0x200D) + "width.md"
        quiet = "tools/quiet" + chr(0x200D) + "file.py"
        # A stale file sorting after the unprintable one is still swept.
        files = {hidden: stale, quiet: "run_check()\n", "docs/kept.md": stale, "docs/two  spaces.md": stale}
        self.based({**files, "docs/zzz.md": stale})
        self.write("tools/sweep.py", SWEEP_SCRIPT.replace("run_check", "run_checks"))
        code, found, rest = self.statements()
        self.assertEqual(0, code)
        self.assertIn("STATEMENT docs/kept.md:1 identifier run_check tools/sweep.py", found)
        self.assertIn("STATEMENT docs/two  spaces.md:1 identifier run_check tools/sweep.py", found)
        self.assertIn("STATEMENT docs/zzz.md:1 identifier run_check tools/sweep.py", found)
        self.assertEqual([], [line for line in found if "zero" in line or "quiet" in line])
        self.assertEqual(
            [
                "UNSWEPT docs/zero" + chr(92) + "u200dwidth.md holds a line that may state what the change renamed or "
                "removed, but its path holds a character a line shows only as a space or an escape, or ends in "
                "whitespace a line drops, so no STATEMENT can name it"
            ],
            [line for line in rest if line.startswith("UNSWEPT ")],
        )

    def test_a_diff_git_cannot_give_is_a_failure_before_any_run(self) -> None:
        def runner(command: Sequence[str], timeout: float) -> GitResult:
            if "--merge-base" in command:
                raise GitError("fatal: no merge base", kind="git", returncode=128)
            return subprocess_runner(command, timeout)

        code, lines = self.run_script(git_client=GitClient(runner=runner))
        self.assertEqual((1, "FAILED git diff: fatal: no merge base"), (code, lines[-1]))
        self.assertEqual([], self.runs)

    def test_a_search_git_cannot_run_is_a_failure_before_any_run(self) -> None:
        self.write("tools/sweep.py", SWEEP_CHANGED)

        given: list[bytes] = []

        def input_runner(command: Sequence[str], timeout: float, *, input_bytes: bytes) -> GitResult:
            if "grep" in command:
                given.append(input_bytes)
                raise GitError("fatal: bad pathspec", kind="git", returncode=128)
            return subprocess_runner(command, timeout, input_bytes=input_bytes)

        code, lines = self.run_script(git_client=GitClient(input_runner=input_runner))
        self.assertEqual((1, "FAILED git grep: fatal: bad pathspec"), (code, lines[-1]))
        self.assertEqual([], self.runs)
        # The search terms reach git grep on its stdin, one fixed string a line, so no command line limits them: the
        # identifier's own text, and the script's name for its option, word, and exit code.
        self.assertEqual([b"run_check\nsweep.py\n"], given)

    def test_a_changed_file_it_cannot_read_is_a_failure_before_any_run(self) -> None:
        self.write("tools/sweep.py", SWEEP_CHANGED)
        read_bytes = Path.read_bytes

        def unreadable(path: Path) -> bytes:
            if path.name == "sweep.py":
                raise PermissionError(13, "Permission denied", str(path))
            return read_bytes(path)

        with mock.patch.object(Path, "read_bytes", autospec=True, side_effect=unreadable):
            code, lines = self.run_script()
        self.assertEqual(1, code)
        self.assertRegex(lines[-1], r'^FAILED cannot read ".*sweep\.py": .*Permission denied')
        self.assertEqual([], self.runs)

    def test_a_hunk_header_past_any_file_is_a_failure_before_any_run(self) -> None:
        diff = "diff --git a/tools/sweep.py b/tools/sweep.py\n--- a/tools/sweep.py\n+++ b/tools/sweep.py\n"
        diff += "@@ -1 +12345678901 @@\n-def run_check():\n"
        with mock.patch.object(local_checks, "change_diff", return_value=diff):
            code, lines = self.run_script()
        self.assertEqual(1, code)
        self.assertEqual(
            "FAILED git diff: a hunk header numbers its lines past any file's: @@ -1 +12345678901 @@", lines[-1]
        )
        self.assertEqual([], self.runs)


class OutputTests(unittest.TestCase):
    def test_each_run_writes_to_this_process_s_standard_output(self) -> None:
        stream: IO[bytes] = local_checks.output_stream()
        self.assertIs(sys.stdout.buffer, stream)
