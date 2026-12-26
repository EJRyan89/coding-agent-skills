---
name: implement-change
description: >-
  Procedure for making a change in a repository that publishes an implementation profile
  (docs/implementing-changes.md), from the worktree and the plan to the pull request. Use it when asked to implement
  an issue or make a change in such a repository.
allowed-tools: ["Bash(python -B .claude/skills/implement-change/scripts/pull_request.py *)", "PowerShell(python -B .claude/skills/implement-change/scripts/pull_request.py *)", "Bash(python -B .claude/skills/implement-change/scripts/lessons_patterns.py *)", "PowerShell(python -B .claude/skills/implement-change/scripts/lessons_patterns.py *)", "Bash(python -B .claude/skills/implement-change/scripts/platform_siblings.py *)", "PowerShell(python -B .claude/skills/implement-change/scripts/platform_siblings.py *)", "Bash(python -B .claude/skills/implement-change/scripts/fix_brief.py *)", "PowerShell(python -B .claude/skills/implement-change/scripts/fix_brief.py *)", "Bash(python -B .claude/skills/implement-change/scripts/local_checks.py *)", "PowerShell(python -B .claude/skills/implement-change/scripts/local_checks.py *)", "Bash(git merge-base --is-ancestor *)", "PowerShell(git merge-base --is-ancestor *)", "Bash(git tag --contains *)", "PowerShell(git tag --contains *)", "Bash(git show --stat *)", "PowerShell(git show --stat *)", "Bash(git log --oneline *)", "PowerShell(git log --oneline *)"]
---

Read and follow `../../../.claude/skills/implement-change/SKILL.md`, a path relative to this file, as the authoritative workflow.
Run its commands from the repository root, the folder that holds `.agents` and `.claude`, and resolve every relative path it names from there.
On Codex, a command that reaches the network, or writes in `.agents`, in `.git`, or outside the checkout and the temporary folder, needs an approval to run outside the sandbox: see "Network access" and "Writing outside the workspace" in `docs/codex-support.md`.
