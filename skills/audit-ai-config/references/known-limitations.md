# Known Limitations — audit-ai-config

## Contents

- Scope integrity is conditional
- Malformed manifests can produce conforming classification
- Older manifests use default Copilot sections
- Codex TOML and workflow YAML use marker-only parity
- Instruction-layering analysis is incomplete
- Codex rules are read with Python's parser
- A Codex policy file is read for one key
- A skill's metadata is read as Codex reads it, but for anchors and tags
- Copilot configuration is static, not operational
- A SessionStart matcher that is a regular expression is read in simple forms only
- Frontmatter is read as simple YAML
- Copilot projections are only provenance-checked
- MCP validation gaps
- Git repository check reads only `.git`
- Behavioral checks are heuristics
- The MCP handshake covers stdio servers only
- CLAUDE.md imports outside the forms the audit reads are named as unknown
- A CLAUDE.md import loads by what its name ends in, and an ending no run has shown is unknown
- The CLAUDE.md reading is measured against one Claude Code version

## Scope integrity is conditional

Where check 3 of `audit-policy.md` reports the scope as `manifest-declared-only`, a structurally valid but narrowed
manifest can still suppress checks.

The `file-derived` scope of that check is a heuristic: in a conforming repository a `.github` folder stands for
Copilot's CLI, app, and code review, though a repository on GitHub may not use them.

## Malformed manifests can produce conforming classification

With two independent authority signals (e.g., `CLAUDE.md` + maintaining section, or `CLAUDE.md` + generator script), a repository classifies as conforming even when its manifest fails its schema, is malformed, or is not an object. In the last two cases the manifest scope is empty and the finding is only a `WARNING` (check 2 of `audit-policy.md`), so the audit can report `RESULT COMPLIANT`, unless a recognized generator declares the scope, which check 3 then reports as not compared.

## Older manifests use default Copilot sections

An older schema-version-1 manifest without `copilot_sections` is compared with the four default sections `generated-layout.md` names. A customized older generator should regenerate its manifest before relying on this parity check.

## Codex TOML and workflow YAML use marker-only parity

Codex `config.toml` and workflow YAML artifacts are checked for the ownership marker only — content drift within those files is not detected.

## Instruction-layering analysis is incomplete

Codex nested files use correct additive-chain semantics for `AGENTS.override.md` and `AGENTS.md`; the fallback names a repository's `.codex/config.toml` gives Codex are read for the root, and for nested files only where the root holds no source, so a nested file under one draws no additive-chain finding. The Copilot CLI/app resolver reads each source at the repository root, and names the nested files Copilot CLI also reads, from the working directory, the directories between, and the directories in the path of a file it works on, only where the root holds none; a nested `.github/instructions` folder is never named. A path-specific instructions file counts as a source of the cloud agent, code review, and Copilot CLI whatever its `excludeAgent` says, though `cloud-agent` there keeps the file from the cloud agent and Copilot CLI, and `code-review` from code review. The size cap is held for the root file only, not for the chain of nested files Codex adds below it.

## Codex rules are read with Python's parser

Codex writes its rules in Starlark, a Python dialect. The audit reads each `.codex/rules/*.rules` file
with Python's parser, so a construct Starlark accepts and Python does not is
reported as a file that does not parse, and a `prefix_rule` whose `pattern` or `decision` is computed
rather than written as a literal is reported as lacking a literal pattern. Codex may still
make a rule that check 13 of `audit-policy.md` reports as not read.

## A Codex policy file is read for one key

A user-only skill's `agents/openai.yaml` is read only for `policy.allow_implicit_invocation`, through the
repository's shared frontmatter reader, so a form that reader refuses leaves the key unread and the `WARNING` stands,
even where YAML reads the key as `false`. Two such forms are a flow `policy` mapping written over several lines and
another top-level key that is quoted, as in `"interface": {}`.

## A skill's metadata is read as Codex reads it, but for anchors and tags

The `codex-skill` finding on `metadata` reads the lines as written. A `metadata` value that opens with a YAML anchor,
alias, or tag draws no finding, even where Codex refuses it, and neither does a `short-description` given twice, which
Codex refuses.

## Copilot configuration is static, not operational

The audit statically validates repository custom-agent filenames and selected
frontmatter fields, but it does not validate every environment-specific field,
tool alias, MCP server schema, model entitlement, or runtime-specific parser
behavior.

MCP allowlists and actual skill or agent selection remain manual verification
items. The audit cannot determine what a particular historical code review actually loaded.

What check 14 of `audit-policy.md`, on Copilot CLI's repository hooks, does not judge: whether a
matcher other than `*` or `**` is a valid regular expression, since the page does not name the
dialect; whether the cloud agent fires a hook's event, or its firewall allows the host of an
`http` hook's URL, which an administrator sets; the types of the fields a hook does not need,
such as `args`, `cwd`, `env`, and `headers`; and the hooks of `.claude/settings.json`, which
Copilot CLI reads too but which are judged as Claude Code's alone, since the page does not say
how Copilot CLI reads their matcher groups.

The other settings of `.github/copilot/settings.json`, the personal
`.github/copilot/settings.local.json`, hooks included, Copilot CLI's language servers in
`.github/lsp.json`, its extensions in `.github/extensions`, and the MCP servers of a project
`.copilot` folder are inventoried, but no check reads what they hold: a malformed
language-server or `.copilot/mcp-config.json` file passes without a finding.

## A SessionStart matcher that is a regular expression is read in simple forms only

A Claude Code `SessionStart` matcher that is a regular expression is never run, since a repository's own expression can
be written to take without end. The audit reads alternatives, in one group or none, that are each literal text with `^`,
`$`, or `.*` around it, such as `^(clear|compact)$`. Any other, such as `(?!startup).*`, keeps the `WARNING` on an
`mcp_tool` hook, which then says to check what the matcher takes in.

## Frontmatter is read as simple YAML

Skill and agent frontmatter is read line by line so that each finding names its line. Quoted scalars, lists, block
scalars, and scalars continued on indented lines are read as YAML reads them, through the repository's shared reader,
except a block scalar with an explicit indentation indicator or a folded block scalar with more-indented lines, which
the shared reader refuses and the engine reads itself. Values are text without YAML type resolution, so a quoted
`"true"` counts as a boolean, except an unquoted null, `~` or `null`, which is no value, and a rule's `paths`, where an unquoted `true`, `42`, or date is
reported as no text, by the spellings YAML 1.1 and 1.2 give each. A one-line plain value is kept as written, from after the spaces and tabs that follow
its key, without the trailing ` # comment` YAML ends it at, even one YAML would refuse, such as `*bold* text`; a value
that opens with another blank, such as U+00A0, keeps it and any `#` after it as text, as YAML reads them. A flow list
the shared reader cannot read, such as `[pr-number] [priority]`, is kept as text. A double-quoted value with an escape JSON lacks, such as `\x41`, is
reported as unreadable.

## Copilot projections are only provenance-checked

The audit does not reconstruct a generator-specific `.github/skills` or `.github/agents` projection byte-for-byte,
because the generated layout (`generated-layout.md`) defines no Copilot skill/agent projection template or manifest
schema for canonical-source mapping.

## MCP validation gaps

- A `.codex/config.toml` server entry that is not a table is a `WARNING`, not an `ERROR`.
- VS Code and Codex server definitions receive minimal structural validation beyond container type checks.
- `.vscode/mcp.json` is read with comments and trailing commas, as VS Code's JSON page says of its configuration files; the page names some of them as examples, and this file is not among them.
- Ancestor-chain `.mcp.json` discovery is not implemented; nested `.mcp.json` files are not validated.
- Cross-runtime parity does not cover `env_vars`, HTTP headers, or authentication fields.

## Git repository check reads only `.git`

The CLI checks that something is at `.git` in the root, `--root` or each folder its search reaches, through that folder's tree reader (not equivalent to `git rev-parse --show-toplevel`). Only a folder with no `.git` passes the search to the folder above. Each `.git` is judged the same way: a `.git` that is a link to nothing counts as no `.git`, since nothing can be read through it, so `--root` is refused as no Git repository and the search passes to the folder above, while a `.git` that is a link leading out of the repository is refused as one the audit does not follow, naming it, and a root whose `.git` cannot be examined is refused naming the reason.

## Behavioral checks are heuristics

Check 9 of `audit-policy.md` can miss a quality gate phrased in other ways than those it looks for.

## The MCP handshake covers stdio servers only

`scripts/mcp_handshake.py` starts stdio and `local` servers only: a remote transport would need network access and often credentials. It starts each server as a client does: a `command` with a directory part, such as `./server.cmd`, is resolved against the configured `cwd` under the repository root, and a bare name is looked up on `PATH`. A `cwd` that leads out of the root, through `..`, an absolute path, or a link, and a relative command that does, judged by the root's tree reader from the path's text and each link's text, so nothing outside is looked at, are refused with `CONFIG_ERROR <file> Server '<name>': cwd '<cwd>' is outside the repository` (or `command '<command>' is outside the repository`) in each file that declares the server, which is then `SKIPPED`; an absolute command runs as configured. An absolute `cwd` that names a folder in the root through another spelling of the root, such as macOS's `/tmp` for `/private/tmp`, is refused as one outside it, since the reader judges it by its text. It passes configured `env` values literally, so placeholders such as `${input:token}` or `${env:NAME}` are not expanded and can make a server fail its handshake. It never calls a tool, so a server that fails only on tool invocation still passes. It checks the shape of the initialize and `tools/list` results against the MCP schema and accepts only the protocol revisions 2024-11-05, 2025-03-26, and 2025-06-18; the script requests 2025-06-18, so only a server that no longer supports it and answers with a later revision fails. `--timeout` bounds each server from its start to its stop, but stopping a server ends only the process its command started: a program that a launcher such as a `.cmd` file starts and leaves running is not stopped, though the run no longer waits for it.

Of a `HANDSHAKE_FAILED <name> source=<files> <reason>` line's reasons, `timed out waiting for a response` or `timed out sending a request` means the server did not answer, or stopped reading, within `--timeout`; `tools/list returned a nextCursor over 4096 characters` means it sent a paging cursor too long to send back; `the server wrote a line over 16 MiB` means it wrote more on one line than the handshake reads, whether an answer or stray output; and `the server's response to <method> was refused: <reason>` means it answered `initialize` or `tools/list` with JSON the handshake does not read, such as a repeated key, `NaN`, or a lone surrogate, which the reason names. A server's own words in a reason end in `...` where they were cut.

## CLAUDE.md imports outside the forms the audit reads are named as unknown

Claude Code reads a `CLAUDE.md` file's imports through a lexer derived from marked, whose rules the audit's line,
heading, break, underline, list-marker, fence, and comment rules are transcribed from. Past the front matter Claude
Code's loader takes off, the audit places an import only where every reading of those rules agrees on what Claude
Code loads: in a paragraph, an ATX heading, or a list item at the line's start with one space after its marker and
its wrapped lines indented to its text, read from a blank line, a fenced code block, or a comment block on. A code
block or a code span holds no import, and a comment block is skipped. Where the text around the import holds markup
that may open an inline construct, such as `*`, `[`, `<`, a backslash, or an `_` at a word's edge, the import is
placed only when its path holds none of it and no `` ` ``, `>`, `)`, or `]` stands after it in the same paragraph,
heading, or item: so `**Style**: @docs/style.md` and `- See [guide](g.md) and @x.md` name their paths, while `See
*@x.md*` names none.

The imports named as unknown are:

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
closed comments taken out. One that names no file Claude Code would load, such as `x.md*`, is left out, and marks
after `.md` that a newer release drops are left off. Of a run of `@` with no space between them, the first eight name
the path to the run's end and each later one only to the next `@`. So a path cut at a ninth or later markup character
other than the last, and the path a ninth or later `@` of one unbroken run loads as through a later `@`, are not
named.

Such an import is examined for a missing file or a folder, or said never to load, only when it holds no markup, a
comment's included, so that its whole path is the only one it may load as; then the missing-file `WARNING` says
whether it loads is unknown. A path in code or in an HTML block is examined too, such as `npm i @types/node` in a
fenced code block after a blockquote, or `@docs/b.md` on the line after `<pre>`, which may draw that `WARNING` though
Claude Code loads nothing for it: it names an unknown, never a wrong result.

## A CLAUDE.md import loads by what its name ends in, and an ending no run has shown is unknown

Claude Code loads an import only when its file's name ends as a text file's does, such as `.md`, `.json`, or `.py`, or
has no ending, such as `Makefile`. The audit names an ending as one Claude Code never loads only where a run on a file
so named has shown it, `.png`, `.pdf`, and `.jsonl` among them, or where it is a text file's ending with one ASCII
punctuation mark after it, or a `)` and then one, but for the marks after `.md` below. Each such pairing was run in
lower case, under an older release and a newer one, and none loaded; that upper case reads alike is a rule drawn from
the endings alone, which were run in both, and the recorded fixtures hold only the pairings with `,` and `),`.

Marks right after `.md`, as in `See @docs/guide.md, then`, are read by release: a newer one drops them and loads the
file, an older one loads nothing, and the finding says both without naming the release that changed it, which was not
looked for. Such a mark but a period, after a name with no ending, as in `@Makefile,`, is read by release too: an
older one loads the file of that name, its mark included, and a newer one loads nothing. Each mark was run alone and
`),` together; that other marks in a row read alike is a rule drawn from those.

An import that starts with `~/`, or is absolute and not written below the repository's path as it was audited, is not
looked at, so one that names a folder or no file is still listed among those that load.

## The CLAUDE.md reading is measured against one Claude Code version

The reading was compared, document by document, with the files one Claude Code version lists as loaded: the version
the README's supported-runtimes table names, which the recorded fixtures name too. So an older Claude Code the table
supports was not measured. Each document was read in a project that holds a file at every path it could name, so the
comparison shows nothing of an import that names a folder, no file, or a path outside the project. That a folder loads
nothing, whatever files it holds, was shown by a run made by hand.
