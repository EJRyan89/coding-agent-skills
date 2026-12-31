# Adding a runtime

This is how to add a coding-agent runtime to the ones [Runtime support](skills.md#runtime-support) lists. Work through it in order: what to find out first, the decisions the answers force, and then the changes. [One catalogue of runtimes](design.md#one-catalogue-of-runtimes) says why the catalogue comes first.

A runtime is supported skill by skill, never as a whole, and each claim about it needs its own kind of evidence:

- **The runtime finds a skill.** Its own listing names the deployed copy, which `python deploy.py verify` reads without a model.
- **The runtime runs a skill.** The [runtime canary](../tools/runtime_canary.py) saw it start a script from the canary's copy.
- **A whole workflow finishes there.** Someone ran it to its end. Neither a listing nor a canary shows this, and neither does a refusal that works as intended.

## What to find out first

Answer these before changing code. Prefer an answer that needs no model: a listing command, an RPC or SDK call, or the runtime's own documentation. Keep the real output, since the readers you write are tested against it. Never sign in as another runtime, or name another runtime's host, to get past a refusal.

**Skills.** The deployer already writes adapters to `~/.agents/skills` for every runtime that reads them. Try those as they are, and give a runtime adapters of its own only for an incompatibility you have shown. Check:

- that each skill's description and argument hint arrive whole;
- that a skill only the user may start is never started by the model;
- that the skill's own directory, its scripts, and its reference files are found from the path the adapter states;
- which copy wins when two skills have one name, and whether the runtime says so;
- whether one skill it cannot load hides itself alone or every other skill too.

**Listing.** Find how it lists its skills without starting a model. The answer must tell a missing skill from a listing that is unavailable or turned off, and should give each skill's path, so that a second copy of the same name shows.

**Instructions.** Find which instruction files it loads by itself, from the user's folder, the repository, and the folders above it, and which it reads only when something tells it to. A file it later opened is not a file it loaded. `AGENTS.md` here is a thin wrapper that points at `CLAUDE.md`; use it, and add no copied projection of the instructions for a runtime.

**Isolation.** Show each of these separately, on Windows too. Moving the configuration folder proves only the first:

- its configuration comes from the folder it is given;
- its skills, instructions, and agents come from the throwaway home alone, with nothing from the real home or from a folder above the working directory;
- its commands can write only where its sandbox lets them.

**Commands.** Find what a command's working directory is, and whether a change of directory lasts from one command to the next. Find whether its default sandbox gives a command the network, and whether a command can write outside the workspace.

## The decisions it forces

Record each one as a row of [Decisions](design.md#decisions), with its reason and what holds it, in the pull request that acts on it. A change to the [trust model](design.md#trust-model) or to the review's [threat model](code-review-operations-contract.md#threat-model) is the maintainer's to word.

- **What it enforces.** Whether it honours `allowed-tools`, and whether it asks before it runs a command. A grant a runtime ignores is not a permission it enforces, so never describe it as one.
- **Whether the reviewer guard can hold a reviewer there.** The guard needs a subagent whose hooks run, and a tool call that is blocked when a hook fails or times out. Where either is missing, choose reviews inline under the seal, or a named refusal. Never let guarded delegation become inline work without saying so.
- **How `verify` confirms each skill.** Which listing it reads, and what it reports when the listing is unavailable.
- **What happens where it lacks a capability.** Each skill that needs one says what the user loses, or refuses before its first side effect. A workflow that would stop halfway checks everything it needs before it creates or publishes anything.

## The changes, in order

Start with the catalogue entry, then run the policy checks: they name most of what is missing. What they do not name is in [What no check catches](#what-no-check-catches).

1. **The catalogue.** In `skills/ejryan89-skill-core/scripts/runtime_support.py`, add the runtime's id, title, short name, and capabilities, and in `CONFIGURATION_HOMES` its configuration folder and the variable that moves it. If a section of its support page says how to give a skill a capability it withholds, name that section in `CAPABILITY_GUIDES`.
   - *What fails until the rest is done:* every table marked `RuntimeTable` that lacks the runtime, by name, and every metadata file that does not declare it.
   - *Evidence:* a comment beside the capabilities that cites the page or the observation each one rests on.
2. **Deployment and discovery.** Add the listing's arguments and its reader in `deployer/discovery.py`, the program and its version floor in `deployer/tools.py`, and the support page's path in `deployer/verify.py`. If the variable that moves its configuration also changes which skills it finds, add what reads it to `CONFIGURATION_READERS` in `deployer/paths.py` and say what the user loses in `deployer/report.py`, as for `COPILOT_HOME`. If it does not, say so in that module's `RUNTIME_ALLOWED`, as for `CODEX_HOME`.
   - *What fails:* the runtime-table policy, and `tests/deployer/test_check.py`, which holds the listed runtimes to the programs `verify` starts and their floors to [Runtime tool floors](dependency-updates.md#runtime-tool-floors).
   - *Evidence:* the listing's real output as a captured sample under `tests/fixtures/captured-output/`, with its version and how it was captured in `provenance.json`.
3. **Skill metadata.** Give every file in `deploy-meta/`, and in the canary fixture's `deploy-meta/`, a value for the runtime, as [Metadata](adding-a-skill.md#metadata) describes. A hidden skill is `none` everywhere. Then run `python tools/skill_reference.py --write`.
   - *What fails:* any command that reads the metadata, and the check that holds each declaration to what the skill needs.
4. **Code review.** Decide how the runtime works each kind of reviewer: as subagents, on a bounded host, or inline. That is its row of `REVIEW_DISPATCHES` in `review_runtime.py`, beside its capabilities and what its subagents can be started with. If its reviews are not supported yet, give it no row and say why in that module's `RUNTIME_ALLOWED`: code review then refuses it. Where the user should be told more than that the host is unknown, refuse it by name as Pi is refused: write the refusal in `review_config.py` beside `refuse_pi`, call it wherever `refuse_pi` is called, and add the runtime's id wherever `PI_HOST` is added to the `--host` choices, in `review_pipeline.py` and `review_insights.py`. Without the choice, the command line rejects the id before the refusal runs. If its reviews are supported, add its id to `Runtime` in `review_vocabularies.py` too, and name it where `skills/review-prs/SKILL.md` lists what `--host` takes.
   - *What fails:* the runtime-table policy for `RUNTIME_CAPABILITIES`, `REVIEW_DISPATCHES`, and `SUBAGENT_SETTINGS`, `test_review_runtime.py` where `Runtime` and the rows differ, and `tests/ai-config/test_cross_skill_contracts.py`, which holds that sentence and the capabilities.
   - Whether or not its reviews are supported, add its configuration folder to `AGENT_FOLDERS` in ejryan89-skill-core's `agent_configuration.py`, so a review leaves a pull request's own instructions there out of its snapshot. `test_agent_configuration.py` fails without it. Once it is added, the check in `tests/ai-config/test_cross_skill_contracts.py` that holds the "Agent-configuration paths" row of the review's [threat model](code-review-operations-contract.md#threat-model) to the list fails until the row names it too. The row's words are the maintainer's.
   - *Evidence:* a review of a fixture pull request, finished on that runtime, with its record. A changed review skill also owes the runs `change_skill.py gates` names.
5. **The guidance record.** Add its documentation pages and its changelog to `.claude/skills/audit-repository/references/guidance.json`, and the files that state facts about it to `RUNTIME_FACTS` in that skill's script. The weekly changelog watch reads its source from there.
   - *What fails:* the runtime-table policy for `RUNTIME_FACTS`, that skill's own suite, and `tools/runtime_changelogs.py`, which refuses to start.
6. **The tools.** In `tools/runtime_canary.py`, add how a prompt names a skill, what the runtime still loads from the real home, and the command that starts it. In `tools/runtime_command_lines.py`, add the command lines the repository starts it with, taken from the functions that build them for real runs, and what it prints once it is past its arguments, signed out. Add its variable and folder to that module's `CONFIGURATION_VARIABLES` and `CONFIGURATION_FOLDERS`, which the changelog watch reads as written.
   - *What fails:* the runtime-table policy for the tables, and `tests/tools/test_runtime_command_lines.py` for the variable. Each tool stops at a runtime it has no command for.
   - *Evidence:* a canary run whose record block goes in the pull request. It calls a model, so ask before running it.
7. **The workflows.** Install it in `deployable.yml`, with its version input and the same default in each job, and in `runtime-command-lines.yml`. Name its npm package in `RUNTIME_PACKAGES` in `tests/validation/workflows.py`. A runtime installed another way needs those checks extended first.
   - *What fails:* the runtime-table policy for that table, and then the workflow policies, which hold both workflows' install lines, and `deployable.yml`'s versions and the README's row, to the catalogue.
   - *Evidence:* a dispatched run of each.
8. **The documents.** Write `docs/<runtime>-support.md`: what is supported, how to check discovery, and what its sandbox and hooks do, each statement cited. Validation reads the page `deployer/verify.py` names for the runtime, fails when it is missing, and holds it to the metadata. Add the runtime to the README's supported-runtimes table and page list, and its floor to [Installation](installation.md) and the support page; validation fails without any of these. Where it breaks an assumption in `skills/runtime-compatibility.md`, say there what it does instead, or that it stops.

Some suites also spell out the runtimes they expect. Update those expectations by hand rather than deriving them: a test that takes its answer from the catalogue would accept any entry.

## What no check catches

Nothing fails when one of these is missed. They were found by adding an invented runtime to the catalogue, filling in only what a check asked for, and reading what was left. A check added for one of them removes its row.

| Place | What goes wrong when it is missed |
|---|---|
| The warning in `deployer/report.py` for a variable `deployer/paths.py` reads | A deployment the runtime cannot find ends without a warning |
| A copy of the runtime's floor in any other document, in the list in `tests/validation/toolchain.py` | That document can state another floor |
| In ejryan89-skill-core's `agent_configuration.py`, an instruction file only this runtime loads, or a project folder it reads besides the one named like its configuration folder | A review reads them as ordinary source |
| `tools/context_probe.py` | A profile leaves out the runtime's instruction files |

The table leaves out what is a decision of its own, not a part of adding a runtime: which runtimes' configuration `audit-ai-config` audits, and which runtimes make the outside review in `tools/outside_review.py`.

## What stays the user's

The deployer owns what its manifest records: the skills, shared files, agents, and adapters it wrote. Adding a runtime takes over nothing else. In particular it never adopts, overwrites, or edits:

- a skill or adapter the user keeps by hand, whether or not a repository holds it;
- a global instruction file, a memory store, a credential, or a runtime's own settings.

The support page says what the user sets up by hand, and why.

**Another runtime's memory.** A user may point a runtime at an existing memory index. The pointer is optional, read-only, and theirs to make: the support page may describe the pattern, but no path, project mapping, or content of one belongs in this repository. Being able to read the files is not the same as loading or writing memory as the other runtime does. The pointer names the repository by its real path rather than by a folder's name, and a repository it does not know gets no memory at all.

## Recording the evidence

- Record the runtime's version, the platform, and the model where one ran.
- Keep the first failure beside the run that later passed.
- Record what the check itself needed, such as a test runner, apart from what a skill needs. Never install a package or change a runtime's default to get a pass.
- Keep private paths, names, and traces out of the pull request and the samples.

If this guide leaves out something the new runtime needed, add it in the same pull request.
