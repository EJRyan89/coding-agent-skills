# Known Limitations — audit-ai-config

Claude Code, GitHub Copilot, and Codex each reviewed these limitations against the audit engine,
`scripts/audit_ai_config.py`.

The engine reports each limitation below that applies to the audited repository as an
`INFO` finding with check `limitation`, when it can detect that it applies.

## Contents

- Scope integrity is conditional
- Malformed manifests can produce conforming classification
- Older manifests use default Copilot sections
- Codex TOML and workflow YAML use marker-only parity
- Instruction-layering analysis is incomplete
- Codex rules are read with Python's parser
- Copilot configuration is static, not operational
- Frontmatter is read as simple YAML
- Copilot projections are only provenance-checked
- MCP validation gaps
- Git repository check is CLI-only
- Read-only contract
- Behavioral checks are heuristics
- The MCP handshake covers stdio servers only
- CLAUDE.md imports from a blockquote on are named as unknown
- Some other CLAUDE.md imports are named as unknown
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
That reading is a heuristic: a `.github` folder stands for Copilot's CLI, app, and code review, though
a repository on GitHub may not use them, and JetBrains and VS Code, which only settings and Copilot's
own files show, are never covered without a manifest. When no file shows a runtime or surface, the
report is `no-declared-scope`. A future independently trusted configuration artifact could close that
remaining gap.

## Malformed manifests can produce conforming classification

Malformed JSON and non-object manifests produce only WARNING findings and do not count as a conforming signal. With two independent authority signals (e.g., `CLAUDE.md` + maintaining section, or `CLAUDE.md` + generator script), the repository classifies as conforming with empty manifest scope. Because the warnings are not ERRORs, the audit can report `RESULT COMPLIANT` (exit code 0), unless a recognized generator declares the scope: that scope cannot be compared with a manifest the audit cannot read, which is one `scope` ERROR.

Separately, structurally valid JSON objects that fail schema validation (e.g., missing required fields, wrong types) produce ERROR findings and force `RESULT ERRORS` (exit code 1), though the conforming classification may still appear if other signals are present.

## Older manifests use default Copilot sections

Current generator manifests record `copilot_sections`, which the audit uses to reconstruct Copilot instruction parity without importing or executing the repository generator. Older schema-version-1 manifests without this optional field fall back to the original four default section names (`Overview`, `Build and Test Commands`, `Formatting Rules`, `CI / Quality Gates`). A customized older generator should regenerate its manifest before relying on this parity check.

## Codex TOML and workflow YAML use marker-only parity

Deterministic reconstruction covers AGENTS.md, skill shims, and copilot-instructions. Codex `config.toml` and workflow YAML artifacts are checked for the ownership marker only — content drift within those files is not detected.

## Instruction-layering analysis is incomplete

Surface resolvers exist for Codex, Copilot CLI/app, JetBrains, cloud agent, code review, and VS Code. Codex nested files use correct additive-chain semantics for `AGENTS.override.md` and `AGENTS.md`; the fallback names a repository's `.codex/config.toml` gives Codex are read for the root only, and the fallback names a user's own Codex configuration gives cannot be read. The Copilot CLI/app resolver reads each source at the repository root only, not the files Copilot CLI also reads from the working directory, the directories between, and the directories in the path of a file it works on. The size cap is held for the root file only, not for the chain of nested files Codex adds below it, and against the cap the repository's `.codex/config.toml` sets, never one a user's own configuration sets. The engine does not judge whether effective sources contradict or overlap, including path-specific instructions; the skill asks the agent to review that content as a separate, labelled assessment.

## Codex rules are read with Python's parser

Codex writes its rules in Starlark, a Python dialect. The audit reads each `.codex/rules/*.rules` file
with Python's parser, which never runs it, so a construct Starlark accepts and Python does not is
reported as a file that does not parse, and a `prefix_rule` whose `pattern` or `decision` is computed
rather than written as a literal is reported as lacking a literal pattern.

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
  is an error. The audit and the handshake read each file through one reader, so they report the same problems.
- VS Code and Codex server definitions receive minimal structural validation beyond container type checks.
- Ancestor-chain `.mcp.json` discovery is not implemented; nested `.mcp.json` files are reported as a limitation but not validated.
- Cross-runtime parity does not cover `env_vars`, HTTP headers, or authentication fields.
- `check_mcp` does not re-guard MCP server fields after schema validation (relies on schema having caught type issues).

## Git repository check is CLI-only

The CLI checks that something is at `args.root / ".git"`, through the repository's tree reader (not equivalent to `git rev-parse --show-toplevel`): a `.git` that is a link to nothing is refused as no Git repository, since nothing can be read through it, while a `.git` that is a link leading out of the repository is refused as one the audit does not follow, naming it, and a root whose `.git` cannot be examined is refused naming the reason. The `audit()` library function does not enforce repository identity.

## Read-only contract

The audit engine is verified read-only: no writes, no execution, no modifications, no subprocess, no tempfile, no network access. It reads, stats, lists, and walks every path below the repository through ejryan89-skill-core's `tree_reader`, bound to the repository, which reads a regular file only, within its bound, and judges each path by its text and its links before it touches it, never following a link out of the repository; its walk is `folder_walk`'s, which lists folders with `os.scandir()`, given the repository as its tree. It resolves the root it is given with `resolve()` before the reader is bound, reads its own `references/provenance.json`, and asks a folder how its file system compares names through `path_keys`, as `path_containment.within` and a runtime opening `SKILL.md` do. It parses what it reads with `tomllib.loads()` and ejryan89-skill-core's `json_reader.loads()`, `python_reader`, `frontmatter`, and `check_provenance`.

## Behavioral checks are heuristics

The engine checks suppression language, workaround rules, and quality-gate statements (a coverage threshold, a lint severity level, or a rule that every check must pass). Quality-gate detection is a text heuristic and can miss gates phrased in other ways. Whether a repository needs a dogfooding requirement is a judgment the skill leaves to the agent.

## The MCP handshake covers stdio servers only

`scripts/mcp_handshake.py` starts stdio and `local` servers only and skips remote transports, which would need network access and often credentials. It starts each server as a client does: a `command` with a directory part, such as `./server.cmd`, is resolved against the configured `cwd` under the repository root, and a bare name is looked up on `PATH`. A `cwd` that leads out of the root, through `..`, an absolute path, or a link, and a relative command that does, judged by the root's tree reader from the path's text and each link's text, so nothing outside is looked at, are refused with `CONFIG_ERROR <file> Server '<name>': cwd '<cwd>' is outside the repository` (or `command '<command>' is outside the repository`) in each file that declares the server, which is then `SKIPPED`; an absolute command runs as configured. An absolute `cwd` that names a folder in the root through another spelling of the root, such as macOS's `/tmp` for `/private/tmp`, is refused as one outside it, since the reader judges it by its text. Every name, command, type, and reason it prints is flattened onto its line. It passes configured `env` values literally, so placeholders such as `${input:token}` or `${env:NAME}` are not expanded and can make a server fail its handshake. It never calls a tool, so a server that fails only on tool invocation still passes. It checks the shape of the initialize and `tools/list` results against the MCP schema and accepts only the protocol revisions 2024-11-05, 2025-03-26, and 2025-06-18; the script requests 2025-06-18, so only a server that no longer supports it and answers with a later revision fails. `--timeout` bounds each server from its start to its stop, but stopping a server ends only the process its command started: a program that a launcher such as a `.cmd` file starts and leaves running is not stopped, though the run no longer waits for it.

A `HANDSHAKE_FAILED <name> source=<files> <reason>` line is reported as that server's failure, whatever its reason. `timed out waiting for a response` or `timed out sending a request` means the server did not answer, or stopped reading, within `--timeout`; `tools/list returned a nextCursor over 4096 characters` means it sent a paging cursor too long to send back; and `the server's response to <method> was refused: <reason>` means it answered `initialize` or `tools/list` with JSON the handshake does not read, such as a repeated key, `NaN`, or a lone surrogate, which the reason names.

## CLAUDE.md imports from a blockquote on are named as unknown

The audit reads a `CLAUDE.md` file as Claude Code's lexer does, with a port of the marked release it derives from, which
the port's licence notice names, and the walk Claude Code's import reader takes over its tokens. The one place the two
lexers part is the blockquote: Claude Code's lexer reads a blockquote's lines, and the lines after one, its own way.
So from the first top-level block in which marked would start a blockquote, a blockquote a list item holds included,
to the end of the file, the audit models nothing:

- every import there is named in an `INFO` as standing in or after the file's first blockquote, or the list that
  holds it, never as loaded, with the path it loads as when it ends before each of the first eight characters that
  may end it, such as `*` or `[`, and the path as written to its end, read once as written and once with each tab as
  a space;
- such an import is examined for a missing file only when it holds none of those characters, an `_` inside a word
  apart, so that its whole path is the only one it may load as, and stands on no line of a fenced code block that
  opens at a line's first character right after a blank line, such as `npm i @types/node` in a shell block: a blank
  line ends every blockquote and every list item a line at its first character could belong to, so Claude Code's
  lexer reads that block's lines as code. A fenced block that opens otherwise, in a blockquote, in a list item, a
  space or more in, or inside an HTML block a blank line does not end, such as a comment or a `<script>` element
  opened above it, may hold lines Claude Code reads as text, so its imports are still examined. The `WARNING` says
  the import stands in or after the first blockquote, so whether it loads is unknown;
- a link reference label the region defines may turn a bracket before the region into a link, so each paragraph before
  the region is read with and without the labels the region may define, and an import the two readings place apart is
  named as unknown with each path.

An import above the top-level block that holds the first blockquote, such as the list a quoted list item belongs
to, is read as Claude Code reads it. A file with no blockquote is read as Claude Code reads it throughout.

## Some other CLAUDE.md imports are named as unknown

The audit stops reading a file and names every import in it as unknown, with each path it may load as, cut as above,
when:

- the file's Markdown takes more work to read than a budget in proportion to its length, as with emphasis nested
  thousands of levels deep, so the audit's reading stays in proportion to the file;
- its lists nest deeper than the port reads, which is far deeper than any file a person writes. A blockquote, however
  deep, opens the region the section above names instead.

A paragraph, a heading, or a list item's text that holds a backslash before punctuation or a symbol beyond U+FFFF,
such as an emoji, has its imports named as unknown the same way, and the rest of the file is read: JavaScript, which
Claude Code's lexer runs in, counts such a character as two and reads the escape by halves. A list item's text is
also read raw, as Claude Code reads it, so an import there still loads. A backslash before a letter or a digit beyond
U+FFFF escapes nothing, so it changes nothing.

No import named as unknown this way is examined for a missing file.

## The CLAUDE.md reading is measured against one Claude Code version

The port was compared, document by document, with what one Claude Code version's import reader loads: the version
the README's supported-runtimes table names, which the recorded fixtures name too. So an older Claude Code the table
supports was not measured, since its lexer cannot be compared with the measured one, and the import walk the
comparison read was transcribed from Claude Code's behaviour and checked against recorded rows, not against a session
loading the files.
