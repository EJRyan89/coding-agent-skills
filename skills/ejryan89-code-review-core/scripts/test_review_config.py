"""The review_config.py command line: a result line and exit 0, a FAILED line on stdout and exit 1, usage exit 2."""

from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import file_presence
import review_config
import review_flags
import review_io
import review_records
import review_run
import skill_roots
from executable_locator import RelativeEnvironmentPath
from flat_text import flat_text
from git_client import GitError, GitResult
from process_identity import ProcessStatus
from review_config import (
    ConfigurationError,
    ConfigurationFieldError,
    config_lock,
    default_manifest_path,
    load_config,
    resolve_repositories,
    validate_config,
    write_config,
)
from review_io import PersistenceError
from review_state import default_state_path
from test_atomic_file import BACK_OFF, hidden_for_a_moment
from test_file_lock import writers_opened
from test_review_config_validation import ABSOLUTE_PATH, CONTAINER_CASES, UNPRINTABLE_PATH, _config, native
from test_review_io import UNPARSEABLE_JSON, assert_locks_folder_judged
from test_review_record_validation import ROOT_ADAPTER
from test_review_record_validation import _record as record_fixture
from test_review_records import field_pattern
from test_review_runtime import CUT_REASON, LONG_OUTPUT

SCRIPT_DIRECTORY = Path(__file__).resolve().parent


def valid_config() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "default_repository_set": "primary",
        "repository_sets": {"primary": ["Example/One"]},
        "repositories": {
            "example/one": {
                "reviewer": {
                    "id": "generic",
                    "protocol_version": 1,
                    "trusted_ref": None,
                    "scope": "generic",
                    "manifest_path": None,
                },
                "checkout_path": native("C:\\Repos\\One"),
            }
        },
        "archive_root": native("C:\\Reviews\\Archive"),
        "local_mirror_root": native("C:\\Reviews\\Mirror"),
        "summary_root": native("C:\\Reviews\\Summaries"),
        "dashboard_file": native("C:\\Reviews\\Dashboard.md"),
        "github_login": "reviewer",
        "runtime": "auto",
        "verdict_policy": {"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3},
        "dashboard": {},
    }


class ConfigurationReplacedForAMomentTests(unittest.TestCase):
    """The configuration, which `review_config.py write` and update-pr-dashboard's changes replace through atomic_file
    while another run loads it, read while Windows hides its name for a moment. Holds on every platform, by injected
    absences."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "config.json"

    def test_a_configuration_hidden_for_a_while_is_loaded_after_short_waits(self) -> None:
        expected = write_config(valid_config(), self.path)
        for tries in (1, 5):
            with self.subTest(tries=tries):
                with hidden_for_a_moment(self.path, tries) as waits:
                    self.assertEqual(expected, load_config(self.path))
                self.assertEqual(BACK_OFF[:tries], waits)

    def test_a_configuration_that_repeats_a_key_is_refused_naming_the_key(self) -> None:
        # The maintainer's own file: the refusal names the key, so it can be found and fixed.
        self.path.write_text('{"runtime": "auto", "runtime": "codex"}', encoding="utf-8")
        with self.assertRaises(ConfigurationError) as raised:
            load_config(self.path)
        self.assertEqual(
            f"Cannot read valid JSON from {self.path}: the JSON repeats the key 'runtime' in one object",
            str(raised.exception),
        )

    def test_a_configuration_missing_throughout_fails_once_the_back_off_is_spent(self) -> None:
        # The admitted form: a configuration no one wrote is refused, naming the path, as it was before.
        with (
            hidden_for_a_moment(self.path, None) as waits,
            self.assertRaisesRegex(
                ConfigurationError, rf"\ACannot read valid JSON from {re.escape(str(self.path))}: \[Errno 2\] "
            ),
        ):
            load_config(self.path)
        self.assertEqual(BACK_OFF, waits)


class ConfigurationLockTests(unittest.TestCase):
    """`write_config` replaces the whole file under the lock every change to part of it reads and writes under."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "review config"
        self.root.mkdir()
        self.path = self.root / "config.json"

    def test_a_write_waits_for_the_change_that_holds_the_lock_and_then_stands(self) -> None:
        write_config(valid_config(), self.path)
        held, waits = config_lock(self.path), list[float]()

        def release(seconds: float) -> None:
            waits.append(seconds)
            if len(waits) == 1:
                self.path.write_bytes(b"the change of the run that held the lock")
                held.__exit__(None, None, None)

        held.__enter__()
        # Without the probe, whose own wait for its command would sleep too, the only sleep is the lock's.
        with (
            mock.patch.object(review_io, "process_status", return_value=ProcessStatus(True, None)),
            mock.patch.object(time, "sleep", release),
        ):
            written = write_config({**valid_config(), "github_login": "later"}, self.path)
        self.assertEqual(1, len(waits))
        self.assertEqual("later", written["github_login"])
        self.assertEqual(written, load_config(self.path))

    def test_a_write_makes_the_folder_of_a_first_configuration(self) -> None:
        path = self.root / "not made" / "yet" / "config.json"
        self.assertEqual(write_config(valid_config(), path), load_config(path))

    def test_a_write_refused_over_a_read_only_file_leaves_its_folder_as_it_was(self) -> None:
        self.path.write_text(json.dumps(valid_config()), encoding="utf-8")
        self.path.chmod(0o444)
        self.addCleanup(self.path.chmod, 0o644)
        with self.assertRaisesRegex(PersistenceError, "^Cannot atomically replace .*read-only"):
            write_config(valid_config(), self.path)
        self.assertEqual([self.path], list(self.root.iterdir()))


class ConfigCommandTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "review config"
        self.root.mkdir()

    def run_main(self, *arguments: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = review_config._main(list(arguments))
        return code, out.getvalue(), err.getvalue()

    def write_json(self, name: str, value: object) -> Path:
        path = self.root / name
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def test_validate_names_the_config_it_accepted(self) -> None:
        path = self.write_json("config.json", valid_config())
        self.assertEqual((0, f"VALID {path}\n", ""), self.run_main("validate", str(path)))

    def test_validate_defaults_to_the_configured_path(self) -> None:
        path = self.write_json("config.json", valid_config())
        with mock.patch.dict(os.environ, {"CODE_REVIEW_CONFIG": str(path)}):
            self.assertEqual((0, f"VALID {path}\n", ""), self.run_main("validate"))

    def test_an_invalid_config_is_a_failed_line_on_stdout(self) -> None:
        path = self.write_json("config.json", {**valid_config(), "schema_version": 2})
        self.assertEqual(
            (1, "FAILED Unsupported future config schema version: 2\n", ""), self.run_main("validate", str(path))
        )

    def test_a_failure_holding_a_line_break_is_one_failed_line(self) -> None:
        # An OSError's text names the path it could not read, which may hold a line break of its own.
        path = self.write_json("config.json", valid_config())
        refusal = ConfigurationError("Cannot read\nVALID elsewhere\u2028at\tall")
        with mock.patch.object(review_config, "load_config", side_effect=refusal):
            self.assertEqual(
                (1, "FAILED Cannot read VALID elsewhere at all\n", ""), self.run_main("validate", str(path))
            )

    def test_a_missing_config_is_a_failed_line_on_stdout(self) -> None:
        path = self.root / "absent.json"
        code, out, err = self.run_main("validate", str(path))
        self.assertEqual((1, ""), (code, err))
        self.assertTrue(out.startswith(f"FAILED Cannot read valid JSON from {path}: "), out)
        self.assertEqual(1, len(out.splitlines()), out)

    @unittest.skipIf(sys.platform == "win32", "Windows has no FIFO a folder can hold")
    def test_a_fifo_in_the_config_s_place_is_a_failed_line_not_a_hang(self) -> None:
        path = self.root / "config.json"
        os.mkfifo(path)  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo
        with writers_opened(path) as opened:
            code, out, err = self.run_main("validate", str(path))
        self.assertEqual((1, "", []), (code, err, opened))
        self.assertTrue(out.startswith(f"FAILED Cannot read valid JSON from {path}: "), out)
        self.assertIn("not a file", out)

    @unittest.skipIf(sys.platform == "win32", "Windows has no FIFO a folder can hold")
    def test_a_fifo_in_the_write_input_s_place_is_a_failed_line_not_a_hang(self) -> None:
        candidate, output = self.root / "candidate.json", self.root / "written.json"
        os.mkfifo(candidate)  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo
        with writers_opened(candidate) as opened:
            code, out, err = self.run_main("write", str(candidate), "--output", str(output))
        self.assertEqual((1, "", []), (code, err, opened))
        self.assertTrue(out.startswith("FAILED "), out)
        self.assertIn("not a file", out)
        self.assertFalse(output.exists())

    def test_container_fields_fail_validate_and_write_without_changing_files(self) -> None:
        script = str(SCRIPT_DIRECTORY / "review_config.py")
        output = self.write_json("output.json", valid_config())
        before = output.read_bytes()
        for name, mutation, _error, message in CONTAINER_CASES:
            with self.subTest(name=name):
                candidate = self.write_json("candidate.json", mutation(_config()))
                original = candidate.read_bytes()
                for arguments in (
                    ("validate", str(candidate)),
                    ("write", str(candidate), "--output", str(output)),
                ):
                    with self.subTest(command=arguments[0]):
                        result = subprocess.run(
                            [sys.executable, "-B", script, *arguments],
                            capture_output=True,
                            text=True,
                            encoding="utf-8",
                            check=False,
                        )
                        self.assertEqual(
                            (1, f"FAILED {message}\n", ""), (result.returncode, result.stdout, result.stderr)
                        )
                        self.assertEqual(before, output.read_bytes())
                        self.assertEqual(original, candidate.read_bytes())

    def skills_directories(self) -> tuple[Path, Path, Path]:
        """The running skills' own directory and the two the deployer owns, each a folder of this test's."""
        own, deployed, adapters = (self.root / name for name in ("source skills", "claude skills", "agents skills"))
        for patcher in (
            mock.patch.object(skill_roots, "SKILLS_ROOT", own),
            mock.patch.object(skill_roots, "deployed_skill_roots", return_value=(deployed, adapters)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        return own, deployed, adapters

    def test_write_refuses_an_output_inside_a_skills_directory_and_writes_nothing(self) -> None:
        candidate = self.write_json("candidate.json", valid_config())
        for root in self.skills_directories():
            output = root / "review-prs" / "config.json"
            with self.subTest(root=root):
                self.assertEqual(
                    (
                        1,
                        f"FAILED {output} is inside the skills directory {root}; write the configuration outside "
                        "every skills directory\n",
                        "",
                    ),
                    self.run_main("write", str(candidate), "--output", str(output)),
                )
                self.assertFalse(root.exists())

    def test_write_refuses_an_output_a_line_cannot_print_as_it_is_and_writes_nothing(self) -> None:
        # The WROTE line prints the configuration's path, so one the line would change names another file.
        candidate = self.write_json("candidate.json", valid_config())
        names = ["zero" + chr(0x200D) + "width.json", "hangul" + chr(0x3164) + "filler.json"]
        if sys.platform != "win32":  # Windows names no file that holds a tab or ends in a space.
            names += ["tab" + chr(9) + "config.json", "trailing.json "]
        for name in names:
            output = self.root / "out" / name
            with self.subTest(name=ascii(name)):
                self.assertEqual(
                    (
                        1,
                        f"FAILED {flat_text(repr(str(output)))} holds a character a line shows only as a space or an"
                        " escape, or ends in whitespace a line drops, so the WROTE line would name another file; write"
                        " the configuration to a path that prints as it is\n",
                        "",
                    ),
                    self.run_main("write", str(candidate), "--output", str(output)),
                )
                self.assertFalse(output.parent.exists())

    def test_a_configured_folder_or_file_inside_a_skills_directory_is_refused_by_validate_and_write(self) -> None:
        output = self.root / "config.json"
        for root in self.skills_directories():
            for field in ("archive_root", "local_mirror_root", "summary_root", "dashboard_file"):
                inside = str(root / "review-prs" / field)
                candidate = self.write_json("candidate.json", {**valid_config(), field: inside})
                refusal = f"FAILED {field} {inside} is inside the skills directory {root}; configure another\n"
                with self.subTest(root=root, field=field):
                    self.assertEqual((1, refusal, ""), self.run_main("validate", str(candidate)))
                    self.assertEqual((1, refusal, ""), self.run_main("write", str(candidate), "--output", str(output)))
                    self.assertFalse(output.exists())
                    self.assertFalse(root.exists())

    def test_a_configured_path_is_refused_where_no_skills_directory_can_be_found(self) -> None:
        candidate = self.write_json("candidate.json", valid_config())
        unfound = RelativeEnvironmentPath("HOME", "home")
        with mock.patch.object(skill_roots, "deployed_skill_roots", side_effect=unfound):
            code, out, err = self.run_main("validate", str(candidate))
        self.assertEqual((1, ""), (code, err))
        self.assertTrue(out.startswith("FAILED archive_root cannot be checked against the skills directories: "), out)

    def test_write_names_the_config_it_wrote(self) -> None:
        candidate = self.write_json("candidate.json", valid_config())
        output = self.root / "config.json"
        self.assertEqual((0, f"WROTE {output}\n", ""), self.run_main("write", str(candidate), "--output", str(output)))
        written = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(["example/one"], written["repository_sets"]["primary"], "it writes the normalized config")

    def test_write_reads_a_candidate_after_a_byte_order_mark(self) -> None:
        # An editor on Windows may save the candidate with a UTF-8 byte-order mark, which the reader skips.
        candidate = self.root / "candidate.json"
        candidate.write_bytes(b"\xef\xbb\xbf" + json.dumps(valid_config()).encode("utf-8"))
        output = self.root / "config.json"
        self.assertEqual((0, f"WROTE {output}\n", ""), self.run_main("write", str(candidate), "--output", str(output)))

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_write_replaces_the_file_a_linked_configuration_leads_to_and_keeps_the_link(self) -> None:
        # update-pr-dashboard's configuration changes write the same file through the link, so both keep it one file.
        candidate = self.write_json("candidate.json", valid_config())
        kept = self.root / "dotfiles" / "code-review.json"
        kept.parent.mkdir()
        kept.write_text(json.dumps({**valid_config(), "github_login": "earlier"}), encoding="utf-8")
        kept.chmod(0o640)
        output = self.root / "config.json"
        output.symlink_to(kept)
        self.assertEqual((0, f"WROTE {output}\n", ""), self.run_main("write", str(candidate), "--output", str(output)))
        self.assertEqual("reviewer", json.loads(kept.read_text(encoding="utf-8"))["github_login"])
        self.assertEqual(0o640, stat.S_IMODE(kept.stat().st_mode))
        self.assertTrue(output.is_symlink())

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_write_refuses_a_link_to_nothing_and_keeps_the_link(self) -> None:
        candidate = self.write_json("candidate.json", valid_config())
        output = self.root / "config.json"
        output.symlink_to(self.root / "away" / "code-review.json")
        self.assertEqual(
            (
                1,
                f"FAILED [Errno {errno.ENOENT}] a link to a file that is not there; bring the file back, or remove the "
                f"link: '{output}'\n",
                "",
            ),
            self.run_main("write", str(candidate), "--output", str(output)),
        )
        self.assertEqual((True, False), (output.is_symlink(), (self.root / "away").exists()))

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_write_refuses_a_link_to_a_file_that_is_no_configuration_and_changes_nothing(self) -> None:
        # A checkout somebody else wrote may hold a link at the output's path to any file.
        candidate = self.write_json("candidate.json", valid_config())
        kept = self.root / "kept.txt"
        output = self.root / "config.json"
        output.symlink_to(kept)
        for content in ("kept\n", "", '{"schema_version": 3, "flags": []}\n'):
            with self.subTest(content=content):
                kept.write_text(content, encoding="utf-8")
                code, printed, errors = self.run_main("write", str(candidate), "--output", str(output))
                self.assertEqual((1, ""), (code, errors))
                self.assertTrue(
                    printed.startswith(f"FAILED {output} is a link to {kept.resolve()}, which is no configuration: "),
                    printed,
                )
                self.assertTrue(printed.endswith("; name that file itself to replace it\n"), printed)
                self.assertEqual((content, True), (kept.read_text(encoding="utf-8"), output.is_symlink()))
        code, printed, _ = self.run_main("write", str(candidate), "--output", str(kept))
        self.assertEqual((0, f"WROTE {kept}\n"), (code, printed))

    @unittest.skipIf(sys.platform == "win32", "a symbolic link needs a privilege on Windows")
    def test_write_refuses_a_link_to_a_folder_and_keeps_the_link(self) -> None:
        candidate = self.write_json("candidate.json", valid_config())
        folder = self.root / "dotfiles"
        folder.mkdir()
        output = self.root / "config.json"
        output.symlink_to(folder, target_is_directory=True)
        self.assertEqual(
            (1, f"FAILED [Errno {errno.EISDIR}] not a file: '{output}'\n", ""),
            self.run_main("write", str(candidate), "--output", str(output)),
        )
        self.assertEqual((True, []), (output.is_symlink(), list(folder.iterdir())))

    @unittest.skipIf(sys.platform == "win32", "a symbolic link needs a privilege on Windows")
    def test_write_refuses_an_output_that_leads_into_a_skills_directory_through_a_link(self) -> None:
        candidate = self.write_json("candidate.json", valid_config())
        root = self.skills_directories()[0]
        output = self.root / "config.json"
        output.symlink_to(root / "review-prs" / "config.json")
        code, printed, _ = self.run_main("write", str(candidate), "--output", str(output))
        self.assertEqual(1, code)
        self.assertIn("is inside the skills directory", printed)
        self.assertEqual((True, False), (output.is_symlink(), root.exists()))

    def test_write_judges_where_a_linked_locks_folder_leads(self) -> None:
        candidate = self.write_json("candidate.json", valid_config())
        output = self.root.resolve() / "checkout" / "config.json"
        output.parent.mkdir()

        def write() -> str:
            code, printed, _ = self.run_main("write", str(candidate), "--output", str(output))
            self.assertEqual("FAILED " if code else f"WROTE {output}\n", printed[:7] if code else printed)
            return printed if code else ""

        assert_locks_folder_judged(self, output.parent, write)

    def test_write_defaults_to_the_configured_path(self) -> None:
        candidate = self.write_json("candidate.json", valid_config())
        output = self.root / "default.json"
        with mock.patch.dict(os.environ, {"CODE_REVIEW_CONFIG": str(output)}):
            self.assertEqual((0, f"WROTE {output}\n", ""), self.run_main("write", str(candidate)))
        self.assertTrue(output.is_file())

    def test_write_refuses_an_invalid_candidate_and_writes_nothing(self) -> None:
        output = self.root / "config.json"
        broken = self.root / "broken.json"
        broken.write_text('{"schema_version": 1,', encoding="utf-8")
        undecodable = self.root / "undecodable.json"
        undecodable.write_bytes(b'{"github_login": "caf\xe9"}')
        cases: list[tuple[Path, str]] = [
            (
                self.write_json("invalid.json", {**valid_config(), "runtime": "nowhere"}),
                'config.runtime must be one of "auto", "claude-code", "codex", "copilot-cli", found string "nowhere"',
            ),
            (broken, "Expecting property name enclosed in double quotes"),
            (undecodable, "can't decode byte 0xe9"),
            (self.root / "absent.json", "absent.json"),
        ]
        for index, content in enumerate(UNPARSEABLE_JSON.values()):
            (unparseable := self.root / f"unparseable {index}.json").write_bytes(content)
            cases.append((unparseable, ""))  # its reason is the parser's own, which only has to end as a FAILED line
        for candidate, reason in cases:
            with self.subTest(candidate=candidate.name):
                code, out, err = self.run_main("write", str(candidate), "--output", str(output))
                self.assertEqual((1, ""), (code, err))
                self.assertTrue(out.startswith("FAILED "), out)
                self.assertIn(reason, out)
                self.assertEqual(1, len(out.splitlines()), out)
                self.assertFalse(output.exists())

    def test_arguments_argparse_rejects_are_usage_errors(self) -> None:
        for arguments in ([], ["write"], ["validate", "a.json", "b.json"], ["remove"]):
            with self.subTest(arguments=arguments), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as raised:
                    self.run_main(*arguments)
                self.assertEqual(2, raised.exception.code)

    def test_the_script_reports_through_its_exit_code_and_stdout(self) -> None:
        script = str(SCRIPT_DIRECTORY / "review_config.py")
        absent = self.root / "absent.json"

        def run(*arguments: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [sys.executable, "-B", script, *arguments],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )

        failed = run("validate", str(absent))
        self.assertEqual((1, ""), (failed.returncode, failed.stderr))
        self.assertTrue(failed.stdout.startswith(f"FAILED Cannot read valid JSON from {absent}: "), failed.stdout)
        path = self.write_json("config.json", valid_config())
        valid = run("validate", str(path))
        self.assertEqual((0, f"VALID {path}\n", ""), (valid.returncode, valid.stdout, valid.stderr))
        usage = run("validate", "a.json", "b.json")
        self.assertEqual((2, ""), (usage.returncode, usage.stdout))
        self.assertIn("usage:", usage.stderr)


MODEL_NAME_KEY = (
    "a key of config.model_names must be a non-empty trimmed single-line string of at most 200 characters, found"
)


class ConfigurationTests(unittest.TestCase):
    def test_model_names_map_model_identifiers_to_display_names(self) -> None:
        self.assertEqual({}, validate_config(valid_config())["model_names"])
        arn = "arn:aws:bedrock:us-east-1:111122223333:application-inference-profile/abc"
        config = validate_config({**valid_config(), "model_names": {arn: "  Opus 5.5 "}})
        self.assertEqual({arn: "Opus 5.5"}, config["model_names"])
        for value, message in (
            ([], "model_names must be an object"),
            ({"": "Opus"}, f"{MODEL_NAME_KEY} an empty string"),
            ({"a\nb": "Opus"}, f"{MODEL_NAME_KEY} a string of more than one line"),
            ({"m" * 201: "Opus"}, f"{MODEL_NAME_KEY} a string of 201 characters"),
            ({arn: ""}, f"model_names.{arn}"),
            ({arn: "Opus\n5"}, f"model_names.{arn}"),
            ({arn: "O" * 101}, f"model_names.{arn}"),
            ({arn: 5}, f"model_names.{arn}"),
        ):
            with self.subTest(value=value), self.assertRaisesRegex(ConfigurationError, re.escape(message)):
                validate_config({**valid_config(), "model_names": value})

    def test_config_normalizes_repository_keys_and_resolves_default(self) -> None:
        config = validate_config(valid_config())
        self.assertEqual(["example/one"], config["repository_sets"]["primary"])
        self.assertEqual(["example/one"], resolve_repositories(config))

    def test_explicit_empty_selection_fails_without_fallback(self) -> None:
        config = validate_config(valid_config())
        with self.assertRaisesRegex(ConfigurationError, "must not be empty"):
            resolve_repositories(config, explicit=[])

    def test_unknown_security_sensitive_field_fails(self) -> None:
        config = valid_config()
        config["command"] = "run-anything"
        with self.assertRaisesRegex(ConfigurationError, "unknown field"):
            validate_config(config)

    def test_an_unknown_runtime_and_a_future_schema_are_refused(self) -> None:
        config = valid_config()
        config["runtime"] = "mystery"
        with self.assertRaisesRegex(
            ConfigurationFieldError,
            '^config.runtime must be one of "auto", "claude-code", "codex", "copilot-cli", found string "mystery"$',
        ):
            validate_config(config)
        config = valid_config()
        config["schema_version"] = 99
        with self.assertRaisesRegex(ConfigurationError, "future"):
            validate_config(config)

    def test_repository_reviewer_requires_checkout_and_safe_manifest(self) -> None:
        config = valid_config()
        reviewer = config["repositories"]["example/one"]["reviewer"]
        reviewer.update({"id": "specialist", "scope": "repository", "manifest_path": "../adapter.json"})
        with self.assertRaisesRegex(ConfigurationError, "unsafe"):
            validate_config(config)
        reviewer["manifest_path"] = ".review/adapter.json"
        config["repositories"]["example/one"]["checkout_path"] = None
        with self.assertRaisesRegex(ConfigurationError, "checkout_path"):
            validate_config(config)

    def test_a_repository_reviewer_is_a_committed_manifest_or_a_skill_with_an_optional_local_manifest(self) -> None:
        def reviewer_config(**fields: object) -> dict[str, Any]:
            config = valid_config()
            config["repositories"]["example/one"]["reviewer"] = {
                "id": "team",
                "protocol_version": 1,
                "trusted_ref": None,
                "scope": "repository",
                **fields,
            }
            return config

        for fields in (
            {"manifest_path": ".review/adapter.json"},
            {"skill": ".claude/agents/review.md"},
            {"skill": ".claude/agents/review.md", "manifest": True},
            {"skill": ".claude/agents/review.md", "manifest": native("C:\\Reviewers\\one\\manifest.json")},
        ):
            with self.subTest(fields=fields):
                reviewer = validate_config(reviewer_config(**fields))["repositories"]["example/one"]["reviewer"]
                self.assertEqual(
                    {"manifest_path", "skill", "manifest"} & set(fields),
                    {key for key in ("manifest_path", "skill", "manifest") if reviewer[key] is not None},
                )
        for invalid, message in (
            ({}, "needs skill"),
            ({"manifest": True}, "needs skill"),
            ({"manifest_path": ".review/adapter.json", "skill": "review.md"}, "cannot also set skill or manifest"),
            ({"skill": "../outside.md"}, "skill is unsafe"),
            ({"skill": "review.md", "manifest": "relative/manifest.json"}, ABSOLUTE_PATH),
            (
                {"skill": "review.md", "manifest": False},
                field_pattern(
                    "config.repositories.example/one.reviewer.manifest",
                    "true, a non-empty string, or null",
                    "boolean false",
                ),
            ),
        ):
            with self.subTest(fields=invalid), self.assertRaisesRegex(ConfigurationError, message):
                validate_config(reviewer_config(**invalid))
        generic = valid_config()
        generic["repositories"]["example/one"]["reviewer"]["skill"] = "review.md"
        with self.assertRaisesRegex(ConfigurationError, "generic scope"):
            validate_config(generic)
        self.assertEqual(
            Path("C:/Config/reviewers/example/one/manifest.json"),
            default_manifest_path(Path("C:/Config/config.json"), "Example/One"),
        )

    def test_a_default_manifest_folder_windows_would_share_or_open_as_a_device_is_refused_by_name(self) -> None:
        # The folder an earlier release found a hand-written manifest in is named, never read.
        reviewers = Path("C:/Config/reviewers")
        for identity, folder, reason in (
            ("Owner/a.", reviewers / "owner" / "a.", "trims the trailing dots of 'a.'"),
            ("owner/NUL.js", reviewers / "owner" / "nul.js", "opens as a device 'nul.js'"),
            ("con/a", reviewers / "con" / "a", "opens as a device 'con'"),
        ):
            with self.subTest(identity=identity):
                with self.assertRaises(ConfigurationError) as refused:
                    default_manifest_path(Path("C:/Config/config.json"), identity)
                self.assertEqual(
                    f"Repository {identity.lower()} cannot have a folder of its own: Windows {reason}, so it is "
                    f"refused on every platform; {folder} is neither read nor written",
                    str(refused.exception),
                )

    def test_unread_source_lines_defaults_to_200_and_takes_a_positive_integer(self) -> None:
        self.assertEqual(200, validate_config(valid_config())["unread_source_lines"])
        self.assertEqual(1, validate_config({**valid_config(), "unread_source_lines": 1})["unread_source_lines"])
        for value, found in ((0, "integer 0"), (2.5, "number 2.5"), (None, "null"), ("200", "string")):
            with self.subTest(value=value), self.assertRaises(ConfigurationError) as raised:
                validate_config({**valid_config(), "unread_source_lines": value})
            self.assertIn(
                f"config.unread_source_lines must be an integer of at least 1, found {found}", str(raised.exception)
            )

    def test_re_review_scope_thresholds_have_defaults_and_are_validated(self) -> None:
        self.assertEqual({"full_share": 0.5, "full_lines": 1000}, validate_config(valid_config())["re_review_scope"])
        config = valid_config()
        config["re_review_scope"] = {"full_share": 0.25}
        self.assertEqual({"full_share": 0.25, "full_lines": 1000}, validate_config(config)["re_review_scope"])
        for value, message in (
            ({"full_share": 0}, "full_share must be a number above 0 and at most 1"),
            ({"full_share": 1.5}, "full_share must be a number above 0 and at most 1"),
            ({"full_share": True}, "config.re_review_scope.full_share must be a finite number, found boolean true"),
            ({"full_lines": 0}, "config.re_review_scope.full_lines must be an integer of at least 1, found integer 0"),
            (
                {"full_lines": 2.5},
                "config.re_review_scope.full_lines must be an integer of at least 1, found number 2.5",
            ),
            ({"full_files": 3}, "unknown field"),
            ([], "re_review_scope must be an object"),
        ):
            config["re_review_scope"] = value
            with self.subTest(value=value), self.assertRaisesRegex(ConfigurationError, re.escape(message)):
                validate_config(config)

    def test_write_failure_preserves_previous_config(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "config.json"
            write_config(valid_config(), path)
            previous = path.read_bytes()
            with (
                mock.patch.object(Path, "replace", side_effect=OSError("synthetic")),
                self.assertRaises(PersistenceError),
            ):
                write_config(valid_config(), path)
            self.assertEqual(previous, path.read_bytes())

    def test_dashboard_markers_and_threshold_boundaries_are_validated(self) -> None:
        config = valid_config()
        config["verdict_policy"]["should_fix_threshold"] = 1
        self.assertEqual(1, validate_config(config)["verdict_policy"]["should_fix_threshold"])
        threshold = "config.verdict_policy.should_fix_threshold"
        for invalid, found in ((0, "integer 0"), (True, "boolean true")):
            with self.subTest(threshold=invalid):
                config = valid_config()
                config["verdict_policy"]["should_fix_threshold"] = invalid
                with self.assertRaisesRegex(
                    ConfigurationFieldError, field_pattern(threshold, "an integer of at least 1", found)
                ):
                    validate_config(config)
        marker = "a non-empty trimmed single-line string"
        markers: tuple[tuple[str, str, str | None], ...] = (
            ("", "end", "an empty string"),
            ("   ", "end", "a blank string"),
            ("same", "same", None),
            ("start\nsecond-line", "end", "a string of more than one line"),
            (" start", "end", "a string with whitespace around it"),
        )
        for start, end, start_found in markers:
            with self.subTest(start=start, end=end):
                config = valid_config()
                config["dashboard"] = {"start_marker": start, "end_marker": end}
                pattern = "^dashboard markers must be distinct$"
                if start_found is not None:
                    pattern = field_pattern("config.dashboard.start_marker", marker, start_found)
                with self.assertRaisesRegex(ConfigurationError, pattern):
                    validate_config(config)

    def test_dashboard_overrides_cannot_duplicate_computed_states(self) -> None:
        config = valid_config()
        config["dashboard"] = {"status_overrides": {"example/one#12": "stale"}}
        with self.assertRaisesRegex(ConfigurationError, "computed tracker state"):
            validate_config(config)
        config["dashboard"]["status_overrides"]["example/one#12"] = "on hold"
        normalized = validate_config(config)
        self.assertEqual(
            "on hold",
            normalized["dashboard"]["status_overrides"]["example/one#12"],
        )

    def test_dashboard_author_names_default_to_empty_and_are_trimmed(self) -> None:
        self.assertEqual({}, validate_config(valid_config())["dashboard"]["author_names"])
        config = valid_config()
        config["dashboard"] = {"author_names": {"Ada-L": "  Ada Lovelace ", "bob": "Bob"}}
        self.assertEqual(
            {"Ada-L": "Ada Lovelace", "bob": "Bob"},
            validate_config(config)["dashboard"]["author_names"],
        )

    def test_dashboard_ignored_repositories_default_to_empty_and_are_lowercased(self) -> None:
        self.assertEqual([], validate_config(valid_config())["dashboard"]["ignored_repositories"])
        config = valid_config()
        config["dashboard"] = {"ignored_repositories": ["Other/Sandbox", "octo/test-*", "*/scratch?"]}
        self.assertEqual(
            ["other/sandbox", "octo/test-*", "*/scratch?"],
            validate_config(config)["dashboard"]["ignored_repositories"],
        )

    def test_dashboard_ignored_repositories_are_validated(self) -> None:
        for entries, message in (
            ("other/sandbox", "must be an array"),
            ([7], "must be a non-empty string"),
            (["other"], "an owner/repo identity, or a pattern"),
            (["other/one/two"], "an owner/repo identity, or a pattern"),
            (["other/[ab]"], "an owner/repo identity, or a pattern"),
            (["other/"], "an owner/repo identity, or a pattern"),
            (["other/a b"], "an owner/repo identity, or a pattern"),
            (["other/" + "a" * 101], "an owner/repo identity, or a pattern"),
            (["other/one", "Other/One"], "distinct entries, ignoring case"),
            ([f"other/r{index}" for index in range(1001)], "at most 1000 items"),
            # A repository a set tracks, matched exactly or by a pattern, ignoring case.
            (["EXAMPLE/one"], "Repository example/one in repository set primary matches"),
            (["example/*"], "entry example/\\*; a tracked repository cannot be ignored"),
            (["*/on?"], "matches config.dashboard.ignored_repositories entry \\*/on\\?"),
        ):
            with self.subTest(entries=entries):
                config = valid_config()
                config["dashboard"] = {"ignored_repositories": entries}
                with self.assertRaisesRegex(ConfigurationError, message):
                    validate_config(config)
        # A pattern matches the owner and the name each on their own, so `*` never spans the slash.
        config = valid_config()
        config["dashboard"] = {"ignored_repositories": ["exam*one/*", "example/x*", "e*/one?"]}
        validate_config(config)

    def test_a_repository_identity_holds_githubs_name_rule_and_every_reader_built_on_it_agrees(self) -> None:
        # GitHub's repository name rule: up to 100 letters, digits, `_`, `.`, and `-`, any of them first, as in an
        # organization's `.github`, except a name made only of dots: GitHub refuses `.` and `..`, and the rule
        # refuses every longer run, which a Windows archive path would not name as written. The owner is a login by
        # github_logins' rule, letters and digits with single hyphens inside, at most one `_` before a managed user's
        # short code, and at most 39 characters, or review_config.LOCAL_OWNER, which no login can be.
        accepted = [
            "owner/.github",
            "owner/a.b",
            "owner/.git",
            "owner/a..",
            "owner/..a",
            "owner/-repo",
            "owner/_repo",
            "Owner/.GitHub",
            "o/" + "n" * 100,
            "o" * 39 + "/n",
            "a_b/n",
            "a-b-c/n",
            "review-document.local/n",
        ]
        refused = [
            "a.b/n",
            "a_b_c/n",
            "a--b/n",
            "a-/n",
            "_a/n",
            "o" * 40 + "/n",
            "review-document.locals/n",
            "x.review-document.local/n",
            # An owner ending in a dot, which Windows would trim, is no login, so no archive folder is built from one.
            "owner./a",
            "owner/.",
            "owner/..",
            "owner/...",
            "owner/....",
            "owner/",
            ".owner/repo",
            "-owner/repo",
            "owner",
            "owner/repo/x",
            "owner/./x",
            "owner/repo name",
            "owner/repo\n",
            "o/" + "n" * 101,
            "o" * 101 + "/n",
        ]
        for identity in accepted:
            with self.subTest(identity=identity):
                self.assertEqual(identity.lower(), review_config.validate_repository_identity(identity))
                # A mute names any identity the check reports, and matches it.
                entry = review_config.normalize_ignored_repository(identity, "entry")
                self.assertEqual(entry, review_config.ignored_repository_match(identity, [entry]))
                # A status override's key is the identity and a pull request's number.
                config = valid_config()
                config["dashboard"] = {"status_overrides": {f"{identity}#1": "On hold"}}
                validate_config(config)
        for identity in refused:
            with (
                self.subTest(identity=identity),
                self.assertRaisesRegex(ConfigurationError, "^Invalid repository identity: "),
            ):
                review_config.validate_repository_identity(identity)

    def test_a_status_override_key_an_earlier_release_accepted_still_loads(self) -> None:
        # The previous release's key check took any run of letters, digits, `_`, `.`, and `-` on each side of the
        # slash, and its `override --set` wrote what it took; the next release loads every such configuration, since
        # every code-review skill reads it and `override` itself validates the file before it edits it.
        for key in (
            "-owner/repo#1",
            ".owner/repo#1",
            "_owner/repo#1",
            "owner/.#1",
            "owner/..#1",
            "o/" + "n" * 101 + "#1",
            "owner/repo#1234567890",
        ):
            with self.subTest(key=key):
                config = valid_config()
                config["dashboard"] = {"status_overrides": {key: "On hold"}}
                validate_config(config)
        # A number past ten digits is no pull request update-pr-dashboard reads, so `update` and `override --clear`
        # would refuse the key the configuration accepted.
        for key in (
            "owner/repo",
            "owner#1",
            "owner/repo/x#1",
            "owner/re po#1",
            "owner/repo#0",
            "/repo#1",
            "owner/repo#12345678901",
        ):
            with self.subTest(key=key):
                config = valid_config()
                config["dashboard"] = {"status_overrides": {key: "On hold"}}
                with self.assertRaisesRegex(ConfigurationError, "^Invalid dashboard status override key: "):
                    validate_config(config)

    def test_an_ignored_entry_splits_owner_from_name_at_the_first_slash(self) -> None:
        match = review_config.ignored_repository_match
        self.assertEqual("octo/*", match("Octo/Sandbox", ["other/*", "octo/*"]))
        self.assertIsNone(match("octo/sandbox", ["octo/test-*", "sandbox/*"]))
        # Everything after the first slash is the name, in the identity and in the entry alike.
        self.assertEqual("a/*", match("a/b/c", ["a/*"]))
        self.assertEqual("a/b/*", match("a/b/c", ["a/b/*"]))
        self.assertIsNone(match("a/b/c", ["a/b"]))

    def test_each_ignored_repositories_refusal_names_the_field_and_what_it_found(self) -> None:
        field = "config.dashboard.ignored_repositories"
        for entries, message in (
            ("x", f'{field} must be an array of at most 1000 items, found string "x"'),
            ([7], f"{field}[0] must be a non-empty string, found integer 7"),
            (
                ["a/b", "other"],
                f"{field}[1] must be an owner/repo identity, or a pattern of one using only * and ? as wildcards, "
                'found string "other"',
            ),
            (["a/b", "A/B"], f'{field} must be distinct entries, ignoring case, found "a/b" twice'),
        ):
            with self.subTest(entries=entries):
                config = valid_config()
                config["dashboard"] = {"ignored_repositories": entries}
                with self.assertRaises(ConfigurationFieldError) as raised:
                    validate_config(config)
                self.assertEqual(message, str(raised.exception))

    def test_the_default_configuration_file_is_named_config_json(self) -> None:
        # update-pr-dashboard names its tracker record after this name, so a rename would move the record.
        self.assertEqual("config.json", review_config.DEFAULT_CONFIG_NAME)
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"CODE_REVIEW_CONFIG": ""}):
            with mock.patch.object(Path, "home", return_value=Path(home)):
                path = review_config.default_config_path()
            self.assertEqual(".coding-agent-skills/code-review/config.json", path.relative_to(home).as_posix())

    def test_each_default_store_lies_under_the_home_s_code_review_folder(self) -> None:
        # The stores move with these names, so a user's configuration, flags, and state would be left behind.
        overrides = {"CODE_REVIEW_CONFIG": "", "CODE_REVIEW_FLAGS": "", "CODE_REVIEW_STATE": ""}
        for default, name in (
            (review_config.default_config_path, "config.json"),
            (review_flags.default_flags_path, "flags.json"),
            (default_state_path, "state.json"),
        ):
            with (
                self.subTest(default=default.__name__),
                tempfile.TemporaryDirectory() as home,
                mock.patch.dict(os.environ, overrides),
                mock.patch.object(Path, "home", return_value=Path(home)),
            ):
                path = default()
                self.assertEqual(f".coding-agent-skills/code-review/{name}", path.relative_to(home).as_posix())

    def test_each_default_store_refuses_a_relative_home_rather_than_read_under_the_working_directory(self) -> None:
        # Path.home() reads a relative profile folder as given, so each default store named a file under the working
        # directory.
        overrides = {"CODE_REVIEW_CONFIG": "", "CODE_REVIEW_FLAGS": "", "CODE_REVIEW_STATE": ""}
        for default in (review_config.default_config_path, review_flags.default_flags_path, default_state_path):
            with (
                self.subTest(default=default.__name__),
                mock.patch.dict(os.environ, overrides),
                mock.patch.object(Path, "home", return_value=Path("relative home")),
                self.assertRaises(RelativeEnvironmentPath),
            ):
                default()

    def test_dashboard_author_names_are_validated(self) -> None:
        for names, message in (
            (["ada"], "must be an object"),
            ({"-ada": "Ada"}, "Invalid dashboard author name login"),
            ({"ada/lovelace": "Ada"}, "Invalid dashboard author name login"),
            ({"a" * 40: "Ada"}, "Invalid dashboard author name login"),
            ({"ada": "Ada", "ADA": "Ada"}, "Duplicate dashboard author name login"),
            ({"ada": ""}, "non-empty single-line"),
            ({"ada": "   "}, "non-empty single-line"),
            ({"ada": "Ada\nLovelace"}, "non-empty single-line"),
            ({"ada": "Ada\rLovelace"}, "non-empty single-line"),
            ({"ada": None}, "non-empty single-line"),
            ({"ada": 7}, "non-empty single-line"),
        ):
            with self.subTest(names=names):
                config = valid_config()
                config["dashboard"] = {"author_names": names}
                with self.assertRaisesRegex(ConfigurationError, message):
                    validate_config(config)


def git(directory: Path, *arguments: str) -> str:
    result = subprocess.run(
        [
            "git",
            "-C",
            str(directory),
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            *arguments,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return result.stdout.strip()


class ReviewerRootTests(unittest.TestCase):
    """A reviewer read from another checkout: validate and write refuse a root that is missing, not a folder, not a
    Git checkout's top folder, or whose trusted ref does not resolve there, naming the repository, and write then
    writes nothing."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "reviewer root"
        self.rules = self.root / "conventions repo"
        self.rules.mkdir(parents=True)
        git(self.rules, "init", "-b", "main")
        (self.rules / "review").mkdir()
        (self.rules / "review" / "python.md").write_text("Python profile\n", encoding="utf-8")
        git(self.rules, "add", ".")
        git(self.rules, "commit", "-m", "rules")
        self.commit = git(self.rules, "rev-parse", "HEAD")

    def config(self, root: Path | str, ref: str = "refs/heads/main") -> dict[str, Any]:
        config = valid_config()
        config["repositories"]["example/one"]["reviewer"] = {
            "id": "conventions",
            "protocol_version": 1,
            "scope": "repository",
            "skill": "review/python.md",
            "trusted_ref": ref,
            "reviewer_root": str(root),
        }
        return config

    def run_main(self, *arguments: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = review_config._main(list(arguments))
        return code, out.getvalue(), err.getvalue()

    def assert_refused(self, config: dict[str, Any], reason: str) -> None:
        """Both commands print the reason as one FAILED line, and write leaves no configuration behind."""
        candidate = self.root / "candidate.json"
        candidate.write_text(json.dumps(config), encoding="utf-8")
        output = self.root / "written.json"
        expected = f"FAILED repositories.example/one.reviewer: {reason}"
        for arguments in (("validate", str(candidate)), ("write", str(candidate), "--output", str(output))):
            with self.subTest(command=arguments[0]):
                code, out, err = self.run_main(*arguments)
                self.assertEqual((1, ""), (code, err))
                self.assertTrue(out.startswith(expected), out)
                self.assertEqual(1, len(out.splitlines()), out)
                self.assertFalse(output.exists())

    def test_a_checkout_whose_ref_resolves_is_valid_and_written(self) -> None:
        candidate = self.root / "candidate.json"
        candidate.write_text(json.dumps(self.config(self.rules)), encoding="utf-8")
        output = self.root / "written.json"
        self.assertEqual((0, f"VALID {candidate}\n", ""), self.run_main("validate", str(candidate)))
        self.assertEqual((0, f"WROTE {output}\n", ""), self.run_main("write", str(candidate), "--output", str(output)))
        reviewer = json.loads(output.read_text(encoding="utf-8"))["repositories"]["example/one"]["reviewer"]
        self.assertEqual((str(self.rules), "refs/heads/main"), (reviewer["reviewer_root"], reviewer["trusted_ref"]))
        self.assertEqual(self.commit, review_config.reviewer_root_commit(self.rules, "refs/heads/main"))

    def test_the_commit_is_the_ref_s_never_the_working_tree_s(self) -> None:
        # A branch checked out in the root, with uncommitted edits, does not move the trusted ref's commit.
        git(self.rules, "switch", "-c", "elsewhere")
        (self.rules / "review" / "python.md").write_text("Edited\n", encoding="utf-8")
        git(self.rules, "commit", "-am", "elsewhere")
        (self.rules / "review" / "python.md").write_text("Uncommitted\n", encoding="utf-8")
        self.assertEqual(self.commit, review_config.reviewer_root_commit(self.rules, "refs/heads/main"))

    def test_a_missing_root_is_refused(self) -> None:
        absent = self.root / "absent"
        self.assert_refused(self.config(absent), f"reviewer_root {absent} does not exist")

    def test_a_root_a_run_cannot_read_back_is_refused_naming_the_rule(self) -> None:
        # Prepare writes the root into the run as source_root, which check and finalize read as one trimmed line, so
        # validate and write refuse a name ending in a space or holding a line separator before any run is prepared:
        # such a root is one a line cannot print as it is, which every configured path is held to first.
        cases = {"trailing space": f"{self.rules} ", "line separator": f"{self.rules}\u2028copy"}
        candidate = self.root / "candidate.json"
        output = self.root / "written.json"
        for case, root in cases.items():
            candidate.write_text(json.dumps(self.config(root)), encoding="utf-8")
            refusal = f"repositories.example/one.reviewer.reviewer_root {flat_text(repr(root))} {UNPRINTABLE_PATH}"
            for arguments in (("validate", str(candidate)), ("write", str(candidate), "--output", str(output))):
                with self.subTest(case=case, command=arguments[0]):
                    self.assertEqual((1, f"FAILED {refusal}\n", ""), self.run_main(*arguments))
                    self.assertFalse(output.exists())

    def test_each_run_and_record_reader_reads_back_every_root_validation_accepts(self) -> None:
        # One rule on both sides: a root is accepted by configuration exactly when the run and record readers take
        # it as source_root.
        roots = (str(self.rules), f"{self.rules} ", f" {self.rules}", f"{self.rules}\u2028copy", f"{self.rules}\x85")
        for root in roots:
            with self.subTest(root=root):
                self.assertEqual(
                    (self.configuration_accepts(root),) * 2, (self.run_reads(root), self.record_reads(root))
                )

    def configuration_accepts(self, root: str) -> bool:
        try:
            validate_config(self.config(root))
        except ConfigurationError:
            return False
        return True

    @staticmethod
    def run_reads(root: str) -> bool:
        try:
            review_run._read_adapter({"name": "conventions", "scope": "repository", "source_root": root}, "run.adapter")
        except review_run.PipelineError:
            return False
        return True

    @staticmethod
    def record_reads(root: str) -> bool:
        record = record_fixture()
        record["review"]["adapter"].update({**dict(ROOT_ADAPTER), "source_root": root})
        try:
            review_records.validate_record(record)
        except review_records.RecordError:
            return False
        return True

    def test_a_file_in_place_of_the_root_is_refused(self) -> None:
        file = self.root / "file"
        file.write_text("not a folder\n", encoding="utf-8")
        self.assert_refused(self.config(file), f"reviewer_root {file} is not a folder")

    def test_a_root_that_cannot_be_examined_is_refused(self) -> None:
        with mock.patch.object(file_presence, "is_directory", side_effect=PermissionError("denied")):
            self.assert_refused(self.config(self.rules), f"reviewer_root {self.rules} cannot be read: denied")

    def test_a_folder_that_is_not_a_git_checkout_is_refused(self) -> None:
        plain = self.root / "plain"
        plain.mkdir()
        self.assert_refused(self.config(plain), f"reviewer_root {plain} is not a Git checkout git can read: ")

    def test_a_folder_inside_a_checkout_is_refused(self) -> None:
        # git would read the checkout around it, which is not the folder configured.
        inner = self.rules / "review"
        self.assert_refused(
            self.config(inner), f"reviewer_root {inner} is not a Git checkout's top folder; its checkout is "
        )

    def test_a_ref_that_does_not_resolve_is_refused(self) -> None:
        for ref in ("refs/heads/absent", "refs/tags/absent", "refs/remotes/origin/absent"):
            with self.subTest(ref=ref):
                self.assert_refused(
                    self.config(self.rules, ref),
                    f"trusted_ref {ref} does not resolve to a commit in reviewer_root {self.rules}",
                )

    def test_a_ref_git_resolves_into_a_pull_request_is_refused(self) -> None:
        # A symbolic ref under refs/heads/ that git follows to a pull request's ref is judged where it lands.
        git(self.rules, "update-ref", "refs/pull/42/head", "HEAD")
        git(self.rules, "symbolic-ref", "refs/heads/sym", "refs/pull/42/head")
        self.assert_refused(
            self.config(self.rules, "refs/heads/sym"),
            f"trusted_ref refs/heads/sym resolves to refs/pull/42/head, which is not a ref under refs/heads/, "
            f"refs/tags/, refs/remotes/ in reviewer_root {self.rules}",
        )

    def test_a_name_git_check_ref_format_refuses_is_refused(self) -> None:
        for ref in ("refs/heads/.hidden", "refs/heads/main.lock", "refs/heads//main", "refs/heads/main/"):
            with self.subTest(ref=ref):
                self.assert_refused(
                    self.config(self.rules, ref), f"trusted_ref {ref} is not a ref name git check-ref-format accepts"
                )

    def test_a_name_git_check_ref_format_refuses_is_refused_without_a_root_too(self) -> None:
        # The configuration holds the whole spelling rule wherever the reviewer is read from.
        for ref in ("refs/heads/.hidden", "refs/heads/main.lock", "refs/heads//main", "refs/heads/main/"):
            with self.subTest(ref=ref):
                config = self.config(self.rules, ref)
                del config["repositories"]["example/one"]["reviewer"]["reviewer_root"]
                self.assert_refused(config, f"trusted_ref {ref} is not a ref name git check-ref-format accepts")

    def test_a_trusted_ref_git_cannot_check_is_refused(self) -> None:
        def missing(command: Any, timeout: float) -> GitResult:
            raise GitError("git is not installed")

        with self.assertRaises(ConfigurationError) as caught:
            review_config.check_reviewer_ref_names(validate_config(self.config(self.rules)), missing)
        self.assertEqual(
            "repositories.example/one.reviewer: trusted_ref refs/heads/main cannot be checked: git is not installed",
            str(caught.exception),
        )

    def test_git_s_long_stderr_is_the_reason_on_one_line_cut_after_500_characters(self) -> None:
        def failing(command: Any, timeout: float) -> GitResult:
            return GitResult(128, "", LONG_OUTPUT)

        def failing_after_the_top(command: Any, timeout: float) -> GitResult:
            if "--show-toplevel" in command:
                return GitResult(0, f"{self.rules.as_posix()}\n", "")
            return GitResult(128, "", LONG_OUTPUT)

        with self.assertRaises(ConfigurationError) as caught:
            review_config.check_reviewer_ref_names(validate_config(self.config(self.rules)), failing)
        self.assertEqual(
            f"repositories.example/one.reviewer: trusted_ref refs/heads/main cannot be checked: {CUT_REASON}",
            str(caught.exception),
        )
        with self.assertRaises(ConfigurationError) as caught:
            review_config.reviewer_root_commit(self.rules, "refs/heads/main", failing)
        self.assertEqual(
            f"reviewer_root {self.rules} is not a Git checkout git can read: {CUT_REASON}", str(caught.exception)
        )
        with self.assertRaises(ConfigurationError) as caught:
            review_config.reviewer_root_commit(self.rules, "refs/heads/main", failing_after_the_top)
        self.assertRegex(
            str(caught.exception), f"^trusted_ref refs/heads/main cannot be read .+: {re.escape(CUT_REASON)}$"
        )

    def test_a_reviewer_without_a_trusted_ref_starts_no_git_for_it(self) -> None:
        def refuse(command: Any, timeout: float) -> GitResult:
            raise AssertionError(f"unexpected git call: {command}")

        review_config.check_reviewer_ref_names(validate_config(valid_config()), refuse)

    def test_each_spelling_that_reaches_a_pull_request_is_refused_by_the_root_s_reader(self) -> None:
        # Through reviewer_root_commit, as prepare and validate-reviewer --ref call it: every spelling names a commit a
        # pull request's ref reaches here, and none is read.
        git(self.rules, "commit", "--allow-empty", "-m", "pull request")
        git(self.rules, "update-ref", "refs/pull/42/head", "HEAD")
        git(self.rules, "update-ref", "refs/pull/42/merge", "HEAD")
        git(self.rules, "reset", "--hard", "HEAD~1")
        git(self.rules, "symbolic-ref", "refs/heads/sym", "refs/pull/42/head")
        pull = git(self.rules, "rev-parse", "refs/pull/42/head")
        outside = "is not a full ref under refs/heads/, refs/tags/, refs/remotes/"
        syntax = "holds revision syntax, such as ~, ^, :, or @{, so it names a commit other than the ref's own"
        for ref, reason in (
            ("pull/42/head~1", outside),
            ("pull/42/head^", outside),
            ("pull/42/merge", outside),
            ("pull/42/head", outside),
            ("Refs/pull/42/head", outside),
            ("refs/pull/42/head", outside),
            (pull, outside),
            ("main", outside),
            ("refs/heads/sym~1", syntax),
            ("refs/heads/sym^", syntax),
            ("refs/heads/main@{0}", syntax),
        ):
            with self.subTest(ref=ref), self.assertRaises(ConfigurationError) as caught:
                review_config.reviewer_root_commit(self.rules, ref)
            self.assertEqual(f"trusted_ref {json.dumps(ref)} {reason}", str(caught.exception))

    def test_a_remote_tracking_head_and_a_tag_resolve_to_their_commits(self) -> None:
        git(self.rules, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(self.rules, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        git(self.rules, "tag", "-a", "v1", "-m", "release")
        for ref in ("refs/remotes/origin/HEAD", "refs/tags/v1"):
            with self.subTest(ref=ref):
                self.assertEqual(self.commit, review_config.reviewer_root_commit(self.rules, ref))

    def test_git_that_cannot_run_or_prints_no_top_folder_is_refused(self) -> None:
        def missing(command: Any, timeout: float) -> GitResult:
            raise GitError("git is not installed")

        def silent(command: Any, timeout: float) -> GitResult:
            return GitResult(0, "", "")

        def broken_ref(command: Any, timeout: float) -> GitResult:
            # The root is a checkout, and git fails reading the ref for a reason of its own, not an absent ref.
            if "--show-toplevel" in command:
                return GitResult(0, f"{self.rules.as_posix()}\n", "")
            return GitResult(128, "", "fatal: bad config line 1 in file .git/config\n")

        with self.assertRaisesRegex(ConfigurationError, "is not a Git checkout git can read: git is not installed"):
            review_config.reviewer_root_commit(self.rules, "refs/heads/main", missing)
        with self.assertRaisesRegex(ConfigurationError, "is not a Git checkout git can read: it named no top folder"):
            review_config.reviewer_root_commit(self.rules, "refs/heads/main", silent)
        with self.assertRaisesRegex(
            ConfigurationError, "trusted_ref refs/heads/main cannot be read in reviewer_root .*: .*bad config line 1"
        ):
            review_config.reviewer_root_commit(self.rules, "refs/heads/main", broken_ref)

    def test_only_reviewers_with_a_root_are_checked(self) -> None:
        # The generic reviewer and a repository reviewer read from its own checkout start no git.
        def refuse(command: Any, timeout: float) -> GitResult:
            raise AssertionError(f"unexpected git call: {command}")

        config = valid_config()
        config["repositories"]["example/two"] = {
            "reviewer": {
                "id": "own",
                "protocol_version": 1,
                "skill": "review/SKILL.md",
                "trusted_ref": "refs/heads/main",
            },
            "checkout_path": native("C:\\Repos\\Two"),
        }
        config["repository_sets"]["primary"].append("example/two")
        review_config.check_reviewer_roots(validate_config(config), refuse)


class LocalManifestTests(unittest.TestCase):
    """A reviewer's local manifest, whose folder holds the condition scripts a review runs, lies outside the reviewed
    repository: validate and write refuse one inside checkout_path or inside any working tree of the same repository,
    naming the path, and write then writes nothing."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "manifest root"
        self.checkout = self.root / "reviewed checkout"
        self.checkout.mkdir(parents=True)
        git(self.checkout, "init", "-b", "main")
        (self.checkout / "README.md").write_text("Reviewed\n", encoding="utf-8")
        git(self.checkout, "add", ".")
        git(self.checkout, "commit", "-m", "reviewed")
        self.worktree = self.root / "other worktree"
        git(self.checkout, "worktree", "add", "-b", "other", str(self.worktree))
        self.common = Path(git(self.checkout, "rev-parse", "--path-format=absolute", "--git-common-dir"))

    def config(self, manifest: Path | bool, checkout: Path | None = None) -> dict[str, Any]:
        config = valid_config()
        config["repositories"]["example/one"] = {
            "reviewer": {
                "id": "team",
                "protocol_version": 1,
                "scope": "repository",
                "skill": "review/SKILL.md",
                "manifest": manifest if manifest is True else str(manifest),
            },
            "checkout_path": str(checkout or self.checkout),
        }
        return config

    def run_main(self, *arguments: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = review_config._main(list(arguments))
        return code, out.getvalue(), err.getvalue()

    def commands(self, config: dict[str, Any], candidate: Path) -> list[tuple[str, tuple[int, str, str], Path]]:
        """Each command's result for `config` written to `candidate`, with the file write was to write."""
        candidate.parent.mkdir(parents=True, exist_ok=True)
        candidate.write_text(json.dumps(config), encoding="utf-8")
        output = candidate.with_name("written.json")
        return [
            ("validate", self.run_main("validate", str(candidate)), output),
            ("write", self.run_main("write", str(candidate), "--output", str(output)), output),
        ]

    def assert_refused(self, config: dict[str, Any], reason: str, candidate: Path | None = None) -> None:
        expected = f"FAILED repositories.example/one.reviewer: {reason}\n"
        for command, result, output in self.commands(config, candidate or self.root / "candidate.json"):
            with self.subTest(command=command):
                self.assertEqual((1, expected, ""), result)
                self.assertFalse(output.exists())

    def assert_accepted(self, config: dict[str, Any], candidate: Path | None = None) -> None:
        for command, (code, out, err), _ in self.commands(config, candidate or self.root / "candidate.json"):
            with self.subTest(command=command):
                self.assertEqual((0, ""), (code, err), out)

    def inside(self, manifest: Path, checkout: Path | None = None) -> str:
        return (
            f"manifest {manifest} lies inside checkout_path {checkout or self.checkout}; keep it outside the repository"
        )

    def in_worktree(self, manifest: Path, checkout: Path | None = None) -> str:
        return (
            f"manifest {manifest} lies inside a working tree of the repository checkout_path "
            f"{checkout or self.checkout} holds, whose Git directory is {self.common}; keep it outside the repository"
        )

    def test_a_manifest_inside_the_checkout_is_refused(self) -> None:
        for manifest in (
            self.checkout / ".review" / "manifest.json",
            self.checkout / "manifest.json",
            self.checkout / ".git" / "review" / "manifest.json",
            self.checkout / "not yet" / "made" / "manifest.json",
        ):
            with self.subTest(manifest=manifest):
                self.assert_refused(self.config(manifest), self.inside(manifest))

    def test_a_manifest_spelled_so_a_file_system_merges_it_with_the_checkout_is_refused(self) -> None:
        # A case-insensitive file system opens REVIEWED CHECKOUT as the checkout, and APFS opens the long s as s, so a
        # pull request could rewrite a manifest so spelled: the first test refuses it, whether or not git finds it.
        sources = self.root / "reviewed sources"
        sources.mkdir()
        git(sources, "init", "-b", "main")
        for manifest, checkout in (
            (self.root / "REVIEWED CHECKOUT" / ".review" / "manifest.json", self.checkout),
            (self.root / "Reviewed Checkout" / "not yet" / "manifest.json", self.checkout),
            (self.root / "reviewed \u017fources" / ".review" / "manifest.json", sources),
            (self.root / "reviewed \u017fources" / "not yet" / "manifest.json", sources),
        ):
            with self.subTest(manifest=manifest):
                self.assert_refused(self.config(manifest, checkout), self.inside(manifest, checkout))

    def test_a_manifest_inside_another_working_tree_of_the_repository_is_refused(self) -> None:
        for manifest in (self.worktree / ".review" / "manifest.json", self.worktree / "not yet" / "manifest.json"):
            with self.subTest(manifest=manifest):
                self.assert_refused(self.config(manifest), self.in_worktree(manifest))
        # The same holds from a linked worktree's side: the main checkout shares its Git directory.
        manifest = self.checkout / "review" / "manifest.json"
        self.assert_refused(self.config(manifest, self.worktree), self.in_worktree(manifest, self.worktree))

    def library(self) -> Path:
        """A repository with one commit, outside the reviewed one, to nest as a submodule or a clone."""
        library = self.root / "library"
        library.mkdir()
        git(library, "init", "-b", "main")
        (library / "lib.txt").write_text("Library\n", encoding="utf-8")
        git(library, "add", ".")
        git(library, "commit", "-m", "library")
        return library

    def test_a_manifest_in_a_submodule_of_another_working_tree_is_refused(self) -> None:
        library = self.library()
        git(self.worktree, "-c", "protocol.file.allow=always", "submodule", "add", str(library), "nested")
        manifest = self.worktree / "nested" / "review" / "manifest.json"
        self.assert_refused(self.config(manifest), self.in_worktree(manifest))

    def test_a_manifest_in_a_clone_inside_another_working_tree_is_refused(self) -> None:
        library = self.library()
        git(self.root, "clone", str(library), str(self.worktree / "untracked clone"))
        git(self.root, "init", "--bare", str(self.worktree / "bare"))
        for manifest in (
            self.worktree / "untracked clone" / "review" / "manifest.json",
            self.worktree / "untracked clone" / ".git" / "review" / "manifest.json",
            self.worktree / "bare" / "review" / "manifest.json",
        ):
            with self.subTest(manifest=manifest):
                self.assert_refused(self.config(manifest), self.in_worktree(manifest))

    def test_a_manifest_in_a_working_trees_checkout_of_the_repositorys_submodule_is_refused(self) -> None:
        library = self.library()
        git(self.checkout, "-c", "protocol.file.allow=always", "submodule", "add", str(library), "lib")
        git(self.checkout, "commit", "-m", "submodule")
        linked = self.root / "submodule worktree"
        git(self.checkout, "worktree", "add", "-b", "with-submodule", str(linked))
        git(linked, "-c", "protocol.file.allow=always", "submodule", "update", "--init")
        manifest = linked / "lib" / "review" / "manifest.json"
        self.assert_refused(self.config(manifest), self.in_worktree(manifest))

    def test_a_manifest_in_a_repository_nested_in_an_unrelated_one_is_accepted(self) -> None:
        library = self.library()
        unrelated = self.root / "unrelated"
        unrelated.mkdir()
        git(unrelated, "init", "-b", "main")
        git(self.root, "clone", str(library), str(unrelated / "nested clone"))
        git(self.root, "init", "--bare", str(unrelated / "bare"))
        for manifest in (
            unrelated / "nested clone" / "review" / "manifest.json",
            unrelated / "nested clone" / ".git" / "review" / "manifest.json",
            unrelated / "bare" / "review" / "manifest.json",
        ):
            with self.subTest(manifest=manifest):
                self.assert_accepted(self.config(manifest))

    def test_a_top_folder_git_names_that_cannot_end_the_walk_refuses_the_manifest(self) -> None:
        # git names an enclosing repository whose top folder does not hold the folder it was asked from, or no top
        # folder at all: the walk would end there, so the manifest is refused rather than accepted.
        manifest = self.root / "manifests" / "manifest.json"
        elsewhere = self.root / "elsewhere"
        prefix = f"manifest {manifest} cannot be checked against checkout_path {self.checkout}: "
        for answer, reason in (
            (GitResult(0, f"{elsewhere.as_posix()}\n", ""), "which does not hold it"),
            (GitResult(128, "", "fatal: not a git repository (or any of the parent directories): .git\n"), "no top"),
        ):

            def scripted(command: Any, timeout: float, answer: GitResult = answer) -> GitResult:
                if "--show-toplevel" in command:
                    return answer
                if "--absolute-git-dir" in command:
                    return GitResult(0, f"{(elsewhere / '.git').as_posix()}\n{(elsewhere / '.git').as_posix()}\n", "")
                return GitResult(0, f"{self.common.as_posix()}\n", "")

            with self.subTest(reason=reason), self.assertRaises(ConfigurationError) as caught:
                review_config.check_local_manifest(manifest, self.checkout, scripted)
            message = str(caught.exception)
            self.assertTrue(message.startswith(prefix), message)
            self.assertIn(reason, message)
            self.assertIn(str(self.root), message)

    def test_the_default_manifest_beside_a_configuration_inside_the_checkout_is_refused(self) -> None:
        candidate = self.checkout / "config" / "config.json"
        manifest = self.checkout / "config" / "reviewers" / "example" / "one" / "manifest.json"
        self.assert_refused(self.config(True), self.inside(manifest), candidate)
        self.assert_accepted(self.config(True), self.root / "outside" / "config.json")

    def test_a_manifest_outside_the_repository_is_accepted(self) -> None:
        unrelated = self.root / "unrelated"
        unrelated.mkdir()
        git(unrelated, "init", "-b", "main")
        for manifest in (
            self.root / "manifests" / "manifest.json",
            unrelated / "review" / "manifest.json",
            self.root / "reviewed checkout sibling" / "manifest.json",
        ):
            with self.subTest(manifest=manifest):
                self.assert_accepted(self.config(manifest))

    def test_a_checkout_not_yet_cloned_is_compared_by_path_alone(self) -> None:
        # A checkout_path git cannot be asked about yet still refuses a manifest inside it, and the review compares
        # Git directories once the checkout is there.
        absent = self.root / "absent checkout"
        self.assert_accepted(self.config(self.worktree / "manifest.json", absent))
        self.assert_refused(
            self.config(absent / "manifest.json", absent),
            self.inside(absent / "manifest.json", absent),
            self.root / "refused" / "candidate.json",
        )

    def test_git_or_a_folder_that_cannot_be_examined_refuses_the_manifest(self) -> None:
        manifest = self.root / "manifests" / "manifest.json"
        config = validate_config(self.config(manifest))

        def missing(command: Any, timeout: float) -> GitResult:
            raise GitError("git is not installed")

        prefix = f"repositories.example/one.reviewer: manifest {manifest} cannot be checked against checkout_path "
        with self.assertRaises(ConfigurationError) as caught:
            review_config.check_local_manifests(config, self.root / "config.json", missing)
        self.assertEqual(f"{prefix}{self.checkout}: git is not installed", str(caught.exception))
        with (
            mock.patch.object(file_presence, "is_directory", side_effect=PermissionError("denied")),
            self.assertRaises(ConfigurationError) as caught,
        ):
            review_config.check_local_manifests(config, self.root / "config.json")
        self.assertEqual(f"{prefix}{self.checkout}: denied", str(caught.exception))

    def test_git_s_long_stderr_refuses_the_manifest_on_one_line_cut_after_500_characters(self) -> None:
        manifest = self.root / "manifests" / "manifest.json"

        def failing(command: Any, timeout: float) -> GitResult:
            return GitResult(128, "", LONG_OUTPUT)

        prefix = f"repositories.example/one.reviewer: manifest {manifest} cannot be checked against checkout_path "
        with self.assertRaises(ConfigurationError) as caught:
            review_config.check_local_manifests(
                validate_config(self.config(manifest)), self.root / "config.json", failing
            )
        self.assertEqual(f"{prefix}{self.checkout}: {CUT_REASON}", str(caught.exception))

    def test_only_reviewers_with_a_local_manifest_are_checked(self) -> None:
        # The generic reviewer, a skill run alone, and a default manifest no folder can hold start no git.
        def refuse(command: Any, timeout: float) -> GitResult:
            raise AssertionError(f"unexpected git call: {command}")

        config = valid_config()
        for identity, reviewer in (
            ("example/two", {"id": "own", "protocol_version": 1, "skill": "review/SKILL.md"}),
            ("example/con", {"id": "own", "protocol_version": 1, "skill": "review/SKILL.md", "manifest": True}),
        ):
            config["repositories"][identity] = {"reviewer": reviewer, "checkout_path": str(self.checkout)}
            config["repository_sets"]["primary"].append(identity)
        review_config.check_local_manifests(validate_config(config), self.root / "config.json", refuse)


class RepositoryCharacterTests(unittest.TestCase):
    """The review core's owner/name patterns build on ejryan89-skill-core's github_remote.REPOSITORY_CHARACTERS and
    accept what they accepted before the class moved there."""

    LOOSE = ("o/r", "O-1/r.2", "o_/_r", ".github/.github", "o/.", "o/..", "-o/r-", "o/r.git")
    REFUSED = ("a/b/c", "o r/x", "\u00f6/r", "o/r!", "/r", "o/", "o", "o/r\u0661", "o/r\n")

    def test_the_repository_patterns_are_built_on_github_remote_s_characters(self) -> None:
        # Pinned against an independent literal of the class github_remote.REPOSITORY_CHARACTERS spells.
        for pattern in (review_config.REPOSITORY_NAME, review_config.IGNORED_REPOSITORY_PATTERN.pattern):
            with self.subTest(pattern):
                self.assertIn("A-Za-z0-9_.-]", pattern)

    def test_an_override_key_and_an_ignored_entry_accept_each_spelling_they_accepted_before(self) -> None:
        for written in self.LOOSE:
            with self.subTest(written):
                self.assertTrue(review_config.STATUS_OVERRIDE_KEY_PATTERN.fullmatch(f"{written}#1"))
                self.assertTrue(review_config.IGNORED_REPOSITORY_PATTERN.fullmatch(written))
        for written in self.REFUSED:
            with self.subTest(written):
                self.assertIsNone(review_config.STATUS_OVERRIDE_KEY_PATTERN.fullmatch(f"{written}#1"))
                self.assertIsNone(review_config.IGNORED_REPOSITORY_PATTERN.fullmatch(written))

    def test_an_identity_keeps_its_narrower_rule_over_the_shared_class(self) -> None:
        # The owner is a login and the name is never only dots, so only some loose spellings are identities.
        accepted = [written for written in (*self.LOOSE, *self.REFUSED) if self._identity(written)]
        self.assertEqual(["o/r", "O-1/r.2", "o/r.git"], accepted)

    @staticmethod
    def _identity(written: str) -> bool:
        try:
            review_config.validate_repository_identity(written)
        except ConfigurationError:
            return False
        return True


class EffortOrderTests(unittest.TestCase):
    """A size effort raises a reviewer's effort, never lowers it, so the efforts are ranked."""

    def test_the_efforts_rank_from_low_to_max(self) -> None:
        self.assertEqual(("low", "medium", "high", "xhigh", "max"), review_config.REVIEWER_EFFORT_ORDER)
        self.assertEqual({"low", "medium", "high", "xhigh", "max"}, review_config.REVIEWER_EFFORTS)

    def test_the_higher_effort_wins(self) -> None:
        for base, raised, expected in (
            ("low", "max", "max"),
            ("xhigh", "high", "xhigh"),
            ("medium", "medium", "medium"),
            ("max", "low", "max"),
        ):
            with self.subTest(base=base, raised=raised):
                self.assertEqual(expected, review_config.higher_effort(base, raised))


# The refusals' text, pinned as written rather than read back from the module under test.
PI_SUPPORT_URL = "https://github.com/EJRyan89/coding-agent-skills/issues/4072"
PI_HOST_REFUSAL = (
    f"code review does not run in Pi yet; Pi support is in progress ({PI_SUPPORT_URL}); run this review from "
    "Claude Code, Codex, or Copilot CLI and name that runtime with --host"
)


def pi_session_refusal(markers: str) -> str:
    return (
        f"this session runs in Pi, which sets {markers}, and a review records the runtime that runs it, so code "
        "review refuses to run here; run it from Claude Code, Codex, or Copilot CLI started outside Pi"
    )


class PiSessionTests(unittest.TestCase):
    """Pi marks every process it starts; code review refuses to run under those marks until Pi is supported."""

    def test_the_markers_pi_sets_are_read_and_nothing_else(self) -> None:
        cases = [
            ({}, []),
            ({"AI_AGENT": "pi"}, ["AI_AGENT"]),
            ({"AI_AGENT": "Pi"}, ["AI_AGENT"]),
            ({"AI_AGENT": " pi\n"}, ["AI_AGENT"]),
            ({"AI_AGENT": "codex"}, []),
            ({"AI_AGENT": "pip"}, []),
            ({"AI_AGENT": ""}, []),
            ({"PI_CODING_AGENT": "true"}, ["PI_CODING_AGENT"]),
            ({"PI_CODING_AGENT": "1"}, ["PI_CODING_AGENT"]),
            ({"PI_CODING_AGENT": ""}, []),
            ({"AI_AGENT": "pi", "PI_CODING_AGENT": "true"}, ["AI_AGENT", "PI_CODING_AGENT"]),
            ({"PI_CODING_AGENT_DIR": "agent folder", "ai_agent": "pi"}, []),
        ]
        for environ, expected in cases:
            with self.subTest(environ=environ):
                self.assertEqual(expected, review_config.pi_markers(environ))

    def test_a_pi_session_is_refused_naming_its_markers_whatever_host_it_names(self) -> None:
        for host in (None, "claude-code", "codex", "copilot-cli"):
            for environ, markers in (
                ({"AI_AGENT": "pi"}, "AI_AGENT"),
                ({"PI_CODING_AGENT": "true"}, "PI_CODING_AGENT"),
                ({"AI_AGENT": "pi", "PI_CODING_AGENT": "true"}, "AI_AGENT and PI_CODING_AGENT"),
            ):
                with self.subTest(host=host, environ=environ):
                    with self.assertRaises(ConfigurationError) as raised:
                        review_config.refuse_pi(environ, host)
                    self.assertEqual(pi_session_refusal(markers), str(raised.exception))

    def test_the_pi_host_is_refused_as_support_in_progress_with_or_without_the_markers(self) -> None:
        for environ in ({}, {"AI_AGENT": "pi", "PI_CODING_AGENT": "true"}):
            with self.subTest(environ=environ):
                with self.assertRaises(ConfigurationError) as raised:
                    review_config.refuse_pi(environ, "pi")
                self.assertEqual(PI_HOST_REFUSAL, str(raised.exception))

    def test_a_session_outside_pi_passes_with_any_supported_host(self) -> None:
        for host in (None, "claude-code", "codex", "copilot-cli"):
            with self.subTest(host=host):
                review_config.refuse_pi({"AI_AGENT": "codex", "PATH": "/usr/bin"}, host)

    def test_the_pi_host_is_a_name_apart_from_the_runtimes_a_configuration_takes(self) -> None:
        self.assertEqual("pi", review_config.PI_HOST)
        self.assertNotIn("pi", review_config.RUNTIME_HOSTS)
