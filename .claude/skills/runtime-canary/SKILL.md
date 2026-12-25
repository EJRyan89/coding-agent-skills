---
name: runtime-canary
description: >-
  Check that Claude Code, Codex, and Copilot CLI find and run deployed skills, by deploying this checkout into a
  throwaway home and starting each runtime there. Use it before a pull request that changes skill paths,
  allowed-tools, runtime adapters, or agents. Each run calls a model.
allowed-tools: ["Bash(python -B tools/runtime_canary.py *)", "PowerShell(python -B tools/runtime_canary.py *)"]
---

# Runtime canary

`tools/runtime_canary.py` deploys this checkout and two fixture skills into a throwaway home, nothing anywhere else, starts each installed runtime there with a fixed prompt naming one skill, and prints one fact per line. Your part is choosing what to check and saying what a failure means. Its docstring lists every output line and what the run isolates: configuration, not credentials, so the runtimes use the user's own sign-ins, and each `RUNTIME` line's `KEPT` names what still loaded.

It is a manual gate, never part of `tests/run_validation.py`: each run calls a model, and a run can fail because the model chose not to run the command.

## 1. Choose the skills

The script names the shipped skills a change reaches and starts nothing. For a pull request:

```bash
python -B tools/runtime_canary.py --changed-since origin/main
```

For a release, give `--changed-since` no commit, so it reads from the last release, the highest `vX.Y.Z` tag `HEAD` holds ("Before tagging" in `docs/releasing.md`). Its first line, `SINCE <ref> <commit>`, names the reference it read from and the merge base it compared with. Each `CHANGED <skill> "<why>"` line names a skill and the first changed path that reaches it, through a hidden dependency, a shared asset, an agent, or the adapter renderer where it says so; its docstring states the rules. `NOTHING_CHANGED` means the change needs no canary. The fixtures always run first, `runtime-canary-probe` and then `runtime-canary-expansion`, which costs one more Claude Code run and none on Codex or Copilot CLI. For a pull request, if more than three skills are named, ask the user which to keep: the cost is one model run per runtime per skill. For a release, run every named skill without asking, at most three to a run. Naming a hidden dependency, such as `ejryan89-code-review-core`, itself costs no model run and prints only its discovery lines and, per runtime, its `NOT_ATTEMPTED` and `MATRIX` lines.

## 2. Run it

From the worktree, with the chosen skills:

```bash
python -B tools/runtime_canary.py "<skill>" "<skill>"
```

Add `--runtime <name>` (repeatable) to check fewer runtimes, `--discovery-only` to list skills without running any model, `--codex-sandbox mxc` or `--codex-sandbox unelevated` to rerun Codex in another Windows sandbox mode after an elevated run was `BLOCKED`, `--attempts <runs>` to change how many times a skill runs while each run starts the installed copy, or `--keep-home` to keep the home's transcripts after a run that passed. The first line is `HOME "<dir>"`.

## 3. Say what each line means

One success is evidence; one failure is a question. Explain each failure from its line and, when needed, the `TRANSCRIPT` it names (its `.stderr.txt` sits beside it), before anyone changes code:

- `FAILED "the checkout may follow another repository's pull request: <why>"` or `FAILED "cannot read the checkout's branch: <reason>"`: the canary refused this checkout before it made a home or deployed anything, since it runs the checkout's skills and fixture signed in as you. Its branch follows a pull request's ref or a branch of a remote other than `origin`, as `gh pr checkout` sets for another author's pull request, follows an empty name, or sets its remote or its merge setting more than once, or its HEAD is detached at a commit no branch of `origin` holds. Report it. Each reason ends with the step that clears it, after a semicolon; take that step only when the branch or the commit is the user's own, and never take another author's branch for one. Otherwise read that pull request in full, then run the canary from a branch of your own.
- `DEPLOYED <source id>` or `DEPLOY_FAILED <source id> "<log>"`: the canary deploys this checkout, then the fixture source, into the home, one line each. `DEPLOY_FAILED` stops the run with exit 1 before any runtime starts; the log file it names, under the home, holds the deployer's output and its reason, so read it first.
- `SKIPPED <runtime> "<reason>"`: the runtime is not installed where `deploy.py check` looks, so the canary neither lists nor runs it. On its own it fails nothing; only when every runtime asked for prints nothing else does `NOTHING_CHECKED` fail the run.
- `SUPPLIED <runtime> "<key>=<value>"`: a setting the canary passes in place of the configuration it switches off, such as the Windows sandbox mode Codex needs, which `--codex-sandbox` chooses. "Windows sandbox mode" in `docs/codex-support.md` explains it.
- `RAN "<script>" "<cwd>"`: the runtime ran the script from the canary's copy of the skill, or of a skill it declares in `skill_deps`. This is the pass, whatever the script exited with, since the model chooses its arguments. `exit=<n>` follows when the script was seen to end, and `timed-out` when the session ran out of time after the script started. A non-zero exit is not a failure, but one that looks like a crash, such as a failed import or `exit=1` from a script that does not compile, is a defect in the deployed copy that validation cannot see; read the transcript and say so.
- `NOT_ATTEMPTED "<reason>"`: the skill declares `none` for that runtime in its `deploy-meta` `runtime_support`, so the canary started nothing.
- `UNSUPPORTED "copilot -p cannot start a user-only skill; ..."`: the skill's adapter lets only the user start it, and Copilot's headless mode cannot, so the canary spent no run on it. This is a known runtime limit, not a skill defect; "Headless sessions" in `docs/copilot-support.md` describes it and when to recheck it.
- `BLOCKED "<policy>"`: the runtime's own execution policy refused a command, or its sandbox could not start one, before any script ran, so the skill was never tested. A Codex policy that refuses every shell command, even reading the skill, and a Codex sandbox that starts no process at all show up this way. The line names the Windows sandbox mode Codex ran with and points at "Windows sandbox mode" in `docs/codex-support.md`, which shows how to check the mode without a model. Report the line, not a skill defect.
- `FAILED "... denied: <tool>: <command>"`: Claude Code refused the command because the skill's `allowed-tools` does not grant it. Name the tool: on Windows the model may run the command through `PowerShell` rather than `Bash`.
- `UNCOUNTED "ran the installed copy <path>, not the canary copy"`: the run started a script from the real profile's skill folders, `.claude/skills`, `.agents/skills`, `.codex/skills`, or `.copilot/skills`, which no runtime flag hides from a model's shell. It tested nothing, so it never counts: the canary runs the skill again, up to `--attempts` runs, and each such run keeps its own line and transcript, so the record shows how many runs the skill took. `MATRIX` judges only the last run, and a skill whose every run was `UNCOUNTED` disagrees, so the change was not exercised; say so instead of blaming it. Never rerun the whole canary until a run passes and record only that one: the `UNCOUNTED` lines are part of the result.
- `FAILED "ran <path> instead of a script under <dir>"`: it ran a script from the wrong place, which is a path defect.
- `FAILED "ran <script> but it wrote no marker; ..."`: only `runtime-canary-probe` says this. The path was right, but a sandbox stopped the write, or the read of the run's identifier the marker must carry; a marker line without it never counts.
- `FAILED "ran <script> but it exited with code <n>"`: only `runtime-canary-probe` says this, since its arguments are known and it must exit 0. The path was right, so read the `.stderr.txt` for why the script stopped; the fixture exits 1 when it finds no run identifier to write, and writes nothing.
- `FAILED "cannot read what the run recorded in <file>: ..."`: the canary could not read its own marker or recorder file afterwards, or a whole line of it, which the reason names, is JSON it refuses, so the run proves nothing either way. Check the file's permissions, or the line, before rerunning.
- `runtime-canary-expansion` reproduces the rule audit-skill's `EXPANDS` and the `skill_grants` policy rest on: its grants, one for each shell, cover its script with any arguments, and it runs the script with `literal` and with `"$PWD"`. Under Claude Code it is `RAN` only when the literal command ran and the session denied the expanding one, and the line then ends `denied "<tool>: <command>"`. Codex and Copilot CLI apply no such rule, so it declares `none` there and is `NOT_ATTEMPTED`. Its failures:
  - `FAILED "ran the granted command that expands $PWD unprompted, ..."`: the expanding command went undenied in a session that reached its result, and the script ran with the directory it expanded to, so Claude Code no longer asks before such a command, and `EXPANDS` and the policy rest on behavior that changed. Read the transcript to confirm, then report it before changing either.
  - `FAILED "ran the literal command but never tried the one that expands $PWD, ..."`, `FAILED "never ran the literal command literal; ..."`, `FAILED "Claude Code neither denied nor ran the command that expands $PWD, ..."`, `FAILED "Claude Code denied <tool>: <command>, which expands $PWD but is not the literal command's text with its last word replaced, ..."`, `FAILED "the session's stream holds no result event listing the commands Claude Code denied, ..."`, or `FAILED "ran the skill's script with the arguments <arguments>, which neither of its commands gives, ..."`: the model did not run the commands as written, or the stream lists no denials, as a session that ended early or a runtime that renamed the field leaves it, so the run shows nothing either way. Rerun once, with a larger `--timeout` when the session ran out of time.
- `FAILED "never ran a script from the skill"`: the transcript shows whether the runtime loaded the skill or the model declined, or whether the first script is in a language the canary does not record, which is anything but Python and Bash. Rerun once before treating it as a defect.
- `FAILED "timed out after <n> seconds before running a script from the skill"`: the session ran out of time before any script ran, as a hung runtime or a model still deciding does. Read the transcript for where it stopped, then rerun once, with a larger `--timeout` when it was still working.
- `FAILED "exited with code <n> before running a script from the skill"`: the runtime itself ended with that code before any script ran, as a runtime that could not start the session or stopped on an error does. Read the `.stderr.txt` and the transcript for its reason before rerunning once.
- `MATRIX <runtime> <skill> AGREES <level>` or `DISAGREES <level> "<what ran instead>"`: the run compared with the skill's declared runtime support, the table in "Runtime support" in `docs/skills.md`. `full` expects `RAN`; `partial` expects `UNSUPPORTED` where the runtime lacks `user-only-start` and `RAN` otherwise; `none` expects `NOT_ATTEMPTED`. A disagreement on a rerun-able failure is the failure above; one that persists means the declaration or the skill is wrong, so say which.
- `DISCOVERED`, `UNDISCOVERED`, `SHADOWED`, and `DISABLED`: whether the runtime lists the canary's copy enabled, as `deploy.py verify` requires for `FOUND`; which other enabled copies of the same name it lists (`SHADOWED`); and which copies it lists turned off in its settings. A disabled canary copy prints `DISABLED` and `UNDISCOVERED`. Copilot's listing names one copy per name, the one it will use, so Copilot prints `SHADOWED` only when another copy wins over the canary's; a missing Copilot `SHADOWED` line does not mean no other copy exists, which its `KEPT` folders may still hold. Codex and Copilot list user-only skills too. Claude Code is listed only by a run, so `--discovery-only` prints no Claude lines.
- `DISCOVERY_FAILED <runtime> "<reason>"`: the canary could not read that runtime's skill list, so the run shows nothing about what it finds and fails; the reason says why, such as no answer in time, and every other line still prints.
- `DISCOVERY_NOT_ATTEMPTED "<reason>"`: the deployer gave the skill no runtime adapter, as it deploys a hidden dependency, so `deploy.py verify` expects no runtime to list it and the canary asks none to. The canary reads this from the home's manifest, so a skill whose recorded adapter a runtime does not list is still `UNDISCOVERED`.
- `PROJECT_COPY "<path>"`: the runtime lists the home's own deployed copy under `.claude/skills` as a project skill, because the canary starts it with the home as its working directory. Copilot does this for a skill with no adapter. No session started outside the home sees that copy, so it is not a shadow and not a deployment problem.
- `NOTHING_CHECKED "<reason>"`: no runtime was listed or run, so the run proves nothing and fails; the reason names why for each runtime, such as one `SKIPPED`, a listing that failed, Claude Code under `--discovery-only`, or a runtime asked for no skill it could list or start; rerun with what the reason says was missing.
- `FAILED <type>: <message>`, or `FAILED <type>` for an error with no message: the script stopped on an error it does not classify itself, and exits 1. Report the line unchanged with the command that printed it. `FAILED interrupted` means the run was stopped, and exits 130; rerun the whole command, since a stopped run checks nothing.

## 4. Record the result

The run ends with a record block, `RECORD_BEGIN` to `RECORD_END`: each runtime's `VERSION`, then the lines a reader of the pull request needs, with the throwaway home written as `<temp>`, this checkout as `<source>`, and the profile folder as `<home>`. Paste it into the pull request's Validation section as printed, and add your reading of each failure below it.

After a run that passed, the script removes the home and prints `REMOVED`. After one that failed, or with `--keep-home`, it prints `HOME_KEPT` and leaves the home and its transcripts. Once they are read, delete it, unless the user wants them. The script deletes only a home it made, one holding the `.runtime-canary/home.json` marker each run writes naming it, and prints `REMOVED`, or `FAILED "<dir> holds no .runtime-canary/home.json naming it, ..."` for any other folder, which it keeps:

```bash
python -B tools/runtime_canary.py --remove-home "<dir>"
```
