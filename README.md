# Coding Agent Skills

Portable agent skills for Claude Code, Codex, and GitHub Copilot CLI, with a guarded deployer that renders machine-specific configuration into immutable templates, and, for Claude Code alone, a plugin built from the same skills. Skill instructions are authoritative in Claude format; Codex and Copilot read them through generated adapters that map tools and models with the shared `runtime-compatibility.md`.

## Included skills

| Skill | What it does |
|---|---|
| [`audit-ai-config`](docs/skills.md#audit-ai-config) | Audits a repository's AI-agent configuration, read-only and deterministically. |
| [`audit-skill`](docs/skills.md#audit-skill) | Audits an agent skill's contract, grants, and cost: its status lines, allowed-tools, deterministic prose, tokens, tool calls, delegation, and model. |
| [`curate-agent-memory`](docs/skills.md#curate-agent-memory) | Audits a project's Claude Code auto-memory and, with approval, moves durable rules to where they belong. |
| [`github-activity-report`](docs/skills.md#github-activity-report) | Reports a user's, several users', or a team's pull requests, commits, and reviews in one GitHub organization, month by month, optionally kept in a history file. |
| [`repo-cleanup`](docs/skills.md#repo-cleanup) | Performs guarded Git repository housekeeping. |
| [`update-coding-agent-skills`](docs/skills.md#update-coding-agent-skills) | Updates the clone the skills were deployed from and redeploys its latest release, or `main` when you opt in. |
| [`dotnet`](docs/dotnet.md) | An opt-in bundle installed together: [`dotnet-format`](docs/skills.md#dotnet-format), which runs formatting and analyzer checks against changed C# files, and [`dotnet-dependencies`](docs/skills.md#dotnet-dependencies), which answers why a package or assembly is in a solution, where it is used, and which versions conflict. |
| [`code-review-operations`](docs/code-review-operations.md) | A bundle installed together: [`review-prs`](docs/skills.md#review-prs), [`update-pr-dashboard`](docs/skills.md#update-pr-dashboard), [`review-insights`](docs/skills.md#review-insights), [`flag-review-finding`](docs/skills.md#flag-review-finding), and [`review-document`](docs/skills.md#review-document). |

[Skills](docs/skills.md) explains how to start each skill, its arguments with examples, and what it needs installed. Most skills run fully on Claude Code, Codex CLI, and GitHub Copilot CLI; [Runtime support](docs/skills.md#runtime-support) lists the exceptions and what each one loses: the code reviews on Codex and Copilot; on Codex, `dotnet-format`, `github-activity-report`, `repo-cleanup`, and `update-coding-agent-skills`, whose calls to GitHub or the source's remote need the network access Codex's default sandbox turns off; and user-only skills in a headless Copilot session.

## Supported platforms and runtimes

| Platform | Where it stands |
|---|---|
| Windows | Supported, tested natively on x86_64 with a 64-bit Python ([Tested platforms](docs/installation.md#tested-platforms)). |
| Linux, WSL included | Supported, tested natively on x86_64 with a 64-bit Python ([Tested platforms](docs/installation.md#tested-platforms)): the whole validation suite runs there as part of the required `Validation` check, the `deployable` workflow below deploys onto a fresh Ubuntu runner and checks discovery, and the maintainer's WSL2 Ubuntu ran the skills through the runtime canary in each runtime below. |
| macOS | Supported, tested natively on arm64 with a 64-bit Python ([Tested platforms](docs/installation.md#tested-platforms)): the whole validation suite runs there as part of the required `Validation` check, the `deployable` workflow below deploys onto a fresh macOS runner and checks discovery, and the maintainer's Apple-silicon Mac ran the skills through the runtime canary in each runtime below. |

Install the runtimes you use. None of them is needed to deploy, so you can use the skills from Codex or Copilot without installing Claude Code; [Runtime support](docs/skills.md#runtime-support) says which skills run there in part.

| Runtime | Maintainer's machines | Fresh Windows runner | Start a skill with |
|---|---|---|---|
| Claude Code | 2.1.332 | 2.1.332 | `/<skill>` |
| Codex CLI | 0.169.0 | 0.179.0 | `$<skill>` |
| GitHub Copilot CLI | 1.0.129 | 1.0.129 | `/<skill>` |

The maintainer's machines, on Windows, macOS, and Linux, ran the [runtime canary](tools/runtime_canary.py) and real skill and review runs; the column gives the versions of the latest canary run, on the Apple-silicon Mac. The fresh runner is the [`deployable` workflow](.github/workflows/deployable.yml), which runs weekly and on dispatch; its last dispatched release run passed on 2026-12-21: on a clean GitHub-hosted Windows runner it installs the prerequisites and each CLI, deploys, checks that Codex and Copilot find every skill, uninstalls, and deploys again. Claude Code reads the deployed files directly and cannot list its skills without a session, so for it the runner checks the installed version and that every deployed skill and agent is in place. It starts no model, so it does not show a skill running; that stays a manual check through the canary. The workflow runs the same versions the same way on fresh Ubuntu and macOS runners, where the same dispatched release run passed. See [Releasing](docs/releasing.md#before-tagging).

## Quick start

You need Python 3.14.0 or newer, Git for Windows (on Linux and macOS, Git and Bash), ShellCheck, and PowerShell (PowerShell 7 on Linux and macOS); several skills also use the GitHub CLI. [Installation](docs/installation.md) gives the install commands and explains each step below.

```bash
git clone https://github.com/EJRyan89/coding-agent-skills.git
```

Then, from the `coding-agent-skills` folder the clone created:

```bash
python deploy.py check
python deploy.py configure
python deploy.py --all --dry-run
python deploy.py --all
```

On Linux and macOS, run them as `python3`. `check` reports missing tools, `configure` asks for the directory holding your local repositories and whether updates follow releases, the default, or `main`, and `--all` deploys every skill except opt-in ones such as the `dotnet` bundle, which you add with `--include dotnet`.

If you use Codex CLI, make its two [Windows settings](docs/installation.md#codex-cli-settings) before starting a skill. If you use Codex or Copilot CLI, `python deploy.py verify` checks that each finds the deployed skills.

### In Claude Code, as a plugin

If your organization lets you install Claude Code plugins, you can install the skills as one instead, with no clone:

```text
/plugin marketplace add EJRyan89/coding-agent-skills
/plugin install coding-agent-skills@ejryan89
```

A skill then starts as `/coding-agent-skills:<skill>`, and `coding-agent-skills-dotnet@ejryan89` adds the `dotnet` bundle. The plugin serves Claude Code alone, follows releases, and carries every skill but `update-coding-agent-skills`; it asks at install for the folder holding your repositories, which `repo-cleanup` sweeps. It gives none of the deployer's rollback, ownership manifest, or backups, and the code-review reviewer's guard runs as a hook on every Read, Grep, Glob, Write, Edit, and Bash call, and every command the Monitor tool starts ([Match Monitor commands](https://code.claude.com/docs/en/hooks#match-monitor-commands)), of every session while the plugin is enabled. [Choosing a route](docs/installation.md#choosing-a-route) compares the two routes, and [The Claude Code plugin](docs/installation.md#the-claude-code-plugin) covers updating and what the plugin needs.

## Updating and uninstalling

Start `update-coding-agent-skills` from any runtime: it deploys the latest release, since fixes land on `main` and reach you at the next tag, and it follows `main` itself only when you opt in with `UPDATE_CHANNEL=main` in `configure`. To follow `main` by hand, use `git pull --ff-only origin main` and the same dry run and deployment as above. To uninstall, run `python deploy.py --uninstall`; locally modified copies are kept. [Installation](docs/installation.md#updating) covers both.

## Safety model

The deployer:

- renders copies in memory and never modifies template sources; a dry run writes nothing;
- parses configuration without executing it and substitutes into each skill only the variables it declares and into each shared asset the derived variables, escaping or rejecting values according to the file type;
- validates names, paths, metadata, unresolved tokens, Bash, PowerShell, and ShellCheck findings before applying changes;
- tracks source-scoped ownership in a manifest and rejects cross-source collisions;
- journals mutations, so the next run recovers or rolls back an interrupted deployment;
- preserves modified destinations unless replacement is explicitly authorized.

When it stops because it needs you to decide, its message names a section of [Recovery](docs/recovery.md).

A plugin install has none of this; Claude Code installs and replaces the plugin's copy itself, as [The Claude Code plugin](docs/installation.md#the-claude-code-plugin) explains.

## Documentation

Using the skills:

| Page | What it covers |
|---|---|
| [Skills](docs/skills.md) | Starting each skill, its arguments, and what it needs |
| [Installation](docs/installation.md) | Requirements, install commands, deploying, updating, and uninstalling |
| [Code-review operations](docs/code-review-operations.md) | Configuring and running the code-review bundle |
| [.NET skills](docs/dotnet.md) | The `dotnet` bundle: its skills, selecting it, the projects they see, and what they need |
| [Codex support](docs/codex-support.md) | Discovery on Windows, Linux, and macOS, and the Windows settings Codex CLI needs |
| [Copilot support](docs/copilot-support.md) | Discovery precedence, headless sessions, inline reviews, and the bounded review host |
| [Recovery](docs/recovery.md) | Interrupted deployments, backups, locks, and ownership conflicts |

Working on this repository:

| Page | What it covers |
|---|---|
| [Contributing](.github/CONTRIBUTING.md) | From a clone or fork to a merged pull request: tools, worktrees, validation, and the gates the maintainer runs |
| [Setting up a machine](docs/setting-up-a-machine.md) | A new Windows machine's tools in the order that avoids rework, and the conditions a fresh install meets |
| [Design](docs/design.md) | Why the repository is built as it is: the trust model, the invariants, and the decisions with their reasons |
| [Implementing changes](docs/implementing-changes.md) | The implementation profile: size gate, contract files, validation, and which document owns what |
| [Adding a skill](docs/adding-a-skill.md) | The skill template and metadata contract |
| [Adding a runtime](docs/adding-a-runtime.md) | Supporting another agent runtime: what to find out first, each change in order, and the evidence it needs |
| [Code-review operations contract](docs/code-review-operations-contract.md) | Behavior the code-review bundle must keep |
| [Parallel sessions](docs/parallel-sessions.md) | Worktrees for concurrent agent sessions |
| [Dependency updates](docs/dependency-updates.md) | Every pinned or floor-checked dependency, and the steps after a Dependabot pull request |
| [Releasing](docs/releasing.md) | How a release is cut |
| [Skill evaluations](docs/skill-evaluations.md) | The latest `evaluate-skill` result for each skill and reviewer model |
| [Upgrade notes](docs/upgrade-notes.md) | What each release asks of a user who updates, and the entry a pull request body gives for a change |
| [Context probe](docs/context-probe.md) | Profiling a private repository as statistics only, and turning profiles into generic issues |

Report suspected vulnerabilities according to the [Security policy](.github/SECURITY.md): before `1.0.0` as a public issue, and from `1.0.0` privately.

## Supporting the project

The skills and the deployer are free and open source, and will stay that way. If they've saved you time, you can [buy me a coffee on Ko-fi](https://ko-fi.com/ejryan89).

## License

This project is available under the [MIT License](LICENSE).
