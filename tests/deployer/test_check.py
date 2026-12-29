from __future__ import annotations

import ast
import contextlib
import dataclasses
import io
import json
import os
import re
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

# The extraction the code-review skills run, which must find the pdftotext check reports.
sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))
# The formatter skill, which must find and run the dotnet and dotnet-format check reports.
sys.path.insert(0, str(sibling_scripts("dotnet-format")))

import python_floor

import bounded_process
import dotnet_process
import executable_locator
import file_presence
import git_client
import github_client
import review_documents
import review_hosts
import review_runtime
from harness import (
    DEPLOY_COMMAND,
    REPOSITORY_ROOT,
    SOURCE_ID,
    DeployerTestCase,
    Result,
    forward,
    meeting_a_replace,
)
from markdown_sections import markdown_section
from pdf_tool import MINIMUMS, PdfIdentity, PdfToolRefused, parse_banner

from deployer import platform_support, tools
from deployer.check import CHECK_ACTIONS, _tool_line
from deployer.errors import DeployError
from deployer.report import ReportLine, print_report

XPDF_4_06 = "pdftotext version 4.06\nCopyright 1996-2025 Glyph & Cog, LLC\n"
XPDF_4_00 = "pdftotext version 4.00\nCopyright 1996-2017 Glyph & Cog, LLC\n"
# The banner of a distribution's Poppler, which keeps its upstream version while it backports fixes.
DISTRIBUTION_POPPLER = (
    "pdftotext version 24.02.0\nCopyright 2005-2024 The Poppler Developers - http://poppler.freedesktop.org\n"
    "Copyright 1996-2011, 2022 Glyph & Cog, LLC\n"
)
# What check and each refusal add to the providers' floors: nothing on Windows; on macOS, Homebrew's Poppler, which
# meets its floor; and on Linux, where a distribution's Poppler keeps a version below its floor as it backports fixes,
# the Xpdf command-line tools.
LINUX_HINT = (
    "a distribution's Poppler keeps a version below its floor as it backports fixes, so install the Xpdf command-line "
    "tools from https://www.xpdfreader.com/download.html"
)
MACOS_HINT = "Homebrew's Poppler meets its floor, so run brew install poppler"
HINT = {"win32": "", "darwin": f"; {MACOS_HINT}"}.get(sys.platform, f"; {LINUX_HINT}")
INSTALL = f"install Xpdf 4.06 or newer or Poppler 26.10.0 or newer{HINT}"
BUNDLE = {"operations": {"members": ["reviewer"]}}
INSTALLED = {
    "shellcheck": ("C:/tools/shellcheck.exe", "ShellCheck - shell script analysis tool\nversion: 0.11.0\n"),
    "gh": ("C:/tools/gh.exe", "gh version 2.97.0 (2026-07-31)\n"),
    "copilot": ("C:/tools/copilot.exe", "GitHub Copilot CLI 1.0.89.\n"),
    "codex": ("C:/tools/codex.exe", "codex-cli 0.160.0\n"),
    "dotnet-format": ("C:/tools/dotnet-format.exe", "5.1.250801+4a851ea9\n"),
    "claude": ("C:/tools/claude.exe", "2.1.300 (Claude Code)\n"),
    "dotnet": ("C:/tools/dotnet.exe", "10.0.301\n"),
    "pdftotext": ("C:/tools/pdftotext.exe", XPDF_4_06),
}
# Xpdf's pdftotext exits 99 after printing its version.
STATUSES = {"C:/tools/pdftotext.exe": 99}
GIT = "C:/tools/git.exe"
PYTHON_COMMAND = "C:/Python/python.exe"
STORE_ALIAS = "C:/Profile/Local/Microsoft/WindowsApps/python.exe"
MSI_PWSH = "C:/Program Files/PowerShell/7/pwsh.exe"
PACKAGED_PWSH = "C:/Profile/Local/Microsoft/WindowsApps/pwsh.exe"


def prompt_input(mode: str) -> str:
    """What `codex debug prompt-input` prints around the sandbox mode it would use, as Codex CLI words it."""
    return (
        '[{"type": "message", "content": [{"text": "<permissions instructions>\\nFilesystem sandboxing defines which '
        f'files can be read or written. `sandbox_mode` is `{mode}`: The sandbox permits reading files."}}]}}]\n'
    )


GIT_VERSION = "git version 2.54.0.windows.1\n"
# What the sandbox probe prints once Codex would run a skill's scripts in a writable sandbox.
WRITABLE_SANDBOX = (0, prompt_input("workspace-write"))
# The machine every check runs on unless a test gives another: a native 64-bit Python on x64 Windows, a tested
# platform, so no test reads the facts of the machine it runs on.
TESTED_WINDOWS = platform_support.MachineFacts("win32", "10.0.26100", "x86_64", "x86_64", 64, False)
TESTED_LINE = "Platform Windows build 10.0.26100, x86_64, 64-bit Python (a tested platform)"
COMMIT = "71ad8150c0ffee5eed0123456789abcdef012345"


def set_tools(test: DeployerTestCase, name: str, names: list[str], key: str = "tools") -> None:
    path = test.source / "deploy-meta" / f"{name}.json"
    metadata = json.loads(path.read_text(encoding="utf-8"))
    metadata[key] = names
    path.write_text(json.dumps(metadata), encoding="utf-8")


# The section of the installation guide each Python command line that asks for another Python names.
INSTALL_SECTION = 'see "Installing the tools" in docs/installation.md'


class Machine:
    """Fake tool locations and version output for one simulated machine."""

    def __init__(
        self,
        missing: tuple[str, ...] = (),
        versions: dict[str, str] | None = None,
        powershell: str = "7.6.6",
        describe: str | None = None,
        python: tuple[int, ...] = (3, 14, 1),
        settings: bool = False,
        python_command: str | None = PYTHON_COMMAND,
        pwsh_command: str | None = None,
        codex_probe: tuple[int, str] | OSError = WRITABLE_SANDBOX,
        statuses: dict[str, int] | None = None,
        describe_failure: str | None = None,
        rev_parse_failure: str | None = None,
        describe_warning: str = "",
        located: dict[str, str] | None = None,
        *,
        facts: platform_support.MachineFacts = TESTED_WINDOWS,
        unstartable: tuple[str, ...] = (),
        python_command_version: str = "Python 3.14.1\n",
    ) -> None:
        # describe is what git describe prints for the deployed commit, which the checkout holds; None makes git answer
        # that it holds no such commit. describe_failure is what git describe prints when it fails instead, and
        # rev_parse_failure what the lookup of the commit prints when it exits 128, each on stderr; describe_warning is
        # what a describe that succeeds prints on stderr.
        # settings says whether this machine's platform has the machine settings check reports, as Windows does: then
        # pwsh_command is what pwsh runs, and codex_probe what Codex's sandbox probe prints. On every platform
        # python_command is what the skills' Python command runs, and python_command_version what its --version prints.
        # statuses is the exit status of each named tool's version probe, 0 if unnamed.
        # located maps each program a test installs to what its version probe prints; Copilot CLI is then looked up
        # by ejryan89-skill-core's real locator on the test's PATH rather than at its INSTALLED path.
        # facts is what platform_support.machine_facts reads of the machine. unstartable names each tool, Git and the
        # deploy tools included, whose version probe the system cannot start, as a script whose interpreter is gone.
        self.facts = facts
        self.unstartable = unstartable
        self.located = dict(located or {})
        self.settings = settings
        self.python_command = python_command
        self.pwsh_command = pwsh_command
        self.codex_probe = codex_probe
        self.git = None if "git" in missing else GIT
        self.describe = describe
        self.describe_failure = describe_failure
        self.rev_parse_failure = rev_parse_failure
        self.describe_warning = describe_warning
        versions = dict(versions or {})
        self.git_version = versions.pop("git", GIT_VERSION)
        self.git_options: list[dict[str, Any]] = []
        self.python = python
        self.git_calls: list[list[str]] = []
        self.installed = {name: entry for name, entry in INSTALLED.items() if name not in missing}
        if self.located:
            del self.installed["copilot"]
        self.versions = {**dict(self.installed.values()), **self.located}
        self.statuses = {**STATUSES, **{self.installed[name][0]: code for name, code in (statuses or {}).items()}}
        for name, output in versions.items():
            self.versions[self.installed[name][0]] = output
        self.bash = None if "git-bash" in missing else "C:/Program Files/Git/bin/bash.exe"
        self.powershell = None if "powershell" in missing else "C:/tools/pwsh.exe"
        self.versions["C:/tools/pwsh.exe"] = f"{powershell}\n"
        if python_command is not None:
            self.versions[python_command] = python_command_version
        paths = {"git": GIT, "powershell": "C:/tools/pwsh.exe", "python-command": PYTHON_COMMAND}
        self.unstartable_paths = {paths.get(name) or self.installed[name][0] for name in unstartable}

    def patches(self) -> contextlib.ExitStack:
        stack = contextlib.ExitStack()
        for lookup in ("find_executable", "find_program"):
            stack.enter_context(mock.patch(f"deployer.platform_support.{lookup}", side_effect=self.find_executable))
        stack.enter_context(
            mock.patch("deployer.platform_support.find_only_program", side_effect=self.find_only_program)
        )
        for flag in ("HAS_APP_EXECUTION_ALIASES", "CODEX_NEEDS_SANDBOX_SETTING"):
            stack.enter_context(mock.patch.object(platform_support, flag, self.settings))
        stack.enter_context(
            mock.patch.object(
                platform_support,
                "is_app_execution_alias",
                side_effect=lambda program: program in (STORE_ALIAS, PACKAGED_PWSH),
            )
        )
        stack.enter_context(mock.patch("deployer.platform_support.find_executables", side_effect=self.find_executables))
        stack.enter_context(mock.patch("deployer.platform_support.find_bash", return_value=self.bash))
        stack.enter_context(mock.patch("deployer.platform_support.find_powershell", return_value=self.powershell))
        stack.enter_context(
            mock.patch(
                "deployer.platform_support.run_tool",
                side_effect=lambda arguments, environment=None, **options: self.run_tool(arguments, options),
            )
        )
        stack.enter_context(mock.patch("deployer.tools.python_version", return_value=self.python))
        stack.enter_context(mock.patch("deployer.tools.probe_pdftotext", side_effect=self.probe_pdftotext))
        stack.enter_context(mock.patch("deployer.platform_support.machine_facts", return_value=self.facts))
        return stack

    def find_executables(self, name: str) -> list[str]:
        if self.located and name == "copilot":
            return executable_locator.find_executables(name)
        return [self.installed[name][0]] if name in self.installed else []

    def find_only_program(self, name: str, label: str, install: str) -> str | None:
        if self.located and name == "copilot":
            return executable_locator.find_only_program(name, label, install)
        return self.find_executable(name)

    def find_executable(self, name: str) -> str | None:
        if self.located and name == "copilot":
            return executable_locator.find_executable(name)
        if name == "git":
            return self.git
        if name == platform_support.PYTHON:
            return self.python_command
        if name == "pwsh":
            return self.pwsh_command
        return self.installed.get(name, (None,))[0]

    def probe_pdftotext(self, path: str) -> PdfIdentity:
        """The banner of the program at this resolved path, with the status its provider exits with."""
        [banner] = [output for found, output in self.versions.items() if Path(found).resolve() == Path(path)]
        return parse_banner(banner, 0 if "The Poppler Developers" in banner else 99)

    def run_tool(self, arguments: list[str], options: dict[str, Any]) -> platform_support.ToolResult:
        version_probe = arguments[1:] in (["--version"], list(tools.POWERSHELL_VERSION))
        if version_probe and arguments[0] in self.unstartable_paths:
            raise OSError(8, "Exec format error", arguments[0])
        if arguments[1:] == list(tools.CODEX_SANDBOX_PROBE):
            if isinstance(self.codex_probe, OSError):
                raise self.codex_probe
            return platform_support.ToolResult(*self.codex_probe)
        if arguments[0] != GIT:
            return platform_support.ToolResult(self.statuses.get(arguments[0], 0), self.versions[arguments[0]])
        if arguments[1:] == ["--version"]:
            return platform_support.ToolResult(0, self.git_version)
        self.git_calls.append(arguments)
        self.git_options.append(options)
        if "rev-parse" in arguments and self.rev_parse_failure is not None:
            return platform_support.ToolResult(128, "", self.rev_parse_failure)
        if "rev-parse" in arguments:
            return platform_support.ToolResult(*((1, "") if self.describe is None else (0, f"{COMMIT}\n")))
        if self.describe_failure is not None:
            return platform_support.ToolResult(128, "", self.describe_failure)
        return platform_support.ToolResult(0, f"{self.describe}\n", self.describe_warning)


class CheckCommandTests(DeployerTestCase):
    @override
    def setUp(self) -> None:
        super().setUp()
        self.make_source_json(bundles=BUNDLE)
        self.make_skill("reviewer", "Reviewer", skill_deps=["core"])
        self.make_skill("core", "Core", selectable=False)
        self.make_skill("reporter", "Reporter")
        self.make_skill("formatter", "Formatter")
        self.make_skill("plain", "Plain")
        set_tools(self, "core", ["copilot", "gh"])
        set_tools(self, "reporter", ["gh"])
        set_tools(self, "formatter", ["dotnet-format"])

    def check(self, machine: Machine, *arguments: str) -> Result:
        with machine.patches():
            return self.run_cli("check", *arguments)

    def test_everything_installed_is_ready_to_deploy(self) -> None:
        result = self.check(Machine())
        self.assertEqual(0, result.code, result.output)
        # Windows checks rendered Bash with Git for Windows' Bash, and every other platform with the system's.
        bash = "  Bash (needed to deploy; C:/Program Files/Git/bin/bash.exe)\n"
        before, after = ("", bash.replace("Bash", "Git Bash", 1)) if platform_support.WINDOWS else (bash, "")
        self.assertEqual(
            "\n"
            "Source: Test Skills (test/skills)\n"
            "Deployed commit: unknown\n"
            f"Home: {forward(self.home)}\n"
            "\n"
            "=== CHECK ===\n"
            "\n"
            "FOUND (9):\n"
            f"{before}"
            "  Git 2.54.0 (used by every skill)\n"
            f"{after}"
            f"  {TESTED_LINE}\n"
            "  PowerShell 7.6.6 (needed to deploy)\n"
            "  Python 3.14.1 (needed to deploy; 3.14.0 or newer)\n"
            "  ShellCheck 0.11.0 (needed to deploy)\n"
            "  dotnet-format 5.1.250801 (used by formatter)\n"
            "  gh 2.97.0 (used by operations, reporter)\n"
            f"  {platform_support.PYTHON} command (runs {PYTHON_COMMAND}, Python 3.14.1)\n"
            "\n"
            "OPTIONAL (3):\n"
            "  Claude Code 2.1.300 (used by every skill run in Claude Code)\n"
            "  codex 0.160.0 (used by Codex verification)\n"
            "  copilot 1.0.89 (used by operations, Copilot verification)\n"
            "\n"
            "Ready to deploy.\n"
            "\n",
            result.output,
        )

    def test_with_both_machine_settings_in_place_it_reports_them_found(self) -> None:
        result = self.check(Machine(settings=True))
        self.assertEqual(0, result.code, result.output)
        found = self.report_groups(result.output, "CHECK")["FOUND"]
        self.assertIn(
            "codex sandbox (workspace-write configured; confirm its sandbox starts a command as "
            '"Windows sandbox mode" in docs/codex-support.md shows)',
            [" ".join(line.split()) for line in found],
        )
        self.assertIn(
            f"{platform_support.PYTHON} command (runs {PYTHON_COMMAND}, Python 3.14.1, not an app execution alias)",
            [" ".join(line.split()) for line in found],
        )
        self.assertNotIn("UNUSABLE", self.report_groups(result.output, "CHECK"))

    def test_a_missing_sandbox_setting_and_a_python_alias_are_named_with_the_section_to_read(self) -> None:
        result = self.check(
            Machine(settings=True, python_command=STORE_ALIAS, codex_probe=(0, prompt_input("read-only")))
        )
        self.assertEqual(0, result.code, result.output)
        unusable = [" ".join(line.split()) for line in self.report_groups(result.output, "CHECK")["UNUSABLE"]]
        self.assertEqual(
            [
                "codex sandbox (read-only, so Codex CLI blocks every skill script; set [features] prefer_mxc = true "
                'with [windows] sandbox = "elevated" as its fallback in ~/.codex/config.toml; see "Windows sandbox '
                'mode" in docs/codex-support.md)',
                f"{platform_support.PYTHON} command (runs the app execution alias {STORE_ALIAS}, which Codex CLI "
                "cannot start; turn off the python.exe and python3.exe aliases under Settings > Apps > Advanced app "
                'settings > App execution aliases; see "Python app execution aliases" in docs/codex-support.md)',
            ],
            unusable,
        )
        self.assertIn("Ready to deploy. Skills cannot use a missing, outdated, or unusable tool\n", result.output)

    def test_a_pwsh_that_is_the_packaged_powershells_alias_is_unusable_and_its_msi_build_found(self) -> None:
        unusable = self.report_groups(self.check(Machine(settings=True, pwsh_command=PACKAGED_PWSH)).output, "CHECK")
        self.assertEqual(
            [
                f"pwsh command (runs the app execution alias {PACKAGED_PWSH}, the packaged PowerShell, which Codex "
                "CLI runs every command through and cannot start; replace the packaged PowerShell with its MSI build: "
                "winget uninstall --id Microsoft.PowerShell, then winget install --id Microsoft.PowerShell "
                '--installer-type wix; see "PowerShell app execution alias" in docs/codex-support.md)'
            ],
            [" ".join(line.split()) for line in unusable["UNUSABLE"]],
        )
        found = self.report_groups(self.check(Machine(settings=True, pwsh_command=MSI_PWSH)).output, "CHECK")
        self.assertIn(
            f"pwsh command (runs {MSI_PWSH}, not an app execution alias)",
            [" ".join(line.split()) for line in found["FOUND"]],
        )
        self.assertNotIn("UNUSABLE", found)

    def test_no_pwsh_line_without_a_pwsh_nor_off_windows(self) -> None:
        # Codex CLI then runs its commands through Windows PowerShell, which its sandbox starts.
        for machine in (Machine(settings=True), Machine(settings=False, pwsh_command=PACKAGED_PWSH)):
            with self.subTest(settings=machine.settings):
                self.assertNotIn("pwsh command", self.check(machine).output)

    def test_a_sandbox_mode_codex_does_not_name_is_unusable_and_no_python_command_is_missing(self) -> None:
        # No setting is known to be missing, so the line gives the probe to run by hand, not the config.toml remedy.
        for status, output, unread in (
            (0, "no permissions here\n", "codex debug prompt-input named no sandbox mode"),
            (1, "", "codex debug prompt-input failed with exit code 1"),
            (-15, "", "codex debug prompt-input failed with exit code -15 (status SIGTERM)"),
            (3_221_225_477, "", "codex debug prompt-input failed with exit code 3221225477 (status 0xC0000005)"),
            (
                1,
                "Error loading config.toml:\n  invalid type\n",
                "codex debug prompt-input failed with exit code 1: Error loading config.toml: invalid type",
            ),
        ):
            with self.subTest(status=status, output=output):
                groups = self.report_groups(
                    self.check(Machine(settings=True, python_command=None, codex_probe=(status, output))).output,
                    "CHECK",
                )
                self.assertIn(
                    f"codex sandbox ({unread}; run 'codex --sandbox workspace-write debug prompt-input' by hand to "
                    'see why; see "Windows sandbox mode" in docs/codex-support.md)',
                    [" ".join(line.split()) for line in groups["UNUSABLE"]],
                )
                self.assertIn(
                    f"{platform_support.PYTHON} command (every skill's scripts run {platform_support.PYTHON}; put "
                    f"Python on PATH; {INSTALL_SECTION})",
                    [" ".join(line.split()) for line in groups["MISSING"]],
                )

    def test_the_sandbox_is_not_probed_without_a_codex_that_meets_its_floor_nor_off_windows(self) -> None:
        for machine in (
            Machine(settings=True, missing=("codex",)),
            Machine(settings=True, versions={"codex": "codex-cli 0.87.0\n"}),
            Machine(settings=True, statuses={"codex": 1}),
            Machine(settings=True, versions={"codex": "codex-cli\n"}),
            Machine(settings=False, codex_probe=(0, prompt_input("read-only"))),
        ):
            with self.subTest(settings=machine.settings, installed=sorted(machine.installed)):
                with machine.patches() as _, mock.patch.object(tools, "codex_sandbox_mode") as probed:
                    result = self.run_cli("check")
                self.assertEqual(0, result.code, result.output)
                probed.assert_not_called()
                self.assertNotIn("codex sandbox", result.output)
        self.assertNotIn("app execution alias", self.check(Machine(settings=False)).output)

    def test_missing_deploy_tool_fails_with_its_install_command(self) -> None:
        result = self.check(Machine(missing=("shellcheck",)))
        self.assertEqual(1, result.code, result.output)
        groups = self.report_groups(result.output, "CHECK")
        hint = {"win32": "winget install --id koalaman.shellcheck", "darwin": "brew install shellcheck"}.get(
            sys.platform, "sudo apt install shellcheck"
        )
        self.assertEqual([f"ShellCheck (needed to deploy; {hint})"], groups["MISSING"])
        self.assertTrue(
            result.output.endswith(
                'Install the missing tools before deploying; see "Installing the tools" in\n'
                "docs/installation.md. Open a new terminal afterwards so the tools are on PATH.\n\n"
            ),
            result.output,
        )

    def test_the_running_python_is_found_with_the_floor_it_met(self) -> None:
        result = self.check(Machine(python=(3, 14, 0)))
        self.assertEqual(0, result.code, result.output)
        found = self.report_groups(result.output, "CHECK")["FOUND"]
        self.assertIn("Python 3.14.0 (needed to deploy; 3.14.0 or newer)", found)

    def test_the_python_command_the_skills_run_is_held_to_the_floor_on_every_platform(self) -> None:
        # The deployer may run under a newer Python than the python3 every skill's scripts run, as a venv's
        # 3.15 beside macOS's own 3.9.6 does, so check judges the command too. The skills need what the deployer
        # needs, so an older one is reported outdated among the skills' lines and the deployment still goes on.
        command = platform_support.PYTHON
        for settings, alias in ((False, ""), (True, ", not an app execution alias")):
            with self.subTest(settings=settings):
                result = self.check(
                    Machine(settings=settings, python=(3, 15, 2), python_command_version="Python 3.9.6\n")
                )
                self.assertEqual(0, result.code, result.output)
                groups = self.report_groups(result.output, "CHECK")
                self.assertEqual(
                    [
                        f"{command} command (runs {PYTHON_COMMAND}, Python 3.9.6; every skill's scripts run "
                        f"{command}, which needs 3.14.0 or newer; {INSTALL_SECTION})"
                    ],
                    [" ".join(line.split()) for line in groups["OUTDATED"]],
                )
                self.assertIn("Python 3.15.2 (needed to deploy; 3.14.0 or newer)", groups["FOUND"])
                self.assertIn(
                    "Ready to deploy. Skills cannot use a missing, outdated, or unusable tool\n", result.output
                )
                # The floor itself is enough.
                found = self.report_groups(
                    self.check(Machine(settings=settings, python_command_version="Python 3.14.0\n")).output, "CHECK"
                )["FOUND"]
                self.assertIn(
                    f"{command} command (runs {PYTHON_COMMAND}, Python 3.14.0{alias})",
                    [" ".join(line.split()) for line in found],
                )

    def test_a_python_command_missing_or_whose_version_cannot_be_read_is_named_on_every_platform(self) -> None:
        command = platform_support.PYTHON
        for settings in (False, True):
            with self.subTest(settings=settings):
                missing = self.check(Machine(settings=settings, python_command=None))
                self.assertEqual(0, missing.code, missing.output)
                self.assertIn(
                    f"{command} command (every skill's scripts run {command}; put Python on PATH; {INSTALL_SECTION})",
                    [" ".join(line.split()) for line in self.report_groups(missing.output, "CHECK")["MISSING"]],
                )
                for machine, reason in (
                    (
                        Machine(settings=settings, python_command_version="Python\n"),
                        "version probe printed no version, only: Python; needs 3.14.0 or newer",
                    ),
                    (
                        Machine(settings=settings, unstartable=("python-command",)),
                        "version probe could not start it: Exec format error",
                    ),
                ):
                    result = self.check(machine)
                    self.assertEqual(0, result.code, result.output)
                    self.assertEqual(
                        [f"{command} command (runs {PYTHON_COMMAND}; {reason}; {INSTALL_SECTION})"],
                        [" ".join(line.split()) for line in self.report_groups(result.output, "CHECK")["UNUSABLE"]],
                    )

    def test_a_deploy_tool_that_cannot_be_located_is_reported_unusable_and_the_check_goes_on(self) -> None:
        # A git whose exec path fails stops the Bash lookup with its reason; check reports that one tool and the rest.
        reason = "Could not find the Bash beside C:/Git/cmd/git.exe: git --exec-path failed with exit status 128: no"
        refused = DeployError(f"ERROR: {reason}", "Put right what Git reports, then retry.")
        with Machine().patches(), mock.patch("deployer.platform_support.find_bash", side_effect=refused):
            result = self.run_cli("check")
        self.assertEqual(1, result.code, result.output)
        groups = self.report_groups(result.output, "CHECK")
        self.assertEqual([f"{platform_support.BASH_NAME} (needed to deploy; {reason})"], groups["UNUSABLE"])
        self.assertIn("ShellCheck 0.11.0 (needed to deploy)", groups["FOUND"])
        self.assertTrue(
            result.output.endswith(
                'Put right what each unusable tool\'s line names before deploying; see "Installing the tools" in\n'
                "docs/installation.md. Open a new terminal afterwards so the tools are on PATH.\n\n"
            ),
            result.output,
        )
        # A stat that fails is named with its path, as the deployer's refusal names it.
        with (
            Machine().patches(),
            mock.patch(
                "deployer.platform_support.find_bash",
                side_effect=PermissionError(13, "Access is denied", "C:/Git/bin/bash.exe"),
            ),
        ):
            result = self.run_cli("check")
        bash = platform_support.BASH_NAME
        located = f"Could not locate {bash}: C:/Git/bin/bash.exe: Access is denied"
        self.assertEqual(
            [f"{bash} (needed to deploy; {located})"], self.report_groups(result.output, "CHECK")["UNUSABLE"]
        )

    def test_an_unusable_deploy_tool_is_named_in_the_lead_beside_a_missing_one(self) -> None:
        refused = DeployError("ERROR: Could not find the Bash beside git: synthetic", "Synthetic remedy.")
        with (
            Machine(missing=("shellcheck",)).patches(),
            mock.patch("deployer.platform_support.find_bash", side_effect=refused),
        ):
            result = self.run_cli("check")
        self.assertEqual(1, result.code, result.output)
        groups = self.report_groups(result.output, "CHECK")
        self.assertEqual([1, 1], [len(groups["MISSING"]), len(groups["UNUSABLE"])], result.output)
        self.assertIn(
            "Install the missing tools and put right what each unusable tool's line names before deploying; see",
            " ".join(result.output.split()),
        )

    def test_a_deploy_tool_probe_that_times_out_stops_the_check_rather_than_reporting_it_unusable(self) -> None:
        # A hung probe is ended with its processes and stops the check with the deadline's lines, as every hung probe
        # does. Though its error is a DeployError, it is no tool that cannot be located: no line reports it unusable.
        timed_out = platform_support.ToolTimedOut("C:/Program Files/Git/bin/bash.exe", 600)
        with Machine().patches(), mock.patch("deployer.platform_support.find_bash", side_effect=timed_out):
            result = self.run_cli("check")
        self.assertEqual(1, result.code, result.output)
        self.assertIn("bash.exe did not finish within 600 seconds", result.output)
        self.assertNotIn("UNUSABLE", result.output)
        self.assertNotIn("=== CHECK ===", result.output)

    def test_the_exit_code_installation_states_for_each_tool_state(self) -> None:
        # "When a command fails" in docs/installation.md states check's exit for each state of a tool; each row quotes
        # the clause of that sentence it holds.
        guide = (REPOSITORY_ROOT / "docs" / "installation.md").read_text(encoding="utf-8")
        failing = "`check` exits 1 when a tool needed to deploy is missing or unusable"
        passing = "and 0 otherwise, also when a tool only a skill uses is missing, outdated, or unusable"
        untested = "or when the machine is outside the tested platforms"
        refused = DeployError("ERROR: no Bash beside git", "Put right what Git reports, then retry.")
        unusable = mock.patch("deployer.platform_support.find_bash", side_effect=refused)
        for clause, machine, patch, code in (
            (failing, Machine(missing=("shellcheck",)), contextlib.nullcontext(), 1),
            (failing, Machine(), unusable, 1),
            (passing, Machine(), contextlib.nullcontext(), 0),
            (passing, Machine(missing=("gh",)), contextlib.nullcontext(), 0),
            (untested, Machine(facts=EMULATED_WINDOWS), contextlib.nullcontext(), 0),
        ):
            with self.subTest(clause=clause, machine=machine), machine.patches(), patch:
                self.assertIn(clause, guide)
                self.assertEqual(code, self.run_cli("check").code)

    def test_missing_skill_tool_still_allows_deploying(self) -> None:
        result = self.check(Machine(missing=("gh",)))
        self.assertEqual(0, result.code, result.output)
        self.assertEqual(["gh (used by operations, reporter)"], self.report_groups(result.output, "CHECK")["MISSING"])
        self.assertIn("Ready to deploy. Skills cannot use a missing, outdated, or unusable tool\n", result.output)

    def test_optional_and_outdated_tools_are_reported_separately(self) -> None:
        groups = self.report_groups(self.check(Machine(missing=("copilot",))).output, "CHECK")
        self.assertEqual(
            [
                "Claude Code 2.1.300 (used by every skill run in Claude Code)",
                "codex 0.160.0 (used by Codex verification)",
                "copilot (not installed; used by operations, Copilot verification)",
            ],
            groups["OPTIONAL"],
        )
        self.assertNotIn("MISSING", groups)
        result = self.check(Machine(versions={"copilot": "GitHub Copilot CLI 1.0.87.\n"}))
        self.assertEqual(0, result.code, result.output)
        self.assertEqual(
            ["copilot 1.0.87 (needs 1.0.88 or newer)"], self.report_groups(result.output, "CHECK")["OUTDATED"]
        )

    def test_gh_before_2_48_is_outdated_because_scripts_slurp_paginated_api_output(self) -> None:
        # gh 2.48.0 added `gh api --paginate --slurp`, which repo-cleanup and the code-review scripts rely on.
        result = self.check(Machine(versions={"gh": "gh version 2.47.0 (2024-04-03)\n"}))
        self.assertEqual(0, result.code, result.output)
        self.assertEqual(["gh 2.47.0 (needs 2.48.0 or newer)"], self.report_groups(result.output, "CHECK")["OUTDATED"])
        groups = self.report_groups(
            self.check(Machine(versions={"gh": "gh version 2.48.0 (2024-04-17)\n"})).output, "CHECK"
        )
        self.assertIn("gh 2.48.0 (used by operations, reporter)", groups["FOUND"])
        self.assertNotIn("OUTDATED", groups)

    def test_dotnet_before_9_0_200_is_outdated_because_earlier_sdks_cannot_read_slnx(self) -> None:
        # dotnet-format formats a .slnx solution with the SDK's `dotnet format`; 9.0.200 is the first SDK that reads it.
        set_tools(self, "formatter", ["dotnet"], key="optional_tools")
        groups = self.report_groups(self.check(Machine(versions={"dotnet": "9.0.100\n"})).output, "CHECK")
        self.assertEqual(["dotnet 9.0.100 (needs 9.0.200 or newer)"], groups["OUTDATED"])
        groups = self.report_groups(self.check(Machine(versions={"dotnet": "9.0.200\n"})).output, "CHECK")
        self.assertIn("dotnet 9.0.200 (used by formatter)", groups["OPTIONAL"])

    def test_dotnet_format_requires_the_sdk_and_leaves_the_deprecated_global_tool_optional(self) -> None:
        # The SDK's `dotnet format` formats every .slnx and SDK-style .sln; the global tool only an older .sln.
        metadata = json.loads((REPOSITORY_ROOT / "deploy-meta" / "dotnet-format.json").read_text(encoding="utf-8"))
        self.assertEqual((["dotnet"], ["dotnet-format", "gh"]), (metadata["tools"], metadata["optional_tools"]))
        set_tools(self, "formatter", metadata["tools"])
        set_tools(self, "formatter", metadata["optional_tools"], key="optional_tools")
        groups = self.report_groups(self.check(Machine(missing=("dotnet",))).output, "CHECK")
        self.assertEqual(["dotnet (used by formatter)"], groups["MISSING"])
        self.assertIn("dotnet-format 5.1.250801 (used by formatter)", groups["OPTIONAL"])
        groups = self.report_groups(self.check(Machine(missing=("dotnet-format",))).output, "CHECK")
        self.assertIn("dotnet 10.0.301 (used by formatter)", groups["FOUND"])
        self.assertIn("dotnet-format (not installed; used by formatter)", groups["OPTIONAL"])
        self.assertNotIn("MISSING", groups)
        self.assertNotIn("OUTDATED", groups)

    def test_pdftotext_reports_separate_provider_floors_and_unusable_probes(self) -> None:
        set_tools(self, "core", ["pdftotext"], key="optional_tools")
        groups = self.report_groups(self.check(Machine()).output, "CHECK")
        self.assertIn("pdftotext Xpdf 4.06 (used by operations)", groups["OPTIONAL"])
        groups = self.report_groups(self.check(Machine(missing=("pdftotext",))).output, "CHECK")
        self.assertIn(f"pdftotext (not installed; used by operations; {INSTALL})", groups["OPTIONAL"])
        self.assertNotIn("MISSING", groups)
        for banner, provider, version, floor in (
            (XPDF_4_00, "Xpdf", "4.00", "4.06"),
            ("pdftotext version 0.86.1\nCopyright 2005-2020 The Poppler Developers\n", "Poppler", "0.86.1", "26.10.0"),
            (DISTRIBUTION_POPPLER, "Poppler", "24.02.0", "26.10.0"),
            (
                "pdftotext version 26.09.0\nCopyright 2005-2026 The Poppler Developers\n",
                "Poppler",
                "26.09.0",
                "26.10.0",
            ),
        ):
            with self.subTest(provider=provider, version=version):
                groups = self.report_groups(self.check(Machine(versions={"pdftotext": banner})).output, "CHECK")
                self.assertEqual(
                    [
                        f"pdftotext {provider} {version} (no supported pdftotext: skipped C:/tools/pdftotext.exe "
                        f"({provider} {version}, older than {provider} {floor}); {INSTALL})"
                    ],
                    groups["OUTDATED"],
                )
        poppler = "pdftotext version 26.10.0\nCopyright 2005-2026 The Poppler Developers\n"
        groups = self.report_groups(self.check(Machine(versions={"pdftotext": poppler})).output, "CHECK")
        self.assertIn("pdftotext Poppler 26.10.0 (used by operations)", groups["OPTIONAL"])
        groups = self.report_groups(self.check(Machine(versions={"pdftotext": "version 99.99"})).output, "CHECK")
        self.assertIn("provider/version is unidentifiable", groups["UNUSABLE"][0])

    def test_a_failed_pdf_probe_is_not_reported_as_an_optional_usable_tool(self) -> None:
        set_tools(self, "core", ["pdftotext"], key="optional_tools")
        with (
            Machine().patches(),
            mock.patch(
                "deployer.tools.probe_pdftotext",
                side_effect=PdfToolRefused("version probe failed with exit status 1"),
            ),
        ):
            line = _tool_line(tools.SKILL_TOOLS["pdftotext"], True, ["operations"])
        self.assertEqual(
            (
                "pdftotext",
                "UNUSABLE",
                "no supported pdftotext: skipped C:/tools/pdftotext.exe (version probe failed with exit status 1); "
                f"{INSTALL}",
            ),
            (line.name, line.action, line.detail),
        )

    def test_windows_powershell_is_enough_to_deploy(self) -> None:
        groups = self.report_groups(self.check(Machine(powershell="5.1.26100.1")).output, "CHECK")
        self.assertIn(
            "PowerShell 5.1.26100 (enough to deploy; the validation suite needs PowerShell 7)", groups["FOUND"]
        )

    def test_tools_of_uninstalled_opt_in_items_are_optional(self) -> None:
        metadata = self.source / "deploy-meta" / "formatter.json"
        metadata.write_text(
            json.dumps({**json.loads(metadata.read_text(encoding="utf-8")), "opt_in": True}), encoding="utf-8"
        )
        machine = Machine(missing=("dotnet-format",))
        result = self.check(machine)
        self.assertEqual(0, result.code, result.output)
        groups = self.report_groups(result.output, "CHECK")
        self.assertIn("dotnet-format (not installed; used by opt-in formatter)", groups["OPTIONAL"])
        self.assertNotIn("MISSING", groups)
        self.assertTrue(result.output.endswith("Ready to deploy.\n\n"), result.output)
        self.make_config()
        with machine.patches():
            self.deploy_ok("--all", "--include", "formatter")
        groups = self.report_groups(self.check(machine).output, "CHECK")
        self.assertEqual(["dotnet-format (used by formatter)"], groups["MISSING"])

    def test_a_bundle_member_installed_as_a_dependency_leaves_the_bundles_other_tools_optional(self) -> None:
        self.make_source_json(bundles={"pack": {"members": ["reviewer", "formatter"], "opt_in": True}})
        self.make_skill("plain", "Plain", skill_deps=["reviewer"])
        # dotnet is required by core alone, the dependency of reviewer, so only plain's dependency makes it needed.
        set_tools(self, "core", ["copilot", "dotnet", "gh"])
        self.make_config()
        machine = Machine(missing=("dotnet-format",))
        with machine.patches():
            self.deploy_ok("--all")
        result = self.check(machine)
        self.assertEqual(0, result.code, result.output)
        groups = self.report_groups(result.output, "CHECK")
        # The formatter is not installed and --all leaves its bundle out, so its tool is not needed.
        self.assertIn("dotnet-format (not installed; used by opt-in pack)", groups["OPTIONAL"])
        self.assertNotIn("MISSING", groups)
        # The dependency is installed, so the tools it runs are needed, named by the root that installed it.
        self.assertIn("dotnet 10.0.301 (used by opt-in pack, plain)", groups["FOUND"])
        self.assertIn("gh 2.97.0 (used by opt-in pack, plain, reporter)", groups["FOUND"])

    def test_a_member_requested_through_a_bundle_the_source_renames_still_needs_its_tools(self) -> None:
        self.make_source_json(bundles={"pack": {"members": ["reviewer", "formatter"], "opt_in": True}})
        self.make_config()
        machine = Machine(missing=("dotnet-format",))
        with machine.patches():
            self.deploy_ok("--all", "--include", "pack")
        self.make_source_json(bundles={"pack2": {"members": ["reviewer", "formatter"], "opt_in": True}})
        groups = self.report_groups(self.check(machine).output, "CHECK")
        self.assertEqual(["dotnet-format (used by pack2)"], groups["MISSING"])

    def test_a_member_requested_before_bundle_members_were_recorded_still_needs_its_tools(self) -> None:
        self.make_source_json(bundles={"pack": {"members": ["reviewer", "formatter"], "opt_in": True}})
        self.make_config()
        machine = Machine(missing=("dotnet-format",))
        with machine.patches():
            self.deploy_ok("--all", "--include", "pack")
        data = self.manifest()
        del data["sources"]["test/skills"]["requested_bundle_members"]
        self.write_manifest(data)
        self.make_source_json(bundles={"pack2": {"members": ["reviewer", "formatter"], "opt_in": True}})
        groups = self.report_groups(self.check(machine).output, "CHECK")
        self.assertEqual(["dotnet-format (used by pack2)"], groups["MISSING"])

    def test_a_member_requested_in_a_version_7_manifest_still_needs_its_tools(self) -> None:
        self.make_source_json(bundles={"pack": {"members": ["reviewer", "formatter"], "opt_in": True}})
        self.make_config()
        machine = Machine(missing=("dotnet-format",))
        with machine.patches():
            self.deploy_ok("--all", "--include", "pack")
        self.make_source_json(bundles={"pack2": {"members": ["reviewer", "formatter"], "opt_in": True}})
        for requested in ([], ["pack"]):
            with self.subTest(requested=requested):
                self.rewrite_as_version_7(requested)
                groups = self.report_groups(self.check(machine).output, "CHECK")
                self.assertEqual(["dotnet-format (used by pack2)"], groups["MISSING"])

    def test_a_member_requested_beside_a_skill_preserved_through_the_version_8_upgrade_still_needs_its_tools(
        self,
    ) -> None:
        self.make_source_json(bundles={"pack": {"members": ["reviewer", "formatter"], "opt_in": True}})
        self.make_config()
        machine = Machine(missing=("dotnet-format",))
        with machine.patches():
            self.deploy_ok("--all", "--include", "pack")
        self.make_source_json(bundles={"pack2": {"members": ["reviewer", "formatter"], "opt_in": True}})
        # With reporter, the deployment that preserved plain also installed a skill the version 7 manifest did not own.
        for installed_since in ((), ("reporter",)):
            with self.subTest(installed_since=installed_since):
                self.rewrite_as_preserved_through_the_upgrade("plain", installed_since=installed_since)
                groups = self.report_groups(self.check(machine).output, "CHECK")
                self.assertEqual(["dotnet-format (used by pack2)"], groups["MISSING"])

    def test_a_member_requested_beside_a_preserved_skill_whose_list_a_new_skills_list_contains_still_needs_its_tools(
        self,
    ) -> None:
        # newer's exact list names plain, every skill plain's filled-in list names, and more, but the source no longer
        # has newer depend on pack2's members; as for --all, they stand for the renamed request.
        self.make_source_json(bundles={"pack": {"members": ["formatter", "reporter"], "opt_in": True}})
        self.make_skill("helper", "Helper")
        self.make_skill("newer", "Newer", skill_deps=["core", "formatter", "helper", "plain", "reporter", "reviewer"])
        self.make_config()
        machine = Machine(missing=("dotnet-format",))
        with machine.patches():
            self.deploy_ok("--all", "--include", "pack")
        self.rewrite_as_preserved_through_the_upgrade("plain", installed_since=("helper", "newer"))
        self.make_source_json(bundles={"pack2": {"members": ["formatter", "reporter"], "opt_in": True}})
        self.make_skill("newer", "Newer", skill_deps=["helper"])
        groups = self.report_groups(self.check(machine).output, "CHECK")
        self.assertEqual(["dotnet-format (used by pack2)"], groups["MISSING"])

    def test_a_member_installed_only_as_a_dependency_beside_requests_reaching_around_it_leaves_its_tools_optional(
        self,
    ) -> None:
        # r depends on helper, as the entry records and the source declares; as for --all, helper stays a dependency,
        # so hb stays unchosen and the formatter's tool optional.
        self.make_source_json(
            bundles={
                "hb": {"members": ["helper", "formatter"], "opt_in": True},
                "pack": {"members": ["p1"], "opt_in": True},
            }
        )
        self.make_skill("r", "R", skill_deps=["helper"])
        self.make_skill("s", "S", skill_deps=["p1"])
        self.make_skill("helper", "Helper")
        self.make_skill("p1", "P1")
        self.make_config()
        machine = Machine(missing=("dotnet-format",))
        with machine.patches():
            self.deploy_ok("--all", "--include", "pack")
        data = self.manifest()
        del data["sources"]["test/skills"]["requested_bundle_members"]
        self.write_manifest(data)
        groups = self.report_groups(self.check(machine).output, "CHECK")
        self.assertIn("dotnet-format (not installed; used by opt-in hb)", groups["OPTIONAL"])
        self.assertNotIn("MISSING", groups)

    def test_the_runtimes_verify_lists_are_reported_whether_or_not_a_skill_declares_them(self) -> None:
        # deploy.py verify runs Codex CLI and Copilot CLI, so check reports both even when no skill runs either.
        set_tools(self, "core", ["gh"])
        groups = self.report_groups(self.check(Machine(missing=("claude",))).output, "CHECK")
        self.assertEqual(
            [
                "Claude Code (not installed; used by every skill run in Claude Code)",
                "codex 0.160.0 (used by Codex verification)",
                "copilot 1.0.89 (used by Copilot verification)",
            ],
            groups["OPTIONAL"],
        )
        groups = self.report_groups(self.check(Machine(missing=("claude", "codex", "copilot"))).output, "CHECK")
        self.assertEqual(
            [
                "Claude Code (not installed; used by every skill run in Claude Code)",
                "codex (not installed; used by Codex verification)",
                "copilot (not installed; used by Copilot verification)",
            ],
            groups["OPTIONAL"],
        )
        self.assertNotIn("MISSING", groups)

    def copilot_path(self, *versions: str) -> list[str]:
        """Copilot CLI installs on PATH, one folder each, printing these versions: the first as npm installs it, a
        shell script, and each later one a program. On Windows the script is a `copilot.cmd`, which Windows starts
        through cmd.exe; elsewhere, where no file is a shell script, the locator is made to read the first folder's
        `copilot` as one, so every platform holds the two lookups apart. Returns each install's path."""
        root = self.root / "copilot installs"
        folders = [root / f"install {index}" for index in range(len(versions))]
        variables = {"PATH": os.pathsep.join(str(folder) for folder in folders)}
        if platform_support.WINDOWS:
            variables |= {"PATHEXT": ".com;.exe;.cmd", "LOCALAPPDATA": str(root / "local app data")}
        installed: list[str] = []
        for index, folder in enumerate(folders):
            folder.mkdir(parents=True)
            script = index == 0
            name = (
                "copilot.cmd"
                if script and platform_support.WINDOWS
                else ("copilot.exe" if platform_support.WINDOWS else "copilot")
            )
            program = folder / name
            program.write_bytes(b"")
            program.chmod(0o755)
            installed.append(str(program))
        environment = mock.patch.dict(os.environ, variables)
        environment.start()
        self.addCleanup(environment.stop)
        if not platform_support.WINDOWS:
            windows_reading = mock.patch.object(
                executable_locator, "shell_script", side_effect=lambda path: Path(path).parent == folders[0]
            )
            windows_reading.start()
            self.addCleanup(windows_reading.stop)
        return installed

    def copilot_lines(self, located: dict[str, str]) -> dict[str, list[str]]:
        """check's copilot lines by their group, each on one line, with the real locator finding Copilot."""
        groups = self.report_groups(self.check(Machine(located=located)).output, "CHECK")
        return {
            action: [" ".join(line.split()) for line in lines if line.startswith("copilot")]
            for action, lines in groups.items()
            if any(line.startswith("copilot") for line in lines)
        }

    def test_npm_copilot_alone_is_unusable_for_a_skill_that_declares_it_and_installed_for_verify(self) -> None:
        [script] = self.copilot_path("1.0.89")
        refusal = (
            f"GitHub Copilot CLI on PATH is a shell script, which Windows starts through a shell: {script}; install "
            "the program from WinGet (winget install GitHub.Copilot) or the GitHub release"
        )
        self.assertEqual(
            {
                "UNUSABLE": [f"copilot (used by operations; {refusal})"],
                "OPTIONAL": ["copilot 1.0.89 (used by Copilot verification)"],
            },
            self.copilot_lines({script: "GitHub Copilot CLI 1.0.89.\n"}),
        )

    def test_npm_copilot_alone_is_installed_when_no_skill_declares_it_since_only_verify_runs_it(self) -> None:
        set_tools(self, "core", ["gh"])
        [script] = self.copilot_path("1.0.89")
        self.assertEqual(
            {"OPTIONAL": ["copilot 1.0.89 (used by Copilot verification)"]},
            self.copilot_lines({script: "GitHub Copilot CLI 1.0.89.\n"}),
        )

    def test_an_old_npm_copilot_before_a_current_program_is_reported_for_verify_beside_the_skills_program(
        self,
    ) -> None:
        # The state a refusal's advice leaves when the npm install stays: verify starts the old script first on PATH.
        script, program = self.copilot_path("1.0.80", "1.0.110")
        self.assertEqual(
            {
                "OPTIONAL": ["copilot 1.0.110 (used by operations)"],
                "OUTDATED": ["copilot 1.0.80 (used by Copilot verification; needs 1.0.88 or newer)"],
            },
            self.copilot_lines({script: "GitHub Copilot CLI 1.0.80.\n", program: "GitHub Copilot CLI 1.0.110.\n"}),
        )

    def test_codex_before_0_88_is_outdated_because_verify_reads_whether_a_skill_is_enabled(self) -> None:
        # Codex CLI 0.88.0 is the first whose app-server skills/list answer says whether each skill is enabled.
        result = self.check(Machine(versions={"codex": "codex-cli 0.87.0\n"}))
        self.assertEqual(0, result.code, result.output)
        self.assertEqual(
            ["codex 0.87.0 (needs 0.88.0 or newer)"], self.report_groups(result.output, "CHECK")["OUTDATED"]
        )
        groups = self.report_groups(self.check(Machine(versions={"codex": "codex-cli 0.88.0\n"})).output, "CHECK")
        self.assertIn("codex 0.88.0 (used by Codex verification)", groups["OPTIONAL"])
        self.assertNotIn("OUTDATED", groups)

    def test_a_tool_every_user_declares_optional_is_optional(self) -> None:
        # dotnet-format reads a pull request's base through gh only when gh is there, so it declares gh optional.
        set_tools(self, "core", ["copilot"])
        set_tools(self, "reporter", [])
        set_tools(self, "reporter", ["gh"], key="optional_tools")
        set_tools(self, "formatter", ["gh"], key="optional_tools")
        result = self.check(Machine(missing=("gh",)))
        self.assertEqual(0, result.code, result.output)
        groups = self.report_groups(result.output, "CHECK")
        self.assertIn("gh (not installed; used by formatter, reporter)", groups["OPTIONAL"])
        self.assertNotIn("MISSING", groups)
        groups = self.report_groups(self.check(Machine()).output, "CHECK")
        self.assertIn("gh 2.97.0 (used by formatter, reporter)", groups["OPTIONAL"])
        set_tools(self, "reporter", ["gh"])
        set_tools(self, "reporter", [], key="optional_tools")
        groups = self.report_groups(self.check(Machine(missing=("gh",))).output, "CHECK")
        self.assertEqual(["gh (used by formatter, reporter)"], groups["MISSING"])

    def test_git_and_claude_code_versions_are_reported_for_a_bug_report(self) -> None:
        # The bug template asks for check's output alone, so check names the Git and Claude Code versions too, though
        # deploying from a source that is no Git checkout needs neither. Without Git the skills fail, but deploying
        # from such a source still works.
        groups = self.report_groups(self.check(Machine()).output, "CHECK")
        self.assertIn("Git 2.54.0 (used by every skill)", groups["FOUND"])
        self.assertIn("Claude Code 2.1.300 (used by every skill run in Claude Code)", groups["OPTIONAL"])
        result = self.check(Machine(missing=("git", "claude")))
        self.assertEqual(0, result.code, result.output)
        groups = self.report_groups(result.output, "CHECK")
        self.assertEqual(["Git (used by every skill)"], groups["MISSING"])
        self.assertIn("Claude Code (not installed; used by every skill run in Claude Code)", groups["OPTIONAL"])
        self.assertIn("Ready to deploy. Skills cannot use a missing, outdated, or unusable tool\n", result.output)

    def test_git_is_needed_to_deploy_from_a_git_checkout_so_check_blocks_without_it(self) -> None:
        # A deployment from a Git checkout records the commit it deployed and refuses without Git to read it, so check
        # reports Git with the tools needed to deploy, once, and is not ready to deploy without it.
        (self.source / ".git").mkdir()
        result = self.check(Machine(missing=("git",)))
        self.assertEqual(1, result.code, result.output)
        groups = self.report_groups(result.output, "CHECK")
        self.assertEqual(["Git (needed to deploy from a Git checkout; used by every skill)"], groups["MISSING"])
        self.assertIn("Install the missing tools before deploying", result.output)
        self.assertNotIn("Ready to deploy.", result.output)
        result = self.check(Machine())
        self.assertEqual(0, result.code, result.output)
        found = self.report_groups(result.output, "CHECK")["FOUND"]
        self.assertIn("Git 2.54.0 (needed to deploy from a Git checkout; used by every skill)", found)
        self.assertNotIn("Git 2.54.0 (used by every skill)", found)
        self.assertEqual(1, result.output.count("Git 2.54.0"), result.output)

    def test_a_git_too_old_for_repo_cleanup_is_found_and_the_line_names_the_skill_and_its_git(self) -> None:
        # Only repo-cleanup needs Git 2.36, the first whose `worktree list` takes -z, so an older Git serves every other
        # skill and a deployment: its line says who needs which Git, whichever line it is, and stays FOUND.
        needs = "; repo-cleanup needs 2.36 or newer"
        versions = (
            ("git version 2.34.1\n", "2.34.1", needs),
            ("git version 2.35.9.windows.1\n", "2.35.9", needs),
            ("git version 2.36\n", "2.36", ""),
            ("git version 2.36.0\n", "2.36.0", ""),
            ("git version 3.0.0\n", "3.0.0", ""),
        )
        for uses in ("used by every skill", "needed to deploy from a Git checkout; used by every skill"):
            if uses.startswith("needed"):
                (self.source / ".git").mkdir()
            for printed, version, said in versions:
                with self.subTest(uses=uses, version=version):
                    result = self.check(Machine(versions={"git": printed}))
                    self.assertEqual(0, result.code, result.output)
                    groups = self.report_groups(result.output, "CHECK")
                    self.assertIn(f"Git {version} ({uses}{said})", groups["FOUND"])
                    self.assertNotIn("OUTDATED", groups)
            with self.subTest(uses=uses, version=None):
                # A version Git does not print is not known to be older, so the line claims nothing of it.
                groups = self.report_groups(self.check(Machine(versions={"git": "git\n"})).output, "CHECK")
                self.assertIn(f"Git ({uses})", groups["FOUND"])

    def test_the_skill_the_git_line_names_is_the_one_whose_scripts_list_worktrees(self) -> None:
        # A shipped skill that starts listing worktrees through git_worktrees, or a rename of the one that does, changes
        # who needs the newer Git, so the catalogue's names are held to the skills' own scripts.
        listing = {
            script.parents[1].name
            for script in file_presence.matching(REPOSITORY_ROOT / "skills", "*/scripts/*.py")
            if not script.name.startswith("test_")
            and script.name != "git_worktrees.py"
            and "git_worktrees.list_worktrees" in script.read_text(encoding="utf-8")
        }
        self.assertEqual({"repo-cleanup"}, listing)
        self.assertEqual({"repo-cleanup": (2, 36)}, tools.GIT.newer_for)

    def test_claude_code_before_2_1_295_is_outdated_because_the_reviewer_guard_must_block_when_it_cannot_run(
        self,
    ) -> None:
        # Claude Code 2.1.295 is the first that honors a hook's onFailure: block, which the code-review reviewer's
        # guard declares; an older one lets a call through when the guard cannot start or times out.
        result = self.check(Machine(versions={"claude": "2.1.294 (Claude Code)\n"}))
        self.assertEqual(0, result.code, result.output)
        groups = self.report_groups(result.output, "CHECK")
        self.assertEqual(["Claude Code 2.1.294 (needs 2.1.295 or newer)"], groups["OUTDATED"])
        self.assertNotIn("Claude Code 2.1.294 (used by every skill run in Claude Code)", groups["OPTIONAL"])
        self.assertIn("Ready to deploy. Skills cannot use a missing, outdated, or unusable tool\n", result.output)
        groups = self.report_groups(self.check(Machine(versions={"claude": "2.1.295 (Claude Code)\n"})).output, "CHECK")
        self.assertIn("Claude Code 2.1.295 (used by every skill run in Claude Code)", groups["OPTIONAL"])
        self.assertNotIn("OUTDATED", groups)

    def test_a_floored_tool_whose_version_cannot_be_read_is_unusable_never_found(self) -> None:
        # A version probe that fails or prints no version is no evidence that the tool meets its floor, so the tool is
        # reported unusable with the probe's reason, as pdftotext is, and a probe that reads one is still found.
        set_tools(self, "formatter", ["dotnet-format", "dotnet"])
        floors = {
            "gh": ("gh", "2.48.0"),
            "copilot": ("copilot", "1.0.88"),
            "codex": ("codex", "0.88.0"),
            "dotnet": ("dotnet", "9.0.200"),
            "claude": ("Claude Code", "2.1.295"),
        }
        catalogue = [*tools.VERIFY_TOOLS.values(), *tools.SKILL_TOOLS.values(), *tools.REPORTED_TOOLS]
        self.assertEqual(set(floors), {tool.name for tool in catalogue if tool.minimum})
        found = self.report_groups(self.check(Machine()).output, "CHECK")
        usable = [*found["FOUND"], *found["OPTIONAL"]]
        for name, (label, floor) in floors.items():
            version = tools.format_version(tools.parse_version(INSTALLED[name][1]) or ())
            self.assertTrue(any(line.startswith(f"{label} {version} (used by ") for line in usable), (name, usable))
            for machine, failure in (
                (Machine(statuses={name: 1}, versions={name: ""}), "failed with exit status 1"),
                (Machine(statuses={name: 1}, versions={name: " \r\n"}), "failed with exit status 1"),
                (Machine(statuses={name: -15}, versions={name: ""}), "failed with exit status -15 (status SIGTERM)"),
                (
                    Machine(statuses={name: 3_221_225_477}, versions={name: ""}),
                    "failed with exit status 3221225477 (status 0xC0000005)",
                ),
                (
                    Machine(statuses={name: 2}, versions={name: "error: no such option\r\n  usage: tool\n"}),
                    "failed with exit status 2: error: no such option usage: tool",
                ),
                (Machine(versions={name: ""}), "printed no version"),
                (Machine(versions={name: "no version\n  here\n"}), "printed no version, only: no version here"),
            ):
                with self.subTest(tool=name, failure=failure):
                    result = self.check(machine)
                    self.assertEqual(0, result.code, result.output)
                    groups = self.report_groups(result.output, "CHECK")
                    lines = [line for lines in groups.values() for line in lines if line.startswith(f"{label} ")]
                    self.assertEqual([f"{label} (version probe {failure}; needs {floor} or newer)"], lines)
                    self.assertIn(lines[0], groups["UNUSABLE"])
                    self.assertIn("Skills cannot use a missing, outdated, or unusable tool\n", result.output)

    def test_a_tool_whose_version_probe_cannot_start_is_unusable_and_the_check_finishes(self) -> None:
        # A program the system cannot start, as a script whose interpreter is gone, is reported unusable with what its
        # version probe met, floor or no floor, and the check prints its whole report and exits 0 for a tool only a
        # skill uses, as "When a command fails" in docs/installation.md promises.
        set_tools(self, "formatter", ["dotnet-format", "dotnet"])
        labels = {
            "gh": "gh",
            "copilot": "copilot",
            "codex": "codex",
            "dotnet": "dotnet",
            "dotnet-format": "dotnet-format",
            "claude": "Claude Code",
        }
        for name, label in labels.items():
            with self.subTest(tool=name):
                result = self.check(Machine(unstartable=(name,)))
                self.assertEqual(0, result.code, result.output)
                groups = self.report_groups(result.output, "CHECK")
                lines = [line for lines in groups.values() for line in lines if line.startswith(f"{label} ")]
                self.assertEqual([f"{label} (version probe could not start it: Exec format error)"], lines)
                self.assertIn(lines[0], groups["UNUSABLE"])
                self.assertIn("Deployed commit: ", result.output)
                self.assertIn("Skills cannot use a missing, outdated, or unusable tool\n", result.output)

    def test_a_tool_needed_to_deploy_whose_version_probe_cannot_start_is_unusable_and_blocks(self) -> None:
        # ShellCheck, PowerShell, and Git from a Git checkout are needed to deploy, so each is reported unusable and
        # the check, still whole, asks for it to be put right.
        (self.source / ".git").mkdir()
        for name, label, detail in (
            ("shellcheck", "ShellCheck", "needed to deploy"),
            ("powershell", "PowerShell", "needed to deploy"),
            ("git", "Git", "needed to deploy from a Git checkout; used by every skill"),
        ):
            with self.subTest(tool=name):
                result = self.check(Machine(unstartable=(name,)))
                self.assertEqual(1, result.code, result.output)
                groups = self.report_groups(result.output, "CHECK")
                expected = f"{label} ({detail}; version probe could not start it: Exec format error)"
                self.assertEqual([expected], groups["UNUSABLE"])
                self.assertIn("Put right what each unusable tool's line names before deploying", result.output)

    def test_a_codex_sandbox_probe_that_cannot_start_is_unusable_and_the_check_finishes(self) -> None:
        refused = OSError(8, "Exec format error", INSTALLED["codex"][0])
        result = self.check(Machine(settings=True, codex_probe=refused))
        self.assertEqual(0, result.code, result.output)
        [line] = [line for line in self.report_groups(result.output, "CHECK")["UNUSABLE"] if "sandbox" in line]
        self.assertEqual(
            "codex sandbox (codex debug prompt-input could not start: Exec format error; run 'codex --sandbox "
            'workspace-write debug prompt-input\' by hand to see why; see "Windows sandbox mode" in '
            "docs/codex-support.md)",
            " ".join(line.split()),
        )

    @unittest.skipIf(sys.platform == "win32", "Windows starts no script by its #! line")
    def test_a_skill_tool_whose_interpreter_is_gone_is_unusable_as_the_system_refuses_it(self) -> None:
        # The issue's reproduction, run for real: gh is a script whose #! interpreter does not exist.
        folder = Path(tempfile.mkdtemp(dir=self.root))
        script = folder / "gh"
        script.write_text("#!/no/such/interpreter\n", encoding="utf-8")
        script.chmod(0o755)
        machine = Machine()
        machine.installed["gh"] = (str(script), "")
        real = platform_support.run_tool

        def run_tool(arguments: list[str], environment: dict[str, str] | None = None, **options: Any) -> Any:
            if arguments[0] == str(script):
                return real(arguments, environment, **options)
            return machine.run_tool(arguments, options)

        with machine.patches(), mock.patch("deployer.platform_support.run_tool", side_effect=run_tool):
            result = self.run_cli("check")
        self.assertEqual(0, result.code, result.output)
        [line] = [line for line in self.report_groups(result.output, "CHECK")["UNUSABLE"] if line.startswith("gh ")]
        self.assertTrue(line.startswith("gh (version probe could not start it: "), line)

    def test_tools_no_skill_declares_are_not_listed(self) -> None:
        set_tools(self, "formatter", [])
        output = self.check(Machine(missing=("dotnet-format",))).output
        self.assertNotIn("dotnet-format", output)

    def record_commit(self, commit: str = COMMIT) -> None:
        self.make_config()
        with Machine().patches():
            self.deploy_ok("--all")
        data = self.manifest()
        data["sources"][SOURCE_ID]["source_commit"] = commit
        self.write_manifest(data)
        (self.source / ".git").mkdir()

    def deployed_line(self, output: str) -> str:
        # On "\n" alone, as check prints its lines, since a name can hold U+2028.
        return next(line for line in output.split("\n") if line.startswith("Deployed commit:"))

    def test_the_deployed_commit_is_described_from_the_source_checkout(self) -> None:
        self.record_commit()
        machine = Machine(describe="v0.1.0-14-g71ad815")
        result = self.check(machine)
        self.assertEqual(0, result.code, result.output)
        self.assertEqual(f"Deployed commit: v0.1.0-14-g71ad815 ({COMMIT})", self.deployed_line(result.output))
        checkout = [GIT, "-C", str(self.source)]
        self.assertEqual(
            [
                [*checkout, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{COMMIT}^{{commit}}"],
                [*checkout, "describe", "--tags", "--always", COMMIT],
            ],
            machine.git_calls,
        )

    def test_the_deployed_commit_is_read_from_a_manifest_another_deployment_is_replacing(self) -> None:
        # check takes no lock, so on Windows its read may meet a deployment's replace: the open refused, or the name
        # hidden, for a moment. It waits that out and reads the manifest, never taking it for none.
        self.record_commit()
        for hidden, refused in ((1, 0), (0, 2)):
            with self.subTest(hidden=hidden, refused=refused):
                with meeting_a_replace(self.manifest_file, hidden=hidden, refused=refused) as events:
                    result = self.check(Machine())
                self.assertEqual(0, result.code, result.output)
                self.assertEqual(f"Deployed commit: {COMMIT}", self.deployed_line(result.output))
                self.assertEqual(["absent"] * hidden + ["present"] + ["refused"] * refused + ["read"], events)

    def test_the_deployed_commit_is_the_full_hash_when_the_checkout_holds_no_such_commit_or_git_is_missing(
        self,
    ) -> None:
        self.record_commit()
        machine = Machine()
        self.assertEqual(f"Deployed commit: {COMMIT}", self.deployed_line(self.check(machine).output))
        # The commit lookup, then commit_of's second, which finds the name is no ref; git describe is not asked.
        checkout = [GIT, "-C", str(self.source)]
        self.assertEqual(
            [
                [*checkout, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{COMMIT}^{{commit}}"],
                [*checkout, "rev-parse", "--verify", "--quiet", "--symbolic-full-name", "--end-of-options", COMMIT],
            ],
            machine.git_calls,
            "git describe is not asked about a commit git says is not there",
        )
        self.assertEqual(f"Deployed commit: {COMMIT}", self.deployed_line(self.check(Machine(missing=("git",))).output))

    def test_the_deployed_commit_is_the_full_hash_when_git_answers_the_source_is_no_repository(self) -> None:
        self.record_commit()
        machine = Machine(describe="v0.1.0", rev_parse_failure="fatal: not a git repository: .git\n")
        result = self.check(machine)
        self.assertEqual(0, result.code, result.output)
        self.assertEqual(f"Deployed commit: {COMMIT}", self.deployed_line(result.output))
        self.assertEqual(1, len(machine.git_calls), "git describe is not asked in a folder git says is no repository")
        # The control: any other failure of the same lookup fails the check, so only git's no-repository answer passes.
        result = self.check(Machine(describe="v0.1.0", rev_parse_failure="fatal: bad object\n"))
        self.assertEqual(1, result.code, result.output)
        self.assertIn(": fatal: bad object\n", result.output)

    def test_a_describe_answer_loses_only_the_line_end_git_wrote(self) -> None:
        # Git ends its answer with "\n", or "\r\n" through a text-mode layer; every other character is the name's, a
        # trailing U+2028 or letter included.
        self.record_commit()
        for answer, name in (
            ("v1.0.0\r", "v1.0.0"),
            (f"v1.0.0{chr(0x2028)}", f"v1.0.0{chr(0x2028)}"),
            ("v1.0.0X", "v1.0.0X"),
            (" v1.0.0 ", " v1.0.0 "),
        ):
            with self.subTest(answer=answer):
                result = self.check(Machine(describe=answer))
                self.assertEqual(0, result.code, result.output)
                self.assertEqual(f"Deployed commit: {name} ({COMMIT})", self.deployed_line(result.output))
        # A line end before the name is not removed, so an answer whose name starts on its second line is refused.
        self.assertEqual(1, self.check(Machine(describe="\r\nv1.0.0")).code)

    def test_git_runs_within_the_tool_deadline_with_its_warnings_apart_from_its_answer(self) -> None:
        # A warning on stderr beside a describe that succeeds is no part of the name, since stderr is kept apart.
        self.record_commit()
        machine = Machine(describe="v1-0-g71ad815", describe_warning="warning: tag 'v1' is really 'v1.0' here\n")
        result = self.check(machine)
        self.assertEqual(0, result.code, result.output)
        self.assertEqual(f"Deployed commit: v1-0-g71ad815 ({COMMIT})", self.deployed_line(result.output))
        expected = {"timeout": platform_support.TOOL_DEADLINE_SECONDS, "separate_errors": True}
        self.assertEqual([expected, expected], machine.git_options)

    def test_a_describe_answer_that_is_not_one_name_fails_the_check(self) -> None:
        self.record_commit()
        shown = platform_support.normalize(self.source)
        for answer, flat in (("a\nb", "a b"), ("", "")):
            with self.subTest(answer=answer):
                result = self.check(Machine(describe=answer))
                self.assertEqual(1, result.code, result.output)
                self.assert_refusal(
                    result.output,
                    f"ERROR: Cannot describe the deployed commit {COMMIT} in {shown}: git describe answered "
                    f"'{flat}', not one name",
                    "Rename the tag git describe names so it holds no line break, then retry.",
                )

    def test_a_deployed_commit_git_cannot_describe_fails_the_check_with_gits_reason(self) -> None:
        self.record_commit()
        machine = Machine(describe="v0.1.0", describe_failure="fatal: bad config line 1 in file .git/config\n")
        result = self.check(machine)
        self.assertEqual(1, result.code, result.output)
        self.assertIn(
            f"ERROR: Cannot describe the deployed commit {COMMIT} in {platform_support.normalize(self.source)}: "
            "fatal: bad config line 1 in file .git/config\n"
            "Put right what Git reports in the checkout, then retry.\n",
            result.output,
        )

    def test_the_deployed_commit_is_the_full_hash_when_the_source_is_no_git_checkout(self) -> None:
        self.record_commit()
        (self.source / ".git").rmdir()
        machine = Machine(describe="v0.1.0")
        self.assertEqual(f"Deployed commit: {COMMIT}", self.deployed_line(self.check(machine).output))
        self.assertEqual([], machine.git_calls)

    def test_the_deployed_commit_is_unknown_when_none_is_recorded(self) -> None:
        self.make_config()
        with Machine().patches():
            self.deploy_ok("--all")
        machine = Machine(describe="v0.1.0")
        self.assertEqual("Deployed commit: unknown", self.deployed_line(self.check(machine).output))
        self.assertEqual([], machine.git_calls)

    def test_check_takes_no_arguments_besides_help(self) -> None:
        result = self.check(Machine(), "--all")
        self.assertEqual(2, result.code)
        self.assertIn(
            f"ERROR: unrecognized arguments: --all\nRun '{DEPLOY_COMMAND} check --help' for usage.", result.output
        )
        result = self.check(Machine(), "--help")
        self.assertEqual(0, result.code)
        self.assertIn("List the tools the deployer and the skills need, with their versions,\n", result.output)


EMULATED_WINDOWS = platform_support.MachineFacts("win32", "10.0.26100", "arm64", "x86_64", 64, True)
WINDOWS_TESTED = (
    'Windows is tested natively on x86_64 with a 64-bit Python; see "Tested platforms" in docs/installation.md'
)
EMULATED_LINE = (
    "Platform Windows build 10.0.26100, arm64, x86_64 64-bit Python under emulation (arm64 is untested; an emulated "
    f"Python is untested; {WINDOWS_TESTED})"
)


class PlatformLineTests(DeployerTestCase):
    """check's Platform line: the machine's facts, injected, against tools.TESTED_PLATFORMS. A machine outside it is
    UNTESTED, which warns and changes no exit status."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.make_source_json()
        self.make_skill("plain", "Plain")

    def platform(self, facts: platform_support.MachineFacts) -> tuple[str, str]:
        """The action and the text of the Platform line check prints for these facts, its exit status 0."""
        with Machine(facts=facts).patches():
            result = self.run_cli("check")
        self.assertEqual(0, result.code, result.output)
        groups = self.report_groups(result.output, "CHECK")
        [found] = [
            (action, " ".join(line.split()))
            for action, lines in groups.items()
            for line in lines
            if line.startswith("Platform ")
        ]
        return found

    def test_a_tested_windows_and_mac_are_called_tested_platforms(self) -> None:
        mac = platform_support.MachineFacts("darwin", "15.2", "arm64", "arm64", 64, False)
        for facts, text in (
            (TESTED_WINDOWS, TESTED_LINE),
            (mac, "Platform macOS 15.2, arm64, 64-bit Python (a tested platform)"),
        ):
            with self.subTest(platform=facts.platform):
                self.assertEqual(("FOUND", text), self.platform(facts))

    def test_linux_says_what_is_tested_and_that_it_shows_no_emulation_never_that_it_is_tested(self) -> None:
        facts = platform_support.MachineFacts("linux", "6.8.0-1017-azure", "x86_64", "x86_64", 64, None)
        self.assertEqual(
            (
                "FOUND",
                "Platform Linux 6.8.0-1017-azure, x86_64, 64-bit Python (tested natively on x86_64 with a 64-bit "
                "Python; Linux does not show whether a Python runs under emulation)",
            ),
            self.platform(facts),
        )

    def test_each_fact_outside_the_tested_platform_is_named(self) -> None:
        mac = 'macOS is tested natively on arm64 with a 64-bit Python; see "Tested platforms" in docs/installation.md'
        linux = (
            'Linux is tested natively on x86_64 with a 64-bit Python; see "Tested platforms" in docs/installation.md'
        )
        for facts, text in (
            (EMULATED_WINDOWS, EMULATED_LINE),
            (
                platform_support.MachineFacts("win32", "10.0.26100", "x86_64", "x86", 32, False),
                "Platform Windows build 10.0.26100, x86_64, x86 32-bit Python (a 32-bit Python is untested; "
                f"{WINDOWS_TESTED})",
            ),
            (
                platform_support.MachineFacts("win32", "10.0.26100", "arm64", "x86", 32, True),
                "Platform Windows build 10.0.26100, arm64, x86 32-bit Python under emulation (arm64 is untested; a "
                f"32-bit Python is untested; an emulated Python is untested; {WINDOWS_TESTED})",
            ),
            (
                platform_support.MachineFacts("darwin", "15.2", "arm64", "x86_64", 64, True),
                "Platform macOS 15.2, arm64, x86_64 64-bit Python under emulation (an emulated Python is untested; "
                f"{mac})",
            ),
            (
                platform_support.MachineFacts("darwin", "13.6", "x86_64", "x86_64", 64, False),
                f"Platform macOS 13.6, x86_64, 64-bit Python (x86_64 is untested; {mac})",
            ),
            (
                platform_support.MachineFacts("linux", "6.8.0", "arm64", "arm64", 64, None),
                f"Platform Linux 6.8.0, arm64, 64-bit Python (arm64 is untested; {linux})",
            ),
            (
                platform_support.MachineFacts("linux", "6.8.0", "x86_64", "x86_64", 32, None),
                f"Platform Linux 6.8.0, x86_64, 32-bit Python (a 32-bit Python is untested; {linux})",
            ),
            (
                platform_support.MachineFacts("win32", "10.0.26100", "0x1c4", "x86", 32, None),
                "Platform Windows build 10.0.26100, 0x1c4, x86 32-bit Python (0x1c4 is untested; a 32-bit Python is "
                "untested; whether its Python runs under emulation could not be read; "
                f"{WINDOWS_TESTED})",
            ),
        ):
            with self.subTest(facts=facts):
                self.assertEqual(("UNTESTED", text), self.platform(facts))

    def test_a_fact_that_could_not_be_read_is_unknown_and_never_called_tested(self) -> None:
        mac = 'macOS is tested natively on arm64 with a 64-bit Python; see "Tested platforms" in docs/installation.md'
        for facts, text in (
            (
                platform_support.MachineFacts("win32", None, None, "x86_64", 64, None),
                "Platform Windows build unknown, machine unknown, x86_64 64-bit Python (its machine could not be "
                f"read; whether its Python runs under emulation could not be read; {WINDOWS_TESTED})",
            ),
            (
                platform_support.MachineFacts("darwin", None, None, "arm64", 64, None),
                "Platform macOS unknown, machine unknown, arm64 64-bit Python (its machine could not be read; whether "
                f"its Python runs under emulation could not be read; {mac})",
            ),
        ):
            with self.subTest(facts=facts):
                self.assertEqual(("UNTESTED", text), self.platform(facts))
        # A Linux build that could not be read is unknown, and with no floor declared it is no reason.
        facts = platform_support.MachineFacts("linux", None, "x86_64", "x86_64", 64, None)
        self.assertEqual("FOUND", self.platform(facts)[0])

    def test_a_build_floor_names_a_build_before_it_or_one_that_could_not_be_read(self) -> None:
        floored = (tools.PlatformEntry("win32", frozenset({"x86_64"}), frozenset({64}), (10, 0, 22000)),)
        tested = 'Windows is tested natively on x86_64 with a 64-bit Python, build 10.0.22000 or later; see "Tested'
        for build, reason in (
            ("10.0.19045", "builds before 10.0.22000 are untested"),
            (None, "its build could not be read"),
            ("10.0.22000", None),
        ):
            facts = platform_support.MachineFacts("win32", build, "x86_64", "x86_64", 64, False)
            with self.subTest(build=build), mock.patch.object(tools, "TESTED_PLATFORMS", floored):
                action, text = self.platform(facts)
                if reason is None:
                    self.assertEqual("FOUND", action)
                else:
                    self.assertEqual("UNTESTED", action)
                    self.assertIn(f"({reason}; {tested}", text)

    def test_a_refusal_on_an_untested_machine_names_the_machine_beside_it(self) -> None:
        # Under a Python whose thread capture Windows refuses, every tool is refused before check can report.
        refused = DeployError(
            "ERROR: git.exe could not be run with an end to every process it starts: it could not be resumed in its "
            "Windows job object: PssCaptureSnapshot failed: [WinError 50] The request is not supported.",
            "The tool was C:/tools/git.exe. Check that it runs by itself, then retry.",
        )
        for facts, named in ((EMULATED_WINDOWS, True), (TESTED_WINDOWS, False)):
            with self.subTest(facts=facts), Machine(facts=facts).patches():
                with mock.patch("deployer.platform_support.run_tool", side_effect=refused):
                    result = self.run_cli("check")
                self.assertEqual(1, result.code, result.output)
                self.assertIn("PssCaptureSnapshot failed", result.stderr)
                self.assertNotIn("=== CHECK ===", result.output)
                flat = " ".join(result.stderr.split())
                self.assertEqual(named, f"UNTESTED: {EMULATED_LINE}" in flat, result.stderr)
                if named:
                    self.assertLess(flat.index("UNTESTED:"), flat.index("PssCaptureSnapshot"))
                self.assertNotIn("Platform", result.stdout)

    def test_the_machine_is_read_before_any_program_starts(self) -> None:
        order: list[str] = []
        machine = Machine()
        with machine.patches():
            real_run = platform_support.run_tool

            def facts() -> platform_support.MachineFacts:
                order.append("facts")
                return TESTED_WINDOWS

            def run(*arguments: Any, **options: Any) -> platform_support.ToolResult:
                order.append("tool")
                return real_run(*arguments, **options)

            with (
                mock.patch("deployer.platform_support.machine_facts", side_effect=facts),
                mock.patch("deployer.platform_support.run_tool", side_effect=run),
            ):
                self.assertEqual(0, self.run_cli("check").code)
        self.assertEqual("facts", order[0])
        self.assertIn("tool", order)

    def test_the_tested_platforms_are_the_legs_variants_and_each_supported_platform_has_one(self) -> None:
        self.assertEqual(
            {
                ("win32", frozenset({"x86_64"}), frozenset({64}), ()),
                ("linux", frozenset({"x86_64"}), frozenset({64}), ()),
                ("darwin", frozenset({"arm64"}), frozenset({64}), ()),
            },
            {dataclasses.astuple(entry) for entry in tools.TESTED_PLATFORMS},
        )
        self.assertEqual({"win32", "linux", "darwin"}, set(platform_support.SUPPORTED_PLATFORMS))
        self.assertEqual(
            set(platform_support.SUPPORTED_PLATFORMS), {entry.platform for entry in tools.TESTED_PLATFORMS}
        )

    def test_each_cell_renders_on_its_own_and_the_sentence_is_built_from_them(self) -> None:
        wide = tools.PlatformEntry("win32", frozenset({"x86_64", "arm64"}), frozenset({64, 32}), (10, 0, 22000))
        self.assertEqual("arm64 or x86_64", tools.machines_text(wide))
        self.assertEqual("32-bit or 64-bit", tools.bits_text(wide))
        self.assertEqual("10.0.22000", tools.floor_text(wide))
        self.assertEqual(
            "tested natively on arm64 or x86_64 with a 32-bit or 64-bit Python, build 10.0.22000 or later",
            tools.tested_text(wide),
        )
        self.assertEqual("none", tools.floor_text(tools.tested_platform("linux")))

    def test_the_report_puts_what_needs_attention_first_and_an_untested_machine_before_what_was_found(self) -> None:
        order = ["MISSING", "OUTDATED", "UNUSABLE", "UNTESTED", "FOUND", "OPTIONAL"]
        lines = [ReportLine(f"{action.lower()} tool", action) for action in reversed(order)]
        self.assertNotEqual(order, [line.action for line in lines])
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            print_report("CHECK", CHECK_ACTIONS, lines)
        headings = [line.split(" (")[0] for line in printed.getvalue().splitlines() if line.endswith("(1):")]
        self.assertEqual(order, headings)
        self.assertEqual(
            "tested natively on x86_64 with a 64-bit Python", tools.tested_text(tools.tested_platform("linux"))
        )


class DeployWarningTests(DeployerTestCase):
    def test_deploying_warns_about_missing_tools_of_selected_skills(self) -> None:
        self.make_source_json()
        self.make_skill("reporter", "Reporter")
        self.make_skill("plain", "Plain")
        set_tools(self, "reporter", ["gh", "copilot"])
        self.make_config()
        with Machine(missing=("gh", "copilot")).patches():
            output = self.deploy_ok("--all", "--dry-run").output
            self.assertIn(
                "\nWARNING: Selected skills use tools that are not installed:\n"
                "  gh (used by reporter)\n"
                "Those skills will fail until the tools are installed.\n"
                f"Run '{DEPLOY_COMMAND} check' for details.\n",
                output,
            )
            self.assertNotIn("copilot", output)
            menu_selection = self.selection_number("plain")
            self.assertNotIn("WARNING", self.deploy_ok("--dry-run", stdin=f"{menu_selection}\n").output)
        with Machine().patches():
            self.assertNotIn("WARNING", self.deploy_ok("--all", "--dry-run").output)

    def test_deploying_does_not_warn_about_a_missing_optional_tool(self) -> None:
        self.make_source_json()
        self.make_skill("reporter", "Reporter")
        set_tools(self, "reporter", ["gh"], key="optional_tools")
        self.make_config()
        with Machine(missing=("gh",)).patches():
            self.assertNotIn("WARNING", self.deploy_ok("--all", "--dry-run").output)


class InstallationGuideTests(unittest.TestCase):
    def test_the_section_install_messages_name_exists(self) -> None:
        guide = (REPOSITORY_ROOT / "docs" / "installation.md").read_text(encoding="utf-8")
        self.assertIsNotNone(markdown_section(guide, "## Installing the tools"))

    def test_the_sections_the_setting_lines_name_exist(self) -> None:
        guide = (REPOSITORY_ROOT / "docs" / "codex-support.md").read_text(encoding="utf-8")
        for section in ("Windows sandbox mode", "Python app execution aliases", "PowerShell app execution alias"):
            with self.subTest(section=section):
                self.assertIsNotNone(markdown_section(guide, f"## {section}"))


class StandardCommandTests(unittest.TestCase):
    def test_standard_commands_are_the_documented_set(self) -> None:
        # "Commands skills may run" in docs/adding-a-skill.md lists these; the platform's part comes from
        # platform_support: Python as python, Windows PowerShell, and cygpath on Windows, and python3 elsewhere.
        platform = {"python", "powershell", "cygpath"} if platform_support.WINDOWS else {"python3"}
        self.assertEqual(
            frozenset(
                {
                    *platform,
                    "git",
                    "bash",
                    "sh",
                    "pwsh",
                    "awk",
                    "basename",
                    "cat",
                    "cmp",
                    "comm",
                    "cp",
                    "curl",
                    "cut",
                    "date",
                    "diff",
                    "dirname",
                    "env",
                    "expr",
                    "find",
                    "grep",
                    "gzip",
                    "head",
                    "ls",
                    "mkdir",
                    "mktemp",
                    "mv",
                    "od",
                    "paste",
                    "ps",
                    "readlink",
                    "realpath",
                    "rm",
                    "rmdir",
                    "sed",
                    "seq",
                    "sleep",
                    "sort",
                    "stat",
                    "tail",
                    "tar",
                    "tee",
                    "touch",
                    "tr",
                    "uniq",
                    "wc",
                    "xargs",
                }
            ),
            tools.STANDARD_COMMANDS,
        )


class CodexSandboxProbeTests(unittest.TestCase):
    """The sandbox mode Codex CLI would use, read from the documented probe that starts no model."""

    def mode(self, result: platform_support.ToolResult | Exception) -> tuple[tools.CodexSandbox, list[list[str]]]:
        calls: list[list[str]] = []

        def run(arguments: list[str], environment: dict[str, str] | None = None) -> platform_support.ToolResult:
            calls.append(arguments)
            if isinstance(result, Exception):
                raise result
            return result

        with mock.patch.object(platform_support, "run_tool", side_effect=run):
            return tools.codex_sandbox_mode("C:/tools/codex.exe"), calls

    def test_the_probe_runs_the_documented_command_and_reads_the_mode(self) -> None:
        for mode in ("workspace-write", "read-only", "danger-full-access"):
            with self.subTest(mode=mode):
                found, calls = self.mode(platform_support.ToolResult(0, prompt_input(mode)))
                self.assertEqual(tools.CodexSandbox(mode), found)
                # Codex's own --sandbox flag, before the subcommand, which takes none, in place of the -c
                # sandbox_mode override Codex deprecated.
                probe = ["C:/tools/codex.exe", "--sandbox", "workspace-write", "debug", "prompt-input"]
                self.assertEqual([probe], calls)

    def test_the_deployable_workflow_runs_the_probe_check_runs(self) -> None:
        # The workflow's Windows job spells the probe in PowerShell; it is held to the command check builds, so a
        # change to one is a change to both.
        workflow = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "deployable.yml"
        probes = [line.strip() for line in workflow.read_text(encoding="utf-8").splitlines() if "prompt-input" in line]
        probe = " ".join(tools.codex_sandbox_command("codex"))
        self.assertEqual([f"$probe = ({probe} 2>&1 | Out-String)"], [line for line in probes if "$probe" in line])

    def test_a_failed_or_silent_probe_names_no_mode_and_says_why_on_one_line_or_by_its_exit_code(self) -> None:
        failed = "codex debug prompt-input failed with exit code"
        for result, unread in (
            (
                platform_support.ToolResult(1, "Error loading config.toml:\r\n  unknown variant `bogus`\n"),
                f"{failed} 1: Error loading config.toml: unknown variant `bogus`",
            ),
            (platform_support.ToolResult(1, ""), f"{failed} 1"),
            (platform_support.ToolResult(2, " \r\n"), f"{failed} 2"),
            (
                platform_support.ToolResult(0, "error: unknown subcommand 'debug'\n"),
                "codex debug prompt-input named no sandbox mode",
            ),
        ):
            with self.subTest(result=result):
                self.assertEqual(tools.CodexSandbox(None, unread), self.mode(result)[0])

    def test_an_unfinished_probe_stops_with_the_deadline_rather_than_naming_no_mode(self) -> None:
        timed_out = platform_support.ToolTimedOut("C:/tools/codex.exe", 600)
        with self.assertRaises(platform_support.ToolTimedOut) as raised:
            self.mode(timed_out)
        self.assertIs(timed_out, raised.exception)


class VersionTests(unittest.TestCase):
    def test_verify_runtimes_are_catalogued_with_their_floors(self) -> None:
        from deployer import discovery

        self.assertEqual({"codex", "copilot"}, set(discovery.RUNTIMES))
        self.assertEqual(set(discovery.RUNTIMES), set(tools.VERIFY_TOOLS))
        self.assertEqual(
            {"codex": (0, 88, 0), "copilot": (1, 0, 88)},
            {name: tool.minimum for name, tool in tools.VERIFY_TOOLS.items()},
        )
        self.assertEqual((1, 0, 88), tools.SKILL_TOOLS["copilot"].minimum, "the skills' Copilot has verify's floor")
        self.assertNotIn("codex", tools.SKILL_TOOLS, "no skill runs Codex CLI")

    def test_the_runtime_tool_floors_table_lists_every_floor_the_catalogue_checks(self) -> None:
        # docs/dependency-updates.md owns every floor, so its table and the catalogue both name these.
        floors = {"gh": "2.48.0", "codex": "0.88.0", "copilot": "1.0.88", "dotnet": "9.0.200", "claude": "2.1.295"}
        reported = {tool.name: tool for tool in tools.REPORTED_TOOLS}
        catalogued = {
            name: ".".join(map(str, tool.minimum))
            for name, tool in {**tools.SKILL_TOOLS, **tools.VERIFY_TOOLS, **reported}.items()
            if tool.minimum
        }
        self.assertEqual(floors, catalogued)
        text = (REPOSITORY_ROOT / "docs" / "dependency-updates.md").read_text(encoding="utf-8")
        section = markdown_section(text, "## Runtime tool floors")
        assert section is not None
        self.assertEqual(floors, dict(re.findall(r"(?m)^\| `([a-z-]+)` \| ([0-9.]+) \|", section)))
        self.assertIs(MINIMUMS, tools.SKILL_TOOLS["pdftotext"].provider_minimum)
        self.assertEqual({"Xpdf": (4, 6), "Poppler": (26, 10, 0)}, MINIMUMS)
        # Each provider's floor as the vendor numbers it.
        for row in ("| `pdftotext` (Xpdf) | 4.06 |", "| `pdftotext` (Poppler) | 26.10.0 |"):
            self.assertIn(row, section)

    def test_the_pdftotext_entry_sets_nothing_the_probe_does_not_read(self) -> None:
        # pdf_tool owns the probe's arguments and each provider's exit statuses, so the entry names only where to
        # find the tool, its floors, and what pdf_tool's refusals tell the user to install; every other field is the
        # default.
        entry = tools.SKILL_TOOLS["pdftotext"]
        default = tools.Tool("pdftotext", "pdftotext", entry.locate)
        changed = {
            field.name
            for field in dataclasses.fields(tools.Tool)
            if getattr(entry, field.name) != getattr(default, field.name)
        }
        self.assertEqual({"provider_minimum", "install_hint"}, changed)
        self.assertEqual(INSTALL, entry.install_hint)
        self.assertNotIn("version_statuses", {field.name for field in dataclasses.fields(tools.Tool)})
        with (
            mock.patch("deployer.platform_support.find_executables", return_value=["C:/tools/pdftotext.exe"]),
            mock.patch("deployer.platform_support.run_tool") as run_tool,
            mock.patch("deployer.tools.probe_pdftotext", side_effect=lambda path: parse_banner(XPDF_4_06, 99)),
        ):
            probe = tools.probe(entry)
        run_tool.assert_not_called()
        resolved = str(Path("C:/tools/pdftotext.exe").resolve())
        self.assertEqual((resolved, (4, 6), None, ()), (probe.path, probe.version, probe.refusal, probe.skipped))

    def test_parse_version_reads_the_first_dotted_number(self) -> None:
        for output, expected in (
            ("gh version 2.97.0 (2026-07-31)", (2, 97, 0)),
            ("codex-cli 0.160.0", (0, 160, 0)),
            ("ShellCheck - shell script analysis tool\nversion: 0.9.0\nlicense: GNU", (0, 9, 0)),
            ("GitHub Copilot CLI 1.0.89.\nRun 'copilot update'", (1, 0, 89)),
            ("7.6", (7, 6)),
            ("PowerShell 7.5.1.2", (7, 5, 1)),
            ("tool version 12", None),
            ("no version here", None),
        ):
            with self.subTest(output=output):
                self.assertEqual(expected, tools.parse_version(output))

    def test_each_runtimes_captured_version_reads_as_the_version_its_capture_records(self) -> None:
        # Real --version output, captured with its provenance in tests/fixtures/captured-output/provenance.json:
        # Copilot CLI's second line and its trailing period included.
        captured = REPOSITORY_ROOT / "tests" / "fixtures" / "captured-output"
        recorded = json.loads((captured / "provenance.json").read_text(encoding="utf-8"))["samples"]
        for sample, runtime in (
            ("claude/version.txt", "claude-code"),
            ("codex/version.txt", "codex"),
            ("copilot/version.txt", "copilot-cli"),
        ):
            with self.subTest(sample=sample):
                expected = tuple(map(int, recorded[sample]["versions"][runtime].split(".")))
                output = (captured / sample).read_text(encoding="utf-8")
                self.assertEqual(expected, tools.parse_version(output))
                if runtime == "copilot-cli":
                    self.assertEqual(expected, review_hosts.parse_copilot_version(output))

    def test_minimum_python_is_pinned_and_the_deployer_reads_ejryan89_skill_core_s(self) -> None:
        # A pinned contract value. deploy.py checks it through console, and the deployer reads the one declaration,
        # so no copy can drift from it.
        self.assertEqual((3, 14, 0), python_floor.MINIMUM_PYTHON)
        self.assertIs(python_floor.MINIMUM_PYTHON, tools.MINIMUM_PYTHON)
        for version, shown in (((3, 11, 4), "3.11.4"), ((3, 12, 16), "3.12.16"), ((3, 13, 18), "3.13.18")):
            captured = io.StringIO()
            with (
                self.subTest(version=version),
                contextlib.redirect_stderr(captured),
                self.assertRaises(SystemExit) as raised,
            ):
                python_floor.require(version)
            self.assertEqual(1, raised.exception.code)
            self.assertEqual(
                f"\nERROR: Python 3.14.0 or newer is required; this is Python {shown}.\n"
                'See "Installing the tools" in docs/installation.md.\n\n',
                captured.getvalue(),
            )
        python_floor.require((3, 14, 0))
        python_floor.require()

    def test_deploy_py_and_its_console_setup_parse_as_python_3_7(self) -> None:
        # deploy.py imports ejryan89-skill-core's console module, which imports python_floor first, so an older Python
        # reaches the check only while these files keep to a grammar it reads; tests/validation/entry_point_floor.py
        # holds every entry point to 3.8's, and deploy.py keeps to 3.7's as it did before.
        for path in (
            REPOSITORY_ROOT / "deploy.py",
            REPOSITORY_ROOT / "skills" / "ejryan89-skill-core" / "scripts" / "console.py",
            REPOSITORY_ROOT / "skills" / "ejryan89-skill-core" / "scripts" / "python_floor.py",
        ):
            with self.subTest(path=path.name):
                ast.parse(path.read_text(encoding="utf-8"), feature_version=(3, 7))
        with self.assertRaises(SyntaxError):
            ast.parse("if (found := 1):\n    pass\n", feature_version=(3, 7))


# Run deploy.py as written in a child Python that reports itself as a 3.13 release, then name every deployer
# module the child imported: argv[1] is the checkout copy, and the rest deploy.py's.
OLDER_PYTHON = r"""
import runpy, sys
root = sys.argv.pop(1)
sys.version_info = (3, 13, 18, "final", 0)
sys.argv[0] = root + "/deploy.py"
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
finally:
    print(sorted(name for name in sys.modules if name.partition(".")[0] == "deployer"))
"""


class OlderPythonTests(DeployerTestCase):
    """deploy.py refuses a Python older than the floor before it imports the deployer, so no command runs on it."""

    def test_deploy_py_refuses_an_older_python_before_it_imports_the_deployer(self) -> None:
        environment = dict(os.environ)
        environment.update({"HOME": str(self.home), "USERPROFILE": str(self.home)})
        for arguments in (("check",), ("--all", "--dry-run"), ("--all",), ("--all", "--at", "v1.0.0")):
            with self.subTest(arguments=arguments):
                result = self.run_in_checkout(OLDER_PYTHON, *arguments, environment=environment)
                self.assertEqual(1, result.code, result.stdout + result.stderr)
                self.assertEqual("[]\n", result.stdout)
                self.assertEqual(
                    "\nERROR: Python 3.14.0 or newer is required; this is Python 3.13.18.\n"
                    'See "Installing the tools" in docs/installation.md.\n\n',
                    result.stderr,
                )
        self.assertFalse(self.manifest_file.exists())


class LocatorFixture(unittest.TestCase):
    """A sanitized fixture: PATH is one empty folder, and the local application data folder is a fresh one with an
    empty WinGet Links folder, so the only programs `check` and a skill find are the ones a test installs. Off
    Windows, where no package manager links commands into a folder of its own, `links` is the folder PATH names
    after the first, the place the locator looks once the first has no such program."""

    @override
    def setUp(self) -> None:
        super().setUp()
        temporary = tempfile.TemporaryDirectory(prefix="shared locator ")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.path_folder = root / "on path"
        self.path_folder.mkdir()
        if platform_support.WINDOWS:
            self.links = root / "local app data" / "Microsoft" / "WinGet" / "Links"
            variables = {
                "PATH": str(self.path_folder),
                "PATHEXT": ".com;.exe",
                "LOCALAPPDATA": str(root / "local app data"),
            }
        else:
            self.links = root / "later on path"
            variables = {"PATH": f"{self.path_folder}{os.pathsep}{self.links}"}
        self.links.mkdir(parents=True)
        environment = mock.patch.dict(os.environ, variables)
        environment.start()
        self.addCleanup(environment.stop)

    def install(self, folder: Path, name: str) -> Path:
        """A program as this platform's package manager installs it: `<name>.exe` on Windows, and elsewhere an
        executable file named `name`."""
        if platform_support.WINDOWS:
            program = folder / f"{name}.exe"
            program.write_bytes(b"")
            return program
        program = folder / name
        program.write_bytes(b"")
        program.chmod(0o755)
        return program


class SharedLocatorTests(LocatorFixture):
    """`check` and the PDF extraction choose pdftotext alike, among every one the locator finds, so on one fixture
    they report the same parser, skip, refusal, or absence. A portable WinGet install leaves a parser in the Links
    folder; Git Bash puts Git's bundled Xpdf 4.0 on PATH ahead of the Windows PATH, as the fixture's PATH folder
    does."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.banners: dict[Path, str] = {}
        self.probed: list[str] = []
        self.started: list[list[str]] = []

    def parser(self, folder: Path, banner: str) -> Path:
        program = self.install(folder, "pdftotext")
        self.banners[program.resolve()] = banner
        return program

    def probe(self, path: str) -> PdfIdentity:
        self.probed.append(path)
        banner = self.banners[Path(path)]
        return parse_banner(banner, 0 if "The Poppler Developers" in banner else 99)

    def start(self, command: list[str], **_: object) -> None:
        self.started.append(command)
        raise OSError("the fixture's pdftotext is no program")

    def check_and_extract(self) -> tuple[tuple[str, str, str], str]:
        """check's pdftotext line, and why the extraction stopped: the fixture's program cannot start, so a
        supported one is refused only once the extraction runs it."""
        with (
            mock.patch("deployer.tools.probe_pdftotext", side_effect=self.probe),
            mock.patch.object(review_documents, "probe_pdftotext", side_effect=self.probe),
            mock.patch.object(review_documents, "streaming", side_effect=self.start),
        ):
            line = _tool_line(tools.SKILL_TOOLS["pdftotext"], True, ["operations"])
            with self.assertRaises(review_documents.ExtractionRefused) as refused:
                review_documents.extract("pdf", b"%PDF-1.4 fixture")
        return (line.name, line.action, line.detail), str(refused.exception)

    def test_a_supported_pdftotext_only_in_wingets_links_folder_is_found_by_both_and_run_at_the_checked_path(
        self,
    ) -> None:
        program = self.parser(self.links, XPDF_4_06)
        line, refusal = self.check_and_extract()
        self.assertEqual(("pdftotext Xpdf 4.06", "OPTIONAL", "used by operations"), line)
        self.assertEqual("pdftotext could not be started: the fixture's pdftotext is no program", refusal)
        self.assertEqual([program.resolve()] * 2, [Path(path).resolve() for path in self.probed])
        self.assertEqual([str(program.resolve())], [command[0] for command in self.started])

    def test_an_unsupported_pdftotext_only_there_gets_the_same_refusal_from_both(self) -> None:
        program = self.parser(self.links, XPDF_4_00)
        line, refusal = self.check_and_extract()
        unsupported = f"no supported pdftotext: skipped {program} (Xpdf 4.00, older than Xpdf 4.06); {INSTALL}"
        self.assertEqual(("pdftotext Xpdf 4.00", "OUTDATED", unsupported), line)
        self.assertEqual(unsupported, refusal)
        self.assertEqual(2, len(self.probed))
        self.assertEqual([], self.started)

    def test_a_supported_pdftotext_behind_gits_bundled_one_is_chosen_by_both_and_the_skip_reported(self) -> None:
        bundled = self.parser(self.path_folder, XPDF_4_00)
        supported = self.parser(self.links, XPDF_4_06)
        line, refusal = self.check_and_extract()
        self.assertEqual(
            (
                "pdftotext Xpdf 4.06",
                "OPTIONAL",
                f"used by operations; skipped {bundled} (Xpdf 4.00, older than Xpdf 4.06)",
            ),
            line,
        )
        self.assertEqual("pdftotext could not be started: the fixture's pdftotext is no program", refusal)
        self.assertEqual([bundled, supported] * 2, [Path(path) for path in self.probed])
        self.assertEqual([str(supported)], [command[0] for command in self.started])

    def test_only_unsupported_pdftotexts_get_the_same_refusal_from_both_naming_each(self) -> None:
        bundled = self.parser(self.path_folder, XPDF_4_00)
        linked = self.parser(self.links, "pdftotext version 0.86.1\nCopyright 2005-2020 The Poppler Developers\n")
        line, refusal = self.check_and_extract()
        unsupported = (
            f"no supported pdftotext: skipped {bundled} (Xpdf 4.00, older than Xpdf 4.06), {linked} (Poppler 0.86.1, "
            f"older than Poppler 26.10.0); {INSTALL}"
        )
        self.assertEqual(("pdftotext Xpdf 4.00", "OUTDATED", unsupported), line)
        self.assertEqual(unsupported, refusal)
        self.assertEqual([], self.started)

    def test_with_no_pdftotext_in_either_both_say_it_is_not_installed_and_name_the_floors(self) -> None:
        line, refusal = self.check_and_extract()
        self.assertEqual(("pdftotext", "OPTIONAL", f"not installed; used by operations; {INSTALL}"), line)
        self.assertEqual(f"pdftotext, which extracts a PDF's text, is not installed; {INSTALL}", refusal)
        self.assertEqual(([], []), (self.probed, self.started))


class SkillToolLocatorTests(LocatorFixture):
    """Each tool a skill runs by name is the one `check` reports, found by the same locator on the same fixture and
    started by that absolute path: only in WinGet's Links folder, and on PATH, which comes first."""

    def started(self, module: Any, run: Callable[[], object]) -> str:
        """The program `run` starts through `module`'s bounded runner, which the fixture replaces."""
        finished = bounded_process.Finished(0, b"", b"")
        with mock.patch.object(module, "run_bounded", return_value=finished) as bounded:
            run()
        return str(bounded.call_args.args[0][0])

    def skill_program(self, name: str) -> str | None:
        """The program the skill that runs `name` finds, and, where it starts one, the one it starts."""
        if name == "git":
            return self.started(git_client, lambda: git_client.subprocess_runner(["git", "--version"], 60))
        if name == "gh":
            return self.started(github_client, lambda: github_client.subprocess_runner(["gh", "--version"]))
        if name in ("dotnet", "dotnet-format"):
            found = dotnet_process.Services().which(name)
            started = self.started(
                dotnet_process, lambda: dotnet_process.subprocess_runner([name, "--version"], Path.cwd(), 60)
            )
            self.assertEqual(found, started)
            return found
        if name == "copilot":
            return review_hosts.find_copilot()
        return None

    def test_a_tool_only_in_wingets_links_folder_is_the_one_check_reports_and_the_skill_runs(self) -> None:
        for name in ("gh", "dotnet", "dotnet-format", "copilot"):
            with self.subTest(name=name):
                program = self.install(self.links, name)
                self.assertEqual(str(program), {**tools.VERIFY_TOOLS, **tools.SKILL_TOOLS}[name].locate())
                self.assertEqual(str(program), self.skill_program(name))
                on_path = self.install(self.path_folder, name)
                self.assertEqual(str(on_path), {**tools.VERIFY_TOOLS, **tools.SKILL_TOOLS}[name].locate())
                self.assertEqual(str(on_path), self.skill_program(name), "PATH comes first")

    @unittest.skipUnless(sys.platform == "win32", "only Windows starts a .bat, .cmd, or .ps1 file through a shell")
    def test_a_shell_script_first_on_path_is_neither_reported_nor_run_and_alone_is_reported_missing(self) -> None:
        os.environ["PATHEXT"] = ".COM;.EXE;.BAT;.CMD;.PS1"
        catalogue = {**tools.SKILL_TOOLS, "git": tools.GIT}
        for name in ("git", "gh", "dotnet", "dotnet-format"):
            for suffix in (".bat", ".cmd", ".ps1"):
                with self.subTest(name=name, suffix=suffix), mock.patch.dict(git_client.FOUND, clear=True):
                    for old in (*self.path_folder.iterdir(), *self.links.iterdir()):
                        old.unlink()
                    (self.path_folder / f"{name}{suffix}").write_text("@echo off\r\n", encoding="utf-8")
                    self.assertIsNone(catalogue[name].locate(), "a host with only a shell script lacks the tool")
                    if name in ("dotnet", "dotnet-format"):
                        self.assertIsNone(dotnet_process.Services().which(name))
                        with self.assertRaises(FileNotFoundError):
                            dotnet_process.subprocess_runner([name, "--version"], Path.cwd(), 60)
                    else:
                        with self.assertRaises((git_client.GitError, github_client.GitHubError)) as missing:
                            self.skill_program(name)
                        self.assertEqual("prerequisite", getattr(missing.exception, "kind", None))
                    program = self.install(self.links, name)
                    self.assertEqual(str(program), catalogue[name].locate(), "the program after the shell script")
                    self.assertEqual(str(program), self.skill_program(name))

    def copilot_shim(self) -> Path:
        """Copilot CLI as npm installs it, a shell script first on PATH: on Windows a `copilot.cmd`, which Windows
        starts through cmd.exe, and elsewhere, where no file is a shell script, an executable `copilot` the locator is
        made to read as one, so every platform holds `check` and the Copilot host to one answer."""
        if platform_support.WINDOWS:
            os.environ["PATHEXT"] = ".COM;.EXE;.BAT;.CMD;.PS1"
            shim = self.path_folder / "copilot.cmd"
            shim.write_text('@"%~dp0node.exe" "%~dp0copilot.js" %*\r\n', encoding="utf-8")
            return shim
        shim = self.install(self.path_folder, "copilot")
        windows_reading = mock.patch.object(
            executable_locator, "shell_script", side_effect=lambda path: Path(path).parent == self.path_folder
        )
        windows_reading.start()
        self.addCleanup(windows_reading.stop)
        return shim

    def test_check_and_the_copilot_host_read_a_shell_script_and_the_program_after_it_alike(self) -> None:
        version = platform_support.ToolResult(0, "GitHub Copilot CLI 1.0.89.\n")
        with mock.patch.object(platform_support, "run_tool", return_value=version) as probed:
            line = _tool_line(tools.SKILL_TOOLS["copilot"], True, ["review-document"])
            with self.assertRaises(review_runtime.RuntimeContractError) as missing:
                review_hosts.find_copilot()
            self.assertEqual(
                ("copilot", "OPTIONAL", "not installed; used by review-document"),
                (line.name, line.action, line.detail),
            )
            self.assertEqual("GitHub Copilot CLI is not available", str(missing.exception))

            shim = self.copilot_shim()
            line = _tool_line(tools.SKILL_TOOLS["copilot"], True, ["review-document"])
            with self.assertRaises(review_runtime.RuntimeContractError) as refused:
                review_hosts.find_copilot()
            self.assertEqual(("copilot", "UNUSABLE"), (line.name, line.action), "a shell script is not installed")
            self.assertEqual(str(refused.exception), line.detail, "check prints the host's own refusal")
            prefix = "GitHub Copilot CLI on PATH is a shell script, which Windows starts through a shell: "
            install = "; install the program from WinGet (winget install GitHub.Copilot) or the GitHub release"
            self.assertTrue(line.detail.startswith(prefix) and line.detail.endswith(install), line.detail)
            named = line.detail.removeprefix(prefix).removesuffix(install)
            self.assertEqual(str(shim).casefold(), named.casefold(), "the refusal names the shell script")
            self.assertEqual([], probed.call_args_list, "check never starts the shell script")
            located = tools.VERIFY_TOOLS["copilot"].locate() or ""
            self.assertEqual(str(shim).casefold(), located.casefold(), "verify still lists through the shell script")

            program = self.install(self.links, "copilot")
            line = _tool_line(tools.SKILL_TOOLS["copilot"], True, ["review-document"])
            self.assertEqual(
                ("copilot 1.0.89", "OPTIONAL", "used by review-document"),
                (line.name, line.action, line.detail),
            )
            self.assertEqual([[str(program), "--version"]], [call.args[0] for call in probed.call_args_list])
            self.assertEqual(str(program), review_hosts.find_copilot(), "the host runs the program check reports")

    def test_a_runtime_cli_check_reports_is_one_the_code_review_skills_detect(self) -> None:
        catalogue = {tool.name: tool for tool in (*tools.VERIFY_TOOLS.values(), *tools.REPORTED_TOOLS)}
        for name, runtime in (("copilot", "copilot-cli"), ("codex", "codex"), ("claude", "claude-code")):
            with self.subTest(name=name):
                self.assertIsNone(catalogue[name].locate())
                program = self.install(self.links, name)
                self.assertEqual(str(program), catalogue[name].locate())
                self.assertEqual(runtime, review_runtime.resolve_runtime("auto"))
