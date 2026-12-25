"""Coordinate parallel sessions: one hub checkout that stays on main, one worktree per task under .claude/worktrees.

Usage:
  python tools/worktrees.py new <kind> <name>   create .claude/worktrees/<kind>-<name> on branch <kind>/<name>
  python tools/worktrees.py list                one row per worktree: branch, state, ahead/behind main, dirt

new takes as the kind a pull request title type, which the title check then holds the branch's pull request to, or inv
for an investigation, and refuses any other kind with the list of those it takes, exiting 1.

Exit status:
  0  the worktree was created or the list printed
  1  an ERROR: line, such as a kind new refuses, or a last line FAILED <reason>
  2  a usage error
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import re
from dataclasses import dataclass

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import file_presence
import git_worktrees
from flat_text import flat_text, reason_line
from git_client import GitClient, GitError, GitResult, failure_message, output_line, output_lines

from deployer import platform_support

MAIN = "main"
# Where Claude Code's EnterWorktree and the desktop app create session worktrees; ignored by the hub's .gitignore.
WORKTREES = Path(".claude") / "worktrees"
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]*$")
# The pull request title types. A branch whose kind is one of them holds its pull request's title to that type, which
# validation's title check reads from here.
TITLE_TYPES = ("feat", "fix", "docs", "test", "refactor", "chore", "ci", "build")
# The kinds new accepts: a title type, or an investigation's, which may produce no commits and so no pull request.
INVESTIGATION = "inv"
KINDS = (*TITLE_TYPES, INVESTIGATION)
# What list shows for an ahead or behind count git could not take.
UNKNOWN = "?"


GIT_STATUS_ALLOWED = {
    "checkout_of": (
        "reports git's reason to the user: a failure below a checkout raises naming git's stderr, and outside every "
        "checkout git has no repository to read"
    ),
    "new": (
        "fails closed: a check-ignore git cannot answer refuses the worktree, and a worktree add git refuses raises "
        "naming git's stderr"
    ),
    "row": "a count git cannot take is shown as unknown, never as a branch with commits of its own",
}


class UsageError(Exception):
    pass


# The one git this tool runs: ejryan89-skill-core's client, which starts git at the path the locator finds on this
# process's PATH, never by its bare name, which Windows looks up in the working directory first; without git's
# repository-selecting variables, which would point it at another repository, index, or object store than the
# checkout's own; with no prompt; and within the client's own time limit.
CLIENT = GitClient()


def git(cwd: Path, *arguments: str) -> GitResult:
    """Runs git on the checkout at cwd through CLIENT, within the client's own time limit.

    Raises GitError when git is missing, cannot start, or does not finish in time. new and list end with an ERROR line
    when it fails the lookup of the checkout that holds the working directory, and with a FAILED line when a later git
    call fails.
    """
    return CLIENT.run(arguments, directory=cwd)


def same_path(left: Path, right: Path) -> bool:
    return platform_support.path_key(left) == platform_support.path_key(right)


@dataclass(frozen=True)
class Checkout:
    toplevel: Path
    hub: Path

    @property
    def is_hub(self) -> bool:
        return same_path(self.toplevel, self.hub)


def checkout_of(path: Path) -> Checkout | None:
    """The worktree containing path, and the hub that owns it; None outside a non-bare repository, and inside a git
    directory, where git has no work tree to show.

    Raises GitError when git answers nonzero for a directory below a checkout, one that a `.git` beside it or above
    it marks, outside any git directory: a checkout git cannot read, as one it refuses to trust, is not one outside
    every repository. Raises it too when git succeeds with an answer that is not the two lines asked for, as one whose
    path holds a newline gives on Linux."""
    directory = existing_directory(path)
    if directory is None:
        return None
    result = git(directory, "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir")
    lines = output_lines(result.stdout)
    if result.returncode != 0 and below_a_checkout(directory):
        said = reason_line(result.stderr) or f"git rev-parse exited with {result.returncode}"
        raise GitError(f"git could not read the checkout at {directory}: {said}", returncode=result.returncode)
    if result.returncode != 0:
        return None
    if len(lines) != 2:
        raise GitError(f"git rev-parse answered {len(lines)} lines for the checkout at {directory}, not two")
    common = Path(lines[1])
    if platform_support.name_key(common.name, common.parent) != ".git":
        return None
    return Checkout(Path(lines[0]), common.parent)


def is_folder(path: Path) -> bool:
    """Whether a folder is at path, through links: False for nothing there or something else. A path whose stat fails
    raises GitError naming the stat's error, so a place that cannot be looked at is a place git cannot read, never one
    that is not there."""
    try:
        return file_presence.is_directory(path, other_is_absent=True)
    except OSError as exc:
        raise GitError(f"could not look at {path}: {exc}") from exc


def existing_directory(path: Path) -> Path | None:
    """path, or the nearest directory above it that exists, where git is started to look it up; None when none does.
    A directory whose stat fails raises GitError, as is_folder does, rather than being passed over for the one above
    it."""
    directory = path
    while not is_folder(directory):
        if directory.parent == directory:
            return None
        directory = directory.parent
    return directory


def below_a_checkout(directory: Path) -> bool:
    """Whether a `.git` in directory or above it marks it as part of a checkout, outside any git directory, where git
    has no work tree to show. A `.git` that is a link to nothing is no mark, since git reads nothing through it, and a
    `.git` whose stat fails raises GitError naming the stat's error, never reads as no mark."""
    absolute = directory.absolute()
    if any(platform_support.name_key(folder.name, folder.parent) == ".git" for folder in (absolute, *absolute.parents)):
        return False
    try:
        return any(file_presence.is_there(folder / ".git") for folder in (absolute, *absolute.parents))
    except OSError as exc:
        raise GitError(f"could not tell whether a .git marks {directory} as a checkout: {exc}") from exc


# ---------------------------------------------------------------------------------------------------------------
# Subcommands


def current_hub() -> Path:
    """The hub of the checkout holding the working directory. A checkout git cannot read, of any kind of GitError, is an
    unknown place, refused naming git's reason, never read as no checkout."""
    directory = Path.cwd()
    try:
        checkout = checkout_of(directory)
    except GitError as exc:
        raise UsageError(flat_text(f"git could not tell which checkout holds {directory}: {exc}")) from exc
    if checkout is None:
        raise UsageError("Run this inside the repository or one of its worktrees.")
    return checkout.hub


def new(kind: str, name: str) -> int:
    if kind not in KINDS:
        raise UsageError(
            f"The kind '{kind}' must be one of {', '.join(KINDS)}: a pull request title type, or {INVESTIGATION}."
        )
    if not SLUG.fullmatch(name):
        raise UsageError(f"The name '{name}' must be lowercase letters, digits, and hyphens.")
    hub = current_hub()
    branch = f"{kind}/{name}"
    path = hub / WORKTREES / f"{kind}-{name}"
    if CLIENT.quiet_output(["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"], directory=hub) is not None:
        raise UsageError(f"Branch {branch} already exists.")
    if file_presence.is_occupied(path):
        raise UsageError(f"{platform_support.normalize(path)} already exists.")
    ignored = ["check-ignore", "-q", "--no-index", str(path)]
    checked = git(hub, *ignored)
    # check-ignore exits 1 for a path no rule ignores, and 128 when git itself could not answer.
    if checked.returncode == 1:
        raise UsageError(f"{WORKTREES.as_posix()}/ must be ignored in the hub's .gitignore before it holds worktrees.")
    if checked.returncode != 0:
        reason = flat_text(failure_message(ignored, checked))
        raise UsageError(f"git could not tell whether {WORKTREES.as_posix()}/ is ignored: {reason}")
    adding = ["worktree", "add", "--no-track", "-b", branch, str(path), MAIN]
    result = git(hub, *adding)
    if result.returncode != 0:
        raise UsageError(flat_text(failure_message(adding, result)))
    print(f"Created {platform_support.normalize(path)} on {branch} from {MAIN}.")
    print("Enter it before editing (Claude Code: EnterWorktree with this path).")
    return 0


@dataclass(frozen=True)
class Row:
    branch: str
    state: str
    ahead: str
    behind: str
    dirty: str
    path: str


def row(hub: Path, tree: git_worktrees.Worktree) -> Row:
    path = Path(tree.path)
    branch = tree.branch or "(detached)"
    shown = platform_support.normalize(path)
    # A path whose stat fails raises, and a file in the worktree's place is not a folder, never reported as missing; a
    # link to nothing is missing, since nothing can be read through it.
    if not file_presence.is_directory(path, other_is_absent=True):
        state = "not a folder" if file_presence.is_there(path) else "missing"
        return Row(branch, state, "-", "-", "-", shown)
    counted = git(hub, "rev-list", "--left-right", "--count", f"{MAIN}...{tree.head or 'HEAD'}")
    counts = output_line(counted.stdout).split("\t")
    # A count git could not take is unknown, never read as a branch with commits of its own.
    known = counted.returncode == 0 and len(counts) == 2 and all(count.isdigit() for count in counts)
    behind, ahead = counts if known else (UNKNOWN, UNKNOWN)
    try:
        dirty = git_worktrees.changed_paths(CLIENT, path)
    except GitError as exc:
        if not exc.answered:
            raise
        # Git ran and could not read the checkout, as when its .git file names a folder that is gone.
        return Row(branch, "unreadable", ahead, behind, "-", shown)
    if same_path(path, hub):
        problems = [*(["off main"] if branch != MAIN else []), *(["dirty"] if dirty else [])]
        state = " · ".join(["hub", *problems])
    else:
        state = "unknown" if not known else "no commits" if ahead == "0" else "in progress"
    return Row(branch, state, ahead, behind, str(dirty), shown)


def list_worktrees() -> int:
    hub = current_hub()
    rows = [
        Row("BRANCH", "STATE", "AHEAD", "BEHIND", "DIRTY", "PATH"),
        *(row(hub, t) for t in git_worktrees.list_worktrees(CLIENT, hub)),
    ]
    table = [(r.branch, r.state, r.ahead, r.behind, r.dirty) for r in rows]
    widths = [max(len(cell) for cell in column) for column in zip(*table, strict=True)]
    for r, cells in zip(rows, table, strict=True):
        print("  ".join(cell.ljust(width) for cell, width in zip(cells, widths, strict=True)) + "  " + r.path)
    return 0


def main(arguments: list[str]) -> int:
    # The docstring's summary line ends at its first LF, the only break this file's own text holds.
    parser = argparse.ArgumentParser(prog="worktrees.py", description=__doc__.partition("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("new", help="create a worktree for a task under .claude/worktrees")
    create.add_argument("kind", help=f"branch prefix: {', '.join(KINDS)}")
    create.add_argument("name", help="task name")
    commands.add_parser("list", help="survey every worktree of this repository")
    options = parser.parse_args(arguments)
    try:
        if options.command == "new":
            return new(options.kind, options.name)
        return list_worktrees()
    except UsageError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    run_main(lambda: main(sys.argv[1:]), errors="backslashreplace")
