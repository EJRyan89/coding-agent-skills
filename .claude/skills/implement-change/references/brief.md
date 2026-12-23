## Rules every fix session meets

Each rule below is held by the document it names; read that section when a rule is unclear.

- **Where you write.** Edit only by paths inside your own worktree, never in the main checkout, and deploy only into
  a throwaway home with `--canary-home` (*Worktree* in `docs/implementing-changes.md`, "Parallel sessions" in
  `CLAUDE.md`).
- **Design first.** A change that adds a mechanism, as *Size gate* in `docs/implementing-changes.md` defines one (a
  contract change, a reader of outside input, a validation policy, or a persisted field), writes a short design that
  one review reads before any code, and records it in the pull request's body or the issue.
- **Revert, don't stack.** When the issue's `## Introduced` names a fix that `main` holds
  (`git merge-base --is-ancestor '<commit>' origin/main`) and no release tag holds (`git tag --contains '<commit>'`
  prints nothing), start the redo from the code before it with `git revert -n '<commit>'`, kept to the defect's
  files, after `git show --stat '<commit>'` and `git log --oneline '<commit>..origin/main' -- '<file>'` show what it
  changed and what came after; raise an older fix, or a revert that would undo a later commit, with the user. Write a
  `Reverts` line only for a file the silent-revert check names (*Pull requests* in `docs/implementing-changes.md`).
- **Reader outputs.** A change to a reader `tools/reader_outputs.py` records, or to a module it imports, runs
  `python tools/reader_outputs.py --write`, which prints a `MOVED` line for each record it changes, naming the first
  moved forms, reproductions first, and counting the rest; the record's diff shows every one (a `REFUSED` line is a
  record's, the refusal a reader returns on a form, and needs nothing beyond that move's reason). The body explains
  each record it moves on a ``Reader output `<module.function>`: <why>`` line (*Pull requests* in
  `docs/implementing-changes.md`).
- **Tests first.** Every fix is test-driven: show each new regression test failing on the unfixed code, then passing
  with the fix. A documentation-only change is exempt, and a fix that departs from that order says why under
  `## Validation` in its body (*Validation* in `docs/implementing-changes.md`).
- **Local checks**, from *Validation* in `docs/implementing-changes.md`. Run the full validation locally only when the
  change's reach warrants it, such as a validation policy or the runner: continuous integration is the gate.
  - each suite the change adds, changes, or reaches, one at a time:
    `python -B tests/run_validation.py -k '<suite path>'`
  - the policy checks: `python -B tests/run_validation.py -k Policies`
  - format and lint: `python -B tests/run_validation.py -k ruff`
  - the type checks: the `RUN` line that
    `python -B .claude/skills/implement-change/scripts/pull_request.py type-checks --base origin/main` prints, run as
    printed
  - the title and the body, given alone:
    `python -B tests/run_validation.py --pr-title '<title file>' --pr-body '<body file>'`
  - before every push, the first included, on the final tree, in the background, until it prints `READY`:
    `python -B .claude/skills/implement-change/scripts/local_checks.py --base origin/main`, adding
    `--title-file '<title file>' --body-file '<body file>'` once those files exist; judge each `STATEMENT` line it
    prints before the push (step 7 of the `implement-change` skill)
- **Platforms.** A test whose result depends on the platform, such as path separators, links, junctions, file modes,
  case folding, or line endings, says which platforms it holds on, since continuous integration runs Windows, Linux,
  and macOS; a POSIX symbolic link test has its Windows counterpart or a skip that reads the platform alone. A test
  that compares bytes writes its fixture with `write_bytes`.
- **Contract changes.** A new or changed refusal, `FAILED` line, argument, status line, or exit code of a shipped skill
  is a contract change: state it under `## Upgrade note` (*Contract files* and *Pull requests* in
  `docs/implementing-changes.md`). A repository skill under `.claude/skills/` is not deployed, so its entry for such a
  change says `Contract: none` (`docs/upgrade-notes.md`).
- **Stated limits.** A check's miss of a crafted form that no repository code writes becomes a stated-limit line in
  the same pull request, not an issue. Any other stated limit describes only a case where the step refuses or fails
  closed: a gap that gives a wrong result on the real inputs the step exists to judge, such as a double count, a lost
  or replaced line, a result accepted that should be refused, or a figure inflated or short, is a defect: fix it here
  or file it as a bug, never write it down as a limit, and never let a test assert the wrong value (*Pull requests* in
  `docs/implementing-changes.md`).
- **Follow-ups.** A gap this change introduces or exposes, such as a line a script newly prints that its `SKILL.md`
  does not name, a document its rename leaves stale, or a test its new branch lacks, is fixed in this pull request,
  even when that costs an `evaluate-skill` run or an audit. File only a finding outside the change's own reach as an
  issue from its template, a bug with its `## Introduced` section filled as the template's comment asks, filed with
  `--label bug` and the origin label that comment names, since `--body-file` applies none of the template's labels.
- **Prompts.** A change that writes a prompt, such as a `SKILL.md` step, a reviewer's instructions, or a brief, meets
  the `## Prompt patterns` of `docs/lessons.md`: each check it asks for names its command, and each rule its step
  must meet is stated or pointed at.
- **The pull request.** A title of the type the change fits, with an optional scope; one `Closes #<number>` line of its
  own for each issue it resolves; for a fix, a `## Forms considered` section and a `Siblings:` line, which together
  name each lessons pattern and sibling this brief lists and what became of it. Fetch and rebase onto `origin/main`
  before opening it; once it is open, merge `origin/main` into it, never rebase or force-push it, and report a failed
  check instead of rerunning it.
