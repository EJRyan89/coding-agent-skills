---
name: audit-ai-config
description: "Read-only assessment of a repository's AI agent configuration for Claude Code, Codex, and Copilot that reports findings and never writes files. Use it when asked to audit or check a repository's agent instructions or setup, not to create or change them."
allowed-tools: ["Bash({{PYTHON}} -B \"${CLAUDE_SKILL_DIR}/scripts/audit_ai_config.py\" *)", "PowerShell({{PYTHON}} -B \"${CLAUDE_SKILL_DIR}/scripts/audit_ai_config.py\" *)", "Read", "AskUserQuestion"]
---

# Audit AI Agent Configuration

Assess a repository's AI agent configuration across Claude Code, Codex, and Copilot and report findings by severity. The audit engine performs every deterministic check; you run it, relay its report, and add only the judgment it cannot make. Never write, modify, or delete files, and do not read the engine to redo its checks by hand. Remediation is a manual fix.

## 1. Run the engine

Run it; it audits the Git repository holding the current folder, or the one `--root "<repository>"` names when the user names another:

```bash
{{PYTHON}} -B "${CLAUDE_SKILL_DIR}/scripts/audit_ai_config.py" --relay
```

`FAILED <folder> is in no Git repository (no .git in it or a folder above it)` means the current folder is in none: ask the user with `AskUserQuestion` which repository to audit, and run it again with `--root` naming it. Every later run of the engine or the handshake takes the same `--root`, if one was given.

Relay its lines as printed: they are the repository's name (`REPOSITORY`), the authority (`AUTHORITY`), the scope status (`SCOPE`), the result, the `SUMMARY` counts per severity and of `INFO` findings per check, and a `FINDING` line, tab-separated as severity, check, path, line, and message, for every `ERROR` and `WARNING` finding, every `limitation` finding, which names a documented limitation that applies to this repository, and every `layering` finding, which names a surface's effective sources; then a `REVIEW` line for each file step 2 reads, and an `UNREVIEWED` line, tab-separated as path and reason, for each source it must not open. Run it again without `--relay` for the full Markdown report, which lists every `INFO` finding too, only when the user asks for those; it writes each path's and message's punctuation as character entities, such as `&#46;` for `.`. Use `--json` instead of `--relay` when the user wants machine-readable output. Add `--provenance` when they ask why a finding holds or what guidance a check follows: the relay then adds a `SOURCE` line, tab-separated as check, page or `decision`, and passage, for each check its findings name, naming the published page and the passage the check rests on, or this source's decision where no page governs it. Cite that source beside the finding.

The report states its result on one line, before the `SUMMARY` lines; report by that line, not the exit code:

| Line | Meaning | Report as |
|---|---|---|
| `RESULT COMPLIANT` | No `ERROR` findings, and none of the `INCONCLUSIVE` reasons below applies | Compliant within statically verifiable scope |
| `RESULT ERRORS` | One or more `ERROR` findings | Errors found |
| `RESULT INCONCLUSIVE` | No `ERROR` findings, and the `SCOPE` or `AUTHORITY` line names what was left unjudged | Inconclusive, with the reason: `SCOPE not-applicable`, no agent configuration to audit; `SCOPE no-declared-scope` with an `AUTHORITY` other than `conforming`, no file shows a runtime or surface, so no instruction-layering check ran; `AUTHORITY alternative`, a manifest names another canonical source, whose generated files the audit does not check |
| `FAILED <reason>` | There is no report, and the line names why | The failure, quoting the line |

With `--json` there is no `RESULT` line: `exitCode` `1` with an `ERROR` finding means errors found, and without one inconclusive.

`${CLAUDE_SKILL_DIR}/references/audit-policy.md` explains what every check covers, `${CLAUDE_SKILL_DIR}/references/report-schema.md` the finding format, `${CLAUDE_SKILL_DIR}/references/generated-layout.md` the generated files a conforming repository holds, and `${CLAUDE_SKILL_DIR}/references/known-limitations.md` the limitations in full; read them only to answer a question the report raises.

## 2. Review instruction content (judgment)

`Read` each file a `REVIEW` line names, in one turn as parallel calls, and no other file. For each `UNREVIEWED` line, say that file was not reviewed and give its reason. Report as `WARNING` findings of your own:

- instructions that contradict each other within one surface's effective set, such as two sources prescribing different build commands or formatting rules;
- only where `AUTHORITY` is `conforming`: substantial overlap that duplicates `CLAUDE.md` guidance in a non-generated file, which will drift, and a missing dogfooding requirement, when the repository ships tools or rules that it should also apply to itself.

Label these as your assessment, separate from the engine's findings, and do not change the engine's result because of them.

## 3. Optional operational validation

Only when the user explicitly authorizes it for a trusted repository, because both commands execute repository-controlled code:

1. Run the generator the engine found, in read-only mode, never `--write`: `{{PYTHON}} -B "<path>" --check` from the folder the engine's `--json` report names as `root`, where `<path>` is the `path` of the first finding whose message begins `Generator script found:` in the engine's `--json` report, which carries it as written. Without that finding there is no generator to run; say so.
2. Handshake each stdio MCP server, which starts it, sends `initialize` and `tools/list`, and stops it without invoking a tool:

   ```bash
   {{PYTHON}} -B "${CLAUDE_SKILL_DIR}/scripts/mcp_handshake.py"
   ```

   The skill does not pre-approve this command, because it starts commands the repository configures, so the user approves it when it runs.

   It prints `HANDSHAKE_OK <name> source=<files> protocol=<version> tools=<count|none>`, `HANDSHAKE_FAILED <name> source=<files> <reason>`, or `SKIPPED <name> source=<files> transport=<transport>` (remote transports, or a server without a command or refused) per server, or `NO_SERVERS`. `CONFIG_ERROR <file> <reason>` means that file could not be read, so none of its servers was checked, or one server in it is malformed or would start outside the repository while the others ran: report it as a failure, never as "no servers". `CONFIG_WARNING <file> <reason>` names an entry that is not a server, or a `.mcp.json` or `.github/mcp.json` without its `mcpServers` key: report it as a warning. Report each `HANDSHAKE_FAILED`, whatever its reason, as that server's failure. Pass `--server <name>` to start only one; `FAILED no MCP server named <name>` means none has that name. A last line `FAILED <root> is not a Git repository (no .git found)`, `FAILED <folder> is in no Git repository (no .git in it or a folder above it)`, `FAILED <root> is not a Git repository the audit reads: its .git is a link that leads out of the repository, which the audit does not follow`, or `FAILED <root> could not be examined for a .git: <error>` means the root was refused, so no server was started. `FAILED interrupted` means the run was stopped, and `FAILED <type>: <message>`, or `FAILED <type>` for an error with no message, that it failed in a way the script does not expect; any of these can follow server lines already printed, which still stand. Report each of these last lines as the handshake's failure, quoting it, and claim no cause it does not name.

Report the results as additional findings.
