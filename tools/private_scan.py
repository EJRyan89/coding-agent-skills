"""Scan a commit, a text about to be posted, or a push for the private terms kept outside every repository.

Usage:
  python tools/private_scan.py [--terms <file>]
  python tools/private_scan.py [--terms <file>] --file <path> [--file <path> ...]
  python tools/private_scan.py [--terms <file>] --push <remote>   with git's pre-push lines on stdin

With neither option, it scans the commit HEAD names in the checkout this script lies in, as the release procedure does
before every tag (docs/releasing.md, "Before tagging" and "Tagging"): every file's contents, every path, a symbolic
link's and a submodule's included, and every symbolic link's target, each as the commit holds it. The index and the
working tree are never read, so run it where HEAD is the commit to be tagged, and compare its COMMIT line with that
commit. History is out of its reach: commit messages, a path renamed or deleted in an earlier commit, and tag names,
and so are a submodule's own contents. In a partial clone, git fetches each blob the clone lacks as it reads.

With `--file`, it scans each file named and nothing else, and starts no git: an issue's or a pull request's body, or
any other text, tracked or not, before it is posted.

With `--push`, it scans what a push from the folder it runs in would publish, and is run by the pre-push hook
docs/releasing.md gives ("Before a push"): each commit pushed that no tracking ref of `<remote>` holds, its message,
author, committer, and other headers; each path such a commit adds or renames to; each version of a file or a link's
target it adds; the name of each branch or tag the remote does not have; and each annotated tag's message and tagger. A
deleted path, or the one a rename leaves, is not read, since a commit already published or scanned added it. A commit a
merge brings in is read unless a tracking ref holds it, so a fetch out of date reads more, never less, and a push to an
address no remote names reads every commit.

A push reports no hit the remote already holds, and its SCANNED line counts each one left out: a file's line that holds
a term, where the same path holds the same line in a commit the pushed ones leave the remote at; a file whose very
contents are in such a commit, at any path; and a path's own name such a commit has. A changed line, link target, or
binary file that holds a term is reported again, and so is a file both moved and changed.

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
  HIT <commit> <path>...             the four above, in a push, after the commit that adds the path or the version
  HIT <object> message:<line> term <n>   a line of a pushed commit's or tag's message that holds a term
  HIT <object> <header> term <n>     another field of it, such as `author`, `committer`, or `tagger`
  HIT <ref> name term <n>            the name of a branch or tag the push creates
  MATCHED                            last, after the HIT lines
  CLEAN                              last, when nothing scanned holds a term
  NOTHING_PUBLISHED                  alone, when a push only deletes refs or updates none
  FAILED not scanned: <reason>       alone, when the scan could not finish, so it is no answer either way

Exit status:
  0  CLEAN or NOTHING_PUBLISHED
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
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import file_presence
import whole_number
from flat_text import flat_text
from git_client import GitClient, GitError, subcommand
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
# How many objects one `git cat-file` is asked for, so a long history's are never all held at once.
BATCH_OBJECTS = 2000
# The commits a push publishes, each after its parents, and the commits they leave the remote at; the tips and what to
# leave out follow.
REV_LIST = [OWN_OBJECTS, "rev-list", "--reverse", "--topo-order", "--boundary"]
# Each path that differs from every parent's in each commit named on stdin, a first commit's all: with --no-renames, a
# rename is an addition and a deletion. --always names a commit with no such path, so each one asked for is answered.
DIFF_TREE = [
    OWN_OBJECTS,
    "diff-tree",
    "--stdin",
    "--always",
    "-r",
    "--root",
    "-c",
    "--no-renames",
    "--ignore-submodules=none",
    "--raw",
    "-z",
]
# Long enough to read a whole tree's blobs, some of which a partial clone may have to fetch.
READ_SECONDS = 300
# One record of `git ls-tree -r -z`: its mode, its type, its object's name, a tab, and its path, which may hold any byte
# but NUL, a newline among them. A blob is a file or a symbolic link, and a commit a submodule.
ENTRY = re.compile(
    r"(?P<mode>[0-7]{6}) (?P<kind>blob|commit) (?P<name>[0-9a-f]{40}|[0-9a-f]{64})\t(?P<path>.+)",
    re.DOTALL,
)
OBJECT_NAME = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
# One entry of `git diff-tree -c --raw`: a colon and a mode for each parent, the commit's mode, an object for each
# parent, the commit's object, and the status against each parent.
CHANGE = re.compile(r":+(?:[0-7]{6} )+(?P<mode>[0-7]{6}) (?:[0-9a-f]+ )+(?P<name>[0-9a-f]{40}|[0-9a-f]{64}) [A-Z]+")
ABSENT_MODE = "000000"
SUBMODULE_MODE = "160000"
LINK_MODE = "120000"
# How much of a commit's or a tag's name a HIT line shows.
SHOWN_NAME = 12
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
class Update:
    """One ref a push creates or moves: the object it publishes, the ref's name on the remote, and whether it is new."""

    name: str
    ref: str
    new: bool


@dataclass(frozen=True)
class Scanned:
    """What a finished scan prints before its verdict: the lines that say what it read, and its HIT lines."""

    read: list[str]
    hits: list[str]


@dataclass(frozen=True)
class Held:
    """What a push's remote already holds: the paths and blobs of the commits the pushed ones leave it at, and, by path,
    each line there that holds a term, as the term's number and the text of the lines it spans."""

    paths: frozenset[str] = frozenset()
    blobs: frozenset[str] = frozenset()
    lines: Mapping[str, frozenset[tuple[int, str]]] = field(default_factory=dict)


NOTHING_HELD = Held()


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

    def lines(self, text: str) -> list[tuple[int, int, str]]:
        """Each line of `text` a term starts on, with the term's number and the text of the lines it spans, in order."""
        spans = self.spans(text)
        if not spans:
            return []
        starts = [*line_starts(text), len(text)]
        found = set()
        for start, end, number in spans:
            first, last = line_index(starts, start), line_index(starts, end - 1)
            found.add((first + 1, number, text[starts[first] : starts[last + 1]].rstrip("\r\n")))
        return sorted(found)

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
        description="Scan the commit this checkout's HEAD names, the files given, or a push for the private terms."
    )
    parse.add_argument("--terms", type=Path, help=f"the private-term list, {context_probe.DEFAULT_TERMS} unless given")
    modes = parse.add_mutually_exclusive_group()
    modes.add_argument(
        "--file", type=Path, action="append", help="a file to scan instead of the commit; may be given more than once"
    )
    modes.add_argument(
        "--push", metavar="REMOTE", help="scan what a push to this remote would publish, from git's pre-push lines"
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
    """Every entry of `commit`'s tree, in git's order, or a ScanError for one this cannot read."""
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
    return listed


def git_output(
    repository: Path, client: GitClient, matcher: Matcher, arguments: Sequence[str], stdin: bytes | None = None
) -> str:
    """What a git command prints, or a ScanError with git's reason and no term."""
    try:
        return client.output(arguments, directory=repository, timeout=READ_SECONDS, input_bytes=stdin)
    except GitError as error:
        raise ScanError(f"git {subcommand(arguments)} failed: {matcher.shown(str(error))}") from None


def read_objects(
    repository: Path, client: GitClient, matcher: Matcher, places: Mapping[str, str], *kinds: str
) -> Iterator[tuple[str, str, str]]:
    """The name, kind, and text of each object `places` names, in order, each byte that is not UTF-8 kept as a
    surrogate, or a ScanError naming the object's place unless git answers every one whole and as one of `kinds`."""
    asked = list(places)
    for names in (asked[first : first + BATCH_OBJECTS] for first in range(0, len(asked), BATCH_OBJECTS)):
        request = "".join(f"{name}\n" for name in names).encode("ascii")
        printed = git_output(repository, client, matcher, CAT_FILE, request)
        # Each answer is a line `<name> <kind> <size>`, that many bytes, and a line break.
        output, position = printed.encode("utf-8", "surrogateescape"), 0
        for name in names:
            wanted = " or ".join(kinds)
            unread = ScanError(f"git cat-file printed no {wanted} for {matcher.shown(places[name])} that this can read")
            header, _, _ = output[position : position + HEADER_BYTES].partition(b"\n")
            _, _, answered = header.decode("ascii", "replace").partition(" ")
            kind, _, digits = answered.partition(" ")
            size = whole_number.read(digits, unread)
            start = position + len(header) + 1
            position = start + size + 1
            whole = output[position - 1 : position] == b"\n"
            if header != f"{name} {kind} {size}".encode() or kind not in kinds or not whole:
                raise unread
            yield name, kind, output[start : position - 1].decode("utf-8", "surrogateescape")
        if position != len(output):
            raise ScanError("git cat-file printed more than it was asked for")


def matched_blobs(
    repository: Path, client: GitClient, matcher: Matcher, listed: Sequence[Entry]
) -> tuple[int, dict[str, str]]:
    """How many blobs `listed` names, and the text of each that holds a term, by its name."""
    places = {each.name: each.path for each in reversed(listed) if each.kind == "blob"}
    ordered = {each.name: places[each.name] for each in listed if each.kind == "blob"}
    read = read_objects(repository, client, matcher, ordered, "blob")
    return len(ordered), {name: text for name, _, text in read if matcher.terms(text)}


def content_hits(
    matcher: Matcher, place: str, each: Entry, matched: Mapping[str, str], held: Held = NOTHING_HELD
) -> list[str]:
    """The HIT lines of the file or link target `each` names, shown at `place`, but those `held` has."""
    text = matched.get(each.name)
    if each.kind != "blob" or text is None or each.name in held.blobs:
        return []
    if each.mode == LINK_MODE:
        return [f"HIT {place} link term {number}" for number in matcher.terms(text)]
    if "\0" in text[:BINARY_PROBE_CHARACTERS]:
        return [f"HIT {place} binary term {number}" for number in matcher.terms(text)]
    known = held.lines.get(each.path, frozenset())
    asked = {(line, number) for line, number, spanned in matcher.lines(text) if (number, spanned) not in known}
    return [f"HIT {place}:{line} term {number}" for line, number in sorted(asked)]


def term_lines(matcher: Matcher, text: str) -> list[tuple[int, int]]:
    """Each line of `text` a term starts on, once for each term, with the term's number, in order."""
    return sorted({(line, number) for line, number, _ in matcher.lines(text)})


def name_hits(matcher: Matcher, place: str, name: str) -> list[str]:
    """The HIT lines of a path's or a ref's `name`, shown at `place`."""
    return [f"HIT {place} name term {number}" for number in matcher.terms(name)]


def scan_commit(repository: Path, client: GitClient, matcher: Matcher) -> Scanned:
    """The scan of the commit HEAD names: its files' HIT lines, then its paths', then its symbolic links', each in the
    tree's order."""
    commit = head_commit(repository, client, matcher)
    listed = entries(repository, client, matcher, commit)
    if not listed:
        raise ScanError(f"the commit {commit} holds no file to scan")
    _, matched = matched_blobs(repository, client, matcher, listed)
    links = [each for each in listed if each.kind == "blob" and each.mode == LINK_MODE]
    files = [each for each in listed if each.kind == "blob" and each.mode != LINK_MODE]
    contents, targets = (
        [hit for each in some for hit in content_hits(matcher, matcher.shown(each.path), each, matched)]
        for some in (files, links)
    )
    names = [hit for each in listed for hit in name_hits(matcher, matcher.shown(each.path), each.path)]
    counts = f"SCANNED {len(files)} files, {len(listed)} paths, {len(links)} link targets"
    return Scanned([f"COMMIT {commit}", counts], [*contents, *names, *targets])


def push_updates(given: bytes) -> list[str]:
    """The lines git gives a pre-push hook that publish an object, leaving out each that deletes a ref."""
    lines = given.decode("utf-8", "surrogateescape").splitlines()
    return [line for line in lines if not re.fullmatch(r"\(delete\) 0+ \S+ \S+", line)]


def read_update(matcher: Matcher, line: str) -> Update:
    """The update `line` names, `<local ref> <object> <remote ref> <the remote's object>`, or a ScanError."""
    fields = line.rsplit(" ", 3)
    if len(fields) != 4 or not (OBJECT_NAME.fullmatch(fields[1]) and OBJECT_NAME.fullmatch(fields[3])):
        raise ScanError(f"git gave the hook a line this cannot read: {matcher.shown(line)[:200]}")
    return Update(name=fields[1], ref=fields[2], new=not fields[3].strip("0"))


def object_hits(matcher: Matcher, name: str, text: str) -> list[str]:
    """The HIT lines of the commit or tag `name`: its headers', then its message's."""
    headers, _, message = text.partition("\n\n")
    place = name[:SHOWN_NAME]
    # A header's own line starts with its name; one that starts with a space goes on with the header before it.
    found = [
        f"HIT {place} {matcher.shown(header.split(' ', 1)[0])} term {number}"
        for header in re.split(r"\n(?! )", headers)
        for number in matcher.terms(header)
    ]
    return found + [f"HIT {place} message:{line} term {number}" for line, number in term_lines(matcher, message)]


def pushed_tips(
    repository: Path, client: GitClient, matcher: Matcher, updates: Sequence[Update]
) -> tuple[list[str], list[str]]:
    """The commits `updates` publish, through every tag that names one, and the HIT lines of those tags."""
    places = {update.name: update.ref for update in updates}
    tips: dict[str, None] = {}
    hits: list[str] = []
    while places:
        named: dict[str, str] = {}
        for name, kind, text in read_objects(repository, client, matcher, places, "commit", "tag"):
            if kind == "commit":
                tips[name] = None
                continue
            hits += object_hits(matcher, name, text)
            target = text.partition("\n")[0].removeprefix("object ")
            if not OBJECT_NAME.fullmatch(target):
                raise ScanError(f"git cat-file printed a tag this cannot read for {matcher.shown(places[name])}")
            named[target] = places[name]
        places = named
    return list(tips), hits


def pushed_commits(
    repository: Path, client: GitClient, matcher: Matcher, tips: Sequence[str], remote: str
) -> tuple[list[str], list[str]]:
    """Each commit `tips` reach that no tracking ref of `remote` holds, parents first, and each parent of one that a
    tracking ref does hold, where the pushed commits leave the remote."""
    if not tips:
        return [], []
    # An address, which no configured remote is named, has no tracking ref, and may hold a character --remotes globs.
    named = remote in git_output(repository, client, matcher, ["remote"]).splitlines()
    left_out = ["--not", f"--remotes={remote}"] if named else []
    printed = git_output(repository, client, matcher, [*REV_LIST, *tips, *left_out]).splitlines()
    unread = next((each for each in printed if not OBJECT_NAME.fullmatch(each.removeprefix("-"))), None)
    if unread is not None:
        raise ScanError(f"git rev-list printed a commit this cannot read: {matcher.shown(unread)[:200]}")
    # git marks a boundary commit with a leading `-`.
    commits = [each for each in printed if not each.startswith("-")]
    return commits, [each.removeprefix("-") for each in printed if each.startswith("-")]


def held_by_remote(
    repository: Path, client: GitClient, matcher: Matcher, boundary: Sequence[str], asked: frozenset[str]
) -> Held:
    """What the `boundary` commits hold, with the lines that hold a term at each path of `asked`."""
    listed = [each for commit in boundary for each in entries(repository, client, matcher, commit)]
    versions = [each for each in listed if each.path in asked]
    _, matched = matched_blobs(repository, client, matcher, versions)
    lines: dict[str, frozenset[tuple[int, str]]] = {}
    for each in versions:
        found = matcher.lines(matched.get(each.name, ""))
        lines[each.path] = lines.get(each.path, frozenset()) | {(number, spanned) for _, number, spanned in found}
    return Held(frozenset(each.path for each in listed), frozenset(each.name for each in listed), lines)


def added_entries(
    repository: Path, client: GitClient, matcher: Matcher, commits: Sequence[str]
) -> dict[str, list[Entry]]:
    """Each path each of `commits` adds or changes, with what it holds there, by the commit."""
    if not commits:
        return {}
    request = "".join(f"{commit}\n" for commit in commits).encode("ascii")
    records = iter(git_output(repository, client, matcher, DIFF_TREE, request).split("\0"))
    added: dict[str, list[Entry]] = {}
    commit = None
    for record in records:
        if OBJECT_NAME.fullmatch(record):
            commit = record
            added[commit] = []
            continue
        found = CHANGE.fullmatch(record)
        path = next(records, "") if found else ""
        if found is None or commit is None or not path:
            if record == "" and next(records, None) is None:
                break  # what follows the last NUL
            raise ScanError(f"git diff-tree printed an entry this cannot read: {matcher.shown(record)[:200]}")
        if found["mode"] != ABSENT_MODE:
            kind = "commit" if found["mode"] == SUBMODULE_MODE else "blob"
            added[commit].append(Entry(found["mode"], kind, found["name"], path))
    if list(added) != list(commits):
        raise ScanError("git diff-tree did not answer for every commit")
    return added


def scan_push(repository: Path, client: GitClient, matcher: Matcher, updates: Sequence[Update], remote: str) -> Scanned:
    """The scan of what `updates` publish to `remote`: the HIT lines of the names of its new refs, then its tags', then
    each commit's, parents first, but those the remote already holds, which are counted."""
    tips, tag_hits = pushed_tips(repository, client, matcher, updates)
    commits, boundary = pushed_commits(repository, client, matcher, tips, remote)
    added = added_entries(repository, client, matcher, commits)
    entered = [each for some in added.values() for each in some]
    versions, matched = matched_blobs(repository, client, matcher, entered)
    asked = frozenset(each.path for each in entered if each.name in matched or matcher.terms(each.path))
    held = held_by_remote(repository, client, matcher, boundary, asked) if asked else NOTHING_HELD
    hits = [hit for each in updates if each.new for hit in name_hits(matcher, matcher.shown(each.ref), each.ref)]
    hits += tag_hits
    left_out = 0
    for commit, _, text in read_objects(repository, client, matcher, dict.fromkeys(commits, "a commit"), "commit"):
        hits += object_hits(matcher, commit, text)
        for each in added[commit]:
            place = f"{commit[:SHOWN_NAME]} {matcher.shown(each.path)}"
            names = name_hits(matcher, place, each.path)
            new = [
                *([] if each.path in held.paths else names),
                *content_hits(matcher, place, each, matched, held),
            ]
            left_out += len(names) + len(content_hits(matcher, place, each, matched)) - len(new)
            hits += new
    counts = (
        f"SCANNED {len(commits)} commits, {versions} file versions, {len(updates)} refs, {left_out} already published"
    )
    return Scanned([counts], hits)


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
        for line, number in term_lines(matcher, text)
    ]
    return Scanned([f"SCANNED {len(texts)} files"], hits)


def scan(arguments: argparse.Namespace, repository: Path, client: GitClient, updates: Sequence[str]) -> Scanned:
    """The scan `arguments` ask for, of `repository` or of the files they name."""
    matcher = read_matcher((arguments.terms or context_probe.DEFAULT_TERMS).expanduser())
    if arguments.file:
        return scan_files(arguments.file, matcher)
    if arguments.push is None:
        return scan_commit(repository, client, matcher)
    return scan_push(repository, client, matcher, [read_update(matcher, line) for line in updates], arguments.push)


def report(
    arguments: argparse.Namespace, repository: Path, client: GitClient, updates: Sequence[str]
) -> tuple[list[str], int]:
    """The lines the scan prints and its exit status."""
    if arguments.push is not None and not updates:
        return ["NOTHING_PUBLISHED"], 0
    try:
        done = scan(arguments, repository, client, updates)
    except ProbeError as error:
        return [f"FAILED not scanned: {flat_text(str(error))}"], 1
    except ScanError as error:
        return [f"FAILED not scanned: {error}"], 1
    return [*done.read, *done.hits, "MATCHED" if done.hits else "CLEAN"], 1 if done.hits else 0


def main(
    arguments: list[str] | None = None,
    repository: Path | None = None,
    client: GitClient | None = None,
    given: bytes | None = None,
) -> int:
    """Run the scan. A push's repository is the folder git runs the hook in, which may be a linked worktree, and
    `given` stands in for its standard input."""
    chosen = parser().parse_args(arguments)
    updates: list[str] = []
    if chosen.push is not None:
        updates = push_updates(sys.stdin.buffer.read() if given is None else given)
        repository = repository or Path.cwd()
    output, status = report(chosen, repository or REPOSITORY, client or GitClient(), updates)
    for line in output:
        print(line, flush=True)
    return status


if __name__ == "__main__":
    run_main(lambda: main(sys.argv[1:]), errors="replace")
