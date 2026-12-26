"""Judge runtime discovery for the deployable workflow, and write its step summary.

Usage:
  python tools/deployable_report.py verify --label NAME --deploy-verify-exit CODE --deploy-verify-log FILE
                                            --results FILE
  python tools/deployable_report.py layout --label NAME --results FILE
  python tools/deployable_report.py leftovers --results FILE
  python tools/deployable_report.py summary --results FILE [--note TEXT ...] [--summary FILE]
  python tools/deployable_report.py pin --program NAME --wanted VERSION
  python tools/deployable_report.py bash --at-least VERSION

`verify` asks Codex CLI and Copilot CLI which skills they find, the way `python deploy.py verify` does, from a
throwaway working directory made a git repository of its own, so no project skill above it is listed, and judges
each runtime: PASSED when it finds every adapter, SKIPPED when it refuses to list skills until someone signs in,
FAILED otherwise, a runtime that is not installed included, because the workflow installed both. It judges a failure
when any runtime FAILED, when every runtime was SKIPPED (nothing was checked), or when `deploy.py verify` failed for a
reason no skip explains: a skip explains only a failure verify's saved output names for runtimes SKIPPED here. It
appends the pass to the results file. `summary` renders the tool versions and every recorded pass as Markdown,
appended to the step summary file (GITHUB_STEP_SUMMARY by default; an empty --summary is a usage error) and printed.

`layout` is the Claude Code check. Claude Code reads ~/.claude/skills directly, with no adapter, and has no command
that lists skills without a session, so this checks the files instead: Claude Code is installed, every skill the
manifest owns has a non-empty SKILL.md, and every agent it owns is in place. That is a file-layout check, not a
discovery check, and the result says so. It joins the pass with the same label in the results file.

`leftovers` is the uninstall check. After the uninstall, it names every entry, files and directories alike, in the
directories items deploy to, and each item the manifest still records, and records them for the summary. It allows
what the uninstall leaves by design: the manifest, which keeps the source's entry with no items, and each directory's
retained backups. Every path the deployment owns is an entry of one of those directories, so the listing after the
uninstall is the whole check and nothing is saved before it; the workflow's step before the uninstall is the layout
check, which refuses a profile with nothing deployed. One of those directories that cannot be examined or listed, or a
file in its place, is an `ERROR:` line naming it, since an empty listing would read as a clean uninstall.

`pin` checks that a runtime the workflow installed is the version it asked for. It prints `NAME --version: TEXT`,
what the program reported, and passes when VERSION is `latest` or the version in that text is VERSION, compared as
numbers part by part, so `1.0.9` does not match `1.0.98`. Otherwise it prints a `::error::` line saying why, a
program that is not on PATH, that fails, or that reports no or another version.

`bash` checks that the Bash the deployer runs is no older than VERSION. It finds Bash as the deployer does, the first
`bash` on PATH on Linux and macOS and Git for Windows' Bash on Windows, and prints `NAME: PATH: TEXT`, the first line
that Bash reported for `--version`. It passes when that version is VERSION or newer, compared as numbers part by part,
so macOS's own `/bin/bash`, a Bash 3.2, fails a floor of 5.2. Otherwise it prints a `::error::` line saying why: no
Bash found, one that fails, one that reports no version or an older one, or a VERSION that is not a version. The
summary's tool versions name the same Bash and where it was found.

An absent results file starts an empty record. A results file that cannot be read, is not JSON, or does not hold a
JSON array, and a results file that cannot be written are each an `ERROR:` line naming the file, leaving the file as
it was, and so is a folder items deploy to that cannot be listed; each ends with the step to take, after a space.

Nothing here starts a model.

Exit status:
  0  the command's check passed, or its record or summary was written
  1  verify judged a failure, layout failed, leftovers named an entry, pin found another version, bash found none or
     an older one, an ERROR: line for a home that is no absolute path or for a verify working directory git cannot
     make a repository of its own, or a last line FAILED <reason>
  2  a usage error, or an ERROR: line for a results file or a deployed directory it cannot read or write
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import os
import re
import shutil
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import atomic_file
import file_presence
import json_reader
import json_writer
import private_folder
import whole_number
from markdown_literal import markdown_line
from process_exit import stated_exit
from runtime_support import RUNTIME_NAMES, RUNTIME_TITLES
from text_lines import program_lines

from deployer import discovery, journal, manifest, platform_support, tools, verify
from deployer.arguments import PROG, VERIFY_COMMAND_LINE
from deployer.errors import DeployError
from deployer.kinds import KINDS
from deployer.paths import Paths, validate_managed_roots

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
# The commands that read the deployed home, and so take --home and --source.
DEPLOYMENT_COMMANDS = ("verify", "layout", "leftovers")

PASSED = "PASSED"
SKIPPED = "SKIPPED"
FAILED = "FAILED"
# The step each refusal of the results file, or of a folder items deploy to, ends with, on a line of its own.
READ_STEP = "Check that --results names a file you can read, then run the command again."
FOREIGN_STEP = (
    "The file is not a record this tool wrote: point --results at a new file, or delete this one to start the record "
    "again."
)
WRITE_STEP = "Check that you can write --results and the folder that holds it, then run the command again."
LIST_STEP = "Check that the folder exists and that you can read it, then run the command again."
# The exit code of a results file the tool cannot read or write, apart from the 1 a check's failure returns.
INPUT_ERROR = 2
CLAUDE = RUNTIME_NAMES["claude-code"]
# What a runtime says when it will not list skills for want of a sign-in. Anything else is a failure.
SIGN_IN = re.compile(r"\b(?:log(?:ged)?[ -]?in|sign(?:ed)?[ -]?in|authenticat\w*|unauthori[sz]ed|401)\b", re.IGNORECASE)
# The programs whose versions the summary records, by the name a person knows them by.
VERSIONED = (
    ("Git", "git"),
    ("ShellCheck", "shellcheck"),
    ("PowerShell 7", "pwsh"),
    ("GitHub CLI", "gh"),
    ("Node.js", "node"),
    ("npm", "npm"),
    *((RUNTIME_TITLES[runtime], name) for runtime, name in RUNTIME_NAMES.items()),
)
# What a directory items deploy to holds after the uninstall by design, beside nothing else: the manifest, which keeps
# the source's entry with no items, and the backups a run retained (docs/installation.md, "Uninstalling").
BACKUPS = ".backups"
UNINSTALL = "uninstall"
Find = Callable[[str], "str | None"]
FindBash = Callable[[], "str | None"]
RunVersion = Callable[[list[str]], "tuple[int, str]"]


# Commands whose program the commands reader cannot read, by the scope that starts them, and why.
COMMANDS_ALLOWED = {
    "_run_version": "runs the version command of each program the summary records",
    "_pin": "runs the program the command line names, located with find_executable",
    "_bash": "runs the Bash the deployer finds, located with platform_support.find_bash",
}


# Each write the tracked-write policy of tests/validation/fsops_platform.py finds here that is no write of a tracked
# file, with why.
TRACKED_WRITES_ALLOWED = {
    "atomic_file.TRACKED_FILE_MODE": "writes the --results file the caller names, which the checkout does not track",
}
# The presence reads and removals here that read a path they cannot stat, list, or remove as nothing there,
# each with why that is the answer it should give.
PRESENCE_ALLOWED = {
    "check_runtimes": "removes its throwaway work folder under the temporary directory once the runtimes are judged; "
    "nothing reads it after",
    "_verify_log": ("an empty log names no runtime, so a deploy.py verify that failed counts as a failure of its own"),
}


@dataclass(frozen=True)
class RuntimeResult:
    runtime: str
    status: str
    detail: str = ""


def report_error(error: DeployError) -> None:
    """Print an error as one line on stderr: its ERROR line and its remedy, so the line that names what failed is the
    last, and without the deployer's hint to rerun with --debug, which this tool does not take."""
    print(error.one_line(), file=sys.stderr)


def sign_in_problem(message: str) -> bool:
    return SIGN_IN.search(message) is not None


def check_runtimes(
    paths: Paths, environment: Mapping[str, str], find: Find | None = None, talk: discovery.Converse | None = None
) -> list[RuntimeResult]:
    """Judge every runtime against the adapters the manifest records."""
    find = find or platform_support.find_executable
    names = verify.adapter_names(manifest.load(paths.manifest_file))
    if not names:
        validate_managed_roots(paths)
        where = platform_support.normalize(paths.adapter_dest_dir)
        raise DeployError(f"ERROR: No runtime adapters are deployed in {where}.", f"Deploy first with '{PROG}'.")
    results: list[RuntimeResult] = []
    executables = {runtime: find(runtime) for runtime in discovery.RUNTIMES}
    # An empty working directory that is a git repository of its own, as verify's is, so no project skill, in it or
    # in a folder above it, stands in for an adapter. With no runtime installed nothing lists from it, so git, which
    # makes it one, is not needed then.
    workdir = Path(tempfile.mkdtemp(prefix="deployable-report-", dir=private_folder.temporary_directory()))
    try:
        if any(executables.values()):
            verify.bound_working_directory(workdir, "the report")
        for runtime, executable in executables.items():
            if executable is None:
                results.append(RuntimeResult(runtime, FAILED, "not installed"))
                continue
            try:
                listing = discovery.list_skills(runtime, executable, workdir, environment, talk=talk)
            except discovery.ListingError as exc:
                status = SKIPPED if sign_in_problem(str(exc)) else FAILED
                results.append(RuntimeResult(runtime, status, f"cannot list its skills: {exc}"))
                continue
            problems = [
                line for line in verify.runtime_lines(names, listing, paths.adapter_dest_dir) if line.action != "FOUND"
            ]
            if problems:
                shown = "; ".join(
                    f"{line.name} {line.action}{f' ({line.detail})' if line.detail else ''}" for line in problems
                )
                results.append(RuntimeResult(runtime, FAILED, shown))
            else:
                results.append(RuntimeResult(runtime, PASSED, f"{len(names)} adapters found"))
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    return results


def check_layout(paths: Paths, find: Find | None = None) -> RuntimeResult:
    """Claude Code reads the deployed files directly, so check that it is installed and the files are in place."""
    find = find or platform_support.find_executable
    owned = manifest.load(paths.manifest_file)
    entries = list(owned.sources.values())
    skills = sorted({name for entry in entries for name in (entry.get("skills") or {})})
    agents = sorted({name for entry in entries for name in (entry.get("agents") or {})})
    if not skills:
        validate_managed_roots(paths)
        where = platform_support.normalize(paths.dest_dir)
        raise DeployError(f"ERROR: No skills are deployed in {where}.", f"Deploy first with '{PROG}'.")
    problems = [] if find(CLAUDE) else ["not installed"]
    # A file whose stat fails, or something other than a file in its place, is a problem naming it so, as a missing one
    # is, never raised past the report and never called missing.
    for name in skills:
        file = paths.dest_dir / name / "SKILL.md"
        reason = file_presence.refusal_reason(file)
        if reason is None:
            try:
                reason = file_presence.MISSING if file.stat().st_size == 0 else None
            except OSError as error:
                reason = f"cannot be examined: {error.strerror or error}"
        if reason == file_presence.MISSING:
            problems.append(f"{name}/SKILL.md missing or empty")
        elif reason is not None:
            problems.append(f"{name}/SKILL.md {reason}")
    for name in agents:
        reason = file_presence.refusal_reason(paths.agent_dest_dir / name)
        if reason == file_presence.MISSING:
            problems.append(f"agent {name} missing")
        elif reason is not None:
            problems.append(f"agent {name} {reason}")
    if problems:
        return RuntimeResult(CLAUDE, FAILED, "; ".join(problems))
    plural = "agent" if len(agents) == 1 else "agents"
    return RuntimeResult(
        CLAUDE,
        PASSED,
        f"{len(skills)} skills and {len(agents)} {plural} in place (file layout only, no session started)",
    )


def _item_roots(paths: Paths) -> list[Path]:
    """The directories items deploy to, once each, in the kinds' order."""
    return list(dict.fromkeys(journal.root_directory(paths, kind.root) for kind in KINDS))


def _root_entries(paths: Paths) -> set[Path]:
    """Every entry in the directories items deploy to, files included, but the manifest and the retained backups. A
    directory that is not there holds none; one that cannot be examined or listed, or a file in its place, is a
    DeployError, never a directory holding nothing."""
    found: set[Path] = set()
    for root in _item_roots(paths):
        try:
            if file_presence.is_directory(root):
                found.update(
                    entry for entry in root.iterdir() if entry != paths.manifest_file and entry.name != BACKUPS
                )
        except OSError as exc:
            where = platform_support.normalize(root)
            raise DeployError(f"ERROR: Cannot list {where}: {exc}", LIST_STEP, exit_code=INPUT_ERROR) from exc
    return found


def _manifest_items(paths: Paths) -> list[tuple[str, str, Path]]:
    """Each item the manifest records, as its source, its kind's noun, and its deployed path."""
    owned = manifest.load(paths.manifest_file)
    return [
        (source_id, kind.noun, journal.root_directory(paths, kind.root) / name)
        for source_id in sorted(owned.sources)
        for kind in KINDS
        for name in sorted(owned.ownership(source_id).of(kind))
    ]


def leftovers(paths: Paths) -> list[str]:
    """After the uninstall: each entry where items deploy and each item the manifest still records, named by its path
    or by the source that still owns it. Each item deploys to a direct child of its kind's directory, so the listing
    names every path the deployment owned that is still there."""
    left = sorted(platform_support.normalize(path) for path in _root_entries(paths))
    left += [
        f"manifest source '{source_id}' still owns {noun} {platform_support.normalize(path)}"
        for source_id, noun, path in _manifest_items(paths)
    ]
    return left


def verify_failures(output: str) -> set[str]:
    """The runtimes `deploy.py verify` names on its line saying which it failed for, by the names discovery uses; a
    name it does not know stays as printed."""
    runtimes = {label: runtime for runtime, label in discovery.LABELS.items()}
    for line in program_lines(output):
        if line.startswith(verify.FAILED_FOR):
            return {runtimes.get(name, name) for name in line[len(verify.FAILED_FOR) :].rstrip(".").split(" and ")}
    return set()


def exit_code(results: list[RuntimeResult], deploy_verify_exit: int, deploy_verify_output: str) -> int:
    statuses = [result.status for result in results]
    if FAILED in statuses or all(status == SKIPPED for status in statuses):
        return 1
    if deploy_verify_exit == 0:
        return 0
    # deploy.py verify also fails for a runtime that cannot list, which a skip here explains. A failure it names for a
    # runtime that passed here, or one that names no runtime, is a failure of its own.
    failed = verify_failures(deploy_verify_output)
    skipped = {result.runtime for result in results if result.status == SKIPPED}
    return 0 if failed and failed <= skipped else 1


# The log is what deploy.py verify printed, which the workflow saved to a file no reading can tell from its path, so
# validation reads it as a program's output only by this declaration.
OUTPUT_SOURCES = {"_verify_log.path": "the output of deploy.py verify, which the workflow saved to a file"}


def _verify_log(path: str) -> str:
    """The saved output of deploy.py verify, or "" when there is none to read; PowerShell may start it with a BOM."""
    try:
        return Path(path).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""


def _run_version(arguments: list[str]) -> tuple[int, str]:
    result = platform_support.run_tool(arguments)
    return result.returncode, result.output


def tool_versions(
    find: Find | None = None, run: RunVersion = _run_version, find_bash: FindBash | None = None
) -> list[tuple[str, str]]:
    """Each program's version as the summary records it: Python's own, then the Bash the deployer finds, with where it
    found it, then each program VERSIONED names, found on PATH."""
    find = find or platform_support.find_executable
    versions = [("Python", tools.format_version(tools.python_version()))]
    bash = find_bash() if find_bash is not None else platform_support.find_bash()
    if bash is None:
        versions.append((platform_support.BASH_NAME, "not installed"))
    else:
        code, output = run([bash, "--version"])
        version = tools.parse_version(output) if code == 0 else None
        found = tools.format_version(version) if version else "version could not be read"
        versions.append((platform_support.BASH_NAME, f"{found} at `{bash}`"))
    for label, name in VERSIONED:
        path = find(name)
        if path is None:
            versions.append((label, "not installed"))
            continue
        code, output = run([path, "--version"])
        version = tools.parse_version(output) if code == 0 else None
        versions.append((label, tools.format_version(version) if version else "version could not be read"))
    return versions


def render_summary(passes: list[dict[str, Any]], versions: list[tuple[str, str]], notes: list[str]) -> str:
    lines = [
        f"## Deployability on a fresh {platform_support.PLATFORM_NAME} runner",
        "",
        "### Tool versions",
        "",
        "| Tool | Version |",
        "|---|---|",
        *(f"| {label} | {version} |" for label, version in versions),
    ]
    lines += ["", "### Runtime discovery", "", "| Pass | Runtime | Result | Detail |", "|---|---|---|---|"]
    for item in passes:
        for result in item.get("results", []):
            # A runtime's own output, so literal text on one line, whatever pipes, backslashes, or Markdown it holds.
            detail = markdown_line(str(result.get("detail", "")))
            lines.append(f"| {item.get('label', '')} | {result['runtime']} | {result['status']} | {detail} |")
    for item in passes:
        if "left" in item:
            lines += ["", "### After the uninstall", ""]
            lines += [f"- Left: `{path}`" for path in item["left"]] or ["Nothing deployed is left."]
    if notes:
        lines += ["", "### Notes", "", *(f"- {note}" for note in notes)]
    return "\n".join(lines) + "\n"


def _pass_problem(item: object) -> str | None:
    """What makes one recorded pass other than this tool writes it, or None: an object whose `label` is a string, whose
    `results` is an array of objects with string `runtime`, `status`, and `detail`, and whose `left` is an array of
    strings, each when present."""
    if not isinstance(item, dict):
        return "a pass is not a JSON object"
    if not isinstance(item.get("label", ""), str):
        return "a pass's label is not a string"
    results = item.get("results", [])
    if not isinstance(results, list):
        return "a pass's results are not a JSON array"
    for result in results:
        if not isinstance(result, dict):
            return "a result is not a JSON object"
        if not all(isinstance(result.get(key), str) for key in ("runtime", "status")):
            return "a result's runtime or status is not a string"
        if not isinstance(result.get("detail", ""), str):
            return "a result's detail is not a string"
    left = item.get("left", [])
    if not isinstance(left, list) or not all(isinstance(entry, str) for entry in left):
        return "a pass's left is not a JSON array of strings"
    return None


def _read_results(path: Path) -> list[dict[str, Any]]:
    """The recorded passes, none when the file is absent; a file that cannot be read as a JSON array of passes as this
    tool writes them is an input error, which leaves the file as it is."""
    try:
        if not file_presence.is_present(path):
            return []
        data = json_reader.read_file(path)
    except (OSError, ValueError) as exc:
        # A file that cannot be read is cleared by its reader; one that is not JSON is no record this tool wrote.
        step = READ_STEP if isinstance(exc, OSError) else FOREIGN_STEP
        raise DeployError(f"ERROR: Cannot read the results file: {path}: {exc}", step, exit_code=INPUT_ERROR) from exc
    if not isinstance(data, list):
        raise DeployError(f"ERROR: Results file is not a JSON array: {path}", FOREIGN_STEP, exit_code=INPUT_ERROR)
    for item in data:
        problem = _pass_problem(item)
        if problem is not None:
            raise DeployError(
                f"ERROR: Results file is malformed: {path}: {problem}", FOREIGN_STEP, exit_code=INPUT_ERROR
            )
    return data


def _write_results(path: Path, passes: list[dict[str, Any]]) -> None:
    try:
        json_writer.write(path, passes, indent=2, mode=atomic_file.TRACKED_FILE_MODE)
    except (OSError, json_writer.JsonWriteRefused) as exc:
        raise DeployError(
            f"ERROR: Cannot write the results file: {path}: {exc}", WRITE_STEP, exit_code=INPUT_ERROR
        ) from exc


def _record(results_file: Path, label: str, results: list[RuntimeResult]) -> None:
    """Add results to the pass with this label, or start the pass."""
    passes = _read_results(results_file)
    items = [{"runtime": r.runtime, "status": r.status, "detail": r.detail} for r in results]
    for item in passes:
        if item.get("label") == label:
            item.setdefault("results", []).extend(items)
            break
    else:
        passes.append({"label": label, "results": items})
    _write_results(results_file, passes)


def _record_leftovers(results_file: Path, left: list[str]) -> None:
    """Replace the uninstall's record of what was left, or start it."""
    passes = [item for item in _read_results(results_file) if item.get("label") != UNINSTALL]
    passes.append({"label": UNINSTALL, "left": left})
    _write_results(results_file, passes)


def _verify(arguments: argparse.Namespace) -> int:
    paths = Paths(Path(arguments.source), Path(arguments.home))
    try:
        results = check_runtimes(paths, dict(os.environ))
    except DeployError as exc:
        report_error(exc)
        return exc.exit_code
    for result in results:
        print(f"{result.status} {result.runtime} {result.detail}".rstrip())
    try:
        _record(Path(arguments.results), arguments.label, results)
    except DeployError as exc:
        report_error(exc)
        return exc.exit_code
    return exit_code(results, arguments.deploy_verify_exit, _verify_log(arguments.deploy_verify_log))


def _layout(arguments: argparse.Namespace) -> int:
    paths = Paths(Path(arguments.source), Path(arguments.home))
    try:
        result = check_layout(paths)
    except DeployError as exc:
        report_error(exc)
        return exc.exit_code
    print(f"{result.status} {result.runtime} {result.detail}".rstrip())
    try:
        _record(Path(arguments.results), arguments.label, [result])
    except DeployError as exc:
        report_error(exc)
        return exc.exit_code
    return 0 if result.status == PASSED else 1


def _leftovers(arguments: argparse.Namespace) -> int:
    paths = Paths(Path(arguments.source), Path(arguments.home))
    try:
        left = leftovers(paths)
        _record_leftovers(Path(arguments.results), left)
    except DeployError as exc:
        report_error(exc)
        return exc.exit_code
    for item in left:
        print(f"::error::left after uninstall: {item}")
    if left:
        return 1
    print("Nothing deployed is left where skills, runtime adapters, and agents deploy.")
    return 0


def pin_problem(reported: str, wanted: str) -> str | None:
    """Why a program that reported `reported` for `--version` is not the version `wanted`, or None when it is or when
    `wanted` is `latest`; versions compare as numbers, never as text."""
    if wanted == "latest":
        return None
    expected = tools.parse_version(wanted)
    if expected is None or tools.format_version(expected) != wanted:
        return f"is asked for {wanted}, which is not a version"
    if tools.parse_version(reported) != expected:
        return f"reports '{reported}', not the requested version {wanted}"
    return None


def _pin(arguments: argparse.Namespace) -> int:
    program, wanted = arguments.program, arguments.wanted
    path = platform_support.find_executable(program)
    if path is None:
        print(f"::error::{program} is not on PATH")
        return 1
    code, output = _run_version([path, "--version"])
    reported = output.strip()
    print(f"{program} --version: {reported}")
    problem = f"exits {stated_exit(code)}" if code != 0 else pin_problem(reported, wanted)
    if problem is not None:
        print(f"::error::{program} {problem}")
        return 1
    return 0


def bash_problem(reported: str, floor: str) -> str | None:
    """Why a Bash that reported `reported` for `--version` is older than `floor`, or None when it is `floor` or newer;
    versions compare as numbers, never as text."""
    minimum = tools.parse_version(floor)
    if minimum is None or tools.format_version(minimum) != floor:
        return f"is held to {floor}, which is not a version"
    version = tools.parse_version(reported)
    if version is None:
        return f"reports '{reported}', which names no version"
    if version < minimum:
        return f"is {tools.format_version(version)}, older than {floor}"
    return None


def _bash(arguments: argparse.Namespace) -> int:
    name = platform_support.BASH_NAME
    path = platform_support.find_bash()
    if path is None:
        print(f"::error::{platform_support.BASH_MISSING}")
        return 1
    code, output = _run_version([path, "--version"])
    reported = next(iter(program_lines(output.strip())), "")
    print(f"{name}: {path}: {reported}")
    problem = f"exits {stated_exit(code)}" if code != 0 else bash_problem(reported, arguments.at_least)
    if problem is not None:
        print(f"::error::{name} at {path} {problem}")
        return 1
    return 0


def _summary(arguments: argparse.Namespace) -> int:
    try:
        passes = _read_results(Path(arguments.results))
    except DeployError as exc:
        report_error(exc)
        return exc.exit_code
    versions = [] if arguments.no_probe else tool_versions()
    text = render_summary(passes, versions, arguments.note)
    print(text, end="")
    target = arguments.summary if arguments.summary is not None else os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with Path(target).open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("verify", "layout", "leftovers", "summary"):
        command = commands.add_parser(name)
        command.add_argument("--results", required=True, help="the JSON file that collects each pass")
    for name in DEPLOYMENT_COMMANDS:
        # The home is read once the command line parses, so --help and a usage error never depend on it.
        commands.choices[name].add_argument("--home", default=None, help=argparse.SUPPRESS)
        commands.choices[name].add_argument("--source", default=str(REPOSITORY_ROOT), help=argparse.SUPPRESS)
    for name in ("verify", "layout"):
        commands.choices[name].add_argument("--label", required=True)
    commands.choices["verify"].add_argument(
        "--deploy-verify-exit", type=whole_number.argument(-(2**31), 2**31 - 1), required=True
    )
    commands.choices["verify"].add_argument(
        "--deploy-verify-log", required=True, help=f"the saved output of {VERIFY_COMMAND_LINE}"
    )
    commands.choices["summary"].add_argument("--note", action="append", default=[])
    commands.choices["summary"].add_argument("--summary", default=None)
    commands.choices["summary"].add_argument("--no-probe", action="store_true", help=argparse.SUPPRESS)
    pin = commands.add_parser("pin")
    pin.add_argument("--program", required=True, help="the runtime's command, such as claude")
    pin.add_argument("--wanted", required=True, help="the version the workflow installed, or latest")
    bash = commands.add_parser("bash")
    bash.add_argument("--at-least", required=True, help="the oldest Bash version the deployment may run on")
    arguments = parser.parse_args(argv)
    if arguments.command == "summary" and arguments.summary is not None and not arguments.summary.strip():
        parser.error("--summary takes a file, not an empty value")
    if arguments.command in DEPLOYMENT_COMMANDS and arguments.home is None:
        try:
            arguments.home = str(platform_support.home_directory())
        except DeployError as exc:
            report_error(exc)
            return exc.exit_code
    handlers = {
        "verify": _verify,
        "layout": _layout,
        "leftovers": _leftovers,
        "summary": _summary,
        "pin": _pin,
        "bash": _bash,
    }
    return handlers[arguments.command](arguments)


if __name__ == "__main__":
    run_main(main, errors="backslashreplace")
