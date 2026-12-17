"""The one reader of a .NET solution's project list, shared by the skills that work on a solution.

A `.sln` lists its projects on `Project("{type}") = "name", "path", "{id}"` lines, and a `.slnx` as the `Path` of
each `Project` element; both write the path with Windows separators, relative to the solution. The readers here take
either, read the file whatever its encoding (Visual Studio writes a `.sln` as UTF-8 with a byte order mark or as
UTF-16), and give the project paths as written, or normalized and absolute, so each skill lists a solution the same
way. A `.slnx` goes through ejryan89-skill-core's `xml_reader`, which refuses a DOCTYPE or an entity before parsing.

The files are a repository's the user did not write, so every read here, and each skill's own read of such a file,
opens only a regular file and refuses one holding more than `READ_LIMIT_BYTES` (`read_bounded`), raising `FileRefused`,
an `OSError` naming the file and the reason. A path such a file names, a solution's entry or a project's reference, is
made absolute without reaching the file system (`project_path`), and a skill asks `refusal` before anything opens or
looks it up: one outside the tree the skill examines, or in a network-share or device form, is never touched.
"""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path

from device_names import is_reserved_device_name
from folder_walk import SKIPPED_FOLDERS, outside_link_refusal
from ordinal_case import has_suffix
from path_containment import within
from path_keys import path_key
from text_lines import text_lines
from xml_reader import read_xml

SOLUTION_PROJECT = re.compile(r'^\s*Project\("[^"]*"\)\s*=\s*"[^"]*"\s*,\s*"([^"]+)"')
SOLUTION_SUFFIXES = (".sln", ".slnx")
# The folders a .NET skill's search of a repository skips: the folder walk's own, and the `packages` folder a
# packages.config restore fills beside the solution with each package's files, sample solutions and projects included.
# Only the .NET skills skip it, since a JavaScript workspace keeps its own packages, instruction files and all, there.
SEARCH_SKIPPED_FOLDERS = SKIPPED_FOLDERS | {"packages"}
# The forms of a path that name a device rather than a file, as a path written with `/` for `\` starts.
DEVICE_PREFIXES = ("//?/", "//./")
# The most bytes a reader reads of one file; a larger file is refused unread, so no file can exhaust the memory a run
# has. A large solution's restore writes the largest file the readers take, its project.assets.json, which stays well
# below it.
READ_LIMIT_BYTES = 64 * 1024 * 1024


class FileRefused(OSError):
    """A file `read_bounded` did not read: `path` and `reason`, which the message joins as `<path> cannot be read:
    <reason>`. It is an `OSError`, so a caller that reports a file it cannot read reports this one the same way.
    `error` is the system's error that refused the read, or None for a refusal of the reader's own, so a caller that
    reads a file another process replaces can tell a name hidden for a moment from any other refusal."""

    def __init__(self, path: Path, reason: str, error: OSError | None = None) -> None:
        super().__init__(f"{path} cannot be read: {reason}")
        self.path = path
        self.reason = reason
        self.error = error


def read_bounded(path: Path) -> bytes:
    """The bytes of the regular file at `path`, or `FileRefused` when it cannot be read, is not a regular file, such
    as a device, a pipe, or a folder, which this never opens, or holds more than `READ_LIMIT_BYTES`."""
    too_large = f"the file is larger than the reader's bound of {READ_LIMIT_BYTES} bytes, so it is not read"
    try:
        status = path.stat()
        if not stat.S_ISREG(status.st_mode):
            raise FileRefused(path, "not a regular file, so the reader does not open it")
        if status.st_size > READ_LIMIT_BYTES:
            raise FileRefused(path, too_large)
        with path.open("rb") as stream:
            data = stream.read(READ_LIMIT_BYTES + 1)
    except FileRefused:
        raise
    except OSError as error:
        raise FileRefused(path, error.strerror or str(error), error) from None
    if len(data) > READ_LIMIT_BYTES:
        raise FileRefused(path, too_large)
    return data


def read_text(path: Path) -> str:
    """Read an MSBuild or solution file whatever its encoding, within `read_bounded`'s bound; only ASCII syntax
    matters to the readers."""
    return decode_text(read_bounded(path))


def decode_text(data: bytes) -> str:
    """The text of an MSBuild or solution file's bytes, UTF-16 by its byte order mark, else UTF-8, so a caller that
    reads the bytes itself, such as within a bound, decodes them as `read_text` does."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    return data.decode("utf-8-sig", errors="replace")


def same_path(path: Path) -> str:
    """`path` as the file system compares it, `path_keys`' lexical key: absolute, normalized, and each name
    case-folded where its directory's file system ignores case."""
    return path_key(path)


def lexical_absolute(path: str | Path) -> Path:
    """`path` made absolute against the working directory and normalized without reaching the file system."""
    return Path(os.path.abspath(path))  # noqa: PTH100 - Path.resolve reaches the file system, which this must not


def project_path(project_dir: Path, include: str) -> Path:
    """A path a file names, with Windows separators, joined to its directory and made absolute without reaching the
    file system: nothing is opened, followed, or looked up to resolve it, so a path that names another host contacts
    none before `refusal` judges it."""
    return lexical_absolute(project_dir / include.replace("\\", "/"))


def refusal(path: Path, tree: Path, *, devices: bool = True) -> str | None:
    """Why a skill does not read `path`, a path a file names, made absolute by `project_path`, or None when it lies
    inside `tree`, the tree the skill examines. The test is lexical, so it decides before anything touches the path:
    a device or network form, a segment below the tree that `device_names` finds Windows opens as a device, on every
    platform, or any other path outside the tree, is refused unopened. A caller judging a name a listing gave rather
    than one a file names passes `devices=False`, so a file the tree holds under a name Windows reserves, such as
    `Con.cs` on Linux, is not refused for its name."""
    if within(path, tree):
        below = path.parts[len(lexical_absolute(tree).parts) :]
        if devices and any(is_reserved_device_name(part) for part in below):
            return "the path names a reserved device as a segment, which the reader does not open"
        return None
    written = str(path).replace("\\", "/")
    if written.startswith(DEVICE_PREFIXES):
        return "the path names a device, which the reader does not open"
    if written.startswith("//"):
        return "the path names a network share, which the reader does not open, so no host is contacted"
    return f"the path is outside the examined tree {tree.as_posix()}, which the reader does not leave"


def is_solution(path: Path) -> bool:
    return has_suffix(path.name, SOLUTION_SUFFIXES)


def read_listed_projects(solution: Path) -> list[str]:
    """The project paths a solution lists, as written: `Project(...) = "name", "path"` lines in a .sln, and the Path
    of each Project element in a .slnx. A .slnx that is not well-formed XML, or declares a DOCTYPE or an entity,
    raises `XmlRefused`, so a caller can tell an unreadable solution from one that lists no project, and a file
    `read_bounded` refuses raises `FileRefused`."""
    return listed_projects(read_text(solution), solution)


def listed_projects(text: str, solution: Path) -> list[str]:
    """The project paths the text of `solution` lists, as written, read as `read_listed_projects` reads the file, for
    a caller that read the text itself. A .sln's lines break at CR, LF, and CRLF alone, as .NET's TextReader.ReadLine
    breaks them, so a project name holding a line separator never starts a line of its own."""
    if has_suffix(solution.name, ".slnx"):
        document = read_xml(text)
        return [path for element in document.iter("Project") if (path := element.get("Path"))]
    return [match.group(1) for line in text_lines(text) if (match := SOLUTION_PROJECT.match(line))]


def entry_key(path: Path, tree: Path) -> str:
    """What a collection compares a path by: `same_path` for one inside `tree` that no link on its way, its own name
    included, leads out of (`folder_walk.outside_link_refusal`), and its text, made absolute without reaching the file
    system, for any other, since `same_path`'s case probe lists each folder on the path, so comparing a path outside
    the tree would list the folders outside it. A segment Windows reserves as a device is keyed as any other name: the
    key only compares, and a caller that reads the path judges its name by `refusal` first."""
    absolute = lexical_absolute(path)
    if refusal(absolute, tree, devices=False) is None and outside_link_refusal(absolute, tree) is None:
        return same_path(absolute)
    return str(absolute)


def solution_projects(solution: Path, tree: Path) -> set[str]:
    """The `entry_key` in `tree` of each project a solution lists, as `project_keys` keys them; a .slnx that cannot be
    read raises `XmlRefused`, and a file `read_bounded` refuses `FileRefused`, as `read_listed_projects` does, so it
    is never taken for a solution that lists no project."""
    return project_keys(read_text(solution), solution, tree)


def project_keys(text: str, solution: Path, tree: Path) -> set[str]:
    """The `entry_key` in `tree` of each project the text of `solution` lists, for a caller that read the text itself,
    so an entry outside the tree, or that a link leads out of it, is compared by its text and no folder outside the
    tree is listed to compare it."""
    return {entry_key(project_path(solution.parent, entry), tree) for entry in listed_projects(text, solution)}
