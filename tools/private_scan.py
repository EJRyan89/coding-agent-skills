"""Scan a commit, or a text about to be posted, for the private terms kept outside every repository.

Usage:
  python tools/private_scan.py [--terms <file>]
  python tools/private_scan.py [--terms <file>] --file <path> [--file <path> ...]

With no `--file`, it scans the commit HEAD names in the checkout this script lies in, as the release procedure does
before every tag (docs/releasing.md, "Before tagging" and "Tagging"): every file's contents, every path, a symbolic
link's and a submodule's included, and every symbolic link's target, each as the commit holds it. The index and the
working tree are never read, so run it where HEAD is the commit to be tagged, and compare its COMMIT line with that
commit. History is out of its reach: commit messages, a path renamed or deleted in an earlier commit, and tag names,
and so are a submodule's own contents. In a partial clone, git fetches each blob the clone lacks as it reads.

With `--file`, it scans each file named and nothing else, and starts no git: an issue's or a pull request's body, or
any other text, tracked or not, before it is posted.

The list, `~/.coding-agent-skills/private-terms.txt` unless `--terms` names another, holds one term per line, read and
refused as tools/context_probe.py's `numbered_terms` says. A term with a character outside ASCII is refused too, by
its line's number, since a text can write an accented letter as one character or as two; the whole ASCII part beside
the character finds the name either way. Each term is matched as that module's `term_pattern` matches it: ignoring
case, as whole words, and across a line break where the term holds a space.

No line prints a term, or the line that holds one: a hit names the term by its line's number in the list, and a path
that holds a term is shown with `[term <n>]` in its place. The one path shown as it is given is the list's own, in a
refusal of the list. A hit is a prompt to read the line, not a verdict.

Limits: a file saved as UTF-16 in a commit holds its terms as wide characters, which are never found; nor is a term
that markup or an invisible character splits, or one joined to another letter, digit, or underscore. `--file` refuses
a UTF-16 file.

It prints one fact per line:

  COMMIT <commit>                    first, on a scan of a commit that finished: the commit it read
  SCANNED <counts>                   then, on any scan that finished: how much it read
  HIT <path>:<line> term <n>         a line that holds a term, or the start of one that goes on to the next line
  HIT <path> binary term <n>         a binary file of the commit that holds a term
  HIT <path> name term <n>           a path of the commit that holds a term
  HIT <path> link term <n>           a symbolic link of the commit whose target holds a term
  MATCHED                            last, after the HIT lines
  CLEAN                              last, when nothing scanned holds a term
  FAILED not scanned: <reason>       alone, when the scan could not finish, so it is no answer either way

Exit status:
  0  CLEAN
  1  HIT lines and MATCHED, or FAILED
  2  a usage error
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))

from console import run_main

import argparse
import re
from collections.abc import Sequence
from dataclasses import dataclass

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import file_presence
import whole_number
from flat_text import flat_text
from git_client import GitClient, GitError
from text_lines import line_index, line_starts

from tools import context_probe
from tools.context_probe import ProbeError, numbered_terms, term_pattern

REPOSITORY = Path(__file__).resolve().parents[1]
# What a missing list, or one with no term, stops: the scan, whose clean result would otherwise mean nothing.
UNSCANNED = "nothing is scanned without its terms"
# Every git command the scan runs on the commit's objects reads them, never a replace ref's stand-in for one.
OWN_OBJECTS = "--no-replace-objects"
# Every entry of the commit's tree but a folder's own, each ended by NUL, so git quotes no path.
LS_TREE = [OWN_OBJECTS, "ls-tree", "-r", "-z", "--full-tree"]
# Each object named on its stdin, as the object store holds it, with no attribute or filter applied.
CAT_FILE = [OWN_OBJECTS, "cat-file", "--batch"]
# Long enough to read a whole tree's blobs, some of which a partial clone may have to fetch.
CAT_FILE_SECONDS = 300
# One record of `git ls-tree -r -z`: its mode, its type, its object's name, a tab, and its path, which may hold any byte
# but NUL, a newline among them. A blob is a file or a symbolic link, and a commit a submodule.
ENTRY = re.compile(
    r"(?P<mode>[0-7]{6}) (?P<kind>blob|commit) (?P<name>[0-9a-f]{40}|[0-9a-f]{64})\t(?P<path>.+)",
    re.DOTALL,
)
LINK_MODE = "120000"
# More than the longest first line of a `git cat-file --batch` answer: an object's name, its type, and its size.
HEADER_BYTES = 200
# How far into a file the scan looks for the NUL that makes it binary. git looks as many bytes in; this counts
# characters of the decoded text, so in a file with characters of more than one byte it looks a little further.
BINARY_PROBE_CHARACTERS = 8000
MASK = re.compile(r"(\[term \d+\])")


class ScanError(RuntimeError):
    """The scan could not finish, so it is no answer either way. Its message names no term."""


@dataclass(frozen=True)
class Entry:
    """One entry `git ls-tree -r` prints: its mode, its type, its object's name, and its path."""

    mode: str
    kind: str
    name: str
    path: str


@dataclass(frozen=True)
class Scanned:
    """What a finished scan prints before its verdict: the lines that say what it read, and its HIT lines."""

    read: list[str]
    hits: list[str]


class Matcher:
    """The list's terms, each found and named by its line's number in the list."""

    def __init__(self, numbered: Sequence[tuple[int, str]]) -> None:
        self._any = term_pattern([term for _, term in numbered])
        self._each = [(number, term_pattern([term])) for number, term in numbered]

    def spans(self, text: str) -> list[tuple[int, int, int]]:
        """Where `text` holds a term: each place's start, its end, and the term's number."""
        if self._any.search(text) is None:
            return []
        return [(*found.span(), number) for number, pattern in self._each for found in pattern.finditer(text)]

    def terms(self, text: str) -> list[int]:
        """The number of each term `text` holds, in order."""
        return sorted({number for _, _, number in self.spans(text)})

    def lines(self, text: str) -> list[tuple[int, int]]:
        """Each line of `text` a term starts on, with the term's number, in order."""
        spans = self.spans(text)
        if not spans:
            return []
        starts = line_starts(text)
        return sorted({(line_index(starts, start) + 1, number) for start, _, number in spans})

    def shown(self, text: str) -> str:
        """`text` on one line, with `[term <n>]` in place of each term it holds or its one line would show."""
        parts = MASK.split(flat_text(self._masked(text)))
        return "".join(part if MASK.fullmatch(part) else self._masked(part) for part in parts)

    def _masked(self, text: str) -> str:
        shown, reached = "", 0
        for start, end, number in sorted(self.spans(text), key=lambda span: (span[0], -span[1])):
            if start >= reached:
                shown += f"{text[reached:start]}[term {number}]"
            reached = max(reached, end)
        return shown + text[reached:]


def parser() -> argparse.ArgumentParser:
    parse = argparse.ArgumentParser(
        description="Scan the commit this checkout's HEAD names, or the files given, for the private terms."
    )
    parse.add_argument("--terms", type=Path, help=f"the private-term list, {context_probe.DEFAULT_TERMS} unless given")
    parse.add_argument(
        "--file", type=Path, action="append", help="a file to scan instead of the commit; may be given more than once"
    )
    return parse


def read_matcher(listed: Path) -> Matcher:
    """The terms of the list at `listed`, or a ProbeError for a list the probe refuses, or a ScanError naming the line
    of a term outside ASCII."""
    numbered = numbered_terms(listed, UNSCANNED)
    outside = next((number for number, term in numbered if not term.isascii()), None)
    if outside is not None:
        raise ScanError(
            f"the private-term list at {flat_text(str(listed))} holds a term with a character outside ASCII on line"
            f" {outside}, which a text can write as one character or as two; list the whole ASCII part beside that"
            " character instead"
        )
    return Matcher(numbered)


def head_commit(repository: Path, client: GitClient, matcher: Matcher) -> str:
    """The full name of the commit HEAD names in `repository`, or a ScanError when HEAD names none, as an unborn
    branch's does, or git cannot tell."""
    try:
        commit = client.commit_of("HEAD", directory=repository)
    except GitError as error:
        raise ScanError(f"git rev-parse failed: {matcher.shown(str(error))}") from None
    if commit is None:
        raise ScanError("HEAD names no commit to scan")
    return commit


def entries(repository: Path, client: GitClient, matcher: Matcher, commit: str) -> list[Entry]:
    """Every entry of `commit`'s tree, in git's order, or a ScanError for one this cannot read or when it lists none,
    since a scan that read nothing found nothing."""
    try:
        records = client.names([*LS_TREE, commit], directory=repository)
    except GitError as error:
        raise ScanError(f"git ls-tree failed: {matcher.shown(str(error))}") from None
    listed = []
    for record in records:
        found = ENTRY.fullmatch(record)
        if found is None:
            raise ScanError(f"git ls-tree printed an entry this cannot read: {matcher.shown(record)[:200]}")
        listed.append(Entry(found["mode"], found["kind"], found["name"], found["path"]))
    if not listed:
        raise ScanError(f"the commit {commit} holds no file to scan")
    return listed


def blob_texts(repository: Path, client: GitClient, matcher: Matcher, listed: Sequence[Entry]) -> dict[str, str]:
    """The text of each blob `listed` names, by its name, each byte that is not UTF-8 kept as a surrogate, or a
    ScanError unless git answers every one whole."""
    paths = {each.name: each.path for each in reversed(listed) if each.kind == "blob"}
    names = list(dict.fromkeys(each.name for each in listed if each.kind == "blob"))
    if not names:
        return {}
    request = "".join(f"{name}\n" for name in names).encode("ascii")
    try:
        printed = client.output(CAT_FILE, directory=repository, timeout=CAT_FILE_SECONDS, input_bytes=request)
    except GitError as error:
        raise ScanError(f"git cat-file failed: {matcher.shown(str(error))}") from None
    # Each answer is a line `<name> blob <size>`, that many bytes, and a line break.
    output, position, texts = printed.encode("utf-8", "surrogateescape"), 0, {}
    for name in names:
        unread = ScanError(f"git cat-file printed no blob for {matcher.shown(paths[name])} that this can read")
        header, _, _ = output[position : position + HEADER_BYTES].partition(b"\n")
        size = whole_number.read(header.decode("ascii", "replace").removeprefix(f"{name} blob "), unread)
        start = position + len(header) + 1
        position = start + size + 1
        if header != f"{name} blob {size}".encode("ascii") or output[position - 1 : position] != b"\n":
            raise unread
        texts[name] = output[start : position - 1].decode("utf-8", "surrogateescape")
    if position != len(output):
        raise ScanError("git cat-file printed more than it was asked for")
    return texts


def scan_commit(repository: Path, client: GitClient, matcher: Matcher) -> Scanned:
    """The scan of the commit HEAD names: its files' HIT lines, then its paths', then its symbolic links', each in the
    tree's order."""
    commit = head_commit(repository, client, matcher)
    listed = entries(repository, client, matcher, commit)
    texts = blob_texts(repository, client, matcher, listed)
    links = [each for each in listed if each.kind == "blob" and each.mode == LINK_MODE]
    files = [each for each in listed if each.kind == "blob" and each.mode != LINK_MODE]
    hits = []
    for each in files:
        text = texts[each.name]
        if "\0" in text[:BINARY_PROBE_CHARACTERS]:
            hits += [f"HIT {matcher.shown(each.path)} binary term {number}" for number in matcher.terms(text)]
        else:
            hits += [f"HIT {matcher.shown(each.path)}:{line} term {number}" for line, number in matcher.lines(text)]
    for each in listed:
        hits += [f"HIT {matcher.shown(each.path)} name term {number}" for number in matcher.terms(each.path)]
    for each in links:
        hits += [f"HIT {matcher.shown(each.path)} link term {number}" for number in matcher.terms(texts[each.name])]
    counts = f"SCANNED {len(files)} files, {len(listed)} paths, {len(links)} link targets"
    return Scanned([f"COMMIT {commit}", counts], hits)


def file_text(path: Path, matcher: Matcher) -> str:
    """The text of the file at `path`, or a ScanError for one the scan would not read whole."""
    shown = matcher.shown(str(path))
    try:
        if not file_presence.is_present(path):
            raise ScanError(f"there is no file at {shown}")
        text = path.read_bytes().decode("utf-8")
    except file_presence.NotAFile:
        raise ScanError(f"{shown} is not a file") from None
    except (OSError, UnicodeDecodeError) as error:
        raise ScanError(f"{shown} cannot be read: {type(error).__name__}") from None
    if "\0" in text:
        raise ScanError(f"{shown} holds a NUL, as a text saved as UTF-16 does; save it as UTF-8")
    if not text.removeprefix(context_probe.BYTE_ORDER_MARK).strip():
        raise ScanError(f"{shown} holds no text to scan")
    return text


def scan_files(paths: Sequence[Path], matcher: Matcher) -> Scanned:
    """The scan of the files at `paths`, in the order given."""
    texts = [(path, file_text(path, matcher)) for path in paths]
    hits = [
        f"HIT {matcher.shown(str(path))}:{line} term {number}"
        for path, text in texts
        for line, number in matcher.lines(text)
    ]
    return Scanned([f"SCANNED {len(texts)} files"], hits)


def report(arguments: argparse.Namespace, repository: Path, client: GitClient) -> tuple[list[str], int]:
    """The lines the scan prints and its exit status."""
    try:
        matcher = read_matcher((arguments.terms or context_probe.DEFAULT_TERMS).expanduser())
        done = scan_files(arguments.file, matcher) if arguments.file else scan_commit(repository, client, matcher)
    except ProbeError as error:
        return [f"FAILED not scanned: {flat_text(str(error))}"], 1
    except ScanError as error:
        return [f"FAILED not scanned: {error}"], 1
    return [*done.read, *done.hits, "MATCHED" if done.hits else "CLEAN"], 1 if done.hits else 0


def main(arguments: list[str] | None = None, repository: Path = REPOSITORY, client: GitClient | None = None) -> int:
    output, status = report(parser().parse_args(arguments), repository, client or GitClient())
    for line in output:
        print(line, flush=True)
    return status


if __name__ == "__main__":
    run_main(lambda: main(sys.argv[1:]), errors="replace")
