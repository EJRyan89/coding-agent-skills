# Known Limitations — audit-ai-config

The engine reports each limitation below that applies to the audited repository as an
`INFO` finding with check `limitation`, when it can detect that it applies.

## Contents

- Scope integrity is conditional
- Malformed manifests can produce conforming classification
- Older manifests use default Copilot sections
- Codex TOML and workflow YAML use marker-only parity
- Instruction-layering analysis is incomplete
- Codex rules are read with Python's parser
- A Codex policy file is read for one key
- Copilot configuration is static, not operational
- Frontmatter is read as simple YAML
- Copilot projections are only provenance-checked
- MCP validation gaps
- Git repository check is CLI-only
- Read-only contract
- Behavioral checks are heuristics
- The MCP handshake covers stdio servers only
- CLAUDE.md imports outside the forms the audit reads are named as unknown
- The CLAUDE.md reading is measured against one Claude Code version

## Scope integrity is conditional

The audit now parses literal `TARGET_RUNTIMES`, `TARGET_SURFACES`, and
`TARGET_FEATURES` assignments from a recognized repository generator using Python
AST only; it never imports or executes the generator. A mismatch with the editable
manifest is an error.

This hardening is unavailable when there is no recognized generator, assignments
are dynamic, parsing fails, or target declarations are incomplete. In that case the
report is explicitly `manifest-declared-only` and emits a warning naming the reason:
a structurally valid but narrowed manifest can still suppress checks. When no manifest exists either,
no editable scope exists to narrow, and the report is `file-derived`: the layering checks cover the
runtimes and surfaces the repository's files show it serves, which an informational finding names.
That reading is a heuristic: in a conforming repository a `.github` folder stands for Copilot's CLI,
app, and code review, though a repository on GitHub may not use them; in any other repository Copilot's
CLI and app are covered only when one of Copilot's own files shows them, and code review never is; and
JetBrains and VS Code, which only settings and Copilot's own files show, are never covered without a
manifest. When no file shows a runtime or surface, the
report is `no-declared-scope`.

## Malformed manifests can produce conforming classification

Malformed JSON and non-object manifests produce only WARNING findings and do not count as a conforming signal. With two independent authority signals (e.g., `CLAUDE.md` + maintaining section, or `CLAUDE.md` + generator script), the repository classifies as conforming with empty manifest scope. Because the warnings are not ERRORs, the audit can report `RESULT COMPLIANT` (exit code 0), unless a recognized generator declares the scope: that scope cannot be compared with a manifest the audit cannot read, which is one `scope` ERROR.

Separately, structurally valid JSON objects that fail schema validation (e.g., missing required fields, wrong types) produce ERROR findings and force `RESULT ERRORS` (exit code 1), though the conforming classification may still appear if other signals are present.

## Older manifests use default Copilot sections

Current generator manifests record `copilot_sections`, which the audit uses to reconstruct Copilot instruction parity without importing or executing the repository generator. Older schema-version-1 manifests without this optional field fall back to the original four default section names (`Overview`, `Build and Test Commands`, `Formatting Rules`, `CI / Quality Gates`). A customized older generator should regenerate its manifest before relying on this parity check.

## Codex TOML and workflow YAML use marker-only parity

Deterministic reconstruction covers AGENTS.md, skill shims, and copilot-instructions. Codex `config.toml` and workflow YAML artifacts are checked for the ownership marker only — content drift within those files is not detected.

## Instruction-layering analysis is incomplete

Surface resolvers exist for Codex, Copilot CLI/app, JetBrains, cloud agent, code review, and VS Code. Codex nested files use correct additive-chain semantics for `AGENTS.override.md` and `AGENTS.md`; the fallback names a repository's `.codex/config.toml` gives Codex are read for the root only, and the fallback names a user's own Codex configuration gives cannot be read. The Copilot CLI/app resolver reads each source at the repository root only, not the files Copilot CLI also reads from the working directory, the directories between, and the directories in the path of a file it works on. The size cap is held for the root file only, not for the chain of nested files Codex adds below it, and against the cap the repository's `.codex/config.toml` sets, never one a user's own configuration sets.

## Codex rules are read with Python's parser

Codex writes its rules in Starlark, a Python dialect. The audit reads each `.codex/rules/*.rules` file
with Python's parser, which never runs it, so a construct Starlark accepts and Python does not is
reported as a file that does not parse, and a `prefix_rule` whose `pattern` or `decision` is computed
rather than written as a literal is reported as lacking a literal pattern. A rule that passes a field other than its
pattern without a keyword, and `prefix_rule` reached through another name or a list, are reported as rules the audit
does not read, even where Codex makes the rule they name.

## A Codex policy file is read for one key

A user-only skill's `agents/openai.yaml` is read only for `policy.allow_implicit_invocation`, through the
repository's shared frontmatter reader, so a form that reader refuses leaves the key unread and the `WARNING` stands,
even where YAML reads the key as `false`. Two such forms are a flow `policy` mapping written over several lines and
another top-level key that is quoted, as in `"interface": {}`.

## Copilot configuration is static, not operational

The audit statically validates repository custom-agent filenames and selected
frontmatter fields, but it does not validate every environment-specific field,
tool alias, MCP server schema, model entitlement, or runtime-specific parser
behavior. It does not contact GitHub or start a Copilot CLI, app, cloud-agent, or
code-review session.

Repository settings, organization and enterprise policies, authentication, model
availability, runtime enablement, custom-instruction enablement, MCP allowlists,
and actual skill or agent selection remain manual verification items. Copilot code
review's documented PR-head loading is reported as a trust warning, but the audit
cannot determine what a particular historical review actually loaded.

Copilot CLI's repository hooks, in `.github/hooks` and in the `hooks` field of
`.github/copilot/settings.json`, are checked as GitHub's hooks reference gives them. What
that check does not judge: whether a matcher other than `*` or `**` is a valid regular
expression, since the page does not name the dialect; whether the cloud agent fires a hook's
event, or its firewall allows the host of an `http` hook's URL, which an administrator sets; the
types of the fields a hook does not need, such as `args`, `cwd`, `env`, and `headers`; the
hooks of `.github/copilot/settings.local.json`, which is personal; and the hooks of
`.claude/settings.json`, which Copilot CLI reads too but which are judged as Claude Code's
alone, since the page does not say how Copilot CLI reads their matcher groups. A
`settings.json` that holds comments has its hooks reported as not checked.

The other settings of `.github/copilot/settings.json`, `.github/copilot/settings.local.json`,
Copilot CLI's language servers in `.github/lsp.json`, its extensions in
`.github/extensions`, and the MCP servers of a project `.copilot` folder are inventoried,
and show a Copilot CLI surface, but no check reads what they hold: a malformed
language-server or `.copilot/mcp-config.json` file passes without a finding.

## Frontmatter is read as simple YAML

Skill and agent frontmatter is read line by line so that each finding names its line. Quoted scalars, lists, block
scalars, and scalars continued on indented lines are read as YAML reads them, through the repository's shared reader,
except a block scalar with an explicit indentation indicator or a folded block scalar with more-indented lines, which
the shared reader refuses and the engine reads itself. A nested mapping such as the Agent Skills specification's
`metadata` is accepted without checking its entries. Values are text without YAML type resolution, so a quoted
`"true"` counts as a boolean. A one-line plain value is kept as written, from after the spaces and tabs that follow
its key, without the trailing ` # comment` YAML ends it at, even one YAML would refuse, such as `*bold* text`; a value
that opens with another blank, such as U+00A0, keeps it and any `#` after it as text, as YAML reads them. A flow list
the shared reader cannot read, such as `[pr-number] [priority]`, is kept as text. A double-quoted value with an escape JSON lacks, such as `\x41`, is
reported as unreadable.

## Copilot projections are only provenance-checked

For manifest-owned or marker-bearing `.github/skills` and `.github/agents`
projections, the audit verifies ownership marker and manifest relationship. It
does not reconstruct a generator-specific projection byte-for-byte because the
generated layout (`generated-layout.md`) defines no Copilot skill/agent
projection template or manifest schema for canonical-source mapping. Such projections remain derived
artifacts rather than authority sources.

## MCP validation gaps

- A missing `mcpServers` wrapper in `.mcp.json` or `.github/mcp.json`, non-object server entries, and non-table
  `.codex/config.toml` server entries produce warnings, not errors; a missing `servers` wrapper in `.vscode/mcp.json`
  is an error.
- VS Code and Codex server definitions receive minimal structural validation beyond container type checks.
- Ancestor-chain `.mcp.json` discovery is not implemented; nested `.mcp.json` files are reported as a limitation but not validated.
- Cross-runtime parity does not cover `env_vars`, HTTP headers, or authentication fields.
- `check_mcp` does not re-guard MCP server fields after schema validation (relies on schema having caught type issues).

## Git repository check is CLI-only

The CLI checks that something is at `.git` in the root, `--root` or each folder its search reaches, through that folder's tree reader (not equivalent to `git rev-parse --show-toplevel`). Only a folder with no `.git` passes the search to the folder above, and none up to the file system's root ends the run with `FAILED <folder> is in no Git repository (no .git in it or a folder above it)`, naming the folder it started in. Each `.git` is judged the same way: a `.git` that is a link to nothing is refused as no Git repository, since nothing can be read through it, while a `.git` that is a link leading out of the repository is refused as one the audit does not follow, naming it, and a root whose `.git` cannot be examined is refused naming the reason; either refusal stops the search where it is, never passing to a repository above. The `audit()` library function does not enforce repository identity.

## Read-only contract

Beyond the safety model in `audit-policy.md`, the engine starts no subprocess and makes no temporary file. It reads, stats, lists, and walks every path below the repository through ejryan89-skill-core's `tree_reader`, bound to the repository, which reads a regular file only, within its bound, and judges each path by its text and its links before it touches it, never following a link out of the repository; its walk is `folder_walk`'s, which lists folders with `os.scandir()`, given the repository as its tree. It resolves the root it is given with `resolve()` before the reader is bound, reads its own `references/provenance.json`, and asks a folder how its file system compares names through `path_keys`, as `path_containment.within` and a runtime opening `SKILL.md` do. It parses what it reads with `tomllib.loads()` and ejryan89-skill-core's `json_reader.loads()`, `python_reader`, `frontmatter`, and `check_provenance`.

## Behavioral checks are heuristics

The engine checks suppression language, workaround rules, and quality-gate statements (a coverage threshold, a lint severity level, or a rule that every check must pass). Quality-gate detection is a text heuristic and can miss gates phrased in other ways.

## The MCP handshake covers stdio servers only

`scripts/mcp_handshake.py` starts stdio and `local` servers only and skips remote transports, which would need network access and often credentials. It starts each server as a client does: a `command` with a directory part, such as `./server.cmd`, is resolved against the configured `cwd` under the repository root, and a bare name is looked up on `PATH`. A `cwd` that leads out of the root, through `..`, an absolute path, or a link, and a relative command that does, judged by the root's tree reader from the path's text and each link's text, so nothing outside is looked at, are refused with `CONFIG_ERROR <file> Server '<name>': cwd '<cwd>' is outside the repository` (or `command '<command>' is outside the repository`) in each file that declares the server, which is then `SKIPPED`; an absolute command runs as configured. An absolute `cwd` that names a folder in the root through another spelling of the root, such as macOS's `/tmp` for `/private/tmp`, is refused as one outside it, since the reader judges it by its text. Every name, command, type, and reason it prints is flattened onto its line. It passes configured `env` values literally, so placeholders such as `${input:token}` or `${env:NAME}` are not expanded and can make a server fail its handshake. It never calls a tool, so a server that fails only on tool invocation still passes. It checks the shape of the initialize and `tools/list` results against the MCP schema and accepts only the protocol revisions 2024-11-05, 2025-03-26, and 2025-06-18; the script requests 2025-06-18, so only a server that no longer supports it and answers with a later revision fails. `--timeout` bounds each server from its start to its stop, but stopping a server ends only the process its command started: a program that a launcher such as a `.cmd` file starts and leaves running is not stopped, though the run no longer waits for it.

Of a `HANDSHAKE_FAILED <name> source=<files> <reason>` line's reasons, `timed out waiting for a response` or `timed out sending a request` means the server did not answer, or stopped reading, within `--timeout`; `tools/list returned a nextCursor over 4096 characters` means it sent a paging cursor too long to send back; and `the server's response to <method> was refused: <reason>` means it answered `initialize` or `tools/list` with JSON the handshake does not read, such as a repeated key, `NaN`, or a lone surrogate, which the reason names.

## CLAUDE.md imports outside the forms the audit reads are named as unknown

Claude Code reads a `CLAUDE.md` file's imports through a lexer derived from marked, whose rules the audit's line,
heading, break, underline, list-marker, fence, and comment rules are transcribed from, with marked's licence notice
above them. Past the front matter Claude Code's loader takes off, the audit places an import only where every reading
of those rules agrees on what Claude Code loads: in a paragraph, an ATX heading, or a list item at the line's start
with one space after its marker and its wrapped lines indented to its text, read from a blank line, a fenced code
block, or a comment block on. A code block or a code span holds no import, and a comment block is skipped. Where the
text around the import holds markup that may open an inline construct, such as `*`, `[`, `<`, a backslash, or an `_`
at a word's edge, the import is placed only when its path holds none of it and no `` ` ``, `>`, `)`, or `]` stands
after it in the same paragraph, heading, or item: so `**Style**: @docs/style.md` and `- See [guide](g.md) and @x.md`
name their paths, while `See *@x.md*` names none.

Every other import is named in one `INFO`, never as loaded, with each path it may load as:

- from a chunk of lines that may open a construct reaching past a blank line, a blockquote, HTML (a comment directly
  under other text included), a link reference definition, a fence indented or after a list marker or on the file's
  last line, or a comment that does not close, to the end of the file, an import on a line before the opening one in
  the same chunk included, such as `@a.md` in `@a.md` followed by `> q`;
- in a chunk holding any other line the audit does not read surely, such as a nested list item, a setext underline,
  or a line indented four spaces;
- in a list item, a path only Claude Code's raw reading of the item gives, such as one in a code span, since Claude
  Code's walk reads an item's text raw where it stays a text token, which marked's releases part on for a loose list,
  one a blank line and another item make;
- what a comment block leaves once its closed comments are taken out.

The paths named run to the next space a backslash does not escape, cut before each of the first eight markup
characters a backslash does not escape and after each escaped space, cut at the last such point, and whole, with an
escaped punctuation character read as the character, each read as written, with each tab as a space, and with its
closed comments taken out. Of a run of `@` with no space between them, the first eight name the path to the run's end
and each later one only to the next `@`. So a path cut at a ninth or later markup character other than the last, and
the path a ninth or later `@` of one unbroken run loads as through a later `@`, are not named.

An import named as unknown is examined for a missing file only when it holds no markup, so that its whole path is the
only one it may load as; then the missing-file `WARNING` says whether it loads is unknown. A path in code or in an
HTML block is examined too, such as `npm i @types/node` in a fenced code block after a blockquote, or `@docs/b.md`
on the line after `<pre>`, which may draw that `WARNING` though Claude Code loads nothing for it: it names an unknown,
never a wrong result.

## The CLAUDE.md reading is measured against one Claude Code version

The reading was compared, document by document, with what one Claude Code version's import reader loads: the version
the README's supported-runtimes table names, which the recorded fixtures name too. So an older Claude Code the table
supports was not measured, since its lexer cannot be compared with the measured one, and the import walk the
comparison read was transcribed from Claude Code's behaviour and checked against recorded rows, not against a session
loading the files.
