"""Repository hygiene: no private machine or organization names, no row or decision named by its date, no release named
in docs/design.md, and tracked Claude Code settings that hold only the schema and attribution."""

from __future__ import annotations

import re
import stat
import sys
import unicodedata
import unittest
from pathlib import Path

import json_reader
import whole_number
from file_presence import is_present
from flat_text import flat_text
from link_probe import UnreadableLink, is_link_or_junction, link_text
from markdown_sections import top_level_sections
from path_keys import path_order
from text_lines import text_lines
from validation_support import REPOSITORY_ROOT, nothing_read, repository_files, repository_paths

# A path into a real profile or home, up to its account name, which this policy and the captured-output samples'
# check (tests/tools/test_captured_samples.py) both read as PROFILE. Windows' own profile folder, on any drive or
# through a machine's administrative share (`\\<host>\c$\Users`), its separators repeated as an escaped string writes
# them, as JSON or a Python literal does. Then, each only before an account name that starts with a word character, so
# `/home/.agents` under a fixture's home of `/home` and `/home/$USER` are none: the same folder as Git Bash
# (`/c/Users`), Cygwin, and WSL (`/mnt/c/Users`) name it; a macOS or Linux home, `/Users`, `/home`, or Fedora Atomic's
# `/var/home`, and macOS's `/Users` as its data volume (`/System/Volumes/Data/Users`) or another disk
# (`/Volumes/<disk>/Users`) names it, in their own case, so `github.com/users/` is none; and a WSL home as Windows
# names it, `\\wsl.localhost\<distro>\home` or `\\wsl$\<distro>\home`. A separator in these forms may be repeated, as
# in `/home//<name>`. A rooted form is none after a word character, `.`, `<`, or `>`, so `example.com/home/x` and
# `<temp>/home/x` are none.
WINDOWS_PROFILE = (
    r"(?:(?-i:[A-Za-z]):|[/\\]{2,}[^/\\\s]+[/\\]+(?-i:[A-Za-z])\$)[/\\]+(?:Users|Documents and Settings)\b[/\\]*+"
)
UNIX_PROFILE = (
    r"(?:(?<![\w.<>])/(?:(?-i:[A-Za-z])|cygdrive/+(?-i:[A-Za-z])|mnt/+(?-i:[A-Za-z]))/+Users/+"
    r"|(?-i:(?<![\w.<>])/(?:var/+home|home|(?:System/+Volumes/+Data/+|Volumes/+[^/\r\n]+/+)?Users)/+)"
    r"|[/\\]{2,}(?:wsl\.localhost|wsl\$)[/\\]+[^/\\\s]+[/\\]+home[/\\]+)(?=\w)"
)
PROFILE = f"{WINDOWS_PROFILE}|{UNIX_PROFILE}"


def _marks() -> str:
    """Every combining mark, as the ranges of a character class: Python's word class leaves them out, so a name such
    as `you` followed by U+0308 would otherwise end before its mark."""
    ranges: list[str] = []
    first = None
    for point in range(sys.maxunicode + 2):
        mark = point <= sys.maxunicode and unicodedata.category(chr(point)).startswith("M")
        if mark and first is None:
            first = point
        elif not mark and first is not None:
            ranges.append(f"\\U{first:08x}-\\U{point - 1:08x}")
            first = None
    return "".join(ranges)


# An account name is word characters, combining marks, `.`, `@`, and `-`, any letter's included, so a name that
# starts with a placeholder, or holds a letter beyond ASCII, is read whole.
NAME_CHARACTER = rf"[\w{_marks()}.@-]"
# The account names documentation and fixtures write in a profile path, each read whole and in any case, and Windows'
# own `Public`, which is no account.
# Stated limit: a real account named exactly one of these is not reported here; the private-name scan in
# docs/releasing.md, which matches the real names, reads it.
# Stated limit: an account name is read up to a character none of the above, so a Windows profile folder that holds a
# space after a placeholder, as `C:\Users\You Li`, reads as the placeholder and is not reported; neither is a path
# whose separators are escaped as `\/`, as JSON may write `\/home\/<name>`. No repository code writes either.
PLACEHOLDERS = rf"(?:you|YourName|someone)(?!{NAME_CHARACTER})"
# Defense in depth only: the private-name scan in docs/releasing.md runs before every release. Each profile path that
# names an account but a placeholder's, each synced drive folder (Windows' business folder, and macOS's OneDrive and
# Google Drive folders under ~/Library/CloudStorage), and each internal GitHub organization; the drive-sync folder name
# is split so this file does not match itself.
PRIVATE_REFERENCE = re.compile(
    "|".join(
        (
            rf"(?:{WINDOWS_PROFILE}(?=\w)(?!Public(?!{NAME_CHARACTER}))|{UNIX_PROFILE})(?!{PLACEHOLDERS})",
            "One" + r"Drive - [^/\\\r\n]+",
            r"Library[/\\]+CloudStorage[/\\]+(?:" + "One" + r"Drive|GoogleDrive)-[^/\\\r\n]+",
            r"github\.com[/\\](?-i:[A-Za-z0-9_.-]+)-internal(?:[/\\]|$)",
        )
    ),
    re.IGNORECASE,
)
NO_FILES_SCANNED = nothing_read("file", "hygiene scan")


def private_references(root: Path, paths: list[Path]) -> list[str]:
    """Report each path, each symbolic link's target, and each line of a file naming a real user profile, a synced
    drive folder, or an internal GitHub organization, or that no path was given, since a scan that read nothing found
    nothing.

    Each path is matched as relative to `root`. A link, a junction or other reparse point among them, has its target
    matched and is never read through; a regular file has its lines matched; anything else, such as a folder, has only
    its path, and so does a path where nothing is, as for a tracked file missing from the working tree, whose contents
    are then left to the private-name scan, which reads the commit. Any other error reading a path is raised, so the
    policy fails rather than passes.
    """
    if not paths:
        return [NO_FILES_SCANNED]
    found: list[str] = []
    for path in sorted(paths, key=path_order):
        relative = path.relative_to(root).as_posix()
        if PRIVATE_REFERENCE.search(relative):
            found.append(f"{flat_text(relative)}: path")
        try:
            metadata = path.lstat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        if is_link_or_junction(path, metadata):
            try:
                target = link_text(path)
            except UnreadableLink as error:
                found.append(f"{flat_text(relative)}: a link whose target cannot be read: {flat_text(str(error))}")
                continue
            if PRIVATE_REFERENCE.search(target):
                found.append(f"{flat_text(relative)}: link to {flat_text(target)}")
        elif stat.S_ISREG(metadata.st_mode):
            lines = text_lines(path.read_text(encoding="utf-8", errors="replace"))
            for number, line in enumerate(lines, start=1):
                if PRIVATE_REFERENCE.search(line):
                    found.append(f"{relative}:{number}: {line.strip()}")
    return found


# A row of docs/design.md, or a decision, ruling, or comment it cites, is named by its subject, never by a date: git's
# history records when each was made, and the page states no date (docs/design.md's row on counts and dates). Each
# form names a date beside the record it dates, as "the <date> row", "the decision of <date>", or "its ruling on
# <date>"; a date beside anything else, such as a measurement, an entry of a test's data, or a timestamp, is none.
# The upgrade notes own a date as the record, and fixtures are no document.
DATE = r"20\d\d-[01]\d-[0-3]\d"
DATED_RECORD = re.compile(
    rf"\b(?:the|a|its) {DATE} (?:row|rows|decision|decisions|refinement|ruling|entry)\b"
    rf"|\b(?:row|rows|decision|decisions|refinement|ruling|rulings|entry|comment|comments|positions|amendment|scope)"
    rf" (?:of|on) {DATE}\b",
    re.IGNORECASE,
)
DATED_RECORD_SUFFIXES = frozenset({".py", ".md", ".yml", ".yaml"})
DATED_RECORD_EXEMPT = ("docs/upgrade-notes.md", "tests/fixtures/")


def dated_row_references(root: Path, paths: list[Path]) -> list[str]:
    """Report each line of a Python, Markdown, or YAML file among `paths` that names a row or decision by its date, as
    `<path>:<line>: <line>`, or that no path was given, since a scan that read nothing found nothing.

    Each path is matched as relative to `root`; `docs/upgrade-notes.md` and everything under `tests/fixtures/` are
    left out, and so is a path where nothing is, as for a tracked file missing from the working tree.
    """
    if not paths:
        return [NO_FILES_SCANNED]
    found: list[str] = []
    for path in sorted(paths, key=path_order):
        relative = path.relative_to(root).as_posix()
        if path.suffix not in DATED_RECORD_SUFFIXES or relative.startswith(DATED_RECORD_EXEMPT):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            continue
        for number, line in enumerate(text_lines(text), start=1):
            if DATED_RECORD.search(line):
                found.append(f"{relative}:{number}: {line.strip()}")
    return found


# docs/design.md names no release of this repository either: a decision is told by what changed, and the release a
# change shipped in is the upgrade notes' record. A release is a version in the series the upgrade notes' `## v<x.y.z>`
# headings record, its major no greater than the newest one's, so an unreleased `v0.17.0` and the first release, which
# has no notes, are both read as releases, while a later major series, such as marked's `v15.0.0` that the
# audit-ai-config rows cite, is another project's. A bare `1.0.0` or `2.1.332` is no release this page names.
RELEASE_VERSION = re.compile(r"\bv([0-9]+)\.[0-9]+(?:\.[0-9]+)?\b")
RELEASE_HEADING = re.compile(r"v([0-9]+)\.[0-9]+\.[0-9]+")


def release_versions(root: Path) -> list[str]:
    """Report each line of `docs/design.md` under `root` that names a release of this repository, as
    `<path>:<line>: <line>`, or why the scan could not tell a release, when the upgrade notes record none or either
    document is missing."""
    notes = root / "docs" / "upgrade-notes.md"
    design = root / "docs" / "design.md"
    for document in (notes, design):
        if not is_present(document):
            return [f"{document.relative_to(root).as_posix()} is missing, so the version scan read nothing"]
    note_lines = text_lines(notes.read_text(encoding="utf-8", errors="replace"))
    refused = ValueError("docs/upgrade-notes.md: a release heading's major is no whole number")
    majors = [
        whole_number.read(match.group(1), refused)
        for _, heading, _ in top_level_sections(note_lines, 2)
        if (match := RELEASE_HEADING.fullmatch(heading.group("text")))
    ]
    if not majors:
        return ["docs/upgrade-notes.md records no release, so no version in docs/design.md can be told from a release"]
    newest = max(majors)
    found: list[str] = []
    for number, line in enumerate(text_lines(design.read_text(encoding="utf-8", errors="replace")), start=1):
        if any(whole_number.parse(match.group(1)) in range(newest + 1) for match in RELEASE_VERSION.finditer(line)):
            found.append(f"docs/design.md:{number}: {line.strip()}")
    return found


# Tracked settings reach every developer's sessions, so they may name their schema and turn off Claude Code's commit
# trailers, pull request footer, and session links, but never decide what a developer allows or add a hook.
TRACKED_SETTINGS = frozenset({"$schema", "attribution"})
SETTINGS_SCHEMA = "https://json.schemastore.org/claude-code-settings.json"
NO_ATTRIBUTION = {"commit": "", "pr": "", "sessionUrl": False}


def tracked_settings_problems(settings: dict[str, object]) -> list[str]:
    """Report a tracked settings key other than $schema and attribution, a $schema that is not Claude Code's,
    and an attribution that does not turn off commit trailers, the pull request footer, and session links."""
    problems = [f"tracked settings may not set {key}" for key in sorted(set(settings) - TRACKED_SETTINGS)]
    if "$schema" in settings and settings["$schema"] != SETTINGS_SCHEMA:
        problems.append(f"$schema is {settings['$schema']!r}, not {SETTINGS_SCHEMA}")
    if settings.get("attribution") != NO_ATTRIBUTION:
        problems.append(f"attribution is {settings.get('attribution')!r}, not {NO_ATTRIBUTION!r}")
    return problems


class RepositoryHygienePolicies(unittest.TestCase):
    def test_tracked_claude_settings_hold_schema_and_no_attribution_only(self) -> None:
        # Permissions and every other setting stay in each developer's user or local settings.
        settings = json_reader.loads((REPOSITORY_ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual([], tracked_settings_problems(settings))
        self.assertEqual([], [path for path in repository_files(REPOSITORY_ROOT) if path.name == "settings.local.json"])

    def test_repository_has_no_private_machine_or_organization_references(self) -> None:
        self.assertEqual([], private_references(REPOSITORY_ROOT, repository_paths(REPOSITORY_ROOT)))

    def test_no_document_or_code_names_a_row_or_decision_by_its_date(self) -> None:
        self.assertEqual([], dated_row_references(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_the_design_document_names_no_release_of_this_repository(self) -> None:
        self.assertEqual([], release_versions(REPOSITORY_ROOT))
