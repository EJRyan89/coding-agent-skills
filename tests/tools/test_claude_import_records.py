"""Regression suite for tools/claude_import_records.py, with Claude Code replaced by a stand-in.

No test starts Claude Code. The stand-in lists, as `/context` does, CLAUDE.md and each file its text names after an @
that is there, unless its ending is .png. Most tests answer as it would without starting a program; the sandbox's own
test starts it as a program inside macOS's sandbox, which no other platform has.
"""

from __future__ import annotations

import errno
import json
import os
import re
import shlex
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import atomic_file
from filling_disk import filling_disk

from deployer import platform_support
from tools import claude_import_records as records
from tools import claude_stream, runtime_canary
from tools.runtime_canary import Completed

STAND_IN = r"""
import json, os, re, sys
from pathlib import Path
if "--version" in sys.argv:
    print("9.8.7 (Claude Code)")
    raise SystemExit
here = Path.cwd()
names = re.findall(r"@([^\s`]+)", (here / "CLAUDE.md").read_text(encoding="utf-8"))
there = [name for name in names if (here / name).is_file() and not name.endswith(".png")]
files = [{"path": str(here / name), "type": "Project"} for name in ["CLAUDE.md", *there]]
print(json.dumps({"type": "system", "subtype": "init"}))
print(json.dumps({"type": "assistant", "context_usage": {"memory_files": files}}))
"""
EXECUTABLE = "/opt/claude"
DENIED = [errno.EPERM] * 6


def usage(project: Path, names: list[str]) -> str:
    files = [{"path": f"{project}/{name}"} for name in names]
    return json.dumps({"type": "assistant", "context_usage": {"memory_files": files}}) + "\n"


class StandIn:
    """Answers the denial probe with `denials`, as its list or as a whole answer, --version, and /context, as `context`
    when it is given."""

    def __init__(self, denials: object = None, context: Callable[[Path], Completed] | None = None) -> None:
        self.denials = DENIED if denials is None else denials
        self.context = context or self.listing
        self.commands: list[list[str]] = []
        self.environments: list[dict[str, str]] = []

    @staticmethod
    def listing(project: Path) -> Completed:
        names = re.findall(r"@([^\s`]+)", (project / "CLAUDE.md").read_text(encoding="utf-8"))
        there = [name for name in names if (project / name).is_file() and not name.endswith(".png")]
        return Completed(0, usage(project, ["CLAUDE.md", *there]), "")

    def __call__(self, arguments: list[str], cwd: Path, environment: dict[str, str], timeout: float) -> Completed:
        self.commands.append(arguments)
        self.environments.append(environment)
        if records.DENIAL_PROBE in arguments:
            probed = self.denials
            return probed if isinstance(probed, Completed) else Completed(0, json.dumps(probed), "")
        if "--version" in arguments:
            return Completed(0, "9.8.7 (Claude Code)\n", "")
        return self.context(cwd)


class RecordCase(unittest.TestCase):
    @override
    def setUp(self) -> None:
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.root = Path(held.name).resolve()
        # A run's PATH is cut by where GitHub CLI and Node.js are, which is this machine's own affair: neither is found.
        self.programs: dict[tuple[str, str], str] = {}
        looked = mock.patch.object(platform_support, "find_on_path", side_effect=self.found)
        looked.start()
        self.addCleanup(looked.stop)
        (self.root / records.FOLDER).mkdir(parents=True)
        self.record("claude-code-loads.json", [("See @a.md\n", ["a.md"])])
        self.record("port-acceptance.json", [("No import\n", []), ("See @c.png\n", ["c.png"])])

    def found(self, name: str, search_path: str) -> str | None:
        return self.programs.get((name, search_path))

    def record(self, name: str, held: list[tuple[str, list[str]]]) -> None:
        documents = [{"text": text, "loads": loads} for text, loads in held]
        self.path(name).write_text(json.dumps({"claude_code": "1.0.0", "documents": documents}), encoding="utf-8")

    def path(self, name: str) -> Path:
        return self.root / records.FOLDER / name

    def lines(self, runner: records.Starter, *, writing: bool = False) -> list[str]:
        return list(records.run(self.root, EXECUTABLE, writing=writing, workers=2, runner=runner))

    def refusal(self, runner: records.Starter, *, writing: bool = True) -> str:
        before = [self.path(name).read_bytes() for name in records.FILES]
        with self.assertRaises(records.RecordError) as raised:
            self.lines(runner, writing=writing)
        self.assertEqual(before, [self.path(name).read_bytes() for name in records.FILES])
        return str(raised.exception)


class RunTests(RecordCase):
    def test_each_document_whose_loads_changed_is_named_and_nothing_is_written(self) -> None:
        self.record("port-acceptance.json", [("See `x` @b.md\n", ["b.md"]), ("See @c.png\n", ["c.png"])])
        before = self.path("port-acceptance.json").read_bytes()
        lines = self.lines(StandIn())
        self.assertEqual(
            [
                'DENIED "reading ~/.claude"',
                'DENIED "reading ~/.claude.json"',
                'DENIED "reading ~/Library/Keychains"',
                'DENIED "writing in ~/.claude"',
                'DENIED "writing in ~"',
                'DENIED "a network connection"',
                "VERSION 9.8.7",
                "READ claude-code-loads.json 1 0",
                'DIFFERS port-acceptance.json 1 ["c.png"] []',
                "READ port-acceptance.json 2 1",
            ],
            lines,
        )
        self.assertEqual(before, self.path("port-acceptance.json").read_bytes())

    def test_write_records_the_version_and_what_loads_in_the_files_shape(self) -> None:
        self.record("port-acceptance.json", [("\ufeffSee @c.png and @b.md\n", ["c.png"])])
        lines = self.lines(StandIn(), writing=True)
        self.assertEqual(["WROTE claude-code-loads.json", "WROTE port-acceptance.json"], lines[-2:])
        self.assertEqual(
            '{\n  "claude_code": "9.8.7",\n  "documents": [\n    {\n'
            '      "text": "\\ufeffSee @c.png and @b.md\\n",\n'
            '      "loads": [\n        "b.md"\n      ]\n    }\n  ]\n}\n',
            self.path("port-acceptance.json").read_text(encoding="utf-8"),
        )

    def test_what_a_document_loads_is_gathered_from_every_run_it_needs_each_path_once(self) -> None:
        self.record("port-acceptance.json", [("See @d and @d/a and @d/a/b.md and @c.md\n", [])])
        runner = StandIn()
        self.lines(runner, writing=True)
        documents = json.loads(self.path("port-acceptance.json").read_text(encoding="utf-8"))["documents"]
        self.assertEqual(["c.md", "d", "d/a", "d/a/b.md"], sorted(documents[0]["loads"]))
        runs = [command for command in runner.commands if "/context" in command]
        self.assertEqual(5, len(runs), "the plain import, the other file's document, and three runs of this one")

    def test_the_committed_records_are_in_the_shape_it_writes(self) -> None:
        for name in records.FILES:
            text = (runtime_canary.REPOSITORY_ROOT / records.FOLDER / name).read_text(encoding="utf-8")
            held = records.documents(runtime_canary.REPOSITORY_ROOT, name)
            self.assertEqual(text, records.record_text(json.loads(text)["claude_code"], held), name)

    def test_no_document_is_read_unless_every_denial_is_shown(self) -> None:
        for denials, reason in (
            ([errno.EPERM] * 5 + [None], "the sandbox did not refuse a network connection"),
            ([errno.ENOENT, *[errno.EPERM] * 5], "the sandbox did not refuse reading ~/.claude"),
            ([errno.EPERM], "the sandbox could not be tried: [1]"),
            ("no list", 'the sandbox could not be tried: "no list"'),
            (Completed(1, json.dumps(DENIED), "it broke\n"), "the sandbox could not be tried: it broke"),
            (Completed(0, "no JSON\n", ""), "the sandbox could not be tried: no JSON"),
        ):
            with self.subTest(denials=denials):
                runner = StandIn(denials)
                self.assertEqual(reason, self.refusal(runner))
                self.assertEqual(1, len(runner.commands))

    def test_a_run_that_lists_nothing_is_never_a_document_that_loads_nothing(self) -> None:
        def failing(project: Path) -> Completed:
            return Completed(1, "", "it broke\n")

        def ignoring(project: Path) -> Completed:
            return Completed(0, usage(project, []), "")

        def silent(project: Path) -> Completed:
            return Completed(0, json.dumps({"type": "result"}) + "\n", "")

        def shapeless(project: Path) -> Completed:
            return Completed(0, StandIn.listing(project).stdout + "[1]\n", "")

        def elsewhere(project: Path) -> Completed:
            return Completed(0, usage(project.parent, ["home/.claude/CLAUDE.md"]), "")

        def slow(project: Path) -> Completed:
            return Completed(-1, "", "", timed_out=True)

        for context, reason in (
            (failing, "Claude Code did not list what it loads: it broke"),
            (ignoring, "a plain import does not load, so no run shows what a document loads"),
            (silent, "Claude Code's /context names no memory_files"),
            (shapeless, "line 2 of the session's stream is a JSON array, not an event object"),
            (elsewhere, "which is not in its project"),
            (slow, "Claude Code did not list what it loads: it printed nothing"),
        ):
            with self.subTest(reason=reason):
                self.assertIn(reason, self.refusal(StandIn(context=context)))

    def test_a_document_that_fails_is_named_and_no_file_is_written(self) -> None:
        def failing(project: Path) -> Completed:
            if "c.png" in (project / "CLAUDE.md").read_text(encoding="utf-8"):
                return Completed(1, "", "it broke\n")
            return StandIn.listing(project)

        self.assertEqual(
            "port-acceptance.json: document 1: Claude Code did not list what it loads: it broke",
            self.refusal(StandIn(context=failing)),
        )

    def test_an_unreadable_version_is_refused(self) -> None:
        def nameless(arguments: list[str], cwd: Path, environment: dict[str, str], timeout: float) -> Completed:
            answer = StandIn()(arguments, cwd, environment, timeout)
            return Completed(0, "no version\n", "") if "--version" in arguments else answer

        self.assertEqual("cannot read the executable's version: no version", self.refusal(nameless))

    def test_a_record_in_another_shape_is_refused_before_anything_starts(self) -> None:
        for held, reason in (
            ("{", "cannot read tests/fixtures/claude-imports/port-acceptance.json: "),
            ('{"documents": []}', "tests/fixtures/claude-imports/port-acceptance.json holds no document"),
            ("[]", "tests/fixtures/claude-imports/port-acceptance.json holds no document"),
            ('{"documents": [{"text": "a"}]}', ": document 0 holds a text and the paths it loads"),
            ('{"documents": [{"text": "a", "loads": [1]}]}', ": document 0 holds a text and the paths it loads"),
        ):
            with self.subTest(held=held):
                self.path("port-acceptance.json").write_text(held, encoding="utf-8")
                runner = StandIn()
                self.assertIn(reason, self.refusal(runner))
                self.assertEqual([], runner.commands)

    def test_a_write_that_cannot_be_made_is_refused_with_neither_file_changed(self) -> None:
        failure = PermissionError(errno.EACCES, "no writing here")
        with mock.patch.object(atomic_file, "refuse_unreplaceable", side_effect=[None, failure]):
            self.assertEqual("cannot write the records: [Errno 13] no writing here", self.refusal(StandIn()))

    def test_a_second_write_that_fails_leaves_the_first_named_as_written(self) -> None:
        self.record("port-acceptance.json", [("See @b.md\n", [])])
        first, second = (self.path(name).read_bytes() for name in records.FILES)
        lines = []

        with (
            filling_disk(),
            self.assertRaisesRegex(records.RecordError, "^cannot write the records: the disk is full$"),
        ):
            for line in records.run(self.root, EXECUTABLE, writing=True, workers=2, runner=StandIn()):
                lines.append(line)  # noqa: PERF402 - the lines made before the failure are what is checked
        self.assertEqual(["WROTE claude-code-loads.json"], [line for line in lines if line.startswith("WROTE ")])
        self.assertNotEqual(first, self.path("claude-code-loads.json").read_bytes())
        self.assertEqual(second, self.path("port-acceptance.json").read_bytes())

    def test_a_record_whose_documents_changed_while_claude_code_ran_is_kept_and_neither_is_written(self) -> None:
        both = {name: self.path(name).read_text(encoding="utf-8") for name in records.FILES}
        for name in records.FILES:
            for saved in ([("See @b.md\n", ["b.md"])], [("See @a.md\n", ["a.md"]), ("See @b.md\n", ["b.md"])]):
                with self.subTest(name=name, saved=saved):
                    for each, text in both.items():
                        self.path(each).write_text(text, encoding="utf-8")

                    def saving(project: Path, name: str = name, saved: Any = saved) -> Completed:
                        self.record(name, saved)
                        return StandIn.listing(project)

                    with self.assertRaises(records.RecordError) as raised:
                        self.lines(StandIn(context=saving), writing=True)
                    self.assertEqual(
                        f"the documents of {(records.FOLDER / name).as_posix()} changed after this read them, so the "
                        "file is left as it is; run it again",
                        str(raised.exception),
                    )
                    changed = self.path(name).read_text(encoding="utf-8")
                    self.assertEqual(saved, [(one["text"], one["loads"]) for one in json.loads(changed)["documents"]])
                    other = next(each for each in records.FILES if each != name)
                    self.assertEqual(both[other], self.path(other).read_text(encoding="utf-8"))

    def test_a_record_saved_as_it_is_written_is_kept(self) -> None:
        replace, second = atomic_file.replace_bytes, self.path("port-acceptance.json")

        def saving(target: Path, *args: Any, **kwargs: Any) -> None:
            if target == second:
                self.record(second.name, [("See @b.md\n", ["b.md"])])
            replace(target, *args, **kwargs)

        lines = []
        with (
            mock.patch.object(atomic_file, "replace_bytes", saving),
            self.assertRaisesRegex(records.RecordError, "port-acceptance.json changed after this read them"),
        ):
            for line in records.run(self.root, EXECUTABLE, writing=True, workers=2, runner=StandIn()):
                lines.append(line)  # noqa: PERF402 - the lines made before the failure are what is checked
        self.assertEqual(["WROTE claude-code-loads.json"], [line for line in lines if line.startswith("WROTE ")])
        self.assertIn("@b.md", second.read_text(encoding="utf-8"))

    def test_every_program_starts_in_the_sandbox_signed_out(self) -> None:
        runner = StandIn()
        self.lines(runner)
        self.assertGreater(len(runner.commands), 4)
        for command, environment in zip(runner.commands, runner.environments, strict=True):
            self.assertEqual("/usr/bin/sandbox-exec", command[0])
            self.assertEqual(records.PROFILE, command[command.index("-p") + 1])
            folder = command[2].removeprefix("ROOT=")
            for name in ("HOME", "CLAUDE_CONFIG_DIR", "TMPDIR", "CLAUDE_CODE_TMPDIR"):
                self.assertTrue(environment[name].startswith(folder + os.sep), name)
            self.assertEqual("http://127.0.0.1:9", environment["HTTPS_PROXY"])
        self.assertEqual(claude_stream.context_command(EXECUTABLE), runner.commands[-1][7:])

    def test_no_folder_of_this_process_path_reaches_a_run(self) -> None:
        """A run searches the system's folders alone, less one that holds GitHub CLI."""
        for programs in ({}, {("gh", "/usr/bin"): "/usr/bin/gh"}):
            self.programs = programs
            runner = StandIn()
            with (
                self.subTest(programs=programs),
                mock.patch.dict(os.environ, {"PATH": str(self.root / "own")}),
                mock.patch.object(sys, "executable", "/opt/python"),
            ):
                self.lines(runner)
                self.assertGreater(len(runner.environments), 4)
                for environment in runner.environments:
                    self.assertNotIn(str(self.root), environment["PATH"])
                    self.assertLessEqual(
                        set(environment["PATH"].split(":")), {"/usr/bin", "/bin", "/usr/sbin", "/sbin"}
                    )


class CandidateTests(unittest.TestCase):
    def test_every_path_a_reading_could_end_at_is_offered(self) -> None:
        self.assertEqual({"a", "a.", "a.m", "a.md", "a.md`"}, records.candidates("`@a.md` x"))
        self.assertEqual({"a", "a b", "a\\", "a\\ ", "a\\ b", "a "}, records.candidates("@a\\ b"))
        self.assertIn("a*", records.candidates("@a\\*"))
        self.assertEqual({"a"}, records.candidates("@a#b"))
        self.assertIn("a\x85b", records.candidates("@a\x85b"))
        self.assertEqual({"d", "d/a"}, records.candidates("@./d/a"))
        self.assertEqual(set(), records.candidates("no import, mail me @ home"))

    def test_a_path_written_around_a_comment_is_offered_without_it(self) -> None:
        # Claude Code takes the comments out of an HTML block that opens with one, and leaves one its block does not
        # close; a comment past the path's end is none of it.
        cases = {
            "@d/a<!-- c -->.md": {"d/a.md", "d/a<!--"},
            "<!-- x -->@<!-- c -->a.md": {"a.md"},
            "@a<!-- c -->b<!--\nd -->.md": {"ab", "ab<!--", "ab.md"},
            "`<!--` @a<!-- c -->.md": {"a.md"},
        }
        for text, paths in cases.items():
            with self.subTest(text=text):
                self.assertLessEqual(paths, records.candidates(text))
        self.assertEqual({"a"}, records.candidates("@a <!-- c -->b"))

    def test_a_name_no_disk_holds_is_left_out(self) -> None:
        self.assertEqual(255, max(map(len, records.candidates("@" + "a" * 300))))

    def test_a_path_no_run_can_show_is_refused(self) -> None:
        for text, path in (("@/a.md", "/"), ("@~/a.md", "~/"), ("@../a.md", ".."), ("@d/../../a.md", "d/../..")):
            with (
                self.subTest(text=text),
                self.assertRaisesRegex(records.RecordError, re.escape(f'"{path}", outside the project')),
            ):
                records.candidates(text)
        for text in ("@CLAUDE.md", "@.claude/rules/a.md", "@claude.local.md"):
            with self.subTest(text=text), self.assertRaisesRegex(records.RecordError, "reads by itself"):
                records.candidates(text)

    def test_each_path_is_a_file_in_some_run_whatever_folders_the_others_need(self) -> None:
        for paths, runs in (
            ({"a", "b"}, 1),
            ({"d", "d/a.md"}, 2),
            ({"d", "d/a", "d/a/b"}, 3),
            ({"d", "d/a", "d/a/b", "d/a/b/c", "d/a/b/c/e.md", "f"}, 5),
            ({"d", "d/a", "d/a/b", "d/c", "e", "e/a"}, 3),
            ({"A.md", "a.md", "D", "d/a"}, 2),
        ):
            with self.subTest(paths=paths):
                made = records.layouts(paths)
                self.assertEqual(paths, {path for files in made for path in files})
                self.assertEqual(runs, len(made))
                for files in made:
                    names = {path.casefold() for path in files}
                    self.assertEqual(len(files), len(names))
                    for name in names:
                        self.assertFalse({name[: at.start()] for at in re.finditer("/", name)} & names, files)
        self.assertEqual([[]], records.layouts(set()))


class MainTests(RecordCase):
    def main(self, *arguments: str, macos: bool = True, runner: records.Starter | None = None) -> tuple[int, str]:
        executable = self.root / "claude"
        executable.write_text("", encoding="utf-8")
        original = records.run

        def run(root: Path, name: str, **options: Any) -> Any:
            return original(self.root, name, **options, runner=runner or StandIn())

        with (
            mock.patch.object(platform_support, "MACOS", macos),
            mock.patch.object(records, "run", run),
            mock.patch("builtins.print") as printed,
        ):
            status = records.main(["--claude", str(executable), *arguments])
        return status, str(printed.call_args_list[-1].args[0])

    def test_a_difference_is_status_1_until_it_is_written(self) -> None:
        self.assertEqual((1, "READ port-acceptance.json 2 1"), self.main())
        self.assertEqual((0, "WROTE port-acceptance.json"), self.main("--write"))
        self.assertEqual((0, "READ port-acceptance.json 2 0"), self.main("--workers", "1"))

    def test_a_refusal_is_its_last_line_and_status_1(self) -> None:
        self.assertEqual(
            (1, "FAILED the sandbox did not refuse a network connection"),
            self.main(runner=StandIn([*DENIED[:5], None])),
        )

    def test_a_platform_without_the_sandbox_is_refused(self) -> None:
        status, line = self.main(macos=False)
        self.assertEqual(1, status)
        self.assertTrue(line.startswith("FAILED it runs on macOS alone"))

    def test_a_missing_executable_or_too_many_workers_is_a_usage_error(self) -> None:
        for arguments in (["--claude", str(self.root / "none")], ["--claude", sys.executable, "--workers", "9"]):
            with self.subTest(arguments=arguments), mock.patch("sys.stderr"), self.assertRaises(SystemExit) as raised:
                records.main(arguments)
            self.assertEqual(2, raised.exception.code)


@unittest.skipUnless(sys.platform == "darwin", "sandbox-exec is macOS's own")
class SandboxTests(RecordCase):
    def test_a_real_run_shows_each_denial_and_reads_through_the_sandbox(self) -> None:
        """The user's home here is a stand-in too, so the test reads and writes nothing in the real one."""
        home = self.root / "user"
        for folder in (".claude", "Library/Keychains"):
            (home / folder).mkdir(parents=True)
        (home / ".claude.json").write_text("{}", encoding="utf-8")
        program = self.root / "stand_in.py"
        program.write_text(STAND_IN, encoding="utf-8")
        # Started through sh, since a script's first line cannot name an interpreter whose path holds a space.
        started = shlex.join([sys.executable, "-IS", str(program)])
        executable = self.root / "claude"
        executable.write_text(f'#!/bin/sh\nexec {started} "$@"\n', encoding="utf-8")
        executable.chmod(0o700)
        with mock.patch.object(platform_support, "home_directory", return_value=home):
            lines = list(records.run(self.root, str(executable), writing=False, workers=2))
            self.assertEqual(6, sum(line.startswith("DENIED ") for line in lines))
            self.assertEqual(["VERSION 9.8.7", "READ claude-code-loads.json 1 0"], lines[6:8])
            self.assertEqual("READ port-acceptance.json 2 1", lines[-1])
            allowing = "(version 1)(allow default)"
            with mock.patch.object(records, "PROFILE", allowing), self.assertRaises(records.RecordError) as raised:
                list(records.run(self.root, str(executable), writing=False, workers=2))
        self.assertEqual(
            "the sandbox did not refuse reading ~/.claude, reading ~/.claude.json, reading ~/Library/Keychains, "
            "writing in ~/.claude, writing in ~, a network connection",
            str(raised.exception),
        )
        self.assertEqual([".claude", ".claude.json", "Library"], sorted(path.name for path in home.iterdir()))
