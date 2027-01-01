# coding-agent-skills for Claude Code

These are the skills of [coding-agent-skills](https://github.com/EJRyan89/coding-agent-skills), packaged as Claude Code plugins. The same skills install through the repository's deployer, which also serves Codex and GitHub Copilot CLI. [Choosing a route](https://github.com/EJRyan89/coding-agent-skills/blob/main/docs/installation.md#choosing-a-route) compares the two.

The marketplace offers these plugins:

- `coding-agent-skills`: code review of pull requests and documents, skill and agent-configuration audits, memory curation, GitHub reports, and repository cleanup.
- `coding-agent-skills-dotnet`: C# formatting and dependency questions, which the deployer installs only when asked.

## Installing

In Claude Code:

```text
/plugin marketplace add EJRyan89/coding-agent-skills
/plugin install coding-agent-skills@ejryan89
```

From a shell, the same two steps are `claude plugin marketplace add EJRyan89/coding-agent-skills` and `claude plugin install coding-agent-skills@ejryan89 --config "repos_root=<folder>"`. Install `coding-agent-skills-dotnet@ejryan89` the same way.

`coding-agent-skills` asks for one option, `repos_root`: the absolute path of the folder holding your git repositories, which `repo-cleanup` sweeps. `/plugin install` asks for it, `claude plugin configure coding-agent-skills@ejryan89 --json` shows its value under `inputs`, and `/plugin configure coding-agent-skills@ejryan89`, in Claude Code, changes it. The value is used as typed: unlike the deployer, the plugin checks it against no character allowlist, and `repo-cleanup` refuses only a path that is empty or relative, that leads to nothing or to something other than a folder, or whose stat fails, naming which.

Start a skill with its plugin's name before it, such as `/coding-agent-skills:review-prs`. The prefix keeps these skills apart from another suite's skills of the same name. [Skills](https://github.com/EJRyan89/coding-agent-skills/blob/main/docs/skills.md) describes each skill and its arguments.

## Requirements

- **Python:** `python` must start a Python as new as [Requirements](https://github.com/EJRyan89/coding-agent-skills/blob/main/docs/installation.md#requirements) names. A plugin is one tree for every platform, so its skills run `python` by that name. On Linux that means a package such as `python-is-python3` where the distribution's own Python is that new, and otherwise a newer one, as [Installing the tools](https://github.com/EJRyan89/coding-agent-skills/blob/main/docs/installation.md#installing-the-tools) says; on macOS, where Homebrew and the python.org installer name Python `python3`, it means Homebrew's `$(brew --prefix python)/libexec/bin`, which holds `python`, on your `PATH`, or a `python` link to python.org's `python3`. In sh and Git Bash, the plugin's hook starts `python3` where it finds no `python`, so there a missing `python` stops the skills, not every tool call; under PowerShell it blocks those calls, as below.
- **The tools a skill needs**, such as `gh`: they are listed under "Needs" in [Skills](https://github.com/EJRyan89/coding-agent-skills/blob/main/docs/skills.md#summary) and installed as [Installing the tools](https://github.com/EJRyan89/coding-agent-skills/blob/main/docs/installation.md#installing-the-tools) says.

## What a plugin install does not give

- **The reviewer guard runs in every session.** The code-review skills' reviewer agent is guarded by a hook. Claude Code ignores a plugin agent's own hooks, so the plugin runs the guard on every Read, Grep, Glob, Write, Edit, and Bash call, and on every command the Monitor tool starts, of every session while it is enabled. The guard passes every call but the reviewer's. That is one Python start per call or command. The hook starts `python`, or `python3` where the shell finds no `python`, and `python` under PowerShell, which Claude Code runs a hook in on Windows without Git Bash. It never tries `python3` after a `python` that fails, so if the Python it starts is missing, broken, or older than [Requirements](https://github.com/EJRyan89/coding-agent-skills/blob/main/docs/installation.md#requirements) names, those calls are blocked until that is put right or the plugin is disabled. An organization's `allowManagedHooksOnly` setting turns the guard off unless its managed settings force-enable the plugin through `enabledPlugins`. With the guard off, the code-review skills refuse the reviewer's result: let the guard run, or review with `--inline`, which works without it ([Inline reviews](https://github.com/EJRyan89/coding-agent-skills/blob/main/docs/code-review-operations.md#inline-reviews)).
- **The deployer's guarantees:** journaled rollback and recovery, an ownership manifest that refuses to replace a skill another source owns, a permanent backup of a skill you changed, and configured values, such as the repositories root, checked against an allowlist. Claude Code replaces the plugin's copy at each update, and a change made inside that copy is lost.
- **`update-coding-agent-skills`.** It updates a deployer's clone, so it comes only through the deployer.
- **Releases only.** The plugin follows releases. To follow `main`, use the deployer.

## Updating and removing

Update with `claude plugin update coding-agent-skills@ejryan89`, or from `/plugin`. Claude Code does not update a plugin from this marketplace by itself unless you turn on its auto-update. Remove it with `claude plugin uninstall coding-agent-skills@ejryan89`.
