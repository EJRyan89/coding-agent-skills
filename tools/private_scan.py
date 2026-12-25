"""Scan the commit this checkout's HEAD names for the private terms kept outside every repository: the private-name
scan the release procedure runs before every tag (docs/releasing.md, "Before tagging" and "Tagging").

Usage:
  python tools/private_scan.py [--terms <file>]

The list, `~/.coding-agent-skills/private-terms.txt` unless `--terms` names another, holds one term per line. It is
read as tools/context_probe.py reads it, through its `numbered_terms`: lines end at LF, CRLF, or CR, each term is taken
without the whitespace around it, and blank lines are left out. A list that is missing, anything but a regular file,
unreadable, holds a byte-order mark at its start or anywhere after it, or holds no term stops the run before git
starts, with the probe's refusal of the same list: `git grep -f` would read a mark as part of the term it sits in,
and a list with no term checks nothing, so either would pass as a clean scan. A list holding a term with a character
outside ASCII is refused too, by its line's number and never its text: git folds such a letter's case only as the
environment's locale does, so under the C locale a commit holding the term in its other case would pass as clean. The
whole ASCII part beside the character finds the term whatever its case and the locale. The probe takes such a term,
since it matches the profile itself.

What it reads is the commit HEAD names in the checkout this script lies in, resolved once (`commit_of("HEAD")`), so
each read below takes the same commit: what is read is what a tag of that commit publishes. Every file of the commit
is matched against every term as the probe matches its profile: as a fixed string, ignoring case, and as a whole word
(`git grep -i -w -F <commit>`). The terms reach git on its stdin, never its command line, and the user's color and
column settings are turned off so git's output keeps the one shape this reads.

git grep reads only a file's contents, so the scan also reads every entry of the commit's tree (`git ls-tree -r`):
each path, a symbolic link's and a submodule's included, and each symbolic link's target, the blob the commit holds
for it (`git cat-file blob`), which git grep never reads and a checkout without symbolic links writes as a file. Each
is matched with tools/context_probe.py's `term_pattern`, the probe's own match: as a fixed string and a whole word,
with no ASCII letter, digit, or underscore beside it, as git grep -w reads a word, ignoring case as Python's Unicode
matching does, which takes every case git folds and more, so the match is never narrower than git grep's. Each git
command that reads an object the commit holds runs with `--no-replace-objects`, so a replace ref never stands in for
one. Naming HEAD's commit, the scan's first read, takes the name the ref holds, which no replace ref changes; a
replacement of that commit by an object of another kind can only make it refuse.

The index and the working tree are never read, so a skip-worktree file, a file outside a sparse checkout's cone, a
tracked file deleted from the working tree, and a missing index are read as the commit holds them, while a change
staged or made in the working tree but not committed, and an untracked file, are not read: run the scan where HEAD
is the commit to be tagged, and compare its COMMIT line with that commit. History is out of its reach: commit
messages, a path renamed or deleted in an earlier commit, and tag names are never read, and nor is a submodule's own
contents, though its path is. In a partial clone, git fetches each blob the clone lacks from its promisor remote as it
reads, or fails, which the scan reports as git's failure.

Limits, two inputs no code in this repository writes. A tracked UTF-16 file holds its terms as wide characters,
which a byte-for-byte fixed-string match never finds. A term holding an invisible format character other than the
byte-order mark, such as U+200B or U+2060, is read as written and matches nothing.

It prints one fact per line:

  COMMIT <commit>                first, on a scan that finished: the commit it read
  HIT <path>:<line> <text>       a line of the commit that holds a term, with its text on one line; a hit is a prompt
                                 to read the line, not a verdict
  HIT <path> binary              a binary file of the commit that holds a term
  HIT <path> name                a path of the commit that holds a term
  HIT <path> link <target>       a symbolic link of the commit whose target holds a term, with the target on one line
  MATCHED                        after the HIT lines: some file, path, or link target of the commit holds a term
  CLEAN                          no file, path, or link target of the commit holds a term

The contents' HIT lines come first, in git grep's order, then the paths', then the link targets', each in the tree's
order. A scan that cannot finish prints only its FAILED line: a list the scan refuses, a HEAD that names no commit, a
commit whose tree lists no entry, a git that could not run or failed, or a line or entry of git's output this cannot
read.

Exit status:
  0  CLEAN
  1  HIT lines and MATCHED, or a last line FAILED <reason>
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
from flat_text import flat_text, single_line
from git_client import GitClient, GitError

from tools import context_probe
from tools.context_probe import ProbeError, numbered_terms, term_pattern

REPOSITORY = Path(__file__).resolve().parents[1]
# What a missing list, or one with no term, stops: the scan, whose clean result would otherwise mean nothing.
TREE_UNSCANNED = "the tree is never scanned without its terms"
# Every git command the scan runs on the commit's objects reads them, never a replace ref's stand-in for one.
OWN_OBJECTS = "--no-replace-objects"
# git grep's own form of each match over a commit, which the scan names after `-`: no color or column whatever the
# user configures, each path and line number ended by NUL, which no path holds, and the terms from stdin.
GREP = [OWN_OBJECTS, "grep", "--no-color", "--no-column", "-z", "-n", "-i", "-w", "-F", "-f", "-"]
BINARY = ("Binary file ", " matches")
# Every entry of the commit's tree, its folders' entries included, each with its mode, its type, and its object, so a
# path is read whatever its entry holds: a file, a symbolic link, or a submodule's commit; each ended by NUL, so git
# quotes no path. With -r and no -t, git lists a folder's entries and never the folder.
LS_TREE = [OWN_OBJECTS, "ls-tree", "-r", "-z", "--full-tree"]
# One record of `git ls-tree -r -z`: its mode, its type, its object's name, a tab, and its path, which may hold any byte
# but NUL, a newline among them. A blob is a file or a symbolic link, and a commit a submodule.
ENTRY = re.compile(
    r"(?P<mode>[0-7]{6}) (?:blob|commit) (?P<name>[0-9a-f]{40}|[0-9a-f]{64})\t(?P<path>.+)",
    re.DOTALL,
)
LINK_MODE = "120000"


class ScanError(RuntimeError):
    """The scan could not finish, so it is no answer either way."""


@dataclass(frozen=True)
class Entry:
    """One entry `git ls-tree -r` prints: its mode, its object's name, and its path, as the commit holds them."""

    mode: str
    name: str
    path: str


def parser() -> argparse.ArgumentParser:
    parse = argparse.ArgumentParser(description="Scan the commit this checkout's HEAD names for the private terms.")
    parse.add_argument("--terms", type=Path, help=f"the private-term list, {context_probe.DEFAULT_TERMS} unless given")
    return parse


def scan_terms(listed: Path) -> list[str]:
    """The terms of the list at `listed`, or a ProbeError for a list the probe refuses, or a ScanError naming the line
    of a term git would not find in every case under every locale."""
    numbered = numbered_terms(listed, TREE_UNSCANNED)
    outside = next((number for number, term in numbered if not term.isascii()), None)
    if outside is not None:
        raise ScanError(
            f"the private-term list at {listed} holds a term with a character outside ASCII on line {outside}, which"
            " git finds in its other case only under some locales; list the whole ASCII part beside that character"
            " instead"
        )
    return [term for _, term in numbered]


def head_commit(repository: Path, client: GitClient) -> str:
    """The full name of the commit HEAD names in `repository`, which every read of the scan takes, or a ScanError
    when HEAD names none, as an unborn branch's does, or git cannot tell."""
    try:
        commit = client.commit_of("HEAD", directory=repository)
    except GitError as error:
        raise ScanError(f"git rev-parse failed: {flat_text(str(error))}") from None
    if commit is None:
        raise ScanError("HEAD names no commit to scan")
    return commit


def hit_line(record: str, commit: str) -> str:
    """The HIT line of one record of git's output over `commit`, whose path git prints as `<commit>:<path>`, or a
    ScanError for one this cannot read."""
    prefix = f"{commit}:"
    fields = record.split("\0")
    if len(fields) == 3 and fields[0].startswith(prefix) and fields[1].isdigit():
        path, number, text = fields
        return f"HIT {flat_text(path.removeprefix(prefix))}:{number} {single_line(text).strip()}"
    if len(fields) == 1 and record.startswith(BINARY[0] + prefix) and record.endswith(BINARY[1]):
        return f"HIT {flat_text(record[len(BINARY[0] + prefix) : -len(BINARY[1])])} binary"
    raise ScanError(f"git grep printed a line this cannot read: {flat_text(record)[:200]}")


def content_hits(terms: Sequence[str], repository: Path, client: GitClient, commit: str) -> list[str]:
    """The HIT line of each line of `commit` that holds a term, in git's order, or none."""
    patterns = "".join(f"{term}\n" for term in terms).encode("utf-8")
    try:
        output = client.quiet_output([*GREP, commit, "--", "."], directory=repository, input_bytes=patterns)
    except GitError as error:
        raise ScanError(f"git grep failed: {flat_text(str(error))}") from None
    return [hit_line(record, commit) for record in (output or "").split("\n") if record]


def entry(record: str) -> Entry:
    """The entry one record of `git ls-tree -r -z` names, or a ScanError for one this cannot read."""
    found = ENTRY.fullmatch(record)
    if found is None:
        raise ScanError(f"git ls-tree printed an entry this cannot read: {flat_text(record)[:200]}")
    return Entry(found["mode"], found["name"], found["path"])


def entries(repository: Path, client: GitClient, commit: str) -> list[Entry]:
    """Every entry of `commit`'s tree, in git's order, or a ScanError when it lists none, since a scan that read
    nothing found nothing."""
    try:
        records = client.names([*LS_TREE, commit], directory=repository)
    except GitError as error:
        raise ScanError(f"git ls-tree failed: {flat_text(str(error))}") from None
    listed = [entry(record) for record in records]
    if not listed:
        raise ScanError(f"the commit {commit} holds no file to scan")
    return listed


def link_target(repository: Path, client: GitClient, link: Entry) -> str:
    """The target a symbolic link of the commit names: its blob, which git grep never reads, as it reads no entry but
    a file's, and which a checkout without symbolic links writes as a file."""
    try:
        return client.output([OWN_OBJECTS, "cat-file", "blob", link.name], directory=repository)
    except GitError as error:
        raise ScanError(f"git cat-file failed for {flat_text(link.path)}: {flat_text(str(error))}") from None


def entry_hits(terms: Sequence[str], repository: Path, client: GitClient, commit: str) -> list[str]:
    """The HIT line of each path of `commit` that holds a term, then of each symbolic link whose target holds one,
    each in the tree's order, or none."""
    pattern = term_pattern(terms)
    listed = entries(repository, client, commit)
    names = [f"HIT {flat_text(each.path)} name" for each in listed if pattern.search(each.path)]
    targets = []
    for link in (each for each in listed if each.mode == LINK_MODE):
        target = link_target(repository, client, link)
        if pattern.search(target):
            targets.append(f"HIT {flat_text(link.path)} link {flat_text(target)}")
    return [*names, *targets]


def scan(terms: Sequence[str], repository: Path, client: GitClient) -> tuple[str, list[str]]:
    """The commit HEAD names, and the HIT line of each of its lines, paths, and symbolic link targets that holds a
    term, or none."""
    commit = head_commit(repository, client)
    return commit, [*content_hits(terms, repository, client, commit), *entry_hits(terms, repository, client, commit)]


def report(arguments: argparse.Namespace, repository: Path, client: GitClient) -> tuple[list[str], int]:
    """The lines the scan prints and its exit status."""
    try:
        terms = scan_terms((arguments.terms or context_probe.DEFAULT_TERMS).expanduser())
        commit, hits = scan(terms, repository, client)
    except (ProbeError, ScanError) as error:
        return [f"FAILED {flat_text(str(error))}"], 1
    return [f"COMMIT {commit}", *hits, "MATCHED" if hits else "CLEAN"], 1 if hits else 0


def main(arguments: list[str] | None = None, repository: Path = REPOSITORY, client: GitClient | None = None) -> int:
    output, status = report(parser().parse_args(arguments), repository, client or GitClient())
    for line in output:
        print(line, flush=True)
    return status


if __name__ == "__main__":
    run_main(lambda: main(sys.argv[1:]), errors="replace")
