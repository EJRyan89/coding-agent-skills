"""Record which CLAUDE.md imports a Claude Code executable loads, by running it on each recorded document.

Usage:
  python tools/claude_import_records.py --claude FILE [--write] [--workers N]

It reads every document tests/fixtures/claude-imports/claude-code-loads.json and port-acceptance.json hold. Each is the
CLAUDE.md of a throwaway project holding a file at every path the document could name, where `claude -p /context` runs
and lists the memory files it loaded, which it does itself, signed out and with no model. Without --write it compares
what loads with what the files record; with it, it writes both files again, with the executable's version. A document
in which one path is another's folder is run again until each path has been a file.

Each run is signed out as tools/runtime_command_lines.py's runs are, and inside a macOS sandbox that refuses every
network connection, every write outside the run's own folder, and every read of the user's own Claude Code
configuration and keychains. Before the first run it shows each of those refused, on this machine, and that a plain
import loads; no document is read otherwise. It runs on macOS alone, whose sandbox it needs.

A record holds only what a run can show: a path naming no file, a folder, or a file outside the project loads nothing
there, so a document naming a path outside the project is refused.

It prints one fact per line:

  DENIED "<what>"                              the sandbox refused it
  VERSION <version>                            what the executable's --version prints
  DIFFERS <file> <index> <recorded> <loaded>   a document whose recorded paths are not those that load, each a JSON
                                               array, by its place in the file, from 0
  READ <file> <documents> <differing>          every document of the file was read
  WROTE <file>                                 --write wrote the file again, printed as soon as it has

Exit status:
  0  every document loads what its file records, or --write wrote both files
  1  a DIFFERS line without --write, or a last line FAILED <reason>, as when a file's documents changed while Claude
     Code ran, with no file written but one a WROTE line names; run it again, since the two files are recorded from one
     version
  2  a usage error

It starts Claude Code, so it is a manual step, never part of validation; "Before tagging" in docs/releasing.md says
when it runs.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import errno
import os
import posixpath
import re
import secrets
import socket
import tempfile
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import atomic_file
import file_presence
import json_reader
import json_writer
import path_containment
import private_folder
import versions
import whole_number
from flat_text import flat_text
from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("audit-ai-config")))

from audit_ai_config import CLOSED_COMMENT

from deployer import platform_support
from tools import claude_stream, runtime_canary
from tools.runtime_canary import Completed, quote
from tools.runtime_command_lines import own_message, signed_out

# Each write the tracked-write policy of tests/validation/fsops_platform.py finds here that is no write of a tracked
# file, with why.
TRACKED_WRITES_ALLOWED = {
    "tempfile.TemporaryDirectory": "makes the throwaway folders the runs write in, under the temporary directory",
    "mkdir": "makes a run's folders in the folder tempfile.TemporaryDirectory made",
    "write_bytes": "writes a document as the CLAUDE.md of a run's throwaway project",
    "write_text": "writes a file at a path the document could name, in a run's throwaway project",
}

FOLDER = Path("tests") / "fixtures" / "claude-imports"
FILES = ("claude-code-loads.json", "port-acceptance.json")
TIMEOUT = 60.0
PREFIX = "claude-import-records-"
MAX_WORKERS = 8
SANDBOX = "/usr/bin/sandbox-exec"
# The system folders alone, so no GitHub CLI or other program of the user's is found; Claude Code needs none.
SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
# What a run may not do. ROOT is the run's own folder and HOME the user's, each given resolved; the services are those
# that answer for the keychain.
PROFILE = """(version 1)
(allow default)
(deny network*)
(deny file-write*)
(allow file-write* (subpath (param "ROOT")) (subpath "/dev"))
(deny file-read*
  (subpath (string-append (param "HOME") "/.claude"))
  (prefix (string-append (param "HOME") "/.claude.json"))
  (subpath (string-append (param "HOME") "/Library/Keychains"))
  (subpath "/Library/Keychains"))
(deny mach-lookup
  (global-name "com.apple.SecurityServer")
  (global-name "com.apple.securityd")
  (global-name "com.apple.securityd.xpc"))
"""
# Run inside the sandbox by a Python that reads no site or user file: tries each thing named on its command line and
# prints the errno it was refused with, or null when it was not refused. A file it could make is removed again.
DENIAL_PROBE = """
import json, os, socket, sys
def attempt(kind, target):
    if kind == "read":
        os.listdir(target) if os.path.isdir(target) else open(target, "rb").close()
    elif kind == "write":
        os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        os.unlink(target)
    else:
        host, port = target.rsplit(":", 1)
        socket.create_connection((host, int(port)), 2).close()
answers = []
for kind, target in json.loads(sys.argv[1]):
    try:
        attempt(kind, target)
        answers.append(None)
    except OSError as error:
        answers.append(error.errno)
print(json.dumps(answers))
"""
# A document whose one import surely loads, run before the rest, so a folder Claude Code reads no CLAUDE.md from, or a
# listing it no longer prints, fails rather than reading every document as loading nothing.
PLAIN = "See @plain.md here.\n"
# What an import's path may hold: anything but a JavaScript space no backslash is before, and NUL, which no name holds.
# Python's \s holds U+001C to U+001F and U+0085, which JavaScript's does not; U+FEFF, which only JavaScript's holds, is
# read on through, which only offers more paths.
RUN = re.compile(r"(?:\\[^\n\r\x00]|[^\s\\\x00]|[\x1c-\x1f\x85])*\\?")
ESCAPED = re.compile(r"\\([!-/:-@\[-`{-~ ])")
# The names Claude Code reads by itself, in any spelling a disk that ignores case opens.
OWN_NAMES = frozenset({"claude.md", "claude.local.md", ".claude"})
# The longest name of a file or folder, in bytes, a macOS disk holds.
NAME_BYTES = 255

# Starts a program with its arguments, working directory, environment, and time limit, as runtime_canary.run_process.
Starter = Callable[[list[str], Path, dict[str, str], float], Completed]


class RecordError(Exception):
    """Why no record can be made: a denial not shown, a run that showed nothing, or a document no run can show."""


@dataclass(frozen=True)
class Document:
    text: str
    loads: list[str]


def documents(root: Path, name: str) -> list[Document]:
    """The documents a record holds, in order, or RecordError."""
    label = (FOLDER / name).as_posix()
    try:
        record = json_reader.read_file(root / FOLDER / name)
    # ValueError covers json_reader's whole family: its refusals, nesting too deep included, and the decode errors
    except (OSError, ValueError) as error:
        raise RecordError(f"cannot read {label}: {error}") from error
    entries = record.get("documents") if isinstance(record, dict) else None
    if not isinstance(entries, list) or not entries:
        raise RecordError(f"{label} holds no document")
    found = []
    for index, entry in enumerate(entries):
        text = entry.get("text") if isinstance(entry, dict) else None
        loads = entry.get("loads") if isinstance(entry, dict) else None
        if not isinstance(text, str) or not isinstance(loads, list) or not all(isinstance(path, str) for path in loads):
            raise RecordError(f"{label}: document {index} holds a text and the paths it loads")
        found.append(Document(text, loads))
    return found


def runs(text: str) -> Iterator[str]:
    """Each run of text a path may fill at the start of `text`: as written, and then with the comments that open in it
    taken out one by one, as Claude Code takes out those the HTML block around an import closes."""
    while True:
        match = RUN.match(text)
        run = match.group() if match else ""
        yield run
        comment = CLOSED_COMMENT.search(text)
        if comment is None or comment.start() >= len(run):
            return
        text = text[: comment.start()] + text[comment.end() :]


def candidates(text: str) -> set[str]:
    """Every path in the project any reading of the document's imports could name: what follows each @ (`runs`), cut at
    each character, as written and with its escapes read. RecordError when one lies outside the project, which no run
    shows, or is a file Claude Code reads by itself."""
    found: set[str] = set()
    for run in (run for at in re.finditer("@", text) for run in runs(text[at.end() :])):
        for end in range(1, len(run) + 1):
            written = run[:end]
            for spelled in (written, written.replace("\\ ", " "), ESCAPED.sub(r"\1", written)):
                path = spelled.split("#", 1)[0]
                if path:
                    _add(found, path)
    return found


def _add(found: set[str], path: str) -> None:
    plain = posixpath.normpath(path)
    first = plain.split("/", 1)[0]
    if path.startswith(("/", "~/")) or first == "..":
        raise RecordError(f"it may name {quote(flat_text(path))}, outside the project, which a run cannot show")
    if first.casefold() in OWN_NAMES:
        raise RecordError(f"it may name {quote(flat_text(path))}, which Claude Code reads by itself")
    named_folder = plain == "." or path.endswith(("/", "/."))
    if not named_folder and all(len(os.fsencode(part)) <= NAME_BYTES for part in plain.split("/")):
        found.add(plain)


def layouts(paths: set[str]) -> list[list[str]]:
    """The files to make for `paths`, where one path may be another's folder and so cannot be a file beside it: as many
    layouts as leave each path a file in one of them."""
    left = sorted(paths, key=lambda path: (-len(path), path))
    made: list[list[str]] = []
    while left or not made:
        made.append(_layout([*left, *sorted(paths.difference(left), key=len)]))
        left = [path for path in left if path not in made[-1]]
    return made


def _layout(paths: list[str]) -> list[str]:
    files: set[str] = set()
    folders: set[str] = set()
    kept = []
    for path in paths:
        name = path.casefold()
        above = {name[: place.start()] for place in re.finditer("/", name)}
        if name not in folders and name not in files and not above & files:
            kept.append(path)
            files.add(name)
            folders |= above
    return sorted(kept)


def sandboxed(root: Path, arguments: list[str]) -> list[str]:
    home = os.path.realpath(platform_support.home_directory())
    return [SANDBOX, "-D", f"ROOT={root}", "-D", f"HOME={home}", "-p", PROFILE, *arguments]


def environment(root: Path, executable: str) -> dict[str, str]:
    """What a run's program starts with: signed out, and every folder it writes in inside `root`."""
    temporary = root / "tmp"
    temporary.mkdir()
    variables = signed_out(root / "home", executable, {**os.environ, "PATH": SYSTEM_PATH})
    return {**variables, "TMPDIR": str(temporary), "CLAUDE_CODE_TMPDIR": str(temporary)}


def show_denials(folder: Path, runner: Starter) -> list[str]:
    """What the sandbox refused on this machine, or RecordError naming what it did not. The connection tried is to a
    port this process listens on, so nothing but the sandbox refuses it."""
    root = folder / "denials"
    root.mkdir()
    home = platform_support.home_directory()
    unused = f".claude-import-records-{secrets.token_hex(8)}"
    with socket.create_server(("127.0.0.1", 0)) as listener:
        tried = {
            "reading ~/.claude": ("read", str(home / ".claude")),
            "reading ~/.claude.json": ("read", str(home / ".claude.json")),
            "reading ~/Library/Keychains": ("read", str(home / "Library" / "Keychains")),
            "writing in ~/.claude": ("write", str(home / ".claude" / unused)),
            "writing in ~": ("write", str(home / unused)),
            "a network connection": ("connect", f"127.0.0.1:{listener.getsockname()[1]}"),
        }
        probe = [sys.executable, "-I", "-S", "-c", DENIAL_PROBE, json_writer.dumps(list(tried.values()))]
        completed = runner(sandboxed(root, probe), root, environment(root, sys.executable), TIMEOUT)
    try:
        answers = json_reader.loads(completed.stdout) if completed.returncode == 0 and not completed.error else None
    except ValueError:
        answers = None
    if not isinstance(answers, list) or len(answers) != len(tried):
        raise RecordError(f"the sandbox could not be tried: {flat_text(own_message(completed))}")
    allowed = [what for what, answer in zip(tried, answers, strict=True) if answer != errno.EPERM]
    if allowed:
        raise RecordError(f"the sandbox did not refuse {', '.join(allowed)}")
    return list(tried)


def run_in(root: Path, executable: str, text: str, files: Sequence[str], runner: Starter) -> list[str]:
    """The paths a session whose CLAUDE.md is `text` loads beside it, in order, with each of `files` in its project."""
    project = root / "project"
    project.mkdir(parents=True)
    (project / "CLAUDE.md").write_bytes(text.encode("utf-8"))
    for name in files:
        (project / name).parent.mkdir(parents=True, exist_ok=True)
        (project / name).write_text("text\n", encoding="utf-8")
    command = sandboxed(root, claude_stream.context_command(executable))
    completed = runner(command, project, environment(root, executable), TIMEOUT)
    if completed.error or completed.timed_out or completed.returncode != 0:
        raise RecordError(f"Claude Code did not list what it loads: {flat_text(own_message(completed))}")
    return [path for path in listed(completed.stdout, project) if path != "CLAUDE.md"]


def listed(output: str, project: Path) -> list[str]:
    """The files of the project the session's /context names as memory, by their paths in it."""
    try:
        usages = [event["context_usage"] for event in claude_stream.events(output) if "context_usage" in event]
    except claude_stream.StreamError as error:
        raise RecordError(str(error)) from error
    files = usages[0].get("memory_files") if len(usages) == 1 and isinstance(usages[0], dict) else None
    if not isinstance(files, list):
        raise RecordError("Claude Code's /context names no memory_files")
    paths = [file.get("path") if isinstance(file, dict) else None for file in files]
    found = []
    for path in paths:
        if not isinstance(path, str) or not path_containment.within(path, project, strict=True):
            raise RecordError(f"a session loaded {quote(flat_text(str(path)))}, which is not in its project")
        found.append(posixpath.relpath(path, project))
    return found


def loads(executable: str, text: str, runner: Starter) -> list[str]:
    """The paths a document loads, in order, each once."""
    found: list[str] = []
    for files in layouts(candidates(text)):
        with tempfile.TemporaryDirectory(prefix=PREFIX, dir=private_folder.temporary_directory()) as root:
            found.extend(run_in(Path(root), executable, text, files, runner))
    return list(dict.fromkeys(found))


def read_version(folder: Path, executable: str, runner: Starter) -> str:
    root = folder / "version"
    root.mkdir()
    completed = runner(sandboxed(root, [executable, "--version"]), root, environment(root, executable), TIMEOUT)
    version = versions.find(completed.stdout, least=3) if completed.returncode == 0 and not completed.error else None
    if version is None:
        raise RecordError(f"cannot read the executable's version: {flat_text(own_message(completed))}")
    return versions.text(version)


def read_all(executable: str, name: str, recorded: Sequence[Document], runner: Starter, workers: int) -> list[Document]:
    """Each document with what it loads now, read on `workers` threads, or RecordError naming the first that fails."""

    def read(numbered: tuple[int, Document]) -> Document:
        index, document = numbered
        try:
            return Document(document.text, loads(executable, document.text, runner))
        except RecordError as error:
            raise RecordError(f"{name}: document {index}: {error}") from error

    with ThreadPoolExecutor(max_workers=workers) as pool:
        try:
            return list(pool.map(read, enumerate(recorded)))
        except RecordError:
            pool.shutdown(cancel_futures=True)
            raise


def record_text(version: str, read: Sequence[Document]) -> str:
    entries = [{"text": document.text, "loads": document.loads} for document in read]
    return json_writer.dumps({"claude_code": version, "documents": entries}, indent=2) + "\n"


def refuse_changed(root: Path, name: str, recorded: Sequence[Document]) -> None:
    """Raise RecordError when the record no longer holds the documents `recorded`, which Claude Code was run on."""
    if documents(root, name) != recorded:
        raise RecordError(
            f"the documents of {(FOLDER / name).as_posix()} changed after this read them, so the file is left as it "
            "is; run it again"
        )


def write(root: Path, texts: dict[str, str], recorded: dict[str, list[Document]]) -> Iterator[str]:
    """Write each record, yielding its name once it is written, or RecordError: raised before any is written where one
    is found that cannot be or no longer holds the documents `recorded` for it, and after those already yielded when a
    write itself fails or finds its record changed."""
    try:
        for name in texts:
            atomic_file.refuse_unreplaceable(root, FOLDER / name)
            refuse_changed(root, name, recorded[name])
        for name, text in texts.items():
            unchanged = partial(refuse_changed, root, name, recorded[name])
            atomic_file.replace_tracked(root, FOLDER / name, text, check=unchanged)
            yield name
    except OSError as error:
        raise RecordError(f"cannot write the records: {error}") from error


def run(
    root: Path, executable: str, *, writing: bool, workers: int, runner: Starter = runtime_canary.run_process
) -> Iterator[str]:
    """Read both files' documents and, when `writing`, write both again, yielding each fact's line as it is made."""
    recorded = {name: documents(root, name) for name in FILES}
    with tempfile.TemporaryDirectory(prefix=PREFIX, dir=private_folder.temporary_directory()) as directory:
        folder = Path(directory)
        for denied in show_denials(folder, runner):
            yield f"DENIED {quote(denied)}"
        version = read_version(folder, executable, runner)
        yield f"VERSION {version}"
        if loads(executable, PLAIN, runner) != ["plain.md"]:
            raise RecordError("a plain import does not load, so no run shows what a document loads")
        texts = {}
        for name, held in recorded.items():
            read = read_all(executable, name, held, runner, workers)
            differing = [index for index, pair in enumerate(zip(held, read, strict=True)) if pair[0] != pair[1]]
            for index in differing:
                was, now = (json_writer.dumps(documents[index].loads) for documents in (held, read))
                yield f"DIFFERS {name} {index} {was} {now}"
            yield f"READ {name} {len(read)} {len(differing)}"
            texts[name] = record_text(version, read)
    if writing:
        yield from (f"WROTE {name}" for name in write(root, texts, recorded))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0] if __doc__ else None)
    parser.add_argument("--claude", required=True, metavar="FILE", help="the Claude Code executable to run")
    parser.add_argument("--write", action="store_true", help="write both files again with what loads")
    parser.add_argument(
        "--workers",
        type=whole_number.argument(1, MAX_WORKERS),
        default=MAX_WORKERS,
        metavar="N",
        help=f"how many documents to run side by side, at most {MAX_WORKERS}",
    )
    namespace = parser.parse_args(argv)
    executable = os.path.realpath(namespace.claude)
    if (reason := file_presence.refusal_reason(Path(executable))) is not None:
        parser.error(f"--claude {namespace.claude} {reason}")
    if not platform_support.MACOS:
        print("FAILED it runs on macOS alone, whose sandbox keeps each run off the network and the user's own files")
        return 1
    differs = False
    try:
        for line in run(runtime_canary.REPOSITORY_ROOT, executable, writing=namespace.write, workers=namespace.workers):
            differs = differs or line.startswith("DIFFERS ")
            print(line, flush=True)
    except RecordError as error:
        print(f"FAILED {error}")
        return 1
    return 1 if differs and not namespace.write else 0


if __name__ == "__main__":
    run_main(main)
