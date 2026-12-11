# Contributing

Thank you for helping improve Coding Agent Skills. Keep changes focused, preserve the safety model, and include regression coverage for behavioral changes.

This page is the whole path from a clone to a merged pull request: getting the source, the tools, the worktree each task works in, the repository skills that carry the procedure, validation, upgrade notes, the pull request, and the gates the maintainer runs.

## Getting the source

Clone this repository, so that `origin` is this repository and `origin/main` and its release tags are what validation compares with:

```bash
git clone https://github.com/EJRyan89/coding-agent-skills.git
```

Without push access, fork it on GitHub and add the fork as a second remote to push branches to. `origin` stays this repository, so every instruction below that names `origin/main` holds as written:

```bash
git remote add fork 'https://github.com/<your-user>/coding-agent-skills.git'
```

Keep a full clone, and fetch `main` and the tags before validating:

```bash
git fetch origin main --tags
```

Validation reads both: the runner compares with `origin/main` to find a documentation-only change, and the upgrade-notes check compares the contract files at the last tag reachable from `origin/main`, and at the commit where `HEAD` meets `origin/main`, with the working tree and reads the upgrade notes of the commits since that tag. A missing `origin/main` or a shallow clone fails that check with the command that fixes it. In a clone whose `origin` is a fork without this repository's tags, the check finds no release, so it compares nothing since one, while it still holds the pull request to naming each contract item it changes against the commit where `HEAD` meets `origin/main`, a comparison that needs no tag; cloning this repository and pushing to the fork keeps the release comparison too.

## Development environment

Development and deployment are supported on Windows, macOS, and Linux, and the whole validation runs on each; on Linux, [Validating on Linux](#validating-on-linux) sets it up. Contributors need:

- Python 3.12.0 or newer;
- Git for Windows, for Git Bash, or on Linux Git and the system's Bash, or on macOS Git and Homebrew's Bash (`brew install bash`) ahead of `/bin/bash` on `PATH`, a Bash at or above the floor in [Dependency updates](../docs/dependency-updates.md#validation-tools);
- ShellCheck;
- PowerShell 7 (`pwsh`);
- the PSScriptAnalyzer module;
- the pinned development dependencies, `ruff`, `mypy`, `pytest`, and `hypothesis`; and
- GitHub CLI for code-review-operation changes.

Install the development dependencies into the Python that runs validation:

```powershell
python -m pip install --require-hashes --only-binary :all: -r requirements/requirements-dev.txt
```

On macOS, Homebrew's Python refuses that install as an externally managed environment (PEP 668), as Debian's and Ubuntu's do, so install them into a virtual environment outside the checkout, as [Validating on Linux](#validating-on-linux) does, and run validation with its interpreter, `~/.venvs/coding-agent-skills/bin/python`:

```bash
python3 -m venv ~/.venvs/coding-agent-skills
~/.venvs/coding-agent-skills/bin/python -m pip install --require-hashes --only-binary :all: -r requirements/requirements-dev.txt
```

In a clone that guards its hub ([The guard](../docs/parallel-sessions.md#the-guard)), run it from a worktree with the hub's interpreter, as `<hub>/.venv/bin/python -m pip install --require-hashes --only-binary :all: -r requirements/requirements-dev.txt`, so the hub stays a clean checkout of `main`.

`requirements/requirements-dev.in` pins the only ones, `ruff`, `mypy`, `pytest`, and `hypothesis`, the library the generated suites run on, as contributor and CI tools, and `requirements/requirements-dev.txt` is its lock, every package they install pinned and hashed, which the command installs as CI does, checking every hash and building no source distribution, while the deployer and every shipped skill stay standard-library. [Python checks](#python-checks) states what validation runs with them, and [Dependency updates](../docs/dependency-updates.md#development-dependencies) records the decision and how the pins are updated.

Install PSScriptAnalyzer from PowerShell 7; `-Force` also upgrades an older version and answers the untrusted-repository prompt:

```powershell
pwsh -Command 'Install-Module PSScriptAnalyzer -Scope CurrentUser -Force'
```

That installs it under your Documents folder on Windows, and on macOS and Linux under `XDG_DATA_HOME`, or `~/.local/share` when that is unset. The root `conftest.py` runs every suite's git in a temporary home, so it names your own home in `VALIDATION_SHELL_HOME` and the PowerShell that runs the analyzer is given your data folder, which is how a suite still finds a module installed this way.

Validation runs `Invoke-ScriptAnalyzer -Severity Warning,Error` on every `.ps1` under `tools/`, `tests/`, `skills/`, and `.claude/skills/` and on every PowerShell fence in Markdown outside `tests/`, and names each finding's file, line, and rule. Fix each finding at its cause: no rule is suppressed, never with a `SuppressMessageAttribute` or a settings file that disables rules, and a PowerShell fence changed to satisfy a rule must stay the same command. Validation fails on a `SuppressMessageAttribute` in a `.ps1` file or a Markdown PowerShell fence, on a ShellCheck `disable` directive in a Bash file or a Markdown Bash fence, and on a `PSScriptAnalyzerSettings.psd1` or `.shellcheckrc` file. It also runs ShellCheck at warning severity on every Bash fence in Markdown outside `skills/`, whose fences are rendered and checked at deployment, and `tests/`, each under the fragment-lint header `deployer/render.py` adds, and names each finding's file, line, and code; write a placeholder there quoted, as in `'<file>'`, so the fence still parses. That header is the one sanctioned suppression, and a PowerShell fence has none: it is analyzed as written. No setting outside the repository changes what these checks report: ShellCheck, here and at deployment, runs with `--norc` and an empty `SHELLCHECK_OPTS`, and PSScriptAnalyzer with `-Settings @{}`, so no rc file, options variable, or settings file above a target or in the working folder is read.

[Installation](../docs/installation.md#installing-the-tools) lists install commands for the other tools, and [Setting up a machine](../docs/setting-up-a-machine.md) walks a new Windows machine through all of them in the order that avoids rework, with the conditions a fresh install meets on the way; on macOS, [On macOS](../docs/installation.md#on-macos) also says how to get a `python` command and how `check` finds a .NET global tool. `tests/run_validation.py` stops before running any test and lists every missing tool and every tool older than its floor in [Dependency updates](../docs/dependency-updates.md). `python deploy.py check` is read-only and reports, as `MISSING`, `OUTDATED`, `UNUSABLE`, `FOUND`, or `OPTIONAL`, the tools a deployment needs (Python, Git Bash, ShellCheck, and PowerShell) and the ones the skills run, such as `gh`, and reports the machine on a `Platform` line as `FOUND` or as `UNTESTED`, a warning that never changes its exit status, against [Tested platforms](../docs/installation.md#tested-platforms); it does not check `ruff`, `mypy`, or PSScriptAnalyzer, which only validation needs.

Run the validation entry point from PowerShell or Git Bash, and use Git Bash for Bash scripts. Follow `.editorconfig` and `.gitattributes`; do not commit generated build, test, Python-cache, IDE, deployment, or personal configuration artifacts.

### Validating on Linux

Validation runs on Linux as it does on Windows, and CI runs the whole of it there, dealt across its Linux legs, on every push and pull request, and the required `Validation` check needs those legs as it needs the Windows and macOS legs and the known-failure issues job, so a pull request merges only when validation passes on Linux and macOS as well as on Windows. On Linux, validation uses the system Bash and the first `pwsh` and `shellcheck` on `PATH`. On Debian or Ubuntu, with PowerShell 7 installed from [Microsoft's package repository](https://learn.microsoft.com/powershell/scripting/install/install-ubuntu) or with `sudo snap install powershell --classic`, these commands install the rest from the checkout's root, the development dependencies into a virtual environment outside the checkout, since Debian and Ubuntu manage their own Python's packages, and serve as a cloud session's start hook:

```bash
sudo apt-get update && sudo apt-get install --yes git shellcheck python3-venv
pwsh -NoProfile -Command 'Install-Module PSScriptAnalyzer -Scope CurrentUser -Force'
python3 -m venv ~/.venvs/coding-agent-skills
~/.venvs/coding-agent-skills/bin/python -m pip install --require-hashes --only-binary :all: -r requirements/requirements-dev.txt
```

Then run validation with that environment's interpreter, `~/.venvs/coding-agent-skills/bin/python -B tests/run_validation.py`. In a clone that guards its hub ([The guard](../docs/parallel-sessions.md#the-guard)), install and validate from a worktree with the interpreter this section creates, so the hub stays a clean checkout of `main`.

## Working in a worktree

Each task gets its own git worktree, so agent sessions working in parallel never share a working tree. The main checkout, the hub, stays on `main`, stays clean, and is never edited. From the hub, bring `main` up to date and create the task's worktree, with the type its pull request's title will carry as the kind, such as `feat` or `fix`:

```bash
git pull --ff-only origin main
python tools/worktrees.py new feat '<name>'
```

That creates `.claude/worktrees/feat-<name>` on the branch `feat/<name>`; edit, commit, validate, and push from there (in Claude Code, move the session in with `EnterWorktree`). [Parallel sessions](../docs/parallel-sessions.md) explains the layout, the optional hub guard, and how to retire a worktree after its pull request merges.

## The repository skills

These repository skills carry the procedure. Claude Code loads them, and the others below, from `.claude/skills/` when a session starts in this repository, and Codex and Copilot CLI find them through the shims in `.agents/skills/`:

- `implement-change` takes any change from the worktree and the plan to the pull request. It reads every repository-specific fact, such as the size gate, the contract files, the validation to run, and which document owns what, from [Implementing changes](../docs/implementing-changes.md), which is worth reading without an agent too.
- `change-skill` adds or changes a skill, shipped or repository-only. It builds on `implement-change` and applies [Adding a skill](../docs/adding-a-skill.md), the skill contract.

`runtime-canary` and `evaluate-skill` are gates; see [Gates the maintainer runs](#gates-the-maintainer-runs). `audit-repository` runs the maintainer's audits of each release, the release audit and the twin sweep before the tag and the rotation and guidance audits after it; [Releasing](../docs/releasing.md#before-tagging) says when. `shepherd-pull-requests` keeps the pull requests of parallel task sessions merging, one tick at a time, from a session in the hub; [An orchestrator and a shepherd](../docs/parallel-sessions.md#an-orchestrator-and-a-shepherd) says how. `review-repository` is this repository's own pull request reviewer, which `review-prs` runs on a machine whose code-review configuration names it; its `SKILL.md` gives that configuration. Its specialists manifest routes the deployer, the skills and their metadata, the validation policies, the trust-boundary files, and the documents to reviewers briefed on [Design](../docs/design.md). `review-repository`'s untested-changes route attributes a change in a method defined under `if`, `try`, or `with` in a class body to the class; no non-test module here defines one that way.

## Making changes

- Treat `skills/`, `deploy-meta/`, `source.json`, and the deployer files in this repository as authoritative. Do not edit installed copies under a user profile as the source of a change.
- Keep executable skill logic and its tests under `skills/<name>/scripts/`. Do not embed substantial programs in `SKILL.md`.
- Add regression coverage for every behavior change, especially parsing, path handling, rendering, ownership, recovery, and runtime-host boundaries.
- Preserve fail-closed behavior. Do not weaken validation, overwrite protection, journaling, rollback, or trust boundaries to make a test pass.
- Do not add personal paths, organization-specific references, credentials, generated deployment state, or private fixtures.
- Keep pull requests small enough to review and explain any safety or compatibility tradeoffs.

For the complete skill template and metadata contract, see [Adding a skill](../docs/adding-a-skill.md). For pinned dependency maintenance, see [Dependency updates](../docs/dependency-updates.md).

### Upgrade notes

A change to a contract, such as a skill directory name, a `required_vars` list, a tool floor, the manifest version, or a code-review record format, states what it asks of a user who updates under `## Upgrade note` in the pull request body, in the format [Upgrade notes](../docs/upgrade-notes.md) states; so does a fix or an addition a user meets. Nobody edits `docs/upgrade-notes.md` for a change: the repository squash-merges with the body as the commit message, and `tools/release_notes.py` writes each release's section from those messages before tagging. The [Versioning](../docs/releasing.md#versioning) section of Releasing lists the contracts and the levels. Validation's upgrade-notes check compares those contract files at the last tag and at the commit where `HEAD` meets `origin/main` with the working tree, and fails, naming the item and what the entry must say, while an item the pull request changes is not named in its own entry, even when an entry since the tag named it, or an item changed since the tag is named by no upgrade note since then. In a pull request it reads the body, which CI passes it, and the commits merged into `origin/main`; locally it reads the branch's commit messages, or the body from a file with `python -B tests/run_validation.py --pr-body '<file>'`. Editing the body reruns the check. Skill arguments, status lines, and deployer flags have no contract file, so add their entry without being asked. A change that touches nothing a user meets writes `None` under the heading.

## Validation

Validation is continuous integration's job. The `Validation` check runs the complete sequence on every push and on every pull request that is not documentation-only, a documentation-only pull request runs the subset the runner selects (see below), and a pull request merges only when the check passes. From the repository root, the sequence is:

```powershell
python -B tests/run_validation.py
```

Locally, before the pull request, run what the change directly touches: its suites one at a time, each new regression test with the fix reverted, ruff and mypy on the changed Python files, and the title and body checks, as [Validation](../docs/implementing-changes.md#validation) in the implementation profile lists with their commands. Before every push, run the `implement-change` repository skill's `local_checks.py --base origin/main`, which runs `python -B tests/run_validation.py --pre-push` and the type checks of the changed Python files again with `VALIDATION_MYPY_PLATFORM=win32`, and prints `READY` only when both pass. `--pre-push` runs the `--changed` selection of a narrow change, and of a wide one, a change to `deployer/`, `deploy.py`, or ejryan89-skill-core or one whose selection comes close to a full run, only the policy checks, the static checks, and the suites that read or run a changed file, the fault corpus among them for a changed Python file, on capped workers, leaving the rest to CI; it refuses, naming the base, when it cannot tell what changed. `--changed` selects the policy checks, the static checks for the kinds of file changed, and the suites that the files changed since `origin/main` reach, which for a wide change comes close to a full run; the reaches a file's name and imports miss, such as the deployer's rendering suite for a change under `skills/` and the suites that read the floors for a tool floor, and the suites that read the whole tree, are `CHANGE_REACHES` in `tests/validation/job_selection.py`. `-k <pattern>` runs only the policies and suites whose name or path matches, such as `-k upgrade_notes`, and refuses a pattern that matches nothing, even beside one that matches. Run the sequence in full locally only when the change's reach warrants it, such as a change to a validation policy or the runner. When a leg fails on the pull request, reproduce that leg locally with its `--shard` option, as below.

Fetch `main` and the tags first, as in [Getting the source](#getting-the-source). In CI the `Validation` check runs one leg per entry of each platform's shard matrix in `.github/workflows/validate.yml`: a `windows-latest` runner named `Windows shard <index>/<count>, Python <version>`, an `ubuntu-latest` runner named `Linux shard <index>/<count>, Python <version>`, and a `macos-latest` runner named `macOS shard <index>/<count>, Python <version>`, each name's version the `python-version` its matrix entry gives `setup-python`: the floor in `deployer/tools.py` on every run, and on the weekly schedule a second set of legs on each platform on `3.x`, the latest stable release, whose verify step logs the release it resolved, each running its share of its platform's policy checks and suite jobs with `--shard <index>/<count>`, so each platform's legs together run every job once; the check passes only when every leg on every platform passes and the `known-failures` job, which asks GitHub whether each known failure's issue is open, does too. The suite jobs and the policy checks are dealt by the median of the seconds each took on the leg's own platform across recent `main` runs, recorded per platform in `tests/validation/job_seconds.json` and refreshed as "Validation legs" in [Before tagging](../docs/releasing.md#before-tagging) says, in the release pull request and in a pull request that changes how many legs a platform has, so the legs carry about the same work, since a job's cost on Windows, Linux, and macOS differs by up to an order of magnitude; a new suite with no entry is dealt by its test count, and a policy check with none as one typical test, until the next refresh. A leg's log and step summary name its shard and how many of the run's policy checks and suite jobs it ran; to rerun one leg's share locally, pass the same option with that leg's index and the matrix's count. The workflow passes `--full` on a push, so a push runs every suite. On a pull request the runner decides: when every changed file is documentation, such as `docs/`, `README.md`, or this file, it runs only the policy checks, the suites that name a changed file, and the Markdown fence checks, and otherwise it runs every suite; `--full` runs everything.

The runner reports each failing suite by path. A suite or check whose program was ended before it printed anything, with a termination status rather than an exit code of its own, is reported as that program's termination, not as a failing test, because nothing in it ran to a verdict. The report names the command and the status: on Windows the status in hexadecimal, such as `0x80000004`, and on Linux and macOS the name of the signal that ended it, such as `SIGKILL`. The runner starts such a job once more and says so in the output and the step summary with the retry's result, and a second termination fails the job; a job that printed anything, or that ran and failed, is never started again. The runner drops a passing suite's output but its notes: a suite that has a report that is not its verdict, such as a test volume its teardown could not detach, prints it as ejryan89-skill-core's `validation_notes.note_line` gives it, and the runner prints each note under the suite's name and in a `NOTED` block and lists it in the step summary, leaving the run's verdict as it was. When diagnosing a failure, run that suite as the runner does, as in `python -B -m pytest tests/deployer/test_recovery_migration.py`, or narrow the runner with `-k <pattern>`, as in `-k deployer`. Suites run in parallel, with large ones split into shards; set `VALIDATION_JOBS` to change the worker count, which is otherwise one per CPU and which CI's Linux legs set above it.

Changes to deployment behavior should also be exercised against an isolated temporary home: `python deploy.py --canary-home <dir>` with a directory under the temporary directory, or a test that builds the deployer's paths on one. On Windows the deployer takes its home from the profile folder, not `HOME`, so setting `HOME` alone does not isolate a run. Never use ordinary development validation to deploy into the contributor's real agent directories.

The runner starts each Python suite as `python -B -m pytest <suite> --basetemp <folder>`, with a base folder of its own for its temporary folders, from the repository root, with `PYTEST_ADDOPTS` and `PYTEST_PLUGINS` empty and `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` (`PYTEST_ENVIRONMENT` in `tests/validation/suite_discovery.py`), so no pytest option or plugin of your own reaches the suite, and pytest reads `[tool.pytest.ini_options]` in `pyproject.toml`, whose strict mode, `strict = true`, turns on `strict_config`, `strict_markers`, `strict_parametrization_ids`, and `strict_xfail`, which make an unknown option, an unregistered marker, a duplicate parametrization id, and an expected failure that passes errors, and every strictness option a later pytest adds, and loads the root `conftest.py`, which isolates every test's git and deals a large suite's shards. Validation refuses any other pytest configuration file at the root, and any in a suite's folder or a folder between it and the root, whatever it contains, since pytest may read that one instead: a `pytest.toml`, `.pytest.toml`, `pytest.ini`, or `.pytest.ini` even when it is empty, a `pyproject.toml`, `tox.ini`, or `setup.cfg` when it holds a pytest table, and a `pyproject.toml` without one whenever the root's lost its table. Run one suite the same way while you work on it, or one test with `python -B -m pytest '<suite>::<Class>::<test>'`, with those variables set as the runner sets them, since a command started without them reads your own options and plugins; [Adding a skill](../docs/adding-a-skill.md#validation) states what a suite holds.

### The runner

`tests/run_validation.py` is the single entry point, locally and in CI. The policies it runs live in `tests/validation/`, one module per policy family, beside `job_pool.py` (the pool of workers), `job_selection.py` (what a run selects), and `validation_support.py` (what they share). A policy module holds its policy functions and the checks that apply them to this repository, which the runner loads as the policy checks and runs in its own process. Beside each is its fixture suite, `tests/validation/test_<module>.py`, which shows a violating input failing and a conforming one passing and runs in the pool like any other suite; a new policy goes in its family's module with a fixture test in that suite. A policy that reads Python reads it through `ast` and resolves each name through the module's imports.

The runner starts one pool of workers on the static shell checks, the PowerShell analyzer, the Python format, lint, and type checks, and every regression suite under `tests/` (outside `tests/fixtures/`) and each skill's `scripts/`, a repository skill's under `.claude/skills/` included, and runs the repository layout policies in its own process while the pool works, printing their report as one block when they finish. With `-v`, which every CI leg passes, the pool prints `ok <seconds>s <job>` or `FAIL <seconds>s <job>` as each job finishes, and the policy block opens with the same line for each policy check, named by its unittest ID, such as `job_selection.JobSelectionPolicies.test_measured_job_seconds_name_jobs_that_run`: the lines `tools/record_job_seconds.py` reads. A check that was skipped, or one unittest never timed because its class could not be set up, gets no line, and its report stays in the block. It starts each Bash or PowerShell suite as a program. Because the pool's jobs start from the runner's working directory and print to its streams meanwhile, a policy check swaps no standard stream and changes neither `os.environ` nor the working directory: it takes a stream or an environment as a parameter, or moves into a regression suite. `pool_shared_state_problems` in `tests/validation/suite_discovery.py` holds that rule.

A job that raises anything other than a failed check is reported as a failed job with its traceback, in the output and in the CI step summary. A termination status is one Windows sets when an exception or another process ends a program, or elsewhere the signal that ended it, never the program's own exit code, and `platform_support.termination_status` reads it. The runner starts Git Bash as a plain shell, not a login one, as every other start of it in the repository does, and starts a Bash suite as Git Bash's own program, with no shell above it, because a Bash above a Git Bash that Windows ended reads the end as exit 0 or as the status's low byte. A `-k` pattern that matches neither a policy nor a suite, alone or beside one that does, is refused with exit 2 rather than a run that passes without it, and `-k` does not combine with `--changed` or `--full`.

`--shard <index>/<count>` runs one leg of a run split across CI's runners: `tests/validation/job_selection.py` deals the selected policy checks and suite jobs across the legs, heaviest first onto the lightest, the same way on every leg, so the legs together run each once. A job weighs the seconds `tests/validation/job_seconds.json` records for it on the platform the leg runs on, `platform_support.PLATFORM_NAME`, which `tools/record_job_seconds.py` rewrites for each platform in the pull requests "Validation legs" in [Before tagging](../docs/releasing.md#before-tagging) names, or, when it has no entry, a count of typical tests: a Python suite's test count, or, for an unsplit job (a static check, or a Bash or PowerShell suite, which has no test count the runner reads), the fixed `UNSPLIT_JOB_COST` in `tests/validation/job_selection.py`. A policy check weighs the seconds the table records under its unittest ID, or, when it has none, one typical test, so with nothing recorded the checks go one each to the legs in turn, by ID. Validation fails on an entry, on any platform, that names no job and is not under one of the runner's policy modules; an entry for a policy check since renamed is left for the next refresh to drop, since the deal never looks it up. The runner splits each large Python suite into shards run in separate processes, each a pytest run whose collected tests the root `conftest.py`'s `--suite-shard` deals out the same way, and a test whose cost `RECORDED_TEST_SECONDS` in `tests/validation/suite_discovery.py` records, by its name within the suite as pytest names it, such as `Class::test`, gets a shard of its own. So every suite isolates its own temporary home and fixtures, and no test depends on another test's order or state.

`git_isolation_problems` in `tests/validation/suite_discovery.py` holds the root `conftest.py`'s git isolation, which [Adding a skill](../docs/adding-a-skill.md#validation) describes: it fails when a fixture is missing or is not autouse at its scope, and on a nearer `conftest.py` or a definition or parametrize of a fixture's name, which would take its place. `pytest_configuration_problems` beside it pins the pytest configuration, which selects, deselects, and skips nothing.

### Python diagnostics

Ruff and mypy read the code; the diagnostic run watches it run. `.github/workflows/python-diagnostics.yml` runs `tools/python_diagnostics.py` weekly and on dispatch, on Linux, on the floor in `deployer/tools.py` and on the latest stable release, and never on a pull request or as a required check. It runs the filesystem, subprocess, and parsing suites `DIAGNOSTIC_SUITES` in that file names, each as the runner runs a suite, with `PYTHONDEVMODE=1` and `PYTHONWARNINGS=error` in the environment, so every Python process they start runs in development mode with warnings as errors: a file, pipe, or process left open, or a call a later Python deprecates, raises. In a suite's own process that fails the test. In a process a suite starts, a warning raised in a destructor is an unraisable exception that Python prints and the process's exit status never shows, so the run puts a recorder, `tools/unraisable_record.py`, first on `PYTHONPATH` as `sitecustomize`, and fails the suite on each one recorded. A process that meets one and cannot record it, its record folder gone out of file descriptors, or too late in shutting down to build its line, flushes its output, says so on its error output, and ends with the recorder's `UNRECORDED_STATUS`, so a suite that reads its status fails; a record file left with no line counts as a record, and a suite after which the record folder is gone fails. Before the suites it starts one Python process, which leaves a file open, to show that a child takes both settings and the recorder. Its first lines name the interpreter and the settings it ran with, and each suite then prints `PASSED`, `FAILED` with pytest's output, or `UNRAISABLE` with the process and the exception; its docstring lists every line. A process started with `-I`, `-E`, or an environment built without the run's takes neither setting nor the recorder, so the run does not see it.

Reproduce it from the repository root with the development dependencies installed. It refuses to start without both settings in its own environment. In Bash:

```bash
PYTHONDEVMODE=1 PYTHONWARNINGS=error python -B tools/python_diagnostics.py
```

In PowerShell:

```powershell
$env:PYTHONDEVMODE = '1'; $env:PYTHONWARNINGS = 'error'
python -B tools/python_diagnostics.py
Remove-Item -Path Env:PYTHONDEVMODE, Env:PYTHONWARNINGS
```

Name suites after it, as in `python -B tools/python_diagnostics.py tests/deployer/test_fsops.py`, to run those instead of its own. Fix a diagnostic where it is raised, never with a warning filter.

### Python checks

This section is the one full account of the Python format, lint, and type checks; `CLAUDE.md` keeps the rules an agent session acts on, and [Adding a skill](../docs/adding-a-skill.md#validation) adds what a skill's scripts need.

Validation checks formatting with `ruff format --check` and lints with `ruff check`, both at a line length of 120 and with the rule sets `pyproject.toml` selects, on `deployer/`, `tools/`, `tests/`, `skills/`, `.claude/skills/`, `deploy.py`, and `conftest.py`. Run `python -m ruff format` on any file the first names, and fix each finding the linter names (`python -m ruff check --fix` applies the fixes ruff marks safe). No rule or file is exempt but S101 in the regression suites, as below; a finding that must stay is suppressed on its line as `# noqa: <code> - <reason>`, and validation fails on a `noqa` without its codes and reason. It also fails on a comment that turns a check off beyond one finding on its line: `# ruff: noqa` or `# flake8: noqa` for a whole file, `# ruff: disable[...]` for the lines up to its `# ruff: enable[...]`, an isort skip, the formatter's `fmt: off`, `fmt: skip`, or `yapf: disable`, and mypy's inline `# mypy:` configuration, such as `ignore-errors`; and on a `ruff.toml`, `.ruff.toml`, or `pyproject.toml` anywhere but the repository root, which ruff would read in place of the root's rule set for every file beneath it. ruff reads every file under its roots, with `--no-respect-gitignore`, so no ignore file outside the repository keeps one from being checked, and mypy runs with `MYPYPATH` empty, so it resolves imports only through the paths `pyproject.toml` names.

A comment or docstring states its reason in plain words, never as an issue number such as `#12`, `(#12)`, `#12's`, or `issue 12`, because a deployed skill's reader has only the source; validation fails on one in the Python under those roots, and string literals, the fixture trees under `tests/fixtures/`, and the templates' `Closes #N` are outside the rule.

Function complexity (C901) and length in statements (PLR0915) are the exception: they take no `noqa`, and validation fails on one that names either. Their ceilings, `max-complexity` and `max-statements` in `pyproject.toml`, are a ratchet that only goes down. Validation fails a change that raises either ceiling, so split a function that exceeds them into helpers of one concern; a pull request that splits the function at a ceiling lowers it to the new maximum, and the literal `tests/validation/python_checks.py` pins for it in `CEILINGS`, in the same change.

These ratchets hold what the code has today and refuse more of it. A function's arguments (PLR0913) are capped by `max-args` in `pyproject.toml`, set to the most any function takes, and held by its literal in `CEILINGS` the same way: group arguments that travel together into a dataclass or an options object rather than raise it, and a pull request that brings the function at the ceiling down lowers both. Of those, the ones a function takes by position (PLR0917) are capped by `max-positional-args`, held by its literal in `CEILINGS` the same way: make the arguments past the first few keyword-only rather than raise it. A blind except (BLE001), `except Exception` or `except BaseException`, is refused; each one kept, such as an entry point's last handler or a guard that must fail closed, carries `# noqa: BLE001 - <reason>`, and validation counts those comments and fails when there are more than `BLIND_EXCEPT_CEILING` in `tests/validation/python_checks.py`. Catch the exceptions the code expects instead, and a pull request that removes a kept blind except lowers that literal with it.

The bandit security rules (`S`) are selected except S603 and S607, which flag every subprocess call made without a shell and every program started by its PATH name. The repository runs declared tools as argument lists found on PATH, which the checks under [Commands skills may run](../docs/adding-a-skill.md#commands-skills-may-run) hold instead, so those two describe the design and are left unselected rather than suppressed on every call. S101, which refuses a bare `assert` because `python -O` strips it, is off for the regression suites only: every Python file under `tests/` and each `scripts/test_*.py` under `skills/` and `.claude/skills/`, through `per-file-ignores` in `pyproject.toml`. Validation starts every suite as `python -B -m pytest`, never with `-O`, and pytest rewrites a failed `assert` to show both sides, so a test checks with a plain `assert`. Shipped code never asserts: S101 stays on for the deployer, `tools/`, and every module a skill deploys, and validation pins those paths and that one rule, and runs ruff on a fixture tree to show a module outside them still refused.

The pytest-style rules (`PT`) are selected except PT009 and PT027, which flag a unittest assertion method and unittest's `assertRaises`. A suite stays a set of unittest test cases where rewriting it buys nothing, and a test case checks with its own assertion methods, so those two would flag every check such a class makes; they are left unselected rather than suppressed on every line. A test function, and a helper it calls, checks with a plain `assert` and `pytest.raises`, which the other `PT` rules hold to their best form: a parametrize table of the documented shape, `pytest.raises` around one statement, a mock given a `return_value` rather than a lambda, and an assertion of one condition, so a failure names the part that failed. A module-level `unittest.TestCase` kept only to call its methods is refused, as [Adding a skill](../docs/adding-a-skill.md#validation) says.

The return (`RET`), idiom (`PIE`), comprehension (`C4`), performance (`PERF`), and builtins (`A`) rules are selected whole. A function returns a value without first naming it, a list built by a loop that only appends is a comprehension or an `extend`, a dictionary whose every key takes one value is `dict.fromkeys`, and no variable, argument, class, or module takes a builtin's name; `python -m ruff check --fix` rewrites the findings ruff marks safe, and a rewrite keeps the order and the output the loop had.

Validation type-checks with `mypy` and the `[tool.mypy]` configuration in `pyproject.toml`, once on `deployer/`, `tools/`, `deploy.py`, `tests/`, and `conftest.py` together and once on each shipped or repository skill's `scripts/` directory from inside it, and names each error.

Each type check keeps mypy's cache in a folder of its own, so no two mypy processes of a run share one. Locally that folder is a temporary one removed when the check ends, so a run writes nothing into the tree. `VALIDATION_MYPY_CACHE`, an absolute path, names a folder to keep them under instead, one per check by a digest of where it runs and what it checks. CI's legs set it to a folder `actions/cache` restores, keyed on the leg, the runner's platform, the Python, and `requirements/requirements-dev.txt`, so the standard library's stubs are not parsed again at every run; `mypy_cache_problems` in `tests/validation/workflows.py` holds that step.

`VALIDATION_MYPY_PLATFORM`, set to a platform the deployer supports as `sys.platform` spells it (`win32`, `linux`, or `darwin`), has every type check give mypy `--platform` with it, so a check on macOS or Linux reads the code as Windows' legs do, and keeps its cache apart from the native check's; any other value fails the check by the variable's name. An empty value reads as unset, as `mypy_platform` in `tests/validation/python_checks.py` reads it, so the check is the native one. CI never sets it, since each platform's legs check their own. The `implement-change` repository skill's `local_checks.py` sets it to `win32` for the type checks of the changed files, and empty for its native pre-push run, so a value the shell sets changes neither that run nor its printed `RUN` command rerun.

Every type-check root is also checked in strict mode. The roots `mypy-strict` lists under `[tool.validation]` in `pyproject.toml` are each shipped and repository skill's `scripts/` directory, `deployer/`, `deploy.py`, `tools/`, `tests/`, and `conftest.py`. A skill's `scripts/` run is given `--strict`. The run of the roots checked together stays at default strictness, and each of those roots also gets a run of its own from the repository root, given `--strict`. Validation fails when a root is missing from the list, so a pull request that adds a skill's `scripts/` or another root lists it, and its code meets strict mode from the start. It also fails when an area that `STRICT_TYPE_CHECK_AREAS` in `tests/validation/python_checks.py` pins leaves the list, or when the list names a path that is no type-check root. Fix what strict mode reports by typing the code, never by loosening the configuration.

Every type check also enables the optional error codes `enable_error_code` lists under `[tool.mypy]` in `pyproject.toml`, beyond `--strict`: `deprecated`, `exhaustive-match`, `explicit-override`, `ignore-without-code`, `possibly-undefined`, `redundant-expr`, `redundant-self`, `truthy-bool`, `truthy-iterable`, `unimported-reveal`, and `unused-awaitable`, and sets `disallow_any_unimported`, under which mypy reports `no-any-unimported`. A name that a path through the code leaves unbound, a condition or an operand whose value the types already fix, a `match` with no case for a value its subject can hold, a method that overrides one of a base class without `@override`, a `type: ignore` without its codes, a `reveal_type` left in the code, and a signature or base class typed `Any` because its module is not followed all fail the check. Bind the name on every path, drop the check that the types make redundant (or widen the type a value really has), end the `match` with `case _`, decorate the overriding method with `typing.override`, directly above its `def`, and remove the `reveal_type`. `warn_unreachable`, `mutable-override`, and `disallow_any_explicit` (`explicit-any`) are not enabled, for the reasons "Considered and declined" in [Design](../docs/design.md#considered-and-declined) gives.

The configuration sets no platform, so mypy checks each module as the host running it sees it. A helper that only one platform runs starts with a `sys.platform` check that raises elsewhere, which mypy reads, so the rest of it is checked only on its platform. Code the suites also run on the other platform, with the missing call stubbed, carries a `type: ignore` naming its platform, with `unused-ignore` among its codes so that a strict check on the platform that has the call does not report the ignore as unused. Fix each error, or, where one must stay, write `# type: ignore[<code>]  # <reason>` on its line; validation fails on a `type: ignore` without its codes and reason. Regression suites are type-checked too, so a fixture that is malformed on purpose is typed as the loose shape it is, never silenced. `mypy_path` lists each `skills/<name>/scripts` directory a module or suite puts on `sys.path`, and each test directory whose suites import a module beside them by its bare name; validation fails until the list matches.

### Organizing modules

A Python module is organized around one cohesive responsibility, the module-per-concern layout `CLAUDE.md` describes for ejryan89-skill-core, and not around one class. A module is a namespace for related definitions, and neither Python nor PEP 8 asks for a file per class, so the one-class-per-file convention of languages such as C# does not apply here.

Definitions that serve the same responsibility live together: the classes, dataclasses, and `TypedDict` schemas that describe one shape of data, the exceptions its functions raise, the constants they read, and the helper functions only they call. `deployer/context.py` holds `Options`, `Selection`, and `Context`, the dataclasses that together describe one deployment run, and `skills/ejryan89-skill-core/scripts/atomic_file.py` keeps `UnfinishedCopyError` beside the functions that raise it. Adding a small typed record or exception to the module that uses it needs no file of its own.

The deployer's run is split the same way. `deployer/pipeline.py` orchestrates it, holding the lock, recovery, the journal, and the manifest commit, over `deployer/selection.py`, which holds the menu, `--all`, and the checks a selection must pass; `deployer/plan.py`, the per-item plan the dry run prints and the deployment carries out, and the ownership checks before rendering; `deployer/report.py`, the report lines and their labels, which `check` and `verify` share; and `deployer/migrate.py`, `--migrate-from`. `deployer/context.py` holds the run's options, selection, and manifest state.

Extract a module, from a group of functions as much as from classes, when the split earns its place:

- the part is a responsibility useful on its own, which other callers would import without the rest;
- the part has dependencies or callers distinct from the rest of the module, so keeping it apart narrows what each side imports;
- the split makes the code easier to find and keeps imports flowing one way, with no circular import between the new module and the old.

No rule limits the classes a module holds or the lines it runs to; split for one of those reasons, never to meet a count.

Names follow PEP 8: a module's name is snake_case, such as `atomic_file`, a class's is PascalCase, such as `UnfinishedCopyError`, and nothing requires a file's name to match a class it holds. A function that needs no state of its own is a module-level function, not a method of a class made only to hold it.

## How `main` is protected

`main` changes only through a pull request, and its branch protection is what keeps it green:

- the `Validation` check is required, and it is strict: a branch must be up to date with `main` before it can merge, so a pull request that is behind is refused until `origin/main` is merged into it;
- linear history is required, and the repository allows squash merges only, with merge commits and rebase merges turned off, so each pull request lands as one commit;
- the squash commit takes the pull request's title as its title and its body as its message, so each change's upgrade note reaches `main`'s history, which the release notes are written from;
- unresolved review conversations block the merge until each one is resolved;
- no approval is required, so a passing, current, resolved pull request can merge;
- force pushes to `main` and deleting it are refused; and
- the rules are enforced for administrators too, so nobody bypasses them.

The repository's security settings back this up: secret scanning, push protection, private vulnerability reporting, and Dependabot security updates are enabled, and the default workflow token is read-only.

The workflows themselves are held by `tests/validation/workflows.py`. Every file under `.github/workflows/` is one `WORKFLOW_GUARDS` there names, with the triggers, actions, and crons it expects, and validation fails on any other file, so a new workflow is added to `WORKFLOW_GUARDS` in the pull request that adds the file. Each one it names is held to those triggers and crons, `contents: read` at the top, no job permission beyond reading, no secret and no `GITHUB_TOKEN` but at the steps `TOKEN_STEPS` names, and every action pinned to a full commit SHA with its version in a comment. An expression may read the `github` context only as `github.event_name`, `github.ref`, or `github.workflow`, which hold no text a pull request's author writes: the whole context, the event payload, `github.token`, and any field reached through `toJSON`, `fromJSON`, `format`, or brackets fail, and so does an expression the policy cannot read. A step reads the event payload from the file `GITHUB_EVENT_PATH` names, as `validate.yml` reads a pull request's body and title.

Branch protection and these settings are live repository settings, not tracked files, so they can drift without a diff. `python tools/branch_protection.py` reads them, the merge settings, and the two issue settings [Questions](#questions) names through `gh api` and prints `PROTECTED`, or `DRIFTED` and each invariant that no longer holds, then each security setting as it found it; reading branch protection and the security settings needs admin rights on the repository. The [release procedure](../docs/releasing.md#before-tagging) runs it before every tag.

## Issues and pull requests

Open issues from the templates in `.github/ISSUE_TEMPLATE/`, one per kind of issue, whose first comment says when the `requested` label applies, which marks an issue the maintainer asked for rather than one an agent found ([Decisions](../docs/design.md#decisions)), and pull requests from `.github/pull_request_template.md`, whose Validation checklist is the list below. From the command line, write the body to a file based on the template and pass it with `gh issue create --body-file` or `gh pr create --body-file`; `--body` skips the template, and a file avoids shell quoting of backticks and `$`. A bug's `## Introduced` section names the commit and pull request that wrote the defect, the first release that held it, and whether that pull request was a fix, as its comment asks: the milestone records when a defect was found, and this section records when it was made, so a release's bugs tell a regression a change made from a latent defect found later. `--body-file` applies none of a template's labels, so pass the template's kind label with `--label`, and for a bug the origin label its `## Introduced` comment names, `regression`, `latent`, or `hardening`; a release's notes count its fixed issues by those labels. Report a suspected vulnerability as the [Security policy](SECURITY.md) describes, never in an issue.

The [project board](https://github.com/users/EJRyan89/projects/1) is the view of the issues by release: every issue on a milestone is an item on it, and milestones remain the record of scope. GitHub sorts milestones by title as text, which sorts a two-digit minor version among the one-digit ones, so the board groups its items by a single-select `Release` field instead, whose options are the milestones' names in version order. `python tools/project_release_sync.py` copies each item's milestone into that field, and the maintainer runs it after filing issues or moving them between milestones; it prints `SYNCED`, or `DRIFTED` and each milestone the field has no option for yet. A pull request's `Closes #<number>` line is what moves its issue across the board, from Todo to In Progress when the pull request opens and to Done when it merges, so the line in step 4 below is required, not a courtesy, for every issue the change resolves: an issue a change resolved without its own line stays open.

A pull request's title becomes its squash commit's title, so `main`'s history reads by the titles. The title opens with a type, an optional scope in parentheses, a colon, and a space, as in `fix(deployer): ...`. The types are `feat`, `fix`, `docs`, `test`, `refactor`, `chore`, `ci`, and `build`, and [Pull requests](../docs/implementing-changes.md#pull-requests) in the implementation profile says what each covers. The type agrees with the worktree's branch kind when the kind is one of them, and a title carries no `!`: the Level under `## Upgrade note` is the one statement of a release level. Validation's title check reads the title from the pull request in CI, and locally from a file with `python -B tests/run_validation.py --pr-title '<file>'`; editing the title reruns it.

To open a pull request from the task's worktree:

1. Commit the change, and run the local checks [Validation](#validation) names until they pass.
2. Bring the branch current with `main`: run `git fetch origin main --tags` and `git rebase origin/main`. The branch is unpublished, so the rebase rewrites nothing anyone has. CI validates the result, so it needs no local rerun.
3. Push the branch, to `origin` or, without push access, to `fork` without `-u`, as in `git push fork '<kind>/<name>'`, and name the remote and branch when you pull or push it again: a branch that follows a remote other than `origin` is one `runtime-canary` and `evaluate-skill` refuse ([Gates the maintainer runs](#gates-the-maintainer-runs)). With two remotes, run `gh repo set-default EJRyan89/coding-agent-skills` once, so `gh` opens pull requests here.
4. Write the body from `.github/pull_request_template.md` to a file, keeping its headings, name each issue the change resolves in its own `Closes #<number>` line, and open it with `gh pr create --title '<title>' --body-file '<file>'`, the title typed as above.
5. While it is open, merge `origin/main` into the branch to bring it current, never rebase or force-push it. `gh pr update-branch` is one way to make that merge; it moves the remote branch, so pull it into the worktree before the next push. The merge needs no local rerun: CI runs on it. If a push is rejected, fetch and inspect the remote branch first: the maintainer may have updated it.

The maintainer merges; the repository squash-merges only, so the pull request lands as one commit.

The template's sections ask for the problem and the chosen behavior, for a `fix` the forms it considered under `## Forms considered`, which validation refuses missing, empty, or left as the template's placeholder ([Pull requests](../docs/implementing-changes.md#pull-requests)), and the user-visible, compatibility, or security implications. Before requesting review, check each item of its Validation checklist:

- the local checks [Validation](#validation) names for the touched files pass, with no skipped prerequisites, and the `Validation` check runs every suite, or the subset the runner selects when the change is documentation-only;
- regression coverage is added or updated for every behavior change;
- for a `fix`, a `Siblings:` line in the body names the search for the same construct elsewhere, the **Search for** of the pattern in [`docs/lessons.md`](../docs/lessons.md) it violated or the one it adds, and each hit's outcome, as [Pull requests](../docs/implementing-changes.md#pull-requests) in the implementation profile says;
- for a change to skill paths, `allowed-tools`, runtime adapters, or agents, the `runtime-canary` lines are in the body, with each runtime's version and any `SKIPPED` or `NOTHING_CHECKED` reason;
- for a change to a skill's prompt, description, model guidance, or reviewer instructions, the `evaluate-skill` run is cited with its table, and `docs/skill-evaluations.md` holds its result;
- for a skill change, `audit-skill` audited each changed skill from the source tree with no MUST FIX left, and any SUGGESTION left is named with why;
- for a contract change, the body's `## Upgrade note` has an entry naming each changed contract item;
- each surviving mutant the `Mutation gate` job's summary names on a changed line, where the mutation alters behavior a caller relies on, is killed by a new test or named with why it is equivalent;
- documentation is updated in the same change; and
- the diff is reviewed for personal paths, organization names, credentials, and generated artifacts.

Under the checklist, name anything that could not be run, and why.

## Questions

Ask a question in an issue from the question template, which applies the `question` label. Discussions stay off, so the issue tracker is the one place to ask, and blank issues stay off (`blank_issues_enabled: false` in `.github/ISSUE_TEMPLATE/config.yml`), so every issue starts from a template. `python tools/branch_protection.py`, described in [How `main` is protected](#how-main-is-protected), reports `DRIFTED` when either is on.

An absent issue template configuration on `main` leaves blank issues enabled, so the check reports `DRIFTED` with exit 1. A whitespace-separated YAML comment after `blank_issues_enabled: false` does not change that setting. Authentication, permission, network, and other read failures still report `ERROR` with exit 2; unsupported or unreadable configuration content still counts as blank issues enabled.

## Gates the maintainer runs

Some gates need more than a clone and the validation tools. Run them when you can and put their output in the pull request; when you cannot, say so under the checklist, and the maintainer runs them before merging. `runtime-canary` and `evaluate-skill` refuse, before anything runs, a checkout whose branch follows a remote other than `origin`, since `gh pr checkout` gives another author's pull request from a fork that same upstream; for a branch of your own pushed with `git push -u fork`, run `git branch --unset-upstream` first, since a later push without `-u` leaves the upstream set:

- `runtime-canary`, for a change to skill paths, `allowed-tools`, runtime adapters, or agents. It needs Claude Code, Codex, and Copilot CLI installed and signed in, and each run calls a model.
- `evaluate-skill`, for a change to a skill's prompt, description, model guidance, or reviewer instructions when the skill has scenarios under `tests/fixtures/skill-evals/`. It runs headless Claude Code sessions, so it needs Claude Code signed in, and each run calls models.
- `audit-skill`, for a skill change. It is a shipped skill, so it runs from a deployment of this suite into your own profile ([Installation](../docs/installation.md)); run from the worktree, it audits the source tree, not the deployed copy. Without a deployment, leave it to the maintainer.
- The `deployable` workflow, which deploys onto a fresh GitHub-hosted runner. It is dispatched by hand before each release ([Releasing](../docs/releasing.md#before-tagging)), not for each pull request.

By contributing, you agree that your contribution is licensed under the repository's [MIT License](../LICENSE).
