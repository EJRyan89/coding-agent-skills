"""The Copilot CLI host a run's reviewer works on: the command it starts, finding Copilot and reading its version, the
paths and reviewer resources it refuses, and the result it promotes. A host's claim is tested in
test_review_pipeline.py."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import file_lock
import review_hosts
from git_client import GitClient, GitError, GitResult
from path_keys import name_key
from process_identity import ProcessStatus
from review_hosts import (
    HOST_CLAIM,
    HostSuperseded,
    ProcessResult,
    copilot_command,
    copilot_settings,
    find_copilot,
    host_state,
    isolated_copilot_environment,
    new_claim,
    parse_copilot_version,
    require_no_added_configuration,
    run_copilot,
)
from review_io import PersistenceError
from review_runtime import SOURCE_SNAPSHOT_MANIFEST, RuntimeContractError
from test_atomic_file import BACK_OFF, hidden_for_a_moment
from test_path_containment import resolving_as_python_312
from test_review_archive import unstatable
from test_review_runtime import CUT_REASON, LONG_OUTPUT

# A review skill run as an entrypoint reviewer keeps its repository paths when prepare materializes it, so its
# reviewer root holds the folders Copilot CLI loads skills and agents from at the top of an added directory.
SKILL_REVIEWER_FILES = {
    ".claude/skills/review/SKILL.md": b"# Review skill\n",
    ".claude/agents/helper.md": b"---\nname: helper\ndescription: a helper the skill names\n---\nHelp.\n",
    ".github/agents/other.agent.md": b"---\nname: other\ndescription: another\n---\nOther.\n",
}


class HostClaimReplacedForAMomentTests(unittest.TestCase):
    """The run's host claim, which dispatch replaces under the host lock while `wait_for_host` reads it without the
    lock, checked and read while Windows hides its name for a moment. Holds on every platform, by injected absences."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.run_directory = Path(temporary.name)

    def state(self) -> str:
        return host_state(self.run_directory, probe=lambda pid: ProcessStatus(False, None), now=0.0).status

    def test_a_claim_hidden_from_its_check_is_read_never_taken_for_no_host(self) -> None:
        new_claim(self.run_directory, generation=0, now=0.0)
        for tries in (1, 5):
            with self.subTest(tries=tries):
                with hidden_for_a_moment(self.run_directory / HOST_CLAIM, tries) as waits:
                    self.assertEqual("starting", self.state())
                self.assertEqual(BACK_OFF[:tries], waits)

    def test_a_claim_hidden_after_its_check_is_read_after_short_waits(self) -> None:
        new_claim(self.run_directory, generation=0, now=0.0)
        with hidden_for_a_moment(self.run_directory / HOST_CLAIM, 2, passing=1) as waits:
            self.assertEqual("starting", self.state())
        self.assertEqual(BACK_OFF[:2], waits)

    def test_a_claim_missing_throughout_is_no_host_once_the_back_off_is_spent(self) -> None:
        # The admitted form: a run no host was dispatched for has no claim.
        with hidden_for_a_moment(self.run_directory / HOST_CLAIM, None) as waits:
            self.assertEqual("none", self.state())
        self.assertEqual(BACK_OFF, waits)


class RuntimeHostTests(unittest.TestCase):
    def test_a_host_lock_the_file_system_refuses_names_the_temporary_directory(self) -> None:
        # Pinned against a literal: a run folder lives under the system temporary directory, which the step names.
        with tempfile.TemporaryDirectory() as temporary:
            run = Path(temporary)
            with (
                mock.patch.object(file_lock, "_lock", side_effect=OSError(errno.ENOTSUP, "No locks available")),
                self.assertRaises(PersistenceError) as raised,
                review_hosts.host_lock(run),
            ):
                self.fail("the refused lock was held")
            self.assertEqual(
                f"Cannot lock {run / 'copilot-host.lock.held'}: No locks available; a review lock needs a folder on a "
                "file system that supports file locks, which some network and synced folders do not; keep the system "
                "temporary directory on a local disk",
                str(raised.exception),
            )

    @staticmethod
    def _promote_fixture_result(staging: Path, result: Path) -> bool:
        """Rename a result in this test's owned temporary fixture."""
        staging.replace(result)
        return True

    @staticmethod
    def _materialized_reviewer(root: Path) -> tuple[Path, Path]:
        materialized = root / "trusted"
        materialized.mkdir()
        entrypoint = materialized / "SKILL.md"
        content = b"# Trusted reviewer\n"
        entrypoint.write_bytes(content)
        rules = materialized / "rules.md"
        rules_content = b"# Trusted rules\n"
        rules.write_bytes(rules_content)
        (materialized / "materialization.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "adapter_id": "fixture",
                    "entrypoint": "SKILL.md",
                    "source_commit": "a" * 40,
                    "source_hashes": {
                        "SKILL.md": hashlib.sha256(content).hexdigest(),
                        "rules.md": hashlib.sha256(rules_content).hexdigest(),
                    },
                }
            ),
            encoding="utf-8",
        )
        return materialized, entrypoint

    @staticmethod
    def _write_request_with_snapshot(root: Path, request: Path) -> Path:
        source = root / "source"
        source.mkdir()
        source_file = source / "Example.cs"
        source_content = b"class Example {}\n"
        source_file.write_bytes(source_content)
        head_sha = "b" * 40
        manifest_path = source / SOURCE_SNAPSHOT_MANIFEST
        manifest_path.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "repository": "example/one",
                    "source_commit": head_sha,
                    "source_hashes": {"Example.cs": hashlib.sha256(source_content).hexdigest()},
                    "excluded_paths": {},
                }
            ),
            encoding="utf-8",
        )
        diff_path = root / "diff.patch"
        diff_path.write_text("diff --git a/Example.cs b/Example.cs\n", encoding="utf-8")
        request.write_text(
            json.dumps(
                {
                    "protocol_version": 1,
                    "mode": "initial",
                    "repository": "example/one",
                    "pull_number": 12,
                    "pull_request": {
                        "title": "Fixture",
                        "url": "https://github.com/example/one/pull/12",
                        "base_ref": "main",
                        "base_sha": "a" * 40,
                        "head_sha": head_sha,
                    },
                    "diff_path": str(diff_path),
                    "source_snapshot": {
                        "root": str(source),
                        "manifest_path": str(manifest_path),
                        "source_commit": head_sha,
                    },
                    "prior_findings": [],
                    "github_comments": [],
                    "coverage": {"unavailable_sources": []},
                }
            ),
            encoding="utf-8",
        )
        return source

    def test_copilot_command_is_noninteractive_and_least_privilege(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            (root / "reviewer").mkdir()
            command = copilot_command(
                "copilot",
                version=(1, 0, 103),
                run_directory=root,
                materialized_root=root / "reviewer",
                result_path=root / "result.json",
            )
            self.assertEqual([f"--add-dir={root}"], [argument for argument in command if "--add-dir" in argument])
            self.assertIn("--no-custom-instructions", command)
            self.assertIn("--no-ask-user", command)
            self.assertIn("--disable-builtin-mcps", command)
            # --disable-builtin-mcps leaves the bundled computer-use server on; Copilot CLI's command reference
            # names --disable-mcp-server computer-use as what turns it off for the run.
            self.assertIn("--disable-mcp-server=computer-use", command)
            self.assertIn("--disallow-temp-dir", command)
            self.assertIn("--deny-tool=shell", command)
            self.assertIn("--deny-tool=url", command)
            self.assertNotIn("--allow-all", command)
            available_tools = command.index("--available-tools")
            self.assertEqual(
                ["view", "grep", "glob", "edit", "create"], command[available_tools + 1 : available_tools + 6]
            )
            self.assertIn(f"--allow-tool=write({(root / 'result.json').as_posix()})", command)

    def test_copilot_command_names_a_root_of_the_wrong_kind_or_one_it_cannot_examine_never_as_missing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            file = root / "file.txt"
            file.write_text("", encoding="utf-8")
            for name, label in (("materialized_root", "materialized root"), ("run_directory", "run directory")):
                arguments: dict[str, Any] = {"run_directory": root, "materialized_root": root, name: file}
                with self.subTest(name), self.assertRaises(RuntimeContractError) as raised:
                    copilot_command("copilot", version=(1, 0, 103), result_path=root / "result.json", **arguments)
                self.assertEqual(f"Copilot {label} {file} is not a folder", str(raised.exception))
                folder = root / name
                folder.mkdir()
                arguments = {"run_directory": root, "materialized_root": root, name: folder}
                with (
                    self.subTest(f"{name} unstatable"),
                    unstatable(folder),
                    self.assertRaises(RuntimeContractError) as raised,
                ):
                    copilot_command("copilot", version=(1, 0, 103), result_path=root / "result.json", **arguments)
                self.assertEqual(
                    f"Copilot {label} {folder} cannot be examined: Permission denied", str(raised.exception)
                )

    def test_copilot_command_refuses_a_relative_root_by_its_rule(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            for name, label in (("materialized_root", "materialized root"), ("run_directory", "run directory")):
                arguments: dict[str, Any] = {"run_directory": root, "materialized_root": root, name: Path("relative")}
                with self.subTest(name), self.assertRaises(RuntimeContractError) as raised:
                    copilot_command("copilot", version=(1, 0, 103), result_path=root / "result.json", **arguments)
                self.assertEqual(f"Copilot {label} must be an existing absolute directory", str(raised.exception))

    def test_copilot_rejects_result_outside_run_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            run_directory = root / "run"
            (run_directory / "reviewer").mkdir(parents=True)
            with self.assertRaisesRegex(RuntimeContractError, "result path must be inside the run directory"):
                copilot_command(
                    "copilot",
                    version=(1, 0, 103),
                    run_directory=run_directory,
                    materialized_root=run_directory / "reviewer",
                    result_path=root / "result.json",
                )

    def test_copilot_rejects_diff_outside_run_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            run_directory = root / "run"
            run_directory.mkdir()
            materialized, _ = self._materialized_reviewer(root)
            request = run_directory / "request.json"
            self._write_request_with_snapshot(run_directory, request)
            external_diff = root / "external.diff"
            external_diff.write_text("diff --git a/a b/a\n", encoding="utf-8")
            payload = json.loads(request.read_text(encoding="utf-8"))
            payload["diff_path"] = str(external_diff)
            request.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeContractError, "diff must be a file inside"):
                run_copilot(
                    run_directory=run_directory,
                    materialized_root=materialized,
                    request_path=request,
                    result_path=run_directory / "result.json",
                    promote=self._promote_fixture_result,
                    diagnostic_path=run_directory / "diagnostic.jsonl",
                    isolation_root=run_directory / "isolation",
                    executable="copilot",
                )

    def test_the_copilot_version_is_its_first_three_numbers(self) -> None:
        self.assertEqual((1, 0, 88), parse_copilot_version("GitHub Copilot CLI 1.2 then 1.0.88.1"))
        for output in ("GitHub Copilot CLI 1.2", "GitHub Copilot CLI unknown"):
            with (
                self.subTest(output=output),
                self.assertRaisesRegex(RuntimeContractError, "^Cannot parse GitHub Copilot CLI version$"),
            ):
                parse_copilot_version(output)

    if sys.platform == "win32":

        def test_copilot_version_parser_and_winget_fallback(self) -> None:
            self.assertEqual((1, 0, 88), parse_copilot_version("GitHub Copilot CLI 1.0.88"))
            with tempfile.TemporaryDirectory() as temporary:
                local_app_data = Path(temporary)
                winget = local_app_data / "Microsoft" / "WinGet" / "Links" / "copilot.exe"
                winget.parent.mkdir(parents=True)
                winget.write_bytes(b"fixture")
                with mock.patch.dict(
                    os.environ, {"LOCALAPPDATA": str(local_app_data), "PATH": str(winget.parent.parent)}
                ):
                    self.assertEqual(str(winget), find_copilot())
                on_path = local_app_data / "on path" / "copilot.exe"
                on_path.parent.mkdir()
                on_path.write_bytes(b"fixture")
                environment = {"LOCALAPPDATA": str(local_app_data), "PATH": str(on_path.parent), "PATHEXT": ".EXE"}
                with mock.patch.dict(os.environ, environment):
                    self.assertEqual(
                        str(on_path.with_suffix(".EXE")), find_copilot(), "the program on PATH comes first"
                    )

    else:

        def test_copilot_version_parser_and_path_lookup(self) -> None:
            self.assertEqual((1, 0, 88), parse_copilot_version("GitHub Copilot CLI 1.0.88"))
            with tempfile.TemporaryDirectory() as temporary:
                local_app_data = Path(temporary)
                winget = local_app_data / "Microsoft" / "WinGet" / "Links" / "copilot"
                winget.parent.mkdir(parents=True)
                winget.write_bytes(b"#!/bin/sh\n")
                winget.chmod(0o755)
                with (
                    mock.patch.dict(
                        os.environ, {"LOCALAPPDATA": str(local_app_data), "PATH": str(winget.parent.parent)}
                    ),
                    self.assertRaisesRegex(RuntimeContractError, "^GitHub Copilot CLI is not available$"),
                ):
                    find_copilot()  # no link folder is searched off Windows
                on_path = local_app_data / "on path" / "copilot"
                on_path.parent.mkdir()
                on_path.write_bytes(b"#!/bin/sh\n")
                on_path.chmod(0o755)
                with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(local_app_data), "PATH": str(on_path.parent)}):
                    self.assertEqual(str(on_path), find_copilot(), "the program on PATH is found")

    def test_copilot_jsonl_is_diagnostic_not_the_result(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            materialized, entrypoint = self._materialized_reviewer(root)
            request = root / "request.json"
            self._write_request_with_snapshot(root, request)
            result_path = root / "result.json"
            staging = root / "copilot-result-1.json"
            diagnostic = root / "diagnostic.jsonl"
            isolation = root / "isolation"
            invocations: list[tuple[list[str], Path, dict[str, str], str]] = []

            def runner(
                arguments: Sequence[str], cwd: Path, environment: Mapping[str, str], stdin: str
            ) -> ProcessResult:
                invocations.append((list(arguments), cwd, dict(environment), stdin))
                if "--version" in arguments:
                    return ProcessResult(0, "GitHub Copilot CLI 1.2.3\n", "")
                self.assertFalse(result_path.exists())
                staging.write_text('{"protocol_version": 1}', encoding="utf-8")
                return ProcessResult(0, '{"type":"assistant.message","text":"done"}\n', "")

            run_copilot(
                run_directory=root,
                materialized_root=materialized,
                request_path=request,
                result_path=result_path,
                staging_path=staging,
                promote=self._promote_fixture_result,
                diagnostic_path=diagnostic,
                isolation_root=isolation,
                runner=runner,
                executable="copilot",
                base_environment={"GH_TOKEN": "test-token"},
            )
            self.assertEqual(2, len(invocations))
            self.assertEqual((["copilot", "--version"], ""), (invocations[0][0], invocations[0][3]))
            self.assertIn("assistant.message", diagnostic.read_text(encoding="utf-8"))
            self.assertEqual({"protocol_version": 1}, json.loads(result_path.read_text(encoding="utf-8")))
            self.assertFalse(staging.exists(), "the staging file is renamed into place, never copied")
            command, cwd, environment, prompt = invocations[-1]
            # Copilot may write only its staging file; the result appears whole, by rename, or not at all.
            self.assertIn(f"--allow-tool=write({staging.as_posix()})", command)
            self.assertNotIn(f"--allow-tool=write({result_path.as_posix()})", command)
            self.assertIn(str(staging), prompt)
            self.assertEqual(isolation / "workspace", cwd)
            self.assertEqual(str(isolation / "home"), environment["HOME"])
            self.assertEqual(str(isolation / "home"), environment["USERPROFILE"])
            self.assertEqual(str(isolation / "copilot-home"), environment["COPILOT_HOME"])
            self.assertEqual("false", environment["COPILOT_AUTO_UPDATE"], "the checked version is the one that runs")
            self.assertEqual("test-token", environment["GH_TOKEN"])
            self.assertIn(f"REVIEWER_ROOT={materialized.resolve()}", prompt)
            self.assertIn(f"Follow REVIEWER_ROOT/{entrypoint.relative_to(materialized).as_posix()}", prompt)
            self.assertEqual([], [argument for argument in command if "REVIEWER_ROOT" in argument])

    def test_copilot_result_is_promoted_only_when_valid_and_allowed(self) -> None:
        for case in ("partial", "refused"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                materialized, _ = self._materialized_reviewer(root)
                request = root / "request.json"
                self._write_request_with_snapshot(root, request)
                result_path = root / "result.json"
                staging = root / "copilot-result-1.json"
                promoted: list[tuple[Path, Path]] = []

                def runner(
                    arguments: Sequence[str],
                    cwd: Path,
                    environment: Mapping[str, str],
                    stdin: str,
                    *,
                    case: str = case,
                    staging: Path = staging,
                ) -> ProcessResult:
                    del cwd, environment, stdin
                    if "--version" in arguments:
                        return ProcessResult(0, "GitHub Copilot CLI 1.2.3\n", "")
                    content = '{"protocol_version": 1, "fin' if case == "partial" else '{"protocol_version": 1}'
                    staging.write_text(content, encoding="utf-8")
                    return ProcessResult(0, "", "")

                def promote(source: Path, target: Path, *, promoted: list[tuple[Path, Path]] = promoted) -> bool:
                    promoted.append((source, target))
                    return False

                error, reason = (
                    (RuntimeContractError, "not valid JSON") if case == "partial" else (HostSuperseded, "set aside")
                )
                with self.assertRaisesRegex(error, reason):
                    run_copilot(
                        run_directory=root,
                        materialized_root=materialized,
                        request_path=request,
                        result_path=result_path,
                        staging_path=staging,
                        promote=promote,
                        diagnostic_path=root / "diagnostic.jsonl",
                        isolation_root=root / "isolation",
                        runner=runner,
                        executable="copilot",
                    )
                self.assertFalse(result_path.exists())
                self.assertTrue(staging.is_file(), "a result never promoted stays in its staging file")
                self.assertEqual([] if case == "partial" else [(staging, result_path)], promoted)

    def test_copilot_rejects_modified_or_extra_reviewer_resources(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            materialized, _ = self._materialized_reviewer(root)
            request = root / "request.json"
            self._write_request_with_snapshot(root, request)
            (materialized / "rules.md").write_text("# Modified rules\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeContractError, "hash does not match"):
                run_copilot(
                    run_directory=root,
                    materialized_root=materialized,
                    request_path=request,
                    result_path=root / "result.json",
                    promote=self._promote_fixture_result,
                    diagnostic_path=root / "diagnostic.jsonl",
                    isolation_root=root / "isolation",
                    executable="copilot",
                )

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            materialized, _ = self._materialized_reviewer(root)
            request = root / "request.json"
            self._write_request_with_snapshot(root, request)
            (materialized / "extra.md").write_text("# Extra\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeContractError, "file set"):
                run_copilot(
                    run_directory=root,
                    materialized_root=materialized,
                    request_path=request,
                    result_path=root / "result.json",
                    promote=self._promote_fixture_result,
                    diagnostic_path=root / "diagnostic.jsonl",
                    isolation_root=root / "isolation",
                    executable="copilot",
                )

    def test_copilot_rejects_old_version_before_review(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            materialized, _ = self._materialized_reviewer(root)
            request = root / "request.json"
            self._write_request_with_snapshot(root, request)

            def runner(
                arguments: Sequence[str], cwd: Path, environment: Mapping[str, str], stdin: str
            ) -> ProcessResult:
                del cwd, environment, stdin
                self.assertIn("--version", arguments)
                return ProcessResult(0, "GitHub Copilot CLI 1.0.87\n", "")

            with self.assertRaisesRegex(RuntimeContractError, "1.0.88 or newer"):
                run_copilot(
                    run_directory=root,
                    materialized_root=materialized,
                    request_path=request,
                    result_path=root / "result.json",
                    promote=self._promote_fixture_result,
                    diagnostic_path=root / "diagnostic.jsonl",
                    isolation_root=root / "isolation",
                    runner=runner,
                    executable="copilot",
                )

    def test_copilot_timeout_is_a_contract_error_with_its_partial_output(self) -> None:
        for timed_out, partial in (("review", b'{"type":"assistant.message"}\n'), ("version", None)):
            with self.subTest(timed_out=timed_out), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                materialized, _ = self._materialized_reviewer(root)
                request = root / "request.json"
                self._write_request_with_snapshot(root, request)
                diagnostic = root / "diagnostic.jsonl"

                def runner(
                    arguments: Sequence[str],
                    cwd: Path,
                    environment: Mapping[str, str],
                    stdin: str,
                    *,
                    timed_out: str = timed_out,
                    partial: bytes | None = partial,
                ) -> ProcessResult:
                    del cwd, environment, stdin
                    if "--version" in arguments and timed_out == "review":
                        return ProcessResult(0, "GitHub Copilot CLI 1.2.3\n", "")
                    raise subprocess.TimeoutExpired(arguments, 1800, output=partial, stderr="still working")

                with self.assertRaisesRegex(
                    RuntimeContractError,
                    f"^GitHub Copilot CLI timed out after 1800s; see {re.escape(str(diagnostic))}$",
                ):
                    run_copilot(
                        run_directory=root,
                        materialized_root=materialized,
                        request_path=request,
                        result_path=root / "result.json",
                        promote=self._promote_fixture_result,
                        diagnostic_path=diagnostic,
                        isolation_root=root / "isolation",
                        runner=runner,
                        executable="copilot",
                    )
                text = diagnostic.read_text(encoding="utf-8")
                if partial:
                    self.assertIn("assistant.message", text)
                self.assertIn("STDERR:\nstill working", text)
                self.assertFalse((root / "result.json").exists())

    def test_copilot_rejects_entrypoint_outside_materialized_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            materialized, _ = self._materialized_reviewer(root)
            metadata_path = materialized / "materialization.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata["entrypoint"] = "../untrusted.md"
            metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
            (root / "untrusted.md").write_text("# Untrusted\n", encoding="utf-8")
            request = root / "request.json"
            self._write_request_with_snapshot(root, request)

            with self.assertRaisesRegex(RuntimeContractError, "entrypoint is unsafe"):
                run_copilot(
                    run_directory=root,
                    materialized_root=materialized,
                    request_path=request,
                    result_path=root / "result.json",
                    promote=self._promote_fixture_result,
                    diagnostic_path=root / "diagnostic.jsonl",
                    isolation_root=root / "isolation",
                    executable="copilot",
                )

    def test_copilot_rejects_modified_entrypoint_and_reused_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            materialized, entrypoint = self._materialized_reviewer(root)
            request = root / "request.json"
            self._write_request_with_snapshot(root, request)
            entrypoint.write_text("# Modified reviewer\n", encoding="utf-8")

            with self.assertRaisesRegex(RuntimeContractError, "hash does not match"):
                run_copilot(
                    run_directory=root,
                    materialized_root=materialized,
                    request_path=request,
                    result_path=root / "result.json",
                    promote=self._promote_fixture_result,
                    diagnostic_path=root / "diagnostic.jsonl",
                    isolation_root=root / "isolation",
                    executable="copilot",
                )

            content = b"# Trusted reviewer\n"
            entrypoint.write_bytes(content)
            isolation = root / "isolation"
            isolation.mkdir()
            (isolation / "ambient-config.json").write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeContractError, "must be empty"):
                run_copilot(
                    run_directory=root,
                    materialized_root=materialized,
                    request_path=request,
                    result_path=root / "result.json",
                    promote=self._promote_fixture_result,
                    diagnostic_path=root / "diagnostic.jsonl",
                    isolation_root=isolation,
                    executable="copilot",
                )


class AddedRootTests(unittest.TestCase):
    """Copilot CLI loads the skills and agents at the top of every directory added with --add-dir as trusted
    configuration, and the project skills and agents from its working directory up to the git root."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def skill_reviewer(self, run: Path) -> Path:
        """A review skill materialized below the run directory at its repository paths, as prepare writes one."""
        reviewer = run / "reviewer"
        for relative, content in SKILL_REVIEWER_FILES.items():
            (reviewer / relative).parent.mkdir(parents=True, exist_ok=True)
            (reviewer / relative).write_bytes(content)
        (reviewer / "materialization.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "adapter_id": "review-skill",
                    "entrypoint": ".claude/skills/review/SKILL.md",
                    "source_commit": "a" * 40,
                    "source_hashes": {
                        relative: hashlib.sha256(content).hexdigest()
                        for relative, content in SKILL_REVIEWER_FILES.items()
                    },
                }
            ),
            encoding="utf-8",
        )
        return reviewer

    def review(self, run: Path, reviewer: Path) -> tuple[list[str], dict[str, Any]]:
        """Run the host with a recording Copilot; return the review command and the isolated home's settings."""
        commands: list[list[str]] = []

        def runner(arguments: Sequence[str], cwd: Path, environment: Mapping[str, str], stdin: str) -> ProcessResult:
            del cwd, environment, stdin
            if "--version" in arguments:
                return ProcessResult(0, "GitHub Copilot CLI 1.0.110\n", "")
            commands.append(list(arguments))
            (run / "copilot-result-1.json").write_text('{"protocol_version": 1}', encoding="utf-8")
            return ProcessResult(0, "", "")

        isolation = run / "copilot-isolation-1"
        run_copilot(
            run_directory=run,
            materialized_root=reviewer,
            request_path=run / "request.json",
            result_path=run / "result.json",
            staging_path=run / "copilot-result-1.json",
            promote=RuntimeHostTests._promote_fixture_result,
            diagnostic_path=run / "copilot-diagnostic-1.jsonl",
            isolation_root=isolation,
            runner=runner,
            executable="copilot",
            base_environment={"GH_TOKEN": "test-token"},
        )
        settings = json.loads((isolation / "copilot-home" / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(1, len(commands), "the review ran once")
        return commands[0], settings

    def test_a_snapshot_manifest_past_the_bound_of_other_run_files_is_reviewed(self) -> None:
        run = self.root / "run"
        run.mkdir()
        reviewer = self.skill_reviewer(run)
        source = RuntimeHostTests._write_request_with_snapshot(run, run / "request.json")
        manifest = source / SOURCE_SNAPSHOT_MANIFEST
        text = manifest.read_text(encoding="utf-8")
        # As the manifest of a large tree holds, within the snapshot's file-count limit.
        manifest.write_text(text + " " * (4 * 1024 * 1024), encoding="utf-8")
        self.review(run, reviewer)
        self.assertEqual({"protocol_version": 1}, json.loads((run / "result.json").read_text(encoding="utf-8")))

    def test_a_review_skill_at_its_repository_paths_is_read_through_the_run_directory_and_never_added(self) -> None:
        run = self.root / "run"
        run.mkdir()
        reviewer = self.skill_reviewer(run)
        RuntimeHostTests._write_request_with_snapshot(run, run / "request.json")
        command, settings = self.review(run, reviewer)
        self.assertEqual([f"--add-dir={run}"], [argument for argument in command if argument.startswith("--add-dir")])
        self.assertEqual([], [argument for argument in command if str(reviewer) in argument])
        self.assertEqual([str(run)], settings["ignoredSkillsLocations"])
        self.assertEqual("disable", settings["permissions"]["disableBypassPermissionsMode"])
        self.assertEqual({"protocol_version": 1}, json.loads((run / "result.json").read_text(encoding="utf-8")))

    @unittest.skipIf(sys.platform == "win32", "a symbolic link needs a privilege on Windows")
    def test_an_added_root_that_is_a_symbolic_link_loop_raises_oserror_on_every_python_version(self) -> None:
        # Python 3.12's strict Path.resolve raised RuntimeError for the loop, past every handler of OSError.
        loop = self.root / "loop"
        loop.symlink_to(loop)
        for version, resolving in (("this Python", contextlib.nullcontext), ("Python 3.12", resolving_as_python_312)):
            with self.subTest(version), resolving(), self.assertRaises(OSError) as raised:
                copilot_settings([loop])
            self.assertEqual(errno.ELOOP, raised.exception.errno)

    def test_the_settings_exclude_each_added_root_as_the_command_spells_it_and_as_it_resolves(self) -> None:
        (self.root / "run" / "source").mkdir(parents=True)
        spelled = self.root / "run" / "source" / ".."
        settings = copilot_settings([spelled, spelled, self.root / "run"])
        self.assertEqual([str(spelled), str(self.root / "run")], settings["ignoredSkillsLocations"])
        self.assertEqual({"permissions": {"disableBypassPermissionsMode": "disable"}}, review_hosts.COPILOT_SETTINGS)
        workspace, _ = isolated_copilot_environment(self.root / "isolation", {}, added_roots=[spelled])
        written = json.loads((self.root / "isolation" / "copilot-home" / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(
            {
                "permissions": {"disableBypassPermissionsMode": "disable"},
                "ignoredSkillsLocations": [str(spelled), str(self.root / "run")],
            },
            written,
        )
        self.assertEqual(self.root / "isolation" / "workspace", workspace)

    def test_a_run_directory_whose_top_holds_a_skill_or_agent_folder_is_refused_before_the_review(self) -> None:
        for name, kind in ((".github", "folder"), (".agents", "folder"), (".claude", "folder"), (".claude", "file")):
            with self.subTest(name=name, kind=kind):
                run = self.root / f"run-{name}-{kind}"
                run.mkdir()
                reviewer = self.skill_reviewer(run)
                RuntimeHostTests._write_request_with_snapshot(run, run / "request.json")
                if kind == "folder":
                    (run / name / "skills" / "planted").mkdir(parents=True)
                else:
                    (run / name).write_text("", encoding="utf-8")
                with self.assertRaises(RuntimeContractError) as raised:
                    self.review(run, reviewer)
                self.assertEqual(
                    f"Copilot run directory {run} holds {name}, whose skills and agents Copilot CLI would load from an "
                    "added directory as trusted configuration",
                    str(raised.exception),
                )
                self.assertFalse((run / "result.json").exists())

    def test_a_folder_named_in_another_case_is_refused_where_the_file_system_folds_case(self) -> None:
        run = self.root / "run"
        (run / ".GitHub" / "agents").mkdir(parents=True)
        folds = name_key(".GitHub", run) == ".github"
        if folds:
            with self.assertRaisesRegex(RuntimeContractError, r"holds \.GitHub, whose skills and agents"):
                require_no_added_configuration(run, "run directory")
        else:
            require_no_added_configuration(run, "run directory")  # Copilot CLI finds no .github folder there

    def test_a_folder_the_file_system_opens_as_a_configuration_folder_is_refused_by_the_folder_s_answer(self) -> None:
        # APFS folds the long s onto s, so this opens as .agents there, while name_key keeps the two apart; NTFS and
        # Linux's file systems keep it apart too, where Copilot CLI finds no .agents folder.
        run = self.root / "run"
        (run / ".agent\u017f" / "skills").mkdir(parents=True)
        if (run / ".agents").exists():
            with self.assertRaises(RuntimeContractError) as raised:
                require_no_added_configuration(run, "run directory")
            self.assertEqual(
                f"Copilot run directory {run} holds .agent\u017f, whose skills and agents Copilot CLI would load from "
                "an added directory as trusted configuration",
                str(raised.exception),
            )
        else:
            require_no_added_configuration(run, "run directory")

    def test_a_run_directory_that_cannot_be_listed_is_refused(self) -> None:
        with (
            mock.patch.object(Path, "iterdir", side_effect=PermissionError(13, "Permission denied")),
            self.assertRaises(RuntimeContractError) as raised,
        ):
            require_no_added_configuration(self.root, "run directory")
        self.assertEqual(
            f"Copilot run directory {self.root} cannot be listed: Permission denied", str(raised.exception)
        )

    def test_a_materialized_root_outside_or_at_the_run_directory_is_refused(self) -> None:
        run = self.root / "run"
        run.mkdir()
        for label, reviewer in (("outside", self.root / "reviewer"), ("at", run)):
            reviewer.mkdir(exist_ok=True)
            with self.subTest(label):
                with self.assertRaises(RuntimeContractError) as raised:
                    copilot_command(
                        "copilot",
                        version=(1, 0, 110),
                        run_directory=run,
                        materialized_root=reviewer,
                        result_path=run / "result.json",
                    )
                self.assertEqual("Copilot materialized root must be inside the run directory", str(raised.exception))

    def test_the_workspace_is_its_own_git_root_whatever_repository_holds_it(self) -> None:
        outer = self.root / "outer"
        GitClient(timeout=60).output(["init", "--quiet", str(outer)])
        workspace, _ = isolated_copilot_environment(outer / "run" / "isolation", {}, added_roots=[])
        top = GitClient(timeout=60).output(["rev-parse", "--show-toplevel"], directory=workspace)
        self.assertEqual(workspace.resolve(), Path(top.strip()).resolve())

    def test_a_workspace_git_cannot_make_a_repository_of_is_refused(self) -> None:
        for label, error, message in (
            ("failed", GitError("git init failed:\nfatal: cannot make it\n", returncode=128), "fatal: cannot make it"),
            ("missing", GitError("git is not installed", kind="prerequisite"), "git is not installed"),
        ):
            client = mock.Mock()
            client.output.side_effect = error
            isolation = self.root / f"isolation-{label}"
            with (
                self.subTest(label),
                mock.patch.object(review_hosts, "GitClient", return_value=client),
                self.assertRaises(RuntimeContractError) as raised,
            ):
                isolated_copilot_environment(isolation, {}, added_roots=[])
            self.assertTrue(
                str(raised.exception).startswith("The Copilot workspace could not be made a git repository: "),
                raised.exception,
            )
            self.assertIn(message, str(raised.exception))
            self.assertNotIn("\n", str(raised.exception), "git's lines are flattened to one")
            client.output.assert_called_once_with(["init", "--quiet"], directory=isolation / "workspace")
            self.assertFalse((isolation / "copilot-home" / "settings.json").exists())

    def test_a_failing_git_init_s_long_stderr_is_its_reason_on_one_line_cut_after_500_characters(self) -> None:
        def failing(command: Sequence[str], timeout: float) -> GitResult:
            del command, timeout
            return GitResult(128, "", LONG_OUTPUT)

        with (
            mock.patch.object(review_hosts, "GitClient", return_value=GitClient(failing)),
            self.assertRaises(RuntimeContractError) as raised,
        ):
            isolated_copilot_environment(self.root / "isolation", {}, added_roots=[])
        self.assertEqual(
            f"The Copilot workspace could not be made a git repository: {CUT_REASON}", str(raised.exception)
        )

    def test_a_failing_git_init_is_named_as_git_names_it(self) -> None:
        def failing(command: Sequence[str], timeout: float) -> GitResult:
            del command, timeout
            return GitResult(128, "", "fatal: cannot\nmake it\n")

        with (
            mock.patch.object(review_hosts, "GitClient", return_value=GitClient(failing)),
            self.assertRaises(RuntimeContractError) as raised,
        ):
            isolated_copilot_environment(self.root / "isolation", {}, added_roots=[])
        self.assertIn("could not be made a git repository: ", str(raised.exception))
        self.assertIn("fatal: cannot make it", str(raised.exception))
