# Parallel sessions

Several agent sessions often work in this repository at the same time. Sessions that share one checkout also
share its HEAD, its index, and its working tree. When one session switches branch or commits, it takes along
whatever another session has left uncommitted. This has happened here. The rules in `CLAUDE.md` prevent it by
giving each task its own git worktree. This page covers the reasoning and how a write that reaches the hub
anyway is found.

## Layout

```text
coding-agent-skills/                hub: always on main, always clean, never edited
  .claude/worktrees/                gitignored
    feat-<name>/                    branch feat/<name>
    fix-<name>/                     branch fix/<name>
    inv-<topic>/                    investigations that may produce no commits
```

The trees go in `.claude/worktrees/` because Claude Code uses that folder. `EnterWorktree name:` and the
desktop app both create session worktrees there by default. `EnterWorktree path:` will switch a session that is
already in a worktree only to another tree under that folder.

The folder is gitignored, so the hub stays clean:

- `git status` in the hub does not list the trees.
- The hub's dirty count stays at zero.
- `tests/run_validation.py` skips the folder when it scans for private references, because that scan reads only
  files git does not ignore.

`tools/worktrees.py new` refuses to create a tree until the hub ignores the folder.

Two things follow from nesting:

- Deleting or re-cloning the hub folder deletes every worktree inside it.
- `git clean -x` in the hub would remove them, so never run it there.

`python tools/worktrees.py new <kind> <name>` creates a worktree from the hub's local `main`, with no upstream.
The kind is a pull request title type, which the title check then holds the branch's pull request to, or `inv`;
`new` refuses any other kind and names the ones it takes. Pull `main` in the hub first if it may be behind. `python tools/worktrees.py list`, which needs a Git that accepts `worktree list -z` and on an older one ends with an error naming the Git needed and the one found, shows one row per worktree:

| Column | Meaning |
|---|---|
| state | `hub`, `in progress`, `no commits`, `missing`, `not a folder` when a file stands in the worktree's place, `unreadable` when git cannot read the checkout, or `unknown` when git cannot count its commits against `main` |
| ahead/behind | Relative to `main`; `?` when git cannot count them, or a shallow clone cannot tell a count other than 0. |
| dirty | Number of paths with uncommitted changes, untracked files included and a rename counted once. |

The survey reads each checkout as `repo-cleanup` does, through ejryan89-skill-core's `git_worktrees`, and never writes a
checkout's index, so it takes no lock a session committing there could meet. The hub row reads `off main` or `dirty`
when the hub has drifted. Merged state is not reported: squash merges leave every branch looking unmerged, so a
branch's pull request is the only reliable record.

## Retiring a worktree

After a task's pull request merges, run the `repo-cleanup` skill on the hub (by repository name, or by the hub's
absolute path), from a session in the hub or outside the clone, never one inside the worktree it retires. Retiring
by hand from the hub, `git worktree remove <path>` and `git branch -D <kind>/<name>`, works too. In one pass it does
the following:

- **Updates the hub.** It fetches with prune and fast-forwards `main`.
- **Removes finished worktrees.** A clean worktree is removed when its branch's pull request merged, whether or
  not its remote branch still exists; when its remote branch is gone and it has no pull request; or when it was
  pushed under its own name, has no pull request, and `main` holds both its tip and its remote branch's. A merged
  pull request counts at the branch's exact local tip, at one of its commits followed only by "Update branch"
  merges, or when its merge commit made the branch's whole change. A clean worktree whose pull request closed
  without a merge is removed too, but its branch is kept and asked about.
- **Deletes their branches, squash merges included.** `git branch -d` refuses a squash-merged branch, so
  `repo-cleanup` proves a branch merged itself, by one of the proofs above or because `main` holds it, and deletes it
  only while it is at the commit it proved. A branch not checked out in a worktree is deleted by the same rules.
- **Removes leftover folders.** Empty parent folders of a removed tree go, but `.claude` itself always stays,
  because it holds `settings.json`.

It offers, and acts only when you confirm:

- a clean worktree whose branch has no remote and no pull request, since it may hold a task just started;
- a clean detached worktree whose commit is on `main` or a remote branch;
- a folder under `.claude/worktrees` that Git no longer tracks as a worktree;
- a branch whose pull request closed without a merge, and other unmerged branches.

Anything else is kept and reported:

- trees with uncommitted changes, an operation such as a rebase or bisect in progress, refs only that tree sees,
  edits hidden from `git status`, or ignored files other than regenerable build output such as `__pycache__` or a
  project's `bin` and `obj`, which is deleted with the tree;
- open pull requests;
- branches whose pull request status is unmatched or could not be read.

So a tree another session is still using is kept, or only offered, while its branch is unpushed or has an open pull
request. One whose branch was pushed before it had a commit of its own, with no pull request yet, does not: `main`
holds both its tips, so it is removed and its branch deleted. `tools/worktrees.py new` creates the branch without
an upstream, so this needs a push before the first commit. [`repo-cleanup`](skills.md#repo-cleanup) in the skill
reference states every rule in full.

Run it from a session that is **not** inside the tree being retired. Windows will not delete a folder that is
some process's working directory. Git then removes the files and the worktree record but fails on the folder
itself. `repo-cleanup` keeps the branch and says so, and offers the folder as a leftover to delete once nothing
holds it.

To retire a tree by hand instead, run these from the hub:

```bash
git worktree remove '.claude/worktrees/<kind>-<name>'
git branch -D '<kind>/<name>'
```

## An orchestrator and a shepherd

When many tasks run at once, one session orchestrates: it plans the work, starts a session per task in a worktree of
its own, and starts the next task as each pull request merges. A second session, in the hub, shepherds the pull
requests with the [`shepherd-pull-requests`](../.claude/skills/shepherd-pull-requests/SKILL.md) repository skill, one
tick each time the user starts it. A repeating prompt cannot start it: the skill sets `disable-model-invocation`, so a
scheduled task that fires with it as its prompt does not run it
([Skills](https://code.claude.com/docs/en/skills)). Its tested script does one tick: it fast-forwards the hub, arms squash auto-merge, and merges `main` into one armed behind branch whose
`Validation` check is green or pending, and whose title and body check is not red, never by a rebase. It updates none while an armed pull request that is current with `main`,
green or pending, and not blocked by GitHub for anything but its checks merges next, and otherwise the one furthest along in `Validation`, the oldest among equals, leaving
the other behind branches alone, since an update cancels the run in flight on the branch it updates; it holds every
update but that pull request's own while one that changes the validation policies or the runner's selection is open.
It checks that a red run tested the pull request's
current head before judging it, reruns a failure of the runner or a service once per head, counting every run on it (the skill leaves `gh run`
ungranted, so the user sees and approves any further rerun), and names every other
failure for the session that owns the branch, a red title and body check always among them, since an edit or a push
fixes it and a rerun never does. Each worktree whose pull request merged is named for the user to retire with
`repo-cleanup`, run from outside it, judged by the commit it has checked out and never by its branch's name, so a later task on a
merged branch's name is not offered. It admits only pull requests whose head branch is in this repository and that
would merge into `main`: one from a fork or any other repository, or onto another branch, is named as not admitted
and never armed, judged, updated, or rerun, so it merges only when the maintainer merges it. A script rather than a prompt repeats these steps, so neither session spends its context on
them, and the orchestrator keeps its own for the decisions.

The orchestrator plans work in rounds, a line of work per session. It takes issues in this order: those labeled
`requested`, which the maintainer asked for, then defects a user meets, then infrastructure, the validation policies
and tools no user meets; and each round keeps one line for infrastructure, so it never slides. A line takes several
related issues in one component as one pull request, each named on its own `Closes #<number>` line, when the batch is
mechanical or shares one design; a design choice in it is planned first under the
[size gate](implementing-changes.md#size-gate). A trust-boundary fix is never batched with unrelated changes. Each
batch has one narrow adversarial recheck, and anything it finds beyond a regression or the pull request's own promises
is filed rather than held. After each merge only the next pull request ready to merge is brought up to date with
`main`, as the shepherd's tick does, since every other update starts a run the next merge cancels. When a round's pull
requests have merged, `tools/outside_review.py due` says whether an [outside review](releasing.md#outside-review) is due.
[Decisions](design.md#decisions) gives the reasons.

Each tick also checks the pre-merge review, which is report-only. For each admitted pull request in step, not in
conflict, and with a check neither red nor missing, the script reads the machine's code-review archive for its latest
`review-repository` review and applies `review-prs`'s own rule. A review covers the pull request at the head and the
base commit it read, the base being origin's `main` as the tick reads it. When either moved, `review-prs`'s comparison
decides: the same head on another base, as after GitHub retargets a pull request whose lower one in a stack was
squash-merged, by its merge base with each base, and a moved head, as after a merge of `main`, by the files its
changes leave. A comparison that fails or cannot be made covers nothing. The script prints the `review-prs` arguments
that review every pull request no review covers, and the shepherd runs `review-prs` once with them. The review it
records covers that pull request from the next tick on, so a tick starts a review only for one none covers, and never
holds, disarms, or delays a merge for one. A covered pull request's line names the record's verdict and report,
which the shepherd gives the orchestrating session and the session that owns the branch. It posts nothing on the
pull request: a public text first passes
`python -B tools/private_scan.py --terms '<list>' --file '<file>'`, which needs the maintainer's private-term list, so the
orchestrating session relays the findings and posts any public summary itself after that scan prints `CLEAN`. A
contributor who keeps no list owes no scan.
[Pull requests](implementing-changes.md#pull-requests) states what the author answers and how a kind of finding is
promoted to blocking.

Hold a pull request from merging when it comes to owe a gate that calls a model, such as an `evaluate-skill`
citation, that it does not yet cite. Its owner or the orchestrator adds a line of its own to the pull request's body,
`Shepherd-hold: <reason>`, with `gh pr edit <number> --body-file '<file>'`. The next tick turns off its auto-merge and
arms it no more, names it with the reason on a `HELD` line, and still judges and reruns its checks, while it arms and
updates every other pull request as before. Release it by deleting the line once the gate is cited; the next tick arms
it again.

## What is shared even across worktrees

Worktrees isolate files. These are still shared:

- **The stash stack and every ref.** Never pop or drop a stash you did not create.
  - Prefer a temporary WIP commit.
  - If you must stash, push with a unique message, then apply your entry by SHA.
- **Deployer state under `~/.claude`.** The deploy lock is keyed by the home folder, so it spans worktrees: a
  second deploy, or a `--dry-run`, waits a few seconds (`LOCK_WAIT_SECONDS` in `deployer/lock.py`) for the lock, then
  fails with "Another deployment is running" while it is still held. Deploying records its
  source path in the manifest and in the rendered `update-coding-agent-skills` skill, so `deploy.py` refuses to
  deploy from a linked worktree, whose path disappears when the task ends. Deploy from the hub on `main`. A
  `--dry-run` refuses any checkout other than the one the manifest records, as the deployment does, so once the hub
  has deployed into the home it refuses in a linked worktree too. `--canary-home` works anywhere: it deploys into a
  directory under the temporary directory, empty or one an earlier canary deployment marked, that is thrown away
  with the source path it records.
- **Nothing in validation.** Every suite isolates its own temporary home and fixtures, and the suites that
  deploy this repository deploy a temporary copy of it, or into a `--canary-home`. Any number of worktrees can run
  `tests/run_validation.py` at once.

## The hub-state check

Nothing refuses a write to the hub before it happens. The worktree rule keeps each change out of it, `deploy.py`
refuses to deploy from a linked worktree, and a check finds what a write left in the hub afterwards, whatever made
it: ejryan89-skill-core's `hub_state.py`, which the `shepherd-pull-requests` tick and `repo-cleanup`'s report run.

- **The checkout.** The check names each way the hub differs from a clean checkout of `main` at `origin/main`: a
  change or an untracked file, another branch or a detached `HEAD`, a commit `origin/main` lacks, or a commit it
  holds beyond the hub. An untracked `._<name>` that is a regular file, opens with the AppleDouble header, and
  stands beside a `<name>` is the sidecar macOS writes on a FAT, exFAT, or SMB volume, and the check does not name
  it. A tracked one, and an untracked one without the header, without a `<name>` beside it, in a wholly untracked
  folder, or whose folder or checkout top cannot be read, it still names. Nor does it name an untracked `.DS_Store`
  that opens with Finder's header, the store Finder writes into each folder it opens; any other `.DS_Store` it names. The shepherd's tick prints each as a `HUB_DIFFERS` line, but behind, which its `HUB` line
  covers, and `repo-cleanup`'s report each as a `MAIN_DIFFERS` line, from the hub or from a worktree alike.
- **What every worktree shares.** The hub's git configuration, the hooks in its git directory's `hooks/`, and its
  `info/exclude` and `info/attributes` reach every worktree. The tick keeps a record of them in the hub's git
  directory, `hub-state.json` beside its configuration file, as digests and never as values, compares the hub with
  it, and prints each setting, hook, or info file added, changed, or removed since the previous tick as a
  `HUB_DIFFERS` line, leaving out the `branch.<name>.<key>` settings of every branch but `main`, which git writes for
  each worktree branch at its first `push -u`. A `--dry-run` tick compares and leaves the record as it was, and a
  first tick, with no record or one an earlier release wrote, names nothing and records what it read.
- **Telling the user.** Each line is for the user to resolve. A session never cleans, switches, or resets the hub
  on its own account.

The check is a detector, not a control: whatever can write the hub can also rewrite the record beside its
configuration, and a write is named at the next tick or report, not when it happens. Its limits are those the
docstring of `hub_state.py` states.

### Other runtimes

Codex and Copilot CLI run the same check, through the shepherd and `repo-cleanup`, and the `CLAUDE.md` rules on the
hub are what keeps each change out of it on every runtime.

## Session context in a worktree

Claude Code keys session transcripts by the absolute path of the session's working directory, so a worktree
session is filed separately from the hub's. Tracked context travels with the worktree: `CLAUDE.md`,
`.claude/settings.json`, and anything else committed. If the hub's project memory index is not in a worktree
session's context, read it explicitly and say that you did, rather than working without it.

`.claude/settings.json` is tracked and reaches every developer's sessions. It may therefore name its `$schema` and set
`attribution`, which turns off Claude Code's commit trailers, pull request footer, and session links for this
repository, and nothing else, no hook among them. A rule about what a developer must allow belongs in that developer's
own user settings or `settings.local.json`. `tests/run_validation.py` fails if any other top-level key appears, if
`$schema` names another schema, if `attribution` is anything but `{"commit": "", "pr": "", "sessionUrl": false}`, or if
a `settings.local.json` is ever committed.

### Claude Code's worktree isolation

A session that enters a worktree with `EnterWorktree` also runs under Claude Code's own worktree isolation. It
is separate from [the hub-state check](#the-hub-state-check): Claude Code enforces it in every repository, and nothing in this
repository can configure or relax it. It refuses any shell command it cannot prove stays inside the worktree,
with a message that begins "This session is isolated in the worktree". It fails closed by design, so it also
refuses harmless commands, including read-only ones that never touch the hub.

The message usually names its reason, such as "runs python with a value computed at runtime" or "names git in
a form too complex to verify", and sometimes suggests the fix. Which part of a refused command triggered it is
not always clear, but these workarounds have held up:

- **Literal paths.** Write a path out instead of computing it: not `python -B "$TEMP/edit.py"`, and not a glob
  with backslash-escaped spaces.
- **Quoted operands.** In a loop, double-quote a variable that stands where an option may
  (`"skills/$f/SKILL.md"`), or put `--` before it.
- **One plain command per call.** When git or `gh` is involved, or the command is long, run it on its own:
  no `&&`, `;`, redirects, or pipes, and no trailing `; echo exit=$?`.
- **Bodies from files.** Pass a pull request or issue body with `gh pr create --body-file <file>` (or
  `gh issue create --body-file`) whenever it contains backticks or `$`. This repository already requires
  `--body-file`; see "Issues and pull requests" in `CLAUDE.md`.
- **Helper scripts on disk.** Write a helper script to a file and run it by its literal path.
- **Dedicated tools.** Use the `Glob`, `Grep`, and `Read` tools instead of `ls`, `find`, `grep`, or `sed` to
  search or read files; they are not shell commands and are not refused.
