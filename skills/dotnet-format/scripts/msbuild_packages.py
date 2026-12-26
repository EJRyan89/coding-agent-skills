"""Whether the solution references the Roslynator package the C# layout rules run from, read from MSBuild's own
evaluation of each project that owns a changed file.

    package --repo-root R --solution S --file-list LIST   report whether the package's layout rules run

It prints `PACKAGE Roslynator.Formatting.Analyzers present|missing`, or `... unknown <reason>`, one tab-separated fact
per line. The package is present when MSBuild's evaluation of each project of the solution that owns a listed file
(`dotnet msbuild -getItem`, conditions and imports settled as a build settles them) holds a PackageReference to it, or
an Analyzer item of its assembly, as a packages.config project does; missing when one project's holds neither, or when
no project of the solution owns a listed file; and unknown when dotnet is not installed or MSBuild cannot evaluate a
project. The evaluation follows the project's imports and may resolve its SDK, as `dotnet format` does when it loads the
solution, so it runs nothing a `dotnet format` of the same solution would not; it runs the SDK the repository's
global.json picks and the tasks and imports its project files name, so the skill grants this script to no runtime. It
never adds a package reference: the package is advice the skill cannot act on, so its state is never a finding.

It acts only inside the repository. A FILE_LIST entry is read only when it lies inside the repository root, judged
from its text before anything touches it and then by its links, as csharp_layout.py judges one: an entry outside the
root, written as a network share or a device, with a segment Windows reserves as a device, or that a symbolic link or
junction on its way leads out of the root prints `REFUSED <entry> <reason>` and is never read, and the run fails when
no entry is left. A --solution that is absolute or lies outside the root, judged the same way, fails as `FAILED the
solution <solution> is refused: <reason>` before the solution is read. A project the solution lists is evaluated only
when the entry lies inside the repository root, judged the same way, its `..` segments taken by text as MSBuild takes
them: an entry outside the root, written as a network share or a device, or that a link on its way, its own name
included, leads out of the root, prints `REFUSED <entry> <reason>`, which is reported and is no finding, and is never
stat, read, or evaluated. A project file in the folder of a listed file, or the nearest folder above it holding one,
that is a link leading out of the root is never stat or read: the run fails naming it, as for a project it cannot
examine. Limits: MSBuild's evaluation of a project, like the formatter's own load of the solution, reads the imports it
names, a Directory.Build.props above the repository included, wherever they lead, which the script does not judge.

A failure, such as a FILE_LIST or solution it cannot read, prints `FAILED <reason>` as the last line.

Exit status:
  0  the PACKAGE line was printed and no FILE_LIST entry was REFUSED, since a REFUSED line for a project the solution
     lists is reported and is no finding
  1  a FILE_LIST entry was REFUSED, or a last line FAILED <reason>
  2  a usage error
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import re
from collections.abc import Callable, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))

import json_reader
from dotnet_format_targets import Failed as TargetsFailed
from dotnet_format_targets import (
    given_folder,
    inside_root,
    linked_out_refusal,
    owning_projects,
    read_file_list,
    solution_refusal,
)
from dotnet_process import Completed, Services
from dotnet_solution import listed_projects, project_path, refusal
from flat_text import fact_line, flat_text
from process_exit import stated_exit
from text_lines import program_lines
from tree_reader import TreeReader
from xml_reader import XmlRefused

# MSBuild and the .NET host that starts it read and run what the repository's global.json and project files name, so
# the skill leaves this script ungranted.
RUNS_REPOSITORY_CODE = (
    "starts dotnet msbuild, whose .NET host and MSBuild read and run what the target repository's global.json and"
    " project files name"
)
PACKAGE = "Roslynator.Formatting.Analyzers"
# The items of MSBuild's evaluation that show the package: a PackageReference to it, or an Analyzer item of its
# assembly, which a packages.config project lists in its own file; each with the metadata naming it.
PACKAGE_ITEMS = (("PackageReference", "Identity"), ("Analyzer", "Filename"))
MSBUILD_TIMEOUT_SECONDS = 120
# An error line MSBuild prints, which it writes to stdout among its other lines: `<file>(<line>,<column>): error
# MSB4025: <message>`, or `error MSB1009: <message>` for a fault of the command itself.
MSBUILD_ERROR = re.compile(r"\berror [A-Za-z]+[0-9]+ *:")
# The most of MSBuild's output a failure's reason carries, so a project that fails at length still gives one line a
# reader takes in: its first error lines, which name the file and the fault.
MSBUILD_REASON_CHARACTERS = 500


def listed_projects_inside(root: Path, solution: Path, emit: Callable[[str], None]) -> dict[str, Path]:
    """The projects a solution lists, by `TreeReader.key`; a solution that cannot be read fails. An entry
    ejryan89-skill-core's `refusal` refuses, outside `root` or a network-share or device form, or one a link on its
    way, its own name included, leads outside `root` (`linked_out_refusal`), is reported and never stat, opened, or
    evaluated."""
    reader = TreeReader(root)
    try:
        listed = listed_projects(reader.text(solution), solution)
    except XmlRefused as error:
        raise Failed(f"{solution} cannot be read: {error}") from None
    projects: dict[str, Path] = {}
    for entry in listed:
        project = project_path(solution.parent, entry)
        refused = refusal(project, root) or linked_out_refusal(root, project)
        if refused:
            emit(fact_line("REFUSED", entry, refused))
        else:
            projects.setdefault(reader.key(project), project)
    return projects


def msbuild_failure(result: Completed) -> str:
    """Why an MSBuild run that exited nonzero failed, on one line: its exit code, then the error lines it printed, or
    all it printed when it printed none, flattened and cut to MSBUILD_REASON_CHARACTERS; the exit code alone when it
    printed nothing."""
    text = result.output.decode("utf-8", errors="replace")
    errors = [line for line in program_lines(text) if MSBUILD_ERROR.search(line)]
    reason = flat_text("\n".join(errors) or text)
    stated = f"it exited with code {stated_exit(result.returncode)}"
    if not reason:
        return stated
    if len(reason) > MSBUILD_REASON_CHARACTERS:
        reason = reason[:MSBUILD_REASON_CHARACTERS].rstrip() + "..."
    return f"{stated}: {reason}"


def evaluated_reference(root: Path, project: Path, services: Services) -> bool | str:
    """Whether MSBuild's evaluation of the project holds the package, or why it could not tell."""
    name = project.relative_to(root).as_posix()
    arguments = ["dotnet", "msbuild", f"./{project.name}", "-nologo", "-nodeReuse:false"]
    arguments += [f"-getItem:{kind}" for kind, _ in PACKAGE_ITEMS]
    result = services.run(arguments, project.parent, MSBUILD_TIMEOUT_SECONDS)
    if result.timed_out:
        return f"MSBuild did not evaluate {name} within {MSBUILD_TIMEOUT_SECONDS} seconds"
    if result.returncode != 0:
        return f"MSBuild could not evaluate {name}: {msbuild_failure(result)}"
    text = result.output.decode("utf-8", errors="replace")
    unread = f"MSBuild's evaluation of {name} is not the items it was asked for"
    try:
        document, _ = json_reader.raw_decode(text, text.index("{"))
        items = document["Items"]
        found = [item[metadata] for kind, metadata in PACKAGE_ITEMS for item in items.get(kind, [])]
    except (ValueError, KeyError, TypeError, AttributeError):
        return unread
    # MSBuild gives every item's metadata as text, so a value of another kind is output of a shape this does not read.
    if not all(isinstance(value, str) for value in found):
        return unread
    # NuGet and MSBuild compare a package id or a file name ordinally ignoring case, which only ASCII letters can match
    # against this ASCII name: Unicode case folding would read a long s or a Kelvin sign as the letter it imitates.
    return any(isinstance(value, str) and value.isascii() and value.lower() == PACKAGE.lower() for value in found)


def package_state(
    root: Path, solution: Path, files: list[str], services: Services, emit: Callable[[str], None]
) -> tuple[str, str]:
    """The package's state for the projects of the solution that own a listed file, and why when it is unknown:
    missing as soon as one evaluation lacks it, unknown when none lacks it but one could not be evaluated."""
    listed = listed_projects_inside(root, solution, emit)
    reader = TreeReader(root)
    projects: dict[str, Path] = {}
    for name in files:
        for project in owning_projects(root, root / name):
            if reader.key(project) in listed:
                projects.setdefault(reader.key(project), project)
    if projects and not services.which("dotnet"):
        return "unknown", "dotnet is not installed, so MSBuild cannot evaluate the projects"
    unknown = ""
    for project in projects.values():
        state = evaluated_reference(root, project, services)
        if state is False:
            return "missing", ""
        if isinstance(state, str):
            unknown = unknown or state
    if unknown:
        return "unknown", unknown
    return ("present", "") if projects else ("missing", "")


class Failed(Exception):
    pass


def report_package(
    root: Path, solution: Path, listed: list[str], services: Services, emit: Callable[[str], None]
) -> bool:
    """Print the package's state for the listed files inside the root, and return whether an entry was refused. An
    entry `inside_root` refuses is never judged, and a list it refuses whole fails."""
    files = inside_root(root, listed, emit)
    if not files:
        raise Failed("no listed file lies inside the repository root")
    state, reason = package_state(root, solution, files, services, emit)
    emit(fact_line("PACKAGE", PACKAGE, state, *([reason] if reason else [])))
    return len(files) < len(listed)


def main(argv: Sequence[str] | None = None, services: Services | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    package_parser = commands.add_parser("package", help="report whether the package's layout rules run")
    package_parser.add_argument("--repo-root", required=True, type=Path)
    package_parser.add_argument("--solution", required=True, help="SOLUTION path, relative to the repository root")
    package_parser.add_argument("--file-list", required=True, type=Path, help="FILE_LIST from dotnet_format_targets.py")
    arguments = parser.parse_args(argv)
    root = given_folder(arguments.repo_root)
    try:
        try:
            names = read_file_list(arguments.file_list)
        except ValueError as exc:
            raise Failed(str(exc)) from None
        refused_solution = solution_refusal(root, arguments.solution)
        if refused_solution:
            raise Failed(refused_solution)
        refused = report_package(root, root / arguments.solution, names, services or Services(), print)
    except (Failed, TargetsFailed, OSError) as error:
        print(f"FAILED {flat_text(str(error))}")
        return 1
    return 1 if refused else 0


if __name__ == "__main__":
    run_main(main, errors="replace")
