from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import dotnet_solution
import msbuild_packages as packages
from dotnet_process import Completed, Services
from test_csharp_layout import SDK_PROJECT, link_directory, outside_directory
from test_dotnet_format_targets import recording_reaches
from test_folder_walk import reached
from test_permission_denial import makes_file_links

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = unittest.skipUnless(makes_file_links(), "Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}

SOLUTION = 'Project("{FAE04EC0-301F-11D3-BF4B-00C04F79EFBC}") = "App", "src\\App\\App.csproj", "{1}"\r\nEndProject\r\n'


class MSBuild:
    """Answers `dotnet msbuild ./<project> -getItem:...` as MSBuild's evaluation would, with the items given for each
    project by its path from the root, and none for any other, or with the one result given for every project."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.items: dict[str, dict[str, list[dict[str, str]]]] = {}
        self.result: Completed | None = None
        self.calls: list[tuple[list[str], Path, float]] = []

    def __call__(self, arguments: Sequence[str], cwd: Path, timeout: float) -> Completed:
        self.calls.append((list(arguments), cwd, timeout))
        if self.result is not None:
            return self.result
        project = (cwd / arguments[2]).resolve().relative_to(self.root).as_posix()
        items = {"PackageReference": [], "Analyzer": [], **self.items.get(project, {})}
        return Completed(0, json.dumps({"Items": items}, indent=2).encode("utf-8"))

    def evaluated(self) -> list[str]:
        return [(cwd / arguments[2]).resolve().relative_to(self.root).as_posix() for arguments, cwd, _ in self.calls]


PACKAGE_REFERENCE = {"PackageReference": [{"Identity": "Roslynator.Formatting.Analyzers", "Version": "4.12.0"}]}


class PackageTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        (self.root / "src" / "App").mkdir(parents=True)
        (self.root / "src" / "App" / "App.csproj").write_text(SDK_PROJECT, encoding="utf-8")
        (self.root / "App.sln").write_text(SOLUTION, encoding="utf-8")
        self.file_list = self.root / "files.txt"
        self.changed("src/App/Program.cs")
        self.msbuild = MSBuild(self.root)
        self.services = Services(run=self.msbuild, which=lambda name: name)

    def changed(self, *names: str) -> None:
        self.file_list.write_text("".join(f"{name}\0" for name in names), encoding="utf-8")

    def run_package(self, solution: str = "App.sln") -> tuple[int, dict[str, list[list[str]]]]:
        arguments = [
            "package",
            "--repo-root",
            str(self.root),
            "--solution",
            solution,
            "--file-list",
            str(self.file_list),
        ]
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            status = packages.main(arguments, self.services)
        self.assertEqual("", errors.getvalue())
        grouped: dict[str, list[list[str]]] = {}
        for line in output.getvalue().splitlines():
            kind, *fields = line.split("\t")
            grouped.setdefault(kind, []).append(fields)
        return status, grouped

    def package_lines(self, solution: str = "App.sln") -> dict[str, list[list[str]]]:
        """The output grouped by kind, after checking that the check exits 0 with its PACKAGE line last."""
        status, grouped = self.run_package(solution)
        self.assertEqual((0, "PACKAGE"), (status, list(grouped)[-1]))
        return grouped

    def test_a_repository_root_whose_dot_dot_follows_a_link_is_the_one_the_system_opens(self) -> None:
        # Linux and macOS follow `links` before the `..`, so they open the repository beside where it leads; Windows
        # takes the `..` by name, so it opens the one beside `links`.
        (self.root / "elsewhere" / "deep").mkdir(parents=True)
        link_directory(self.root / "elsewhere" / "deep", self.root / "links")
        for repository in (self.root / "repo", self.root / "elsewhere" / "repo"):
            (repository / "src" / "App").mkdir(parents=True)
            (repository / "src" / "App" / "App.csproj").write_text(SDK_PROJECT, encoding="utf-8")
            (repository / "App.sln").write_text(SOLUTION, encoding="utf-8")
        opened = "repo" if sys.platform == "win32" else "elsewhere/repo"
        spelled = str(self.root / "links" / ".." / "repo")
        with contextlib.redirect_stdout(io.StringIO()):
            packages.main(
                ["package", "--repo-root", spelled, "--solution", "App.sln", "--file-list", str(self.file_list)],
                self.services,
            )
        self.assertEqual([f"{opened}/src/App/App.csproj"], self.msbuild.evaluated())

    def test_the_package_check_never_writes_a_package_reference_or_a_configuration(self) -> None:
        before = sorted(path.relative_to(self.root) for path in self.root.rglob("*"))
        self.assertEqual([["Roslynator.Formatting.Analyzers", "missing"]], self.package_lines()["PACKAGE"])
        self.assertEqual(before, sorted(path.relative_to(self.root) for path in self.root.rglob("*")))

    def test_an_entry_outside_the_root_is_refused_never_evaluated_and_a_finding(self) -> None:
        outside = outside_directory(self)
        self.changed(f"../{outside.name}/Program.cs", "src/App/Program.cs")
        status, grouped = self.run_package()
        self.assertEqual(1, status, "a refused entry is a finding, since its file went unjudged")
        self.assertEqual([f"../{outside.name}/Program.cs"], [entry for entry, _ in grouped["REFUSED"]])
        self.assertEqual(["src/App/App.csproj"], self.msbuild.evaluated())
        self.changed(f"../{outside.name}/Program.cs")
        status, grouped = self.run_package()
        self.assertEqual(
            (1, ["REFUSED", "FAILED no listed file lies inside the repository root"]), (status, list(grouped))
        )

    def test_a_solution_outside_the_root_is_refused_before_it_is_read(self) -> None:
        outside = outside_directory(self)
        (outside / "Other.sln").write_text(SOLUTION, encoding="utf-8")
        link_directory(outside, self.root / "Linked")
        solutions = {
            f"../{outside.name}/Other.sln": "the path is outside the examined tree",
            (outside / "Other.sln").as_posix(): "the path is outside the examined tree",
            "Linked/Other.sln": "its links cannot be followed inside the repository root: ",
        }
        for solution, expected in solutions.items():
            with self.subTest(solution=solution):
                status, grouped = self.run_package(solution=solution)
                self.assertEqual(1, status)
                (line,) = grouped
                self.assertTrue(line.startswith(f"FAILED the solution {solution} is refused: {expected}"), line)
                self.assertEqual([], self.msbuild.calls)

    def package(self, *extra: str) -> list[str]:
        (line,) = self.package_lines(*extra)["PACKAGE"]
        self.assertEqual("Roslynator.Formatting.Analyzers", line[0])
        return line[1:]

    def test_the_package_is_read_from_the_projects_evaluation_never_from_its_text(self) -> None:
        # A comment, an item under a false condition, and a props file MSBuild does not import all name the package,
        # and the evaluation holds none of them.
        project = self.root / "src" / "App" / "App.csproj"
        project.write_text(
            '<Project Sdk="Microsoft.NET.Sdk"><ItemGroup Condition="false">'
            '<PackageReference Include="Roslynator.Formatting.Analyzers" /></ItemGroup></Project>\n',
            encoding="utf-8",
        )
        (self.root / "src" / "Directory.Build.props").write_text(
            "<Project><!-- TODO: add Roslynator.Formatting.Analyzers once the team agrees --></Project>\n",
            encoding="utf-8",
        )
        (self.root / "Directory.Build.props").write_text(
            '<Project><ItemGroup><PackageReference Include="Roslynator.Formatting.Analyzers" /></ItemGroup>'
            "</Project>\n",
            encoding="utf-8",
        )
        self.assertEqual(["missing"], self.package())
        self.assertEqual(
            [
                (
                    [
                        "dotnet",
                        "msbuild",
                        "./App.csproj",
                        "-nologo",
                        "-nodeReuse:false",
                        "-getItem:PackageReference",
                        "-getItem:Analyzer",
                    ],
                    self.root / "src" / "App",
                    120,
                )
            ],
            self.msbuild.calls,
        )
        cases = (
            ({"PackageReference": [{"Identity": "roslynator.formatting.analyzers"}]}, "present"),
            ({"Analyzer": [{"Filename": "Roslynator.Formatting.Analyzers", "Extension": ".dll"}]}, "present"),
            ({"Analyzer": [{"Filename": "Roslynator.Formatting.Analyzers.CodeFixes"}]}, "missing"),
            ({"PackageReference": [{"Identity": "Roslynator.Analyzers"}]}, "missing"),
            # NuGet compares ids ordinally ignoring case, so a long s or a Kelvin sign names another package.
            ({"PackageReference": [{"Identity": "Ro\u017flynator.Formatting.Analyzers"}]}, "missing"),
            ({"Analyzer": [{"Filename": "Roslynator.Formatting.Analyzer\u017f"}]}, "missing"),
        )
        for items, state in cases:
            with self.subTest(items=items):
                self.msbuild.items["src/App/App.csproj"] = items
                self.assertEqual([state], self.package())

    def test_the_package_is_judged_for_each_solution_project_owning_a_listed_file(self) -> None:
        for name in ("Lib", "Other", "Loose"):
            (self.root / "src" / name).mkdir()
            (self.root / "src" / name / f"{name}.csproj").write_text(SDK_PROJECT, encoding="utf-8")
        (self.root / "App.sln").write_text(
            SOLUTION
            + SOLUTION.replace("App", "Lib").replace("{1}", "{2}")
            + SOLUTION.replace("App", "Other").replace("{1}", "{3}"),
            encoding="utf-8",
        )
        self.changed("src/App/Program.cs", "src/Lib/Code.cs", "src/App/More.cs", "src/Loose/Script.cs")
        self.msbuild.items["src/App/App.csproj"] = PACKAGE_REFERENCE
        self.assertEqual(["missing"], self.package())
        self.msbuild.calls.clear()
        self.msbuild.items["src/Lib/Lib.csproj"] = PACKAGE_REFERENCE
        self.assertEqual(["present"], self.package())
        self.assertEqual(["src/App/App.csproj", "src/Lib/Lib.csproj"], self.msbuild.evaluated())

    def test_a_file_no_project_owns_leaves_the_package_missing_with_nothing_evaluated(self) -> None:
        (self.root / "tools").mkdir()
        self.changed("tools/Script.cs")
        self.services.which = lambda name: None
        self.assertEqual(["missing"], self.package(), "no project needs dotnet, so its absence leaves nothing unknown")
        self.assertEqual([], self.msbuild.calls)

    def test_an_evaluation_that_cannot_tell_leaves_the_package_unknown_with_the_reason(self) -> None:
        cases = (
            (Completed(1, b"error MSB4019: The imported project was not found.\n"), "could not evaluate"),
            (Completed(-1, b"", timed_out=True), "timed out"),
            (Completed(0, b"Welcome to .NET!\nnot the items\n"), "not JSON"),
            (Completed(0, b'{"Items": [1]}'), "not the items"),
            # An identity that is not text is no answer that the package is absent.
            (Completed(0, b'{"Items": {"PackageReference": [{"Identity": {"name": "x"}}]}}'), "not text"),
        )
        reasons = (
            "MSBuild could not evaluate src/App/App.csproj: it exited with code 1: error MSB4019: The imported project"
            " was not found.",
            "MSBuild did not evaluate src/App/App.csproj within 120 seconds",
            "MSBuild's evaluation of src/App/App.csproj is not the items it was asked for",
            "MSBuild's evaluation of src/App/App.csproj is not the items it was asked for",
            "MSBuild's evaluation of src/App/App.csproj is not the items it was asked for",
        )
        for (result, case), reason in zip(cases, reasons, strict=True):
            with self.subTest(case=case):
                self.msbuild.result = result
                self.assertEqual(["unknown", reason], self.package())
        self.msbuild.result = Completed(0, b"Welcome to .NET!\n" + json.dumps({"Items": PACKAGE_REFERENCE}).encode())
        self.assertEqual(["present"], self.package(), "text before the evaluation is passed over")

        self.msbuild.result = None
        self.msbuild.calls.clear()
        self.services.which = lambda name: None
        self.assertEqual(
            ["unknown", "dotnet is not installed, so MSBuild cannot evaluate the projects"], self.package()
        )
        self.assertEqual([], self.msbuild.calls)

    def test_a_failed_evaluation_is_named_by_msbuild_s_error_lines_on_one_bounded_line_or_its_exit_code(self) -> None:
        prefix = "MSBuild could not evaluate src/App/App.csproj: it exited with code 1"
        error = "/work/src/App/App.csproj(3,1): error MSB4025: The project file could not be loaded."
        cases = (
            # MSBuild writes its error lines to stdout among others; the error lines alone are the reason.
            (
                b"Determining projects to restore...\n" + error.encode() + b"\r\n\x1b[31mdone\x1b[0m\n",
                f"{prefix}: {error}",
            ),
            # Output with no error line is the reason itself, flattened to one line.
            (b"Something\n\twent wrong\n", f"{prefix}: Something went wrong"),
            # An evaluation that printed nothing is named by its exit code alone.
            (b"", prefix),
            (b" \r\n\t\n", prefix),
        )
        for output, reason in cases:
            with self.subTest(output=output):
                self.msbuild.result = Completed(1, output)
                self.assertEqual(["unknown", reason], self.package())
        for code, stated in ((-15, "-15 (status SIGTERM)"), (3_221_225_477, "3221225477 (status 0xC0000005)")):
            with self.subTest(code=code):
                self.msbuild.result = Completed(code, b"")
                self.assertEqual(["unknown", prefix.removesuffix("1") + stated], self.package())
        self.msbuild.result = Completed(1, ("error MSB1001: " + "x" * 5000 + "\n").encode())
        state, reason = self.package()
        self.assertEqual("unknown", state)
        self.assertTrue(reason.startswith(f"{prefix}: error MSB1001: xxx"), reason)
        self.assertTrue(reason.endswith("..."), reason)
        self.assertLess(len(reason), len(prefix) + 600)

    def test_a_project_lacking_the_package_is_missing_whatever_another_evaluation_says(self) -> None:
        (self.root / "src" / "Lib").mkdir()
        (self.root / "src" / "Lib" / "Lib.csproj").write_text(SDK_PROJECT, encoding="utf-8")
        (self.root / "App.sln").write_text(SOLUTION + SOLUTION.replace("App", "Lib"), encoding="utf-8")
        self.changed("src/Lib/Code.cs", "src/App/Program.cs")
        failing = self.msbuild.__call__

        def lib_fails(arguments: Sequence[str], cwd: Path, timeout: float) -> Completed:
            result = failing(arguments, cwd, timeout)
            return Completed(1, b"") if cwd.name == "Lib" else result

        self.services.run = lib_fails
        self.assertEqual(["missing"], self.package())
        self.msbuild.items["src/App/App.csproj"] = PACKAGE_REFERENCE
        self.assertEqual(
            ["unknown", "MSBuild could not evaluate src/Lib/Lib.csproj: it exited with code 1"], self.package()
        )

    def test_a_solution_it_cannot_read_fails_instead_of_searching_only_its_folder(self) -> None:
        (self.root / "App.slnx").write_text(
            '<Solution><Project Path="src/App/App.csproj"></Solution>', encoding="utf-8"
        )
        status, grouped = self.run_package(solution="App.slnx")
        self.assertEqual(1, status)
        (failure,) = [kind for kind in grouped if kind.startswith("FAILED ")]
        self.assertTrue(failure.startswith(f"FAILED {self.root / 'App.slnx'} cannot be read: "), failure)
        self.assertIn("not well-formed", failure)
        self.assertEqual([failure], list(grouped), "no PACKAGE line stands for a solution it could not read")

    def test_a_solution_above_the_read_bound_fails_with_the_reason(self) -> None:
        limit = 16
        with mock.patch.object(dotnet_solution, "READ_LIMIT_BYTES", limit):
            status, grouped = self.run_package()
        self.assertEqual(1, status)
        bound = f"the file is larger than the reader's bound of {limit} bytes, so it is not read"
        (failure,) = [kind for kind in grouped if kind.startswith("FAILED ")]
        self.assertEqual(f"FAILED {self.root / 'App.sln'} cannot be read: {bound}", failure)
        self.assertEqual([failure], list(grouped), "no PACKAGE line stands for a solution it could not read")

    def test_a_solution_entry_outside_the_repository_is_refused_and_never_touched(self) -> None:
        outside = outside_directory(self)
        (outside / "Out").mkdir()
        (outside / "Out" / "Out.csproj").write_text(SDK_PROJECT, encoding="utf-8")
        (outside / "Directory.Build.props").write_text(
            '<Project><ItemGroup><PackageReference Include="Roslynator.Formatting.Analyzers" /></ItemGroup>'
            "</Project>\n",
            encoding="utf-8",
        )
        entries = {
            f"..\\{outside.name}\\Out\\Out.csproj": "the path is outside the examined tree",
            "\\\\localhost\\nonexistent-share\\X\\X.csproj": "the path names a network share",
            "//localhost/nonexistent-share/Y/Y.csproj": "the path names a network share",
            "\\\\?\\C:\\Device\\Z.csproj": "the path names a device",
        }
        listed = "".join(f'<Project Path="{entry}" />' for entry in entries)
        (self.root / "App.slnx").write_text(
            f'<Solution><Project Path="src\\App\\App.csproj" />{listed}</Solution>', encoding="utf-8"
        )
        # Every path the run examines, through file_presence or a Path predicate, is a Path.stat call.
        touched: list[str] = []
        examine = Path.stat

        def recording(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            touched.append(str(path))
            return examine(path, follow_symlinks=follow_symlinks)

        with mock.patch.object(Path, "stat", recording):
            grouped = self.package_lines(solution="App.slnx")
        self.assertEqual(list(entries), [entry for entry, _ in grouped["REFUSED"]])
        for (entry, reason), expected in zip(grouped["REFUSED"], entries.values(), strict=True):
            with self.subTest(entry=entry):
                self.assertTrue(reason.startswith(expected), reason)
        self.assertEqual([["Roslynator.Formatting.Analyzers", "missing"]], grouped["PACKAGE"])
        root = dotnet_solution.same_path(self.root)
        self.assertTrue(touched)
        self.assertEqual(
            [], [path for path in touched if not Path(dotnet_solution.same_path(Path(path))).is_relative_to(root)]
        )

    def linked_out(self, link: Path, target: Path) -> str:
        """The refusal of a solution entry through `link`, whose text is `target`, outside the repository root."""
        return (
            f"its links cannot be followed inside the repository root: {link.as_posix()} is a link to"
            f" {target.as_posix()}, outside the examined tree {self.root.as_posix()}, which the reader does not follow"
        )

    def test_a_solution_entry_a_folder_link_leads_outside_is_refused_naming_it_and_never_reached(self) -> None:
        # Linked (a junction on Windows) leads outside the repository to an SDK-style project referencing the
        # package: the entry is refused naming the link, from its own metadata and text, and nothing below it or in
        # the folder it leads to is stat, listed, opened, or evaluated, so the package stays missing.
        outside = outside_directory(self)
        (outside / "E").mkdir()
        (outside / "E" / "E.csproj").write_text(SDK_PROJECT, encoding="utf-8")
        link = self.root / "Linked"
        link_directory(outside, link)
        listed = (
            'Project("{FAE04EC0-301F-11D3-BF4B-00C04F79EFBC}") = "E", "Linked\\E\\E.csproj", "{2}"\r\nEndProject\r\n'
        )
        (self.root / "App.sln").write_text(SOLUTION + listed, encoding="utf-8")
        self.msbuild.items["Linked/E/E.csproj"] = PACKAGE_REFERENCE
        self.changed("src/App/Program.cs")
        touched: list[tuple[str, bool]] = []
        with recording_reaches(touched):
            grouped = self.package_lines()
        self.assertEqual([["Linked\\E\\E.csproj", self.linked_out(link, outside)]], grouped["REFUSED"])
        self.assertEqual(["src/App/App.csproj"], self.msbuild.evaluated())
        self.assertEqual([["Roslynator.Formatting.Analyzers", "missing"]], grouped["PACKAGE"])
        self.assertIn((str(link), False), touched)
        self.assertEqual([], reached(touched, [link], outside))
        # A solution entry's REFUSED line is reported and is no finding: the check exits 0.
        status, grouped = self.run_package()
        self.assertEqual(0, status)
        self.assertEqual([["Linked\\E\\E.csproj", self.linked_out(link, outside)]], grouped["REFUSED"])

    @LINKABLE
    def test_a_solution_entry_that_is_a_file_link_leading_outside_is_refused_and_never_reached(self) -> None:
        # Two project files that are links out of the repository, by an absolute target and by a relative one
        # climbing out. Other.csproj owns no changed file and is refused; Owner.csproj owns Shared/Code.cs, so the
        # package check would evaluate it: the run fails naming it, as for a project it cannot examine. Neither is
        # stat, opened, or evaluated.
        outside = outside_directory(self)
        (outside / "E").mkdir()
        (outside / "E" / "E.csproj").write_text(SDK_PROJECT, encoding="utf-8")
        (self.root / "Shared").mkdir()
        (self.root / "Shared" / "Code.cs").write_text("class C { }\n", encoding="utf-8")
        (self.root / "Lone").mkdir()
        other, owner = self.root / "Lone" / "Other.csproj", self.root / "Shared" / "Owner.csproj"
        other.symlink_to(outside / "E" / "E.csproj")
        owner.symlink_to(f"../../{outside.name}/E/E.csproj")
        listed = "".join(
            f'Project("{{FAE04EC0-301F-11D3-BF4B-00C04F79EFBC}}") = "{name}", "{entry}", "{{{name}}}"\r\nEndProject\r\n'
            for name, entry in (("Other", "Lone\\Other.csproj"), ("Owner", "Shared\\Owner.csproj"))
        )
        (self.root / "App.sln").write_text(SOLUTION + listed, encoding="utf-8")
        self.changed("src/App/Program.cs")
        touched: list[tuple[str, bool]] = []
        with recording_reaches(touched):
            grouped = self.package_lines()
        self.assertEqual(
            [
                ["Lone\\Other.csproj", self.linked_out(other, outside / "E" / "E.csproj")],
                ["Shared\\Owner.csproj", self.linked_out(owner, Path(f"../../{outside.name}/E/E.csproj"))],
            ],
            grouped["REFUSED"],
        )
        self.assertEqual([], reached(touched, [other, owner], outside))
        self.changed("src/App/Program.cs", "Shared/Code.cs")
        self.msbuild.calls.clear()
        touched.clear()
        with recording_reaches(touched):
            status, grouped = self.run_package()
        self.assertEqual(1, status)
        failed = (
            f"FAILED {owner} cannot be examined: {self.linked_out(owner, Path(f'../../{outside.name}/E/E.csproj'))}"
        )
        self.assertEqual(failed, list(grouped)[-1])
        self.assertEqual([], self.msbuild.calls)
        self.assertEqual([], reached(touched, [other, owner], outside))

    def test_a_failed_evaluation_keeps_a_project_path_holding_a_lone_cr_whole(self) -> None:
        # MSBuild ends a line of its output at LF, or CRLF on Windows; a CR alone is part of the path it names.
        reason = packages.msbuild_failure(Completed(1, b"/src/a\rb.csproj : error MSB4025: ...\n"))
        self.assertTrue(reason.startswith("it exited with code 1: /src/a"), reason)
        self.assertIn("b.csproj : error MSB4025: ...", reason)
