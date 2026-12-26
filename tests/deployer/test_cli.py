from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from collections.abc import Collection
from functools import partial
from pathlib import Path
from typing import Any, override
from unittest import mock

from harness import (
    DEPLOY_COMMAND,
    REPOSITORY_ROOT,
    DeployerTestCase,
    Result,
    forward,
    interrupting,
    make_directory_link,
)
from runtime_support import CONFIGURATION_HOMES

from deployer import check, cli, configure, errors, paths, platform_support, report, verify
from deployer.arguments import USAGE_ERROR, debug_given, parse_command


class SingleEntryPointTests(DeployerTestCase):
    def test_each_command_module_parses_its_own_command_line_as_cli_routes_it(self) -> None:
        namespace = parse_command(["check"])
        self.assertEqual("check", getattr(namespace, "command", None))
        for module, command in ((check, "check"), (configure, "configure"), (verify, "verify")):
            with self.subTest(command=command):
                result = self.run_command(partial(module.run, ["--bogus"], self.paths))
                self.assertEqual(USAGE_ERROR, result.code)
                self.assertIn(
                    f"ERROR: unrecognized arguments: --bogus\nRun '{DEPLOY_COMMAND} {command} --help' for usage.",
                    result.output,
                )
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured), contextlib.redirect_stderr(captured):
            self.assertEqual(USAGE_ERROR, parse_command(["--all", "check"]))
        self.assertIn("ERROR: --all cannot be combined with the check command", captured.getvalue())

    def test_configure_command_writes_the_config(self) -> None:
        self.make_source_json()
        self.repos.mkdir()
        result = self.run_cli("configure", stdin=f"{forward(self.repos)}\n\n\n\n\n")
        self.assertEqual(0, result.code, result.output)
        self.assertTrue(result.output.startswith("\nSource: Test Skills (test/skills)\nConfig: "), result.output)
        self.assertTrue(
            result.output.endswith(f"Next, preview the deployment:\n  {DEPLOY_COMMAND} --all --dry-run\n\n"),
            result.output,
        )
        self.assertEqual(
            f"_source_id=test/skills\nREPOS_ROOT={forward(self.repos)}\nUPDATE_CHANNEL=release\n".encode(),
            self.config_file().read_bytes(),
        )

    def test_without_a_command_it_deploys(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Alpha")
        self.make_config()
        result = self.run_cli("--all")
        self.assertEqual(0, result.code, result.output)
        self.assertIn("=== DEPLOYED ===", result.output)
        self.assertTrue((self.skills_dir / "alpha" / "SKILL.md").is_file())

    def test_help_describes_both_commands_and_exits_successfully(self) -> None:
        self.make_source_json()
        # Usage continues under the first option, past the command line the platform runs deploy.py by.
        pad = " " * len(f"usage: {DEPLOY_COMMAND} ")
        usage = (
            f"usage: {DEPLOY_COMMAND} [-h] [--all] [--include NAME] [--uninstall] [--dry-run]\n"
            f"{pad}[--force] [--force-item NAME] [--migrate-from ID]\n"
            f"{pad}[--take-over-source] [--canary-home DIR] [--at REF]\n"
            f"{pad}[--unpin] [--unpin-release] [--debug]\n"
            f"{pad}COMMAND ...\n"
        )
        options = (
            "\n"
            "Render, validate, and deploy this repository's skills.\n"
            "\n"
            "options:\n"
            "  -h, --help          show this help message and exit\n"
            "  --all               deploy everything except opt-in items not already chosen\n"
            "  --include NAME      with --all, also deploy this opt-in item; repeatable\n"
            "  --uninstall         select nothing, removing what this source deployed\n"
            "  --dry-run           show what would change; change nothing\n"
            "  --force             replace modified or unmanaged items (backed up)\n"
            "  --force-item NAME   replace one item (backed up); repeatable\n"
            "  --migrate-from ID   take over items from another source ID\n"
            "  --take-over-source  deploy from this checkout in place of the recorded one\n"
            "  --canary-home DIR   deploy into a throwaway home under the temp directory\n"
            "  --at REF            deploy this commit, tag, or branch instead of the checkout\n"
            "  --unpin             let a deployment replace one you pinned with --at\n"
            "  --unpin-release     replace the update skill's release pin, never yours\n"
            "  --debug             print the traceback when it fails; or set DEPLOYER_DEBUG=1\n"
            "\n"
            "commands:\n"
            "  COMMAND             run one of these instead of deploying\n"
            "    configure         set the values skills need; see its --help\n"
            "    check             list the tools and any missing, outdated, or unusable\n"
            "    verify            check that Codex and Copilot CLI find the adapters\n"
            "\n"
        )
        expected = {
            ("--help",): "\n" + usage + options,
            ("configure", "--help"): (
                "\n"
                f"usage: {DEPLOY_COMMAND} configure [-h] [--reset] [--debug]\n"
                "\n"
                "Set or change the configuration values skills need.\n"
                "At each prompt, Enter keeps the current value, a lone - clears an optional\n"
                "one, and Ctrl+C cancels.\n"
                "\n"
                "options:\n"
                "  -h, --help  show this help message and exit\n"
                "  --reset     start from an empty configuration\n"
                "  --debug     print the traceback when it fails; or set DEPLOYER_DEBUG=1\n"
                "\n"
            ),
            ("check", "--help"): (
                "\n"
                f"usage: {DEPLOY_COMMAND} check [-h] [--debug]\n"
                "\n"
                "List the tools the deployer and the skills need, with their versions,\n"
                "and which are missing, outdated, or unusable. Nothing is changed.\n"
                "\n"
                "options:\n"
                "  -h, --help  show this help message and exit\n"
                "  --debug     print the traceback when it fails; or set DEPLOYER_DEBUG=1\n"
                "\n"
            ),
            ("verify", "--help"): (
                "\n"
                f"usage: {DEPLOY_COMMAND} verify [-h] [--debug]\n"
                "\n"
                "Check that Codex CLI and Copilot CLI, whichever are installed, find every\n"
                "deployed runtime adapter under ~/.agents/skills, enabled and not shadowed\n"
                "by another skill of the same name. No model is started; nothing is changed.\n"
                "\n"
                "options:\n"
                "  -h, --help  show this help message and exit\n"
                "  --debug     print the traceback when it fails; or set DEPLOYER_DEBUG=1\n"
                "\n"
            ),
        }
        for arguments, text in expected.items():
            with self.subTest(arguments=arguments):
                with mock.patch.dict(os.environ, {"COLUMNS": "40"}):
                    result = self.run_cli(*arguments)
                self.assertEqual(0, result.code, result.output)
                self.assertEqual(text, result.output)
                self.assertLessEqual(max(len(line) for line in result.output.splitlines()), 80)
        self.assertFalse(self.config_file().exists())

    def test_unknown_arguments_point_to_the_matching_help(self) -> None:
        self.make_source_json()
        self.make_config()
        for arguments, hint in (
            (("--bogus",), f"Run '{DEPLOY_COMMAND} --help' for usage."),
            (("configure", "--bogus"), f"Run '{DEPLOY_COMMAND} configure --help' for usage."),
            (("verify", "--bogus"), f"Run '{DEPLOY_COMMAND} verify --help' for usage."),
            (("--dry",), f"Run '{DEPLOY_COMMAND} --help' for usage."),
        ):
            with self.subTest(arguments=arguments):
                result = self.run_cli(*arguments)
                self.assertEqual(2, result.code)
                self.assertIn(f"ERROR: unrecognized arguments: {arguments[-1]}\n{hint}", result.output)

    def test_missing_configuration_points_to_the_configure_command(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Alpha")
        result = self.run_cli("--all", "--dry-run")
        self.assertEqual(1, result.code)
        self.assertIn(f"Run '{DEPLOY_COMMAND} configure' first.", result.output)

    def test_missing_required_variable_points_to_the_configure_command(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Root {{REPOS_ROOT}}", ["REPOS_ROOT"])
        self.write(self.config_file(), "_source_id=test/skills\n")
        result = self.run_cli("--all", "--dry-run")
        self.assertEqual(1, result.code)
        self.assertIn(f"Run '{DEPLOY_COMMAND} configure' to set them.", result.output)

    def test_ctrl_c_at_the_configure_prompt_keeps_the_existing_config(self) -> None:
        self.make_source_json()
        self.make_config()
        before = self.config_file().read_bytes()
        result = self.run_cli("configure", stdin=interrupting())
        self.assertEqual(130, result.code, result.output)
        self.assertIn("Ctrl+C cancels", result.output)
        self.assertIn(configure.CANCELLED, result.output)
        self.assertNotIn("Traceback", result.output)
        self.assertEqual(before, self.config_file().read_bytes())

    def test_ctrl_c_at_the_selection_prompt_cancels_without_changes(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Alpha")
        self.make_config()
        for arguments in ((), ("--dry-run",)):
            with self.subTest(arguments=arguments):
                result = self.run_cli(*arguments, stdin=interrupting())
                self.assertEqual(130, result.code, result.output)
                self.assertIn(errors.CANCELLED, result.output)
                self.assertNotIn("Deployment failed", result.output)
                self.assertNotIn("Traceback", result.output)
                self.assertFalse((self.skills_dir / "alpha").exists())
                self.assertFalse(self.manifest_file.exists())
                self.assertFalse((self.home / ".claude" / "deployer" / ".deploy.lock.d").exists())
        self.deploy_ok("--all")

    def test_every_ending_is_framed_by_blank_lines(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Alpha")
        cases = (
            (("--help",), ""),
            (("configure", "--help"), ""),
            (("--dry",), ""),
            (("configure", "--bogus"), ""),
            (("--all", "--dry-run"), ""),
            (("configure",), interrupting()),
            ((), interrupting()),
            ((), "\n"),
        )
        for arguments, stdin in cases:
            with self.subTest(arguments=arguments, interrupted=not isinstance(stdin, str)):
                if arguments == ("--all", "--dry-run"):
                    self.config_file().unlink(missing_ok=True)
                else:
                    self.make_config()
                result = self.run_cli(*arguments, stdin=stdin)
                self.assertTrue(result.output.startswith("\n"), repr(result.output))
                self.assertTrue(result.output.endswith("\n\n"), repr(result.output))
                self.assertFalse(result.output.endswith("\n\n\n"), repr(result.output))

    def test_repository_entry_point_runs_the_configure_command(self) -> None:
        result = self.run_entry_point(
            "configure", "--help", environment={"HOME": str(self.home), "USERPROFILE": str(self.home)}
        )
        self.assertEqual(0, result.code, result.output)
        self.assertIn("--reset     start from an empty configuration", result.output)
        self.assertFalse((REPOSITORY_ROOT / "configure.py").exists())


def unwrapped(output: str) -> str:
    return " ".join(output.split())


class HomeTests(DeployerTestCase):
    """Every run names its home, and warns when HOME names another directory than the profile folder."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.other = self.root / "other home"
        self.warning = (
            f"WARNING: HOME is set to {forward(self.other)}, but Claude Code, Codex, and Copilot CLI read skills "
            f"from the Windows profile folder, so this run uses {forward(self.home)}. To deploy into a throwaway "
            "home instead, use --canary-home."
        )
        self.make_source_json()
        self.make_skill("alpha", "Alpha")
        self.make_config()

    def environment(self, home: str) -> Any:
        return mock.patch.dict(os.environ, {"HOME": home, "USERPROFILE": str(self.home)})

    def check(self) -> Result:
        return self.run_cli("check")

    def test_deploying_and_checking_name_the_home(self) -> None:
        for result in (self.deploy_ok("--all", "--dry-run"), self.deploy_ok("--all"), self.check()):
            with self.subTest(output=result.output[:40]):
                self.assertIn(f"\nHome: {forward(self.home)}\n", result.output)
                self.assertNotIn("WARNING", result.output)

    def test_a_canary_run_names_its_home_and_ignores_home(self) -> None:
        canary = self.root / "canary"
        canary.mkdir()
        with self.environment(str(self.other)):
            output = self.deploy_ok("--canary-home", str(canary), "--all").output
        self.assertIn(f"\nHome: {forward(canary)}\n", output)
        self.assertNotIn("WARNING", output)

    if platform_support.WINDOWS:

        def test_home_naming_another_directory_is_warned_about_before_anything_changes(self) -> None:
            with self.environment(str(self.other)):
                for result in (self.deploy_ok("--all", "--dry-run"), self.check(), self.deploy_ok("--all")):
                    with self.subTest(output=result.output[:40]):
                        self.assertIn(f"\nHome: {forward(self.home)}\n", result.output)
                        self.assertIn(self.warning, unwrapped(result.output))
                # The warning comes before the run reports anything it changed.
                output = self.deploy_ok("--all").output
                self.assertLess(output.index("WARNING: HOME"), output.index("=== DEPLOYED ==="))
            self.assertTrue((self.skills_dir / "alpha" / "SKILL.md").is_file())
            self.assertFalse(self.other.exists())

        def test_home_equal_to_the_profile_folder_is_not_warned_about(self) -> None:
            for home in (str(self.home), forward(self.home).upper(), platform_support.to_shell_path(str(self.home))):
                with self.subTest(home=home), self.environment(home):
                    self.assertNotIn("WARNING", self.deploy_ok("--all", "--dry-run").output)

        def test_the_entry_point_deploys_into_the_profile_folder_whatever_home_says(self) -> None:
            source_id = json.loads((REPOSITORY_ROOT / "source.json").read_text(encoding="utf-8"))["id"]
            self.make_config(source_id)
            result = self.run_entry_point(
                "--all",
                "--dry-run",
                environment={"HOME": platform_support.to_shell_path(str(self.other)), "USERPROFILE": str(self.home)},
            )
            self.assertEqual(0, result.code, result.output)
            self.assertIn(f"\nHome: {forward(self.home)}\n", result.output.replace("\r\n", "\n"))
            self.assertIn(self.warning, unwrapped(result.output))
            self.assertFalse(self.other.exists())

    else:

        def test_home_is_the_home_so_no_other_value_is_warned_about(self) -> None:
            for home in (str(self.other), str(self.home)):
                with self.subTest(home=home), self.environment(home):
                    self.assertNotIn("WARNING", self.deploy_ok("--all", "--dry-run").output)

        def test_the_entry_point_deploys_into_home_whatever_a_profile_variable_says(self) -> None:
            source_id = json.loads((REPOSITORY_ROOT / "source.json").read_text(encoding="utf-8"))["id"]
            self.make_config(source_id)
            result = self.run_entry_point(
                "--all", "--dry-run", environment={"HOME": str(self.home), "USERPROFILE": str(self.other)}
            )
            self.assertEqual(0, result.code, result.output)
            self.assertIn(f"\nHome: {forward(self.home)}\n", result.output)
            self.assertNotIn("WARNING", result.output)
            self.assertFalse(self.other.exists())


class CopilotHomeTests(DeployerTestCase):
    """COPILOT_HOME moves Copilot CLI's personal skills, and while it names another directory than ~/.copilot, Copilot
    reads no adapter: a deployment says so, and the shadow check reads the skills Copilot reads."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.copilot_home = self.root / "copilot home"
        self.make_source_json()
        self.make_skill("alpha", "Alpha")
        self.make_config()

    def warning(self, copilot_home: str) -> str:
        return (
            f"WARNING: COPILOT_HOME is set to {copilot_home}, so GitHub Copilot CLI reads personal skills from "
            f"{copilot_home}/skills and not from {forward(self.agents_dir)}, where the runtime adapters are. To use "
            f"these skills in Copilot, unset COPILOT_HOME or set it to {forward(self.home / '.copilot')}; see "
            '"Copilot\'s configuration directory" in docs/copilot-support.md.'
        )

    def test_copilot_home_is_read_from_the_environment_when_it_names_a_directory(self) -> None:
        self.assertIsNone(paths.copilot_home({}))
        self.assertIsNone(paths.copilot_home({"COPILOT_HOME": ""}))
        self.assertEqual(self.copilot_home, paths.copilot_home({"COPILOT_HOME": str(self.copilot_home)}))

    def test_a_copilot_home_that_is_not_an_absolute_path_is_refused_by_name(self) -> None:
        # Copilot CLI completes it from the directory each session starts in, so the deployer's own working directory,
        # which it was completed from before, names no folder Copilot reads.
        relative = [".", "relative", "copilot home/.copilot"]
        relative += ["C:copilot", r"\copilot"] if platform_support.WINDOWS else []
        for value in relative:
            with self.subTest(value=value), self.assertRaises(errors.DeployError) as raised:
                paths.copilot_home({"COPILOT_HOME": value})
            self.assertEqual(self.copilot_refusal(value), raised.exception.lines)

    def copilot_refusal(self, value: str) -> tuple[str, str]:
        return (
            f"ERROR: COPILOT_HOME is {value!r}, which is not an absolute path, so GitHub Copilot CLI reads its "
            "configuration from a folder that depends on the directory it starts in.",
            "Set COPILOT_HOME to an absolute path, or unset it, and run the command again; see \"Copilot's "
            'configuration directory" in docs/copilot-support.md.',
        )

    def test_the_entry_point_refuses_a_relative_copilot_home_before_anything_else(self) -> None:
        environment = {"HOME": str(self.home), "USERPROFILE": str(self.home), "COPILOT_HOME": "relative copilot"}
        result = self.run_entry_point("--all", "--dry-run", environment=environment)
        self.assertEqual(1, result.code, result.output)
        expected = "\n" + "\n".join(self.copilot_refusal("relative copilot")) + "\n\n"
        self.assertEqual(expected, result.output.replace("\r\n", "\n"))

    def test_the_entry_point_reads_a_relative_copilot_home_only_once_the_command_line_parses(self) -> None:
        # --help exits 0 and a usage error 2, as deploy.py's exit table says, whatever COPILOT_HOME holds.
        environment = {"HOME": str(self.home), "USERPROFILE": str(self.home), "COPILOT_HOME": "relative copilot"}
        helped = self.run_entry_point("--help", environment=environment)
        self.assertEqual(0, helped.code, helped.output)
        self.assertIn("usage:", helped.output)
        self.assertNotIn("COPILOT_HOME", helped.output)
        misused = self.run_entry_point("--no-such-option", environment=environment)
        self.assertEqual(2, misused.code, misused.output)
        self.assertNotIn("COPILOT_HOME", misused.output)

    def test_every_command_is_refused_by_a_relative_home_or_copilot_home_after_help_and_usage_errors(self) -> None:
        def relative_copilot_home() -> paths.Paths:
            return paths.Paths(self.source, self.home, copilot_home=paths.copilot_home({"COPILOT_HOME": "relative"}))

        def relative_home() -> paths.Paths:
            variable = "USERPROFILE" if platform_support.WINDOWS else "HOME"
            return paths.Paths(self.source, platform_support.home_directory({variable: "relative"}))

        for build in (relative_copilot_home, relative_home):
            with self.assertRaises(errors.DeployError) as raised:
                build()
            expected = "\n" + "\n".join(raised.exception.lines) + "\n\n"
            cases = [(["--help"], 0, ""), (["--no-such-option"], 2, ""), (["configure", "--help"], 0, "")]
            cases += [(["check"], 1, expected), (["verify"], 1, expected), (["--all", "--dry-run"], 1, expected)]
            for arguments, code, refusal in cases:
                with self.subTest(build=build.__name__, arguments=arguments):
                    printed, errors_printed = io.StringIO(), io.StringIO()
                    with (
                        contextlib.redirect_stdout(printed),
                        contextlib.redirect_stderr(errors_printed),
                        mock.patch.object(check, "execute") as checked,
                        mock.patch.object(verify, "execute") as verified,
                    ):
                        status = cli.main(arguments, build)
                    self.assertEqual(code, status, errors_printed.getvalue())
                    if refusal:
                        self.assertEqual(refusal, errors_printed.getvalue())
                        self.assertFalse(checked.called or verified.called)
                    else:
                        self.assertNotIn("relative", errors_printed.getvalue())

    def test_verify_refuses_a_relative_copilot_home_in_the_environment_it_starts_copilot_with(self) -> None:
        with self.assertRaises(errors.DeployError) as raised:
            verify.unlisted_note("copilot", [], self.paths, {"COPILOT_HOME": "relative copilot"})
        self.assertEqual(self.copilot_refusal("relative copilot"), raised.exception.lines)

    def test_unset_reads_the_default_copilot_skills_and_warns_about_nothing_else(self) -> None:
        self.write(self.home / ".copilot" / "skills" / "alpha" / "SKILL.md", "native Copilot skill\n")
        output = self.deploy_ok("--all").output
        self.assertNotIn("COPILOT_HOME", output)
        self.assertIn(f"  - alpha ({forward(self.home / '.copilot' / 'skills' / 'alpha')})", output)

    def test_another_directory_is_warned_about_and_its_skills_are_the_shadow_check(self) -> None:
        self.write(self.home / ".copilot" / "skills" / "alpha" / "SKILL.md", "unread Copilot skill\n")
        native = self.copilot_home / "skills" / "alpha" / "SKILL.md"
        self.write(native, "native Copilot skill\n")
        output = self.deploy_ok("--all", copilot_home=self.copilot_home).output
        self.assertIn(self.warning(forward(self.copilot_home)), unwrapped(output))
        self.assertIn(f"  - alpha ({forward(self.copilot_home / 'skills' / 'alpha')})", output)
        self.assertIn(f"The deployer will not modify {forward(self.copilot_home / 'skills')}.", output)
        self.assertNotIn(forward(self.home / ".copilot" / "skills" / "alpha"), output)
        # Claude Code and Codex still get the skill and its adapter, and Copilot's own skill is left alone.
        self.assertTrue((self.agents_dir / "alpha" / "SKILL.md").is_file())
        self.assertEqual("native Copilot skill\n", native.read_text(encoding="utf-8"))

    def test_the_default_directory_is_not_warned_about(self) -> None:
        spellings = [self.home / ".copilot", self.home / "other" / ".." / ".copilot", Path(f"{self.home}/.copilot/")]
        for copilot_home in spellings:
            with self.subTest(copilot_home=copilot_home):
                self.assertNotIn("WARNING", self.deploy_ok("--all", copilot_home=copilot_home).output)

    def test_the_default_directory_in_another_case_is_warned_about_as_copilot_compares_it(self) -> None:
        # Copilot CLI compares COPILOT_HOME with its default by spelling, letter case included, on Windows too.
        copilot_home = Path(str(self.home / ".copilot").upper())
        output = self.deploy_ok("--all", copilot_home=copilot_home).output
        self.assertIn(self.warning(forward(copilot_home)), unwrapped(output))

    def test_a_canary_deployment_ignores_copilot_home(self) -> None:
        self.write(self.copilot_home / "skills" / "alpha" / "SKILL.md", "native Copilot skill\n")
        canary = self.root / "canary"
        canary.mkdir()
        output = self.deploy_ok("--canary-home", str(canary), "--all", copilot_home=self.copilot_home).output
        self.assertNotIn("WARNING", output)

    def test_the_entry_point_reads_copilot_home(self) -> None:
        source_id = json.loads((REPOSITORY_ROOT / "source.json").read_text(encoding="utf-8"))["id"]
        self.make_config(source_id)
        environment = {"HOME": str(self.home), "USERPROFILE": str(self.home), "COPILOT_HOME": str(self.copilot_home)}
        result = self.run_entry_point("--all", "--dry-run", environment=environment)
        self.assertEqual(0, result.code, result.output)
        self.assertIn(self.warning(forward(self.copilot_home)), unwrapped(result.output))
        self.assertFalse(self.copilot_home.exists())


class ConfigurationReaderTests(unittest.TestCase):
    def test_each_reader_reads_the_variable_that_moves_its_runtime_s_configuration(self) -> None:
        moved = str(Path.cwd() / "moved")
        for runtime, read in paths.CONFIGURATION_READERS.items():
            with self.subTest(runtime=runtime):
                _, variable = CONFIGURATION_HOMES[runtime]
                with mock.patch.dict(os.environ):
                    os.environ.pop(variable, None)
                    self.assertIsNone(read())
                    os.environ[variable] = moved
                    self.assertEqual(moved, str(read()))


class ClaudeConfigTests(DeployerTestCase):
    """CLAUDE_CONFIG_DIR moves the folder Claude Code reads personal skills and agents from, and the deployer installs
    under ~/.claude whatever it names, so a deployment, its dry run, and check say what Claude Code would not find."""

    SEE = 'see "Claude Code\'s configuration directory" in docs/installation.md.'

    @override
    def setUp(self) -> None:
        super().setUp()
        self.named = self.root / "claude work"
        self.make_source_json()
        self.make_agent("reviewer")
        self.make_skill("alpha", "Alpha", agent_deps=["reviewer"])
        self.make_skill("beta", "Beta")
        self.make_config()

    def warning(self, *, read: str, installed: str, unlinked: str = "") -> str:
        return (
            f"WARNING: CLAUDE_CONFIG_DIR is set to {forward(self.named)}, so Claude Code reads {read}, not from "
            f"{installed}, where the deployer installs them. {unlinked}To use them with this setting, link them from "
            f"there; {self.SEE}"
        )

    @property
    def nothing_found(self) -> str:
        return self.warning(
            read=f"personal skills from {forward(self.named / 'skills')} and agents from "
            f"{forward(self.named / 'agents')}",
            installed=f"{forward(self.skills_dir)} and {forward(self.claude_agents_dir)}",
        )

    def check(self, claude_config: str | None) -> Result:
        found = dataclasses.replace(self.paths, claude_config=claude_config)
        return self.run_command(partial(check.run, [], found))

    def runs(self, claude_config: str | None) -> list[tuple[str, Result]]:
        """check before anything is installed, the dry run, the deployment, and check after it."""
        return [
            ("first check", self.check(claude_config)),
            ("dry run", self.deploy_ok("--all", "--dry-run", claude_config=claude_config)),
            ("deployment", self.deploy_ok("--all", claude_config=claude_config)),
            ("check", self.check(claude_config)),
        ]

    def test_every_run_names_the_folders_claude_code_reads_instead(self) -> None:
        for name, result in self.runs(str(self.named)):
            with self.subTest(run=name):
                self.assertEqual(0, result.code, result.output)
                self.assertEqual(1, result.output.count("WARNING"), result.output)
                self.assertIn(self.nothing_found, unwrapped(result.stderr))
                self.assertNotIn("CLAUDE_CONFIG_DIR", result.stdout)
        self.assertFalse(self.named.exists(), "the deployer followed the variable")
        self.assertTrue((self.skills_dir / "alpha" / "SKILL.md").is_file())

    def test_a_deployment_and_its_dry_run_warn_after_their_report(self) -> None:
        for title, arguments in (("DRY RUN", ["--dry-run"]), ("DEPLOYED", [])):
            with self.subTest(report=title):
                output = self.deploy_ok("--all", *arguments, claude_config=str(self.named)).output
                self.assertLess(output.index(f"=== {title} ==="), output.index("WARNING: CLAUDE_CONFIG_DIR"))
                self.assertTrue(unwrapped(output).endswith(self.SEE), output)

    def test_nothing_is_said_while_claude_code_reads_the_deployed_items(self) -> None:
        linked = self.root / "linked"
        linked.mkdir()
        make_directory_link(linked / "skills", self.skills_dir)
        make_directory_link(linked / "agents", self.claude_agents_dir)
        whole = self.root / "whole"
        make_directory_link(whole, self.home / ".claude")
        own = self.home / ".claude"
        for value in (None, str(own), f"{own}/", str(own / ".." / ".claude"), str(linked), str(whole)):
            for name, result in self.runs(value):
                with self.subTest(claude_config=value, run=name):
                    self.assertNotIn("WARNING", result.output)

    def test_an_item_not_deployed_yet_is_found_through_a_link_to_its_folder(self) -> None:
        self.named.mkdir()
        make_directory_link(self.named / "skills", self.skills_dir)
        make_directory_link(self.named / "agents", self.claude_agents_dir)
        self.assertFalse(self.skills_dir.exists() or self.claude_agents_dir.exists())
        for name, result in self.runs(str(self.named)):
            with self.subTest(run=name):
                self.assertNotIn("WARNING", result.output)
        self.make_skill("gamma", "Gamma")
        for arguments in (["--dry-run"], []):
            with self.subTest(new="gamma", arguments=arguments):
                self.assertFalse((self.skills_dir / "gamma").exists())
                output = self.deploy_ok("--all", *arguments, claude_config=str(self.named)).output
                self.assertIn("gamma", output)
                self.assertNotIn("WARNING", output)

    def test_only_the_folder_that_is_not_linked_is_named(self) -> None:
        self.named.mkdir()
        make_directory_link(self.named / "skills", self.skills_dir)
        agents = self.warning(
            read=f"agents from {forward(self.named / 'agents')}", installed=forward(self.claude_agents_dir)
        )
        for name, result in self.runs(str(self.named)):
            with self.subTest(run=name):
                self.assertIn(agents, unwrapped(result.stderr))

    def test_an_agent_folder_no_deployed_skill_needs_is_not_named(self) -> None:
        skills = self.warning(
            read=f"personal skills from {forward(self.named / 'skills')}", installed=forward(self.skills_dir)
        )
        output = self.deploy_ok(stdin=f"{self.selection_number('beta')}\n", claude_config=str(self.named)).stderr
        self.assertIn(skills, unwrapped(output))
        self.assertIn(skills, unwrapped(self.check(str(self.named)).stderr))

    def test_items_linked_one_by_one_are_found_and_one_that_is_not_is_named(self) -> None:
        (self.named / "skills" / "mine").mkdir(parents=True)
        make_directory_link(self.named / "agents", self.claude_agents_dir)
        make_directory_link(self.named / "skills" / "alpha", self.skills_dir / "alpha")
        partly = self.warning(
            read=f"personal skills from {forward(self.named / 'skills')}",
            installed=forward(self.skills_dir),
            unlinked="Not linked: beta. ",
        )
        for name, result in self.runs(str(self.named))[1:]:
            with self.subTest(run=name):
                self.assertIn(partly, unwrapped(result.stderr))
        make_directory_link(self.named / "skills" / "beta", self.skills_dir / "beta")
        self.make_skill("gamma", "Gamma")
        self.assertIn(
            "Not linked: gamma. ",
            unwrapped(self.deploy_ok("--all", "--dry-run", claude_config=str(self.named)).stderr),
        )
        make_directory_link(self.named / "skills" / "gamma", self.skills_dir / "gamma")
        for name, result in self.runs(str(self.named))[1:]:
            with self.subTest(run=name, linked="both"):
                self.assertNotIn("WARNING", result.output)

    def test_a_value_that_names_no_one_folder_is_warned_about_and_not_refused(self) -> None:
        for value, lead in (
            ("work", "is set to work, which is not an absolute path"),
            ("~/.claude", "is set to ~/.claude, which is not an absolute path"),
            ("", "is set but empty"),
        ):
            expected = (
                f"WARNING: CLAUDE_CONFIG_DIR {lead}, so Claude Code reads personal skills and agents from a folder "
                f"that depends on the directory it starts in, not from {forward(self.skills_dir)} and "
                f"{forward(self.claude_agents_dir)}, where the deployer installs them. Set it to an absolute path or "
                f"unset it; {self.SEE}"
            )
            for name, result in self.runs(value):
                with self.subTest(claude_config=value, run=name):
                    self.assertEqual(0, result.code, result.output)
                    self.assertIn(expected, unwrapped(result.stderr))

    def test_a_value_with_a_line_break_or_an_escape_is_shown_on_one_line(self) -> None:
        for value in (
            f"{self.named}\nDeployed commit: forged\x1b[2J\u202e",
            "work\nDeployed commit: forged\x1b[2J\u202e",
        ):
            with self.subTest(claude_config=value):
                output = self.check(value).stderr
                self.assertIn("Deployed commit: forged [2J\\u202e", unwrapped(output))
                self.assertNotIn("\x1b", output)
                self.assertNotIn("\u202e", output)
                self.assertEqual(self.check(value.replace("\n", " ")).stderr, output)
                # The update reads the first line that starts so as the deployed commit, which check's own line is.
                self.assertTrue(self.check(value).output.split("Deployed commit: ")[1].startswith("unknown\n"))

    def test_a_canary_deployment_says_nothing(self) -> None:
        canary = self.root / "canary"
        canary.mkdir()
        self.assertNotIn(
            "WARNING", self.deploy_ok("--canary-home", str(canary), "--all", claude_config=str(self.named)).output
        )

    def test_a_run_that_leaves_nothing_installed_says_nothing(self) -> None:
        for value in (str(self.named), "work", ""):
            with self.subTest(claude_config=value):
                self.deploy_ok("--all")
                for arguments in (["--dry-run"], []):
                    self.assertNotIn("WARNING", self.deploy_ok("--uninstall", *arguments, claude_config=value).output)

    def test_a_deselected_skill_that_stays_is_judged_with_its_agent_as_check_judges_it(self) -> None:
        self.deploy_ok("--all")
        with (self.skills_dir / "alpha" / "SKILL.md").open("a", encoding="utf-8") as skill:
            skill.write("A change of the user's own.\n")
        beta = f"{self.selection_number('beta')}\n"
        self.named.mkdir()
        make_directory_link(self.named / "skills", self.skills_dir)
        agents = self.warning(
            read=f"agents from {forward(self.named / 'agents')}", installed=forward(self.claude_agents_dir)
        )
        runs = [
            self.deploy_ok("--dry-run", stdin=beta, claude_config=str(self.named)),
            self.deploy_ok(stdin=beta, claude_config=str(self.named)),
            self.check(str(self.named)),
        ]
        self.assertTrue((self.claude_agents_dir / "reviewer.md").is_file(), "the skill that stayed kept its agent")
        for result in runs:
            self.assertEqual(1, result.output.count("WARNING"), result.output)
            self.assertIn(agents, unwrapped(result.stderr))
        # An uninstall leaves it too, so it says the same.
        for arguments in (["--dry-run"], []):
            left = self.deploy_ok("--uninstall", *arguments, claude_config=str(self.named))
            self.assertIn(agents, unwrapped(left.stderr))

    def test_a_run_and_its_dry_run_judge_the_items_the_manifest_then_records(self) -> None:
        judged: list[tuple[set[str], set[str]]] = []

        def record(_paths: object, skills: Collection[str], agents: Collection[str]) -> None:
            judged.append((set(skills), set(agents)))

        def judge(*arguments: str, stdin: str = "") -> tuple[set[str], set[str]]:
            """What the dry run and then the deployment judged, each held to the manifest the deployment left."""
            judged.clear()
            self.deploy_ok(*arguments, "--dry-run", stdin=stdin)
            self.deploy_ok(*arguments, stdin=stdin)
            recorded = (set(self.owned("skills")), set(self.owned("agents")))
            self.assertEqual([recorded, recorded], judged)
            return recorded

        with mock.patch.object(report, "warn_claude_config", record):
            self.assertEqual(({"alpha", "beta"}, {"reviewer.md"}), judge("--all"))
            self.make_skill("omega", "Omega", agent_deps=["reviewer"])
            shutil.rmtree(self.source / "skills" / "alpha")
            (self.source / "deploy-meta" / "alpha.json").unlink()
            self.make_source_json(renamed={"alpha": "omega"})
            self.assertEqual(({"omega", "beta"}, {"reviewer.md"}), judge("--all"), "renamed")
            only_beta = f"{self.selection_number('beta')}\n"
            with (self.skills_dir / "omega" / "SKILL.md").open("a", encoding="utf-8") as skill:
                skill.write("A change of the user's own.\n")
            self.assertEqual(({"omega", "beta"}, {"reviewer.md"}), judge(stdin=only_beta), "preserved and kept")
            self.assertEqual(({"omega", "beta"}, {"reviewer.md"}), judge("--all"), "skipped")
            self.deploy_ok("--all", "--force-item", "omega")
            self.assertEqual(({"beta"}, set()), judge(stdin=only_beta), "removed")
            shutil.rmtree(self.skills_dir / "beta")
            self.assertEqual((set(), set()), judge("--uninstall"), "dropped")

    def test_a_skill_of_the_users_own_that_the_run_skips_is_not_judged(self) -> None:
        own = self.skills_dir / "alpha"
        own.mkdir(parents=True)
        (own / "SKILL.md").write_text("The user's own skill.\n", encoding="utf-8")
        (self.named / "skills").mkdir(parents=True)
        make_directory_link(self.named / "skills" / "beta", self.skills_dir / "beta")
        make_directory_link(self.named / "agents", self.claude_agents_dir)
        for name, result in self.runs(str(self.named))[1:]:
            with self.subTest(run=name):
                self.assertNotIn("WARNING", result.output)

    @unittest.skipIf(sys.platform == "win32", "Windows makes a link to a file only with a privilege")
    def test_an_agent_linked_by_its_own_file_is_found_and_one_that_is_not_is_named(self) -> None:
        self.make_agent("second")
        self.make_skill("gamma", "Gamma", agent_deps=["second"])
        (self.named / "agents").mkdir(parents=True)
        make_directory_link(self.named / "skills", self.skills_dir)
        (self.named / "agents" / "reviewer.md").symlink_to(self.claude_agents_dir / "reviewer.md")
        partly = self.warning(
            read=f"agents from {forward(self.named / 'agents')}",
            installed=forward(self.claude_agents_dir),
            unlinked="Not linked: second.md. ",
        )
        for name, result in self.runs(str(self.named))[1:]:
            with self.subTest(run=name):
                self.assertIn(partly, unwrapped(result.stderr))
        (self.named / "agents" / "second.md").symlink_to(self.claude_agents_dir / "second.md")
        for name, result in self.runs(str(self.named))[1:]:
            with self.subTest(run=name, linked="both"):
                self.assertNotIn("WARNING", result.output)

    def test_the_entry_point_reads_the_variable(self) -> None:
        source_id = json.loads((REPOSITORY_ROOT / "source.json").read_text(encoding="utf-8"))["id"]
        self.make_config(source_id)
        environment = {"HOME": str(self.home), "USERPROFILE": str(self.home), "CLAUDE_CONFIG_DIR": str(self.named)}
        result = self.run_entry_point("--all", "--dry-run", environment=environment)
        self.assertEqual(0, result.code, result.output)
        self.assertIn(self.nothing_found, unwrapped(result.output))
        self.assertFalse(self.named.exists())


class HomeVariableTests(DeployerTestCase):
    """deploy.py refuses a home variable that is not an absolute path before it reads or writes anything, rather than
    completing it from its working directory, where no runtime reads skills."""

    def test_the_entry_point_refuses_a_relative_home_by_name(self) -> None:
        variable = "USERPROFILE" if platform_support.WINDOWS else "HOME"
        workdir = self.root / "working directory"
        workdir.mkdir()
        environment = {name: value for name, value in os.environ.items() if name.upper() not in {"HOME", "USERPROFILE"}}
        environment.update({"HOME": "relative home", "USERPROFILE": "relative home"})
        program = [sys.executable, "-B", str(self.checkout_copy() / "deploy.py"), "--all", "--dry-run"]
        completed = subprocess.run(
            program,
            cwd=workdir,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            stdin=subprocess.DEVNULL,
            timeout=120,
            check=False,
        )
        self.assertEqual(1, completed.returncode, completed.stdout + completed.stderr)
        self.assertEqual(
            f"\nERROR: {variable} is 'relative home', which is not an absolute path, so the folder the runtimes read "
            f"skills from is not known.\nSet {variable} to the absolute path of your home folder and run the command "
            "again.\n\n",
            completed.stderr,
        )
        self.assertEqual("", completed.stdout)
        self.assertEqual([], list(workdir.iterdir()))


# Run deploy.py as written in a child Python whose deploy and check commands raise past everything they handle, so the
# failure reaches the entry point's runner: argv[1] is the checkout copy, argv[2] the failure, and the rest deploy.py's.
ESCAPING_FAILURE = r"""
import runpy, sys
root = sys.argv.pop(1)
sys.path.insert(0, root)
from deployer import check, pipeline
failure = KeyboardInterrupt() if sys.argv.pop(1) == "interrupt" else ValueError("injected failure")
def failing(*arguments, **keywords):
    raise failure
pipeline.execute = check.execute = failing
sys.argv[0] = root + "/deploy.py"
runpy.run_path(sys.argv[0], run_name="__main__")
"""
TRACEBACK_HEADER = "Traceback (most recent call last):\n"


class EscapingFailureTests(DeployerTestCase):
    """--debug and DEPLOYER_DEBUG show the traceback of a failure no command handled, after its FAILED line."""

    def run_failing(self, failure: str, *arguments: str, debug_variable: str | None = None) -> tuple[int, str, str]:
        environment = {key: value for key, value in os.environ.items() if key != "DEPLOYER_DEBUG"}
        environment.update({"HOME": str(self.home), "USERPROFILE": str(self.home)})
        if debug_variable is not None:
            environment["DEPLOYER_DEBUG"] = debug_variable
        result = self.run_in_checkout(ESCAPING_FAILURE, failure, *arguments, environment=environment)
        return result.code, result.stdout, result.stderr

    def test_debug_shows_the_traceback_after_the_failed_line_and_keeps_the_exit_code(self) -> None:
        for arguments, variable in (
            (("--debug",), None),
            (("--dry-run", "--debug"), None),
            (("check", "--debug"), None),
            (("--debug", "check"), None),
            (("--dry-run",), "1"),
            (("check",), "yes"),
        ):
            with self.subTest(arguments=arguments, variable=variable):
                code, output, errors = self.run_failing("error", *arguments, debug_variable=variable)
                self.assertEqual((1, "FAILED ValueError: injected failure\n"), (code, output), errors)
                self.assertTrue(errors.startswith(TRACEBACK_HEADER), errors)
                self.assertIn("in failing", errors)
                self.assertTrue(errors.endswith("ValueError: injected failure\n"), errors)

    def test_ctrl_c_shows_its_traceback_under_debug_and_keeps_exit_130(self) -> None:
        code, output, errors = self.run_failing("interrupt", "--debug")
        self.assertEqual((130, "FAILED interrupted\n"), (code, output), errors)
        self.assertTrue(errors.startswith(TRACEBACK_HEADER), errors)
        self.assertTrue(errors.endswith("KeyboardInterrupt\n"), errors)

    def test_without_debug_the_failed_line_is_the_whole_report(self) -> None:
        for failure, arguments, variable, ending in (
            ("error", (), None, (1, "FAILED ValueError: injected failure\n")),
            ("error", ("check",), None, (1, "FAILED ValueError: injected failure\n")),
            ("error", ("--dry-run",), "0", (1, "FAILED ValueError: injected failure\n")),
            ("error", ("--dry-run",), "", (1, "FAILED ValueError: injected failure\n")),
            ("interrupt", (), None, (130, "FAILED interrupted\n")),
        ):
            with self.subTest(failure=failure, arguments=arguments, variable=variable):
                code, output, errors = self.run_failing(failure, *arguments, debug_variable=variable)
                self.assertEqual((ending, ""), ((code, output), errors))

    def test_reading_debug_again_prints_nothing_and_a_refused_command_line_gives_none(self) -> None:
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            self.assertTrue(debug_given(["--debug", "--dry-run"]))
            self.assertTrue(debug_given(["verify", "--debug"]))
            self.assertFalse(debug_given(["--dry-run"]))
            self.assertFalse(debug_given(["--debug", "--bogus"]))
            self.assertFalse(debug_given(["--debug", "--at"]))
        self.assertEqual(("", ""), (output.getvalue(), errors.getvalue()))
