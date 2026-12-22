# Report Schema

Finding format, severities, and output modes for the audit engine.

## Contents

- Report Envelope
- Finding Structure
- Severities
- Exit Codes
- Ordering
- Output Formats: Markdown (default), Relay (for the skill), JSON (for CI integration)
- Manual-Verification Warnings
- No Remediation

## Report Envelope

The Markdown, relay, and JSON reports include repository `authority` plus `scopeStatus`. The JSON report also names the repository's folder, `repository`, and its absolute path as the engine resolved it, `root`, which step 3 of the skill runs a generator from.
`scopeStatus` is one of these values:

- `independently-derived` when literal generator target declarations were read and statically compared to the
  manifest, one `scope` `ERROR` per field that differs; when the manifest is missing, or is not a valid `ai_config.py`
  manifest, nothing is compared and one `scope` `ERROR` says so instead;
- `manifest-declared-only` when a manifest exists but that safe derivation was unavailable, with a `scope` `WARNING`
  whose message ends with the reason in parentheses: `manifest-declared-only` (no recognized generator),
  `generator-scope-unreadable`, `generator-scope-not-literal`, `generator-scope-invalid`, or
  `generator-scope-incomplete`;
- `file-derived` when there is neither a manifest nor a recognized generator, and the repository's files show the
  runtimes and surfaces the layering checks cover, which a `scope` `INFO` names (check 3 of `audit-policy.md`);
- `no-declared-scope` when there is neither a manifest nor a recognized generator, and no file shows a runtime or
  surface;
- `not-applicable` when the inventory found nothing to check, so no check after authority classification ran.

## Finding Structure

Each finding contains:

| Field | Type | Description |
|---|---|---|
| `severity` | enum | `ERROR`, `WARNING`, or `INFO` |
| `check` | string | Which audit check produced this finding (e.g., `parity`, `orphan`, `mcp`, or `limitation` for an applicable known limitation) |
| `path` | string | File path relative to repo root (when applicable; JSON `null`, an empty Markdown cell, and an empty relay field otherwise) |
| `line` | int | Line number (when applicable, 1-indexed; JSON `null`, an empty Markdown cell, and an empty relay field otherwise) |
| `message` | string | Human-readable description of the finding |

## Severities

| Severity | Meaning | Exit code impact |
|---|---|---|
| `ERROR` | Actionable, blocks compliance. Missing generated files, drift, ownership failures. | Causes `RESULT ERRORS` and exit code 1 |
| `WARNING` | Should address. Manual-verification items, potential issues. | Does not change exit code |
| `INFO` | Informational. Inventory observations, authority classification result. | Does not change exit code |

## Exit Codes

The Markdown and relay reports name the result on one `RESULT` line, before the `SUMMARY` lines. Key on that line, not on
the exit code, which `ERRORS` and `INCONCLUSIVE` share:

| Result line | Code | Meaning |
|---|---|---|
| `RESULT COMPLIANT` | `0` | Compliant within statically verifiable scope |
| `RESULT ERRORS` | `1` | One or more `ERROR`-level findings |
| `RESULT INCONCLUSIVE` | `1` | No `ERROR` finding, but nothing to audit (`not-applicable`), no runtime or surface the files show outside the generator scheme (`no-declared-scope`), or an alternative canonical source whose generated files the audit cannot check; cannot confirm compliance or non-compliance |
| `FAILED <reason>` | `1` | No report; the line names why |
| (usage text on stderr) | `2` | A usage error: arguments the engine rejects |

A run that leaves something unjudged must not return `0`. `ERROR` findings take precedence over `INCONCLUSIVE`, since
the checks that found them ran.

## Ordering

Deterministic: sorted by severity (ERROR first), then by file path, then by line number.

## Output Formats

### Markdown (default)

```markdown
## AI Config Audit — {repo_name}

Authority: **conforming**
Scope: **independently-derived**

RESULT ERRORS
SUMMARY ERROR 1
SUMMARY WARNING 1
SUMMARY INFO 1
SUMMARY INFO inventory 1

### Findings

| Severity | Check | Path | Line | Message |
|---|---|---|---|---|
| ERROR | copilot-config | &#46;github&#47;skills&#47;demo&#47;SKILL&#46;md | 4 | Frontmatter must use key&#58; value entries&#44; block scalars&#44; block lists&#44; or nested mappings |
| WARNING | mcp |  |  | Copilot repository MCP &#40;cloud agent&#47;code review&#41; configured via repository settings — cannot validate statically |
| INFO | inventory | CLAUDE&#46;md |  | Found CLAUDE&#46;md |
```

`Authority` and `Scope` print the same lowercase values as the JSON `authority` and `scopeStatus`. A finding with no
path or line leaves that cell empty. A path or message is text the audited repository controls, so it is written as
literal text by ejryan89-skill-core's `markdown_literal.markdown_line`: each run of whitespace, a line break, U+0085, U+2028, or
U+2029 among it, is written as one space, and every ASCII punctuation character as a character entity (`.` as
`&#46;`, `|` as `&#124;`, `<` as `&lt;`), so each finding stays one row of five cells and no text in it opens markup,
an HTML comment included, that would hide the rows after it; the JSON output carries the text as it is.

The `SUMMARY` lines come before the findings: one per severity, always in `ERROR`, `WARNING`, `INFO` order and
printed even when the count is `0`, then one per check that produced an `INFO` finding, sorted by check name. JSON
output has no summary; count its `findings` instead.

### Relay (for the skill)

`--relay` prints the report the skill relays as it is: one fact per line, each a key and then its fields, separated by
tab characters where the table says so, in this order.

| Key | Fields |
|---|---|
| `REPOSITORY` | The repository's folder name, tab-separated |
| `AUTHORITY` | The authority, as the JSON `authority`, tab-separated |
| `SCOPE` | The scope status, as the JSON `scopeStatus`, tab-separated |
| `RESULT` | The result, space-separated, as the Markdown report's |
| `SUMMARY` | The counts, space-separated, as the Markdown report's, every one printed |
| `FINDING` | Severity, check, path, line, and message, tab-separated, for every `ERROR` and `WARNING` finding and every `limitation` and `layering` finding, the `layering` ones naming each surface's effective sources, in the report's order; the other `INFO` findings are counted by the `SUMMARY` lines alone |
| `REVIEW` | The path of a file the skill's step 2 reads, tab-separated: each source a runtime or surface in scope loads, as check 7 of `audit-policy.md` lists them, a folder by the files its walk finds, sorted by path |
| `UNREVIEWED` | The path and the reason, tab-separated, for each such source that step 2 must not open: one behind a link that leads out of the repository, which the runtime loads but the audit does not follow, one with a step on its path that cannot be examined, one the engine's own read refuses, as one that is not a regular file or is past the reader's bound, or one whose path would not print as it is, in the same order as the `REVIEW` lines |
| `SOURCE` | With `--provenance`, the check, its page or `decision`, and the passage, tab-separated, a line per source of each check the findings name |

A path, a message, and the repository's name are text the audited repository controls, so each is printed through
ejryan89-skill-core's `flat_text.fact_line`: a control character or line break in it, such as a newline, becomes a
space, and each run of whitespace one space, so each fact stays on its line, and each character that renders as
nothing, such as a bidirectional override, a zero-width space, or a variation selector, is shown as its escape, such as
`\u202e`; its punctuation stays as it is, never a character entity. The full Markdown report, with every `INFO` finding, is the default output.

### JSON (for CI integration)

```json
{
  "repository": "{repo_name}",
  "root": "{repo_root}",
  "authority": "conforming",
  "scopeStatus": "independently-derived",
  "exitCode": 1,
  "findings": [
    {
      "severity": "ERROR",
      "check": "copilot-config",
      "path": ".github/skills/demo/SKILL.md",
      "line": 4,
      "message": "Frontmatter must use key: value entries, block scalars, block lists, or nested mappings"
    },
    {
      "severity": "WARNING",
      "check": "mcp",
      "path": null,
      "line": null,
      "message": "Copilot repository MCP (cloud agent/code review) configured via repository settings — cannot validate statically"
    },
    {
      "severity": "INFO",
      "check": "inventory",
      "path": "CLAUDE.md",
      "line": null,
      "message": "Found CLAUDE.md"
    }
  ],
  "review": [
    {
      "path": ".github/copilot-instructions.md",
      "unreviewed": null
    },
    {
      "path": "CLAUDE.md",
      "unreviewed": "it lies behind CLAUDE.md, a link that leads out of the repository, which the audit does not follow"
    }
  ]
}
```

`review` holds what the relay's `REVIEW` and `UNREVIEWED` lines do, in their order: each file's `path`, and
`unreviewed`, `null` for a file step 2 reads, else the reason it must not open the file. The Markdown report has no
such list.

With `--provenance`, the JSON report adds `provenance`, an object keyed by each check its findings name, whose value
lists what that check derives from, each a published page and the passage it rests on, `{"page": "<url>", "passage":
"<sentence>"}`, or a decision of this source, `{"decision": "<sentence>"}`; the Markdown report ends with a `Sources`
section holding the same, a line per source. Both come from `references/provenance.json`, which holds an entry for
every check; when that file cannot be read, or leaves a check out, the run prints no report and ends with a
`FAILED <reason>` line naming the file.

## Manual-Verification Warnings

These are emitted per surface when static validation is insufficient:

| Surface condition | Warning |
|---|---|
| `copilot_repository` targeted | Repository MCP settings cannot be validated statically |
| Code review targeted | Custom-instructions enablement is unverifiable |
| VS Code targeted | `chat.useClaudeMdFile`, `chat.useAgentsMdFile`, `useInstructionFiles`, `includeApplyingInstructions` settings are unverifiable |
| Copilot CLI or app targeted | Folder trust status cannot be determined statically |
| Copilot CLI/app, cloud agent, or code review targeted | Repository settings, organization policy, authentication, model availability, runtime enablement, and actual use cannot be verified statically |
| Code review targeted | Instructions, agents, and skills come from the PR head; this is not a trusted-base or trusted-ref review contract |
| Generator scope is not safely derivable | Editable manifest scope can suppress checks; report is `manifest-declared-only` |

## No Remediation

The audit never fixes findings. Remediation is a manual fix; `generated-layout.md` describes the generated files the checks expect.
