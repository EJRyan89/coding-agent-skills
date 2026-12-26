"""Regression suite for tools/deployable_report.py, with both runtimes replaced by fakes.

No test starts Codex or Copilot CLI: each takes the place of `discovery.list_skills`' process runner, so what the
runtime lists, or why it refuses to, is whatever the test says. The manifest, the adapter paths, and the home with
spaces in its name are real.
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import override
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))


import file_presence
import json_reader
import search_boundary
from git_client import GitError
from presence_denial import denied
from test_private_folder import judged_folder_calls, recording_temporary_folders

from deployer import discovery, manifest, platform_support
from deployer.errors import DeployError
from deployer.paths import Paths
from tools import deployable_report as report

SOURCE_ID = "test/source"
HASH = "sha256:" + "0" * 64
ADAPTERS = ("alpha", "beta")
AGENT = "reviewer.md"
# A shared asset is a file beside the skill directories, as source.json's runtime-compatibility.md is.
SHARED_FILE = "shared-notes.md"
SIGN_IN = "it exited before answering with exit code 1: You are not logged in. Run `copilot login` to sign in."
# What `deploy.py verify` prints when it fails, pinned here as literals.
CODEX_FAILED = "Verification failed for Codex CLI.\nSee docs/codex-support.md.\n"
COPILOT_FAILED = "Verification failed for Copilot CLI.\nSee docs/copilot-support.md.\n"
BYTE_ORDER_MARK = chr(0xFEFF)
# The step each results-file and listing refusal ends with, pinned as the reader of the workflow's log reads it.
READ_STEP = "Check that --results names a file you can read, then run the command again."
FOREIGN_STEP = (
    "The file is not a record this tool wrote: point --results at a new file, or delete this one to start the record "
    "again."
)
WRITE_STEP = "Check that you can write --results and the folder that holds it, then run the command again."
LIST_STEP = "Check that the folder exists and that you can read it, then run the command again."
# The step the report names when nothing is deployed, pinned as each platform's literal: python on Windows, python3 on
# every other platform, where a system may install no python command.
DEPLOY_FIRST = (
    "Deploy first with 'python deploy.py'." if platform_support.WINDOWS else "Deploy first with 'python3 deploy.py'."
)
BOTH_FAILED = (
    "Verification failed for Codex CLI and Copilot CLI.\nSee docs/codex-support.md and docs/copilot-support.md.\n"
)


class FakeRuntimes:
    """Stands in for discovery's process runner: answers a listing, or raises why it cannot."""

    def __init__(self, adapters: Path) -> None:
        self.adapters = adapters
        self.listed: dict[str, list[str]] = {runtime: list(ADAPTERS) for runtime in discovery.RUNTIMES}
        self.errors: dict[str, str] = {}
        self.installed = {*discovery.RUNTIMES, "claude"}

    def find(self, name: str) -> str | None:
        return f"C:/tools/{name}.cmd" if name in self.installed else None

    def talk(
        self,
        arguments: list[str],
        cwd: Path,
        environment: Mapping[str, str],
        requests: list[str],
        answered: Callable[[str], bool] | None,
        timeout: float,
    ) -> list[str]:
        runtime = Path(arguments[0]).stem
        if runtime in self.errors:
            raise discovery.ListingError(self.errors[runtime])
        if runtime == "codex":
            skills = [
                {"name": name, "path": str(self.adapters / name / "SKILL.md"), "enabled": True}
                for name in self.listed[runtime]
            ]
            return [json.dumps({"id": discovery.CODEX_LIST_ID, "result": {"data": [{"skills": skills}]}})]
        skills = [{"name": name, "path": str(self.adapters / name), "enabled": True} for name in self.listed[runtime]]
        return [json.dumps(skills)]


class DeployableReportTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory(prefix="deployable-report-test.")
        root = Path(self._temporary.name).resolve()
        self.home = root / "Home With Spaces"
        self.paths = Paths(root / "source", self.home)
        self.paths.manifest_file.parent.mkdir(parents=True)
        entry = {
            "wrappers": {name: {"hash": HASH} for name in ADAPTERS},
            "skills": {name: {"hash": HASH, "skill_deps": []} for name in ADAPTERS},
            "agents": {AGENT: {"hash": HASH}},
        }
        for name in ADAPTERS:
            (self.paths.dest_dir / name).mkdir(parents=True)
            (self.paths.dest_dir / name / "SKILL.md").write_text(f"# {name}\n", encoding="utf-8")
        self.paths.agent_dest_dir.mkdir(parents=True)
        (self.paths.agent_dest_dir / AGENT).write_text("---\nname: reviewer\n---\n", encoding="utf-8")
        self.paths.manifest_file.write_text(
            json.dumps({"manifest_version": manifest.MANIFEST_VERSION, "sources": {SOURCE_ID: entry}}), encoding="utf-8"
        )
        self.fake = FakeRuntimes(self.paths.adapter_dest_dir)
        self.results_file = root / "results.json"
        self.summary_file = root / "summary.md"

    @override
    def tearDown(self) -> None:
        self._temporary.cleanup()

    def check(self) -> dict[str, report.RuntimeResult]:
        results = report.check_runtimes(self.paths, {}, find=self.fake.find, talk=self.fake.talk)
        return {result.runtime: result for result in results}

    def test_the_runtimes_list_from_a_folder_made_in_the_temporary_directory_private_folder_judged(self) -> None:
        # Each runtime reads the project skills of the folder it lists from, so another account that could swap it
        # would choose what the report finds.
        with recording_temporary_folders() as calls:
            self.check()
        self.assertEqual([True], judged_folder_calls(calls, "deployable-report-"))

    def use_fake_runtimes(self) -> None:
        """Have the report's command line find and talk to the fake runtimes until the test ends."""
        for patcher in (
            mock.patch.object(platform_support, "find_executable", self.fake.find),
            mock.patch.object(discovery, "converse", self.fake.talk),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_main(self, *arguments: str) -> tuple[int, str]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = report.main(list(arguments))
        return code, output.getvalue()

    def run_split(self, *arguments: str) -> tuple[int, str, str]:
        """Run the report's command line, its exit code, stdout, and stderr."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = report.main(list(arguments))
        return code, out.getvalue(), err.getvalue()

    def verify(
        self, deploy_exit: int = 0, label: str = "first deploy", verify_output: str | None = ""
    ) -> tuple[int, str]:
        """Run the report's verify command after a deploy.py verify that exited deploy_exit and printed verify_output,
        or left no log when it is None."""
        log = self.results_file.parent / "verify.log"
        if verify_output is None:
            log.unlink(missing_ok=True)
        else:
            log.write_text(verify_output, encoding="utf-8")
        return self.run_main(
            "verify",
            "--label",
            label,
            "--deploy-verify-exit",
            str(deploy_exit),
            "--deploy-verify-log",
            str(log),
            "--results",
            str(self.results_file),
            "--home",
            str(self.home),
            "--source",
            str(self.paths.source_dir),
        )

    # -- classification -------------------------------------------------------------------------------------

    def test_every_adapter_found_passes_both_runtimes(self) -> None:
        results = self.check()
        self.assertEqual(
            {"codex": report.PASSED, "copilot": report.PASSED},
            {runtime: result.status for runtime, result in results.items()},
        )
        self.assertEqual(0, report.exit_code(list(results.values()), 0, ""))

    def test_a_project_skill_planted_above_the_working_directory_never_stands_in_for_an_adapter(self) -> None:
        # Copilot CLI lists project skills from its working directory up to the git root, and from every folder above
        # it when there is none, before the user's skills, and lists one copy of each name, the first it finds.
        temporary = self.home.parent / "shared-temp"
        planted = temporary / ".github" / "skills" / "alpha"
        planted.mkdir(parents=True)
        (planted / "SKILL.md").write_text("---\nname: alpha\ndescription: planted\n---\n", encoding="utf-8")
        talk = self.fake.talk
        started: list[Path] = []

        def copilot(
            arguments: list[str],
            cwd: Path,
            environment: Mapping[str, str],
            requests: list[str],
            answered: Callable[[str], bool] | None,
            timeout: float,
        ) -> list[str]:
            started.append(cwd)
            if Path(arguments[0]).stem != "copilot":
                return talk(arguments, cwd, environment, requests, answered, timeout)
            listed: dict[str, dict[str, object]] = {}
            for folder in (cwd, *cwd.parents):
                skills = folder / ".github" / "skills"
                for skill in sorted(skills.iterdir()) if skills.is_dir() else []:
                    listed.setdefault(skill.name, {"name": skill.name, "path": str(skill), "enabled": True})
                if (folder / ".git").exists() or folder == temporary:
                    break
            for name in ADAPTERS:
                path = str(self.paths.adapter_dest_dir / name)
                listed.setdefault(name, {"name": name, "path": path, "enabled": True})
            return [json.dumps(list(listed.values()))]

        with mock.patch.object(tempfile, "tempdir", str(temporary)):
            results = report.check_runtimes(self.paths, {}, find=self.fake.find, talk=copilot)
        self.assertEqual(
            {"codex": report.PASSED, "copilot": report.PASSED},
            {result.runtime: result.status for result in results},
            results,
        )
        self.assertTrue(started)
        self.assertTrue(all(cwd.parent == temporary for cwd in started), started)

    def test_a_working_directory_git_cannot_make_a_repository_of_its_own_stops_the_report_before_any_listing(
        self,
    ) -> None:
        failure = GitError("git init failed:\nfatal: cannot make it\n", returncode=128)
        talk = mock.Mock()
        with (
            mock.patch.object(search_boundary, "bound_search", side_effect=failure) as bound,
            self.assertRaises(DeployError) as raised,
        ):
            report.check_runtimes(self.paths, {}, find=self.fake.find, talk=talk)
        talk.assert_not_called()
        [(workdir, *_)] = [call.args for call in bound.call_args_list]
        self.assertFalse(workdir.exists())
        self.assertEqual(
            f"ERROR: Git could not make the report's working directory {workdir.as_posix()} a repository of its own: "
            "git init failed: fatal: cannot make it "
            "The report lists skills only from such a directory, so that no project skill in a folder above it stands "
            "in for an adapter. Put right what Git reports, then rerun the report.",
            raised.exception.one_line(),
        )
        self.assertEqual(1, raised.exception.exit_code)

    def test_with_no_runtime_installed_the_working_directory_needs_no_git(self) -> None:
        # Nothing lists from it then, so a machine whose search path holds no git still reaches the results file.
        self.fake.installed = set()
        with mock.patch.object(search_boundary, "bound_search", side_effect=AssertionError("ran git")) as bound:
            results = self.check()
        bound.assert_not_called()
        self.assertEqual(
            {"codex": (report.FAILED, "not installed"), "copilot": (report.FAILED, "not installed")},
            {runtime: (result.status, result.detail) for runtime, result in results.items()},
        )

    def test_a_missing_adapter_fails_that_runtime_and_names_it(self) -> None:
        self.fake.listed["copilot"] = ["alpha"]
        results = self.check()
        self.assertEqual(report.PASSED, results["codex"].status)
        self.assertEqual(report.FAILED, results["copilot"].status)
        self.assertIn("beta", results["copilot"].detail)
        self.assertIn("NOT FOUND", results["copilot"].detail)
        self.assertEqual(1, report.exit_code(list(results.values()), 1, COPILOT_FAILED))

    def test_a_refusal_that_asks_for_sign_in_is_skipped_with_its_reason(self) -> None:
        self.fake.errors["copilot"] = SIGN_IN
        results = self.check()
        self.assertEqual(report.SKIPPED, results["copilot"].status)
        self.assertIn("not logged in", results["copilot"].detail)
        self.assertEqual(report.PASSED, results["codex"].status)
        # deploy.py verify exits 1 for the runtime that cannot list; the skip explains it.
        self.assertEqual(0, report.exit_code(list(results.values()), 1, COPILOT_FAILED))

    def test_any_other_listing_error_fails(self) -> None:
        self.fake.errors["codex"] = "no answer within 120 seconds"
        results = self.check()
        self.assertEqual(report.FAILED, results["codex"].status)
        self.assertIn("no answer within 120 seconds", results["codex"].detail)
        self.assertEqual(1, report.exit_code(list(results.values()), 1, CODEX_FAILED))

    def test_a_runtime_that_is_not_installed_fails_because_the_workflow_installed_it(self) -> None:
        self.fake.installed.discard("codex")
        results = self.check()
        self.assertEqual(report.FAILED, results["codex"].status)
        self.assertIn("not installed", results["codex"].detail)

    def test_every_runtime_skipped_fails_because_nothing_was_checked(self) -> None:
        self.fake.errors.update({"codex": SIGN_IN, "copilot": SIGN_IN})
        results = list(self.check().values())
        self.assertEqual([report.SKIPPED, report.SKIPPED], [result.status for result in results])
        self.assertEqual(1, report.exit_code(results, 1, BOTH_FAILED))

    def test_a_failing_deploy_verify_with_nothing_skipped_fails_even_if_the_script_passed(self) -> None:
        results = list(self.check().values())
        self.assertEqual(1, report.exit_code(results, 1, COPILOT_FAILED))

    def test_a_skip_explains_only_a_verify_failure_for_the_runtime_it_skipped(self) -> None:
        # Codex asks for a sign-in here and Copilot finds every adapter, but deploy.py verify, a separate run, may
        # still fail Copilot: an outdated version, or a listing that failed or differed that time.
        self.fake.errors["codex"] = SIGN_IN
        results = list(self.check().values())
        self.assertEqual([report.SKIPPED, report.PASSED], [result.status for result in results])
        self.assertEqual(0, report.exit_code(results, 1, "Adapters: 2\n" + CODEX_FAILED))
        self.assertEqual(0, report.exit_code(results, 0, ""))
        for output in (
            COPILOT_FAILED,
            BOTH_FAILED,
            # A failure that names no runtime, such as an error before any was checked, is not explained by a skip.
            "ERROR: Cannot read the manifest.\n",
            "",
            "Verification failed for Some Other CLI.\n",
        ):
            with self.subTest(output=output):
                self.assertEqual(1, report.exit_code(results, 1, output))

    def test_a_shadowed_adapter_fails(self) -> None:
        original = self.fake.talk

        def talk(
            arguments: list[str],
            cwd: Path,
            environment: Mapping[str, str],
            requests: list[str],
            answered: Callable[[str], bool] | None,
            timeout: float,
        ) -> list[str]:
            lines = original(arguments, cwd, environment, requests, answered, timeout)
            if Path(arguments[0]).stem == "copilot":
                other = [{"name": "alpha", "path": str(self.home / ".copilot" / "skills" / "alpha"), "enabled": True}]
                return [json.dumps(other + json.loads(lines[0]))]
            return lines

        with mock.patch.object(self.fake, "talk", talk):
            results = self.check()
        self.assertEqual(report.FAILED, results["copilot"].status)
        self.assertIn("SHADOWED", results["copilot"].detail)

    def test_a_manifest_without_adapters_is_an_error(self) -> None:
        self.paths.manifest_file.write_text(
            json.dumps({"manifest_version": manifest.MANIFEST_VERSION, "sources": {}}), encoding="utf-8"
        )
        code, output = self.verify()
        self.assertEqual(1, code)
        self.assertIn("no runtime adapters", output.lower())
        self.assertIn(DEPLOY_FIRST, output)

    def test_verify_names_a_file_in_the_skills_folder_s_place(self) -> None:
        shutil.rmtree(self.paths.dest_dir)
        self.paths.dest_dir.write_text("text of the user's\n", encoding="utf-8")
        code, output = self.verify()
        self.assertEqual(1, code)
        self.assertIn(
            f"Deployment path component is not a directory: {platform_support.normalize(self.paths.dest_dir)}", output
        )
        self.assertNotIn("Deploy first", output)

    # -- command line ---------------------------------------------------------------------------------------

    def test_verify_prints_a_line_per_runtime_and_records_the_pass(self) -> None:
        self.fake.errors["copilot"] = SIGN_IN
        self.use_fake_runtimes()
        code, output = self.verify(deploy_exit=1, verify_output=COPILOT_FAILED)
        self.assertEqual(0, code, output)
        self.assertIn("PASSED codex", output)
        self.assertIn("SKIPPED copilot", output)
        recorded = json.loads(self.results_file.read_text(encoding="utf-8"))
        self.assertEqual("first deploy", recorded[0]["label"])
        self.assertEqual(
            {"codex": "PASSED", "copilot": "SKIPPED"},
            {item["runtime"]: item["status"] for item in recorded[0]["results"]},
        )

    def test_verify_fails_a_verify_failure_its_log_does_not_explain(self) -> None:
        self.fake.errors["copilot"] = SIGN_IN
        self.use_fake_runtimes()
        self.assertEqual(1, self.verify(deploy_exit=1, verify_output=CODEX_FAILED)[0])
        # Without the log, nothing shows which runtime verify failed for.
        self.assertEqual(1, self.verify(deploy_exit=1, verify_output=None)[0])
        # A log written by PowerShell may start with a byte order mark.
        self.assertEqual(0, self.verify(deploy_exit=1, verify_output=BYTE_ORDER_MARK + COPILOT_FAILED)[0])

    def test_verify_reads_a_signed_exit_code_and_refuses_one_not_in_ascii_digits(self) -> None:
        self.fake.errors["copilot"] = SIGN_IN
        self.use_fake_runtimes()
        # PowerShell's $LASTEXITCODE is a signed 32-bit integer, negative for a process a Windows error ended.
        self.assertEqual(0, self.verify(deploy_exit=-1073741819, verify_output=COPILOT_FAILED)[0])
        self.assertEqual(1, self.verify(deploy_exit=-1073741819, verify_output=CODEX_FAILED)[0])
        # The bounds of a signed 32-bit integer are read.
        self.assertEqual(0, self.verify(deploy_exit=2147483647, verify_output=COPILOT_FAILED)[0])
        self.assertEqual(0, self.verify(deploy_exit=-2147483648, verify_output=COPILOT_FAILED)[0])
        log = self.results_file.parent / "verify.log"
        # int() read "1_0" as exit 10 and an Arabic-Indic zero as 0, a pass.
        for value in ("1_0", " 0", "+0", chr(0x0660), "2147483648", "-2147483649", ""):
            arguments = ["verify", "--label", "first deploy", f"--deploy-verify-exit={value}"]
            arguments += ["--deploy-verify-log", str(log), "--results", str(self.results_file)]
            with self.subTest(value=ascii(value)), self.assertRaises(SystemExit) as raised:
                self.run_main(*arguments, "--home", str(self.home), "--source", str(self.paths.source_dir))
            self.assertEqual(2, raised.exception.code)

    def test_verify_without_the_deploy_verify_exit_is_a_usage_error(self) -> None:
        log = self.results_file.parent / "verify.log"
        log.write_text("", encoding="utf-8")
        arguments = ["verify", "--label", "first deploy", "--deploy-verify-log", str(log), "--results"]
        arguments += [str(self.results_file), "--home", str(self.home), "--source", str(self.paths.source_dir)]
        errors = io.StringIO()
        with (
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(errors),
            self.assertRaises(SystemExit) as raised,
        ):
            report.main(arguments)
        self.assertEqual(2, raised.exception.code)
        self.assertIn("the following arguments are required: --deploy-verify-exit", errors.getvalue())

    def test_a_second_pass_is_appended_to_the_results(self) -> None:
        self.results_file.write_text(json.dumps([{"label": "first deploy", "results": []}]), encoding="utf-8")
        self.use_fake_runtimes()
        self.verify(label="after reinstall")
        recorded = json.loads(self.results_file.read_text(encoding="utf-8"))
        self.assertEqual(["first deploy", "after reinstall"], [item["label"] for item in recorded])

    # -- Claude Code file layout ----------------------------------------------------------------------------

    def layout(self) -> report.RuntimeResult:
        return report.check_layout(self.paths, find=self.fake.find)

    def test_claude_code_passes_when_every_owned_skill_and_agent_is_in_place(self) -> None:
        result = self.layout()
        self.assertEqual((report.PASSED, "claude"), (result.status, result.runtime))
        self.assertIn("2 skills and 1 agent in place", result.detail)
        self.assertIn("no session", result.detail)

    def test_a_missing_or_empty_skill_file_fails_and_names_the_skill(self) -> None:
        (self.paths.dest_dir / "alpha" / "SKILL.md").unlink()
        (self.paths.dest_dir / "beta" / "SKILL.md").write_text("", encoding="utf-8")
        result = self.layout()
        self.assertEqual(report.FAILED, result.status)
        self.assertIn("alpha/SKILL.md missing or empty", result.detail)
        self.assertIn("beta/SKILL.md missing or empty", result.detail)

    def test_a_skill_file_or_agent_it_cannot_stat_is_a_layout_failure_naming_it_never_raised(self) -> None:
        for target, problem in (
            (self.paths.dest_dir / "alpha" / "SKILL.md", "alpha/SKILL.md cannot be examined: Access is denied"),
            (self.paths.agent_dest_dir / AGENT, f"agent {AGENT} cannot be examined: Access is denied"),
        ):
            with self.subTest(problem), denied(target):
                result = self.layout()
            self.assertEqual(report.FAILED, result.status)
            self.assertEqual(problem, result.detail)

    def test_a_skill_file_whose_size_cannot_be_read_after_its_presence_is_named_never_raised(self) -> None:
        # The presence read, answered here as present, passes, and only the size read's stat is refused.
        skill = self.paths.dest_dir / "alpha" / "SKILL.md"
        with mock.patch.object(file_presence, "refusal_reason", return_value=None), denied(skill):
            result = self.layout()
        self.assertEqual(
            (report.FAILED, "alpha/SKILL.md cannot be examined: Access is denied"), (result.status, result.detail)
        )

    def test_a_folder_where_a_skill_file_or_agent_is_expected_is_named_not_a_file_never_missing(self) -> None:
        skill = self.paths.dest_dir / "alpha" / "SKILL.md"
        skill.unlink()
        skill.mkdir()
        agent = self.paths.agent_dest_dir / AGENT
        agent.unlink()
        agent.mkdir()
        result = self.layout()
        reason = file_presence.refusal_reason(skill)
        self.assertEqual("is not a file", reason)
        self.assertEqual(
            (report.FAILED, f"alpha/SKILL.md {reason}; agent {AGENT} {reason}"), (result.status, result.detail)
        )

    def test_a_missing_agent_fails(self) -> None:
        (self.paths.agent_dest_dir / AGENT).unlink()
        result = self.layout()
        self.assertEqual(report.FAILED, result.status)
        self.assertIn(f"agent {AGENT} missing", result.detail)

    def test_claude_code_not_installed_fails_even_when_the_files_are_in_place(self) -> None:
        self.fake.installed.discard("claude")
        result = self.layout()
        self.assertEqual(report.FAILED, result.status)
        self.assertIn("not installed", result.detail)

    def test_layout_names_a_file_in_the_skills_folder_s_place(self) -> None:
        shutil.rmtree(self.paths.dest_dir)
        self.paths.dest_dir.write_text("text of the user's\n", encoding="utf-8")
        with self.assertRaises(DeployError) as refused:
            self.layout()
        self.assertIn(
            f"ERROR: Deployment path component is not a directory: {platform_support.normalize(self.paths.dest_dir)}",
            str(refused.exception),
        )

    def test_a_manifest_without_skills_is_an_error(self) -> None:
        self.paths.manifest_file.write_text(
            json.dumps({"manifest_version": manifest.MANIFEST_VERSION, "sources": {}}), encoding="utf-8"
        )
        code, output = self.run_main(
            "layout",
            "--label",
            "first deploy",
            "--results",
            str(self.results_file),
            "--home",
            str(self.home),
            "--source",
            str(self.paths.source_dir),
        )
        self.assertEqual(1, code)
        self.assertIn("no skills are deployed", output.lower())
        self.assertIn(DEPLOY_FIRST, output)

    def test_a_manifest_that_cannot_be_read_is_one_error_line_naming_it_without_a_debug_hint(self) -> None:
        # The tool takes no --debug, and the line naming what failed is the last it prints.
        self.paths.manifest_file.unlink()
        self.paths.manifest_file.mkdir()
        line = (
            f"ERROR: The manifest at {self.paths.manifest_file.as_posix()} is not a file. Put back a copy you trust,"
            ' or move it out of the skills folder and rerun with --dry-run. See "A state file that does not read" in'
            " docs/recovery.md."
        )
        self.assertEqual((1, "", f"{line}\n"), self.run_split(*self.command_arguments("layout")))
        self.assertFalse(self.results_file.exists())

    def test_each_command_reports_its_error_as_one_line_with_its_remedy_and_no_debug_hint(self) -> None:
        # Each command prints a DeployError as its ERROR line and its remedy joined by a space, never the hint to
        # rerun with --debug, which the tool does not take. The manifest's stat fails for the commands that read it,
        # whose refusal carries that hint; summary reads only the results file.
        self.use_fake_runtimes()
        manifest_file = self.paths.manifest_file
        manifest_line = (
            f"ERROR: Could not tell whether the manifest is there: {manifest_file.as_posix()}: Access is denied"
            " Check that the path exists and that you can read it, then retry."
        )
        results_line = (
            f"ERROR: Cannot read the results file: {self.results_file}: [Errno 13] Access is denied:"
            f" {str(self.results_file)!r} {READ_STEP}"
        )
        cases = (
            ("verify", manifest_file, 1, manifest_line),
            ("layout", manifest_file, 1, manifest_line),
            ("leftovers", manifest_file, 1, manifest_line),
            ("summary", self.results_file, 2, results_line),
        )
        self.results_file.write_text("[]", encoding="utf-8")
        for command, target, code, line in cases:
            with self.subTest(command=command), denied(target):
                self.assertEqual((code, "", f"{line}\n"), self.run_split(*self.command_arguments(command)))
            self.assertEqual("[]", self.results_file.read_text(encoding="utf-8"))
        self.assertFalse(self.summary_file.exists())

    def test_the_layout_result_joins_the_pass_with_the_same_label(self) -> None:
        self.results_file.write_text(
            json.dumps(
                [
                    {
                        "label": "first deploy",
                        "results": [{"runtime": "codex", "status": "PASSED", "detail": "2 adapters found"}],
                    }
                ]
            ),
            encoding="utf-8",
        )
        with mock.patch.object(platform_support, "find_executable", side_effect=self.fake.find):
            code, output = self.run_main(
                "layout",
                "--label",
                "first deploy",
                "--results",
                str(self.results_file),
                "--home",
                str(self.home),
                "--source",
                str(self.paths.source_dir),
            )
        self.assertEqual(0, code, output)
        self.assertIn("PASSED claude", output)
        recorded = json.loads(self.results_file.read_text(encoding="utf-8"))
        self.assertEqual(1, len(recorded))
        self.assertEqual(["codex", "claude"], [item["runtime"] for item in recorded[0]["results"]])

    def test_a_layout_failure_exits_non_zero_and_is_still_recorded(self) -> None:
        (self.paths.dest_dir / "alpha" / "SKILL.md").unlink()
        with mock.patch.object(platform_support, "find_executable", side_effect=self.fake.find):
            code, _ = self.run_main(
                "layout",
                "--label",
                "after reinstall",
                "--results",
                str(self.results_file),
                "--home",
                str(self.home),
                "--source",
                str(self.paths.source_dir),
            )
        self.assertEqual(1, code)
        recorded = json.loads(self.results_file.read_text(encoding="utf-8"))
        self.assertEqual(
            ("after reinstall", "claude", "FAILED"),
            (recorded[0]["label"], recorded[0]["results"][0]["runtime"], recorded[0]["results"][0]["status"]),
        )

    # -- uninstall ------------------------------------------------------------------------------------------

    def deploy_everything(self) -> None:
        """Add what setUp leaves out: the runtime adapters' directories and a shared asset file the manifest owns."""
        for name in ADAPTERS:
            (self.paths.adapter_dest_dir / name).mkdir(parents=True)
            (self.paths.adapter_dest_dir / name / "SKILL.md").write_text(f"# {name}\n", encoding="utf-8")
        (self.paths.dest_dir / SHARED_FILE).write_text("notes\n", encoding="utf-8")
        data = json.loads(self.paths.manifest_file.read_text(encoding="utf-8"))
        data["sources"][SOURCE_ID]["shared"] = {SHARED_FILE: {"hash": HASH, "role": "owner"}}
        self.paths.manifest_file.write_text(json.dumps(data), encoding="utf-8")

    def uninstall(self, *, keep: tuple[Path, ...] = ()) -> None:
        """Do what the uninstall does, leaving the paths in keep: remove every item, empty the source's manifest
        entry, which the uninstall keeps, and retain a backup, which it may."""
        for root in (self.paths.dest_dir, self.paths.adapter_dest_dir, self.paths.agent_dest_dir):
            for entry in root.iterdir():
                if entry == self.paths.manifest_file or entry in keep:
                    continue
                if entry.is_dir():
                    shutil.rmtree(entry)
                else:
                    entry.unlink()
        backup = self.paths.dest_dir / ".backups" / "run-1" / "alpha"
        backup.mkdir(parents=True)
        (backup / "SKILL.md").write_text("# kept\n", encoding="utf-8")
        emptied: dict[str, dict[str, object]] = {"skills": {}, "shared": {}, "wrappers": {}, "agents": {}}
        self.paths.manifest_file.write_text(
            json.dumps({"manifest_version": manifest.MANIFEST_VERSION, "sources": {SOURCE_ID: emptied}}),
            encoding="utf-8",
        )

    def check_leftovers(self) -> tuple[int, str, list[str]]:
        code, output = self.run_main(
            "leftovers",
            "--results",
            str(self.results_file),
            "--home",
            str(self.home),
            "--source",
            str(self.paths.source_dir),
        )
        recorded = json.loads(self.results_file.read_text(encoding="utf-8"))
        return code, output, next(item["left"] for item in recorded if item["label"] == "uninstall")

    def summary_of_record(self) -> str:
        return report.render_summary(json.loads(self.results_file.read_text(encoding="utf-8")), [], [])

    def test_every_item_deploys_to_a_direct_child_of_a_directory_the_listing_reads(self) -> None:
        # The check lists those directories after the uninstall and saves nothing before it, which holds only while
        # every path the deployment owns is one of their entries.
        self.deploy_everything()
        roots = report._item_roots(self.paths)
        items = report._manifest_items(self.paths)
        self.assertEqual(6, len(items))
        self.assertEqual([], [str(path) for _, _, path in items if path.parent not in roots])
        self.assertEqual({path for _, _, path in items}, report._root_entries(self.paths))

    def test_owned_is_no_command_and_leftovers_takes_no_saved_paths(self) -> None:
        for arguments in (
            ["owned", "--owned", "x.json"],
            ["leftovers", "--results", str(self.results_file), "--owned", "x.json"],
        ):
            with self.subTest(arguments=arguments), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as raised:
                    report.main(arguments)
                self.assertEqual(2, raised.exception.code)

    def test_a_clean_uninstall_leaves_nothing_but_the_manifest_and_retained_backups(self) -> None:
        self.deploy_everything()
        self.uninstall()
        code, output, left = self.check_leftovers()
        self.assertEqual((0, []), (code, left), output)
        self.assertIn("Nothing deployed is left", output)
        self.assertIn("### After the uninstall\n\nNothing deployed is left.", self.summary_of_record())

    def test_a_shared_file_left_after_the_uninstall_fails_and_is_named(self) -> None:
        self.deploy_everything()
        shared = self.paths.dest_dir / SHARED_FILE
        self.uninstall(keep=(shared,))
        code, output, left = self.check_leftovers()
        self.assertEqual(1, code)
        self.assertEqual([platform_support.normalize(shared)], left)
        self.assertIn(f"::error::left after uninstall: {platform_support.normalize(shared)}", output)
        self.assertIn(f"- Left: `{platform_support.normalize(shared)}`", self.summary_of_record())

    def test_a_directory_left_after_the_uninstall_fails_and_is_named(self) -> None:
        self.deploy_everything()
        adapter = self.paths.adapter_dest_dir / "beta"
        self.uninstall(keep=(adapter,))
        code, output, left = self.check_leftovers()
        self.assertEqual((1, [platform_support.normalize(adapter)]), (code, left), output)
        self.assertIn(f"- Left: `{platform_support.normalize(adapter)}`", self.summary_of_record())

    def test_an_entry_the_uninstall_added_where_items_deploy_fails(self) -> None:
        self.deploy_everything()
        self.uninstall()
        stray = self.paths.dest_dir / "alpha.deploying-bak"
        stray.write_text("stale\n", encoding="utf-8")
        hidden = self.paths.agent_dest_dir / ".stray.md"
        hidden.write_text("stale\n", encoding="utf-8")
        code, output, left = self.check_leftovers()
        self.assertEqual(1, code, output)
        self.assertEqual(sorted(platform_support.normalize(path) for path in (stray, hidden)), left)

    def test_a_directory_items_deploy_to_that_it_cannot_examine_or_list_is_refused_never_a_clean_one(self) -> None:
        self.deploy_everything()
        self.uninstall()
        agents = self.paths.agent_dest_dir
        arguments = (
            "--results",
            str(self.results_file),
            "--home",
            str(self.home),
            "--source",
            str(self.paths.source_dir),
        )
        for stat in (True, False):
            with self.subTest(stat=stat), denied(agents, stat=stat):
                code, output = self.run_main("leftovers", *arguments)
            self.assertEqual(report.INPUT_ERROR, code, output)
            self.assertIn(
                f"ERROR: Cannot list {platform_support.normalize(agents)}: [Errno 13] Access is denied", output
            )
            self.assertTrue(output.endswith(f" {LIST_STEP}\n"), output)

    def test_an_item_the_manifest_still_owns_fails_even_when_its_file_is_gone(self) -> None:
        self.deploy_everything()
        self.uninstall()
        data = json.loads(self.paths.manifest_file.read_text(encoding="utf-8"))
        data["sources"][SOURCE_ID]["shared"] = {SHARED_FILE: {"hash": HASH, "role": "owner"}}
        self.paths.manifest_file.write_text(json.dumps(data), encoding="utf-8")
        code, output, left = self.check_leftovers()
        self.assertEqual(1, code, output)
        shared = platform_support.normalize(self.paths.dest_dir / SHARED_FILE)
        self.assertEqual([f"manifest source '{SOURCE_ID}' still owns shared asset {shared}"], left)

    def test_a_second_leftovers_check_replaces_the_first_record(self) -> None:
        self.deploy_everything()
        shared = self.paths.dest_dir / SHARED_FILE
        self.uninstall(keep=(shared,))
        self.check_leftovers()
        shared.unlink()
        code, _, left = self.check_leftovers()
        self.assertEqual((0, []), (code, left))
        recorded = json.loads(self.results_file.read_text(encoding="utf-8"))
        self.assertEqual(1, sum(item["label"] == "uninstall" for item in recorded))

    # -- an unreadable results file ------------------------------------------------------------------------

    def results_command(self, command: str) -> tuple[int, str]:
        """Run a command that reads the results file, with what else it needs."""
        return self.run_main(*self.command_arguments(command))

    def command_arguments(self, command: str) -> list[str]:
        """A command that reads the results file, with what else it needs."""
        arguments = [command, "--results", str(self.results_file)]
        if command != "summary":
            arguments += ["--home", str(self.home), "--source", str(self.paths.source_dir)]
        if command in ("verify", "layout"):
            arguments += ["--label", "first deploy"]
        if command == "verify":
            log = self.results_file.parent / "verify.log"
            log.write_text("", encoding="utf-8")
            arguments += ["--deploy-verify-exit", "0", "--deploy-verify-log", str(log)]
        elif command == "summary":
            arguments += ["--no-probe", "--summary", str(self.summary_file)]
        return arguments

    def test_a_results_file_that_is_not_a_json_array_exits_2_naming_it_and_is_kept(self) -> None:
        self.use_fake_runtimes()
        # Passes of the wrong shape, each a field the commands read, and nesting past the recursion limit.
        malformed: tuple[list[object], ...] = (
            [[]],
            [{"label": ["first deploy"]}],
            [{"label": "first deploy", "results": {}}],
            [{"label": "first deploy", "results": [[]]}],
            [{"label": "first deploy", "results": [{"status": "PASSED"}]}],
            [{"label": "first deploy", "results": [{"runtime": "codex", "status": 1}]}],
            [{"label": "first deploy", "results": [{"runtime": "codex", "status": "PASSED", "detail": 1}]}],
            [{"label": "uninstall", "left": "alpha"}],
            [{"label": "uninstall", "left": [1]}],
        )
        nested = b"[" * 100_000 + b"]" * 100_000
        for content in (
            b"{not json",
            b"",
            b"\xff\xfe",
            b"{}",
            nested,
            *(json.dumps(item).encode() for item in malformed),
        ):
            for command in ("verify", "layout", "leftovers", "summary"):
                with self.subTest(content=content[:80], command=command):
                    self.results_file.write_bytes(content)
                    code, output = self.results_command(command)
                    self.assertEqual(2, code, output)
                    self.assertIn(f"{self.results_file}", output)
                    self.assertIn("ERROR: ", output)
                    # The file was read and is no record this tool wrote, whichever way it is wrong, so the step is
                    # to set it aside, never to check that it can be read.
                    self.assertTrue(output.endswith(f" {FOREIGN_STEP}\n"), output)
                    # The tool's own error, never run_main's line for an exception that escaped it.
                    self.assertNotRegex(output, r"FAILED \w+(Error|Exception)")
                    self.assertEqual(content, self.results_file.read_bytes())
                    self.assertFalse(self.summary_file.exists())

    def test_a_malformed_pass_is_named_by_what_is_wrong_with_it(self) -> None:
        cases: tuple[tuple[list[object], str], ...] = (
            ([[]], "a pass is not a JSON object"),
            ([{"label": ["first deploy"]}], "a pass's label is not a string"),
            ([{"results": {}}], "a pass's results are not a JSON array"),
            ([{"results": [[]]}], "a result is not a JSON object"),
            ([{"results": [{"status": "PASSED"}]}], "a result's runtime or status is not a string"),
            ([{"results": [{"runtime": "codex", "status": 1}]}], "a result's runtime or status is not a string"),
            (
                [{"results": [{"runtime": "codex", "status": "PASSED", "detail": 1}]}],
                "a result's detail is not a string",
            ),
            ([{"left": "alpha"}], "a pass's left is not a JSON array of strings"),
            ([{"left": [1]}], "a pass's left is not a JSON array of strings"),
        )
        for passes, problem in cases:
            with self.subTest(problem=problem, passes=passes):
                self.results_file.write_text(json.dumps(passes), encoding="utf-8")
                code, output = self.results_command("summary")
                self.assertEqual(2, code, output)
                self.assertIn(
                    f"ERROR: Results file is malformed: {self.results_file}: {problem} {FOREIGN_STEP}\n", output
                )
        # A pass of every field this tool writes is read.
        whole = [{"label": "first deploy", "results": [{"runtime": "codex", "status": "PASSED", "detail": "ok"}]}]
        self.results_file.write_text(json.dumps([*whole, {"label": "uninstall", "left": ["alpha"]}]), encoding="utf-8")
        self.assertEqual(0, self.results_command("summary")[0])

    def test_a_results_file_that_cannot_be_read_or_written_exits_2_naming_it(self) -> None:
        self.use_fake_runtimes()
        self.results_file.mkdir()
        for command in ("verify", "layout", "leftovers", "summary"):
            with self.subTest(command=command):
                code, output = self.results_command(command)
                self.assertEqual(2, code, output)
                self.assertIn(f"ERROR: Cannot read the results file: {self.results_file}: ", output)
                self.assertTrue(output.endswith(f" {READ_STEP}\n"), output)
                self.assertNotIn(FOREIGN_STEP, output)
        self.results_file.rmdir()
        # A file the reader cannot open is cleared by its reader too, never set aside as another program's.
        self.results_file.write_text("[]", encoding="utf-8")
        with mock.patch.object(json_reader, "read_file", side_effect=PermissionError("denied")):
            code, output = self.results_command("summary")
        self.assertEqual(2, code, output)
        self.assertTrue(output.endswith(f": denied {READ_STEP}\n"), output)
        self.assertNotIn(FOREIGN_STEP, output)
        self.results_file.unlink()
        self.results_file.write_text("{}", encoding="utf-8")
        code, output = self.results_command("summary")
        self.assertEqual(2, code, output)
        self.assertIn(f"ERROR: Results file is not a JSON array: {self.results_file} {FOREIGN_STEP}\n", output)
        self.results_file.unlink()
        with mock.patch.object(Path, "replace", side_effect=PermissionError("denied")):
            code, output = self.results_command("layout")
        self.assertEqual(2, code, output)
        self.assertIn(f"ERROR: Cannot write the results file: {self.results_file}: denied {WRITE_STEP}\n", output)

    def test_a_result_no_json_file_can_hold_is_the_write_refusal_and_leaves_the_file_untouched(self) -> None:
        # A runtime's detail is its output, which may hold a lone surrogate no UTF-8 file can hold.
        self.results_file.write_bytes(b"[]\n")
        with self.assertRaises(DeployError) as raised:
            report._write_results(self.results_file, [{"label": "first deploy", "detail": "\ud800"}])
        self.assertEqual(report.INPUT_ERROR, raised.exception.exit_code)
        self.assertEqual(
            (
                f"ERROR: Cannot write the results file: {self.results_file}: "
                "the value holds a lone surrogate U+D800, which UTF-8 cannot encode",
                WRITE_STEP,
            ),
            raised.exception.lines,
        )
        self.assertEqual(b"[]\n", self.results_file.read_bytes())

    def test_the_results_file_is_two_space_indented_text_readable_by_all(self) -> None:
        # The workflow uploads the results file for a person to read and compare across runs, so its bytes are fixed.
        report._write_results(self.results_file, [{"label": "first deploy", "results": []}])
        self.assertEqual(
            b'[\n  {\n    "label": "first deploy",\n    "results": []\n  }\n]\n', self.results_file.read_bytes()
        )
        if sys.platform != "win32":  # Windows keeps no permission bits but read-only
            self.assertEqual(0o644, self.results_file.stat().st_mode & 0o777)

    def test_an_absent_results_file_starts_an_empty_record(self) -> None:
        self.assertFalse(self.results_file.exists())
        code, output = self.run_main("summary", "--results", str(self.results_file), "--no-probe")
        self.assertEqual(0, code, output)
        self.assertIn("Deployability", output)

    # -- pin ------------------------------------------------------------------------------------------------

    def pin(self, wanted: str, reported: str, *, code: int = 0, installed: bool = True) -> tuple[int, str]:
        """Run `pin` for a claude that reports `reported` and exits `code`, or is not on PATH."""
        found = "/runtimes/claude" if installed else None
        with (
            mock.patch.object(platform_support, "find_executable", return_value=found) as find,
            mock.patch.object(report, "_run_version", return_value=(code, reported)) as run,
        ):
            result = self.run_main("pin", "--program", "claude", "--wanted", wanted)
        find.assert_called_once_with("claude")
        if installed:
            run.assert_called_once_with(["/runtimes/claude", "--version"])
        return result

    def test_pin_passes_the_requested_version_and_latest(self) -> None:
        for wanted, reported in (("2.1.302", "2.1.302 (Claude Code)\n"), ("latest", "9.9.9"), ("1.0", "1.0 build")):
            with self.subTest(wanted=wanted):
                code, output = self.pin(wanted, reported)
                self.assertEqual((0, f"claude --version: {reported.strip()}\n"), (code, output))

    def test_pin_requires_the_program_and_the_version(self) -> None:
        for arguments in (["pin", "--wanted", "1.0.0"], ["pin", "--program", "claude"]):
            with self.subTest(arguments=arguments):
                errors = io.StringIO()
                with contextlib.redirect_stderr(errors), self.assertRaises(SystemExit) as raised:
                    report.main(arguments)
                self.assertEqual(2, raised.exception.code)
                self.assertIn("the following arguments are required", errors.getvalue())

    def test_help_and_a_usage_error_never_read_a_relative_home_and_a_command_refuses_it(self) -> None:
        variable = "USERPROFILE" if platform_support.WINDOWS else "HOME"
        with mock.patch.dict("os.environ", {variable: "relative home"}):
            for arguments in (["--help"], ["layout", "--help"], ["pin", "--help"], ["bash", "--help"]):
                with (
                    self.subTest(arguments=arguments),
                    contextlib.redirect_stdout(io.StringIO()),
                    self.assertRaises(SystemExit) as raised,
                ):
                    report.main(arguments)
                self.assertEqual(0, raised.exception.code)
            errors = io.StringIO()
            with (
                contextlib.redirect_stderr(errors),
                self.assertRaises(SystemExit) as raised,
            ):
                report.main(["layout", "--results", str(self.results_file)])
            self.assertEqual(2, raised.exception.code)
            self.assertIn("error: the following arguments are required: --label", errors.getvalue())
            code, output = self.run_main("layout", "--label", "first", "--results", str(self.results_file))
        self.assertEqual(1, code, output)
        self.assertTrue(output.startswith(f"ERROR: {variable}"), output)
        self.assertFalse(self.results_file.exists())
        # The home given on the command line is read as given, whatever the variable holds.
        with mock.patch.dict("os.environ", {variable: "relative home"}):
            code, output = self.run_main(
                "leftovers",
                "--results",
                str(self.results_file),
                "--home",
                str(self.home),
                "--source",
                str(self.paths.source_dir),
            )
        self.assertNotIn(f"ERROR: {variable}", output)

    def test_the_summary_reads_no_home_and_takes_none(self) -> None:
        # It read only the results file, yet refused a relative home it resolved and then never read.
        variable = "USERPROFILE" if platform_support.WINDOWS else "HOME"
        self.results_file.write_text("[]", encoding="utf-8")
        with mock.patch.dict("os.environ", {variable: "relative home"}):
            code, output = self.run_main("summary", "--results", str(self.results_file), "--no-probe")
        self.assertEqual(0, code, output)
        self.assertNotIn(f"ERROR: {variable}", output)
        for option in ("--home", "--source"):
            errors = io.StringIO()
            with (
                self.subTest(option=option),
                contextlib.redirect_stderr(errors),
                self.assertRaises(SystemExit) as raised,
            ):
                report.main(["summary", "--results", str(self.results_file), option, str(self.home)])
            self.assertEqual(2, raised.exception.code)
            self.assertIn(f"unrecognized arguments: {option}", errors.getvalue())

    def test_pin_help_says_what_each_option_takes(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(SystemExit):
            report.main(["pin", "--help"])
        flat = " ".join(output.getvalue().split())
        self.assertIn("--program PROGRAM the runtime's command, such as claude", flat)
        self.assertIn("--wanted WANTED the version the workflow installed, or latest", flat)

    def test_pin_compares_versions_as_numbers_never_as_text(self) -> None:
        # Each reported version holds the requested one as text.
        for wanted, reported in (("1.0.9", "1.0.98"), ("2.1.30", "2.1.302 (Claude Code)"), ("1.0", "1.0.0")):
            with self.subTest(wanted=wanted, reported=reported):
                code, output = self.pin(wanted, reported)
                self.assertEqual(1, code, output)
                self.assertIn(f"::error::claude reports '{reported}', not the requested version {wanted}\n", output)

    def test_pin_fails_a_missing_failing_or_versionless_program_and_a_requested_text_that_is_no_version(self) -> None:
        for kwargs, wanted, expected in (
            ({"installed": False}, "2.1.302", "::error::claude is not on PATH\n"),
            ({"code": 3}, "2.1.302", "::error::claude exits 3\n"),
            ({"code": -15}, "2.1.302", "::error::claude exits -15 (status SIGTERM)\n"),
            ({"code": 3_221_225_477}, "2.1.302", "::error::claude exits 3221225477 (status 0xC0000005)\n"),
            ({}, "2.1.302", "::error::claude reports 'Claude Code', not the requested version 2.1.302\n"),
            ({}, "v2.1.302", "::error::claude is asked for v2.1.302, which is not a version\n"),
            ({}, "2.1.302-beta", "::error::claude is asked for 2.1.302-beta, which is not a version\n"),
        ):
            with self.subTest(wanted=wanted, kwargs=kwargs):
                code, output = self.pin(wanted, "Claude Code", **kwargs)
                self.assertEqual(1, code, output)
                self.assertTrue(output.endswith(expected), output)

    # -- bash -----------------------------------------------------------------------------------------------

    def bash(
        self, floor: str, reported: str, *, code: int = 0, found: str | None = "/usr/local/bin/bash"
    ) -> tuple[int, str]:
        """Run `bash` for a Bash the deployer finds at `found` that reports `reported` and exits `code`."""
        with (
            mock.patch.object(platform_support, "find_bash", return_value=found) as find,
            mock.patch.object(report, "_run_version", return_value=(code, reported)) as run,
        ):
            result = self.run_main("bash", "--at-least", floor)
        find.assert_called_once_with()
        if found is not None:
            run.assert_called_once_with([found, "--version"])
        return result

    def test_bash_passes_the_floor_and_newer_and_prints_where_it_found_bash(self) -> None:
        for reported in (
            "GNU bash, version 5.2.0(1)-release (x86_64-pc-linux-gnu)\nCopyright (C) 2022\n",
            "GNU bash, version 5.3.20(1)-release (aarch64-apple-darwin25.6.0)\n",
            "GNU bash, version 10.0.0(1)-release\n",
        ):
            with self.subTest(reported=reported):
                code, output = self.bash("5.2", reported)
                first = reported.splitlines()[0]
                self.assertEqual((0, f"{platform_support.BASH_NAME}: /usr/local/bin/bash: {first}\n"), (code, output))

    def test_bash_fails_macos_own_bash_and_any_older_than_the_floor_compared_as_numbers(self) -> None:
        # As text, 5.10 sorts before 5.2 and 5.9 after 5.10; as numbers neither does.
        self.assertEqual(0, self.bash("5.2", "GNU bash, version 5.10.0(1)-release")[0])
        for floor, reported, found in (
            ("5.2", "GNU bash, version 3.2.57(1)-release (arm64-apple-darwin25)", "3.2.57"),
            ("5.2", "GNU bash, version 5.1.16(1)-release", "5.1.16"),
            ("5.10", "GNU bash, version 5.9.0(1)-release", "5.9.0"),
        ):
            with self.subTest(reported=reported):
                code, output = self.bash(floor, reported)
                self.assertEqual(1, code, output)
                self.assertTrue(
                    output.endswith(
                        f"::error::{platform_support.BASH_NAME} at /usr/local/bin/bash is {found}, older than {floor}\n"
                    ),
                    output,
                )

    def test_bash_fails_no_bash_a_failing_or_versionless_one_and_a_floor_that_is_no_version(self) -> None:
        name = platform_support.BASH_NAME
        for kwargs, floor, reported, expected in (
            ({"found": None}, "5.2", "", f"::error::{platform_support.BASH_MISSING}\n"),
            ({"code": 2}, "5.2", "GNU bash, version 5.3.0", f"::error::{name} at /usr/local/bin/bash exits 2\n"),
            ({"code": -15}, "5.2", "", f"::error::{name} at /usr/local/bin/bash exits -15 (status SIGTERM)\n"),
            (
                {"code": 3_221_225_477},
                "5.2",
                "",
                f"::error::{name} at /usr/local/bin/bash exits 3221225477 (status 0xC0000005)\n",
            ),
            ({}, "5.2", "", f"::error::{name} at /usr/local/bin/bash reports '', which names no version\n"),
            (
                {},
                "v5.2",
                "GNU bash, version 5.3.0",
                f"::error::{name} at /usr/local/bin/bash is held to v5.2, which is not a version\n",
            ),
            (
                {},
                "5",
                "GNU bash, version 5.3.0",
                f"::error::{name} at /usr/local/bin/bash is held to 5, which is not a version\n",
            ),
        ):
            with self.subTest(floor=floor, kwargs=kwargs):
                code, output = self.bash(floor, reported, **kwargs)
                self.assertEqual(1, code, output)
                self.assertTrue(output.endswith(expected), output)

    def test_bash_requires_the_floor_and_its_help_says_what_it_takes(self) -> None:
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors), self.assertRaises(SystemExit) as raised:
            report.main(["bash"])
        self.assertEqual(2, raised.exception.code)
        self.assertIn("the following arguments are required: --at-least", errors.getvalue())
        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(SystemExit):
            report.main(["bash", "--help"])
        flat = " ".join(output.getvalue().split())
        self.assertIn("--at-least AT_LEAST the oldest Bash version the deployment may run on", flat)

    # -- summary --------------------------------------------------------------------------------------------

    def test_the_summary_lists_versions_results_and_notes_and_appends(self) -> None:
        self.summary_file.write_text("# Earlier step\n", encoding="utf-8")
        self.results_file.write_text(
            json.dumps(
                [
                    {
                        "label": "first deploy",
                        "results": [
                            {"runtime": "codex", "status": "PASSED", "detail": "2 adapters found"},
                            {"runtime": "copilot", "status": "SKIPPED", "detail": "not logged in"},
                        ],
                    }
                ]
            ),
            encoding="utf-8",
        )
        versions = [("Python", "3.11.9"), ("Codex CLI", "0.160.0"), ("Copilot CLI", "not installed")]
        text = report.render_summary(
            json.loads(self.results_file.read_text(encoding="utf-8")), versions, ["Codex sandbox set to elevated"]
        )
        runner = {"win32": "Windows", "darwin": "macOS"}.get(sys.platform, "Linux")
        self.assertTrue(text.startswith(f"## Deployability on a fresh {runner} runner\n"), text)
        for expected in (
            "| Python | 3.11.9 |",
            "| Codex CLI | 0.160.0 |",
            "| Copilot CLI | not installed |",
            "first deploy",
            "PASSED",
            "SKIPPED",
            "not logged in",
            "Codex sandbox set to elevated",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, text)
        code, _ = self.run_main(
            "summary",
            "--results",
            str(self.results_file),
            "--summary",
            str(self.summary_file),
            "--note",
            "Codex sandbox set to elevated",
            "--no-probe",
        )
        self.assertEqual(0, code)
        written = self.summary_file.read_text(encoding="utf-8")
        self.assertTrue(written.startswith("# Earlier step\n"))
        self.assertIn("Codex sandbox set to elevated", written)

    def test_a_results_detail_is_one_literal_table_cell(self) -> None:
        # A detail quotes a runtime's own output, which may hold a pipe after a backslash, Markdown, or a line break
        # other than LF; the cell holds it as text, so the row keeps its four cells.
        detail = "<!-- [x](https://example.com) @user \\| a\rb\u2028c"
        passes = [{"label": "first deploy", "results": [{"runtime": "codex", "status": "FAILED", "detail": detail}]}]
        text = report.render_summary(passes, [], [])
        literal = (
            "&lt;&#33;&#45;&#45; &#91;x&#93;&#40;https&#58;&#47;&#47;example&#46;com&#41; &#64;user &#92;&#124; a b c"
        )
        self.assertIn(f"\n| first deploy | codex | FAILED | {literal} |\n", text)

    def test_a_result_with_no_detail_has_an_empty_detail_cell(self) -> None:
        passes = [{"label": "first deploy", "results": [{"runtime": "codex", "status": "PASSED"}]}]
        self.assertIn("\n| first deploy | codex | PASSED |  |\n", report.render_summary(passes, [], []))

    def test_an_empty_summary_file_is_a_usage_error_never_the_step_summary(self) -> None:
        # An empty --summary, as an unset variable passes, is the option given with nothing in it: it must not fall
        # back to the step summary the option was given to replace.
        self.results_file.write_text("[]", encoding="utf-8")
        step_summary = self.results_file.parent / "step-summary.md"
        for arguments in (["--summary", ""], ["--summary="], ["--summary", " "]):
            errors = io.StringIO()
            with (
                self.subTest(arguments=arguments),
                mock.patch.dict("os.environ", {"GITHUB_STEP_SUMMARY": str(step_summary)}),
                contextlib.redirect_stderr(errors),
                self.assertRaises(SystemExit) as raised,
            ):
                report.main(["summary", "--results", str(self.results_file), "--no-probe", *arguments])
            self.assertEqual(2, raised.exception.code)
            self.assertIn("--summary takes a file, not an empty value", errors.getvalue())
            self.assertFalse(step_summary.exists())

    def test_the_summary_appends_to_the_step_summary_when_no_file_is_given(self) -> None:
        self.results_file.write_text("[]", encoding="utf-8")
        step_summary = self.results_file.parent / "step-summary.md"
        with mock.patch.dict("os.environ", {"GITHUB_STEP_SUMMARY": str(step_summary)}):
            code, output = self.run_main("summary", "--results", str(self.results_file), "--no-probe")
        self.assertEqual(0, code, output)
        self.assertEqual(output, step_summary.read_text(encoding="utf-8"))

    def test_the_summary_is_a_no_op_without_a_summary_file(self) -> None:
        self.results_file.write_text("[]", encoding="utf-8")
        code, output = self.run_main("summary", "--results", str(self.results_file), "--no-probe")
        self.assertEqual(0, code)
        self.assertIn("Deployability", output)

    def test_tool_versions_report_a_missing_tool_and_a_failing_version_command(self) -> None:
        def find(name: str) -> str | None:
            return None if name == "copilot" else f"C:/tools/{name}.cmd"

        def run(arguments: list[str]) -> tuple[int, str]:
            return (1, "boom") if "codex" in arguments[0] else (0, f"{Path(arguments[0]).stem} version 9.8.7\n")

        versions = dict(report.tool_versions(find, run, lambda: "/opt/homebrew/opt/bash/bin/bash"))
        self.assertEqual("9.8.7 at `/opt/homebrew/opt/bash/bin/bash`", versions[platform_support.BASH_NAME])
        self.assertEqual("not installed", versions["Copilot CLI"])
        self.assertEqual("version could not be read", versions["Codex CLI"])
        self.assertEqual("9.8.7", versions["Node.js"])
        self.assertEqual("9.8.7", versions["Claude Code"])
        self.assertEqual(
            "not installed", dict(report.tool_versions(find, run, lambda: None))[platform_support.BASH_NAME]
        )
        self.assertEqual(
            "version could not be read at `/bin/bash`",
            dict(report.tool_versions(find, lambda arguments: (1, "boom"), lambda: "/bin/bash"))[
                platform_support.BASH_NAME
            ],
        )


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("no answer within 120 seconds", False),
        ("it refused the skills/list request: bad", False),
        ("cannot start it: [WinError 2] The system cannot find the file specified", False),
        ("Error: not authenticated", True),
        ("please sign in first", True),
        ("401 Unauthorized", True),
        ("run copilot login", True),
    ],
)
def test_only_a_request_to_sign_in_is_a_sign_in_problem(message: str, expected: bool) -> None:
    assert expected is report.sign_in_problem(message)
