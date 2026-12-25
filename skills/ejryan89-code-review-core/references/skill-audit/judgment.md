<!-- Copied byte for byte to ejryan89-code-review-core/references/skill-audit/ by tools/audit_rules.py --write; edit it here. -->
# Judgment rules

The rules an audit applies to the lines `skill_inventory.py` prints, by the report bucket each fills, and what each line means.

## Token footprint

Judge content, not size: a long body whose every section earns its space passes, and a short one full of duplicated prose does not. Judge every paragraph, bullet, sentence, and clause of the text in scope in one pass, and name every finding it holds in this run, each at its own line: a run that names some and leaves the rest makes each rerun find a new MUST FIX in text an earlier run passed, so the author never reaches a clean audit. List the findings only; do not narrate the pass.

- **MUST FIX** — the body contains duplicated code blocks (`DUPLICATE_BLOCK`), trimmable example output, a sentence or clause that restates, or documentation the agent never acts on. A sentence or clause restates when another line of the skill already gives every instruction, condition, value, or fact it holds, so deleting it leaves the agent short of nothing, as "Important" bullets that repeat step bodies do; the finding names the `file:line` that already gives it, and for a passage repeated at several lines, flags each copy but the one to keep, the copy at the step that acts on it, naming that kept line. A sentence that says what the command or code beside it does is not a restatement of it. Documentation the agent never acts on is such as a guarantee a script enforces that no step reads, a glossary of self-labelled output, or a procedure for an action the skill never takes; the finding names what enforces the guarantee, or why no step reads the text, and recommends moving it to the user documentation. A sentence that tells the agent what it may do, such as that a rerun is safe after a stop, is an instruction, not a guarantee. A restatement whose counterpart line, or never-acted-on text whose enforcer or reason, you cannot name is a SUGGESTION, never a MUST FIX.
- **SUGGESTION** — a `doc` file whose content the body copies inline instead of pointing at it. Recommend an instruction to read the file.
- **SUGGESTION** — the structure checks from Anthropic's skill authoring best practices: `BODY_OVER_500_LINES` (split the body into reference files), `DOC_NO_TOC` (add a table of contents; skip a template the agent copies whole), and `NESTED_REFERENCE` (link that file from `SKILL.md`, since references should be one level deep).
- **SUGGESTION** — each `OUTSIDE_READ` file: it costs a turn and its tokens on every run. Recommend keeping only the rules the skill needs in the skill; runtime guidance such as a tool mapping belongs in the runtime adapters. A `DECLARED` dependency the Markdown never names is not a per-run cost.
- **MUST FIX** — each `OUTSIDE_MISSING`: the skill names a file outside its folder that does not exist, so that read fails on every run. Recommend correcting the path or the dependency. `OUTSIDE_UNREAD <file>:<line> <reference> <reason>`, printed only when a review holds the audit to a pull request's snapshot, is no finding: the snapshot left that file unread.
- **SUGGESTION** — each `INLINED_HELPER`. Recommend invoking the script instead of copying it.

## Tool-call efficiency

Each `CUE <file> <line> <cue> <text>` is a candidate, not a finding. Read it in context and keep only real findings, anchored as `file:line`. Frontmatter is skipped, and only `wide-glob`, `generated-code`, and `shell-file-command` apply inside fenced blocks.

`shell-file-command` reads a `bash`, `sh`, `shell`, `zsh`, `ksh`, or `dash` fence whole, as Bash reads it, on the line each command starts, and an untagged fence the same way when it is Bash; in a `console`, `fish`, `cmd`, or PowerShell fence it reads the first word of each line it runs, after its prompt; a fence of another language gets none. `BASH_UNREADABLE <file> <line> <reason>` is such a labelled fence, opened at that line, that Bash would refuse as written, or that ends inside a here-document, so none of its commands were read → SUGGESTION: recommend Bash that runs as written, such as a placeholder quoted as `'<file>'`.

| Pattern | Cue | Severity | Recommendation |
|---|---|---|---|
| Multiple shell steps described sequentially with no data dependency | — | SUGGESTION | "Issue these in a single assistant turn as parallel tool calls" |
| "Read <file> and then search it for X" | `read-then-search` | SUGGESTION | "Search directly — avoids loading the full file into context" |
| Loop over files with a per-file read | `loop` | SUGGESTION | "Batch with one multi-file search (`-l`, or `-A`/`-B` context)" |
| Search over wide globs (`**/*.cs`, `**/*`) with no `head_limit` | `wide-glob` | MUST FIX | "Add `head_limit` — unbounded output on large repos wastes tokens" |
| `cat`/`head`/`tail`/`find`/`grep`/`rg` in step descriptions rather than scripts | `shell-file-command` | SUGGESTION | "Use the runtime's first-class file/search tools instead of shell calls" |
| The same command run once per item | `per-item-command` | SUGGESTION | "Let the command take several items, so one call covers the batch" |
| Script output shown to the user as-is or verbatim | `relayed-output` | SUGGESTION | "Write the report to a file and print its path; relayed output is re-typed as output tokens" (skip when the run is rare and the output small) |

### Deterministic steps left to prose

Flag steps that make the agent do work a program would do the same way every time:

- **MUST FIX** — the agent must write or generate code to finish a step (glue scripts, `python -c`, heredoc programs). Cue: `generated-code`.
- **MUST FIX** — the body has the agent redo logic that a script in the skill or one of its dependencies already implements, such as reading a module to learn its functions and then calling them by hand.
- **SUGGESTION** — the agent must parse or normalize command output, or loop applying rule-based decisions (counting, comparing, sorting, classifying by fixed rules). Cues: `rule-based-work`, `loop`, and the shapes below, each with what to recommend.

| Prose that | Cue | Recommendation |
|---|---|---|
| Chooses a command's flags from the lines or values another command printed | `assembled-arguments` | "Have the first command print the second one's arguments on one line, passed as printed" |
| Splits, groups, or renames output by a fixed rule, or takes a printed value apart | `parsed-output` | "Have the script take the value as printed, or print the parts, groups, or status itself" |
| Carries a count, a summary, or a last-seen value from step to step | `carried-state` | "Keep the record in a file and add a command that prints the totals" |
| Decides the regenerations, gates, or follow-ups a change owes by listing rules | `owed-by-rules` | "Add a command that reads the change and prints one line per thing it owes" |
| Drafts a file or a message by hand from a template, or copies a list of printed lines into one | `hand-drafted` | "Have the script draft the file, or print the block to paste as it is" |

Recommend a tested command under `scripts/` that prints one fact per line, so the agent keeps only judgment and user questions. Respect the limits: prefer an established tool or an existing option (a `--json` output flag, `gh --jq`) over a new script; never script genuine judgment such as severity, wording, or whether a section earns its space; and skip the recommendation when the step is rare or a one-liner and the script's tests and upkeep would outweigh the tokens and calls it saves.

### Status lines the scripts print

`scan` compares the status words the skill's Markdown names with what its scripts print and exit with; the script's docstring says which scripts it reads.

- `UNPRINTED <file> <line> <word>` → **MUST FIX** when the word names a line the skill acts on: no script the skill reaches prints it, so the agent waits for a line that never comes. Recommend the word a script prints, or the script change. Drop it when the word names another program's line, a variable, or a value.
- `EXIT_MISMATCH <file> <line> <code>` → **MUST FIX**: the prose states an exit code that no exit the inventory reads in the scripts the skill reaches gives, and none of their exits is unread. Recommend the code a script exits with, or acting on the printed line instead.
- `EXIT_UNREAD <file> <line> <code>` → read by hand only the exits the `UNREAD_EXIT` lines after it name: the prose states an exit code that no exit the inventory reads in the scripts the skill reaches gives, and the inventory does not read those exits' codes. An unread exit gives the code only when both hold: it is in a script the stated line's command runs or reaches, and a command that script runs where the prose says can exit with that code. **MUST FIX** as `EXIT_MISMATCH` when none of them gives it; drop it when one does.
- `UNREAD_EXIT <script> <line> <expression>` → no finding of its own: an exit an `EXIT_UNREAD` rests on, or an import or a reference its code may come through, by its script, its line, and the expression as written, on one line; `<the whole .<suffix> script, not read>` on line 1, with its suffix as written, or `<the whole script, not read>` for one with none, is a script in a language the inventory does not read, such as Node or Ruby, whose exits are all to read by hand, and an `UNEXPLAINED` line on such a script is each status word its text holds, a candidate to read by hand too; `<started with errexit: SKILL.md line 7>` on line 1 is a script that command starts with `bash -e`, so any command in it that fails ends it with that command's code, as a `set -e` line does from its line on; and `<the script's end: …>`, naming what a Bash script ends on (a pipeline, an && or || list, a while loop, an until loop, a for loop, a select loop, an arithmetic command, or an assignment's command substitution), or the command it ends on as written, is where the script ends, whose status is the script's.
- `UNEXPLAINED <script> <line> <word>` → SUGGESTION: the agent meets a line it was not told about. Recommend naming it beside the command that prints it; drop it for a command the skill never runs, or one whose lines the body sends the agent to a list of.
- `SCRIPT_MISSING <file> <line> <script>` → **MUST FIX**: the command runs a script that does not exist, so it fails on every run and its lines go uncompared. Recommend correcting the path or adding the script.
- `SCRIPT_UNREAD <file> <line> <script> <reason>` → no finding: printed only when a review holds the audit to a pull request's snapshot, which left that script unread, so no status line of the skill is compared.
- `WITHHELD <bucket> <path> <reason>` → no finding: printed only when a review holds the audit to a pull request's snapshot, in place of the `runtime-support`, `status-lines`, or `listing` lines a refused read of that path left incomplete.

## Agent delegation cost

When `scan` printed an `agent` or `subagent-reply` cue, or a `RUNTIME_PROMPT` line, or `inventory` or `tools` an `AGENT`, `AGENT_UNDEFINED`, `AGENT_UNDECLARED`, `AGENT_UNREADABLE`, `PLUGIN_HOOK`, or `UNGUARDED_SUBAGENT` line, read `delegation-and-model.md` beside this file and judge them by its Delegation section; it also says what the runtime prompt lines that follow mean, the `CUE` lines a sample prints, and the lines that describe the agent definition of each type the skill names. Otherwise the skill delegates nothing and this bucket has no findings.

## Model, tools & listing

`MODEL none` means the caller's model applies. A tool is `USED` only where the body names it in a tool-use context (a code span, call syntax, "tool" or "call", or a shell fence); a sentence that starts with "Read" is not a use. `IMPLIED` means prose names the tool's action ("read", "search", "ask", "subagent") without naming the tool; a prohibition ("do not read") and a prompt quoted for a subagent never count. The bullets below say what each other line means for the report.

Model. `MODEL` is the skill's own model. `SUBAGENT_MODEL <file> <line> <source>` and `SUBAGENT_EFFORT <file> <line> <source>` say where the model and effort of a role the skill delegates come from, `PINNED_SUBAGENT <file> <line> <model or effort> <value>` is a literal value a role is started on, and `PINNED_UNREADABLE <file> <reason>` is a file where a key repeats, so the value a role starts on there is unknown. When `MODEL` names a model, any of those lines is printed, or the skill's work is purely mechanical (shell and file operations only, no synthesis, no output beyond a fixed template), judge it by the Model section of `delegation-and-model.md` beside this file. Otherwise the model has no finding.

Runtime support, printed only in a skill source tree. `RUNTIME <runtime> <level> needs=<capabilities> <reason>` is each runtime's declared support and `RUNTIME_NEEDS <capability> <evidence>` each capability the skill needs, with what shows it: a `grant`, `user-only` start, an `agent` with hooks it starts, a network `tool` it declares, a `git` subcommand a Bash, PowerShell, or Python script runs that may reach a remote, one no literal names included, or a `skill` it invokes that needs it. Both fill the Scope; `RUNTIME_UNDECLARED` means the metadata declares no support and `RUNTIME_UNREADABLE <reason>` that its metadata or its declaration cannot be read, the line naming why: report either in the Scope.

- `RUNTIME_OVERCLAIMED <runtime> <capabilities>` → **MUST FIX**: the skill declares `full` on a runtime that lacks those capabilities, so its users there lose what the declaration promises, such as the reviewer's guard or a network call. Recommend declaring `partial` with those needs and a one-line reason saying what the user loses, or removing what needs them.

Listing. While `INVOCATION` is `model`, every session in every project loads the description that `DESCRIPTION <characters> <tokens>` measures, whether or not the skill runs.

- `INTERNAL_LISTED` → **MUST FIX**: add `disable-model-invocation: true`, and `user-invocable: false` when users should not start it either.
- A skill only the user should start (it deletes, deploys, or otherwise acts outside the conversation) with `INVOCATION model` → SUGGESTION: add `disable-model-invocation: true`. First check that no other skill invokes it by name, since that needs model invocation.
- A long description → SUGGESTION to trim it to what tells the model when to use the skill. Judge by content, not a fixed length.
- `DESCRIPTION_LEAD <sentence>` is the description's first sentence. Claude Code cuts each listing entry at its character cap and Codex shortens descriptions when the listing passes its budget, so when it names neither what the skill does nor when to use it → SUGGESTION to front-load the key use case and trigger words.
- `TRIGGER_SCENARIO <path> <requests> <near misses>`, printed only for a model-invocable skill in its source tree: the scenario whose run judges whether the description starts the skill. Report it in the Scope; it has no finding. `TRIGGER_SCENARIO_UNREADABLE <path> <reason>` is a scenario file the audit cannot use, the line naming why: report it and its reason in the Scope, since its run cannot judge the description until the file is fixed.
- `NO_TRIGGER_SCENARIO <path>` → SUGGESTION: no scenario judges the description, so an edit that stops the skill starting, or starts it on a near miss, goes unnoticed. Recommend a trigger scenario at that path, requests from the description's "Use it when" clause and near misses from its neighbours', and its evaluation run whenever the description changes.

Allowed-tools grants. `ALLOWED` lines fill the Scope. `NO_ALLOWED_TOOLS` renders it as `(none)`, and each `USED` line then counts as a `MISSING_ALLOWED` line. In Claude Code, `allowed-tools` pre-approves its entries for the turn that starts the skill and restricts nothing, so judge each entry by what it lets run unasked. A shell pattern matches the command's text, quotes included, with `*` for any text; on Windows the model may run a fence through Bash or PowerShell.

- `UNUSED_ALLOWED <tool>` → SUGGESTION "remove from `allowed-tools`", after confirming the body does not need it in words the heuristic misses (invoking another skill by name needs skill invocation).
- `MISSING_ALLOWED <tool> <line>` → for Claude, **MUST FIX** when that line tells the agent to use the tool, since the skill then prompts mid-run; ignore a line that only mentions it, such as a rubric or a counter-example, and a use the skill states it leaves ungranted on purpose, so that its prompt guards it, as `UNGRANTED` leaves a command that should keep prompting. For another runtime, check that the compatibility contract provides a usable first-class mapping instead of requiring Claude tool names in native metadata.
- `UNSCOPED_ALLOWED <entry>` → **MUST FIX**: it pre-approves every shell command. Recommend patterns for the commands the fences run, written as they are, each script by name, the pattern ending at the script's closing quote, a space, and `*`, with the same `PowerShell(...)` pattern.
- `UNPAIRED_ALLOWED <entry>` → **MUST FIX** for a skill that runs on Windows, SUGGESTION otherwise: add the other shell's identical pattern, or the user is prompted, or denied in a non-interactive run, whenever the model picks that shell.
- `SIBLING_FOLDER_ALLOWED <entry>` → **MUST FIX**: the pattern reaches a sibling skill's folder rather than one script, so it matches every script there and every `..` path out of it. Grant each sibling script the body runs by name, the pattern ending at the script's closing quote, a space, and `*`.
- `OPEN_PATH_ALLOWED <entry>` → **MUST FIX**: the pattern's `*` continues a path, as a folder's `/*` or `tool.py*` does, so it matches every file that path starts and every `..` path out of it, which reaches every installed skill's scripts. Grant each script the body runs by name, the pattern ending at the script's closing quote, or at a space when the path is unquoted, then `*`.
- `NO_SCRIPT_ALLOWED <entry>` → **MUST FIX**: the pattern's text before its `*` names a program but no script it runs, such as an interpreter followed by `*` or `bash -c *`, or `git` or `gh` with no subcommand, so it pre-approves any code or subcommand the `*` supplies; a script's path after a program that is no interpreter, as in `cp "<script>" *`, is a file the program reads or writes. Grant each script the body runs by name, or the `git` or `gh` subcommand it runs.
- `UNGRANTED <tool> <line> <command>` → **MUST FIX** when the command runs the skill's own or a sibling's scripts; correct the pattern rather than widen it. For any other command, SUGGESTION to grant it exactly as written, unless it runs code from the target repository or acts outside the conversation, which should keep prompting.
- `IDLE_ALLOWED <entry>` → **MUST FIX**: the pattern matches no command in a shell fence or code span, so it pre-approves a command the skill never asks for, such as one a repository leaves to prompt. Remove it, or show the command it is for.
- `HIDDEN_ALLOWED` → **MUST FIX**: no turn starts a hidden skill, so its grants approve nothing. Remove `allowed-tools`; the skills that run its scripts grant them.
- `GRANTED_REPOSITORY_CODE <tool> <line> <command>` → **MUST FIX**: a grant pre-approves a script that declares `RUNS_REPOSITORY_CODE` because it starts code from the target repository. Narrow the pattern to name the skill's other scripts. `REPOSITORY_CODE` is that command left to prompt, as it should, and has no finding.
- `EXPANDS <line> <command>` → **MUST FIX** for a command the skill tells the agent to run: Claude Code asks before any command that expands a shell variable or `$(...)`, whatever is granted. The skill's folder and argument variables are filled in first, so they never count. Recommend that the script take the value as its default, such as the current directory.
