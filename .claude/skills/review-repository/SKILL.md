---
name: review-repository
description: >-
  This repository's own pull request reviewer: a specialists manifest that routes the deployer, the skills, the
  validation policies, the trust-boundary files, and the documents to briefed reviewers, which review-prs runs. Set
  it up on a machine, check it, or tune it from canary reviews.
argument-hint: "[PULL_NUMBER ...]"
disable-model-invocation: true
allowed-tools: ["Bash(python -B skills/ejryan89-code-review-core/scripts/review_pipeline.py validate-reviewer *)", "PowerShell(python -B skills/ejryan89-code-review-core/scripts/review_pipeline.py validate-reviewer *)"]
---

# This repository's reviewer

`review-prs` reviews a pull request of this repository with the specialists manifest `.claude/skills/review-repository/references/specialists.json`, read at the pull request's base as every repository reviewer is. This skill does not review: it sets the reviewer up, checks it, and tunes it. "Specialist reviewers" in `docs/code-review-operations.md` describes the mechanism. Each route's profile, under `references/`, names the invariant or decision in `docs/design.md` it holds and the drift an audit found there; "The repository skills" in `.github/CONTRIBUTING.md` lists each route, the files it reads, and what it holds.

## 1. Configure

The configuration stays on each machine and never in the repository. Add this entry to the code-review configuration's `repositories`, and the repository to a set, putting the hub checkout's absolute path for the placeholder:

```json
"EJRyan89/coding-agent-skills": {
  "reviewer": {"id": "review-repository", "protocol_version": 1, "scope": "repository", "trusted_ref": null,
               "manifest_path": ".claude/skills/review-repository/references/specialists.json"},
  "checkout_path": "<hub checkout>",
  "snapshot_exclude": ["tests/fixtures/*", "tests/fixtures/audit-skill/**", "tests/fixtures/captured-output/**",
                       "tests/fixtures/claude-imports/**", "tests/fixtures/reader-outputs/**",
                       "tests/fixtures/runtime-canary/**", "tests/fixtures/skill-evals/**"]
}
```

"The repository skills" in `.github/CONTRIBUTING.md` says why `snapshot_exclude` leaves out each folder it names and leaves in the option catalogues, and what the snapshot leaves out whatever the configuration says.

## 2. Check

Check the reviewer against each pull request given, or a recent merged one of each route, from a worktree on `origin/main`, never the hub:

```bash
python -B skills/ejryan89-code-review-core/scripts/review_pipeline.py validate-reviewer --repository EJRyan89/coding-agent-skills --pull '<number>'
```

Act on these lines: an `UNMATCHED <specialist> <pattern>` line for an include pattern that matches no file; for each pull request a `TITLE sibling-spellings match|no-match` line for whether the title routes the fix reviewer, a `CONDITION <name> open|closed` line for each condition a matching specialist names, a `ROUTE` line per route that starts, and an `UNCOVERED <path>` line for each changed file no specialist that does not share its files matches; and last `VALID`. A base that predates the manifest fails: set `trusted_ref` to the branch that has it, as `refs/heads/<branch>`, for that check only. "Choosing and checking a repository reviewer" in `docs/code-review-operations.md` gives every line `validate-reviewer` prints.

## 3. Tune

Tune from records, not from reading the profiles. Commit the change, set `trusted_ref` to the branch that holds it, as `refs/heads/<branch>`, and run `/review-prs --canary EJRyan89/coding-agent-skills#<number>` on merged pull requests that reach each route it changes. Compare each record's findings, by reviewer and category, with what the pull request later needed, then reset `trusted_ref` to `null`. A profile is what a reviewer reads on every turn, so keep each one short. Run `audit-skill` on this skill before the pull request, as for any repository skill.
