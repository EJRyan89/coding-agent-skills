# Generated Layout

The layout a repository's own generator, `ai_config.py` at `.github/scripts/ai_config.py` or `scripts/ai_config.py`, produces from `CLAUDE.md`. The audit checks it in a conforming repository, as described in `audit-policy.md`. This source no longer ships a skill that writes this layout. The page records what the audit expects, so that a finding about a generated file can be explained and the file fixed by hand.

## Declared scope

The generator declares its scope as literal assignments, which the scope check reads statically, and records the same values in `.github/ai-config-manifest.json`:

| Generator constant | Manifest key | Values |
|---|---|---|
| `TARGET_RUNTIMES` | `runtimes` | `claude`, optionally `codex` |
| `TARGET_SURFACES` | `surfaces` | Any of `copilot_cli`, `copilot_app`, `vscode`, `jetbrains`, `cloud_agent`, `code_review`; may be empty |
| `TARGET_FEATURES` | `features` | `ci_parity`, and `ci_parity_caller`, which requires `ci_parity` |
| `COPILOT_SECTIONS` | `copilot_sections` | `CLAUDE.md` H2 headings projected into `.github/copilot-instructions.md` |

When `copilot_sections` is absent, the projection holds the four default sections: Overview, Build and Test Commands, Formatting Rules, and CI / Quality Gates.

## What each choice generates

| Choice | Generated files |
|---|---|
| Any Copilot surface | `.github/copilot-instructions.md` |
| `codex` runtime | `AGENTS.md` adapter, `.agents/skills/<name>/SKILL.md` shim per `.claude/skills` skill, and `.codex/config.toml` when a server targets `codex` |
| Server targeting `claude` | `.mcp.json` (also read by Copilot CLI/app) |
| Server targeting `copilot_local` but not `claude` | `.github/mcp.json` |
| Server targeting `vscode`, with the `vscode` surface | `.vscode/mcp.json` |
| `ci_parity` feature | `.github/workflows/ai-config-parity.yml`, a reusable `workflow_call` workflow that runs the generator tests and `--check` |
| `ci_parity_caller` feature | `.github/workflows/ai-config-parity-pr.yml`, a pull-request workflow that calls the parity workflow |
| `cloud_agent` surface | `.github/workflows/copilot-setup-steps.yml` |
| Always | `.github/ai-config-manifest.json` |

## MCP server objects

The manifest's `mcp_servers` entries:

| Field | Meaning |
|---|---|
| `name` | Unique server name |
| `targets` | Any of `claude`, `codex`, `copilot_local`, `vscode`, `copilot_repository` |
| `transport` | `stdio`, `local`, `http`, or `sse`; must support every target (matrix below) |
| `command`, `args`, `cwd` | Required `command` for `stdio` and `local` |
| `url` | Required for `http` and `sse` |
| `env` | String-to-string map of literal values; `.codex/config.toml` receives it for stdio servers only |
| `copilot_local.tools` | Must be `null` or `["*"]` when the server also targets `claude`, because the shared `.mcp.json` cannot enforce any other allowlist |

### Transport compatibility

| Transport | Claude Code | Codex | Copilot CLI/app | VS Code | Copilot repository |
|---|---|---|---|---|---|
| `stdio` | Yes | Yes | Yes | Yes | Yes |
| `local` | No | No | Yes | No | Yes |
| `http` | Yes | Yes | Yes | Yes | Yes |
| `sse` | Yes | No | Yes | Yes | Yes |

### Copilot surface capabilities

Check 7 of `audit-policy.md` resolves which instructions each surface reads; this table summarizes it beside the skills and MCP each surface reads.

| Surface | `CLAUDE.md` | `AGENTS.md` | `.github/copilot-instructions.md` | Path-specific | Skills | File MCP | Repository MCP |
|---|---|---|---|---|---|---|---|
| VS Code | Conditional | Conditional | Conditional | Conditional | Yes | `.vscode/mcp.json` | No |
| JetBrains | No | No | Yes | Yes | Yes | Manual | No |
| Copilot app | Yes | Yes | Yes | Yes | Yes | `.mcp.json`, `.github/mcp.json` | No |
| CLI | Yes | Yes | Yes | Yes | Yes | `.mcp.json`, `.github/mcp.json` | No |
| Cloud agent | Without `AGENTS.md` | Nearest wins | Yes | Yes | Yes | No | Yes |
| Code review | When enabled | Unless it only redirects, when enabled | When enabled | When enabled | Yes | No | Yes |

Code review reads its instructions from the pull request's head branch, and an `AGENTS.md` that only redirects to `CLAUDE.md` reaches it through the `CLAUDE.md` it names.

Copilot CLI checks repository skills in `.github/skills`, then `.agents/skills`, then `.claude/skills`, then the `.github/skills` a parent directory holds, which a monorepo's folders inherit, and personal `~/.copilot/skills` before `~/.agents/skills` ([Skill locations](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference#skill-locations)), with the project's `.copilot/skills` at a place in that order no page gives, so a higher-priority skill, one in a parent directory's `.github/skills` among them, can shadow a generated shim.

## Files the layout leaves to each runtime

The generator writes none of the runtimes' own project configuration, so the audit reads it as the runtime's pages describe it, whether or not a generator exists: check 1 of `audit-policy.md` inventories each file, check 8 reads the skills and agents, check 12 reads Claude Code's files, check 13 Codex's, and check 14 Copilot CLI's hooks.

| Runtime | Files | What the audit reads |
|---|---|---|
| Claude Code | `.claude/CLAUDE.md`, `CLAUDE.local.md` | The project's `CLAUDE.md` where it lives in `.claude`, which counts as the authority's `CLAUDE.md`, and the personal one; their length and `@path` imports |
| Claude Code | `.claude/settings.json` | Its shared `permissions` and its `hooks` |
| Claude Code | `.claude/settings.local.json` | Its presence, inventoried as `CLAUDE.local.md` is: committed, it loads for everyone who clones the repository |
| Claude Code | `.claude/rules/**/*.md` | Each rule's `paths` scope and length |
| Claude Code | `.claude/agents/**/*.md` | Each subagent's `name` and `description`, and its tools, model, and hooks |
| Codex | `.agents/skills/*/agents/openai.yaml` | Whether a user-only skill sets `policy.allow_implicit_invocation: false` |
| Codex | `.codex/config.toml` | Its `approval_policy`, `default_permissions` beside `sandbox_mode` or `[sandbox_workspace_write]`, and the keys Codex reads only from user-level config |
| Codex | `.codex/hooks.json`, the `[hooks]` tables of `.codex/config.toml` | Each hook's event, shape, matcher, and timeout |
| Codex | `.codex/agents/*.toml` | Each custom agent's required fields and the session settings it cannot set |
| Codex | `.codex/rules/*.rules` | Each `prefix_rule`'s pattern and decision |
| Copilot CLI | `.github/hooks/*.json`, the `hooks` of `.github/copilot/settings.json` | Each hook's event, shape, matcher, and timeout |
| Copilot CLI | `.github/copilot/settings.local.json`, `.github/lsp.json`, `.github/extensions/`, `.copilot/skills/`, `.copilot/mcp-config.json` | Their presence, and the skills in `.copilot/skills`, which check 8 reads |
