"""Deterministic repository cleanup steps, so the agent only relays results and asks the user's confirmations.

    sweep         find the repositories to clean, then sync, plan, and apply every one at once, printing only what
                  needs the agent: decisions, failures, and summaries; plans go to a new temporary directory by
                  default, or with --record to the directory an earlier sweep printed and recorded its repositories
                  in
    delete-local  delete local-only branches the user chose to delete, with the clean worktree a branch offered with
                  its path is checked out in
    force-delete  force-delete branches reported UNMERGED, after the user confirmed
    remove-directory
                  remove detached worktrees reported CONFIRM_DETACHED and delete directories reported ORPHAN, after
                  the user confirmed
    report        print, from the directory a sweep printed and recorded its repositories in, each repository's
                  current summary, how its main worktree now differs from a clean checkout of its default branch at
                  origin's (hub_state.py in ejryan89-skill-core), and the closing count of the repositories processed
                  and skipped, naming the dirty repositories the user aborted

Every command reads a plan or sweep record only when its bytes match the seal this script wrote when it last saved
one at that path, and refuses a plan with a field missing or not of the kind a sweep writes. delete-local,
force-delete, and remove-directory also refuse a plan whose repository root is no longer a Git repository or whose
worktree areas are not the ones a sweep derives from it, so they delete only what a sweep offered.

Every command prints one tab-separated fact per line. A confirmation prints `ALREADY_DELETED <branch>` or
`ALREADY_REMOVED <path>` for what is gone, whoever removed it, never PRESERVED, which names what stays, such as the
branch whose worktree is gone. A sweep leaves both lines out, since nothing is left to do for what is gone.

Exit status:
  0  every repository was cleaned, or every confirmed deletion ran, was done already, was a branch Git calls
     unmerged, which stays and is reported UNMERGED to confirm with force-delete, or was preserved because what it
     named changed since the plan: it moved, its worktree is gone, its commit left the default and remote branches,
     or a directory no longer holds what the sweep offered; or report printed its summaries, its MAIN_DIFFERS lines,
     and its closing count
  1  something needs the agent: a repository that stopped (DIRTY_MAIN, FETCH_FAILED) or was skipped with an ERROR
     line, a branch or path confirmed that the plan never offered, a deletion or removal Git refused, a deleted
     branch's settings Git could not remove, a confirmed worktree removal that did not happen because what the
     worktree holds kept it, a directory whose deletion failed, that is a file now or cannot be examined, that no
     longer resolves inside its area, whose area is itself a repository or a worktree or cannot be told to be
     neither, that is part of the repository itself, in which Git now tracks a file, or that cannot be compared with
     what the sweep offered, or a last line FAILED <reason> when the command could not run at all, report's only
     failure
  2  a usage error
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import dataclasses
import hashlib
import json
import os
import tempfile
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, TypeVar

import bounded_process
import cleanup_policy
import file_presence
import git_client
import git_worktrees
import hub_state
import json_reader
import pr_status
import private_folder
from atomic_file import replace_bytes, replace_text
from cleanup_policy import Policy, Regenerable
from double_quotes import pass_back_refusal
from flat_text import flat_text, reason_line, single_line
from folder_walk import is_ds_store_entry
from git_client import GitClient, GitResult
from git_worktrees import Distance, Worktree
from github_client import GitHubClient, GitHubError, replace_undecodable, subprocess_runner
from github_client import Runner as GhRunner
from github_remote import SeveralUrls, remote_repository
from link_probe import is_link_or_junction, is_plain_directory, is_plain_file
from name_lists import COUNT_START, listed_name, quoted
from path_containment import overlaps, refused_in, relative_within, within
from path_keys import name_key, name_matches, path_key
from process_exit import stated_exit
from skill_roots import skills_directory_holding
from tree_removal import remove_tree
from typed_fields import FieldError, FieldReader, describe

# Type variables, since an entry point compiles on the oldest grammar it refuses, which has no type parameters.
T = TypeVar("T")

PLAN_SCHEMA_VERSION = 1
# Where each plan's and sweep record's seal lives: the SHA-256 of its bytes as this script last saved them, in a file
# named by the SHA-256 of its resolved path. Every command reads a plan or record only when its bytes match its seal, so
# what the confirmation commands may delete is what a sweep offered and the later commands recorded: a file the caller
# names that this script never saved there has no seal, and one changed since it saved it no longer matches. The seals
# lie outside every plans directory, so no directory a plan sits in carries a seal for it: a sweep's plans go to a new
# directory mkdtemp makes, or one a sweep made and recorded, and save_plan refuses a path inside this folder. The
# folder is the user's own, named with their user id in the runtime directory XDG_RUNTIME_DIR names, or else in the
# temporary directory, which is the shared /tmp on Linux with TMPDIR unset, and every seal is read and written only
# once private_folder.ensure has found it a folder only the user owns and can write, so no other account can empty it
# or fill it. A confirmation run from a session whose XDG_RUNTIME_DIR differs from the sweep's looks in another folder,
# so the refusal of a plan with no seal names the folder it looked in.
SEALS_NAME = "repo-cleanup-seals"
# The seals folder to use instead of the user's own, as a test sets it; None, the default, is the user's own, which
# seals_location looks up at each use, never at import, so a temporary directory that cannot be found fails the
# command that needs it with its FAILED line, inside run_main, rather than every command, --help included, in a
# traceback.
SEALS: Path | None = None
OWNER_ONLY_ALLOWED = {
    "save_plan": "writes a plan holding a branch name git gave as bytes that are not UTF-8 as its surrogate escapes, "
    "as its JSON_WRITE_ALLOWED entry states",
}
PRINT_ALLOWED = {
    "print_line": "prints a line fields_line built, whose every field one_line flattened; a single_line pass over the "
    "whole line would make the tabs between its fields spaces",
}
JSON_WRITE_ALLOWED = {
    "save_plan": "a plan or a sweep record holds a branch name git gave as bytes that are not UTF-8 as its surrogate "
    "escapes, which json_writer refuses and parse_saved, the one reader of both, restores, so the later commands name "
    "the branch git knows"
}
# The fields a plan holds, as build_plan writes them, and those a plan built outside a sweep, or a command that never
# stopped, leaves out: the sync a sweep adds, and the STOP_MARKERS of a run that failed partway.
PLAN_FIELDS = (
    "schema_version",
    "repo_root",
    "repo_name",
    "worktree_area",
    "orphan_areas",
    "default",
    "branches",
    "worktrees",
    "fastforward",
    "fastforward_skipped",
    "diverged",
    "policy",
    "applied",
    "events",
)
# Why a run on the plan stopped partway: the apply, which runs once, so its stop stays; and the latest confirmation
# (delete-local, force-delete, remove-directory), whose stop the next one that completes clears.
APPLY_STOP = "stopped"
CONFIRMATION_STOP = "confirmation_stopped"
STOP_MARKERS = (APPLY_STOP, CONFIRMATION_STOP)
# The offered branches and paths a confirmation tried and did not carry out, as when Git refused, until one does.
CONFIRMATION_REFUSED = "confirmation_refused"
# The tree_digest of each directory reported ORPHAN, by its path, as it was when the sweep offered it.
ORPHAN_DIGESTS = "orphan_digests"
OPTIONAL_PLAN_FIELDS = ("sync", *STOP_MARKERS, CONFIRMATION_REFUSED, ORPHAN_DIGESTS)
# How many fields after its kind each event a plan records carries, at least and at most.
EVENT_FIELDS = {
    "DELETED": (1, 1),
    "ALREADY_DELETED": (1, 1),
    "ALREADY_REMOVED": (1, 1),
    "PRESERVED": (2, 2),
    "UNMERGED": (2, 2),
    "CONFIRM_LOCAL": (1, 2),
    "CONFIRM_DETACHED": (2, 2),
    "ORPHAN": (1, 1),
    "REMOVED": (2, 3),
    "DELETED_DIR": (1, 1),
    "PRUNED_DIR": (1, 1),
    "FF": (2, 2),
    "DIVERGED": (3, 3),
}
STALE_STATES = ("MERGED", "CLOSED")
# What a worktree's own Git directory holds while an operation is under way, with the operation's name. Removing the
# worktree deletes that directory and the operation with it.
OPERATION_MARKERS = (
    ("BISECT_START", "a bisect"),
    ("BISECT_LOG", "a bisect"),
    ("rebase-merge", "a rebase"),
    ("rebase-apply", "a rebase or git am"),
    ("MERGE_HEAD", "a merge"),
    ("CHERRY_PICK_HEAD", "a cherry-pick"),
    ("REVERT_HEAD", "a revert"),
    ("sequencer", "a cherry-pick or revert sequence"),
)
# The refs only one worktree sees, which its removal deletes with it.
WORKTREE_REFS = ("refs/worktree/", "refs/bisect/", "refs/rewritten/")
# The index tags `git ls-files -v` gives a file whose skip-worktree bit is set; assume-unchanged ones are lower case.
SKIP_WORKTREE_TAG = "S"
# File modes whose content `git hash-object` reads from the file itself.
REGULAR_MODES = ("100644", "100755")
# How many paths the reason a worktree was kept names before it counts the rest, so a worktree full of them does not
# flood the line. What a removal deleted is named in full, since nothing else records it.
NAMED_PATHS = 5
# git worktree remove checks for changes with a status of its own, which reads status.showUntrackedFiles, so it is
# named as git_worktrees.STATUS_ARGUMENTS names the untracked-files mode of every reading of a worktree's changes.
SHOW_UNTRACKED = ("-c", "status.showUntrackedFiles=normal")
KEPT_STATES = {"OPEN": "pr-open", "UNMATCHED": "pr-unmatched", "UNKNOWN": "pr-unknown"}
# The step that lets a later sweep compare what a shallow clone's cut history leaves open.
UNSHALLOW = "run git fetch --unshallow, then sweep again"
WORKTREE_AREA = "Worktrees"
# Every fetched branch of every remote, as `reachable` reads a ref ending in `/`.
REMOTE_REFS = "refs/remotes/"
# Every ref that keeps a commit for the user: each branch, each fetched branch, and each tag.
KEEPING_REFS = ("refs/heads/", REMOTE_REFS, "refs/tags/")
# The names a folder that is itself a Git directory, a bare repository's, holds together, by which Git knows one.
GIT_DIRECTORY_NAMES = ("HEAD", "objects", "refs")
# What a refusal of a plan's state tells the agent to do: the command that makes and applies plans.
SWEEP_AGAIN = "run the sweep again for a new plan"
# What a refusal of the seals folder asks of the user.
SEALS_REMEDY = (
    "make it a folder only you own and can write, where only root or you can rename it or any folder above it, or run "
    "from a session whose XDG_RUNTIME_DIR names such a folder, or whose TMPDIR does whenever XDG_RUNTIME_DIR is unset "
    "or not followed, then run the sweep again"
)
# Where Claude Code, and many repositories' own worktree tools, put a repository's worktrees. With
# WORKTREE_AREA/<repository name>, the folders a sweep searches for directories a worktree removal left behind.
REPOSITORY_AREA = (".claude", "worktrees")
# What a clean linked worktree becomes, by its branch's planned action: removed, offered, or else kept.
WORKTREE_ACTIONS = {"remove-worktree": "remove", "remove-worktree-ask": "remove", "ask-remove-worktree": "ask"}
SUMMARY_WIDTH = 25
# The file in a sweep's plans directory naming each repository a sweep there reported, its state, and its plan file,
# so the report covers every repository, those no plan was made for included. No plan file is named like it: plan
# files end in .json.
SWEEP_RECORD = "sweep.record"
RECORD_SCHEMA_VERSION = 1
# The configured values a plan records its policy by, in the order Policy.given holds them, each named as the argument
# of cleanup_policy.configured that takes it.
POLICY_FIELDS = ("regenerable", "protected", "regenerable_files")
# A repository's lines the record keeps when no plan holds its summary: what the report repeats for it.
RECORDED_KINDS = ("SUMMARY", "ERROR", "CHECKOUT", "FF_DEFAULT")
SWEEP_STATES = ("cleaned", "quiet", "dirty", "fetch-failed", "error", "git-failed")
FAILED_STATES = ("error", "git-failed")
# Repositories a sweep cleans at once: fetches and gh queries are network-bound, and four stays clear of GitHub's
# secondary rate limits.
SWEEP_WORKERS = 4
# The lines a sweep passes on: what the agent must act on or report. Everything else is in the summary.
SWEEP_KINDS = {
    "DIRTY_MAIN",
    "FETCH_FAILED",
    "ERROR",
    "CONFIRM_LOCAL",
    "UNMERGED",
    "CONFIRM_DETACHED",
    "ORPHAN",
    "SUMMARY",
}
# What sync did to the default branch, passed on only for a repository with no plan summary to carry it.
SYNC_KINDS = {"CHECKOUT": {"switched"}, "FF_DEFAULT": {"forwarded", "skipped", "diverged", "failed"}}
# Why the GitHub CLI cannot reach github.com, by GitHubError.kind; other kinds are named as they are.
ACCESS_FAILURES = {
    "prerequisite": "GitHub CLI not installed",
    "network": "cannot reach github.com",
    "timeout": "github.com did not answer",
    "rate_limit": "GitHub's rate limit refused the GitHub CLI",
}


GIT_STATUS_ALLOWED = {
    "reason": (
        "reports git's reason to the user: it is the one place a failed command's stderr becomes the reason a line "
        "gives"
    ),
    "git_output": "fails closed: any failure raises a CleanupError naming git's reason",
    "refresh_origin_head": (
        "reports git's reason to the user: a set-head git refuses is the reason the default branch note gives"
    ),
    "fast_forward": "reports git's reason to the user: a fast-forward git refuses is the reason its line gives",
    "sync": "reports git's reason to the user: a failed fetch is a FETCH_FAILED line naming git's stderr",
    "switch_to_default": (
        "reports git's reason to the user: a failed switch is a CHECKOUT failed line naming git's stderr"
    ),
    "delete_branch": (
        "fails closed: a branch git will not say is unused, or whose deletion at its proven commit git refuses, is "
        "kept, PRESERVED as moved when its tip is another and with git's stderr otherwise, unless it is gone, which is "
        "reported ALREADY_DELETED"
    ),
    "remove_checkout": (
        "reports git's reason to the user: a worktree git will not remove is kept, with git's stderr, unless it is "
        "gone, which is reported ALREADY_REMOVED"
    ),
    "tracked_reason": "fails closed: a listing git cannot give keeps the folder, naming git's reason",
}


PRESENCE_ALLOWED = {
    "prune_empty_parents": (
        "a parent it cannot stat is passed over for the one above, whose rmdir removes only an empty folder, so a "
        "failed stat never removes anything"
    ),
}
OPTION_DEFAULT_ALLOWED = {
    "--regenerable": "an empty list adds nothing to the shipped list, the same as the option left out; SKILL.md's "
    "rendered --regenerable passes one when its optional variable REPO_CLEANUP_REGENERABLE is answered empty",
    "--regenerable-files": "an empty list adds nothing to the shipped list, the same as the option left out; "
    "SKILL.md's rendered --regenerable-files passes one when its optional variable REPO_CLEANUP_REGENERABLE_FILES is "
    "answered empty",
    "--protected": "an empty list adds nothing to the shipped list, the same as the option left out; SKILL.md's "
    "rendered --protected passes one when its optional variable REPO_CLEANUP_PROTECTED is answered empty",
}


class CleanupError(Exception):
    """An expected problem with one repository: report it and skip the repository."""


class GitUnavailable(Exception):
    """Git itself could not run: report it and skip the repository."""


def file_transport_runner(command: Sequence[str], timeout: float) -> GitResult:
    """Run git with its file transport allowed, and no other, whatever the user's settings or environment allow."""
    # GIT_ALLOW_PROTOCOL outranks every protocol setting, so an exported one is answered only by setting it.
    environment = {**bounded_process.non_interactive_environment(), "GIT_ALLOW_PROTOCOL": "file"}
    return git_client.subprocess_runner(command, timeout, env=environment)


@dataclass
class Services:
    """External effects, replaceable in tests. `file_git` runs git with its file transport allowed."""

    git: GitClient = dataclasses.field(default_factory=GitClient)
    gh: GhRunner = subprocess_runner
    file_git: GitClient = dataclasses.field(default_factory=lambda: GitClient(file_transport_runner))


# Output ---------------------------------------------------------------------------------------------------------


def one_line(value: Any) -> str:
    """`value` on one line, as `single_line` keeps it, with each byte Git gave that is not UTF-8, such as in a branch
    name, as U+FFFD."""
    return single_line(replace_undecodable(str(value))[0])


_capture = threading.local()


def fields_line(kind: str, *fields: Any) -> str:
    """`kind`, then each field as `one_line` gives it, or `-` for an empty one, joined by tabs: one fact on one line."""
    return "\t".join([kind, *(one_line(field) if str(field).strip() else "-" for field in fields)])


def print_line(line: str) -> None:
    """Print a line `fields_line` built, now or in a sweep record a later command reads."""
    print(line)


def emit(kind: str, *fields: Any) -> None:
    line = fields_line(kind, *fields)
    captured = getattr(_capture, "lines", None)
    if captured is None:
        print_line(line)
    else:
        captured.append(line)  # a sweep worker: printed with its repository once every repository is done


def reason(result: GitResult, said: str | None = None) -> str:
    """Why git failed, on one bounded line: `said`, the part of its text a caller picked, or all of it, or its exit
    status when that is blank."""
    text = (result.stderr or result.stdout or "") if said is None else said
    return reason_line(replace_undecodable(text)[0]) or f"exit status {stated_exit(result.returncode)}"


# Git ------------------------------------------------------------------------------------------------------------


def git(services: Services, directory: str | Path, *arguments: str, input_bytes: bytes | None = None) -> GitResult:
    try:
        return services.git.run(["--no-optional-locks", *arguments], directory=directory, input_bytes=input_bytes)
    except git_client.GitError as exc:
        raise GitUnavailable(f"could not run git: {exc}") from exc


def git_output(services: Services, directory: str | Path, *arguments: str, input_bytes: bytes | None = None) -> str:
    result = git(services, directory, *arguments, input_bytes=input_bytes)
    if result.returncode != 0:
        raise CleanupError(f"{git_client.command_name(arguments)} failed in {directory}: {reason(result)}")
    return result.stdout


def git_failure(root: str | Path, command: str, exc: git_client.GitError) -> GitUnavailable | CleanupError:
    """GitUnavailable when git could not run or finish, else a CleanupError naming git's reason."""
    if not exc.answered:
        return GitUnavailable(f"could not run git: {exc}")
    return CleanupError(f"{command} failed in {root}: {one_line(str(exc)).strip()}")


def quiet(services: Services, root: str | Path, *arguments: str) -> str | None:
    """The stdout of a git command run with `--quiet`, or None when git answers that what it reads is not there; any
    other failure raises, so a broken ref or an unreadable repository is never taken for one that is absent."""
    try:
        return services.git.quiet_output(["--no-optional-locks", *arguments], directory=root)
    except git_client.GitError as exc:
        raise git_failure(root, git_client.command_name(arguments), exc) from exc


def resolve(services: Services, root: str | Path, ref: str) -> str | None:
    """The commit the ref whose full name is `ref` names, read by that name alone (`GitClient.ref_commit`), or None
    when git holds no ref of exactly that name, so a lookalike such as a tag named `refs/heads/main` never stands in
    for an absent `main`. A git failure raises, labelled as the lookup of `ref`."""
    try:
        return services.git.ref_commit(ref, directory=root)
    except git_client.GitError as exc:
        raise git_failure(root, f"git lookup of {ref}", exc) from exc


def branch_tip(services: Services, root: str | Path, branch: str) -> str | None:
    return resolve(services, root, f"refs/heads/{branch}")


def default_refs(default: str) -> tuple[str, str]:
    """The local and the fetched default branch, either of which proves a commit landed."""
    return f"refs/heads/{default}", f"refs/remotes/origin/{default}"


def reachable(services: Services, root: str | Path, sha: str, *refs: str) -> bool:
    """Whether one of `refs` contains `sha`; a ref ending in `/`, as `REMOTE_REFS` does, names every ref below it, and
    any other names itself alone. git's pattern `refs/heads/main` also matches `refs/heads/main/x`, which can stand
    only where `main` is absent, so each name git lists is matched here exactly. A git failure raises, so a commit git
    cannot test is never taken for one no ref contains."""
    listed = git_output(services, root, "for-each-ref", f"--contains={sha}", "--format=%(refname)", *refs)
    exact = {ref for ref in refs if not ref.endswith("/")}
    below = tuple(ref for ref in refs if ref.endswith("/"))
    return any(name in exact or name.startswith(below) for name in git_client.output_lines(listed))


def unheld(services: Services, root: str | Path, commit: str) -> bool:
    """Whether no branch, fetched branch, or tag holds `commit`, so only the HEAD detached at it names it; False for
    the zeros git lists for a HEAD that names no commit. A git failure raises."""
    return bool(commit.strip("0")) and not reachable(services, root, commit, *KEEPING_REFS)


def read_worktree(  # noqa: UP047 - an entry point compiles as the oldest grammar it refuses
    services: Services, directory: str | Path, subcommand: str, reader: Callable[..., T], *options: str
) -> T:
    """What ejryan89-skill-core's `reader` reads of the checkout at `directory` through `git <subcommand>`, a git that
    could not run raised as GitUnavailable and one that failed as CleanupError, as every other git call here raises
    them."""
    try:
        return reader(services.git, directory, *options)
    except git_client.GitError as exc:
        if not exc.answered:
            raise GitUnavailable(f"could not run git: {exc}") from exc
        raise CleanupError(f"git {subcommand} failed in {directory}: {one_line(exc).strip()}") from exc


def list_worktrees(services: Services, root: str | Path) -> list[Worktree]:
    """Every worktree of the repository; the first is the main worktree."""
    return read_worktree(services, root, "worktree", git_worktrees.list_worktrees)


def distance(services: Services, root: str | Path, local: str, upstream: str) -> Distance:
    return read_worktree(services, root, "rev-list", git_worktrees.distance, local, upstream)


def checkouts(services: Services, root: str | Path) -> dict[str, Worktree]:
    return {tree.branch: tree for tree in list_worktrees(services, root) if tree.branch}


def same_path(first: str, second: str) -> bool:
    # Lexical: Path.absolute keeps ".." and Path.resolve follows junctions, which would change what matches.
    return path_key(first) == path_key(second)


def dirty_count(services: Services, directory: str | Path) -> int:
    """Number of changed or untracked paths, a rename or copy counted once."""
    return read_worktree(services, directory, "status", git_worktrees.changed_paths)


def uncommitted(services: Services, path: str) -> str:
    """Why a fast-forward must leave the worktree at `path` alone, or an empty string when it has no changes."""
    try:
        count = dirty_count(services, path)
    except CleanupError as exc:
        return str(exc)
    return f"worktree {path} has {count} uncommitted change{'' if count == 1 else 's'}" if count else ""


def name_with_owner(services: Services, root: str | Path) -> str | None:
    """owner/name of the GitHub repository git fetches origin from, as `remote_repository` reads it, whose pull requests
    decide which branches are deleted; None when origin has no URL or names no GitHub repository. An origin with more
    than one URL raises, and so does any git failure."""
    try:
        return remote_repository(services.git, root).repository
    except SeveralUrls as exc:
        raise CleanupError(str(exc)) from exc
    except git_client.GitError as exc:
        raise git_failure(root, "reading origin's URL", exc) from exc


# Branches and worktrees -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class DefaultBranch:
    """The branch a sweep treats as the default, and `note`, what was done about a dangling origin/HEAD to find it:
    empty when origin/HEAD named a branch origin has, or was unset."""

    name: str
    note: str = ""


def origin_has(services: Services, root: str | Path, name: str) -> bool:
    return quiet(services, root, "show-ref", "--verify", "--quiet", f"refs/remotes/origin/{name}") is not None


def origin_head(services: Services, root: str | Path) -> str | None:
    """The branch refs/remotes/origin/HEAD names, whether or not origin has it, or None when it is unset."""
    head = quiet(services, root, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD")
    target = git_client.output_line(head or "")
    name = target.removeprefix("refs/remotes/origin/")
    return name if name and name != target else None


def refresh_origin_head(services: Services, root: str | Path) -> tuple[str | None, str]:
    """Point origin/HEAD at the branch origin names as its default now, as `git remote set-head origin --auto` does.

    The branch it now names, or None with the reason: origin could not be reached, did not name a default branch, or
    named one the fetch did not bring. The command asks the remote within the time limit the fetch has.
    """
    result = git(services, root, "remote", "set-head", "origin", "--auto")
    if result.returncode != 0:
        first = next((line for line in git_client.output_lines(result.stderr or result.stdout) if line.strip()), "")
        return None, reason(result, first)
    name = origin_head(services, root)
    if name is None or not origin_has(services, root, name):
        return None, "origin/HEAD still names no branch origin has"
    return name, ""


def current_branch(services: Services, root: str | Path) -> str:
    """The branch HEAD is on, named from its full ref, which --short would give as heads/<branch> beside a tag of the
    same name; a ref that is no branch by its full name; or a detached HEAD."""
    head = git_client.output_line(quiet(services, root, "symbolic-ref", "--quiet", "HEAD") or "")
    return head.removeprefix("refs/heads/") or "a detached HEAD"


def default_branch(services: Services, root: str | Path) -> DefaultBranch:
    """The branch origin/HEAD names when origin has it, else main or master when origin has it.

    A dangling origin/HEAD, one naming a branch origin no longer has, is never followed, since a sweep switches the
    repository to the branch this returns: origin renamed its default branch after the clone, or the clone was taken
    from a checkout on a topic branch. It is refreshed from origin, and when that fails main or master stands in.
    When nothing gives a branch origin has, the repository is left on its branch with a CleanupError that names it.
    """
    named = origin_head(services, root)
    if named is not None and origin_has(services, root, named):
        return DefaultBranch(named)
    failure = ""
    if named is not None:
        refreshed, failure = refresh_origin_head(services, root)
        if refreshed is not None:
            return DefaultBranch(refreshed, f"origin/HEAD named {named}, which origin lacks: refreshed it from origin")
    for name in ("main", "master"):
        if origin_has(services, root, name):
            if named is None:
                return DefaultBranch(name)
            note = (
                f"origin/HEAD names {named}, which origin lacks: fell back to {name} — refreshing it failed: {failure}"
            )
            return DefaultBranch(name, note)
    why = (
        f"origin/HEAD names {named}, which origin lacks, refreshing it failed ({failure}),"
        if named is not None
        else "origin/HEAD is unset"
    )
    raise CleanupError(
        f"cannot determine default branch: {why} and origin has no main or master; left on "
        f"{current_branch(services, root)}"
    )


def is_protected(branch: str, path: str, policy: Policy) -> bool:
    """A branch starting with a protected prefix, or a worktree with a folder anywhere in its path, as git prints it,
    that starts with one, as a release worktree's folder does, in any letter case."""
    if policy.protecting(branch):
        return True
    folders = f"/{path.removeprefix('/')}/".casefold()
    return any(f"/{prefix.casefold()}" in folders for prefix in policy.protected)


def pull_state(
    services: Services, root: str | Path, nwo: str | None, default: str, branch: str, sha: str
) -> tuple[str, str]:
    """The pr_status classification of the branch, or UNKNOWN with the reason it could not be verified."""
    if nwo is None:
        return "UNKNOWN", "origin is not a github.com repository"
    try:
        head, upstream = pr_status.branch_tips(str(root), branch, services.git)
        if head != sha:
            return "UNKNOWN", "branch moved while planning"
        bases = pr_status.fetched_bases(str(root), services.git)
        state = pr_status.classify(nwo, branch, head, upstream, services.gh, bases, default)
        # A cut history can hide that the base holds the work, so there a failed match proves nothing.
        if state == "UNMATCHED" and read_worktree(services, root, "rev-parse", git_worktrees.is_shallow):
            return "UNKNOWN", f"this clone is shallow, so what landed cannot be told; {UNSHALLOW}"
        return state, ""
    except pr_status.QueryError as exc:
        return "UNKNOWN", str(exc)


def fast_forward(services: Services, root: str, branch: str, old: str, new: str, worktree: str | None) -> str:
    """Fast-forward only; returns an empty string on success, otherwise the reason.

    Never in a worktree with changes: Git refuses only when a changed file conflicts, so the base would move under
    someone's uncommitted work. Nor over an ignored file, which is no change and which Git replaces unless told not to.
    """
    if worktree is None:
        result = git(services, root, "update-ref", "-m", "repo-cleanup: fast-forward", f"refs/heads/{branch}", new, old)
    else:
        try:
            head = git_client.output_line(quiet(services, worktree, "symbolic-ref", "--quiet", "HEAD") or "")
        except CleanupError as exc:
            return str(exc)
        if head != f"refs/heads/{branch}":
            return "the worktree no longer has the branch checked out"
        held = uncommitted(services, worktree)
        if held:
            return held
        result = git(services, worktree, "merge", "--ff-only", "--quiet", "--no-overwrite-ignore", new)
    return "" if result.returncode == 0 else reason(result)


def require_repository(root: str | Path) -> None:
    if not is_repository(Path(root)):
        raise CleanupError(f"{root} is not a git repository")


def is_repository(candidate: Path) -> bool:
    """Whether a `.git` folder is in `candidate`: a `.git` file, a linked worktree's, is none, and a `.git` whose
    stat fails raises CleanupError naming the stat's error rather than reading as no repository."""
    try:
        return file_presence.is_directory(candidate / ".git", other_is_absent=True)
    except OSError as exc:
        raise CleanupError(f"{candidate} cannot be examined for a .git: {exc}") from exc


# discover -------------------------------------------------------------------------------------------------------


def may_be_repository(entry: Path) -> bool:
    """Whether an entry of the repositories root is a repository, or cannot be examined for one: its own run then
    reports the reason as its ERROR, so the sweep still reaches every other repository."""
    try:
        return file_presence.is_directory(entry, other_is_absent=True) and is_repository(entry)
    except (OSError, CleanupError):
        return True


def discover(target: str | None, repos_root: str, services: Services) -> list[str]:
    # A plugin passes its repos_root option as typed, with no allowlist behind it: an empty root would sweep the
    # working directory, and a relative one would resolve against it.
    if not repos_root.strip():
        raise CleanupError("--repos-root is empty; set the root directory for your git repositories")
    if not Path(repos_root).is_absolute():
        raise CleanupError(f"--repos-root {repos_root} is not an absolute path")
    if target:
        candidate = Path(target)
        # A path only when its first part is a dot or two: a name may start with a dot, as `.github` does.
        if target.replace("\\", "/").partition("/")[0] in (".", ".."):
            candidate = candidate.resolve()
            target = candidate.as_posix()
        elif not candidate.is_absolute():
            if any(separator in target for separator in "/\\:"):
                raise CleanupError(
                    f"{target} is not a repository name, an absolute path, or a path starting with ./ or ../"
                )
            candidate = Path(repos_root) / target
        if not is_repository(candidate):
            raise CleanupError(f"{target} is not a git repository")
        repositories = [candidate]
    else:
        root = Path(repos_root)
        # Nothing there, something else, and a stat that fails are each named so, never one as another.
        if (reason := file_presence.refusal_reason(root, folder=True)) is not None:
            raise CleanupError(f"--repos-root {repos_root} {reason}")
        entries = sorted(root.iterdir(), key=lambda path: path.name.casefold())
        repositories = [path for path in entries if may_be_repository(path)]
    # Not `gh auth status`: it reports every failure but a timeout as an invalid token, and fails for any stale account
    # on the host. The rate_limit endpoint costs no quota and answers for the account gh uses.
    try:
        GitHubClient(services.gh).run(["api", "--hostname", "github.com", "rate_limit"])
    except GitHubError as exc:
        raise CleanupError(access_failure(exc)) from exc
    return [path.as_posix() for path in repositories]


def access_failure(error: GitHubError) -> str:
    if error.kind == "authentication":
        return "GitHub CLI not authenticated — run 'gh auth login'"
    label = ACCESS_FAILURES.get(error.kind, f"GitHub CLI access check failed ({error.kind})")
    return f"{label} — {one_line(error)}"


# sync -----------------------------------------------------------------------------------------------------------


def sync(root: str, skip_checkout: bool, services: Services) -> dict[str, Any] | str:
    """Fetch and prune, then switch to the default branch and fast-forward it.

    The default branch is chosen after the fetch, from the remote-tracking refs it left: before it, a branch origin
    renamed or deleted still has its stale remote-tracking ref. When it stopped for the user, the sweep state that says
    why, `dirty` or `fetch-failed`, which the sweep records as given and never reads back from the lines printed: a
    dirty worktree swept with skip_checkout whose fetch then fails stopped on the fetch. Otherwise what it did to the
    default branch, for the repository's summary.
    """
    require_repository(root)
    dirty = dirty_count(services, root)
    if dirty:
        emit("DIRTY_MAIN", dirty)
        if not skip_checkout:
            return "dirty"
    fetched = git(services, root, "fetch", "--all", "--prune", "--quiet")
    if fetched.returncode != 0:
        error = reason(fetched)
        emit("FETCH_FAILED", error)
        for line in fetch_failed_summary(Path(root).name, error):
            emit("SUMMARY", line)
        return "fetch-failed"
    default = default_branch(services, root)
    checkout, *why = ("skipped",) if skip_checkout else switch_to_default(services, root, default.name)
    emit("CHECKOUT", checkout, *why)
    prune_records(services, root)
    outcome, behind = fast_forward_default(services, root, default.name)
    emit("FF_DEFAULT", *outcome)
    return {
        "default": dataclasses.asdict(default),
        "checkout": checkout,
        "fast_forward": [one_line(field) for field in outcome],
        "behind": behind,
    }


def switch_to_default(services: Services, root: str, default: str) -> tuple[str, ...]:
    """The CHECKOUT outcome of switching the main worktree to the default branch: `current`, `switched`, or `failed`
    with the reason. A HEAD detached at a commit nothing else holds stays there, since after a switch only the
    worktree's reflog would name the commit."""
    head = git_client.output_line(quiet(services, root, "symbolic-ref", "--quiet", "HEAD") or "")
    if head == f"refs/heads/{default}":
        return ("current",)
    if not head and (commit := resolve(services, root, "HEAD")) and unheld(services, root, commit):
        return (
            "failed",
            f"the main worktree is detached at {commit[:12]}, which no branch or tag holds, so a switch would "
            "leave it behind; put a branch on it with git branch, or switch by hand, then sweep again",
        )
    switched = git(services, root, "switch", "--quiet", "--no-overwrite-ignore", default)
    return ("switched",) if switched.returncode == 0 else ("failed", reason(switched))


def prune_records(services: Services, root: str) -> None:
    """Prune git's records of worktrees whose folder is gone, unless one of them alone names the commit its HEAD was
    detached at: git prunes them all or none, so each then stays, and the plan reports the detached ones."""
    if not any(
        tree.prunable and tree.branch is None and unheld(services, root, tree.head)
        for tree in list_worktrees(services, root)
    ):
        git_output(services, root, "worktree", "prune")


def fast_forward_default(services: Services, root: str, default: str) -> tuple[tuple[Any, ...], int]:
    """The FF_DEFAULT outcome, and how far the default branch was behind origin before it, 0 where it was not or a
    shallow clone cannot tell the number."""
    local = branch_tip(services, root, default)
    target = resolve(services, root, f"refs/remotes/origin/{default}")
    if local is None or target is None:
        return ("skipped", f"no {'local branch' if local is None else 'origin/' + default}"), 0
    apart = distance(services, root, local, target)
    behind = apart.behind or 0
    if apart.behind == 0:
        return ("current",), 0
    if apart.ahead is None:
        return ("skipped", uncompared(f"origin/{default}")), 0
    if apart.ahead:
        return ("diverged", apart.ahead, behind), behind
    tree = checkouts(services, root).get(default)
    error = fast_forward(services, root, default, local, target, tree.path if tree else None)
    return (("forwarded", target) if not error else ("failed", error)), behind


def uncompared(upstream: str) -> str:
    return f"not at {upstream}, and a shallow clone cannot tell which is ahead; {UNSHALLOW}"


def fetch_failed_summary(name: str, error: str) -> list[str]:
    return [
        f"{name} skipped: fetch failed — {error}",
        "  No branches were deleted, no worktrees were pruned or removed, and nothing was fast-forwarded.",
    ]


# plan -----------------------------------------------------------------------------------------------------------


def decide(
    category: str,
    state: str,
    error: str,
    tree: Worktree | None,
    linked: dict[str, Any] | None,
    landed: bool = False,
) -> tuple[str, str]:
    """The planned action for one non-release branch, mirroring the cleanup rules.

    A clean linked worktree of a stale branch is removed. Its branch is deleted with it unless its pull request closed
    without merging: that work was set aside rather than landed, so the branch is kept and the user is asked. A branch
    with a remote and no pull request is stale when `landed`, the default branch holding its tip and its upstream's,
    since nothing on it is its own. A clean linked worktree of a local-only branch with no pull request is offered:
    the user is asked before it and its branch go, since it may hold a task just started.
    """
    if state in KEPT_STATES:
        return "keep", f"{KEPT_STATES[state]}: {error}" if error else KEPT_STATES[state]
    merged = landed and category == "tracking" and state == "NONE"
    stale = state in STALE_STATES or (category == "gone" and state == "NONE") or merged
    if tree is not None and tree.main:
        return "keep", "checked-out-main" if stale or category == "local" else ""
    if linked is not None:
        if linked["action"] == "candidate":
            if stale:
                return ("remove-worktree-ask", "") if state == "CLOSED" else ("remove-worktree", "")
            if category == "local" and state == "NONE":
                return "ask-remove-worktree", ""
            return "keep", "in-worktree"
        return "keep", f"worktree-{linked['action'].split(':')[0]}"
    if (category == "gone" and stale) or merged:
        return "delete", ""
    if category == "local" and state in (*STALE_STATES, "NONE"):
        return "ask-delete", ""
    return "keep", ""


def evaluate_worktree(
    services: Services, root: str, default: str, tree: Worktree, policy: Policy | None = None
) -> dict[str, Any]:
    entry: dict[str, Any] = {"path": tree.path, "branch": tree.branch, "action": "keep", "detail": ""}
    if is_protected(tree.branch or "", tree.path, policy or cleanup_policy.configured()):
        entry["action"] = "protected"
    if tree.prunable and tree.branch is None:
        entry["detail"] = "its folder is gone"
        if unheld(services, root, tree.head):
            entry["detail"] += (
                f" and no branch or tag holds its commit {tree.head[:12]}; put a branch on it, or bring the folder "
                "back and run git worktree repair in it, then sweep again"
            )
        return entry
    if entry["action"] == "protected":
        return entry
    try:
        changed = dirty_count(services, tree.path)
    except CleanupError as exc:
        # judge_detached's reason is reported whatever it is; a branch's worktree is reported only when held.
        entry.update(
            {"detail": str(exc)} if tree.branch is None else {"action": "held", "detail": f"cannot be read: {exc}"}
        )
        return entry
    held = "" if changed else held_state(services, tree.path)
    if tree.branch is None:
        entry.update(judge_detached(services, root, default, tree.head, changed, held))
    elif changed:
        entry["action"] = f"dirty:{changed}"
    elif held:
        entry.update(action="held", detail=held)
    else:
        entry["action"] = "candidate"
    return entry


def judge_detached(
    services: Services, root: str, default: str, head: str, changed: int, held: str = ""
) -> dict[str, Any]:
    """A worktree with no branch is offered for removal only when it is clean, holds nothing else its removal would
    lose (`held`, from held_state), and the default branch or a remote branch holds its commit, so removing it loses
    nothing; otherwise it is kept, and the detail says why."""
    if changed:
        return {"sha": head, "detail": counted(changed, "uncommitted change")}
    if held:
        return {"sha": head, "detail": held}
    if not head or not reachable(services, root, head, default_refs(default)[0], REMOTE_REFS):
        return {"sha": head, "detail": f"its commit {head[:12] or '-'} is on neither {default} nor a remote branch"}
    return {"sha": head, "action": "ask", "detail": f"clean, its commit is on {default} or a remote branch"}


def landed_in_default(services: Services, root: str, default: str, name: str, sha: str, upstream: str) -> bool:
    """Whether the branch was pushed under its own name and the default branch holds its tip and its upstream's:
    nothing on it is its own.

    Its own name is exactly origin/<name>. A branch whose upstream is another branch, as one started from origin/main
    tracks origin/main and foo started from origin/feature/foo tracks that, never counts: it is a task just started,
    not one finished.
    """
    if upstream != f"refs/remotes/origin/{name}":
        return False
    tips = [sha, resolve(services, root, upstream) or sha]
    return all(reachable(services, root, tip, *default_refs(default)) for tip in dict.fromkeys(tips))


def build_plan(
    root: str,
    repos_root: str,
    services: Services,
    chosen: DefaultBranch | None = None,
    policy: Policy | None = None,
) -> dict[str, Any]:
    """The repository's plan, against `chosen`, the default branch sync found, or the one found now when None, under
    `policy`, the shipped lists alone when None, which the plan records for every later command on it."""
    policy = policy or cleanup_policy.configured()
    require_repository(root)
    default = (chosen or default_branch(services, root)).name
    nwo = name_with_owner(services, root)
    trees = list_worktrees(services, root)
    located = {tree.branch: tree for tree in trees if tree.branch}
    worktrees = [evaluate_worktree(services, root, default, tree, policy) for tree in trees if not tree.main]
    linked = {entry["branch"]: entry for entry in worktrees if entry["branch"]}
    branches: list[dict[str, Any]] = []
    moves: dict[str, list[dict[str, Any]]] = {"fastforward": [], "fastforward_skipped": [], "diverged": []}
    listing = git_output(
        services,
        root,
        "for-each-ref",
        "--format=%(refname)%00%(objectname)%00%(upstream)%00%(upstream:track)",
        "refs/heads/",
    )
    # Newlines only: str.splitlines also breaks on characters a branch name may hold, such as U+2028.
    for line in filter(None, listing.split("\n")):
        ref, sha, upstream, track = line.split("\0")
        name = ref[len("refs/heads/") :]
        if name == default:
            continue
        category = "local" if not upstream else "gone" if track == "[gone]" else "tracking"
        tree, entry = located.get(name), linked.get(name)
        candidate = entry is not None and entry["action"] == "candidate"
        state, error, landed = "-", "", False
        if policy.protecting(name):
            action, detail = "keep", "protected"
        else:
            if category == "tracking" and (candidate or tree is None):
                landed = landed_in_default(services, root, default, name, sha, upstream)
            if category != "tracking" or candidate or landed:
                state, error = pull_state(services, root, nwo, default, name, sha)
            action, detail = decide(category, state, error, tree, entry, landed)
        if entry is not None and candidate:
            entry["action"] = WORKTREE_ACTIONS.get(action, "keep")
            entry["detail"] = "" if entry["action"] != "keep" else detail
        branches.append(
            {
                "name": name,
                "category": category,
                "pr": state,
                "sha": sha,
                "action": action,
                "detail": detail,
                "worktree": tree.path if tree else None,
            }
        )
        if category == "tracking" and action == "keep":
            follow_upstream(services, root, name, sha, upstream, tree, moves)
    for entry in worktrees:
        if entry["action"] == "candidate":
            entry["action"] = "keep"
    return {
        "schema_version": PLAN_SCHEMA_VERSION,
        "repo_root": str(root),
        "repo_name": Path(root).name,
        "worktree_area": str(Path(repos_root) / WORKTREE_AREA),
        "orphan_areas": [str(Path(repos_root) / WORKTREE_AREA / Path(root).name), str(Path(root, *REPOSITORY_AREA))],
        "default": {"name": default, "status": default_status(services, root, default)},
        "branches": branches,
        "worktrees": worktrees,
        **moves,
        "policy": dict(zip(POLICY_FIELDS, policy.given, strict=True)),
        "applied": False,
        "events": [],
    }


def follow_upstream(
    services: Services,
    root: str,
    name: str,
    sha: str,
    upstream: str,
    tree: Worktree | None,
    moves: dict[str, list[dict[str, Any]]],
) -> None:
    """Plan a kept branch behind its upstream: a fast-forward, a skip when its worktree has changes or a shallow clone
    cannot tell which is ahead, or divergence. A skip's count is 0 where a shallow clone cannot tell it."""
    target = resolve(services, root, upstream)
    if target is None or target == sha:
        return
    apart = distance(services, root, sha, target)
    if apart.ahead is None and apart.behind is None:
        why = uncompared("its upstream's commit")
        moves["fastforward_skipped"].append({"branch": name, "behind": 0, "reason": why})
        return
    if apart.ahead != 0:
        if apart.behind:
            moves["diverged"].append({"branch": name, "ahead": apart.ahead, "behind": apart.behind})
        return
    held = uncommitted(services, tree.path) if tree else ""
    if held:
        moves["fastforward_skipped"].append({"branch": name, "behind": apart.behind or 0, "reason": held})
    else:
        moves["fastforward"].append(
            {"branch": name, "sha": sha, "target": target, "worktree": tree.path if tree else None}
        )


def default_status(services: Services, root: str, default: str) -> str:
    local = branch_tip(services, root, default)
    remote = resolve(services, root, f"refs/remotes/origin/{default}")
    if local is None:
        return "no local branch"
    if remote is None:
        return f"no origin/{default}"
    apart = distance(services, root, local, remote)
    if apart.ahead is None and apart.behind is None:
        return uncompared(f"origin/{default}")
    if apart.ahead is None or apart.behind is None:
        side = "ahead of" if apart.ahead is None else "behind"
        return f"{side} origin/{default} by a number a shallow clone cannot tell; {UNSHALLOW}"
    if apart.ahead and apart.behind:
        return f"diverged: ahead {apart.ahead}, behind {apart.behind}"
    if apart.ahead or apart.behind:
        return f"ahead {apart.ahead}" if apart.ahead else f"behind {apart.behind}"
    return "up to date"


# Plan file ------------------------------------------------------------------------------------------------------


def policy_of(plan: dict[str, Any]) -> Policy:
    """The policy the plan was made under, rebuilt from the configured values it recorded."""
    recorded = plan["policy"]
    regenerable, protected, regenerable_files = (recorded.get(field, "") for field in POLICY_FIELDS)
    return cleanup_policy.configured(regenerable, protected, regenerable_files=regenerable_files)


def save_plan(path: str | Path, document: dict[str, Any]) -> None:
    """Write a plan, or a sweep record, in one step, so a reader sees the old or the new one, never part of either;
    then its seal: the digest of the bytes written, which every command compares with the file before it reads it.
    A path inside the seals folder is refused, so no seal lies beside a plan, and so is every save while the seals
    folder is not the user's alone, before the plan is written. A path that is itself a link or junction is refused
    as well (`refuse_link`), before anything is written."""
    seals = seals_location()
    if refused_in(path, seals):  # as given and resolved, so a spelling the file system opens as the seals' is refused
        raise CleanupError(f"{path} is inside the seals folder {seals}; {SWEEP_AGAIN}")
    seal = seal_file(path)
    refuse_link(path, "plan or sweep record")
    data = (json.dumps(document, indent=2) + "\n").encode("utf-8")
    replace_bytes(Path(path), data)
    replace_text(seal, hashlib.sha256(data).hexdigest() + "\n")


def refuse_link(path: str | Path, what: str) -> None:
    """Refuse a plan or record, named `what`, whose own name is a link or junction, a link to nothing included: its
    seal is named by the file the link resolves to, but a save replaces the link itself, so the seal and the bytes it
    seals would part. A link to a folder above it is followed by both alike, so only the file's own name is judged. A
    path with nothing there passes, for the save that makes it or the read that refuses it as unreadable; one whose
    metadata cannot be read is refused. The path is judged as `Path` spells it, the form the read and the save open,
    so a trailing separator, which makes `lstat` follow a link and answer that no folder is there, hides none."""
    try:
        linked = is_link_or_junction(Path(path))
    except file_presence.ABSENT:
        return
    except OSError as exc:
        raise CleanupError(f"cannot read {what} {path}: {exc}") from exc
    if linked:
        raise CleanupError(
            f"{path} is a link or junction, which repo-cleanup never saves a {what} as; name the file itself, at the "
            "path the sweep printed"
        )


def seal_file(path: str | Path) -> Path:
    """Where the seal of the plan or record at `path` lies: named by its path resolved through links, in any letter
    case the file system treats as the same."""
    resolved = path_key(path, resolve=True)
    return seals_folder() / hashlib.sha256(resolved.encode("utf-8", "surrogatepass")).hexdigest()


def seals_location() -> Path:
    """Where the seals folder lies: `SEALS` when a caller set it, and the user's own folder otherwise. A temporary
    directory that cannot be found is refused, naming why."""
    if SEALS is not None:
        return SEALS
    try:
        return private_folder.location(SEALS_NAME)
    except OSError as exc:
        raise CleanupError(f"cannot find the seals folder: {exc}; set TMPDIR to a folder you can write") from exc


def seals_folder() -> Path:
    """The seals folder, made owner only when it is missing, and refused unless it is a folder only this user owns and
    can write, so no seal is read from or written to a folder another account could change."""
    seals = seals_location()
    try:
        return private_folder.ensure(seals)
    except private_folder.UnsafeFolderError as exc:
        raise CleanupError(f"the seals folder is not yours alone: {exc}; {SEALS_REMEDY}") from exc
    except OSError as exc:
        raise CleanupError(f"cannot use the seals folder {seals}: {exc}") from exc


def read_sealed(path: str | Path, what: str) -> bytes:
    """The bytes of the plan or record at `path`, named `what` in a refusal: refused unless they match the seal this
    script wrote when it last saved one there, so what they name is what a sweep recorded. A path with no seal, which
    the script never saved one at, one whose bytes changed since, and one whose seal cannot be read are refused
    apart. One whose stat fails is refused as unreadable too, before any command acts on it: every command saves the
    plan after acting, and that save stats it. The seals folder is checked first, so a folder that is not the user's
    alone is refused before the plan or record is read, and then a path that is itself a link (`refuse_link`)."""
    sealed = seal_file(path)
    refuse_link(path, what)
    try:
        data = file_presence.read_regular(Path(path))
    except OSError as exc:
        raise CleanupError(f"cannot read {what} {path}: {exc}") from exc
    try:
        seal = sealed.read_bytes().decode("utf-8").strip() if file_presence.is_present(sealed) else None
    except (OSError, UnicodeDecodeError) as exc:
        raise CleanupError(f"cannot read the seal of {what} {path}: {exc}") from exc
    if seal is None:
        raise CleanupError(
            f"{path} is not a {what} repo-cleanup saved at this path, so it may name what no sweep offered (the seals "
            f"folder {seals_location()} holds no seal for it); {SWEEP_AGAIN}"
        )
    if seal != hashlib.sha256(data).hexdigest():
        raise CleanupError(
            f"{path} changed since repo-cleanup last saved this {what} there, so it may name what no sweep offered; "
            f"{SWEEP_AGAIN}"
        )
    return data


def parse_saved(data: bytes) -> Any:
    """The document in `data`, a plan's or a sweep record's bytes as `save_plan` wrote them, read back with the
    surrogate escapes of a branch name git gave as bytes that are not UTF-8 restored. Every reader of what `save_plan`
    writes parses it here, so none refuses what the writer keeps. Text that is not one JSON document raises
    ValueError."""
    return json_reader.loads(data.decode("utf-8"), surrogates=True)


def load_plan(path: str | Path) -> dict[str, Any]:
    """The plan at `path`, as this script last saved it there, refused with the first field that is not as
    build_plan writes it, so no command reads a missing or malformed field."""
    data = read_sealed(path, "plan")
    try:
        plan = parse_saved(data)
    except ValueError as exc:
        raise CleanupError(f"cannot read plan {path}: {exc}") from exc
    try:
        read_plan_fields(plan)
    except FieldError as exc:
        raise CleanupError(f"{path} is not a repo-cleanup plan: {exc}") from exc
    result: dict[str, Any] = plan
    return result


def plan_in_scope(path: str | Path) -> dict[str, Any]:
    """The plan at `path`, for a command that deletes: as load_plan reads it, and refused unless what it names still
    holds, its repository root a Git repository and its worktree areas the ones build_plan derives from it."""
    plan = load_plan(path)
    require_derived_areas(path, plan)
    require_repository(plan["repo_root"])
    return plan


def require_derived_areas(path: str | Path, plan: dict[str, Any]) -> None:
    """Refuse a plan whose repository name and worktree areas are not the ones build_plan derives from its repository
    root and shared worktree area."""
    root, area = Path(plan["repo_root"]), Path(plan["worktree_area"])
    derived = [str(area / root.name), str(root.joinpath(*REPOSITORY_AREA))]
    areas: list[str] = plan["orphan_areas"]
    if not (
        root.is_absolute()
        and area.is_absolute()
        and area.name == WORKTREE_AREA
        and plan["repo_name"] == root.name
        and len(areas) == len(derived)
        and all(same_path(given, expected) for given, expected in zip(areas, derived, strict=True))
    ):
        raise CleanupError(f"{path} names worktree areas other than the ones a sweep derives for {root}; {SWEEP_AGAIN}")


def read_plan_fields(plan: object) -> None:
    """Hold every field of a plan to the kind build_plan, sync, and the commands write, raising FieldError for the
    first that is not."""
    fields = FieldReader()
    document = fields.json_object(plan, "plan", required=PLAN_FIELDS, optional=OPTIONAL_PLAN_FIELDS)
    fields.one_of(document["schema_version"], "schema_version", (PLAN_SCHEMA_VERSION,))
    for name in ("repo_root", "repo_name", "worktree_area"):
        fields.string(document[name], name)
    fields.array(document["orphan_areas"], "orphan_areas", fields.string)
    default = fields.json_object(document["default"], "default", required=("name", "status"))
    read_branch_name(fields, default["name"], "default.name")
    fields.string(default["status"], "default.status")
    fields.array(document["branches"], "branches", lambda value, path: read_branch(fields, value, path))
    fields.array(document["worktrees"], "worktrees", lambda value, path: read_worktree_entry(fields, value, path))
    fields.array(document["fastforward"], "fastforward", lambda value, path: read_move(fields, value, path))
    fields.array(
        document["fastforward_skipped"],
        "fastforward_skipped",
        lambda value, path: read_counted(fields, value, path, ("reason",), ("behind",)),
    )
    fields.array(
        document["diverged"],
        "diverged",
        lambda value, path: read_counted(fields, value, path, (), ("ahead", "behind")),
    )
    fields.boolean(document["applied"], "applied")
    fields.array(document["events"], "events", lambda value, path: read_event(fields, value, path))
    if not recorded_policy(document["policy"]):
        raise fields.fail(
            "policy", "the configured values a sweep records, each a string", describe(document["policy"])
        )
    if "sync" in document:
        read_sync(fields, document["sync"])
    for marker in STOP_MARKERS:
        if marker in document:
            fields.string(document[marker], marker)
    if CONFIRMATION_REFUSED in document:
        fields.array(
            document[CONFIRMATION_REFUSED],
            CONFIRMATION_REFUSED,
            lambda value, path: read_branch_name(fields, value, path),
        )
    if ORPHAN_DIGESTS in document:
        for offered, digest in fields.json_object(document[ORPHAN_DIGESTS], ORPHAN_DIGESTS).items():
            fields.hex_digest(digest, f"{ORPHAN_DIGESTS}[{offered!r}]", hashlib.sha256().digest_size * 2)


def read_branch_name(fields: FieldReader, value: object, path: str) -> str:
    """A branch name: any string, a blank one included, since Git accepts a name of Unicode whitespace alone, such as
    a no-break space, and the sweep keeps such a branch under Preserved rather than refusing its own plan."""
    return fields.string(value, path, empty=True)


def read_branch(fields: FieldReader, value: object, path: str) -> None:
    branch = fields.json_object(value, path, required=("name", "category", "pr", "sha", "action", "detail", "worktree"))
    read_branch_name(fields, branch["name"], f"{path}.name")
    for name in ("pr", "sha", "action"):
        fields.string(branch[name], f"{path}.{name}")
    fields.one_of(branch["category"], f"{path}.category", ("local", "gone", "tracking"))
    fields.string(branch["detail"], f"{path}.detail", empty=True)
    fields.optional(fields.string, branch["worktree"], f"{path}.worktree")


def read_worktree_entry(fields: FieldReader, value: object, path: str) -> None:
    entry = fields.json_object(value, path, required=("path", "branch", "action", "detail"), optional=("sha",))
    fields.string(entry["path"], f"{path}.path")
    if entry["branch"] is not None:
        read_branch_name(fields, entry["branch"], f"{path}.branch")
    fields.string(entry["action"], f"{path}.action")
    fields.string(entry["detail"], f"{path}.detail", empty=True)
    if "sha" in entry:
        fields.string(entry["sha"], f"{path}.sha", empty=True)


def read_move(fields: FieldReader, value: object, path: str) -> None:
    entry = fields.json_object(value, path, required=("branch", "sha", "target", "worktree"))
    read_branch_name(fields, entry["branch"], f"{path}.branch")
    for name in ("sha", "target"):
        fields.string(entry[name], f"{path}.{name}")
    fields.optional(fields.string, entry["worktree"], f"{path}.worktree")


def read_counted(
    fields: FieldReader, value: object, path: str, strings: tuple[str, ...], counts: tuple[str, ...]
) -> None:
    """An entry naming a branch, with the other strings `strings` and the counts `counts`."""
    entry = fields.json_object(value, path, required=("branch", *strings, *counts))
    read_branch_name(fields, entry["branch"], f"{path}.branch")
    for name in strings:
        fields.string(entry[name], f"{path}.{name}")
    for name in counts:
        fields.integer(entry[name], f"{path}.{name}", minimum=0)


def read_event(fields: FieldReader, value: object, path: str) -> None:
    """An event: its kind, then as many fields, each a string, as EVENT_FIELDS gives that kind."""
    event = fields.array(value, path, nonempty=True)
    kind = fields.one_of(event[0], f"{path}[0]", tuple(EVENT_FIELDS))
    least, most = EVENT_FIELDS[kind]
    if not least <= len(event) - 1 <= most:
        count = f"{least}" if least == most else f"{least} to {most}"
        found = len(event) - 1
        raise fields.fail(path, f"a {kind} event with {count} fields", f"{found} field{'' if found == 1 else 's'}")
    for index, field in enumerate(event[1:], start=1):
        fields.string(field, f"{path}[{index}]", empty=True)


def read_sync(fields: FieldReader, value: object) -> None:
    synced = fields.json_object(value, "sync", required=("default", "checkout", "fast_forward", "behind"))
    default = fields.json_object(synced["default"], "sync.default", required=("name", "note"))
    read_branch_name(fields, default["name"], "sync.default.name")
    fields.string(default["note"], "sync.default.note", empty=True)
    fields.string(synced["checkout"], "sync.checkout")
    outcome = fields.array(synced["fast_forward"], "sync.fast_forward", fields.string, nonempty=True)
    if outcome[0] == "failed" and len(outcome) < 2:
        raise fields.fail("sync.fast_forward", "a failed outcome with its reason", "no reason")
    fields.integer(synced["behind"], "sync.behind", minimum=0)


def recorded_policy(value: Any) -> bool:
    """Whether a plan's policy is the configured values a sweep records, each a string."""
    return (
        isinstance(value, dict)
        and set(value) <= set(POLICY_FIELDS)
        and all(isinstance(given, str) for given in value.values())
    )


def record(plan: dict[str, Any], kind: str, *fields: Any) -> None:
    plan["events"].append([kind, *(one_line(field) for field in fields)])
    emit(kind, *fields)


def offer_line(plan: dict[str, Any], kind: str, *fields: Any) -> bool:
    """Record an offer the user answers by naming its first fields back, unless a name in it does not survive being
    printed on one line, since a confirmation could then only name it by its flattened form, which names nothing, or
    the first field, the name passed back, is one a command cannot take back in double quotes (`pass_back_refusal`).

    Such an offer is a PRESERVED fact instead, naming the first field with the reason. False then.
    """
    altered = next((str(field) for field in fields if one_line(field) != str(field)), None)
    if altered is not None:
        record(
            plan,
            "PRESERVED",
            fields[0],
            f"not offered: the name {one_line(altered)} holds a character a fact line cannot carry, so no "
            "confirmation could name it",
        )
        return False
    if (why := pass_back_refusal(str(fields[0]), one_line)) is not None:
        record(
            plan,
            "PRESERVED",
            fields[0],
            f"not offered: the name {shown(str(fields[0]))} {why}, so no confirmation could name it",
        )
        return False
    record(plan, kind, *fields)
    return True


def events(plan: dict[str, Any], kind: str) -> list[list[str]]:
    return [event[1:] for event in plan["events"] if event[0] == kind]


def deleted(plan: dict[str, Any]) -> set[str]:
    return {fields[0] for fields in events(plan, "DELETED")}


def closed_branches(plan: dict[str, Any]) -> set[str]:
    """Branches whose worktree is removed but which are kept and asked about, since their pull request closed."""
    return {branch["name"] for branch in plan["branches"] if branch["action"] == "remove-worktree-ask"}


# apply and confirmations ----------------------------------------------------------------------------------------


def in_default(services: Services, plan: dict[str, Any], sha: str) -> bool:
    """Whether the local or the fetched default branch contains `sha`."""
    return reachable(services, plan["repo_root"], sha, *default_refs(plan["default"]["name"]))


def delete_merged(services: Services, plan: dict[str, Any], name: str, sha: str, pr: str) -> bool:
    """Delete an unchanged branch the default branch contains, and hand any other to unmerged. False when Git refused
    the deletion."""
    if not in_default(services, plan, sha):
        return unmerged(services, plan, name, sha, pr)
    return delete_branch(services, plan, name, sha)


def delete_branch(services: Services, plan: dict[str, Any], name: str, sha: str) -> bool:
    """Delete a branch only while it is at `sha`, the commit its deletion was judged at, with its settings.

    One at another commit by then is kept and reported moved, so a commit made meanwhile keeps its branch, and one
    that is gone is reported so. False when Git refused the deletion, or deleted the branch and could not remove its
    settings.
    """
    root, ref = plan["repo_root"], f"refs/heads/{name}"
    # git branch -D deletes whatever the branch holds by then, and update-ref, which compares, does not ask whether a
    # worktree uses the branch, as one whose rebase or bisect is under way does with no checkout of it. Git answers that
    # for a fetch into a branch, so a dry run of one, from the repository itself, asks. A failure for any other reason
    # keeps the branch too. The options and file_git keep the user's settings and hooks out of the answer.
    result = git(
        dataclasses.replace(services, git=services.file_git),
        root,
        *("-c", f"core.hooksPath={git_client.NO_HOOKS}"),
        *("fetch", "--dry-run", "--quiet", "--no-tags", "--no-recurse-submodules", "--no-auto-maintenance"),
        *("--no-write-commit-graph", "--no-write-fetch-head", ".", f"{ref}:{ref}"),
    )
    refused = "" if result.returncode == 0 else f"a worktree may be using it: {reason(result)}"
    if not refused:
        # --no-deref, since a symbolic branch is deleted itself, never the branch it points at.
        result = git(services, root, "update-ref", "--no-deref", "-d", ref, sha)
        refused = "" if result.returncode == 0 else reason(result)
    if refused:
        if still_at_tip(services, plan, name, sha):
            record(plan, "PRESERVED", name, refused)
            return False
        return True
    record(plan, "DELETED", name)
    try:
        remove_settings(services, root, name)
    except CleanupError as exc:
        record(plan, "PRESERVED", name, f"deleted, but its settings in Git's configuration stay: {exc}")
        return False
    return True


def remove_settings(services: Services, root: str, name: str) -> None:
    """Remove a deleted branch's section of the repository's own configuration, as git branch -D does, so a later
    branch of that name does not take its upstream."""
    section = f"branch.{name}"
    entries = git_output(services, root, "config", "--local", "-z", "--list").split("\0")
    if any(entry.partition("\n")[0].rpartition(".")[0] == section for entry in entries):
        git_output(services, root, "config", "--local", "--remove-section", section)


def unmerged(services: Services, plan: dict[str, Any], name: str, sha: str, pr: str) -> bool:
    """Force-delete an unchanged branch Git calls unmerged only when its pull request status is MERGED.

    That is a squash or rebase merge, at this exact tip or of this tip's whole change, into the default branch or
    another base: GitHub proved the work landed although no commit of the branch is on the default branch. Any other
    unmerged branch waits for the user's confirmation. False when Git refused a deletion.
    """
    if pr != "MERGED":
        offer_line(plan, "UNMERGED", name, sha)
        return True
    return delete_branch(services, plan, name, sha)


def still_at_tip(services: Services, plan: dict[str, Any], name: str, sha: str) -> bool:
    """Whether the branch is still at `sha`. When it is not, a fact says what became of it: kept, as it moved, or
    already deleted."""
    tip = branch_tip(services, plan["repo_root"], name)
    if tip is None:
        record(plan, "ALREADY_DELETED", name)
    elif tip != sha:
        record(plan, "PRESERVED", name, "moved")
    return tip == sha


def unchanged(
    services: Services, plan: dict[str, Any], name: str, sha: str, located: dict[str, Worktree], worktree: str | None
) -> bool:
    """True when the branch is still at the recorded tip and checked out where the plan saw it, in a worktree that is
    still there."""
    where = located.get(name)
    if (
        worktree is not None
        and (where is None or same_path(where.path, worktree))
        and record_gone_worktree(services, plan, worktree, name, sha)
    ):
        return False
    if not still_at_tip(services, plan, name, sha):
        return False
    if (where is None) != (worktree is None) or (
        where is not None and worktree is not None and not same_path(where.path, worktree)
    ):
        record(plan, "PRESERVED", name, "moved" if worktree is not None else "checked out")
        return False
    return True


def strictly_inside(path: str, boundary: str, *, lexical: bool = False) -> bool:
    """Whether `path` lies below `boundary`, both resolved through links, or with `lexical` as written."""
    normalize = os.path.abspath if lexical else os.path.realpath
    try:
        return within(normalize(path), normalize(boundary), strict=True)
    except ValueError:
        return False


def prune_empty_parents(removed: str, boundaries: list[str]) -> list[str]:
    """Remove the removed worktree's now-empty directories, walking up but never reaching a boundary.

    Only Path.rmdir is used, so a directory with any content stops the walk.
    """
    boundary = next((candidate for candidate in boundaries if strictly_inside(removed, candidate)), None)
    pruned: list[str] = []
    # Lexical, like strictly_inside: Path.absolute keeps ".." and Path.resolve follows junctions past the boundary.
    current = Path(os.path.abspath(removed))  # noqa: PTH100 - lexical, as the comment says
    while boundary is not None and strictly_inside(str(current), boundary):
        if os.path.lexists(current):
            if not is_plain_directory(current):
                break
            try:
                current.rmdir()
            except OSError:
                break
            pruned.append(current.as_posix())
        current = current.parent
    return pruned


def ignored_entries(services: Services, directory: str | Path) -> list[str]:
    """The ignored paths under the worktree, as `git status --porcelain -z --ignored=matching` lists them, a directory
    ignored as a whole as one entry ending in a slash.

    The matching mode lists each ignored path itself; the default mode folds a directory whose every file is ignored
    into one entry for the directory, which would hide a cache under an untracked package.
    """
    listed = read_worktree(services, directory, "status", git_worktrees.changes, "--ignored=matching")
    return [change.path for change in listed if change.code == "!!"]


def regenerable_holders(path: str, worktree: str, entries: tuple[Regenerable, ...]) -> list[tuple[Regenerable, str]]:
    """Each of the regenerable `entries` the ignored path is, or lies inside, with the directory it matched, from the
    worktree, in forward slashes.

    The directory counts only when it and every directory from the worktree down to it is a plain directory, so
    nothing outside the worktree is reached through it, and, when its entry names projects, one of them sits beside
    it to rebuild it from. Git separates a path's folders with a slash on every platform, so the path is split there
    alone: elsewhere than Windows a backslash is a character of a file's name, never a folder's end.
    """
    parts = [part for part in path.split("/") if part]
    holders: list[tuple[Regenerable, str]] = []
    for start in range(len(parts)):
        for entry in entries:
            components = list(entry.directory)
            if parts[start : start + len(components)] != components:
                continue
            holder = Path(worktree, *parts[:start])
            if not linkless_below(str(holder.joinpath(*components)), worktree):
                continue
            if not entry.projects or holds_project(holder, entry.projects):
                holders.append((entry, "/".join(parts[: start + len(components)])))
    return holders


def regenerable_file(services: Services, worktree: str, path: str, policy: Policy) -> bool:
    """Whether the ignored `path` of the worktree is a file one of the policy's regenerable files names.

    It counts only when its last component is an entry's file name as RegenerableFile.matches matches it, a shipped
    name exactly and an added name or pattern in its letter case, never across a folder; every folder from the
    worktree down to it is a plain directory, and the path itself a plain file, so no link or junction is followed
    and nothing outside the worktree is deleted; and Git tracks no file at it. Anything else, such as a directory Git
    lists with a trailing slash, does not count, so the worktree is kept.
    """
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return False
    if not any(entry.matches(parts[-1]) for entry in policy.regenerable_files):
        return False
    folder = Path(worktree, *parts[:-1])
    if len(parts) > 1 and not linkless_below(str(folder), worktree):
        return False
    if not is_plain_file(folder / parts[-1]):
        return False
    return not tracked_below(services, worktree, path)


def holds_project(holder: Path, patterns: tuple[str, ...]) -> bool:
    """Whether a file in `holder` matches one of the project file `patterns`, as the folder compares names.

    The folder is listed with iterdir, so one that cannot be listed, or a match that cannot be looked at, raises
    CleanupError, which keeps the worktree with that reason, where glob would match nothing there and the reason
    would name only its ignored paths.
    """
    try:
        return any(
            name_matches(found.name, pattern, holder) and file_presence.is_present(found, other_is_absent=True)
            for found in holder.iterdir()
            for pattern in patterns
        )
    except OSError as exc:
        raise CleanupError(f"could not look in {holder.as_posix()} for the project files: {one_line(exc)}") from exc


def tracked_below(services: Services, worktree: str, directory: str) -> bool:
    """Whether Git tracks a file at or below `directory` of the worktree, named literally, never as a pattern."""
    return bool(git_output(services, worktree, "ls-files", "-z", "--", f":(literal){directory}"))


def shown(name: str) -> str:
    """`name` as a list in a printed line gives it, as skill-core's `listed_name` gives it as it is, for `one_line`
    keeps its spaces: in double quotes with JSON's escapes when it holds a comma, a semicolon, or a double quote, or
    when `flat_text` gives it beginning with "and ", as a line break, a tab, or a leading blank may make it read, so no
    name reads as two, as the end of its clause, or as the count `named` gives of the rest, and otherwise as it is.
    Each byte Git gave that is not UTF-8 is U+FFFD in either form, as `one_line` prints it."""
    # `listed_name` judges the count's start on the name as `str` shows it; `one_line` makes a tab or a line break a
    # space, and a reader collapses leading blanks, so the start is judged on the name as `flat_text` shows it.
    if flat_text(name).startswith(COUNT_START):
        return quoted(name)
    return listed_name(name, str)


def listed(names: list[str]) -> str:
    """Every name as `shown` gives it, comma-separated."""
    return ", ".join(shown(name) for name in names)


def named(paths: list[str]) -> str:
    """The first paths, as `listed` gives them, then how many more there are."""
    rest = len(paths) - NAMED_PATHS
    return listed(paths[:NAMED_PATHS]) + (f", and {rest} more" if rest > 0 else "")


def counted(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def regenerable_under(
    services: Services, path: str, entries: list[str], policy: Policy
) -> tuple[set[str], dict[str, str]]:
    """The ignored `entries` of the worktree at `path` that are regenerable under `policy`, and each added entry
    refused here, as written, with the directory it matched that holds tracked files.

    A shipped directory entry is used as it is. An added one is used only where the directory it matched holds no
    tracked file: a directory Git tracks content in holds the user's work beside whatever it ignores. A regenerable
    file, shipped or added, counts only as regenerable_file says.
    """
    regenerable: set[str] = set()
    refused: dict[str, str] = {}
    tracked: dict[str, bool] = {}
    for ignored in entries:
        if regenerable_file(services, path, ignored, policy):
            regenerable.add(ignored)
            continue
        holders = regenerable_holders(ignored, path, policy.regenerable)
        if any(not entry.added for entry, _ in holders):
            regenerable.add(ignored)
            continue
        for entry, directory in holders:
            if directory not in tracked:
                tracked[directory] = tracked_below(services, path, directory)
            if not tracked[directory]:
                regenerable.add(ignored)
                break
            refused.setdefault(entry.written(), directory)
    return regenerable, refused


def ignored_paths(services: Services, path: str, policy: Policy) -> tuple[str, str]:
    """Why a worktree's ignored files keep it, and what is deleted with it.

    git worktree remove counts a worktree holding only ignored files, such as a .env, as clean and deletes them, so
    a worktree holding any ignored path that is not regenerable under `policy` is kept, and the reason names the
    paths, then each added entry refused because the directory it matched holds tracked files. The second string
    names every regenerable path, present with the reason or, when they are all the worktree holds, alone with an
    empty reason, so the removal records all it deleted. Both are empty for a worktree with no ignored path.
    """
    try:
        entries = ignored_entries(services, path)
        regenerable, refused = regenerable_under(services, path, entries, policy)
    except CleanupError as exc:
        return str(exc), ""
    kept = [entry for entry in entries if entry not in regenerable]
    rebuilt = [entry for entry in entries if entry in regenerable]
    disposed = f"deleted {counted(len(rebuilt), 'regenerable path')}: {listed(rebuilt)}" if rebuilt else ""
    if not kept:
        return "", disposed
    reason = (
        f"worktree {path} holds {counted(len(kept), 'ignored path')} git worktree remove would delete: {named(kept)}"
    )
    for written, directory in refused.items():
        reason += f"; refused added regenerable entry {written}: {directory} holds tracked files"
    if rebuilt:
        reason += f"; also {counted(len(rebuilt), 'regenerable path')}: {named(rebuilt)}"
    return reason, disposed


def operations(services: Services, path: str) -> list[str]:
    """The operations under way in the worktree at `path`, as the markers in its own Git directory show them.

    A marker whose presence cannot be told raises CleanupError, so the worktree is kept.
    """
    arguments = [argument for marker, _ in OPERATION_MARKERS for argument in ("--git-path", marker)]
    listing = git_output(services, path, "rev-parse", "--path-format=absolute", *arguments)
    located = [line.rstrip("\r") for line in listing.split("\n") if line.strip()]
    if len(located) != len(OPERATION_MARKERS):
        raise CleanupError(f"git rev-parse did not name each operation marker of worktree {path}")
    found: list[str] = []
    for (_, label), marker in zip(OPERATION_MARKERS, located, strict=True):
        try:
            if file_presence.is_occupied(Path(marker)):
                found.append(label)
        except OSError as exc:
            raise CleanupError(
                f"cannot tell whether the operation marker {marker} of worktree {path} is there: {exc}"
            ) from exc
    return list(dict.fromkeys(found))


def hidden_edits(services: Services, path: str) -> list[str]:
    """The tracked files status leaves out because their skip-worktree or assume-unchanged bit is set and whose file
    in the worktree differs from the index: edits removing the worktree would lose.

    A file differs when neither its own bytes nor what git hash-object would store for them is the index's object. That
    errs only towards an edit: Git may read as unchanged a file this names.

    A marked file that is absent, as a sparse checkout leaves each path outside it, holds nothing to lose. One that is
    not a regular file, such as a link, counts as edited, since its content is not compared. One whose presence cannot
    be told raises CleanupError, so the worktree is kept.
    """
    compared: list[tuple[str, str]] = []
    edited: list[str] = []
    for entry in git_output(services, path, "ls-files", "-v", "-s", "-z").split("\0"):
        tag, _, rest = entry.partition(" ")
        if tag != SKIP_WORKTREE_TAG and not tag.islower():
            continue
        fields, _, name = rest.partition("\t")
        mode, sha, *_ = fields.split(" ")
        target = Path(path, name)
        try:
            if not file_presence.is_occupied(target):
                continue
        except OSError as exc:
            raise CleanupError(
                f"cannot tell whether the marked file {name} of worktree {path} is there: {exc}"
            ) from exc
        if mode in REGULAR_MODES and is_plain_file(target):
            compared.append((name, sha))
        else:
            edited.append(name)
    # hash-object converts the line endings of a file whose object holds CRLF, which Git leaves alone where it decides
    # the conversion by itself, so an untouched one is told by its own bytes.
    for form in ((), ("--no-filters",)):
        compared = differing(services, path, compared, *form)
    return sorted(edited + [name for name, _ in compared])


def differing(services: Services, path: str, compared: list[tuple[str, str]], *form: str) -> list[tuple[str, str]]:
    """Each file of `compared`, given with its object in the index, that git hash-object, given `form`, hashes to
    another object."""
    if not compared:
        return []
    given = git_client.path_lines(name for name, _ in compared)
    listed = git_output(services, path, "hash-object", *form, "--stdin-paths", input_bytes=given)
    hashes = git_client.output_lines(listed)
    if len(hashes) != len(compared):
        raise CleanupError(f"git hash-object did not hash each marked file of worktree {path}")
    return [file for file, hashed in zip(compared, hashes, strict=True) if hashed != file[1]]


def held_state(services: Services, path: str) -> str:
    """What the worktree at `path` holds that its removal would lose although status shows no change, or an empty
    string: an operation under way, refs only it sees, and edits to files whose bits hide them from status.

    git worktree remove deletes the worktree's own Git directory, and with it each of these, without asking. When Git
    cannot say, the reason is why, so the worktree is kept.
    """
    try:
        under_way = operations(services, path)
        listing = git_output(services, path, "for-each-ref", "--format=%(refname)", *WORKTREE_REFS)
        edits = hidden_edits(services, path)
    except CleanupError as exc:
        return f"cannot be read for what its removal would lose: {exc}"
    refs = [ref for ref in listing.split("\n") if ref.strip()]
    held = [f"has {' and '.join(under_way)} in progress"] if under_way else []
    if refs:
        held.append(f"holds {counted(len(refs), 'ref')} only it sees: {named(refs)}")
    if edits:
        held.append(
            f"holds edits status does not show, to {counted(len(edits), 'file')} marked skip-worktree or "
            f"assume-unchanged: {named(edits)}"
        )
    return "; ".join(held)


def registered(services: Services, plan: dict[str, Any], path: str) -> bool:
    """Whether Git still lists a worktree at `path`; True when it cannot say."""
    try:
        return any(same_path(tree.path, path) for tree in list_worktrees(services, plan["repo_root"]))
    except CleanupError:
        return True


def remove_checkout(services: Services, plan: dict[str, Any], path: str, sha: str, branch: str | None = None) -> str:
    """git worktree remove, which refuses a locked worktree or one with changes: "removed", "kept" when what it holds
    keeps it, "moved" when it is no longer at `sha` on `branch`, or detached there when that is None, or is gone, and
    "refused" when Git refused or did not finish.

    A worktree is kept, asked just before the removal, when it holds what held_state names, which Git would discard
    without asking, or ignored files, which Git would delete with it, unless every one is regenerable, which the
    REMOVED fact names. A PRESERVED fact names the branch, or a detached worktree's path, with the reason it stayed.
    Git deletes the worktree's record even when it cannot delete the folder, as when a process holds it on Windows; the
    reason then says so, and the folder is left to the ORPHAN offer.
    """
    name = path if branch is None else branch

    def stays(outcome: str, why: str) -> str:
        """`outcome`, with the fact that says why, or what record_gone_worktree says when the worktree is gone."""
        if record_gone_worktree(services, plan, path, branch, sha):
            return "moved"
        record(plan, "PRESERVED", name, why)
        return outcome

    held = held_state(services, path)
    if held:
        return stays("kept", f"worktree {path} {held}")
    kept, disposed = ignored_paths(services, path, policy_of(plan))
    if kept:
        return stays("kept", kept)
    # The last thing asked: a commit made on a detached HEAD after this answer goes with the worktree.
    if not still_at(services, plan, path, sha, branch):
        if record_gone_worktree(services, plan, path, branch, sha):
            return "moved"
        if branch is None or still_at_tip(services, plan, branch, sha):
            record(plan, "PRESERVED", name, "moved")
        return "moved"
    removed = git(services, plan["repo_root"], *SHOW_UNTRACKED, "worktree", "remove", path)
    if removed.returncode != 0:
        if registered(services, plan, path):
            return stays("refused", f"Git refused to remove worktree {path}: {reason(removed)}")
        return stays(
            "refused",
            f"Git deleted worktree {path}'s record and files but not its folder: {reason(removed)}; a sweep "
            "offers what is left there as a directory Git no longer tracks",
        )
    record(plan, "REMOVED", path, "detached" if branch is None else branch, *([disposed] if disposed else []))
    return "removed"


@dataclass(frozen=True)
class Removal:
    """What remove_worktree did: whether the worktree is gone, whether Git refused its removal or the deletion of its
    branch after it, and whether nothing was done because it moved or is gone already."""

    removed: bool
    refused: bool
    moved: bool = False


def remove_worktree(
    services: Services, plan: dict[str, Any], entry: dict[str, Any], sha: str, pr: str, ask: bool = False
) -> Removal:
    """remove_checkout on the branch's worktree, then delete_merged on its branch.

    With `ask`, the branch is kept and offered for the user's confirmation instead.
    """
    outcome = remove_checkout(services, plan, entry["path"], sha, entry["branch"])
    if outcome != "removed":
        return Removal(removed=False, refused=outcome == "refused", moved=outcome == "moved")
    if ask:
        offer_line(plan, "CONFIRM_LOCAL", entry["branch"])
        return Removal(removed=True, refused=False)
    return Removal(removed=True, refused=not delete_merged(services, plan, entry["branch"], sha, pr))


def apply(plan_path: str, services: Services) -> bool:
    """Apply the plan; False when Git refused a deletion or removal."""
    plan = plan_in_scope(plan_path)
    if plan["applied"]:
        raise CleanupError(f"this plan was already applied; {SWEEP_AGAIN}")
    plan["applied"] = True
    return run_and_report(plan_path, plan, lambda: apply_plan(plan, services), APPLY_STOP)


def run_and_report(plan_path: str, plan: dict[str, Any], action: Callable[[], T], marker: str) -> T:  # noqa: UP047 - an entry point compiles as the oldest grammar it refuses
    """Run `action` on the plan, then save the plan and print its summary, also when the action failed partway.

    Every branch deleted and worktree removed before a failure is then in the summary, printed ahead of the failure.
    A failure is recorded under `marker`, one of STOP_MARKERS, and a run clears only its own marker: a confirmation
    that completes clears an earlier confirmation's stop, never the apply's, since the fast-forwards and offers a
    stopped apply did not reach never run.
    """
    plan.pop(marker, None)
    try:
        return action()
    except Exception as exc:
        plan[marker] = one_line(exc) or type(exc).__name__
        raise
    finally:
        try:
            save_plan(plan_path, plan)
        finally:
            print_summary(plan)


def apply_plan(plan: dict[str, Any], services: Services) -> bool:
    """The planned deletions, removals, and fast-forwards, then the offers; False when Git refused a deletion or
    removal."""
    root = plan["repo_root"]
    branches = {branch["name"]: branch for branch in plan["branches"]}
    located = checkouts(services, root)
    accepted = True
    for branch in plan["branches"]:
        if branch["action"] == "delete" and unchanged(services, plan, branch["name"], branch["sha"], located, None):
            accepted = delete_merged(services, plan, branch["name"], branch["sha"], branch["pr"]) and accepted
    removed: list[str] = []
    for entry in plan["worktrees"]:
        if entry["action"] != "remove":
            continue
        branch = branches[entry["branch"]]
        sha, ask = branch["sha"], branch["action"] == "remove-worktree-ask"
        if unchanged(services, plan, entry["branch"], sha, located, entry["path"]):
            outcome = remove_worktree(services, plan, entry, sha, branch["pr"], ask)
            accepted = not outcome.refused and accepted
            if outcome.removed:
                removed.append(entry["path"])
    for path in removed:
        prune_parents(plan, path)
    located = checkouts(services, root)
    for entry in plan["fastforward"]:
        if not unchanged(services, plan, entry["branch"], entry["sha"], located, entry["worktree"]):
            continue
        error = fast_forward(services, root, entry["branch"], entry["sha"], entry["target"], entry["worktree"])
        if error:
            record(plan, "PRESERVED", entry["branch"], f"fast-forward failed: {error}")
        else:
            record(plan, "FF", entry["branch"], entry["target"])
    for entry in plan["diverged"]:
        record(plan, "DIVERGED", entry["branch"], entry["ahead"], entry["behind"])
    offer(services, plan, located)
    return accepted


def offer(services: Services, plan: dict[str, Any], located: dict[str, Worktree]) -> None:
    """Offer what only the user may delete: local-only branches, with the clean worktree one is checked out in,
    detached worktrees, then the directories Git no longer tracks that are left once every removal ran. A directory
    that is part of the repository's own Git directory, or that a repository holding it tracks files in, is kept
    instead, with the reason."""
    root = plan["repo_root"]
    for branch in plan["branches"]:
        if branch["action"] == "ask-delete":
            if still_at_tip(services, plan, branch["name"], branch["sha"]):
                offer_line(plan, "CONFIRM_LOCAL", branch["name"])
        elif branch["action"] == "ask-remove-worktree" and unchanged(
            services, plan, branch["name"], branch["sha"], located, branch["worktree"]
        ):
            offer_line(plan, "CONFIRM_LOCAL", branch["name"], branch["worktree"])
    offer_detached(services, plan)
    registered = [tree.path for tree in list_worktrees(services, root)]
    found, unlisted = orphan_search(registered, plan["orphan_areas"], area_anchors(plan))
    for path in found:
        kept = git_directory_reason(services, plan, path) or tracked_reason(services, plan, path)
        if kept:
            record(plan, "PRESERVED", path, kept)
        else:
            offer_orphan(plan, path)
    for path, why in unlisted:
        record(plan, "PRESERVED", path, f"could not list it to look for directories Git no longer tracks: {why}")


def offer_orphan(plan: dict[str, Any], path: str) -> None:
    """Offer a directory Git does not track, recording what it holds, which a confirmation compares; one that cannot
    be read whole is kept instead, with the reason."""
    try:
        digest = tree_digest(Path(path))
    except OSError as exc:
        why = f"could not read all of it, so a confirmation could not tell whether it changed: {one_line(exc)}"
        if not record_gone_path(plan, path):
            record(plan, "PRESERVED", path, why)
        return
    if offer_line(plan, "ORPHAN", path):
        plan.setdefault(ORPHAN_DIGESTS, {})[path] = digest


def tree_digest(directory: Path) -> str:
    """The SHA-256 of what a directory holds, judged by each entry's metadata: a folder by its
    path and file number, and anything else, a link included, by its path, mode, size, modification time, and file
    number. No link is followed. A `.DS_Store` Finder wrote and a folder's own times are left out, since opening a
    folder in Finder changes both, and so is `st_ctime`, which on macOS and Linux moves when a hard link to the same
    file is made or removed elsewhere.

    An edit in place that keeps a file's size and puts its modification time back is not seen. An entry that cannot be
    read raises its OSError.
    """
    digest = hashlib.sha256(f"{os.lstat(directory).st_ino}\n".encode())
    pending = [(directory, "")]
    while pending:
        folder, inside = pending.pop()
        with os.scandir(folder) as listing:
            entries = sorted(listing, key=lambda entry: entry.name)
        for entry in entries:
            if is_ds_store_entry(entry):
                continue
            # Not entry.stat, which gives no file number on Windows.
            own = os.lstat(entry.path)
            path = f"{inside}/{entry.name}"
            facts: tuple[object, ...] = ("folder", path, own.st_ino)
            if is_plain_directory(entry.path, own):
                pending.append((Path(entry.path), path))
            else:
                facts = ("entry", path, own.st_mode, own.st_size, own.st_mtime_ns, own.st_ino)
            # repr quotes and escapes each name, so no two trees give the same bytes and a name that is not UTF-8 has
            # some.
            digest.update(f"{facts!r}\n".encode())
    return digest.hexdigest()


def prune_parents(plan: dict[str, Any], removed: str) -> None:
    """Remove the empty directories a removal left, never at or above the worktree areas or the repository root."""
    boundaries = [plan["worktree_area"], *plan["orphan_areas"], plan["repo_root"]]
    for directory in prune_empty_parents(removed, boundaries):
        record(plan, "PRUNED_DIR", directory)


def still_at(services: Services, plan: dict[str, Any], path: str, sha: str, branch: str | None = None) -> bool:
    """Whether the linked worktree at `path` is still at `sha`, on `branch` or, when that is None, detached."""
    for tree in list_worktrees(services, plan["repo_root"]):
        if not tree.main and same_path(tree.path, path):
            return tree.branch == branch and tree.head == sha
    return False


def may_be_there(path: str) -> bool:
    """Whether something is at `path`, or that cannot be told."""
    try:
        return file_presence.is_occupied(Path(path))
    except OSError:
        return True


def record_gone_path(plan: dict[str, Any], path: str) -> bool:
    """Whether nothing is at `path`, which a fact then says; what cannot be told is not gone."""
    if may_be_there(path):
        return False
    record(plan, "ALREADY_REMOVED", path)
    return True


def record_gone_worktree(
    services: Services, plan: dict[str, Any], path: str, branch: str | None = None, sha: str = ""
) -> bool:
    """Whether the worktree at `path` is gone: Git lists none there and nothing is there. Facts then say that it is
    already removed and, for the worktree of a `branch` judged at `sha`, what became of the branch, which stays when it
    is still there, since nobody was asked about it without its worktree. What cannot be told is not gone."""
    if may_be_there(path) or registered(services, plan, path):
        return False
    record(plan, "ALREADY_REMOVED", path)
    if branch is not None and still_at_tip(services, plan, branch, sha):
        record(plan, "PRESERVED", branch, "its worktree is gone")
    return True


def record_moved_worktree(services: Services, plan: dict[str, Any], path: str) -> None:
    """Say what became of a detached worktree that is not as the plan judged it: already removed when it is gone, else
    kept, as it moved."""
    if not record_gone_worktree(services, plan, path):
        record(plan, "PRESERVED", path, "moved")


def offer_detached(services: Services, plan: dict[str, Any]) -> None:
    """Offer each detached worktree the plan found clean and reachable, when it has not moved since."""
    for entry in plan["worktrees"]:
        if entry["branch"] is None and entry["action"] == "ask":
            if still_at(services, plan, entry["path"], entry["sha"]):
                offer_line(plan, "CONFIRM_DETACHED", entry["path"], entry["sha"])
            else:
                record_moved_worktree(services, plan, entry["path"])


def holds_checkout(directory: Path, registered: list[str]) -> bool:
    """Whether a registered worktree, a `.git` entry of any repository or worktree, or a bare repository, `directory`
    itself included, is inside `directory`, the worktree in any spelling a file system may merge.

    A `.git` entry is recognized as the directory holding it compares names, so `.GIT` is one where that directory
    folds case. Links are never followed. A directory that cannot be read counts as holding one, so it is never
    reported.
    """
    if any(refused_in(path, directory) for path in registered):
        return True
    pending = [directory]
    while pending:
        folder = pending.pop()
        try:
            children = list(folder.iterdir())
        except OSError:
            return True
        if any(name_key(child.name, folder) == ".git" for child in children) or is_git_directory(children, folder):
            return True
        pending += [child for child in children if is_plain_directory(child)]
    return False


def is_git_directory(children: list[Path], folder: Path) -> bool:
    """Whether `folder`, whose entries are `children`, is itself a Git directory, as a bare repository is. A folder that
    is none but holds all of GIT_DIRECTORY_NAMES counts as one, so it is kept."""
    names = {name_key(child.name, folder) for child in children}
    return {name_key(name, folder) for name in GIT_DIRECTORY_NAMES} <= names


def is_checkout(directory: Path, registered: list[str]) -> bool:
    """Whether `directory` is itself a registered worktree, in any spelling a file system may merge, holds a `.git`
    entry, or is a bare repository. One that cannot be told raises its OSError."""
    if any(refused_in(path, directory) and refused_in(directory, path) for path in registered):
        return True
    if file_presence.is_occupied(directory / ".git"):
        return True
    return is_git_directory(list(directory.iterdir()), directory)


def linkless_below(path: str, anchor: str) -> bool:
    """Whether `path` lies lexically below `anchor` and every component from the anchor down, `path` included, is a
    plain directory: no link or junction, so the path resolves where it reads."""
    # Lexical, like prune_empty_parents: Path.resolve would follow the very links this looks for.
    path, anchor = os.path.abspath(path), os.path.abspath(anchor)  # noqa: PTH100 - lexical, as the comment says
    relative = relative_within(path, anchor, strict=True)
    if relative is None:
        return False
    parts = relative.parts
    current = Path(anchor)
    for part in parts:
        current /= part
        if not is_plain_directory(current):
            return False
    return True


def searchable_areas(areas: list[str], anchors: list[str]) -> list[str]:
    """The worktree areas the orphan search may enter: each with no link or junction below the innermost anchor, the
    repository root or the folder holding the worktree area, that holds it, and neither the repository root nor a
    folder holding it, whose folders are the repository's own. Any other area is skipped."""
    found = []
    for area in areas:
        if around_root(area, anchors):
            continue
        holding = [anchor for anchor in anchors if strictly_inside(area, anchor, lexical=True)]
        if holding and linkless_below(area, max(holding, key=len)):
            found.append(area)
    return found


def around_root(area: str, anchors: list[str]) -> bool:
    """Whether a worktree area is the repository root, the first of `anchors`, or holds it, as given or resolved
    through links: the area named after a repository kept at that very path is its root."""
    return refused_in(anchors[0], area)


def area_anchors(plan: dict[str, Any]) -> list[str]:
    """Where the worktree areas hang from: the repository root first, and the folder holding the shared worktree
    area."""
    return [plan["repo_root"], str(Path(plan["worktree_area"]).parent)]


def orphan_directories(registered: list[str], areas: list[str], anchors: list[str]) -> list[str]:
    """The directories under the worktree areas that Git no longer tracks, as orphan_search finds them."""
    return orphan_search(registered, areas, anchors)[0]


def orphan_search(
    registered: list[str], areas: list[str], anchors: list[str]
) -> tuple[list[str], list[tuple[str, str]]]:
    """The directories under the worktree areas that Git no longer tracks, the outermost of each, and each directory
    the search could not list, with why, which may hold more.

    Such a directory is no registered worktree, has no `.git` entry, and holds no worktree or repository, as a
    worktree whose removal Git finished but Windows could not complete leaves behind. A directory that holds a
    worktree is searched instead, and a link is neither followed nor reported: one inside an area, and one on the
    way to it from `anchors`, which skips the area (searchable_areas). An area that is itself a repository or a
    worktree (is_checkout) is skipped too, since every folder in it is that checkout's own, and a bare repository inside
    an area is never searched. A directory whose `.git` entry cannot be told
    about is never reported, as holds_checkout never reports one it cannot read, and a directory the search cannot
    list is named with the reason, so the report never reads it as holding no leftover.
    """
    found: list[str] = []
    unlisted: list[tuple[str, str]] = []

    def search(directory: Path) -> None:
        try:
            children = sorted(directory.iterdir(), key=lambda path: path.name.casefold())
        except OSError as exc:
            unlisted.append((directory.as_posix(), one_line(exc)))
            return
        if is_git_directory(children, directory):
            return
        for child in children:
            if not is_plain_directory(child) or has_git_entry(child):
                continue
            # The worktree itself, in any spelling a file system may merge, is never searched either.
            if any(refused_in(path, child) and refused_in(child, path) for path in registered):
                continue
            if holds_checkout(child, registered):
                search(child)
            else:
                found.append(child.as_posix())

    for area in searchable_areas(areas, anchors):
        try:
            own = is_checkout(Path(area), registered)
        except OSError as exc:
            unlisted.append((Path(area).as_posix(), one_line(exc)))
            continue
        if not own:
            search(Path(area))
    return found, unlisted


def has_git_entry(directory: Path) -> bool:
    """Whether a `.git` entry is in `directory`; True when its presence cannot be told."""
    try:
        return file_presence.is_occupied(directory / ".git")
    except OSError:
        return True


def holding_repositories(path: str, anchors: list[str]) -> list[str]:
    """Every directory holding `path` that has a `.git` entry, from the outermost anchor holding it, itself included,
    down to its parent: the swept repository for its own area, and a repository such as one named like the shared
    worktree area. A `.git` entry whose presence cannot be told raises the stat's OSError."""
    # Lexical, like linkless_below, which the search already held for every component below the anchor.
    path = os.path.abspath(path)  # noqa: PTH100 - lexical, as the comment says
    holding = [anchor for anchor in anchors if strictly_inside(path, anchor, lexical=True)]
    if not holding:
        return []
    current = Path(os.path.abspath(min(holding, key=len)))  # noqa: PTH100 - lexical, as the comment says
    relative = relative_within(path, current, strict=True)
    found = []
    for part in () if relative is None else relative.parts:
        if file_presence.is_occupied(current / ".git"):
            found.append(current.as_posix())
        current /= part
    return found


def tracked_reason(services: Services, plan: dict[str, Any], path: str) -> str:
    """Why an orphan candidate stays: a repository holding it tracks files in it, as `git ls-files` lists them, or
    Git could not say, or which directories holding it are repositories cannot be told; empty when no repository
    holding it tracks any file in it.

    The pathspec is literal and matches in any letter case, so a folder Git tracks under another case is kept too.
    """
    try:
        holders = holding_repositories(path, area_anchors(plan))
    except OSError as exc:
        return f"could not tell which directories holding it are repositories: {one_line(exc)}"
    for holder in holders:
        relative = Path(os.path.relpath(path, holder)).as_posix()
        listed = git(services, holder, "ls-files", "-z", "--", f":(literal,icase){relative}")
        if listed.returncode != 0:
            return f"could not ask Git whether {holder} tracks files in it: {reason(listed)}"
        files = [entry for entry in listed.stdout.split("\0") if entry]
        if files:
            return f"Git tracks {counted(len(files), 'file')} in it, in {holder}: {named(files)}"
    return ""


def git_directory_reason(services: Services, plan: dict[str, Any], path: str) -> str:
    """Why an orphan candidate stays, whatever area it was found in: it is, holds, or lies in the Git directory every
    worktree of the repository shares, or where that is cannot be told; empty when it is apart from it."""
    try:
        common = services.git.rev_parse_path("--git-common-dir", directory=plan["repo_root"])
    except git_client.GitError as exc:
        return f"could not ask Git where the repository's own Git directory is: {one_line(exc)}"
    if common is None:
        return "Git names no Git directory for the repository"
    if overlaps(path, common):
        return f"it is, holds, or lies in the repository's own Git directory {common.as_posix()}"
    return ""


def misplaced_reason(services: Services, plan: dict[str, Any], path: str) -> str:
    """Why an offered orphan directory may not be deleted where it lies: it is a link or, resolved through any link,
    inside no area the search enters, resolved the same way, or whether it enters one cannot be told; empty when it is
    a plain directory inside one."""
    anchors, areas = area_anchors(plan), plan["orphan_areas"]
    plain = is_plain_directory(Path(path))
    holding = [area for area in searchable_areas(areas, anchors) if plain and strictly_inside(path, area)]
    if holding:
        registered = [tree.path for tree in list_worktrees(services, plan["repo_root"])]
        try:
            if all(is_checkout(Path(area), registered) for area in holding):
                return "the worktree area it lies in is itself a repository or a worktree"
        except OSError as exc:
            return f"could not tell whether the worktree area it lies in is itself a repository: {one_line(exc)}"
        return ""
    if plain and any(strictly_inside(path, area) and around_root(area, anchors) for area in areas):
        return "the worktree area it lies in is the repository's own folder or holds it"
    return "it resolves outside the worktree areas"


def still_untracked(services: Services, plan: dict[str, Any], path: str) -> bool:
    """Whether the search still finds the directory, or finds a folder around it with no link between the two, such as
    the one that held it beside a worktree this run removed; nothing in a directory found is or holds a worktree."""
    registered = [tree.path for tree in list_worktrees(services, plan["repo_root"])]
    found = orphan_directories(registered, plan["orphan_areas"], area_anchors(plan))
    return any(same_path(path, outermost) or linkless_below(path, outermost) for outermost in found)


def remove_detached(services: Services, plan: dict[str, Any], path: str, sha: str) -> bool:
    """Remove an offered detached worktree that has not moved and whose commit is still on the default branch or a
    remote branch.

    True when it was removed or is gone already, or stays because it moved or its commit is no longer on such a branch;
    False when Git refused or did not finish the removal, or what the worktree holds kept it.
    """
    if not still_at(services, plan, path, sha):
        record_moved_worktree(services, plan, path)
        return True
    default = plan["default"]["name"]
    if not reachable(services, plan["repo_root"], sha, default_refs(default)[0], REMOTE_REFS):
        if not record_gone_worktree(services, plan, path):
            record(plan, "PRESERVED", path, f"its commit {sha[:12]} is no longer on {default} or a remote branch")
        return True
    outcome = remove_checkout(services, plan, path, sha)
    if outcome == "moved":
        return True
    if outcome != "removed":
        return False
    prune_parents(plan, path)
    return True


def changed_since_offer(plan: dict[str, Any], path: str) -> tuple[str, bool] | None:
    """Why an offered orphan directory is not shown to hold what it held when the sweep offered it, and whether that
    is because it differs, rather than because the plan or the directory cannot tell; None when it holds the same."""
    offered = plan.get(ORPHAN_DIGESTS, {}).get(path)
    if offered is None:
        return f"this plan does not record what it held when it was offered; {SWEEP_AGAIN}", False
    try:
        held = tree_digest(Path(path))
    except OSError as exc:
        return f"could not tell whether it still holds what the sweep offered: {one_line(exc)}", False
    return None if held == offered else (f"it no longer holds what the sweep offered; {SWEEP_AGAIN}", True)


def delete_orphan(services: Services, plan: dict[str, Any], path: str) -> bool:
    """Delete an offered orphan directory that is still one and still holds what the sweep offered.

    True when it was deleted or is gone already, or stays because Git tracks it as a worktree or repository again or it
    no longer holds what the sweep offered, as after a deletion that failed partway; False when deleting it failed, a
    file is there now, whether it is still there or still holds that cannot be told, or misplaced_reason,
    git_directory_reason, or tracked_reason names why it may not be deleted. Where it lies is asked before anything is
    read in it, so the deletion never reaches a directory the search did not, and what it holds last. A change made
    while its tree_digest is read or the deletion runs is not seen.
    """

    def stays(finished: bool, why: str) -> bool:
        """`finished`, with the fact that says why, unless nothing is there by now: then that, and True."""
        if record_gone_path(plan, path):
            return True
        record(plan, "PRESERVED", path, why)
        return finished

    try:
        present = file_presence.is_occupied(Path(path))
        file_presence.is_directory(Path(path))
    except file_presence.NotADirectory:
        return stays(False, "it is not a directory any more")
    except OSError as exc:
        return stays(False, f"could not tell whether it is still there: {one_line(exc)}")
    if not present:
        record(plan, "ALREADY_REMOVED", path)
        return True
    if own := misplaced_reason(services, plan, path) or git_directory_reason(services, plan, path):
        return stays(False, own)
    if not still_untracked(services, plan, path):
        return stays(True, "no longer a directory Git does not track")
    if tracked := tracked_reason(services, plan, path):
        return stays(False, tracked)
    if (changed := changed_since_offer(plan, path)) is not None:
        why, differs = changed
        return stays(differs, why)
    try:
        remove_tree(Path(path))
    except OSError as exc:
        return stays(False, f"could not delete it: {one_line(exc)}")
    record(plan, "DELETED_DIR", path)
    prune_parents(plan, path)
    return True


def settle(plan: dict[str, Any], name: str, finished: bool) -> None:
    """Keep under CONFIRMATION_REFUSED each offered branch or path a confirmation tried and did not carry out, as when
    Git refused it, until a later confirmation does, so the report counts it as an error meanwhile."""
    pending = [known for known in plan.get(CONFIRMATION_REFUSED, []) if known != name]
    if not finished:
        pending.append(name)
    if pending:
        plan[CONFIRMATION_REFUSED] = pending
    else:
        plan.pop(CONFIRMATION_REFUSED, None)


def remove_directories(plan_path: str, paths: list[str], services: Services) -> bool:
    """Remove the confirmed detached worktrees and orphan directories the plan offered; False when any stayed."""
    plan = plan_in_scope(plan_path)
    if not plan["applied"]:
        raise CleanupError(f"this plan was not applied by a sweep; {SWEEP_AGAIN}")

    def remove() -> bool:
        done = [fields[0] for kind in ("REMOVED", "DELETED_DIR") for fields in events(plan, kind)]
        detached = {fields[0]: fields[1] for fields in events(plan, "CONFIRM_DETACHED")}
        orphans = [fields[0] for fields in events(plan, "ORPHAN")]
        succeeded = True
        for path in dict.fromkeys(paths):
            offered = next((known for known in [*detached, *orphans] if same_path(known, path)), None)
            if offered is None:
                record(plan, "PRESERVED", path, "not a detached worktree or orphan directory offered by this plan")
                succeeded = False
                continue
            if any(same_path(offered, gone) for gone in done):
                # Printed, never recorded: the plan's REMOVED or DELETED_DIR fact already counts it, and nothing stays.
                emit("ALREADY_REMOVED", path)
                finished = True
            elif offered in detached:
                finished = remove_detached(services, plan, offered, detached[offered])
            else:
                finished = delete_orphan(services, plan, offered)
            settle(plan, offered, finished)
            succeeded = finished and succeeded
        return succeeded

    return run_and_report(plan_path, plan, remove, CONFIRMATION_STOP)


def confirm(plan_path: str, names: list[str], services: Services, force: bool) -> bool:
    """Delete the confirmed branches the plan offered; False when Git refused any deletion."""
    plan = plan_in_scope(plan_path)
    if not plan["applied"]:
        raise CleanupError(f"this plan was not applied by a sweep; {SWEEP_AGAIN}")
    states = {branch["name"]: branch["pr"] for branch in plan["branches"]}
    worktrees: dict[str, str] = {}
    if force:
        eligible = {fields[0]: fields[1] for fields in events(plan, "UNMERGED")}
        refusal = "not reported UNMERGED by this plan"
    else:
        # Only a branch the offer named in a CONFIRM_LOCAL event, never one the plan merely planned to ask about: an
        # apply that stopped before its offers ran offered none. A local-only branch and a closed pull request's
        # branch, offered once its worktree is gone, are named alone; a local-only branch in a clean worktree with the
        # worktree's path, to be removed with it.
        offered = events(plan, "CONFIRM_LOCAL")
        alone = {fields[0] for fields in offered if len(fields) == 1}
        worktrees = {fields[0]: fields[1] for fields in offered if len(fields) > 1}
        eligible = {
            branch["name"]: branch["sha"]
            for branch in plan["branches"]
            if (branch["action"] in ("ask-delete", "remove-worktree-ask") and branch["name"] in alone)
            or (branch["action"] == "ask-remove-worktree" and branch["name"] in worktrees)
        }
        refusal = "not a local-only or closed branch offered by this plan"

    def delete() -> bool:
        located = checkouts(services, plan["repo_root"])
        succeeded = True
        for name in dict.fromkeys(names):
            if name not in deleted(plan) and name not in eligible:
                record(plan, "PRESERVED", name, refusal)
                succeeded = False
                continue
            finished = True
            if name in deleted(plan):
                # Printed, never recorded: the plan's DELETED fact already counts it, and nothing stays.
                emit("ALREADY_DELETED", name)
            elif not unchanged(services, plan, name, eligible[name], located, worktrees.get(name)):
                pass  # it moved or is gone: nothing is left to do, as its fact says
            elif force:
                finished = delete_branch(services, plan, name, eligible[name])
            elif name in worktrees:
                entry = {"path": worktrees[name], "branch": name}
                outcome = remove_worktree(services, plan, entry, eligible[name], states[name])
                if outcome.removed:
                    prune_parents(plan, worktrees[name])
                finished = outcome.moved or (outcome.removed and not outcome.refused)
            else:
                finished = delete_merged(services, plan, name, eligible[name], states[name])
            settle(plan, name, finished)
            succeeded = finished and succeeded
        return succeeded

    return run_and_report(plan_path, plan, delete, CONFIRMATION_STOP)


# summary --------------------------------------------------------------------------------------------------------


def summary_row(label: str, items: list[str], suffix: str = "") -> str:
    """The row a summary prints for `label`: the count, then the items, comma-separated, each holding the separator or
    a double quote in double quotes with JSON's escapes, as `quoted` gives it, so a path, branch, or reason holding
    ", " never reads as two items."""
    shown_items = [quoted(item) if ", " in item or '"' in item else item for item in items]
    value = f"{len(items)} — {', '.join(shown_items)}{suffix}" if items else "0"
    return f"  {(label + ':').ljust(SUMMARY_WIDTH - 1)} {value}"


def summary_items(plan: dict[str, Any]) -> dict[str, list[str]]:
    """Every list the summary reports, by label; all empty means nothing happened and nothing was kept."""
    removed_branches = deleted(plan) | {fields[0] for fields in events(plan, "ALREADY_DELETED")}
    unmerged = [fields[0] for fields in events(plan, "UNMERGED") if fields[0] not in removed_branches]
    closed = closed_branches(plan)
    offered = [
        fields
        for fields in events(plan, "CONFIRM_LOCAL")
        if fields[0] not in removed_branches and fields[0] not in unmerged
    ]
    removed_paths = [
        fields[0] for kind in ("REMOVED", "DELETED_DIR", "ALREADY_REMOVED") for fields in events(plan, kind)
    ]
    detached = [
        f"{entry['path']} ({entry['detail']})"
        for entry in plan["worktrees"]
        if entry["branch"] is None
        and (entry["action"] in ("keep", "ask") or (entry["action"] == "protected" and entry["detail"]))
        and not any(same_path(entry["path"], path) for path in removed_paths)
    ]
    orphans = [
        fields[0] for fields in events(plan, "ORPHAN") if not any(same_path(fields[0], path) for path in removed_paths)
    ]
    dirty = [
        f"{entry['path']} ({entry['branch']}; {entry['action'].split(':')[1]} changed)"
        if entry["action"].startswith("dirty:")
        else f"{entry['path']} ({entry['branch']}; {entry['detail']})"
        for entry in plan["worktrees"]
        if entry["action"].startswith("dirty:") or entry["action"] == "held"
    ]
    unknown = [
        f"{branch['name']} ({branch['detail'].removeprefix('pr-unknown: ')})"
        for branch in plan["branches"]
        if branch["pr"] == "UNKNOWN"
    ]
    unmatched = [branch["name"] for branch in plan["branches"] if branch["pr"] == "UNMATCHED"]
    synced = plan.get("sync") or {}  # absent from a plan built outside a sweep
    kept_back = [(entry["branch"], entry["behind"], entry["reason"]) for entry in plan["fastforward_skipped"]]
    if synced.get("fast_forward", [""])[0] == "failed":
        kept_back.insert(0, (plan["default"]["name"], synced["behind"], synced["fast_forward"][1]))
    skipped = [f"{name} ({f'behind {behind}; ' if behind else ''}{why})" for name, behind, why in kept_back]
    return {
        "Branches deleted": [fields[0] for fields in events(plan, "DELETED")],
        "Worktrees removed": [f"{path} ({'; '.join(rest)})" for path, *rest in events(plan, "REMOVED")],
        "Branches fast-forwarded": [fields[0] for fields in events(plan, "FF")],
        "Fast-forward skipped": skipped,
        "Diverged (manual)": [
            f"{name} (ahead {ahead}; behind {behind})" for name, ahead, behind in events(plan, "DIVERGED")
        ],
        "Dirty worktrees skipped": dirty,
        "PR status unverified": unknown,
        "PR history unmatched": unmatched,
        "Unmerged (kept)": unmerged,
        "Local-only (kept)": [
            f"{name} (in worktree {where[0]})"
            if where and not any(same_path(where[0], path) for path in removed_paths)
            else name
            for name, *where in offered
            if name not in closed
        ],
        "Closed PR (kept)": [fields[0] for fields in offered if fields[0] in closed],
        "Detached (kept)": detached,
        "Orphans (kept)": orphans,
        "Orphans deleted": [fields[0] for fields in events(plan, "DELETED_DIR")],
        "Preserved": [f"{name}: {why}" for name, why in events(plan, "PRESERVED")],
        "Open PR (kept)": [branch["name"] for branch in plan["branches"] if branch["pr"] == "OPEN"],
        "Empty directories removed": [fields[0] for fields in events(plan, "PRUNED_DIR")],
    }


def summary_lines(plan: dict[str, Any]) -> list[str]:
    items = summary_items(plan)
    protected = [entry for entry in plan["worktrees"] if entry["action"] == "protected"]
    stopped = stop_reason(plan)
    heading = f"cleanup stopped partway ({stopped}); done before it" if stopped else "cleanup complete"
    lines = [
        f"{plan['repo_name']} {heading}:",
        f"  {'Default branch:'.ljust(SUMMARY_WIDTH - 1)} {plan['default']['name']} ({default_notes(plan)})",
        summary_row("Branches deleted", items["Branches deleted"]),
        summary_row("Worktrees removed", items["Worktrees removed"]),
        summary_row("Branches fast-forwarded", items["Branches fast-forwarded"]),
        summary_row("Diverged (manual)", items["Diverged (manual)"]),
        summary_row("Dirty worktrees skipped", items["Dirty worktrees skipped"]),
        summary_row("PR status unverified", items["PR status unverified"], " (kept)"),
        summary_row("PR history unmatched", items["PR history unmatched"], " (kept)"),
        f"  {'Protected worktrees:'.ljust(SUMMARY_WIDTH - 1)} {len(protected)} (preserved)",
    ]
    lines.extend(
        summary_row(label, items[label])
        for label in (
            "Fast-forward skipped",
            "Unmerged (kept)",
            "Local-only (kept)",
            "Closed PR (kept)",
            "Detached (kept)",
            "Orphans (kept)",
            "Orphans deleted",
            "Preserved",
            "Open PR (kept)",
            "Empty directories removed",
        )
        if items[label]
    )
    return lines


def default_notes(plan: dict[str, Any]) -> str:
    """The default branch's status, then what the sweep's sync did to it, then how it was found when origin/HEAD
    named a branch origin lacks."""
    synced = plan.get("sync") or {}
    notes = [plan["default"]["status"]]
    if synced.get("fast_forward", [""])[0] == "forwarded":
        notes.append("fast-forwarded")
    if synced.get("checkout") == "switched":
        notes.append("switched to it")
    elif synced.get("checkout") == "failed":
        notes.append("switch to it failed")
    if synced and synced["default"]["note"]:
        notes.append(synced["default"]["note"])
    return "; ".join(notes)


def is_quiet(plan: dict[str, Any]) -> bool:
    """Nothing changed and nothing needs the user: its summary would only say the default branch is up to date."""
    return default_notes(plan) == "up to date" and not stop_reason(plan) and not any(summary_items(plan).values())


def stop_reason(plan: dict[str, Any]) -> str | None:
    """Why the latest run on the plan that has not since been completed stopped partway: a confirmation's stop, else
    the apply's, which no later run clears; None when none did."""
    reason: str | None = plan.get(CONFIRMATION_STOP) or plan.get(APPLY_STOP)
    return reason


def print_summary(plan: dict[str, Any]) -> None:
    for line in summary_lines(plan):
        emit("SUMMARY", line)


# sweep ----------------------------------------------------------------------------------------------------------


def new_plans_directory() -> Path:
    """A new temporary directory for a sweep's plan files and record."""
    return Path(tempfile.mkdtemp(prefix="repo-cleanup-plans-", dir=private_folder.temporary_directory()))


def recorded_location(directory: str) -> Path:
    """The directory an earlier sweep printed and recorded its repositories in, for a sweep that adds to its record.

    Only a directory holding a sweep's record is accepted, so the agent can name no other place for a sweep to write,
    and never one inside a skills directory: a file left inside a skill directory makes the deployer see that skill as
    modified and stop updating it, and a record copied there would otherwise make it a place a sweep writes.
    """
    located = Path(directory)
    root = skills_directory_holding(located)
    if root is not None:
        raise CleanupError(
            f"{directory} is inside the skills directory {root}; name the directory a sweep printed as PLANS"
        )
    read_record(located)
    return located


def applied_plan(path: Path | None) -> str | None:
    """The plan file of a repository whose apply started, so its summary and confirmations stay usable."""
    if path is None:
        return None
    try:
        return path.as_posix() if load_plan(path)["applied"] else None
    except CleanupError:
        return None


def sweep_repository(
    root: str,
    repos_root: str,
    plans: str,
    services: Services,
    skip_checkout: bool = False,
    policy: Policy | None = None,
) -> dict[str, Any]:
    """sync, plan, and apply one repository, capturing its lines. Runs on a sweep worker thread."""
    lines: list[str] = []
    _capture.lines = lines
    plan_path: Path | None = None
    refused = False
    try:
        refuse_unprintable(root)
        synced = sync(root, skip_checkout, services)
        if isinstance(synced, str):
            state = synced
        else:
            plan = build_plan(root, repos_root, services, DefaultBranch(**synced["default"]), policy)
            plan["sync"] = synced
            plan_path = Path(plans) / f"{Path(root).name}.json"
            save_plan(plan_path, plan)
            refused = not apply(str(plan_path), services)
            state = "quiet" if is_quiet(load_plan(plan_path)) else "cleaned"
    except (CleanupError, OSError) as exc:
        emit("ERROR", exc)
        state = "error"
    except GitUnavailable as exc:
        emit("ERROR", exc)
        state = "git-failed"
    except Exception as exc:  # noqa: BLE001 - a defect in one repository's run must not discard every other repository's report
        emit("ERROR", f"unexpected {type(exc).__name__}: {exc}")
        state = "error"
    finally:
        _capture.lines = None
    return {"root": root, "lines": lines, "state": state, "plan": applied_plan(plan_path), "refused": refused}


def refuse_unprintable(root: str) -> None:
    """Raise CleanupError for a repository whose path a command cannot take back as printed (`pass_back_refusal`),
    before anything runs in it: the agent passes the printed REPO back as --skip-checkout and --aborted, and its plan
    file is named for it, so the path printed would name another folder."""
    if (why := pass_back_refusal(root, one_line)) is not None:
        raise CleanupError(
            f"the repository path {root!r} {why}, so the REPO printed would name another folder; nothing ran in it"
        )


def passed_on(line: str, result: dict[str, Any]) -> bool:
    """Whether the sweep prints a repository's line: what the agent acts on or reports, without the step chatter.

    What sync did to the default branch is in the plan's summary, so its lines are printed only when no plan summary
    follows; a failed checkout is always printed.
    """
    kind, *fields = line.split("\t")
    if kind == "SUMMARY":
        state: str = result["state"]
        return state != "quiet"
    if kind == "CHECKOUT" and fields[0] == "failed":
        return True
    if kind in SYNC_KINDS:
        return result["plan"] is None and fields[0] in SYNC_KINDS[kind]
    return kind in SWEEP_KINDS


def policy_lines(policy: Policy) -> list[str]:
    """The lines saying which lists the sweep used: POLICY, with `defaults` or `defaults+additions` and the shipped
    file, then ADDED for each addition used and REFUSED_ENTRY for each refused one, with its reason, each naming its
    list: regenerable, regenerable-files, or protected."""
    regenerable, protected = policy.added_regenerable(), list(policy.added_protected)
    files = policy.added_regenerable_files()
    lists = "defaults+additions" if regenerable or files or protected else "defaults"
    lines = [fields_line("POLICY", lists, cleanup_policy.POLICY_FILE.as_posix())]
    lines += [fields_line("ADDED", "regenerable", entry) for entry in regenerable]
    lines += [fields_line("ADDED", "regenerable-files", name) for name in files]
    lines += [fields_line("ADDED", "protected", prefix) for prefix in protected]
    lines += [fields_line("REFUSED_ENTRY", "regenerable", entry.entry, entry.reason) for entry in policy.refused]
    lines += [
        fields_line("REFUSED_ENTRY", "regenerable-files", entry.entry, entry.reason) for entry in policy.refused_files
    ]
    return lines


def sweep(
    target: str | None,
    repos_root: str,
    plans: Path | None,
    services: Services,
    skip_checkout: bool = False,
    policy: Policy | None = None,
) -> int:
    """Clean every repository at once; print each one's decisions, failures, and summary in discovery order.

    The seals folder and the GitHub CLI's access are checked before the plans directory is created, so a sweep that
    cannot start, or could not seal its plans, leaves nothing behind and syncs nothing. Each repository is synced,
    planned, and applied in turn, re-checking every recorded branch tip. A failure in one repository never stops the
    others: every result is reported, and the sweep exits 1 when any repository needs the agent or Git refused a
    deletion or removal in one. skip_checkout cleans a dirty main worktree without switching its branch. `policy`,
    the shipped lists alone when None, decides what a worktree's removal may delete and which branches are protected;
    the lines naming it follow PLANS.
    """
    policy = policy or cleanup_policy.configured()
    seals_folder()
    repositories = discover(target, repos_root, services)
    directory = plans or new_plans_directory()
    entries = read_record(directory)[0] if plans else []
    emit("PLANS", directory.as_posix())
    used = policy_lines(policy)
    for line in used:
        print_line(line)
    with ThreadPoolExecutor(max_workers=max(1, min(SWEEP_WORKERS, len(repositories)))) as pool:
        results = list(
            pool.map(
                lambda root: sweep_repository(root, repos_root, str(directory), services, skip_checkout, policy),
                repositories,
            )
        )
    states: dict[str, int] = {}
    for result in results:
        states[result["state"]] = states.get(result["state"], 0) + 1
        emit("REPO", result["root"], result["state"])
        if result["plan"]:
            emit("PLAN", result["plan"])
        for line in result["lines"]:
            if passed_on(line, result):
                print_line(line)
    emit(
        "SWEPT",
        len(results),
        *(f"{state}={states.get(state, 0)}" for state in SWEEP_STATES),
    )
    write_record(directory, entries, results, used)
    return 0 if set(states) <= {"cleaned", "quiet"} and not any(result["refused"] for result in results) else 1


# report ---------------------------------------------------------------------------------------------------------


def recorded_lines(result: dict[str, Any]) -> list[str]:
    """The lines the report repeats for a repository no plan holds the summary of."""
    if result["plan"]:
        return []
    return [line for line in result["lines"] if line.split("\t")[0] in RECORDED_KINDS and passed_on(line, result)]


def write_record(
    directory: Path, entries: list[dict[str, Any]], results: list[dict[str, Any]], policy: list[str]
) -> None:
    """Record each swept repository's state and plan in the plans directory, replacing what an earlier sweep there
    recorded for it, as sweeping a dirty repository again does, and keeping every other repository in its place, with
    the lines naming the lists the latest sweep used. `refused` keeps that Git refused a deletion or removal the apply
    tried, which made the sweep exit 1 and which no later command retries."""
    for result in results:
        entry = {
            "root": result["root"],
            "state": result["state"],
            "plan": result["plan"],
            "lines": recorded_lines(result),
            "refused": result["refused"],
        }
        index = next((i for i, known in enumerate(entries) if same_path(known["root"], entry["root"])), None)
        if index is None:
            entries.append(entry)
        else:
            entries[index] = entry
    save_plan(
        directory / SWEEP_RECORD,
        {"schema_version": RECORD_SCHEMA_VERSION, "repositories": entries, "policy": policy},
    )


def is_entry(entry: Any) -> bool:
    return (
        isinstance(entry, dict)
        and isinstance(entry.get("root"), str)
        and entry.get("state") in SWEEP_STATES
        and (entry.get("plan") is None or isinstance(entry.get("plan"), str))
        and isinstance(entry.get("lines"), list)
        and all(isinstance(line, str) for line in entry["lines"])
        and isinstance(entry.get("refused", False), bool)
    )


def read_record(directory: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """The recorded repositories, and the lines naming the lists the latest sweep used, from the record as a sweep
    last saved it."""
    path = directory / SWEEP_RECORD
    try:
        present = file_presence.is_present(path)
    except OSError as exc:
        raise CleanupError(f"cannot read the sweep record {path}: {exc}") from exc
    if not present:
        raise CleanupError(
            f"{directory} holds no sweep record {SWEEP_RECORD}; name the directory a sweep printed as PLANS"
        )
    data = read_sealed(path, "sweep record")
    try:
        record = parse_saved(data)
    except ValueError as exc:
        raise CleanupError(f"cannot read the sweep record {path}: {exc}") from exc
    if (
        not isinstance(record, dict)
        or type(record.get("schema_version")) is not int
        or record["schema_version"] != RECORD_SCHEMA_VERSION
        or not isinstance(record.get("repositories"), list)
        or not all(is_entry(entry) for entry in record["repositories"])
        or not isinstance(record.get("policy"), list)
        or not all(isinstance(line, str) for line in record["policy"])
    ):
        raise CleanupError(f"{path} is not a repo-cleanup sweep record")
    repositories: list[dict[str, Any]] = record["repositories"]
    return repositories, record["policy"]


def aborted_entries(entries: list[dict[str, Any]], aborted: list[str]) -> list[dict[str, Any]]:
    """The recorded repositories the user aborted; refused unless each named one was left dirty and every other
    dirty one was swept again."""
    for name in aborted:
        if not any(same_path(entry["root"], name) and entry["state"] == "dirty" for entry in entries):
            raise CleanupError(
                f"{name} was not left dirty by a sweep of this directory; name only a repository you aborted"
            )
    dropped = [entry for entry in entries if any(same_path(entry["root"], name) for name in aborted)]
    waiting = [entry["root"] for entry in entries if entry["state"] == "dirty" and entry not in dropped]
    if waiting:
        raise CleanupError(
            f"still dirty: {listed(waiting)}; sweep each again with --skip-checkout and the same --record, or name "
            "it with --aborted"
        )
    return dropped


def main_differences(plan: dict[str, Any], services: Services) -> list[str]:
    """How a planned repository's main worktree now differs from a clean checkout of its default branch at the commit
    origin's holds, each a sentence hub_state.py gives, or one naming git's reason where git could not read it: a write
    a session made there by mistake shows here."""
    root = Path(plan["repo_root"])
    try:
        found = hub_state.differences(services.git, root, plan["default"]["name"])
    except git_client.GitError as exc:
        return [f"it could not be read: {exc}"]
    return [difference.text for difference in found]


def report(directory: Path, aborted: list[str], services: Services | None = None) -> int:
    """Print each repository's current summary, then the closing count, from what the sweeps there recorded.

    A plan's summary is its latest: every command saves it. A repository counts as one with an error when the sweep
    recorded it failing, whatever ran on its plan later, since a confirmation never runs what a stopped apply did not
    reach; when Git refused a deletion or removal its apply tried; while a run on its plan stands stopped; or while a
    branch or path a confirmation tried stands not carried out, until a later confirmation carries it out. A hold,
    such as a fast-forward kept from a worktree with changes, tried nothing and is not one: the summary names it
    with its reason. After each planned repository's lines, but an aborted one's, a MAIN_DIFFERS line names each way
    its main worktree now differs from a clean checkout of its default branch at origin's (main_differences), which
    counts as no error. Quiet repositories with no such line share one line. The lines naming the lists the sweep used
    come first, once the record and the plans are read, so a report that fails prints only its FAILED line.
    """
    services = services or Services()
    entries, policy = read_record(directory)
    dropped = aborted_entries(entries, aborted)
    plans = {entry["root"]: load_plan(entry["plan"]) for entry in entries if entry["plan"]}
    for line in policy:
        print_line(line)
    quiet: list[str] = []
    failed = 0
    for entry in entries:
        plan = plans.get(entry["root"])
        differing = [] if plan is None or entry in dropped else main_differences(plan, services)
        if entry["state"] == "quiet" and not differing:
            quiet.append(entry["root"])
            continue
        if (
            entry["state"] in FAILED_STATES
            or entry.get("refused", False)
            or (plan is not None and (stop_reason(plan) is not None or bool(plan.get(CONFIRMATION_REFUSED))))
        ):
            failed += 1
        emit("REPO", entry["root"], "aborted" if entry in dropped else entry["state"])
        if plan is not None:
            print_summary(plan)
        for line in entry["lines"]:
            print_line(line)
        for difference in differing:
            emit("MAIN_DIFFERS", difference)
    if quiet:
        emit("QUIET", *quiet)
    fetch_failed = sum(entry["state"] == "fetch-failed" for entry in entries)
    noun = "repository" if len(entries) == 1 else "repositories"
    emit(
        "PROCESSED",
        f"Processed {len(entries)} {noun}; skipped: {fetch_failed} fetch failed, {len(dropped)} aborted, {failed} "
        "with an error.",
    )
    return 0


# CLI ------------------------------------------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    sweep_parser = commands.add_parser("sweep")
    sweep_parser.add_argument("--repos-root", required=True)
    sweep_parser.add_argument(
        "--record",
        help="the directory an earlier sweep printed as PLANS, to keep this sweep's plans and record there; without "
        "it, a new temporary directory",
    )
    sweep_parser.add_argument(
        "--skip-checkout", action="store_true", help="clean a dirty main worktree without switching branches"
    )
    sweep_parser.add_argument(
        "--regenerable",
        default="",
        help="regenerable directories to add to the shipped list, separated by spaces, each <directory> or "
        "<directory>=<project file>,<project file>",
    )
    sweep_parser.add_argument(
        "--regenerable-files",
        default="",
        help="regenerable files to add to the shipped list, separated by spaces, each a file name, or a file name "
        "pattern where * matches any run of characters and ? any one, matched in its letter case",
    )
    sweep_parser.add_argument(
        "--protected", default="", help="branch prefixes to protect beside the shipped ones, separated by spaces"
    )
    sweep_parser.add_argument("target", nargs="?")
    report_parser = commands.add_parser("report")
    report_parser.add_argument("--record", required=True, help="the directory a sweep printed as PLANS")
    report_parser.add_argument(
        "--aborted", action="append", default=[], help="a dirty repository the user aborted, by the path REPO gave"
    )
    for name in ("delete-local", "force-delete"):
        confirm_parser = commands.add_parser(name)
        confirm_parser.add_argument("--plan", required=True)
        confirm_parser.add_argument("--branch", required=True, action="append", dest="branches")
    remove_parser = commands.add_parser("remove-directory")
    remove_parser.add_argument("--plan", required=True)
    remove_parser.add_argument("--path", required=True, action="append", dest="paths")
    return parser


def main(arguments: list[str] | None = None, services: Services | None = None) -> int:
    options = build_parser().parse_args(arguments)
    services = services or Services()
    try:
        if options.command == "sweep":
            policy = cleanup_policy.configured(
                options.regenerable, options.protected, regenerable_files=options.regenerable_files
            )
            plans = recorded_location(options.record) if options.record else None
            return sweep(options.target, options.repos_root, plans, services, options.skip_checkout, policy)
        if options.command == "report":
            return report(Path(options.record), options.aborted, services)
        if options.command == "remove-directory":
            if not remove_directories(options.plan, options.paths, services):
                return 1
        elif not confirm(options.plan, options.branches, services, force=options.command == "force-delete"):
            return 1
    except (CleanupError, GitUnavailable, OSError, ValueError) as exc:
        emit("FAILED", exc)
        return 1
    return 0


if __name__ == "__main__":
    run_main(main, newline="\n")
