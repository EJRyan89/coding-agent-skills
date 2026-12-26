"""What repo-cleanup may delete with a worktree and which branches it never deletes: the shipped lists in
`references/cleanup-policy.json`, and the additions the user configured.

The file is one JSON object, read strictly and never executed:

    {"schema_version": 1,
     "protected_prefixes": ["<prefix>", ...],
     "regenerable": [{"directory": "<directory>", "projects": ["<project file pattern>", ...]}, ...],
     "regenerable_files": ["<file name>", ...]}

A regenerable directory is one a tool rebuilds from what the worktree holds, named by its path from the folder that
holds it, with the files one of which must sit beside it for it to count: the project the build or the package
manager rebuilds it from, or none. An ignored path inside one carries no work of the user's, so a worktree holding
only such paths is removed with them; any other ignored path, such as a `.env` or a `bin` with no project beside it,
preserves the worktree. A regenerable file is a single file a tool writes and rewrites, such as a coverage data file,
named by its file name, never a path: a shipped one by its exact name, and an added one by its exact name or by a file
name pattern in which `*` matches any run of characters and `?` any one, with a literal part besides them and `.`. An
ignored path counts as one only when its last component is a shipped name exactly or matches an added name or pattern
in its letter case, it is a plain file, no link or junction, reached from the worktree through plain directories, and
Git tracks no file at it. A protected prefix is one a branch name, or a folder of a worktree's path, starts with, in
any letter case: such a branch is never deleted and such a worktree never removed.

The user adds to the three lists through the deployer's configured variables, which the skill passes to `sweep`: the
regenerable directories as entries separated by spaces, each a directory or a directory, an equals sign, and its
project files separated by commas (`.venv .tox=tox.ini,setup.cfg`), the regenerable files as file names or file
name patterns separated by spaces (`coverage.xml .DS_Store *.csproj.user`), and the protected additions as prefixes
separated by spaces. An addition never removes or changes a shipped entry. An added regenerable directory or file
that could hold work is refused, with its reason, and not used, so every worktree holding paths only it would have
covered is kept; `refusal` and `file_refusal` name what they refuse. The shipped entries are held to the same rules,
and a shipped file name to no pattern, so a file that breaks one stops the skill.
"""

from __future__ import annotations

import fnmatch
import functools
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import file_presence
import json_reader
from diff_paths import DRIVE
from typed_fields import FieldError, FieldReader

POLICY_FILE = Path(__file__).resolve().parents[1] / "references" / "cleanup-policy.json"
SCHEMA_VERSION = 1
# What a directory name, or a shipped file name, may not hold: it is matched by its name as written, never as a pattern.
WILDCARDS = re.compile(r"[*?\[\]]")
# What an added file name pattern may not hold: fnmatch reads a bracket as a set of characters, and a pattern takes
# only * and ?.
BRACKETS = re.compile(r"[\[\]]")
# What a file name pattern's literal part leaves out: a pattern of wildcards and dots alone, such as * or *.*, would
# make every ignored file, or every one with an extension, regenerable.
NOT_LITERAL = "*?."
BACKSLASH = chr(92)
# What a file name may not hold besides a wildcard: a folder separator, which would make it a path, and a colon, which
# names a drive or, on Windows, a file's alternate stream.
FILE_NAME_SEPARATORS = "/\\:"


class PolicyError(ValueError):
    """A shipped policy file that cannot be read or is not in the shape the module docstring gives."""


class PolicyFieldError(FieldError, PolicyError):
    """A field of the shipped policy file that is not of the kind the shape gives."""


READ = FieldReader(PolicyFieldError)


@dataclass(frozen=True)
class Regenerable:
    """A regenerable directory, by its path's folders, with the project file patterns one of which must sit beside
    it, or none; `added` when the user's configuration, not the shipped file, names it."""

    directory: tuple[str, ...]
    projects: tuple[str, ...]
    added: bool = False

    def written(self) -> str:
        """The entry as the configuration writes it."""
        name = "/".join(self.directory)
        return f"{name}={','.join(self.projects)}" if self.projects else name


@dataclass(frozen=True)
class RegenerableFile:
    """A regenerable file, by its file name: exact when shipped, or, when `added` because the user's configuration
    names it, a file name pattern in which `*` matches any run of characters and `?` any one."""

    name: str
    added: bool = False

    def matches(self, file_name: str) -> bool:
        """Whether `file_name`, one file name and never a path, is the file this entry names, in its letter case.

        A shipped name matches only itself. An added one is matched by fnmatchcase, never fnmatch, which folds case
        on Windows, so a pattern matches as an exact name does; a name holding a folder separator is no file name and
        matches nothing, though `*` would match across one.
        """
        if not file_name or any(character in file_name for character in FILE_NAME_SEPARATORS):
            return False
        return fnmatch.fnmatchcase(file_name, self.name) if self.added else file_name == self.name


@dataclass(frozen=True)
class Refused:
    """A configured entry that is not used, as written, and why."""

    entry: str
    reason: str


@dataclass(frozen=True)
class Policy:
    """The lists a sweep uses: the shipped ones with the accepted additions, and each refused addition.

    `given` holds the configured values as they were given, regenerable directories, protected prefixes, then
    regenerable files, so a plan records them and every later command rebuilds the same policy from them.
    """

    regenerable: tuple[Regenerable, ...]
    regenerable_files: tuple[RegenerableFile, ...]
    protected: tuple[str, ...]
    added_protected: tuple[str, ...]
    refused: tuple[Refused, ...]
    refused_files: tuple[Refused, ...]
    given: tuple[str, str, str]

    def added_regenerable(self) -> list[str]:
        """The accepted regenerable directory additions, as written."""
        return [entry.written() for entry in self.regenerable if entry.added]

    def added_regenerable_files(self) -> list[str]:
        """The accepted regenerable file additions, as written."""
        return [entry.name for entry in self.regenerable_files if entry.added]

    def protecting(self, name: str) -> str | None:
        """The protected prefix `name` starts with, in any letter case, or None.

        Matched in any letter case: Windows treats Release and release as one directory, and refs stored as files
        there cannot hold both, so protection errs toward keeping.
        """
        folded = name.casefold()
        return next((prefix for prefix in self.protected if folded.startswith(prefix.casefold())), None)


def refusal(directory: str, projects: list[str], shipped_names: set[tuple[str, ...]]) -> str:
    """Why a regenerable entry could hold work, or an empty string when it may be used.

    A directory must be a relative path inside the worktree with no empty, `.`, or `..` folder and no wildcard; an
    addition may not name a shipped directory, which would change the projects it needs. Each project is a file name
    pattern for a file beside the directory, never a path.
    """
    name = directory.replace(BACKSLASH, "/")
    folders = name.split("/")
    if not name:
        return "names no directory"
    if name.startswith("/") or DRIVE.match(name):
        return "is an absolute path; name a directory inside the worktree"
    if ".." in folders:
        return "is a parent-relative path, which reaches outside the worktree"
    if all(folder in ("", ".") for folder in folders):
        return "names the whole worktree"
    if any(folder in ("", ".") for folder in folders):
        return "holds an empty or '.' folder; write the path from the folder that holds the directory"
    if WILDCARDS.search(name):
        return "holds a wildcard; a directory is matched by its name as written"
    if tuple(folders) in shipped_names:
        return "is a shipped entry; an addition cannot change the project files it needs"
    for project in projects:
        if not project:
            return "names an empty project file"
        if project in (".", "..") or "**" in project or any(character in project for character in "/\\:="):
            return f"names project file {project}, which is not a file name beside the directory"
    return ""


def file_refusal(name: str, shipped_names: set[str], *, added: bool = False) -> str:
    """Why a regenerable file entry could hold work, or an empty string when it may be used.

    A file is named by its file name: not empty, `.`, or `..`, and holding no folder separator or drive or stream
    colon. A shipped one holds no wildcard. An `added` one may be a pattern of `*` and `?`, never a bracket, with a
    literal part besides them and `.`; an addition may not name a shipped file.
    """
    if not name:
        return "names no file"
    if name.startswith(("/", BACKSLASH)) or DRIVE.match(name):
        return "is an absolute path; name a file by its file name alone"
    if ".." in name.replace(BACKSLASH, "/").split("/"):
        return "is a parent-relative path, which reaches outside the worktree"
    if name == ".":
        return "names the whole worktree"
    if any(character in name for character in FILE_NAME_SEPARATORS):
        return "is not a file name; a file is matched by its file name alone, never a path"
    if not added and WILDCARDS.search(name):
        return "holds a wildcard; a file is matched by its name as written"
    if BRACKETS.search(name):
        return "holds a bracket; a file name pattern takes only * for any run of characters and ? for any one"
    if not set(name) - set(NOT_LITERAL):
        return (
            "is a pattern with no literal part, which would match every file; name a part of the file name besides "
            "* ? and ."
        )
    if name in shipped_names:
        return "is a shipped entry"
    return ""


def shipped(path: Path | None = None) -> tuple[tuple[Regenerable, ...], tuple[str, ...]]:
    """The shipped regenerable directories and protected prefixes, read from `path`, POLICY_FILE when None;
    PolicyError when the file cannot be read, is not in the documented shape, or holds an entry that could hold
    work."""
    regenerable, _, prefixes = _read(path or POLICY_FILE)
    return regenerable, prefixes


def shipped_files(path: Path | None = None) -> tuple[RegenerableFile, ...]:
    """The shipped regenerable files, read from `path`, POLICY_FILE when None, as `shipped` reads it."""
    return _read(path or POLICY_FILE)[1]


@functools.cache
def _read(path: Path) -> tuple[tuple[Regenerable, ...], tuple[RegenerableFile, ...], tuple[str, ...]]:
    try:
        document = json_reader.loads(file_presence.read_regular_text(path))
    except (OSError, ValueError) as exc:
        raise PolicyError(f"cannot read the cleanup policy {path.as_posix()}: {exc}") from exc
    fields = READ.json_object(
        document, "$", required={"schema_version", "protected_prefixes", "regenerable", "regenerable_files"}
    )
    READ.one_of(fields["schema_version"], "$.schema_version", (SCHEMA_VERSION,))
    prefixes = READ.array(fields["protected_prefixes"], "$.protected_prefixes", _prefix, nonempty=True)
    entries = READ.array(fields["regenerable"], "$.regenerable", _entry, nonempty=True)
    for index, (directory, projects) in enumerate(entries):
        reason = refusal(directory, projects, set())
        if reason:
            raise PolicyError(f"{path.as_posix()}: $.regenerable[{index}] {directory} {reason}")
    names = [tuple(directory.replace(BACKSLASH, "/").split("/")) for directory, _ in entries]
    if len(set(names)) != len(names):
        raise PolicyError(f"{path.as_posix()}: $.regenerable names a directory more than once")
    files = READ.array(fields["regenerable_files"], "$.regenerable_files", _prefix)
    for index, name in enumerate(files):
        reason = file_refusal(name, set())
        if reason:
            raise PolicyError(f"{path.as_posix()}: $.regenerable_files[{index}] {name} {reason}")
    if len(set(files)) != len(files):
        raise PolicyError(f"{path.as_posix()}: $.regenerable_files names a file more than once")
    return (
        tuple(Regenerable(name, tuple(projects)) for name, (_, projects) in zip(names, entries, strict=True)),
        tuple(RegenerableFile(name) for name in files),
        tuple(dict.fromkeys(prefixes)),
    )


def _prefix(value: Any, path: str) -> str:
    return READ.string(value, path, single_line=True, trimmed=True)


def _entry(value: Any, path: str) -> tuple[str, list[str]]:
    fields = READ.json_object(value, path, required={"directory", "projects"})
    directory = READ.string(fields["directory"], f"{path}.directory", single_line=True, trimmed=True)
    projects = READ.array(fields["projects"], f"{path}.projects", _prefix)
    return directory, projects


def configured(
    regenerable: str = "", protected: str = "", path: Path | None = None, *, regenerable_files: str = ""
) -> Policy:
    """The shipped lists from `path`, POLICY_FILE when None, with the configured additions: `regenerable` directory
    entries, `protected` prefixes, and `regenerable_files` file names or patterns, each separated by whitespace. A
    refused directory entry is named in `refused`, a refused file in `refused_files`, and either is left out."""
    defaults, prefixes = shipped(path)
    default_files = shipped_files(path)
    shipped_names = {entry.directory for entry in defaults}
    added: list[Regenerable] = []
    refused: list[Refused] = []
    for written in dict.fromkeys(regenerable.split()):
        directory, equals, listed = written.partition("=")
        projects = listed.split(",") if equals else []
        reason = refusal(directory, projects, shipped_names)
        if reason:
            refused.append(Refused(written, reason))
            continue
        entry = Regenerable(tuple(directory.replace(BACKSLASH, "/").split("/")), tuple(projects), added=True)
        if entry not in added:
            added.append(entry)
    shipped_file_names = {entry.name for entry in default_files}
    added_files: list[RegenerableFile] = []
    refused_files: list[Refused] = []
    for name in dict.fromkeys(regenerable_files.split()):
        reason = file_refusal(name, shipped_file_names, added=True)
        if reason:
            refused_files.append(Refused(name, reason))
        else:
            added_files.append(RegenerableFile(name, added=True))
    known = {prefix.casefold() for prefix in prefixes}
    added_prefixes = [prefix for prefix in dict.fromkeys(protected.split()) if prefix.casefold() not in known]
    return Policy(
        regenerable=(*defaults, *added),
        regenerable_files=(*default_files, *added_files),
        protected=(*prefixes, *added_prefixes),
        added_protected=tuple(added_prefixes),
        refused=tuple(refused),
        refused_files=tuple(refused_files),
        given=(regenerable, protected, regenerable_files),
    )
