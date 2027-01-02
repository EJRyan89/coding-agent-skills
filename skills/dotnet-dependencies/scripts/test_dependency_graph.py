"""Regression tests for the dependency graph's queries on a mixed solution of invented projects."""

from __future__ import annotations

import argparse
import ast
import contextlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path
from typing import Any, override
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import atomic_file
import dependency_graph
import dotnet_solution
import file_presence
import frontmatter
import link_probe
import msbuild_evaluation
import msbuild_reader
import path_containment
import tree_reader
from dependency_graph import main
from dotnet_solution import same_path
from flat_text import flat_text
from sdk_why import DEFAULT_TIMEOUT_SECONDS, Completed, SdkPath, Services
from test_msbuild_reader import failing_without_a_file, stat_failing_at
from test_path_keys import comparing_paths_as_windows
from test_permission_denial import makes_file_links

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = unittest.skipUnless(makes_file_links(), "Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}

SCRIPT = Path(__file__).resolve().parent / "dependency_graph.py"
CSHARP = "{FAE04EC0-301F-11D3-BF4B-00C04F79EFBC}"
WEB_PROJECT = """<?xml version="1.0" encoding="utf-8"?>
<Project ToolsVersion="15.0" xmlns="http://schemas.microsoft.com/developer/msbuild/2003">
  <PropertyGroup>
    <TargetFrameworkVersion>v4.7.2</TargetFrameworkVersion>
  </PropertyGroup>
  <ItemGroup>
    <Reference Include="Lantern.Json, Version=13.0.0.0, Culture=neutral">
      <HintPath>..\\..\\packages\\Lantern.Json.13.0.1\\lib\\net45\\Lantern.Json.dll</HintPath>
    </Reference>
    <Reference Include="Lantern.Core, Version=2.0.0.0, Culture=neutral">
      <HintPath>..\\..\\packages\\Lantern.Core.2.0.0\\lib\\net45\\Lantern.Core.dll</HintPath>
    </Reference>
    <Reference Include="Quill.Http, Version=1.2.0.0, Culture=neutral">
      <HintPath>..\\..\\packages\\Quill.Http.1.2.0\\lib\\net45\\Quill.Http.dll</HintPath>
    </Reference>
    <Reference Include="System.Web" />
  </ItemGroup>
  <ItemGroup>
    <ProjectReference Include="..\\Harbor.Core\\Harbor.Core.csproj" />
  </ItemGroup>
</Project>
"""
WEB_PACKAGES = """<?xml version="1.0" encoding="utf-8"?>
<packages>
  <package id="Lantern.Core" version="2.0.0" targetFramework="net472" />
  <package id="Lantern.Json" version="13.0.1" targetFramework="net472" />
  <package id="Quill.Http" version="1.2.0" targetFramework="net472" />
</packages>
"""
WEB_CONFIG = """<?xml version="1.0"?>
<configuration>
  <runtime>
    <assemblyBinding xmlns="urn:schemas-microsoft-com:asm.v1">
      <dependentAssembly>
        <assemblyIdentity name="Lantern.Json" culture="neutral" />
        <bindingRedirect oldVersion="0.0.0.0-13.0.0.0" newVersion="13.0.0.0" />
      </dependentAssembly>
      <dependentAssembly>
        <assemblyIdentity name="Quill.Http" culture="neutral" />
        <bindingRedirect oldVersion="0.0.0.0-2.0.0.0" newVersion="2.0.0.0" />
      </dependentAssembly>
      <dependentAssembly>
        <assemblyIdentity name="Ghost.Assembly" culture="neutral" />
        <bindingRedirect oldVersion="0.0.0.0-1.0.0.0" newVersion="1.0.0.0" />
      </dependentAssembly>
    </assemblyBinding>
  </runtime>
</configuration>
"""
CORE_NUSPEC = """<?xml version="1.0"?>
<package xmlns="http://schemas.microsoft.com/packaging/2013/05/nuspec.xsd">
  <metadata>
    <id>Lantern.Core</id>
    <version>2.0.0</version>
    <dependencies>
      <dependency id="Lantern.Json" version="[12.0.0, )" />
    </dependencies>
  </metadata>
</package>
"""
JSON_NUSPEC = """<package><metadata><id>Lantern.Json</id><version>13.0.1</version></metadata></package>
"""
CORE_PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>
  <ItemGroup>
    <PackageReference Include="Quill.Http" Version="1.2.0" />
  </ItemGroup>
</Project>
"""
CORE_ASSETS = {
    "version": 3,
    "targets": {
        "net8.0": {
            "Lantern.Json/12.0.3": {"type": "package", "compile": {"lib/netstandard2.0/Lantern.Json.dll": {}}},
            "Quill.Http/1.2.0": {
                "type": "package",
                "dependencies": {"Lantern.Json": "12.0.3"},
                "compile": {"lib/net8.0/Quill.Http.dll": {}},
            },
        }
    },
    "libraries": {},
    "projectFileDependencyGroups": {"net8.0": ["Quill.Http >= 1.2.0"]},
    "packageFolders": {},
    "project": {
        "frameworks": {"net8.0": {"dependencies": {"Quill.Http": {"target": "Package", "version": "[1.2.0, )"}}}}
    },
}
TESTS_PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>
  <ItemGroup>
    <PackageReference Include="Lantern.Json" />
    <ProjectReference Include="../Harbor.Core/Harbor.Core.csproj" />
  </ItemGroup>
</Project>
"""
CENTRAL = """<Project>
  <ItemGroup><PackageVersion Include="Lantern.Json" Version="13.0.1" /></ItemGroup>
</Project>
"""
CYAN = "\x1b[38;5;14m"
RESET = "\x1b[0m"
SDK_CORE_TEXT = (
    "Project 'Harbor.Core' has the following dependency graph(s) for \r\n"
    "'Lantern.Json':\r\n"
    "\r\n"
    "  [net8.0]                                                                      \r\n"
    "  \u2514\u2500\u2500 Quill.Http (v1.2.0)                                                       \r\n"
    f"      \u2514\u2500\u2500 {CYAN}Lantern.Json (v12.0.3){RESET}\r\n"
    "\r\n"
)
SDK_ABSENT_TEXT = "Project 'Harbor.Core' does not have a dependency on '{name}'.\r\n"


def remove_file_and_directory(path: Path) -> None:
    path.unlink()
    path.parent.rmdir()


def solution(*projects: str) -> str:
    lines = ["Microsoft Visual Studio Solution File, Format Version 12.00"]
    for number, project in enumerate(projects):
        lines += [f'Project("{CSHARP}") = "{Path(project).stem}", "{project}", "{{{number}}}"', "EndProject"]
    lines += [
        'Project("{2150E333-8FDC-42A3-9474-1A3956D46DE8}") = "Solution Items", "Solution Items", "{X}"',
        "EndProject",
    ]
    return "\r\n".join(lines) + "\r\n"


class FakeSdk:
    """A `dotnet nuget why` that answers Harbor.Core from the captured text and refuses every other project."""

    def __init__(self) -> None:
        self.commands: list[list[str]] = []

    def __call__(self, arguments: Sequence[str], timeout: float, folder: Path) -> Completed:
        self.commands.append(list(arguments))
        project, package = Path(arguments[-2]), arguments[-1]
        if folder != project.parent:
            raise AssertionError(f"dotnet nuget why ran in {folder}, not the folder of {project}")
        if project.stem != "Harbor.Core":
            return Completed(
                0, "No assets file was found for the project. Please run restore before running this command."
            )
        if package.casefold() == "lantern.json":
            return Completed(0, SDK_CORE_TEXT)
        return Completed(0, SDK_ABSENT_TEXT.format(name=package))


class Fixture(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="dotnet-dependencies-graph-")).resolve()
        self.addCleanup(self.remove_root)
        self.sdk = FakeSdk()
        self.with_dotnet = Services(
            run=self.sdk, which=lambda name: "C:/tools/dotnet.exe" if name == "dotnet" else None
        )
        self.without_dotnet = Services(run=self.sdk, which=lambda name: None)

    def remove_root(self) -> None:
        for path in sorted(self.root.rglob("*"), reverse=True):
            path.rmdir() if path.is_dir() else path.unlink()
        self.root.rmdir()

    def write(self, relative: str, text: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def mixed_solution(self, assets: bool = True) -> Path:
        self.write("src/Harbor.Web/Harbor.Web.csproj", WEB_PROJECT)
        self.write("src/Harbor.Web/packages.config", WEB_PACKAGES)
        self.write("src/Harbor.Web/Web.config", WEB_CONFIG)
        self.write("packages/Lantern.Core.2.0.0/Lantern.Core.nuspec", CORE_NUSPEC)
        self.write("packages/Lantern.Core.2.0.0/lib/net45/Lantern.Core.dll", "")
        self.write("packages/Lantern.Json.13.0.1/Lantern.Json.nuspec", JSON_NUSPEC)
        self.write("packages/Lantern.Json.13.0.1/lib/net45/Lantern.Json.dll", "")
        self.write("src/Harbor.Core/Harbor.Core.csproj", CORE_PROJECT)
        if assets:
            self.write("src/Harbor.Core/obj/project.assets.json", json.dumps(CORE_ASSETS))
        self.write("src/Harbor.Tests/Harbor.Tests.csproj", TESTS_PROJECT)
        self.write("Directory.Packages.props", CENTRAL)
        return self.write(
            "Harbor.sln",
            solution(
                "src\\Harbor.Web\\Harbor.Web.csproj",
                "src\\Harbor.Core\\Harbor.Core.csproj",
                "src\\Harbor.Tests\\Harbor.Tests.csproj",
            ),
        )

    def unplace_assets(self, *projects: Path) -> None:
        """Have each project name its assets file through a property no file sets, and hold none in obj/, so the walk
        cannot place it and only `--ask-sdk` reaches it, through `dotnet nuget why`; its walk then knows its direct
        references alone."""
        for project in projects:
            text = project.read_text(encoding="utf-8")
            opening = text.index(">", text.index("<Project")) + 1
            project.write_text(text[:opening] + UNPLACED_ASSETS + text[opening:], encoding="utf-8", newline="\n")
            (project.parent / "obj" / "project.assets.json").unlink(missing_ok=True)

    def run_main(self, *arguments: str, services: Services | None = None) -> tuple[int, list[list[str]]]:
        """Run the script's main with `arguments`; given `--ask-sdk`, run it as ask_sdk.py runs it, the one entry point
        that asks the SDK."""
        output = io.StringIO()
        asked = "--ask-sdk" in arguments
        with contextlib.redirect_stdout(output):
            code = main([item for item in arguments if item != "--ask-sdk"], services or self.without_dotnet, asked)
        return code, [line.split("\t") for line in output.getvalue().splitlines()]

    def lines(self, rows: list[list[str]], key: str) -> list[list[str]]:
        return [row[1:] for row in rows if row[0] == key]


class GraphTests(Fixture):
    def test_each_project_states_its_style_and_where_its_package_edges_came_from(self) -> None:
        root = self.mixed_solution()
        _, rows = self.run_main("conflicts", "--root", str(root))
        self.assertEqual([root.as_posix()], self.lines(rows, "ROOT")[0])
        self.assertEqual(
            [
                ["src/Harbor.Core/Harbor.Core.csproj", "sdk", "assets", "listed"],
                ["src/Harbor.Tests/Harbor.Tests.csproj", "sdk", "direct", "listed"],
                ["src/Harbor.Web/Harbor.Web.csproj", "legacy", "nuspec", "listed"],
            ],
            self.lines(rows, "PROJECT"),
        )
        self.assertEqual([], self.lines(rows, "UNREADABLE"))

    def test_a_package_lib_folder_whose_stat_fails_is_unreadable_rather_than_shipping_no_assembly(self) -> None:
        root = self.mixed_solution()
        lib = self.root / "packages" / "Lantern.Core.2.0.0" / "lib"
        real_stat = Path.stat

        def denied(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            if path == lib:
                raise PermissionError(13, "Permission denied", str(path))
            return real_stat(path, follow_symlinks=follow_symlinks)

        with mock.patch.object(Path, "stat", autospec=True, side_effect=denied):
            _, rows = self.run_main("conflicts", "--root", str(root))
        self.assertEqual([["packages/Lantern.Core.2.0.0/lib", "Permission denied"]], self.lines(rows, "UNREADABLE"))

    def test_the_solution_properties_are_set_for_a_solution_root_alone(self) -> None:
        # Built by a solution, $(SolutionPath) is set and the reference is left out; searched from a folder, it may
        # come from anywhere, so the reference may apply.
        self.write(
            "src/App/App.csproj",
            '<Project Sdk="Microsoft.NET.Sdk">\n'
            "  <PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>\n"
            "  <ItemGroup>\n"
            '    <PackageReference Include="Lantern.Json" Version="13.0.1" Condition="\'$(SolutionPath)\' == \'\'" />\n'
            "  </ItemGroup>\n"
            "</Project>\n",
        )
        with_solution = self.write("App.sln", solution("src\\App\\App.csproj"))
        _, rows = self.run_main("why", "Lantern.Json", "--root", str(with_solution))
        self.assertEqual(([], [["Lantern.Json"]]), (self.lines(rows, "PATH"), self.lines(rows, "MISSING")))
        with_solution.unlink()
        _, rows = self.run_main("why", "Lantern.Json", "--root", str(self.root))
        self.assertEqual(
            [["src/App/App.csproj", "-", "Lantern.Json", "graph", "Lantern.Json (v13.0.1)"]], self.lines(rows, "PATH")
        )

    def test_why_walks_the_graph_for_every_project_when_dotnet_is_absent(self) -> None:
        root = self.mixed_solution()
        code, rows = self.run_main("why", "Lantern.Json", "--root", str(root))
        self.assertEqual(0, code)
        self.assertEqual([], self.sdk.commands)
        self.assertEqual(
            [
                [
                    "src/Harbor.Core/Harbor.Core.csproj",
                    "net8.0",
                    "Lantern.Json",
                    "graph",
                    "Quill.Http (v1.2.0) > Lantern.Json (v12.0.3)",
                ],
                [
                    "src/Harbor.Tests/Harbor.Tests.csproj",
                    "-",
                    "Lantern.Json",
                    "graph",
                    "Harbor.Core (project) > Quill.Http (v1.2.0) > Lantern.Json (v12.0.3)",
                ],
                ["src/Harbor.Tests/Harbor.Tests.csproj", "-", "Lantern.Json", "graph", "Lantern.Json (v13.0.1)"],
                [
                    "src/Harbor.Web/Harbor.Web.csproj",
                    "-",
                    "Lantern.Json",
                    "graph",
                    "Harbor.Core (project) > Quill.Http (v1.2.0) > Lantern.Json (v12.0.3)",
                ],
                [
                    "src/Harbor.Web/Harbor.Web.csproj",
                    "-",
                    "Lantern.Json",
                    "graph",
                    "Lantern.Core (v2.0.0) > Lantern.Json (v13.0.1)",
                ],
                ["src/Harbor.Web/Harbor.Web.csproj", "-", "Lantern.Json", "graph", "Lantern.Json (v13.0.1)"],
                [
                    "src/Harbor.Web/Harbor.Web.csproj",
                    "-",
                    "Lantern.Json",
                    "graph",
                    "Lantern.Json (v13.0.0.0, assembly)",
                ],
            ],
            self.lines(rows, "PATH"),
        )
        self.assertEqual([["7", "1", "0"]], self.lines(rows, "SUMMARY"))

    def test_why_asks_the_sdk_only_under_the_flag_for_a_project_whose_assets_the_walk_cannot_place(self) -> None:
        root = self.mixed_solution()
        self.unplace_assets(self.root / "src" / "Harbor.Core" / "Harbor.Core.csproj")
        code, rows = self.run_main(
            "why", "Lantern.Json", "Nothing.Here", "--root", str(root), "--ask-sdk", services=self.with_dotnet
        )
        self.assertEqual(0, code)
        self.assertEqual(
            [
                [str(self.root / "src" / "Harbor.Core" / "Harbor.Core.csproj"), "Lantern.Json"],
                [str(self.root / "src" / "Harbor.Core" / "Harbor.Core.csproj"), "Nothing.Here"],
            ],
            [command[3:] for command in self.sdk.commands],
        )
        paths = self.lines(rows, "PATH")
        self.assertIn(
            [
                "src/Harbor.Core/Harbor.Core.csproj",
                "net8.0",
                "Lantern.Json",
                "sdk",
                "Quill.Http (v1.2.0) > Lantern.Json (v12.0.3)",
            ],
            paths,
        )
        self.assertEqual({"graph"}, {row[3] for row in paths if not row[0].startswith("src/Harbor.Core")})
        self.assertEqual([], self.lines(rows, "SDK_FAILED"))
        # The walk knows Harbor.Core's direct references alone, so the chains through it end at Quill.Http.
        self.assertEqual(5, len(paths))
        self.assertEqual([["Nothing.Here"]], self.lines(rows, "MISSING"))
        self.assertEqual([["5", "1", "1"]], self.lines(rows, "SUMMARY"))

    def test_a_stale_or_absent_restore_is_answered_by_the_walk_alone(self) -> None:
        # A restore older than its project is read as it stands, as `dotnet nuget why` reads it; the SDK is not asked.
        root = self.mixed_solution()
        assets = self.root / "src" / "Harbor.Core" / "obj" / "project.assets.json"
        old = time.time() - 600
        os.utime(assets, (old, old))
        _, rows = self.run_main("why", "Lantern.Json", "--root", str(root), "--ask-sdk", services=self.with_dotnet)
        self.assertEqual([], self.sdk.commands)
        self.assertEqual({"graph"}, {row[3] for row in self.lines(rows, "PATH")})
        assets.unlink()
        _, rows = self.run_main("why", "Lantern.Json", "--root", str(root), "--ask-sdk", services=self.with_dotnet)
        self.assertEqual([], self.sdk.commands)
        self.assertEqual(
            [["src/Harbor.Core/Harbor.Core.csproj", "sdk", "direct", "listed"]],
            [row for row in self.lines(rows, "PROJECT") if "Core" in row[0]],
        )
        # Without a restore the SDK project's direct references are all the graph knows, stated as `direct`.
        self.assertEqual([], [row for row in self.lines(rows, "PATH") if row[0].startswith("src/Harbor.Core")])

    def test_a_failed_sdk_run_is_reported_and_leaves_the_project_to_the_graph(self) -> None:
        root = self.mixed_solution()
        self.unplace_assets(self.root / "src" / "Harbor.Core" / "Harbor.Core.csproj")
        for run, reason in (
            (
                lambda arguments, timeout, folder: Completed(1, "boom"),
                "dotnet nuget why answered nothing (exit code 1); the first line it printed, which the script cannot"
                " read: boom",
            ),
            # A run that fails after printing a heading and part of a tree is no answer either.
            (
                lambda arguments, timeout, folder: Completed(1, SDK_CORE_TEXT),
                "dotnet nuget why exited with code 1 after printing part of an answer",
            ),
            (
                lambda arguments, timeout, folder: Completed(-1, "", timed_out=True),
                f"dotnet nuget why did not finish within {DEFAULT_TIMEOUT_SECONDS} seconds",
            ),
        ):
            with self.subTest(reason=reason):
                services = Services(run=run, which=self.with_dotnet.which)
                code, rows = self.run_main("why", "Lantern.Json", "--root", str(root), "--ask-sdk", services=services)
                # The failure is not a finding in the solution: the graph walk answered the project, from its direct
                # references alone, which reach no Lantern.Json, and every other project as it would without the SDK.
                self.assertEqual(0, code)
                self.assertEqual(
                    [["src/Harbor.Core/Harbor.Core.csproj", "Lantern.Json", reason]], self.lines(rows, "SDK_FAILED")
                )
                _, walked = self.run_main("why", "Lantern.Json", "--root", str(root))
                self.assertEqual(self.lines(walked, "PATH"), self.lines(rows, "PATH"))

    def test_why_all_lists_everything_one_project_reaches_with_its_first_hop(self) -> None:
        root = self.mixed_solution()
        code, rows = self.run_main(
            "why",
            "--all",
            "--project",
            str(self.root / "src" / "Harbor.Web" / "Harbor.Web.csproj"),
            "--root",
            str(root),
        )
        self.assertEqual(0, code)
        self.assertEqual(
            [
                [
                    "src/Harbor.Web/Harbor.Web.csproj",
                    "-",
                    "Lantern.Core",
                    "2.0.0.0",
                    "assembly",
                    "Lantern.Core (v2.0.0.0, assembly)",
                ],
                [
                    "src/Harbor.Web/Harbor.Web.csproj",
                    "-",
                    "Lantern.Json",
                    "13.0.0.0",
                    "assembly",
                    "Lantern.Json (v13.0.0.0, assembly)",
                ],
                [
                    "src/Harbor.Web/Harbor.Web.csproj",
                    "-",
                    "Quill.Http",
                    "1.2.0.0",
                    "assembly",
                    "Quill.Http (v1.2.0.0, assembly)",
                ],
                ["src/Harbor.Web/Harbor.Web.csproj", "-", "System.Web", "-", "framework", "System.Web (framework)"],
                ["src/Harbor.Web/Harbor.Web.csproj", "-", "Lantern.Core", "2.0.0", "package", "Lantern.Core (v2.0.0)"],
                ["src/Harbor.Web/Harbor.Web.csproj", "-", "Lantern.Json", "12.0.3", "package", "Harbor.Core (project)"],
                [
                    "src/Harbor.Web/Harbor.Web.csproj",
                    "-",
                    "Lantern.Json",
                    "13.0.1",
                    "package",
                    "Lantern.Json (v13.0.1)",
                ],
                ["src/Harbor.Web/Harbor.Web.csproj", "-", "Quill.Http", "1.2.0", "package", "Quill.Http (v1.2.0)"],
                ["src/Harbor.Web/Harbor.Web.csproj", "-", "Harbor.Core", "-", "project", "Harbor.Core (project)"],
            ],
            self.lines(rows, "REACHES"),
        )
        self.assertEqual([["9"]], self.lines(rows, "SUMMARY"))

    def test_where_names_each_project_and_how_its_references_resolve_to_the_assembly(self) -> None:
        root = self.mixed_solution()
        code, rows = self.run_main("where", "lantern.json", "--root", str(root))
        self.assertEqual(0, code)
        self.assertEqual(
            [
                [
                    "src/Harbor.Core/Harbor.Core.csproj",
                    "net8.0",
                    "Lantern.Json",
                    "package",
                    "12.0.3",
                    "Quill.Http (v1.2.0)",
                ],
                [
                    "src/Harbor.Tests/Harbor.Tests.csproj",
                    "-",
                    "Lantern.Json",
                    "package",
                    "13.0.1",
                    "Lantern.Json (v13.0.1)",
                ],
                [
                    "src/Harbor.Web/Harbor.Web.csproj",
                    "-",
                    "Lantern.Json",
                    "reference",
                    "13.0.0.0",
                    "..\\..\\packages\\Lantern.Json.13.0.1\\lib\\net45\\Lantern.Json.dll",
                ],
                [
                    "src/Harbor.Web/Harbor.Web.csproj",
                    "-",
                    "Lantern.Json",
                    "package",
                    "13.0.1",
                    "Lantern.Json (v13.0.1)",
                ],
            ],
            self.lines(rows, "WHERE"),
        )
        self.assertEqual([["3"]], self.lines(rows, "SUMMARY"))
        _, rows = self.run_main("where", "System.Web", "--root", str(root))
        self.assertEqual(
            [["src/Harbor.Web/Harbor.Web.csproj", "-", "System.Web", "framework", "-", "-"]], self.lines(rows, "WHERE")
        )
        _, rows = self.run_main("where", "Harbor.Core", "--root", str(root))
        self.assertEqual(
            [
                [
                    "src/Harbor.Tests/Harbor.Tests.csproj",
                    "-",
                    "Harbor.Core",
                    "project",
                    "-",
                    "src/Harbor.Core/Harbor.Core.csproj",
                ],
                [
                    "src/Harbor.Web/Harbor.Web.csproj",
                    "-",
                    "Harbor.Core",
                    "project",
                    "-",
                    "src/Harbor.Core/Harbor.Core.csproj",
                ],
            ],
            self.lines(rows, "WHERE"),
        )

    def test_conflicts_name_each_side_of_a_version_split_and_the_redirects_to_check(self) -> None:
        root = self.mixed_solution()
        code, rows = self.run_main("conflicts", "--root", str(root))
        self.assertEqual(1, code)
        self.assertEqual(
            [
                [
                    "Lantern.Json",
                    "package",
                    "12.0.3",
                    "src/Harbor.Core/Harbor.Core.csproj",
                    "net8.0",
                    "Quill.Http (v1.2.0)",
                ],
                [
                    "Lantern.Json",
                    "package",
                    "12.0.3",
                    "src/Harbor.Tests/Harbor.Tests.csproj",
                    "-",
                    "Harbor.Core (project)",
                ],
                ["Lantern.Json", "package", "12.0.3", "src/Harbor.Web/Harbor.Web.csproj", "-", "Harbor.Core (project)"],
                [
                    "Lantern.Json",
                    "package",
                    "13.0.1",
                    "src/Harbor.Tests/Harbor.Tests.csproj",
                    "-",
                    "Lantern.Json (v13.0.1)",
                ],
                [
                    "Lantern.Json",
                    "package",
                    "13.0.1",
                    "src/Harbor.Web/Harbor.Web.csproj",
                    "-",
                    "Lantern.Json (v13.0.1)",
                ],
            ],
            self.lines(rows, "CONFLICT"),
        )
        self.assertEqual(
            [["src/Harbor.Web/Harbor.Web.csproj", "src/Harbor.Web/Web.config", "Quill.Http", "2.0.0.0", "1.2.0.0"]],
            self.lines(rows, "REDIRECT_STALE"),
        )
        self.assertEqual(
            [["src/Harbor.Web/Harbor.Web.csproj", "src/Harbor.Web/Web.config", "Ghost.Assembly", "1.0.0.0"]],
            self.lines(rows, "REDIRECT_UNREFERENCED"),
        )
        self.assertEqual([["1", "1"]], self.lines(rows, "SUMMARY"))

    def test_project_narrows_every_query_and_an_unknown_project_fails(self) -> None:
        root = self.mixed_solution()
        core = str(self.root / "src" / "Harbor.Core" / "Harbor.Core.csproj")
        _, rows = self.run_main("why", "Lantern.Json", "--root", str(root), "--project", core)
        self.assertEqual(1, len(self.lines(rows, "PATH")))
        code, rows = self.run_main("conflicts", "--root", str(root), "--project", core)
        self.assertEqual((0, [["0", "0"]]), (code, self.lines(rows, "SUMMARY")))
        code, rows = self.run_main(
            "where", "Lantern.Json", "--root", str(root), "--project", str(self.root / "nowhere.csproj")
        )
        self.assertEqual(1, code)
        self.assertTrue(rows[-1][0].startswith("FAILED "), rows[-1])
        self.assertIn("is not a project of", rows[-1][0])

    def test_a_failure_naming_a_path_that_holds_a_line_or_field_break_is_one_line(self) -> None:
        root = self.mixed_solution()
        breaks = [chr(code) for code in range(0x3000) if len(f"a{chr(code)}b".splitlines()) == 2]
        for character in [*breaks, "\t"]:
            with self.subTest(character=f"U+{ord(character):04X}"):
                project = str(self.root / f"no{character}STOP\twhere.csproj")
                code, rows = self.run_main("where", "Lantern.Json", "--root", str(root), "--project", project)
                self.assertEqual(1, code)
                self.assertEqual(1, len(rows[-1]), rows[-1])
                self.assertTrue(rows[-1][0].startswith("FAILED "), rows)
                self.assertIn(flat_text(project), rows[-1][0])
                self.assertFalse(any(row[0].startswith("STOP") for row in rows), rows)

    def test_unreadable_files_cost_their_own_facts_and_exit_1(self) -> None:
        root = self.mixed_solution()
        self.write("src/Harbor.Tests/Harbor.Tests.csproj", "<Project Sdk='Microsoft.NET.Sdk'><ItemGroup></Project>")
        self.write("src/Harbor.Web/packages.config", "<!DOCTYPE packages><packages />")
        code, rows = self.run_main("why", "Lantern.Json", "--root", str(root))
        self.assertEqual(1, code)
        unreadable = self.lines(rows, "UNREADABLE")
        self.assertEqual(
            ["src/Harbor.Tests/Harbor.Tests.csproj", "src/Harbor.Web/packages.config"],
            sorted(row[0] for row in unreadable),
        )
        self.assertTrue(any("DOCTYPE" in row[1] for row in unreadable))
        self.assertTrue(any("not well-formed" in row[1] for row in unreadable))
        self.assertIn(
            ["src/Harbor.Tests/Harbor.Tests.csproj", "legacy", "direct", "listed"], self.lines(rows, "PROJECT")
        )
        # The web project keeps its assembly references though its packages.config was refused.
        self.assertIn(
            ["src/Harbor.Web/Harbor.Web.csproj", "-", "Lantern.Json", "graph", "Lantern.Json (v13.0.0.0, assembly)"],
            self.lines(rows, "PATH"),
        )
        self.assertEqual("SUMMARY", rows[-1][0])

    @LINKABLE
    def test_a_solution_entry_that_is_a_link_to_nothing_is_not_found(self) -> None:
        # Nothing can be read through a link to nothing, so the project it stands for is not found.
        root = self.mixed_solution()
        self.write("Harbor.sln", solution("src\\Harbor.Web\\Harbor.Web.csproj", "src\\Gone\\Gone.csproj"))
        gone = root.parent / "src" / "Gone"
        gone.mkdir(parents=True)
        (gone / "Gone.csproj").symlink_to(gone / "Nowhere.csproj")
        _, rows = self.run_main("why", "Quill.Http", "--root", str(root))
        self.assertEqual(
            [["src/Gone/Gone.csproj", "listed by the solution but not found"]], self.lines(rows, "UNREADABLE")
        )

    def test_a_solution_entry_that_is_missing_and_a_referenced_project_outside_the_list_are_reported(self) -> None:
        root = self.mixed_solution()
        self.write("Harbor.sln", solution("src\\Harbor.Web\\Harbor.Web.csproj", "src\\Gone\\Gone.csproj"))
        _, rows = self.run_main("why", "Quill.Http", "--root", str(root))
        self.assertEqual(
            [["src/Gone/Gone.csproj", "listed by the solution but not found"]], self.lines(rows, "UNREADABLE")
        )
        self.assertEqual(
            [
                ["src/Harbor.Core/Harbor.Core.csproj", "sdk", "assets", "referenced"],
                ["src/Harbor.Web/Harbor.Web.csproj", "legacy", "nuspec", "listed"],
            ],
            self.lines(rows, "PROJECT"),
        )

    def test_two_solutions_are_named_in_one_order_on_every_platform(self) -> None:
        for name in ("app.sln", "Zoo.sln"):
            self.write(name, solution())
        with comparing_paths_as_windows():
            code, rows = self.run_main("where", "Lantern.Json", "--root", str(self.root))
        self.assertEqual(1, code)
        self.assertIn("more than one solution (Zoo.sln, app.sln)", rows[-1][0])

    def test_a_solution_double_quotes_do_not_keep_is_not_offered_as_a_root(self) -> None:
        # The skill passes a name of the list back as --root "<solution or directory>", where a shell would run it.
        for name in ("App$(mkdir pwned).sln", "Harbor.sln", "Old`id`.sln", "Zoo.sln"):
            self.write(name, solution())
        code, rows = self.run_main("conflicts", "--root", str(self.root))
        self.assertEqual(1, code)
        self.assertEqual(
            [
                f"FAILED {self.root} holds more than one solution (Harbor.sln, Zoo.sln); name one with --root; left "
                "out App$(mkdir pwned).sln, whose name holds a dollar sign, which a command cannot pass back in "
                "double quotes; left out Old`id`.sln, whose name holds a backtick, which a command cannot pass back "
                "in double quotes"
            ],
            rows[-1],
        )
        for name in ("Harbor.sln", "Zoo.sln", "Old`id`.sln"):
            (self.root / name).unlink()
        self.write("$HOME.sln", solution())
        _, rows = self.run_main("conflicts", "--root", str(self.root))
        self.assertEqual(
            [
                f"FAILED {self.root} holds more than one solution and --root can name none; rename the one to read; "
                "left out $HOME.sln, whose name holds a dollar sign, which a command cannot pass back in double "
                "quotes; left out App$(mkdir pwned).sln, whose name holds a dollar sign, which a command cannot "
                "pass back in double quotes"
            ],
            rows[-1],
        )

    def test_root_takes_a_slnx_a_directory_with_one_solution_or_a_directory_to_search(self) -> None:
        root = self.mixed_solution()
        root.unlink()
        self.write("Harbor.slnx", '<Solution><Project Path="src/Harbor.Web/Harbor.Web.csproj" /></Solution>')
        _, rows = self.run_main("where", "Lantern.Json", "--root", str(self.root))
        self.assertEqual([(self.root / "Harbor.slnx").as_posix()], self.lines(rows, "ROOT")[0])
        self.assertEqual(2, len(self.lines(rows, "PROJECT")))
        self.write("Other.sln", solution())
        code, rows = self.run_main("where", "Lantern.Json", "--root", str(self.root))
        self.assertEqual(1, code)
        self.assertIn("more than one solution (Harbor.slnx, Other.sln)", rows[-1][0])
        # A solution whose name holds ", " is quoted, so it never reads as two solutions.
        self.write("Docks, Old.sln", solution())
        code, rows = self.run_main("where", "Lantern.Json", "--root", str(self.root))
        self.assertEqual(1, code)
        self.assertIn('more than one solution ("Docks, Old.sln", Harbor.slnx, Other.sln)', rows[-1][0])
        (self.root / "Docks, Old.sln").unlink()
        (self.root / "Harbor.slnx").unlink()
        (self.root / "Other.sln").unlink()
        _, rows = self.run_main("where", "Lantern.Json", "--root", str(self.root))
        self.assertEqual([self.root.as_posix()], self.lines(rows, "ROOT")[0])
        self.assertEqual(3, len(self.lines(rows, "PROJECT")))
        code, rows = self.run_main("where", "Lantern.Json", "--root", str(self.root / "packages"))
        self.assertEqual(1, code)
        self.assertIn("no solution or .csproj found", rows[-1][0])
        _, rows = self.run_main("where", "Lantern.Json", "--root", str(self.root / "Directory.Packages.props"))
        self.assertIn("is not a .sln or .slnx solution", rows[-1][0])

    def test_graph_writes_a_mermaid_or_dot_file_and_refuses_a_path_in_a_skills_directory(self) -> None:
        root = self.mixed_solution()
        code, rows = self.run_main("graph", "--root", str(root))
        self.assertEqual(0, code)
        (wrote,) = self.lines(rows, "WROTE")
        written = Path(wrote[0])
        self.addCleanup(remove_file_and_directory, written)
        self.assertTrue(written.name == "graph.mmd" and written.parent.name.startswith("dotnet-dependencies-"))
        text = written.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("graph LR\n"))
        self.assertIn('["src/Harbor.Web/Harbor.Web.csproj"]:::project', text)
        self.assertIn('["Lantern.Json 13.0.1"]:::package', text)
        self.assertIn('["System.Web"]:::framework', text)
        self.assertIn(" --> ", text)
        self.assertEqual([wrote[1:]], self.lines(rows, "SUMMARY"))
        target = self.root / "out" / "graph.dot"
        code, rows = self.run_main("graph", "--format", "dot", "--output", str(target), "--root", str(root))
        self.assertEqual(0, code)
        dot = target.read_text(encoding="utf-8")
        self.assertTrue(dot.startswith("digraph dependencies {\n"))
        self.assertIn('[label="Lantern.Json 12.0.3" shape=ellipse]', dot)
        self.assertIn(" -> ", dot)
        inside = SCRIPT.parent / "graph.mmd"
        code, rows = self.run_main("graph", "--output", str(inside), "--root", str(root))
        self.assertEqual(1, code)
        self.assertIn("inside the skills directory", rows[-1][0])
        self.assertFalse(inside.exists())

    def test_an_output_whose_path_a_line_cannot_print_as_it_is_is_refused_before_anything_is_written(self) -> None:
        # The WROTE line prints the graph file's path, which the agent gives the user, so a path the line would show
        # escaped or with a whitespace run collapsed names another file: it is refused before the query runs.
        root = self.mixed_solution()
        for name in ("zero" + chr(0x200D) + "width.mmd", "hangul" + chr(0x3164) + "filler.mmd", "two  spaces.mmd"):
            target = self.root / "out" / name
            with self.subTest(name=ascii(name)):
                code, rows = self.run_main("graph", "--output", str(target), "--root", str(root))
                shown = flat_text(repr(str(dependency_graph.given_path(target))))
                self.assertEqual(
                    (
                        1,
                        f"FAILED the graph file {shown} holds a character a line shows only as a space or an escape,"
                        " or ends in whitespace a line drops, so the WROTE line would name another file; choose a path"
                        " that prints as it is",
                    ),
                    (code, "\t".join(rows[-1])),
                )
                self.assertFalse(target.exists())
                self.assertEqual([], self.lines(rows, "WROTE"))

    def test_a_graph_query_or_write_that_fails_leaves_no_temporary_folder(self) -> None:
        # The folder the graph file goes in is made only once there is a graph to write, and removed when the write
        # fails, so neither a project the solution does not hold nor a failed write leaves an empty folder behind.
        root = self.mixed_solution()
        temporary = Path(tempfile.mkdtemp(prefix="dotnet-dependencies-graph-temporary-")).resolve()
        self.addCleanup(shutil.rmtree, temporary, True)
        with mock.patch.object(tempfile, "tempdir", str(temporary)):
            missing = self.root / "Nope" / "Nope.csproj"
            code, rows = self.run_main("graph", "--project", str(missing), "--root", str(root))
            self.assertEqual(1, code)
            self.assertIn("is not a project of", rows[-1][0])
            self.assertEqual([], list(temporary.iterdir()))
            with mock.patch.object(Path, "write_text", side_effect=OSError(28, "No space left on device")):
                code, rows = self.run_main("graph", "--root", str(root))
            self.assertEqual((1, "FAILED [Errno 28] No space left on device"), (code, rows[-1][0]))
            self.assertEqual([], list(temporary.iterdir()))

    @unittest.skipIf(sys.platform == "win32", "Windows mode bits say nothing about who may write a folder")
    def test_a_graph_in_a_temporary_directory_another_account_could_rename_is_refused_before_it_is_written(
        self,
    ) -> None:
        root = self.mixed_solution()
        shared = self.root / "shared"
        own = shared / "u" / "tmp"
        own.mkdir(parents=True)
        shared.chmod(0o777)
        try:
            with mock.patch.object(tempfile, "tempdir", str(own)):
                code, rows = self.run_main("graph", "--root", str(root))
        finally:
            shared.chmod(0o755)
        self.assertEqual(
            (
                1,
                f"FAILED a folder made in the temporary directory {own} could be replaced by another account: its "
                f"ancestor {shared} can be written by users other than its owner and is not sticky (mode 777); set "
                "TMPDIR to a folder of this user's own below folders no other account can write",
            ),
            (code, rows[-1][0]),
        )
        self.assertEqual([], self.lines(rows, "WROTE"))
        self.assertEqual([], list(own.iterdir()), "no graph was written there")

    def test_a_graph_file_keeps_its_permissions_and_a_new_one_is_readable_by_everyone(self) -> None:
        root = self.mixed_solution()
        target = self.root / "out" / "graph.mmd"
        with mock.patch("dependency_graph.replace_text", wraps=atomic_file.replace_text) as replace:
            self.assertEqual(0, self.run_main("graph", "--output", str(target), "--root", str(root))[0])
            target.chmod(0o640)
            kept = stat.S_IMODE(target.stat().st_mode)
            self.assertEqual(0, self.run_main("graph", "--output", str(target), "--root", str(root))[0])
        self.assertEqual([0o644, kept], [call.kwargs["mode"] for call in replace.call_args_list])
        self.assertTrue(target.read_text(encoding="utf-8").startswith("graph LR\n"))

    @unittest.skipIf(sys.platform == "win32", "a symbolic link needs a privilege on Windows")
    def test_a_link_at_the_output_is_replaced_and_what_it_leads_to_is_never_written(self) -> None:
        # The examined tree may be one somebody else wrote, and may hold a link at the output's path to any file.
        root = self.mixed_solution()
        kept = self.root / "home" / "kept.txt"
        kept.parent.mkdir()
        kept.write_bytes(b"kept\n")
        for leads_to in (kept, kept.parent):
            with self.subTest(leads_to=leads_to.name):
                target = root.parent / "graph.mmd"
                target.unlink(missing_ok=True)
                target.symlink_to(leads_to, target_is_directory=leads_to.is_dir())
                code, rows = self.run_main("graph", "--output", str(target), "--root", str(root))
                self.assertEqual((0, "WROTE", target.as_posix()), (code, *rows[-2][:2]))
                self.assertFalse(target.is_symlink())
                self.assertTrue(target.read_text(encoding="utf-8").startswith("graph LR\n"))
                self.assertEqual([kept], list(kept.parent.iterdir()))
                self.assertEqual(b"kept\n", kept.read_bytes())

    @unittest.skipIf(sys.platform == "win32", "a symbolic link needs a privilege on Windows")
    def test_an_output_that_leads_into_a_skills_directory_through_a_link_is_refused(self) -> None:
        root = self.mixed_solution()
        inside = SCRIPT.parent / "graph.mmd"
        target = self.root / "graph.mmd"
        target.symlink_to(inside)
        code, rows = self.run_main("graph", "--output", str(target), "--root", str(root))
        self.assertEqual(1, code)
        self.assertIn("inside the skills directory", rows[-1][0])
        self.assertTrue(target.is_symlink())
        self.assertFalse(inside.exists())

    def test_a_read_only_graph_file_is_refused_and_left_as_it_was(self) -> None:
        root = self.mixed_solution()
        target = self.root / "out" / "graph.mmd"
        target.parent.mkdir()
        target.write_bytes(b"graph LR\n  kept\n")
        target.chmod(stat.S_IREAD)
        self.addCleanup(target.chmod, stat.S_IREAD | stat.S_IWRITE)
        code, rows = self.run_main("graph", "--output", str(target), "--root", str(root))
        self.assertEqual(
            (1, f"FAILED [Errno 13] the file is read-only; make it writable to replace it: {str(target)!r}"),
            (code, rows[-1][0]),
        )
        self.assertEqual(b"graph LR\n  kept\n", target.read_bytes())
        self.assertFalse(target.stat().st_mode & stat.S_IWUSR)
        self.assertEqual(["graph.mmd"], [path.name for path in target.parent.iterdir()])

    def test_a_graph_write_that_fails_part_way_leaves_the_output_file_as_it_was(self) -> None:
        root = self.mixed_solution()
        target = self.root / "out" / "graph.mmd"
        target.parent.mkdir()
        target.write_bytes(b"graph LR\n  kept\n")
        write = os.write

        def part_way(descriptor: int, data: bytes | memoryview) -> int:
            write(descriptor, bytes(data[:5]))
            raise OSError(28, "No space left on device")

        with mock.patch.object(os, "write", side_effect=part_way):
            code, rows = self.run_main("graph", "--output", str(target), "--root", str(root))
        self.assertEqual((1, "FAILED [Errno 28] No space left on device"), (code, rows[-1][0]))
        self.assertEqual(b"graph LR\n  kept\n", target.read_bytes())
        self.assertEqual(["graph.mmd"], [path.name for path in target.parent.iterdir()])

    def test_more_chains_than_the_limit_are_truncated(self) -> None:
        root = self.mixed_solution()
        original = dependency_graph.PATH_LIMIT
        dependency_graph.PATH_LIMIT = 1
        self.addCleanup(setattr, dependency_graph, "PATH_LIMIT", original)
        _, rows = self.run_main("why", "Lantern.Json", "--root", str(root))
        self.assertEqual(
            [["src/Harbor.Web/Harbor.Web.csproj", "-", "Lantern.Json", "1"]],
            [row for row in self.lines(rows, "TRUNCATED") if "Web" in row[0]],
        )
        self.assertEqual(1, len([row for row in self.lines(rows, "PATH") if "Web" in row[0]]))

    def test_with_the_sdk_answering_every_chain_within_the_limit_is_printed(self) -> None:
        # The SDK's chain is printed first, so the walk's assembly chain past the limit is the one cut.
        root = self.mixed_solution()
        reference = '<Reference Include="Lantern.Json"><HintPath>lib\\Lantern.Json.dll</HintPath></Reference>'
        core_file = self.write(
            "src/Harbor.Core/Harbor.Core.csproj", CORE_PROJECT.replace("</ItemGroup>", f"{reference}</ItemGroup>")
        )
        self.unplace_assets(core_file)
        original = dependency_graph.PATH_LIMIT
        dependency_graph.PATH_LIMIT = 1
        self.addCleanup(setattr, dependency_graph, "PATH_LIMIT", original)
        _, rows = self.run_main("why", "Lantern.Json", "--root", str(root), "--ask-sdk", services=self.with_dotnet)
        core = "src/Harbor.Core/Harbor.Core.csproj"
        self.assertEqual(
            [[core, "net8.0", "Lantern.Json", "sdk", "Quill.Http (v1.2.0) > Lantern.Json (v12.0.3)"]],
            [row for row in self.lines(rows, "PATH") if row[0] == core],
        )
        # The cut chain is the walk's, which knows no restore of the project.
        self.assertEqual(
            [[core, "-", "Lantern.Json", "1"]], [row for row in self.lines(rows, "TRUNCATED") if row[0] == core]
        )
        dependency_graph.PATH_LIMIT = 2
        _, rows = self.run_main("why", "Lantern.Json", "--root", str(root), "--ask-sdk", services=self.with_dotnet)
        self.assertEqual(
            [
                [core, "net8.0", "Lantern.Json", "sdk", "Quill.Http (v1.2.0) > Lantern.Json (v12.0.3)"],
                [core, "-", "Lantern.Json", "graph", "Lantern.Json (assembly)"],
            ],
            [row for row in self.lines(rows, "PATH") if row[0] == core],
        )
        self.assertEqual([], [row for row in self.lines(rows, "TRUNCATED") if row[0] == core])


LADDER_DEPTH = 14  # every rung doubles the paths: 2 ** 14 chains through the ladder, far past PATH_LIMIT


def ladder_assets(depth: int) -> dict[str, Any]:
    """A restore whose direct package Ladder.Top depends on both packages of the first rung, each package of a rung on
    both of the next, and each of the last on Ladder.Floor: a diamond per rung, as the netstandard1.x System.*
    packages are, and 2 ** depth chains from Ladder.Top to Ladder.Floor. Beside.Pkg is a second direct package
    outside the ladder."""
    rungs = [[f"Rung{rung}.A", f"Rung{rung}.B"] for rung in range(depth)]
    packages: dict[str, Any] = {
        "Ladder.Top/1.0.0": {"type": "package", "dependencies": dict.fromkeys(rungs[0], "1.0.0")},
        "Ladder.Floor/1.0.0": {"type": "package"},
        "Beside.Pkg/1.0.0": {"type": "package"},
    }
    for rung, names in enumerate(rungs):
        below = rungs[rung + 1] if rung + 1 < depth else ["Ladder.Floor"]
        for name in names:
            packages[f"{name}/1.0.0"] = {"type": "package", "dependencies": dict.fromkeys(below, "1.0.0")}
    direct = {name: {"target": "Package", "version": "[1.0.0, )"} for name in ("Ladder.Top", "Beside.Pkg")}
    return {
        "version": 3,
        "targets": {"net8.0": packages},
        "project": {"frameworks": {"net8.0": {"dependencies": direct}}},
    }


def ladder_project(references: Iterable[str], package: str | None = None) -> str:
    """A project referencing each named project beside it, and the package when one is given."""
    items = "".join(f'<ProjectReference Include="../{name}/{name}.csproj" />' for name in references)
    if package:
        items += f'<PackageReference Include="{package}" Version="1.0.0" />'
    return (
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>'
        f"<ItemGroup>{items}</ItemGroup></Project>\n"
    )


class PathWalkBoundTests(Fixture):
    """The why walk keeps the nodes each path has passed, since the chains are the answer, so a graph of diamonds has
    exponentially many paths through it. The walk stops once the answer is truncated and enters no package or
    project from which no chain ends at the name, so on a ladder of diamonds its work follows the chains it prints,
    not every path through the ladder; the forms it cannot bound are stated in `PathFinder`'s docstring. Each test
    counts the walk's steps, never the time it takes."""

    def walk_steps(self, *arguments: str) -> tuple[int, list[list[str]]]:
        """Run the script and count every package and project the why walk enters. It keeps as `sets_read` how many
        sets of what can reach the name were read, and as `references_read` how many times a project's references
        were read, so a set read again, or a project read again on another path, shows in the count."""
        finder = dependency_graph.PathFinder
        with (
            mock.patch.object(finder, "from_package", autospec=True, side_effect=finder.from_package) as packages,
            mock.patch.object(finder, "from_project", autospec=True, side_effect=finder.from_project) as projects,
            mock.patch.object(dependency_graph, "reaching_keys", wraps=dependency_graph.reaching_keys) as sets,
            mock.patch.object(dependency_graph, "references_of", wraps=dependency_graph.references_of) as listed,
        ):
            _, rows = self.run_main(*arguments)
        self.sets_read, self.references_read = sets.call_count, listed.call_count
        return packages.call_count + projects.call_count, rows

    def test_a_package_ladder_of_diamonds_is_walked_only_as_far_as_the_chains_it_prints(self) -> None:
        self.write("App/App.csproj", ladder_project([], "Ladder.Top"))
        self.write("App/obj/project.assets.json", json.dumps(ladder_assets(LADDER_DEPTH)))
        self.write("App.sln", solution("App\\App.csproj"))
        steps, rows = self.walk_steps("why", "Ladder.Floor", "--root", str(self.root))
        chains = self.lines(rows, "PATH")
        self.assertEqual(200, len(chains))
        self.assertEqual(
            [
                "Ladder.Top (v1.0.0)",
                *(f"Rung{rung}.A (v1.0.0)" for rung in range(LADDER_DEPTH)),
                "Ladder.Floor (v1.0.0)",
            ],
            chains[0][4].split(" > "),
        )
        self.assertEqual([["App/App.csproj", "net8.0", "Ladder.Floor", "200"]], self.lines(rows, "TRUNCATED"))
        # The walk stopping once a chain past the limit truncates the answer takes 626 steps; one going on through
        # every chain takes 3 * 2 ** LADDER_DEPTH + 1, which is 49,153.
        self.assertLess(steps, 800)
        self.assertEqual(2, self.sets_read)  # the target's packages and the projects, each read once
        # A package beside the ladder is answered without entering the ladder's rungs.
        steps, rows = self.walk_steps("why", "Beside.Pkg", "--root", str(self.root))
        self.assertEqual(
            [["App/App.csproj", "net8.0", "Beside.Pkg", "graph", "Beside.Pkg (v1.0.0)"]], self.lines(rows, "PATH")
        )
        self.assertEqual([], self.lines(rows, "TRUNCATED"))
        self.assertLess(steps, 10)
        self.assertEqual(2, self.sets_read)  # the target's packages and the projects, each read once

    def test_a_project_ladder_of_diamonds_is_walked_only_as_far_as_the_chains_it_prints(self) -> None:
        rungs = [[f"Rung{rung}A", f"Rung{rung}B"] for rung in range(LADDER_DEPTH)]
        self.write("App/App.csproj", ladder_project(rungs[0], "Beside.Pkg"))
        for rung, names in enumerate(rungs):
            below = rungs[rung + 1] if rung + 1 < LADDER_DEPTH else ["Floor"]
            for name in names:
                self.write(f"{name}/{name}.csproj", ladder_project(below))
        self.write("Floor/Floor.csproj", ladder_project([]))
        projects = ["App", "Floor", *(name for names in rungs for name in names)]
        self.write("App.sln", solution(*(f"{name}\\{name}.csproj" for name in projects)))
        app = ["--project", str(self.root / "App" / "App.csproj"), "--root", str(self.root)]
        steps, rows = self.walk_steps("why", "Floor", *app)
        chains = self.lines(rows, "PATH")
        self.assertEqual(200, len(chains))
        self.assertEqual(
            [*(f"Rung{rung}A (project)" for rung in range(LADDER_DEPTH)), "Floor (project)"], chains[0][4].split(" > ")
        )
        self.assertEqual([["App/App.csproj", "-", "Floor", "200"]], self.lines(rows, "TRUNCATED"))
        self.assertLess(steps, 800)
        self.assertLess(self.references_read, 500)
        # A package only App holds is answered without entering the ladder's rungs.
        steps, rows = self.walk_steps("why", "Beside.Pkg", *app)
        self.assertEqual(
            [["App/App.csproj", "-", "Beside.Pkg", "graph", "Beside.Pkg (v1.0.0)"]], self.lines(rows, "PATH")
        )
        self.assertLess(steps, 10)
        # Each of the 30 projects has its references read once to learn what can reach the name, and App once more
        # as the walk enters it.
        self.assertEqual(31, self.references_read)


API_PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFrameworks>net8.0;net9.0</TargetFrameworks></PropertyGroup>
  <ItemGroup>
    <PackageReference Include="Lantern.Bundle" Version="1.0.0" />
    <Reference Include="Beacon.Legacy"><HintPath>lib\\Beacon.Legacy.dll</HintPath></Reference>
  </ItemGroup>
</Project>
"""
# A package that ships an assembly named unlike itself, and a framework that reaches a package the other does not.
API_ASSETS = {
    "version": 3,
    "targets": {
        "net8.0": {
            "Lantern.Bundle/1.0.0": {
                "type": "package",
                "dependencies": {"Lantern.Json": "12.0.3"},
                "compile": {"lib/net8.0/Beacon.Shared.dll": {}},
            },
            "Lantern.Json/12.0.3": {"type": "package", "compile": {"lib/net8.0/Lantern.Json.dll": {}}},
        },
        "net9.0": {
            "Lantern.Bundle/1.0.0": {
                "type": "package",
                "dependencies": {"Lantern.Json": "13.0.1", "Only.Second": "2.0.0"},
                "compile": {"lib/net9.0/Beacon.Shared.dll": {}},
            },
            "Lantern.Json/13.0.1": {"type": "package", "compile": {"lib/net9.0/Lantern.Json.dll": {}}},
            "Only.Second/2.0.0": {"type": "package", "compile": {"lib/net9.0/Only.Second.dll": {}}},
        },
    },
    "project": {
        "frameworks": {
            framework: {"dependencies": {"Lantern.Bundle": {"target": "Package", "version": "[1.0.0, )"}}}
            for framework in ("net8.0", "net9.0")
        }
    },
}
BUNDLE_SDK_TEXT = (
    "Project 'Harbor.Api' has the following dependency graph(s) for 'Lantern.Bundle':\r\n"
    "\r\n"
    "  [net8.0]\r\n"
    "  └── Lantern.Bundle (v1.0.0)\r\n"
    "\r\n"
    "  [net9.0]\r\n"
    "  └── Lantern.Bundle (v1.0.0)\r\n"
    "\r\n"
)
# A conditional reference that only one framework of the restore holds; the other framework restored no package.
TUPLE_PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFrameworks>net8.0;net472</TargetFrameworks></PropertyGroup>
  <ItemGroup>
    <PackageReference Include="Lantern.Tuple" Version="4.5.0" Condition="'$(TargetFramework)'=='net472'" />
  </ItemGroup>
</Project>
"""
TUPLE_ASSETS = {
    "version": 3,
    "targets": {
        "net8.0": {},
        "net472": {"Lantern.Tuple/4.5.0": {"type": "package", "compile": {"lib/net47/Lantern.Tuple.dll": {}}}},
    },
    "project": {
        "frameworks": {
            "net8.0": {},
            "net472": {"dependencies": {"Lantern.Tuple": {"target": "Package", "version": "[4.5.0, )"}}},
        }
    },
}
# A restored project that reaches a packages.config project and an SDK-style project through ProjectReference.
APP_PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFramework>net472</TargetFramework></PropertyGroup>
  <ItemGroup>
    <ProjectReference Include="..\\Harbor.Legacy\\Harbor.Legacy.csproj" />
    <ProjectReference Include="..\\Harbor.Shared\\Harbor.Shared.csproj" />
  </ItemGroup>
</Project>
"""
APP_ASSETS = {
    "version": 3,
    "targets": {
        "net472": {
            "Lantern.Json/12.0.3": {"type": "package", "compile": {"lib/net45/Lantern.Json.dll": {}}},
            "Harbor.Legacy/1.0.0": {"type": "project"},
            "Harbor.Shared/1.0.0": {"type": "project", "dependencies": {"Lantern.Json": "12.0.3"}},
        }
    },
    "project": {"frameworks": {"net472": {}}},
}
LEGACY_PROJECT = """<?xml version="1.0" encoding="utf-8"?>
<Project ToolsVersion="15.0" xmlns="http://schemas.microsoft.com/developer/msbuild/2003">
  <PropertyGroup><TargetFrameworkVersion>v4.7.2</TargetFrameworkVersion></PropertyGroup>
</Project>
"""
SHARED_PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFramework>net472</TargetFramework></PropertyGroup>
  <ItemGroup><PackageReference Include="Lantern.Json" Version="12.0.3" /></ItemGroup>
</Project>
"""
# The SDK prints a project reference by its name alone.
APP_SDK_TEXT = (
    "Project 'Harbor.App' has the following dependency graph(s) for 'Lantern.Json':\r\n\r\n  [net472]\r\n"
    "  └── Harbor.Shared\r\n      └── Lantern.Json (v12.0.3)\r\n\r\n"
)
# A host that pins a package above the version the project it references asks for, each restored on its own.
HOST_PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>
  <ItemGroup>
    <ProjectReference Include="..\\Harbor.Data\\Harbor.Data.csproj" />
    <PackageReference Include="Lantern.Json" Version="13.0.1" />
  </ItemGroup>
</Project>
"""
HOST_ASSETS = {
    "version": 3,
    "targets": {
        "net8.0": {
            "Lantern.Json/13.0.1": {"type": "package"},
            "Harbor.Data/1.0.0": {"type": "project", "dependencies": {"Lantern.Json": "12.0.3"}},
        }
    },
    "project": {
        "frameworks": {"net8.0": {"dependencies": {"Lantern.Json": {"target": "Package", "version": "[13.0.1, )"}}}}
    },
}
DATA_PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>
  <ItemGroup><PackageReference Include="Lantern.Json" Version="12.0.3" /></ItemGroup>
</Project>
"""
DATA_ASSETS = {
    "version": 3,
    "targets": {"net8.0": {"Lantern.Json/12.0.3": {"type": "package"}}},
    "project": {
        "frameworks": {"net8.0": {"dependencies": {"Lantern.Json": {"target": "Package", "version": "[12.0.3, )"}}}}
    },
}
HOST_SDK_TEXT = (
    "Project 'Harbor.Host' has the following dependency graph(s) for 'Lantern.Json':\r\n\r\n  [net8.0]\r\n"
    "  ├── Harbor.Data\r\n  │   └── Lantern.Json (v13.0.1)\r\n  └── Lantern.Json (v13.0.1)\r\n\r\n"
)


class TableSdk:
    """A `dotnet nuget why` that answers from a table keyed by the project path and the package, case-folded, and
    says every other package is not a dependency."""

    def __init__(self, answers: dict[tuple[str, str], str]) -> None:
        self.answers = answers
        self.commands: list[list[str]] = []

    def __call__(self, arguments: Sequence[str], timeout: float, folder: Path) -> Completed:
        self.commands.append(list(arguments))
        project, package = Path(arguments[-2]), arguments[-1]
        text = self.answers.get((same_path(project), package.casefold()))
        return Completed(0, text or f"Project '{project.stem}' does not have a dependency on '{package}'.\r\n")


class FrameworkAndAssemblyTests(Fixture):
    def api_solution(self) -> Path:
        project = self.write("src/Harbor.Api/Harbor.Api.csproj", API_PROJECT)
        self.write("src/Harbor.Api/obj/project.assets.json", json.dumps(API_ASSETS))
        self.write("Harbor.sln", solution("src\\Harbor.Api\\Harbor.Api.csproj"))
        return project

    def sdk_services(self, answers: dict[tuple[str, str], str]) -> tuple[TableSdk, Services]:
        sdk = TableSdk(answers)
        return sdk, Services(run=sdk, which=self.with_dotnet.which)

    def test_an_assembly_named_unlike_its_package_or_named_by_a_reference_is_found_with_or_without_dotnet(
        self,
    ) -> None:
        project = self.api_solution()
        sdk, with_sdk = self.sdk_services({})
        expected = [
            [
                "src/Harbor.Api/Harbor.Api.csproj",
                "net8.0;net9.0",
                "Beacon.Shared",
                "graph",
                "Lantern.Bundle (v1.0.0) > Beacon.Shared (assembly)",
            ],
            ["src/Harbor.Api/Harbor.Api.csproj", "net8.0;net9.0", "Beacon.Legacy", "graph", "Beacon.Legacy (assembly)"],
        ]
        for services in (self.without_dotnet, with_sdk):
            with self.subTest(dotnet=services is with_sdk):
                code, rows = self.run_main(
                    "why", "Beacon.Shared", "Beacon.Legacy", "--root", str(self.root), "--ask-sdk", services=services
                )
                self.assertEqual(0, code)
                self.assertEqual(expected, self.lines(rows, "PATH"))
                self.assertEqual([["2", "2", "0"]], self.lines(rows, "SUMMARY"))
        # The walk read the restore where it looks, so the SDK was not asked.
        self.assertEqual([], sdk.commands)
        # Under the flag where the walk cannot place the restore, the SDK was asked for both names and found no package
        # by either, so the walk answered them from the project file, which names the assembly reference alone.
        self.unplace_assets(project)
        _, rows = self.run_main(
            "why", "Beacon.Shared", "Beacon.Legacy", "--root", str(self.root), "--ask-sdk", services=with_sdk
        )
        self.assertEqual(
            [[str(project), "Beacon.Shared"], [str(project), "Beacon.Legacy"]], [c[3:] for c in sdk.commands]
        )
        self.assertEqual(
            [["src/Harbor.Api/Harbor.Api.csproj", "-", "Beacon.Legacy", "graph", "Beacon.Legacy (assembly)"]],
            self.lines(rows, "PATH"),
        )
        self.api_solution()
        _, rows = self.run_main("where", "beacon.shared", "--root", str(self.root))
        self.assertEqual(
            [
                [
                    "src/Harbor.Api/Harbor.Api.csproj",
                    "net8.0;net9.0",
                    "Beacon.Shared",
                    "package",
                    "1.0.0",
                    "Lantern.Bundle (v1.0.0)",
                ]
            ],
            self.lines(rows, "WHERE"),
        )

    def test_dotnet_changes_only_the_source_of_a_package_chain(self) -> None:
        # Restored where the walk looks, the project is answered by the walk alone; where the walk cannot place its
        # restore, the SDK answers under the flag, printing the route the walk finds from the project file once, as
        # `sdk`, with the frameworks the SDK names.
        project = self.api_solution()
        sdk, with_sdk = self.sdk_services({(same_path(project), "lantern.bundle"): BUNDLE_SDK_TEXT})
        answers: dict[str, list[list[str]]] = {}
        for source, services in (("graph", with_sdk), ("plain", self.without_dotnet)):
            _, rows = self.run_main("why", "Lantern.Bundle", "--root", str(self.root), "--ask-sdk", services=services)
            answers[source] = self.lines(rows, "PATH")
        self.unplace_assets(project)
        _, rows = self.run_main("why", "Lantern.Bundle", "--root", str(self.root), "--ask-sdk", services=with_sdk)
        answers["sdk"] = self.lines(rows, "PATH")
        self.assertEqual(
            [["src/Harbor.Api/Harbor.Api.csproj", "net8.0;net9.0", "Lantern.Bundle", "sdk", "Lantern.Bundle (v1.0.0)"]],
            answers["sdk"],
        )
        self.assertEqual([[*row[:3], "graph", row[4]] for row in answers["sdk"]], answers["graph"])
        self.assertEqual(answers["graph"], answers["plain"])
        self.assertEqual(1, len(sdk.commands))

    def test_a_framework_whose_restore_holds_no_package_is_labelled_with_none(self) -> None:
        self.write("src/Harbor.Tuple/Harbor.Tuple.csproj", TUPLE_PROJECT)
        self.write("src/Harbor.Tuple/obj/project.assets.json", json.dumps(TUPLE_ASSETS))
        self.write("Harbor.sln", solution("src\\Harbor.Tuple\\Harbor.Tuple.csproj"))
        label = "src/Harbor.Tuple/Harbor.Tuple.csproj"
        why = [[label, "net472", "Lantern.Tuple", "graph", "Lantern.Tuple (v4.5.0)"]]
        where = [[label, "net472", "Lantern.Tuple", "package", "4.5.0", "Lantern.Tuple (v4.5.0)"]]
        _, rows = self.run_main("why", "Lantern.Tuple", "--root", str(self.root))
        self.assertEqual(why, self.lines(rows, "PATH"))
        _, rows = self.run_main("where", "Lantern.Tuple", "--root", str(self.root))
        self.assertEqual(where, self.lines(rows, "WHERE"))
        # A restore that records no project section leaves each framework the references whose conditions hold for
        # it; one whose condition the reader cannot evaluate is reported for each framework, never guessed.
        debug = "'$(Configuration)'=='Debug'"
        self.write(
            "src/Harbor.Tuple/Harbor.Tuple.csproj",
            TUPLE_PROJECT.replace(
                "</ItemGroup>",
                f'  <PackageReference Include="Beacon.Debug" Version="1.0.0" Condition="{debug}" />\n  </ItemGroup>',
            ),
        )
        self.write("src/Harbor.Tuple/obj/project.assets.json", json.dumps({**TUPLE_ASSETS, "project": {}}))
        code, rows = self.run_main("why", "Lantern.Tuple", "--root", str(self.root))
        self.assertEqual(why, self.lines(rows, "PATH"))
        self.assertEqual(
            [
                [
                    label,
                    f"the condition {debug} on PackageReference Beacon.Debug cannot be evaluated for {framework}, "
                    "so it is left out",
                ]
                for framework in ("net8.0", "net472")
            ],
            self.lines(rows, "UNREADABLE"),
        )
        self.assertEqual(1, code)

    def test_a_package_chain_the_sdk_cannot_see_is_kept_beside_its_answer(self) -> None:
        app = self.write("src/Harbor.App/Harbor.App.csproj", APP_PROJECT)
        self.write("src/Harbor.App/obj/project.assets.json", json.dumps(APP_ASSETS))
        self.write("src/Harbor.Legacy/Harbor.Legacy.csproj", LEGACY_PROJECT)
        self.write(
            "src/Harbor.Legacy/packages.config",
            '<packages><package id="Legacy.Pkg" version="1.0.0" targetFramework="net472" /></packages>',
        )
        self.write(
            "packages/Legacy.Pkg.1.0.0/Legacy.Pkg.nuspec",
            "<package><metadata><id>Legacy.Pkg</id><version>1.0.0</version></metadata></package>",
        )
        self.write("src/Harbor.Shared/Harbor.Shared.csproj", SHARED_PROJECT)
        self.write("Harbor.sln", solution("src\\Harbor.App\\Harbor.App.csproj"))
        legacy = ["src/Harbor.Legacy/Harbor.Legacy.csproj", "-", "Legacy.Pkg", "graph", "Legacy.Pkg (v1.0.0)"]
        shared = ["src/Harbor.Shared/Harbor.Shared.csproj", "-", "Lantern.Json", "graph", "Lantern.Json (v12.0.3)"]
        through_shared = "Harbor.Shared (project) > Lantern.Json (v12.0.3)"
        through_legacy = "Harbor.Legacy (project) > Legacy.Pkg (v1.0.0)"
        # Restored where the walk looks, the walk answers alone, under the restore's framework.
        for name, lines in (
            (
                "Legacy.Pkg",
                [["src/Harbor.App/Harbor.App.csproj", "net472", "Legacy.Pkg", "graph", through_legacy], legacy],
            ),
            (
                "Lantern.Json",
                [["src/Harbor.App/Harbor.App.csproj", "net472", "Lantern.Json", "graph", through_shared], shared],
            ),
        ):
            with self.subTest(name=name, sdk=False):
                _, rows = self.run_main("why", name, "--root", str(self.root))
                self.assertEqual((lines, [["2", "1", "0"]]), (self.lines(rows, "PATH"), self.lines(rows, "SUMMARY")))
        # Where the walk cannot place the assets, the SDK answers under the flag. packages.config dependencies do not
        # flow into a PackageReference restore, so it finds no Legacy.Pkg, which the walk finds from the project file;
        # it finds Lantern.Json through Harbor.Shared, the route the walk finds too, printed once.
        self.unplace_assets(app)
        sdk, with_sdk = self.sdk_services({(same_path(app), "lantern.json"): APP_SDK_TEXT})
        for name, lines in (
            ("Legacy.Pkg", [["src/Harbor.App/Harbor.App.csproj", "-", "Legacy.Pkg", "graph", through_legacy], legacy]),
            (
                "Lantern.Json",
                [["src/Harbor.App/Harbor.App.csproj", "net472", "Lantern.Json", "sdk", through_shared], shared],
            ),
        ):
            with self.subTest(name=name, sdk=True):
                _, rows = self.run_main("why", name, "--root", str(self.root), "--ask-sdk", services=with_sdk)
                self.assertEqual((lines, [["2", "1", "0"]]), (self.lines(rows, "PATH"), self.lines(rows, "SUMMARY")))
        self.assertEqual({str(app)}, {command[3] for command in sdk.commands})

    def test_every_framework_of_a_restore_answers_and_labels_its_lines(self) -> None:
        self.api_solution()
        _, rows = self.run_main("why", "Only.Second", "Lantern.Json", "--root", str(self.root))
        self.assertEqual(
            [
                [
                    "src/Harbor.Api/Harbor.Api.csproj",
                    "net9.0",
                    "Only.Second",
                    "graph",
                    "Lantern.Bundle (v1.0.0) > Only.Second (v2.0.0)",
                ],
                [
                    "src/Harbor.Api/Harbor.Api.csproj",
                    "net8.0",
                    "Lantern.Json",
                    "graph",
                    "Lantern.Bundle (v1.0.0) > Lantern.Json (v12.0.3)",
                ],
                [
                    "src/Harbor.Api/Harbor.Api.csproj",
                    "net9.0",
                    "Lantern.Json",
                    "graph",
                    "Lantern.Bundle (v1.0.0) > Lantern.Json (v13.0.1)",
                ],
            ],
            self.lines(rows, "PATH"),
        )
        _, rows = self.run_main("where", "Only.Second", "--root", str(self.root))
        self.assertEqual(
            [
                [
                    "src/Harbor.Api/Harbor.Api.csproj",
                    "net9.0",
                    "Only.Second",
                    "package",
                    "2.0.0",
                    "Lantern.Bundle (v1.0.0)",
                ]
            ],
            self.lines(rows, "WHERE"),
        )
        project = str(self.root / "src" / "Harbor.Api" / "Harbor.Api.csproj")
        _, rows = self.run_main("why", "--all", "--project", project, "--root", str(self.root))
        reaches = self.lines(rows, "REACHES")
        self.assertIn(
            [
                "src/Harbor.Api/Harbor.Api.csproj",
                "net9.0",
                "Only.Second",
                "2.0.0",
                "package",
                "Lantern.Bundle (v1.0.0)",
            ],
            reaches,
        )
        self.assertIn(
            [
                "src/Harbor.Api/Harbor.Api.csproj",
                "net8.0;net9.0",
                "Lantern.Bundle",
                "1.0.0",
                "package",
                "Lantern.Bundle (v1.0.0)",
            ],
            reaches,
        )

    def test_two_frameworks_of_one_project_at_different_versions_are_not_a_conflict(self) -> None:
        self.api_solution()
        code, rows = self.run_main("conflicts", "--root", str(self.root))
        self.assertEqual((0, [], [["0", "0"]]), (code, self.lines(rows, "CONFLICT"), self.lines(rows, "SUMMARY")))
        # Another project that wants a third version is at odds with each framework.
        self.write(
            "src/Harbor.Cli/Harbor.Cli.csproj",
            '<Project Sdk="Microsoft.NET.Sdk"><ItemGroup>'
            '<PackageReference Include="Lantern.Json" Version="11.0.0" /></ItemGroup></Project>',
        )
        self.write("Harbor.sln", solution("src\\Harbor.Api\\Harbor.Api.csproj", "src\\Harbor.Cli\\Harbor.Cli.csproj"))
        code, rows = self.run_main("conflicts", "--root", str(self.root))
        self.assertEqual(
            [
                [
                    "Lantern.Json",
                    "package",
                    "11.0.0",
                    "src/Harbor.Cli/Harbor.Cli.csproj",
                    "-",
                    "Lantern.Json (v11.0.0)",
                ],
                [
                    "Lantern.Json",
                    "package",
                    "12.0.3",
                    "src/Harbor.Api/Harbor.Api.csproj",
                    "net8.0",
                    "Lantern.Bundle (v1.0.0)",
                ],
                [
                    "Lantern.Json",
                    "package",
                    "13.0.1",
                    "src/Harbor.Api/Harbor.Api.csproj",
                    "net9.0",
                    "Lantern.Bundle (v1.0.0)",
                ],
            ],
            self.lines(rows, "CONFLICT"),
        )
        self.assertEqual(1, code)

    def test_a_project_naming_one_platform_with_and_without_a_version_answers_each_framework_apart(self) -> None:
        # What the project declares, and what its restore and the SDK write for each, in order.
        cases = [
            (("net8.0-windows", "net8.0-windows10.0.19041.0"), ("net8.0-windows7.0", "net8.0-windows10.0.19041")),
            (("net8.0-android", "net8.0-android34.0"), ("net8.0-android35.0", "net8.0-android34.0")),
        ]
        label = "src/Harbor.Desk/Harbor.Desk.csproj"
        for declared, written in cases:
            with self.subTest(declared=declared):
                project = self.write(
                    "src/Harbor.Desk/Harbor.Desk.csproj",
                    f'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFrameworks>{";".join(declared)}'
                    "</TargetFrameworks></PropertyGroup></Project>",
                )
                packages = (("Lantern.Wpf", "12.0.3"), ("Lantern.WinRT", "13.0.1"))
                targets = {
                    name: {
                        f"{package}/1.0.0": {"type": "package", "dependencies": {"Lantern.Json": json_version}},
                        f"Lantern.Json/{json_version}": {"type": "package"},
                    }
                    for name, (package, json_version) in zip(written, packages, strict=True)
                }
                sections = {
                    name: {"dependencies": {package: {"target": "Package", "version": "[1.0.0, )"}}}
                    for name, (package, _) in zip(declared, packages, strict=True)
                }
                assets = {"version": 3, "targets": targets, "project": {"frameworks": sections}}
                self.write("src/Harbor.Desk/obj/project.assets.json", json.dumps(assets))
                self.write("Harbor.sln", solution("src\\Harbor.Desk\\Harbor.Desk.csproj"))
                why = [
                    [label, declared[0], "Lantern.Wpf", "graph", "Lantern.Wpf (v1.0.0)"],
                    [label, declared[1], "Lantern.WinRT", "graph", "Lantern.WinRT (v1.0.0)"],
                ]
                code, rows = self.run_main("why", "Lantern.Wpf", "Lantern.WinRT", "--root", str(self.root))
                self.assertEqual((0, why), (code, self.lines(rows, "PATH")))
                # Each framework resolves the shared package at its own version, which is no conflict.
                code, rows = self.run_main("conflicts", "--root", str(self.root))
                self.assertEqual(
                    (0, [], [["0", "0"]]), (code, self.lines(rows, "CONFLICT"), self.lines(rows, "SUMMARY"))
                )
                # The SDK names the second framework as the restore writes it, and answers the project's name for it,
                # where the walk cannot place the project's assets.
                sdk_text = (
                    "Project 'Harbor.Desk' has the following dependency graph(s) for 'Lantern.WinRT':\r\n\r\n"
                    f"  [{written[1]}]\r\n  └── Lantern.WinRT (v1.0.0)\r\n\r\n"
                )
                self.unplace_assets(project)
                _, with_sdk = self.sdk_services({(same_path(project), "lantern.winrt"): sdk_text})
                _, rows = self.run_main(
                    "why", "Lantern.WinRT", "--root", str(self.root), "--ask-sdk", services=with_sdk
                )
                self.assertEqual(
                    [[label, declared[1], "Lantern.WinRT", "sdk", "Lantern.WinRT (v1.0.0)"]], self.lines(rows, "PATH")
                )

    def test_two_restored_projects_with_one_file_name_keep_their_own_sdk_answers(self) -> None:
        shop = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>
  <ItemGroup><PackageReference Include="{package}" Version="1.0.0" /></ItemGroup>
</Project>
"""
        projects = []
        for folder, package in (("src/Api", "Lantern.Bundle"), ("tools/Api", "Quill.Http")):
            projects.append(self.write(f"{folder}/Shop.csproj", shop.format(package=package)))
            # Each restore lies where the walk cannot place it, so each is answered by the SDK under the flag.
            self.unplace_assets(projects[-1])
            assets = {
                "version": 3,
                "targets": {
                    "net8.0": {
                        f"{package}/1.0.0": {"type": "package", "dependencies": {"Lantern.Json": "12.0.3"}},
                        "Lantern.Json/12.0.3": {"type": "package"},
                    }
                },
                "project": {
                    "frameworks": {"net8.0": {"dependencies": {package: {"target": "Package", "version": "[1.0.0, )"}}}}
                },
            }
            self.write(f"{folder}/obj/project.assets.json", json.dumps(assets))
        self.write("Shop.sln", solution("src\\Api\\Shop.csproj", "tools\\Api\\Shop.csproj"))
        chain = (
            "Project 'Shop' has the following dependency graph(s) for 'Lantern.Json':\r\n\r\n  [net8.0]\r\n"
            "  └── {first} (v1.0.0)\r\n      └── Lantern.Json (v12.0.3)\r\n\r\n"
        )
        _, services = self.sdk_services(
            {
                (same_path(projects[0]), "lantern.json"): chain.format(first="Lantern.Bundle"),
                (same_path(projects[1]), "lantern.json"): chain.format(first="Quill.Http"),
            }
        )
        _, rows = self.run_main("why", "Lantern.Json", "--root", str(self.root), "--ask-sdk", services=services)
        self.assertEqual(
            [
                [
                    "src/Api/Shop.csproj",
                    "net8.0",
                    "Lantern.Json",
                    "sdk",
                    "Lantern.Bundle (v1.0.0) > Lantern.Json (v12.0.3)",
                ],
                [
                    "tools/Api/Shop.csproj",
                    "net8.0",
                    "Lantern.Json",
                    "sdk",
                    "Quill.Http (v1.0.0) > Lantern.Json (v12.0.3)",
                ],
            ],
            self.lines(rows, "PATH"),
        )

    def host_and_data_solution(self) -> tuple[Path, Path]:
        host = self.write("src/Harbor.Host/Harbor.Host.csproj", HOST_PROJECT)
        self.write("src/Harbor.Host/obj/project.assets.json", json.dumps(HOST_ASSETS))
        data = self.write("src/Harbor.Data/Harbor.Data.csproj", DATA_PROJECT)
        self.write("src/Harbor.Data/obj/project.assets.json", json.dumps(DATA_ASSETS))
        self.write(
            "Harbor.sln", solution("src\\Harbor.Host\\Harbor.Host.csproj", "src\\Harbor.Data\\Harbor.Data.csproj")
        )
        return host, data

    def test_a_package_reached_through_a_project_reference_names_the_version_the_answering_project_resolves(
        self,
    ) -> None:
        # The host pins Lantern.Json above the version its referenced project asks for. Its restore resolves the
        # package at 13.0.1 for everything the host builds with, the route through the project included, as
        # `dotnet nuget why` prints it from the same file; the project's own restore resolves 12.0.3, named after
        # `graph`.
        host, _ = self.host_and_data_solution()
        host_label, data_label = "src/Harbor.Host/Harbor.Host.csproj", "src/Harbor.Data/Harbor.Data.csproj"
        through_data = "Harbor.Data (project) > Lantern.Json (v13.0.1, graph v12.0.3)"
        code, rows = self.run_main("why", "Lantern.Json", "--root", str(self.root))
        self.assertEqual(0, code)
        self.assertEqual(
            [
                [data_label, "net8.0", "Lantern.Json", "graph", "Lantern.Json (v12.0.3)"],
                [host_label, "net8.0", "Lantern.Json", "graph", through_data],
                [host_label, "net8.0", "Lantern.Json", "graph", "Lantern.Json (v13.0.1)"],
            ],
            self.lines(rows, "PATH"),
        )
        # Where the walk cannot place the host's assets, the SDK answers it under the flag, and a route the walk finds
        # too, from the host's project file, is printed once at the SDK's version, the walk's after `graph`.
        self.unplace_assets(host)
        sdk, with_sdk = self.sdk_services({(same_path(host), "lantern.json"): HOST_SDK_TEXT})
        _, rows = self.run_main("why", "Lantern.Json", "--root", str(self.root), "--ask-sdk", services=with_sdk)
        self.assertEqual(
            [
                [data_label, "net8.0", "Lantern.Json", "graph", "Lantern.Json (v12.0.3)"],
                [host_label, "net8.0", "Lantern.Json", "sdk", through_data],
                [host_label, "net8.0", "Lantern.Json", "sdk", "Lantern.Json (v13.0.1)"],
            ],
            self.lines(rows, "PATH"),
        )
        self.assertEqual([[str(host), "Lantern.Json"]], [command[3:] for command in sdk.commands])
        self.write("src/Harbor.Host/Harbor.Host.csproj", HOST_PROJECT)
        self.write("src/Harbor.Host/obj/project.assets.json", json.dumps(HOST_ASSETS))
        # The versions the two restores resolve apart are a conflict, which `conflicts` reports: the host reaches the
        # package only at the version its restore resolves, through the project too.
        code, rows = self.run_main("conflicts", "--root", str(self.root))
        self.assertEqual(
            [
                ["Lantern.Json", "package", "12.0.3", data_label, "net8.0", "Lantern.Json (v12.0.3)"],
                ["Lantern.Json", "package", "13.0.1", host_label, "net8.0", "Lantern.Json (v13.0.1)"],
            ],
            self.lines(rows, "CONFLICT"),
        )
        self.assertEqual(1, code)

    def test_a_route_the_walk_finds_at_two_other_versions_names_both_after_graph(self) -> None:
        # Two walked chains along the SDK's route reach the package at versions apart from the SDK's and each other.
        printed = SdkPath("Harbor.Host", "net8.0", (("Harbor.Data", ""), ("Lantern.Json", "13.0.1")))
        walked: list[tuple[dependency_graph.Hop, ...]] = [
            (("project", "Harbor.Data", ""), ("package", "Lantern.Json", version))
            for version in ("12.0.3", "13.0.1", "11.0.0", "12.0.3")
        ]
        self.assertEqual(
            "Harbor.Data (project) > Lantern.Json (v13.0.1, graph v12.0.3;v11.0.0)",
            dependency_graph.merged_chain(printed, walked),
        )

    def test_a_restore_keyed_by_long_framework_names_keeps_its_recorded_direct_packages(self) -> None:
        # Older SDKs key a restore's targets by long names beside the project section's short ones.
        project = self.write("src/Harbor.Tuple/Harbor.Tuple.csproj", TUPLE_PROJECT)
        targets = {
            ".NETCoreApp,Version=v8.0": {},
            ".NETFramework,Version=v4.7.2": {"Lantern.Tuple/4.5.0": {"type": "package"}},
        }
        assets = {**TUPLE_ASSETS, "targets": targets}
        self.write("src/Harbor.Tuple/obj/project.assets.json", json.dumps(assets))
        self.write("Harbor.sln", solution("src\\Harbor.Tuple\\Harbor.Tuple.csproj"))
        label = "src/Harbor.Tuple/Harbor.Tuple.csproj"
        why = [[label, "net472", "Lantern.Tuple", "graph", "Lantern.Tuple (v4.5.0)"]]
        code, rows = self.run_main("why", "Lantern.Tuple", "--root", str(self.root))
        self.assertEqual((0, why, []), (code, self.lines(rows, "PATH"), self.lines(rows, "UNREADABLE")))
        # Without a project section, the project file's own names key the restore, so its conditions are evaluated,
        # in either form they read the property.
        starts = TUPLE_PROJECT.replace("'$(TargetFramework)'=='net472'", "$(TargetFramework.StartsWith('net4'))")
        for text in (TUPLE_PROJECT, starts):
            with self.subTest(condition=text):
                self.write("src/Harbor.Tuple/Harbor.Tuple.csproj", text)
                self.write("src/Harbor.Tuple/obj/project.assets.json", json.dumps({**assets, "project": {}}))
                code, rows = self.run_main("why", "Lantern.Tuple", "--root", str(self.root))
                self.assertEqual((0, why, []), (code, self.lines(rows, "PATH"), self.lines(rows, "UNREADABLE")))
        # An SDK that prints the long name answers the framework the project names, where the walk cannot place the
        # project's assets.
        sdk_text = (
            "Project 'Harbor.Tuple' has the following dependency graph(s) for 'Lantern.Tuple':\r\n\r\n"
            "  [.NETFramework,Version=v4.7.2]\r\n  └── Lantern.Tuple (v4.5.0)\r\n\r\n"
        )
        self.unplace_assets(project)
        _, with_sdk = self.sdk_services({(same_path(project), "lantern.tuple"): sdk_text})
        _, rows = self.run_main("why", "Lantern.Tuple", "--root", str(self.root), "--ask-sdk", services=with_sdk)
        self.assertEqual([[*why[0][:3], "sdk", why[0][4]]], self.lines(rows, "PATH"))

    def test_two_referenced_projects_with_one_assembly_name_are_each_walked(self) -> None:
        shop = '<Project Sdk="Microsoft.NET.Sdk"><ItemGroup><PackageReference Include="{0}" Version="1.0.0" />' + (
            "</ItemGroup></Project>"
        )
        self.write("src/Api/Shop.csproj", shop.format("Lantern.Bundle"))
        self.write("tools/Api/Shop.csproj", shop.format("Quill.Http"))
        host = self.write(
            "src/Host/Harbor.Host.csproj",
            '<Project Sdk="Microsoft.NET.Sdk"><ItemGroup>'
            '<ProjectReference Include="..\\Api\\Shop.csproj" />'
            '<ProjectReference Include="..\\..\\tools\\Api\\Shop.csproj" />'
            "</ItemGroup></Project>",
        )
        self.write("Harbor.sln", solution("src\\Host\\Harbor.Host.csproj"))
        _, rows = self.run_main("why", "--all", "--project", str(host), "--root", str(self.root))
        self.assertEqual(
            [("Lantern.Bundle", "1.0.0"), ("Quill.Http", "1.0.0")],
            [(row[2], row[3]) for row in self.lines(rows, "REACHES") if row[4] == "package"],
        )


LEGACY_APP_PROJECT = """<?xml version="1.0" encoding="utf-8"?>
<Project ToolsVersion="15.0" xmlns="http://schemas.microsoft.com/developer/msbuild/2003">
  <PropertyGroup><TargetFrameworkVersion>v4.7.2</TargetFrameworkVersion></PropertyGroup>
</Project>
"""
SHARP_S = "Lantern.Stra\u00dfe"
CAFE = "Lantern.Caf\u00e9"


def packages_config(*packages: tuple[str, str]) -> str:
    listed = "".join(
        f'<package id="{name}" version="{version}" targetFramework="net472" />' for name, version in packages
    )
    return f"<packages>{listed}</packages>"


def plain_nuspec(name: str, version: str, *dependencies: str) -> str:
    listed = "".join(f'<dependency id="{dependency}" version="1.0.0" />' for dependency in dependencies)
    metadata = f"<id>{name}</id><version>{version}</version><dependencies>{listed}</dependencies>"
    return f"<package><metadata>{metadata}</metadata></package>"


# A restore of Harbor.Core with a runtime-specific target, as `RuntimeIdentifiers` makes one: a package's runtime.json
# adds a package there, through which a chain reaches Lantern.Json on that runtime alone.
CORE_TARGET: dict[str, Any] = json.loads(json.dumps(CORE_ASSETS))["targets"]["net8.0"]
RUNTIME_ASSETS = {
    **CORE_ASSETS,
    "targets": {
        "net8.0": CORE_TARGET,
        "net8.0/win-x64": {
            **CORE_TARGET,
            "Quill.Http/1.2.0": {
                "type": "package",
                "dependencies": {"Lantern.Json": "12.0.3", "runtime.win-x64.Quill.Native": "1.2.0"},
            },
            "runtime.win-x64.Quill.Native/1.2.0": {"type": "package", "dependencies": {"Lantern.Json": "12.0.3"}},
        },
    },
}
# Why the walk may not have read the assets file of a project whose evaluation leaves its place unsettled.
UNSETTLED_ASSETS = (
    "the walk cannot settle $(ProjectAssetsFile), which names the restore's assets file, so it reads the one in obj/,"
    " if any, where a restore writes it unless a file moves it, which may not be the one the build uses"
)
# What `--ask-sdk` adds to a line naming a project whose assets file the walk may not have read.
ASK_SDK_ADVICE = (
    "; rerun the query through ask_sdk.py to have dotnet nuget why locate it, which lets MSBuild and the .NET host read"
    " and run whatever the project and the machine's SDK configuration lead them to, beyond the examined tree"
)
# What a line adds for a project the SDK would not be asked about: under a query other than `why <name>`, or one a
# narrowed `why` reaches through a project reference.
NOT_ASKED_HERE = (
    "; the SDK is asked only by why <name> run through ask_sdk.py, about the projects that query starts from, so this"
    " answer stands on what the walk read for the project; rerun why <name> --project <project> through ask_sdk.py to"
    " have dotnet nuget why locate it, which lets MSBuild and the .NET host read and run whatever the project and the"
    " machine's SDK configuration lead them to, beyond the examined tree"
)
# A project whose assets file lies where no file says, and the SDK's answer for it.
UNPLACED_ASSETS = "<PropertyGroup><ProjectAssetsFile>$(Elsewhere)</ProjectAssetsFile></PropertyGroup>"
UNPLACED_SDK_TEXT = (
    "Project 'Moved' has the following dependency graph(s) for 'Lantern.Json':\r\n\r\n  [net8.0]\r\n"
    "  └── Quill.Http (v1.2.0)\r\n      └── Lantern.Json (v12.0.3)\r\n\r\n"
)


class AssetsWalkTests(Fixture):
    """The walk answers from the restore's assets file wherever its evaluation places it inside the tree, with every
    chain, version, and framework `dotnet nuget why` would print from that file; the SDK is asked only under
    `--ask-sdk`, and only for a project whose assets file the walk cannot place."""

    def test_a_runtime_specific_target_is_read_as_a_framework_of_its_own(self) -> None:
        self.write("src/Harbor.Core/Harbor.Core.csproj", CORE_PROJECT)
        self.write("src/Harbor.Core/obj/project.assets.json", json.dumps(RUNTIME_ASSETS))
        root = self.write("Harbor.sln", solution("src\\Harbor.Core\\Harbor.Core.csproj"))
        label = "src/Harbor.Core/Harbor.Core.csproj"
        code, rows = self.run_main("why", "Lantern.Json", "runtime.win-x64.Quill.Native", "--root", str(root))
        self.assertEqual(0, code)
        self.assertEqual(
            [
                [
                    label,
                    "net8.0;net8.0/win-x64",
                    "Lantern.Json",
                    "graph",
                    "Quill.Http (v1.2.0) > Lantern.Json (v12.0.3)",
                ],
                [
                    label,
                    "net8.0/win-x64",
                    "Lantern.Json",
                    "graph",
                    "Quill.Http (v1.2.0) > runtime.win-x64.Quill.Native (v1.2.0) > Lantern.Json (v12.0.3)",
                ],
                [
                    label,
                    "net8.0/win-x64",
                    "runtime.win-x64.Quill.Native",
                    "graph",
                    "Quill.Http (v1.2.0) > runtime.win-x64.Quill.Native (v1.2.0)",
                ],
            ],
            self.lines(rows, "PATH"),
        )
        self.assertEqual([], self.lines(rows, "MISSING"))

    def test_a_project_referencing_a_runtime_restored_project_walks_it_under_its_own_framework(self) -> None:
        # The referencing project has no runtime target, so the walk enters the referenced one's plain framework.
        self.write("src/Harbor.Core/Harbor.Core.csproj", CORE_PROJECT)
        self.write("src/Harbor.Core/obj/project.assets.json", json.dumps(RUNTIME_ASSETS))
        self.write(
            "src/Harbor.Tests/Harbor.Tests.csproj", TESTS_PROJECT.replace(' Include="Lantern.Json"', ' Include="X"')
        )
        root = self.write(
            "Harbor.sln", solution("src\\Harbor.Core\\Harbor.Core.csproj", "src\\Harbor.Tests\\Harbor.Tests.csproj")
        )
        tests = self.root / "src" / "Harbor.Tests" / "Harbor.Tests.csproj"
        _, rows = self.run_main("why", "Lantern.Json", "--root", str(root), "--project", str(tests))
        self.assertEqual(
            [
                [
                    "src/Harbor.Tests/Harbor.Tests.csproj",
                    "-",
                    "Lantern.Json",
                    "graph",
                    "Harbor.Core (project) > Quill.Http (v1.2.0) > Lantern.Json (v12.0.3)",
                ]
            ],
            self.lines(rows, "PATH"),
        )

    def test_the_walk_reads_the_assets_file_where_the_evaluation_settles_it_inside_the_tree(self) -> None:
        # A Directory.Build.props moves the restore's folder, and a project names its assets file; the walk reads each
        # there, and the SDK is not asked, the flag given or not.
        self.write(
            "Directory.Build.props",
            "<Project><PropertyGroup><BaseIntermediateOutputPath>$(MSBuildThisFileDirectory)artifacts/obj/"
            "$(MSBuildProjectName)/</BaseIntermediateOutputPath></PropertyGroup></Project>\n",
        )
        self.write("src/Harbor.Core/Harbor.Core.csproj", CORE_PROJECT)
        self.write("artifacts/obj/Harbor.Core/project.assets.json", json.dumps(CORE_ASSETS))
        self.write(
            "src/Named/Named.csproj",
            restored_with("<PropertyGroup><ProjectAssetsFile>restore/assets.json</ProjectAssetsFile></PropertyGroup>"),
        )
        self.write("src/Named/restore/assets.json", json.dumps(CORE_ASSETS))
        root = self.write("Harbor.sln", solution("src\\Harbor.Core\\Harbor.Core.csproj", "src\\Named\\Named.csproj"))
        for arguments in ((), ("--ask-sdk",)):
            with self.subTest(arguments=arguments):
                code, rows = self.run_main(
                    "why", "Lantern.Json", "--root", str(root), *arguments, services=self.with_dotnet
                )
                self.assertEqual(0, code)
                self.assertEqual(
                    [
                        ["src/Harbor.Core/Harbor.Core.csproj", "sdk", "assets", "listed"],
                        ["src/Named/Named.csproj", "sdk", "assets", "listed"],
                    ],
                    self.lines(rows, "PROJECT"),
                )
                self.assertEqual(
                    {"src/Harbor.Core/Harbor.Core.csproj", "src/Named/Named.csproj"},
                    {row[0] for row in self.lines(rows, "PATH")},
                )
                self.assertEqual(([], []), (self.lines(rows, "SDK_NOT_ASKED"), self.sdk.commands))

    def test_a_restored_project_is_never_passed_to_the_sdk_even_under_the_flag(self) -> None:
        root = self.mixed_solution()
        _, rows = self.run_main("why", "Lantern.Json", "--root", str(root), "--ask-sdk", services=self.with_dotnet)
        self.assertEqual([], self.sdk.commands)
        self.assertEqual({"graph"}, {row[3] for row in self.lines(rows, "PATH")})
        self.assertEqual(([], []), (self.lines(rows, "SDK_NOT_ASKED"), self.lines(rows, "SDK_FAILED")))

    def moved_solution(self) -> tuple[Path, Path]:
        """Harbor.Core restored in obj/, and Moved, whose assets file lies where no file says, and Out, whose assets
        file lies outside the examined tree; with the solution and Moved's project file."""
        (self.root / "repo" / TEST_MARKER).mkdir(parents=True)
        self.write("repo/src/Harbor.Core/Harbor.Core.csproj", CORE_PROJECT)
        self.write("repo/src/Harbor.Core/obj/project.assets.json", json.dumps(CORE_ASSETS))
        moved = self.write("repo/src/Moved/Moved.csproj", restored_with(UNPLACED_ASSETS))
        self.write(
            "repo/src/Out/Out.csproj",
            restored_with(
                "<PropertyGroup><ProjectAssetsFile>../../../outside/project.assets.json</ProjectAssetsFile>"
                "</PropertyGroup>"
            ),
        )
        self.write("outside/project.assets.json", json.dumps(CORE_ASSETS))
        root = self.write(
            "repo/App.sln",
            solution("src\\Harbor.Core\\Harbor.Core.csproj", "src\\Moved\\Moved.csproj", "src\\Out\\Out.csproj"),
        )
        return root, moved

    def test_without_the_flag_a_project_whose_assets_file_the_walk_cannot_place_names_the_flag(self) -> None:
        root, _ = self.moved_solution()
        outside = (self.root / "outside" / "project.assets.json").as_posix()
        tree = (self.root / "repo").as_posix()
        code, rows = self.run_main("why", "Lantern.Json", "--root", str(root), services=self.with_dotnet)
        # The assets file outside the tree is reported as any path a file names outside it is.
        refused = f"the path is outside the examined tree {tree}, which the reader does not leave"
        self.assertEqual((1, [[outside, refused]]), (code, self.lines(rows, "UNREADABLE")))
        self.assertEqual([], self.sdk.commands)
        self.assertEqual(
            [
                ["src/Moved/Moved.csproj", UNSETTLED_ASSETS + ASK_SDK_ADVICE],
                [
                    "src/Out/Out.csproj",
                    f"the walk does not read the restore's assets file at {outside}: {refused}" + ASK_SDK_ADVICE,
                ],
            ],
            self.lines(rows, "SDK_NOT_ASKED"),
        )
        self.assertEqual(
            [
                ["src/Harbor.Core/Harbor.Core.csproj", "sdk", "assets", "listed"],
                ["src/Moved/Moved.csproj", "sdk", "direct", "listed"],
                ["src/Out/Out.csproj", "sdk", "direct", "listed"],
            ],
            self.lines(rows, "PROJECT"),
        )
        # The line names the project once, whatever the names asked.
        _, rows = self.run_main("why", "Lantern.Json", "Quill.Http", "--root", str(root))
        self.assertEqual(2, len(self.lines(rows, "SDK_NOT_ASKED")))

    def test_every_other_query_names_each_project_whose_assets_file_the_walk_cannot_place(self) -> None:
        # Moved's guessed restore in obj/ is read, and Out's outside the tree is not; every query reading their
        # packages says so, and that only `why <name>` asks the SDK, which none of these does, dotnet installed or not.
        # Out's assets file is an UNREADABLE line only where the answer reads Out's packages.
        root, _ = self.moved_solution()
        self.write("repo/src/Moved/obj/project.assets.json", json.dumps(CORE_ASSETS))
        outside = (self.root / "outside" / "project.assets.json").as_posix()
        tree = (self.root / "repo").as_posix()
        refused = f"the path is outside the examined tree {tree}, which the reader does not leave"
        moved = ["src/Moved/Moved.csproj", UNSETTLED_ASSETS + NOT_ASKED_HERE]
        out = [
            "src/Out/Out.csproj",
            f"the walk does not read the restore's assets file at {outside}: {refused}" + NOT_ASKED_HERE,
        ]
        graph_file = str(self.root / "graph" / "graph.mmd")
        unreadable = [[outside, refused]]
        queries: list[tuple[tuple[str, ...], list[list[str]], list[list[str]]]] = [
            (("conflicts",), [moved, out], unreadable),
            (("where", "Lantern.Json"), [moved, out], unreadable),
            (("graph", "--output", graph_file), [moved, out], unreadable),
            (("why", "--all", "--project", str(self.root / "repo" / "src" / "Moved" / "Moved.csproj")), [moved], []),
            (("why", "--all", "--project", str(self.root / "repo" / "src" / "Out" / "Out.csproj")), [out], unreadable),
        ]
        for arguments, expected, refusals in queries:
            with self.subTest(arguments=arguments):
                code, rows = self.run_main(*arguments, "--root", str(root), services=self.with_dotnet)
                self.assertEqual(
                    (int(bool(refusals)), [], expected, refusals),
                    (code, self.sdk.commands, self.lines(rows, "SDK_NOT_ASKED"), self.lines(rows, "UNREADABLE")),
                )
        # Moved's answer comes from the restore in obj/ the line names.
        _, rows = self.run_main("where", "Lantern.Json", "--root", str(root))
        self.assertIn("src/Moved/Moved.csproj", [row[0] for row in self.lines(rows, "WHERE")])

    def test_a_project_whose_path_a_line_cannot_print_as_it_is_is_offered_no_rerun(self) -> None:
        # The rerun NOT_ASKED_HERE offers copies the printed project into --project, which would name another file;
        # two spaces collapse on the line too. ask_sdk.py's rerun names no project, so its advice stands.
        unprinted = "holds a character a line shows only as a space or an escape, or ends in whitespace a line drops"
        reasons = {
            "Mo" + chr(0x200D) + "ved": unprinted,
            "Mo  ved": unprinted,
            "Mo$(mkdir pwned)ved": "holds a dollar sign, which a command cannot pass back in double quotes",
        }
        for folder, why in reasons.items():
            with self.subTest(folder=ascii(folder)):
                root, _ = self.moved_solution()
                self.write("repo/src/Moved/obj/project.assets.json", json.dumps(CORE_ASSETS))
                hidden = self.root / "repo" / "src" / folder
                (self.root / "repo" / "src" / "Moved").rename(hidden)
                root.write_text(solution("src\\" + folder + "\\Moved.csproj", "src\\Out\\Out.csproj"), encoding="utf-8")
                printed = flat_text(f"src/{folder}/Moved.csproj")
                _, rows = self.run_main("conflicts", "--root", str(root))
                ending = dependency_graph.UNNAMED_HERE.format(why=why)
                self.assertIn([printed, UNSETTLED_ASSETS + ending], self.lines(rows, "SDK_NOT_ASKED"))
                _, rows = self.run_main("why", "Lantern.Json", "--root", str(root), services=self.with_dotnet)
                self.assertIn([printed, UNSETTLED_ASSETS + ASK_SDK_ADVICE], self.lines(rows, "SDK_NOT_ASKED"))
                shutil.rmtree(self.root / "repo")
                shutil.rmtree(self.root / "outside")

    def test_a_narrowed_query_names_a_project_it_reaches_whose_assets_file_the_walk_cannot_place(self) -> None:
        # App, restored in obj/, references Moved, whose restore the walk guesses at: every query narrowed to App
        # reads Moved's packages and names it, `why <name>` too, which asks the SDK only about App.
        root, _ = self.moved_solution()
        self.write("repo/src/Moved/obj/project.assets.json", json.dumps(CORE_ASSETS))
        app = self.write(
            "repo/src/App/App.csproj",
            restored_with('<ItemGroup><ProjectReference Include="../Moved/Moved.csproj" /></ItemGroup>'),
        )
        self.write("repo/src/App/obj/project.assets.json", json.dumps(CORE_ASSETS))
        root.write_text(solution("src\\App\\App.csproj", "src\\Moved\\Moved.csproj"), encoding="utf-8")
        expected = [["src/Moved/Moved.csproj", UNSETTLED_ASSETS + NOT_ASKED_HERE]]
        queries = [
            ("why", "Lantern.Json"),
            ("why", "Lantern.Json", "--ask-sdk"),
            ("why", "--all"),
            ("where", "Lantern.Json"),
            ("conflicts",),
            ("graph", "--output", str(self.root / "graph" / "graph.mmd")),
        ]
        for arguments in queries:
            with self.subTest(arguments=arguments):
                _, rows = self.run_main(
                    *arguments, "--project", str(app), "--root", str(root), services=self.with_dotnet
                )
                self.assertEqual(([], expected), (self.sdk.commands, self.lines(rows, "SDK_NOT_ASKED")))

    def test_under_the_flag_the_sdk_locates_an_assets_file_the_walk_cannot_place_and_nothing_withholds_it(
        self,
    ) -> None:
        # Moved also imports a file outside the tree, which MSBuild reads under the flag's stated scope.
        root, moved = self.moved_solution()
        self.write("outside/Common.props", "<Project />\n")
        self.write(
            "repo/src/Moved/Moved.csproj",
            restored_with(f'<Import Project="../../../outside/Common.props" />{UNPLACED_ASSETS}'),
        )
        sdk = TableSdk({(same_path(moved), "lantern.json"): UNPLACED_SDK_TEXT})
        services = Services(run=sdk, which=self.with_dotnet.which)
        out = self.root / "repo" / "src" / "Out" / "Out.csproj"
        code, rows = self.run_main("why", "Lantern.Json", "--root", str(root), "--ask-sdk", services=services)
        # The import outside the tree is an UNREADABLE line against Moved; Out's assets file, which the SDK answered
        # from, is not.
        self.assertEqual(1, code)
        self.assertEqual(["src/Moved/Moved.csproj"], [row[0] for row in self.lines(rows, "UNREADABLE")])
        self.assertEqual(
            [[str(moved), "Lantern.Json"], [str(out), "Lantern.Json"]], sorted(c[3:] for c in sdk.commands)
        )
        self.assertIn(
            ["src/Moved/Moved.csproj", "net8.0", "Lantern.Json", "sdk", "Quill.Http (v1.2.0) > Lantern.Json (v12.0.3)"],
            self.lines(rows, "PATH"),
        )
        self.assertEqual([], self.lines(rows, "SDK_NOT_ASKED"))

    def test_under_the_flag_a_project_the_sdk_answers_from_an_assets_file_outside_the_tree_is_answered_whole(
        self,
    ) -> None:
        # The SDK read Out's assets file, outside the tree, and answered Out: nothing says the answer is partial or
        # names the file unread, and the run exits 0. A run that fails leaves the walk answering Out from its project
        # file alone, so then the file is an UNREADABLE line.
        root, _ = self.moved_solution()
        out = self.root / "repo" / "src" / "Out" / "Out.csproj"
        tree = (self.root / "repo").as_posix()
        outside = (self.root / "outside" / "project.assets.json").as_posix()
        sdk = TableSdk({(same_path(out), "lantern.json"): UNPLACED_SDK_TEXT.replace("'Moved'", "'Out'")})
        arguments = ("why", "Lantern.Json", "--project", str(out), "--root", str(root), "--ask-sdk")
        code, rows = self.run_main(*arguments, services=Services(run=sdk, which=self.with_dotnet.which))
        self.assertEqual(
            (0, [], [], []),
            (code, self.lines(rows, "UNREADABLE"), self.lines(rows, "SDK_NOT_ASKED"), self.lines(rows, "SDK_FAILED")),
        )
        self.assertEqual(
            [["src/Out/Out.csproj", "net8.0", "Lantern.Json", "sdk", "Quill.Http (v1.2.0) > Lantern.Json (v12.0.3)"]],
            self.lines(rows, "PATH"),
        )

        def failing(arguments: Sequence[str], timeout: float, folder: Path) -> Completed:
            return Completed(1, "error: the restore failed\r\n")

        code, rows = self.run_main(*arguments, services=Services(run=failing, which=self.with_dotnet.which))
        refused = f"the path is outside the examined tree {tree}, which the reader does not leave"
        self.assertEqual((1, [[outside, refused]]), (code, self.lines(rows, "UNREADABLE")))
        self.assertEqual(["src/Out/Out.csproj"], [row[0] for row in self.lines(rows, "SDK_FAILED")])
        # Each name a run failed for leaves the file reported once.
        code, rows = self.run_main(
            "why",
            "Lantern.Json",
            "Quill.Http",
            *arguments[2:],
            services=Services(run=failing, which=self.with_dotnet.which),
        )
        self.assertEqual((1, [[outside, refused]]), (code, self.lines(rows, "UNREADABLE")))

    def test_under_the_flag_a_failed_projects_unread_assets_file_follows_its_first_failure_before_its_answer(
        self,
    ) -> None:
        # The UNREADABLE line qualifies every line after it, so it comes right after Out's first SDK_FAILED line,
        # which ties the file to Out, and before the PATH and MISSING lines the walk then answers Out with.
        root, _ = self.moved_solution()
        out = self.root / "repo" / "src" / "Out" / "Out.csproj"
        outside = (self.root / "outside" / "project.assets.json").as_posix()

        def failing(arguments: Sequence[str], timeout: float, folder: Path) -> Completed:
            return Completed(1, "error: the restore failed\r\n")

        code, rows = self.run_main(
            "why",
            "Lantern.Json",
            "Quill.Http",
            "--project",
            str(out),
            "--root",
            str(root),
            "--ask-sdk",
            services=Services(run=failing, which=self.with_dotnet.which),
        )
        # Each line kept to the fields that place it: the tag, and the project, name, or file it is about.
        fields = {"SDK_FAILED": 3, "UNREADABLE": 2, "MISSING": 2, "PATH": 2, "SUMMARY": 1}
        self.assertEqual(
            (
                1,
                [
                    ("SDK_FAILED", "src/Out/Out.csproj", "Lantern.Json"),
                    ("UNREADABLE", outside),
                    ("MISSING", "Lantern.Json"),
                    ("SDK_FAILED", "src/Out/Out.csproj", "Quill.Http"),
                    ("PATH", "src/Out/Out.csproj"),
                    ("SUMMARY",),
                ],
            ),
            (code, [tuple(row[: fields[row[0]]]) for row in rows if row[0] in fields]),
        )

    def test_under_the_flag_each_failed_project_sharing_an_unread_assets_file_has_the_line_after_its_failure(
        self,
    ) -> None:
        # Two projects whose assets file is the same file outside the tree: each failed project's line is tied to it,
        # though the file is one.
        self.moved_solution()
        self.write(
            "repo/src/Twin/Twin.csproj",
            restored_with(
                "<PropertyGroup><ProjectAssetsFile>../../../outside/project.assets.json</ProjectAssetsFile>"
                "</PropertyGroup>"
            ),
        )
        root = self.write("repo/Twins.sln", solution("src\\Out\\Out.csproj", "src\\Twin\\Twin.csproj"))
        outside = (self.root / "outside" / "project.assets.json").as_posix()

        def failing(arguments: Sequence[str], timeout: float, folder: Path) -> Completed:
            return Completed(1, "error: the restore failed\r\n")

        code, rows = self.run_main(
            "why",
            "Lantern.Json",
            "Quill.Http",
            "--root",
            str(root),
            "--ask-sdk",
            services=Services(run=failing, which=self.with_dotnet.which),
        )
        fields = {"SDK_FAILED": 3, "UNREADABLE": 2, "MISSING": 2}
        self.assertEqual(
            (
                1,
                [
                    ("SDK_FAILED", "src/Out/Out.csproj", "Lantern.Json"),
                    ("UNREADABLE", outside),
                    ("SDK_FAILED", "src/Twin/Twin.csproj", "Lantern.Json"),
                    ("UNREADABLE", outside),
                    ("MISSING", "Lantern.Json"),
                    ("SDK_FAILED", "src/Out/Out.csproj", "Quill.Http"),
                    ("SDK_FAILED", "src/Twin/Twin.csproj", "Quill.Http"),
                ],
            ),
            (code, [tuple(row[: fields[row[0]]]) for row in rows if row[0] in fields]),
        )

    def test_under_the_flag_without_dotnet_the_line_says_so(self) -> None:
        root, _ = self.moved_solution()
        _, rows = self.run_main("why", "Lantern.Json", "--root", str(root), "--ask-sdk")
        self.assertEqual([], self.sdk.commands)
        self.assertEqual(
            [
                "src/Moved/Moved.csproj",
                UNSETTLED_ASSETS + "; ask_sdk.py ran, but dotnet is not installed",
            ],
            self.lines(rows, "SDK_NOT_ASKED")[0],
        )

    def test_the_granted_entry_point_takes_no_sdk_flag_and_starts_no_dotnet(self) -> None:
        # dependency_graph.py, which the skill grants, refuses the flag the route once took, and its own runner, which
        # no query reaches, refuses to start a process: only ask_sdk.py, which the skill grants to no runtime, does.
        for arguments in (("why", "X", "--ask-sdk"), ("where", "X", "--ask-sdk")):
            with self.subTest(arguments=arguments), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as raised:
                    main(list(arguments), self.without_dotnet)
                self.assertEqual(2, raised.exception.code)
        root, _ = self.moved_solution()
        _, rows = self.run_main(
            "why", "Lantern.Json", "--root", str(root), services=Services(which=self.with_dotnet.which)
        )
        self.assertEqual(2, len(self.lines(rows, "SDK_NOT_ASKED")))
        with self.assertRaises(OSError):
            Services().run(["dotnet", "--version"], 1, self.root)


class OrdinalNameTests(Fixture):
    """Package ids and the packages folder's names compared as NuGet compares them, ordinally ignoring case: a letter
    beyond ASCII matches its own other case, while the sharp s is never `ss`, as `casefold()` would read it."""

    def legacy_app(self, packages: list[tuple[str, str]], nuspecs: list[tuple[str, str, tuple[str, ...]]]) -> Path:
        self.write("App/App.csproj", LEGACY_APP_PROJECT)
        self.write("App/packages.config", packages_config(*packages))
        for name, version, dependencies in nuspecs:
            self.write(f"packages/{name}.{version}/{name}.nuspec", plain_nuspec(name, version, *dependencies))
        return self.write("App.sln", solution("App\\App.csproj"))

    def test_two_ids_casefold_merges_are_two_packages_and_one_spelled_in_another_case_is_found(self) -> None:
        root = self.legacy_app(
            # Listed after the ss spelling, the sharp-s package is the one a casefold() key would keep for both.
            [("Lantern.Strasse", "2.0.0"), (SHARP_S, "1.0.0"), (CAFE, "3.0.0")],
            [
                ("Lantern.Strasse", "2.0.0", ()),
                (SHARP_S, "1.0.0", ()),
                (CAFE, "3.0.0", ("Lantern.Strasse",)),
            ],
        )
        code, rows = self.run_main("why", SHARP_S, "--root", str(root))
        self.assertEqual(0, code)
        self.assertEqual([["App/App.csproj", "-", SHARP_S, "graph", f"{SHARP_S} (v1.0.0)"]], self.lines(rows, "PATH"))
        code, rows = self.run_main("why", "Lantern.Strasse", "--root", str(root))
        self.assertEqual(0, code)
        self.assertEqual(
            [
                ["App/App.csproj", "-", "Lantern.Strasse", "graph", "Lantern.Strasse (v2.0.0)"],
                ["App/App.csproj", "-", "Lantern.Strasse", "graph", f"{CAFE} (v3.0.0) > Lantern.Strasse (v2.0.0)"],
            ],
            self.lines(rows, "PATH"),
        )
        code, rows = self.run_main("why", "LANTERN.CAF\u00c9", "--root", str(root))
        self.assertEqual(0, code)
        self.assertEqual(
            [["App/App.csproj", "-", "LANTERN.CAF\u00c9", "graph", f"{CAFE} (v3.0.0)"]], self.lines(rows, "PATH")
        )

    def test_a_packages_folder_named_with_the_sharp_s_is_not_the_folder_of_an_id_spelled_with_ss(self) -> None:
        root = self.legacy_app([("Lantern.Strasse", "2.0.0")], [(SHARP_S, "2.0.0", ("Lantern.Gone",))])
        code, rows = self.run_main("why", "Lantern.Gone", "--root", str(root))
        self.assertEqual(0, code)
        self.assertEqual([["App/App.csproj", "legacy", "direct", "listed"]], self.lines(rows, "PROJECT"))
        self.assertEqual([], self.lines(rows, "PATH"))

    def test_rows_are_printed_in_the_order_of_their_ordinal_fold(self) -> None:
        packages = [("Lantern.Strasz", "1.0.0"), (SHARP_S, "1.0.0"), ("Lantern.Strasse", "2.0.0"), (CAFE, "3.0.0")]
        root = self.legacy_app(packages, [(name, version, ()) for name, version in packages])
        code, rows = self.run_main(
            "why", "--all", "--project", str(self.root / "App" / "App.csproj"), "--root", str(root)
        )
        self.assertEqual(0, code)
        self.assertEqual(
            [CAFE, "Lantern.Strasse", "Lantern.Strasz", SHARP_S], [row[2] for row in self.lines(rows, "REACHES")]
        )


STRASSE_SHARP = "Lantern.Stra\u00dfe"
CAFE_UPPER = "LANTERN.CAF\u00c9"
KELVIN = "Lantern.\u212alient"
QUILL_SHARP = "Quill.Stra\u00dfe"
# Legacy projects named and referencing packages and assemblies in each spelling the ordinal fold keeps apart from
# casefold(): the sharp s after ss and sz, the Kelvin sign after every ASCII letter, and an accented letter matched
# in its other case. Each project gives its packages, the extra items of its project file, and its Web.config.
ORDINAL_PROJECTS: dict[str, tuple[list[tuple[str, str]], str, str | None]] = {
    "Caf\u00e9": (
        [(CAFE, "1.0.0"), ("Lantern.Strasse", "1.0.0"), ("Lantern.Klient", "1.0.0")],
        '<ProjectReference Include="..\\Stra\u00dfe\\Stra\u00dfe.csproj" />',
        None,
    ),
    "Strasse": ([(CAFE_UPPER, "2.0.0")], "", None),
    # The sharp-s package listed first, so a walk keyed by casefold() would take the ss package as walked.
    "Strasz": ([(STRASSE_SHARP, "2.0.0"), ("Lantern.Strasse", "2.0.0"), (CAFE, "3.0.0")], "", None),
    # The ss package listed first, the other order.
    "Stra\u00dfe": (
        [("Lantern.Strasse", "2.0.0"), (STRASSE_SHARP, "2.0.0"), (KELVIN, "2.0.0"), (CAFE, "3.0.0")],
        f'<Reference Include="{STRASSE_SHARP}, Version=1.0.0.0" /><Reference Include="{QUILL_SHARP}" />'
        '<Reference Include="Quill.Strasse" />',
        '<?xml version="1.0"?><configuration><runtime><assemblyBinding xmlns="urn:schemas-microsoft-com:asm.v1">'
        '<dependentAssembly><assemblyIdentity name="Lantern.Strasse" />'
        '<bindingRedirect oldVersion="0.0.0.0-9.9.9.9" newVersion="9.9.9.9" /></dependentAssembly>'
        f'<dependentAssembly><assemblyIdentity name="{CAFE_UPPER}" />'
        '<bindingRedirect oldVersion="0.0.0.0-1.0.0.0" newVersion="1.0.0.0" /></dependentAssembly>'
        "</assemblyBinding></runtime></configuration>",
    ),
    # Both spellings with no nuspec, so each is a direct package alone.
    "\u212alient": ([(STRASSE_SHARP, "7.0.0"), ("Lantern.Strasse", "7.0.0")], "", None),
}
# The packages folder: each unpacked package with the dependency its nuspec names, the ss package shipping an assembly
# of its name and the sharp-s package one spelled with the sharp s.
ORDINAL_PACKAGES = {
    "Lantern.Strasse.2.0.0": ("Lantern.Strasse", "Lantern.Other"),
    f"{STRASSE_SHARP}.2.0.0": (STRASSE_SHARP, "Lantern.Deep"),
}


def ordinal_solution(root: Path) -> Path:
    sln = root / "Ordinal.sln"
    if sln.exists():
        return sln
    for name, (packages, items, config) in ORDINAL_PROJECTS.items():
        folder = root / name
        folder.mkdir(parents=True)
        project = LEGACY_APP_PROJECT.replace("</Project>", f"  <ItemGroup>{items}</ItemGroup>\n</Project>")
        (folder / f"{name}.csproj").write_text(project, encoding="utf-8")
        (folder / "packages.config").write_text(packages_config(*packages), encoding="utf-8")
        if config is not None:
            (folder / "Web.config").write_text(config, encoding="utf-8")
    for name, (package, dependency) in ORDINAL_PACKAGES.items():
        unpacked = root / "packages" / name
        unpacked.mkdir(parents=True)
        (unpacked / f"{package}.nuspec").write_text(plain_nuspec(package, "2.0.0", dependency), encoding="utf-8")
    for name, assembly in ((STRASSE_SHARP, f"{QUILL_SHARP}.Core"), ("Lantern.Strasse", "Lantern.Strasse")):
        shipped = root / "packages" / f"{name}.2.0.0" / "lib" / "net45"
        shipped.mkdir(parents=True)
        (shipped / f"{assembly}.dll").write_text("", encoding="utf-8")
    sln.write_text(solution(*(f"{name}\\{name}.csproj" for name in ORDINAL_PROJECTS)), encoding="utf-8")
    return sln


# A restored SDK-style project depending on both spellings, each depending on one package.
SDK_ORDINAL_PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>
</Project>
"""
SDK_ORDINAL_ASSETS = {
    "version": 3,
    "targets": {
        "net8.0": {
            "Lantern.Strasse/2.0.0": {"type": "package", "dependencies": {"Lantern.Deep": "1.0.0"}},
            f"{STRASSE_SHARP}/1.0.0": {"type": "package", "dependencies": {"Lantern.Deep": "1.0.0"}},
            "Lantern.Deep/1.0.0": {"type": "package"},
        }
    },
    "project": {
        "frameworks": {
            "net8.0": {
                "dependencies": {
                    "Lantern.Strasse": {"target": "Package", "version": "[2.0.0, )"},
                    STRASSE_SHARP: {"target": "Package", "version": "[1.0.0, )"},
                }
            }
        }
    },
}
# The SDK names the route through the referenced project and the sharp-s package alone.
SDK_ORDINAL_TEXT = (
    "Project 'Host' has the following dependency graph(s) for 'Lantern.Deep':\r\n\r\n  [net8.0]\r\n"
    "  \u2514\u2500\u2500 Restored\r\n"
    f"      \u2514\u2500\u2500 {STRASSE_SHARP} (v1.0.0)\r\n          \u2514\u2500\u2500 Lantern.Deep (v1.0.0)\r\n\r\n"
)


def sdk_ordinal_why(root: Path, answered: bool) -> list[list[str]]:
    """The PATH lines of `why Lantern.Deep` over Restored, a restored project naming both spellings, and, `answered`,
    Host, which references it and whose assets the walk cannot place, which the SDK answers under `--ask-sdk`."""
    project = root / "Restored" / "Restored.csproj"
    project.parent.mkdir(parents=True)
    project.write_text(SDK_ORDINAL_PROJECT, encoding="utf-8")
    (project.parent / "obj").mkdir()
    (project.parent / "obj" / "project.assets.json").write_text(json.dumps(SDK_ORDINAL_ASSETS), encoding="utf-8")
    sln = root / "Restored.sln"
    sln.write_text(solution("Restored\\Restored.csproj"), encoding="utf-8")
    if not answered:
        return keyed(cli_lines(sln, "why", "Lantern.Deep"), "PATH")
    host = root / "Host" / "Host.csproj"
    host.parent.mkdir()
    reference = '<ItemGroup><ProjectReference Include="../Restored/Restored.csproj" /></ItemGroup>'
    host.write_text(
        SDK_ORDINAL_PROJECT.replace("</Project>", f"{UNPLACED_ASSETS}{reference}</Project>"), encoding="utf-8"
    )
    sln.write_text(solution("Host\\Host.csproj", "Restored\\Restored.csproj"), encoding="utf-8")
    sdk = TableSdk({(same_path(host), "lantern.deep"): SDK_ORDINAL_TEXT})
    services = Services(run=sdk, which=lambda name: "C:/tools/dotnet.exe" if name == "dotnet" else None)
    return keyed(cli_lines(sln, "why", "Lantern.Deep", "--ask-sdk", services=services), "PATH")


def cli_lines(root: Path, *arguments: str, services: Services | None = None) -> list[list[str]]:
    """The lines a query prints; given `--ask-sdk`, run as ask_sdk.py runs it."""
    output = io.StringIO()
    asked = "--ask-sdk" in arguments
    rest = [item for item in arguments if item != "--ask-sdk"]
    with contextlib.redirect_stdout(output):
        main([*rest, "--root", str(root)], services or Services(run=FakeSdk(), which=lambda name: None), asked)
    return [line.split("\t") for line in output.getvalue().splitlines()]


def keyed(rows: list[list[str]], *keys: str) -> list[list[str]]:
    return [row for row in rows if row[0] in keys]


def ordinal_query(root: Path, *queries: tuple[str, ...], keys: tuple[str, ...]) -> list[list[str]]:
    """The lines of `keys` each query prints over the ordinal solution, query after query; a query naming
    `--project` names it by its folder."""
    sln = ordinal_solution(root)
    found: list[list[str]] = []
    for query in queries:
        arguments = [
            str(root / part / f"{part}.csproj") if previous == "--project" else part
            for previous, part in zip(("", *query[:-1]), query, strict=True)
        ]
        found += keyed(cli_lines(sln, *arguments), *keys)
    return found


def ordinal_graph(root: Path) -> list[str]:
    """The WROTE line's node and edge counts, then each node's label, of the ordinal solution's Mermaid graph."""
    output = root / "graph.md"
    wrote = keyed(cli_lines(ordinal_solution(root), "graph", "--format", "mermaid", "--output", str(output)), "WROTE")
    labels = [
        line.split('["', 1)[1].split('"]', 1)[0]
        for line in output.read_text(encoding="utf-8").splitlines()
        if '["' in line
    ]
    return [*wrote[0][2:], *labels]


def unpacked(root: Path, *folders: str) -> Path:
    """A packages folder holding each folder named, nested folders written with `/`."""
    packages = root / "packages"
    for folder in folders:
        (packages / folder).mkdir(parents=True)
    return packages


def found_folder(packages: Path, package: str, version: str) -> str | None:
    found = dependency_graph.package_directory([packages], package, version, packages.parent)
    return None if found is None else found.relative_to(packages).as_posix()


def found_nuspec(root: Path, folder: str, nuspec: str, package: str) -> str | None:
    packages = unpacked(root, folder)
    (packages / folder / f"{nuspec}.nuspec").write_text(plain_nuspec(nuspec, "1.0.0"), encoding="utf-8")
    graph = dependency_graph.Graph(root, root, root)
    node = dependency_graph.nuspec_node(graph, [packages], msbuild_reader.PackageRef(package, "1.0.0", "packages"))
    return None if node is None else node.id


def found_projects(root: Path, *names: str) -> list[str]:
    for name in names:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(LEGACY_APP_PROJECT, encoding="utf-8")
    return [path.relative_to(root).as_posix() for path in dependency_graph.find_projects(root, [])]


def solution_projects(root: Path, *names: str) -> list[str]:
    found_projects(root, *names)
    sln = root / "Listed.sln"
    sln.write_text(solution(*(name.replace("/", "\\") for name in names)), encoding="utf-8")
    _, _, projects = dependency_graph.resolve_root(sln, [])
    return [path.relative_to(root).as_posix() for path in projects]


def config_redirects(root: Path, config: str) -> list[list[str]]:
    folder = root / "App"
    folder.mkdir()
    (folder / "App.csproj").write_text(LEGACY_APP_PROJECT, encoding="utf-8")
    (folder / "packages.config").write_text(packages_config(), encoding="utf-8")
    (folder / config).write_text(WEB_CONFIG, encoding="utf-8")
    (root / "App.sln").write_text(solution("App\\App.csproj"), encoding="utf-8")
    rows = cli_lines(root / "App.sln", "conflicts")
    return [row[3:4] for row in keyed(rows, "REDIRECT_UNREFERENCED", "REDIRECT_STALE")]


def ordinal_keys(*packages: str) -> list[str]:
    target = dependency_graph.Target("-")
    return [dependency_graph.package_key(target, package, "1.0.0")[0] for package in packages]


CAFE_LABEL = "Caf\u00e9/Caf\u00e9.csproj"
SHARP_LABEL = "Stra\u00dfe/Stra\u00dfe.csproj"
KELVIN_LABEL = "\u212alient/\u212alient.csproj"
ORDINAL_ROWS: list[tuple[str, Callable[[Path], object], object]] = [
    # package_directory, a packages folder's <id>.<version>
    (
        "packages folder: sharp s is not ss",
        lambda root: found_folder(unpacked(root, f"{STRASSE_SHARP}.1.0.0"), "Lantern.Strasse", "1.0.0"),
        None,
    ),
    (
        "packages folder: Kelvin sign is not K",
        lambda root: found_folder(unpacked(root, f"{KELVIN}.1.0.0"), "Lantern.Klient", "1.0.0"),
        None,
    ),
    (
        "packages folder: other case matches",
        lambda root: found_folder(unpacked(root, f"{CAFE}.1.0.0"), CAFE_UPPER, "1.0.0"),
        f"{CAFE}.1.0.0",
    ),
    # package_directory, the NuGet cache's <id>/<version>
    (
        "cache: sharp s is not ss",
        lambda root: found_folder(unpacked(root, f"{STRASSE_SHARP}/1.0.0"), "Lantern.Strasse", "1.0.0"),
        None,
    ),
    (
        "cache: Kelvin sign is not K",
        lambda root: found_folder(unpacked(root, f"{KELVIN}/1.0.0"), "Lantern.Klient", "1.0.0"),
        None,
    ),
    (
        "cache: other case matches",
        lambda root: found_folder(unpacked(root, f"{CAFE}/1.0.0"), CAFE_UPPER, "1.0.0"),
        f"{CAFE}/1.0.0",
    ),
    # nuspec_node, the nuspec's own name in the package's folder
    (
        "nuspec: sharp s is not ss",
        lambda root: found_nuspec(root, "Lantern.Strasse.1.0.0", STRASSE_SHARP, "Lantern.Strasse"),
        None,
    ),
    (
        "nuspec: Kelvin sign is not K",
        lambda root: found_nuspec(root, "Lantern.Klient.1.0.0", KELVIN, "Lantern.Klient"),
        None,
    ),
    ("nuspec: other case matches", lambda root: found_nuspec(root, f"{CAFE}.1.0.0", CAFE, CAFE_UPPER), CAFE),
    # find_projects and resolve_root, a project file's suffix
    ("find_projects", lambda root: found_projects(root, "A/App.CSPROJ", "B/Lib.c\u017fproj"), ["A/App.CSPROJ"]),
    ("resolve_root", lambda root: solution_projects(root, "A/App.CSPROJ", "B/Lib.c\u017fproj"), ["A/App.CSPROJ"]),
    # read_configs, a config file's name
    ("read_configs: ligature is not fi", lambda root: config_redirects(root, "Web.con\ufb01g"), []),
    (
        "read_configs: other case matches",
        lambda root: config_redirects(root, "WEB.CONFIG"),
        [["Lantern.Json"], ["Quill.Http"], ["Ghost.Assembly"]],
    ),
    # package_key, a graph node's key
    (
        "package_key",
        lambda root: ordinal_keys("Lantern.Strasse", STRASSE_SHARP, CAFE, CAFE_UPPER, "Lantern.Klient", KELVIN),
        [
            "package:lantern.strasse@1.0.0",
            "package:lantern.stra\u00dfe@1.0.0",
            "package:lantern.caf\u00c9@1.0.0",
            "package:lantern.caf\u00c9@1.0.0",
            "package:lantern.klient@1.0.0",
            "package:lantern.\u212alient@1.0.0",
        ],
    ),
    (
        "restored packages without the SDK",
        lambda root: sdk_ordinal_why(root, answered=False),
        [
            [
                "PATH",
                "Restored/Restored.csproj",
                "net8.0",
                "Lantern.Deep",
                "graph",
                "Lantern.Strasse (v2.0.0) > Lantern.Deep (v1.0.0)",
            ],
            [
                "PATH",
                "Restored/Restored.csproj",
                "net8.0",
                "Lantern.Deep",
                "graph",
                "Lantern.Stra\xdfe (v1.0.0) > Lantern.Deep (v1.0.0)",
            ],
        ],
    ),
    (
        "restored packages with the SDK",
        lambda root: sdk_ordinal_why(root, answered=True),
        [
            [
                "PATH",
                "Host/Host.csproj",
                "net8.0",
                "Lantern.Deep",
                "sdk",
                "Restored (project) > Lantern.Stra\xdfe (v1.0.0) > Lantern.Deep (v1.0.0)",
            ],
            [
                "PATH",
                "Host/Host.csproj",
                "-",
                "Lantern.Deep",
                "graph",
                "Restored (project) > Lantern.Strasse (v2.0.0) > Lantern.Deep (v1.0.0)",
            ],
            [
                "PATH",
                "Restored/Restored.csproj",
                "net8.0",
                "Lantern.Deep",
                "graph",
                "Lantern.Strasse (v2.0.0) > Lantern.Deep (v1.0.0)",
            ],
            [
                "PATH",
                "Restored/Restored.csproj",
                "net8.0",
                "Lantern.Deep",
                "graph",
                "Lantern.Stra\xdfe (v1.0.0) > Lantern.Deep (v1.0.0)",
            ],
        ],
    ),
]
# The rows that build the ordinal solution, whose folders hold the sharp s and ss spellings side by side: a project
# folder of each and a package of each unpacked in one packages folder. A file system that folds the sharp s to ss,
# as macOS's default APFS does, holds one of each pair, so the solution can be built only where the temporary folder
# keeps the two apart. The rows above build one spelling at a time and run on every file system.
SOLUTION_ROWS: list[tuple[str, Callable[[Path], object], object]] = [
    (
        "ROOT and PROJECT",
        lambda root: [row[:2] for row in ordinal_query(root, ("why", "Lantern.None"), keys=("PROJECT",))],
        [
            ["PROJECT", "Caf\xe9/Caf\xe9.csproj"],
            ["PROJECT", "Strasse/Strasse.csproj"],
            ["PROJECT", "Strasz/Strasz.csproj"],
            ["PROJECT", "Stra\xdfe/Stra\xdfe.csproj"],
            ["PROJECT", "\u212alient/\u212alient.csproj"],
        ],
    ),
    (
        "WHERE an accented name in either case",
        lambda root: ordinal_query(root, ("where", CAFE_UPPER), keys=("WHERE",)),
        [
            ["WHERE", "Caf\xe9/Caf\xe9.csproj", "-", "Lantern.Caf\xe9", "package", "1.0.0", "Lantern.Caf\xe9 (v1.0.0)"],
            ["WHERE", "Strasse/Strasse.csproj", "-", "LANTERN.CAF\xc9", "package", "2.0.0", "LANTERN.CAF\xc9 (v2.0.0)"],
            ["WHERE", "Strasz/Strasz.csproj", "-", "Lantern.Caf\xe9", "package", "3.0.0", "Lantern.Caf\xe9 (v3.0.0)"],
            [
                "WHERE",
                "Stra\xdfe/Stra\xdfe.csproj",
                "-",
                "Lantern.Caf\xe9",
                "package",
                "3.0.0",
                "Lantern.Caf\xe9 (v3.0.0)",
            ],
        ],
    ),
    (
        "WHERE each spelling of a package",
        lambda root: ordinal_query(
            root, ("where", "Lantern.Strasse"), ("where", STRASSE_SHARP), ("where", "Lantern.Klient"), keys=("WHERE",)
        ),
        [
            ["WHERE", "Caf\xe9/Caf\xe9.csproj", "-", "Lantern.Strasse", "package", "1.0.0", "Lantern.Strasse (v1.0.0)"],
            ["WHERE", "Strasz/Strasz.csproj", "-", "Lantern.Strasse", "package", "2.0.0", "Lantern.Strasse (v2.0.0)"],
            [
                "WHERE",
                "Stra\xdfe/Stra\xdfe.csproj",
                "-",
                "Lantern.Strasse",
                "package",
                "2.0.0",
                "Lantern.Strasse (v2.0.0)",
            ],
            [
                "WHERE",
                "\u212alient/\u212alient.csproj",
                "-",
                "Lantern.Strasse",
                "package",
                "7.0.0",
                "Lantern.Strasse (v7.0.0)",
            ],
            ["WHERE", "Stra\xdfe/Stra\xdfe.csproj", "-", "Lantern.Stra\xdfe", "framework", "1.0.0.0", "-"],
            [
                "WHERE",
                "\u212alient/\u212alient.csproj",
                "-",
                "Lantern.Stra\xdfe",
                "package",
                "7.0.0",
                "Lantern.Stra\xdfe (v7.0.0)",
            ],
            ["WHERE", "Caf\xe9/Caf\xe9.csproj", "-", "Lantern.Klient", "package", "1.0.0", "Lantern.Klient (v1.0.0)"],
        ],
    ),
    (
        "WHERE a referenced project",
        # Each query apart: the row the sharp-s spelling finds must not move to the ss spelling's query.
        lambda root: [ordinal_query(root, ("where", query), keys=("WHERE",)) for query in ("Strasse", "STRA\u00dfE")],
        [[], [["WHERE", "Caf\xe9/Caf\xe9.csproj", "-", "Stra\xdfe", "project", "-", "Stra\xdfe/Stra\xdfe.csproj"]]],
    ),
    (
        "why a referenced project",
        lambda root: ordinal_query(root, ("why", "Strasse"), ("why", "STRA\u00dfE"), keys=("PATH",)),
        [["PATH", "Caf\xe9/Caf\xe9.csproj", "-", "STRA\xdfE", "graph", "Stra\xdfe (project)"]],
    ),
    (
        "why each spelling of a package",
        lambda root: [
            ordinal_query(root, ("why", query), keys=("PATH",)) for query in ("Lantern.Strasse", STRASSE_SHARP)
        ],
        [
            [
                [
                    "PATH",
                    "Caf\xe9/Caf\xe9.csproj",
                    "-",
                    "Lantern.Strasse",
                    "graph",
                    "Stra\xdfe (project) > Lantern.Strasse (v2.0.0)",
                ],
                ["PATH", "Caf\xe9/Caf\xe9.csproj", "-", "Lantern.Strasse", "graph", "Lantern.Strasse (v1.0.0)"],
                ["PATH", "Strasz/Strasz.csproj", "-", "Lantern.Strasse", "graph", "Lantern.Strasse (v2.0.0)"],
                ["PATH", "Stra\xdfe/Stra\xdfe.csproj", "-", "Lantern.Strasse", "graph", "Lantern.Strasse (v2.0.0)"],
                ["PATH", "\u212alient/\u212alient.csproj", "-", "Lantern.Strasse", "graph", "Lantern.Strasse (v7.0.0)"],
            ],
            [
                [
                    "PATH",
                    "Caf\xe9/Caf\xe9.csproj",
                    "-",
                    "Lantern.Stra\xdfe",
                    "graph",
                    "Stra\xdfe (project) > Lantern.Stra\xdfe (v2.0.0)",
                ],
                [
                    "PATH",
                    "Caf\xe9/Caf\xe9.csproj",
                    "-",
                    "Lantern.Stra\xdfe",
                    "graph",
                    "Stra\xdfe (project) > Lantern.Stra\xdfe (v1.0.0.0, framework)",
                ],
                ["PATH", "Strasz/Strasz.csproj", "-", "Lantern.Stra\xdfe", "graph", "Lantern.Stra\xdfe (v2.0.0)"],
                ["PATH", "Stra\xdfe/Stra\xdfe.csproj", "-", "Lantern.Stra\xdfe", "graph", "Lantern.Stra\xdfe (v2.0.0)"],
                [
                    "PATH",
                    "Stra\xdfe/Stra\xdfe.csproj",
                    "-",
                    "Lantern.Stra\xdfe",
                    "graph",
                    "Lantern.Stra\xdfe (v1.0.0.0, framework)",
                ],
                [
                    "PATH",
                    "\u212alient/\u212alient.csproj",
                    "-",
                    "Lantern.Stra\xdfe",
                    "graph",
                    "Lantern.Stra\xdfe (v7.0.0)",
                ],
            ],
        ],
    ),
    (
        "why an assembly",
        lambda root: ordinal_query(
            root,
            ("why", "Quill.Strasse"),
            ("why", "Quill.Strasse.Core"),
            ("why", "QUILL.STRA\u00dfE.CORE"),
            keys=("PATH",),
        ),
        [
            [
                "PATH",
                "Caf\xe9/Caf\xe9.csproj",
                "-",
                "Quill.Strasse",
                "graph",
                "Stra\xdfe (project) > Quill.Strasse (framework)",
            ],
            ["PATH", "Stra\xdfe/Stra\xdfe.csproj", "-", "Quill.Strasse", "graph", "Quill.Strasse (framework)"],
            [
                "PATH",
                "Caf\xe9/Caf\xe9.csproj",
                "-",
                "QUILL.STRA\xdfE.CORE",
                "graph",
                "Stra\xdfe (project) > Lantern.Stra\xdfe (v2.0.0) > Quill.Stra\xdfe.Core (assembly)",
            ],
            [
                "PATH",
                "Strasz/Strasz.csproj",
                "-",
                "QUILL.STRA\xdfE.CORE",
                "graph",
                "Lantern.Stra\xdfe (v2.0.0) > Quill.Stra\xdfe.Core (assembly)",
            ],
            [
                "PATH",
                "Stra\xdfe/Stra\xdfe.csproj",
                "-",
                "QUILL.STRA\xdfE.CORE",
                "graph",
                "Lantern.Stra\xdfe (v2.0.0) > Quill.Stra\xdfe.Core (assembly)",
            ],
        ],
    ),
    (
        "why --all",
        lambda root: ordinal_query(
            root,
            ("why", "--all", "--project", "Stra\u00dfe"),
            ("why", "--all", "--project", "Strasz"),
            keys=("REACHES",),
        ),
        [
            [
                "REACHES",
                "Stra\xdfe/Stra\xdfe.csproj",
                "-",
                "Lantern.Stra\xdfe",
                "1.0.0.0",
                "framework",
                "Lantern.Stra\xdfe (v1.0.0.0, framework)",
            ],
            [
                "REACHES",
                "Stra\xdfe/Stra\xdfe.csproj",
                "-",
                "Quill.Strasse",
                "-",
                "framework",
                "Quill.Strasse (framework)",
            ],
            [
                "REACHES",
                "Stra\xdfe/Stra\xdfe.csproj",
                "-",
                "Quill.Stra\xdfe",
                "-",
                "framework",
                "Quill.Stra\xdfe (framework)",
            ],
            [
                "REACHES",
                "Stra\xdfe/Stra\xdfe.csproj",
                "-",
                "Lantern.Caf\xe9",
                "3.0.0",
                "package",
                "Lantern.Caf\xe9 (v3.0.0)",
            ],
            [
                "REACHES",
                "Stra\xdfe/Stra\xdfe.csproj",
                "-",
                "Lantern.Deep",
                "1.0.0",
                "package",
                "Lantern.Stra\xdfe (v2.0.0)",
            ],
            [
                "REACHES",
                "Stra\xdfe/Stra\xdfe.csproj",
                "-",
                "Lantern.Other",
                "1.0.0",
                "package",
                "Lantern.Strasse (v2.0.0)",
            ],
            [
                "REACHES",
                "Stra\xdfe/Stra\xdfe.csproj",
                "-",
                "Lantern.Strasse",
                "2.0.0",
                "package",
                "Lantern.Strasse (v2.0.0)",
            ],
            [
                "REACHES",
                "Stra\xdfe/Stra\xdfe.csproj",
                "-",
                "Lantern.Stra\xdfe",
                "2.0.0",
                "package",
                "Lantern.Stra\xdfe (v2.0.0)",
            ],
            [
                "REACHES",
                "Stra\xdfe/Stra\xdfe.csproj",
                "-",
                "Lantern.\u212alient",
                "2.0.0",
                "package",
                "Lantern.\u212alient (v2.0.0)",
            ],
            ["REACHES", "Strasz/Strasz.csproj", "-", "Lantern.Caf\xe9", "3.0.0", "package", "Lantern.Caf\xe9 (v3.0.0)"],
            ["REACHES", "Strasz/Strasz.csproj", "-", "Lantern.Deep", "1.0.0", "package", "Lantern.Stra\xdfe (v2.0.0)"],
            ["REACHES", "Strasz/Strasz.csproj", "-", "Lantern.Other", "1.0.0", "package", "Lantern.Strasse (v2.0.0)"],
            ["REACHES", "Strasz/Strasz.csproj", "-", "Lantern.Strasse", "2.0.0", "package", "Lantern.Strasse (v2.0.0)"],
            [
                "REACHES",
                "Strasz/Strasz.csproj",
                "-",
                "Lantern.Stra\xdfe",
                "2.0.0",
                "package",
                "Lantern.Stra\xdfe (v2.0.0)",
            ],
        ],
    ),
    (
        "conflicts and redirects",
        lambda root: ordinal_query(
            root, ("conflicts",), keys=("CONFLICT", "REDIRECT_STALE", "REDIRECT_UNREFERENCED", "UNREADABLE", "SUMMARY")
        ),
        [
            [
                "CONFLICT",
                "Lantern.Caf\xe9",
                "package",
                "1.0.0",
                "Caf\xe9/Caf\xe9.csproj",
                "-",
                "Lantern.Caf\xe9 (v1.0.0)",
            ],
            [
                "CONFLICT",
                "LANTERN.CAF\xc9",
                "package",
                "2.0.0",
                "Strasse/Strasse.csproj",
                "-",
                "LANTERN.CAF\xc9 (v2.0.0)",
            ],
            ["CONFLICT", "Lantern.Caf\xe9", "package", "3.0.0", "Caf\xe9/Caf\xe9.csproj", "-", "Stra\xdfe (project)"],
            [
                "CONFLICT",
                "Lantern.Caf\xe9",
                "package",
                "3.0.0",
                "Strasz/Strasz.csproj",
                "-",
                "Lantern.Caf\xe9 (v3.0.0)",
            ],
            [
                "CONFLICT",
                "Lantern.Caf\xe9",
                "package",
                "3.0.0",
                "Stra\xdfe/Stra\xdfe.csproj",
                "-",
                "Lantern.Caf\xe9 (v3.0.0)",
            ],
            [
                "CONFLICT",
                "Lantern.Strasse",
                "package",
                "1.0.0",
                "Caf\xe9/Caf\xe9.csproj",
                "-",
                "Lantern.Strasse (v1.0.0)",
            ],
            ["CONFLICT", "Lantern.Strasse", "package", "2.0.0", "Caf\xe9/Caf\xe9.csproj", "-", "Stra\xdfe (project)"],
            [
                "CONFLICT",
                "Lantern.Strasse",
                "package",
                "2.0.0",
                "Strasz/Strasz.csproj",
                "-",
                "Lantern.Strasse (v2.0.0)",
            ],
            [
                "CONFLICT",
                "Lantern.Strasse",
                "package",
                "2.0.0",
                "Stra\xdfe/Stra\xdfe.csproj",
                "-",
                "Lantern.Strasse (v2.0.0)",
            ],
            [
                "CONFLICT",
                "Lantern.Strasse",
                "package",
                "7.0.0",
                "\u212alient/\u212alient.csproj",
                "-",
                "Lantern.Strasse (v7.0.0)",
            ],
            ["CONFLICT", "Lantern.Stra\xdfe", "package", "2.0.0", "Caf\xe9/Caf\xe9.csproj", "-", "Stra\xdfe (project)"],
            [
                "CONFLICT",
                "Lantern.Stra\xdfe",
                "package",
                "2.0.0",
                "Strasz/Strasz.csproj",
                "-",
                "Lantern.Stra\xdfe (v2.0.0)",
            ],
            [
                "CONFLICT",
                "Lantern.Stra\xdfe",
                "package",
                "2.0.0",
                "Stra\xdfe/Stra\xdfe.csproj",
                "-",
                "Lantern.Stra\xdfe (v2.0.0)",
            ],
            [
                "CONFLICT",
                "Lantern.Stra\xdfe",
                "package",
                "7.0.0",
                "\u212alient/\u212alient.csproj",
                "-",
                "Lantern.Stra\xdfe (v7.0.0)",
            ],
            [
                "UNREADABLE",
                "Stra\xdfe/Web.config",
                "no Reference of Stra\xdfe/Stra\xdfe.csproj states the version of these assemblies, which it reaches, "
                "so whether their redirects are stale is not checked: "
                "Lantern.Strasse to 9.9.9.9, LANTERN.CAF\xc9 to 1.0.0.0",
            ],
            ["SUMMARY", "3", "0"],
        ],
    ),
    (
        "graph",
        ordinal_graph,
        [
            "20",
            "19",
            "Caf\xe9/Caf\xe9.csproj",
            "Stra\xdfe/Stra\xdfe.csproj",
            "Lantern.Caf\xe9 1.0.0",
            "Lantern.Strasse 1.0.0",
            "Lantern.Klient 1.0.0",
            "Strasse/Strasse.csproj",
            "LANTERN.CAF\xc9 2.0.0",
            "Strasz/Strasz.csproj",
            "Lantern.Stra\xdfe 2.0.0",
            "Lantern.Strasse 2.0.0",
            "Lantern.Caf\xe9 3.0.0",
            "Lantern.Deep 1.0.0",
            "Lantern.Other 1.0.0",
            "Lantern.\u212alient 2.0.0",
            "Lantern.Stra\xdfe",
            "Quill.Stra\xdfe",
            "Quill.Strasse",
            "\u212alient/\u212alient.csproj",
            "Lantern.Stra\xdfe 7.0.0",
            "Lantern.Strasse 7.0.0",
        ],
    ),
]


def temporary_folder_keeps_apart(first: str, second: str) -> bool:
    """Whether the file system holding the temporary folder, where every fixture is built, keeps two names apart in
    one folder: NTFS and Linux's file systems keep the sharp s and ss apart, and macOS's default APFS makes them one."""
    with tempfile.TemporaryDirectory() as directory:
        (Path(directory) / first).mkdir()
        return not (Path(directory) / second).exists()


@pytest.mark.parametrize(("reader", "read", "expected"), ORDINAL_ROWS, ids=[row[0] for row in ORDINAL_ROWS])
def test_each_reader_compares_names_by_the_ordinal_fold(
    reader: str, read: Callable[[Path], object], expected: object, tmp_path: Path
) -> None:
    # The sharp s and ss, and the Kelvin sign and K, are two names; an accented letter and its other case are one.
    assert read(tmp_path.resolve()) == expected


# The solution's rows run where its folders can hold both spellings; see SOLUTION_ROWS.
if temporary_folder_keeps_apart("Strasse", SHARP_S.removeprefix("Lantern.")):

    @pytest.mark.parametrize(("command", "read", "expected"), SOLUTION_ROWS, ids=[row[0] for row in SOLUTION_ROWS])
    def test_each_command_compares_names_by_the_ordinal_fold_over_a_solution_holding_both_spellings(
        command: str, read: Callable[[Path], object], expected: object, tmp_path: Path
    ) -> None:
        assert read(tmp_path.resolve()) == expected


class UnreadableInputTests(Fixture):
    def test_an_unreadable_central_versions_file_is_reported_once_and_each_project_keeps_its_own_facts(self) -> None:
        root = self.mixed_solution()
        self.write("Directory.Packages.props", "<!DOCTYPE x><Project />")
        code, rows = self.run_main("why", "Quill.Http", "--root", str(root))
        self.assertEqual(1, code)
        self.assertEqual(["Directory.Packages.props"], [row[0] for row in self.lines(rows, "UNREADABLE")])
        self.assertEqual(
            [
                ["src/Harbor.Core/Harbor.Core.csproj", "sdk", "assets", "listed"],
                ["src/Harbor.Tests/Harbor.Tests.csproj", "sdk", "direct", "listed"],
                ["src/Harbor.Web/Harbor.Web.csproj", "legacy", "nuspec", "listed"],
            ],
            self.lines(rows, "PROJECT"),
        )
        # The test project still reaches its project reference, and asks for its package at no known version.
        self.assertIn(
            [
                "src/Harbor.Tests/Harbor.Tests.csproj",
                "-",
                "Quill.Http",
                "graph",
                "Harbor.Core (project) > Quill.Http (v1.2.0)",
            ],
            self.lines(rows, "PATH"),
        )
        _, rows = self.run_main("why", "Lantern.Json", "--root", str(root))
        self.assertIn(
            ["src/Harbor.Tests/Harbor.Tests.csproj", "-", "Lantern.Json", "graph", "Lantern.Json (v?)"],
            self.lines(rows, "PATH"),
        )

    def test_a_referenced_project_whose_folder_is_missing_costs_only_its_own_facts(self) -> None:
        root = self.mixed_solution()
        self.write(
            "src/Harbor.Tests/Harbor.Tests.csproj",
            TESTS_PROJECT.replace("</ItemGroup>", '<ProjectReference Include="../Missing/Gone.csproj" /></ItemGroup>'),
        )
        code, rows = self.run_main("why", "Lantern.Json", "--root", str(root))
        self.assertEqual(1, code)
        self.assertEqual(["src/Missing/Gone.csproj"], [row[0] for row in self.lines(rows, "UNREADABLE")])
        self.assertIn(["src/Missing/Gone.csproj", "legacy", "direct", "referenced"], self.lines(rows, "PROJECT"))
        self.assertEqual(7, len(self.lines(rows, "PATH")))
        self.assertEqual([["7", "1", "0"]], self.lines(rows, "SUMMARY"))
        self.assertFalse(any(row[0].startswith("FAILED") for row in rows))

    def test_a_malformed_slnx_is_reported_unreadable_never_answered_as_an_empty_solution(self) -> None:
        self.mixed_solution().unlink()
        solution_file = self.write(
            "Harbor.slnx", '<Solution><Project Path="src/Harbor.Web/Harbor.Web.csproj"></Solution>'
        )
        code, rows = self.run_main("conflicts", "--root", str(solution_file))
        self.assertEqual(1, code)
        ((file, reason),) = self.lines(rows, "UNREADABLE")
        self.assertEqual("Harbor.slnx", file)
        self.assertIn("not well-formed", reason)
        self.assertEqual([], self.lines(rows, "PROJECT"))
        self.write("Harbor.slnx", "<Solution />")
        code, rows = self.run_main("conflicts", "--root", str(solution_file))
        self.assertEqual((0, []), (code, self.lines(rows, "UNREADABLE")))


# A restored project of two frameworks whose assembly and project references hold for one; the referenced project
# has no restore.
FRAMEWORK_ITEMS_PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFrameworks>net8.0;net472</TargetFrameworks></PropertyGroup>
  <ItemGroup><PackageReference Include="Quill.Http" Version="1.2.0" /></ItemGroup>
  <ItemGroup Condition="'$(TargetFramework)' == 'net472'">
    <Reference Include="System.Web" />
    <ProjectReference Include="..\\Harbor.Legacy\\Harbor.Legacy.csproj" />
  </ItemGroup>
</Project>
"""
FRAMEWORK_ITEMS_ASSETS = {
    "version": 3,
    "targets": {framework: {"Quill.Http/1.2.0": {"type": "package"}} for framework in ("net8.0", "net472")},
    "project": {
        "frameworks": {
            framework: {"dependencies": {"Quill.Http": {"target": "Package", "version": "[1.2.0, )"}}}
            for framework in ("net8.0", "net472")
        }
    },
}
LEGACY_PACKAGE_PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFramework>net472</TargetFramework></PropertyGroup>
  <ItemGroup><PackageReference Include="Legacy.Pkg" Version="1.0.0" /></ItemGroup>
</Project>
"""
FRAMEWORK_CENTRAL = """<Project>
  <ItemGroup Condition="'$(TargetFramework)' == 'net8.0'">
    <PackageVersion Include="Lantern.Json" Version="13.0.1" />
  </ItemGroup>
  <ItemGroup Condition="'$(TargetFramework)' != 'net8.0'">
    <PackageVersion Include="Lantern.Json" Version="12.0.3" />
  </ItemGroup>
  <ItemGroup Condition="'$(Configuration)'=='Debug'">
    <PackageVersion Update="Lantern.Json" Version="14.0.0" />
  </ItemGroup>
</Project>
"""
# An Update and a Remove under a condition the reader cannot evaluate, and a package added inside a Target.
UNEVALUATED_PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>
  <ItemGroup>
    <PackageReference Include="Quill.Http" Version="1.2.0" />
    <PackageReference Include="Lantern.Json" Version="12.0.3" />
  </ItemGroup>
  <ItemGroup Condition="'$(Configuration)'=='Release'">
    <PackageReference Update="Quill.Http" Version="2.0.0" />
    <PackageReference Remove="Lantern.Json" />
  </ItemGroup>
  <Target Name="AddLate" BeforeTargets="CollectPackageReferences">
    <ItemGroup><PackageReference Include="Beacon.Late" Version="1.0.0" /></ItemGroup>
  </Target>
</Project>
"""
# A project of two frameworks that references Lib and removes it under a condition, and Lib, which asks for a package.
REMOVE_CONDITION = "'$(TargetFramework)'=='net472'"
REMOVING_PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFrameworks>net8.0;net472</TargetFrameworks></PropertyGroup>
  <ItemGroup>
    <ProjectReference Include="..\\Lib\\Lib.csproj" />
    <ProjectReference Remove="..\\Lib\\Lib.csproj" Condition="{0}" />
  </ItemGroup>
</Project>
"""
LIB_PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>
  <ItemGroup><PackageReference Include="Lib.Pkg" Version="1.0.0" /></ItemGroup>
</Project>
"""
# A framework a Choose's first When sets while testing it, and a reference that holds for that framework.
CHOOSING_PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <Choose>
    <When Condition="'$(TargetFramework)'==''">
      <PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>
    </When>
    <Otherwise><PropertyGroup><TargetFramework>net472</TargetFramework></PropertyGroup></Otherwise>
  </Choose>
  <ItemGroup><Reference Include="Beacon.Modern" Condition="'$(TargetFramework)'=='net8.0'" /></ItemGroup>
</Project>
"""
# A project that includes Lib and then holds a Choose whose When sets the framework it tests, and whose Otherwise,
# which MSBuild never enters, removes Lib.
CHOSEN_REMOVE_PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <ItemGroup><ProjectReference Include="..\\Lib\\Lib.csproj" /></ItemGroup>
  <Choose>
    <When Condition="'$(TargetFramework)'==''">
      <PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>
    </When>
    <Otherwise>
      <PropertyGroup><TargetFramework>net472</TargetFramework></PropertyGroup>
      <ItemGroup><ProjectReference Remove="..\\Lib\\Lib.csproj" /></ItemGroup>
    </Otherwise>
  </Choose>
</Project>
"""
# The same Otherwise after a Choose entered with net8.0, before a group that sets net472.
RESET_REMOVE_PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>
  <ItemGroup><ProjectReference Include="..\\Lib\\Lib.csproj" /></ItemGroup>
  <Choose>
    <When Condition="'$(TargetFramework)'=='net8.0'"><PropertyGroup><Chosen>true</Chosen></PropertyGroup></When>
    <Otherwise><ItemGroup><ProjectReference Remove="..\\Lib\\Lib.csproj" /></ItemGroup></Otherwise>
  </Choose>
  <PropertyGroup><TargetFramework>net472</TargetFramework></PropertyGroup>
</Project>
"""
# A project that includes Lib and then holds the common default Choose: its When tests an unset framework, sets one,
# and removes Lib, and its Otherwise references an assembly.
DEFAULT_CHOOSE_PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <ItemGroup><ProjectReference Include="..\\Lib\\Lib.csproj" /></ItemGroup>
  <Choose>
    <When Condition="'$(TargetFramework)'==''">
      <PropertyGroup><TargetFramework>net472</TargetFramework></PropertyGroup>
      <ItemGroup><ProjectReference Remove="..\\Lib\\Lib.csproj" /></ItemGroup>
    </When>
    <Otherwise><ItemGroup><Reference Include="Beacon.Imported" /></ItemGroup></Otherwise>
  </Choose>
</Project>
"""
# A Directory.Build.props that sets the framework, which MSBuild imports before the project body.
FRAMEWORK_BUILD_PROPS = "<Project><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>"
# A legacy project with a packages.config whose Removes the reader cannot evaluate: its Reference's is reported, and
# its PackageReference's is not, since the packages.config gives its packages.
CONFIG_REMOVE_PROJECT = """<Project ToolsVersion="15.0" xmlns="http://schemas.microsoft.com/developer/msbuild/2003">
  <PropertyGroup><TargetFrameworkVersion>v4.7.2</TargetFrameworkVersion></PropertyGroup>
  <ItemGroup>
    <Reference Include="Beacon.Classic" />
    <Reference Remove="Beacon.Classic" Condition="'$(Configuration)'=='Debug'" />
    <PackageReference Remove="Lantern.Json" Condition="'$(Configuration)'=='Debug'" />
  </ItemGroup>
</Project>
"""


class ConditionalItemTests(Fixture):
    def framework_items_solution(self, project: str = FRAMEWORK_ITEMS_PROJECT) -> None:
        self.write("src/Harbor.Api/Harbor.Api.csproj", project)
        self.write("src/Harbor.Legacy/Harbor.Legacy.csproj", LEGACY_PACKAGE_PROJECT)
        self.write("Harbor.sln", solution("src\\Harbor.Api\\Harbor.Api.csproj"))

    def test_a_conditional_reference_and_project_reference_hold_for_their_framework_only(self) -> None:
        self.framework_items_solution()
        self.write("src/Harbor.Api/obj/project.assets.json", json.dumps(FRAMEWORK_ITEMS_ASSETS))
        api, legacy = "src/Harbor.Api/Harbor.Api.csproj", "src/Harbor.Legacy/Harbor.Legacy.csproj"
        code, rows = self.run_main("where", "System.Web", "--root", str(self.root))
        self.assertEqual([[api, "net472", "System.Web", "framework", "-", "-"]], self.lines(rows, "WHERE"))
        self.assertEqual((0, []), (code, self.lines(rows, "UNREADABLE")))
        _, rows = self.run_main("where", "Harbor.Legacy", "--root", str(self.root))
        self.assertEqual([[api, "net472", "Harbor.Legacy", "project", "-", legacy]], self.lines(rows, "WHERE"))
        _, rows = self.run_main("why", "Legacy.Pkg", "--root", str(self.root))
        chain = "Harbor.Legacy (project) > Legacy.Pkg (v1.0.0)"
        self.assertEqual(
            [
                [api, "net472", "Legacy.Pkg", "graph", chain],
                [legacy, "-", "Legacy.Pkg", "graph", "Legacy.Pkg (v1.0.0)"],
            ],
            self.lines(rows, "PATH"),
        )
        # Kept as today: an unconditional reference holds for every framework.
        _, rows = self.run_main("why", "Quill.Http", "--root", str(self.root))
        self.assertEqual(
            [[api, "net8.0;net472", "Quill.Http", "graph", "Quill.Http (v1.2.0)"]], self.lines(rows, "PATH")
        )

    def test_a_restores_recorded_project_references_decide_and_an_unevaluated_reference_is_reported(self) -> None:
        # The restore ran at another path and recorded the project reference for net472 alone, so its condition,
        # which the reader cannot evaluate, is not needed; the Reference's is reported for each framework.
        debug = "'$(Configuration)'=='Debug'"
        project = FRAMEWORK_ITEMS_PROJECT.replace(
            "<ItemGroup Condition=\"'$(TargetFramework)' == 'net472'\">", f'<ItemGroup Condition="{debug}">'
        ).replace('<Reference Include="System.Web" />', '<Reference Include="Beacon.Debug" />')
        self.framework_items_solution(project)
        restore = {
            "projectPath": "D:\\old\\src\\Harbor.Api\\Harbor.Api.csproj",
            "frameworks": {
                "net8.0": {"projectReferences": {}},
                "net472": {"projectReferences": {"D:\\old\\src\\Harbor.Legacy\\Harbor.Legacy.csproj": {}}},
            },
        }
        assets = json.loads(json.dumps(FRAMEWORK_ITEMS_ASSETS))
        assets["project"]["restore"] = restore
        self.write("src/Harbor.Api/obj/project.assets.json", json.dumps(assets))
        api = "src/Harbor.Api/Harbor.Api.csproj"
        code, rows = self.run_main("why", "Legacy.Pkg", "--project", str(self.root / api), "--root", str(self.root))
        chain = "Harbor.Legacy (project) > Legacy.Pkg (v1.0.0)"
        self.assertEqual([[api, "net472", "Legacy.Pkg", "graph", chain]], self.lines(rows, "PATH"))
        self.assertEqual(
            [
                [
                    api,
                    f"the condition {debug} on Reference Beacon.Debug cannot be evaluated for {framework}, so it is "
                    "left out",
                ]
                for framework in ("net8.0", "net472")
            ],
            self.lines(rows, "UNREADABLE"),
        )
        self.assertEqual(1, code)
        # With no restore, every item counts whatever its condition, as before.
        (self.root / "src" / "Harbor.Api" / "obj" / "project.assets.json").unlink()
        code, rows = self.run_main("where", "Beacon.Debug", "--root", str(self.root))
        self.assertEqual([[api, "-", "Beacon.Debug", "framework", "-", "-"]], self.lines(rows, "WHERE"))
        self.assertEqual((0, []), (code, self.lines(rows, "UNREADABLE")))

    def test_a_central_version_holds_for_the_frameworks_its_condition_holds_for(self) -> None:
        self.write("Directory.Packages.props", FRAMEWORK_CENTRAL)
        self.write(
            "src/Harbor.Json/Harbor.Json.csproj",
            FRAMEWORK_ITEMS_PROJECT.replace('Include="Quill.Http" Version="1.2.0"', 'Include="Lantern.Json"'),
        )
        document = {"version": 3, "targets": {"net8.0": {}, "net472": {}}, "project": {}}
        self.write("src/Harbor.Json/obj/project.assets.json", json.dumps(document))
        self.write("src/Harbor.Legacy/Harbor.Legacy.csproj", LEGACY_PACKAGE_PROJECT)
        self.write("Harbor.sln", solution("src\\Harbor.Json\\Harbor.Json.csproj"))
        code, rows = self.run_main("why", "Lantern.Json", "--root", str(self.root))
        label = "src/Harbor.Json/Harbor.Json.csproj"
        self.assertEqual(
            [
                [label, "net8.0", "Lantern.Json", "graph", "Lantern.Json (v13.0.1)"],
                [label, "net472", "Lantern.Json", "graph", "Lantern.Json (v12.0.3)"],
            ],
            self.lines(rows, "PATH"),
        )
        self.assertEqual(
            [
                [
                    label,
                    "the condition '$(Configuration)'=='Debug' on the Update of PackageVersion Lantern.Json cannot be "
                    f"evaluated for {framework}, so the Update is not applied",
                ]
                for framework in ("net8.0", "net472")
            ],
            self.lines(rows, "UNREADABLE"),
        )
        self.assertEqual(1, code)

    def test_an_unevaluated_update_or_remove_says_what_it_left_and_a_targets_item_is_left_out(self) -> None:
        self.write("src/Harbor.Late/Harbor.Late.csproj", UNEVALUATED_PROJECT)
        document = {"version": 3, "targets": {"net8.0": {}}, "project": {}}
        self.write("src/Harbor.Late/obj/project.assets.json", json.dumps(document))
        self.write("Harbor.sln", solution("src\\Harbor.Late\\Harbor.Late.csproj"))
        label = "src/Harbor.Late/Harbor.Late.csproj"
        release = "'$(Configuration)'=='Release'"
        code, rows = self.run_main("why", "Quill.Http", "Lantern.Json", "Beacon.Late", "--root", str(self.root))
        self.assertEqual(
            [
                [
                    label,
                    "the PackageReference Beacon.Late inside Target AddLate is left out: MSBuild defines it only when "
                    "that target runs",
                ],
                [
                    label,
                    f"the condition {release} on the Update of PackageReference Quill.Http cannot be evaluated for "
                    "net8.0, so the Update is not applied",
                ],
                [
                    label,
                    f"the condition {release} on the Remove of PackageReference Lantern.Json cannot be evaluated "
                    "for net8.0, so it is not removed",
                ],
            ],
            self.lines(rows, "UNREADABLE"),
        )
        self.assertEqual(
            [
                [label, "net8.0", "Quill.Http", "graph", "Quill.Http (v1.2.0)"],
                [label, "net8.0", "Lantern.Json", "graph", "Lantern.Json (v12.0.3)"],
            ],
            self.lines(rows, "PATH"),
        )
        self.assertEqual(([["Beacon.Late"]], 1), (self.lines(rows, "MISSING"), code))

    def test_a_conditional_project_reference_remove_keeps_the_project_for_the_other_frameworks(self) -> None:
        # The issue's two projects, App removing Lib for net472 alone, read from the directory holding both.
        app, lib = "App/App.csproj", "Lib/Lib.csproj"
        self.write(app, REMOVING_PROJECT.format(REMOVE_CONDITION))
        self.write(lib, LIB_PROJECT)
        chain = [app, "-", "Lib.Pkg", "graph", "Lib (project) > Lib.Pkg (v1.0.0)"]
        own = [lib, "-", "Lib.Pkg", "graph", "Lib.Pkg (v1.0.0)"]
        code, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root))
        self.assertEqual((0, [chain, own], []), (code, self.lines(rows, "PATH"), self.lines(rows, "UNREADABLE")))
        # Listed alone, App still loads Lib as its reference, with no restore and with one: recorded for net8.0, or
        # not recorded, so each framework's conditions decide.
        self.write("Harbor.sln", solution("App\\App.csproj"))
        _, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root))
        self.assertEqual([chain, own], self.lines(rows, "PATH"))
        restore = {
            "projectPath": "D:\\old\\App\\App.csproj",
            "frameworks": {
                "net8.0": {"projectReferences": {"D:\\old\\Lib\\Lib.csproj": {}}},
                "net472": {"projectReferences": {}},
            },
        }
        for project in ({"restore": restore}, {}):
            with self.subTest(recorded=bool(project)):
                document = {"version": 3, "targets": {"net8.0": {}, "net472": {}}, "project": project}
                self.write("App/obj/project.assets.json", json.dumps(document))
                code, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root))
                self.assertEqual(
                    (0, [[app, "net8.0", *chain[2:]], own], []),
                    (code, self.lines(rows, "PATH"), self.lines(rows, "UNREADABLE")),
                )
        # A Remove whose condition the reader cannot evaluate is reported as not removed, and is not: the walk keeps
        # Lib for each framework.
        debug = "'$(Configuration)'=='Debug'"
        self.write(app, REMOVING_PROJECT.format(debug))
        code, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root))
        self.assertEqual([[app, "net8.0;net472", *chain[2:]], own], self.lines(rows, "PATH"))
        self.assertEqual(
            [
                [
                    app,
                    f"the condition {debug} on the Remove of ProjectReference Lib/Lib.csproj cannot be evaluated for "
                    f"{framework}, so it is not removed",
                ]
                for framework in ("net8.0", "net472")
            ],
            self.lines(rows, "UNREADABLE"),
        )
        self.assertEqual(1, code)
        # An unconditional Remove still removes the project everywhere, so App reaches nothing and Lib is not read.
        (self.root / "App" / "obj" / "project.assets.json").unlink()
        self.write(app, REMOVING_PROJECT.replace(' Condition="{0}"', ""))
        code, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root))
        self.assertEqual((0, [["Lib.Pkg"]]), (code, self.lines(rows, "MISSING")))
        self.assertEqual([[app, "sdk", "direct", "listed"]], self.lines(rows, "PROJECT"))

    def test_a_choose_that_sets_the_framework_it_tests_keeps_the_framework_its_when_chose(self) -> None:
        # The restore keys its target by the long name, which reads the project's conditions only through the short
        # name the project's Choose gives it.
        label = "App/App.csproj"
        self.write(label, CHOOSING_PROJECT)
        document = {"version": 3, "targets": {".NETCoreApp,Version=v8.0": {}}, "project": {}}
        self.write("App/obj/project.assets.json", json.dumps(document))
        code, rows = self.run_main("where", "Beacon.Modern", "--root", str(self.root))
        self.assertEqual([[label, "net8.0", "Beacon.Modern", "framework", "-", "-"]], self.lines(rows, "WHERE"))
        self.assertEqual((0, []), (code, self.lines(rows, "UNREADABLE")))

    def test_a_remove_in_a_branch_the_choose_did_not_choose_is_never_applied(self) -> None:
        # The issue's two projects: MSBuild enters App's Choose with the framework unset, so the When applies and the
        # Otherwise's Remove never does, with no restore and with one; nor when a later group sets the framework the
        # Choose's When did not test.
        app, lib = "App/App.csproj", "Lib/Lib.csproj"
        self.write(lib, LIB_PROJECT)
        own = [lib, "-", "Lib.Pkg", "graph", "Lib.Pkg (v1.0.0)"]
        for project, framework in ((CHOSEN_REMOVE_PROJECT, "net8.0"), (RESET_REMOVE_PROJECT, "net472")):
            with self.subTest(framework=framework):
                assets = self.root / "App" / "obj" / "project.assets.json"
                assets.unlink(missing_ok=True)
                self.write(app, project)
                chain = [app, "-", "Lib.Pkg", "graph", "Lib (project) > Lib.Pkg (v1.0.0)"]
                code, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root))
                self.assertEqual(
                    (0, [chain, own], []), (code, self.lines(rows, "PATH"), self.lines(rows, "UNREADABLE"))
                )
                document = {"version": 3, "targets": {framework: {}}, "project": {}}
                self.write("App/obj/project.assets.json", json.dumps(document))
                code, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root))
                self.assertEqual(
                    (0, [[app, framework, *chain[2:]], own], []),
                    (code, self.lines(rows, "PATH"), self.lines(rows, "UNREADABLE")),
                )

    def test_a_choose_reads_the_framework_a_directory_build_props_sets_before_the_project_body(self) -> None:
        # The issue's two projects: with no import, MSBuild enters App's Choose with the framework unset, so the When
        # applies and removes Lib, as before.
        app, lib = "App/App.csproj", "Lib/Lib.csproj"
        self.write(app, DEFAULT_CHOOSE_PROJECT)
        self.write(lib, LIB_PROJECT)
        own = [lib, "-", "Lib.Pkg", "graph", "Lib.Pkg (v1.0.0)"]
        code, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root))
        self.assertEqual((0, [own], []), (code, self.lines(rows, "PATH"), self.lines(rows, "UNREADABLE")))
        # MSBuild imports a Directory.Build.props above both before the project's body, so App's Choose is entered
        # with the framework it sets: the When fails, Lib is kept, and the Otherwise's Reference is added.
        self.write("Directory.Build.props", FRAMEWORK_BUILD_PROPS)
        code, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root))
        chain = [app, "-", "Lib.Pkg", "graph", "Lib (project) > Lib.Pkg (v1.0.0)"]
        self.assertEqual((0, [chain, own], []), (code, self.lines(rows, "PATH"), self.lines(rows, "UNREADABLE")))
        code, rows = self.run_main("where", "Beacon.Imported", "--root", str(self.root))
        self.assertEqual([[app, "-", "Beacon.Imported", "framework", "-", "-"]], self.lines(rows, "WHERE"))
        # With a restore of the framework the props file names, that framework's build holds the Reference too.
        document = {"version": 3, "targets": {"net8.0": {}}, "project": {}}
        self.write("App/obj/project.assets.json", json.dumps(document))
        code, rows = self.run_main("where", "Beacon.Imported", "--root", str(self.root))
        self.assertEqual([[app, "net8.0", "Beacon.Imported", "framework", "-", "-"]], self.lines(rows, "WHERE"))
        self.assertEqual((0, []), (code, self.lines(rows, "UNREADABLE")))

    def test_with_no_restore_a_remove_it_cannot_evaluate_is_reported_and_not_applied(self) -> None:
        # The issue's projects: App removes Lib under a condition the reader cannot evaluate, and a central
        # PackageVersion's Remove under one gives Lib.Pkg's version. With no restore, both are kept and reported for
        # the first framework each cannot be evaluated for, as with a restore.
        app, lib = "App/App.csproj", "Lib/Lib.csproj"
        debug = "'$(Configuration)'=='Debug'"
        self.write(app, REMOVING_PROJECT.format(debug))
        self.write(lib, LIB_PROJECT.replace(' Version="1.0.0"', ""))
        self.write(
            "Directory.Packages.props",
            '<Project><ItemGroup><PackageVersion Include="Lib.Pkg" Version="1.0.0" />'
            f'<PackageVersion Remove="Lib.Pkg" Condition="{debug}" /></ItemGroup></Project>',
        )
        code, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root))
        self.assertEqual(
            [
                [app, "-", "Lib.Pkg", "graph", "Lib (project) > Lib.Pkg (v1.0.0)"],
                [lib, "-", "Lib.Pkg", "graph", "Lib.Pkg (v1.0.0)"],
            ],
            self.lines(rows, "PATH"),
        )
        self.assertEqual(
            [
                [
                    app,
                    f"the condition {debug} on the Remove of ProjectReference Lib/Lib.csproj cannot be evaluated for "
                    "net8.0, so it is not removed",
                ],
                [
                    lib,
                    f"the condition {debug} on the Remove of PackageVersion Lib.Pkg cannot be evaluated for net8.0, "
                    "so it is not removed",
                ],
            ],
            sorted(self.lines(rows, "UNREADABLE")),
        )
        self.assertEqual(1, code)
        # A project whose packages.config gives its packages reports its Reference's Remove and not its
        # PackageReference's, which it does not read.
        label = "Classic/Classic.csproj"
        self.write(label, CONFIG_REMOVE_PROJECT)
        self.write("Classic/packages.config", '<?xml version="1.0"?><packages />')
        self.write("Harbor.sln", solution("Classic\\Classic.csproj"))
        code, rows = self.run_main("where", "Beacon.Classic", "--root", str(self.root))
        self.assertEqual([[label, "-", "Beacon.Classic", "framework", "-", "-"]], self.lines(rows, "WHERE"))
        self.assertEqual(
            [
                [
                    label,
                    f"the condition {debug} on the Remove of Reference Beacon.Classic cannot be evaluated for net472, "
                    "so it is not removed",
                ]
            ],
            self.lines(rows, "UNREADABLE"),
        )
        self.assertEqual(1, code)

    def test_a_when_without_a_condition_and_a_framework_of_thousands_of_digits_cost_only_their_own_facts(
        self,
    ) -> None:
        root = self.mixed_solution()
        self.write(
            "src/Harbor.Tests/Harbor.Tests.csproj",
            '<Project Sdk="Microsoft.NET.Sdk"><Choose><When><ItemGroup><PackageReference Include="Alpha.Pkg" '
            'Version="1.0.0" /></ItemGroup></When></Choose></Project>',
        )
        long_name = ".NETCoreApp,Version=v" + "9" * 5000
        assets = json.loads(json.dumps(CORE_ASSETS))
        assets["targets"][long_name] = {}
        self.write("src/Harbor.Core/obj/project.assets.json", json.dumps(assets))
        code, rows = self.run_main("why", "Quill.Http", "--root", str(root))
        self.assertEqual(
            [
                [
                    "src/Harbor.Tests/Harbor.Tests.csproj",
                    "a When has no Condition, which MSBuild refuses, so the file does not evaluate",
                ]
            ],
            self.lines(rows, "UNREADABLE"),
        )
        # The restore's target of a name no project names keeps the name it was written with.
        core = [row for row in self.lines(rows, "PATH") if row[0] == "src/Harbor.Core/Harbor.Core.csproj"]
        self.assertEqual([["net8.0", long_name]], [row[1].split(";") for row in core])
        self.assertEqual((1, "SUMMARY"), (code, rows[-1][0]))


class GraphNarrowingTests(Fixture):
    def test_graph_narrowed_to_a_project_holds_it_and_the_projects_it_reaches(self) -> None:
        root = self.mixed_solution()
        target = self.root / "out" / "graph.mmd"
        tests = str(self.root / "src" / "Harbor.Tests" / "Harbor.Tests.csproj")
        code, rows = self.run_main("graph", "--project", tests, "--output", str(target), "--root", str(root))
        self.assertEqual(0, code)
        text = target.read_text(encoding="utf-8")
        self.assertIn('["src/Harbor.Tests/Harbor.Tests.csproj"]:::project', text)
        self.assertIn('["src/Harbor.Core/Harbor.Core.csproj"]:::project', text)
        self.assertIn('["Quill.Http 1.2.0"]:::package', text)
        self.assertNotIn("Harbor.Web", text)
        self.assertNotIn("System.Web", text)
        code, rows = self.run_main("graph", "--project", str(self.root / "nowhere.csproj"), "--root", str(root))
        self.assertEqual(1, code)
        self.assertIn("is not a project of", rows[-1][0])


class EntryPointTests(Fixture):
    def run_script(self, *arguments: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), *arguments],
            capture_output=True,
            cwd=self.root,
            env={**os.environ, **(env or {})},
            check=False,
        )

    def test_the_program_defaults_to_the_current_directory_and_prints_utf8(self) -> None:
        self.mixed_solution()
        self.write("src/Harbor.Web/Harbor.Web.csproj", WEB_PROJECT.replace("System.Web", "Caf\u00e9.Web"))
        result = self.run_script("where", "Caf\u00e9.Web", env={"PYTHONIOENCODING": "cp1252"})
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("WHERE\tsrc/Harbor.Web/Harbor.Web.csproj\t-\tCaf\u00e9.Web\tframework".encode(), result.stdout)

    def test_usage_errors_exit_2_and_a_bad_root_prints_failed_and_exits_1(self) -> None:
        result = self.run_script("why")
        self.assertEqual(2, result.returncode)
        self.assertIn(b"at least one name", result.stderr)
        result = self.run_script("why", "--all", "Lantern.Json", "--project", "x.csproj")
        self.assertEqual(2, result.returncode)
        result = self.run_script("why", "Lantern.Json", "--root", str(self.root / "missing"))
        self.assertEqual(1, result.returncode)
        self.assertTrue(result.stdout.rstrip().endswith(b"missing is missing"), result.stdout)
        # Something that is neither a file nor a folder, as a pipe, is named so, never as missing.
        real_stat = Path.stat
        pipe = os.stat_result((0o010644, 0, 0, 1, 0, 0, 0, 0, 0, 0))
        odd = (self.root / "odd").resolve()

        def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            return pipe if path == odd else real_stat(path, follow_symlinks=follow_symlinks)

        with (
            mock.patch.object(Path, "stat", stat),
            self.assertRaisesRegex(dependency_graph.Failed, "odd is not a folder$"),
        ):
            dependency_graph.resolve_root(odd, [])


class SkillContractTests(unittest.TestCase):
    def test_skill_md_names_every_line_the_script_prints(self) -> None:
        # Each label is the first argument of an `out.line` call, a literal; SKILL.md names it in a code span.
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        labels = {
            call.args[0].value
            for call in ast.walk(tree)
            if isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr == "line"
            and call.args
            and isinstance(call.args[0], ast.Constant)
            and isinstance(call.args[0].value, str)
        }
        self.assertLessEqual({"PATH", "TRUNCATED", "REACHES", "WHERE", "WROTE", "SUMMARY"}, labels)
        skill = (SCRIPT.parents[1] / "SKILL.md").read_text(encoding="utf-8")
        self.assertEqual([], sorted(label for label in labels if f"`{label}" not in skill))

    def test_the_usage_line_shows_every_query_and_option_the_script_takes(self) -> None:
        # It once showed neither --root nor graph's two options.
        usage = frontmatter.read(SCRIPT.parents[1] / "SKILL.md").string("argument-hint") or ""
        queries = next(
            action.choices
            for action in dependency_graph.parser()._actions
            if isinstance(action, argparse._SubParsersAction)
        )
        options = {
            option
            for query in queries.values()
            for action in query._actions
            for option in action.option_strings
            if option.startswith("--") and option != "--help"
        }
        self.assertEqual(options, set(re.findall(r"--[a-z]+", usage)))
        self.assertEqual(set(queries), set(re.findall(r"(?:\(|\| )([a-z]{3,})(?= |\))", usage)))

    def test_skill_md_handles_each_reason_an_sdk_not_asked_line_ends_with(self) -> None:
        # Each ending the script prints is named in SKILL.md with what to do: one names a query that does not ask the
        # SDK, one that ask_sdk.py already ran without dotnet, which must not be offered again, and the rest what
        # ask_sdk.py would do.
        endings = {
            dependency_graph.NOT_ASKED_HERE: "the SDK is asked only by why <name>",
            dependency_graph.UNNAMED_HERE: "the SDK is asked only by why <name>",
            dependency_graph.NO_DOTNET: "ask_sdk.py ran, but dotnet is not installed",
            dependency_graph.ASK_SDK_ADVICE: "rerun the query through ask_sdk.py",
        }
        self.assertEqual([], [lead for ending, lead in endings.items() if not ending.startswith(f"; {lead}")])
        skill = (SCRIPT.parents[1] / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn(
            "A reason ending `ask_sdk.py ran, but dotnet is not installed` means the query already ran through "
            "`ask_sdk.py` and found no `dotnet`, so the SDK could not be asked: report that dotnet is not installed, "
            "and do not offer `ask_sdk.py` again.",
            skill,
        )
        self.assertIn("A reason holding `the SDK is asked only by why <name>`", skill)
        self.assertEqual(
            "; the SDK is asked only by why <name> run through ask_sdk.py, about the projects that query starts from, "
            "so this answer stands on what the walk read for the project, whose path {why}, so no --project can name "
            "it as printed",
            dependency_graph.UNNAMED_HERE,
        )
        self.assertIn("unless the reason ends `no --project can name it as printed`", skill)
        self.assertIn("Otherwise the reason ends with what `ask_sdk.py` would do", skill)

    def test_skill_md_suggests_no_restore_for_a_project_an_sdk_line_names(self) -> None:
        # The SDK is asked only about a project whose assets file the walk cannot place or read, so a project an
        # SDK_FAILED line names reads `direct` though its restore may exist, with or without an UNREADABLE line.
        skill = (SCRIPT.parents[1] / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("suggest a restore, unless an `SDK_NOT_ASKED` or `SDK_FAILED` line names the project", skill)


class UnreadableSolutionTests(Fixture):
    def test_a_solution_the_system_refuses_to_read_is_reported_unreadable_and_the_run_goes_on(self) -> None:
        root = self.mixed_solution()
        refused = PermissionError(13, "Permission denied", str(root))
        with mock.patch.object(Path, "open", side_effect=refused):
            code, rows = self.run_main("why", "Lantern.Json", "--root", str(root))
        self.assertEqual(1, code)
        self.assertEqual([["Harbor.sln", "Permission denied"]], self.lines(rows, "UNREADABLE"))
        self.assertEqual([], self.lines(rows, "PROJECT"))
        self.assertFalse(any(row[0].startswith("FAILED") for row in rows), rows)
        self.assertEqual("SUMMARY", rows[-1][0])


class FailedSdkHeadingTests(Fixture):
    def test_a_no_dependency_heading_then_a_nonzero_exit_is_a_failed_run_through_why(self) -> None:
        # The heading parses as a whole answer, that the project does not depend on the package, so a reader that
        # failed only a partial tree would take it and print no SDK_FAILED line.
        root = self.mixed_solution()
        self.unplace_assets(self.root / "src" / "Harbor.Core" / "Harbor.Core.csproj")
        services = Services(
            run=lambda arguments, timeout, folder: Completed(1, SDK_ABSENT_TEXT.format(name="Lantern.Json")),
            which=self.with_dotnet.which,
        )
        code, rows = self.run_main("why", "Lantern.Json", "--root", str(root), "--ask-sdk", services=services)
        self.assertEqual(0, code)
        self.assertEqual(
            [
                [
                    "src/Harbor.Core/Harbor.Core.csproj",
                    "Lantern.Json",
                    "dotnet nuget why exited with code 1 after printing part of an answer",
                ]
            ],
            self.lines(rows, "SDK_FAILED"),
        )
        # The walk answers the project as it would without the SDK.
        _, walked = self.run_main("why", "Lantern.Json", "--root", str(root))
        self.assertEqual(self.lines(walked, "PATH"), self.lines(rows, "PATH"))


# A project outside the examined tree whose package only reading it would find.
OUTSIDE_PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>
  <ItemGroup><PackageReference Include="Outside.Pkg" Version="1.0.0" /></ItemGroup>
</Project>
"""
# Paths in the forms the reader refuses whatever the tree, as a project file writes them: a network share, under a
# host that never resolves, with either separator, and a device.
NETWORK_REFERENCE = "\\\\example.invalid\\share\\Remote\\Remote.csproj"
NETWORK_SLASHES = "//example.invalid/share/Other/Other.csproj"
DEVICE_REFERENCE = "\\\\?\\C:\\Device\\Device.csproj"
SHARE_REASON = "the path names a network share, which the reader does not open, so no host is contacted"
DEVICE_REASON = "the path names a device, which the reader does not open"
# The Path methods that reach the file system, which no refused path may meet, and the script's own resolution of a
# path, path_containment's resolved_path, which reaches it too.
FILE_SYSTEM_METHODS = ("stat", "exists", "is_file", "is_dir", "open", "resolve", "iterdir", "read_bytes", "read_text")
# A checkout marker no folder above the temporary directory holds, so a stray one there cannot widen the tree.
TEST_MARKER = ".dotnet-dependencies-test-checkout"


# A project taking Lib.Pkg's version from a Directory.Packages.props, and one such file at a repository's top.
CENTRALLY_VERSIONED_APP = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>
  <ItemGroup><PackageReference Include="Lib.Pkg" /></ItemGroup>
</Project>
"""
TOP_CENTRAL = """<Project>
  <PropertyGroup><ManagePackageVersionsCentrally>true</ManagePackageVersionsCentrally></PropertyGroup>
  <ItemGroup><PackageVersion Include="Lib.Pkg" Version="2.0.0" /></ItemGroup>
</Project>
"""


QUILL_NUSPEC = "<package><metadata><id>Quill.Http</id><version>1.2.0</version></metadata></package>\n"
# A project importing a file beside it and one it finds above it, with an item that holds where a marker exists.
LINKED_IMPORTS_PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <Import Project="Shared.props" />
  <Import Project="$([MSBuild]::GetPathOfFileAbove('Above.props', '$(MSBuildThisFileDirectory)../'))" />
  <PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>
  <ItemGroup Condition="Exists('Linked/marker')"><PackageReference Include="Quill.Extra" Version="1.0.0" /></ItemGroup>
</Project>
"""


def referencing(*paths: str) -> str:
    items = "".join(f'<ProjectReference Include="{path}" />' for path in paths)
    return LIB_PROJECT.replace("</Project>", f"<ItemGroup>{items}</ItemGroup></Project>")


def recording(method: Callable[..., object], touched: list[str]) -> Callable[..., object]:
    """`method`, a Path method or a function given a path first, recording in `touched` each path it is called on."""

    def spy(path: Path, *args: object, **kwargs: object) -> object:
        touched.append(str(path).replace("\\", "/"))
        return method(path, *args, **kwargs)

    return spy


class RecordedEntry:
    """A listed entry whose metadata calls are recorded in `touched` with whether each follows a link."""

    def __init__(self, entry: os.DirEntry[str], touched: list[tuple[str, bool]]) -> None:
        self.entry, self.touched, self.name, self.path = entry, touched, entry.name, entry.path

    def __fspath__(self) -> str:
        return self.path

    def stat(self, *, follow_symlinks: bool = True) -> os.stat_result:
        self.touched.append((self.path, follow_symlinks))
        return self.entry.stat(follow_symlinks=follow_symlinks)

    def is_dir(self, *, follow_symlinks: bool = True) -> bool:
        self.touched.append((self.path, follow_symlinks))
        return self.entry.is_dir(follow_symlinks=follow_symlinks)

    def is_file(self, *, follow_symlinks: bool = True) -> bool:
        self.touched.append((self.path, follow_symlinks))
        return self.entry.is_file(follow_symlinks=follow_symlinks)

    def is_symlink(self) -> bool:
        self.touched.append((self.path, False))
        return self.entry.is_symlink()

    def is_junction(self) -> bool:
        self.touched.append((self.path, False))
        return self.entry.is_junction()

    def inode(self) -> int:
        return self.entry.inode()


class RecordedListing:
    """A listing `os.scandir` gives, used with `with` or alone, whose entries are `RecordedEntry`s."""

    def __init__(self, listing: Any, touched: list[tuple[str, bool]]) -> None:
        self.listing, self.touched = listing, touched

    def __enter__(self) -> RecordedListing:
        return self

    def __exit__(self, *details: object) -> None:
        self.listing.close()

    def __iter__(self) -> Iterator[RecordedEntry]:
        return (RecordedEntry(entry, self.touched) for entry in self.listing)

    def close(self) -> None:
        self.listing.close()


def touched_name(path: object) -> str:
    return os.fsdecode(path) if isinstance(path, (str, os.PathLike)) else str(path)


@contextlib.contextmanager
def recording_follows(touched: list[tuple[str, bool]]) -> Iterator[None]:
    """Record in `touched` each path the file system is reached with, and whether the call follows a link there: each
    Path method of FILE_SYSTEM_METHODS, `os.stat`, `os.lstat`, `os.scandir` and each metadata call of an entry it lists,
    `os.readlink`, `os.open`, and `open`. A call given `follow_symlinks=False`, `os.lstat`, `os.readlink`, an entry's
    `is_symlink`, and an `os.open` with `O_NOFOLLOW` do not follow."""
    real_scandir, real_open, real_os_open = os.scandir, io.open, os.open

    def spy(method: Callable[..., object], follows: bool) -> Callable[..., object]:
        def call(path: object = ".", *args: object, **kwargs: object) -> object:
            touched.append((touched_name(path), follows and kwargs.get("follow_symlinks", True) is not False))
            return method(path, *args, **kwargs)

        return call

    def scandir(path: Any = ".") -> RecordedListing:
        touched.append((touched_name(path), True))
        return RecordedListing(real_scandir(path), touched)

    def os_open(path: Any, flags: int, *rest: Any, **options: Any) -> int:
        touched.append((touched_name(path), not flags & getattr(os, "O_NOFOLLOW", 0)))
        return real_os_open(path, flags, *rest, **options)

    def opened(file: Any, *rest: Any, **options: Any) -> Any:
        if isinstance(file, (str, os.PathLike)):
            touched.append((touched_name(file), True))
        return real_open(file, *rest, **options)

    with contextlib.ExitStack() as stack:
        for name in FILE_SYSTEM_METHODS:
            stack.enter_context(mock.patch.object(Path, name, spy(getattr(Path, name), True)))
        stack.enter_context(mock.patch.object(os, "stat", spy(os.stat, True)))
        stack.enter_context(mock.patch.object(os, "lstat", spy(os.lstat, False)))
        stack.enter_context(mock.patch.object(os, "readlink", spy(os.readlink, False)))
        stack.enter_context(mock.patch.object(os, "scandir", scandir))
        stack.enter_context(mock.patch.object(os, "open", os_open))
        stack.enter_context(mock.patch.object(io, "open", opened))
        stack.enter_context(mock.patch("builtins.open", opened))
        yield


def followed_through(touched: Iterable[tuple[str, bool]], links: Iterable[Path], outside: Path) -> list[str]:
    """The touched paths a call reached through one of `links`, following it or reaching anything below it, or reached
    in `outside` or below it, which only a call through a link could reach: any call below it, and a stat or listing of
    the folder itself."""
    chosen = list(links)

    def through(path: Path, follows: bool) -> bool:
        # The outside folder's own lstat is the case probe's of the folder holding the tree; a stat or listing of it,
        # or anything below it, reaches outside.
        if path.is_relative_to(outside) and (follows or path != outside):
            return True
        return any((path == link and follows) or (path != link and path.is_relative_to(link)) for link in chosen)

    return [path for path, follows in touched if through(Path(path), follows)]


def refused_reached(touched: Iterable[str]) -> list[str]:
    """The touched paths that are refused ones: outside the fixture's tree, or a share or a device."""
    return [path for path in touched if "/outside/" in path or "example.invalid" in path or path.startswith("//")]


class PathBoundTests(Fixture):
    """Every path a file names stays inside the examined tree, and every read is of a regular file within the bound."""

    @override
    def setUp(self) -> None:
        super().setUp()
        marker = mock.patch.object(msbuild_reader, "CHECKOUT_MARKER", TEST_MARKER)
        marker.start()
        self.addCleanup(marker.stop)

    def touching(self, *arguments: str) -> tuple[int, list[list[str]], list[str]]:
        """Run the script, recording every path a Path method, or the script's resolved_path, reached the file system
        with."""
        touched: list[str] = []
        with contextlib.ExitStack() as stack:
            for name in FILE_SYSTEM_METHODS:
                stack.enter_context(mock.patch.object(Path, name, recording(getattr(Path, name), touched)))
            resolving = recording(path_containment.resolved_path, touched)
            stack.enter_context(mock.patch("dependency_graph.resolved_path", resolving))
            code, rows = self.run_main(*arguments)
        return code, rows, touched

    def linked_out(self, link: Path, target: str) -> Path:
        """A symbolic link at `link` to `target` below the fixture's outside folder, made with its folder."""
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(self.root / "outside" / target)
        return link

    def outside_reason(self, link: Path, target: str, tree: Path) -> str:
        return (
            f"{link.as_posix()} is a link to {(self.root / 'outside' / target).as_posix()}, outside the examined tree "
            f"{tree.as_posix()}, which the reader does not follow"
        )

    @LINKABLE
    def test_a_file_linking_outside_the_tree_is_reported_and_never_stat_listed_or_read_through_the_link(self) -> None:
        """A project the search finds, the central versions it imports, its restore, its config, a packages.config,
        a nuspec in the packages folder, and a packages folder, a package folder, and a package's lib folder, each a
        link outside the tree, is reported naming the link, a project whose link's `..` climbs out after a second link
        naming the first, and no stat, open, readlink, or listing reaches through it, nor through a folder link the
        search lists, one named like a folder it skips, or the checkout's marker: the recorder sees os-level calls, a
        listed entry's metadata calls, and opens, as well as Path methods."""
        repo = self.root / "repo"
        self.write("outside/F.csproj", OUTSIDE_PROJECT)
        self.write("outside/Directory.Packages.props", TOP_CENTRAL)
        self.write("outside/project.assets.json", json.dumps(CORE_ASSETS))
        self.write("outside/web.config", WEB_CONFIG)
        self.write("outside/packages.config", WEB_PACKAGES)
        self.write("outside/Lantern.Core.nuspec", CORE_NUSPEC)
        self.write("repo/App/App.csproj", CENTRALLY_VERSIONED_APP)
        self.write("repo/Web/Web.csproj", WEB_PROJECT)
        self.write("repo/Old/Old.csproj", WEB_PROJECT)
        self.write("repo/Old/packages.config", WEB_PACKAGES)
        self.write("repo/Sub/Other/Other.csproj", WEB_PROJECT)
        self.write("repo/Sub/Other/packages.config", WEB_PACKAGES)
        self.write("outside/pkgs/Lantern.Core.2.0.0/Lantern.Core.nuspec", CORE_NUSPEC)
        self.write("outside/json/Lantern.Json.nuspec", JSON_NUSPEC)
        self.write("outside/dir/In/In.csproj", OUTSIDE_PROJECT)
        self.write("outside/lib/net45/Quill.Http.dll", "")
        self.write("repo/packages/Quill.Http.1.2.0/Quill.Http.nuspec", QUILL_NUSPEC)
        self.write("repo/Lib/Lib.csproj", LIB_PROJECT)
        (repo / "x" / "y").mkdir(parents=True)
        (repo / "D2").symlink_to(repo / "x" / "y", target_is_directory=True)
        (repo / "V.csproj").symlink_to("D2/../../../outside/F.csproj")
        folders = {
            "Sub/packages": repo / "Sub" / "packages",
            "packages/Lantern.Json.13.0.1": repo / "packages" / "Lantern.Json.13.0.1",
            "packages/Quill.Http.1.2.0/lib": repo / "packages" / "Quill.Http.1.2.0" / "lib",
            "Lib/obj/project.assets.json": repo / "Lib" / "obj",
        }
        for name in ("Ref", ".git"):
            link_folder(self.root / "outside" / "dir", repo / name)
            self.addCleanup(remove_link, repo / name)
        for link, target in zip(folders.values(), ("pkgs", "json", "lib", "dir"), strict=True):
            link.parent.mkdir(parents=True, exist_ok=True)
            link_folder(self.root / "outside" / target, link)
            self.addCleanup(remove_link, link)
        links = {
            "F.csproj": self.linked_out(repo / "F.csproj", "F.csproj"),
            "Directory.Packages.props": self.linked_out(repo / "Directory.Packages.props", "Directory.Packages.props"),
            "App/obj/project.assets.json": self.linked_out(repo / "App/obj/project.assets.json", "project.assets.json"),
            "App/web.config": self.linked_out(repo / "App/web.config", "web.config"),
            "Web/packages.config": self.linked_out(repo / "Web/packages.config", "packages.config"),
            "packages/Lantern.Core.2.0.0/Lantern.Core.nuspec": self.linked_out(
                repo / "packages/Lantern.Core.2.0.0/Lantern.Core.nuspec", "Lantern.Core.nuspec"
            ),
        }
        touched: list[tuple[str, bool]] = []
        with recording_follows(touched):
            code, rows = self.run_main("conflicts", "--root", str(repo))
        self.assertEqual(1, code)
        # The search for the central versions stops at the link, as MSBuild's stops at any file there, and reports it.
        links |= folders
        expected = {label: self.outside_reason(link, link.readlink().name, repo) for label, link in links.items()}
        climb = f"{(repo / 'V.csproj').as_posix()} is a link to D2/../../../outside/F.csproj, outside the examined tree"
        expected["V.csproj"] = f"{climb} {repo.as_posix()}, {NOT_FOLLOWED}"
        unreadable = self.lines(rows, "UNREADABLE")
        read = [(file, reason) for file, reason in unreadable if file in expected and reason != LINK_OUT_REASON]
        self.assertEqual(sorted(expected.items()), sorted(read))
        # The search follows no link it lists out of the tree, not even to tell a folder from a file, so each such
        # link but a .csproj, which the read refuses, is reported as one it does not follow.
        searched = sorted(file for file, reason in unreadable if reason == LINK_OUT_REASON)
        self.assertEqual(["App/web.config", "Directory.Packages.props", "Ref", "Web/packages.config"], searched)
        self.assertIn(["F.csproj", "legacy", "direct", "listed"], self.lines(rows, "PROJECT"))
        every_link = [*links.values(), repo / "V.csproj", repo / "Ref", repo / ".git"]
        self.assertEqual([], followed_through(touched, every_link, self.root / "outside"))

    @LINKABLE
    def test_an_import_a_file_above_or_an_exists_through_a_link_outside_the_tree_is_reported_never_reached(
        self,
    ) -> None:
        """An Import of a link to a file outside the tree, a search above the project that meets one, and an Exists()
        below a folder link leading outside are each reported naming the link and left unsettled, never stat."""
        repo = self.root / "repo"
        self.write("outside/Shared.props", TOP_CENTRAL)
        self.write("outside/Above.props", TOP_CENTRAL)
        self.write("outside/marker", "")
        self.write("repo/App/App.csproj", LINKED_IMPORTS_PROJECT)
        shared = self.linked_out(repo / "App" / "Shared.props", "Shared.props")
        above = self.linked_out(repo / "Above.props", "Above.props")
        linked = repo / "App" / "Linked"
        link_folder(self.root / "outside", linked)
        self.addCleanup(remove_link, linked)
        touched: list[tuple[str, bool]] = []
        with recording_follows(touched):
            code, rows = self.run_main("conflicts", "--root", str(repo))
        self.assertEqual(1, code)
        unreadable = self.lines(rows, "UNREADABLE")
        imported = self.outside_reason(shared, "Shared.props", repo)
        reason = f"the Import of Shared.props is not read: {imported}, so every property is unsettled after it"
        self.assertIn(["App/App.csproj", reason], unreadable)
        self.assertIn(["Above.props", self.outside_reason(above, "Above.props", repo)], unreadable)
        exists = f"{linked.as_posix()} is a link to {(self.root / 'outside').as_posix()}, outside the examined tree"
        self.assertIn(["App/Linked/marker", f"{exists} {repo.as_posix()}, {NOT_FOLLOWED}"], unreadable)
        self.assertEqual([], followed_through(touched, [shared, above, linked], self.root / "outside"))

    @LINKABLE
    def test_a_project_named_that_links_outside_the_tree_is_never_stat_or_read_through_the_link(self) -> None:
        """--project naming a link the search found narrows to it, reported and unread; one in a hidden folder the
        search prunes fails naming that folder, as `unsearched` judges the file's own metadata and never stats
        through it."""
        repo = self.root / "repo"
        self.write("repo/App/App.csproj", LIB_PROJECT)
        self.write("outside/F.csproj", OUTSIDE_PROJECT)
        found = self.linked_out(repo / "F.csproj", "F.csproj")
        hidden = self.linked_out(repo / ".cache" / "F.csproj", "F.csproj")
        touched: list[tuple[str, bool]] = []
        with recording_follows(touched):
            code, rows = self.run_main("why", "Outside.Pkg", "--root", str(repo), "--project", str(found))
        self.assertEqual(
            (1, "SUMMARY", [["F.csproj", self.outside_reason(found, "F.csproj", repo)]], [["Outside.Pkg"]]),
            (code, rows[-1][0], self.lines(rows, "UNREADABLE"), self.lines(rows, "MISSING")),
        )
        self.assertEqual([], followed_through(touched, [found, hidden], self.root / "outside"))
        touched.clear()
        with recording_follows(touched):
            code, rows = self.run_main("why", "Outside.Pkg", "--root", str(repo), "--project", str(hidden))
        reason = "the folder is hidden, its name starting with a dot, which the search prunes"
        self.assertEqual(
            (
                1,
                f"FAILED {hidden} lies in {repo / '.cache'}, which the search for projects under {repo} does not "
                f"enter: {reason}; pass --root at its solution or its folder",
            ),
            (code, rows[-1][0]),
        )
        self.assertIn((str(hidden), False), touched)
        self.assertEqual([], followed_through(touched, [found, hidden], self.root / "outside"))

    @LINKABLE
    def test_a_root_solution_that_links_outside_the_tree_fails_and_is_never_stat_or_read(self) -> None:
        # The solution chooses every project the run reads, so one a link leads outside the checkout, found in the root
        # folder or named by --root, fails naming the link before it is stat, resolved, or read.
        repo = self.root / "repo"
        self.write("repo/Lib/Lib.csproj", LIB_PROJECT)
        self.write("outside/O.sln", solution("E\\E.csproj"))
        self.write("outside/E/E.csproj", OUTSIDE_PROJECT)
        link = self.linked_out(repo / "X.sln", "O.sln")
        reason = self.outside_reason(link, "O.sln", repo)
        for root in (repo, link):
            with self.subTest(root=root.name):
                touched: list[tuple[str, bool]] = []
                with recording_follows(touched):
                    code, rows = self.run_main("why", "Outside.Pkg", "--root", str(root))
                self.assertEqual((1, [f"FAILED {link} cannot be examined: {reason}"]), (code, rows[-1]))
                self.assertEqual([], followed_through(touched, [link], self.root / "outside"))

    def test_a_project_named_with_a_dot_dot_after_a_link_outside_the_tree_is_never_resolved_through_it(self) -> None:
        # The system takes Linked/Sub/.. outside the tree, so the project it names is no project of the root, and
        # neither the part up to the `..` nor the whole path is resolved through the link to learn so.
        repo = self.root / "repo"
        self.write("repo/App/App.csproj", LIB_PROJECT)
        self.write("outside/Sub/keep.txt", "")
        self.write("outside/Other/Other.csproj", OUTSIDE_PROJECT)
        linked = repo / "Linked"
        link_folder(self.root / "outside", linked)
        self.addCleanup(remove_link, linked)
        named = repo / "Linked" / "Sub" / ".." / "Other" / "Other.csproj"
        touched: list[tuple[str, bool]] = []
        with recording_follows(touched):
            code, rows = self.run_main("why", "Outside.Pkg", "--root", str(repo), "--project", str(named))
        self.assertEqual((1, f"FAILED {named} is not a project of {repo}"), (code, rows[-1][0]))
        self.assertEqual([], followed_through(touched, [linked], self.root / "outside"))

    def test_a_project_named_through_a_link_outside_is_never_resolved_through_it_when_the_root_lies_below_the_tree(
        self,
    ) -> None:
        # With the root below the checkout, the look for the root among the path's leading folders passes the tree;
        # a folder there that a link leads out of it ends the look before it is resolved, for a searched root, a
        # solution in a subfolder, and a searched root holding no project.
        repo = self.root / "repo"
        (repo / TEST_MARKER).mkdir(parents=True)
        self.write("repo/App/App.csproj", LIB_PROJECT)
        self.write("repo/src/App.sln", solution("..\\App\\App.csproj"))
        (repo / "Empty").mkdir()
        self.write("outside/Other/Other.csproj", OUTSIDE_PROJECT)
        linked = repo / "Linked"
        link_folder(self.root / "outside", linked)
        self.addCleanup(remove_link, linked)
        named = linked / "Other" / "Other.csproj"
        for root in (repo / "App", repo / "src" / "App.sln", repo / "Empty"):
            with self.subTest(root=root.name):
                touched: list[tuple[str, bool]] = []
                with recording_follows(touched):
                    code, rows = self.run_main("why", "Lib.Pkg", "--root", str(root), "--project", str(named))
                self.assertEqual(1, code)
                # No project of the root, or none found under it, as the run would say for any path outside it.
                self.assertTrue(rows[-1][0].startswith("FAILED "), rows[-1][0])
                self.assertEqual([], followed_through(touched, [linked], self.root / "outside"))

    @LINKABLE
    def test_a_searched_project_whose_absolute_target_passes_through_a_second_outside_link_is_never_read(self) -> None:
        # Sub/A.csproj names .h/B.csproj from the tree's top, and that link leads outside: the project is reported
        # naming it, unread, and nothing outside is reached.
        repo = self.root / "repo"
        self.write("repo/App/App.csproj", LIB_PROJECT)
        self.write("outside/F.csproj", OUTSIDE_PROJECT)
        (repo / "Sub").mkdir()
        second = self.linked_out(repo / ".h" / "B.csproj", "F.csproj")
        (repo / "Sub" / "A.csproj").symlink_to(second)
        touched: list[tuple[str, bool]] = []
        with recording_follows(touched):
            code, rows = self.run_main("why", "Out.Pkg", "--root", str(repo))
        self.assertEqual(1, code)
        self.assertIn(["Sub/A.csproj", self.outside_reason(second, "F.csproj", repo)], self.lines(rows, "UNREADABLE"))
        self.assertEqual([], self.lines(rows, "PATH"))
        self.assertEqual([], followed_through(touched, [second], self.root / "outside"))

    def test_a_project_named_outside_the_tree_is_no_project_of_it_and_never_resolved_in_full(self) -> None:
        # Only the folders leading to it are resolved, to learn whether one is the root through a link above it; the
        # file itself is never stat, nor its folder listed to learn its case rule.
        repo = self.root / "repo"
        self.write("repo/App/App.csproj", LIB_PROJECT)
        named = self.write("outside/Other/Other.csproj", OUTSIDE_PROJECT)
        touched: list[tuple[str, bool]] = []
        with recording_follows(touched):
            code, rows = self.run_main("why", "Outside.Pkg", "--root", str(repo), "--project", str(named))
        self.assertEqual((1, f"FAILED {named} is not a project of {repo}"), (code, rows[-1][0]))
        reached = {Path(path) for path, _ in touched}
        self.assertNotIn(named, reached)
        self.assertNotIn((str(named.parent), True), touched)

    def test_a_solution_entry_through_a_folder_link_outside_the_tree_is_reported_and_never_reached(self) -> None:
        # The entry is never stat to see whether it is there, which would reach through the link, so it is reported
        # naming the link whether or not the file is there.
        repo = self.root / "repo"
        self.write("repo/Lib/Lib.csproj", LIB_PROJECT)
        self.write("outside/E/E.csproj", OUTSIDE_PROJECT)
        link_folder(self.root / "outside", repo / "Linked")
        self.addCleanup(remove_link, repo / "Linked")
        self.write("repo/Repo.sln", solution("Lib\\Lib.csproj", "Linked\\E\\E.csproj", "Linked\\Gone\\Gone.csproj"))
        touched: list[tuple[str, bool]] = []
        with recording_follows(touched):
            code, rows = self.run_main("why", "Outside.Pkg", "--root", str(repo))
        self.assertEqual(1, code)
        unreadable = self.lines(rows, "UNREADABLE")
        self.assertEqual(["Linked/E/E.csproj", "Linked/Gone/Gone.csproj"], [file for file, _ in unreadable])
        for _, reason in unreadable:
            self.assertTrue(reason.startswith(f"{(repo / 'Linked').as_posix()} is a link to "), reason)
            self.assertTrue(reason.endswith(f", outside the examined tree {repo.as_posix()}, {NOT_FOLLOWED}"), reason)
        self.assertEqual([["Lib/Lib.csproj", "sdk", "direct", "listed"]], self.lines(rows, "PROJECT"))
        self.assertEqual([], followed_through(touched, [repo / "Linked"], self.root / "outside"))

    def test_a_reference_outside_the_tree_or_to_a_share_or_device_is_reported_and_never_reached(self) -> None:
        self.write("outside/Outside.csproj", OUTSIDE_PROJECT)
        self.write("repo/Lib/Lib.csproj", LIB_PROJECT)
        refused = ("..\\..\\outside\\Outside.csproj", NETWORK_REFERENCE, NETWORK_SLASHES, DEVICE_REFERENCE)
        self.write("repo/App/App.csproj", referencing("..\\Lib\\Lib.csproj", *refused))
        code, rows, touched = self.touching("why", "Lib.Pkg", "Outside.Pkg", "--root", str(self.root / "repo"))
        self.assertEqual(1, code)
        outside = (self.root / "outside" / "Outside.csproj").as_posix()
        tree = (self.root / "repo").as_posix()
        self.assertEqual(
            [
                [outside, f"the path is outside the examined tree {tree}, which the reader does not leave"],
                ["//example.invalid/share/Remote/Remote.csproj", SHARE_REASON],
                ["//example.invalid/share/Other/Other.csproj", SHARE_REASON],
                ["//?/C:/Device/Device.csproj", DEVICE_REASON],
            ],
            self.lines(rows, "UNREADABLE"),
        )
        # Each refused project keeps its name, unread, and the accepted reference answers.
        self.assertIn([outside, "legacy", "direct", "referenced"], self.lines(rows, "PROJECT"))
        self.assertEqual(6, len(self.lines(rows, "PROJECT")))
        chain = ["App/App.csproj", "-", "Lib.Pkg", "graph", "Lib (project) > Lib.Pkg (v1.0.0)"]
        self.assertIn(chain, self.lines(rows, "PATH"))
        self.assertEqual([["Outside.Pkg"]], self.lines(rows, "MISSING"))
        self.assertEqual([], refused_reached(touched))

    def test_a_project_named_through_a_link_outside_the_tree_is_never_examined_through_it(self) -> None:
        """--project naming a file below a link the search does not follow fails naming the link, with no Path method
        and no os-level stat or listing reaching through it, which would reach outside the examined tree: neither
        `unsearched`'s stat nor the argument's resolution in full, which a link leading outside stops; a `..` before
        the link changes nothing."""
        repo = self.root / "repo"
        self.write("repo/App/App.csproj", LIB_PROJECT)
        self.write("outside/Other/Other.csproj", OUTSIDE_PROJECT)
        link_folder(self.root / "outside", repo / "Linked")
        self.addCleanup(remove_link, repo / "Linked")
        for named in (
            repo / "Linked/Other/Other.csproj",
            repo / "App/../Linked/Other/Other.csproj",
            repo / "Linked/Gone.csproj",
        ):
            with self.subTest(named=named):
                touched: list[tuple[str, bool]] = []
                with recording_follows(touched):
                    code, rows = self.run_main("why", "Lib.Pkg", "--root", str(repo), "--project", str(named))
                self.assertEqual(
                    (
                        1,
                        f"FAILED {named} lies in {repo / 'Linked'}, which the search for projects under {repo} "
                        f"does not enter: {LINK_OUT_REASON}; pass --root at its solution or its folder",
                    ),
                    (code, rows[-1][0]),
                )
                self.assertEqual([], followed_through(touched, [repo / "Linked"], self.root / "outside"))

    def test_a_folder_whose_metadata_cannot_be_read_ends_the_look_and_nothing_below_it_is_examined(self) -> None:
        # A folder on the way whose own metadata cannot be read may be a link, so nothing below it is stat; the
        # folder the search passed over above it is still named.
        repo = self.root / "repo"
        self.write("repo/App/App.csproj", LIB_PROJECT)
        self.write("repo/.tools/In/In.csproj", LIB_PROJECT)
        probe = link_probe.is_link_or_junction

        def is_link_or_junction(path: Path) -> bool:
            if Path(path).name == "In":
                raise PermissionError(13, "Access is denied")
            return probe(path)

        touched: list[str] = []
        named = repo / ".tools/In/In.csproj"
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(tree_reader, "is_link_or_junction", is_link_or_junction))
            for name in FILE_SYSTEM_METHODS:
                stack.enter_context(mock.patch.object(Path, name, recording(getattr(Path, name), touched)))
            code, rows = self.run_main("why", "Lib.Pkg", "--root", str(repo), "--project", str(named))
        hidden = "the folder is hidden, its name starting with a dot, which the search prunes"
        self.assertEqual(
            (
                1,
                f"FAILED {named} lies in {repo / '.tools'}, which the search for projects under {repo} does not enter: "
                f"{hidden}; pass --root at its solution or its folder",
            ),
            (code, rows[-1][0]),
        )
        self.assertEqual([], [path for path in touched if "/.tools/In/" in path])

    def test_a_solution_entry_outside_the_tree_is_reported_and_never_reached(self) -> None:
        self.write("outside/Outside.csproj", OUTSIDE_PROJECT)
        self.write("repo/Lib/Lib.csproj", LIB_PROJECT)
        self.write("repo/Repo.sln", solution("Lib\\Lib.csproj", "..\\outside\\Outside.csproj", NETWORK_REFERENCE))
        code, rows, touched = self.touching("why", "Outside.Pkg", "--root", str(self.root / "repo"))
        self.assertEqual(1, code)
        self.assertEqual(
            [(self.root / "outside" / "Outside.csproj").as_posix(), "//example.invalid/share/Remote/Remote.csproj"],
            [file for file, _ in self.lines(rows, "UNREADABLE")],
        )
        self.assertEqual([["Lib/Lib.csproj", "sdk", "direct", "listed"]], self.lines(rows, "PROJECT"))
        self.assertEqual([], refused_reached(touched))

    def test_the_examined_tree_is_the_checkout_holding_the_solution_else_the_solutions_directory(self) -> None:
        # A solution under src/ naming a project under tests/: inside the checkout, outside the solution's directory.
        self.write("outside/Outside.csproj", OUTSIDE_PROJECT)
        self.write("repo/tests/Lib/Lib.csproj", LIB_PROJECT)
        self.write("repo/src/Repo.sln", solution("..\\tests\\Lib\\Lib.csproj", "..\\..\\outside\\Outside.csproj"))
        lib = (self.root / "repo" / "tests" / "Lib" / "Lib.csproj").as_posix()
        outside = (self.root / "outside" / "Outside.csproj").as_posix()
        _, rows = self.run_main("conflicts", "--root", str(self.root / "repo" / "src"))
        self.assertEqual([lib, outside], [file for file, _ in self.lines(rows, "UNREADABLE")])
        self.assertEqual([], self.lines(rows, "PROJECT"))
        tree = (self.root / "repo").as_posix()
        reason = f"the path is outside the examined tree {tree}, which the reader does not leave"
        marker = self.root / "repo" / TEST_MARKER
        for kind in ("folder", "file"):
            with self.subTest(marker=kind):
                marker.mkdir() if kind == "folder" else marker.write_text("gitdir: elsewhere\n", encoding="utf-8")
                _, rows = self.run_main("conflicts", "--root", str(self.root / "repo" / "src"))
                self.assertEqual([[outside, reason]], self.lines(rows, "UNREADABLE"))
                self.assertEqual([[lib, "sdk", "direct", "listed"]], self.lines(rows, "PROJECT"))
                marker.rmdir() if kind == "folder" else marker.unlink()

    def test_the_search_above_a_project_still_finds_a_directory_build_props_above_the_tree(self) -> None:
        # The reader leaves the tree only to search, by name, above a project it accepted, as MSBuild does: the props
        # file may set the framework before App's Choose, so the Remove of Lib is not applied.
        (self.root / "repo" / TEST_MARKER).mkdir(parents=True)
        self.write("repo/App/App.csproj", DEFAULT_CHOOSE_PROJECT)
        self.write("repo/Lib/Lib.csproj", LIB_PROJECT)
        self.write("Directory.Build.props", FRAMEWORK_BUILD_PROPS)
        _, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root / "repo"))
        chain = ["App/App.csproj", "-", "Lib.Pkg", "graph", "Lib (project) > Lib.Pkg (v1.0.0)"]
        self.assertIn(chain, self.lines(rows, "PATH"))

    def test_a_central_versions_file_above_the_solutions_folder_is_read_inside_the_tree_else_reported(self) -> None:
        # MSBuild finds Directory.Packages.props up to the filesystem's root wherever the solution is: one at the top
        # of the checkout holding src/App.sln gives the version, and one above the checkout is reported, not read.
        (self.root / "repo" / TEST_MARKER).mkdir(parents=True)
        self.write("repo/src/App/App.csproj", CENTRALLY_VERSIONED_APP)
        self.write("repo/src/App.sln", solution("App\\App.csproj"))
        self.write("repo/Directory.Packages.props", TOP_CENTRAL)
        code, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root / "repo" / "src"))
        chain = ["App/App.csproj", "-", "Lib.Pkg", "graph", "Lib.Pkg (v2.0.0)"]
        self.assertEqual((0, [chain], []), (code, self.lines(rows, "PATH"), self.lines(rows, "UNREADABLE")))
        (self.root / "repo" / "Directory.Packages.props").unlink()
        props = self.write("Directory.Packages.props", TOP_CENTRAL)
        code, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root / "repo" / "src"))
        reason = (
            f"the Import of {props.as_posix()} is not read: the path is outside the examined tree "
            f"{(self.root / 'repo').as_posix()}, which the reader does not leave, so every property is unsettled"
            " after it"
        )
        self.assertEqual(
            (1, [[*chain[:4], "Lib.Pkg (v?)"]], [["App/App.csproj", reason]]),
            (code, self.lines(rows, "PATH"), self.lines(rows, "UNREADABLE")),
        )

    def test_a_file_above_the_bound_or_not_a_regular_file_is_reported_and_the_run_goes_on(self) -> None:
        limit = 2048
        self.write("repo/Lib/Lib.csproj", LIB_PROJECT)
        self.write("repo/Big/Big.csproj", LIB_PROJECT.replace("</Project>", f"<!--{'x' * limit}--></Project>"))
        (self.root / "repo" / "Folder" / "Folder.csproj").mkdir(parents=True)
        references = ("..\\Lib\\Lib.csproj", "..\\Big\\Big.csproj", "..\\Folder\\Folder.csproj")
        self.write("repo/App/App.csproj", referencing(*references))
        devices: list[str] = []
        regular = "not a regular file, so the reader does not open it"
        expected = [
            ["Big/Big.csproj", f"the file is larger than the reader's bound of {limit} bytes, so it is not read"]
        ]
        # A pipe and a device are made where the platform makes them; a device elsewhere is refused by its form. A
        # link to a device outside the tree is refused as a link that leads outside, never opened.
        if hasattr(os, "mkfifo"):
            os.mkfifo(self.root / "repo" / "Pipe.csproj")
            devices.append("Pipe.csproj")
            expected.append(["Pipe.csproj", regular])
        if Path("/dev/zero").exists():
            zero = self.root / "repo" / "Zero.csproj"
            zero.symlink_to("/dev/zero")
            devices.append("Zero.csproj")
            tree = (self.root / "repo").as_posix()
            outside = f"outside the examined tree {tree}, which the reader does not follow"
            expected.append(["Zero.csproj", f"{zero.as_posix()} is a link to /dev/zero, {outside}"])
        self.write("repo/Repo.sln", solution("App\\App.csproj", *devices))
        with mock.patch.object(dotnet_solution, "READ_LIMIT_BYTES", limit):
            code, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root / "repo"))
        self.assertEqual(1, code)
        self.assertEqual(
            sorted([*expected, ["Folder/Folder.csproj", regular]]),
            sorted(self.lines(rows, "UNREADABLE")),
        )
        chain = ["App/App.csproj", "-", "Lib.Pkg", "graph", "Lib (project) > Lib.Pkg (v1.0.0)"]
        self.assertIn(chain, self.lines(rows, "PATH"))

    def test_a_root_named_through_a_folder_link_inside_the_checkout_fails_and_nothing_is_stat_through_it(self) -> None:
        # The checkout holding a --root is found from the top down, so a link inside it ends the look before the
        # marker below the link is stat, and a solution or folder the link leads out of the checkout fails naming it,
        # whether or not the folder it leads to holds a checkout of its own.
        repo = self.root / "repo"
        outside = self.root / "outside"
        (repo / TEST_MARKER).mkdir(parents=True)
        self.write("repo/Lib/Lib.csproj", LIB_PROJECT)
        self.write("outside/X.sln", solution("E\\E.csproj"))
        self.write("outside/E/E.csproj", OUTSIDE_PROJECT)
        linked = repo / "Linked"
        link_folder(outside, linked)
        self.addCleanup(remove_link, linked)
        reason = self.outside_reason(linked, "", repo)
        for marked in (False, True):
            if marked:
                (outside / TEST_MARKER).mkdir()
            for root in (linked / "X.sln", linked):
                with self.subTest(marked=marked, root=root.name):
                    touched: list[tuple[str, bool]] = []
                    with recording_follows(touched):
                        code, rows = self.run_main("why", "Outside.Pkg", "--root", str(root))
                    self.assertEqual([], followed_through(touched, [linked], outside))
                    self.assertEqual((1, [f"FAILED {root} cannot be examined: {reason}"]), (code, rows[-1]))

    def test_a_root_whose_dot_dot_follows_a_link_is_judged_where_the_system_takes_it(self) -> None:
        # The system takes In/.. after following In, so In/../Linked is Real/Linked, a link out of the checkout, not
        # the repo/Linked its text names: the run fails naming it, and nothing is stat through it.
        repo = self.root / "repo"
        outside = self.root / "outside"
        (repo / TEST_MARKER).mkdir(parents=True)
        (repo / "Real" / "Deep").mkdir(parents=True)
        self.write("outside/X.sln", solution("E\\E.csproj"))
        self.write("outside/E/E.csproj", OUTSIDE_PROJECT)
        linked = repo / "Real" / "Linked"
        for target, link in ((repo / "Real" / "Deep", repo / "In"), (outside, linked)):
            link_folder(target, link)
            self.addCleanup(remove_link, link)
        reason = self.outside_reason(linked, "", repo)
        for named in (repo / "In" / ".." / "Linked" / "X.sln", repo / "In" / ".." / "Linked"):
            with self.subTest(root=named.name):
                touched: list[tuple[str, bool]] = []
                with recording_follows(touched):
                    code, rows = self.run_main("why", "Outside.Pkg", "--root", str(named))
                self.assertEqual([], followed_through(touched, [linked], outside))
                self.assertEqual((1, [f"FAILED {named} cannot be examined: {reason}"]), (code, rows[-1]))

    def test_a_root_whose_dot_dot_follows_a_link_inside_the_checkout_is_read_where_the_link_leads(self) -> None:
        # In/.. is taken after following In, on every platform, so In/../Other/App.sln is Real/Other/App.sln, read
        # there; read by name, as Windows' own resolving would take it, it would be repo/Other/App.sln, which is not
        # there.
        repo = self.root / "repo"
        (repo / TEST_MARKER).mkdir(parents=True)
        (repo / "Real" / "Deep").mkdir(parents=True)
        self.write("repo/Real/Other/Lib/Lib.csproj", LIB_PROJECT)
        self.write("repo/Real/Other/App.sln", solution("Lib\\Lib.csproj"))
        inside = repo / "In"
        link_folder(repo / "Real" / "Deep", inside)
        self.addCleanup(remove_link, inside)
        code, rows = self.run_main("why", "Lib.Pkg", "--root", str(inside / ".." / "Other" / "App.sln"))
        self.assertEqual((0, [(repo / "Real" / "Other" / "App.sln").as_posix()]), (code, self.lines(rows, "ROOT")[0]))

    def test_a_root_whose_dot_dot_steps_back_through_a_link_out_of_the_checkout_fails_and_reads_nothing(self) -> None:
        # L2/.. is the folder holding the place L2 leads to, outside the checkout, so L2/../O.sln is a solution outside
        # it: the run fails naming L2, as it does for L2 itself, and neither stats nor reads anything there.
        repo = self.root / "repo"
        outside = self.root / "outside"
        (repo / TEST_MARKER).mkdir(parents=True)
        (outside / "a").mkdir(parents=True)
        self.write("outside/O.sln", solution("E\\E.csproj"))
        self.write("outside/E/E.csproj", OUTSIDE_PROJECT)
        linked = repo / "L2"
        link_folder(outside / "a", linked)
        self.addCleanup(remove_link, linked)
        named = linked / ".." / "O.sln"
        touched: list[tuple[str, bool]] = []
        with recording_follows(touched):
            code, rows = self.run_main("why", "Out.Pkg", "--root", str(named))
        self.assertEqual([], followed_through(touched, [linked], outside))
        reason = self.outside_reason(linked, "a", repo)
        self.assertEqual((1, [f"FAILED {named} cannot be examined: {reason}"]), (code, rows[-1]))

    @LINKABLE
    def test_a_root_whose_dot_dot_steps_back_through_a_relative_link_out_of_the_checkout_fails(self) -> None:
        # The same with the link's target written relative, `../outside/a`: its own `..` leaves the checkout.
        repo = self.root / "repo"
        outside = self.root / "outside"
        (repo / TEST_MARKER).mkdir(parents=True)
        (outside / "a").mkdir(parents=True)
        self.write("outside/O.sln", solution("E\\E.csproj"))
        self.write("outside/E/E.csproj", OUTSIDE_PROJECT)
        linked = repo / "L2"
        linked.symlink_to("../outside/a", target_is_directory=True)
        self.addCleanup(linked.unlink)
        named = linked / ".." / "O.sln"
        touched: list[tuple[str, bool]] = []
        with recording_follows(touched):
            code, rows = self.run_main("why", "Out.Pkg", "--root", str(named))
        self.assertEqual([], followed_through(touched, [linked], outside))
        reason = (
            f"{linked.as_posix()} is a link to ../outside/a, outside the examined tree {repo.as_posix()}, "
            "which the reader does not follow"
        )
        self.assertEqual((1, [f"FAILED {named} cannot be examined: {reason}"]), (code, rows[-1]))

    def test_a_name_not_there_before_a_dot_dot_is_missing_and_no_link_after_it_is_followed(self) -> None:
        # Linux and macOS cannot open Missing/.., so a --root holding one fails as missing on every platform, never
        # resolved past the missing name, which would follow Linked or L2 after it out of the checkout. A link to
        # nothing there is the same.
        repo = self.root / "repo"
        outside = self.root / "outside"
        (repo / TEST_MARKER).mkdir(parents=True)
        (outside / "a").mkdir(parents=True)
        self.write("outside/O.sln", solution("E\\E.csproj"))
        self.write("outside/E/E.csproj", OUTSIDE_PROJECT)
        linked, second = repo / "Linked", repo / "L2"
        for target, link in ((outside, linked), (outside / "a", second)):
            link_folder(target, link)
            self.addCleanup(remove_link, link)
        missing = repo / "Missing"
        for named in (
            missing / ".." / "Linked" / "O.sln",
            missing / ".." / "L2" / ".." / "O.sln",
            missing / ".." / "Linked",
        ):
            with self.subTest(root=str(named.relative_to(repo))):
                touched: list[tuple[str, bool]] = []
                with recording_follows(touched):
                    code, rows = self.run_main("why", "Out.Pkg", "--root", str(named))
                self.assertEqual([], followed_through(touched, [linked, second], outside))
                self.assertEqual((1, [f"FAILED {named} is missing"]), (code, rows[-1]))

    @LINKABLE
    def test_a_link_to_nothing_before_a_dot_dot_is_missing_and_no_link_after_it_is_followed(self) -> None:
        repo = self.root / "repo"
        outside = self.root / "outside"
        (repo / TEST_MARKER).mkdir(parents=True)
        self.write("outside/O.sln", solution("E\\E.csproj"))
        self.write("outside/E/E.csproj", OUTSIDE_PROJECT)
        linked = repo / "Linked"
        link_folder(outside, linked)
        self.addCleanup(remove_link, linked)
        dangling = repo / "D2"
        dangling.symlink_to("gone", target_is_directory=True)
        self.addCleanup(dangling.unlink)
        named = dangling / ".." / "Linked" / "O.sln"
        touched: list[tuple[str, bool]] = []
        with recording_follows(touched):
            code, rows = self.run_main("why", "Out.Pkg", "--root", str(named))
        self.assertEqual([], followed_through(touched, [linked], outside))
        self.assertEqual((1, [f"FAILED {named} is missing"]), (code, rows[-1]))

    def test_a_project_named_with_a_name_not_there_before_a_dot_dot_is_no_project_and_follows_no_link(self) -> None:
        # The --project twin: Missing/../L2/../Other/Other.csproj is never resolved past Missing, so L2, leading out of
        # the checkout, is not followed to learn where the path goes, and the project is none of the root's.
        repo = self.root / "repo"
        outside = self.root / "outside"
        (repo / TEST_MARKER).mkdir(parents=True)
        self.write("repo/App/App.csproj", LIB_PROJECT)
        self.write("outside/Other/Other.csproj", OUTSIDE_PROJECT)
        (outside / "a").mkdir(parents=True)
        second = repo / "L2"
        link_folder(outside / "a", second)
        self.addCleanup(remove_link, second)
        named = repo / "Missing" / ".." / "L2" / ".." / "Other" / "Other.csproj"
        touched: list[tuple[str, bool]] = []
        with recording_follows(touched):
            code, rows = self.run_main("why", "Lib.Pkg", "--root", str(repo), "--project", str(named))
        self.assertEqual([], followed_through(touched, [second], outside))
        self.assertEqual((1, f"FAILED {named} is not a project of {repo}"), (code, rows[-1][0]))

    def test_a_root_whose_dot_dot_climbs_out_of_one_checkout_is_judged_in_the_next(self) -> None:
        # Sub/../.. leaves repo at its top, where the system leaves it, and the rest is judged in the checkout it
        # reaches: a solution there is read, and one a link there leads out of it through `..` fails naming the link.
        repo = self.root / "repo"
        other = self.root / "other"
        outside = self.root / "outside"
        (repo / TEST_MARKER).mkdir(parents=True)
        (repo / "Sub").mkdir()
        (other / TEST_MARKER).mkdir(parents=True)
        self.write("other/Lib/Lib.csproj", LIB_PROJECT)
        self.write("other/App.sln", solution("Lib\\Lib.csproj"))
        (outside / "a").mkdir(parents=True)
        self.write("outside/O.sln", solution("E\\E.csproj"))
        linked = other / "L3"
        link_folder(outside / "a", linked)
        self.addCleanup(remove_link, linked)
        code, rows = self.run_main("why", "Lib.Pkg", "--root", str(repo / "Sub" / ".." / ".." / "other" / "App.sln"))
        self.assertEqual((0, ["SUMMARY", "1", "1", "0"]), (code, rows[-1]))
        named = repo / "Sub" / ".." / ".." / "other" / "L3" / ".." / "O.sln"
        touched: list[tuple[str, bool]] = []
        with recording_follows(touched):
            code, rows = self.run_main("why", "Lib.Pkg", "--root", str(named))
        self.assertEqual([], followed_through(touched, [linked], outside))
        reason = self.outside_reason(linked, "a", other)
        self.assertEqual((1, [f"FAILED {named} cannot be examined: {reason}"]), (code, rows[-1]))

    def test_a_dot_dot_a_link_brings_to_the_top_of_the_checkout_is_refused_for_a_root_and_a_project(self) -> None:
        # Abs leads to the checkout's top by the checkout's own absolute path.
        self.climbs_from_the_top({"Abs": self.root / "repo"})

    @LINKABLE
    def test_a_dot_dot_a_relative_link_brings_to_the_top_of_the_checkout_is_refused_the_same(self) -> None:
        # In leads to the checkout's top by a link to `.`, and A/Up by one to `..`.
        self.climbs_from_the_top({"In": Path(), "A/Up": Path("..")})

    def climbs_from_the_top(self, targets: dict[str, Path]) -> None:
        """Make each link of `targets`, by its path below the checkout, to its target, the checkout's top, so the `..`
        after it leaves the checkout: a --root naming a solution past it fails naming the place, and a --project past
        it is no project of the root, each with nothing outside stat or listed."""
        repo = self.root / "repo"
        outside = self.root / "outside"
        (repo / TEST_MARKER).mkdir(parents=True)
        (repo / "A").mkdir()
        self.write("repo/Lib/Lib.csproj", LIB_PROJECT)
        self.write("outside/O.sln", solution("Other\\Other.csproj"))
        self.write("outside/Other/Other.csproj", LIB_PROJECT)
        links = {repo / name: target for name, target in targets.items()}
        for link, target in links.items():
            if target.is_absolute():
                link_folder(target, link)
            else:
                link.symlink_to(target, target_is_directory=True)
            self.addCleanup(remove_link, link)
        for link in links:
            reason = (
                f"{link.as_posix()} is reached through a link, so the .. after it leaves the examined tree "
                f"{repo.as_posix()}, which the reader does not follow"
            )
            named = link / ".." / "outside" / "O.sln"
            project = link / ".." / "outside" / "Other" / "Other.csproj"
            with self.subTest(link=link.name):
                touched: list[tuple[str, bool]] = []
                with recording_follows(touched):
                    code, rows = self.run_main("why", "Lib.Pkg", "--root", str(named))
                    outcome = self.run_main("why", "Lib.Pkg", "--root", str(repo), "--project", str(project))
                self.assertEqual([], followed_through(touched, [], outside))
                self.assertEqual((1, [f"FAILED {named} cannot be examined: {reason}"]), (code, rows[-1]))
                code, rows = outcome
                self.assertEqual((1, f"FAILED {project} is not a project of {repo}"), (code, rows[-1][0]))

    def test_a_root_is_judged_against_the_innermost_checkout_holding_it(self) -> None:
        # A dotfiles checkout at the home folder holds a project's own checkout: the project's checkout is the tree,
        # so a link in it to a folder elsewhere in the home folder leads out of the tree and fails the run, where the
        # outer checkout would have taken it for a link inside and read through it.
        home = self.root / "home"
        app = home / "src" / "app"
        (home / TEST_MARKER).mkdir(parents=True)
        (app / TEST_MARKER).mkdir(parents=True)
        self.write("home/other/Lib/Lib.csproj", LIB_PROJECT)
        self.write("home/other/X.sln", solution("Lib\\Lib.csproj"))
        linked = app / "Linked"
        link_folder(home / "other", linked)
        self.addCleanup(remove_link, linked)
        reason = (
            f"{linked.as_posix()} is a link to {(home / 'other').as_posix()}, outside the examined tree "
            f"{app.as_posix()}, which the reader does not follow"
        )
        for root in (linked / "X.sln", linked):
            with self.subTest(root=root.name):
                touched: list[tuple[str, bool]] = []
                with recording_follows(touched):
                    code, rows = self.run_main("why", "Lib.Pkg", "--root", str(root))
                self.assertEqual([], followed_through(touched, [linked], home / "other"))
                self.assertEqual((1, [f"FAILED {root} cannot be examined: {reason}"]), (code, rows[-1]))

    def test_a_root_named_through_a_link_inside_the_tree_or_above_every_checkout_is_followed(self) -> None:
        # A link whose target stays inside the checkout is read through, and one with no checkout above it is the
        # user's own choice of root, followed to the solution it leads to.
        repo = self.root / "repo"
        (repo / TEST_MARKER).mkdir(parents=True)
        self.write("repo/Real/Lib/Lib.csproj", LIB_PROJECT)
        self.write("repo/Real/App.sln", solution("Lib\\Lib.csproj"))
        inside = repo / "Inside"
        link_folder(repo / "Real", inside)
        self.addCleanup(remove_link, inside)
        top = self.root / "Top"
        link_folder(repo / "Real", top)
        self.addCleanup(remove_link, top)
        for root in (inside / "App.sln", inside, top / "App.sln", top):
            with self.subTest(root=str(root.relative_to(self.root))):
                code, rows = self.run_main("why", "Lib.Pkg", "--root", str(root))
                self.assertEqual((0, ["SUMMARY", "1", "1", "0"]), (code, rows[-1]))

    def test_nothing_the_evaluation_refuses_keeps_the_walk_from_the_restore_or_withholds_the_sdk_under_the_flag(
        self,
    ) -> None:
        # Imports through a folder link leading out of the tree or outside it, read or not for a condition or a
        # wildcard, and Exists() and GetPathOfFileAbove probes there: each is judged before anything touches it and
        # never followed, and the walk reads each project's restore. An Import the reader does not read may set where
        # the restore lies, so for those the walk reads obj/ and a line names the flag; under the flag the SDK is asked
        # about exactly those, whatever else MSBuild would read for them.
        repo = self.root / "repo"
        outside = self.root / "outside"
        (repo / TEST_MARKER).mkdir(parents=True)
        self.write("outside/shared/Common.props", "<Project />\n")
        self.write("outside/Common.props", "<Project />\n")
        self.write("outside/Flag.props", "<Project />\n")
        shared = repo / "Shared"
        link_folder(outside / "shared", shared)
        self.addCleanup(remove_link, shared)
        unread_imports = {
            "Linked": '<Import Project="..\\..\\Shared\\Common.props" />',
            "Out": '<Import Project="..\\..\\..\\outside\\Common.props" />',
            "Cond": "<Import Project=\"..\\..\\Shared\\Common.props\" Condition=\"'$(CI)' == 'true'\" />",
            "Group": (
                "<ImportGroup Condition=\"'$(OS)' == 'Windows_NT'\">"
                '<Import Project="..\\..\\Shared\\Common.props" /></ImportGroup>'
            ),
            "Wild": '<Import Project="..\\..\\Shared\\*.props" />',
            "WildOut": '<Import Project="..\\..\\Sh*\\..\\..\\outside\\x.props" />',
        }
        probes = {
            "Probe": "<PropertyGroup Condition=\"Exists('..\\..\\Shared\\Flag.props')\"><P>1</P></PropertyGroup>",
            "Above": (
                "<PropertyGroup><Up>$([MSBuild]::GetPathOfFileAbove('Flag.props', "
                "'$(MSBuildThisFileDirectory)../../Shared'))</Up></PropertyGroup>"
            ),
            "ExOut": "<PropertyGroup Condition=\"Exists('..\\..\\..\\outside\\Flag.props')\"><P>1</P></PropertyGroup>",
            "AboveOut": (
                "<PropertyGroup><Up>$([MSBuild]::GetPathOfFileAbove('Flag.props', "
                "'$(MSBuildThisFileDirectory)../../../outside'))</Up></PropertyGroup>"
            ),
        }
        for name, body in {**unread_imports, **probes}.items():
            self.write(f"repo/src/{name}/{name}.csproj", restored_with(body))
            self.write(f"repo/src/{name}/obj/project.assets.json", json.dumps(CORE_ASSETS))
        names = sorted([*unread_imports, *probes])
        root = self.write("repo/App.sln", solution(*(f"src\\{name}\\{name}.csproj" for name in names)))
        touched: list[tuple[str, bool]] = []
        with recording_follows(touched):
            code, rows = self.run_main("why", "Lantern.Json", "--root", str(root), services=self.with_dotnet)
        self.assertEqual([], followed_through(touched, [shared], outside))
        self.assertEqual((1, []), (code, self.sdk.commands))
        self.assertEqual(
            [[f"src/{name}/{name}.csproj", "sdk", "assets", "listed"] for name in names], self.lines(rows, "PROJECT")
        )
        self.assertEqual(
            [[f"src/{name}/{name}.csproj", UNSETTLED_ASSETS + ASK_SDK_ADVICE] for name in sorted(unread_imports)],
            self.lines(rows, "SDK_NOT_ASKED"),
        )
        _, rows = self.run_main("why", "Lantern.Json", "--root", str(root), "--ask-sdk", services=self.with_dotnet)
        self.assertEqual(
            sorted(str(repo / "src" / name / f"{name}.csproj") for name in unread_imports),
            sorted(command[3] for command in self.sdk.commands),
        )
        self.assertEqual([], self.lines(rows, "SDK_NOT_ASKED"))

    @LINKABLE
    def test_under_the_flag_a_global_json_or_generated_file_outside_the_tree_withholds_nothing(self) -> None:
        # The .NET host reads the nearest global.json, above the tree here, and MSBuild the restore's generated files,
        # one a link leading out here; the flag's stated scope covers what they lead to, so the SDK is asked about the
        # project whose assets the walk cannot place.
        self.write("outside/Moved.csproj.nuget.g.props", "<Project />\n")
        root, core = self.restored_solution({"Moved": UNPLACED_ASSETS})
        (self.root / "repo" / "src" / "Moved" / "obj" / "project.assets.json").unlink()
        self.linked_out(
            self.root / "repo" / "src" / "Moved" / "obj" / "Moved.csproj.nuget.g.props", "Moved.csproj.nuget.g.props"
        )
        self.write("global.json", "{}\n")
        moved = self.root / "repo" / "src" / "Moved" / "Moved.csproj"
        code, _ = self.run_main("why", "Lantern.Json", "--root", str(root), "--ask-sdk", services=self.with_dotnet)
        self.assertEqual((0, [[str(moved), "Lantern.Json"]]), (code, [c[3:] for c in self.sdk.commands]))
        self.assertNotIn(str(core), [c[3] for c in self.sdk.commands])

    def restored_solution(self, bodies: dict[str, str]) -> tuple[Path, Path]:
        """A checkout holding Harbor.Core and a restored project like it for each of `bodies`, `<name>` with its body's
        element before its own, all listed by App.sln; with the solution and Harbor.Core's project file."""
        (self.root / "repo" / TEST_MARKER).mkdir(parents=True)
        core = self.write("repo/src/Harbor.Core/Harbor.Core.csproj", CORE_PROJECT)
        for name, body in bodies.items():
            self.write(f"repo/src/{name}/{name}.csproj", restored_with(body))
        projects = ("Harbor.Core", *bodies)
        for name in projects:
            self.write(f"repo/src/{name}/obj/project.assets.json", json.dumps(CORE_ASSETS))
        root = self.write("repo/App.sln", solution(*(f"src\\{name}\\{name}.csproj" for name in projects)))
        return root, core

    def test_the_assets_file_is_read_where_the_files_leave_the_restore_folder(self) -> None:
        # Microsoft.Common.props fixes MSBuildProjectExtensionsPath after Directory.Build.props, and NuGet's targets
        # read the assets from it after Directory.Build.targets: a BaseIntermediateOutputPath the body sets moves
        # nothing, an empty one leaves obj/, a MSBuildProjectExtensionsPath Directory.Build.targets sets moves the
        # assets, and one set outside the tree, by a Directory.Build.props or the body, leaves them where only the SDK
        # reads them; one set under a condition the reader cannot settle leaves obj/ read and a line naming the flag.
        outside = self.root / "outside"
        bodies = {
            "BodyBase": "<PropertyGroup><BaseIntermediateOutputPath>x/</BaseIntermediateOutputPath></PropertyGroup>",
            "Empty": "<PropertyGroup><BaseIntermediateOutputPath></BaseIntermediateOutputPath></PropertyGroup>",
            "LateExt": "",
            "Redirect": "",
            "ExtOut": (
                "<PropertyGroup><MSBuildProjectExtensionsPath>../../../outside/ext/</MSBuildProjectExtensionsPath>"
                "</PropertyGroup>"
            ),
            "Unsure": (
                "<PropertyGroup><MSBuildProjectExtensionsPath Condition=\"'$(CI)' == 'true'\">ci/"
                "</MSBuildProjectExtensionsPath></PropertyGroup>"
            ),
        }
        root, _ = self.restored_solution(bodies)
        self.write(
            "repo/src/LateExt/Directory.Build.targets",
            "<Project><PropertyGroup><MSBuildProjectExtensionsPath>alt/</MSBuildProjectExtensionsPath></PropertyGroup>"
            "</Project>\n",
        )
        (self.root / "repo" / "src" / "LateExt" / "obj" / "project.assets.json").unlink()
        self.write("repo/src/LateExt/alt/project.assets.json", json.dumps(CORE_ASSETS))
        self.write(
            "repo/src/Redirect/Directory.Build.props",
            "<Project><PropertyGroup><BaseIntermediateOutputPath>../../../outside/obj/</BaseIntermediateOutputPath>"
            "</PropertyGroup></Project>\n",
        )
        code, rows = self.run_main("why", "Lantern.Json", "--root", str(root), services=self.with_dotnet)
        self.assertEqual((1, []), (code, self.sdk.commands))  # the assets files outside the tree are UNREADABLE lines
        edges = {row[0]: row[2] for row in self.lines(rows, "PROJECT")}
        self.assertEqual(
            {
                "src/BodyBase/BodyBase.csproj": "assets",
                "src/Empty/Empty.csproj": "assets",
                "src/ExtOut/ExtOut.csproj": "direct",
                "src/Harbor.Core/Harbor.Core.csproj": "assets",
                "src/LateExt/LateExt.csproj": "assets",
                "src/Redirect/Redirect.csproj": "direct",
                "src/Unsure/Unsure.csproj": "assets",
            },
            edges,
        )
        tree = (self.root / "repo").as_posix()
        refused = f"the path is outside the examined tree {tree}, which the reader does not leave"
        self.assertEqual(
            [[(outside / folder / "project.assets.json").as_posix(), refused] for folder in ("ext", "obj")],
            self.lines(rows, "UNREADABLE"),
        )
        not_read = "the walk does not read the restore's assets file at {}: the path is outside the examined tree {}, "
        not_read += "which the reader does not leave"
        unsettled = UNSETTLED_ASSETS.replace(
            "$(ProjectAssetsFile)", "$(MSBuildProjectExtensionsPath)project.assets.json"
        )
        self.assertEqual(
            [
                [
                    "src/ExtOut/ExtOut.csproj",
                    not_read.format((outside / "ext" / "project.assets.json").as_posix(), tree) + ASK_SDK_ADVICE,
                ],
                [
                    "src/Redirect/Redirect.csproj",
                    not_read.format((outside / "obj" / "project.assets.json").as_posix(), tree) + ASK_SDK_ADVICE,
                ],
                ["src/Unsure/Unsure.csproj", unsettled + ASK_SDK_ADVICE],
            ],
            self.lines(rows, "SDK_NOT_ASKED"),
        )

    def test_a_path_outside_the_tree_is_compared_by_its_text_so_no_folder_outside_is_listed(self) -> None:
        # An Import, a ProjectReference with an Update and a Remove, and the UNREADABLE line naming a path outside the
        # tree are each compared by their text, never by same_path, whose case probe would list the folders on the
        # way; so every query reaches nothing below the outside folder, nor lists or stats it.
        repo = self.root / "repo"
        outside = self.root / "outside"
        (repo / TEST_MARKER).mkdir(parents=True)
        self.write("outside/Common.props", "<Project />\n")
        self.write("outside/Other/Other.csproj", LIB_PROJECT)
        self.write("outside/Gone/Gone.csproj", LIB_PROJECT)
        self.write(
            "repo/src/App/App.csproj",
            sdk_project(
                "<PropertyGroup><TargetFrameworks>net8.0;net48</TargetFrameworks></PropertyGroup>"
                '<Import Project="..\\..\\..\\outside\\Common.props" />'
                '<Import Project="..\\..\\..\\outside\\Common.props" />'
                "<ItemGroup>"
                '<ProjectReference Include="..\\..\\..\\outside\\Other\\Other.csproj" />'
                '<ProjectReference Update="..\\..\\..\\outside\\Other\\Other.csproj" Private="false" />'
                '<ProjectReference Include="..\\..\\..\\outside\\Gone\\Gone.csproj" />'
                '<ProjectReference Remove="..\\..\\..\\outside\\Gone\\Gone.csproj" '
                "Condition=\"'$(TargetFramework)' == 'net48'\" />"
                "</ItemGroup>"
            ),
        )
        root = self.write("repo/App.sln", solution("src\\App\\App.csproj"))
        touched: list[tuple[str, bool]] = []
        with recording_follows(touched):
            outputs = [
                self.run_main(*query, "--root", str(root))
                for query in (
                    ("why", "Lib.Pkg"),
                    ("why", "--all", "--project", str(repo / "src" / "App" / "App.csproj")),
                    ("where", "Other"),
                    ("conflicts",),
                    ("graph", "--output", str(self.root / "graph.mmd")),
                )
            ]
        self.assertEqual([], followed_through(touched, [], outside))
        # The ProjectReferences outside are reported, each once, and the Import outside too.
        _, rows = outputs[0]
        files = {row[0] for row in self.lines(rows, "UNREADABLE")}
        expected = {(outside / "Gone" / "Gone.csproj").as_posix(), (outside / "Other" / "Other.csproj").as_posix()}
        self.assertEqual({*expected, "src/App/App.csproj"}, files)

    def test_reports_naming_a_path_outside_the_tree_are_told_apart_by_their_text(self) -> None:
        # distinct keys a report on a file outside the tree by its text, listing nothing outside, and still merges two
        # reports on one file and reason.
        repo = self.root / "repo"
        outside = self.root / "outside"
        (repo / TEST_MARKER).mkdir(parents=True)
        (outside / "Shared").mkdir(parents=True)
        first = msbuild_reader.Unreadable(outside / "Shared" / "A.props", "refused")
        reports = [
            first,
            msbuild_reader.Unreadable(outside / "Shared" / "A.props", "refused"),
            msbuild_reader.Unreadable(outside / "Shared" / "a.props", "refused"),
        ]
        touched: list[tuple[str, bool]] = []
        with recording_follows(touched):
            found = msbuild_evaluation.distinct(reports, repo)
        self.assertEqual([], followed_through(touched, [], outside))
        self.assertEqual([first, reports[2]], found)


def restored_with(element: str) -> str:
    """A restored SDK-style project like Harbor.Core with `element` before its body."""
    return CORE_PROJECT.replace("<PropertyGroup>", f"{element}\n  <PropertyGroup>", 1)


def importing(path: str) -> str:
    """A restored SDK-style project like Harbor.Core that imports `path` before its body."""
    return restored_with(f'<Import Project="{path}" />')


def sdk_project(body: str) -> str:
    return f'<Project Sdk="Microsoft.NET.Sdk">{body}</Project>'


# A project that references Lib and removes it under a condition, the framework set as given.
REMOVING_LIB = sdk_project(
    '{0}<ItemGroup><ProjectReference Include="../Lib/Lib.csproj" />'
    '<ProjectReference Remove="../Lib/Lib.csproj" Condition="{1}" /></ItemGroup>'
)
LIB_CHAIN = ["App/App.csproj", "-", "Lib.Pkg", "graph", "Lib (project) > Lib.Pkg (v1.0.0)"]
LIB_OWN = ["Lib/Lib.csproj", "-", "Lib.Pkg", "graph", "Lib.Pkg (v1.0.0)"]


def link_folder(target: Path, link: Path) -> None:
    """A real link to a folder: a junction on Windows, which needs no privilege, else a symbolic link."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def remove_link(link: Path) -> None:
    """Remove a link `link_folder` made, never what it points at."""
    if sys.platform == "win32":
        link.rmdir()
    else:
        link.unlink()


LINK_REASON = "the folder is a junction or a symbolic link, which the search does not follow"
# A link the search lists that leads outside the examined tree, folder or file, which it never follows to tell which.
LINK_OUT_REASON = (
    "the entry is a junction or a symbolic link that leads outside the examined tree, which the search does not follow"
)
NOT_FOLLOWED = "which the reader does not follow"


class ProjectSearchTests(Fixture):
    """The search of a directory holding no solution for its .csproj files."""

    def link(self, target: Path, relative: str) -> Path:
        link = self.root / relative
        link_folder(target, link)
        self.addCleanup(remove_link, link)
        return link

    def test_a_linked_folder_is_reported_and_never_entered_and_the_other_projects_answer(self) -> None:
        # A link to a folder elsewhere would read its projects as the directory's own, and one back into the
        # directory would loop; a junction whose target is gone cannot be listed. Each is reported, one leading out
        # of the tree as such, never followed to learn what it is, and the run answers for the projects outside them.
        search = self.root / "search"
        self.write("search/App/App.csproj", LIB_PROJECT)
        self.write("elsewhere/Other/Other.csproj", LIB_PROJECT.replace("Lib.Pkg", "Other.Pkg"))
        self.link(self.root / "elsewhere", "search/Linked")
        self.link(search, "search/App/Loop")
        expected = [["Linked", LINK_OUT_REASON]]
        if sys.platform == "win32":
            gone = self.root / "gone"
            gone.mkdir()
            self.link(gone, "search/Stale")
            gone.rmdir()
            expected.append(["Stale", LINK_OUT_REASON])
        code, rows = self.run_main("why", "Lib.Pkg", "Other.Pkg", "--root", str(search))
        self.assertEqual(1, code)
        self.assertEqual([*expected, ["App/Loop", LINK_REASON]], self.lines(rows, "UNREADABLE"))
        self.assertEqual([["App/App.csproj", "sdk", "direct", "listed"]], self.lines(rows, "PROJECT"))
        self.assertEqual([["App/App.csproj", "-", "Lib.Pkg", "graph", "Lib.Pkg (v1.0.0)"]], self.lines(rows, "PATH"))
        self.assertEqual([["Other.Pkg"]], self.lines(rows, "MISSING"))

    def test_dependency_and_build_folders_are_skipped_and_a_nested_checkout_is_reported(self) -> None:
        # A restore's packages folder, Visual Studio's .vs, and build output hold no project of the directory's; a
        # nested clone or worktree is another repository's, so it is reported, as a folder whose facts are missing.
        self.write("search/App/App.csproj", LIB_PROJECT)
        for folder in ("packages/Some.Pkg/1.0.0/sample", ".vs/App", "App/bin/Debug", "node_modules/pkg"):
            self.write(f"search/{folder}/Sample.csproj", LIB_PROJECT.replace("Lib.Pkg", "Other.Pkg"))
        self.write("search/worktrees/task/Copy/Copy.csproj", LIB_PROJECT)
        self.write("search/worktrees/task/.git", "gitdir: ../../../.git/worktrees/task\n")
        code, rows = self.run_main("why", "Lib.Pkg", "Other.Pkg", "--root", str(self.root / "search"))
        self.assertEqual(1, code)
        reason = "the folder holds another checkout, a clone, submodule, or worktree, which the search skips"
        self.assertEqual([["worktrees/task", reason]], self.lines(rows, "UNREADABLE"))
        self.assertEqual([["App/App.csproj", "sdk", "direct", "listed"]], self.lines(rows, "PROJECT"))
        self.assertEqual([["Other.Pkg"]], self.lines(rows, "MISSING"))

    def test_a_folder_that_cannot_be_listed_is_reported_and_a_search_finding_nothing_names_it(self) -> None:
        self.write("search/App/App.csproj", LIB_PROJECT)
        self.write("search/Locked/Hidden/Hidden.csproj", LIB_PROJECT)
        listing = os.scandir

        def scandir(path: str | os.PathLike[str]) -> object:
            if Path(path).name == "Locked":
                raise PermissionError(13, "Access is denied")
            return listing(path)

        with mock.patch.object(os, "scandir", scandir):
            code, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root / "search"))
            self.assertEqual(
                (1, [["Locked", "the folder cannot be listed: Access is denied"]]),
                (code, self.lines(rows, "UNREADABLE")),
            )
            self.assertEqual([["App/App.csproj", "sdk", "direct", "listed"]], self.lines(rows, "PROJECT"))
            (self.root / "search" / "App" / "App.csproj").unlink()
            code, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root / "search"))
        self.assertEqual(1, code)
        self.assertTrue(rows[-1][0].startswith("FAILED no solution or .csproj found under"), rows[-1][0])
        self.assertTrue(
            rows[-1][0].endswith("not searched: the folder cannot be listed: Access is denied"), rows[-1][0]
        )

    def test_a_hidden_folder_is_never_listed_and_its_projects_are_not_found(self) -> None:
        # A hidden folder holds a tool's state or cache, not the directory's projects, so the search prunes it:
        # listing one at any depth fails this test, and a project inside one is neither found nor reported.
        search = self.root / "search"
        self.write("search/App/App.csproj", LIB_PROJECT)
        for folder in (".tools/Tool", ".idea", "App/.cache/Deep", ".hidden/Nested/More"):
            self.write(f"search/{folder}/Sample.csproj", LIB_PROJECT.replace("Lib.Pkg", "Other.Pkg"))
        listed: list[Path] = []
        scanning, listing = os.scandir, os.listdir

        def scandir(path: str | os.PathLike[str]) -> object:
            listed.append(Path(path))
            return scanning(path)

        def listdir(path: str | os.PathLike[str]) -> list[str]:
            listed.append(Path(path))
            return listing(path)

        with mock.patch.object(os, "scandir", scandir), mock.patch.object(os, "listdir", listdir):
            code, rows = self.run_main("why", "Lib.Pkg", "Other.Pkg", "--root", str(search))
        hidden = [
            path
            for path in listed
            if path.is_relative_to(search) and any(part.startswith(".") for part in path.relative_to(search).parts)
        ]
        self.assertEqual([], hidden)
        self.assertIn(search, listed)
        self.assertEqual([], self.lines(rows, "UNREADABLE"))
        self.assertEqual([["App/App.csproj", "sdk", "direct", "listed"]], self.lines(rows, "PROJECT"))
        self.assertEqual([["Other.Pkg"]], self.lines(rows, "MISSING"))
        self.assertEqual(0, code)

    def test_the_search_stops_at_its_bound_and_names_the_folder_it_stopped_at(self) -> None:
        # Started in a large folder holding no solution, such as a home folder, the search lists at most its bound of
        # folders, the directory included, and reports the next folder it would have listed; with no project found
        # before it, the run fails naming that folder.
        search = self.root / "search"
        for name in ("A", "B", "C", "D"):
            self.write(f"search/{name}/{name}.csproj", LIB_PROJECT)
        with mock.patch.object(dependency_graph, "PROJECT_SEARCH_FOLDER_LIMIT", 3):
            code, rows = self.run_main("why", "Lib.Pkg", "--root", str(search))
        reason = "the search stopped at its bound of 3 folders, before this folder and the folders after it"
        self.assertEqual((1, [["C", reason]]), (code, self.lines(rows, "UNREADABLE")))
        self.assertEqual(
            [["A/A.csproj", "sdk", "direct", "listed"], ["B/B.csproj", "sdk", "direct", "listed"]],
            self.lines(rows, "PROJECT"),
        )
        with mock.patch.object(dependency_graph, "PROJECT_SEARCH_FOLDER_LIMIT", 1):
            code, rows = self.run_main("why", "Lib.Pkg", "--root", str(search))
        self.assertEqual(1, code)
        self.assertEqual(
            f"FAILED no solution or .csproj found under {search}; {search / 'A'} not searched: the search stopped at "
            "its bound of 1 folders, before this folder and the folders after it",
            rows[-1][0],
        )

    def narrowed_failure(self, search: Path, project: str, *, limit: int | None = None) -> str:
        """The last line of a query narrowed to `project`, a path below `search`, with the search's bound at `limit`."""
        with mock.patch.object(dependency_graph, "PROJECT_SEARCH_FOLDER_LIMIT", limit or 10_000):
            code, rows = self.run_main("why", "Lib.Pkg", "--root", str(search), "--project", str(search / project))
        self.assertEqual(1, code)
        return rows[-1][0]

    def test_a_project_named_in_a_folder_the_search_passes_over_fails_naming_that_folder_and_why(self) -> None:
        # --project narrows a query to a project of the root, so a project the search did not reach is not read; the
        # FAILED line names the folder on its way down that the search skips, prunes, or does not enter, and why.
        search = self.root / "search"
        self.write("search/App/App.csproj", LIB_PROJECT)
        self.write("elsewhere/Other/Other.csproj", LIB_PROJECT)
        self.link(self.root / "elsewhere", "search/Linked")
        self.write("search/worktrees/task/Copy/Copy.csproj", LIB_PROJECT)
        self.write("search/worktrees/task/.git", "gitdir: ../../../.git/worktrees/task\n")
        checkout = "the folder holds another checkout, a clone, submodule, or worktree, which the search skips"
        hidden = "the folder is hidden, its name starting with a dot, which the search prunes"
        skipped = "the .NET search skips a folder so named, a version-control, dependency, build-output, or IDE folder"
        cases = {
            ".tools/Tool/Tool.csproj": (".tools", hidden),
            "App/.cache/Deep/Deep.csproj": ("App/.cache", hidden),
            "packages/Some.Pkg/1.0.0/Sample.csproj": ("packages", skipped),
            "App/bin/Debug/Sample.csproj": ("App/bin", skipped),
            "Linked/Other/Other.csproj": ("Linked", LINK_OUT_REASON),
            "worktrees/task/Copy/Copy.csproj": ("worktrees/task", checkout),
        }
        for project, (folder, reason) in cases.items():
            if not (search / project).exists():
                self.write(f"search/{project}", LIB_PROJECT)
            with self.subTest(project=project):
                self.assertEqual(
                    f"FAILED {search / project} lies in {search / folder}, which the search for projects under "
                    f"{search} does not enter: {reason}; pass --root at its solution or its folder",
                    self.narrowed_failure(search, project),
                )
        # A folder the search cannot list is named with the walk's reason too.
        self.write("search/Locked/Inner/Inner.csproj", LIB_PROJECT)
        listing = os.scandir

        def scandir(path: str | os.PathLike[str]) -> object:
            if Path(path).name == "Locked":
                raise PermissionError(13, "Access is denied")
            return listing(path)

        with mock.patch.object(os, "scandir", scandir):
            self.assertEqual(
                f"FAILED {search / 'Locked/Inner/Inner.csproj'} lies in {search / 'Locked'}, which the search for "
                f"projects under {search} does not enter: the folder cannot be listed: Access is denied; pass --root "
                "at its solution or its folder",
                self.narrowed_failure(search, "Locked/Inner/Inner.csproj"),
            )
        # A path that names no existing project below the root, or one outside it, is still no project of the root.
        self.write("outside/Out.csproj", LIB_PROJECT)
        self.write("search/.tools/notes.txt", "notes\n")
        for unlisted in (
            search / ".tools/notes.txt",
            search / ".tools/Tool/Missing.csproj",
            search / ".tools/Nowhere/Missing.csproj",
            search / ".tools/Tool",
            self.root / "outside/Out.csproj",
        ):
            with self.subTest(project=unlisted):
                code, rows = self.run_main("why", "Lib.Pkg", "--root", str(search), "--project", str(unlisted))
                self.assertEqual((1, f"FAILED {unlisted} is not a project of {search}"), (code, rows[-1][0]))
        code, rows = self.run_main("why", "Lib.Pkg", "--root", str(search), "--project", str(search / "App/App.csproj"))
        self.assertEqual(["App/App.csproj", "-", "Lib.Pkg", "graph", "Lib.Pkg (v1.0.0)"], self.lines(rows, "PATH")[0])

    @LINKABLE
    def test_a_project_the_search_found_through_a_link_to_its_file_is_the_one_named_there(self) -> None:
        # The search lists a link to a .csproj as a file and keeps the project under the path it found it at, so
        # --project naming that path narrows to it, past a bound the search reached it before, never blamed on the
        # bound or called no project of the root. Its target lies inside the tree, in a hidden folder the search
        # prunes, so only the link finds it.
        search = self.root / "search"
        self.write("search/.shared/Real.csproj", LIB_PROJECT)
        (search / "A").mkdir(parents=True)
        (search / "A" / "L.csproj").symlink_to(search / ".shared" / "Real.csproj")
        for name in ("m1", "m2"):
            self.write(f"search/{name}/{name}.csproj", LIB_PROJECT)
        for limit in (3, None):
            with self.subTest(limit=limit):
                with mock.patch.object(dependency_graph, "PROJECT_SEARCH_FOLDER_LIMIT", limit or 10_000):
                    code, rows = self.run_main(
                        "why", "Lib.Pkg", "--root", str(search), "--project", str(search / "A/L.csproj")
                    )
                # Past the bound the run still exits 1 for the UNREADABLE line naming m2, and answers.
                bounded = [
                    ["m2", "the search stopped at its bound of 3 folders, before this folder and the folders after it"]
                ]
                self.assertEqual((1, bounded) if limit else (0, []), (code, self.lines(rows, "UNREADABLE")))
                self.assertEqual("SUMMARY", rows[-1][0])
                self.assertEqual(
                    [["A/L.csproj", "-", "Lib.Pkg", "graph", "Lib.Pkg (v1.0.0)"]], self.lines(rows, "PATH")
                )

    @LINKABLE
    def test_a_project_named_through_a_link_to_its_file_is_the_links_whose_references_resolve_from_its_folder(
        self,
    ) -> None:
        # MSBuild reads a linked project from the link's folder, so its references resolve there; with the target
        # listed too, --project naming the link narrows to the link's project, never the target's.
        search = self.root / "search"
        self.write(
            "search/Real.csproj", sdk_project('<ItemGroup><ProjectReference Include="Lib/Lib.csproj" /></ItemGroup>')
        )
        self.write("search/Lib/Lib.csproj", LIB_PROJECT.replace("Lib.Pkg", "RootLib.Pkg"))
        self.write("search/A/Lib/Lib.csproj", LIB_PROJECT.replace("Lib.Pkg", "ALib.Pkg"))
        (search / "A" / "L.csproj").symlink_to(search / "Real.csproj")
        narrowed = str(search / "A/L.csproj")
        _, rows = self.run_main("why", "ALib.Pkg", "--root", str(search), "--project", narrowed)
        self.assertEqual(
            [["A/L.csproj", "-", "ALib.Pkg", "graph", "Lib (project) > ALib.Pkg (v1.0.0)"]], self.lines(rows, "PATH")
        )
        _, rows = self.run_main("why", "RootLib.Pkg", "--root", str(search), "--project", narrowed)
        self.assertEqual(([], [["RootLib.Pkg"]]), (self.lines(rows, "PATH"), self.lines(rows, "MISSING")))

    @unittest.skipIf(sys.platform == "win32", "Windows takes a `..` as text before it follows a link")
    def test_a_project_named_with_a_dot_dot_after_a_link_is_the_one_the_system_opens_there(self) -> None:
        # The system follows a link before the `..` after it, so Linked/../X.csproj opens the X.csproj beside the
        # link's target, outside the root, never the root's own X.csproj that the path reads as text.
        search = self.root / "search"
        self.write("search/X.csproj", LIB_PROJECT.replace("Lib.Pkg", "Root.Pkg"))
        self.write("search/App/App.csproj", LIB_PROJECT)
        self.write("outside/X.csproj", LIB_PROJECT.replace("Lib.Pkg", "Ext.Pkg"))
        self.write("outside/sub/keep.txt", "")
        self.write("other/empty/keep.txt", "")
        self.link(self.root / "outside" / "sub", "search/Linked")
        self.link(self.root / "other" / "empty", "search/Empty")
        self.link(self.root / "gone" / "sub", "search/Dangling")
        for link in ("Linked", "Empty", "Dangling"):
            narrowed = f"{search}/{link}/../X.csproj"
            with self.subTest(link=link):
                code, rows = self.run_main("why", "Root.Pkg", "--root", str(search), "--project", narrowed)
                self.assertEqual((1, f"FAILED {narrowed} is not a project of {search}"), (code, rows[-1][0]))
                self.assertEqual([], self.lines(rows, "PATH"))

    def test_a_dot_dot_before_a_link_keeps_the_link_a_folder_the_path_is_named_through(self) -> None:
        # Only the part up to the last `..` is resolved, so a link after it stays the folder the search passed over,
        # and a solution's project named through that link is still found. The FAILED line names the argument as
        # the script reads it, a path, so with Windows' separators there.
        search = self.root / "search"
        self.write("search/App/App.csproj", LIB_PROJECT)
        self.write("outside/E/E.csproj", LIB_PROJECT)
        self.link(self.root / "outside", "search/Linked")
        with contextlib.chdir(search / "App"):
            for named in ("../Linked/E/E.csproj", "../../search/Linked/E/E.csproj", "../App/../Linked/E/E.csproj"):
                with self.subTest(named=named):
                    code, rows = self.run_main("why", "Lib.Pkg", "--root", str(search), "--project", named)
                    self.assertEqual(
                        (
                            1,
                            f"FAILED {Path(named)} lies in {search / 'Linked'}, which the search for projects under "
                            f"{search} does not enter: {LINK_OUT_REASON}; pass --root at its solution or its folder",
                        ),
                        (code, rows[-1][0]),
                    )
            listed = self.write("search/Listed.sln", solution("Linked\\E\\E.csproj"))
            code, rows = self.run_main("why", "Lib.Pkg", "--root", str(listed), "--project", "../Linked/E/E.csproj")
        # The link leads outside the tree, so the listed project is reported and never read or stat, and, like a
        # solution's entry outside the tree, is no project of the solution.
        failed = f"FAILED {Path('../Linked/E/E.csproj')} is not a project of {listed}"
        self.assertEqual((1, failed, []), (code, rows[-1][0], self.lines(rows, "PATH")))
        [[file, reason]] = self.lines(rows, "UNREADABLE")
        self.assertEqual("Linked/E/E.csproj", file)
        self.assertTrue(reason.startswith(f"{(search / 'Linked').as_posix()} is a link to "), reason)
        self.assertTrue(reason.endswith(f", outside the examined tree {search.as_posix()}, {NOT_FOLLOWED}"), reason)

    def test_a_project_named_past_the_search_bound_fails_naming_the_folder_the_search_stopped_at(self) -> None:
        search = self.root / "search"
        for name in ("A", "B", "C", "D"):
            self.write(f"search/{name}/{name}.csproj", LIB_PROJECT)
        # A linked folder the search reports before its bound is not where it stopped.
        self.write("elsewhere/Other/Other.csproj", LIB_PROJECT)
        self.link(self.root / "elsewhere", "search/Bz")
        bound = "the search stopped at its bound of 3 folders, before this folder and the folders after it"
        self.assertEqual(
            f"FAILED {search / 'C/C.csproj'} lies in {search / 'C'}, which the search for projects under {search} "
            f"does not enter: {bound}; pass --root at its solution or its folder",
            self.narrowed_failure(search, "C/C.csproj", limit=3),
        )
        self.assertEqual(
            f"FAILED {search / 'D/D.csproj'} lies past the search for projects under {search}, which stopped at "
            f"{search / 'C'}: {bound}; pass --root at its solution or its folder",
            self.narrowed_failure(search, "D/D.csproj", limit=3),
        )

    def test_a_search_finding_no_project_names_why_it_passed_over_the_one_named(self) -> None:
        # With no project found at all, the run names why it did not reach the project --project names, rather than
        # only that it found none.
        search = self.root / "search"
        self.write("search/.tools/Tool/Tool.csproj", LIB_PROJECT)
        self.write("search/A/A.csproj", LIB_PROJECT)
        self.write("search/B/B.csproj", LIB_PROJECT)
        hidden = "the folder is hidden, its name starting with a dot, which the search prunes"
        bound = "the search stopped at its bound of 1 folders, before this folder and the folders after it"
        # Like the line for no project found, it ends naming each folder the search did not search.
        self.assertEqual(
            f"FAILED {search / '.tools/Tool/Tool.csproj'} lies in {search / '.tools'}, which the search for projects "
            f"under {search} does not enter: {hidden}; pass --root at its solution or its folder; {search / 'A'} not "
            f"searched: {bound}",
            self.narrowed_failure(search, ".tools/Tool/Tool.csproj", limit=1),
        )
        self.assertEqual(
            f"FAILED {search / 'B/B.csproj'} lies past the search for projects under {search}, which stopped at "
            f"{search / 'A'}: {bound}; pass --root at its solution or its folder; {search / 'A'} not searched: {bound}",
            self.narrowed_failure(search, "B/B.csproj", limit=1),
        )
        # A project the search does not explain, outside the root here, leaves the failure naming what it skipped.
        outside = self.write("Out.csproj", LIB_PROJECT)
        with mock.patch.object(dependency_graph, "PROJECT_SEARCH_FOLDER_LIMIT", 1):
            code, rows = self.run_main("why", "Lib.Pkg", "--root", str(search), "--project", str(outside))
        self.assertEqual(
            (1, f"FAILED no solution or .csproj found under {search}; {search / 'A'} not searched: {bound}"),
            (code, rows[-1][0]),
        )

    def test_a_project_a_solution_does_not_list_is_no_project_of_it_wherever_it_lies(self) -> None:
        # The search's reasons belong to the search alone: a solution root runs none, so a project it does not list
        # is no project of it, in a hidden folder or not.
        self.write("App/App.csproj", LIB_PROJECT)
        self.write(".build/Tool/Tool.csproj", LIB_PROJECT)
        listed = self.write("Listed.sln", solution("App\\App.csproj"))
        project = self.root / ".build/Tool/Tool.csproj"
        code, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root), "--project", str(project))
        self.assertEqual((1, f"FAILED {project} is not a project of {listed}"), (code, rows[-1][0]))

    def test_the_search_is_bounded_at_ten_thousand_folders(self) -> None:
        # The bound the skill and the module docstring state; a home folder holds far more folders than a solution.
        self.assertEqual(10_000, dependency_graph.PROJECT_SEARCH_FOLDER_LIMIT)
        self.assertIn("at most 10000 folders (PROJECT_SEARCH_FOLDER_LIMIT)", dependency_graph.__doc__ or "")
        skill = (SCRIPT.parents[1] / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("the search stops after 10000 folders", skill)

    def test_a_root_holding_a_solution_is_read_as_it_lists_its_projects_with_no_search(self) -> None:
        # The bound and the pruning belong to the search alone: a solution's projects are read wherever it lists
        # them, a hidden folder included, and no folder walk runs.
        self.write("App/App.csproj", LIB_PROJECT)
        self.write(".build/Tool/Tool.csproj", LIB_PROJECT)
        self.write("Listed.sln", solution("App\\App.csproj", ".build\\Tool\\Tool.csproj"))

        def walk_files(*arguments: object, **options: object) -> object:
            raise AssertionError("a root holding a solution is never searched")

        with (
            mock.patch.object(tree_reader, "walk_files", walk_files),
            mock.patch.object(dependency_graph, "PROJECT_SEARCH_FOLDER_LIMIT", 0),
        ):
            for root in (self.root, self.root / "Listed.sln"):
                with self.subTest(root=root.name):
                    code, rows = self.run_main("why", "Lib.Pkg", "--root", str(root))
                    self.assertEqual((0, []), (code, self.lines(rows, "UNREADABLE")))
                    self.assertEqual(
                        [
                            [".build/Tool/Tool.csproj", "sdk", "direct", "listed"],
                            ["App/App.csproj", "sdk", "direct", "listed"],
                        ],
                        self.lines(rows, "PROJECT"),
                    )


class MSBuildEvaluationTests(Fixture):
    """What MSBuild evaluates, read through the script's lines: each case is a shape an earlier reading got wrong."""

    def test_a_version_from_a_property_is_its_value_and_one_the_reader_cannot_settle_is_reported_not_compared(
        self,
    ) -> None:
        # MSBuild gives both references 1.0.0 when the property is set, so there is no conflict. A property no file
        # sets, or one an import the reader does not read may set, leaves the version unknown: it is reported and
        # never compared as the text `$(LibVersion)`, so it makes no conflict with B's 1.0.0 or with another such text.
        framework = "<PropertyGroup><TargetFramework>net8.0</TargetFramework>{0}</PropertyGroup>"
        reference = '<ItemGroup><PackageReference Include="Lib.Pkg"{0}</ItemGroup>'
        attribute = reference.format(' Version="$(LibVersion)" />')
        self.write("B/B.csproj", sdk_project(framework.format("") + reference.format(' Version="1.0.0" />')))
        self.write("A/A.csproj", sdk_project(framework.format("<LibVersion>1.0.0</LibVersion>") + attribute))
        code, rows = self.run_main("conflicts", "--root", str(self.root))
        self.assertEqual((0, [], []), (code, self.lines(rows, "CONFLICT"), self.lines(rows, "UNREADABLE")))
        unsettled = (
            "the Version of {0} Lib.Pkg names a value the reader cannot settle for net8.0, so that Version is not"
            " applied"
        )
        not_read = (
            "the Import of Versions.props is not read: the file it names is not found, so every property is unsettled"
            " after it"
        )
        cases = [
            ("an attribute", framework.format("") + attribute, ["A/A.csproj"], []),
            (
                "a child",
                framework.format("") + reference.format("><Version>$(LibVersion)</Version></PackageReference>"),
                ["A/A.csproj"],
                [],
            ),
            (
                "after an import not read",
                f'<Import Project="Versions.props" />{framework.format("")}{attribute}',
                ["A/A.csproj"],
                [["A/A.csproj", not_read]],
            ),
        ]
        for name, body, projects, imports in cases:
            with self.subTest(version=name):
                self.write("A/A.csproj", sdk_project(body))
                code, rows = self.run_main("conflicts", "--root", str(self.root))
                expected = [*imports, *([project, unsettled.format("PackageReference")] for project in projects)]
                self.assertEqual(
                    (1, [], expected), (code, self.lines(rows, "CONFLICT"), self.lines(rows, "UNREADABLE"))
                )
                _, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root))
                self.assertIn(["A/A.csproj", "-", "Lib.Pkg", "graph", "Lib.Pkg (v?)"], self.lines(rows, "PATH"))
        # Two projects that both write the unsettled text are not in conflict either, whatever the property holds.
        self.write("A/A.csproj", sdk_project(framework.format("") + attribute))
        self.write("B/B.csproj", sdk_project(framework.format("") + attribute))
        code, rows = self.run_main("conflicts", "--root", str(self.root))
        expected = [[project, unsettled.format("PackageReference")] for project in ("A/A.csproj", "B/B.csproj")]
        self.assertEqual((1, [], expected), (code, self.lines(rows, "CONFLICT"), self.lines(rows, "UNREADABLE")))
        # A central PackageVersion's version the reader cannot settle is reported the same way.
        self.write(
            "Directory.Packages.props",
            '<Project><ItemGroup><PackageVersion Include="Lib.Pkg" Version="$(CentralVersion)" />'
            "</ItemGroup></Project>",
        )
        self.write("B/B.csproj", sdk_project(framework.format("") + reference.format(" />")))
        self.write("A/A.csproj", sdk_project(framework.format("") + reference.format(' Version="1.0.0" />')))
        code, rows = self.run_main("conflicts", "--root", str(self.root))
        expected = [["B/B.csproj", unsettled.format("PackageVersion")]]
        self.assertEqual((1, [], expected), (code, self.lines(rows, "CONFLICT"), self.lines(rows, "UNREADABLE")))

    def why_lib_pkg(self, app: str) -> tuple[int, list[list[str]], list[list[str]]]:
        self.write("App/App.csproj", app)
        self.write("Lib/Lib.csproj", LIB_PROJECT)
        code, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root))
        return code, self.lines(rows, "PATH"), self.lines(rows, "UNREADABLE")

    def test_a_legacy_project_leaves_target_framework_unset_so_a_condition_on_it_reads_it_empty(self) -> None:
        # A project that is not SDK-style names its framework by TargetFrameworkVersion; its $(TargetFramework) is
        # empty, so a Remove under '$(TargetFramework)'=='' applies, and a Choose on it takes its When for items.
        legacy = (
            '<Project ToolsVersion="15.0" xmlns="http://schemas.microsoft.com/developer/msbuild/2003">'
            "<PropertyGroup><TargetFrameworkVersion>v4.8</TargetFrameworkVersion></PropertyGroup>{0}</Project>"
        )
        self.write(
            "App/App.csproj",
            legacy.format(
                '<ItemGroup><Reference Include="Old" /><Reference Include="Alpha" /><Reference Include="Beta" />'
                "<Reference Remove=\"Old\" Condition=\"'$(TargetFramework)'==''\" /></ItemGroup>"
                "<Choose><When Condition=\"'$(TargetFramework)'==''\">"
                '<ItemGroup><Reference Remove="Alpha" /></ItemGroup></When>'
                '<Otherwise><ItemGroup><Reference Remove="Beta" /></ItemGroup></Otherwise></Choose>'
            ),
        )
        for name, expected in (
            ("Old", []),
            ("Alpha", []),
            ("Beta", [["App/App.csproj", "-", "Beta", "framework", "-", "-"]]),
        ):
            with self.subTest(name=name):
                code, rows = self.run_main("where", name, "--root", str(self.root))
                self.assertEqual((0, expected, []), (code, self.lines(rows, "WHERE"), self.lines(rows, "UNREADABLE")))
        # A Remove the reader cannot settle names the framework MSBuild builds, not the TargetFrameworkVersion value.
        debug = "'$(Configuration)'=='Debug'"
        self.write(
            "App/App.csproj",
            legacy.format(
                f'<ItemGroup><Reference Include="Old" /><Reference Remove="Old" Condition="{debug}" /></ItemGroup>'
            ),
        )
        code, rows = self.run_main("where", "Old", "--root", str(self.root))
        reason = (
            f"the condition {debug} on the Remove of Reference Old cannot be evaluated for net48, so it is not removed"
        )
        self.assertEqual((1, [["App/App.csproj", reason]]), (code, self.lines(rows, "UNREADABLE")))

    def test_a_framework_only_a_directory_build_props_sets_decides_a_remove(self) -> None:
        # MSBuild imports Directory.Build.props before the project's body, so its framework is the project's.
        self.write("Directory.Build.props", FRAMEWORK_BUILD_PROPS.replace("net8.0", "net472"))
        code, paths, unreadable = self.why_lib_pkg(REMOVING_LIB.format("", "'$(TargetFramework)'=='net472'"))
        self.assertEqual((0, [LIB_OWN], []), (code, paths, unreadable))
        # A props file the reader cannot read leaves the framework unsettled: the Remove is kept and reported.
        self.write("Directory.Build.props", "<!DOCTYPE x><Project />")
        code, paths, unreadable = self.why_lib_pkg(REMOVING_LIB.format("", "'$(TargetFramework)'=='net472'"))
        self.assertEqual((1, [LIB_CHAIN, LIB_OWN]), (code, paths))
        self.assertEqual(
            [
                ["Directory.Build.props", "the document declares a DOCTYPE, which could expand entities without bound"],
                [
                    "App/App.csproj",
                    "the condition '$(TargetFramework)'=='net472' on the Remove of ProjectReference Lib/Lib.csproj "
                    "cannot be evaluated for a build that names no framework, so it is not removed",
                ],
            ],
            unreadable,
        )

    def test_assembly_name_is_the_last_one_set_outside_a_target_whose_condition_holds(self) -> None:
        lib = LIB_PROJECT.replace(
            "</Project>",
            "<PropertyGroup Condition=\"'$(Configuration)'=='Legacy'\"><AssemblyName>Old.Name</AssemblyName>"
            "</PropertyGroup><PropertyGroup><AssemblyName>New.Name</AssemblyName></PropertyGroup>"
            '<Target Name="Rename"><PropertyGroup><AssemblyName>Target.Name</AssemblyName></PropertyGroup></Target>'
            "</Project>",
        )
        self.write("App/App.csproj", REMOVING_LIB.format("", "false"))
        self.write("Lib/Lib.csproj", lib)
        code, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root))
        chain = ["App/App.csproj", "-", "Lib.Pkg", "graph", "New.Name (project) > Lib.Pkg (v1.0.0)"]
        self.assertEqual((0, [chain, LIB_OWN]), (code, self.lines(rows, "PATH")))
        # One the reader cannot settle is reported, and the project is named by its file.
        self.write(
            "Lib/Lib.csproj", lib.replace("<PropertyGroup><AssemblyName>New.Name</AssemblyName></PropertyGroup>", "")
        )
        code, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root))
        self.assertEqual([LIB_CHAIN, LIB_OWN], self.lines(rows, "PATH"))
        reason = "the AssemblyName cannot be settled, so the project is named by its file name Lib"
        self.assertEqual((1, [["Lib/Lib.csproj", reason]]), (code, self.lines(rows, "UNREADABLE")))

    def test_a_choose_in_directory_packages_props_reads_the_framework_as_it_is_before_the_project_body(self) -> None:
        # NuGet's props import the central file before the project's body: a single framework is unset there, and
        # each framework TargetFrameworks names is fixed for its build from the start.
        self.write(
            "Directory.Packages.props",
            "<Project><Choose><When Condition=\"'$(TargetFramework)'==''\"><ItemGroup>"
            '<PackageVersion Include="Lib.Pkg" Version="1.0.0" /></ItemGroup></When><Otherwise><ItemGroup>'
            '<PackageVersion Include="Lib.Pkg" Version="9.0.0" /></ItemGroup></Otherwise></Choose></Project>',
        )
        reference = '<ItemGroup><PackageReference Include="Lib.Pkg" /></ItemGroup>'
        for frameworks, version in (
            ("<TargetFramework>net8.0</TargetFramework>", "1.0.0"),
            ("<TargetFrameworks>net8.0;net472</TargetFrameworks>", "9.0.0"),
        ):
            with self.subTest(version=version):
                self.write("App/App.csproj", sdk_project(f"<PropertyGroup>{frameworks}</PropertyGroup>{reference}"))
                code, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root))
                self.assertEqual(
                    (0, [["App/App.csproj", "-", "Lib.Pkg", "graph", f"Lib.Pkg (v{version})"]]),
                    (code, self.lines(rows, "PATH")),
                )

    def test_an_import_is_read_where_it_sits(self) -> None:
        # The framework common.props sets reaches the Choose after the Import, so its When fails and Lib is kept.
        self.write("common.props", FRAMEWORK_BUILD_PROPS)
        choose = (
            "<Choose><When Condition=\"'$(TargetFramework)'==''\"><PropertyGroup><TargetFramework>net472"
            '</TargetFramework></PropertyGroup><ItemGroup><ProjectReference Remove="../Lib/Lib.csproj" />'
            "</ItemGroup></When><Otherwise><PropertyGroup><Keep>1</Keep></PropertyGroup></Otherwise></Choose>"
        )
        include = '<ItemGroup><ProjectReference Include="../Lib/Lib.csproj" /></ItemGroup>'
        imported = '<Import Project="../common.props" />'
        code, paths, unreadable = self.why_lib_pkg(sdk_project(f"{imported}{include}{choose}"))
        self.assertEqual((0, [LIB_CHAIN, LIB_OWN], []), (code, paths, unreadable))
        # An Import after the Choose sets the framework only after the Choose chose its When.
        code, paths, unreadable = self.why_lib_pkg(sdk_project(f"{include}{choose}{imported}"))
        self.assertEqual((0, [LIB_OWN], []), (code, paths, unreadable))
        # An Import the reader cannot read is reported, and the Choose after it is not chosen either way.
        code, paths, unreadable = self.why_lib_pkg(
            sdk_project(f'<Import Project="$(Elsewhere)/common.props" />{include}{choose}')
        )
        self.assertEqual((1, [LIB_CHAIN, LIB_OWN]), (code, paths))
        self.assertEqual(
            [
                [
                    "App/App.csproj",
                    "the Import of $(Elsewhere)/common.props is not read: its path names a value the reader cannot "
                    "settle, so every property is unsettled after it",
                ],
                [
                    "App/App.csproj",
                    "the condition '$(TargetFramework)'=='' on the Remove of ProjectReference Lib/Lib.csproj cannot "
                    "be evaluated for net472, so it is not removed",
                ],
            ],
            unreadable,
        )

    def test_a_framework_set_from_another_property_is_that_property_s_value(self) -> None:
        tfm = "<PropertyGroup><Tfm>net472</Tfm><TargetFramework>$(Tfm)</TargetFramework></PropertyGroup>"
        for condition in ("$(TargetFramework.StartsWith('net4'))", "$(TargetFramework) == 'net472'"):
            with self.subTest(condition=condition):
                code, paths, unreadable = self.why_lib_pkg(REMOVING_LIB.format(tfm, condition))
                self.assertEqual((0, [LIB_OWN], []), (code, paths, unreadable))
        # A property an Import the reader cannot read may set is unsettled, so the Remove is reported.
        unread = (
            '<Import Project="$(Elsewhere)/tfm.props" />'
            "<PropertyGroup><TargetFramework>$(Tfm)</TargetFramework></PropertyGroup>"
        )
        code, paths, unreadable = self.why_lib_pkg(REMOVING_LIB.format(unread, "$(TargetFramework.StartsWith('net4'))"))
        self.assertEqual((1, [LIB_CHAIN, LIB_OWN]), (code, paths))
        self.assertIn(
            [
                "App/App.csproj",
                "the condition $(TargetFramework.StartsWith('net4')) on the Remove of ProjectReference Lib/Lib.csproj "
                "cannot be evaluated for a build that names no framework, so it is not removed",
            ],
            unreadable,
        )

    def test_the_frameworks_a_project_builds_are_target_frameworks_else_target_framework(self) -> None:
        # An SDK-style project builds TargetFrameworks when it names any, else TargetFramework, and the SDK derives
        # TargetFrameworkVersion: a Remove that holds for every framework built removes everywhere.
        cases = [
            (
                "<PropertyGroup><TargetFramework>net472</TargetFramework>"
                "<TargetFrameworkVersion>v4.7.2</TargetFrameworkVersion></PropertyGroup>",
                "'$(TargetFramework)'=='net472'",
            ),
            (
                "<PropertyGroup><TargetFramework>net8.0</TargetFramework>"
                "<TargetFrameworks>net472;net48</TargetFrameworks></PropertyGroup>",
                "$(TargetFramework.StartsWith('net4'))",
            ),
        ]
        for properties, condition in cases:
            with self.subTest(properties=properties):
                code, paths, unreadable = self.why_lib_pkg(REMOVING_LIB.format(properties, condition))
                self.assertEqual((0, [LIB_OWN], []), (code, paths, unreadable))

    def test_metadata_is_an_attribute_or_the_last_child_whose_condition_holds(self) -> None:
        self.write(
            "Directory.Packages.props",
            '<Project><ItemGroup><PackageVersion Include="Over.Pkg" Version="2.0.0" />'
            '<PackageVersion Include="Cond.Pkg" Version="5.0.0" /></ItemGroup></Project>',
        )
        items = (
            '<ItemGroup><PackageReference Include="Over.Pkg"><VersionOverride>3.0.0</VersionOverride>'
            '</PackageReference><PackageReference Include="Cond.Pkg">'
            "<VersionOverride Condition=\"'$(TargetFramework)'=='net472'\">1.0.0</VersionOverride>"
            "<VersionOverride Condition=\"'$(TargetFramework)'=='net8.0'\">4.0.0</VersionOverride>"
            '</PackageReference><PackageReference Include="Twice.Pkg"><Version>1.0.0</Version>'
            "<Version>2.0.0</Version></PackageReference>"
            '<Reference Include="Hinted" HintPath="../libs/Hinted.dll" /></ItemGroup>'
        )
        framework = "<PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>"
        self.write("App/App.csproj", sdk_project(f"{framework}{items}"))
        code, rows = self.run_main("why", "Over.Pkg", "Cond.Pkg", "Twice.Pkg", "Hinted", "--root", str(self.root))
        app = "App/App.csproj"
        self.assertEqual(
            [
                [app, "-", "Over.Pkg", "graph", "Over.Pkg (v3.0.0)"],
                [app, "-", "Cond.Pkg", "graph", "Cond.Pkg (v4.0.0)"],
                [app, "-", "Twice.Pkg", "graph", "Twice.Pkg (v2.0.0)"],
                [app, "-", "Hinted", "graph", "Hinted (assembly)"],
            ],
            self.lines(rows, "PATH"),
        )
        self.assertEqual((0, []), (code, self.lines(rows, "UNREADABLE")))
        _, rows = self.run_main("where", "Hinted", "--root", str(self.root))
        self.assertEqual([[app, "-", "Hinted", "reference", "-", "../libs/Hinted.dll"]], self.lines(rows, "WHERE"))
        # A metadata condition the reader cannot settle is reported for the build that reads it, and not applied.
        debug = "'$(Configuration)'=='Debug'"
        unsettled = items.replace("<VersionOverride>3.0.0", f'<VersionOverride Condition="{debug}">3.0.0')
        self.write("App/App.csproj", sdk_project(f"{framework}{unsettled}"))
        self.write("App/obj/project.assets.json", json.dumps({"version": 3, "targets": {"net8.0": {}}, "project": {}}))
        code, rows = self.run_main("why", "Over.Pkg", "--root", str(self.root))
        self.assertEqual([[app, "net8.0", "Over.Pkg", "graph", "Over.Pkg (v2.0.0)"]], self.lines(rows, "PATH"))
        reason = (
            f"the condition {debug} on the VersionOverride of PackageReference Over.Pkg cannot be evaluated for "
            "net8.0, so that VersionOverride is not applied"
        )
        self.assertEqual((1, [[app, reason]]), (code, self.lines(rows, "UNREADABLE")))

    def test_property_item_and_metadata_names_are_matched_without_case(self) -> None:
        body = (
            "<PropertyGroup><targetframeworks>net472;net48</targetframeworks></PropertyGroup><ItemGroup>"
            '<packagereference Include="Case.Pkg"><version>3.1.0</version></packagereference>'
            '<ProjectReference Include="../Lib/Lib.csproj" />'
            "<ProjectReference Remove=\"../Lib/Lib.csproj\" Condition=\"'$(TargetFramework)'=='net472' or "
            "'$(TargetFramework)'=='net48'\" /></ItemGroup>"
        )
        self.write("App/App.csproj", sdk_project(body))
        self.write("Lib/Lib.csproj", LIB_PROJECT)
        code, rows = self.run_main(
            "why", "Case.Pkg", "Lib.Pkg", "--project", str(self.root / "App" / "App.csproj"), "--root", str(self.root)
        )
        self.assertEqual(
            (0, [["App/App.csproj", "-", "Case.Pkg", "graph", "Case.Pkg (v3.1.0)"]], [["Lib.Pkg"]]),
            (code, self.lines(rows, "PATH"), self.lines(rows, "MISSING")),
        )

    def test_a_global_package_reference_is_a_package_reference_of_every_project(self) -> None:
        self.write(
            "Directory.Packages.props",
            "<Project><PropertyGroup><ManagePackageVersionsCentrally>true</ManagePackageVersionsCentrally>"
            '</PropertyGroup><ItemGroup><GlobalPackageReference Include="Global.Analyzer" Version="1.2.0" />'
            "</ItemGroup></Project>",
        )
        self.write(
            "App/App.csproj", CORE_PROJECT.replace('<PackageReference Include="Quill.Http" Version="1.2.0" />', "")
        )
        code, rows = self.run_main("why", "Global.Analyzer", "--root", str(self.root))
        self.assertEqual(
            (0, [["App/App.csproj", "-", "Global.Analyzer", "graph", "Global.Analyzer (v1.2.0)"]]),
            (code, self.lines(rows, "PATH")),
        )

    def test_a_remove_in_an_inner_choose_s_branch_it_did_not_take_is_never_applied(self) -> None:
        # The outer When holds and the inner When, entered with the framework still unset, holds too, so the inner
        # Otherwise's Remove is never applied, though the inner When sets the framework it tested.
        choose = (
            "<Choose><When Condition=\"'$(TargetFramework)'==''\"><Choose>"
            "<When Condition=\"'$(TargetFramework)'==''\"><PropertyGroup><TargetFramework>net8.0</TargetFramework>"
            '</PropertyGroup></When><Otherwise><ItemGroup><ProjectReference Remove="../Lib/Lib.csproj" />'
            "</ItemGroup></Otherwise></Choose></When></Choose>"
        )
        include = '<ItemGroup><ProjectReference Include="../Lib/Lib.csproj" /></ItemGroup>'
        code, paths, unreadable = self.why_lib_pkg(sdk_project(f"{include}{choose}"))
        self.assertEqual((0, [LIB_CHAIN, LIB_OWN], []), (code, paths, unreadable))
        self.write("App/obj/project.assets.json", json.dumps({"version": 3, "targets": {"net8.0": {}}, "project": {}}))
        code, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root))
        self.assertEqual([["App/App.csproj", "net8.0", *LIB_CHAIN[2:]], LIB_OWN], self.lines(rows, "PATH"))

    def test_a_when_chosen_before_an_unsettled_framework_assignment_keeps_its_items(self) -> None:
        # The Choose is entered with the framework unset, so its When holds whatever a later group under a
        # condition the reader cannot settle sets, and its items count for the framework that group names.
        body = (
            "<Choose><When Condition=\"'$(TargetFramework)'==''\"><ItemGroup><Reference Include=\"Kept\" />"
            "</ItemGroup></When></Choose><PropertyGroup Condition=\"'$(Configuration)'=='Debug'\">"
            "<TargetFramework>net8.0</TargetFramework></PropertyGroup>"
        )
        self.write("App/App.csproj", sdk_project(body))
        self.write("App/obj/project.assets.json", json.dumps({"version": 3, "targets": {"net8.0": {}}, "project": {}}))
        code, rows = self.run_main("where", "Kept", "--root", str(self.root))
        self.assertEqual([["App/App.csproj", "net8.0", "Kept", "framework", "-", "-"]], self.lines(rows, "WHERE"))
        self.assertEqual((0, []), (code, self.lines(rows, "UNREADABLE")))

    def test_with_no_usable_restore_each_unsettled_remove_is_reported_once(self) -> None:
        # An assets file that is not JSON, or that restored no framework, leaves the project's one target, whose
        # Remove the reader cannot settle is reported once, beside the assets file's own line.
        debug = "'$(Configuration)'=='Debug'"
        reason = (
            f"the condition {debug} on the Remove of ProjectReference Lib/Lib.csproj cannot be evaluated for "
            "{0}, so it is not removed"
        )
        self.write("App/App.csproj", REMOVING_PROJECT.format(debug))
        self.write("Lib/Lib.csproj", LIB_PROJECT)
        for text, assets_line in (("{not json", True), (json.dumps({"version": 3, "targets": {}}), False)):
            with self.subTest(assets=text):
                self.write("App/obj/project.assets.json", text)
                code, rows = self.run_main("why", "Lib.Pkg", "--root", str(self.root))
                unreadable = self.lines(rows, "UNREADABLE")
                self.assertEqual(
                    ["App/obj/project.assets.json"] if assets_line else [],
                    [file for file, _ in unreadable if "assets" in file],
                )
                self.assertEqual(
                    [["App/App.csproj", reason.format("net8.0")]],
                    [row for row in unreadable if row[0] == "App/App.csproj"],
                )
                self.assertEqual((1, [LIB_CHAIN, LIB_OWN]), (code, self.lines(rows, "PATH")))

    def test_a_cut_chain_names_every_framework_it_holds_for(self) -> None:
        # Two chains hold for both frameworks; the limit prints the first, and the one cut names both.
        label = "src/Harbor.Core/Harbor.Core.csproj"
        self.write(
            label,
            CORE_PROJECT.replace(
                "<TargetFramework>net8.0</TargetFramework>", "<TargetFrameworks>net8.0;net9.0</TargetFrameworks>"
            ),
        )
        direct = {
            "dependencies": {
                "Lantern.Json": {"target": "Package", "version": "[12.0.3, )"},
                "Quill.Http": {"target": "Package", "version": "[1.2.0, )"},
            }
        }
        packages = {
            "Lantern.Json/12.0.3": {"type": "package"},
            "Quill.Http/1.2.0": {"type": "package", "dependencies": {"Lantern.Json": "12.0.3"}},
        }
        assets = {
            "version": 3,
            "targets": dict.fromkeys(("net8.0", "net9.0"), packages),
            "project": {"frameworks": {"net8.0": direct, "net9.0": direct}},
        }
        self.write("src/Harbor.Core/obj/project.assets.json", json.dumps(assets))
        original = dependency_graph.PATH_LIMIT
        dependency_graph.PATH_LIMIT = 1
        self.addCleanup(setattr, dependency_graph, "PATH_LIMIT", original)
        _, rows = self.run_main("why", "Lantern.Json", "--root", str(self.root))
        self.assertEqual(
            [[label, "net8.0;net9.0", "Lantern.Json", "graph", "Lantern.Json (v12.0.3)"]], self.lines(rows, "PATH")
        )
        self.assertEqual([[label, "net8.0;net9.0", "Lantern.Json", "1"]], self.lines(rows, "TRUNCATED"))


@contextlib.contextmanager
def unlistable(folder: Path) -> Iterator[None]:
    """`folder` as one whose listing is refused: os.scandir and os.listdir raise PermissionError naming it, so
    Path.iterdir raises on every supported Python. Its stat, and every other folder, are read as they are."""

    def refusing(real: Callable[..., Any]) -> Callable[..., Any]:
        def call(path: Any = ".", *rest: Any, **options: Any) -> Any:
            if isinstance(path, (str, os.PathLike)) and Path(path) == folder:
                raise PermissionError(13, "Access is denied", str(path))
            return real(path, *rest, **options)

        return call

    with contextlib.ExitStack() as stack:
        for name in ("scandir", "listdir"):
            stack.enter_context(mock.patch.object(os, name, refusing(getattr(os, name))))
        yield


@contextlib.contextmanager
def stat_through_fails(target: Path) -> Iterator[None]:
    """A stat through links of `target` alone fails, while its own link state still reads, so the tree's containment
    check passes it and the reader's own stat is the one that fails; Path's presence predicates answer False for it,
    as Python 3.14 and later do there."""
    real_stat, real_exists, real_is_file = Path.stat, Path.exists, Path.is_file

    def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if path == target and follow_symlinks:
            raise PermissionError(13, "Access is denied", str(path))
        return real_stat(path, follow_symlinks=follow_symlinks)

    def exists(path: Path, *rest: Any, **options: Any) -> bool:
        return False if path == target else real_exists(path, *rest, **options)

    def is_file(path: Path, *rest: Any, **options: Any) -> bool:
        return False if path == target else real_is_file(path, *rest, **options)

    with (
        mock.patch.object(Path, "stat", stat),
        mock.patch.object(Path, "exists", exists),
        mock.patch.object(Path, "is_file", is_file),
    ):
        yield


EVALUATED_PROJECT = (
    '<Project Sdk="Microsoft.NET.Sdk">\n'
    '  <Import Project="Local.props" />\n'
    "  <PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>\n"
    '  <ItemGroup><PackageReference Include="Quill.Http" Version="1.2.0" /></ItemGroup>\n'
    "  <ItemGroup Condition=\"Exists('extra.marker')\">"
    '<PackageReference Include="Quill.Extra" Version="1.0.0" /></ItemGroup>\n'
    "</Project>\n"
)


class PresenceReadTests(Fixture):
    """Each reader that chooses among a folder's entries, or walks up for one, tells a file, a folder, and nothing
    apart, and refuses an entry it cannot stat or a folder it cannot list rather than reading it as absent."""

    def test_the_root_chooses_the_one_solution_file_and_refuses_a_child_it_cannot_stat(self) -> None:
        (self.root / "Folder.sln").mkdir()
        solution = self.write("Real.sln", "")
        resolved, base, projects = dependency_graph.resolve_root(self.root, [])
        self.assertEqual((solution, self.root, []), (resolved, base, projects))
        locked = self.write("Locked.sln", "")
        with stat_failing_at(locked), self.assertRaises(dependency_graph.Failed) as raised:
            dependency_graph.resolve_root(self.root, [])
        self.assertEqual(f"{locked} cannot be examined: Access is denied", str(raised.exception))
        # Only an entry named as a solution is examined, so one named otherwise whose stat fails refuses nothing.
        locked.unlink()
        with stat_failing_at(self.write("Locked.txt", "")):
            self.assertEqual((solution, self.root, []), dependency_graph.resolve_root(self.root, []))

    def test_the_root_folder_or_a_solution_in_it_it_cannot_examine_is_named_though_the_error_names_no_file(
        self,
    ) -> None:
        self.write("App/App.csproj", LEGACY_APP_PROJECT)
        listed = self.write("Listed.sln", solution("App\\App.csproj"))
        for owner, name, target in (
            (os, "scandir", self.root),
            (file_presence, "is_present", listed),
            (file_presence, "is_present", self.root),
        ):
            with self.subTest(f"{name} {target.name if target != self.root else 'the root'}"):
                with failing_without_a_file(owner, name, target), self.assertRaises(dependency_graph.Failed) as raised:
                    dependency_graph.resolve_root(self.root, [])
                self.assertEqual(f"{target} cannot be examined: Access is denied", str(raised.exception))

    def test_a_checkout_marker_above_the_root_it_cannot_examine_is_named_though_the_error_names_no_file(self) -> None:
        # The solution's folder is examined while the root is resolved, and a searched folder's once it is.
        self.write("listed/App/App.csproj", LEGACY_APP_PROJECT)
        self.write("listed/Listed.sln", solution("App\\App.csproj"))
        self.write("searched/App/App.csproj", LEGACY_APP_PROJECT)
        marker = self.root / TEST_MARKER
        for root in ("listed/Listed.sln", "listed", "searched"):
            with (
                self.subTest(root),
                mock.patch.object(msbuild_reader, "CHECKOUT_MARKER", TEST_MARKER),
                failing_without_a_file(msbuild_reader, "is_occupied", marker),
            ):
                code, rows = self.run_main("conflicts", "--root", str(self.root / root))
            self.assertEqual((1, f"FAILED {marker} cannot be examined: Access is denied"), (code, rows[-1][0]))

    def test_a_graph_file_it_cannot_examine_is_named_whatever_file_the_error_names(self) -> None:
        root = self.mixed_solution()
        target = self.root / "out" / "graph.mmd"
        target.parent.mkdir()
        target.write_bytes(b"graph LR\n  kept\n")
        for name, failing in (
            ("naming no file", failing_without_a_file(Path, "stat", target)),
            ("naming the file", stat_failing_at(target)),
        ):
            with self.subTest(name), failing:
                code, rows = self.run_main("graph", "--output", str(target), "--root", str(root))
            self.assertEqual((1, f"FAILED {target} cannot be examined: Access is denied"), (code, rows[-1][0]))
            self.assertEqual(b"graph LR\n  kept\n", target.read_bytes())

    @unittest.skipIf(sys.platform == "win32", "a link loop, which test_path_containment reads there for every caller")
    def test_an_output_that_is_a_symbolic_link_loop_is_refused_naming_it(self) -> None:
        root = self.mixed_solution()
        loop = self.root / "loop.mmd"
        loop.symlink_to(loop)
        code, rows = self.run_main("graph", "--output", str(loop), "--root", str(root))
        self.assertEqual(
            (1, f"FAILED {loop} cannot be examined: Too many levels of symbolic links"), (code, rows[-1][0])
        )
        self.assertTrue(loop.is_symlink(), "the loop is left as it was")

    @unittest.skipIf(sys.platform == "win32", "a link loop, which test_path_containment reads there for every caller")
    def test_a_root_or_project_that_is_a_symbolic_link_loop_is_refused_naming_it(self) -> None:
        solution_file = self.mixed_solution()
        loop = self.root / "Loop"
        loop.symlink_to(loop)
        code, rows = self.run_main("conflicts", "--root", str(loop))
        self.assertEqual(
            (1, f"FAILED {loop} cannot be examined: Too many levels of symbolic links"), (code, rows[-1][0])
        )
        code, rows = self.run_main("conflicts", "--root", str(solution_file), "--project", str(loop))
        self.assertEqual((1, f"FAILED {loop} is not a project of {solution_file}"), (code, rows[-1][0]))

    def test_the_cache_keeps_a_folder_drops_a_file_or_nothing_and_refuses_one_it_cannot_stat(self) -> None:
        home = self.root / "home"
        (home / ".nuget" / "packages").mkdir(parents=True)
        configured = self.root / "configured"
        configured.mkdir()
        file = self.write("cache.txt", "")
        with mock.patch.object(Path, "home", return_value=home):
            for value, expected in (
                (str(configured), [configured, home / ".nuget" / "packages"]),
                (str(file), [home / ".nuget" / "packages"]),
                (str(self.root / "missing"), [home / ".nuget" / "packages"]),
            ):
                with self.subTest(value=value), mock.patch.dict(os.environ, {"NUGET_PACKAGES": value}):
                    self.assertEqual(expected, dependency_graph.nuget_cache())
            with (
                mock.patch.dict(os.environ, {"NUGET_PACKAGES": str(configured)}),
                stat_failing_at(configured),
                self.assertRaises(msbuild_reader.Unreadable) as raised,
            ):
                dependency_graph.nuget_cache()
        self.assertEqual((configured, "Access is denied"), (raised.exception.file, raised.exception.reason))

    def test_a_relative_cache_or_home_is_never_read_under_the_working_directory(self) -> None:
        # NUGET_PACKAGES and the home were read as given, so a relative one named a folder under the working
        # directory: the variable is passed over, and the home is refused by its variable's name.
        home = self.root / "home"
        (home / ".nuget" / "packages").mkdir(parents=True)
        (self.root / "configured").mkdir()
        with (
            contextlib.chdir(self.root),
            mock.patch.object(Path, "home", return_value=home),
            mock.patch.dict(os.environ, {"NUGET_PACKAGES": "configured"}),
        ):
            self.assertEqual([home / ".nuget" / "packages"], dependency_graph.nuget_cache())
        with (
            contextlib.chdir(self.root),
            mock.patch.object(Path, "home", return_value=Path("home")),
            mock.patch.dict(os.environ, {"NUGET_PACKAGES": ""}),
            self.assertRaises(dependency_graph.Failed) as raised,
        ):
            dependency_graph.nuget_cache()
        self.assertIn("'home', which is not an absolute path", str(raised.exception))

    def test_the_packages_folder_passes_over_a_file_and_refuses_one_it_cannot_stat(self) -> None:
        project = self.root / "src" / "App"
        project.mkdir(parents=True)
        (self.root / "packages").mkdir()
        self.write("src/packages", "not a folder")
        self.assertEqual(self.root / "packages", dependency_graph.packages_folder(project, self.root, self.root))
        nearer = project / "packages"
        with stat_failing_at(nearer), self.assertRaises(msbuild_reader.Unreadable) as raised:
            dependency_graph.packages_folder(project, self.root, self.root)
        self.assertEqual((nearer, "Access is denied"), (raised.exception.file, raised.exception.reason))

    def test_a_package_folder_it_cannot_list_or_stat_is_unreadable_never_a_package_not_unpacked(self) -> None:
        packages = self.root / "packages"
        (packages / "Lantern.Core.2.0.0").mkdir(parents=True)
        other = self.root / "other"
        other.mkdir()
        self.write("other/Lantern.Core.2.0.0", "a file of the folder's name")
        self.assertEqual(
            packages / "Lantern.Core.2.0.0",
            dependency_graph.package_directory([other, packages], "Lantern.Core", "2.0.0", self.root),
        )
        with unlistable(packages), self.assertRaises(msbuild_reader.Unreadable) as raised:
            dependency_graph.package_directory([packages], "Lantern.Core", "2.0.0", self.root)
        self.assertEqual((packages, "Access is denied"), (raised.exception.file, raised.exception.reason))
        unpacked = packages / "Lantern.Core.2.0.0"
        with stat_failing_at(unpacked), self.assertRaises(msbuild_reader.Unreadable) as raised:
            dependency_graph.package_directory([packages], "Lantern.Core", "2.0.0", self.root)
        self.assertEqual(unpacked, raised.exception.file)

    def test_a_package_folder_it_cannot_read_is_an_unreadable_row_and_its_nuspec_edges_are_left_out(self) -> None:
        root = self.mixed_solution()
        through_nuspec = ["src/Harbor.Web/Harbor.Web.csproj", "-", "Lantern.Json", "graph"]
        nuspec_path = [*through_nuspec, "Lantern.Core (v2.0.0) > Lantern.Json (v13.0.1)"]
        code, rows = self.run_main("why", "Lantern.Json", "--root", str(root))
        self.assertIn(nuspec_path, self.lines(rows, "PATH"))
        packages = self.root / "packages"
        unpacked = packages / "Lantern.Core.2.0.0"
        # A folder it cannot list leaves the project no nuspec node at all; one package it cannot stat leaves out that
        # package's node, and the edges through it, while the other package's node stays.
        for label, failing, shown, source in (
            ("listing", unlistable(packages), "packages", "direct"),
            ("stat", stat_failing_at(unpacked), "packages/Lantern.Core.2.0.0", "nuspec"),
            ("nuspec listing", unlistable(unpacked), "packages/Lantern.Core.2.0.0", "nuspec"),
            (
                "packages folder",
                stat_failing_at(self.root / "src" / "Harbor.Web" / "packages"),
                "src/Harbor.Web/packages",
                "direct",
            ),
        ):
            with self.subTest(label), failing:
                code, rows = self.run_main("why", "Lantern.Json", "--root", str(root))
            self.assertEqual(1, code)
            self.assertEqual([[shown, "Access is denied"]], self.lines(rows, "UNREADABLE"))
            web = ["src/Harbor.Web/Harbor.Web.csproj", "legacy", source, "listed"]
            self.assertIn(web, self.lines(rows, "PROJECT"))
            self.assertNotIn(nuspec_path, self.lines(rows, "PATH"))

    def answered(self, root: Path, failing: Any) -> list[list[str]]:
        """The rows `why Lantern.Json` gives with `failing` in force, after holding that the query still answered:
        every project row, no FAILED line, and a path for the package."""
        with failing:
            code, rows = self.run_main("why", "Lantern.Json", "--root", str(root))
        self.assertEqual(1, code)
        self.assertEqual([], self.lines(rows, "FAILED"))
        self.assertEqual(
            [
                "src/Harbor.Core/Harbor.Core.csproj",
                "src/Harbor.Tests/Harbor.Tests.csproj",
                "src/Harbor.Web/Harbor.Web.csproj",
            ],
            [row[0] for row in self.lines(rows, "PROJECT")],
        )
        self.assertTrue(self.lines(rows, "PATH"))
        return rows

    def test_a_packages_config_or_assets_file_it_cannot_stat_is_an_unreadable_row(self) -> None:
        root = self.mixed_solution()
        for path, shown in (
            (self.root / "src" / "Harbor.Web" / "packages.config", "src/Harbor.Web/packages.config"),
            (
                self.root / "src" / "Harbor.Core" / "obj" / "project.assets.json",
                "src/Harbor.Core/obj/project.assets.json",
            ),
        ):
            with self.subTest(shown):
                rows = self.answered(root, stat_failing_at(path))
                self.assertEqual([[shown, "Access is denied"]], self.lines(rows, "UNREADABLE"))

    def test_an_assembly_folder_it_cannot_list_is_an_unreadable_row_against_its_package(self) -> None:
        root = self.mixed_solution()
        lib = self.root / "packages" / "Lantern.Core.2.0.0" / "lib" / "net45"
        rows = self.answered(root, unlistable(lib))
        self.assertEqual(
            [["packages/Lantern.Core.2.0.0/lib/net45", "Access is denied"]], self.lines(rows, "UNREADABLE")
        )

    def test_a_file_above_a_project_a_property_function_cannot_stat_is_an_unreadable_row(self) -> None:
        self.write(
            "src/App/App.csproj",
            '<Project Sdk="Microsoft.NET.Sdk">\n'
            "  <Import Project=\"$([MSBuild]::GetPathOfFileAbove('Shared.props', '$(MSBuildThisFileDirectory)'))\" />\n"
            "  <PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>\n"
            '  <ItemGroup><PackageReference Include="Quill.Http" Version="1.2.0" /></ItemGroup>\n'
            "</Project>\n",
        )
        self.write("Shared.props", "<Project />")
        with stat_failing_at(self.root / "src" / "App" / "Shared.props"):
            code, rows = self.run_main("why", "Quill.Http", "--root", str(self.root))
        self.assertEqual(1, code)
        self.assertEqual([], self.lines(rows, "FAILED"))
        self.assertIn(["src/App/Shared.props", "Access is denied"], self.lines(rows, "UNREADABLE"))
        self.assertEqual([["src/App/App.csproj", "sdk", "direct", "listed"]], self.lines(rows, "PROJECT"))
        self.assertEqual(
            [["src/App/App.csproj", "-", "Quill.Http", "graph", "Quill.Http (v1.2.0)"]], self.lines(rows, "PATH")
        )

    def test_an_import_or_an_exists_condition_it_cannot_stat_is_an_unreadable_row_never_not_found(self) -> None:
        # An Import whose file it cannot stat names the stat's reason, never "not found"; an Exists() condition on a
        # path it cannot stat is reported and left unsettled, never answered False. Exists() reads the path itself, not
        # through a link, as MSBuild does, so its stat fails for the path, where the Import's fails through links.
        self.write("src/App/App.csproj", EVALUATED_PROJECT)
        self.write("src/App/Local.props", "<Project />")
        self.write("src/App/extra.marker", "")
        for shown, failing in (("src/App/Local.props", stat_through_fails), ("src/App/extra.marker", stat_failing_at)):
            with self.subTest(shown), failing(self.root / shown):
                code, rows = self.run_main("why", "Quill.Http", "--root", str(self.root))
            self.assertEqual(1, code)
            self.assertEqual([[shown, "Access is denied"]], self.lines(rows, "UNREADABLE"))
            self.assertEqual([["src/App/App.csproj", "sdk", "direct", "listed"]], self.lines(rows, "PROJECT"))
            self.assertEqual(
                [["src/App/App.csproj", "-", "Quill.Http", "graph", "Quill.Http (v1.2.0)"]], self.lines(rows, "PATH")
            )

    def test_a_props_file_above_a_project_it_cannot_stat_is_an_unreadable_row(self) -> None:
        root = self.mixed_solution()
        self.write("Directory.Build.props", "<Project />")
        props = self.root / "src" / "Directory.Build.props"
        rows = self.answered(root, stat_failing_at(props))
        self.assertEqual([["src/Directory.Build.props", "Access is denied"]], self.lines(rows, "UNREADABLE"))
        # Each project is still read from its own file, never left as one that could not be read.
        self.assertEqual(
            [
                ["src/Harbor.Core/Harbor.Core.csproj", "sdk", "assets", "listed"],
                ["src/Harbor.Tests/Harbor.Tests.csproj", "sdk", "direct", "listed"],
                ["src/Harbor.Web/Harbor.Web.csproj", "legacy", "nuspec", "listed"],
            ],
            self.lines(rows, "PROJECT"),
        )

    def test_a_root_or_listed_project_it_cannot_stat_is_refused_with_its_reason(self) -> None:
        root = self.mixed_solution()
        with stat_failing_at(root), self.assertRaises(dependency_graph.Failed) as raised:
            dependency_graph.resolve_root(root, [])
        self.assertEqual(f"{root} cannot be examined: Access is denied", str(raised.exception))
        listed = self.root / "src" / "Harbor.Core" / "Harbor.Core.csproj"
        unreadable: list[tuple[Path, str]] = []
        with stat_failing_at(listed):
            _, _, projects = dependency_graph.resolve_root(root, unreadable)
        self.assertNotIn(listed, projects)
        self.assertEqual([(listed, "Access is denied")], unreadable)

    def test_a_listed_project_it_cannot_examine_is_named_with_its_error_and_the_ones_after_it_are_still_read(
        self,
    ) -> None:
        first = self.write("A/A.csproj", LEGACY_APP_PROJECT)
        second = self.write("B/B.csproj", LEGACY_APP_PROJECT)
        listed = self.write("Listed.sln", solution("A\\A.csproj", "B\\B.csproj"))
        real = file_presence.is_there

        def is_there(path: Path) -> bool:
            if path == first:
                # An error with no strerror, whose message is its reason.
                raise OSError("the stat gave up")
            return real(path)

        unreadable: list[tuple[Path, str]] = []
        with mock.patch.object(file_presence, "is_there", is_there):
            _, _, projects = dependency_graph.resolve_root(listed, unreadable)
        self.assertEqual(([second], [(first, "the stat gave up")]), (projects, unreadable))

    def test_a_nuget_cache_named_through_a_link_is_resolved_and_its_packages_read_where_it_lies(self) -> None:
        # NUGET_PACKAGES names a link (a junction on Windows) to the cache, as a CI cache often is: the cache folder is
        # resolved before a reader is bound to it, so its packages are found and read, and only a link inside the
        # cache that leads out of it would be refused.
        real = self.root / "caches" / "packages"
        (real / "Lantern.Core" / "1.0.0").mkdir(parents=True)
        linked = self.root / "linked-cache"
        link_folder(real, linked)
        self.addCleanup(remove_link, linked)
        with (
            mock.patch.object(Path, "home", return_value=self.root / "home"),
            mock.patch.dict(os.environ, {"NUGET_PACKAGES": str(linked)}),
        ):
            folders = dependency_graph.nuget_cache()
        self.assertEqual([real], folders)
        self.assertEqual(
            real / "Lantern.Core" / "1.0.0",
            dependency_graph.package_directory(folders, "Lantern.Core", "1.0.0", self.root / "solution"),
        )

    def test_a_cache_package_whose_lib_links_elsewhere_inside_the_cache_is_read_through_the_cache_s_reader(
        self,
    ) -> None:
        # The package's lib is a folder link (a junction on Windows) to another folder of the same cache: the package
        # is read through the cache folder's reader, so a link that stays inside the cache is followed and its
        # assemblies read, as the docs state, never refused as leading out of the package's own folder.
        cache = self.root / "home" / ".nuget" / "packages"
        package = cache / "Lantern.Core" / "1.0.0"
        package.mkdir(parents=True)
        (package / "lantern.core.nuspec").write_text(
            "<package><metadata><id>Lantern.Core</id><version>1.0.0</version></metadata></package>", encoding="utf-8"
        )
        shared = cache / "shared" / "lib"
        (shared / "net8.0").mkdir(parents=True)
        (shared / "net8.0" / "Lantern.Core.dll").write_text("", encoding="utf-8")
        link_folder(shared, package / "lib")
        self.addCleanup(remove_link, package / "lib")
        tree = self.root / "solution"
        tree.mkdir()
        graph = dependency_graph.Graph(tree, tree, tree)
        node = dependency_graph.nuspec_node(
            graph, [cache], msbuild_reader.PackageRef("Lantern.Core", "1.0.0", "central")
        )
        self.assertEqual([], graph.unreadable)
        self.assertIsNotNone(node)
        assert node is not None
        self.assertEqual(("Lantern.Core", "1.0.0", ("Lantern.Core",)), (node.id, node.version, node.assemblies))

    def test_a_package_in_the_nuget_cache_that_a_link_leads_out_of_the_cache_is_unreadable_and_never_followed(
        self,
    ) -> None:
        # The NuGet cache lies outside the examined tree, so it is read through a reader bound to the cache folder:
        # Lantern.Core there is a folder link (a junction on Windows) to a folder outside the cache, which is reported
        # naming the link and never listed or stat, where it was read through before.
        cache = self.root / "home" / ".nuget" / "packages"
        cache.mkdir(parents=True)
        elsewhere = self.root / "elsewhere"
        (elsewhere / "1.0.0").mkdir(parents=True)
        (elsewhere / "1.0.0" / "lantern.core.nuspec").write_text("<package />", encoding="utf-8")
        linked = cache / "Lantern.Core"
        link_folder(elsewhere, linked)
        self.addCleanup(remove_link, linked)
        reason = (
            f"{linked.as_posix()} is a link to {elsewhere.as_posix()}, outside the examined tree {cache.as_posix()}, "
            "which the reader does not follow"
        )
        touched: list[tuple[str, bool]] = []
        with recording_follows(touched), self.assertRaises(msbuild_reader.Unreadable) as raised:
            dependency_graph.package_directory([cache], "Lantern.Core", "1.0.0", self.root / "solution")
        self.assertEqual((linked, reason), (raised.exception.file, raised.exception.reason))
        self.assertEqual([], followed_through(touched, [linked], elsewhere))

    def test_a_packages_search_from_a_project_folder_a_link_leads_out_of_is_unreadable_never_raised_past_it(
        self,
    ) -> None:
        # The climb starts at the project's folder, here reached through a folder link (a junction on Windows) that
        # leads outside the tree: the reader refuses it before anything is stat, and the search reports it as
        # Unreadable, which build_closure reports, never an error that ends the run.
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        outside = Path(holder.name).resolve()
        (outside / "App").mkdir()
        link = self.root / "Out"
        link_folder(outside, link)
        self.addCleanup(remove_link, link)
        reason = (
            f"{link.as_posix()} is a link to {outside.as_posix()}, outside the examined tree {self.root.as_posix()}, "
            "which the reader does not follow"
        )
        with self.assertRaises(msbuild_reader.Unreadable) as raised:
            dependency_graph.packages_folder(link / "App", self.root, self.root)
        self.assertEqual((link / "App", reason), (raised.exception.file, raised.exception.reason))

    def test_a_stat_error_naming_no_file_is_refused_against_the_folder_checked(self) -> None:
        home = self.root / "home"
        cache = home / ".nuget" / "packages"
        configured = self.root / "configured"
        configured.mkdir()
        # The home cache is checked after the folder NUGET_PACKAGES names, and the one whose stat fails is named.
        for setting in ("", str(configured)):
            with (
                self.subTest(NUGET_PACKAGES=setting),
                mock.patch.object(Path, "home", return_value=home),
                mock.patch.dict(os.environ, {"NUGET_PACKAGES": setting}),
                failing_without_a_file(file_presence, "is_directory", cache),
                self.assertRaises(msbuild_reader.Unreadable) as raised,
            ):
                dependency_graph.nuget_cache()
            self.assertEqual((cache, "Access is denied"), (raised.exception.file, raised.exception.reason))
        project = self.root / "src" / "App"
        project.mkdir(parents=True)
        nearer = project / "packages"
        with (
            failing_without_a_file(file_presence, "is_directory", nearer),
            self.assertRaises(msbuild_reader.Unreadable) as raised,
        ):
            dependency_graph.packages_folder(project, self.root, self.root)
        self.assertEqual((nearer, "Access is denied"), (raised.exception.file, raised.exception.reason))

    def test_the_redirects_of_each_config_are_kept_and_a_listing_error_naming_no_file_is_the_folder_s(self) -> None:
        root = self.mixed_solution()
        project = self.root / "src" / "Harbor.Web"
        self.write(
            "src/Harbor.Web/App.config",
            '<configuration><runtime><assemblyBinding xmlns="urn:schemas-microsoft-com:asm.v1"><dependentAssembly>'
            '<assemblyIdentity name="Beacon.App" />'
            '<bindingRedirect oldVersion="0.0.0.0-1.0.0.0" newVersion="1.0.0.0" />'
            "</dependentAssembly></assemblyBinding></runtime></configuration>",
        )
        graph = dependency_graph.build_graph(root)
        web = graph.projects[same_path(project / "Harbor.Web.csproj")]
        self.assertEqual(
            ["Beacon.App", "Lantern.Json", "Quill.Http", "Ghost.Assembly"],
            [redirect.name for redirect in web.file.redirects],
        )
        rows = self.answered(root, failing_without_a_file(os, "scandir", project))
        self.assertIn(["src/Harbor.Web", "Access is denied"], self.lines(rows, "UNREADABLE"))
        # A config whose stat fails naming no file is reported against itself, never the folder, and the other config's
        # redirects are still read.
        failing = failing_without_a_file(file_presence, "is_present", project / "Web.config")
        with failing:
            graph = dependency_graph.build_graph(root)
        web = graph.projects[same_path(project / "Harbor.Web.csproj")]
        self.assertEqual(["Beacon.App"], [redirect.name for redirect in web.file.redirects])
        rows = self.answered(root, failing_without_a_file(file_presence, "is_present", project / "Web.config"))
        unreadable = self.lines(rows, "UNREADABLE")
        self.assertIn(["src/Harbor.Web/Web.config", "Access is denied"], unreadable)
        self.assertNotIn(["src/Harbor.Web", "Access is denied"], unreadable)

    def test_a_package_entry_it_cannot_stat_or_list_is_named_never_the_folder_above_it(self) -> None:
        # A packages folder's <id>.<version>, and the NuGet cache's <id>/<version>, each in a folder of its own.
        packages = unpacked(self.root / "solution", "Lantern.Core.1.0.0")
        cache = unpacked(self.root / "home", "Lantern.Core/1.0.0")
        for folder, owner, name, target in (
            (packages, os, "scandir", packages),
            (packages, file_presence, "is_directory", packages / "Lantern.Core.1.0.0"),
            (cache, file_presence, "is_directory", cache / "Lantern.Core"),
            (cache, os, "scandir", cache / "Lantern.Core"),
            (cache, file_presence, "is_directory", cache / "Lantern.Core" / "1.0.0"),
        ):
            with (
                self.subTest(f"{name} {target.relative_to(self.root).as_posix()}"),
                failing_without_a_file(owner, name, target),
                self.assertRaises(msbuild_reader.Unreadable) as raised,
            ):
                dependency_graph.package_directory([folder], "Lantern.Core", "1.0.0", self.root)
            self.assertEqual((target, "Access is denied"), (raised.exception.file, raised.exception.reason))

    def test_a_config_or_project_folder_it_cannot_read_is_an_unreadable_row_and_a_folder_config_is_passed_over(
        self,
    ) -> None:
        root = self.mixed_solution()
        project = self.root / "src" / "Harbor.Web"
        redirects = {
            name: graph.projects[name].file.redirects
            for graph in [dependency_graph.build_graph(root)]
            for name in graph.projects
        }
        (project / "app.config").mkdir()
        again = dependency_graph.build_graph(root)
        self.assertEqual(redirects, {name: again.projects[name].file.redirects for name in again.projects})
        for failing, shown in (
            (stat_failing_at(project / "Web.config"), "src/Harbor.Web/Web.config"),
            (unlistable(project), "src/Harbor.Web"),
        ):
            with self.subTest(shown):
                rows = self.answered(root, failing)
                self.assertIn([shown, "Access is denied"], self.lines(rows, "UNREADABLE"))


# App references B 2.0.0 and Lib, which asks for B 1.0.0: App's restore resolves B at 2.0.0, which depends on C, for
# everything App builds with, Lib's route included; Lib's own restore resolves B at 1.0.0, which depends on D.
ROUTE_APP = sdk_project(
    "<PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>"
    '<ItemGroup><PackageReference Include="B" Version="2.0.0" /><ProjectReference Include="../Lib/Lib.csproj" />'
    "</ItemGroup>"
)
ROUTE_LIB = sdk_project(
    "<PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>"
    '<ItemGroup><PackageReference Include="B" Version="1.0.0" /></ItemGroup>'
)


def route_assets(project: Path, targets: dict[str, Any], direct: str, references: tuple[Path, ...] = ()) -> str:
    """A restore of `project` whose net8.0 target is `targets`, asking for B at `direct`, recording `references`."""
    restore = {
        "projectPath": str(project),
        "frameworks": {"net8.0": {"projectReferences": {str(r): {} for r in references}}},
    }
    dependencies = {"B": {"target": "Package", "version": f"[{direct}, )"}}
    return json.dumps(
        {
            "version": 3,
            "targets": {"net8.0": targets},
            "project": {"restore": restore, "frameworks": {"net8.0": {"dependencies": dependencies}}},
        }
    )


class ProjectRouteTests(Fixture):
    """Below a project reference, the walk takes the packages the starting project's restore resolves, as
    `dotnet nuget why` does, for a project whose packages flow into that restore."""

    def route_solution(self) -> Path:
        app = self.write("src/App/App.csproj", ROUTE_APP)
        lib = self.write("src/Lib/Lib.csproj", ROUTE_LIB)
        app_targets = {
            "B/2.0.0": {"type": "package", "dependencies": {"C": "1.0.0"}},
            "C/1.0.0": {"type": "package"},
            "Lib/1.0.0": {"type": "project", "dependencies": {"B": "1.0.0"}},
        }
        lib_targets = {"B/1.0.0": {"type": "package", "dependencies": {"D": "1.0.0"}}, "D/1.0.0": {"type": "package"}}
        self.write("src/App/obj/project.assets.json", route_assets(app, app_targets, "2.0.0", (lib,)))
        self.write("src/Lib/obj/project.assets.json", route_assets(lib, lib_targets, "1.0.0"))
        return self.write("X.sln", solution("src\\App\\App.csproj", "src\\Lib\\Lib.csproj"))

    def test_a_package_the_starting_project_resolves_through_a_project_reference_is_walked_on_its_own_edges(
        self,
    ) -> None:
        root = self.route_solution()
        code, rows = self.run_main("why", "C", "--root", str(root))
        self.assertEqual(0, code)
        self.assertEqual(
            [
                ["src/App/App.csproj", "net8.0", "C", "graph", "Lib (project) > B (v2.0.0, graph v1.0.0) > C (v1.0.0)"],
                ["src/App/App.csproj", "net8.0", "C", "graph", "B (v2.0.0) > C (v1.0.0)"],
            ],
            self.lines(rows, "PATH"),
        )

    def test_a_package_only_the_referenced_projects_own_restore_reaches_is_no_chain_of_the_starting_project(
        self,
    ) -> None:
        root = self.route_solution()
        _, rows = self.run_main("why", "D", "--root", str(root))
        self.assertEqual(
            [["src/Lib/Lib.csproj", "net8.0", "D", "graph", "B (v1.0.0) > D (v1.0.0)"]], self.lines(rows, "PATH")
        )

    def test_a_packages_config_project_reached_through_a_reference_keeps_its_own_packages(self) -> None:
        # Its packages do not flow into the starting project's restore, so the walk takes them from its own folder.
        app = self.write("src/App/App.csproj", ROUTE_APP.replace("../Lib/Lib.csproj", "../Legacy/Legacy.csproj"))
        legacy = self.write("src/Legacy/Legacy.csproj", LEGACY_PROJECT)
        self.write(
            "src/Legacy/packages.config",
            '<packages><package id="Legacy.Pkg" version="1.0.0" targetFramework="net472" /></packages>',
        )
        self.write(
            "packages/Legacy.Pkg.1.0.0/Legacy.Pkg.nuspec",
            "<package><metadata><id>Legacy.Pkg</id><version>1.0.0</version></metadata></package>",
        )
        targets = {"B/2.0.0": {"type": "package"}, "Legacy/1.0.0": {"type": "project"}}
        self.write("src/App/obj/project.assets.json", route_assets(app, targets, "2.0.0", (legacy,)))
        root = self.write("X.sln", solution("src\\App\\App.csproj"))
        _, rows = self.run_main("why", "Legacy.Pkg", "--root", str(root))
        self.assertIn(
            ["src/App/App.csproj", "net8.0", "Legacy.Pkg", "graph", "Legacy (project) > Legacy.Pkg (v1.0.0)"],
            self.lines(rows, "PATH"),
        )

    def test_a_moved_restore_keeps_the_project_references_it_recorded(self) -> None:
        # The restore lies in artifacts/obj/<project>/, so the projects it recorded are taken relative to the project's
        # own folder, not to the folder above the assets file's.
        self.write(
            "Directory.Build.props",
            "<Project><PropertyGroup><BaseIntermediateOutputPath>$(MSBuildThisFileDirectory)artifacts/obj/"
            "$(MSBuildProjectName)/</BaseIntermediateOutputPath></PropertyGroup></Project>\n",
        )
        app = self.write("src/App/App.csproj", ROUTE_APP)
        lib = self.write("src/Lib/Lib.csproj", ROUTE_LIB)
        app_targets = {
            "B/2.0.0": {"type": "package", "dependencies": {"C": "1.0.0"}},
            "C/1.0.0": {"type": "package"},
            "Lib/1.0.0": {"type": "project", "dependencies": {"B": "1.0.0"}},
        }
        self.write("artifacts/obj/App/project.assets.json", route_assets(app, app_targets, "2.0.0", (lib,)))
        self.write(
            "artifacts/obj/Lib/project.assets.json", route_assets(lib, {"B/1.0.0": {"type": "package"}}, "1.0.0")
        )
        root = self.write("X.sln", solution("src\\App\\App.csproj", "src\\Lib\\Lib.csproj"))
        _, rows = self.run_main("why", "C", "--root", str(root))
        self.assertIn(
            ["src/App/App.csproj", "net8.0", "C", "graph", "Lib (project) > B (v2.0.0, graph v1.0.0) > C (v1.0.0)"],
            self.lines(rows, "PATH"),
        )


class ArtifactsAndFlagTests(Fixture):
    def test_the_sdks_artifacts_layout_leaves_the_restore_unsettled(self) -> None:
        # UseArtifactsOutput, or an ArtifactsPath, moves the restore under the artifacts folder, which the toolset
        # names; a leftover obj/ file is read with the line saying it may not be the build's.
        for setting in (
            "<UseArtifactsOutput>true</UseArtifactsOutput>",
            "<ArtifactsPath>$(MSBuildThisFileDirectory)out</ArtifactsPath>",
        ):
            with self.subTest(setting=setting):
                self.write("Directory.Build.props", f"<Project><PropertyGroup>{setting}</PropertyGroup></Project>\n")
                self.write("src/Harbor.Core/Harbor.Core.csproj", CORE_PROJECT)
                self.write("src/Harbor.Core/obj/project.assets.json", json.dumps(CORE_ASSETS))
                root = self.write("Harbor.sln", solution("src\\Harbor.Core\\Harbor.Core.csproj"))
                _, rows = self.run_main("why", "Lantern.Json", "--root", str(root))
                unsettled = UNSETTLED_ASSETS.replace(
                    "$(ProjectAssetsFile)", "$(MSBuildProjectExtensionsPath)project.assets.json"
                )
                self.assertEqual(
                    [["src/Harbor.Core/Harbor.Core.csproj", unsettled + ASK_SDK_ADVICE]],
                    self.lines(rows, "SDK_NOT_ASKED"),
                )
        # Turned off, the restore stays in obj/.
        self.write(
            "Directory.Build.props",
            "<Project><PropertyGroup><UseArtifactsOutput>false</UseArtifactsOutput></PropertyGroup></Project>\n",
        )
        _, rows = self.run_main("why", "Lantern.Json", "--root", str(self.root / "Harbor.sln"))
        self.assertEqual([], self.lines(rows, "SDK_NOT_ASKED"))

    def test_the_artifacts_switch_is_read_without_case_or_surrounding_space_and_an_unsettled_one_counts(self) -> None:
        # MSBuild compares the switch with `true` ignoring case; one set under a condition the reader cannot settle may
        # be on, so it leaves the restore unsettled too, while an explicit false of any case leaves obj/.
        self.write("src/Harbor.Core/Harbor.Core.csproj", CORE_PROJECT)
        self.write("src/Harbor.Core/obj/project.assets.json", json.dumps(CORE_ASSETS))
        root = self.write("Harbor.sln", solution("src\\Harbor.Core\\Harbor.Core.csproj"))
        unsettled = UNSETTLED_ASSETS.replace(
            "$(ProjectAssetsFile)", "$(MSBuildProjectExtensionsPath)project.assets.json"
        )
        for setting, line in (
            ("<UseArtifactsOutput>TRUE</UseArtifactsOutput>", True),
            ("<UseArtifactsOutput Condition=\"'$(CI)' == 'true'\">true</UseArtifactsOutput>", True),
            ("<UseArtifactsOutput> False </UseArtifactsOutput>", False),
            ("<UseArtifactsOutput>FALSE</UseArtifactsOutput>", False),
        ):
            with self.subTest(setting=setting):
                self.write("Directory.Build.props", f"<Project><PropertyGroup>{setting}</PropertyGroup></Project>\n")
                _, rows = self.run_main("why", "Lantern.Json", "--root", str(root))
                expected = [["src/Harbor.Core/Harbor.Core.csproj", unsettled + ASK_SDK_ADVICE]] if line else []
                self.assertEqual(expected, self.lines(rows, "SDK_NOT_ASKED"))

    def test_a_project_with_no_evaluation_places_its_restore_in_obj(self) -> None:
        file = msbuild_evaluation.ProjectFile(self.root / "App" / "App.csproj", "sdk", "App", [], [], [], [])
        self.assertEqual(
            msbuild_evaluation.AssetsPlace(
                "$(MSBuildProjectExtensionsPath)project.assets.json", self.root / "App" / "obj" / "project.assets.json"
            ),
            file.assets(),
        )

    def stale_solution(self) -> Path:
        """Moved, whose assets place is unsettled, holding a stale obj/ restore that names Old.Pkg."""
        self.write("src/Moved/Moved.csproj", restored_with(UNPLACED_ASSETS))
        stale = {
            "version": 3,
            "targets": {"net8.0": {"Old.Pkg/1.0.0": {"type": "package"}}},
            "project": {
                "frameworks": {"net8.0": {"dependencies": {"Old.Pkg": {"target": "Package", "version": "1.0.0"}}}}
            },
        }
        self.write("src/Moved/obj/project.assets.json", json.dumps(stale))
        return self.write("X.sln", solution("src\\Moved\\Moved.csproj"))

    def test_under_the_flag_the_sdks_answer_replaces_the_walks_guess_at_the_restore(self) -> None:
        # The SDK answers from the file MSBuild places, which holds no Old.Pkg, so the walk's obj/ chains are dropped
        # for that project and its project file's references alone are walked.
        root = self.stale_solution()
        _, rows = self.run_main("why", "Old.Pkg", "--root", str(root))
        self.assertEqual(1, len(self.lines(rows, "PATH")))
        sdk = TableSdk({})
        services = Services(run=sdk, which=self.with_dotnet.which)
        _, rows = self.run_main("why", "Old.Pkg", "--root", str(root), "--ask-sdk", services=services)
        self.assertEqual(([], [["Old.Pkg"]]), (self.lines(rows, "PATH"), self.lines(rows, "MISSING")))
        self.assertEqual(1, len(sdk.commands))

    def test_under_the_flag_a_failed_run_keeps_the_walks_guess_and_says_so(self) -> None:
        root = self.stale_solution()
        services = Services(run=lambda arguments, timeout, folder: Completed(1, "boom"), which=self.with_dotnet.which)
        _, rows = self.run_main("why", "Old.Pkg", "--root", str(root), "--ask-sdk", services=services)
        self.assertEqual(1, len(self.lines(rows, "PATH")))
        self.assertEqual(
            [
                [
                    "src/Moved/Moved.csproj",
                    "Old.Pkg",
                    "dotnet nuget why answered nothing (exit code 1); the first line it printed, which the script"
                    " cannot read: boom; the walk answered from the restore's assets file in obj/, which may not be the"
                    " one the build uses",
                ]
            ],
            self.lines(rows, "SDK_FAILED"),
        )

    @LINKABLE
    def test_a_settled_assets_file_that_is_a_link_leading_out_is_reported_and_never_read(self) -> None:
        (self.root / "repo" / TEST_MARKER).mkdir(parents=True)
        self.write("outside/project.assets.json", json.dumps(CORE_ASSETS))
        named = restored_with(
            "<PropertyGroup><ProjectAssetsFile>restore/assets.json</ProjectAssetsFile></PropertyGroup>"
        )
        self.write("repo/src/Named/Named.csproj", named)
        link = self.root / "repo" / "src" / "Named" / "restore" / "assets.json"
        link.parent.mkdir(parents=True)
        link.symlink_to(self.root / "outside" / "project.assets.json")
        root = self.write("repo/App.sln", solution("src\\Named\\Named.csproj"))
        touched: list[tuple[str, bool]] = []
        with recording_follows(touched):
            code, rows = self.run_main("why", "Lantern.Json", "--root", str(root))
        self.assertEqual([], followed_through(touched, [link], self.root / "outside"))
        self.assertEqual(1, code)
        self.assertEqual([["src/Named/Named.csproj", "sdk", "direct", "listed"]], self.lines(rows, "PROJECT"))
        reason = (
            f"{link.as_posix()} is a link to {(self.root / 'outside' / 'project.assets.json').as_posix()}, outside the"
            f" examined tree {(self.root / 'repo').as_posix()}, which the reader does not follow"
        )
        self.assertEqual([["src/Named/restore/assets.json", reason]], self.lines(rows, "UNREADABLE"))
        self.assertEqual(
            [
                [
                    "src/Named/Named.csproj",
                    f"the walk does not read the restore's assets file at src/Named/restore/assets.json: {reason}"
                    + ASK_SDK_ADVICE,
                ]
            ],
            self.lines(rows, "SDK_NOT_ASKED"),
        )


def restored_project(
    root: Path,
    name: str,
    frameworks: dict[str, dict[str, Any]],
    direct: dict[str, str],
    references: tuple[str, ...] = (),
) -> str:
    """A restore of `<root>/<name>/<name>.csproj` as SDK 10 writes it: each framework's target, the project entries a
    referenced project leaves with the `framework` it resolves to and the `dependencies` that flow, each project's
    library with its path, and the packages the project asks for."""
    project = root / name / f"{name}.csproj"
    libraries = {
        key: {"type": "project", "path": f"../{key.split('/')[0]}/{key.split('/')[0]}.csproj"}
        for target in frameworks.values()
        for key, entry in target.items()
        if entry.get("type") == "project"
    }
    asked = {package: {"target": "Package", "version": f"[{version}, )"} for package, version in direct.items()}
    restore_frameworks: dict[str, Any] = {
        framework: {"projectReferences": {str(root / ref / f"{ref}.csproj"): {} for ref in references}}
        for framework in frameworks
    }
    return json.dumps(
        {
            "version": 3,
            "targets": frameworks,
            "libraries": libraries,
            "project": {
                "restore": {"projectPath": str(project), "frameworks": restore_frameworks},
                "frameworks": {framework: {"dependencies": asked} for framework in frameworks},
            },
        }
    )


def package(*dependencies: str) -> dict[str, Any]:
    """A package entry of a restore's target, depending on each `name/version` given."""
    return {"type": "package", "dependencies": dict(item.split("/") for item in dependencies)}


def shipping(assembly: str, *dependencies: str) -> dict[str, Any]:
    """`package`'s entry for one that ships `assembly`."""
    return {**package(*dependencies), "compile": {f"lib/net8.0/{assembly}.dll": {}}}


def entry(framework: str, *dependencies: str) -> dict[str, Any]:
    """A referenced project's entry in a restore's target, resolved to `framework`, with the dependencies that flow."""
    found: dict[str, Any] = {"type": "project", "framework": framework}
    if dependencies:
        found["dependencies"] = dict(item.split("/") for item in dependencies)
    return found


NET10 = ".NETCoreApp,Version=v10.0"
NET8 = ".NETCoreApp,Version=v8.0"


class RootEntryTests(Fixture):
    """Below a project reference, the walk takes what the starting project's restore records for that project: the
    framework it resolves to and the dependencies that flow, as `dotnet nuget why` does; what does not flow is walked
    on the referenced project's own restore, a chain only the walk sees. Shapes from SDK 10.0.403 restores."""

    def project(self, name: str, body: str, assets: str | None) -> Path:
        path = self.write(f"{name}/{name}.csproj", sdk_project(body))
        if assets is not None:
            self.write(f"{name}/obj/project.assets.json", assets)
        return path

    def solve(self, *names: str) -> Path:
        return self.write("X.sln", solution(*(f"{name}\\{name}.csproj" for name in names)))

    def private_package_solution(self) -> Path:
        # LibP asks for P 1.0.0 with PrivateAssets=all, and P 1.0.0 depends on Q; AppP3 asks for P 2.0.0, which
        # depends on D, and references LibP, whose entry in AppP3's restore records no dependency.
        net10 = "<PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup>"
        lib = {"net10.0": {"P/1.0.0": package("Q/1.0.0"), "Q/1.0.0": package()}}
        self.project(
            "LibP",
            net10 + '<ItemGroup><PackageReference Include="P" Version="1.0.0" PrivateAssets="all" /></ItemGroup>',
            restored_project(self.root, "LibP", lib, {"P": "1.0.0"}),
        )
        app = {"net10.0": {"P/2.0.0": package("D/1.0.0"), "D/1.0.0": package(), "LibP/1.0.0": entry(NET10)}}
        self.project(
            "AppP3",
            net10 + '<ItemGroup><PackageReference Include="P" Version="2.0.0" />'
            '<ProjectReference Include="../LibP/LibP.csproj" /></ItemGroup>',
            restored_project(self.root, "AppP3", app, {"P": "2.0.0"}, ("LibP",)),
        )
        return self.solve("AppP3", "LibP")

    def test_a_private_package_of_a_referenced_project_is_not_walked_on_the_starting_restore(self) -> None:
        root = self.private_package_solution()
        _, rows = self.run_main("why", "D", "--root", str(root))
        self.assertEqual(
            [["AppP3/AppP3.csproj", "net10.0", "D", "graph", "P (v2.0.0) > D (v1.0.0)"]], self.lines(rows, "PATH")
        )
        _, rows = self.run_main("why", "Q", "--root", str(root))
        self.assertEqual(
            [
                ["AppP3/AppP3.csproj", "net10.0", "Q", "graph", "LibP (project) > P (v1.0.0) > Q (v1.0.0)"],
                ["LibP/LibP.csproj", "net10.0", "Q", "graph", "P (v1.0.0) > Q (v1.0.0)"],
            ],
            self.lines(rows, "PATH"),
        )

    def test_a_private_project_reference_is_walked_on_its_own_restore(self) -> None:
        # Lib41 references Lib42 with PrivateAssets=all, so App4b's entry for Lib41 records no Lib42; App4b asks for
        # R 2.0.0, which depends on nothing, and Lib42's own restore resolves R 1.0.0, which depends on S.
        net10 = "<PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup>"
        own = {"net10.0": {"R/1.0.0": package("S/1.0.0"), "S/1.0.0": package()}}
        self.project(
            "Lib42",
            net10 + '<ItemGroup><PackageReference Include="R" Version="1.0.0" /></ItemGroup>',
            restored_project(self.root, "Lib42", own, {"R": "1.0.0"}),
        )
        lib41 = {"net10.0": {**own["net10.0"], "Lib42/1.0.0": entry(NET10, "R/1.0.0")}}
        self.project(
            "Lib41",
            net10 + '<ItemGroup><ProjectReference Include="../Lib42/Lib42.csproj" PrivateAssets="all" /></ItemGroup>',
            restored_project(self.root, "Lib41", lib41, {}, ("Lib42",)),
        )
        app = {"net10.0": {"R/2.0.0": package(), "Lib41/1.0.0": entry(NET10)}}
        self.project(
            "App4b",
            net10 + '<ItemGroup><PackageReference Include="R" Version="2.0.0" />'
            '<ProjectReference Include="../Lib41/Lib41.csproj" /></ItemGroup>',
            restored_project(self.root, "App4b", app, {"R": "2.0.0"}, ("Lib41",)),
        )
        root = self.solve("App4b")
        _, rows = self.run_main("why", "S", "--root", str(root), "--project", str(self.root / "App4b" / "App4b.csproj"))
        self.assertEqual(
            [
                [
                    "App4b/App4b.csproj",
                    "net10.0",
                    "S",
                    "graph",
                    "Lib41 (project) > Lib42 (project) > R (v1.0.0) > S (v1.0.0)",
                ]
            ],
            self.lines(rows, "PATH"),
        )

    def test_a_referenced_project_is_walked_under_the_framework_the_starting_restore_resolves_it_to(self) -> None:
        # App6b builds net10.0 and net8.0; Lib6b builds net8.0, holding X, and netstandard2.0, holding Y. Both of
        # App6b's frameworks resolve Lib6b to net8.0, so Y is no dependency of App6b.
        self.project(
            "Lib6b",
            "<PropertyGroup><TargetFrameworks>net8.0;netstandard2.0</TargetFrameworks></PropertyGroup>"
            "<ItemGroup>"
            '<PackageReference Include="X" Version="1.0.0" Condition="\'$(TargetFramework)\' == \'net8.0\'" />'
            '<PackageReference Include="Y" Version="1.0.0" Condition="\'$(TargetFramework)\' == \'netstandard2.0\'" />'
            "</ItemGroup>",
            json.dumps(
                {
                    "version": 3,
                    "targets": {"net8.0": {"X/1.0.0": package()}, "netstandard2.0": {"Y/1.0.0": package()}},
                    "project": {
                        "frameworks": {
                            "net8.0": {"dependencies": {"X": {"target": "Package", "version": "[1.0.0, )"}}},
                            "netstandard2.0": {"dependencies": {"Y": {"target": "Package", "version": "[1.0.0, )"}}},
                        }
                    },
                }
            ),
        )
        resolved = {"X/1.0.0": package(), "Lib6b/1.0.0": entry(NET8, "X/1.0.0")}
        self.project(
            "App6b",
            "<PropertyGroup><TargetFrameworks>net10.0;net8.0</TargetFrameworks></PropertyGroup>"
            '<ItemGroup><ProjectReference Include="../Lib6b/Lib6b.csproj" /></ItemGroup>',
            restored_project(self.root, "App6b", {"net10.0": resolved, "net8.0": resolved}, {}, ("Lib6b",)),
        )
        root = self.solve("App6b")
        app = str(self.root / "App6b" / "App6b.csproj")
        _, rows = self.run_main("why", "Y", "--root", str(root), "--project", app)
        self.assertEqual(([], [["Y"]]), (self.lines(rows, "PATH"), self.lines(rows, "MISSING")))
        _, rows = self.run_main("why", "X", "--root", str(root), "--project", app)
        self.assertEqual(
            [["App6b/App6b.csproj", "net10.0;net8.0", "X", "graph", "Lib6b (project) > X (v1.0.0)"]],
            self.lines(rows, "PATH"),
        )

    def test_why_all_and_conflicts_reach_a_referenced_projects_packages_on_the_starting_restore(self) -> None:
        # App1 asks for A 2.0.0, which depends on D; Lib1 asks for A 1.0.0, which depends on C. App1 builds with A
        # 2.0.0 and D through Lib1 too, never with C or A 1.0.0.
        net10 = "<PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup>"
        self.project(
            "Lib1",
            net10 + '<ItemGroup><PackageReference Include="A" Version="1.0.0" /></ItemGroup>',
            restored_project(
                self.root, "Lib1", {"net10.0": {"A/1.0.0": package("C/1.0.0"), "C/1.0.0": package()}}, {"A": "1.0.0"}
            ),
        )
        app = {"net10.0": {"A/2.0.0": package("D/1.0.0"), "D/1.0.0": package(), "Lib1/1.0.0": entry(NET10, "A/1.0.0")}}
        app_file = self.project(
            "App1",
            net10 + '<ItemGroup><ProjectReference Include="../Lib1/Lib1.csproj" />'
            '<PackageReference Include="A" Version="2.0.0" /></ItemGroup>',
            restored_project(self.root, "App1", app, {"A": "2.0.0"}, ("Lib1",)),
        )
        root = self.solve("App1", "Lib1")
        _, rows = self.run_main("why", "--all", "--project", str(app_file), "--root", str(root))
        reached = {(row[2], row[3]) for row in self.lines(rows, "REACHES") if row[4] == "package"}
        self.assertEqual({("A", "2.0.0"), ("D", "1.0.0")}, reached)


class ReachOrderTests(Fixture):
    """`reaches` walks a project once for each way it is entered, on the starting restore and on its own, so a project
    met first through a private reference is still walked where it flows, and the order of the references changes
    neither what `why --all`, `where`, and `conflicts` print nor the first hop they name. Shapes from SDK 10.0.403."""

    def diamond(self, app: str, references: tuple[str, ...], direct: dict[str, str]) -> Path:
        # LibD3 asks for A 1.0.0, which depends on C, and T, which depends on U; LibD2p references it privately and
        # LibD1 plainly, so it flows into the app's restore through LibD1 alone, where A resolves at 2.0.0, which
        # depends on D.
        net10 = "<PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup>"
        own = {"A/1.0.0": package("C/1.0.0"), "C/1.0.0": package(), "T/1.0.0": package("U/1.0.0"), "U/1.0.0": package()}
        lib3 = (
            '<ItemGroup><PackageReference Include="A" Version="1.0.0" />'
            '<PackageReference Include="T" Version="1.0.0" />'
        )
        self.project(
            "LibD3",
            net10 + lib3 + "</ItemGroup>",
            restored_project(self.root, "LibD3", {"net10.0": own}, {"A": "1.0.0", "T": "1.0.0"}),
        )
        for name, private in (("LibD1", ""), ("LibD2p", ' PrivateAssets="all"')):
            self.project(
                name,
                net10 + f'<ItemGroup><ProjectReference Include="../LibD3/LibD3.csproj"{private} /></ItemGroup>',
                restored_project(
                    self.root,
                    name,
                    {"net10.0": {**own, "LibD3/1.0.0": entry(NET10, "A/1.0.0", "T/1.0.0")}},
                    {},
                    ("LibD3",),
                ),
            )
        resolved = {
            "A/2.0.0": shipping("A", "D/1.0.0"),
            "D/1.0.0": package(),
            "T/1.0.0": shipping("T", "U/1.0.0"),
            "U/1.0.0": package(),
            "LibD1/1.0.0": entry(NET10, "LibD3/1.0.0"),
            "LibD2p/1.0.0": entry(NET10),
            "LibD3/1.0.0": entry(NET10, "A/1.0.0", "T/1.0.0"),
        }
        items = "".join(
            f'<PackageReference Include="{name}" Version="{version}" />' for name, version in direct.items()
        )
        items += "".join(f'<ProjectReference Include="../{ref}/{ref}.csproj" />' for ref in references)
        return self.project(
            app,
            net10 + f"<ItemGroup>{items}</ItemGroup>",
            restored_project(self.root, app, {"net10.0": resolved}, direct, references),
        )

    def project(self, name: str, body: str, assets: str) -> Path:
        path = self.write(f"{name}/{name}.csproj", sdk_project(body))
        self.write(f"{name}/obj/project.assets.json", assets)
        return path

    def answers(self, app: Path) -> tuple[list[list[str]], list[list[str]], list[list[str]]]:
        """The REACHES, WHERE (for A and T), and CONFLICT lines for `app`, without its label."""
        root = self.write("X.sln", solution(f"{app.parent.name}\\{app.name}"))
        _, reached = self.run_main("why", "--all", "--project", str(app), "--root", str(root))
        where = [
            row[1:]
            for name in ("A", "T")
            for row in self.lines(self.run_main("where", name, "--root", str(root))[1], "WHERE")
        ]
        _, conflicts = self.run_main("conflicts", "--root", str(root))
        return (
            sorted(row[1:] for row in self.lines(reached, "REACHES")),
            sorted(where),
            sorted([row[0], row[2], *row[4:]] for row in self.lines(conflicts, "CONFLICT")),
        )

    def test_a_project_met_first_through_a_private_reference_is_still_walked_where_it_flows(self) -> None:
        app = self.diamond("AppD5", ("LibD2p", "LibD1"), {})
        reached, where, _ = self.answers(app)
        self.assertIn(["net10.0", "A", "2.0.0", "package", "LibD1 (project)"], reached)
        self.assertIn(["net10.0", "D", "1.0.0", "package", "LibD1 (project)"], reached)
        self.assertIn(["net10.0", "A", "package", "2.0.0", "LibD1 (project)"], where)

    def test_the_order_of_the_references_changes_nothing_reaches_where_or_conflicts_print(self) -> None:
        first = self.answers(self.diamond("AppD2", ("LibD2p", "LibD1"), {"A": "2.0.0"}))
        for path in sorted(self.root.rglob("*"), reverse=True):
            path.rmdir() if path.is_dir() else path.unlink()
        second = self.answers(self.diamond("AppD2", ("LibD1", "LibD2p"), {"A": "2.0.0"}))
        self.assertEqual(first, second)
        reached, where, _ = first
        # The flowing route is named first, wherever the private one is listed.
        self.assertIn(["net10.0", "T", "1.0.0", "package", "LibD1 (project)"], reached)
        self.assertIn(["net10.0", "T", "package", "1.0.0", "LibD1 (project)"], where)

    def private_package_diamond(self, references: tuple[str, ...]) -> Path:
        # LibP asks for P, which depends on Q, with PrivateAssets=all; LibPp references LibP privately and LibPf
        # plainly, so P is walked on LibP's own restore either way, and Q's first hop is a route that flows.
        net10 = "<PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup>"
        own = {"P/1.0.0": package("Q/1.0.0"), "Q/1.0.0": package()}
        self.project(
            "LibP",
            net10 + '<ItemGroup><PackageReference Include="P" Version="1.0.0" PrivateAssets="all" /></ItemGroup>',
            restored_project(self.root, "LibP", {"net10.0": own}, {"P": "1.0.0"}),
        )
        for name, private in (("LibPf", ""), ("LibPp", ' PrivateAssets="all"')):
            self.project(
                name,
                net10 + f'<ItemGroup><ProjectReference Include="../LibP/LibP.csproj"{private} /></ItemGroup>',
                restored_project(self.root, name, {"net10.0": {**own, "LibP/1.0.0": entry(NET10)}}, {}, ("LibP",)),
            )
        resolved = {"LibPf/1.0.0": entry(NET10, "LibP/1.0.0"), "LibPp/1.0.0": entry(NET10), "LibP/1.0.0": entry(NET10)}
        items = "".join(f'<ProjectReference Include="../{ref}/{ref}.csproj" />' for ref in references)
        return self.project(
            "AppO",
            net10 + f"<ItemGroup>{items}</ItemGroup>",
            restored_project(self.root, "AppO", {"net10.0": resolved}, {}, references),
        )

    def test_a_private_package_reached_by_both_routes_takes_its_first_hop_from_the_one_that_flows(self) -> None:
        first = self.answers(self.private_package_diamond(("LibPp", "LibPf")))
        for path in sorted(self.root.rglob("*"), reverse=True):
            path.rmdir() if path.is_dir() else path.unlink()
        second = self.answers(self.private_package_diamond(("LibPf", "LibPp")))
        self.assertEqual(first, second)
        self.assertIn(["net10.0", "Q", "1.0.0", "package", "LibPf (project)"], first[0])


NET472 = ".NETFramework,Version=v4.7.2"
COMMON_PROPS = '<Import Project="$(MSBuildExtensionsPath)\\$(MSBuildToolsVersion)\\Microsoft.Common.props" />'
ASKS_FOR_OUTER = '<ItemGroup><PackageReference Include="Outer" Version="1.0.0" /></ItemGroup>'
# What a project answers when its packages come from each source: the restore, its packages.config, or the project file.
FROM_RESTORE = ("assets", ["Inner", "Outer"])
FROM_CONFIG = ("direct", ["Stale.Old"])
FROM_PROJECT = ("direct", ["Outer"])


def property_group(body: str) -> str:
    return f"<PropertyGroup>{body}</PropertyGroup>"


def restore_style(style: str) -> str:
    return property_group(f"<RestoreProjectStyle>{style}</RestoreProjectStyle>")


def old_format_project(body: str) -> str:
    """A project in the format before SDK-style ones, importing the common props and the C# targets around `body`."""
    framework = property_group("<TargetFrameworkVersion>v4.7.2</TargetFrameworkVersion>")
    return (
        '<Project ToolsVersion="15.0" xmlns="http://schemas.microsoft.com/developer/msbuild/2003">'
        f'{COMMON_PROPS}{framework}{body}<Import Project="$(MSBuildToolsPath)\\Microsoft.CSharp.targets" /></Project>'
    )


def sdk_style_project(body: str) -> str:
    return sdk_project(property_group("<TargetFramework>net472</TargetFramework>") + body)


class PackageSourceTests(Fixture):
    """A project's packages come from where NuGet restores them, as its `_GetRestoreProjectStyle` target chooses: the
    `RestoreProjectStyle` the files leave, which the SDK sets to PackageReference, else its PackageReference items,
    else its packages.config. Each expectation was read from `dotnet msbuild -getProperty:RestoreProjectStyle` and
    `dotnet restore` on the same files."""

    def answer(
        self, project: str, config: bool, folder: str = "obj", **files: str
    ) -> tuple[tuple[str, list[str]], list[list[str]]]:
        """Where App's package edges came from and the packages it reaches, with a restore of Outer and Inner in
        `folder` and, under `config`, a packages.config naming Stale.Old; and the UNREADABLE lines."""
        root = self.root / "repo"
        shutil.rmtree(root, ignore_errors=True)
        self.write("repo/App/App.csproj", project)
        restored = {NET472: {"Outer/1.0.0": package("Inner/1.0.0"), "Inner/1.0.0": package()}}
        self.write(f"repo/App/{folder}/project.assets.json", restored_project(root, "App", restored, {"Outer": "1.0"}))
        if config:
            self.write("repo/App/packages.config", packages_config(("Stale.Old", "3.0.0")))
        for name, text in files.items():
            self.write(f"repo/{name.replace('_', '.')}", f"<Project>{text}</Project>")
        app = str(root / "App" / "App.csproj")
        _, rows = self.run_main("why", "--all", "--project", app, "--root", str(root))
        self.assertEqual([], self.lines(rows, "SDK_NOT_ASKED"))
        edges = self.lines(rows, "PROJECT")[0][2]
        reached = sorted(row[2] for row in self.lines(rows, "REACHES") if row[4] == "package")
        return (edges, reached), self.lines(rows, "UNREADABLE")

    def test_a_leftover_packages_config_never_hides_the_packages_nuget_restores_by_package_reference(self) -> None:
        for name, project in (
            ("an SDK-style project", sdk_style_project(ASKS_FOR_OUTER)),
            ("an old-format project", old_format_project(ASKS_FOR_OUTER)),
            ("an old-format project naming the style", old_format_project(restore_style("packagereference"))),
        ):
            with self.subTest(name):
                self.assertEqual((FROM_RESTORE, []), self.answer(project, config=True))

    def test_an_sdk_style_project_with_no_package_reference_takes_none_from_a_leftover_packages_config(self) -> None:
        self.write("repo/App/App.csproj", sdk_style_project(""))
        self.write("repo/App/packages.config", packages_config(("Stale.Old", "3.0.0")))
        app = self.root / "repo" / "App" / "App.csproj"
        _, rows = self.run_main("why", "--all", "--project", str(app), "--root", str(app.parent))
        self.assertEqual([], self.lines(rows, "REACHES"))

    def test_an_old_format_project_with_package_reference_takes_its_transitive_packages_from_its_restore(self) -> None:
        project = old_format_project(ASKS_FOR_OUTER)
        self.assertEqual((FROM_RESTORE, []), self.answer(project, config=False))
        app = self.root / "repo" / "App" / "App.csproj"
        _, rows = self.run_main("why", "Inner", "--root", str(app.parent))
        self.assertEqual(
            [["App.csproj", "net472", "Inner", "graph", "Outer (v1.0.0) > Inner (v1.0.0)"]], self.lines(rows, "PATH")
        )
        self.assertEqual([["App.csproj", "legacy", "assets", "listed"]], self.lines(rows, "PROJECT"))

    def test_a_packages_config_gives_the_packages_where_nuget_restores_from_it_whatever_restore_is_left(self) -> None:
        for name, project in (
            ("no PackageReference item", old_format_project("")),
            (
                "an old-format project naming the style",
                old_format_project(restore_style("PackagesConfig") + ASKS_FOR_OUTER),
            ),
            (
                "an SDK-style project naming the style",
                sdk_style_project(restore_style("PackagesConfig") + ASKS_FOR_OUTER),
            ),
        ):
            with self.subTest(name):
                self.assertEqual((FROM_CONFIG, []), self.answer(project, config=True))

    def test_a_restore_left_by_a_project_nuget_no_longer_restores_is_not_read(self) -> None:
        for name, body in (
            ("nothing to restore", ""),
            ("a packages.config gone", restore_style("PackagesConfig")),
            ("a style no file settles", restore_style("$(Elsewhere)")),
        ):
            with self.subTest(name):
                self.assertEqual((("direct", []), []), self.answer(old_format_project(body), config=False))

    def test_the_style_is_the_one_the_files_leave_last(self) -> None:
        # The SDK sets the style after Directory.Build.props, and Directory.Build.targets comes after the project.
        config = restore_style("PackagesConfig")
        reference = restore_style("PackageReference")
        unset = property_group(
            "<RestoreProjectStyle Condition=\"'$(RestoreProjectStyle)' == ''\">PackageReference</RestoreProjectStyle>"
        )
        sdk, old = sdk_style_project(ASKS_FOR_OUTER), old_format_project("")
        explicit = (
            '<Project><Import Project="Sdk.props" Sdk="Microsoft.NET.Sdk" />'
            + property_group("<TargetFramework>net472</TargetFramework>")
            + ASKS_FOR_OUTER
            + '<Import Project="Sdk.targets" Sdk="Microsoft.NET.Sdk" /></Project>'
        )
        for name, project, files, expected in (
            ("SDK-style, props", sdk, {"Directory_Build_props": config}, FROM_RESTORE),
            ("SDK imports, props", explicit, {"Directory_Build_props": config}, FROM_RESTORE),
            ("SDK-style, targets", sdk, {"Directory_Build_targets": config}, FROM_CONFIG),
            ("old format, props", old, {"Directory_Build_props": reference}, FROM_RESTORE),
            ("old format, props where unset", old, {"Directory_Build_props": unset}, FROM_RESTORE),
            ("old format, targets", old, {"Directory_Build_targets": reference}, FROM_RESTORE),
        ):
            with self.subTest(name):
                self.assertEqual((expected, []), self.answer(project, config=True, **files))

    def test_a_style_or_an_item_it_cannot_settle_is_reported_with_the_source_it_read(self) -> None:
        unsettled = (
            "the RestoreProjectStyle is not settled as PackageReference or PackagesConfig, so the packages are read"
            " from {source}, which may not be where NuGet reads them"
        )
        reference = "its PackageReference items and their restore"
        conditioned = ASKS_FOR_OUTER.replace(" />", " Condition=\"'$(CI)' == 'true'\" />")
        item = (
            "the condition '$(CI)' == 'true' on PackageReference Outer cannot be evaluated for net472, so it is left"
            " out"
        )
        unsure = (
            "no PackageReference item is settled to apply, and one that applies has NuGet pass over the"
            " packages.config, so the packages are read from its packages.config, which may not be where NuGet reads"
            " them"
        )
        for name, body, expected, *reasons in (
            (
                "a property no file sets",
                restore_style("$(Elsewhere)"),
                FROM_CONFIG,
                unsettled.format(source="its packages.config"),
            ),
            (
                "a property no file sets, with an item",
                restore_style("$(Elsewhere)") + ASKS_FOR_OUTER,
                FROM_RESTORE,
                unsettled.format(source=reference),
            ),
            (
                "a style NuGet restores nothing by",
                restore_style("ProjectJson") + ASKS_FOR_OUTER,
                FROM_RESTORE,
                unsettled.format(source=reference),
            ),
            (
                "the one PackageReference that would make NuGet pass over the packages.config",
                conditioned,
                FROM_CONFIG,
                item,
                unsure,
            ),
        ):
            with self.subTest(name):
                self.assertEqual(
                    (expected, [["App/App.csproj", reason] for reason in reasons]),
                    self.answer(old_format_project(body), config=True),
                )
        # One that surely applies beside it settles the style, and so does a style the files name.
        for body in (conditioned + ASKS_FOR_OUTER, restore_style("PackageReference") + conditioned):
            self.assertEqual((FROM_RESTORE, []), self.answer(old_format_project(body), config=True))

    def test_an_import_not_read_that_may_set_the_style_is_reported_once_and_the_style_taken_as_unset(self) -> None:
        unread = '<Import Project="Gone.props" />'
        for name, body, expected in (
            ("no item", unread, FROM_CONFIG),
            ("an item", unread + ASKS_FOR_OUTER, FROM_RESTORE),
        ):
            with self.subTest(name):
                found, unreadable = self.answer(old_format_project(body), config=True)
                self.assertEqual(expected[1], found[1])
                self.assertIn("the Import of Gone.props is not read", unreadable[0][1])
                self.assertFalse([reason for _, reason in unreadable if "RestoreProjectStyle" in reason])

    def test_an_sdk_style_project_whose_style_is_unsettled_still_reads_its_restore(self) -> None:
        # Its PackageReference items may all come from the import it did not read, so the SDK's own style stands.
        root = self.root / "repo"
        restored = {NET472: {"Outer/1.0.0": package("Inner/1.0.0"), "Inner/1.0.0": package()}}
        self.write("repo/App/obj/project.assets.json", restored_project(root, "App", restored, {"Outer": "1.0"}))
        self.write("repo/App/packages.config", packages_config(("Stale.Old", "3.0.0")))
        for name, body, guessed in (
            ("an import not read", '<Import Project="Gone.props" />', False),
            ("a style no file settles", restore_style("$(Elsewhere)"), True),
        ):
            with self.subTest(name):
                app = self.write("repo/App/App.csproj", sdk_style_project(body))
                _, rows = self.run_main("why", "--all", "--project", str(app), "--root", str(root))
                self.assertEqual({"Inner", "Outer"}, {row[2] for row in self.lines(rows, "REACHES")})
                reasons = [reason for _, reason in self.lines(rows, "UNREADABLE")]
                self.assertEqual(guessed, any("the RestoreProjectStyle is not settled" in reason for reason in reasons))

    def test_an_old_format_restore_is_read_where_nuget_writes_it_whatever_moves_only_the_sdks(self) -> None:
        # Neither the SDK's artifacts layout nor a ProjectAssetsFile moves the file an old-format project's restore
        # writes, which a folder set before the common props, or named outright, does.
        artifacts = {"Directory_Build_props": property_group("<UseArtifactsOutput>true</UseArtifactsOutput>")}
        moved = {
            "Directory_Build_props": property_group("<BaseIntermediateOutputPath>tmp\\</BaseIntermediateOutputPath>")
        }
        named = property_group("<MSBuildProjectExtensionsPath>tmp\\</MSBuildProjectExtensionsPath>")
        assets = property_group("<ProjectAssetsFile>tmp\\x.json</ProjectAssetsFile>")
        late = property_group("<BaseIntermediateOutputPath>tmp\\</BaseIntermediateOutputPath>")
        for name, body, folder, files in (
            ("the artifacts layout", "", "obj", artifacts),
            ("a ProjectAssetsFile", assets, "obj", {}),
            ("a folder set after the common props", late, "obj", {}),
            ("a folder set before them", "", "tmp", moved),
            ("the folder named outright", named, "tmp", {}),
        ):
            with self.subTest(name):
                project = old_format_project(body + ASKS_FOR_OUTER)
                self.assertEqual((FROM_RESTORE, []), self.answer(project, config=False, folder=folder, **files))

    def test_an_old_format_project_whose_targets_another_file_imports_reads_its_restore_in_obj(self) -> None:
        project = old_format_project(ASKS_FOR_OUTER).replace(
            "$(MSBuildToolsPath)\\Microsoft.CSharp.targets",
            "$(MSBuildExtensionsPath)\\Xamarin\\iOS\\Xamarin.iOS.CSharp.targets",
        )
        self.assertEqual((FROM_RESTORE, []), self.answer(project, config=False))

    def test_an_old_format_restore_it_cannot_place_is_reported_and_never_offered_to_the_sdk(self) -> None:
        # `dotnet nuget why` refuses a project in the older format, so no line offers to ask it.
        named = property_group("<MSBuildProjectExtensionsPath>{}</MSBuildProjectExtensionsPath>")
        (self.root / "outside").mkdir()
        place = "$(MSBuildProjectExtensionsPath)project.assets.json"
        found, unreadable = self.answer(old_format_project(named.format("$(Elsewhere)") + ASKS_FOR_OUTER), config=False)
        self.assertEqual(FROM_RESTORE, found)
        self.assertEqual([["App/App.csproj", UNSETTLED_ASSETS.replace("$(ProjectAssetsFile)", place)]], unreadable)
        outside = old_format_project(named.format("..\\..\\outside\\") + ASKS_FOR_OUTER)
        found, unreadable = self.answer(outside, config=False)
        self.assertEqual(FROM_PROJECT, found)
        file = (self.root / "outside" / "project.assets.json").as_posix()
        self.assertEqual(1, len(unreadable))
        self.assertEqual("App/App.csproj", unreadable[0][0])
        self.assertIn(f"the walk does not read the restore's assets file at {file}: ", unreadable[0][1])
        app = self.root / "repo" / "App" / "App.csproj"
        _, rows = self.run_main("why", "Inner", "--root", str(app.parent), "--ask-sdk", services=self.with_dotnet)
        self.assertEqual(([], []), (self.sdk.commands, self.lines(rows, "SDK_FAILED")))

    def test_a_referenced_project_with_a_leftover_packages_config_flows_into_the_restore(self) -> None:
        root = self.root / "repo"
        reference = '<ItemGroup><ProjectReference Include="..\\Lib\\Lib.csproj" /></ItemGroup>'
        self.write("repo/App/App.csproj", sdk_style_project(reference))
        self.write("repo/Lib/Lib.csproj", sdk_style_project(ASKS_FOR_OUTER))
        self.write("repo/Lib/packages.config", packages_config(("Stale.Old", "3.0.0")))
        outer = {"Outer/1.0.0": package("Inner/1.0.0"), "Inner/1.0.0": package()}
        above = {NET472: {**outer, "Lib/1.0.0": entry(NET472, "Outer/1.0.0")}}
        self.write("repo/App/obj/project.assets.json", restored_project(root, "App", above, {}, ("Lib",)))
        self.write("repo/Lib/obj/project.assets.json", restored_project(root, "Lib", {NET472: outer}, {"Outer": "1"}))
        app = str(root / "App" / "App.csproj")
        _, rows = self.run_main("why", "Inner", "Stale.Old", "--project", app, "--root", str(root))
        chain = "Lib (project) > Outer (v1.0.0) > Inner (v1.0.0)"
        self.assertEqual([["App/App.csproj", "net472", "Inner", "graph", chain]], self.lines(rows, "PATH"))
        self.assertEqual([["Stale.Old"]], self.lines(rows, "MISSING"))


def redirects_config(*redirects: tuple[str, str]) -> str:
    bound = "".join(
        f'<dependentAssembly><assemblyIdentity name="{name}" />'
        f'<bindingRedirect oldVersion="0.0.0.0-{version}" newVersion="{version}" /></dependentAssembly>'
        for name, version in redirects
    )
    binding = f'<assemblyBinding xmlns="urn:schemas-microsoft-com:asm.v1">{bound}</assemblyBinding>'
    return f"<configuration><runtime>{binding}</runtime></configuration>"


class ShippedAssemblyTests(Fixture):
    """`where` and `conflicts` take a package's assemblies from what was read of it, and its id for an assembly only
    where nothing was."""

    def restored(self, **shipped: dict[str, Any]) -> Path:
        """A project restored with one package per name, `_` written for `.`, with the entry its restore recorded."""
        root = self.root / "repo"
        entries = {f"{name.replace('_', '.')}/1.0.0": {"type": "package", **entry} for name, entry in shipped.items()}
        self.write("repo/App/App.csproj", sdk_style_project(""))
        assets = restored_project(root, "App", {NET472: entries}, {key.split("/")[0]: "1.0" for key in entries})
        self.write("repo/App/obj/project.assets.json", assets)
        return root / "App"

    def where(self, folder: Path, name: str) -> list[list[str]]:
        code, rows = self.run_main("where", name, "--root", str(folder))
        self.assertEqual(0, code)
        return [row[2:5] for row in self.lines(rows, "WHERE")]

    def test_a_restored_package_recorded_with_no_assembly_is_not_an_assembly_the_project_resolves_to(self) -> None:
        # Each entry is the one `dotnet restore` wrote for a package of that shape.
        placeholder: dict[str, Any] = {"lib/netstandard2.0/_._": {}}
        native = {"runtimes/win/native/Native.dll": {"assetType": "native", "rid": "win"}}
        folder = self.restored(
            Meta={"dependencies": {"Real": "1.0.0"}},
            Placeholder={"compile": placeholder, "runtime": placeholder},
            Native={"runtimeTargets": native},
            Real={"compile": {"lib/netstandard2.0/Real.dll": {}}},
        )
        for name in ("Meta", "Placeholder", "Native"):
            with self.subTest(name):
                self.assertEqual([], self.where(folder, name))
        self.assertEqual([["Real", "package", "1.0.0"]], self.where(folder, "Real"))

    def test_an_assembly_a_restore_gives_the_build_or_the_run_alone_is_one_the_project_resolves_to(self) -> None:
        # Hidden is a dependency its dependent's nuspec names with exclude="Compile".
        hidden: dict[str, Any] = {"compile": {"lib/net472/_._": {}}, "runtime": {"lib/net472/Hidden.dll": {}}}
        by_runtime = {"runtimes/win/lib/net472/ByRuntime.dll": {"assetType": "runtime", "rid": "win"}}
        folder = self.restored(
            Hidden=hidden,
            ByRuntime={"runtimeTargets": by_runtime},
            RefOnly={"compile": {"ref/net472/RefOnly.dll": {}}},
            Program={"compile": {"lib/net472/Program.exe": {}}},
            WinMd={"compile": {"lib/net472/WinMd.winmd": {}}},
        )
        for name in ("Hidden", "ByRuntime", "RefOnly", "Program", "WinMd"):
            with self.subTest(name):
                self.assertEqual([[name, "package", "1.0.0"]], self.where(folder, name))

    def test_an_unpacked_package_is_an_assembly_only_where_its_folder_ships_one_or_was_not_read(self) -> None:
        self.write("repo/App.csproj", LEGACY_APP_PROJECT)
        names = ("Meta", "RefOnly", "ByRuntime", "Native", "NotUnpacked")
        self.write("repo/packages.config", packages_config(*((name, "1.0.0") for name in names)))
        for name in names[:-1]:
            self.write(f"repo/packages/{name}.1.0.0/{name}.nuspec", plain_nuspec(name, "1.0.0"))
        self.write("repo/packages/Meta.1.0.0/tools/Meta.dll", "")
        self.write("repo/packages/RefOnly.1.0.0/ref/net472/RefOnly.dll", "")
        self.write("repo/packages/ByRuntime.1.0.0/runtimes/win/lib/net472/ByRuntime.dll", "")
        self.write("repo/packages/Native.1.0.0/runtimes/win/native/Native.dll", "")
        expected: dict[str, list[list[str]]] = {"Meta": [], "Native": []}
        for name in names:
            with self.subTest(name):
                found = [[name, "package", "1.0.0"]]
                self.assertEqual(expected.get(name, found), self.where(self.root / "repo", name))

    def test_a_package_whose_assemblies_a_folder_passed_over_may_hold_stands_for_one_of_its_id(self) -> None:
        self.write("repo/App.csproj", LEGACY_APP_PROJECT)
        self.write("repo/packages.config", packages_config(("Hides", "1.0.0")))
        self.write("repo/packages/Hides.1.0.0/Hides.nuspec", plain_nuspec("Hides", "1.0.0", "Inner"))
        # The search takes a folder holding a .git entry for a nested checkout, and enters none.
        self.write("repo/packages/Hides.1.0.0/lib/net472/.git", "")
        self.write("repo/packages/Hides.1.0.0/lib/net472/Hides.dll", "")
        folder = self.root / "repo"
        self.assertEqual([["Hides", "package", "1.0.0"]], self.where(folder, "Hides"))
        code, rows = self.run_main("why", "Inner", "--root", str(folder))
        chain = "Hides (v1.0.0) > Inner (v1.0.0)"
        self.assertEqual((0, [["App.csproj", "-", "Inner", "graph", chain]]), (code, self.lines(rows, "PATH")))

    def test_a_redirect_left_for_a_package_that_ships_no_assembly_is_unreferenced(self) -> None:
        folder = self.restored(Meta={})
        self.write("repo/App/app.config", redirects_config(("Meta", "1.0.0.0")))
        code, rows = self.run_main("conflicts", "--root", str(folder))
        self.assertEqual([["App.csproj", "app.config", "Meta", "1.0.0.0"]], self.lines(rows, "REDIRECT_UNREFERENCED"))
        self.assertEqual((0, []), (code, self.lines(rows, "UNREADABLE")))


class UncheckedRedirectTests(Fixture):
    def conflicts(self, items: str, *redirects: tuple[str, str]) -> tuple[int, list[list[str]]]:
        self.write("App/App.csproj", old_format_project(f"<ItemGroup>{items}</ItemGroup>"))
        self.write("App/app.config", redirects_config(*redirects))
        self.write("Lib/Lib.csproj", old_format_project(property_group("<AssemblyName>Our.Lib</AssemblyName>")))
        return self.run_main("conflicts", "--root", str(self.root / "App"))

    def test_a_redirect_whose_assembly_is_referenced_at_no_known_version_is_reported_as_unchecked(self) -> None:
        code, rows = self.conflicts(
            '<Reference Include="System.Net.Http" /><PackageReference Include="Outer" Version="1.0.0" />'
            '<Reference Include="Known, Version=2.0.0.0" />',
            ("System.Net.Http", "9.0.0.0"),
            ("Outer", "1.0.0.0"),
            ("Known", "2.0.0.0"),
            ("Gone", "3.0.0.0"),
        )
        reason = (
            "no Reference of App.csproj states the version of these assemblies, which it reaches, so whether their "
            "redirects are stale is not checked: System.Net.Http to 9.0.0.0, Outer to 1.0.0.0"
        )
        self.assertEqual([["app.config", reason]], self.lines(rows, "UNREADABLE"))
        self.assertEqual([["App.csproj", "app.config", "Gone", "3.0.0.0"]], self.lines(rows, "REDIRECT_UNREFERENCED"))
        self.assertEqual([["0", "0"]], self.lines(rows, "SUMMARY"))
        self.assertEqual(1, code)

    def test_a_redirect_for_a_referenced_project_s_assembly_is_unchecked_and_never_called_unreferenced(self) -> None:
        self.write("App.sln", solution("App\\App.csproj", "Lib\\Lib.csproj"))
        self.conflicts('<ProjectReference Include="..\\Lib\\Lib.csproj" />', ("our.lib", "1.0.0.0"))
        _, rows = self.run_main("conflicts", "--root", str(self.root / "App.sln"))
        self.assertEqual([], self.lines(rows, "REDIRECT_UNREFERENCED"))
        unchecked = self.lines(rows, "UNREADABLE")
        self.assertEqual(["App/app.config"], [row[0] for row in unchecked])
        self.assertTrue(unchecked[0][1].endswith("not checked: our.lib to 1.0.0.0"), unchecked)

    def redirects_of_app(self, *names: str) -> tuple[list[str], list[str]]:
        """The assemblies App's redirects name that `conflicts` leaves unchecked, and those it calls unreferenced."""
        self.write("App/app.config", redirects_config(*((name, "2.0.0.0") for name in names)))
        _, rows = self.run_main(
            "conflicts", "--project", str(self.root / "App" / "App.csproj"), "--root", str(self.root)
        )
        unchecked = [row[1].split("not checked: ")[1] for row in self.lines(rows, "UNREADABLE")]
        listed = [item.removesuffix(" to 2.0.0.0") for line in unchecked for item in line.split(", ")]
        return listed, [row[2] for row in self.lines(rows, "REDIRECT_UNREFERENCED")]

    def test_a_redirect_for_what_any_project_it_reaches_brings_in_is_unchecked(self) -> None:
        above = '<ItemGroup><ProjectReference Include="..\\{0}\\{0}.csproj" /></ItemGroup>'
        own = '<ItemGroup><Reference Include="Deep, Version=2.0.0.0" /><Reference Include="System.Web" /></ItemGroup>'
        self.write("App/App.csproj", old_format_project(above.format("Lib")))
        self.write("Lib/Lib.csproj", old_format_project(above.format("Base") + ASKS_FOR_OUTER))
        name = property_group("<AssemblyName>Our.Base</AssemblyName>")
        self.write("Base/Base.csproj", old_format_project(name + own))
        self.write("Base/packages.config", packages_config(("Ships", "1.0.0"), ("Meta", "1.0.0")))
        self.write("packages/Ships.1.0.0/Ships.nuspec", plain_nuspec("Ships", "1.0.0"))
        self.write("packages/Ships.1.0.0/lib/net472/Shipped.dll", "")
        self.write("packages/Meta.1.0.0/Meta.nuspec", plain_nuspec("Meta", "1.0.0"))
        reached = ["Lib", "our.base", "Outer", "Deep", "System.Web", "Shipped"]
        self.assertEqual((reached, ["Ships", "Meta", "Gone"]), self.redirects_of_app(*reached, "Ships", "Meta", "Gone"))

    def test_a_restored_project_reaches_a_referenced_one_under_the_framework_its_restore_resolved(self) -> None:
        lib = property_group("<TargetFrameworks>net472;net8.0</TargetFrameworks>") + "<ItemGroup>{}</ItemGroup>"
        either = "".join(
            f"<Reference Include=\"{name}\" Condition=\"'$(TargetFramework)' == '{framework}'\" />"
            for name, framework in (("Old.Only", "net472"), ("New.Only", "net8.0"))
        )
        base = '<ProjectReference Include="..\\Base\\Base.csproj" />'
        self.write(
            "App/App.csproj",
            sdk_style_project('<ItemGroup><ProjectReference Include="..\\Lib\\Lib.csproj" /></ItemGroup>'),
        )
        self.write("Lib/Lib.csproj", sdk_project(lib.format(either + base)))
        self.write("Base/Base.csproj", sdk_style_project(""))
        target = {"Lib/1.0.0": entry(NET472, "Base/1.0.0"), "Base/1.0.0": entry(NET472)}
        assets = restored_project(self.root, "App", {NET472: target}, {}, ("Lib",))
        self.write("App/obj/project.assets.json", assets)
        built = {framework: {"Base/1.0.0": entry(NET472)} for framework in (NET472, NET8)}
        self.write("Lib/obj/project.assets.json", restored_project(self.root, "Lib", built, {}, ("Base",)))
        self.assertEqual((["Base", "Old.Only"], ["New.Only"]), self.redirects_of_app("Base", "Old.Only", "New.Only"))

    def test_a_config_whose_every_redirect_is_checked_has_no_such_line(self) -> None:
        code, rows = self.conflicts('<Reference Include="Known, Version=2.0.0.0" />', ("Known", "2.0.0.0"))
        self.assertEqual((0, []), (code, self.lines(rows, "UNREADABLE")))
