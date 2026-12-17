---
name: audit-skill
description: "Audit an agent skill's contract, grants, and cost: whether its Markdown names the lines and exit codes its scripts print, its allowed-tools grants and listing, deterministic work left to prose, token footprint, tool calls, subagents, and model. Writes a findings report and changes nothing it audits. Use it when asked to audit or check a skill: whether its allowed-tools grants are too broad, whether its SKILL.md names the lines its scripts print, what it costs to run or why it is slow, or before shipping it."
argument-hint: "[<plugin>:]<SkillName> [<plugin folder>]"
allowed-tools: ["Bash({{PYTHON}} -B \"${CLAUDE_SKILL_DIR}/scripts/skill_inventory.py\" *)", "PowerShell({{PYTHON}} -B \"${CLAUDE_SKILL_DIR}/scripts/skill_inventory.py\" *)", "Read"]
---

Audit a named agent skill's contract, grants, and cost, and render a bucketed findings report. It writes only its report and findings file, in a new owner-only folder under the temporary directory, and edits nothing else.

The measurements are commands of `skill_inventory.py`, run exactly as shown. Each prints one fact per line, with paths in forward-slash form; a command that cannot finish prints `FAILED <reason>` as its last line, the line naming why: stop and report it, without rerunning the command with a flag the line suggests, such as `--home`. `inventory` is the exception for a Markdown file the skill loads that is not UTF-8 text, or one outside its folder that cannot be examined: it prints an `UNREADABLE` line naming why, measures the rest, and exits 1, as Step 2 says; and `findings` for a line of your report it cannot read, as Step 8 says. Do not re-measure, re-count, or write your own code for anything a command reports. Your job is the judgment the commands cannot make.

## Step 1 — Locate the skill

`<SKILL_NAME>` is `$ARGUMENTS` as given, even when empty: a skill's name, or `<plugin>:<name>` for a plugin's copy, then optionally a plugin folder; the skill takes no flags.

```bash
{{PYTHON}} -B "${CLAUDE_SKILL_DIR}/scripts/skill_inventory.py" locate "<SKILL_NAME>"
```

It searches `.claude/skills/` in your home folder, the current repository's `.agents/skills/` and `.claude/skills/`, in a skill source tree `skills/` (`SCOPE source`, preferred over the deployed copy), and Claude Code's installed plugins (`SCOPE plugin`, when no other copy has the name). A plugin's name or a plugin folder searches plugins alone.

- `REPO <path>` or `REPO none`: the repository searched; nothing to do.
- `SKILL_FILE <path>`, `SKILL_DIR <path>`, `SCOPE <scope>`: continue with these. After `SCOPE plugin`, `PLUGIN <name> <root>` names the plugin: the audit measures its copy, with each template value as the plugin answers it, for the Scope.
- `STOP <message>`: show the message and stop. It ends the `NOT_FOUND <name>` and `AVAILABLE <scope> <name>` lines of a skill not found and the `AMBIGUOUS <scope> <path>` lines of one found twice, and is the only line for an empty name.

## Step 2 — Inventory and token estimate

This command, Step 5's `scan`, Step 7's `tools`, and Step 8's `report` need only Step 1's lines, so run all four in one turn as parallel tool calls, and read each output at its own step.

```bash
{{PYTHON}} -B "${CLAUDE_SKILL_DIR}/scripts/skill_inventory.py" inventory "<SKILL_DIR>"
```

`FILE` lines list every file by category; a `doc` file is Markdown other than the main `SKILL.md`. `TOTAL` lines fill the report's Scope, and so do `DECLARED <kind> <name>` lines (the kinds are `shared`, `skill`, `agent`, `tool`, and `optional-tool`, and `DECLARED agent <name> via <skill>` is an agent a skill dependency declares, installed with this skill), or `DECLARED_UNREADABLE <path>` when the metadata of the skill, or of a skill it depends on, exists but cannot be read, is not JSON, or is not a JSON object whose name lists, such as `skill_deps`, are lists of names. `CARRIED_BY <plugin>` lines, or `LEFT_OUT <item> <reason>` lines for a skill no plugin carries, fill the Scope's plugins, and so do `PLUGIN_CARRIES skill|agent <name>` lines, what a plugin carries beside its copy, such as its own `ejryan89-skill-core`; `PLUGINS_UNREADABLE <reason>` means the source's plugins cannot be planned: report it in the Scope. `NO_MAIN` means the folder lost its `SKILL.md`, and `UNREADABLE <path> <reason>` that a Markdown file it loads cannot be measured: stop and report either. Step 4 judges the rest.

## Step 3 — Read what the judgment needs

`Read` the main body and every `doc` file in full; they are what the audit judges. Read a helper script only when a finding depends on it, for example to check whether the body has the agent redo logic the script already implements. Helpers that run through a shell do not load into context: report their size as reference, not as context cost.

## Step 4 — Token footprint

Read `${CLAUDE_SKILL_DIR}/references/judgment.md`; it holds the rules Steps 4 to 7 apply to the lines below. Judge Step 2's lines and the files Step 3 read by its Token footprint section.

## Step 5 — Tool-call efficiency

It scans the main file and every `doc` file, then compares the status lines they name with the scripts':

```bash
{{PYTHON}} -B "${CLAUDE_SKILL_DIR}/scripts/skill_inventory.py" scan "<SKILL_DIR>"
```

Judge its lines by `judgment.md`'s Tool-call efficiency section.

## Step 6 — Agent delegation cost

Judge the delegation lines the measurements print by `judgment.md`'s Agent delegation cost section, which says when to read `${CLAUDE_SKILL_DIR}/references/delegation-and-model.md`. When it names none, the skill delegates nothing and this bucket has no findings.

## Step 7 — Model, allowed-tools, and listing

```bash
{{PYTHON}} -B "${CLAUDE_SKILL_DIR}/scripts/skill_inventory.py" tools "<SKILL_FILE>"
```

Judge its lines by `judgment.md`'s Model, tools & listing section.

## Step 8 — Bucket and render

```bash
{{PYTHON}} -B "${CLAUDE_SKILL_DIR}/scripts/skill_inventory.py" report
```

`REPORT <path>` names the file to `Write` the report to, in a folder made for this run. In Claude Code, writing it is the one approval the run asks the user for: the skill grants no `Write`, since a grant would let any write go unasked in a skill that reads text it does not control. Say so before you write it.

Group all findings into four buckets. Within each bucket, subdivide into MUST FIX and SUGGESTIONS; omit empty subsections. A bucket with zero findings renders as `No issues found. ✓` (omit the sub-headings). No `SHOULD FIX` tier — promote to MUST FIX.

1. **Token footprint** — Step 4
2. **Tool-call efficiency** — Step 5, including deterministic steps left to prose and status lines
3. **Agent delegation cost** — Step 6
4. **Model, tools & listing** — Step 7

Write each finding as one bullet line, `- [<file>:<line>] <description> — <recommendation>`, where `<file>` is relative to `<SKILL_DIR>` in forward slashes and `<line>` the line the finding is about, or, for a finding about the skill as a whole, the line its fix would change, such as the frontmatter line it names. The description and the recommendation each read as a sentence a reviewer would leave on that line.

Write the report to `<REPORT>`, then turn its findings into the findings file beside it:

```bash
{{PYTHON}} -B "${CLAUDE_SKILL_DIR}/scripts/skill_inventory.py" findings "<REPORT>" "<SKILL_DIR>"
```

- `COMMIT <commit>`: the commit of the skill's checkout the audit measured.
- `FINDINGS <path> <count>`: the findings file, which holds every finding of the report.
- `NO_FINDINGS_FILE <reason>`: no file was written, since the skill's files are not a commit's, such as uncommitted changes; the report stands.
- `FAILED <reason>` naming a report line: correct that line of the report as the reason says and run it again.

Give the user the report's Overall verdict and Top wins, the `REPORT` path, and the `COMMIT` and `FINDINGS` lines, or the `NO_FINDINGS_FILE` reason.

### Report template

```markdown
# Skill Audit: contract, grants, and cost — <SKILL_NAME>

## Scope
- Location: <SKILL_FILE>
- Inventory: main=<bytes> B, helpers=<count>/<total bytes> B, supporting docs=<count>/<total bytes> B
- Token estimate (rough; ceil(prose chars / 4 + code chars / 3), not the model's tokenizer):
  - Body ≈ <N> tok
  - Supporting docs ≈ <M> tok
  - Helpers ≈ <K> tok (invoked via a shell — not auto-loaded)
  - Outside reads ≈ <T> tok in <n> files (read on every run)
  - Runtime prompt <sample> ≈ <N> tok, its reads ≈ <M> tok in <n> files, reply bounded <yes|no> (one line per sample; omit when none)
- Models: the skill <MODEL value or "(inherits caller)">; then, per subagent role or type, its model and effort and where each comes from: a literal, a printed line and where its script takes the value, the agent definition's, or "(inherits session)"
- Subagents: per type, tools <AGENT_TOOLS>, model <AGENT_MODEL>, CLAUDE.md <omitted|loaded>, and each hook: starts <program> before every <event> call matching <matcher>, timeout <seconds or default>, on failure <value>; in the plugin form it runs for every matching call of every session (omit when none)
- Runtime support: <runtime> <level> (needs <capabilities>; <reason>) for each runtime, and the needs with their evidence (omit outside a source tree)
- Listing: <INVOCATION>, description ≈ <N> tok loaded every session while model-invocable; trigger scenario <path> with <requests> requests and <near misses> near misses, or none (omit outside a source tree)
- Plugins: <each CARRIED_BY plugin, or "left out" with each LEFT_OUT item and reason>; for a plugin's copy, <PLUGIN name and root> and what it carries beside the skill (omit when none is printed)
- Allowed tools: <comma-separated list>
- Declared dependencies: <DECLARED names by kind, each agent with the skill that declares it, then the tools and optional tools; "none", or "unreadable <path>">

---

## Token footprint
### MUST FIX
- [SKILL.md:<line>] <description> — <recommendation>
### SUGGESTIONS
- …

## Tool-call efficiency
### MUST FIX
- …
### SUGGESTIONS
- …

## Agent delegation cost
### MUST FIX
- …
### SUGGESTIONS
- …

## Model, tools & listing
### MUST FIX
- …
### SUGGESTIONS
- …

---

## Overall verdict

| Bucket                   | MUST FIX | SUGGESTIONS |
|--------------------------|---------:|------------:|
| Token footprint          |    <N>   |    <N>      |
| Tool-call efficiency     |    <N>   |    <N>      |
| Agent delegation cost    |    <N>   |    <N>      |
| Model, tools & listing   |    <N>   |    <N>      |

**Verdict:** FIX BEFORE SHIPPING if any bucket has a MUST FIX; otherwise READY TO SHIP.

## Top wins
<2–4 bullets; highest-impact changes phrased as "before → after" with an estimated saving (tokens/invocation, or calls eliminated).>
```

## Why a finding holds

Only when the user asks why a finding holds or what guidance it follows, run, naming in one command every line word or cue of the findings asked about:

```bash
{{PYTHON}} -B "${CLAUDE_SKILL_DIR}/scripts/skill_inventory.py" provenance "<check>"
```

Cite each `PAGE <check> <url> <passage>` line, the published page and the passage the check rests on, and each `DECISION <check> <sentence>` line, this source's decision where no page governs the check, beside its finding. `NOT_A_CHECK <name>` names a measurement, which rests on no guidance.
