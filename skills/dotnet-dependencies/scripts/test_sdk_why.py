"""Regression tests for the `dotnet nuget why` runner and parser, against output captured from the SDK."""

from __future__ import annotations

import re
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import sdk_why
from flat_text import REASON_CHARACTERS
from sdk_why import Completed, SdkPath, Services, first_line, parse_why, run_why, why_command
from test_pattern_shapes import assert_known_shapes, short_texts

CYAN = "\x1b[38;5;14m"
RESET = "\x1b[0m"
# Two projects' blocks as the SDK prints them for a solution, with the heading wrapped at the console width, the
# tree lines padded to it, box-drawing branches, and the target colored.
SOLUTION_TEXT = (
    "Project 'Harbor.Web' has the following dependency graph(s) for \r\n"
    "'Lantern.Json':\r\n"
    "\r\n"
    "  [net8.0]                                                                      \r\n"
    "  \u2514\u2500\u2500 Harbor.Core                                                               \r\n"
    "      \u2514\u2500\u2500 Quill.Http (v1.2.0)                                                   \r\n"
    f"          \u251c\u2500\u2500 Quill.Abstractions (v1.2.0)                                       \r\n"
    f"          \u2502   \u2514\u2500\u2500 {CYAN}Lantern.Json (v12.0.3){RESET}\r\n"
    f"          \u2514\u2500\u2500 {CYAN}Lantern.Json (v12.0.3){RESET}                                   \r\n"
    "\r\n"
    "Project 'Harbor.Core' has the following dependency graph(s) for 'Lantern.Json':\r\n"
    "\r\n"
    "  [net8.0]                                                                      \r\n"
    "  [net472]                                                                      \r\n"
    f"  \u2514\u2500\u2500 {CYAN}Lantern.Json (v12.0.3){RESET}                                                 \r\n"
    "\r\n"
)
CORE_TEXT = SOLUTION_TEXT[SOLUTION_TEXT.index("Project 'Harbor.Core'") :]
# A project's block as SDK 10.0.403 prints it: a referenced project by its name alone, and a runtime-specific target
# after its framework's.
PROJECT_NODE_TEXT = (
    "Project 'App' has the following dependency graph(s) for 'B':\n"
    "\n"
    "  [net10.0]                                                                     \n"
    "  ├── B (v2.0.0)                                                                \n"
    "  └── Lib                                                                       \n"
    "      └── A (v1.0.0)                                                            \n"
    "          └── B (v2.0.0)                                                        \n"
    "\n"
    "  [net10.0/osx-arm64]                                                           \n"
    "  ├── B (v2.0.0)                                                                \n"
    "  ├── Lib                                                                       \n"
    "  │   └── A (v1.0.0)                                                            \n"
    "  │       └── B (v2.0.0)                                                        \n"
    "  └── P (v1.0.0)                                                                \n"
    "      └── runtime.osx-arm64.P (v1.0.0)                                          \n"
    "          └── B (v2.0.0)                                                        \n"
    "\n"
)
ABSENT_TEXT = "Project 'Harbor.Core' does not have a dependency on 'Nothing.Here'.\r\n"
NO_ASSETS_TEXT = (
    "\x1b[38;5;9mNo assets file was found for \x1b[0m\r\n"
    "\x1b[38;5;9m`C:\\src\\Harbor.Core\\Harbor.Core.csproj`. Please run restore before running \x1b[0m\r\n"
    "\x1b[38;5;9mthis command.\x1b[0m\r\n"
)


class ParseTests(unittest.TestCase):
    def test_chains_are_read_per_project_with_the_depth_from_the_branch_column(self) -> None:
        answer = parse_why(SOLUTION_TEXT, "lantern.json")
        self.assertEqual({"Harbor.Web", "Harbor.Core"}, answer.answered)
        self.assertEqual(
            [
                SdkPath(
                    "Harbor.Web",
                    "net8.0",
                    (
                        ("Harbor.Core", ""),
                        ("Quill.Http", "1.2.0"),
                        ("Quill.Abstractions", "1.2.0"),
                        ("Lantern.Json", "12.0.3"),
                    ),
                ),
                SdkPath(
                    "Harbor.Web",
                    "net8.0",
                    (("Harbor.Core", ""), ("Quill.Http", "1.2.0"), ("Lantern.Json", "12.0.3")),
                ),
            ],
            answer.paths["Harbor.Web"],
        )
        # Frameworks whose graphs are alike are printed as consecutive lines over one tree, which holds for each.
        self.assertEqual(
            [
                SdkPath("Harbor.Core", "net8.0", (("Lantern.Json", "12.0.3"),)),
                SdkPath("Harbor.Core", "net472", (("Lantern.Json", "12.0.3"),)),
            ],
            answer.paths["Harbor.Core"],
        )

    def test_a_project_node_the_sdk_prints_without_a_version_is_a_hop_of_its_own(self) -> None:
        # Captured from SDK 10.0.403: a referenced project is printed by its name alone, with no version, under a
        # package printed before it at the same depth.
        answer = parse_why(PROJECT_NODE_TEXT, "B")
        self.assertEqual(
            [
                SdkPath("App", "net10.0", (("B", "2.0.0"),)),
                SdkPath("App", "net10.0", (("Lib", ""), ("A", "1.0.0"), ("B", "2.0.0"))),
                SdkPath("App", "net10.0/osx-arm64", (("B", "2.0.0"),)),
                SdkPath("App", "net10.0/osx-arm64", (("Lib", ""), ("A", "1.0.0"), ("B", "2.0.0"))),
                SdkPath("App", "net10.0/osx-arm64", (("P", "1.0.0"), ("runtime.osx-arm64.P", "1.0.0"), ("B", "2.0.0"))),
            ],
            answer.paths["App"],
        )

    def test_frameworks_printed_over_one_tree_each_hold_it_and_an_empty_one_holds_none(self) -> None:
        # Captured from SDK 10.0.403 (NuGet's DependencyGraphPrinter groups frameworks whose graphs are alike), and a
        # framework with no graph, printed with the printer's message as its only tree line, before another.
        grouped = (
            "Project 'App6b' has the following dependency graph(s) for 'X':\n\n"
            "  [net10.0]\n  [net8.0]\n  \u2514\u2500\u2500 Lib6b\n      \u2514\u2500\u2500 X (v1.0.0)\n\n"
            "  [net472]\n  \u2514\u2500\u2500 No dependency graph(s) found for this target framework.\n\n"
            "  [net9.0]\n  \u2514\u2500\u2500 X (v1.0.0)\n\n"
        )
        self.assertEqual(
            [
                SdkPath("App6b", "net10.0", (("Lib6b", ""), ("X", "1.0.0"))),
                SdkPath("App6b", "net8.0", (("Lib6b", ""), ("X", "1.0.0"))),
                SdkPath("App6b", "net9.0", (("X", "1.0.0"),)),
            ],
            parse_why(grouped, "X").paths["App6b"],
        )

    def test_a_project_without_the_dependency_is_answered_with_no_chain(self) -> None:
        answer = parse_why(ABSENT_TEXT, "Nothing.Here")
        self.assertEqual({"Harbor.Core"}, answer.answered)
        self.assertEqual({"Harbor.Core": []}, answer.paths)

    def test_a_line_is_read_whole_through_a_character_the_sdk_ends_no_line_at(self) -> None:
        # The SDK ends a line at LF, or CRLF on Windows, never at a line separator a project's name may hold.
        answer = parse_why(
            "Project 'Harbor\u2028Core' does not have a dependency on 'Nothing.Here'.\r\n", "Nothing.Here"
        )
        self.assertEqual({"Harbor\u2028Core"}, answer.answered)
        self.assertEqual("Restore failed for 'a\u2028b'.", first_line("\r\n  Restore failed for 'a\u2028b'.\r\n"))

    def test_text_with_no_heading_answers_nothing(self) -> None:
        answer = parse_why(NO_ASSETS_TEXT, "Lantern.Json")
        self.assertEqual(set(), answer.answered)
        self.assertEqual({}, answer.paths)


class Runs:
    """A runner that answers each project's command from a table, keyed by the project path as given, and records
    every command."""

    def __init__(self, answers: dict[str, Completed]) -> None:
        self.answers = answers
        self.commands: list[list[str]] = []
        self.folders: list[Path] = []

    def __call__(self, arguments: Sequence[str], timeout: float, folder: Path) -> Completed:
        self.commands.append(list(arguments))
        self.folders.append(folder)
        project = Path(arguments[-2]).as_posix()
        answer = self.answers.get(project)
        if answer is None:
            raise FileNotFoundError(f"no answer for {project}")
        return answer


class RunTests(unittest.TestCase):
    def test_the_command_names_dotnet_the_project_and_the_package(self) -> None:
        self.assertEqual(
            ["dotnet", "nuget", "why", str(Path("a/Harbor.Core.csproj")), "Lantern.Json"],
            why_command(Path("a/Harbor.Core.csproj"), "Lantern.Json"),
        )

    def test_each_project_runs_alone_and_keeps_its_answer_when_another_fails(self) -> None:
        projects = [
            Path(f"src/{name}/{name}.csproj") for name in ("Harbor.Core", "Harbor.Tests", "Harbor.Slow", "Harbor.Gone")
        ]
        runs = Runs(
            {
                projects[0].as_posix(): Completed(0, CORE_TEXT),
                projects[1].as_posix(): Completed(0, NO_ASSETS_TEXT),
                projects[2].as_posix(): Completed(-1, "", timed_out=True),
            }
        )
        answer = run_why(projects, "Lantern.Json", Services(run=runs, which=lambda name: None), 30)
        self.assertEqual(4, len(runs.commands))
        # Each runs in its project's folder, where the .NET host finds the global.json the graph judged.
        self.assertEqual([project.parent for project in projects], runs.folders)
        self.assertTrue(all(command[:3] == ["dotnet", "nuget", "why"] for command in runs.commands))
        self.assertEqual({projects[0]}, answer.answered)
        self.assertEqual({projects[0]}, set(answer.paths))
        self.assertEqual(2, len(answer.paths[projects[0]]))
        self.assertEqual(
            [
                (projects[1], "dotnet nuget why answered nothing (no restored assets file)"),
                (projects[2], "dotnet nuget why did not finish within 30 seconds"),
            ],
            [(project, reason) for project, reason in answer.failures.items() if project != projects[3]],
        )
        self.assertTrue(answer.failures[projects[3]].startswith("dotnet nuget why could not start: "))

    def test_two_projects_with_one_file_name_keep_their_own_answers(self) -> None:
        api, tools = Path("src/Api/Shop.csproj"), Path("tools/Api/Shop.csproj")
        runs = Runs(
            {
                api.as_posix(): Completed(0, CORE_TEXT.replace("Harbor.Core", "Shop")),
                tools.as_posix(): Completed(0, ABSENT_TEXT.replace("Harbor.Core", "Shop")),
            }
        )
        answer = run_why([api, tools], "Lantern.Json", Services(run=runs), 30)
        self.assertEqual({api, tools}, answer.answered)
        self.assertEqual(
            [SdkPath("Shop", framework, (("Lantern.Json", "12.0.3"),)) for framework in ("net8.0", "net472")],
            answer.paths[api],
        )
        self.assertEqual([], answer.paths[tools])


# A run with no heading names the first line it printed, which the parser could not read, such as an answer in a
# language other than English.
UNREAD = "; the first line it printed, which the script cannot read: "
LOCALIZED_TEXT = f'\r\n  {CYAN}Projekt "Harbor.Core" weist keine Abh\u00e4ngigkeit von "Lantern.Json" auf.{RESET}\r\n'


@pytest.mark.parametrize(
    ("text", "code", "reason"),
    [
        pytest.param(NO_ASSETS_TEXT, 0, "(no restored assets file)", id="no-assets-file"),
        pytest.param("boom", 1, f"(exit code 1){UNREAD}boom", id="unread-line"),
        pytest.param("", 1, "(exit code 1)", id="no-output"),
        pytest.param("", -15, "(exit code -15 (status SIGTERM))", id="a-signal"),
        pytest.param("", 3_221_225_477, "(exit code 3221225477 (status 0xC0000005))", id="a-windows-status"),
        pytest.param(
            LOCALIZED_TEXT,
            0,
            f'(exit code 0){UNREAD}Projekt "Harbor.Core" weist keine Abh\u00e4ngigkeit von "Lantern.Json" auf.',
            id="localized-answer",
        ),
    ],
)
def test_failures_name_the_reason_and_leave_the_project_unanswered(text: str, code: int, reason: str) -> None:
    runs = Runs({"Harbor.Core.csproj": Completed(code, text)})
    answer = run_why([Path("Harbor.Core.csproj")], "Lantern.Json", Services(run=runs), 30)
    assert {Path("Harbor.Core.csproj"): f"dotnet nuget why answered nothing {reason}"} == answer.failures
    assert set() == answer.answered


def test_a_long_unread_first_line_and_a_multi_line_start_error_are_each_one_bounded_line() -> None:
    runs = Runs({"Harbor.Core.csproj": Completed(1, "error: " + "x" * 5000 + "\nmore\n")})
    answer = run_why([Path("Harbor.Core.csproj")], "Lantern.Json", Services(run=runs), 30)
    [failure] = answer.failures.values()
    stated = f"dotnet nuget why answered nothing (exit code 1){UNREAD}"
    assert failure.startswith(f"{stated}error: xxx")
    assert failure.endswith("...")
    assert len(failure) == len(stated) + REASON_CHARACTERS + 3

    def refused(arguments: Sequence[str], timeout: float, folder: Path) -> Completed:
        raise OSError(8, "Exec format\r\n  error")

    answer = run_why([Path("Harbor.Core.csproj")], "Lantern.Json", Services(run=refused), 30)
    assert {
        Path("Harbor.Core.csproj"): "dotnet nuget why could not start: [Errno 8] Exec format error"
    } == answer.failures


def test_a_run_that_timed_out_after_printing_part_of_an_answer_is_not_taken_as_an_answer() -> None:
    runs = Runs({"Harbor.Core.csproj": Completed(-1, CORE_TEXT, timed_out=True)})
    answer = run_why([Path("Harbor.Core.csproj")], "Lantern.Json", Services(run=runs), 7)
    assert {Path("Harbor.Core.csproj"): "dotnet nuget why did not finish within 7 seconds"} == answer.failures
    assert ({}, set()) == (answer.paths, answer.answered)


PARTIAL_TEXT = CORE_TEXT[: CORE_TEXT.index("  [net472]")]


# Part of a package tree, or a heading saying there is no dependency, followed by a failed exit, whichever code other
# than 0 it exits with.
@pytest.mark.parametrize(
    ("text", "code", "stated"),
    [
        pytest.param(PARTIAL_TEXT, 1, "1", id="partial-tree-1"),
        pytest.param(ABSENT_TEXT, 1, "1", id="no-dependency-1"),
        pytest.param(PARTIAL_TEXT, 2, "2", id="partial-tree-2"),
        pytest.param(ABSENT_TEXT, 2, "2", id="no-dependency-2"),
        pytest.param(PARTIAL_TEXT, -15, "-15 (status SIGTERM)", id="a-signal"),
        pytest.param(PARTIAL_TEXT, 3_221_225_477, "3221225477 (status 0xC0000005)", id="a-windows-status"),
    ],
)
def test_a_run_that_exits_nonzero_after_printing_a_heading_is_a_failure_not_an_answer(
    text: str, code: int, stated: str
) -> None:
    runs = Runs({"Harbor.Core.csproj": Completed(code, text)})
    answer = run_why([Path("Harbor.Core.csproj")], "Lantern.Json", Services(run=runs), 30)
    # Nothing followed the part of an answer, so the exit code is all the run said about its failure.
    assert {
        Path("Harbor.Core.csproj"): f"dotnet nuget why exited with code {stated} after printing part of an answer"
    } == answer.failures
    assert ({}, set()) == (answer.paths, answer.answered)


# The error lines a run prints after part of an answer, which name why it failed.
ERROR_LINES = f"{CYAN}error: The operation was canceled.{RESET}\r\n  Unable to read the assets file.\r\n"
# A no-dependency heading the CLI wrapped at the console width, whose wrapped part is the heading's, not an error.
WRAPPED_ABSENT_TEXT = "Project 'Harbor.Core' does not have a dependency on \r\n'Nothing.Here'.\r\n"
STATED = "dotnet nuget why exited with code 1 after printing part of an answer"


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        pytest.param(
            PARTIAL_TEXT + ERROR_LINES,
            f"{STATED}, then: error: The operation was canceled. Unable to read the assets file.",
            id="error-after-a-tree",
        ),
        pytest.param(WRAPPED_ABSENT_TEXT, STATED, id="wrapped-heading-alone"),
        pytest.param(
            WRAPPED_ABSENT_TEXT + "\r\n" + ERROR_LINES,
            f"{STATED}, then: error: The operation was canceled. Unable to read the assets file.",
            id="error-after-a-wrapped-heading",
        ),
        pytest.param(PARTIAL_TEXT + " \r\n\t\r\n", STATED, id="blank-lines-after-a-tree"),
    ],
)
def test_a_run_that_fails_after_part_of_an_answer_is_named_by_what_it_printed_after_it_on_one_line(
    text: str, reason: str
) -> None:
    runs = Runs({"Harbor.Core.csproj": Completed(1, text)})
    answer = run_why([Path("Harbor.Core.csproj")], "Lantern.Json", Services(run=runs), 30)
    assert {Path("Harbor.Core.csproj"): reason} == answer.failures


def test_a_long_error_after_part_of_an_answer_is_cut_to_one_bounded_line() -> None:
    runs = Runs({"Harbor.Core.csproj": Completed(1, PARTIAL_TEXT + "error: " + "x" * 5000 + "\n")})
    answer = run_why([Path("Harbor.Core.csproj")], "Lantern.Json", Services(run=runs), 30)
    [failure] = answer.failures.values()
    assert failure.startswith(f"{STATED}, then: error: xxx")
    assert failure.endswith("...")
    assert len(failure) == len(f"{STATED}, then: ") + REASON_CHARACTERS + 3


def test_no_pattern_reads_a_run_of_the_sdk_s_output_again() -> None:
    assert_known_shapes({}, sdk_why)


def test_a_tree_line_is_read_as_the_earlier_pattern_read_it() -> None:
    # parse_why reads each line without the blanks it ends with.
    earlier = re.compile(r"^(?P<indent>[\s│]*)[├└]──\s+(?P<name>.+?)(?:\s+\(v(?P<version>[^)]+)\))?\s*$")
    lines = [
        *short_texts(["a", " ", "(v", "(", ")", "1"], 7, ["└── ", "├──"]),
        *short_texts(["│", " ", "├── a", "└──", "─", "\t"], 5),
    ]
    for line in map(str.rstrip, lines):
        found = earlier.match(line)
        expected = found and (len(found["indent"]), found["name"], found["version"] or "")
        assert sdk_why.tree_line(line) == expected, line
