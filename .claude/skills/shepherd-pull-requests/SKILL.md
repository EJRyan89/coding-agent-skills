---
name: shepherd-pull-requests
description: "Run one merge-shepherd tick from the hub over this repository's open pull requests: fast-forward main, arm auto-merge, merge main into behind branches, judge each red Validation check as a rerun or a defect, review each head report-only once, and name each merged worktree to retire."
argument-hint: "[--dry-run]"
allowed-tools: ["Bash(python -B .claude/skills/shepherd-pull-requests/scripts/shepherd_pull_requests.py *)", "PowerShell(python -B .claude/skills/shepherd-pull-requests/scripts/shepherd_pull_requests.py *)", "Skill"]
disable-model-invocation: true
---

# Shepherd pull requests

One tick keeps the open pull requests merging. `.claude/skills/shepherd-pull-requests/scripts/shepherd_pull_requests.py` does every deterministic step, and its docstring lists every line. Your part is the messages, the judgment it leaves you, and naming each merged worktree for the user to retire.

## 1. Run the tick

From the hub on `main`, in the hub's own session:

```bash
python -B .claude/skills/shepherd-pull-requests/scripts/shepherd_pull_requests.py
python -B .claude/skills/shepherd-pull-requests/scripts/shepherd_pull_requests.py --dry-run
```

The second form lists and judges and writes nothing. From anywhere else, such as a worktree, run only that one; its `HUB` line says the hub is left to the hub's own session. Never rebase or force-push a pull request's branch, and never update a behind pull request the tick left `next-tick`: it updates one at a time, since an update cancels the run in flight on the branch it updates.

## 2. Act on the lines

- `NOT_ADMITTED #<number> <branch> head <commit> from another repository|onto <base>`: a pull request the tick does not admit. Tell the user once per head, naming the pull request; never message a session about it or act on it, since merging it stays the maintainer's call.
- `DEFECT #<number> <branch> leg "<leg>" check "<check>"`: a failure of the change. Message the session whose worktree holds `<branch>`, naming the pull request, the leg, and the check, once per head; it fixes the cause. When no session holds the branch, tell the user. Never fix it here. Leg `Pull request title and body` is the required check of the pull request's title and body, or a base change: its fix is an edit of the text or a push, and it is never rerun.
- `OUT_OF_STEP #<number> <branch>`: GitHub missed a push to `<branch>`, so the pull request records an older head and can be neither judged nor updated. Message the session whose worktree holds `<branch>` to merge `origin/main` and push, once per head; when no session holds it, tell the user, since closing and reopening the pull request is the maintainer's call.
- `CONFLICT #<number> <branch>`: the pull request conflicts with `main`, which only its owner can resolve. Message the session whose worktree holds `<branch>` to merge `origin/main`, resolve the conflict, and push, once per head; when no session holds it, tell the user.
- `MERGE_BLOCKED #<number> <branch>`: GitHub blocks the merge for something its owner must clear, such as an unresolved review conversation, so the tick updates the next behind pull request instead. Message the session whose worktree holds `<branch>` to clear it, once per head; when no session holds it, tell the user.
- `UNPRINTABLE_BRANCH #<number> <branch>`: printed once per pull request, after its first `OUT_OF_STEP`, `CONFLICT`, `MERGE_BLOCKED`, `DEFECT`, `RERUN_SPENT`, or `REVIEWED` line: its branch does not print as it is, so no session can be found by the printed name. Message no session for that pull request; tell the user its number and what each of that pull request's lines asks.
- `RERUN_SPENT`: a rerun case on a head already rerun once. Read the run's failed log, `gh run view <run> --log-failed`, and decide: when the failure is plainly the runner's or a service's, not the change's, rerun it with `gh run rerun <run> --failed`; otherwise treat it as a defect. A `DEFECT` whose log shows such a failure is the same call. Both `gh run` commands are deliberately ungranted, so the user approves each at its prompt: the script spends a head's one rerun itself, and a further one, or a defect read as the runner's, is a judgment the user sees before it is made.
- `HOLD #<number> changes <path>`: every other pull request's update waits until that one merges. Say so when you report.
- `HELD #<number> <branch> "<reason>"`: a `Shepherd-hold: <reason>` line in the pull request's body keeps it unarmed. Say so when you report; deleting the line releases it, as "An orchestrator and a shepherd" in `docs/parallel-sessions.md` says.
- `HUB "<path>" not fast-forwarded: <reason>` from a tick in the hub: the hub is off `main`, has a tracked change, diverged, could not fetch, or found no `refs/remotes/origin/main` after the fetch. Tell the user the reason; the next tick tries again.
- `HUB_DIFFERS "<path>" <difference>`: the hub has a change or an untracked file, is off `main`, holds a commit origin's `main` lacks, or could not be read, from a tick in the hub or in a worktree. A write a session makes in the hub by mistake shows here. So does a change since the previous tick to the hub's git configuration, a hook in `.git/hooks/` (not git's `.sample` files, nor the hooks a `core.hooksPath` points at elsewhere), or `.git/info/exclude` or `.git/info/attributes`: `its git configuration changed since the previous tick: <setting> added|changed|removed, ...`, `its git hooks or info files changed since the previous tick: <path> added|changed|removed, ...`, or `its record of the previous tick, <path>, could not be read|written: <reason>`. Each is named once, at the first tick after the change, except while the record cannot be written: the record stays as it was, so each tick names the same differences again beside its `could not be written` line. Tell the user what differs; never clean, switch, or reset the hub yourself.
- `PR_FAILED`, `MERGED_FAILED`, or a last line `FAILED <reason>`: report the reason; the next tick tries again.
- `REMAINING 0`: any open pull requests are drafts, which the tick skips. Keep the tick running while a draft is waiting to be marked ready. Stop whatever repeats the tick, such as a scheduled prompt, once no pull request is open.

`JUDGED`, `RERUN`, `PR`, and any other `HUB` lines, such as one from a linked worktree, need nothing from you, nor do `REPOSITORY <owner>/<name>`, the repository the tick reads, and `DRY_RUN`, which opens a `--dry-run` tick.

## 3. Review each head

The pre-merge review is report-only: it never holds, disarms, or delays a pull request. The tick reads this machine's code-review archive and names each admitted head in step, not in conflict, and with a check neither red nor missing:

- `REVIEW_DUE #<number> <branch> head <commit> first|since <commit> <version>`: no review by this repository's reviewer covers the pull request as it would merge yet: its head, or its base, as after GitHub retargets it, changed what the review read. The head and the review it follows, `first`, or the latest record's head and its `v<version>` or `legacy`, name the review due. The tick also prints one `REVIEW_ARGUMENTS <arguments>` line covering every due head. From the hub's own session only, invoke `review-prs` through the `Skill` tool once with exactly those arguments. The record it writes covers each head from the next tick on, so a tick without that line starts no review.
- `REVIEWED #<number> <branch> head <commit> <version> <verdict> report "<report>"`, `report none` when a legacy review's report is gone, and `carried from <commit>` when the head moved but its changes on `main` compare as the review read them: a review covers the pull request. The first time a pull request's `REVIEWED` line names a version, tell the orchestrating session and the session whose worktree holds the branch its verdict and report path, and that each SHOULD FIX needs its disposition; when an `UNPRINTABLE_BRANCH` line follows it, tell the user that instead of messaging the branch's session. Never post a report or a finding on the pull request: a public text passes a scan this skill cannot run, so the orchestrating session relays the findings and posts any summary itself.
- A pull request `review-prs` fails stays due. Try it again on the next tick, at most once per head and review it follows, as its `REVIEW_DUE` line names them, then tell the user. A review is its head, its base, and its version, so the same head reviewed again on another base is another review, relayed and retried as its own.
- `REVIEW_UNCOMPARED #<number> <branch> head <commit> <reason>`: GitHub could not compare the moved head or base with its review, such as after a lost login, so no review is due for it. Tell the user the reason once; never review it for this line.
- `REVIEW_UNREAD <reason>`: tell the user once why the review configuration is unavailable. Ask them to check the entry described under "Configure" in `review-repository`.
- `REVIEW_UNREAD #<number> <reason>`: tell the user once which pull request's records could not be read and why. Ask them to restore access to the archive record or recover it from a valid copy. The next tick checks it again.

## 4. Hand off each merge

Each `MERGED #<number> worktree "<path>" branch <branch>` names a worktree whose pull request merged, matched by the commit it has checked out and never by its branch's name, and each local branch to delete: one `branch <branch>` for the worktree's own, and another for the pull request's when one of that name holds a commit it carried; a detached worktree with no such branch has none. First confirm that no live session still works in `<path>` or on a named branch, and archive the owning session once it is idle. Then tell the user to retire it by typing `/repo-cleanup` with the hub's absolute path in a hub session, not one inside `<path>`, or to retire it themselves from the hub with `git worktree remove` and `git branch -D`. Never start it yourself or remove the worktree or a branch by hand: `repo-cleanup` is user-only because it deletes, and it proves the merge again before it removes the worktree and deletes each branch, and offers one it cannot prove, such as an unpushed worktree branch.

A `MERGED_UNPRINTABLE #<number> worktree "<path>"` line takes the place of `MERGED` for a worktree whose path or one of whose branches a line cannot print as it is: `<path>` is shown with each such character escaped, so it names another folder or none. Confirm that no live session still works there, as for `MERGED`, and archive the owning session once it is idle. Then tell the user to retire it themselves from the hub, finding its real folder and branch with `git worktree list`. Never pass `<path>` to a command or a session.
