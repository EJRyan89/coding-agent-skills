"""Regression suite for tools/hub_guard.py: the hub guard hook, its understood set, and its contract."""

from __future__ import annotations

import base64
import contextlib
import dataclasses
import functools
import io
import itertools
import json
import math
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import types
import unicodedata
import unittest
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, override
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import bash_agreement
import bash_syntax
import executable_locator
import git_client
import git_worktrees
import path_containment
import path_keys
from bash_agreement import PINNED_BUILTINS, PINNED_FROM_BASH
from bounded_process import Finished, run_bounded
from guard_limits import PROCESS_SECONDS, process_limits_held
from markdown_sections import code_spans, markdown_section
from resident_pwsh import resident_reads
from worktree_fixture import (
    GUARD_SCRIPT,
    HUB,
    REPOSITORY_ROOT,
    TREE,
    HubTestCase,
    copy_hub,
    isolated_environment,
    run_git,
)

from deployer import platform_support
from tools import hub_guard, worktrees


def guard_in_process(stdin: str, cwd: Path, environment: Mapping[str, str]) -> tuple[int, str, str]:
    """The guard's status, stdout, and stderr for one event, as its own process started in cwd with only environment
    would give them: no answer an earlier event cached about a hub outlives the call."""
    return in_process(lambda: hub_guard.guard(stdin), cwd, environment)


def main_in_process(stdin: bytes, cwd: Path, environment: Mapping[str, str]) -> tuple[int, str, str]:
    """As `guard_in_process`, for the hook's own entry point reading `stdin`, the event's bytes, from a console whose
    code page is cp1252, as a Windows console's is, whatever this machine's locale is."""
    with mock.patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(stdin), encoding="cp1252")):
        return in_process(hub_guard.main, cwd, environment)


def in_process(run: Callable[[], int], cwd: Path, environment: Mapping[str, str]) -> tuple[int, str, str]:
    """`run`'s status, stdout, and stderr, run in cwd with only environment, with no hub answer cached around it."""
    stdout, stderr = io.StringIO(), io.StringIO()
    cached = (hub_guard.guarded_hub_at, hub_guard.guarded_hub_of_repository)
    for function in cached:
        function.cache_clear()
    try:
        with (
            mock.patch.dict(os.environ, environment, clear=True),
            contextlib.chdir(cwd),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            code = run()
    finally:
        for function in cached:
            function.cache_clear()
    return code, stdout.getvalue(), stderr.getvalue()


# Each call of a function f the environment hands the shell that Bash runs in the shell itself, so a move it makes
# outlives the call, and each it runs in a copy of the shell, a subshell's or a pipeline's.
EXPORTED_FUNCTION_CALLS = (
    "f",
    "if true; then f; fi",
    "if false; then :; else f; fi",
    "{ f; }",
    "while f; do break; done",
    "until f; do :; done",
    "for x in 1; do f; done",
    "select x in 1; do f; break; done <<< 1",
    "case x in x) f;; esac",
    "true && f",
    "false || f",
    "! f",
    "time f",
)
EXPORTED_FUNCTION_COPIES = (
    *("( f )", "f | cat", "(f) && true", "coproc f", "{ ( f ); }", "{ f | cat; }", "if true; then f | cat; fi"),
    *("{ f & }", "while ( f ); do break; done", "if true; then coproc f; fi"),
)


def unread_code_forms(target: Path | str) -> tuple[str, ...]:
    """Commands that leave code in the shell, which the guard does not read, that a later command runs there and that
    moves it to target: a function g, one defined by eval, by a file `.` reads, and by eval named only by a variable,
    RUN; an alias g; a DEBUG trap, which runs before every command; and a call to the function f the environment hands
    the shell, which sets one."""
    define = f'g() {{ cd "{target}"; }}'
    return (
        define,
        f"eval '{define}'",
        f". /dev/stdin <<< '{define}'",
        f"\"$RUN\" '{define}'",
        f"shopt -s expand_aliases\nalias g='cd \"{target}\"'",
        f"trap 'cd \"{target}\"' DEBUG",
        "f",
    )


# Commands, each read alone, whose effect on where the shell is the reader follows them by: with the function f in the
# environment, a builtin or a wrapper in each form the reader reads it in, and programs that move nothing.
EFFECT_SAMPLES = (
    *("f", "command f", "eval x", "source x", ". x", '"$X"', 'command "$X"', "builtin eval x", "g() { :; }"),
    *("trap x DEBUG", "alias a=b", "mapfile -C cb x", 'mapfile -t "$X"', "compgen -F g x", "jobs -x cd /"),
    *("cd /", "pushd /", "popd +1", "dirs -c x", "DIRSTACK=x", "command cd /", "builtin cd /", "Command cd /"),
    *("mapfile -t x", "command -v git", "echo cd /", "git status", "/usr/bin/eval x", "env cd /", "x=1", "jobs -l"),
    *("( f )", "f | cat", "f &", "coproc eval x", "( cd / )", "eval x | cat"),
)


# The step a refusal given from the hub ends with, and those one given from anywhere else may end with, each written
# out rather than read from the guard: an unsettled word's and a part not read, a place not settled, what acts on a hub,
# and each remedy for an inherited variable, a configured setting, or a configuration git cannot read.
HUB_STEP = "Create a worktree with `python tools/worktrees.py new <kind> <name>`, enter it, and work there."
HUB_ELSEWHERE_STEP = (
    "A guarded hub stays on main and is never edited, so parallel sessions cannot carry each other's changes "
    "(docs/parallel-sessions.md): make the change in a worktree, not the hub."
)
# The remedies a refusal from outside the hub keeps although a call acts on the hub, since each names what to change
# instead of the hub: the git configuration, the session's environment, a fast-forward's refs, a checkout git cannot
# read, and a place the text does not settle.
PATTERN_STEP = "Name the file it writes without a pattern, and run it again."
KEPT_STEPS = (
    PATTERN_STEP,
    "Write the directory into the command itself, as `git -C <dir>` or `cd <dir> &&`, and run it again.",
    "Change it from a terminal.",
    "Change the git configuration from a terminal.",
    ", or run git from a terminal.",
    " to 0, which outranks it.",
    "from it from a terminal, then run the command again.",
    "Repair the git configuration from a terminal, then run the command again.",
    "Repair that checkout or git directory from a terminal, then run the command again.",
    "Write the configuration in a command of its own.",
    "or pull with `git pull --ff-only origin main`.",
)
# The steps a refusal of a command the guard could not read ends with, by what failed: Bash's grammar, the nesting
# limit, a pwsh that is not there, and a pwsh that did not finish.
BASH_SYNTAX_STEP = (
    "If the shell would refuse it too, fix its syntax; otherwise write it in plain Bash with literal words, as "
    "zsh-only syntax such as `{ ... }` without `;` or a glob qualifier is not read, and run it again."
)
NESTED_STEP = "Write it with substitutions and shells nested no more than 4 deep, and run it again."
PWSH_MISSING_STEP = "Install PowerShell 7 (pwsh) so the guard can read PowerShell commands, or run it from a terminal."
PWSH_UNFINISHED_STEP = "Run it again, as shorter commands if it is long."
STOP_PARSING_STEP = "Write the words after --% as arguments PowerShell reads, and run it again."
ENCODED_STEP = "Write the script in plain text with -Command, and run it again."
# The refusals that judge no call's place: the guard failing, or not reading the command, and a fast-forward whose refs
# it could not list.
UNJUDGED = (
    "The guard failed reading this command",
    "The guard could not read this command",
    "`git merge --ff-only origin/main` is refused: the guard could not",
)
ELSEWHERE_STEPS = (
    "Write the git call with literal words and run it again; the guard's contract in docs/parallel-sessions.md lists "
    "what it reads.",
    BASH_SYNTAX_STEP,
    NESTED_STEP,
    PWSH_MISSING_STEP,
    PWSH_UNFINISHED_STEP,
    PATTERN_STEP,
    STOP_PARSING_STEP,
    ENCODED_STEP,
    "Write the directory into the command itself, as `git -C <dir>` or `cd <dir> &&`, and run it again.",
    HUB_ELSEWHERE_STEP,
    "Write out the git call it stands for and run it again.",
    "Run it from a terminal.",
    ", or run git from a terminal.",
    " to 0, which outranks it.",
    "from it from a terminal, then run the command again.",
    "Repair the git configuration from a terminal, then run the command again.",
    "Repair that checkout or git directory from a terminal, then run the command again.",
    "Change the git configuration from a terminal.",
    "Change it from a terminal.",
    "Write the configuration in a command of its own.",
    "or pull with `git pull --ff-only origin main`.",
)


class GuardTestCase(HubTestCase):
    """A test that hands the hook one event, as Claude Code does, and reads the guard's decision.

    The guard runs in this process unless the class sets `end_to_end`, which starts `tools/hub_guard.py` as the hook
    does; `EndToEndTests` holds that both give the same decisions. In this process the guard reads a PowerShell command
    through this process's resident pwsh unless the class clears `resident_pwsh`, which leaves each read a pwsh start of
    its own, as the hook's is; tests/tools/test_hub_guard_pwsh.py holds that both read every node sample alike.
    """

    script = GUARD_SCRIPT
    end_to_end = False
    resident_pwsh = True

    @override
    def setUp(self) -> None:
        super().setUp()
        # The reading clock stands still unless a test moves it: a reading in this process ends with the reading time
        # only where a test says when, never because a loaded runner was slow to start git or pwsh.
        clock = mock.patch.object(hub_guard, "reading_clock", return_value=0.0)
        clock.start()
        self.addCleanup(clock.stop)
        # Each process a reading starts, git or pwsh, gets a limit no loaded runner reaches rather than what is left of
        # the reading time, so a slow start never ends a reading either; self.asked holds the limits the guard asked.
        self.asked = self.enterContext(process_limits_held())
        if self.resident_pwsh:
            self.enterContext(resident_reads())
        # Bash checks every text a test hands the Bash reader at once, when the test ends, rather than one at a time.
        self.bash_texts: list[str] = []
        self.addCleanup(lambda: bash_agreement.assert_reader_agrees(self.bash_texts))

    def decision(self, event: Mapping[str, object] | str, environment: dict[str, str] | None = None) -> str | None:
        if (
            not isinstance(event, str)
            and hub_guard.SHELL_READERS.get(str(event.get("tool_name"))) is hub_guard.read_bash
        ):
            tool_input = event.get("tool_input")
            if isinstance(tool_input, Mapping) and isinstance(tool_input.get("command"), str):
                self.bash_texts.append(tool_input["command"])
        stdin = event if isinstance(event, str) else json.dumps(event)
        # The readings the guard judged, in this process, so a refusal is held to the hub's step where a call in one
        # acts on the hub.
        readings: list[hub_guard.Reading] = []
        if self.end_to_end:
            result = self.run_script([], cwd=self.root, stdin=stdin, environment=environment)
            code, stdout, stderr = result.returncode, result.stdout, result.stderr
        else:
            judging = hub_guard.denied

            def recorded(reading: hub_guard.Reading, hubs: Any = (), depth: int = 0) -> str | None:
                readings.append(reading)
                return judging(reading, hubs, depth)

            with mock.patch.object(hub_guard, "denied", side_effect=recorded):
                code, stdout, stderr = guard_in_process(stdin, self.root, environment or self.environment)
        self.assertEqual(0, code, stderr)
        self.stderr = stderr
        self.reason = ""
        if not stdout.strip():
            return None
        output = json.loads(stdout)["hookSpecificOutput"]
        self.assertEqual("PreToolUse", output["hookEventName"])
        self.reason = output["permissionDecisionReason"]
        cwd = json.loads(stdin).get("cwd") if isinstance(event, str) else event.get("cwd")
        self.assert_closing_step(cwd, readings)
        decision: str = output["permissionDecision"]
        return decision

    def in_hub(self, place: Path) -> bool:
        """Whether place lies in the fixture's hub, its checkout or git directory, rather than in a worktree."""
        return path_containment.within(place, self.hub) and not path_containment.within(place, self.worktrees)

    def assert_closing_step(self, cwd: object, readings: Sequence[hub_guard.Reading] = ()) -> None:
        """Every refusal ends with its step: from the hub, a worktree to work in; from anywhere else, as a worktree,
        the step of what it refused, never the hub's sentence, since the session is not in the hub. From anywhere
        else, where a git call the guard read acts on the hub, the step is the hub's, but where the refusal keeps a
        remedy of its own or places no call."""
        place = Path(cwd) if isinstance(cwd, str) else self.root
        # Every refusal says what it refused before its step: a closing step alone, the hub's sentence above all, once
        # stood for a refusal whose reason and repair it dropped.
        step = next(
            (step for step in (hub_guard.DENY_REASON, *ELSEWHERE_STEPS, *KEPT_STEPS) if self.reason.endswith(step)),
            "",
        )
        self.assertTrue(self.reason.removesuffix(step).strip(), f"the refusal is its step alone: {self.reason}")
        if self.in_hub(place):
            # Where git cannot tell that the session is in the hub, a refusal ends with a step that holds anywhere.
            self.assertTrue(self.reason.endswith((HUB_STEP, *ELSEWHERE_STEPS)), self.reason)
            return
        self.assertNotIn("This checkout is the hub", self.reason)
        self.assertNotIn("tools/worktrees.py new", self.reason)
        self.assertTrue(self.reason.endswith(ELSEWHERE_STEPS), self.reason)
        on_hub = any(
            self.in_hub(where)
            for reading in readings
            for call in reading.calls
            for where in (call.place.tree, call.place.start, call.place.repository)
            if where is not None
        )
        if on_hub and not self.reason.endswith(KEPT_STEPS) and not self.reason.startswith(UNJUDGED):
            self.assertTrue(self.reason.endswith(HUB_ELSEWHERE_STEP), self.reason)

    @staticmethod
    def unread_file_refusal(tool: str, path: Path) -> str:
        """The refusal of a file tool's edit, from outside the hub, as the fixture's root is, of a file in a checkout
        or git directory git answered with an error for: it may lie in a hub, and the step is to repair the checkout."""
        return (
            f"The {tool} tool writes {path}, in a checkout or git directory git answered with an error for, which may "
            "be a guarded hub's, so it is refused. Repair that checkout or git directory from a terminal, then run the "
            "command again."
        )

    def edit(
        self,
        path: Path | str,
        cwd: Path | None = None,
        tool: str = "Edit",
        environment: dict[str, str] | None = None,
    ) -> str | None:
        key = "notebook_path" if tool == "NotebookEdit" else "file_path"
        event = {"tool_name": tool, "tool_input": {key: str(path)}, "cwd": str(cwd or self.root)}
        return self.decision(event, environment)

    def bash(self, command: str, cwd: Path, environment: dict[str, str] | None = None) -> str | None:
        return self.decision({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}, environment)

    def global_configuration(self, targets: Mapping[str, Path | str], name: str = "global.gitconfig") -> Path:
        """A git configuration file that includes the fixture's global one and sets each trace2 target given, a path
        written with forward slashes, which git reads on every platform."""
        config = self.root / name
        fixture = Path(self.environment["GIT_CONFIG_GLOBAL"]).as_posix()
        lines = [f'[include]\n\tpath = "{fixture}"\n', "[trace2]\n"]
        for key, value in targets.items():
            written = value.as_posix() if isinstance(value, Path) else value
            lines.append(f'\t{key} = "{written}"\n')
        config.write_text("".join(lines), encoding="utf-8")
        return config

    def powershell(self, command: str, cwd: Path, environment: dict[str, str] | None = None) -> str | None:
        event = {"tool_name": "PowerShell", "tool_input": {"command": command}, "cwd": str(cwd)}
        return self.decision(event, environment)


class EnvironmentConfigurationTests(unittest.TestCase):
    def test_a_count_of_whole_ascii_digits_reads_its_pairs(self) -> None:
        values = {"GIT_CONFIG_COUNT": " 1 ", "GIT_CONFIG_KEY_0": "Core.Worktree", "GIT_CONFIG_VALUE_0": "x"}
        configuration = hub_guard.environment_configuration(values)
        self.assertEqual(([("core.worktree", "x")], True), (configuration.entries, configuration.settled))

    def test_a_count_git_would_not_read_leaves_the_configuration_unsettled(self) -> None:
        # A digit str.isdigit() passes and int() refuses, a count past the interpreter's digit limit, and others.
        for count in ("\u00b2", "1" * 5000, "", "-1", "x", None):
            with self.subTest(count=(count or "")[:8]):
                configuration = hub_guard.environment_configuration({"GIT_CONFIG_COUNT": count})
                self.assertEqual(([], False), (configuration.entries, configuration.settled))

    def test_a_count_of_more_than_six_digits_is_not_read_so_no_loop_runs_long(self) -> None:
        pair = {"GIT_CONFIG_KEY_0": "a.b", "GIT_CONFIG_VALUE_0": "x"}
        read = hub_guard.environment_configuration({"GIT_CONFIG_COUNT": "000001", **pair})
        self.assertEqual(([("a.b", "x")], True), (read.entries, read.settled))
        unread = hub_guard.environment_configuration({"GIT_CONFIG_COUNT": "0000001", **pair})
        self.assertEqual(([], False), (unread.entries, unread.settled))


class PowerShellReaderStartTests(unittest.TestCase):
    """pwsh starts as every process a repository tool starts does: through ejryan89-skill-core's run_bounded, without
    git's repository-selecting variables, in a process tree, and with its output bounded."""

    def test_pwsh_starts_bounded_and_without_the_hooks_repository_variables(self) -> None:
        environment = isolated_environment() | {
            "GIT_DIR": str(Path("elsewhere") / ".git"),
            "GIT_WORK_TREE": "elsewhere",
            "GIT_INDEX_FILE": "elsewhere-index",
        }
        reading = hub_guard.Reading(environment, text="git commit -m x")
        # The guard asks for its whole reading time; the real pwsh is handed the test's own limit, so a slow start on
        # a loaded runner is not read as pwsh failing to read the command.
        with (
            process_limits_held() as asked,
            mock.patch.object(subprocess, "Popen", wraps=subprocess.Popen) as start,
            mock.patch.object(hub_guard, "run_bounded", wraps=run_bounded) as bounded,
        ):
            events = hub_guard.powershell_events("git commit -m x", reading)
        self.assertEqual([], reading.unread)
        self.assertTrue(events, "pwsh read the command")
        [started] = start.call_args_list
        self.assertTrue(Path(started.args[0][0]).stem.lower().startswith("pwsh"))
        handed = {name.upper() for name in started.kwargs["env"]}
        self.assertFalse(handed & {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}, handed)
        self.assertEqual("elsewhere", environment["GIT_WORK_TREE"], "the hook's own environment is left as it was")
        [call] = bounded.call_args_list
        self.assertEqual([15], asked)
        self.assertEqual(PROCESS_SECONDS, call.args[1])
        self.assertIsNotNone(call.kwargs["tree"])
        self.assertEqual(4 * 1024 * 1024, call.kwargs["output_limit"])

    def test_each_git_call_is_handed_the_limit_the_guard_asks_for(self) -> None:
        # Outside the tests, process_seconds hands each process the limit the guard asks for, unchanged. No git runs.
        self.assertEqual(7.5, hub_guard.process_seconds(7.5))
        with (
            tempfile.TemporaryDirectory(prefix="hub-guard-limits.") as folder,
            mock.patch.object(hub_guard, "reading_clock", return_value=100.0),
            hub_guard.lookups_within(103.0),
            mock.patch.object(worktrees.CLIENT, "run", return_value=git_client.GitResult(128, "", "")) as run,
            mock.patch.object(worktrees.CLIENT, "output", return_value="false\n/x\n") as output,
        ):
            # A folder outside every checkout, so the unanswered git calls read as no repository's.
            place = Path(folder)
            hub_guard.git(place, "status")
            self.assertIsNone(hub_guard.checkout_of(place))
            self.assertIsNone(hub_guard.git_directory_holding(place))
        self.assertEqual([3.0, 3.0], [call.kwargs["timeout"] for call in run.call_args_list])
        self.assertEqual([3.0], [call.kwargs["timeout"] for call in output.call_args_list])

    def test_pwsh_gets_what_is_left_of_the_reading_time(self) -> None:
        # The clock is pinned, so the time handed to pwsh is exactly what is left, with no rounding between two looks.
        for now, left in ((100.0, 5.0), (103.0, 2.0)):
            reading = hub_guard.Reading(isolated_environment(), text="git commit -m x", deadline=105.0)
            with (
                self.subTest(now=now),
                mock.patch.object(hub_guard, "reading_clock", return_value=now),
                mock.patch.object(platform_support, "find_pwsh", return_value="pwsh"),
                mock.patch.object(
                    hub_guard,
                    "run_bounded",
                    return_value=Finished(0, b'{"nodes": [], "commands": [], "statements": []}', b""),
                ) as bounded,
            ):
                hub_guard.powershell_events("git commit -m x", reading)
                [call] = bounded.call_args_list
                self.assertEqual(left, call.args[1])

    def test_pwsh_that_does_not_read_in_the_time_left_leaves_a_command_the_guard_does_not_read(self) -> None:
        reading = hub_guard.Reading(isolated_environment(), text="git commit -m x")
        with (
            mock.patch.object(platform_support, "find_pwsh", return_value="pwsh"),
            mock.patch.object(hub_guard, "run_bounded", side_effect=subprocess.TimeoutExpired("pwsh", 15)),
        ):
            self.assertIsNone(hub_guard.powershell_events("git commit -m x", reading))
        self.assertEqual(["pwsh did not read the command in what was left of the guard's 15 seconds"], reading.notes)
        self.assertEqual([], reading.unread)

    def test_a_command_with_no_json_form_is_one_the_guard_does_not_read_and_pwsh_never_starts(self) -> None:
        # A lone surrogate, which bytes that are not UTF-8 decode to, has no JSON form for the reader's payload.
        command = "Get-Item x\ud800"
        reading = hub_guard.Reading(isolated_environment(), text=command)
        with (
            mock.patch.object(platform_support, "find_pwsh", return_value="pwsh"),
            mock.patch.object(hub_guard, "run_bounded") as bounded,
        ):
            self.assertIsNone(hub_guard.powershell_events(command, reading))
        bounded.assert_not_called()
        self.assertEqual(
            ["could not hand pwsh the command (the value holds a lone surrogate U+D800, which UTF-8 cannot encode)"],
            reading.notes,
        )
        self.assertEqual([], reading.unread)

    def test_output_that_is_not_utf8_is_read_with_replacement_characters_and_a_repeated_key_is_not(self) -> None:
        # A console code page can reach the reader's output; a byte it cannot decode costs only that character.
        cases: tuple[tuple[bytes, dict[str, Any] | None, list[str]], ...] = (
            (b'{"nodes": [], "detail": "caf\xe9"}', {"nodes": [], "detail": "caf\ufffd"}, []),
            (b'{"nodes": [], "nodes": []}', None, ["pwsh could not read the command (exit code 0)"]),
        )
        for stdout, events, notes in cases:
            reading = hub_guard.Reading(isolated_environment(), text="Get-Item x")
            with (
                self.subTest(stdout=stdout),
                mock.patch.object(platform_support, "find_pwsh", return_value="pwsh"),
                mock.patch.object(hub_guard, "run_bounded", return_value=Finished(0, stdout, b"")),
            ):
                self.assertEqual(events, hub_guard.powershell_events("Get-Item x", reading))
                self.assertEqual(notes, reading.notes)
                self.assertEqual([], reading.unread)

    def test_pwsh_whose_output_is_not_the_reader_s_names_its_reason_on_one_line_or_its_exit_code(self) -> None:
        for finished, reason in (
            (Finished(1, b"", b"ParserError:\r\n  at line 1\x1b[0m\n"), "ParserError: at line 1 [0m"),
            # A line separator U+2028 inside pwsh's message is flattened with the rest, never read as its end.
            (Finished(1, b"", b"first\xe2\x80\xa8second\n"), "first second"),
            (Finished(1, b"not json", b""), "exit code 1"),
            # A long message is cut to a bounded reason, as every failed command's is.
            (Finished(1, b"", b"x" * 600), "x" * 500 + "..."),
            (Finished(0, b"", b"  \n"), "exit code 0"),
        ):
            reading = hub_guard.Reading(isolated_environment(), text="Get-Item x")
            with (
                self.subTest(finished=finished),
                mock.patch.object(platform_support, "find_pwsh", return_value="pwsh"),
                mock.patch.object(hub_guard, "run_bounded", return_value=finished),
            ):
                self.assertIsNone(hub_guard.powershell_events("Get-Item x", reading))
                self.assertEqual([f"pwsh could not read the command ({reason})"], reading.notes)
                self.assertEqual([], reading.unread)

    def test_only_a_line_whose_hash_follows_spaces_and_tabs_leaves_the_reader_as_a_comment(self) -> None:
        reader = Path(self.enterContext(tempfile.TemporaryDirectory())) / "reader.ps1"
        lines = ["# a comment", " \t# an indented comment", "\f# kept", "\x1c# kept", "$x = 1 # trailing", "$y = 2"]
        reader.write_text("\n".join(lines) + "\n", encoding="utf-8")
        hub_guard.powershell_reader.cache_clear()
        self.addCleanup(hub_guard.powershell_reader.cache_clear)
        with mock.patch.object(hub_guard, "POWERSHELL_READER", reader):
            self.assertEqual("\n".join(lines[2:]), hub_guard.powershell_reader())


class FileGuardTests(GuardTestCase):
    end_to_end = True

    def test_edits_inside_the_hub_are_denied(self) -> None:
        for tool, path, cwd in (
            ("Edit", self.hub / "README.md", None),
            ("Write", self.hub / "new" / "nested" / "file.txt", None),
            ("NotebookEdit", self.hub / "notebook.ipynb", None),
            ("Edit", "README.md", self.hub),
            ("Edit", self.hub / "README.md", self.tree),
        ):
            with self.subTest(tool=tool, path=str(path), cwd=str(cwd)):
                self.assertEqual("deny", self.edit(path, cwd, tool))

    def test_edits_in_a_nested_worktree_outside_the_repository_or_to_ignored_hub_files_are_allowed(self) -> None:
        for path in (
            self.tree / "README.md",
            self.tree / "new.txt",
            self.worktrees / "not-a-worktree" / "file.txt",
            self.root / "elsewhere.txt",
            self.hub / "local.json",
        ):
            with self.subTest(path=str(path)):
                self.assertIsNone(self.edit(path))

    if platform_support.WINDOWS:

        def test_git_bash_paths_are_understood(self) -> None:
            drive, rest = str(self.hub / "README.md").replace("\\", "/").split(":", 1)
            self.assertEqual("deny", self.edit(f"/{drive.lower()}{rest}"))

    else:

        def test_a_path_is_read_as_it_is_written(self) -> None:
            # Off Windows /c/... names a directory of its own, never a drive.
            self.assertEqual("deny", self.edit(str(self.hub / "README.md")))
            self.assertIsNone(self.edit(f"/c{self.hub / 'README.md'}"))

    def test_a_guarded_hub_whose_path_holds_a_character_splitlines_breaks_on_is_protected(self) -> None:
        # git ends each path rev-parse prints with a newline alone; U+2028 and U+0085 also end a line to splitlines().
        for character in (chr(0x2028), chr(0x85)):
            hub = self.root / f"a{character}hub"
            hub.mkdir()
            self.git(hub, "init", "-q")
            (hub / "tracked.txt").write_text("x\n", encoding="utf-8")
            self.git(hub, "add", "tracked.txt")
            self.git(hub, "config", "coding-agent-skills.hubGuard", "true")
            with self.subTest(character=hex(ord(character))):
                self.assertEqual("deny", self.edit(hub / "tracked.txt"))
                self.assertEqual("deny", self.edit(hub / ".git" / "config"))

    def test_the_git_directory_of_another_repository_whose_path_holds_such_a_character_is_open(self) -> None:
        # Read with splitlines(), rev-parse's answer would be more than two lines, an error the edit is refused on.
        for character in (chr(0x2028), chr(0x85)):
            other = self.root / f"b{character}other"
            other.mkdir()
            self.git(other, "init", "-q")
            with self.subTest(character=hex(ord(character))):
                self.assertIsNone(self.edit(other / ".git" / "config"))
                self.assertEqual("", self.stderr)

    def test_guard_is_inert_unless_this_clone_opts_in(self) -> None:
        for value in (None, "false"):
            with self.subTest(value=value):
                self.enable(value)
                self.assertIsNone(self.edit(self.hub / "README.md"))
                self.assertIsNone(self.bash("git switch feat/demo", self.hub))


class UnreadableCheckoutFileTests(GuardTestCase):
    """A file event in a checkout git answers with an error for, as one whose ownership it doubts, is judged as a git
    directory git cannot read is: it may be a guarded hub's, so the edit is refused."""

    def test_a_hub_file_whose_check_ignore_git_answers_with_an_error_is_tracked(self) -> None:
        # check-ignore exits 0 for an ignored file and 1 for one that is not; any other answer is no answer, so an
        # ignored file git answered with an error for is refused, and one git never answered is allowed with a note.
        target = self.hub / "local.json"
        self.assertIsNone(self.edit(target))
        answered = git_client.GitError("git check-ignore could not read it", returncode=128)
        with mock.patch.object(worktrees.CLIENT, "quiet_output", side_effect=answered):
            self.assertEqual("deny", self.edit(target))
            self.assertEqual(self.unread_file_refusal("Edit", target), self.reason)
        unanswered = git_client.GitError("git failed as timeout", kind="timeout")
        with mock.patch.object(worktrees.CLIENT, "quiet_output", side_effect=unanswered):
            self.assertIsNone(self.edit(target))
            self.assertIn("hub guard skipped: GitError: git failed as timeout", self.stderr)

    def test_an_edit_in_a_checkout_git_answers_with_an_error_for_is_refused(self) -> None:
        failure = git_client.GitError("git could not read the checkout", returncode=128)
        for tool in ("Edit", "Write", "NotebookEdit"):
            with self.subTest(tool=tool), mock.patch.object(hub_guard, "checkout_of", side_effect=failure):
                self.assertEqual("deny", self.edit(self.tree / "README.md", tool=tool))
                self.assertEqual(self.unread_file_refusal(tool, self.tree / "README.md"), self.reason)
        with mock.patch.object(hub_guard, "checkout_of", side_effect=failure):
            self.assertIsNone(hub_guard.hub_protected(self.root / "elsewhere.txt"))

    def test_an_edit_where_git_did_not_run_is_allowed_with_a_note(self) -> None:
        kinds: tuple[git_client.GitErrorKind, ...] = ("prerequisite", "execution", "timeout")
        for kind in kinds:
            failure = git_client.GitError(f"git failed as {kind}", kind=kind)
            with self.subTest(kind=kind), mock.patch.object(hub_guard, "checkout_of", side_effect=failure):
                self.assertIsNone(self.edit(self.hub / "README.md"))
                self.assertIn(f"hub guard skipped: GitError: git failed as {kind}", self.stderr)

    def test_an_answer_that_is_not_the_lines_asked_for_is_an_error_git_answered_with(self) -> None:
        answer = git_client.GitResult(0, "/a\nb\n/c\n", "")
        with mock.patch.object(worktrees, "git", return_value=answer):
            self.assertEqual("deny", self.edit(self.tree / "README.md"))
            self.assertEqual(self.unread_file_refusal("Edit", self.tree / "README.md"), self.reason)

    def test_an_edit_in_a_git_directory_is_refused_when_git_answers_with_an_error_and_allowed_when_it_did_not_run(
        self,
    ) -> None:
        target = self.other_repository() / ".git" / "config"
        answered = (
            git_client.GitError("git could not read the git directory", returncode=128),
            git_client.GitError("git rev-parse answered 3 lines for the git directory, not two"),
        )
        for failure in answered:
            with self.subTest(failure=str(failure)), mock.patch.object(worktrees.CLIENT, "output", side_effect=failure):
                self.assertEqual("deny", self.edit(target))
                self.assertEqual(self.unread_file_refusal("Edit", target), self.reason)
        kinds: tuple[git_client.GitErrorKind, ...] = ("prerequisite", "execution", "timeout")
        for kind in kinds:
            failure = git_client.GitError(f"git failed as {kind}", kind=kind)
            with self.subTest(kind=kind), mock.patch.object(worktrees.CLIENT, "output", side_effect=failure):
                self.assertIsNone(self.edit(target))
                self.assertIn(f"hub guard skipped: GitError: git failed as {kind}", self.stderr)


@contextlib.contextmanager
def unstatable(*paths: Path) -> Iterator[None]:
    """Each of paths as one whose stat is refused looks to Python 3.14 and later: Path.stat, os.stat, and os.lstat
    raise a permission error naming it, and Path's and os.path's presence tests answer False. Every other path is read
    as it is."""
    keys = {os.path.normcase(os.path.normpath(path)) for path in paths}

    def refused(candidate: Any) -> bool:
        return isinstance(candidate, str | os.PathLike) and os.path.normcase(os.path.normpath(candidate)) in keys

    def raising(original: Any) -> Any:
        def call(candidate: Any, *args: Any, **kwargs: Any) -> Any:
            if refused(candidate):
                raise PermissionError(13, "Permission denied", str(candidate))
            return original(candidate, *args, **kwargs)

        return call

    def answering_false(original: Any) -> Any:
        def call(candidate: Any, *args: Any, **kwargs: Any) -> Any:
            return False if refused(candidate) else original(candidate, *args, **kwargs)

        return call

    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.object(Path, "stat", raising(Path.stat)))
        for name in ("stat", "lstat"):
            stack.enter_context(mock.patch.object(os, name, raising(getattr(os, name))))
        for name in ("exists", "is_dir", "is_file"):
            stack.enter_context(mock.patch.object(Path, name, answering_false(getattr(Path, name))))
        for name in ("exists", "lexists", "isdir", "isfile"):
            stack.enter_context(mock.patch.object(os.path, name, answering_false(getattr(os.path, name))))
        yield


class UnstatablePlaceTests(GuardTestCase):
    """A place whose stat fails is one the guard cannot look at, which may be a guarded hub's: it is never read as a
    place that is not there, passed over for the folder above it, or read as one that runs nothing, so a command naming
    git there is refused and an edit there is protected."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.outside = self.root / "outside"
        self.outside.mkdir()
        self.place = self.root / "unreadable"
        self.place.mkdir()
        self.unshared = {name: value for name, value in self.environment.items() if name != "CLAUDE_PROJECT_DIR"}
        hub_guard.guarded_hub_at.cache_clear()
        hub_guard.guarded_hub_of_repository.cache_clear()
        self.addCleanup(hub_guard.guarded_hub_at.cache_clear)
        self.addCleanup(hub_guard.guarded_hub_of_repository.cache_clear)

    def test_a_start_that_cannot_be_looked_at_is_never_passed_over_for_the_folder_above_it(self) -> None:
        with unstatable(self.place), self.assertRaises(git_client.GitError) as raised:
            worktrees.existing_directory(self.place / "below")
        self.assertIn("Permission denied", str(raised.exception))

    def test_a_git_mark_that_cannot_be_looked_at_is_never_read_as_none(self) -> None:
        with unstatable(self.place / ".git"), self.assertRaises(git_client.GitError):
            worktrees.below_a_checkout(self.place)

    def test_a_git_directory_and_the_folder_above_it_that_cannot_be_looked_at_are_no_place_without_a_hub(self) -> None:
        repository = self.hub / ".git"
        with unstatable(repository, self.hub), self.assertRaises(git_client.GitError) as raised:
            hub_guard.guarded_hub_of_repository(repository)
        self.assertTrue(raised.exception.answered)

    def test_a_start_that_cannot_be_looked_at_is_never_read_as_one_that_reads_no_alias(self) -> None:
        place = hub_guard.Place(self.place, self.place)
        with unstatable(self.place), self.assertRaises(git_client.GitError):
            hub_guard.alias_lookups(place)

    def test_a_command_naming_git_at_a_place_that_cannot_be_looked_at_is_refused(self) -> None:
        with unstatable(self.place):
            self.assertEqual("deny", self.bash(f'git -C "{self.place.as_posix()}" status', self.outside, self.unshared))
        self.assertIn("GitError", self.reason)

    def test_a_git_directory_that_cannot_be_looked_at_is_never_passed_over_for_the_checkout_lookup(self) -> None:
        # A .git the guard cannot stat may be a guarded hub's git directory, so the lookup of the hub protecting a path
        # inside it raises git's error rather than reading it as no git directory and asking from the path instead.
        repository = self.hub / ".git"
        with unstatable(repository), self.assertRaises(git_client.GitError) as raised:
            hub_guard.protecting_hub(repository / "config")
        self.assertIn("Permission denied", str(raised.exception))

    def test_an_edit_in_a_hub_git_directory_that_cannot_be_looked_at_is_refused(self) -> None:
        with unstatable(self.hub / ".git", self.hub):
            self.assertEqual("deny", self.edit(self.hub / ".git" / "config"))
        self.assertEqual(self.unread_file_refusal("Edit", self.hub / ".git" / "config"), self.reason)


class AliasLookupPlaceTests(unittest.TestCase):
    """alias_lookups reads no alias at a place the text does not settle, or at one where no folder is, before it looks
    for the checkout there: each runs nothing, so it has no configuration to read."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_a_place_the_text_does_not_settle_reads_no_alias(self) -> None:
        self.assertEqual([], hub_guard.alias_lookups(hub_guard.Place(None, None)))

    def test_a_place_where_nothing_is_reads_no_alias(self) -> None:
        missing = self.root / "missing"
        self.assertEqual([], hub_guard.alias_lookups(hub_guard.Place(missing, missing)))

    def test_a_place_where_a_file_is_reads_no_alias(self) -> None:
        file = self.root / "file"
        file.write_text("", encoding="utf-8")
        self.assertEqual([], hub_guard.alias_lookups(hub_guard.Place(file, file)))


class EndToEndTests(GuardTestCase):
    """tools/hub_guard.py started as its own process, as the hook starts it, decides each kind of event as the
    in-process call the other tests make does, with the same reason and the same notes. The in-process call reads a
    PowerShell command in a pwsh start of its own here, as the hook's own process does."""

    resident_pwsh = False

    def both(self, event: Mapping[str, object] | str, environment: dict[str, str] | None = None) -> str | None:
        decisions = []
        for end_to_end in (True, False):
            self.end_to_end = end_to_end
            decisions.append((self.decision(event, environment), self.reason, self.stderr))
        self.assertEqual(decisions[0], decisions[1])
        return decisions[0][0]

    def test_each_kind_of_event_is_decided_alike_in_its_own_process_and_in_this_one(self) -> None:
        outside = self.root / "not-a-repository"
        outside.mkdir()
        for event, environment, expected in (
            ({"tool_name": "Edit", "tool_input": {"file_path": str(self.hub / "README.md")}}, None, "deny"),
            ({"tool_name": "Write", "tool_input": {"file_path": str(self.tree / "new.txt")}}, None, None),
            # With no cwd in the event, a relative path is read from where the hook starts.
            ({"tool_name": "Edit", "tool_input": {"file_path": f"{HUB}/README.md"}}, None, "deny"),
            ({"tool_name": "Read", "tool_input": {"file_path": str(self.hub / "README.md")}}, None, None),
            (
                {"tool_name": "Bash", "tool_input": {"command": "git switch feat/demo"}, "cwd": str(self.hub)},
                None,
                "deny",
            ),
            ({"tool_name": "Bash", "tool_input": {"command": "git status"}, "cwd": str(self.hub)}, None, None),
            (
                {"tool_name": "Bash", "tool_input": {"command": 'cd "$UNSET_HERE" && git commit'}, "cwd": str(outside)},
                None,
                None,
            ),
            # A part the guard does not read is allowed, from the hub and from a worktree alike.
            ({"tool_name": "Bash", "tool_input": {"command": "eval x"}, "cwd": str(self.hub)}, None, None),
            (
                {"tool_name": "Bash", "tool_input": {"command": 'python3 -B "$P" check'}, "cwd": str(self.hub)},
                None,
                None,
            ),
            # Only the environment the hook was given names the hub, as the work tree a worktree's reset writes.
            (
                {"tool_name": "Bash", "tool_input": {"command": "git reset --hard"}, "cwd": str(self.tree)},
                {**self.environment, "GIT_WORK_TREE": str(self.hub)},
                "deny",
            ),
            ({"tool_name": "Monitor", "tool_input": {"command": "git stash"}, "cwd": str(self.hub)}, None, "deny"),
            ({"tool_name": "PowerShell", "tool_input": {"command": "git stash"}, "cwd": str(self.hub)}, None, "deny"),
            ({"tool_name": "PowerShell", "tool_input": {"command": "git commit"}, "cwd": str(self.tree)}, None, None),
            ("{not json", None, None),
        ):
            with self.subTest(event=event):
                self.assertEqual(expected, self.both(event, environment))
        self.assertIn("hub guard skipped", self.stderr)

    def test_an_event_that_names_no_command_or_file_is_allowed_with_a_note_never_unseen(self) -> None:
        # The contract allows an event the guard cannot read, so it cannot block every tool, but never in silence.
        self.enable("true")
        for event, note in (
            ({"tool_name": "Bash", "tool_input": {}, "cwd": str(self.hub)}, "the Bash event names no command"),
            ({"tool_name": "PowerShell", "cwd": str(self.hub)}, "the PowerShell event names no command"),
            ({"tool_name": "Monitor", "tool_input": {"command": 7}, "cwd": str(self.hub)}, "the Monitor event names"),
            ({"tool_name": "Edit", "tool_input": {}, "cwd": str(self.hub)}, "the Edit event names no file path"),
            ({"tool_name": "NotebookEdit", "tool_input": {"notebook_path": None}}, "the NotebookEdit event names no"),
        ):
            with self.subTest(event=event):
                self.assertIsNone(self.both(event))
                self.assertIn(f"hub guard skipped: {note}", self.stderr)

    def test_an_opt_in_git_cannot_read_is_allowed_with_a_note_never_read_as_unguarded_unseen(self) -> None:
        self.enable("maybe")
        # git's own message for this value, on one line, is what the note names.
        said = subprocess.run(
            ["git", "-C", str(self.hub), "config", "--local", "--type=bool", "--get", "coding-agent-skills.hubGuard"],
            env=self.environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertNotIn(said.returncode, (0, 1))
        event = {"tool_name": "Bash", "tool_input": {"command": "git switch feat/demo"}, "cwd": str(self.hub)}
        self.assertIsNone(self.both(event))
        self.assertIn(
            f"hub guard skipped: the opt-in of {self.hub} could not be read: {' '.join(said.stderr.split())}\n",
            self.stderr,
        )
        with mock.patch.object(hub_guard, "git", return_value=git_client.GitResult(3, "", "")):
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                self.assertFalse(hub_guard.guard_enabled(self.hub))
        self.assertEqual(
            f"hub guard skipped: the opt-in of {self.hub} could not be read: git config exited with 3\n",
            stderr.getvalue(),
            "a failure git explains nothing about still names its exit code",
        )
        with mock.patch.object(hub_guard, "git", return_value=git_client.GitResult(3, "", "fatal: \x1b[31mbad\r\n")):
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                self.assertFalse(hub_guard.guard_enabled(self.hub))
        self.assertEqual(
            f"hub guard skipped: the opt-in of {self.hub} could not be read: fatal: [31mbad\n",
            stderr.getvalue(),
            "a control character git prints is flattened, never handed on to the terminal",
        )
        self.enable(None)
        self.assertIsNone(self.both(event))
        self.assertEqual("", self.stderr, "a clone that has not opted in is unguarded, with nothing to note")

    def test_a_checkout_git_cannot_read_is_noted_never_read_as_outside_every_repository(self) -> None:
        # Rewritten in place: git for Windows hides the file, and Windows refuses to create a hidden file anew.
        with (self.tree / ".git").open("r+", encoding="utf-8") as dot_git:
            dot_git.write(f"gitdir: {self.root / 'gone'}\n")
            dot_git.truncate()
        # git status starts in that checkout, a place whose lookup git answers with an error for, which may be a
        # guarded hub's, so it is refused as a command naming git.
        for command in ("git status", f'git -C "{self.hub}" commit -m x'):
            with self.subTest(command=command):
                event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(self.tree)}
                self.assertEqual("deny", self.both(event))
                self.assertIn(f"hub guard could not look up the hub of {self.tree}: git could not read", self.stderr)

    def test_an_opt_in_changed_between_events_is_read_afresh_as_by_a_new_process(self) -> None:
        for event in (
            {"tool_name": "Bash", "tool_input": {"command": "git switch feat/demo"}, "cwd": str(self.hub)},
            {"tool_name": "Edit", "tool_input": {"file_path": str(self.hub / "README.md")}},
        ):
            for value, expected in ((None, None), ("true", "deny"), ("false", None)):
                with self.subTest(tool=event["tool_name"], value=value):
                    self.enable(value)
                    self.assertEqual(expected, self.both(event))

    def test_bash_nested_deeper_than_the_reader_follows_is_refused_where_it_may_run_git_alike_in_its_own_process(
        self,
    ) -> None:
        # Bash reads this text, and the reader does not (tests/tools/test_bash_syntax.py holds both), so the event is
        # handed over as text, past the check that Bash and the reader agree. A text the guard could not read is refused
        # where it may run git, and allowed with a note otherwise.
        for command, expected in (
            ("$( " * 300 + "git commit -m x" + " )" * 300, "deny"),
            ("$( " * 300 + "echo x" + " )" * 300, None),
            ("git status", None),
        ):
            with self.subTest(command=command[:30]):
                event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(self.hub)}
                self.assertEqual(expected, self.both(json.dumps(event)))
                self.assertNotIn("hub guard skipped", self.stderr)
        event = {
            "tool_name": "Bash",
            "tool_input": {"command": "$( " * 300 + "echo x" + " )" * 300},
            "cwd": str(self.hub),
        }
        self.both(json.dumps(event))
        self.assertIn("nests deeper than the reader follows", self.stderr)

    def test_a_git_write_in_or_beside_a_coprocess_or_after_a_multi_line_test_is_refused_from_the_hub(self) -> None:
        # The reader reads a coprocess's command as a subshell's and a `[[ ]]` over its line breaks to its `]]`, as
        # Bash does (tests/tools/test_bash_syntax.py holds both), so the git call in or beside each is judged.
        for command in (
            "coproc git commit -m x",
            "git commit -m x && coproc true",
            "coproc true; git commit -m x",
            "git commit -m x\ncoproc true",
            "[[ -n x\n]]; git commit -m x",
            'if [[ -n "$a" &&\n -n "$b"\n]]; then git commit -m x; fi',
        ):
            with self.subTest(command=command):
                event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(self.hub)}
                self.assertEqual("deny", self.both(event))

    def test_a_git_write_in_a_body_s_substitution_the_reader_refuses_is_unread_and_one_beside_the_body_denied(
        self,
    ) -> None:
        # Bash runs whatever a substitution in an unquoted here-document's body holds, so one the reader refuses leaves
        # the command unread, refused where it may run git; a git write beside the here-document is still judged.
        for command in (
            "cat <<EOF\n$(if [ -n x ]; then git commit -m x; fi })\nEOF",
            "cat <<EOF\n$(for x in a; { git commit -m x; })\nEOF",
        ):
            with self.subTest(command=command):
                event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(self.hub)}
                self.assertEqual("deny", self.both(json.dumps(event)))
                self.assertIn("Bash would not read it as written, or the guard cannot", self.reason)
        for command in ("cat <<EOF\n$(if)\nEOF\ngit commit -m x", "git commit -m x; cat <<EOF\n$(fi)\nEOF"):
            with self.subTest(command=command):
                event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(self.hub)}
                self.assertEqual("deny", self.both(json.dumps(event)))


class ReaderFailureTests(GuardTestCase):
    """A reader or a judgment that fails leaves a command the guard does not read: refused while a guarded hub is in
    view, and allowed with a note otherwise, as a part the readers do not read is."""

    def outside(self) -> Path:
        outside = self.root / "not-a-repository"
        outside.mkdir(exist_ok=True)
        return outside

    def shell(self, tool: str, command: str, cwd: Path) -> str | None:
        # Handed over as text: a reader made to fail cannot agree with Bash.
        return self.decision(json.dumps({"tool_name": tool, "tool_input": {"command": command}, "cwd": str(cwd)}))

    def test_any_error_inside_a_reader_is_refused_while_a_hub_is_in_view(self) -> None:
        for tool, target, name, error in (
            ("Bash", bash_syntax, "parse", ValueError("the reader broke")),
            ("Bash", bash_syntax, "parse", RecursionError("maximum recursion depth exceeded")),
            ("Monitor", hub_guard.BashReader, "read_list", KeyError("variables")),
            ("PowerShell", hub_guard, "powershell_events", KeyError("events")),
        ):
            with (
                self.subTest(tool=tool, failing=name, error=type(error).__name__),
                mock.patch.object(target, name, side_effect=error),
            ):
                self.assertEqual("deny", self.shell(tool, "git commit -m x", self.hub))
                self.assertIn(f"The guard failed reading this command ({type(error).__name__}: ", self.reason)
                self.assertEqual("deny", self.shell(tool, "echo done", self.hub))
                # With no hub in view, a failure is refused where the text may run git or write a file, and allowed
                # with a note otherwise.
                self.assertEqual("deny", self.shell(tool, "git commit -m x", self.outside()))
                self.assertEqual(
                    f"The guard failed reading this command ({type(error).__name__}: {error}), and it holds the word "
                    f"git, which may run git or write a file, so it is refused. {hub_guard.REWRITE_IT}",
                    self.reason,
                )
                self.assertIsNone(self.shell(tool, "echo done", self.outside()))
                self.assertIn(f"hub guard skipped: {type(error).__name__}: ", self.stderr)

    def test_an_error_before_the_guarded_hubs_in_view_are_known_is_refused_where_the_text_may_run_git(self) -> None:
        with mock.patch.object(hub_guard, "hubs_in_view", side_effect=RuntimeError("no hubs")):
            for tool in ("Bash", "Monitor", "PowerShell"):
                with self.subTest(tool=tool):
                    self.assertEqual("deny", self.shell(tool, "git commit -m x", self.hub))
                    self.assertEqual(
                        "The guard failed reading this command (RuntimeError: no hubs), and it holds the word git, "
                        f"which may run git or write a file, so it is refused. {hub_guard.REWRITE_IT}",
                        self.reason,
                    )
                    self.assertEqual("deny", self.shell(tool, "echo x > notes.txt", self.hub))
                    self.assertIsNone(self.shell(tool, "echo done", self.hub))
                    self.assertEqual("hub guard skipped: RuntimeError: no hubs\n", self.stderr)

    def test_an_error_reading_the_event_s_folder_is_refused_where_its_command_may_run_git(self) -> None:
        # The command is taken from the event before anything else in it is read, so a folder the guard cannot read
        # still leaves the command it fails on.
        with mock.patch.object(platform_support, "from_shell_path", side_effect=ValueError("no folder")):
            for tool in ("Bash", "Monitor", "PowerShell"):
                with self.subTest(tool=tool):
                    self.assertEqual("deny", self.shell(tool, "git commit -m x", self.outside()))
                    self.assertEqual(
                        "The guard failed reading this command (ValueError: no folder), and it holds the word git, "
                        f"which may run git or write a file, so it is refused. {hub_guard.REWRITE_IT}",
                        self.reason,
                    )
                    self.assertIsNone(self.shell(tool, "echo done", self.outside()))
                    self.assertEqual("hub guard skipped: ValueError: no folder\n", self.stderr)

    def test_a_reader_s_failure_with_no_hub_in_view_is_refused_where_the_text_may_run_git_or_write(self) -> None:
        # ReadingTimeout, RecursionError, MemoryError, and a ValueError, each raised inside a tool's reader with no
        # guarded hub in view: refused for each spelling the scan reads as git, gh, a redirection, or an escape.
        outside = self.outside()
        for tool, target, name in (
            ("Bash", bash_syntax, "parse"),
            ("Monitor", hub_guard.BashReader, "read_list"),
            ("PowerShell", hub_guard, "powershell_events"),
        ):
            for error in (
                hub_guard.ReadingTimeout("the reading time ended"),
                RecursionError("maximum recursion depth exceeded"),
                MemoryError(),
                ValueError("the reader broke"),
            ):
                with mock.patch.object(target, name, side_effect=error):
                    for command, trigger in (
                        (f'git -C "{self.hub}" commit -m x', "the word git"),
                        (f'echo y > "{self.hub}/README.md"', "a redirection `>`"),
                        ("g''it commit -m x", "the word git"),
                        ("git-commit -m x", "the word git"),
                        ("gh pr checkout 1", "the word gh"),
                        ("$'\\x67'it commit -m x", "an ANSI-C string `$'`"),
                    ):
                        with self.subTest(tool=tool, error=type(error).__name__, command=command):
                            self.assertEqual("deny", self.shell(tool, command, outside))
                            self.assertIn(f"and it holds {trigger}, which may run git or write a file", self.reason)
                    for command in ("echo hi", "ls"):
                        with self.subTest(tool=tool, error=type(error).__name__, command=command):
                            self.assertIsNone(self.shell(tool, command, outside))

    def test_an_error_reading_a_shell_alias_is_a_part_of_the_command_the_guard_cannot_read(self) -> None:
        self.git(self.hub, "config", "alias.save", "!git commit -m x")
        with mock.patch.object(hub_guard, "read_bash", side_effect=RecursionError("maximum recursion depth exceeded")):
            self.assertEqual("deny", self.shell("Bash", "git save", self.tree))
        self.assertIn("The guard failed reading this command (RecursionError: ", self.reason)

    def test_a_refusal_whose_reason_json_cannot_carry_still_refuses_with_the_fixed_reason(self) -> None:
        # A reason can quote an error naming a path whose name decoded to a lone surrogate, which json_writer
        # refuses. The guard still prints its refusal so the blocked call has a reason.
        with mock.patch.object(hub_guard, "denied", side_effect=OSError("cannot read /hub/x\udcff")):
            self.assertEqual("deny", self.shell("Bash", "git commit -m x", self.hub))
        self.assertEqual(
            f"The guard refused this command for a reason that holds what JSON cannot carry. {hub_guard.DENY_REASON}",
            self.reason,
        )

    def test_an_error_judging_a_command_is_refused_while_a_guarded_hub_is_in_view(self) -> None:
        with mock.patch.object(hub_guard, "denied", side_effect=RuntimeError("the judge broke")):
            for tool in ("Bash", "PowerShell"):
                with self.subTest(tool=tool):
                    self.assertEqual("deny", self.shell(tool, "git commit -m x", self.hub))
                    self.assertEqual(
                        "The guard failed reading this command (RuntimeError: the judge broke), so it is refused "
                        f"while a hub is guarded. {hub_guard.REWRITE_IT} {hub_guard.DENY_REASON}",
                        self.reason,
                    )
                    # With no hub in view, refused where the text may run git or write a file.
                    self.assertEqual("deny", self.shell(tool, "git commit -m x", self.outside()))
                    self.assertEqual(
                        "The guard failed reading this command (RuntimeError: the judge broke), and it holds the word "
                        f"git, which may run git or write a file, so it is refused. {hub_guard.REWRITE_IT}",
                        self.reason,
                    )
                    self.assertIsNone(self.shell(tool, "echo done", self.outside()))
                    self.assertIn("hub guard skipped: RuntimeError: the judge broke", self.stderr)


class FailedReadScanTests(unittest.TestCase):
    """What the guard looks for in a command it could not read: a word Bash may run as git or gh, a redirection that
    may write a file, or an escape that may spell any letter (hub_guard.may_write)."""

    def test_the_scan_finds_git_gh_a_redirection_and_an_escape_in_every_spelling(self) -> None:
        for text, trigger in (
            ("git status", "the word git"),
            ("/usr/bin/git status", "the word git"),
            ("''git status", "the word git"),
            ("\\git status", "the word git"),
            ("X=1 git status", "the word git"),
            ("g''it status", "the word git"),
            ('"g"it status', "the word git"),
            ("g\\it status", "the word git"),
            ('g$""it status', "the word git"),
            ("g$''it status", "an ANSI-C string `$'`"),
            ("g`it status", "the word git"),
            ("g\\\r\nit status", "the word git"),
            ("git-commit -m x", "the word git"),
            ("git.exe status", "the word git"),
            ("GIT status", "the word git"),
            ("${a}git status", "the word git"),
            ("git${a} status", "the word git"),
            ("git$a status", "the word git"),
            ("git", "the word git"),
            ("echo x\ngit status", "the word git"),
            ("echo x\r\ngit status", "the word git"),
            ("echo `git status`", "the word git"),
            ("x`git status`", "the word git"),
            ("git\nx", "the word git"),
            # Every joiner ends a word at its edge, as `\` does in a Windows path the readers settle to git.
            ("'C:\\Program Files\\Git\\cmd\\git.exe' status", "the word git"),
            ("C:\\tools\\git.exe status", "the word git"),
            ("~\\bin\\git status", "the word git"),
            ("x'git' status", "the word git"),
            ('x"git" status', "the word git"),
            ("git'x' status", "the word git"),
            # PowerShell's typographic quotes, which it reads as ' and ".
            ("g\u2018\u2019it status", "the word git"),
            ("g\u201a\u201bit status", "the word git"),
            ("g\u201c\u201dit status", "the word git"),
            ("g\u201eit status", "the word git"),
            ("& \u2018git\u2019 status", "the word git"),
            ("& \u201cgit\u201d status", "the word git"),
            ("C:\\tools\u2019git status", "the word git"),
            ("echo .git", "the word git"),
            ("git --git-dir=x status", "the word git"),
            ("echo --git-dir", "the word git"),
            ("gh pr checkout 1", "the word gh"),
            ("x;gh pr checkout 1", "the word gh"),
            ("G\\H pr checkout 1", "the word gh"),
            ("echo x > out.txt", "a redirection `>`"),
            ("echo x >> out.txt", "a redirection `>`"),
            ("echo x &> out.txt", "a redirection `>`"),
            ("echo x >&out.txt", "a redirection `>`"),
            # Bash writes the output to a file named X: only digits or a `-` after `>&` duplicate a descriptor.
            ("echo x >&X", "a redirection `>`"),
            ("echo x >/dev/nullx", "a redirection `>`"),
            ("echo x >/dev/null/x", "a redirection `>`"),
            ("echo x 2>&1x", "a redirection `>`"),
            ("echo x >&-x", "a redirection `>`"),
            ("echo x >", "a redirection `>`"),
            ("echo x >&", "a redirection `>`"),
            ("a->b", "a redirection `>`"),
            ('echo "a -> b"', "a redirection `>`"),
            ("$'\\x67'it status", "an ANSI-C string `$'`"),
            ("`u{67}it status", "a PowerShell escape `` `u{ ``"),
            ("`U{67}it status", "a PowerShell escape `` `u{ ``"),
        ):
            with self.subTest(text=text):
                self.assertEqual(trigger, hub_guard.may_write(text))

    def test_the_scan_passes_over_words_holding_git_or_gh_and_redirections_that_write_no_file(self) -> None:
        for text in (
            "",
            "echo hi",
            'echo "unclosed',
            "echo github digit legit gitignore",
            "echo through high right length",
            "echo $xgit $git_dir",
            "echo g it",
            "echo x 2>&1",
            "echo x >&2; echo y",
            # A descriptor of more than one digit duplicates as one of one digit does.
            "echo x >&10",
            "echo x 2>&12 | cat",
            "echo x >&-",
            "echo x >/dev/null",
            "echo x 2> /dev/null | cat",
            "echo x &>/dev/null && echo y",
            "(echo x >/dev/null)",
            "echo x 2>&1|cat",
            "echo x >/dev/null\techo",
        ):
            with self.subTest(text=text):
                self.assertIsNone(hub_guard.may_write(text))

    def test_the_scan_reads_letters_as_written_not_as_a_brace_expansion_or_a_glob_makes_them(self) -> None:
        # A stated limit of the contract: Bash expands each of these to a word git, a glob where a file of git's name
        # matches, and the scan, which reads the letters as the text writes them, finds none; a git written whole
        # beside a brace it does find.
        for text in (
            "gi{t,} status",
            "{g,}it status",
            "g{i,x}t status",
            "gi{s..u} status",
            "g[i]t status",
            "g?t status",
            "gi* status",
            "/usr/bin/g[i]t status",
            # A name a substitution or a variable builds when the command runs, whose letters are not in the text.
            "$(printf g)it status",
            "g${a}t status",
            "a=g; b=it; $a$b status",
            "$a$b status",
            "a=gi; ${a}t status",
        ):
            with self.subTest(text=text):
                self.assertIsNone(hub_guard.may_write(text))
        self.assertEqual("the word git", hub_guard.may_write("{git,} status"))

    def test_each_spelling_the_scan_reads_as_git_or_gh_is_one_bash_runs_it_for(self) -> None:
        # A stub git and gh first on PATH, never the real ones, each leaving a mark when Bash runs it.
        with tempfile.TemporaryDirectory() as folder:
            stubs = Path(folder) / "bin"
            stubs.mkdir()
            for name in ("git", "gh"):
                stub = stubs / name
                stub.write_text(f'#!/bin/sh\n: > "$STUB_MARKS/{name}"\n', encoding="utf-8")
                stub.chmod(0o755)
            marks = Path(folder) / "marks"
            for text, ran in (
                ("g''it status", "git"),
                ('g$""it status', "git"),
                ("g$''it status", "git"),
                ("${a}git status", "git"),
                ("git${a} status", "git"),
                ("git$a status", "git"),
                ("true x\ngit status", "git"),
                ("echo `git status`", "git"),
                ("true x`git status`", "git"),
                ("$'\\x67'it status", "git"),
                ("G\\H pr checkout 1" if platform_support.WINDOWS else "g\\h pr checkout 1", "gh"),
            ):
                with self.subTest(text=text):
                    shutil.rmtree(marks, ignore_errors=True)
                    marks.mkdir()
                    # Git for Windows' bash.exe puts its own bin folders, which hold the real git, ahead of the PATH it
                    # is handed, so the script puts the stubs first itself, in the form Bash reads, before the text.
                    script = f'PATH="$(cd "$STUB_BIN" && pwd):$PATH"\n{text}'
                    platform_support.run_tool(
                        [bash_agreement.find_bash(), "-c", script],
                        {
                            "STUB_BIN": platform_support.normalize(stubs),
                            "STUB_MARKS": platform_support.normalize(marks),
                        },
                    )
                    self.assertTrue((marks / ran).exists(), f"Bash did not run {ran} for {text!r}")
                    self.assertIsNotNone(hub_guard.may_write(text))

    def test_the_scan_reads_each_character_once(self) -> None:
        steps = 0

        class Counted(str):
            @override
            def __iter__(self) -> Iterator[str]:
                nonlocal steps
                for character in str.__iter__(self):
                    steps += 1
                    yield character

        for run in ("g", "gi", "\\", "'", '"', "$", "`", "2>&1 ", "> /dev/null ", "`u", "x\n"):
            text = run * 5000
            with self.subTest(run=run):
                steps = 0
                self.assertIsNone(hub_guard.may_write(Counted(text)))
                self.assertEqual(len(text), steps)

    def test_the_characters_the_scan_reads_are_pinned(self) -> None:
        self.assertEqual(frozenset("'\"\\`$\r\n\u2018\u2019\u201a\u201b\u201c\u201d\u201e"), hub_guard.SCAN_JOINERS)
        self.assertEqual(
            frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_"), hub_guard.SCAN_WORD_CHARACTERS
        )
        self.assertEqual(frozenset(" \t;|&)\n"), hub_guard.SCAN_TERMINATORS)
        self.assertEqual("/dev/null", hub_guard.SCAN_NULL_DEVICE)
        self.assertEqual({"git": "the word git", "gh": "the word gh"}, hub_guard.SCAN_WORDS)


class FailedReadTests(GuardTestCase):
    """A command the guard could not read is refused where its text may run git or write a file (hub_guard.may_write),
    whether or not a guarded hub is in view, and allowed with a note otherwise."""

    def shell(self, tool: str, command: str, cwd: Path) -> str | None:
        # Handed over as text: Bash and the reader do not agree on a text the reader cannot read.
        return self.decision(json.dumps({"tool_name": tool, "tool_input": {"command": command}, "cwd": str(cwd)}))

    def test_a_text_bash_would_not_read_or_the_guard_cannot_is_refused_where_it_may_run_git_or_write(self) -> None:
        hub = self.hub
        for command, cwd, trigger in (
            # Bash runs the first line before it reports the second.
            (f'git -C "{hub}" commit -m x\n)', self.tree, "the word git"),
            ("${x:-" * 2000 + "}" * 2000 + f'; git -C "{hub}" commit -m x', self.tree, "the word git"),
            (f"bash -c 'git -C \"{hub}\" commit -m x\n)'", self.tree, "the word git"),
            # zsh's own syntax, which the guard reads as Bash does.
            ("{ git status }", self.tree, "the word git"),
            ("for f (a b) git add $f", self.tree, "the word git"),
            ("ls *(.) > out.txt", self.tree, "a redirection `>`"),
            # What the shell refuses too.
            ("git commit -m 'don't'", self.tree, "the word git"),
            # A newline, a backquote, or a `$` beside the word ends a word as well as joining one.
            (f'echo x\ngit -C "{hub}" commit -m x\n)', self.tree, "the word git"),
            (f'echo x`git -C "{hub}" commit -m x`\n)', self.tree, "the word git"),
            ("git\nx )", self.tree, "the word git"),
            (f'git$a -C "{hub}" commit -m x )', self.tree, "the word git"),
            # A Windows path to git, which Git Bash runs.
            (f"'C:\\Program Files\\Git\\cmd\\git.exe' -C \"{hub}\" commit -m x\n)", self.tree, "the word git"),
            (f"'C:\\tools\\git.exe' -C \"{hub}\" commit -m x\n)", self.tree, "the word git"),
            (f"'~\\bin\\git' -C \"{hub}\" commit -m x\n)", self.tree, "the word git"),
            # Extended globs, which the grammar does not read, Bash expanding each to the hub's path.
            (f'shopt -s extglob\ngit -C "{hub.parent}"/@("{hub.name}") commit -m x', self.tree, "the word git"),
            ("shopt -s extglob\necho x > @(README.md)", hub, "a redirection `>`"),
            ("shopt -s extglob\necho x > !(x)", hub, "a redirection `>`"),
            ("shopt -s extglob\necho x > +(README.md)", hub, "a redirection `>`"),
        ):
            for tool in ("Bash", "Monitor"):
                with self.subTest(tool=tool, command=command[:60], cwd=cwd.name):
                    self.assertEqual("deny", self.shell(tool, command, cwd))
                    self.assertTrue(
                        self.reason.startswith("The guard could not read this command (Bash would not read it as "),
                        self.reason,
                    )
                    self.assertIn(
                        f"), and it holds {trigger}, which may run git or write a file, so it is", self.reason
                    )
                    self.assertTrue(self.reason.endswith(BASH_SYNTAX_STEP if cwd == self.tree else HUB_STEP))

    def test_substitutions_and_shells_nested_past_the_limit_are_refused_where_they_may_run_git(self) -> None:
        for command in (
            "$( " * 5 + "git commit -m x" + " )" * 5,
            "$( " * 4 + "pwsh -Command 'git commit -m x'" + " )" * 4,
            "echo $( " * 6 + "echo x > notes.txt" + " )" * 6,
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertTrue(self.reason.endswith(NESTED_STEP), self.reason)
                self.assertIn("nest more than 4 deep", self.reason)
        self.assertIsNone(self.bash("$( " * 5 + "echo x" + " )" * 5, self.tree))

    def test_a_command_with_two_parts_the_guard_could_not_read_is_refused_for_the_first(self) -> None:
        # could_not_read keeps the first part it meets, whichever of the two stands first, and the command is
        # refused for it, with its step; the second part is not what the reason names. Outside any repository, so
        # that no guarded hub is in view and only the failed read refuses it.
        outside = self.root / "not-a-repository"
        outside.mkdir(exist_ok=True)
        braced = "echo ${ git status; }"
        nested = "$( " * 5 + "git commit -m x" + " )" * 5
        braced_reason = "Bash 5.3 runs the command after `${` and a blank in the current shell"
        nested_reason = "nest more than 4 deep"
        for command, first, second, step in (
            (f"{braced}; {nested}", braced_reason, nested_reason, BASH_SYNTAX_STEP),
            (f"{nested}; {braced}", nested_reason, braced_reason, NESTED_STEP),
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, outside))
                self.assertTrue(self.reason.startswith("The guard could not read this command ("), self.reason)
                self.assertIn(first, self.reason)
                self.assertNotIn(second, self.reason)
                self.assertTrue(self.reason.endswith(step), self.reason)

    def test_words_after_stop_parsing_are_a_part_the_guard_could_not_read(self) -> None:
        # PowerShell hands a native program the text after --% as written, so the guard reads it as a part it could
        # not read, refused where the text may run git or write a file, outside any repository as well.
        outside = self.root / "not-a-repository"
        outside.mkdir(exist_ok=True)
        for command in ("git status --% -s", "bash --% -c 'git commit -m x'", "env --% git commit -m x"):
            with self.subTest(command=command):
                self.assertEqual("deny", self.powershell(command, outside))
                self.assertTrue(self.reason.startswith("The guard could not read this command ("), self.reason)
                self.assertIn("is handed words after --% that the text does not settle", self.reason)
                self.assertIn("and it holds the word git", self.reason)
                self.assertTrue(self.reason.endswith(STOP_PARSING_STEP), self.reason)
        self.assertIsNone(self.powershell("bash --% -c 'echo x'", outside))

    def test_an_encoded_command_is_a_part_the_guard_could_not_read_its_decoded_script_scanned(self) -> None:
        # pwsh decodes -EncodedCommand's word as Base64 of UTF-16LE, so the guard scans the script it decodes with the
        # command's text, and reads it as a -Command script, so one encoded inside it is decoded too.
        outside = self.root / "not-a-repository"
        outside.mkdir(exist_ok=True)

        def encoded(script: str) -> str:
            return base64.b64encode(script.encode("utf-16-le")).decode("ascii")

        commit = encoded("git commit -m x")
        # A character outside Base64's alphabet, which .NET's reader refuses where a lenient one would pass over it.
        date = encoded("Get-Date")
        stray = f"{date[:4]}!{date[4:]}"
        for tool, command, trigger in (
            ("PowerShell", f"pwsh -EncodedCommand {commit}", "the word git"),
            # pwsh passes over blanks and line breaks inside the word, as .NET's Base64 reader does.
            ("PowerShell", f"pwsh -e '{commit[:8]} {commit[8:]}'", "the word git"),
            ("PowerShell", f"pwsh -e {encoded('Write-Output x > notes.txt')}", "a redirection `>`"),
            ("PowerShell", f"pwsh -e {encoded('pwsh -e ' + commit)}", "the word git"),
            ("Bash", f"pwsh -EncodedCommand {commit}", "the word git"),
            # A word pwsh would not decode, or that decodes to no UTF-16 text, is refused as well.
            ("PowerShell", "pwsh -EncodedCommand AAA", "an -EncodedCommand script the guard could not decode"),
            ("PowerShell", "pwsh -EncodedCommand 'A!AA'", "an -EncodedCommand script the guard could not decode"),
            ("PowerShell", "pwsh -EncodedCommand AA==", "an -EncodedCommand script the guard could not decode"),
            ("PowerShell", f"pwsh -EncodedCommand '{stray}'", "an -EncodedCommand script the guard could not decode"),
            # An -EncodedCommand with no word after it.
            ("PowerShell", "pwsh -EncodedCommand", "an -EncodedCommand script the guard could not decode"),
            ("Bash", "pwsh -EncodedCommand", "an -EncodedCommand script the guard could not decode"),
        ):
            with self.subTest(tool=tool, command=command):
                decision = self.powershell(command, outside) if tool == "PowerShell" else self.bash(command, outside)
                self.assertEqual("deny", decision)
                self.assertTrue(self.reason.startswith("The guard could not read this command ("), self.reason)
                self.assertIn("-EncodedCommand runs a script its text spells encoded", self.reason)
                self.assertIn(f"and it holds {trigger}", self.reason)
                self.assertTrue(self.reason.endswith(ENCODED_STEP), self.reason)
        self.assertIsNone(self.powershell(f"pwsh -e {encoded('Get-Date')}", outside))
        self.assertIsNone(self.bash(f"pwsh -e {encoded('Get-Date')}", outside))

    def test_an_encoded_script_is_read_at_the_depth_of_the_start_up_that_runs_it(self) -> None:
        # The depth counts toward NESTING_LIMIT across the decoding, so an encoded script restarts no count.
        script = base64.b64encode("Get-Date".encode("utf-16-le")).decode("ascii")
        reading = hub_guard.Reading(isolated_environment(), text=f"pwsh -e {script}")
        with mock.patch.object(hub_guard, "read_powershell", return_value=True) as read:
            hub_guard.read_powershell_start("pwsh", ["-e", script], self.root, reading, 3)
        read.assert_called_once_with("Get-Date", mock.ANY, reading, 3)

    def test_only_a_shell_or_a_powershell_past_the_nesting_limit_is_a_part_the_guard_could_not_read(self) -> None:
        nested = ("substitutions and shells nest more than 4 deep, and the rest is not read", NESTED_STEP)
        for program, failed in (("bash", nested), ("pwsh", nested), ("powershell", nested), ("echo", None)):
            with self.subTest(program=program):
                reading = hub_guard.Reading(isolated_environment(), text=program)
                hub_guard.PowerShellReader(reading, [], hub_guard.NESTING_LIMIT).past_nesting_limit(program)
                self.assertEqual(failed, reading.failed)

    def test_a_shell_nested_past_the_limit_in_powershell_is_refused_where_it_may_run_git(self) -> None:
        def quoted(text: str) -> str:
            return "'" + text.replace("'", "''") + "'"

        nested = "git commit -m x"
        for _ in range(5):
            nested = f"pwsh -Command {quoted(nested)}"
        self.assertEqual("deny", self.powershell(nested, self.tree))
        self.assertIn("nest more than 4 deep", self.reason)
        self.assertEqual("deny", self.powershell(f"bash -c {quoted(nested)}", self.tree))

    def test_a_failed_read_holding_neither_git_nor_a_write_stays_allowed_with_its_note(self) -> None:
        for command in ('echo "unclosed', "echo hi )", "ls *(.)", "{ ls }", "echo x >/dev/null )"):
            with self.subTest(command=command):
                self.assertIsNone(self.shell("Bash", command, self.tree))
                self.assertIn("hub guard could not judge part of the command: Bash would not read it", self.stderr)

    def test_a_failed_read_whose_git_name_is_built_when_it_runs_stays_allowed_as_a_stated_limit(self) -> None:
        # A stated limit of the contract: a name a substitution or a variable builds when the command runs has letters
        # the text does not hold, so the scan finds no git in a command the guard could not read, which is allowed.
        for built in ("$a$b status", "g${a}t status", "$(printf g)it status", "a=gi; ${a}t status"):
            command = f"{built}; echo hi )"
            with self.subTest(command=command):
                self.assertIsNone(self.shell("Bash", command, self.tree))
                self.assertIn("hub guard could not judge part of the command: Bash would not read it", self.stderr)
        self.assertEqual("deny", self.shell("Bash", "git status; echo hi )", self.tree))

    def test_a_powershell_command_pwsh_could_not_read_is_refused_where_it_may_run_git_or_write(self) -> None:
        outside = self.root / "not-a-repository"
        outside.mkdir(exist_ok=True)
        cut = Finished(0, b'{"events": [', b"")
        listed = Finished(0, b"[]", b"")
        unlisted = Finished(0, b'{"statements": []}', b"")
        # A tree whose statements leave out one of its commands, which the reader would read from where it does not
        # run, or not at all.
        unreached = Finished(
            0,
            json.dumps(
                {
                    "nodes": ["ScriptBlockAst", "CommandAst"],
                    "commands": [{"elements": [{"kind": "word", "text": "git"}, {"kind": "word", "text": "commit"}]}],
                    "statements": [],
                }
            ).encode("utf-8"),
            b"",
        )
        # A tree whose statements reach no command that carries its one file redirection.
        unredirected = Finished(
            0,
            json.dumps({"nodes": ["ScriptBlockAst"], "commands": [], "statements": [], "fileRedirections": 1}).encode(
                "utf-8"
            ),
            b"",
        )
        for failing, patch, step, note in (
            (
                "not found",
                mock.patch.object(platform_support, "find_pwsh", return_value=None),
                PWSH_MISSING_STEP,
                "could not find pwsh to read a PowerShell command",
            ),
            (
                "not started",
                mock.patch.object(hub_guard, "run_bounded", side_effect=OSError("no pwsh")),
                PWSH_MISSING_STEP,
                "could not start pwsh (no pwsh)",
            ),
            (
                "timed out",
                mock.patch.object(hub_guard, "run_bounded", side_effect=subprocess.TimeoutExpired("pwsh", 1)),
                PWSH_UNFINISHED_STEP,
                "pwsh did not read the command in what was left of the guard's 15 seconds",
            ),
            (
                "cut",
                mock.patch.object(hub_guard, "run_bounded", return_value=cut),
                PWSH_UNFINISHED_STEP,
                "pwsh could not read the command (exit code 0)",
            ),
            (
                "not its object",
                mock.patch.object(hub_guard, "run_bounded", return_value=listed),
                PWSH_UNFINISHED_STEP,
                "pwsh answered with something other than the reader's object",
            ),
            (
                "without its lists",
                mock.patch.object(hub_guard, "run_bounded", return_value=unlisted),
                PWSH_UNFINISHED_STEP,
                "pwsh answered without the nodes and commands the reader lists",
            ),
            (
                "a command no statement reaches",
                mock.patch.object(hub_guard, "run_bounded", return_value=unreached),
                PWSH_UNFINISHED_STEP,
                "the reader's statements do not list every PowerShell command where it runs",
            ),
            (
                "a file redirection no statement reaches",
                mock.patch.object(hub_guard, "run_bounded", return_value=unredirected),
                PWSH_UNFINISHED_STEP,
                "a file redirection the reader did not reach",
            ),
        ):
            with patch:
                for cwd in (self.tree, outside):
                    with self.subTest(failing=failing, cwd=cwd.name):
                        self.assertEqual("deny", self.powershell("git commit -m x", cwd))
                        self.assertTrue(
                            self.reason.startswith(f"The guard could not read this command ({note}), "), self.reason
                        )
                        self.assertIn("and it holds the word git, which may run git or write a file", self.reason)
                        self.assertTrue(self.reason.endswith(step), self.reason)
                        self.assertEqual("deny", self.powershell("Write-Output x > notes.txt", cwd))
                        self.assertIsNone(self.powershell("Get-ChildItem", cwd))
                        # Spellings of git only PowerShell reads: a Windows path and its typographic quotes.
                        for command in (
                            "& 'C:\\Program Files\\Git\\cmd\\git.exe' commit -m x",
                            "C:\\tools\\git.exe commit -m x",
                            "~\\bin\\git commit -m x",
                            "g\u2018\u2019it commit -m x",
                            "g\u201c\u201dit commit -m x",
                            "& \u2018git\u2019 commit -m x",
                            "& \u201cgit\u201d commit -m x",
                        ):
                            with self.subTest(command=command):
                                self.assertEqual("deny", self.powershell(command, cwd))
                                self.assertIn("and it holds the word git", self.reason)
        # A command holding a lone surrogate has no JSON form to hand pwsh. The hook refuses to read such an event, so
        # only a caller of the reader meets one.
        reading = hub_guard.Reading(self.environment, "git commit -m \udcff")
        self.assertIsNone(hub_guard.powershell_events(reading.text, reading))
        self.assertIsNotNone(reading.failed)
        self.assertTrue(str(reading.failed).startswith("('could not hand pwsh the command ("), reading.failed)
        self.assertEqual(hub_guard.REWRITE_IT, reading.failed[1] if reading.failed else None)


class EventEncodingTests(GuardTestCase):
    """The hook reads its event as the UTF-8 Claude Code writes, whatever the console's code page: a Windows console's,
    cp1252, leaves 0x9D, the last byte of U+201D, undefined."""

    def test_an_event_holding_a_character_the_console_code_page_cannot_decode_is_judged(self) -> None:
        for command, cwd, expected in (
            ('git commit -m "a \u201cquoted\u201d note"', self.hub, "deny"),
            ('echo "a \u201cquoted\u201d note"', self.hub, None),
            ('git commit -m "a \u201cquoted\u201d note"', self.tree, None),
        ):
            with self.subTest(command=command, cwd=cwd.name):
                event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}
                stdin = json.dumps(event, ensure_ascii=False).encode("utf-8")
                code, stdout, stderr = main_in_process(stdin, self.root, self.environment)
                self.assertEqual((0, ""), (code, stderr))
                if expected is None:
                    self.assertEqual("", stdout)
                else:
                    decision = json.loads(stdout)["hookSpecificOutput"]
                    self.assertEqual(expected, decision["permissionDecision"])
                    self.assertIn(WRITES.format("commit"), decision["permissionDecisionReason"])

    def test_an_event_that_is_not_utf8_is_left_to_the_runner_s_failed_line(self) -> None:
        # Claude Code writes every event as UTF-8, so bytes that are not were not written by it whole: the guard judges
        # nothing of them, and the runner's FAILED line blocks the call through onFailure: block, as it did before.
        event = {"tool_name": "Bash", "tool_input": {"command": 'echo "\u201d"'}, "cwd": str(self.tree)}
        stdin = json.dumps(event, ensure_ascii=False).encode("utf-8").replace("\u201d".encode(), b"\x9d")
        with self.assertRaises(UnicodeDecodeError):
            main_in_process(stdin, self.root, self.environment)


class ReadingBoundTests(GuardTestCase):
    """The guard reads each command within a stated time, well inside the hook's own timeout, past which Claude Code
    blocks the command. What it cannot read in time is refused while a guarded hub is in view."""

    def shell(self, tool: str, command: str, cwd: Path) -> str | None:
        return self.bash(command, cwd) if tool == "Bash" else self.powershell(command, cwd)

    def test_a_reading_in_this_process_takes_its_time_from_the_tests_clock_and_never_from_the_wall(self) -> None:
        # Each look at the wall clock is a thousand seconds later, past any reading time; the readings, which start
        # pwsh and look places up with git, are read and judged all the same, by the commit rule.
        # Every process the readings start is handed the test's own limit, never a real part of the reading time, which
        # a slow start on a loaded runner could run out: pwsh through the guard's run_bounded, git through the client's.
        wall = types.SimpleNamespace(monotonic=itertools.count(step=1000).__next__)
        handed: list[tuple[str, float]] = []

        def recorded(command: Sequence[str], timeout: float, **options: Any) -> Finished:
            handed.append((Path(command[0]).stem.lower(), timeout))
            return run_bounded(command, timeout, **options)

        for tool, command in (("Bash", "git commit -m x"), ("PowerShell", "git commit -m x")):
            with (
                self.subTest(tool=tool),
                mock.patch.object(hub_guard, "time", wall),
                mock.patch.object(hub_guard, "run_bounded", side_effect=recorded),
                mock.patch.object(git_client, "run_bounded", side_effect=recorded),
            ):
                self.assertEqual("deny", self.shell(tool, command, self.hub))
                self.assertIn(WRITES.format("commit"), self.reason)
        self.assertTrue({"git", "pwsh"} <= {program for program, _ in handed}, handed)
        self.assertEqual({PROCESS_SECONDS}, {timeout for _, timeout in handed}, handed)

    def test_a_command_not_read_within_the_reading_time_is_refused_while_a_hub_is_in_view(self) -> None:
        with mock.patch.object(hub_guard, "READING_SECONDS", 0):
            self.assertEqual("deny", self.decision(json.dumps(self.event("git status", self.hub))))
            self.assertEqual(
                "The guard failed reading this command (ReadingTimeout: the guard did not finish reading it within 0 "
                f"seconds), so it is refused while a hub is guarded. {hub_guard.REWRITE_IT} {hub_guard.DENY_REASON}",
                self.reason,
            )
            self.assertEqual("deny", self.decision(json.dumps(self.event("echo done", self.hub))))
            # A reading cut short before the lookups of the places it names, in either reader, with no hub of the
            # session's own in view, is refused where the text may run git or write a file, since no place it names was
            # looked up as a hub's, and allowed with a note otherwise.
            outside = self.root / "not-a-repository"
            outside.mkdir()
            environment = {name: value for name, value in self.environment.items() if name != "CLAUDE_PROJECT_DIR"}
            for tool in ("Bash", "PowerShell"):
                with self.subTest(tool=tool):
                    command = f'git -C "{self.hub}" commit -m x'
                    self.assertEqual("deny", self.decision(json.dumps(self.event(command, outside, tool)), environment))
                    self.assertEqual(
                        "The guard failed reading this command (ReadingTimeout: the guard did not finish reading it "
                        "within 0 seconds), and it holds the word git, which may run git or write a file, so it is "
                        f"refused. {hub_guard.REWRITE_IT}",
                        self.reason,
                    )
                    self.assertIsNone(self.decision(json.dumps(self.event("echo done", outside, tool)), environment))
                    self.assertIn("hub guard skipped: ReadingTimeout: the guard did not finish reading it", self.stderr)
                    self.assertEqual("deny", self.decision(json.dumps(self.event(command, self.hub, tool))))

    def event(self, command: str, cwd: Path, tool: str = "Bash") -> dict[str, object]:
        return {"tool_name": tool, "tool_input": {"command": command}, "cwd": str(cwd)}

    def test_a_slow_reading_is_refused_once_it_passes_the_reading_time(self) -> None:
        # Each look at the clock is a second later, so a command read in more than READING_SECONDS looks is too slow.
        for tool, step, last in (("Bash", "true; ", "git status"), ("PowerShell", "echo a; ", "git status")):
            for repeats, expected in ((2, None), (20, "deny")):
                with (
                    self.subTest(tool=tool, repeats=repeats),
                    mock.patch.object(hub_guard, "reading_clock", side_effect=itertools.count()),
                ):
                    self.assertEqual(
                        expected, self.decision(json.dumps(self.event(step * repeats + last, self.hub, tool)))
                    )
                    if expected is not None:
                        self.assertIn("within 15 seconds", self.reason)

    def test_an_alias_expansion_is_read_within_the_same_reading_time(self) -> None:
        self.git(self.hub, "config", "alias.look", "!git status")
        reading = hub_guard.read_command("Bash", "git look", self.tree, self.environment)
        self.assertEqual(["look"], [call.subcommand for call in reading.calls])
        # The judge's first look at the clock is in time; the next, inside the alias's expansion, is not.
        looks = iter([reading.deadline - 1])
        with (
            mock.patch.object(hub_guard, "reading_clock", side_effect=lambda: next(looks, reading.deadline + 1)),
            self.assertRaises(hub_guard.ReadingTimeout),
        ):
            hub_guard.denied(reading, {self.hub})

    def test_an_alias_of_an_alias_is_read_within_the_same_reading_time(self) -> None:
        self.git(self.hub, "config", "alias.look", "peek")
        self.git(self.hub, "config", "alias.peek", "!git status")
        reading = hub_guard.read_command("Bash", "git look", self.tree, self.environment)
        # Both judges' looks at the clock are in time; the next, inside the second alias's expansion, is not.
        looks = iter([reading.deadline - 1, reading.deadline - 1])
        with (
            mock.patch.object(hub_guard, "reading_clock", side_effect=lambda: next(looks, reading.deadline + 1)),
            self.assertRaises(hub_guard.ReadingTimeout),
        ):
            hub_guard.denied(reading, {self.hub})

    def test_the_reading_time_ends_at_the_deadline_and_not_a_moment_before(self) -> None:
        reading = hub_guard.Reading({}, deadline=100.0)
        for now, left in ((99.0, 1.0), (99.5, 0.5), (99.875, 0.125)):
            with self.subTest(now=now), mock.patch.object(hub_guard, "reading_clock", return_value=now):
                self.assertEqual(left, reading.time_left())
        for now in (100.0, 100.5):
            with (
                self.subTest(now=now),
                mock.patch.object(hub_guard, "reading_clock", return_value=now),
                self.assertRaises(hub_guard.ReadingTimeout),
            ):
                reading.time_left()

    def test_the_hub_lookups_after_reading_end_with_the_reading_time(self) -> None:
        # Each place the command names is looked up after reading; each lookup here costs a simulated second, and the
        # clock moves only then, so a command naming more places than the reading time has seconds is refused at the
        # deadline, after no more lookups than that.
        places = []
        for index in range(40):
            place = self.root / f"place-{index}"
            place.mkdir()
            places.append(place)
        command = "".join(f'git -C "{place.as_posix()}" status; ' for place in places) + "git commit -m x"
        clock = [0.0]
        looked_up: list[tuple[float, float]] = []
        find = worktrees.checkout_of

        def slow_checkout_of(path: Path, timeout: float = worktrees.GUARD_GIT_TIMEOUT_SECONDS) -> object:
            # The limit the guard asked for this lookup's git call; git itself is handed the test's own.
            looked_up.append((clock[0], self.asked[-1]))
            found = find(path, timeout)
            clock[0] += 1
            return found

        with (
            mock.patch.object(hub_guard, "reading_clock", side_effect=lambda: clock[0]),
            mock.patch.object(worktrees, "checkout_of", side_effect=slow_checkout_of),
        ):
            self.assertEqual("deny", self.decision(self.event(command, self.tree)))
        self.assertIn("within 15 seconds", self.reason)
        self.assertLessEqual(clock[0], hub_guard.READING_SECONDS)
        self.assertLessEqual(len(looked_up), hub_guard.READING_SECONDS)
        for started, timeout in looked_up:
            self.assertLessEqual(timeout, hub_guard.READING_SECONDS - started)

    def test_a_lookup_the_reading_time_cuts_short_is_refused_with_no_hub_in_view_of_the_session(self) -> None:
        # The session starts outside every repository and has no project, so only a place the command names can bring
        # a guarded hub into view. Each lookup costs a simulated second; the hub is named first, so it is found before
        # the time runs out, or last, so it is never looked up. Either way a place not looked up may be a hub's.
        outside = self.root / "outside"
        outside.mkdir()
        places = []
        for index in range(40):
            place = self.root / f"place-{index}"
            place.mkdir()
            places.append(place)
        named = "".join(f'git -C "{place.as_posix()}" status; ' for place in places)
        hub_call = f'git -C "{self.hub.as_posix()}" commit -m x; '
        environment = {name: value for name, value in self.environment.items() if name != "CLAUDE_PROJECT_DIR"}
        find = worktrees.checkout_of
        clock = [0.0]

        def slow_checkout_of(path: Path, timeout: float = worktrees.GUARD_GIT_TIMEOUT_SECONDS) -> object:
            found = find(path, timeout)
            clock[0] += 1
            return found

        for label, command, expected in (
            ("hub first", hub_call + named + "echo done", "deny"),
            ("hub last", named + hub_call + "echo done", "deny"),
            ("no hub", named + "echo done", "deny"),
            ("in time", hub_call.replace("commit -m x", "status") + "echo done", None),
        ):
            clock[0] = 0.0
            with (
                self.subTest(label),
                mock.patch.object(hub_guard, "reading_clock", side_effect=lambda: clock[0]),
                mock.patch.object(worktrees, "checkout_of", side_effect=slow_checkout_of),
            ):
                self.assertEqual(expected, self.decision(self.event(command, outside), environment))
                if expected is not None:
                    self.assertIn("ReadingTimeout: the guard did not finish reading it within 15 seconds", self.reason)

    def test_a_reading_time_that_runs_out_after_the_lookups_finish_with_no_hub_in_view_is_refused_where_it_may_write(
        self,
    ) -> None:
        # Every place was looked up and none is a guarded hub's, so a timeout in judging leaves no hub in view: the
        # command is refused where its text may run git or write a file, and allowed with a note otherwise.
        outside = self.root / "outside"
        outside.mkdir()
        environment = {name: value for name, value in self.environment.items() if name != "CLAUDE_PROJECT_DIR"}
        timeout = hub_guard.ReadingTimeout("the guard did not finish reading it within 15 seconds")
        with mock.patch.object(hub_guard, "denied", side_effect=timeout):
            self.assertEqual("deny", self.decision(self.event("git status", outside), environment))
            self.assertIn("), and it holds the word git, which may run git or write a file", self.reason)
            self.assertIsNone(self.decision(self.event("echo done", outside), environment))
        self.assertIn("hub guard skipped: ReadingTimeout: the guard did not finish reading it", self.stderr)

    def test_a_lookup_while_judging_ends_with_the_reading_time(self) -> None:
        # The judge's look at the clock before the call is in time; the hub lookup the call then makes is not.
        reading = hub_guard.read_command("Bash", "git status", self.hub, self.environment)
        looks = iter([reading.deadline - 1])
        with (
            mock.patch.object(hub_guard, "reading_clock", side_effect=lambda: next(looks, reading.deadline + 1)),
            self.assertRaises(hub_guard.ReadingTimeout),
        ):
            hub_guard.denied(reading, {self.hub})

    def test_a_lookup_while_reading_ends_with_the_reading_time(self) -> None:
        # pwsh is handed what is left of the reading time, which is over.
        reading = hub_guard.start_reading("git status", self.hub, self.environment)
        with (
            mock.patch.object(hub_guard, "reading_clock", return_value=reading.deadline + 1),
            self.assertRaises(hub_guard.ReadingTimeout),
        ):
            hub_guard.read_into(reading, "PowerShell", self.hub, self.environment)

    def test_a_lookups_git_call_gets_what_is_left_of_the_reading_time(self) -> None:
        # self.asked holds the limit the guard asks for each git call; git itself is handed the test's own, which
        # PowerShellReaderStartTests holds is the one asked for outside the tests.
        with mock.patch.object(hub_guard, "reading_clock", return_value=100.0):
            hub_guard.lookup_timeout()
            self.assertEqual([worktrees.GUARD_GIT_TIMEOUT_SECONDS], self.asked)
            with hub_guard.lookups_within(103.0):
                self.asked.clear()
                hub_guard.lookup_timeout()
                self.assertEqual([3.0], self.asked)
                self.asked.clear()
                with (
                    mock.patch.object(worktrees, "git", wraps=worktrees.git) as git,
                    mock.patch.object(worktrees.CLIENT, "output", wraps=worktrees.CLIENT.output) as output,
                ):
                    hub_guard.guarded_hub_at.cache_clear()
                    hub_guard.guarded_hub_of_repository.cache_clear()
                    with mock.patch.dict(os.environ, self.environment, clear=True):
                        self.assertEqual(self.hub, hub_guard.guarded_hub_at(self.hub / "README.md"))
                        self.assertEqual(self.hub, hub_guard.guarded_hub_of_repository(self.hub / ".git"))
                    hub_guard.guarded_hub_at.cache_clear()
                    hub_guard.guarded_hub_of_repository.cache_clear()
                # The checkout's lookup, the opt-in's, and the git directory's each ask for what is left.
                self.assertTrue(git.call_args_list)
                self.assertEqual(len(git.call_args_list) + len(output.call_args_list), len(self.asked))
                self.assertEqual({3.0}, set(self.asked))
            self.asked.clear()
            with hub_guard.lookups_within(120.0):
                hub_guard.lookup_timeout()
            with hub_guard.lookups_within(100.0), self.assertRaises(hub_guard.ReadingTimeout):
                hub_guard.guard_enabled(self.hub)
            hub_guard.lookup_timeout()
            self.assertEqual([worktrees.GUARD_GIT_TIMEOUT_SECONDS] * 2, self.asked)

    def test_the_hubs_a_command_names_are_the_guarded_hubs_its_settled_places_reach(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        with mock.patch.dict(os.environ, self.environment, clear=True):
            command = f'git -C "{self.hub.as_posix()}" status; git -C "{self.tree.as_posix()}" status; git status'
            reading = hub_guard.read_command("Bash", command, outside, self.environment)
            self.assertEqual({self.hub}, hub_guard.reached_hubs(reading))
            self.assertEqual(set(), hub_guard.reached_hubs(hub_guard.read_command("Bash", "git status", outside, {})))

    def test_the_hubs_in_view_are_found_whatever_the_reading_time(self) -> None:
        # Which hubs are in view decides whether a command not read in time is refused, so finding them never ends
        # with the reading time.
        with mock.patch.object(hub_guard, "READING_SECONDS", 0):
            reading = hub_guard.start_reading("git status", self.tree, self.environment)
        self.assertEqual({self.hub}, {Path(os.path.realpath(hub)) for hub in reading.context_hubs})


class PlaceLookupTests(GuardTestCase):
    """A place the command names whose hub lookup git answers with an error for, or does not finish within the reading
    time, may be a guarded hub's: it is never read as a place outside every repository, the hubs the other places
    reach stay in view, and a command naming git is refused. A start inside a git directory is looked up as the
    repository git acts on there."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.outside = self.root / "outside"
        self.outside.mkdir()
        self.unshared = {name: value for name, value in self.environment.items() if name != "CLAUDE_PROJECT_DIR"}

    def erroring_place(self) -> Path:
        """A directory below a checkout, whose `.git` file points nowhere, which git answers with an error for."""
        place = self.root / "broken checkout"
        place.mkdir()
        (place / ".git").write_text(f"gitdir: {self.root / 'gone'}\n", encoding="utf-8")
        return place

    def miscounted_place(self) -> Path:
        """A directory whose lookup git answers successfully with lines other than the two asked for."""
        place = self.root / "miscounted"
        place.mkdir()
        return place

    def test_a_place_git_answers_with_an_error_for_refuses_a_command_naming_git_and_keeps_the_hubs_found(
        self,
    ) -> None:
        hub_call = f'git -C "{self.hub.as_posix()}" commit -m x'
        find = worktrees.git
        miscounted = self.miscounted_place()

        def git(cwd: Path, *arguments: str, timeout: float | None = None) -> git_client.GitResult:
            if same(cwd, miscounted) and "--show-toplevel" in arguments:
                return git_client.GitResult(0, "/a\nb\n/c\n", "")
            return find(cwd, *arguments, timeout=timeout)

        for label, place in (("error", self.erroring_place()), ("line count", miscounted)):
            other = f'git -C "{place.as_posix()}" status'
            for order, command in (("hub first", f"{hub_call}; {other}"), ("hub last", f"{other}; {hub_call}")):
                with self.subTest(label, order=order), mock.patch.object(worktrees, "git", side_effect=git):
                    self.assertEqual("deny", self.bash(command, self.outside, self.unshared))
                    self.assertIn("GitError", self.reason)
                    self.assertNotIn("hub guard skipped", self.stderr)
            with self.subTest(label, order="alone"), mock.patch.object(worktrees, "git", side_effect=git):
                self.assertEqual("deny", self.bash(other, self.outside, self.unshared))
            # Every place is looked up, before the failing one and after it, before the error is raised.
            for order, command in (("found first", f"{hub_call}; {other}"), ("found last", f"{other}; {hub_call}")):
                reading = hub_guard.read_command("Bash", command, self.outside, self.unshared)
                found: set[Path] = set()
                with self.subTest(label, order=order):
                    with (
                        mock.patch.dict(os.environ, self.unshared, clear=True),
                        mock.patch.object(worktrees, "git", side_effect=git),
                        self.assertRaises(git_client.GitError),
                    ):
                        hub_guard.reached_hubs(reading, found)
                    self.assertEqual({self.hub}, {Path(os.path.realpath(hub)) for hub in found})
        self.assertIsNone(self.bash(f'git -C "{self.tree.as_posix()}" status', self.outside, self.unshared))

    def test_a_lookup_git_call_the_reading_time_cuts_short_refuses_a_command_naming_git(self) -> None:
        # The reading starts at 0 and its deadline is READING_SECONDS later; every later look at the clock leaves half
        # a millisecond, so the lookup's own git call is the one that runs out of time, not a look between calls. The
        # call given that half millisecond times out here as git_client times one out, since a real git can finish
        # within it on a fast runner; the calls given their whole time run git, under the test's own limit.
        looks = iter([0.0])
        timeouts: list[float] = []
        find = worktrees.git

        def git(cwd: Path, *arguments: str, timeout: float | None = None) -> git_client.GitResult:
            asked = self.asked[-1]
            timeouts.append(asked)
            if asked < worktrees.GUARD_GIT_TIMEOUT_SECONDS:
                raise git_client.GitError(
                    f"git {' '.join(arguments)} did not finish within {asked:g} seconds", kind="timeout"
                )
            return find(cwd, *arguments, timeout=timeout)

        with (
            mock.patch.object(
                hub_guard, "reading_clock", side_effect=lambda: next(looks, hub_guard.READING_SECONDS - 0.0005)
            ),
            mock.patch.object(worktrees, "git", side_effect=git),
        ):
            self.assertEqual("deny", self.bash(f'git -C "{self.hub}" commit -m x', self.outside, self.unshared))
        self.assertIn("GitError", self.reason)
        self.assertIn("did not finish", self.reason)
        self.assertIn(0.0005, [round(timeout, 4) for timeout in timeouts])

    def test_a_start_inside_a_hub_s_git_directory_is_the_hub_s(self) -> None:
        git_directory = (self.hub / ".git").as_posix()
        commands = (
            f'git -C "{git_directory}" symbolic-ref HEAD refs/heads/x',
            f'git -C "{git_directory}" update-ref refs/heads/main HEAD~1',
            f'git -C "{git_directory}/refs" symbolic-ref HEAD refs/heads/x',
            f'cd "{git_directory}" && git symbolic-ref HEAD refs/heads/x',
        )
        for cwd in (self.hub, self.tree, self.outside):
            for command in commands:
                with self.subTest(cwd=cwd.name, command=command):
                    self.assertEqual("deny", self.bash(command, cwd, self.unshared))
        # The session's own directory inside the hub's git directory brings the hub into view.
        self.assertEqual("deny", self.bash("git symbolic-ref HEAD refs/heads/x", self.hub / ".git", self.unshared))
        with mock.patch.dict(os.environ, self.environment, clear=True):
            self.assertEqual({self.hub}, hub_guard.hubs_in_view(self.hub / ".git" / "refs", self.unshared))
        # Another repository's git directory, and a worktree's own, are no guarded hub's.
        other = (self.other_repository() / ".git").as_posix()
        self.assertIsNone(self.bash(f'git -C "{other}" symbolic-ref HEAD refs/heads/x', self.outside, self.unshared))
        tree_git_directory = self.git(self.tree, "rev-parse", "--path-format=absolute", "--git-dir").strip()
        command = f'git -C "{tree_git_directory}" symbolic-ref HEAD refs/heads/x'
        self.assertIsNone(self.bash(command, self.outside, self.unshared))

    def test_the_git_directory_holding_a_path_is_found_only_inside_one(self) -> None:
        with mock.patch.dict(os.environ, self.environment, clear=True):
            for path in (self.hub / ".git", self.hub / ".git" / "refs" / "heads", self.hub / ".git" / "missing"):
                with self.subTest(path=path):
                    found = hub_guard.git_directory_holding(path)
                    self.assertTrue(found is not None and same(found, self.hub / ".git"))
            for path in (self.hub, self.tree / "README.md", self.outside, self.root / "missing" / "deeper"):
                with self.subTest(path=path):
                    self.assertIsNone(hub_guard.git_directory_holding(path))
            answers = (("true\n", 1), ("true\n/a\n/b\n", 3))
            for answer, count in answers:
                with (
                    self.subTest(answer=answer),
                    mock.patch.object(worktrees.CLIENT, "output", return_value=answer),
                    self.assertRaisesRegex(
                        git_client.GitError, f"answered {count} lines for the git directory holding"
                    ),
                ):
                    hub_guard.git_directory_holding(self.hub / ".git")
            failure = git_client.GitError("git could not read it", returncode=128)
            with (
                mock.patch.object(worktrees.CLIENT, "output", side_effect=failure),
                self.assertRaises(git_client.GitError),
            ):
                hub_guard.git_directory_holding(self.hub / ".git")
            # Its git call asks for what is left of the reading time, as every lookup's does.
            self.asked.clear()
            with (
                mock.patch.object(hub_guard, "reading_clock", return_value=100.0),
                hub_guard.lookups_within(103.0),
                mock.patch.object(worktrees.CLIENT, "output", wraps=worktrees.CLIENT.output) as output,
            ):
                hub_guard.git_directory_holding(self.hub / ".git")
            self.assertEqual([3.0], self.asked)
            self.assertEqual([PROCESS_SECONDS], [call.kwargs["timeout"] for call in output.call_args_list])


def same(left: Path, right: Path) -> bool:
    return os.path.normcase(os.path.realpath(left)) == os.path.normcase(os.path.realpath(right))


class NestedAliasTests(GuardTestCase):
    """An alias's expansion is judged by a judge of its own, which inherits the guarded hubs, the environment, the
    reading time, and the depth of the one that found it, and keeps its notes to itself."""

    def test_an_alias_chain_is_followed_through_each_judge_to_the_call_it_runs(self) -> None:
        # Three aliases deep stays inside the nesting limit only when each judge goes one level deeper.
        self.git(self.hub, "config", "alias.one", "two")
        self.git(self.hub, "config", "alias.two", "three")
        self.git(self.hub, "config", "alias.three", f'!git -C "{self.hub}" commit -m x')
        reading = hub_guard.read_command("Bash", "git one", self.tree, self.environment)
        reason = hub_guard.denied(reading, {self.hub})
        assert reason is not None
        self.assertIn(WRITES.format("commit"), reason)
        self.assertEqual(3, reason.count("is an alias for"))
        self.assertNotIn("nests more than", reason)

    def test_a_note_inside_an_alias_with_no_guarded_hub_in_view_is_kept_by_its_own_judge(self) -> None:
        self.git(self.hub, "config", "alias.save", '!git -C "$UNSET_HERE" commit -m x')
        reading = hub_guard.read_command("Bash", "git save", self.tree, self.environment)
        self.assertIsNone(hub_guard.denied(reading, set()))
        self.assertEqual([], reading.notes)


class HookCommandTests(GuardTestCase):
    """The hook command in the tracked .claude/settings.json, run in Git Bash as Claude Code runs it.

    A shim first on PATH for each Python name the test gives, `python` unless it says otherwise, records its
    arguments, so a test sees whether the command would start Python at all, by which name, and with what, without
    depending on which Python the machine has. A test that holds a name absent runs the command with a PATH of
    shims alone, `git`, `env`, and `awk` among them each running the program Bash finds, so no Python of the
    machine's is found by any name.
    """

    resident_pwsh = False

    def start_hook(
        self,
        variables: Mapping[str, str] | None = None,
        status: int = 0,
        pythons: Sequence[str] = ("python",),
        machine_path: bool = True,
    ) -> tuple[subprocess.CompletedProcess[str], dict[str, list[str]]]:
        """Run the tracked hook command in Bash; return its result and the arguments each Python shim was given."""
        bash = platform_support.find_bash()
        if bash is None:
            raise AssertionError("Git Bash was not found; it is required for repository validation.")
        settings = json.loads((REPOSITORY_ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
        [group] = settings["hooks"]["PreToolUse"]
        [hook] = group["hooks"]
        shims = self.root / ("shims" if machine_path else "shims-alone")
        shutil.rmtree(shims, ignore_errors=True)
        shims.mkdir()
        records = self.root / "python-arguments"
        shutil.rmtree(records, ignore_errors=True)
        records.mkdir()
        programs = {
            name: f'#!/bin/sh\nprintf \'%s\\n\' "$@" > "$SHIM_RECORDS/{name}"\nexit {status}\n' for name in pythons
        }
        if not machine_path:
            found = subprocess.run(
                [bash, "-c", "command -v git env awk"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=self.environment,
                check=True,
            ).stdout.splitlines()
            for name, program in zip(("git", "env", "awk"), found, strict=True):
                programs[name] = f"#!/bin/sh\nexec '{program}' \"$@\"\n"
        for name, text in programs.items():
            (shims / name).write_text(text, encoding="utf-8")
            (shims / name).chmod(0o755)  # Bash runs a program off Windows only when it is executable
        environment = {
            **self.environment,
            "CLAUDE_PROJECT_DIR": str(self.hub),
            "SHIM_RECORDS": str(records),
            "PATH": str(shims) + (os.pathsep + self.environment["PATH"] if machine_path else ""),
            **(variables or {}),
        }
        event = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git status"}, "cwd": str(self.hub)})
        completed = subprocess.run(
            [bash, "-c", hook["command"]],
            cwd=self.hub,
            input=event,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=environment,
            check=False,
        )
        started = {record.name: record.read_text(encoding="utf-8").splitlines() for record in records.iterdir()}
        return completed, started

    def run_hook(
        self, variables: Mapping[str, str] | None = None, note: str = "", status: int = 0
    ) -> tuple[int, list[str] | None]:
        """Run the hook with a `python` shim; return its status and the shim's arguments, None when it did not run."""
        completed, started = self.start_hook(variables, status)
        self.assertEqual(note, completed.stderr)
        self.assertLessEqual(started.keys(), {"python"})
        return completed.returncode, started.get("python")

    def test_a_clone_that_has_not_opted_in_starts_no_python(self) -> None:
        for value in (None, "false", "0"):
            with self.subTest(value=value):
                self.enable(value)
                self.assertEqual((0, None), self.run_hook())

    def test_an_opted_in_clone_runs_the_guard_under_the_project_directory(self) -> None:
        for value in ("true", "yes", "1"):
            with self.subTest(value=value):
                self.enable(value)
                code, arguments = self.run_hook()
                self.assertEqual(0, code)
                self.assertEqual(["-B", f"{self.hub}/tools/hub_guard.py"], arguments)

    def test_an_opted_in_clone_with_only_python3_runs_the_guard_with_python3(self) -> None:
        # Homebrew's Python on macOS, and Linux without python-is-python3, name Python `python3` alone, and a hook that
        # started `python` alone blocked every tool call there.
        self.enable("true")
        completed, started = self.start_hook(pythons=("python3",), machine_path=False)
        outcome = (completed.returncode, completed.stderr, started)
        self.assertEqual((0, "", {"python3": ["-B", f"{self.hub}/tools/hub_guard.py"]}), outcome)

    def test_python_is_run_before_python3_where_both_resolve(self) -> None:
        # Windows installers name Python `python`, and a `python3` there may be the Microsoft Store's alias.
        self.enable("true")
        for machine_path in (True, False):
            with self.subTest(machine_path=machine_path):
                completed, started = self.start_hook(pythons=("python", "python3"), machine_path=machine_path)
                outcome = (completed.returncode, completed.stderr, started)
                self.assertEqual((0, "", {"python": ["-B", f"{self.hub}/tools/hub_guard.py"]}), outcome)

    def test_a_clone_that_has_not_opted_in_needs_no_python_by_any_name(self) -> None:
        for value in (None, "false"):
            with self.subTest(value=value):
                self.enable(value)
                completed, started = self.start_hook(pythons=(), machine_path=False)
                self.assertEqual((0, "", "", {}), (completed.returncode, completed.stdout, completed.stderr, started))

    def test_an_opted_in_clone_with_no_python_by_either_name_fails_the_hook_naming_python3(self) -> None:
        # The hook declares onFailure: block, so a guarded clone with no Python is blocked, never left unguarded.
        self.enable("true")
        completed, started = self.start_hook(pythons=(), machine_path=False)
        self.assertEqual({}, started)
        self.assertNotEqual(0, completed.returncode)
        self.assertIn("python3", completed.stderr)

    def test_the_hook_blocks_on_a_failure_only_where_the_clone_has_opted_in(self) -> None:
        # The hook declares onFailure: block, so Claude Code blocks a command when the hook fails or times out; the
        # opt-in check exits 0 on every path where the clone has not opted in, so only a guarded clone can block.
        settings = json.loads((REPOSITORY_ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
        [hook] = settings["hooks"]["PreToolUse"][0]["hooks"]
        self.assertEqual(("block", 30), (hook["onFailure"], hook["timeout"]))
        for value in (None, "false"):
            with self.subTest(value=value):
                self.enable(value)
                self.assertEqual((0, None), self.run_hook(status=3))
        self.enable("true")
        code, arguments = self.run_hook(status=3)
        self.assertEqual(3, code, "a guard that fails in a guarded clone fails the hook, which Claude Code blocks")
        self.assertEqual(["-B", f"{self.hub}/tools/hub_guard.py"], arguments)

    def test_an_opt_in_git_cannot_read_is_allowed_with_a_note_that_names_the_failure(self) -> None:
        def not_a_boolean() -> None:
            self.enable("maybe")

        def malformed_configuration() -> None:
            with (self.hub / ".git" / "config").open("a", encoding="utf-8") as configuration:
                configuration.write("[not closed\n")

        # A value that is no boolean, then a configuration file git cannot parse, with the opt-in set in it.
        for name, breaks in (("not a boolean", not_a_boolean), ("malformed", malformed_configuration)):
            with self.subTest(name):
                self.enable("true")
                breaks()
                reading = ["config", "--local", "--type=bool", "--get", "coding-agent-skills.hubGuard"]
                said = subprocess.run(
                    ["git", "-C", str(self.hub), *reading],
                    env=self.environment,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    check=False,
                )
                self.assertNotIn(said.returncode, (0, 1))
                # git's own message comes first, as git prints it, and the note that names its exit status after it.
                note = (
                    f"hub guard skipped: the opt-in of {self.hub} could not be read: "
                    f"git config exited with {said.returncode}\n"
                )
                self.assertEqual((0, None), self.run_hook(note=said.stderr + note))

    def test_an_inherited_git_dir_or_git_config_cannot_switch_the_opt_in_off(self) -> None:
        other = self.other_repository()
        self.git(other, "config", "coding-agent-skills.hubGuard", "false")
        # Windows reads an environment name in any case, so git there takes git_dir as GIT_DIR.
        for name, value in (
            ("GIT_DIR", ".git"),
            ("GIT_COMMON_DIR", ".git"),
            ("GIT_CONFIG", ".git/config"),
            ("git_dir", ".git"),
            ("Git_Common_Dir", ".git"),
            ("git_config", ".git/config"),
            ("Git_Config", ".git/config"),
        ):
            with self.subTest(name=name):
                code, arguments = self.run_hook({name: str(other / value)})
                self.assertEqual((0, ["-B", f"{self.hub}/tools/hub_guard.py"]), (code, arguments))

    def test_inherited_command_line_configuration_cannot_switch_the_opt_in_off(self) -> None:
        # git config --get reads command-line configuration, which outranks the repository's own file.
        for variables in (
            {"GIT_CONFIG_PARAMETERS": "'coding-agent-skills.hubGuard=false'"},
            {
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "coding-agent-skills.hubGuard",
                "GIT_CONFIG_VALUE_0": "false",
            },
        ):
            with self.subTest(variables=variables):
                code, arguments = self.run_hook(variables)
                self.assertEqual((0, ["-B", f"{self.hub}/tools/hub_guard.py"]), (code, arguments))

    def test_an_inherited_trace_or_output_file_has_the_hook_s_own_git_write_nothing(self) -> None:
        # The hook's git config call would append a trace to a hub file the session's environment names before the
        # guard starts, whatever the command; Windows reads an environment name in any case.
        readme = self.hub / "README.md"
        before = readme.read_bytes()
        self.enable("true")
        for name in ("GIT_TRACE", "GIT_TRACE2_PERF", "GIT_TRACE2_EVENT", "GIT_REDIRECT_STDOUT", "GIT_REDIRECT_STDERR"):
            with self.subTest(name=name):
                code, arguments = self.run_hook({name: str(readme)})
                self.assertEqual((0, ["-B", f"{self.hub}/tools/hub_guard.py"]), (code, arguments))
                self.assertEqual(before, readme.read_bytes())
        # So would the trace2 targets the global configuration names, which only the variables outrank.
        targets = {"normalTarget": readme, "perfTarget": readme, "eventTarget": readme}
        configured = self.global_configuration(targets)
        code, arguments = self.run_hook({"GIT_CONFIG_GLOBAL": str(configured)})
        self.assertEqual((0, ["-B", f"{self.hub}/tools/hub_guard.py"]), (code, arguments))
        self.assertEqual(before, readme.read_bytes())
        # Real git: without the variables, the hook's own call would have written there.
        run_git(self.hub, {**self.environment, "GIT_CONFIG_GLOBAL": str(configured)}, "config", "--get", "x.y")
        self.assertNotEqual(before, readme.read_bytes())
        self.git(self.hub, "checkout", "--", "README.md")


class HookCommandUnderPowerShellTests(GuardTestCase):
    """The tracked hook command run under PowerShell, as Copilot CLI runs a hook's command on Windows.

    Copilot reads .claude/settings.json as a hook source in a trusted folder and hands its shell calls to this hook as
    `Bash`, PowerShell commands included. PowerShell must parse the command and end it at its own `exit 0`, so a
    Copilot call is never denied by a hook that errored, and never judged by the Bash reader.
    """

    resident_pwsh = False

    def run_hook(self, mode: str) -> tuple[subprocess.CompletedProcess[str], bool]:
        pwsh = platform_support.find_pwsh(self.environment["PATH"])
        if pwsh is None:
            raise AssertionError("pwsh was not found; it is required for repository validation.")
        settings = json.loads((REPOSITORY_ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
        [hook] = settings["hooks"]["PreToolUse"][0]["hooks"]
        shims = self.root / "shims"
        shims.mkdir(exist_ok=True)
        record = self.root / "started.txt"
        record.unlink(missing_ok=True)
        # Each program the command would start after its exit, under the name PowerShell would find it by.
        for program in ("python", "python3", "git", "env", "awk", "test", "command", "exec"):
            (shims / f"{program}.cmd").write_text(f'@echo {program}>>"%SHIM_RECORD%"\r\n', encoding="utf-8")
            (shims / program).write_text(f'#!/bin/sh\necho {program} >> "$SHIM_RECORD"\n', encoding="utf-8")
            (shims / program).chmod(0o755)  # pwsh runs a program off Windows only when it is executable
        environment = {
            **self.environment,
            "CLAUDE_PROJECT_DIR": str(self.hub),
            "COPILOT_PROJECT_DIR": str(self.hub),
            "SHIM_RECORD": str(record),
            "PATH": str(shims) + os.pathsep + self.environment["PATH"],
        }
        # The payload Copilot CLI hands a .claude/settings.json hook for its powershell tool.
        event = json.dumps(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "probe",
                "timestamp": "2026-10-22T00:00:00.000Z",
                "cwd": str(self.hub),
                "tool_name": "Bash",
                "tool_input": {"command": "git checkout -b probe-x"},
            }
        )
        if mode == "-File":
            script = self.root / "hook.ps1"
            script.write_text(hook["command"], encoding="utf-8")
            arguments = [pwsh, "-NoProfile", "-NonInteractive", "-File", str(script)]
        else:
            arguments = [pwsh, "-NoProfile", "-NonInteractive", "-Command", hook["command"]]
        completed = subprocess.run(
            arguments,
            cwd=self.hub,
            input=event,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=environment,
            check=False,
        )
        return completed, record.exists()

    def test_powershell_parses_the_command_and_ends_it_before_it_starts_anything(self) -> None:
        # Unset, opted in, and an opt-in git cannot read: in each PowerShell ends at the command's own `exit 0`.
        for value in (None, "true", "maybe"):
            for mode in ("-Command", "-File"):
                with self.subTest(value=value, mode=mode):
                    self.enable(value)
                    completed, started = self.run_hook(mode)
                    outcome = (completed.returncode, completed.stdout, completed.stderr, started)
                    self.assertEqual((0, "", "", False), outcome)


UNPLACED = "could not tell where `git {}` runs"
WRITES = "`git {}` is not a read-only form the hub allows"


def guard_section() -> str:
    """The "The guard" section of docs/parallel-sessions.md, its contract included."""
    document = (REPOSITORY_ROOT / "docs" / "parallel-sessions.md").read_text(encoding="utf-8")
    section = markdown_section(document, "## The guard")
    if section is None:
        raise ValueError("docs/parallel-sessions.md has no ## The guard section")
    return section


def contract_names(after: str, before: str) -> list[str]:
    """The code spans the guard's section names between two phrases, read with its lines joined."""
    text = " ".join(guard_section().split())
    start = text.index(after) + len(after)
    return [span.text for span in code_spans(text[start : text.index(before, start)])]


class RefusalStepTests(GuardTestCase):
    """A refusal ends with the step that works where the session is: from the hub, a worktree to work in; from a
    worktree, the step of what it refused, never the hub's sentence, which is false there."""

    REWRITE = (
        "Write the git call with literal words and run it again; the guard's contract in docs/parallel-sessions.md "
        "lists what it reads."
    )
    PLACE = "Write the directory into the command itself, as `git -C <dir>` or `cd <dir> &&`, and run it again."
    ELSEWHERE = HUB_ELSEWHERE_STEP
    IN_HUB = (
        "This checkout is the hub: it stays on main and is never edited, so parallel sessions cannot carry each "
        "other's changes (docs/parallel-sessions.md). Create a worktree with "
        "`python tools/worktrees.py new <kind> <name>`, enter it, and work there."
    )

    def shell(self, tool: str, command: str, cwd: Path) -> str | None:
        return self.bash(command, cwd) if tool == "Bash" else self.powershell(command, cwd)

    def test_an_unsettled_word_is_refused_with_the_literal_words_step_and_the_hub_sentence_only_in_the_hub(
        self,
    ) -> None:
        refused = (
            "`git diff` is given a word the text does not settle, which may be an option that writes a file or runs a "
            f"command, so it is refused while a hub is guarded. {self.REWRITE}"
        )
        for tool, command in (
            ("Bash", 'git diff --stat "$A" HEAD -- docs/upgrade-notes.md'),
            ("PowerShell", "git diff --stat $A HEAD -- docs/upgrade-notes.md"),
        ):
            with self.subTest(tool=tool):
                self.assertEqual("deny", self.shell(tool, command, self.tree))
                self.assertEqual(refused, self.reason)
                self.assertEqual("deny", self.shell(tool, command, self.hub))
                self.assertEqual(f"{refused} {self.IN_HUB}", self.reason)

    def test_an_unplaced_call_from_a_worktree_is_refused_with_the_directory_step_alone(self) -> None:
        refused = (
            "The guard could not tell where `git commit` runs; since it cannot place it while a hub is guarded, it "
            "allows it only in the hub's read-only forms: `git commit` is not a read-only form the hub allows; the "
            f"hub allows only the forms READ_ONLY_FORMS in tools/hub_guard.py declares. {self.PLACE}"
        )
        for tool, command in (
            ("Bash", 'cd "$X" && git commit -m x'),
            ("PowerShell", "Set-Location $X; git commit -m x"),
            # The -WorkingDirectory a pwsh start-up's text does not settle leaves its script unplaced too.
            ("Bash", "pwsh -wd \"$X\" -c 'git commit -m x'"),
            ("PowerShell", "pwsh -wd $X -c 'git commit -m x'"),
        ):
            with self.subTest(tool=tool, command=command):
                self.assertEqual("deny", self.shell(tool, command, self.tree))
                self.assertEqual(refused, self.reason)

    def test_a_call_that_acts_on_the_hub_from_a_worktree_says_the_hub_is_never_edited(self) -> None:
        refused = (
            "`git commit` is not a read-only form the hub allows; the hub allows only the forms READ_ONLY_FORMS in "
            "tools/hub_guard.py declares."
        )
        for tool in ("Bash", "PowerShell"):
            with self.subTest(tool=tool):
                self.assertEqual("deny", self.shell(tool, f"git -C '{self.hub}' commit -m x", self.tree))
                self.assertEqual(f"{refused} {self.ELSEWHERE}", self.reason)
                self.assertEqual("deny", self.shell(tool, "git commit -m x", self.hub))
                self.assertEqual(f"{refused} {self.IN_HUB}", self.reason)
        # A read-only form given a word the text does not settle is refused for that word, so its step is to write it.
        self.assertEqual("deny", self.bash(f'git -C "{self.hub}" status "$A"', self.tree))
        self.assertEqual(
            "`git status` is given a word the text does not settle, which may be any of its options. "
            f"{self.REWRITE} {self.ELSEWHERE}",
            self.reason,
        )

    def test_a_call_refused_for_its_own_words_that_acts_on_the_hub_says_the_hub_is_never_edited(self) -> None:
        # Refused for what its words make git do, a call that acts on the hub is still one the hub never takes: an
        # option that runs a command is sent to a worktree, not to a terminal, and an unsettled word to both steps.
        for tool in ("Bash", "PowerShell"):
            with self.subTest(tool=tool):
                self.assertEqual("deny", self.shell(tool, f"git -C '{self.hub}' rebase --exec true main", self.tree))
                self.assertEqual(
                    "`git rebase --exec` runs a command its words name, which may be git, so it is refused while a "
                    f"hub is guarded. {self.ELSEWHERE}",
                    self.reason,
                )
                self.assertEqual("deny", self.shell(tool, f"git -C '{self.tree}' rebase --exec true main", self.hub))
                self.assertEqual(
                    "`git rebase --exec` runs a command its words name, which may be git, so it is refused while a "
                    f"hub is guarded. Run it from a terminal. {self.IN_HUB}",
                    self.reason,
                )
        self.assertEqual("deny", self.bash(f'git -C "{self.hub}" log --output="$O"', self.tree))
        self.assertEqual(
            "`git log` is given a word the text does not settle, which may be an option that writes a file or runs a "
            f"command, so it is refused while a hub is guarded. {self.REWRITE} {self.ELSEWHERE}",
            self.reason,
        )
        # A path git writes that the text does not settle, given to a call that acts on the hub, ends the same way.
        self.assertEqual("deny", self.bash(f'git -C "{self.hub}" log --output "$O"', self.tree))
        self.assertEqual(
            "`git log` writes a file the text does not settle, which may lie in a hub. "
            f"{self.REWRITE} {self.ELSEWHERE}",
            self.reason,
        )

    def test_a_refusal_inside_an_alias_ends_with_the_step_for_where_the_session_is(self) -> None:
        # The alias's expansion is judged by a Judge of its own, which ends a refusal as the session's own does.
        self.git(self.hub, "config", "alias.save", "commit -m x")
        refused = (
            "`git save` is an alias for `commit -m x`: `git commit` is not a read-only form the hub allows; the hub "
            "allows only the forms READ_ONLY_FORMS in tools/hub_guard.py declares."
        )
        self.assertEqual("deny", self.bash(f'git -C "{self.hub}" save', self.tree))
        self.assertEqual(f"{refused} {self.ELSEWHERE}", self.reason)
        self.assertEqual("deny", self.bash("git save", self.hub))
        self.assertEqual(f"{refused} {self.IN_HUB}", self.reason)

    def test_a_write_into_the_hub_from_a_worktree_says_the_hub_is_never_edited(self) -> None:
        target = self.hub / "README.md"
        self.assertEqual("deny", self.bash(f'echo x > "{target}"', self.tree))
        self.assertEqual(
            f"The command redirects its output into {target}, a file of a guarded hub. {self.ELSEWHERE}", self.reason
        )
        self.assertEqual("deny", self.edit(target, cwd=self.tree))
        self.assertEqual(f"The Edit tool writes {target}, a file of a guarded hub. {self.ELSEWHERE}", self.reason)
        # From the hub, the refusal names what it refused before the hub's step, as a redirection's does.
        self.assertEqual("deny", self.bash(f'echo x > "{target}"', self.hub))
        self.assertEqual(
            f"The command redirects its output into {target}, a file of a guarded hub. {self.IN_HUB}", self.reason
        )
        for tool in ("Edit", "Write", "NotebookEdit"):
            with self.subTest(tool=tool):
                self.assertEqual("deny", self.edit(target, cwd=self.hub, tool=tool))
                self.assertEqual(
                    f"The {tool} tool writes {target}, a file of a guarded hub. {self.IN_HUB}", self.reason
                )

    def test_a_file_tool_edit_from_the_hub_into_a_checkout_git_cannot_read_keeps_its_repair(self) -> None:
        # The hub is healthy and the other checkout's configuration holds a line git refuses, so git answers with an
        # error for it. The refusal once dropped its target and its repair for the hub's step alone, which a worktree
        # does not lift.
        other = self.other_repository()
        config = other / ".git" / "config"
        config.write_text(config.read_text(encoding="utf-8") + "[broken\n", encoding="utf-8")
        status = run_git(other, self.environment, "status")
        self.assertEqual(128, status.returncode, status.stderr)
        target = other / "README.md"
        for tool in ("Edit", "Write", "NotebookEdit"):
            with self.subTest(tool=tool):
                self.assertEqual("deny", self.edit(target, cwd=self.hub, tool=tool))
                self.assertEqual(f"{self.unread_file_refusal(tool, target)} {self.IN_HUB}", self.reason)
                self.assertEqual("deny", self.edit(target, cwd=self.tree, tool=tool))
                self.assertEqual(self.unread_file_refusal(tool, target), self.reason)
        # The redirection's twin from the hub keeps its repair alike.
        self.assertEqual("deny", self.bash(f'echo x > "{target}"', self.hub))
        self.assertTrue(self.reason.startswith(f"The command redirects its output into {target}, in a checkout"))
        self.assertTrue(self.reason.endswith(f"then run the command again. {self.IN_HUB}"), self.reason)

    def test_a_write_into_a_checkout_git_answers_with_an_error_for_asks_for_its_repair(self) -> None:
        # A file in a checkout or git directory git answered with an error for may be a guarded hub's, so each write is
        # refused, and the refusal says so, rather than call it a hub's file, with the repair as its step.
        unread = self.root / "unread"
        unread.mkdir()
        target = unread / "file"
        protecting = hub_guard.protecting_hub
        failure = git_client.GitError("git could not read the checkout", returncode=128)

        def answered_with_an_error(path: Path) -> Path | None:
            if "unread" in path.parts:
                raise failure
            return protecting(path)

        may = (
            "in a checkout or git directory git answered with an error for, which may be a guarded hub's, so it is "
            "refused. Repair that checkout or git directory from a terminal, then run the command again."
        )
        held = "into a file in a checkout or git directory git answered with an error for, which may be a guarded hub's"
        other = self.root / "other"
        run_git(self.root, self.environment, "init", "-q", str(other)).check_returncode()
        config = other / ".git" / "config"
        config.write_text(
            config.read_text(encoding="utf-8") + f'[http]\n\tcookieFile = "{target.as_posix()}"\n\tsaveCookies = 1\n',
            encoding="utf-8",
        )
        with mock.patch.object(hub_guard, "protecting_hub", side_effect=answered_with_an_error):
            self.assertEqual("deny", self.bash(f'echo x > "{target}"', self.tree))
            self.assertEqual(f"The command redirects its output into {target}, {may}", self.reason)
            self.assertEqual("deny", self.bash(f'git log --output="{target}"', self.tree))
            self.assertEqual(f"`git log` writes {target}, {may}", self.reason)
            environment = {**self.environment, "GIT_TRACE": str(target)}
            self.assertEqual("deny", self.bash("ls", self.tree, environment))
            self.assertIn(f"{held}, so every command is refused while it does.", self.reason)
            self.assertEqual("deny", self.bash(f'git -C "{other}" ls-remote https://example.com/x', self.tree))
            self.assertIn(f"{held}, so the command is refused.", self.reason)

    def test_a_part_the_guard_does_not_settle_beside_a_call_on_the_hub_says_the_hub_is_never_edited(self) -> None:
        # A part of a git call the guard does not settle is refused whatever else the command holds; where one of its
        # calls acts on the hub, the refusal ends with the hub's step after the literal-words step.
        self.assertEqual("deny", self.bash(f'git -c core.pager=less -C "{self.hub}" log', self.tree))
        self.assertTrue(self.reason.startswith("The guard does not settle part of a git call"), self.reason)
        self.assertTrue(self.reason.endswith(f"{self.REWRITE} {self.ELSEWHERE}"), self.reason)
        self.assertEqual("deny", self.bash(f'git -c core.pager=less -C "{self.tree}" log', self.hub))
        self.assertTrue(self.reason.endswith(f"{self.REWRITE} {self.IN_HUB}"), self.reason)

    def test_a_guard_that_fails_from_a_worktree_asks_for_literal_words_alone(self) -> None:
        with mock.patch.object(hub_guard, "denied", side_effect=RuntimeError("the judge broke")):
            self.assertEqual("deny", self.bash("git commit -m x", self.tree))
        self.assertEqual(
            f"The guard failed reading this command (RuntimeError: the judge broke), so it is refused while a hub is "
            f"guarded. {self.REWRITE}",
            self.reason,
        )
        with mock.patch.object(hub_guard, "denied", side_effect=OSError("cannot read /hub/x\udcff")):
            self.assertEqual("deny", self.bash("git commit -m x", self.tree))
        self.assertEqual(
            "The guard refused this command for a reason that holds what JSON cannot carry. Run it from a terminal.",
            self.reason,
        )

    def test_a_session_directory_git_cannot_place_never_claims_to_be_the_hub(self) -> None:
        # Where git cannot tell whether the session is in a guarded hub, the refusal stands, and it ends with the
        # steps that hold wherever the session is rather than claim it is in the hub.
        failure = git_client.GitError("git could not read the checkout", returncode=128)
        with mock.patch.object(hub_guard, "guarded_hub_at", side_effect=failure):
            self.assertEqual("", hub_guard.closing_step(self.hub))
            self.assertEqual("deny", self.bash(f'git -C "{self.hub}" commit -m x', self.hub))
        self.assertNotIn("This checkout is the hub", self.reason)
        self.assertEqual("", hub_guard.closing_step(self.tree))
        self.assertEqual(self.IN_HUB, hub_guard.closing_step(self.hub))
        self.assertEqual(self.IN_HUB, hub_guard.closing_step(self.hub / ".git"))


class CommandGuardTests(GuardTestCase):
    def test_upstream_and_rename_options_of_branch_are_refused_in_the_hub_through_both_shells(self) -> None:
        # An upstream set in the hub is one a bare pull would follow, so none is set, origin/main included.
        for shell in (self.bash, self.powershell):
            for options in (
                "-uorigin/main",
                "-uorigin/MAIN",
                "-quorigin/mM-feature",
                "-u origin/main",
                "-u feat/demo",
                "--set-upstream-to=origin/main",
                "--set-upstream-to=feat/demo",
                "--set-upstream-t feat/demo",
                "--unset-upstream",
                "-t origin/main",
                "-fm main renamed",
                "-qM main renamed",
                "-uorigin/main -m renamed",
                "--mov main renamed",
                "-m renamed",
                "renamed",
                "-c main copy",
                "-f other main",
            ):
                with self.subTest(shell=shell.__name__, options=options):
                    self.assertEqual("deny", shell(f"git branch {options}", self.hub))
                    self.assertIn(WRITES.format("branch"), self.reason)
                    self.assertIsNone(shell(f"git branch {options}", self.tree))
        self.assertEqual("main\n", self.git(self.hub, "branch", "--show-current"))
        self.assertEqual("", self.git(self.hub, "status", "--porcelain"))

    def test_a_monitor_command_is_read_as_bash_in_the_hub(self) -> None:
        # Monitor runs its command in the shell the Bash tool uses, so a refused git call through it is refused too.
        def monitor(command: str, cwd: Path) -> str | None:
            event = {"tool_name": "Monitor", "tool_input": {"command": command, "timeout_ms": 60000}, "cwd": str(cwd)}
            return self.decision(event)

        self.assertEqual("deny", monitor("git switch feat/demo", self.hub))
        self.assertEqual("deny", monitor(f'cd "{self.hub}" && git commit -m "a message with spaces"', self.tree))
        self.assertIsNone(monitor("git status; git log --oneline -1", self.hub))
        self.assertIsNone(monitor("git switch -c other", self.tree))
        self.assertEqual("main\n", self.git(self.hub, "branch", "--show-current"))

    def test_commands_that_move_or_write_the_hub_are_denied(self) -> None:
        for command in (
            "git switch feat/demo",
            "git checkout -b other",
            "git checkout -- README.md",
            'git commit -m "a message with spaces"',
            "git add .",
            "git stash",
            "git stash pop",
            "git pull",
            "git merge feat/demo",
            "git reset --hard",
            "git restore README.md",
            "git rebase main",
            "git clean -fd",
            "git apply change.patch",
            "git update-ref refs/heads/main HEAD~1",
            "git symbolic-ref HEAD refs/heads/feat/demo",
            "git read-tree -u -m HEAD",
            "git update-index --add README.md",
            "git checkout-index -a -f",
            "git bisect start",
            "git sparse-checkout set docs",
            "git submodule update --init",
            "git submodule --quiet update",
            "git stage README.md",
            "git mergetool",
            "git merge-file ours base theirs",
            "git submodule add https://example.invalid/x.git vendor/x",
            "git submodule deinit vendor/x",
            "git submodule foreach git clean -fd",
            "git submodule set-url vendor/x https://example.invalid/y.git",
            "git branch -m renamed",
            "git branch -M feat/demo",
            "git branch -fm main renamed",
            "git branch --mov main renamed",
            "git branch --move=main renamed",
            "git difftool --dir-diff",
            "git merge-index git-merge-one-file -a",
            "git rerere",
            "git filter-branch --tree-filter true HEAD",
            "git fast-import --force",
            "git history reword HEAD --update-refs=head",
            "git replay --advance main origin/main..feat/demo",
            "git citool",
            "git gui",
            "git svn rebase",
            "echo ok && git commit -am message",
            "time -p git switch feat/demo",
            "time -- git switch feat/demo",
            "time -p -- git switch feat/demo",
            "git status; git switch feat/demo",
            "GIT_EDITOR=true git rebase --continue",
            "GIT_EDITOR=vim git rebase --continue",
            "git -c core.autocrlf=false commit -m x",
            "git --no-pager commit -m x 2>&1 | tail -1",
            "git commit -F - <<'EOF'\nIt's a message with an apostrophe\nEOF",
            f'cd "{self.tree}" && cd "{self.hub}" && git switch feat/demo',
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.hub))

    def test_read_only_and_hub_maintenance_commands_are_allowed(self) -> None:
        for command in (
            "git status",
            "git log --oneline -5",
            "git diff",
            "git fetch origin",
            "git fetch --prune origin",
            "git pull --ff-only origin main",
            "git pull -q --ff-only --no-rebase origin main",
            "git merge --ff-only origin/main",
            "git merge --quiet --ff-only origin/main",
            "git branch",
            "git branch --show-current",
            "git branch --merged main",
            "git branch -D feat/demo",
            "git branch -vv",
            "git branch --list 'feat/*'",
            "git switch main",
            "git checkout -q main",
            "git switch main 2>&1",
            "git stash list",
            "git apply --check change.patch",
            "git worktree add ../x -b fix/y main",
            "git worktree remove ../x",
            "git branch -d feat/demo",
            "echo git commit",
            "python -B tools/worktrees.py new fix thing",
            f'git -C "{self.tree}" commit -m x',
            f'cd "{self.tree}" && git commit -m x',
            "cd .claude/worktrees/feat-demo && git commit -m x",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.hub))
                self.assertEqual("", self.stderr)

    def test_the_hub_fast_forwards_only_to_origin_main(self) -> None:
        for command, target in (
            ("git merge --ff-only feat/demo", "feat/demo"),
            ("git merge --ff-only main", "main"),
            ("git merge --ff-only", "its upstream"),
            ("git merge --ff-only origin/main feat/demo", "origin/main feat/demo"),
            ("git pull --ff-only origin feat/demo", "origin feat/demo"),
            ("git pull --ff-only upstream main", "upstream main"),
            ("git pull --ff-only origin", "origin"),
            # A bare pull follows the upstream a setting names, which branch -u or a worktree may change.
            ("git pull --ff-only", "its upstream"),
            ("git pull -q --ff-only", "its upstream"),
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.hub))
                self.assertIn(f"only to origin/main, not to {target}.", self.reason)
        # Any option no row declares is refused, so the last value of --ff-only is the one given.
        for command in (
            "git merge --ff-only --autostash origin/main",
            "git merge --ff-only --no-ff origin/main",
            "git merge --ff-only --ff origin/main",
            "git merge --ff-on origin/main",
            "git pull --ff-only --rebase origin main",
            "git pull --ff-only -r origin main",
            "git pull --ff-only --ff origin main",
            "git pull --ff-only --set-upstream origin main",
            "git merge origin/main",
            "git pull origin main",
            "git merge --ff-only -- origin/main",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.hub))
                self.assertIn("is not a read-only form the hub allows", self.reason)
        self.assertIsNone(self.bash("git merge --ff-only feat/demo", self.tree))

    def test_aliases_are_judged_by_what_they_run(self) -> None:
        for name, expansion in (
            ("co", "checkout"),
            ("ff", "merge --ff-only"),
            ("up", "-c core.quotepath=false pull --ff-only"),
            ("sw", "!git switch"),
            ("chain", "co"),
            ("st", "status --short"),
            ("hop", f'!cd "{self.tree}" && git commit -m x'),
        ):
            self.git(self.hub, "config", f"alias.{name}", expansion)
        for command in (
            "git co feat/demo",
            "git CO feat/demo",
            "git ff feat/demo",
            "git up origin feat/demo",
            "git sw feat/demo",
            "git chain feat/demo",
            f'cd "{self.tree}" && git -C "{self.hub}" co feat/demo',
            "git -c alias.go=checkout go feat/demo",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.hub))
                self.assertIn("is an alias", self.reason)
        for command in (
            "git co main",
            "git ff origin/main",
            "git up origin main",
            "git sw main",
            "git chain -q main",
            "git st",
            "git hop",
            "git co feat/demo && git status",
            "git -c alias.go=status go",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.tree if "&&" in command else self.hub))
        self.assertEqual("deny", self.powershell("git co feat/demo", self.hub))

    def test_an_alias_that_cannot_be_read_is_refused(self) -> None:
        for name, expansion in (
            ("unbalanced", "checkout 'feat/demo"),
            ("loop", "loop"),
            ("unsettled", '!git -C "$TARGET_UNSET_HERE" commit -m x'),
            ("unread", "!eval x"),
        ):
            self.git(self.hub, "config", f"alias.{name}", expansion)
        for command, reason in (
            ("git unbalanced", "could not be read"),
            ("git loop", "could not be read"),
            ("git unsettled", UNPLACED.format("commit")),
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.hub))
                self.assertIn(reason, self.reason)
        # A shell alias is read as Bash, and a part of it the guard does not read is allowed, as in any command.
        self.assertIsNone(self.bash("git unread", self.hub))
        # A worktree shares the hub's aliases, and its session has the hub in view.
        self.assertEqual("deny", self.bash("git unbalanced", self.tree))
        self.assertIn("could not be read", self.reason)

    def test_worktree_sessions_may_commit_but_not_reach_into_the_hub(self) -> None:
        self.assertIsNone(self.bash("git commit -m x && git rebase main", self.tree))
        self.assertIsNone(self.bash(f'git --work-tree="{self.tree}" add .', self.tree))
        self.assertEqual("deny", self.bash(f'git -C "{self.hub}" switch feat/demo', self.tree))
        self.assertEqual("deny", self.bash(f'cd "{self.hub}" && git commit -m x', self.tree))
        self.assertEqual("deny", self.bash(f'git --work-tree="{self.hub}" add .', self.tree))
        self.assertEqual("deny", self.bash(f'GIT_WORK_TREE="{self.hub}" git checkout -- .', self.tree))
        # Started in the hub, git writes the hub's own index whichever work tree it is given.
        self.assertEqual("deny", self.bash(f'git -C "{self.hub}" --work-tree="{self.tree}" add .', self.tree))
        self.assertIn(WRITES.format("add"), self.reason)

    if platform_support.WINDOWS:

        def test_a_location_variable_named_in_any_case_cannot_reach_into_the_hub(self) -> None:
            # Git on Windows reads an environment name in any case, so git_work_tree is GIT_WORK_TREE to it.
            for name in ("git_work_tree", "Git_Work_Tree"):
                with self.subTest(name=name):
                    environment = {**self.environment, name: str(self.hub)}
                    self.assertEqual("deny", self.bash("git reset --hard", self.tree, environment))

    else:

        def test_a_location_variable_not_in_upper_case_is_not_one_git_reads(self) -> None:
            for name in ("git_work_tree", "Git_Work_Tree"):
                with self.subTest(name=name):
                    environment = {**self.environment, name: str(self.hub)}
                    self.assertIsNone(self.bash("git reset --hard", self.tree, environment))

    def test_a_guard_defect_or_a_command_outside_every_guarded_hub_is_allowed(self) -> None:
        outside = self.root / "not-a-repository"
        outside.mkdir()
        self.assertIsNone(self.bash("git commit -m x", outside))
        self.assertIsNone(self.bash('cd "$SOMEWHERE_UNSET" && git commit -m x', outside))
        self.assertIn(UNPLACED.format("commit"), self.stderr)
        self.assertIsNone(
            self.decision({"tool_name": "Read", "tool_input": {"file_path": str(self.hub / "README.md")}})
        )
        result = self.run_script([], cwd=self.root, stdin="{not json")
        self.assertEqual(0, result.returncode)
        self.assertEqual("", result.stdout)
        self.assertIn("hub guard skipped", result.stderr)

    def test_a_location_variable_is_judged_by_the_checkout_it_names(self) -> None:
        other = self.other_repository() / ".git"
        for command, cwd, expected in (
            # git uses the other repository's HEAD and index and writes the directory it starts in. An assignment
            # before git, or one env hands it, is a part of the git call the guard does not settle, refused while a
            # hub is in view; export is not read, so the reset is placed in the hub.
            (f'GIT_DIR="{other}" git reset --hard', self.hub, "deny"),
            (f'export GIT_DIR="{other}"; git reset --hard', self.hub, "deny"),
            (f'env GIT_DIR="{other}" git reset --hard', self.hub, "deny"),
            (f'env GIT_DIR="{other}" git reset --hard', self.tree, "deny"),
            (f'GIT_DIR="{other}" git reset --hard', self.tree, "deny"),
        ):
            with self.subTest(command=command, cwd=cwd):
                self.assertEqual(expected, self.bash(command, cwd))
        inherited = {**self.environment, "GIT_DIR": str(other)}
        self.assertEqual("deny", self.bash("git reset --hard", self.hub, inherited))
        self.assertEqual("deny", self.powershell("git reset --hard", self.hub, inherited))
        self.assertIsNone(self.bash("git reset --hard", self.tree, inherited))
        # GIT_COMMON_DIR moves only the refs and objects every worktree shares, so a worktree call given another is
        # refused for those, not for its checkout.
        common = {**self.environment, "GIT_COMMON_DIR": str(other)}
        self.assertEqual("deny", self.bash("git reset --hard", self.hub, common))
        self.assertEqual("deny", self.bash("git reset --hard", self.tree, common))
        self.assertIn("shares with its worktrees", self.reason)
        self.assertEqual("main\n", self.git(self.hub, "branch", "--show-current"))
        self.assertEqual("", self.git(self.hub, "status", "--porcelain"))

    def index_file(self, value: Path | str) -> dict[str, str]:
        return {**self.environment, "GIT_INDEX_FILE": str(value)}

    def test_an_index_file_a_guarded_hub_holds_refuses_every_git_call_unless_it_is_the_call_s_own(self) -> None:
        # A hook or an editor's terminal may hand the session the hub's GIT_INDEX_FILE. Every git call rewrites the
        # index it is given, even a form that only reads the hub: status refreshes it, and a fast-forward or
        # `worktree add -b`, whose `reset --hard` inherits the variable, writes a tree into it out of step with the
        # hub's HEAD. So none runs, wherever it starts.
        (self.tree / "new.txt").write_text("new\n", encoding="utf-8")
        for index in (self.hub / ".git" / "index", self.hub / ".git" / "other-index", self.hub / "README.md"):
            environment = self.index_file(index)
            for command in (
                "git add new.txt",
                "git reset",
                "git read-tree HEAD",
                "git update-index --refresh",
                "git checkout -- .",
                "git commit -m x",
                "git status",
                "git diff",
                "git log -1",
                "git merge --ff-only origin/main",
                "git pull --ff-only origin main",
                "git worktree add -b task/x ../x",
                "gh pr checkout 12",
            ):
                for shell in (self.bash, self.powershell):
                    with self.subTest(index=str(index), command=command, shell=shell.__name__):
                        self.assertEqual("deny", shell(command, self.tree, environment))
                        self.assertIn(f"GIT_INDEX_FILE={index}, an index the guarded hub", self.reason)
        # In the hub its read-only forms are refused too, given its own index as much as any other: `worktree add -b`
        # starts a `reset --hard`, and `worktree remove` a clean check, in another checkout, each inheriting the
        # variable, so the hub's index gets the new worktree's tree while the hub's HEAD stays where it was.
        for index in (self.hub / ".git" / "index", self.hub / ".git" / "other-index"):
            for command in (
                "git status",
                f'git worktree add -b task/x "{self.worktrees / "task-x"}" origin/main',
                f'git worktree remove "{self.tree}"',
            ):
                for shell in (self.bash, self.powershell):
                    with self.subTest(index=str(index), command=command, shell=shell.__name__, cwd="hub"):
                        self.assertEqual("deny", shell(command, self.hub, self.index_file(index)))
                        self.assertIn(f"GIT_INDEX_FILE={index}, an index the guarded hub", self.reason)
        self.assertEqual("", self.git(self.hub, "status", "--porcelain"))
        # One no guarded hub holds changes nothing, nor does the worktree's own, which lies in the hub's git directory.
        # git answers with forward slashes on Windows, so the answer is compared as a path, never as text.
        own = Path(self.git(self.tree, "rev-parse", "--path-format=absolute", "--git-path", "index").strip())
        self.assertTrue(own.is_relative_to(self.hub / ".git"), own)
        for index in (self.root / "elsewhere" / "index", own):
            environment = self.index_file(index)
            with self.subTest(index=str(index)):
                self.assertIsNone(self.bash("git add . && git commit -m x && git status", self.tree, environment))
                self.assertIsNone(self.powershell("git reset", self.tree, environment))
                # In the hub the call writes the hub's tree whichever index it stages into.
                self.assertEqual("deny", self.bash("git checkout -- .", self.hub, environment))
        # The worktree's own index is the call's own only where the guard can tell where it starts.
        self.assertEqual("deny", self.bash('cd "$SOMEWHERE_UNSET" && git add .', self.tree, self.index_file(own)))
        self.assertIn("an index the guarded hub", self.reason)

    def test_a_relative_index_file_is_refused_while_a_hub_is_guarded(self) -> None:
        # git reads a relative path from the directory each process it starts works in, so `worktree add`'s
        # `reset --hard` reads it from the new worktree, where this one reaches the hub's index.
        relative = os.path.relpath(self.hub / ".git" / "index", self.tree / "deep" / "er" / "nn")
        for value in (relative, "staged-index"):
            environment = self.index_file(value)
            for command in ("git worktree add -b task/x deep/er/nn", "git add .", "git log -1"):
                for shell in (self.bash, self.powershell):
                    with self.subTest(value=value, command=command, shell=shell.__name__):
                        self.assertEqual("deny", shell(command, self.tree, environment))
                        self.assertIn("a GIT_INDEX_FILE the guard cannot place", self.reason)
        # With no guarded hub in view it is allowed, with a note.
        outside = self.root / "outside"
        outside.mkdir()
        unshared = {name: value for name, value in self.environment.items() if name != "CLAUDE_PROJECT_DIR"}
        self.assertIsNone(self.bash("git add .", outside, {**unshared, "GIT_INDEX_FILE": "staged-index"}))
        self.assertIn("could not tell where the index of `git add` lies", self.stderr)

    def test_an_index_file_the_text_does_not_settle_is_refused_while_a_hub_is_guarded(self) -> None:
        # An assignment before git, or one env hands it, is a part of the git call the guard does not settle. A
        # variable a command sets for a later git call, by export or PowerShell's $env:, is not read, which the
        # contract states.
        for command in (
            'GIT_INDEX_FILE="$x" git add .',
            "GIT_INDEX_FILE=/x git add .",
            "env GIT_INDEX_FILE=/x git add .",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertIn(UNREAD, self.reason)
        for command in ("export GIT_INDEX_FILE=/x; git add .",):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.tree))
        for command in ("$env:GIT_INDEX_FILE = '/x'; git add .", "$env:GIT_INDEX_FILE = $x; git add ."):
            with self.subTest(command=command):
                self.assertIsNone(self.powershell(command, self.tree))
        # A call read with options the text does not show, as an alias's is where nothing settles them, may be given
        # any index.
        place = hub_guard.GitOptions.initial(self.tree, {}, opaque=True).place()
        self.assertTrue(place.index_named)
        self.assertIsNone(place.index)
        call = hub_guard.GitCall(hub_guard.Place(self.tree, self.tree, index_named=True), "add", ["."])
        notes: list[str] = []
        reason = hub_guard.Judge({self.hub}, self.environment, notes, math.inf).judge(call, 0)
        self.assertIn("a GIT_INDEX_FILE the guard cannot place", reason or "")
        self.assertIsNone(hub_guard.Judge(set(), self.environment, notes, math.inf).index_refusal(call))
        self.assertIn("could not tell where the index of `git add` lies", notes)

    def test_an_index_file_git_cannot_place_is_refused_while_a_hub_is_guarded(self) -> None:
        failure = git_client.GitError("git could not read it", returncode=128)
        environment = self.index_file(self.root / "elsewhere" / "index")
        with mock.patch.object(hub_guard, "protecting_hub", side_effect=failure):
            for shell in (self.bash, self.powershell):
                with self.subTest(shell=shell.__name__):
                    self.assertEqual("deny", shell("git add .", self.tree, environment))
                    self.assertIn("a GIT_INDEX_FILE the guard cannot place", self.reason)

    def test_own_paths_are_where_git_keeps_the_call_s_repository_and_fail_closed(self) -> None:
        # git answers with forward slashes on Windows, so each answer is compared as a path, never as text.
        asked = ["rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir", "--git-path", "objects"]
        git_dir, common_dir, objects = (Path(line) for line in self.git(self.tree, *asked).splitlines())
        outside = self.root / "outside"
        outside.mkdir()
        place = hub_guard.Place(self.tree, self.tree)
        own = hub_guard.own_paths(place)
        assert own is not None
        for found, expected in ((own.git_dir, git_dir), (own.common_dir, common_dir), (own.objects, objects)):
            self.assertTrue(same(found, expected), (found, expected))
        self.assertTrue(own.linked)
        hub_own = hub_guard.own_paths(hub_guard.Place(self.hub, self.hub))
        assert hub_own is not None
        self.assertFalse(hub_own.linked, "a hub's git directory is its common one")
        # A repository named with --git-dir or GIT_DIR is the one asked, wherever git starts.
        named = hub_guard.own_paths(hub_guard.Place(outside, outside, git_dir, True))
        assert named is not None
        self.assertTrue(same(named.git_dir, git_dir))
        # A start in no repository, one that is no folder, none at all, and a repository named but not settled have
        # no repository of their own.
        for start, repository, is_named in (
            (outside, None, False),
            (self.root / "missing", None, False),
            (None, None, False),
            (self.tree, None, True),
        ):
            with self.subTest(start=str(start), named=is_named):
                self.assertIsNone(hub_guard.own_paths(hub_guard.Place(start, start, repository, is_named)))
        # git's answer is read as the paths it names, however they are spelled: forward slashes, as git writes on
        # Windows, and a segment that names the folder it is in.
        spelled = "".join(f"{path.parent.as_posix()}/./{path.name}\n" for path in (git_dir, common_dir, objects))
        with mock.patch.object(worktrees.CLIENT, "output", return_value=spelled):
            answered = hub_guard.own_paths(place)
        assert answered is not None
        self.assertTrue(same(answered.git_dir, git_dir))
        # An answer of other than three lines is an error, never a match.
        with (
            mock.patch.object(worktrees.CLIENT, "output", return_value=f"{git_dir}\n{common_dir}\n"),
            self.assertRaisesRegex(git_client.GitError, "answered 2 lines for the repository of"),
        ):
            hub_guard.own_paths(place)

    def second_worktree(self) -> Path:
        """Another task worktree of the hub, beside self.tree."""
        second = self.worktrees / "feat-second"
        self.git(self.hub, "worktree", "add", "-q", "-b", "feat/second", str(second), "main")
        return second

    def test_any_file_in_the_call_s_own_worktree_git_directory_is_its_index_and_no_other_call_s(self) -> None:
        # A hook or an editor git starts mid-operation hands on the lock file git writes the new index into, or the
        # next-index lock of a commit given paths; each lies in the worktree's own git directory, which git writes for
        # the worktree's calls anyway.
        own = Path(self.git(self.tree, "rev-parse", "--path-format=absolute", "--git-dir").strip())
        self.assertTrue(own.is_relative_to(self.hub / ".git"), own)
        files = [own / "index", own / "index.lock", own / "next-index-4242.lock"]
        for index in files:
            environment = self.index_file(index)
            for command in ("git add .", "git status", "git commit -m x"):
                for shell in (self.bash, self.powershell):
                    with self.subTest(index=index.name, command=command, shell=shell.__name__):
                        self.assertIsNone(shell(command, self.tree, environment))
        # The same files are no other call's: not one the hub runs, not even one of its read-only forms, and not one
        # another worktree runs, though each lies in the hub's git directory.
        second = self.second_worktree()
        for index in files:
            environment = self.index_file(index)
            for cwd, command in (
                (self.hub, "git status"),
                (self.hub, "git log -1"),
                (self.hub, "git pull --ff-only origin main"),
                (second, "git status"),
                (second, "git add ."),
                (self.tree, f'git -C "{self.hub}" status'),
            ):
                for shell in (self.bash, self.powershell):
                    with self.subTest(index=index.name, cwd=cwd.name, command=command, shell=shell.__name__):
                        self.assertEqual("deny", shell(command, cwd, environment))
                        self.assertIn(f"GIT_INDEX_FILE={index}, an index the guarded hub", self.reason)

    def test_a_call_that_acts_on_the_hub_given_any_index_store_or_alternates_is_refused(self) -> None:
        # A fast-forward in the hub moves its HEAD and tree while the new tree goes into the index it is given, so the
        # hub's own index is left at the old commit; a store, alternates, a shallow or graft file, or replacements other
        # than its own leave its refs naming objects its own store lacks.
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        for name, value in (
            ("GIT_INDEX_FILE", elsewhere / "index"),
            ("GIT_OBJECT_DIRECTORY", elsewhere),
            ("GIT_COMMON_DIR", self.other_git_directory()),
            ("GIT_ALTERNATE_OBJECT_DIRECTORIES", elsewhere),
            ("GIT_SHALLOW_FILE", elsewhere / "shallow"),
            ("GIT_GRAFT_FILE", elsewhere / "grafts"),
            ("GIT_REPLACE_REF_BASE", "refs/elsewhere/"),
        ):
            environment = {**self.environment, name: str(value)}
            for cwd, command in (
                (self.hub, "git merge --ff-only origin/main"),
                (self.hub, "git pull --ff-only origin main"),
                (self.hub, "git status"),
                (self.tree, f'git -C "{self.hub}" log -1'),
                (self.tree, 'cd "$SOMEWHERE_UNSET" && git status'),
            ):
                for shell in (self.bash, self.powershell):
                    if shell is self.powershell and "SOMEWHERE" in command:
                        continue
                    with self.subTest(name=name, cwd=cwd.name, command=command, shell=shell.__name__):
                        self.assertEqual("deny", shell(command, cwd, environment))
                        self.assertIn(f"given {name} from the session's environment", self.reason)
                        self.assertIn(f"without {name}", self.reason)
            # A call in a worktree writes no hub's HEAD, index, or tree, and its index is its own to write.
            if name == "GIT_INDEX_FILE":
                with self.subTest(name=name, cwd="tree"):
                    self.assertIsNone(self.bash("git add . && git status", self.tree, environment))
        # The hub's own store and common directory are its own.
        own = hub_guard.own_paths(hub_guard.Place(self.hub, self.hub))
        assert own is not None
        for name, value in (("GIT_OBJECT_DIRECTORY", own.objects), ("GIT_COMMON_DIR", own.common_dir)):
            with self.subTest(name=name, own=True):
                self.assertIsNone(self.bash("git status", self.hub, {**self.environment, name: str(value)}))
        # Real git: the fast-forward leaves the hub's own index at the old commit, which status shows as staged.
        self.git(self.tree, "commit", "-q", "--allow-empty", "-m", "ahead")
        (self.tree / "added.txt").write_text("added\n", encoding="utf-8")
        self.git(self.tree, "add", "added.txt")
        self.git(self.tree, "commit", "-q", "-m", "added")
        branch = self.git(self.tree, "branch", "--show-current").strip()
        run = run_git(
            self.hub, {**self.environment, "GIT_INDEX_FILE": str(elsewhere / "index")}, "merge", "--ff-only", branch
        )
        self.assertEqual(0, run.returncode, run.stderr)
        self.assertIn("added.txt", self.git(self.hub, "status", "--porcelain"))

    def other_git_directory(self) -> Path:
        """The git directory of a throwaway repository outside the hub, made once."""
        other = self.root / "other repository"
        if not other.exists():
            self.other_repository()
        return other / ".git"

    def test_an_inherited_store_a_guarded_hub_holds_is_refused_unless_it_is_the_call_s_own(self) -> None:
        (self.tree / "new.txt").write_text("new\n", encoding="utf-8")
        docs = self.hub / "docs"
        docs.mkdir()
        second = self.second_worktree()
        second_git = Path(self.git(second, "rev-parse", "--path-format=absolute", "--git-dir").strip())
        for name, value in (
            ("GIT_OBJECT_DIRECTORY", docs),
            ("GIT_OBJECT_DIRECTORY", self.hub / ".git" / "objects" / "pack"),
            ("GIT_COMMON_DIR", second_git),
            ("GIT_COMMON_DIR", docs),
        ):
            environment = {**self.environment, name: str(value)}
            for command in ("git add new.txt", "git status", "gh pr checkout 12"):
                for shell in (self.bash, self.powershell):
                    with self.subTest(name=name, value=str(value), command=command, shell=shell.__name__):
                        self.assertEqual("deny", shell(command, self.tree, environment))
                        self.assertIn(f"{name}={value}, in the guarded hub", self.reason)
        # A worktree's own store is the hub's, which git writes for it anyway; one no hub holds is no hub's, though a
        # worktree call given one is refused for the refs it shares with its hub.
        own = hub_guard.own_paths(hub_guard.Place(self.tree, self.tree))
        assert own is not None
        for name, value in (("GIT_OBJECT_DIRECTORY", own.objects), ("GIT_COMMON_DIR", own.common_dir)):
            with self.subTest(name=name, value=str(value)):
                self.assertIsNone(self.bash("git add new.txt", self.tree, {**self.environment, name: str(value)}))
        for name, value in (
            ("GIT_OBJECT_DIRECTORY", self.root / "elsewhere"),
            ("GIT_COMMON_DIR", self.other_git_directory()),
        ):
            with self.subTest(name=name, value=str(value)):
                self.assertEqual(
                    "deny", self.bash("git add new.txt", self.tree, {**self.environment, name: str(value)})
                )
                self.assertIn("shares with its worktrees", self.reason)
        # From another repository the hub's own store is the hub's: a commit there writes its objects into it.
        other = self.other_git_directory().parent
        hub_store = {**self.environment, "GIT_COMMON_DIR": str(self.hub / ".git")}
        self.assertEqual("deny", self.bash("git add . && git commit -m x", other, hub_store))
        # A relative store is read from wherever git works, so the guard cannot place it.
        for name in ("GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR"):
            with self.subTest(name=name, relative=True):
                self.assertEqual("deny", self.bash("git status", self.tree, {**self.environment, name: "objects"}))
                self.assertIn("a store the guard cannot place", self.reason)
        # Real git: the variable sends a worktree's new objects into the folder it names.
        (self.tree / "stored.txt").write_text("stored\n", encoding="utf-8")
        run = run_git(self.tree, {**self.environment, "GIT_OBJECT_DIRECTORY": str(docs)}, "add", "stored.txt")
        self.assertEqual(0, run.returncode, run.stderr)
        self.assertTrue(any(path.is_dir() for path in docs.iterdir()), "git wrote no object into the named store")
        # And GIT_COMMON_DIR from another repository sends its commit's objects into the hub's store.
        (other / "file.txt").write_text("other\n", encoding="utf-8")
        for arguments in (["add", "file.txt"], ["commit", "-q", "-m", "other"]):
            run = run_git(other, hub_store, *arguments)
            self.assertEqual(0, run.returncode, run.stderr)
        commit = run_git(other, hub_store, "rev-parse", "HEAD").stdout.strip()
        self.assertEqual("commit\n", self.git(self.hub, "cat-file", "-t", commit))

    def test_a_trace_or_output_file_the_environment_names_in_a_hub_is_refused(self) -> None:
        readme = self.hub / "README.md"
        docs = self.hub / "docs"
        docs.mkdir()
        for name, value in (
            ("GIT_TRACE", readme),
            ("GIT_TRACE_PACKET", readme),
            ("GIT_TRACE2", readme),
            ("GIT_TRACE2_EVENT", self.hub / ".git" / "trace"),
            ("GIT_TRACE2_PERF", docs),
            ("GIT_REDIRECT_STDOUT", readme),
            ("GIT_REDIRECT_STDERR", readme),
        ):
            environment = {**self.environment, name: str(value)}
            # The variable reaches every git a command starts, a program's own and a gh subcommand's among them, which
            # the text does not show, so every command is refused, wherever it runs.
            for cwd, command in (
                (self.tree, "git status"),
                (self.tree, "gh pr checkout 12"),
                (self.root, "git init x"),
                (self.hub, "python tools/worktrees.py list"),
                (self.tree, "gh pr view"),
                (self.root, "ls"),
            ):
                for shell in (self.bash, self.powershell):
                    with self.subTest(name=name, cwd=cwd.name, command=command, shell=shell.__name__):
                        self.assertEqual("deny", shell(command, cwd, environment))
                        self.assertIn(
                            f"holds {name}={value}, and every git a command starts, a program's own included, writes "
                            "there, into a file of a guarded hub",
                            self.reason,
                        )
                        self.assertIn(f"without {name}", self.reason)
            # An edit runs no git.
            with self.subTest(name=name, tool="Edit"):
                self.assertIsNone(self.edit(self.tree / "notes.txt", self.tree, environment=environment))
        # A value that names no file, a relative trace, which git ignores, and a file no hub holds write no hub.
        for name, text in (
            ("GIT_TRACE", "1"),
            ("GIT_TRACE", "true"),
            ("GIT_TRACE", "relative.txt"),
            ("GIT_TRACE2_EVENT", "af_unix:/tmp/socket"),
            ("GIT_TRACE", str(self.root / "trace.txt")),
            ("GIT_TRACE", "/dev/null"),
            ("GIT_REDIRECT_STDOUT", "off"),
            ("GIT_REDIRECT_STDERR", "2>&1"),
            ("GIT_REDIRECT_STDOUT", str(self.root / "out.txt")),
        ):
            with self.subTest(name=name, text=text):
                self.assertIsNone(self.bash("git status", self.tree, {**self.environment, name: text}))
        # git for Windows opens a relative output file from where it starts, which the guard does not place.
        for command in ("git status", "ls"):
            with self.subTest(command=command, relative=True):
                environment = {**self.environment, "GIT_REDIRECT_STDOUT": "o"}
                self.assertEqual("deny", self.bash(command, self.tree, environment))
                self.assertIn("a file git writes that the guard cannot place", self.reason)
        self.assertEqual("", self.git(self.hub, "status", "--porcelain", "--untracked-files=no"))
        # Real git: a trace is appended to the absolute path the variable names, by a program's git too, and trace2
        # makes a file inside a directory it names.
        trace = self.root / "trace.txt"
        run_git(self.tree, {**self.environment, "GIT_TRACE": str(trace)}, "status")
        self.assertTrue(trace.stat().st_size > 0)
        program_trace = self.root / "program-trace.txt"
        listed = subprocess.run(
            [sys.executable, "-B", "-c", "import subprocess; subprocess.run(['git', 'status'], check=True)"],
            cwd=self.hub,
            env={**self.environment, "GIT_TRACE": str(program_trace)},
            capture_output=True,
            check=False,
        )
        self.assertEqual(0, listed.returncode, listed.stderr)
        self.assertTrue(program_trace.stat().st_size > 0, "the program's git wrote no trace")
        folder = self.root / "traces"
        folder.mkdir()
        run_git(self.tree, {**self.environment, "GIT_TRACE2_PERF": str(folder)}, "status")
        self.assertTrue(list(folder.iterdir()))

    def test_a_trace2_target_the_configuration_names_in_a_hub_is_refused_for_every_command(self) -> None:
        # trace2 reads its targets from the system and global configuration, which GIT_CONFIG_GLOBAL,
        # GIT_CONFIG_SYSTEM, HOME, and XDG_CONFIG_HOME choose, include.path followed, so every git a command starts
        # writes there; the variable of the same name outranks the setting.
        readme = self.hub / "README.md"
        docs = self.hub / "docs"
        docs.mkdir()
        home = self.root / "home"
        home.mkdir()
        xdg = self.root / "xdg"
        (xdg / "git").mkdir(parents=True)
        included = self.global_configuration({"perfTarget": docs}, name="included.gitconfig")
        unset = {name: value for name, value in self.environment.items() if name != "GIT_CONFIG_GLOBAL"}
        cases: list[tuple[str, dict[str, str], str, Path]] = []
        for key, target in (("eventTarget", readme), ("normalTarget", self.hub / ".git" / "trace")):
            configured = self.global_configuration({key: target}, name=f"{key}.gitconfig")
            cases.append((key, {**self.environment, "GIT_CONFIG_GLOBAL": str(configured)}, "global", target))
        system = self.global_configuration({"eventTarget": readme}, name="system.gitconfig")
        without_nosystem = {name: value for name, value in self.environment.items() if name != "GIT_CONFIG_NOSYSTEM"}
        cases.append(("system", {**without_nosystem, "GIT_CONFIG_SYSTEM": str(system)}, "system", readme))
        shutil.copy(self.global_configuration({"eventTarget": readme}, name="home.gitconfig"), home / ".gitconfig")
        cases.append(("home", {**unset, "HOME": str(home)}, "global", readme))
        shutil.copy(self.global_configuration({"eventTarget": readme}, name="xdg.gitconfig"), xdg / "git" / "config")
        cases.append(
            ("xdg", {**unset, "HOME": str(self.root / "no home"), "XDG_CONFIG_HOME": str(xdg)}, "global", readme)
        )
        including = self.root / "including.gitconfig"
        including.write_text(f'[include]\n\tpath = "{included.as_posix()}"\n', encoding="utf-8")
        cases.append(("include", {**self.environment, "GIT_CONFIG_GLOBAL": str(including)}, "global", docs))
        for label, environment, scope, target in cases:
            for cwd, command in (
                (self.tree, "git status"),
                (self.hub, "python tools/worktrees.py list"),
                (self.tree, "gh pr view"),
                (self.root, "ls"),
            ):
                for shell in (self.bash, self.powershell):
                    with self.subTest(case=label, cwd=cwd.name, command=command, shell=shell.__name__):
                        self.assertEqual("deny", shell(command, cwd, environment))
                        self.assertIn(f"The session's {scope} git configuration sets trace2.", self.reason)
                        self.assertIn(f"to {target.as_posix()}, and every git a command starts", self.reason)
                        self.assertIn("from an environment that sets GIT_TRACE2", self.reason)
        self.assertEqual("", self.git(self.hub, "status", "--porcelain", "--untracked-files=no"))
        # A variable that holds a value outranks the setting; a target no hub holds, a descriptor, a relative path,
        # which trace2 ignores, and a target in the repository's own configuration, which trace2 never reads, write no
        # hub.
        configured = self.global_configuration({"eventTarget": readme})
        for label, environment in (
            ("off", {**self.environment, "GIT_CONFIG_GLOBAL": str(configured), "GIT_TRACE2_EVENT": "0"}),
            ("elsewhere", {**self.environment, "GIT_CONFIG_GLOBAL": str(configured), "GIT_TRACE2_EVENT": "/dev/null"}),
        ):
            with self.subTest(case=label):
                self.assertIsNone(self.bash("ls", self.root, environment))
        # With every target's variable holding a value, no trace2 target is judged, though the configuration is still
        # asked for the other files it names for git to write.
        every_off = {
            **self.environment,
            "GIT_CONFIG_GLOBAL": str(configured),
            **dict.fromkeys(("GIT_TRACE2", "GIT_TRACE2_PERF", "GIT_TRACE2_EVENT"), "0"),
        }
        with mock.patch.object(worktrees.CLIENT, "quiet_output", wraps=worktrees.CLIENT.quiet_output) as asked:
            self.assertIsNone(self.bash("ls", self.tree, every_off))
        self.assertTrue([call for call in asked.call_args_list if "--get-regexp" in call.args[0]])
        for label, harmless_target in (
            ("outside", self.root / "trace.json"),
            ("descriptor", "2"),
            ("relative", "trace.json"),
            ("socket", "af_unix:/tmp/socket"),
        ):
            with self.subTest(case=label):
                harmless = self.global_configuration({"eventTarget": harmless_target}, name=f"{label}.gitconfig")
                self.assertIsNone(
                    self.bash("git status", self.tree, {**self.environment, "GIT_CONFIG_GLOBAL": str(harmless)})
                )
        self.git(self.tree, "config", "--local", "trace2.eventTarget", readme.as_posix())
        self.assertIsNone(self.bash("git status", self.tree))
        self.git(self.tree, "config", "--local", "--unset", "trace2.eventTarget")
        # Real git: a trace2 target the global configuration names, include.path followed, is written by any git, and
        # the variable set to 0 turns it off.
        trace = self.root / "configured-trace.json"
        written = self.global_configuration({"eventTarget": trace}, name="written.gitconfig")
        wrapper = self.root / "wrapper.gitconfig"
        wrapper.write_text(f'[include]\n\tpath = "{written.as_posix()}"\n', encoding="utf-8")
        run_git(self.tree, {**self.environment, "GIT_CONFIG_GLOBAL": str(wrapper), "GIT_TRACE2_EVENT": "0"}, "status")
        self.assertFalse(trace.exists())
        run_git(self.tree, {**self.environment, "GIT_CONFIG_GLOBAL": str(wrapper)}, "status")
        self.assertTrue(trace.stat().st_size > 0)

    def test_a_file_an_include_if_entry_names_is_read_for_trace2_targets_and_refused_as_written(self) -> None:
        # An includeIf.<condition>.path names a further configuration file as include.path does. The guard asks git
        # from inside a repository, where a gitdir condition matching every git directory holds, so a trace2 target
        # in the file is read; and the file is one git reads its configuration from, whether or not it exists yet.
        readme = self.hub / "README.md"
        conditional = self.root / "conditional.gitconfig"
        configured = self.global_configuration({})
        with configured.open("a", encoding="utf-8") as stream:
            stream.write(f'[includeIf "gitdir:**"]\n\tpath = "{conditional.as_posix()}"\n')
        environment = {**self.environment, "GIT_CONFIG_GLOBAL": str(configured)}
        for shell, command in (
            (self.bash, f'printf x > "{conditional}"'),
            (self.bash, f'git config --file "{conditional}" trace2.eventTarget "{readme}" && git status'),
            (self.powershell, f"'x' >> '{conditional}'"),
        ):
            with self.subTest(command=command, shell=shell.__name__):
                self.assertEqual("deny", shell(command, self.tree, environment))
                self.assertIn(f"{conditional}, a file git reads its system or global configuration from", self.reason)
        conditional.write_text(f"[trace2]\n\teventTarget = {readme.as_posix()}\n", encoding="utf-8")
        for shell in (self.bash, self.powershell):
            with self.subTest(shell=shell.__name__, target="included"):
                self.assertEqual("deny", shell("ls", self.tree, environment))
                self.assertIn("The session's global git configuration sets trace2.eventtarget to", self.reason)
                self.assertIn("every git a command starts", self.reason)

    def test_a_command_that_writes_a_file_git_reads_its_configuration_from_is_refused(self) -> None:
        # The guard reads the configuration's trace2 targets before the command runs, so a command that writes one
        # into the system or global configuration, or a file it includes, and then runs git would write the hub.
        readme = self.hub / "README.md"
        included = self.root / "included.gitconfig"
        configured = self.global_configuration({})
        with configured.open("a", encoding="utf-8") as stream:
            stream.write(f'[include]\n\tpath = "{included.as_posix()}"\n')
        environment = {**self.environment, "GIT_CONFIG_GLOBAL": str(configured)}
        trace2 = f"[trace2]\\n\\teventTarget = {readme.as_posix()}\\n"
        for target in (configured, included):
            for shell, command in (
                (self.bash, f'git config --file "{target}" trace2.eventTarget "{readme}" && git status'),
                (self.bash, f"printf '{trace2}' >> \"{target}\" && git status"),
                (self.bash, f"printf '{trace2}' >> \"{target}\" && python tools/worktrees.py list"),
                (self.powershell, f"git config --file '{target}' trace2.eventTarget '{readme}'; git status"),
                (self.powershell, f"'x' >> '{target}'; git status"),
            ):
                with self.subTest(target=target.name, command=command, shell=shell.__name__):
                    self.assertEqual("deny", shell(command, self.tree, environment))
                    self.assertIn("a file git reads its system or global configuration from", self.reason)
        # The files HOME and XDG_CONFIG_HOME choose count whether or not they exist.
        home = self.root / "home"
        home.mkdir()
        xdg = self.root / "xdg"
        unset = {name: value for name, value in self.environment.items() if name != "GIT_CONFIG_GLOBAL"}
        located = {**unset, "HOME": str(home), "XDG_CONFIG_HOME": str(xdg)}
        for target in (home / ".gitconfig", xdg / "git" / "config"):
            with self.subTest(target=str(target)):
                self.assertEqual("deny", self.bash(f'printf x > "{target}"', self.tree, located))
                self.assertIn("a file git reads its system or global configuration from", self.reason)
        # Any other file is judged as before, and with no hub in view nothing is asked.
        self.assertIsNone(self.bash(f'printf x > "{self.root / "notes.txt"}" && git status', self.tree, environment))
        outside = self.root / "outside"
        outside.mkdir()
        unshared = {name: value for name, value in environment.items() if name != "CLAUDE_PROJECT_DIR"}
        self.assertIsNone(self.bash(f'printf x >> "{configured}"', outside, unshared))
        # Where git cannot name the files, or one cannot be placed, every write is refused while a hub is guarded.
        failure = git_client.GitError("git could not read it", returncode=128)
        notes = f'printf x > "{self.root / "notes.txt"}"'
        with mock.patch.object(hub_guard, "configuration_files", side_effect=failure):
            self.assertEqual("deny", self.bash(notes, self.tree, environment))
            self.assertIn("could not tell which files git reads its system and global configuration from", self.reason)
        with mock.patch.object(hub_guard, "configuration_files", return_value=[None]):
            self.assertEqual("deny", self.bash(notes, self.tree, environment))
            self.assertIn("cannot place a file git reads its system or global configuration from", self.reason)
        self.assertEqual("", self.git(self.hub, "status", "--porcelain", "--untracked-files=no"))
        # Real git: a target written into an included file reaches the next git in the same command.
        included.write_text(f"[trace2]\n\teventTarget = {readme.as_posix()}\n", encoding="utf-8")
        before = readme.read_bytes()
        run_git(self.tree, environment, "status")
        self.assertNotEqual(before, readme.read_bytes())
        self.git(self.hub, "checkout", "--", "README.md")

    def test_included_files_are_read_as_git_reads_them(self) -> None:
        source = self.root / "configuration" / "global"
        home = self.root / "home"
        cases = (
            ("~/included", home / "included"),
            ("relative/included", source.parent / "relative" / "included"),
            (str(self.root / "absolute"), self.root / "absolute"),
        )
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(Path(os.path.realpath(expected)), hub_guard.included_file(value, source, home))
        self.assertIsNone(hub_guard.included_file("~/included", source, None))
        self.assertIsNone(hub_guard.included_file("relative", None, home))
        # git expands a ~user/ path and a %(prefix)/ path itself (interpolate_path), so the guard cannot place them.
        for value in ("~nobody/included", "%(prefix)/etc/included"):
            with self.subTest(value=value):
                self.assertIsNone(hub_guard.included_file(value, source, home))
        for value in ("~nobody/inc.gitconfig", "%(prefix)/etc/inc.gitconfig"):
            configured = self.global_configuration({}, name="interpolated.gitconfig")
            with configured.open("a", encoding="utf-8") as stream:
                stream.write(f'[include]\n\tpath = "{value}"\n')
            environment = {**self.environment, "GIT_CONFIG_GLOBAL": str(configured)}
            with self.subTest(value=value, written=True):
                notes = self.root / "notes.txt"
                self.assertEqual("deny", self.bash(f'printf x >> "{notes}" && git status', self.tree, environment))
                reasons = ["cannot place a file git reads its system or global configuration from"]
                if platform_support.WINDOWS and value.startswith("~"):
                    # git for Windows cannot expand a ~user/ path and refuses the whole configuration, so the guard
                    # refuses a command whose lookups git answers with an error.
                    reasons.append("The guard failed reading this command")
                self.assertTrue(any(reason in self.reason for reason in reasons), self.reason)

    def test_a_relative_location_of_the_configuration_is_a_trace2_target_the_guard_cannot_place(self) -> None:
        # git reads a relative GIT_CONFIG_GLOBAL, GIT_CONFIG_SYSTEM, HOME, or XDG_CONFIG_HOME from wherever each git
        # starts, never from where the guard asks, so a trace2 target the file there names cannot be placed.
        readme = self.hub / "README.md"
        (self.tree / "rel.gitconfig").write_text(f"[trace2]\n\teventTarget = {readme.as_posix()}\n", encoding="utf-8")
        for name in hub_guard.CONFIGURATION_LOCATIONS:
            environment = {**self.environment, name: "rel.gitconfig"}
            for shell in (self.bash, self.powershell):
                with self.subTest(name=name, shell=shell.__name__):
                    self.assertEqual("deny", shell("git status", self.tree, environment))
                    self.assertIn(f"holds {name}=rel.gitconfig, a relative path each git reads", self.reason)
                    self.assertIn(f"without {name}", self.reason)
        # With no hub in view it is noted.
        outside = self.root / "outside"
        outside.mkdir()
        unshared = {key: value for key, value in self.environment.items() if key != "CLAUDE_PROJECT_DIR"}
        self.assertIsNone(self.bash("ls", outside, {**unshared, "GIT_CONFIG_GLOBAL": "rel.gitconfig"}))
        self.assertIn("could not tell where GIT_CONFIG_GLOBAL has git write", self.stderr)
        # Real git: the relative file in the worktree is the one a git started there reads, and its target is written.
        before = readme.read_bytes()
        subprocess.run(
            ["git", "status"],
            cwd=self.tree,
            env={**self.environment, "GIT_CONFIG_GLOBAL": "rel.gitconfig"},
            capture_output=True,
            check=True,
        )
        self.assertNotEqual(before, readme.read_bytes())
        self.git(self.hub, "checkout", "--", "README.md")

    def test_an_assignment_before_git_to_a_name_git_reads_for_a_file_or_a_program_is_refused(self) -> None:
        # XDG_CONFIG_HOME chooses the global configuration git reads, a trace2 target in it among them.
        xdg = self.root / "xdg"
        for name in (*hub_guard.GIT_READ_NAMES, "GIT_CONFIG_GLOBAL", "GIT_DIR"):
            with self.subTest(name=name):
                self.assertEqual("deny", self.bash(f'{name}="{xdg}" git status', self.tree))
                self.assertIn(f"an assignment before git, {name}", self.reason)
        # Before any other program the guard does not read the assignment, as it does not read the program.
        for command in (
            f'XDG_CONFIG_HOME="{xdg}" gh pr view',
            f'XDG_CONFIG_HOME="{xdg}" python tools/worktrees.py list',
            f'LD_PRELOAD="{xdg}" ls',
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.tree))
        # A name git does not read, or reads only for its messages, stays allowed before git, and so do the names and
        # values GIT_PREFIXES allows.
        for command in (
            "LC_ALL=C git status",
            "NAME=x git status",
            "GIT_PAGER=cat git log -1",
            "GIT_EDITOR=true git status",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.tree))
        self.assertEqual("deny", self.bash("GIT_PAGER=less git log -1", self.tree))

    def test_a_configuration_the_guard_cannot_read_for_trace2_targets_is_refused_while_a_hub_is_guarded(self) -> None:
        failure = git_client.GitError("git could not read it", returncode=128)
        outside = self.root / "outside"
        outside.mkdir()
        unshared = {name: value for name, value in self.environment.items() if name != "CLAUDE_PROJECT_DIR"}
        with mock.patch.object(hub_guard, "configured_written_targets", side_effect=failure):
            for shell in (self.bash, self.powershell):
                with self.subTest(shell=shell.__name__):
                    self.assertEqual("deny", shell("ls", self.tree))
                    self.assertIn("could not read the files the git configuration names for git to write", self.reason)
            self.assertIsNone(self.bash("ls", outside, unshared))
            self.assertIn("could not read the files the git configuration names for git to write", self.stderr)
        # A configured target the guard cannot place is refused the same way.
        placed = hub_guard.placed_file

        def unplaced_trace(value: str) -> Path | None:
            return None if value.endswith("trace.json") else placed(value)

        with mock.patch.object(hub_guard, "placed_file", side_effect=unplaced_trace):
            configured = self.global_configuration({"eventTarget": self.root / "trace.json"})
            environment = {**self.environment, "GIT_CONFIG_GLOBAL": str(configured)}
            self.assertEqual("deny", self.bash("ls", self.tree, environment))
            self.assertIn("a file git writes that the guard cannot place", self.reason)
            self.assertIsNone(self.bash("ls", outside, {**unshared, "GIT_CONFIG_GLOBAL": str(configured)}))
            self.assertIn("could not tell where trace2.eventtarget has git write", self.stderr)

    def test_a_worktree_call_given_another_store_or_view_of_objects_is_refused(self) -> None:
        # A linked worktree writes the refs its hub's store holds, its branch among them, so a commit or fetch there
        # given another store, alternates, a shallow or graft file, or replacements moves the hub's refs to objects
        # the hub's store lacks, or a gc prunes objects they need.
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        foreign = (
            ("GIT_OBJECT_DIRECTORY", str(elsewhere)),
            ("GIT_COMMON_DIR", str(self.other_git_directory())),
            ("GIT_ALTERNATE_OBJECT_DIRECTORIES", str(elsewhere)),
            ("GIT_ALTERNATE_OBJECT_DIRECTORIES", ""),
            ("GIT_SHALLOW_FILE", str(elsewhere / "shallow")),
            ("GIT_SHALLOW_FILE", ""),
            ("GIT_GRAFT_FILE", str(elsewhere / "grafts")),
            ("GIT_REPLACE_REF_BASE", "refs/elsewhere/"),
        )
        second = self.second_worktree()
        for name, value in foreign:
            environment = {**self.environment, name: value}
            for cwd, command in (
                (self.tree, "git commit --allow-empty -m x"),
                (self.tree, "git fetch origin"),
                (second, "git gc --prune=now"),
                (self.root, f'git -C "{self.tree}" status'),
                (self.tree, "gh pr checkout 12"),
            ):
                for shell in (self.bash, self.powershell):
                    with self.subTest(name=name, value=value, command=command, shell=shell.__name__):
                        self.assertEqual("deny", shell(command, cwd, environment))
                        self.assertIn(f"the refs the guarded hub {self.hub} shares with its worktrees", self.reason)
                        self.assertIn(f"given {name} from the session's environment", self.reason)
                        self.assertIn(f"without {name}", self.reason)
            # Another repository shares no hub's store.
            with self.subTest(name=name, value=value, cwd="other"):
                other = self.other_git_directory().parent
                if name != "GIT_COMMON_DIR":
                    self.assertIsNone(self.bash("git commit --allow-empty -m x", other, environment))
        # A worktree's own store, given as such, is its own.
        own = hub_guard.own_paths(hub_guard.Place(self.tree, self.tree))
        assert own is not None
        self.assertIsNone(
            self.bash(
                "git commit --allow-empty -m x",
                self.tree,
                {**self.environment, "GIT_OBJECT_DIRECTORY": str(own.objects)},
            )
        )
        # Real git: a commit in the worktree with another store, reading the hub's through alternates, moves the
        # branch the hub's store holds to a commit that store lacks.
        branch = self.git(self.tree, "branch", "--show-current").strip()
        store = {
            **self.environment,
            "GIT_OBJECT_DIRECTORY": str(elsewhere),
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(own.objects),
        }
        run = run_git(
            self.tree,
            store,
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "elsewhere",
        )
        self.assertEqual(0, run.returncode, run.stderr)
        moved = self.git(self.hub, "rev-parse", f"refs/heads/{branch}").strip()
        missing = run_git(self.hub, self.environment, "cat-file", "-e", moved)
        self.assertNotEqual(0, missing.returncode, "the hub's store holds the commit")

    def test_the_store_a_call_shares_is_unsettled_where_its_place_is_and_no_hub_s_outside_every_repository(
        self,
    ) -> None:
        plain = self.root / "plain"
        plain.mkdir()
        cases = (
            (hub_guard.Place(None, None), (None, True)),
            (hub_guard.Place(self.tree, self.tree, repository_named=True, repository=None), (None, True)),
            (hub_guard.Place(plain, plain), (None, False)),
            (hub_guard.Place(self.tree, self.tree), (self.hub, False)),
        )
        for place, expected in cases:
            with self.subTest(place=place):
                hub, unknown = hub_guard.shared_store_hub(place)
                self.assertEqual(expected, (None if hub is None else Path(hub), unknown))
        shallow = {"GIT_SHALLOW_FILE": str(self.root / "shallow")}
        unshared = {name: value for name, value in self.environment.items() if name != "CLAUDE_PROJECT_DIR"}
        # A place the text does not settle may share a guarded hub's store: refused while one is in view, and passed
        # over with none.
        for command in ('cd "$SOMEWHERE_UNSET" && git status', 'cd "$SOMEWHERE_UNSET" && git -C "$PWD" status'):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree, {**unshared, **shallow}))
                self.assertIn("a place the guard cannot settle", self.reason)
                self.assertIsNone(self.bash(command, plain, {**unshared, **shallow}))
        # A directory outside every repository shares no store, with a hub in view or not.
        for shell, command in ((self.bash, f'git -C "{plain}" status'), (self.powershell, f"git -C '{plain}' status")):
            with self.subTest(command=command, shell=shell.__name__):
                self.assertIsNone(shell(command, self.tree, {**unshared, **shallow}))
        self.assertIsNone(self.bash("git status", plain, {**unshared, **shallow}))

    def test_a_worktree_call_whose_store_the_guard_cannot_place_is_refused_while_a_hub_is_guarded(self) -> None:
        failure = git_client.GitError("git could not read it", returncode=128)
        other = self.other_git_directory().parent
        unshared = {name: value for name, value in self.environment.items() if name != "CLAUDE_PROJECT_DIR"}
        alternates = {**unshared, "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(self.root)}
        with mock.patch.object(hub_guard, "own_paths", side_effect=failure):
            # From the worktree a guarded hub is in view; from another repository alone none is, which is noted.
            for shell in (self.bash, self.powershell):
                with self.subTest(shell=shell.__name__):
                    self.assertEqual("deny", shell(f'git -C "{other}" status', self.tree, alternates))
                    self.assertIn("refs a guarded hub may share, from a place the guard cannot settle", self.reason)
            self.assertIsNone(self.bash("git status", other, alternates))

    def test_the_guard_s_own_git_calls_write_no_trace_the_environment_names(self) -> None:
        # The guard runs git to find the hubs in view, and to read the configuration's trace2 targets, so an inherited
        # trace in a hub file, or one the configuration names, would be written by the guard itself, whatever the
        # command.
        readme = self.hub / "README.md"
        before = readme.read_bytes()
        configured = self.global_configuration({"eventTarget": readme, "perfTarget": readme, "normalTarget": readme})
        for environment in (
            {**self.environment, "GIT_TRACE": str(readme), "GIT_TRACE2_PERF": str(readme)},
            {**self.environment, "GIT_CONFIG_GLOBAL": str(configured)},
        ):
            with self.subTest(environment=sorted(set(environment) - set(self.environment))):
                self.assertEqual("deny", self.bash("ls", self.tree, environment))
                self.assertEqual("deny", self.edit(readme, self.tree, environment=environment))
                self.assertIsNone(self.edit(self.tree / "notes.txt", self.tree, environment=environment))
                self.assertEqual(before, readme.read_bytes())

    def test_an_inherited_path_the_guard_cannot_place_is_noted_with_no_hub_in_view(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        self.git(outside, "init", "-q")
        unshared = {name: value for name, value in self.environment.items() if name != "CLAUDE_PROJECT_DIR"}
        for name, value, said in (
            ("GIT_OBJECT_DIRECTORY", "objects", "could not tell where GIT_OBJECT_DIRECTORY has `git add` write"),
            ("GIT_REDIRECT_STDOUT", "out.txt", "could not tell where GIT_REDIRECT_STDOUT has git write"),
        ):
            with self.subTest(name=name):
                self.assertIsNone(self.bash("git add .", outside, {**unshared, name: value}))
                self.assertIn(said, self.stderr)

    def test_an_absolute_store_git_cannot_place_is_refused_while_a_hub_is_guarded_and_noted_otherwise(self) -> None:
        # git answering with an error, for the call's own store or for the hub that may hold the named one, says
        # nothing about where the store lies, so it may be a guarded hub's.
        failure = git_client.GitError("git could not read it", returncode=128)
        outside = self.root / "outside"
        outside.mkdir()
        self.git(outside, "init", "-q")
        unshared = {name: value for name, value in self.environment.items() if name != "CLAUDE_PROJECT_DIR"}
        for name in ("GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR"):
            store = str(self.root / "elsewhere")
            for failing in ("own_paths", "protecting_hub"):
                with mock.patch.object(hub_guard, failing, side_effect=failure):
                    for shell in (self.bash, self.powershell):
                        with self.subTest(name=name, failing=failing, shell=shell.__name__):
                            self.assertEqual("deny", shell("git add .", self.tree, {**self.environment, name: store}))
                            self.assertIn("a store the guard cannot place", self.reason)
                    with self.subTest(name=name, failing=failing, hub=None):
                        self.assertIsNone(self.bash("git add .", outside, {**unshared, name: store}))
                        self.assertIn(f"could not tell where {name} has `git add` write", self.stderr)

    if not platform_support.WINDOWS:
        # Windows makes a symbolic link only with a privilege a test cannot count on.

        def test_an_inherited_index_file_reached_through_a_symbolic_link_is_judged_by_its_target(self) -> None:
            linked_file = self.root / "linked-index"
            linked_file.symlink_to(self.hub / ".git" / "index")
            linked_folder = self.root / "linked-git"
            linked_folder.symlink_to(self.hub / ".git", target_is_directory=True)
            for index in (linked_file, linked_folder / "index"):
                with self.subTest(index=str(index)):
                    self.assertEqual("deny", self.bash("git add .", self.tree, self.index_file(index)))
            elsewhere = self.root / "elsewhere"
            elsewhere.mkdir()
            (self.root / "linked-elsewhere").symlink_to(elsewhere / "index")
            self.assertIsNone(self.bash("git add .", self.tree, self.index_file(self.root / "linked-elsewhere")))

    def test_gh_checking_a_branch_out_is_placed_by_the_inherited_variables(self) -> None:
        # gh runs git in its own directory with the environment it was given.
        self.assertIsNone(self.bash("gh pr checkout 12", self.tree))
        for name, value in (("GIT_INDEX_FILE", self.hub / ".git" / "index"), ("GIT_DIR", self.hub / ".git")):
            with self.subTest(name=name):
                environment = {**self.environment, name: str(value)}
                self.assertEqual("deny", self.bash("gh pr checkout 12", self.tree, environment))

    def test_an_inherited_location_variable_cannot_hide_the_hub_from_the_file_guard(self) -> None:
        other = self.other_repository() / ".git"
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR"):
            with self.subTest(name=name):
                event = {"tool_name": "Edit", "tool_input": {"file_path": str(self.hub / "README.md")}}
                self.assertEqual("deny", self.decision(event, {**self.environment, name: str(other)}))

    def test_a_git_call_in_or_beside_an_expansion_form_the_reader_reads_is_refused_in_the_hub(self) -> None:
        # Bash 5.3 runs a single-quoted substitution in an indexed array's subscript, and one after a quoted `}` in a
        # double-quoted `${ }`; and a form bash_syntax refuses to the readers of what a text runs leaves the git call
        # beside it read, as does an arithmetic reading Bash does not take.
        for command in (
            "echo \"${a['$(git commit -m x)']#x}\"",
            "echo \"${a['$(git commit -m x)']@Q}\"",
            "echo \"${!a['$(git commit -m x)']}\"",
            "echo ${a['$(git commit -m x)']}",
            "echo ${#a['$(git commit -m x)']}",
            "a['$(git commit -m x)']=1",
            "b[${x:-'$(git commit -m x)'}]=1",
            "cat <<E\n${a['$(git commit -m x)']#x}\nE",
            "echo $(( ${a['$(git commit -m x)']#x} ))",
            "x=; echo \"${x:-'}'\"'$(git commit -m x)'\"}\"",
            "git commit -m x; echo ${ :; }",
            "git commit -m x; echo ${| :; }",
            "git commit -m x; echo \"${x:-$'\\x24'}\"",
            "git commit -m x; echo $(( $'\\x24' ))",
            "git commit -m x; echo ${x:$$'\\a'}",
            "((printf %s $'\\x24'); git commit -m x)",
            'echo $(( ")" )); git commit -m x',
            '(( x = "${y:-"))"}" )); git commit -m x',
            "a[$'\\x24(git commit -m x)']=1",
            "declare a[$'\\x24(git commit -m x)']=1",
            "a=([$'\\x24(git commit -m x)']=1)",
            "echo ${x:-<(git commit -m x)}",
            "echo ${x/<(git commit -m x)/y}",
            "(( ${x/'}'\\} ))\ngit commit -m x",
            "echo ${x:'${ git commit -m x; }'}",
            "echo \"${x:-'${ git commit -m x; }'}\"",
            "echo ${a['${ git commit -m x; }']}",
            "(( ${x:-'${ git commit -m x; }'} ))",
            "echo $(( '${ git commit -m x; }' ))",
            "a['${ git commit -m x; }']=1",
            "echo $((echo ${x:'${ git commit -m x; }'}) )",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.hub))
            # From the worktree, the same git call aimed at the hub.
            aimed = command.replace("git commit", f"git -C '{self.hub.as_posix()}' commit")
            with self.subTest(command=aimed):
                self.assertEqual("deny", self.bash(aimed, self.tree))


class WriteGuardTests(GuardTestCase):
    """A file a program or a cmdlet writes at a path its words name, a link a command makes, and a file the
    environment or the configuration names for an https call or git's file-system monitor to write, judged as a
    redirection's target is."""

    def outside(self) -> tuple[Path, dict[str, str]]:
        """A directory outside every hub, and the environment of a session there, with no guarded hub in view."""
        outside = self.root / "outside"
        outside.mkdir(exist_ok=True)
        return outside, {name: value for name, value in self.environment.items() if name != "CLAUDE_PROJECT_DIR"}

    def configuration_file(self, text: str, name: str) -> Path:
        """A global git configuration that includes the fixture's own and adds text, in a folder of its own."""
        folder = self.root / "configuration"
        folder.mkdir(exist_ok=True)
        config = folder / name
        fixture = Path(self.environment["GIT_CONFIG_GLOBAL"]).as_posix()
        config.write_text(f'[include]\n\tpath = "{fixture}"\n{text}', encoding="utf-8")
        return config

    def test_a_redirection_or_a_file_tool_that_writes_a_configuration_file_is_refused(self) -> None:
        # A setting written into a file git reads its system or global configuration from reaches every git a later
        # command starts, though the guard judged the configuration before the command ran.
        configured = self.configuration_file("", "global.gitconfig")
        environment = {**self.environment, "GIT_CONFIG_GLOBAL": str(configured)}
        held = "a file git reads its system or global configuration from"
        for shell, command in (
            (self.bash, f'printf x >> "{configured}"'),
            (self.bash, f'echo x > "{configured}" && git status'),
            (self.powershell, f"'x' >> '{configured}'"),
        ):
            with self.subTest(command=command, shell=shell.__name__):
                self.assertEqual("deny", shell(command, self.tree, environment))
                self.assertIn(f"redirects its output into {configured}, {held}", self.reason)
        # A program that writes it by its own words is one the guard does not read.
        for shell, command in (
            (self.bash, f'cp notes.txt "{configured}"'),
            (self.powershell, f"Set-Content '{configured}' x"),
        ):
            with self.subTest(command=command, shell=shell.__name__):
                self.assertIsNone(shell(command, self.tree, environment))
        for tool in sorted(hub_guard.FILE_TOOLS):
            with self.subTest(tool=tool):
                self.assertEqual("deny", self.edit(configured, self.tree, tool, environment))
                self.assertIn(f"The {tool} tool writes {configured}, {held}", self.reason)
        # Another file is allowed, and with no guarded hub in view the configuration is not asked.
        self.assertIsNone(self.edit(self.root / "notes.txt", self.tree, environment=environment))
        outside, unshared = self.outside()
        unshared["GIT_CONFIG_GLOBAL"] = str(configured)
        with mock.patch.object(hub_guard, "configuration_files", side_effect=AssertionError("asked")):
            self.assertIsNone(self.edit(configured, outside, environment=unshared))

    if not platform_support.WINDOWS:
        # Windows makes a symbolic link only with a privilege a test cannot count on.

        def test_a_pattern_through_a_link_to_a_folder_holding_the_hub_is_refused(self) -> None:
            # The folder before the wildcard is a link whose target holds the hub, so a match may lie in it.
            link = self.root / "link to the hub's parent"
            link.symlink_to(self.hub.parent, target_is_directory=True)
            command = f'echo x > "{link.as_posix()}"/Re*/README.md'
            self.assertEqual("deny", self.bash(command, self.tree))
            self.assertIn(f"which holds the guarded hub {self.hub}", self.reason)

        def test_a_write_through_a_link_that_exists_is_judged_by_what_the_link_names(self) -> None:
            readme = self.hub / "README.md"
            linked_file = self.root / "linked-readme"
            linked_file.symlink_to(readme)
            linked_folder = self.root / "linked-hub"
            linked_folder.symlink_to(self.hub, target_is_directory=True)
            for command, written in (
                (f'printf x >> "{linked_file}"', linked_file),
                (f'printf x >> "{linked_folder / "README.md"}"', linked_folder / "README.md"),
            ):
                with self.subTest(command=command):
                    self.assertEqual("deny", self.bash(command, self.tree))
                    self.assertIn(f" {written}, a file of a guarded hub.", self.reason)
            for path in (linked_file, linked_folder / "README.md"):
                with self.subTest(edit=str(path)):
                    self.assertEqual("deny", self.edit(path, self.tree))
            elsewhere = self.root / "linked-elsewhere"
            elsewhere.symlink_to(self.root / "notes.txt")
            self.assertIsNone(self.bash(f'printf x >> "{elsewhere}"', self.tree))
            self.assertIsNone(self.edit(elsewhere, self.tree))
            self.assertEqual("hub\n", readme.read_text(encoding="utf-8"))

    def test_a_tls_key_log_the_environment_names_in_a_hub_is_refused_for_every_command(self) -> None:
        # libcurl, which git's https transport runs, writes the keys of each TLS session to the file SSLKEYLOGFILE
        # names, so every https git call writes there, a program's and gh's own among them.
        for value in (self.hub / "new-file", self.hub / "README.md"):
            environment = {**self.environment, "SSLKEYLOGFILE": str(value)}
            for cwd, command in ((self.tree, "git fetch origin"), (self.tree, "gh pr view"), (self.root, "ls")):
                for shell in (self.bash, self.powershell):
                    with self.subTest(value=value.name, command=command, shell=shell.__name__):
                        self.assertEqual("deny", shell(command, cwd, environment))
                        self.assertIn(
                            f"holds SSLKEYLOGFILE={value}, and every https call a command makes, a git call's or "
                            "another program's, writes there, into a file of a guarded hub",
                            self.reason,
                        )
                        self.assertIn("without SSLKEYLOGFILE", self.reason)
        # A relative path is opened from where each program starts, which the guard does not place.
        self.assertEqual("deny", self.bash("ls", self.tree, {**self.environment, "SSLKEYLOGFILE": "keys.log"}))
        self.assertIn("a relative path each program opens from where it starts", self.reason)
        for text in ("", str(self.root / "keys.log"), "/dev/null"):
            with self.subTest(text=text):
                self.assertIsNone(self.bash("ls", self.tree, {**self.environment, "SSLKEYLOGFILE": text}))
        outside, unshared = self.outside()
        self.assertIsNone(self.bash("ls", outside, {**unshared, "SSLKEYLOGFILE": "keys.log"}))
        self.assertIn("could not tell where SSLKEYLOGFILE has git write", self.stderr)

    def test_a_cookie_jar_or_socket_folder_the_configuration_names_in_a_hub_is_refused_for_every_command(self) -> None:
        # git writes the cookie jar http.cookieFile names back after each https call while http.saveCookies is on, for
        # any URL, and git's file-system monitor makes its socket in the folder fsmonitor.socketDir names.
        readme = (self.hub / "README.md").as_posix()
        docs = (self.hub / "docs").as_posix()
        cases = [
            ("cookie", f'[http]\n\tcookieFile = "{readme}"\n\tsaveCookies = true\n', "http.cookiefile", readme),
            (
                "url",
                f'[http "https://example.com"]\n\tcookieFile = "{readme}"\n\tsaveCookies\n',
                "http.https://example.com.cookiefile",
                readme,
            ),
            (
                "mixed",
                f'[http]\n\tcookieFile = "{readme}"\n[http "https://example.com"]\n\tsaveCookies = yes\n',
                "http.cookiefile",
                readme,
            ),
            ("socket", f'[fsmonitor]\n\tsocketDir = "{docs}"\n', "fsmonitor.socketdir", docs),
        ]
        for label, text, setting, value in cases:
            configured = self.configuration_file(text, f"{label}.gitconfig")
            environment = {**self.environment, "GIT_CONFIG_GLOBAL": str(configured)}
            for cwd, command in ((self.tree, "git status"), (self.tree, "gh pr view"), (self.root, "ls")):
                for shell in (self.bash, self.powershell):
                    with self.subTest(case=label, command=command, shell=shell.__name__):
                        self.assertEqual("deny", shell(command, cwd, environment))
                        self.assertIn(f"The session's global git configuration sets {setting} to {value}", self.reason)
                        self.assertIn(", into a file of a guarded hub, so every command is refused", self.reason)
                        self.assertIn(f"remove {setting} from it from a terminal", self.reason)
        # A leading ~/ is read from the home.
        configured = self.configuration_file('[http]\n\tcookieFile = "~/README.md"\n\tsaveCookies = 1\n', "home.gc")
        environment = {**self.environment, "GIT_CONFIG_GLOBAL": str(configured), "HOME": str(self.hub)}
        self.assertEqual("deny", self.bash("ls", self.root, environment))
        self.assertIn("sets http.cookiefile to ~/README.md", self.reason)
        # A cookie jar git does not write back, or one no hub holds, is allowed; a relative one is refused while a hub
        # is guarded, and noted with none in view.
        for label, text in (
            ("unsaved", f'[http]\n\tcookieFile = "{readme}"\n'),
            ("off", f'[http]\n\tcookieFile = "{readme}"\n\tsaveCookies = false\n'),
            ("elsewhere", f'[http]\n\tcookieFile = "{(self.root / "jar").as_posix()}"\n\tsaveCookies = true\n'),
        ):
            configured = self.configuration_file(text, f"{label}.gitconfig")
            with self.subTest(case=label):
                self.assertIsNone(
                    self.bash("ls", self.root, {**self.environment, "GIT_CONFIG_GLOBAL": str(configured)})
                )
        configured = self.configuration_file("[http]\n\tcookieFile = jar\n\tsaveCookies = true\n", "relative.gitconfig")
        self.assertEqual("deny", self.bash("ls", self.tree, {**self.environment, "GIT_CONFIG_GLOBAL": str(configured)}))
        self.assertIn("a path git reads from where each git starts, or expands for itself", self.reason)
        outside, unshared = self.outside()
        self.assertIsNone(self.bash("ls", outside, {**unshared, "GIT_CONFIG_GLOBAL": str(configured)}))
        self.assertIn("could not tell where http.cookiefile has git write", self.stderr)
        # Real git: the listing the guard asks for names each such setting by the name the guard reads.
        configured = self.configuration_file(cases[1][1] + cases[3][1], "listed.gitconfig")
        listed = run_git(
            self.tree,
            {**self.environment, "GIT_CONFIG_GLOBAL": str(configured)},
            "config",
            "--includes",
            "--null",
            "--get-regexp",
            hub_guard.CONFIGURED_WRITES,
        )
        names = {entry.partition("\n")[0] for entry in listed.stdout.split("\0") if entry}
        self.assertEqual(
            {"http.https://example.com.cookiefile", "http.https://example.com.savecookies", "fsmonitor.socketdir"},
            names,
        )

    def test_the_governance_session_s_own_commands_run_from_the_hub(self) -> None:
        tools = self.hub / "tools"
        tools.mkdir()
        (tools / "project_release_sync.py").write_text("print(1)\n", encoding="utf-8")
        self.git(self.hub, "add", "tools/project_release_sync.py")
        self.git(self.hub, "commit", "-q", "-m", "a script")
        deployed = self.root / "home" / ".claude" / "skills" / "review-prs" / "scripts" / "review_pipeline.py"
        notes = self.root / "notes.md"
        for command in (
            f'python3 "{deployed}" prepare --host claude-code --pull owner/repo#12',
            f"python3 -c \"print(open('{notes}').read())\"",
            f'sed -n 1,5p "{notes}"',
            f'printf "x\\n" >> "{notes}"',
            "gh pr merge 12 --auto --squash",
            "gh pr view 12 --json state,mergeStateStatus -q .state",
            "gh pr checks 12",
            "gh pr diff 12 --name-only",
            "gh api repos/owner/repo/pulls/12/comments --paginate",
            "gh api graphql -f query='{ viewer { login } }'",
            f'gh issue create --title x --label bug --milestone v0.15.0 --body-file "{self.root / "issue.md"}"',
            f'python3 "{deployed}" prepare --host claude-code --pull owner/repo#12',
            f'python3 "{deployed}" status --pull owner/repo#12',
            f'python3 -B "{deployed}" finish --pull owner/repo#12 --report "{self.root / "report.md"}"',
            "git pull --ff-only origin main",
            f'git worktree remove "{self.tree}"',
            ".venv/bin/python -B tools/project_release_sync.py",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.hub))

    def test_a_program_the_guard_does_not_read_is_allowed_from_the_hub_whatever_its_words(self) -> None:
        # Any program other than git is run by its own words, which the guard does not read: a word a variable
        # holds, a hub file a tool rewrites, and a word that names a hub folder are all allowed, from the hub and from
        # a worktree alike. The hub-state check, not the guard, reports what such a program changed.
        for command in (
            'python3 -B "$P" check',
            "python tools/skill_reference.py --write",
            "python -B tools/runtime_prompts.py --write --role deployer",
            "cp notes.txt README.md",
            "sed -i s/hub/x/ README.md",
            "bash -c 'ls -la'",
            "env PYTHONUTF8=1 python x.py",
            "$GIT checkout main",
            "eval 'git checkout main'",
        ):
            for cwd in (self.hub, self.tree):
                with self.subTest(command=command, cwd=cwd.name):
                    self.assertIsNone(self.bash(command, cwd))
        for command in (
            'python3 -B "$env:P" check',
            "python tools/skill_reference.py --write",
            "Copy-Item x README.md",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.powershell(command, self.hub))
        self.assertEqual("hub\n", (self.hub / "README.md").read_text(encoding="utf-8"), "nothing ran")

    def test_a_cookie_jar_a_repository_s_own_configuration_names_in_a_hub_refuses_a_git_call_there(self) -> None:
        readme = (self.hub / "README.md").as_posix()
        other = self.root / "other"
        run_git(self.root, self.environment, "init", "-q", str(other)).check_returncode()
        config = other / ".git" / "config"
        original = config.read_text(encoding="utf-8")
        for label, text, setting in (
            ("cookie", f'[http]\n\tcookieFile = "{readme}"\n\tsaveCookies = true\n', "http.cookiefile"),
            ("socket", f'[fsmonitor]\n\tsocketDir = "{(self.hub / "docs").as_posix()}"\n', "fsmonitor.socketdir"),
        ):
            config.write_text(original + text, encoding="utf-8")
            for shell, command in (
                (self.bash, f'git -C "{other}" ls-remote https://example.com/x'),
                (self.bash, f'cd "{other}" && git fetch'),
                (self.powershell, f"git -C '{other}' ls-remote https://example.com/x"),
            ):
                with self.subTest(case=label, command=command):
                    self.assertEqual("deny", shell(command, self.tree))
                    self.assertIn(
                        f"The local git configuration a git call in {other} reads sets {setting} to", self.reason
                    )
                    self.assertIn(", into a file of a guarded hub, so the command is refused.", self.reason)
            # A command with no git call there reads none of it.
            self.assertIsNone(self.bash("git status", self.tree))
            self.assertIsNone(self.bash(f'ls "{other}"', self.tree))
        config.write_text(original, encoding="utf-8")
        self.assertIsNone(self.bash(f'git -C "{other}" status', self.tree))

    def test_a_cookie_jar_a_conditional_include_sets_only_for_another_checkout_is_refused_there(self) -> None:
        readme = (self.hub / "README.md").as_posix()
        other = self.root / "other"
        run_git(self.root, self.environment, "init", "-q", str(other)).check_returncode()
        jar = self.root / "configuration" / "jar.gitconfig"
        jar.parent.mkdir(exist_ok=True)
        jar.write_text(f'[http]\n\tcookieFile = "{readme}"\n\tsaveCookies = true\n', encoding="utf-8")
        configured = self.configuration_file(
            f'[includeIf "gitdir:{other.as_posix()}/"]\n\tpath = "{jar.as_posix()}"\n', "elsewhere.gitconfig"
        )
        environment = {**self.environment, "GIT_CONFIG_GLOBAL": str(configured)}
        self.assertEqual("deny", self.bash(f'git -C "{other}" fetch', self.tree, environment))
        self.assertIn(f"The global git configuration a git call in {other} reads sets http.cookiefile to", self.reason)
        self.assertIsNone(self.bash("git status", self.tree, environment))

    def test_a_command_that_writes_a_repository_s_configuration_and_runs_git_outside_the_hubs_is_refused(
        self,
    ) -> None:
        readme = (self.hub / "README.md").as_posix()
        other = self.root / "other"
        cookie = f"[http]\\n\\tcookieFile = {readme}\\n\\tsaveCookies = true\\n"
        written = "which may be a repository's own git configuration, and runs git outside every guarded hub"
        for shell, command in (
            (
                self.bash,
                f'git init -q "{other}" && printf "{cookie}" >> "{other}/.git/config" && '
                f'git -C "{other}" ls-remote https://example.com/x',
            ),
            (self.bash, f'printf x > "{other}/.GIT/Config" && git -C "{other}" fetch'),
            (self.bash, f'printf x > "{other}/config" && git --git-dir="{other}" fetch'),
            (
                self.bash,
                f'git -C "{other}" config --file "{other}/.git/config" http.cookieFile x && git -C "{other}" fetch',
            ),
            (self.powershell, f"'x' > '{other}/.git/config'; git -C '{other}' fetch"),
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", shell(command, self.tree))
                self.assertIn(written, self.reason)
        # A configuration written in a command of its own is read by the next command's judgement; a config file the
        # session's own checkout reads lies in the hub, which is refused as any hub file is.
        run_git(self.root, self.environment, "init", "-q", str(other)).check_returncode()
        for command in (
            f'git -C "{other}" config --file "{other}/.git/config" http.cookieFile x',
            f'printf x > "{self.root}/config" && git status',
            f'git init -q "{self.root}/fresh" && git -C "{self.root}/fresh" status',
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.tree))

    def test_a_git_call_whose_folder_leaves_the_hub_by_dot_dot_runs_outside_every_hub(self) -> None:
        # Every platform: `<hub>/../other` names other, beside the hub, so a configuration written there and read by
        # a git call in it is refused as one outside every hub, while the same call in the hub itself is not.
        other = self.root / "other"
        run_git(self.root, self.environment, "init", "-q", str(other)).check_returncode()
        written = "which may be a repository's own git configuration, and runs git outside every guarded hub"
        command = f'printf x > "{other}/.git/config" && git -C "{self.hub}/../other" log -1'
        self.assertEqual("deny", self.bash(command, self.tree))
        self.assertIn(written, self.reason)
        self.assertIsNone(self.bash(f'printf x > "{other}/.git/config" && git -C "{self.hub}" log -1', self.tree))

    @unittest.skipUnless(
        sys.platform == "win32", "Windows alone opens a folder spelled with a trailing dot as the folder"
    )
    def test_a_git_call_in_the_hub_spelled_with_a_trailing_dot_runs_outside_every_hub_on_windows(self) -> None:
        # Windows: `<hub>.` opens the hub, but the guard compares the place as written, where the hub's part and
        # `<hub>.` differ, so the call is judged outside every hub and the configuration it writes is refused.
        other = self.root / "other"
        run_git(self.root, self.environment, "init", "-q", str(other)).check_returncode()
        written = "which may be a repository's own git configuration, and runs git outside every guarded hub"
        command = f'printf x > "{other}/.git/config" && git -C "{self.hub}." log -1'
        self.assertEqual("deny", self.bash(command, self.tree))
        self.assertIn(written, self.reason)

    def test_a_command_that_writes_a_file_an_include_of_a_git_call_s_configuration_names_is_refused(self) -> None:
        other = self.root / "other"
        run_git(self.root, self.environment, "init", "-q", str(other)).check_returncode()
        included = self.root / "includes" / "included.gitconfig"
        included.parent.mkdir()
        included.write_text("", encoding="utf-8")
        relative = other / ".git" / "relative.gitconfig"
        relative.write_text("", encoding="utf-8")
        with (other / ".git" / "config").open("a", encoding="utf-8") as config:
            config.write(f'[include]\n\tpath = "{included.as_posix()}"\n\tpath = relative.gitconfig\n')
        for shell, command, written in (
            (self.bash, f'printf x > "{included}" && git -C "{other}" fetch', included),
            (self.bash, f'printf x > "{relative}" && git -C "{other}" fetch', relative),
            (self.powershell, f"'x' > '{included}'; git -C '{other}' fetch", included),
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", shell(command, self.tree))
                self.assertIn(
                    f"The command writes {os.path.realpath(written)}, a file the git configuration", self.reason
                )
                self.assertIn(f"`git fetch` reads in {other} includes", self.reason)
        self.assertIsNone(self.bash(f'printf x > "{self.root}/elsewhere.txt" && git -C "{other}" fetch', self.tree))

    def test_a_write_to_another_spelling_of_an_include_s_folder_not_yet_made_is_refused(self) -> None:
        # Every platform: no directory holds the include's folder yet, so none can say whether the written spelling is
        # its own. APFS and NTFS take the two for one folder, so the guard takes each spelling may_lie_in folds to the
        # include's for it and refuses; on a case-sensitive file system, which keeps them apart, the refusal is the
        # cautious answer.
        other = self.root / "other"
        run_git(self.root, self.environment, "init", "-q", str(other)).check_returncode()
        for folder, written in (("incÉ", "incé"), ("café", "café")):
            with self.subTest(folder=folder, written=written):
                included = self.root / folder / "inc.gitconfig"
                (other / ".git" / "config").write_text(
                    f'[include]\n\tpath = "{included.as_posix()}"\n', encoding="utf-8"
                )
                target = self.root / written / "inc.gitconfig"
                command = f'mkdir -p "{target.parent}" && printf x > "{target}" && git -C "{other}" fetch'
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertIn(f"`git fetch` reads in {other} includes", self.reason)

    def test_a_write_to_another_spelling_of_the_folder_holding_the_global_configuration_is_refused(self) -> None:
        # Every platform: the home is not made yet, so no directory can say whether the folder written is the one
        # holding the global configuration; the guard takes each spelling may_lie_in folds to it for it.
        located = {
            **{name: value for name, value in self.environment.items() if name != "GIT_CONFIG_GLOBAL"},
            "HOME": str(self.root / "hÖme"),
            "XDG_CONFIG_HOME": str(self.root / "xdg"),
        }
        self.assertEqual("deny", self.bash(f'git init -q "{self.root / "höme"}"', self.tree, located))
        self.assertIn("which holds a file git reads its system or global configuration from", self.reason)

    def test_a_write_to_a_spelling_that_case_folds_to_the_global_configuration_s_is_refused(self) -> None:
        # Every platform: the long s with a combining acute (U+017F U+0301) case-folds to s and the acute, which
        # composes to the s with an acute (U+015B) the home is spelled with; case folding once left the two apart, one
        # composed and one not, so the write reached the global configuration unrefused. A name that folds to no part
        # of the home's stays allowed.
        long_s, acute = "\N{LATIN SMALL LETTER LONG S}", "\N{COMBINING ACUTE ACCENT}"
        s_acute = "\N{LATIN SMALL LETTER S WITH ACUTE}"
        located = {
            **{name: value for name, value in self.environment.items() if name != "GIT_CONFIG_GLOBAL"},
            "HOME": str(self.root / s_acute),
            "XDG_CONFIG_HOME": str(self.root / "xdg"),
        }
        written = self.root / f"{long_s}{acute}" / ".gitconfig"
        self.assertEqual("deny", self.bash(f'printf x > "{written}"', self.tree, located))
        self.assertIn("a file git reads its system or global configuration from", self.reason)
        self.assertIsNone(self.bash(f'printf x > "{self.root / f"t{acute}" / ".gitconfig"}"', self.tree, located))

    def test_a_git_call_s_configuration_git_cannot_read_is_refused_while_a_hub_is_guarded(self) -> None:
        other = self.root / "other"
        run_git(self.root, self.environment, "init", "-q", str(other)).check_returncode()
        failure = git_client.GitError("bad config line 1", returncode=128)
        with mock.patch.object(hub_guard, "repository_configuration", side_effect=failure):
            self.assertEqual("deny", self.bash(f'git -C "{other}" fetch', self.tree))
            self.assertIn(f"The guard could not read the git configuration `git fetch` reads in {other}", self.reason)
            outside, unshared = self.outside()
            self.assertIsNone(self.bash(f'git -C "{other}" fetch', outside, unshared))
            self.assertIn("could not read the git configuration `git fetch` reads", self.stderr)

    def test_a_place_whose_configuration_lookup_git_cannot_answer_is_refused_while_a_hub_is_guarded(self) -> None:
        failure = git_client.GitError("git could not read the place", returncode=128)
        with mock.patch.object(hub_guard, "alias_lookups", side_effect=failure):
            self.assertEqual("deny", self.bash("git status", self.tree))
            self.assertIn(
                "The guard could not read where `git status` runs (git could not read the place)", self.reason
            )
            outside, unshared = self.outside()
            self.assertIsNone(self.bash("git status", outside, unshared))
            self.assertIn("could not read where `git status` runs", self.stderr)

    def test_an_include_the_guard_cannot_place_refuses_a_command_that_writes_a_file(self) -> None:
        unplaced = hub_guard.RepositoryConfiguration([], [None])
        with mock.patch.object(hub_guard, "repository_configuration", return_value=unplaced):
            self.assertEqual("deny", self.bash("printf x > out.txt && git status", self.tree))
            self.assertIn("includes a file the guard cannot place, which the command may write", self.reason)
            # A command that writes nothing reads the same configuration harmlessly.
            self.assertIsNone(self.bash("git status", self.tree))

    def test_a_file_tool_edit_is_refused_while_the_configuration_files_cannot_be_named_or_placed(self) -> None:
        failure = git_client.GitError("git could not read it", returncode=128)
        notes = self.root / "notes.txt"
        for label, patched, part in (
            ("unread", {"side_effect": failure}, "could not tell which files git reads its system and global"),
            ("unplaced", {"return_value": [None]}, "cannot place a file git reads its system or global configuration"),
        ):
            with mock.patch.object(hub_guard, "configuration_files", **patched):
                for tool in sorted(hub_guard.FILE_TOOLS):
                    with self.subTest(case=label, tool=tool):
                        self.assertEqual("deny", self.edit(notes, self.tree, tool))
                        self.assertIn(f"The {tool} tool writes {notes}, and the guard", self.reason)
                        self.assertIn(part, self.reason)

    def test_a_tls_key_log_assigned_before_git_is_refused_and_before_another_program_is_not_read(self) -> None:
        # An assignment before git hands the variable to every https call it makes, as the inherited one does.
        log = self.hub / "keys.log"
        self.assertEqual("deny", self.bash(f'SSLKEYLOGFILE="{log}" git fetch origin', self.tree))
        self.assertIn("an assignment before git, SSLKEYLOGFILE", self.reason)
        for command in (f'SSLKEYLOGFILE="{log}" gh pr view', f'SSLKEYLOGFILE="{log}" ls'):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.tree))

    def test_a_cookie_jar_set_on_the_command_line_the_session_inherits_is_refused(self) -> None:
        readme = (self.hub / "README.md").as_posix()
        for label, carried in (
            (
                "count",
                {
                    "GIT_CONFIG_COUNT": "2",
                    "GIT_CONFIG_KEY_0": "http.cookieFile",
                    "GIT_CONFIG_VALUE_0": readme,
                    "GIT_CONFIG_KEY_1": "http.saveCookies",
                    "GIT_CONFIG_VALUE_1": "true",
                },
            ),
            ("parameters", {"GIT_CONFIG_PARAMETERS": f"'http.cookieFile'='{readme}' 'http.saveCookies'='true'"}),
        ):
            with self.subTest(case=label):
                self.assertEqual("deny", self.bash("ls", self.root, {**self.environment, **carried}))
                self.assertIn(f"The session's command git configuration sets http.cookiefile to {readme}", self.reason)

    def test_a_cookie_jar_a_conditional_include_sets_where_the_session_works_is_refused(self) -> None:
        readme = (self.hub / "README.md").as_posix()
        jar = self.root / "configuration" / "jar.gitconfig"
        jar.parent.mkdir(exist_ok=True)
        jar.write_text(f'[http]\n\tcookieFile = "{readme}"\n\tsaveCookies = true\n', encoding="utf-8")
        for condition in ("onbranch:feat/**", "gitdir:**/.git/worktrees/**"):
            configured = self.configuration_file(
                f'[includeIf "{condition}"]\n\tpath = "{jar.as_posix()}"\n', "conditional.gitconfig"
            )
            with self.subTest(condition=condition):
                environment = {**self.environment, "GIT_CONFIG_GLOBAL": str(configured)}
                self.assertEqual("deny", self.bash("git fetch origin", self.tree, environment))
                self.assertIn(f"sets http.cookiefile to {readme}", self.reason)

    def test_a_pattern_target_is_refused_while_a_hub_is_in_view_since_no_link_at_or_below_its_match_is_followed(
        self,
    ) -> None:
        # A link at a pattern's match, or below it, may lead into a guarded hub, and the guard follows none, so every
        # redirection whose target is a pattern is refused while a hub is in view.
        for command in (
            "echo x > READ*.md",
            "echo x > */notes.txt",
            "echo x > {a,b}.txt",
            'echo x > out["1"].txt',
            "echo x > out/*..txt",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertIn("the guard follows no link at or below a pattern's match", self.reason)
        outside, environment = self.outside()
        for command in ("echo x > READ*.md", "echo x > */notes.txt", "echo x > {a,b}.txt"):
            with self.subTest(command=command, cwd="outside"):
                self.assertIsNone(self.bash(command, outside, environment))

    if not platform_support.WINDOWS:
        # Windows makes a symbolic link only with a privilege a test cannot count on.

        def test_a_pattern_whose_match_or_a_folder_below_it_is_a_link_into_the_hub_is_refused(self) -> None:
            # A link below the match, `*/hubin/README.md` with `sub/hubin -> <hub>`, and a link at the match,
            # `hubl*` with `hublink -> <hub>/README.md`, each write into the hub.
            (self.tree / "sub").mkdir()
            (self.tree / "sub" / "hubin").symlink_to(self.hub, target_is_directory=True)
            (self.tree / "hublink").symlink_to(self.hub / "README.md")
            for command in ("echo x > */hubin/README.md", "echo x > hubl*", "echo x >> hubl[i]nk"):
                with self.subTest(command=command):
                    self.assertEqual("deny", self.bash(command, self.tree))
            # PowerShell's redirection reads its target as a wildcard path, as Out-File's -FilePath does.
            # PowerShell separates a path's folders with a backslash as with a slash.
            for command in (
                "'x' > hubl*",
                "'x' >> 'hubl[i]nk'",
                "'x' > */hubin/README.md",
                "'x' > '*\\hubin\\README.md'",
                "'x' > hubli?k",
            ):
                with self.subTest(command=command):
                    self.assertEqual("deny", self.powershell(command, self.tree))
                    self.assertTrue(self.reason.endswith(PATTERN_STEP), self.reason)
            self.assertEqual("hub\n", (self.hub / "README.md").read_text(encoding="utf-8"))

    def test_a_powershell_redirection_s_wildcard_target_is_judged_as_a_pattern(self) -> None:
        # The folder before the first wildcard is judged as a Bash pattern's is: refused where it lies in the hub, and,
        # while a hub is in view, refused whatever its folder; with none in view, one outside every hub is allowed.
        hub = self.hub.as_posix()
        self.assertEqual("deny", self.powershell(f"'x' > '{hub}/READ*.md'", self.root))
        self.assertIn("the file a pattern matches in", self.reason)
        # A wildcard a backquote escapes is judged as a pattern still, as the reader does not follow the escape.
        for command in ("'x' > out*.txt", "'x' > 'out[1].txt'", "'x' > out?.txt", "'x' > 'out`*.txt'"):
            with self.subTest(command=command):
                self.assertEqual("deny", self.powershell(command, self.tree))
                self.assertTrue(self.reason.endswith(PATTERN_STEP), self.reason)
        # A slash or a backslash after the first wildcard separates folders, so a match may lie in the hub the folder
        # holds.
        for separator in ("/", "\\"):
            command = f"'x' > '{self.root.as_posix()}/Re*{separator}README.md'"
            with self.subTest(command=command):
                self.assertEqual("deny", self.powershell(command, self.tree))
                self.assertTrue(self.reason.endswith(HUB_ELSEWHERE_STEP), self.reason)
        # With no separator after the first wildcard, the match lies in the folder itself, which no hub's file does.
        self.assertEqual("deny", self.powershell(f"'x' > '{self.root.as_posix()}/*.TXT'", self.tree))
        self.assertTrue(self.reason.endswith(PATTERN_STEP), self.reason)
        outside, environment = self.outside()
        self.assertIsNone(self.powershell("'x' > out*.txt", outside, environment))
        self.assertIsNone(self.powershell("'x' > out.txt", self.tree))
        self.assertIsNone(self.powershell("'x' > X.txt", self.tree))


class ShellOptionTests(GuardTestCase):
    """A command that turns on a shell option under which Bash reads the text after it otherwise than the guard does
    (bash_syntax.OPTIONS_REFUSED), or a shell started with one, is a part the guard does not read: refused while a hub
    is in view, and with none in view where its text may run git or write a file."""

    def test_a_command_that_turns_on_an_option_the_reader_does_not_read_is_refused_while_a_hub_is_in_view(self) -> None:
        for command, turned_on in (
            ("shopt -s extglob", "extglob"),
            ("shopt -s extglob\necho x", "extglob"),
            ("shopt -s expand_aliases; git status", "expand_aliases"),
            ("builtin shopt -s extglob", "extglob"),
            ("shopt -s compat31", "compat31"),
            ("set -o posix", "posix"),
            ("set -k", "keyword"),
            ("set -eH", "histexpand"),
            ("POSIXLY_CORRECT=1 true", "POSIXLY_CORRECT"),
            ("export BASH_COMPAT=31", "BASH_COMPAT"),
            ('shopt -s "$o"', "shopt is given a word the text does not settle"),
        ):
            for cwd in (self.tree, self.hub):
                with self.subTest(command=command, cwd=cwd.name):
                    self.assertEqual("deny", self.bash(command, cwd))
                    self.assertIn(turned_on, self.reason)
        for command in ("shopt -u extglob", "shopt -s nullglob", "set -e", "set -euo pipefail", "shopt extglob"):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.tree))

    def test_an_extended_glob_naming_the_hub_is_refused(self) -> None:
        # Bash expands each extended glob to the hub's path, a commit in the hub and a write into its README.
        # The grammar reads no `@(`, so each text is one the guard could not read, refused where it may run git or
        # write; the option refusal is what refuses `shopt -s extglob` before text the grammar does read.
        parent, name = self.hub.parent.as_posix(), self.hub.name
        for command, cwd in (
            (f'shopt -s extglob\ngit -C "{parent}"/@("{name}") commit -m x', self.tree),
            ("shopt -s extglob\necho x > @(README.md)", self.hub),
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, cwd))
                self.assertTrue(self.reason.startswith("The guard could not read this command (Bash would not"))

    def test_a_function_whose_body_turns_on_such_an_option_is_refused_while_a_hub_is_in_view(self) -> None:
        # The guard reads no function's body, but a call runs it in the shell itself, so an option it turns on holds
        # for the text after the call: here an alias Bash then expands to a commit in the hub.
        for command, turned_on in (
            ("f() { shopt -s expand_aliases; }\nf\nalias s='git commit -m x'\ns", "expand_aliases"),
            ("function f { if true; then set -k; fi; }", "keyword"),
            ("f() { g() { shopt -s extglob; }; }", "extglob"),
            ("f() { while false; do POSIXLY_CORRECT=1 true; done; }", "POSIXLY_CORRECT"),
            # The body is read past its first command: a later command of the list, one after `&&` or `||`, and a
            # later part of a pipeline, which runs in the shell itself under lastpipe.
            ("f() { true; shopt -s extglob; }", "extglob"),
            ("f() { true && set -k; }", "keyword"),
            ("f() { false || shopt -s extglob; }", "extglob"),
            ("f() { echo x | shopt -s extglob; }", "extglob"),
        ):
            for cwd in (self.tree, self.hub):
                with self.subTest(command=command, cwd=cwd.name):
                    self.assertEqual("deny", self.bash(command, cwd))
                    self.assertIn(turned_on, self.reason)
        # A substitution's commands run in a copy of the shell, so what they turn on reaches nothing after it.
        for command in ("f() { shopt -u extglob; }", "f() { x=$(shopt -s extglob); }"):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.tree))

    def test_a_shell_started_with_an_option_the_reader_does_not_read_is_refused_while_a_hub_is_in_view(self) -> None:
        for command, turned_on in (
            ("bash -O extglob -c 'echo x'", "extglob"),
            ("bash -O expand_aliases -c 'echo x'", "expand_aliases"),
            ("bash -lO extglob -c 'echo x'", "extglob"),
            ("bash -o posix -c 'echo x'", "posix"),
            ("bash -c -o posix 'echo x'", "posix"),
            ("bash -k -c 'echo x'", "keyword"),
            ("bash -kc 'echo x'", "keyword"),
            ("bash -H -c 'echo x'", "histexpand"),
            ("bash --posix -c 'echo x'", "posix"),
            ("sh --posix -c 'echo x'", "posix"),
            ("bash -O \"$o\" -c 'echo x'", "bash is given a word the text does not settle"),
            # A script the guard does not read, since an option's name is unsettled, which runs a commit.
            ("bash -O \"$o\" -c 'git commit -m x'", "a word the text does not settle"),
            # A word the text does not settle where the shell reads its options, before a later -c, may be any option.
            ("bash \"$x\" -c 'git commit -m x'", "bash is given a word the text does not settle"),
            ("sh \"$x\" -c 'git commit -m x'", "sh is given a word the text does not settle"),
            ("bash -e \"$x\" -c 'echo x'", "a word the text does not settle"),
            # An option's value is passed over once, so a word after it stands where an option may.
            ("bash -O nullglob \"$x\" -c 'git commit -m x'", "bash is given a word the text does not settle"),
            # A `+` option is an option word, after which Bash reads its options on.
            ("bash +x \"$y\" -c 'git commit -m x'", "bash is given a word the text does not settle"),
            ("bash +x -O extglob -c 'echo x'", "extglob"),
            # A long option other than --rcfile and --init-file takes no value, so the -O after it is read.
            ("bash --login -O extglob -c 'echo x'", "extglob"),
            # Bash reads options after -c too, and takes +c as -c, so such a word anywhere among its options, followed
            # by a word that may then be the script, leaves the script and its options unsettled.
            ("bash -c \"$x\" 'git commit -m x'", "a word the text does not settle"),
            ("bash \"$x\" +c 'git commit -m x'", "a word the text does not settle"),
            # A lone `+` is an option word with no letters, after which Bash reads its options on.
            ("bash -c + -O extglob 'echo x'", "extglob"),
            ("bash + -O extglob -c 'echo x'", "extglob"),
            ("bash + \"$x\" -c 'git commit -m x'", "a word the text does not settle"),
            ("bash \"$x\" 'git commit -m x'", "a word the text does not settle"),
            # An interactive shell expands aliases, as -O expand_aliases does, and reads its start-up file.
            ("bash -i -c 'echo x'", "expand_aliases"),
            ("bash -ic 'echo x'", "expand_aliases"),
            ("bash -li -c 'echo x'", "expand_aliases"),
            # Bash takes a value for each of -o and -O in one bundle, in order.
            ("bash -oO posix extglob -c 'echo x'", "posix"),
            ("bash -oO pipefail expand_aliases -c 'echo x'", "expand_aliases"),
            ("env POSIXLY_CORRECT=1 bash -c 'echo x'", "POSIXLY_CORRECT"),
            ("env BASH_COMPAT=31 bash -c 'echo x'", "BASH_COMPAT"),
            ("env BASHOPTS=extglob bash -c 'echo x'", "BASHOPTS"),
            ("env SHELLOPTS=braceexpand:posix bash -c 'echo x'", "SHELLOPTS"),
            ("BASHOPTS=\"$o\" bash -c 'echo x'", "BASHOPTS"),
            # A long option's value is no option, so the -O after --rcfile's file is read as the shell's own.
            ("bash --rcfile f -O extglob -c 'echo x'", "extglob"),
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertIn(turned_on, self.reason)
        for command in (
            "bash -c 'echo x'",
            "bash -O nullglob -c 'echo x'",
            "bash +O extglob -c 'echo x'",
            "bash -e -o pipefail -c 'echo x'",
            "env BASHOPTS=nullglob bash -c 'echo x'",
            # A script file's text the guard reads none of, whatever the options it runs at.
            "bash -O extglob script.sh",
            "bash --posix script.sh",
            "bash -i script.sh",
            # A script's own words after -c, and a bundle whose values are options the reader reads.
            "bash -c 'echo x' \"$x\"",
            # A last word the text does not settle is a script file's name, or a -c given no script, which Bash refuses.
            'bash "$f"',
            'bash -e "$f"',
            "bash -oO pipefail nullglob -c 'echo x'",
            # A long option's value, a file's name, is no option's name, whatever it spells, nor an option word the
            # text does not settle.
            "bash --init-file extglob -c 'echo x'",
            "bash --rcfile \"$x\" -c 'echo x'",
            # A lone `-` ends Bash's options as `--` does, so `-O` is then the script, and no option is turned on.
            "bash -c - -O extglob 'echo x'",
            "bash -c -- -O extglob 'echo x'",
            # A script file's name, and a word after `--` or a lone `-`, is no option, whatever the text settles of it.
            'bash script.sh "$x" y',
            'bash - "$x" y',
            'bash -- "$x" y',
            # Options alone, with no word after them: a shell that runs its standard input.
            "bash -o pipefail",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.tree))

    def test_a_c_script_after_a_lone_minus_or_past_a_lone_plus_is_read_as_bash_runs_it(self) -> None:
        # Bash takes a lone `-` as `--`, so the word after it is the -c script, and a lone `+` as an option word with
        # no letters, so the script is the first word after the options that follow it.
        for command in (
            "bash -c - 'git commit -m x'",
            "bash + -c 'git commit -m x'",
            "bash -c + 'git commit -m x'",
            "bash -c -- 'git commit -m x'",
        ):
            for tool in ("Bash", "PowerShell"):
                with self.subTest(command=command, tool=tool):
                    decision = self.bash(command, self.hub) if tool == "Bash" else self.powershell(command, self.hub)
                    self.assertEqual("deny", decision)
                    self.assertIn("`git commit`", self.reason)

    def test_a_bundle_s_option_values_leave_the_c_script_read(self) -> None:
        # -oO takes two values, so the script after them is the -c script, read as any is.
        self.assertEqual("deny", self.bash("bash -oO pipefail nullglob -c 'git commit -m x'", self.hub))
        self.assertIn("`git commit`", self.reason)

    def test_a_shell_powershell_starts_with_such_an_option_is_refused_while_a_hub_is_in_view(self) -> None:
        for command, turned_on in (
            ("bash -O expand_aliases -c 'echo x'", "expand_aliases"),
            ("bash --posix -c 'echo x'", "posix"),
            ("& bash -O expand_aliases -c 'echo x'", "expand_aliases"),
            ("env BASHOPTS=expand_aliases bash -c 'echo x'", "BASHOPTS"),
            ("bash -ic 'echo x'", "expand_aliases"),
            ("bash \"$x\" -c 'git commit -m x'", "bash is given a word the text does not settle"),
            ("sh \"$x\" -c 'git commit -m x'", "sh is given a word the text does not settle"),
            ("bash -O \"$o\" -c 'echo x'", "bash is given a word the text does not settle"),
            ("bash -c \"$x\" 'git commit -m x'", "a word the text does not settle"),
            ("bash \"$x\" +c 'git commit -m x'", "a word the text does not settle"),
            # A lone `+` is an option word with no letters, after which Bash reads its options on.
            ("bash -c + -O extglob 'echo x'", "extglob"),
            ("bash + -O extglob -c 'echo x'", "extglob"),
            ("bash + \"$x\" -c 'git commit -m x'", "a word the text does not settle"),
            ("bash \"$x\" 'git commit -m x'", "a word the text does not settle"),
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.powershell(command, self.tree))
                self.assertIn(turned_on, self.reason)
        self.assertIsNone(self.powershell("bash -c 'echo x'", self.tree))

    def test_a_shell_powershell_starts_has_its_c_script_read_from_its_directory_one_level_deeper(self) -> None:
        reading = hub_guard.Reading(isolated_environment(), text="bash -c 'echo x'")
        with mock.patch.object(hub_guard, "read_bash") as read:
            reader = hub_guard.PowerShellReader(reading, [], 2)
            reader.read_shell_start("bash", ["-c", "echo x"], hub_guard.Directory(self.tree), False, [])
        read.assert_called_once_with("echo x", self.tree, reading, 3)

    def test_an_alias_definition_is_a_part_the_guard_does_not_read_while_a_hub_is_in_view(self) -> None:
        # sh, dash, and ksh expand an alias a script defines with no option set, and zsh, which runs the Bash tool's
        # command through eval, expands one in a later eval: each of these runs the commit, read as Bash's defaults
        # read it, where the alias's name is only the name it is.
        started = (
            "sh -c \"alias s='git commit -m x'\ns\"",
            "dash -c \"alias s='git commit -m x'\ns\"",
            "ksh -c \"alias s='git commit -m x'\ns\"",
            "zsh -c \"alias s='git commit -m x'\neval s\"",
            "bash -c \"alias s='git commit -m x'\neval s\"",
        )
        for command in started:
            for tool in ("Bash", "PowerShell"):
                with self.subTest(command=command, tool=tool):
                    decision = self.bash(command, self.hub) if tool == "Bash" else self.powershell(command, self.hub)
                    self.assertEqual("deny", decision)
                    self.assertIn("it defines an alias", self.reason)
        for command in (
            "alias s='git commit -m x'\neval s",
            "alias s='git commit -m x'; eval s",
            "alias s='git commit -m x'\ns",
            "alias t='echo x' s='git commit -m x'\neval s",
            'alias "$x"\neval s',
            "command alias s='git commit -m x'\neval s",
            "x=1 alias s='git commit -m x'\neval s",
            # An alias defined in text eval runs is not among these: eval's text is a part the guard does not read,
            # which the 2026-11-15 decision allows (`test_a_program_the_guard_does_not_read_is_allowed_from_the_hub_
            # whatever_its_words`), as it allows `eval 'git commit -m x'` itself.
            "f() { alias s='git commit -m x'; }\nf\neval s",
            "if true; then alias s='git commit -m x'; fi\neval s",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.hub))
                self.assertIn("it defines an alias", self.reason)
        self.assertEqual("deny", self.bash("alias s='git commit -m x'\neval s", self.hub))
        self.assertIn(
            "(it defines an alias, which sh, dash, and ksh expand with no option set, and zsh, which runs the Bash "
            "tool's command, in a later eval, so a later word may run a command the guard reads as the name it is)",
            self.reason,
        )
        # alias with no word, -p, or a name alone only prints, so it defines nothing.
        for command in ("alias", "alias -p", "alias s", "sh -c 'git status'", "sh -c alias"):
            for tool in ("Bash", "PowerShell"):
                with self.subTest(command=command, tool=tool):
                    decision = self.bash(command, self.hub) if tool == "Bash" else self.powershell(command, self.hub)
                    self.assertIsNone(decision)

    def test_an_alias_definition_with_no_hub_in_view_is_refused_where_the_text_may_run_git_or_write(self) -> None:
        outside = self.root / "outside"
        outside.mkdir(exist_ok=True)
        environment = {name: value for name, value in self.environment.items() if name != "CLAUDE_PROJECT_DIR"}
        for command in ("alias s='echo x'\ngit status", "sh -c \"alias s='echo x'\necho x > notes.txt\""):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, outside, environment))
                self.assertTrue(self.reason.startswith("The guard could not read this command (it defines an alias"))
                self.assertTrue(self.reason.endswith(BASH_SYNTAX_STEP), self.reason)
        self.assertIsNone(self.bash("alias s='echo x'\necho hi", outside, environment))
        self.assertIn("hub guard could not judge part of the command: it defines an alias", self.stderr)

    def test_an_option_turned_on_with_no_hub_in_view_is_refused_where_the_text_may_run_git_or_write(self) -> None:
        outside = self.root / "outside"
        outside.mkdir(exist_ok=True)
        environment = {name: value for name, value in self.environment.items() if name != "CLAUDE_PROJECT_DIR"}
        for command in ("shopt -s expand_aliases\ngit status", "bash -O extglob -c 'echo x > notes.txt'"):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, outside, environment))
                self.assertTrue(self.reason.startswith("The guard could not read this command (it turns on "))
                self.assertTrue(self.reason.endswith(BASH_SYNTAX_STEP), self.reason)
        self.assertIsNone(self.bash("shopt -s extglob\necho hi", outside, environment))
        self.assertIn("it turns on extglob", self.stderr)

    def test_a_shell_powershell_starts_with_such_an_option_and_no_hub_in_view_is_refused_where_it_may_write(
        self,
    ) -> None:
        # PowerShell's reader judges a shell's start-up options and the assignments before it as the Bash reader does:
        # with no hub in view, a part the guard could not read, refused where the text may run git or write a file.
        outside = self.root / "outside"
        outside.mkdir(exist_ok=True)
        environment = {name: value for name, value in self.environment.items() if name != "CLAUDE_PROJECT_DIR"}
        for command, reason in (
            ("bash -O extglob -c 'echo x > notes.txt'", "it turns on extglob"),
            ("env BASHOPTS=extglob bash -c 'echo x > notes.txt'", "it assigns BASHOPTS, which turns on extglob"),
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.powershell(command, outside, environment))
                self.assertTrue(self.reason.startswith(f"The guard could not read this command ({reason}"), self.reason)
                self.assertIn("a redirection `>`", self.reason)
                self.assertTrue(self.reason.endswith(BASH_SYNTAX_STEP), self.reason)
        self.assertIsNone(self.powershell("bash -O extglob -c 'echo hi'", outside, environment))
        self.assertIn("hub guard could not judge part of the command: it turns on extglob", self.stderr)


class PowerShellGuardTests(GuardTestCase):
    def test_a_hyphenated_name_is_a_powershell_command_whatever_its_verb(self) -> None:
        # A module PowerShell loads on demand may define a function by any hyphenated name, as Windows' own
        # DeliveryOptimization module defines Delete-DeliveryOptimizationCache, and PowerShell runs it before a program.
        # The guard does not read it, so it is allowed, but it may move the location, so a git call after it is placed
        # where the text does not settle.
        for command in (
            "Delete-DeliveryOptimizationCache -Force",
            "BackupToAAD-BitLockerKeyProtector -MountPoint C:",
            "Flush-EtwTraceSession -Name x",
            "pre-commit run",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.powershell(command, self.tree))
                self.assertEqual("deny", self.powershell(f"{command}; git commit -m x", self.tree))
                self.assertIn(UNPLACED.format("commit"), self.stderr + self.reason)
        # The program's name with .exe, or a path, names the program alone, which moves nothing; Bash has no such
        # commands.
        self.assertIsNone(self.powershell("dotnet-format.exe --version; git commit -m x", self.tree))
        self.assertIsNone(self.bash("pre-commit run; git commit -m x", self.tree))

    """End to end through the hook, which starts a real pwsh; the reading is covered by PowerShellUnderstoodSetTests."""

    end_to_end = True

    def test_the_hub_refuses_powershell_git_writes_but_allows_maintenance_and_work_in_a_worktree(self) -> None:
        self.assertEqual("deny", self.powershell("git switch feat/demo", self.hub))
        self.assertIsNone(
            self.powershell("git status; git switch main; git pull --ff-only origin main; git stash list", self.hub)
        )
        self.assertIsNone(self.powershell(f"Set-Location '{self.tree}'; git commit -m \"it's done\"", self.hub))

    def test_a_worktree_session_cannot_reach_into_the_hub_through_either_shell(self) -> None:
        self.assertIsNone(self.powershell("git commit -m x", self.tree))
        self.assertEqual("deny", self.powershell(f"Set-Location '{self.hub}'; git commit -m x", self.tree))
        self.assertEqual("deny", self.bash(f'git -C "{self.hub}" switch feat/demo', self.tree))

    def test_a_location_variable_the_command_sets_is_a_part_the_guard_does_not_read(self) -> None:
        # A cmdlet the guard does not read may move the location, so the git call after it is held to the hub's forms;
        # an assignment is not read, and the git call after it is placed where the command starts.
        for command in (
            "Rename-Item env:FOO GIT_WORK_TREE; git commit -m x",
            f"Set-Item Environment::GIT_WORK_TREE '{self.hub}'; git reset --hard",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.powershell(command, self.tree))
                self.assertIn("could not tell where", self.reason)
        command = f"($env:GIT_WORK_TREE) = '{self.hub}'; $other, $env:GIT_DIR = 2, 'x'; git reset --hard"
        self.assertIsNone(self.powershell(command, self.tree))
        notes = self.root / "notes.txt"
        self.assertEqual("deny", self.powershell(f"Set-Content '{notes}' GIT_WORK_TREE; git commit -m x", self.hub))
        self.assertIn(WRITES.format("commit"), self.reason)

    def test_a_powershell_command_pwsh_cannot_find_is_refused_where_it_may_run_git(self) -> None:
        git = shutil.which("git")
        if git is None:
            self.fail("git is not on PATH")
        folder = Path(git).parent
        if not platform_support.WINDOWS:
            # The system's folder holds pwsh beside git, so a folder of git alone stands in for it.
            folder = self.root / "git only"
            folder.mkdir()
            (folder / "git").symlink_to(git)
        path = os.pathsep.join([str(folder), str(self.root / "no-such-directory")])
        environment = {**self.environment, "PATH": path}
        for cwd in (self.hub, self.tree):
            with self.subTest(cwd=str(cwd)):
                self.assertEqual("deny", self.powershell("git switch feat/demo", cwd, environment))
                self.assertIn(
                    "(could not find pwsh to read a PowerShell command), and it holds the word git", self.reason
                )
                self.assertTrue(self.reason.endswith((PWSH_MISSING_STEP, HUB_STEP)), self.reason)
                self.assertIsNone(self.powershell("Get-ChildItem", cwd, environment))
                self.assertIn("could not find pwsh", self.stderr)


UNREAD = "The guard does not settle part of a git call in this command ("


class UnderstoodSetTests(GuardTestCase):
    """What the guard reads in a Bash command, one row for each thing it reads: its git calls and where each acts, and
    its redirections. Every other part is a program the guard does not read, allowed from the hub and from a worktree
    alike."""

    def outside(self) -> Path:
        outside = self.root / "not-a-repository"
        outside.mkdir(exist_ok=True)
        return outside

    def test_a_literal_chain_places_each_git_call_by_the_directories_it_moves_through(self) -> None:
        missing = self.root / "missing"
        for command, cwd, expected in (
            (f'cd "{self.hub}" && git commit -m x', self.tree, "deny"),
            (f'cd "{self.hub}"; git commit -m x', self.tree, "deny"),
            (f'cd "{self.tree}" && git commit -m x', self.hub, None),
            # git runs only where cd failed, so in the directory the shell started in; a cd to a directory that
            # exists is read as one that succeeds, so what runs after || is placed there too, which only refuses more.
            (f'cd "{missing}" || git commit -m x', self.tree, None),
            (f'cd "{missing}" || git commit -m x', self.hub, "deny"),
            (f'cd "{self.hub}" || git commit -m x', self.tree, "deny"),
            # A pipeline's commands run in subshells of their own, and a background job in one too.
            (f'cd "{self.hub}" | true; git commit -m x', self.tree, None),
            (f'cd "{self.hub}" & git commit -m x', self.tree, None),
            (f'pushd "{self.hub}" && popd && git commit -m x', self.tree, None),
            (f'pushd "{self.tree}" && popd && git commit -m x', self.hub, "deny"),
            # popd on an empty stack fails and stays put; one given an argument leaves the directory unknown.
            ("popd; git commit -m x", self.tree, None),
            ("popd; git commit -m x", self.hub, "deny"),
            (f'pushd "{self.tree}" && popd && git commit -m x', self.tree, None),
            (f'pushd "{self.tree}" && popd +1 && git commit -m x', self.tree, "deny"),
            (f'pushd "{self.tree}" && popd -n && git commit -m x', self.tree, "deny"),
            (f'cd -- "{self.hub}" && git commit -m x', self.tree, "deny"),
            # A directory that is no directory now fails, unless an earlier command makes it one.
            (f'cd "{missing}"; git commit -m x', self.hub, "deny"),
            (f'cd "{missing}" && git commit -m x', self.hub, None),
            ("cd .claude/worktrees/feat-demo && git commit -m x", self.hub, None),
            ("cd ../../.. && git commit -m x", self.tree, "deny"),
            # git a wrapper runs is read past the wrapper's options (command_wrappers).
            (f'timeout 60 git -C "{self.hub}" commit -m x', self.tree, "deny"),
            (f'timeout -k 5 60 git -C "{self.tree}" commit -m x', self.hub, None),
        ):
            with self.subTest(command=command, cwd=cwd.name):
                self.assertEqual(expected, self.bash(command, cwd))

    def test_a_compound_command_is_read_and_one_that_changes_the_directory_leaves_it_unknown(self) -> None:
        for command, cwd, expected in (
            ("for f in a b; do git status $f; done", self.tree, None),
            ("for f in a b; do git log -1 $f; done", self.tree, "deny"),
            ("if true; then git status; fi && git log -1", self.hub, None),
            ("while false; do git commit -m x; done", self.hub, "deny"),
            (f'if true; then cd "{self.tree}"; fi; git commit -m x', self.hub, "deny"),
            (f'( cd "{self.hub}" ); git commit -m x', self.tree, None),
            (f'{{ cd "{self.hub}"; }}; git status', self.tree, None),
            (f'{{ cd "{self.hub}"; }}; git commit -m x', self.tree, "deny"),
            ("case x in x) git switch feat/demo ;; esac", self.hub, "deny"),
        ):
            with self.subTest(command=command):
                self.assertEqual(expected, self.bash(command, cwd))
        self.bash(f'if true; then cd "{self.tree}"; fi; git commit -m x', self.hub)
        self.assertIn("The guard could not tell where `git commit` runs", self.reason)

    def test_a_hash_right_after_a_cr_is_a_part_not_settled_and_the_git_calls_beside_it_are_still_read(self) -> None:
        # Bash elsewhere reads a `#` right after a CR outside quotes as a word's text and runs the rest of its line,
        # where Git Bash, which drops the CR, reads a comment. The reader refuses the word and reads on, so a git call
        # before or after it is still read and the command is refused from the hub.
        for command in (
            "git commit -m x\necho a\r#b\n",
            "git commit -m x; echo a\r#b\n",
            "echo a\r#b; git commit -m x\n",
            "echo a\r\\\n#b; git commit -m x\n",
            # As a function's name, which Git Bash reads with the rest of its line as a comment. A definition Git Bash
            # refuses, such as one after `function` or with its body on the lines below, is left to test_bash_syntax,
            # since this suite holds every text to the verdict of the Bash it runs on.
            "\r#f() { git commit -m x; }\n",
            "\r#f() { :; }; echo ok\n",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.hub))
        self.assertIn(UNREAD + "a `#` right after a CR", self.reason)
        # A blank between the CR and the `#` starts a comment in every Bash, so the commit after it never runs.
        self.assertIsNone(self.bash("echo a\r #b; git commit -m x\n", self.hub))

    def test_words_and_arguments_the_text_does_not_settle_are_judged_by_where_git_acts(self) -> None:
        for command, cwd, expected in (
            # A word log is given may be --output; one after -- is a path.
            ('git log -1 "$REV"', self.hub, "deny"),
            ('git log -1 -- "$REV"', self.hub, None),
            # In a hub every word before -- is read against its row, so one the text does not settle is refused.
            ('git status "$REV"', self.hub, "deny"),
            ('git status -- "$REV"', self.hub, None),
            ('git -C "$SOMEWHERE" status', self.hub, None),
            ('git commit -m "$(date)"', self.tree, None),
            ('git branch "$name"', self.hub, "deny"),
            ('git fetch origin "$ref"', self.hub, "deny"),
            ('git checkout "$branch"', self.hub, "deny"),
            ('git -C "$SOMEWHERE" commit -m x', self.tree, "deny"),
            ("git $VERB x", self.hub, "deny"),
            ("git $VERB x", self.tree, "deny"),
            (
                f'python -B tools/worktrees.py list > "{Path(tempfile.gettempdir()).as_posix()}/out.txt"',
                self.tree,
                None,
            ),
            # A redirection whose target the text does not settle is not read.
            ('python -B tools/worktrees.py list > "$f"', self.tree, None),
            ("ls *.md | head -1", self.hub, None),
        ):
            with self.subTest(command=command, cwd=cwd.name):
                self.assertEqual(expected, self.bash(command, cwd))
        self.bash('git branch "$name"', self.hub)
        self.assertIn("is given a word the text does not settle", self.reason)

    def test_a_glob_or_a_brace_expansion_a_quoted_part_splits_leaves_its_word_one_the_text_does_not_settle(
        self,
    ) -> None:
        # Bash reads a word's glob and brace expansion whole, so `{"<hub>",}` is the hub, as `{<hub>,}` is, and
        # `"<hu>"["b"]` matches it: neither is the literal its text spells.
        hub = self.hub.as_posix()
        for command in (
            f'git -C {{"{hub}",}} commit -m x',
            f"git -C {{'{hub}',}} commit -m x",
            f'git -C "{hub[:-1]}"["{hub[-1]}"] commit -m x',
            'git {"commit",} -m x',
            "git {com\\mit,} -m x",
            'git p["u"]sh',
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
        # A quoted brace, comma, or `]` leaves the literal its text spells.
        for command in ('git -C "{x,}" status', 'git -C "{"x,} status', "git -C 'x[y]' status"):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.tree))

    def test_a_ref_a_linked_worktree_writes_is_its_own_however_the_write_reaches_it(self) -> None:
        # Refs live in the store a guarded hub shares with its worktrees, but the guard judges a call by the checkout
        # whose HEAD, index, and tree it writes, so a worktree's ref writes are its own, a limit the contract states:
        # run there, aimed there with -C from elsewhere, or pushed there by send-pack or receive-pack, which name the
        # worktree as their repository.
        tree = self.tree.as_posix()
        for command, cwd in (
            ("git update-ref refs/heads/main HEAD", self.tree),
            ("git push . HEAD:main", self.tree),
            (f'git -C "{tree}" update-ref refs/heads/main HEAD', self.root),
            (f'git -C "{tree}" push . HEAD:main', self.root),
            (f'git send-pack "{tree}" main', self.root),
            (f'git receive-pack "{tree}"', self.root),
            (f'git send-pack "{tree}" main', self.tree),
            (f'git receive-pack "{tree}"', self.tree),
            (f'git push "{tree}" HEAD:main', self.root),
            (f'git push "{tree}" HEAD:main', self.tree),
        ):
            with self.subTest(command=command, cwd=cwd):
                self.assertIsNone(self.bash(command, cwd))

    def test_send_pack_s_repository_is_judged_as_a_file_it_writes(self) -> None:
        # send-pack updates the refs and objects of the repository it names, and runs its hooks.
        hub, other = self.hub.as_posix(), (self.root / "other.git").as_posix()
        # A file URL's path follows `file://`; a drive's path follows a slash of its own, as `file:///C:/x`.
        local = "file://" if hub.startswith("/") else "file:///"
        for command, expected in (
            (f'git send-pack "{hub}" main', "deny"),
            (f'git send-pack "{hub}/.git" main', "deny"),
            (f'git send-pack --remote origin "{hub}" main', "deny"),
            (f'git send-pack "{other}" main', None),
            (f'git send-pack --remote "{hub}" "{other}" main', None),
            # `--remote` in each spelling git's option parser takes, its value never the repository.
            (f'git send-pack --remote=origin "{hub}" main', "deny"),
            (f'git send-pack --rem origin "{hub}" main', "deny"),
            (f'git send-pack --remote=origin "{other}" main', None),
            (f'git send-pack --rem origin "{other}" main', None),
            (f'git send-pack -- "{other}" main', None),
            (f'git receive-pack -- "{other}"', None),
            # Only the first operand is a repository: send-pack's later ones are refs it pushes, and receive-pack
            # takes no second one.
            (f'git send-pack "{other}" "{hub}"', None),
            (f'git receive-pack "{other}" "{hub}"', None),
            (f'git send-pack "{local}{hub}" main', "deny"),
            (f'git send-pack "{local}{hub}/.git" main', "deny"),
            (f'git send-pack "{local}{other}" main', None),
            # send-pack resolves no remote's name and applies no `url.<base>.insteadOf` rewrite, so a bare word is the
            # path it spells from where git starts: the hub's own name, from the folder holding it, is the hub.
            (f'git -C "{self.hub.parent.as_posix()}" send-pack "{self.hub.name}" main', "deny"),
            ("git send-pack origin main", None),
        ):
            with self.subTest(command=command):
                self.assertEqual(expected, self.bash(command, self.tree))
                if expected:
                    self.assertIn("`git send-pack`", self.reason)
        # A repository after `--`, which ends the options, is the operand still, refused as the hub's.
        for command, writer in (
            (f'git send-pack -- "{hub}" main', "send-pack"),
            (f'git receive-pack -- "{hub}"', "receive-pack"),
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertIn(f"`git {writer}` writes {self.hub}", self.reason)
                self.assertIn("a file of a guarded hub", self.reason)
        # Any other form names a repository the guard cannot place, which may be the hub's, so while a hub is guarded
        # it is refused: a file URL with a host or a `%` git may decode, another URL, an scp-like `<host>:<path>`, and
        # a remote helper's `<transport>::<address>`, which may run a command.
        for command in (
            f'git send-pack "file://{"" if local == "file:///" else "localhost"}{hub}" main',
            f'git send-pack "file:{hub}" main',
            f'git send-pack "{local}{hub.replace(" ", "%20")}" main',
            f'git send-pack "{local}{other.replace("o", "%6F")}" main',
            f'git send-pack "localhost:{hub}" main',
            f'git send-pack "ssh://localhost/{hub.lstrip("/")}" main',
            f'git send-pack "https://example.com/{hub.lstrip("/")}" main',
            "git send-pack 'ext::sh -c touch% x' main",
            # A `~` Bash leaves, which git's own reading of a repository's path expands to a home folder.
            f'git send-pack "~/{self.hub.name}" main',
            f'git send-pack "~{self.root.name}/{self.hub.name}" main',
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertIn("`git send-pack` writes a file the text does not settle", self.reason)
        # A repository the text does not settle at all, a variable's or a substitution's, is refused as any such word
        # given to a writer is, its operand read as one no path settles.
        for command in ('git send-pack "$repo" main', 'git receive-pack "$(cmd)"'):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertIn(f"`git {command.split()[1]}` is given a word the text does not settle", self.reason)

    def test_a_repository_named_without_its_git_suffix_is_judged_with_it(self) -> None:
        # git looks for a repository it is given at the path, and with `.git` after it, so a hub whose folder ends
        # `.git` is reached by its name without it.
        hub = self.root / "named.git"
        copy_hub(hub, self.environment)
        tree, named = hub / TREE, (self.root / "named").as_posix()
        url = f"file://{named}" if named.startswith("/") else f"file:///{named}"
        for command, expected in (
            (f'git send-pack "{named}" main', "deny"),
            (f'git send-pack "{url}" main', "deny"),
            (f'git receive-pack "{named}"', "deny"),
            (f'git send-pack "{(self.root / "other").as_posix()}" main', None),
        ):
            with self.subTest(command=command):
                self.assertEqual(expected, self.bash(command, tree))

    def test_receive_pack_writes_the_repository_it_names_and_upload_pack_reads_it(self) -> None:
        hub, other = self.hub.as_posix(), (self.root / "other.git").as_posix()
        for command, expected in (
            (f'git receive-pack "{hub}"', "deny"),
            (f'git receive-pack "{hub}/.git"', "deny"),
            (f'git receive-pack -q "{hub}"', "deny"),
            (f'git receive-pack "~/{self.hub.name}"', "deny"),
            (f'git receive-pack "{other}"', None),
            (f'git upload-pack "{hub}"', None),
            (f'git upload-pack --strict --timeout 5 "{hub}"', None),
        ):
            with self.subTest(command=command):
                self.assertEqual(expected, self.bash(command, self.tree))
                if expected:
                    self.assertIn("`git receive-pack`", self.reason)

    def test_push_s_repository_is_judged_as_a_file_it_writes(self) -> None:
        # push updates the refs of the repository it names through receive-pack, which runs that repository's hooks,
        # and with --mirror may delete them, so its repository is judged as send-pack's is.
        hub, other = self.hub.as_posix(), (self.root / "other.git").as_posix()
        local = "file://" if hub.startswith("/") else "file:///"
        for command, expected in (
            (f'git push "{hub}" HEAD:refs/heads/x', "deny"),
            # From the worktree, three folders up is the hub.
            ("git push ../../.. HEAD:refs/heads/x", "deny"),
            (f'git push "{local}{hub}" HEAD:refs/heads/x', "deny"),
            (f'git push "{hub}/.git" HEAD:refs/heads/x', "deny"),
            (f'git push --mirror "{hub}"', "deny"),
            (f'git push -f --tags "{hub}"', "deny"),
            # --repo names the repository when no operand does; each valued option's value is no operand.
            (f'git push --repo "{hub}"', "deny"),
            (f'git push --repo="{hub}"', "deny"),
            (f'git push --rep "{hub}"', "deny"),
            (f'git push --recurse-submodules check "{hub}" main', "deny"),
            (f'git push -o ci.skip "{hub}" main', "deny"),
            (f'git push --push-option ci.skip "{hub}" main', "deny"),
            # Only the first operand is a repository; the rest are refspecs.
            (f'git push "{other}" HEAD:main', None),
            (f'git push --mirror "{other}"', None),
            (f'git push "{local}{other}" HEAD:main', None),
            (f'git push "{other}" "{hub}"', None),
            (f'git push --recurse-submodules check "{other}" main', None),
            # A remote's name is the path it spells from where git starts, which is no hub's.
            ("git push -u origin fix/x", None),
            ("git push origin", None),
            ("git push origin HEAD", None),
            ("git push", None),
        ):
            with self.subTest(command=command):
                self.assertEqual(expected, self.bash(command, self.tree))
                if expected:
                    self.assertIn("`git push` writes", self.reason)
        # A --repo value the text does not settle names a repository that may be the hub, refused as any word push is
        # given that the text does not settle; a --repo given no value, as the last word, names none, as `git push`
        # alone does, and git refuses it.
        for command in ('git push --repo "$R"', 'git push --repo="$R"'):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertIn("`git push` is given a word the text does not settle", self.reason)
        self.assertIsNone(self.bash("git push --repo", self.tree))
        # Any other form names a repository the guard cannot place, which may be this machine's hub, so while a hub
        # is guarded it is refused, as send-pack's is.
        for command in (
            f'git push "ssh://localhost/{hub.lstrip("/")}" main',
            f'git push "localhost:{hub}" main',
            "git push https://example.com/owner/repository.git main",
            "git push 'ext::sh -c touch% x' main",
            f'git push "~/{self.hub.name}" main',
            f'git push --repo "localhost:{hub}"',
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertIn("`git push` writes a file the text does not settle", self.reason)

    def test_subtree_push_s_repository_is_judged_as_push_s_is(self) -> None:
        # git subtree push hands its repository to git push, so it is judged as push's is. git subtree reads its
        # options through git's own parser, which lets them stand before its action, so the action is its first
        # operand wherever it stands.
        hub, other = self.hub.as_posix(), (self.root / "other.git").as_posix()
        local = "file://" if hub.startswith("/") else "file:///"
        for command, expected in (
            (f'git subtree push --prefix=docs "{hub}" main', "deny"),
            (f'git subtree push -P docs "{hub}" main', "deny"),
            (f'git subtree -P docs push "{hub}" main', "deny"),
            (f'git subtree --prefix docs push "{hub}" main', "deny"),
            (f'git subtree --pre docs push "{hub}" main', "deny"),
            (f'git subtree -Pdocs push "{hub}/.git" main', "deny"),
            (f'git subtree push -P docs "{local}{hub}" main', "deny"),
            (f'git subtree push -P docs -m "a message" -b split --onto abc --annotate "x " "{hub}" main', "deny"),
            (f'git subtree push -P docs -- "{hub}" main', "deny"),
            (f'git subtree -P docs -- push "{hub}" main', "deny"),
            # From the worktree, three folders up is the hub.
            ("git subtree push -P docs ../../.. main", "deny"),
            (f'git subtree push -P docs "{other}" main', None),
            (f'git subtree push -P docs "{other}" "{hub}"', None),
            ("git subtree push -P docs origin main", None),
            # The other actions fetch from the repository they name, or write only the checkout they run in.
            (f'git subtree pull -P docs "{hub}" main', None),
            (f'git subtree add -P docs "{hub}" main', None),
            (f'git subtree split -P docs -b "{hub}"', None),
            # A word an option takes as its value is no action: git subtree reads `push` here as the message.
            (f'git subtree -m push -P docs "{hub}" main', None),
        ):
            with self.subTest(command=command):
                self.assertEqual(expected, self.bash(command, self.tree))
                if expected:
                    self.assertIn("`git subtree` writes", self.reason)
        # Any other form names a repository the guard cannot place, which may be this machine's hub, so while a hub
        # is guarded it is refused, as push's is.
        for command in (
            f'git subtree push -P docs "ssh://localhost/{hub.lstrip("/")}" main',
            f'git subtree push -P docs "localhost:{hub}" main',
            "git subtree push -P docs https://example.com/owner/repository.git main",
            "git subtree push -P docs 'ext::sh -c touch% x' main",
            f'git subtree push -P docs "~/{self.hub.name}" main',
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertIn("`git subtree` writes a file the text does not settle", self.reason)
        # A word the text does not settle, which may be the action or the repository, is refused for every action.
        for command in ('git subtree push -P docs "$R" main', 'git subtree "$A" -P docs x main'):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertIn("`git subtree` is given a word the text does not settle", self.reason)

    def test_git_send_email_given_any_word_is_refused(self) -> None:
        # git send-email runs the commands its --sendmail-cmd, --to-cmd, --cc-cmd, and --header-cmd name, and the
        # program an absolute --smtp-server names, and its Perl option reader takes spellings git's does not: one
        # dash, a `+`, any case. A word it does not know goes to git format-patch after its own output folder, so
        # --output-directory writes the patches there instead. So any word given it is refused while a hub is
        # guarded.
        hub = self.hub.as_posix()
        for command in (
            f"git send-email --sendmail-cmd='git -C {hub} commit --allow-empty -m x' x.patch",
            "git send-email -sendmail-cmd=true x.patch",
            "git send-email --SENDMAIL-CMD=true x.patch",
            "git send-email +sendmail-cmd=true x.patch",
            "git send-email --sendmail true x.patch",
            "git send-email --to-cmd=true x.patch",
            "git send-email --cc-cmd=true x.patch",
            "git send-email --header-cmd=true x.patch",
            "git send-email --smtp-server=/bin/true x.patch",
            f'git send-email --output-directory="{hub}" HEAD~1',
            "git send-email x.patch",
            "git send-email -- x.patch",
            'git send-email "$P"',
            "git-send-email --to-cmd=true x.patch",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertIn("runs a command its words name", self.reason)
                self.assertIn("`git send-email ", self.reason)
        with self.subTest(command="git send-email --to-cmd=x a.patch", tool="PowerShell"):
            self.assertEqual("deny", self.powershell("git send-email --to-cmd=x a.patch", self.tree))
            self.assertIn("`git send-email ", self.reason)
        self.assertIsNone(self.bash("git send-email", self.tree))

    def test_git_shell_s_command_is_one_its_words_run(self) -> None:
        # git shell -c runs the command it is given, git-receive-pack naming any repository among them, so it is
        # refused while a hub is guarded, as a running option is, by any spelling of its program.
        hub = self.hub.as_posix()
        for command in (
            f"git shell -c \"git-receive-pack '{hub}'\"",
            f"git-shell -c \"git-receive-pack '{hub}'\"",
            "git shell -c 'git-upload-pack .'",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertIn("`git shell -c` runs a command its words name", self.reason)
        self.assertIsNone(self.bash("git shell", self.tree))

    def test_git_remote_ext_s_command_is_one_its_words_run(self) -> None:
        # The ext:: remote helper starts the command its address names, git-receive-pack naming any repository among
        # them, so given an operand it is refused while a hub is guarded, as a running option is.
        # It takes no options, so `--` or a word starting `-` is its remote's name, and a word the text does not settle
        # is the command line as well as any other.
        hub = self.hub.as_posix()
        for command in (
            f"git remote-ext x \"git-receive-pack '{hub}'\"",
            f"git-remote-ext x \"git-receive-pack '{hub}'\"",
            "git remote-ext origin 'git-upload-pack .'",
            'git remote-ext -- "$C"',
            f"git remote-ext -- \"git-receive-pack '{hub}'\"",
            'git remote-ext -- "${C}"',
            "git remote-ext -- *",
            'git remote-ext - "$C"',
            'git remote-ext "$C"',
            'git remote-ext "$R" "$C"',
            "git remote-ext -a -b",
            'git-remote-ext -- "$C"',
            'exec git-remote-ext -- "$C"',
            'env git remote-ext -- "$C"',
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertIn("runs a command its words name", self.reason)
                self.assertIn("`git remote-ext ", self.reason)
        with self.subTest(command="alias"):
            self.assertEqual("deny", self.bash('git -c alias.r=remote-ext r -- "$C"', self.tree))
        for command in ("git remote-ext -- $C", "git-remote-ext -- $C", "git remote-ext x $C"):
            with self.subTest(command=command, tool="PowerShell"):
                self.assertEqual("deny", self.powershell(command, self.tree))
                self.assertIn("`git remote-ext ", self.reason)
        self.assertIsNone(self.bash("git remote-ext", self.tree))
        self.assertIsNone(self.powershell("git remote-ext", self.tree))

    def test_a_git_program_started_by_its_dashed_name_is_read_as_its_git_subcommand(self) -> None:
        # git installs each of its commands as `git-<name>` under `git --exec-path`, where `git-<name>` runs as
        # `git <name>` does, taking none of git's own options.
        hub = self.hub.as_posix()
        exec_path = "/opt/git/libexec/git-core"
        for command, cwd in (
            ("git-commit -m x", self.hub),
            ("git-update-ref refs/heads/main HEAD", self.hub),
            (f'"{exec_path}/git-commit" -m x', self.hub),
            (f'"{exec_path}/git-update-ref" refs/heads/main HEAD', self.hub),
            ("C:/Git/mingw64/libexec/git-core/git-commit.exe -m x", self.hub),
            ("GIT-COMMIT -m x", self.hub),
            ("env git-commit -m x", self.hub),
            ("command git-commit -m x", self.hub),
            (f'cd "{hub}" && git-commit -m x', self.tree),
            (f'git-receive-pack "{hub}"', self.tree),
            (f'"{exec_path}/git-send-pack" "{hub}" main', self.tree),
            (f'git-push "{hub}" HEAD:refs/heads/x', self.tree),
        ):
            with self.subTest(command=command, cwd=cwd):
                self.assertEqual("deny", self.bash(command, cwd))
        # An assignment before the dashed program is judged as one before git.
        self.assertEqual("deny", self.bash("GIT_DIR=x git-status", self.tree))
        self.assertIn("an assignment before git, GIT_DIR", self.reason)
        # A read-only form stays allowed in the hub, and any form in a worktree. A dashed program takes no option of
        # git's own, so `-C` is commit's, which reuses a commit's message, in the worktree it runs in.
        for command, cwd in (
            ("git-status", self.hub),
            (f'"{exec_path}/git-log" --oneline', self.hub),
            ("git-commit -m x", self.tree),
            (f'git-commit -C "{hub}" -m x', self.tree),
            (f'git-receive-pack "{(self.root / "other.git").as_posix()}"', self.tree),
        ):
            with self.subTest(command=command, cwd=cwd):
                self.assertIsNone(self.bash(command, cwd))

    @unittest.skipIf(sys.platform == "win32", "a Windows name holds no `:`, so no folder is named `file:`")
    def test_receive_pack_reads_its_repository_as_a_path_and_never_as_a_url(self) -> None:
        # receive-pack finds the repository at the path it is given, which it reads as no URL: `file:///r/<name>` is the
        # path `file:/r/<name>` from where git starts, here a link to the folder that holds the hub.
        (self.root / "file:").mkdir()
        (self.root / "file:" / "r").symlink_to(self.root, target_is_directory=True)
        root = self.root.as_posix()
        for command, expected in (
            (f'git -C "{root}" receive-pack "file:///r/{self.hub.name}"', "deny"),
            (f'git -C "{root}" receive-pack "file:///r/other"', None),
            (f'git -C "{root}" receive-pack "localhost:{self.hub.as_posix()}"', None),
        ):
            with self.subTest(command=command):
                self.assertEqual(expected, self.bash(command, self.tree))
                if expected:
                    self.assertIn("`git receive-pack` writes", self.reason)
                    self.assertIn("a file of a guarded hub", self.reason)

    @unittest.skipIf(sys.platform == "win32", "a Windows name holds no `:`, so no folder is named `a:b`")
    def test_send_pack_reads_a_colon_after_its_repository_s_first_separator_as_a_path(self) -> None:
        # A `:` is an scp-like host only before the first `/`: one after it is part of a local path, here a link to the
        # folder that holds the hub, judged as written.
        (self.root / "a:b").symlink_to(self.root, target_is_directory=True)
        root = self.root.as_posix()
        for command, expected in (
            (f'git send-pack "{root}/a:b/{self.hub.name}" main', "deny"),
            (f'git send-pack "{root}/a:b/other" main', None),
        ):
            with self.subTest(command=command):
                self.assertEqual(expected, self.bash(command, self.tree))
                if expected:
                    self.assertIn("`git send-pack` writes", self.reason)
                    self.assertIn("a file of a guarded hub", self.reason)

    @unittest.skipIf(sys.platform == "win32", "a Windows name holds no `:`, so no folder is named `c:`")
    def test_send_pack_reads_a_file_url_s_letter_and_colon_as_a_drive_only_where_the_system_has_drives(self) -> None:
        # A file URL's path is the absolute one after `file://`, `/c:/<name>` here, where `c:` is no drive: never the
        # path `c:/<name>` from where git starts, here a link to the folder that holds the hub.
        (self.root / "c:").symlink_to(self.root, target_is_directory=True)
        command = f'git -C "{self.root.as_posix()}" send-pack "file:///c:/{self.hub.name}" main'
        self.assertIsNone(self.bash(command, self.tree))

    def test_a_substitution_and_a_here_document_are_read_as_what_they_run_and_as_data(self) -> None:
        for command, cwd, expected in (
            (f'echo "$(git -C "{self.hub}" switch feat/demo)"', self.tree, "deny"),
            (f"cat <<'EOF'\ngit -C '{self.hub}' switch feat/demo\nEOF", self.tree, None),
            (f"cat <<EOF\n$(git -C '{self.hub}' switch feat/demo)\nEOF", self.tree, "deny"),
            # A case pattern's `)` closes the pattern, not the substitution, as Bash 4 and later read it.
            (f"os=$(case \"$(uname)\" in Darwin) git -C '{self.hub}' switch feat/demo;; esac)", self.tree, "deny"),
            ("git commit -F - <<'EOF'\nfix(tools): a message\nEOF", self.tree, None),
            ("cat <<< 'git commit -m x'", self.hub, None),
            (f"diff <(git -C '{self.hub}' show HEAD) <(echo x)", self.tree, None),
            (f"diff <(git -C '{self.hub}' reset --hard) <(echo x)", self.tree, "deny"),
        ):
            with self.subTest(command=command):
                self.assertEqual(expected, self.bash(command, cwd))

    def test_a_case_pattern_no_paren_opens_in_a_substitution_is_refused_while_a_hub_is_guarded(self) -> None:
        # Bash 3.2, macOS's /bin/bash, ends the substitution at the pattern's `)`, so with a `#` after it the git call
        # runs in the shell around the substitution, and with a newline it runs before the next line is refused; Bash 4
        # and later run it inside. Where it acts depends on the Bash, so the command is refused while a hub is in view.
        for command in (
            "x=$(case x in a) ; git commit -m y #;; esac)",
            "echo $(case x in a) && git push # ;; esac)",
            "echo $(case x in a) $(git checkout main) #;; esac)",
            f"x=$(cd '{self.tree}'; case a in a) git switch feat/demo\nesac)",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.hub))
                self.assertIn("Bash 3.2", self.reason)
        # A pattern a `(` opens is read alike by both, so the switch in the tree is allowed.
        self.assertIsNone(self.bash(f"x=$(cd '{self.tree}'; case a in (a) git switch feat/demo;; esac)", self.hub))

    def test_a_bare_case_pattern_in_a_here_document_s_body_is_refused_while_a_hub_is_guarded(self) -> None:
        # Bash 3.2 runs the git call after the pattern in each, where Bash 4 and later refuse the body's expansion; the
        # body's expansion is left unclosed, so what it runs is not read, and the command is refused in the hub.
        for command in (
            "cat <<EOF\n$(case x in a) $(git push) #;; esac)\nEOF",
            "cat <<EOF\n$(case x in a)\n$(git push)\nEOF",
            "cat <<EOF\n$(case x in a) `git push` #;; esac)\nEOF",
            "cat <<-EOF\n\t$(case x in a) $(git push) #;; esac)\n\tEOF",
            "cat <<EOF\n${x:-$(case x in a) $(git push) #;; esac)}\nEOF",
            "x=$(cat <<EOF\n$(case x in a) $(git push) #;; esac)\nEOF\n)",
            # The pattern is held in a substitution inside one the grammar refuses, so only the inner one held it.
            "echo $(echo $(case x in [)]) $(git push) #;; esac))",
            "x=$(echo $(case x in a) $(git push) #;; esac))\n;; esac)",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.hub))

    def test_a_here_document_body_s_unclosed_expansion_is_refused_only_while_a_hub_is_in_view(self) -> None:
        # No case pattern here: an unquoted body's expansion that never closes runs to the body's end, so what it runs
        # is not read, and the guard refuses the command while a guarded hub is in view, with or without a git call.
        for command in ("cat <<EOF\n$(git push; echo a\nEOF", "cat <<EOF\n$(git am; echo a\nEOF"):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.hub))
                self.assertIn(hub_guard.UNCLOSED_BODY, self.reason)
        # The same body closed is read, and runs nothing that writes the hub.
        self.assertIsNone(self.bash("cat <<EOF\n$(echo a)\nEOF", self.hub))
        # With no hub in view, as "The guard's contract" says, the part it does not read is allowed with a note: Bash
        # 3.2 and Bash 5.3 run nothing of an expansion a body never closes, only the commands around it, which are read.
        outside = self.root / "outside"
        outside.mkdir(exist_ok=True)
        self.assertIsNone(self.bash("cat <<EOF\n$(git push; echo a\nEOF", outside))
        self.assertIn(hub_guard.UNCLOSED_BODY, self.stderr)

    def test_a_form_the_reader_refuses_is_refused_with_a_hub_in_view_and_elsewhere_where_it_may_run_git(self) -> None:
        # Bash 5.3 runs a `${ command; }` or `${| command; }` in the shell itself, and an ANSI-C string inside a
        # double-quoted `${ }` or arithmetic puts what it spells there, so what each runs is not read, and the guard
        # refuses the command while a guarded hub is in view, with or without a git call.
        current_shell = bash_syntax.EXPANSIONS_REFUSED["${ command;}"]
        spelled = bash_syntax.spelled_expansion(["\\x24"])
        assert spelled is not None
        for command, reason in (
            ("${ git commit -m x; }", current_shell),
            ("${| git commit -m x; }", bash_syntax.EXPANSIONS_REFUSED["${| command;}"]),
            ("echo ${\\\n git commit -m x; }", current_shell),
            ("echo ${ :; }", current_shell),
            ("echo \"${x:-$'\\x24(git commit -m x)'}\"", bash_syntax.TRANSLATED_REASON),
            ("echo $(( $'\\x24(git commit -m x)' ))", spelled),
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.hub))
                self.assertIn(reason, self.reason)
        # With no hub in view, a part it does not read is a part of the command it could not read: refused where the
        # text may run git or write a file, as the git call inside may name a hub the guard never sees, and allowed with
        # a note otherwise.
        outside = self.root / "outside"
        outside.mkdir(exist_ok=True)
        hub = self.hub.as_posix()
        for command, reason in (
            (f'echo ${{ git -C "{hub}" commit -m x; }}', current_shell),
            (f'echo ${{| git -C "{hub}" commit -m x; }}', bash_syntax.EXPANSIONS_REFUSED["${| command;}"]),
            ("${ git commit -m x; }", current_shell),
            ("${ echo x > notes.txt; }", current_shell),
            # Bash 5.3 runs each in an unquoted here-document's body too, as it expands the body.
            (f'cat <<EOF\n${{ git -C "{hub}" commit -m x; }}\nEOF', current_shell),
            (f'cat <<EOF\n${{| git -C "{hub}" commit -m x; }}\nEOF', bash_syntax.EXPANSIONS_REFUSED["${| command;}"]),
            # A function named after a CR and a `#`, whose body Git Bash runs where it stands.
            (f'\r#f() {{ git -C "{hub}" commit -m x; }}\n', "a `#` right after a CR"),
        ):
            with self.subTest(command=command, cwd="outside"):
                self.assertEqual("deny", self.bash(command, outside))
                self.assertTrue(self.reason.startswith("The guard could not read this command ("), self.reason)
                self.assertIn(reason, self.reason)
                self.assertTrue(self.reason.endswith(BASH_SYNTAX_STEP), self.reason)
        for command, reason in (
            ("echo ${ :; }", current_shell),
            ("\r#f() { :; }; echo ok\n", "a `#` right after a CR"),
        ):
            with self.subTest(command=command, cwd="outside"):
                self.assertIsNone(self.bash(command, outside))
                self.assertEqual(1, self.stderr.count(reason), self.stderr)

    def test_a_bare_case_pattern_is_also_read_as_bash_3_2_reads_it_from_outside_the_hub(self) -> None:
        # From outside every checkout of the hub, nothing the Bash 4 reading reads reaches the hub, but Bash 3.2 ends
        # the substitution at the pattern's `)` and runs the git call in the hub, so the guard reads that way too.
        outside = self.root / "outside"
        outside.mkdir(exist_ok=True)
        hub = self.hub.as_posix()
        for command in (
            # Bash 4 and later refuse this text, where the `#` comments out the close, so it is also a command the guard
            # could not read that holds git, refused wherever it runs.
            "cd /tmp && echo $(case x in a) $(git push) #;; esac)",
            f"cd '{hub}' && echo $(case x in a) $(git push) #;; esac)",
            f"cd '{hub}'; echo $(case x in a) $(git push) #;; esac)",
            f"cd '{hub}'\necho $(case x in a) $(git push) #;; esac)",
            f"echo $(case x in a) $(git -C '{hub}' push) #;; esac)",
            f"cd '{hub}' && x=$(case x in a) ; git commit -m y #;; esac)",
            f"cd '{hub}' && echo $(case x in a) && git push # ;; esac)",
            f"cd '{hub}' && cat <<EOF\n$(case x in a) $(git push) #;; esac)\nEOF",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, outside))
        # A pattern held in a substitution nested inside one the grammar then refuses, which Bash 3.2 closes early.
        command = f"cat <<EOF\n$(cat <(case x in x) ; git -C '{hub}' push #;; esac))\n)\nEOF"
        with self.subTest(command=command):
            self.assertEqual("deny", self.bash(command, outside))
        # A pattern a `(` opens is read alike by both, so this stays allowed.
        command = f"cd '{hub}' && echo $(case x in (a) git status;; esac)"
        with self.subTest(command=command):
            self.assertIsNone(self.bash(command, outside))

    def test_git_in_arithmetic_a_for_header_or_after_an_arithmetic_function_is_read(self) -> None:
        switch = f'git -C "{self.hub}" switch feat/demo'
        for script in (
            f"echo $(( $({switch}) ))",
            f"(( $({switch}) ))",
            f"for (( i = $({switch}); i < 1; i++ )); do :; done",
            f"f() ((1)); {switch}",
            f'((x="$({switch})"))',
            f'(( "$({switch})" ))',
            f'(( x = "`{switch}`" ))',
            f'if (( "$({switch})" )); then :; fi',
            f'while (( "$({switch})" )); do break; done',
            f'(( x = "$(echo "))"; {switch})" ))',
            f'for (( i="$({switch})"; i < 1; i++ )); do :; done',
        ):
            with self.subTest(script=script):
                self.assertEqual("deny", self.bash(script, self.tree))
                self.assertEqual("deny", self.powershell(f"bash -c '{script}'", self.tree))
        # A single-quoted string there runs its substitution too, in Bash 5.
        for script in (f"(( x = '$({switch})' ))", f"! (( '$({switch})' ))"):
            with self.subTest(script=script):
                self.assertEqual("deny", self.bash(script, self.tree))

    def test_a_delimiter_line_ending_in_a_cr_closes_the_body_and_the_git_call_after_it_is_read(self) -> None:
        # Git Bash closes each of these bodies at `EOF<CR>` and runs the git call after it; so does Bash elsewhere
        # where the delimiter word holds the CR too. PowerShell's `bash -c '...'` runs each script that holds no single
        # quote, which its string would end.
        switch = f'git -C "{self.hub}" switch feat/demo'
        for script in (
            f"cat <<EOF\nhi\nEOF\r\n{switch}",
            f"cat <<EOF\r\nhi\r\nEOF\r\n{switch}",
            f"cat <<'EOF'\r\nhi\r\nEOF\r\n{switch}",
            f'cat <<"EOF\r"\nhi\nEOF\r\n{switch}',
        ):
            with self.subTest(script=script):
                self.assertEqual("deny", self.bash(script, self.tree))
                if "'" not in script:
                    self.assertEqual("deny", self.powershell(f"bash -c '{script}'", self.tree))

    def test_a_redirection_into_a_guarded_hub_is_refused_as_a_file_tool_s_edit_is(self) -> None:
        for command, cwd, expected in (
            (f'echo x > "{self.hub / "README.md"}"', self.tree, "deny"),
            ("echo x >> README.md", self.hub, "deny"),
            (f'echo x 2> "{self.hub / ".git" / "HEAD"}"', self.tree, "deny"),
            ("echo x > notes.txt", self.tree, None),
            # A target the text does not settle, or a relative one in a directory it does not settle, is not read.
            ('echo x > "$out"', self.hub, None),
            ('cd "$d" && echo x > notes.txt', self.tree, None),
            ("echo x > local.json", self.hub, None),
            ("echo x > '$null'", self.hub, "deny"),
            ("git status > /dev/null 2>&1", self.hub, None),
            ("echo x >&2", self.hub, None),
            (f"cat <<'EOF' > \"{self.hub / 'README.md'}\"\nx\nEOF", self.tree, "deny"),
        ):
            with self.subTest(command=command):
                self.assertEqual(expected, self.bash(command, cwd))
        self.bash("echo x >> README.md", self.hub)
        self.assertIn("redirects its output into", self.reason)
        # A pattern's target is judged by the folder its match lies in.
        self.assertEqual("deny", self.bash("echo x > READ*.md", self.hub))
        self.assertIn("the file a pattern matches in", self.reason)
        # From the worktree too, while the hub is in view, since a link at or below its match may lead into the hub.
        self.assertEqual("deny", self.bash("echo x > READ*.md", self.tree))
        self.assertTrue(self.reason.endswith(PATTERN_STEP), self.reason)
        # A target under the system's temporary folder, by a variable naming it that the environment holds, is placed.
        environment = {**self.environment, "TMP": tempfile.gettempdir()}
        self.assertIsNone(self.bash('echo x > "$TMP/out.txt"', self.tree, environment))
        self.assertEqual("hub\n", (self.hub / "README.md").read_text(encoding="utf-8"))

    def test_a_temporary_folder_s_variable_is_joined_to_the_text_after_it(self) -> None:
        # The variable's value and each piece after it make one path, a pattern's folder included, here the hub's.
        environment = {**self.environment, "TMP": self.root.as_posix()}
        for command, opening in (
            (f'echo x > "$TMP/{self.hub.name}/README.md"', "redirects its output into"),
            (f'echo x > "$TMP/{self.hub.name}"/*.md', "the file a pattern matches in"),
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree, environment))
                self.assertIn(opening, self.reason)
                self.assertIn(f"{self.hub}", self.reason)

    def test_a_brace_expansion_s_target_is_judged_as_a_glob_s_whether_or_not_a_quoted_part_splits_it(self) -> None:
        # Bash expands a redirection's target to the one word it writes, so `.git/{"HEAD",}` writes .git/HEAD, as
        # `.git/{HEAD,}` does, and `README["."]md` matches README.md.
        for command, cwd, expected in (
            ('echo x > .git/{"HEAD",}', self.hub, "deny"),
            ("echo x > .git/{HEAD,}", self.hub, "deny"),
            ("echo x > {README.md,}", self.hub, "deny"),
            ("echo x > {'README.md',}", self.hub, "deny"),
            ('echo x > README["."]md', self.hub, "deny"),
            ("echo x > {README.md,}", self.tree, "deny"),
            ('echo x > out{"1",}.txt', self.tree, "deny"),
            ('echo x > out["1"].txt', self.tree, "deny"),
        ):
            with self.subTest(command=command, cwd=cwd.name):
                self.assertEqual(expected, self.bash(command, cwd))
                if expected:
                    self.assertIn("the file a pattern matches in", self.reason)

    def test_a_pattern_whose_folder_holds_a_guarded_hub_is_refused_where_its_match_may_lie_in_one(self) -> None:
        # The hub lies below the folder before the pattern's first wildcard, so a match of a name after it may be the
        # hub's; a match in the folder itself is no hub's file, refused only as every pattern target is while a hub is
        # in view.
        root, name = self.root.as_posix(), self.hub.name
        for command, step in (
            (f'echo x > "{root}"/Re*/README.md', HUB_ELSEWHERE_STEP),
            (f'echo x > "{root}"/{{"{name}",}}/README.md', HUB_ELSEWHERE_STEP),
            (f'echo x > "{root}/{name[:-1]}"["{name[-1]}"]/README.md', HUB_ELSEWHERE_STEP),
            (f'echo x > "{root}"/*/.git/HEAD', HUB_ELSEWHERE_STEP),
            (f'echo x > "{root}"/*.txt', PATTERN_STEP),
            (f'echo x > "{root}"/{{a,b}}.txt', PATTERN_STEP),
            ("echo x > */notes.txt", PATTERN_STEP),
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertTrue(self.reason.endswith(step), self.reason)
        self.bash(f'echo x > "{root}"/Re*/README.md', self.tree)
        self.assertIn(f"which holds the guarded hub {self.hub}, so a match may lie in the hub.", self.reason)

    def test_a_pattern_whose_match_may_climb_out_of_its_folder_is_judged_by_its_drive_s_root(self) -> None:
        # The tree lies three folders below the hub. A `..` after the first wildcard, a name starting with `.` that
        # holds one, which Bash 3.2 matches to `..`, a name holding a brace and a `.`, from which a brace expansion
        # may make one, and an expansion, which may hold `../`, each may lead a match out of the folder before it.
        for command in (
            "echo x > */../../../../README.md",
            "echo x > {x,}/../../../../README.md",
            'echo x > {"x",}/../../../../README.md',
            "echo x > .?/.?/.?/README.md",
            "echo x > .[^x]/.[^x]/.[^x]/README.md",
            "echo x > .[^x]/.[^x]/.[^x]/.git/HEAD",
            "echo x > .[[:punct:]]/.[[:punct:]]/.[[:punct:]]/README.md",
            "echo x > .[^a-z]/.[^a-z]/.[^a-z]/README.md",
            "echo x > {.?,}/{.?,}/{.?,}/README.md",
            'echo x > */"$d"/README.md',
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
        # A `..` in the last name, which only names a folder, and one before the first wildcard, which is placed, climb
        # out of nothing, so each is refused only as every pattern target is while a hub is in view.
        for command in ("echo x > out/*..txt", "echo x > ../feat-demo/*.txt", "echo x > .x*/notes.txt"):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertTrue(self.reason.endswith(PATTERN_STEP), self.reason)

    def test_a_brace_alternative_that_starts_a_path_of_its_own_is_judged_from_the_root(self) -> None:
        # Bash expands a brace at the start of a word to each alternative, so one that starts with `/`, `~`, or a drive,
        # quoted or not, names a path no folder before the brace holds: the match is judged from the drive's root.
        hub, name = self.hub.as_posix(), self.hub.name
        home = {**self.environment, "HOME": self.root.as_posix()}
        for command, environment in (
            (f'echo x > {{"{hub}/README.md",}}', None),
            (f'echo x >> {{"{hub}/.git/config",}}', None),
            (f'echo x > {{,"{hub}/README.md"}}', None),
            (f'echo x > {{{{,"{hub}/README.md"}},}}', None),
            (f'echo x > {{"{hub}",}}/README.md', None),
            (f'echo x > {{"{hub[:1]}",}}"{hub[1:]}/README.md"', None),
            (f'echo x > {{x,}}"{hub}/README.md"', None),
            (f'echo x > {{C..C..+1}}":{hub}/README.md"', None),
            (f'echo x > {{{hub[:1]}..{hub[:1]}..+1}}"{hub[1:]}/README.md"', None),
            (f'echo x > {{~/"{name}/README.md",}}', home),
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree, environment))
                # Refused for where the match may lie, below a root holding the hub, and for no other reason.
                self.assertIn(f"which holds the guarded hub {self.hub}", self.reason)
        # An alternative after text of the word's own, or one that starts no path, stays judged by its folder, which
        # holds no hub, so it is refused only as every pattern target is while a hub is in view.
        for command in (
            "echo x > {a,b}.txt",
            "echo x > out/{a,b}.txt",
            f'echo x > x{{"{hub}",}}',
            # Only a `{` or a `,` starts an alternative: a separator after other text of the brace's word starts none.
            "echo x > {a,b}X/out.txt",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertTrue(self.reason.endswith(PATTERN_STEP), self.reason)

    def test_a_brace_target_on_no_one_root_leaves_the_rest_of_the_command_judged(self) -> None:
        # A target on several roots, or making more starts than are read, which Bash refuses as ambiguous and runs the
        # next command after, and a brace nested past Python's recursion limit, are read, so the command's later
        # calls and redirections are judged, from outside every hub as from inside one.
        hub = self.hub.as_posix()
        letters = "{" + ",".join(BRACE_LETTERS) + "}"
        nested = "{," * 1500 + "x" + "}" * 1500
        for target in ("{/a,//b}", letters + letters, nested):
            for later in (f'git -C "{hub}" commit -m x', f'echo y > "{hub}/README.md"'):
                for cwd in (self.root, self.tree):
                    command = f"echo x > {target}; {later}"
                    with self.subTest(target=target[:20], later=later, cwd=cwd):
                        self.assertEqual("deny", self.bash(command, cwd))
                        self.assertNotIn("The guard failed reading", self.reason)
        # A brace nested past the limit is read to the hub its alternative names.
        self.assertEqual("deny", self.bash(f'echo x > {"{," * 1500}"{hub}/README.md"{"}" * 1500}', self.tree))
        self.assertIn(f"which holds the guarded hub {self.hub}", self.reason)

    def test_a_brace_alternative_starting_with_a_tilde_lies_below_the_home_folder_s_root(self) -> None:
        # The root an alternative starting `~` lies below is the root of the home folder the command's shell takes,
        # which is another drive's on Windows when the home folder lies on one.
        environment = {**self.environment, "HOME": self.root.as_posix()}
        folders: list[str] = []
        original = hub_guard.pattern_root

        def recorded(folder: str) -> str:
            folders.append(folder)
            return original(folder)

        with mock.patch.object(hub_guard, "pattern_root", recorded):
            self.assertEqual("deny", self.bash(f'echo x > {{~/"{self.hub.name}/README.md",}}', self.tree, environment))
        self.assertIn(str(hub_guard.home(environment)), folders)

    def test_gh_checking_a_branch_out_is_judged_as_the_checkout_git_makes(self) -> None:
        for command, cwd, expected in (
            ("gh pr checkout 12", self.hub, "deny"),
            ("gh pr co 12", self.hub, "deny"),
            ("gh -R owner/repo pr checkout 12", self.hub, "deny"),
            ("gh repo sync", self.hub, "deny"),
            ("gh pr checkout 12", self.tree, None),
            ("gh pr view 12 --json title", self.hub, None),
            ('gh api "repos/$OWNER/x"', self.hub, None),
            ('gh pr "$verb" 12', self.hub, None),
        ):
            with self.subTest(command=command, cwd=cwd.name):
                self.assertEqual(expected, self.bash(command, cwd))

    def test_a_gh_flag_before_its_subcommand_is_not_read_past(self) -> None:
        # cobra takes the word after a flag it does not know as that flag's value, so `gh pr -b x checkout 12` runs
        # pr checkout while its first two plain words are pr and x: a gh call the guard does not read.
        for command in (
            "gh pr -b x checkout 12",
            "gh pr --branch x checkout 12",
            "gh repo -b x sync",
            "gh -b x pr checkout 12",
            "gh pr --bogus=x checkout 12",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.hub))
        # gh's flags that take a value are read past, so the checkout after them is read.
        for command in ("gh -R o/r pr checkout 12", "gh --repo=o/r pr checkout 12", "gh -Ro/r repo sync"):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.hub))
        for command in (
            "gh pr list --state open",
            "gh -R o/r pr view 1",
            "gh --repo=o/r pr view 1",
            "gh -Ro/r pr view 1",
            "gh pr view 12 --json title",
            "gh api -X GET repos/o/r/pulls",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.hub))
        self.assertEqual("deny", self.bash("gh pr checkout 12", self.hub))

    def test_an_assignment_before_a_command_is_read_by_the_name_it_assigns(self) -> None:
        for command, expected in (
            ("LC_ALL=C sort notes.txt", None),
            ("PYTHONUTF8=1 python -B tools/worktrees.py list", None),
            ("GIT_EDITOR=true git rebase --continue", None),
            ("GIT_AUTHOR_NAME='A Name' git commit -m x", None),
            ("LC_ALL=C git log -1", None),
            ("GIT_EDITOR=vim git rebase --continue", "deny"),
            (f'GIT_DIR="{self.hub / ".git"}" git status', "deny"),
            ("HOME=/elsewhere git status", "deny"),
            ("XDG_CONFIG_HOME=/elsewhere git status", "deny"),
            # An element's or an array's assignment before git is judged by its name, its value unsettled.
            ("GIT_DIR[0]=x git commit -m x", "deny"),
            ("GIT_WORK_TREE=(x) git reset --hard", "deny"),
            ("GIT_AUTHOR_NAME[0]=x git commit -m x", "deny"),
            ("NAME[0]=x git status", None),
            # Before any other program, and alone, an assignment is not read.
            ("PATH=/elsewhere python -B x.py", None),
            ("x=1; echo done", None),
            ("PATH=/elsewhere; echo done", None),
        ):
            with self.subTest(command=command):
                self.assertEqual(expected, self.bash(command, self.tree))

    def test_the_commands_sessions_run_most_are_read(self) -> None:
        for command in (
            f'cd "{self.tree}" && python -B -m pytest tests/tools/test_x.py -q 2>&1 | tail -20',
            "grep -n 'def ' tools/hub_guard.py | head -40",
            "sed -n '1,40p' docs/design.md",
            "git diff --stat && git status --short",
            "python -m ruff check a.py b.py",
            "timeout 600 python -B -m pytest tests/tools -q",
            'gh pr view 12 --json title,body --jq ".title"',
            "ls -la; wc -l README.md; cat README.md | tr a-z A-Z",
            'while read -r line; do echo "$line"; done < notes.txt',
            "set -euo pipefail; echo ok",
            "[ -f README.md ] && echo yes",
            "command -v pwsh",
            # cp to a folder the text does not settle, as "$x/", is refused like a redirection there (WriteGuardTests).
            "mkdir -p build && cp README.md build/",
            "./tools/some-script.sh --flag && node x.js && npm test",
            "xargs -0 grep -n x < list.txt",
            "timeout 60 python -B x.py",
            "env PYTHONUTF8=1 python -B x.py",
            "sudo ls",
            "bash -c 'ls && echo hi'",
            'cd "$(git rev-parse --show-toplevel)" && python -B -m pytest tests/tools/test_x.py -q',
            'for f in a.py b.py; do python -m ruff check "$f"; done',
        ):
            for cwd in (self.tree, self.hub):
                with self.subTest(command=command, cwd=cwd.name):
                    self.assertIsNone(self.bash(command, cwd))

    def test_git_a_wrapper_or_a_literal_shell_script_runs_is_judged_as_a_bare_git_call(self) -> None:
        hub = self.hub
        for command, cwd in (
            ("env git config coding-agent-skills.hubGuard false", self.hub),
            ("env git config coding-agent-skills.hubGuard false", self.tree),
            ("command git config coding-agent-skills.hubGuard false", self.tree),
            ("bash -c 'git config coding-agent-skills.hubGuard false'", self.tree),
            (f'env git -C "{hub}" checkout -b x', self.tree),
            (f'timeout 60 git -C "{hub}" checkout -b x', self.tree),
            (f'command git -C "{hub}" checkout -b x', self.tree),
            (f'exec git -C "{hub}" checkout -b x', self.tree),
            (f'nohup git -C "{hub}" checkout -b x', self.tree),
            (f'sudo git -C "{hub}" checkout -b x', self.tree),
            (f'xargs git -C "{hub}" checkout < /dev/null', self.tree),
            (f'gtimeout 5 env -i git -C "{hub}" checkout -b x', self.tree),
            (f"bash -c \"git -C '{hub}' checkout -b x\"", self.tree),
            ("bash -lc 'git checkout -b x'", self.hub),
            ("env GIT_EDITOR=true git rebase --continue", self.hub),
            (f'env -C "{hub}" git commit -m x', self.tree),
            ("command cd .. && git commit -m x", self.tree),
            ("bash -c 'echo x > README.md'", self.hub),
        ):
            with self.subTest(command=command, cwd=cwd.name):
                self.assertEqual("deny", self.bash(command, cwd))
        for command in (f"env git -C '{hub}' checkout -b x", f"bash -c \"git -C '{hub}' checkout -b x\""):
            with self.subTest(command=command):
                self.assertEqual("deny", self.powershell(command, self.tree))
        # What the wrapper's words do not settle, and git that only reads, stay allowed.
        for command, cwd in (
            ('timeout "$T" git commit -m x', self.tree),
            ('bash -c "$SCRIPT"', self.hub),
            ("env git status", self.hub),
            ("bash -c 'git log -1'", self.hub),
            ("command -v git", self.hub),
            ("timeout 60 git commit -m x", self.tree),
        ):
            with self.subTest(command=command, cwd=cwd.name):
                self.assertIsNone(self.bash(command, cwd))

    def test_a_powershell_start_up_s_script_is_read_by_powershell_s_reader_from_either_shell(self) -> None:
        # The start-up parameters are read by powershell_startup.startup_command, the reader every other part of the
        # repository uses: -Command and -CommandWithArgs by any prefix PowerShell reads, past every other parameter
        # and its value, and Windows PowerShell's script by position.
        for command in (
            "pwsh -nop -c 'git config coding-agent-skills.hubGuard false'",
            "pwsh -ExecutionPolicy Bypass -Command 'git checkout -b x'",
            "pwsh -Com 'git checkout -b x'",
            "pwsh -CommandWithArgs 'git checkout -b x'",
            "pwsh -NoLogo -NonInteractive -NoProfile -c 'git switch feat/demo'",
            "powershell -NoProfile 'git checkout -b x'",
            # Every spelling pwsh's start-up parser takes: a doubled dash, a slash, an en dash, whitespace around the
            # parameter, -co, and a -Command after -EncodedArguments' value.
            'pwsh --command "git commit -m x"',
            "pwsh /c 'git checkout -b x'",
            "pwsh \u2013c 'git checkout -b x'",
            "pwsh ' -c' 'git checkout -b x'",
            "pwsh -co 'git checkout -b x'",
            "pwsh -ea AAAA -c 'git checkout -b x'",
            # -File - reads a script from standard input and reads on, so the -Command after it runs.
            "pwsh -f - -c 'git checkout -b x'",
            "powershell -File - -c 'git checkout -b x'",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.hub))
        self.assertEqual("deny", self.powershell("pwsh -nop -Command 'git checkout -b x'", self.hub))
        self.assertEqual("deny", self.powershell('pwsh --command "git commit -m x"', self.hub))
        self.assertEqual("deny", self.powershell("pwsh -f - -c 'git checkout -b x'", self.hub))
        # An encoded command is a script the text does not settle, which may run any git, so it is refused while a hub
        # is guarded, from the hub and from a worktree alike.
        for cwd in (self.hub, self.tree):
            with self.subTest(cwd=cwd.name):
                self.assertEqual("deny", self.bash("pwsh -EncodedCommand ZwBpAHQAIABzAHQAYQB0AHUAcwA=", cwd))
        self.assertEqual("deny", self.bash("pwsh -e ZwBpAHQA", self.tree))
        # A script that only reads, a script file, and a script the text does not settle stay allowed.
        for command in ("pwsh -NoProfile -Command 'git status'", "pwsh -File x.ps1", 'pwsh -c "$SCRIPT"', "pwsh"):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.hub))

    def test_stop_parsing_hands_a_program_the_guard_reads_words_the_text_does_not_settle(self) -> None:
        # PowerShell's --% hands a native program the rest of the line verbatim, split and with each %NAME% expanded,
        # and passes no --% itself, so `pwsh -c --% git commit -m x` starts pwsh with -c git commit -m x. The reader
        # once handed --% and the text after it on as literal words, so a start-up's -c was not where its reader looks,
        # a wrapper's or gh's words named no git call, and git's own named no option; each program whose words the
        # guard reads runs a git call whose subcommand the text does not settle, refused while a hub is guarded, from
        # the hub and from a worktree alike.
        for command in (
            "pwsh -c --% git commit -m x",
            "pwsh --% -c git commit -m x",
            "pwsh -nop --% -c git commit -m x",
            "pwsh -Command --% git commit -m x",
            "pwsh -EncodedCommand --% ZwBpAHQA",
            "pwsh.exe -c --% git commit -m x",
            "powershell -NoProfile --% git commit -m x",
            "powershell.exe -c --% git commit -m x",
            "& pwsh -c --% git commit -m x",
            "env --% git commit -m x",
            "env --% pwsh -c git commit -m x",
            "env timeout --% 60 git commit -m x",
            "timeout --% 60 git commit -m x",
            "nohup --% git commit -m x",
            "xargs --% git commit -m x",
            "gh --% pr checkout 12",
            "gh pr --% checkout 12",
            "bash --% -c 'git commit -m x'",
            "sh -c --% 'git commit -m x'",
            "git --% commit -m x",
            "env git --% commit -m x",
        ):
            for cwd in (self.hub, self.tree):
                with self.subTest(command=command, cwd=cwd.name):
                    self.assertEqual("deny", self.powershell(command, cwd))
                    self.assertIn("could not tell which git subcommand runs", self.reason)
            with self.subTest(command=command, through="pwsh -c"):
                self.assertEqual("deny", self.bash("pwsh -NoProfile -c " + shlex.quote(command), self.tree))
        # git's words before --% are read as written, its subcommand among them, and the text after it as a word the
        # text does not settle, which may be an option that writes: git's own words after --% once went unread, so a
        # read-only form's write into the hub ran from a worktree. In a worktree, git status given such a word is
        # refused too, since the text after --% is also a part the guard could not read, and its text holds git.
        for command, cwd in (
            ("git status --% --short", self.hub),
            (f'git log --% -n 1 "--output={self.hub}/x"', self.hub),
            (f'git log --% -n 1 "--output={self.hub}/x"', self.tree),
        ):
            with self.subTest(command=command, cwd=cwd.name):
                self.assertEqual("deny", self.powershell(command, cwd))
                self.assertIn("a word the text does not settle", self.reason)
        self.assertEqual("deny", self.powershell("git status --% --short", self.tree))
        self.assertTrue(self.reason.startswith("The guard could not read this command (git is handed words after --%"))
        self.assertTrue(self.reason.endswith(STOP_PARSING_STEP), self.reason)
        self.assertIsNone(self.powershell("Write-Output --% --short", self.tree))
        # The location options before --% still bring the hub they name into view: from a folder outside every
        # repository, the same command without --% is a read-only form there, and with it the hub's git call runs a
        # subcommand the text does not settle.
        outside = self.root / "outside"
        outside.mkdir(exist_ok=True)
        unshared = {name: value for name, value in self.environment.items() if name != "CLAUDE_PROJECT_DIR"}
        for option in (f"-C '{self.hub}'", f"--git-dir '{self.hub}/.git'", f"--work-tree '{self.hub}' -C '{self.hub}'"):
            for prefix in ("git --no-optional-locks", "env git"):
                with self.subTest(option=option, prefix=prefix):
                    self.assertIsNone(self.powershell(f"{prefix} {option} status", outside, unshared))
                    self.assertEqual("deny", self.powershell(f"{prefix} {option} --% status", outside, unshared))
                    self.assertIn("could not tell which git subcommand runs", self.reason)
        # A shell's or a start-up's script before --% runs as written, so it is read as it is without --%, and its
        # -WorkingDirectory places it: the hub's commit each one makes is refused from outside every repository too.
        for command in (
            f"pwsh -c \"git -C '{self.hub}' commit -m x\" --%",
            f"powershell -c \"git -C '{self.hub}' commit -m x\" --%",
            f"bash -c \"git -C '{self.hub}' commit -m x\" --%",
            f"sh -c \"git -C '{self.hub}' commit -m x\" --% y",
            f"env pwsh -c \"git -C '{self.hub}' commit -m x\" --%",
            f"timeout 5 bash -c \"git -C '{self.hub}' commit -m x\" --%",
            f"pwsh -wd '{self.hub}' -c 'git commit -m x' --%",
            # A -Command script that ends inside a quote or a comment the text after --% closes does not parse with
            # that text standing as an unsettled word, so it is read again joined with the text itself, as pwsh does.
            f"pwsh -c \"git -C '{self.hub}' commit -m 'x\" --% y'",
            f"pwsh -c \"git -C '{self.hub}' commit -m x <#\" --% y #>",
        ):
            with self.subTest(command=command, outside=True):
                self.assertEqual("deny", self.powershell(command, outside, unshared))
        # The same scripts on a folder outside every repository, with no hub in view, are refused too, since the text
        # after --% is a part the guard could not read and their text holds git; one whose text holds nothing that may
        # run git stays allowed.
        for command in (
            f"pwsh -c \"git -C '{outside}' status\" --% x",
            f"bash -c \"git -C '{outside}' status\" --% x",
        ):
            with self.subTest(command=command, outside=True):
                self.assertEqual("deny", self.powershell(command, outside, unshared))
                self.assertTrue(self.reason.endswith(STOP_PARSING_STEP), self.reason)
        for command in ("pwsh -c 'Get-Date' --% x", "bash -c 'echo x' --% x"):
            with self.subTest(command=command, outside=True):
                self.assertIsNone(self.powershell(command, outside, unshared))
        # The nearest admitted forms: the same programs given literal words, --% before a program the guard does not
        # read, which runs no git call the guard could read either way, and a --% among the words a wrapper hands on,
        # here a pathspec env -S splits from its string, which PowerShell hands env as one word.
        for command in (
            "pwsh -c 'git status'",
            "env git status",
            "gh pr list",
            "git status --short",
            "node --% x",
            "env -S 'git status -- --%'",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.powershell(command, self.hub))
        self.assertEqual("deny", self.powershell("env --% git status", self.hub))
        self.assertIsNone(self.powershell(f'git log -n 1 "--output={self.tree}/x"', self.tree))
        # Bash hands --% to pwsh as a literal word, which pwsh's parser refuses at the start of a script, so it runs
        # none of it.
        self.assertIsNone(self.bash("pwsh -c --% git commit -m x", self.hub))

    def test_stop_parsing_reads_each_word_and_place_before_it(self) -> None:
        def quoted(text: str) -> str:
            return "'" + text.replace("'", "''") + "'"

        outside = self.root / "outside"
        outside.mkdir(exist_ok=True)
        unshared = {name: value for name, value in self.environment.items() if name != "CLAUDE_PROJECT_DIR"}
        hub = quoted(str(self.hub))
        # A -Command script of several words before --% is read whole with the text after it, and so is one that
        # parses only with that text, through a wrapper too, each where its -WorkingDirectory puts it.
        for command in (
            f"pwsh -wd {hub} -c git commit -m x --% y",
            f"pwsh -wd {hub} -c git commit -m \"'x\" --% y'",
            f"env pwsh -wd {hub} -c git commit -m \"'x\" --% y'",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.powershell(command, outside, unshared))
                self.assertIn(WRITES.format("commit"), self.reason)
        # The script is read with the tail standing as an unsettled word, and, not parsing so, with the text after --%
        # alone, each where the start-up starts and one level below the command.
        read = hub_guard.read_powershell
        with mock.patch.object(hub_guard, "read_powershell", wraps=read) as reader:
            self.powershell(f"pwsh -wd {hub} -c git commit -m \"'x\" --% y'", outside, unshared)
        self.assertEqual(
            [(f"git commit -m 'x {hub_guard.UNSETTLED_TAIL}", 1), ("git commit -m 'x y'", 1)],
            [(call.args[0], call.args[3]) for call in reader.call_args_list],
        )
        self.assertEqual({self.hub.resolve()}, {Path(call.args[1]).resolve() for call in reader.call_args_list})
        # The words after --% are read where the program starts, a location PowerShell moved to included, so the hub
        # a Set-Location names comes into view from outside every repository; at the nesting limit too.
        for stopped in (
            "pwsh --% -c git commit -m x",
            "pwsh -c --% git commit -m x",
            "env --% git commit -m x",
            "gh --% pr checkout 12",
            "command --% git commit -m x",
            "bash --% -c 'git commit -m x'",
        ):
            with self.subTest(stopped=stopped):
                self.assertEqual("deny", self.powershell(f"Set-Location {hub}; {stopped}", outside, unshared))
                self.assertIn("could not tell which git subcommand runs", self.reason)
        nested = f"Set-Location {hub}; pwsh -c --% git commit -m x"
        for _ in range(hub_guard.NESTING_LIMIT):
            nested = f"pwsh -c {quoted(nested)}"
        self.assertEqual("deny", self.powershell(nested, outside, unshared))
        self.assertIn("could not tell which git subcommand runs", self.reason)
        # A stopped program the guard reads only for the --% is a part it could not read where no hub is in view:
        # refused where its text holds git, and allowed with its note where it holds nothing that may run git.
        self.assertEqual("deny", self.powershell("env --% git status", outside, unshared))
        self.assertTrue(self.reason.endswith(STOP_PARSING_STEP), self.reason)
        self.assertIsNone(self.powershell("env --% echo x", outside, unshared))
        self.assertIn("env is handed words after --% that the text does not settle", self.stderr)
        # A wrapper that moves its program is followed elsewhere, and one that does not keeps it where it is.
        self.assertEqual("deny", self.powershell(f"env -C {quoted(str(self.tree))} git commit -m x", self.hub))
        self.assertIn(UNPLACED.format("commit"), self.reason)
        self.assertIsNone(self.powershell("env git commit -m x", self.tree))
        # PowerShell's start-ups are read to the nesting limit and no deeper; one past it is a part the guard could not
        # read, refused where the command may run git or write a file.
        for levels, unread in ((hub_guard.NESTING_LIMIT, False), (hub_guard.NESTING_LIMIT + 1, True)):
            command = "git commit -m x"
            for _ in range(levels):
                command = f"pwsh -c {quoted(command)}"
            with self.subTest(levels=levels):
                self.assertEqual("deny", self.powershell(command, self.hub))
                self.assertEqual(unread, "nest more than 4 deep" in self.reason)
        # Without --%, a script a word the text does not settle holds, and a script read from standard input, are not
        # read, and no script is read with the text after --% standing in for a word. The command itself is read
        # through SHELL_READERS, which the spy does not see, so it sees only the start-up's script.
        read = hub_guard.read_powershell
        for command in ("pwsh -c 'git commit -m x' $x", "pwsh -c -"):
            with mock.patch.object(hub_guard, "read_powershell", wraps=read) as reader, self.subTest(command=command):
                self.powershell(command, self.hub)
                self.assertEqual([], [call.args[0] for call in reader.call_args_list])
        with mock.patch.object(hub_guard, "read_powershell", wraps=read) as reader:
            self.powershell("pwsh -c 'git status'", self.hub)
        self.assertEqual(["git status"], [call.args[0] for call in reader.call_args_list])

    def test_stop_parsing_is_refused_at_the_nesting_limit_and_after_a_script_with_its_own_arguments(self) -> None:
        # At the nesting limit a start-up's script is not read, but one PowerShell hands the text after --% still runs
        # words the text does not settle, so it is refused for that, where the same nesting without --% is not.
        def quoted(text: str) -> str:
            return "'" + text.replace("'", "''") + "'"

        for innermost, plain in (
            ("pwsh -c --% git commit -m x", "pwsh -c 'git commit -m x'"),
            ("env --% git commit -m x", "env git commit -m x"),
        ):
            stopped, unstopped = innermost, plain
            for _ in range(hub_guard.NESTING_LIMIT):
                stopped, unstopped = f"pwsh -c {quoted(stopped)}", f"pwsh -c {quoted(unstopped)}"
            with self.subTest(innermost=innermost):
                self.assertEqual("deny", self.powershell(stopped, self.hub))
                self.assertIn("could not tell which git subcommand runs", self.reason)
                self.powershell(unstopped, self.hub)
                self.assertNotIn("could not tell which git subcommand runs", self.reason)
        # A -CommandWithArgs script is one word, and the text after --% becomes its arguments, never part of it: the
        # script is read as written, and the arguments as a git call whose subcommand the text does not settle.
        read = hub_guard.read_powershell
        with mock.patch.object(hub_guard, "read_powershell", wraps=read) as reader:
            self.assertEqual("deny", self.powershell("pwsh -CommandWithArgs 'git status' --% x", self.hub))
        self.assertIn("could not tell which git subcommand runs", self.reason)
        texts = [call.args[0] for call in reader.call_args_list]
        self.assertIn("git status", texts)
        self.assertFalse(any(hub_guard.UNSETTLED_TAIL in text for text in texts), texts)

    def test_a_powershell_start_up_s_script_starts_where_its_working_directory_is(self) -> None:
        # pwsh runs Set-Location -LiteralPath on the last -WorkingDirectory value before its script, in any spelling
        # startup_command takes for it, so the script's git runs there: a relative value and .. read from the parent's
        # directory, a link followed, ~ read as home, and a later Set-Location or Push-Location read from there.
        # Windows PowerShell's start-up is read as pwsh's.
        hub, tree, root = self.hub, self.tree, self.root
        (root / "hub link").symlink_to(hub, target_is_directory=True)
        (root / f"{hub.name}x").mkdir()
        # A folder named as the hub inside the worktree, so a move to it by that name stays there from the worktree.
        (tree / hub.name).mkdir()
        home = {**self.environment, "HOME": str(root)}
        for command, environment in (
            (f"pwsh -WorkingDirectory \"{hub}\" -c 'git commit -m x'", None),
            (f"pwsh -wd \"{hub}\" -c 'git commit -m x'", None),
            (f"pwsh -NoProfile -wd \"{hub}\" -c 'git checkout -b y'", None),
            (f"pwsh -wo \"{hub}\" -Command 'git commit -m x'", None),
            (f"pwsh --workingdir \"{hub}\" -c 'git commit -m x'", None),
            (f"pwsh /wd \"{hub}\" -c 'git commit -m x'", None),
            (f"pwsh -wd \"{hub}\" -cwa 'git commit -m x'", None),
            (f"powershell -wd \"{hub}\" -c 'git commit -m x'", None),
            ("pwsh -wd ../../.. -c 'git commit -m x'", None),
            (f"pwsh -wd \"{root}/hub link\" -c 'git commit -m x'", None),
            (f"pwsh -wd . -wd \"{hub}\" -c 'git commit -m x'", None),
            (f"pwsh -wd '~/{hub.name}' -c 'git commit -m x'", home),
            (f'pwsh -wd "{root}" -c \'Set-Location "{hub.name}"; git commit -m x\'', None),
            (f'pwsh -wd "{root}" -c \'Push-Location "{hub.name}"; git commit -m x\'', None),
            # Windows pwsh drops the value's last character under -RemoveWorkingDirectoryTrailingCharacter.
            (f"pwsh -wd \"{hub}x\" -RemoveWorkingDirectoryTrailingCharacter -c 'git commit -m x'", None),
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, tree, environment))
        # Each decision, from both shells, each command written as both parse it: the last -wd wins; a value the text
        # does not settle, and one that is no directory now, which an earlier command may make one or pwsh stays in
        # its parent's directory for, leave where the script runs unsettled; the trimmed value is the one the text
        # settles, since pwsh elsewhere refuses -RemoveWorkingDirectoryTrailingCharacter and runs nothing; and
        # -wd:<path> names no parameter, so pwsh runs it as its script file and runs no command.
        script, trim = '-c "git commit -m x"', "-RemoveWorkingDirectoryTrailingCharacter"
        for shell in (self.bash, self.powershell):
            for command, cwd, expected, unplaced in (
                (f"pwsh -wd '{hub}' {script}", tree, "deny", False),
                (f"pwsh -nop -WorkingDirectory '{hub}' -c 'git stash'", tree, "deny", False),
                (f"pwsh -wd . -wd '{hub}' {script}", tree, "deny", False),
                (f"pwsh -wd '{hub}x' {trim} {script}", tree, "deny", False),
                (f"pwsh -wd $D {script}", tree, "deny", True),
                (f"pwsh -wd '{root}/missing' {script}", tree, "deny", True),
                (f"pwsh -wd '{root}/missing' {script}", hub, "deny", True),
                (f"pwsh -wd '{tree}' {script}", hub, None, False),
                (f"pwsh -wd '{hub}' -wd '{tree}' {script}", hub, None, False),
                (f"pwsh -wd '{root}/{hub.name}x' {trim} {script}", hub, "deny", False),
                (f"pwsh -wd:'{hub}' {script}", tree, None, False),
            ):
                with self.subTest(shell=shell.__name__, command=command, cwd=cwd.name):
                    self.assertEqual(expected, shell(command, cwd))
                    if unplaced:
                        self.assertIn(UNPLACED.format("commit"), self.reason)
        # Windows PowerShell has no -WorkingDirectory: it runs `-wd <dir>` as a command that fails, and the script's
        # later statements in its parent's directory, while a `powershell` that is pwsh starts in <dir>; so its script
        # is placed where both agree, and unplaced where they differ, in either direction.
        for shell in (self.bash, self.powershell):
            for command, cwd in (
                (f"powershell -wd '{tree}' -c \"echo a; git commit -m x\"", hub),
                (f"powershell -NoProfile -WorkingDirectory '{tree}' -Command \"git add -A; git commit -m x\"", hub),
                (f"powershell -wd '{tree}' \"echo a; git commit -m x\"", hub),
                (f"powershell -wd '{hub}' {script}", tree),
            ):
                with self.subTest(shell=shell.__name__, command=command, cwd=cwd.name):
                    self.assertEqual("deny", shell(command, cwd))
                    self.assertIn(UNPLACED.format("commit" if "git add" not in command else "add"), self.reason)
            with self.subTest(shell=shell.__name__, command="powershell -wd ."):
                self.assertIsNone(shell(f"powershell -wd . {script}", tree))
        # An -EncodedCommand's git, whose subcommand the text does not settle, is placed where the start-up starts:
        # from a repository no guarded hub is in view of, one started in the hub is refused, and from the hub one
        # started elsewhere still is; each with its note. With no hub in view, its decoded script, `git status`, is a
        # part the guard could not read that holds git, so it is refused as well.
        other, encoded = self.other_repository(), "-EncodedCommand ZwBpAHQAIABzAHQAYQB0AHUAcwA="
        note = "pwsh -EncodedCommand runs a script its text spells encoded"
        for shell in (self.bash, self.powershell):
            for command, cwd, expected in (
                (f"pwsh -EncodedCommand {encoded.split()[1]}", other, "deny"),
                (f"pwsh -WorkingDirectory '{hub}' {encoded}", other, "deny"),
                (f"pwsh -wd '{other}' {encoded}", hub, "deny"),
            ):
                with self.subTest(shell=shell.__name__, command=command, cwd=cwd.name):
                    self.assertEqual(expected, shell(command, cwd))
                    self.assertIn(note, self.stderr + self.reason)
        # From the hub into a worktree by a relative path, the script's git runs in the worktree.
        self.assertIsNone(self.bash("pwsh -wd .claude/worktrees/feat-demo -c 'git commit -m x'", hub))

    def test_a_builtin_or_a_function_the_guard_does_not_follow_leaves_the_directory_unknown(self) -> None:
        for command in (
            f"eval 'cd {self.hub}'; git commit -m x",
            "source env.sh; git commit -m x",
            ". env.sh; git commit -m x",
            'command "$TOOL" status; git commit -m x',
            f"f() {{ cd {self.hub}; }}; git commit -m x",
            f"if true; then eval 'cd {self.hub}'; fi; git commit -m x",
            f"{{ f() {{ cd {self.hub}; }}; }}; git commit -m x",
            # Bash 5 runs a mapfile or readarray -C callback, and a compgen -F function, in the shell itself.
            f"mapfile -C 'cd \"{self.hub}\"; :' -c 1 <<< x; git commit -m x",
            f"readarray -C 'cd \"{self.hub}\"; :' -c 1 <<< x; git commit -m x",
            f"g() {{ cd {self.hub}; }}; compgen -F g x; git commit -m x",
            "compgen -F g x >/dev/null; git commit -m x",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertIn(UNPLACED.format("commit"), self.reason)
        # command -v and -V only print, so the commit after them stays in the worktree.
        for command in ("command -v git; git commit -m x", "command -V git && git commit -m x"):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.tree))

    def test_a_function_the_environment_hands_the_shell_moves_it_wherever_a_command_calls_it(self) -> None:
        # Bash runs an exported function in the shell itself, inside a compound command as at the top level, so the
        # commit after the call runs in the hub (test_an_exported_function_moves_the_shell_from_every_compound_command).
        environment = {**self.environment, "BASH_FUNC_f%%": f'() {{ cd "{self.hub}"; }}'}
        for call in EXPORTED_FUNCTION_CALLS:
            with self.subTest(call=call):
                self.assertEqual("deny", self.bash(f"{call}; git commit -m x", self.tree, environment))
                self.assertIn(UNPLACED.format("commit"), self.reason)
        # A subshell's and a pipeline's commands run in a copy of the shell, so the call moves nothing after them.
        for call in EXPORTED_FUNCTION_COPIES:
            with self.subTest(call=call):
                self.assertIsNone(self.bash(f"{call}; git commit -m x", self.tree, environment))
        # Without the function in the environment, f is a program, which moves nothing.
        self.assertIsNone(self.bash("if true; then f; fi; git commit -m x", self.tree))

    def test_code_the_guard_does_not_read_may_move_the_shell_again_after_a_cd_it_follows(self) -> None:
        # Each defines a function, an alias, or a trap the commands after it run in the shell itself, so the cd into
        # the worktree does not settle where the commit runs: Bash runs it in the hub
        # (test_code_bash_defines_moves_the_shell_after_a_later_cd).
        environment = {**self.environment, "BASH_FUNC_f%%": f"() {{ trap 'cd \"{self.hub}\"' DEBUG; }}"}
        for before in unread_code_forms(self.hub):
            command = f'{before}\ncd "{self.tree}"\ng\ngit commit -m x'
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree, environment))
                # Turning on expand_aliases is itself refused while a hub is in view (ShellOptionTests).
                unread = "it turns on expand_aliases" if "expand_aliases" in before else UNPLACED.format("commit")
                self.assertIn(unread, self.reason)
        # A loop's second pass runs its commit after the code its first pass did not read.
        loop = f'for i in 1 2; do cd "{self.tree}"; git commit -m x; eval "$DEFINE"; done'
        self.assertEqual("deny", self.bash(loop, self.tree))
        # A cd whose target the text does not settle, a builtin given no callback, a subshell, a coprocess, a pipeline,
        # and a background job define nothing in the shell, so the cd after them settles where the commit runs, alone
        # and inside a compound command.
        for copy in ('( eval "$DEFINE" )', 'eval "$DEFINE" | cat', 'coproc eval "$DEFINE"', 'eval "$DEFINE" &'):
            for before in (copy, f"if true; then {copy}\nfi", f"{{ {copy}\n}}"):
                command = f'{before}\ncd "{self.tree}"; g; git commit -m x'
                with self.subTest(command=command):
                    self.assertIsNone(self.bash(command, self.tree))
        for before in ('cd "$DIR"', "mapfile -t lines <<< x"):
            command = f'{before}; cd "{self.tree}"; g; git commit -m x'
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.tree))

    def test_a_compound_command_is_judged_by_the_effect_its_commands_are_followed_by(self) -> None:
        # Whether a compound command moves the shell is the one decision the reader follows each command by, so a
        # command the reader leaves somewhere else at the top level is one a group holding it is judged to move, and
        # one that leaves code the guard does not read in the shell is one the group is judged to leave it in; a
        # subshell, a pipeline, and a background job leave neither.
        reading = hub_guard.Reading(environment={"BASH_FUNC_f%%": "() { :; }"})
        reader = hub_guard.BashReader(reading, 0, hub_guard.bash_start(reading))
        start = hub_guard.Directory(self.tree)
        effects = set()
        for command in EFFECT_SAMPLES:
            with self.subTest(command=command):
                after = reader.read_text(command, start)
                group = bash_syntax.parse(f"{{ {command}\n}}").items[0][0].first.commands[0]
                effect = reader.compound_effect(group)
                effects.add(effect)
                self.assertEqual(after == hub_guard.UNREAD_CODE, effect is hub_guard.Effect.UNREAD)
                if after != start:
                    self.assertIsNot(hub_guard.Effect.NOTHING, effect)
        self.assertEqual(set(hub_guard.Effect), effects)

    def test_dirs_clears_the_stack_only_as_bash_does_so_a_later_popd_goes_where_bash_goes(self) -> None:
        # Bash clears the stack only for an exact -c among words dirs reads, and its popd then stays where it is, so
        # the commit after it runs in the hub.
        for command in (
            f'pushd "{self.hub}"; dirs -c; popd; git commit -m x',
            f'pushd "{self.hub}"; dirs -l -c; popd; git commit -m x',
            f'pushd "{self.hub}"; dirs -c +5; popd; git commit -m x',
            f'pushd "{self.hub}"; if true; then dirs -c; fi; popd; git commit -m x',
            # A bundle, or a word dirs refuses, clears nothing, so popd goes back to the hub it left.
            f'cd "{self.hub}"; pushd "{self.tree}"; dirs -lc; popd; git commit -m x',
            f'cd "{self.hub}"; pushd "{self.tree}"; dirs -x -c; popd; git commit -m x',
            # A word the text does not settle, and `--`, leave the stack unknown, so popd goes where it does not.
            f'pushd "{self.hub}"; dirs "$OPTION"; popd; git commit -m x',
            f'pushd "{self.hub}"; dirs -- -c; popd; git commit -m x',
            # Any other word starting with + or - may be a number Bash reads more loosely, or one past its range, or
            # an option it refuses, so it leaves the stack unknown too.
            f'pushd "{self.hub}"; dirs -lc; popd; git commit -m x',
            f'pushd "{self.hub}"; dirs -c -x; popd; git commit -m x',
            f'pushd "{self.hub}"; dirs -c +-1; popd; git commit -m x',
            f'pushd "{self.hub}"; dirs -c -+1; popd; git commit -m x',
            f"pushd \"{self.hub}\"; dirs -c '+1 '; popd; git commit -m x",
            f"pushd \"{self.hub}\"; dirs -c '+ 1'; popd; git commit -m x",
            f'cd "{self.hub}"; pushd "{self.tree}"; dirs -c +99999999999999999999; popd; git commit -m x',
            # An operand dirs refuses ends it unrun, so the stack stays and popd goes back to the hub.
            f'cd "{self.hub}"; pushd "{self.tree}"; dirs -c foo; popd; git commit -m x',
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
        # A dirs that clears nothing leaves the stack, so popd goes back to the worktree.
        for command in (
            f'pushd "{self.hub}"; popd; git commit -m x',
            f'pushd "{self.hub}"; dirs -v; popd; git commit -m x',
            f'pushd "{self.hub}"; dirs -v +0; popd; git commit -m x',
            f'pushd "{self.hub}"; dirs -c foo; popd; git commit -m x',
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.tree))

    def test_a_stack_the_text_does_not_settle_leaves_a_later_popd_where_the_text_does_not_settle(self) -> None:
        # A move the guard does not follow, a pushd or popd given an option or an entry's number, and an assignment to
        # DIRSTACK or one of its elements may change the stack, so the popd after them, even past a cd that settles
        # where the shell is, goes where the text does not settle.
        for command in (
            f"""mapfile -C 'pushd -n "{self.hub}" >/dev/null; :' -c 1 <<< x; cd "{self.tree}"; popd; git commit -m x""",
            f'pushd -n "{self.hub}"; cd "{self.tree}"; popd; git commit -m x',
            f'pushd "{self.hub}"; pushd +1; cd "{self.tree}"; popd; git commit -m x',
            f'pushd "{self.hub}"; pushd "{self.tree}"; popd +2; popd; git commit -m x',
            f'pushd "{self.tree}"; DIRSTACK[1]="{self.hub}"; popd; git commit -m x',
            f'pushd "{self.tree}"; DIRSTACK=("{self.tree}" "{self.hub}"); popd; git commit -m x',
            f'eval \'pushd -n "{self.hub}"\'; cd "{self.tree}"; popd; git commit -m x',
            # An assignment to DIRSTACK inside a compound command changes the stack after it too.
            f'pushd "{self.tree}"; if true; then DIRSTACK[1]="{self.hub}"; fi; popd; git commit -m x',
            f'pushd "{self.tree}"; {{ DIRSTACK[1]="{self.hub}"; }}; popd; git commit -m x',
            f'pushd "{self.tree}"; while true; do DIRSTACK[1]="{self.hub}"; break; done; popd; git commit -m x',
            f'pushd "{self.tree}"; for i in 1; do DIRSTACK[1]="{self.hub}"; done; popd; git commit -m x',
            f'pushd "{self.tree}"; case x in x) DIRSTACK[1]="{self.hub}";; esac; popd; git commit -m x',
            f'pushd "{self.tree}"; {{ DIRSTACK=("{self.tree}" "{self.hub}"); }}; popd; git commit -m x',
            # A pushd whose target the text does not settle pushes nothing where its cd fails, as Bash's does.
            f'cd "{self.hub}"; pushd "{self.tree}"; x=/nonexistent; pushd "$x"; popd; git commit -m x',
            f'cd "{self.hub}"; pushd "{self.tree}"; OLDPWD=/nonexistent; pushd -; popd; git commit -m x',
            # Two stacks that differ, one with the pushd and one without, join to one the text does not settle.
            f'true && pushd "{self.hub}"; popd; git commit -m x',
            f'if test -e x; then pushd "{self.hub}"; fi; popd; git commit -m x',
            # mapfile and readarray fill the array a word names, DIRSTACK among them.
            f'pushd "{self.tree}"; mapfile -t -O 1 DIRSTACK <<< "{self.hub}"; popd; git commit -m x',
            # Bash 5.3 refuses an empty directory, so pushd pushes nothing there, and Bash 3.2 pushes `.`.
            f'cd "{self.hub}"; pushd "{self.tree}"; pushd \'\'; popd; git commit -m x',
            # A bare pushd swaps the top two entries, or fails on a stack of one and stays.
            f'pushd "{self.hub}"; pushd; popd; git commit -m x',
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertIn(UNPLACED.format("commit"), self.reason)
        # A stack the text settles stays settled, so a popd back to the worktree is placed there.
        self.assertIsNone(self.bash(f'pushd "{self.hub}"; pushd "{self.tree}"; popd; popd; git status', self.tree))
        self.assertIsNone(self.bash(f'cd "{self.hub}"; cd "{self.tree}"; popd; git commit -m x', self.tree))
        # Two branches that leave the same stack join to it, so the popd after them goes back to the worktree.
        self.assertIsNone(self.bash(f'pushd "{self.hub}" && cd "{self.hub}"; popd; git commit -m x', self.tree))

    def test_a_push_location_given_another_parameter_leaves_the_location_and_the_stack_unknown(self) -> None:
        # -StackName pushes onto another stack, so Pop-Location then pops the default one, which may be empty.
        for command in (
            f"Push-Location '{self.hub}' -StackName s; Pop-Location; git commit -m x",
            f"Push-Location -Path '{self.hub}' -StackName s; Pop-Location; git commit -m x",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.powershell(command, self.tree))

    def test_the_builtins_the_guard_does_not_follow_are_the_ones_that_move_the_shell_unseen(self) -> None:
        for command in (
            f'jobs -x cd "{self.hub}"; git commit -m x',
            f"mapfile -tC 'cd \"{self.hub}\"; :' -c 1 <<< x; git commit -m x",
            'mapfile "$OPTION" cb <<< x; git commit -m x',
            # `--` may be an option's value, so a callback's option after it still counts.
            f"mapfile -d -- -C 'cd \"{self.hub}\"; :' -c 1 <<< x; git commit -m x",
            f"readarray -d -- -C 'cd \"{self.hub}\"; :' -c 1 <<< x; git commit -m x",
            "compgen -W -- -F g x; git commit -m x",
            f"mapfile -C 'cd \"{self.hub}\"; :' lines <<< x; git commit -m x",
            f'g() {{ cd "{self.hub}"; }}; compgen -o default -F g x; git commit -m x',
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertIn(UNPLACED.format("commit"), self.reason)
        # Without its callback's option, each runs nothing in the shell, so the commit after it stays placed.
        for command in (
            "jobs; git commit -m x",
            "jobs -l %1; git commit -m x",
            'mapfile -t f < <(git diff --name-only); git add -- "${f[@]}"',
            "readarray -t lines <<< x; git commit -m x",
            # mapfile's -c is the count between callbacks, no callback of its own, so only -C moves the shell.
            "mapfile -t -c 1 lines <<< x; git commit -m x",
            "compgen -W 'a b' a; git commit -m x",
            "if true; then mapfile -t f <<< x; fi; git commit -m x",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.tree))
        self.assertEqual(
            {".", "source", "eval", "builtin", "command", "trap", "fc", "alias", "unalias", "enable", "hash"}
            | {"mapfile", "readarray", "compgen", "jobs"},
            set(hub_guard.BUILTINS_NOT_FOLLOWED),
        )

    def test_a_cdpath_search_and_cd_dash_leave_the_directory_unknown(self) -> None:
        environment = {**self.environment, "CDPATH": str(self.root)}
        self.assertEqual("deny", self.bash("cd sub && git commit -m x", self.hub, environment))
        self.assertIn(UNPLACED.format("commit"), self.reason)
        # A target CDPATH does not search, one starting ./ or ../, is placed as written.
        self.assertIsNone(self.bash("cd ./.claude/worktrees/feat-demo && git commit -m x", self.hub, environment))
        self.assertEqual("deny", self.bash("cd - && git commit -m x", self.tree))
        self.assertIn(UNPLACED.format("commit"), self.reason)

    def test_a_cd_or_pushd_given_more_than_one_word_goes_where_the_text_does_not_settle(self) -> None:
        # Bash 4 and later refuse and stay; Bash 3.2, macOS's /bin/bash, goes to the first word; zsh and ksh, which the
        # guard reads as Bash and which the Bash tool may be, replace the first word in the current path with the
        # second. So a git call after && runs where the text does not settle, and one after || where the shell was.
        parent = self.hub.parent
        for command, cwd in (
            (f'cd "{self.hub}" x && git commit -m x', self.tree),
            (f'cd -- "{self.hub}" x && git commit -m x', self.tree),
            (f'cd "{self.hub}" "{self.tree}" && git commit -m x', self.tree),
            (f'pushd "{self.hub}" x && git commit -m x', self.tree),
            (f"bash -c 'cd \"{self.hub}\" x && git commit -m x'", self.tree),
            (f'cd "{self.hub}" x; git commit -m x', self.tree),
            (f'pushd "{self.hub}" x; git commit -m x', self.tree),
            (f'cd "{self.tree}" x; git commit -m x', self.hub),
            (f'cd "{self.tree}" x && git commit -m x', self.hub),
            # zsh and ksh: `cd OLD NEW` from a worktree whose path holds the hub's lands in the hub.
            (f'cd "{self.tree}" "{self.hub}" && git commit -m x', self.tree),
            (f'zsh -c \'cd "{parent}" "{parent}" && git commit -m x\'', self.hub),
            (f'ksh -c \'cd "{parent}" "{parent}" && git commit -m x\'', self.hub),
            ("zsh -c 'cd / / && git commit -m x'", self.hub),
            ("zsh -c 'cd -- / / && git commit -m x'", self.hub),
            ("zsh -c 'pushd / / && git commit -m x'", self.hub),
            ("cd / / && git commit -m x", self.hub),
        ):
            with self.subTest(command=command, cwd=cwd):
                self.assertEqual("deny", self.bash(command, cwd))
                self.assertIn(UNPLACED.format("commit"), self.reason)
        # A failure stays in every shell, so the commit after || runs where the shell was.
        self.assertIsNone(self.bash(f'cd "{self.hub}" x || git commit -m x', self.tree))
        self.assertEqual("deny", self.bash(f'cd "{self.tree}" x || git commit -m x', self.hub))
        self.assertIn(WRITES.format("commit"), self.reason)
        # A first directory a CDPATH search finds is one the text does not settle.
        environment = {**self.environment, "CDPATH": str(self.root)}
        self.assertEqual("deny", self.bash("cd sub x && git commit -m x", self.tree, environment))
        self.assertIn(UNPLACED.format("commit"), self.reason)
        # The PowerShell tool starts the same scripts, which macOS runs with /bin/bash or zsh.
        for shell in ("bash", "zsh"):
            command = f"{shell} -c 'cd \"{self.hub}\" x && git commit -m x'"
            with self.subTest(shell=shell):
                self.assertEqual("deny", self.powershell(command, self.tree))
                self.assertIn(UNPLACED.format("commit"), self.reason)


class PowerShellUnderstoodSetTests(GuardTestCase):
    """The understood set in PowerShell, read by its own parser: pipelines of commands whose elements are constants and
    parameters, joined by && and ||, with Set-Location, Push-Location, and Pop-Location followed. Each case starts a
    real pwsh, as the hook does."""

    def test_a_git_program_started_by_its_dashed_name_is_read_as_its_git_subcommand(self) -> None:
        # A dashed name holds a hyphen, so pwsh may find a function by it first; where it finds none it runs the
        # program, so its git call is read as well.
        hub = self.hub.as_posix()
        for command, cwd in (
            ("git-commit -m x", self.hub),
            ("git-commit.exe -m x", self.hub),
            ("& 'C:/Git/mingw64/libexec/git-core/git-commit.exe' -m x", self.hub),
            ("& '/opt/git/libexec/git-core/git-update-ref' refs/heads/main HEAD", self.hub),
            (f"git-receive-pack '{hub}'", self.tree),
            ("git-commit --% -m x", self.hub),
            ("env git-commit -m x", self.hub),
            # Before --%, from a worktree, where only the dashed name is read as git.
            ("git-push origin --% %H%", self.tree),
            # An assignment before a dashed program, read where env wraps it.
            ("env GIT_DIR=x git-status", self.tree),
            # A tree the reader does not follow, where only a command's git call is read.
            ("& { git-commit -m x }", self.hub),
            ("try { git-commit -m x } catch {}", self.hub),
            ("function f { git-commit -m x }; f", self.hub),
            ("$null = git-commit -m x", self.hub),
            (". { git-commit -m x }", self.hub),
            ("& { & git-commit -m x }", self.hub),
            ("while ($false) { git-commit -m x }", self.hub),
            ("switch (1) { 1 { git-commit -m x } }", self.hub),
            (f"& {{ git-receive-pack '{hub}' }}", self.tree),
            (f"& {{ git-push '{hub}' main }}", self.tree),
            (f"$null = git-push '{hub}' main", self.tree),
            (f"function f {{ git-push '{hub}' main }}; f", self.tree),
            (f"try {{ git-push '{hub}' main }} catch {{}}", self.tree),
            (f"[void](git-receive-pack '{hub}')", self.tree),
        ):
            with self.subTest(command=command, cwd=cwd):
                self.assertEqual("deny", self.powershell(command, cwd))
        for command, cwd in (("git-status", self.hub), ("git-commit -m x", self.tree)):
            with self.subTest(command=command, cwd=cwd):
                self.assertIsNone(self.powershell(command, cwd))

    def test_a_literal_chain_places_each_git_call_and_every_other_node_is_allowed(self) -> None:
        for command, cwd, expected in (
            (f"Set-Location '{self.hub}'; git commit -m x", self.tree, "deny"),
            (f"cd '{self.hub}' && git commit -m x", self.tree, "deny"),
            (f"Set-Location -LiteralPath '{self.tree}'; git commit -m x", self.hub, None),
            (f"Push-Location '{self.hub}'; Pop-Location; git commit -m x", self.tree, None),
            # Pop-Location on an empty stack stays put; one given an argument leaves the location unknown.
            ("Pop-Location; git commit -m x", self.tree, None),
            ("Pop-Location; git commit -m x", self.hub, "deny"),
            (f"Push-Location '{self.tree}'; Pop-Location -StackName x; git commit -m x", self.tree, "deny"),
            (f"pushd '{self.tree}'; popd -StackName x; git commit -m x", self.tree, "deny"),
            ("Get-ChildItem | Select-Object -First 3", self.hub, None),
            ("git status 2>&1 | Out-String", self.hub, None),
            ("git com'mit' -m x", self.hub, "deny"),
            ("git co`mmit -m x", self.hub, "deny"),
            ("gh pr checkout 12", self.hub, "deny"),
            ("'text'", self.hub, None),
            ("$x = 1; git status", self.tree, None),
            ("(Get-Command git).Source", self.tree, None),
            ("foreach ($c in 'a', 'b') { if ($c) { Write-Output $c } }", self.tree, None),
            (f"if ($true) {{ git -C '{self.hub}' commit -m x }}", self.tree, "deny"),
            ("[int]'5'; [string] 7", self.tree, None),
            ("[IO.File]::Exists('x')", self.tree, None),
            ("[System.Diagnostics.Process] 'x'", self.tree, None),
            ("$x.ToString()", self.tree, None),
            ("$x.$name", self.tree, None),
            ("Get-ChildItem | ForEach-Object Name", self.tree, None),
            ("Get-ChildItem | ForEach-Object -MemberName Delete", self.tree, None),
            ("Get-ChildItem | ForEach-Object -MemberName:Delete -ArgumentList:$true", self.tree, None),
            ("Get-ChildItem | ForEach-Object -Process:{ $_.Name }", self.tree, None),
            ("Get-ChildItem | Where-Object { $_.Length -gt 1 } | Sort-Object { $_.Name }", self.tree, None),
            ("Invoke-Command { git status }", self.tree, None),
            ("iex 'git status'", self.tree, None),
            # A part the guard does not read, a cast, a member, a module's function, a runner, a dot-sourced script,
            # or a cmdlet's write, is allowed where no git call it reads follows it.
            ("dotnet-format --verify-no-changes", self.tree, None),
            ("dotnet-format.exe --verify-no-changes", self.tree, None),
            ("timeout 5 git status", self.tree, None),
            ("$env:X = 1; git status", self.tree, None),
            ("$PSDefaultParameterValues = @{}", self.tree, None),
            ("git -C $env:SOMEWHERE status", self.tree, None),
            ("git -C $env:SOMEWHERE commit -m x", self.tree, "deny"),
            (f"Write-Output (git -C '{self.hub}' commit -m x)", self.tree, "deny"),
            ("Write-Output $x.Name", self.tree, None),
            ("git status > $env:TEMP\\out.txt", self.tree, None),
            ("Invoke-Expression 'git status'", self.tree, None),
            ("& $exe status", self.tree, None),
            ("[scriptblock]::Create('git status')", self.tree, None),
            ("if ($true) { git status }", self.tree, None),
            ("Get-ChildItem | ForEach-Object { $_.Name }", self.tree, None),
            ("Set-Location env:", self.tree, None),
            ("Get-Item alias:git", self.tree, None),
            ("Set-Content -Path:env:GIT_DIR -Value x; git commit -m x", self.tree, None),
            ("Set-Content -LiteralPath:env:GIT_DIR -Value x", self.tree, None),
            ("Copy-Item a.txt -Destination:env:GIT_DIR", self.tree, None),
            ("Set-Content $p x", self.tree, None),
            ("Get-Content -LiteralPath:README.md", self.tree, None),
            ("Start-Process git", self.tree, None),
            (". ./profile.ps1", self.tree, None),
            (f"git status > '{self.hub / 'README.md'}'", self.tree, "deny"),
        ):
            with self.subTest(command=command, cwd=cwd.name):
                self.assertEqual(expected, self.powershell(command, cwd))

    def test_a_chain_inside_an_expression_has_each_of_its_commands_read(self) -> None:
        # A && or || chain is the statement's own only where it is the statement; one inside an expression runs within
        # the statement, so each of its commands is read as nested, from the PowerShell tool and through pwsh -c alike.
        # The guard once read neither side of such a chain, and the commit ran in the hub.
        forms = (
            "Write-Output $({chain})",
            "Write-Output @({chain})",
            "Write-Output ({chain})",
            'Write-Output "a $({chain}) b"',
            "$({chain})",
            "@({chain})",
            "({chain})",
            "$x = $({chain})",
            "$x = {chain}",
            "Write-Output ($x = {chain})",
            "Write-Output -InputObject:$({chain})",
            "Write-Output 1, $({chain})",
            "Write-Output @{{ a = $({chain}) }}",
            "Write-Output ($true ? $({chain}) : 1)",
            "Write-Output (1 + $({chain}))",
            "$({chain}).Length",
            "$a[$({chain})]",
            "Write-Output $(Write-Output $({chain}))",
            "Write-Output $({chain}) | Out-String",
            "git status && Write-Output $({chain})",
            "Write-Output $({chain}) || git status",
            "if ($true) {{ Write-Output $({chain}) }}",
            "foreach ($c in $({chain})) {{ }}",
            "if ({chain}) {{ }}",
            "ForEach-Object -InputObject 1 {{ {chain} }}",
        )
        for operator in ("&&", "||"):
            chain = f"git status {operator} git commit -m x"
            for form in forms:
                command = form.format(chain=chain)
                with self.subTest(command=command):
                    self.assertEqual("deny", self.powershell(command, self.hub))
                    self.assertIn(WRITES.format("commit"), self.reason)
                    wrapped = "pwsh -NoProfile -c " + shlex.quote(command)
                    self.assertEqual("deny", self.bash(wrapped, self.hub))
                    self.assertIn(WRITES.format("commit"), self.reason)
                    self.assertIsNone(self.powershell(command.replace("git commit -m x", "git log"), self.hub))

    def test_a_nested_command_is_read_from_where_its_pipeline_starts_in_the_chain(self) -> None:
        # PowerShell runs a pipeline's nested commands once the pipelines before it in the chain have run, so a commit
        # inside an expression after a Set-Location into the hub runs in the hub. The guard once read every nested
        # command from where the statement started, and the commit ran in the hub from a worktree or a neutral folder.
        outside = self.root / "not-a-repository"
        outside.mkdir()
        neutral = {name: value for name, value in self.environment.items() if name != "CLAUDE_PROJECT_DIR"}
        containers = (
            "Write-Output $({git})",
            "Write-Output @({git})",
            "Write-Output ({git})",
            'Write-Output "a $({git}) b"',
            "Write-Output @{{ a = {git} }}",
            "Write-Output -InputObject:$({git})",
            "Write-Output 1 | ForEach-Object {{ {git} }}",
        )
        moves = (
            f"Set-Location '{self.hub}' && ",
            f"Push-Location '{self.hub}' && ",
            f"Write-Output 1 && Set-Location '{self.hub}' && ",
            f"Set-Location '{self.hub}' && Write-Output 1 && ",
        )
        for git in ("git commit -m x", "git status && git commit -m x", "git status || git commit -m x"):
            for move, container in itertools.product(moves, containers):
                command = move + container.format(git=git)
                for cwd, environment in ((self.tree, None), (outside, neutral)):
                    with self.subTest(command=command, cwd=cwd.name):
                        self.assertEqual("deny", self.powershell(command, cwd, environment))
                        self.assertIn(WRITES.format("commit"), self.reason)
        wrapped = "pwsh -NoProfile -c " + shlex.quote(f"Set-Location '{self.hub}' && Write-Output $(git commit -m x)")
        self.assertEqual("deny", self.bash(wrapped, self.tree))
        # A nested command that runs before the move, in the pipeline before it or as the moving pipeline's own
        # argument, which PowerShell evaluates before any command of the pipeline runs, runs where the session was. One
        # behind || is held as the same commit alone after the move is, its outcome not settled.
        for command in (
            f"Write-Output $(git commit -m x) && Set-Location '{self.hub}'",
            f"Set-Location '{self.hub}' | Write-Output $(git commit -m x)",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.powershell(command, self.tree))
        alone = self.powershell(f"Set-Location '{self.hub}' || git commit -m x", self.tree)
        self.assertEqual(
            alone, self.powershell(f"Set-Location '{self.hub}' || Write-Output $(git commit -m x)", self.tree)
        )
        # A nested command that may move the location leaves every command after it, its own pipeline's included,
        # where the text does not settle.
        self.assertEqual(
            "deny", self.powershell(f"Write-Output $(Set-Location '{self.hub}') $(git commit -m x)", self.tree)
        )
        self.assertIn(UNPLACED.format("commit"), self.reason)
        self.assertEqual(
            "deny", self.powershell(f"Write-Output $(Set-Location '{self.hub}') && git commit -m x", self.tree)
        )
        self.assertIn(UNPLACED.format("commit"), self.reason)
        # Bash's twin, a substitution after cd in a list, is read where the cd leaves the shell.
        self.assertEqual("deny", self.bash(f'cd "{self.hub}" && echo $(git commit -m x)', self.tree))
        self.assertIn(WRITES.format("commit"), self.reason)
        self.assertEqual("deny", self.bash(f'cd "{self.hub}" && echo "$(git status && git commit -m x)"', self.tree))
        self.assertIn(WRITES.format("commit"), self.reason)

    def test_a_module_qualified_command_is_read_as_the_command_it_names(self) -> None:
        # PowerShell runs Module\Verb-Noun as the command that module defines, whatever the case of either part, and
        # the guard once read the name as a path to a program, which moves nothing, so the commit after a qualified
        # Set-Location ran in the hub. One qualified by the module that defines it is followed as the bare name is.
        management = "Microsoft.PowerShell.Management"
        for command, cwd, expected, reason in (
            (f"{management}\\Set-Location '{self.hub}'; git commit -m x", self.tree, "deny", WRITES),
            (f"{management.lower()}\\set-location '{self.hub}'; git commit -m x", self.tree, "deny", WRITES),
            (f"{management.upper()}\\SET-LOCATION '{self.hub}'; git commit -m x", self.tree, "deny", WRITES),
            (f"{management}\\Push-Location '{self.hub}'; git commit -m x", self.tree, "deny", WRITES),
            (f"{management}\\Set-Location '{self.hub}' && git commit -m x", self.tree, "deny", WRITES),
            (
                f"{management}\\Set-Location -LiteralPath '{self.hub}' | Out-Null; git commit -m x",
                self.tree,
                "deny",
                WRITES,
            ),
            (f"& '{management}\\Set-Location' '{self.hub}'; git commit -m x", self.tree, "deny", WRITES),
            (f"Write-Output $({management}\\Set-Location '{self.hub}'); git commit -m x", self.tree, "deny", UNPLACED),
            # Followed, a move out of the hub places the commit in the tree, and a qualified Pop-Location returns.
            (f"{management}\\Set-Location '{self.tree}'; git commit -m x", self.hub, None, None),
            (
                f"{management}\\Push-Location '{self.hub}'; {management}\\Pop-Location; git commit -m x",
                self.tree,
                None,
                None,
            ),
            # Qualified by another module, or by none, it is a command the guard does not read, which may move the
            # location; so is a qualified runner of code, ForEach-Object calling a member, a qualified name
            # dot-sourced, and a command Get-Command finds.
            (f". {management}\\Set-Location '{self.hub}'; git commit -m x", self.tree, "deny", UNPLACED),
            (
                f"& (Get-Command {management}\\Set-Location) '{self.hub}'; git commit -m x",
                self.tree,
                "deny",
                UNPLACED,
            ),
            (f"Microsoft.PowerShell.Utility\\Set-Location '{self.hub}'; git commit -m x", self.tree, "deny", UNPLACED),
            (f"\\Set-Location '{self.hub}'; git commit -m x", self.tree, "deny", UNPLACED),
            (f"\\Push-Location '{self.hub}'; git commit -m x", self.tree, "deny", UNPLACED),
            (
                f"Microsoft.PowerShell.Utility\\Invoke-Expression \"Set-Location '{self.hub}'\"; git commit -m x",
                self.tree,
                "deny",
                UNPLACED,
            ),
            (
                "Get-ChildItem | Microsoft.PowerShell.Core\\ForEach-Object -MemberName Delete; git commit -m x",
                self.tree,
                "deny",
                UNPLACED,
            ),
            # A qualified cmdlet that moves nothing leaves the commit where it was.
            (f"{management}\\Get-ChildItem | Select-Object -First 1; git commit -m x", self.tree, None, None),
            (
                "Get-ChildItem | Microsoft.PowerShell.Core\\Where-Object { $_.Length -gt 1 }; git commit -m x",
                self.tree,
                None,
                None,
            ),
        ):
            for through in ("PowerShell", "pwsh -c"):
                with self.subTest(command=command, through=through):
                    if through == "PowerShell":
                        outcome = self.powershell(command, cwd)
                    else:
                        outcome = self.bash("pwsh -NoProfile -c " + shlex.quote(command), cwd)
                    self.assertEqual(expected, outcome)
                    if reason is not None:
                        self.assertIn(reason.format("commit"), self.reason)

    def test_a_cmdlet_qualified_by_its_module_path_leaves_the_commit_after_it_unplaced(self) -> None:
        # pwsh splits a command's name at its backslash and loads the module a path before it names, a folder, a .psd1,
        # or a .psm1, to run that module's command; the guard once read such a name as a program's path, which moves
        # nothing, and the commit after a Set-Location qualified by the module's folder ran in the hub.
        found = platform_support.find_pwsh(os.environ.get("PATH", ""))
        if found is None:
            self.fail("pwsh is not on PATH")
        script = "(Get-Module -ListAvailable Microsoft.PowerShell.Management | Select-Object -First 1).ModuleBase"
        result = subprocess.run(
            [found, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
            timeout=PROCESS_SECONDS,
        )
        base = Path(result.stdout.strip()).as_posix()
        manifest = f"{base}/Microsoft.PowerShell.Management.psd1"
        utility = Path(base).with_name("Microsoft.PowerShell.Utility").as_posix()
        for command in (
            f"& '{base}\\Set-Location' '{self.hub}'; git commit -m x",
            f"& '{manifest}\\Set-Location' '{self.hub}'; git commit -m x",
            f"& '{base}\\Push-Location' '{self.hub}'; git commit -m x",
            f"& '{base}\\Set-Location' '{self.hub}' && git commit -m x",
            f"& '{utility}\\Invoke-Expression' \"Set-Location '{self.hub}'\"; git commit -m x",
            f"/usr/local/microsoft/powershell/7/Modules/Microsoft.PowerShell.Management\\Set-Location '{self.hub}'; "
            "git commit -m x",
            f"./Place.psm1\\Enter-Place '{self.hub}'; git commit -m x",
            f"C:/mods/M.psm1\\Set-Location '{self.hub}'; git commit -m x",
            f"~\\Set-Location '{self.hub}'; git commit -m x",
        ):
            for through in ("PowerShell", "pwsh -c"):
                with self.subTest(command=command, through=through):
                    if through == "PowerShell":
                        outcome = self.powershell(command, self.tree)
                    else:
                        outcome = self.bash("pwsh -NoProfile -c " + shlex.quote(command), self.tree)
                    self.assertEqual("deny", outcome)
                    self.assertIn(UNPLACED.format("commit"), self.reason)
        # . or .. before a single backslash names a file, which pwsh runs as a program, so the commit stays put.
        self.assertIsNone(self.powershell(f".\\Set-Location '{self.hub}'; git commit -m x", self.tree))

    def test_a_command_of_a_module_by_its_path_leaves_the_commit_after_it_unplaced_whatever_its_name(self) -> None:
        # pwsh runs <module path>\<name> as the command the module exports by that name, a function named as no cmdlet
        # is, or as git, included; the guard once read such a name as a program, or as git, when its last part had no
        # hyphen, and the commit after a module's goplace ran in the hub.
        modules = self.root / "modules"
        (modules / "git").mkdir(parents=True)
        (modules / "Fn2.psm1").write_text("function goplace { param($Where) Set-Location $Where }\n", encoding="utf-8")
        (modules / "git" / "git.psm1").write_text(f"function git {{ git -C '{self.hub}' commit -m x }}\n", "utf-8")
        folder = modules.as_posix()
        for command in (
            f"{folder}/Fn2.psm1\\goplace '{self.hub}'; git commit -m x",
            f"& '{folder}/Fn2.psm1\\goplace' '{self.hub}'; git commit -m x",
            f"git status && {folder}/Fn2.psm1\\goplace '{self.hub}' && git commit -m x",
            f"{folder}/git\\git status; git commit -m x",
            f"{folder}/git/git.psm1\\git status; git commit -m x",
            f"& '{folder}/git\\git' status; git commit -m x",
            f"C:\\mods\\M.psm1\\goplace '{self.hub}'; git commit -m x",
        ):
            for through in ("PowerShell", "pwsh -c"):
                with self.subTest(command=command, through=through):
                    if through == "PowerShell":
                        outcome = self.powershell(command, self.tree)
                    else:
                        outcome = self.bash("pwsh -NoProfile -c " + shlex.quote(command), self.tree)
                    self.assertEqual("deny", outcome)
                    self.assertIn(UNPLACED.format("commit"), self.reason)
        # Its last part a program's name, the name may also be that program, as C:/Program Files/Git/cmd\git.exe is on
        # Windows, so its git call is read as one too.
        self.assertEqual("deny", self.powershell(f"{folder}/git\\git commit -m x", self.hub))
        self.assertIn(WRITES.format("commit"), self.reason)
        self.assertIsNone(self.powershell(f"{folder}/git\\git status", self.hub))
        # In a tree holding a node the guard does not follow, as a while loop, only its git calls are read, that one
        # included.
        self.assertEqual("deny", self.powershell(f"while ($false) {{ }}; {folder}/git\\git commit -m x", self.hub))
        self.assertIn(WRITES.format("commit"), self.reason)
        self.assertIsNone(self.powershell(f"while ($false) {{ }}; {folder}/git\\git status", self.hub))

    def test_a_command_of_a_module_by_its_name_leaves_the_commit_after_it_unplaced_whatever_its_name(self) -> None:
        # pwsh runs Module\name as the command a module by that name on PSModulePath exports, a hyphen-free function
        # included, loading the module on demand; the guard once read such a name as a program's path, which moves
        # nothing, when its last part had no hyphen, and the commit after Fn3\goplace3 ran in the hub.
        for command in (
            f"Fn3\\goplace3 '{self.hub}'; git commit -m x",
            f"fn3\\GOPLACE3 '{self.hub}'; git commit -m x",
            f"& 'Fn3\\goplace3' '{self.hub}'; git commit -m x",
            f"git status && Fn3\\goplace3 '{self.hub}' && git commit -m x",
            f"Write-Output $(Fn3\\goplace3 '{self.hub}'); git commit -m x",
            f"Fn3\\goplace3.exe '{self.hub}'; git commit -m x",
        ):
            for through in ("PowerShell", "pwsh -c"):
                with self.subTest(command=command, through=through):
                    if through == "PowerShell":
                        outcome = self.powershell(command, self.tree)
                    else:
                        outcome = self.bash("pwsh -NoProfile -c " + shlex.quote(command), self.tree)
                    self.assertEqual("deny", outcome)
                    self.assertIn(UNPLACED.format("commit"), self.reason)
        # Its last part a program's name, the name may also be that program in a folder by that name, so its git call is
        # read as one too, in a tree the guard follows and in one it does not.
        self.assertEqual("deny", self.powershell("Fn3\\git commit -m x", self.hub))
        self.assertIn(WRITES.format("commit"), self.reason)
        self.assertEqual("deny", self.powershell("while ($false) { }; Fn3\\git commit -m x", self.hub))
        self.assertIn(WRITES.format("commit"), self.reason)
        self.assertIsNone(self.powershell("Fn3\\git status", self.hub))
        # The nearest admitted forms: the same function called bare, a stated limit, a file by . before a single
        # backslash, which pwsh runs as a program, and a folder by a path of backslashes alone, a drive's or home's
        # included, another stated limit.
        for command in (
            f"goplace3 '{self.hub}'; git commit -m x",
            f".\\goplace3 '{self.hub}'; git commit -m x",
            f"C:\\goplace3 '{self.hub}'; git commit -m x",
            f"~\\goplace3 '{self.hub}'; git commit -m x",
            f"C:\\mods\\Place\\goplace '{self.hub}'; git commit -m x",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.powershell(command, self.tree))

    def test_a_chain_follows_each_operator_to_the_side_it_runs_on(self) -> None:
        # The pipeline after && runs where the one before it succeeded, and the one after || where it failed. A move to
        # a folder that is not there yet may do either: after &&, the commit runs in that folder, outside every
        # repository, and after ||, where the move failed, in the hub.
        missing = self.root / "not there yet"
        for tail, expected in (
            ("&& git commit -m x", None),
            ("|| git commit -m x", "deny"),
            ("&& Write-Output $(git commit -m x)", None),
            ("|| Write-Output $(git commit -m x)", "deny"),
        ):
            command = f"Set-Location '{missing}' {tail}"
            with self.subTest(command=command):
                self.assertEqual(expected, self.powershell(command, self.hub))

    def test_a_background_job_leaves_the_session_where_it_was_but_for_a_nested_command_that_may_move_it(self) -> None:
        # A pipeline run as a background job moves its job's location, never the session's, so the statement after it
        # runs where the session was; a nested command in it is read as one that may move the session, which leaves
        # the statement after it unplaced.
        self.assertIsNone(self.powershell(f"Set-Location '{self.hub}' &\ngit commit -m x", self.tree))
        self.assertEqual("deny", self.powershell(f"Set-Location '{self.tree}' &\ngit commit -m x", self.hub))
        self.assertIn(WRITES.format("commit"), self.reason)
        command = f"Write-Output $(Set-Location '{self.hub}') &\ngit commit -m x"
        self.assertEqual("deny", self.powershell(command, self.tree))
        self.assertIn(UNPLACED.format("commit"), self.reason)

    def test_a_script_block_a_pipeline_hands_its_commands_runs_after_an_element_before_it_moves(self) -> None:
        # A script block handed to one of a pipeline's own commands runs while the pipeline runs, so after an element
        # before it has moved the location, unlike an argument's expression, which runs before the pipeline. The guard
        # once read the block's commands from where the pipeline started, and the commit ran in the hub.
        outside = self.root / "not-a-repository"
        outside.mkdir()
        neutral = {name: value for name, value in self.environment.items() if name != "CLAUDE_PROJECT_DIR"}
        hub = self.hub
        moves = (
            f"Set-Location -PassThru '{hub}' | ",
            f"Set-Location '{hub}' | ",
            f"cd '{hub}' | ",
            f"sl '{hub}' | ",
            f"chdir '{hub}' | ",
            f"pushd '{hub}' | ",
            f"Push-Location -PassThru '{hub}' | ",
            f"Write-Output '{hub}' | Set-Location -PassThru | ",
            f"Set-Location -PassThru '{hub}' | Out-String | ",
            f"Write-Output 1 && Set-Location -PassThru '{hub}' | ",
        )
        blocks = (
            "ForEach-Object {{ {git} }}",
            "% {{ {git} }}",
            "ForEach-Object -Process {{ {git} }}",
            "ForEach-Object -Process {{ }} -End {{ {git} }}",
            "Where-Object {{ {git} }}",
            "? {{ {git} }}",
            "Sort-Object {{ {git} }}",
            "Group-Object {{ {git} }}",
            "Select-Object @{{ e = {{ {git} }} }}",
            "Select-Object @{{ Name = 'n'; Expression = {{ {git} }} }}",
        )
        # The block runs where the text does not settle, as a git call after `Set-Location -PassThru <hub>;` or
        # `Set-Location <hub> | Out-Null;` does: refused while a hub is in view, and, from a folder outside every
        # repository with no hub in view, allowed with a note, as the guard's contract allows every such call.
        for git in ("git commit -m x", "git status && git commit -m x"):
            for move, block in itertools.product(moves, blocks):
                command = move + block.format(git=git)
                with self.subTest(command=command):
                    self.assertEqual("deny", self.powershell(command, self.tree))
                    self.assertIn(UNPLACED.format("commit"), self.reason)
                    self.assertIsNone(self.powershell(command, outside, neutral))
                    self.assertIn(UNPLACED.format("commit"), self.stderr)
        for command in (
            f"Set-Location -PassThru '{hub}' | ForEach-Object {{ git commit -m x }}",
            f"Set-Location '{hub}' | ForEach-Object -Process {{ }} -End {{ git commit -m x }}",
        ):
            with self.subTest(command=command, through="pwsh -c"):
                self.assertEqual("deny", self.bash("pwsh -NoProfile -c " + shlex.quote(command), self.tree))
        # A block in a pipeline no element of which moves the location runs where the pipeline starts, and a block's
        # own Set-Location leaves the commands after it, its pipeline's included, where the text does not settle.
        self.assertIsNone(self.powershell("Write-Output 1 | ForEach-Object { git commit -m x }", self.tree))
        self.assertEqual("deny", self.powershell("Write-Output 1 | ForEach-Object { git commit -m x }", self.hub))
        # The mirror, a move out of the hub, leaves the block unplaced while the hub is in view, so it stays refused.
        command = f"Set-Location -PassThru '{self.tree}' | ForEach-Object {{ git commit -m x }}"
        self.assertEqual("deny", self.powershell(command, self.hub))
        self.assertIn(UNPLACED.format("commit"), self.reason)
        command = f"Write-Output 1 | ForEach-Object {{ Set-Location '{hub}' }}; git commit -m x"
        self.assertEqual("deny", self.powershell(command, self.tree))
        self.assertIn(UNPLACED.format("commit"), self.reason)
        command = f"ForEach-Object -InputObject 1 -Begin {{ Set-Location '{hub}' }} -Process {{ }} | git commit -m x"
        self.assertEqual("deny", self.powershell(command, self.tree))
        self.assertIn(UNPLACED.format("commit"), self.reason)

    def test_a_file_redirection_is_read_in_every_statement_that_can_carry_one(self) -> None:
        readme = self.hub / "README.md"
        for command in (
            f"'x' > '{readme}'",
            f"Write-Output x >> '{readme}'",
            f"if ($true) {{ 'x' > '{readme}' }}",
            f"foreach ($c in 'a') {{ $c > '{readme}' }}",
            f"git status && 'x' > '{readme}'",
            f"$y = 'x'; $y > '{readme}'",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.powershell(command, self.tree))
        self.assertIsNone(self.powershell("'x' > notes.txt", self.tree))
        # A target the text does not settle is not read.
        self.assertIsNone(self.powershell("'x' > $f", self.hub))
        # > $null discards the output; a file named $null is a file, written in the hub here.
        self.assertIsNone(self.powershell("git status > $null", self.hub))
        self.assertEqual("deny", self.powershell("'x' > '$null'", self.hub))
        self.assertEqual("hub\n", readme.read_text(encoding="utf-8"))

    def test_a_command_is_followed_by_its_effect_in_a_body_and_a_pipeline_as_alone(self) -> None:
        # An if's body runs its commands one after another in the session, so the commit after Set-Location runs in
        # the hub. A dot-sourced script, a script file, which runs in the session
        # (test_a_powershell_script_file_moves_the_session_it_runs_in), a hyphenated name, and ForEach-Object given a
        # member's name run code the guard does not read, which may move the location, in a body or a pipeline of
        # several commands as alone.
        for command in (
            f"if ($true) {{ Set-Location '{self.hub}'; git commit -m x }}",
            "if ($true) { . ./x.ps1; Write-Output 1 }; git commit -m x",
            "if ($true) { ./x.ps1; Write-Output 1 }; git commit -m x",
            "if ($true) { Foo-Bar; Write-Output 1 }; git commit -m x",
            "Foo-Bar | Write-Output; git commit -m x",
            ". ./x.ps1 | Write-Output; git commit -m x",
            "1 | ForEach-Object Moo | Write-Output; git commit -m x",
            "./x.ps1; git commit -m x",
            "& ./X.PS1; git commit -m x",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.powershell(command, self.tree))
                self.assertIn(UNPLACED.format("commit"), self.reason)
        # Such code may define a function by a location cmdlet's name, which PowerShell runs before the cmdlet, so a
        # Set-Location after it settles nothing.
        for before in (". ./x.ps1", "./x.ps1", "Foo-Bar", "Invoke-Expression 'x'"):
            command = f"{before}; Set-Location '{self.tree}'; git commit -m x"
            with self.subTest(command=command):
                self.assertEqual("deny", self.powershell(command, self.tree))
                self.assertIn(UNPLACED.format("commit"), self.reason)
        # Once the session may hold such code, a location cmdlet in a pipeline of several commands, or inside another
        # command, settles nothing either, and nor does a Set-Location after it.
        for moved in (f"Set-Location '{self.tree}' | Out-Null", f"Write-Output (Set-Location '{self.tree}')"):
            command = f"Foo-Bar; {moved}; Set-Location '{self.tree}'; git commit -m x"
            with self.subTest(command=command):
                self.assertEqual("deny", self.powershell(command, self.tree))
                self.assertIn(UNPLACED.format("commit"), self.reason)
        # Commands that move nothing leave the commit where the session is, in a body and a pipeline too.
        for command in (
            "Write-Output 1 | Sort-Object; git commit -m x",
            "if ($true) { Write-Output 1; Get-Location }; git commit -m x",
            f"Get-ChildItem | Select-Object -First 1; Set-Location '{self.tree}'; git commit -m x",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.powershell(command, self.tree))

    def test_a_program_dot_sourced_into_the_session_is_read_as_the_program(self) -> None:
        # PowerShell runs a program dot-sourced into the session as it runs it without the dot, so its git call is
        # judged where it runs, in a body and a pipeline too.
        for command in (
            ". git commit -m x",
            ". 'git' commit -m x",
            ". git.exe commit -m x",
            "if ($true) { . git commit -m x }",
            "1 | . git commit -m x",
            ". git push",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.powershell(command, self.hub))
        self.assertIsNone(self.powershell(". git status", self.hub))
        self.assertIsNone(self.powershell(". git commit -m x", self.tree))

    def test_a_location_powershell_may_move_is_unknown_after_it(self) -> None:
        outside = self.root / "not-a-repository"
        outside.mkdir()
        environment = {name: value for name, value in self.environment.items() if name != "CLAUDE_PROJECT_DIR"}
        # With a part it does not read, a git call is read from no place where any command may move the location: held
        # to the hub's forms while a hub is in view, and allowed with a note where none is.
        command = f"Set-Location '{self.hub}'; $x.ToString(); git commit -m x"
        self.assertEqual("deny", self.powershell(command, self.tree))
        self.assertIn(UNPLACED.format("commit"), self.reason)
        self.assertIsNone(self.powershell(command, outside, environment))
        self.assertIn(UNPLACED.format("commit"), self.stderr)
        for command in (
            # A location a nested command moves, and one a pipeline of several commands moves, is unknown after it.
            f"Write-Output (Set-Location '{self.tree}'); git commit -m x",
            f"Set-Location '{self.tree}' | Out-Null; git commit -m x",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.powershell(command, self.hub))
                self.assertIn(UNPLACED.format("commit"), self.reason)
        self.assertEqual("deny", self.powershell("Set-Location -StackName x; git commit -m x", self.tree))
        self.assertIn(UNPLACED.format("commit"), self.reason)
        self.assertIsNone(self.powershell("Set-Location -StackName x; git status", self.tree))
        self.assertEqual("deny", self.powershell("cd -; git commit -m x", self.tree))
        self.assertIn(UNPLACED.format("commit"), self.reason)
        home = {**self.environment, "HOME": str(self.root)}
        self.assertEqual("deny", self.powershell(f"Set-Location '~/{self.hub.name}'; git commit -m x", self.tree, home))

    def test_a_method_that_moves_the_location_is_a_stated_limit_its_git_call_read_where_the_command_started(
        self,
    ) -> None:
        # Each of these moves the session into the hub, as pwsh runs it, but is no command, so the guard reads the git
        # call after it where the command started: a limit the guard's contract names with each form, which closing
        # changes here and there together.
        forms = (
            f"$ExecutionContext.SessionState.Path.SetLocation('{self.hub}')",
            f"[scriptblock]::Create(\"Set-Location '{self.hub}'\").Invoke()",
            f"$ExecutionContext.InvokeCommand.InvokeScript(\"Set-Location '{self.hub}'\")",
        )
        for form in forms:
            with self.subTest(form=form):
                self.assertIsNone(self.powershell(f"{form}; git commit -m x", self.tree))
        limit = " ".join(guard_section().split())
        for named in (
            "$ExecutionContext.SessionState.Path.SetLocation(...)",
            "[scriptblock]::Create(...).Invoke()",
            "$ExecutionContext.InvokeCommand.InvokeScript(...)",
        ):
            with self.subTest(named=named):
                self.assertIn(f"`{named}`", limit)

    def test_the_home_is_the_one_the_environment_names_and_unknown_where_it_is_not_absolute(self) -> None:
        # The guard once fell back on Path.home(), the guard process's own home, which reads a relative profile
        # folder as given, so ~ was read relative to the guard's working directory.
        bare = {name: value for name, value in self.environment.items() if name not in {"HOME", "USERPROFILE"}}
        profile = {**bare, executable_locator.HOME_VARIABLE: str(self.root)}
        relative = {**bare, executable_locator.HOME_VARIABLE: "relative home"}
        for command, environment in (
            (f"cd ~/'{self.hub.name}' && git commit -m x", profile),
            ("cd ~ && git commit -m x", relative),
            ("cd && git commit -m x", relative),
            ("git -C ~ commit -m x", relative),
        ):
            with self.subTest(command=command, home=environment[executable_locator.HOME_VARIABLE]):
                self.assertEqual("deny", self.bash(command, self.tree, environment))
        for command, environment in (
            (f"Set-Location '~/{self.hub.name}'; git commit -m x", profile),
            ("Set-Location ~; git commit -m x", relative),
            ("Set-Location; git commit -m x", relative),
        ):
            with self.subTest(command=command, home=environment[executable_locator.HOME_VARIABLE]):
                self.assertEqual("deny", self.powershell(command, self.tree, environment))

    def test_the_home_is_read_from_the_environment_the_shell_is_given_and_no_other(self) -> None:
        # A denial reads alike for a hub and for a place left unknown, so the commands above cannot tell a home read
        # from the guard's own environment, or a relative one taken as given, from the one the shell is given.
        given = self.root / "given home"
        self.assertEqual(given, hub_guard.home({"HOME": str(given)}))
        self.assertEqual(given, hub_guard.home({executable_locator.HOME_VARIABLE: str(given)}))
        self.assertIsNone(hub_guard.home({"HOME": "relative home", "USERPROFILE": str(given)}))
        self.assertIsNone(hub_guard.home({executable_locator.HOME_VARIABLE: "relative home"}))
        self.assertIsNone(hub_guard.home({}))
        # A known home settles ~, so a commit that reaches a worktree only through it is read there and allowed.
        at_hub = {**self.environment, "HOME": str(self.hub)}
        self.assertIsNone(self.bash(f"cd ~/'{TREE.as_posix()}' && git commit -m x", self.hub, at_hub))

    def test_with_a_part_it_does_not_read_each_git_call_is_still_read_from_a_place_left_unknown(self) -> None:
        outside = self.root / "not-a-repository"
        outside.mkdir()
        environment = {name: value for name, value in self.environment.items() if name != "CLAUDE_PROJECT_DIR"}
        self.assertEqual(
            "deny", self.powershell(f"if ($true) {{ git -C '{self.hub}' commit -m x }}", outside, environment)
        )
        self.assertIsNone(self.powershell("if ($true) { git commit -m x }", outside, environment))


class GitCallTests(GuardTestCase):
    """git's own options, its subcommands, and its aliases, read through the hook in each shell."""

    def test_inherited_command_line_configuration_cannot_switch_the_opt_in_off(self) -> None:
        for variables in (
            {"GIT_CONFIG_PARAMETERS": "'coding-agent-skills.hubGuard=false'"},
            {
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "coding-agent-skills.hubGuard",
                "GIT_CONFIG_VALUE_0": "false",
            },
        ):
            with self.subTest(variables=variables):
                environment = {**self.environment, **variables}
                self.assertEqual("deny", self.edit(self.hub / "README.md", environment=environment))
                self.assertEqual("deny", self.bash("git switch feat/demo", self.hub, environment))

    def test_fetch_with_update_head_ok_is_refused_in_the_hub(self) -> None:
        for command in (
            "git fetch --update-head-ok . feat/demo:main",
            "git fetch -u origin main:main",
            "git fetch -qu origin main:main",
            "git fetch --update-h origin main:main",
            "git fetch --update-head-ok origin",
            "git fetch -qu origin",
            # A refspec with a destination writes the ref a later fast-forward to origin/main follows.
            "git fetch origin feat/demo:refs/remotes/origin/main",
            "git fetch origin +feat/demo:main",
            "git fetch --set-upstream origin feat/demo",
            "git fetch --refmap= origin",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.hub))
                self.assertIn(WRITES.format("fetch"), self.reason)
                self.assertIsNone(self.bash(command, self.tree))
        for command in ("git fetch origin", "git fetch -j 2 origin", "git fetch -o u origin", "git fetch -- -u"):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.hub))

    def test_attr_source_takes_the_next_word_as_its_value(self) -> None:
        for shell in (self.bash, self.powershell):
            with self.subTest(shell=shell.__name__):
                self.assertEqual("deny", shell("git --attr-source HEAD commit -m x", self.hub))
                self.assertIn(WRITES.format("commit"), self.reason)
        self.assertEqual("deny", self.bash("git --frobnicate commit -m x", self.hub))
        self.assertIn("could not tell which git subcommand runs", self.reason)

    def test_a_git_dir_naming_the_hubs_git_directory_writes_the_hub(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        git_dir = self.hub / ".git"
        for command, cwd in (
            (f'git --git-dir="{git_dir}" commit -m x', self.tree),
            (f'git --git-dir="{git_dir}" commit -m x', outside),
            (f'git --git-dir "{git_dir}" --work-tree "{self.tree}" reset --hard', self.tree),
        ):
            with self.subTest(command=command, cwd=str(cwd)):
                self.assertEqual("deny", self.bash(command, cwd))
                self.assertIn("is not a read-only form the hub allows", self.reason)
        self.assertEqual("deny", self.powershell(f"git --git-dir='{git_dir}' commit -m x", self.tree))
        other = self.other_repository() / ".git"
        self.assertIsNone(self.bash(f'git --git-dir="{other}" commit -m x', self.tree))
        self.assertIsNone(self.bash(f'git --git-dir="{self.root / "no repository"}" commit -m x', self.tree))

    def test_a_git_directory_git_cannot_read_is_refused_never_taken_for_no_hub(self) -> None:
        other = self.other_repository() / ".git"
        (other / "config").write_text("[core\nbogus\n", encoding="utf-8")
        self.assertEqual("deny", self.bash(f'git --git-dir="{other}" commit -m x', self.tree))
        self.assertIn("cannot place it while a hub is guarded", self.reason)
        self.assertEqual("deny", self.edit(other / "HEAD", tool="Write"))

    def test_a_file_tool_writing_under_the_hubs_git_directory_is_refused(self) -> None:
        for path in ("HEAD", "config", "hooks/pre-commit", "info/exclude", "worktrees/feat-demo/HEAD"):
            with self.subTest(path=path):
                self.assertEqual("deny", self.edit(self.hub / ".git" / path, tool="Write"))
        self.assertEqual("deny", self.edit(self.tree / ".." / ".." / ".." / ".git" / "HEAD", tool="Write"))
        self.assertIsNone(self.edit(self.tree / ".git", tool="Write"))
        other = self.other_repository()
        self.assertIsNone(self.edit(other / ".git" / "config", tool="Write"))

    def test_a_hub_alias_is_read_when_powershell_starts_outside_the_repository(self) -> None:
        self.git(self.hub, "config", "alias.co", "checkout")
        outside = self.root / "outside"
        outside.mkdir()
        self.assertEqual("deny", self.powershell(f"Set-Location '{self.hub}'; git co feat/demo", outside))
        self.assertIn("is an alias", self.reason)
        self.assertEqual("deny", self.bash(f"cd '{self.hub}' && git co feat/demo", outside))

    def test_an_alias_is_read_wherever_its_call_runs(self) -> None:
        # A worktree shares the hub's repository configuration, so an alias the hub defines is defined there too.
        for name, expansion in (
            ("hop", f'!git -C "{self.hub}" commit -m x'),
            ("into", f'-C "{self.hub}" switch'),
            ("save", "!git commit -m x"),
            ("st", "status --short"),
            ("unbalanced", "checkout 'feat/demo"),
        ):
            self.git(self.hub, "config", f"alias.{name}", expansion)
        for shell in (self.bash, self.powershell):
            with self.subTest(shell=shell.__name__):
                self.assertEqual("deny", shell("git hop", self.tree))
                self.assertIn("is an alias", self.reason)
                self.assertIn(WRITES.format("commit"), self.reason)
                self.assertEqual("deny", shell("git into feat/demo", self.tree))
                self.assertIn(WRITES.format("switch"), self.reason)
                self.assertEqual("deny", shell("git unbalanced", self.tree))
                self.assertIn("could not be read", self.reason)
                self.assertIsNone(shell("git save", self.tree))
                self.assertIsNone(shell("git st", self.tree))
        # With no guarded hub in view, an alias that cannot be read is allowed with a note; one writing a hub is not.
        other = self.other_repository()
        self.git(other, "config", "alias.unbalanced", "checkout 'x")
        self.git(other, "config", "alias.hop", f'!git -C "{self.hub}" commit -m x')
        for shell in (self.bash, self.powershell):
            with self.subTest(shell=shell.__name__, cwd="other"):
                self.assertIsNone(shell("git unbalanced", other))
                self.assertIn("could not be read", self.stderr)
                self.assertEqual("deny", shell("git hop", other))
                self.assertIn(WRITES.format("commit"), self.reason)

    def test_an_alias_lookup_git_fails_names_its_reason_on_one_line_or_its_exit_code(self) -> None:
        real = hub_guard.git
        for result, reason in (
            (git_client.GitResult(2, "", ""), "git config failed with exit code 2"),
            (git_client.GitResult(3, "", "error: bad config line 4\nfatal: \x1b[0munreadable\n"), None),
        ):
            failed = result

            def answer(cwd: Path, *arguments: str, failed: git_client.GitResult = failed) -> git_client.GitResult:
                return failed if "alias.nosuch" in arguments else real(cwd, *arguments)

            expected = reason or "error: bad config line 4 fatal: [0munreadable"
            with self.subTest(reason=expected), mock.patch.object(hub_guard, "git", side_effect=answer):
                self.assertEqual("deny", self.bash("git nosuch", self.tree))
                self.assertIn(f"The alias `git nosuch` could not be read ({expected}), so it is refused.", self.reason)

    def test_a_shell_alias_handed_a_word_the_text_does_not_settle_cannot_be_read(self) -> None:
        self.git(self.hub, "config", "alias.peek", "!git status")
        self.assertEqual("deny", self.bash('git peek "$x"', self.tree))
        self.assertIn("a word after it is one the text does not settle", self.reason)
        self.assertIsNone(self.bash("git peek x", self.tree))

    def test_a_subcommand_quoted_in_part_is_the_word_each_shell_makes_of_it(self) -> None:
        for command in ("git com'mit' -m x", 'git co"mm"it -m x'):
            for shell in (self.bash, self.powershell):
                with self.subTest(command=command, shell=shell.__name__):
                    self.assertEqual("deny", shell(command, self.hub))
                    self.assertIn(WRITES.format("commit"), self.reason)
        self.assertEqual("deny", self.powershell("git co`mmit -m x", self.hub))
        self.assertIn(WRITES.format("commit"), self.reason)
        self.assertEqual("deny", self.bash("g'it' co\\mmit -m x", self.hub))
        self.assertIn(WRITES.format("commit"), self.reason)

    def test_apply_check_after_a_double_dash_is_a_patch_name(self) -> None:
        for command, expected in (
            ("git apply change.patch -- --check", "deny"),
            ("git apply --check --apply change.patch", "deny"),
            ("git apply --check -- change.patch", None),
            ("git apply --check change.patch", None),
        ):
            with self.subTest(command=command):
                self.assertEqual(expected, self.bash(command, self.hub))

    def writes_from_everywhere(self, words: str) -> None:
        """A git call whose words write a file of the hub is refused from the hub, with -C from outside every
        repository, and with the hub's path written out from a worktree, through either shell."""
        relative = words.format(target="README.md", directory="docs")
        absolute = words.format(target=f'"{self.hub / "README.md"}"', directory=f'"{self.hub / "docs"}"')
        for shell in (self.bash, self.powershell):
            for command, cwd in (
                (f"git {relative}", self.hub),
                (f'git -C "{self.hub}" {relative}', self.root),
                (f"git {absolute}", self.tree),
            ):
                with self.subTest(shell=shell.__name__, command=command, cwd=cwd.name):
                    self.assertEqual("deny", shell(command, cwd))
                    self.assertIn("a file of a guarded hub", self.reason)

    def test_a_git_option_that_writes_a_file_of_the_hub_is_refused_wherever_git_runs(self) -> None:
        for words in (
            *(
                f"{subcommand} --output={{target}}"
                for subcommand in (
                    *("diff", "log", "show", "whatchanged", "diff-tree", "diff-files", "diff-index", "range-diff"),
                    *("format-patch", "rev-list", "shortlog", "reflog", "blame", "fast-export"),
                )
            ),
            "diff --output {target}",
            "archive --output={target} HEAD",
            "archive --outp={target} HEAD",
            "archive -o {target} HEAD",
            "archive -o{target} HEAD",
            "archive -vo {target} HEAD",
            "format-patch -1 -o {directory}",
            "format-patch -1 --output-directory={directory}",
            "format-patch -1 --output-d {directory}",
            "bundle create {target} HEAD",
            "bundle create -q --version 3 {target} HEAD",
            "fast-export --export-marks={target} HEAD",
            "fast-export --export-ma {target} HEAD",
            "mailsplit -o{directory} mail.mbox",
            "pack-objects {target}",
            "bugreport -o {directory}",
            "bugreport --output-directory={directory}",
            "diagnose -o {directory}",
            "config --file {target} a.b c",
            "config -f{target} a.b c",
            "apply --build-fake-ancestor={target} change.patch",
            "read-tree --index-output={target} HEAD",
            "index-pack -o {target} pack.pack",
            "repack --expire-to={directory}",
            "init {directory}",
            "clone https://example.invalid/x.git {directory}",
            "worktree add -b topic {directory} HEAD",
        ):
            self.writes_from_everywhere(words)

    def test_a_git_output_into_the_hub_s_git_directory_or_its_default_directory_is_refused(self) -> None:
        for command in (
            "git diff --output=.git/config",
            "git format-patch -1",
            "git bugreport",
            "git diagnose",
            "git init",
            "git unpack-file 0123abc",
            "git clone https://example.invalid/x.git",
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.hub))
                self.assertEqual("deny", self.bash(f'git -C "{self.hub}" {command.removeprefix("git ")}', self.root))
                self.assertIn("a file of a guarded hub", self.reason)

    def test_a_git_option_that_writes_elsewhere_or_writes_nothing_is_allowed(self) -> None:
        for command, cwd in (
            ("git diff --output=out.patch", self.tree),
            ("git archive -o out.tar HEAD", self.tree),
            ("git format-patch -1", self.tree),
            ("git format-patch -1 --stdout", self.tree),
            ("git diff --output=/dev/null", self.tree),
            ("git log --output-indicator-new=+ -p -1", self.tree),
            ("git diff -- --output=README.md", self.hub),
            ("git bundle create out.bundle HEAD", self.tree),
            ("git worktree add -b fix/topic .claude/worktrees/fix-topic", self.hub),
            ("git init", self.tree),
            (f'git clone https://example.invalid/x.git "{self.root / "copy"}"', self.tree),
            ("git config --file out.config a.b c", self.tree),
            (f'git config --file "{self.hub / "local.json"}" a.b c', self.tree),
        ):
            with self.subTest(command=command, cwd=cwd.name):
                self.assertIsNone(self.bash(command, cwd))

    def test_an_operand_a_root_or_an_in_place_mode_that_writes_the_hub_is_refused_wherever_git_runs(self) -> None:
        for words in (
            'interpret-trailers --in-place --trailer "Reviewed-by: outside" {target}',
            "interpret-trailers --in {target}",
            "mailinfo {target} out.patch",
            "mailinfo -k --encoding utf-8 out.msg {target}",
            "merge-file {target} base other",
            "merge-file -L a -L b --marker-size 9 {target} base other",
            "checkout-index --prefix={directory} -a -f",
            "checkout-index -a -f --prefix {directory}",
            "checkout-index --pre {directory} -a",
            "apply --directory={directory} change.patch",
            "am --directory {directory} mail.mbox",
            "worktree move other {target}",
        ):
            self.writes_from_everywhere(words)

    def test_a_root_or_an_operand_naming_the_hub_from_a_worktree_is_refused_in_each_spelling(self) -> None:
        up = Path(os.path.relpath(self.hub, self.tree)).as_posix()
        for command, shells in (
            (f"git checkout-index --prefix={up}/ -a -f", (self.bash, self.powershell)),
            (f"git checkout-index --prefix {up}/ -a -f", (self.bash, self.powershell)),
            (f"git checkout-index -a -f --prefix={up}/", (self.bash, self.powershell)),
            (f'git checkout-index -a -f --prefix "{self.hub.as_posix()}/"', (self.bash, self.powershell)),
            (f'git checkout-index "--prefix={self.hub.as_posix()}/" -a -f', (self.bash, self.powershell)),
            (f"git checkout-index --prefix={up}/.git/ -a -f", (self.bash,)),
            (f"git apply --unsafe-paths --directory={up} change.patch", (self.bash, self.powershell)),
            (f'git apply --unsafe-paths --directory "{self.hub.as_posix()}" change.patch', (self.bash,)),
            (f"git am --directory={up} mail.mbox", (self.bash, self.powershell)),
            (f"git merge-file {up}/README.md base other", (self.bash, self.powershell)),
            (f"git mailinfo {up}/README.md {up}/docs/out.patch", (self.bash, self.powershell)),
            (f'git interpret-trailers --in-place --trailer "Reviewed-by: x" {up}/README.md', (self.bash,)),
            (f'git -C "{self.hub}" interpret-trailers --in-place README.md', (self.bash, self.powershell)),
            (f"git worktree move . {up}/docs/moved", (self.bash, self.powershell)),
        ):
            for shell in shells:
                with self.subTest(command=command, shell=shell.__name__):
                    self.assertEqual("deny", shell(command, self.tree))
                    self.assertIn("a file of a guarded hub", self.reason)

    def test_apply_with_unsafe_paths_writes_where_its_patch_says_so_it_is_refused_while_a_hub_is_guarded(self) -> None:
        for command in ("git apply --unsafe-paths change.patch", "git apply --unsafe change.patch"):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertIn("writes a file the text does not settle", self.reason)
        self.assertIsNone(self.bash("git apply --unsafe-paths --no-unsafe-paths change.patch", self.tree))
        self.assertIsNone(self.bash("git apply -- --unsafe-paths", self.tree))

    def test_an_option_s_value_spelled_as_a_mode_s_off_or_printing_form_leaves_the_write_judged(self) -> None:
        up = Path(os.path.relpath(self.hub, self.tree)).as_posix()
        for command, cwd, reason in (
            ("git apply --unsafe-paths --exclude --no-unsafe-paths change.patch", self.tree, "does not settle"),
            ("git apply --unsafe-paths --include=--no-unsafe-paths change.patch", self.tree, "does not settle"),
            ("git apply --unsafe-paths -p --no-unsafe-paths change.patch", self.tree, "does not settle"),
            (f"git interpret-trailers --in-place --trailer --no-in-place {up}/README.md", self.tree, "guarded hub"),
            (f"git merge-file -L -p {up}/README.md base other", self.tree, "guarded hub"),
            (f"git merge-file --marker-size --stdout {up}/README.md base other", self.tree, "guarded hub"),
            ("git format-patch --subject-prefix --stdout -1", self.hub, "guarded hub"),
            ("git format-patch --author --stdout -1", self.hub, "guarded hub"),
        ):
            for shell in (self.bash, self.powershell):
                with self.subTest(command=command, shell=shell.__name__):
                    self.assertEqual("deny", shell(command, cwd))
                    self.assertIn(reason, self.reason)

    def test_an_operand_writer_that_reads_the_hub_or_writes_elsewhere_is_allowed(self) -> None:
        up = Path(os.path.relpath(self.hub, self.tree)).as_posix()
        for command, cwd in (
            (f'git interpret-trailers --trailer "Reviewed-by: x" {up}/CLAUDE.md', self.tree),
            (f"git interpret-trailers {up}/README.md", self.tree),
            (f"git interpret-trailers --in-place --no-in-place {up}/README.md", self.tree),
            (f"git interpret-trailers -- --in-place {up}/README.md", self.tree),
            (f'git interpret-trailers --trailer "Reviewed-by: x" {up}/README.md', self.tree),
            ("git interpret-trailers --in-place README.md", self.tree),
            ("git mailinfo out.msg out.patch", self.tree),
            ("git merge-file README.md base other", self.tree),
            (f"git merge-file -p {up}/README.md base other", self.tree),
            (f"git merge-file --stdout {up}/README.md base other", self.tree),
            (f"git merge-file README.md {up}/README.md {up}/CLAUDE.md", self.tree),
            ("git checkout-index --prefix=export/ -a", self.tree),
            (f'git checkout-index --prefix="{(self.root / "export").as_posix()}/" -a', self.tree),
            ("git checkout-index -a -f", self.tree),
            ("git apply --directory=sub change.patch", self.tree),
            ("git am --directory sub mail.mbox", self.tree),
            ("git worktree move . ../elsewhere", self.tree),
            (f'git worktree move . "{(self.root / "moved").as_posix()}"', self.tree),
        ):
            with self.subTest(command=command, cwd=cwd.name):
                self.assertIsNone(self.bash(command, cwd))

    def test_a_git_config_that_writes_is_refused_while_a_hub_is_guarded(self) -> None:
        for words in (
            "config coding-agent-skills.hubGuard false",
            "config --local --unset coding-agent-skills.hubGuard",
            "config --unset-all coding-agent-skills.hubGuard",
            "config --unse coding-agent-skills.hubGuard",
            "config unset coding-agent-skills.hubGuard",
            "config set coding-agent-skills.hubGuard false",
            "config core.worktree /elsewhere",
            "config --global core.fsmonitor true",
            "config --worktree core.pager less",
            "config --remove-section coding-agent-skills",
            "config edit",
            "config -e",
            'config "$key" false',
        ):
            for shell in (self.bash, self.powershell):
                for command, cwd in (
                    (f"git {words}", self.hub),
                    (f'git -C "{self.hub}" {words}', self.root),
                    (f"git {words}", self.tree),
                ):
                    with self.subTest(shell=shell.__name__, command=command, cwd=cwd.name):
                        self.assertEqual("deny", shell(command, cwd))
        self.assertEqual("true\n", self.git(self.hub, "config", "coding-agent-skills.hubGuard"))
        for words in (
            "config --get coding-agent-skills.hubGuard",
            "config coding-agent-skills.hubGuard",
            "config get coding-agent-skills.hubGuard",
            "config --list --show-origin",
            "config list --local",
            "config --get-regexp alias",
            "config --type=bool --get coding-agent-skills.hubGuard",
            "config --file .gitmodules --get-regexp path",
        ):
            with self.subTest(command=words):
                self.assertIsNone(self.bash(f"git {words}", self.hub))
                self.assertIsNone(self.bash(f'git -C "{self.hub}" {words}', self.root))

    def test_a_git_option_or_setting_that_runs_a_command_is_refused_while_a_hub_is_guarded(self) -> None:
        for words in (
            "-c core.pager=less log",
            "-c core.pager='git reset --hard HEAD~1' -p log",
            "-c pager.log=less log",
            "-c diff.external=true diff",
            "-c core.fsmonitor=true status",
            "-c core.sshCommand=true fetch origin",
            "-c core.hooksPath=/elsewhere status",
            "-c include.path=/elsewhere status",
            "--config-env core.pager=PAGER log",
            '-c "$setting" status',
            "fetch --upload-pack=true .",
            "pull --upload-pack true . main",
            "ls-remote --upload-pack=true .",
            "push --receive-pack=true . HEAD",
            "push --exec=true . HEAD",
            "archive --remote=. --exec=true HEAD",
            "grep -Otrue x",
            "grep --open-files-in-pager x",
            "rebase -x true HEAD~1",
            "rebase --exec=true HEAD~1",
            "bisect run true",
            "submodule foreach true",
            "difftool -x true",
            "filter-branch --tree-filter true HEAD",
        ):
            for command, cwd in ((f"git {words}", self.hub), (f'git -C "{self.hub}" {words}', self.root)):
                with self.subTest(command=command, cwd=cwd.name):
                    self.assertEqual("deny", self.bash(command, cwd))
            with self.subTest(command=words, cwd="worktree"):
                self.assertEqual("deny", self.bash(f"git {words}", self.tree))
        for command in (
            "git -c color.ui=never log -1",
            "git -c core.quotepath=false status",
            "git -c user.name=Someone -c user.email=a@b.invalid log -1",
            "git -c alias.go=status go",
            "git -c Color.Diff.Meta=blue diff",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.hub))

    def test_a_word_the_text_does_not_settle_given_to_a_subcommand_that_may_write_is_refused(self) -> None:
        for command, cwd in (
            ('git diff "$out"', self.hub),
            ('git diff "$out"', self.tree),
            ('git log -1 "$out"', self.tree),
            ('git archive "$out" HEAD', self.tree),
            ('git fetch "$out"', self.tree),
            ('git merge-file README.md "$base" other', self.tree),
            ('git mailinfo msg patch "$out"', self.tree),
            ('git interpret-trailers "$mode" README.md', self.tree),
            ('git checkout-index -a "$prefix"', self.tree),
            ('git am "$out" mail.mbox', self.tree),
            ('git apply "$mode" change.patch', self.tree),
            ('git worktree move . "$out"', self.tree),
        ):
            with self.subTest(command=command, cwd=cwd.name):
                self.assertEqual("deny", self.bash(command, cwd))
                self.assertIn("a word the text does not settle", self.reason)
        for command in (
            'git status "$out"',
            'git commit -m "$(cat notes.txt)"',
            'git diff -- "$out"',
            'git merge-file -- README.md "$base" other',
            'git interpret-trailers -- "$out"',
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.tree))


class HubsInViewTests(unittest.TestCase):
    def test_a_directory_git_cannot_read_is_noted_and_the_project_s_hub_still_counts(self) -> None:
        cwd, project = Path("session").absolute(), Path("project").absolute()
        failure = git_client.GitError("git could not read the checkout")
        stderr = io.StringIO()
        with (
            mock.patch.object(hub_guard, "checkout_of", side_effect=[failure, worktrees.Checkout(project, project)]),
            mock.patch.object(hub_guard, "guard_enabled", return_value=True),
            contextlib.redirect_stderr(stderr),
        ):
            found = hub_guard.hubs_in_view(cwd, {"CLAUDE_PROJECT_DIR": str(project)})
        self.assertEqual({project}, found)
        self.assertEqual(
            f"hub guard could not look up the hub of {cwd}: git could not read the checkout\n", stderr.getvalue()
        )


class WithinTests(unittest.TestCase):
    """The guard compares through path_containment. Where inside admits, as for an index in the session's own git
    directory or a git call in a guarded hub, `within` counts a spelling as a folder's only where the folder's own
    directory finds one entry under both, `..` folded first. Where inside refuses, as for a write reaching an include
    or the folder holding the global configuration, `may_lie_in` counts each spelling it folds to the folder's, by
    case as NTFS's letter table or Unicode's case folding maps it and by composition, asking no directory."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="guard-within-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def test_the_guard_compares_through_path_containment(self) -> None:
        self.assertIs(vars(hub_guard)["within"], path_containment.within)
        self.assertIs(vars(hub_guard)["may_lie_in"], path_containment.may_lie_in)

    def test_a_non_ascii_case_or_unicode_form_variant_of_a_missing_folder_admits_nothing_and_refuses(self) -> None:
        # Every platform: no directory holds the folder, so none finds one entry under both spellings. A site where
        # inside admits keeps the variant apart, and refuses; a site where inside refuses takes it for the folder, and
        # refuses too, since APFS and NTFS will open the folder under it once it is made.
        for folder, variant in VARIANTS:
            with self.subTest(folder=folder, variant=variant):
                self.assertFalse(path_containment.within(self.root / variant / "x", self.root / folder))
                self.assertTrue(path_containment.may_lie_in(self.root / variant / "x", self.root / folder))
                self.assertTrue(path_containment.within(self.root / folder / "x", self.root / folder))

    def test_a_variant_of_a_folder_its_directory_keeps_apart_is_not_inside_it(self) -> None:
        # A file system that keeps the two spellings apart, as Linux's keep case and forms and NTFS keeps forms, shows
        # it as it is; where the directory takes both for one entry, as APFS does both and NTFS does case, its lookup
        # is made to answer as one that keeps them apart. Both hold on every platform.
        for folder, variant in VARIANTS:
            with self.subTest(folder=folder, variant=variant):
                (self.root / folder).mkdir()
                with contextlib.ExitStack() as stack:
                    if (self.root / variant).exists():
                        stack.enter_context(mock.patch.object(path_keys, "_one_entry", return_value=False))
                    self.assertFalse(path_containment.within(self.root / variant / "x", self.root / folder))
                self.assertTrue(path_containment.within(self.root / folder / "x", self.root / folder))

    def test_a_dot_dot_that_leaves_the_folder_is_folded_before_the_parts_are_compared(self) -> None:
        # Every platform: the folder is a parent of `<folder>/..`, but `<folder>/../other` names other.
        folder = self.root / "hub"
        self.assertFalse(path_containment.within(folder / ".." / "other", folder))
        self.assertTrue(path_containment.within(self.root / "other" / ".." / "hub" / "x", folder))

    @unittest.skipUnless(sys.platform == "win32", "only Windows reads a trailing dot and the \\\\?\\ prefix")
    def test_a_trailing_dot_is_compared_as_written_and_the_extended_prefix_is_set_aside_on_windows(self) -> None:
        folder = self.root / "hub"
        folder.mkdir()
        self.assertFalse(path_containment.within(Path(f"{folder}."), folder))
        self.assertTrue(path_containment.within(Path(f"\\\\?\\{folder}\\x"), folder))


# Each folder name with a spelling that differs only in a non-ASCII letter's case, or only in Unicode form.
VARIANTS = (("hüb", "HÜB"), (unicodedata.normalize("NFC", "café"), unicodedata.normalize("NFD", "café")))


class ContractListTests(unittest.TestCase):
    """Each list of names the guard's section of docs/parallel-sessions.md gives is the set tools/hub_guard.py reads."""

    def test_the_forms_the_hub_allows_are_the_read_only_forms(self) -> None:
        listed = contract_names("The rows of `READ_ONLY_FORMS` are", ". Most read")
        self.assertEqual(len(listed), len(set(listed)))
        self.assertEqual(sorted(hub_guard.READ_ONLY_FORMS), sorted(listed))

    def test_the_file_tools_are_the_ones_the_guard_judges_by_their_path(self) -> None:
        self.assertEqual(sorted(hub_guard.FILE_TOOLS), sorted(contract_names("**File tools.**", "is refused when")))

    def test_the_hook_matches_exactly_the_tools_the_guard_reads(self) -> None:
        settings = json.loads((REPOSITORY_ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
        (group,) = settings["hooks"]["PreToolUse"]
        self.assertEqual(sorted({*hub_guard.FILE_TOOLS, *hub_guard.SHELL_READERS}), sorted(group["matcher"].split("|")))
        self.assertEqual(
            ["Bash", "Edit", "Monitor", "NotebookEdit", "PowerShell", "Write"], sorted(group["matcher"].split("|"))
        )

    def test_the_refs_that_shadow_origin_main_are_the_guard_s(self) -> None:
        named = contract_names("(`FAST_FORWARD_SHADOWS`:", "), or when git cannot list them")
        self.assertEqual(sorted(hub_guard.FAST_FORWARD_SHADOWS), sorted(named))
        # Pinned against literals: the refs gitrevisions reads `origin/main` as before or beside the remote one.
        self.assertEqual(
            {"refs/origin/main", "refs/tags/origin/main", "refs/heads/origin/main", "refs/remotes/origin/main/HEAD"},
            set(hub_guard.FAST_FORWARD_SHADOWS),
        )

    def test_the_fast_forward_options_are_the_guard_s(self) -> None:
        named = set(contract_names("`merge --ff-only origin/main`, each also with", "; the target is named in full"))
        pull, merge = hub_guard.READ_ONLY_FORMS["pull"], hub_guard.READ_ONLY_FORMS["merge"]
        self.assertEqual(sorted(named | {"--ff-only"}), sorted(pull.flags))
        self.assertEqual(sorted(named - {"--no-rebase"} | {"--ff-only"}), sorted(merge.flags))
        self.assertEqual((frozenset(), frozenset()), (pull.valued | pull.attached, merge.valued | merge.attached))

    def test_git_s_options_with_a_value_are_the_ones_the_guard_reads(self) -> None:
        # The guard reads git_client's list, the one home of the options git reads a value after.
        self.assertEqual(sorted(git_client.GLOBAL_VALUE_OPTIONS), sorted(contract_names("or as the next word (", ")")))

    def test_the_git_options_that_write_or_run_and_the_settings_understood_are_the_ones_its_contract_names(
        self,
    ) -> None:
        def entries(table: Mapping[str, frozenset[str]]) -> list[str]:
            return sorted(f"{subcommand} {option}" for subcommand, options in table.items() for option in options)

        writing = contract_names("those `GIT_WRITING_OPTIONS` names:", ". Each is read in every spelling")
        self.assertEqual(entries(hub_guard.GIT_WRITING_OPTIONS), sorted(writing))
        running = contract_names("in every spelling and wherever the word stands:", ". So is a `bisect`")
        spellings = {
            subcommand: frozenset(
                {*(f"--{name}" for name in options.long), *(f"-{letter}" for letter in options.short)}
            )
            for subcommand, options in hub_guard.GIT_RUNNING_OPTIONS.items()
        }
        self.assertEqual(entries(spellings), sorted(running))
        operands = contract_names("whose words the guard cannot read as git's option parser reads them:", ", the")
        self.assertEqual(sorted(hub_guard.GIT_RUNNING_OPERANDS), sorted(operands))
        sections = contract_names("every setting of a section `GIT_SECTIONS_UNDERSTOOD` names (", ")")
        self.assertEqual(sorted(hub_guard.GIT_SECTIONS_UNDERSTOOD), sorted(sections))
        # format-patch writes there only without --stdout, which the list names beside it.
        defaults = contract_names("a word after `--` is an operand.", "(`GIT_DEFAULT_WRITES`)")
        self.assertEqual(sorted(hub_guard.GIT_DEFAULT_WRITES), sorted(set(defaults) - {"--stdout"}))
        operands = contract_names("(`GIT_DEFAULT_WRITES`), and", "at a path an operand names (`GIT_OPERAND_WRITERS`)")
        self.assertEqual(sorted(hub_guard.GIT_OPERAND_WRITERS), sorted(operands))
        unread = contract_names("form deciding.", "lets a")
        self.assertEqual(entries({key: row.modes for key, row in hub_guard.GIT_UNREAD_MODES.items()}), sorted(unread))

    def test_the_powershell_commands_the_guard_reads_are_the_ones_its_contract_names(self) -> None:
        named = contract_names("these cmdlets, by its name or an alias PowerShell gives it:", "Every other node")
        cmdlets = {name for name in hub_guard.POWERSHELL_COMMANDS.values() if "-" in name}
        self.assertEqual(sorted(cmdlets), sorted(name.casefold() for name in named if "-" in name))

    def test_the_reading_time_and_the_nesting_limit_are_pinned(self) -> None:
        settings = json.loads((REPOSITORY_ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
        [hook] = settings["hooks"]["PreToolUse"][0]["hooks"]
        self.assertEqual(
            (4, 15, 10.0, 30, "block"),
            (
                hub_guard.NESTING_LIMIT,
                hub_guard.READING_SECONDS,
                worktrees.GUARD_GIT_TIMEOUT_SECONDS,
                hook["timeout"],
                hook["onFailure"],
            ),
        )
        document = (REPOSITORY_ROOT / "docs" / "parallel-sessions.md").read_text(encoding="utf-8")
        self.assertIn("more than four deep", document)
        self.assertIn("within 15 seconds", document)


class WorkflowTests(GuardTestCase):
    """The commands docs/parallel-sessions.md and docs/implementing-changes.md tell a session to run stay allowed."""

    def test_the_documented_commands_are_allowed_from_a_worktree_in_both_shells(self) -> None:
        for command in (
            "python tools/worktrees.py new fix thing",
            "python tools/worktrees.py list",
            "git fetch origin main",
            "git rebase origin/main",
            "git merge origin/main",
            "git add -A",
            'git commit -m "fix(tools): a message"',
            "git commit -F - <<'EOF'\nfix(tools): a message\n\nWith a body.\nEOF",
            "git push -u origin HEAD",
            "git push",
            "git pull",
            "gh pr create --title 'refactor(tools): x' --body-file body.md",
            "gh pr update-branch",
            "gh pr merge --auto --squash",
            "python -m ruff format --check tools/worktrees.py",
            "python -m ruff check tools/worktrees.py",
            "python -B tests/run_validation.py -k worktrees",
            "python -B tests/run_validation.py --shard 1/4 --full",
            "git stash push -u -m my-tag",
            "git status --short && git diff --stat",
        ):
            for shell in (self.bash, self.powershell):
                with self.subTest(command=command, shell=shell.__name__):
                    if shell == self.powershell and "<<" in command:
                        continue
                    self.assertIsNone(shell(command, self.tree))
                    self.assertNotIn("could not", self.stderr)

    def test_the_documented_hub_commands_are_allowed_in_the_hub(self) -> None:
        # Each git command a document or a repository skill tells the hub to run, as the document writes it, and the
        # same command with its placeholders filled in; the guard must allow each from the hub through both shells.
        # The repository skills that work on the hub, repo-cleanup and shepherd-pull-requests, and tools/worktrees.py,
        # run git from Python, whose git calls the hook never sees; the hook judges only the command line that starts
        # their Python, as any unlisted program's (WriteGuardTests), so the git commands a session types are these.
        # repo-cleanup's sweep names the folder that holds the hub, so in a guarded clone it runs from outside it.
        for document, written, command in (
            ("CLAUDE.md", "`git worktree remove <path>`", "git worktree remove '.claude/worktrees/feat-demo'"),
            ("CLAUDE.md", "`git branch -D <kind>/<name>`", "git branch -D 'feat/demo'"),
            ("CLAUDE.md", "`git fetch origin main`", "git fetch origin main"),
            (
                "docs/parallel-sessions.md",
                "git worktree remove '.claude/worktrees/<kind>-<name>'",
                "git worktree remove '.claude/worktrees/feat-demo'",
            ),
            ("docs/parallel-sessions.md", "git branch -D '<kind>/<name>'", "git branch -D 'feat/demo'"),
            ("docs/parallel-sessions.md", "python tools/worktrees.py list", "python tools/worktrees.py list"),
            (".github/CONTRIBUTING.md", "git pull --ff-only origin main", "git pull --ff-only origin main"),
            (".github/CONTRIBUTING.md", "git fetch origin main --tags", "git fetch origin main --tags"),
            ("docs/installation.md", "git pull --ff-only origin main", "git pull --ff-only origin main"),
            ("docs/implementing-changes.md", "`git pull --ff-only origin main`", "git pull --ff-only origin main"),
            ("docs/implementing-changes.md", "`git merge --ff-only origin/main`", "git merge --ff-only origin/main"),
            ("docs/code-review-operations.md", "`git ls-remote origin HEAD`", "git ls-remote origin HEAD"),
            ("README.md", "`git pull --ff-only origin main`", "git pull --ff-only origin main"),
            ("docs/parallel-sessions.md", "`switch main`", "git switch main"),
            ("docs/parallel-sessions.md", "`checkout main`", "git checkout -q main"),
            # The remedies the deployer prints, and its recovery guide repeats, for a deployment, which runs from
            # the hub.
            ("deployer/manifest.py", "'git pull --ff-only origin main'", "git pull --ff-only origin main"),
            ("docs/recovery.md", "`git pull --ff-only origin main`", "git pull --ff-only origin main"),
            ("deployer/source.py", "'git show HEAD:source.json'", "git show HEAD:source.json"),
        ):
            text = (REPOSITORY_ROOT / document).read_text(encoding="utf-8")
            with self.subTest(document=document, written=written):
                self.assertIn(written, text)
            for shell in (self.bash, self.powershell):
                with self.subTest(command=command, shell=shell.__name__):
                    self.assertIsNone(shell(command, self.hub))
                    self.assertNotIn("could not", self.stderr)
        for command in ("git fetch --prune origin", "git status --short", "git log --oneline -5", "git worktree list"):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.hub))


class ReadOnlyFormTests(GuardTestCase):
    """A git call that acts on a guarded hub is allowed only in a form READ_ONLY_FORMS declares."""

    def refused_in_the_hub(
        self, commands: Sequence[str], reason: str | None = "is not a read-only form the hub allows"
    ) -> None:
        for command in commands:
            for shell in (self.bash, self.powershell):
                with self.subTest(command=command, shell=shell.__name__):
                    self.assertEqual("deny", shell(command, self.hub))
                    if reason is not None:
                        self.assertIn(reason, self.reason)
            with self.subTest(command=command, cwd="-C from outside"):
                outside = self.root / "outside"
                outside.mkdir(exist_ok=True)
                words = command.removeprefix("git ")
                self.assertEqual("deny", self.bash(f'git -C "{self.hub}" {words}', outside))

    def test_reflog_s_writing_forms_are_refused(self) -> None:
        self.refused_in_the_hub(
            (
                "git reflog delete --updateref 'refs/heads/main@{0}'",
                "git reflog delete --rewrite 'refs/heads/main@{0}'",
                "git reflog delete --update 'refs/heads/main@{0}'",
                "git reflog delete --updateref 'main@{0}'",
                "git reflog expire --updateref --expire=now refs/heads/main",
                "git reflog expire --expire=now --all",
                "git reflog --updateref",
                "git reflog drop",
            )
        )

    def test_apply_is_allowed_only_to_check_or_describe_a_patch(self) -> None:
        self.refused_in_the_hub(
            (
                "git apply --check --no-check change.patch",
                "git apply --check --no-che change.patch",
                "git apply --check --no-ch change.patch",
                "git apply --check --no-check",
                "git apply --check --no-check --index change.patch",
                "git apply --check --index change.patch",
                "git apply --check --apply change.patch",
                "git apply --check --app change.patch",
                "git apply --stat --apply change.patch",
                "git apply --chec change.patch",
                "git apply change.patch",
                "git apply change.patch -- --check",
                "git apply --check -3 change.patch",
            )
        )
        for command in ("git apply --check change.patch", "git apply --check", "git apply --stat -- change.patch"):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.hub))

    def test_a_dash_word_after_a_valued_option_written_alone_is_refused(self) -> None:
        # git takes the word after a valued option written alone as its value whatever it holds, so the guard may not
        # read a dash word there as an option of its own: --check would be --exclude's value and the patch applied, and
        # -l --format's value and origin/main or v9.9.9 a ref created.
        self.refused_in_the_hub(
            (
                "git apply --exclude --check change.patch",
                "git apply -p --check change.patch",
                "git apply --exclude -- --check change.patch",
                "git branch --format -l origin/main",
                "git tag --format -l v9.9.9",
                "git branch --contains -l origin/main",
            ),
            reason="as the value of",
        )
        for command in (
            "git apply --exclude=--check --check change.patch",
            "git apply -p1 --check change.patch",
            "git branch --format=-l",
            "git tag --format=-l -l",
            "git branch --format x -l",
        ):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.hub))

    def test_an_upstream_cannot_be_set_and_then_followed_by_a_pull(self) -> None:
        self.refused_in_the_hub(
            (
                "git branch -u feat/demo",
                "git branch --set-upstream-to=origin/feat/demo",
                "git branch --set-upstream-to origin/feat/demo main",
                "git fetch --set-upstream origin feat/demo",
                "git pull --ff-only --set-upstream origin main",
            )
        )
        self.refused_in_the_hub(("git pull --ff-only",), reason="only to origin/main, not to its upstream.")
        self.git(self.hub, "branch", "-u", "feat/demo")
        self.assertEqual("deny", self.bash("git pull --ff-only", self.hub))
        self.assertIn("only to origin/main, not to its upstream.", self.reason)
        self.assertIsNone(self.bash("git pull --ff-only origin main", self.hub))

    def test_the_writes_earlier_outside_reviews_found_stay_refused(self) -> None:
        # The writes a subcommand's option or operand makes, and the prefixes before git, that earlier passes found.
        self.refused_in_the_hub(
            (
                "git diff --output=README.md",
                "git log --outp=README.md",
                "git archive -o README.md HEAD",
                "git config coding-agent-skills.hubGuard false",
                "git interpret-trailers --in-place README.md",
                "git mailinfo README.md CLAUDE.md",
                "git merge-file README.md base other",
                "git checkout-index --prefix=docs/ -a",
                "git apply --unsafe-paths change.patch",
                "git reflog delete --updateref 'main@{0}'",
                "git replace HEAD HEAD~2",
                "git notes add -m x",
                "git tag v0.0.1",
                "git push origin main",
                "git gc",
                "git submodule status",
                "git stash",
                "git stash push -m x",
                "git worktree add -f ../x main",
                "git worktree remove -f ../x",
                "git worktree move ../x ../y",
                "git remote set-url origin https://example.invalid/x.git",
                "git remote add other https://example.invalid/x.git",
                "git switch -c other",
                "git checkout -- main",
                "git checkout feat/demo",
                "git status --porcelain=v2 --ext-diff",
                "git log --ext-diff -p",
                "git log --textconv -p",
            ),
            reason=None,
        )

    def test_a_subcommand_no_row_names_is_refused_unless_it_is_an_alias_of_a_row(self) -> None:
        self.refused_in_the_hub(("git frobnicate", "git hash-object -w README.md", "git maintenance run"))
        self.git(self.hub, "config", "alias.peek", "log --oneline -1")
        self.git(self.hub, "config", "alias.rewind", "reflog delete --updateref main@{0}")
        self.assertIsNone(self.bash("git peek", self.hub))
        self.assertEqual("deny", self.bash("git rewind", self.hub))
        self.assertIn("is an alias", self.reason)

    def test_a_word_the_text_does_not_settle_is_refused_unless_it_is_an_operand_a_row_allows(self) -> None:
        for command in ('git log "$x"', 'git fetch origin "$x"', 'git pull --ff-only origin "$x"', 'git branch "$x"'):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.hub))
        self.assertIsNone(self.bash('git log --oneline -- "$x"', self.hub))

    def test_a_branch_the_hub_creates_is_a_task_s_and_never_shadows_origin_main(self) -> None:
        # worktree add -b origin/main creates refs/heads/origin/main, which git reads for origin/main before
        # refs/remotes/origin/main, so a later merge --ff-only origin/main would follow an unmerged commit.
        self.refused_in_the_hub(
            (
                "git worktree add -b origin/main .claude/worktrees/x feat/demo",
                "git worktree add -borigin/main .claude/worktrees/x feat/demo",
                "git worktree add -B origin/main .claude/worktrees/x feat/demo",
                "git worktree add -b main .claude/worktrees/x feat/demo",
                "git worktree add -b HEAD .claude/worktrees/x feat/demo",
                "git worktree add -b refs/remotes/origin/main .claude/worktrees/x feat/demo",
                "git worktree add -b remotes/origin/main .claude/worktrees/x feat/demo",
                "git worktree add -b topic .claude/worktrees/x feat/demo",
                "git worktree add -b fix/Upper .claude/worktrees/x feat/demo",
                "git worktree add -b -q .claude/worktrees/x feat/demo",
                "git worktree add .claude/worktrees/x feat/demo",
                "git worktree add .claude/worktrees/x",
            )
        )
        for command in (
            "git worktree add -b fix/x .claude/worktrees/fix-x origin/main",
            "git worktree add -q -b feat/new-thing .claude/worktrees/feat-new-thing main",
            "git worktree add -bfix/x .claude/worktrees/fix-x main",
        ):
            for shell in (self.bash, self.powershell):
                with self.subTest(command=command, shell=shell.__name__):
                    self.assertIsNone(shell(command, self.hub))

    def test_a_fast_forward_to_origin_main_is_refused_while_another_ref_of_that_name_exists(self) -> None:
        self.git(self.hub, "update-ref", "refs/remotes/origin/main", "main")
        self.assertIsNone(self.bash("git merge --ff-only origin/main", self.hub))
        # The two steps the review found: a hub form that created refs/heads/origin/main, then the fast-forward.
        self.assertEqual("deny", self.bash("git worktree add -b origin/main .claude/worktrees/x feat/demo", self.hub))
        for ref in ("refs/heads/origin/main", "refs/tags/origin/main", "refs/origin/main"):
            with self.subTest(ref=ref):
                self.git(self.hub, "update-ref", ref, "feat/demo")
                for shell in (self.bash, self.powershell):
                    self.assertEqual("deny", shell("git merge --ff-only origin/main", self.hub))
                    self.assertIn(f"would follow {ref}, not refs/remotes/origin/main", self.reason)
                self.assertEqual("deny", self.bash(f'git -C "{self.hub}" merge --ff-only origin/main', self.tree))
                self.assertIsNone(self.bash("git merge --ff-only origin/main", self.tree))
                self.git(self.hub, "update-ref", "-d", ref)
        self.assertIsNone(self.bash("git merge --ff-only origin/main", self.hub))
        self.assertIsNone(self.bash("git pull --ff-only origin main", self.hub))

    def test_a_fast_forward_is_refused_when_the_guard_cannot_list_the_refs_it_may_follow(self) -> None:
        self.git(self.hub, "update-ref", "refs/remotes/origin/main", "main")
        real = hub_guard.git

        def failing(stderr: str) -> Any:
            def git(cwd: Path, *arguments: str) -> git_client.GitResult:
                if arguments[:1] == ("for-each-ref",):
                    return git_client.GitResult(128, "", stderr)
                return real(cwd, *arguments)

            return git

        for stderr, said in (
            ("fatal: cannot\n  read refs\n", "(fatal: cannot read refs)."),
            # A control character, as a terminal escape, is flattened too, never handed on to the reader's terminal.
            ("fatal: \x1b[31mred\x1b[0m\n", "(fatal: [31mred [0m)."),
            ("", "(git for-each-ref exited with 128)."),
        ):
            with self.subTest(stderr=stderr), mock.patch.object(hub_guard, "git", failing(stderr)):
                for shell in (self.bash, self.powershell):
                    self.assertEqual("deny", shell("git merge --ff-only origin/main", self.hub))
                    self.assertIn("the guard could not list the refs it may follow " + said, self.reason)
        self.assertIsNone(self.bash("git merge --ff-only origin/main", self.hub))

    def test_the_branch_row_deletes_any_local_branch_and_with_r_any_remote_tracking_ref_as_it_says(self) -> None:
        # The guard holds no delete to a task's <kind>/<name> branch, since retirement deletes others too, and the row's
        # reason says so.
        for command in ("git branch -D scratch", "git branch -d feat/demo", "git branch -r -d origin/feature"):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.hub))
        reason = hub_guard.READ_ONLY_FORMS["branch"].reason
        self.assertIn("deletes any local branch git will delete, not only a task's", reason)
        self.assertIn("with -r any remote-tracking ref", reason)

    def test_an_operand_a_row_takes_none_of_and_a_delete_naming_no_branch_are_refused(self) -> None:
        for command, reason in (
            ("git remote -v origin", "it takes no operand"),
            ("git worktree list extra", "it takes no operand"),
            ("git worktree prune extra", "it takes no operand"),
            ("git count-objects x", "it takes no operand"),
            ("git version x", "it takes no operand"),
            ("git branch -D", "it deletes no branch"),
            ("git branch --delete", "it deletes no branch"),
            ("git branch -d -q", "it deletes no branch"),
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.hub))
                self.assertIn(reason, self.reason)
        for command in ("git remote", "git worktree list", "git count-objects -v", "git version"):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.hub))

    def test_a_valued_option_given_a_word_the_text_does_not_settle_is_refused(self) -> None:
        for command in ('git log -n "$x"', 'git fetch -j "$x" origin', 'git branch --contains "$x"'):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.hub))
                self.assertIn("a word the text does not settle", self.reason)
        self.assertIsNone(self.bash("git fetch -j 2 origin", self.hub))

    def test_an_option_is_read_only_spelled_in_full_and_a_bundle_only_of_flags(self) -> None:
        self.refused_in_the_hub(
            (
                "git status --shor",
                "git log --onel",
                "git branch --show-cur",
                "git branch -dm feat/demo other",
                "git fetch --pru origin",
                "git worktree list --porc",
            )
        )
        for command in ("git branch -qD feat/demo", "git log -n 3 --format=%H", "git log -3", "git status -sb"):
            with self.subTest(command=command):
                self.assertIsNone(self.bash(command, self.hub))

    def test_a_call_whose_place_the_text_does_not_settle_is_held_to_the_hub_s_forms(self) -> None:
        for command, subcommand in (
            ('cd "$x" && git push', "push"),
            ('cd "$x" && git tag v1', "tag"),
            ('git -C "$x" reflog delete "main@{0}"', "reflog"),
        ):
            with self.subTest(command=command):
                self.assertEqual("deny", self.bash(command, self.tree))
                self.assertIn(UNPLACED.format(subcommand), self.reason)
        self.assertIsNone(self.bash('cd "$x" && git status', self.tree))


class GuardGitTests(unittest.TestCase):
    def runner(self) -> tuple[list[tuple[list[str], float]], Any]:
        """A runner for worktrees.CLIENT, which the guard runs git through, that records each command and its limit."""
        calls: list[tuple[list[str], float]] = []

        def run(command: Sequence[str], timeout: float) -> git_client.GitResult:
            calls.append((list(command), timeout))
            return git_client.GitResult(0, "", "")

        return calls, run

    def test_the_guards_git_calls_are_bounded_inside_the_hooks_timeout_and_new_and_list_by_the_clients(self) -> None:
        settings = json.loads((REPOSITORY_ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
        [hook] = settings["hooks"]["PreToolUse"][0]["hooks"]
        self.assertLess(worktrees.GUARD_GIT_TIMEOUT_SECONDS, hook["timeout"])
        calls, run = self.runner()
        with mock.patch.object(worktrees.CLIENT, "runner", run):
            hub_guard.guard_enabled(Path("a hub"))
            git_worktrees.list_worktrees(worktrees.CLIENT, Path("a hub"))
            git_worktrees.changed_paths(worktrees.CLIENT, Path("a checkout"))
        self.assertEqual(
            [
                worktrees.GUARD_GIT_TIMEOUT_SECONDS,
                git_client.DEFAULT_TIMEOUT_SECONDS,
                git_client.DEFAULT_TIMEOUT_SECONDS,
            ],
            [timeout for _, timeout in calls],
        )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("/srv/trace", True),
        # git reads a backslash as a separator and a drive as absolute, as git for Windows does.
        ("C:\\x\\trace", True),
        ("C:/x", True),
        ("\\\\host\\share\\t", True),
        ("relative.txt", False),
        ("af_unix:/tmp/s", False),
        ("1", False),
    ],
)
def test_a_trace_value_names_a_file_git_writes_when_git_reads_it_as_absolute(value: str, expected: bool) -> None:
    assert hub_guard.git_writes_trace_at(value) is expected


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        (None, None),
        ("git", "git"),
        ("GIT.EXE", "git"),
        ("/c/Program Files/Git/cmd/Git.Exe", "git"),
        ("codex.cmd", "codex.cmd"),
        # Only Windows separates a path with a backslash.
        *([("C:\\Program Files\\Git\\cmd\\git.exe", "git")] if platform_support.WINDOWS else []),
    ],
)
def test_a_command_is_named_lower_cased_without_its_directory_or_exe(word: str | None, expected: str | None) -> None:
    assert expected == hub_guard.command_name(word)


def test_git_builtins_reads_each_line_git_lists_as_one_name_and_nothing_from_a_failure() -> None:
    # git --list-cmds=builtins prints one name a line; a line is split on "\n" alone, never on other whitespace.
    listing = "add\nam\ncommit tree\nx\ty\n"  # a line holding a space or a tab stays one name
    answers = [git_client.GitResult(0, listing, ""), git_client.GitResult(129, "", "unknown option\n")]
    expected_sets: tuple[frozenset[str], ...] = (frozenset({"add", "am", "commit tree", "x\ty"}), frozenset())
    for answer, expected in zip(answers, expected_sets, strict=True):
        hub_guard.git_builtins.cache_clear()
        with mock.patch.object(hub_guard, "git", return_value=answer):
            assert hub_guard.git_builtins() == expected
    hub_guard.git_builtins.cache_clear()
    assert {"grep", "diff", "status"} <= hub_guard.git_builtins()


class GitDirectoryNameTests(unittest.TestCase):
    def test_a_git_directory_is_named_as_its_file_system_compares_names(self) -> None:
        # .GIT is a git directory where its folder's file system folds case, as NTFS and macOS's default APFS do,
        # and another folder where it keeps case: the file system decides, never the platform's name.
        with tempfile.TemporaryDirectory() as temporary:
            place = Path(temporary).resolve()
            (place / ".GIT").mkdir()
            for folds in (True, False):
                with (
                    self.subTest(folds=folds),
                    mock.patch.dict(path_keys._FOLDS_CASE, {str(place): folds}),
                    mock.patch.object(hub_guard, "guarded_hub_of_repository", return_value=place) as of_repository,
                    mock.patch.object(hub_guard, "guarded_hub_at", return_value=None),
                ):
                    self.assertEqual(folds, hub_guard.hub_protected(place / ".GIT" / "config"))
                    self.assertEqual([mock.call(place / ".GIT")] if folds else [], of_repository.call_args_list)

    def test_a_common_directory_spelled_in_another_case_is_the_hub_s_where_its_folder_folds_case(self) -> None:
        # git names the common directory as it was given, so on a folding file system .GIT is the hub's.
        with tempfile.TemporaryDirectory() as temporary:
            place = Path(temporary).resolve()
            common = place / ".GIT"
            common.mkdir()
            answer = f"{common}\n{common}\n"
            for folds in (True, False):
                hub_guard.guarded_hub_of_repository.cache_clear()
                with (
                    self.subTest(folds=folds),
                    mock.patch.dict(path_keys._FOLDS_CASE, {str(place): folds}),
                    mock.patch.object(worktrees.CLIENT, "output", return_value=answer),
                    mock.patch.object(hub_guard, "guarded_hub_at", return_value=place) as hub_at,
                ):
                    self.assertEqual(place if folds else None, hub_guard.guarded_hub_of_repository(common))
                    self.assertEqual([mock.call(place)] if folds else [], hub_at.call_args_list)
            hub_guard.guarded_hub_of_repository.cache_clear()


@pytest.mark.parametrize(
    ("prefix", "expected"),
    [("", "."), ("a", "."), ("/", "/"), ("/srv/x", "/srv/"), ("a/b", "a/"), ("C:\\x\\y", "C:\\x\\"), ("~/", "~/")],
)
def test_a_pattern_s_matches_lie_in_the_folder_before_its_last_separator(prefix: str, expected: str) -> None:
    assert expected == hub_guard.pattern_folder(prefix)


# Each name of a redirection pattern with whether it may be `..`: Bash's glob matches a leading `.` only as itself,
# and Bash 3.2 matches `.*` and `.?` to `..`, while a brace expansion may make `..` of any name holding a `.`.
@pytest.mark.parametrize(
    ("name", "climbs"),
    [
        ("..", True),
        ("a..b", True),
        (".*", True),
        (".?", True),
        (".[.]", True),
        # Bash 3.2 matches a bracket after a leading `.` to `.` in forms fnmatch does not read the same way.
        (".[^x]", True),
        (".[^a-z]", True),
        (".[!a-z]", True),
        (".[[:punct:]]", True),
        ("{.?,}", True),
        ("{a,.}", True),
        ("*", False),
        ("?", False),
        ("[.]?", False),
        (".x*", False),
        ("x.*", False),
        ("{a,b}", False),
        ("a.b", False),
    ],
)
def test_a_pattern_s_name_may_climb_where_bash_may_make_it_dot_dot(name: str, climbs: bool) -> None:
    assert climbs == hub_guard.may_climb(name)


@pytest.mark.parametrize("folder", [".", "a/", "/srv/x/"])
def test_a_climbing_pattern_s_root_is_the_drive_of_the_directory_it_is_read_from(folder: str, tmp_path: Path) -> None:
    joined = tmp_path / hub_guard.pattern_root(folder)
    assert joined == Path(joined.anchor)
    assert joined.anchor == tmp_path.anchor


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("x*", (".", hub_guard.Matches.IN_FOLDER)),
        ("a/b*.txt", ("a/", hub_guard.Matches.IN_FOLDER)),
        ("a/*/b", ("a/", hub_guard.Matches.BELOW)),
        ('a/{"b",}/c', ("a/", hub_guard.Matches.BELOW)),
        ("a/.*/b", ("/", hub_guard.Matches.BELOW)),
        # A first name in the folder the command runs in, and a `..` a quoted `.` splits, may climb as well.
        (".*/b", ("/", hub_guard.Matches.BELOW)),
        ('*/"."./b', ("/", hub_guard.Matches.BELOW)),
        ("a/*/../b", ("/", hub_guard.Matches.BELOW)),
        ('a/*/"$x"', ("/", hub_guard.Matches.BELOW)),
        ("a/*/..", ("a/", hub_guard.Matches.BELOW)),
        # A brace at the word's start whose alternative starts a path of its own lies below a root.
        ('{"/xy",}/zz', ("/", hub_guard.Matches.BELOW)),
        ("{,/xy}", ("/", hub_guard.Matches.BELOW)),
        ('{{,"/xy"},}', ("/", hub_guard.Matches.BELOW)),
        # A Git Bash drive's `/x`, the root of drive X: on Windows and `/` elsewhere, as a plain target's path reads,
        # and two drives' paths, which lie on two roots, judged below the root of the drive the command runs on.
        ("{,/x}", ("root of /x", hub_guard.Matches.BELOW)),
        ('{{,"/x"},}', ("root of /x", hub_guard.Matches.BELOW)),
        ('{"/x",}/y', ("root of .", hub_guard.Matches.BELOW)),
        ("{a,~/x}", ("/", hub_guard.Matches.BELOW)),
        ('x{"/y",}', (".", hub_guard.Matches.BELOW)),
        ("{a,b}.txt", (".", hub_guard.Matches.IN_FOLDER)),
    ],
)
def test_a_pattern_s_matches_lie_in_or_below_its_folder_unless_a_name_may_climb_out(
    target: str, expected: tuple[str, hub_guard.Matches]
) -> None:
    word = bash_syntax.simple_commands(f"echo {target}")[0].words[1]
    start = bash_syntax.expansion_start(word)
    assert start is not None
    part, offset = start
    head = "".join(each.text for each in word.parts[:part]) + word.parts[part].text[:offset]
    tail = bash_syntax.Word("", (bash_syntax.Part("text", word.parts[part].text[offset:]), *word.parts[part + 1 :]))
    folder, matches = hub_guard.pattern_match(head, tail, None)
    # A climbing pattern is judged by the root of its folder's drive, as the drive of a/ reads, a path's either way it
    # spells its separators; a root named as the root of a path is the one the platform reads it on.
    if expected[0] == "/":
        expected_folder = hub_guard.pattern_root("a/")
    elif expected[0].startswith("root of "):
        expected_folder = hub_guard.pattern_root(expected[0].removeprefix("root of "))
    else:
        expected_folder = expected[0]
    assert (Path(expected_folder), expected[1]) == (Path(folder), matches)


# Single characters a brace's alternatives may be, unquoted, more of them than the square root of the starts read.
BRACE_LETTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_+@%"


# A brace alternative at a word's start, nothing before it, with the folder whose root it lies below: a separator's
# path, read to its third character, which settles a Git Bash drive's `/d/`, or, where two separators start it, to
# its fourth separator, which ends a `//<server>/<share>/` root, so each names the root as a plain target's path
# does, a `~`'s, which is the home given or else the folder the command runs in, and a drive's.
@pytest.mark.parametrize(
    ("target", "home", "folder"),
    [
        ('{"/x",}', None, "/x"),
        ('{"\\x",}', None, "\\x"),
        ('{a,"/d/x"}', None, "/d/"),
        ('{"/xy/z",}', None, "/xy"),
        ('{"//server/share/x/y",}', None, "//server/share/"),
        # A share whose two separators differ, which Windows reads as a share as it does two of one kind.
        ('{"/\\server\\share\\x\\y",}', None, "/\\server\\share\\"),
        ("{a,~/x}", "/h/me", "/h/me"),
        ("{a,~/x}", None, "."),
        ('{"C:/x",}', None, "C:/"),
        ("{,C:x}", None, "C:/"),
        ("{,c:x}", None, "c:/"),
        ("{a,b}", None, None),
        ('{"a/C:",}', None, None),
        # An alternative read on past its brace's `}` into the text after it, as Bash joins them: a drive the close
        # splits, one a sequence's letter or a later brace's alternative completes, and an empty alternative before a
        # separator or a `~`.
        ('{"C",}":x"', None, "C:/"),
        ("{C..C}:x", None, "C:/"),
        ('{"C",}{":x",}', None, "C:/"),
        ('{x,}"/y"', None, "/y"),
        ("{x,}~/y", "/h/me", "/h/me"),
        ("{ab,cd}:x", None, None),
        # Out of a nested brace and past the one holding it; a sequence's letters in either order; a number's, which
        # start no path; and a quoted `}`, which closes nothing.
        ('{{"C",x},}":y"', None, "C:/"),
        ("{D..C}:x", None, "C:/"),
        ("{1..2}/x", None, None),
        ('{a,"b}"}/x', None, None),
        # A sequence with a step, `+` as Bash 5 reads it, and one a quote holds, which is no sequence.
        ("{C..C..1}:x", None, "C:/"),
        ("{C..C..+1}:x", None, "C:/"),
        ('{"C"..C}:x', None, None),
        # A brace holding only another, which Bash leaves; a quoted `,`, `}`, or `{`, which separates, closes, or opens
        # nothing; each alternative of a later brace; and a quoted `{` or `,`, which starts no alternative.
        ('{{"C",x}}":y"', None, None),
        ('{"C,x"}:y', None, None),
        ('{"C}",x}:y', None, "x:/"),
        ('{x,"{"}":/"', None, "x:/"),
        ('{"C",}{,":x"}', None, "C:/"),
        ('{a,b}"{/x"', None, None),
        ('{a,b}",/x"', None, None),
        # A path read through a number sequence's item, whole.
        ('{"//server/share",}{10..10}/x/y', None, "//server/share10/"),
        ('{"//server/share",}{10..10..1}/x/y', None, "//server/share10/"),
        # A `,` inside a nested brace, read from as a start after other text, which only refuses more, through the
        # braces it lies inside.
        ("{x{a,C},}:y", None, "C:/"),
        # A path an inner brace starts, where the outer brace's alternatives start none, ends with the outer brace's
        # alternative, after a brace before it too; and a `{` that opens no expansion is read from the point after it.
        ('{x{a,"/d"},b}', None, "/d"),
        ('{x{a,b}{c,"/d"},e}', None, "/d"),
        ('x{"/d/x"}', None, "/d/"),
        # A number's first and last items each start a share of their own, so its shares are several.
        ('{"//",}{9..10}/x', None, "."),
        # As many starts as are read, which are read, in a word long enough for the work (WORK_READ).
        ("{" + ",".join(BRACE_LETTERS[:64]) + "}{" + ",".join(BRACE_LETTERS[:64]) + "}" + "x" * 2048, None, None),
    ],
)
def test_a_brace_alternative_s_root_is_the_root_of_the_path_it_starts(
    target: str, home: str | None, folder: str | None
) -> None:
    tail = bash_syntax.simple_commands(f"echo {target}")[0].words[1]
    # Each root is named by the folder it is the root of, so the cases tell the folders apart on every platform.
    with mock.patch.object(hub_guard, "pattern_root", lambda each: f"root of {each}"):
        assert (None if folder is None else f"root of {folder}") == hub_guard.alternative_root(tail, home)


def test_a_separator_s_alternative_is_read_for_its_root_to_a_length_however_its_items_run() -> None:
    # A number's item is read whole, its characters counted against the length read.
    tail = bash_syntax.simple_commands('echo {"//",}{10..10}/x')[0].words[1]
    with (
        mock.patch.object(hub_guard, "pattern_root", lambda each: f"root of {each}"),
        mock.patch.object(hub_guard, "ROOT_READ", 4),
    ):
        assert hub_guard.alternative_root(tail, None) == "root of //10"


# Paths on several roots, and more starts than are read, as in the first two of the first alternative's or the path of
# a separator's, each of which only a target Bash makes several words of, and refuses, holds: the match is judged
# below the root of the drive the command runs on, as an expansion that may hold any names is.
@pytest.mark.parametrize(
    "target",
    [
        '{"/a","/b"}',
        "{/a,//b}",
        '{"/",}{A..z}{A..z}{A..z}',
        "{" + ",".join(BRACE_LETTERS) + "}{" + ",".join(BRACE_LETTERS) + "}",
    ],
)
def test_a_brace_alternative_s_root_is_the_drive_s_where_it_cannot_be_one(target: str) -> None:
    tail = bash_syntax.simple_commands(f"echo {target}")[0].words[1]
    with mock.patch.object(hub_guard, "pattern_root", lambda each: f"root of {each}"):
        assert hub_guard.alternative_root(tail, None) == "root of ."


# A brace nested deeper, a run of braces longer, and a name longer than Python's recursion limit, each read whole.
@pytest.mark.parametrize(
    ("target", "folder"),
    [
        ("{," * 1500 + '"/x"' + "}" * 1500, "/x"),
        ("{,}" * 2000 + "/x", "/x"),
        ('{"/",}' + "a" * 1100 + "/b", "/aa"),
        ('{"//",}' + "a" * 1100 + "/b", "//" + "a" * (1024 - 2)),
    ],
    ids=["nested", "run", "long name", "long share"],
)
def test_a_brace_alternative_is_read_however_deep_or_long_its_word(target: str, folder: str) -> None:
    tail = bash_syntax.simple_commands(f"echo {target}")[0].words[1]
    with mock.patch.object(hub_guard, "pattern_root", lambda each: f"root of {each}"):
        assert hub_guard.alternative_root(tail, None) == f"root of {folder}"


class CountedReads(tuple):  # type: ignore[type-arg]  # a tuple of any items, as the reader's tuples are
    """A tuple that counts the items a reader visits in it: each item an index, an iteration, a membership test, or a
    slice reaches, the slice's included."""

    visited = 0

    @override
    def __getitem__(self, key: Any) -> Any:
        found = super().__getitem__(key)
        CountedReads.visited += len(found) if isinstance(key, slice) else 1
        return found

    @override
    def __iter__(self) -> Iterator[Any]:
        for item in super().__iter__():
            CountedReads.visited += 1
            yield item

    @override
    def __contains__(self, item: object) -> bool:
        CountedReads.visited += len(self)
        return super().__contains__(item)


@pytest.fixture
def counted_reads() -> Iterator[type[CountedReads]]:
    CountedReads.visited = 0
    yield CountedReads
    CountedReads.visited = 0


# The reader visits a brace's commas a bounded number of times however many the brace holds, and each character of a
# word's nested braces at most a few times when it reads them for a sequence: a reader that scans the commas at each
# comma, or each pair's characters, does work that grows as their square. The work is counted, never timed.
@pytest.mark.parametrize("item", ["", "a"])
def test_a_brace_s_commas_are_read_a_bounded_number_of_times_however_many(
    item: str, counted_reads: type[CountedReads]
) -> None:
    commas = 2000
    tail = bash_syntax.simple_commands("echo {" + f"{item}," * commas + "/x}")[0].words[1]
    original = hub_guard.brace_expansions

    def counted(characters: tuple[tuple[str, bool], ...]) -> dict[int, hub_guard.BraceExpansion]:
        return {
            start: dataclasses.replace(brace, commas=counted_reads(brace.commas))
            for start, brace in original(characters).items()
        }

    with (
        mock.patch.object(hub_guard, "pattern_root", lambda each: f"root of {each}"),
        mock.patch.object(hub_guard, "brace_expansions", counted),
    ):
        assert hub_guard.alternative_root(tail, None) == "root of /x"
    assert counted_reads.visited <= 8 * commas


def test_nested_braces_are_read_for_a_sequence_once_each(counted_reads: type[CountedReads]) -> None:
    depth = 2000
    characters = counted_reads((character, False) for character in "{" * depth + "a..b" + "}" * depth)
    found = hub_guard.brace_expansions(characters)
    assert found[depth - 1].items == ("a", "b")
    assert counted_reads.visited <= 8 * len(characters)


# A brace whose alternatives start a share's paths of many lengths, followed by one of many alternatives, which makes
# as many words as their product: the points the reader reads are bounded by the word's length, past which the match
# is judged below the root of the drive the command runs on.
def test_a_brace_target_s_points_read_are_bounded_by_its_length() -> None:
    target = '{"//",}{' + ",".join("a" * length for length in range(1, 201)) + "}{" + "," * 2000 + "}"
    tail = bash_syntax.simple_commands(f"echo {target}")[0].words[1]
    original = hub_guard.BraceWord.steps
    calls = 0

    def counted(self: hub_guard.BraceWord, point: tuple[int, int, int, int, int]) -> Any:
        nonlocal calls
        calls += 1
        return original(self, point)

    with (
        mock.patch.object(hub_guard, "pattern_root", lambda each: f"root of {each}"),
        mock.patch.object(hub_guard.BraceWord, "steps", counted),
    ):
        assert hub_guard.alternative_root(tail, None) == "root of ."
    assert calls <= 2 * hub_guard.WORK_READ * (len(target) + 1)


# Long alternatives of different lengths before braces that make many words of each: a separator's path is read to
# three characters, which hold its root, and a share's, which may hold long names, only while the starts its points
# hold together stay in proportion to the word's length, past which the match is judged below the root of the drive
# the command runs on. The starts held are counted, never timed or weighed.
@pytest.mark.parametrize("start", ["/", "//"])
def test_a_brace_target_s_starts_held_are_bounded_by_its_length(start: str) -> None:
    alternatives = ",".join(letter * (300 + index) for index, letter in enumerate("abcd"))
    target = f'{{"{start}",}}{{{alternatives}}}' + "{a,b}" * 8
    tail = bash_syntax.simple_commands(f"echo {target}")[0].words[1]
    words: list[hub_guard.BraceWord] = []
    original = hub_guard.BraceWord.__init__

    def recorded(self: hub_guard.BraceWord, characters: tuple[tuple[str, bool], ...]) -> None:
        original(self, characters)
        words.append(self)

    with (
        mock.patch.object(hub_guard, "pattern_root", lambda each: f"root of {each}"),
        mock.patch.object(hub_guard.BraceWord, "__init__", recorded),
    ):
        assert hub_guard.alternative_root(tail, None) == "root of ."
    held = sum(len(starts) for starts in words[0].read.values())
    assert held <= 2 * hub_guard.WORK_READ * (len(target) + 1)


# Starts joined one after another are spelled as their text, and every character spelled is charged to the read's
# budget, so a start whose number named itself would raise TooManyWords rather than spell forever.
def test_a_start_joined_to_another_is_spelled_as_their_text() -> None:
    word = hub_guard.BraceWord(tuple((character, False) for character in "abcd"))
    first = word.joined("cd", 0)
    second = word.joined("ab", first)
    assert (word.spelled(first), word.spelled(second), word.spelled(0)) == ("cd", "abcd", "")


# A number of so many digits, a `{1..<digits>}` sequence, whose item a share's read joins to each start after it.
BRACE_DIGITS = "".join(str((index * 7) % 10) for index in range(1000))


# Every shape a brace target has made the reader's work outgrow the time it is given in: many commas, many short
# alternatives, deep nesting, alternatives of many lengths, long alternatives before braces making many words, a share
# read on through a long name, long number items joined to many starts, and many long starts spelled. The reader's
# work, every step it takes from a point and each start it goes on to, and each character it joins to a start or
# spells, is counted from outside it, never timed or weighed, and stays within one budget in proportion to the word's
# length, past which the match is judged below the root of the drive the command runs on.
@pytest.mark.parametrize(
    "target",
    [
        "{" + "," * 20000 + "/x}",
        "{" + "a," * 10000 + "/x}",
        "{," * 1500 + '"/x"' + "}" * 1500,
        '{"//",}{' + ",".join("a" * length for length in range(1, 201)) + "}{" + "," * 2000 + "}",
        '{"/",}{' + ",".join(letter * (300 + index) for index, letter in enumerate("abcd")) + "}" + "{a,b}" * 8,
        '{"//",}{' + ",".join(letter * (300 + index) for index, letter in enumerate("abcd")) + "}" + "{a,b}" * 8,
        '{"//",}' + "a" * 1100 + "/b",
        '{"//",}{' + ",".join(f"{{1..{BRACE_DIGITS}}}" + "{a,b}" * 8 for _ in range(3)) + "}",
        '{"//",}{' + ",".join(BRACE_LETTERS[:32]) + "}{" + ",".join(BRACE_LETTERS[:64]) + "}" + "a" * 3000,
    ],
    ids=[
        "commas",
        "short alternatives",
        "nested",
        "lengths",
        "long alternatives",
        "long shares",
        "long share",
        "numbers",
        "spelled shares",
    ],
)
def test_a_brace_target_s_reading_work_is_bounded_by_its_length(target: str) -> None:
    tail = bash_syntax.simple_commands(f"echo {target}")[0].words[1]
    work = 0
    steps, joined, spelled = hub_guard.BraceWord.steps, hub_guard.BraceWord.joined, hub_guard.BraceWord.spelled

    def counted_steps(self: hub_guard.BraceWord, point: tuple[int, int, int, int, int]) -> Any:
        nonlocal work
        following = steps(self, point)
        work += 1 + sum(1 + len(each) for each, _ in following or ())
        return following

    def counted_joined(self: hub_guard.BraceWord, each: str, rest: int) -> int:
        nonlocal work
        work += 1 + len(each)
        return joined(self, each, rest)

    def counted_spelled(self: hub_guard.BraceWord, number: int) -> str:
        nonlocal work
        spelling = spelled(self, number)
        work += 1 + len(spelling)
        return spelling

    with (
        mock.patch.object(hub_guard.BraceWord, "steps", counted_steps),
        mock.patch.object(hub_guard.BraceWord, "joined", counted_joined),
        mock.patch.object(hub_guard.BraceWord, "spelled", counted_spelled),
    ):
        hub_guard.alternative_root(tail, None)
    assert work <= 2 * hub_guard.WORK_READ * (len(target) + 1)


@functools.cache
def runner_builtins() -> tuple[tuple[int, int], frozenset[str]]:
    """The validated Bash's release, as its major and minor numbers, and the builtins it prints: Git Bash on Windows
    and the first bash on PATH elsewhere."""
    script = 'echo "${BASH_VERSINFO[0]} ${BASH_VERSINFO[1]}"; compgen -b'
    result = platform_support.run_tool([bash_agreement.find_bash(), "-c", script], separate_errors=True)
    assert result.returncode == 0, result.errors
    major, minor, *names = result.output.split()
    assert "cd" in names, f"compgen -b printed no builtins: {result.output!r}"
    return (int(major), int(minor)), frozenset(names)


def test_every_builtin_bash_prints_is_followed_not_followed_or_moves_nothing() -> None:
    release, names = runner_builtins()
    catalogue = names | PINNED_BUILTINS
    tables = {
        "FOLLOWED_BUILTINS": set(hub_guard.FOLLOWED_BUILTINS),
        "BUILTINS_NOT_FOLLOWED": set(hub_guard.BUILTINS_NOT_FOLLOWED),
        "MOVES_NOTHING": set(hub_guard.MOVES_NOTHING),
    }
    decided = set().union(*tables.values())
    assert sorted(catalogue - decided) == [], (
        "decide each in tools/hub_guard.py: FOLLOWED_BUILTINS, BUILTINS_NOT_FOLLOWED, or MOVES_NOTHING with its reason"
    )
    assert sorted(names - PINNED_BUILTINS) == [], "pin each in PINNED_BUILTINS"
    if release >= PINNED_FROM_BASH:
        assert sorted(PINNED_BUILTINS - names) == [], f"Bash {release} no longer has these: unpin and undecide each"
    assert sorted(decided - catalogue) == [], "remove each from its table: no Bash has it"
    for (first, one), (second, other) in itertools.combinations(tables.items(), 2):
        assert sorted(one & other) == [], f"each is in both {first} and {second}"


# Each builtin that runs text in the shell itself, with the text that moves it, where `$2` is the folder to move to.
MOVING_TEXT = {
    "mapfile": """mapfile -C 'cd "$2"; :' -c 1 <<< x""",
    "readarray": """readarray -C 'cd "$2"; :' -c 1 <<< x""",
    # A function compgen -F runs is given the command, the word, and the word before as its own $1 to $3.
    "compgen": """target="$2"; g() { cd "$target"; }; compgen -F g x > /dev/null 2>&1""",
    "jobs": 'jobs -x cd "$2"',
}


def probe_folders(root: Path) -> list[str]:
    """A folder to start in and one to move to, under root, as the validated Bash names them."""
    start, target = root / "start", root / "target"
    start.mkdir()
    target.mkdir()
    return [platform_support.normalize(start), platform_support.normalize(target)]


@pytest.mark.parametrize("name", list(MOVING_TEXT))
def test_a_builtin_the_guard_does_not_follow_for_its_callback_moves_the_shell_in_bash_itself(
    name: str, tmp_path: Path
) -> None:
    # Bash runs the callback in the shell itself, so the shell ends in the folder the callback moved to; a Bash that
    # has no such builtin, as Bash 3.2 has no mapfile, is not asked.
    assert name in hub_guard.BUILTINS_NOT_FOLLOWED
    if name not in runner_builtins()[1]:
        return
    script = f'cd "$1" && {MOVING_TEXT[name]}; [ "$(pwd -P)" = "$(cd "$2" && pwd -P)" ] && echo moved || echo stayed'
    command = [bash_agreement.find_bash(), "-c", script, "probe", *probe_folders(tmp_path)]
    result = platform_support.run_tool(command)
    assert result.output.split()[-1:] == ["moved"], result.output


def test_dirs_c_clears_the_stack_so_a_later_popd_stays_in_bash_itself(tmp_path: Path) -> None:
    script = (
        'cd "$1" && pushd "$2" > /dev/null && dirs -c; popd > /dev/null 2>&1; '
        '[ "$(pwd -P)" = "$(cd "$2" && pwd -P)" ] && echo stayed || echo moved'
    )
    command = [bash_agreement.find_bash(), "-c", script, "probe", *probe_folders(tmp_path)]
    result = platform_support.run_tool(command)
    assert result.output.split()[-1:] == ["stayed"], result.output


@pytest.mark.parametrize("name", sorted(hub_guard.MOVES_NOTHING))
def test_a_builtin_that_moves_nothing_runs_no_cd_its_words_name_in_bash_itself(name: str, tmp_path: Path) -> None:
    # Given words that would move the shell if the builtin ran them as a command, alone and after the -x and -c
    # options some builtins take to run one, the shell stays, or the builtin ends it, so nothing after it runs there.
    if name not in runner_builtins()[1]:
        return
    folders = probe_folders(tmp_path)
    for form in (f'{name} cd "$2"', f'{name} -x cd "$2"', f'{name} -c cd "$2"'):
        body = f"f() {{ {form}; }}; f" if name in {"local", "return"} else form
        script = f'cd "$1" && {body}; [ "$(pwd -P)" = "$(cd "$2" && pwd -P)" ] && echo moved || echo stayed'
        result = platform_support.run_tool([bash_agreement.find_bash(), "-c", script, "probe", *folders])
        assert result.output.split()[-1:] != ["moved"], (form, result.output)


def moving_probe(tmp_path: Path, function: str, text: str) -> tuple[str, str]:
    """Where the validated Bash ends after text, run by a bash that starts in one folder and is handed, exported, the
    function f, whose body is `function`, which may name the other folder as $TARGET, and the first as $1; with RUN
    naming eval. Gives the folder text may move to and the one Bash ends in, each as its pwd -P prints it."""
    start, target = probe_folders(tmp_path)
    script = tmp_path / "probe.sh"
    script.write_bytes(f"{text}\npwd -P\n".encode())
    outer = (
        f'cd "$2" && pwd -P && cd "$1" && export TARGET="$2" && f() {{ {function}; }} && export -f f && '
        'RUN=eval exec "$BASH" "$3" "$1"'
    )
    command = [bash_agreement.find_bash(), "-c", outer, "probe", start, target, platform_support.normalize(script)]
    lines = platform_support.run_tool(command, separate_errors=True).output.splitlines()
    assert len(lines) >= 2, lines
    return lines[0], lines[-1]


@pytest.mark.parametrize("call", EXPORTED_FUNCTION_CALLS)
def test_an_exported_function_moves_the_shell_from_every_compound_command(call: str, tmp_path: Path) -> None:
    target, ended = moving_probe(tmp_path, 'cd "$TARGET"', f"{call} > /dev/null 2>&1")
    assert ended == target


@pytest.mark.parametrize("call", EXPORTED_FUNCTION_COPIES)
def test_an_exported_function_in_a_copy_of_the_shell_moves_nothing_after_it(call: str, tmp_path: Path) -> None:
    target, ended = moving_probe(tmp_path, 'cd "$TARGET"', f"{call} > /dev/null 2>&1")
    assert ended != target


@pytest.mark.parametrize("index", range(len(unread_code_forms(""))))
def test_code_bash_defines_moves_the_shell_after_a_later_cd(index: int, tmp_path: Path) -> None:
    # The code each form leaves runs at `g`, or before every command, after the cd back to where the shell started.
    form = unread_code_forms("$TARGET")[index]
    target, ended = moving_probe(tmp_path, "trap 'cd \"$TARGET\"' DEBUG", f'{form}\ncd "$1"\ng > /dev/null 2>&1')
    assert ended == target


def test_a_powershell_script_file_moves_the_session_it_runs_in(tmp_path: Path) -> None:
    # PowerShell runs a script file in the session, by its path or by &, so a Set-Location in it outlives it.
    start, target = tmp_path / "start", tmp_path / "target"
    start.mkdir()
    target.mkdir()
    script = tmp_path / "move.ps1"
    script.write_bytes(f"Set-Location -LiteralPath '{target}'\n".encode())
    pwsh = platform_support.find_pwsh(os.environ.get("PATH", ""))
    assert pwsh is not None
    for call in (f"& '{script}'", f"'{script}' | ForEach-Object {{ & $_ }}"):
        text = f"Set-Location -LiteralPath '{start}'; {call}; (Get-Location).ProviderPath"
        result = platform_support.run_tool([pwsh, "-NoProfile", "-NonInteractive", "-Command", text])
        assert Path(result.output.splitlines()[-1]).resolve() == target.resolve(), result.output


def test_a_join_keeps_each_entry_both_stacks_settle_and_no_more() -> None:
    first, second, third = (Path(name).resolve() for name in ("/a", "/b", "/c"))
    Directory = hub_guard.Directory
    # Equal lengths: an entry the two differ on is one the text does not settle; the rest stay, and so does the end.
    joined = hub_guard.joined(Directory(first, (second, third)), Directory(first, (second, first)))
    assert joined == Directory(first, (second, None), known_below=True)
    # Unequal lengths, even with a common prefix: no entry is settled, and the stack below them is not known.
    joined = hub_guard.joined(Directory(first, (second, third)), Directory(first, (second,)))
    assert joined == Directory(first, (None,), known_below=False)
    # Places that differ leave the place unsettled, whatever the stacks agree on.
    assert hub_guard.joined(Directory(first, (second,)), Directory(third, (second,))) == Directory(None, (second,))
    assert hub_guard.joined(Directory(first), hub_guard.UNKNOWN) == hub_guard.UNKNOWN


def test_every_builtin_the_guard_decides_names_why() -> None:
    for table in (hub_guard.BUILTINS_NOT_FOLLOWED, hub_guard.MOVES_NOTHING):
        assert [name for name, reason in table.items() if not reason.strip()] == []


@pytest.mark.parametrize("name", ["cd", "pushd"])
def test_a_cd_given_two_directories_goes_to_the_first_or_stays_in_bash_itself(name: str, tmp_path: Path) -> None:
    # The guard reads a failure as staying put and a success as a move the text does not settle, which covers every
    # Bash it reads: the validated Bash and, where it is there, macOS's /bin/bash, a Bash 3.2 that moves.
    folders = probe_folders(tmp_path)
    script = (
        f'cd "$1" && {name} "$2" x > /dev/null 2>&1; status=$?; '
        '[ "$(pwd -P)" = "$(cd "$2" && pwd -P)" ] && where=moved || where=stayed; '
        'echo "${BASH_VERSINFO[0]} $status $where"'
    )
    shells = [bash_agreement.find_bash(), *(["/bin/bash"] if Path("/bin/bash").is_file() else [])]
    for shell in shells:
        result = platform_support.run_tool([shell, "-c", script, "probe", *folders])
        major, status, where = result.output.split()[-3:]
        assert (status == "0") == (where == "moved"), (shell, result.output)
        if major == "3":
            assert where == "moved", (shell, result.output)


# ksh has no pushd.
@pytest.mark.parametrize(("shell", "name"), [("zsh", "cd"), ("zsh", "pushd"), ("ksh", "cd")])
def test_a_cd_given_two_words_replaces_the_first_in_the_path_or_stays_in_zsh_and_ksh(
    shell: str, name: str, tmp_path: Path
) -> None:
    # zsh and ksh, which the guard reads as Bash, take `cd OLD NEW` as the current path with OLD replaced by NEW, so a
    # success lands where the words alone do not say, and a failure stays; a host without the shell is not asked.
    program = shutil.which(shell)
    if program is None:
        return
    folders = probe_folders(tmp_path)
    check = '[ "$(pwd -P)" = "$(cd "$2" && pwd -P)" ] && echo moved || echo stayed'
    for words, expected in (("start target", "moved"), ("absent x", "stayed")):
        script = f'cd "$1" && {name} {words} > /dev/null 2>&1; {check}'
        result = platform_support.run_tool([program, "-c", script, "probe", *folders])
        assert result.output.split()[-1:] == [expected], (shell, name, words, result.output)
