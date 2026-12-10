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
- Some CLAUDE.md imports are named as unknown
- Some list items and lone tags after a heading are read broadly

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

## Some CLAUDE.md imports are named as unknown

The audit reads the Markdown around each `@` import in a `CLAUDE.md` file as Claude Code's lexer does, from a port of
the marked lexer it derives from, and names as unknown, in an `INFO` with each path it may load as, an import it
cannot place. Two of those refusals depend on the text an import is read in, a line alone or the paragraph it may be
part of, not on how the readings agree; each names every import in that text as unknown:

- text whose inline Markdown takes more work to read than a budget in proportion to its length, as with emphasis
  nested thousands of levels deep, so the audit's reading stays in proportion to the file;
- text holding a backslash before punctuation or a symbol beyond U+FFFF, such as an emoji, since JavaScript, which
  Claude Code's lexer runs in, counts such a character as two and reads the escape by halves. A backslash before a
  letter or a digit beyond U+FFFF escapes nothing, so it names nothing as unknown.

Such an import's `INFO` names the path it loads as when it ends before each of the first eight characters that may end it, such as `*` or `[`, and the path it loads as written to its end; a path its author fills with more markup than that is not named at each cut. No such import is examined for a missing file, and none is named as loaded.

## Some list items and lone tags after a heading are read broadly

Claude Code's lexer reads a list item's text raw unless the text ends in a setext heading, starts no list at a list
marker with no text after it, and starts an HTML block at a lone tag right after a heading or a thematic break. The
audit recognizes these only in the forms `audit-policy.md` gives, where both lexers read every line alike.

Elsewhere an item's lines are read raw, so a path inside a code span there may be named, and checked for a missing
file, where Claude Code loads nothing:

- an item with a `===` underline that follows another item or a paragraph line, as `- a`, `- item`,
  ``Use `cat @x.md` here``, and `===`;
- an item whose continuation lines are indented, or one that is nested or quoted;
- an item whose lines hold `#`, `~`, `*`, `=`, `<`, `>`, `|`, a tab, two spaces in a row, `--`, `__`, or a character
  that is not printable;
- an item whose continuation line opens with something other than a letter, `(`, `@`, a quote, or one backtick;
- an item with no continuation line, as ``- `cat @x.md` item`` and `===`;
- an empty item that follows another item or a paragraph line, as `- a`, `- `, and ``Run `cat @x.md` now``, or one
  that is indented, or followed by a line that opens otherwise;
- an item, or a run of empty items, on or before the line where a `CLAUDE.md` file's front matter ends, as `---`,
  `- item`, ``Use `cat --- @x.md` here``, and `===`.

A path only the raw reading finds on a recognized line is left out where it stands inside the line's code span, when
every recognized line in the file holds no backtick, or two backticks not side by side with no backslash, `<`, or
`[`. Any other such path is named as unknown: one outside the span, one on a line with no backtick, and every one
in a file where a recognized line holds one backtick, two side by side, more than two, or two beside a backslash,
`<`, or `[`. A path another line of the file may name is named as unknown too, wherever it stands, as
`audit-policy.md` says, so the same path written again draws an `INFO` where Claude Code loads nothing.

The audit starts no block at a lone tag, so the imports in its lines are named, in these places:

- after a heading that is indented, or in a list item or blockquote, or where the tag is indented, as `# T`,
  `  <span>`, and `@x.md`;
- after a setext heading of more than one line, or whose line fails the list's alphabet above;
- after a thematic break with no blank line before it;
- right after an HTML block or a block-level comment, as `<!-- c -->`, `<span>`, and `@x.md`;
- after a link reference definition, as `[a]: /u`, `<span>`, and `@x.md`, or on a line that opens a blockquote or
  list item, as `Text`, `> <span>`, and `> @x.md`, or `- a`, `- <span>`, and `  @x.md`;
- where the heading, the tag, or any line of its block holds a tab or a character that is not printable, or a block
  line holds a fence-like line or `<!--`;
- on or before the line where a `CLAUDE.md` file's front matter ends, which Claude Code's loader takes off before it
  lexes the rest.

Claude Code reads such a block as HTML, and front matter not at all, so the audit names imports there that Claude
Code does not load. In a block it recognizes, a path another line of the file may name is named as unknown as well as
inside HTML, as `# T`, `<span>`, `@x.md`, and `@x.md` names `x.md` twice as unknown, where Claude Code loads nothing.
