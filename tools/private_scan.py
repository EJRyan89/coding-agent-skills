"""Scan this checkout's tracked files for the private terms kept outside every repository: the private-name scan the
release procedure runs before every tag (docs/releasing.md, "Before tagging").

Usage:
  python tools/private_scan.py [--terms <file>]

The list, `~/.coding-agent-skills/private-terms.txt` unless `--terms` names another, holds one term per line. It is
read as tools/context_probe.py reads it, through its `read_terms`: lines end at LF, CRLF, or CR, each term is taken
without the whitespace around it, and blank lines are left out. A list that is missing, anything but a regular file,
unreadable, holds a byte-order mark at its start or anywhere after it, or holds no term stops the run before git
starts, with the probe's refusal of the same list: `git grep -f` would read a mark as part of the term it sits in,
and a list with no term checks nothing, so either would pass as a clean scan.

Every file tracked in the checkout this script lies in is matched against every term as the probe matches its
profile: as a fixed string, ignoring case, and as a whole word (`git grep -i -w -F`). The terms reach git on its
stdin, never its command line, and the user's color and column settings are turned off so git's output keeps the one
shape this reads.

git grep reads only a tracked file's contents, so the scan also reads every entry of the index (`git ls-files -s`):
each tracked path, a symbolic link's and a submodule's included, and each tracked symbolic link's target, the blob
the index holds for it (`git cat-file blob`), which git grep never reads and a checkout without symbolic links writes
as a file. Each is matched as a fixed string and a whole word, with no ASCII letter, digit, or underscore beside it,
as git grep -w reads a word, ignoring case as Python's Unicode matching does, which takes every case git folds and
more, so the match is never narrower than git grep's.

It reads the checkout as it stands, as git grep does: the index's entries, and each tracked file's contents in the
working tree. A path staged or changed but not committed is read as it stands, so run the scan on a clean checkout of
the commit to be tagged. History is out of its reach: commit messages, a path renamed or deleted in an earlier
commit, and tag names are never read.

Limits, two inputs no code in this repository writes. A tracked UTF-16 file holds its terms as wide characters,
which a byte-for-byte fixed-string match never finds. A term holding an invisible format character other than the
byte-order mark, such as U+200B or U+2060, is read as written and matches nothing.

It prints one fact per line:

  HIT <path>:<line> <text>       a tracked line that holds a term, with its text on one line; a hit is a prompt to
                                 read the line, not a verdict
  HIT <path> binary              a tracked binary file that holds a term
  HIT <path> name                a tracked path that holds a term
  HIT <path> link <target>       a tracked symbolic link whose target holds a term, with the target on one line
  MATCHED                        after the HIT lines: some tracked file, path, or link target holds a term
  CLEAN                          no tracked file, path, or link target holds a term

The contents' HIT lines come first, in git grep's order, then the paths', then the link targets', each in the
index's order.

Exit status:
  0  CLEAN
  1  HIT lines and MATCHED, or a last line FAILED <reason>: a list the scan refuses, a git that could not run or
     failed, or a line or entry of git's output this cannot read
  2  a usage error
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))

from console import run_main
from flat_text import flat_text, single_line
from git_client import GitClient, GitError

from tools import context_probe
from tools.context_probe import ProbeError, read_terms

REPOSITORY = Path(__file__).resolve().parents[1]
# What a missing list, or one with no term, stops: the scan, whose clean result would otherwise mean nothing.
TREE_UNSCANNED = "the tree is never scanned without its terms"
# git grep's own form of each match: no color or column whatever the user configures, each path and line number
# ended by NUL, which no path holds, and the terms from stdin.
GREP = ["grep", "--no-color", "--no-column", "-z", "-n", "-i", "-w", "-F", "-f", "-", "--", "."]
BINARY = ("Binary file ", " matches")
# Every entry of the index, each with its mode and object, so a path is read whatever its entry holds: a file, a
# symbolic link, or a submodule's commit; each ended by NUL, so git quotes no path.
LS_FILES = ["ls-files", "-z", "-s"]
# One record of `git ls-files -z -s`: its mode, its object's name, its merge stage, a tab, and its path, which may
# hold any byte but NUL, a newline among them.
ENTRY = re.compile(r"(?P<mode>[0-7]{6}) (?P<name>[0-9a-f]{40}|[0-9a-f]{64}) [0-3]\t(?P<path>.+)", re.DOTALL)
LINK_MODE = "120000"
# The characters git grep -w reads as part of a word: ASCII letters, digits, and the underscore.
WORD = "A-Za-z0-9_"


class ScanError(RuntimeError):
    """The scan could not finish, so it is no answer either way."""


@dataclass(frozen=True)
class Entry:
    """One entry `git ls-files -s` prints: its mode, its object's name, and its path, as git holds them."""

    mode: str
    name: str
    path: str


def parser() -> argparse.ArgumentParser:
    parse = argparse.ArgumentParser(description="Scan this checkout's tracked files for the private terms.")
    parse.add_argument("--terms", type=Path, help=f"the private-term list, {context_probe.DEFAULT_TERMS} unless given")
    return parse


def hit_line(record: str) -> str:
    """The HIT line of one record of git's output, or a ScanError for one this cannot read."""
    fields = record.split("\0")
    if len(fields) == 3 and fields[1].isdigit():
        path, number, text = fields
        return f"HIT {flat_text(path)}:{number} {single_line(text).strip()}"
    if len(fields) == 1 and record.startswith(BINARY[0]) and record.endswith(BINARY[1]):
        return f"HIT {flat_text(record[len(BINARY[0]) : -len(BINARY[1])])} binary"
    raise ScanError(f"git grep printed a line this cannot read: {flat_text(record)[:200]}")


def content_hits(terms: Sequence[str], repository: Path, client: GitClient) -> list[str]:
    """The HIT line of each tracked line of `repository` that holds a term, in git's order, or none."""
    patterns = "".join(f"{term}\n" for term in terms).encode("utf-8")
    try:
        output = client.quiet_output(GREP, directory=repository, input_bytes=patterns)
    except GitError as error:
        raise ScanError(f"git grep failed: {flat_text(str(error))}") from None
    return [hit_line(record) for record in (output or "").split("\n") if record]


def matcher(terms: Sequence[str]) -> re.Pattern[str]:
    """One pattern that finds any term as git grep -i -w -F finds it, or wider: the term's own characters, ignoring
    case as Python's Unicode matching does, which takes every case git folds and more, with no letter, digit, or
    underscore of ASCII next to it, the characters git reads as a word's. The characters beside a term are read with
    case kept, since a class of ASCII letters ignoring case also takes the letters that fold to one, as U+017F and
    U+212A do, which git reads as no word's, so a term beside one would be missed."""
    alternatives = (rf"(?<!(?-i:[{WORD}])){re.escape(term)}(?!(?-i:[{WORD}]))" for term in terms)
    return re.compile("|".join(alternatives), re.IGNORECASE)


def entry(record: str) -> Entry:
    """The entry one record of `git ls-files -z -s` names, or a ScanError for one this cannot read."""
    found = ENTRY.fullmatch(record)
    if found is None:
        raise ScanError(f"git ls-files printed an entry this cannot read: {flat_text(record)[:200]}")
    return Entry(found["mode"], found["name"], found["path"])


def entries(repository: Path, client: GitClient) -> list[Entry]:
    """Every entry of `repository`'s index, each merge stage of an unmerged path among them, in git's order."""
    try:
        records = client.names(LS_FILES, directory=repository)
    except GitError as error:
        raise ScanError(f"git ls-files failed: {flat_text(str(error))}") from None
    return [entry(record) for record in records]


def link_target(repository: Path, client: GitClient, link: Entry) -> str:
    """The target a tracked symbolic link names: its blob in the index, which git grep never reads, as it reads no
    entry but a file's, and which a checkout without symbolic links writes as a file."""
    try:
        return client.output(["cat-file", "blob", link.name], directory=repository)
    except GitError as error:
        raise ScanError(f"git cat-file failed for {flat_text(link.path)}: {flat_text(str(error))}") from None


def entry_hits(terms: Sequence[str], repository: Path, client: GitClient) -> list[str]:
    """The HIT line of each tracked path that holds a term, then of each tracked symbolic link whose target holds one,
    each in the index's order, or none."""
    pattern = matcher(terms)
    listed = entries(repository, client)
    paths = dict.fromkeys(each.path for each in listed)
    links = dict.fromkeys(each for each in listed if each.mode == LINK_MODE)
    names = [f"HIT {flat_text(path)} name" for path in paths if pattern.search(path)]
    targets = []
    for link in links:
        target = link_target(repository, client, link)
        if pattern.search(target):
            targets.append(f"HIT {flat_text(link.path)} link {flat_text(target)}")
    return [*names, *targets]


def scan(terms: Sequence[str], repository: Path, client: GitClient) -> list[str]:
    """The HIT line of each tracked line, path, and symbolic link target of `repository` that holds a term, or
    none."""
    return [*content_hits(terms, repository, client), *entry_hits(terms, repository, client)]


def report(arguments: argparse.Namespace, repository: Path, client: GitClient) -> tuple[list[str], int]:
    """The lines the scan prints and its exit status."""
    try:
        terms = read_terms((arguments.terms or context_probe.DEFAULT_TERMS).expanduser(), TREE_UNSCANNED)
        hits = scan(terms, repository, client)
    except (ProbeError, ScanError) as error:
        return [f"FAILED {flat_text(str(error))}"], 1
    return [*hits, "MATCHED" if hits else "CLEAN"], 1 if hits else 0


def main(arguments: list[str] | None = None, repository: Path = REPOSITORY, client: GitClient | None = None) -> int:
    output, status = report(parser().parse_args(arguments), repository, client or GitClient())
    for line in output:
        print(line, flush=True)
    return status


if __name__ == "__main__":
    run_main(lambda: main(sys.argv[1:]), errors="replace")
