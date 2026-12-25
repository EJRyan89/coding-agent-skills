"""One tick of the merge shepherd over this repository's open pull requests, so the session that runs it only
messages the sessions that own them, judges what the script cannot, and names each merged worktree for the user to
retire with /repo-cleanup.

Run it from the hub on main. One tick:

- fast-forwards the hub to origin's main, when it runs in the hub itself, on main, with no tracked change; from a
  linked worktree it leaves the hub to the hub's own session; a hub it runs in and cannot fast-forward, because the
  fetch failed or the hub is off main, has a tracked change, or diverged, is named for the shepherd's judgment;
- checks the hub, wherever the tick runs, with ejryan89-skill-core's hub_state.py, and names each way it differs from
  a clean checkout of main at origin's main, other than being behind, which the HUB line covers: a change or an
  untracked file, another branch or a detached HEAD, a commit origin's main lacks, or no origin/main to compare it
  with, so a write to the hub a session made by mistake is named at the next tick; and its git configuration, which
  every worktree shares, against the record the previous tick left in the hub's git directory (hub_state.py's
  RECORD_NAME), naming each setting added, changed, or removed, but a branch's other than main's, and each hook in
  its git directory's hooks/, but git's samples, and each of its info/exclude and info/attributes added, changed, or
  removed; the tick then replaces the record, and a first tick, with none, names none of them, as the first after a
  record of an earlier version does;
- lists the open pull requests that are not drafts, with their merge state, auto-merge, head, and the state of each
  required check on that head, Validation and Pull request title and body, and the files each admitted one changes,
  a renamed file's earlier path among them: when gh's listing, which holds a pull request's first 100 files and
  names a renamed one by its new path alone, holds fewer than the pull request changes, or holds a renamed one, it
  reads every page of GitHub's files endpoint, which names a renamed file's earlier path too, and then the pull
  request's head, and a count that still disagrees, a renamed file without its earlier path, or a head that moved
  since the listing ends the tick, so a HOLD is never judged on part of a pull request or on another head's files; a
  pull request it does not admit is judged on nothing it changes, so its files are never read past the listing;
- holds each admitted pull request whose body has a line `Shepherd-hold: <reason>`: it neither arms it nor lets it
  merge, turning off an auto-merge already armed, and names it with the reason, while it still names, judges, and
  reruns for it as for any other; deleting the line releases it;
- admits only the pull requests whose head branch is in this repository and that would merge into main, and names
  every other one, such as one opened from a fork or onto another branch, as not admitted: it arms, judges, updates,
  and reruns nothing for it, and it holds no other pull request's update;
- arms squash auto-merge on each admitted one that has none and is not held;
- names each pull request whose recorded head is not the commit its branch on origin holds, because GitHub missed a
  push, and neither judges nor updates it, since GitHub refuses to update a stale head;
- names each pull request in conflict with main (GitHub's merge state DIRTY), which only its owner can resolve, and
  does not update it;
- names each pull request GitHub blocks (its merge state BLOCKED) while both required checks passed, for something
  else it requires, such as an unresolved review conversation, which only its owner can clear; it does not merge
  next, so it holds no other one's update;
- judges each red Validation check: it compares the head the check's run tested with the pull request's head, and the
  run with the newest pull request run on that head, first, since a red run on a superseded head, or one a newer run
  on the same head replaced, is no failure; then it reruns the failed legs, once per head, when every failure is a
  program's termination, a cancellation, a service failure, or a suite that exited with no output, and names any
  other failure as a defect; the reruns are counted over every pull request run on the head, since an edit of the
  title or body starts another run on it, and a head with more runs than it lists counts as rerun;
- names each red Pull request title and body check as a defect, by the first failing check its job's log names,
  since its title or its body, or a base change, is the owner's to fix by an edit or a push, and never reruns it;
- merges main into one armed pull request behind main whose Validation check is green or pending, and whose title
  and body check is not red, through GitHub's update-branch merge, never a rebase or a force-push, and only while no
  armed pull request is up to date with main, green or pending, and not blocked past both required checks, since that
  one merges next; it takes the one furthest along in Validation, the share of the newest run's legs that finished,
  and otherwise the oldest, and leaves every other one alone, even behind, because an update cancels the Validation
  run in flight on it; a pull request is behind when GitHub's merge state is
  BEHIND, or, while GitHub has not computed it (UNKNOWN), when origin's main is not an ancestor of its head; while a
  pull request that changes the validation policies or the runner's selection is open, every other pull request's
  update waits for it;
- checks, for each admitted pull request in step, not in conflict, and with a check neither red nor missing, held
  or not, whether the machine's code-review archive holds a review-repository review that covers it on origin's
  main, by review-prs's own rule, and prints the review-prs arguments that review those it does not; the review is
  report-only, and premerge_review.py's docstring states the rule and lists its lines, which change no exit status;
- names each worktree a merged pull request carried and no open pull request, a draft included, still carries, for
  repo-cleanup to retire, judged by commit as repo-cleanup judges a branch merged (pull_carried.py in
  ejryan89-skill-core): one whose HEAD is the pull request's head commit, or one of the pull request's own commits
  that its head follows only through merges that brought in origin's main, as GitHub's update-branch makes, whatever
  branch the worktree has checked out, as when a session pushed its branch's commits under another name; a branch's
  name alone never matches, so a worktree created later on a merged pull request's branch name is not named; a head
  commit git does not hold, as when it was never fetched, matches only a worktree whose HEAD is that commit, and while
  git does not hold origin's main, which leaves each merged head's own commits unknown, it names none.

With --dry-run it lists and judges the same way and writes nothing: it reads origin's main instead of fetching,
compares the hub's configuration with the record without replacing it, and prints what it would arm, update, and
rerun. Either way it reads origin's branches with ls-remote.

Every line is one fact:

    DRY_RUN <what is not written>      --dry-run: the first line
    REPOSITORY <owner/name>            the GitHub repository origin names
    HUB "<path>" <what happened>       fast-forwarded <old> to <new>, current at <commit>, would fast-forward <old>
                                       to <new>, or not fast-forwarded: <reason>; the last is for the shepherd's
                                       judgment unless the tick runs in a linked worktree
    HUB_DIFFERS "<path>" <difference>  one way the hub differs, a sentence hub_state.py gives, or `could not be
                                       read: <reason>`; each is for the shepherd's judgment. Its configuration's:
                                       `its git configuration changed since the previous tick: <setting>
                                       added|changed|removed, ...`, `its git hooks or info files changed since
                                       the previous tick: <path> added|changed|removed, ...`, and `its record of
                                       the previous tick, <path>, could not be read|written: <reason>`
    HOLD #<number> changes <path>      an admitted pull request that holds every other one's update while it is open
    HELD #<number> <branch> "<reason>" an admitted pull request whose body holds it from arming and merging
    PR #<number> <branch> <merge state> auto-merge <on|off> head <commit> Validation <state>
       title-and-body <state> <actions>
                                       one per pull request, oldest first, on one line; <merge state> is GitHub's,
                                       each <state> is a conclusion of its workflow's newest run on the head, such
                                       as SUCCESS or FAILURE, PENDING, or MISSING, and <actions> is none or a
                                       comma-separated list of armed, disarmed, updated, rerun (would-arm,
                                       would-disarm, would-update, and would-rerun with --dry-run), held, an
                                       update a HOLD line holds, and next-tick, a behind pull request left for a
                                       later tick
    NOT_ADMITTED #<number> <branch> head <commit> from another repository|onto <base>
                                       a pull request whose head branch is not in this repository, or that would
                                       merge into a branch other than main, left to the maintainer: never armed,
                                       judged, updated, or rerun
    OUT_OF_STEP #<number> <branch> head <commit> branch <commit>
                                       a pull request whose recorded head is not its branch's commit on origin,
                                       neither judged nor updated until its owner pushes again
    CONFLICT #<number> <branch> head <commit> merge origin/main and resolve
                                       a pull request in conflict with main, not updated until its owner merges
                                       origin/main into the branch, resolves the conflict, and pushes
    MERGE_BLOCKED #<number> <branch> head <commit> both required checks passed
                                       an admitted pull request that is not held, which GitHub blocks for something
                                       other than its required checks, such as an unresolved review conversation
    JUDGED #<number> run <id> attempt <n> head <commit> current|superseded by <commit>|superseded by run <id>
                                       the head a red check's run tested, beside the pull request's own, or the newer
                                       pull request run on the same head that replaced it
    RERUN #<number> run <id> <reason> leg "<leg>"
                                       the failed legs rerun; <reason> is termination, cancelled, service, or
                                       silent-exit; WOULD_RERUN with --dry-run
    RERUN_SPENT #<number> run <id> attempt <n> <reason> leg "<leg>"
                                       a rerun case on a head already rerun once, left to the shepherd's judgment
    DEFECT #<number> <branch> leg "<leg>" check "<check>"
                                       a failure for the session that owns the pull request: the leg and the first
                                       failing check; leg "Pull request title and body" is its title or body, or a
                                       base change, with check "its log names no check" when none is named, and
                                       "the check names no job" when its URL names no job whose log to read
    UNPRINTABLE_BRANCH #<number> <branch>
                                       after an OUT_OF_STEP, CONFLICT, MERGE_BLOCKED, DEFECT, RERUN_SPENT, or REVIEWED
                                       line, once: the
                                       pull request's branch holds a character a line shows only as a space or an
                                       escape, or whitespace a line collapses or drops, so the <branch> printed names
                                       another branch or none
    PR_FAILED #<number> <step> <reason>
                                       a step for one pull request that failed: arm, disarm, judge, update, or rerun
    REVIEWED, REVIEW_DUE, REVIEW_UNCOMPARED, REVIEW_ARGUMENTS, REVIEW_UNREAD
                                       the pre-merge review of each head, after the PR lines (premerge_review.py)
    MERGED #<number> worktree "<path>" [branch <branch>] [branch <branch>]
                                       a worktree a merged pull request carried, for repo-cleanup to retire, with one
                                       branch <branch> for each local branch to delete: the worktree's checked-out
                                       branch first, then the pull request's head branch when a local branch of that
                                       name holds a commit the pull request carried and no other worktree has it
                                       checked out; none for a detached worktree with no such branch
    MERGED_UNPRINTABLE #<number> worktree "<path>"
                                       in place of MERGED, a worktree whose path or one of whose branches a line
                                       cannot print as it is, its path shown escaped, to retire by hand from the hub
    MERGED_FAILED <reason>             the merged pull requests could not be listed or matched to the worktrees
    REMAINING <count>                  the open pull requests that are not drafts; 0 means none remains

Every branch, path, state, leg, step, and check name that GitHub returned is flattened onto its line.

Exit status:
  0  the tick ran with nothing left for the shepherd's judgment
  1  a HUB line naming a hub it ran in and did not fast-forward, a HUB_DIFFERS line, a change to the hub's
     configuration among them, a NOT_ADMITTED, OUT_OF_STEP, CONFLICT, MERGE_BLOCKED, DEFECT, RERUN_SPENT, PR_FAILED, or
     MERGED_FAILED line, or a last line FAILED <reason>
  2  a usage error
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import git_worktrees
import whole_number
from flat_text import flat_text, prints_as_is, reason_line, single_line
from git_client import GitClient, GitError, output_line, output_lines
from git_worktrees import Worktree, list_worktrees
from github_client import GitHubClient, GitHubError
from github_remote import github_repository
from hub_state import Difference, changes, differences
from path_keys import path_key
from premerge_review import Head, Reader, ReviewUnread, archive_reader, review_lines, unprintable_branch
from pull_carried import carried
from remote_url import redacted
from review_github import FILE_STATUSES
from text_lines import program_lines, text_lines

REMOTE = "origin"
BASE = "main"
# The required check branch protection names, which is also the name of the workflow that runs it and its legs.
REQUIRED_CHECK = "Validation"
# The second required check, the one job of the workflow of the same name that judges a pull request's title and body.
TEXT_CHECK = "Pull request title and body"
DUPLICATION_ALLOWED = {
    "TEXT_CHECK": (
        "tools/branch_protection.py requires the same context of branch protection, and a repository skill's script "
        "has no tools/ on its path"
    ),
}
RERUNS_PER_HEAD = 1
# The paths whose change holds every other pull request's update while it is open: the validation policies, which
# hold the job selection, and the runner that selects what a pull request runs.
HOLDING_PATHS = ("tests/validation/", "tests/run_validation.py")
# A leg's steps that run the validation itself, the known-failure issues' query among them, whose failure is the list's
# and never reads as the runner's; a failure in any other is the runner's setup: the checkout, the interpreter, or a
# tool installed from a package gallery.
VALIDATION_STEPS = frozenset(
    {
        "Run repository validation",
        "Validate with the latest ShellCheck",
        "Ask whether each known failure's issue is open",
    }
)
OPEN_LISTED = 100
# The files one page of GitHub's pull request files endpoint lists, its maximum.
FILES_PAGE = 100
# The kinds of change gh's listing reports for a file, GitHub's PatchStatus. The listing names each file by the path
# its change leaves alone, which for every kind but RENAMED is the one path it changes, as a copy leaves its source as
# it was; a RENAMED file's earlier path is read from GitHub's files endpoint, which names it too.
CHANGE_TYPES = frozenset({"ADDED", "CHANGED", "COPIED", "DELETED", "MODIFIED", "RENAMED"})
RENAMED_CHANGE = "RENAMED"
# The status GitHub's files endpoint gives a renamed file, whose earlier path, its previous_filename, it changes too.
RENAMED_STATUS = "renamed"
MERGED_LISTED = 100
PULL_FIELDS = (
    "number,headRefName,headRefOid,isCrossRepository,isDraft,mergeStateStatus,autoMergeRequest,files,changedFiles,"
    "statusCheckRollup,body,baseRefName"
)
# The line in a pull request's body that holds it from arming and merging, with its reason; deleting it releases it.
# It is matched whole against each line of the body where CommonMark ends one.
HOLD_LINE = re.compile(r"Shepherd-hold:[ 	]*(.*?)[ 	]*")
RUN_FIELDS = "headSha,attempt,conclusion,status,jobs"
# GitHub's merge state of a pull request whose merge commit cannot be made cleanly: a conflict with main.
CONFLICTED = "DIRTY"
# The event of the runs that report the required check on a pull request; the workflow's other events run on main.
PULL_EVENT = "pull_request"
RUNS_LISTED = 20
UPDATABLE = frozenset({"SUCCESS", "NEUTRAL", "PENDING"})
# The states of a required check that passed, which GitHub's BLOCKED merge state does not wait on.
PASSED = UPDATABLE - {"PENDING"}
# GitHub's merge state for a pull request it will not merge yet: while a required check runs, or for something else it
# requires, such as an unresolved review conversation.
BLOCKED_MERGE = "BLOCKED"
UNJUDGED = UPDATABLE | {"MISSING"}
FAILED_LEG = frozenset({"failure", "cancelled", "timed_out", "startup_failure"})
RUN_URL = re.compile(r"/actions/runs/(\d+)")
JOB_URL = re.compile(r"/actions/runs/\d+/job/(\d+)")
# The page of a GitHub Actions run, which only a check run an Actions workflow reports links to. gh lists a check run
# no workflow reports, such as the one code scanning's app adds under the name CodeQL, with an empty workflowName and
# a URL of the check run itself, never this page.
ACTIONS_RUN_PAGE = re.compile(r"^https://github\.com/[^/?#]+/[^/?#]+/actions/runs/\d+(?:[/?#]|$)")
# The kinds of entry gh lists in a check rollup: a check run, which a workflow's job reports, and a commit status.
CHECK_RUN = "CheckRun"
STATUS_CONTEXT = "StatusContext"
# What GitHub puts before each log line: a timestamp, and with --log-failed the job's and step's names before it.
TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z ?")
ESCAPE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# The validation runner's report, tests/run_validation.py's report_run: each failed job between rules, then one
# closing line. The shepherd's suite pins these against the runner's own report, and VALIDATION_STEPS against the
# step names in .github/workflows/validate.yml.
RULE = "=" * 70
FAILED_HEADER = "FAILED "
CLOSING = re.compile(r"policy checks and \d+ suite jobs in ")
POLICY_FAILURE = re.compile(r"^(?:FAIL|ERROR): (\S+)")
# How tests/validation/job_pool.py's _settle reports a suite whose program was ended before its first line of output:
# ended on every attempt, a termination; or started once more and failed, a retry note whose report after RETRY_FAILED
# is the retry's own. The shepherd's suite pins both against the pool's own output.
TERMINATED = re.compile(r"^Ended before its first line of output on each of \d+ attempts")
RETRIED = "Started once more after: "
RETRY_FAILED = "The retry failed:"
SILENT_EXIT = re.compile(r"^Command failed with exit code -?\d+: ")
SERVICE_MARKERS = (
    "powershellgallery.com",
    "unable to resolve package source",
    "could not resolve host",
    "service unavailable",
    "bad gateway",
    "the remote server returned an error",
)


GIT_STATUS_ALLOWED = {
    "fast_forward": "reports git's reason to the user: a fast-forward git refuses is the HUB line, naming git's stderr",
}


class ShepherdError(RuntimeError):
    """A checkout the tick cannot shepherd, such as one whose origin names no GitHub repository."""


@dataclass(frozen=True)
class Place:
    top: Path
    hub: Path
    worktrees: tuple[Worktree, ...]
    repository: str


@dataclass(frozen=True)
class Merged:
    number: int
    branch: str
    head: str


@dataclass(frozen=True)
class Check:
    state: str
    run: int | None
    progress: float = 0.0  # the share of the newest run's legs that finished
    job: int | None = None  # the check's own job, read for TEXT_CHECK, whose run has no other


@dataclass(frozen=True)
class Pull:
    number: int
    branch: str
    head: str
    merge_state: str
    armed: bool
    check: Check
    files: tuple[str, ...]
    cross_repository: bool
    draft: bool
    hold: str | None  # the reason a Shepherd-hold line gives, or None when none holds it
    base: str  # the branch it would merge into
    changed_files: int  # how many files GitHub counts the pull request changing, which `files` may fall short of
    text: Check = Check("MISSING", None)  # TEXT_CHECK's state on the head
    renames: bool = False  # whether gh's listing holds a renamed file, whose earlier path it does not name
    previous: tuple[str, ...] = ()  # each renamed file's earlier path, from GitHub's files endpoint

    @property
    def changed_paths(self) -> tuple[str, ...]:
        """Every path the pull request changes: each file's path and each renamed file's earlier path."""
        return (*self.files, *self.previous)


@dataclass
class Outcome:
    actions: list[str] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    flagged: bool = False

    def failed(self, number: int, step: str, error: Exception) -> None:
        self.lines.append(f"PR_FAILED #{number} {step} {flat_text(str(error))}")
        self.flagged = True


@dataclass(frozen=True)
class Leg:
    name: str
    reason: str | None  # the rerun case, or None for a defect
    check: str


@dataclass(frozen=True)
class Judgement:
    run: int
    attempt: int
    head: str
    kind: str  # superseded, rerun, spent, or defect
    reason: str
    leg: str
    check: str
    superseded_by: str = ""  # the newer head, or the newer run on the same head, that replaced a superseded run


def short(commit: str) -> str:
    return commit[:7] or "none"


def same_path(first: Path, second: Path) -> bool:
    return path_key(first, resolve=True) == path_key(second, resolve=True)


def locate(git: GitClient, directory: Path) -> Place:
    """The checkout `directory` lies in, its hub, every worktree of it, and the GitHub repository origin names. An
    origin with more than one URL is refused, since which of them names its repository cannot be told."""
    try:
        top = git.rev_parse_path("--show-toplevel", directory=directory)
    except GitError as exc:
        raise ShepherdError(f"git could not read the checkout at {directory.as_posix()}: {exc}") from exc
    if top is None:
        raise ShepherdError(f"{directory.as_posix()} is not in a git checkout")
    worktrees = tuple(list_worktrees(git, top))
    if not worktrees:
        raise ShepherdError(f"git lists no worktree for {top.as_posix()}")
    # Exit 1 with nothing on stderr is git's answer that the URL is unset; any other failure raises with git's reason.
    # Read with -z, which ends each value with NUL, a byte no value holds, so a value holding a newline is one value.
    values = git.quiet_output(["config", "-z", "--get-all", f"remote.{REMOTE}.url"], directory=top)
    if values is None:
        raise ShepherdError(f"{top.as_posix()} has no {REMOTE} remote")
    urls = values.removesuffix("\0").split("\0")
    if len(urls) > 1:
        # git fetches from the first URL, an empty one resetting the list, while `config --get` answers the last; two
        # naming different repositories would have the tick arm one's pull requests and fast-forward from the other.
        named = " and ".join(flat_text(redacted(url)) for url in urls)
        raise ShepherdError(
            f"{REMOTE} has more than one URL, {named}, so which repository it "
            f"names cannot be told; keep one with git remote set-url {REMOTE} <url>"
        )
    url = urls[0]
    repository = github_repository(url)
    if repository is None:
        raise ShepherdError(f"{REMOTE} names no GitHub repository: {flat_text(redacted(url))}")
    return Place(top, Path(worktrees[0].path), worktrees, repository)


def hub_line(git: GitClient, place: Place, dry_run: bool) -> tuple[str, bool]:
    """The HUB line, and whether it names a hub this tick runs in and could not bring to origin's main."""
    where = f'HUB "{flat_text(place.hub.as_posix())}"'
    if not same_path(place.top, place.hub):
        line = (
            f'{where} not fast-forwarded: this tick runs in the linked worktree "{flat_text(place.top.as_posix())}", '
            "so the hub's own session fast-forwards it"
        )
        return line, False
    try:
        happened = fast_forward(git, place.hub, dry_run)
    except GitError as exc:
        happened = f"not fast-forwarded: {flat_text(str(exc))}"
    return f"{where} {happened}", happened.startswith("not fast-forwarded")


def fast_forward(git: GitClient, hub: Path, dry_run: bool) -> str:
    """Fast-forward the hub to origin's main, or with `dry_run` compare it with origin's main, and say what happened."""
    # None only for a detached HEAD; a HEAD git cannot read raises, which the HUB line names. HEAD's ref is read by its
    # full name, which --short would give as heads/main beside a tag main.
    ref = output_line(git.quiet_output(["symbolic-ref", "--quiet", "HEAD"], directory=hub) or "")
    if ref != f"{git_worktrees.BRANCH_PREFIX}{BASE}":
        name = ref.removeprefix(git_worktrees.BRANCH_PREFIX)
        return f"not fast-forwarded: it is on {flat_text(name) or 'a detached HEAD'}, not {BASE}"
    # Read without the index refresh a status otherwise writes back, so the check never takes the hub's index lock;
    # git takes the later untracked-files mode, so untracked files are not counted.
    if git_worktrees.changes(git, hub, "--untracked-files=no"):
        return "not fast-forwarded: it has uncommitted changes"
    before = output_line(git.output(["rev-parse", "HEAD"], directory=hub))
    if dry_run:
        line = output_line(git.output(["ls-remote", REMOTE, f"refs/heads/{BASE}"], directory=hub))
        listed = line.split("\t") if line else []  # git prints nothing when origin has no such branch
        if not listed:
            return f"not fast-forwarded: {REMOTE} has no {BASE}"
        return (
            f"current at {short(before)}"
            if listed[0] == before
            else f"would fast-forward {short(before)} to {short(listed[0])}"
        )
    git.output(["fetch", "--prune", REMOTE], directory=hub)
    # The commit is read from the remote-tracking ref alone, and merged by its id: a branch or tag named origin/main,
    # which a session may make from any worktree, comes before that ref in git's reading of the short name, and where
    # the fetch pruned it, git reads even the full name as refs/refs/remotes/origin/main, a tag, or a branch of that
    # name. show-ref --verify reads the one ref named and nothing else.
    tracking = f"refs/remotes/{REMOTE}/{BASE}"
    shown = git.run(["show-ref", "--verify", "--hash", tracking], directory=hub)
    if shown.returncode != 0:
        reason = reason_line(shown.stderr) or f"git show-ref exited {shown.returncode}"
        return f"not fast-forwarded: could not read {tracking} ({reason})"
    merged = git.run(["merge", "--ff-only", output_line(shown.stdout)], directory=hub)
    if merged.returncode != 0:
        reason = reason_line(merged.stderr) or f"git merge --ff-only exited {merged.returncode}"
        return f"not fast-forwarded: {reason}"
    after = output_line(git.output(["rev-parse", "HEAD"], directory=hub))
    return f"current at {short(after)}" if after == before else f"fast-forwarded {short(before)} to {short(after)}"


def hub_differences(git: GitClient, place: Place, dry_run: bool) -> list[str]:
    """A HUB_DIFFERS line for each way the hub differs from a clean checkout of main at origin's main, but behind it,
    which the HUB line covers, then for each way its git configuration changed since the previous tick, whose record
    the tick then replaces unless `dry_run`; one naming git's reason where the hub could not be read, once when both
    checks fail for the same reason."""
    where = f'HUB_DIFFERS "{flat_text(place.hub.as_posix())}"'
    lines: list[str] = []
    checks: tuple[Callable[[], list[Difference]], ...] = (
        lambda: differences(git, place.hub, BASE, REMOTE),
        lambda: changes(git, place.hub, BASE, keep=not dry_run),
    )
    for check in checks:
        try:
            found = check()
        except GitError as exc:
            # A hub git cannot read fails both checks for the same reason, which is named once.
            unread = f"{where} could not be read: {flat_text(str(exc))}"
            lines += [] if unread in lines else [unread]
            continue
        lines += [f"{where} {flat_text(difference.text)}" for difference in found if difference.kind != "behind"]
    return lines


def malformed(what: str) -> GitHubError:
    return GitHubError(f"GitHub returned {what}", kind="malformed")


def objects(value: Any, what: str) -> list[dict[str, Any]]:
    """The objects a listing GitHub returned holds, or the malformed GitHubError naming `what` when it is not a list of
    objects: a shape the shepherd does not know is never read as an empty listing."""
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise malformed(f"{what} that is not a list of objects")
    return value


# How a refusal names the kind of value a member must hold.
KIND_NAMES: dict[type, str] = {str: "text", int: "an integer", bool: "a boolean", dict: "an object"}


def member(entry: dict[str, Any], key: str, kind: type, what: str) -> Any:
    """`entry`'s `key`, None when it is absent or null, or the malformed GitHubError naming `what` when it holds a value
    of another kind than `kind`, which the shepherd would otherwise read as some verdict it never meant."""
    value = entry.get(key)
    if value is None:
        return None
    if not isinstance(value, kind) or (kind is not bool and isinstance(value, bool)):
        raise malformed(f"{what} whose {key} is not {KIND_NAMES[kind]}")
    return value


def reported(entry: dict[str, Any], key: str, kind: type, what: str, *, empty: bool = True) -> Any:
    """`entry`'s `key` as `member` reads it, or the malformed GitHubError naming `what` when it is absent or null, or,
    without `empty`, empty text: a member whose value decides a write is read only as GitHub reported it, never as a
    default."""
    value = member(entry, key, kind, what)
    if value is None or (not empty and value == ""):
        raise malformed(f"{what} without its {key}")
    return value


def present(entry: dict[str, Any], key: str, what: str) -> None:
    """Raise the malformed GitHubError naming `what` when the listing leaves `key` out: a member GitHub reports as null
    for "none" is read as none only when the listing carries it."""
    if key not in entry:
        raise malformed(f"{what} without its {key}")


def run_of(entry: dict[str, Any]) -> int | None:
    url = member(entry, "detailsUrl", str, "a check")
    match = RUN_URL.search(url) if url is not None else None
    refused = malformed(f"a run id that is not at most {whole_number.DIGIT_LIMIT} ASCII digits")
    return whole_number.read(match.group(1), refused) if match else None


def workflow_check(entry: dict[str, Any]) -> bool:
    """Whether a check run is one an Actions workflow reports, and so may be the required check.

    gh lists a check run no workflow reports, such as code scanning's, with an empty workflowName and a URL, when its
    app gives one, of the check run itself: it is never the required check, whatever its name, and is passed over. A
    check run whose URL is an Actions run's page has a workflow, so an empty workflowName there is a listing gh did
    not fill, and is malformed rather than passed over: passing it over could hide a newer required run behind an older
    passing one. A check run with a workflow is read only with the URL that names its run."""
    workflow = reported(entry, "workflowName", str, "a check")
    present(entry, "detailsUrl", "a check")
    url = member(entry, "detailsUrl", str, "a check")
    if workflow:
        if not url:
            raise malformed("a check without its detailsUrl")
        return True
    if url is not None and ACTIONS_RUN_PAGE.match(url):
        raise malformed("a check without its workflowName")
    return False


def required_check(rollup: Any, workflow: str = REQUIRED_CHECK) -> Check:
    """A required check's state in the newest run of `workflow` on the head, its job named as the workflow is: PENDING
    while that run's legs run before it starts, and MISSING without it, with the share of that run's legs that
    finished, and the check's own job. An older run on the same head, such as one a newer run cancelled, is not read.

    The state gates updating a branch and the pre-merge review, so each member it rests on is read only as GitHub
    reported it: a check run without its name, workflow, status, conclusion, start, or URL, or a Validation one whose
    URL names no run, is malformed, never a check of another workflow, an older run, or a pending one. A commit
    status (a StatusContext) carries none of these and belongs to no workflow, so it is passed over by its kind, and a
    check run no workflow reports is passed over as workflow_check says."""
    # GitHub gives a head with no status at all a null rollup.
    listed = objects([] if rollup is None else rollup, "a check rollup")
    runs: list[tuple[dict[str, Any], int]] = []
    for entry in listed:
        kind = reported(entry, "__typename", str, "a check", empty=False)
        if kind == STATUS_CONTEXT:
            continue
        if kind != CHECK_RUN:
            raise malformed(f"a check of a kind the shepherd does not know, {flat_text(kind)!r}")
        for key in ("name", "status"):
            reported(entry, key, str, "a check", empty=False)
        # gh reports a run that has not finished with an empty conclusion, and one not started with a zero start.
        for key in ("conclusion", "startedAt"):
            reported(entry, key, str, "a check")
        if not workflow_check(entry):
            continue
        if entry["workflowName"] == workflow:
            run = run_of(entry)
            if run is None:
                raise malformed(f"a {workflow} check whose URL names no run")
            runs.append((entry, run))
    if not runs:
        return Check("MISSING", None)
    newest = max(run for _, run in runs)
    entries = [entry for entry, run in runs if run == newest]
    named = [entry for entry in entries if entry["name"] == workflow]
    legs = [entry for entry in entries if entry["name"] != workflow]
    progress = sum(entry["status"] == "COMPLETED" for entry in legs) / len(legs) if legs else 0.0
    if named:
        # A rerun of the run adds another entry of the check; the one started last is the current one.
        entry = max(named, key=lambda item: str(item["startedAt"]))
        job = JOB_URL.search(entry["detailsUrl"])
        number = whole_number.read(job.group(1), malformed("a job id that is too long")) if job else None
        if entry["status"] != "COMPLETED":
            return Check("PENDING", newest, progress, number)
        return Check(entry["conclusion"].upper() or "UNKNOWN", newest, 1.0, number)
    return Check("PENDING", newest, progress)


def hold_of(body: str) -> str | None:
    """The reason the first Shepherd-hold line in a pull request's body gives, or None when no line holds it."""
    # The body is Markdown, which ends a line at CR, LF, and CRLF, so a line after a lone CR holds it too.
    match = next((found for line in text_lines(body) if (found := HOLD_LINE.fullmatch(line))), None)
    if match is None:
        return None
    return flat_text(match.group(1)) or "no reason given"


def pull_of(item: Any) -> Pull:
    if not isinstance(item, dict):
        raise malformed("a pull request that is not an object")
    number = member(item, "number", int, "a pull request")
    branch = member(item, "headRefName", str, "a pull request")
    head = member(item, "headRefOid", str, "a pull request")
    # An empty branch or head would match no branch on origin, so out_of_step would read the pull request as in step.
    if number is None or not branch or not head:
        raise malformed("a pull request without its number, branch, or head")
    listed = objects(item.get("files"), "a pull request's files")
    listed_paths = [entry.get("path") for entry in listed]
    paths = tuple(path for path in listed_paths if isinstance(path, str) and path)
    if len(paths) != len(listed_paths):
        raise malformed("a pull request file without its path")
    # The kind of change decides whether the listing names every path a HOLD is judged on, so it is read only as gh
    # reported it, and a kind GitHub does not name is refused rather than read as one that keeps its path.
    kinds = [reported(entry, "changeType", str, "a pull request file") for entry in listed]
    if not set(kinds) <= CHANGE_TYPES:
        raise malformed("a pull request file whose changeType GitHub does not name")
    renames = RENAMED_CHANGE in kinds
    what = "a pull request"
    # Admission, arming, holding, and the CONFLICT flag read only what GitHub reported, never a default an absent or
    # null member falls back to: a body, a merge state, and the admission members are refused absent or null, and the
    # two members GitHub reports as null for "none", autoMergeRequest (not armed) and statusCheckRollup (no checks), are
    # refused absent and read null as none. An empty body is one GitHub reported, so it shows that no line holds it.
    cross_repository = member(item, "isCrossRepository", bool, what)
    draft = member(item, "isDraft", bool, what)
    base = reported(item, "baseRefName", str, what, empty=False)
    if cross_repository is None or draft is None:
        raise malformed("a pull request without its isCrossRepository or isDraft")
    for key in ("autoMergeRequest", "statusCheckRollup"):
        present(item, key, what)
    return Pull(
        number,
        branch,
        head,
        # GitHub's merge states are an enumeration with no empty member, and an empty one would skip is_behind's probe.
        reported(item, "mergeStateStatus", str, what, empty=False),
        member(item, "autoMergeRequest", dict, what) is not None,
        required_check(item["statusCheckRollup"]),
        paths,
        cross_repository,
        draft,
        hold_of(reported(item, "body", str, what)),
        base,
        reported(item, "changedFiles", int, what),
        required_check(item["statusCheckRollup"], TEXT_CHECK),
        renames=renames,
    )


def admitted(pull: Pull) -> bool:
    """Whether the tick acts on `pull`: its head branch is in this repository and it would merge into main."""
    return not pull.cross_repository and pull.base == BASE


def read_pulls(client: GitHubClient, repository: str) -> list[Pull]:
    """The open pull requests, drafts included, oldest first. More than OPEN_LISTED raises an `incomplete`
    GitHubError, since a tick that judged only some of them would say nothing of the rest."""
    arguments = ["pr", "list", "--repo", repository, "--state", "open", "--json", PULL_FIELDS]
    listing = client.capped_list(arguments, OPEN_LISTED)
    if listing.cut:
        raise GitHubError(f"more than {OPEN_LISTED} are open, more than one tick lists", kind="incomplete")
    pulls = (pull_of(item) for item in listing.items)
    # Only an admitted pull request's files decide anything, a HOLD, so only its files are read past the listing:
    # one the tick does not admit, such as a fork's, never costs a read or ends the tick.
    read = (every_file(client, repository, pull) if admitted(pull) else pull for pull in pulls)
    return sorted(read, key=lambda pull: pull.number)


def every_file(client: GitHubClient, repository: str, pull: Pull) -> Pull:
    """`pull` with every path it changes: gh's listing holds a pull request's first 100 files and names a renamed
    one by its new path alone, so when it holds fewer than the pull request changes, or a renamed one, every page of
    GitHub's files endpoint, which names a renamed file's earlier path too, then the pull request's head. A count that
    still disagrees, or a head that is no longer the one the listing recorded, as when a push landed between the
    reads, raises an `incomplete` GitHubError, since a HOLD judged on part of a pull request's files, or on another
    head's, could miss the one path that holds. The arm and merge calls do not bind to the listed head, so the files
    are pinned to it here."""
    if len(pull.files) == pull.changed_files and not pull.renames:
        return pull
    endpoint = f"repos/{repository}/pulls/{pull.number}/files?per_page={FILES_PAGE}"
    pages = client.json(["api", "--paginate", "--slurp", endpoint])
    # --slurp wraps the pages in one array, so the output is a list of pages, each a list of files.
    if not isinstance(pages, list):
        raise malformed("a pull request's file pages that are not a list")
    entries = [entry for page in pages for entry in objects(page, "a pull request's files")]
    listed = [entry.get("filename") for entry in entries]
    files = tuple(path for path in listed if isinstance(path, str) and path)
    if len(files) != len(listed):
        raise malformed("a pull request file without its filename")
    statuses = [reported(entry, "status", str, "a pull request file") for entry in entries]
    if not set(statuses) <= set(FILE_STATUSES):
        raise malformed("a pull request file whose status GitHub does not name")
    pairs = zip(entries, statuses, strict=True)
    renamed = [entry.get("previous_filename") for entry, status in pairs if status == RENAMED_STATUS]
    previous = tuple(path for path in renamed if isinstance(path, str) and path)
    if len(previous) != len(renamed):
        raise malformed("a renamed pull request file without its previous_filename")
    if len(files) != pull.changed_files:
        raise GitHubError(
            f"pull request #{pull.number} lists {len(files)} of the {pull.changed_files} files it changes",
            kind="incomplete",
        )
    current = client.json(["api", f"repos/{repository}/pulls/{pull.number}"])
    head = current.get("head") if isinstance(current, dict) else None
    sha = head.get("sha") if isinstance(head, dict) else None
    if not isinstance(sha, str) or not sha:
        raise malformed("a pull request without its head")
    if sha != pull.head:
        raise GitHubError(
            f"pull request #{pull.number} moved from {pull.head[:7]} to {flat_text(sha)[:7]} while its files were read",
            kind="incomplete",
        )
    return replace(pull, files=files, previous=previous)


def branch_heads(git: GitClient, top: Path) -> dict[str, str]:
    """The commit each branch on origin holds, by its name, read from origin itself rather than a fetched ref."""
    heads: dict[str, str] = {}
    # Split on git's own line ends alone: a branch name may hold a character splitlines breaks on, such as U+2028.
    for line in git.output(["ls-remote", "--heads", REMOTE], directory=top).split("\n"):
        commit, _, ref = line.partition("\t")
        if ref.startswith("refs/heads/"):
            heads[ref[len("refs/heads/") :]] = commit
    return heads


def out_of_step(pull: Pull, heads: dict[str, str]) -> str | None:
    """The commit `pull`'s branch holds on origin when it is not the head GitHub recorded, as when GitHub missed a
    push; None when they agree or the branch is not origin's to read."""
    if pull.cross_repository:
        return None
    branch = heads.get(pull.branch)
    return branch if branch is not None and branch != pull.head else None


def is_behind(git: GitClient, top: Path, pull: Pull, base: str | None) -> bool:
    """Whether `pull` is behind main: GitHub's BEHIND, or, while GitHub has not computed its merge state, `base` not
    an ancestor of its head. False when git cannot tell, as when either commit has not been fetched."""
    if pull.merge_state == "BEHIND":
        return True
    if pull.merge_state != "UNKNOWN" or base is None:
        return False
    try:
        # merge-base --is-ancestor exits 1 saying nothing for "not an ancestor"; any other failure cannot tell.
        return git.quiet_output(["merge-base", "--is-ancestor", base, pull.head], directory=top) is None
    except GitError:
        return False


def holding_path(files: Sequence[str]) -> str | None:
    for path in files:
        if any(path == held or (held.endswith("/") and path.startswith(held)) for held in HOLDING_PATHS):
            return path
    return None


def log_lines(text: str) -> list[str]:
    """A job log's lines without GitHub's job, step, and timestamp prefixes or terminal escapes."""
    lines = []
    for raw in program_lines(text):
        parts = raw.split("\t", 2)
        line = parts[2] if len(parts) == 3 else raw
        lines.append(ESCAPE.sub("", TIMESTAMP.sub("", line)).rstrip())
    return lines


def failure_blocks(lines: Sequence[str]) -> list[tuple[str, list[str]]]:
    """Each failed job the validation runner reports, by its label, with the lines of its report."""
    blocks: list[tuple[str, list[str]]] = []
    index = 0
    while index < len(lines):
        if lines[index] != RULE or index + 1 == len(lines) or not lines[index + 1].startswith(FAILED_HEADER):
            index += 1
            continue
        label = lines[index + 1][len(FAILED_HEADER) :]
        index += 2
        if index < len(lines) and lines[index] and set(lines[index]) == {"-"}:
            index += 1
        body: list[str] = []
        while index < len(lines) and not ends_block(lines[index]):
            body.append(lines[index])
            index += 1
        blocks.append((label, body))
    return blocks


def ends_block(line: str) -> bool:
    return line == RULE or bool(CLOSING.search(line)) or line.startswith("##[")


def first_failing_check(lines: Sequence[str]) -> str | None:
    """The first failed job or policy check the log names, in the order the runner printed them."""
    for index, line in enumerate(lines):
        if line == RULE and index + 1 < len(lines) and lines[index + 1].startswith(FAILED_HEADER):
            return lines[index + 1][len(FAILED_HEADER) :]
        policy = POLICY_FAILURE.match(line)
        if policy:
            return policy.group(1)
    return None


def block_reason(body: Sequence[str]) -> str | None:
    """The rerun case a failed job's report shows, or None when it shows a failure of the change; a retry that
    failed is judged by the retry's report alone."""
    content = [line for line in body if line.strip()]
    if len(content) > 1 and content[0].startswith(RETRIED) and content[1] == RETRY_FAILED:
        return block_reason(body[body.index(RETRY_FAILED) + 1 :])
    if content and TERMINATED.match(content[0]):
        return "termination"
    text = "\n".join(body)
    if len(content) == 1 and SILENT_EXIT.match(content[0]):
        return "silent-exit"
    lowered = text.casefold()
    if any(marker in lowered for marker in SERVICE_MARKERS):
        return "service"
    return None


def classify_log(lines: Sequence[str]) -> tuple[str | None, str | None]:
    """The rerun case a failed validation step's log shows, or None for a defect, and the first failing check."""
    first = first_failing_check(lines)
    blocks = failure_blocks(lines)
    if not blocks or any(POLICY_FAILURE.match(line) for line in lines):
        return None, first
    for label, body in blocks:
        if block_reason(body) is None:
            return None, label
    return block_reason(blocks[0][1]), blocks[0][0]


def judge_leg(client: GitHubClient, repository: str, job: dict[str, Any]) -> Leg:
    """Why a failed leg failed. `judge` has checked the job's name and conclusion by kind; its steps are checked
    here."""
    name = flat_text(job.get("name") or "unnamed leg")
    conclusion = job.get("conclusion")
    if conclusion == "cancelled":
        return Leg(name, "cancelled", "the leg was cancelled")
    if conclusion == "startup_failure":
        return Leg(name, "service", "the leg did not start")
    steps = objects(job.get("steps"), "a job's steps")
    for step in steps:
        for key in ("name", "conclusion"):
            member(step, key, str, "a step")
    failed = [str(step.get("name")) for step in steps if step.get("conclusion") == "failure"]
    if conclusion == "timed_out":
        return Leg(name, None, f"the leg's time limit{f' in {flat_text(failed[0])}' if failed else ''}")
    setup = next((step for step in failed if step not in VALIDATION_STEPS), None)
    if setup is not None:
        return Leg(name, "service", flat_text(setup))
    job_id = member(job, "databaseId", int, "a job")
    if job_id is None:
        raise malformed("a failed job without its id")
    log = client.run(["run", "view", "--repo", repository, "--job", str(job_id), "--log-failed"])
    reason, check = classify_log(log_lines(log.stdout))
    return Leg(name, reason, flat_text(check or (failed[0] if failed else "unknown")))


def judge(client: GitHubClient, repository: str, pull: Pull, number: int) -> Judgement:
    """What a red required check on `pull`, whose run is `number`, means: a superseded head, a rerun case, a spent
    rerun, or a defect."""
    run = client.json(["run", "view", str(number), "--repo", repository, "--json", RUN_FIELDS])
    if not isinstance(run, dict):
        raise malformed("a workflow run that is not an object")
    head = member(run, "headSha", str, "a workflow run")
    if not head:
        raise malformed("a workflow run without its head")
    # The attempt decides whether a rerun is spent, so one the run does not report is never read as its first.
    attempt = reported(run, "attempt", int, "a workflow run")
    if head != pull.head:
        return Judgement(number, attempt, head, "superseded", "", "", "", short(pull.head))
    newest, reruns = head_runs(client, repository, head)
    if newest > number:
        return Judgement(number, attempt, head, "superseded", "", "", "", f"run {newest}")
    jobs = objects(run.get("jobs"), "a workflow run's jobs")
    for job in jobs:
        member(job, "name", str, "a job")
        # A leg's conclusion and the run's decide between a defect and a rerun, so one the listing leaves out is never
        # read as a leg that passed or a run that was not cancelled; gh reports an unfinished one as empty text.
        reported(job, "conclusion", str, "a job")
    if not jobs:
        # A finished run lists its jobs, so judging one that lists none would read no legs as legs that passed.
        raise malformed("a workflow run that lists no jobs")
    reported(run, "conclusion", str, "a workflow run")
    legs = [job for job in jobs if job.get("name") != REQUIRED_CHECK and job.get("conclusion") in FAILED_LEG]
    if legs:
        judged = [judge_leg(client, repository, job) for job in legs]
        leg = next((each for each in judged if each.reason is None), judged[0])
    elif run.get("conclusion") == "cancelled":
        leg = Leg("the run", "cancelled", "the run was cancelled")
    else:
        leg = Leg(REQUIRED_CHECK, "service", f"{REQUIRED_CHECK} failed with every leg passed")
    kind = "defect" if leg.reason is None else "rerun" if reruns is not None and reruns < RERUNS_PER_HEAD else "spent"
    return Judgement(number, attempt, head, kind, leg.reason or "", leg.name, leg.check)


def head_runs(client: GitHubClient, repository: str, head: str) -> tuple[int, int | None]:
    """The newest pull request run of the required check's workflow on `head`, by its id, or 0 when none is listed, and
    how many reruns every such run on `head` had, or None when GitHub holds more runs on it than are listed.

    A run's first attempt is its own and each rerun adds one, while an edit of the pull request's title or body starts
    another run on the same head at its first attempt, so the reruns a head had are counted over all its runs: counted
    on the newest alone, each edit would reset them."""
    arguments = ["run", "list", "--repo", repository, "--workflow", REQUIRED_CHECK, "--commit", head]
    # GitHub lists the newest run first, so a listing cut at RUNS_LISTED leaves out only older runs.
    listing = client.capped_list([*arguments, "--event", PULL_EVENT, "--json", "databaseId,attempt"], RUNS_LISTED)
    ids, reruns = [], 0
    for item in objects(listing.items, "a workflow run listing"):
        number, attempt = item.get("databaseId"), item.get("attempt")
        if type(number) is not int or type(attempt) is not int or attempt < 1:
            raise malformed("a workflow run without its integer id or its attempt")
        ids.append(number)
        reruns += attempt - 1
    return max(ids, default=0), None if listing.cut else reruns


def judge_red(client: GitHubClient, repository: str, pull: Pull, outcome: Outcome, dry_run: bool) -> None:
    # A check names no run only while it is MISSING (required_check), which is never judged.
    if pull.check.state in UNJUDGED or pull.check.run is None:
        return
    try:
        judgement = judge(client, repository, pull, pull.check.run)
    except GitHubError as exc:
        outcome.failed(pull.number, "judge", exc)
        return
    state = "current" if judgement.kind != "superseded" else f"superseded by {judgement.superseded_by}"
    tested = f"run {judgement.run} attempt {judgement.attempt} head {short(judgement.head)}"
    outcome.lines.append(f"JUDGED #{pull.number} {tested} {state}")
    if judgement.kind == "defect":
        outcome.lines.append(
            f'DEFECT #{pull.number} {flat_text(pull.branch)} leg "{judgement.leg}" check "{judgement.check}"'
        )
        name_unprintable_branch(pull, outcome)
        outcome.flagged = True
    elif judgement.kind == "spent":
        outcome.lines.append(
            f"RERUN_SPENT #{pull.number} run {judgement.run} attempt {judgement.attempt} {judgement.reason} "
            f'leg "{judgement.leg}"'
        )
        name_unprintable_branch(pull, outcome)
        outcome.flagged = True
    elif judgement.kind == "rerun":
        rerun(client, repository, pull, judgement, outcome, dry_run)


def judge_text(client: GitHubClient, repository: str, pull: Pull, outcome: Outcome) -> None:
    """Name a red TEXT_CHECK as a defect for the pull request's owner, by the first failing check its job's log names:
    its title or its body, or a base change, which an edit or a push clears and a rerun never does."""
    if pull.text.state in UNJUDGED:
        return
    check = "the check names no job"
    if pull.text.job is not None:
        try:
            log = client.run(["run", "view", "--repo", repository, "--job", str(pull.text.job), "--log-failed"])
        except GitHubError as exc:
            outcome.failed(pull.number, "judge", exc)
            return
        check = flat_text(first_failing_check(log_lines(log.stdout)) or "its log names no check")
    outcome.lines.append(f'DEFECT #{pull.number} {flat_text(pull.branch)} leg "{TEXT_CHECK}" check "{check}"')
    name_unprintable_branch(pull, outcome)
    outcome.flagged = True


def rerun(
    client: GitHubClient, repository: str, pull: Pull, judgement: Judgement, outcome: Outcome, dry_run: bool
) -> None:
    line = f'RERUN #{pull.number} run {judgement.run} {judgement.reason} leg "{judgement.leg}"'
    if dry_run:
        outcome.actions.append("would-rerun")
        outcome.lines.append(f"WOULD_{line}")
        return
    try:
        client.run(["run", "rerun", str(judgement.run), "--repo", repository, "--failed"])
    except GitHubError as exc:
        outcome.failed(pull.number, "rerun", exc)
        return
    outcome.actions.append("rerun")
    outcome.lines.append(line)


def arm(client: GitHubClient, repository: str, pull: Pull, outcome: Outcome, dry_run: bool) -> None:
    """Arm squash auto-merge on `pull`, or, when a Shepherd-hold line holds it, turn off an auto-merge already armed."""
    if pull.hold is not None:
        outcome.lines.append(f'HELD #{pull.number} {flat_text(pull.branch)} "{pull.hold}"')
        if pull.armed:
            merge_option(client, repository, pull, outcome, ("disarm", "disarmed", "--disable-auto"), dry_run)
        return
    if not pull.armed:
        merge_option(client, repository, pull, outcome, ("arm", "armed", "--auto", "--squash"), dry_run)


def merge_option(
    client: GitHubClient, repository: str, pull: Pull, outcome: Outcome, step: tuple[str, ...], dry_run: bool
) -> None:
    """Run `gh pr merge` on `pull` with the options after `step`'s step and action, and add the action, or the
    step's would- form with `dry_run`."""
    name, action, *options = step
    if dry_run:
        outcome.actions.append(f"would-{name}")
        return
    try:
        client.run(["pr", "merge", str(pull.number), "--repo", repository, *options])
    except GitHubError as exc:
        outcome.failed(pull.number, name, exc)
        return
    outcome.actions.append(action)


def armed(pull: Pull, outcome: Outcome) -> bool:
    """Whether `pull` is armed once this tick's writes are made: armed before and not held, or armed now."""
    return (pull.armed and pull.hold is None) or bool({"armed", "would-arm"} & set(outcome.actions))


def update(
    client: GitHubClient,
    repository: str,
    pulls: Sequence[Pull],
    places: tuple[set[int], set[int]],
    holds: dict[int, str],
    outcomes: dict[int, Outcome],
    dry_run: bool,
) -> None:
    """Merge main into the one armed pull request that is behind, green or pending, and furthest along in Validation,
    the oldest among equals, while no armed one that is current, green or pending, and not blocked merges first.
    `pulls` are the admitted pull requests alone, so one the shepherd does not admit holds no update. `places` holds
    the numbers of the pull requests behind main and of those blocked: out of step, in conflict, or held by GitHub
    past both required checks."""
    behind, blocked = places
    ready = [
        pull
        for pull in pulls
        if pull.check.state in UPDATABLE and pull.text.state in UNJUDGED and armed(pull, outcomes[pull.number])
    ]
    merging = any(pull.number not in behind and pull.number not in blocked for pull in ready)
    candidates = [pull for pull in ready if pull.number in behind and (not holds or pull.number in holds)]
    due = None if merging else min(candidates, key=lambda pull: (-pull.check.progress, pull.number), default=None)
    for pull in ready:
        outcome = outcomes[pull.number]
        if pull.number not in behind:
            continue
        if holds and pull.number not in holds:
            outcome.actions.append("held")
        elif pull is not due:
            outcome.actions.append("next-tick")
        elif dry_run:
            outcome.actions.append("would-update")
        else:
            try:
                client.run(["pr", "update-branch", str(pull.number), "--repo", repository])
            except GitHubError as exc:
                outcome.failed(pull.number, "update", exc)
                continue
            outcome.actions.append("updated")


def read_merged(client: GitHubClient, repository: str) -> list[Merged]:
    """The MERGED_LISTED most recently merged pull requests, with each one's head branch and head commit. GitHub lists
    the newest first, so a listing cut there leaves out only pull requests merged before them, which earlier ticks
    saw."""
    arguments = ["pr", "list", "--repo", repository, "--state", "merged", "--json", "number,headRefName,headRefOid"]
    listing = client.capped_list(arguments, MERGED_LISTED)
    found = []
    for item in objects(listing.items, "a merged pull request listing"):
        number = member(item, "number", int, "a merged pull request")
        branch = member(item, "headRefName", str, "a merged pull request")
        if number is None or branch is None:
            raise malformed("a merged pull request without its number or branch")
        found.append(Merged(number, branch, member(item, "headRefOid", str, "a merged pull request") or ""))
    return found


def own_history(git: GitClient, top: Path, heads: Sequence[str], base: str | None) -> dict[str, list[str]]:
    """The parents of each commit `heads` reach that origin's main, `base`, does not, by the commit. A head git does
    not hold is passed over. Raises ShepherdError when origin has no main, or git does not hold `base`, as when the hub
    was not fetched since main moved, since every commit main gained since the last fetch would then count as a head's
    own, and GitError naming git's reason when git cannot tell whether it holds `base`."""
    if not heads:
        return {}
    if base is None:
        raise ShepherdError(f"{REMOTE} has no {BASE}, so a merged head's own commits cannot be told from {BASE}'s")
    if git.commit_of(base, directory=top) is None:
        raise ShepherdError(
            f"git does not hold {REMOTE}'s {BASE} {short(base)}, so a merged head's own commits cannot be told "
            f"from {BASE}'s; fetch {REMOTE} in the hub"
        )
    # Each head after --end-of-options, so none is read as an option; ^base excludes what base reaches, as --not does.
    listing = git.output(
        ["rev-list", "--parents", "--ignore-missing", "--end-of-options", *heads, f"^{base}"], directory=top
    )
    return {commit: parents for commit, *parents in (line.split() for line in output_lines(listing) if line)}


def local_branches(git: GitClient, top: Path) -> dict[str, str]:
    """The commit each local branch holds, by its name."""
    listing = git.output(["for-each-ref", "--format=%(objectname)%00%(refname)", "refs/heads/"], directory=top)
    tips = {}
    for line in listing.split("\n"):
        commit, _, name = line.partition("\0")
        if name.startswith("refs/heads/"):
            tips[name[len("refs/heads/") :]] = commit
    return tips


def merged_lines(
    git: GitClient, client: GitHubClient, place: Place, pulls: Sequence[Pull], base: str | None
) -> list[str]:
    """A MERGED line for each worktree but the hub that a merged pull request carried and no open one of this
    repository, a draft included, does. A pull request from another repository holds no worktree's line back, by its
    branch's name or by its head: only one whose head branch is in this repository shows that branch still open."""
    merged = read_merged(client, place.repository)
    own = [pull for pull in pulls if not pull.cross_repository]
    open_branches = {pull.branch for pull in own}
    open_heads = {pull.head for pull in own}
    candidates = [
        worktree
        for worktree in place.worktrees[1:]
        if worktree.branch not in open_branches and worktree.head not in open_heads
    ]
    if not candidates or not merged:
        return []
    history = own_history(git, place.top, sorted({each.head for each in merged if each.head}), base)

    def in_base(commit: str) -> bool:
        # Asked only of a parent of a merged head's own commit, which origin's main holds unless it is one too.
        return commit not in history

    local = local_branches(git, place.top)
    lines = []
    for worktree in candidates:
        found = [each for each in merged if each.head and carried(worktree.head, each.head, history, in_base)]
        if not found:
            continue
        others = {other.branch for other in place.worktrees if other.path != worktree.path}
        branches = [worktree.branch] if worktree.branch else []
        for each in sorted(found, key=lambda item: -item.number):
            tip = local.get(each.branch)
            if (
                tip is not None
                and each.branch not in others
                and each.branch not in branches
                and carried(tip, each.head, history, in_base)
            ):
                branches.append(each.branch)
        number = max(each.number for each in found)
        path = Path(worktree.path).as_posix()
        if not all(prints_as_is(name, flat_text) for name in (path, *branches)):
            # repo-cleanup would be handed the escaped path or branch, which names another folder or branch or none.
            lines.append(f'MERGED_UNPRINTABLE #{number} worktree "{flat_text(path)}"')
            continue
        named = "".join(f" branch {branch}" for branch in branches)
        lines.append(f'MERGED #{number} worktree "{path}"{named}')
    return lines


def pull_line(pull: Pull, outcome: Outcome) -> str:
    return (
        f"PR #{pull.number} {flat_text(pull.branch)} {flat_text(pull.merge_state)} auto-merge "
        f"{'on' if pull.armed else 'off'} head {short(pull.head)} {REQUIRED_CHECK} {flat_text(pull.check.state)} "
        f"title-and-body {flat_text(pull.text.state)} {','.join(outcome.actions) or 'none'}"
    )


def act(client: GitHubClient, repository: str, pull: Pull, outcome: Outcome, stale: str | None, dry_run: bool) -> None:
    """Name `pull` when it is not admitted; otherwise arm it, and name it when it is out of step, where `stale` is its
    branch's commit on origin, or in conflict, and judge each of its red checks."""
    named = f"{flat_text(pull.branch)} head {short(pull.head)}"
    if not admitted(pull):
        source = "from another repository" if pull.cross_repository else f"onto {flat_text(pull.base)}"
        outcome.lines.append(f"NOT_ADMITTED #{pull.number} {named} {source}")
        outcome.flagged = True
        return
    arm(client, repository, pull, outcome, dry_run)
    if stale is not None:
        outcome.lines.append(f"OUT_OF_STEP #{pull.number} {named} branch {short(stale)}")
        name_unprintable_branch(pull, outcome)
        outcome.flagged = True
        return
    if pull.merge_state == CONFLICTED:
        outcome.lines.append(f"CONFLICT #{pull.number} {named} merge {REMOTE}/{BASE} and resolve")
        name_unprintable_branch(pull, outcome)
        outcome.flagged = True
    if blocked_past_checks(pull):
        outcome.lines.append(f"MERGE_BLOCKED #{pull.number} {named} both required checks passed")
        name_unprintable_branch(pull, outcome)
        outcome.flagged = True
    judge_red(client, repository, pull, outcome, dry_run)
    judge_text(client, repository, pull, outcome)


def blocked_past_checks(pull: Pull) -> bool:
    """Whether GitHub blocks `pull`'s merge for something other than its required checks, both of which passed, such
    as an unresolved review conversation, so it does not merge next however long the tick waits. A held pull request
    is not armed, so GitHub's block is not what keeps it."""
    return (
        pull.merge_state == BLOCKED_MERGE
        and pull.hold is None
        and pull.check.state in PASSED
        and pull.text.state in PASSED
    )


def name_unprintable_branch(pull: Pull, outcome: Outcome) -> None:
    """After a line the skill messages the session holding `pull`'s branch for, an UNPRINTABLE_BRANCH line, once, when
    the branch would not print as it is, since the session would be looked for by another branch's name."""
    line = unprintable_branch(pull.number, pull.branch)
    if line is not None and line not in outcome.lines:
        outcome.lines.append(line)


def premerge_reviews(
    client: GitHubClient, place: Place, pulls: Sequence[Pull], heads: dict[str, str], reviews: Callable[[str], Reader]
) -> list[str]:
    """The pre-merge review's lines (premerge_review.py) for each admitted pull request in step with its branch, not
    in conflict, and with a Validation check that is neither red nor missing; a red head waits for its fix."""
    ready = [
        Head(pull.number, pull.branch, pull.head)
        for pull in pulls
        if admitted(pull)
        and out_of_step(pull, heads) is None
        and pull.merge_state != CONFLICTED
        and pull.check.state in UPDATABLE
    ]
    if not ready:
        return []
    try:
        read = reviews(place.repository)
    except ReviewUnread as exc:
        return [f"REVIEW_UNREAD {flat_text(str(exc))}"]
    return review_lines(client, heads.get(BASE), place.repository, ready, read)


def tick(
    git: GitClient,
    client: GitHubClient,
    directory: Path,
    *,
    dry_run: bool,
    emit: Callable[[str], None],
    reviews: Callable[[str], Reader] | None = None,
) -> int:
    """Run one tick from `directory`, printing each line through `emit`, and return the exit status. `reviews` opens
    the reader of a repository's pre-merge reviews; without it the tick checks none."""
    try:
        place = locate(git, directory)
    except (GitError, ShepherdError) as exc:
        emit(f"FAILED {flat_text(str(exc))}")
        return 1
    if dry_run:
        emit("DRY_RUN the hub is not fetched, and nothing is armed, disarmed, updated, or rerun")
    emit(single_line(f"REPOSITORY {place.repository}"))
    hub, flagged = hub_line(git, place, dry_run)
    emit(single_line(hub))
    differing = hub_differences(git, place, dry_run)
    for line in differing:
        emit(single_line(line))
    flagged = flagged or bool(differing)
    try:
        listed = read_pulls(client, place.repository)
    except GitHubError as exc:
        emit(f"FAILED cannot list the open pull requests: {flat_text(str(exc))}")
        return 1
    try:
        heads = branch_heads(git, place.top)
    except GitError as exc:
        emit(f"FAILED cannot read {REMOTE}'s branches: {flat_text(str(exc))}")
        return 1
    pulls = [pull for pull in listed if not pull.draft]
    flagged = shepherd_pulls(git, client, place, pulls, heads, dry_run, emit) or flagged
    for line in premerge_reviews(client, place, pulls, heads, reviews) if reviews is not None else []:
        emit(single_line(line))
    try:
        for line in merged_lines(git, client, place, listed, heads.get(BASE)):
            emit(single_line(line))
    except (GitError, GitHubError, ShepherdError) as exc:
        emit(f"MERGED_FAILED {flat_text(str(exc))}")
        flagged = True
    emit(single_line(f"REMAINING {len(pulls)}"))
    return 1 if flagged else 0


def shepherd_pulls(
    git: GitClient,
    client: GitHubClient,
    place: Place,
    pulls: Sequence[Pull],
    heads: dict[str, str],
    dry_run: bool,
    emit: Callable[[str], None],
) -> bool:
    """Arm, hold, name, judge, and update the open pull requests that are not drafts, print their lines through
    `emit`, and return whether any line is for the shepherd's judgment."""
    acted_on = [pull for pull in pulls if admitted(pull)]
    holds = {pull.number: path for pull in acted_on if (path := holding_path(pull.changed_paths)) is not None}
    for number, path in holds.items():
        emit(single_line(f"HOLD #{number} changes {flat_text(path)}"))
    outcomes = {pull.number: Outcome() for pull in pulls}
    stale = {pull.number: branch for pull in pulls if (branch := out_of_step(pull, heads)) is not None}
    behind = {
        pull.number
        for pull in acted_on
        if pull.number not in stale and is_behind(git, place.top, pull, heads.get(BASE))
    }
    blocked = set(stale) | {
        pull.number for pull in pulls if pull.merge_state == CONFLICTED or blocked_past_checks(pull)
    }
    for pull in pulls:
        act(client, place.repository, pull, outcomes[pull.number], stale.get(pull.number), dry_run)
    update(client, place.repository, acted_on, (behind, blocked), holds, outcomes, dry_run)
    for pull in pulls:
        emit(single_line(pull_line(pull, outcomes[pull.number])))
        for line in outcomes[pull.number].lines:
            emit(single_line(line))
    return any(outcome.flagged for outcome in outcomes.values())


def parse_arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run one merge-shepherd tick over the open pull requests.")
    parser.add_argument(
        "--dry-run", action="store_true", help="list and judge, and print what would change, without writing"
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    arguments = parse_arguments(argv)
    return tick(GitClient(), GitHubClient(), Path.cwd(), dry_run=arguments.dry_run, emit=print, reviews=archive_reader)


if __name__ == "__main__":
    run_main(main)
