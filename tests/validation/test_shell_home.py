"""Regression tests for tests/validation/shell_home.py: the data folder the PowerShell that runs PSScriptAnalyzer is
given, so it finds a module installed for the current user while git runs in a temporary home."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import toolchain
from shell_home import user_modules_environment

from deployer import platform_support

# An absolute shell home on every platform, so the cases read alike on each.
SHELL_HOME = Path(tempfile.gettempdir()).resolve() / "shell home"


@pytest.mark.parametrize(
    ("environment", "expected"),
    [
        # The shell names no data folder: pwsh reads `.local/share` under the shell's home.
        pytest.param({"VALIDATION_SHELL_HOME": str(SHELL_HOME)}, str(SHELL_HOME / ".local" / "share"), id="shell-home"),
        # pwsh reads an empty data folder as an unset one, and so does this.
        pytest.param(
            {"VALIDATION_SHELL_HOME": str(SHELL_HOME), "XDG_DATA_HOME": ""},
            str(SHELL_HOME / ".local" / "share"),
            id="empty-data-folder",
        ),
        # The shell's own data folder is kept by the isolation, so pwsh reads it already.
        pytest.param(
            {"VALIDATION_SHELL_HOME": str(SHELL_HOME), "XDG_DATA_HOME": "/data"}, None, id="shell-data-folder"
        ),
        # Outside a suite nothing names the shell home, and HOME is the shell's own.
        pytest.param({"HOME": str(SHELL_HOME)}, None, id="no-shell-home"),
        pytest.param({"VALIDATION_SHELL_HOME": ""}, None, id="empty-shell-home"),
        # A relative home would be read against pwsh's working folder, so none is given and the analyzer is not found.
        pytest.param({"VALIDATION_SHELL_HOME": "relative/home"}, None, id="relative-shell-home"),
    ],
)
def test_the_data_folder_given_is_the_one_the_shells_pwsh_reads(
    environment: dict[str, str], expected: str | None
) -> None:
    assert user_modules_environment(environment) == ({} if expected is None else {"XDG_DATA_HOME": expected})


class UserModulesTests(unittest.TestCase):
    def test_pwsh_under_the_temporary_home_lists_a_module_in_the_shell_homes_data_folder_only_when_given_it(
        self,
    ) -> None:
        """On macOS and Linux, that is; pwsh on Windows reads the modules installed for the user from the Documents
        folder, which the isolation leaves alone, and lists none from the data folder given."""
        with tempfile.TemporaryDirectory() as directory:
            shell_home = Path(directory) / "shell home"
            module = shell_home / ".local" / "share" / "powershell" / "Modules" / "ShellHomeProbe" / "1.0.0"
            module.mkdir(parents=True)
            (module / "ShellHomeProbe.psd1").write_text("@{ ModuleVersion = '1.0.0' }\n", encoding="utf-8")
            listing = [
                toolchain.find_powershell(),
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "[Console]::Out.WriteLine([bool](Get-Module -ListAvailable ShellHomeProbe))",
            ]
            environment = {"VALIDATION_SHELL_HOME": str(shell_home)}
            # HOME is the test's temporary home, as the root conftest.py set it; a data folder of the shell's is unset.
            with mock.patch.dict(os.environ, environment):
                os.environ.pop("XDG_DATA_HOME", None)
                self.assertNotEqual(str(shell_home), os.environ["HOME"])
                given = platform_support.run_tool(listing, user_modules_environment(os.environ))
                bare = platform_support.run_tool(listing)
        self.assertEqual((0, str(not platform_support.WINDOWS)), (given.returncode, given.output.strip()))
        self.assertEqual((0, "False"), (bare.returncode, bare.output.strip()))
