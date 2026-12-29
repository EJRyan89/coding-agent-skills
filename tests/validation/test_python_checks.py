"""Fixture tests for tests/validation/python_checks.py.

Each policy fails on a violating input and passes on a conforming one.
"""

from __future__ import annotations

import ast
import contextlib
import copy
import importlib
import json
import os
import re
import sys
import tempfile
import tomllib
import unittest
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, get_args, override
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import folder_walk
import git_client
import github_client
import pdf_tool
import python_checks
import python_reader
import review_vocabularies
import skill_scripts
import toolchain
import validation_support
from call_tables import TEXT_OPENERS, TextOpener
from job_selection import all_jobs
from python_checks import (
    BLIND_EXCEPT_CEILING,
    CEILING_REMEDIES,
    CEILINGS,
    CLAIM_ROOTS,
    FORMAT_ROOTS,
    blind_except_noqa,
    ceiling_noqa,
    claim_files,
    claim_omissions,
    claim_roots,
    comments,
    ctypes_declaration_problems,
    discarded_result_problems,
    gh_limit_problems,
    git_answered_problems,
    git_separator_problems,
    int_parse_problems,
    issue_numbers_in_comments,
    link_test_problems,
    mypy_path_problems,
    mypy_type_check,
    noqa_without_reason,
    output_split_problems,
    python_suppression_problems,
    ratchet_problems,
    reason_problems,
    ruff_format_check,
    ruff_lint_check,
    stated_exit_problems,
    strict_area_problems,
    time_option_problems,
    type_check_skill_roots,
    type_check_skipped_problems,
    type_ignore_without_reason,
)
from toolchain import PREREQUISITES, find_mypy, missing_prerequisites
from validation_support import (
    REPOSITORY_ROOT,
    SKILLS_ROOT,
    CallableResolver,
    relative,
    scope_problems,
    write_fixture_tree,
)

from deployer import journal, platform_support, report

# Each closed vocabulary, a member of it and a misspelling of that member, and a site that takes one, as a program the
# type check reads writes it.
VOCABULARIES = (
    (git_client.GitErrorKind, "not_repository", "not_a_repository", 'GitError("failed", kind={})'),
    (github_client.GitHubErrorKind, "rate_limit", "rate_limited", 'GitHubError("failed", kind={})'),
    (folder_walk.NotEnteredKind, "nested-checkout", "nested_checkout", 'NotEntered(Path("folder"), {}, "why")'),
    (pdf_tool.PdfProvider, "Poppler", "poppler", "PdfIdentity({}, (26, 10, 0))"),
    (report.Action, "INSTALL", "INSTAL", 'PlanEntry("alpha", SKILL, "absent", {})'),
    (journal.Op, "preserve", "restore", "op: journal.Op = {}"),
    (review_vocabularies.Severity, "SHOULD_FIX", "SHOULD FIX", "SEVERITY_RANK[{}]"),
    (review_vocabularies.Verdict, "CHANGES_REQUESTED", "CHANGES REQUESTED", "verdict: Verdict = {}"),
    (review_vocabularies.Disposition, "unable_to_verify", "unverified", "LEDGER_STATES[{}]"),
    (review_vocabularies.LedgerState, "unverified", "unable_to_verify", "state: LedgerState = {}"),
    (
        review_vocabularies.DispatchMode,
        "copilot-host",
        "copilot",
        'negotiate_capabilities("claude-code", [], dispatch={})',
    ),
)
VOCABULARY_IMPORTS = (
    "from pathlib import Path",
    "from deployer import journal",
    "from deployer.kinds import SKILL",
    "from deployer.plan import PlanEntry",
    "from folder_walk import NotEntered",
    "from git_client import GitError",
    "from github_client import GitHubError",
    "from pdf_tool import PdfIdentity",
    "from review_runtime import negotiate_capabilities",
    "from review_vocabularies import LEDGER_STATES, SEVERITY_RANK, LedgerState, Verdict",
)


class ClaimScopeFixtures(unittest.TestCase):
    def test_the_claim_policies_read_every_validation_program_directly_under_tests(self) -> None:
        # A program directly under tests/ runs in Validation, as tests/run_validation.py does, so the claims hold it;
        # a suite beside it, and a suite's support or fixture below tests/, are what claim_omissions leaves out.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            names = [
                "conftest.py",
                "deploy.py",
                "tests/run_validation.py",
                "tests/known_failure_issues.py",
                "tests/new_program.py",
                "tests/test_new_program.py",
                "tests/deployer/harness.py",
                "tests/fixtures/sample/module.py",
                "tests/validation/policy.py",
            ]
            for name in names:
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text("VALUE = 1\n", encoding="utf-8")
            files = [root / name for name in names]
            self.assertEqual(
                [
                    "conftest.py",
                    "deploy.py",
                    "tests/known_failure_issues.py",
                    "tests/new_program.py",
                    "tests/run_validation.py",
                    "tests/validation/policy.py",
                ],
                [path.relative_to(root).as_posix() for path in claim_files(root, files)],
            )
            modules = [name for name in names if not name.startswith("tests/test_")]
            self.assertEqual(
                [], scope_problems("the claim policies", modules, claim_roots(root, files), claim_omissions())
            )
            self.assertNotIn("tests/run_validation.py", CLAIM_ROOTS)


class PythonChecksFixtures(unittest.TestCase):
    @override
    def setUp(self) -> None:
        super().setUp()
        # The fixtures name Windows' install commands on every platform; test_platform_support pins each platform's.
        patcher = mock.patch.object(platform_support, "INSTALL_HINTS", platform_support.WINDOWS_INSTALL_HINTS)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_format_check_names_an_unformatted_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "pyproject.toml").write_text("[tool.ruff]\nline-length = 120\n", encoding="utf-8")
            (root / "clean.py").write_text('x = {"a": 1}\n', encoding="utf-8")
            ruff_format_check(root, ["clean.py"])
            (root / "module.py").write_text("x = {  'a':1 }\n", encoding="utf-8")
            with self.assertRaises(AssertionError) as raised:
                ruff_format_check(root, ["clean.py", "module.py"])
            message = str(raised.exception)
            self.assertRegex(message, r"(?m)^module\.py:\d+:\d+: unformatted: File would be reformatted$")
            self.assertNotRegex(message, r"(?m)^clean\.py:")
            self.assertEqual([], sorted(path.name for path in root.iterdir() if path.name.startswith(".")))
            self.assertIn("python -m ruff format", message)

    def test_format_check_covers_every_python_root(self) -> None:
        self.assertEqual(
            ("deployer", "tools", "tests", "skills", ".claude/skills", "deploy.py", "conftest.py"), FORMAT_ROOTS
        )
        self.assertIn("static format check (ruff format --check)", [job.name for job in all_jobs()])

    def test_lint_check_names_an_unused_import(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "pyproject.toml").write_text('[tool.ruff.lint]\nselect = ["F"]\n', encoding="utf-8")
            (root / "clean.py").write_text("import os\n\nprint(os.sep)\n", encoding="utf-8")
            ruff_lint_check(root, ["clean.py"])
            (root / "module.py").write_text("import os\n", encoding="utf-8")
            with self.assertRaises(AssertionError) as raised:
                ruff_lint_check(root, ["clean.py", "module.py"])
            message = str(raised.exception)
            self.assertRegex(message, r"(?m)^module\.py:1:8: F401 ")
            self.assertNotRegex(message, r"(?m)^clean\.py:")
            self.assertEqual([], sorted(path.name for path in root.iterdir() if path.name.startswith(".")))
            self.assertIn("python -m ruff check --fix", message)

    def test_ruff_checks_a_file_an_ignore_file_outside_the_repository_names(self) -> None:
        # Given a folder, ruff passes over a file an ignore file names: a .ignore above the repository, or the global
        # gitignore in the user's configuration folder, which ruff reads inside a git repository.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "repository"
            write_fixture_tree(
                root, {"pyproject.toml": '[tool.ruff.lint]\nselect = ["F"]\n', "pkg/module.py": "x = {  'a':1 }\n"}
            )
            (root / ".git").mkdir()
            (root / "pkg" / "lint.py").write_text("import os\n", encoding="utf-8")
            configuration = Path(directory) / "configuration"
            write_fixture_tree(configuration, {"git/ignore": "module.py\nlint.py\n"})
            cases = {
                ".ignore above": (Path(directory) / ".ignore", {}),
                "global gitignore": (None, {"XDG_CONFIG_HOME": str(configuration)}),
            }
            for case, (ignore, environment) in cases.items():
                if ignore is not None:
                    ignore.write_text("module.py\nlint.py\n", encoding="utf-8")
                for check, named in ((ruff_format_check, "module.py"), (ruff_lint_check, "lint.py:1:8: F401")):
                    with self.subTest(case=case, check=check.__name__):
                        with mock.patch.dict(os.environ, environment), self.assertRaises(AssertionError) as raised:
                            check(root, ["pkg"])
                        self.assertIn(named, str(raised.exception).replace("\\", "/"))
                if ignore is not None:
                    ignore.unlink()

    def test_type_check_resolves_no_import_through_mypypath(self) -> None:
        # mypy resolves an import through MYPYPATH ahead of mypy_path, so a stub there would stand in for the module.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "repository"
            write_fixture_tree(
                root,
                {
                    "pyproject.toml": '[tool.mypy]\nmypy_path = ["$MYPY_CONFIG_FILE_DIR/lib"]\n',
                    "lib/helper.py": "def answer() -> int:\n    return 42\n",
                    "pkg/module.py": "import helper\n\nx: str = helper.answer()\n",
                },
            )
            stubs = Path(directory) / "stubs"
            write_fixture_tree(stubs, {"helper.pyi": "from typing import Any\n\ndef answer() -> Any: ...\n"})
            with mock.patch.dict(os.environ, {"MYPYPATH": str(stubs)}), self.assertRaises(AssertionError) as raised:
                mypy_type_check(root / "pkg", ["module.py"], root / "pyproject.toml")
            self.assertIn("module.py:3: error: Incompatible types in assignment", str(raised.exception))

    def test_lint_lets_the_regression_suites_assert_and_no_shipped_module(self) -> None:
        refused = [
            "deploy.py",
            "conftest.py",
            "deployer/module.py",
            "tools/module.py",
            "skills/alpha/scripts/helper.py",
            "skills/alpha/test_beside_scripts.py",
            ".claude/skills/beta/scripts/helper.py",
        ]
        allowed = [
            "tests/test_top.py",
            "tests/validation/policy.py",
            "tests/deployer/test_deep.py",
            "skills/alpha/scripts/test_alpha.py",
            ".claude/skills/beta/scripts/test_beta.py",
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            # The repository's own configuration, so the fixture holds the globs ruff reads, not a copy of them.
            (root / "pyproject.toml").write_bytes((REPOSITORY_ROOT / "pyproject.toml").read_bytes())
            for name in refused + allowed:
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text("def check(value: int) -> None:\n    assert value\n", encoding="utf-8")
            ruff_lint_check(root, allowed)
            with self.assertRaises(AssertionError) as raised:
                ruff_lint_check(root, refused + allowed)
            named = re.findall(r"(?m)^(\S+?):2:5: S101 ", str(raised.exception).replace("\\", "/"))
            self.assertEqual(sorted(refused), sorted(named))

    def test_lint_check_covers_every_python_root(self) -> None:
        jobs = {job.name: job for job in all_jobs()}
        self.assertIn("static lint check (ruff check)", jobs)
        with mock.patch.object(python_checks, "ruff_lint_check") as lint:
            jobs["static lint check (ruff check)"].run()
        lint.assert_called_once_with(
            REPOSITORY_ROOT, ["deployer", "tools", "tests", "skills", ".claude/skills", "deploy.py", "conftest.py"]
        )

    def test_missing_mypy_is_reported_with_the_install_command(self) -> None:
        self.assertIn(("mypy", "mypy", find_mypy), PREREQUISITES)
        with (
            mock.patch.object(platform_support, "find_on_path", return_value=None),
            mock.patch.object(platform_support, "find_executable", return_value=None),
        ):
            self.assertIsNone(find_mypy())
        self.assertEqual(
            [
                "  - mypy: python -m pip install --require-hashes --only-binary :all: -r "
                "requirements/requirements-dev.txt"
            ],
            missing_prerequisites((("mypy", "mypy", lambda: None),)),
        )
        with (
            mock.patch.object(python_checks, "find_mypy", return_value=None),
            self.assertRaises(AssertionError) as raised,
        ):
            mypy_type_check(REPOSITORY_ROOT, ["deploy.py"], REPOSITORY_ROOT / "pyproject.toml")
        self.assertIn(
            "mypy was not found: python -m pip install --require-hashes --only-binary :all: -r "
            "requirements/requirements-dev.txt",
            str(raised.exception),
        )

    def test_type_check_names_a_wrong_return_type(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            configuration = root / "pyproject.toml"
            configuration.write_text('[tool.mypy]\npython_version = "3.14"\n', encoding="utf-8")
            (root / "clean.py").write_text("def answer() -> int:\n    return 42\n", encoding="utf-8")
            mypy_type_check(root, ["clean.py"], configuration)
            (root / "module.py").write_text('def answer() -> int:\n    return "42"\n', encoding="utf-8")
            with self.assertRaises(AssertionError) as raised:
                mypy_type_check(root, ["clean.py", "module.py"], configuration)
            message = str(raised.exception)
            # mypy ends its lines with CRLF on Windows, and `$` does not match before a carriage return.
            named = r"(?m)^module\.py:2: error: Incompatible return value type .*\[return-value\]\r?$"
            self.assertRegex(message, named)
            self.assertNotRegex(message, r"(?m)^clean\.py:")
            self.assertIn("type: ignore[<code>]", message)
            # No cache or other state is written into the checked tree.
            self.assertEqual([], sorted(path.name for path in root.iterdir() if path.name.startswith(".")))

    def test_type_check_caches_in_a_folder_of_its_own_that_ends_with_it(self) -> None:
        seen: list[tuple[Path, bool]] = []

        def record(arguments: list[str], environment: dict[str, str], cwd: Path) -> None:
            cache = Path(arguments[arguments.index("--cache-dir") + 1])
            seen.append((cache, cache.is_dir()))

        with (
            mock.patch.dict("os.environ", {"VALIDATION_MYPY_CACHE": ""}),
            mock.patch.object(python_checks, "find_mypy", return_value="mypy"),
            mock.patch.object(toolchain, "run_process", side_effect=record),
        ):
            for _ in range(2):
                mypy_type_check(REPOSITORY_ROOT, ["deploy.py"], REPOSITORY_ROOT / "pyproject.toml")
        # A real folder, never the null device, outside the tree, made for the check and removed after it.
        self.assertEqual([True, True], [existed for _, existed in seen])
        self.assertNotEqual(seen[0][0], seen[1][0])
        for cache, _ in seen:
            self.assertFalse(cache.is_relative_to(REPOSITORY_ROOT))
            self.assertFalse(cache.exists())

    def test_type_checks_cache_under_the_named_folder_one_folder_each(self) -> None:
        commands: list[list[str]] = []
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "mypy cache"
            with (
                mock.patch.dict("os.environ", {"VALIDATION_MYPY_CACHE": str(root)}),
                mock.patch.object(python_checks, "find_mypy", return_value="mypy"),
                mock.patch.object(
                    toolchain,
                    "run_process",
                    side_effect=lambda arguments, environment, cwd: commands.append(arguments),
                ),
            ):
                checks = [job for job in all_jobs() if job.name.startswith("static type check (mypy")]
                for _ in range(2):
                    for job in checks:
                        job.run()
            caches = [Path(command[command.index("--cache-dir") + 1]) for command in commands]
            first, second = caches[: len(checks)], caches[len(checks) :]
            # Each check, the mypy processes the pool runs at once among them, has its own folder under the root,
            # and finds the same one at the next run, which is how a restored cache is read again.
            self.assertEqual(len(checks), len(set(first)))
            self.assertEqual({root}, {cache.parent for cache in first})
            self.assertEqual(first, second)
            with (
                mock.patch.dict("os.environ", {"VALIDATION_MYPY_CACHE": "relative/cache"}),
                mock.patch.object(python_checks, "find_mypy", return_value="mypy"),
                self.assertRaises(AssertionError) as raised,
            ):
                mypy_type_check(REPOSITORY_ROOT, ["deploy.py"], REPOSITORY_ROOT / "pyproject.toml")
            self.assertIn("VALIDATION_MYPY_CACHE must be an absolute path, not 'relative/cache'", str(raised.exception))

    def test_a_warm_cache_names_the_same_errors_as_a_cold_one(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "tree"
            root.mkdir()
            configuration = root / "pyproject.toml"
            configuration.write_text('[tool.mypy]\npython_version = "3.14"\n', encoding="utf-8")
            (root / "module.py").write_text('def answer() -> int:\n    return "42"\n', encoding="utf-8")
            cache = Path(directory) / "cache"
            messages = []
            with mock.patch.dict("os.environ", {"VALIDATION_MYPY_CACHE": str(cache)}):
                for _ in range(2):
                    with self.assertRaises(AssertionError) as raised:
                        mypy_type_check(root, ["module.py"], configuration)
                    messages.append(re.findall(r"(?m)^module\.py:.*$", str(raised.exception)))
                    self.assertTrue(any(cache.iterdir()), "mypy wrote its cache under the named folder")
            self.assertEqual(1, len(messages[0]))
            self.assertEqual(messages[0], messages[1])
            self.assertEqual(["module.py", "pyproject.toml"], sorted(path.name for path in root.iterdir()))

    def test_a_named_platform_is_given_to_mypy_and_keeps_a_cache_of_its_own(self) -> None:
        commands: list[list[str]] = []
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "mypy cache"
            with (
                mock.patch.object(python_checks, "find_mypy", return_value="mypy"),
                mock.patch.object(
                    toolchain,
                    "run_process",
                    side_effect=lambda arguments, environment, cwd: commands.append(arguments),
                ),
            ):
                for platform in ("", "win32", "linux"):
                    variables = {"VALIDATION_MYPY_CACHE": str(root), "VALIDATION_MYPY_PLATFORM": platform}
                    with mock.patch.dict("os.environ", variables):
                        mypy_type_check(REPOSITORY_ROOT, ["deploy.py"], REPOSITORY_ROOT / "pyproject.toml", strict=True)
        native, windows, linux = commands
        self.assertNotIn("--platform", native)
        self.assertEqual(["--strict", "--platform", "win32", "deploy.py"], windows[-4:])
        self.assertEqual(["--strict", "--platform", "linux", "deploy.py"], linux[-4:])
        caches = [command[command.index("--cache-dir") + 1] for command in commands]
        # A platform's run never reads another's cache, and the native run's folder is the one it had before.
        self.assertEqual(3, len(set(caches)))
        self.assertEqual(
            str(python_checks.mypy_cache_directory(root, REPOSITORY_ROOT, ["deploy.py"], strict=True)), caches[0]
        )

    def test_a_platform_validation_does_not_support_is_refused_by_the_variable_s_name(self) -> None:
        for platform in ("windows", "Win32", " win32"):
            with (
                self.subTest(platform=platform),
                mock.patch.dict("os.environ", {"VALIDATION_MYPY_PLATFORM": platform}),
                mock.patch.object(python_checks, "find_mypy", return_value="mypy"),
                mock.patch.object(toolchain, "run_process") as started,
                self.assertRaises(AssertionError) as raised,
            ):
                mypy_type_check(REPOSITORY_ROOT, ["deploy.py"], REPOSITORY_ROOT / "pyproject.toml")
            started.assert_not_called()
            self.assertIn(
                f"VALIDATION_MYPY_PLATFORM must name one of darwin, linux, win32, not {platform!r}",
                str(raised.exception),
            )

    def test_a_check_for_windows_names_an_error_only_windows_reports_on_any_platform(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            configuration = root / "pyproject.toml"
            configuration.write_text('[tool.mypy]\npython_version = "3.14"\n', encoding="utf-8")
            (root / "module.py").write_text('import os\n\nos.mkfifo("pipe")\n', encoding="utf-8")
            with mock.patch.dict("os.environ", {"VALIDATION_MYPY_PLATFORM": "linux"}):
                mypy_type_check(root, ["module.py"], configuration)
            with (
                mock.patch.dict("os.environ", {"VALIDATION_MYPY_PLATFORM": "win32"}),
                self.assertRaises(AssertionError) as raised,
            ):
                mypy_type_check(root, ["module.py"], configuration)
            self.assertRegex(str(raised.exception), r'(?m)^module\.py:3: error: Module has no attribute "mkfifo"')
            self.assertIn("checked as on win32", str(raised.exception))

    def test_type_check_in_strict_mode_names_an_error_only_strict_mode_reports(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            configuration = root / "pyproject.toml"
            configuration.write_text('[tool.mypy]\npython_version = "3.14"\n', encoding="utf-8")
            (root / "module.py").write_text("def answer(value):\n    return value\n", encoding="utf-8")
            mypy_type_check(root, ["module.py"], configuration)
            with self.assertRaises(AssertionError) as raised:
                mypy_type_check(root, ["module.py"], configuration, strict=True)
            named = r"(?m)^module\.py:1: error: Function is missing a type annotation .*\[no-untyped-def\]\r?$"
            self.assertRegex(str(raised.exception), named)

    def test_type_check_runs_once_per_root(self) -> None:
        configuration = REPOSITORY_ROOT / "pyproject.toml"
        with mock.patch.object(python_checks, "mypy_type_check") as check:
            jobs = {job.name: job for job in all_jobs()}
            core = "static type check (mypy deployer, tools, deploy.py, tests, conftest.py)"
            self.assertIn(core, jobs)
            jobs[core].run()
            check.assert_called_once_with(
                REPOSITORY_ROOT, ["deployer", "tools", "deploy.py", "tests", "conftest.py"], configuration, strict=False
            )
            # A strict root of those also runs alone in strict mode, from the repository root, and the run above is
            # kept as it was. The strict roots are pinned as literals.
            strict_roots = ("deployer", "tools", "deploy.py", "tests", "conftest.py")
            self.assertEqual(
                {f"static type check (mypy --strict {top})" for top in strict_roots},
                {name for name in jobs if name.startswith("static type check (mypy --strict ")},
            )
            for top in strict_roots:
                with self.subTest(root=top):
                    check.reset_mock()
                    jobs[f"static type check (mypy --strict {top})"].run()
                    check.assert_called_once_with(REPOSITORY_ROOT, [top], configuration, strict=True)
            # Each skill whose scripts/ holds a module is its own root, checked from inside it as the skill imports.
            roots = type_check_skill_roots()
            self.assertIn(SKILLS_ROOT / "ejryan89-code-review-core" / "scripts", roots)
            # A scripts/ folder of shell scripts alone is no root; every skill here now holds a module, so a fixture
            # tree shows it.
            with tempfile.TemporaryDirectory() as temporary:
                fixture = Path(temporary)
                write_fixture_tree(
                    fixture,
                    {
                        "skills/python-skill/SKILL.md": "---\nname: python-skill\n---\n",
                        "skills/python-skill/scripts/tool.py": "",
                        "skills/shell-skill/SKILL.md": "---\nname: shell-skill\n---\n",
                        "skills/shell-skill/scripts/run.sh": "",
                    },
                )
                self.assertEqual([fixture / "skills" / "python-skill" / "scripts"], type_check_skill_roots(fixture))
            for root in roots:
                name = f"static type check (mypy {relative(root)})"
                with self.subTest(root=name):
                    check.reset_mock()
                    jobs[name].run()
                    # The strict skills, pinned as literals, run in strict mode under the names they always had.
                    strict = relative(root) in {
                        "skills/ejryan89-skill-core/scripts",
                        "skills/audit-ai-config/scripts",
                        "skills/audit-skill/scripts",
                        "skills/curate-agent-memory/scripts",
                        "skills/dotnet-dependencies/scripts",
                        "skills/dotnet-format/scripts",
                        "skills/ejryan89-code-review-core/scripts",
                        "skills/flag-review-finding/scripts",
                        "skills/github-activity-report/scripts",
                        "skills/repo-cleanup/scripts",
                        "skills/review-document/scripts",
                        "skills/review-insights/scripts",
                        "skills/update-coding-agent-skills/scripts",
                        "skills/update-pr-dashboard/scripts",
                        ".claude/skills/audit-repository/scripts",
                        ".claude/skills/change-skill/scripts",
                        ".claude/skills/implement-change/scripts",
                        ".claude/skills/review-repository/scripts",
                        ".claude/skills/shepherd-pull-requests/scripts",
                    }
                    check.assert_called_once_with(root, ["."], configuration, strict=strict)

    @unittest.skipIf(
        sys.platform == "win32", "a symbolic link needs a privilege there, and only work on this repository runs this"
    )
    def test_a_type_check_root_that_is_a_link_to_nothing_is_no_root(self) -> None:
        # Nothing can be read through a link to nothing, so it holds no module strict mode would check.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/alpha/SKILL.md": "",
                    "skills/alpha/scripts/run.py": "",
                    "pyproject.toml": '[tool.validation]\nmypy-strict = ["skills/alpha/scripts"]\n',
                },
            )
            (root / "deployer").symlink_to(root / "nowhere", target_is_directory=True)
            self.assertEqual([], strict_area_problems(root, ("skills/alpha/scripts",)))

    def test_the_strict_list_holds_every_root_and_never_loses_one(self) -> None:
        pinned = ("skills/alpha/scripts",)
        files = {
            "skills/alpha/SKILL.md": "",
            "skills/alpha/scripts/run.py": "",
            "skills/beta/SKILL.md": "",
            "skills/beta/scripts/run.py": "",
            "deployer/__init__.py": "",
        }
        complete = '"skills/alpha/scripts", "skills/beta/scripts", "deployer"'

        def problems(table: str) -> list[str]:
            with tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                write_fixture_tree(root, {**files, "pyproject.toml": table})
                return strict_area_problems(root, pinned)

        # Every root the tree has, the skills' scripts and the roots checked together, is listed.
        self.assertEqual([], problems(f"[tool.validation]\nmypy-strict = [{complete}]\n"))
        # A root the others are checked with may be listed before the tree has it.
        self.assertEqual([], problems(f'[tool.validation]\nmypy-strict = [{complete}, "deploy.py"]\n'))
        # A pinned area removed fails, however the rest of the list is left.
        removed = (
            "pyproject.toml: [tool.validation] mypy-strict lacks skills/alpha/scripts, which is checked in strict "
            "mode; an area joins the list and never leaves it, so fix the errors strict mode reports instead"
        )
        self.assertEqual([removed], problems('[tool.validation]\nmypy-strict = ["skills/beta/scripts", "deployer"]\n'))

        # A root the list does not name, such as a new skill's scripts, fails until it is listed.
        def unlisted(area: str) -> str:
            return (
                f"pyproject.toml: [tool.validation] mypy-strict lacks {area}, a type-check root; every root is "
                "checked in strict mode, so list it and fix the errors strict mode reports there"
            )

        self.assertEqual(
            [unlisted("skills/beta/scripts")],
            problems('[tool.validation]\nmypy-strict = ["skills/alpha/scripts", "deployer"]\n'),
        )
        self.assertEqual(
            [removed, unlisted("deployer"), unlisted("skills/beta/scripts")],
            problems("[tool.validation]\nmypy-strict = []\n"),
        )
        # A list that is missing or holds anything but paths is refused whole.
        malformed = ["pyproject.toml: [tool.validation] mypy-strict must be a list of paths from the repository root"]
        for table in (
            "",
            "[tool.validation]\n",
            '[tool.validation]\nmypy-strict = "skills/alpha/scripts"\n',
            '[tool.validation]\nmypy-strict = ["skills/alpha/scripts", 1]\n',
        ):
            with self.subTest(table=table):
                self.assertEqual(malformed, problems(table))
        # An area that is no type-check root could not be checked in strict mode, such as a folder below a root or a
        # skill with no scripts, and an area is named once.
        self.assertEqual(
            [
                "pyproject.toml: [tool.validation] mypy-strict names deployer/sub, which is no root validation "
                "type-checks",
                "pyproject.toml: [tool.validation] mypy-strict names skills/gamma/scripts, which is no root "
                "validation type-checks",
                "pyproject.toml: [tool.validation] mypy-strict names skills/alpha/scripts more than once",
            ],
            problems(
                f'[tool.validation]\nmypy-strict = [{complete}, "deployer/sub", "skills/gamma/scripts", '
                '"skills/alpha/scripts"]\n'
            ),
        )

    def test_type_check_roots_are_the_scripts_of_every_shipped_and_repository_skill(self) -> None:
        files = {
            "skills/module/SKILL.md": "",
            "skills/module/scripts/run.py": "",
            "skills/suites/SKILL.md": "",
            "skills/suites/scripts/test_run.py": "",
            "skills/shell/SKILL.md": "",
            "skills/shell/scripts/test_run.sh": "",
            # A repository skill's scripts are checked like a shipped skill's.
            ".claude/skills/local/SKILL.md": "",
            ".claude/skills/local/scripts/run.py": "",
            # A folder without SKILL.md is no skill, and the skills directory is flat, so neither is one under it.
            "skills/loose/scripts/run.py": "",
            "skills/group/inner/SKILL.md": "",
            "skills/group/inner/scripts/run.py": "",
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, files)
            self.assertEqual(
                [
                    root / "skills/module/scripts",
                    root / "skills/suites/scripts",
                    root / ".claude/skills/local/scripts",
                ],
                type_check_skill_roots(root),
            )

    def test_type_ignore_scan_requires_codes_and_a_reason(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            # The comments are assembled so this file does not carry the comments it tests.
            marker = "# type" + ": ignore"
            (root / "module.py").write_text(
                "\n".join(
                    [
                        f"a = 1  {marker}",
                        f"b = 1  {marker}[misc]",
                        f"c = 1  {marker}  # no codes",
                        f"d = 1  {marker}[misc]  # the stub omits it",
                        f"e = 1  {marker}[misc, arg-type]  # the stub omits both",
                        f'TEXT = "{marker}"',
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            (root / "notes.md").write_text(f"{marker}\n", encoding="utf-8")
            self.assertEqual(
                ["module.py:1", "module.py:2", "module.py:3"],
                type_ignore_without_reason(root, [root / "module.py", root / "notes.md"]),
            )

    def test_the_comment_scanner_reads_comments_and_never_text_in_a_string(self) -> None:
        source = 'x = "# not a comment"  # first\n"""\n# inside a docstring\n"""\n# second\n'
        found = [(token.start[0], token.string) for token in comments(source)]
        self.assertEqual([(1, "# first"), (5, "# second")], found)

    def test_noqa_scan_requires_codes_and_a_reason(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            # The comments are assembled so this file does not carry the comments it tests.
            marker = "# no" + "qa"
            (root / "module.py").write_text(
                "\n".join(
                    [
                        f"import os  {marker}",
                        f"import re  {marker}: F401",
                        f"import io  {marker}: F401 -",
                        f"import sys  {marker}: F401 - imported for its effect",
                        f"import json  {marker}: F401, E402 - kept for the plugin loader",
                        f'TEXT = "{marker}: F401"',
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            (root / "notes.md").write_text(f"{marker}\n", encoding="utf-8")
            self.assertEqual(
                ["module.py:1", "module.py:2", "module.py:3"],
                noqa_without_reason(root, [root / "module.py", root / "notes.md"]),
            )

    def test_ceiling_scan_refuses_a_noqa_for_complexity_or_length(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            marker = "# no" + "qa"
            (root / "module.py").write_text(
                "\n".join(
                    [
                        f"def tangled():  {marker}: C901 - too many branches to split today",
                        f"def long():  {marker}: E501, PLR0915 - generated",
                        f"def both():  {marker}: c901 plr0915 - lower case still counts",
                        f"import sys  {marker}: F401 - imported for its effect",
                        f'TEXT = "{marker}: C901 - in a string"',
                        # A long s names no code, so the codes end before it.
                        f"def odd():  {marker}: \u017f1 C901 - no code",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            self.assertEqual(
                [
                    "module.py:1 suppresses C901; split the function instead",
                    "module.py:2 suppresses PLR0915; split the function instead",
                    "module.py:3 suppresses C901 and PLR0915; split the function instead",
                ],
                ceiling_noqa(root, [root / "module.py"]),
            )

    def test_blind_except_scan_names_each_noqa_that_keeps_one(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            marker = "# no" + "qa"
            (root / "module.py").write_text(
                "\n".join(
                    [
                        f"KEPT = 1  {marker}: BLE001 - the last handler",
                        f"BOTH = 2  {marker}: S110, ble001 - lower case beside another code still counts",
                        f"import sys  {marker}: F401 - imported for its effect",
                        f'TEXT = "{marker}: BLE001 - in a string"',
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            (root / "notes.md").write_text(f"{marker}: BLE001 - not Python\n", encoding="utf-8")
            self.assertEqual(
                ["module.py:1", "module.py:2"], blind_except_noqa(root, [root / "module.py", root / "notes.md"])
            )

    def test_ratchets_hold_each_ceiling_and_the_blind_excepts_at_their_literals_or_lower(self) -> None:
        held = [f"module.py:{line}" for line in range(1, BLIND_EXCEPT_CEILING + 1)]
        self.assertEqual([], ratchet_problems(copy.deepcopy(CEILINGS), held))
        # A value below its literal could rise back to it unrefused, so the literal is lowered with it.
        lowered = {table: {key: ceiling - 1 for key, ceiling in keys.items()} for table, keys in CEILINGS.items()}
        self.assertEqual(
            [
                f"[tool.ruff.lint.{table}] {key} is {ceiling - 1}, below the ratchet's {ceiling}; lower its literal "
                f"in CEILINGS to {ceiling - 1} in the same change"
                for table, keys in CEILINGS.items()
                for key, ceiling in keys.items()
            ]
            + [
                f"{BLIND_EXCEPT_CEILING - 1} noqa comments keep a blind except, below the ratchet's "
                f"{BLIND_EXCEPT_CEILING}; lower BLIND_EXCEPT_CEILING to {BLIND_EXCEPT_CEILING - 1} in the same change"
            ],
            ratchet_problems(lowered, held[1:]),
        )
        # Each ceiling names its own remedy in the refusal.
        self.assertEqual(sorted(key for keys in CEILINGS.values() for key in keys), sorted(CEILING_REMEDIES))
        raised = copy.deepcopy(CEILINGS)
        raised["mccabe"]["max-complexity"] += 1
        raised["pylint"]["max-args"] = True
        raised["pylint"]["max-positional-args"] += 1
        del raised["pylint"]["max-statements"]
        self.assertEqual(
            [
                f"[tool.ruff.lint.mccabe] max-complexity is {CEILINGS['mccabe']['max-complexity'] + 1}; the ratchet "
                f"holds it at {CEILINGS['mccabe']['max-complexity']} or lower, so split the function instead",
                f"[tool.ruff.lint.pylint] max-statements is None; the ratchet holds it at "
                f"{CEILINGS['pylint']['max-statements']} or lower, so split the function instead",
                f"[tool.ruff.lint.pylint] max-args is True; the ratchet holds it at {CEILINGS['pylint']['max-args']} "
                "or lower, so group the arguments that travel together into a dataclass or an options object instead",
                f"[tool.ruff.lint.pylint] max-positional-args is {CEILINGS['pylint']['max-positional-args'] + 1}; the "
                f"ratchet holds it at {CEILINGS['pylint']['max-positional-args']} or lower, so make the later "
                "parameters keyword-only instead",
            ],
            ratchet_problems(raised, held),
        )
        another = [*held, "other.py:9"]
        self.assertEqual(
            [
                f"{BLIND_EXCEPT_CEILING + 1} noqa comments keep a blind except, past the ratchet's "
                f"{BLIND_EXCEPT_CEILING}; catch the exceptions the code expects instead: {', '.join(another)}"
            ],
            ratchet_problems(copy.deepcopy(CEILINGS), another),
        )

    def test_a_python_file_in_a_folder_mypy_passes_over_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            names = [
                "tests/site-packages/a.py",
                "tests/ok/node_modules/b.py",
                "tools/.hidden/c.py",
                "skills/alpha/scripts/__pycache__/d.py",
                # Read by mypy: an ordinary folder, a root's own name, a file named with a dot, and a folder outside
                # every root it checks.
                "tests/ok/e.py",
                "deployer/f.py",
                "skills/alpha/scripts/.g.py",
                "docs/.examples/h.py",
            ]
            write_fixture_tree(root, {"skills/alpha/SKILL.md": "", **dict.fromkeys(names, "")})
            moved = "which mypy passes over, so no type check reads it; move it"
            self.assertEqual(
                [
                    f"skills/alpha/scripts/__pycache__/d.py is in a folder named __pycache__, {moved}",
                    f"tests/ok/node_modules/b.py is in a folder named node_modules, {moved}",
                    f"tests/site-packages/a.py is in a folder named site-packages, {moved}",
                    f"tools/.hidden/c.py is in a folder named .hidden, {moved}",
                ],
                type_check_skipped_problems(root, [root / name for name in names]),
            )

    def test_suppression_scan_refuses_file_and_region_exemptions_and_extra_ruff_configuration(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            # Each comment is assembled so this file does not carry the comments it tests.
            files = {
                "pyproject.toml": "[tool.ruff]\n",
                "skills/alpha/scripts/pyproject.toml": "[tool.ruff]\n",
                "tools/ruff.toml": "line-length = 200\n",
                "tests/.ruff.toml": "line-length = 200\n",
                "skills/alpha/scripts/module.py": "\n".join(
                    [
                        "# my" + "py: ignore-errors",
                        "# ru" + "ff: noqa",
                        "# fla" + "ke8: noqa",
                        "# is" + "ort: skip_file",
                        "TABLE = [1,2]  # f" + "mt: skip",
                        "# f" + "mt: off",
                        "# ya" + "pf: disable",
                        "import sys  # no" + "qa: F401 - imported for its effect",
                        "# ru" + "ff: disable[C901, PLR0915]",
                        "# ru" + "ff: enable[C901, PLR0915]",
                        "# the mypy run and a fmt call are described here, not configured",
                        'TEXT = "# my' + 'py: ignore-errors"',
                        "",
                    ]
                ),
            }
            write_fixture_tree(root, files)
            module = "skills/alpha/scripts/module.py"
            fix = "; fix each finding at its cause"
            self.assertEqual(
                [
                    f"{module}:1 turns a check off with '# my" + f"py:'{fix}",
                    f"{module}:2 turns a check off with '# ru" + f"ff: noqa'{fix}",
                    f"{module}:3 turns a check off with '# fla" + f"ke8: noqa'{fix}",
                    f"{module}:4 turns a check off with '# is" + f"ort: skip_file'{fix}",
                    f"{module}:5 turns a check off with '# f" + f"mt: skip'{fix}",
                    f"{module}:6 turns a check off with '# f" + f"mt: off'{fix}",
                    f"{module}:7 turns a check off with '# ya" + f"pf: disable'{fix}",
                    f"{module}:9 turns a check off with '# ru" + f"ff: disable'{fix}",
                    "skills/alpha/scripts/pyproject.toml configures ruff; pyproject.toml at the repository root is its "
                    "one configuration",
                    "tests/.ruff.toml configures ruff; pyproject.toml at the repository root is its one configuration",
                    "tools/ruff.toml configures ruff; pyproject.toml at the repository root is its one configuration",
                ],
                python_suppression_problems(root, [root / name for name in files]),
            )

    def test_issue_number_scan_reads_comments_and_docstrings_only(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            # Each fixture line is a string literal here, so this file does not carry the citations it tests.
            violating = [
                '"""Pins the lock fix (#12)."""',
                "a = 1  # see #12",
                "# #12's reproduction left the lock behind.",
                "# Issue 12 says why.",
                "def f() -> None:",
                '    """Rejects a quoted path.',
                "",
                '    The reproduction came from #142."""',
                "class C:",
                '    """Kept for issue #7."""',
                "",
            ]
            conforming = [
                '"""Pins the lock fix: a dead holder blocked every review."""',
                "# example/one#12 is reviewed; approved#1 has no comparison.",
                'BODY = "Closes #12"',
                "def f() -> None:",
                '    """Returns the issue numbers in a body."""',
                '    print("#12", "issue 12")',
                "",
            ]
            write_fixture_tree(
                root,
                {
                    "tools/violating.py": "\n".join(violating),
                    "deploy.py": "# Fixed in #3.\n",
                    "skills/one/scripts/conforming.py": "\n".join(conforming),
                    "tests/fixtures/review/base/app.py": "# Fixes #12.\n",
                    "docs/notes.py": "# Fixes #12.\n",
                    "skills/one/SKILL.md": "Fixed in #12.\n",
                },
            )
            files = [path for path in root.rglob("*") if path.is_file()]
            self.assertEqual(
                [
                    "deploy.py:1",
                    "tools/violating.py:1",
                    "tools/violating.py:2",
                    "tools/violating.py:3",
                    "tools/violating.py:4",
                    "tools/violating.py:8",
                    "tools/violating.py:10",
                ],
                issue_numbers_in_comments(root, files),
            )

    def test_missing_ruff_fails_the_lint_check_with_the_install_command(self) -> None:
        with (
            mock.patch.object(python_checks, "find_ruff", return_value=None),
            self.assertRaises(AssertionError) as raised,
        ):
            ruff_lint_check(REPOSITORY_ROOT, ["deploy.py"])
        self.assertIn(
            "ruff was not found: python -m pip install --require-hashes --only-binary :all: -r "
            "requirements/requirements-dev.txt",
            str(raised.exception),
        )

    def test_mypy_path_policy_names_each_missing_and_stale_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "skills" / "user" / "scripts").mkdir(parents=True)
            (root / "skills" / "user" / "SKILL.md").write_text("# user\n", encoding="utf-8")
            sibling = 'sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "core" / "scripts"))\n'
            looked_up = 'sys.path.insert(0, str(sibling_scripts("looked-up")))\n'
            (root / "skills" / "user" / "scripts" / "user.py").write_text(sibling + looked_up, encoding="utf-8")
            # A regression suite is type-checked too, so the directories it puts on sys.path count.
            suite = 'sys.path.insert(0, str(ROOT / "skills" / "suite-only" / "scripts"))\nimport user\n'
            (root / "skills" / "user" / "scripts" / "test_user.py").write_text(suite, encoding="utf-8")
            # Text that only names the call is not one.
            (root / "skills" / "user" / "scripts" / "notes.py").write_text(f"TEXT = {sibling!r}\n", encoding="utf-8")
            # A suite outside a skill's scripts/ that imports a module beside it by its bare name needs its directory.
            (root / "tests" / "suites").mkdir(parents=True)
            (root / "tests" / "suites" / "helper.py").write_text("import os\n", encoding="utf-8")
            (root / "tests" / "suites" / "test_a.py").write_text("import helper\nimport json\n", encoding="utf-8")
            (root / "tests" / "suites" / "test_b.py").write_text("from helper import x\n", encoding="utf-8")
            # A package import from the repository root is not a sibling import.
            (root / "tests" / "other").mkdir()
            (root / "tests" / "other" / "test_c.py").write_text("from tools import x\nimport os\n", encoding="utf-8")
            (root / "pyproject.toml").write_text(
                '[tool.mypy]\nmypy_path = ["$MYPY_CONFIG_FILE_DIR/skills/stale/scripts"]\n', encoding="utf-8"
            )
            self.assertEqual(
                [
                    "pyproject.toml: [tool.mypy] mypy_path lacks $MYPY_CONFIG_FILE_DIR/skills/core/scripts, which "
                    "skills/user/scripts/user.py puts on sys.path",
                    "pyproject.toml: [tool.mypy] mypy_path lacks $MYPY_CONFIG_FILE_DIR/skills/looked-up/scripts, "
                    "which skills/user/scripts/user.py puts on sys.path",
                    "pyproject.toml: [tool.mypy] mypy_path lacks $MYPY_CONFIG_FILE_DIR/skills/suite-only/scripts, "
                    "which skills/user/scripts/test_user.py puts on sys.path",
                    "pyproject.toml: [tool.mypy] mypy_path lacks $MYPY_CONFIG_FILE_DIR/tests/suites, which "
                    "tests/suites/test_a.py imports a module from by its bare name",
                    "pyproject.toml: [tool.mypy] mypy_path names $MYPY_CONFIG_FILE_DIR/skills/stale/scripts, which "
                    "no module puts on sys.path",
                ],
                mypy_path_problems(root, sorted(root.rglob("*"))),
            )

    def test_mypy_path_policy_reads_the_setting_as_the_type_check_runs_do(self) -> None:
        # The policy reads mypy_path through type_check_roots, so a setting the type-check runs refuse, such as an entry
        # not starting from the folder holding pyproject.toml, is refused here too rather than compared as written; a
        # pyproject.toml that sets none names no folder, so each one a module puts on sys.path is missing.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "skills" / "user" / "scripts").mkdir(parents=True)
            suite = 'sys.path.insert(0, str(ROOT / "skills" / "core" / "scripts"))\n'
            (root / "skills" / "user" / "scripts" / "user.py").write_text(suite, encoding="utf-8")
            for setting, expected in (
                (
                    'mypy_path = ["skills/core/scripts"]\n',
                    ["pyproject.toml: [tool.mypy] mypy_path is not a list of paths starting $MYPY_CONFIG_FILE_DIR/"],
                ),
                (
                    'mypy_path = "$MYPY_CONFIG_FILE_DIR/skills/core/scripts"\n',
                    ["pyproject.toml: [tool.mypy] mypy_path is not a list of paths starting $MYPY_CONFIG_FILE_DIR/"],
                ),
                (
                    "strict = true\n",
                    [
                        "pyproject.toml: [tool.mypy] mypy_path lacks $MYPY_CONFIG_FILE_DIR/skills/core/scripts, which "
                        "skills/user/scripts/user.py puts on sys.path"
                    ],
                ),
            ):
                with self.subTest(setting=setting):
                    (root / "pyproject.toml").write_text(f"[tool.mypy]\n{setting}", encoding="utf-8")
                    self.assertEqual(expected, mypy_path_problems(root, sorted(root.rglob("*"))))


def test_the_type_check_refuses_a_misspelled_member_of_each_closed_vocabulary() -> None:
    lines = list(VOCABULARY_IMPORTS)
    misspelled = []
    for vocabulary, member, misspelling, site in VOCABULARIES:
        assert member in get_args(vocabulary)
        assert misspelling not in get_args(vocabulary)
        lines.append(site.format(repr(member)))
        lines.append(site.format(repr(misspelling)))
        misspelled.append(len(lines))
    with pytest.raises(AssertionError) as raised:
        mypy_type_check(REPOSITORY_ROOT, ["-c", "\n".join(lines)], REPOSITORY_ROOT / "pyproject.toml")
    # mypy names a program given with -c as <string>, and ends its lines with CRLF on Windows.
    errors = re.findall(r"(?m)^(.*?):(\d+): error: .*?\r?$", str(raised.value))
    assert [("<string>", line) for line in misspelled] == [(path, int(line)) for path, line in errors]


# Every error code the pinned mypy defines, on by default or not. A code a later release adds fails the test below until
# it is decided, a code a flag gates included, which mypy's table marks on and its off-by-default list leaves out.
MYPY_ERROR_CODES = [
    "abstract",
    "annotation-unchecked",
    "arg-type",
    "assert-type",
    "assignment",
    "attr-defined",
    "await-not-async",
    "call-arg",
    "call-overload",
    "comparison-overlap",
    "deprecated",
    "dict-item",
    "empty-body",
    "exhaustive-match",
    "exit-return",
    "explicit-any",
    "explicit-override",
    "func-returns-value",
    "has-type",
    "ignore-without-code",
    "import",
    "import-not-found",
    "import-untyped",
    "index",
    "list-item",
    "literal-required",
    "maybe-unrecognized-str-typeform",
    "metaclass",
    "method-assign",
    "misc",
    "mutable-override",
    "name-defined",
    "name-match",
    "narrowed-type-not-subtype",
    "no-any-return",
    "no-any-unimported",
    "no-overload-impl",
    "no-redef",
    "no-untyped-call",
    "no-untyped-def",
    "nonetype-type",
    "operator",
    "overload-cannot-match",
    "overload-overlap",
    "override",
    "performance-limit",
    "possibly-undefined",
    "prop-decorator",
    "redundant-cast",
    "redundant-expr",
    "redundant-self",
    "return",
    "return-value",
    "safe-super",
    "str-bytes-safe",
    "str-format",
    "str-unpack",
    "syntax",
    "top-level-await",
    "truthy-bool",
    "truthy-function",
    "truthy-iterable",
    "type-abstract",
    "type-arg",
    "type-var",
    "typeddict-item",
    "typeddict-readonly-mutated",
    "typeddict-unknown-key",
    "unimported-reveal",
    "union-attr",
    "unreachable",
    "untyped-decorator",
    "unused-awaitable",
    "unused-coroutine",
    "unused-ignore",
    "used-before-def",
    "valid-newtype",
    "valid-type",
    "var-annotated",
]

# What a failure of the test below asks for, whichever list it names.
MYPY_CODE_REMEDY = (
    "Try each new code over every root as the static type check runs it, then enable it in pyproject.toml (in "
    "enable_error_code, or by its flag), or record it as declined in the test's recorded table and under \"Considered "
    'and declined" in docs/design.md, naming it in .github/CONTRIBUTING.md\'s "Python checks" too; a code on by '
    "default with no flag needs only its name in MYPY_ERROR_CODES. Drop a code mypy no longer has from every one of "
    "them."
)


def test_every_optional_mypy_code_is_enabled_or_recorded() -> None:
    # Every code the installed mypy leaves off by default is enabled in enable_error_code or named here with where its
    # decision is recorded, and mypy's whole list of codes is MYPY_ERROR_CODES, so a code a new mypy release adds,
    # behind a flag or not, fails until it is decided, and an entry mypy no longer has fails too.
    # test_type_check_configuration_is_pinned pins the flags of unreachable, explicit-any, and no-any-unimported.
    # A regression suite may import mypy: this reads its table of codes and runs no check.
    from mypy import errorcodes

    names = set(errorcodes.error_codes)
    added, gone = sorted(names - set(MYPY_ERROR_CODES)), sorted(set(MYPY_ERROR_CODES) - names)
    assert (added, gone) == ([], []), f"mypy's error codes changed: added {added}, gone {gone}. {MYPY_CODE_REMEDY}"
    configuration = tomllib.loads((REPOSITORY_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["mypy"]
    recorded = {
        # --strict sets warn_unused_ignores, and every root has a run of its own with --strict.
        "unused-ignore": "enabled by --strict",
        "mutable-override": 'declined: "Considered and declined" in docs/design.md',
    }
    enabled = set(configuration["enable_error_code"])
    both = sorted(enabled & set(recorded))
    assert not both, f"{both} enabled in pyproject.toml and recorded as not enabled; keep each in one place"
    optional = {code.code for code in errorcodes.error_codes.values() if not code.default_enabled}
    undecided, stale = sorted(optional - enabled - set(recorded)), sorted((enabled | set(recorded)) - optional)
    assert (undecided, stale) == ([], []), (
        f"optional mypy codes neither enabled nor recorded: {undecided}; enabled or recorded but not optional in mypy: "
        f"{stale}. {MYPY_CODE_REMEDY}"
    )


# A module that builds a fact line by `build` in one function and reads lines by `body` in another.
FACT_BUILD = "lines.append(f'FACT {value}')"


def _fact_module(body: str, build: str = FACT_BUILD) -> str:
    """The module, with the module-level names a test given one reads, and no others, since an unread name's literal
    is a string the module builds."""
    built = "".join(f"    {line}\n" for line in build.splitlines())
    read = "".join(f"    {line}\n" for line in body.splitlines())
    names = {
        "PREFIXES": ["('OTHER ', 'FACT ')"],
        "PREFIX": ["'FACT '"],
        "WORD": ["'FACT'"],
        "TWICE": ["'OTHER '", "'FACT '"],
    }
    bound = "".join(
        f"{name} = {value}\n"
        for name, values in names.items()
        if re.search(rf"\b{name}\b", body + build)
        for value in values
    )
    return f"import re\n\n{bound}\n\ndef build(lines, value):\n{built}\n\ndef read(line, lines, other):\n{read}"


# Each form the fact-split policy refuses, as the reading function's body and the line's build.
FACT_SPLIT_FORMS = (
    ("in an if branch", "if line.startswith('FACT '):\n    return line.split()[1]", FACT_BUILD),
    (
        "in an elif branch",
        "if line.startswith('OTHER '):\n    return ''\nelif line.startswith('FACT '):\n    return line.split()[1]",
        FACT_BUILD,
    ),
    ("under an and", "if other and line.startswith('FACT '):\n    return line.split()[1]", FACT_BUILD),
    ("under an or", "if line.startswith('FACT ') or other:\n    return line.split()[1]", FACT_BUILD),
    ("in a conditional expression", "return line.split()[1] if line.startswith('FACT ') else ''", FACT_BUILD),
    ("tested by a tuple", "if line.startswith(('OTHER ', 'FACT ')):\n    return line.split()[1]", FACT_BUILD),
    ("tested by a module-level name", "if line.startswith(PREFIX):\n    return line.split()[1]", FACT_BUILD),
    ("tested by a module-level tuple", "if line.startswith(PREFIXES):\n    return line.split()[1]", FACT_BUILD),
    ("by rsplit", "if line.startswith('FACT '):\n    return line.rsplit(' ', 1)[1]", FACT_BUILD),
    ("by partition", "if line.startswith('FACT '):\n    return line.partition(' ')[2]", FACT_BUILD),
    ("by rpartition", "if line.startswith('FACT '):\n    return line.rpartition(' ')[2]", FACT_BUILD),
    ("by an unbound split", "if line.startswith('FACT '):\n    return str.split(line)[1]", FACT_BUILD),
    ("through a method call", "if line.startswith('FACT '):\n    return line.strip().split()[1]", FACT_BUILD),
    ("through a subscript", "if line.startswith('FACT '):\n    return line[5:].split()[0]", FACT_BUILD),
    ("in a list comprehension", "return [line.split()[1] for line in lines if line.startswith('FACT ')]", FACT_BUILD),
    ("in a set comprehension", "return {line.split()[1] for line in lines if line.startswith('FACT ')}", FACT_BUILD),
    ("in a generator", "return next(line.split()[1] for line in lines if line.startswith('FACT '))", FACT_BUILD),
    (
        "in a dict comprehension",
        "return {line: line.split()[1] for line in lines if line.startswith('FACT ')}",
        FACT_BUILD,
    ),
    (
        "in a later if clause",
        "return [line for line in lines if line.startswith('FACT ') if line.split()[1]]",
        FACT_BUILD,
    ),
    (
        "in a later for clause",
        "return [f for line in lines if line.startswith('FACT ') for f in line.split()]",
        FACT_BUILD,
    ),
    ("built as a literal", "if line.startswith('FACT '):\n    return line.split()[1]", "lines.append('FACT value')"),
    ("built by a +", "if line.startswith('FACT '):\n    return line.split()[1]", "lines.append('FACT ' + value)"),
    (
        "built by format()",
        "if line.startswith('FACT '):\n    return line.split()[1]",
        "lines.append('FACT {}'.format(value))",
    ),
    ("built by a %", "if line.startswith('FACT '):\n    return line.split()[1]", "lines.append('FACT %s' % value)"),
    # "A name rebound inside the branch is still read as the tested line."
    (
        "from a name rebound in the branch",
        "if line.startswith('FACT '):\n    line = other\n    return line.split()[1]",
        FACT_BUILD,
    ),
    # A tested or compared formatted string builds no line, but excuses none the module builds elsewhere.
    (
        "built beside a tested formatted string",
        "if line.startswith('FACT '):\n    return line.split()[1]",
        f"{FACT_BUILD}\nlines.append(lines[0].startswith(f'FACT {{value}}'))",
    ),
    (
        "built beside a compared formatted string",
        "if line.startswith('FACT '):\n    return line.split()[1]",
        f"{FACT_BUILD}\nlines.append(f'FACT {{value}}' in lines)",
    ),
)
# Each form the fact-split policy passes: one its paragraph leaves out, a stated limit, or a carried value.
FACT_SPLIT_PASSES = (
    (
        "with its value carried beside it",
        "return [value for line, value in lines if line.startswith('FACT ')]",
        FACT_BUILD,
    ),
    ("built only in another module", "if line.startswith('FACT '):\n    return line.split()[1]", "lines.append(value)"),
    ("under a not", "if not line.startswith('FACT '):\n    return line.split()[1]", FACT_BUILD),
    (
        "in the else branch",
        "if line.startswith('FACT '):\n    return ''\nelse:\n    return line.split()[1]",
        FACT_BUILD,
    ),
    ("of another name in the branch", "if line.startswith('FACT '):\n    return other.split()[1]", FACT_BUILD),
    ("tested without its space", "if line.startswith('FACT'):\n    return line.split()[1]", FACT_BUILD),
    (
        "with the tested literal its only build",
        "if line.startswith('FACT '):\n    return line.split()[1]",
        "lines.append(value)\nlines.append(line.startswith('FACT '))",
    ),
    (
        "with a compared literal its only build",
        "if line.startswith('FACT '):\n    return line.split()[1]",
        "lines.append('FACT value' in lines)",
    ),
    (
        "with a docstring its only build",
        "if line.startswith('FACT '):\n    return line.split()[1]",
        '"FACT lines are built here."\nlines.append(value)',
    ),
    (
        "built with the word after its start",
        "if line.startswith('FACT '):\n    return line.split()[1]",
        "lines.append(f'{value}FACT {value}')",
    ),
    # Stated limits: "a split after a test that guards it by an early `continue`, `return`, or `raise` rather than a
    # branch; a split no startswith() test guards ...; a line another module builds; a string whose literal holds the
    # word without its space ...; a test or a split of an attribute ...; a test through a `match` statement or a
    # `while` loop; a split by re.split() or another function given the line".
    ("after an early return", "if not line.startswith('FACT '):\n    return ''\nreturn line.split()[1]", FACT_BUILD),
    ("unguarded", "kind, value = line.split(' ', 1)\nreturn value if kind == 'FACT' else ''", FACT_BUILD),
    (
        "built from the word by a join",
        "if line.startswith('FACT '):\n    return line.split()[1]",
        "lines.append(' '.join(('FACT', value)))",
    ),
    ("as an attribute", "if other.line.startswith('FACT '):\n    return other.line.split()[1]", FACT_BUILD),
    ("in a while loop", "while line.startswith('FACT '):\n    line = line.split(' ', 1)[1]\nreturn line", FACT_BUILD),
    ("through a match", "match line.split():\n    case ['FACT', value]:\n        return value\nreturn ''", FACT_BUILD),
    ("by re.split", "if line.startswith('FACT '):\n    return re.split(' ', line)[1]", FACT_BUILD),
    # "a startswith() argument built by a `+` or a formatted string, or a line built from a name holding the word".
    ("tested by a +", "if line.startswith(WORD + ' '):\n    return line.split()[1]", FACT_BUILD),
    ("tested by a formatted string", "if line.startswith(f'{WORD} '):\n    return line.split()[1]", FACT_BUILD),
    (
        "built from a name holding the word",
        "if line.startswith('FACT '):\n    return line.split()[1]",
        "lines.append(f'{WORD} {value}')",
    ),
    # "a split in the `else` branch of a `not` test, or in the test itself".
    (
        "in the else branch of a not test",
        "if not line.startswith('FACT '):\n    return ''\nelse:\n    return line.split()[1]",
        FACT_BUILD,
    ),
    (
        "in the test itself",
        "if line.startswith('FACT ') and (parts := line.split()):\n    return parts[1]\nreturn ''",
        FACT_BUILD,
    ),
    # A tested or compared formatted string is no line the module builds.
    (
        "with a tested formatted string its only build",
        "if line.startswith('FACT '):\n    return line.split()[1]",
        "lines.append(lines[0].startswith(f'FACT {value}'))",
    ),
    (
        "with a compared formatted string its only build",
        "if line.startswith('FACT '):\n    return line.split()[1]",
        "lines.append(f'FACT {value}' in lines)",
    ),
    # A split after a test of a word the module builds no line of, though it builds another's.
    ("tested for another word than it builds", "if line.startswith('OTHER '):\n    return line.split()[1]", FACT_BUILD),
    # A module-level name bound twice is no constant, so a test given it is not read.
    ("tested by a name bound twice", "if line.startswith(TWICE):\n    return line.split()[1]", FACT_BUILD),
)


# Each form a policy's documentation names, as a minimal file that must be refused, and each form it deliberately leaves
# out, as one that must pass, with the reason beside it. The documentation is the policy's paragraph in "Validation" in
# docs/adding-a-skill.md or "Python checks" in .github/CONTRIBUTING.md; a new policy, or a change to what a paragraph
# names, adds or changes its rows in the same pull request.
FormsPolicy = Callable[[Path, list[Path]], list[str]]
SCRIPT = "skills/alpha/scripts/alpha.py"


def _form(policy: FormsPolicy, text: str, path: str = SCRIPT, *, refused: bool = True) -> tuple[Any, ...]:
    return (policy, path, text, refused)


# Where a form's statements sit: in a function given `t`, or at the module's top level, each statement its own, so a
# name one statement binds is read by a later one.
PLACES = ("in a function", "at module level")


def _placed(imports: str, body: str, place: str) -> str:
    """A module of `imports` and then `body`, its lines in a function given `t` or at the top level."""
    if place == PLACES[0]:
        body = "def f(t):\n" + "".join(f"    {line}\n" for line in body.splitlines())
    return f"{imports}\n\n\n{body}\n"


# Each expression whose text holds `X`'s, and each place git's output is read from, as the binding that reads it and
# the expression that holds it.
TEXT_WRAPPERS = (
    ("str() given an encoding", "str(X, 'utf-8')"),
    ("str() given an encoding by keyword", "str(X, encoding='utf-8', errors='strict')"),
    ("bytes() given an encoding", "bytes(X, 'utf-8')"),
    ("a formatted string", "f'{X}'"),
    ("format()", "'{}'.format(X)"),
    ("format() by keyword", "'{x}'.format(x=X)"),
    ("str.format() unbound", "str.format('{}', X)"),
    ("format_map()", "'{x}'.format_map({'x': X})"),
    ("%", "'%s' % X"),
    ("% of a tuple", "'%s %s' % (1, X)"),
    ("concatenation", "X + ''"),
    ("concatenation after", "'' + X"),
    ("repetition", "X * 1"),
    ("a join", "''.join([X])"),
    ("or", "X or ''"),
    ("a conditional expression", "X if X else ''"),
)
GIT_OUTPUT_SOURCES = (
    ("a name bound to client.output", "out = client.output(['describe', 'HEAD'])", "out"),
    ("a run result's stdout", "result = client.run(['describe', 'HEAD'])", "result.stdout"),
    ("the call", "", "client.output(['describe', 'HEAD'])"),
)

# The output split check's forms beyond a run result: a file a process writes its output to, a streaming handle, a
# result type's field, a regular expression's transform, and a declared log, each module splitting with `SPLIT`.
OUTPUT_FORM_IMPORTS = (
    "import codecs\nimport io\nimport pathlib\nimport re\nimport subprocess\nimport tempfile\n"
    "from dataclasses import dataclass\n"
    "from pathlib import Path\n\n"
    "from bounded_process import Streaming, run_bounded, streaming\nfrom text_lines import program_lines, text_lines\n"
    "\nANSI = re.compile('\\x1b\\\\[[0-9;]*m')\n\n\n"
)
OUTPUT_FORMS = (
    (
        "a file a process writes its stderr to, read back through its with target",
        "def f(command):\n    with tempfile.TemporaryFile() as errors:\n"
        "        subprocess.run(command, stderr=errors)\n        errors.seek(0)\n"
        "        return SPLIT(errors.read().decode('utf-8'))\n",
    ),
    (
        "a file a process writes its stdout to, read back through the path it was opened from",
        "def f(command, listing):\n    with listing.open('wb') as output:\n"
        "        run_bounded(command, 5, stdout=output)\n    return SPLIT(listing.read_text(encoding='utf-8'))\n",
    ),
    (
        "a file a process writes to, read back through a Path() of the path it was opened from",
        "def f(command, name):\n    with open(name, 'wb') as output:\n"
        "        subprocess.run(command, stdout=output)\n    return SPLIT(Path(name).read_text(encoding='utf-8'))\n",
    ),
    (
        "a file a conditional expression hands a process, read back",
        "def f(command, apart):\n    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as errors:\n"
        "        stream = errors if apart else out\n        subprocess.run(command, stdout=out, stderr=stream)\n"
        "        return SPLIT(errors.read().decode('utf-8'))\n",
    ),
    (
        "a file a parameter hands a process and another function's parameter reads back",
        "def start(command, errors):\n    return subprocess.Popen(command, stderr=errors)\n\n\n"
        "def close(errors):\n    errors.seek(0)\n    return errors.read().decode('utf-8')\n\n\n"
        "def f(command):\n    with tempfile.TemporaryFile() as errors:\n        start(command, errors)\n"
        "        return SPLIT(close(errors))\n",
    ),
    (
        "a streaming handle's read()",
        "def f(command):\n    with streaming(command) as running:\n        return SPLIT(running.read(10).decode())\n",
    ),
    (
        "a streaming handle's readline()",
        "def f(command):\n    with streaming(command) as running:\n        line = running.readline()\n"
        "    return SPLIT(line.decode())\n",
    ),
    (
        "a streaming handle's errors() through a parameter annotated as one",
        "def f(running: Streaming):\n    return SPLIT(running.errors().decode())\n",
    ),
    (
        "a streaming handle's errors() through an attribute of self",
        "class Session:\n    def __init__(self, command):\n        self.running = streaming(command)\n\n"
        "    def last(self):\n        return SPLIT(self.running.errors().decode())\n",
    ),
    (
        "a streaming handle's errors() through an attribute of self a parameter annotated as one fills",
        "class Session:\n    def __init__(self, running: Streaming):\n        self.running = running\n\n"
        "    def last(self):\n        return SPLIT(self.running.errors().decode())\n",
    ),
    (
        "a result type's field a call fills with output by position",
        "@dataclass\nclass Done:\n    code: int\n    text: str\n\n\n"
        "def run(command):\n    result = subprocess.run(command, text=True)\n"
        "    return Done(result.returncode, result.stdout + result.stderr)\n\n\n"
        "def f(done):\n    return SPLIT(done.text)\n",
    ),
    (
        "a result type's field a call fills with output by keyword",
        "@dataclass\nclass Done:\n    code: int\n    text: str\n\n\n"
        "def run(command):\n    return Done(code=0, text=subprocess.check_output(command, text=True))\n\n\n"
        "def f(done):\n    return SPLIT(done.text)\n",
    ),
    (
        "an re.sub() of output",
        "def f(command):\n    return SPLIT(re.sub('x', '', subprocess.check_output(command, text=True)))\n",
    ),
    (
        "an re.sub() of output given by keyword",
        "def f(command):\n    return SPLIT(re.sub('x', '', string=subprocess.check_output(command, text=True)))\n",
    ),
    (
        "an re.subn() of output",
        "def f(command):\n    return SPLIT(re.subn('x', '', subprocess.check_output(command, text=True))[0])\n",
    ),
    (
        "a part of an re.split() of output",
        "def f(command):\n    parts = re.split('\\n\\n', subprocess.check_output(command, text=True))\n"
        "    return SPLIT(parts[0])\n",
    ),
    (
        "a compiled pattern's sub() of output",
        "def f(command):\n    return SPLIT(ANSI.sub('', subprocess.check_output(command, text=True)))\n",
    ),
    (
        "a compiled pattern's split() of output",
        "def f(command):\n    return SPLIT(ANSI.split(subprocess.check_output(command, text=True))[0])\n",
    ),
    (
        "a pattern compiled in place's sub() of output",
        "def f(command):\n    return SPLIT(re.compile('x').sub('', subprocess.check_output(command, text=True)))\n",
    ),
    (
        "a file a process writes to, read back through a pathlib.Path() of the name it was opened by",
        "def f(command, name):\n    with open(name, 'wb') as output:\n"
        "        subprocess.run(command, stdout=output)\n"
        "    return SPLIT(pathlib.Path(name).read_text(encoding='utf-8'))\n",
    ),
    (
        "a file io.open() opens for a process, read back through the name it was opened by",
        "def f(command, name):\n    with io.open(name, 'wb') as output:\n"
        "        subprocess.run(command, stdout=output)\n    return SPLIT(Path(name).read_text(encoding='utf-8'))\n",
    ),
    (
        "a file codecs.open() opens for a process, read back through the name it was opened by",
        "def f(command, name):\n    with codecs.open(name, 'wb') as output:\n"
        "        subprocess.run(command, stdout=output)\n    return SPLIT(Path(name).read_text(encoding='utf-8'))\n",
    ),
)
# Forms the check does not follow, each splitting with text_lines and passing.
OUTPUT_FORMS_NOT_FOLLOWED = (
    (
        "a file read back that a process is handed as its stdin",
        "def f(command, source):\n    with source.open('rb') as given:\n        subprocess.run(command, stdin=given)\n"
        "    return text_lines(source.read_text(encoding='utf-8'))\n",
    ),
    (
        "a file a function the module is given hands a process, read back",
        "def f(command, start):\n    with tempfile.TemporaryFile() as errors:\n        start(command, errors)\n"
        "        return text_lines(errors.read().decode('utf-8'))\n",
    ),
    (
        "a program's log no declaration names",
        "def read_log(log):\n    return text_lines(log.read_bytes().decode('utf-8'))\n",
    ),
    (
        "a field of a result type a call fills with a file's text",
        "@dataclass\nclass Done:\n    code: int\n    text: str\n\n\n"
        "def run(path):\n    return Done(0, path.read_text(encoding='utf-8'))\n\n\n"
        "def f(done):\n    return text_lines(done.text)\n",
    ),
    (
        "an attribute of self a method binds to a handle, read in another class",
        "class Session:\n    def __init__(self, command):\n        self.running = streaming(command)\n\n\n"
        "class Other:\n    def last(self):\n        return text_lines(self.running.errors().decode())\n",
    ),
    (
        "an re.sub() of a file's text",
        "def f(path):\n    return text_lines(re.sub('x', '', path.read_text(encoding='utf-8')))\n",
    ),
    (
        "a field a call fills through a starred argument",
        "@dataclass\nclass Done:\n    code: int\n    text: str\n\n\n"
        "def run(command, parts):\n    return Done(*parts, subprocess.check_output(command, text=True))\n\n\n"
        "def f(done):\n    return text_lines(done.text)\n",
    ),
    (
        "a field a call fills through a mapping unpacked",
        "@dataclass\nclass Done:\n    code: int\n    text: str\n\n\n"
        "def run(command):\n    fields = {'code': 0, 'text': subprocess.check_output(command, text=True)}\n"
        "    return Done(**fields)\n\n\n"
        "def f(done):\n    return text_lines(done.text)\n",
    ),
    (
        "a field a class does not annotate in its body",
        "class Done:\n    def __init__(self, code, text):\n        self.code = code\n        self.text = text\n\n\n"
        "def run(command):\n    return Done(0, subprocess.check_output(command, text=True))\n\n\n"
        "def f(done):\n    return text_lines(done.text)\n",
    ),
    (
        "a streaming handle a function returns",
        "def start(command):\n    return streaming(command)\n\n\n"
        "def f(command):\n    return text_lines(start(command).read(10).decode())\n",
    ),
    (
        "a streaming handle an attribute of anything but self holds",
        "def f(command, session):\n    session.running = streaming(command)\n"
        "    return text_lines(session.running.errors().decode())\n",
    ),
    (
        "a streaming handle a parameter annotated other than Streaming alone holds",
        "def f(running: Streaming | None):\n    return text_lines(running.errors().decode())\n",
    ),
    (
        "a streaming handle an annotated assignment binds to an attribute of self",
        "class Session:\n    def __init__(self, command):\n        self.running: Streaming = streaming(command)\n\n"
        "    def last(self):\n        return text_lines(self.running.errors().decode())\n",
    ),
    (
        "a file an attribute hands a process, read back",
        "class Run:\n    def go(self, command):\n        subprocess.run(command, stdout=self.log)\n"
        "        return text_lines(self.log.read().decode())\n",
    ),
    (
        "a file an expression names again, read back",
        "def f(command, folder):\n    with (folder / 'out.log').open('wb') as output:\n"
        "        subprocess.run(command, stdout=output)\n"
        "    return text_lines((folder / 'out.log').read_text(encoding='utf-8'))\n",
    ),
    (
        "a pattern another module compiles, imported by name",
        "from pats import COLORS\n\n\n"
        "def f(command):\n    return text_lines(COLORS.sub('', subprocess.check_output(command, text=True)))\n",
    ),
    (
        "a group of a regular expression's match of output",
        "def f(command):\n"
        "    return text_lines(re.match('(.*)', subprocess.check_output(command, text=True), re.S).group(1))\n",
    ),
    (
        "an item of a regular expression's findall of output",
        "def f(command):\n    return text_lines(re.findall('.+', subprocess.check_output(command, text=True))[0])\n",
    ),
    (
        "a pattern a parameter holds",
        "def f(command, pattern):\n"
        "    return text_lines(pattern.sub('', subprocess.check_output(command, text=True)))\n",
    ),
    (
        "an re.sub() whose replacement is output",
        "def f(command, text):\n"
        "    return text_lines(re.sub('x', subprocess.check_output(command, text=True), text))\n",
    ),
)


# Each form of the one catalogue of lookups by name that attribute_lookups reads besides either spelling of getattr,
# as its name, the import
# it needs, and the expression that reads `{owner}`'s attribute `{name}`. Every policy that reads a lookup by name reads
# each of them alike.
LOOKUP_FORMS = (
    ("inspect.getattr_static", "import inspect", "inspect.getattr_static({owner}, '{name}')"),
    ("object.__getattribute__", "", "object.__getattribute__({owner}, '{name}')"),
    ("a bound __getattribute__", "", "{owner}.__getattribute__('{name}')"),
    ("operator.attrgetter", "import operator", "operator.attrgetter('{name}')({owner})"),
    ("vars", "", "vars({owner})['{name}']"),
    ("__dict__", "", "{owner}.__dict__['{name}']"),
)


# Every spelling of a call of re's function `{name}`, as the module's imports and the callee: by the module, an alias
# of it, a bare import, an alias of that, a name bound to the function, and a lookup of it by name in each form.
REGEX_SPELLINGS = (
    ("re.{name}", "import re", "re.{name}"),
    ("an alias of re", "import re as r", "r.{name}"),
    ("a bare import", "from re import {name}", "{name}"),
    ("an aliased bare import", "from re import {name} as found", "found"),
    ("a bound name", "import re\n\nfound = re.{name}", "found"),
    ("getattr", "import re", "getattr(re, '{name}')"),
    *(
        (form, f"import re\n{imports}", lookup.format(owner="re", name="{name}"))
        for form, imports, lookup in LOOKUP_FORMS
    ),
)


def _regex_forms(name: str, bodies: dict[str, str]) -> dict[str, tuple[Any, ...]]:
    """A refused int() form for each body, spelling of re's `name`, and place: the body calls it as `F`."""
    return {
        f"int() of {form} through {spelling.format(name=name)} {place}": _form(
            int_parse_problems,
            _placed(imports.format(name=name), body.replace("F", callee.format(name=name)), place),
        )
        for form, body in bodies.items()
        for spelling, imports, callee in REGEX_SPELLINGS
        for place in PLACES
    }


DOCUMENTED_FORMS: dict[str, tuple[Any, ...]] = {
    # .github/CONTRIBUTING.md: a finding that must stay is suppressed on its line by a noqa naming its codes and its
    # reason.
    "noqa alone": _form(noqa_without_reason, "x = 1  # noqa\n"),
    "noqa with codes and no reason": _form(noqa_without_reason, "x = 1  # noqa: E501\n"),
    "noqa with codes and a reason": _form(noqa_without_reason, "x = 1  # noqa: E501 - a reason\n", refused=False),
    # "Function complexity (C901) and length in statements (PLR0915) ... take no `noqa`".
    "noqa of complexity": _form(ceiling_noqa, "def f():  # noqa: C901 - a reason\n    pass\n"),
    "noqa of length": _form(ceiling_noqa, "def f():  # noqa: PLR0915 - a reason\n    pass\n"),
    "noqa of another code": _form(ceiling_noqa, "def f():  # noqa: E501 - a reason\n    pass\n", refused=False),
    # "a comment that turns a check off beyond one finding on its line", each spelling the paragraph names.
    **{
        f"turned off by {comment}": _form(python_suppression_problems, f"{comment}\nx = 1\n")
        for comment in (
            "# ruff: noqa",
            "# flake8: noqa",
            "# ruff: disable[E501]",
            "# isort: skip_file",
            "# isort: off",
            "# fmt: off",
            "# fmt: skip",
            "# yapf: disable",
            "# mypy: ignore-errors",
            # ruff reads a space before or after the colon, so each spelling is refused with one.
            "# ruff : noqa",
            "#  flake8 :noqa",
            "# ruff :\tnoqa",
            "# ruff : noqa : F401",
            "# ruff : disable[E501]",
            "# ruff: isort : skip_file",
            "# ruff : isort: skip_file",
            "# isort : off",
            "# fmt : skip",
            "# yapf : disable",
            "# mypy : ignore-errors",
        )
    },
    # ruff reads no directive without its colon.
    "a ruff noqa with no colon": _form(python_suppression_problems, "# ruff noqa\nx = 1\n", refused=False),
    # "a `ruff.toml`, `.ruff.toml`, or `pyproject.toml` anywhere but the repository root".
    **{
        f"ruff configured by skills/alpha/{name}": _form(python_suppression_problems, "", f"skills/alpha/{name}")
        for name in ("ruff.toml", ".ruff.toml", "pyproject.toml")
    },
    "ruff configured by the root's pyproject.toml": _form(
        python_suppression_problems, "[tool.ruff]\n", "pyproject.toml", refused=False
    ),
    # "a `type: ignore` without its codes and reason".
    "type ignore alone": _form(type_ignore_without_reason, "x: int = ''  # type: ignore\n"),
    "type ignore with codes and no reason": _form(
        type_ignore_without_reason, "x: int = ''  # type: ignore[assignment]\n"
    ),
    "type ignore with codes and a reason": _form(
        type_ignore_without_reason, "x: int = ''  # type: ignore[assignment]  # a reason\n", refused=False
    ),
    # A reason is never an issue number, in each form "Python checks" names: alone, in parentheses, possessive, or after
    # the word issue, in a comment or a docstring.
    **{
        f"an issue number as {form}": _form(issue_numbers_in_comments, f"x = 1  # see {form}\n")
        for form in ("#12", "(#12)", "#12's", "issue 12")
    },
    "an issue number in a docstring": _form(issue_numbers_in_comments, '"""Fixes #12."""\n'),
    # "string literals ... are outside the rule".
    "an issue number in a string literal": _form(issue_numbers_in_comments, 'x = "Closes #12"\n', refused=False),
    # A hash sign after a slash is a fixture's owner/repo selector, not a citation.
    "an owner/repo selector": _form(issue_numbers_in_comments, "x = 1  # owner/repo#12\n", refused=False),
    # "an `is_symlink`, `islink`, `is_junction`, or `isjunction`, or a read of `st_file_attributes`".
    **{
        f"a link test by {test}": _form(link_test_problems, f"import os\n\n\ndef f(p):\n    return {call}\n")
        for test, call in (
            ("is_symlink", "p.is_symlink()"),
            ("islink", "os.path.islink(p)"),
            ("is_junction", "p.is_junction()"),
            ("isjunction", "os.path.isjunction(p)"),
            ("st_file_attributes", "os.stat(p).st_file_attributes"),
            ("getattr", "getattr(p, 'is_symlink')()"),
        )
    },
    # A lookup of a link test by a constant name, in any form attribute_lookups reads, and a hasattr of one.
    **{
        f"a link test by {form}": _form(
            link_test_problems,
            f"import os\n{imports}\n\n\ndef f(p):\n    return {lookup.format(owner='os.path', name='islink')}(p)\n",
        )
        for form, imports, lookup in (
            *LOOKUP_FORMS,
            ("hasattr", "import builtins", "builtins.hasattr({owner}, '{name}')"),
        )
    },
    "a link test by operator.methodcaller": _form(
        link_test_problems, "import operator\n\n\ndef f(p):\n    return operator.methodcaller('is_symlink')(p)\n"
    ),
    "a methodcaller of another method": _form(
        link_test_problems,
        "import operator\n\n\ndef f(p):\n    return operator.methodcaller('resolve', True)(p)\n",
        refused=False,
    ),
    "a lookup of platform_support.is_junction by name": _form(
        link_test_problems,
        "from deployer import platform_support\n\n\ndef f(p):\n    return vars(platform_support)['is_junction'](p)\n",
        refused=False,
    ),
    # An owner-only callable read by a lookup of a constant name in any form attribute_lookups reads.
    **{
        f"an owner-only callable by {form}": _form(
            python_checks.owner_only_problems,
            f"import json\n{imports}\n\n\ndef f(v):\n    return {lookup.format(owner='json', name='dumps')}(v)\n",
        )
        for form, imports, lookup in LOOKUP_FORMS
    },
    # "a use of `json.loads`, `json.load`, or `json.JSONDecoder`, by name or through a lookup of a constant name in any
    # form `attribute_lookups` reads", a dotted attrgetter path among them.
    **{
        f"a JSON parse by {form}": _form(
            python_checks.json_parse_problems,
            f"import json\n{imports}\n\n\ndef f(t):\n    return {lookup.format(owner='json', name='loads')}(t)\n",
        )
        for form, imports, lookup in (
            *LOOKUP_FORMS,
            ("a dotted attrgetter", "import operator", "operator.attrgetter('decoder.JSONDecoder')({owner})"),
            ("an attrgetter of several names", "import operator", "operator.attrgetter('dumps', '{name}')({owner})[1]"),
        )
    },
    # "A call of `deployer/platform_support.py`'s `is_junction`, which delegates to it, is none."
    "platform_support.is_junction": _form(
        link_test_problems,
        "from deployer import platform_support\n\n\ndef f(p):\n    return platform_support.is_junction(p)\n",
        refused=False,
    ),
    # "a foreign function, through a library the module loads with `ctypes.WinDLL`, `ctypes.CDLL`, `ctypes.windll`, or
    # `ctypes.cdll`, whose `argtypes` and `restype` the module does not both assign".
    **{
        f"an undeclared function of {library}": _form(
            ctypes_declaration_problems, f"import ctypes\n\n\ndef f():\n    return {library}.Probe(1)\n"
        )
        for library in ("ctypes.WinDLL('k')", "ctypes.CDLL('k')", "ctypes.windll.kernel32", "ctypes.cdll.k")
    },
    "a function declared both ways": _form(
        ctypes_declaration_problems,
        "import ctypes\n\nLIB = ctypes.CDLL('k')\nLIB.Probe.argtypes = [ctypes.c_int]\n"
        "LIB.Probe.restype = ctypes.c_int\n"
        "\n\ndef f():\n    return LIB.Probe(1)\n",
        refused=False,
    ),
    # "a function every call gives no arguments needs no `argtypes`".
    "a function given no arguments with its restype": _form(
        ctypes_declaration_problems,
        "import ctypes\n\nLIB = ctypes.CDLL('k')\nLIB.Probe.restype = ctypes.c_int\n\n\n"
        "def f():\n    return LIB.Probe()\n",
        refused=False,
    ),
    # "an expression statement that discards the result of ... `run_bounded`, ... `run_tool`, ... `program_output`, or
    # `GitClient.run`, on a `GitClient` the module constructs or binds by assignment or annotation".
    **{
        f"a discarded {runner}": _form(discarded_result_problems, f"{imports}\n\n\ndef f(client):\n    {call}\n")
        for runner, imports, call in (
            ("run_bounded", "from bounded_process import run_bounded", "run_bounded(['x'], 60)"),
            ("run_tool", "from deployer import platform_support", "platform_support.run_tool(['x'])"),
            ("program_output", "from job_pool import program_output", "program_output(['x'])"),
            (
                "GitClient.run on a constructed client",
                "from git_client import GitClient",
                "GitClient().run(['status'])",
            ),
        )
    },
    "a discarded run on a GitClient subclass": _form(
        discarded_result_problems,
        "from git_client import GitClient\n\n\nclass Mine(GitClient):\n    def f(self):\n"
        "        self.run(['status'])\n",
    ),
    "a discarded GitClient.run on an annotated client": _form(
        discarded_result_problems,
        "from git_client import GitClient\n\n\ndef f(client: GitClient):\n    client.run(['status'])\n",
    ),
    # "`GitClient.output` and the `GitHubClient` methods raise on a failure, so they are not runners here".
    "a discarded GitClient.output": _form(
        discarded_result_problems,
        "from git_client import GitClient\n\n\ndef f(client: GitClient):\n    client.output(['status'])\n",
        refused=False,
    ),
    "a discarded GitHubClient.run": _form(
        discarded_result_problems,
        "from github_client import GitHubClient\n\n\ndef f():\n    GitHubClient().run(['pr', 'list'])\n",
        refused=False,
    ),
    # "a call that drops the paths ... `unified_diff.read_files`, or `review-repository`'s `conditions.read_files` over
    # it, refused: a bare call, a tuple of two names whose second opens with `_`, or index 0 of the call. It reads those
    # spellings alone, so ... passes, a stated limit".
    **{
        f"refused paths {drop} in {module}": _form(
            discarded_result_problems, f"import {module}\n\n\ndef f(text, root):\n    {code}\n", refused=refused
        )
        for module in ("unified_diff", "conditions")
        for drop, code, refused in (
            ("dropped by a bare call", f"{module}.read_files(text, root)", True),
            ("dropped by name", f"files, _ = {module}.read_files(text, root)", True),
            ("dropped by a longer name", f"files, _refused = {module}.read_files(text, root)", True),
            ("dropped by index", f"return {module}.read_files(text, root)[0]", True),
            ("kept by name", f"files, refused = {module}.read_files(text, root)", False),
            ("kept by index", f"return {module}.read_files(text, root)[1]", False),
            ("in a list target", f"[files, _] = {module}.read_files(text, root)", False),
            ("in a starred name", f"files, *_ = {module}.read_files(text, root)", False),
            ("in a chained assignment", f"held = files, _ = {module}.read_files(text, root)", False),
            ("in a result held whole", f"held = {module}.read_files(text, root)\n    return held[0]", False),
            ("in a name nothing reads", f"files, refused = {module}.read_files(text, root)\n    return files", False),
        )
    },
    "a second result dropped of another reader": _form(
        discarded_result_problems, "import other\n\n\ndef f():\n    files, _ = other.read_files()\n", refused=False
    ),
    # "a formatted string that names the exit status a command ended with ... names the reason the command gave too".
    "an exit status named alone": _form(
        reason_problems, "def f(result):\n    raise RuntimeError(f'git exited {result.returncode}')\n"
    ),
    "an exit status named through a name bound to it": _form(
        reason_problems, "def f(result):\n    code = result.returncode\n    return f'git exited {code}'\n"
    ),
    "an exit status named with the reason_line of its output": _form(
        reason_problems,
        "from flat_text import reason_line\n\n\ndef f(result):\n"
        "    return f'git exited {result.returncode}: {reason_line(result.stderr)}'\n",
        refused=False,
    ),
    "an exit status named after the output it falls back from": _form(
        reason_problems,
        "from flat_text import reason_line\n\n\ndef f(result):\n"
        "    return reason_line(result.stderr) or f'git exited {result.returncode}'\n",
        refused=False,
    ),
    "an exit status named where the output is empty": _form(
        reason_problems,
        "def f(result):\n    if not result.output:\n        return f'git exited {result.returncode}'\n",
        refused=False,
    ),
    **{
        f"an exit status named with its output read as {form}": _form(
            reason_problems,
            "from flat_text import flat_text\n\n\ndef f(result):\n"
            f"    return f'git exited {{result.returncode}}: {{{read}}}'\n",
            refused=False,
        )
        for form, read in (
            ("stdout", "result.stdout"),
            ("stderr", "result.stderr"),
            ("output", "result.output"),
            ("flat_text of it", "flat_text(result.stderr)"),
        )
    },
    "an exit status named with a name bound to its output": _form(
        reason_problems,
        "def f(result):\n    said = result.stderr.strip()\n    return f'git exited {result.returncode}: {said}'\n",
        refused=False,
    ),
    # A name its function binds by an annotated assignment or an assignment expression, as by a plain one.
    "an exit status named through a name an annotated assignment binds to it": _form(
        reason_problems, "def f(result):\n    code: int = result.returncode\n    return f'git exited {code}'\n"
    ),
    "an exit status named through a name an assignment expression binds to it": _form(
        reason_problems,
        "def f(result):\n    if (code := result.returncode) != 0:\n        return f'git exited {code}'\n"
        "    return None\n",
    ),
    "an exit status named with a name an annotated assignment binds to its output": _form(
        reason_problems,
        "def f(result):\n    said: str = result.stderr\n    return f'git exited {result.returncode}: {said}'\n",
        refused=False,
    ),
    "an exit status named with a name an assignment expression binds to its output": _form(
        reason_problems,
        "def f(result):\n    if (said := result.stderr.strip()):\n"
        "        return f'git exited {result.returncode}: {said}'\n    return None\n",
        refused=False,
    ),
    "an exit status named with the result handed whole to a call": _form(
        reason_problems,
        "def f(result, describe):\n    return f'git exited {result.returncode}: {describe(result)}'\n",
        refused=False,
    ),
    "an exit status named with its output in a string concatenated to it": _form(
        reason_problems,
        "def f(result):\n    return f'git exited {result.returncode}: ' + result.stderr\n",
        refused=False,
    ),
    "an exit status named in the branch of a conditional expression taken when the output is empty": _form(
        reason_problems,
        "def f(result):\n    return result.stderr if result.stderr else f'git exited {result.returncode}'\n",
        refused=False,
    ),
    "an exit status named in a conditional expression's branch that its output does not test": _form(
        reason_problems,
        "def f(result, ok):\n    return 'fine' if ok else f'git exited {result.returncode}'\n",
    ),
    "an exit status kept in a name later joined to its output": _form(
        reason_problems,
        "from flat_text import reason_line\n\n\ndef f(result):\n    stated = f'git exited {result.returncode}'\n"
        "    said = reason_line(result.stderr)\n    return f'{stated}: {said}' if said else stated\n",
        refused=False,
    ),
    "an exit status kept in a name never joined to its output": _form(
        reason_problems,
        "def f(result):\n    stated = f'git exited {result.returncode}'\n    return stated\n",
    ),
    "an exit status named as all a command that printed nothing gave": _form(
        reason_problems,
        "def f(result):\n    return f'git exited {result.returncode} and printed nothing'\n",
        refused=False,
    ),
    "a failed read answered with a message that reads its error only as a raise-from cause": _form(
        reason_problems,
        "def f(path):\n    try:\n        return path.read_text()\n    except OSError as exc:\n"
        "        raise RuntimeError('the file could not be read') from exc\n",
    ),
    "a failed read answered by a bare except with a message of its own": _form(
        reason_problems,
        "def f(path):\n    try:\n        return path.read_text()\n    except:\n"
        "        return 'the file could not be read'\n",
    ),
    "a failed read answered by a tuple holding OSError with a message of its own": _form(
        reason_problems,
        "def f(path):\n    try:\n        return path.read_text()\n    except (OSError, UnicodeError):\n"
        "        return 'the file could not be read'\n",
    ),
    # "an `except` clause ... that takes the read's OSError ... and answers with a message of its own".
    "a failed read answered with a message of its own": _form(
        reason_problems,
        "def f(path):\n    try:\n        return path.read_text()\n    except OSError:\n"
        "        return f'cannot read {path}'\n",
    ),
    "a failed read answered with its error's text": _form(
        reason_problems,
        "def f(path):\n    try:\n        return path.read_text()\n    except OSError as exc:\n"
        "        return f'cannot read {path}: {exc.strerror or exc}'\n",
        refused=False,
    ),
    "a failed decode answered with a message of its own": _form(
        reason_problems,
        "def f(data):\n    try:\n        return data.decode()\n    except UnicodeDecodeError:\n"
        "        return 'it is not UTF-8 text'\n",
        refused=False,
    ),
    # A message that hands its result whole to a call, where the status it names is read through a name bound to it,
    # through two names bound to each other, and a call given another result.
    "an exit status named through a name bound to it with the result handed whole to a call": _form(
        reason_problems,
        "def f(result, describe):\n    code = result.returncode\n    return f'git exited {code}: {describe(result)}'\n",
        refused=False,
    ),
    "an exit status named through a name bound to it with another result handed to a call": _form(
        reason_problems,
        "def f(result, other, describe):\n    code = result.returncode\n"
        "    return f'git exited {code}: {describe(other)}'\n",
    ),
    "an exit status named through two names bound to each other with the result handed whole to a call": _form(
        reason_problems,
        "def f(result, describe, tries):\n    a = result.returncode\n    for _ in tries:\n        b = a\n"
        "        a = b\n    return f'git exited {b}: {describe(result)}'\n",
        refused=False,
    ),
    "an exit status named through two names bound to each other with another result handed to a call": _form(
        reason_problems,
        "def f(result, other, describe, tries):\n    a = result.returncode\n    for _ in tries:\n        b = a\n"
        "        a = b\n    return f'git exited {b}: {describe(other)}'\n",
    ),
    # A function, or a class, a function defines is a scope of its own, whose names and messages are not its definer's;
    # a lambda's body is its definer's.
    "an exit status named through a name a nested function binds to its output too": _form(
        reason_problems,
        "def f(result):\n    def said():\n        code = result.stderr\n        return code\n"
        "    code = result.returncode\n    return f'git exited {code}'\n",
    ),
    "a failed read answered by a nested function's message alone": _form(
        reason_problems,
        "def f(path):\n    try:\n        return path.read_text()\n    except OSError:\n"
        "        def explain():\n            return 'the file could not be read'\n        return explain\n",
        refused=False,
    ),
    "a failed read answered by a nested class's message alone": _form(
        reason_problems,
        "def f(path):\n    try:\n        return path.read_text()\n    except OSError:\n"
        "        class Failure:\n            note = 'the file could not be read'\n        return Failure\n",
        refused=False,
    ),
    "a failed read answered with a message and its error read in a lambda": _form(
        reason_problems,
        "def f(path, report):\n    try:\n        return path.read_text()\n    except OSError as exc:\n"
        "        report(lambda: exc.strerror)\n        return 'the file could not be read'\n",
        refused=False,
    ),
    # flat_text's readers reached as an attribute of the module, as by name.
    "an exit status named with the reason_line of its output reached through its module": _form(
        reason_problems,
        "import flat_text\n\n\ndef f(result, diagnostic):\n"
        "    return f'git exited {result.returncode}: {flat_text.reason_line(diagnostic)}'\n",
        refused=False,
    ),
    # "a formatted string that gives an exit code gives it through `process_exit.stated_exit`": the code read on any
    # receiver, waited for, or through a name the function binds to one.
    **{
        f"an exit code given bare {form}": _form(
            stated_exit_problems, f"def f(result, running, other):\n    {code}\n", refused=refused
        )
        for form, code, refused in (
            ("on a result", "return f'git exited {result.returncode}: {result.stderr}'", True),
            ("with a conversion", "return f'git exited {result.returncode!r:>5}'", True),
            ("through a name", "code = result.returncode\n    return f'exited {code}'", True),
            ("through a name bound to a name", "a = result.returncode\n    b = a\n    return f'exited {b}'", True),
            ("waited for", "return f'exited {running.wait()}'", True),
            ("waited for with a limit, through a name", "code = running.wait(5)\n    return f'{code}'", True),
            ("polled", "code = running.poll()\n    return f'exited {code}'", True),
            ("in a test's name", "if (code := running.wait()) != 0:\n        return f'exited {code}'", True),
            ("as one of two values", "return f'exited {result.returncode if result else None}'", True),
            ("as a later value", "return f'exited {other or result.returncode}'", True),
            ("as a string", "return f'exited {str(result.returncode)}'", True),
            ("beside a stated one", "return f'{stated_exit(other.returncode)} {result.returncode}'", True),
            ("through stated_exit", "return f'git exited {stated_exit(result.returncode)}'", False),
            ("through the module's stated_exit", "return f'{process_exit.stated_exit(result.returncode)}'", False),
            (
                "beside its termination status",
                "status = termination_status(result.returncode)\n"
                "    ended = f' (status {status}, late)' if status else ''\n"
                "    return f'exited {result.returncode}{ended}'",
                False,
            ),
            ("in what a message is made of", "said = '' if result.returncode else 'x'\n    return f'{said}'", False),
            ("in a name another function binds", "return f'exited {code}'", False),
            ("added as a string", "return 'exited ' + str(result.returncode)", False),
        )
    },
    # An except* clause, as an except clause.
    "a failed read answered by an except* clause with a message of its own": _form(
        reason_problems,
        "def f(path):\n    try:\n        return path.read_text()\n    except* OSError:\n"
        "        raise RuntimeError('the file could not be read')\n",
    ),
    # "gh's limit option, `--limit` or `-L`", alone, after =, or with digits attached.
    **{
        f"gh given {option}": _form(
            gh_limit_problems, f"def f(client, n):\n    return client.json(['pr', 'list', {option}])\n"
        )
        for option in ("'--limit', '5'", "'--limit=5'", "'-L', '5'", "'-L5'", "f'-L{n}'")
    },
    # "the arguments of a git name listing ... that hold no `-z`".
    **{
        f"a git listing by {' '.join(listing)}": _form(
            git_separator_problems, f"def f(run):\n    return run({['git', *listing]!r})\n"
        )
        for listing in (
            ("ls-files",),
            ("ls-tree", "HEAD"),
            ("diff", "--name-only"),
            ("diff", "--name-status"),
            ("status", "--porcelain"),
            ("status", "--short"),
        )
    },
    "a git listing given -z": _form(
        git_separator_problems, "def f(run):\n    return run(['git', 'ls-files', '-z'])\n", refused=False
    ),
    # git runs its dashed program, git-<name>, as `git <name>`.
    "a git listing by its dashed program": _form(
        git_separator_problems, "def f(run):\n    return run(['git-ls-files'])\n"
    ),
    # git reads a dashed word after its name as a command of that name, which no git installs, never as a listing.
    "a dashed word after git": _form(
        git_separator_problems, "def f(run):\n    return run(['git', 'git-ls-files'])\n", refused=False
    ),
    "a git listing by its dashed program given -z": _form(
        git_separator_problems, "def f(run):\n    return run(['git-ls-files', '-z'])\n", refused=False
    ),
    # "a `log` or `show` given a format where the last of `--no-show-signature` and `--show-signature` the same
    # reading finds is not the first", the dashed program read as the subcommand git runs it as.
    "a git log format by its dashed program": _form(
        git_separator_problems, "def f(run):\n    return run(['git-log', '-z', '--format=%H%x00%s'])\n"
    ),
    "a git log format by its dashed program given --no-show-signature": _form(
        git_separator_problems,
        "def f(run):\n    return run(['git-log', '-z', '--no-show-signature', '--format=%H%x00%s'])\n",
        refused=False,
    ),
    # "a path to either or a name ending `.exe`, as `/usr/bin/git` or `git-ls-files.exe`, is not read"
    **{
        f"a git listing {words}, a stated limit": _form(
            git_separator_problems, f"def f(run):\n    return run({words})\n", refused=False
        )
        for words in (
            "['/usr/bin/git', 'ls-files']",
            "['git.exe', 'ls-files']",
            "['/usr/lib/git-core/git-ls-files']",
            "['git-ls-files.exe']",
        )
    },
    # "`GitClient.names` adds `-z`, and a call of it is not read."
    "a listing through GitClient.names": _form(
        git_separator_problems,
        "from git_client import GitClient\n\n\n"
        "def f(client: GitClient):\n    return client.names(['ls-files'], directory='.')\n",
        refused=False,
    ),
    # "a `for-each-ref` or `log` format, after `--format` or `--pretty`, whose fields anything but NUL joins".
    **{
        f"a {command} format joined by a space": _form(
            git_separator_problems, f"def f(run):\n    return run(['git', '{command}', '{option}'])\n"
        )
        for command, option in (
            ("for-each-ref", "--format=%(refname) %(objectname)"),
            ("log", "--pretty=format:%H %s"),
        )
    },
    # Each command prints the other's NUL as the text it is: `git log --format=%H%00%s` prints `%00`.
    **{
        f"a {command} format joined by the other command's NUL": _form(
            git_separator_problems, f"def f(run):\n    return run(['git', '{command}', {options}])\n"
        )
        for command, options in (
            ("for-each-ref", "'--format=%(refname)%x00%(objectname)'"),
            ("log", "'--no-show-signature', '--format=%H%00%s'"),
        )
    },
    "a for-each-ref format joined by NUL": _form(
        git_separator_problems,
        "def f(run):\n    return run(['git', 'for-each-ref', '--format=%(refname)%00%(objectname)'])\n",
        refused=False,
    ),
    # "no split of a program's output, git's among it, with `splitlines()`, bound or unbound as
    # `str.splitlines(out)`, and after what keeps the text, as `out.strip().splitlines()` does".
    **{
        f"a split of git's output by {form}": _form(
            output_split_problems, f"def f(client):\n    out = client.output(['describe', 'HEAD'])\n    {split}\n"
        )
        for form, split in (
            ("splitlines()", "return out.splitlines()"),
            ("splitlines() of the call", "return client.output(['describe', 'HEAD']).splitlines()"),
            ("str.splitlines(out)", "return str.splitlines(out)"),
            ("strip().splitlines()", "return out.strip().splitlines()"),
            ("rstrip().splitlines()", "return out.rstrip().splitlines()"),
            ("str.strip(out).splitlines()", "return str.strip(out).splitlines()"),
            ("str.splitlines(out.strip())", "return str.splitlines(out.strip())"),
            ("a name bound to strip()", "text = out.strip()\n    return text.splitlines()"),
            ("str(out).splitlines()", "return str(out).splitlines()"),
            ("a slice's splitlines()", "return out[1:].splitlines()"),
            ("decode().splitlines()", "return out.decode().splitlines()"),
        )
    },
    # "no `strip()`, `lstrip()`, `rstrip()`, or `split()` of git's output given no argument", bound or unbound.
    **{
        f"a trim of git's output by {form}": _form(
            git_separator_problems,
            f"def f(client):\n    out = client.output(['symbolic-ref', '--short', 'HEAD'])\n    return {trim}\n",
        )
        for form, trim in (
            ("strip()", "out.strip()"),
            ("lstrip()", "out.lstrip()"),
            ("rstrip()", "out.rstrip()"),
            ("split()", "out.split()"),
            ("str.strip(out)", "str.strip(out)"),
            ("str.split(out)", "str.split(out)"),
            ("strip() of the call", "client.output(['rev-parse', 'HEAD']).strip()"),
            ("strip() of a stdout", "client.run(['config', '--get', 'x']).stdout.strip()"),
            ("strip() of an answer or nothing", "(client.quiet_output(['symbolic-ref', 'HEAD']) or '').strip()"),
            ("rsplit()", "out.rsplit()"),
            ("strip(None)", "out.strip(None)"),
            ("split(None)", "out.split(None)"),
            ("split(maxsplit=1)", "out.split(maxsplit=1)"),
            ("split(None, 1)", "out.split(None, 1)"),
            ("split(sep=None)", "out.split(sep=None)"),
            ("strip(chars=None)", "out.strip(chars=None)"),
            ("str.split(out, None)", "str.split(out, None)"),
            ("str.rsplit(out)", "str.rsplit(out)"),
        )
    },
    # "a call whose first argument is a literal `git`, or whose function's name has the word git in it, counts for
    # any subcommand", one its arguments name only at run time included.
    "a trim of a git-named call's output whose subcommand its arguments name at run time": _form(
        git_separator_problems, "def f(git_in, arguments):\n    return git_in(*arguments).stdout.strip()\n"
    ),
    "a trim of a call starting with a literal git": _form(
        git_separator_problems, "def f(run):\n    return run(['git', 'update-ref', 'x']).strip()\n"
    ),
    "a trim of a call starting with a dashed git program": _form(
        git_separator_problems, "def f(run):\n    return run(['git-update-ref', 'x']).strip()\n"
    ),
    # "a call whose first argument is a path to git or to a dashed program, or `git.exe`, is git's only when its
    # function's name says git, while one that opens with `git-` names git whatever follows, as `git-update-ref.exe`".
    **{
        f"a trim of {call}, {'refused' if refused else 'a stated limit'}": _form(
            git_separator_problems, f"def f(run, git_run):\n    return {call}.strip()\n", refused=refused
        )
        for call, refused in (
            ("run(['/usr/bin/git', 'update-ref', 'x'])", False),
            ("run(['git.exe', 'update-ref', 'x'])", False),
            ("run(['/usr/lib/git-core/git-update-ref', 'x'])", False),
            ("run(['git-update-ref.exe', 'x'])", True),
            ("git_run(['/usr/bin/git', 'update-ref', 'x'])", True),
        )
    },
    "a trim of a git-named call whose subcommand is a name its caller gives": _form(
        git_separator_problems,
        "def f(git_in, checkout, runner, command):\n    return git_in(checkout, runner, command).stdout.strip()\n",
    ),
    "a trim of a literal git call whose subcommand is a name": _form(
        git_separator_problems, "def f(run, name):\n    return run(['git', name]).stdout.strip()\n"
    ),
    "a trim of a call whose arguments run no git at all": _form(
        git_separator_problems, "def f(run, arguments):\n    return run(*arguments).stdout.strip()\n", refused=False
    ),
    **{
        f"a {form} of git's output that keeps what a name holds": _form(
            git_separator_problems,
            f"def f(client):\n    out = client.output(['symbolic-ref', '--short', 'HEAD'])\n    return {trim}\n",
            refused=False,
        )
        for form, trim in (
            ("strip('\\n')", "out.strip('\\n')"),
            ("split on a tab", "out.split('\\t')"),
            ("split on a tab once", "out.split('\\t', maxsplit=1)"),
            ("rsplit on a tab", "out.rsplit(sep='\\t')"),
            ("split on NUL", "str.split(out, '\\0')"),
            ("removesuffix", "out.removesuffix('\\n')"),
            ("strip() of a literal", "' x '.strip()"),
        )
    },
    # "or any subcommand of a call whose function's dotted name has the word git in it", GitHub not counting.
    "a trim of a git-named call's update-index": _form(
        git_separator_problems, "def f(git_output):\n    return git_output('update-index', '--verbose').split()\n"
    ),
    "a splitlines() of a git-named call's update-index": _form(
        output_split_problems,
        "def f(self):\n    return self.git('update-index', '--verbose', '-z', '--add').splitlines()\n",
    ),
    "a trim of a subcommand not catalogued, through a wrapper named otherwise": _form(
        git_separator_problems, "def f(quiet, root):\n    return quiet(root, 'fetch').strip()\n", refused=False
    ),
    "a trim of a catalogued subcommand through a wrapper named otherwise": _form(
        git_separator_problems, "def f(quiet, root):\n    return quiet(root, 'write-tree').strip()\n"
    ),
    "a trim of a GitHub call's output": _form(
        git_separator_problems,
        "from github_client import GitHubClient\n\n\n"
        "def f():\n    return GitHubClient().output(['pr', 'view']).strip()\n",
        refused=False,
    ),
    # "a comparison of a caught `GitError`'s `returncode` with `None` inside the `except` clause that catches it".
    **{
        f"a GitError's returncode {form}": _form(
            git_answered_problems,
            f"{imports}\n\n\ndef f(client):\n    try:\n        client.output(['status'])\n"
            f"    except {caught} as exc:\n        if {test}:\n            raise\n",
        )
        for form, imports, caught, test in (
            ("is None", "from git_client import GitError", "GitError", "exc.returncode is None"),
            ("is not None", "from git_client import GitError", "GitError", "exc.returncode is not None"),
            ("== None", "from git_client import GitError", "GitError", "exc.returncode == None"),
            ("None first", "from git_client import GitError", "GitError", "None is exc.returncode"),
            ("by the module", "import git_client", "git_client.GitError", "exc.returncode is None"),
            ("by an alias", "from git_client import GitError as Failed", "Failed", "exc.returncode is None"),
            ("among others", "from git_client import GitError", "(OSError, GitError)", "exc.returncode is None"),
            ("in a condition", "from git_client import GitError", "GitError", "ok and exc.returncode is None"),
            ("in a tuple", "from git_client import GitError", "GitError", "exc.returncode in (None, 128)"),
            ("in a list", "from git_client import GitError", "GitError", "exc.returncode not in [None, 128]"),
            ("in a set", "from git_client import GitError", "GitError", "exc.returncode in {128, None}"),
            ("read as false", "from git_client import GitError", "GitError", "not exc.returncode"),
        )
    },
    **{
        f"a {form}": _form(
            git_answered_problems,
            f"{imports}\n\n\ndef f(client, other):\n    try:\n        client.output(['status'])\n"
            f"    except {caught} as exc:\n        if {test}:\n            raise\n",
            refused=False,
        )
        for form, imports, caught, test in (
            ("GitError's answered", "from git_client import GitError", "GitError", "not exc.answered"),
            (
                "GitError's returncode set beside 0",
                "from git_client import GitError",
                "GitError",
                "exc.returncode == 0",
            ),
            (
                "GitHubError's returncode is None",
                "from github_client import GitHubError",
                "GitHubError",
                "exc.returncode is None",
            ),
            ("returncode of another value", "from git_client import GitError", "GitError", "other.returncode is None"),
        )
    },
    # "or a function given it as a parameter annotated `GitError`".
    **{
        f"a GitError parameter's returncode {form}": _form(
            git_answered_problems,
            f"{imports}\n\n\ndef could_not_run(error: {annotation}) -> bool:\n    return {test}\n",
        )
        for form, imports, annotation, test in (
            ("is None", "from git_client import GitError", "GitError", "error.returncode is None"),
            ("by the module", "import git_client", "git_client.GitError", "error.returncode is None"),
            ("in a tuple", "from git_client import GitError", "GitError", "error.returncode in (None, 1)"),
            ("read as false", "from git_client import GitError", "GitError", "not error.returncode"),
        )
    },
    "a parameter annotated otherwise": _form(
        git_answered_problems,
        "from github_client import GitHubError\n\n\n"
        "def f(error: GitHubError) -> bool:\n    return error.returncode is None\n",
        refused=False,
    ),
    # "read as true or false: the test of an `if`, a `while`, an `assert`, a conditional expression, or a
    # comprehension's filter, the operand of `not`, the argument of `bool()`, an operand of an `and` or an `or` that one
    # of those tests, and any
    # operand of an `and` or an `or` but its last".
    **{
        f"a GitError's returncode {form}": _form(
            git_answered_problems,
            "from git_client import GitError\n\n\ndef f(client, ok):\n    try:\n        client.output(['status'])\n"
            f"    except GitError as exc:\n{body}",
        )
        for form, body in (
            ("read as true", "        if exc.returncode:\n            raise\n"),
            ("read as true by bool()", "        return bool(exc.returncode)\n"),
            ("read as true in an and", "        if ok and exc.returncode:\n            raise\n"),
            ("read as true by a while", "        while exc.returncode:\n            break\n"),
            ("read as true by an assert", "        assert exc.returncode\n"),
            ("read as true by a conditional expression", "        return 1 if exc.returncode else 0\n"),
            ("read as true by a comprehension", "        return [x for x in (1,) if exc.returncode]\n"),
            ("given a default by or", "        return exc.returncode or 128\n"),
            ("bound to a name first", "        code = exc.returncode\n        if code is None:\n            raise\n"),
            (
                "bound to a name and read as true",
                "        code = exc.returncode\n        if code:\n            raise\n",
            ),
            (
                "bound by an annotated assignment",
                "        code: int | None = exc.returncode\n        return not code\n",
            ),
            ("bound by a chained assignment", "        code = held = exc.returncode\n        return held is None\n"),
            ("bound twice", "        code = exc.returncode\n        held = code\n        return held is None\n"),
            ("bound by an assignment expression", "        return (code := exc.returncode) is None\n"),
            (
                "read by a name an assignment expression binds",
                "        if (code := exc.returncode) == 1:\n            return 1\n        return code is None\n",
            ),
            ("read by getattr", "        return getattr(exc, 'returncode') is None\n"),
            ("read by getattr given a default", "        return getattr(exc, 'returncode', None) is None\n"),
            ("read by getattr as false", "        return not getattr(exc, 'returncode')\n"),
            ("read by getattr as true", "        if getattr(exc, 'returncode'):\n            raise\n"),
            (
                "bound and then rebound",
                "        code = exc.returncode\n        code = 0\n        return code is None\n",
            ),
            # "a `match` one of whose cases holds a `None` pattern", alone or among the alternatives of an or-pattern,
            # and "a `case` guard".
            (
                "matched against None",
                "        match exc.returncode:\n            case None:\n                raise\n",
            ),
            (
                "matched against None among others",
                "        match exc.returncode:\n            case 1 | None:\n                raise\n",
            ),
            (
                "bound to a name matched against None",
                "        code = exc.returncode\n        match code:\n            case 128:\n                return 1\n"
                "            case None:\n                raise\n",
            ),
            (
                "read as true by a case guard",
                "        match ok:\n            case _ if exc.returncode:\n                raise\n",
            ),
        )
    },
    # "as a lookup given its name as a constant in any form `attribute_lookups` reads".
    **{
        f"a GitError's returncode read by {form}": _form(
            git_answered_problems,
            f"{imports}\nfrom git_client import GitError\n\n\n"
            "def f(client):\n    try:\n        client.output(['status'])\n"
            f"    except GitError as exc:\n        return {lookup.format(owner='exc', name='returncode')} is None\n",
        )
        for form, imports, lookup in (
            *LOOKUP_FORMS,
            ("builtins.getattr", "import builtins", "builtins.getattr({owner}, '{name}')"),
        )
    },
    # The limits the policy's sentence states: "It does not read a `returncode` handed to another function,
    # `operator.truth` or `operator.not_` of it, a name a tuple assignment binds, or an `Annotated` or a type alias of
    # `GitError`."
    **{
        f"a GitError's returncode {form}, a stated limit": _form(
            git_answered_problems,
            "import operator\nfrom typing import Annotated\nfrom git_client import GitError\n\nFailure = GitError\n\n\n"
            "def f(client, judge):\n    try:\n        client.output(['status'])\n"
            f"    except GitError as exc:\n{body}\n\n\ndef g(error: Annotated[GitError, 'x'], other: Failure):\n"
            "    return 0\n",
            refused=False,
        )
        for form, body in (
            ("handed to another function", "        return judge(exc.returncode)"),
            ("read by operator.truth", "        return operator.truth(exc.returncode)"),
            ("read by operator.not_", "        return operator.not_(exc.returncode)"),
            ("bound by a tuple assignment", "        code, n = exc.returncode, 1\n        return code is None"),
        )
    },
    **{
        f"a parameter {form}, a stated limit": _form(
            git_answered_problems,
            f"from typing import Annotated\nfrom git_client import GitError\n\nFailure = GitError\n\n\n"
            f"def f(error: {annotation}) -> bool:\n    return error.returncode is None\n",
            refused=False,
        )
        for form, annotation in (
            ("annotated Annotated[GitError, ...]", "Annotated[GitError, 'x']"),
            ("annotated a type alias of GitError", "Failure"),
        )
    },
    **{
        f"a GitError's returncode {form}": _form(
            git_answered_problems,
            "from git_client import GitError\n\n\ndef f(client, other):\n    try:\n        client.output(['status'])\n"
            f"    except GitError as exc:\n{body}",
            refused=False,
        )
        for form, body in (
            ("returned", "        return exc.returncode\n"),
            ("set beside 128 in an if", "        if exc.returncode == 128:\n            raise\n"),
            ("given last in an or", "        return other or exc.returncode\n"),
            ("bound to a name set beside 0", "        code = exc.returncode\n        return code == 0\n"),
            ("read by getattr beside 128", "        return getattr(exc, 'returncode') == 128\n"),
            ("not read by a getattr of answered", "        return not getattr(exc, 'answered')\n"),
            ("not read by bool() of answered", "        return bool(exc.answered)\n"),
            ("of another value bound to a name", "        code = other.returncode\n        return code is None\n"),
            ("of another value read as true", "        if other.returncode:\n            raise\n"),
            (
                "of another value matched against None",
                "        match other.returncode:\n            case None:\n                raise\n",
            ),
            (
                "matched against True",
                "        match exc.returncode:\n            case True:\n                raise\n",
            ),
            (
                "matched against a value under a guard on answered",
                "        match exc.returncode:\n            case 128 if exc.answered:\n                raise\n",
            ),
        )
    },
    # "a function or an async function given it as a parameter of any kind annotated `GitError`, `GitError | None`,
    # `Optional[GitError]`, or `Union[GitError, None]`, or any of these in quotes".
    **{
        f"a GitError parameter's returncode {form}": _form(
            git_answered_problems, f"{imports}\n\n\n{definition} -> bool:\n    return error.returncode is None\n"
        )
        for form, imports, definition in (
            ("annotated GitError | None", "from git_client import GitError", "def f(error: GitError | None)"),
            ("annotated None | GitError", "from git_client import GitError", "def f(error: None | GitError)"),
            (
                "annotated Optional[GitError]",
                "from typing import Optional\nfrom git_client import GitError",
                "def f(error: Optional[GitError])",
            ),
            (
                "annotated typing.Optional[GitError]",
                "import typing\nfrom git_client import GitError",
                "def f(error: typing.Optional[GitError])",
            ),
            (
                "annotated Union[GitError, None]",
                "from typing import Union\nfrom git_client import GitError",
                "def f(error: Union[GitError, None])",
            ),
            ("annotated in quotes", "from git_client import GitError", "def f(error: 'GitError')"),
            ("annotated in quotes or None", "from git_client import GitError", "def f(error: 'GitError | None')"),
            (
                "annotated Optional in quotes",
                "from typing import Optional\nfrom git_client import GitError",
                "def f(error: 'Optional[GitError]')",
            ),
            ("keyword-only", "from git_client import GitError", "def f(*, error: GitError)"),
            ("positional-only", "from git_client import GitError", "def f(error: GitError, /)"),
            ("of an async function", "from git_client import GitError", "async def f(error: GitError)"),
        )
    },
    **{
        f"a parameter {form}": _form(
            git_answered_problems,
            f"{imports}\n\n\ndef f(error: {annotation}) -> bool:\n    return error.returncode is None\n",
            refused=False,
        )
        for form, imports, annotation in (
            (
                "annotated Optional of another error",
                "from typing import Optional\nfrom github_client import GitHubError",
                "Optional[GitHubError]",
            ),
            ("annotated another error in quotes", "from github_client import GitHubError", "'GitHubError'"),
            ("annotated a list of GitErrors", "from git_client import GitError", "list[GitError]"),
            ("annotated text that does not parse", "from git_client import GitError", "'GitError |'"),
            (
                "annotated a subscript of another generic",
                "from typing import Sequence\nfrom git_client import GitError",
                "Sequence[GitError]",
            ),
        )
    },
    "a trim of a git program's output passed by name": _form(
        git_separator_problems,
        "def f(run_tool, git):\n    return run_tool([git, '--exec-path']).output.strip()\n",
    ),
    "a trim of a git program's output an attribute holds": _form(
        git_separator_problems,
        "def f(self, run_tool):\n    return run_tool([self.git, '--exec-path']).output.strip()\n",
    ),
    "a trim of another program's output an attribute holds": _form(
        git_separator_problems,
        "def f(self, run_tool):\n    return run_tool([self.tool, '--exec-path']).output.strip()\n",
        refused=False,
    ),
    "a GitError's name reused by a GitHubError clause": _form(
        git_answered_problems,
        "from git_client import GitError\nfrom github_client import GitHubError\n\n\n"
        "def f(client):\n    try:\n        client.output(['status'])\n    except GitError as exc:\n        raise\n"
        "    try:\n        client.json(['pr'])\n    except GitHubError as exc:\n"
        "        if exc.returncode is None:\n            raise\n",
        refused=False,
    ),
    # A str() given an encoding, a formatted string, format(), %, concatenation, and a join keep the text as a str()
    # does, through each place git's output is read: a name bound to client.output, a run result's stdout, and the call.
    **{
        f"a split of {source} through {form} {place}": _form(
            output_split_problems, _placed("", f"{binding}\n({wrapper.replace('X', held)}).splitlines()", place)
        )
        for form, wrapper in TEXT_WRAPPERS
        for source, binding, held in GIT_OUTPUT_SOURCES
        for place in PLACES
    },
    # "an assignment expression" binds as an assignment does, and so do the other ways a name is bound.
    **{
        f"a split of git's output through {form} {place}": _form(
            output_split_problems, _placed("", f"out = client.output(['describe', 'HEAD'])\n{body}", place)
        )
        for form, body in (
            ("a walrus", "if (text := str(out, 'utf-8')):\n    text.splitlines()"),
            ("a walrus of the call", "if (text := client.output(['tag'])):\n    text.splitlines()"),
            ("an annotated assignment", "text: str = str(out, 'utf-8')\ntext.splitlines()"),
            ("an augmented assignment", "text = ''\ntext += out\ntext.splitlines()"),
            ("a chained assignment", "text = other = str(out, 'utf-8')\nother.splitlines()"),
            ("a tuple assignment", "text, n = out.strip(), 1\ntext.splitlines()"),
            ("str.splitlines of a formatted string", "str.splitlines(f'{out}')"),
        )
        for place in PLACES
    },
    # A module-level binding is read by a function that reads the module's name.
    "a split in a function of git's output a module-level name holds": _form(
        output_split_problems,
        "OUT = client.output(['tag'])\n\n\ndef f():\n    return OUT.splitlines()\n",
    ),
    # A count of git's output holds none of its text.
    "a split of a count of git's output": _form(
        output_split_problems,
        "def f(client):\n    out = client.output(['tag'])\n    return str(len(out)).splitlines()\n",
        refused=False,
    ),
    # A name is git's output only in the scope that binds it: g's parameter is not f's output.
    "a split of a parameter another function's output shares the name of": _form(
        output_split_problems,
        "def f(client):\n    out = client.output(['tag'])\n    return out\n\n\n"
        "def g(out):\n    return out.splitlines()\n",
        refused=False,
    ),
    "a split of git's output on a newline alone": _form(
        output_split_problems,
        "from git_client import output_lines\n\n\n"
        "def f(client):\n    return output_lines(client.output(['describe', 'HEAD']))\n",
        refused=False,
    ),
    # "any program's output": a run result's stdout or stderr, a check_output(), a communicate() or a read() of a
    # stream, a call result's output, through a name, a decode(), an index, a get(), a JSON parse, a loop or a
    # comprehension, a literal sequence looped over, and a parameter a call in the module fills, by position or by
    # keyword, split by splitlines() of str or bytes, or by text_lines, lines_and_breaks, or line_starts.
    **{
        f"a split of a program's output by {form}": _form(
            output_split_problems,
            "import json\nimport subprocess\n\nimport json_reader\n"
            "from text_lines import LINE_BREAK, line_starts, lines_and_breaks, text_lines\n\n\n"
            f"def f(command, process, run_tool, client, result, units, results):\n    {body}\n",
        )
        for form, body in (
            ("splitlines() of a stdout", "return subprocess.run(command, capture_output=True).stdout.splitlines()"),
            ("str.splitlines() of a stdout", "return str.splitlines(subprocess.run(command, text=True).stdout)"),
            ("bytes.splitlines() of a stdout", "return bytes.splitlines(subprocess.run(command).stdout)"),
            ("splitlines() of a quiet_output()", "return client.quiet_output(['config', '--list']).splitlines()"),
            (
                "splitlines() of a starred unpack of communicate()",
                "first, *rest = process.communicate()\n    return first.splitlines()",
            ),
            (
                "splitlines() of the starred part of communicate()",
                "first, *rest = process.communicate()\n    return rest[0].splitlines()",
            ),
            ("text_lines of a parameter's output", "return text_lines(result.output.decode('utf-8'))"),
            (
                "text_lines of a looped result's output",
                "for unit, result in zip(units, results):\n        text_lines(result.output)",
            ),
            ("splitlines() of a stderr", "return subprocess.run(command, capture_output=True).stderr.splitlines()"),
            (
                "splitlines() of a stdout's bytes",
                "result = subprocess.run(command, capture_output=True)\n    return bytes(result.stdout).splitlines()",
            ),
            ("splitlines() of check_output()", "return subprocess.check_output(command).splitlines()"),
            ("splitlines() of getoutput()", "return subprocess.getoutput('x').splitlines()"),
            ("splitlines() of communicate()", "out, err = process.communicate()\n    return out.splitlines()"),
            ("splitlines() of a stream's read()", "return process.stdout.read().splitlines()"),
            ("splitlines() of a call's output", "return run_tool(command).output.splitlines()"),
            (
                "splitlines() of a bound call's output",
                "result = run_tool(command)\n    return result.output.splitlines()",
            ),
            ("text_lines of a stdout", "return text_lines(subprocess.run(command, text=True).stdout)"),
            (
                "text_lines of a decoded stdout",
                "return text_lines(subprocess.run(command, capture_output=True).stdout.decode())",
            ),
            ("text_lines by keyword", "return text_lines(text=subprocess.check_output(command, text=True))"),
            ("lines_and_breaks of a stdout", "return lines_and_breaks(subprocess.run(command).stdout)"),
            ("line_starts of a stdout", "return line_starts(subprocess.run(command).stdout)"),
            ("line_starts at LINE_BREAK", "return line_starts(subprocess.run(command).stdout, LINE_BREAK)"),
            (
                "text_lines of a JSON parse's field",
                "return text_lines(json.loads(subprocess.check_output(command))['text'])",
            ),
            (
                "text_lines of a json_reader parse's get()",
                "data = json_reader.loads(subprocess.check_output(command))\n    return text_lines(data.get('text'))",
            ),
            (
                "text_lines of an item looped over",
                "for item in json_reader.loads(subprocess.check_output(command)):\n        text_lines(item['text'])",
            ),
            (
                "text_lines in a comprehension",
                "data = json.loads(subprocess.check_output(command))\n"
                "    return [text_lines(item) for item in data.values()]",
            ),
            (
                "text_lines of a literal sequence looped over",
                "result = subprocess.run(command, text=True)\n"
                "    for stream in (result.stderr, result.stdout):\n        text_lines(stream)",
            ),
        )
    },
    **{
        f"a split of a program's output a parameter takes {form}": _form(
            output_split_problems,
            "import subprocess\n\nfrom text_lines import text_lines\n\n\n"
            f"def read(name, output):\n    return text_lines(output)\n\n\n"
            f"def f(command):\n    return read('x', {given})\n",
        )
        for form, given in (
            ("by position", "subprocess.check_output(command, text=True)"),
            ("by keyword", "output=subprocess.check_output(command, text=True)"),
        )
    },
    **{
        f"a split of {form}": _form(
            output_split_problems,
            "import subprocess\n\nfrom git_client import output_lines\n"
            "from text_lines import LINE_FEED, line_starts, program_lines, text_lines\n\n\n"
            f"def f(command, client, path, run_tool):\n    {body}\n",
            refused=False,
        )
        for form, body in (
            ("a program's output by program_lines", "return program_lines(subprocess.run(command).stdout)"),
            ("git's output by output_lines", "return output_lines(client.run(['log']).stdout)"),
            ("a program's output at LINE_FEED", "return line_starts(subprocess.run(command).stdout, LINE_FEED)"),
            ("a program's output on a newline", "return subprocess.run(command).stdout.split('\\n')"),
            ("a file's text", "return text_lines(path.read_text(encoding='utf-8'))"),
            ("a file at a commit", "return text_lines(client.file_at('HEAD', 'a.md', directory='.').decode())"),
            (
                "a file at a commit a git-named reader gives",
                "text = _read_git_file(client, 'HEAD', 'a.md').decode('utf-8')\n    return text_lines(text)",
            ),
            ("what another function returns", "return text_lines(run_tool(command).text())"),
            ("what a callable the module is given returns", "return text_lines(run_tool(command)[0])"),
            ("a field of what GitHubClient.json gives", "return text_lines(client.json(['pr', 'view'])['body'])"),
            ("an output's count", "return text_lines(str(len(subprocess.run(command).stdout)))"),
        )
    },
    # An argument after a starred one fills a parameter no reading can place, so none is seeded.
    "a split of a parameter an argument after a starred one fills": _form(
        output_split_problems,
        "import subprocess\n\nfrom text_lines import text_lines\n\n\ndef read(name, output):\n"
        "    return text_lines(output)\n\n\n"
        "def f(command, names):\n    return read(*names, subprocess.check_output(command, text=True))\n",
        refused=False,
    ),
    "a split of a method's parameter a call through self fills": _form(
        output_split_problems,
        "import subprocess\n\nfrom text_lines import text_lines\n\n\nclass Reader:\n"
        "    def read(self, output):\n        return text_lines(output)\n\n"
        "    def run(self, command):\n        return self.read(subprocess.check_output(command, text=True))\n",
        refused=False,
    ),
    "a split of a parameter no call in the module fills with a program's output": _form(
        output_split_problems,
        "from text_lines import text_lines\n\n\ndef read(output):\n    return text_lines(output)\n\n\n"
        "def f(path):\n    return read(path.read_text(encoding='utf-8'))\n",
        refused=False,
    ),
    # "a file a process start is handed as its stdout or stderr, read back": through a with target, the path a file is
    # opened from, a conditional expression, an assignment, and a parameter a call in the module fills, either way; a
    # streaming handle's read(), readline(), and errors(), through a with target, a parameter annotated as one, and an
    # attribute of self; a field of a class the module defines that a call of it fills with output, by position or by
    # keyword; a regular expression's sub(), subn(), or split(), through re or a compiled pattern; and the file an
    # OUTPUT_SOURCES entry `function.parameter` declares a program's log. Each splits with `SPLIT`, which the refused
    # rows give as text_lines and the passing rows as program_lines.
    **{
        f"a {verdict} of {form}": _form(
            output_split_problems,
            OUTPUT_FORM_IMPORTS + body.replace("SPLIT", splitter),
            refused=splitter == "text_lines",
        )
        for form, body in OUTPUT_FORMS
        for verdict, splitter in (("split", "text_lines"), ("program_lines split", "program_lines"))
    },
    **{
        f"a split of {form}": _form(output_split_problems, OUTPUT_FORM_IMPORTS + body, refused=False)
        for form, body in OUTPUT_FORMS_NOT_FOLLOWED
    },
    # "a one-argument `int()` ... that converts a regular-expression group, a stripped one and a `findall` result's
    # included": an item of the list findall returns, reached by an index, through a name bound to the list, by a loop
    # or a comprehension over it, or by an index into one of its tuples.
    **{
        f"int() of findall's {form}": _form(int_parse_problems, f"import re\n\n\ndef f(t):\n    {body}\n")
        for form, body in (
            ("first item", "return int(re.findall('[0-9]+', t)[0])"),
            ("last item, stripped", "return int(re.findall('[0-9 ]+', t)[-1].strip())"),
            ("item through a bound name", "values = re.findall('[0-9]+', t)\n    return int(values[0])"),
            (
                "item through an annotated name",
                "values: list[str] = re.findall('[0-9]+', t)\n    return int(values[0])",
            ),
            (
                "item through a compiled pattern",
                "pattern = re.compile('[0-9]+')\n    values = pattern.findall(t)\n    return int(values[0])",
            ),
            ("tuple element in a comprehension", "return [int(p[0]) for p in re.findall('([0-9]+)-([0-9]+)', t)]"),
            ("tuple element by index", "return int(re.findall('([0-9]+)-([0-9]+)', t)[0][1])"),
            ("tuple unpacked", "a, b = re.findall('([0-9]+)-([0-9]+)', t)[0]\n    return int(b)"),
            ("item in a loop", "for v in re.findall('[0-9]+', t):\n        return int(v)"),
            ("item in a comprehension", "return [int(v) for v in re.findall('[0-9]+', t)]"),
            ("items mapped through int", "return list(map(int, re.findall('[0-9]+', t)))"),
        )
    },
    # "resolving names through its imports": findall's result and a value fullmatch, match, or search admitted, by
    # every spelling of the call, read in a function and across module-level statements alike.
    **_regex_forms(
        "findall",
        {
            "findall's first item": "n = int(F('[0-9]+', t)[0])",
            "a list findall's result is bound to": "items = F('[0-9]+', t)\nn = int(items[0])",
            "an item of a loop over findall": "for v in F('[0-9]+', t):\n    n = int(v)",
            "items mapped over findall": "n = list(map(int, F('[0-9]+', t)))",
        },
    ),
    **{
        key: row
        for method in ("fullmatch", "match", "search")
        for key, row in _regex_forms(
            method, {f"a value {method} admitted": "if F('[0-9]+', t):\n    n = int(t)"}
        ).items()
    },
    **{
        f"int() of a value {form} admitted {place}": _form(int_parse_problems, _placed(imports, body, place))
        for form, imports, body in (
            (
                "a compiled pattern's fullmatch",
                "import re",
                "P = re.compile('[0-9]+')\nif P.fullmatch(t):\n    n = int(t)",
            ),
            ("re.Pattern.fullmatch", "import re", "if re.Pattern.fullmatch(P, t):\n    n = int(t)"),
            ("a walrus's match", "import re", "if m := re.match('([0-9]+)', t):\n    n = int(m.group(1))"),
        )
        for place in PLACES
    },
    # "a one-argument `int()` or `float()`": float() reads every Unicode digit, nan, and inf, and past a float's
    # range gives an infinity, so it converts no group and no value a digit test admitted either.
    **{
        f"float() of {form}": _form(int_parse_problems, f"import re\n\n\ndef f(t, headers):\n    {body}\n")
        for form, body in (
            ("a group", "return float(re.match('([0-9]+)', t).group(1))"),
            ("a value isdigit() admitted", "if t.isdigit():\n        return float(t)"),
            (
                "a header isdigit() admitted",
                "if headers.get('a', '').isdigit():\n        return float(headers.get('a', ''))",
            ),
            ("findall's items mapped through float", "return list(map(float, re.findall('[0-9]+', t)))"),
        )
    },
    "float() of text no test admitted": _form(int_parse_problems, "def f(t):\n    return float(t)\n", refused=False),
    # A module-level binding is read by a function that reads the module's name.
    "int() in a function of a module-level findall list": _form(
        int_parse_problems, "import re\n\nITEMS = re.findall('[0-9]+', T)\n\n\ndef f():\n    return int(ITEMS[0])\n"
    ),
    # A name is a group's only in the scope that binds it: g's parameter is not f's list.
    "int() of a parameter another function's findall list shares the name of": _form(
        int_parse_problems,
        "import re\n\n\ndef f(t):\n    items = re.findall('[0-9]+', t)\n    return items\n\n\n"
        "def g(items):\n    return int(items[0])\n",
        refused=False,
    ),
    # A function the module defines under re's name is no re function.
    "int() of a findall the module defines": _form(
        int_parse_problems,
        "def findall(p, t):\n    return [t]\n\n\ndef f(t):\n    return int(findall('[0-9]+', t)[0])\n",
        refused=False,
    ),
    # re's function tests its second argument, the text; the pattern it is given first is no value it admits.
    "int() of the pattern fullmatch was given": _form(
        int_parse_problems,
        "import re as r\n\n\ndef f(t, p):\n    if r.fullmatch(p, t):\n        return int(p)\n",
        refused=False,
    ),
    # A call such as next() or pop() hands back an item the policy does not follow; the paragraph names this limit.
    "int() of findall's item through next()": _form(
        int_parse_problems,
        "import re\n\n\ndef f(t):\n    return int(next(iter(re.findall('[0-9]+', t))))\n",
        refused=False,
    ),
    # A count of the list findall returns is no group.
    "int() of findall's count": _form(
        int_parse_problems, "import re\n\n\ndef f(t):\n    return int(len(re.findall('[0-9]+', t)))\n", refused=False
    ),
    # "an `add_argument` ... whose `type` is `int` or `float`, by name, through an alias, a `getattr` of a constant
    # name, or a `functools.partial` of one", read each way the call may run.
    **{
        f"an option read with {form}": _form(int_parse_problems, f"{imports}\n\n{body}\n")
        for form, imports, body in (
            ("type=int", "import argparse", "argparse.ArgumentParser().add_argument('--pull', type=int)"),
            ("type=float", "import argparse", "argparse.ArgumentParser().add_argument('--ratio', type=float)"),
            ("type=builtins.int", "import builtins", "PARSER.add_argument('--pull', type=builtins.int)"),
            ("an imported alias of int", "from builtins import int as whole", "P.add_argument('--n', type=whole)"),
            ("a name bound to int", "WHOLE = int", "P.add_argument('--n', type=WHOLE)"),
            ("a getattr of int", "import builtins", "P.add_argument('--n', type=getattr(builtins, 'int'))"),
            ("a partial of int", "import functools", "P.add_argument('--n', type=functools.partial(int, base=10))"),
            ("a ** of a literal", "import argparse", "P.add_argument('--n', **{'type': int})"),
            ("a dict() of keywords", "import argparse", "P.add_argument('--n', **dict(type=float))"),
            (
                "a partial of add_argument",
                "import functools",
                "add = functools.partial(P.add_argument, type=int)\nadd('--n')",
            ),
            ("getattr of add_argument", "import argparse", "getattr(P, 'add_argument')('--n', type=int)"),
            (
                "a subparser's add_argument",
                "import argparse",
                "argparse.ArgumentParser().add_subparsers().add_parser('a').add_argument('--n', type=int)",
            ),
        )
    },
    # "and on an `int()` or `float()` of its own parameter, stripped or not, in a function or a lambda the module
    # gives an `add_argument` as its `type`".
    **{
        f"an option's type function that converts its parameter {form}": _form(
            int_parse_problems, f"import argparse\n\n{body}\n"
        )
        for form, body in (
            ("with int()", "def count(value):\n    return int(value)\n\n\nP.add_argument('--n', type=count)"),
            ("stripped", "def count(value):\n    return int(value.strip())\n\n\nP.add_argument('--n', type=count)"),
            ("with a base", "def count(value):\n    return int(value, 10)\n\n\nP.add_argument('--n', type=count)"),
            ("with float()", "def ratio(value):\n    return float(value)\n\n\nP.add_argument('--r', type=ratio)"),
            (
                "through a method call",
                "def count(value):\n    return int(value.replace(',', ''))\n\n\nP.add_argument('--n', type=count)",
            ),
            ("through an index", "def count(value):\n    return int(value[1:])\n\n\nP.add_argument('--n', type=count)"),
            (
                "through a local name",
                "def count(value):\n    text = value.lower()\n    return int(text)\n\n\n"
                "P.add_argument('--n', type=count)",
            ),
            (
                "through a local name bound later in the walk",
                "def count(value):\n    if value:\n        return int(text)\n    text = value.strip()\n\n\n"
                "P.add_argument('--n', type=count)",
            ),
            ("in a lambda", "P.add_argument('--n', type=lambda value: int(value))"),
            ("in a lambda bound to a name", "COUNT = lambda value: int(value)\nP.add_argument('--n', type=COUNT)"),
            (
                "in a function defined in a function",
                "def build(p):\n    def count(value):\n        return int(value)\n\n"
                "    p.add_argument('--n', type=count)",
            ),
            (
                "through builtins",
                "import builtins\n\n\ndef count(value):\n    return builtins.int(value)\n\n\n"
                "P.add_argument('--n', type=count)",
            ),
            # Each function a name may be bound to is read, not only the last binding's.
            (
                "and is one of two a name is bound to",
                "def count(value):\n    return int(value)\n\n\ndef name(value):\n    return value\n\n\n"
                "if X:\n    KIND = count\nelse:\n    KIND = name\nP.add_argument('--n', type=KIND)",
            ),
        )
    },
    # Each binding of an option's type, and of the call that reads it, is read, not only the last.
    **{
        f"an option read with {form}": _form(int_parse_problems, f"import argparse\nimport functools\n\n{body}\n")
        for form, body in (
            (
                "a name bound to int and to a partial of str",
                "if X:\n    KIND = int\nelse:\n    KIND = functools.partial(str)\nP.add_argument('--n', type=KIND)",
            ),
            (
                "a call bound to print and to add_argument",
                "if X:\n    add = print\nelse:\n    add = P.add_argument\nadd('--n', type=int)",
            ),
        )
    },
    **{
        f"an option {form}": _form(
            int_parse_problems, f"import argparse\n\nimport whole_number\n\n{body}\n", refused=False
        )
        for form, body in (
            ("read with whole_number.argument", "P.add_argument('--pull', type=whole_number.argument(1))"),
            ("read with type=str", "P.add_argument('--name', type=str)"),
            ("whose default is an int()", "P.add_argument('--n', default=int('3'), type=whole_number.argument())"),
            ("type keyword of a call that is no add_argument", "P.set_defaults(type=int)"),
            (
                "type function that reads through whole_number",
                "def count(value):\n    return whole_number.read(value, ValueError(value))\n\n\n"
                "P.add_argument('--n', type=count)",
            ),
            (
                "type function that converts what is not its parameter",
                "def count(value):\n    return int(len(value))\n\n\nP.add_argument('--n', type=count)",
            ),
            # A type built by a call, as a factory's inner function, is read only by what the call resolves to:
            # the policy's stated limit, so the inner function's int() passes.
            (
                "type a factory builds",
                "def factory():\n    def inner(value):\n        return int(value)\n\n    return inner\n\n\n"
                "P.add_argument('--n', type=factory())",
            ),
            # A type function another module defines is read only by what it resolves to: the policy reads one module
            # at a time, so an imported function's int() passes here, the policy's stated limit.
            ("type function another module defines", "from helpers import count\n\nP.add_argument('--n', type=count)"),
            # A function given the parameter computes something else from it, as len() does, so it is no text of it.
            (
                "type function that converts a function's result on its parameter",
                "def count(value):\n    return int(len(value.strip()))\n\n\nP.add_argument('--n', type=count)",
            ),
            # A function the module never gives as a type is held only to the group and digit-test rules.
            ("function given to no add_argument", "def count(value):\n    return int(value)"),
            # The parameter is the type function's own, not a name an inner function binds over it.
            (
                "type function whose inner function converts its own name",
                "def count(value):\n    def inner():\n        value = '1'\n        return int(value)\n\n"
                "    return inner()\n\n\nP.add_argument('--n', type=count)",
            ),
            ("read with no type", "P.add_argument('--name')"),
            # The type is the function the scope owning its name defines, not one of that name another scope defines.
            (
                "type function whose name another scope's converting function shares",
                "def count(value):\n    return whole_number.read(value, ValueError(value))\n\n\n"
                "def build():\n    def count(value):\n        return int(value)\n\n    return count\n\n\n"
                "P.add_argument('--n', type=count)",
            ),
            # Nor is it any other function of that scope.
            (
                "type function beside a converting function given to no add_argument",
                "def other(value):\n    return int(value)\n\n\n"
                "def count(value):\n    return whole_number.read(value, ValueError(value))\n\n\n"
                "P.add_argument('--n', type=count)",
            ),
        )
    },
    # "an `add_argument` whose `type` is `float` and whose option string, `dest`, or `metavar` names a time".
    **{
        f"a float time by its {where}": _form(
            time_option_problems,
            f"import argparse\n\nparser = argparse.ArgumentParser()\nparser.add_argument({arguments}, type=float)\n",
        )
        for where, arguments in (
            ("option string", "'--timeout'"),
            ("dest", "'--wait', dest='timeout'"),
            ("metavar", "'--wait', metavar='SECONDS'"),
        )
    },
    "a float that names no time": _form(
        time_option_problems,
        "import argparse\n\nparser = argparse.ArgumentParser()\nparser.add_argument('--ratio', type=float)\n",
        refused=False,
    ),
    # "a split(), rsplit(), partition(), or rpartition() of a name, bound or unbound as str.split(line), or of a method
    # call's result or a subscript on the name ... inside the branch of an `if` or a conditional expression whose test
    # ... calls the name's startswith() with a fact word and a space ... or in a comprehension one of whose `if` clauses
    # does, where the module builds a string that starts with that word and a space".
    **{
        f"a fact line split back {form}": _form(python_checks.fact_split_problems, _fact_module(body, build))
        for form, body, build in FACT_SPLIT_FORMS
    },
    **{
        f"a fact line read {form}": _form(python_checks.fact_split_problems, _fact_module(body, build), refused=False)
        for form, body, build in FACT_SPLIT_PASSES
    },
}


@pytest.mark.parametrize(
    ("policy", "path", "text", "refused"), list(DOCUMENTED_FORMS.values()), ids=list(DOCUMENTED_FORMS)
)
def test_each_policy_refuses_every_form_its_documentation_names(
    policy: FormsPolicy, path: str, text: str, refused: bool
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {path: text})
        found = policy(root, sorted(file for file in root.rglob("*") if file.is_file()))
    if refused:
        assert found, f"{policy.__name__} passed {path}"
        assert all(problem.startswith(path) for problem in found), found
    else:
        assert found == []


def run_claim_policy(
    policy: Callable[[Path, list[Path]], list[str]], allowance: str, source: str, owner: str
) -> list[str]:
    """What a claim policy reports over the claim fixture: `source` in a skill's module, a suite, a suites' helper below
    tests/, and the claim's owner `owner`, and a tools/ module whose `allowance` maps a scope to an empty reason."""
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(
            root,
            {
                "skills/alpha/scripts/alpha.py": source,
                "skills/alpha/scripts/test_alpha.py": source,
                "tests/support/helper.py": source,
                owner: source,
                "tools/broken.py": f"{allowance} = {{'scope': ''}}\n",
            },
        )
        return policy(root, sorted(root.rglob("*.py")))


PROCESS_SOURCE = """\
import os
import subprocess as sp
from asyncio import create_subprocess_exec

from bounded_process import without_repository_variables


def inherits():
    sp.run(["git", "status"])
    sp.Popen(["git"], env=dict(os.environ))


def cleared():
    sp.run(["git"], env=without_repository_variables(os.environ))
    env = without_repository_variables(os.environ)
    env.update({"LC_ALL": "C"})
    return sp.check_output(["git"], env=env)


def handed(env, options):
    sp.call(["git"], env=env)
    sp.check_call(["git"], **options)


def rebound():
    env = without_repository_variables(os.environ)
    env = {}
    sp.run(["git"], env=env)


async def started():
    await create_subprocess_exec("git", env=os.environ)


def sanctioned():
    sp.run(["git"])


PROCESS_ENV_ALLOWED = {"sanctioned": "a reason", "stale": "a reason"}
"""


GIT_ANSWERED_SOURCE = """\
from git_client import GitError


def handled(client):
    try:
        client.output(["status"])
    except GitError as exc:
        return exc.returncode is None


def given(error: GitError) -> bool:
    return error.returncode in (None, 128)


def sanctioned(error: GitError) -> bool:
    return error.returncode is None


GIT_ANSWERED_ALLOWED = {"sanctioned": "a reason", "stale": "a reason"}
"""


def test_git_answered_policy_holds_its_owner_suites_and_allowance() -> None:
    # git_client.py, the owner, a suite, and a tests/ helper are not read; a sanctioned scope passes; a stale or
    # empty entry fails.
    reads = (
        "reads a GitError's returncode is None as git not running, though git_client raises one without an exit code "
        "for an answer in the wrong shape; read GitError.answered, or state why in GIT_ANSWERED_ALLOWED"
    )
    alpha = "skills/alpha/scripts/alpha.py"
    found = run_claim_policy(
        python_checks.git_answered_problems,
        "GIT_ANSWERED_ALLOWED",
        GIT_ANSWERED_SOURCE,
        python_checks.GIT_STATUS_OWNER,
    )
    assert found == [
        f"{alpha}:8 {reads}",
        f"{alpha}:12 {reads}",
        f"{alpha}: GIT_ANSWERED_ALLOWED allows stale, which holds nothing it sanctions; remove the entry",
        "tools/broken.py: GIT_ANSWERED_ALLOWED must map each function, class, or assignment to its reason",
    ]


def test_process_environment_policy_refuses_a_start_that_may_keep_the_repository_variables() -> None:
    keeps = "git's repository-selecting variables; run it through ejryan89-skill-core's bounded_process, pass "
    keeps += "env=without_repository_variables(...), or state why in PROCESS_ENV_ALLOWED"
    alpha = "skills/alpha/scripts/alpha.py"
    assert run_claim_policy(
        python_checks.process_environment_problems,
        "PROCESS_ENV_ALLOWED",
        PROCESS_SOURCE,
        "skills/ejryan89-skill-core/scripts/bounded_process.py",
    ) == [
        f"{alpha}:9 starts subprocess.run with no env, so it keeps {keeps}",
        f"{alpha}:10 starts subprocess.Popen with an env that may keep {keeps}",
        f"{alpha}:21 starts subprocess.call with an env that may keep {keeps}",
        f"{alpha}:22 starts subprocess.check_call with an env that may keep {keeps}",
        f"{alpha}:28 starts subprocess.run with an env that may keep {keeps}",
        f"{alpha}:32 starts asyncio.create_subprocess_exec with an env that may keep {keeps}",
        f"{alpha}: PROCESS_ENV_ALLOWED allows stale, which holds nothing it sanctions; remove the entry",
        "tools/broken.py: PROCESS_ENV_ALLOWED must map each function, class, or assignment to its reason",
    ]


# A type parameter binds its name to a type, never to a cleared environment, in its body and in the annotation scope
# around it, which holds its annotations and a type statement's value.
@pytest.mark.parametrize(
    ("start", "line"),
    [
        pytest.param("def start[env]():\n    return subprocess.run(['x'], env=env)\n", 5, id="in the body"),
        pytest.param("def start[*env](x: subprocess.run(['x'], env=env)):\n    pass\n", 4, id="in an annotation"),
        pytest.param("type Start[**env] = subprocess.run(['x'], env=env)\n", 4, id="in a type statement's value"),
    ],
)
def test_process_environment_policy_refuses_an_env_a_type_parameter_binds(start: str, line: int) -> None:
    source = f"import subprocess\n\n\n{start}"
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"skills/alpha/scripts/alpha.py": source})
        found = python_checks.process_environment_problems(root, sorted(root.rglob("*.py")))
    assert [problem.split(" ", 1)[0] for problem in found] == [f"skills/alpha/scripts/alpha.py:{line}"]


CLEARED_PREFIX = """\
import os
import subprocess

from bounded_process import without_repository_variables


def start():
    env = without_repository_variables(os.environ)
"""


# Each change in place of a cleared environment the design row's "whose environment may keep them" covers: one that
# can add a key from elsewhere, or adds a repository variable, is refused.
@pytest.mark.parametrize(
    "change",
    [
        pytest.param("env.update(os.environ)", id="an update from inherited input"),
        pytest.param("env.update(GIT_DIR='x')", id="an update naming a repository variable"),
        pytest.param("env.update({'git_dir': 'x'})", id="a dict naming a repository variable in another case"),
        pytest.param("env.update({**os.environ})", id="a dict that unpacks another"),
        pytest.param("env.update(os.environ, LC_ALL='C')", id="an update of a mapping and a clear keyword"),
        pytest.param("env['GIT_DIR'] = os.environ.get('GIT_DIR', '')", id="a subscript assignment of one"),
        pytest.param("env[name] = 'x'", id="a subscript assignment of a key no one can read"),
        pytest.param("env.setdefault('GIT_DIR', 'x')", id="a setdefault of one"),
        pytest.param("env |= os.environ", id="an augmented union from inherited input"),
    ],
)
def test_process_environment_policy_refuses_a_cleared_env_changed_from_an_unproven_source(change: str) -> None:
    source = f"{CLEARED_PREFIX}    name = 'x'\n    {change}\n    return subprocess.run(['x'], env=env, check=False)\n"
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"skills/alpha/scripts/alpha.py": source})
        found = python_checks.process_environment_problems(root, sorted(root.rglob("*.py")))
    assert [problem.split(" ", 1)[0] for problem in found] == ["skills/alpha/scripts/alpha.py:11"]


# Changes in place proven to add no repository variable: every key they can add is a constant naming none.
@pytest.mark.parametrize(
    "change",
    [
        pytest.param("env.update({'LC_ALL': 'C'})", id="an update of a constant dict"),
        pytest.param("env.update(LC_ALL=os.environ.get('LANG', 'C'))", id="a clear keyword whatever its value"),
        pytest.param("env['LC_ALL'] = os.environ.get('LANG', 'C')", id="a subscript assignment of a clear key"),
        pytest.param("env.setdefault('LC_ALL', 'C')", id="a setdefault of a clear key"),
        pytest.param("env |= {'LC_ALL': 'C'}", id="an augmented union of a constant dict"),
        pytest.param("env.pop('LC_ALL', None)", id="a removal, which adds nothing"),
    ],
)
def test_process_environment_policy_passes_a_cleared_env_changed_only_by_clear_keys(change: str) -> None:
    source = f"{CLEARED_PREFIX}    {change}\n    return subprocess.run(['x'], env=env, check=False)\n"
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"skills/alpha/scripts/alpha.py": source})
        assert python_checks.process_environment_problems(root, sorted(root.rglob("*.py"))) == []


# The paragraph's "a name its function binds only to one and changes in place, by an update, a setdefault, a subscript
# assignment, or |=, only with constant keys": the mapping reached any other way, through another name, a call it is
# passed to, a closure, an unbound or stored method, or a function changing a module-level name, is refused.
@pytest.mark.parametrize(
    "change",
    [
        pytest.param("e = env\n    e['GIT_DIR'] = 'x'", id="an alias"),
        pytest.param("e, _ = env, 1\n    e.update(os.environ)", id="an alias by a tuple assignment"),
        pytest.param("holder = [env]\n    holder[0].update(os.environ)", id="a container holding it"),
        pytest.param("dict.update(env, os.environ)", id="dict.update"),
        pytest.param("u = env.update\n    u(os.environ)", id="a stored bound method"),
        pytest.param("operator.setitem(env, 'GIT_DIR', 'x')", id="operator.setitem"),
        pytest.param("env.__setitem__('GIT_DIR', 'x')", id="a dunder setitem"),
        pytest.param("env.__ior__(os.environ)", id="a dunder union"),
        pytest.param("getattr(env, 'update')(os.environ)", id="getattr of a method"),
        pytest.param("change(env)", id="a helper given it"),
        pytest.param("change(environment=env)", id="a helper given it by keyword"),
        pytest.param("def g():\n        env.update(os.environ)\n\n    g()", id="a closure that updates it"),
        pytest.param("def g():\n        env['GIT_DIR'] = 'x'\n\n    g()", id="a closure that assigns a key"),
        pytest.param("(lambda: env.update(os.environ))()", id="a lambda that updates it"),
        pytest.param("env.update(os.environ) if name else None", id="an update in an expression"),
    ],
)
def test_process_environment_policy_refuses_a_cleared_env_reached_another_way(change: str) -> None:
    source = (
        "import operator\n"
        + CLEARED_PREFIX
        + f"    name = 'x'\n    {change}\n    return subprocess.run(['x'], env=env, check=False)  # read\n\n\n"
        "def change(environment=None):\n    return environment\n"
    )
    line = next(number for number, text in enumerate(source.splitlines(), 1) if text.endswith("# read"))
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"skills/alpha/scripts/alpha.py": source})
        found = python_checks.process_environment_problems(root, sorted(root.rglob("*.py")))
    assert [problem.split(" ", 1)[0] for problem in found] == [f"skills/alpha/scripts/alpha.py:{line}"]


MODULE_CLEARED = """\
import os
import subprocess

from bounded_process import without_repository_variables

ENV = without_repository_variables(os.environ)
"""


# A name the module's top level binds is no function's, so a start in a function given it is refused as before; one at
# the top level passes only while nothing anywhere in the module changes the name but the paragraph's constant keys.
@pytest.mark.parametrize(
    ("body", "refused"),
    [
        pytest.param("subprocess.run(['x'], env=ENV, check=False)  # read\n", False, id="a start beside it"),
        pytest.param(
            "\n\ndef change():\n    ENV.update(os.environ)\n\n\nsubprocess.run(['x'], env=ENV, check=False)  # read\n",
            True,
            id="a function that updates it",
        ),
        pytest.param(
            "\n\ndef change():\n    ENV['LC_ALL'] = 'C'\n\n\nsubprocess.run(['x'], env=ENV, check=False)  # read\n",
            False,
            id="a function that sets a clear key",
        ),
        pytest.param(
            "\n\ndef read():\n    return ENV.get('PATH')\n\n\nsubprocess.run(['x'], env=ENV, check=False)  # read\n",
            False,
            id="a function that reads it",
        ),
        pytest.param(
            "\n\ndef start():\n    return subprocess.run(['x'], env=ENV, check=False)  # read\n",
            True,
            id="a start in a function",
        ),
    ],
)
def test_process_environment_policy_reads_a_module_level_cleared_env_across_the_module(
    body: str, refused: bool
) -> None:
    source = MODULE_CLEARED + body
    line = next(number for number, text in enumerate(source.splitlines(), 1) if text.endswith("# read"))
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"skills/alpha/scripts/alpha.py": source})
        found = python_checks.process_environment_problems(root, sorted(root.rglob("*.py")))
    assert [problem.split(" ", 1)[0] for problem in found] == ([f"skills/alpha/scripts/alpha.py:{line}"] * refused)


# Reads, removals, and the start itself leave the mapping as its bindings make it.
@pytest.mark.parametrize(
    "use",
    [
        pytest.param("path = env.get('PATH')", id="a get"),
        pytest.param("path = env['PATH']", id="a subscript read"),
        pytest.param("known = 'PATH' in env", id="a membership test"),
        pytest.param("pairs = list(env.items())", id="an items view"),
        pytest.param("copied = env.copy()\n    copied.update(os.environ)", id="a copy changed apart"),
        pytest.param("del env['LC_ALL']", id="a deleted key"),
        pytest.param("def g():\n        return env.get('PATH')\n\n    g()", id="a closure that reads it"),
        pytest.param("subprocess.run(['y'], env=env, check=False)", id="another start given it"),
        # The paragraph's named limit: a reach through globals() or vars() is not read.
        pytest.param("vars()['env'].update(os.environ)", id="a reach through vars(), a named limit"),
    ],
)
def test_process_environment_policy_passes_a_cleared_env_only_read(use: str) -> None:
    source = f"{CLEARED_PREFIX}    {use}\n    return subprocess.run(['x'], env=env, check=False)\n"
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"skills/alpha/scripts/alpha.py": source})
        assert python_checks.process_environment_problems(root, sorted(root.rglob("*.py"))) == []


LINK_SOURCE = """\
import os
from os.path import islink
from pathlib import Path

from deployer import platform_support
from deployer.platform_support import is_junction
from link_probe import is_link_or_junction


def tests(path: Path) -> list[bool]:
    return [path.is_symlink(), os.path.islink(path), islink(path), path.is_junction()]


def reads(path):
    return os.lstat(path).st_file_attributes, getattr(os.lstat(path), "st_file_attributes", 0)


def conforms(path):
    return is_link_or_junction(path), is_junction(path), platform_support.is_junction(path)


def told_apart(entry):
    return entry.is_symlink()


LINK_TEST_ALLOWED = {"told_apart": "names which kind of link it refuses", "stale": "a reason"}
"""


def test_link_test_policy_refuses_a_link_test_outside_link_probe() -> None:
    alpha = "skills/alpha/scripts/alpha.py"
    found = run_claim_policy(
        python_checks.link_test_problems,
        "LINK_TEST_ALLOWED",
        LINK_SOURCE,
        "skills/ejryan89-skill-core/scripts/link_probe.py",
    )
    remedy = (
        "; call ejryan89-skill-core's link_probe, the one link test, which reads a symbolic link and a junction alike, "
        "or state why in LINK_TEST_ALLOWED"
    )
    assert found == [
        *(f"{alpha}:11 tests for a link with {test}{remedy}" for test in ("is_symlink", "islink", "islink")),
        f"{alpha}:11 tests for a link with is_junction{remedy}",
        *(f"{alpha}:15 tests for a link with st_file_attributes{remedy}" for _ in range(2)),
        f"{alpha}: LINK_TEST_ALLOWED allows stale, which holds nothing it sanctions; remove the entry",
        "tools/broken.py: LINK_TEST_ALLOWED must map each function, class, or assignment to its reason",
    ]


OPTION_DEFAULT_SOURCE = """\
import argparse

NAMES = ("--unnamed",)


def main(arguments):
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", default="")
    parser.add_argument("--since", nargs="?", const="", metavar="REF")
    parser.add_argument("name", nargs="?", default='')
    parser.add_argument("--kept", default="")
    parser.add_argument(*NAMES, default="")
    parser.add_argument("--absent", default=None)
    parser.add_argument("--given", nargs="?", const="HEAD", default=None)
    parser.add_argument("--blank", default=" ")
    parser.add_argument("--number", type=int, default=0)
    parser.add_argument("--raw", default=b"")
    parser.add_argument("--joined", default=f"" "")
    parser.add_argument("--filled", default=f"{NAMES}")
    parser.set_defaults(home="")
    commands = parser.add_subparsers()
    commands.add_parser("x").add_argument("--nested", action="append", nargs="?", const="", default=[])
    return parser.parse_args(arguments)


OPTION_DEFAULT_ALLOWED = {"--kept": "an empty list adds nothing, as no option does", "--stale": "a reason"}
"""


def test_option_default_policy_refuses_an_empty_default_or_const_on_an_option() -> None:
    alpha = "skills/alpha/scripts/alpha.py"
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(
            root,
            {
                alpha: OPTION_DEFAULT_SOURCE,
                "skills/alpha/scripts/test_alpha.py": OPTION_DEFAULT_SOURCE,
                "tests/support/helper.py": OPTION_DEFAULT_SOURCE,
                "tools/conforming.py": "import argparse\n\nargparse.ArgumentParser().add_argument('--x', const='-')\n",
                "tools/broken.py": "OPTION_DEFAULT_ALLOWED = {'--x': ''}\n",
            },
        )
        found = python_checks.option_default_problems(root, sorted(root.rglob("*.py")))
    default = (
        'the default "", so the option given an empty value reads as the option left out; default to None and test '
        "it with `is not None`, or state why in OPTION_DEFAULT_ALLOWED"
    )
    const = (
        'the const "", so the option given an empty value reads as the option given bare; give the bare form a value '
        "no command line can type, or state why in OPTION_DEFAULT_ALLOWED"
    )
    assert found == [
        f"{alpha}:8 gives --home {default}",
        f"{alpha}:9 gives --since {const}",
        f"{alpha}:10 gives name {default}",
        f'{alpha}:12 gives an option whose first name is no string literal the default "", which '
        "OPTION_DEFAULT_ALLOWED cannot name; name the option with a string literal first",
        f"{alpha}:18 gives --joined {default}",
        f"{alpha}:22 gives --nested {const}",
        f"{alpha}: OPTION_DEFAULT_ALLOWED allows --stale, which holds nothing it sanctions; remove the entry",
        "tools/broken.py: OPTION_DEFAULT_ALLOWED must map each option to its reason",
    ]


JSON_SOURCE = """\
import json
import json as j
from json import JSONDecoder, load
from json.decoder import JSONDecoder as Decoder

import json_reader


def parses(text, handle):
    return json.loads(text), j.load(handle), load(handle), JSONDecoder(), Decoder(), json.decoder.JSONDecoder()


def conforms(text):
    return json_reader.loads(text), json_reader.raw_decode(text), json.dumps(text), json.JSONDecodeError


def own(value):
    return json.loads(json.dumps(value))


JSON_PARSE_ALLOWED = {"own": "parses the text it just serialized", "stale": "a reason"}
"""


FACT_SPLIT_SOURCE = """\
def build(lines, value):
    lines.append(f"FACT {value}")


def kept(line):
    if line.startswith("FACT "):
        return line.split()[1]
    return ""


def refused(lines):
    return {line.split()[1] for line in lines if line.startswith("FACT ")}


FACT_SPLIT_ALLOWED = {"kept": "the value is one of a fixed set of words", "stale": "a reason"}
"""
# A module whose only string that starts with its fact word is its own allowance's reason, which builds no line.
FACT_SPLIT_SELF_EXCUSED = """\
def kept(line):
    if line.startswith("SELF "):
        return line.split()[1]
    return ""


FACT_SPLIT_ALLOWED = {"kept": "SELF lines hold one word"}
"""


def test_fact_split_policy_refuses_an_unsanctioned_split_and_a_stale_or_self_kept_entry() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(
            root,
            {
                SCRIPT: FACT_SPLIT_SOURCE,
                "skills/alpha/scripts/test_alpha.py": FACT_SPLIT_SOURCE,
                "tools/self_excused.py": FACT_SPLIT_SELF_EXCUSED,
                "tools/broken.py": "FACT_SPLIT_ALLOWED = {'scope': ''}\n",
            },
        )
        found = python_checks.fact_split_problems(root, sorted(root.rglob("*.py")))
    assert found == [
        f"{SCRIPT}:12 splits its own FACT line back into fields with split() of line: a value that holds a space moves "
        "every later field; carry each value beside the line where it is built, or state why in FACT_SPLIT_ALLOWED",
        f"{SCRIPT}: FACT_SPLIT_ALLOWED allows stale, which holds nothing it sanctions; remove the entry",
        "tools/broken.py: FACT_SPLIT_ALLOWED must map each function, class, or assignment to its reason",
        "tools/self_excused.py: FACT_SPLIT_ALLOWED allows kept, which holds nothing it sanctions; remove the entry",
    ]


def test_json_parse_policy_refuses_a_parse_outside_json_reader() -> None:
    alpha = "skills/alpha/scripts/alpha.py"
    found = run_claim_policy(
        python_checks.json_parse_problems,
        "JSON_PARSE_ALLOWED",
        JSON_SOURCE,
        "skills/ejryan89-skill-core/scripts/json_reader.py",
    )
    remedy = (
        ", which keeps a repeated key's last value and reads NaN; call ejryan89-skill-core's json_reader, the one "
        "parse of JSON, or state why in JSON_PARSE_ALLOWED"
    )
    parsers = ("json.loads", "json.load", "json.load", "json.JSONDecoder")
    assert found == [
        *(f"{alpha}:10 parses JSON with {parser}{remedy}" for parser in parsers),
        *(f"{alpha}:10 parses JSON with json.decoder.JSONDecoder{remedy}" for _ in range(2)),
        f"{alpha}: JSON_PARSE_ALLOWED allows stale, which holds nothing it sanctions; remove the entry",
        "tools/broken.py: JSON_PARSE_ALLOWED must map each function, class, or assignment to its reason",
    ]


JSON_WRITE_SOURCE = """\
import json
import json as j
from json import dump, dumps
from pathlib import Path

import json_writer
from atomic_file import create_bytes, replace_text


def writes(path, handle, value):
    json.dump(value, handle), j.dump(value, handle), dump(value, handle)
    path.write_text(json.dumps(value) + "\\n", encoding="utf-8")
    replace_text(path, dumps(value, indent=2))
    text = json.dumps(value)
    line = text + "\\n"
    handle.write(line.encode("utf-8"))


def conforms(path, handle, value):
    json_writer.write(path, value)
    path.write_text(json_writer.dumps(value), encoding="utf-8")
    message = f"cannot write {json.dumps(str(path))}"
    handle.write("plain text")
    return json.dumps(value), message


def other(path, value):
    text = "unrelated"
    path.write_text(text)


def piped(stream, value):
    stream.write(json.dumps(value))


def respelled(path, stream, data, values):
    if (text := json.dumps(data)): path.write_text(text)
    text2, other = json.dumps(data), ""; path.write_text(text2)
    for text3 in [json.dumps(data)]: path.write_text(text3)
    alias = json.dump; alias(data, stream)
    getattr(json, "dump")(data, stream)
    path.write_text(json.JSONEncoder().encode(data))
    encoder = json.JSONEncoder(indent=2); stream.writelines(encoder.iterencode(data))
    write = stream.write; write(json.dumps(data))
    with open_text(json.dumps(data)) as text4: path.write_text(text4)
    first, *rest = json.dumps(data), ""; path.write_text(first)
    path.write_text("".join(chunk for chunk in json.JSONEncoder().iterencode(data)))
    create_bytes(path, json.dumps(data).encode())


def respelled_conforms(path, data):
    text5, other = json.dumps(data), "plain"; path.write_text(other)
    encoder = json.JSONEncoder(); path.write_text(str(encoder))
    for item in ["plain", "text"]: path.write_text(item)


JSON_WRITE_ALLOWED = {"piped": "writes a message to a pipe no file holds", "stale": "a reason"}
"""


def test_json_write_policy_refuses_a_json_write_outside_json_writer() -> None:
    alpha = "skills/alpha/scripts/alpha.py"
    found = run_claim_policy(
        python_checks.json_write_problems,
        "JSON_WRITE_ALLOWED",
        JSON_WRITE_SOURCE,
        "skills/ejryan89-skill-core/scripts/json_writer.py",
    )
    remedy = (
        "; call ejryan89-skill-core's json_writer, the one writer of JSON, which refuses NaN and a lone surrogate at "
        "the write, or state why in JSON_WRITE_ALLOWED"
    )
    assert found == [
        *(f"{alpha}:11 writes JSON with json.dump{remedy}" for _ in range(3)),
        *(f"{alpha}:{line} writes JSON text to a file or a stream{remedy}" for line in (12, 13, 16)),
        *(f"{alpha}:{line} writes JSON text to a file or a stream{remedy}" for line in (37, 38, 39)),
        *(f"{alpha}:40 writes JSON with json.dump{remedy}" for _ in range(2)),
        f"{alpha}:41 writes JSON with json.dump{remedy}",
        *(f"{alpha}:{line} writes JSON text to a file or a stream{remedy}" for line in (42, 43, 44, 45, 46, 47, 48)),
        f"{alpha}: JSON_WRITE_ALLOWED allows stale, which holds nothing it sanctions; remove the entry",
        "tools/broken.py: JSON_WRITE_ALLOWED must map each function, class, or assignment to its reason",
    ]


# An encoder a sanctioned module defines, as an OWNER_ONLY_ALLOWED entry lets one, is followed into each module that
# subclasses or calls it, through an import, a re-export, and a package's __init__, as the ctypes policy follows a base.
JSON_ENCODER_OWNER = """import json


class Encoder(json.JSONEncoder):
    pass


class Outer:
    class Inner(json.JSONEncoder):
        pass


class Plain:
    pass
"""
JSON_ENCODER_WRITE = "\n\ndef save(path, data):\n    path.write_text({}.encode(data))\n"


@pytest.mark.parametrize(
    ("modules", "refused"),
    [
        pytest.param(
            {"skills/alpha/scripts/alpha.py": "from owner import Encoder\n\n\nclass Sub(Encoder):\n    pass\n"},
            ["skills/alpha/scripts/alpha.py:9"],
            id="a subclass of an encoder imported by name",
        ),
        pytest.param(
            {"skills/alpha/scripts/alpha.py": "import owner\n\n\nclass Sub(owner.Encoder):\n    pass\n"},
            ["skills/alpha/scripts/alpha.py:9"],
            id="a subclass of an encoder read off its module",
        ),
        pytest.param(
            {
                "skills/alpha/scripts/middle.py": "from owner import Encoder\n\n\nclass Middle(Encoder):\n    pass\n",
                "skills/alpha/scripts/alpha.py": "from middle import Middle\n\n\nclass Sub(Middle):\n    pass\n",
            },
            ["skills/alpha/scripts/alpha.py:9"],
            id="a subclass of a subclass in a third module",
        ),
        pytest.param(
            {
                "skills/alpha/scripts/middle.py": "from owner import Encoder as Renamed\n",
                "skills/alpha/scripts/alpha.py": "import middle\n\n\nclass Sub(middle.Renamed):\n    pass\n",
            },
            ["skills/alpha/scripts/alpha.py:9"],
            id="a subclass of an encoder a third module re-exports",
        ),
        pytest.param(
            {
                "tools/kit/__init__.py": JSON_ENCODER_OWNER,
                "skills/alpha/scripts/alpha.py": "from kit import Encoder\n\n\nclass Sub(Encoder):\n    pass\n",
            },
            ["skills/alpha/scripts/alpha.py:9"],
            id="a subclass of an encoder a package's __init__ defines",
        ),
        pytest.param(
            {"skills/alpha/scripts/alpha.py": "from owner import Outer\n\n\nclass Sub(Outer.Inner):\n    pass\n"},
            ["skills/alpha/scripts/alpha.py:9"],
            id="a subclass of a nested encoder",
        ),
        pytest.param(
            {
                "skills/alpha/scripts/middle.py": "from json import JSONEncoder\n",
                "skills/alpha/scripts/alpha.py": "from middle import JSONEncoder\n\n\nclass Sub(JSONEncoder):\n"
                "    pass\n",
            },
            ["skills/alpha/scripts/alpha.py:9"],
            id="a subclass of JSONEncoder a third module re-exports",
        ),
        pytest.param(
            {"skills/alpha/scripts/alpha.py": "from owner import Encoder as Sub\n"},
            ["skills/alpha/scripts/alpha.py:5"],
            id="a call of an encoder another module defines",
        ),
        pytest.param(
            {"skills/alpha/scripts/alpha.py": "from owner import Plain\n\n\nclass Sub(Plain):\n    pass\n"},
            [],
            id="a subclass of a class that is no encoder",
        ),
        pytest.param(
            {"skills/alpha/scripts/alpha.py": "from elsewhere import Encoder\n\n\nclass Sub(Encoder):\n    pass\n"},
            [],
            id="a base from a module the policy does not read",
        ),
        pytest.param(
            {
                "skills/alpha/scripts/first.py": "from second import Sub\n",
                "skills/alpha/scripts/second.py": "from first import Sub\n",
                "skills/alpha/scripts/alpha.py": "from first import Sub\n",
            },
            [],
            id="a cycle of re-exports",
        ),
    ],
)
def test_json_write_policy_follows_an_encoder_another_module_defines(
    modules: dict[str, str], refused: list[str]
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        modules = {
            path: source + JSON_ENCODER_WRITE.format("Sub()") if path.endswith("alpha.py") else source
            for path, source in modules.items()
        }
        write_fixture_tree(root, {"skills/ejryan89-skill-core/scripts/owner.py": JSON_ENCODER_OWNER, **modules})
        found = python_checks.json_write_problems(root, sorted(root.rglob("*.py")))
    assert [problem.split(" ", 1)[0] for problem in found] == refused
    assert all("writes JSON text to a file or a stream" in problem for problem in found), found


# An encoder subclass the writing module defines itself, at its top level, in a function, or in a class, is reached
# from that module by its own name, and a module-level alias of one is followed from a module that imports it.
@pytest.mark.parametrize(
    ("modules", "refused"),
    [
        pytest.param(
            {
                "skills/alpha/scripts/alpha.py": "import json\n\n\nclass Base(json.JSONEncoder):\n    pass\n\n\n"
                "class Sub(Base):\n    pass\n\n\ndef save(path, data):\n    path.write_text(Sub().encode(data))\n"
            },
            "skills/alpha/scripts/alpha.py:13",
            id="a subclass of a subclass its module defines",
        ),
        pytest.param(
            {
                "skills/alpha/scripts/alpha.py": "import json\n\n\ndef save(path, data):\n"
                "    class Base(json.JSONEncoder):\n        pass\n\n    class Sub(Base):\n        pass\n\n"
                "    path.write_text(Sub().encode(data))\n"
            },
            "skills/alpha/scripts/alpha.py:11",
            id="a subclass of a subclass its function defines",
        ),
        pytest.param(
            {
                "skills/alpha/scripts/alpha.py": "import json\n\nBase = dict\n\n\ndef save(path, data):\n"
                "    class Base(json.JSONEncoder):\n        pass\n\n    class Sub(Base):\n        pass\n\n"
                "    path.write_text(Sub().encode(data))\n"
            },
            "skills/alpha/scripts/alpha.py:13",
            id="a subclass of a function's encoder that a module-level name of its name does not hide",
        ),
        pytest.param(
            {
                "skills/alpha/scripts/alpha.py": "import json\n\n\nclass Sub(json.JSONEncoder):\n    pass\n\n\n"
                "def save(path, data):\n    path.write_text(Sub.encode(Sub(), data))\n"
            },
            "skills/alpha/scripts/alpha.py:9",
            id="an encode called on its module's encoder class with the encoder first",
        ),
        pytest.param(
            {
                "skills/alpha/scripts/middle.py": "import json\n\n\nclass _Hidden(json.JSONEncoder):\n    pass\n\n\n"
                "Encoder = _Hidden\n",
                "skills/alpha/scripts/alpha.py": "from middle import Encoder\n\n\nclass Sub(Encoder):\n    pass\n\n\n"
                "def save(path, data):\n    path.write_text(Sub().encode(data))\n",
            },
            "skills/alpha/scripts/alpha.py:9",
            id="a subclass of an encoder another module binds to a name of its own",
        ),
    ],
)
def test_json_write_policy_follows_an_encoder_its_own_module_defines(modules: dict[str, str], refused: str) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, modules)
        found = python_checks.json_write_problems(root, sorted(root.rglob("*.py")))
    assert [problem.split(" ", 1)[0] for problem in found] == [refused]
    assert "writes JSON text to a file or a stream" in found[0], found


def test_json_write_policy_names_a_module_it_cannot_parse_and_reads_the_rest() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(
            root,
            {
                "skills/alpha/scripts/alpha.py": "def broken(:\n",
                "skills/alpha/scripts/beta.py": "import json\n\n\ndef save(path, data):\n"
                "    path.write_text(json.dumps(data))\n",
            },
        )
        found = python_checks.json_write_problems(root, sorted(root.rglob("*.py")))
    assert found[0] == "skills/alpha/scripts/alpha.py does not parse: invalid syntax at line 1"
    assert [problem.split(" ", 1)[0] for problem in found[1:]] == ["skills/alpha/scripts/beta.py:5"]


def rebinding_scanner(arms: int, last: str) -> str:
    """A scanner in the common loop-with-branches style: a loop that rebinds `index` from `after`, which each of
    `arms` branches binds from `index`, the last one to `last`, and a write of what the loop read."""
    branches = "".join(
        f"        elif line[index] == {chr(ord('a') + arm)!r}:\n            after = "
        f"{last if arm == arms - 1 else f'index + {arm + 2}'}\n"
        for arm in range(arms)
    )
    return (
        "import json\n\n\ndef scan(line, stream):\n    index = 0\n    while index < len(line):\n"
        f"        after = index + 1\n        if not line:\n            after = len(line)\n{branches}"
        "        index = after\n    stream.write(line[:index])\n"
    )


@pytest.mark.parametrize(
    ("last", "refused"),
    [
        pytest.param("index + 10", [], id="no branch holds JSON text"),
        pytest.param("index + len(json.dumps(line))", ["skills/alpha/scripts/alpha.py:31"], id="the last branch does"),
    ],
)
def test_json_write_policy_reads_each_binding_of_a_rebound_loop_variable_once(last: str, refused: list[str]) -> None:
    # A walk that followed each path through the bindings read the ten bindings of `after` once per order they can
    # be reached in, so its reads grew exponentially with the branches; read once each, they no longer grow
    # exponentially.
    reads = 0
    bound_values = validation_support.bound_values

    def counted(node: ast.expr, resolver: Any) -> list[ast.expr]:
        nonlocal reads
        reads += 1
        if reads > 2000:
            raise AssertionError("the JSON-write policy read a name's bindings more than 2000 times")
        return bound_values(node, resolver)

    with tempfile.TemporaryDirectory() as temporary, mock.patch.object(python_checks, "bound_values", counted):
        root = Path(temporary)
        write_fixture_tree(root, {"skills/alpha/scripts/alpha.py": rebinding_scanner(10, last)})
        found = python_checks.json_write_problems(root, sorted(root.rglob("*.py")))
    assert [problem.split(" ", 1)[0] for problem in found] == refused


def test_json_write_policy_with_no_module_to_read_could_not_measure() -> None:
    # Only the writer itself, a suite, and a file outside the claim roots: nothing the policy reads.
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(
            root,
            {
                "skills/ejryan89-skill-core/scripts/json_writer.py": "import json\n\njson.dump(1, None)\n",
                "skills/alpha/scripts/test_alpha.py": "import json\n\njson.dump(1, None)\n",
                "docs/notes.py": "import json\n\njson.dump(1, None)\n",
            },
        )
        found = python_checks.json_write_problems(root, sorted(root.rglob("*.py")))
    assert found == ["no module the claims read was read, so the json.dumps write policy could not judge anything"]


ENCODING_SOURCE = """\
import gzip
import io as text_io
import lzma
import os
import subprocess as sp
import tarfile
import tempfile
from io import TextIOWrapper as Wrapper
from pathlib import Path
from tempfile import NamedTemporaryFile


def opened(path: Path, mode: str, stream, fd: int, options: dict, archive) -> None:
    open(path)  # refused: opens text with open()
    open(path, "w")  # refused: opens text with open()
    open(path, mode=mode)  # refused: opens text with open()
    open(path, "w", encoding=None)  # refused: opens text with open()
    open(path, "rb")
    open(path, "w", -1, "utf-8")
    open(path, "w", encoding="locale")
    open(path, "w", **options)
    text_io.open(path, "a")  # refused: opens text with io.open()
    os.fdopen(fd, "w")  # refused: opens text with os.fdopen()
    Wrapper(stream)  # refused: opens text with io.TextIOWrapper()
    Wrapper(stream, "utf-8")
    path.read_text()  # refused: opens text with read_text()
    path.read_text("utf-8")
    path.write_text("x")  # refused: opens text with write_text()
    path.write_text("x", encoding="utf-8")
    path.open()  # refused: opens text with open()
    path.open("w", encoding="utf-8")
    path.open("rb")
    archive.open(path.name)
    tarfile.open(path)
    os.open(path, os.O_RDONLY)
    NamedTemporaryFile("w")  # refused: opens text with tempfile.NamedTemporaryFile()
    NamedTemporaryFile("w", encoding="utf-8")
    tempfile.TemporaryFile()
    tempfile.SpooledTemporaryFile(0, "w+")  # refused: opens text with tempfile.SpooledTemporaryFile()
    gzip.open(path, "rt")  # refused: opens text with gzip.open()
    gzip.open(path)
    lzma.open(path, "rt", encoding="utf-8")
    sp.run(["git"], text=True)  # refused: decodes subprocess.run's output as text
    sp.check_output(["git"], universal_newlines=True)  # refused: decodes subprocess.check_output's output as text
    sp.run(["git"], text=True, encoding="utf-8")
    sp.run(["git"], text=False)
    sp.run(["git"])


def sanctioned(path: Path) -> str:
    return path.read_text()


ENCODING_ALLOWED = {"sanctioned": "reads what a program wrote in the locale's encoding", "stale": "a reason"}
"""


def test_encoding_policy_refuses_text_io_that_names_no_encoding() -> None:
    remedy = (
        " without an encoding, which reads the locale's before Python 3.15 and UTF-8 from it; pass encoding=, "
        '"locale" where the locale\'s is meant, or state why in ENCODING_ALLOWED'
    )
    refused = [
        (number, line.partition("# refused: ")[2])
        for number, line in enumerate(ENCODING_SOURCE.splitlines(), start=1)
        if "# refused: " in line
    ]
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        # A skill's module, its suite, and a suites' support module are all read: suites are what drift by version.
        names = ["skills/alpha/scripts/alpha.py", "skills/alpha/scripts/test_alpha.py", "tests/support/helper.py"]
        write_fixture_tree(
            root,
            {
                **dict.fromkeys(names, ENCODING_SOURCE),
                "tools/broken.py": "ENCODING_ALLOWED = {'scope': ''}\n",
                "docs/outside.py": "open('notes.txt')\n",
            },
        )
        found = python_checks.encoding_problems(root, sorted(root.rglob("*.py")))
    assert found == [
        *(
            entry
            for name in names
            for entry in [
                *(f"{name}:{number} {what}{remedy}" for number, what in refused),
                f"{name}: ENCODING_ALLOWED allows stale, which holds nothing it sanctions; remove the entry",
            ]
        ),
        "tools/broken.py: ENCODING_ALLOWED must map each function, class, or assignment to its reason",
    ]


def test_encoding_policy_with_no_python_to_read_could_not_measure() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"docs/outside.py": "open('notes.txt')\n", "skills/alpha/SKILL.md": "open()\n"})
        found = python_checks.encoding_problems(root, sorted(root.rglob("*.*")))
    assert found == ["no Python file under the format roots was read, so the encoding policy could not judge anything"]


def test_claim_policies_read_the_policies_their_runner_and_the_root_modules() -> None:
    # The claims speak of the repository's Python, so a policy's own reader is held to them as a skill's is; a suite
    # and the suites' support trees stay out.
    parse = "import json\n\njson.loads('1')\n"
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        held = ["conftest.py", "deploy.py", "tests/run_validation.py", "tests/validation/policy.py"]
        write_fixture_tree(
            root, dict.fromkeys([*held, "tests/validation/test_policy.py", "tests/deployer/harness.py"], parse)
        )
        found = python_checks.json_parse_problems(root, sorted(root.rglob("*.py")))
    assert [problem.split(" ", 1)[0] for problem in found] == [f"{name}:3" for name in held]


def test_a_policy_scope_fails_for_each_module_it_skips_and_each_stale_omission() -> None:
    modules = ["deploy.py", "skills/a/scripts/a.py", "tests/deployer/harness.py", "tests/validation/policy.py"]
    assert scope_problems("p", modules, ("skills", "deploy.py", "tests/validation"), {"tests": "support"}) == []
    assert scope_problems("p", modules, ("skills", "tests"), {"tools": "gone", "deploy.py": " "}) == [
        "p leaves out deploy.py without a reason",
        "p leaves out tools, which holds no module the policy does not already read",
    ]
    assert scope_problems("p", modules, ("skills", "tests/validation"), {}) == [
        f"p does not read {name}; add its root to the policy's scope, or state why it is left out"
        for name in ("deploy.py", "tests/deployer/harness.py")
    ]


CONTENT_READER_SOURCE = """\
import json


class Refused(ValueError):
    pass


CONTENT_ERRORS = (Refused, json.JSONDecodeError)
CONTENT_READERS = ("read",)


def read(text):
    return text


def quote(text):
    return text


def _private(text):
    return text
"""

CONTENT_CALLER_SOURCE = """\
import contextlib
import json

import reader
from reader import read

FAMILY = (*reader.CONTENT_ERRORS, OSError)


class Mine(reader.Refused):
    pass


def narrow(text):
    try:
        return reader.read(text)
    except json.JSONDecodeError:
        return None


def io_only(path):
    with contextlib.suppress(OSError):
        read(path)


def through(text):
    return read(text)


def via(text):
    try:
        return through(text)
    except reader.Refused:
        return None


def subclass(text):
    try:
        return read(text)
    except Mine:
        return None


def reraised(text):
    try:
        return read(text)
    except reader.Refused:
        raise
    except json.JSONDecodeError:
        return None


def whole(text):
    try:
        return read(text)
    except FAMILY:
        return None


def wider(text):
    with contextlib.suppress(ValueError):
        return through(text)


def unrelated(text):
    try:
        return read(text)
    except KeyError:
        return None


def nested(text):
    try:
        def inner():
            return read(text)
        return inner
    except OSError:
        return None


def unread(text):
    try:
        return reader.quote(text), reader._private(text)
    except OSError:
        return None


def in_handler(text):
    try:
        return text.upper()
    except AttributeError:
        return read(text)


def own(text):
    try:
        return read(text)
    except reader.Refused:
        return None


def trusted(text):
    return read(text)


def sealed(text):
    try:
        return trusted(text)
    except OSError:
        return None


class Holder:
    def method(self, text):
        try:
            return read(text)
        except OSError:
            return None


def bare(text):
    try:
        return read(text)
    except:
        return None


def broad(text):
    try:
        return read(text)
    except Exception:
        return None


def grouped(text):
    try:
        read(text)
    except* json.JSONDecodeError:
        pass


async def waited(text):
    try:
        return read(text)
    except reader.Refused:
        return None


def finally_only(text):
    try:
        try:
            return read(text)
        finally:
            text = ""
    except json.JSONDecodeError:
        return None


def entered(text):
    try:
        with contextlib.nullcontext():
            return read(text)
    except reader.Refused:
        return None


def in_finally(text):
    try:
        try:
            text = text.strip()
        finally:
            read(text)
    except json.JSONDecodeError:
        return None


async def entered_async(text):
    try:
        async with contextlib.AsyncExitStack():
            return read(text)
    except reader.Refused:
        return None


CONTENT_ERRORS_ALLOWED = {
    "own": "reads text it wrote",
    "trusted": "reads text it wrote",
    "stale": "a reason",
}
"""


CONTENT_PACKAGE_CALLER_SOURCE = """\
import json

from . import load
from .helper import fetch


def first(text):
    try:
        return load(text)
    except json.JSONDecodeError:
        return None


def second(text):
    try:
        return fetch(text)
    except json.JSONDecodeError:
        return None
"""


def test_content_errors_policy_refuses_a_handler_that_catches_part_of_a_readers_family() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(
            root,
            {
                "skills/ejryan89-skill-core/scripts/reader.py": CONTENT_READER_SOURCE,
                "skills/ejryan89-skill-core/scripts/unresolved.py": "CONTENT_ERRORS = (missing.Error,)\n",
                # A tuple that names no reader at all.
                "skills/ejryan89-skill-core/scripts/empty.py": (
                    "CONTENT_ERRORS = (ValueError,)\nCONTENT_READERS = ()\n\n\ndef read(text):\n    return text\n"
                ),
                "skills/ejryan89-skill-core/scripts/unnamed.py": (
                    "CONTENT_ERRORS = (ValueError,)\nCONTENT_READERS = ('gone',)\n\n\n"
                    "def read(text):\n    return text\n"
                ),
                "skills/alpha/scripts/alpha.py": CONTENT_CALLER_SOURCE,
                "skills/alpha/scripts/test_alpha.py": CONTENT_CALLER_SOURCE,
                # Another skill's script imported by the same name, which the model could not tell apart.
                "skills/beta/scripts/alpha.py": "",
                # A package's own module and a relative import of each form.
                "tools/__init__.py": "from reader import read\n\n\ndef load(text):\n    return read(text)\n",
                "tools/helper.py": "from reader import read\n\n\ndef fetch(text):\n    return read(text)\n",
                "tools/caller.py": CONTENT_PACKAGE_CALLER_SOURCE,
                "tools/broken.py": "CONTENT_ERRORS_ALLOWED = {'scope': ''}\n",
            },
        )
        found = python_checks.content_error_problems(root, sorted(root.rglob("*.py")), {})
    alpha = "skills/alpha/scripts/alpha.py"

    def remedy(missing: str) -> str:
        return (
            f"catches part of what a reader it calls raises, or its OSError, but not {missing}; catch the whole "
            "family, reader.CONTENT_ERRORS, or state why in CONTENT_ERRORS_ALLOWED"
        )

    both = "json.decoder.JSONDecodeError, reader.Refused"
    assert found == [
        f"skills/beta/scripts/alpha.py: {alpha} is imported as alpha too, so the content-errors policy, which reads "
        "modules by the name they are imported as, cannot read both; rename one",
        "skills/ejryan89-skill-core/scripts/empty.py: CONTENT_READERS must be a tuple naming each function the "
        "module defines that raises its CONTENT_ERRORS on content",
        "skills/ejryan89-skill-core/scripts/unnamed.py: CONTENT_READERS must be a tuple naming each function the "
        "module defines that raises its CONTENT_ERRORS on content",
        "skills/ejryan89-skill-core/scripts/unresolved.py: CONTENT_ERRORS must be a tuple of exception classes its "
        "imports name",
        f"{alpha}:15 {remedy('reader.Refused')}",
        f"{alpha}:22 {remedy(both)}",
        f"{alpha}:31 {remedy('json.decoder.JSONDecodeError')}",
        f"{alpha}:38 {remedy(both)}",
        f"{alpha}:45 {remedy('reader.Refused')}",
        f"{alpha}:115 {remedy(both)}",
        f"{alpha}:136 {remedy('reader.Refused')}",
        f"{alpha}:143 {remedy('json.decoder.JSONDecodeError')}",
        f"{alpha}:150 {remedy('reader.Refused')}",
        f"{alpha}:160 {remedy('json.decoder.JSONDecodeError')}",
        # A finally block runs inside the try that holds its statement, so the outer handler judges its reader call.
        f"{alpha}:168 {remedy('reader.Refused')}",
        f"{alpha}:178 {remedy('json.decoder.JSONDecodeError')}",
        f"{alpha}: CONTENT_ERRORS_ALLOWED allows stale, which holds nothing it sanctions; remove the entry",
        "tools/broken.py: CONTENT_ERRORS_ALLOWED must map each function, class, or assignment to its reason",
        f"tools/caller.py:8 {remedy('reader.Refused')}",
        f"tools/caller.py:15 {remedy('reader.Refused')}",
    ]


# A module's top level binds under an if, a try, a with, or a loop as it does unindented: a reader a skill-core module
# defines there, a repository function that calls one, and a name bound once to it are each read.
CONTENT_BLOCK_READER_SOURCE = """\
import json
import sys


class Refused(ValueError):
    pass


CONTENT_ERRORS = (Refused, json.JSONDecodeError)
CONTENT_READERS = ("read",)

if sys.platform:

    def read(text):
        return text
"""
CONTENT_BLOCK_CALLER_SOURCE = """\
import sys

from reader import Refused, read

if sys.platform:

    def load(text):
        return read(text)

try:
    LOAD = load
except NameError:
    pass


def through_function(text):
    try:
        return load(text)
    except Refused:
        return None


def through_name(text):
    try:
        return LOAD(text)
    except Refused:
        return None
"""


# A family's class defined under a top-level try, its CONTENT_ERRORS tuple bound under an if, and a caller's lambda
# and tuple of classes bound under an if are each read too.
CONTENT_BLOCK_FAMILY_SOURCE = """import json
import sys

try:

    class Mangled(ValueError):
        pass

except NameError:
    pass

if sys.platform:
    CONTENT_ERRORS = (Mangled, json.JSONDecodeError)
CONTENT_READERS = ("parse",)


def parse(text):
    return text
"""
CONTENT_BLOCK_FAMILY_CALLER_SOURCE = """import sys

from blocks import Mangled, parse

if sys.platform:
    PARSE = lambda text: parse(text)
    NARROW = (Mangled,)


def through_lambda(text):
    try:
        return PARSE(text)
    except Mangled:
        return None


def through_tuple(text):
    try:
        return parse(text)
    except NARROW:
        return None
"""


def test_content_errors_policy_reads_what_a_module_binds_under_a_top_level_block() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(
            root,
            {
                "skills/ejryan89-skill-core/scripts/reader.py": CONTENT_BLOCK_READER_SOURCE,
                "skills/alpha/scripts/alpha.py": CONTENT_BLOCK_CALLER_SOURCE,
                "skills/ejryan89-skill-core/scripts/blocks.py": CONTENT_BLOCK_FAMILY_SOURCE,
                "skills/gamma/scripts/gamma.py": CONTENT_BLOCK_FAMILY_CALLER_SOURCE,
            },
        )
        found = python_checks.content_error_problems(root, sorted(root.rglob("*.py")), {})

    def remedy(family: str) -> str:
        return (
            "catches part of what a reader it calls raises, or its OSError, but not json.decoder.JSONDecodeError; "
            f"catch the whole family, {family}, or state why in CONTENT_ERRORS_ALLOWED"
        )

    assert found == [
        *(f"skills/alpha/scripts/alpha.py:{line} {remedy('reader.CONTENT_ERRORS')}" for line in (17, 24)),
        *(f"skills/gamma/scripts/gamma.py:{line} {remedy('blocks.CONTENT_ERRORS')}" for line in (11, 18)),
    ]


# A core module's reader whose family on content is its own class, or its own tuple of classes, as review_io's
# read_json raises PersistenceError.
CONTENT_FAMILY_READER_SOURCE = """\
class StoreError(RuntimeError):
    pass


class Unreadable(StoreError):
    pass


class Known(ValueError):
    pass


BOTH = (StoreError, KeyError)


def load(path):
    return path


def fetch(path):
    return path


class Holder:
    def get(self, path):
        return path


def peek(path):
    return path
"""
CONTENT_FAMILY_CALLER_SOURCE = """\
import kept
import store
from elsewhere import load as other
from store import fetch, load


def narrow(path):
    try:
        return load(path)
    except OSError:
        return None


def member(path):
    try:
        return store.load(path)
    except store.Unreadable:
        return None


def whole(path):
    try:
        return load(path)
    except (store.StoreError, OSError):
        return None


def part_of_a_tuple(path):
    try:
        return fetch(path)
    except KeyError:
        return None


def unrelated(path):
    try:
        return load(path)
    except AttributeError:
        return None


def outside_the_cores(path):
    try:
        return other(path)
    except OSError:
        return None


def in_skill_core(path):
    try:
        return kept.keep(path)
    except OSError:
        return None
"""


def test_content_errors_policy_reads_the_family_named_for_a_core_reader() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(
            root,
            {
                "skills/ejryan89-skill-core/scripts/reader.py": CONTENT_READER_SOURCE,
                "skills/ejryan89-skill-core/scripts/kept.py": (
                    "class Kept(ValueError):\n    pass\n\n\ndef keep(path):\n    return path\n"
                ),
                "skills/ejryan89-code-review-core/scripts/store.py": CONTENT_FAMILY_READER_SOURCE,
                "skills/beta/scripts/elsewhere.py": (
                    "class Lost(ValueError):\n    pass\n\n\ndef load(path):\n    return path\n"
                ),
                "skills/alpha/scripts/alpha.py": CONTENT_FAMILY_CALLER_SOURCE,
            },
        )
        families = {
            "store.load": "store.StoreError",
            "store.fetch": "store.BOTH",
            "kept.keep": "kept.Kept",
            # A reader the module does not define, a family that is no class or tuple, for a reader it does define
            # too, a method, a reader outside both cores, and a module the tree does not hold.
            "store.read": "store.Known",
            "store.fetch_all": "store.Missing",
            "store.peek": "store.Missing",
            "store.Holder.get": "store.Known",
            "elsewhere.load": "elsewhere.Lost",
            "gone.load": "gone.Lost",
            # A reader its module's CONTENT_READERS already gives that module's CONTENT_ERRORS, which this entry
            # would replace.
            "reader.read": "reader.Refused",
        }
        found = python_checks.content_error_problems(root, sorted(root.rglob("*.py")), families)

    def refused(reader: str) -> str:
        return (
            f"tests/validation/python_checks.py: core_reader_families names {reader} with {families[reader]}, but "
            "each must name a module-level function of either core and the class, or the tuple of classes, it raises"
        )

    def remedy(missing: str, family: str) -> str:
        return (
            f"catches part of what a reader it calls raises, or its OSError, but not {missing}; catch the whole "
            f"family, {family}, or state why in CONTENT_ERRORS_ALLOWED"
        )

    alpha = "skills/alpha/scripts/alpha.py"
    assert found == [
        *(
            refused(reader)
            for reader in ("store.read", "store.fetch_all", "store.peek", "store.Holder.get", "elsewhere.load")
        ),
        refused("gone.load"),
        "tests/validation/python_checks.py: core_reader_families names reader.read, which its module's CONTENT_READERS "
        "already gives that module's CONTENT_ERRORS; name it in one of the two",
        f"{alpha}:8 {remedy('store.StoreError', 'store.StoreError')}",
        f"{alpha}:15 {remedy('store.StoreError', 'store.StoreError')}",
        f"{alpha}:29 {remedy('store.StoreError', 'store.BOTH')}",
        f"{alpha}:50 {remedy('kept.Kept', 'kept.Kept')}",
    ]


def test_content_errors_policy_reads_read_json_as_raising_persistence_error() -> None:
    # The repository's own table, read as validation reads it: review_io's read_json raises PersistenceError.
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(
            root,
            {
                "skills/ejryan89-skill-core/scripts/reader.py": CONTENT_READER_SOURCE,
                "skills/ejryan89-code-review-core/scripts/review_io.py": (
                    "class PersistenceError(RuntimeError):\n    pass\n\n\ndef read_json(path):\n    return path\n"
                ),
                "skills/alpha/scripts/alpha.py": (
                    "from review_io import read_json\n\n\ndef narrow(path):\n    try:\n"
                    "        return read_json(path)\n    except (OSError, ValueError):\n        return None\n"
                ),
            },
        )
        found = python_checks.content_error_problems(root, sorted(root.rglob("*.py")))
    assert found == [
        "skills/alpha/scripts/alpha.py:5 catches part of what a reader it calls raises, or its OSError, but not "
        "review_io.PersistenceError; catch the whole family, review_io.PersistenceError, or state why in "
        "CONTENT_ERRORS_ALLOWED"
    ]


def test_content_errors_policy_refuses_a_tree_whose_skill_core_names_no_reader() -> None:
    # With no reader every handler would pass, so a tree that lost its readers fails rather than passing empty.
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"skills/alpha/scripts/alpha.py": CONTENT_CALLER_SOURCE})
        found = python_checks.content_error_problems(root, sorted(root.rglob("*.py")), {})
    assert found[0] == (
        "skills/ejryan89-skill-core/scripts names no reader in a CONTENT_READERS beside its CONTENT_ERRORS, so the "
        "content-errors policy could check no handler"
    )


# A handler naming RecursionError around the fixture reader, which refuses nesting as its own family: refused when the
# reader is all it reaches, directly, through a function, by a tuple, in a suppress, beside plain methods of a value
# and a call an import resolves outside the catalogue, around or before a nested function, and in each of two handlers
# of one function, and passed when it also calls what recurses (a standard-library parser or pattern compile, a
# callable it cannot read, a method of a parameter or of what a call gave, a call of a subscript, a function calling
# itself, or one that calls one, however many calls away), when it reaches no reader, when its scope is sanctioned, or
# when the statement is a `with` of something other than a suppress. A handler naming RecursionError around a call
# that recurses in C, such as json's reader or writer, whose depth limit varies by Python version, is refused with or
# without a reader when that call is all that recurses, directly or through a function, and passed when its function
# judges the depth with nesting_depth.nests_past, before the call or after it, directly or through a function, or
# when it also calls what recurses in Python. The codec and file methods a C call's result or argument passes through,
# encode(), write_text(), and a file's write, recurse into nothing, and the parser behind ast.parse recurses in C.
CONTENT_RECURSION_CALLER_SOURCE = """\
import ast
import contextlib
import json
import os
import re
import tomllib

import nesting_depth
from reader import read

CAUGHT = (ValueError, RecursionError)
CONTENT_ERRORS_ALLOWED = {"sanctioned": "a reason"}


def load(text):
    return read(text)


def walk(value):
    return [walk(item) for item in value] if isinstance(value, list) else [value]


def walked(text):
    return walk(read(text))


def walked_twice(text):
    return walked(text)


def parse(text):
    return json.loads(text)


def direct(text):
    try:
        value = read(text)
        return value if isinstance(value, list) else None
    except (ValueError, RecursionError):
        return None


def through_function(text):
    try:
        return load(text)
    except (ValueError, RecursionError):
        return None


def through_tuple(text):
    try:
        return read(text)
    except CAUGHT:
        return None


def suppressed(text):
    with contextlib.suppress(ValueError, RecursionError):
        read(text)


def outer(text):
    def inner():
        try:
            return read(text)
        except ValueError:
            return None
        except RecursionError:
            return None

    return inner


def beside_toml(text):
    try:
        return read(text), tomllib.loads(text)
    except (ValueError, RecursionError):
        return None


def beside_a_callable(text, convert):
    try:
        return convert(read(text))
    except (ValueError, RecursionError):
        return None


def beside_a_walk(text):
    try:
        return walked(text)
    except (ValueError, RecursionError):
        return None


def beside_a_parse(text):
    try:
        return read(text), parse(text)
    except (ValueError, RecursionError):
        return None


def beside_a_method(text, parser):
    try:
        return read(text), parser.parse(text)
    except (ValueError, RecursionError):
        return None


def beside_a_decoder(text):
    try:
        return read(text), json.JSONDecoder().decode(text)
    except (ValueError, RecursionError):
        return None


def beside_a_pattern(text):
    try:
        return read(text), re.compile(text)
    except (ValueError, RecursionError):
        return None


def beside_a_deeper_walk(text):
    try:
        return walked_twice(text)
    except (ValueError, RecursionError):
        return None


def beside_a_table(text, handlers, kind):
    try:
        return read(text), handlers[kind](text)
    except (ValueError, RecursionError):
        return None


def around_plain_methods(path):
    try:
        return read(path.read_text().strip()), os.path.basename(path)
    except (ValueError, RecursionError):
        return None


def around_a_helper(text):
    try:
        value = read(text)

        def helper():
            return value

    except (ValueError, RecursionError):
        return None
    return helper


def before_a_helper(text):
    try:
        value = read(text)
    except (ValueError, RecursionError):
        value = None

    def helper():
        return value

    return helper


def twice(text):
    try:
        first = read(text)
    except (ValueError, RecursionError):
        first = None
    try:
        second = read(text)
    except (ValueError, RecursionError):
        second = None
    return first, second


def under_a_lock(text, lock):
    with lock:
        return read(text)


def without_a_reader(text):
    try:
        return int(text)
    except (ValueError, RecursionError):
        return None


def broad(text):
    try:
        return read(text)
    except Exception:
        return None


def sanctioned(text):
    try:
        return read(text)
    except (ValueError, RecursionError):
        return None


def written_alone(value):
    try:
        return json.dumps(value)
    except RecursionError:
        return None


def written_through_a_function(text):
    try:
        return parse(text)
    except RecursionError:
        return None


def suppressed_writer(value):
    with contextlib.suppress(RecursionError):
        return repr(value)


def bounded(value):
    if nesting_depth.nests_past(value, list):
        raise ValueError("nested too deep")
    return value


def judged_before(value):
    if nesting_depth.nests_past(value, list):
        return None
    try:
        return json.dumps(value)
    except RecursionError:
        return None


def judged_after(text):
    try:
        value = json.loads(text)
    except RecursionError:
        return None
    return bounded(value)


def beside_python_recursion(text):
    try:
        return json.loads(text), tomllib.loads(text)
    except RecursionError:
        return None


def written_then_encoded(value):
    try:
        return json.dumps(value).encode()
    except RecursionError:
        return None


def written_to_a_path(path, value):
    try:
        path.write_text(json.dumps(value))
    except RecursionError:
        return None


def written_to_a_file(path, value):
    try:
        with open(path, "w") as file:
            json.dump(value, file)
    except RecursionError:
        return None


def parsed_source(text):
    try:
        return ast.parse(text)
    except (SyntaxError, MemoryError, RecursionError):
        return None
"""


def test_content_errors_policy_refuses_a_recursion_handler_around_readers_that_never_raise_it() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(
            root,
            {
                "skills/ejryan89-skill-core/scripts/reader.py": CONTENT_READER_SOURCE,
                "skills/alpha/scripts/alpha.py": CONTENT_RECURSION_CALLER_SOURCE,
            },
        )
        found = python_checks.content_error_problems(root, sorted(root.rglob("*.py")), {})
    remedy = (
        "catches RecursionError around readers that refuse nesting as their own family, and calls nothing that "
        "recurses; remove RecursionError, or state which call raises it in CONTENT_ERRORS_ALLOWED"
    )
    c_remedy = (
        "catches RecursionError around a call that recurses in C, which stops at a depth that varies by Python "
        "version; judge the depth first with nesting_depth.nests_past, as json_writer.nests_too_deep does, or state "
        "why in CONTENT_ERRORS_ALLOWED"
    )
    assert found == [
        *(f"skills/alpha/scripts/alpha.py:{line} {remedy}" for line in (39, 46, 53, 58, 68)),
        f"skills/alpha/scripts/alpha.py:98 {c_remedy}",
        *(f"skills/alpha/scripts/alpha.py:{line} {remedy}" for line in (140, 151, 159, 175, 171)),
        *(f"skills/alpha/scripts/alpha.py:{line} {c_remedy}" for line in (209, 216, 221, 258, 265, 273, 280)),
    ]


# The standard-library calls that recurse per level, in Python and in C, and the plain methods that never do, spelled
# here apart from the policy's own tables, so an entry dropped, misspelled, or moved between them there fails.
RECURSING_CALLS = (
    "ast.dump",
    "ast.literal_eval",
    "ast.unparse",
    "copy.deepcopy",
    "pprint.pformat",
    "pprint.pprint",
    "re.compile",
    "re.findall",
    "re.finditer",
    "re.fullmatch",
    "re.match",
    "re.search",
    "re.split",
    "re.sub",
    "re.subn",
    "tomllib.load",
    "tomllib.loads",
)
C_RECURSING_CALLS = (
    "ast.parse",
    "compile",
    "eval",
    "exec",
    "json.dump",
    "json.dumps",
    "json.load",
    "json.loads",
    "marshal.dump",
    "marshal.dumps",
    "marshal.load",
    "marshal.loads",
    "pickle.dump",
    "pickle.dumps",
    "pickle.load",
    "pickle.loads",
    "repr",
)
NON_RECURSING_METHODS = (
    "add",
    "append",
    "as_posix",
    "casefold",
    "close",
    "count",
    "encode",
    "endswith",
    "exists",
    "extend",
    "find",
    "flush",
    "get",
    "is_dir",
    "is_file",
    "items",
    "join",
    "joinpath",
    "keys",
    "lower",
    "lstrip",
    "open",
    "partition",
    "pop",
    "read",
    "read_bytes",
    "read_text",
    "relative_to",
    "removeprefix",
    "removesuffix",
    "replace",
    "rfind",
    "rpartition",
    "rsplit",
    "rstrip",
    "setdefault",
    "split",
    "splitlines",
    "startswith",
    "stat",
    "strip",
    "unlink",
    "upper",
    "values",
    "write",
    "write_bytes",
    "write_text",
)


def test_content_errors_policy_reads_each_catalogued_call_as_recursing_and_each_plain_method_as_not() -> None:
    # A call that recurses in Python passes beside the reader; one that recurses in C, or a plain method, is refused.
    modules = sorted({name.partition(".")[0] for name in RECURSING_CALLS + C_RECURSING_CALLS if "." in name})
    lines = [*(f"import {module}" for module in modules), "", "from reader import read", ""]
    refused = []
    for index, (call, kind) in enumerate(
        [
            *((f"{name}(text)", None) for name in RECURSING_CALLS),
            *((f"{name}(text)", "recurses in C") for name in C_RECURSING_CALLS),
            *((f"value.{name}()", "refuse nesting") for name in NON_RECURSING_METHODS),
        ]
    ):
        lines += ["", f"def beside_{index}(text, value):", "    try:", f"        return read(text), {call}"]
        lines += ["    except (ValueError, RecursionError):", "        return None", ""]
        if kind is not None:
            refused.append((len(lines) - 2, kind))
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(
            root,
            {
                "skills/ejryan89-skill-core/scripts/reader.py": CONTENT_READER_SOURCE,
                "skills/alpha/scripts/alpha.py": "\n".join(lines),
            },
        )
        found = python_checks.content_error_problems(root, sorted(root.rglob("*.py")), {})
    lines_found = sorted(
        (int(problem.split(" ", 1)[0].rpartition(":")[2]), next(kind for _, kind in refused if kind in problem))
        for problem in found
    )
    assert lines_found == refused


def test_a_standard_class_is_found_only_through_a_module_that_imports_and_defines_it() -> None:
    assert python_checks._standard_class("ValueError") is ValueError
    assert python_checks._standard_class("json.JSONDecodeError") is json.JSONDecodeError
    # A name that is no class, a class the module lacks, and a module outside the standard library are none the policy
    # can compare, so a handler naming one is taken to catch everything.
    for name in ("print", "json.NoSuchError", "reader.Refused"):
        assert python_checks._standard_class(name) is None, name
    # Nor is a class of a standard-library module that will not import here, such as one for another platform.
    with mock.patch.object(importlib, "import_module", side_effect=ImportError("no module named winreg")):
        assert python_checks._standard_class("winreg.HKEYType") is None


INT_SOURCE = """\
import re

import whole_number

PATTERN = re.compile(r"v([0-9]+)\\\\.([0-9]+)")


def groups(text):
    match = PATTERN.fullmatch(text)
    first = match.group(1)
    major, minor = match.groups()
    return int(match.group(1)), int(match[2]), int(first), int(major), [int(part) for part in match.groups()]


def bound(text, label):
    found = PATTERN.search(text) if text else None
    if (other := re.match(r"([0-9]+)", label)) is not None:
        return int(found[1] or "0"), int(other.groupdict()["n"]), int(other.groups()[0])
    return [int(value) for value, _ in zip(found.groups(), "ab", strict=False)]


def scanned(text):
    return [int(match.group(1)) for match in PATTERN.finditer(text)]


def tested(token, count, size):
    if token.isdigit() and count.strip().isdecimal() and size.isnumeric():
        return int(token), int(count), int(size.strip())
    return None


def listed(text):
    pairs = re.findall(r"([0-9]+)-([0-9]+)", text)
    return [int(value) for value in PATTERN.findall(text)], [int(low) for low, _ in pairs]


def checked(text, size):
    if not re.fullmatch(r"[0-9]+", size.strip()):
        return None
    if PATTERN.match(text):
        return int(size.strip()), int(text)
    return None


def conforms(text, token):
    match = PATTERN.fullmatch(text)
    return (
        whole_number.read(match.group(1), ValueError(text)),
        whole_number.parse(token),
        int(match.group(2), 16),
        int(token),
        int(len(text)),
    )


def sanctioned(text):
    return int(PATTERN.fullmatch(text).group(1))


INT_PARSE_ALLOWED = {"sanctioned": "the pattern bounds the digits", "stale": "a reason"}
"""


def test_int_parse_policy_refuses_a_group_or_a_digit_tested_value_outside_whole_number() -> None:
    alpha = "skills/alpha/scripts/alpha.py"
    found = run_claim_policy(
        python_checks.int_parse_problems,
        "INT_PARSE_ALLOWED",
        INT_SOURCE,
        "skills/ejryan89-skill-core/scripts/whole_number.py",
    )
    remedy = (
        " with int(), which reads more than ASCII digits and past the digit limit raises a ValueError naming no input; "
        "call ejryan89-skill-core's whole_number.read, the one reader of a whole number from text, or state why in "
        "INT_PARSE_ALLOWED"
    )
    group = f"converts a regular-expression group{remedy}"
    assert found == [
        *(f"{alpha}:12 {group}" for _ in range(5)),
        *(f"{alpha}:18 {group}" for _ in range(3)),
        f"{alpha}:19 {group}",
        f"{alpha}:23 {group}",
        *(f"{alpha}:28 converts a value an {test}() test admitted{remedy}" for test in ("isdigit", "isdecimal")),
        f"{alpha}:28 converts a value an isnumeric() test admitted{remedy}",
        *(f"{alpha}:34 {group}" for _ in range(2)),
        f"{alpha}:41 converts a value a regular-expression fullmatch() admitted{remedy}",
        f"{alpha}:41 converts a value a regular-expression match() admitted{remedy}",
        f"{alpha}: INT_PARSE_ALLOWED allows stale, which holds nothing it sanctions; remove the entry",
        "tools/broken.py: INT_PARSE_ALLOWED must map each function, class, or assignment to its reason",
    ]


OPTION_SOURCE = """\
import argparse
import functools

import whole_number

READ = functools.partial(int, base=10)


def count(value):
    return int(value.strip())


def build():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pull", type=int)
    parser.add_argument("--ratio", type=float)
    parser.add_argument("--base", type=READ)
    parser.add_argument("--count", type=count)
    parser.add_argument("--size", type=lambda text: float(text))
    parser.add_argument("--version", type=whole_number.argument(1))
    return parser


def sanctioned(parser):
    parser.add_argument("--exit", type=int)


INT_PARSE_ALLOWED = {"sanctioned": "the workflow passes the code it was given", "stale": "a reason"}
"""


def test_a_type_functions_digit_tested_int_is_reported_once() -> None:
    # The int() converts a value an isdigit() test admitted, which the group and digit-test rule refuses too; the policy
    # names it once, as the option type function's conversion.
    source = (
        "import argparse\n\n\ndef count(value):\n    if value.isdigit():\n        return int(value)\n    return 0\n\n\n"
        "P = argparse.ArgumentParser()\nP.add_argument('--n', type=count)\n"
    )
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"skills/alpha/scripts/alpha.py": source})
        found = python_checks.int_parse_problems(root, sorted(root.rglob("*.py")))
    assert found == [
        "skills/alpha/scripts/alpha.py:6 converts value with int() in count, an option's argparse type, which reads a "
        "sign, spaces, underscores, and every Unicode decimal digit; call ejryan89-skill-core's whole_number.argument, "
        "or seconds_option.positive_seconds for a time, as the option's type, or state why in INT_PARSE_ALLOWED"
    ]


def test_int_parse_policy_refuses_an_option_read_with_int_or_float() -> None:
    alpha = "skills/alpha/scripts/alpha.py"
    found = run_claim_policy(
        python_checks.int_parse_problems,
        "INT_PARSE_ALLOWED",
        OPTION_SOURCE,
        "skills/ejryan89-skill-core/scripts/whole_number.py",
    )
    use = (
        "; call ejryan89-skill-core's whole_number.argument, or seconds_option.positive_seconds for a time, as the "
        "option's type, or state why in INT_PARSE_ALLOWED"
    )
    reads_int = "a sign, spaces, underscores, and every Unicode decimal digit"
    reads_float = "a sign, spaces, underscores, every Unicode decimal digit, nan, and inf"
    assert found == [
        f"{alpha}:10 converts value with int() in count, an option's argparse type, which reads {reads_int}{use}",
        f"{alpha}:15 reads an option with type=int, which reads {reads_int}{use}",
        f"{alpha}:16 reads an option with type=float, which reads {reads_float}{use}",
        f"{alpha}:17 reads an option with type=int, which reads {reads_int}{use}",
        f"{alpha}:19 converts text with float() in a lambda, an option's argparse type, which reads {reads_float}{use}",
        f"{alpha}: INT_PARSE_ALLOWED allows stale, which holds nothing it sanctions; remove the entry",
        "tools/broken.py: INT_PARSE_ALLOWED must map each function, class, or assignment to its reason",
    ]


@pytest.mark.parametrize("loop", [False, True], ids=["straight-line code", "a loop"])
def test_int_parse_policy_reads_a_partial_that_rebuilds_itself_once(loop: bool) -> None:
    # The partial binds its own name: in a loop that name leads back to the partial itself, which a walk with no set of
    # the partials it had read followed until Python's recursion limit.
    indent = "        " if loop else "    "
    source = (
        "import argparse\nimport functools\n\n\ndef build(kinds):\n    parser = argparse.ArgumentParser()\n"
        "    kind = int\n"
        + ("    for _ in kinds:\n" if loop else "")
        + f"{indent}kind = functools.partial(kind, base=0)\n    parser.add_argument('--n', type=kind)\n"
    )
    tree = ast.parse(source)
    typed, converted = python_checks._argument_conversions(tree, CallableResolver(tree))
    assert (list(typed.values()), converted) == (["int"], {})


CLOSE_HANDLE_ARGUMENTS = "    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]\n"
CTYPES_SOURCE = """\
import ctypes
from ctypes import WinDLL, wintypes


def _kernel32():
    kernel32 = WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    return kernel32


def probe(pid):
    kernel32 = _kernel32()
    handle = kernel32.OpenProcess(0x1000, False, pid)
    kernel32.CloseHandle(handle)
    kernel32.GetCurrentProcessId()
    return ctypes.windll.user32.GetForegroundWindow(), ctypes.get_last_error()


def query():
    ntdll = ctypes.CDLL("ntdll")
    ntdll.RtlAreLongPathsEnabled.restype = ctypes.c_ubyte
    return ntdll.RtlAreLongPathsEnabled()


def sanctioned(handle):
    return ctypes.WinDLL("kernel32").GetHandleInformation(handle, None)


CTYPES_ALLOWED = {"sanctioned": "a reason", "stale": "a reason"}
"""


CTYPES_PLACES_SOURCE = """import ctypes
from ctypes import wintypes


class Probe:
    def __init__(self):
        self.kernel32 = ctypes.WinDLL("kernel32")

    def open(self, pid):
        return self.kernel32.OpenProcess(1, 0, pid)


def held(pid, libraries):
    libraries["k"] = ctypes.WinDLL("kernel32")
    return libraries["k"].OpenProcess(1, 0, pid)


def looked_up(pid):
    kernel32 = ctypes.WinDLL("kernel32")
    return getattr(kernel32, "OpenProcess")(1, 0, pid)


def other_library(handle):
    user32 = ctypes.WinDLL("user32")
    user32.CloseHandle.argtypes = [wintypes.HANDLE]
    user32.CloseHandle.restype = wintypes.BOOL
    windows = ctypes.windll.kernel32
    return windows.CloseHandle(handle)


def annotated(handle):
    library = ctypes.windll.ntdll
    library.NtClose.argtypes: list = [wintypes.HANDLE]
    library.NtClose.restype = wintypes.LONG
    return library.NtClose(handle)


def set_by_name(handle):
    library = ctypes.windll.advapi32
    setattr(library.CloseServiceHandle, "argtypes", [wintypes.HANDLE])
    setattr(library.CloseServiceHandle, "restype", wintypes.BOOL)
    function = getattr(library, "CloseServiceHandle")
    return function(handle)
"""


def test_ctypes_policy_keys_a_declaration_by_its_library_wherever_the_library_is_held() -> None:
    # A library on an attribute, in a subscript, or reached through getattr is read, and a declaration on user32's
    # CloseHandle is none for kernel32's; an annotated or a setattr declaration is a real one.
    alpha = "skills/alpha/scripts/alpha.py"
    found = run_claim_policy(
        python_checks.ctypes_declaration_problems, "CTYPES_ALLOWED", CTYPES_PLACES_SOURCE, "tests/fixtures/ctypes.py"
    )
    passes = "assigned in the module, so ctypes passes it C ints; assign both, or state why in CTYPES_ALLOWED"
    assert [line for line in found if line.startswith(alpha)] == [
        f"{alpha}:10 calls OpenProcess through ctypes with no argtypes or restype {passes}",
        f"{alpha}:15 calls OpenProcess through ctypes with no argtypes or restype {passes}",
        f"{alpha}:20 calls OpenProcess through ctypes with no argtypes or restype {passes}",
        f"{alpha}:28 calls CloseHandle through ctypes with no argtypes or restype {passes}",
    ]


def test_ctypes_policy_refuses_a_foreign_function_called_undeclared() -> None:
    # OpenProcess is declared, and RtlAreLongPathsEnabled, called with no arguments, needs only its restype.
    alpha = "skills/alpha/scripts/alpha.py"
    found = run_claim_policy(
        python_checks.ctypes_declaration_problems, "CTYPES_ALLOWED", CTYPES_SOURCE, "tests/fixtures/ctypes.py"
    )
    passes = "assigned in the module, so ctypes passes it C ints; assign both, or state why in CTYPES_ALLOWED"
    assert found == [
        f"{alpha}:16 calls CloseHandle through ctypes with no restype {passes}",
        f"{alpha}:17 calls GetCurrentProcessId through ctypes with no restype {passes}",
        f"{alpha}:18 calls GetForegroundWindow through ctypes with no restype {passes}",
        f"{alpha}: CTYPES_ALLOWED allows stale, which holds nothing it sanctions; remove the entry",
        "tools/broken.py: CTYPES_ALLOWED must map each function, class, or assignment to its reason",
    ]
    # Declared, CloseHandle passes; with neither declaration, it lacks both.
    restype = "    kernel32.CloseHandle.restype = wintypes.BOOL\n"
    declared = CTYPES_SOURCE.replace(CLOSE_HANDLE_ARGUMENTS, f"{CLOSE_HANDLE_ARGUMENTS}{restype}")
    # The whole report, so a fixture module the claim policies read by mistake fails it.
    stale = f"{alpha}: CTYPES_ALLOWED allows stale, which holds nothing it sanctions; remove the entry"
    broken = "tools/broken.py: CTYPES_ALLOWED must map each function, class, or assignment to its reason"
    owner = "tests/support/x.py"
    assert run_claim_policy(python_checks.ctypes_declaration_problems, "CTYPES_ALLOWED", declared, owner) == [
        f"{alpha}:18 calls GetCurrentProcessId through ctypes with no restype {passes}",
        f"{alpha}:19 calls GetForegroundWindow through ctypes with no restype {passes}",
        stale,
        broken,
    ]
    undeclared = CTYPES_SOURCE.replace(CLOSE_HANDLE_ARGUMENTS, "")
    assert run_claim_policy(python_checks.ctypes_declaration_problems, "CTYPES_ALLOWED", undeclared, owner) == [
        f"{alpha}:15 calls CloseHandle through ctypes with no argtypes or restype {passes}",
        f"{alpha}:16 calls GetCurrentProcessId through ctypes with no restype {passes}",
        f"{alpha}:17 calls GetForegroundWindow through ctypes with no restype {passes}",
        stale,
        broken,
    ]


DISCARD_SOURCE = """\
from bounded_process import run_bounded
from git_client import GitClient

from deployer import platform_support


class Services:
    git: GitClient


def discards(services, client: GitClient | None, tree):
    run_bounded(["git", "status"], 60)
    platform_support.run_tool(["git", "status"])
    GitClient().run(["status"])
    client.run(["status"])
    services.git.run(["status"])
    local = GitClient()
    local.run(["status"])


def checks(client: GitClient, other):
    result = client.run(["status"])
    client.output(["status"])
    other.run(["status"])
    return result.returncode, run_bounded(["git"], 60).returncode


def sanctioned(client: GitClient):
    client.run(["worktree", "prune"])


RESULT_DISCARD_ALLOWED = {"sanctioned": "a reason", "stale": "a reason"}
"""


def test_discarded_result_policy_refuses_a_runner_result_left_unread() -> None:
    # output raises on a failure, and a run of what is no GitClient is no runner.
    alpha = "skills/alpha/scripts/alpha.py"
    found = run_claim_policy(
        python_checks.discarded_result_problems, "RESULT_DISCARD_ALLOWED", DISCARD_SOURCE, "tests/support/x.py"
    )
    judge = "whose exit status the caller must judge; check it, or state why in RESULT_DISCARD_ALLOWED"
    assert found == [
        f"{alpha}:12 discards the result of bounded_process.run_bounded, {judge}",
        f"{alpha}:13 discards the result of platform_support.run_tool, {judge}",
        *(f"{alpha}:{line} discards the result of GitClient.run, {judge}" for line in (14, 15, 16, 18)),
        f"{alpha}: RESULT_DISCARD_ALLOWED allows stale, which holds nothing it sanctions; remove the entry",
        "tools/broken.py: RESULT_DISCARD_ALLOWED must map each function, class, or assignment to its reason",
    ]


REFUSED_SOURCE = """\
from unified_diff import read_files


def drops(text, root):
    files, _ = read_files(text, root)
    return files


def sanctioned(text, root):
    return read_files(text, root)[0]


def reports(text, root):
    files, refused = read_files(text, root)
    return files, refused


RESULT_DISCARD_ALLOWED = {"sanctioned": "a reason", "stale": "a reason"}
"""


def test_discarded_result_policy_refuses_a_diff_reader_s_refused_paths_left_unread() -> None:
    alpha = "skills/alpha/scripts/alpha.py"
    found = run_claim_policy(
        python_checks.discarded_result_problems, "RESULT_DISCARD_ALLOWED", REFUSED_SOURCE, "tests/support/x.py"
    )
    assert found == [
        f"{alpha}:5 drops the paths unified_diff.read_files refused, which the caller must report; read them, or state "
        "why in RESULT_DISCARD_ALLOWED",
        f"{alpha}: RESULT_DISCARD_ALLOWED allows stale, which holds nothing it sanctions; remove the entry",
        "tools/broken.py: RESULT_DISCARD_ALLOWED must map each function, class, or assignment to its reason",
    ]


STATUS_SOURCE = """\
from git_client import GitClient, GitResult

from tools.helper import git as helper_git


def local(directory) -> GitResult:
    return GitClient().run(["status"], directory=directory)


def reads(client: GitClient, given: GitResult, other):
    direct = client.run(["status"]).returncode
    named = client.run(["status"])
    first = named.returncode
    second = local(".").returncode
    third = given.returncode
    fourth = helper_git(".").returncode
    fine = other.run(["status"]).returncode
    caught = client.output(["status"])
    held: GitResult = other.answer()
    fifth = held.returncode
    assigned: GitResult | None = client.run(["status"])
    sixth = assigned.returncode
    return direct, first, second, third, fourth, fine, caught, fifth, sixth


def sanctioned(client: GitClient):
    return client.run(["status"]).returncode


GIT_STATUS_ALLOWED = {"sanctioned": "a reason", "stale": "a reason"}
"""

STATUS_HELPER = """\
from git_client import GitClient, GitResult


def git(cwd) -> GitResult:
    return GitClient().run(["status"], directory=cwd)
"""


def test_git_status_policy_refuses_an_exit_status_read_outside_the_client() -> None:
    # A result from GitClient.run, from a function of this module or another annotated to return a GitResult, and a
    # name annotated as one are each git's; another object's run, and output, which raises, are not.
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(
            root,
            {
                "skills/alpha/scripts/alpha.py": STATUS_SOURCE,
                "skills/alpha/scripts/test_alpha.py": STATUS_SOURCE,
                "tools/helper.py": STATUS_HELPER,
                python_checks.GIT_STATUS_OWNER: STATUS_SOURCE,
                "tools/broken.py": "GIT_STATUS_ALLOWED = {'scope': ''}\n",
            },
        )
        found = python_checks.git_status_problems(root, sorted(root.rglob("*.py")))
    alpha = "skills/alpha/scripts/alpha.py"
    refusal = (
        "reads a git command's exit status, where a failure can read as absence; use git_client's quiet_output, "
        "commit_of, file_at, or rev_parse_paths, or state why in GIT_STATUS_ALLOWED"
    )
    assert found == [
        *(f"{alpha}:{line} {refusal}" for line in (11, 13, 14, 15, 16, 20, 22)),
        f"{alpha}: GIT_STATUS_ALLOWED allows stale, which holds nothing it sanctions; remove the entry",
        "tools/broken.py: GIT_STATUS_ALLOWED must map each function, class, or assignment to its reason",
    ]


# Modules a git result can reach a caller through: tools/helper.py's producer, re-exported by a validation module the
# others import by its bare name, and re-exported again by another.
STATUS_REEXPORTS = {
    "tools/helper.py": STATUS_HELPER,
    "tests/validation/support.py": "from tools.helper import git as git\n",
    "tests/validation/again.py": "from support import git as git\n",
    # A subclass of GitClient another module defines, and one that subclasses it again there.
    "tools/clients.py": "from git_client import GitClient\n\n\nclass Mine(GitClient):\n    pass\n\n\n"
    "class Again(Mine):\n    pass\n",
}
STATUS_IMPORTS = "from git_client import GitClient\nfrom support import git\nfrom again import git as twice\n\n\n"
STATUS_CLASS = (
    "from git_client import GitResult\n\n\nclass Repo:\n    def produce(self) -> GitResult:\n"
    "        return GitResult(0, '', '')\n"
)


# Each way a read of the result `r` reaches its returncode, with what it imports: an attribute read by its name, a
# class pattern, and a reach of the result's fields as a whole.
STATUS_READS = [
    ("an attribute", "", "return r.returncode"),
    ("getattr", "", "return getattr(r, 'returncode')"),
    ("inspect.getattr_static", "import inspect\n\n\n", "return inspect.getattr_static(r, 'returncode')"),
    ("object.__getattribute__", "", "return object.__getattribute__(r, 'returncode')"),
    ("a bound __getattribute__", "", "return r.__getattribute__('returncode')"),
    ("operator.attrgetter", "import operator\n\n\n", "return operator.attrgetter('returncode')(r)"),
    ("attrgetter imported", "from operator import attrgetter\n\n\n", "return attrgetter('stdout', 'returncode')(r)"),
    ("attrgetter given a name", "import operator\n\n\n", "return operator.attrgetter(FIELD)(r)"),
    ("vars", "", "return vars(r)['returncode']"),
    ("__dict__", "", "return r.__dict__['returncode']"),
    ("__getstate__", "", "return r.__getstate__()"),
    ("dataclasses.asdict", "import dataclasses\n\n\n", "return dataclasses.asdict(r)['returncode']"),
    ("asdict imported", "from dataclasses import asdict\n\n\n", "return asdict(r).get('returncode')"),
    ("dataclasses.astuple", "import dataclasses\n\n\n", "return dataclasses.astuple(r)[0]"),
    *(
        (f"a class pattern {form}", "from git_client import GitResult\n\n\n", f"match r:\n        {case}: return 1")
        for form, case in (
            ("by keyword", "case GitResult(returncode=0)"),
            ("by position", "case GitResult(0, _, _)"),
            ("of another class by keyword", "case object(returncode=0)"),
            ("under as", "case GitResult(returncode=0) as s"),
            ("in an alternative", "case None | GitResult(returncode=1)"),
        )
    ),
]
# Each client a GitClient subclass gives, from this module, from another, and from a subclass of a subclass.
STATUS_CLIENTS = [
    ("a subclass the module defines", "class Mine(GitClient):\n    pass\n\n\n", "Mine()"),
    ("a subclass of a subclass", "class Mine(GitClient):\n    pass\n\n\nclass Again(Mine):\n    pass\n\n\n", "Again()"),
    ("a subclass another module defines", "from tools.clients import Mine\n\n\n", "Mine()"),
    ("a subclass of a subclass another module defines", "from tools.clients import Again\n\n\n", "Again()"),
    ("a subclass through a module import", "from tools import clients\n\n\n", "clients.Mine()"),
]


# Each form of a read of a git result's exit status, from the policy's paragraph in "Validation" in
# docs/adding-a-skill.md ("what a function annotated to return GitResult returns, in any module validation reads"):
# the line marked `# read` is refused.
@pytest.mark.parametrize(
    "body",
    [
        pytest.param("def f():\n    return git('.').returncode  # read\n", id="a producer re-exported"),
        pytest.param("def f():\n    return twice('.').returncode  # read\n", id="a producer re-exported twice"),
        pytest.param("run = git\n\n\ndef f():\n    return run('.').returncode  # read\n", id="a re-export aliased"),
        pytest.param(
            "def f(client: GitClient):\n    if (r := client.run(['status'])).returncode:  # read\n        return r\n",
            id="a walrus",
        ),
        pytest.param(
            "def f(client: GitClient):\n    if r := client.run(['status']):\n        return r.returncode  # read\n",
            id="a name a walrus binds",
        ),
        pytest.param(
            "def f(client: GitClient):\n    r = client.run(['status'])\n    return getattr(r, 'returncode')  # read\n",
            id="getattr of a name",
        ),
        pytest.param(
            "def f(client: GitClient):\n    return getattr(client.run(['status']), 'returncode')  # read\n",
            id="getattr of the call",
        ),
        # "by an assignment": a tuple assignment binds each name to its own value.
        pytest.param(
            "def f(client: GitClient):\n    r, _ = client.run(['status']), 1\n    return r.returncode  # read\n",
            id="a tuple assignment",
        ),
        pytest.param(
            "def f(client: GitClient):\n    [_, r] = 1, client.run(['status'])\n    return r.returncode  # read\n",
            id="a list target",
        ),
        pytest.param(
            "def f(client: GitClient):\n    r = s = client.run(['status'])\n    return s.returncode  # read\n",
            id="a chained assignment",
        ),
        # "what a function annotated to return GitResult returns", awaited, on a method, or quoted.
        pytest.param(
            "from git_client import GitResult\n\n\nasync def produce() -> GitResult:\n    return GitResult(0, '', '')\n"
            "\n\nasync def f():\n    return (await produce()).returncode  # read\n",
            id="an awaited producer",
        ),
        pytest.param(
            "from git_client import GitResult\n\n\nasync def produce() -> GitResult:\n    return GitResult(0, '', '')\n"
            "\n\nasync def f():\n    r = await produce()\n    return r.returncode  # read\n",
            id="a name bound to an awaited producer",
        ),
        pytest.param(
            f"{STATUS_CLASS}\n    def f(self):\n        return self.produce().returncode  # read\n",
            id="a method producer",
        ),
        pytest.param(
            f"{STATUS_CLASS}\n\ndef f(repo: Repo):\n    return repo.produce().returncode  # read\n",
            id="a method producer on an annotated name",
        ),
        pytest.param(
            f"{STATUS_CLASS}\n\ndef f():\n    repo = Repo()\n    return repo.produce().returncode  # read\n",
            id="a method producer on a constructed instance",
        ),
        pytest.param(
            f"{STATUS_CLASS}\n\ndef f():\n    return Repo().produce().returncode  # read\n",
            id="a method producer on a call of its class",
        ),
        pytest.param(
            "from git_client import GitResult\n\n\ndef produce() -> 'GitResult':\n    return GitResult(0, '', '')\n"
            "\n\ndef f():\n    return produce().returncode  # read\n",
            id="a quoted return annotation",
        ),
        pytest.param(
            "from git_client import GitResult\n\n\ndef f(r: 'GitResult | None'):\n    return r.returncode  # read\n",
            id="a quoted parameter annotation",
        ),
        # "a getattr of returncode is a read", by any spelling of getattr and any name that is not another attribute.
        pytest.param(
            "import builtins\n\n\ndef f(client: GitClient):\n    r = client.run(['status'])\n"
            "    return builtins.getattr(r, 'returncode')  # read\n",
            id="builtins.getattr",
        ),
        pytest.param(
            "FIELD = 'returncode'\n\n\ndef f(client: GitClient):\n    r = client.run(['status'])\n"
            "    return getattr(r, FIELD)  # read\n",
            id="getattr of a name bound to returncode",
        ),
        pytest.param(
            "def f(client: GitClient, field):\n    r = client.run(['status'])\n    return getattr(r, field)  # read\n",
            id="getattr of a name given",
        ),
        *(
            pytest.param(
                f"{imports}def f(client: GitClient):\n    r = client.run(['status'])\n    {read}  # read\n", id=form
            )
            for form, imports, read in STATUS_READS
        ),
        *(
            pytest.param(f"{imports}def f():\n    return {client}.run(['status']).returncode  # read\n", id=form)
            for form, imports, client in STATUS_CLIENTS
        ),
        # "a name is one only in the function that binds it": bound to a name that holds one, or captured by a case.
        pytest.param(
            "def f(client: GitClient):\n    r = client.run(['status'])\n    s = r\n    return s.returncode  # read\n",
            id="a name bound to a held name",
        ),
        pytest.param(
            "def f(client: GitClient):\n    match client.run(['status']):\n        case r:\n"
            "            return r.returncode  # read\n",
            id="a case capturing the result",
        ),
        pytest.param(
            "def f(client: 'GitClient'):\n    return client.run(['status']).returncode  # read\n",
            id="a client annotated in quotes",
        ),
        pytest.param(
            "def f(client: 'GitClient | None'):\n    return client.run(['status']).returncode  # read\n",
            id="a client annotated in a quoted union",
        ),
        # A subclass's own methods run on a client.
        pytest.param(
            "class Mine(GitClient):\n    def f(self):\n        return self.run(['status']).returncode  # read\n",
            id="self in a subclass's method",
        ),
    ],
)
def test_git_status_policy_refuses_every_form_its_paragraph_names(body: str) -> None:
    source = STATUS_IMPORTS + body
    line = next(number for number, text in enumerate(source.splitlines(), 1) if text.endswith("# read"))
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {**STATUS_REEXPORTS, "skills/alpha/scripts/alpha.py": source})
        found = python_checks.git_status_problems(root, sorted(root.rglob("*.py")))
    assert [problem.split(" ", 1)[0] for problem in found] == [f"skills/alpha/scripts/alpha.py:{line}"]


# "through every module that imports it again": a module's top level binds a re-export under a try:, an if, an else, or
# a with as it does unindented, and a function annotated to return a GitResult defined there is a producer too.
@pytest.mark.parametrize(
    "support",
    [
        pytest.param(
            "try:\n    from tools.helper import git as git\nexcept ImportError:\n    git = None\n", id="under try"
        ),
        pytest.param(
            "try:\n    import os\nexcept ImportError:\n    pass\nelse:\n    from tools.helper import git as git\n",
            id="under try's else",
        ),
        pytest.param("if True:\n    from tools.helper import git as git\n", id="under if"),
        pytest.param("if False:\n    pass\nelse:\n    from tools.helper import git as git\n", id="under else"),
        pytest.param(
            "import contextlib\n\nwith contextlib.suppress(ImportError):\n    from tools.helper import git as git\n",
            id="under with",
        ),
        pytest.param(
            "from tools import helper\n\ntry:\n    git = helper.git\nexcept AttributeError:\n    raise\n",
            id="an assignment under try",
        ),
        pytest.param(
            "from git_client import GitClient, GitResult\n\nif True:\n\n    def git(cwd) -> GitResult:\n"
            "        return GitClient().run(['status'], directory=cwd)\n",
            id="a producer defined under if",
        ),
    ],
)
def test_git_status_policy_follows_a_re_export_under_a_block(support: str) -> None:
    source = STATUS_IMPORTS + "def f():\n    return git('.').returncode  # read\n"
    line = next(number for number, text in enumerate(source.splitlines(), 1) if text.endswith("# read"))
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(
            root,
            {**STATUS_REEXPORTS, "tests/validation/support.py": support, "skills/alpha/scripts/alpha.py": source},
        )
        found = python_checks.git_status_problems(root, sorted(root.rglob("*.py")))
    assert [problem.split(" ", 1)[0] for problem in found] == [f"skills/alpha/scripts/alpha.py:{line}"]


# Forms that read no git result's exit status, each with why.
@pytest.mark.parametrize(
    "body",
    [
        # A name is a result only in the scope that binds it to one: `r` in g is g's parameter, whatever f binds.
        pytest.param(
            "def f(client: GitClient):\n    r = client.run(['status'])\n    return r.stdout\n\n\n"
            "def g(r):\n    return r.returncode\n",
            id="a name another function binds",
        ),
        # getattr of another attribute reads no status.
        pytest.param(
            "def f(client: GitClient):\n    r = client.run(['status'])\n    return getattr(r, 'stdout')\n",
            id="getattr of another attribute",
        ),
        *(
            pytest.param(f"{imports}def f(client: GitClient):\n    r = client.run(['status'])\n    {read}\n", id=form)
            for form, imports, read in (
                ("attrgetter of another attribute", "import operator\n\n\n", "return operator.attrgetter('stdout')(r)"),
                (
                    "a class pattern of another field",
                    "from git_client import GitResult\n\n\n",
                    "match r:\n        case GitResult(stdout=''): return 1",
                ),
                ("vars of another object", "", "return vars(client)"),
            )
        ),
        # A class that subclasses something other than GitClient runs no git.
        pytest.param(
            "class Other(dict):\n    pass\n\n\ndef f():\n    return Other().run(['status']).returncode\n",
            id="a class of another base",
        ),
        # A method returns a result only on an instance of the class that annotates it, not on another object whose
        # method shares its name.
        pytest.param(
            f"{STATUS_CLASS}\n\ndef f(other):\n    return other.produce().returncode\n",
            id="a method of the same name on another object",
        ),
        pytest.param(
            f"{STATUS_CLASS}\n    @staticmethod\n    def f(other):\n        return other.produce().returncode\n",
            id="a static method's first parameter",
        ),
        # The paragraph's named limit: a method of a class another module defines is not followed.
        pytest.param(
            "from tools.repo import Repo\n\n\ndef f():\n    return Repo().produce().returncode\n",
            id="a method of a class another module defines, a named limit",
        ),
        # A tuple target unpacks a result only from a literal tuple or list of as many values; unpacking a GitResult
        # itself raises, since it is no sequence.
        pytest.param(
            "def f(client: GitClient):\n    r, _ = 1, client.run(['status'])\n    return r.returncode\n",
            id="a tuple target whose name takes another value",
        ),
    ],
)
def test_git_status_policy_passes_what_reads_no_git_status(body: str) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(
            root,
            {**STATUS_REEXPORTS, "tools/repo.py": STATUS_CLASS, "skills/alpha/scripts/alpha.py": STATUS_IMPORTS + body},
        )
        assert python_checks.git_status_problems(root, sorted(root.rglob("*.py"))) == []


LIMIT_SOURCE = """\
def listings(client, count):
    client.json(["pr", "list", "--limit", "5"])
    client.json(["pr", "list", f"--limit={count}"])
    client.json(["run", "list", "-L", "5"])
    client.json(["run", "list", "-L5"])
    client.json(["run", "list", f"-L{count}"])
    client.json(["run", "list", "-L=5"])
    client.json(["run", "list", "-wL5"])
    client.json(["run", "list", "-fL5", "--limits", "-w", "-", "- Left", "-L --ignore-rev"])
    client.capped_list(["pr", "list"], 5)


def sanctioned(client):
    client.json(["pr", "list", "--limit", "5"])


GH_LIMIT_ALLOWED = {"sanctioned": "a reason", "stale": "a reason"}
"""


REASON_SOURCE = """\
from flat_text import flat_text, reason_line


def statuses(completed, reasons, problems):
    reason = f"exited with code {completed.returncode} before running a script"
    reasons.append(f"Claude Code exited with code {completed.returncode}")
    raise RuntimeError(f"FAILED gh exited {completed.returncode}")
    code = completed.returncode
    problems.append(f"exit {code}")
    said = reason_line(completed.stderr)
    problems.append(f"exited {completed.returncode}: {said}")
    problems.append(f"exited {completed.returncode}: {flat_text(completed.output)}")
    problems.append(said or f"exited {completed.returncode}")
    problems.append(f"exited {completed.returncode} and printed nothing")
    if not completed.stdout.strip():
        problems.append(f"exited {completed.returncode}")
    stated = f"exited {completed.returncode}"
    problems.append(f"{stated}: {said}" if said else stated)
    problems.append(f"exited {completed.returncode}: " + completed.stderr)
    problems.append(f"{describe(completed)} ({completed.returncode})")


def reads(path, problems):
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return f"could not read {path}"
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        raise RuntimeError("the file could not be read") from error
    try:
        return path.read_text(encoding="utf-8")
    except OSError as error:
        problems.append(f"could not read {path}: {error.strerror or error}")
    except UnicodeDecodeError:
        problems.append(f"{path} is not UTF-8 text")
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def sanctioned(completed):
    return f"NOT_PASSED {completed.returncode}"


REASON_ALLOWED = {"sanctioned": "a reason", "stale": "a reason"}
"""


STATED_EXIT_SOURCE = """\
from process_exit import stated_exit


def f(result, running):
    code = running.wait()
    return f"exited {code}: {result.stderr}", f"exited {stated_exit(result.returncode)}"


class Held:
    said = f"exited {finished.returncode}"

    def method(self, result):
        def inner():
            return f"exited {result.returncode}"

        return inner


print(f"exited {finished.returncode}")


def sanctioned(result):
    return f"NOT_PASSED {result.returncode}"


EXIT_FIELD_ALLOWED = {"sanctioned": "a reason", "stale": "a reason"}
"""


def test_stated_exit_policy_refuses_an_exit_code_given_as_the_number_alone() -> None:
    found = run_claim_policy(stated_exit_problems, "EXIT_FIELD_ALLOWED", STATED_EXIT_SOURCE, "tools/owner.py")
    refusal = (
        "gives an exit code as the number alone; give it through ejryan89-skill-core's process_exit.stated_exit, which "
        "names the signal or the Windows status beside it, or, for a code that is a field of a line, state why in "
        "EXIT_FIELD_ALLOWED"
    )
    names = ("skills/alpha/scripts/alpha.py", "tools/owner.py")
    stale = "EXIT_FIELD_ALLOWED allows stale, which holds nothing it sanctions; remove the entry"
    expected = [
        *(f"{name}:{line} {refusal}" for name in names for line in (6, 10, 14, 19)),
        *(f"{name}: {stale}" for name in names),
        "tools/broken.py: EXIT_FIELD_ALLOWED must map each function, class, or assignment to its reason",
    ]
    assert sorted(found) == sorted(expected)


def test_reason_policy_refuses_an_exit_status_or_a_failed_read_named_without_its_reason() -> None:
    alpha = "skills/alpha/scripts/alpha.py"
    found = run_claim_policy(reason_problems, "REASON_ALLOWED", REASON_SOURCE, "tools/owner.py")
    status = (
        "names a command's exit status without the reason it gave; name its output through flat_text.reason_line, "
        "or name the status alone only where it printed nothing, or state why in REASON_ALLOWED"
    )
    handler = (
        "answers an OSError with a message of its own that drops the error's reason; name the error's text in it, or "
        "state why in REASON_ALLOWED"
    )
    owner = "tools/owner.py"
    expected = [
        *(f"{alpha}:{line} {status}" for line in (5, 6, 7, 9)),
        *(f"{alpha}:{line} {handler}" for line in (26, 30)),
        f"{alpha}: REASON_ALLOWED allows stale, which holds nothing it sanctions; remove the entry",
        "tools/broken.py: REASON_ALLOWED must map each function, class, or assignment to its reason",
        *(f"{owner}:{line} {status}" for line in (5, 6, 7, 9)),
        *(f"{owner}:{line} {handler}" for line in (26, 30)),
        f"{owner}: REASON_ALLOWED allows stale, which holds nothing it sanctions; remove the entry",
    ]
    assert sorted(found) == sorted(expected)


def test_gh_limit_policy_refuses_a_limit_passed_by_hand() -> None:
    alpha = "skills/alpha/scripts/alpha.py"
    found = run_claim_policy(
        python_checks.gh_limit_problems, "GH_LIMIT_ALLOWED", LIMIT_SOURCE, python_checks.GH_LIMIT_OWNER
    )
    refusal = (
        "passes gh a --limit by hand, which reads a cut listing as complete; use github_client's capped_list, or "
        "state why in GH_LIMIT_ALLOWED"
    )
    assert found == [
        *(f"{alpha}:{line} {refusal}" for line in (2, 3, 4, 5, 6, 7, 8)),
        f"{alpha}: GH_LIMIT_ALLOWED allows stale, which holds nothing it sanctions; remove the entry",
        "tools/broken.py: GH_LIMIT_ALLOWED must map each function, class, or assignment to its reason",
    ]


GIT_SEPARATOR_SOURCE = """\
def listings(client, git_output, root):
    client.output(["diff", "--name-only", "main"])
    client.output(["-C", root, "status", "--porcelain=v2"])
    git_output(root, "ls-files", "--others")
    client.output(("ls-tree", "-r", "HEAD"))
    client.output(["git", "for-each-ref", "--format=%(refname) %(objectname)"])
    client.output(["log", "--format", "%H%x1f%s"])
    client.output(["log", "--pretty=tformat:%H%n%an"])
    client.output(["for-each-ref", "--format=%(refname)%0a%(upstream)"])
    client.output(["diff", "-z", "--name-status", "main"])
    client.names(["ls-files", "--others"])
    client.output(["diff", "--stat", "main"])
    client.output(["status", "--untracked-files=no"])
    client.output(["for-each-ref", "--format=%(refname)%00%(upstream)", "refs/heads"])
    client.output(["log", "-z", "--format=commit %H%x00%s%n"])
    client.output(["log", "--format=%H"])
    client.output(["archive", "--format=tar", "HEAD"])
    client.output(["log", "-z", "--no-show-signature", "--format=%H%x00%s"])
    client.output(["show", "-s", "--pretty=format:%H"])
    client.output(["log", "--format=%H", "--no-show-signature", "main"])
    client.output(["log", "--format=%H", "--", "--no-show-signature"])
    client.output(["log", "--oneline"])
    client.output(["log", "--no-show-signature", "--format=%H", "--show-signature"])
    client.output(["log", "--grep", "--no-show-signature", "--format=%H"])
    client.output(["log", "--show-signature", "--no-show-signature", "--format=%H"])
    client.output(["for-each-ref", "--format=%(refname)%x00%(objectname)"])
    client.output(["log", "--no-show-signature", "--format=%H%00%s"])
    client.output(["log", "--no-show-signature", "--grep", "x", "--format=%H"])
    client.output(["log", "--no-show-signature", "--grep", "--show-signature", "--format=%H"])


def sanctioned(client):
    client.output(["ls-files"])


GIT_SEPARATOR_ALLOWED = {"sanctioned": "a reason", "stale": "a reason"}
"""
OUTPUT_SPLIT_SOURCE = """\
import subprocess

from text_lines import program_lines, text_lines


def splits(client, git, run_tool, root):
    client.output(["rev-parse", "--show-toplevel"]).splitlines()
    listed = client.output(["for-each-ref", "--format=%(refname)", "refs/tags"])
    listed.splitlines()
    result = git(root, "rev-parse", "--git-common-dir")
    result.stdout.splitlines()
    run_tool(["git", "-C", root, "rev-parse", "HEAD"]).output.splitlines()
    arguments = ["--git-dir", root, "rev-parse", "--git-dir"]
    client.output(arguments).splitlines()
    output = result.stdout
    output.splitlines()
    client.output(["rev-parse", "HEAD"]).split("\\n")
    run_tool(["python", "-c", "print()"]).stdout.splitlines()
    root.read_text().splitlines()
    text_lines(subprocess.run(["python", "-V"], capture_output=True, text=True).stderr)
    program_lines(subprocess.run(["python", "-V"], capture_output=True, text=True).stderr)
    read(subprocess.check_output(["python", "-V"], text=True))


def read(output):
    return text_lines(output)


def sanctioned(client):
    client.output(["rev-parse", "HEAD"]).splitlines()


OUTPUT_SPLIT_ALLOWED = {"sanctioned": "a reason", "stale": "a reason"}
"""


def test_git_separator_policy_refuses_a_listing_without_z_and_fields_joined_by_a_byte_but_nul() -> None:
    # A call's positional arguments and a list's or a tuple's items start a git command, after git itself and its own
    # options; GitClient.names adds -z, and text before the first field or after the last joins none. A command that
    # prints no names is not refused.
    alpha = "skills/alpha/scripts/alpha.py"
    found = run_claim_policy(
        python_checks.git_separator_problems,
        "GIT_SEPARATOR_ALLOWED",
        GIT_SEPARATOR_SOURCE,
        python_checks.GIT_SEPARATOR_OWNER,
    )

    def listing(command: str) -> str:
        return (
            f"lists names with git {command} without -z, so git quotes one holding a non-ASCII byte or a newline; "
            "use GitClient.names, or pass -z and split on NUL, or state why in GIT_SEPARATOR_ALLOWED"
        )

    def joined(command: str, joint: str) -> str:
        return (
            f"joins the fields of a git {command} format with {joint!r}, which a name or a message can hold; join "
            "them with NUL, %00 for for-each-ref or %x00 for log, or state why in GIT_SEPARATOR_ALLOWED"
        )

    def signed(command: str) -> str:
        return (
            f"formats a git {command} that git may read without --no-show-signature, so where log.showSignature is set "
            "git prints a signature check's lines before each commit, inside its first field; pass "
            "--no-show-signature as an option git reads, after any --show-signature and before any --, or state why "
            "in GIT_SEPARATOR_ALLOWED"
        )

    assert found == [
        f"{alpha}:2 {listing('diff')}",
        f"{alpha}:3 {listing('status')}",
        f"{alpha}:4 {listing('ls-files')}",
        f"{alpha}:5 {listing('ls-tree')}",
        f"{alpha}:6 {joined('for-each-ref', ' ')}",
        f"{alpha}:7 {joined('log', '%x1f')}",
        f"{alpha}:8 {joined('log', '%n')}",
        f"{alpha}:9 {joined('for-each-ref', '%0a')}",
        f"{alpha}:15 {signed('log')}",
        f"{alpha}:16 {signed('log')}",
        f"{alpha}:19 {signed('show')}",
        f"{alpha}:21 {signed('log')}",
        f"{alpha}:23 {signed('log')}",
        f"{alpha}:24 {signed('log')}",
        f"{alpha}:26 {joined('for-each-ref', '%x00')}",
        f"{alpha}:27 {joined('log', '%00')}",
        f"{alpha}:29 {signed('log')}",
        f"{alpha}: GIT_SEPARATOR_ALLOWED allows stale, which holds nothing it sanctions; remove the entry",
        "tools/broken.py: GIT_SEPARATOR_ALLOWED must map each function, class, or assignment to its reason",
    ]


def test_output_split_policy_refuses_a_split_of_any_programs_output_but_at_its_line_feeds() -> None:
    # splitlines() of a git call's result, its stdout or output, or a name bound to either, of another program's
    # stdout, text_lines of a stderr, and a parameter a call fills with a check_output() are refused; a split on a
    # newline, program_lines, a file's text, and an output the allowance sanctions are not, and neither owner is read.
    alpha = "skills/alpha/scripts/alpha.py"
    owners = sorted(python_checks.OUTPUT_SPLIT_OWNERS)
    assert len(owners) == 2
    found = run_claim_policy(
        python_checks.output_split_problems, "OUTPUT_SPLIT_ALLOWED", OUTPUT_SPLIT_SOURCE, owners[0]
    )
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {owners[1]: OUTPUT_SPLIT_SOURCE})
        assert python_checks.output_split_problems(root, sorted(root.rglob("*.py"))) == []

    def split(program: str) -> str:
        return (
            f"splits the output of {program} where a line feed does not end its line: splitlines() also breaks at "
            "U+0085, U+2028, U+2029, a vertical tab, a form feed, and the file, group, and record separators, and "
            "splitlines() of bytes and text_lines at a lone CR, any of which a name or a path the program prints can "
            "hold; split it with text_lines.program_lines, or git_client.output_lines for git's, or state why in "
            "OUTPUT_SPLIT_ALLOWED, as for a document the program carries"
        )

    assert found == [
        f"{alpha}:7 {split('git rev-parse')}",
        f"{alpha}:9 {split('git for-each-ref')}",
        f"{alpha}:11 {split('git rev-parse')}",
        f"{alpha}:12 {split('git rev-parse')}",
        f"{alpha}:14 {split('git rev-parse')}",
        f"{alpha}:16 {split('git rev-parse')}",
        f"{alpha}:18 {split('a program')}",
        f"{alpha}:20 {split('a program')}",
        f"{alpha}:26 {split('a program')}",
        f"{alpha}: OUTPUT_SPLIT_ALLOWED allows stale, which holds nothing it sanctions; remove the entry",
        "tools/broken.py: OUTPUT_SPLIT_ALLOWED must map each function, class, or assignment to its reason",
    ]


# Each git name listing the separator policy's catalogue, GIT_NAME_LISTINGS, names, without -z and with it.
@pytest.mark.parametrize(
    ("call", "refused"),
    [
        pytest.param('client.output(["diff-tree", "--name-only", "-r", "HEAD"])', True, id="diff-tree --name-only"),
        pytest.param('client.output(["diff-tree", "-r", "HEAD~1", "HEAD"])', True, id="diff-tree raw by default"),
        pytest.param('client.output(["diff-index", "--cached", "HEAD"])', True, id="diff-index raw by default"),
        pytest.param('client.output(["diff-files"])', True, id="diff-files raw by default"),
        pytest.param('client.output(["diff", "--raw", "main"])', True, id="diff --raw"),
        pytest.param('client.output(["diff", "--numstat", "main"])', True, id="diff --numstat"),
        pytest.param('client.output(["log", "--name-status", "main"])', True, id="log --name-status"),
        pytest.param('client.output(["show", "--name-only", "HEAD"])', True, id="show --name-only"),
        pytest.param('client.output(["worktree", "list", "--porcelain"])', True, id="worktree list --porcelain"),
        pytest.param('client.output(["grep", "-n", "pattern"])', True, id="grep"),
        pytest.param('client.output(["check-ignore", "--stdin"])', True, id="check-ignore"),
        pytest.param('client.output(["check-attr", "eol", "--", "a"])', True, id="check-attr"),
        # git reads an abbreviation of a long option, and a short option in a bundle, as the option.
        pytest.param('client.output(["status", "--porc"])', True, id="status --porc"),
        pytest.param('client.output(["worktree", "list", "--porc"])', True, id="worktree list --porc"),
        pytest.param('client.output(["status", "-sb"])', True, id="status -sb"),
        pytest.param('client.output(["status", "-bs"])', True, id="status -bs"),
        # git refuses a prefix two options share, as --sh and --sho for --short and --show-stash, which is read as a
        # listing all the same and refused, which fails closed; --shor is the first prefix git reads as --short.
        pytest.param('client.output(["status", "--sh"])', True, id="status --sh is ambiguous and refused anyway"),
        pytest.param('client.output(["status", "--shor"])', True, id="status --shor"),
        pytest.param('client.output(["diff", "--name-o", "main"])', True, id="diff --name-o"),
        pytest.param('client.output(["log", "--nu", "main"])', True, id="log --nu"),
        pytest.param('client.output(["show", "--ra", "HEAD"])', True, id="show --ra"),
        # Read no further than an abbreviation, a later -z is not read, which fails closed.
        pytest.param('client.output(["status", "--porc", "-z"])', True, id="status --porc before -z"),
        pytest.param('client.output(["diff-tree", "-z", "-r", "HEAD"])', False, id="diff-tree -z"),
        pytest.param('client.output(["worktree", "list", "--porcelain", "-z"])', False, id="worktree list -z"),
        pytest.param('client.output(["grep", "--null", "-n", "pattern"])', False, id="grep --null"),
        pytest.param('client.run(["check-ignore", "-q", "--no-index", "a"])', False, id="check-ignore -q is silent"),
        pytest.param('client.run(["diff-index", "--quiet", "HEAD"])', False, id="diff-index --quiet is silent"),
        pytest.param('client.output(["worktree", "list"])', False, id="worktree list without --porcelain"),
        pytest.param('client.output(["log", "--stat", "main"])', False, id="log --stat"),
        pytest.param('client.output(["status", "-b"])', False, id="status -b"),
        pytest.param('client.output(["log", "-n5", "main"])', False, id="log -n5 holds no listing letter"),
        pytest.param('client.output(["worktree", "add", "--detach", "x"])', False, id="worktree add --detach"),
        pytest.param('client.output(["diff", "--no-renames", "main"])', False, id="diff --no-renames"),
        pytest.param('client.output(["status", "--", "x"])', False, id="status --"),
        # A stated limit: an option known only at run time is not read as one that lists names.
        pytest.param('client.output(["status", *failure])', False, id="status given a run-time option"),
        pytest.param('failure(root, "grep", error)', False, id="a label beside an error is no grep"),
    ],
)
def test_git_separator_policy_reads_every_name_listing_its_catalogue_names(call: str, refused: bool) -> None:
    source = f"def listing(client, failure, root, error):\n    {call}\n"
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"skills/alpha/scripts/alpha.py": source})
        found = python_checks.git_separator_problems(root, sorted(root.rglob("*.py")))
    assert [problem.split(" ", 1)[0] for problem in found] == (["skills/alpha/scripts/alpha.py:2"] if refused else [])


# Each listing of a checkout's untracked files, which names the AppleDouble sidecars macOS writes as files, refused
# outside the two readings that leave them out; and the listings of none, which pass.
@pytest.mark.parametrize(
    ("call", "refused"),
    [
        pytest.param('client.output(["ls-files", "--others", "--exclude-standard", "-z"])', True, id="--others"),
        pytest.param('client.output(["ls-files", "-z", "--oth"])', True, id="--others abbreviated"),
        pytest.param('subprocess.run(["git", "ls-files", "-oz"])', True, id="-o in a bundle"),
        pytest.param('subprocess.run(["git-ls-files", "-oz"])', True, id="the dashed program"),
        pytest.param('subprocess.run(["/usr/lib/git-core/git-ls-files", "-oz"])', False, id="a path, a stated limit"),
        pytest.param('subprocess.run(["git-ls-files.exe", "-oz"])', False, id="a dashed .exe, a stated limit"),
        pytest.param('git.output(["status", "--porcelain", "-z"])', True, id="status --porcelain"),
        pytest.param('git.output(["status", "--porcelain=v2", "-z"])', True, id="status --porcelain=v2"),
        pytest.param('git.output(["status", "-sz"])', True, id="status -sz"),
        pytest.param('git.output(["status", "-sb", "-z"])', True, id="status -sb"),
        pytest.param('git.output(["status", "--short", "-uall", "-z"])', True, id="status -uall"),
        pytest.param('git.output(["status", "-z", "-uno", "-s", "-unormal"])', True, id="a later mode shows them"),
        pytest.param('git.output(["status", "-z"])', True, id="status -z implies porcelain"),
        pytest.param('git.output(["status", "-bz"])', True, id="status -bz"),
        pytest.param('git.output(["status", "-zb"])', True, id="status -zb"),
        pytest.param('git.output(["status", "--null"])', True, id="status --null"),
        pytest.param('git.output(["status", "--nul"])', True, id="status --null abbreviated"),
        pytest.param('git.output(["status", "-Msz"])', False, id="-M takes sz as its value"),
        pytest.param('git.output(["status", "-zuno"])', False, id="-z with no untracked files"),
        pytest.param('git.output(["status", "--porcelain", "--untracked-files=no", "-z"])', False, id="no mode"),
        pytest.param('git.output(["status", "--porcelain", "-uno", "-z"])', False, id="-uno"),
        pytest.param('git.output(["status", "-szuno"])', False, id="-uno ending a bundle"),
        pytest.param('git.output(["status"])', False, id="status lists no names"),
        pytest.param('client.output(["ls-files", "--cached", "-z"])', False, id="ls-files --cached"),
        pytest.param('client.output(["ls-files", "-xo", "-z"])', False, id="-x takes o as its value"),
        pytest.param('client.output(["ls-files", "-z", "--", "--others"])', False, id="a path after --"),
    ],
)
def test_untracked_listing_policy_refuses_each_listing_of_untracked_names(call: str, refused: bool) -> None:
    source = f"import subprocess\n\n\ndef listing(client, git):\n    {call}\n"
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"tools/alpha.py": source})
        found = python_checks.untracked_listing_problems(root, [root / "tools" / "alpha.py"])
    assert [problem.split(" ", 1)[0] for problem in found] == (["tools/alpha.py:5"] if refused else [])


def test_untracked_listing_policy_passes_the_homes_a_filtering_function_and_a_sanctioned_listing() -> None:
    listing = 'client.output(["ls-files", "--others", "--exclude-standard", "-z"])'
    files = {
        "skills/ejryan89-skill-core/scripts/git_worktrees.py": f"def untracked_files(client):\n    return {listing}\n",
        "tests/validation/validation_support.py": f"def untracked_paths(client):\n    return {listing}\n",
        "skills/alpha/scripts/filtered.py": (
            "import file_presence\n\n\ndef names(client, root):\n"
            f'    listed = {listing}.split("\\0")\n'
            "    return set(listed) - file_presence.untracked_sidecars(root, listed)\n"
        ),
        "skills/alpha/scripts/renamed.py": (
            "from file_presence import untracked_sidecars as sidecars\n\n\ndef names(client, root):\n"
            f'    listed = {listing}.split("\\0")\n    return set(listed) - sidecars(root, listed)\n'
        ),
        "tools/allowed.py": (
            'UNTRACKED_ALLOWED = {"seen": "reads untracked files that are never a change", "stale": "nothing"}\n\n\n'
            f"def seen(client):\n    return {listing}\n\n\ndef other(client):\n    return {listing}\n"
        ),
    }
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, files)
        found = python_checks.untracked_listing_problems(root, sorted(root / name for name in files))
    assert [problem.split(" ", 1)[0] for problem in found] == ["tools/allowed.py:9", "tools/allowed.py:"]
    assert (
        found[1]
        == "tools/allowed.py: UNTRACKED_ALLOWED allows stale, which holds nothing it sanctions; remove the entry"
    )


# A name listing's words read as git reads them: an option's value is never read as -z, --null, -q, or
# --quiet, a short bundle's valued letter takes the bundle's rest, `--` and grep's pattern end the options, and an
# option the policy's table does not know before -z refuses the call, since its value could be the -z.
@pytest.mark.parametrize(
    ("call", "refused"),
    [
        pytest.param('["grep", "-l", "-e", "-z", "pattern"]', True, id="grep -e takes -z as its pattern"),
        pytest.param('["grep", "-l", "-e", "-q", "pattern"]', True, id="grep -e takes -q as its pattern"),
        pytest.param('["grep", "-l", "--max-count", "-z", "x"]', True, id="grep --max-count takes -z"),
        pytest.param('["grep", "-l", "-ez", "pattern"]', True, id="grep -ez is -e given z"),
        pytest.param('["grep", "-l", "pattern", "-z"]', True, id="grep reads no option after its pattern"),
        pytest.param('["grep", "--bogus", "-z", "pattern"]', True, id="grep unknown option before -z"),
        pytest.param('["grep", "-l", "(", "-z", "pattern"]', True, id="grep reads no option after a group"),
        pytest.param('["grep", "-l", "-Oless", "-z", "x"]', True, id="grep -O is unknown, so refused"),
        pytest.param('["ls-files", pattern, "-z"]', True, id="ls-files run-time word before -z"),
        pytest.param('["ls-files", "-z", pattern]', False, id="ls-files run-time word after -z"),
        pytest.param('["grep", "-l", "-e", pattern, "-z"]', False, id="grep -z after -e and its value"),
        pytest.param('["grep", "--no-color", "-lz", "pattern"]', False, id="grep -z in a bundle of flags"),
        pytest.param('["ls-files", "-x", "-z"]', True, id="ls-files -x takes -z"),
        pytest.param('["ls-files", "--exclude-from", "-z"]', True, id="ls-files --exclude-from takes -z"),
        pytest.param('["ls-files", "-xz"]', True, id="ls-files -xz is -x given z"),
        pytest.param('["ls-files", "--bogus", "-z"]', True, id="ls-files unknown option before -z"),
        pytest.param('["ls-files", "--", "-z"]', True, id="ls-files reads -z after -- as a path"),
        pytest.param('["ls-files", "-x", "pattern", "-z"]', False, id="ls-files -z after -x and its value"),
        pytest.param('["ls-files", "--exclude=pattern", "-xpattern", "-z"]', False, id="ls-files stuck values"),
        pytest.param('["ls-files", "--others", "-vsz"]', False, id="ls-files -z in a bundle of flags"),
        pytest.param('["ls-tree", "--format", "-z", "HEAD"]', True, id="ls-tree --format takes -z"),
        pytest.param('["ls-tree", "--bogus", "-z", "HEAD"]', True, id="ls-tree unknown option before -z"),
        pytest.param('["ls-tree", "-r", "--name-only", "-z", "HEAD"]', False, id="ls-tree -z after flags"),
        pytest.param('["check-attr", "--source", "-z", "eol", "--", "a"]', True, id="check-attr --source takes -z"),
        pytest.param('["check-attr", "--bogus", "-z", "eol", "--", "a"]', True, id="check-attr unknown option"),
        pytest.param('["check-attr", "--source", "HEAD", "-z", "eol", "--", "a"]', False, id="check-attr -z after"),
        pytest.param('["check-ignore", "--bogus", "-q", "a"]', True, id="check-ignore unknown option before -q"),
        pytest.param('["check-ignore", "--no-index", "-q", "a"]', False, id="check-ignore -q after a flag"),
        pytest.param('["status", "--bogus", "-z", "--porcelain"]', True, id="status unknown option before -z"),
        pytest.param('["status", "--porcelain", "-z"]', False, id="status -z after --porcelain"),
        pytest.param('["worktree", "list", "--porcelain", "--expire", "-z"]', True, id="worktree --expire takes -z"),
        pytest.param('["worktree", "list", "--bogus", "-z", "--porcelain"]', True, id="worktree unknown option"),
        pytest.param('["worktree", "list", "--porcelain", "-z"]', False, id="worktree list -z"),
        pytest.param('["diff", "--name-only", "-S", "-z"]', True, id="diff -S takes -z"),
        pytest.param('["diff", "--name-only", "--bogus", "-z"]', True, id="diff unknown option before -z"),
        pytest.param('["diff", "--name-only", "-S", "x", "-z"]', False, id="diff -z after -S and its value"),
        pytest.param('["diff-files", "-O", "-z"]', True, id="diff-files -O takes -z"),
        pytest.param('["diff-files", "-Oorder", "-z"]', False, id="diff-files -z after a stuck -O"),
        pytest.param('["diff-index", "-l", "-z", "HEAD"]', True, id="diff-index -l takes -z"),
        pytest.param('["diff-index", "-S", "--quiet", "HEAD"]', True, id="diff-index -S takes --quiet"),
        pytest.param('["diff-index", "--raw", "-z", "HEAD"]', False, id="diff-index -z after --raw"),
        pytest.param('["diff-tree", "-r", "-S", "-z", "HEAD"]', True, id="diff-tree -S takes -z"),
        pytest.param('["diff-tree", "-rS", "-z", "HEAD"]', True, id="diff-tree -rS takes -z"),
        pytest.param('["diff-tree", "-rz", "HEAD"]', False, id="diff-tree -z in a bundle of flags"),
        pytest.param('["log", "--name-only", "-L", "-z"]', True, id="log -L takes -z"),
        pytest.param('["log", "--name-only", "--no-merges", "-z"]', False, id="log -z after flags"),
        pytest.param('["show", "--name-only", "--decorate-refs", "-z"]', True, id="show --decorate-refs takes -z"),
        pytest.param('["show", "--name-only", "-z", "HEAD"]', False, id="show -z after --name-only"),
        # The last of -z and --no-null, and of -q and --no-quiet, decides, in either order and after a bundle.
        pytest.param('["status", "--porcelain", "-z", "--no-null"]', True, id="status --no-null cancels -z"),
        pytest.param('["status", "--porcelain", "--no-null", "-z"]', False, id="status -z after --no-null"),
        pytest.param('["grep", "-l", "--null", "--no-null", "x"]', True, id="grep --no-null cancels --null"),
        pytest.param('["grep", "-l", "--no-null", "--null", "x"]', False, id="grep --null after --no-null"),
        pytest.param('["ls-files", "-vz", "--no-null"]', True, id="ls-files --no-null cancels a bundle's z"),
        pytest.param('["ls-files", "--no-null", "-vz"]', False, id="ls-files a bundle's z after --no-null"),
        pytest.param('["check-ignore", "-q", "--no-quiet", "a"]', True, id="check-ignore --no-quiet cancels -q"),
        pytest.param('["check-ignore", "--no-quiet", "-q", "a"]', False, id="check-ignore -q after --no-quiet"),
        pytest.param('["diff-index", "--quiet", "--no-quiet", "HEAD"]', True, id="diff-index --no-quiet cancels"),
        # After a word the tables do not know, a word git may read as --no-null cancels -z, as any abbreviation.
        pytest.param('["status", "--porcelain", "-z", "--no-nu"]', True, id="status abbreviated --no-null"),
        pytest.param('["ls-files", "-z", "--bogus", "--no-null"]', True, id="ls-files --no-null after unknown"),
        pytest.param('["ls-files", "-z", "--bogus", "--others"]', False, id="ls-files no cancel after unknown"),
        pytest.param('["ls-files", "-z", "--bogus", "--", "--no-null"]', False, id="ls-files --no-null path"),
        pytest.param('["ls-files", "-z", pattern, "--no-null"]', True, id="ls-files --no-null after run-time"),
        # A q in a bundle is -q, read before a letter the table does not know, which cannot take it as its value.
        pytest.param('["check-ignore", "-qv", "a"]', False, id="check-ignore -q in a bundle"),
        pytest.param('["check-ignore", "-v", "a"]', True, id="check-ignore a bundle without q"),
        # After the reading stops, a word git may read as --no-quiet cancels an earlier -q.
        pytest.param('["check-ignore", "-q", "--bogus", "--no-qui", "a"]', True, id="--no-quiet after unknown"),
        pytest.param('["check-ignore", "-q", "--bogus", "a"]', False, id="check-ignore -q before unknown"),
        # A word known only by its type is read as run time, and a bundle or option whose letters the tables know keeps
        # -z and -q, given before it or after it.
        pytest.param('["ls-files", b"-z"]', True, id="ls-files a bytes word is read as run time"),
        pytest.param('["check-ignore", "-q", pattern]', False, id="check-ignore -q before a run-time word"),
        pytest.param('["ls-files", "-sv", "-z"]', False, id="ls-files -z after a bundle of flags"),
        pytest.param('["ls-files", "-z", "-sv"]', False, id="ls-files -z before a bundle of flags"),
        pytest.param('["ls-files", "-z", "-t"]', False, id="ls-files -z before an unknown short option"),
        pytest.param('["diff", "--name-only", "--quiet", "-R"]', False, id="diff --quiet before an unknown short"),
        pytest.param('["ls-files", "--exclude=x", "-z"]', False, id="ls-files -z after a stuck long value"),
        pytest.param('["diff", "--name-only", "-z", "--bogus", "--no-renames"]', False, id="--no-renames cancels none"),
        pytest.param('["grep", "-l", "-", "-z"]', True, id="grep reads - as its pattern"),
    ],
)
def test_git_separator_policy_reads_a_listing_s_words_as_git_does(call: str, refused: bool) -> None:
    source = f"def listing(client, pattern):\n    client.output({call})\n"
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"skills/alpha/scripts/alpha.py": source})
        found = python_checks.git_separator_problems(root, sorted(root.rglob("*.py")))
    assert [problem.split(" ", 1)[0] for problem in found] == (["skills/alpha/scripts/alpha.py:2"] if refused else [])


# A format is read where the same reading of the words finds it: an option's value is no format, a word after `--`
# is a path, and a format known only at run time is not read, so the word after it is never taken for one.
@pytest.mark.parametrize(
    ("call", "refused"),
    [
        pytest.param('["log", "--format=%H %s"]', True, id="log format joined by a space"),
        pytest.param('["log", "-S", "--format=%H %s"]', False, id="log -S takes the word as its value"),
        pytest.param('["log", "--", "--format=%H %s"]', False, id="log reads a word after -- as a path"),
        pytest.param('["log", "--bogus", "--format=%H %s"]', True, id="log format after an unknown option"),
        pytest.param('["for-each-ref", "--format", "%(refname) %(objectname)"]', True, id="for-each-ref format"),
        pytest.param('["for-each-ref", "--format", pattern, "%(refname) %(objectname)"]', False, id="run-time format"),
        pytest.param('["log", "--bogus", "--", "--format=%H %s"]', False, id="log path after unknown and --"),
        pytest.param('["log", "--decorate-refs", "%an %s"]', False, id="log --decorate-refs takes a pattern"),
        pytest.param('["log", "--bogus", "--format", pattern, "--format=%H %s"]', True, id="format after run-time"),
    ],
)
def test_git_separator_policy_reads_a_format_where_git_reads_one(call: str, refused: bool) -> None:
    source = f"def listing(client, pattern):\n    client.output({call})\n"
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"skills/alpha/scripts/alpha.py": source})
        found = python_checks.git_separator_problems(root, sorted(root.rglob("*.py")))
    assert [problem.split(" ", 1)[0] for problem in found] == (["skills/alpha/scripts/alpha.py:2"] if refused else [])


def test_git_separator_policy_names_an_unknown_option_and_the_table_to_add_it_to() -> None:
    source = 'def listing(client):\n    client.output(["ls-files", "--bogus", "-z"])\n'
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"skills/alpha/scripts/alpha.py": source})
        found = python_checks.git_separator_problems(root, sorted(root.rglob("*.py")))
    assert found == [
        "skills/alpha/scripts/alpha.py:2 lists names with git ls-files after '--bogus', which "
        "GIT_LISTING_OPTIONS does not know as an option, so whether git reads a later -z or -q, or --no-null or "
        "--no-quiet cancelling one, is unknown; add it to "
        "GIT_LISTING_OPTIONS['ls-files'] in tests/validation/python_checks.py as `git ls-files -h` lists it, or use "
        "GitClient.names, or pass -z before it, or state why in GIT_SEPARATOR_ALLOWED"
    ]


# A word known only at run time is named as one, and `--` ends the options, so a listing without -z before it is
# refused for that, never for `--` as an unknown option.
@pytest.mark.parametrize(
    ("call", "reason"),
    [
        pytest.param(
            '["ls-files", pattern]',
            "lists names with git ls-files after a word known only at run time, which GIT_LISTING_OPTIONS",
            id="run-time word",
        ),
        pytest.param('["ls-files", "--", "a"]', "lists names with git ls-files without -z, so git quotes", id="--"),
    ],
)
def test_git_separator_policy_names_what_stopped_its_reading(call: str, reason: str) -> None:
    source = f"def listing(client, pattern):\n    client.output({call})\n"
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"skills/alpha/scripts/alpha.py": source})
        found = python_checks.git_separator_problems(root, sorted(root.rglob("*.py")))
    assert [problem.split(" ", 1)[1][: len(reason)] for problem in found] == [reason]


def test_git_listing_options_hold_what_git_h_lists() -> None:
    # Each valued option as `git <subcommand> -h` lists it, `--[no-]exclude-from <file>` or `-l<n>`, and each flag the
    # repository's listings put before -z or --no-show-signature, as -h lists it too, but for log's --no-merges,
    # --first-parent, and --reverse, revision options -h does not show, which git-log(1) lists as taking no value.
    diff_valued = {"-l", "-O", "-S"}
    log_valued = diff_valued | {"-L", "--decorate-refs", "--decorate-refs-exclude"}
    diff_flags = {"--name-only", "--name-status", "--raw", "--numstat", "--no-renames"}
    grep_valued = {"--max-count", "--max-depth", "--threads", "--context", "--after-context", "--before-context"}
    expected = {
        "check-attr": ({"--source"}, set()),
        "check-ignore": (set(), {"--no-index"}),
        "diff": (diff_valued, diff_flags),
        "diff-files": (diff_valued, diff_flags),
        "diff-index": (diff_valued, diff_flags),
        "diff-tree": (diff_valued, diff_flags | {"-r"}),
        "grep": (
            grep_valued | {"-e", "-f", "-A", "-B", "-C", "-m"},
            {"--no-color", "--no-column", "-F", "-I", "-l", "-n"},
        ),
        "log": (log_valued, diff_flags | {"--first-parent", "--no-merges", "--reverse"}),
        "ls-files": (
            {"-x", "--exclude", "-X", "--exclude-from", "--exclude-per-directory", "--with-tree", "--format"},
            {"--cached", "--exclude-standard", "--others", "-s", "-v"},
        ),
        "ls-tree": ({"--format"}, {"--name-only", "-r"}),
        "show": (log_valued, diff_flags),
        "status": (set(), {"--porcelain"}),
        "worktree": ({"--expire"}, {"--porcelain"}),
    }
    tables = {
        name: (set(options.valued), set(options.flags)) for name, options in python_checks.GIT_LISTING_OPTIONS.items()
    }
    assert tables == expected


# The forms the shared call resolution, validation_support.resolved_call, reads for every policy that uses it: a name
# bound to a getattr of a constant name or a functools.partial, a `**` of a literal dict, of a dict() call, or of a name
# bound to one, `builtins.X`, an assignment expression, a tuple target, and a with target. Each source marks the line
# its policy refuses with `# read`, or marks none where it passes.
RESOLVED_IMPORTS = (
    "import builtins\nimport ctypes\nimport functools\nimport json\nimport operator\nfrom ctypes import wintypes\n\n\n"
)


def resolved_rows(policy: Callable[[Path, list[Path]], list[str]], body: str) -> list[str]:
    """The lines a policy refuses in a skill's module holding body after RESOLVED_IMPORTS, by their numbers."""
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"skills/alpha/scripts/alpha.py": RESOLVED_IMPORTS + body})
        found = policy(root, sorted(root.rglob("*.py")))
    return sorted({problem.split(" ", 1)[0].rpartition(":")[2] for problem in found})


def marked_rows(body: str) -> list[str]:
    """The numbers of the lines a body marks `# read`, counted after RESOLVED_IMPORTS."""
    source = RESOLVED_IMPORTS + body
    return sorted(str(number) for number, line in enumerate(source.splitlines(), 1) if line.endswith("# read"))


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "def f(p):\n    add = functools.partial(p.add_argument, type=float)\n    add('--timeout')  # read\n",
            id="a partial bound add_argument",
        ),
        pytest.param("def f(p):\n    p.add_argument('--timeout', **{'type': float})  # read\n", id="a ** literal"),
        pytest.param(
            "def f(p):\n    options = {'type': float}\n    p.add_argument('--timeout', **options)  # read\n",
            id="a ** name bound to a literal",
        ),
        pytest.param("def f(p):\n    p.add_argument('--timeout', **dict(type=int))  # read\n", id="a ** dict()"),
        pytest.param("def f(p):\n    p.add_argument('--timeout', type=builtins.float)  # read\n", id="builtins"),
        pytest.param(
            "def f(p):\n    add = getattr(p, 'add_argument')\n    add('--timeout', type=float)  # read\n",
            id="a getattr bound to a name",
        ),
        pytest.param("def f(p):\n    p.add_argument('--sleeptime', type=float)  # read\n", id="sleeptime"),
        pytest.param("def f(p):\n    p.add_argument('--waitSeconds', type=int)  # read\n", id="waitSeconds"),
        pytest.param("def f(p):\n    p.add_argument('--retryDelayMs', type=int)  # read\n", id="retryDelayMs"),
        pytest.param("def f(p):\n    p.add_argument('--times', type=int)\n", id="times counts repetitions"),
        pytest.param("def f(p):\n    p.add_argument('--timestamp', type=int)\n", id="a timestamp is no limit"),
        pytest.param("def f(p, options):\n    p.add_argument('--timeout', **options)\n", id="an unread ** passes"),
        # Any binding that may reach the read counts, a global's and a nonlocal's from their owner.
        pytest.param(
            "def f(p, q):\n    add = q.add_argument\n    add = p.add_argument\n"
            "    add('--timeout', type=float)  # read\n",
            id="add rebound in one scope",
        ),
        pytest.param(
            "def f(p):\n    kind = str\n    kind = float\n    p.add_argument('--timeout', type=kind)  # read\n",
            id="a type rebound in one scope",
        ),
        pytest.param(
            "def f(p):\n    kind = float\n    kind = str\n    p.add_argument('--timeout', type=kind)\n",
            id="a type rebound to str passes",
        ),
        pytest.param(
            "add = None\n\n\ndef setup(p):\n    global add\n    add = p.add_argument\n\n\n"
            "def f():\n    add('--timeout', type=float)  # read\n",
            id="a global add",
        ),
        pytest.param(
            "def f(p):\n    options = {}\n    options['type'] = float\n"
            "    p.add_argument('--timeout', **options)  # read\n",
            id="a ** dict given a key after binding",
        ),
        pytest.param(
            "def f(p):\n    options = {}\n    options.update(type=float)\n"
            "    p.add_argument('--timeout', **options)  # read\n",
            id="a ** dict updated after binding",
        ),
        pytest.param(
            "def f(p, other):\n    options = {}\n    options.update(other)\n"
            "    p.add_argument('--timeout', **options)\n",
            id="a ** dict updated from another mapping is unread",
        ),
        pytest.param(
            "def f(p):\n    operator.attrgetter('add_argument')(p)('--timeout', type=float)  # read\n",
            id="an attrgetter of add_argument",
        ),
        pytest.param(
            "def f(p):\n    options = {}\n    options['type'] = float\n    options = {}\n"
            "    p.add_argument('--timeout', **options)\n",
            id="a key added before the dict is bound again passes",
        ),
        pytest.param(
            "def f(p):\n    kind = str\n    for _ in range(2):\n"
            "        p.add_argument('--timeout', type=kind)  # read\n        kind = float\n",
            id="a type a loop binds after the read",
        ),
    ],
)
def test_time_option_policy_reads_each_form_resolved_call_follows(body: str) -> None:
    assert resolved_rows(python_checks.time_option_problems, body) == marked_rows(body)


# Each word of the time-word catalogue, as an option of its own, is a time.
@pytest.mark.parametrize("word", sorted(python_checks.TIME_WORDS))
def test_time_option_policy_reads_every_time_word(word: str) -> None:
    body = f"def f(p):\n    p.add_argument('--{word}', type=float)  # read\n"
    assert resolved_rows(python_checks.time_option_problems, body) == marked_rows(body)


def test_time_words_hold_each_limit_word_and_unit() -> None:
    # Pinned against literals, not the constant under test.
    assert {
        "ttl",
        "duration",
        "backoff",
        "sec",
        "secs",
        "millis",
        "msec",
        "millisecond",
        "usec",
        "microseconds",
        "mins",
        "hrs",
    } <= python_checks.TIME_WORDS


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("def f(s, d):\n    getattr(s, 'write')(json.dumps(d))  # read\n", id="a getattr write"),
        pytest.param(
            "def f(path, d):\n    dumps = getattr(json, 'dumps')\n    path.write_text(dumps(d))  # read\n",
            id="a getattr dumps",
        ),
        pytest.param(
            "def f(path, d):\n    dumps = functools.partial(json.dumps, indent=2)\n"
            "    path.write_text(dumps(d))  # read\n",
            id="a partial dumps",
        ),
        pytest.param(
            "class Store:\n    def __init__(self, d):\n        self.text = json.dumps(d)\n\n"
            "    def save(self, path):\n        path.write_text(self.text)  # read\n",
            id="JSON text on an attribute",
        ),
        pytest.param(
            "class Store:\n    def __init__(self):\n        self.encoder = json.JSONEncoder()\n\n"
            "    def save(self, path, d):\n        path.write_text(self.encoder.encode(d))  # read\n",
            id="an encoder on an attribute",
        ),
        pytest.param(
            "class Mine(json.JSONEncoder):\n    pass\n\n\ndef f(path, d):\n"
            "    path.write_text(Mine().encode(d))  # read\n",
            id="a JSONEncoder subclass",
        ),
        pytest.param(
            "TEXT = json.dumps({'a': 1})\n\n\ndef f(path):\n    path.write_text(TEXT)  # read\n",
            id="module-level text written in a function",
        ),
        pytest.param(
            "def f(path, d):\n    path.write_text(json.JSONEncoder.encode(json.JSONEncoder(), d))  # read\n",
            id="an unbound encode",
        ),
        pytest.param(
            "def f(path, d):\n    write = functools.partial(path.write_text, encoding='utf-8')\n"
            "    write(json.dumps(d))  # read\n",
            id="a partial write",
        ),
        pytest.param(
            "class Store:\n    def __init__(self, d):\n        self.text = 'plain'\n\n"
            "    def save(self, path):\n        path.write_text(self.text)\n",
            id="plain text on an attribute passes",
        ),
        pytest.param(
            "class A:\n    def __init__(self, d):\n        self.text = json.dumps(d)\n\n\n"
            "class B:\n    def __init__(self, t):\n        self.text = t\n\n"
            "    def save(self, s):\n        s.write(self.text)\n",
            id="another class's attribute of the same name passes",
        ),
        pytest.param(
            "def f(path, d, pretty):\n    if pretty:\n        dumps = functools.partial(json.dumps, indent=2)\n"
            "    else:\n        dumps = json.dumps\n    path.write_text(dumps(d))  # read\n",
            id="dumps bound in both branches",
        ),
        pytest.param(
            "dumps = None\n\n\ndef load():\n    global dumps\n    dumps = json.dumps\n\n\n"
            "def f(path, d):\n    path.write_text(dumps(d))  # read\n",
            id="a global dumps",
        ),
        pytest.param(
            "class C:\n    TEXT = json.dumps({})\n\n    def save(self, s):\n        s.write(self.TEXT)  # read\n"
            "        s.write(C.TEXT)  # read\n",
            id="class-level text through self and the class",
        ),
        pytest.param(
            "def f(path, d):\n    path.write_text(json.encoder.JSONEncoder().encode(d))  # read\n",
            id="json.encoder.JSONEncoder",
        ),
        pytest.param(
            "from json import JSONEncoder\n\n\ndef f(path, d):\n    path.write_text(JSONEncoder().encode(d))  # read\n",
            id="a from-imported JSONEncoder",
        ),
        pytest.param(
            "def f(stream, d):\n    print(json.dumps(d), file=stream)  # read\n    print(json.dumps(d), file=None)\n",
            id="a print to a stream, and to None",
        ),
        pytest.param(
            "import pkg.atomic_file\n\n\ndef f(path, d):\n"
            "    pkg.atomic_file.replace_text(path, json.dumps(d))  # read\n",
            id="a file writer reached through a dotted package",
        ),
        pytest.param(
            "T = None\n\n\nclass A:\n    def m(self):\n        global T\n        T = self.text\n\n"
            "    def __init__(self, d):\n        self.text = json.dumps(d)\n\n\n"
            "class B:\n    def n(self, s):\n        s.write(T)  # read\n",
            id="text another class's attribute gave a global",
        ),
        pytest.param(
            "class Mine(json.JSONEncoder):\n    pass\n\n\ndef f(path, d):\n"
            "    path.write_text(json.JSONEncoder().encode(d))  # read\n",
            id="JSONEncoder itself beside a subclass",
        ),
        pytest.param(
            "class Store:\n    def __init__(self, d):\n        self.text = json.dumps(d)\n\n"
            "    def save(self, path):\n        text = self.text\n        path.write_text(text)  # read\n",
            id="an attribute's text through a local name",
        ),
        pytest.param(
            "class Store:\n    def first(self):\n        self.b = self.a\n\n"
            "    def second(self, d):\n        self.a = json.dumps(d)\n\n"
            "    def save(self, s):\n        s.write(self.b)  # read\n",
            id="text an attribute bound later gives",
        ),
        pytest.param(
            "class Store:\n    def first(self):\n        self.enc = self.base\n\n"
            "    def second(self):\n        self.base = json.JSONEncoder()\n\n"
            "    def save(self, s, d):\n        s.write(self.enc.encode(d))  # read\n",
            id="an encoder an attribute bound later gives",
        ),
        pytest.param(
            "def f(s):\n    t = json.dumps({})\n    t = 'x'\n    s.write(t)\n",
            id="text bound again to plain text passes",
        ),
        pytest.param(
            "def f(s, d):\n    t = ''\n    for _ in range(2):\n        s.write(t)  # read\n        t = json.dumps(d)\n",
            id="text a loop binds after the write",
        ),
        pytest.param(
            "def f(s, d):\n    for _ in range(2):\n        t = 'x'\n        s.write(t)\n        t = json.dumps(d)\n",
            id="text a loop binds after the write but before it again passes",
        ),
    ],
)
def test_json_write_policy_reads_each_form_resolved_call_follows(body: str) -> None:
    assert resolved_rows(python_checks.json_write_problems, body) == marked_rows(body)


DECLARED = "    lib.CloseHandle.argtypes = [wintypes.HANDLE]\n    lib.CloseHandle.restype = wintypes.BOOL\n"


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            f"def a(h):\n    lib = ctypes.WinDLL('user32')\n{DECLARED}    return lib.CloseHandle(h)\n\n\n"
            "def b(h):\n    lib = ctypes.WinDLL('kernel32')\n    return lib.CloseHandle(h)  # read\n",
            id="one name for two libraries in two functions",
        ),
        pytest.param(
            f"def a(h, name):\n    lib = ctypes.WinDLL(name)\n{DECLARED}    return lib.CloseHandle(h)\n\n\n"
            "def b(h, name):\n    lib = ctypes.WinDLL(name)\n    return lib.CloseHandle(h)  # read\n",
            id="one load's text in two functions",
        ),
        pytest.param(
            "def f(h):\n    if (lib := ctypes.WinDLL('k')):\n        lib.CloseHandle(h)  # read\n",
            id="an assignment expression",
        ),
        pytest.param(
            "def f(h):\n    lib, other = ctypes.WinDLL('k'), None\n    lib.CloseHandle(h)  # read\n",
            id="a tuple target",
        ),
        pytest.param(
            "def f(h):\n    with ctypes.WinDLL('k') as lib:\n        lib.CloseHandle(h)  # read\n", id="a with target"
        ),
        pytest.param("def f(h):\n    getattr(ctypes.windll, 'kernel32').CloseHandle(h)  # read\n", id="a getattr lib"),
        pytest.param("def f(h):\n    getattr(ctypes, 'WinDLL')('k').CloseHandle(h)  # read\n", id="a getattr loader"),
        pytest.param("def f(o):\n    ctypes.pythonapi.Py_IncRef(o)  # read\n", id="pythonapi"),
        pytest.param("def f(h):\n    ctypes.pydll.python3.Close(h)  # read\n", id="pydll"),
        pytest.param("def f(h):\n    ctypes.oledll.LoadLibrary('x').Close(h)  # read\n", id="oledll.LoadLibrary"),
        pytest.param(
            "def f(h):\n    lib = ctypes.WinDLL('k')\n"
            "    lib.Close.argtypes = lib.Open.argtypes = [wintypes.HANDLE]\n"
            "    lib.Close.restype = lib.Open.restype = wintypes.BOOL\n    lib.Close(h)\n    lib.Open(h)\n",
            id="a chained declaration passes",
        ),
        pytest.param(
            "def f(h):\n    lib = ctypes.WinDLL('k')\n"
            "    lib.Close.argtypes, lib.Close.restype = [wintypes.HANDLE], wintypes.BOOL\n    lib.Close(h)\n",
            id="an unpacked declaration passes",
        ),
        pytest.param(
            "def f(h):\n    try:\n        lib = ctypes.WinDLL('kernel32')\n    except OSError:\n"
            "        lib = ctypes.CDLL('libc.so.6')\n    lib.CloseHandle(h)  # read\n",
            id="a library bound in a try and its handler",
        ),
        pytest.param(
            "def f(h, windows):\n    if windows:\n        lib = ctypes.WinDLL('kernel32')\n    else:\n"
            "        lib = ctypes.CDLL('libc.so.6')\n    lib.CloseHandle(h)  # read\n",
            id="a library bound in both arms",
        ),
        pytest.param(
            "lib = None\n\n\ndef load():\n    global lib\n    lib = ctypes.WinDLL('kernel32')\n\n\n"
            "def use(h):\n    lib.CloseHandle(h)  # read\n",
            id="a global library",
        ),
        pytest.param(
            "def outer(h):\n    lib = None\n\n    def inner():\n        nonlocal lib\n"
            "        lib = ctypes.WinDLL('kernel32')\n\n    inner()\n    lib.CloseHandle(h)  # read\n",
            id="a nonlocal library",
        ),
        pytest.param(
            f"def f(h):\n    lib = ctypes.WinDLL('user32')\n{DECLARED}    lib = ctypes.WinDLL('kernel32')\n"
            "    lib.CloseHandle(h)  # read\n",
            id="a library rebound in one scope",
        ),
        pytest.param(
            "def f(h):\n    try:\n        lib = ctypes.WinDLL('kernel32')\n    except OSError:\n"
            f"        lib = ctypes.CDLL('libc.so.6')\n{DECLARED}    lib.CloseHandle(h)\n",
            id="a declaration after a try and its handler passes",
        ),
        pytest.param(
            "class K:\n    lib = ctypes.WinDLL('k')\n\n    def f(self, h):\n        self.lib.CloseHandle(h)  # read\n"
            "        K.lib.CloseHandle(h)  # read\n",
            id="a class-level library through self and the class",
        ),
        pytest.param(
            "class K:\n    def b(self):\n        self.lib = ctypes.WinDLL('kernel32')\n\n"
            "    def a(self):\n        user32 = ctypes.WinDLL('user32')\n"
            "        user32.F.argtypes = [wintypes.HANDLE]\n        user32.F.restype = wintypes.BOOL\n"
            "        self.lib = user32\n\n    def c(self, h):\n        self.lib.F(h)  # read\n",
            id="a place bound to two libraries counts both",
        ),
        pytest.param(
            "def f():\n    lib = ctypes.WinDLL('k')\n    g = functools.partial(lib.CloseHandle, 1)\n    g()  # read\n",
            id="a partial of a foreign function bound to a name",
        ),
        pytest.param(
            "def f():\n    lib = ctypes.WinDLL('k')\n    functools.partial(lib.CloseHandle, 1)()  # read\n",
            id="a partial of a foreign function called in place",
        ),
        pytest.param(
            "def f():\n    lib = ctypes.WinDLL('k')\n"
            "    functools.partial(operator.attrgetter('CloseHandle')(lib), 1)()  # read\n",
            id="a partial over an attrgetter of a foreign function",
        ),
        pytest.param(
            "def f(h):\n    lib = None\n    for _ in range(2):\n        if lib:\n"
            "            lib.CloseHandle(h)  # read\n        lib = ctypes.WinDLL('k')\n",
            id="a library a loop binds after the call",
        ),
        pytest.param(
            "if True:\n\n    def load():\n        return ctypes.WinDLL('k')\n\n\n"
            "def f(h):\n    load().CloseHandle(h)  # read\n",
            id="a loader defined under a top-level block",
        ),
    ],
)
def test_ctypes_policy_reads_each_form_resolved_call_follows(body: str) -> None:
    assert resolved_rows(python_checks.ctypes_declaration_problems, body) == marked_rows(body)


# Each foreign function a module refers to other than by calling it, which a caller anywhere may call with arguments,
# refused unless both its argtypes and its restype are assigned; a function a refused call names is reported there.
@pytest.mark.parametrize(
    "body",
    [
        pytest.param("def f():\n    lib = ctypes.WinDLL('k')\n    return lib.Probe  # read\n", id="returned"),
        pytest.param(
            "def f():\n    lib = ctypes.WinDLL('k')\n    return dict(probe=lib.Probe)  # read\n", id="held in a record"
        ),
        pytest.param(
            "def f():\n    lib = ctypes.WinDLL('k')\n    lib.Probe.restype = ctypes.c_int\n"
            "    return lib.Probe  # read\n",
            id="given only its restype",
        ),
        pytest.param(
            "def f():\n    lib = ctypes.WinDLL('k')\n    lib.Probe.restype = ctypes.c_int\n"
            "    probe = lib.Probe  # read\n    return probe()\n",
            id="bound to a name and called with no arguments",
        ),
        pytest.param(
            "def f():\n    lib = ctypes.WinDLL('k')\n    return getattr(lib, 'Probe')  # read\n", id="a literal getattr"
        ),
        pytest.param(
            "class K:\n    def __init__(self):\n        self.lib = ctypes.WinDLL('k')\n\n"
            "    def probe(self):\n        return self.lib.Probe  # read\n",
            id="read off the library a class binds",
        ),
        pytest.param(
            "def f():\n    lib = ctypes.WinDLL('k')\n    lib.Probe.argtypes = []\n"
            "    lib.Probe.restype = ctypes.c_int\n    return lib.Probe\n",
            id="declared both ways passes",
        ),
        pytest.param(
            "def f(holder):\n    lib = ctypes.WinDLL('k')\n    setattr(holder, 'probe', lib.Probe)  # read\n",
            id="stored by setattr",
        ),
        pytest.param(
            "def f(holder):\n    lib = ctypes.WinDLL('k')\n    return getattr(holder, 'probe', lib.Probe)  # read\n",
            id="a getattr's default",
        ),
        pytest.param(
            "def f():\n    lib = ctypes.WinDLL('k')\n    return getattr(lib.Probe, '__call__')  # read\n",
            id="a getattr of a member no declaration is",
        ),
        pytest.param(
            "def f(x):\n    lib = ctypes.WinDLL('k')\n    return x.getattr(lib.Probe, 'restype')  # read\n",
            id="a method named getattr on another receiver",
        ),
        pytest.param(
            "import builtins\n\n\ndef f():\n    lib = ctypes.WinDLL('k')\n"
            "    return builtins.getattr(lib.Probe, 'restype'), builtins.delattr(lib.Probe, 'errcheck')\n",
            id="a declaration looked up through builtins passes",
        ),
        pytest.param(
            "def f():\n    lib = ctypes.WinDLL('k')\n    if hasattr(lib.Probe, 'errcheck'):\n"
            "        delattr(lib.Probe, 'errcheck')\n    setattr(lib.Probe, 'errcheck', None)\n"
            "    return getattr(lib.Probe, 'restype')\n",
            id="a member looked up on a foreign function passes",
        ),
        pytest.param(
            "def f():\n    lib = ctypes.WinDLL('k')\n    lib.Probe(1)  # read\n    return lib.Probe\n",
            id="a function a refused call names, held too, is reported once",
        ),
        pytest.param(
            "def f():\n    lib = ctypes.WinDLL('k')\n    return lib.Probe.restype, lib.Probe.argtypes\n",
            id="a declaration read passes",
        ),
        pytest.param(
            "def f():\n    lib = ctypes.WinDLL('k')\n    lib.Probe = None\n    del lib.Probe\n",
            id="a library attribute stored or deleted passes",
        ),
    ],
)
def test_ctypes_policy_refuses_a_foreign_function_referenced_undeclared(body: str) -> None:
    assert resolved_rows(python_checks.ctypes_declaration_problems, body) == marked_rows(body)


def test_ctypes_policy_names_the_declarations_a_held_function_lacks() -> None:
    held = "import ctypes\n\n\ndef f():\n    lib = ctypes.WinDLL('k')\n    return lib.Probe\n"
    assert run_claim_policy(
        python_checks.ctypes_declaration_problems, "CTYPES_ALLOWED", held, "tests/support/x.py"
    ) == [
        "skills/alpha/scripts/alpha.py:6 hands out Probe through ctypes, which any caller may call with arguments, "
        "with no argtypes or restype assigned in the module; assign both, or state why in CTYPES_ALLOWED",
        "tools/broken.py: CTYPES_ALLOWED must map each function, class, or assignment to its reason",
    ]


OUTPUT_IMPORTS = "import json\nimport subprocess\n\nfrom text_lines import program_lines, text_lines\n\n\n"
OUTPUT_READER = OUTPUT_IMPORTS + "def events(output):\n    return text_lines(output)\n"
OUTPUT_SOURCE = (
    OUTPUT_IMPORTS + 'OUTPUT_SOURCES = {"talk_to": "the lines a program wrote, read through a queue"}\n\n\n'
    "def talk_to(command):\n    return queued(command)\n"
)


# Each way the output split check follows a program's output beyond one scope, a violating module set and a conforming
# one, as the modules and the module each refusal names: a parameter a call in another module fills, a function an
# OUTPUT_SOURCES entry declares a source, called in its module, through a parameter bound in exactly the form
# `name = name or function`, or from another module, a module function's return, a comprehension over output, a part
# of a split of output, and a line program_lines gives.
@pytest.mark.parametrize(
    ("files", "refused"),
    [
        pytest.param(
            {
                "tools/reader.py": OUTPUT_READER,
                "tools/caller.py": "import subprocess\n\nfrom reader import events\n\n\n"
                "def f(command):\n    return events(subprocess.check_output(command, text=True))\n",
            },
            ["tools/reader.py:8"],
            id="a parameter another module's call fills with output",
        ),
        pytest.param(
            {
                "tools/reader.py": OUTPUT_READER,
                "tools/caller.py": "from reader import events\n\n\ndef f(path):\n"
                "    return events(path.read_text(encoding='utf-8'))\n",
            },
            [],
            id="a parameter another module's call fills with a file's text",
        ),
        pytest.param(
            {"tools/source.py": OUTPUT_SOURCE + "\n\ndef f(command):\n    return text_lines(talk_to(command))\n"},
            ["tools/source.py:15"],
            id="a declared source's return",
        ),
        pytest.param(
            {
                "tools/source.py": OUTPUT_IMPORTS + "def talk_to(command):\n    return queued(command)\n\n\n"
                "def f(command):\n    return text_lines(talk_to(command))\n"
            },
            [],
            id="an undeclared function's return no program gives",
        ),
        pytest.param(
            {
                "tools/source.py": OUTPUT_SOURCE + "\n\ndef f(command, talk=None):\n    talk = talk or talk_to\n"
                "    return text_lines(talk(command))\n"
            },
            ["tools/source.py:16"],
            id="a declared source a parameter holds in exactly the or form",
        ),
        pytest.param(
            {
                "tools/source.py": OUTPUT_SOURCE
                + "\n\ndef f(command, talk=None):\n    talk = talk_to if talk is None else talk\n"
                "    lines = program_lines(talk_to(command))\n    return text_lines(talk(command))\n"
            },
            [],
            id="a declared source a parameter holds in another form",
        ),
        pytest.param(
            {
                "tools/source.py": OUTPUT_SOURCE,
                "tools/caller.py": "from source import talk_to\nfrom text_lines import text_lines\n\n\n"
                "def f(command):\n    return text_lines(talk_to(command))\n",
            },
            ["tools/caller.py:6"],
            id="a declared source another module calls",
        ),
        pytest.param(
            {
                "tools/returns.py": OUTPUT_IMPORTS
                + "def run(command):\n    return subprocess.run(command).stdout\n\n\n"
                "def f(command):\n    return text_lines(run(command))\n"
            },
            ["tools/returns.py:12"],
            id="a module function's return of output",
        ),
        pytest.param(
            {
                "tools/returns.py": OUTPUT_IMPORTS + "def run(path):\n    return path.read_text(encoding='utf-8')\n\n\n"
                "def f(path):\n    return text_lines(run(path))\n"
            },
            [],
            id="a module function's return of a file's text",
        ),
        pytest.param(
            {
                "tools/comprehension.py": OUTPUT_IMPORTS + "def f(command):\n"
                "    texts = [item for item in json.loads(subprocess.check_output(command))]\n"
                "    for text in texts:\n        text_lines(text)\n"
            },
            ["tools/comprehension.py:10"],
            id="an item of a comprehension over output",
        ),
        pytest.param(
            {
                "tools/comprehension.py": OUTPUT_IMPORTS + "def f(paths):\n"
                "    texts = [path.read_text(encoding='utf-8') for path in paths]\n"
                "    for text in texts:\n        text_lines(text)\n"
            },
            [],
            id="an item of a comprehension over files' text",
        ),
        pytest.param(
            {
                "tools/parts.py": OUTPUT_IMPORTS + "def f(command):\n"
                "    return text_lines(subprocess.check_output(command, text=True).split('## Skills', 1)[1])\n"
            },
            ["tools/parts.py:8"],
            id="a part of a split of output",
        ),
        pytest.param(
            {
                "tools/parts.py": OUTPUT_IMPORTS + "def f(command):\n"
                "    for line in program_lines(subprocess.check_output(command, text=True)):\n"
                "        text_lines(line)\n"
            },
            ["tools/parts.py:9"],
            id="a line program_lines gives of output",
        ),
        # The modules are read in path order, the reader first, so only reading them again reaches it.
        pytest.param(
            {
                "tools/a_reader.py": OUTPUT_READER,
                "tools/b_middle.py": "from a_reader import events\n\n\ndef relay(output):\n    return events(output)\n",
                "tools/c_caller.py": "import subprocess\n\nfrom b_middle import relay\n\n\n"
                "def f(command):\n    return relay(subprocess.check_output(command, text=True))\n",
            },
            ["tools/a_reader.py:8"],
            id="a parameter a call two modules away fills with output",
        ),
        pytest.param(
            {
                "tools/returns.py": OUTPUT_IMPORTS + "def run(command):\n    def inner():\n"
                "        return subprocess.run(command).stdout\n\n    return inner\n\n\n"
                "def f(command):\n    return text_lines(run(command))\n"
            },
            [],
            id="a module function whose nested function returns output",
        ),
        # A program's log a declared parameter names, split where the module reads it and from the function's caller;
        # with no read of it, the declaration is refused instead.
        pytest.param(
            {
                "tools/log.py": OUTPUT_IMPORTS + 'OUTPUT_SOURCES = {"read_log.log": "the log a hook writes"}\n\n\n'
                "def read_log(log):\n    return log.read_bytes().decode('utf-8')\n\n\n"
                "def f(path):\n    return text_lines(read_log(path))\n"
            },
            ["tools/log.py:15"],
            id="a program's log a declared parameter names, read in its function",
        ),
        pytest.param(
            {
                "tools/log.py": OUTPUT_IMPORTS + 'OUTPUT_SOURCES = {"read_log.log": "the log a hook writes"}\n\n\n'
                "def read_log(log):\n    return log.name\n\n\ndef f(path):\n    return text_lines(read_log(path))\n"
            },
            ["tools/log.py:"],
            id="a program's log a declared parameter names that no read reads",
        ),
        pytest.param(
            {
                "tools/log.py": OUTPUT_IMPORTS + 'OUTPUT_SOURCES = {"read_log.log": "the log a hook writes"}\n\n\n'
                "def read_log(log):\n    return text_lines(log.read_bytes().decode('utf-8'))\n"
            },
            ["tools/log.py:11"],
            id="a program's log a declared parameter names, split in its function",
        ),
        pytest.param(
            {
                "tools/log.py": OUTPUT_IMPORTS + 'OUTPUT_SOURCES = {"read_log.log": "the log a hook writes"}\n\n\n'
                "def read_log(log):\n    return program_lines(log.read_bytes().decode('utf-8'))\n"
            },
            [],
            id="a program's log a declared parameter names, split at its line feeds",
        ),
        # A field of a class another module defines, but stdout, stderr, or output, is a stated limit.
        pytest.param(
            {
                "tools/done.py": "import subprocess\nfrom dataclasses import dataclass\n\n\n"
                "@dataclass\nclass Done:\n    code: int\n    text: str\n\n\n"
                "def run(command):\n    return Done(0, subprocess.check_output(command, text=True))\n",
                "tools/caller.py": "from text_lines import text_lines\n\n\n"
                "def f(done):\n    return text_lines(done.text)\n",
            },
            [],
            id="a field of a class another module defines",
        ),
        # A streaming handle's output, which a stated limit once left out.
        *(
            pytest.param(
                {
                    "tools/streams.py": "from bounded_process import streaming\nfrom text_lines import text_lines\n\n\n"
                    f"def f(command):\n    with streaming(command) as running:\n        return text_lines({read})\n"
                },
                ["tools/streams.py:7"],
                id=f"a bounded_process.streaming handle's {form}",
            )
            for form, read in (("read()", "running.read(10).decode()"), ("errors()", "running.errors().decode()"))
        ),
        # The stated limits: each passes.
        *(
            pytest.param(
                {
                    "tools/runner.py": "import subprocess\n\n\n"
                    "def run(command):\n    return subprocess.run(command, text=True).stdout\n",
                    "tools/caller.py": f"{imports}\nfrom text_lines import text_lines\n\n\n"
                    f"def f(command):\n    return text_lines({call}(command))\n",
                },
                [],
                id=f"the return of a function another module defines, called as {call}",
            )
            for imports, call in (("from runner import run", "run"), ("import runner", "runner.run"))
        ),
        # A call through the or form of a function another module defines is not followed, a declared source's
        # included, so the declaration it would read is refused as unread: the check fails closed.
        pytest.param(
            {
                "tools/source.py": OUTPUT_SOURCE,
                "tools/caller.py": "from source import talk_to\nfrom text_lines import text_lines\n\n\n"
                "def f(command, talk=None):\n    talk = talk or talk_to\n    return text_lines(talk(command))\n",
            },
            ["tools/source.py:"],
            id="a declared source of another module a parameter holds in the or form",
        ),
    ],
)
def test_output_split_policy_follows_output_across_functions_and_modules(
    files: dict[str, str], refused: list[str]
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, files)
        found = python_checks.output_split_problems(root, sorted(root.rglob("*.py")))
    assert [problem.split(" ", 1)[0] for problem in found] == refused, found


# An OUTPUT_SOURCES declaration takes the allowances' form: each entry names a function the module defines at its top
# level whose return a call reads, with its reason.
@pytest.mark.parametrize(
    ("declaration", "problem"),
    [
        pytest.param(
            '{"talk_to": "a reason", "stale": "a reason"}',
            "tools/source.py: OUTPUT_SOURCES names stale, which the module defines no function by",
            id="an entry that names no function",
        ),
        pytest.param(
            '{"talk_to": "a reason", "unread": "a reason"}',
            "tools/source.py: OUTPUT_SOURCES names unread, whose return no call reads as a program's output; remove "
            "the entry",
            id="an entry whose return no call reads",
        ),
        pytest.param(
            '{"talk_to": "a reason", "talk_to.missing": "a reason"}',
            "tools/source.py: OUTPUT_SOURCES names talk_to.missing, which names no parameter of a function the module "
            "defines at its top level",
            id="a log entry that names no parameter",
        ),
        pytest.param(
            '{"talk_to": "a reason", "unread.command": "a reason"}',
            "tools/source.py: OUTPUT_SOURCES names unread.command, whose file no read in the module reads as a "
            "program's log; remove the entry",
            id="a log entry whose file no read reads",
        ),
        pytest.param(
            '{"talk_to": ""}',
            "tools/source.py: OUTPUT_SOURCES must map each function whose return is a program's output to its reason",
            id="an entry with no reason",
        ),
    ],
)
def test_output_split_policy_refuses_a_stale_or_unreasoned_output_source(declaration: str, problem: str) -> None:
    source = (
        f"from text_lines import program_lines\n\n\nOUTPUT_SOURCES = {declaration}\n\n\n"
        "def talk_to(command):\n    return queued(command)\n\n\ndef unread(command):\n    return queued(command)\n"
        "\n\ndef f(command):\n    unread(command)\n    return program_lines(talk_to(command))\n"
    )
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"tools/source.py": source})
        found = python_checks.output_split_problems(root, sorted(root.rglob("*.py")))
    assert found == [problem]


def test_output_split_policy_reports_no_source_as_unread_beside_a_module_it_cannot_read() -> None:
    source = 'OUTPUT_SOURCES = {"talk_to": "a reason"}\n\n\ndef talk_to(command):\n    return queued(command)\n'
    caller = (
        "import source\nfrom text_lines import program_lines\n\n\n"
        "def f(command):\n    return program_lines(source.talk_to(command))\n"
    )
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"tools/source.py": source, "tools/caller.py": caller})
        paths = sorted(root.rglob("*.py"))
        assert python_checks.output_split_problems(root, paths) == []
        write_fixture_tree(root, {"tools/caller.py": f"{caller}def broken(:\n"})
        found = python_checks.output_split_problems(root, paths)
    assert len(found) == 1, found
    assert found[0].startswith("tools/caller.py does not parse: ")


# Each name listing GIT_NAME_LISTINGS adds is also a command whose output the output split check names as git's, -z or
# not.
@pytest.mark.parametrize("command", ["diff-tree", "diff-index", "diff-files", "check-ignore", "check-attr"])
def test_output_split_policy_names_git_in_a_split_of_each_listing_command(command: str) -> None:
    source = f"def split(client):\n    client.output([{command!r}, '-z', 'HEAD']).splitlines()\n"
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"skills/alpha/scripts/alpha.py": source})
        found = python_checks.output_split_problems(root, sorted(root.rglob("*.py")))
    assert [problem.split(" ", 1)[0] for problem in found] == ["skills/alpha/scripts/alpha.py:2"]
    assert f"splits the output of git {command} where a line feed does not end its line" in found[0]


TIME_OPTION_SOURCE = """\
import argparse

from seconds_option import positive_seconds


def parser():
    result = argparse.ArgumentParser()
    result.add_argument("--timeout", type=float, default=30.0)
    result.add_argument("--read-timeout", "-r", type=float)
    result.add_argument("--wait", type=float, metavar="SECONDS")
    result.add_argument("limit", type=float, dest="limit_minutes")
    result.add_argument_group("g").add_argument("--max_hours", type=float)
    result.add_argument("--timeout-ok", type=positive_seconds)
    result.add_argument("--ratio", type=float)
    result.add_argument("--attempts", type=int)
    result.add_argument("--seconds-listed", type=str)
    result.add_argument("--delay", type=float)
    result.add_argument("--interval", type=float)
    result.add_argument("--time-limit", type=float)
    result.add_argument("--max-time", type=float)
    result.add_argument("--timeout", type=int)
    add = result.add_argument
    add("--retry-wait", type=float)
    getattr(result, "add_argument")("--poll-ms", type=int)
    result.add_argument("--limit", type=int)
    result.add_argument("--min-count", type=int)
    result.add_argument("--days", type=int)
    result.add_argument("--times", type=int)
    result.add_argument("--wait-ok", type=positive_seconds)
    return result


def sanctioned(result):
    result.add_argument("--seconds", type=float)


TIME_OPTION_ALLOWED = {"sanctioned": "a reason", "stale": "a reason"}
"""


def test_time_option_policy_refuses_a_float_time_option() -> None:
    alpha = "skills/alpha/scripts/alpha.py"
    found = run_claim_policy(python_checks.time_option_problems, "TIME_OPTION_ALLOWED", TIME_OPTION_SOURCE, alpha)
    tail = "; use ejryan89-skill-core's seconds_option.positive_seconds, or state why in TIME_OPTION_ALLOWED"
    remedy = f"with type=float, which accepts nan, inf, 0, and a negative number{tail}"
    whole = f"with type=int, which accepts 0 and a negative number{tail}"
    assert found == [
        f"{alpha}:8 reads --timeout {remedy}",
        f"{alpha}:9 reads --read-timeout {remedy}",
        f"{alpha}:10 reads --wait {remedy}",
        f"{alpha}:11 reads limit_minutes {remedy}",
        f"{alpha}:12 reads --max_hours {remedy}",
        f"{alpha}:17 reads --delay {remedy}",
        f"{alpha}:18 reads --interval {remedy}",
        f"{alpha}:19 reads --time-limit {remedy}",
        f"{alpha}:20 reads --max-time {remedy}",
        f"{alpha}:21 reads --timeout {whole}",
        f"{alpha}:23 reads --retry-wait {remedy}",
        f"{alpha}:24 reads --poll-ms {whole}",
        f"{alpha}: TIME_OPTION_ALLOWED allows stale, which holds nothing it sanctions; remove the entry",
        "tools/broken.py: TIME_OPTION_ALLOWED must map each function, class, or assignment to its reason",
    ]


def content_errors_beside_the_fixture_reader(root: Path, files: list[Path]) -> list[str]:
    """The content-errors policy over a tree whose cores hold the fixture reader alone, so it names no core family."""
    return python_checks.content_error_problems(root, files, {})


# Each claim policy's forms its paragraph in "Validation" in docs/adding-a-skill.md names, beyond the plain one: a
# module in a skill's scripts beside ejryan89-skill-core's fixture reader, whose line marked `# read` is refused.
CLAIM_FORMS: list[tuple[str, Callable[[Path, list[Path]], list[str]], str]] = [
    # "directly or through a repository function that lets the reader's errors escape"
    (
        "a reader bound to a module-level name",
        content_errors_beside_the_fixture_reader,
        "import reader\n\nREAD = reader.read\n\n\ndef f(text):\n    try:  # read\n        return READ(text)\n"
        "    except OSError:\n        return None\n",
    ),
    (
        "a reader called through a module-level lambda",
        content_errors_beside_the_fixture_reader,
        "import reader\n\nREAD = lambda text: reader.read(text)\n\n\ndef f(text):\n    try:  # read\n"
        "        return READ(text)\n    except OSError:\n        return None\n",
    ),
    (
        "a reader called through a method of a class in the module",
        content_errors_beside_the_fixture_reader,
        "import reader\n\n\nclass Loader:\n    def load(self, text):\n        return reader.read(text)\n\n\n"
        "def f(text):\n    try:  # read\n        return Loader().load(text)\n"
        "    except OSError:\n        return None\n",
    ),
    # "every process the repository starts runs without git's repository-selecting variables"
    *(
        (f"a start through {start}", python_checks.process_environment_problems, f"import os\n\n\n{call}  # read\n")
        for start, call in (
            ("os.execve", "os.execve('x', ['x'], dict(os.environ))"),
            ("os.execle", "os.execle('x', 'x', dict(os.environ))"),
            ("os.spawnve", "os.spawnve(os.P_WAIT, 'x', ['x'], dict(os.environ))"),
            ("os.posix_spawn", "os.posix_spawn('x', ['x'], dict(os.environ))"),
            ("os.system", "os.system('x')"),
            ("an event loop's subprocess_exec", "loop.subprocess_exec(object, 'x', env=dict(os.environ))"),
        )
    ),
    # "a call that opens, reads, or writes text without an encoding="
    *(
        (f"text through {opener}", python_checks.encoding_problems, f"{imports}\n\n\n{call}  # read\n")
        for opener, imports, call in (
            ("codecs.open", "import codecs", "codecs.open('p').read()"),
            ("builtins.open", "import builtins", "builtins.open('p').read()"),
            ("os.popen", "import os", "os.popen('git status').read()"),
            ("subprocess.getoutput", "import subprocess", "subprocess.getoutput('git status')"),
            # "a path's read_text, write_text, or open in a text mode", named on the class with the path first, where
            # the path's slot is no encoding.
            ("Path.read_text unbound", "from pathlib import Path", "Path.read_text(p)"),
            ("Path.read_text unbound given the path's slot", "from pathlib import Path", "Path.read_text(p, None)"),
            ("pathlib.Path.write_text unbound", "import pathlib", "pathlib.Path.write_text(p, s)"),
            ("Path.open unbound", "from pathlib import Path", "Path.open(p, 'w')"),
            ("Path.open unbound in a text mode", "from pathlib import Path", "Path.open(p, 'r', -1)"),
            ("zipfile.Path.read_text unbound", "import zipfile", "zipfile.Path.read_text(p)"),
            # zipfile.Path.open takes its encoding first after the mode, a slot earlier than pathlib's.
            ("zipfile.Path.open unbound", "import zipfile", "zipfile.Path.open(p, 'r')"),
            ("zipfile.Path.open bound", "import zipfile", "zipfile.Path(z).open('r')"),
            # On a receiver that may be either class, a buffering size at zipfile's slot names no encoding.
            ("a path's open given a buffering size", "import pathlib", "pathlib.Path(p).open('r', -1)"),
            ("an open on any receiver given a buffering size", "import os", "p.open('r', -1)"),
            # subprocess opens its pipes in text when given errors=, as it does for text= or universal_newlines=.
            *(
                (f"subprocess.{start} given errors=", "import subprocess", f"subprocess.{start}(a, errors='strict')")
                for start in ("run", "Popen", "check_output")
            ),
        )
    ),
    # a write that takes json.dumps text "through a name its function binds to it"
    (
        "a print to a stream",
        python_checks.json_write_problems,
        "import json\n\n\ndef f(d, fh):\n    print(json.dumps(d), file=fh)  # read\n",
    ),
    (
        "text an augmented assignment adds to",
        python_checks.json_write_problems,
        "import json\n\n\ndef f(d, p):\n    text = ''\n    text += json.dumps(d)\n"
        "    p.write_text(text, encoding='utf-8')  # read\n",
    ),
    # "a use of json.loads"
    (
        "json.loads through getattr",
        python_checks.json_parse_problems,
        "import json\n\ngetattr(json, 'loads')('1')  # read\n",
    ),
    # a one-argument int() "that converts a regular-expression group"
    (
        "a stripped group",
        python_checks.int_parse_problems,
        "import re\n\n\ndef f(text):\n    m = re.match('(.*)', text)\n    return int(m.group(1).strip())  # read\n",
    ),
    (
        "groups mapped through int",
        python_checks.int_parse_problems,
        "import re\n\n\ndef f(text):\n    m = re.match('(.*)', text)\n    return list(map(int, m.groups()))  # read\n",
    ),
]


def run_claim_form(policy: Callable[[Path, list[Path]], list[str]], source: str) -> list[str]:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(
            root,
            {
                "skills/ejryan89-skill-core/scripts/reader.py": CONTENT_READER_SOURCE,
                "skills/alpha/scripts/alpha.py": source,
            },
        )
        return policy(root, sorted(root.rglob("*.py")))


@pytest.mark.parametrize(("policy", "source"), [pytest.param(*form[1:], id=form[0]) for form in CLAIM_FORMS])
def test_each_claim_policy_refuses_every_form_its_paragraph_names(
    policy: Callable[[Path, list[Path]], list[str]], source: str
) -> None:
    line = next(number for number, text in enumerate(source.splitlines(), 1) if text.endswith("# read"))
    found = run_claim_form(policy, source)
    assert [problem.split(" ", 1)[0] for problem in found] == [f"skills/alpha/scripts/alpha.py:{line}"], found


# Forms the same policies pass, each with why.
CLAIM_PASSES: list[tuple[str, Callable[[Path, list[Path]], list[str]], str]] = [
    # A start given a cleared environment, at its own position, passes like subprocess.run's env=.
    (
        "os.execve given a cleared environment",
        python_checks.process_environment_problems,
        "import os\n\nfrom bounded_process import without_repository_variables\n\n\n"
        "os.execve('x', ['x'], without_repository_variables(os.environ))\n",
    ),
    # bounded_process clears the variables from whatever environment it is given.
    (
        "ejryan89-skill-core's runner",
        python_checks.process_environment_problems,
        "import os\n\nfrom bounded_process import run_bounded\n\n\nrun_bounded(['x'], 60, env=dict(os.environ))\n",
    ),
    # subprocess.getoutput and codecs.open each take an encoding.
    (
        "subprocess.getoutput with an encoding",
        python_checks.encoding_problems,
        "import subprocess\n\n\nsubprocess.getoutput('x', encoding='utf-8')\n",
    ),
    (
        "codecs.open with an encoding",
        python_checks.encoding_problems,
        "import codecs\n\n\ncodecs.open('p', encoding='utf-8').read()\n",
    ),
    # A path method named on its class takes its encoding one slot after the path, and a binary open needs none.
    *(
        (f"{call} unbound with its encoding", python_checks.encoding_problems, f"{imports}\n\n\n{call}\n")
        for imports, call in (
            ("from pathlib import Path", "Path.read_text(p, 'utf-8')"),
            ("import pathlib", "pathlib.Path.write_text(p, s, 'utf-8')"),
            ("from pathlib import Path", "Path.open(p, 'w', -1, 'utf-8')"),
            ("from pathlib import Path", "Path.open(p, 'rb')"),
        )
    ),
    # zipfile.Path.open names its encoding first after the mode, bound or unbound, and so does a pathlib path's open
    # at its own slot.
    *(
        (f"{call} with its encoding", python_checks.encoding_problems, f"{imports}\n\n\n{call}\n")
        for imports, call in (
            ("import zipfile", "zipfile.Path(z).open('r', 'utf-8')"),
            ("import zipfile", "zipfile.Path.open(p, 'r', 'utf-8')"),
            ("import zipfile", "zipfile.Path(z).open('r', encoding='utf-8')"),
            ("import pathlib", "pathlib.Path(p).open('r', -1, 'utf-8')"),
            ("import subprocess", "subprocess.run(a, errors='strict', encoding='utf-8')"),
            # An errors= that is empty or None leaves the pipes in bytes.
            ("import subprocess", "subprocess.run(a, errors=None)"),
            # fileinput hands each file to a hook that names its own encoding.
            ("import fileinput", "fileinput.input(f, openhook=fileinput.hook_encoded('utf-8'))"),
            ("import fileinput", "fileinput.input(f, mode='rb')"),
            ("import logging", "logging.FileHandler(p, 'a', 'utf-8')"),
        )
    ),
    # A print with no file= writes to standard output, the script's report, which is no file or stream it names.
    (
        "a print to standard output",
        python_checks.json_write_problems,
        "import json\n\n\ndef f(d):\n    print(json.dumps(d))\n",
    ),
    # getattr of another attribute reads no parser.
    (
        "getattr of json.dumps",
        python_checks.json_parse_problems,
        "import json\n\ngetattr(json, 'dumps')(1)\n",
    ),
]


@pytest.mark.parametrize(("policy", "source"), [pytest.param(*form[1:], id=form[0]) for form in CLAIM_PASSES])
def test_each_claim_policy_passes_the_forms_its_paragraph_leaves_out(
    policy: Callable[[Path, list[Path]], list[str]], source: str
) -> None:
    assert run_claim_form(policy, source) == []


def _opener_call(name: str, opener: TextOpener, encoding: str) -> str:
    """A module calling a TEXT_OPENERS entry in a text mode, with what else it is given."""
    module = name.rpartition(".")[0]
    imports = f"import {module}\n\n\n" if module else ""
    mode = "mode='wt'" if opener.default_mode else ""
    arguments = ", ".join(part for part in (mode, encoding) if part)
    return f"{imports}{name}({arguments})  # read\n"


# Every text opener the table names, in a text mode: refused without an encoding, and passed with one.
@pytest.mark.parametrize("name", sorted(TEXT_OPENERS))
def test_the_encoding_policy_reads_every_text_opener_in_the_table(name: str) -> None:
    opener = TEXT_OPENERS[name]
    found = run_claim_form(python_checks.encoding_problems, _opener_call(name, opener, ""))
    line = 4 if "." in name else 1
    assert [problem.split(" ", 1)[0] for problem in found] == [f"skills/alpha/scripts/alpha.py:{line}"], found
    for keyword in opener.encoding_keywords:
        source = _opener_call(name, opener, f"{keyword}=e")
        assert run_claim_form(python_checks.encoding_problems, source) == [], (name, keyword)


# The forms "A failure is never read as absence" names in its Search for, and the paragraph in docs/adding-a-skill.md
# that names what the presence policy refuses, for every presence predicate, each a module the policy must refuse: a
# predicate's False returned as an empty answer, skipped past with a continue, walked past with a while, chosen against
# an empty value, returned, or kept or dropped by a comprehension or a filter.
PRESENCE_PREDICATE_CALLS = {
    "exists": "p.exists()",
    "is_file": "p.is_file()",
    "is_dir": "p.is_dir()",
    "is_mount": "p.is_mount()",
    "is_socket": "p.is_socket()",
    "is_fifo": "p.is_fifo()",
    "is_block_device": "p.is_block_device()",
    "is_char_device": "p.is_char_device()",
    "os.path.exists": "os.path.exists(p)",
    "os.path.lexists": "os.path.lexists(p)",
    "os.path.isfile": "os.path.isfile(p)",
    "os.path.isdir": "os.path.isdir(p)",
    "os.path.ismount": "os.path.ismount(p)",
    "os.access": "os.access(p, os.F_OK)",
}
PRESENCE_EMPTIES_OF_EMPTIES = ("None, None", "(None, '')", "[None, 0]", "[[], {}]")
PRESENCE_EMPTIES = ("", "None", "False", "0", '""', 'b""', "[]", "()", "{}", "set()", "frozenset()", "dict()", "list()")
PRESENCE_SHAPES = {
    "if not P: return E": "def f(p):\n    if not {call}:\n        return {empty}\n    return p.read_text()\n",
    "if not P or Q: return E": "def f(p, q):\n    if q or not {call}:\n        return {empty}\n    return 1\n",
    "if P: ... else: return E": (
        "def f(p):\n    if {call}:\n        x = 1\n    else:\n        return {empty}\n    return x\n"
    ),
    "if not P: continue": (
        "def f(ps):\n    for p in ps:\n        if not {call}:\n            continue\n        print(p)\n"
    ),
    "while not P": "def f(p):\n    while not {call}:\n        p = p.parent\n    return p\n",
    "if not P: break": ("def f(ps):\n    for p in ps:\n        if not {call}:\n            break\n        print(p)\n"),
    "if not P: print, return E": (
        "def f(p):\n    if not {call}:\n        print('missing', p)\n        return {empty}\n    return 1\n"
    ),
    "if not P: log, continue": (
        "import logging\n\n\ndef f(ps):\n    for p in ps:\n        if not {call}:\n"
        "            logging.warning('missing %s', p)\n            continue\n        print(p)\n"
    ),
    "if not P: warnings.warn, return E": (
        "import warnings\n\n\ndef f(p):\n    if not {call}:\n        warnings.warn('missing')\n        return {empty}\n"
        "    return 1\n"
    ),
    "if not P: sys.stderr.write, return E": (
        "import sys\n\n\ndef f(p):\n    if not {call}:\n        sys.stderr.write('missing')\n        return {empty}\n"
        "    return 1\n"
    ),
    "if not P: sys.stdout.write, continue": (
        "import sys\n\n\ndef f(ps):\n    for p in ps:\n        if not {call}:\n"
        "            sys.stdout.write('skipped')\n            continue\n        print(p)\n"
    ),
    "if P: ... else: log, return E": (
        "def f(p, log):\n    if {call}:\n        return 1\n    else:\n        log.info('gone')\n        pass\n"
        "        return {empty}\n"
    ),
    "if not (P and Q): continue": (
        "def f(ps, q):\n    for p in ps:\n        if not ({call} and q):\n            continue\n        print(p)\n"
    ),
    "if not (Q or P): return E": "def f(p, q):\n    if not (q or {call}):\n        return {empty}\n    return 1\n",
    "if P: return V, then return E": "def f(p):\n    if {call}:\n        return p.read_text()\n    return {empty}\n",
    "if P: return V at the function's end": "def f(p):\n    if {call}:\n        return p.read_text()\n",
    "if P: return V in a loop, then return E": (
        "def f(ps):\n    for p in ps:\n        if {call}:\n            return p\n    return {empty}\n"
    ),
    "if P: return V in a with at the function's end": (
        "def f(p, lock):\n    with lock:\n        if {call}:\n            return p\n"
    ),
    "V if P else E": "def f(p):\n    return p.read_text() if {call} else {empty}\n",
    "V if P and Q else E": "def f(p, q):\n    return p.read_text() if q and {call} else {empty}\n",
    "E if not P else V": "def f(p):\n    return {empty} if not {call} else p.read_text()\n",
    "return P": "def f(p):\n    return {call}\n",
    "return not P": "def f(p):\n    return not {call}\n",
    "return Q and P": "def f(p, q):\n    return q and {call}\n",
    "lambda: P": "def f(ps):\n    return sorted(ps, key=lambda p: {call})\n",
    "[e for e in es if P]": "def f(ps):\n    return [p for p in ps if {call}]\n",
    "[e for e in es if not P]": "def f(ps):\n    return [p for p in ps if not {call}]\n",
    "{e for e in es if Q and P}": "def f(ps, q):\n    return {{p for p in ps if q and {call}}}\n",
    "{e: v for e in es if P}": "def f(ps):\n    return {{p: 1 for p in ps if {call}}}\n",
    "any(P for e in es)": "def f(ps):\n    return any({call} for p in ps)\n",
    "a name bound to P": "def f(p):\n    found = {call}\n    if not found:\n        return {empty}\n    return 1\n",
    "a name P's assignment expression binds": (
        "def f(p):\n    if not (found := {call}):\n        return {empty}\n    return found\n"
    ),
}


def _presence_form(shape: str, call: str, empty: str) -> str:
    body = PRESENCE_SHAPES[shape].format(call=call, empty=empty or "None")
    if not empty and shape == "if not P: return E":
        body = body.replace("return None\n", "return\n")
    return f"import os\nimport os.path as osp\nfrom os.path import isfile\n\n\n{body}"


# A presence predicate named anywhere outside file_presence and link_probe, whatever its answer then reaches: each a
# module the policy must refuse, since a predicate's False answers alike for a path it cannot stat and one that is not
# there, so no use of it is read as safe.
PRESENCE_PREDICATE_USES = {
    "a predicate handed to map": "import os\n\n\ndef f(ps):\n    return any(map(os.path.exists, ps))\n",
    "a predicate bound to a name": (
        "from pathlib import Path\n\n\ndef f(p):\n    check = Path.exists\n    if not check(p):\n"
        "        return None\n    return 1\n"
    ),
    "a predicate bound at module level": "import os\n\nCHECK = os.path.isdir\n\n\ndef f(p):\n    return CHECK(p)\n",
    "a predicate bound to an attribute": "class A:\n    def __init__(self, p):\n        self.check = p.is_file\n",
    "a predicate reached through getattr": (
        "def f(p):\n    if not getattr(p, 'exists')():\n        return None\n    return 1\n"
    ),
    "a path module's predicate reached through getattr": (
        "import os\n\n\ndef f(p):\n    return getattr(os.path, 'isfile')(p)\n"
    ),
    "a predicate called by operator.methodcaller": (
        "import operator\n\n\ndef f(ps):\n    return [p for p in ps if operator.methodcaller('is_dir')(p)]\n"
    ),
    "a predicate called by an imported methodcaller": (
        "from operator import methodcaller\n\n\ndef f(p):\n    return 1 if methodcaller('exists')(p) else 2\n"
    ),
    "posixpath's isfile": "import posixpath\n\n\ndef f(p):\n    return 1 if posixpath.isfile(p) else 2\n",
    "ntpath's isdir by its name": "from ntpath import isdir\n\n\ndef f(p):\n    return 1 if isdir(p) else 2\n",
    "genericpath's exists": "import genericpath\n\n\ndef f(p):\n    return 1 if genericpath.exists(p) else 2\n",
    "P == False": "def f(p):\n    if p.is_file() == False:\n        return None\n    return 1\n",
    "P is False": "def f(p):\n    if p.is_file() is False:\n        return None\n    return 1\n",
    "not P as an operand of an and": "def f(p, q):\n    if not p.is_file() and q:\n        return None\n    return 1\n",
    "a returned sentinel name": (
        "def f(p):\n    result = []\n    if not p.is_dir():\n        return result\n    return list(p.iterdir())\n"
    ),
    "a branch that does other work before its empty answer": (
        "def f(p):\n    if not p.is_file():\n        count = 1\n        return None\n    return 1\n"
    ),
    "an if P guard around work whose result is an answer": (
        "def f(ps, tokens):\n    for p in ps:\n        if p.is_file():\n            tokens.update(p.read_text())\n"
        "    return tokens\n"
    ),
    "a branch that warns by an imported warn": (
        "from warnings import warn\n\n\ndef f(p):\n    if not p.is_file():\n        warn('missing')\n"
        "        return None\n    return 1\n"
    ),
    "a predicate stored": "def f(p):\n    return {'present': p.exists()}\n",
    "a predicate handed to a call": "def f(p, report):\n    report(p.exists())\n    return 1\n",
    "a predicate whose False leads to a value": "def f(p):\n    return p.read_text() if p.is_file() else 'default'\n",
    "a guard before a removal": "def f(p):\n    if p.exists():\n        p.unlink()\n    return 1\n",
    "a raise on a predicate's True": "def f(p):\n    if p.exists():\n        raise OSError(p)\n    return 1\n",
    "a predicate a refusal reads as a kind": (
        "def f(p, link):\n    if not p.is_file() or link(p):\n        raise OSError(f'{p} is not a regular file')\n"
        "    return 1\n"
    ),
}
# A stat or listing whose OSError a handler answers with nothing, each call by each handler the policy reads, and a
# contextlib.suppress of it.
PRESENCE_STAT_CALLS = {
    "a path's stat": "p.stat()",
    "a path's lstat": "p.lstat()",
    "a path's iterdir": "list(p.iterdir())",
    "os.stat": "os.stat(p)",
    "os.scandir": "list(os.scandir(p))",
    "os.listdir": "os.listdir(p)",
    "file_presence.is_present": "file_presence.is_present(p)",
    "file_presence.matching": "file_presence.matching(p, '*')",
    "a path's is_file": "p.is_file()",
    "a path's scandir": "list(p.scandir())",
    "a path's listdir": "p.listdir()",
    "a path's glob": "list(p.glob('*'))",
    "a path's rglob": "list(p.rglob('*'))",
    "os.lstat": "os.lstat(p)",
    "os.walk": "list(os.walk(p, onerror=fail))",
    "os.fwalk": "list(os.fwalk(p, onerror=fail))",
    "file_presence.is_directory": "file_presence.is_directory(p)",
    "file_presence.is_occupied": "file_presence.is_occupied(p)",
    "file_presence.is_there": "file_presence.is_there(p)",
    "os.path.getsize": "os.path.getsize(p)",
    "os.path.getmtime": "os.path.getmtime(p)",
    "os.path.getatime": "os.path.getatime(p)",
    "os.path.getctime": "os.path.getctime(p)",
    "a path's read_text": "p.read_text(encoding='utf-8')",
    "a path's read_bytes": "p.read_bytes()",
    "a path's open": "p.open('rb').read()",
    "open": "open(p, 'rb').read()",
    "io.open": "io.open(p, 'rb').read()",
    "os.open": "os.open(p, os.O_RDONLY)",
    # tree_reader.TreeReader's tests, each the file_presence test it wraps, on any receiver.
    "a reader's present": "reader.present(p)",
    "a reader's folder": "reader.folder(p)",
    "a reader's there": "reader.there(p)",
    "a reader's occupied": "reader.occupied(p)",
    "file_presence.listed": "file_presence.listed(p)",
    # tree_reader.TreeReader's reads, each of which stats, lists, or reads the path, on any receiver.
    "a reader's status": "reader.status(p)",
    "a reader's read_only": "reader.read_only(p)",
    "a reader's contents": "reader.contents(p)",
    "a reader's text": "reader.text(p)",
    "a reader's listing": "reader.listing(p)",
    # tree_reader.TreeReader's methods that judge the path, which raise TreeRefused, an OSError, for one it refuses.
    "a reader's is_link": "reader.is_link(p)",
    "a reader's opens_as": "reader.opens_as(p, 'a')",
    "a reader's link_text": "reader.link_text(p)",
    "a reader's replaced_file": "reader.replaced_file(p)",
    "a reader's judged": "reader.judged(p)",
    "a reader's climb": "list(reader.climb(p))",
    # atomic_file's present_when_replaced, file_presence.is_present of a path another process replaces.
    "atomic_file.present_when_replaced": "atomic_file.present_when_replaced(p)",
    "an imported present_when_replaced": "present_when_replaced(p)",
    # Its search and matches, read only on a receiver the module binds to a TreeReader, since a pattern's search and
    # another class's matches share the names.
    "a TreeReader's search": "TreeReader(p).search(p, fail)",
    "a TreeReader's matches": "TreeReader(p).matches(p, 'a')",
}
PRESENCE_HANDLERS = {
    "OSError": "except OSError:",
    "PermissionError": "except PermissionError:",
    "IOError": "except IOError:",
    "EnvironmentError": "except EnvironmentError:",
    "BaseException": "except BaseException:",
    "Exception": "except Exception:",
    "a bare except": "except:",
    "a tuple with OSError": "except (ValueError, OSError):",
    "os.error": "except os.error:",
    "a name the module binds to a tuple with OSError": "except ERRORS:",
}
_READER_IMPORT = "from tree_reader import TreeReader\n\n\n"
_READER_MAKER = f"{_READER_IMPORT}def made(p) -> TreeReader:\n    return TreeReader(p)\n\n\n"
# Each way a module binds a name to a TreeReader: (its imports, the function's parameters after `p, keep`, the
# statements before the try, and the receiver called).
READER_RECEIVERS = {
    "a TreeReader made in place": (_READER_IMPORT, "", "", "TreeReader(p)"),
    "a TreeReader the module reaches by its module": ("import tree_reader\n\n\n", "", "", "tree_reader.TreeReader(p)"),
    "a name assigned a TreeReader": (_READER_IMPORT, "", "    reader = TreeReader(p)\n", "reader"),
    "a name annotated as a TreeReader": (_READER_IMPORT, "", "    reader: TreeReader = make(p)\n", "reader"),
    "a call of a function annotated as returning a TreeReader": (_READER_MAKER, "", "", "made(p)"),
    "a name assigned from a function annotated as returning a TreeReader": (
        _READER_MAKER,
        "",
        "    reader = made(p)\n",
        "reader",
    ),
    "a parameter annotated as a TreeReader": (_READER_IMPORT, ", reader: TreeReader", "", "reader"),
    "a parameter annotated as a quoted TreeReader": (_READER_IMPORT, ', reader: "TreeReader"', "", "reader"),
    "a parameter annotated as a TreeReader or None": (_READER_IMPORT, ", reader: TreeReader | None", "", "reader"),
    "a parameter annotated through its module": (
        "import tree_reader\n\n\n",
        ", reader: tree_reader.TreeReader",
        "",
        "reader",
    ),
    "a parameter annotated as a TreeReader imported under another name": (
        "from tree_reader import TreeReader as Reader\n\n\n",
        ", reader: Reader",
        "",
        "reader",
    ),
}
# Each way a class binds an attribute of its instances to a TreeReader.
READER_ATTRIBUTES = {
    "an attribute a class annotates as a TreeReader": "    reader: TreeReader\n",
    "an attribute an instance is assigned a TreeReader": (
        "    def __init__(self, tree):\n        self.reader = TreeReader(tree)\n"
    ),
}
PRESENCE_HANDLED = {
    **{
        f"{handler} around {call}": (
            "import atomic_file\nimport io\nimport os\nimport file_presence\n"
            "from atomic_file import present_when_replaced\nfrom tree_reader import TreeReader\n\n"
            "ERRORS = (ValueError, OSError)\n\n\ndef f(p, fail):\n"
            f"    try:\n        x = {expression}\n    {clause}\n        return []\n    return x\n"
        )
        for call, expression in PRESENCE_STAT_CALLS.items()
        for handler, clause in PRESENCE_HANDLERS.items()
    },
    # A reader's search and matches, on each receiver the module binds to a TreeReader.
    **{
        f"an OSError handler around {method} on {receiver}": (
            f"{header}def f(p, keep{parameters}):\n{before}    try:\n        x = {called}.{method}(p, keep)\n"
            "    except OSError:\n        return []\n    return x\n"
        )
        for method in ("search", "matches")
        for receiver, (header, parameters, before, called) in READER_RECEIVERS.items()
    },
    **{
        f"an OSError handler around {method} on {receiver}": (
            f"from tree_reader import TreeReader\n\n\nclass Finder:\n{binding}\n"
            f"    def find(self, p, keep):\n        try:\n            x = self.reader.{method}(p, keep)\n"
            "        except OSError:\n            return []\n        return x\n"
        )
        for method in ("search", "matches")
        for receiver, binding in READER_ATTRIBUTES.items()
    },
    # An opener named by its own name rather than as a method, as `from codecs import open as copen` binds it.
    **{
        f"an OSError handler around {module}.open imported as {alias}": (
            f"from {module} import open as {alias}\n\n\ndef f(p):\n    try:\n        x = {alias}(p, 'rb').read()\n"
            "    except OSError:\n        return []\n    return x\n"
        )
        for module, alias in (("codecs", "copen"), ("builtins", "bopen"), ("io", "iopen"))
    },
    "an OSError handler that logs and continues": (
        "import os\n\n\ndef f(ps):\n    for p in ps:\n        try:\n            os.stat(p)\n"
        "        except OSError:\n            print('skipped', p)\n            continue\n        print(p)\n"
    ),
    "a pass handler that falls through to return None": (
        "def f(p):\n    try:\n        return p.stat().st_size\n    except OSError:\n        pass\n    return None\n"
    ),
    "a pass handler at the end of a function that returns a value": (
        "def f(p):\n    try:\n        return p.stat()\n    except OSError:\n        pass\n"
    ),
    "a logging handler that falls through to return []": (
        "def f(p):\n    try:\n        return list(p.iterdir())\n    except OSError:\n        print('skipped', p)\n"
        "    return []\n"
    ),
    "a pass handler in a loop that falls through to return False": (
        "import file_presence\n\n\ndef f(ps):\n    for p in ps:\n        try:\n"
        "            if file_presence.is_present(p):\n                return True\n        except OSError:\n"
        "            pass\n    return False\n"
    ),
    "a handler that binds an empty value its function returns": (
        "def f(p):\n    try:\n        st = p.stat()\n    except OSError:\n        st = None\n    return st\n"
    ),
    "contextlib.suppress of OSError around a stat": (
        "import contextlib\n\n\ndef f(p):\n    with contextlib.suppress(OSError):\n        return p.stat()\n"
        "    return None\n"
    ),
    "suppress by its name around a listing": (
        "from contextlib import suppress\n\n\ndef f(p):\n    with suppress(PermissionError, ValueError):\n"
        "        return list(p.iterdir())\n    return []\n"
    ),
    "suppress of a name the module binds to a tuple with OSError": (
        "import contextlib\n\nERRORS = (OSError,)\n\n\ndef f(p):\n    with contextlib.suppress(ERRORS):\n"
        "        return p.read_bytes()\n    return b''\n"
    ),
    "a suppress a nested function reaches through a name that shadows it": (
        "import contextlib\n\n\ndef f(p):\n    quiet = contextlib.suppress(OSError)\n    handler = quiet\n\n"
        "    def g():\n        quiet = handler\n        with quiet:\n            return p.stat()\n\n    return g\n"
    ),
    "a suppress a function reaches through a name that shadows one at the module's level": (
        "import contextlib\n\nquiet = contextlib.suppress(OSError)\nhandler = quiet\n\n\ndef g(p):\n"
        "    quiet = handler\n    with quiet:\n        return p.stat()\n"
    ),
    "a read in the items a suppress of OSError precedes": (
        "import contextlib\n\n\ndef f(p):\n    with contextlib.suppress(OSError), open(p) as h:\n"
        "        return h.read()\n    return None\n"
    ),
    "a read in the items of an async with a suppress of OSError precedes": (
        "from contextlib import suppress\n\n\nasync def f(p, lock):\n"
        "    async with lock, suppress(OSError), lock, p.open() as h:\n        return h.read()\n    return None\n"
    ),
    "a suppress of OSError an ExitStack enters around a stat": (
        "import contextlib\n\n\ndef f(p):\n    with contextlib.ExitStack() as stack:\n"
        "        stack.enter_context(contextlib.suppress(OSError))\n        return p.stat()\n    return None\n"
    ),
    "a suppress an ExitStack enters before a read in a block of the with": (
        "from contextlib import ExitStack, suppress\n\n\ndef f(p, q):\n    stack = ExitStack()\n    with stack:\n"
        "        stack.enter_context(suppress(PermissionError))\n        if q:\n            return p.read_text()\n"
        "    return ''\n"
    ),
    "a suppress of OSError bound to a name before the with": (
        "import contextlib\n\n\ndef f(p):\n    quiet = contextlib.suppress(OSError)\n    with quiet:\n"
        "        return p.stat()\n    return None\n"
    ),
    "a suppress of OSError a name may be bound to": (
        "import contextlib\n\n\ndef f(p, q):\n    quiet = contextlib.nullcontext()\n    if q:\n"
        "        quiet = contextlib.suppress(OSError)\n    with quiet:\n        return list(p.iterdir())\n"
        "    return []\n"
    ),
    "a suppress of OSError in a conditional expression bound to a name": (
        "import contextlib\n\n\ndef f(p, q):\n"
        "    quiet = contextlib.suppress(OSError) if q else contextlib.nullcontext()\n    with quiet:\n"
        "        return p.stat()\n    return None\n"
    ),
    "a suppress of OSError the module binds to a name": (
        "import contextlib\n\nQUIET = contextlib.suppress(OSError)\n\n\ndef f(p):\n    with QUIET:\n"
        "        return p.read_bytes()\n    return b''\n"
    ),
    "a suppress an ExitStack held in an attribute enters": (
        "import contextlib\n\n\nclass A:\n    def f(self, p):\n        with self.stack:\n"
        "            self.stack.enter_context(contextlib.suppress(OSError))\n            return p.stat()\n"
    ),
    "a suppress of a tuple with OSError the module binds, given starred": (
        "import contextlib\n\nERRORS = (OSError, ValueError)\n\n\ndef f(p):\n"
        "    quiet = contextlib.suppress(*ERRORS)\n    with quiet:\n        return p.stat()\n    return None\n"
    ),
    "a suppress of OSError an ExitStack pushes": (
        "import contextlib\n\n\ndef f(p):\n    with contextlib.ExitStack() as stack:\n"
        "        stack.push(contextlib.suppress(OSError))\n        return p.stat()\n    return None\n"
    ),
    "a suppress of OSError an enclosing function binds to a name": (
        "import contextlib\n\n\ndef outer():\n    quiet = contextlib.suppress(OSError)\n\n    def inner(p):\n"
        "        with quiet:\n            return p.stat()\n        return None\n\n    return inner\n"
    ),
    "a suppress bound to a name an ExitStack enters": (
        "import contextlib\n\n\nasync def f(p):\n    quiet = contextlib.suppress(OSError)\n"
        "    async with contextlib.AsyncExitStack() as stack:\n        stack.enter_context(quiet)\n"
        "        return p.stat()\n    return None\n"
    ),
    "a handler that binds a name nothing reads, then continues": (
        "import os\n\n\ndef f(ps):\n    for p in ps:\n        try:\n            os.stat(p)\n        except OSError:\n"
        "            failed = True\n            continue\n        print(p)\n"
    ),
    "a handler that counts in a name nothing reads, then breaks": (
        "import os\n\n\ndef f(ps):\n    misses = 0\n    for p in ps:\n        try:\n            os.stat(p)\n"
        "        except OSError:\n            misses += 1\n            break\n        print(p)\n"
    ),
    "a handler that warns by an imported warn": (
        "from warnings import warn\n\n\ndef f(p):\n    try:\n        return p.stat()\n    except OSError:\n"
        "        warn('unreadable')\n        return None\n"
    ),
    "a handler that binds a local name before its empty answer": (
        "def f(p):\n    try:\n        return p.read_text()\n    except OSError:\n        failed = True\n"
        "        return None\n"
    ),
    "a handler that adds to a local count before its empty answer": (
        "def f(p):\n    n = 0\n    try:\n        return p.read_text()\n    except OSError:\n        n += 1\n"
        "        return None\n"
    ),
    "a handler that binds a tuple of local names before its empty answer": (
        "def f(p):\n    try:\n        return p.read_text()\n    except OSError:\n"
        "        failed, why = True, 'unreadable'\n        return None\n"
    ),
    "a handler that returns a name bound to an empty value before the try": (
        "def f(p):\n    result = []\n    try:\n        result = list(p.iterdir())\n    except OSError:\n"
        "        return result\n    return result\n"
    ),
    "a handler that returns a name a tuple unpacking binds to an empty value before the try": (
        "def f(p):\n    result, why = [], 'unread'\n    try:\n        result = list(p.iterdir())\n"
        "    except OSError:\n        return result\n    return result\n"
    ),
    "a suppress an ExitStack enters through a name bound to it": (
        "from contextlib import ExitStack, suppress\n\n\ndef f(p):\n    with ExitStack() as stack:\n"
        "        s = stack\n        s.enter_context(suppress(OSError))\n        return p.stat()\n"
    ),
    "a suppress an ExitStack enters through a chain of names bound to it": (
        "from contextlib import ExitStack, suppress\n\n\ndef f(p):\n    stack = ExitStack()\n    s = stack\n"
        "    t = s\n    with stack:\n        t.enter_context(suppress(OSError))\n        return p.stat()\n"
    ),
    "a suppress an ExitStack enters in a loop after the stat": (
        "from contextlib import ExitStack, suppress\n\n\ndef f(ps):\n    with ExitStack() as stack:\n"
        "        for p in ps:\n            p.stat()\n            stack.enter_context(suppress(OSError))\n"
    ),
    "a suppress an ExitStack enters in a while loop before its test reads": (
        "from contextlib import ExitStack, suppress\n\n\ndef f(p):\n    with ExitStack() as stack:\n"
        "        while p.stat().st_size:\n            stack.enter_context(suppress(OSError))\n"
    ),
    "a suppress of OSError beside an unbound enter_context given the stack alone": (
        "import contextlib\n\n\ndef f(p):\n    with contextlib.ExitStack() as stack:\n"
        "        contextlib.ExitStack.enter_context(stack)\n        with contextlib.suppress(OSError):\n"
        "            return p.stat()\n"
    ),
    "a suppress ExitStack.enter_context enters, called unbound": (
        "import contextlib\n\n\ndef f(p):\n    with contextlib.ExitStack() as stack:\n"
        "        contextlib.ExitStack.enter_context(stack, contextlib.suppress(OSError))\n        return p.stat()\n"
    ),
    "a suppress AsyncExitStack.push pushes, called unbound through an import": (
        "from contextlib import AsyncExitStack, suppress\n\n\nasync def f(p):\n"
        "    async with AsyncExitStack() as stack:\n        AsyncExitStack.push(stack, suppress(OSError))\n"
        "        return p.stat()\n"
    ),
    "a suppress a tuple unpacking binds": (
        "from contextlib import suppress\n\n\ndef f(p):\n    quiet, other = suppress(OSError), None\n"
        "    with quiet:\n        return p.stat()\n    return None\n"
    ),
    "a suppress a nested list unpacking binds": (
        "from contextlib import suppress\n\n\ndef f(p):\n    [a, (b, quiet)] = [1, (2, suppress(OSError))]\n"
        "    with quiet:\n        return p.stat()\n    return None\n"
    ),
    "a suppress the module binds by a tuple unpacking": (
        "from contextlib import suppress\n\nQUIET, LOUD = suppress(OSError), None\n\n\ndef f(p):\n"
        "    with QUIET:\n        return p.stat()\n    return None\n"
    ),
    "a suppress a parameter's default gives": (
        "from contextlib import suppress\n\n\ndef f(p, quiet=suppress(OSError)):\n    with quiet:\n"
        "        return p.stat()\n    return None\n"
    ),
    "a suppress a keyword-only parameter's default gives": (
        "import contextlib\n\n\ndef f(p, *, quiet=contextlib.suppress(PermissionError)):\n    with quiet:\n"
        "        return list(p.iterdir())\n    return []\n"
    ),
    "a suppress another function binds to a name it declares global": (
        "from contextlib import suppress\n\nQUIET = None\n\n\ndef setup():\n    global QUIET\n"
        "    QUIET = suppress(OSError)\n\n\ndef f(p):\n    with QUIET:\n        return p.stat()\n    return None\n"
    ),
}
# The listings, walks, and removals the policy refuses, each written as the module's imports may reach it.
PRESENCE_LISTINGS = {
    "a path's glob": "def f(p):\n    return list(p.glob('*'))\n",
    "a path's rglob": "def f(p):\n    return sorted(p.rglob('*.py'))\n",
    "glob.glob": "import glob\n\n\ndef f(p):\n    return glob.glob(p)\n",
    "glob.iglob by its name": "from glob import iglob\n\n\ndef f(p):\n    return list(iglob(p))\n",
    "glob through an alias": "import glob as g\n\n\ndef f(p):\n    return g.glob(p)\n",
    "os.walk with no onerror": "import os\n\n\ndef f(p):\n    return list(os.walk(p))\n",
    "os.walk given onerror None": "import os\n\n\ndef f(p):\n    return list(os.walk(p, onerror=None))\n",
    "os.walk given None by position": "import os\n\n\ndef f(p):\n    return list(os.walk(p, True, None))\n",
    "walk by its name": "from os import walk\n\n\ndef f(p):\n    return list(walk(p))\n",
    "os.walk given an unpacking": "import os\n\n\ndef f(p, k):\n    return list(os.walk(p, **k))\n",
    "os.fwalk with no onerror": "import os\n\n\ndef f(p):\n    return list(os.fwalk(p))\n",
    "a path's walk with no on_error": "def f(p):\n    return list(p.walk())\n",
    "a path's walk given on_error None": "def f(p):\n    return list(p.walk(on_error=None))\n",
    "a path's walk given None by position": "def f(p):\n    return list(p.walk(True, None))\n",
    "shutil.rmtree given ignore_errors": "import shutil\n\n\ndef f(p):\n    shutil.rmtree(p, ignore_errors=True)\n",
    "shutil.rmtree given it by position": "import shutil\n\n\ndef f(p):\n    shutil.rmtree(p, True)\n",
    "shutil.rmtree given a name for it": "import shutil\n\n\ndef f(p, q):\n    shutil.rmtree(p, ignore_errors=q)\n",
    "rmtree through an alias": "from shutil import rmtree as r\n\n\ndef f(p):\n    r(p, ignore_errors=True)\n",
    "remove_tree given ignore_errors": (
        "from tree_removal import remove_tree\n\n\ndef f(p):\n    remove_tree(p, ignore_errors=True)\n"
    ),
    "a TemporaryDirectory given ignore_cleanup_errors": (
        "import tempfile\n\n\ndef f():\n    return tempfile.TemporaryDirectory(ignore_cleanup_errors=True)\n"
    ),
    "filter given os.path.isfile": "import os\n\n\ndef f(ps):\n    return list(filter(os.path.isfile, ps))\n",
    "filter given Path.is_dir": (
        "from pathlib import Path\n\n\ndef f(ps):\n    return list(filter(Path.is_dir, ps))\n"
    ),
    "itertools.filterfalse given os.path.exists": (
        "import itertools\nimport os\n\n\ndef f(ps):\n    return list(itertools.filterfalse(os.path.exists, ps))\n"
    ),
    "shutil.rmtree given an onerror lambda that swallows the error": (
        "import shutil\n\n\ndef f(p):\n    shutil.rmtree(p, onerror=lambda *error: None)\n"
    ),
    "shutil.rmtree given an onexc lambda that swallows the error": (
        "import shutil\n\n\ndef f(p):\n    shutil.rmtree(p, onexc=lambda *error: None)\n"
    ),
    "shutil.rmtree given an onerror function that only logs": (
        "import shutil\n\n\ndef ignore(function, path, error):\n    print('left', path)\n\n\ndef f(p):\n"
        "    shutil.rmtree(p, False, ignore)\n"
    ),
    "shutil.rmtree given an onexc method that passes": (
        "import shutil\n\n\nclass Removal:\n    def ignore(self, function, path, error):\n        pass\n\n"
        "    def f(self, p):\n        shutil.rmtree(p, onexc=self.ignore)\n"
    ),
    "shutil.rmtree given print as its onexc": "import shutil\n\n\ndef f(p):\n    shutil.rmtree(p, onexc=print)\n",
    "shutil.rmtree given a logger's warning as its onerror": (
        "import logging\nimport shutil\n\nlogger = logging.getLogger()\n\n\ndef f(p):\n"
        "    shutil.rmtree(p, onerror=logger.warning)\n"
    ),
    "os.walk given an onerror lambda that swallows the error": (
        "import os\n\n\ndef f(p):\n    return list(os.walk(p, onerror=lambda error: None))\n"
    ),
    "a path's walk given an on_error lambda that swallows the error": (
        "def f(p):\n    return list(p.walk(on_error=lambda error: None))\n"
    ),
    **{
        f"an emptiness check after {test} by {listing}": (
            f"import os\n\n\ndef f(p):\n    if {test} and any({listing}):\n        raise OSError(p)\n"
        )
        for test in ("p.exists()", "p.is_dir()", "os.path.isdir(p)")
        for listing in ("p.iterdir()", "os.scandir(p)", "os.listdir(p)")
    },
}
# The forms whose False goes straight to a refusal of its own, which names a path of another kind, or for a path's
# predicate one it cannot stat, as missing: each predicate, and each file_presence test given other_is_absent=True, its
# answer followed through `not`, `and`, `or`, a comparison with a constant, `bool`, and a name bound to it, and each
# refusal raised, returned, recorded, or printed.
PRESENCE_REFUSAL_SHAPES = {
    "if not P: raise": "def f(p):\n    if not {call}:\n        raise OSError(f'{{p}} is missing')\n    return 1\n",
    "if not P or Q: raise": "def f(p, q):\n    if q or not {call}:\n        raise ValueError(p)\n    return 1\n",
    "if not (Q and P): raise": "def f(p, q):\n    if not (q and {call}):\n        raise ValueError(p)\n    return 1\n",
    "if not P: message, raise": (
        "def f(p):\n    if not {call}:\n        message = f'{{p}} not found'\n        raise LookupError(message)\n"
        "    return 1\n"
    ),
    "if P: ... else: raise": (
        "def f(p):\n    if {call}:\n        x = 1\n    else:\n        raise OSError(p)\n    return x\n"
    ),
    "if Q and P: ... else: raise": (
        "def f(p, q):\n    if q and {call}:\n        return 1\n    else:\n        raise OSError(p)\n"
    ),
    "if not P and Q: raise": "def f(p, q):\n    if not {call} and q:\n        raise OSError(p)\n    return 1\n",
    "if P or Q: ... else: raise": (
        "def f(p, q):\n    if {call} or q:\n        return 1\n    else:\n        raise OSError(p)\n"
    ),
    "if P == False: raise": "def f(p):\n    if {call} == False:\n        raise OSError(p)\n    return 1\n",
    "if P is False: raise": "def f(p):\n    if {call} is False:\n        raise OSError(p)\n    return 1\n",
    "if P is not True: raise": "def f(p):\n    if {call} is not True:\n        raise OSError(p)\n    return 1\n",
    "if not bool(P): raise": "def f(p):\n    if not bool({call}):\n        raise OSError(p)\n    return 1\n",
    "a name bound to P, then if not: raise": (
        "def f(p):\n    there = {call}\n    if not there:\n        raise OSError(p)\n    return 1\n"
    ),
    "a name bound to P compared with False": (
        "def f(p):\n    there = {call}\n    if there == False:\n        raise OSError(p)\n    return 1\n"
    ),
    "if not P: return a message": (
        "def f(p):\n    if not {call}:\n        return f'{{p}} is missing'\n    return None\n"
    ),
    "if not P: record a message": (
        "def f(ps, problems):\n    for p in ps:\n        if not {call}:\n"
        "            problems.append(f'{{p}} is missing')\n            continue\n        print(p)\n"
    ),
    "if not P: record a message by a call of its own": (
        "def f(self, p):\n    if not {call}:\n        self.not_read(p, 'the file it names is not found')\n"
        "        return\n    return 1\n"
    ),
    "if not P: print a message": (
        "def f(p):\n    if not {call}:\n        print('the file is missing')\n        return 1\n    return 0\n"
    ),
    "if not P: return a tuple holding a message": (
        "def f(p):\n    if not {call}:\n        return None, 'not found here'\n    return p, None\n"
    ),
    "if not P: extend a list with a message": (
        "def f(p, problems):\n    if not {call}:\n        problems.extend([f'{{p}} is missing'])\n    return problems\n"
    ),
    "if not P: add a message by an augmented assignment": (
        "def f(p):\n    problems = []\n    if not {call}:\n        problems += [f'{{p}} is missing']\n"
        "    return problems\n"
    ),
    "if not P: store a message as an item": (
        "def f(p, problems):\n    if not {call}:\n        problems[p] = 'the folder is missing'\n    return problems\n"
    ),
    "if not P: return a list holding a message": (
        "def f(p):\n    if not {call}:\n        return [f'{{p}} is missing']\n    return []\n"
    ),
    "if not P: yield a message": (
        "def f(ps):\n    for p in ps:\n        if not {call}:\n            yield f'{{p}} is missing'\n"
    ),
    "assert P with a message": "def f(p):\n    assert {call}, f'{{p}} is missing'\n    return 1\n",
    "if not P: an assigned yield of a message": (
        "def f(ps):\n    for p in ps:\n        if not {call}:\n            sent = yield f'{{p}} is missing'\n"
    ),
    "if not P: an annotated assignment of a yielded message": (
        "def f(ps):\n    for p in ps:\n        if not {call}:\n            sent: object = yield f'{{p}} is missing'\n"
    ),
    "if not P: await a call given a message": (
        "async def f(p, report):\n    if not {call}:\n        await report(f'{{p}} is missing')\n    return 1\n"
    ),
    "match P: case 0: raise": (
        "def f(p):\n    match {call}:\n        case 0:\n            raise OSError(f'{{p}} is missing')\n    return 1\n"
    ),
    "match P: case 1: ... case _: raise": (
        "def f(p):\n    match {call}:\n        case 1:\n            return 1\n        case _:\n"
        "            raise OSError(f'{{p}} is missing')\n"
    ),
    "match (P, Q): case (False, *_): raise": (
        "def f(p, q):\n    match ({call}, q):\n        case (False, *_):\n            raise OSError(p)\n    return 1\n"
    ),
    "match (P, Q): case (True, *_): ... case _: raise": (
        "def f(p, q):\n    match ({call}, q):\n        case (True, *rest):\n            return 1\n        case _:\n"
        "            raise OSError(f'{{p}} is missing')\n"
    ),
    "match (Q, R, P): case [*_, False]: raise": (
        "def f(p, q, r):\n    match (q, r, {call}):\n        case [*_, False]:\n            raise OSError(p)\n"
        "    return 1\n"
    ),
    "match (P,): case (False,): raise": (
        "def f(p):\n    match ({call},):\n        case (False,):\n            raise OSError(p)\n    return 1\n"
    ),
    "if not P: an augmented assignment of an await of a call given a message": (
        "async def f(p, report):\n    total = 0\n    if not {call}:\n"
        "        total += await report(f'{{p}} is missing')\n    return total\n"
    ),
    "if not P: an annotated assignment of an await of a call given a message": (
        "async def f(p, report):\n    if not {call}:\n        done: object = await report(f'{{p}} is missing')\n"
        "    return 1\n"
    ),
    "match (P, Q): case (False, _) as V: raise": (
        "def f(p, q):\n    match ({call}, q):\n        case (False, _) as pair:\n            raise OSError(p)\n"
        "    return 1\n"
    ),
    "if not P: an assigned await of a call given a message": (
        "async def f(p, report):\n    if not {call}:\n        done = await report(f'{{p}} is missing')\n    return 1\n"
    ),
    "match P: case bool(False): raise": (
        "def f(p):\n    match {call}:\n        case bool(False):\n            raise OSError(p)\n    return 1\n"
    ),
    "match P: case True: ... case bool(): raise": (
        "def f(p):\n    match {call}:\n        case True:\n            return 1\n        case bool():\n"
        "            raise OSError(f'{{p}} is missing')\n    return 0\n"
    ),
    "match (P, Q): case (False, _): raise": (
        "def f(p, q):\n    match ({call}, q):\n        case (False, _):\n            raise OSError(p)\n    return 1\n"
    ),
    "match P, Q: case [False, V]: record a message": (
        "def f(p, q, problems):\n    match {call}, q:\n        case [False, 'file']:\n"
        "            problems.append(f'{{p}} is missing')\n    return problems\n"
    ),
    "match (P, Q): case (True, _): ... case _: raise": (
        "def f(p, q):\n    match ({call}, q):\n        case (True, _):\n            return 1\n        case _:\n"
        "            raise OSError(f'{{p}} is missing')\n"
    ),
    "match [Q, P]: case [_, True]: return, then raise": (
        "def f(p, q):\n    match [q, {call}]:\n        case [_, True]:\n            return p\n"
        "    raise OSError(f'{{p}} is missing')\n"
    ),
    "while not P: raise": (
        "def f(p):\n    while not {call}:\n        raise OSError(f'{{p}} is missing')\n    return 1\n"
    ),
    "while P: ... else: raise": (
        "def f(p, q):\n    while {call}:\n        if q:\n            break\n    else:\n        raise OSError(p)\n"
        "    return 1\n"
    ),
    "match P: case False: raise": (
        "def f(p):\n    match {call}:\n        case False:\n            raise OSError(p)\n    return 1\n"
    ),
    "match P: case None | False: return a message": (
        "def f(p):\n    match {call}:\n        case None | False:\n            return f'{{p}} is missing'\n"
        "    return None\n"
    ),
    "match P: case True: ... case _: record a message": (
        "def f(p, problems):\n    match {call}:\n        case True:\n            return 1\n        case _:\n"
        "            problems.append(f'{{p}} is missing')\n    return 0\n"
    ),
    "while not P: return a message": (
        "def f(p):\n    while not {call}:\n        return f'{{p}} is missing'\n    return None\n"
    ),
    "while not P: record a message, break": (
        "def f(p, problems):\n    while not {call}:\n        problems.append(f'{{p}} is missing')\n        break\n"
        "    return problems\n"
    ),
    "while P: ... else: return a message": (
        "def f(p, q):\n    while {call}:\n        if q:\n            break\n    else:\n"
        "        return f'{{p}} is missing'\n    return None\n"
    ),
    "match not P: case True: raise": (
        "def f(p):\n    match not {call}:\n        case True:\n            raise OSError(p)\n    return 1\n"
    ),
    "match P: case False if Q: raise": (
        "def f(p, q):\n    match {call}:\n        case False if q:\n            raise OSError(p)\n    return 1\n"
    ),
    "match P: case True: return, then raise": (
        "def f(p):\n    match {call}:\n        case True:\n            return 1\n"
        "    raise OSError(f'{{p}} is missing')\n"
    ),
    "if not P: return a message in a conditional expression's arm": (
        "def f(p, q):\n    if not {call}:\n        return f'{{p}} is missing' if q else 'gone from here'\n"
        "    return None\n"
    ),
    "if not P: record a conditional expression": (
        "def f(p, q, problems):\n    if not {call}:\n        problems.append(f'{{p}} is missing' if q else p)\n"
        "    return problems\n"
    ),
    "if not P: return Q or a message": (
        "def f(p, q):\n    if not {call}:\n        return q or f'{{p}} is missing'\n    return None\n"
    ),
    "if not P: extend by a generator of messages": (
        "def f(p, problems):\n    if not {call}:\n        problems.extend(f'{{x}} is missing' for x in [p])\n"
        "    return problems\n"
    ),
    "if not P: record a message nested in lists": (
        "def f(p, problems):\n    if not {call}:\n        problems.append([[p, 'the file is missing']])\n"
        "    return problems\n"
    ),
    "if not P: return a message nested in dictionaries": (
        "def f(p):\n    if not {call}:\n        return {{'error': {{'why': 'the file is missing'}}}}\n    return None\n"
    ),
    "if not P: return a method of a message": (
        "def f(p):\n    if not {call}:\n        return f'{{p}} is missing'.strip()\n    return None\n"
    ),
    "if not P: return a tuple holding an f-string message": (
        "def f(p):\n    if not {call}:\n        return None, f'{{p}} is missing'\n    return p, None\n"
    ),
    "if not P: record a set holding a message": (
        "def f(p, problems):\n    if not {call}:\n        problems.update({{f'{{p}} is missing'}})\n"
        "    return problems\n"
    ),
    "if not P: record a dictionary whose value is a message": (
        "def f(p, problems):\n    if not {call}:\n        problems.update({{p: 'the file is missing'}})\n"
        "    return problems\n"
    ),
    "match X: case V if not P: raise": (
        "def f(p, x):\n    match x:\n        case 'file' if not {call}:\n            raise OSError(p)\n    return 1\n"
    ),
    "match X: case V if not P: record a message": (
        "def f(p, x, problems):\n    match x:\n        case 'file' if not {call}:\n"
        "            problems.append(f'{{p}} is missing')\n    return problems\n"
    ),
    "match P: case False as V: raise": (
        "def f(p):\n    match {call}:\n        case False as v:\n            raise OSError(p)\n    return 1\n"
    ),
    "match P: case False | None as V: raise": (
        "def f(p):\n    match {call}:\n        case False | None as v:\n            raise OSError(p)\n    return 1\n"
    ),
    "a method of a message when not P": (
        "def f(p):\n    return 'the file is missing '.strip() if not {call} else None\n"
    ),
    "Q or a message when not P": "def f(p, q):\n    return (q or 'the file is missing') if not {call} else None\n",
    "a nested message for each path not P keeps": (
        "def f(ps):\n    return [[p, 'the file is missing'] for p in ps if not {call}]\n"
    ),
    "a dictionary of messages for each path not P keeps": (
        "def f(ps):\n    return {{p: 'the file is missing' for p in ps if not {call}}}\n"
    ),
    "match P: case True: return, then return a list holding a message": (
        "def f(p):\n    match {call}:\n        case True:\n            return p\n    return ['the file is missing']\n"
    ),
    "if not P: return a dictionary keyed by a message": (
        "def f(p):\n    if not {call}:\n        return {{'the file is missing': p}}\n    return None\n"
    ),
    "if not P: return a comprehension keyed by messages": (
        "def f(p, ps):\n    if not {call}:\n        return {{f'{{x}} is missing': x for x in ps}}\n    return None\n"
    ),
    "if not P: return a subscript of messages": (
        "def f(p, i):\n    if not {call}:\n        return ['the file is missing', 'gone'][i]\n    return None\n"
    ),
    "if not P: return a join of messages": (
        "def f(p, ps):\n    if not {call}:\n        return ', '.join(f'{{x}} is missing' for x in ps)\n"
        "    return None\n"
    ),
    "if not P: return a starred message": (
        "def f(p):\n    if not {call}:\n        return [*['the file is missing']]\n    return None\n"
    ),
    "if not P: return a message an assignment expression binds": (
        "def f(p):\n    if not {call}:\n        return (why := f'{{p}} is missing')\n    return None\n"
    ),
    "if not P: return a dictionary comprehension of messages": (
        "def f(p):\n    if not {call}:\n        return {{x: f'{{x}} is missing' for x in [p]}}\n    return None\n"
    ),
    "if not P: return a set comprehension of messages": (
        "def f(p):\n    if not {call}:\n        return {{f'{{x}} is missing' for x in [p]}}\n    return None\n"
    ),
    "if not P: yield from messages": (
        "def f(ps):\n    for p in ps:\n        if not {call}:\n            yield from [f'{{p}} is missing']\n"
    ),
    # A yield of a message nested in another expression sends it out as a bare yield does.
    "if not P: x = await (yield message)": (
        "async def f(p):\n    if not {call}:\n        x = await (yield f'{{p}} is missing')\n"
    ),
    "if not P: await (yield message)": (
        "async def f(p):\n    if not {call}:\n        await (yield f'{{p}} is missing')\n"
    ),
    "if not P: (sent := (yield message))": (
        "def f(p):\n    if not {call}:\n        (sent := (yield f'{{p}} is missing'))\n"
    ),
    "if not P: print((yield message))": "def f(p):\n    if not {call}:\n        print((yield f'{{p}} is missing'))\n",
    "if not P: return (yield message)": "def f(p):\n    if not {call}:\n        return (yield f'{{p}} is missing')\n",
    # A call given a message records it, its value assigned, returned, or awaited.
    "if not P: done = report(message)": (
        "def f(p, report):\n    if not {call}:\n        done = report(f'{{p}} is missing')\n    return 1\n"
    ),
    "if not P: total += report(message)": (
        "def f(p, report):\n    total = 0\n    if not {call}:\n        total += report(f'{{p}} is missing')\n"
        "    return total\n"
    ),
    "if not P: return await report(message)": (
        "async def f(p, report):\n    if not {call}:\n        return await report(f'{{p}} is missing')\n    return 1\n"
    ),
    "if not P: return report(message)": (
        "def f(p, report):\n    if not {call}:\n        return report(f'{{p}} is missing')\n    return 1\n"
    ),
    # A pattern of zero spelled signed, or as a class pattern of int or of bool reached through builtins.
    "match P: case +0: raise": (
        "def f(p):\n    match {call}:\n        case +0:\n            raise OSError(f'{{p}} is missing')\n    return 1\n"
    ),
    "match P: case -0: raise": (
        "def f(p):\n    match {call}:\n        case -0:\n            raise OSError(f'{{p}} is missing')\n    return 1\n"
    ),
    "match P: case int(0): raise": (
        "def f(p):\n    match {call}:\n        case int(0):\n            raise OSError(p)\n    return 1\n"
    ),
    "match P: case builtins.bool(False): raise": (
        "def f(p):\n    match {call}:\n        case builtins.bool(False):\n            raise OSError(p)\n    return 1\n"
    ),
    "match P: case int(1): ... case _: raise": (
        "def f(p):\n    match {call}:\n        case int(1):\n            return 1\n        case _:\n"
        "            raise OSError(p)\n"
    ),
    # A subject's tuple nested in it, spelled by a name bound to it, or written without parentheses.
    "match ((P, Q), R): case ((False, _), _): raise": (
        "def f(p, q, r):\n    match (({call}, q), r):\n        case ((False, _), _):\n            raise OSError(p)\n"
        "    return 1\n"
    ),
    "match (R, [Q, P]): case (_, [_, True]): ... case _: raise": (
        "def f(p, q, r):\n    match (r, [q, {call}]):\n        case (_, [_, True]):\n            return 1\n"
        "        case _:\n            raise OSError(p)\n"
    ),
    "pair = (P, Q); match pair: case (False, _): raise": (
        "def f(p, q):\n    pair = ({call}, q)\n    match pair:\n        case (False, _):\n"
        "            raise OSError(p)\n    return 1\n"
    ),
    "match P,: case (False,): raise": (
        "def f(p):\n    match {call},:\n        case (False,):\n            raise OSError(p)\n    return 1\n"
    ),
    "a message when not P": "def f(p):\n    return '' if {call} else ', which no longer exists'\n",
    "a message for each path not P keeps": "def f(ps):\n    return [f'{{p}} is missing' for p in ps if not {call}]\n",
}
# The forms that search for a path a presence test finds absent and raise when one is found, or that return what the
# test finds and raise otherwise: each refusal names a path of another kind, or for a path's predicate one it cannot
# stat, as missing.
PRESENCE_SEARCH_REFUSAL_SHAPES = {
    "a next of a search, then raise": (
        "def f(ps):\n    missing = next((p for p in ps if not {call}), None)\n    if missing is not None:\n"
        "        raise OSError(f'{{missing}} does not exist')\n    return 1\n"
    ),
    "a search bound by an assignment expression": (
        "def f(ps):\n    if (missing := next((p for p in ps if not {call}), None)) is not None:\n"
        "        raise OSError(missing)\n    return 1\n"
    ),
    "an inline next of a search": (
        "def f(ps):\n    if next((p for p in ps if not {call}), None):\n        raise OSError(ps)\n    return 1\n"
    ),
    "a list of what a search keeps, then raise": (
        "def f(ps):\n    missing = [p for p in ps if not {call}]\n    if missing:\n        raise OSError(missing)\n"
        "    return 1\n"
    ),
    "a list a filter keeps by not P and Q, then raise": (
        "def f(ps, q):\n    missing = [p for p in ps if not {call} and p not in q]\n    if missing:\n"
        "        raise OSError(missing)\n    return 1\n"
    ),
    "a next of a search by Q and not P, then raise": (
        "def f(ps, q):\n    if next((p for p in ps if p not in q and not {call}), None) is not None:\n"
        "        raise OSError(ps)\n    return 1\n"
    ),
    "any of Q and a negated test": (
        "def f(ps, q):\n    if any(q and not {call} for p in ps):\n        raise OSError(ps)\n    return 1\n"
    ),
    "if P: raise, then raise": (
        "def f(p):\n    if {call}:\n        raise ValueError(f'{{p}} has no marker')\n"
        "    raise OSError(f'{{p}} has no folder')\n"
    ),
    "any of a list of a negated test": (
        "def f(ps):\n    if any([not {call} for p in ps]):\n        raise OSError(ps)\n    return 1\n"
    ),
    "any of a set of a negated test": (
        "def f(ps):\n    if any({{not {call} for p in ps}}):\n        raise OSError(ps)\n    return 1\n"
    ),
    "any of a list a filter keeps": (
        "def f(ps):\n    if any([p for p in ps if not {call}]):\n        raise OSError(ps)\n    return 1\n"
    ),
    "not all of a list of a test": (
        "def f(ps):\n    if not all([{call} for p in ps]):\n        raise OSError(ps)\n    return 1\n"
    ),
    "all of a set of a test, else raise": (
        "def f(ps):\n    if all({{{call} for p in ps}}):\n        return 1\n    else:\n        raise OSError(ps)\n"
    ),
    "any of a name bound to a list of a negated test": (
        "def f(ps):\n    gone = [not {call} for p in ps]\n    if any(gone):\n        raise OSError(ps)\n    return 1\n"
    ),
    "not all of a name bound to a generator of a test": (
        "def f(ps):\n    there = ({call} for p in ps)\n    if not all(there):\n        raise OSError(ps)\n"
        "    return 1\n"
    ),
    "next of a name bound to a generator a filter keeps": (
        "def f(ps):\n    gone = (p for p in ps if not {call})\n    if next(gone, None) is not None:\n"
        "        raise OSError(ps)\n    return 1\n"
    ),
    "any of a negated test": (
        "def f(ps, q):\n    if q or any(not {call} for p in ps):\n        raise OSError(ps)\n    return 1\n"
    ),
    "not all of a test": "def f(ps):\n    if not all({call} for p in ps):\n        raise OSError(ps)\n    return 1\n",
    "all of a test, else raise": (
        "def f(ps):\n    if all({call} for p in ps):\n        return 1\n    else:\n        raise OSError(ps)\n"
    ),
    "a search found None, else raise": (
        "def f(ps):\n    missing = next((p for p in ps if not {call}), None)\n    if missing is None:\n"
        "        return 1\n    else:\n        raise OSError(missing)\n"
    ),
    "if P: return, then raise": (
        "def f(p, q):\n    if {call}:\n        return p\n    message = f'{{p}} is missing'\n"
        "    raise OSError(message)\n"
    ),
    "if P: return, then a lookup and raise": (
        "def f(p, q):\n    if {call}:\n        return p\n    try:\n        hint = q()\n    except ValueError:\n"
        "        raise OSError(p) from None\n    raise OSError(f'{{p}}: {{hint}}')\n"
    ),
    "if P: return, then another place, then raise": (
        "def f(p, q):\n    if {call}:\n        return p\n    if q:\n        return q\n    raise OSError(p)\n"
    ),
    "if P: return, then a returned message": (
        "def f(p):\n    if {call}:\n        return p\n    return f'{{p}} is missing'\n"
    ),
    "a loop of if P: return, then raise": (
        "def f(ps):\n    for p in ps:\n        if {call}:\n            return p\n"
        "    raise OSError(f'{{ps}} are missing')\n"
    ),
    "a loop of if P: continue before a raise": (
        "def f(ps):\n    for p in ps:\n        if {call}:\n            continue\n"
        "        raise OSError(f'{{p}} is missing')\n"
    ),
    "a loop that binds the path not P finds before a break, then raise": (
        "def f(ps):\n    missing = None\n    for p in ps:\n        if not {call}:\n            missing = p\n"
        "            break\n    if missing:\n        raise OSError(f'{{missing}} is missing')\n    return 1\n"
    ),
    "a loop that appends each path not P finds, then raise": (
        "def f(ps):\n    missing = []\n    for p in ps:\n        if not {call}:\n            missing.append(p)\n"
        "    if missing:\n        raise OSError(missing)\n    return 1\n"
    ),
    "a search's length above zero, then raise": (
        "def f(ps):\n    missing = [p for p in ps if not {call}]\n    if len(missing) > 0:\n"
        "        raise OSError(missing)\n    return 1\n"
    ),
    "a search's length at least one, then raise": (
        "def f(ps):\n    missing = [p for p in ps if not {call}]\n    if len(missing) >= 1:\n"
        "        raise OSError(missing)\n    return 1\n"
    ),
    "a search compared with an empty list, then raise": (
        "def f(ps):\n    missing = [p for p in ps if not {call}]\n    if missing != []:\n"
        "        raise OSError(missing)\n"
        "    return 1\n"
    ),
    "a search equal to an empty list, else raise": (
        "def f(ps):\n    missing = {{p for p in ps if not {call}}}\n    if missing == set():\n        return 1\n"
        "    else:\n        raise OSError(missing)\n"
    ),
    "a search with no paths, compared from the left": (
        "def f(ps):\n    missing = [p for p in ps if not {call}]\n    if 0 < len(missing):\n"
        "        raise OSError(missing)\n"
        "    return 1\n"
    ),
    "any of a list call over a comprehension": (
        "def f(ps):\n    if any(list(not {call} for p in ps)):\n        raise OSError(ps)\n    return 1\n"
    ),
    "any of a dict comprehension": (
        "def f(ps):\n    if any({{p: 1 for p in ps if not {call}}}):\n        raise OSError(ps)\n    return 1\n"
    ),
    "a sorted search": (
        "def f(ps):\n    missing = sorted(p for p in ps if not {call})\n    if missing:\n"
        "        raise OSError(missing)\n"
        "    return 1\n"
    ),
    "next of a filter of a lambda": (
        "def f(ps):\n    if next(filter(lambda p: not {call}, ps), None) is not None:\n        raise OSError(ps)\n"
        "    return 1\n"
    ),
    "a search bound to a name also bound otherwise": (
        "def f(ps, q):\n    missing = next((p for p in ps if not {call}), None)\n    if q:\n        missing = q\n"
        "    if missing is not None:\n        raise OSError(missing)\n    return 1\n"
    ),
    "a name bound to a comprehension and to something else": (
        "def f(ps, q):\n    gone = [not {call} for p in ps]\n    if q:\n        gone = q\n    if any(gone):\n"
        "        raise OSError(ps)\n    return 1\n"
    ),
}
PRESENCE_ABSENT_OTHERS = {
    "file_presence.is_present": "file_presence.is_present(p, other_is_absent=True)",
    "file_presence.is_directory": "file_presence.is_directory(p, other_is_absent=True)",
    "an imported is_directory": "is_directory(p, other_is_absent=True)",
    "other_is_absent given a name": "file_presence.is_present(p, other_is_absent=flag)",
    "other_is_absent given through an unpacking": "file_presence.is_present(p, **{'other_is_absent': flag})",
    "a reader's present": "reader.present(p, other_is_absent=True)",
    "a reader's folder": "self.reader.folder(p, other_is_absent=True)",
    "atomic_file.present_when_replaced": "atomic_file.present_when_replaced(p, other_is_absent=True)",
    "an imported present_when_replaced": "present_when_replaced(p, other_is_absent=True)",
}
# The imports and names each refusal shape is read with.
PRESENCE_REFUSAL_HEADER = (
    "import atomic_file\nimport builtins\nimport os\nimport file_presence\n"
    "from atomic_file import present_when_replaced\nfrom file_presence import is_directory\n\nflag = True\n\n\n"
)
PRESENCE_REFUSED = {
    **{
        f"{shape} by {predicate}": _presence_form(shape, call, "None")
        for shape in PRESENCE_SHAPES
        for predicate, call in PRESENCE_PREDICATE_CALLS.items()
    },
    **PRESENCE_PREDICATE_USES,
    **{
        f"{shape} by {predicate}": (PRESENCE_REFUSAL_HEADER + PRESENCE_REFUSAL_SHAPES[shape].format(call=call))
        for shape in PRESENCE_REFUSAL_SHAPES
        for predicate, call in {**PRESENCE_PREDICATE_CALLS, **PRESENCE_ABSENT_OTHERS}.items()
    },
    **{
        f"{shape} by {predicate}": (PRESENCE_REFUSAL_HEADER + PRESENCE_SEARCH_REFUSAL_SHAPES[shape].format(call=call))
        for shape in PRESENCE_SEARCH_REFUSAL_SHAPES
        for predicate, call in {**PRESENCE_PREDICATE_CALLS, **PRESENCE_ABSENT_OTHERS}.items()
    },
    **{
        f"a return of {empty or 'nothing'}": _presence_form("if not P: return E", "p.is_file()", empty)
        for empty in PRESENCE_EMPTIES
    },
    **{
        f"a return of only empty values, {empty}": _presence_form("if not P: return E", "p.is_file()", empty)
        for empty in PRESENCE_EMPTIES_OF_EMPTIES
    },
    "os.path through an alias": _presence_form("V if P else E", "osp.isdir(p)", "[]"),
    "an imported isfile": _presence_form("V if P else E", "isfile(p)", "[]"),
    **{
        f"a continue over {listing}": (
            f"import os\n\n\ndef f(p):\n    for e in {listing}:\n        if not e.is_file():\n            continue\n"
            "        print(e)\n"
        )
        for listing in ("p.iterdir()", "reversed(list(os.scandir(p)))", "os.listdir(p)")
    },
    **PRESENCE_LISTINGS,
    **PRESENCE_HANDLED,
}
PRESENCE_PASSED = {
    # A type parameter binds its name in the function's scope, so the suppress the module binds to it is not this one.
    "a type parameter that shadows a suppress the module binds": (
        "import contextlib\n\nquiet = contextlib.suppress(OSError)\n\n\ndef f[quiet](p):\n    with quiet:\n"
        "        return p.stat()\n    return None\n"
    ),
    "a variadic type parameter that shadows a suppress the module binds": (
        "import contextlib\n\nquiet = contextlib.suppress(OSError)\n\n\ndef f[*quiet](p):\n    with quiet:\n"
        "        return p.stat()\n    return None\n"
    ),
    "a parameter specification that shadows a suppress the module binds": (
        "import contextlib\n\nquiet = contextlib.suppress(OSError)\n\n\ndef f[**quiet](p):\n    with quiet:\n"
        "        return p.stat()\n    return None\n"
    ),
    # A stated limit of the presence policy: a parameter's default is read in its own function's scope, where Python
    # evaluates it in the scope around, so this suppress leads back to its own name and is not read as one.
    "a suppress given as a parameter's default of its own name": (
        "import contextlib\n\n\ndef f(p):\n    quiet = contextlib.suppress(OSError)\n\n"
        "    def g(quiet=quiet):\n        with quiet:\n            return p.stat()\n\n    return g\n"
    ),
    # The file_presence forms, which let a failed stat or listing through.
    "file_presence": (
        "import file_presence\n\n\ndef f(p):\n    return p.read_text() if file_presence.is_present(p) else None\n"
    ),
    "file_presence in a filter": (
        "import file_presence\n\n\ndef f(p):\n"
        "    return [e for e in p.iterdir() if file_presence.is_present(e, other_is_absent=True)]\n"
    ),
    "file_presence.matching": "import file_presence\n\n\ndef f(p):\n    return file_presence.matching(p, '**/*.py')\n",
    "an emptiness check after file_presence": (
        "import file_presence\n\n\ndef f(p):\n    if file_presence.is_directory(p) and any(p.iterdir()):\n"
        "        raise OSError(p)\n"
    ),
    "os.walk given an onerror": "import os\n\n\ndef f(p, fail):\n    return list(os.walk(p, onerror=fail))\n",
    "os.walk given one by position": "import os\n\n\ndef f(p, fail):\n    return list(os.walk(p, True, fail))\n",
    "shutil.rmtree": "import shutil\n\n\ndef f(p):\n    shutil.rmtree(p)\n",
    "shutil.rmtree given ignore_errors False": (
        "import shutil\n\n\ndef f(p):\n    shutil.rmtree(p, ignore_errors=False)\n"
    ),
    "shutil.rmtree given an onexc function that raises": (
        "import shutil\n\n\ndef fail(function, path, error):\n    raise error\n\n\ndef f(p):\n"
        "    shutil.rmtree(p, onexc=fail)\n"
    ),
    "a TemporaryDirectory": "import tempfile\n\n\ndef f():\n    return tempfile.TemporaryDirectory()\n",
    "filter given None": "def f(ps):\n    return list(filter(None, ps))\n",
    # A test whose False leads to a value or more work is no refusal, and an `if` whose True branch does the work and
    # that has no else goes on to the code after it, which meets the same path. A bare raise passes on the error being
    # handled, and a file_presence test that lets something of another kind through, or a refusal through
    # file_presence.require or refusal_reason, names each cause.
    "a bare raise": (
        "import file_presence\n\n\ndef f(p):\n    try:\n        p.write_text('')\n    except OSError:\n"
        "        if not file_presence.is_present(p, other_is_absent=True):\n            raise\n    return 1\n"
    ),
    "a refusal on a file_presence test that lets another kind through": (
        "import file_presence\n\n\ndef f(p):\n    if not file_presence.is_present(p):\n        raise OSError(p)\n"
        "    return 1\n"
    ),
    "a raise on a test's True": (
        "import file_presence\n\n\ndef f(p):\n    if file_presence.is_present(p, other_is_absent=True):\n"
        "        raise OSError(p)\n    return 1\n"
    ),
    "a raise on an or holding no test": "def f(p, q, r):\n    if q or not r:\n        raise OSError(p)\n    return 1\n",
    "a refusal on other_is_absent=False": (
        "import file_presence\n\n\ndef f(p):\n    if not file_presence.is_directory(p, other_is_absent=False):\n"
        "        raise OSError(p)\n    return 1\n"
    ),
    "a refusal on refusal_reason": (
        "import file_presence\n\n\ndef f(p):\n    if (reason := file_presence.refusal_reason(p)) is not None:\n"
        "        raise OSError(f'{p} {reason}')\n    return 1\n"
    ),
    "file_presence.require": (
        "import file_presence\n\n\ndef f(p):\n    file_presence.require(p, OSError, 'missing', str(p))\n    return 1\n"
    ),
    "a value": (
        "import file_presence\n\n\ndef f(p):\n"
        "    return p.read_text() if file_presence.is_present(p, other_is_absent=True) else 'default'\n"
    ),
    "a value named after the path": (
        "import file_presence\n\n\ndef f(p):\n"
        "    return p.name if file_presence.is_present(p, other_is_absent=True) else f'{p}.json'\n"
    ),
    "more work": (
        "import file_presence\n\n\ndef f(p):\n    if not file_presence.is_directory(p, other_is_absent=True):\n"
        "        p.mkdir()\n        return None\n    return 1\n"
    ),
    "if P: return, then more work": (
        "import file_presence\n\n\ndef f(p):\n    if file_presence.is_directory(p, other_is_absent=True):\n"
        "        return p\n    p.mkdir()\n    return p\n"
    ),
    "an if P: return V, then a value": (
        "import file_presence\n\n\ndef f(p):\n    if file_presence.is_present(p, other_is_absent=True):\n"
        "        return p.read_text()\n    return 'default'\n"
    ),
    "an answer stored": (
        "import file_presence\n\n\ndef f(p):\n"
        "    return {'exists': file_presence.is_directory(p, other_is_absent=True)}\n"
    ),
    "an answer handed to a call": (
        "import file_presence\n\n\ndef f(p, report):\n    report(file_presence.is_present(p, other_is_absent=True))\n"
    ),
    # A refusal whose test also needs something at the path names another kind there, never nothing.
    "a refusal after a reader's occupied rules out nothing there": (
        "def f(reader, p):\n    if reader.occupied(p) and not reader.folder(p, other_is_absent=True):\n"
        "        raise OSError(f'{p} is not a folder')\n    return 1\n"
    ),
    "a refusal after a reader's there rules out nothing there": (
        "def f(reader, p):\n    if reader.there(p) and not reader.present(p, other_is_absent=True):\n"
        "        raise OSError(f'{p} is not a file')\n    return 1\n"
    ),
    # A handler around a reader's read that lets the error through, or reports the path, reads no path as nothing there.
    "an OSError handler that re-raises around a reader's text": (
        "def f(reader, p):\n    try:\n        return reader.text(p)\n    except OSError:\n        raise\n"
    ),
    "an OSError handler that reports the path around a reader's listing": (
        "def f(reader, p):\n    try:\n        return reader.listing(p)\n    except OSError as error:\n"
        "        raise ValueError(f'{p} cannot be listed: {error}') from error\n"
    ),
    # A handler around a reader's judging method, or its search, that lets the error through reads no path as
    # nothing there.
    **{
        f"an OSError handler that re-raises around a reader's {method}": (
            f"{_READER_IMPORT}def f(reader: TreeReader, p, keep):\n    try:\n        return {called}\n"
            "    except OSError:\n        raise\n"
        )
        for method, called in (
            ("is_link", "reader.is_link(p)"),
            ("opens_as", "reader.opens_as(p, 'a')"),
            ("link_text", "reader.link_text(p)"),
            ("matches", "reader.matches(p, 'a')"),
            ("replaced_file", "reader.replaced_file(p)"),
            ("judged", "reader.judged(p)"),
            ("climb", "list(reader.climb(p))"),
            ("search", "reader.search(p, keep)"),
        )
    },
    "an OSError handler that reports the path around a reader's search": (
        f"{_READER_IMPORT}def f(reader: TreeReader, p, keep):\n    try:\n        return reader.search(p, keep)\n"
        "    except OSError as error:\n        raise ValueError(f'{p} cannot be searched: {error}') from error\n"
    ),
    # A matches on a receiver the module binds to no TreeReader is another class's, a function's result included.
    **{
        f"a broad handler around matches on {receiver}": (
            f"{before}def f(rule, text):\n    try:\n        return {called}.matches(text)\n    except Exception:\n"
            "        return None\n"
        )
        for receiver, before, called in (
            ("a name bound to no TreeReader", "", "rule"),
            ("a call of a function annotated as another class", "def made(p) -> Rule:\n    ...\n\n\n", "made(text)"),
        )
    },
    # A stated limit of _TreeReaders: only a function defined at the module's top level and called by its own name is
    # read as returning a TreeReader, and no repository code writes another.
    **{
        f"an OSError handler around {method} on a call of {maker}, a stated limit": (
            f"{_READER_IMPORT}{before}def f(self, p, keep):\n{inside}    try:\n"
            f"        return {called}.{method}(p, keep)\n    except OSError:\n        return []\n"
        )
        for method in ("search", "matches")
        for maker, before, inside, called in (
            (
                "a method annotated as returning a TreeReader",
                "class Finder:\n    def made(self, p) -> TreeReader:\n        return TreeReader(p)\n\n\n",
                "",
                "self.made(p)",
            ),
            (
                "a nested function annotated as returning a TreeReader",
                "",
                "    def made(p) -> TreeReader:\n        return TreeReader(p)\n\n",
                "made(p)",
            ),
            (
                "a function a module-level if defines as returning a TreeReader",
                "if True:\n\n    def made(p) -> TreeReader:\n        return TreeReader(p)\n\n\n",
                "",
                "made(p)",
            ),
        )
    },
    # A search on a receiver the module binds to no TreeReader is a pattern's, or one the policy does not read.
    **{
        f"a broad handler around {receiver}'s search": (
            f"import re\n\nPATTERN = re.compile('a')\n\n\ndef f(text, reader):\n    try:\n"
            f"        return {called}.search(text)\n    except Exception:\n        return None\n"
        )
        for receiver, called in (
            ("a compiled pattern", "PATTERN"),
            ("a pattern compiled in place", "re.compile('a')"),
            ("re", "re"),
            ("a name bound to no TreeReader", "reader"),
        )
    },
    # A handler around present_when_replaced that lets the error through, or reports the path, reads no path as nothing
    # there, and a refusal on its False without other_is_absent names nothing of another kind as missing.
    "an OSError handler that re-raises around present_when_replaced": (
        "import atomic_file\n\n\ndef f(p):\n    try:\n        return atomic_file.present_when_replaced(p)\n"
        "    except OSError:\n        raise\n"
    ),
    "an OSError handler that reports the path around present_when_replaced": (
        "from atomic_file import present_when_replaced\n\n\ndef f(p):\n    try:\n"
        "        return present_when_replaced(p)\n    except OSError as error:\n"
        "        raise ValueError(f'{p} cannot be examined: {error}') from error\n"
    ),
    "a refusal on present_when_replaced, its other kinds not absent": (
        "import atomic_file\n\n\ndef f(p):\n    if not atomic_file.present_when_replaced(p):\n"
        "        raise OSError(p)\n    return 1\n"
    ),
    # A reader's missing_reason and require name each cause, as file_presence.refusal_reason and require do.
    "an OSError handler around a reader's missing_reason": (
        "def f(reader, p):\n    try:\n        return reader.missing_reason(p)\n    except OSError:\n"
        "        return None\n"
    ),
    "a refusal on a reader's present, its other kinds not absent": (
        "def f(reader, p):\n    if not reader.present(p):\n        raise OSError(p)\n    return 1\n"
    ),
    "a refusal after is_occupied rules out nothing there": (
        "import file_presence\n\n\ndef f(p):\n"
        "    if file_presence.is_occupied(p) and not file_presence.is_directory(p, other_is_absent=True):\n"
        "        raise OSError(f'{p} is not a folder')\n    return 1\n"
    ),
    "a refusal on a name bound to is_there and not P": (
        "import file_presence\n\n\ndef f(p):\n"
        "    taken = file_presence.is_there(p) and not file_presence.is_directory(p, other_is_absent=True)\n"
        "    if taken:\n        raise OSError(f'{p} is not a folder')\n    return 1\n"
    ),
    "an else after is_occupied rules out nothing there": (
        "import file_presence\n\n\ndef f(p):\n"
        "    empty = not file_presence.is_occupied(p) or file_presence.is_directory(p, other_is_absent=True)\n"
        "    if not empty:\n        raise OSError(f'{p} is not a folder')\n    return 1\n"
    ),
    # A search for paths a test finds present that refuses when it finds none, or more than one, names no path as
    # missing: every candidate may be of another kind, and the refusal says none was found. A raise on finding none
    # absent, or one present, words nothing of another kind as missing either.
    "a raise when a search finds none absent": (
        "import file_presence\n\n\ndef f(ps):\n"
        "    missing = next((p for p in ps if not file_presence.is_present(p, other_is_absent=True)), None)\n"
        "    if missing is None:\n        raise OSError(ps)\n    return missing\n"
    ),
    "a raise when any is present": (
        "import file_presence\n\n\ndef f(ps):\n"
        "    if any(file_presence.is_present(p, other_is_absent=True) for p in ps):\n        raise OSError(ps)\n"
        "    return 1\n"
    ),
    "if P: raise, then a value": (
        "import file_presence\n\n\ndef f(p):\n    if file_presence.is_present(p, other_is_absent=True):\n"
        "        raise OSError(p)\n    return 1\n"
    ),
    "a list a filter keeps by P and Q, then raise": (
        "import file_presence\n\n\ndef f(ps, q):\n"
        "    found = [p for p in ps if file_presence.is_present(p, other_is_absent=True) and p in q]\n"
        "    if found:\n        raise OSError(found)\n    return 1\n"
    ),
    "a refusal of a search that found nothing": (
        "import file_presence\n\n\ndef f(ps):\n"
        "    found = [p for p in ps if file_presence.is_present(p, other_is_absent=True)]\n    if not found:\n"
        "        raise OSError('no file was found')\n    return found\n"
    ),
    "a refusal of a search that found more than one": (
        "import file_presence\n\n\ndef f(ps):\n"
        "    found = [p for p in ps if file_presence.is_present(p, other_is_absent=True)]\n    if len(found) > 1:\n"
        "        raise OSError('more than one file was found')\n    return found\n"
    ),
    "a refusal of a name whose guarded binding found nothing": (
        "import file_presence\n\n\ndef f(ps):\n    found = None\n    for p in ps:\n"
        "        if file_presence.is_present(p, other_is_absent=True):\n            found = p\n            break\n"
        "    if found is None:\n        raise OSError('no file was found')\n    return found\n"
    ),
    "a refusal of a membership a guarded binding adds to": (
        "import file_presence\n\n\ndef f(ps, name):\n    seen = set()\n    for p in ps:\n"
        "        if file_presence.is_present(p, other_is_absent=True):\n            seen.add(p.name)\n"
        "    if name not in seen:\n        raise OSError(f'{name} was not found')\n    return 1\n"
    ),
    "a message on a test's True": (
        "import file_presence\n\n\ndef f(ps, lines):\n    for p in ps:\n"
        "        if file_presence.is_directory(p, other_is_absent=True):\n"
        "            lines.append(f'AVAILABLE {p.name} here')\n    return lines\n"
    ),
    # A handler that takes only "not found", lets the error through, or answers with a value, or records the case by a
    # call before its empty answer, is no answer of nothing for a path it cannot stat.
    "a FileNotFoundError handler": (
        "def f(p):\n    try:\n        return p.stat()\n    except FileNotFoundError:\n        return None\n"
    ),
    "an OSError handler that raises": (
        "def f(p):\n    try:\n        return p.stat()\n    except OSError as error:\n"
        "        raise RuntimeError(p) from error\n"
    ),
    "an OSError handler that answers with a reason": (
        "def f(p):\n    try:\n        return p.stat()\n    except OSError as error:\n        return str(error)\n"
    ),
    "a handler that binds a reason its function returns": (
        "def f(p):\n    try:\n        st = p.stat()\n    except OSError as error:\n        st = str(error)\n"
        "    return st\n"
    ),
    "a handler that logs and raises": (
        "def f(p):\n    try:\n        return p.stat()\n    except OSError:\n        print('failed', p)\n        raise\n"
    ),
    "a pass handler that goes on to more work": (
        "def f(p):\n    try:\n        p.stat()\n    except OSError:\n        pass\n    p.mkdir()\n    return 1\n"
    ),
    "a handler that binds an empty value its function does not return": (
        "def f(p):\n    try:\n        st = p.stat()\n    except OSError:\n        st = None\n    return 1\n"
    ),
    "a handler that records the case by a call before its empty answer": (
        "def f(p, record):\n    try:\n        return p.read_text()\n    except OSError as error:\n"
        "        noted = record(error)\n        return None\n"
    ),
    "a handler that returns a name bound to a value before the try": (
        "def f(p, compute):\n    result = compute()\n    try:\n        result = list(p.iterdir())\n"
        "    except OSError:\n        return result\n    return result\n"
    ),
    "a handler of a name bound to a tuple without OSError": (
        "ERRORS = (ValueError, KeyError)\n\n\ndef f(p):\n    try:\n        return p.stat()\n    except ERRORS:\n"
        "        return None\n"
    ),
    "a read in the items before a suppress of OSError": (
        "import contextlib\n\n\ndef f(p):\n    with open(p) as h, contextlib.suppress(OSError):\n"
        "        return h.read()\n"
    ),
    "a handler that binds a name its function reads, then continues": (
        "import os\n\n\ndef f(ps):\n    failed = False\n    for p in ps:\n        try:\n            os.stat(p)\n"
        "        except OSError:\n            failed = True\n            continue\n        print(p)\n"
        "    return failed\n"
    ),
    "a handler that binds a name a nested function reads, then breaks": (
        "import os\n\n\ndef f(ps):\n    for p in ps:\n        try:\n            os.stat(p)\n        except OSError:\n"
        "            failed = p\n            break\n\n    def g():\n        return failed\n\n    return g\n"
    ),
    "a handler that binds a name at module level, then continues": (
        "import os\n\nfor p in []:\n    try:\n        os.stat(p)\n    except OSError:\n        failed = True\n"
        "        continue\n"
    ),
    # A string inside another call's arguments is that call's value, and one stored under a literal key a field's.
    "a path built from words on a test's False": (
        "import file_presence\nfrom pathlib import Path\n\n\ndef f(p):\n"
        "    if not file_presence.is_present(p, other_is_absent=True):\n        return Path('Program Files')\n"
        "    return p\n"
    ),
    "a field set from words on a test's False": (
        "import file_presence\n\n\ndef f(p, cfg):\n    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        cfg['title'] = 'Untitled document'\n    return cfg\n"
    ),
    "a tuple of values on a test's False": (
        "import file_presence\n\n\ndef f(p):\n    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        return None, p.name\n    return p, None\n"
    ),
    "a set of values recorded on a test's False": (
        "import file_presence\n\n\ndef f(p, seen):\n    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        seen.update({p.name})\n    return seen\n"
    ),
    "a dictionary of values recorded on a test's False": (
        "import file_presence\n\n\ndef f(p, seen):\n    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        seen.update({p: p.name})\n    return seen\n"
    ),
    "a match whose cases do not all leave, then a raise": (
        "import file_presence\n\n\ndef f(p):\n    match file_presence.is_present(p, other_is_absent=True):\n"
        "        case True:\n            x = 1\n    raise OSError(f'{p} is missing')\n"
    ),
    "a match whose False case leaves, then a raise on True": (
        "import file_presence\n\n\ndef f(p):\n    match file_presence.is_present(p, other_is_absent=True):\n"
        "        case False:\n            return None\n    raise OSError(f'{p} is in the way')\n"
    ),
    "a starred value on a test's False": (
        "import file_presence\n\n\ndef f(p, ps, i):\n    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        return [*[p.name]]\n    return None\n"
    ),
    "a value an assignment expression binds on a test's False": (
        "import file_presence\n\n\ndef f(p, ps, i):\n    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        return (name := p.name)\n    return None\n"
    ),
    "a dictionary comprehension of values on a test's False": (
        "import file_presence\n\n\ndef f(p, ps, i):\n    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        return {x: x.name for x in ps}\n    return None\n"
    ),
    "a set comprehension of values on a test's False": (
        "import file_presence\n\n\ndef f(p, ps, i):\n    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        return {x.name for x in ps}\n    return None\n"
    ),
    "a subscript of values on a test's False": (
        "import file_presence\n\n\ndef f(p, ps, i):\n    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        return [p.name, p.stem][i]\n    return None\n"
    ),
    "a join of values on a test's False": (
        "import file_presence\n\n\ndef f(p, ps, i):\n    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        return ', '.join(x.name for x in ps)\n    return None\n"
    ),
    "os.path.join of words on a test's False": (
        "import os\nimport file_presence\n\n\ndef f(p, ps, i):\n"
        "    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        return os.path.join('Program Files', p.name)\n    return None\n"
    ),
    "a dictionary keyed by values on a test's False": (
        "import file_presence\n\n\ndef f(p, ps, i):\n    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        return {p.name: p}\n    return None\n"
    ),
    "a yield from values on a test's False": (
        "import file_presence\n\n\ndef f(ps):\n    for p in ps:\n"
        "        if not file_presence.is_present(p, other_is_absent=True):\n            yield from [p.name]\n"
    ),
    "a match guard that needs P's True": (
        "import file_presence\n\n\ndef f(p, x):\n    match x:\n"
        "        case 'file' if file_presence.is_present(p, other_is_absent=True):\n"
        "            raise OSError(f'{p} is in the way')\n    return 1\n"
    ),
    "a match capturing True that raises": (
        "import file_presence\n\n\ndef f(p):\n    match file_presence.is_present(p, other_is_absent=True):\n"
        "        case True as v:\n            raise OSError(f'{p} is in the way')\n    return 1\n"
    ),
    "an assert given a message of one word": (
        "import file_presence\n\n\ndef f(p):\n    assert file_presence.is_present(p, other_is_absent=True), p\n"
        "    return 1\n"
    ),
    "an awaited call given values on a test's False": (
        "import file_presence\n\n\nasync def f(p, report):\n"
        "    if not file_presence.is_present(p, other_is_absent=True):\n        await report(p.name)\n    return 1\n"
    ),
    "an assigned yield of a value on a test's False": (
        "import file_presence\n\n\ndef f(ps):\n    for p in ps:\n"
        "        if not file_presence.is_present(p, other_is_absent=True):\n            sent = yield p.name\n"
    ),
    "a match whose refusing case takes bool(True)": (
        "import file_presence\n\n\ndef f(p):\n    match file_presence.is_present(p, other_is_absent=True):\n"
        "        case bool(True):\n            raise OSError(f'{p} is in the way')\n    return 1\n"
    ),
    "a match whose refusing case of True | False takes either truth": (
        "import file_presence\n\n\ndef f(p):\n    match file_presence.is_present(p, other_is_absent=True):\n"
        "        case True | False:\n            raise OSError(f'{p} was examined')\n    return 1\n"
    ),
    "a match whose refusing case of None | True takes either truth": (
        "import file_presence\n\n\ndef f(p):\n    match file_presence.is_present(p, other_is_absent=True):\n"
        "        case None | True:\n            raise OSError(f'{p} was examined')\n    return 1\n"
    ),
    "a match whose case of anything comes after True | False": (
        "import file_presence\n\n\ndef f(p):\n    match file_presence.is_present(p, other_is_absent=True):\n"
        "        case True | False:\n            return 1\n        case _:\n"
        "            raise OSError(f'{p} is missing')\n"
    ),
    "a match whose case of anything comes after True | None": (
        "import file_presence\n\n\ndef f(p):\n    match file_presence.is_present(p, other_is_absent=True):\n"
        "        case True | None:\n            return 1\n        case _:\n"
        "            raise OSError(f'{p} is missing')\n"
    ),
    "a match on a tuple whose refusing case takes P's True": (
        "import file_presence\n\n\ndef f(p, q):\n    match (file_presence.is_present(p, other_is_absent=True), q):\n"
        "        case (True, _):\n            raise OSError(f'{p} is in the way')\n    return 1\n"
    ),
    "a match on a tuple whose case of anything follows a case that takes no one truth of P": (
        "import file_presence\n\n\ndef f(p, q):\n    match (file_presence.is_present(p, other_is_absent=True), q):\n"
        "        case (True, 'file'):\n            return 1\n        case _:\n"
        "            raise OSError(f'{p} is not the file')\n"
    ),
    "a match whose refusing case is an empty string, which no answer equals": (
        "import file_presence\n\n\ndef f(p):\n    match file_presence.is_present(p, other_is_absent=True):\n"
        "        case '':\n            raise OSError(f'{p} is missing')\n    return 1\n"
    ),
    "a match whose case of anything follows an empty string": (
        "import file_presence\n\n\ndef f(p):\n    match file_presence.is_present(p, other_is_absent=True):\n"
        "        case b'':\n            return 1\n        case _:\n            raise OSError(f'{p} was examined')\n"
    ),
    "a match whose refusing case takes 1": (
        "import file_presence\n\n\ndef f(p):\n    match file_presence.is_present(p, other_is_absent=True):\n"
        "        case 1:\n            raise OSError(f'{p} is in the way')\n    return 1\n"
    ),
    "a match on a tuple whose starred pattern holds more items than the tuple": (
        "import file_presence\n\n\ndef f(p, q):\n    match (file_presence.is_present(p, other_is_absent=True), q):\n"
        "        case (False, _, *_, _):\n            raise OSError(f'{p} is missing')\n    return 1\n"
    ),
    "a match on a one-item tuple whose bare False case never matches": (
        "import file_presence\n\n\ndef f(p):\n    match (file_presence.is_present(p, other_is_absent=True),):\n"
        "        case False:\n            raise OSError(f'{p} is missing')\n    return 1\n"
    ),
    "a suppress a class body binds, which its method does not read": (
        "import contextlib\n\n\nclass A:\n    quiet = contextlib.suppress(OSError)\n\n    def f(self, p):\n"
        "        with quiet:\n            return p.stat()\n        return None\n"
    ),
    "names bound to each other, neither a suppress": (
        "import contextlib\n\n\ndef f(p, q):\n    a = q\n    b = a\n    a = b\n    with a:\n"
        "        return p.stat()\n    return None\n"
    ),
    "a suppress of OSError an ExitStack enters after the stat": (
        "import contextlib\n\n\ndef f(p):\n    with contextlib.ExitStack() as stack:\n        st = p.stat()\n"
        "        stack.enter_context(contextlib.suppress(OSError))\n        return st\n"
    ),
    "a suppress of FileNotFoundError an ExitStack enters": (
        "import contextlib\n\n\ndef f(p):\n    with contextlib.ExitStack() as stack:\n"
        "        stack.enter_context(contextlib.suppress(FileNotFoundError))\n        return p.stat()\n"
    ),
    "a suppress an ExitStack no with holds enters": (
        "import contextlib\n\n\ndef f(p):\n    stack = contextlib.ExitStack()\n"
        "    stack.enter_context(contextlib.suppress(OSError))\n    st = p.stat()\n    stack.close()\n    return st\n"
    ),
    "a name bound to a suppress of FileNotFoundError": (
        "import contextlib\n\n\ndef f(p):\n    quiet = contextlib.suppress(FileNotFoundError)\n    with quiet:\n"
        "        return p.stat()\n    return None\n"
    ),
    "an assert with no message": (
        "import file_presence\n\n\ndef f(p):\n    assert file_presence.is_present(p, other_is_absent=True)\n"
        "    return 1\n"
    ),
    "a while not P that waits": (
        "import file_presence\nimport time\n\n\ndef f(p):\n"
        "    while not file_presence.is_present(p, other_is_absent=True):\n        time.sleep(1)\n    return 1\n"
    ),
    "a while P that raises": (
        "import file_presence\n\n\ndef f(p):\n    while file_presence.is_present(p, other_is_absent=True):\n"
        "        raise OSError(f'{p} is still there')\n    return 1\n"
    ),
    "a match whose refusing case takes True": (
        "import file_presence\n\n\ndef f(p):\n    match file_presence.is_present(p, other_is_absent=True):\n"
        "        case True:\n            raise OSError(f'{p} is in the way')\n        case _:\n            return 1\n"
    ),
    "a match whose case of anything comes before True": (
        "import file_presence\n\n\ndef f(p, q):\n    match file_presence.is_present(p, other_is_absent=True):\n"
        "        case _ if q:\n            return 1\n        case True:\n            return 2\n"
        "        case False:\n            return 0\n    return 3\n"
    ),
    "a yield of one word on a test's False": (
        "import file_presence\n\n\ndef f(ps):\n    for p in ps:\n"
        "        if not file_presence.is_present(p, other_is_absent=True):\n            yield p.name\n"
    ),
    "suppress of FileNotFoundError around a stat": (
        "import contextlib\n\n\ndef f(p):\n    with contextlib.suppress(FileNotFoundError):\n"
        "        return p.stat()\n    return None\n"
    ),
    "an if P: return E at the function's end": (
        "import file_presence\n\n\ndef f(p):\n    if file_presence.is_present(p, other_is_absent=True):\n"
        "        return None\n"
    ),
    # A method that is no presence test, and a walk that is a module's function or a class's own method, never a
    # path's.
    "another method": "def f(p):\n    return p.read_text() if p.is_absolute() else None\n",
    "another method called by operator.methodcaller": (
        "import operator\n\n\ndef f(p):\n    return operator.methodcaller('read_text', 'utf-8')(p)\n"
    ),
    "ast.walk": "import ast\n\n\ndef f(tree):\n    return list(ast.walk(tree))\n",
    "a class's own walk": "class Walker:\n    def f(self, tree):\n        return list(self.walk(tree))\n",
    "a path's walk given an on_error": "def f(p, fail):\n    return list(p.walk(on_error=fail))\n",
    # Each stated limit, which no reading of a module's syntax tree settles; each passes.
    "limit: a predicate looked up by a name computed at run time": (
        "def f(p, name):\n    return 1 if getattr(p, name)() else 2\n"
    ),
    "limit: an answer returned by a function the refusal calls": (
        "import file_presence\n\n\ndef present(p):\n    return file_presence.is_present(p, other_is_absent=True)\n\n\n"
        "def f(p):\n    if not present(p):\n        raise OSError(f'{p} is missing')\n    return 1\n"
    ),
    "limit: a collection one function keeps by an answer, which its caller refuses on": (
        "import file_presence\n\n\ndef files(folder):\n"
        "    return {p.name: p for p in folder.iterdir() if file_presence.is_present(p, other_is_absent=True)}\n\n\n"
        "def f(folder):\n    if 'mutants.json' not in files(folder):\n"
        "        raise RuntimeError('the select job wrote no mutants.json')\n    return 1\n"
    ),
    "limit: an answer held in an attribute": (
        "import file_presence\n\n\nclass A:\n    def f(self, p):\n"
        "        self.there = file_presence.is_present(p, other_is_absent=True)\n        if not self.there:\n"
        "            raise OSError(f'{p} is missing')\n"
    ),
    "limit: a message built in a name before the branch that records it": (
        "import file_presence\n\n\ndef f(p, problems):\n    message = f'{p} is missing'\n"
        "    if not file_presence.is_present(p, other_is_absent=True):\n        problems.append(message)\n"
    ),
    "limit: a message of one word": (
        "import file_presence\n\n\ndef f(p, problems):\n"
        "    if not file_presence.is_present(p, other_is_absent=True):\n        problems.append('missing')\n"
    ),
    "limit: an error callback that calls anything": (
        "import shutil\n\n\ndef f(p, log):\n    shutil.rmtree(p, onerror=lambda *error: log(error))\n"
    ),
    "limit: a handler tuple bound inside its function": (
        "def f(p):\n    errors = (OSError,)\n    try:\n        return p.stat()\n    except errors:\n"
        "        return None\n"
    ),
    "limit: a returned name bound to an empty value inside the try": (
        "def f(p):\n    try:\n        result = []\n        result = list(p.iterdir())\n    except OSError:\n"
        "        return result\n    return result\n"
    ),
    "limit: a message nested in another call's arguments": (
        "import file_presence\n\n\ndef f(p, problems, Problem):\n"
        "    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        problems.append(Problem(p, 'the file is missing'))\n    return problems\n"
    ),
    "limit: a message stored under a literal key": (
        "import file_presence\n\n\ndef f(p, report):\n    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        report['error'] = 'the file is missing'\n    return report\n"
    ),
    "limit: a suppress held in an attribute": (
        "import contextlib\n\n\nclass A:\n    def __init__(self):\n"
        "        self.quiet = contextlib.suppress(OSError)\n\n    def f(self, p):\n        with self.quiet:\n"
        "            return p.stat()\n        return None\n"
    ),
    "limit: a suppress a function returns": (
        "import contextlib\n\n\ndef quiet():\n    return contextlib.suppress(OSError)\n\n\ndef f(p):\n"
        "    with quiet():\n        return p.stat()\n    return None\n"
    ),
    "limit: a suppress entered on an ExitStack a with in another scope holds": (
        "import contextlib\n\n\ndef f(stack, p):\n    stack.enter_context(contextlib.suppress(OSError))\n"
        "    return p.stat()\n"
    ),
    "limit: a case None, read as taking every false answer, before a case of anything": (
        "import file_presence\n\n\ndef f(p):\n    match file_presence.is_present(p, other_is_absent=True):\n"
        "        case None:\n            return 1\n        case _:\n            raise OSError(f'{p} is missing')\n"
    ),
    "limit: a match on a tuple holding a starred item": (
        "import file_presence\n\n\ndef f(p, qs):\n"
        "    match (file_presence.is_present(p, other_is_absent=True), *qs):\n        case (False, *_):\n"
        "            raise OSError(f'{p} is missing')\n    return 1\n"
    ),
    "limit: an | of sequence patterns": (
        "import file_presence\n\n\ndef f(p, q):\n    match (file_presence.is_present(p, other_is_absent=True), q):\n"
        "        case (False, 'a') | (False, 'b'):\n            raise OSError(f'{p} is missing')\n    return 1\n"
    ),
    "limit: a link test, which the link-test policy holds": "def f(p):\n    return p.is_symlink()\n",
    "limit: a suppress a function imports from another module, which shadows the module's own": (
        "from contextlib import suppress\n\nQUIET = suppress(OSError)\n\n\ndef f(p):\n    from quiet import QUIET\n"
        "    with QUIET:\n        return p.stat()\n    return None\n"
    ),
    "limit: a suppress unpacked from anything but a literal tuple of the same length": (
        "from contextlib import suppress\n\n\ndef f(p):\n    quiet, *rest = suppress(OSError), None\n"
        "    with quiet:\n        return p.stat()\n    return None\n"
    ),
    "limit: a message given to a call that builds a value, assigned": (
        "import file_presence\n\n\ndef f(p):\n    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        text = str(f'{p} is missing')\n    return 1\n"
    ),
    "limit: a match on a name bound to a tuple more than once": (
        "import file_presence\n\n\ndef f(p, q):\n    pair = (file_presence.is_present(p, other_is_absent=True), q)\n"
        "    if q:\n        pair = (q, q)\n    match pair:\n        case (False, _):\n"
        "            raise OSError(f'{p} is missing')\n    return 1\n"
    ),
    "limit: a stat in a loop's else after the suppress an ExitStack enters": (
        "from contextlib import ExitStack, suppress\n\n\ndef f(p, qs):\n    with ExitStack() as stack:\n"
        "        for q in qs:\n            stack.enter_context(suppress(OSError))\n        else:\n"
        "            return p.stat()\n"
    ),
    "limit: a stat in a try's handler after the suppress an ExitStack enters": (
        "from contextlib import ExitStack, suppress\n\n\ndef f(p, q):\n    with ExitStack() as stack:\n"
        "        try:\n            stack.enter_context(suppress(OSError))\n            q()\n"
        "        except ValueError:\n            return p.stat()\n"
    ),
    "limit: a stat in a try's finally after the suppress an ExitStack enters": (
        "from contextlib import ExitStack, suppress\n\n\ndef f(p):\n    with ExitStack() as stack:\n"
        "        try:\n            stack.enter_context(suppress(OSError))\n        finally:\n"
        "            p.stat()\n"
    ),
    "limit: a suppress given to enter_context by keyword": (
        "from contextlib import ExitStack, suppress\n\n\ndef f(p):\n    with ExitStack() as stack:\n"
        "        stack.enter_context(cm=suppress(OSError))\n        return p.stat()\n"
    ),
    "limit: a suppress bound through nonlocal": (
        "from contextlib import suppress\n\n\ndef f(p):\n    quiet = None\n\n    def setup():\n"
        "        nonlocal quiet\n        quiet = suppress(OSError)\n\n    setup()\n    with quiet:\n"
        "        return p.stat()\n"
    ),
    "limit: a method named as a built-in, returned with a message": (
        "import file_presence\n\n\ndef f(p, parser):\n    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        return parser.exit(2, f'{p} is missing')\n    return 1\n"
    ),
    "limit: a built-in that records, assigned with a message": (
        "import file_presence\n\n\ndef f(p):\n    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        answer = input(f'{p} is missing; go on?')\n    return 1\n"
    ),
    "limit: a yield of a message in an if's test": (
        "import file_presence\n\n\ndef f(p):\n    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        if (yield f'{p} is missing'):\n            return\n"
    ),
    "limit: a yield of a message in an assert's test": (
        "import file_presence\n\n\ndef f(p):\n    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        assert (yield f'{p} is missing')\n"
    ),
    "limit: a module-level match on a name the module binds to a tuple": (
        "import file_presence\n\nPAIR = (file_presence.is_present('p', other_is_absent=True), 1)\nmatch PAIR:\n"
        "    case (False, _):\n        raise OSError('the file is missing')\n"
    ),
    # The forms beside each widened reading that still pass.
    "a path built from words, assigned on a test's False": (
        "import os\nimport file_presence\n\n\ndef f(p):\n"
        "    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        where = os.path.join('Program Files', p.name)\n    return 1\n"
    ),
    "a class given words, assigned on a test's False": (
        "import file_presence\n\n\ndef f(p, Label):\n"
        "    if not file_presence.is_present(p, other_is_absent=True):\n        label = Label('Program Files')\n"
        "    return 1\n"
    ),
    "a join of messages, assigned on a test's False": (
        "import file_presence\n\n\ndef f(p, ps):\n"
        "    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        text = ', '.join(f'{x} is missing' for x in ps)\n    return 1\n"
    ),
    "a call given values, assigned on a test's False": (
        "import file_presence\n\n\ndef f(p, report):\n"
        "    if not file_presence.is_present(p, other_is_absent=True):\n        done = report(p.name)\n    return 1\n"
    ),
    "a nested yield of one word on a test's False": (
        "import file_presence\n\n\ndef f(p):\n    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        print((yield p.name))\n"
    ),
    "a yield of a message in a lambda on a test's False": (
        "import file_presence\n\n\ndef f(p):\n    if not file_presence.is_present(p, other_is_absent=True):\n"
        "        later = lambda: (yield f'{p} is missing')\n        return later\n    return None\n"
    ),
    "a match whose refusing case takes -1, which no answer equals": (
        "import file_presence\n\n\ndef f(p):\n    match file_presence.is_present(p, other_is_absent=True):\n"
        "        case -1:\n            raise OSError(f'{p} is missing')\n    return 1\n"
    ),
    "a match whose refusing case takes int(1)": (
        "import file_presence\n\n\ndef f(p):\n    match file_presence.is_present(p, other_is_absent=True):\n"
        "        case int(1):\n            raise OSError(f'{p} is in the way')\n    return 1\n"
    ),
    "a match on a nested tuple whose refusing case takes another item": (
        "import file_presence\n\n\ndef f(p, q, r):\n"
        "    match ((file_presence.is_present(p, other_is_absent=True), q), r):\n        case ((_, 'x'), _):\n"
        "            raise OSError(f'{p} is not the file')\n    return 1\n"
    ),
    "a suppress an ExitStack no with holds enters through a name bound to it": (
        "from contextlib import ExitStack, suppress\n\n\ndef f(p):\n    with ExitStack() as stack:\n"
        "        other = ExitStack()\n        other.enter_context(suppress(OSError))\n        return p.stat()\n"
    ),
    "a suppress an ExitStack enters in a loop after a stat before the loop": (
        "from contextlib import ExitStack, suppress\n\n\ndef f(p, qs):\n    with ExitStack() as stack:\n"
        "        st = p.stat()\n        for q in qs:\n            stack.enter_context(suppress(OSError))\n"
        "        return st\n"
    ),
    "a parameter's default that suppresses FileNotFoundError": (
        "from contextlib import suppress\n\n\ndef f(p, quiet=suppress(FileNotFoundError)):\n    with quiet:\n"
        "        return p.stat()\n    return None\n"
    ),
    "a name declared global and bound to no suppress": (
        "import contextlib\n\nQUIET = None\n\n\ndef setup():\n    global QUIET\n"
        "    QUIET = contextlib.nullcontext()\n\n\ndef f(p):\n    with QUIET:\n        return p.stat()\n"
        "    return None\n"
    ),
}


@pytest.mark.parametrize(
    "test",
    ["file_presence.is_present", "atomic_file.present_when_replaced"],
    ids=["file_presence.is_present", "present_when_replaced, as the file_presence test it wraps"],
)
def test_presence_policy_names_the_test_a_refusal_turns_on_and_the_helper_that_names_each_cause(test: str) -> None:
    module = test.partition(".")[0]
    source = (
        f"import {module}\n\n\ndef f(p):\n    if not {test}(p, other_is_absent=True):\n"
        "        raise OSError(p)\n    return 1\n"
    )
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        path = root / "skills" / "alpha" / "scripts" / "alpha.py"
        path.parent.mkdir(parents=True)
        path.write_text(source, encoding="utf-8")
        found = python_checks.presence_problems(root, [path])
    assert found == [
        "skills/alpha/scripts/alpha.py:5 refuses on file_presence.is_present(other_is_absent=True)'s False, which it "
        "also answers for a path of another kind, so the refusal names it as missing; call ejryan89-skill-core's "
        "file_presence.refusal_reason, which names each cause, or state why in PRESENCE_ALLOWED"
    ], found


@pytest.mark.parametrize(
    ("text", "refused"),
    [
        *((text, True) for text in PRESENCE_REFUSED.values()),
        *((text, False) for text in PRESENCE_PASSED.values()),
    ],
    ids=[*PRESENCE_REFUSED, *PRESENCE_PASSED],
)
def test_presence_policy_refuses_each_empty_answer_form(text: str, refused: bool) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        path = root / "skills" / "alpha" / "scripts" / "alpha.py"
        path.parent.mkdir(parents=True)
        path.write_text(text, encoding="utf-8")
        found = python_checks.presence_problems(root, [path])
    assert bool(found) == refused, found


def reader_judging_methods() -> list[str]:
    """Each method of tree_reader.TreeReader that judges a path, itself or through another of its methods, and so raises
    TreeRefused for one it refuses."""
    source = (REPOSITORY_ROOT / "skills/ejryan89-skill-core/scripts/tree_reader.py").read_text(encoding="utf-8")
    reader = next(
        node for node in ast.parse(source).body if isinstance(node, ast.ClassDef) and node.name == "TreeReader"
    )
    reached = {
        method.name: {
            node.attr
            for node in ast.walk(method)
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self"
        }
        for method in reader.body
        if isinstance(method, ast.FunctionDef)
    }
    judging = {"judged"}
    while more := {name for name, names in reached.items() if names & judging} - judging:
        judging |= more
    return sorted(judging)


def test_presence_policy_reads_every_tree_reader_method_that_judges_a_path() -> None:
    methods = reader_judging_methods()
    assert {"judged", "contents", "link_text", "matches", "replaced_file", "text"} <= set(methods), methods
    passed = [
        method
        for method in methods
        if not list(
            python_checks._presence_answers(
                ast.parse(
                    f"def f(p):\n    try:\n        return TreeReader(p).{method}(p)\n    except OSError:\n"
                    "        return None\n"
                ),
                {"TreeReader": "tree_reader.TreeReader"},
            )
        )
    ]
    assert passed == [], passed


# A chain of names, each reading the one before, under a test the presence policy reads: each name bound two ways, as
# `a1 = a0` and `a1 = not a0`; each bound once and reading the one before twice, as `a1 = a0 and a0`; each bound two
# ways to a copy of the one before, as `a1 = list(a0)` and `a1 = sorted(a0)`, under an `any` that reads what it holds;
# and each a conditional expression whose arms both read the one before, around a with the handler reader asks whether
# it suppresses. A walk that followed each path through the names read the first name once per path, 2 to the power of
# the chain's length; read once per question for each truth, or for each scope, the reads grow with the chain.
PRESENCE_CHAIN_LINKS = 16
PRESENCE_CHAINS = {
    "each name bound two ways": (
        "    if c:\n        a{name} = a{before}\n    else:\n        a{name} = not a{before}\n",
        "    if a{last} and not file_presence.is_present(p, other_is_absent=True):\n        raise OSError(p)\n",
        1,
    ),
    "each name reading the one before twice": (
        "    a{name} = a{before} and a{before}\n",
        "    if a{last} and not file_presence.is_present(p, other_is_absent=True):\n        raise OSError(p)\n",
        1,
    ),
    "each name a copy of the one before, bound two ways": (
        "    if c:\n        a{name} = list(a{before})\n    else:\n        a{name} = sorted(a{before})\n",
        "    if any(a{last}):\n        raise OSError(p)\n",
        0,
    ),
    "each name a conditional expression of the one before": (
        "    a{name} = a{before} if c else a{before}\n",
        "    with a{last}:\n        return p.stat()\n",
        0,
    ),
}


@pytest.mark.parametrize(("link", "last", "refused"), PRESENCE_CHAINS.values(), ids=PRESENCE_CHAINS)
def test_presence_policy_reads_each_name_of_a_chain_once_per_question(link: str, last: str, refused: int) -> None:
    source = "import file_presence\n\n\ndef f(p, c, a0):\n"
    source += "".join(link.format(name=index, before=index - 1) for index in range(1, PRESENCE_CHAIN_LINKS + 1))
    source += last.format(last=PRESENCE_CHAIN_LINKS)
    reads = 0
    limit = 5 * PRESENCE_CHAIN_LINKS

    def counted(original: Callable[..., Any]) -> Callable[..., Any]:
        def read(*arguments: Any) -> Any:
            nonlocal reads
            reads += 1
            if reads > limit:
                raise AssertionError(f"the presence policy read the chain's names more than {limit} times")
            return original(*arguments)

        return read

    reader, handlers = python_checks._PresenceReader, python_checks._Handlers
    with (
        tempfile.TemporaryDirectory() as temporary,
        mock.patch.object(reader, "_name_polarities", counted(reader._name_polarities)),
        mock.patch.object(reader, "_there", counted(reader._there)),
        mock.patch.object(reader, "_items", counted(reader._items)),
        mock.patch.object(handlers, "suppress", counted(handlers.suppress)),
    ):
        root = Path(temporary)
        path = root / "skills" / "alpha" / "scripts" / "alpha.py"
        path.parent.mkdir(parents=True)
        path.write_text(source, encoding="utf-8")
        found = python_checks.presence_problems(root, [path])
    assert len(found) == refused, found


# A name that leads back to itself keeps the answer it had when each path stopped at a name it had read, where the
# reading cannot change on the way: what the name's own truth turns on, read again, adds nothing, whether it leads back
# through itself or another name. Three readings a path that stopped at a name it had read under another reading never
# made now turn on a test: a name bound to its own negation, as `found = not found`, in a loop or not, and a name that
# is the test of a conditional expression bound to it, as `found = c if found else c`, read at the other truth; and a
# name read for what it holds under its own reading for its truth, as `found = all(found)`, whose items are read.
PRESENCE_CYCLES = {
    "a name read again in its own binding, refusing on its False": (
        "    found = file_presence.is_present(p, other_is_absent=True)\n    while c:\n        found = found and c\n"
        "    if not found:\n        raise OSError(p)\n",
        True,
    ),
    "a name read again in its own binding, refusing on its truth": (
        "    found = file_presence.is_present(p, other_is_absent=True)\n    while c:\n        found = found and c\n"
        "    if found:\n        raise OSError(p)\n",
        False,
    ),
    "a name bound to itself, refusing on its False": (
        "    found = file_presence.is_present(p, other_is_absent=True)\n    while c:\n        found = found\n"
        "    if not found:\n        raise OSError(p)\n",
        True,
    ),
    "a name bound to itself, refusing on its truth": (
        "    found = file_presence.is_present(p, other_is_absent=True)\n    while c:\n        found = found\n"
        "    if found:\n        raise OSError(p)\n",
        False,
    ),
    "two names bound to each other, refusing on their False": (
        "    a = file_presence.is_present(p, other_is_absent=True)\n    while c:\n        b = a\n        a = b\n"
        "    if not a:\n        raise OSError(p)\n",
        True,
    ),
    "two names bound to each other, refusing on their truth": (
        "    a = file_presence.is_present(p, other_is_absent=True)\n    while c:\n        b = a\n        a = b\n"
        "    if a:\n        raise OSError(p)\n",
        False,
    ),
    "a name bound to its own negation in straight-line code, refusing on its truth": (
        "    found = file_presence.is_present(p, other_is_absent=True)\n    found = not found\n"
        "    if found:\n        raise OSError(p)\n",
        True,
    ),
    "a name the test of a conditional expression bound to it, refusing on its truth": (
        "    found = file_presence.is_present(p, other_is_absent=True)\n    found = c if found else c\n"
        "    if found:\n        raise OSError(p)\n",
        True,
    ),
    "a name bound to an all of its own items, refusing on its False": (
        "    found = [\n        file_presence.is_present(p, other_is_absent=True),\n"
        "        file_presence.is_present(p.parent, other_is_absent=True),\n    ]\n    found = all(found)\n"
        "    if not found:\n        raise OSError(p)\n",
        True,
    ),
    "a name bound through another to an all of its own items, refusing on its False": (
        "    found = [\n        file_presence.is_present(p, other_is_absent=True),\n"
        "        file_presence.is_present(p.parent, other_is_absent=True),\n    ]\n    ok = all(found)\n"
        "    found = ok\n    if not found:\n        raise OSError(p)\n",
        True,
    ),
    "a name bound to its own negation, refusing on its truth": (
        "    found = file_presence.is_present(p, other_is_absent=True)\n    while c:\n        found = not found\n"
        "    if found:\n        raise OSError(p)\n",
        True,
    ),
}


@pytest.mark.parametrize(("body", "refused"), PRESENCE_CYCLES.values(), ids=PRESENCE_CYCLES)
def test_presence_policy_answers_a_name_that_leads_back_to_itself(body: str, refused: bool) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        path = root / "skills" / "alpha" / "scripts" / "alpha.py"
        path.parent.mkdir(parents=True)
        path.write_text(f"import file_presence\n\n\ndef f(p, c):\n{body}", encoding="utf-8")
        found = python_checks.presence_problems(root, [path])
    assert bool(found) == refused, found


PRESENCE_SOURCE = """\
import os


def refused(p):
    return p.read_text() if p.is_file() else None


def made(p):
    p.mkdir()
    if not p.is_dir():
        return []
    return list(p.iterdir())


PRESENCE_ALLOWED = {"made": "the caller just made the folder", "stale": "a reason"}
"""


def test_presence_policy_sanctions_by_scope_and_leaves_file_presence_alone() -> None:
    alpha = "skills/alpha/scripts/alpha.py"
    found = run_claim_policy(
        python_checks.presence_problems,
        "PRESENCE_ALLOWED",
        PRESENCE_SOURCE,
        "skills/ejryan89-skill-core/scripts/file_presence.py",
    )
    assert found == [
        f"{alpha}:5 reads presence with is_file, which answers False for a path it cannot stat as for one that is not "
        "there; call ejryan89-skill-core's file_presence (is_present, is_directory, or is_there, whether what a "
        "reader meets is there; is_occupied, whether anything takes the place, a link to nothing included), which "
        "lets a failed stat through, or state why in PRESENCE_ALLOWED",
        f"{alpha}: PRESENCE_ALLOWED allows stale, which holds nothing it sanctions; remove the entry",
        "tools/broken.py: PRESENCE_ALLOWED must map each function, class, or assignment to its reason",
    ]


@contextlib.contextmanager
def _stat_failing(failing: Callable[[Path], bool]) -> Iterator[None]:
    """Patch Path.stat so it raises PermissionError for each path `failing` names and answers every other, and Path's
    presence predicates so they answer False for such a path, as they do from Python 3.14 on, so a reader left on a
    predicate reads it as absent rather than reaching another stat that raises."""
    real = Path.stat

    def answer(self: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if failing(self):
            raise PermissionError(13, "Access is denied", str(self))
        return real(self, follow_symlinks=follow_symlinks)

    def answering_false(real_predicate: Callable[..., bool]) -> Callable[..., bool]:
        def predicate(self: Path, *rest: Any, **options: Any) -> bool:
            return False if failing(self) else real_predicate(self, *rest, **options)

        return predicate

    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.object(Path, "stat", autospec=True, side_effect=answer))
        for name in ("exists", "is_file", "is_dir"):
            stack.enter_context(mock.patch.object(Path, name, answering_false(getattr(Path, name))))
        yield


def _validation_readers() -> dict[str, tuple[Callable[[Path], bool], Callable[[], object]]]:
    """Each validation reader converted to file_presence, the paths whose stat its row fails, and its call over this
    checkout."""
    import duplication
    import fsops_platform
    import markdown_links
    import shell_targets
    import skill_grants
    import skill_layout
    import skill_scripts
    import suite_discovery
    import validation_support
    import workflows
    from skill_menu import PLUGIN_MANIFEST

    from tools.plugin_build import README as PLUGIN_README

    root = REPOSITORY_ROOT
    owner = root / duplication._shared_facts()[0].owner
    asset = root / "skills" / sorted(json.loads((root / "source.json").read_text(encoding="utf-8"))["shared_assets"])[0]
    skill = next(path.parent.name for path in sorted((root / "skills").glob("*/SKILL.md")))

    def at(*paths: Path) -> Callable[[Path], bool]:
        return lambda path: path in paths

    sibling = root / "tests" / "validation" / "validation_support.py"

    def resolve_alone() -> object:
        # _module_file, which stats its candidate, is stubbed to hand the candidate on without a stat, so resolve's own
        # read is the one stat of it on every Python, however many a version's own calls make.
        def module_file(base: Path, parts: list[str]) -> Path | None:
            return sibling if base == sibling.parent and parts == [sibling.stem] else None

        with mock.patch.object(suite_discovery.RepositoryModules, "_module_file", staticmethod(module_file)):
            return suite_discovery.RepositoryModules(root).resolve(sibling.parent / "python_checks.py", sibling.stem)

    def guard(span: str) -> object:
        # The index of tests lists the checkout, so it is built over no files, leaving the guard's own read of its file.
        with mock.patch.object(markdown_links, "repository_files", return_value=[]):
            return markdown_links._guard_problem(root, markdown_links._TestIndex(root, []), "docs/lessons.md", span)

    def own_read_of_tests() -> object:
        # regression_suites lists tests/ too, so it is held empty to leave suite_python_modules' own read of it.
        with mock.patch.object(suite_discovery, "regression_suites", return_value=[]):
            return suite_discovery.suite_python_modules(root)

    def granted_script(path: Path) -> bool:
        return path.suffix == ".py" and path.is_relative_to(root / "tools")

    return {
        "duplication.shared_fact_owner_problems": (at(owner), lambda: duplication.shared_fact_owner_problems(root)),
        "duplication.skill_core_import_problems": (
            at(root / duplication.DEPLOYER_PACKAGE),
            lambda: duplication.skill_core_import_problems(root),
        ),
        "markdown_links._TestIndex.locations": (
            at(root / "tests" / "validation" / "test_python_checks.py"),
            lambda: markdown_links._TestIndex(root, []).locations("doc.md", "tests/validation/test_python_checks.py"),
        ),
        "skill_grants.root_option_problems": (
            granted_script,
            lambda: skill_grants.root_option_problems(root, sorted((root / ".claude" / "skills").glob("*/SKILL.md"))),
        ),
        "skill_layout.deploy_variable_problems": (
            at(asset),
            lambda: skill_layout.deploy_variable_problems(root, set(), set(), set()),
        ),
        "skill_layout.own_needs metadata": (
            at(root / "deploy-meta" / f"{skill}.json"),
            lambda: skill_layout.own_needs(root, skill),
        ),
        "skill_layout.own_needs scripts": (
            at(root / "skills" / skill / "scripts"),
            lambda: skill_layout.own_needs(root, skill),
        ),
        "skill_layout.runtime_page_problems": (
            at(root / "docs" / "codex-support.md"),
            lambda: skill_layout.runtime_page_problems(root),
        ),
        "skill_layout._sibling_path_files": (at(root / "deploy.py"), lambda: skill_layout._sibling_path_files(root)),
        "skill_layout.skill_tree_problems skills": (
            at(root / "skills"),
            lambda: skill_layout.skill_tree_problems(root),
        ),
        "skill_layout.skill_tree_problems source.json": (
            at(root / "source.json"),
            lambda: skill_layout.skill_tree_problems(root),
        ),
        "suite_discovery.suite_python_modules": (
            at(root / "conftest.py"),
            lambda: suite_discovery.suite_python_modules(root),
        ),
        "suite_discovery.RepositoryModules": (
            at(root / "pyproject.toml"),
            lambda: suite_discovery.RepositoryModules(root),
        ),
        "suite_discovery.recorded_shard_problems": (
            at(root / next(iter(suite_discovery.RECORDED_TEST_SECONDS))),
            lambda: suite_discovery.recorded_shard_problems(root),
        ),
        "suite_discovery.RepositoryModules._module_file": (
            at(root / "tests" / "validation" / "python_checks.py"),
            lambda: suite_discovery.RepositoryModules._module_file(root / "tests" / "validation", ["python_checks"]),
        ),
        "suite_discovery.git_isolation_problems": (
            at(root / "conftest.py"),
            lambda: suite_discovery.git_isolation_problems(root),
        ),
        "markdown_links._guard_problem skill step": (
            at(root / "skills" / skill / "SKILL.md"),
            lambda: guard(f"skills/{skill}/SKILL.md#a-step"),
        ),
        "markdown_links._guard_problem workflow": (
            at(root / ".github" / "workflows" / "deployable.yml"),
            lambda: guard(".github/workflows/deployable.yml"),
        ),
        "markdown_links.lessons_ledger_problems": (
            at(root / "docs" / "lessons.md"),
            lambda: markdown_links.lessons_ledger_problems(root),
        ),
        "suite_discovery.pool_shared_state_problems": (
            at(*suite_discovery.policy_module_files(root)[:1]),
            lambda: suite_discovery.pool_shared_state_problems(root),
        ),
        "fsops_platform._platform_scanned_files": (
            at(root / "tools" / "worktrees.py"),
            lambda: fsops_platform._platform_scanned_files(root),
        ),
        "python_checks.imports_a_sibling": (
            # python_checks imports call_tables, beside it, before any other sibling.
            at(root / "tests" / "validation" / "call_tables.py"),
            lambda: python_checks.imports_a_sibling(
                root / "tests" / "validation" / "python_checks.py",
                ast.parse((root / "tests" / "validation" / "python_checks.py").read_text(encoding="utf-8")),
            ),
        ),
        "python_checks.strict_area_problems": (
            at(root / "deployer"),
            lambda: python_checks.strict_area_problems(root),
        ),
        "skill_scripts.console_entry_points": (
            at(root / "deploy.py"),
            lambda: skill_scripts.console_entry_points(root),
        ),
        "shell_targets.shell_script_targets": (
            at(root / "skills" / skill / "SKILL.md"),
            lambda: shell_targets.shell_script_targets(root),
        ),
        "skill_layout.skill_tree_problems per skill folder": (
            at(root / "skills" / skill),
            lambda: skill_layout.skill_tree_problems(root),
        ),
        "skill_layout.skill_tree_problems per SKILL.md": (
            at(root / "skills" / skill / "SKILL.md"),
            lambda: skill_layout.skill_tree_problems(root),
        ),
        "skill_layout._template_tokens": (
            at(root / "skills" / skill / "SKILL.md"),
            lambda: skill_layout._template_tokens(root / "skills" / skill),
        ),
        "skill_layout.plugin_tree_problems manifest": (
            at(root / PLUGIN_MANIFEST),
            lambda: skill_layout.plugin_tree_problems(root, {}, "0.0.0"),
        ),
        "skill_layout.plugin_tree_problems README": (
            at(root / PLUGIN_README),
            lambda: skill_layout.plugin_tree_problems(root, {"alpha": {"README.md": b""}}, "0.0.0"),
        ),
        "suite_discovery.suite_python_modules tests": (at(root / "tests"), own_read_of_tests),
        "suite_discovery.pytest_configuration_problems": (
            at(root / "pytest.ini"),
            lambda: suite_discovery.pytest_configuration_problems(root),
        ),
        "suite_discovery.RepositoryModules.resolve": (at(sibling), resolve_alone),
        "validation_support.deployer_files": (
            at(root / "deploy.py"),
            lambda: validation_support.deployer_files(root),
        ),
        "validation_support.repository_files": (
            at(root / "deploy.py"),
            lambda: validation_support.repository_files(root),
        ),
        "validation_support.skill_script_directories": (
            at(root / "skills" / skill / "scripts"),
            lambda: validation_support.skill_script_directories(root),
        ),
        "workflows.unknown_workflow_problems": (
            at(root / ".github" / "workflows"),
            lambda: workflows.unknown_workflow_problems(root / ".github" / "workflows", ()),
        ),
    }


@pytest.mark.parametrize("reader", sorted(_validation_readers()))
def test_a_validation_reader_refuses_a_path_whose_stat_fails_rather_than_reading_it_as_absent(reader: str) -> None:
    failing, read = _validation_readers()[reader]
    with _stat_failing(failing), pytest.raises(PermissionError):
        read()


def _pruning_readers() -> dict[str, tuple[dict[str, str], str, str, Callable[[Path], object]]]:
    """Each validation reader that lists a tree and leaves a folder out: the files of its tree, a folder inside the
    left-out one, a folder elsewhere, and its call over the tree's root."""
    import skill_layout
    import suite_discovery

    suites = {"tests/fixtures/deep/test_fixture.py": "pass\n", "tests/other/test_real.py": "pass\n"}
    return {
        "skill_layout._sibling_path_files": (
            {"tests/fixtures/deep/fixture.py": "", "tests/other/real.py": ""},
            "tests/fixtures/deep",
            "tests/other",
            skill_layout._sibling_path_files,
        ),
        "skill_layout.script_layout_problems": (
            {
                "skills/alpha/SKILL.md": "---\nname: alpha\n---\n",
                "skills/alpha/scripts/__pycache__/deep/alpha.pyc": "",
                "skills/alpha/references/deep/notes.md": "",
            },
            "skills/alpha/scripts/__pycache__/deep",
            "skills/alpha/references/deep",
            skill_layout.script_layout_problems,
        ),
        "suite_discovery.regression_suites": (
            suites,
            "tests/fixtures/deep",
            "tests/other",
            suite_discovery.regression_suites,
        ),
        "suite_discovery.suite_python_modules": (
            suites,
            "tests/fixtures/deep",
            "tests/other",
            suite_discovery.suite_python_modules,
        ),
        "suite_discovery._suite_python_files": (
            {**suites, "tests/__pycache__/deep/cached.py": ""},
            "tests/__pycache__/deep",
            "tests/other",
            suite_discovery._suite_python_files,
        ),
    }


@contextlib.contextmanager
def _listing_refused(folder: Path) -> Iterator[None]:
    """`folder` as one whose listing is refused: os.scandir and os.listdir raise PermissionError naming it."""

    def refusing(real: Callable[..., Any]) -> Callable[..., Any]:
        def call(path: Any = ".", *rest: Any, **options: Any) -> Any:
            if isinstance(path, (str, os.PathLike)) and Path(path) == folder:
                raise PermissionError(13, "Access is denied", str(path))
            return real(path, *rest, **options)

        return call

    with contextlib.ExitStack() as stack:
        for name in ("scandir", "listdir"):
            stack.enter_context(mock.patch.object(os, name, refusing(getattr(os, name))))
        yield


@pytest.mark.parametrize("reader", sorted(_pruning_readers()))
def test_a_validation_reader_never_lists_the_folder_it_leaves_out_and_refuses_another_it_cannot_list(
    reader: str, tmp_path: Path
) -> None:
    files, left_out, elsewhere, read = _pruning_readers()[reader]
    write_fixture_tree(tmp_path, files)
    with _listing_refused(tmp_path / left_out):
        read(tmp_path)
    with _listing_refused(tmp_path / elsewhere), pytest.raises(PermissionError) as raised:
        read(tmp_path)
    assert raised.value.filename == str(tmp_path / elsewhere)


def _cache_key(root: Path, place: str) -> Path:
    """The cache folder a default type check of `a.py` run from `place` has under `root`."""
    import hashlib

    return root / hashlib.sha256(f"{place}\0a.py\0default".encode()).hexdigest()[:16]


def test_the_type_check_cache_is_keyed_by_the_check_s_place_under_the_repository(tmp_path: Path) -> None:
    inside = REPOSITORY_ROOT / "skills" / "x"
    outside = tmp_path / "elsewhere"
    assert python_checks.mypy_cache_directory(tmp_path, inside, ["a.py"], strict=False) == _cache_key(
        tmp_path, "skills/x"
    )
    assert python_checks.mypy_cache_directory(tmp_path, outside, ["a.py"], strict=False) == _cache_key(
        tmp_path, outside.as_posix()
    )


class PrefixedCacheTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "only Windows spells a path with an extended-length prefix")
    def test_a_run_from_the_prefixed_repository_shares_the_plain_spelling_s_cache(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            prefixed = Path("\\\\?\\" + str(REPOSITORY_ROOT / "skills" / "x"))
            found = python_checks.mypy_cache_directory(root, prefixed, ["a.py"], strict=False)
            self.assertEqual(_cache_key(root, "skills/x"), found)


# The indirection policies: each row is a module body after RESTRICTED_IMPORTS, whose lines marked `# read` are those
# the policy refuses and no others.
# The one module that loads a foreign library, declares a foreign function, and lays out a structure.
CTYPES_OWNER = "skills/ejryan89-skill-core/scripts/ctypes_bindings.py"
RESTRICTED_IMPORTS = (
    "import builtins\nimport ctypes\nimport functools\nimport importlib\nimport importlib.util\nimport inspect\n"
    "import json\nimport operator\nimport os\nimport runpy\nimport subprocess\nimport sys\n\n"
    "import seconds_option\nimport whole_number\n\n\n"
)


def restricted_rows(
    policy: Callable[[Path, list[Path]], list[str]], body: str, path: str = "skills/alpha/scripts/alpha.py"
) -> tuple[list[str], list[str]]:
    """The lines a policy refuses in the module at `path` holding body after RESTRICTED_IMPORTS, and the lines the
    body marks `# read`, both by their numbers."""
    source = RESTRICTED_IMPORTS + body
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {path: source})
        found = policy(root, sorted(root.rglob("*.py")))
    refused = sorted({problem.split(" ", 1)[0].rpartition(":")[2] for problem in found})
    marked = sorted(str(number) for number, line in enumerate(source.splitlines(), 1) if line.endswith("# read"))
    return refused, marked


# Each construct of the dynamic-lookup catalogue, refused, and each direct form, read.
INDIRECTION_ROWS = {
    "getattr given a computed name": "def f(t, name):\n    return getattr(t, name)  # read\n",
    "getattr given a concatenation": "def f(t):\n    return getattr(t, 'ru' + 'n')  # read\n",
    "getattr given an unpacked name": "def f(t, names):\n    return getattr(t, *names)  # read\n",
    "builtins.getattr given a computed name": "def f(t, name):\n    return builtins.getattr(t, name)  # read\n",
    "setattr given a computed name": "def f(t, name):\n    setattr(t, name, 1)  # read\n",
    "delattr given a computed name": "def f(t, name):\n    delattr(t, name)  # read\n",
    "hasattr given a computed name": "def f(t, name):\n    return hasattr(t, name)  # read\n",
    "getattr bound to a name": "def f(t):\n    look = getattr  # read\n    return look(t, 'x')\n",
    "getattr passed as a value": "def f(t):\n    return map(getattr, t)  # read\n",
    "vars": "def f(t):\n    return vars(t)  # read\n",
    "globals": "def f():\n    return globals()  # read\n",
    "locals": "def f():\n    return locals()  # read\n",
    "eval": "def f(t):\n    return eval(t)  # read\n",
    "exec": "def f(t):\n    exec(t)  # read\n",
    "__import__": "def f():\n    return __import__('os')  # read\n",
    "__builtins__": "def f():\n    return __builtins__  # read\n",
    "importlib.import_module of a literal": "def f():\n    return importlib.import_module('os')  # read\n",
    "importlib.import_module of a name": "def f(t):\n    return importlib.import_module(t)  # read\n",
    "importlib.util.spec_from_file_location": (
        "def f(t):\n    return importlib.util.spec_from_file_location('m', t)  # read\n"
    ),
    "runpy.run_path": "def f(t):\n    runpy.run_path(t)  # read\n",
    "sys.modules indexed": "def f():\n    return sys.modules['os']  # read\n",
    "sys.modules read by get": "def f():\n    return sys.modules.get('os')  # read\n",
    "sys._getframe": "def f():\n    return sys._getframe()  # read\n",
    "inspect.currentframe": "def f():\n    return inspect.currentframe()  # read\n",
    "inspect.getattr_static": "def f(t):\n    return inspect.getattr_static(t, 'x')  # read\n",
    "operator.attrgetter applied": "def f(t):\n    return operator.attrgetter('x')(t)  # read\n",
    "operator.methodcaller applied": "def f(t):\n    return operator.methodcaller('x')(t)  # read\n",
    "an imported attrgetter": "from operator import attrgetter as ag\n\n\ndef f(t):\n    return ag('x')(t)  # read\n",
    "a namespace's __dict__": "def f(t):\n    return t.__dict__['x']  # read\n",
    "object.__getattribute__": "def f(t):\n    return object.__getattribute__(t, 'x')  # read\n",
    "a bound __getattribute__": "def f(t):\n    return t.__getattribute__('x')  # read\n",
    "a function's __globals__": "def f(t):\n    return t.__globals__  # read\n",
    "a frame's f_locals": "def f(t):\n    return t.f_locals  # read\n",
    "a module __getattr__": "def __getattr__(name):  # read\n    return name\n",
    "a class __getattribute__": "class A:\n    def __getattribute__(self, name):  # read\n        return name\n",
    "a module bound to a name": "def f(t):\n    m = json  # read\n    return m.loads(t)\n",
    "a module passed as a value": "def f(t):\n    return t(json)  # read\n",
    "a module twice imported": (
        "import importlib.machinery\n\n\ndef f(t):\n    return importlib.import_module(t)  # read\n"
    ),
    "getattr given a literal name": "def f(t):\n    return getattr(t, 'x', None), hasattr(t, 'x')\n",
    "setattr given a literal name": "def f(t):\n    setattr(t, 'x', 1)\n",
    "a literal lookup on a module": "def f(t):\n    return getattr(json, 'loads')(t)\n",
    "an attribute of a module": "def f(t):\n    return json.loads(t), os.path.join(t, 'x')\n",
    "a local of a catalogued name": "def f(t):\n    vars = t\n    return vars\n",
}


@pytest.mark.parametrize("body", INDIRECTION_ROWS.values(), ids=INDIRECTION_ROWS.keys())
def test_indirection_policy_refuses_each_dynamic_lookup(body: str) -> None:
    refused, marked = restricted_rows(python_checks.indirection_problems, body)
    assert refused == marked


# Each standard-library callable or name that resolves an object from a dotted name or a string given as a value,
# loads a module by a name or a path, unpickles, runs code given as a string, or hands out every live object or a
# frame, which the indirection policy refuses wherever a module refers to it.
STANDARD_RESOLVERS = (
    "pydoc.locate",
    "pydoc.resolve",
    "pkgutil.find_loader",
    "pkgutil.get_loader",
    "pkgutil.get_importer",
    "pkgutil.walk_packages",
    "logging.config.dictConfig",
    "logging.config.fileConfig",
    "logging.config.listen",
    "logging.config.BaseConfigurator",
    "logging.config.DictConfigurator",
    "unittest.mock.patch",
    "unittest.mock._importer",
    "unittest.mock._get_target",
    "typing.ForwardRef",
    "annotationlib.ForwardRef",
    "annotationlib.call_evaluate_function",
    "importlib.find_loader",
    "importlib.util.find_spec",
    "importlib.util.spec_from_loader",
    "importlib.util.LazyLoader",
    "importlib.machinery.SourcelessFileLoader",
    "importlib.machinery.ExtensionFileLoader",
    "importlib.machinery.PathFinder",
    "importlib.machinery.FileFinder",
    "importlib.metadata.entry_points",
    "importlib.metadata.EntryPoint",
    "importlib.metadata.EntryPoints",
    "zipimport.zipimporter",
    "imp.find_module",
    "imp.load_module",
    "imp.load_source",
    "imp.load_compiled",
    "imp.load_dynamic",
    "sys.meta_path",
    "sys.path_hooks",
    "sys.path_importer_cache",
    "pickle.load",
    "pickle.loads",
    "pickle.Unpickler",
    "shelve.open",
    "shelve.Shelf",
    "shelve.DbfilenameShelf",
    "shelve.BsdDbShelf",
    "timeit.timeit",
    "timeit.repeat",
    "timeit.Timer",
    "profile.run",
    "profile.runctx",
    "profile.Profile",
    "cProfile.run",
    "cProfile.runctx",
    "cProfile.Profile",
    "pdb.run",
    "pdb.runeval",
    "pdb.runctx",
    "pdb.Pdb",
    "code.interact",
    "code.InteractiveInterpreter",
    "code.InteractiveConsole",
    "trace.Trace",
    "doctest.testmod",
    "doctest.testfile",
    "doctest.run_docstring_examples",
    "doctest.DocTestRunner",
    "gc.get_objects",
    "gc.get_referrers",
    "gc.get_referents",
    "sys._current_frames",
    "inspect.stack",
    "inspect.trace",
    "inspect.getouterframes",
    "inspect.getinnerframes",
)


@pytest.mark.parametrize("name", STANDARD_RESOLVERS)
def test_indirection_policy_refuses_each_standard_resolver(name: str) -> None:
    module = name.rpartition(".")[0]
    body = f"import {module}\n\n\ndef f():\n    return {name}  # read\n"
    refused, marked = restricted_rows(python_checks.indirection_problems, body)
    assert refused == marked


def test_indirection_policy_refuses_a_call_whose_function_a_value_chooses() -> None:
    source = "import os\n\n\ndef run(quiet):\n    (print if quiet else os.system)('x')\n"
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"skills/alpha/scripts/alpha.py": source})
        found = python_checks.indirection_problems(root, sorted(root.rglob("*.py")))
    assert found == [
        "skills/alpha/scripts/alpha.py:5 calls the function an if-expression chooses, which chooses a callable by a "
        "value, which no policy reading the code can follow; spell the name, or state why in INDIRECTION_ALLOWED"
    ]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("def f(t):\n    return t.__subclasses__()  # read\n", id="__subclasses__"),
        pytest.param("def f(t):\n    return t.entry_points(group='x')  # read\n", id="a distribution's entry_points"),
    ],
)
def test_indirection_policy_refuses_each_enumerating_attribute(body: str) -> None:
    refused, marked = restricted_rows(python_checks.indirection_problems, body)
    assert refused == marked


# Each ctypes name and form only ctypes_bindings may hold, refused anywhere else: a structure, an array, or a function
# prototype's type, an error reader, a ctypes private that loads a library or makes a foreign function, a declaration
# set on a foreign function, a layout name set on a class, and an array built by `*`. Each passing form is read.
CTYPES_OWNER_ONLY_ROWS = {
    "a ctypes Structure subclassed": "class S(ctypes.Structure):  # read\n    pass\n",
    "a ctypes Union subclassed": "class U(ctypes.Union):  # read\n    pass\n",
    "a big-endian structure subclassed": "class S(ctypes.BigEndianStructure):  # read\n    pass\n",
    "a little-endian union subclassed": "class U(ctypes.LittleEndianUnion):  # read\n    pass\n",
    "a wintypes structure": "from ctypes import wintypes\n\n\ndef f():\n    return wintypes.FILETIME()  # read\n",
    "a wintypes structure's pointer": "from ctypes import wintypes\n\nP = wintypes.LPFILETIME  # read\n",
    "a wintypes structure imported and called": (
        "from ctypes.wintypes import RECT\n\n\ndef f():\n    return RECT()  # read\n"
    ),
    "ctypes.get_last_error called": "def f():\n    return ctypes.get_last_error()  # read\n",
    "ctypes.set_last_error called": "def f():\n    return ctypes.set_last_error(0)  # read\n",
    "ctypes.get_errno called": "def f():\n    return ctypes.get_errno()  # read\n",
    "ctypes.set_errno imported and called": "from ctypes import set_errno\n\n\ndef f():\n    set_errno(0)  # read\n",
    "ctypes.FormatError called": "def f(t):\n    return ctypes.FormatError(t)  # read\n",
    "ctypes.WinError raised": "def f():\n    raise ctypes.WinError()  # read\n",
    "ctypes.GetLastError called": "def f():\n    return ctypes.GetLastError()  # read\n",
    "a CFUNCTYPE prototype": "def f():\n    return ctypes.CFUNCTYPE(ctypes.c_int)  # read\n",
    "a WINFUNCTYPE prototype": "def f():\n    return ctypes.WINFUNCTYPE(ctypes.c_int)  # read\n",
    "a PYFUNCTYPE prototype": "def f():\n    return ctypes.PYFUNCTYPE(ctypes.c_int)  # read\n",
    "a pointer type completed": "def f(p, t):\n    ctypes.SetPointerType(p, t)  # read\n",
    "ctypes.ARRAY called": "def f():\n    return ctypes.ARRAY(ctypes.c_int, 3)  # read\n",
    "a ctypes Array subclassed": "class A(ctypes.Array):  # read\n    pass\n",
    "ctypes.create_string_buffer called": "def f():\n    return ctypes.create_string_buffer(8)  # read\n",
    "ctypes.create_unicode_buffer imported and called": (
        "from ctypes import create_unicode_buffer\n\n\ndef f():\n    return create_unicode_buffer(8)  # read\n"
    ),
    "ctypes's own dlopen": "def f(t):\n    return ctypes._dlopen(t)  # read\n",
    "ctypes's own function pointer subclassed": "class F(ctypes._CFuncPtr):  # read\n    pass\n",
    "a ctypes library loader": "def f():\n    return ctypes.LibraryLoader(object)  # read\n",
    "a _ctypes dlopen": "import _ctypes\n\n\ndef f(t):\n    return _ctypes.dlopen(t)  # read\n",
    "a _ctypes structure subclassed": "import _ctypes\n\n\nclass S(_ctypes.Structure):  # read\n    pass\n",
    "a _ctypes call_function": "import _ctypes\n\n\ndef f(t):\n    return _ctypes.call_function(t, ())  # read\n",
    "ctypes's pointer type cache written": "def f(t, u):\n    ctypes._pointer_type_cache[t] = u  # read\n",
    "ctypes's pointer type cache fallback written": (
        "def f(t, u):\n    ctypes._pointer_type_cache_fallback[t] = u  # read\n"
    ),
    "ctypes's pointer type cache class": "def f():\n    return ctypes._PointerTypeCache()  # read\n",
    "ctypes's prototype cache cleared": "def f():\n    ctypes._c_functype_cache.clear()  # read\n",
    "ctypes's Windows prototype cache cleared": "def f():\n    ctypes._win_functype_cache.clear()  # read\n",
    "ctypes's caches reset": "def f():\n    ctypes._reset_cache()  # read\n",
    "a ctypes prototype flag": "def f():\n    return ctypes._FUNCFLAG_CDECL | ctypes._FUNCFLAG_USE_ERRNO  # read\n",
    "a ctypes prototype flag imported": "from ctypes import _FUNCFLAG_STDCALL\n\nFLAGS = _FUNCFLAG_STDCALL  # read\n",
    "a pointer type redirected": "def f(t, u):\n    t.__pointer_type__ = u  # read\n",
    "a pointer type redirected by setattr": "def f(t, u):\n    setattr(t, '__pointer_type__', u)  # read\n",
    "a pointer type deleted": "def f(t):\n    del t.__pointer_type__  # read\n",
    "a prototype through type": "def f(a):\n    return type(ctypes.memmove)(a)  # read\n",
    "a prototype through builtins.type": (
        "import builtins\n\n\ndef f(a):\n    return builtins.type(ctypes.memmove)(a)  # read\n"
    ),
    "a prototype of a record's function": (
        "import ctypes_bindings\n\n\ndef f(a):\n    return type(ctypes_bindings.kernel32().CloseHandle)(a)  # read\n"
    ),
    "a prototype of a bound record's function": (
        "import ctypes_bindings\n\n\ndef f(a):\n    k = ctypes_bindings.kernel32()\n"
        "    return type(k.CloseHandle)(a)  # read\n"
    ),
    "a prototype of an imported function": (
        "from ctypes import memmove\n\n\ndef f(a):\n    return type(memmove)(a)  # read\n"
    ),
    "a ctypes value's class": "def f():\n    return ctypes.c_int(0).__class__ * 3  # read\n",
    "a ctypes function's class by a literal getattr": (
        "def f(a):\n    return getattr(ctypes.memmove, '__class__')(a)  # read\n"
    ),
    "an array by builtins.getattr of __rmul__": (
        "import builtins\n\n\ndef f():\n    return builtins.getattr(ctypes.c_int, '__rmul__')(3)  # read\n"
    ),
    "an array by math.prod": "import math\n\n\ndef f():\n    return math.prod((ctypes.c_int, 3))  # read\n",
    "an array by math.prod's start": (
        "import math\n\n\ndef f():\n    return math.prod([3], start=ctypes.c_int)  # read\n"
    ),
    "an array by math.prod imported, over a bound type": (
        "from math import prod\n\n\ndef f(n):\n    kind = ctypes.c_int\n    return prod([kind, n])  # read\n"
    ),
    "type mapped over a ctypes function": ("def f(a):\n    return list(map(type, [ctypes.memmove]))[0](a)  # read\n"),
    "type in a partial of a ctypes function": (
        "import functools\n\n\ndef f(a):\n    return functools.partial(type, ctypes.memmove)()(a)  # read\n"
    ),
    "builtins.type bound to a name, then called on a ctypes function": (
        "import builtins\n\n\ndef f(a):\n    of = builtins.type\n    return of(ctypes.memmove)(a)  # read\n"
    ),
    "operator.mul reduced over a ctypes type": (
        "import functools\nimport math\nimport operator\n\n\n"
        "def f():\n"
        "    return functools.reduce(operator.mul, (ctypes.c_int, 3))  # read\n"
    ),
    "operator.mul mapped over a ctypes type": (
        "import functools\nimport math\nimport operator\n\n\n"
        "def f():\n"
        "    return list(map(operator.mul, [ctypes.c_int], [3]))  # read\n"
    ),
    "operator.mul in a partial of a ctypes type": (
        "import functools\nimport math\nimport operator\n\n\n"
        "def f():\n"
        "    return functools.partial(operator.mul, ctypes.c_int)(3)  # read\n"
    ),
    "math.prod in a partial of a ctypes type": (
        "import functools\nimport math\nimport operator\n\n\n"
        "def f():\n"
        "    return functools.partial(math.prod, (ctypes.c_int, 3))()  # read\n"
    ),
    "math.prod over a bound display": (
        "import functools\nimport math\nimport operator\n\n\n"
        "def f():\n"
        "    kinds = (ctypes.c_int, 3)\n"
        "    return math.prod(kinds)  # read\n"
    ),
    "type mapped over a bound display": (
        "import functools\nimport math\nimport operator\n\n\n"
        "def f(a):\n"
        "    fns = [ctypes.memmove]\n"
        "    return list(map(type, fns))[0](a)  # read\n"
    ),
    "type chosen by a condition": (
        "import functools\nimport math\nimport operator\n\n\n"
        "def f(a, c):\n"
        "    return (type if c else len)(ctypes.memmove)(a)  # read\n"
    ),
    "operator.mul chosen by a condition": (
        "import functools\nimport math\nimport operator\n\n\n"
        "def f(c):\n"
        "    m = operator.mul if c else operator.add\n"
        "    return m(ctypes.c_int, 3)  # read\n"
    ),
    "math.prod over a starred display": (
        "import functools\nimport math\nimport operator\n\n\n"
        "def f():\n"
        "    return math.prod(*[[ctypes.c_int, 3]])  # read\n"
    ),
    "math.prod over a generator": (
        "import functools\nimport math\nimport operator\n\n\n"
        "def f():\n"
        "    return math.prod(k for k in (ctypes.c_int, 3))  # read\n"
    ),
    "operator.mul over starred bound operands": (
        "import functools\nimport math\nimport operator\n\n\n"
        "def f():\n"
        "    args = (ctypes.c_int, 3)\n"
        "    return operator.mul(*args)  # read\n"
    ),
    "type chosen by a boolean operation": (
        "import functools\nimport math\nimport operator\n\n\n"
        "def f(a, c):\n"
        "    return (c or type)(ctypes.memmove)(a)  # read\n"
    ),
    "math.prod's start given through a dict": (
        "import functools\nimport math\nimport operator\n\n\n"
        "def f():\n"
        '    return math.prod([3], **{"start": ctypes.c_int})  # read\n'
    ),
    "math.prod over a list comprehension": (
        "import functools\nimport math\nimport operator\n\n\n"
        "def f():\n"
        "    return math.prod([k for k in (ctypes.c_int, 3)])  # read\n"
    ),
    "math.prod over a generator of a bound display": (
        "import functools\nimport math\nimport operator\n\n\n"
        "def f():\n"
        "    kinds = (ctypes.c_int, 3)\n"
        "    return math.prod(k for k in kinds)  # read\n"
    ),
    "a declaration set by setattr imported under another name": (
        "from builtins import setattr as put\n\n\ndef f(fn):\n    put(fn, 'restype', None)  # read\n"
    ),
    "a declaration set by setattr bound to a name": (
        "def f(fn):\n    put = setattr\n    put(fn, 'argtypes', [])  # read\n"
    ),
    "a declaration set by setattr in a partial": (
        "import functools\n\n\ndef f(fn):\n    return functools.partial(setattr, fn, 'argtypes')  # read\n"
    ),
    "a declaration deleted by delattr mapped": (
        "def f(fn):\n    return list(map(delattr, [fn], ['errcheck']))  # read\n"
    ),
    "math.prod over a dict comprehension's keys": (
        "import functools\nimport math\nimport operator\n\n\n"
        "def f():\n"
        "    return math.prod({k: 1 for k in [ctypes.c_int]})  # read\n"
    ),
    "math.prod over a dict comprehension's key expression": (
        "import functools\nimport math\nimport operator\n\n\n"
        "def f(n):\n"
        "    return math.prod({ctypes.c_int: 1 for _ in range(n)})  # read\n"
    ),
    "math.prod over a dict comprehension of a bound display": (
        "import functools\nimport math\nimport operator\n\n\n"
        "def f():\n"
        "    kinds = [ctypes.c_int]\n"
        "    return math.prod({k: 1 for k in kinds})  # read\n"
    ),
    "an array by __mul__": "def f():\n    return ctypes.c_int.__mul__(3)  # read\n",
    "an array by __rmul__": "def f():\n    return ctypes.c_int.__rmul__(3)  # read\n",
    "an array maker bound": "def f():\n    make = ctypes.c_int.__mul__  # read\n    return make(3)\n",
    "an array by a literal getattr of __mul__": "def f():\n    return getattr(ctypes.c_int, '__mul__')(3)  # read\n",
    "an array by operator.mul": "import operator\n\n\ndef f():\n    return operator.mul(ctypes.c_int, 3)  # read\n",
    "an array by operator.imul imported": (
        "from operator import imul\n\n\ndef f():\n    return imul(3, ctypes.c_int)  # read\n"
    ),
    "an array by operator.__mul__": (
        "import operator\n\n\ndef f():\n    kind = ctypes.c_int\n    return operator.__mul__(kind, 3)  # read\n"
    ),
    "an argtypes assigned": "def f(t):\n    t.argtypes = []  # read\n",
    "a restype assigned": "def f(t):\n    t.restype = None  # read\n",
    "an errcheck assigned in a chain": "def f(t, u):\n    t.errcheck = u.errcheck = None  # read\n",
    "a restype assigned unpacked": "def f(t):\n    t.restype, t.argtypes = None, []  # read\n",
    "an errcheck deleted": "def f(t):\n    del t.errcheck  # read\n",
    "a restype by setattr": "def f(t):\n    setattr(t, 'restype', None)  # read\n",
    "an argtypes by delattr": "def f(t):\n    delattr(t, 'argtypes')  # read\n",
    "an errcheck by object.__setattr__": "def f(t):\n    object.__setattr__(t, 'errcheck', None)  # read\n",
    "an argtypes by a bound __setattr__": "def f(t):\n    t.__setattr__('argtypes', [])  # read\n",
    "a restype by a bound __delattr__": "def f(t):\n    t.__delattr__('restype')  # read\n",
    **{
        f"a class body's {name}": f"class S:\n    {name} = []  # read\n"
        for name in ("_fields_", "_pack_", "_align_", "_layout_", "_anonymous_", "_swappedbytes_")
    },
    "an annotated _fields_": "class S:\n    _fields_: list = []  # read\n",
    "a _fields_ assigned to a class": "class S:\n    pass\n\n\nS._fields_ = []  # read\n",
    "a _pack_ deleted": "def f(t):\n    del t._pack_  # read\n",
    "a _fields_ by setattr": "def f(t):\n    setattr(t, '_fields_', [])  # read\n",
    "a _fields_ by delattr": "def f(t):\n    delattr(t, '_fields_')  # read\n",
    "a _fields_ as a dict display's key": "def f(t):\n    return type('S', (t,), {'_fields_': []})  # read\n",
    "a _fields_ as a keyword": "def f(t):\n    return type('S', (t,), dict(_fields_=[]))  # read\n",
    "an array of a ctypes type": "def f():\n    return ctypes.c_uint64 * 6  # read\n",
    "an array with its count first": "def f():\n    return 6 * ctypes.c_uint64  # read\n",
    "an array of a type bound to a name": "def f(n):\n    kind = ctypes.c_int\n    return kind * n  # read\n",
    "an array of a pointer type": "def f():\n    return ctypes.POINTER(ctypes.c_int) * 2  # read\n",
    "an array built in place": "def f():\n    kind = ctypes.c_int\n    kind *= 3  # read\n    return kind\n",
    "an array of a wintypes type": "from ctypes import wintypes\n\n\ndef f():\n    return wintypes.DWORD * 2  # read\n",
    "an array built in place from an imported type": (
        "from ctypes import c_int\n\n\ndef f():\n    global c_int\n    c_int *= 3  # read\n"
    ),
    "an array of a ctypes_bindings structure": (
        "import ctypes_bindings\n\n\ndef f():\n    return ctypes_bindings.FileTime * 2  # read\n"
    ),
    "an array of a type ctypes_bindings makes": (
        "import ctypes_bindings\n\n\ndef f():\n    return ctypes_bindings.process_id_list(1) * 2  # read\n"
    ),
    "a plain value's type": "def f(t):\n    return type(t), type(len(t)), t.__class__\n",
    "a class made by type": "def f():\n    return type('S', (object,), {})\n",
    "a class made by type from a ctypes type and named after it, as a class statement may": (
        "def f():\n    return type(ctypes.c_int.__name__, (ctypes.c_int,), {})\n"
    ),
    "a ctypes number's own product": (
        "import operator\n\n\ndef f(t, n):\n    return operator.mul(ctypes.sizeof(t), n)\n"
    ),
    "a ctypes value's number's __mul__": "def f(n):\n    return ctypes.c_int(3).value.__mul__(n)\n",
    "a product of numbers": "import math\n\n\ndef f(t, n):\n    return math.prod((ctypes.sizeof(t), n))\n",
    "type as a value beside no ctypes value": (
        "def f(t):\n    return isinstance(t, type), list(map(type, [t])), dict.fromkeys([type])\n"
    ),
    "operator.mul reduced over numbers": (
        "import functools\nimport math\nimport operator\n\n\n"
        "def f(t):\n"
        "    return functools.reduce(operator.mul, (ctypes.sizeof(t), 3))\n"
    ),
    "an operator chosen by a condition over numbers": (
        "import functools\nimport math\nimport operator\n\n\n"
        "def f(t, c):\n"
        "    m = operator.mul if c else operator.add\n"
        "    return m(ctypes.sizeof(t), 3), math.prod(k for k in (2, 3))\n"
    ),
    "setattr passed or renamed for another name": (
        "import functools\nfrom builtins import setattr as put\n\n\n"
        "def f(obj):\n    put(obj, 'name', 1)\n    return functools.partial(setattr, obj, 'name')\n"
    ),
    "a plain __mul__": "def f(t):\n    return t.__mul__(2), (2).__rmul__(t)\n",
    "a size times a count": "def f(t, n):\n    return ctypes.sizeof(t) * n\n",
    "a handle's value times a count": "def f(n):\n    return ctypes.c_void_p(1).value * n\n",
    "a declaration and a layout read": "def f(t):\n    return t.restype, t.argtypes, t._fields_\n",
    "a local named like a declaration": "def f():\n    argtypes = []\n    return argtypes\n",
    "a byref and a sizeof": (
        "def f():\n    handle = ctypes.c_void_p()\n    return ctypes.byref(handle), ctypes.sizeof(handle)\n"
    ),
    "a ctypes_bindings record read": (
        "import ctypes_bindings\n\n\ndef f():\n"
        "    return ctypes_bindings.kernel32().CloseHandle, ctypes_bindings.FileTime()\n"
    ),
}


# Each owner-only callable referenced outside its owners, refused, and each form the rule leaves alone, read.
OWNER_ONLY_ROWS = {
    "json.dumps bound to a name": "def f(t):\n    write = json.dumps  # read\n    return write(t)  # read\n",
    "json.dumps as a parameter's default": "def f(t, dumps=json.dumps):  # read\n    return dumps(t)  # read\n",
    "json.dumps as a lambda's default": "WRITE = lambda t, dumps=json.dumps: dumps(t)  # read\n",
    "json.dumps returned": "def f():\n    return json.dumps  # read\n",
    "json.dumps as a dict value": "WRITERS = {'json': json.dumps}  # read\n",
    "json.dumps as a class attribute": "class A:\n    TEXT = json.dumps  # read\n",
    "json.dump passed as a value": "def f(t):\n    return map(json.dump, t)  # read\n",
    "json.dumps by a literal lookup": "def f(t):\n    return getattr(json, 'dumps')(t)  # read\n",
    "json.dumps imported and bound": "from json import dumps\n\nWRITE = dumps  # read\n",
    "a JSONEncoder called": "def f(t):\n    return json.JSONEncoder().iterencode(t)  # read\n",
    "a JSONEncoder subclassed": "class E(json.JSONEncoder):  # read\n    pass\n",
    "a ctypes loader": "def f():\n    return ctypes.WinDLL('kernel32')  # read\n",
    "a ctypes namespace": "def f():\n    return ctypes.windll.kernel32  # read\n",
    "ctypes.pythonapi": "def f():\n    return ctypes.pythonapi  # read\n",
    "a subprocess runner called": "def f():\n    return subprocess.run(['git'])  # read\n",
    "a subprocess runner imported": "from subprocess import Popen\n\n\ndef f():\n    return Popen(['git'])  # read\n",
    "an os start": "def f(t):\n    return os.system(t)  # read\n",
    "a commonpath": "def f(t):\n    return os.path.commonpath(t)  # read\n",
    "json.dumps called directly": "def f(t):\n    return json.dumps(t, indent=2)  # read\n",
    "json.dumps imported and called": "from json import dumps\n\n\ndef f(t):\n    return dumps(t)  # read\n",
    "json.loads called": "def f(t):\n    return json.loads(t)  # read\n",
    "json.load as a default": "def f(t, load=json.load):  # read\n    return load(t)  # read\n",
    "a JSONDecoder subclassed": "class D(json.JSONDecoder):  # read\n    pass\n",
    # ast.parse and ast.literal_eval raise MemoryError and RecursionError past the parser's limits, which a handler
    # naming SyntaxError alone lets escape, so python_reader is the one parse of Python source.
    "ast.parse called": "import ast\n\n\ndef f(t):\n    return ast.parse(t)  # read\n",
    "ast.literal_eval imported and called": (
        "from ast import literal_eval\n\n\ndef f(t):\n    return literal_eval(t)  # read\n"
    ),
    "ast.parse by a literal lookup": "import ast\n\n\ndef f(t):\n    return getattr(ast, 'parse')(t)  # read\n",
    # Path.home() and expanduser read a relative profile folder as given, a folder under the working directory, so
    # executable_locator.absolute_home is the one home lookup outside the deployer's platform seam.
    "Path.home called": "from pathlib import Path\n\n\ndef f():\n    return Path.home() / 'x'  # read\n",
    "pathlib.Path.home as a default": "import pathlib\n\n\ndef f(home=pathlib.Path.home()):  # read\n    return home\n",
    "os.path.expanduser called": "def f():\n    return os.path.expanduser('~/x')  # read\n",
    "Path.expanduser unbound": "from pathlib import Path\n\n\ndef f(p):\n    return Path.expanduser(p)  # read\n",
    "Path.expanduser bound": "import pathlib\n\nEXPAND = pathlib.Path.expanduser  # read\n",
    "absolute_home called": (
        "from executable_locator import absolute_home\n\n\ndef f():\n    return absolute_home() / 'x'\n"
    ),
    "python_reader called": (
        "import python_reader\n\n\ndef f(t):\n    return python_reader.literal(python_reader.parse(t).body[0])\n"
    ),
    "json_writer and json_reader called": (
        "import json_reader\nimport json_writer\n\n\ndef f(t):\n    return json_reader.loads(json_writer.dumps(t))\n"
    ),
    "a runner's class in an annotation": "def f(t: subprocess.Popen[str]) -> subprocess.Popen[str]:\n    return t\n",
    "a runner's class in an annotated assignment": (
        "PROCESS: subprocess.Popen[str] | None = None\n\n\ndef f():\n"
        "    local: subprocess.Popen[bytes] | None = None\n    return local\n"
    ),
    **CTYPES_OWNER_ONLY_ROWS,
}


@pytest.mark.parametrize("body", OWNER_ONLY_ROWS.values(), ids=OWNER_ONLY_ROWS.keys())
def test_owner_only_policy_refuses_each_reference_outside_its_owners(body: str) -> None:
    refused, marked = restricted_rows(python_checks.owner_only_problems, body)
    assert refused == marked


@pytest.mark.parametrize("body", CTYPES_OWNER_ONLY_ROWS.values(), ids=CTYPES_OWNER_ONLY_ROWS.keys())
def test_owner_only_policy_reads_each_ctypes_form_as_free_in_ctypes_bindings(body: str) -> None:
    refused, _ = restricted_rows(python_checks.owner_only_problems, body, CTYPES_OWNER)
    assert refused == []


class CtypesCatalogueFixtures(unittest.TestCase):
    """The ctypes names the owner-only policy judges, read from the ctypes this Python has; each test imports ctypes
    itself, as a test case may name a platform's module (fsops_platform)."""

    def test_every_ctypes_private_is_owner_only_or_inert(self) -> None:
        import _ctypes

        # A name _ctypes gains in a release is neither until it is judged: one that loads a library, makes a foreign
        # function or a layout, or reads an error is owner-only, and any other is inert.
        owned, inert = python_checks.CTYPES_PRIVATE_OWNER_ONLY, python_checks.CTYPES_PRIVATE_INERT
        self.assertFalse(owned & inert)
        self.assertLessEqual({name for name in dir(_ctypes) if not name.startswith("__")}, owned | inert)
        self.assertLessEqual({"dlopen", "LoadLibrary", "Structure", "Array", "CFuncPtr", "get_errno"}, owned)
        self.assertLessEqual({"byref", "sizeof", "addressof", "ArgumentError"}, inert)
        # The names only some platforms' _ctypes holds, so that a run on any platform holds each of them judged.
        windows = {"LoadLibrary", "FreeLibrary", "FormatError", "COMError", "CopyComPointer", "_check_HRESULT"}
        windows |= {"get_last_error", "set_last_error", "FUNCFLAG_HRESULT", "FUNCFLAG_STDCALL"}
        self.assertLessEqual(windows | {"dlopen", "dlclose", "dlsym"}, owned)
        self.assertLessEqual({"dllist", "_dyld_shared_cache_contains_path"}, inert)

    def test_every_wintypes_structure_and_its_pointers_is_owner_only(self) -> None:
        import ctypes
        from ctypes import wintypes

        def layout(kind: object) -> bool:
            return isinstance(kind, type) and issubclass(kind, ctypes.Structure | ctypes.Union)

        found = {name for name, kind in vars(wintypes).items() if layout(kind)}
        found |= {
            name
            for name, kind in vars(wintypes).items()
            if isinstance(kind, type) and issubclass(kind, ctypes._Pointer) and layout(getattr(kind, "_type_", None))
        }
        self.assertEqual(found, set(python_checks.WINTYPES_LAYOUTS))
        owners = python_checks.OWNER_ONLY_NAMES
        for name in found:
            self.assertEqual({CTYPES_OWNER}, set(owners[f"ctypes.wintypes.{name}"]), name)


@pytest.mark.parametrize(
    ("path", "body"),
    [
        pytest.param("skills/ejryan89-skill-core/scripts/json_writer.py", "WRITE = json.dumps\n", id="json_writer"),
        pytest.param("skills/ejryan89-skill-core/scripts/json_reader.py", "READ = json.loads\n", id="json_reader"),
        pytest.param(
            "skills/ejryan89-skill-core/scripts/python_reader.py",
            "import ast\n\nPARSE = ast.parse\n",
            id="python_reader",
        ),
        pytest.param(
            "skills/ejryan89-skill-core/scripts/executable_locator.py",
            "from pathlib import Path\n\nHOME = Path.home\n",
            id="executable_locator",
        ),
        pytest.param(
            "deployer/platform_support.py", "from pathlib import Path\n\nHOME = Path.home\n", id="platform seam"
        ),
        pytest.param(CTYPES_OWNER, "LIB = ctypes.WinDLL('kernel32')\n", id="a ctypes owner"),
        pytest.param(
            "skills/ejryan89-skill-core/scripts/bounded_process.py", "RUN = subprocess.Popen\n", id="bounded_process"
        ),
        pytest.param(
            "skills/ejryan89-skill-core/scripts/path_containment.py", "COMMON = os.path.commonpath\n", id="containment"
        ),
    ],
)
def test_owner_only_policy_reads_each_owner_as_free_to_reference_its_names(path: str, body: str) -> None:
    refused, marked = restricted_rows(python_checks.owner_only_problems, body, path)
    assert refused == marked == []


# Each policed call given an argument its readers cannot follow, refused, and each spelled form, read.
POLICED_CALL_ROWS = {
    "a ** of a mapping": "def f(p, options):\n    p.add_argument('--timeout', **options)  # read\n",
    "a ** of a mapping updated": (
        "def f(p, cfg):\n    options = {}\n    options.update(cfg)\n"
        "    p.add_argument('--timeout', **options)  # read\n"
    ),
    "a ** of a literal": "def f(p):\n    p.add_argument('--timeout', **{'type': float})  # read\n",
    "a * of option strings": "def f(p, names):\n    p.add_argument(*names, type=float)  # read\n",
    "an option string held in a name": (
        "OPTION = '--timeout'\n\n\ndef f(p):\n    p.add_argument(OPTION, type=float)  # read\n"
    ),
    "a type given by a parameter's default": (
        "def f(p, kind=float):\n    p.add_argument('--timeout', type=kind)  # read\n"
    ),
    "a type held by a base class": (
        "class A:\n    kind = float\n\n\nclass B(A):\n    def f(self, p):\n"
        "        p.add_argument('--timeout', type=self.kind)  # read\n"
    ),
    "a type by a lookup of a builtin": (
        "def f(p):\n    p.add_argument('--timeout', type=getattr(builtins, 'float'))  # read\n"
    ),
    "a type given by a lambda": "def f(p):\n    p.add_argument('--count', type=lambda t: int(t))  # read\n",
    "a default given by a parameter": "def f(p, wait):\n    p.add_argument('--wait', default=wait)  # read\n",
    "a dest held in a name": "def f(p, name):\n    p.add_argument('--x', dest=name)  # read\n",
    "a metavar held in a name": "def f(p, name):\n    p.add_argument('--x', metavar=name)  # read\n",
    "add_argument bound to a name": "def f(p):\n    add = p.add_argument  # read\n    add('--timeout', type=float)\n",
    "add_argument in a partial": "def f(p):\n    return functools.partial(p.add_argument, type=float)  # read\n",
    "add_argument by a literal lookup and bound": "def f(p):\n    return getattr(p, 'add_argument')  # read\n",
    "a ** into json.dumps": "def f(t, options):\n    return json.dumps(t, **options)  # read\n",
    "an encoder class given by a parameter": "def f(t, encoder):\n    return json.dumps(t, cls=encoder)  # read\n",
    "a ** into a process start": "def f(options):\n    return subprocess.run(['git'], **options)  # read\n",
    "a * into a process start": "def f(command):\n    return subprocess.run(*command)  # read\n",
    "each policed argument spelled": (
        "DEFAULT = 30.0\n\n\ndef f(p):\n    p.add_argument('--timeout', '-t', type=seconds_option.positive_seconds, "
        "default=DEFAULT, dest='timeout', metavar='SECONDS')\n"
        "    p.add_argument('--count', type=whole_number.argument(1, 10), default=-1)\n"
        "    p.add_argument('--name', type=str, default=('a', 'b'), choices=['a', 'b'])\n"
    ),
    "a json write given a module's default": "def f(t):\n    return json.dumps(t, default=str, sort_keys=True)\n",
    "a constant an augmented assignment rebinds": (
        "WAIT = 30\nWAIT += 1\n\n\ndef f(p):\n"
        "    p.add_argument('--wait', type=seconds_option.positive_seconds, default=WAIT)  # read\n"
    ),
    "a type a loop binds": (
        "for KIND in (float,):\n    pass\n\n\ndef f(p):\n    p.add_argument('--timeout', type=KIND)  # read\n"
    ),
    "a type a with binds": (
        "with open('x') as KIND:\n    pass\n\n\ndef f(p):\n    p.add_argument('--timeout', type=KIND)  # read\n"
    ),
    "a constant a function rebinds through global": (
        "WAIT = 30\n\n\ndef g(wait):\n    global WAIT\n    WAIT = wait\n\n\ndef f(p):\n"
        "    p.add_argument('--wait', type=seconds_option.positive_seconds, default=WAIT)  # read\n"
    ),
    "a constant an assignment expression binds": (
        "if (WAIT := 30):\n    pass\n\n\ndef f(p):\n"
        "    p.add_argument('--wait', type=seconds_option.positive_seconds, default=WAIT)  # read\n"
    ),
    "a constant bound to an operation on literals": (
        "WAIT = 30 * 2\n\n\ndef f(p):\n"
        "    p.add_argument('--wait', type=seconds_option.positive_seconds, default=WAIT)\n"
    ),
    "a constant bound to a dict of literals": (
        "WAIT = {'a': 1, 'b': (2, 3)}\n\n\ndef f(p):\n"
        "    p.add_argument('--wait', type=seconds_option.positive_seconds, default=WAIT)\n"
    ),
    "a constant bound to a dict that spreads another": (
        "OTHER = {'a': 1}\nWAIT = {**OTHER}\n\n\ndef f(p):\n"
        "    p.add_argument('--wait', type=seconds_option.positive_seconds, default=WAIT)  # read\n"
    ),
    "a constant bound to a literal twice": (
        "WAIT = 30\nWAIT = 60\n\n\ndef f(p):\n"
        "    p.add_argument('--wait', type=seconds_option.positive_seconds, default=WAIT)  # read\n"
    ),
    "a constant a type statement binds again": (
        "WAIT = 30\ntype WAIT = int\n\n\ndef f(p):\n"
        "    p.add_argument('--wait', type=seconds_option.positive_seconds, default=WAIT)  # read\n"
    ),
    "a constant a type parameter shadows": (
        "WAIT = 30\n\n\ndef f[WAIT](p):\n"
        "    p.add_argument('--wait', type=seconds_option.positive_seconds, default=WAIT)  # read\n"
    ),
    "a constant a variadic type parameter shadows": (
        "WAIT = 30\n\n\ndef f[*WAIT](p):\n"
        "    p.add_argument('--wait', type=seconds_option.positive_seconds, default=WAIT)  # read\n"
    ),
    "a constant a parameter specification shadows": (
        "WAIT = 30\n\n\ndef f[**WAIT](p):\n"
        "    p.add_argument('--wait', type=seconds_option.positive_seconds, default=WAIT)  # read\n"
    ),
}


@pytest.mark.parametrize("body", POLICED_CALL_ROWS.values(), ids=POLICED_CALL_ROWS.keys())
def test_policed_call_policy_refuses_each_argument_its_readers_cannot_follow(body: str) -> None:
    refused, marked = restricted_rows(python_checks.policed_call_problems, body)
    assert refused == marked


# The policies a spelling can cross, by the label a fixture line marks it with: `# refused: policed, time-option`
# marks a line those two refuse, and every other policy here must refuse nothing on it.
CROSSED_POLICIES: dict[str, Callable[[Path, list[Path]], list[str]]] = {
    "indirection": python_checks.indirection_problems,
    "owner-only": python_checks.owner_only_problems,
    "policed": python_checks.policed_call_problems,
    "time-option": python_checks.time_option_problems,
    "ctypes": python_checks.ctypes_declaration_problems,
    "console": lambda root, _files: skill_scripts.console_setup_problems(root),
}
CROSSED_MARK = "# refused:"


def crossed_rows(body: str, path: str) -> dict[str, tuple[list[str], list[str]]]:
    """For each policy CROSSED_POLICIES names, the lines it refuses in the module at `path` holding body after
    RESTRICTED_IMPORTS, and the lines the body marks with its label, both by their numbers."""
    source = RESTRICTED_IMPORTS + body
    lines = source.splitlines()
    marks = {
        label: sorted(
            str(number)
            for number, line in enumerate(lines, 1)
            if CROSSED_MARK in line and label in {part.strip() for part in line.rpartition(CROSSED_MARK)[2].split(",")}
        )
        for label in CROSSED_POLICIES
    }
    found: dict[str, tuple[list[str], list[str]]] = {}
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        # The console policy reads a script only of a skill, which its SKILL.md makes the folder.
        write_fixture_tree(root, {path: source, "skills/alpha/SKILL.md": "# alpha\n"})
        files = sorted(root.rglob("*.py"))
        for label, policy in CROSSED_POLICIES.items():
            refused = sorted({problem.split(" ", 1)[0].rpartition(":")[2] for problem in policy(root, files)})
            found[label] = (refused, marks[label])
    return found


SCRIPT = "skills/alpha/scripts/alpha.py"
# Each spelling found that the shared resolver did not follow, and each form the review of its fix found,
# through every policy it crosses, so no policy reading the call needs to follow it: each is refused at the source by
# the policy its line names, and passes every other.
SUPERSEDED_RESOLVER_ROWS = [
    pytest.param(
        "def f(t):\n    get = operator.attrgetter('x')  # refused: indirection\n    return get(t)\n",
        SCRIPT,
        id="a bound attrgetter",
    ),
    pytest.param(
        "def f(p, kind=float):\n    p.add_argument('--timeout', type=kind)  # refused: policed, time-option\n",
        SCRIPT,
        id="a parameter's default as a type",
    ),
    pytest.param(
        "WRITE = lambda t, dumps=json.dumps: dumps(t)  # refused: owner-only\n",
        SCRIPT,
        id="a lambda's default as a writer",
    ),
    pytest.param(
        "class A:\n    TEXT = json.dumps  # refused: owner-only\n\n\nclass B(A):\n    def f(self, t):\n"
        "        return self.TEXT(t)\n",
        SCRIPT,
        id="a base class attribute holding a writer",
    ),
    pytest.param(
        "class A:\n    kind = float\n\n\nclass B(A):\n    def f(self, p):\n"
        "        p.add_argument('--timeout', type=self.kind)  # refused: policed\n",
        SCRIPT,
        id="a base class attribute holding a type, read through self",
    ),
    pytest.param(
        "class A:\n    kind = float\n\n\nclass B(A):\n    pass\n\n\ndef f(p):\n"
        "    p.add_argument('--timeout', type=B.kind)  # refused: policed\n",
        SCRIPT,
        id="a base class attribute holding a type, read through the subclass's name",
    ),
    pytest.param(
        "class A:\n    def __init__(self):\n        self.lib = ctypes.WinDLL('kernel32')  # refused: owner-only\n",
        SCRIPT,
        id="a base class attribute holding a library, outside the ctypes owners",
    ),
    pytest.param(
        "class A:\n    def __init__(self):\n        self.lib = ctypes.WinDLL('kernel32')\n\n\nclass B(A):\n"
        "    def close(self, handle):\n        return self.lib.CloseHandle(handle)  # refused: ctypes\n",
        CTYPES_OWNER,
        id="a base class attribute holding a library, inside a ctypes owner",
    ),
    pytest.param(
        "class A:\n    lib = ctypes.WinDLL('kernel32')\n\n\nclass B(A):\n    def close(self, handle):\n"
        "        return B.lib.CloseHandle(handle)  # refused: ctypes\n",
        CTYPES_OWNER,
        id="a base class's library read through the subclass's name, inside a ctypes owner",
    ),
    pytest.param(
        "class A:\n    lib = ctypes.WinDLL('kernel32')\n\n\nclass B(A):\n    def close(self, handle):\n"
        "        return super().lib.CloseHandle(handle)  # refused: ctypes\n",
        CTYPES_OWNER,
        id="a base class's library read through super()",
    ),
    pytest.param(
        "class A:\n    lib = ctypes.WinDLL('kernel32')\n\n\nclass B(A):\n    def close(self, handle):\n"
        "        return type(self).lib.CloseHandle(handle)  # refused: ctypes\n",
        CTYPES_OWNER,
        id="a base class's library read through type(self)",
    ),
    pytest.param(
        "class A:\n    lib = ctypes.WinDLL('kernel32')\n\n\nclass B(A):\n    def close(self, handle):\n"
        "        return self.__class__.lib.CloseHandle(handle)  # refused: ctypes\n",
        CTYPES_OWNER,
        id="a base class's library read through self.__class__",
    ),
    pytest.param(
        "class A:\n    lib = ctypes.WinDLL('kernel32')\n\n\nclass B(A):\n    def close(self, handle):\n"
        "        return [self][0].lib.CloseHandle(handle)  # refused: ctypes\n",
        CTYPES_OWNER,
        id="a base class's library read through a receiver no list names",
    ),
    pytest.param(
        "class A:\n    lib = ctypes.WinDLL('kernel32')\n\n    def close(self, handle):\n"
        "        A.lib.CloseHandle.argtypes = [ctypes.c_void_p]\n        A.lib.CloseHandle.restype = ctypes.c_int\n"
        "        return self.lib.CloseHandle(handle), cls_read(A.lib)\n\n\ndef cls_read(lib):\n    return lib\n",
        CTYPES_OWNER,
        id="a library read through self and its own class's name, read",
    ),
    pytest.param(
        "def f(p):\n    p.add_argument('--x', type=importlib.import_module('m'))  # refused: indirection, policed\n",
        SCRIPT,
        id="a module loaded by name as a type, in a module that imports importlib twice",
    ),
    pytest.param(
        "def f(t):\n    match os.path:\n"
        "        case object(commonpath=common) | object(commonprefix=common):  # refused: owner-only\n"
        "            return common(t)\n",
        SCRIPT,
        id="an owner-only callable an alternative of a class pattern binds",
    ),
    pytest.param(
        "def f(t):\n    match t:\n        case [object(commonpath=common)]:\n            return common\n"
        "        case {'k': object(commonpath=common)}:\n            return common\n"
        "        case object(object(commonpath=common)):\n            return common\n",
        SCRIPT,
        id="a sequence's, a mapping's, and a positional pattern's keyword, which read no subject's attribute",
    ),
    pytest.param(
        "def f(fix=getattr(sys.stdout, 'reconfigure')):\n    fix(encoding='cp1252')  # refused: console\n",
        # A tool, which the console policy reads whatever its folder holds, as it reads a skill's scripts beside its
        # SKILL.md.
        "tools/alpha.py",
        id="a stream's reconfigure as a parameter's default",
    ),
    pytest.param(
        "def close(handle, lib=ctypes.WinDLL('kernel32')):\n    return lib.CloseHandle(handle)  # refused: ctypes\n",
        CTYPES_OWNER,
        id="a library loaded as a parameter's default, inside a ctypes owner",
    ),
    pytest.param(
        "def f(t):\n    match os.path:\n        case object(commonpath=common) as p:  # refused: owner-only\n"
        "            return common(t), p\n",
        SCRIPT,
        id="an owner-only callable a captured class pattern binds",
    ),
    pytest.param(
        "KIND = 'x'\n\n\ndef f(p):\n    p.add_argument('--x', type=KIND())  # refused: policed\n",
        SCRIPT,
        id="a literal-bound constant called as a type",
    ),
    pytest.param(
        "def f(t):\n    match os.path:\n        case object(commonpath=common):  # refused: owner-only\n"
        "            return common(t)\n",
        SCRIPT,
        id="an owner-only callable a class pattern binds",
    ),
    pytest.param(
        "def f(t):\n    match builtins:  # refused: indirection\n"
        "        case object(getattr=look):  # refused: indirection\n            return look(t, 'x')\n",
        SCRIPT,
        id="a name lookup a class pattern binds",
    ),
    pytest.param(
        "def f(t):\n    match t:\n        case object(__dict__=namespace):  # refused: indirection\n"
        "            return namespace\n",
        SCRIPT,
        id="a namespace a class pattern binds",
    ),
    pytest.param(
        "def f(t):\n    match os:  # refused: indirection\n"
        "        case object(path=object(commonpath=common)):  # refused: owner-only\n"
        "            return common(t)\n",
        SCRIPT,
        id="an owner-only callable a nested class pattern binds",
    ),
    pytest.param(
        "def f(p, cfg):\n    options = {}\n    options.update(cfg)\n"
        "    p.add_argument('--timeout', **options)  # refused: policed\n",
        SCRIPT,
        id="an update a ** cannot read",
    ),
    pytest.param(
        "def f(p, cfg):\n    p.add_argument('--timeout', **{**cfg})  # refused: policed\n",
        SCRIPT,
        id="a ** of a spread",
    ),
    pytest.param(
        "def f(p, cfg):\n    p.add_argument('--timeout', **(cfg | {}))  # refused: policed\n",
        SCRIPT,
        id="a ** of a union",
    ),
    pytest.param(
        "def f(t, s):\n    for chunk in json.JSONEncoder().iterencode(t):  # refused: owner-only\n"
        "        s.write(chunk)\n",
        SCRIPT,
        id="encoder text a loop takes",
    ),
    pytest.param(
        "OPTION = '--timeout'\n\n\ndef f(p):\n    p.add_argument(OPTION, type=float)  # refused: policed\n",
        SCRIPT,
        id="an option string held in a name",
    ),
    pytest.param(
        "def f(t):\n    m = json  # refused: indirection\n    return m.loads(t)  # refused: owner-only\n",
        SCRIPT,
        id="a module bound to a local name",
    ),
    pytest.param(
        # The owner-only rule reads the lookup too, as every policy reads the one catalogue of lookups by name.
        "def f(t):\n    return operator.attrgetter('loads')(json)(t)  # refused: indirection, owner-only\n",
        SCRIPT,
        id="an attrgetter of a parser",
    ),
    pytest.param(
        "def f():\n"
        "    object.__getattribute__(sys.stdout, 'reconfigure')(encoding='utf-8')  # refused: indirection, console\n",
        SCRIPT,
        id="a stream reconfigured through __getattribute__",
    ),
    pytest.param(
        "def f(name):\n    operator.attrgetter(name)(sys.stdout)(encoding='utf-8')  # refused: indirection, console\n",
        SCRIPT,
        id="a stream reconfigured through a computed attrgetter",
    ),
    pytest.param(
        "def f(p):\n    p.add_argument('--timeout', type=getattr(builtins, 'float'))  # refused: policed\n",
        SCRIPT,
        id="a getattr of a builtin as a type",
    ),
    pytest.param(
        "KIND = getattr(builtins, 'float')\n\n\ndef f(p):\n"
        "    p.add_argument('--timeout', type=KIND)  # refused: policed\n",
        SCRIPT,
        id="a module-level getattr of a builtin as a type",
    ),
    pytest.param(
        "KIND = float\n\n\ndef f(p):\n    p.add_argument('--timeout', type=KIND)  # refused: policed, time-option\n",
        SCRIPT,
        id="a module-level alias of a builtin as a type",
    ),
    pytest.param(
        "WAIT = float('inf')\n\n\ndef f(p):\n"
        "    p.add_argument('--wait', type=seconds_option.positive_seconds, default=WAIT)  # refused: policed\n",
        SCRIPT,
        id="a time option's default bound to a call",
    ),
    pytest.param(
        "WAIT = 30\n\n\ndef f(p):\n"
        "    p.add_argument('--wait', type=seconds_option.positive_seconds, default=WAIT)\n"
        "    p.add_argument('--count', type=whole_number.argument(1, WAIT), default=WAIT)\n",
        SCRIPT,
        id="a literal-bound constant, read",
    ),
    pytest.param(
        "async def f(loop):\n    return await loop.subprocess_exec('git')  # refused: owner-only\n",
        SCRIPT,
        id="an event loop's subprocess_exec",
    ),
    pytest.param(
        "async def f(loop, options):\n"
        "    return await loop.subprocess_shell('git', **options)  # refused: owner-only, policed\n",
        SCRIPT,
        id="a ** into an event loop's subprocess_shell",
    ),
]


@pytest.mark.parametrize(("body", "path"), SUPERSEDED_RESOLVER_ROWS)
def test_each_spelling_the_resolver_did_not_follow_is_refused_at_the_source(body: str, path: str) -> None:
    for label, (refused, marked) in crossed_rows(body, path).items():
        assert (label, refused) == (label, marked)


RESTRICTING_POLICIES = [
    pytest.param(python_checks.indirection_problems, id="rule 1"),
    pytest.param(python_checks.owner_only_problems, id="rule 2"),
    pytest.param(python_checks.policed_call_problems, id="rule 3"),
]
RESTRICTING_POLICY_NAMES: dict[Callable[[Path, list[Path]], list[str]], str] = {
    python_checks.indirection_problems: "indirection",
    python_checks.owner_only_problems: "owner-only",
    python_checks.policed_call_problems: "policed-call",
}


@pytest.mark.parametrize("policy", RESTRICTING_POLICIES)
@pytest.mark.parametrize(
    "content",
    [pytest.param(b"def f(:\n", id="not Python"), pytest.param(b"x = '\xff\xfe'\n", id="not UTF-8")],
)
def test_each_restricting_policy_names_a_module_it_cannot_read(
    policy: Callable[[Path, list[Path]], list[str]], content: bytes
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        module = root / "skills" / "alpha" / "scripts" / "alpha.py"
        module.parent.mkdir(parents=True)
        module.write_bytes(content)
        problems = policy(root, [module])
    assert len(problems) == 1, problems
    assert problems[0].startswith("skills/alpha/scripts/alpha.py "), problems


@pytest.mark.parametrize("policy", RESTRICTING_POLICIES)
def test_each_restricting_policy_refuses_a_listing_with_no_module_to_read(
    policy: Callable[[Path, list[Path]], list[str]],
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        assert policy(root, []) == [
            f"no non-test Python module under the claim roots was read, so the {RESTRICTING_POLICY_NAMES[policy]} "
            "policy could not judge anything"
        ]


# The foreign function a ctypes library hands out by item lookup is refused, inside the owners too.
def test_ctypes_policy_refuses_a_foreign_function_reached_by_subscript() -> None:
    body = (
        "from ctypes import wintypes\n\n\ndef f(t):\n    kernel32 = ctypes.WinDLL('kernel32')\n"
        "    function = kernel32.OpenProcess\n    function.argtypes = [wintypes.DWORD]\n"
        "    function.restype = wintypes.HANDLE\n    return kernel32['OpenProcess'](t)  # read\n"
    )
    refused, marked = restricted_rows(
        python_checks.ctypes_declaration_problems, body, "skills/ejryan89-skill-core/scripts/job_tree.py"
    )
    assert refused == marked


# A library a base class binds in another module is held in the module that subclasses it, through one import or
# through a base of a base, so a subclass's read of it is refused as a same-module one is.
CTYPES_BASE_OWNER = """import ctypes
from ctypes import wintypes


class Handles:
    def __init__(self):
        self.lib = ctypes.WinDLL("kernel32")
        self.lib.CloseHandle.argtypes = [wintypes.HANDLE]
        self.lib.CloseHandle.restype = wintypes.BOOL
        self.name = "kernel32"

    def close(self, handle):
        return self.lib.CloseHandle(handle)
"""


@pytest.mark.parametrize(
    ("modules", "refused"),
    [
        pytest.param(
            {
                "skills/alpha/scripts/alpha.py": "from job_tree import Handles\n\n\nclass B(Handles):\n"
                "    def open(self, pid):\n        return self.lib.OpenProcess(pid)\n"
            },
            ["skills/alpha/scripts/alpha.py:6"],
            id="a base imported by name",
        ),
        pytest.param(
            {
                "skills/alpha/scripts/alpha.py": "import job_tree\n\n\nclass B(job_tree.Handles):\n"
                "    def open(self, pid):\n        return self.lib.OpenProcess(pid)\n"
            },
            ["skills/alpha/scripts/alpha.py:6"],
            id="a base read off its imported module",
        ),
        pytest.param(
            {
                "skills/alpha/scripts/middle.py": (
                    "from job_tree import Handles\n\n\nclass Middle(Handles):\n    pass\n"
                ),
                "skills/alpha/scripts/alpha.py": "from middle import Middle\n\n\nclass B(Middle):\n"
                "    def open(self, pid):\n        return self.lib.OpenProcess(pid)\n",
            },
            ["skills/alpha/scripts/alpha.py:6"],
            id="a base of a base, each in its own module",
        ),
        pytest.param(
            {
                "skills/alpha/scripts/layers.py": (
                    "from job_tree import Handles\n\n\nclass Base(Handles):\n    pass\n\n\n"
                    "class Middle(Base):\n    pass\n"
                ),
                "skills/alpha/scripts/alpha.py": "from layers import Middle\n\n\nclass B(Middle):\n"
                "    def open(self, pid):\n        return self.lib.OpenProcess(pid)\n",
            },
            ["skills/alpha/scripts/alpha.py:6"],
            id="a chain of bases inside the other module",
        ),
        pytest.param(
            {
                "tools/owner.py": CTYPES_BASE_OWNER,
                "skills/alpha/scripts/alpha.py": "from tools.owner import Handles\n\n\nclass B(Handles):\n"
                "    def open(self, pid):\n        return self.lib.OpenProcess(pid)\n",
            },
            ["skills/alpha/scripts/alpha.py:6"],
            id="a base imported from a package's module",
        ),
        pytest.param(
            {
                "skills/alpha/scripts/middle.py": "from job_tree import Handles\n",
                "skills/alpha/scripts/alpha.py": "from middle import Handles\n\n\nclass B(Handles):\n"
                "    def open(self, pid):\n        return self.lib.OpenProcess(pid)\n",
            },
            ["skills/alpha/scripts/alpha.py:6"],
            id="a base a third module only re-exports",
        ),
        pytest.param(
            {
                "skills/alpha/scripts/middle.py": "import job_tree\n\nRenamed = job_tree.Handles\n",
                "skills/alpha/scripts/alpha.py": "import middle\n\n\nclass B(middle.Renamed):\n"
                "    def open(self, pid):\n        return self.lib.OpenProcess(pid)\n",
            },
            ["skills/alpha/scripts/alpha.py:6"],
            id="a base a third module binds to another name",
        ),
        pytest.param(
            {
                "skills/alpha/scripts/nested.py": "import ctypes\n\n\nclass Outer:\n    class Handles:\n"
                "        def __init__(self):\n            self.lib = ctypes.WinDLL('kernel32')\n",
                "skills/alpha/scripts/middle.py": "from nested import Outer\n",
                "skills/alpha/scripts/alpha.py": "import middle\n\n\nclass B(middle.Outer.Handles):\n"
                "    def open(self, pid):\n        return self.lib.OpenProcess(pid)\n",
            },
            ["skills/alpha/scripts/alpha.py:6"],
            id="a nested class of a re-exported class",
        ),
        pytest.param(
            {
                "tools/kit/__init__.py": CTYPES_BASE_OWNER,
                "skills/alpha/scripts/alpha.py": "from kit import Handles\n\n\nclass B(Handles):\n"
                "    def open(self, pid):\n        return self.lib.OpenProcess(pid)\n",
            },
            ["skills/alpha/scripts/alpha.py:6"],
            id="a base a package's __init__ defines",
        ),
        pytest.param(
            {
                "skills/alpha/scripts/first.py": "from second import Thing\n",
                "skills/alpha/scripts/second.py": "from first import Thing\n",
                "skills/alpha/scripts/alpha.py": "from first import Thing\n\n\nclass B(Thing):\n"
                "    def open(self, pid):\n        return self.lib\n",
            },
            [],
            id="a cycle of re-exports",
        ),
        pytest.param(
            {
                "skills/alpha/scripts/middle.py": "from job_tree import close\n",
                "skills/alpha/scripts/alpha.py": "from middle import close\n\n\nclass B(close):\n"
                "    def open(self, pid):\n        return self.lib\n",
            },
            [],
            id="a re-export of a name no module defines as a class",
        ),
        pytest.param(
            {
                "skills/alpha/scripts/nested.py": "import ctypes\n\n\nclass Outer:\n    class Handles:\n"
                "        def __init__(self):\n            self.lib = ctypes.WinDLL('kernel32')\n",
                "skills/alpha/scripts/alpha.py": "from nested import Outer\n\n\nclass B(Outer.Handles):\n"
                "    def open(self, pid):\n        return self.lib.OpenProcess(pid)\n",
            },
            ["skills/alpha/scripts/alpha.py:6"],
            id="a nested class as the base",
        ),
        pytest.param(
            {
                "skills/alpha/scripts/alpha.py": "from job_tree import Handles\n\n\nclass Other:\n    pass\n\n\n"
                "class B(Handles, Other):\n    def open(self, pid):\n        return self.lib.OpenProcess(pid)\n"
            },
            ["skills/alpha/scripts/alpha.py:10"],
            id="the library's base before another",
        ),
        pytest.param(
            {
                "skills/alpha/scripts/alpha.py": "from job_tree import Handles\n\n\nclass B(Handles):\n"
                "    def label(self):\n        return self.name\n"
            },
            [],
            id="an attribute the base binds to no library",
        ),
        pytest.param(
            {
                "skills/alpha/scripts/alpha.py": "from elsewhere import Thing\n\n\nclass B(Thing):\n"
                "    def open(self, pid):\n        return self.lib\n"
            },
            [],
            id="a base from a module the policy does not read",
        ),
        pytest.param(
            {
                "skills/alpha/scripts/first.py": "from second import B\n\n\nclass A(B):\n    pass\n",
                "skills/alpha/scripts/second.py": "from first import A\n\n\nclass B(A):\n    def f(self):\n"
                "        return self.lib\n",
            },
            [],
            id="a cycle of bases across modules",
        ),
        pytest.param(
            {
                "skills/alpha/scripts/alpha.py": "from job_tree import Other\n\n\nclass B(Other):\n"
                "    def open(self, pid):\n        return self.lib\n"
            },
            [],
            id="a base the other module does not define",
        ),
    ],
)
def test_ctypes_policy_refuses_a_library_a_base_class_binds_in_another_module(
    modules: dict[str, str], refused: list[str]
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"skills/ejryan89-skill-core/scripts/job_tree.py": CTYPES_BASE_OWNER, **modules})
        found = python_checks.ctypes_declaration_problems(root, sorted(root.rglob("*.py")))
    assert [problem.split(" ", 1)[0] for problem in found] == refused
    assert all("other than through the class that binds it" in problem for problem in found), found


# The levels of a chain each test below reads, every level reached two ways.
TWO_WAY_LEVELS = 16


def _counting(owner: type, method: str, limit: int, what: str) -> Callable[..., Any]:
    """A stand-in for a reader's method that counts its calls and fails once they pass `limit`."""
    original = getattr(owner, method)
    calls = [0]

    def counted(*args: Any, **kwargs: Any) -> Any:
        calls[0] += 1
        if calls[0] > limit:
            raise AssertionError(f"the ctypes policy read {what} more than {limit} times")
        return original(*args, **kwargs)

    return counted


def test_ctypes_policy_reads_each_class_of_a_diamond_of_bases_once() -> None:
    # Each level is two classes over the class before, joined again by the next. A walk that kept a set of the classes
    # on each path read a class once for every path to it, two to the power of the levels; one set for each question
    # reads each class once, so each class's question reads at most every class.
    levels = "".join(
        f"class L{level}(C{level - 1}):\n    pass\n\n\nclass R{level}(C{level - 1}):\n    pass\n\n\n"
        f"class C{level}(L{level}, R{level}):\n    pass\n\n\n"
        for level in range(1, TWO_WAY_LEVELS + 1)
    )
    source = (
        f"from job_tree import Handles\n\n\nclass C0(Handles):\n    pass\n\n\n{levels}"
        f"class Last(C{TWO_WAY_LEVELS}):\n    def open(self, pid):\n        return self.lib.OpenProcess(pid)\n"
    )
    classes = 3 * TWO_WAY_LEVELS + 3
    counted = _counting(python_checks._InheritedLibraries, "bound", classes * classes, "a class")
    with (
        tempfile.TemporaryDirectory() as temporary,
        mock.patch.object(python_checks._InheritedLibraries, "bound", counted),
    ):
        root = Path(temporary)
        write_fixture_tree(
            root,
            {
                "skills/ejryan89-skill-core/scripts/job_tree.py": CTYPES_BASE_OWNER,
                "skills/alpha/scripts/alpha.py": source,
            },
        )
        found = python_checks.ctypes_declaration_problems(root, sorted(root.rglob("*.py")))
    assert [problem.split(" ", 1)[0] for problem in found] == [
        f"skills/alpha/scripts/alpha.py:{source.splitlines().index('    def open(self, pid):') + 2}"
    ]


def test_ctypes_policy_reads_each_module_of_a_two_way_re_export_chain_once() -> None:
    # Two modules of each name re-export the class from the name before, so a module's name reaches both. A walk
    # that kept a set of the names on each path read a module once for every path to it, two to the power of the
    # levels; one set for each question reads each module's name once.
    modules = {
        f"skills/{side}/scripts/m{level}.py": f"from m{level - 1} import Handles\n"
        for level in range(1, TWO_WAY_LEVELS + 1)
        for side in ("alpha", "beta")
    }
    user = (
        f"from m{TWO_WAY_LEVELS} import Handles\n\n\nclass B(Handles):\n"
        "    def open(self, pid):\n        return self.lib.OpenProcess(pid)\n"
    )
    counted = _counting(python_checks._ClassBases, "reached", 4 * TWO_WAY_LEVELS, "a re-exported name")
    with (
        tempfile.TemporaryDirectory() as temporary,
        mock.patch.object(python_checks._ClassBases, "reached", counted),
    ):
        root = Path(temporary)
        write_fixture_tree(
            root,
            {
                "skills/alpha/scripts/m0.py": CTYPES_BASE_OWNER,
                "skills/beta/scripts/m0.py": CTYPES_BASE_OWNER,
                **modules,
                "skills/gamma/scripts/user.py": user,
            },
        )
        found = python_checks.ctypes_declaration_problems(root, sorted(root.rglob("*.py")))
    assert [problem.split(" ", 1)[0] for problem in found] == ["skills/gamma/scripts/user.py:6"]


def test_ctypes_policy_names_a_module_it_cannot_read() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"skills/alpha/scripts/alpha.py": "def broken(:\n"})
        found = python_checks.ctypes_declaration_problems(root, sorted(root.rglob("*.py")))
    assert [problem.startswith("skills/alpha/scripts/alpha.py") for problem in found] == [True], found


@pytest.mark.parametrize(
    ("policy", "allowance", "body"),
    [
        pytest.param(python_checks.indirection_problems, "INDIRECTION_ALLOWED", "    return vars(t)\n", id="rule 1"),
        pytest.param(python_checks.owner_only_problems, "OWNER_ONLY_ALLOWED", "    return json.dumps\n", id="rule 2"),
        pytest.param(
            python_checks.policed_call_problems, "POLICED_CALL_ALLOWED", "    t.add_argument('--x', **t)\n", id="rule 3"
        ),
    ],
)
def test_indirection_policies_take_a_sanction_and_report_a_stale_one(
    policy: Callable[[Path, list[Path]], list[str]], allowance: str, body: str
) -> None:
    source = (
        f"{allowance} = {{'kept': 'a reason', 'stale': 'a reason'}}\n\n\ndef kept(t):\n{body}\n\n\ndef bare(t):\n{body}"
    )
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"skills/alpha/scripts/alpha.py": RESTRICTED_IMPORTS + source})
        found = policy(root, sorted(root.rglob("*.py")))
    bare = (RESTRICTED_IMPORTS + source).splitlines().index("def bare(t):") + 2
    assert [problem.split(" ", 1)[0] for problem in found] == [
        f"skills/alpha/scripts/alpha.py:{bare}",
        "skills/alpha/scripts/alpha.py:",
    ]
    assert f"{allowance} allows stale" in found[1]


def test_indirection_catalogues_hold_each_construct() -> None:
    # Pinned against literals, not the constants under test.
    assert {
        "getattr",
        "setattr",
        "delattr",
        "hasattr",
        "builtins.getattr",
        "builtins.setattr",
        "builtins.delattr",
        "builtins.hasattr",
    } == set(validation_support.NAME_LOOKUPS)
    assert {
        "vars",
        "globals",
        "locals",
        "eval",
        "exec",
        "builtins.vars",
        "builtins.globals",
        "builtins.locals",
        "builtins.eval",
        "builtins.exec",
        "__import__",
        "builtins.__import__",
        "__builtins__",
        "importlib.import_module",
        "importlib.__import__",
        "importlib.reload",
        "importlib.util.spec_from_file_location",
        "importlib.util.module_from_spec",
        "importlib.machinery.SourceFileLoader",
        "runpy.run_path",
        "runpy.run_module",
        "pkgutil.resolve_name",
        "operator.attrgetter",
        "operator.methodcaller",
        "inspect.getattr_static",
        "inspect.getmembers",
        "inspect.getmembers_static",
        "inspect.currentframe",
        "sys._getframe",
        "sys.modules",
        *STANDARD_RESOLVERS,
    } == set(validation_support.INDIRECTION_CALLABLES)
    assert {
        "__dict__",
        "__getattribute__",
        "__getattr__",
        "__setattr__",
        "__delattr__",
        "__globals__",
        "__builtins__",
        "f_globals",
        "f_locals",
        "f_builtins",
        "__subclasses__",
        "entry_points",
    } == set(validation_support.INDIRECTION_ATTRIBUTES)
    assert {"__getattr__", "__getattribute__"} == set(validation_support.LOOKUP_HOOKS)
    assert {"skills/ejryan89-skill-core/scripts/ctypes_bindings.py"} == set(python_checks.CTYPES_OWNERS)
    owners = python_checks.OWNER_ONLY_NAMES
    bindings = {"skills/ejryan89-skill-core/scripts/ctypes_bindings.py"}
    for name in (
        "ctypes.WinDLL",
        "ctypes.Structure",
        "ctypes.wintypes.FILETIME",
        "ctypes.wintypes.LPFILETIME",
        "ctypes.get_last_error",
        "ctypes.FormatError",
        "ctypes.CFUNCTYPE",
        "ctypes.ARRAY",
        "ctypes.create_string_buffer",
        "ctypes.create_unicode_buffer",
        "_ctypes.dlopen",
        "_ctypes.Structure",
    ):
        assert bindings == set(owners[name]), name
    assert (
        {"skills/ejryan89-skill-core/scripts/json_writer.py"} == set(owners["json.dumps"]) == set(owners["json.dump"])
    )
    assert {"skills/ejryan89-skill-core/scripts/bounded_process.py"} == set(owners["subprocess.run"])
    assert {"skills/ejryan89-skill-core/scripts/path_containment.py"} == set(owners["os.path.commonpath"])
    reader = {"skills/ejryan89-skill-core/scripts/json_reader.py"}
    assert reader == set(owners["json.loads"]) == set(owners["json.load"]) == set(owners["json.JSONDecoder"])


class SiblingImportFixtures(unittest.TestCase):
    def test_a_dotted_import_is_a_sibling_import_when_its_first_part_is_a_module_beside_it(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            write_fixture_tree(folder, {"helper.py": "", "sub.py": "", "test_a.py": "import helper.sub\n"})
            source = folder / "test_a.py"
            self.assertTrue(python_checks.imports_a_sibling(source, ast.parse(source.read_text(encoding="utf-8"))))
            # Only the first part names the sibling: a later part beside the module is no sibling import.
            source.write_text("import other.sub\n", encoding="utf-8")
            self.assertFalse(python_checks.imports_a_sibling(source, ast.parse(source.read_text(encoding="utf-8"))))

    def test_a_folder_named_like_a_module_beside_it_is_no_sibling_never_a_refusal(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            write_fixture_tree(folder, {"helper.py/notes.txt": "", "test_a.py": "import helper\n"})
            source = folder / "test_a.py"
            self.assertFalse(python_checks.imports_a_sibling(source, ast.parse(source.read_text(encoding="utf-8"))))


# Each splitlines() the line-split policy refuses, each split at "\n" of a file read with its CRs kept, and each form
# it passes, by a source whose refused lines end in `# read`.
DECODED = "path.read_bytes().decode('utf-8')"
LINE_SPLIT_FORMS = [
    pytest.param("def f(text):\n    return text.splitlines()  # read\n", id="splitlines bound"),
    pytest.param("def f(text):\n    return text.splitlines(keepends=True)  # read\n", id="splitlines keeping ends"),
    pytest.param("def f(text):\n    return str.splitlines(text)  # read\n", id="splitlines unbound"),
    pytest.param("def f(path):\n    return path.read_text().splitlines()  # read\n", id="splitlines of a file"),
    pytest.param("def f(result):\n    return result.stdout.splitlines()  # read\n", id="splitlines of output"),
    pytest.param(f"def f(path):\n    return {DECODED}.split('\\n')  # read\n", id="decoded bytes split at LF"),
    pytest.param(
        "def f(path):\n    return path.read_text(newline='').split('\\n')  # read\n",
        id="a file read with its line ends kept split at LF",
    ),
    pytest.param(
        "def f(path, end):\n    return path.read_text(newline=end).split('\\n')  # read\n",
        id="a file read with a newline the policy cannot settle split at LF",
    ),
    pytest.param(
        "def f(path):\n    return path.read_text('utf-8', None, '').split('\\n')  # read\n",
        id="a file read with its line ends kept by position split at LF",
    ),
    pytest.param(f"def f(path):\n    return {DECODED}.rsplit('\\n', 1)  # read\n", id="decoded bytes rsplit at LF"),
    pytest.param(f"def f(path):\n    return {DECODED}.split(sep='\\n')  # read\n", id="LF given by keyword"),
    pytest.param(f"def f(path):\n    return str.split({DECODED}, '\\n')  # read\n", id="split unbound"),
    *(
        pytest.param(f"def f(path):\n    return {DECODED}.{method}('x').split('\\n')  # read\n", id=f"through {method}")
        for method in ("strip", "lstrip", "rstrip", "removeprefix", "removesuffix")
    ),
    pytest.param(
        "def f(text):\n    return text.replace('\\r\\n', '\\n').split('\\n')  # read\n", id="CRLF made LF alone"
    ),
    pytest.param(
        f"def f(path):\n    text = {DECODED}\n    return text.split('\\n')  # read\n", id="a name bound to a file"
    ),
    pytest.param(
        f"def f(path):\n    text: str = {DECODED}\n    return text.split('\\n')  # read\n",
        id="a name annotated and bound to a file",
    ),
    pytest.param(
        f"def f(path):\n    if (text := {DECODED}):\n        return text.split('\\n')  # read\n",
        id="a name an assignment expression binds to a file",
    ),
    pytest.param(
        "LINE_SPLIT_ALLOWED = {'g': 'a reason'}\n\n\ndef f(text):\n    return text.splitlines()  # read\n\n\n"
        "def g(text):\n    return text.splitlines()\n",
        id="a split outside the scope the allowance names",
    ),
    pytest.param("def f():\n    return b'a\\nb'.splitlines()\n", id="splitlines of a bytes literal passes"),
    pytest.param("def f(path):\n    return path.read_bytes().splitlines()\n", id="splitlines of read_bytes passes"),
    pytest.param("def f(text):\n    return text.encode().splitlines()\n", id="splitlines of encode passes"),
    pytest.param("def f(value):\n    return bytes(value).splitlines()\n", id="splitlines of bytes() passes"),
    pytest.param("def f(text):\n    return text.split('\\n')\n", id="a parameter split at LF passes"),
    # read_text reads with universal newlines, so a lone CR and a CRLF come back as the line feed it splits at.
    pytest.param("def f(path):\n    return path.read_text().split('\\n')\n", id="read_text split at LF passes"),
    pytest.param(
        "def f(path):\n    return path.read_text(newline=None).split('\\n')\n",
        id="read_text given newline None split at LF passes",
    ),
    pytest.param(
        "def f(path):\n    return path.read_text('utf-8', None, None).split('\\n')\n",
        id="read_text given newline None by position split at LF passes",
    ),
    # Named unbound on its class, read_text takes the path first, so each other argument sits one slot later.
    pytest.param(
        "from pathlib import Path\n\n\ndef f(path):\n"
        "    return Path.read_text(path, 'utf-8', None, '').split('\\n')  # read\n",
        id="read_text unbound, keeping every line end by position",
    ),
    pytest.param(
        "from pathlib import Path\n\n\ndef f(path):\n"
        "    text = Path.read_text(path, 'utf-8', None, '')\n    return text.split('\\n')  # read\n",
        id="a name bound to read_text unbound, keeping every line end by position",
    ),
    pytest.param(
        "from pathlib import Path\n\n\ndef f(path):\n    return Path.read_text(path, 'utf-8', 'strict').split('\\n')\n",
        id="read_text unbound, given errors and no newline, split at LF passes",
    ),
    pytest.param(
        "def f(output):\n    return output.decode('utf-8').split('\\n')\n", id="a program's output decoded passes"
    ),
    pytest.param(f"def f(path):\n    return {DECODED}.split(',')\n", id="a file split at another separator passes"),
    pytest.param(
        f"def f(path):\n    text = {DECODED}\n    return text\n\n\ndef g(text):\n    return text.split('\\n')\n",
        id="a name another scope binds to a file passes",
    ),
    pytest.param("def f(text):\n    return text.replace('a', '\\n').split('\\n')\n", id="another replace passes"),
]


@pytest.mark.parametrize("source", LINE_SPLIT_FORMS)
def test_line_split_policy_refuses_each_split_its_comment_names_and_passes_the_rest(source: str) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"skills/alpha/scripts/alpha.py": source})
        found = python_checks.line_split_problems(root, sorted(root.rglob("*.py")))
    lines = [number for number, text in enumerate(source.split("\n"), 1) if text.endswith("# read")]
    assert [problem.split(" ", 1)[0] for problem in found] == [f"skills/alpha/scripts/alpha.py:{n}" for n in lines]


FRONTMATTER_TEXT_FORMS = [
    # Each line ending "# read" is refused: universal newlines would make a lone CR a line feed before the reader
    # could refuse it.
    pytest.param(
        "import frontmatter\n\n\ndef f(path):\n    return frontmatter.parse(path.read_text(encoding='utf-8'))"
        "  # read\n",
        id="parse of read_text is refused",
    ),
    pytest.param(
        "import frontmatter as fm\n\n\ndef f(path):\n    return fm.document_lines(path.read_text().strip())  # read\n",
        id="document_lines of read_text through an alias and a strip is refused",
    ),
    pytest.param(
        "from frontmatter import document_lines as lines_of\n\n\ndef f(path):\n"
        "    text = path.read_text(encoding='utf-8', newline=None)\n    return lines_of(text)  # read\n",
        id="a name the scope binds to read_text, under an imported alias, is refused",
    ),
    pytest.param(
        "import frontmatter\n\n\ndef f(path):\n    text: str = path.read_text()\n"
        "    return frontmatter.parse(text)  # read\n",
        id="a name an annotated assignment binds to read_text is refused",
    ),
    pytest.param(
        "import frontmatter\n\n\ndef f(path):\n    if text := path.read_text():\n"
        "        return frontmatter.document_lines(text)  # read\n    return None\n",
        id="a name an assignment expression binds to read_text is refused",
    ),
    pytest.param(
        "import frontmatter\n\n\ndef f(path):\n    return frontmatter.parse(path.read_text('utf-8', None, None))"
        "  # read\n",
        id="read_text given newline None by position is refused",
    ),
    pytest.param(
        "import frontmatter\nfrom pathlib import Path\n\n\ndef f(path):\n"
        "    return frontmatter.parse(Path.read_text(path, 'utf-8', 'strict'))  # read\n",
        id="read_text unbound, given errors and no newline, is refused",
    ),
    pytest.param(
        "import frontmatter\nfrom pathlib import Path\n\n\ndef f(path):\n"
        "    text = Path.read_text(path, 'utf-8', 'strict')\n    return frontmatter.parse(text)  # read\n",
        id="a name bound to read_text unbound, given errors and no newline, is refused",
    ),
    pytest.param(
        "import frontmatter\nfrom pathlib import Path\n\n\ndef f(path):\n"
        "    return frontmatter.parse(Path.read_text(path, 'utf-8', None, ''))\n",
        id="read_text unbound, keeping every line end by position, passes",
    ),
    pytest.param(
        "import frontmatter\n\n\ndef f(path, given):\n    return frontmatter.parse(path.read_text(**given))  # read\n",
        id="read_text given arguments the policy cannot see is refused",
    ),
    # Each passes: text read as written, or not traced to a file.
    pytest.param(
        "import frontmatter\n\n\ndef f(path):\n    return frontmatter.parse(frontmatter.document_text(path))\n",
        id="document_text passes",
    ),
    pytest.param(
        "import frontmatter\n\n\ndef f(path):\n    return frontmatter.parse(path.read_bytes().decode('utf-8'))\n",
        id="read_bytes decoded passes",
    ),
    pytest.param(
        "import frontmatter\n\n\ndef f(path):\n    return frontmatter.parse(path.read_text(newline=''))\n",
        id="read_text keeping every line end passes",
    ),
    pytest.param(
        "import frontmatter\n\n\ndef f(path):\n    return frontmatter.parse(path.read_text('utf-8', None, ''))\n",
        id="read_text keeping every line end by position passes",
    ),
    pytest.param(
        "import frontmatter\n\n\ndef f(path):\n    return frontmatter.read(path)\n", id="read of a path passes"
    ),
    pytest.param(
        "import other\n\n\ndef f(path):\n    return other.parse(path.read_text())\n",
        id="another module's parse passes",
    ),
    pytest.param(
        "import frontmatter\n\n\ndef f(path):\n    text = path.read_text()\n    return text\n\n\ndef g(text):\n"
        "    return frontmatter.parse(text)\n",
        id="a name another scope binds passes",
    ),
]


@pytest.mark.parametrize("source", FRONTMATTER_TEXT_FORMS)
def test_frontmatter_text_policy_refuses_each_universal_read_and_passes_the_rest(source: str) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"skills/alpha/scripts/alpha.py": source}, newline="\n")
        found = python_checks.frontmatter_text_problems(root, sorted(root.rglob("*.py")))
    lines = [number for number, text in enumerate(source.split("\n"), 1) if text.endswith("# read")]
    assert [problem.split(" ", 1)[0] for problem in found] == [f"skills/alpha/scripts/alpha.py:{n}" for n in lines]


def test_frontmatter_text_policy_names_the_reader_and_the_remedy() -> None:
    source = "import frontmatter\n\n\ndef f(path):\n    return frontmatter.parse(path.read_text())\n"
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"tools/alpha.py": source}, newline="\n")
        found = python_checks.frontmatter_text_problems(root, sorted(root.rglob("*.py")))
    assert found == [
        "tools/alpha.py:5 hands frontmatter.parse text read_text() read with universal newlines, which turn a lone CR "
        "into a line feed before the reader can refuse it; read the file with frontmatter.document_text"
    ]


def test_line_split_policy_names_each_remedy_and_skips_text_lines_itself() -> None:
    source = "def f(text, path):\n    return text.splitlines(), path.read_bytes().decode().split('\\n')\n"
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(
            root,
            {
                "skills/alpha/scripts/alpha.py": source,
                # The one splitter's own module is where splitlines is named, to say why it is not used.
                "skills/ejryan89-skill-core/scripts/text_lines.py": source,
            },
        )
        found = python_checks.line_split_problems(root, sorted(root.rglob("*.py")))
    assert found == [
        "skills/alpha/scripts/alpha.py:2 splits with splitlines(), which also breaks at U+0085, U+2028, U+2029, a "
        "vertical tab, a form feed, and the file, group, and record separators; split a file an author writes with "
        "text_lines.text_lines and a program's output where that program ends a line, with text_lines.program_lines "
        "or git_client.output_lines, or state why in LINE_SPLIT_ALLOWED",
        'skills/alpha/scripts/alpha.py:2 splits a file an author writes, read with its CRs kept, at "\\n" alone, '
        "which misses a lone CR that YAML, CommonMark, and .NET end a line at; split it with text_lines.text_lines, "
        "or state why in LINE_SPLIT_ALLOWED, as for a Bash script, which Bash ends at LF alone",
    ]


def test_line_split_policy_refuses_an_allowance_entry_that_sanctions_nothing() -> None:
    source = "LINE_SPLIT_ALLOWED = {'f': 'a reason'}\n\n\ndef f(text):\n    return text.split('\\n')\n"
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"skills/alpha/scripts/alpha.py": source})
        found = python_checks.line_split_problems(root, sorted(root.rglob("*.py")))
    assert found == [
        "skills/alpha/scripts/alpha.py: LINE_SPLIT_ALLOWED allows f, which holds nothing it sanctions; remove the entry"
    ]


def test_content_errors_policy_reads_a_relative_import_at_any_level_through_the_one_reader() -> None:
    # The policy kept its own reader of relative imports, which read only `from . import`, so `from ..x import y` in a
    # nested package bound nothing; it reads them through validation_support's one reader now.
    tree = ast.parse("from ..readers import read_file\nfrom . import sibling\nfrom ... import outside\n")
    aliases = python_checks._content_aliases(tree, "pkg.sub.mod")
    assert aliases["read_file"] == "pkg.readers.read_file"
    assert aliases["sibling"] == "pkg.sub.sibling"
    assert "outside" not in aliases


WALK_SOURCE = """\
from memoized_walk import MemoizedWalk


def reach(node, edges, seen=frozenset()):
    found = {node}
    for other in edges[node] - seen:
        found |= reach(other, edges, seen | {node})  # walk refused
    return found


def reach_once(node, edges):
    def read(each, walk):
        found = {each}
        for other in edges[each]:
            found |= walk(other)
        return frozenset(found)

    return MemoizedWalk(read, frozenset())(node)


def shared(node, edges, seen):
    seen.add(node)
    for other in edges[node] - seen:
        shared(other, edges, seen)


def once(node, edges, seen=frozenset()):
    return [other for other in edges[node] if other not in seen | {node}]


def left(node, edges, seen):
    return [right(other, edges, seen.union({node})) for other in edges[node]]  # walk refused


def right(node, edges, seen):
    return [left(other, edges, frozenset(seen | {node})) for other in edges[node] if other not in seen]  # walk refused


def annotated(node, edges, seen):
    path: frozenset[str] = seen | {node}
    return [annotated(other, edges, path) for other in edges[node]]  # walk refused


def walrus(node, edges, seen):
    if path := seen | {node}:
        return [walrus(other, edges, path) for other in edges[node]]  # walk refused
    return []


def walrus_in_place(node, edges, seen):
    return [walrus_in_place(other, edges, (path := seen | {node})) for other in edges[node]]  # walk refused


def unpacked(node, edges, seen):
    path, count = seen | {node}, 1
    return [unpacked(child, edges, path) for child in edges[node]]  # walk refused


def copier(node, edges, seen):
    copied = seen.copy()
    copied.add(node)
    return [copier(other, edges, copied) for other in edges[node]]  # walk refused


def keyword(node, edges, seen):
    return [keyword(other, edges, seen=seen | {node}) for other in edges[node]]  # walk refused


class Reader:
    def __init__(self, edges):
        self.edges = edges
        self.following = set()

    @classmethod
    def through_class(cls, node, edges, seen):
        return [cls.through_class(other, edges, seen | {node}) for other in edges[node]]  # walk refused

    def removed(self, node):
        self.following.add(node)
        try:
            return any(self.removed(other) for other in self.edges[node])
        finally:
            self.following.remove(node)  # path set refused

    def text(self, node, followed):
        return [self.text(other, frozenset(followed | {node})) for other in self.edges[node]]  # walk refused

    def returned(self, node, followed):
        reader = Reader(self.edges)
        return [reader.returned(other, {*followed, node}) for other in self.edges[node]]  # walk refused

    def copied(self, node, followed):
        seen = set(followed)
        seen.add(node)
        return [Reader(self.edges).copied(other, frozenset(seen)) for other in self.edges[node]]  # walk refused

    def follow(self, node):
        if node in self.following:
            return False
        self.following.add(node)
        try:
            return any(self._each(other) for other in self.edges[node])
        finally:
            self.following.discard(node)  # path set refused

    def _each(self, node):
        return self.follow(node)

    def other(self, node, followed):
        return [Other().other(child, followed | {node}) for child in self.edges[node]]


class Other:
    def other(self, node, followed):
        return [node, followed]


class PathFinder:
    def paths(self, node, path, seen):
        return [self.paths(other, [*path, other], seen | {other}) for other in path]


WALK_ALLOWED = {"PathFinder.paths": "the answer is the paths; the walk stops once LIMIT paths are kept", "stale": "x"}
"""


def walk_marked(source: str, mark: str) -> list[int]:
    """The numbers of the lines of a source that a trailing comment marks."""
    return [number for number, line in enumerate(source.splitlines(), 1) if line.endswith(f"# {mark}")]


def test_walk_policy_refuses_a_recursion_that_carries_its_visited_set_per_path() -> None:
    alpha = "skills/alpha/scripts/alpha.py"
    found = run_claim_policy(python_checks.walk_problems, "WALK_ALLOWED", WALK_SOURCE, alpha)
    expected = [
        *(f"{alpha}:{line} {python_checks.WALK_REFUSAL}" for line in walk_marked(WALK_SOURCE, "walk refused")),
        *(f"{alpha}:{line} {python_checks.PATH_SET_REFUSAL}" for line in walk_marked(WALK_SOURCE, "path set refused")),
    ]
    stale = f"{alpha}: WALK_ALLOWED allows stale, which holds nothing it sanctions; remove the entry"
    assert sorted(found) == sorted(
        [
            *expected,
            stale,
            "tools/broken.py: WALK_ALLOWED must map each function, class, or assignment to its reason",
        ]
    )
    assert len(walk_marked(WALK_SOURCE, "walk refused")) == 13
    assert len(walk_marked(WALK_SOURCE, "path set refused")) == 2


WALK_CONFORMING = """\
from memoized_walk import MemoizedWalk


def reach(node, edges, seen):
    found = {node}
    seen.add(node)
    for other in edges[node] - seen:
        found |= reach(other, edges, seen)
    return found


def reach_once(node, edges):
    def read(each, walk):
        found = {each}
        for other in edges[each]:
            found |= walk(other)
        return frozenset(found)

    return MemoizedWalk(read, frozenset())(node)


def once(node, edges, seen=frozenset()):
    return [other for other in edges[node] if other not in seen | {node}]


def annotated_shared(node, edges, seen):
    path: set[str] = seen
    path.add(node)
    return [annotated_shared(other, edges, path) for other in edges[node] if other not in path]


def copied_once(node, edges, seen):
    snapshot = seen.copy()
    return snapshot, [copied_once(other, edges, seen) for other in edges[node]]


def keyword_shared(node, edges, seen):
    seen.add(node)
    return [keyword_shared(other, edges, seen=seen) for other in edges[node] if other not in seen]


class Reader:
    def __init__(self):
        self.marks = set()

    def other(self, node, followed):
        return [Other().other(child, followed | {node}) for child in followed]

    @classmethod
    def through_class(cls, node, edges, seen):
        seen.add(node)
        return [cls.through_class(other, edges, seen) for other in edges[node] if other not in seen]

    def removed(self, node, edges):
        self.marks.add(node)
        try:
            return [len(edges[node])]
        finally:
            self.marks.remove(node)


class Other:
    def other(self, node, followed):
        return [node, followed]


class Drained:
    def __init__(self):
        self.done = set()

    def drain(self, node, edges):
        try:
            return [self.drain(other, edges) for other in edges[node]]
        finally:
            self.done.discard(node)


def outer_def(node, edges, seen):
    def again(other):
        return outer_def(other, edges, seen | {node})

    return [again(other) for other in edges[node]]


def outer_lambda(node, edges, seen):
    again = lambda other: outer_lambda(other, edges, seen | {node})
    return [again(other) for other in edges[node]]


def outer_class(node, edges, seen):
    class Again:
        def step(self, other):
            return outer_class(other, edges, seen | {node})

    return [Again().step(other) for other in edges[node]]


class PathFinder:
    def paths(self, node, path, seen):
        return [self.paths(other, [*path, other], seen | {other}) for other in path]


WALK_ALLOWED = {"PathFinder.paths": "the answer is the paths; the walk stops once LIMIT paths are kept"}
"""


def test_walk_policy_passes_the_same_walk_with_a_memo_or_a_walk_allowed_entry() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"tools/walks.py": WALK_CONFORMING})
        assert python_checks.walk_problems(root, sorted(root.rglob("*.py"))) == []


def test_walk_policy_reports_a_listing_with_no_module_to_read() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        assert python_checks.walk_problems(Path(temporary), []) == [
            "no non-test Python module under the claim roots was read, so the walk policy could not judge anything"
        ]


# Chains python_reader takes up to nesting_depth's TREE_DEPTH_LIMIT, each built from its number of links: an attribute
# chain called, a method chain, and nested getattr calls and vars lookups, each called, each of which the reference
# walk the claim policies share follows link by link.
DEEP_CHAINS = {
    "attribute chain": lambda links: "import subprocess\nsubprocess" + ".a" * links + "('git')\n",
    "method chain": lambda links: "import json\nx = json" + ".a()" * links + "\n",
    "nested getattr": lambda links: "import os\nx = " + "getattr(" * links + "os" + ", 'a')" * links + "()\n",
    "nested vars": lambda links: "import os\nx = " + "vars(" * links + "os" + ")['a']" * links + "()\n",
}


def deepest_read(chain: Callable[[int], str]) -> str:
    """The longest of a chain's sources python_reader reads, one link short of the one it refuses."""
    links = 1
    with contextlib.suppress(python_reader.PythonRefused):
        while True:
            python_reader.parse(chain(links + 1))
            links += 1
    return chain(links)


def from_deeper_stack[Value](frames: int, call: Callable[[], Value]) -> Value:
    """call's result, made `frames` frames below this one, as a policy runs below the runner and the suite's own."""
    return call() if frames <= 0 else from_deeper_stack(frames - 1, call)


@pytest.mark.parametrize("chain", DEEP_CHAINS, ids=list(DEEP_CHAINS))
@pytest.mark.parametrize(
    "policy",
    [
        python_checks.json_write_problems,
        python_checks.int_parse_problems,
        python_checks.ctypes_declaration_problems,
        python_checks.time_option_problems,
    ],
    ids=lambda policy: policy.__name__,
)
def test_reference_policies_read_the_deepest_chain_python_reader_takes_without_recursing_per_link(
    chain: str, policy: Callable[[Path, list[Path]], list[str]]
) -> None:
    # The walk once recursed about five frames for each link, past the default recursion limit at a chain python_reader
    # takes; it now enters a chain's links innermost first, a fixed depth for any chain.
    source = deepest_read(DEEP_CHAINS[chain])
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"tools/deep.py": source})
        found = from_deeper_stack(100, lambda: policy(root, sorted(root.rglob("*.py"))))
    assert isinstance(found, list)


# A binding a loop carries back into its own value through a call, which leads the reference walk from a link of a
# chain back to that chain's own value before the link is read.
LOOP_CARRIED = {
    "a call of itself": "for k in keys:\n    obj = obj()\n",
    "an attribute of its call": "for c in z:\n    a = a().x\n",
    "a getattr of its call": "for c in z:\n    a = getattr(a(), 'x')\n",
    "a vars lookup of its call": "for c in z:\n    a = vars(a())['x']\n",
    "in a function": "def f(a, z):\n    for c in z:\n        a = getattr(a(), 'x')\n    return a\n",
}


@pytest.mark.parametrize("source", LOOP_CARRIED.values(), ids=list(LOOP_CARRIED))
@pytest.mark.parametrize(
    "policy",
    [
        python_checks.json_write_problems,
        python_checks.int_parse_problems,
        python_checks.ctypes_declaration_problems,
        python_checks.time_option_problems,
    ],
    ids=lambda policy: policy.__name__,
)
def test_reference_policies_read_a_binding_a_loop_carries_through_a_call_once(
    source: str, policy: Callable[[Path, list[Path]], list[str]]
) -> None:
    # Entering a chain's links first once started the chain again each time a link's read led back to its value.
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"tools/loop.py": source})
        assert policy(root, sorted(root.rglob("*.py"))) == []


# The reference walk's own functions, whose frames on the stack at once measure how deep the walk itself recurses.
REFERENCE_WALK = frozenset({"names", "references", "_value", "_enter", "_read", "_enter_chain", "_lookup_receiver"})
# Chains through each link _ReferenceWalk enters before reading a value, each built from its number of links.
WALKED_CHAINS = {
    **DEEP_CHAINS,
    "getattr then an attribute": lambda links: (
        "import os\nx = " + "getattr(" * links + "os" + ", 'a').b" * links + "()\n"
    ),
    "a call then a subscript": lambda links: "import os\nx = os" + ".f(y)['k']" * links + "()\n",
}


def walk_depth(call: Callable[[], object]) -> int:
    """The most frames of the reference walk's own functions on the stack at once while call runs."""
    depth = deepest = 0

    def profile(frame: Any, event: str, _: object) -> None:
        nonlocal depth, deepest
        if frame.f_code.co_name in REFERENCE_WALK and frame.f_code.co_filename == validation_support.__file__:
            depth += {"call": 1, "return": -1}.get(event, 0)
            deepest = max(deepest, depth)

    sys.setprofile(profile)
    try:
        call()
    finally:
        sys.setprofile(None)
    return deepest


@pytest.mark.parametrize("chain", WALKED_CHAINS, ids=list(WALKED_CHAINS))
def test_reference_walk_recurses_no_deeper_for_the_longest_chain_python_reader_takes_than_for_a_short_one(
    chain: str,
) -> None:
    # Each link the walk enters first is entered by a loop, so a chain's length adds no frame of the walk's own.
    depths = []
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        for source in (WALKED_CHAINS[chain](3), deepest_read(WALKED_CHAINS[chain])):
            write_fixture_tree(root, {"tools/deep.py": source})
            depths.append(walk_depth(lambda: python_checks.json_write_problems(root, sorted(root.rglob("*.py")))))
    assert depths[0] == depths[1], depths


# A policy whose own filter keeps nothing of its listing says it could judge nothing, rather than passing as a clean
# listing does; the file each row lists is one its policy's filter leaves out, and None lists nothing.
@pytest.mark.parametrize(
    ("policy", "kept_out", "line"),
    [
        pytest.param(
            python_checks.ctypes_declaration_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the ctypes declaration policy could not "
            "judge anything",
            id="ctypes declaration",
        ),
        pytest.param(
            python_checks.discarded_result_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the discarded result policy could not judge "
            "anything",
            id="discarded result",
        ),
        pytest.param(
            python_checks.fact_split_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the fact split policy could not judge "
            "anything",
            id="fact split",
        ),
        pytest.param(
            python_checks.gh_limit_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the gh limit policy could not judge anything",
            id="gh limit",
        ),
        pytest.param(
            python_checks.git_answered_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the git answered policy could not judge "
            "anything",
            id="git answered",
        ),
        pytest.param(
            python_checks.git_separator_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the git separator policy could not judge "
            "anything",
            id="git separator",
        ),
        pytest.param(
            python_checks.git_status_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the git status policy could not judge "
            "anything",
            id="git status",
        ),
        pytest.param(
            python_checks.int_parse_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the int parse policy could not judge "
            "anything",
            id="int parse",
        ),
        pytest.param(
            python_checks.json_parse_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the json parse policy could not judge "
            "anything",
            id="json parse",
        ),
        pytest.param(
            python_checks.line_split_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the line split policy could not judge "
            "anything",
            id="line split",
        ),
        pytest.param(
            python_checks.link_test_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the link test policy could not judge "
            "anything",
            id="link test",
        ),
        pytest.param(
            python_checks.option_default_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the option default policy could not judge "
            "anything",
            id="option default",
        ),
        pytest.param(
            python_checks.output_split_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the output split policy could not judge "
            "anything",
            id="output split",
        ),
        pytest.param(
            python_checks.presence_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the presence policy could not judge anything",
            id="presence",
        ),
        pytest.param(
            python_checks.process_environment_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the process environment policy could not "
            "judge anything",
            id="process environment",
        ),
        pytest.param(
            python_checks.reason_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the reason policy could not judge anything",
            id="reason",
        ),
        pytest.param(
            python_checks.stated_exit_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the stated exit policy could not judge "
            "anything",
            id="stated exit",
        ),
        pytest.param(
            python_checks.time_option_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the time option policy could not judge "
            "anything",
            id="time option",
        ),
        pytest.param(
            python_checks.untracked_listing_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the untracked listing policy could not "
            "judge anything",
            id="untracked listing",
        ),
        pytest.param(
            python_checks.python_suppression_problems,
            "README.md",
            "no Python file or ruff configuration was read, so the Python suppression policy could not judge anything",
            id="python suppression",
        ),
        pytest.param(
            python_checks.type_check_skipped_problems,
            "tools/notes.md",
            "no Python file under a root mypy checks was read, so the type-check-skipped policy could not judge "
            "anything",
            id="type check skipped",
        ),
        pytest.param(
            python_checks.noqa_without_reason,
            "README.md",
            "no Python file was read, so the noqa reason policy could not judge anything",
            id="noqa without reason",
        ),
        pytest.param(
            python_checks.ceiling_noqa,
            "README.md",
            "no Python file was read, so the ceiling noqa policy could not judge anything",
            id="ceiling noqa",
        ),
        pytest.param(
            python_checks.type_ignore_without_reason,
            "README.md",
            "no Python file was read, so the type-ignore reason policy could not judge anything",
            id="type ignore without reason",
        ),
        pytest.param(
            python_checks.issue_numbers_in_comments,
            "docs/notes.py",
            "no Python file under the format roots was read, so "
            "the issue-number comment policy could not judge anything",
            id="issue numbers in comments",
        ),
        pytest.param(
            python_checks.frontmatter_text_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the "
            "frontmatter text policy could not judge anything",
            id="frontmatter text",
        ),
        pytest.param(
            python_checks.indirection_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the "
            "indirection policy could not judge anything",
            id="indirection through _policy_trees",
        ),
        pytest.param(
            python_checks.owner_only_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the "
            "owner-only policy could not judge anything",
            id="owner-only through _policy_trees",
        ),
        pytest.param(
            python_checks.policed_call_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the "
            "policed-call policy could not judge anything",
            id="policed-call through _policy_trees",
        ),
        pytest.param(
            python_checks.walk_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the walk policy could not judge anything",
            id="walk through _policy_trees",
        ),
    ],
)
def test_a_policy_whose_filter_keeps_nothing_of_its_listing_says_so(
    policy: Callable[[Path, list[Path]], list[str]], kept_out: str | None, line: str, tmp_path: Path
) -> None:
    if kept_out is not None:
        write_fixture_tree(tmp_path, {kept_out: "x = 1\n"})
    assert policy(tmp_path, [] if kept_out is None else [tmp_path / kept_out]) == [line]
