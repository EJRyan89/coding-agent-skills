# Generated Layout

The layout a repository's own generator, `ai_config.py` at `.github/scripts/ai_config.py` or `scripts/ai_config.py`, produces from `CLAUDE.md`. This source no longer ships a skill that writes this layout. The page records what the audit expects, so that a finding about a generated file can be explained and the file fixed by hand.

## Declared scope

The generator declares its scope as literal assignments and records the same values in `.github/ai-config-manifest.json`:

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
| Server targeting `claude` | `.mcp.json`, which Copilot CLI and the app read too, so a server that also targets `copilot_local` needs no other file |
| Server targeting `copilot_local` but not `claude` | `.github/mcp.json`, which Copilot CLI ignores while a `.mcp.json` is beside it, so it loads only when no server targets `claude`; otherwise target `claude` too, which puts the server in `.mcp.json`: a `local` server becomes `stdio` first, since Claude Code does not support `local`, and a server with a `copilot_local.tools` allowlist gives it up, or keeps it in a repository where no server targets `claude` |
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
| `copilot_local.tools` | Must be `null` or `["*"]` when the server also targets `claude` |

### Transport compatibility

| Transport | Claude Code | Codex | Copilot CLI/app | VS Code | Copilot repository |
|---|---|---|---|---|---|
| `stdio` | Yes | Yes | Yes | Yes | Yes |
| `local` | No | No | Yes | No | Yes |
| `http` | Yes | Yes | Yes | Yes | Yes |
| `sse` | Yes | No | Yes | Yes | Yes |

### Copilot surface capabilities

Check 7 of `audit-policy.md` gives the instructions each surface reads; this table gives the skills and MCP it reads.

| Surface | Skills | File MCP | Repository MCP |
|---|---|---|---|
| VS Code | Yes | `.vscode/mcp.json` | No |
| JetBrains | Yes | Manual | No |
| Copilot app | Yes | `.mcp.json`, `.github/mcp.json` | No |
| CLI | Yes | `.mcp.json`, or `.github/mcp.json` where there is no `.mcp.json` | No |
| Cloud agent | Yes | No | Yes |
| Code review | Yes | No | Yes |

Copilot CLI checks repository skills in `.github/skills`, then `.agents/skills`, then `.claude/skills`, then the `.github/skills` a parent directory holds, which a monorepo's folders inherit, and personal `~/.copilot/skills` before `~/.agents/skills` ([Skill locations](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference#skill-locations)), with the project's `.copilot/skills` at a place in that order no page gives, so a higher-priority skill, one in a parent directory's `.github/skills` among them, can shadow a generated shim.

## Files the layout leaves to each runtime

The generator writes none of the runtimes' own project configuration. A committed `.claude/settings.local.json` is inventoried because it loads for everyone who clones the repository.
