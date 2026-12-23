"""Repository hygiene: no private machine or organization names, no row or decision named by its date, and tracked
Claude Code settings that hold only the schema and attribution."""

from __future__ import annotations

import os
import re
import stat
import sys
import unicodedata
import unittest
from pathlib import Path

import json_reader
from flat_text import flat_text
from link_probe import is_link_or_junction
from text_lines import text_lines
from validation_support import REPOSITORY_ROOT, repository_files, repository_paths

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
WINDOWS_PROFILE = r"(?:[A-Za-z]:|[/\\]{2,}[^/\\\s]+[/\\]+[A-Za-z]\$)[/\\]+(?:Users|Documents and Settings)\b[/\\]*+"
UNIX_PROFILE = (
    r"(?:(?<![\w.<>])/(?:[A-Za-z]|cygdrive/+[A-Za-z]|mnt/+[A-Za-z])/+Users/+"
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
            r"github\.com[/\\][A-Za-z0-9_.-]+-internal(?:[/\\]|$)",
        )
    ),
    re.IGNORECASE,
)
NO_FILES_SCANNED = "no file was scanned, so the scan could not measure anything"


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
    for path in sorted(paths):
        relative = path.relative_to(root).as_posix()
        if PRIVATE_REFERENCE.search(relative):
            found.append(f"{flat_text(relative)}: path")
        try:
            metadata = path.lstat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        if is_link_or_junction(path, metadata):
            target = os.readlink(path)  # noqa: PTH115 - Path.readlink collapses repeated separators in the target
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
    for path in sorted(paths):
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
