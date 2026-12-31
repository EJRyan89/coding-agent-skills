"""Regression suite for tools/runtime_command_lines.py, with every runtime replaced by a stub.

No test starts Claude Code, Codex, or Copilot CLI: each check is given a stub runner that answers a command line as a
runtime would, from its arguments alone, and a lookup that names a program nobody runs.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, override
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import runtime_support
import search_boundary
from git_client import GitClient, GitError
from skill_roots import sibling_scripts
from test_private_folder import judged_folder_calls, recording_temporary_folders

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))
from review_hosts import COPILOT_SYNC_SESSION_VERSION

from deployer import discovery, platform_support
from deployer import tools as deployer_tools
from tools import captured_samples, claude_stream, outside_review, plugin_canary, runtime_canary, skill_evals_runs
from tools import runtime_command_lines as lines
from tools.runtime_canary import Completed

# Real output, captured with its provenance in tests/fixtures/captured-output/provenance.json.
CAPTURED = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "captured-output"
RECORDED: dict[str, dict[str, Any]] = json.loads((CAPTURED / "provenance.json").read_text(encoding="utf-8"))["samples"]


def sample_text(sample: str) -> str:
    return (CAPTURED / sample).read_text(encoding="utf-8")


def captured(sample: str, status: int, stream: str = "stderr") -> Completed:
    """A start that printed the captured sample on `stream` and exited with `status`, as the capture did."""
    text = sample_text(sample)
    return Completed(status, text, "") if stream == "stdout" else Completed(status, "", text)


# Codex exec's signed-out start before its sign-in refusal: its thread start, then its retries of the unreachable proxy
# until the capture's time limit ended it.
CODEX_THREAD_START = Completed(
    -1, sample_text("codex/signed-out-exec.jsonl"), sample_text("codex/signed-out-exec.stderr.txt"), timed_out=True
)
# Each runtime's signed-out start as its latest release prints it: Codex's sign-in refusal, with the status its error
# exit gives, which the capture did not record.
SIGNED_OUT = {
    "claude": captured("claude/signed-out-stream.jsonl", 1, "stdout"),
    "codex": captured("codex/signed-out-refusal.stderr.txt", 1),
    "copilot": captured("copilot/signed-out-prompt.stderr.txt", 1),
}
# What each runtime's --version printed, on both streams: Copilot CLI's second line and Codex's warning included.
VERSIONS = {
    "claude": Completed(0, sample_text("claude/version.txt"), ""),
    "codex": Completed(0, sample_text("codex/version.txt"), sample_text("codex/version.stderr.txt")),
    "copilot": Completed(0, sample_text("copilot/version.txt"), ""),
}
Answer = Callable[[list[str]], Completed | None]
# The model ID each alias the skill evaluations pin resolves to, pinned here apart from their MODELS.
ALIASES = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-6", "opus": "claude-opus-5-6"}
# Versions the stub prints where a test ages samples against a version of its own, whatever the captures record.
FIXED_VERSIONS = {
    "codex": Completed(0, "codex-cli 0.163.0\n", ""),
    "copilot": Completed(0, "GitHub Copilot CLI 1.0.103.\n", ""),
}


def recorded_version(runtime: str) -> str:
    """The version provenance.json records for the runtime's captured --version, which the reader must find in it."""
    return str(RECORDED[f"{runtime}/version.txt"]["versions"][runtime_support.NAMED_RUNTIMES[runtime]])


def started_on(model: object) -> Completed:
    """Claude Code's captured signed-out start, its init event naming `model`, or no model at all when it is None."""
    first, *rest = sample_text("claude/signed-out-stream.jsonl").split("\n")
    event = json.loads(first)
    del event["model"]
    named = event if model is None else {**event, "model": model}
    return Completed(1, "\n".join([json.dumps(named), *rest]), "")


def rendered(markdown: str) -> str:
    """Markdown's text as a reader sees it: each character entity markdown_line writes read back as its character."""
    return html.unescape(markdown)


def alias_of(arguments: list[str]) -> str | None:
    """The alias a Claude Code command line starts its session on, or None when it starts it on an ID or names none."""
    model = arguments[arguments.index("--model") + 1] if "--model" in arguments else None
    return model if Path(arguments[0]).name == "claude" and model in ALIASES else None


class StubRuntimes:
    """Answers --version and --help, then each command line by `answer`, or as a signed-out runtime does: Claude Code
    started on an alias names the model `aliases` gives it."""

    def __init__(
        self,
        answer: Answer = lambda arguments: None,
        help_text: str | None = None,
        versions: dict[str, Completed] | None = None,
        aliases: dict[str, str] | None = None,
    ) -> None:
        self.answer = answer
        self.help_text = help_text
        self.versions = VERSIONS if versions is None else versions
        self.aliases = ALIASES if aliases is None else aliases
        self.started: list[tuple[list[str], str]] = []

    def __call__(
        self, arguments: list[str], cwd: Path, environment: dict[str, str], timeout: float, stdin: str
    ) -> Completed:
        runtime = Path(arguments[0]).name
        if arguments[1:] == ["--version"]:
            return self.versions[runtime]
        if arguments[-1] == "--help":
            return Completed(0, self.help_text if self.help_text is not None else " ".join(self.started_flags()), "")
        self.started.append((arguments, stdin))
        alias = alias_of(arguments)
        return self.answer(arguments) or (started_on(self.aliases[alias]) if alias else SIGNED_OUT[runtime])

    def started_flags(self) -> list[str]:
        # Every flag any command line passes, so a help listing holds them all.
        return ["-p", "-c", "-C", *(flag for flags in KNOWN_FLAGS.values() for flag in flags)]


# The flags each runtime's command lines pass on this platform, read from the builders through the check itself.
KNOWN_FLAGS: dict[str, list[str]] = {}


def refusing(refusal: Completed) -> Answer:
    """An answer that refuses every command line with `refusal`."""
    return lambda arguments: refusal


def on_alias(alias: str, start: Completed) -> Answer:
    """An answer that starts Claude Code on `alias` as `start`, and every other command line as signed out."""
    return lambda arguments: start if alias_of(arguments) == alias else None


class RuntimeCommandLinesTestCase(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="runtime-command-lines-test.")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        # Nothing here may start a real runtime or read the real PATH's GitHub CLI.
        patcher = mock.patch.object(platform_support, "find_on_path", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)
        for runtime in runtime_canary.RUNTIMES:
            if runtime not in KNOWN_FLAGS:
                built = lines.command_lines(
                    runtime, runtime, self.root / f"flags-{runtime}", {}, COPILOT_SYNC_SESSION_VERSION
                )
                KNOWN_FLAGS[runtime] = [flag for line in built for flag in line.flags]

    def check(
        self, stub: StubRuntimes, runtimes: tuple[str, ...] = runtime_canary.RUNTIMES, run: str = "run"
    ) -> list[str]:
        """The lines a run printed, each its fact's line; the facts themselves are left in self.facts."""
        printed: list[str] = []
        self.facts = lines.run(
            runtimes, 5, self.root / run, runner=stub, which=lambda name: name, say=printed.append, samples=()
        )
        found = [fact.line for fact in self.facts]
        self.assertEqual(printed, found)
        return found


class AcceptedTests(RuntimeCommandLinesTestCase):
    def test_every_command_line_a_signed_out_runtime_reaches_is_accepted(self) -> None:
        found = self.check(StubRuntimes())
        self.assertEqual(
            [f"VERSION {runtime} {recorded_version(runtime)}" for runtime in ("claude", "codex", "copilot")],
            [line for line in found if line.startswith("VERSION ")],
        )
        outcomes = [line for line in found if not line.startswith("VERSION ")]
        self.assertTrue(outcomes)
        self.assertTrue(all(line.startswith("ACCEPTED ") and "UNLISTED" not in line for line in outcomes), outcomes)
        self.assertIn("ACCEPTED copilot review-host", outcomes)
        self.assertIn("ACCEPTED codex runtime-canary", outcomes)
        self.assertIn("ACCEPTED claude skill-evals-trigger", outcomes)
        self.assertFalse(any(fact.kind in lines.FAILING for fact in self.facts))

    def test_a_command_that_finishes_with_status_zero_is_accepted(self) -> None:
        found = self.check(StubRuntimes(lambda arguments: Completed(0, "[]", "")), ("codex",))
        self.assertIn("ACCEPTED codex skill-listing", found)

    def test_a_flag_its_help_does_not_list_is_named_but_accepted_when_the_start_is(self) -> None:
        found = self.check(StubRuntimes(help_text="--output-format --verbose"), ("claude",))
        trigger = next(line for line in found if line.startswith("ACCEPTED claude skill-evals-trigger "))
        self.assertIn('UNLISTED "-p --model', trigger)
        self.assertIn("--max-turns", trigger)
        self.assertFalse(any(fact.kind in lines.FAILING for fact in self.facts))

    def test_the_review_host_and_the_outside_review_get_their_prompt_on_stdin_and_the_others_nothing(self) -> None:
        stub = StubRuntimes()
        self.check(stub, ("codex", "copilot"))
        stdins = {tuple(arguments): stdin for arguments, stdin in stub.started}
        review = next(
            arguments for arguments in stdins if any(word.startswith("--allow-tool=write(") for word in arguments)
        )
        copilot_outside = next(
            arguments for arguments in stdins if {"--deny-tool=shell", "--deny-tool=write"} <= set(arguments)
        )
        codex_outside = next(arguments for arguments in stdins if "read-only" in arguments)
        prompted = {review, copilot_outside, codex_outside}
        self.assertEqual(3, len(prompted))
        for arguments in prompted:
            self.assertEqual(lines.REQUEST, stdins[arguments])
        self.assertEqual({""}, {stdin for arguments, stdin in stdins.items() if arguments not in prompted})


class SearchBoundaryTests(RuntimeCommandLinesTestCase):
    def test_every_command_line_and_its_help_start_in_a_folder_that_is_its_own_git_root(self) -> None:
        # Copilot CLI and Claude Code read project skills and agents from every folder above one outside any
        # repository, the shared temporary directory among them, so each line starts where that search ends.
        tops: dict[str, set[bool]] = {}
        stub = StubRuntimes()
        git = GitClient(timeout=60)

        def runner(
            arguments: list[str], cwd: Path, environment: dict[str, str], timeout: float, stdin: str
        ) -> Completed:
            top = git.rev_parse_path("--show-toplevel", directory=cwd)
            own = top is not None and top.resolve() == cwd.resolve()
            # A version probe reads no configuration, and runs before the home is made.
            if list(arguments[1:]) != ["--version"]:
                tops.setdefault(" ".join(arguments[:2]), set()).add(own)
            return stub(arguments, cwd, environment, timeout, stdin)

        self.facts = lines.run(
            runtime_canary.RUNTIMES,
            5,
            self.root / "run",
            runner=runner,
            which=lambda name: name,
            say=lambda _: None,
            samples=(),
        )
        found = [fact.line for fact in self.facts]
        self.assertTrue(any(line.startswith("ACCEPTED copilot skill-listing") for line in found), found)
        self.assertTrue(tops)
        self.assertEqual({}, {started: owns for started, owns in tops.items() if owns != {True}})


class UnboundedHomeTests(RuntimeCommandLinesTestCase):
    def test_a_home_git_cannot_make_its_own_repository_is_unsafe_for_its_runtime_alone(self) -> None:
        real = search_boundary.bound_search
        failure = GitError("git init failed:\nfatal: cannot make it\n", returncode=128)

        def bound(folder: Path, git: GitClient | None = None) -> None:
            if folder.parent.name == "codex":
                raise failure
            real(folder, git)

        stub = StubRuntimes()
        with mock.patch.object(search_boundary, "bound_search", bound):
            found = self.check(stub)
        self.assertEqual(
            [
                'UNSAFE codex "git could not make the home a repository of its own, so a runtime started there would '
                'read project skills and agents from the folders above it: git init failed: fatal: cannot make it"'
            ],
            [line for line in found if " codex" in line],
        )
        self.assertEqual([], [arguments for arguments, _ in stub.started if Path(arguments[0]).name == "codex"])
        self.assertIn("ACCEPTED claude skill-evals-trigger", found)
        self.assertTrue(any(line.startswith("ACCEPTED copilot skill-listing") for line in found), found)
        self.assertTrue(lines.failed(self.facts))


def help_answering(answer: Completed) -> lines.Starter:
    """A signed-out runtime whose every help answers `answer`."""
    stub = StubRuntimes()

    def runner(arguments: list[str], cwd: Path, environment: dict[str, str], timeout: float, stdin: str) -> Completed:
        return answer if arguments[-1] == "--help" else stub(arguments, cwd, environment, timeout, stdin)

    return runner


class HelpTests(RuntimeCommandLinesTestCase):
    def test_a_help_that_could_not_be_read_fails_and_lists_no_flag_unlisted(self) -> None:
        refused = "error: unrecognized subcommand 'exec'\n"
        for index, (answer, reason) in enumerate(
            (
                (
                    Completed(-1, "", "", error="cannot run codex: Access is denied"),
                    "cannot run codex: Access is denied",
                ),
                (Completed(-1, "", "", timed_out=True), "its help did not finish within 5 seconds"),
                (Completed(2, "", refused), "its help exited with status 2: error: unrecognized subcommand 'exec'"),
                (Completed(-15, "", "stopped"), "its help exited with status -15 (status SIGTERM): stopped"),
                (
                    Completed(3_221_225_477, "", "stopped"),
                    "its help exited with status 3221225477 (status 0xC0000005): stopped",
                ),
            )
        ):
            with self.subTest(reason=reason):
                self.facts = lines.run(
                    ("codex",),
                    5,
                    self.root / str(index),
                    runner=help_answering(answer),
                    which=lambda name: name,
                    say=lambda line: None,
                    samples=(),
                )
                found = [fact.line for fact in self.facts]
                failed = [line for line in found if line.startswith("HELP_FAILED codex ")]
                self.assertEqual(len([line for line in found if line.startswith("ACCEPTED ")]), len(failed), found)
                self.assertTrue(failed)
                self.assertTrue(all(f' "{reason}' in line for line in failed), failed)
                self.assertFalse(any("UNLISTED" in line for line in found), found)
                self.assertTrue(lines.failed(self.facts))
                self.assertIn(f"{len(failed)} line(s) failed.", lines.summary(self.facts))

    def test_a_help_that_ran_fails_nothing(self) -> None:
        self.assertEqual("", lines.help_failure(Completed(0, "Usage: codex exec", ""), 5))


class StartTests(unittest.TestCase):
    def test_a_start_is_the_runtime_canarys_run_with_its_stdin(self) -> None:
        finished = Completed(0, "out", "")
        with mock.patch.object(runtime_canary, "run_process", return_value=finished) as run_process:
            self.assertIs(finished, lines.start(["copilot", "-p"], Path("here"), {"A": "1"}, 7.0, "the prompt"))
        run_process.assert_called_once_with(["copilot", "-p"], Path("here"), {"A": "1"}, 7.0, b"the prompt")

    def test_a_real_program_reads_only_the_stdin_it_is_given_where_it_is_started(self) -> None:
        program = [sys.executable, "-B", "-c", "import os, sys; print(sys.stdin.read()[::-1]); print(os.getcwd())"]
        with tempfile.TemporaryDirectory() as directory:
            started = lines.start(program, Path(directory), dict(os.environ), 30.0, "abc")
            nothing = lines.start(program, Path(directory), dict(os.environ), 30.0, "")
            here = os.path.realpath(directory)
        self.assertEqual(0, started.returncode)
        read, cwd = started.stdout.splitlines()
        self.assertEqual(("cba", here), (read, os.path.realpath(cwd)))
        self.assertEqual("", nothing.stdout.splitlines()[0])


class PluginCommandTests(RuntimeCommandLinesTestCase):
    def test_every_plugin_command_the_plugin_canary_starts_is_built_and_started_in_its_order(self) -> None:
        found = lines.command_lines("claude", "claude", self.root / "c", {}, None)
        names = [line.name for line in found if line.arguments[1:2] == ["plugin"]]
        self.assertEqual(
            [
                "plugin-canary-validate",
                "plugin-canary-marketplace",
                "plugin-canary-install",
                "plugin-canary-list",
                "plugin-canary-details",
            ],
            names,
        )
        built = {line.name: line for line in found}
        marketplace = self.root / "c" / "marketplace"
        self.assertEqual(
            ["claude", "plugin", "validate", "--strict", str(marketplace / "coding-agent-skills")],
            built["plugin-canary-validate"].arguments,
        )
        self.assertEqual(
            ["claude", "plugin", "marketplace", "add", str(marketplace)], built["plugin-canary-marketplace"].arguments
        )
        install = built["plugin-canary-install"]
        self.assertEqual(["plugin", "install", "coding-agent-skills@canary"], install.subcommand)
        self.assertEqual(["--config"], install.flags)
        self.assertIn("--strict", built["plugin-canary-validate"].flags)
        self.assertEqual(["--json"], built["plugin-canary-list"].flags)
        self.assertTrue((marketplace / ".claude-plugin" / "marketplace.json").is_file())

    def test_each_plugin_command_is_the_one_its_builder_returns(self) -> None:
        for builder, name in (
            ("validate_command", "plugin-canary-validate"),
            ("marketplace_command", "plugin-canary-marketplace"),
            ("install_command", "plugin-canary-install"),
            ("list_command", "plugin-canary-list"),
            ("details_command", "plugin-canary-details"),
        ):
            with self.subTest(builder=builder):
                sentinel = ["claude", "plugin", f"--from-{builder}"]
                with mock.patch.object(plugin_canary, builder, return_value=sentinel):
                    found = lines.command_lines("claude", "claude", self.root / builder, {}, None)
                self.assertEqual(sentinel, next(line for line in found if line.name == name).arguments)


class RefusedTests(RuntimeCommandLinesTestCase):
    def test_a_removed_flag_is_named_and_fails(self) -> None:
        removed = Completed(1, "", "error: --no-remote was removed. Use /remote off in a session.\n")
        stub = StubRuntimes(lambda arguments: removed if "--sync-session=off" in arguments else None)
        found = self.check(stub, ("copilot",))
        self.assertIn(
            'REMOVED copilot review-host --no-remote "error: --no-remote was removed. Use /remote off in a session."',
            found,
        )
        self.assertIn("ACCEPTED copilot skill-listing", found)
        self.assertTrue(lines.failed(self.facts))

    def test_an_unknown_option_is_named_whichever_parser_refuses_it(self) -> None:
        for runtime, message, flag in (
            ("claude", "error: unknown option '--bare-flag'\n", "--bare-flag"),
            ("codex", "error: unexpected argument '--ephemeral' found\n\nUsage: codex exec [OPTIONS]\n", "--ephemeral"),
        ):
            with self.subTest(runtime=runtime):
                found = self.check(StubRuntimes(refusing(Completed(2, "", message))), (runtime,))
                self.assertTrue(any(line.startswith(f"REMOVED {runtime} runtime-canary {flag} ") for line in found))
                self.assertTrue(lines.failed(self.facts))

    def test_a_command_line_that_does_not_parse_for_another_reason_is_refused(self) -> None:
        refusal = Completed(2, "", "error: invalid value 'workspace-write' for '--sandbox <SANDBOX_MODE>'\n")
        stub = StubRuntimes(lambda arguments: refusal if "exec" in arguments else None)
        found = self.check(stub, ("codex",))
        self.assertIn(
            "REFUSED codex runtime-canary \"error: invalid value 'workspace-write' for '--sandbox <SANDBOX_MODE>'\"",
            found,
        )
        self.assertTrue(lines.failed(self.facts))


class CapturedTests(RuntimeCommandLinesTestCase):
    """Each runtime's own refusal of a flag and its own signed-out start, as it printed them, read as what they are."""

    def test_each_runtimes_real_refusal_of_a_flag_is_read_as_one(self) -> None:
        for index, (runtime, sample, status, line) in enumerate(
            (
                ("claude", "claude/unknown-flag.stderr.txt", 1, "REMOVED claude runtime-canary --no-such-flag "),
                ("codex", "codex/exec-unknown-flag.stderr.txt", 2, "REMOVED codex runtime-canary --no-such-flag "),
                ("copilot", "copilot/retired-flag.stderr.txt", 1, "REMOVED copilot runtime-canary --remote "),
                (
                    "copilot",
                    "copilot/unknown-flag.stderr.txt",
                    1,
                    'REFUSED copilot runtime-canary "error: Invalid command format."',
                ),
            )
        ):
            with self.subTest(sample=sample):
                found = self.check(StubRuntimes(refusing(captured(sample, status))), (runtime,), f"run-{index}")
                self.assertTrue(any(found_line.startswith(line) for found_line in found), found)
                self.assertTrue(lines.failed(self.facts))

    def test_each_runtimes_real_signed_out_start_is_accepted(self) -> None:
        for index, (runtime, sample, start) in enumerate(
            (
                ("claude", "claude/signed-out-stream.jsonl", SIGNED_OUT["claude"]),
                ("codex", "codex/signed-out-refusal.stderr.txt", SIGNED_OUT["codex"]),
                ("codex", "codex/signed-out-exec.jsonl", CODEX_THREAD_START),
                ("copilot", "copilot/signed-out-prompt.stderr.txt", SIGNED_OUT["copilot"]),
            )
        ):
            with self.subTest(sample=sample):
                found = self.check(StubRuntimes(refusing(start)), (runtime,), f"run-{index}")
                self.assertIn(f"ACCEPTED {runtime} runtime-canary", found)
                # Every line the runtime builds, each session's and each listing's, is judged by the same start.
                self.assertFalse(lines.failed(self.facts), found)

    def test_a_flag_refusal_beside_the_sign_in_refusal_is_still_read_as_one(self) -> None:
        # The sign-in refusal accepts a start only when no argument refusal is there: Codex parses its arguments
        # before it asks for a sign-in, and the check reads a refusal first whatever else the start printed.
        refusal = sample_text("codex/exec-unknown-flag.stderr.txt") + sample_text("codex/signed-out-refusal.stderr.txt")
        found = self.check(StubRuntimes(refusing(Completed(2, "", refusal))), ("codex",))
        self.assertTrue(any(line.startswith("REMOVED codex runtime-canary --no-such-flag ") for line in found), found)
        self.assertTrue(lines.failed(self.facts))

    def test_a_sample_of_an_older_version_than_the_installed_one_is_behind_and_never_fails(self) -> None:
        samples = [
            captured_samples.Sample("codex/old.txt", {"codex": (0, 162, 0)}, "2026-10-01", "a start"),
            captured_samples.Sample("codex/current.txt", {"codex": (0, 163, 0)}, "2026-10-01", "a start"),
            captured_samples.Sample("copilot/old.txt", {"copilot-cli": (1, 0, 1)}, "2026-10-01", "a start"),
        ]
        self.facts = lines.run(
            ("codex", "copilot"),
            5,
            self.root / "run",
            runner=StubRuntimes(versions=FIXED_VERSIONS),
            which=lambda name: name,
            say=lambda _: None,
            samples=samples,
        )
        found = [fact.line for fact in self.facts]
        # Each line names the runtime as the tool does, copilot, though its sample records copilot-cli.
        self.assertEqual(
            [
                "VERSION codex 0.163.0",
                "SAMPLE_BEHIND codex codex/old.txt 0.162.0 0.163.0",
                "VERSION copilot 1.0.103",
                "SAMPLE_BEHIND copilot copilot/old.txt 1.0.1 1.0.103",
            ],
            [line for line in found if line.startswith(("VERSION ", "SAMPLE_BEHIND "))],
        )
        self.assertFalse(lines.failed(self.facts))
        self.assertIn("| codex | codex/old.txt | SAMPLE_BEHIND 0.162.0 0.163.0 |", rendered(lines.summary(self.facts)))

    def test_a_sample_whose_path_holds_a_space_is_named_whole_in_the_summary(self) -> None:
        # The summary reads the values the run carries, so a space in the path moves no later field.
        samples = [captured_samples.Sample("codex/old run.txt", {"codex": (0, 162, 0)}, "2026-10-01", "a start")]
        found = lines.run(
            ("codex",),
            5,
            self.root / "run",
            runner=StubRuntimes(versions=FIXED_VERSIONS),
            which=lambda name: name,
            say=lambda _: None,
            samples=samples,
        )
        self.assertIn("SAMPLE_BEHIND codex codex/old run.txt 0.162.0 0.163.0", [fact.line for fact in found])
        self.assertIn("| codex | codex/old run.txt | SAMPLE_BEHIND 0.162.0 0.163.0 |", rendered(lines.summary(found)))

    def test_without_samples_given_a_run_ages_the_ones_this_checkout_records(self) -> None:
        # A release newer than every recorded Codex sample, so each is behind whatever versions the captures record.
        newest = max(
            tuple(map(int, str(sample["versions"]["codex"]).split(".")))
            for sample in RECORDED.values()
            if "codex" in sample["versions"]
        )
        installed = f"{newest[0]}.{newest[1] + 1}.0"
        expected = [
            f"SAMPLE_BEHIND codex {path} {sample['versions']['codex']} {installed}"
            for path, sample in RECORDED.items()
            if "codex" in sample["versions"]
        ]
        facts = lines.run(
            ("codex",),
            5,
            self.root / "run",
            runner=StubRuntimes(versions={"codex": Completed(0, f"codex-cli {installed}\n", "")}),
            which=lambda name: name,
            say=lambda _: None,
        )
        self.assertEqual(expected, [fact.line for fact in facts if fact.kind == "SAMPLE_BEHIND"])
        self.assertTrue(expected)


class ModelAliasTests(RuntimeCommandLinesTestCase):
    """The model ID each alias the skill evaluations pin resolves to, read from the init event of its own start."""

    def test_an_alias_that_resolves_to_another_id_is_named_and_never_fails(self) -> None:
        stub = StubRuntimes(aliases={**ALIASES, "sonnet": "claude-sonnet-5-7"})
        found = self.check(stub, ("claude",))
        self.assertEqual(
            ["MODEL_DIFFERS claude sonnet claude-sonnet-5-6 claude-sonnet-5-7"],
            [line for line in found if line.startswith("MODEL_DIFFERS")],
        )
        self.assertIn("ACCEPTED claude model-alias-sonnet", found)
        self.assertFalse(lines.failed(self.facts))
        self.assertIn(
            "| claude | sonnet | MODEL_DIFFERS claude-sonnet-5-6 claude-sonnet-5-7 |",
            rendered(lines.summary(self.facts)),
        )

    def test_an_older_runtime_whose_alias_is_the_older_id_differs_too(self) -> None:
        found = self.check(StubRuntimes(aliases={**ALIASES, "opus": "claude-opus-5-5"}), ("claude",))
        self.assertIn("MODEL_DIFFERS claude opus claude-opus-5-6 claude-opus-5-5", found)

    def test_each_alias_is_started_once_and_one_on_its_pinned_id_is_not_named(self) -> None:
        # A dated suffix names the same model, as it does in a run's messages.
        stub = StubRuntimes(aliases={**ALIASES, "haiku": "claude-haiku-5-5-20261001"})
        found = self.check(stub, ("claude",))
        self.assertEqual(
            ["haiku", "sonnet", "opus"], [alias for words, _ in stub.started if (alias := alias_of(words))]
        )
        for alias in ALIASES:
            self.assertIn(f"ACCEPTED claude model-alias-{alias}", found)
        self.assertFalse([line for line in found if line.startswith("MODEL_DIFFERS")], found)
        self.assertFalse(lines.failed(self.facts))

    def test_an_alias_whose_start_names_no_model_fails(self) -> None:
        # Each start is past its arguments, so the command line alone would be accepted.
        no_model = "its init event names no model"
        no_init = "its stream holds no init event"
        refused = "line 1 of the session's stream is a JSON array, not an event object"
        signed_out = SIGNED_OUT["claude"].stdout.split("\n", 1)[1]
        for index, (start, reason) in enumerate(
            (
                (started_on(None), no_model),
                (started_on(""), no_model),
                (started_on(["claude-sonnet-5-6"]), no_model),
                (Completed(1, signed_out, ""), no_init),
                (Completed(1, "", "Not logged in"), no_init),
                (Completed(0, "", ""), no_init),
                (Completed(1, f'["init"]\n{signed_out}', ""), refused),
            )
        ):
            with self.subTest(index=index):
                stub = StubRuntimes(on_alias("sonnet", start))
                found = self.check(stub, ("claude",), f"run-{index}")
                self.assertEqual(
                    [f'FAILED claude model-alias-sonnet "{reason}"'],
                    [line for line in found if "sonnet" in line],
                )
                self.assertTrue(lines.failed(self.facts))

    def test_an_alias_whose_start_never_reaches_the_session_fails(self) -> None:
        for index, (start, reason) in enumerate(
            (
                (Completed(1, "", "Error: something else"), "Error: something else"),
                (
                    Completed(-1, "", "", timed_out=True),
                    "it showed no session start within 5 seconds: it printed nothing",
                ),
            )
        ):
            with self.subTest(index=index):
                stub = StubRuntimes(on_alias("opus", start))
                found = self.check(stub, ("claude",), f"run-{index}")
                self.assertIn(f'FAILED claude model-alias-opus "{reason}"', found)
                self.assertTrue(lines.failed(self.facts))

    def test_each_alias_is_started_by_the_builder_of_a_trigger_session(self) -> None:
        with mock.patch.object(
            skill_evals_runs, "request_command", side_effect=lambda *words: ["claude", *words[1:]]
        ) as built:
            found = lines.command_lines("claude", "claude", self.root / "c", {}, None)
        self.assertEqual(
            {f"model-alias-{alias}": ["claude", lines.REQUEST, alias] for alias in ALIASES},
            {line.name: line.arguments for line in found if line.name.startswith("model-alias-")},
        )
        self.assertEqual(4, built.call_count)


class FailedTests(RuntimeCommandLinesTestCase):
    def test_a_runtime_that_cannot_start_fails_with_why(self) -> None:
        stub = StubRuntimes(lambda arguments: Completed(-1, "", "", error="cannot run copilot: Access is denied"))
        found = self.check(stub, ("copilot",))
        self.assertIn('FAILED copilot skill-listing "cannot run copilot: Access is denied"', found)

    def test_an_end_short_of_the_session_fails_with_the_runtimes_own_message(self) -> None:
        stub = StubRuntimes(lambda arguments: Completed(1, "", "Error: --agents file not found: x\n"))
        found = self.check(stub, ("claude",))
        self.assertIn('FAILED claude skill-evals-review "Error: --agents file not found: x"', found)

    def test_a_start_that_shows_no_session_by_the_time_limit_fails(self) -> None:
        stub = StubRuntimes(lambda arguments: Completed(-1, "", "", timed_out=True))
        found = self.check(stub, ("copilot",))
        self.assertIn(
            'FAILED copilot review-host "it showed no session start within 5 seconds: it printed nothing"',
            found,
        )

    def test_an_end_that_printed_nothing_is_named_by_its_exit_status(self) -> None:
        for code, stated in (
            (3, "3"),
            (-15, "-15 (status SIGTERM)"),
            (3_221_225_477, "3221225477 (status 0xC0000005)"),
        ):
            with self.subTest(code=code):
                self.assertEqual(
                    f"exited with status {stated} and printed nothing", lines.own_message(Completed(code, "", ""))
                )

    def test_a_runtime_that_is_not_installed_is_missing_and_fails(self) -> None:
        printed: list[str] = []
        self.facts = lines.run(
            ("codex",), 5, self.root, runner=StubRuntimes(), which=lambda name: None, say=printed.append
        )
        found = [fact.line for fact in self.facts]
        # The reason is the one the module's documentation promises for MISSING.
        promised = next(line for line in (lines.__doc__ or "").splitlines() if line.startswith('  MISSING <runtime> "'))
        reason = promised.split('"<reason>"', 1)[1].strip().removesuffix("; exit 1")
        self.assertEqual([f'MISSING codex "{reason}"'], found)
        self.assertTrue(lines.failed(self.facts))


class BuilderTests(RuntimeCommandLinesTestCase):
    def test_each_command_line_is_the_one_its_builder_returns(self) -> None:
        sentinel = ["claude", "--from-the-builder"]
        with mock.patch.object(runtime_canary, "run_command", return_value=sentinel) as built:
            found = lines.command_lines("claude", "claude", self.root / "c", {}, None)
        self.assertEqual(sentinel, next(line for line in found if line.name == "runtime-canary").arguments)
        built.assert_called_once()
        with mock.patch.object(claude_stream, "context_command", return_value=sentinel) as built:
            found = lines.command_lines("claude", "claude", self.root / "d", {}, None)
        self.assertEqual(sentinel, next(line for line in found if line.name == "import-records").arguments)
        built.assert_called_once_with("claude")

    def test_copilot_lines_follow_the_version_the_runtime_prints(self) -> None:
        before = lines.command_lines("copilot", "copilot", self.root / "before", {}, (1, 0, 102))
        after = lines.command_lines("copilot", "copilot", self.root / "after", {}, (1, 0, 103))
        for line in before[:2]:
            self.assertIn("--no-remote", line.flags)
        for line in after[:2]:
            self.assertIn("--sync-session", line.flags)
            self.assertNotIn("--no-remote", line.flags)

    def test_the_outside_review_lines_are_the_ones_its_builders_return_with_the_prompt_on_stdin(self) -> None:
        codex_sentinel = ["codex", "exec", "--from-the-builder"]
        copilot_sentinel = ["copilot", "--from-the-builder"]
        with (
            mock.patch.object(outside_review, "codex_command", return_value=codex_sentinel) as codex,
            mock.patch.object(outside_review, "copilot_command", return_value=copilot_sentinel) as copilot,
        ):
            found = [
                *lines.command_lines("codex", "codex", self.root / "codex", {}, None),
                *lines.command_lines("copilot", "copilot", self.root / "copilot", {}, (1, 0, 102)),
            ]
        built = {(line.runtime, line.name): line for line in found}
        for runtime, sentinel in (("codex", codex_sentinel), ("copilot", copilot_sentinel)):
            line = built[runtime, "outside-review"]
            self.assertEqual(sentinel, line.arguments)
            self.assertEqual(lines.REQUEST, line.stdin)
            self.assertEqual(self.root / runtime / "home", line.cwd)
        codex.assert_called_once_with("codex", self.root / "codex" / "home", self.root / "codex" / "outside-review.md")
        copilot.assert_called_once_with("copilot", self.root / "copilot" / "home", (1, 0, 102))

    def test_the_copilot_outside_review_line_follows_the_version_the_runtime_prints(self) -> None:
        for version, kept, gone in (
            ((1, 0, 102), "--no-remote", "--sync-session"),
            ((1, 0, 103), "--sync-session", "--no-remote"),
            (None, "--sync-session", "--no-remote"),
        ):
            with self.subTest(version=version):
                found = lines.command_lines("copilot", "copilot", self.root / str(version), {}, version)
                line = next(line for line in found if line.name == "outside-review")
                self.assertIn(kept, line.flags)
                self.assertNotIn(gone, line.flags)

    def test_the_review_host_line_adds_only_the_run_directory_with_the_reviewer_and_isolation_inside_it(self) -> None:
        root = self.root / "review"
        review = next(
            line for line in lines.command_lines("copilot", "copilot", root, {}, None) if line.name == "review-host"
        )
        run = root / "review-run"
        self.assertEqual([f"--add-dir={run}"], [argument for argument in review.arguments if "--add-dir" in argument])
        self.assertEqual(run / "copilot-isolation-1" / "workspace", review.cwd)
        self.assertTrue((run / "reviewer").is_dir(), "the reviewer is below the run directory, never added")
        self.assertTrue((review.cwd / ".git").is_dir(), "the workspace is a git repository of its own")
        settings = json.loads((run / "copilot-isolation-1" / "copilot-home" / "settings.json").read_text("utf-8"))
        self.assertEqual({str(run), str(run.resolve())}, set(settings["ignoredSkillsLocations"]))
        self.assertEqual(str(run / "copilot-isolation-1" / "copilot-home"), review.environment["COPILOT_HOME"])

    def test_each_catalogued_runtime_has_command_lines_of_its_own_and_no_other_gets_copilots(self) -> None:
        for runtime, name in runtime_support.RUNTIME_NAMES.items():
            with self.subTest(runtime=runtime):
                found = lines.command_lines(name, name, self.root / name, {}, None)
                self.assertEqual({name}, {line.runtime for line in found})
        with self.assertRaisesRegex(ValueError, "no command lines for pi"):
            lines.command_lines("pi", "pi", self.root / "pi", {}, None)

    def test_the_deployer_commands_come_from_its_exported_builders(self) -> None:
        self.assertEqual(["codex", "app-server"], discovery.listing_command("codex", "codex"))
        self.assertEqual(["copilot", "skill", "list", "--json"], discovery.listing_command("copilot", "copilot"))
        with self.assertRaisesRegex(ValueError, "no skill listing for claude"):
            discovery.listing_command("claude", "claude")
        self.assertEqual(["codex", "debug", "prompt-input"], discovery.catalog_command("codex"))
        self.assertEqual(
            ["codex", "--sandbox", "workspace-write", "debug", "prompt-input"],
            deployer_tools.codex_sandbox_command("codex"),
        )
        found = {line.name: line.arguments for line in lines.command_lines("codex", "codex", self.root / "c", {}, None)}
        self.assertEqual(["codex", "app-server"], found["skill-listing"])
        self.assertEqual(["codex", "debug", "prompt-input"], found["skill-catalog"])

    def test_flags_and_subcommands_are_read_from_the_arguments(self) -> None:
        line = lines.CommandLine(
            "codex", "x", ["codex", "exec", "--json", "-C", "dir", "--allow-tool=shell(a)", "prompt"], self.root, {}
        )
        self.assertEqual(["exec"], line.subcommand)
        self.assertEqual(["--json", "-C", "--allow-tool"], line.flags)
        self.assertTrue(lines.listed("--json", "  --json  Print events"))
        self.assertFalse(lines.listed("--json", "  --json-schema <file>"))


class SignedOutTests(unittest.TestCase):
    def test_each_catalogued_runtime_s_folder_is_moved_by_its_variable(self) -> None:
        # The changelog watch reads the variables from this module's own literal, so it is checked, never derived.
        homes = {variable: folder for folder, variable in runtime_support.CONFIGURATION_HOMES.values()}
        self.assertEqual({**homes, "GH_CONFIG_DIR": ".gh"}, lines.CONFIGURATION_FOLDERS)

    def test_the_environment_keeps_no_credential_and_points_every_home_inside_the_throwaway_one(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "home"
            base = {"PATH": "bin", "GH_TOKEN": "t", "ANTHROPIC_API_KEY": "k", "CLAUDE_CODE_USE_BEDROCK": "1"}
            with (
                mock.patch.dict(os.environ, base, clear=True),
                mock.patch.object(platform_support, "find_on_path", return_value=None),
            ):
                environment = lines.signed_out(home, "runtime")
            self.assertEqual("bin", environment["PATH"])
            for name in ("GH_TOKEN", "ANTHROPIC_API_KEY", "CLAUDE_CODE_USE_BEDROCK"):
                self.assertNotIn(name, environment)
            for name in ("HOME", "CLAUDE_CONFIG_DIR", "CODEX_HOME", "COPILOT_HOME", "GH_CONFIG_DIR"):
                self.assertTrue(Path(environment[name]).is_relative_to(home), name)
            self.assertEqual("http://127.0.0.1:9", environment["HTTPS_PROXY"])
            self.assertEqual("false", environment["COPILOT_AUTO_UPDATE"])

    def test_platform_starting_variables_survive_and_others_do_not(self) -> None:
        base = {**dict.fromkeys(platform_support.STARTING_VARIABLES, "kept"), "OPENAI_API_KEY": "secret"}
        environment = platform_support.signed_out_environment(base, Path("home"))
        self.assertNotIn("OPENAI_API_KEY", environment)
        self.assertEqual(str(Path("home")), environment["HOME"])
        for name in platform_support.STARTING_VARIABLES:
            self.assertEqual("kept", environment[name])

    def test_starting_variables_are_matched_as_this_platform_matches_a_name(self) -> None:
        # Windows reports the system's variables upper-cased, as SYSTEMROOT, COMSPEC, and PROGRAMFILES, and matches a
        # name in any case; elsewhere a name matches only as written.
        folded = {name.upper(): "kept" for name in platform_support.STARTING_VARIABLES}
        folded.update({name.lower(): "kept" for name in platform_support.STARTING_VARIABLES})
        environment = platform_support.signed_out_environment(folded, Path("home"))
        kept = {name for name in folded if name in environment}
        if sys.platform == "win32":
            self.assertLessEqual({"SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "PROGRAMFILES", "PROGRAMFILES(X86)"}, kept)
            self.assertEqual(set(folded), kept)
        else:
            self.assertEqual({"PATH", "TMPDIR", "LANG", "LC_ALL"}, kept)

    def test_github_cli_is_left_off_the_path_and_refused_beside_the_runtime(self) -> None:
        separator = os.pathsep
        holds_gh = {"gh-dir", "shared", "shared/", "./shared"}

        def find(name: str, search_path: str) -> str | None:
            if name == "node":
                return None
            return f"{search_path}/gh" if name == "gh" and search_path in holds_gh else None

        with mock.patch.object(platform_support, "find_on_path", side_effect=find):
            self.assertEqual(
                separator.join(["tools", "runtime-dir"]),
                lines.without_gh(separator.join(["tools", "gh-dir", "runtime-dir"]), "runtime-dir/copilot"),
            )
            # A search path spells the runtime's folder as it likes, and every spelling of it is the runtime's folder.
            for spelling in ("shared", "shared/", "./shared"):
                with self.subTest(spelling=spelling), self.assertRaisesRegex(lines.Unsafe, "GitHub CLI is in "):
                    lines.without_gh(separator.join(["tools", spelling]), "shared/copilot")

    def test_a_runtime_that_cannot_be_signed_out_starts_nothing(self) -> None:
        stub = StubRuntimes()
        with (
            tempfile.TemporaryDirectory() as temporary,
            mock.patch.object(lines, "signed_out", side_effect=lines.Unsafe("GitHub CLI is in shared")),
        ):
            self.facts = lines.run(
                ("copilot",), 5, Path(temporary), runner=stub, which=lambda name: name, say=lambda _: None
            )
            found = [fact.line for fact in self.facts]
        self.assertEqual(['UNSAFE copilot "GitHub CLI is in shared"'], found)
        self.assertEqual([], stub.started)
        self.assertTrue(lines.failed(self.facts))


class PlaceholderTests(RuntimeCommandLinesTestCase):
    def test_each_carried_value_names_the_throwaway_root_the_checkout_and_the_profile_by_placeholder(self) -> None:
        root = self.root / "run"
        named = (
            root / "codex" / "home",
            runtime_canary.REPOSITORY_ROOT / "tools",
            platform_support.home_directory() / ".codex",
        )

        def facts(*_: object) -> Iterator[lines.Fact]:
            yield lines.Fact("FAILED", ("codex", "skill-listing", " ".join(str(path) for path in named)), (2,))
            yield lines.Fact("VERSION", ("codex", str(named[0])))

        printed: list[str] = []
        with mock.patch.object(lines, "runtime_lines", facts):
            found = lines.run(
                ("codex",), 5, root, runner=StubRuntimes(), which=lambda name: name, say=printed.append, samples=()
            )
        shown = (f"<temp>{os.sep}codex{os.sep}home", f"<source>{os.sep}tools", f"<home>{os.sep}.codex")
        self.assertEqual(
            [f"FAILED codex skill-listing {runtime_canary.quote(' '.join(shown))}", f"VERSION codex {shown[0]}"],
            printed,
        )
        self.assertEqual(printed, [fact.line for fact in found])


class SummaryTests(unittest.TestCase):
    def test_the_verdict_when_nothing_failed_is_pinned_once(self) -> None:
        # The one pin of the constant's text; every other test takes it from the constant.
        self.assertEqual("Every runtime accepted every command line.", lines.ALL_ACCEPTED)

    def test_the_summary_tables_each_fact_and_says_whether_any_failed(self) -> None:
        # Each cell is written through markdown_line, so the rows read as their text once its entities are read back,
        # and a pipe a fact quotes stays one entity inside its cell.
        passed = rendered(
            lines.summary(
                [lines.Fact("VERSION", ("codex", "0.163.0")), lines.Fact("ACCEPTED", ("codex", "skill-listing"))]
            )
        )
        self.assertIn("| codex | version | 0.163.0 |", passed)
        self.assertIn("| codex | skill-listing | ACCEPTED |", passed)
        self.assertIn(f"\n{lines.ALL_ACCEPTED}\n", passed)
        failed = lines.summary([lines.Fact("REMOVED", ("copilot", "review-host", "--no-remote", "a | b"), (3,))])
        self.assertIn("| copilot | review&#45;host | REMOVED &#45;&#45;no&#45;remote &#34;a &#124; b&#34; |", failed)
        self.assertIn("1 line(s) failed.", failed)

    def test_a_runtime_s_own_text_reaches_the_summary_as_literal_text_on_one_line(self) -> None:
        # A refusal or a version quotes the runtime's own output, which may hold a comment, a link, a mention, a pipe,
        # a backslash, or a line break: each reaches the step summary as text in its one cell.
        hostile = "<!-- [x](https://example.com) @user \\| a\rb"
        text = lines.summary(
            [
                lines.Fact("VERSION", ("codex", hostile)),
                lines.Fact("REMOVED", ("copilot", "review-host", "--no-remote", hostile), (3,)),
            ]
        )
        rows = [row for row in text.splitlines() if row.startswith(("| codex |", "| copilot |"))]
        self.assertEqual(2, len(rows), text)
        self.assertEqual(
            "| codex | version | &lt;&#33;&#45;&#45; &#91;x&#93;&#40;https&#58;&#47;&#47;example&#46;com&#41; "
            "&#64;user &#92;&#124; a b |",
            rows[0],
        )
        for row in rows:
            self.assertEqual(4, row.count("|"), row)
            for live in ("<", "[", "](", "@user", "\\"):
                self.assertNotIn(live, row)

    def test_main_appends_the_summary_and_exits_by_whether_a_line_failed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            summary = Path(temporary) / "summary.md"
            summary.write_text("before\n", encoding="utf-8")
            with mock.patch.object(lines, "run", return_value=[lines.Fact("ACCEPTED", ("codex", "skill-listing"))]):
                self.assertEqual(0, lines.main(["--summary", str(summary)]))
            with mock.patch.object(
                lines, "run", return_value=[lines.Fact("FAILED", ("codex", "skill-listing", "x"), (2,))]
            ):
                self.assertEqual(1, lines.main(["--runtime", "codex"]))
            self.assertTrue(summary.read_text(encoding="utf-8").startswith("before\n## Runtime command lines"))


@pytest.mark.parametrize("value", ["nan", "inf", "0", "-1"])
def test_a_timeout_that_is_no_limit_is_a_usage_error(value: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exited:
        lines.main(["--timeout", value])
    assert exited.value.code == 2
    refusal = capsys.readouterr().err.splitlines()[-1]
    assert "argument --timeout: " in refusal
    assert refusal.endswith(f" seconds, not {value}")


class Parsed(Exception):
    """Raised in place of returning from parse_args, carrying the namespace it parsed, so main runs nothing after."""


def test_the_timeout_defaults_to_30_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    parse = argparse.ArgumentParser.parse_args

    def parsed(parser: argparse.ArgumentParser, *arguments: Any, **options: Any) -> None:
        raise Parsed(parse(parser, *arguments, **options))

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", parsed)
    with pytest.raises(Parsed) as stopped:
        lines.main([])
    assert stopped.value.args[0].timeout == 30.0


def test_the_help_names_the_timeout_in_seconds(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exited:
        lines.main(["--help"])
    assert exited.value.code == 0
    assert "--timeout SECONDS" in " ".join(capsys.readouterr().out.split())


def test_main_runs_the_command_lines_in_a_folder_made_in_the_temporary_directory_private_folder_judged() -> None:
    # Each runtime starts signed out from a home there, which another account that could swap it would choose. A
    # TemporaryDirectory makes its folder with tempfile.mkdtemp, which records the folder a second time.
    with recording_temporary_folders() as calls, mock.patch.object(lines, "run", return_value=[]):
        assert lines.main([]) == 0
    assert judged_folder_calls(calls, "runtime-command-lines-") == [True, True]
