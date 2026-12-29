"""The review runtime contract: requests, snapshots, a prepare's git runner, and reviewer files read from a commit."""

from __future__ import annotations

import contextlib
import gzip
import hashlib
import io
import itertools
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import bounded_process
import file_presence
import github_client
import review_runtime
from executable_locator import located_command
from git_client import GitError, GitResult, GitStream, subprocess_runner
from review_config import is_unreviewed_suffix, verdict_policy
from review_io import atomic_write_json
from review_records import calculate_verdict
from review_runtime import (
    REVIEW_DISPATCHES,
    RUNTIME_CAPABILITIES,
    SOURCE_SNAPSHOT_MANIFEST,
    PrepareGitRunner,
    RuntimeContractError,
    RuntimeContractFieldError,
    build_adapter_request,
    choose_dispatch,
    load_manifest_from_commit,
    materialize_reviewer,
    materialize_source_snapshot,
    negotiate_capabilities,
    resolve_base_commit,
    resolve_reviewer_commit,
    resolve_runtime,
    validate_adapter_manifest,
    verify_checkout_remote,
    verify_source_snapshot,
)
from review_vocabularies import COVERAGE_GAPS, RUNTIMES
from test_review_archive import unstatable
from test_review_records import field_pattern
from test_review_runtime_validation import directory_link

# What a failed command printed at length, over many lines, and the reason it gives: one line, cut after its first
# 500 characters with "..." marking the cut.
LONG_OUTPUT = "error: x\n" * 200
CUT_REASON = ("error: x " * 200)[:500].rstrip() + "..."


class RuntimeContractTests(unittest.TestCase):
    @staticmethod
    def _manifest() -> dict[str, Any]:
        return {
            "schema_version": 1,
            "id": "fixture-review",
            "protocol_version": 1,
            "supports": ["initial", "re-review"],
            "required_capabilities": ["agent-delegation", "read-diff", "write-result"],
            "entrypoint": ".claude/skills/fixture-review/SKILL.md",
            "resources": [".claude/skills/fixture-review/references/rules.md"],
            "agent_profiles": [".claude/agents/fixture-review.md"],
        }

    @staticmethod
    def _git(path: Path, *arguments: str) -> str:
        result = subprocess.run(
            ["git", "-C", str(path), *arguments], capture_output=True, text=True, encoding="utf-8", check=False
        )
        if result.returncode != 0:
            raise AssertionError(result.stderr)
        return result.stdout.strip()

    def _repository(self, root: Path) -> tuple[Path, str, str]:
        checkout = root / "checkout"
        checkout.mkdir()
        self._git(checkout, "init", "-b", "main")
        self._git(checkout, "remote", "add", "origin", "https://github.com/example/one.git")
        manifest_path = checkout / ".review" / "adapter.json"
        manifest_path.parent.mkdir(parents=True)
        manifest_path.write_text(json.dumps(self._manifest()), encoding="utf-8")
        for relative, content in {
            ".claude/skills/fixture-review/SKILL.md": "# Trusted fixture\n",
            ".claude/skills/fixture-review/references/rules.md": "Rules\n",
            ".claude/agents/fixture-review.md": "Agent\n",
        }.items():
            target = checkout / Path(relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content.encode("utf-8"))
        self._git(checkout, "add", ".")
        self._git(
            checkout, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "trusted"
        )
        trusted = self._git(checkout, "rev-parse", "HEAD")
        (checkout / "head.txt").write_text("untrusted change", encoding="utf-8")
        self._git(checkout, "add", "head.txt")
        self._git(
            checkout, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "head"
        )
        head = self._git(checkout, "rev-parse", "HEAD")
        return checkout, trusted, head

    def test_manifest_with_unhashable_supports_is_rejected_not_a_crash(self) -> None:
        manifest = self._manifest()
        manifest["supports"] = [["initial"]]
        with self.assertRaisesRegex(
            RuntimeContractFieldError,
            field_pattern("entrypoint-manifest.supports[0]", 'one of "initial", "re-review"', "an array"),
        ):
            validate_adapter_manifest(manifest)

    def test_manifest_rejects_unsafe_or_duplicate_files(self) -> None:
        manifest = self._manifest()
        manifest["resources"] = ["../outside.md"]
        with self.assertRaisesRegex(RuntimeContractError, "unsafe"):
            validate_adapter_manifest(manifest)
        manifest = self._manifest()
        manifest["resources"] = [manifest["entrypoint"]]
        with self.assertRaisesRegex(RuntimeContractError, "more than once"):
            validate_adapter_manifest(manifest)

    def test_capability_negotiation_fails_closed(self) -> None:
        negotiate_capabilities("claude-code", ["agent-delegation"])
        with self.assertRaisesRegex(RuntimeContractError, "lacks"):
            negotiate_capabilities("copilot-cli", ["agent-delegation"])
        with self.assertRaisesRegex(RuntimeContractError, "Unknown runtime"):
            negotiate_capabilities("unknown", [])

    def test_an_inline_review_offers_only_reading_the_diff_and_writing_the_result(self) -> None:
        # Literal capability names: what an inline reviewer can do is part of the manifest contract.
        self.assertEqual(
            {"read-diff", "write-result"}, negotiate_capabilities("claude-code", ["read-diff"], dispatch="inline")
        )
        self.assertEqual(
            {"read-diff", "write-result"}, negotiate_capabilities("copilot-cli", ["write-result"], dispatch="inline")
        )
        cases = (
            ("claude-code", ["agent-delegation"], "Inline review lacks required capabilities: agent-delegation"),
            ("codex", ["agent-delegation", "read-diff"], "Inline review lacks required capabilities: agent-delegation"),
            # The runtime's own lack is named first, as it is for every other dispatch.
            ("copilot-cli", ["agent-delegation"], "Runtime copilot-cli lacks required capabilities: agent-delegation"),
            ("copilot-cli", ["isolated-added-root"], "Inline review lacks required capabilities: isolated-added-root"),
            # A manifest may require any name, so one holding the separator reads as one.
            ("codex", ["a, b", "c"], 'Runtime codex lacks required capabilities: "a, b", c'),
        )
        for runtime, required, message in cases:
            with self.subTest(runtime=runtime, required=required):
                with self.assertRaises(RuntimeContractError) as caught:
                    negotiate_capabilities(runtime, required, dispatch="inline")
                self.assertEqual(message, str(caught.exception))

    def test_dispatch_is_inline_when_asked_or_when_the_runtime_cannot_delegate(self) -> None:
        cases = (
            ("claude-code", "generic", False, "subagents"),
            ("claude-code", "specialists", False, "subagents"),
            ("claude-code", "entrypoint", False, "subagents"),
            ("codex", "specialists", False, "subagents"),
            ("copilot-cli", "entrypoint", False, "copilot-host"),
            ("copilot-cli", "generic", False, "inline"),
            ("copilot-cli", "specialists", False, "inline"),
            ("claude-code", "generic", True, "inline"),
            ("codex", "entrypoint", True, "inline"),
            ("copilot-cli", "entrypoint", True, "inline"),
        )
        for runtime, kind, inline, dispatch in cases:
            with self.subTest(runtime=runtime, kind=kind, inline=inline):
                self.assertEqual(dispatch, choose_dispatch(runtime, kind, inline=inline))

    def test_every_runtime_a_record_names_states_how_it_works_each_kind_of_reviewer(self) -> None:
        # The record's runtimes are a written-out type, which this holds to the table the policy holds to the catalogue.
        self.assertEqual(list(RUNTIMES), list(REVIEW_DISPATCHES))
        needed = {"subagents": "agent-delegation", "copilot-host": "isolated-added-root", "inline": "write-result"}
        for runtime, dispatches in REVIEW_DISPATCHES.items():
            with self.subTest(runtime=runtime):
                self.assertEqual({"generic", "specialists", "entrypoint"}, set(dispatches))
                for dispatch in dispatches.values():
                    self.assertIn(needed[dispatch], RUNTIME_CAPABILITIES[runtime])

    def test_a_runtime_with_no_stated_dispatch_is_refused_rather_than_reviewed_inline(self) -> None:
        offers: dict[str, set[str]] = {"example-cli": {"read-diff", "write-result"}}
        with mock.patch.dict(RUNTIME_CAPABILITIES, offers):
            cases: tuple[Callable[[], object], ...] = (
                lambda: resolve_runtime("example-cli"),
                lambda: resolve_runtime("auto", "example-cli"),
                lambda: choose_dispatch("example-cli", "generic"),
                lambda: choose_dispatch("example-cli", "generic", inline=True),
            )
            for refused in cases:
                with self.assertRaises(RuntimeContractError) as caught:
                    refused()
                self.assertEqual("Unknown runtime host: example-cli", str(caught.exception))

    def test_runtime_auto_detection_uses_priority_and_the_shared_locator(self) -> None:
        with mock.patch(
            "review_runtime.find_executable",
            side_effect=lambda command: "C:/tools/codex.exe" if command == "codex" else None,
        ) as located:
            self.assertEqual("codex", resolve_runtime("auto"))
        self.assertEqual([mock.call("claude"), mock.call("codex")], located.call_args_list)
        with (
            mock.patch("review_runtime.find_executable", return_value=None),
            self.assertRaisesRegex(RuntimeContractError, "No supported"),
        ):
            resolve_runtime("auto")

    if sys.platform == "win32":

        def test_runtime_auto_detection_finds_a_cli_only_in_wingets_links_folder(self) -> None:
            # A sanitized environment: PATH is one empty folder and the local application data folder a fresh one, so
            # only the fixture's programs answer, as `deploy.py check` finds them.
            with tempfile.TemporaryDirectory(prefix="runtime locator ") as temporary:
                root = Path(temporary)
                on_path = root / "on path"
                links = root / "local app data" / "Microsoft" / "WinGet" / "Links"
                on_path.mkdir()
                links.mkdir(parents=True)
                environment = {
                    "PATH": str(on_path),
                    "PATHEXT": ".COM;.EXE",
                    "LOCALAPPDATA": str(root / "local app data"),
                }
                with mock.patch.dict(os.environ, environment):
                    self.assertRaisesRegex(RuntimeContractError, "No supported", resolve_runtime, "auto")
                    for command, runtime in (("copilot", "copilot-cli"), ("codex", "codex"), ("claude", "claude-code")):
                        with self.subTest(command=command):
                            (links / f"{command}.exe").write_bytes(b"fixture")
                            self.assertEqual(runtime, resolve_runtime("auto"))
                    for program in links.iterdir():
                        program.unlink()
                    (on_path / "codex.exe").write_bytes(b"fixture")
                    self.assertEqual("codex", resolve_runtime("auto"), "a CLI on PATH is found there")

    else:

        def test_runtime_auto_detection_finds_a_cli_on_path_and_none_in_a_links_folder(self) -> None:
            # Off Windows no package manager's link folder is searched, so a CLI only in a WinGet-shaped folder that the
            # local application data variable names is not found, and one on PATH is.
            with tempfile.TemporaryDirectory(prefix="runtime locator ") as temporary:
                root = Path(temporary)
                on_path = root / "on path"
                links = root / "local app data" / "Microsoft" / "WinGet" / "Links"
                on_path.mkdir()
                links.mkdir(parents=True)
                for command in ("copilot", "codex", "claude"):
                    (links / command).write_bytes(b"#!/bin/sh\n")
                    (links / command).chmod(0o755)
                environment = {"PATH": str(on_path), "LOCALAPPDATA": str(root / "local app data")}
                with mock.patch.dict(os.environ, environment):
                    self.assertRaisesRegex(RuntimeContractError, "No supported", resolve_runtime, "auto")
                    (on_path / "codex").write_bytes(b"#!/bin/sh\n")
                    (on_path / "codex").chmod(0o755)
                    self.assertEqual("codex", resolve_runtime("auto"), "a CLI on PATH is found there")

    def test_runtime_auto_prefers_the_stated_host_over_path(self) -> None:
        # A Codex session on a machine that also has claude installed must not resolve to claude-code.
        with mock.patch("review_runtime.find_executable", return_value="C:/tools/claude.exe") as which:
            self.assertEqual("codex", resolve_runtime("auto", "codex"))
            self.assertEqual("copilot-cli", resolve_runtime("auto", "copilot-cli"))
            which.assert_not_called()
            self.assertEqual("claude-code", resolve_runtime("auto", None), "no host keeps the PATH search")
        with self.assertRaisesRegex(RuntimeContractError, "Unknown runtime host"):
            resolve_runtime("auto", "cursor")

    def test_configured_runtime_overrides_the_stated_host(self) -> None:
        with mock.patch("review_runtime.find_executable", return_value=None):
            self.assertEqual("copilot-cli", resolve_runtime("copilot-cli", "claude-code"))
            self.assertEqual("codex", resolve_runtime("codex", None))

    def test_a_tree_entry_whose_size_is_no_whole_number_is_an_unexpected_entry(self) -> None:
        # str.isdigit takes a superscript two, which int() refuses, and an Arabic-Indic one, which int() reads; the size
        # must be ASCII digits.
        for size in ("\u00b2", "\u0661", "-1"):
            listing = f"100644 blob {'a' * 40} {size}\tapp/a.py\0"

            def runner(arguments: Sequence[str], timeout: float, listing: str = listing) -> GitResult:
                if "ls-tree" in arguments:
                    return GitResult(0, listing, "")
                raise AssertionError(f"Unexpected command: {arguments}")

            with self.subTest(size=size), tempfile.TemporaryDirectory() as temporary:
                with self.assertRaises(RuntimeContractError) as raised:
                    review_runtime.measure_source_snapshot(
                        Path(temporary) / "checkout", "b" * 40, destination=Path(temporary) / "measured", runner=runner
                    )
                self.assertEqual(f"git ls-tree printed an unexpected entry: {listing[:-1]!r}", str(raised.exception))

    def test_a_tree_entry_of_another_kind_or_object_id_is_an_unexpected_entry(self) -> None:
        for listing in (f"100644 tree {'a' * 40} 2\tapp/a.py\0", f"100644 blob {'g' * 40} 2\tapp/a.py\0"):

            def runner(arguments: Sequence[str], timeout: float, listing: str = listing) -> GitResult:
                if "ls-tree" in arguments:
                    return GitResult(0, listing, "")
                raise AssertionError(f"Unexpected command: {arguments}")

            with self.subTest(listing=listing), tempfile.TemporaryDirectory() as temporary:
                with self.assertRaises(RuntimeContractError) as raised:
                    review_runtime.measure_source_snapshot(
                        Path(temporary) / "checkout", "b" * 40, destination=Path(temporary) / "measured", runner=runner
                    )
                self.assertEqual(f"git ls-tree printed an unexpected entry: {listing[:-1]!r}", str(raised.exception))

    def test_git_symlink_entries_are_rejected_before_materialization(self) -> None:
        manifest = self._manifest()

        def runner(arguments: Sequence[str], timeout: float) -> GitResult:
            if "ls-tree" in arguments:
                # ls-tree -z ends each entry with NUL, as git writes it.
                return GitResult(0, f"120000 blob {'a' * 40}\t{manifest['entrypoint']}\0", "")
            raise AssertionError(f"Unexpected command: {arguments}")

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "materialized"
            with self.assertRaisesRegex(RuntimeContractError, "not a regular file"):
                materialize_reviewer(Path(temporary) / "checkout", "b" * 40, manifest, destination, runner=runner)
            self.assertFalse(destination.exists())

    def test_reviewer_is_loaded_from_trusted_commit_not_head(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkout, trusted, head = self._repository(root)
            verify_checkout_remote(checkout, "example/one")
            self._git(checkout, "update-ref", "refs/heads/trusted", trusted)
            self.assertEqual(trusted, resolve_reviewer_commit(checkout, "refs/heads/trusted", head_sha=head))
            self.assertEqual(trusted, resolve_base_commit(checkout, trusted.upper(), head_sha=head))
            manifest = load_manifest_from_commit(checkout, trusted, ".review/adapter.json")
            destination = root / "materialized"
            hashes = materialize_reviewer(checkout, trusted, manifest, destination)
            self.assertEqual(3, len(hashes))
            self.assertEqual("# Trusted fixture\n", (destination / manifest["entrypoint"]).read_text(encoding="utf-8"))
            self.assertEqual(
                trusted, json.loads((destination / "materialization.json").read_text(encoding="utf-8"))["source_commit"]
            )
            self.assertEqual(
                manifest["entrypoint"],
                json.loads((destination / "materialization.json").read_text(encoding="utf-8"))["entrypoint"],
            )

    def test_declared_files_a_case_insensitive_file_system_merges_are_refused_naming_both(self) -> None:
        skill = ".claude/skills/fixture-review"
        for title, other, named in (
            (
                "a file",
                f"{skill}/references/RULES.md",
                (f"{skill}/references/rules.md", f"{skill}/references/RULES.md"),
            ),
            ("a folder", f"{skill}/REFERENCES/other.md", (f"{skill}/references/", f"{skill}/REFERENCES/")),
            ("a folder and a file", f"{skill}/References", (f"{skill}/references/", f"{skill}/References")),
            (
                "a normalization form",
                f"{skill}/r\u00e9sum\u00e9.md",
                (f"{skill}/re\u0301sume\u0301.md", f"{skill}/r\u00e9sum\u00e9.md"),
            ),
        ):
            with self.subTest(title), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                checkout, _, _ = self._repository(root)
                manifest = self._manifest()
                if title == "a normalization form":
                    manifest["resources"].append(named[0])
                added = [*manifest["resources"][1:], other]
                manifest["resources"].append(other)
                # Added by blob, since the checkout's file system may hold only one of the two names.
                blob = self._git_bytes(checkout, "hash-object", "-w", "--stdin", data=b"Other rules\n").decode().strip()
                for path in added:
                    self._git(checkout, "update-index", "--add", "--cacheinfo", f"100644,{blob},{path}")
                self._git(
                    checkout, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "x"
                )
                commit = self._git(checkout, "rev-parse", "HEAD")
                destination = root / "materialized"
                with self.assertRaises(RuntimeContractError) as refused:
                    materialize_reviewer(checkout, commit, manifest, destination)
                self.assertEqual(
                    f"The reviewer declares {json.dumps(named[0])} and {json.dumps(named[1])}, which a file system "
                    "that ignores case or Unicode form holds as one; spell them one way, or rename one",
                    str(refused.exception),
                )
                self.assertFalse(destination.exists(), "nothing is written before the refusal")

    def test_trusted_files_are_materialized_as_their_exact_committed_bytes(self) -> None:
        crlf, latin1 = b"line one\r\nline two\r\n", b"caf\xe9\n"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkout, trusted, _ = self._repository(root)
            manifest = self._manifest()
            for relative, content in ((manifest["entrypoint"], crlf), (manifest["resources"][0], latin1)):
                (checkout / relative).write_bytes(content)
            # Not autocrlf: the blob must hold the CRLF itself, whatever the machine's Git configuration says.
            self._git(
                checkout, "-c", "core.autocrlf=false", "add", "--", manifest["entrypoint"], manifest["resources"][0]
            )
            self._git(
                checkout, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "bytes"
            )
            commit = self._git(checkout, "rev-parse", "HEAD")
            self.assertEqual(
                crlf,
                review_runtime._read_git_file(checkout, commit, manifest["entrypoint"], subprocess_runner),
            )
            self.assertEqual(
                latin1,
                review_runtime._read_git_file(checkout, commit, manifest["resources"][0], subprocess_runner),
            )
            destination = root / "materialized"
            hashes = materialize_reviewer(checkout, commit, manifest, destination)
            self.assertEqual(crlf, (destination / manifest["entrypoint"]).read_bytes())
            self.assertEqual(latin1, (destination / manifest["resources"][0]).read_bytes())
            expected = {
                manifest["entrypoint"]: hashlib.sha256(b"line one\r\nline two\r\n").hexdigest(),
                manifest["resources"][0]: hashlib.sha256(b"caf\xe9\n").hexdigest(),
                manifest["agent_profiles"][0]: hashlib.sha256(b"Agent\n").hexdigest(),
            }
            self.assertEqual(expected, hashes)
            self.assertEqual(
                expected,
                json.loads((destination / "materialization.json").read_text(encoding="utf-8"))["source_hashes"],
            )
            self.assertNotEqual(trusted, commit)

    def test_the_git_runner_decodes_in_the_caller_and_keeps_every_byte(self) -> None:
        # Decoding in subprocess.run happens in a reader thread on Windows, where a bad byte leaves stdout None, and
        # in the caller on POSIX. The shared git runner takes bytes from the bounded layer and decodes them itself,
        # which gives both platforms the same, lossless path.
        finished = bounded_process.Finished(0, b"caf\xe9\r\nok\r\n", b"fatal: caf\xe9\n")
        with mock.patch("git_client.run_bounded", return_value=finished) as run:
            result = subprocess_runner(["git", "show", "HEAD:latin1.md"], 60)
        git = located_command(["git"])[0]
        self.assertEqual(([git, "show", "HEAD:latin1.md"], 60), run.call_args.args)
        self.assertEqual(b"caf\xe9\r\nok\r\n", result.stdout.encode("utf-8", "surrogateescape"))
        self.assertEqual("fatal: caf�\n", result.stderr)
        self.assertEqual(0, result.returncode)

    def test_a_git_failure_never_carries_an_undecodable_byte_into_its_message(self) -> None:
        def runner(arguments: Sequence[str], timeout: float) -> GitResult:
            return GitResult(128, "caf\udce9", "")

        with self.assertRaises(RuntimeContractError) as raised:
            review_runtime._run_git(Path("checkout"), runner, "rev-parse", "HEAD")
        self.assertEqual("caf�", str(raised.exception))

    def test_a_git_failure_s_long_output_is_its_reason_on_one_line_cut_after_500_characters(self) -> None:
        for name, result in (
            ("stderr", GitResult(128, "", LONG_OUTPUT)),
            ("a long first line of stdout", GitResult(128, LONG_OUTPUT.replace("\n", " "), "")),
        ):
            with self.subTest(name), self.assertRaises(RuntimeContractError) as raised:
                review_runtime._run_git(Path("checkout"), mock.Mock(return_value=result), "rev-parse", "HEAD")
            self.assertEqual(CUT_REASON, str(raised.exception))
        self.assertEqual(CUT_REASON, review_runtime.git_reason(["fetch"], GitResult(128, "", LONG_OUTPUT)))

    def test_source_snapshot_uses_exact_head_and_excludes_agent_instructions(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkout, _, head = self._repository(root)
            (checkout / "CLAUDE.md").write_text("Untrusted instructions\n", encoding="utf-8")
            (checkout / "AGENTS.override.md").write_text("Untrusted override\n", encoding="utf-8")
            (checkout / "src").mkdir()
            (checkout / "src" / "Example.cs").write_text("class Example {}\n", encoding="utf-8")
            (checkout / "src" / "AGENTS.override.md").write_text("Nested override\n", encoding="utf-8")
            (checkout / "src" / "CLAUDE.local.md").write_text("Nested local instructions\n", encoding="utf-8")
            self._git(checkout, "add", ".")
            self._git(
                checkout,
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.invalid",
                "commit",
                "-m",
                "source",
            )
            head = self._git(checkout, "rev-parse", "HEAD")
            destination = root / "snapshot"
            metadata = materialize_source_snapshot(checkout, "example/one", head, destination)
            self.assertTrue((destination / "src" / "Example.cs").is_file())
            self.assertFalse((destination / "CLAUDE.md").exists())
            self.assertFalse((destination / ".claude").exists())
            self.assertEqual("agent-instruction", metadata["excluded_paths"]["CLAUDE.md"])
            for instruction_file in ("AGENTS.override.md", "src/AGENTS.override.md", "src/CLAUDE.local.md"):
                self.assertFalse((destination / instruction_file).exists())
                self.assertEqual("agent-instruction", metadata["excluded_paths"][instruction_file])
            self.assertIn(".claude/skills/fixture-review/SKILL.md", metadata["excluded_paths"])
            verify_source_snapshot(destination, expected_repository="example/one", expected_commit=head)
            (destination / "src" / "Example.cs").write_text("tampered\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeContractError, "hash mismatch"):
                verify_source_snapshot(destination, expected_repository="example/one", expected_commit=head)
            # The structural check skips content but still holds the file set to the manifest.
            arguments: dict[str, Any] = {
                "expected_repository": "example/one",
                "expected_commit": head,
                "contents": False,
            }
            verify_source_snapshot(destination, **arguments)
            (destination / "src" / "Extra.cs").write_text("class Extra {}\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeContractError, r"extra=\['src/Extra.cs'\]"):
                verify_source_snapshot(destination, **arguments)
            (destination / "src" / "Extra.cs").unlink()
            (destination / "src" / "Example.cs").unlink()
            for contents in (False, True):
                with self.assertRaisesRegex(RuntimeContractError, "file is missing: src/Example.cs"):
                    verify_source_snapshot(destination, **{**arguments, "contents": contents})

    def test_source_snapshot_writes_more_files_than_its_write_queue_holds(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkout = root / "checkout"
            checkout.mkdir()
            self._git(checkout, "init", "-b", "main")
            self._git(checkout, "remote", "add", "origin", "https://github.com/example/one.git")
            # More files than SNAPSHOT_WRITE_WORKERS * 4 writes in flight, across several directories.
            count = review_runtime.SNAPSHOT_WRITE_WORKERS * 4 * 3 + 1
            for index in range(count):
                target = checkout / f"dir{index % 7}" / f"file{index}.txt"
                target.parent.mkdir(exist_ok=True)
                target.write_text(f"content {index}\n" * (index + 1), encoding="utf-8")
            self._git(checkout, "add", ".")
            self._git(
                checkout,
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.invalid",
                "commit",
                "-m",
                "many files",
            )
            head = self._git(checkout, "rev-parse", "HEAD")
            destination = root / "snapshot"
            metadata = materialize_source_snapshot(checkout, "example/one", head, destination)
            self.assertEqual(count, len(metadata["source_hashes"]))
            # The full content check re-reads every written file against the hashes computed before writing.
            verify_source_snapshot(destination, expected_repository="example/one", expected_commit=head)

    def _plumbing_repository(self, root: Path, entries: dict[bytes, tuple[str, bytes]]) -> tuple[Path, str]:
        """A checkout whose head commit holds `entries`, each raw path -> (mode, content), written with git plumbing,
        so a path need not be one Windows can create and no attribute, filter, or line-ending setting touches a byte.
        A gitlink's content is the commit it names."""
        checkout = root / "checkout"
        checkout.mkdir()
        self._git(checkout, "init", "-b", "main")
        self._git(checkout, "remote", "add", "origin", "https://github.com/example/one.git")
        records = b""
        for path, (mode, content) in entries.items():
            if mode == "160000":
                object_id = content
            else:
                object_id = self._git_bytes(checkout, "hash-object", "-w", "--stdin", data=content).strip()
            records += mode.encode("ascii") + b" " + object_id + b"\t" + path + b"\0"
        self._git_bytes(checkout, "update-index", "-z", "--index-info", data=records)
        tree = self._git(checkout, "write-tree")
        identity = ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid")
        head = self._git(checkout, *identity, "commit-tree", tree, "-m", "fixture")
        self._git(checkout, "update-ref", "refs/heads/main", head)
        return checkout, head

    @staticmethod
    def _git_bytes(path: Path, *arguments: str, data: bytes = b"") -> bytes:
        result = subprocess.run(["git", "-C", str(path), *arguments], input=data, capture_output=True, check=False)
        if result.returncode != 0:
            raise AssertionError(result.stderr.decode("utf-8", "replace"))
        return result.stdout

    @staticmethod
    def _archived(archive: tarfile.TarFile, name: str) -> bytes:
        member = archive.extractfile(name)
        if member is None:
            raise AssertionError(f"{name} is not a file in the archive")
        return member.read()

    def test_source_snapshot_holds_the_exact_blobs_whatever_attributes_and_configuration_say(self) -> None:
        files = {
            b".gitattributes": (
                b"hidden.py export-ignore\nstamp.py export-subst\nupper.txt filter=upper\n*.txt text eol=crlf\n"
            ),
            b"hidden.py": b"print('hidden')\n",
            b"stamp.py": b"VERSION = '$Format:%H$'\n",
            b"upper.txt": b"lower case\n",
            b"lines.txt": b"one\ntwo\n",
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            checkout, head = self._plumbing_repository(
                root, {path: ("100644", content) for path, content in files.items()}
            )
            self._git(checkout, "config", "core.autocrlf", "true")
            self._git(checkout, "config", "filter.upper.smudge", "tr a-z A-Z")
            # `git archive`, which the snapshot was once extracted from, drops or rewrites every file but one here.
            with tarfile.open(fileobj=io.BytesIO(self._git_bytes(checkout, "archive", "--format=tar", head))) as tar:
                self.assertNotIn("hidden.py", tar.getnames())
                self.assertEqual(f"VERSION = '{head}'\r\n".encode("ascii"), self._archived(tar, "stamp.py"))
                self.assertEqual(b"LOWER CASE\r\n", self._archived(tar, "upper.txt"))
                self.assertEqual(b"one\r\ntwo\r\n", self._archived(tar, "lines.txt"))
            snapshot = root / "snapshot"
            metadata = materialize_source_snapshot(checkout, "example/one", head, snapshot, changed_paths=["hidden.py"])
            for path, content in files.items():
                name = path.decode("ascii")
                self.assertEqual(content, (snapshot / name).read_bytes(), name)
                self.assertEqual(hashlib.sha256(content).hexdigest(), metadata["source_hashes"][name], name)
            self.assertEqual({}, metadata["excluded_paths"])
            verify_source_snapshot(snapshot, expected_repository="example/one", expected_commit=head)
            diff = root / "diff.patch"
            diff.write_text(
                "diff --git a/hidden.py b/hidden.py\nnew file mode 100644\nindex 0000000..1111111\n"
                "--- /dev/null\n+++ b/hidden.py\n@@ -0,0 +1 @@\n+print('hidden')\n",
                encoding="utf-8",
            )
            self.assertEqual(
                [], review_runtime.review_coverage(diff, metadata)["unavailable_sources"], "reviewers have its source"
            )

    def test_a_file_named_by_whitespace_alone_is_held_and_verified(self) -> None:
        # Git names a file by a no-break space alone, which no unsafe-path rule refuses, so the snapshot holds it.
        name = "\N{NO-BREAK SPACE}"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            checkout, head = self._plumbing_repository(
                root, {name.encode("utf-8"): ("100644", b"blank\n"), b"src/ok.py": ("100644", b"ok\n")}
            )
            snapshot = root / "snapshot"
            metadata = materialize_source_snapshot(checkout, "example/one", head, snapshot, changed_paths=[name])
            self.assertEqual({name, "src/ok.py"}, set(metadata["source_hashes"]))
            self.assertEqual({}, metadata["excluded_paths"])
            self.assertEqual("blank\n", (snapshot / name).read_text(encoding="utf-8"))
            verify_source_snapshot(snapshot, expected_repository="example/one", expected_commit=head)

    def test_an_extracted_document_is_keyed_by_a_repository_path_a_blank_one_included(self) -> None:
        blank = "\N{NO-BREAK SPACE}"
        digest = "a" * 64
        review_runtime._validate_extracted({blank: "docx"}, {blank: digest}, set())
        review_runtime._validate_extracted(
            {blank: "pdf"}, {f"{review_runtime.HELD_TEXT_FOLDER}/{blank}.txt": digest}, set()
        )
        key = f"a key of {review_runtime.SOURCE_SNAPSHOT_MANIFEST}.{review_runtime.SNAPSHOT_EXTRACTED}"
        with self.assertRaisesRegex(
            review_runtime.RuntimeContractFieldError, f"^{re.escape(key)} must be a non-empty string, found an empty"
        ):
            review_runtime._validate_extracted({"": "docx"}, {"": digest}, set())

    def test_an_undecodable_name_is_an_unsafe_path_and_a_coverage_gap_only_where_changed(self) -> None:
        # Two bytes that open a UTF-8 sequence and never finish it: one U+FFFD each, as diff.patch shows them.
        name = "src/bad\ufffd\ufffd.py"
        self.assertEqual(
            name, github_client.replace_undecodable(b"src/bad\xe2\x82.py".decode("utf-8", "surrogateescape"))[0]
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            checkout, head = self._plumbing_repository(
                root, {b"src/ok.py": ("100644", b"ok\n"), b"src/bad\xe2\x82.py": ("100644", b"bad\n")}
            )
            snapshot = root / "snapshot"
            metadata = materialize_source_snapshot(checkout, "example/one", head, snapshot, changed_paths=[name])
            self.assertEqual(["src/ok.py"], list(metadata["source_hashes"]))
            self.assertEqual({name: "unsafe-path"}, metadata["excluded_paths"])
            self.assertEqual(["ok.py"], [path.name for path in (snapshot / "src").iterdir()])
            verify_source_snapshot(snapshot, expected_repository="example/one", expected_commit=head)
            # validate-reviewer measures with the same rules, so it reports the exclusion rather than failing.
            measured = review_runtime.measure_source_snapshot(
                checkout, head, destination=snapshot, changed_paths=[name]
            )
            self.assertEqual((1, 3, {"unsafe-path": 1}), (measured.files, measured.bytes, measured.excluded))
            diff = root / "diff.patch"
            for changed, unavailable, verdict in ((name, [name], "INCOMPLETE"), ("src/ok.py", [], "APPROVED")):
                diff.write_text(
                    f"diff --git a/{changed} b/{changed}\nindex 1111111..2222222 100644\n"
                    f"--- a/{changed}\n+++ b/{changed}\n@@ -1 +1 @@\n-old\n+new\n",
                    encoding="utf-8",
                )
                self.assertEqual(
                    unavailable, review_runtime.review_coverage(diff, metadata)["unavailable_sources"], changed
                )
                self.assertEqual(verdict, calculate_verdict([], verdict_policy({}), unavailable), changed)
            # git quotes the name with octal escapes, which the diff parser decodes with one U+FFFD for the whole
            # truncated sequence, not one per byte; the two forms still match.
            octal = "".join(f"{chr(92)}{byte:o}" for byte in bytes([0xE2, 0x82]))
            quoted = f"src/bad{octal}.py"
            diff.write_text(
                f'diff --git "a/{quoted}" "b/{quoted}"\nindex 1111111..2222222 100644\n'
                f'--- "a/{quoted}"\n+++ "b/{quoted}"\n@@ -1 +1 @@\n-old\n+new\n',
                encoding="utf-8",
            )
            unavailable = review_runtime.review_coverage(diff, metadata)["unavailable_sources"]
            self.assertEqual([f"src/bad{chr(0xFFFD)}.py"], unavailable)
            self.assertEqual("INCOMPLETE", calculate_verdict([], verdict_policy({}), unavailable))

    def test_source_snapshot_excludes_links_and_writes_nothing_for_a_submodule(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            checkout, head = self._plumbing_repository(
                root,
                {
                    b"src/A.cs": ("100644", b"class A {}\n"),
                    b"tools/run.sh": ("100755", b"echo run\n"),
                    b"tools/cache": ("120000", b"/home/you/.cache/tool"),
                    b"vendor/lib": ("160000", b"d" * 40),
                },
            )
            destination = root / "snapshot"
            metadata = materialize_source_snapshot(checkout, "example/one", head, destination)
            self.assertEqual({"tools/cache": "symbolic-link"}, metadata["excluded_paths"])
            self.assertEqual(["src/A.cs", "tools/run.sh"], sorted(metadata["source_hashes"]))
            self.assertEqual(
                sorted([SOURCE_SNAPSHOT_MANIFEST, "src/A.cs", "tools/run.sh"]),
                sorted(path.relative_to(destination).as_posix() for path in destination.rglob("*") if path.is_file()),
            )
            self.assertFalse((destination / "tools" / "cache").exists(), "nothing is written for a link")
            self.assertFalse((destination / "vendor").exists(), "a submodule has no blob, so nothing is written")
            verify_source_snapshot(destination, expected_repository="example/one", expected_commit=head)
            # Deliberate, like agent-instruction: reviewed from the diff, never a coverage gap.
            diff = root / "diff.patch"
            diff.write_text(
                "diff --git a/tools/cache b/tools/cache\nnew file mode 120000\nindex 0000000..1111111\n"
                "--- /dev/null\n+++ b/tools/cache\n@@ -0,0 +1 @@\n+/home/you/.cache/tool\n"
                "\\ No newline at end of file\n",
                encoding="utf-8",
            )
            self.assertEqual([], review_runtime.review_coverage(diff, metadata)["unavailable_sources"])
        self.assertEqual(
            {
                "agent-instruction",
                "binary",
                "configured",
                "file-size-limit",
                "name-collision",
                "unsafe-path",
                "symbolic-link",
                "non-regular",
                "unextractable",
            },
            review_runtime.SNAPSHOT_EXCLUSION_REASONS,
        )
        self.assertEqual(
            {"agent-instruction", "symbolic-link", "non-regular"},
            review_runtime.SNAPSHOT_EXCLUSION_REASONS - COVERAGE_GAPS.keys(),
            "only a deliberate exclusion is no gap",
        )

    def test_a_changed_binary_of_a_type_the_review_does_not_read_is_unreviewed_and_any_other_binary_a_gap(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            entries = {
                b"src/app.py": ("100644", b"print('app')\n"),
                b"dist/Setup.MSI": ("100644", b"MSI\0installer"),
                b"assets/logo.png": ("100644", b"\x89PNG\r\n\x1a\n\0image"),
                b"data/blob.bin": ("100644", b"BIN\0data"),
                b"docs/notes.zip": ("100644", b"A text placeholder named like an archive.\n"),
                b"assets/old.png": ("100644", b"PNG\0unchanged"),
            }
            checkout, head = self._plumbing_repository(root, entries)
            changed = ["src/app.py", "dist/Setup.MSI", "assets/logo.png", "data/blob.bin", "docs/notes.zip"]
            metadata = materialize_source_snapshot(
                checkout, "example/one", head, root / "snapshot", changed_paths=changed
            )
            binary = ["assets/logo.png", "assets/old.png", "data/blob.bin", "dist/Setup.MSI"]
            self.assertEqual(dict.fromkeys(binary, "binary"), metadata["excluded_paths"])
            self.assertIn("docs/notes.zip", metadata["source_hashes"], "a text file is reviewed whatever its name")
            diff = root / "diff.patch"
            diff.write_text(
                "".join(
                    f"diff --git a/{path} b/{path}\nindex 1111111..2222222 100644\n"
                    + (
                        f"Binary files a/{path} and b/{path} differ\n"
                        if path in binary
                        else f"--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-old\n+new\n"
                    )
                    for path in changed
                ),
                encoding="utf-8",
            )
            # The shipped list names the installer and the image, matched ignoring case, and nothing names the
            # unchanged image, which no review is missing.
            coverage = review_runtime.review_coverage(diff, metadata)
            self.assertEqual(
                {
                    "unavailable_sources": ["data/blob.bin"],
                    "unavailable_reasons": {"data/blob.bin": "binary"},
                    "unreviewed_files": {"assets/logo.png": ".png", "dist/Setup.MSI": ".msi"},
                },
                coverage,
            )
            self.assertEqual("INCOMPLETE", calculate_verdict([], verdict_policy({}), coverage["unavailable_sources"]))
            # The repository's own suffix makes the last binary unreviewed too, and the review ends on its findings.
            coverage = review_runtime.review_coverage(diff, metadata, [".bin", ".dat"])
            self.assertEqual([], coverage["unavailable_sources"])
            self.assertEqual(
                {"assets/logo.png": ".png", "data/blob.bin": ".bin", "dist/Setup.MSI": ".msi"},
                coverage["unreviewed_files"],
            )
            self.assertEqual("APPROVED", calculate_verdict([], verdict_policy({}), coverage["unavailable_sources"]))
            self.assertEqual([], review_runtime.review_coverage(diff, metadata, [".bin"])["unavailable_sources"])

    def test_a_gap_reason_of_a_name_merged_with_a_binary_one_keeps_it_a_gap(self) -> None:
        # Two undecodable spellings of one name read as one; the gap one of them has is never hidden by the other.
        one, two = "dist/bad�.zip", "dist/bad��.zip"
        with tempfile.TemporaryDirectory() as temporary:
            diff = Path(temporary) / "diff.patch"
            diff.write_text(f"diff --git a/{one} b/{one}\nBinary files a/{one} and b/{one} differ\n", encoding="utf-8")
            for excluded in ({one: "binary", two: "file-size-limit"}, {one: "file-size-limit", two: "binary"}):
                with self.subTest(excluded=excluded):
                    coverage = review_runtime.review_coverage(diff, {"excluded_paths": excluded})
                    self.assertEqual(
                        {
                            "unavailable_sources": [one],
                            "unavailable_reasons": {one: "file-size-limit"},
                            "unreviewed_files": {},
                        },
                        coverage,
                    )

    def test_the_shipped_unreviewed_suffixes_and_how_a_name_matches_one(self) -> None:
        self.assertEqual(
            {
                *(".7z", ".bz2", ".cab", ".gz", ".jar", ".rar", ".tar", ".tgz", ".xz", ".zip", ".zst"),
                *(".apk", ".appx", ".deb", ".dmg", ".msi", ".msix", ".msp", ".nupkg", ".pkg", ".rpm", ".snupkg"),
                *(".vsix", ".whl"),
                *(".bmp", ".gif", ".icns", ".ico", ".jpeg", ".jpg", ".png", ".psd", ".tif", ".tiff", ".webp"),
                *(".eot", ".otf", ".ttf", ".woff", ".woff2"),
                *(".a", ".class", ".dll", ".dylib", ".exe", ".lib", ".o", ".obj", ".pdb", ".pyc", ".pyd", ".so"),
                ".wasm",
                *(".aac", ".avi", ".flac", ".m4a", ".mkv", ".mov", ".mp3", ".mp4", ".ogg", ".wav", ".webm"),
            },
            review_runtime.UNREVIEWED_SUFFIXES,
        )
        self.assertTrue(all(is_unreviewed_suffix(suffix) for suffix in review_runtime.UNREVIEWED_SUFFIXES))
        for path, suffixes, expected in (
            ("dist/Setup.MSI", [".msi"], ".msi"),
            ("dist/setup.msi.txt", [".msi"], None),
            ("pkg/tool.tar.lz", [".lz", ".tar.lz"], ".tar.lz"),
            ("pkg/.zip", [".zip"], None),
            ("zip", [".zip"], None),
            ("src/archive_zip", [".zip"], None),
        ):
            with self.subTest(path=path):
                self.assertEqual(expected, review_runtime.unreviewed_suffix(path, suffixes))

    # The changed-file limit the oversized-file tests set: twice the probe, so a file past it has bytes past the probe.
    OVERSIZED_LIMIT = 2 * review_runtime.BINARY_PROBE_BYTES

    def _oversized_head(self) -> tuple[dict[bytes, tuple[str, bytes]], list[str]]:
        """A head whose files, but one small source file, are over OVERSIZED_LIMIT, and the paths it changes."""
        probe, pad = review_runtime.BINARY_PROBE_BYTES, b"x" * self.OVERSIZED_LIMIT
        entries = {
            b"src/app.py": ("100644", b"print('app')\n"),
            b"dist/Setup.MSI": ("100644", b"MSI\0" + pad),  # a shipped suffix, in another case
            b"models/net.onnx": ("100644", b"PK\0" + pad),  # only the repository's suffix names it
            b"docs/notes.zip": ("100644", b"A text file named like an archive.\n" + pad),
            b"media/late.png": ("100644", b"p" * probe + b"\0" + pad),  # its first NUL just past the probe
            b"data/model.dat": ("100644", b"DAT\0" + pad),  # no suffix names it
            b"docs/manual.pdf": ("100644", b"%PDF-1.7\n\0" + pad),  # a document, whatever the repository lists
            b"assets/old.png": ("100644", b"PNG\0" + pad),  # unchanged
        }
        changed = [path.decode("ascii") for path in entries if path != b"assets/old.png"]
        return entries, changed

    def _oversized_reasons(self, configured: bool) -> dict[str, str]:
        """Why the snapshot of `_oversized_head` leaves each file out, with the repository's suffixes or without."""
        return {
            "dist/Setup.MSI": "binary",
            "models/net.onnx": "binary" if configured else "file-size-limit",
            "docs/notes.zip": "file-size-limit",
            "media/late.png": "file-size-limit",
            "data/model.dat": "file-size-limit",
            "docs/manual.pdf": "file-size-limit",
            "assets/old.png": "file-size-limit",
        }

    @contextlib.contextmanager
    def _oversized_limits(self) -> Iterator[None]:
        """Both per-file limits at OVERSIZED_LIMIT, so every file of `_oversized_head` but its source file is over."""
        with (
            mock.patch.object(review_runtime, "MAX_CHANGED_FILE_BYTES", self.OVERSIZED_LIMIT),
            mock.patch.object(review_runtime, "MAX_SOURCE_FILE_BYTES", self.OVERSIZED_LIMIT),
        ):
            yield

    @staticmethod
    def _changed_diff(root: Path, changed: Sequence[str]) -> Path:
        """A diff changing each of `changed`, every one but the source file as git's binary line."""
        diff = root / "diff.patch"
        diff.write_text(
            "".join(
                f"diff --git a/{path} b/{path}\nindex 1111111..2222222 100644\n"
                + (
                    f"--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-old\n+new\n"
                    if path.endswith(".py")
                    else f"Binary files a/{path} and b/{path} differ\n"
                )
                for path in changed
            ),
            encoding="utf-8",
        )
        return diff

    def test_a_changed_listed_file_over_the_limit_is_probed_from_the_checkout_and_only_its_first_bytes_read(
        self,
    ) -> None:
        entries, changed = self._oversized_head()
        probe = review_runtime.BINARY_PROBE_BYTES
        # Each oversized file by its blob id, as git hashes it.
        blobs = {
            review_runtime._git_blob_id("sha1", len(content), [content]): path.decode("ascii")
            for path, (_, content) in entries.items()
            if len(content) > self.OVERSIZED_LIMIT
        }
        probed: dict[str, int] = {}
        asked: list[str] = []

        def prefix_reader(checkout: Path, blob: str, size: int) -> bytes:
            prefix = review_runtime.git_blob_prefix(checkout, blob, size)
            probed[blobs[blob]] = len(prefix)
            return prefix

        def blob_reader(checkout: Path, wanted: Sequence[str]) -> Iterator[bytes]:
            asked.extend(wanted)
            yield from review_runtime.git_blob_reader(checkout, wanted)

        for configured in ((), (".onnx", ".pdf")):
            with self.subTest(configured=configured), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                checkout, head = self._plumbing_repository(root, entries)
                probed.clear()
                asked.clear()
                with self._oversized_limits():
                    metadata = materialize_source_snapshot(
                        checkout,
                        "example/one",
                        head,
                        root / "snapshot",
                        changed_paths=changed,
                        blob_reader=blob_reader,
                        unreviewed_suffixes=configured,
                        prefix_reader=prefix_reader,
                    )
                self.assertEqual(self._oversized_reasons(bool(configured)), metadata["excluded_paths"])
                self.assertEqual(["src/app.py"], list(metadata["source_hashes"]))
                # Only a changed file a listed suffix names is probed, never a document, and only its first bytes;
                # no oversized blob is read whole.
                listed = ["dist/Setup.MSI", "docs/notes.zip", "media/late.png"]
                listed += ["models/net.onnx"] if configured else []
                self.assertEqual(dict.fromkeys(listed, probe), probed)
                self.assertEqual([], [blobs[blob] for blob in asked if blob in blobs])
                coverage = review_runtime.review_coverage(self._changed_diff(root, changed), metadata, configured)
                unreviewed = {"dist/Setup.MSI": ".msi", **({"models/net.onnx": ".onnx"} if configured else {})}
                self.assertEqual(unreviewed, coverage["unreviewed_files"])
                gaps = ["data/model.dat", "docs/manual.pdf", "docs/notes.zip", "media/late.png"]
                self.assertEqual(
                    sorted(gaps + ([] if configured else ["models/net.onnx"])), coverage["unavailable_sources"]
                )

    def test_a_tarball_file_entry_tarfile_cannot_open_is_refused_by_its_quoted_name(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "archive.tar.gz"
            with tarfile.open(archive, mode="w:gz") as tar:
                info = tarfile.TarInfo("example-one-0123456/docs/a é.txt")
                info.size = 1
                tar.addfile(info, io.BytesIO(b"x"))
            with (
                mock.patch.object(tarfile.TarFile, "extractfile", return_value=None),
                self.assertRaises(RuntimeContractError) as caught,
            ):
                review_runtime._tarball_blobs(archive, "sha1")
        self.assertEqual('Cannot read tarball entry "docs/a \\u00e9.txt"', str(caught.exception))

    def test_a_changed_listed_file_over_the_limit_is_probed_from_the_tarball_and_only_its_first_bytes_read(
        self,
    ) -> None:
        entries, changed = self._oversized_head()
        probe = review_runtime.BINARY_PROBE_BYTES
        read: dict[str, int] = {}
        opened = tarfile.TarFile.extractfile

        class Counted:
            """A tarball entry's stream that counts the bytes the snapshot reads from it."""

            def __init__(self, stream: Any, name: str) -> None:
                self.stream, self.name = stream, name

            def read(self, size: int = -1) -> bytes:
                data: bytes = self.stream.read(size)
                read[self.name] = read.get(self.name, 0) + len(data)
                return data

            def __enter__(self) -> Counted:
                return self

            def __exit__(self, *exc: object) -> None:
                self.stream.close()

        def extractfile(archive: tarfile.TarFile, member: tarfile.TarInfo) -> Counted:
            return Counted(opened(archive, member), member.name.split("/", 1)[1])

        def fetcher(repository: str, commit: str, target: Path) -> None:
            buffer = io.BytesIO()
            with tarfile.open(fileobj=buffer, mode="w") as archive:
                for path, (_, content) in entries.items():
                    info = tarfile.TarInfo(f"example-one-0123456/{path.decode('ascii')}")
                    info.size = len(content)
                    archive.addfile(info, io.BytesIO(content))
            target.write_bytes(gzip.compress(buffer.getvalue()))

        for configured in ((), (".onnx", ".pdf")):
            with self.subTest(configured=configured), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                read.clear()
                with self._oversized_limits(), mock.patch.object(tarfile.TarFile, "extractfile", extractfile):
                    metadata = review_runtime.materialize_source_snapshot_from_github(
                        "example/one",
                        "a" * 40,
                        root / "snapshot",
                        fetcher=fetcher,
                        changed_paths=changed,
                        unreviewed_suffixes=configured,
                    )
                self.assertEqual(self._oversized_reasons(bool(configured)), metadata["excluded_paths"])
                listed = ["dist/Setup.MSI", "docs/notes.zip", "media/late.png"]
                listed += ["models/net.onnx"] if configured else []
                # The kept file is read whole; a probed entry only to the probe, and no other oversized one at all.
                self.assertEqual({"src/app.py": 13, **dict.fromkeys(listed, probe)}, read)

    def test_a_blob_prefix_is_read_only_to_the_probe_and_its_size_must_be_the_listed_one(self) -> None:
        probe = review_runtime.BINARY_PROBE_BYTES
        large, small = b"L\0" + b"x" * (3 * probe), b"S\0small"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            checkout, head = self._plumbing_repository(
                root, {b"large.bin": ("100644", large), b"small.bin": ("100644", small)}
            )
            sizes: list[int] = []
            original = GitStream.read

            def counted(stream: GitStream, size: int) -> bytes:
                sizes.append(size)
                return original(stream, size)

            for name, content in (("large.bin", large), ("small.bin", small)):
                with self.subTest(name=name):
                    sizes.clear()
                    blob = self._git(checkout, "rev-parse", f"{head}:{name}")
                    with mock.patch.object(GitStream, "read", counted):
                        prefix = review_runtime.git_blob_prefix(checkout, blob, len(content))
                    self.assertEqual(content[:probe], prefix)
                    self.assertEqual([min(probe, len(content))], sizes, "nothing past the probe is asked for")
            blob = self._git(checkout, "rev-parse", f"{head}:small.bin")
            with self.assertRaisesRegex(RuntimeContractError, "Source blob size changed"):
                review_runtime.git_blob_prefix(checkout, blob, len(small) + 1)
            with self.assertRaisesRegex(RuntimeContractError, "Not a git object id"):
                review_runtime.git_blob_prefix(checkout, "HEAD", len(small))

    def test_source_snapshot_still_refuses_a_link_at_the_reserved_manifest_path(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            checkout, head = self._plumbing_repository(
                root, {SOURCE_SNAPSHOT_MANIFEST.encode("ascii"): ("120000", b"/etc/passwd")}
            )
            destination = root / "snapshot"
            with self.assertRaisesRegex(RuntimeContractError, "reserved snapshot path"):
                materialize_source_snapshot(checkout, "example/one", head, destination)
            self.assertFalse(destination.exists())

    def test_a_blob_reader_stopped_early_ends_git_and_releases_the_checkout(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            # Far more than a pipe buffers, so git is still writing when the reader stops.
            checkout, head = self._plumbing_repository(root, {b"big.txt": ("100644", b"x" * (1024 * 1024))})
            blob = self._git(checkout, "rev-parse", f"{head}:big.txt")
            reader = review_runtime.git_blob_reader(checkout, [blob] * 32)
            self.assertEqual(1024 * 1024, len(next(reader)))
            reader.close()
            # Git for Windows' git.exe is a launcher: ending only it leaves the real git running in the checkout, and
            # Windows refuses to move a folder a running process works in.
            checkout.rename(root / "moved")
            self.assertFalse(checkout.exists())

    def test_a_blob_reader_whose_git_ends_before_answering_fails_with_git_s_reason(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            checkout, head = self._plumbing_repository(root, {b"a.txt": ("100644", b"a\n")})
            blob = self._git(checkout, "rev-parse", f"{head}:a.txt")
            with (checkout / ".git" / "config").open("a", encoding="utf-8") as config:
                config.write("[broken\n")
            with self.assertRaisesRegex(RuntimeContractError, r"ended before it answered .*bad config"):
                list(review_runtime.git_blob_reader(checkout, [blob]))

    def test_source_snapshot_fails_closed_when_the_blob_reader_answers_short_or_wrong(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            checkout, head = self._plumbing_repository(
                root, {b"a.txt": ("100644", b"a\n"), b"b.txt": ("100644", b"b\n")}
            )
            blob = self._git(checkout, "rev-parse", f"{head}:a.txt")
            self.assertEqual([b"a\n", b"a\n"], list(review_runtime.git_blob_reader(checkout, [blob, blob])))
            with self.assertRaisesRegex(RuntimeContractError, "missing"):
                list(review_runtime.git_blob_reader(checkout, ["0" * 40]))

            def short(_checkout: Path, _blobs: Sequence[str]) -> Iterator[bytes]:
                yield b"a\n"

            def wrong(_checkout: Path, blobs: Sequence[str]) -> Iterator[bytes]:
                for _blob in blobs:
                    yield b"rewritten\n"

            for reader, message in ((short, "fewer blobs"), (wrong, "size")):
                destination = root / "snapshot"
                with self.subTest(message=message), self.assertRaisesRegex(RuntimeContractError, message):
                    materialize_source_snapshot(checkout, "example/one", head, destination, blob_reader=reader)
                self.assertFalse(destination.exists())

    def test_the_manifest_its_readers_take_whole_is_written_past_the_bound_other_files_are_held_to(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkout, _, head = self._repository(root)
            destination = root / "snapshot"
            with mock.patch.dict(atomic_write_json.__kwdefaults__, {"maximum_bytes": 16}):
                metadata = materialize_source_snapshot(checkout, "example/one", head, destination)
            self.assertGreater((destination / SOURCE_SNAPSHOT_MANIFEST).stat().st_size, 16)
            self.assertEqual(
                metadata, verify_source_snapshot(destination, expected_repository="example/one", expected_commit=head)
            )

    def test_source_snapshot_materialization_enforces_file_count_limit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            checkout, head = self._plumbing_repository(
                root, {b"one.txt": ("100644", b"x"), b"two.txt": ("100644", b"x")}
            )
            destination = root / "snapshot"
            with (
                mock.patch.object(review_runtime, "MAX_SOURCE_SNAPSHOT_FILES", 1),
                self.assertRaisesRegex(RuntimeContractError, "file-count"),
            ):
                materialize_source_snapshot(checkout, "example/one", head, destination)
            self.assertFalse(destination.exists())

    def test_source_snapshot_excludes_binary_and_oversized_files_from_limits(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkout, _, _ = self._repository(root)
            (checkout / "assets").mkdir()
            (checkout / "assets" / "image.bin").write_bytes(b"PNG\0" + b"x" * 32)
            (checkout / "assets" / "large.txt").write_bytes(b"y" * 65)
            (checkout / "src.txt").write_bytes(b"z" * 8)
            self._git(checkout, "add", ".")
            self._git(
                checkout,
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.invalid",
                "commit",
                "-m",
                "assets",
            )
            head = self._git(checkout, "rev-parse", "HEAD")
            destination = root / "snapshot"
            with (
                mock.patch.object(review_runtime, "MAX_SOURCE_FILE_BYTES", 64),
                mock.patch.object(review_runtime, "MAX_SOURCE_SNAPSHOT_BYTES", 64),
            ):
                metadata = materialize_source_snapshot(checkout, "example/one", head, destination)
                verify_source_snapshot(destination, expected_repository="example/one", expected_commit=head)
            self.assertEqual("binary", metadata["excluded_paths"]["assets/image.bin"])
            self.assertEqual("file-size-limit", metadata["excluded_paths"]["assets/large.txt"])
            self.assertFalse((destination / "assets").exists())
            self.assertTrue((destination / "src.txt").is_file())

    def test_adapter_request_requires_verified_source_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkout, _, head = self._repository(root)
            snapshot = root / "snapshot"
            materialize_source_snapshot(checkout, "example/one", head, snapshot)
            diff = root / "diff.patch"
            diff.write_text("diff --git a/a b/a\n", encoding="utf-8")
            request = build_adapter_request(
                mode="initial",
                repository="example/one",
                pull_number=12,
                base_ref="main",
                base_sha="a" * 40,
                head_sha=head,
                title="Fixture",
                url="https://github.com/example/one/pull/12",
                diff_path=diff,
                source_snapshot_root=snapshot,
            )
            self.assertEqual(str(snapshot), request["source_snapshot"]["root"])
            self.assertEqual(head, request["source_snapshot"]["source_commit"])
            extra = snapshot / "extra.txt"
            extra.write_text("not declared", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeContractError, "file set mismatch"):
                build_adapter_request(
                    mode="initial",
                    repository="example/one",
                    pull_number=12,
                    base_ref="main",
                    base_sha="a" * 40,
                    head_sha=head,
                    title="Fixture",
                    url="https://github.com/example/one/pull/12",
                    diff_path=diff,
                    source_snapshot_root=snapshot,
                )

    def test_pull_ref_head_and_remote_mismatch_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            checkout, _, head = self._repository(Path(temporary))
            with self.assertRaisesRegex(RuntimeContractError, "is not a full ref under"):
                resolve_reviewer_commit(checkout, "refs/pull/1/head", head_sha=head)
            with self.assertRaisesRegex(RuntimeContractError, "pull-request head"):
                resolve_reviewer_commit(checkout, "refs/heads/main", head_sha=head)
            with self.assertRaisesRegex(RuntimeContractError, "origin mismatch"):
                verify_checkout_remote(checkout, "different/one")

    def test_each_spelling_that_reaches_a_pull_request_is_refused(self) -> None:
        # refs/pull/42/head is a commit after the trusted one, and every spelling
        # below reaches it or the commit before it through a pull request's ref; none resolves.
        with tempfile.TemporaryDirectory() as temporary:
            checkout, trusted, head = self._repository(Path(temporary))
            self._git(checkout, "update-ref", "refs/pull/42/head", head)
            self._git(checkout, "update-ref", "refs/pull/42/merge", head)
            self._git(checkout, "update-ref", "refs/heads/main", trusted)
            self._git(checkout, "symbolic-ref", "refs/heads/sym", "refs/pull/42/head")
            outside = "is not a full ref under refs/heads/, refs/tags/, refs/remotes/"
            syntax = "holds revision syntax, such as ~, ^, :, or @{, so it names a commit other than the ref's own"
            for ref, message in (
                ("pull/42/head~1", f'trusted_ref "pull/42/head~1" {outside}'),
                ("pull/42/head^", f'trusted_ref "pull/42/head^" {outside}'),
                ("pull/42/merge", f'trusted_ref "pull/42/merge" {outside}'),
                ("pull/42/head", f'trusted_ref "pull/42/head" {outside}'),
                ("Refs/pull/42/head", f'trusted_ref "Refs/pull/42/head" {outside}'),
                (trusted, f'trusted_ref "{trusted}" {outside}'),
                ("refs/heads/sym~1", f'trusted_ref "refs/heads/sym~1" {syntax}'),
                ("refs/heads/sym^", f'trusted_ref "refs/heads/sym^" {syntax}'),
                (
                    "refs/heads/sym",
                    "trusted_ref refs/heads/sym resolves to refs/pull/42/head, which is not a ref under refs/heads/, "
                    f"refs/tags/, refs/remotes/ in {checkout}",
                ),
                (
                    "refs/heads/main.lock",
                    "trusted_ref refs/heads/main.lock is not a ref name git check-ref-format accepts",
                ),
                ("refs/heads/absent", f"trusted_ref refs/heads/absent does not resolve to a commit in {checkout}"),
            ):
                with self.subTest(ref=ref), self.assertRaises(RuntimeContractError) as caught:
                    resolve_reviewer_commit(checkout, ref, head_sha="0" * 40)
                self.assertEqual(message, str(caught.exception))
            self.assertEqual(trusted, resolve_reviewer_commit(checkout, "refs/heads/main", head_sha=head))

    def test_the_base_is_a_full_commit_name_never_the_head(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            checkout, trusted, head = self._repository(Path(temporary))
            for base in ("refs/heads/main", trusted[:12], f"{trusted}~1", ""):
                with self.subTest(base=base), self.assertRaises(RuntimeContractError) as caught:
                    resolve_base_commit(checkout, base, head_sha=head)
                self.assertEqual(f"The base {base} is not a full commit name", str(caught.exception))
            with self.assertRaisesRegex(RuntimeContractError, "^The base resolves to the pull-request head$"):
                resolve_base_commit(checkout, head, head_sha=head)

    def test_the_base_git_answers_is_a_full_commit_name_too(self) -> None:
        def resolved(answer: str) -> str:
            def answers(command: Any, timeout: float) -> GitResult:
                return GitResult(0, f"{answer}\n", "")

            return resolve_base_commit(Path("C:/checkout"), FULL_COMMIT, head_sha="", runner=answers)

        for length in (40, 64):
            with self.subTest(length=length):
                self.assertEqual("a" * length, resolved("A" * length))
        for answer in ("refs/heads/main", *("a" * length for length in (39, 41, 63, 65))):
            with (
                self.subTest(answer=answer),
                self.assertRaisesRegex(RuntimeContractError, "^The base did not resolve to a commit$"),
            ):
                resolved(answer)


class AnsweringGit:
    """A git runner that records each command and answers it from `answers`, one result or error per call in order,
    else with success and the command's arguments as its output, so each answer says which call gave it."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.timeouts: list[float] = []
        self.answers: dict[tuple[str, ...], list[GitResult | GitError]] = {}

    def __call__(self, command: Sequence[str], timeout: float) -> GitResult:
        key = tuple(command)
        self.calls.append(key)
        self.timeouts.append(timeout)
        answers = self.answers.get(key[3:])
        if answers:
            answer = answers.pop(0)
            if isinstance(answer, GitError):
                raise answer
            return answer
        return GitResult(0, f"{' '.join(key[3:])} #{len(self.calls)}\n", "")


FULL_COMMIT = "1" * 40


FULL_SHA256_COMMIT = "2" * 64


def in_checkout(*arguments: str, checkout: str = "C:/checkout") -> tuple[str, ...]:
    return ("git", "-C", checkout, *arguments)


class CheckoutRemoteTests(unittest.TestCase):
    """The checkout's origin is the configured repository only when the whole URL is a github.com remote's."""

    def verify(self, url: str, repository: str = "example/one") -> None:
        git = AnsweringGit()
        git.answers[("remote", "get-url", "origin")] = [GitResult(0, f"{url}\n", "")]
        verify_checkout_remote(Path("C:/checkout"), repository, git)

    def test_each_github_com_form_of_the_repository_is_accepted(self) -> None:
        for url in (
            "https://github.com/example/one.git",
            "https://github.com/Example/One",
            "git@github.com:example/one.git",
            "git@github.com:example/one",
            "ssh://git@github.com/example/one.git",
        ):
            with self.subTest(url=url):
                self.verify(url)

    def test_a_remote_on_another_host_is_refused_whatever_its_path_names(self) -> None:
        for url in (
            "https://example.invalid/github.com/example/one",
            "https://example.invalid/mirror/github.com:example/one.git",
            "git@example.invalid:github.com/example/one",
            "https://github.com.example.invalid/example/one",
            # git fetches these from example.invalid: a `#` or `?` ends the host, so `@github.com` is not one.
            "https://example.invalid#@github.com/example/one.git",
            "https://example.invalid?@github.com/example/one",
        ):
            with self.subTest(url=url), self.assertRaisesRegex(RuntimeContractError, "not a recognizable GitHub"):
                self.verify(url)
        with self.assertRaisesRegex(RuntimeContractError, "origin mismatch: expected example/two, found example/one"):
            self.verify("https://github.com/example/one.git", "example/two")

    def test_a_github_origin_git_fetches_from_a_mirror_or_another_repository_is_refused(self) -> None:
        # The configured URL names example/one, while the checkout's commits come from where git fetches.
        for base, refusal in (
            ("https://mirror.example.invalid/one.git", "not a recognizable GitHub"),
            ("/srv/mirror/one.git", "not a recognizable GitHub"),
            ("https://github.com/example/two.git", "origin mismatch: expected example/one, found example/two"),
        ):
            with self.subTest(base=base), tempfile.TemporaryDirectory() as directory:
                checkout = Path(directory)
                url = "https://github.com/example/one.git"
                for arguments in (["init", "-q"], ["remote", "add", "origin", url]):
                    subprocess.run(["git", "-C", directory, *arguments], check=True)
                verify_checkout_remote(checkout, "example/one")
                subprocess.run(["git", "-C", directory, "config", f"url.{base}.insteadOf", url], check=True)
                with self.assertRaisesRegex(RuntimeContractError, refusal):
                    verify_checkout_remote(checkout, "example/one")


class PrepareGitRunnerTests(unittest.TestCase):
    """One prepare's git runner asks an identical query of origin or of a full object id once, until a command that
    is not a read; a ref, an abbreviation, a failed answer, and another prepare's runner are asked again."""

    ORIGIN = ("remote", "get-url", "origin")
    COMMIT = ("rev-parse", "--verify", f"{FULL_COMMIT}^{{commit}}")
    REUSED = (
        ORIGIN,
        COMMIT,
        ("rev-parse", "--verify", f"{FULL_SHA256_COMMIT}^{{commit}}"),
        ("rev-parse", "--verify", FULL_COMMIT),
        ("cat-file", "-e", f"{FULL_COMMIT}^{{commit}}"),
        ("ls-tree", "-z", FULL_COMMIT, "--", "review/rules.md", "review/python.md"),
        ("ls-tree", "-r", "-z", "-l", "--full-tree", FULL_COMMIT),
        ("ls-tree", "-r", "--name-only", "-z", FULL_SHA256_COMMIT),
    )
    # Reads whose answer a ref, an abbreviation, or the network can change, or that no prepare repeats.
    ASKED_EACH_TIME = (
        ("rev-parse", "--verify", "refs/heads/reviewers^{commit}"),
        ("check-ref-format", "refs/heads/reviewers"),
        ("rev-parse", "--verify", "abc1234^{blob}"),
        ("rev-parse", "--verify", f"{FULL_COMMIT[:39]}^{{commit}}"),
        ("rev-parse", "--verify", f"{FULL_COMMIT}~1"),
        ("cat-file", "-e", "main^{commit}"),
        ("cat-file", "-s", FULL_COMMIT),
        ("cat-file", "blob", FULL_COMMIT),
        ("ls-tree", "-z", "HEAD", "--", FULL_COMMIT),
        ("ls-remote", "--symref", "origin", "HEAD"),
        ("remote", "get-url", "upstream"),
    )
    # Any command not known to be a read is taken as one that may write, even one that only reads.
    NOT_READS = (
        in_checkout("fetch", "--no-tags", "--quiet", "origin", "refs/pull/12/head"),
        in_checkout("remote", "set-url", "origin", "https://github.com/other/repo.git"),
        in_checkout("remote", "get-url", "--push", "origin"),
        in_checkout("config", "remote.origin.url", "https://github.com/other/repo.git"),
        in_checkout("update-ref", "refs/heads/reviewers", FULL_COMMIT),
        ("git", "rev-parse", "--verify", f"{FULL_COMMIT}^{{commit}}"),  # in no named checkout
    )

    def test_an_identical_query_is_asked_once(self) -> None:
        for arguments in self.REUSED:
            with self.subTest(arguments=arguments):
                git = AnsweringGit()
                runner = PrepareGitRunner(git)
                first = runner(in_checkout(*arguments), 30)
                self.assertIs(first, runner(in_checkout(*arguments), 60), "the first answer, whatever the time limit")
                self.assertEqual([in_checkout(*arguments)], git.calls)

    def test_every_command_it_runs_keeps_its_callers_time_limit(self) -> None:
        # A query it reuses, one it asks each time, and one that may write each run within the caller's limit.
        commands = [in_checkout(*self.COMMIT), in_checkout(*self.ASKED_EACH_TIME[0]), self.NOT_READS[0]]
        for command in commands:
            with self.subTest(command=command):
                git = AnsweringGit()
                PrepareGitRunner(git)(command, 17)
                self.assertEqual([17], git.timeouts)

    def test_another_checkout_or_another_object_is_asked_again(self) -> None:
        git = AnsweringGit()
        runner = PrepareGitRunner(git)
        commands = [
            in_checkout(*self.ORIGIN),
            in_checkout(*self.ORIGIN, checkout="C:/other"),
            in_checkout(*self.COMMIT),
            in_checkout("rev-parse", "--verify", f"{FULL_COMMIT}^{{tree}}"),
            in_checkout("rev-parse", "--verify", f"{'3' * 40}^{{commit}}"),
            in_checkout("ls-tree", "-z", FULL_COMMIT, "--", "review/rules.md"),
            in_checkout("ls-tree", "-z", FULL_COMMIT, "--", "review/python.md"),
        ]
        for command in commands * 2:
            runner(command, 30)
        self.assertEqual(commands, git.calls)

    def test_a_ref_an_abbreviation_and_any_other_read_are_asked_every_time(self) -> None:
        for arguments in self.ASKED_EACH_TIME:
            with self.subTest(arguments=arguments):
                git = AnsweringGit()
                runner = PrepareGitRunner(git)
                runner(in_checkout(*arguments), 30)
                runner(in_checkout(*arguments), 30)
                self.assertEqual([in_checkout(*arguments)] * 2, git.calls)

    def test_a_read_leaves_the_kept_answers(self) -> None:
        git = AnsweringGit()
        runner = PrepareGitRunner(git)
        reads = [in_checkout(*arguments) for arguments in self.ASKED_EACH_TIME]
        for command in (in_checkout(*self.ORIGIN), *reads, in_checkout(*self.ORIGIN)):
            runner(command, 30)
        self.assertEqual([in_checkout(*self.ORIGIN), *reads], git.calls)

    def test_a_failed_answer_is_asked_again(self) -> None:
        git = AnsweringGit()
        present = ("cat-file", "-e", f"{FULL_COMMIT}^{{commit}}")
        git.answers[present] = [GitResult(1, "", "fatal: missing")]
        runner = PrepareGitRunner(git)
        self.assertEqual(
            [1, 0, 0], [runner(in_checkout(*present), 30).returncode for _ in range(3)], "asked twice, then kept"
        )
        self.assertEqual([in_checkout(*present)] * 2, git.calls)

    def test_a_command_that_is_not_a_read_drops_every_kept_answer(self) -> None:
        for write in self.NOT_READS:
            with self.subTest(write=write):
                git = AnsweringGit()
                runner = PrepareGitRunner(git)
                queries = [in_checkout(*self.ORIGIN), in_checkout(*self.COMMIT)]
                for command in (*queries, *queries, write, *queries, *queries):
                    runner(command, 30)
                self.assertEqual([*queries, write, *queries], git.calls)

    def test_a_write_that_fails_or_cannot_run_drops_them_too(self) -> None:
        fetch = ("fetch", "--no-tags", "--quiet", "origin", "refs/heads/main")
        for answer in (GitResult(1, "", "fatal: cannot fetch"), GitError("git timed out", kind="timeout")):
            with self.subTest(answer=answer):
                git = AnsweringGit()
                git.answers[fetch] = [answer]
                runner = PrepareGitRunner(git)
                runner(in_checkout(*self.ORIGIN), 30)
                with contextlib.suppress(GitError):
                    runner(in_checkout(*fetch), 30)
                runner(in_checkout(*self.ORIGIN), 30)
                self.assertEqual([in_checkout(*self.ORIGIN), in_checkout(*fetch), in_checkout(*self.ORIGIN)], git.calls)

    def test_another_runner_keeps_nothing_of_the_first(self) -> None:
        git = AnsweringGit()
        PrepareGitRunner(git)(in_checkout(*self.ORIGIN), 30)
        PrepareGitRunner(git)(in_checkout(*self.ORIGIN), 30)
        self.assertEqual([in_checkout(*self.ORIGIN)] * 2, git.calls)

    def test_a_kept_answer_is_still_judged_on_every_check(self) -> None:
        git = AnsweringGit()
        git.answers[self.ORIGIN] = [GitResult(0, "https://github.com/example/one.git\n", "")]
        git.answers[self.COMMIT] = [GitResult(0, f"{FULL_COMMIT}\n", "")]
        runner = PrepareGitRunner(git)
        checkout = Path("C:/checkout")
        verify_checkout_remote(checkout, "example/one", runner)
        with self.assertRaisesRegex(RuntimeContractError, "origin mismatch: expected other/repo, found example/one"):
            verify_checkout_remote(checkout, "other/repo", runner)
        self.assertEqual(FULL_COMMIT, resolve_base_commit(checkout, FULL_COMMIT, head_sha="4" * 40, runner=runner))
        with self.assertRaisesRegex(RuntimeContractError, "resolves to the pull-request head"):
            resolve_base_commit(checkout, FULL_COMMIT, head_sha=FULL_COMMIT, runner=runner)
        self.assertEqual(
            [in_checkout(*self.ORIGIN, checkout=str(checkout)), in_checkout(*self.COMMIT, checkout=str(checkout))],
            git.calls,
        )


def git_blob_id(content: bytes) -> str:
    """The SHA-1 git blob id of `content`, computed here rather than by the code under test."""
    return hashlib.sha1(b"blob %d\0" % len(content) + content, usedforsecurity=False).hexdigest()


def entrypoint_files(*resources: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "id": "fixture-review",
        "protocol_version": 1,
        "supports": ["initial"],
        "required_capabilities": ["read-diff", "write-result"],
        "entrypoint": "review/SKILL.md",
        "resources": list(resources),
        "agent_profiles": [],
    }


class CommittedReadTests(unittest.TestCase):
    """Reviewer files come from a commit's tree in batches, one `git ls-tree` per commit for their entries and one
    `git cat-file --batch` for their bytes by the blob ids those entries gave, with every refusal before any read; and a
    diff's base blob is sized before its content is asked for."""

    @override
    def setUp(self) -> None:
        super().setUp()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.checkout = self.root / "checkout"
        self.checkout.mkdir()
        self.git("init", "-q", "-b", "main")
        self.calls: list[list[str]] = []
        self.batches: list[list[str]] = []

    def git(self, *arguments: str, data: bytes | None = None, index: Path | None = None) -> str:
        environment = None if index is None else {**os.environ, "GIT_INDEX_FILE": str(index)}
        return (
            subprocess.run(
                ["git", "-C", str(self.checkout), *arguments],
                input=data,
                capture_output=True,
                check=True,
                env=environment,
            )
            .stdout.decode("ascii")
            .strip()
        )

    def commit(self, entries: Mapping[str, bytes | tuple[str, str]], *parents: str) -> str:
        """A commit whose tree holds exactly `entries`: a path's bytes as a regular file, or (mode, object id)."""
        index = self.root / f"index-{len(list(self.root.glob('index-*')))}"
        for path, entry in entries.items():
            mode, object_id = entry if isinstance(entry, tuple) else ("100644", self.blob(entry))
            self.git("update-index", "--add", "--cacheinfo", f"{mode},{object_id},{path}", index=index)
        tree = self.git("write-tree", index=index)
        return self.git("commit-tree", tree, *(part for parent in parents for part in ("-p", parent)), "-m", "fixture")

    def blob(self, content: bytes) -> str:
        return self.git("hash-object", "-w", "--stdin", data=content)

    def runner(self, arguments: Sequence[str], timeout: float) -> GitResult:
        self.calls.append(list(arguments[3:]))
        return subprocess_runner(arguments, timeout)

    def reader(self, checkout: Path, blobs: Sequence[str]) -> Iterator[bytes]:
        self.batches.append(list(blobs))
        yield from review_runtime.git_blob_reader(checkout, blobs)

    def materialize(self, commit: str, manifest: dict[str, Any], name: str = "reviewer", **options: Any) -> Path:
        destination = self.root / name
        self.hashes = materialize_reviewer(
            self.checkout, commit, manifest, destination, runner=self.runner, blob_reader=self.reader, **options
        )
        return destination

    def test_each_commit_s_entries_come_from_one_ls_tree_and_every_blob_from_one_batch(self) -> None:
        crlf, latin1, same = b"Shared\r\nrules\r\n", b"caf\xe9\n", b"same text\n"
        trusted_g1, base_g1, g2 = b"trusted guideline\n", b"base guideline\n", b"guideline two\n"
        trusted = self.commit(
            {
                "docs/shared.md": crlf,
                "docs/same.md": same,
                "agents/p.md": latin1,
                "docs/g1.md": trusted_g1,
                "docs/g2.md": g2,
                "docs/copy.md": same,
            }
        )
        base = self.commit({"docs/g1.md": base_g1, "README.md": b"base\n"})
        manifest = {
            "schema_version": 2,
            "id": "fixture",
            "protocol_version": 1,
            "kind": "specialists",
            "supports": ["initial"],
            "required_capabilities": ["agent-delegation"],
            "resources": ["docs/shared.md", "docs/same.md"],
            "specialists": [
                {
                    "id": "p-review",
                    "category": "P",
                    "profile": "agents/p.md",
                    "include": [r"\.p$"],
                    "exclude": [],
                    "resources": ["docs/g1.md", "docs/g2.md", "docs/copy.md"],
                    "when": None,
                }
            ],
            "conditions": {},
        }
        destination = self.materialize(trusted, manifest, guideline_commit=base)

        at_trusted = ["docs/shared.md", "docs/same.md", "agents/p.md", "docs/g2.md", "docs/copy.md"]
        self.assertEqual(
            [
                ["rev-parse", "--verify", f"{base}^{{commit}}"],
                ["ls-tree", "-z", base, "--", "docs/g1.md", "docs/g2.md", "docs/copy.md"],
                ["ls-tree", "-z", trusted, "--", *at_trusted],
            ],
            self.calls,
        )
        # One batch, each blob once: docs/copy.md holds the bytes docs/same.md does.
        self.assertEqual([[git_blob_id(blob) for blob in (crlf, same, latin1, base_g1, g2)]], self.batches)
        expected = {
            "docs/shared.md": crlf,
            "docs/same.md": same,
            "agents/p.md": latin1,
            "docs/g1.md": base_g1,
            "docs/g2.md": g2,
            "docs/copy.md": same,
        }
        self.assertEqual(expected, {path: (destination / path).read_bytes() for path in expected})
        self.assertEqual({path: hashlib.sha256(content).hexdigest() for path, content in expected.items()}, self.hashes)
        self.assertEqual(
            {"docs/g1.md": base, "docs/g2.md": trusted, "docs/copy.md": trusted},
            json.loads((destination / "materialization.json").read_text(encoding="utf-8"))["guideline_sources"],
        )

    def test_a_refused_entry_anywhere_in_a_batch_fails_before_any_blob_is_read(self) -> None:
        submodule = self.commit({"lib.txt": b"vendored\n"})
        trusted = self.commit(
            {
                "review/SKILL.md": b"# Review\n",
                "docs/a.md": b"first\n",
                "docs/z.md": b"last\n",
                "docs/link.md": ("120000", self.blob(b"a.md")),
                "vendor/lib": ("160000", submodule),
            }
        )
        cases = (
            ("docs/link.md", "Declared reviewer file is not a regular file: docs/link.md", 1),
            ("vendor/lib", "Declared reviewer file is not a regular file: vendor/lib", 1),
            ("docs/gone.md", "Declared reviewer file is missing: docs/gone.md", 1),
            # A folder beside a path under it takes a call of its own, or ls-tree would list the folder's entries.
            ("docs", "Declared reviewer file is not a regular file: docs", 2),
        )
        for index, (refused, message, listings) in enumerate(cases):
            with self.subTest(refused):
                self.calls.clear()
                self.batches.clear()
                destination = self.root / f"refused-{index}"
                with self.assertRaises(RuntimeContractError) as raised:
                    self.materialize(trusted, entrypoint_files("docs/a.md", refused, "docs/z.md"), destination.name)
                self.assertEqual(message, str(raised.exception))
                self.assertEqual(listings, len(self.calls))
                self.assertEqual([], self.batches)
                self.assertFalse(destination.exists())

    def test_a_guideline_the_base_holds_as_no_regular_file_is_refused_there(self) -> None:
        trusted = self.commit({"docs/g.md": b"trusted\n"})
        manifest = {
            "schema_version": 2,
            "id": "fixture",
            "protocol_version": 1,
            "kind": "specialists",
            "supports": ["initial"],
            "required_capabilities": ["agent-delegation"],
            "resources": [],
            "specialists": [
                {
                    "id": "g-review",
                    "category": "G",
                    "profile": "suite:design-review",
                    "include": [r"\.g$"],
                    "exclude": [],
                    "resources": ["docs/g.md"],
                    "when": None,
                }
            ],
            "conditions": {},
        }
        base = self.commit({"docs/g.md": ("120000", self.blob(b"../secret"))})
        with self.assertRaisesRegex(RuntimeContractError, "^Declared reviewer file is not a regular file: docs/g.md$"):
            self.materialize(trusted, manifest, guideline_commit=base)
        self.assertEqual([], self.batches)
        self.assertEqual([base], [call[2] for call in self.calls if call[0] == "ls-tree"], "never the trusted copy")

    def test_bytes_that_do_not_hash_to_the_listed_blob_are_refused(self) -> None:
        trusted = self.commit({"review/SKILL.md": b"# Review\n", "docs/a.md": b"rules\n"})

        def swapped(checkout: Path, blobs: Sequence[str]) -> Iterator[bytes]:
            yield b"# Review\n"
            yield b"other rules\n"

        def missing(checkout: Path, blobs: Sequence[str]) -> Iterator[bytes]:
            yield b"# Review\n"
            raise RuntimeContractError(f"Blob {blobs[1]} is missing from the checkout's object store")

        blob = git_blob_id(b"rules\n")
        for name, reader, reason in (
            ("swapped", swapped, f"the checkout returned content that does not hash to blob {blob}"),
            ("missing", missing, f"Blob {blob} is missing from the checkout's object store"),
        ):
            with self.subTest(name), self.assertRaises(RuntimeContractError) as raised:
                materialize_reviewer(
                    self.checkout, trusted, entrypoint_files("docs/a.md"), self.root / name, blob_reader=reader
                )
            self.assertEqual(f"Cannot read declared reviewer file: docs/a.md: {reason}", str(raised.exception))
            self.assertFalse((self.root / name).exists())

    def test_a_long_list_of_paths_is_split_across_listings_and_read_in_one_batch(self) -> None:
        names = [f"docs/{index:02d}-{'x' * 30}.md" for index in range(6)]
        trusted = self.commit({"review/SKILL.md": b"# Review\n", **{name: name.encode() for name in names}})
        with mock.patch.object(review_runtime, "LS_TREE_PATH_UNITS", 100):
            destination = self.materialize(trusted, entrypoint_files(*names))
        listed = [call[4:] for call in self.calls]
        self.assertEqual(["review/SKILL.md", *names], [path for call in listed for path in call])
        self.assertTrue(all(sum(len(path) + 3 for path in call) <= 100 for call in listed), listed)
        self.assertEqual(4, len(listed))
        self.assertEqual(1, len(self.batches))
        self.assertEqual([name.encode() for name in names], [(destination / name).read_bytes() for name in names])

    def test_no_listing_holds_a_path_and_a_path_under_it_in_either_order(self) -> None:
        calls = review_runtime._ls_tree_calls
        self.assertEqual([["docs", "other"], ["docs/a.md", "docs/b"]], calls(["docs", "docs/a.md", "other", "docs/b"]))
        self.assertEqual([["docs/a.md", "other"], ["docs"]], calls(["docs/a.md", "docs", "other"]))
        # A name that only starts with a folder's name is no path under it.
        self.assertEqual([["docs", "docs-x", "docsy/a.md"]], calls(["docs", "docs-x", "docsy/a.md", "docs"]))

    def test_a_single_reviewer_file_is_read_by_its_listed_blob_through_the_runner(self) -> None:
        content = b"{\r\n}\r\n"
        trusted = self.commit({".review/manifest.json": content})
        self.assertEqual(
            content, review_runtime._read_git_file(self.checkout, trusted, ".review/manifest.json", self.runner)
        )
        self.assertEqual(
            [["ls-tree", "-z", trusted, "--", ".review/manifest.json"], ["cat-file", "blob", git_blob_id(content)]],
            self.calls,
        )

    def test_the_changed_file_limit_is_sixteen_mebibytes(self) -> None:
        self.assertEqual(16_777_216, review_runtime.MAX_CHANGED_FILE_BYTES)

    def test_a_base_blob_over_the_limit_is_refused_by_its_size_without_its_content_being_asked_for(self) -> None:
        at_limit, over = b"a" * 16_777_216, b"a" * 16_777_217
        for content in (at_limit, over):
            self.blob(content)
        limit = review_runtime.MAX_CHANGED_FILE_BYTES
        for content, expected in ((at_limit, at_limit), (over, None)):
            blob = git_blob_id(content)
            with self.subTest(size=len(content)):
                self.calls.clear()
                self.assertEqual(
                    expected, review_runtime.read_blob(self.checkout, blob[:7], self.runner, maximum=limit)
                )
                read = [["cat-file", "blob", blob]] if expected is not None else []
                self.assertEqual(
                    [["rev-parse", "--verify", f"{blob[:7]}^{{blob}}"], ["cat-file", "-s", blob], *read], self.calls
                )
        self.calls.clear()
        self.assertEqual(over, review_runtime.read_blob(self.checkout, git_blob_id(over)[:7], self.runner))
        self.assertNotIn("-s", [call[1] for call in self.calls], "no limit asks for no size")

    def test_a_base_blob_id_that_names_no_single_blob_is_refused(self) -> None:
        commit = self.commit({"docs/a.md": b"rules\n"})
        tree = self.git("rev-parse", f"{commit}^{{tree}}")
        for abbreviation in ("not-an-id", "abc", tree[:12], "0123456789abcdef"):
            with self.subTest(abbreviation), self.assertRaises(RuntimeContractError):
                review_runtime.read_blob(self.checkout, abbreviation, self.runner, maximum=1024)

        def unsized(arguments: Sequence[str], timeout: float) -> GitResult:
            if list(arguments[3:5]) == ["cat-file", "-s"]:
                return GitResult(0, "12 bytes\n", "")
            return subprocess_runner(arguments, timeout)

        blob = git_blob_id(b"rules\n")
        with self.assertRaisesRegex(RuntimeContractError, f"^The checkout did not return the size of blob {blob}$"):
            review_runtime.read_blob(self.checkout, blob[:7], unsized, maximum=1024)

        # A size with more digits than int() reads is refused as one, never a ValueError.
        def overlong(arguments: Sequence[str], timeout: float) -> GitResult:
            if list(arguments[3:5]) == ["cat-file", "-s"]:
                return GitResult(0, "9" * 5000 + "\n", "")
            return subprocess_runner(arguments, timeout)

        with self.assertRaisesRegex(RuntimeContractError, f"^The checkout did not return the size of blob {blob}$"):
            review_runtime.read_blob(self.checkout, blob[:7], overlong, maximum=1024)

    def failing(self, answers: Mapping[tuple[str, str], GitResult]) -> Callable[[Sequence[str], float], GitResult]:
        """A runner that gives each `cat-file` its answer in `answers`, by its option, and runs every other command."""

        def run(arguments: Sequence[str], timeout: float) -> GitResult:
            answer = answers.get((arguments[3], arguments[4])) if len(arguments) > 4 else None
            return answer if answer is not None else subprocess_runner(arguments, timeout)

        return run

    def test_a_failed_cat_file_is_named_with_the_reason_git_gave_and_a_wrong_answer_apart_from_it(self) -> None:
        self.commit({"docs/a.md": b"rules\n"})
        blob = git_blob_id(b"rules\n")
        cases = (
            (
                {("cat-file", "-s"): GitResult(128, "", "fatal: bad object\nfatal: the store is damaged\n")},
                f"The checkout did not return the size of blob {blob}: fatal: bad object fatal: the store is damaged",
            ),
            (
                {("cat-file", "-s"): GitResult(128, "", "")},
                f"The checkout did not return the size of blob {blob}: git cat-file failed with exit code 128",
            ),
            (
                {("cat-file", "blob"): GitResult(128, "", "fatal: unable to read blob\n")},
                f"The checkout did not return blob {blob}: fatal: unable to read blob",
            ),
            (
                {("cat-file", "blob"): GitResult(1, "", "")},
                f"The checkout did not return blob {blob}: git cat-file failed with exit code 1",
            ),
            (
                {("cat-file", "blob"): GitResult(0, "rules, rewritten\n", "")},
                f"The checkout returned content that does not hash to blob {blob}",
            ),
        )
        for answers, message in cases:
            with self.subTest(message), self.assertRaises(RuntimeContractError) as raised:
                review_runtime.read_blob(self.checkout, blob[:7], self.failing(answers), maximum=1024)
            self.assertEqual(message, str(raised.exception))

    def test_a_reviewer_file_the_checkout_cannot_return_is_named_with_git_s_reason(self) -> None:
        content = b"{}\n"
        trusted = self.commit({".review/manifest.json": content})
        blob = git_blob_id(content)
        for failed, reason in (
            (GitResult(128, "", "fatal: unable to read blob\n"), "fatal: unable to read blob"),
            (GitResult(128, "", ""), "git cat-file failed with exit code 128"),
        ):
            runner = self.failing({("cat-file", "blob"): failed})
            with self.subTest(reason), self.assertRaises(RuntimeContractError) as raised:
                review_runtime._read_git_file(self.checkout, trusted, ".review/manifest.json", runner)
            self.assertEqual(
                "Cannot read declared reviewer file: .review/manifest.json: The checkout did not return blob "
                f"{blob}: {reason}",
                str(raised.exception),
            )
        answers: tuple[tuple[list[bytes], str], ...] = (
            ([], f"the checkout returned no blob {blob}"),
            ([b"[]\n"], f"the checkout returned content that does not hash to blob {blob}"),
        )
        for answer, reason in answers:

            def reader(_checkout: Path, _blobs: Sequence[str], answer: list[bytes] = answer) -> list[bytes]:
                return answer

            with self.subTest(reason), self.assertRaises(RuntimeContractError) as raised:
                review_runtime._read_reviewer_blobs(self.checkout, {".review/manifest.json": blob}, reader)
            self.assertEqual(
                f"Cannot read declared reviewer file: .review/manifest.json: {reason}", str(raised.exception)
            )


class BatchFailureTests(unittest.TestCase):
    """A `git cat-file --batch` that fails is named with its stderr on one line, or its exit code when it printed
    none."""

    class Stream:
        """A `git cat-file --batch` that answers `answers`, then exits with `code` and prints `stderr`."""

        def __init__(self, answers: bytes, code: int, stderr: str) -> None:
            self.stdin = io.BytesIO()
            self.output = io.BytesIO(answers)
            self.code, self.errors = code, stderr

        def __enter__(self) -> BatchFailureTests.Stream:
            return self

        def __exit__(self, *_exc: object) -> None:
            return None

        def readline(self) -> bytes:
            return self.output.readline()

        def read(self, size: int) -> bytes:
            return self.output.read(size)

        def wait(self) -> int:
            return self.code

        def stderr(self) -> str:
            return self.errors

    BLOB = git_blob_id(b"a\n")

    def read(self, answers: bytes, code: int, stderr: str) -> str:
        stream = self.Stream(answers, code, stderr)
        client = mock.Mock(return_value=mock.Mock(stream=mock.Mock(return_value=stream)))
        with mock.patch.object(review_runtime, "GitClient", client), self.assertRaises(RuntimeContractError) as raised:
            list(review_runtime.git_blob_reader(Path("checkout"), [self.BLOB]))
        return str(raised.exception)

    def test_a_batch_that_ends_before_answering_is_named_by_its_stderr_on_one_line_or_its_exit_code(self) -> None:
        self.assertEqual(
            f"git cat-file ended before it answered {self.BLOB}: fatal: one fatal: two",
            self.read(b"", 128, "fatal: one\nfatal: two\n"),
        )
        for code, stated in (
            (128, "128"),
            (-15, "-15 (status SIGTERM)"),
            (3_221_225_477, "3221225477 (status 0xC0000005)"),
        ):
            with self.subTest(code=code):
                self.assertEqual(
                    f"git cat-file ended before it answered {self.BLOB}: exit code {stated}", self.read(b"", code, "")
                )

    def test_a_batch_answer_whose_size_has_more_digits_than_a_whole_number_holds_is_unexpected(self) -> None:
        header = f"{self.BLOB} blob {'9' * 5000}\n".encode("ascii")
        self.assertEqual(
            f"git cat-file answered {self.BLOB} unexpectedly: {header[:200]!r}", self.read(header + b"a\n\n", 0, "")
        )

    def test_a_batch_answer_of_another_shape_is_unexpected(self) -> None:
        for name, header in (
            ("a size that is no ASCII", f"{self.BLOB} blob \u00b2\n".encode()),
            ("another field", f"{self.BLOB} blob 2 extra\n".encode("ascii")),
            ("no size", f"{self.BLOB} blob\n".encode("ascii")),
            ("another kind", f"{self.BLOB} tree 2\n".encode("ascii")),
            ("another object", f"{'0' * 40} blob 2\n".encode("ascii")),
        ):
            with self.subTest(name):
                self.assertEqual(
                    f"git cat-file answered {self.BLOB} unexpectedly: {header[:200]!r}",
                    self.read(header + b"a\n\n", 0, ""),
                )

    def test_a_batch_that_answers_and_then_fails_is_named_by_its_stderr_on_one_line_or_its_exit_code(self) -> None:
        answered = f"{self.BLOB} blob 2\na\n\n".encode("ascii")
        self.assertEqual(
            "git cat-file failed: error: one error: two", self.read(answered, 2, "error: one\nerror: two\n")
        )
        for code, stated in (
            (2, "2"),
            (-15, "-15 (status SIGTERM)"),
            (3_221_225_477, "3221225477 (status 0xC0000005)"),
        ):
            with self.subTest(code=code):
                self.assertEqual(f"git cat-file failed: exit code {stated}", self.read(answered, code, ""))

    def test_a_batch_s_long_stderr_is_its_reason_on_one_line_cut_after_500_characters(self) -> None:
        answered = f"{self.BLOB} blob 2\na\n\n".encode("ascii")
        self.assertEqual(f"git cat-file failed: {CUT_REASON}", self.read(answered, 2, LONG_OUTPUT))
        self.assertEqual(
            f"git cat-file ended before it answered {self.BLOB}: {CUT_REASON}", self.read(b"", 128, LONG_OUTPUT)
        )


class DestinationStatTests(unittest.TestCase):
    """A destination that must be empty, whose stat fails, is refused with the stat's error, never read as nothing there
    and so as empty."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.destination = Path(temporary.name) / "destination"
        self.destination.mkdir()
        (self.destination / "stale.txt").write_text("stale\n", encoding="utf-8")

    def assert_refused_with_the_stat_error(self, make: Any) -> None:
        with unstatable(self.destination), self.assertRaises(PermissionError) as raised:
            make()
        self.assertEqual(str(self.destination), raised.exception.filename)
        self.assertEqual(["stale.txt"], [path.name for path in self.destination.iterdir()])

    def test_a_materialization_destination(self) -> None:
        manifest = RuntimeContractTests._manifest()
        checkout = self.destination.parent / "checkout"
        self.assert_refused_with_the_stat_error(
            lambda: materialize_reviewer(checkout, "b" * 40, manifest, self.destination)
        )

    def test_a_source_snapshot_destination(self) -> None:
        self.assert_refused_with_the_stat_error(lambda: review_runtime._prepare_destination(self.destination))


class SnapshotNameTests(unittest.TestCase):
    """The runtime reads a listed or fetched snapshot file by the rule diff_paths.snapshot_path applies."""

    def test_a_listed_name_the_shared_rule_refuses_is_never_read(self) -> None:
        for path in [
            "con",
            "src/NUL",
            "a/COM1:x",
            "COM1.txt",
            "src/aux.py",
            "a/CON.txt",
            "a/conin$",
            "a/CONOUT$",
            "a/COM\u00b9",
            "a/lpt\u00b2.y",
            "a/con .txt",
            "a/x.",
            "a/x ",
            ".. ",
            ".../tools/inside.py",
            "tools/./inside.py",
            "tools\\inside.py",
            "tools/in\nside.py",
            "../outside.py",
            "/etc/outside.py",
            "C:/outside.py",
            "",
        ]:
            with (
                self.subTest(path=path),
                self.assertRaisesRegex(review_runtime.RuntimeContractError, "^Source snapshot path is unsafe: "),
            ):
                review_runtime._snapshot_path(Path("root"), path)

    def test_a_safe_name_lands_below_the_root(self) -> None:
        self.assertEqual(Path("root", "src", "a b.py"), review_runtime._snapshot_path(Path("root"), "src/a b.py"))

    def test_a_name_that_leads_out_of_the_root_by_a_parent_segment_or_a_link_is_never_read(self) -> None:
        # A junction on Windows, a symbolic link elsewhere: the root's own folder leads outside it on every platform.
        with tempfile.TemporaryDirectory(prefix="snapshot-name-") as temporary:
            root = Path(temporary, "root")
            outside = Path(temporary, "outside")
            root.mkdir()
            outside.mkdir()
            (outside / "app.py").write_bytes(b"outside\n")
            directory_link(root / "src", outside)
            for escaping in ["../outside/app.py", "src/../../outside/app.py", "src/app.py"]:
                with (
                    self.subTest(escaping),
                    self.assertRaisesRegex(review_runtime.RuntimeContractError, "^Source snapshot path is unsafe: "),
                ):
                    review_runtime._snapshot_path(root, escaping)
            self.assertEqual(root / "kept" / "app.py", review_runtime._snapshot_path(root, "kept/app.py"))


class GitLabelTests(unittest.TestCase):
    def test_git_that_cannot_run_is_named_by_its_subcommand_behind_git_s_options(self) -> None:
        def run(command: Sequence[str], timeout: float) -> GitResult:
            raise GitError("did not finish", kind="timeout")

        with self.assertRaisesRegex(review_runtime.RuntimeContractError, r"^git fetch failed in r: did not finish$"):
            review_runtime.git_in(Path("r"), run, "-c", "a=b", "fetch")


class WholeAnswerTests(unittest.TestCase):
    def test_git_s_answer_is_returned_whole_so_a_listed_name_keeps_its_leading_space(self) -> None:
        listing = " lead.py\0trail.py \0"  # a --name-only -z listing whose names begin and end with a space

        def run(command: Sequence[str], timeout: float) -> GitResult:
            return GitResult(0, listing, "")

        self.assertEqual(listing, review_runtime._run_git(Path("r"), run, "ls-tree", "--name-only", "-z", "HEAD"))


def check_run(identity: int, conclusion: str | None, **fields: Any) -> dict[str, Any]:
    """A check run as GitHubClient.list_check_runs gives it."""
    return {
        "id": identity,
        "name": f"check {identity}",
        "status": "completed" if conclusion else "in_progress",
        "conclusion": conclusion,
        "url": f"https://github.com/example/one/runs/{identity}",
        "title": "",
        "summary": "",
        "annotations": 0,
        **fields,
    }


def other_check(kind: str, name: str, conclusion: str | None, **fields: Any) -> dict[str, Any]:
    """A commit status or a workflow without a check run, as GitHubClient.list_checks_without_runs gives it."""
    return {**check_run(0, conclusion, **fields), "id": None, "kind": kind, "name": name}


class CiResultsFileTests(unittest.TestCase):
    @staticmethod
    def account(runs: list[dict[str, Any]], others: list[dict[str, Any]], **read: Any) -> dict[str, Any]:
        """The account of a head with these check runs and these checks without one."""
        given = {"runs": runs, "total": len(runs), "annotations": {}, "others": others, **read}
        return dict(review_runtime.given_ci_results(given)[1])

    def test_a_check_without_a_run_counts_as_one_and_a_failing_one_takes_the_next_id(self) -> None:
        workflow = other_check("workflow", "Build", "startup_failure")
        status = other_check("status", "ci/build", "failure")
        success = check_run(1, "success")
        for runs, others, state, failing in (
            ([], [], "none", []),
            ([success], [workflow], "failing", ["Build"]),
            ([], [workflow], "failing", ["Build"]),
            ([check_run(2, "failure")], [status, workflow], "failing", ["check 2", "ci/build", "Build"]),
            ([success], [other_check("workflow", "Build", None)], "pending", []),
            ([success], [other_check("workflow", "Build", "cancelled")], "pending", []),
            ([], [other_check("status", "ci/build", "success")], "passing", []),
        ):
            with self.subTest(state=state, failing=failing):
                account = self.account(runs, others)
                self.assertEqual(state, account["state"])
                self.assertEqual(failing, [run["name"] for run in account["failing"]])
                self.assertEqual([f"K{n}" for n, _ in enumerate(failing, 1)], [run["id"] for run in account["failing"]])
                self.assertEqual((len(runs) + len(others),) * 2, (account["total"], account["read"]))

    def test_a_status_that_says_what_the_check_run_of_its_name_says_is_the_same_check(self) -> None:
        # A service that reports both: one failure is one entry, and two that disagree are both kept, so neither hides
        # the other. A workflow is no copy of a check run whose job happens to have its name.
        for conclusion, twin, kept in (
            ("failure", "failure", 1),
            ("timed_out", "failure", 1),
            (None, None, 1),
            ("skipped", "success", 1),
            ("success", "failure", 2),
            ("failure", "success", 2),
            ("success", None, 2),
            ("cancelled", "success", 2),
        ):
            with self.subTest(run=conclusion, status=twin):
                run = check_run(1, conclusion, name="ci/build")
                account = self.account([run], [other_check("status", "ci/build", twin)])
                self.assertEqual((kept, kept), (account["total"], account["read"]))
                failed = "failure" in (conclusion, twin) or conclusion == "timed_out"
                self.assertEqual(int(failed), len(account["failing"]))
        run = check_run(1, "failure", name="Build")
        self.assertEqual(2, len(self.account([run], [other_check("workflow", "Build", "startup_failure")])["failing"]))

    def test_the_name_of_a_status_or_a_workflow_is_bounded_as_a_run_s_is(self) -> None:
        name = "x" * (review_runtime.CI_TEXT_CHARACTERS + 1)
        for kind in ("status", "workflow"):
            for conclusion, listed in (("failure", "failing"), (None, "pending"), ("cancelled", "cancelled")):
                with self.subTest(kind=kind, conclusion=conclusion):
                    [held] = self.account([], [other_check(kind, name, conclusion)])[listed]
                    self.assertEqual(name[:-1], held["name"] if listed == "failing" else held)

    def test_an_older_run_s_failed_job_stays_beside_the_newest_run_that_waits(self) -> None:
        account = self.account([check_run(1, "failure")], [other_check("workflow", "Build", None)])
        self.assertEqual(("failing", ["Build"]), (account["state"], account["pending"]))

    def test_a_read_that_leaves_checks_out_is_never_passing_and_keeps_each_failure_the_other_found(self) -> None:
        success = check_run(1, "success")
        failed = other_check("workflow", "Build", "startup_failure")
        refused = "the commit statuses and workflows could not be read: HTTP 502"
        for runs, others, read, state, reason in (
            ([success], [], {"others_error": "HTTP 502"}, "unread", refused),
            ([], [], {"others_error": "HTTP 502"}, "unread", refused),
            ([check_run(2, "failure")], [], {"others_error": "HTTP 502"}, "failing", None),
            ([], [failed], {"error": "HTTP 403"}, "failing", None),
            ([], [], {"error": "HTTP 403"}, "unread", "the check runs could not be read: HTTP 403"),
            (
                [],
                [],
                {"error": "HTTP 403", "others_error": "HTTP 502"},
                "unread",
                "the check runs could not be read: HTTP 403",
            ),
            (
                [success],
                [],
                {"others_unread": 20},
                "unread",
                "GitHub lists 21 checks at the head and the review read the first 1, none failing; the rest were "
                "not read",
            ),
        ):
            with self.subTest(state=state, read=read):
                account = self.account(runs, others, **read)
                self.assertEqual((state, reason), (account["state"], account.get("reason")))
                # A refused listing counts as one check not read, so no count says each was.
                unread = read.get("others_unread", ("error" in read) + ("others_error" in read))
                self.assertEqual(len(runs) + len(others), account["read"])
                self.assertEqual(account["read"] + unread, account["total"])

    def given(
        self,
        runs: list[dict[str, Any]],
        total: int | None = None,
        annotations: dict[str, list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        read = {"runs": runs, "total": len(runs) if total is None else total, "annotations": annotations or {}}
        given, account = review_runtime.given_ci_results(read)
        self.assertEqual(
            {key: value for key, value in given.items() if key != "failing"},
            {key: value for key, value in account.items() if key != "failing"},
        )
        self.assertEqual(
            [{key: run[key] for key in ("id", "name", "conclusion", "url")} for run in given["failing"]],
            account["failing"],
            "the account names each failing run as the file does, without its output",
        )
        return given

    def test_each_state_is_read_from_the_runs_never_as_passing_unless_every_run_finished_clean(self) -> None:
        success, neutral, skipped = check_run(1, "success"), check_run(2, "neutral"), check_run(3, "skipped")
        for runs, total, state in (
            ([], 0, "none"),
            ([success, neutral, skipped], None, "passing"),
            ([success, check_run(4, None)], None, "pending"),
            ([success, check_run(5, "cancelled")], None, "pending"),
            ([success, check_run(6, "failure"), check_run(7, None)], None, "failing"),
            ([success], 150, "unread"),
            ([success, check_run(8, "timed_out")], 150, "failing"),
            # GitHub marks a run it left incomplete for 14 days stale; a completed run without a conclusion is no
            # finished run either. Neither is a pass.
            ([success, {**check_run(9, "stale"), "status": "completed"}], None, "pending"),
            ([success, {**check_run(10, None), "status": "completed"}], None, "pending"),
        ):
            with self.subTest(state=state, runs=[run["conclusion"] for run in runs], total=total):
                self.assertEqual(state, self.given(runs, total)["state"])

    def test_a_failing_run_is_one_of_the_failing_conclusions_and_a_cancelled_one_is_named_without_one(self) -> None:
        runs = [
            check_run(identity, conclusion)
            for identity, conclusion in enumerate(
                ("failure", "timed_out", "action_required", "startup_failure", "cancelled", "stale", None), start=1
            )
        ]
        given = self.given(runs)
        self.assertEqual(
            [("K1", "check 1"), ("K2", "check 2"), ("K3", "check 3"), ("K4", "check 4")],
            [(run["id"], run["name"]) for run in given["failing"]],
        )
        self.assertEqual(["check 5"], given["cancelled"])
        self.assertEqual(["check 6", "check 7"], given["pending"], "a stale run has not finished either")
        self.assertEqual((7, 7), (given["total"], given["read"]))

    def test_the_bounds_are_the_ones_the_contract_states(self) -> None:
        # docs/code-review-operations-contract.md states each, so each is pinned to its literal, not to itself.
        self.assertEqual(
            (10, 50, 20, 200, 2000, 500, 500, "(blank name)"),
            (
                review_runtime.CI_FAILING_GIVEN,
                review_runtime.CI_ANNOTATIONS_READ,
                review_runtime.CI_ANNOTATIONS_GIVEN,
                review_runtime.CI_TEXT_CHARACTERS,
                review_runtime.CI_SUMMARY_CHARACTERS,
                review_runtime.CI_MESSAGE_CHARACTERS,
                review_runtime.CI_REASON_CHARACTERS,
                review_runtime.CI_BLANK_NAME,
            ),
        )

    def test_a_text_exactly_at_its_bound_is_given_whole_and_not_called_cut(self) -> None:
        annotation = {"path": "a.py", "line": 3, "level": "failure", "title": "t", "message": "m" * 500}
        run = check_run(7, "failure", title="T" * 200, summary="s" * 2000, annotations=1)
        [failing] = self.given([run], annotations={"7": [annotation]})["failing"]
        self.assertEqual((False, False), (failing["title_cut"], failing["summary_cut"]))
        self.assertEqual(
            [{"path": "a.py", "line": 3, "title": "t", "message_lines": ["m" * 300, "m" * 200], "message_cut": False}],
            failing["annotations"],
        )

    def test_a_stale_or_conclusionless_run_is_named_as_not_finished(self) -> None:
        stale = {**check_run(1, "stale"), "status": "completed"}
        empty = {**check_run(2, None), "status": "completed"}
        given = self.given([stale, empty, check_run(3, "success")])
        self.assertEqual(["check 1", "check 2"], given["pending"])
        self.assertEqual([], given["cancelled"])

    def test_a_run_whose_annotations_could_not_be_read_keeps_its_place_and_says_why(self) -> None:
        runs = [check_run(1, "failure", annotations=3), check_run(2, "failure", annotations=1)]
        read = {
            "runs": runs,
            "total": 2,
            "annotations": {"2": [{"path": "a.py", "line": 1, "level": "failure", "title": "", "message": "m"}]},
            "annotation_errors": {"1": "HTTP 502: Bad Gateway\nretry later"},
        }
        given, account = review_runtime.given_ci_results(read)
        self.assertEqual(("failing", ["K1", "K2"]), (account["state"], [run["id"] for run in account["failing"]]))
        first, second = given["failing"]
        self.assertEqual("annotations not read: HTTP 502: Bad Gateway retry later", first["annotations_unread"])
        self.assertEqual(([], 0, 3), (first["annotations"], first["annotations_read"], first["annotations_total"]))
        self.assertNotIn("annotations_unread", second)
        self.assertEqual((1, 1), (len(second["annotations"]), second["failures_total"]))

    def test_a_run_left_unread_past_the_page_says_so_and_is_never_passing(self) -> None:
        given = self.given([check_run(1, "success")], 140)
        self.assertEqual(
            "GitHub lists 140 checks at the head and the review read the first 1, none failing; the rest were not read",
            given["reason"],
        )

    def test_a_failed_read_is_unread_with_its_reason_on_one_bounded_line(self) -> None:
        given, account = review_runtime.given_ci_results({"error": "HTTP 403: Resource not accessible\n" + "x" * 900})
        self.assertEqual(given, account)
        self.assertEqual("unread", account["state"])
        self.assertEqual(
            (1, 0, [], [], []), tuple(account[key] for key in ("total", "read", "failing", "pending", "cancelled"))
        )
        self.assertTrue(
            account["reason"].startswith("the check runs could not be read: HTTP 403: Resource not accessible x")
        )
        self.assertNotIn("\n", account["reason"])
        self.assertEqual(
            len("the check runs could not be read: ") + review_runtime.CI_REASON_CHARACTERS, len(account["reason"])
        )

    def test_each_text_ci_wrote_is_bounded_says_it_was_cut_and_keeps_only_failure_annotations(self) -> None:
        limits = review_runtime
        annotation = {"path": "app/x.py", "line": 4, "level": "failure", "title": "t", "message": "m"}
        run = check_run(
            7,
            "failure",
            name="n" * (limits.CI_TEXT_CHARACTERS + 1),
            title="T" * (limits.CI_TEXT_CHARACTERS + 1),
            summary="line one\n" + "s" * limits.CI_SUMMARY_CHARACTERS,
            annotations=30,
        )
        annotations = [
            {**annotation, "level": "warning"},
            {**annotation, "message": "\ud800" + "m" * limits.CI_MESSAGE_CHARACTERS},
            *[annotation] * (limits.CI_ANNOTATIONS_GIVEN + 5),
        ]
        [failing] = self.given([run], annotations={"7": annotations})["failing"]
        self.assertEqual("n" * limits.CI_TEXT_CHARACTERS, failing["name"])
        self.assertEqual(("T" * limits.CI_TEXT_CHARACTERS, True), (failing["title"], failing["title_cut"]))
        self.assertTrue(failing["summary_cut"])
        self.assertEqual("line one", failing["summary_lines"][0])
        self.assertEqual(limits.CI_SUMMARY_CHARACTERS, sum(len(line) for line in failing["summary_lines"]) + 1)
        self.assertEqual(limits.CI_ANNOTATIONS_GIVEN, len(failing["annotations"]))
        first = failing["annotations"][0]
        self.assertEqual("�" + "m" * (limits.CI_MESSAGE_CHARACTERS - 1), "".join(first["message_lines"]))
        self.assertTrue(first["message_cut"])
        self.assertFalse(failing["annotations"][1]["message_cut"])
        self.assertEqual((30, 27), (failing["annotations_total"], failing["annotations_read"]))
        self.assertEqual(26, failing["failures_total"], "the cut list says how many failure annotations it left out")

    def test_only_the_first_failing_runs_are_given_their_output_and_every_one_is_named(self) -> None:
        runs = [check_run(identity, "failure") for identity in range(1, review_runtime.CI_FAILING_GIVEN + 3)]
        failing = self.given(runs)["failing"]
        self.assertEqual(review_runtime.CI_FAILING_GIVEN + 2, len(failing))
        self.assertIn("summary_lines", failing[review_runtime.CI_FAILING_GIVEN - 1])
        self.assertEqual(
            {
                "id": f"K{review_runtime.CI_FAILING_GIVEN + 1}",
                "name": f"check {review_runtime.CI_FAILING_GIVEN + 1}",
                "conclusion": "failure",
                "url": f"https://github.com/example/one/runs/{review_runtime.CI_FAILING_GIVEN + 1}",
                "output": f"not given: the file gives the output of the first {review_runtime.CI_FAILING_GIVEN} "
                "failing checks",
            },
            failing[review_runtime.CI_FAILING_GIVEN],
        )


class ClosingIssuesFileTests(unittest.TestCase):
    def test_an_issue_of_another_repository_keeps_its_name_and_state_and_none_of_its_text(self) -> None:
        issue = {"repository": "other/two", "number": 2, "state": "OPEN", "title": "Secret", "body": "Hidden body"}
        given, account = review_runtime.given_closing_issues([issue], 1, "example/one")
        self.assertEqual(
            {
                "total": 1,
                "issues": [
                    {
                        "repository": "other/two",
                        "number": 2,
                        "state": "OPEN",
                        "text": "not given: the issue is in another repository",
                    }
                ],
            },
            given,
        )
        self.assertEqual(
            {
                "total": 1,
                "issues": [
                    {
                        "repository": "other/two",
                        "number": 2,
                        "state": "OPEN",
                        "same_repository": False,
                        "body_characters": 0,
                        "body_given": 0,
                    }
                ],
            },
            account,
        )

    def test_a_lone_surrogate_in_a_title_becomes_the_replacement_character(self) -> None:
        issue = {"repository": "example/one", "number": 3, "state": "OPEN", "title": "Fix \ud800 here", "body": "B"}
        given, _ = review_runtime.given_closing_issues([issue], 1, "Example/One")
        [entry] = given["issues"]
        self.assertEqual("Fix � here", entry["title"])
        # The file is written as UTF-8, which a lone surrogate could not be.
        json.dumps(given, ensure_ascii=False).encode("utf-8")


class AdapterRequestPathTests(unittest.TestCase):
    def request(self, *, body: Path | None = None, closing: Path | None = None) -> review_runtime.AdapterRequest:
        return build_adapter_request(
            mode="initial",
            repository="example/one",
            pull_number=12,
            base_ref="main",
            base_sha="a" * 40,
            head_sha="b" * 40,
            title="Fixture",
            url="https://github.com/example/one/pull/12",
            diff_path=self.diff,
            source_snapshot_root=self.root / "snapshot",
            body=(body, 5) if body is not None else None,
            closing_issues=(closing, {"total": 0, "issues": []}) if closing is not None else None,
        )

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.diff = self.root / "diff.patch"
        self.diff.write_text("diff --git a/a b/a\n", encoding="utf-8")
        self.present = self.root / "present.md"
        self.present.write_text("text\n", encoding="utf-8")

    def test_a_relative_body_or_closing_issues_path_is_refused_naming_which(self) -> None:
        # Every file is taken as present, so only the path's being relative can refuse it.
        relative = Path("present.md")
        for name, given in (("body", {"body": relative}), ("closing_issues", {"closing": relative})):
            with (
                self.subTest(name=name),
                mock.patch.object(file_presence, "require"),
                self.assertRaises(RuntimeContractError) as refused,
            ):
                self.request(**given)
            self.assertEqual(f"{name} must name an existing absolute file", str(refused.exception))

    def test_a_body_or_closing_issues_path_that_names_no_file_is_refused_naming_which(self) -> None:
        missing = self.root / "missing.md"
        for name, given in (("body", {"body": missing}), ("closing_issues", {"closing": missing})):
            with self.subTest(name=name), self.assertRaises(RuntimeContractError) as refused:
                self.request(**given)
            self.assertEqual(f"{name} must name an existing absolute file", str(refused.exception))

    def test_an_absolute_present_body_and_closing_issues_file_pass_the_check(self) -> None:
        # Past the path check the snapshot is verified, and the fixture has none: reaching that refusal shows the
        # paths were accepted.
        with self.assertRaisesRegex(RuntimeContractError, "snapshot") as refused:
            self.request(body=self.present, closing=self.present)
        self.assertNotIn("must name an existing absolute file", str(refused.exception))

    def test_the_written_request_holds_each_optional_pull_request_field_only_when_given(self) -> None:
        # The request file for every combination of the optional head branch, description, and closing issues, byte
        # for byte, so a change to how the envelope is built cannot add, drop, or alter what a reviewer is given.
        account = {"total": 1, "issues": [{"repository": "example/one", "number": 3, "state": "OPEN"}]}
        present = str(self.present)
        optional: list[tuple[dict[str, Any], dict[str, Any]]] = [
            ({"head_ref": "feature/x"}, {"head_ref": "feature/x"}),
            ({"body": (self.present, 5)}, {"body_file": present, "body_characters": 5, "body_given": 5}),
            (
                {"closing_issues": (self.present, account)},
                {"closing_issues": {"file": present, "total": 1, "issues": account["issues"]}},
            ),
        ]
        written = self.root / "request.json"
        for chosen in itertools.product((False, True), repeat=len(optional)):
            arguments: dict[str, Any] = {}
            fields: dict[str, Any] = {}
            for (given, expected), included in zip(optional, chosen, strict=True):
                if included:
                    arguments.update(given)
                    fields.update(expected)
            with (
                self.subTest(given=sorted(arguments)),
                mock.patch.object(review_runtime, "verify_source_snapshot", return_value={"excluded_paths": {}}),
            ):
                review_runtime.write_adapter_request(written, self.request_with(**arguments))
                expected_request = {
                    "protocol_version": 1,
                    "mode": "initial",
                    "repository": "example/one",
                    "pull_number": 12,
                    "pull_request": {
                        "title": "Fixture",
                        "url": "https://github.com/example/one/pull/12",
                        "base_ref": "main",
                        "base_sha": "a" * 40,
                        "head_sha": "b" * 40,
                        **fields,
                    },
                    "diff_path": str(self.diff),
                    "source_snapshot": {
                        "root": str(self.root / "snapshot"),
                        "manifest_path": str(self.root / "snapshot" / "source-snapshot.json"),
                        "source_commit": "b" * 40,
                    },
                    "prior_findings": [],
                    "github_comments": [],
                    "coverage": {"unavailable_sources": [], "unreviewed_files": {}},
                }
                self.assertEqual(
                    json.dumps(expected_request, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
                    written.read_text(encoding="utf-8"),
                )

    def request_with(self, **optional: Any) -> review_runtime.AdapterRequest:
        return build_adapter_request(
            mode="initial",
            repository="example/one",
            pull_number=12,
            base_ref="main",
            base_sha="a" * 40,
            head_sha="b" * 40,
            title="Fixture",
            url="https://github.com/example/one/pull/12",
            diff_path=self.diff,
            source_snapshot_root=self.root / "snapshot",
            **optional,
        )
