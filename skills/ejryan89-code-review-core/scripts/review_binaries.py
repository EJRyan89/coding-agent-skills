"""Facts the pipeline can prove about each changed binary file the review does not read, for its reviewer to judge.

A reviewer cannot read such a file, but it can judge that the change adds it. `prepare` gives the role whose scope
holds the file these facts, each bounded: how the change touches it (`change_kind`, from its diff block), which build
or installer files of the head snapshot name it (`references`, from one `source-search` of its name), and, for one
the change adds, whether a commit of the pull request deleted it earlier (`checkout_deletions` on the checkout route,
`github_deletions` on the GitHub route). A question it could not answer is `unknown` with its reason, never a no. The
facts are evidence the reviewer weighs, never a verdict: they never remove a file from `coverage.unreviewed_files`,
and the reviewer, not the pipeline, raises any finding.
"""

from __future__ import annotations

import fnmatch
import re
import string
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Final, Literal, NamedTuple, NotRequired, TypedDict

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

from diff_paths import unquote
from git_client import GitClient, GitError, Runner, output_line, subprocess_runner
from github_client import GitHubError

# The build, project, and installer files a binary's reference is looked for in, as glob patterns over a file's name,
# matched ignoring case: a path such a file names is one the build or the installer uses.
BINARY_REFERENCE_GLOBS = (
    "*.csproj",
    "*.vbproj",
    "*.fsproj",
    "*.vcxproj",
    "*.props",
    "*.targets",
    "*.sln",
    "*.nuspec",
    "*.wxs",
    "*.wxi",
    "*.iss",
    "packages.config",
    "directory.build.*",
    "cmakelists.txt",
    "*.cmake",
    "makefile",
    "*.mk",
    "package.json",
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "manifest.in",
    "cargo.toml",
    "*.gradle",
    "*.gradle.kts",
    "pom.xml",
    "*.spec",
    "dockerfile",
)
# The key of the request's coverage that holds each unreviewed binary's facts, when a change has any.
BINARY_FACTS: Final = "binary_facts"
# The one line a finding on a binary the review cannot read may name, since its diff adds none.
BINARY_ANCHOR_LINE = 1
# How many binaries are given facts in one run, how many referencing files are named for one, and how many commits
# the GitHub route reads in one run; past them, a binary is listed with no facts, a reference is counted, and a
# deletion is unknown.
MAX_BINARY_FACTS = 20
MAX_REFERENCES_NAMED = 10
MAX_COMMIT_READS = 30
# Why an earlier deletion is unknown when GitHub's list of the pull request's commits lacks the reviewed head: GitHub
# lists them by the pull request's number, so after a force-push it lists the commits that replaced the reviewed ones.
HEAD_NOT_LISTED = "GitHub no longer lists the reviewed commit among the pull request's commits, as after a force-push"
# The characters an extended regular expression gives a meaning, each escaped in a file's name.
ERE_SPECIAL = re.compile(r"([.\[\]()*+?{}|^$\\])")
# One ASCII character no longer file name continues through, as a bracket expression `git grep -E` and `re` read alike:
# every one but a letter, a digit, a dot, an underscore, and a hyphen. Whether a space, a parenthesis, or another mark
# a file's name may hold is part of a longer one cannot be told from the line, so it is an edge, and the file is named.
# The bracket opens with ] and ends with [, where neither is read as syntax, and doubles the backslash for `re`.
EDGE = "[]" + re.sub(r"[-._\[\]\n]", "", string.punctuation + string.whitespace).replace("\\", r"\\") + "[]"
# What else stands right before a name: a file's byte order mark, a comment's opening, a character escaped in a URL, in
# MSBuild, or in JSON, and a batch parameter's folder, such as %~dp0, which ends in its own separator.
BEFORE_NAME = f"(^|{EDGE}|\ufeff|<!--|%[0-9A-Fa-f]{{2}}|\\\\u[0-9A-Fa-f]{{4}}|%~[A-Za-z]*[0-9])"
# What stands right after one: the dots that end a sentence, which Windows drops from a file's name, or a comment's end.
AFTER_NAME = rf"(-->|\.*({EDGE}|$))"


class SearchError(Exception):
    """A search for a binary's references that could not finish, with why: its references are then unknown."""


ChangeKind = Literal["added", "modified", "deleted", "renamed"]


class Deletion(NamedTuple):
    """Whether a commit of the pull request deleted a path: `yes` with that commit, `no`, or `unknown` with why."""

    state: Literal["yes", "no", "unknown"]
    detail: str


class DeletionFact(TypedDict):
    state: Literal["yes", "no", "unknown"]
    detail: str


class BinaryFacts(TypedDict):
    """One binary's facts. A deleted file has only its change; any other has its references, and an added one the
    answer to whether the branch deleted it earlier."""

    change: ChangeKind
    renamed_from: NotRequired[str]
    references: NotRequired[list[str]]
    references_unnamed: NotRequired[int]
    references_complete: NotRequired[bool]
    references_unknown: NotRequired[str]
    deleted_earlier: NotRequired[DeletionFact]


Search = Callable[[str], tuple[Sequence[tuple[str, str, str]], bool]]
Deletions = Callable[[list[str]], Mapping[str, Deletion]]


def change_kind(block: str) -> tuple[ChangeKind, str | None]:
    """How a file's diff block says the change touches it, and for a rename the path it had before."""
    renamed_from = None
    for line in block.split("\n"):
        if line.startswith("new file mode "):
            return "added", None
        if line.startswith("deleted file mode "):
            return "deleted", None
        if line.startswith("rename from "):
            renamed_from = unquote(line.removeprefix("rename from "))
    return ("renamed", renamed_from) if renamed_from is not None else ("modified", None)


def shows_no_line(block: str) -> bool:
    """Whether a file's diff block holds no hunk, so no comment can sit on a line of it, as every binary's holds none.
    A binary whose content does not change, only renamed or given another mode, has no line saying it is binary."""
    return not any(line.startswith("@@") for line in block.split("\n"))


def is_build_file(path: str, globs: Iterable[str] = ()) -> bool:
    """Whether the file at `path` is a build, project, or installer file, by its name: one BINARY_REFERENCE_GLOBS or
    the repository's own `globs` matches, ignoring case."""
    name = PurePosixPath(path).name.lower()
    return any(fnmatch.fnmatchcase(name, pattern.lower()) for pattern in (*BINARY_REFERENCE_GLOBS, *globs))


def case_forms(char: str) -> list[str]:
    """The characters a file's name may hold in place of `char` and still name the same file on Windows, which
    compares names ignoring case one character for one, by its upper-case table: `char`'s lower, upper, and title
    case, each when it is one character, and `char` itself, in that order. So ß is never SS, while ᾀ is ᾈ, its title
    case, as the table maps it. Every character the table equates with `char` is among them, and some it keeps apart,
    as S for the long s and I for the dotless i, which the table leaves as themselves: a form too many only names one
    more build file for the reviewer to read, while one too few would hide a file that names the binary."""
    forms = (char.lower(), char.upper(), char.title(), char)
    return list(dict.fromkeys(form for form in forms if len(form) == 1))


def search_pattern(path: str) -> str:
    """The extended regular expression that finds the file's name, its own characters only, in any line and in any
    case, as a build file written on Windows may name it: each character as one of its `case_forms`. A longer name that
    holds it, as MyApp.Core.dll and Core.dll.config hold Core.dll, is another file's, and so is one a character outside
    ASCII continues; a wildcard names a file only where it holds the whole name. Two ASCII forms are a bracket; any
    other form is matched whole in an alternation, since in the C locale `git grep` reads a bracket as a set of
    bytes."""
    parts = []
    for char in PurePosixPath(path).name:
        forms = case_forms(char)
        if len(forms) == 1:
            parts.append(ERE_SPECIAL.sub(r"\\\1", char))
        elif all(form.isascii() for form in forms):
            parts.append(f"[{''.join(forms)}]")
        else:
            parts.append(f"({'|'.join(forms)})")
    return BEFORE_NAME + "".join(parts) + AFTER_NAME


def references(
    matches: Iterable[tuple[str, str, str]], *, more: bool, globs: Iterable[str] = ()
) -> tuple[list[str], bool]:
    """The build or installer files among a search's matches, sorted, and whether the search saw every match: one cut
    at its limit may have missed a file, so it can never show that none names the binary."""
    globs = tuple(globs)
    return sorted({path for path, _, _ in matches if is_build_file(path, globs)}), not more


def gather(
    unreviewed: Mapping[str, str],
    blocks: Mapping[str, str],
    *,
    search: Search,
    deletions: Deletions,
    globs: Iterable[str] = (),
) -> dict[str, BinaryFacts | None]:
    """Each unreviewed binary's facts, by path in sorted order; None for one past MAX_BINARY_FACTS, which is listed with
    no facts. `blocks` holds each one's diff block, `search` runs one `source-search` over the head snapshot, raising
    SearchError when it cannot finish, `globs` adds the repository's own build files to the suite's, and `deletions`
    answers, for the added ones, whether a commit of the pull request deleted each earlier."""
    globs = tuple(globs)
    paths = sorted(unreviewed)
    facts: dict[str, BinaryFacts | None] = {}
    for path in paths[:MAX_BINARY_FACTS]:
        kind, renamed_from = change_kind(blocks.get(path, ""))
        entry: BinaryFacts = {"change": kind}
        if renamed_from is not None:
            entry["renamed_from"] = renamed_from
        if kind != "deleted":
            try:
                matches, more = search(search_pattern(path))
            except SearchError as exc:
                entry["references_unknown"] = str(exc)
            else:
                named, complete = references(matches, more=more, globs=globs)
                entry["references"] = named[:MAX_REFERENCES_NAMED]
                entry["references_unnamed"] = len(named[MAX_REFERENCES_NAMED:])
                entry["references_complete"] = complete
        facts[path] = entry
    added = {path: entry for path, entry in facts.items() if entry is not None and entry["change"] == "added"}
    if added:
        answers = deletions(list(added))
        for path, entry in added.items():
            answer = answers.get(path, Deletion("unknown", "not answered"))
            entry["deleted_earlier"] = {"state": answer.state, "detail": answer.detail}
    for path in paths[MAX_BINARY_FACTS:]:
        facts[path] = None
    return facts


def _unread_history(client: GitClient, checkout: Path) -> str | None:
    """Why the checkout's history cannot say what a pull request deleted, or None when git holds the whole of it. A
    shallow clone's stops at a commit git shows as if it had no parent, so a range read there leaves out a deletion
    below that commit, and counts as the pull request's own a commit it no longer sees the base reach."""
    try:
        answer = output_line(client.output(["rev-parse", "--is-shallow-repository"], directory=checkout))
    except GitError as exc:
        return str(exc)
    if answer == "true":
        return "the checkout is a shallow clone, whose history is cut short"
    # A git older than the option prints it back, and exits 0.
    return None if answer == "false" else f"git answered {answer!r} for whether the checkout is a shallow clone"


def checkout_deletions(
    checkout: Path, base: str, head: str, paths: Sequence[str], *, runner: Runner = subprocess_runner
) -> dict[str, Deletion]:
    """For each path, the latest commit between `base` and `head` in the checkout that deleted it, as the pull request's
    own commits are those `head` reaches and `base` does not. A merge that leaves out a file one of its parents holds
    deletes it. A range git cannot read is unknown, naming why, and so is every path in a checkout whose history is not
    whole. git runs through `runner`, which tests replace."""
    client = GitClient(runner)
    unread = _unread_history(client, checkout)
    if unread is not None:
        return {path: Deletion("unknown", unread) for path in paths}
    answers: dict[str, Deletion] = {}
    for path in paths:
        try:
            found = client.output(
                # log.showSignature would print a signature check's lines before the commit's name. Without the full
                # history, git follows only the parent a merge took the path from, so it never lists a deletion on
                # another; without sparse, it passes over a merge no parent in the range differs from, so it never
                # lists one that drops a file only the base's side held; and it compares a merge with its parents only
                # when told to, which also turns on the patch, whose text a converter the user configures would write.
                [
                    "log",
                    "--no-show-signature",
                    "--full-history",
                    "--sparse",
                    "--diff-merges=separate",
                    "--no-patch",
                    "--format=%H",
                    "--diff-filter=D",
                    "--no-renames",
                    "--no-follow",
                    f"{base}..{head}",
                    "--",
                    f":(literal){path}",
                ],
                directory=checkout,
            ).split("\n")
        except GitError as exc:
            answers[path] = Deletion("unknown", str(exc))
            continue
        answers[path] = Deletion("yes", found[0]) if found[0] else Deletion("no", "")
    return answers


def github_deletions(
    paths: Sequence[str],
    *,
    head: str,
    pull_commits: Callable[[], tuple[Mapping[str, bool], bool]],
    path_commits: Callable[[str], tuple[list[str], bool]],
    removed_in: Callable[[str], set[str]],
) -> dict[str, Deletion]:
    """For each path, the latest commit of the pull request that deleted it, from GitHub. `head` is the reviewed commit,
    `pull_commits` gives the pull request's commits, each with whether it is a merge, and whether that list is whole,
    `path_commits` the commits on the head that touched a path, newest first, and whether that list is whole, and
    `removed_in` the paths a commit deleted, a renamed file's old path among them. Only the pull request's own commits
    are read, at most MAX_COMMIT_READS in all; a read past them, a failed read, or a list GitHub cut answers unknown.
    With no deletion GitHub lists, so does a list of the pull request's commits that lacks `head`, since it is not the
    reviewed change's, and a pull request that holds a merge: GitHub follows only the parent a merge took the path
    from, and lists a merge's files against its first parent alone."""
    answers: dict[str, Deletion] = {}
    try:
        own, whole = pull_commits()
    except GitHubError as exc:
        return {path: Deletion("unknown", str(exc)) for path in paths}
    reads = 0
    for path in paths:
        try:
            listed, all_listed = path_commits(path)
            touched = [commit for commit in listed if commit in own]
            found = None
            unread = False
            for commit in touched:
                if reads >= MAX_COMMIT_READS:
                    unread = True
                    break
                reads += 1
                if path in removed_in(commit):
                    found = commit
                    break
        except GitHubError as exc:
            answers[path] = Deletion("unknown", str(exc))
            continue
        if found is not None:
            answers[path] = Deletion("yes", found)
        elif unread:
            answers[path] = Deletion("unknown", f"the review reads at most {MAX_COMMIT_READS} commits (cap)")
        elif not all_listed:
            answers[path] = Deletion("unknown", "GitHub lists only part of the commits that touched the file")
        elif not whole:
            answers[path] = Deletion("unknown", "GitHub lists only part of the pull request's commits")
        elif head not in own:
            answers[path] = Deletion("unknown", HEAD_NOT_LISTED)
        elif any(own.values()):
            answers[path] = Deletion(
                "unknown", "the pull request holds a merge commit, past which GitHub's list may leave a deletion out"
            )
        else:
            answers[path] = Deletion("no", "")
    return answers
