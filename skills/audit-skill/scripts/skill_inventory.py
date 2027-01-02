"""Deterministic measurements for the audit-skill audit.

    locate [NAME] [--repo DIR] [--home DIR] find the skill's main file in the user, project, source, and plugin skill
                                            roots
    inventory DIR                          classify and size every file, estimate tokens, flag structure that
                                            departs from the published guidance, and size the Markdown files
                                            the skill reads from outside its folder
    tools FILE                              compare the tools a skill body references with its allowed-tools, and
                                            size the description every session loads
    provenance CHECK...                     name the guidance each check derives from, for a finding's line or cue
    scan PATH...                            list lines with cost cues for the agent to judge, subagent prompts
                                            that a script writes at runtime, and the sample of each such prompt;
                                            a skill folder stands for its SKILL.md and then every other Markdown
                                            file inventory lists, in its order, and also compares the status lines
                                            its Markdown names with what its scripts print
    report                                  make a new owner-only folder for the report and name the report's path
    findings REPORT DIR                     write the findings of the report REPORT, an audit of the skill folder DIR,
                                            beside it as a reviewer result

Every command prints one fact per line in forward-slash paths. locate prefers a source skill to its deployed
copy, and counts a .agents/skills shim that points to the .claude/skills skill of its name as that skill. It ends
NOT_FOUND and its AVAILABLE lines, or AMBIGUOUS lines, with STOP <message>, the message the audit stops with, and
prints only that line for an empty name. It refuses a skill found at a path a line cannot print as it is, since the
later commands take SKILL_FILE and SKILL_DIR as printed. A command that cannot finish prints FAILED <reason>, naming
why, as its last line.

Exit status:
  0  the command printed its facts
  1  a line starting STOP, UNREADABLE, or NOT_A_CHECK, each followed by a space, or a last line FAILED <reason>
  2  a usage error

Plugins: a Claude Code plugin's root holds its manifest, its skills under skills/, its agents under agents/, and the
hooks it runs in every session while enabled in hooks/hooks.json, at the paths ejryan89-skill-core's skill_menu names.
locate's NAME may be <plugin>:<skill>, as Claude Code names a plugin's skill, and may be followed by a space and a
plugin folder: a plugin root, a folder of them as tools/plugin_build.py writes, or Claude Code's plugin cache, searched
down to PLUGIN_DEPTH folders. A plugin name or folder searches plugins alone; a bare name also searches the plugin cache
under the home, preferring any other copy to a plugin's. A plugin copy is SCOPE plugin, followed by PLUGIN <name>
<root>, the name from the plugin's manifest, which names none when a link stands at it or at the folder holding it,
something other than a regular file does, or it is larger than the reader's bound. inventory reports what the copy's
plugin carries beside it, CARRIED_BY <plugin> and PLUGIN_CARRIES skill|agent <name>, an agent by the namespaced name
Claude Code gives it; in a source tree that has a marketplace file, it reports CARRIED_BY for each plugin skill_menu
plans to carry the skill, or, when none does, LEFT_OUT <item> <reason> for each menu item that needs the skill and why
no plugin carries it, or PLUGINS_UNREADABLE <reason>. scan reads a plugin's agents by their namespaced names and prints
PLUGIN_HOOK <event> <matcher> <program> timeout=<seconds or default> on_failure=<value> for each command hook the
plugin's hooks file holds, a hook that counts as guarding every agent the plugin carries, since the build moves each
agent's own hooks there. Every other line measures the plugin's bytes as it measures a deployed copy's.

Files: inventory, scan, and the model and effort reading take a skill folder's files as ejryan89-skill-core's
folder_walk gives them, passing over its skipped folders and nested checkouts, and add each Markdown file in the folder
that the skill's own Markdown links, directly or through another file so linked, wherever it lies, since the runtime
loads it all the same. A skill folder whose files the audit measures, the one examined or one it depends on or invokes,
is read through ejryan89-skill-core's tree_reader, a reader bound to that folder, which judges each path by its text and
its links before touching it: a file or folder the folder holds through a link that leads out of it is passed over
unread, never followed, a script a command runs through one included; a path it refuses otherwise ends the command with
FAILED <path> cannot be examined: <reason>. A Markdown file it loads that is larger than the reader's bound ends it with
FAILED cannot read <path>: <reason>, and a script or data file so large is sized from its status and counts 0. A folder
or file the user names through a `..` is resolved before a reader is bound to it, and named so. The reads the audit
makes outside the folder by design are each stated in TREE_READ_ALLOWED with why. A linked path that leads out of the
folder, through `..` at its start or later or through a link, to a folder or a file, that leads out of it, is an outside
read, OUTSIDE_READ or OUTSIDE_MISSING, and so is an absolute one. A link's destination is read as CommonMark reads it,
through ejryan89-skill-core's link_destinations: percent-decoded, between < and > with spaces, or with a backslash, read
as the platform reads a path: a separator on Windows, part of the name elsewhere. A Markdown path named in prose or a
code span is read as written, from where it starts to its `.md`. It starts at a line's start, after a blank, `(`, `[`,
or `<`, or after a quote or a backtick that follows no path character, and a relative one also after an emphasis `*`
that follows none and closes right after the `.md`, as in `*a.md*`; it may begin with ${CLAUDE_SKILL_DIR}/, and an
absolute one opens with its root, `/`, `\\`, or a drive such as `C:\\`. Its first character, or the one after the root,
is a word character, `.`, `%`, or `-`; the rest are those, `/`, `\\`, `+`, `@`, `~`, or `&`; and it ends at `.md` that
is followed by none of those characters other than `.`, and by no `.` followed by one. Its `%` is part of the name, its
backslash is read as a link's is, and an absolute one is an outside read. So a path holding another character, such as
`'`, `=`, `#`, `;`, `,`, `:`, or `!`, is not read, nor is an absolute one that starts anywhere else, as after `=` in
`--doc=/abs/a.md`; and since prose separates words with spaces, a path holding one, such as `/opt/my notes/a.md`, is
read from after its last space. In a shell or PowerShell fence below the frontmatter, a path is read only where a file
command, one of SHELL_FILE_COMMANDS (cat, head, tail, find, grep, rg, sed, awk, wc, or ls), reads it for the model. A
fence BASH_FENCES labels that the one Bash grammar reads is read whole: a path in a word, or in a `<` redirection's
target, of a simple command that runs one, wherever Bash starts it and through a wrapper, eval, or a shell's -c too. A
console, fish, cmd, or PowerShell fence, and a Bash fence the grammar refuses, a here-document in it runs to its end of,
or in which it finds a command whose program, past any assignments before it, is an unquoted `$` alone, a prompt, are
read by command line, such a Bash fence one of whose lines starts with `$ ` as a console session is, its commands the
prompted lines and the lines that continue them: a path on a line whose first word, after its prompt, names one, as
scan's shell-file-command cue reads it, from that word to the line's first `>`, `|`, `;`, or `&`, which ends the
command's own words in each of these shells. Any other path such a fence names, such as a redirection's target in `>
../log.md`, `Out-File ../w.md` after a pipe, an option's operand in `gh pr create --body-file /tmp/b.md`, a script's
argument, a here-document's line, or a session's output, is one the command writes or hands its program at run time,
which the skill does not load. An untagged fence, and one of any other language, is read as prose is. Limits, which no
skill's Markdown in this source writes: a path followed right away by `&`, as in `a.md&nbsp;` or `?f=a.md&x=1`, is not
read, and `a.md&b.md` is read as one path; a path after an HTML entity, as in `&lt;a.md&gt;`, is not read; nor is a UNC
path such as `\\\\server\\share\\a.md`, a path that starts with `~`, `$HOME`, or `${VAR}`, or
`${CLAUDE_SKILL_DIR}\\..\\a.md`; a Markdown backslash escape in prose is not taken out of the name; a path that prose or
a code span names is read though the skill may only write it, as in `write the body to /tmp/b.md`; a path a file command
writes itself is read, as in awk's `print > "../a.md"`, sed's `w ../a.md` or `-i`, or find's `-fprint ../a.md`; in Bash
a path reaches a file command only through its own words, so `for f in ../a.md; do cat "$f"; done`, `echo ../a.md |
xargs cat`, and a program SHELL_FILE_COMMANDS does not name, such as diff or less, read none, and a path in a `<`
redirection's target of a compound command, as in `{ cat; } < a.md`, is not read; read by command line, a file command
that is not the line's first word reads none, as in PowerShell's `$x = cat ../a.md`, `& cat ../a.md`, `gci | cat`, or
`$x = 1; cat ../a.md`, or a session's `ls | grep x ../a.md`, nor do PowerShell's gc, Get-Content, Select-String, or sls,
or cmd's type, a `>`, `|`, `;`, or `&` inside quotes ends the line's reading too, as in `grep 'a|b' ../a.md`, and so
does a redirection before the file command's operands, as in `cat 2> err.log ../a.md`, and a path on a line that
continues the command before it is not read, as `../a.md` after `cat \\`; and only the inventory reads a Bash fence
written with `$ ` prompts as a session: scan's cue reads it through the grammar, which takes the `$` for the program,
and the grant checks read each line's text, its `$ ` included. The measure, NESTED_REFERENCE, and the outside reads all
read the paths a file names this one way.

Review confinement: a review's input measures a pull request's skill inside `confined`, which holds every read
TREE_READ_ALLOWED sanctions to the pull request's source snapshot, and the command line never enters it. There each
such read is judged by its text first (`confine`), and a path outside the snapshot, a Windows drive, rooted, device, or
network-share form on any platform, a path holding a colon, which names a stream on Windows, a path a symbolic link or
junction lies on, and a path the snapshot's manifest lists but holds no file at are each refused as Withheld, never
read as missing; the repository root is the snapshot's; and pwsh never starts, so a PowerShell script's commands are
withheld. The skill's own folder, and each it depends on, is read through a SnapshotReader, which judges each read the
same way, and withholds a listing or a walk that would miss a file the snapshot leaves unread. A Markdown file outside
the folder so refused is OUTSIDE_UNREAD <file>:<line> <reference> <reason>, and a script a command runs so refused is
SCRIPT_UNREAD <file> <line> <script> <reason>. A refusal in the runtime support lines, the comparison of the status
lines, or the trigger scenario lines withholds that bucket whole as WITHHELD <bucket> <path> <reason>, naming the path
in the snapshot it refuses, and any other refusal ends the measurement it is part of. Stated limit: a link is refused
only where a path is resolved, so a link a stat or an open follows elsewhere is followed; the snapshot a review writes
holds none.

Categories: inventory prints FILE main|helper|doc|data <bytes> <tokens> <path> for each file and one TOTAL line per
category. A script whose name is a regression suite's, by ejryan89-skill-core's suite_names, is a test unless a command
of the skill's Markdown names it: TOTAL test counts it and no FILE line names it. TOTAL all counts every file.

Token estimate: ceil(prose_chars / 4 + code_chars / 3), in characters of the UTF-8 text. Every
character of a script or data file is code. In Markdown, lines inside fenced code blocks,
including the fence lines, are code and the rest is prose. A script or data file that is not UTF-8 text
counts 0, since it is measured rather than loaded. A Markdown file the skill loads, its own or one it reads from
outside its folder, that is not UTF-8 text, or one outside its folder that cannot be examined or is larger than the
reader's bound, prints UNREADABLE <path> <reason> instead of a cost, the path relative to the skill folder, and
inventory exits 1 after it.
tools and scan read the text itself and no Markdown outside the folder: tools fails on a Markdown file in the folder
that is not UTF-8 text, and scan on one it is given or that a folder it is given stands for. scan fails too on a script
whose status lines it compares that is not UTF-8 text, not valid Python or Python nested deeper than its reader
follows, Bash the one Bash grammar refuses, or larger than the reader's bound, whose output it cannot measure, and
tools on a script a command of the skill runs, or one of the skill's own whose git commands it reads in a source tree,
that is larger than the reader's bound.
The estimate is a relative signal, not the active model's tokenizer.

Structure: BODY_OVER_500_LINES <lines> counts SKILL.md lines after the frontmatter. DOC_NO_TOC <lines> <path> is
a Markdown file over 100 lines whose first heading below the title is not "Contents" or "Table of contents".
NESTED_REFERENCE <path:line> <reference> is a Markdown file other than SKILL.md that names another one in the
skill folder that SKILL.md itself never names, so it is reached only through another reference. A path resolves
from the naming file, or from the skill folder after ${CLAUDE_SKILL_DIR}/.

Listing: DESCRIPTION gives the description's characters and ceil(characters / 4) tokens, which every session loads while
the skill is model-invocable; INVOCATION is model, user-only (disable-model-invocation: true), or hidden (also
user-invocable: false); DESCRIPTION_LEAD <sentence> is a model-invocable description's first sentence, which a runtime
shortening its listing keeps longest; INTERNAL_LISTED marks internal wording in a model-invocable skill. For a
model-invocable skill in its source tree, TRIGGER_SCENARIO <path> <requests> <near misses> is each scenario.json of the
skill's folder under TRIGGER_SCENARIOS, the source tree's evaluation scenarios, whose mode is trigger, which judges
whether the description starts the skill, its near misses being its near_misses and then its unserved requests, as the
evaluator runs them, TRIGGER_SCENARIO_UNREADABLE <path> <reason> each scenario.json there the audit cannot use, the
reason naming why, a link at it or at a folder on its way from the source tree among them, and NO_TRIGGER_SCENARIO
<path> names that folder when it holds neither.

Tool references: a tool counts as used on a line when its exact, case-sensitive name is
  - the start of an inline code span (`Read`, `Grep -l`, `Glob("*")`), outside fenced blocks;
  - followed by "(" (call syntax) or by the word tool(s), call(s), or invocation(s); or
  - a multi-word tool name that is not an English word (AskUserQuestion, WebFetch, mcp__*), anywhere.
A fence labelled for a command shell (bash, sh, shell, console, zsh, ksh, dash, fish, cmd, bat, or batch) or for
PowerShell (powershell, pwsh, or ps1) uses each of Bash and PowerShell that is allowed, else Bash: on Windows, Claude
Code may run a fence's command through either tool. Fences are read as ejryan89-skill-core's find_fences reads them, so
a fence counts wherever Markdown allows one: indented, in a list item, or in a blockquote, with backticks or tildes.
Sentence-initial verbs such as "Read the file" or lowercase "read and apply" never count as USED,
so they never produce MISSING_ALLOWED. They do produce IMPLIED for an allowed tool whose action the
prose names ("read", "search", "ask", "subagent", ...), which keeps it out of UNUSED_ALLOWED. A prohibition
names no use: an action a negation governs in its clause ("do not read", "never write, edit, or delete",
"without asking") implies nothing. Nor does a prompt quoted for a subagent after "prompt ...:" on a line that
names one: its verbs are the subagent's, so they neither use nor imply a tool.

Shell grants: in Claude Code, allowed-tools pre-approves its entries for the turn that starts the skill; it
restricts nothing. UNSCOPED_ALLOWED <entry> is a Bash or PowerShell entry that matches every command (bare, (*), or
(:*)). UNPAIRED_ALLOWED <entry> is a Bash pattern without the same PowerShell pattern, or the reverse.
SIBLING_FOLDER_ALLOWED <entry> is a pattern that reaches a sibling skill through ${CLAUDE_SKILL_DIR}/../ without
naming one of its files, quoted, before any *: no path is normalized, so it matches every script of that skill and
every .. path out of it. OPEN_PATH_ALLOWED <entry> is any other pattern whose first * does not follow a space
outside quotes, such as scripts/* or tool.py*: the * continues the path before it, so the pattern matches every file
that path starts and every .. path out of it; a pattern ends a script's path at its closing quote, or at a space
when unquoted, before any *. NO_SCRIPT_ALLOWED <entry> is any other pattern with a * whose text before it runs no
script: no path ending in a script's suffix as the program, or after an interpreter and the options its table reads,
such as Python's -B, -u, or -X utf8, nor, for git or gh, a subcommand right after the program; so python *,
bash -c *, or git * pre-approves any code or subcommand the * supplies, and cp before a script's path lets the skill
overwrite any file with it. A command is a fence command, each line of a shell or PowerShell fence that is
no comment, a console session's commands alone, as the Bash paragraph below reads them, and in a POSIX shell's, fish's,
or console fence a line a backslash continues joined with the next, as Bash joins them, on its first line; or a code
span outside a fence that runs a script: a program and a script's path as that rule reads them.
UNGRANTED <tool> <line> <command> is a command that no pattern of a shell with patterns matches, so running it through
that tool prompts. A pattern matches the command's text, quotes included, with * for any text, and one whose only *
ends it after a space also matches the bare command before it. A line that joins commands with &&, ||, ;, or | outside
quotes is judged one command at a time, as Claude Code checks it, and UNGRANTED names the command no pattern matches.
EXPANDS <line> <command> is a command line that expands a shell variable or command substitution other than
${CLAUDE_SKILL_DIR} or $ARGUMENTS, which prompts in both shells whatever is granted, so it is reported whether or not
the skill has allowed-tools. IDLE_ALLOWED <entry> is a scoped Bash or PowerShell pattern that matches no fence command,
no line of a fence whose label is unknown, and no code span outside a fence, so it pre-approves a command the skill
never asks for. HIDDEN_ALLOWED is a hidden skill with any grant: no turn starts it, so its grants approve nothing, and
it takes the place of its IDLE_ALLOWED lines.
A script that starts code the target repository configures declares a module-level RUNS_REPOSITORY_CODE string
saying so, and its command must keep prompting. A command that runs one, through ${CLAUDE_SKILL_DIR}, is
REPOSITORY_CODE <tool> <line> <command> when no grant of that tool covers it, as intended, and
GRANTED_REPOSITORY_CODE <tool> <line> <command> when one does; it is never UNGRANTED.

Provenance: provenance prints, for each check it is given, a line per source references/provenance.json names for
it: PAGE <check> <url> <passage> for a published page and the passage the check rests on, or DECISION <check> <sentence>
for a decision of this source. A check is a line the audit judges, CHECK_LINES, or a cue; any other name prints
NOT_A_CHECK <name>, and the command then exits 1. A provenance file without an entry for every check, or with one for
no check, is a failure.

Runtime prompts: RUNTIME_PROMPT <file> <line> <writer> is a subagent told to read a prompt file, or to read and follow
the file any placeholder names, that the named script (or unknown) writes at runtime, which the skill's own files never
show. A skill source tree keeps a rendered sample of each such prompt, a repository skill's under its .claude/skills
included, as docs/runtime-prompts/<skill>/<name>.txt, naming the throwaway folder it was rendered in as <temp> and the
source tree as <source>. For each sample of the skill, scan prints RUNTIME_PROMPT_SAMPLE <sample> <tokens>,
one RUNTIME_PROMPT_READ <sample> <path> <tokens> per file of the source tree the prompt names other than a script,
which the subagent reads on every run, and REPLY_BOUNDED <sample> yes|no, whether the prompt bounds the reply, then a
CUE line for each candidate in the sample's order and wording: after-reply at the first text after a reply line that
comes after the output contract starts (an "Output contract" line, or "Write one ... object", file, or line),
untrusted-after-contract at each line after the contract starts that marks data untrusted, and emphasis at each line
holding an emphatic word in capitals, such as MUST or NOT, but not a status value such as MUST_FIX. A skill with no
sample prints RUNTIME_PROMPT_UNSAMPLED <file> <line> <reason> for each runtime prompt instead.

Bash: scan reads a fence BASH_FENCES labels whole through ejryan89-skill-core's Bash grammar, as Bash reads it, each
line as CommonMark gives it to the fence's content, and places the shell-file-command cue on the line each command that
runs a file command starts on, so a here-document's body, a comment, and a quoted string run nothing, and a command
after a continuation is placed on its own line; a fence with no label, or one the audit does not know, is read so when
the grammar reads it, a command's name as written, since its lines may be text, and holds no Bash otherwise. Such a
fence also gets the cue unknown-fence on its opening line, naming its label or `none`. The command checks take a line
of such a fence as a command the skill may show: it clears a grant it matches of IDLE_ALLOWED and UNUSED_ALLOWED, and
draws no line of its own but GRANTED_REPOSITORY_CODE, which holds whether or not the line is a command. A fence of any
other shell, console, fish, cmd, or PowerShell, places the shell-file-command cue on each line whose first word, after
its prompt, names a file command, in any case, as it reads a Bash fence, but as written in a console fence with no
prompt, any line of which may be output. A console fence that holds a prompt line is a session, which both the cue and
the grant checks read on its prompted lines and the lines that continue them, after a backslash or with a `> ` prompt,
without the prompt, the rest being output. A prompt takes a form Pygments' console lexer reads, `$`, `%`, or U+276F, or
one of those or `#` after a user and host, as `user@host:~$`, a bracketed one, as `[root@host dir]#`, or `sh-5.2`, any
of them after a virtual environment, as `(venv) `, and then a space; a bare `# ` starts a comment, and
markdown_sections' session_commands names where the two readings differ. A console fence with no prompt line is read
whole, and another shell's fence on every line, after any `$ ` or `> ` prompt. A fence of any other language holds
none. A Bash script given to scan is read whole the same way. BASH_UNREADABLE <file> <line> <reason> is such a labelled
fence, opened at that line, or a script, at its first, that the grammar refuses, as Bash would, or a fence a
here-document is still open at the end of, none of whose commands are read.

Deterministic prose: besides the cost cues, scan names prose a script should replace, each a CUE line:
assembled-arguments (a flag chosen per printed line or value), parsed-output (output split, grouped, or renamed by a
fixed rule, or a printed value taken apart), carried-state (a count, summary, or last-seen value carried between
steps), owed-by-rules (the regenerations, gates, or follow-ups a change owes, decided by listed rules), and
hand-drafted (a file or message written by hand from a template or from printed lines).

Status lines: for a skill folder, scan reads the skill's own scripts, every script its Markdown's commands run, through
${CLAUDE_SKILL_DIR} or from the repository root (the nearest folder above with a .git entry), the scripts beside each of
those, and ejryan89-skill-core's; it skips regression suites, and passes over a script named in the skill folder that a
link leads out of, as the Files paragraph says. A status word is an upper-case name of three or more characters, such as
SKILL_FILE. A script prints every status word its strings hold, outside docstrings, and the FAILED line
ejryan89-skill-core's run_main adds; it prints a line starting with a word when the word leads an f-string, a string a
print, write, append, insert, extend, emit, or echo call takes, or a call whose function a value chooses as
python_names' chosen_callee reads it, which may be a print, a listed string, or a string of a word, a space, and more.
A call reaches a print by its name, or through a name bound to it, a getattr given a constant name, or a
functools.partial. A Python script's exits are read where they are written, and none is followed: it exits 0; 1, which
an exception it does not catch exits with; 1 and 130 with run_main; 2 where it imports from argparse; the code each
exit call, raise of SystemExit, or run_main call gives; and the code each SystemExit subclass of its own fixes in its
__init__. A code is a literal, negative or not, None, a bool, or a string; a name a constant binds, with a sign before
it or not, which ejryan89-skill-core's exit_constants reads as validation does, an int literal bound at the module's
top or in a module-level block, annotated or not, or one an import names in a script the scan reads, from the script's
own folder or ejryan89-skill-core's; either arm of an if-expression; or what a module-level function of the script's
own returns, as `sys.exit(main())` exits. Any other code, such as a name no constant reading reaches, a local or a
parameter, another call, arithmetic, a subscript, or an unpacked argument, is an unread exit, never one the script does
not take, and so is an exit call, SystemExit, run_main, or the module that holds one, taken anywhere but where it is
called, raised, compared, or tested, such as bound to a name, kept in a display, given to a getattr or a
functools.partial, or passed as an argument; a name of one the script binds to something else; a SystemExit subclass
of its own whose code its callers give; an import of a module that is neither Python's own nor one the scan reads,
or a relative one, since anything it gives may exit; a method called exit on a receiver not already unread, as
argparse's `parser.exit(status=5)` or a subclass's `self.exit`; and an os.exec* call, which ends the script with the
code of the program it starts. A Bash script, read through the Bash grammar, holds the status words of its commands'
words, its functions' names, and its here-documents' bodies, but none of a comment's; prints a line starting with the
word an echo or printf command's first word after its options starts with; and exits with each code an exit command
names, one in a trap's action included. Each exit whose code another command gives is unread: an exit given anything
but digits, as `exit "$rc"`; a bare `exit`, the last command's status; an `exec` that runs a program; a `set` or
`shopt` that turns errexit on, a `-e` in the shebang, or a command that starts the script with `bash -e` or `-o
errexit`, after which any command that fails ends it, the last at the script's first line as `<started with errexit:
<file> line <line>>`; and the script's end, read through each branch of an if, a case, a group, or a subshell, when
the command it ends on is other than an exit, an echo, a printf, `true`, `:`, an exec, or a function's definition, as
a loop, a pipeline, an `&&` list, or any other command. A PowerShell script is read line by line, outside its
comments, without pwsh: its exit keyword in any case where a statement starts, outside strings, and
`[Environment]::Exit` and `$host.SetShouldExit` anywhere outside strings; an exit given anything but digits, as `exit
$rc`, `Exit 3.5`, or `[Environment]::Exit($rc)`, an exit inside an expanding string's `$(...)`, and an
`Invoke-Expression`, `iex`, or `[scriptblock]::Create` argument are unread exits; and it exits 1, as pwsh ends a
script a terminating error ends, where it sets `$ErrorActionPreference` or gives a command `-ErrorAction` other than
Continue, SilentlyContinue, or Ignore, or throws, by a `throw` where a statement starts or a ThrowTerminatingError
call. A script a command runs whose suffix is none of `.py`, `.sh`, `.bash`, and `.ps1`, as one a `.js` or `.rb` path
names, is not read. Each status word its text holds may be one it prints and may start a line it prints, at the line
where it first appears, each word's start a non-word character follows may be completed at run time, and its exit is
unread, on its first line, as `<the whole .<suffix> script, not read>`, or `<the whole script, not read>` for one with
no suffix. UNPRINTED <file>
<line> <word> is a word that leads a code span on a prose line about output (one that says print, line, output, report,
ends with, or exit) that no script the skill reaches prints, unless "such as" brings it in as an example. EXIT_MISMATCH
<file> <line> <code> is an exit code the prose states that no exit the inventory reads in a script the skill reaches
gives, when no exit of the scripts the skill reaches is unread, and EXIT_UNREAD <file> <line> <code> one when some exit
of such a script is unread, which may give it. After the last of them comes one UNREAD_EXIT <script> <line> <expression>
line for every such exit, sorted by script and line, the expression as written on one line. The skill reaches its own
scripts, those its commands run and the scripts beside them, and each ejryan89-skill-core script one of those imports or
runs.
UNEXPLAINED <script> <line> <word> is a line a script the Markdown runs starts with a word the
Markdown never names, for a script in the skill's folder or outside every skills folder, such as a repository tool; a
sibling skill's script is that skill's to explain. A skill with no script of its own that runs none prints none of
these. SCRIPT_MISSING <file> <line> <script> is a command that runs, through ${CLAUDE_SKILL_DIR} or from the repository
root, a script that does not exist, so nothing it would print is compared.

Agents: each value the AGENT, AGENT_HOOK, and PLUGIN_HOOK lines take from an agent definition or a hooks file is
printed without its whitespace and control characters, so it stays one field of its line.

Runtime needs: in a skill source tree, tools derives what the skill needs through ejryan89-skill-core's
runtime_support, as repository validation does, and prints RUNTIME_NEEDS <capability> <evidence> for each: grant
<tool>, user-only, agent <name>, tool <name>, git <subcommand> <script>, module <file> for a module a script runs with
that states a write outside the workspace, or skill <name> for a skill it invokes that needs it, without that skill's
user-only start. It reads a Bash script through ejryan89-skill-core's Bash grammar, and fails on one the grammar
refuses, as on a Python script that does not parse, since the git commands of a script Bash would refuse cannot be
read.

Report and findings: report makes a folder under the temporary directory, owner only, through ejryan89-skill-core's
private_folder, and prints REPORT <path>, report.md in it, where the agent writes the rendered report, or FAILED cannot
make the report's folder: <reason> when the temporary directory cannot hold one. findings reads
that report as audit_findings reads one, refusing a report that lies inside a skills directory, and fails naming the
first line it cannot read as a finding, a bucket section the report lacks or repeats, or a finding whose file is not
a UTF-8 file of the skill folder or holds fewer lines than its anchor. Then, when the skill folder lies in a git
checkout, it prints COMMIT <commit>, the checkout's HEAD; when every file of the folder is that commit's, as git status
says, untracked files included and ignored ones not, and git tracks each file a finding names, it writes
report.findings.json beside the report, a reviewer result ejryan89-code-review-core's validate_adapter_result accepts,
and prints FINDINGS <path> <count>, or FAILED cannot write the findings file: <reason> when the file or its temporary
copy cannot be written. A report with no finding writes a result with none. Otherwise it writes nothing and
prints NO_FINDINGS_FILE <reason>, since the lines it measured are no commit's: the folder lies in no checkout, the
checkout has no commit, a file of the folder differs from the commit, or a finding's file is not in it. It removes a
findings file an earlier run left beside the report before it reads anything, so a run that writes none, or fails
after that, leaves none; one that fails because the report lies inside a skills directory, or because it cannot remove
the file, which it names, leaves it. Each finding carries the path of its file in the repository, its line, its
severity, its bucket as its category, a body of its description and recommendation, and the line it anchors on as its
evidence; audit_findings names the placeholder repository and pull request number the result carries.
"""

from __future__ import annotations

import sys
from pathlib import Path, PureWindowsPath

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import ast
import errno
import os
import re
import string
import tempfile
from bisect import bisect_left, bisect_right
from collections import Counter, deque
from collections.abc import Callable, Hashable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from itertools import dropwhile, pairwise, takewhile
from operator import itemgetter
from types import MappingProxyType
from typing import Any, NamedTuple, TypeVar, override

import audit_findings
import bash_syntax
import check_provenance
import command_wrappers
import dotnet_solution
import exit_calls
import exit_constants
import frontmatter
import git_subcommands
import git_worktrees
import json_reader
import json_writer
import nesting_depth
import powershell_commands
import private_folder
import python_reader
import runtime_support
import skill_menu
import whole_number
from agent_skills import is_skill_file
from bash_syntax import BashSyntaxError, Simple
from dotnet_solution import FileRefused, lexical_absolute
from double_quotes import pass_back_refusal
from executable_locator import RelativeEnvironmentPath, absolute_home, program_name
from file_presence import NotADirectory, NotAFile, is_directory, is_present, is_there, listed
from flat_text import flat_text, single_line
from folder_walk import SKIPPED_FOLDERS, Walk
from frontmatter import allowed_entries, entry_text
from git_client import GitClient, GitError
from link_destinations import link_destinations
from link_probe import is_link_or_junction
from markdown_sections import (
    BASH_PROMPT,
    DATA_FENCES,
    FENCE_LANGUAGES,
    LINE_PROMPT,
    LIST_MARKER,
    POWERSHELL_FENCES,
    SESSION_FENCES,
    SESSION_PROMPT,
    SHELL_FENCES,
    TEXT_FENCES,
    Fence,
    code_block_lines,
    code_spans,
    continues,
    document_headings,
    find_fences,
    prompted_commands,
    prose_code_spans,
    session_commands,
)
from module_assignments import stated_reason
from name_lists import listed_names
from path_containment import named_path, relative_within, resolved_path, within, written_refusal
from path_keys import name_matches, opens_as, path_key, path_order
from powershell_startup import POWERSHELL_PROGRAMS, StartupCommand, startup_command
from prose_paths import PATH_CHARACTER, RELATIVE_PATH
from python_names import (
    LITERAL_DISPLAYS,
    chosen_callables,
    chosen_callee,
    import_aliases,
    module_imports,
    parent_nodes,
    qualified_name,
    type_parameter_names,
)
from skill_roots import SKILL_CORE, skills_directory_holding
from suite_names import is_suite_name
from text_lines import LINE_BREAK, LINE_FEED, line_index, line_starts, text_lines
from tree_reader import TreeReader, TreeRefused

# Type variables, since an entry point compiles on the oldest grammar it refuses, which has no type parameters.
K = TypeVar("K")
T = TypeVar("T")

# Where Claude Code keeps the plugins it installs, under the home: each under its marketplace and version, so a plugin
# root lies PLUGIN_DEPTH folders down, as deep as locate searches any plugin folder.
PLUGIN_CACHE = Path(".claude") / "plugins" / "cache"
PLUGIN_DEPTH = 3
PLUGIN_SCOPE = "plugin"
SKILLS_FOLDER = "skills"
HELPER_SUFFIXES = frozenset({".sh", ".bash", ".ps1", ".py", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl", ".php"})
# The interpreters of the languages whose scripts are named by their suffix and never read, beside Node.
UNREAD_LANGUAGES = frozenset({"ruby", "perl", "php"})
CATEGORIES = ("main", "helper", "test", "doc", "data")
# Structure limits from Anthropic's skill authoring best practices
# (https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices): "Keep SKILL.md body under
# 500 lines for optimal performance", and "For reference files longer than 100 lines, include a table of contents".
# They are counted in lines, as published; size in bytes is reported as data, never flagged.
BODY_LINE_LIMIT = 500
DOC_TOC_LINE_LIMIT = 100
# Why a file the skill loads cannot be measured.
NOT_UTF8 = "not UTF-8 text"
SKILL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
USAGE = "usage: audit-skill [<plugin>:]<SkillName> [<plugin folder>]"
KNOWN_TOOLS = (
    "Agent",
    "AskUserQuestion",
    "Bash",
    "BashOutput",
    "Edit",
    "EnterWorktree",
    "ExitPlanMode",
    "ExitWorktree",
    "Glob",
    "Grep",
    "KillShell",
    "LS",
    "Monitor",
    "NotebookEdit",
    "NotebookRead",
    "PowerShell",
    "Read",
    "Skill",
    "SlashCommand",
    "Task",
    "TodoWrite",
    "WebFetch",
    "WebSearch",
    "Write",
)
# Tool names that are also English or technical words need a tool-use context to count.
CONTEXT_FREE_TOOLS = frozenset(
    {
        "AskUserQuestion",
        "BashOutput",
        "EnterWorktree",
        "ExitPlanMode",
        "ExitWorktree",
        "KillShell",
        "NotebookEdit",
        "NotebookRead",
        "SlashCommand",
        "TodoWrite",
        "WebFetch",
        "WebSearch",
    }
)
# Runtime-neutral prose names actions rather than tools. A matching verb in prose implies an allowed tool
# is needed, which keeps it out of UNUSED_ALLOWED, but never reports it as MISSING_ALLOWED.
IMPLIED_BY = {
    "Agent": re.compile(r"(?i)\b(?:subagents?|delegat(?:e|es|ed|ion))\b"),
    "AskUserQuestion": re.compile(r"(?i)\b(?:ask|asks|asking|question|questions)\b"),
    "Bash": re.compile(r"(?i)\b(?:run|runs|rerun|command|commands|script|scripts)\b"),
    "Edit": re.compile(r"(?i)\b(?:edit|edits|editing)\b"),
    "EnterWorktree": re.compile(r"(?i)\bworktrees?\b"),
    "Glob": re.compile(r"(?i)\b(?:glob|globs|list (?:the |every |all )?files)\b"),
    "Grep": re.compile(r"(?i)\b(?:search|searches|searching|grep)\b"),
    # Claude Code may run a command through PowerShell instead of Bash, so the same words imply either.
    "PowerShell": re.compile(r"(?i)\b(?:powershell|run|runs|rerun|command|commands|script|scripts)\b"),
    "Read": re.compile(r"(?i)\b(?:read|reads|reading)\b"),
    "Skill": re.compile(r"(?i)\b(?:invoke|invokes|invoking)\b"),
    "Write": re.compile(r"(?i)\b(?:write|writes|writing|create|creates)\b"),
}
# A prohibition names an action without needing its tool. A negator governs a later word in its clause when the word
# follows it directly ("do not read", "without reading") or opens an item of the list it heads ("do not import X,
# write Y, or read Z"). A clause ends at sentence punctuation, a dash, "but", or "instead"; a negator inside a
# subordinate clause ("If it is not, ask") reaches only that clause, which ends at a comma not followed by or/and/nor.
NEGATOR = re.compile(r"(?i)\b(?:not|never|without|cannot|\w+n't)\b")
CLAUSE_END = re.compile(r"(?i)[.;:!?](?=\s|$)|—|\s--\s|\b(?:but|instead)\b")
SUBORDINATOR = re.compile(
    r"(?i)\b(?:if|when|whenever|unless|once|because|since|while|although|though|until|after|before|where|whether)\b"
)
SUBORDINATE_END = re.compile(r"(?i),(?!\s*(?:or|and|nor)\b)")
GOVERNED_DIRECTLY = re.compile(r"(?i)(\s*)(?:to\s+)?")
GOVERNED_LIST_ITEM = re.compile(r"(?i),(\s*)(?:(?:or|and|nor)\s+)?|(?<=\s)(?:or|and|nor)\s+")
# What comes before the prompt a skill hands a subagent, on a line that names a subagent: "prompt ...:" and its blanks.
# The prompt is the code span, as markdown_sections' code_spans pairs whole backtick runs, or the double-quoted string,
# that starts right after it. Its verbs are the subagent's actions, not the skill's, so they neither use nor imply a
# tool.
SUBAGENT_PROMPT_LEAD = re.compile(
    r"(?i)(?<![^:`\"\n])(?:(?!\bprompts?\b)[^:`\"\n])*+\bprompts?\b[^:`\"\n]*+:(?=(?P<blanks>\s*))"
)
QUOTED_PROMPT = re.compile(r"\"[^\"\n]+\"")
# Wording that marks a skill as internal; such a skill should not sit in the model's skill list.
INTERNAL_WORDING = re.compile(r"(?i)\binternal\b|not intended for direct invocation|do not invoke")
# The end of a description's first sentence: a full stop, question, or exclamation mark before the next sentence's
# capital or the end, so an abbreviation such as "e.g." inside a sentence does not end it.
SENTENCE_END = re.compile(r"[.!?](?=\s+[A-Z]|\s*$)")
# A word that may be a tool's name, what a call of a tool or a mention of one has after the name, and what a code span
# opens with.
TOOL_WORD = re.compile(r"[\w-]+")
TOOL_CALLED = re.compile(r"\(|\s+(?:tools?|calls?|invocations?)\b")
SPAN_HEAD = re.compile(r"[^\s(]+")
MCP_TOOL = re.compile(r"\bmcp__[A-Za-z0-9_-]+")
SHELL_TOOLS = ("Bash", "PowerShell")
# Grant patterns that match every command, so they scope nothing.
UNSCOPED_PATTERNS = frozenset({"", "*", ":*"})
# How a command names a sibling skill's file. Claude Code normalizes no path in a shell grant, so a pattern that
# leaves the sibling's file open matches every script of that skill and every `..` path out of it.
SIBLING_PATH = "${CLAUDE_SKILL_DIR}/../"
# A trailing && or | joins a fence's command to the next line, which Claude Code checks as its own command.
COMMAND_JOIN = re.compile(r"(?<!\s)\s*+(?:&&|\|\||\||\\)\s*$")
# Shell expansion other than the values Claude Code fills in before the command runs. A command holding one is
# never pre-approved, so it prompts in both shells whatever allowed-tools grants.
SHELL_EXPANSION = re.compile(r"(?<!\\)\$(?!\{CLAUDE_SKILL_DIR\}|ARGUMENTS\b)(?:[A-Za-z_{(])")
# The module-level string a script declares when it starts code the target repository configures, and the script a
# fence command runs through the skill's directory.
REPOSITORY_CODE_DECLARATION = "RUNS_REPOSITORY_CODE"
SKILL_DIR_SCRIPT = re.compile(
    r"(?<![^\"'\s])(?:(?!\$\{CLAUDE_SKILL_DIR\}/)[^\"'\s])*+\$\{CLAUDE_SKILL_DIR\}/([^\"'\s]+\.py)"
)
# A command's words: a quoted string, or a run of other text up to a space or a quote.
COMMAND_WORD = re.compile(r"\"[^\"]*\"?|'[^']*'?|[^\s\"']+")
# The end of a script's name: its suffix, whichever of HELPER_SUFFIXES it is.
SCRIPT_SUFFIX = rf"\.(?:{'|'.join(sorted(suffix[1:] for suffix in HELPER_SUFFIXES))})"
# A script's path, as a command or a grant names the file it runs.
SCRIPT_FILE = re.compile(rf"(?<![^\s;&|<>()*`])[^\s;&|<>()*`]+{SCRIPT_SUFFIX}", re.IGNORECASE)
# The programs a grant may name by a subcommand, which must follow the program directly.
SUBCOMMAND_PROGRAMS = frozenset({"git", "gh"})
# The programs that read or list files, which a skill's own tools do instead.
SHELL_FILE_COMMANDS = ("cat", "head", "tail", "find", "grep", "rg", "sed", "awk", "wc", "ls")
# The fence labels scan reads as Bash, through the one Bash grammar: the POSIX shells', but not `console`, whose
# fence is a session's prompts and the output between them rather than a script.
BASH_FENCES = FENCE_LANGUAGES["shell"] - {"console"}
# The labels of every other shell's fence, whose lines a model runs through its Bash or PowerShell tool, where cat,
# grep, find, and ls, or their aliases, still read files: console's, fish's, cmd's, and PowerShell's. scan reads the
# first word of each line such a fence runs, after its blanks and prompt: a session's, as session_commands reads
# it, and otherwise any `$ ` or `> `.
FIRST_WORD_FENCES = (
    FENCE_LANGUAGES["shell"] | FENCE_LANGUAGES["fish"] | FENCE_LANGUAGES["cmd"] | FENCE_LANGUAGES["powershell"]
) - BASH_FENCES
# Where a command line read by its first word stops naming the command's own words: a redirection, a pipe, or the
# next command, in a POSIX shell's, fish's, cmd's, and PowerShell's own syntax.
COMMAND_END = re.compile(r"[>|;&]")
# The labels of a fence whose shell joins a line a backslash continues to the next: the POSIX shells', console's, and
# fish's. PowerShell continues a line with a backtick and cmd with a caret, which the grant checks do not join.
BACKSLASH_FENCES = FENCE_LANGUAGES["shell"] | FENCE_LANGUAGES["fish"]
# What fence_kind calls a fence no table names, and the cue scan places on its opening line.
UNKNOWN_FENCE = "unknown"
# The suffixes of a script read as Bash, which scan reads when it is given one, as the status reader reads one.
BASH_SUFFIXES = frozenset({".sh", ".bash"})
SHELL_FILE_COMMAND = rf"(?:{'|'.join(SHELL_FILE_COMMANDS)})"
# Word edges that also treat hyphens as part of a word, so "rev-parse" is not "parse".
WORD_START = r"(?<![\w-])"
WORD_END = r"(?![\w-])"
# An interpreter named as a command word, quoted or not, with or without a folder: the PYTHON template token, which a
# deployment renders as python or python3; python with any version or .exe; py, the Windows launcher; node; and
# PowerShell. inline_code reads the options after it.
INTERPRETER = re.compile(
    r"[\"']?(?:(?<![\w.:~/\\-])(?:(?<![{}$])|[\w./\\-]*+[:~])[\w.:~/\\-]*[/\\]|(?<![\w.{}$/\\-]))"
    r"(\{\{PYTHON\}\}|python(?:\d+(?:\.\d+)*)?|py|node|pwsh|powershell)(?:\.exe)?[\"']?(?=\s|$|[`|;&)])",
    re.IGNORECASE,
)
# The words after a command's program up to the end of the command: a quoted string, a run of other text, or the
# operator, backtick, or parenthesis that ends it.
INTERPRETER_WORD = re.compile(r"[|;&`)]|\"[^\"]*\"?|'[^']*'?|[^\s\"'|;&`)]+")
# Python's options that take a value, as the next word when written alone, and the Windows launcher's version
# selectors, such as -3 or -3.11-64, which come before Python's own options.
PYTHON_VALUE_OPTIONS = frozenset({"X", "W"})
PYTHON_LONG_VALUE_OPTIONS = frozenset({"--check-hash-based-pycs"})
# Python's options that take no value and still run the script after them, alone or in a group such as -Bu. -h and
# -V print and exit, and -c and -m run code or a module, so none of them is here; script_index reads an option outside
# these tables as running no script.
PYTHON_FLAG_OPTIONS = frozenset("bBdEiIOPqRsSuvx")
LAUNCHER_VERSION = re.compile(r"-(?:\d[\w.-]*|V:\S+)")
# Node's options that run code from the command line, and those that take the next word as a value. Node has more of the
# second kind, and each reader says what it does with one that is not here. An option whose value may be a script file
# belongs here, since node_inline_code would read that file as the script Node runs.
NODE_INLINE_OPTIONS = frozenset({"--eval", "--print"})
NODE_VALUE_OPTIONS = frozenset(
    {
        "-C",
        "-r",
        "--allow-fs-read",
        "--allow-fs-write",
        "--bench-reporter",
        "--conditions",
        "--env-file",
        "--env-file-if-exists",
        "--experimental-loader",
        "--import",
        "--input-type",
        "--loader",
        "--require",
        "--test-coverage-exclude",
        "--test-coverage-include",
        "--test-global-setup",
        "--test-reporter",
    }
)
CUES = (
    ("wide-glob", re.compile(r"\*\*/\*|\*\*[\\/]")),
    (
        "loop",
        re.compile(
            rf"(?i){WORD_START}(?:for each|for every|loops?|iterates?|iterating|repeat for|per[- ](?:file|item))"
            rf"{WORD_END}"
        ),
    ),
    (
        "read-then-search",
        re.compile(rf"(?i){WORD_START}read{WORD_END}.{{0,80}}{WORD_START}(?:search|grep|look for){WORD_END}"),
    ),
    (
        "generated-code",
        re.compile(
            rf"(?i)<<-?\s*['\"]?(?a:[A-Z_]+)['\"]?|"
            rf"{WORD_START}(?:write|writes|generate|generates|compose)"
            rf"{WORD_END}.{{0,40}}{WORD_START}(?:script|code|glue|program|one-liner){WORD_END}"
        ),
    ),
    (
        "per-item-command",
        re.compile(
            rf"(?i){WORD_START}(?:for each|for every|once per){WORD_END}.{{0,60}}{WORD_START}(?:run|runs|rerun)"
            rf"{WORD_END}|{WORD_START}(?:run|runs|rerun){WORD_END}.{{0,60}}{WORD_START}"
            rf"(?:for each|for every|once per){WORD_END}"
        ),
    ),
    (
        "relayed-output",
        re.compile(
            rf"(?i){WORD_START}(?:show|print|relay|display|present|pass on){WORD_END}.{{0,60}}"
            rf"(?:as-is|verbatim|exactly as (?:given|printed|shown)|unchanged){WORD_END}"
        ),
    ),
    (
        "rule-based-work",
        re.compile(
            rf"(?i){WORD_START}(?:parse|parses|parsing|normali[sz]e|normali[sz]es|extract|extracts|tally|dedupe|"
            rf"deduplicate|sort|sorts|compute|computes|calculate|calculates|convert|converts|reformat){WORD_END}"
        ),
    ),
)
# Deterministic work a script should print or take, which the prose leaves to the agent. A code span names a printed
# value when it is not a flag; a status span starts with an upper-case name; an instruction opens its line, item, or
# sentence, or follows "then" or "and". A list item's marker and the space and the tab around it are read as
# markdown_sections reads them.
VALUE_SPAN = r"`(?!--)[^`\n]+`"
STATUS_SPAN = r"`(?a:[A-Z][A-Z0-9_]++)[^`\n]*`"
FLAG_SPAN = r"`--[\w-]++[^`\n]*`"
INSTRUCTION = rf"(?:^[ \t]*+(?:{LIST_MARKER}[ \t]*+)?|[.:;]\s+|,\s+(?=print\b)|\b(?:then|and)\s+)"
# The cue patterns that find a code span by single backticks, VALUE_SPAN, STATUS_SPAN, and FLAG_SPAN among the cue
# table's fragments: each match is a candidate scan prints as a CUE for the agent to judge in its context, never a
# finding or a fact scan acts on, so they read no Markdown structure for a reader. Every span whose text the audit acts
# on, a subagent's prompt, type, or relayed setting, or a stated line, is read by markdown_sections' code_spans; a
# literal model or effort is read as its word, whether a span quotes it or not.
PLATFORM_ALLOWED = {
    "pathlib.PureWindowsPath": "reads the file name of a program an audited skill's text names, whose path may be "
    "written with either slash, on every platform alike"
}
LANGUAGE_READER_ALLOWED = {
    "line_references": "reads the spans of one line, as commands, a line parse_fences reads outside every code block",
    "without_subagent_prompts": (
        "blanks a subagent's prompt by its span's columns on one line parse_fences reads outside every code block"
    ),
    "negated_ranges": (
        "masks one line's spans by their columns, so a dot in one ends no clause, on a line parse_fences reads "
        "outside every code block"
    ),
    "generated_code": "reads each span of one line the scan reads outside every code block as code",
    "scan": "reads a shell command in a span of each line parse_fences reads outside every code block",
    "stated_lines": (
        "reads a status word in a span by its column, on each line parse_fences reads outside every code block"
    ),
    "line_agents": "reads the agent names in the spans of one line prose_lines reads outside every code block",
    "typed_agents": (
        "reads a span by its column beside a type word, on one line prose_lines reads outside every code block"
    ),
    "stated_settings": (
        "pairs each span with the sentence it starts in by its column, on each line prose_lines reads outside "
        "every code block"
    ),
    "SUBAGENT_PREDICATE": (
        'lets a predicate\'s word stand in a code span, as "is the `general-purpose` subagent", on a prose line '
        "starts_subagent reads outside every code block; it places a mention and reads no span's content"
    ),
    "STATUS_DESCRIPTION": (
        "reads the status line a list item opens with, a span on a prose line starts_subagent reads outside every code "
        "block, to place a mention; it reads no span's content"
    ),
    "PROSE_CUES": "the hand-drafted cue's candidate, which the agent judges in context, never a code span acted on",
    "DECOMPOSED_VALUE": "a decomposed-value cue's candidate, judged by the agent in context, never a span acted on",
    "VALUE_PART": "a part of a decomposed-value cue's candidate, judged by the agent, never a span acted on",
}
# locate's name is "" when the user named no skill, as SKILL.md's "<SKILL_NAME>" renders then, and locate prints STOP
# with the usage for it and searches nothing, given empty or left out alike.
OPTION_DEFAULT_ALLOWED = {
    "name": "an empty name and no name both mean the user named no skill: locate prints STOP with the usage and "
    "searches nothing",
}
PROSE_CUES = (
    # A flag chosen per printed line or value: "`--pull <pr>` for each `missing`", "one `--run` per `RUN` line",
    # "for a `SYNTHESIZED` line, `--synthesized`", "pass ... every `doc` path".
    (
        "assembled-arguments",
        re.compile(
            rf"(?i){FLAG_SPAN}[^.;]{{0,40}}?\b(?:for each|for every|per|when|for an?)\s+(?:\w+\s+){{0,3}}?{VALUE_SPAN}|"
            rf"\b(?:for each|for every|per|for an?)\s+{VALUE_SPAN}[^.;]{{0,60}}?{FLAG_SPAN}|"
            rf"\bpass(?:ing)?\b[^.;]{{0,60}}\b(?:every|each)\s+(?:\w+\s+)?{VALUE_SPAN}"
        ),
    ),
    # Output split, grouped, or sorted by a fixed rule: a file list split between readers, items prepared in groups,
    # a list item keyed on a message's text, or a printed line renamed to another status.
    (
        "parsed-output",
        re.compile(
            r"(?i)\bsplit(?:s|ting)?\s+(?:its|the|their|each)\s+(?:[\w-]+\s+)?(?:list|lines?|output|label)\s+"
            r"(?:by|between|into)\b|\bin (?:groups|batches) of up to\b|"
            rf"(?-i:^[ \t]*{LIST_MARKER}[ \t]+\*\*`[a-z][^`\s]*+\s[^`]*`)|"
            rf"\breport (?:it|them|that|this) as {STATUS_SPAN}"
        ),
    ),
    # A count, a summary, or a last-seen value carried from one step to a later one.
    (
        "carried-state",
        re.compile(
            r"(?i)\b(?:the last|the latest|the most recent)\b[^.;]{0,40}\bfor each\b|\bhow many\b|"
            r"\bper\b[^.;]{0,40}\bprinted\b|\b(?:keep|kept|keeping) (?:a |the )?(?:count|tally|running total)\b"
        ),
    ),
    # The regenerations, gates, or follow-ups a change owes, decided by listing the rules.
    (
        "owed-by-rules",
        re.compile(
            r"(?i)\b(?:after|when|whenever)\s+(?:any |a |an |the )?(?:[\w'-]+ ){0,5}?changes?"
            r"(?: to\b|,| touch(?:es)?\b)[^.;]{0,160}?\b(?:run|rerun|regenerate|rewrite|update)\b|"
            r"\bthe change touched\b|\bgo(?:es)? into the\b[^.;]{0,30}\bmilestone\b"
        ),
    ),
    # A file or a message the agent writes from a template or from printed lines by hand.
    (
        "hand-drafted",
        re.compile(
            rf"(?i){INSTRUCTION}(?:write|draft|compose|fill|build)\b[^.;]{{0,80}}\bfrom the\b[^.;]{{0,40}}\btemplate\b|"
            rf"\b(?:copy|paste|cite|include|quote|put)\b[^.;]{{0,40}}{STATUS_SPAN}(?:,\s*{STATUS_SPAN})+,?\s*(?:and|or)\s*"
            rf"{STATUS_SPAN}\s+lines?|"
            rf"{INSTRUCTION}(?:print|stop with|finish with|end with|reply with)\s+`(?:[^`<]|<>)*+<[^`>]++>[^`]*`"
        ),
    ),
)
# A printed value split into its parts by hand: a span holding a space, a colon, and then two spans that are its parts,
# as "the label `v2 F002`: review version `2` and finding `F002`".
DECOMPOSED_VALUE = re.compile(r"`([^`\s]*+\s[^`\n]*+)`:\s([^.]*)")
VALUE_PART = re.compile(r"`([^`\s<-][^`\s]*)`")
# Inside code (fences and script files) only these cues apply; the rest describe prose.
CODE_CUES = frozenset({"wide-glob", "generated-code"})
# Cues scan names by a test of its own rather than by a pattern of CUES or PROSE_CUES.
SHELL_FILE_CUE = "shell-file-command"
UNKNOWN_FENCE_CUE = "unknown-fence"
AGENT_CUE = "agent"
SUBAGENT_REPLY_CUE = "subagent-reply"
# Cues on the shape of a runtime prompt sample rather than on a skill's own lines.
AFTER_REPLY_CUE = "after-reply"
UNTRUSTED_AFTER_CONTRACT_CUE = "untrusted-after-contract"
EMPHASIS_CUE = "emphasis"
SAMPLE_CUES = (AFTER_REPLY_CUE, UNTRUSTED_AFTER_CONTRACT_CUE, EMPHASIS_CUE)
CUE_NAMES = frozenset(
    {
        *(name for name, _ in CUES),
        *(name for name, _ in PROSE_CUES),
        SHELL_FILE_CUE,
        UNKNOWN_FENCE_CUE,
        AGENT_CUE,
        SUBAGENT_REPLY_CUE,
        *SAMPLE_CUES,
    }
)
# The lines the audit judges, which with the cues are the checks references/provenance.json names the guidance of;
# every other line a command prints is a measurement or a location, which rests on no guidance.
CHECK_LINES = frozenset(
    {
        "AGENT_HOOK",
        "AGENT_UNDECLARED",
        "AGENT_UNDEFINED",
        "BASH_UNREADABLE",
        "BODY_OVER_500_LINES",
        "DESCRIPTION",
        "DOC_NO_TOC",
        "DUPLICATE_BLOCK",
        "EXIT_MISMATCH",
        "EXIT_UNREAD",
        "EXPANDS",
        "GRANTED_REPOSITORY_CODE",
        "HIDDEN_ALLOWED",
        "IDLE_ALLOWED",
        "INLINED_HELPER",
        "INTERNAL_LISTED",
        "INVOCATION",
        "MISSING_ALLOWED",
        "MODEL",
        "NESTED_REFERENCE",
        "NO_TRIGGER_SCENARIO",
        "NO_SCRIPT_ALLOWED",
        "OPEN_PATH_ALLOWED",
        "OUTSIDE_MISSING",
        "OUTSIDE_READ",
        "PINNED_SUBAGENT",
        "PLUGIN_HOOK",
        "REPLY_BOUNDED",
        "RUNTIME_PROMPT",
        "RUNTIME_PROMPT_UNSAMPLED",
        "RUNTIME_OVERCLAIMED",
        "SCRIPT_MISSING",
        "SIBLING_FOLDER_ALLOWED",
        "UNEXPLAINED",
        "UNGRANTED",
        "UNGUARDED_SUBAGENT",
        "UNPAIRED_ALLOWED",
        "UNPRINTED",
        "UNSCOPED_ALLOWED",
        "UNUSED_ALLOWED",
    }
)
CHECKS = CHECK_LINES | CUE_NAMES
# A status word: the upper-case name a printed line starts with, such as FAILED or SKILL_FILE, of at least three
# characters, so a word such as ID names no line.
STATUS_WORD = r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*"
STATUS_WORD_LENGTH = 3
ANY_STATUS_WORD = re.compile(rf"(?<![\w-])({STATUS_WORD})(?![\w-])")
LINE_WORD = re.compile(rf"(?:^|\n)({STATUS_WORD})(?= |=|$)")
# A word's start that a non-word character follows anywhere in a text, as CONFIG_ in `CONFIG_${kind}`.
OPEN_WORD_PREFIX = re.compile(rf"(?<![\w-])({STATUS_WORD}_)(?=[^\w]|$)")
LOWER_VALUE = re.compile(r"[a-z][a-z0-9_]*")
SPAN_STATUS = re.compile(rf"({STATUS_WORD})(?=$|\s)")
# A prose line about output, whose code spans name lines a script prints, and the words that introduce an example of
# another program's line, such as a subagent's reply.
OUTPUT_WORDS = re.compile(
    r"(?i)(?<![\w-])(?:prints?|printed|printing|lines?|outputs?|reports?|ends? with|exits?)(?![\w-])"
)
EXAMPLE_LEAD = re.compile(r"(?i)\b(?:such as|e\.g\.)\s*$")
EXIT_STATED = re.compile(
    r"(?i)\bexit(?:s|ing)?\s+(?:with\s+)?(?:(?:code|status)\s+)?(\d+)\b|\bexit (?:code|status) (?:of )?(\d+)\b"
)
# A PowerShell command that prints a status word it is given first: its name in any case, as PowerShell reads command
# names, and the status word as written, since a status word is upper case.
SHELL_PRINT = re.compile(
    rf"\b(?i:echo|printf|Write-Output|Write-Host)\s+(?:-\w+\s+)*[\"']?({STATUS_WORD})(?=[\s\"'=]|$)"
)
# A PowerShell exit in a line of a script's statements, as powershell_views gives them, comments blanked and strings
# masked: its keyword in any case, as PowerShell reads its keywords, where a statement starts, at the line's start or
# after `;`, `{`, `}`, `=`, `$(`, `@(`, `&&`, or `||` (its `lead`, empty at the line's start), so neither an argument
# such as `Write-Output exit 3`, nor part of a variable, a member, or a command's name, such as `$exit`, `$p.ExitCode`,
# `Stop-Exit`, or `Exit-PSSession`, nor a hashtable's key, as `@{ exit = 3 }`; and the `code` it takes after any blank,
# a no-break space or a vertical tab included, up to a blank or the end of its statement, empty when it takes none.
POWERSHELL_EXIT = re.compile(r"(?i)(?P<lead>^|[;{}=]|[$@]\(|&&|\|\|)\s*exit(?![\w-])(?!\s*=)\s*(?P<code>[^\s;}#)|]*)")
# A PowerShell call that ends the process with a code, anywhere in a line of a script's statements: .NET's
# `[Environment]::Exit`, under the System namespace or not, or the host's `SetShouldExit`, in any case, and the `code`
# it takes, up to the first closing parenthesis.
POWERSHELL_EXIT_CALL = re.compile(
    r"(?i)(?:\[\s*(?:System\s*\.\s*)?Environment\s*\]\s*::\s*Exit|\$host\s*\.\s*SetShouldExit)\s*\((?P<code>[^)]*)"
)
# The quotes that open and close a PowerShell string, straight or curly, each kind closing what the same kind opens:
# a double quote's string expands what it holds, and a single quote's does not.
POWERSHELL_DOUBLE_QUOTES = '"\u201c\u201d\u201e'
POWERSHELL_SINGLE_QUOTES = "'\u2018\u2019\u201a\u201b"
# What a PowerShell token may start after, so a `#` or a `<#` there starts a comment: a line break, a space or a tab,
# and the characters that end a token by themselves.
POWERSHELL_WORD_BREAKS = " \t\r\n;{}()|&,"
# The exit keyword anywhere, as a word, which a subexpression of an expanding string may run.
POWERSHELL_EXIT_WORD = re.compile(r"(?i)(?<![\w$-])exit(?![\w-])")
# Invoke-Expression, by its name or its alias, and [scriptblock]::Create, under its namespace or not, each of which
# runs a string as a script, and its argument up to its statement's end.
POWERSHELL_INVOKED = re.compile(
    r"(?i)(?:(?<![\w$-])(?:invoke-expression|iex)(?![\w-])"
    r"|\[(?:system\.management\.automation\.)?scriptblock\]::create(?!\w))[^;|}\r\n]*"
)
# What ends a PowerShell script with a terminating error, which pwsh exits 1 for where nothing catches it, in a line
# of a script's statements: an assignment to $ErrorActionPreference, under any scope and in braces or not, after which
# a command that fails raises one, the value read from where it ends; a parameter -ErrorAction, by its alias -ea or a
# prefix of its name from -ErrorA, which raises one where its command fails, its value read from where it ends; the
# throw keyword where a statement starts, as POWERSHELL_EXIT reads exit, or after the `$(` or `@(` of a
# subexpression, which runs it as a statement (after `&&`, `||`, a pipe, a return, or in bare parentheses, a pipeline
# follows, where pwsh looks throw up as a command, fails without ending the script, and runs on); and a call of
# ThrowTerminatingError, which ends the script where the script calls it, but inside an advanced function ends only
# its statement, after which pwsh runs on, and is read there as ending the script all the same. A bare throw after
# `??` or in a ternary's `?` or `:` branch is not read: pwsh refuses the script before it runs, as a ParserError ("You
# must provide a value expression following the '??' operator"), so the reader reads its text, not the parse failure's
# exit 1. The form that runs there, `?? $(throw 'x')`, is read through its `$(`.
POWERSHELL_PREFERENCE = re.compile(r"(?i)\$\{?(?:(?:global|script|local|private):)?erroractionpreference\}?\s*=")
POWERSHELL_ERROR_ACTION = re.compile(r"(?i)(?<![^\s(])-(?P<name>ea|errora(?a:[a-z]*))(?![\w-]):?")
POWERSHELL_THROW = re.compile(r"(?i)(?P<lead>^|[;{}=]|[$@]\()\s*throw(?![\w-])(?!\s*=)")
POWERSHELL_THROW_CALL = re.compile(r"(?i)\.\s*ThrowTerminatingError\s*\(")
# The ErrorAction values under which an error ends no script, by name and by number, in case-folded text, and the
# enum member a value may name one by.
POWERSHELL_CONTINUING = frozenset({"continue", "silentlycontinue", "ignore", "2", "0", "4"})
POWERSHELL_PREFERENCE_MEMBER = re.compile(
    r"(?i)\[\s*(?:system\s*\.\s*management\s*\.\s*automation\s*\.\s*)?actionpreference\s*\]\s*::\s*(\w+)"
)
# What the statements view of a PowerShell script masks an expanding string's text with, and a verbatim one's.
POWERSHELL_EXPANDING = "~"
POWERSHELL_VERBATIM = "_"
# A PowerShell here-string's opening, `@"` or `@'` and the blanks before its line's end, by its quote.
POWERSHELL_HERE_STRING = re.compile(r"@([\"\u201c\u201d\u201e'\u2018\u2019\u201a\u201b])[ \t]*(?=\r\n|\r|\n)")
# The Bash builtins that print their words, and the option words each may take first, as `-n` or `-e`.
BASH_PRINTS = frozenset({"echo", "printf"})
# The programs a Bash script may end on whose status the script's end settles at 0: the builtins that print a line,
# and true and the null command. Any other ends the script with a status only running settles.
SETTLED_ENDS = BASH_PRINTS | {"true", ":"}
# The keys bash_syntax's option_changes gives the option that ends a script at the first command that fails.
ERREXIT_KEYS = frozenset({"set -e", "set -o errexit"})
PRINT_OPTION = re.compile(r"-\w+")
# A status word a printed word starts with, followed by a blank, a quote, `=`, or the word's end.
PRINTED_STATUS = re.compile(rf"({STATUS_WORD})(?=[\s\"'=]|$)")
STATUS_SCRIPT_SUFFIXES = frozenset({".py", ".sh", ".bash", ".ps1"})
SKILL_DIR_PREFIX = "${CLAUDE_SKILL_DIR}/"
# The calls that print a line or add one to the lines a command prints. Those that exit with a code are
# ejryan89-skill-core's exit_calls, which validation's exit tables read too.
PRINTING_CALLS = frozenset({"print", "write", "append", "insert", "extend", "emit", "echo"})
# The calls that read an object's attribute given its name, through which a call may reach an exit or a print.
GETATTR_CALLS = frozenset({"getattr", "builtins.getattr"})
# The prints a reference may stand for, by the dotted name its imports resolve it to: a reference to one that leaves
# the reader's sight may print whatever a call of it is given.
PRINT_REFERENCES = frozenset({"print", "builtins.print", "sys.stdout.write", "sys.stderr.write"})
# The calls that take a function or an exception class to compare it, never to run it.
MATCHING_CALLS = frozenset({"isinstance", "issubclass", "raises", "assertRaises", "assertRaisesRegex", "suppress"})
# ejryan89-skill-core's console.run_main, by the dotted name a script's imports resolve it to, which exits with what
# the function a call gives it returns.
RUN_MAIN = f"{run_main.__module__}.{run_main.__name__}"
# The last names an exit call may be called by, so a chosen object's attribute by any other name is no exit call.
EXIT_CALL_NAMES = frozenset(name.rpartition(".")[2] for name in exit_calls.EXIT_CALLS)
# What every entry point gets from ejryan89-skill-core's run_main, a FAILED line and exits 1 and 130, and from argparse,
# 2.
RUN_MAIN_CODES = frozenset({1, 130})
USAGE_CODE = 2
# What every Python script may exit with: an exception it does not catch ends it with 1, as pwsh ends a PowerShell
# script a terminating error ends under -File and -Command ("-File | -f" and "-Command | -c" in
# https://learn.microsoft.com/powershell/module/microsoft.powershell.core/about/about_pwsh).
UNCAUGHT_CODE = 1
# What the exit reader reads a reference to as an exit wherever the reference leaves its sight: an exit call, and
# run_main, which exits with what the function it is given returns.
EXIT_REFERENCES = exit_calls.EXIT_CALLS | {RUN_MAIN}
# The os calls that run a program in the process's place, which then exits with that program's codes, read nowhere.
OS_EXEC_CALLS = frozenset(
    f"os.{name}" for name in ("execl", "execle", "execlp", "execlpe", "execv", "execve", "execvp", "execvpe")
)
# The name of the method argparse's ArgumentParser exits by, with the code it is given, which a call on any receiver
# the reader does not settle may be.
EXIT_METHOD = "exit"
# The calls that load a module or run a script by the name they are given, as importlib's import_module, Python's
# `__import__`, and runpy's run_module and run_path do.
DYNAMIC_LOADS = frozenset({"import_module", "__import__", "run_module", "run_path"})
# The modules that hold an exit call, as exit_calls' EXIT_CALLS names them, any attribute of which a script may call
# through the module as a value.
EXIT_MODULES = frozenset(module for module, _, _ in (name.rpartition(".") for name in exit_calls.EXIT_CALLS) if module)
# The attributes Python gives every function and class that hold data, which reading runs nothing.
DATA_ATTRIBUTES = frozenset({"__name__", "__qualname__", "__module__", "__doc__"})
# Lines that bound what a subagent sends back; without one, every reply lands in the orchestrator's context.
REPLY_BOUND = re.compile(r"(?i)\breply (?:with|only)\b|\brespond only\b|\breturn only\b|\bfinal (?:message|reply)\b")
DELEGATION = re.compile(r"(?i)\bsubagents?\b")
# A subagent, or the tool that starts one, is named as the doer of a task wherever a sentence gives it one, whatever
# verb does: "start a subagent", "Have a subagent review it", "Send each file to a subagent", "A subagent reviews each
# file", "reviewed by a subagent". It is named as no doer in the positions below, each of which says something about a
# subagent rather than gives one a task, and under a negation, which NEGATOR reaches.
# The subagent owns something, modifies a compound noun, or is described by the start event's participle after it:
# "each subagent's name", "a subagent call", "an `Agent` grant", "every subagent started later".
SUBAGENT_MODIFIER = re.compile(
    r"(?i)`?(?:['\u2019]s?(?!\w)|-(?=\w)|\s+(?:types?|calls?|invocations?|definitions?|grants?|started|spawned|launched|dispatched|invoked)\b)"
)
# The subject of a relative clause whose preposition is left at its end, "each model a subagent starts on,", which
# says what the model is.
SUBAGENT_STRANDED = re.compile(r"(?i)\s+\w+s\s+(?:on|at|with|in|for|from|to|by|under|through)(?=\s*(?:[,.;:)]|\Z))")
# An item of a list of nouns, "its hooks, subagents, and rules pages", which names what something holds: the mention
# follows a bare item and its comma, and a comma and a conjunction follow it.
LISTED_NOUN_BEFORE = re.compile(r"[\w`],\s+\Z")
LISTED_NOUN_AFTER = re.compile(r"(?i),\s+(?:and|or)\s")
# The subject of a form of "be", "A subagent on haiku is cheaper", which says what a subagent is: the mention, any one
# prepositional phrase after it, then the verb.
SUBAGENT_SUBJECT_OF_BE = re.compile(
    r"(?i)(?:\s+(?:on|at|with|of|in|for|from)\s+(?:(?:a|an|the)\s+)?[\w`-]+)?\s+(?:is|are|was|were)(?![\w-])"
)
# A stretch of a sentence a comma bounds, and one that opens a list item with "or" or "nor", for a negation's reach;
# "and" opens a new instruction.
COMMA = re.compile(r",")
LIST_ITEM_OPENING = re.compile(r"(?i),(?=\s*(?:or|nor)\s)")
# The word quoted as itself, as in prose that names the word "subagent".
QUOTED_WORD = re.compile(r"[\"'\u201c\u2018]\Z")
# The predicate of a form of "be": "an agent is a Claude Code subagent" says what something is.
SUBAGENT_PREDICATE = re.compile(
    r"(?i)(?<![\w-])(?:is|are|was|were|be|been|being)\s+(?:(?:a|an|the|one|any)\s+)?(?:[\w`./*-]+\s+){0,3}\Z"
)
# The agent of a passive, "reviewed by a subagent", is the doer, whatever comes before it.
SUBAGENT_PASSIVE_AGENT = re.compile(
    r"(?i)(?<![\w-])by\s+(?:(?:a|an|the|one|each|every|its|their)\s+)?(?:[\w-]+\s+){0,2}\Z"
)
# The object of a relative clause's own verb, "work that starts subagents", which says what the work does.
SUBAGENT_RELATIVE = re.compile(
    r"(?i)(?<![\w-])(?:that|which|who)\s+(?:(?:later|then|also|only|first|\w+ly)\s+)?\w+(?:s|ed)(?![\w-])"
)
# A status line's description, "- `UNGUARDED_SUBAGENT`: the line starts ..." or "- Each `RUNTIME_PROMPT <file>`: ...",
# a list item that opens with the line it describes, which says what a check reports.
STATUS_DESCRIPTION = re.compile(rf"\A\s*(?:(?:[-*+]|\d+[.)])\s+)?(?:Each\s+)?`{STATUS_WORD}(?:\s[^`]*)?`[:,]")
# "at once", an adverb, where "once" opens no subordinate clause.
AT_ONCE = re.compile(r"(?i)at\s+once\Z")
# Where a sentence of a prose line starts, as sentences splits one.
SENTENCE_START = re.compile(r"(?<=[.!?;])\s+(?=[A-Z`*(])")
# Where a clause starts within a sentence, for a relative clause's reach.
CLAUSE_START = re.compile(r"[,;:\u2014]")
# A subagent told to read a prompt file, or to read and follow the file any placeholder names, such as a brief a script
# prints: the real prompt is written at runtime and the audit cannot see it. A stated limit, since no skill here writes
# either: a placeholder in backticks, as in read `<brief>`, and "then follow it" for "and follow it" are not matched.
# Read from the first `read <` after the last `>`, and only where a `>` closes it.
RUNTIME_PROMPT = re.compile(
    r"(?i)(?<![^>])(?:(?!\bread <)[^>])*+\bread <(?=[^>]*+>)(?:[^>]*\bprompt\b|[^>]++>,?\s+and follow it\b)"
)
SCRIPT_PATH = re.compile(rf"(?<![\w./{{}}$-])[\w./{{}}$-]*scripts/[\w.-]+{SCRIPT_SUFFIX}(?![\w-])")
# Where a runtime prompt's output contract starts, a block the prompt marks as untrusted data, and an emphatic word
# in capitals; a word of a status value such as MUST_FIX or NOT_FOUND is not emphasis.
OUTPUT_CONTRACT = re.compile(r"(?i)^\s*(?:output contract\b|write (?:exactly )?one\b.*\b(?:object|file|line)\b)")
UNTRUSTED_DATA = re.compile(r"(?i)\buntrusted\b")
EMPHASIS = re.compile(
    r"(?<![\w-])(?:MUST|NEVER|ALWAYS|NOT|CRITICAL|IMPORTANT|ONLY|AUTHORITATIVE|REQUIRED|EXACTLY|WARNING)(?![\w-])"
)
# Where a skill source tree keeps the rendered samples of its runtime prompts, one folder per skill.
RUNTIME_PROMPT_SAMPLES = Path("docs") / "runtime-prompts"
# Where a skill source tree keeps the scenarios that judge each skill, one folder per skill.
TRIGGER_SCENARIOS = Path("tests") / "fixtures" / "skill-evals"
# A file of the source tree a rendered sample names, which the renderer wrote as <source> and the path below it.
SAMPLE_SOURCE_PATH = re.compile(r"<source>[\\/]([^\s\"'`<>]+)")
# A relative Markdown path that leaves the skill folder, such as `../shared.md`. With a ${CLAUDE_SKILL_DIR}
# prefix it resolves against the skill folder instead of the file that names it.
# Where agent definitions sit beside a skills folder, and the subagent types a session has without one: the built-in
# subagents of the sub-agents page (https://code.claude.com/docs/en/sub-agents), Explore, Plan, and the general-purpose
# agent, which has every tool, and the helper agents its "Other" table lists, claude, statusline-setup,
# claude-code-guide, and web-fetch. A definition of one of those names overrides the built-in type, so a type is
# built in only where no definition provides it. A type a delegation line names: "of type `x`", "`x` type",
# "`x` subagent", or subagent_type x.
AGENTS_FOLDER = "agents"
BUILTIN_AGENTS = frozenset(
    {"general-purpose", "Explore", "Plan", "claude", "statusline-setup", "claude-code-guide", "web-fetch"}
)
# A plugin's agent is named under the plugin, as <plugin>:<agent>.
AGENT_NAME = r"[A-Za-z][A-Za-z0-9-]*(?::[A-Za-z][A-Za-z0-9-]*)?"
# A type is a code span, as markdown_sections' code_spans reads one by whole backtick runs, whose whole text is an
# agent's name, after "type" or before "type", "subagent", or "agent"; or the name after subagent_type.
AGENT_NAME_WHOLE = re.compile(AGENT_NAME)
TYPE_BEFORE = re.compile(r"\btype\s+$")
TYPE_AFTER = re.compile(r"\s+(?:type|subagent|agent)s?\b")
SUBAGENT_TYPE = re.compile(rf"\bsubagent_type\b\W{{0,4}}({AGENT_NAME})")
GENERAL_PURPOSE = re.compile(r"(?i)(?<![\w-])general-purpose(?![\w-])")
# A key of a hooks value's line, after any sequence item's dash, and a block scalar's header.
HOOK_KEY = re.compile(r"^(-\s++)?([A-Za-z][\w-]*+)\s*+:(?:\s++(.*))?$")
BLOCK_SCALAR = re.compile(r"[|>][+-]?")
# A subagent's model or effort. A sentence that gives a subagent a task (starts_subagent) names a literal one as
# "on haiku" or "at low effort", or relays a printed line's value as a code span whose status word holds MODEL or
# EFFORT. A data file sets one under a key SETTING_KEYS names, to a model alias or ID or an effort level.
LITERAL_MODEL = re.compile(r"(?i)\bon\s+(?:the\s+)?`?(haiku|sonnet|opus|fable)`?(?![\w-])")
LITERAL_EFFORT = re.compile(
    r"(?i)\bat\s+(?:an?\s+)?`?(minimal|low|medium|high|xhigh|max)`?\s+(?:reasoning\s+)?effort\b"
)
SETTING_WORDS = ("model", "effort")
SETTING_KEYS = {
    "model": "model",
    "effort": "effort",
    "reasoning_effort": "effort",
    "reviewer_effort": "effort",
    "reviewer_model": "model",
}
# The setting keys an agent definition's or a reference's frontmatter sets, which read_agent reads too.
FRONTMATTER_SETTINGS = ("model", "effort")
MODEL_VALUE = re.compile(r"(?i)haiku|sonnet|opus|fable|claude-[\w.-]+")
EFFORT_LEVELS = frozenset({"minimal", "low", "medium", "high", "xhigh", "max"})
# A string key and its string value as a JSON file writes them, at every place one starts, overlapping places included,
# so one pass over the file finds every place each setting is written. No setting's key or value holds a `"`:
# SETTING_KEYS names none, and MODEL_VALUE and EFFORT_LEVELS take none, so the text between a pair's quotes is the
# setting's key and value exactly where the file writes them without an escape.
JSON_STRING_PAIR = re.compile(r'(?="([^"]*)"\s*:\s*"([^"]*)")')
# A sibling skill a skill's Markdown reaches through its own directory.
SIBLING_SKILL = re.compile(r"\$\{CLAUDE_SKILL_DIR\}/\.\./([A-Za-z0-9._-]+)/")
# A Markdown path named in prose or code, outside every link's destination, which ejryan89-skill-core's
# `link_destinations` reads instead: `references/a.md`, `.venv/a.md` in a hidden folder, `../shared/a.md`, one after
# ${CLAUDE_SKILL_DIR}/, or an absolute one, `/opt/a.md` or `C:\a.md`. It starts at one of these, and nowhere else: a
# line's start; a blank, `(`, `[`, or `<`; a quote or a backtick that follows no PATH_CHARACTER; or, for a relative
# one alone, an emphasis `*` that follows none and closes right after the `.md`, so `*a.md*` is read and the glob
# `*.instructions.md` is not. An absolute one opens with its root, `/`, `\`, or a drive such as `C:\`. Its first
# character, or the one after the root, is a word character, `.`, `%`, or `-`; the rest are those, `/`, `\`, `+`, `@`,
# `~`, or `&`, so `%` is read as written, as prose is not percent-encoded, and `\` is kept for `markdown_links` to read
# as the platform reads a path: a separator on Windows, part of the name elsewhere. It ends at `.md` that is followed
# by none of those characters other than `.`, and by no `.` followed by one. `markdown_links` resolves where it leads.
# RELATIVE_PATH and PATH_CHARACTER are ejryan89-skill-core's prose_paths pieces, which review-insights reads a path in a
# code span with too, and which the code-review core's bare path, prose_paths' PROSE_PATH, is built from.
PROSE_REFERENCE = re.compile(
    rf"(?:(?<![^\s(\[<])|(?<=(?<!{PATH_CHARACTER})[`'\"])"
    rf"|(?<=(?<!{PATH_CHARACTER})\*)(?=(?:\$\{{CLAUDE_SKILL_DIR\}}/)?{RELATIVE_PATH}\.md\*))"
    r"(\$\{CLAUDE_SKILL_DIR\}/)?"
    rf"((?:[A-Za-z]:[/\\]|[/\\])?{RELATIVE_PATH}\.md)(?!\.?[\w%+@~&/\\-])"
)
CONTENTS_HEADING = re.compile(r"(?i)(?:table of )?contents")
SPAN_SHELL_COMMAND = re.compile(rf"^{SHELL_FILE_COMMAND}(?:\s|$)")

# Every file of a skill folder the audit reads, its walk, its listings, and its files' text, is read through
# ejryan89-skill-core's tree_reader, a reader bound to that folder, as the module docstring's Files paragraph states.
# These reads go elsewhere by design, each named with why; a function here reads only what its reason names.
TREE_READ_ALLOWED = {
    "require_kind": (
        "the skill folder inventory is given, the file tools is given, or locate's plugin folder: a path the user "
        "names, asked whether it is there before any reader is bound to it, since it chooses the folder",
        ("inventory", "search_roots", "tools"),
    ),
    "given_path": (
        "resolves a path the user names that holds a `..`, the skill folder, file, repository, home, or plugin folder, "
        "before any reader is bound to it, since it chooses the folder",
        ("main",),
    ),
    "is_given_folder": (
        "whether a path the user names to scan is a folder, which then has a reader bound to it",
        ("scan", "scanned_files", "scanned_texts"),
    ),
    "not_a_file": (
        "whether something other than a file is at a path the user names to scan, before reading it as named",
        ("scanned_texts",),
    ),
    "is_given_file": (
        "whether a file is at a path the user names to scan, read as named, the user's own choice",
        ("scanned_texts",),
    ),
    "outside_bytes": (
        "the bytes of a file outside the examined folder: a Markdown file the skill names outside it (OUTSIDE_READ), a "
        "file the user names to scan, a .agents/skills shim locate compares, a runtime prompt's sample and the source "
        "files it names, an agent definition or a plugin's hooks file beside the skill's root, and a script a command "
        "runs from the repository root or another skill, or ejryan89-skill-core's, and the source tree's source.json "
        "and deploy-meta/ files, which skill_menu's read_examined_file reads through it after refusing a link; a file "
        "of the folder is read through its reader",
        (
            "measure_sample",
            "named_bytes",
            "outside_lines",
            "outside_text",
            "plugin_hooks",
            "plugin_lines",
            "read_metadata",
            "scanned_texts",
            "setting_lines",
        ),
    ),
    "is_outside_file": (
        "whether a file is at one of the places outside_bytes names, following its links, as the runtime reading it "
        "does",
        ("agent_lines", "measure_sample", "outside_lines", "outside_scripts"),
    ),
    "opened_path": (
        "resolves a path as the runtime opens it: the examined folder's own place and the folders above it, a file of "
        "the folder the reader let through, whose links stay inside, a folder whose scripts the status lines read, or "
        "a path the skill's Markdown names, which is how the audit learns that it leads out of the folder, an outside "
        "read it reports",
        (
            "command_scripts",
            "confined",
            "errexit_starts",
            "identity",
            "in_skill",
            "linked_files",
            "linked_target",
            "module_path",
            "named_scripts.by_name",
            "nested_flags",
            "outside_lines",
            "outside_scripts",
            "passed_over",
            "python_trees",
            "repository_root",
            "run_scripts",
            "runs_repository_code",
            "scripts_beside",
            "shown_path",
            "skill_folder",
            "skill_scripts",
            "status_lines",
        ),
    ),
    "identity": (
        "keys a path as the file system compares it, its links followed: a skill folder or file locate finds, or a "
        "path the skill's Markdown names, compared as opened_path resolves it",
        ("available_lines", "commanded_suites", "linked_files", "locate", "outside_lines"),
    ),
    "is_main_name": (
        "asks a folder whether a name it lists is its SKILL.md: agent_skills.is_skill_file reads the folder's own "
        "listing and the entry's own metadata, following no link",
        ("category", "main_files", "tools"),
    ),
    "script_is_present": (
        "whether a script a command names is there, as the runtime running the command finds it, its links followed; "
        "one leading out of the skill folder is a script outside it, which the status lines and runtime needs read by "
        "design",
        ("command_scripts", "errexit_starts", "outside_write_modules.module", "run_scripts", "runs_repository_code"),
    ),
    "listed_entries": (
        "asks a folder outside the examined one how it compares names: the source tree's runtime prompt samples, or "
        "the agent definitions beside the skill's root",
        ("defined_agents", "sample_lines"),
    ),
    "confined_entries": (
        "lists a folder outside the examined one: the source tree's runtime prompt samples, its trigger scenarios, or "
        "the agent definitions beside the skill's root",
        ("listed_entries", "listed_in_folders"),
    ),
    "listed_in_folders": (
        "lists the source tree's trigger scenario folders for the skill, outside the examined folder",
        ("trigger_scenario_lines",),
    ),
    "plugin_roots": (
        "locate's search of the plugin folder the user names, or of Claude Code's plugin cache in the home",
        ("plugin_skill_roots",),
    ),
    "examined_json": (
        "a plugin's manifest, at the plugin root beside a skill folder or one locate searches, or one of the source "
        "tree's trigger scenarios for the skill, each read refusing a link on its way, anything but a regular file, "
        "and a file past the read bound",
        ("manifest_name", "trigger_scenario_lines"),
    ),
    "available_lines": (
        "locate's listing of each skill root, in the home and the repository, when no skill matches",
        ("locate",),
    ),
    "skill_folders": (
        "lists the skills folder holding the audited skill, whose siblings it may invoke; each sibling's own files "
        "are read through a reader bound to its folder",
        ("invoked_evidence",),
    ),
    "dependency_folders": (
        "whether a skill this one depends on has a folder beside it; that folder's files are read through a reader "
        "bound to it",
        ("setting_lines",),
    ),
    "source_root": (
        "whether the source tree around the skill folder holds the skill's deploy metadata",
        (
            "declared_agents",
            "declared_lines",
            "dependency_folders",
            "plugin_lines",
            "runtime_lines",
            "samples_root",
            "skill_files",
            "trigger_scenario_lines",
        ),
    ),
    "read_metadata": (
        "a skill's deploy metadata in the source tree around the skill folder",
        ("declared_agents", "declared_lines", "own_needs", "runtime_lines", "skill_closure", "unreadable_metadata"),
    ),
    "unreadable_metadata": (
        "whether a deploy metadata file the source tree holds is there though it cannot be read",
        ("declared_agents", "declared_lines", "own_needs", "runtime_lines"),
    ),
    "plugin_lines": (
        "the other skills the plugin holding a skill folder carries, or the source tree's marketplace and plugin plans",
        ("inventory",),
    ),
    "trigger_scenario_lines": (
        "the source tree's trigger scenarios for the skill, under TRIGGER_SCENARIOS",
        ("scenario_and_runtime_lines",),
    ),
    "sample_lines": ("whether the source tree holds a folder of the skill's runtime prompt samples", ("scan",)),
    "samples_root": (
        "whether the checkout holding a repository skill under its .claude/skills is a skill source tree, by its "
        "source file",
        ("sample_lines",),
    ),
    "repository_root": (
        "the nearest folder above the skill folder with a .git entry, from which its commands run repository tools",
        ("commanded_suites", "status_lines"),
    ),
    "outside_scripts": (
        "lists the scripts beside one a command runs from the repository root or another skill, or "
        "ejryan89-skill-core's, outside the examined folder, whose status lines the audit compares",
        ("scripts_beside",),
    ),
    "defined_agents": (
        "lists the agent definitions beside the skill's root: agents/, ~/.claude/agents, or a plugin's",
        ("agent_lines", "named_agents", "plugin_lines", "started_agents"),
    ),
    "read_agent": (
        "reads an agent definition beside the skill's root, outside the examined folder",
        ("agent_lines", "started_agents"),
    ),
    "plugin_hooks": (
        "whether the plugin holding the skill folder has a hooks file, beside the skill's root",
        ("agent_lines",),
    ),
    "powershell_script_commands": (
        "hands a script's text, already read, to pwsh through a request file powershell_commands writes and reads "
        "under the private temporary directory: the skill's own file, no path of the examined folder",
        ("script_git_subcommands",),
    ),
    "provenance": ("audit-skill's own provenance file beside this script, or the one a test names", ("main",)),
}


CONTENT_ERRORS_ALLOWED = {
    "findings": (
        "its OSError handler names a write of the findings file that failed on the disk; a refusal of the file's "
        "content passes to main, which prints it as FAILED cannot write the findings file"
    ),
}


class InputError(ValueError):
    pass


# --- review confinement ---------------------------------------------------------------------------

# Why the confinement refuses a path that leads out of the snapshot it holds the audit to.
OUTSIDE_SNAPSHOT = "outside the source snapshot"
# Why it refuses a path whose way down from the snapshot a symbolic link or junction lies on.
LINKED_IN_SNAPSHOT = "a symbolic link or junction lies on its path, which a review never follows"
# Why it refuses a path below the root that holds a colon: Windows reads one as a drive or a file's stream, as
# big.md::$DATA opens big.md, so the name as written is no path the snapshot's manifest lists.
COLON_IN_SNAPSHOT = "a colon in its path names a drive or a stream on Windows, which a review never reads"
# Why it refuses to parse a PowerShell script, or a Bash script's PowerShell command: pwsh is a process, which a review
# never starts. A refusal names the script after it, which is PowerShell or starts it.
POWERSHELL_UNPARSED = "PowerShell, not parsed in a review"
# The buckets of a skill's lines a review's confinement withholds whole, each printed as WITHHELD <bucket> <path>
# <reason> in place of the lines it holds, which a review's input reports as unaudited: the runtime support lines, the
# comparison of the status lines, and the trigger scenario lines, whose listing a refusal leaves incomplete. Each is
# caught where its lines are made; any other refusal ends the command.
WITHHELD_BUCKETS = frozenset({"runtime-support", "status-lines", "listing"})


class Withheld(Exception):
    """A read, a listing, or a process the review confinement refuses: `reason`, why, as a path outside the source
    snapshot, one the snapshot lists but leaves unread, or pwsh, and `path`, the path it refuses as the snapshot names
    it, or empty when it names none. It is no OSError and no InputError, so no handler of either takes it for a file
    that is not there or cannot be read; a caller that can say what is unread catches it, and any other lets it end the
    measurement it was part of, which is then unaudited, never wrong."""

    def __init__(self, reason: str, path: str = "") -> None:
        super().__init__(f"{path} {reason}" if path else reason)
        self.reason = reason
        self.path = path

    @property
    def stated(self) -> str:
        """The refusal as a WITHHELD line states it: the path it refuses, when it names one, then why."""
        return f"{self.path} {self.reason}" if self.path else self.reason


@dataclass(frozen=True)
class Confinement:
    """A source snapshot the audit is held to: `root` as named, `resolved` as the system opens it, and `unread`, each
    path the snapshot's manifest lists but holds no file at, by its case-folded spelling, with that spelling and why."""

    root: Path
    resolved: Path
    unread: Mapping[str, tuple[str, str]]

    def relative(self, path: Path) -> str:
        """Where `path` lies in the snapshot, by its text alone and normalized as text, as a `/`-separated path, empty
        for the root itself; Withheld when it lies outside the root, as named or as resolved, or when
        path_containment's `written_refusal` refuses what lies below it, which judges Windows' drive, drive-relative,
        rooted, device, and network-share forms as text on every platform, or when it holds a colon, which names a
        stream on Windows (COLON_IN_SNAPSHOT)."""
        for tree in dict.fromkeys((self.root, self.resolved)):
            inside = relative_within(path, tree)
            if inside is not None:
                break
        else:
            raise Withheld(OUTSIDE_SNAPSHOT, path.as_posix())
        text = inside.as_posix()
        if text == ".":
            return ""
        refused = written_refusal(text)
        if refused is not None:
            raise Withheld(refused, text)
        if ":" in text:
            raise Withheld(COLON_IN_SNAPSHOT, text)
        return text

    def judge(self, path: Path) -> str:
        """`relative` of `path`, Withheld too when the snapshot lists the path but leaves it unread."""
        relative = self.relative(path)
        unread = self.unread.get(relative.casefold())
        if unread is not None:
            raise Withheld(unread[1], unread[0])
        return relative

    def judge_listing(self, folder: Path, names: Iterable[str]) -> None:
        """Withheld when a listing of `folder` that gave `names` misses what the snapshot leaves unread below it: an
        unread file in it, or an unread path in a folder of it the listing did not give, as when every file of that
        folder is unread. A folder found absent gives no names, so any unread path below it withholds it."""
        relative = self.judge(folder)
        prefix = f"{relative}/".casefold() if relative else ""
        given = {name.casefold() for name in names}
        for key, (path, reason) in sorted(self.unread.items()):
            if not key.startswith(prefix):
                continue
            first, _, below = key[len(prefix) :].partition("/")
            if not below or first not in given:
                raise Withheld(reason, path)

    def judge_place(self, path: Path) -> str | None:
        """Where `path` lies strictly below the root, by its text alone, or None for the root and a path outside it."""
        for tree in dict.fromkeys((self.root, self.resolved)):
            inside = relative_within(path, tree, strict=True)
            if inside is not None:
                return inside.as_posix()
        return None

    def judge_resolved(self, path: Path, resolved: Path) -> None:
        """Withheld when `resolved`, `path` with its links followed, lies elsewhere in the snapshot than `path` as
        written, so a link lies on its way."""
        relative = self.relative(path)
        if self.relative(resolved).casefold() != relative.casefold():
            raise Withheld(LINKED_IN_SNAPSHOT, relative)

    def judge_search(self, top: Path, wanted: Callable[[str], bool], skipped: frozenset[str]) -> None:
        """Withheld when a walk of the files below `top` would miss what the snapshot leaves unread there: a file the
        walk wants whose way down passes no folder it skips. A folder the walk's caller prunes is not known here, so an
        unread file below one withholds the walk too, which is never wrong. The path below `top` is taken by its
        folders, never by the folded prefix's length, which folding may change, as ß folds to ss, so `wanted` reads
        each name as written."""
        relative = self.judge(top)
        prefix = f"{relative}/".casefold() if relative else ""
        depth = prefix.count("/")
        skips = {name.casefold() for name in skipped}
        for key, (path, reason) in sorted(self.unread.items()):
            if not key.startswith(prefix):
                continue
            *folders, name = path.split("/")[depth:]
            if wanted(name) and not any(folder.casefold() in skips for folder in folders):
                raise Withheld(reason, path)


CONFINEMENT: ContextVar[Confinement | None] = ContextVar("confinement", default=None)


def scenario_and_runtime_lines(folder: Path, granted: list[str], invocation: str) -> list[str]:
    """`trigger_scenario_lines` and `runtime_lines` of a skill folder, each bucket a review's confinement refuses a read
    of withheld whole by its WITHHELD line."""
    try:
        output = trigger_scenario_lines(folder, invocation)
    except Withheld as refused:
        output = [withheld_line("listing", refused.stated)]
    try:
        output += runtime_lines(folder, granted, invocation != "model")
    except Withheld as refused:
        output.append(withheld_line("runtime-support", refused.stated))
    return output


def withheld_line(bucket: str, reason: str) -> str:
    """The line that stands for a bucket of WITHHELD_BUCKETS a review's confinement withholds, its reason on one line;
    a bucket of no other name is ever printed."""
    if bucket not in WITHHELD_BUCKETS:
        raise ValueError(f"no bucket of a skill's lines is named {bucket!r}")
    return f"WITHHELD {bucket} {flat_text(reason)}"


@contextmanager
def confined(root: Path, unread: Mapping[str, str]) -> Iterator[Confinement]:
    """Hold every read of the audit to the source snapshot at `root` while the block runs, `unread` naming each path
    the snapshot lists but holds no file at, by its `/`-separated spelling below the root, with why: a review's input
    measures a pull request's skill so, and the command line never does, so its reads and output are unchanged."""
    if CONFINEMENT.get() is not None:
        raise RuntimeError("the audit is already confined to a source snapshot")
    folded = {path.casefold(): (path, reason) for path, reason in sorted(unread.items())}
    confinement = Confinement(root, opened_path(root), MappingProxyType(folded))
    token = CONFINEMENT.set(confinement)
    try:
        yield confinement
    finally:
        CONFINEMENT.reset(token)


def confine(path: Path) -> None:
    """Under a review's confinement, refuse with Withheld a path outside the snapshot, or one it leaves unread, before
    anything stats, resolves, opens, or lists it; outside one, nothing. Every function TREE_READ_ALLOWED names calls
    it, or a function below it calls it, before its read."""
    confinement = CONFINEMENT.get()
    if confinement is not None:
        confinement.judge(path)


def confine_listing(folder: Path, names: Iterable[str] = ()) -> None:
    """Under a review's confinement, `Confinement.judge_listing` of a listing of `folder` that gave `names`, or of a
    folder found absent with no names; outside one, nothing."""
    confinement = CONFINEMENT.get()
    if confinement is not None:
        confinement.judge_listing(folder, names)


def snapshot_name(path: Path) -> str:
    """`path` as a review names it, below the snapshot's root, or as written outside a review."""
    confinement = CONFINEMENT.get()
    return posix(path) if confinement is None else confinement.relative(path)


# The public methods of TreeReader that SnapshotReader leaves as they are, each judging the path it reaches through
# `refusal`, which SnapshotReader judges, and `key`, which reads no file, only the names of the folders on its way.
SNAPSHOT_READER_REACHES_JUDGED = frozenset(
    {
        "climb",
        "contents",
        "folder",
        "judged",
        "key",
        "missing_reason",
        "present",
        "read_only",
        "replaced_file",
        "require",
        "status",
        "text",
        "there",
    }
)


class SnapshotReader(TreeReader):
    """ejryan89-skill-core's TreeReader, bound to a folder of the skill or of one it depends on, whose every read
    under a review's confinement is judged first, so a file the snapshot leaves unread is never taken for one that is
    not there, and a listing or a walk that would miss one is withheld; outside a review, TreeReader as it is. Every
    reader this module makes is one."""

    @override
    def refusal(self, path: Path) -> str | None:
        confine(path)
        return super().refusal(path)

    @override
    def leads_out(self, path: Path) -> bool:
        confine(path)
        return super().leads_out(path)

    @override
    def occupied(self, path: Path) -> bool:
        confine(path)
        return super().occupied(path)

    @override
    def is_link(self, path: Path) -> bool:
        confine(path)
        return super().is_link(path)

    @override
    def link_text(self, path: Path) -> str:
        confine(path)
        return super().link_text(path)

    @override
    def opens_as(self, path: Path, name: str) -> bool:
        confine(path)
        return super().opens_as(path, name)

    @override
    def matches(self, path: Path, pattern: str) -> bool:
        confine(path)
        return super().matches(path, pattern)

    @override
    def listing(self, folder: Path) -> list[Path]:
        entries = super().listing(folder)
        confine_listing(folder, [entry.name for entry in entries])
        return entries

    @override
    def search(
        self,
        top: Path,
        wanted: Callable[[str], bool],
        *,
        skipped: frozenset[str] = SKIPPED_FOLDERS,
        prune: Callable[[Path], bool] | None = None,
        limit: int | None = None,
        follow: Callable[[Path], bool] | None = None,
        needed: Callable[[str], bool] | None = None,
    ) -> Walk:
        """TreeReader's walk, judged by `needed`, the names of the files its caller reads of those it gives, or by
        `wanted` when it reads them all."""
        walk = super().search(top, wanted, skipped=skipped, prune=prune, limit=limit, follow=follow)
        confinement = CONFINEMENT.get()
        if confinement is not None:
            confinement.judge_search(top, needed or wanted, skipped)
        return walk


def posix(path: Path) -> str:
    return path.as_posix()


def require_kind(path: Path, what: str, shown: str, *, folder: bool) -> None:
    """Refuse `path` unless a file, or with `folder` a folder, is there: as `<what> not found: <shown>` only when
    nothing is, and as `<what> <shown> is not a file` or `is not a folder` when something else is, never as missing.
    A stat that fails raises its OSError, which main reports as a path it cannot read, as it does for every read."""
    confine(path)
    try:
        present = is_directory(path) if folder else is_present(path)
    except (NotADirectory, NotAFile):
        raise InputError(f"{what} {shown} is not a {'folder' if folder else 'file'}") from None
    if not present:
        raise InputError(f"{what} not found: {shown}")


def utf8_text(data: bytes) -> str | None:
    """A file's bytes as UTF-8 text, or None for binary or undecodable content."""
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None


def outside_bytes(path: Path) -> bytes:
    """The bytes of a file outside the skill folder the audit examines, which it reads by design, as TREE_READ_ALLOWED
    states, following its links as the runtime does, within `dotnet_solution.read_bounded`'s bound, which refuses as
    FileRefused anything but a regular file before opening it; a file of the folder is read through its reader."""
    confine(path)
    return dotnet_solution.read_bounded(path)


EXAMINED_LINK = "a link, which a reader of an examined source does not follow"


def examined_json(root: Path, path: Path) -> object:
    """The JSON value of a file under `root`, the examined source or plugin, that the audit reads for a fact about the
    skill, a plugin's manifest or a trigger scenario, as skill_menu.read_examined_file reads source.json: a link at the
    file or at a folder between `root` and it raises FileRefused, since the source's authors choose what a link
    reaches; something other than a regular file raises NotAFile before anything opens it, a file larger than
    `dotnet_solution.READ_LIMIT_BYTES` raises FileRefused, other content raises as json_reader.loads does, and text
    that is not UTF-8 a UnicodeDecodeError."""
    confine(path)
    for place in (path, *path.parents[: len(path.relative_to(root).parts) - 1]):
        if is_link_or_junction(place):
            raise FileRefused(place, EXAMINED_LINK)
    is_present(path)  # NotAFile for a FIFO, socket, device, or folder, before anything opens it
    return json_reader.loads(dotnet_solution.read_bounded(path).decode("utf-8"))


def file_text(reader: TreeReader, path: Path) -> str | None:
    """The UTF-8 text of a file of the folder `reader` is bound to, or None for binary or undecodable content."""
    return utf8_text(reader.contents(path))


def measured(reader: TreeReader, path: Path, kind: str) -> tuple[int, str | None]:
    """The size and UTF-8 text of a file of the folder `reader` is bound to, of the inventory's category `kind`: a
    helper, test, or data file larger than the reader's bound is sized from its status, through the reader, and counts
    as no text, since it is measured rather than loaded; a main or doc file is read whole, within the bound, or not at
    all."""
    if kind not in ("main", "doc"):
        size = reader.status(path).st_size
        if size > dotnet_solution.READ_LIMIT_BYTES:
            return size, None
    data = reader.contents(path)
    return len(data), utf8_text(data)


def outside_text(path: Path) -> str | None:
    """The UTF-8 text of a file outside the examined folder (`outside_bytes`), or None for binary or undecodable
    content."""
    return utf8_text(outside_bytes(path))


def os_reason(error: OSError) -> str:
    """Why a read failed: the reader's own reason for a file it does not read, else the operating system's."""
    if isinstance(error, FileRefused):
        return error.reason
    return error.strerror or str(error)


def required_text(path: Path, read: Callable[[Path], bytes]) -> str:
    """The UTF-8 text `read` gives for a file, a reader's `contents` for a file of the folder it is bound to, or
    `outside_bytes` for one outside it; one that cannot be read, such as a directory in its place, one the reader does
    not touch, or one that is binary or not UTF-8 fails rather than reading as empty."""
    try:
        text = utf8_text(read(path))
    except TreeRefused as exc:
        raise InputError(refused_text(exc)) from exc
    except OSError as exc:
        raise InputError(f"cannot read {posix(path)}: {os_reason(exc)}") from exc
    if text is None:
        raise InputError(f"cannot read {posix(path)}: {NOT_UTF8}")
    return text


def require_text(path: Path, reader: TreeReader | None = None) -> str:
    """`required_text` of a file of the folder `reader` is bound to, read through it, or, with no reader, through one
    bound to the folder holding the file."""
    return required_text(path, (reader or SnapshotReader(path.parent)).contents)


def refused_text(error: TreeRefused) -> str:
    """A path the reader does not touch, as `<path> cannot be examined: <reason>`, the path in forward slashes."""
    return f"{posix(error.path)} cannot be examined: {error.reason}"


@dataclass
class Block:
    line: int
    language: str
    body: list[str] = field(default_factory=list)


def parse_fences(lines: list[str]) -> tuple[list[str | None], list[Block]]:
    """Return each line's code block language (None outside every code block) and every fenced block, as
    ejryan89-skill-core's fence reader finds them, each body line without the blockquote markers that hold it. A line
    of an indented code block below the frontmatter, as its code_block_lines reads one, has the empty language of a
    fence with no info string, since CommonMark reads it as code too; it is no fenced block."""
    languages: list[str | None] = [None] * len(lines)
    blocks: list[Block] = []
    for fence in find_fences(lines):
        language = fence.language.casefold()
        for index in fence.lines():
            languages[index] = language
        blocks.append(Block(fence.opener + 1, language, [fence.text(lines[index]) for index in fence.body()]))
    start = body_start(lines)
    for index in code_block_lines(lines[start:]):
        if languages[start + index] is None:
            languages[start + index] = ""
    return languages, blocks


def body_start(lines: list[str]) -> int:
    """The index of a Markdown file's first body line: 0 when it has no frontmatter, or one that is not closed."""
    try:
        # The lines are split already, so rejoined at LF their frontmatter is where it was found. This only finds where
        # the body starts: `tools` reads the skill's frontmatter from its text, refusing a line a lone CR ends.
        found = frontmatter.split(frontmatter.document_lines("\n".join(lines)))
    except frontmatter.FrontmatterError:
        return 0
    return found[1] if found else 0


def parse_allowed_tools(value: str | list[str] | None) -> list[str] | None:
    """Base tool names from a JSON-style, comma- or space-separated, or block-list allowed-tools value."""
    if value is None:
        return None
    return list(dict.fromkeys(name for name, _ in allowed_entries(value)))


def command_parts(command: str) -> list[str]:
    """The commands a command line joins with &&, ||, ;, or |, each stripped, which Claude Code checks against the
    grants one by one. An operator inside quotes, or escaped with a backslash outside single quotes, joins nothing."""
    parts: list[str] = []
    start, index, quote = 0, 0, ""
    while index < len(command):
        character = command[index]
        if character == "\\" and quote != "'":
            index += 2
            continue
        if quote:
            quote = "" if character == quote else quote
        elif character in "\"'":
            quote = character
        elif character in "&|;" and (character != "&" or command.startswith("&&", index)):
            parts.append(command[start:index])
            index += 2 if command.startswith(("&&", "||"), index) else 1
            start = index
            continue
        index += 1
    parts.append(command[start:])
    return [part.strip() for part in parts if part.strip()]


def grants(pattern: str, command: str) -> bool:
    """Whether a Bash or PowerShell permission pattern matches a command, by Claude Code's rules.

    The comparison is on the command's text, quotes included, and `*` matches any text. The legacy `prefix:*` is
    read as `prefix *`, and a pattern whose only `*` ends it after a space also matches the bare command before it.
    A command line that joins commands, as command_parts reads it, matches only when the pattern matches each of them.
    Where the rules are unclear this errs toward no match, so a grant is never overstated.
    """
    parts = command_parts(command)
    return bool(parts) and all(grants_one(pattern, part) for part in parts)


def grants_one(pattern: str, command: str) -> bool:
    """Whether a pattern matches one command, which joins no other.

    The text between the pattern's wildcards is found in order, each piece at its first place after the one before,
    never through a regular expression, which tries every place of each piece: a pull request's author writes both the
    grant and the command."""
    pattern = trailing_wildcard(pattern)
    if pattern.endswith(" *") and pattern.count("*") == 1 and command == pattern[:-2]:
        return True
    first, *pieces = pattern.split("*")
    if not pieces:
        return command == pattern
    last = pieces.pop()
    position, end = len(first), len(command) - len(last)
    if position > end or not command.startswith(first) or not command.endswith(last):
        return False
    for piece in pieces:
        found = command.find(piece, position, end)
        if found < 0:
            return False
        position = found + len(piece)
    return True


def trailing_wildcard(pattern: str) -> str:
    """The pattern with the legacy `prefix:*` read as `prefix *`, which Claude Code treats alike."""
    return pattern[:-2] + " *" if pattern.endswith(":*") else pattern


def runs_repository_code(script: Path, skill: Path | None = None) -> bool:
    """Whether a Python script a command of the skill folder `skill` runs declares, as a module-level non-empty string,
    that it starts repository code, as module_assignments' stated_reason reads one, so an assignment of any other form
    declares nothing, which validation refuses. The script is read where the runtime opens it (`named_bytes`), of the
    skill folder holding it when no skill is given."""
    folder = skill if skill is not None else script.parent
    present = not passed_over(folder, script) and script_is_present(script)
    text = utf8_text(named_bytes(folder, opened_path(script))) if present else None
    try:
        tree = python_reader.parse(text or "")
    except python_reader.CONTENT_ERRORS:
        return False
    return stated_reason(tree, REPOSITORY_CODE_DECLARATION) is not None


def repository_code_commands(skill_dir: Path, commands: list[tuple[int, str]]) -> frozenset[str]:
    """The commands, each part of a joined line on its own, that name a script, through the skill's directory, that
    declares it starts repository code. A command is read as running such a script whatever its program, so one that
    only copies or reads it, as cp does, keeps prompting too: it errs toward prompting, never toward a grant."""
    return frozenset(
        command
        for _, line in commands
        for command in command_parts(line)
        if any(runs_repository_code(skill_dir / script, skill_dir) for script in SKILL_DIR_SCRIPT.findall(command))
    )


def fence_kind(fence: Fence) -> str:
    """What a fence's label says its lines are: `bash` for one read whole through the Bash grammar, `first-word` for
    another shell's, `program`, `data`, `text`, or UNKNOWN_FENCE for any other label and for none, whose lines may be
    commands or not. Its twin is `fence_context` in deployer/render.py, by its FENCE_CONTEXT, which names what a token
    renders as there."""
    label = fence.language.casefold()
    if label in BASH_FENCES:
        return "bash"
    if label in FIRST_WORD_FENCES:
        return "first-word"
    if any(label in labels for labels in FENCE_LANGUAGES.values()):
        return "program"
    if label in DATA_FENCES:
        return "data"
    return "text" if label in TEXT_FENCES else UNKNOWN_FENCE


def unknown_fence_commands(body: list[str], start: int) -> list[tuple[int, str]]:
    """Each line of the body's unknown fences but a comment, as the command it may be, with its file line number:
    without its prompt, a session's or LINE_PROMPT's, and joined with the lines a backslash continues it into. It may
    be output or a template as well, so it clears a finding that the skill shows no such command and draws none of its
    own, except one about a grant that is true whether or not the line is a command, as granted_repository_code
    gives."""
    commands: list[tuple[int, str]] = []
    for fence in find_fences(body):
        if fence_kind(fence) != UNKNOWN_FENCE:
            continue
        lines = [(index, fence.content(body[index])) for index in fence.body()]
        bare = [
            (index, (SESSION_PROMPT if SESSION_PROMPT.match(line) else LINE_PROMPT).sub("", line, count=1))
            for index, line in lines
        ]
        commands += [
            (start + index + 1, command.strip())
            for index, command in continued_commands(bare)
            if command.strip() and not command.lstrip().startswith("#")
        ]
    return commands


def fence_commands(body: list[str], start: int) -> list[tuple[int, str]]:
    """Each command line in a shell or PowerShell fence, wherever it sits, with its file line number: each line of
    the fence, or, in a session, each line session_commands reads, without its prompt, and in a BACKSLASH_FENCES fence
    joined with the lines a backslash continues it into, as continued_commands joins them."""
    commands: list[tuple[int, str]] = []
    for fence in find_fences(body):
        label = fence.language.casefold()
        if fence_kind(fence) not in ("bash", "first-word"):
            continue
        lines = session_commands(fence, body, bash_syntax.awaits_more)
        if lines is None:
            lines = [(index, fence.content(body[index])) for index in fence.body()]
        for index, text in continued_commands(lines) if label in BACKSLASH_FENCES else lines:
            command = COMMAND_JOIN.sub("", text.strip())
            # A line is a comment where its `#` follows spaces and tabs, Bash's blanks; a PowerShell line whose `#`
            # follows another blank pwsh skips, such as U+00A0, is read as code too, which reads more, never less.
            if command and not text.lstrip(" \t").startswith("#"):
                commands.append((start + index + 1, command))
    return commands


def continued_commands(lines: list[tuple[int, str]]) -> list[tuple[int, str]]:
    r"""Each command of a fence's lines, by its first line's index: a line that continues, as continues reads it,
    runs on into the next, the backslash and the line break dropped as Bash drops them, the next line's blanks
    kept, so `git status \` and `  --short` run `git status   --short`. A comment's line continues nothing, and a line
    that ends the fence keeps its backslash. Only running the command would settle a backslash that ends a quoted
    string's line, which Bash keeps inside single quotes, or a comment that follows a command, as in `echo a # note \`;
    both join the next line here."""
    commands: list[tuple[int, str]] = []
    continued: tuple[int, str] | None = None
    for index, text in lines:
        if continued is not None:
            index, text = continued[0], continued[1][:-1] + text
        if continues(text):
            continued = (index, text)
        else:
            continued = None
            commands.append((index, text))
    return commands if continued is None else [*commands, continued]


def runs_a_script(words: list[str]) -> bool:
    """Whether a command's words run a script by its path: as the program, or as the file an interpreter runs, where
    script_index finds it. Any other program, such as cp or cat, takes the path as a file it reads or writes."""
    if not words:
        return False
    if SCRIPT_FILE.fullmatch(words[0]):
        return True
    index = script_index(words[0], words[1:])
    return index is not None and index < len(words) - 1 and SCRIPT_FILE.fullmatch(words[1 + index]) is not None


def script_index(program: str, arguments: list[str]) -> int | None:
    """Where, among an interpreter's arguments, the file it runs as its script stands, read by its program's options:
    Python's and the Windows launcher's (python_script_index), Node's (node_script_index), and a POSIX shell's, as
    command_wrappers' SCRIPT_SHELLS names one, PowerShell's, or one of UNREAD_LANGUAGES', each read as running the word
    right after it. None for a program that is no interpreter, which runs no script it is given. Two stated limits,
    each reading a grant as running no script, which reports it rather than passing it, and neither a form any skill
    here writes: an option of one of those before the script, as in `bash -e`, `pwsh -File`, or `perl -w`, and a
    runtime outside these, such as Bun or Deno."""
    if command_wrappers.bash_program(program) in command_wrappers.SCRIPT_SHELLS | UNREAD_LANGUAGES:
        return 0
    interpreter = INTERPRETER.fullmatch(program)
    if interpreter is None:
        return None
    name = interpreter.group(1).casefold()
    if name in POWERSHELL_PROGRAMS:
        return 0
    if name == "node":
        return node_script_index(arguments)
    versions = sum(1 for _ in takewhile(LAUNCHER_VERSION.fullmatch, arguments)) if name == "py" else 0
    index = python_script_index(arguments[versions:])
    return None if index is None else versions + index


def python_script_index(arguments: list[str]) -> int | None:
    """Where Python's script stands among its arguments: the first word that is no option, or the word after `--`,
    past each option PYTHON_FLAG_OPTIONS holds, alone or grouped, and the value each of PYTHON_VALUE_OPTIONS and
    PYTHON_LONG_VALUE_OPTIONS takes, as the rest of its group or as the next word. None when an option runs code, a
    module, or standard input, or is one these tables do not hold, which reads as running no script."""
    index = 0
    while index < len(arguments):
        word = arguments[index]
        if word == "--":
            return index + 1
        if not word.startswith("-"):
            return index
        if word in PYTHON_LONG_VALUE_OPTIONS:
            index += 2
            continue
        if word.startswith("--") or word == "-":
            return None
        spanned = python_group_words(word[1:])
        if spanned is None:
            return None
        index += spanned
    return None


def python_group_words(letters: str) -> int | None:
    """How many words a group of Python's one-letter options spans: one, or two when it ends at an option that takes
    the next word as its value, as -X does in `-X utf8` and `-uX utf8`; a value written in the group, as -Wignore,
    ends it. None for a letter neither table holds."""
    for position, letter in enumerate(letters):
        if letter in PYTHON_VALUE_OPTIONS:
            return 2 if position == len(letters) - 1 else 1
        if letter not in PYTHON_FLAG_OPTIONS:
            return None
    return 1


def node_option_name(word: str) -> str:
    """The name of the option `word` is to Node, which reads each underscore of a long option's name as a dash: a long
    one's without the `=` and value after it, and a short one as it stands."""
    return word.partition("=")[0].replace("_", "-") if word.startswith("--") else word


def node_script_index(arguments: list[str]) -> int | None:
    """Where Node's script stands among its arguments: the first word that is no option, or the word after `--`, past
    each option of NODE_VALUE_OPTIONS and its value, as the next word or, for a long option, after `=`. None for any
    other option, which reads as running no script: Node has more options than a table here holds, and -e and -p run
    code."""
    index = 0
    while index < len(arguments):
        word = arguments[index]
        if word == "--":
            return index + 1
        if not word.startswith("-"):
            return index
        if node_option_name(word) not in NODE_VALUE_OPTIONS:
            return None
        index += 1 if "=" in word else 2
    return None


def command_words(text: str) -> list[str]:
    return [word.strip("\"'") for word in COMMAND_WORD.findall(text)]


def span_commands(body: list[str], start: int) -> list[tuple[int, str]]:
    """Each code span outside every code block in which a program runs a script, as a fence command does, with its
    file line number. A span that starts with the script's path, such as `deploy.py verify`, names the file or one of
    its commands rather than running it."""
    return [
        (start + index + 1, span.strip())
        for index, span in prose_code_spans(body)
        if (words := command_words(span)) and not SCRIPT_FILE.fullmatch(words[0]) and runs_a_script(words)
    ]


def names_what_it_runs(pattern: str) -> bool:
    """Whether a pattern's fixed part, the text before its first `*`, names what the command runs: a script by its
    path, as runs_a_script reads it, or a git or gh subcommand right after the program. A pattern with no `*` matches
    one command only, so it passes."""
    pattern = trailing_wildcard(pattern)
    if "*" not in pattern:
        return True
    words = command_words(pattern[: pattern.find("*")])
    if words and words[0] in SUBCOMMAND_PROGRAMS:
        return len(words) > 1 and runtime_support.SUBCOMMAND_NAME.fullmatch(words[1]) is not None
    return runs_a_script(words)


def names_one_sibling_script(pattern: str) -> bool:
    """Whether a pattern that reaches a sibling skill names one of its files, quoted, with no `*` before the quote
    closes, so no other script and no `..` path matches it. A pattern that reaches no sibling passes."""
    start = pattern.find(SIBLING_PATH)
    if start < 0:
        return True
    end = pattern.find('"', start)
    path = pattern[start:end]
    return pattern[start - 1 : start] == '"' and end >= 0 and "*" not in path and not path.endswith("/")


def ends_its_path_before_the_wildcard(pattern: str) -> bool:
    """Whether a pattern's first `*` follows a space outside quotes, so the path before it is closed and the `*`
    stands only for what follows the command's script: a `*` that continues a path or a quoted string matches every
    file that path starts and every `..` path out of it. A pattern with no `*` passes."""
    pattern = trailing_wildcard(pattern)
    star = pattern.find("*")
    if star < 0:
        return True
    return star > 0 and pattern[star - 1] == " " and pattern[:star].count('"') % 2 == 0


def grant_findings(
    entries: list[tuple[str, str | None]],
    commands: list[tuple[int, str]],
    repository_code: frozenset[str] = frozenset(),
) -> list[str]:
    """Shell grants that scope nothing, lack their twin, leave a path open before a `*`, or name no script before it,
    commands no grant of a shell covers, and whether a grant covers a command in repository_code, which runs code from
    the target repository and must keep prompting.
    """
    shell = [(name, pattern) for name, pattern in entries if name in SHELL_TOOLS]
    output = [
        f"UNSCOPED_ALLOWED {entry_text(name, pattern)}"
        for name, pattern in shell
        if pattern is None or pattern.strip() in UNSCOPED_PATTERNS
    ]
    scoped = [
        (name, pattern) for name, pattern in shell if pattern is not None and pattern.strip() not in UNSCOPED_PATTERNS
    ]
    twin = {"Bash": "PowerShell", "PowerShell": "Bash"}
    output += [
        f"UNPAIRED_ALLOWED {entry_text(name, pattern)}"
        for name, pattern in scoped
        if (twin[name], pattern) not in shell
    ]
    output += [
        f"SIBLING_FOLDER_ALLOWED {entry_text(name, pattern)}"
        for name, pattern in scoped
        if not names_one_sibling_script(pattern)
    ]
    output += [
        f"OPEN_PATH_ALLOWED {entry_text(name, pattern)}"
        for name, pattern in scoped
        if names_one_sibling_script(pattern) and not ends_its_path_before_the_wildcard(pattern)
    ]
    output += [
        f"NO_SCRIPT_ALLOWED {entry_text(name, pattern)}"
        for name, pattern in scoped
        if names_one_sibling_script(pattern)
        and ends_its_path_before_the_wildcard(pattern)
        and not names_what_it_runs(pattern)
    ]
    for number, line in commands:
        for tool in SHELL_TOOLS:
            patterns = [pattern for name, pattern in shell if name == tool]
            for command in command_parts(line):
                covered = any(covers(pattern, command) for pattern in patterns)
                if command in repository_code:
                    output.append(
                        f"GRANTED_REPOSITORY_CODE {tool} {number} {command}"
                        if covered
                        else f"REPOSITORY_CODE {tool} {number} {command}"
                    )
                elif patterns and not covered:
                    output.append(f"UNGRANTED {tool} {number} {command}")
    output += [f"EXPANDS {number} {command}" for number, command in commands if SHELL_EXPANSION.search(command)]
    return output


def covers(pattern: str | None, command: str) -> bool:
    """Whether a shell grant pre-approves a command: one that scopes nothing covers every command."""
    return pattern is None or pattern.strip() in UNSCOPED_PATTERNS or grants(pattern, command)


def granted_repository_code(
    entries: list[tuple[str, str | None]], commands: list[tuple[int, str]], repository_code: frozenset[str]
) -> list[str]:
    """A GRANTED_REPOSITORY_CODE line for each command of an unknown fence that runs code from the target repository
    and that a grant covers: the grant pre-approves that code whether or not the line is a command."""
    return [
        f"GRANTED_REPOSITORY_CODE {tool} {number} {command}"
        for number, line in commands
        for tool in SHELL_TOOLS
        for command in command_parts(line)
        if command in repository_code and any(name == tool and covers(pattern, command) for name, pattern in entries)
    ]


def idle_findings(entries: list[tuple[str, str | None]], commands: list[str]) -> list[str]:
    """Scoped shell patterns that match none of the commands the skill shows, so they pre-approve one it never asks
    for. It is apart from grant_findings, which a scaffold calls before the skill shows any command.
    """
    return [
        f"IDLE_ALLOWED {entry_text(name, pattern)}"
        for name, pattern in entries
        if name in SHELL_TOOLS
        and pattern is not None
        and pattern.strip() not in UNSCOPED_PATTERNS
        and not any(grants(pattern, part) for command in commands for part in command_parts(command))
    ]


def shown_commands(body: list[str], start: int) -> list[str]:
    """Every command the body shows or may show: each shell or PowerShell fence command, each line of a fence whose
    label is unknown, and each code span outside every code block."""
    commands = [command for _, command in fence_commands(body, start) + unknown_fence_commands(body, start)]
    return commands + [span.strip() for _, span in prose_code_spans(body)]


# --- locate ---------------------------------------------------------------------------------------


def leads_out(reader: TreeReader, path: Path) -> bool:
    """Whether a name a folder of the reader's tree lists is a link the reader does not follow, one that leads out of
    the tree: it is passed over as a link to a folder is, never followed, so it is not a file of the folder. A name that
    is not there is no link."""
    try:
        linked = reader.is_link(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    return linked and reader.refusal(path) is not None


def is_listed_file(reader: TreeReader, path: Path) -> bool:
    """Whether a regular file of the folder `reader` is bound to is at a path a listing found or the skill names,
    following the links that stay inside it: False when nothing or something else is there, or a link that leads out of
    the folder (`leads_out`), and the stat's OSError when it cannot tell, so a file the audit cannot look at fails the
    command rather than being left out of what it measures."""
    if leads_out(reader, path):
        return False
    try:
        return reader.present(path)
    except NotAFile:
        return False


def is_outside_file(path: Path) -> bool:
    """`is_listed_file` of a place outside the examined folder, which the audit reads by design, as TREE_READ_ALLOWED
    states, following its links."""
    confine(path)
    try:
        return is_present(path)
    except NotAFile:
        return False


def is_main_name(path: Path) -> bool:
    """Whether a name a folder lists is the folder's SKILL.md, as `agent_skills.is_skill_file` asks the folder's own
    listing, following no link."""
    confine(path)
    return is_skill_file(path)


def opened_path(path: Path) -> Path:
    """`path` as the runtime opens it, every link and `..` followed (`path_containment.resolved_path`): the examined
    folder's own place, a file of it the reader let through, or a path its Markdown names, one leading out of the
    folder being an outside read by design. Under a review's confinement the path is judged before it is resolved,
    and refused when a link lies on its way."""
    confinement = CONFINEMENT.get()
    if confinement is None:
        return resolved_path(path)
    confinement.judge(path)
    for prefix in (Path(*path.parts[:count]) for count in range(1, len(path.parts) + 1)):
        if prefix.name in ("", "..") or confinement.judge_place(prefix) is None:
            continue
        try:
            linked = is_link_or_junction(prefix)
        except (FileNotFoundError, NotADirectoryError):
            break  # nothing below is there, so resolving follows no link
        except OSError as exc:
            raise Withheld(
                f"its link state cannot be read: {exc.strerror or exc}", confinement.relative(prefix)
            ) from exc
        if linked:
            raise Withheld(LINKED_IN_SNAPSHOT, confinement.relative(prefix))
    resolved = resolved_path(path)
    # A path the resolve leads elsewhere passes a link on its way down, which the probe above refuses first; this
    # refuses a link the probe did not see, as one made between the probe and the resolve.
    confinement.judge_resolved(path, resolved)
    return resolved


def listed_entries(folder: Path, pattern: str) -> list[Path]:
    """The entries of `folder` whose names match the one-segment glob `pattern` as the folder compares names, in path
    order, as confined_entries lists them."""
    return [path for path in confined_entries(folder) if name_matches(path.name, pattern, folder)]


def confined_entries(folder: Path) -> list[Path]:
    """The entries of `folder` in path order, listed with `file_presence.listed`, which raises for a folder it cannot
    list, where glob matches nothing there and the audit would answer as though the folder were empty."""
    confine(folder)
    entries = listed(folder)
    confine_listing(folder, [path.name for path in entries])
    return entries


def listed_in_folders(folder: Path, name: str) -> list[Path]:
    """The entry each folder in `folder` gives a program that opens `name` there, in path order; `folder` or a folder
    in it that cannot be listed, or looked at, raises."""
    confine(folder)
    children = list(folder.iterdir())
    confine_listing(folder, [child.name for child in children])
    return sorted(
        (
            path
            for child in children
            if is_directory(child, other_is_absent=True)
            for path in confined_entries(child)
            if opens_as(path, name)
        ),
        key=path_order,
    )


def main_files(directory: Path) -> list[Path]:
    """A skill folder's SKILL.md, the entry its listing gives under that name, through a reader bound to the folder, so
    a SKILL.md that is a link leading out of it is none."""
    reader = SnapshotReader(directory)
    if not reader.folder(directory):
        # Under a review's confinement, a folder every file of which the snapshot leaves unread is withheld.
        confine_listing(directory)
        return []
    return [path for path in reader.listing(directory) if is_main_name(path) and is_listed_file(reader, path)]


def skill_roots(home: Path, repo: Path | None) -> list[tuple[str, Path]]:
    roots = [("user", home / ".claude" / "skills")]
    if repo is not None:
        roots += [
            ("project-agents", repo / ".agents" / "skills"),
            ("project-claude", repo / ".claude" / "skills"),
            ("source", repo / "skills"),
        ]
    return roots


def skill_files(scope: str, directory: Path) -> list[Path]:
    """A skill directory's main files; a source skill also needs its deploy-meta, which shared assets lack."""
    if scope == "source" and source_root(directory) is None:
        return []
    return main_files(directory)


def identity(path: Path) -> str:
    """`path` keyed as the file system compares it, its links followed; under a review's confinement, `opened_path`
    judges it first."""
    return path_key(opened_path(path) if CONFINEMENT.get() is not None else path, resolve=True)


def plugin_roots(folder: Path, depth: int = PLUGIN_DEPTH) -> list[Path]:
    """Each plugin root at or below folder, down to depth folders, never searching inside a plugin."""
    confine(folder / skill_menu.PLUGIN_MANIFEST)
    if is_present(folder / skill_menu.PLUGIN_MANIFEST):
        return [folder]
    if depth == 0:
        return []
    if not is_directory(folder):
        # Under a review's confinement, a folder every file of which the snapshot leaves unread is withheld.
        confine_listing(folder)
        return []
    entries = list(folder.iterdir())
    confine_listing(folder, [entry.name for entry in entries])
    children = sorted(
        (child for child in entries if is_directory(child, other_is_absent=True)), key=lambda path: path.name.casefold()
    )
    return [root for child in children for root in plugin_roots(child, depth - 1)]


def manifest_name(root: Path) -> str | None:
    """A plugin's name, from its manifest, or None when the manifest names none."""
    confine(root / skill_menu.PLUGIN_MANIFEST)
    try:
        document = examined_json(root, root / skill_menu.PLUGIN_MANIFEST)
    # ValueError covers a decode error, UnicodeError, an over-long integer, and nesting json_reader refuses
    except (OSError, ValueError):
        return None
    name = document.get("name") if isinstance(document, dict) else None
    return name if isinstance(name, str) and SKILL_NAME.fullmatch(name) else None


def plugin_of(directory: Path) -> tuple[str, Path] | None:
    """The name and root of the plugin a skill folder belongs to, or None outside a plugin."""
    root = directory.parent.parent
    name = manifest_name(root) if directory.parent.name == SKILLS_FOLDER else None
    return (name, root) if name is not None else None


def plugin_skill_roots(folder: Path, plugin: str) -> list[tuple[str, Path]]:
    """The skills folder of each plugin found under folder, of the named plugin alone when one is named."""
    return [
        (PLUGIN_SCOPE, root / SKILLS_FOLDER)
        for root in plugin_roots(folder)
        if (found := manifest_name(root)) is not None and plugin in ("", found)
    ]


def search_roots(home: Path, repo: Path | None, plugin: str, folder: Path | None) -> list[tuple[str, Path]]:
    """Where locate looks: the plugins under a folder the user names, or the skill roots and then Claude Code's plugin
    cache, which alone is searched for a skill named with its plugin."""
    if folder is not None:
        require_kind(folder, "plugin folder", posix(folder), folder=True)
        return plugin_skill_roots(folder, plugin)
    cache = plugin_skill_roots(home / PLUGIN_CACHE, plugin)
    return cache if plugin else [*skill_roots(home, repo), *cache]


def preferred(hits: list[tuple[str, Path]], name: str) -> list[tuple[str, Path]]:
    """The copies of a skill the audit means, of those found."""
    scopes = {scope for scope, _ in hits}
    # A developer in the source tree means the source, not the deployed copy of it.
    if "source" in scopes:
        hits = [(scope, path) for scope, path in hits if scope != "user"]
    # A .agents/skills shim that sends other runtimes to the .claude/skills skill of its name is that skill.
    if "project-claude" in scopes:
        pointer = f".claude/skills/{name}/SKILL.md"
        hits = [
            (scope, path)
            for scope, path in hits
            if not (scope == "project-agents" and pointer in (outside_text(path) or ""))
        ]
    # An installed plugin's copy is audited when it is the only one, or when the plugin is named.
    if scopes - {PLUGIN_SCOPE}:
        hits = [(scope, path) for scope, path in hits if scope != PLUGIN_SCOPE]
    return hits


def shown_name(scope: str, directory: Path) -> str:
    """A skill's name as its runtime lists it: a plugin's skill under the plugin's name."""
    plugin = plugin_of(directory) if scope == PLUGIN_SCOPE else None
    return f"{plugin[0]}:{directory.name}" if plugin is not None else directory.name


def found_lines(scope: str, path: Path) -> list[str]:
    """The lines naming the skill found, whose SKILL_FILE and SKILL_DIR the later commands take as printed, so a path
    none can take back so (`pass_back_refusal`) is refused with InputError, since its printed form names another
    folder."""
    for shown in (posix(path), posix(path.parent)):
        if (why := pass_back_refusal(shown)) is not None:
            raise InputError(
                f"the skill's path {shown!r} {why}, so the path printed would name another folder; audit a copy at "
                "another path"
            )
    lines = [f"SKILL_FILE {posix(path)}", f"SKILL_DIR {posix(path.parent)}", f"SCOPE {scope}"]
    plugin = plugin_of(path.parent) if scope == PLUGIN_SCOPE else None
    return [*lines, f"PLUGIN {plugin[0]} {posix(plugin[1])}"] if plugin is not None else lines


def available_lines(name: str, roots: list[tuple[str, Path]]) -> list[str]:
    lines = [f"NOT_FOUND {name}"]
    listed: set[str] = set()
    available: dict[str, list[str]] = {}
    for scope, root in roots:
        confine(root)
        if not is_directory(root):
            # Under a review's confinement, a folder every file of which the snapshot leaves unread is withheld.
            confine_listing(root)
            continue
        entries = list(root.iterdir())
        confine_listing(root, [entry.name for entry in entries])
        for directory in sorted(entries, key=lambda path: path.name.casefold()):
            if (
                is_directory(directory, other_is_absent=True)
                and skill_files(scope, directory)
                and identity(directory) not in listed
            ):
                listed.add(identity(directory))
                lines.append(f"AVAILABLE {scope} {shown_name(scope, directory)}")
                available.setdefault(scope, []).append(shown_name(scope, directory))
    groups = " / ".join(f"{scope}: {listed_names(names, line=str)}" for scope, names in available.items()) or "none"
    return [*lines, f"STOP skill '{name}' not found. Available skills: {groups}"]


def locate(name: str, home: Path, repo: Path | None, folder: Path | None = None) -> list[str]:
    """Find a skill by its name, or by <plugin>:<name>, and in the plugins under folder when one is given."""
    if not name:
        return [f"STOP {USAGE}"]
    plugin, _, skill = name.rpartition(":")
    if not SKILL_NAME.fullmatch(skill) or (plugin and not SKILL_NAME.fullmatch(plugin)):
        raise InputError(f"invalid skill name {name!r}")
    roots = search_roots(home, repo, plugin, folder)
    hits: list[tuple[str, Path]] = []
    seen: set[str] = set()
    for scope, root in roots:
        for path in skill_files(scope, root / skill):
            if identity(path) not in seen:
                seen.add(identity(path))
                hits.append((scope, path))
    hits = preferred(hits, skill)
    lines = [f"REPO {posix(repo)}" if repo is not None else "REPO none"]
    if len(hits) == 1:
        return [*lines, *found_lines(*hits[0])]
    if hits:
        paths = listed_names((posix(path) for _, path in hits), line=str)
        plugins = all(scope == PLUGIN_SCOPE for scope, _ in hits)
        advice = (
            "Name the plugin, as <plugin>:<skill>, or its folder." if plugins else "Rename one or delete the duplicate."
        )
        return [
            *lines,
            *(f"AMBIGUOUS {scope} {posix(path)}" for scope, path in hits),
            f"STOP ambiguous skill name '{name}' — found at: {paths}. {advice}",
        ]
    return [*lines, *available_lines(name, roots)]


def git_toplevel(directory: Path, git: GitClient | None = None) -> Path | None:
    """The root of the repository containing directory, or None when git answers that it lies in no repository.

    Raises InputError naming git's reason when git cannot run, finish, or read the checkout, so a repository git
    cannot read is never searched as no repository at all.
    """
    try:
        return (git or GitClient()).rev_parse_path("--show-toplevel", directory=directory)
    except GitError as exc:
        raise InputError(f"git could not read the checkout at {directory.as_posix()}: {exc}") from exc


# --- inventory ------------------------------------------------------------------------------------


def category(relative: Path, directory: Path) -> str:
    """What a file of the skill folder `directory` is, by its path relative to the folder: a script with a suite's name
    is a test here, and `inventory` counts one that a command names (`commanded_suites`) as a helper."""
    if len(relative.parts) == 1 and is_main_name(directory / relative):
        return "main"
    suffix = relative.suffix.casefold()
    if suffix in HELPER_SUFFIXES:
        return "test" if is_suite_name(relative.name) else "helper"
    return "doc" if suffix == ".md" else "data"


def commanded_suites(folder: Path, markdown: list[tuple[Path, list[str]]], suites: list[Path]) -> set[Path]:
    """The files among `suites`, scripts of the skill folder with a suite's name, that a command of the Markdown names,
    so that the skill runs them. A name a review's confinement refuses is no file of `suites`."""
    if not suites:
        return set()
    held = {identity(path): path for path in suites}
    names = {path.name.casefold() for path in suites}
    found: set[Path] = set()
    for _, _, _, _, _, script in command_script_names(folder, repository_root(folder), markdown):
        if script.name.casefold() not in names:
            continue
        try:
            path = held.get(identity(script))
        except Withheld:
            continue
        if path is not None:
            found.add(path)
    return found


def estimate_tokens(text: str | None, kind: str) -> int:
    """ceil(prose / 4 + code / 3) in characters, where only Markdown has prose (outside every code block)."""
    if text is None:
        return 0
    if kind in ("main", "doc"):
        lines = text_lines(text, keepends=True)
        languages, _ = parse_fences([line.rstrip("\r\n") for line in lines])
        code = sum(len(line) for line, language in zip(lines, languages, strict=True) if language is not None)
        prose = len(text) - code
    else:
        code, prose = len(text), 0
    return -(-(3 * prose + 4 * code) // 12)


def normalized_blocks(text: str) -> list[tuple[int, tuple[str, ...]]]:
    _, blocks = parse_fences(text_lines(text))
    result = []
    for block in blocks:
        body = tuple(line.strip() for line in block.body if line.strip())
        result.append((block.line, body))
    return result


def folder_files(directory: Path, needed: Callable[[str], bool] | None = None) -> list[Path]:
    """Every file of a skill folder that inventory sizes, in the order it lists them, as `folder_walk` walks the folder:
    its one skip set, compared case-insensitively, and no nested checkout or link to a folder entered. A skipped folder
    is never listed, so a folder it cannot list inside one is never met; one elsewhere, or an entry the walk cannot
    examine, raises its own error, so no file the walk reaches is left out of the measure unreported. A Markdown file
    the skill's own Markdown links in the folder, which the runtime loads wherever it lies, is listed too, even where
    the walk passes over its folder, so a linked file is never left out of the measure either. The folder is read
    through a reader bound to it, so a file it holds through a link that leads out of it is passed over, as a link to a
    folder is, and never followed. Under a review's confinement, a file the snapshot leaves unread withholds the walk
    when `needed`, the names of the files the caller reads, takes its name, or always without it."""
    reader = SnapshotReader(directory)
    walk = reader.search(directory, lambda _name: True, needed=needed)
    for entry in walk.not_entered:
        if entry.error is not None:
            raise entry.error
    files = [path for path in walk.files if is_listed_file(reader, path)]
    return sorted(
        [*files, *linked_files(directory, files)],
        key=lambda path: posix(path.relative_to(directory)).casefold(),
    )


def markdown_links(directory: Path, relative: str, kind: str, text: str) -> list[tuple[int, str, Path]]:
    """Each Markdown path a main or doc file of the skill folder names, out of the frontmatter, in the order written:
    the line number, the reference as written, and the file it leads to with every `..` and link followed, as the
    runtime reading it would. A link's destination is read as CommonMark reads it, through `link_destinations`:
    percent-decoded, between `<` and `>` with spaces, absolute, or with a backslash, read as the platform reads a
    path: a separator on Windows, part of the name elsewhere; and a path named in prose or code, outside every link's
    destination, through PROSE_REFERENCE, whole and as written, its backslash read as a link's is. A path resolves
    from the naming file, or from the skill folder after ${CLAUDE_SKILL_DIR}/, and an absolute one from the root it
    names. Every check of the files a skill's Markdown names reads them here."""
    lines = text_lines(text)
    start = body_start(lines) if kind == "main" else 0
    naming = (directory / relative).parent
    # (line index, column, reference as written, path as the runtime reads it)
    named: list[tuple[int, int, str, str]] = []
    taken: dict[int, list[tuple[int, int]]] = {}
    for destination in link_destinations(lines[start:]):
        index = start + destination.line - 1
        taken.setdefault(index, []).append((destination.start, destination.end))
        path = destination.path
        if not destination.is_url and Path(path).suffix.casefold() == ".md":
            named.append((index, destination.start, destination.written, path))
    commands = fence_reads(lines, start)
    for index in range(start, len(lines)):
        links = taken.get(index, [])
        reads = commands.get(index)
        named.extend(
            (index, match.start(), match.group(0), match.group(0))
            for match in PROSE_REFERENCE.finditer(lines[index])
            if not any(left < match.end() and match.start() < right for left, right in links)
            and (reads is None or taken_from(reads, match.group(0)))
        )
    found: list[tuple[int, str, Path]] = []
    for index, _, reference, path in sorted(named, key=lambda name: name[:2]):
        base = naming
        if path.startswith(SKILL_DIR_PREFIX):
            base, path = directory, path[len(SKILL_DIR_PREFIX) :]
        found.append((index + 1, reference, linked_target(base / path)))
    return found


def linked_target(path: Path) -> Path:
    """`opened_path` of a path the skill's Markdown names; under a review's confinement, one it refuses is kept
    unresolved, normalized by its text alone, so the check that reads it is refused in turn and says why."""
    try:
        return opened_path(path)
    except Withheld:
        return Path(os.path.normpath(path))


def taken_from(reads: Counter[str], path: str) -> bool:
    """Whether `reads` holds one more read of `path`, which this takes from it."""
    if reads[path] <= 0:
        return False
    reads[path] -= 1
    return True


def fence_reads(lines: list[str], start: int) -> dict[int, Counter[str]]:
    """The Markdown paths a file command reads on each body line of a shell or PowerShell fence below the frontmatter,
    by the line's index, each as PROSE_REFERENCE reads it: on a line no file command reads a path on, none. A file
    command is one of SHELL_FILE_COMMANDS, which prints what it reads for the model, and the path is one it reads. A
    fence BASH_FENCES labels is read whole through the one Bash grammar, each line as CommonMark gives it to the
    fence's content, and its paths are those in the words, and the `<` redirections' targets, of each simple command
    that runs a file command, wherever Bash starts one and through each wrapper, eval, or shell's -c that runs it, as
    bash_programs reads it. Any other such fence, and a Bash fence the grammar refuses, or a here-document in it runs
    to its end of, or in which it finds a command a prompt starts, as runs_a_prompt reads one, is read by command
    line, as command_line_paths reads each: such a Bash fence a line of which BASH_PROMPT starts as a session whose
    commands prompted_commands reads, and any other by first_word_commands. A line outside such fences is not here:
    every path on it is read."""
    reads: dict[int, Counter[str]] = {}
    for fence in find_fences(lines):
        kind = fence_kind(fence)
        if fence.opener < start or kind not in ("bash", "first-word"):
            continue
        body = list(fence.body())
        reads.update((index, Counter()) for index in body)
        session = None
        if kind == "bash":
            found = grammar_paths("\n".join(fence.content(lines[index]) for index in body))
            if found is not None:
                for line, path in found:
                    reads[body[line - 1]][path] += 1
                continue
            session = prompted_commands(fence, lines, BASH_PROMPT, bash_syntax.awaits_more)
        any_case = not may_hold_output(fence, lines)
        for index, command in first_word_commands(fence, lines) if session is None else session:
            reads[index] = command_line_paths(command, any_case=any_case)
    return reads


def grammar_paths(text: str) -> list[tuple[int, str]] | None:
    """The paths file_command_paths reads in a Bash fence's text, or None where the grammar does not read it as a
    script: it refuses the text, a here-document in it runs to its end, or a command in it is one a prompt starts."""
    try:
        if open_here_document(text) or any(runs_a_prompt(command) for command in bash_syntax.simple_commands(text)):
            return None
        return file_command_paths(text)
    except BashSyntaxError:
        return None


def runs_a_prompt(command: Simple) -> bool:
    """Whether a simple command's program, past the assignments before it, is an unquoted `$` alone: a prompt written
    before a command, as in `$ cat a.md`, which the grammar reads as the program. A here-document's body and a quoted
    string are no command's words, so a `$ ` line inside one never makes the fence a session."""
    words = list(dropwhile(lambda word: word.assignment is not None, command.words))
    return bool(words) and words[0].literal == "$"


def command_line_paths(command: str, *, any_case: bool) -> Counter[str]:
    """The Markdown paths a command line read by its first word gives a file command to read, as PROSE_REFERENCE reads
    them: none unless first_word_runs_file_command reads its first word as one, and then each from that word to the
    line's first COMMAND_END, after which a path is a redirection's target, as in `> log.md`, or another command's, as
    in `| Out-File w.md`."""
    if not first_word_runs_file_command(command, any_case=any_case):
        return Counter()
    words = COMMAND_END.split(command, maxsplit=1)[0]
    return Counter(match.group(0) for match in PROSE_REFERENCE.finditer(words))


def file_command_paths(text: str) -> list[tuple[int, str]]:
    """Each Markdown path a Bash text gives a file command, one of SHELL_FILE_COMMANDS, to read, as PROSE_REFERENCE
    reads it in the source of a word, or of a `<` redirection's target, of a simple command that runs one, as
    bash_programs reads the programs a command runs; with the line, counted from 1, the path stands on. A path in
    another redirection's target, such as `> out.md`, or in a command that runs no file command, such as
    `gh pr create --body-file b.md`, is one the command writes or hands its program at run time. Raises
    BashSyntaxError where the grammar refuses the text, or a script eval or a shell's -c runs in it."""
    found: list[tuple[int, str]] = []
    for command in bash_syntax.simple_commands(text):
        programs = simple_command_programs(command)
        if not any(command_wrappers.bash_program(words[0]) in SHELL_FILE_COMMANDS for _, words in programs):
            continue
        inputs = [redirect.target for redirect in command.redirects if redirect.operator == "<" and redirect.target]
        for word in [*command.words, *inputs]:
            line, position = word.line, 0
            for match in PROSE_REFERENCE.finditer(word.raw):
                line += word.raw.count("\n", position, match.start())
                position = match.start()
                found.append((line, match.group(0)))
    return found


def linked_files(directory: Path, files: list[Path]) -> list[Path]:
    """Each Markdown file in the skill folder that the main or a doc file among `files`, or one found so, links, and
    `files` does not hold, as the walk passed over a folder it skips or a nested checkout: by its path in the folder,
    read through a reader bound to the folder."""
    reader = SnapshotReader(directory)
    root = opened_path(directory)
    known = {identity(path) for path in files}
    pending = list(files)
    found: list[Path] = []
    while pending:
        source = pending.pop(0)
        relative = posix(source.relative_to(directory))
        kind = category(Path(relative), directory)
        text = file_text(reader, source) if kind in ("main", "doc") else None
        if text is None:
            continue
        for _, _, target in markdown_links(directory, relative, kind, text):
            if not within(target, root) or identity(target) in known:
                continue
            path = directory.joinpath(*target.parts[len(root.parts) :])
            if not is_listed_file(reader, path):
                continue
            known.add(identity(target))
            found.append(path)
            pending.append(path)
    return found


def inventory(directory: Path) -> list[str]:
    require_kind(directory, "skill directory", str(directory), folder=True)
    reader = SnapshotReader(directory)
    files = folder_files(directory)
    lines: list[str] = []
    totals = {name: [0, 0, 0] for name in CATEGORIES}
    flags: list[str] = []
    texts: dict[str, tuple[str, str]] = {}
    unreadable: list[str] = []
    has_main = False
    kinds = {path: category(path.relative_to(directory), directory) for path in files}
    read = {path: measured(reader, path, kind) for path, kind in kinds.items()}
    markdown = [
        (path, text_lines(text))
        for path, (_, text) in read.items()
        if text is not None and kinds[path] in ("main", "doc")
    ]
    suites = [path for path, kind in kinds.items() if kind == "test"]
    kinds.update(dict.fromkeys(commanded_suites(directory, markdown, suites), "helper"))
    for path, (size, text) in read.items():
        relative = path.relative_to(directory)
        kind = kinds[path]
        has_main = has_main or kind == "main"
        if text is None and kind in ("main", "doc"):
            # The runtime still loads it, so it has no measured cost: no FILE line, and nothing in TOTAL.
            unreadable.append(f"UNREADABLE {posix(relative)} {NOT_UTF8}")
            continue
        tokens = estimate_tokens(text, kind)
        if kind != "test":
            lines.append(f"FILE {kind} {size} {tokens} {posix(relative)}")
        for index, value in enumerate((1, size, tokens)):
            totals[kind][index] += value
        if text is not None:
            texts[posix(relative)] = (kind, text)
            flags.extend(structure_flags(kind, text, posix(relative)))
    lines.extend(f"TOTAL {kind} {totals[kind][0]} {totals[kind][1]} {totals[kind][2]}" for kind in CATEGORIES)
    lines.append("TOTAL all " + " ".join(str(sum(totals[kind][i] for kind in CATEGORIES)) for i in range(3)))
    if not has_main:
        flags.insert(0, "NO_MAIN")
    return [
        *lines,
        *unreadable,
        *flags,
        *duplicate_flags(texts),
        *nested_flags(directory, texts),
        *outside_lines(directory, texts),
        *declared_lines(directory),
        *plugin_lines(directory),
    ]


def structure_flags(kind: str, text: str, relative: str) -> list[str]:
    """A body past the published line limit, or a long reference file without a table of contents."""
    lines = text_lines(text)
    if kind == "main":
        body = len(lines) - body_start(lines)
        return [f"BODY_OVER_500_LINES {body}"] if body > BODY_LINE_LIMIT else []
    if kind != "doc" or len(lines) <= DOC_TOC_LINE_LIMIT:
        return []
    # The first heading below the title at the document's top level, as document_headings reads it.
    for _, heading in document_headings(lines):
        if len(heading.group("marks")) >= 2:
            if CONTENTS_HEADING.fullmatch(heading.group("text")):
                return []
            break
    return [f"DOC_NO_TOC {len(lines)} {relative}"]


def nested_flags(directory: Path, texts: dict[str, tuple[str, str]]) -> list[str]:
    """Reference files reached only through another reference file; published guidance links each from SKILL.md. Links
    are read through `markdown_links`, as the measure reads them."""
    docs = {opened_path(directory / relative) for relative, (kind, _) in texts.items() if kind == "doc"}
    linked: set[Path] = set()
    for relative, (kind, text) in texts.items():
        if kind == "main":
            linked.update(target for _, _, target in markdown_links(directory, relative, kind, text))
    flags: list[str] = []
    for relative, (kind, text) in texts.items():
        if kind != "doc":
            continue
        source = opened_path(directory / relative)
        for number, reference, target in markdown_links(directory, relative, kind, text):
            if target != source and target in docs and target not in linked:
                flags.append(f"NESTED_REFERENCE {relative}:{number} {reference}")
    return flags


def outside_lines(directory: Path, texts: dict[str, tuple[str, str]]) -> list[str]:
    """Markdown the skill's own Markdown points to outside its folder: a read, and its cost, on every run. A path leads
    out by a leading `..`, a later one, or a link, to a folder or a file, that leads out of the folder, which the
    inventory passes over rather than sizing as a file of the folder."""
    root = opened_path(directory)
    lines: list[str] = []
    counted: dict[str, tuple[int, int]] = {}
    unreadable: dict[str, str] = {}
    for relative, (kind, text) in texts.items():
        if kind not in ("main", "doc"):
            continue
        for number, reference, target in markdown_links(directory, relative, kind, text):
            if within(target, root):
                continue
            where = f"{relative}:{number}"
            try:
                key = identity(target)
            except Withheld as refused:
                lines.append(f"OUTSIDE_UNREAD {where} {reference} {flat_text(refused.reason)}")
                continue
            if key in unreadable:
                continue
            try:
                present = is_outside_file(target)
            except Withheld as refused:
                lines.append(f"OUTSIDE_UNREAD {where} {reference} {flat_text(refused.reason)}")
                continue
            except OSError as exc:
                unreadable[key] = f"UNREADABLE {outside_path(root, target)} {exc.strerror or exc}"
                continue
            if not present:
                lines.append(f"OUTSIDE_MISSING {where} {reference}")
                continue
            if key not in counted:
                try:
                    data = outside_bytes(target)
                except OSError as exc:
                    unreadable[key] = f"UNREADABLE {outside_path(root, target)} {os_reason(exc)}"
                    continue
                outside = utf8_text(data)
                if outside is None:
                    unreadable[key] = f"UNREADABLE {outside_path(root, target)} {NOT_UTF8}"
                    continue
                counted[key] = (len(data), estimate_tokens(outside, "doc"))
            size, tokens = counted[key]
            lines.append(f"OUTSIDE_READ {where} {size} {tokens} {reference}")
    sizes = list(counted.values())
    lines.append(f"TOTAL outside {len(sizes)} {sum(size for size, _ in sizes)} {sum(tokens for _, tokens in sizes)}")
    return [*lines, *unreadable.values()]


def outside_path(root: Path, target: Path) -> str:
    """A file outside the skill folder, relative to the folder, or absolute on another drive."""
    try:
        return posix(Path(os.path.relpath(target, root)))
    except ValueError:
        return posix(target)


def source_root(directory: Path) -> Path | None:
    """The source tree a skill folder belongs to, which holds the skill's deploy metadata, or None; under a review's
    confinement it must lie in the snapshot, as the metadata file must be one the snapshot holds or lacks."""
    root = directory.parent.parent
    confine(root)
    confine(metadata_path(root, directory.name))
    return root if is_present(metadata_path(root, directory.name)) else None


# The metadata keys that hold a list of names, which the inventory reads.
NAME_LISTS = ("shared_deps", "skill_deps", "agent_deps", "tools", "optional_tools")


def read_metadata(root: Path, name: str) -> dict[str, object] | None:
    """A skill's deploy metadata in its source tree, or None when the file is missing, is not a JSON object, or holds
    a name list of another kind than a list of names, whose names cannot then be known. The file is read by
    skill_menu's read_examined_file through outside_bytes, which refuses a link and bounds the read, and a name list
    by its name_list, as the deployer's loader reads them, so a byte-order mark is passed over, and a null name list is
    none, as an absent one is."""
    confine(metadata_path(root, name))
    try:
        metadata = skill_menu.read_examined_file(metadata_path(root, name), outside_bytes)
    # ValueError covers a decode error, UnicodeError, an over-long integer, and nesting json_reader refuses
    except (OSError, ValueError):
        return None
    if not isinstance(metadata, dict):
        return None
    if any(skill_menu.name_list(metadata.get(key)) is None for key in NAME_LISTS):
        return None
    return metadata


def names(metadata: dict[str, object] | None, key: str) -> list[str]:
    """The names a metadata list holds, which read_metadata has checked, or none for a key that is absent."""
    value = (metadata or {}).get(key)
    return [name for name in value if isinstance(name, str)] if isinstance(value, list) else []


def metadata_path(root: Path, name: str) -> Path:
    return root / "deploy-meta" / f"{name}.json"


def unreadable_metadata(root: Path, name: str) -> bool:
    """Whether the skill has a metadata file read_metadata cannot read, whose names are then unknown rather than none,
    as opposed to no metadata file at all, a link to nothing included, which a stat that fails does not show."""
    confine(metadata_path(root, name))
    if read_metadata(root, name) is not None:
        return False
    try:
        return is_there(metadata_path(root, name))
    except OSError:
        return True


def skill_closure(root: Path, name: str) -> list[str]:
    """The skill and every skill its metadata's skill_deps reach, in the order the deployer's selection reaches them,
    through skill_menu's one walk of skill dependencies."""
    return skill_menu.closure([name], lambda current: names(read_metadata(root, current), "skill_deps"))


def declared_agents(directory: Path) -> dict[str, str] | None:
    """The agents a deployment of the skill installs, each with the skill that declares it in agent_deps, its own
    first: None outside a source tree, where no metadata says, and when a skill the closure reaches has metadata that
    cannot be read, which may declare any agent or dependency."""
    root = source_root(directory)
    if root is None:
        return None
    closure = skill_closure(root, directory.name)
    if any(unreadable_metadata(root, skill) for skill in closure):
        return None
    agents: dict[str, str] = {}
    for skill in closure:
        for agent in names(read_metadata(root, skill), "agent_deps"):
            agents.setdefault(agent, skill)
    return agents


def declared_lines(directory: Path) -> list[str]:
    """The skill's declared shared assets, skill dependencies, agents, and tools, when it is audited from its source
    tree: an agent a skill dependency declares is installed with the skill too, so it is named with that skill."""
    root = source_root(directory)
    if root is None:
        return []
    declared = read_metadata(root, directory.name)
    if declared is None:
        return [f"DECLARED_UNREADABLE {posix(metadata_path(root, directory.name))}"]
    agents = declared_agents(directory) or {}
    return [
        *(
            f"DECLARED_UNREADABLE {posix(metadata_path(root, skill))}"
            for skill in skill_closure(root, directory.name)[1:]
            if unreadable_metadata(root, skill)
        ),
        *(f"DECLARED shared {name}" for name in names(declared, "shared_deps")),
        *(f"DECLARED skill {name}" for name in names(declared, "skill_deps")),
        *(
            f"DECLARED agent {agent}" if skill == directory.name else f"DECLARED agent {agent} via {skill}"
            for agent, skill in agents.items()
        ),
        *(f"DECLARED tool {name}" for name in names(declared, "tools")),
        *(f"DECLARED optional-tool {name}" for name in names(declared, "optional_tools")),
    ]


def plugin_lines(directory: Path) -> list[str]:
    """Which plugins carry the skill: for a plugin's copy, its plugin and what that plugin carries beside it; in a
    source tree with a marketplace file, each plugin the source makes that carries it, or why none does."""
    plugin = plugin_of(directory)
    if plugin is not None:
        name, plugin_root = plugin
        plugin_skills = plugin_root / SKILLS_FOLDER
        confine(plugin_skills)
        entries = list(plugin_skills.iterdir())
        confine_listing(plugin_skills, [entry.name for entry in entries])
        skills = [
            child.name
            for child in sorted(entries, key=lambda path: path.name.casefold())
            if is_directory(child, other_is_absent=True) and child.name != directory.name and main_files(child)
        ]
        return [
            f"CARRIED_BY {name}",
            *(f"PLUGIN_CARRIES skill {skill}" for skill in skills),
            *(f"PLUGIN_CARRIES agent {agent}" for agent in defined_agents(directory)),
        ]
    root = source_root(directory)
    if root is None:
        return []
    marketplace = root / skill_menu.PLUGIN_MARKETPLACE
    confine(marketplace)
    try:
        if not is_present(marketplace):
            return []
    except OSError as exc:
        return [f"PLUGINS_UNREADABLE {posix(marketplace)} cannot be read: {exc.strerror or exc}"]
    # skill_menu reads source.json and every metadata file, so the menu is unread when the snapshot leaves any unread.
    confine(root / skill_menu.SOURCE_FILE)
    confine_listing(root / skill_menu.METADATA_FOLDER)
    try:
        carried, reasons = skill_menu.carriers(skill_menu.read_menu(root, outside_bytes), directory.name)
    except skill_menu.MenuError as exc:
        return [f"PLUGINS_UNREADABLE {exc}"]
    return [*(f"CARRIED_BY {name}" for name in carried), *(f"LEFT_OUT {item} {why}" for item, why in reasons.items())]


def trigger_scenario_lines(directory: Path, invocation: str) -> list[str]:
    """The trigger scenario a model-invocable skill's description is judged by, when the skill is audited from its
    source tree, TRIGGER_SCENARIO_UNREADABLE for a scenario file it cannot read, or NO_TRIGGER_SCENARIO when it has
    neither."""
    root = source_root(directory)
    if root is None or invocation != "model":
        return []
    scenarios = root / TRIGGER_SCENARIOS / directory.name
    confine(scenarios)
    present = is_directory(scenarios)
    if not present:
        confine_listing(scenarios)
    output = []
    for spec_file in listed_in_folders(scenarios, "scenario.json") if present else []:
        try:
            spec = examined_json(root, spec_file)
        except OSError as exc:
            output.append(f"TRIGGER_SCENARIO_UNREADABLE {posix(spec_file)} {os_reason(exc)}")
            continue
        # ValueError covers a decode error, UnicodeError, an over-long integer, and nesting json_reader refuses
        except ValueError as exc:
            output.append(f"TRIGGER_SCENARIO_UNREADABLE {posix(spec_file)} not JSON: {exc}")
            continue
        if not isinstance(spec, dict):
            output.append(f"TRIGGER_SCENARIO_UNREADABLE {posix(spec_file)} not a JSON object")
        elif spec.get("mode") == "trigger":
            lists = {key: spec.get(key, []) for key in ("requests", "near_misses", "unserved")}
            other = [key for key, value in lists.items() if not isinstance(value, list)]
            if other:
                output.append(f"TRIGGER_SCENARIO_UNREADABLE {posix(spec_file)} its {other[0]} is not a list")
                continue
            # The evaluator runs the neighbours' requests and then the unserved ones as the near misses.
            near_misses = len(lists["near_misses"]) + len(lists["unserved"])
            output.append(f"TRIGGER_SCENARIO {posix(spec_file)} {len(lists['requests'])} {near_misses}")
    return output or [f"NO_TRIGGER_SCENARIO {posix(scenarios)}"]


def duplicate_flags(texts: dict[str, tuple[str, str]]) -> list[str]:
    """Fenced blocks repeated in Markdown, and helper scripts copied into Markdown fences."""
    flags: list[str] = []
    first: dict[tuple[str, ...], str] = {}
    helpers = {
        path: "\n" + "\n".join(line.strip() for line in text_lines(text) if line.strip()) + "\n"
        for path, (kind, text) in texts.items()
        if kind == "helper"
    }
    for path, (kind, text) in texts.items():
        if kind not in ("main", "doc"):
            continue
        for line, body in normalized_blocks(text):
            if len(body) >= 2:
                if body in first:
                    flags.append(f"DUPLICATE_BLOCK {path}:{line} {first[body]}")
                else:
                    first[body] = f"{path}:{line}"
            if len(body) >= 3:
                needle = "\n" + "\n".join(body) + "\n"
                flags.extend(
                    f"INLINED_HELPER {path}:{line} {helper}" for helper, code in helpers.items() if needle in code
                )
    return flags


# --- tools ----------------------------------------------------------------------------------------


def line_references(line: str, language: str | None, names: list[str], allowed: list[str]) -> list[str]:
    """Tool names a single line uses, by the conservative rules in the module docstring."""
    if language in SHELL_FENCES | POWERSHELL_FENCES:
        return [name for name in SHELL_TOOLS if name in allowed] or ["Bash"]
    spans = [] if language is not None else [span.text.strip().strip("\"'") for span in code_spans(line)]
    # The line's words are read once for every name, since a skill may name as many tools as it has room for.
    used = {head.group() for span in spans if (head := SPAN_HEAD.match(span)) is not None}
    used |= {word.group() for word in TOOL_WORD.finditer(line) if uses_tool(line, word.group(), word.end())}
    return [name for name in names if name in used or (name in line and names_tool(line, name))]


def uses_tool(line: str, name: str, end: int) -> bool:
    """Whether a tool's whole name that ends at `end` in the line is a use of it outside a code span: a call, the name
    of a tool, or one no other word is."""
    return name in CONTEXT_FREE_TOOLS or name.startswith("mcp__") or TOOL_CALLED.match(line, end) is not None


def names_tool(line: str, name: str) -> bool:
    """Whether the line uses the tool, whose name may be no one word, as a grant of `mcp__server__*` gives."""
    start = line.find(name)
    while start >= 0:
        end = start + len(name)
        whole = not TOOL_WORD.fullmatch(line[start - 1 : start]) and not TOOL_WORD.match(line, end)
        if whole and uses_tool(line, name, end):
            return True
        start = line.find(name, start + 1)
    return False


def blanked(text: str, stretches: Iterable[tuple[int, int]]) -> str:
    """The text with each stretch, given in the order they start, blanked, keeping every other column in place."""
    pieces: list[str] = []
    kept = 0
    for start, end in stretches:
        if end > kept:
            pieces += [text[kept:start], " " * (end - max(start, kept))]
            kept = end
    return "".join([*pieces, text[kept:]])


def without_subagent_prompts(line: str) -> str:
    """The line with any prompt it hands a subagent blanked, keeping every other column in place."""
    if DELEGATION.search(line):
        spans = {span.start: span.end for span in code_spans(line)}
        prompts: list[tuple[int, int]] = []
        reached = 0
        for lead in SUBAGENT_PROMPT_LEAD.finditer(line):
            start = lead.end("blanks")
            end = spans.get(start)
            # A quote inside the prompt before it opens none of its own.
            if end is None and start >= reached and (quoted := QUOTED_PROMPT.match(line, start)) is not None:
                end = quoted.end()
            if end is not None:
                prompts.append((start, end))
                reached = max(reached, end)
        line = blanked(line, prompts)
    return line


def negated_ranges(line: str) -> list[tuple[int, int]]:
    """The column ranges each negator in the line reaches, by the rule above NEGATOR."""
    # A dot in a code span ends no clause.
    masked = blanked(line, [(span.text_start, span.end - span.run) for span in code_spans(line)])
    bounds = [0, *(match.end() for match in CLAUSE_END.finditer(masked)), len(masked)]
    ranges: list[tuple[int, int]] = []
    for start, end in pairwise(bounds):
        subordinators = [match.end() for match in SUBORDINATOR.finditer(masked, start, end)]
        closings = [*(match.start() for match in SUBORDINATE_END.finditer(masked, start, end)), end]
        closing = 0
        for negator in NEGATOR.finditer(masked, start, end):
            # The first subordinate clause that no comma closes before the negator is the one that holds it.
            while closings[closing] <= negator.start():
                closing += 1
            opened = bisect_right(subordinators, closings[closing - 1]) if closing else 0
            held = opened < len(subordinators) and subordinators[opened] <= negator.start()
            ranges.append((negator.end(), closings[closing] if held else end))
    return ranges


def nearest_negations(ranges: list[tuple[int, int]], places: Iterable[int]) -> Iterator[int | None]:
    """For each place, in ascending order, where the last range negated_ranges gives that holds it starts, or None. A
    range that starts earlier governs nothing at the place that this one does not, since what governs lies between
    the negator and the place."""
    waiting = deque(ranges)
    open_ranges: list[tuple[int, int]] = []
    for place in places:
        while waiting and waiting[0][0] <= place:
            open_ranges.append(waiting.popleft())
        while open_ranges and open_ranges[-1][1] <= place:
            open_ranges.pop()
        yield open_ranges[-1][0] if open_ranges else None


def affirmed(pattern: re.Pattern[str], line: str) -> bool:
    """Whether the line names an action of the pattern that no negation governs."""
    ranges = negated_ranges(line)
    headed = {start: opening_ends(GOVERNED_DIRECTLY.match(line, start)) for start, _ in ranges}
    listed = {end for opening in GOVERNED_LIST_ITEM.finditer(line) for end in opening_ends(opening)}
    actions = [match.start() for match in pattern.finditer(line)]
    return any(
        start is None or not (action in headed[start] or action in listed)
        for action, start in zip(actions, nearest_negations(ranges, actions), strict=True)
    )


def opening_ends(opening: re.Match[str] | None) -> set[int]:
    """Where a word an opening governs may start: at its end, or where the blanks it opens with end."""
    return set() if opening is None else {opening.end(1), opening.end()}


def first_uses(body: list[str], start: int, allowed: list[str]) -> tuple[dict[str, int], dict[str, int]]:
    """Each tool the body names, and each allowed one its prose implies, with the first file line that does."""
    text = "\n".join(body)
    names = {*KNOWN_TOOLS, *allowed, *MCP_TOOL.findall(text)}
    # A name that is no one word, such as a grant of `mcp__server__*`, is looked for only when the body holds it.
    phrases = [name for name in dict.fromkeys(allowed) if not TOOL_WORD.fullmatch(name) and name in text]
    implied = [name for name in allowed if name in IMPLIED_BY]
    languages, _ = parse_fences(body)
    first_use: dict[str, int] = {}
    first_implied: dict[str, int] = {}
    for offset, (line, language) in enumerate(zip(body, languages, strict=True)):
        if language is None:
            line = without_subagent_prompts(line)
        words = [word for word in dict.fromkeys(TOOL_WORD.findall(line)) if word in names]
        for name in line_references(line, language, [*words, *phrases], allowed):
            first_use.setdefault(name, start + offset + 1)
        if language is None:
            for name in implied:
                if affirmed(IMPLIED_BY[name], line):
                    first_implied.setdefault(name, start + offset + 1)
    return first_use, first_implied


def tools(path: Path) -> list[str]:
    require_kind(path, "skill file", str(path), folder=False)
    text = require_text(path, SnapshotReader(path.parent))
    try:
        lines = frontmatter.document_lines(text)
        found = frontmatter.split(lines)
        document = frontmatter.Frontmatter(found[0] if found else [])
        model = document.string_unless_null("model")
        allowed = parse_allowed_tools(document.value_unless_null("allowed-tools"))
        entries = allowed_entries(document.value_unless_null("allowed-tools"))
        listed = listing(document)
        invoked = invocation(document)
    except frontmatter.FrontmatterError as exc:
        raise InputError(f"{posix(path)}: {exc}") from exc
    start = found[1] if found else 0
    body = lines[start:]
    first_use, first_implied = first_uses(body, start, allowed or [])
    output = [f"MODEL {model or 'none'}"]
    if is_main_name(path):
        output += setting_lines(path.parent)
    # The runtime derivation reads each grant whole, as validation does, since a pattern can show a need.
    grants = [entry_text(name, pattern) for name, pattern in entries]
    output += [*listed, *scenario_and_runtime_lines(path.parent, grants, invoked)]
    output += [f"ALLOWED {name}" for name in allowed] if allowed is not None else ["NO_ALLOWED_TOOLS"]
    used = sorted(first_use.items(), key=lambda item: (item[1], item[0]))
    output += [f"USED {name} {line}" for name, line in used]
    unknown = unknown_fence_commands(body, start)
    may_use = {
        name
        for name, pattern in entries
        if name in SHELL_TOOLS and any(covers(pattern, part) for _, line in unknown for part in command_parts(line))
    }
    if allowed is not None:
        implied = [name for name in allowed if name in first_implied and name not in first_use]
        output += [f"IMPLIED {name} {first_implied[name]}" for name in implied]
        unused = [name for name in allowed if name not in first_use and name not in implied]
        output += [f"UNUSED_ALLOWED {name}" for name in unused if name not in may_use]
        output += [f"MISSING_ALLOWED {name} {line}" for name, line in used if name not in allowed]
    # A command prompts or expands whether or not the skill grants anything, so its lines need no allowed-tools.
    commands = sorted(fence_commands(body, start) + span_commands(body, start))
    output += grant_findings(entries, commands, repository_code_commands(path.parent, commands))
    output += granted_repository_code(entries, unknown, repository_code_commands(path.parent, unknown))
    if allowed is not None:
        if "INVOCATION hidden" in listed:
            output += ["HIDDEN_ALLOWED"] if allowed else []
        else:
            output += idle_findings(entries, shown_commands(body, start))
    return output


def invocation(document: frontmatter.Frontmatter) -> str:
    """Who may start the skill: model, user-only (disable-model-invocation: true), or hidden (also
    user-invocable: false). The INVOCATION line prints it, and a caller takes it from here, never by splitting that
    line back into fields."""
    if not document.user_only():
        return "model"
    return "hidden" if (document.string("user-invocable") or "").strip().casefold() == "false" else "user-only"


def listing(document: frontmatter.Frontmatter) -> list[str]:
    """What every session loads for this skill: its description, unless model invocation is disabled."""
    text = (document.string_unless_null("description") or "").strip()
    model_invocable = not document.user_only()
    lines = [f"DESCRIPTION {len(text)} {-(-len(text) // 4)}", f"INVOCATION {invocation(document)}"]
    if model_invocable and text:
        lines.append(f"DESCRIPTION_LEAD {description_lead(text)}")
    if model_invocable and INTERNAL_WORDING.search(text):
        lines.append("INTERNAL_LISTED")
    return lines


def description_lead(text: str) -> str:
    """The description's first sentence on one line: what a runtime that shortens a long listing keeps longest."""
    end = SENTENCE_END.search(text)
    return flat_text(text[: end.end()] if end else text)


# --- scan -----------------------------------------------------------------------------------------


def inline_code(line: str, code_line: bool = True) -> bool:
    """Whether a line runs an interpreter on code written in the command rather than a script file: Python told -c or
    - (the program read from a pipe or a here-document), Node told -e or -p, or PowerShell told -Command or
    -EncodedCommand, or Windows PowerShell given a command as its first word that is no parameter, each read by the
    options its program takes before the code. On a prose line, `code_line` False, that first word is not read, since
    prose names Windows PowerShell before ordinary words; the scan reads each code span of the line again as code."""
    for match in INTERPRETER.finditer(line):
        words: list[str] = []
        for word in INTERPRETER_WORD.findall(line, match.end()):
            if word in ("|", ";", "&", "`", ")"):
                break
            words.append(word.strip("\"'"))
        program = match.group(1).casefold()
        if program == "node":
            found = node_inline_code(words)
        elif program in POWERSHELL_PROGRAMS:
            found = powershell_inline_code(words, positional_command=code_line and program == "powershell")
        else:
            found = python_inline_code(list(dropwhile(LAUNCHER_VERSION.fullmatch, words)) if program == "py" else words)
        if found:
            return True
    return False


def generated_code(line: str, code_line: bool) -> bool:
    """Whether a line runs an interpreter on code it holds (inline_code): a code line read whole, a prose line read
    whole and then each of its code spans read as code."""
    return inline_code(line, code_line) or (not code_line and any(inline_code(span.text) for span in code_spans(line)))


def python_inline_code(words: list[str]) -> bool:
    """Whether Python's arguments run code they hold: -c, alone or ending a group of flags such as -Bc, or - for the
    program on standard input, before any script or -m."""
    rest = iter(words)
    for word in rest:
        if word == "-":
            return True
        if not word.startswith("-") or word == "--":
            return False
        if word.startswith("--"):
            if word in PYTHON_LONG_VALUE_OPTIONS:
                next(rest, None)
            continue
        for position, flag in enumerate(word[1:], start=1):
            if flag in "cm":
                return flag == "c"
            if flag in PYTHON_VALUE_OPTIONS:
                if position == len(word) - 1:
                    next(rest, None)
                break
    return False


def node_inline_code(words: list[str]) -> bool:
    """Whether Node's arguments run code they hold, by -e or -p, alone or in a group, or their long forms, or - for
    the program on standard input, before any script. The word after an option NODE_VALUE_OPTIONS does not hold may be
    its value or the script, so it is read as the script only when it has a script's suffix. `node --no-warnings serve
    -p` is so read as running code, a cue too many rather than one missed."""
    rest = iter(words)
    may_be_value = False
    for word in rest:
        name = node_option_name(word)
        if word == "-" or name in NODE_INLINE_OPTIONS:
            return True
        if word == "--":
            return False
        if not word.startswith("-"):
            if not may_be_value or SCRIPT_FILE.fullmatch(word):
                return False
            may_be_value = False
        elif name in NODE_VALUE_OPTIONS and "=" not in word:
            next(rest, None)
            may_be_value = False
        elif not word.startswith("--") and ("e" in word or "p" in word):
            return True
        else:
            may_be_value = "=" not in word
    return False


def powershell_inline_code(words: list[str], positional_command: bool = False) -> bool:
    """Whether PowerShell's parameters run a command they hold, as ejryan89-skill-core's powershell_startup reads them:
    -Command, -CommandWithArgs, or -EncodedCommand before any -File, or, given `positional_command`, Windows
    PowerShell's first word that is neither a parameter nor a parameter's value, which it runs as -Command's."""
    return isinstance(startup_command(words, positional_command=positional_command), StartupCommand)


def decomposes_a_value(line: str) -> bool:
    """Whether the line shows a printed value with a space and then names two of its parts, by DECOMPOSED_VALUE."""
    for match in DECOMPOSED_VALUE.finditer(line):
        if sum(part in match.group(1) for part in VALUE_PART.findall(match.group(2))) >= 2:
            return True
    return False


def given_path(path: Path) -> Path:
    """A path the user names as the system opens it (`path_containment.named_path`), the user's own choice of where to
    look, before any reader is bound to it: a reader judges each path below its tree as written, so a folder named
    through a `..` would hold no path it lets through."""
    confine(path)
    return named_path(path)


def is_given_folder(path: Path) -> bool:
    """Whether a path the user names to scan is a folder, which a reader is then bound to; a folder whose stat fails
    raises, never read as a file to scan."""
    confine(path)
    return is_directory(path, other_is_absent=True)


def is_markdown_name(name: str) -> bool:
    """Whether a file of the name is Markdown, the main or a doc file of a skill folder, as `category` reads one."""
    return Path(name).suffix.casefold() == ".md"


def scanned_files(path: Path) -> list[Path]:
    """A file as given, or a skill folder's main file followed by every doc file inventory lists."""
    if not is_given_folder(path):
        return [path]
    files = folder_files(path, is_markdown_name)
    main = [file for file in files if category(file.relative_to(path), path) == "main"]
    if not main:
        raise InputError(f"no SKILL.md in {posix(path)}")
    return [*main, *(file for file in files if category(file.relative_to(path), path) == "doc")]


def not_a_file(path: Path) -> bool:
    """Whether something other than a file is at a path the user names to scan: not nothing, and not a link to nothing,
    which file_presence reads as nothing there. A stat that fails raises."""
    confine(path)
    try:
        is_present(path)
    except NotAFile:
        return True
    return False


def is_given_file(path: Path) -> bool:
    """Whether a file is at a path the user names to scan, following its links, the user's own choice of what to read;
    `not_a_file` has refused anything else there."""
    confine(path)
    return is_present(path)


def scanned_texts(given: list[Path]) -> list[tuple[Path, str]]:
    """Each file scan reads, with its text: a folder's files, as `scanned_files` lists them, through a reader bound to
    the folder, and a file the user names, read as named."""
    folders = {path: SnapshotReader(path) for path in given if is_given_folder(path)}
    named = [path for path in given if path not in folders]
    # Something other than a file is named so, never as not found, a link to nothing is not found, as file_presence
    # reads it, and a stat that fails raises.
    if wrong := [posix(path) for path in named if not_a_file(path)]:
        raise InputError("not a file: " + listed_names(wrong, line=str))
    if missing := [posix(path) for path in named if not is_given_file(path)]:
        raise InputError("file not found: " + listed_names(missing, line=str))
    return [
        (file, require_text(file, folders[path]) if path in folders else required_text(file, outside_bytes))
        for path in given
        for file in scanned_files(path)
    ]


def scan(given: list[Path], *, compare_status: bool = True) -> list[str]:
    """The cues, the delegation lines, the agent lines, the runtime prompt samples, and, unless `compare_status` is
    false, which only a review's input passes, the status lines of each file or folder given."""
    scanned = scanned_texts(given)
    paths = [path for path, _ in scanned]
    texts = [text for _, text in scanned]
    output: list[str] = []
    runtime_prompts: list[tuple[Path, int]] = []
    for path, text in zip(paths, texts, strict=True):
        lines = text_lines(text)
        if path.suffix.casefold() == ".md":
            start = body_start(lines)
            languages, _ = parse_fences(lines)
        else:
            start, languages = 0, [path.suffix.casefold().lstrip(".") or "text"] * len(lines)
        unknown = unknown_fences(lines) if path.suffix.casefold() == ".md" else {}
        file_commands, unread = shell_file_commands(path, text, lines, start)
        for index in range(start, len(lines)):
            line, language = lines[index], languages[index]
            if index in unread:
                output.append(f"BASH_UNREADABLE {posix(path)} {index + 1} {unread[index]}")
            if index in unknown:
                output.append(f"CUE {posix(path)} {index + 1} {UNKNOWN_FENCE_CUE} {unknown[index]}")
            text = line.strip()
            if not text:
                continue
            cues = [
                name
                for name, pattern in CUES
                if pattern.search(line) or (name == "generated-code" and generated_code(line, language is not None))
            ]
            cues += [
                name
                for name, pattern in PROSE_CUES
                if pattern.search(line) or (name == "parsed-output" and decomposes_a_value(line))
            ]
            if language is not None:
                cues = [cue for cue in cues if cue in CODE_CUES]
            shell = (
                index in file_commands
                if language is not None
                else any(SPAN_SHELL_COMMAND.match(span.text.strip()) for span in code_spans(line))
            )
            if shell:
                cues.append(SHELL_FILE_CUE)
            if language is None and starts_subagent(line):
                cues.append(AGENT_CUE)
            if "wide-glob" in cues and "head_limit" in line:
                cues.remove("wide-glob")
            excerpt = text if len(text) <= 160 else text[:157] + "..."
            output.extend(f"CUE {posix(path)} {index + 1} {cue} {excerpt}" for cue in cues)
        if path.suffix.casefold() == ".md":
            found, prompts = delegation_lines(path, lines, languages, start)
            output.extend(found)
            runtime_prompts += [(path, line) for line in prompts]
    return (
        output
        + [line for path in given if is_given_folder(path) for line in agent_lines(path)]
        + sample_lines(runtime_prompts)
        + [line for path in given if compare_status and is_given_folder(path) for line in compared_status(path)]
    )


def compared_status(folder: Path) -> list[str]:
    """`status_lines` of a skill folder, or, when a review's confinement refuses a read the comparison needs, the line
    that withholds it."""
    try:
        return status_lines(folder)
    except Withheld as refused:
        return [withheld_line("status-lines", refused.stated)]


def unknown_fences(lines: list[str]) -> dict[int, str]:
    """The label as written, or `none`, of each fence whose label is unknown, by the index of its opening line."""
    return {
        fence.opener: fence.language or "none" for fence in find_fences(lines) if fence_kind(fence) == UNKNOWN_FENCE
    }


def shell_file_commands(path: Path, text: str, lines: list[str], start: int) -> tuple[set[int], dict[int, str]]:
    """The indices of the lines on which a shell command of the file that runs one of SHELL_FILE_COMMANDS starts, and
    the reason for each Bash fence it cannot read, by the index of the fence's opening line: the grammar refuses it, or
    a here-document in it is still open where the fence ends. A Markdown file's Bash is each fence below its
    frontmatter that BASH_FENCES labels, read whole, as a model running it reads it, each line as CommonMark gives it
    to the fence's content; a fence whose label is unknown is read the same way when it is Bash the grammar reads, but
    for a command's name, read as written, and holds no Bash otherwise, as it may hold none. A fence FIRST_WORD_FENCES
    labels runs the program the first word of each line first_word_file_command_lines reads names. A Bash script is its
    whole text, on the lines `lines` splits it into. Any other file, and a fence of any other kind, holds no shell
    command."""
    if path.suffix.casefold() != ".md":
        if path.suffix.casefold() not in BASH_SUFFIXES:
            return set(), {}
        try:
            numbers = file_command_lines(text)
        except BashSyntaxError as exc:
            return set(), {0: str(exc)} if lines else {}
        # Bash counts a script's lines at LF alone, and scan places a line where text_lines breaks it: the line of the
        # place Bash starts a command's line on, read over both line starts once.
        starts, lines_at = line_starts(text, LINE_FEED), line_starts(text)
        return {line_index(lines_at, starts[number - 1]) for number in numbers}, {}
    found: set[int] = set()
    unread: dict[int, str] = {}
    for fence in find_fences(lines):
        kind = fence_kind(fence)
        if fence.opener >= start and kind == "first-word":
            found.update(first_word_file_command_lines(fence, lines))
        if fence.opener < start or kind not in ("bash", UNKNOWN_FENCE):
            continue
        body = list(fence.body())
        content = "\n".join(fence.content(lines[index]) for index in body)
        try:
            numbers = file_command_lines(content, any_case=not may_hold_output(fence, lines))
            if open_here_document(content):
                raise BashSyntaxError("a here-document is still open where the fence ends")
        except BashSyntaxError as exc:
            if kind == "bash":
                unread[fence.opener] = str(exc)
            continue
        found.update(body[number - 1] for number in numbers)
    return found, unread


def first_word_file_command_lines(fence: Fence, lines: list[str]) -> set[int]:
    """The indices of the body lines of a FIRST_WORD_FENCES fence whose first word names one of SHELL_FILE_COMMANDS,
    each line as CommonMark gives it to the fence's content. A session runs the lines session_commands reads, each
    without its prompt; any other fence runs every line, after its blanks and any `$ ` or `> ` prompt, since the other
    labels name a script. A continuation line's first word is read as a command name though it may be an argument of
    the command it continues, as `  head` after `$ git log --author \\`. A first word is matched in any case, but in
    a fence that may hold output, as may_hold_output reads one, as written."""
    any_case = not may_hold_output(fence, lines)
    return {
        index
        for index, text in first_word_commands(fence, lines)
        if first_word_runs_file_command(text, any_case=any_case)
    }


def may_hold_output(fence: Fence, lines: list[str]) -> bool:
    """Whether a line that is no command may stand among the lines read as a fence's commands: in a session's fence
    that shows no prompt to tell the two apart, or one whose label is unknown, where `Find the file` may be output or
    text."""
    if fence.language.casefold() in SESSION_FENCES:
        return session_commands(fence, lines, bash_syntax.awaits_more) is None
    return fence_kind(fence) == UNKNOWN_FENCE


def first_word_commands(fence: Fence, lines: list[str]) -> list[tuple[int, str]]:
    """The command lines of a fence read by its first word, by index, each as CommonMark gives it to the fence's
    content without its prompt: a session's, as session_commands reads them, and otherwise every body line, after its
    blanks and any `$ ` or `> ` prompt."""
    commands = session_commands(fence, lines, bash_syntax.awaits_more)
    if commands is None:
        commands = [(index, LINE_PROMPT.sub("", fence.content(lines[index]), count=1)) for index in fence.body()]
    return commands


def first_word_runs_file_command(command: str, *, any_case: bool) -> bool:
    """Whether a command of a FIRST_WORD_FENCES fence, without its prompt, starts with one of SHELL_FILE_COMMANDS
    after its blanks, by its file name without `.exe`: in any case when `any_case` is set, as PowerShell and cmd find
    a program, and Bash and fish one in a folder that ignores case, and as written otherwise."""
    words = command.split()
    if not words:
        return False
    name = program_name(PureWindowsPath(words[0]).name)
    return (name.casefold() if any_case else name) in SHELL_FILE_COMMANDS


def open_here_document(text: str) -> bool:
    """Whether a here-document in a Bash text runs to the text's end, with no delimiter line closing it."""
    return any(
        not document.closed
        for command in bash_syntax.every_command(text)
        for document in bash_syntax.here_documents(command)
    )


def file_command_lines(text: str, *, any_case: bool = True) -> set[int]:
    """The line each command Bash runs for a text that runs one of SHELL_FILE_COMMANDS, in any case or only as written,
    starts on, counted from 1. Raises BashSyntaxError where the grammar refuses the text, or the script eval, a shell's
    -c, or a trap's action runs in it."""
    return {
        line
        for line, words in bash_programs(text)
        if command_wrappers.bash_program(words[0]) in SHELL_FILE_COMMANDS
        and (any_case or program_name(words[0].rpartition("/")[2]) in SHELL_FILE_COMMANDS)
    }


def bash_programs(text: str) -> list[tuple[int, list[str]]]:
    """Each program a Bash text runs, as the one Bash grammar reads it, with the line its command starts on, counted
    from 1, and its words from the program's name, each part only running settles as git_subcommands' UNREAD_PART:
    every simple command's, wherever Bash starts one, past its assignments, and the program each wrapper of
    command_wrappers' catalogue runs, and each the script eval, a shell's -c, or a trap's action runs, on the line of
    the command that runs it. Raises BashSyntaxError where the grammar refuses the text, or such a script: an eval
    script or trap action the grammar refuses, which Bash refuses only when it runs it, is refused as the script's own
    text would be."""
    return [found for command in bash_syntax.simple_commands(text) for found in simple_command_programs(command)]


def simple_command_programs(command: Simple) -> list[tuple[int, list[str]]]:
    """Each program a simple command runs, as command_programs reads it from the command's words, each part only
    running settles as git_subcommands' UNREAD_PART."""
    return command_programs(command, bash_syntax.command_words(command, git_subcommands.UNREAD_PART))


def command_programs(command: Simple, words: list[str]) -> list[tuple[int, list[str]]]:
    """Each program a simple command runs, given its words from its program's name, as `bash_programs` reads it, and
    each the action a trap sets runs, read as eval's script is, a part only running settles as one word; a -c script
    that is UNREAD_PART alone runs none this can see. A program command_wrappers.unwrapped cannot read is named by
    its one UNREAD_PROGRAM word, as `<unread> timeout --sig` or `<unread> source runs a file's commands`, after which
    nothing more is read."""
    found: list[tuple[int, list[str]]] = []
    while words:
        found.append((command.line, words))
        if words[0].startswith(command_wrappers.UNREAD_PROGRAM):
            break
        head, rest = words[0], words[1:]
        name = command_wrappers.bash_program(head)
        if head == "eval":
            return found + [(command.line, inner) for _, inner in bash_programs(" ".join(rest))]
        if head == "trap":
            action = command_wrappers.trap_action(rest)
            return found + ([] if action is None else [(command.line, inner) for _, inner in bash_programs(action)])
        if name in command_wrappers.SCRIPT_SHELLS:
            index = command_wrappers.shell_script_index(rest)
            if index is None or rest[index] == git_subcommands.UNREAD_PART:
                return found
            return found + [(command.line, inner) for _, inner in bash_programs(rest[index])]
        words = command_wrappers.unwrapped([name, *rest])
    return found


def delegation_lines(
    path: Path, lines: list[str], languages: list[str | None], start: int
) -> tuple[list[str], list[int]]:
    """Delegations whose reply is never bounded, and subagent prompts that a script writes at runtime, with the line
    number of each runtime prompt carried beside the printed lines, never read back from them: a path holding a space
    would move every later field."""
    output: list[str] = []
    prompts: list[int] = []
    prose = [index for index in range(start, len(lines)) if languages[index] is None]
    delegations = [index for index in prose if starts_subagent(lines[index])]
    if delegations and not any(REPLY_BOUND.search(lines[index]) for index in prose):
        text = lines[delegations[0]].strip()
        excerpt = text if len(text) <= 160 else text[:157] + "..."
        output.append(f"CUE {posix(path)} {delegations[0] + 1} {SUBAGENT_REPLY_CUE} {excerpt}")
    for index in prose:
        if not RUNTIME_PROMPT.search(lines[index]):
            continue
        writer = next(
            (
                match.group(0)
                for earlier in range(index - 1, -1, -1)
                if languages[earlier] is not None
                for match in [SCRIPT_PATH.search(lines[earlier])]
                if match
            ),
            "unknown",
        )
        output.append(f"RUNTIME_PROMPT {posix(path)} {index + 1} {writer}")
        prompts.append(index + 1)
    return output, prompts


def skill_folder(path: Path) -> Path | None:
    """The skill folder a scanned file belongs to: the nearest folder above it that holds SKILL.md, named as the
    file is, so a relative path stays relative."""
    for folder in path.parents:
        folder = folder if folder.name else opened_path(folder)
        confine(folder)
        if main_files(folder):
            return folder
    return None


def samples_root(folder: Path) -> Path | None:
    """The source tree that keeps a skill's runtime prompt samples, or None: a shipped skill's, which holds its deploy
    metadata, or, for a repository skill under .claude/skills, the checkout holding it when that is a skill source
    tree, which holds the source file; under a review's confinement it must lie in the snapshot."""
    root = source_root(folder)
    if root is not None or folder.parent.name != "skills" or folder.parent.parent.name != ".claude":
        return root
    checkout = folder.parent.parent.parent
    confine(checkout / skill_menu.SOURCE_FILE)
    return checkout if is_present(checkout / skill_menu.SOURCE_FILE) else None


def sample_lines(runtime_prompts: list[tuple[Path, int]]) -> list[str]:
    """Measure the rendered sample of each runtime prompt once per skill, or say why a prompt has none."""
    output: list[str] = []
    measured: set[Path] = set()
    for path, line in runtime_prompts:
        folder = skill_folder(path)
        root = None if folder is None else samples_root(folder)
        if folder is None or root is None:
            output.append(f"RUNTIME_PROMPT_UNSAMPLED {posix(path)} {line} not in a skill source tree")
            continue
        samples_folder = root / RUNTIME_PROMPT_SAMPLES / folder.name
        confine(samples_folder)
        present = is_directory(samples_folder)
        if not present:
            confine_listing(samples_folder)
        samples = listed_entries(samples_folder, "*.txt") if present else []
        if not samples:
            output.append(f"RUNTIME_PROMPT_UNSAMPLED {posix(path)} {line} no sample under {posix(samples_folder)}")
        elif samples_folder not in measured:
            measured.add(samples_folder)
            for sample in samples:
                output.extend(measure_sample(root, sample))
    return output


def measure_sample(root: Path, sample: Path) -> list[str]:
    """A rendered prompt's estimate, the source files it has the subagent read, and whether it bounds the reply."""
    text = required_text(sample, outside_bytes)
    output = [f"RUNTIME_PROMPT_SAMPLE {posix(sample)} {estimate_tokens(text, 'doc')}"]
    named = {match.group(1).replace("\\", "/").rstrip(".,;:)") for match in SAMPLE_SOURCE_PATH.finditer(text)}
    for relative in sorted(named):
        target = root / relative
        if target.suffix.casefold() not in HELPER_SUFFIXES and is_outside_file(target):
            tokens = estimate_tokens(required_text(target, outside_bytes), "doc")
            output.append(f"RUNTIME_PROMPT_READ {posix(sample)} {relative} {tokens}")
    output.append(f"REPLY_BOUNDED {posix(sample)} {'yes' if REPLY_BOUND.search(text) else 'no'}")
    return output + sample_shape_cues(sample, text_lines(text))


def sample_shape_cues(sample: Path, lines: list[str]) -> list[str]:
    """Candidates in a rendered prompt's order and wording: the first text after a reply line that ends the output
    contract, each line marking untrusted data after the contract starts, and each line with capitalised emphasis."""
    contract = next((index for index, line in enumerate(lines) if OUTPUT_CONTRACT.search(line)), None)
    replies = [index for index, line in enumerate(lines) if REPLY_BOUND.search(line)]
    found: list[tuple[int, str]] = []
    if contract is not None and replies and replies[-1] > contract:
        after = next((index for index in range(replies[-1] + 1, len(lines)) if lines[index].strip()), None)
        if after is not None:
            found.append((after, AFTER_REPLY_CUE))
    if contract is not None:
        found += [
            (index, UNTRUSTED_AFTER_CONTRACT_CUE)
            for index in range(contract + 1, len(lines))
            if UNTRUSTED_DATA.search(lines[index])
        ]
    found += [(index, EMPHASIS_CUE) for index, line in enumerate(lines) if EMPHASIS.search(line)]
    output = []
    for index, cue in sorted(found):
        text = lines[index].strip()
        excerpt = text if len(text) <= 160 else text[:157] + "..."
        output.append(f"CUE {posix(sample)} {index + 1} {cue} {excerpt}")
    return output


# --- status lines ---------------------------------------------------------------------------------


@dataclass
class ScriptFacts:
    """What a script's text shows it prints and exits with."""

    words: set[str] = field(default_factory=set)  # every status word its strings hold, anywhere in them
    prefixes: set[str] = field(default_factory=set)  # a word's start a formatted value completes, such as CONFIG_
    lines: dict[str, int] = field(default_factory=dict)  # the word each line it prints starts with, and where
    codes: set[int] = field(default_factory=lambda: {0})
    # each exit whose code is an expression the reading cannot settle, by its line and the expression as written
    unread: list[tuple[int, str]] = field(default_factory=list)


def docstring_ids(tree: ast.Module) -> set[int]:
    """The string constants that are a module's, a class's, or a function's docstring, which print nothing."""
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def last_name(node: ast.expr) -> str:
    """The name a callable expression ends with: an attribute's, a name's own, or "" for any other expression."""
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ""


def call_name(node: ast.AST | None) -> str:
    return last_name(node.func) if isinstance(node, ast.Call) else ""


class FollowedTooDeep(Exception):
    """A chain of bindings, partials, getattrs, or own functions longer than the reader follows."""


@dataclass(frozen=True)
class CallTarget:
    """A function a call may run, as written where the script names it, with the arguments a functools.partial gives
    it ahead of the call's own; `chosen` when a value chooses whether the call runs it, so it only may."""

    callee: ast.expr
    args: tuple[ast.expr, ...] = ()
    keywords: tuple[ast.keyword, ...] = ()
    chosen: bool = False


# The methods by which a class may choose the code raising it exits with, or what calling it makes, beside the
# super().__init__ call exiting_init reads.
CODE_OVERRIDES = frozenset({"__new__", "code", "__getattr__", "__getattribute__", "__setattr__", "__init_subclass__"})


def exiting_init(node: ast.ClassDef) -> tuple[bool, ast.Call | None]:
    """Whether a class keeps the code its bases give it, as the reader can read it, and the super().__init__ call its
    own __init__ makes, None when it defines none: its body holds only a docstring, `pass`, `...`, and methods none of
    CODE_OVERRIDES names, it assigns no attribute named code anywhere, and an __init__ it defines makes exactly one
    super().__init__ call, as a statement of its own in its body."""
    init: ast.Call | None = None
    for each in node.body:
        if isinstance(each, ast.Pass) or (isinstance(each, ast.Expr) and isinstance(each.value, ast.Constant)):
            continue
        if not isinstance(each, ast.FunctionDef | ast.AsyncFunctionDef) or each.name in CODE_OVERRIDES:
            return False, None
        if each.name == "__init__":
            made = [call for call in ast.walk(each) if isinstance(call, ast.Call) and is_super_init(call)]
            stated = [line.value for line in each.body if isinstance(line, ast.Expr) and line.value in made]
            if init is not None or len(made) != 1 or len(stated) != 1 or not isinstance(stated[0], ast.Call):
                return False, None
            init = stated[0]
    stores_code = any(
        isinstance(each, ast.Attribute) and each.attr == "code" and isinstance(each.ctx, ast.Store)
        for each in ast.walk(node)
    )
    return not stores_code, None if stores_code else init


def is_super_init(call: ast.Call) -> bool:
    """Whether a call is `super().__init__(...)`."""
    function = call.func
    return (
        isinstance(function, ast.Attribute)
        and function.attr == "__init__"
        and isinstance(function.value, ast.Call)
        and isinstance(function.value.func, ast.Name)
        and function.value.func.id == "super"
    )


def distinct(found: Iterable[CallTarget], scope_of: Callable[[ast.expr], int]) -> list[CallTarget]:
    """Each function once, in the order first found: a dotted name once by its text and the scope whose binding its
    first name reads, so two copies of one name in a scope read alike and a name in another scope is another
    function; an attribute of anything but a dotted name, such as a call's result, which names no function the
    reader knows, once by the attribute's name, the one thing about it any reading asks; and any other callee once
    by the node; each with the same arguments ahead of the call's own and the same `chosen`, so a chain of choices,
    each writing its own `print`, holds one, and a name bound to many calls' results holds one method by a name."""
    kept: dict[tuple[object, ...], CallTarget] = {}
    for each in found:
        callee = each.callee
        text = qualified_name(callee, {})  # a dotted name's text, as written
        if text:
            same: object = (text, scope_of(callee))
        elif isinstance(callee, ast.Attribute) and dotted_root(callee) is None:
            same = ("attribute", callee.attr)
        else:
            same = id(callee)
        key = (same, *map(id, each.args), None, *map(id, each.keywords), each.chosen)
        kept.setdefault(key, each)
    return list(kept.values())


def bound_name(node: ast.AST) -> str | None:
    """The name a node binds as the script runs: a name assigned to or looped over, a parameter, a caught exception,
    or a pattern's capture; None for any other node, an import or a definition included."""
    if isinstance(node, ast.Name):
        return node.id if isinstance(node.ctx, ast.Store) else None
    if isinstance(node, ast.arg):
        return node.arg
    if isinstance(node, ast.ExceptHandler | ast.MatchAs | ast.MatchStar):
        return node.name
    if isinstance(node, ast.MatchMapping):
        return node.rest
    return None


# The kinds of binding NameScopes records for a name, in the scope whose binding it is: an assignment's value, which
# CallTargets follows; a function's or a class's definition; an import; and any other, such as a parameter, a loop or
# `with` target, an unpacking, an augmented assignment, a `del`, a caught exception, a match capture, a type
# parameter, or a `type` statement, whose value the reader does not follow.
VALUE, DEFINITION, IMPORT, OTHER = "value", "definition", "import", "other"
# The comprehensions, each a scope of its own whose targets are its own, but for the first loop's iterable, which runs
# in the scope around it, and an assignment expression's name, which binds in the nearest scope around it that is no
# comprehension.
COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


@dataclass(frozen=True)
class Binding:
    """One binding of a name, by its kind: the value an assignment binds, the definition, the import statement, or,
    for any other kind, the node that binds it."""

    kind: str
    node: ast.AST


def imported_names(statement: ast.Import | ast.ImportFrom) -> list[str]:
    """Each name an import statement binds, in order: `import a.b` binds a, `import a.b as c` c, and `from a import b
    as c` c; a star import binds names no statement spells, so it gives none."""
    if isinstance(statement, ast.Import):
        return [alias.asname or alias.name.split(".")[0] for alias in statement.names]
    return [alias.asname or alias.name for alias in statement.names if alias.name != "*"]


def import_target(statement: ast.AST, name: str) -> str | None:
    """The dotted name an import statement binds `name` to, as python_names' module_imports reads it, or None for a
    relative import, which names no module a reader can find, and for a statement that binds no such name."""
    if not isinstance(statement, ast.Import | ast.ImportFrom):
        return None
    for found in module_imports(statement):
        for bound, target in found.bindings:
            if bound == name:
                return target
    return None


class NameScopes:
    """Where each name a script reads is bound, as Python resolves it: the function, lambda, class, or module whose own
    bindings hold the name, a `global` or a `nonlocal` statement moving a binding to the scope it names, and a class
    body's names seen only in that body, never in the functions or the comprehensions it holds; a name no scope reached
    binds is a builtin or none, or one a star import of the module's own scope may bind. A definition's decorators,
    defaults, and annotations, a class's bases and keywords, and a comprehension's first iterable run in the scope
    around it. Stated limit: a type parameter is read as a name of the definition's own scope, never of the annotation
    scope Python gives it, so a class's methods do not see it; and a `type` statement's value is read as running in the
    scope around it, though Python runs it only when the alias's value is asked for, with its type parameters binding
    nothing there."""

    def __init__(self, tree: ast.Module) -> None:
        self.module = tree
        self.scope: dict[int, ast.AST] = {}  # the scope each node runs in, by the node
        self.outer: dict[int, ast.AST | None] = {id(tree): None}  # the scope around each scope
        self.scopes: dict[int, ast.AST] = {id(tree): tree}  # each scope, by its id
        self.declared: dict[tuple[int, str], str] = {}  # "global" or "nonlocal", by the scope and the name
        # The module each star import of the module's own scope names, None for a relative one; Python allows one
        # nowhere else.
        self.stars: list[str | None] = []
        found: list[tuple[ast.AST, str, Binding]] = []
        valued: set[int] = set()  # each name an assignment of a value binds, which is no other binding
        pending: deque[tuple[ast.AST, ast.AST]] = deque([(tree, tree)])
        while pending:  # breadth first, as ast.walk reads, so each name's bindings keep the order it gives
            node, scope = pending.popleft()
            self.scope[id(node)] = scope
            found += self.bindings(node, scope, valued)
            pending.extend(self.children(node, scope))
        self.local = {(id(scope), name) for scope, name, _ in found if (id(scope), name) not in self.declared}
        self.sites: dict[tuple[int, str], list[Binding]] = {}
        for scope, name, binding in found:
            self.sites.setdefault((id(self.binder(scope, name)), name), []).append(binding)
        self.owners: dict[tuple[int, str], ast.AST | None] = {}

    def children(self, node: ast.AST, scope: ast.AST) -> list[tuple[ast.AST, ast.AST]]:
        """Each child of a node with the scope it runs in: a definition's or a comprehension's body in its own, and the
        parts that run around it in the node's."""
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            around: list[ast.AST] = [*node.decorator_list, node.args, *([node.returns] if node.returns else [])]
            inside: list[ast.AST] = [*node.type_params, *node.body]
        elif isinstance(node, ast.Lambda):
            around, inside = [node.args], [node.body]
        elif isinstance(node, ast.ClassDef):
            around, inside = [*node.decorator_list, *node.bases, *node.keywords], [*node.type_params, *node.body]
        elif isinstance(node, COMPREHENSIONS):
            first, *rest = node.generators
            around = [first.iter]
            inside = [first.target, *first.ifs, *rest]
            inside += [node.key, node.value] if isinstance(node, ast.DictComp) else [node.elt]
        else:
            return [(child, scope) for child in ast.iter_child_nodes(node)]
        self.outer[id(node)] = scope
        self.scopes[id(node)] = node
        return [*((child, scope) for child in around), *((child, node) for child in inside)]

    def bindings(self, node: ast.AST, scope: ast.AST, valued: set[int]) -> list[tuple[ast.AST, str, Binding]]:
        """Each name a node binds, with the scope it binds it in, before `global` and `nonlocal` move it, and how."""
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
            found = [] if isinstance(node, ast.Lambda) else [(scope, node.name, Binding(DEFINITION, node))]
            found += [(node, name, Binding(OTHER, node)) for name in type_parameter_names(node)]
            if not isinstance(node, ast.ClassDef):
                arguments = node.args
                parameters = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
                parameters += [each for each in (arguments.vararg, arguments.kwarg) if each is not None]
                found += [(node, each.arg, Binding(OTHER, each)) for each in parameters]
            return found
        if isinstance(node, ast.Import | ast.ImportFrom):
            if isinstance(node, ast.ImportFrom) and scope is self.module and any(a.name == "*" for a in node.names):
                self.stars.append(None if node.level else node.module)
            return [(scope, name, Binding(IMPORT, node)) for name in imported_names(node)]
        if isinstance(node, ast.Global | ast.Nonlocal):
            kind = "global" if isinstance(node, ast.Global) else "nonlocal"
            self.declared.update({(id(scope), name): kind for name in node.names})
            return []
        if isinstance(node, ast.NamedExpr):
            while isinstance(scope, COMPREHENSIONS):
                scope = self.outer[id(scope)] or self.module
        if isinstance(node, ast.Assign | ast.AnnAssign | ast.NamedExpr):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            named = [target for target in targets if isinstance(target, ast.Name)]
            valued.update(map(id, named))
            value = node.value
            return [] if value is None else [(scope, target.id, Binding(VALUE, value)) for target in named]
        name = bound_name(node)
        if name is None and isinstance(node, ast.Name) and isinstance(node.ctx, ast.Del):
            name = node.id
        if name is None or isinstance(node, ast.arg) or id(node) in valued:
            return []
        return [(scope, name, Binding(OTHER, node))]

    def binder(self, scope: ast.AST, name: str) -> ast.AST:
        """The scope a binding in `scope` binds `name` in: the module's for a name it declares global, the nearest
        function's around it that binds the name for one it declares nonlocal, and its own otherwise."""
        kind = self.declared.get((id(scope), name))
        if kind == "global":
            return self.module
        if kind == "nonlocal":
            around = self.outer.get(id(scope))
            while around is not None and around is not self.module:
                key = (id(around), name)
                if not isinstance(around, ast.ClassDef) and (key in self.local or key in self.declared):
                    return self.binder(around, name)
                around = self.outer.get(id(around))
        return scope

    def owner(self, node: ast.Name) -> ast.AST | None:
        """The scope whose bindings a name read where it is written stands for, or None for a builtin or a name no
        scope binds; a name the reader made itself, which no scope holds, is a builtin's."""
        scope = self.scope.get(id(node))
        return None if scope is None else self.lookup(scope, node.id)

    def lookup(self, scope: ast.AST, name: str) -> ast.AST | None:
        """The scope whose bindings `name` read in `scope` stands for, read once a name and a scope."""
        key = (id(scope), name)
        if key in self.owners:
            return self.owners[key]
        found: ast.AST | None = None
        if key in self.declared:
            binder = self.binder(scope, name)
            found = binder if (id(binder), name) in self.sites else None
        else:
            current: ast.AST | None = scope
            while current is not None:
                if current is scope or not isinstance(current, ast.ClassDef):
                    if (id(current), name) in self.sites:
                        found = current
                        break
                    if current is not scope and (id(current), name) in self.declared:
                        found = self.lookup(current, name)
                        break
                current = self.outer.get(id(current))
        self.owners[key] = found
        return found


# The modules an import may name that hold no SystemExit subclass: Python's own.
STANDARD_MODULES = sys.stdlib_module_names


class CallTargets:
    """What a script's calls may run, past the forms that reach a function without naming it at the call: a name an
    assignment binds to it, an annotated one or an assignment expression included, read in the scope Python reads
    the name in, as NameScopes resolves it, so a function's own binding hides the module's and one function's
    bindings are never another's, and an attribute of such a name; a getattr given a constant name, read as that
    attribute; a functools.partial, read as its function given the partial's arguments first; and, as functions a
    value chooses, a subscript of a name bound to a literal display and a name bound to a value python_names'
    chosen_callee reads. A name bound to anything else, such as a call's result or a parameter, and a getattr given a
    name no literal spells, are read as no function. Validation's policies read the same forms through
    validation_support's resolved_calls in this repository's code; audit-skill reads them in any repository's.
    Stated limit: a print reached through a getattr given a name no literal spells, as `getattr(builtins, name)`, is
    read as no function, so a line it prints is not read."""

    def __init__(self, tree: ast.Module) -> None:
        self.aliases = import_aliases(tree)
        self.names = NameScopes(tree)
        # Each name's bindings by kind, read once, so a question about a name bound many times takes no time in
        # proportion to its bindings: the values an assignment binds it to, which CallTargets follows, the kinds, what
        # each import binds it to, None for a relative one, and the definitions.
        self.bound: dict[tuple[int, str], list[ast.expr]] = {}
        self.kinds: dict[tuple[int, str], frozenset[str]] = {}
        self.imports: dict[tuple[int, str], list[str | None]] = {}
        self.definitions: dict[tuple[int, str], list[ast.AST]] = {}
        for key, bindings in self.names.sites.items():
            self.kinds[key] = frozenset(binding.kind for binding in bindings)
            values = [binding.node for binding in bindings if binding.kind == VALUE]
            if values:
                self.bound[key] = [value for value in values if isinstance(value, ast.expr)]
            self.imports[key] = [import_target(binding.node, key[1]) for binding in bindings if binding.kind == IMPORT]
            self.definitions[key] = [binding.node for binding in bindings if binding.kind == DEFINITION]
        self.named: dict[tuple[int, str], list[ast.expr]] = {}
        self.read: dict[int, list[CallTarget]] = {}
        self.dotted_targets: dict[tuple[int, str, str], list[CallTarget]] = {}
        # Each form read, so its id names no other while the reader lasts.
        self.alive: dict[int, ast.expr] = {}
        # As `whole` reads a cycle: each name or form it has begun and not yet kept, by the order it began; the
        # earliest of them each reading leads back to, innermost last; and those finished, but not yet kept, since
        # the cycle they lead back into is still read.
        self.reading: dict[Hashable, int] = {}
        self.lows: list[int] = []
        self.members: list[tuple[dict[Any, Any], Hashable]] = []
        self.begun = 0
        self.depth = 0
        # Whether a reference to a print leaves the reader's sight, as escaping_references reads it, so a call of
        # a function the script does not know may be that print, and each attribute name such a reference is kept
        # by, a class body's name or an attribute assigned, so a call of an attribute by that name may be it too.
        self.prints_escape = False
        self.printing_attributes: set[str] = set()

    def key(self, node: ast.Name) -> tuple[int, str] | None:
        """The scope and the name whose bindings a name read where it is written stands for, or None for a builtin."""
        owner = self.names.owner(node)
        return None if owner is None else (id(owner), node.id)

    def defined(self, node: ast.expr) -> list[ast.AST]:
        """Each definition of a function or a class a name read where it is written may stand for, or none for a
        builtin, or any other expression."""
        key = self.key(node) if isinstance(node, ast.Name) else None
        return [] if key is None else self.definitions[key]

    def scope_key(self, callee: ast.expr) -> int:
        """The scope whose binding a dotted name's first name reads, by the scope's id, or 0 for a builtin."""
        root = dotted_root(callee)
        key = None if root is None else self.key(root)
        return 0 if key is None else key[0]

    def resolved(self, node: ast.expr) -> list[str]:
        """Each dotted name an expression may stand for through the imports its first name reads, as python_names'
        qualified_name gives it: as written for a builtin, and then through each module a star import names; through
        each import of the scope that binds it; and none for a name the script binds otherwise or an expression that
        is no dotted name."""
        root = dotted_root(node)
        if root is None:
            return []
        key = self.key(root)
        text = qualified_name(node, {})
        if key is None:
            found = [text, *(f"{module}.{text}" for module in self.names.stars if module)]
        else:
            found = [qualified_name(node, {root.id: target}) for target in self.imports[key] if target]
        return list(dict.fromkeys(map(exit_calls.exit_name, found)))

    def dotted(self, node: ast.expr) -> str:
        """The first dotted name `resolved` gives, or "" for none."""
        return next(iter(self.resolved(node)), "")

    def follows(self, node: ast.expr) -> bool:
        """Whether a reference may be a print: one whose first name an assignment binds where it is read, which
        CallTargets follows to what it holds, or one its imports resolve to a print, under its own name or another, as
        `print`, `sys.stdout.write`, and `from builtins import print as show`'s `show` are."""
        root = dotted_root(node)
        key = None if root is None else self.key(root)
        return (key is not None and key in self.bound) or any(name in PRINT_REFERENCES for name in self.resolved(node))

    def forms(self, node: ast.expr) -> list[ast.expr]:
        """The expressions a callable expression may stand for: itself, what each value an assignment binds a name to
        in the scope the name reads holds, as `holds` reads it, and an attribute of each form of what it is an
        attribute of."""
        if isinstance(node, ast.Name):
            key = self.key(node)
            return [node, *self.holds(key)] if key is not None and key in self.bound else [node]
        if isinstance(node, ast.Attribute):
            held = self.forms(node.value)[1:]
            return [node, *(ast.Attribute(value=form, attr=node.attr, ctx=ast.Load()) for form in held)]
        return [node]

    def holds(self, key: tuple[int, str]) -> list[ast.expr]:
        """The forms of each value an assignment binds a name to in its scope, read once per name and scope, leaving
        out each name on the way that `kept` reads as standing only for its own values, so a chain of bindings holds
        what it ends at, and reading every name of it takes time in proportion to it; a cycle of bindings is read as
        `whole` reads it."""

        def read() -> list[ast.expr]:
            found: dict[object, ast.expr] = {}
            for value in self.bound[key]:
                for form in self.forms(value):
                    text = qualified_name(form, {})
                    if self.kept(form):  # once each, a dotted name by its text and scope, so rebindings do not multiply
                        found.setdefault((text, self.scope_key(form)) if text else id(form), form)
            return list(found.values())

        return self.whole(self.named, key, read)

    def kept(self, form: ast.expr) -> bool:
        """Whether a form may mean a function of its own, not only what an assignment binds it to: any but a name an
        assignment binds in the scope it is read in, unless that scope also binds it by a definition, an import, or
        any other form, or it is named as a printing call is, as `print` and `write` are."""
        if not isinstance(form, ast.Name):
            return True
        key = self.key(form)
        if key is None or key not in self.bound:
            return True
        return self.kinds[key] != {VALUE} or form.id in PRINTING_CALLS

    def targets(self, function: ast.expr) -> list[CallTarget]:
        """Each function a call of `function` may run, as CallTarget gives it, by the forms the class names, but a
        name `kept` reads as standing only for its own values, which are read in its place. A dotted name's are kept
        by its first name's scope and the rest of its text, once no reading of a cycle is under way, which could
        leave them partial, so the calls of a name bound many times read its bindings once."""
        root = dotted_root(function)
        key = None if root is None else self.key(root)
        text = qualified_name(function, {})
        if key is not None and text and (*key, text) in self.dotted_targets:
            return self.dotted_targets[(*key, text)]
        found = distinct(
            (each for form in self.forms(function) for each in self.form_targets(form) if self.kept(each.callee)),
            self.scope_key,
        )
        if key is not None and text and not self.lows:
            self.dotted_targets[(*key, text)] = found
        return found

    def form_targets(self, form: ast.expr) -> list[CallTarget]:
        """The functions one form may run, read once per form, so a script's chained bindings take time in proportion
        to them; a cycle of choices is read as `whole` reads it."""
        self.alive.setdefault(id(form), form)

        def read() -> list[CallTarget]:
            options = chosen_callables(form) if chosen_callee(form) else []
            if isinstance(form, ast.Subscript) and not options:
                options = self.displayed(form)
            if options:
                found = [replace(each, chosen=True) for option in options for each in self.targets(option)]
            elif isinstance(form, ast.Call):
                found = self.wrapped(form)
            else:
                found = [CallTarget(form)]
            return distinct(found, self.scope_key)  # once each, so choices do not multiply

        return self.whole(self.read, id(form), read)

    def whole(self, readings: dict[Any, list[T]], key: Hashable, read: Callable[[], list[T]]) -> list[T]:
        """What `read` gives for one name or form, read once and kept in `readings`, with a cycle of them read whole,
        as Tarjan's strongly connected components are found: a chain that leads back to one still being read leads to
        nothing more there, and each reading such a chain began in is kept only once the earliest one the cycle leads
        back to is finished, which has then read everything any of them leads to, so each of them is kept as what it
        holds. A name reads only names, a form only forms, and a choice only choices, so a cycle is all of one;
        past nesting_depth's DEPTH_LIMIT links `deeper` raises FollowedTooDeep, and no reading the error leaves
        unfinished is kept."""
        if key in readings:
            return readings[key]
        if key in self.reading:
            self.lows[-1] = min(self.lows[-1], self.reading[key])
            return []  # the reading it leads back to holds the rest
        begun = self.begun
        self.begun += 1
        self.reading[key] = begun
        self.lows.append(begun)
        mark = len(self.members)
        try:
            with self.deeper(readings, key):
                value = read()
        except BaseException:  # any error ends the question, so no reading it leaves begun may read as finished
            for _, member in self.members[mark:]:
                del self.reading[member]
            del self.members[mark:]
            del self.reading[key]
            raise
        finally:
            low = self.lows.pop()
        if self.lows:
            self.lows[-1] = min(self.lows[-1], low)
        if low < begun:
            self.members.append((readings, key))  # kept once the cycle it leads back into is finished
            return value
        for kept, member in self.members[mark:]:
            kept[member] = value
            del self.reading[member]
        del self.members[mark:]
        del self.reading[key]
        readings[key] = value
        return value

    @contextmanager
    def deeper(self, readings: dict[K, Any], key: K) -> Iterator[None]:
        """Follow one more link of a chain of bindings, partials, and getattrs, which the syntax tree's depth bound
        does not hold, since each link may be a statement of its own: past nesting_depth's DEPTH_LIMIT links it
        raises FollowedTooDeep, for the caller to read the call as one it cannot follow, and a reading the error
        leaves unfinished is dropped, so no later question reads it as finished."""
        try:
            self.depth = nesting_depth.deeper(self.depth, FollowedTooDeep())
        except FollowedTooDeep:
            readings.pop(key, None)
            raise
        try:
            yield
        except FollowedTooDeep:
            readings.pop(key, None)
            raise
        finally:
            self.depth -= 1

    def displays(self, node: ast.expr) -> list[ast.expr]:
        """The literal displays a subscripted value may be, among its forms."""
        return [form for form in self.forms(node) if type(form) in LITERAL_DISPLAYS]

    def displayed(self, subscript: ast.Subscript) -> list[ast.expr]:
        """The callables a subscript of each literal display its value may be chooses among."""
        return [
            each
            for display in self.displays(subscript.value)
            for each in chosen_callables(ast.Subscript(value=display, slice=subscript.slice, ctx=ast.Load()))
        ]

    def wrapped(self, call: ast.Call) -> list[CallTarget]:
        """The functions the value of a functools.partial or a getattr call may be, or none for any other call."""
        wrapper = self.dotted(call.func)
        if wrapper == "functools.partial" and call.args and not isinstance(call.args[0], ast.Starred):
            return [
                CallTarget(each.callee, (*each.args, *call.args[1:]), (*each.keywords, *call.keywords), each.chosen)
                for each in self.targets(call.args[0])
            ]
        if wrapper not in GETATTR_CALLS or len(call.args) < 2:
            return []
        holder, name = call.args[0], call.args[1]
        if isinstance(name, ast.Constant) and isinstance(name.value, str):
            return self.targets(ast.Attribute(value=holder, attr=name.value, ctx=ast.Load()))
        return []

    def may_print(self, node: ast.AST | None) -> bool:
        """Whether a call may print what it takes: one that may run one of PRINTING_CALLS, through any form
        CallTargets reads, one whose function a value chooses, as python_names' chosen_callee reads it, which may
        choose a print, a functools.partial of a print, which prints what it is given, and, once a reference to a
        print leaves the reader's sight, a call `unknown` reads as one that may be that print."""
        if not isinstance(node, ast.Call):
            return False
        if call_name(node) in PRINTING_CALLS or chosen_callee(node.func):
            return True
        functions = [node.func]
        if self.dotted(node.func) == "functools.partial" and node.args:
            functions.append(node.args[0])
        try:
            if any(last_name(each.callee) in PRINTING_CALLS for one in functions for each in self.targets(one)):
                return True
            return self.prints_escape and self.unknown(node.func)
        except FollowedTooDeep:
            return True  # a call followed past the bound may reach a print, so what it takes is read as printed

    def unknown(self, function: ast.expr) -> bool:
        """Whether a call's function may be a print a reference that escaped stands for: a name the scope it is read
        in binds as the script runs, such as a parameter, and no import or definition there binds, an attribute by a
        name such a reference is kept by, and any other expression but an attribute, such as a subscript or a call;
        any other attribute is the method of what holds it."""
        if isinstance(function, ast.Name):
            key = self.key(function)
            return key is not None and self.kinds[key] <= {VALUE, OTHER}
        if isinstance(function, ast.Attribute):
            return function.attr in self.printing_attributes
        return True


def printed_text(node: ast.Constant, parents: dict[int, ast.AST], calls: CallTargets) -> str | None:
    """The text a string constant gives a line the script prints, or None for a value it compares, looks up, or
    passes to anything but a print: an f-string's leading text, a printed or listed string, or one that starts with
    a status word and a space, outside a comparison, a subscript, a keyword argument, a dict, or a call."""
    if not isinstance(node.value, str):
        return None
    parent = parents.get(id(node))
    if isinstance(parent, ast.JoinedStr):
        leading = parent.values[0] is node and re.match(rf"{STATUS_WORD}(?: |$)", node.value)
        return node.value if leading else None
    if calls.may_print(parent):
        return node.value
    if isinstance(parent, ast.List):
        holder = parents.get(id(parent))
        lookup = isinstance(holder, ast.Call | ast.Compare | ast.Subscript | ast.keyword | ast.Dict)
        return None if lookup and not calls.may_print(holder) else node.value
    if isinstance(parent, ast.Compare | ast.Subscript | ast.keyword | ast.Dict | ast.Call):
        return None
    return node.value if re.match(rf"{STATUS_WORD} \S", node.value) else None


def word_prefix(value: str) -> str:
    """The start of a status word a string ends with, as CONFIG_ in `CONFIG_{kind}`, or "" for none."""
    text = value.removesuffix("\n")
    letters = text.rstrip(string.ascii_uppercase + string.digits + "_")
    word = text[len(letters) :].rpartition("__")[2].lstrip(string.digits + "_")
    return word if word.endswith("_") else ""


def string_facts(
    facts: ScriptFacts, node: ast.Constant, value: str, parents: dict[int, ast.AST], calls: CallTargets
) -> None:
    facts.words.update(ANY_STATUS_WORD.findall(value))
    if LOWER_VALUE.fullmatch(value):  # a state such as "overdue" the script may print upper-cased
        facts.words.add(value.upper())
    if prefix := word_prefix(value):
        facts.prefixes.add(prefix)
    text = printed_text(node, parents, calls)
    for match in LINE_WORD.finditer(text or ""):
        if len(match.group(1)) >= STATUS_WORD_LENGTH:
            facts.lines.setdefault(match.group(1), node.lineno)


def no_modules(_dotted: str) -> exit_constants.ModuleConstants | None:
    """A module locator that finds none, so a constant only an import names is unread."""
    return None


# Whether the exit reader reads, or Python ships, the module an import names by its dotted name, so no code it runs
# hides an exit from the reader.
ModuleRead = Callable[[str], bool]


def standard_module(dotted: str) -> bool:
    """Whether a module is one of Python's own, the one module a script read alone imports whose code may not exit."""
    return dotted.partition(".")[0] in STANDARD_MODULES


# Where a reference to a function runs nothing and is kept nowhere, so it stays in the reader's sight: a statement
# of its own, a test, a comparison, an except clause's class, a raise, and a formatted value.
SIGHTED_USES = (
    ast.Expr,
    ast.If,
    ast.While,
    ast.Assert,
    ast.IfExp,
    ast.UnaryOp,
    ast.Compare,
    ast.ExceptHandler,
    ast.Raise,
    ast.FormattedValue,
)

# What binds a name in the scope that holds it by a name field: a definition, an except clause, or a match capture.
NAMED_BINDINGS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ExceptHandler, ast.MatchAs, ast.MatchStar)


def local_names(function: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda) -> set[str]:
    """The names a function or lambda binds in its own scope: its parameters and what its own body stores, outside the
    functions, lambdas, and classes it defines, but the names it declares global or nonlocal."""
    arguments = function.args
    names = {
        each.arg
        for each in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs, arguments.vararg, arguments.kwarg]
        if each is not None
    }
    declared: set[str] = set()
    pending: list[ast.AST] = [*ast.iter_child_nodes(function)]
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store | ast.Del):
            names.add(node.id)
        elif isinstance(node, ast.Global | ast.Nonlocal):
            declared.update(node.names)
        elif isinstance(node, NAMED_BINDINGS) and node.name:
            names.add(node.name)
        if not isinstance(node, exit_constants.SCOPE_NODES):
            pending.extend(ast.iter_child_nodes(node))
    return names - declared


def _runs_around(node: ast.AST, holder: ast.AST) -> bool:
    """Whether a node of a definition runs in the scope around it, outside its type parameters' scope: in a decorator,
    or in a parameter's default."""
    if not isinstance(holder, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        return False
    around: list[ast.expr | None] = [*holder.decorator_list]
    if not isinstance(holder, ast.ClassDef):
        around += [*holder.args.defaults, *holder.args.kw_defaults]
    return any(inner is node for item in around if item is not None for inner in ast.walk(item))


class ExitSites:
    """The exits of one Python script, each read where it is written and none followed: the code each exit call, raise
    of SystemExit, run_main call, and SystemExit subclass of the script's own gives, as `exit_codes` reads it, and
    each place an exit's code is not read, by its line and the expression as written."""

    def __init__(self, tree: ast.Module, locate: exit_constants.Locate, reads: ModuleRead) -> None:
        self.tree = tree
        self.aliases = import_aliases(tree)
        self.constants = exit_constants.read(tree, self.aliases)
        self.locate = locate
        self.reads = reads
        self.scopes = NameScopes(tree)
        self.parents = parent_nodes(tree)
        self.locals_of: dict[int, set[str]] = {}
        self.unread: dict[tuple[int, str], None] = {}
        self.noted: set[int] = set()  # each node an unread exit is recorded at, by its id
        self.methods: list[ast.Call] = []  # each call of a method named exit, read once every other exit is
        self.returned: dict[int, list[int]] = {}
        self.classes: dict[int, list[int] | None] = {}
        self.passing: set[int] = set()  # each run_main of the script's own whose exit `passed_on` leaves to its callers
        self.depth = 0
        # What each scope binds a name to, read once a name: the dotted name each import gives, and None for any
        # other binding, so a name bound many times takes no time in proportion to its bindings at each reference.
        self.targets: dict[tuple[int, str], frozenset[str | None]] = {}

    def note(self, node: ast.AST, written: ast.AST | str) -> None:
        """Record an exit whose code is not read, by the node's line and what it rests on as written."""
        text = written if isinstance(written, str) else ast.unparse(written)
        self.unread[(getattr(node, "lineno", 1), text)] = None
        self.noted.add(id(node))

    def readings(self, node: ast.expr) -> tuple[frozenset[str], bool]:
        """The dotted names a name or an attribute may stand for, and whether it surely stands for the one: through
        the one import its scope binds its first name by, or as written where no scope binds it, a builtin's name.
        A star import of one of Python's own modules binds the exit call that module holds under the name, as
        `from os import *` binds `_exit`, which a name no scope binds stands for, and which a name the module binds
        may stand for beside its own bindings, their order unread. A star import of any other module may bind any
        name, so a name no scope binds may then stand for each exit call of its spelling too, unsurely. A name its
        scope binds otherwise, or more than once, may stand for each import's name and for its own as written, which
        a parameter or an assignment named as an exit call, or a call before the assignment runs, reads as."""
        root = dotted_root(node)
        if root is None:
            return frozenset(), True
        qualified = qualified_name(node, {})
        written = exit_calls.exit_name(qualified)
        rest = qualified[len(root.id) :]
        starred = {
            exit_calls.exit_name(f"{star}.{root.id}") + rest
            for star in self.scopes.stars
            if star is not None and standard_module(star) and f"{star}.{root.id}" in exit_calls.EXIT_CALLS
        }
        owner = self.scopes.owner(root)
        if owner is None:
            foreign = any(star is None or not standard_module(star) for star in self.scopes.stars)
            if foreign and root.id in EXIT_CALL_NAMES:
                spelled = {each + rest for each in exit_calls.EXIT_CALLS if each.rpartition(".")[2] == root.id}
                return frozenset({written, *spelled}), False  # spelled holds every exit call starred may add
            if starred:
                return frozenset(starred), len(starred) == 1
            return frozenset({written}), not foreign
        key = (id(owner), root.id)
        if key not in self.targets:
            self.targets[key] = frozenset(import_target(each.node, root.id) for each in self.scopes.sites[key])
        names = frozenset(
            written if target is None else exit_calls.exit_name(target + rest) for target in self.targets[key]
        )
        if starred and owner is self.tree:
            return names | starred, False
        return names, None not in self.targets[key] and len(names) == 1

    def is_local(self, node: ast.Name) -> bool:
        """Whether a function or lambda that holds the name binds it itself, or a function, class, or type statement
        that holds it binds it as a type parameter, outside the decorators and the defaults, which run around it."""
        holder = self.parents.get(id(node))
        while holder is not None:
            if node.id in type_parameter_names(holder) and not _runs_around(node, holder):
                return True
            if isinstance(holder, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
                if id(holder) not in self.locals_of:
                    self.locals_of[id(holder)] = local_names(holder)
                if node.id in self.locals_of[id(holder)]:
                    return True
            holder = self.parents.get(id(holder))
        return False

    def own_function(self, node: ast.expr) -> ast.FunctionDef | None:
        """The script's own module-level function a plain name stands for, bound once, by its `def` with no
        decorator; None for any other expression, a method, a nested function, a name bound to a function, a
        decorated function, which its decorator may replace or wrap, and an `async def`, whose call gives a coroutine
        rather than what it returns, among them."""
        if not isinstance(node, ast.Name) or self.scopes.owner(node) is not self.tree:
            return None
        bindings = self.scopes.sites[(id(self.tree), node.id)]
        if len(bindings) != 1 or not isinstance(bindings[0].node, ast.FunctionDef):
            return None
        return None if bindings[0].node.decorator_list else bindings[0].node

    def literal(self, node: ast.expr) -> list[int]:
        """The codes an exit expression gives: those of each arm of a conditional, read with a stack of its own, so a
        chain of conditionals takes no recursion, and those `settled` reads of each other expression."""
        codes: list[int] = []
        pending = [node]
        while pending:
            each = pending.pop()
            if isinstance(each, ast.IfExp):
                pending += [each.orelse, each.body]
            else:
                codes += self.settled(each)
        return codes

    def settled(self, node: ast.expr) -> list[int]:
        """The codes an exit expression that is no conditional gives: an int literal, negative or not, any other
        constant as sys.exit takes it, None 0, a bool its int, and a string or an f-string a message it exits 1 for;
        a constant's values, with a sign before it or not, as ejryan89-skill-core's exit_constants reads it; and what
        a call of the script's own module-level function returns, as `own_function` reads it. Any other expression,
        such as a local, a parameter, another call, arithmetic, a subscript, or a starred argument, is unread."""
        if (number := exit_constants.int_literal(node)) is not None:
            return [number]
        if isinstance(node, ast.JoinedStr):
            return [exit_calls.MESSAGE_CODE]
        if isinstance(node, ast.Constant):
            fixed = exit_calls.fixed_code(node)
            if fixed is not None:
                return [fixed]
            return [int(node.value)] if isinstance(node.value, bool) else [exit_calls.MESSAGE_CODE]
        if isinstance(node, ast.Call) and (function := self.own_function(node.func)) is not None:
            return self.returns(function, node)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub | ast.UAdd) and dotted_root(node.operand):
            sign = -1 if isinstance(node.op, ast.USub) else 1
            return [sign * value for value in self.named(node.operand, node)]
        return self.named(node, node)

    def named(self, node: ast.expr, written: ast.expr) -> list[int]:
        """The values a dotted name's constant holds, or [] with `written` recorded as unread for a name a function
        binds itself, which the constant reading does not settle, and for any expression no constant reading reaches."""
        root = dotted_root(node)
        values = (
            None if root is None or self.is_local(root) else exit_constants.resolve(node, self.constants, self.locate)
        )
        if values is None:
            self.note(written, written)
            return []
        return sorted(values)

    def returns(self, function: ast.FunctionDef | ast.AsyncFunctionDef, call: ast.AST) -> list[int]:
        """The codes each value the function's own returns give, outside the functions, lambdas, and classes it
        defines, read once a function; a call it is already reading gives none, so a recursion ends, and one past
        nesting_depth's DEPTH_LIMIT functions deep is unread."""
        if id(function) in self.returned:
            return self.returned[id(function)]
        if self.depth >= nesting_depth.DEPTH_LIMIT:
            self.note(call, call)
            return []
        self.returned[id(function)] = []
        self.depth += 1
        found: list[int] = []
        pending: list[ast.AST] = [*function.body]
        while pending:
            node = pending.pop()
            if isinstance(node, ast.Return) and node.value is not None:
                found += self.literal(node.value)
            if not isinstance(node, exit_constants.SCOPE_NODES):
                pending.extend(ast.iter_child_nodes(node))
        self.depth -= 1
        self.returned[id(function)] = sorted(set(found))  # once each, so calls do not multiply
        return self.returned[id(function)]

    def passed_on(self, node: ast.expr) -> bool:
        """Whether an exit expression, in a module-level function named run_main that the module refers to only by
        calling it by its plain name, is a call of one of its parameters or a local that only such calls bind, as
        ejryan89-skill-core's console.run_main exits with what the function it runs returns: those codes are read
        where run_main is called, ejryan89-skill-core's wherever an import names it and the script's own where its
        module calls it, as `ran` reads them, never here. Another module's run_main called through an import is
        unread at the call, as `call` reads it, and a run_main its own module refers to otherwise, as `runner =
        run_main`, passes nothing on, so its exit is unread here."""
        holder = self.parents.get(id(node))
        while holder is not None and not isinstance(holder, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            holder = self.parents.get(id(holder))
        if not isinstance(holder, ast.FunctionDef | ast.AsyncFunctionDef) or holder.name != RUN_MAIN.rpartition(".")[2]:
            return False
        if self.parents.get(id(holder)) is not self.tree or holder.decorator_list:
            return False  # a method, a nested run_main, or a decorated one is no function a call by its name reaches
        if not self.called_only(holder.name):
            return False
        arguments = holder.args
        parameters = {each.arg for each in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]}
        if isinstance(node, ast.Call):
            values: list[ast.expr] = [node]
        elif isinstance(node, ast.Name):
            values = [
                each.value
                for each in ast.walk(holder)
                if isinstance(each, ast.Assign)
                and any(isinstance(target, ast.Name) and target.id == node.id for target in each.targets)
            ]
        else:
            return False
        passes = bool(values) and all(
            isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id in parameters
            for value in values
        )
        if passes:
            self.passing.add(id(holder))
        return passes

    def called_only(self, name: str) -> bool:
        """Whether every reference to a module-level name, wherever the module's scopes read the module's binding of
        it, is a call's own function, so each call `read` keeps in its runners is every way the function runs."""
        references = (
            each
            for each in ast.walk(self.tree)
            if isinstance(each, ast.Name) and each.id == name and self.scopes.owner(each) is self.tree
        )
        for each in references:
            parent = self.parents.get(id(each))
            if isinstance(each.ctx, ast.Load) and not (isinstance(parent, ast.Call) and parent.func is each):
                return False
        return True

    def ran(self, node: ast.Call, parameter: str) -> list[int]:
        """The codes a call of run_main exits with for the function it is given, first or by its parameter's
        keyword: what that function returns, when it is the script's own, as `own_function` reads it, or what a
        lambda's body gives, and otherwise unread, by its line and the function as written, or the call when no
        argument names one."""
        keyword = next((each.value for each in node.keywords if each.arg == parameter), None)
        given = node.args[0] if node.args else keyword
        if given is None:
            self.note(node, node)
            return []
        if isinstance(given, ast.Lambda):
            return self.literal(given.body)
        if (function := self.own_function(given)) is not None:
            return self.returns(function, given)
        self.note(node, given)
        return []

    def exit_call(self, node: ast.Call, function: str) -> list[int]:
        """The codes an exit call, `function` by its dotted name, exits with, read by exit_calls, its argument as
        `literal` reads it; none for run_main's own exit, which `passed_on` leaves to its callers."""
        fixed = exit_calls.call_code(node, function)
        if fixed is not None:
            return [fixed]
        argument = exit_calls.exit_argument(node, function)
        if argument is None or self.passed_on(argument):
            return []
        if isinstance(argument, ast.Starred) and all(given is not argument for given in node.args):
            self.note(argument, f"**{ast.unparse(argument.value)}")  # a `**` exit_argument wraps as a `*`
            return []
        return self.literal(argument)

    def exit_class(self, node: ast.ClassDef) -> list[int] | None:
        """None for a class that is no SystemExit subclass the reader sees; otherwise the codes a call or a raise of it
        exits with, read once a class, or [] with the class recorded unread by its line and name. A class whose one
        base is SystemExit and whose code its own __init__ fixes, as `exiting_init` reads it, exits with that code,
        read as SystemExit's own argument, and one whose one base is such a class of the script's own, bound once,
        and that defines nothing `exiting_init` refuses, exits as its base does. Any other class with a base that is
        or may be SystemExit, or one of these, takes its code from its callers or sets it in a way the reader does
        not read, so it is unread, and so is a class with a base an import names from a module other than Python's
        own that sets its own code, by an __init__ or anything else `exiting_init` does not read as keeping its
        base's: that base may be a SystemExit subclass, whose own code its module's reading holds, but not this one's.
        One that defines nothing of its own exits as that base does, which its module's reading holds."""
        if id(node) in self.classes:
            return self.classes[id(node)]
        self.classes[id(node)] = None  # a cycle of bases reads as no exit class
        bases: list[list[int] | None] = []
        foreign = False
        for base in node.bases:
            names, sure = self.readings(base)
            foreign |= any(
                module and not standard_module(module) for module in (name.rpartition(".")[0] for name in names)
            )
            if exit_calls.SYSTEM_EXIT in names:
                bases.append(None if sure else [])
            elif isinstance(base, ast.Name) and self.scopes.owner(base) is self.tree:
                bound = self.scopes.sites[(id(self.tree), base.id)]
                if len(bound) == 1 and isinstance(bound[0].node, ast.ClassDef):
                    inner = self.exit_class(bound[0].node)
                    if inner is not None:
                        bases.append(inner)
        keeps, init = exiting_init(node)
        if not bases and foreign and not (keeps and init is None):
            bases.append([])  # another module's class, which may be a SystemExit subclass, given a code of its own
        if not bases:
            return None
        codes: list[int] = []
        if len(node.bases) == 1 and keeps and bases == [None] and init is not None:
            codes = self.exit_call(init, exit_calls.SYSTEM_EXIT)  # SystemExit's own arguments
        elif len(node.bases) == 1 and keeps and init is None and bases[0]:
            codes = list(bases[0] or [])
        if not codes:
            self.note(node, node.name)
        self.classes[id(node)] = codes
        return codes

    def sighted(self, node: ast.expr) -> bool:
        """Whether a reference to an exit call stays where the reader reads it, running it nowhere else: a call's or a
        raise's own function or class, which the reader reads, a class's base, which `exit_class` reads, a comparison,
        an except clause's class, a class isinstance, pytest.raises, or another of MATCHING_CALLS takes, an
        annotation, a test, a statement of its own, a formatted value, and a data attribute of it, its __name__,
        __qualname__, __module__, or __doc__, which runs nothing."""
        parent = self.parents.get(id(node))
        if isinstance(parent, ast.Call) and parent.func is node:
            return True
        if isinstance(parent, ast.Raise) and parent.exc is node:
            return True
        if isinstance(parent, ast.ClassDef) and any(base is node for base in parent.bases):
            return True
        if isinstance(parent, ast.Attribute) and parent.value is node and parent.attr in DATA_ATTRIBUTES:
            return True
        if isinstance(parent, ast.Compare | ast.Expr | ast.FormattedValue):
            return True
        if isinstance(parent, ast.If | ast.While | ast.Assert | ast.IfExp) and parent.test is node:
            return True
        held: ast.AST = node
        while isinstance(parent, ast.Tuple):
            held, parent = parent, self.parents.get(id(parent))
        if isinstance(parent, ast.ExceptHandler) and parent.type is held:
            return True
        if isinstance(parent, ast.Call) and any(each is held for each in parent.args):
            return last_name(parent.func) in MATCHING_CALLS
        return annotates(node, self.parents)

    def module_taken(self, node: ast.expr) -> bool:
        """Whether a module that holds an exit call, `sys`, `os`, or `builtins`, is used as a value, through which any
        of its attributes may be called: anything but an attribute of it, or getattr or hasattr given it and a
        constant name no exit call has, as `getattr(os, "O_BINARY", 0)`."""
        parent = self.parents.get(id(node))
        if isinstance(parent, ast.Attribute) and parent.value is node:
            return False
        if isinstance(parent, ast.Call) and len(parent.args) > 1 and parent.args[0] is node:
            name = parent.args[1]
            looked_up = self.readings(parent.func)[0] & {"getattr", "hasattr", "builtins.getattr", "builtins.hasattr"}
            if looked_up and isinstance(name, ast.Constant) and isinstance(name.value, str):
                return name.value in EXIT_CALL_NAMES
        return not annotates(node, self.parents)

    def imported(self, node: ast.Import | ast.ImportFrom) -> None:
        """Record as unread each import of a module whose code the reader does not read, which may exit with any code:
        a relative import, and a module `reads` reads as neither read by the scan nor Python's own, by the import's
        line and the module as written."""
        if isinstance(node, ast.ImportFrom) and node.level:
            self.note(node, "." * node.level + (node.module or ""))
            return
        for found in module_imports(node):
            if not self.reads(found.module):
                self.note(node, found.module)

    def call(self, node: ast.Call, runners: list[ast.Call]) -> list[int]:
        """The codes a call exits with: run_main's, an exit call's, and none for any other, with a call of a name that
        may be an exit call but surely is not one recorded unread, and a call of the script's own run_main kept in
        `runners` for once every exit is read, since only then has `passed_on` found each one that passes on."""
        names, sure = self.readings(node.func)
        if sure and names == {RUN_MAIN}:
            return self.ran(node, "main")
        if sure and len(names) == 1 and (function := next(iter(names))) in exit_calls.EXIT_CALLS:
            return self.exit_call(node, function)
        if names & EXIT_REFERENCES or any(map(other_run_main, names)):
            self.note(node, node.func)
        elif names & OS_EXEC_CALLS:
            self.note(node, node)  # the program it runs exits in the script's place, with codes read nowhere
        elif isinstance(node.func, ast.Attribute) and node.func.attr == EXIT_METHOD:
            self.methods.append(node)
        elif (own := self.own_function(node.func)) is not None and own.name == RUN_MAIN.rpartition(".")[2]:
            runners.append(node)
        return []

    def receiver_unread(self, receiver: ast.expr) -> bool:
        """Whether what a method is called on is already recorded unread, so its call needs no record of its own: a
        reference within it the reading recorded, or, for a dotted name, one within a value or an import its scope
        binds the name's first part to, as `system = sys` before `system.exit(3)` or `import click` before
        `click.exit(3)`."""
        nodes = list(ast.walk(receiver))
        root = dotted_root(receiver)
        if root is not None and (owner := self.scopes.owner(root)) is not None:
            for binding in self.scopes.sites.get((id(owner), root.id), []):
                if binding.kind in (VALUE, IMPORT):
                    nodes += ast.walk(binding.node)
        return any(id(each) in self.noted for each in nodes)

    def read(self) -> set[int]:
        """Every code the script's exits give, recording each one not read."""
        codes: set[int] = set()
        runners: list[ast.Call] = []
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Import | ast.ImportFrom):
                self.imported(node)
            elif isinstance(node, ast.ClassDef):
                codes.update(self.exit_class(node) or [])
            elif isinstance(node, ast.Call):
                codes.update(self.call(node, runners))
            elif isinstance(node, ast.Raise) and isinstance(node.exc, ast.Name | ast.Attribute):
                names, sure = self.readings(node.exc)
                if names == {exit_calls.SYSTEM_EXIT} and sure:
                    codes.add(exit_calls.NO_CODE)
                elif exit_calls.SYSTEM_EXIT in names:
                    self.note(node, node.exc)
            if isinstance(node, ast.Name | ast.Attribute) and isinstance(node.ctx, ast.Load):
                names = self.readings(node)[0]
                exit_taken = (names & EXIT_REFERENCES or any(map(other_run_main, names))) and not self.sighted(node)
                if exit_taken or (names & EXIT_MODULES and len(names) == 1 and self.module_taken(node)):
                    self.note(node, node)
        for node in runners:
            function = self.own_function(node.func)
            if function is not None and id(function) in self.passing:
                arguments = [*function.args.posonlyargs, *function.args.args]
                codes.update(self.ran(node, arguments[0].arg if arguments else ""))
        # A method named exit may be argparse's, of a parser built in a module the script reaches or a subclass whose
        # own exit its methods call, neither of which shows an import of argparse, so it is unread wherever it is
        # called, once: a receiver already recorded unread holds the record.
        for node in self.methods:
            if isinstance(node.func, ast.Attribute) and not self.receiver_unread(node.func.value):
                self.note(node, node)
        return codes


def other_run_main(dotted: str) -> bool:
    """Whether a dotted name an import gives is a run_main of a module other than ejryan89-skill-core's console and
    Python's own, which may exit with what the function it is given returns, read nowhere: its module's own reading
    leaves that exit to its callers, as `ExitSites.passed_on` reads it."""
    module, _, name = dotted.rpartition(".")
    return bool(module) and name == RUN_MAIN.rpartition(".")[2] and dotted != RUN_MAIN and not standard_module(module)


def dotted_root(node: ast.expr) -> ast.Name | None:
    """The name a dotted name starts at, or None for any other expression: only a dotted name names a constant."""
    while isinstance(node, ast.Attribute):
        node = node.value
    return node if isinstance(node, ast.Name) else None


def exit_codes(
    tree: ast.Module, locate: exit_constants.Locate = no_modules, reads: ModuleRead = standard_module
) -> tuple[set[int], list[tuple[int, str]]]:
    """The codes a script's exits give, each read where it is written and none followed, and each place an exit's code
    is not read, by its line and the expression as written. An exit is an exit call or SystemExit, called or raised as
    the class, named by the dotted name the module's imports resolve it to, as ejryan89-skill-core's exit_calls and
    python_names read it, so `from sys import exit as leave` is one; a call of console.run_main; and a SystemExit
    subclass of the script's own. Its code is read by exit_calls as validation's
    exit tables read it: no code, or a SystemExit raised as the class, exits 0, a message 1, a call Python refuses for
    its arguments 1; otherwise an int literal, a constant ejryan89-skill-core's exit_constants reads, an import's
    through each module `locate` finds, each arm of a conditional, or a call of the script's own module-level function,
    which gives what it returns, read the same way. A run_main call exits with what the function it is given returns,
    the script's own by its plain name or a lambda's body, and a script's own module-level run_main that exits with what
    its parameter returns is read where it is called. A SystemExit subclass of the script's own is read as
    `ExitSites.exit_class` reads it. Each other exit is unread, never no exit, and recorded where the reader loses
    sight of it: a code another expression gives, a local or a parameter among them, at the expression; a reference to
    an exit call or run_main that is not a call or a raise of it, as a name bound to it, an unpacking, a
    functools.partial, an argument, a return, a display, or a value that chooses it, at the reference, as
    `ExitSites.sighted` reads one that stays in sight; `sys`, `os`, or `builtins` used as a value, as
    `ExitSites.module_taken` reads it, at the reference; a call or a raise of a name its scope binds otherwise than by
    one import, spelled as an exit call or bound by an import of one, as `exit = print` or `def stop(sys)` before
    `sys.exit(3)`, at the call; a SystemExit subclass that takes its code from its callers, and a class with a base
    another module gives that sets its own code, at its class; and an import
    of a module `reads` reads as neither the scan's nor Python's own, or a relative import, whose code may exit with
    any code, at the import. A method called exit, such as argparse's `parser.exit(status=5)` or a subclass's
    `self.exit`, is unread at the call, unless its receiver is already recorded, and so is an os.exec* call, which
    ends the script with the code of the program it starts. A function or a class an import names from a module the
    scan reads is not followed: that module's own exits are read where they are written, as `status_lines` reads each
    module a skill reaches.
    Stated limits: an exit reached through text exec or eval runs, or through a module importlib, __import__, or
    sys.modules gives, is not read; a SystemExit whose code is set after it is made, as `e = SystemExit(); e.code = 3`,
    is read as the code it was made with; and a builtin rebound through the builtins module, as `builtins.exit = print`,
    is read as the builtin."""
    reading = ExitSites(tree, locate, reads)
    codes = reading.read()
    return codes, list(reading.unread)


def escaping_references(tree: ast.Module, calls: CallTargets, parents: dict[int, ast.AST]) -> Iterator[ast.expr]:
    """Each reference to a print, through any form CallTargets reads, that leaves the reader's sight, as `escapes`
    reads it: what is done with it may run it anywhere, so a print may be any call. What holds an attribute is read as
    the attribute's own reference, never as a print.
    Stated limits: a reference the script reaches through a module object rather than a name or an attribute, such
    as `importlib.import_module('builtins').print`, `__import__('builtins').print`, `vars(builtins)['print']`,
    `__builtins__.print`, or `operator.attrgetter('print')(builtins)`, or through text exec or eval runs, is no
    reference, so it is not read as a print."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Name | ast.Attribute) or not isinstance(node.ctx, ast.Load):
            continue
        holder = parents.get(id(node))
        if isinstance(holder, ast.Attribute) and holder.value is node:
            continue  # what holds an attribute is read as the attribute's own reference
        if not calls.follows(node):
            continue  # a reference is read only where it may be a print: CallTargets follows it or reads it as one
        try:
            prints = any(
                name in PRINT_REFERENCES for each in calls.targets(node) for name in calls.resolved(each.callee)
            )
        except FollowedTooDeep:
            prints = True  # a reference followed past the bound may be a print
        if prints and escapes(node, parents, calls):
            yield node


def escapes(node: ast.expr, parents: dict[int, ast.AST], calls: CallTargets) -> bool:
    """Whether what is done with a reference to a function leaves the reader's sight, read up through the
    expressions that pass it on: an if-expression's arm, an `or`, a starred item, a subscript, and a
    functools.partial's function, each read further, and an assignment expression's value, read further unless a
    display holds the reference. It stays in sight as a call's function, which the print reader reads, as
    the whole value an assignment outside a class body binds to names, which CallTargets follows, as a function a
    call compares, such as isinstance's or pytest.raises' class, and where it runs nothing and is kept nowhere: a
    statement of its own, a test, a comparison, an except clause's class, a raise, and a formatted value. Anywhere
    else, such as a call's argument, a default, a return, a loop, an assignment to anything but names, a class
    body's name, which becomes the class's attribute, an element of a display an assignment binds, a decorator, or
    a class's base, it leaves. An annotation names a type and runs nothing, so one stays in sight."""
    if annotates(node, parents):
        return False
    shown = False
    held: ast.AST = node
    while True:
        parent = parents.get(id(held))
        if isinstance(parent, ast.Call):
            if parent.func is held:
                return False
            partial = "functools.partial" in calls.resolved(parent.func)
            if partial and parent.args and parent.args[0] is held:
                held = parent
                continue
            return last_name(parent.func) not in MATCHING_CALLS
        if isinstance(parent, ast.keyword):
            call = parents.get(id(parent))
            return not (isinstance(call, ast.Call) and last_name(call.func) in MATCHING_CALLS)
        if (
            isinstance(parent, ast.BoolOp | ast.Starred)
            or (isinstance(parent, ast.IfExp) and parent.test is not held)
            or (isinstance(parent, ast.Subscript) and parent.value is held)
        ):
            held = parent
        elif isinstance(parent, ast.List | ast.Tuple | ast.Set | ast.Dict):
            shown = True
            held = parent
        elif isinstance(parent, ast.NamedExpr) and parent.value is held and not shown:
            held = parent
        elif isinstance(parent, ast.Assign | ast.AnnAssign) and parent.value is held:
            bound = parent.targets if isinstance(parent, ast.Assign) else [parent.target]
            names = all(isinstance(target, ast.Name) for target in bound)
            return shown or not names or isinstance(scope_of(parent, parents), ast.ClassDef)
        else:
            return not isinstance(parent, SIGHTED_USES)


def annotates(node: ast.expr, parents: dict[int, ast.AST]) -> bool:
    """Whether an expression is part of an annotation: a parameter's, a function's return's, or an annotated
    assignment's."""
    held: ast.AST = node
    while isinstance(parent := parents.get(id(held)), ast.expr):
        held = parent
    return (
        (isinstance(parent, ast.arg) and parent.annotation is held)
        or (isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef) and parent.returns is held)
        or (isinstance(parent, ast.AnnAssign) and parent.annotation is held)
    )


def scope_of(node: ast.AST, parents: dict[int, ast.AST]) -> ast.AST | None:
    """The function, lambda, class, or module whose scope a node's names are bound in."""
    holder = parents.get(id(node))
    while holder is not None and not isinstance(holder, (*exit_constants.SCOPE_NODES, ast.Module)):
        holder = parents.get(id(holder))
    return holder


def kept_names(node: ast.expr, parents: dict[int, ast.AST]) -> set[str]:
    """The attribute names a reference becomes the value of, by the statement that holds it: each attribute an
    assignment sets, and each name one binds in a class body, which becomes the class's attribute."""
    holder = parents.get(id(node))
    while isinstance(holder, ast.expr | ast.keyword):
        holder = parents.get(id(holder))
    if not isinstance(holder, ast.Assign | ast.AnnAssign):
        return set()
    bound = holder.targets if isinstance(holder, ast.Assign) else [holder.target]
    in_class = isinstance(scope_of(holder, parents), ast.ClassDef)
    return {
        each.attr if isinstance(each, ast.Attribute) else each.id
        for target in bound
        for each in ast.walk(target)
        if isinstance(each, ast.Attribute) or (in_class and isinstance(each, ast.Name))
    }


def python_facts(
    text: str, locate: exit_constants.Locate = no_modules, reads: ModuleRead = standard_module
) -> ScriptFacts:
    """What a Python script prints and exits with: its exits as `exit_codes` reads them, a constant an import names
    read in each module `locate` finds, and an import of a module `reads` does not read unread; 1, which an exception
    it does not catch exits with; ejryan89-skill-core's run_main's codes and FAILED line where it imports run_main; and
    argparse's usage error, 2, where it imports from argparse."""
    tree = python_reader.parse(text)
    facts = ScriptFacts()
    docstrings = docstring_ids(tree)
    parents = parent_nodes(tree)
    calls = CallTargets(tree)
    for reference in escaping_references(tree, calls, parents):
        calls.prints_escape = True
        calls.printing_attributes |= kept_names(reference, parents)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            string_facts(facts, node, node.value, parents, calls)
        elif isinstance(node, ast.Constant) and isinstance(node.value, bytes):
            string_facts(facts, node, node.value.decode("latin-1"), parents, calls)
    codes, facts.unread = exit_codes(tree, locate, reads)
    facts.codes |= codes | {UNCAUGHT_CODE}
    names = {
        alias.name for node in ast.walk(tree) if isinstance(node, ast.Import | ast.ImportFrom) for alias in node.names
    }
    if "run_main" in names:
        facts.words.add("FAILED")
        facts.codes |= RUN_MAIN_CODES
    if any(found.module == "argparse" for found in module_imports(tree)):
        facts.codes.add(USAGE_CODE)
    return facts


def powershell_views(text: str) -> tuple[str, str]:
    """Two views of a PowerShell script, each as long as its text and breaking its lines where it does: its code,
    with each comment blanked, and its statements, with each comment blanked and the text of each string masked, so a
    reader finds a statement's words where PowerShell runs them without pwsh, which may be absent where audit-skill
    runs. A comment is a `#` or a `<#` where a token starts, at a line's start or after a space, a tab, or one of
    POWERSHELL_WORD_BREAKS, and runs to the line's end or past the next `#>`. A string is a quoted one, in straight or
    curly quotes, whose same kind of quote doubled, or, in double quotes, a backtick, escapes a quote, or a here-string
    from `@"` or `@'` at a line's end to the same kind of quote and `@` at a later line's start; a quote a backtick
    escapes outside a string starts none. The statements view masks an expanding string's text, a double-quoted
    one's or a double-quoted here-string's, with POWERSHELL_EXPANDING and a verbatim one's with POWERSHELL_VERBATIM,
    so a reader can find a subexpression an expanding string runs. Stated limits: a quote inside such a
    subexpression ends the string early, and a `#` after another blank pwsh skips, such as a vertical tab or
    U+00A0, is deliberately read as code, which reads more, never less."""
    code, statements = list(text), list(text)
    index = 0
    while index < len(text):
        starts_token = index == 0 or text[index - 1] in POWERSHELL_WORD_BREAKS
        if text[index] == "`":
            index += 2
        elif starts_token and text.startswith("<#", index):
            close = text.find("#>", index + 2)
            end = len(text) if close < 0 else close + 2
            _mask(code, statements, index, end, " ")
            index = end
        elif starts_token and text[index] == "#":
            line_end = LINE_BREAK.search(text, index)
            end = len(text) if line_end is None else line_end.start()
            _mask(code, statements, index, end, " ")
            index = end
        elif here := POWERSHELL_HERE_STRING.match(text, index):
            expanding = here.group(1) in POWERSHELL_DOUBLE_QUOTES
            quotes = POWERSHELL_DOUBLE_QUOTES if expanding else POWERSHELL_SINGLE_QUOTES
            closing = re.compile(rf"(?:\r\n|\r|\n)[{quotes}]@").search(text, here.end())
            end = len(text) if closing is None else closing.start()
            fill = POWERSHELL_EXPANDING if expanding else POWERSHELL_VERBATIM
            _mask(statements, statements, here.end(), end, fill)
            index = len(text) if closing is None else closing.end()
        elif text[index] in POWERSHELL_DOUBLE_QUOTES or text[index] in POWERSHELL_SINGLE_QUOTES:
            end = _string_end(text, index)
            fill = POWERSHELL_EXPANDING if text[index] in POWERSHELL_DOUBLE_QUOTES else POWERSHELL_VERBATIM
            _mask(statements, statements, index + 1, end - 1, fill)
            index = end
        else:
            index += 1
    return "".join(code), "".join(statements)


def _mask(first: list[str], second: list[str], start: int, end: int, fill: str) -> None:
    """Replace each character from start to end in both views with `fill`, but a CR or an LF, which keeps its line."""
    for at in range(start, end):
        if first[at] not in "\r\n":
            first[at] = second[at] = fill


def _string_end(text: str, start: int) -> int:
    """Where the quoted string starting at `start` ends, just past its closing quote, or the text's end when none
    closes it."""
    double = text[start] in POWERSHELL_DOUBLE_QUOTES
    quotes = POWERSHELL_DOUBLE_QUOTES if double else POWERSHELL_SINGLE_QUOTES
    index = start + 1
    while index < len(text):
        escaped = double and text[index] == "`"
        if escaped or (text[index] in quotes and index + 1 < len(text) and text[index + 1] in quotes):
            index += 2
        elif text[index] in quotes:
            return index + 1
        else:
            index += 1
    return len(text)


def shell_facts(text: str, suffix: str) -> ScriptFacts:
    """What a shell script prints and exits with: a Bash script's as `bash_facts` reads it, and a PowerShell script's
    from each of its lines, which its tokenizer ends at CR, LF, and CRLF, as `text_lines` splits them, read through
    `powershell_views`: its status words and the lines it prints from its code, comments left out, and its exits from
    its statements, comments left out and strings masked. An exit is the exit keyword, in any case, as PowerShell
    reads its keywords, where a statement starts: at a line's start, unless the line before ends with a backtick or a
    single pipe, which carry its statement on, where `||` and `&&` do not, or after `;`, `{`, `}`, `=`, `$(`, `@(`,
    `&&`, or `||`; and a call that ends the process with a code, `[Environment]::Exit(<code>)`,
    `[System.Environment]::Exit(<code>)`, or `$host.SetShouldExit(<code>)`, anywhere in a statement. One given ASCII
    digits within the digit limit exits with them, and one given anything else is unread, by its line and its code
    as written. An exit inside an expanding string's `$(...)`, and an `Invoke-Expression`, `iex`, or
    `[scriptblock]::Create` argument, are unread, by the line and the text as written, since only running them
    settles the code. A line `powershell_terminates` reads as one a terminating error may end the script on gives 1,
    which pwsh exits with for one nothing catches."""
    if suffix.casefold() != ".ps1":
        return bash_facts(text)
    facts = ScriptFacts()
    code, statements = powershell_views(text)
    facts.unread += expanded_exits(text, code, statements)
    continued = False
    for number, (line, statement, written) in enumerate(
        zip(text_lines(code), text_lines(statements), text_lines(text), strict=True), start=1
    ):
        facts.words.update(ANY_STATUS_WORD.findall(line))
        for match in SHELL_PRINT.finditer(line):
            facts.lines.setdefault(match.group(1), number)
        exits = [match for match in POWERSHELL_EXIT.finditer(statement) if match.group("lead") or not continued]
        for match in sorted([*exits, *POWERSHELL_EXIT_CALL.finditer(statement)], key=lambda match: match.start()):
            given = written[match.start("code") : match.end("code")].strip()
            # An exit given anything but ASCII digits within the digit limit, as `exit $rc`, `exit 3.5`, or `exit
            # 0x3`, gives a code only running settles, so it is unread, never no exit and never a code.
            if (read := whole_number.parse(given)) is not None:
                facts.codes.add(read)
            elif given or match.re is POWERSHELL_EXIT_CALL:
                facts.unread.append((number, given or "()"))
        # Invoke-Expression and [scriptblock]::Create run their argument as a script, which may exit with any code.
        facts.unread += [
            (number, written[run.start() : run.end()].strip()) for run in POWERSHELL_INVOKED.finditer(statement)
        ]
        if powershell_terminates(line, statement, continued):
            facts.codes.add(UNCAUGHT_CODE)
        ending = statement.rstrip()
        # A backtick or a pipe carries the statement on; `||` and `&&` end a pipeline, so what follows starts one.
        continued = ending.endswith("`") or (ending.endswith("|") and not ending.endswith("||"))
    return facts


def powershell_terminates(code: str, statement: str, continued: bool) -> bool:
    """Whether a line of a PowerShell script may end it with a terminating error, given the line's code and its
    statements as powershell_views gives them, and whether the line before carries its statement on: an assignment to
    $ErrorActionPreference or an -ErrorAction parameter whose value `stops` cannot rule out Stop, a throw where a
    statement starts, or a ThrowTerminatingError call, each outside strings and comments, as POWERSHELL_PREFERENCE,
    POWERSHELL_ERROR_ACTION, POWERSHELL_THROW, and POWERSHELL_THROW_CALL read them. Stated limits: a preference set
    by Set-Variable or through $PSDefaultParameterValues, an ErrorAction passed by splatting, as `@p` where
    `$p = @{ ErrorAction = 'Stop' }`, an -ErrorAction or a throw inside an expanding string's `$(...)`, and a bare
    throw after `??` or in a ternary's branch, a ParserError pwsh refuses the script for before it runs, whose exit 1
    is the parse failure's, are not read (`?? $(throw 'x')`, which runs, is read); an -ea a native command takes is
    read as the parameter, a throw or an -ErrorAction a try statement catches is read as ending the script, and so
    are a preference only a function's scope holds and a ThrowTerminatingError call inside an advanced function,
    which ends only its statement, which read more, never less."""
    if any(stops(code, found.end()) for found in POWERSHELL_PREFERENCE.finditer(statement)):
        return True
    for found in POWERSHELL_ERROR_ACTION.finditer(statement):
        name = found.group("name").casefold()
        if (name == "ea" or "erroraction".startswith(name)) and stops(code, found.end()):
            return True
    throws = (found for found in POWERSHELL_THROW.finditer(statement) if found.group("lead") or not continued)
    return any(throws) or POWERSHELL_THROW_CALL.search(statement) is not None


def stops(code: str, start: int) -> bool:
    """Whether the ErrorAction value written from `start` in a line of a PowerShell script's code, after any blanks,
    may be Stop: true unless it is, quoted or not, a name or a number among POWERSHELL_CONTINUING or an
    ActionPreference member it names, so a variable, an expression, a value the line does not hold, and Stop, Inquire,
    which fails under -NonInteractive, and Break are each read as one that ends the script."""
    at = start
    while at < len(code) and code[at] in " \t":
        at += 1
    if at < len(code) and (code[at] in POWERSHELL_DOUBLE_QUOTES or code[at] in POWERSHELL_SINGLE_QUOTES):
        value = code[at + 1 : _string_end(code, at) - 1]
    else:
        end = at
        while end < len(code) and not code[end].isspace() and code[end] not in ";})|,":
            end += 1
        value = code[at:end]
    if member := POWERSHELL_PREFERENCE_MEMBER.fullmatch(value):
        value = member.group(1)
    return value.casefold() not in POWERSHELL_CONTINUING


def expanded_exits(text: str, code: str, statements: str) -> list[tuple[int, str]]:
    """Each subexpression an expanding string runs, from its `$(` to the parenthesis that closes it or the string's
    end, that holds an exit, the keyword or a call that ends the process, as an unread exit by its line and its
    text as written: running the string runs the exit, with a code only running settles."""
    starts = line_starts(text)
    found: list[tuple[int, str]] = []
    for opened in re.finditer(r"\$\(", code):
        at = opened.start()
        if statements[at] != POWERSHELL_EXPANDING:
            continue
        depth, end = 0, at + 1
        while end < len(code) and (statements[end] == POWERSHELL_EXPANDING or statements[end] in "\r\n"):
            depth += {"(": 1, ")": -1}.get(code[end], 0)
            end += 1
            if depth == 0:
                break
        inner = code[at:end]
        if POWERSHELL_EXIT_WORD.search(inner) or POWERSHELL_EXIT_CALL.search(inner):
            found.append((line_index(starts, at) + 1, " ".join(text[at:end].split())))
    return found


def bash_facts(text: str) -> ScriptFacts:
    """What a Bash script prints and exits with, read through the one Bash grammar, so a comment holds nothing and a
    line ends at LF alone: the status words of every word each command expands, a function's name, and each
    here-document's body; the status word each echo or printf starts its first word after its options with, on the
    line its command starts on; and the code each exit command names, wherever a command runs, in a substitution,
    past a wrapper, and in the script eval, a shell's -c, or a trap's action runs. Each exit whose code comes from
    elsewhere is unread, by its line and its command as written: an exit given anything but ASCII digits within the
    digit limit, by its word; a bare exit, which exits with the last command's status; an exec that runs a program,
    which exits in the script's place; a set or shopt that turns errexit on, under which any command that fails
    ends the script with its own status, and a first line `#!` that starts the shell with it; and the script's end, as
    `script_end` reads it. Raises BashSyntaxError where the grammar refuses the script."""
    facts = ScriptFacts()
    for command in bash_syntax.every_command(text):
        if isinstance(command, bash_syntax.FunctionDefinition):
            facts.words.update(ANY_STATUS_WORD.findall(command.name or ""))
            continue
        for word in bash_syntax.expanded_words(command):
            facts.words.update(ANY_STATUS_WORD.findall(bash_syntax.word_text(word)))
        for document in bash_syntax.here_documents(command):
            facts.words.update(ANY_STATUS_WORD.findall(document.body))
    if errexit_shebang(text):
        facts.unread.append((1, text_lines(text)[0].strip()))
    for command in bash_syntax.simple_commands(text):
        written = " ".join(word.raw for word in command.words)
        for line, words in simple_command_programs(command):
            bash_command_facts(facts, line, words, written)
    facts.unread += script_end(bash_syntax.parse(text))
    return facts


def bash_command_facts(facts: ScriptFacts, line: int, words: list[str], written: str) -> None:
    """Add what one program a Bash command runs prints and exits with to `facts`, as bash_facts reads it, `words` its
    words from the program's name, each part only running settles as git_subcommands' UNREAD_PART, and `written` the
    command's words as written."""
    if command_wrappers.bash_program(words[0]) in BASH_PRINTS:
        printed = [PRINTED_STATUS.match(word) for word in dropwhile(PRINT_OPTION.fullmatch, words[1:])][:1]
        if printed and printed[0]:
            facts.lines.setdefault(printed[0].group(1), line)
    elif words[0] == "exit" and len(words) == 1:
        facts.unread.append((line, "exit"))
    # A code past the digit limit, in digits other than ASCII, or given what only running settles is unread.
    elif words[0] == "exit":
        if (code := whole_number.parse(words[1])) is None:
            facts.unread.append((line, words[1]))
        else:
            facts.codes.add(code)
    elif words[0] == "exec" and command_wrappers.unwrapped(words):
        facts.unread.append((line, written))
    elif words[0] in ("set", "shopt"):
        # The grammar refuses a set or a shopt given a word it does not settle where it reads an option (bash_syntax's
        # option_refusal), so each word here is one it reads as written.
        changes, _ = bash_syntax.option_changes(words[0], list(words[1:]))
        if any(on and key in ERREXIT_KEYS for key, on in changes):
            facts.unread.append((line, written))


def errexit_options(options: list[str]) -> bool:
    """Whether a shell started with these words before its script runs it with errexit on, read as set reads them; a
    long option, as --norc, is the shell's own and turns none on, and neither does the value one takes, as --rcfile's
    file."""
    texts: list[str | None] = []
    value_next = False
    for word in options:
        if value_next:
            value_next = False
        elif word.startswith("--"):
            value_next = word in command_wrappers.BASH_LONG_OPTIONS_WITH_VALUE
        else:
            texts.append(word)
    changes, _ = bash_syntax.option_changes("set", texts)
    return any(on and key in ERREXIT_KEYS for key, on in changes)


def shell_option_words(words: list[str]) -> list[str]:
    """The options words after a shell's name start with, each with the value one takes: each word that opens with
    `-` or `+`, the word after one whose last letter is among command_wrappers' SHELL_ARGUMENT_LETTERS, as -o's set
    option, and the word after a long option among its BASH_LONG_OPTIONS_WITH_VALUE, up to the first that is none."""
    taken: list[str] = []
    value_next = False
    for word in words:
        if not value_next and word[:1] not in ("-", "+"):
            break
        taken.append(word)
        if value_next:
            value_next = False
        elif word.startswith("--"):
            value_next = word in command_wrappers.BASH_LONG_OPTIONS_WITH_VALUE
        else:
            value_next = word[-1:] in command_wrappers.SHELL_ARGUMENT_LETTERS
    return taken


def shell_positions(words: list[str]) -> list[int]:
    """The index of each word that names a shell command_wrappers' SCRIPT_SHELLS names, in order."""
    return [
        index
        for index, word in enumerate(words)
        if command_wrappers.bash_program(word) in command_wrappers.SCRIPT_SHELLS
    ]


def errexit_shebang(text: str) -> bool:
    """Whether a script's first line is a `#!` line that starts a shell with errexit on, as `#!/bin/bash -e` or
    `#!/usr/bin/env -S bash -eu`: the words after the first one command_wrappers' SCRIPT_SHELLS names, up to the first
    that is no option."""
    first = text_lines(text)[0] if text else ""
    if not first.startswith("#!"):
        return False
    words = first[2:].split()
    shells = shell_positions(words)
    if not shells:
        return False
    return errexit_options(shell_option_words(words[shells[0] + 1 :]))


def script_end(tree: bash_syntax.CommandList) -> list[tuple[int, str]]:
    """The unread exits a Bash script's end gives, read where it is written, nothing followed: a script exits with
    its last command's status. An empty list, a function's definition, a command in the background, an assignment
    with no command substitution, a simple command whose program is one of SETTLED_ENDS, and an exec of redirections
    alone settle at 0; an exit or an exec that runs a program is recorded where bash_facts reads it; an if or a case
    gives each branch's end, and 0 when no branch runs; a group or a subshell its body's end. Any other simple command
    is unread by its words as written, and a loop, an arithmetic command, a pipeline of more than one command or a
    negated one, an && or || list, and an assignment's command substitution are unread on the line their first word
    starts, by what they are."""
    if not tree.items:
        return []
    and_or, background = tree.items[-1]
    if background:
        return []
    line = first_word_line(and_or)
    if and_or.rest:
        return [(line, "<the script's end: an && or || list>")]
    if and_or.first.negated or len(and_or.first.commands) > 1:
        return [(line, "<the script's end: a pipeline>")]
    command = and_or.first.commands[0]
    if isinstance(command, bash_syntax.Simple):
        return simple_end(command)
    if isinstance(command, bash_syntax.If):
        bodies = [body for _, body in command.clauses] + ([command.otherwise] if command.otherwise else [])
        return [found for body in bodies for found in script_end(body)]
    if isinstance(command, bash_syntax.Case):
        return [found for body in command.branches for found in script_end(body)]
    if isinstance(command, bash_syntax.Group | bash_syntax.Subshell):
        return script_end(command.body)
    if isinstance(command, bash_syntax.Loop):
        article = "an" if command.kind == "until" else "a"
        return [(line, f"<the script's end: {article} {command.kind} loop>")]
    if isinstance(command, bash_syntax.Arithmetic):
        return [(line, "<the script's end: an arithmetic command>")]
    return []  # a function's definition


def simple_end(command: bash_syntax.Simple) -> list[tuple[int, str]]:
    """The unread exit a simple command that ends a Bash script gives, as `script_end` reads it."""
    words = list(dropwhile(lambda word: word.assignment is not None, command.words))
    if not words:
        assigned = any(word.substitutions for word in command.words)
        return [(command.line, "<the script's end: an assignment's command substitution>")] if assigned else []
    program = bash_syntax.settled_text(words[0])
    name = None if program is None else command_wrappers.bash_program(program)
    # An exit, and an exec that runs a program, are recorded where bash_facts reads them; an exec of redirections
    # alone, as `exec 3>&1`, settles at 0.
    if name in SETTLED_ENDS or name in ("exit", "exec"):
        return []
    return [(command.line, " ".join(word.raw for word in command.words))]


def first_word_line(node: object) -> int:
    """The line the first word, command, or function's definition of a part of a Bash script's tree starts on, read in
    the order the script writes them; 1 when it holds none."""
    pending: list[object] = [node]
    while pending:
        each = pending.pop(0)
        if isinstance(each, bash_syntax.Word | bash_syntax.Simple | bash_syntax.FunctionDefinition) and each.line:
            return each.line
        if isinstance(each, bash_syntax.CommandList):
            pending[:0] = [and_or for and_or, _ in each.items]
        elif isinstance(each, bash_syntax.AndOr):
            pending[:0] = [each.first, *(pipeline for _, pipeline in each.rest)]
        elif isinstance(each, bash_syntax.Pipeline):
            pending[:0] = list(each.commands)
        elif isinstance(each, bash_syntax.Loop):
            pending[:0] = [*(each.words or []), *each.header, *([each.condition] if each.condition else []), each.body]
        elif isinstance(each, bash_syntax.If):
            pending[:0] = [each.clauses[0][0]] if each.clauses else []
        elif isinstance(each, bash_syntax.Case):
            pending[:0] = [each.word]
        elif isinstance(each, bash_syntax.Arithmetic):
            pending[:0] = [each.expression]
        elif isinstance(each, bash_syntax.Group | bash_syntax.Subshell):
            pending[:0] = [each.body]
    return 1


def python_refusal(error: Exception) -> str:
    """Why a script python_reader refused cannot be read: "not valid Python", or, for a tree the parser read that nests
    past the reader's bound, which is valid Python, that it is Python nesting deeper than the reader follows."""
    if str(error) == python_reader.FOLLOWED:
        return f"Python that {python_reader.FOLLOWED}"
    return "not valid Python"


def script_facts(
    path: Path,
    text: str | None = None,
    locate: exit_constants.Locate = no_modules,
    reads: ModuleRead = standard_module,
) -> ScriptFacts:
    """What a script prints and exits with, from its text, which the caller read or `require_text` reads, a Python
    script's exits read where they are written, as `exit_codes` reads them, with a constant an import names read in
    each module `locate` finds, and each import `reads` reads as no module of the scan's or Python's own unread. One
    that is not UTF-8 text, not valid Python or Python nested deeper than python_reader follows, or Bash the grammar
    refuses, fails: what it prints cannot be measured, and reading it as printing nothing would compare the Markdown
    with less than the skill runs. A script whose suffix is none of STATUS_SCRIPT_SUFFIXES, as a Node script a command
    runs, is read by `unread_script_facts`."""
    if text is None:
        text = require_text(path)
    if path.suffix.casefold() not in STATUS_SCRIPT_SUFFIXES:
        return unread_script_facts(text, path.suffix)
    if path.suffix.casefold() != ".py":
        try:
            return shell_facts(text, path.suffix)
        except BashSyntaxError as exc:
            raise InputError(f"cannot read {posix(path)}: not Bash the grammar reads ({exc})") from exc
    try:
        return python_facts(text, locate, reads)
    except python_reader.CONTENT_ERRORS as exc:
        raise InputError(f"cannot read {posix(path)}: {python_refusal(exc)}") from exc


class ScriptReadings:
    """What `script_facts` read in each script, kept so that one several skills share, as ejryan89-skill-core's are,
    is read once. A script's facts rest on its suffix, its text, and what its two lookups answer, so each reading is
    kept with every answer it took, and a script of the same suffix and text takes it only where its own lookups give
    the same answers. A script that is refused, or whose lookup raises, raises each time and keeps nothing."""

    def __init__(self) -> None:
        self._kept: dict[tuple[str, str], list[tuple[dict[tuple[str, str], object], ScriptFacts]]] = {}

    def facts(self, path: Path, text: str, locate: exit_constants.Locate, reads: ModuleRead) -> ScriptFacts:
        """What `script_facts` gives for the script, which a caller reads and never changes."""
        lookups: dict[str, Callable[[str], object]] = {"locate": locate, "reads": reads}
        kept = self._kept.setdefault((path.suffix, text), [])
        for answers, facts in kept:
            if all(lookups[lookup](dotted) == answer for (lookup, dotted), answer in answers.items()):
                return facts
        taken: dict[tuple[str, str], object] = {}

        def located(dotted: str) -> exit_constants.ModuleConstants | None:
            found = taken["locate", dotted] = locate(dotted)
            return found

        def read(dotted: str) -> bool:
            found = taken["reads", dotted] = reads(dotted)
            return found

        facts = script_facts(path, text, located, read)
        kept.append((taken, facts))
        return facts


def unread_script_facts(text: str, suffix: str) -> ScriptFacts:
    """What a script in a language the inventory does not read, one whose suffix is none of STATUS_SCRIPT_SUFFIXES,
    shows it prints and exits with. Where a line starts and what ends it are not read, so each status word its text
    holds, comments included, may be one it prints and may start a line it prints, at the line where it first appears,
    and each word's start a non-word character follows, as CONFIG_ in `CONFIG_${kind}`, may be completed at run time.
    Its exit is unread, on its first line, as the whole script with its suffix as written, or none, since any code it
    gives is one only running settles."""
    facts = ScriptFacts(
        unread=[(1, f"<the whole {suffix} script, not read>" if suffix else "<the whole script, not read>")]
    )
    for number, line in enumerate(text_lines(text), start=1):
        for word in ANY_STATUS_WORD.findall(line):
            facts.words.add(word)
            if len(word) >= STATUS_WORD_LENGTH:
                facts.lines.setdefault(word, number)
        facts.prefixes.update(OPEN_WORD_PREFIX.findall(line))
    return facts


def python_trees(texts: dict[Path, str]) -> dict[Path, ast.Module]:
    """The syntax tree of each Python script of `texts` that parses, by the path the runtime opens it at; one that
    does not parse is left to script_facts to fail on."""
    found: dict[Path, ast.Module] = {}
    for path, text in texts.items():
        if path.suffix.casefold() != ".py":
            continue
        try:
            found[opened_path(path)] = python_reader.parse(text)
        except python_reader.CONTENT_ERRORS:
            continue
    return found


def python_constants(trees: dict[Path, ast.Module]) -> dict[Path, exit_constants.ModuleConstants]:
    """The constants of each Python script of `trees`, by the path the runtime opens it at."""
    return {path: exit_constants.read(tree, import_aliases(tree)) for path, tree in trees.items()}


def module_path(path: Path, folders: list[Path], modules: Mapping[Path, T], dotted: str) -> Path | None:  # noqa: UP047 - an entry point compiles as the oldest grammar it refuses
    """The path of the module a script at `path` imports by its dotted name, as Python finds it from the script's
    own folder and then from `folders`, among `modules`, or None for one not among them."""
    relative = Path(*dotted.split("."))
    for folder in (path.parent, *folders):
        for candidate in (folder / relative.with_suffix(".py"), folder / relative / "__init__.py"):
            if opened_path(candidate) in modules:
                return opened_path(candidate)
    return None


def module_reads(
    path: Path, folders: list[Path], trees: dict[Path, ast.Module], packages: frozenset[Path]
) -> ModuleRead:
    """Whether the exit reader reads, or Python ships, a module a script at `path` imports, by its dotted name: one
    module_path finds among the scripts the status lines read, from the script's folder and then from `folders`, is
    read there, and one of Python's own is Python's, unless a folder module_path searches holds an entry of its first
    name the scan does not read, such as a package, which Python finds first."""

    def reads(dotted: str) -> bool:
        if module_path(path, folders, trees, dotted) is not None:
            return True
        first = dotted.partition(".")[0]
        return standard_module(dotted) and not any(folder / first in packages for folder in (path.parent, *folders))

    return reads


def reached(
    starts: list[Path], folders: list[Path], trees: dict[Path, ast.Module], texts: Mapping[Path, str | None]
) -> set[Path]:
    """The scripts `starts` names and each script among `texts` they reach, at any remove: each Python module an
    import reaches, as module_path finds each dotted name it names or binds, and each leading part of it, from the
    importing script's folder and then from `folders`; and each script a script runs or loads by a name it writes, as
    `named_scripts` reads it, or every script of `folders` where it runs or loads one by a name no literal gives."""
    found = set(starts)
    pending = list(starts)
    while pending:
        path = pending.pop()
        named = named_scripts(path, texts.get(path) or "", trees.get(path), folders, texts)
        if path in trees:
            for statement in module_imports(trees[path]):
                for dotted in {statement.module, *(target for _, target in statement.bindings)}:
                    parts = dotted.split(".")
                    for index in range(1, len(parts) + 1):
                        module = module_path(path, folders, trees, ".".join(parts[:index]))
                        named |= set() if module is None else {module}
        for script in named - found:
            found.add(script)
            pending.append(script)
    return found


def named_scripts(
    path: Path, text: str, tree: ast.Module | None, folders: list[Path], scripts: Mapping[Path, object]
) -> set[Path]:
    """The scripts among `scripts` a script at `path` runs or loads by a name it writes, found by their file name in
    the script's own folder and then in `folders`: for a Python script, each string but a docstring whose path ends
    in a script's file name, as a subprocess's argument list or runpy's run_path names it, and each module a string
    given to importlib's import_module, `__import__`, or runpy's run_module names, as module_path finds it; for any
    other script, each script path a line outside its comments names, as a Bash or PowerShell command runs it. A
    Python script that loads or runs one by anything but a string, and a line of any other that names the
    ejryan89-skill-core folder but no script there, may reach any script of `folders`, so it reaches them all.
    Stated limit: a script a Python script starts through a path no string names, as `CORE / name` given to a
    subprocess, is not reached. A name that carries a drive or a colon, as `C:stop.py`, names no script of these
    folders, since Windows joins it to its drive rather than to the folder, so it is never resolved."""
    resolved: dict[str, set[Path]] = {}

    def by_name(name: str) -> set[Path]:
        """The scripts among `scripts` a file name names in the script's folder and in `folders`, each name resolved
        once."""
        if name not in resolved:
            places = [] if ":" in name else [opened_path(folder / name) for folder in (path.parent, *folders)]
            resolved[name] = {place for place in places if place in scripts}
        return resolved[name]

    def every() -> set[Path]:
        """Every script of `folders`, listed only for a script that may reach any of them."""
        return {script for script in scripts if any(within(script, folder, strict=True) for folder in folders)}

    found: set[Path] = set()
    if tree is None:
        for line in text_lines(text):
            # A line is a comment where its `#` follows spaces and tabs, Bash's blanks; a PowerShell line whose `#`
            # follows another blank pwsh skips, such as U+00A0, is read as code too, which reads more, never less.
            if line.lstrip(" \t").startswith("#"):
                continue  # a comment runs nothing
            names = [re.split(r"[\\/]", match.group(0).strip("\"'"))[-1] for match in SCRIPT_FILE.finditer(line)]
            named = {script for name in names for script in by_name(name)}
            if not named and SKILL_CORE in line:
                return every() | found  # a core script by a name the line builds may be any of them
            found |= named
        return found
    docstrings = docstring_ids(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and last_name(node.func) in DYNAMIC_LOADS:
            given = node.args[0] if node.args else None
            if not (isinstance(given, ast.Constant) and isinstance(given.value, str)):
                return every()  # a module or a script by a name no string gives may be any of them
            module = None if last_name(node.func) == "run_path" else module_path(path, folders, scripts, given.value)
            found |= set() if module is None else {module}
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            for match in SCRIPT_FILE.finditer(node.value):
                found |= by_name(re.split(r"[\\/]", match.group(0))[-1])
    return found


def module_locator(
    path: Path, folders: list[Path], modules: dict[Path, exit_constants.ModuleConstants]
) -> exit_constants.Locate:
    """Find a module a script at `path` imports, by its dotted name, as Python finds it from the script's own folder and
    then from `folders`, ejryan89-skill-core's scripts, which a skill's script puts on its path: among the scripts the
    audit read alone, so a module outside them is not found and a constant it names is unread. The scan reads a
    folder's own files and none of its subfolders', so a package's `__init__.py` and its modules are among them only
    when a command runs one or sits beside one it runs; otherwise a constant a package holds is unread."""

    def locate(dotted: str) -> exit_constants.ModuleConstants | None:
        found = module_path(path, folders, modules, dotted)
        return None if found is None else modules[found]

    return locate


def repository_root(folder: Path) -> Path | None:
    """The nearest folder above a skill that holds a .git entry, where its commands run tools from, or None; a .git
    that is a link to nothing is none, since git reads nothing through it, and a .git entry it cannot look at raises
    the stat's OSError rather than passing to the folder above. Under a review's confinement it is the snapshot's
    root, as the snapshot holds no .git and no folder above it is read."""
    confinement = CONFINEMENT.get()
    if confinement is not None:
        confinement.judge(folder)
        return confinement.resolved
    return next((parent for parent in opened_path(folder).parents if is_there(parent / ".git")), None)


def is_script_name(path: Path) -> bool:
    """Whether a listed name is a script whose output the audit compares: not a regression suite, no skill's output."""
    return path.suffix.casefold() in STATUS_SCRIPT_SUFFIXES and not is_suite_name(path.name)


def skill_scripts(skill: Path, folder: Path, packages: set[Path] | None = None) -> list[Path]:
    """The scripts of `folder`, a folder of the skill folder `skill` as it names it, resolved, through a reader bound to
    the skill folder: a folder, or a script, that is a link leading out of it is passed over, as the walk passes one.
    Each other entry the reader does not read as a file is added to `packages`, when given, by its name in the folder
    resolved, as a package of its name may be."""
    reader = SnapshotReader(skill)
    if leads_out(reader, folder):
        return []
    if not reader.folder(folder):
        # Under a review's confinement, a folder every file of which the snapshot leaves unread is withheld.
        confine_listing(folder)
        return []
    scripts = []
    for path in reader.listing(folder):
        if is_script_name(path) and is_listed_file(reader, path):
            scripts.append(opened_path(path))
        elif packages is not None and not is_listed_file(reader, path):
            packages.add(opened_path(folder) / path.name)
    return scripts


def outside_scripts(folder: Path, packages: set[Path] | None = None) -> list[Path]:
    """`skill_scripts` of a folder outside the examined skill, which the status lines read by design, as
    TREE_READ_ALLOWED states, following its links, adding each entry that is not a file to `packages` as it does."""
    confine(folder)
    if not is_directory(folder):
        confine_listing(folder)
        return []
    entries = listed(folder)
    confine_listing(folder, [entry.name for entry in entries])
    scripts = []
    for path in entries:
        if is_script_name(path) and is_outside_file(path):
            scripts.append(opened_path(path))
        elif packages is not None and not is_outside_file(path):
            packages.add(opened_path(folder) / path.name)
    return scripts


def passed_over(skill: Path, script: Path) -> bool:
    """Whether a script a command names lies in the skill folder by its text, as named, which the folder's reader does
    not touch, as when a link on its way leads out of the folder: such a script is passed over unread, as the walk
    passes one, never read where the link leads. The folder is judged as the audit names it and as it opens."""
    named = lexical_absolute(script)
    for folder in dict.fromkeys((skill, opened_path(skill))):
        reader = SnapshotReader(folder)
        if within(named, reader.tree):
            return reader.refusal(script) is not None
    return False


def in_skill(skill: Path, path: Path) -> Path | None:
    """`path`, as the runtime opens it (`opened_path`), named under the skill folder `skill` as the audit names it,
    when it lies in the folder, or None outside it."""
    root = opened_path(skill)
    return skill.joinpath(*path.parts[len(root.parts) :]) if within(path, root) else None


def scripts_beside(skill: Path, folder: Path, packages: set[Path] | None = None) -> list[Path]:
    """The scripts of `folder`, resolved: those of a folder of the skill through its reader (`skill_scripts`), and
    those of one outside it, beside a script a command runs from the repository root or another skill, or
    ejryan89-skill-core's, as the outside read it is by design (`outside_scripts`), adding each entry that is not a
    file to `packages` as they do."""
    inside = in_skill(skill, opened_path(folder))
    return skill_scripts(skill, inside, packages) if inside is not None else outside_scripts(folder, packages)


def named_bytes(skill: Path, path: Path) -> bytes:
    """The bytes of a file a command of the skill folder `skill` runs, at `path` as the runtime opens it
    (`opened_path`): through a reader bound to the skill folder when it lies there, and as the outside read it is by
    design otherwise, a script a command runs from the repository root or another skill, or ejryan89-skill-core's."""
    inside = in_skill(skill, path)
    return outside_bytes(path) if inside is None else SnapshotReader(skill).contents(inside)


def script_text(skill: Path, path: Path) -> str:
    """The text of a script the status lines or the runtime needs read, at `path` as the runtime opens it
    (`named_bytes`)."""
    return required_text(path, lambda named: named_bytes(skill, named))


def script_is_present(script: Path) -> bool:
    """Whether a script a command names is there, a name the platform answers EINVAL for being one no file holds."""
    confine(script)
    try:
        return is_present(script)
    except NotAFile:
        raise
    except OSError as exc:
        if exc.errno == errno.EINVAL:
            return False
        raise


def command_script_names(
    folder: Path, root: Path | None, markdown: list[tuple[Path, list[str]]]
) -> list[tuple[Path, int, str, int, str, Path]]:
    """Each script the Markdown's commands name, through the skill-directory variable or from the repository root, as
    a repository skill runs a tool, by a suffix SCRIPT_FILE knows. Each is given by the Markdown file, its line, the
    command, where in it the name starts, the name as written, and the script's path, whether a file is there or not.
    A script only an unknown fence names is not found."""
    found: list[tuple[Path, int, str, int, str, Path]] = []
    for path, lines in markdown:
        start = body_start(lines)
        body = lines[start:]
        for line, command in fence_commands(body, start) + span_commands(body, start):
            first: dict[str, int] = {}
            for match in SCRIPT_FILE.finditer(command):
                # A suffix that runs on, as .js in "<report.json>", names no script.
                if not re.match(r"[\w.-]", command[match.end() :]):
                    first.setdefault(match.group(0).strip("\"'"), match.start())
            for text, at in first.items():
                if text.startswith(SKILL_DIR_PREFIX):
                    found.append((path, line, command, at, text, folder / text.removeprefix(SKILL_DIR_PREFIX)))
                elif root is not None and not text.startswith(("$", "~", "/")) and "://" not in text:
                    found.append((path, line, command, at, text, root / text))
    return found


def command_scripts(
    folder: Path, root: Path | None, markdown: list[tuple[Path, list[str]]]
) -> tuple[list[Path], list[str], list[str]]:
    """The scripts the Markdown's commands run, as `command_script_names` names them: those that exist, and a
    SCRIPT_MISSING line for each command naming one that does not, or, under a review's confinement, a SCRIPT_UNREAD
    line for one it refuses, with each such script as written and why, and each refusal's path and reason. A script
    named in the skill folder that a link leads out of is passed over (`passed_over`). A directory in a script's place
    raises file_presence's NotAFile, and a stat that fails raises its OSError; a name the platform cannot hold, such as
    one with a `?` on Windows, names no file, so it is missing."""
    found: list[Path] = []
    missing: list[str] = []
    unread: list[str] = []
    for path, line, _, _, text, script in command_script_names(folder, root, markdown):
        try:
            if passed_over(folder, script):
                continue
            present = script_is_present(script)
            resolved = opened_path(script) if present else None
        except Withheld as refused:
            missing.append(f"SCRIPT_UNREAD {posix(path)} {line} {text} {flat_text(refused.reason)}")
            unread.append(refused.stated)
            continue
        if resolved is not None:
            found.append(resolved)
        # A bare name from the repository root, such as a value a span gives, names no tool's path.
        elif text.startswith(SKILL_DIR_PREFIX) or "/" in text:
            missing.append(f"SCRIPT_MISSING {posix(path)} {line} {text}")
    return list(dict.fromkeys(found)), list(dict.fromkeys(missing)), unread


def errexit_starts(
    folder: Path, root: Path | None, markdown: list[tuple[Path, list[str]]], found: list[Path]
) -> list[tuple[Path, str]]:
    """Each script among `found`, the scripts the Markdown's commands run, that a command starts in a shell
    command_wrappers' SCRIPT_SHELLS names given errexit, as `bash -e <script>` or `sh -o errexit <script>`, which
    exits with the status of the first command that fails: by the script and `<started with errexit: <file> line
    <line>>`, the Markdown file under the skill folder and the command's line. The shell's words before the script
    must all be options or an option's value, and no option a -c, which runs a string in a shell of its own rather
    than the script."""
    starts: list[tuple[Path, str]] = []
    for path, line, command, at, _, script in command_script_names(folder, root, markdown):
        if passed_over(folder, script) or not script_is_present(script) or opened_path(script) not in found:
            continue
        words = command_words(command[:at])
        shells = shell_positions(words)
        options = words[shells[-1] + 1 :] if shells else []
        if not options or shell_option_words(options) != options:
            continue
        letters = [word for word in options if word[:1] in ("-", "+") and not word.startswith("--")]
        if any("c" in word for word in letters) or not errexit_options(options):
            continue
        named = path.relative_to(folder) if within(path, folder) else path
        starts.append((opened_path(script), f"<started with errexit: {posix(named)} line {line}>"))
    return list(dict.fromkeys(starts))


# The containment tests that are not decisions, each with why it does not call path_containment.
CONTAINMENT_ALLOWED = {
    "shown_path": "display only: a path outside the skill folder is shown resolved rather than refused",
}


def shown_path(folder: Path, path: Path) -> str:
    """A script's path under the skill folder as it was given, or its resolved path outside it."""
    try:
        return posix(folder / path.relative_to(opened_path(folder)))
    except ValueError:
        return posix(path)


def stated_lines(folder: Path, path: Path, lines: list[str], printed: set[str], prefixes: set[str]) -> list[str]:
    """Each status word a code span names on a prose line about output that no script the skill reaches prints,
    outside an example introduced by "such as", and outside the words a printed prefix such as CONFIG_ may complete."""
    output: list[str] = []
    languages, _ = parse_fences(lines)
    for index in range(body_start(lines), len(lines)):
        line = lines[index]
        if languages[index] is not None or not OUTPUT_WORDS.search(line):
            continue
        for span in code_spans(line):
            word = SPAN_STATUS.match(span.text.strip())
            if (
                word
                and len(word.group(1)) >= STATUS_WORD_LENGTH
                and not EXAMPLE_LEAD.search(line[: span.start])
                and word.group(1) not in printed
                and not word.group(1).startswith(tuple(prefixes))
            ):
                output.append(f"UNPRINTED {posix(path)} {index + 1} {word.group(1)}")
    return output


def stated_code(digits: str) -> int | str:
    """The exit code a line states, or its digits as stated when they are too many to read, which no script exits
    with."""
    code = whole_number.parse(digits)
    return digits if code is None else code


def stated_codes(path: Path, lines: list[str], codes: set[int], unread: bool = False) -> list[str]:
    """An EXIT_MISMATCH line for each exit code a prose line states that none of `codes` is, the codes the exits the
    inventory reads in the scripts the skill reaches give, or, when
    `unread` says some exit the skill reaches has a code the inventory does not read, an EXIT_UNREAD line, since the
    code may be that one."""
    languages, _ = parse_fences(lines)
    return [
        f"EXIT_UNREAD {posix(path)} {index + 1} {code}" if unread else f"EXIT_MISMATCH {posix(path)} {index + 1} {code}"
        for index in range(body_start(lines), len(lines))
        if languages[index] is None
        for match in EXIT_STATED.finditer(lines[index])
        if (code := stated_code(match.group(1) or match.group(2))) not in codes
    ]


def status_lines(folder: Path, readings: ScriptReadings | None = None) -> list[str]:
    """Compare the status lines and exit codes a skill's Markdown names with what its scripts print and exit with.

    The scripts read are the skill's own, every script its commands run and the scripts beside it, and
    ejryan89-skill-core's. The skill reaches each of them but an ejryan89-skill-core script none it reaches imports or
    runs, as `reached` reads them. Stated limit: a core script a Python script starts through a path no literal names is
    not reached, so its words and codes do not settle a stated line. UNPRINTED is a status word a code span names on a
    prose line about output that none of the scripts the skill reaches prints; EXIT_MISMATCH an exit code the prose
    states that no exit the inventory reads in them gives, when no exit of the scripts the skill reaches is unread;
    EXIT_UNREAD one that no such exit gives when some exit of a script the skill reaches is unread, so the code may be
    that one, and, once after the last EXIT_UNREAD line, an UNREAD_EXIT <script> <line> <expression> line for every such
    exit, sorted by script and line, by the script, its line, and the expression as written on one line, which are what
    to read by hand; UNEXPLAINED a line that a script the skill runs, its own or a repository tool, starts with a status
    word the Markdown never names; SCRIPT_MISSING a command naming a script that does not exist. A skill with no script
    of its own that runs none has nothing else to compare. A caller that compares several skills gives each the same
    `readings`, so a script they share is read once; the lines are the same without it.
    """
    markdown = skill_markdown(folder)
    root = repository_root(folder)
    bodies = [lines[body_start(lines) :] for _, lines in markdown]
    commands, missing, unread_scripts = command_scripts(folder, root, markdown)
    if unread_scripts:
        # What an unread script prints and exits with is unknown, so a comparison would name a stated line wrongly.
        return [*missing, withheld_line("status-lines", unread_scripts[0])]
    started = errexit_starts(folder, root, markdown, commands)
    packages: set[Path] = set()  # what each folder of the scripts holds that is not a file, as a package may be
    own = skill_scripts(folder, folder / "scripts", packages)
    if not own and not commands:
        return missing
    cores = [
        folder.parent / "ejryan89-skill-core" / "scripts",
        *([root / "skills" / "ejryan89-skill-core" / "scripts"] if root else []),
    ]
    reading = [*own, *commands]
    reading += [path for command in commands for path in scripts_beside(folder, command.parent, packages)]
    starts = list(dict.fromkeys(reading))  # what the skill reaches, as a wrapper may run a script beside a command
    reading += [path for core in cores for path in scripts_beside(folder, core, packages)]
    skills_roots = {opened_path(folder).parent, *((root / "skills", root / ".claude" / "skills") if root else ())}
    runs = [
        path
        for path in commands
        if within(path, opened_path(folder), strict=True)
        or not any(within(path, skills, strict=True) for skills in skills_roots)
    ]
    facts = ScriptFacts()
    first_lines: dict[str, tuple[Path, int]] = {}
    texts = {path: script_text(folder, path) for path in dict.fromkeys(reading)}
    trees = python_trees(texts)
    modules = python_constants(trees)
    reach = reached(starts, cores, trees, texts)
    unread: list[tuple[str, int, str]] = []
    readings = ScriptReadings() if readings is None else readings
    for path, text in texts.items():
        found = readings.facts(
            path, text, module_locator(path, cores, modules), module_reads(path, cores, trees, frozenset(packages))
        )
        if path in reach:  # only what the skill reaches prints or exits for it
            facts.words |= found.words
            facts.prefixes |= found.prefixes
            facts.codes |= found.codes
            unread += [(shown_path(folder, path), number, single_line(written)) for number, written in found.unread]
        if path in runs:
            for word, number in found.lines.items():
                first_lines.setdefault(word, (path, number))
    output = [
        line for path, lines in markdown for line in stated_lines(folder, path, lines, facts.words, facts.prefixes)
    ]
    unread += [(shown_path(folder, script), 1, why) for script, why in started]
    stated = [line for path, lines in markdown for line in stated_codes(path, lines, facts.codes, bool(unread))]
    output += stated
    if stated and unread:
        output += [f"UNREAD_EXIT {path} {number} {written}" for path, number, written in sorted(set(unread))]
    named = "\n".join("\n".join(body) for body in bodies)
    unnamed = [
        (shown_path(folder, path), number, word)
        for word, (path, number) in first_lines.items()
        if not re.search(rf"(?<![\w-]){word}(?![\w-])", named)
    ]
    return missing + output + [f"UNEXPLAINED {path} {number} {word}" for path, number, word in sorted(unnamed)]


# --- subagents ------------------------------------------------------------------------------------


@dataclass
class Hook:
    """One command a subagent's definition runs on an event: what it matches, the program it starts, and its limits."""

    event: str
    group: int
    program: str = "unknown"
    timeout: str = "default"
    on_failure: str = "default"


@dataclass
class AgentDefinition:
    """What an agent definition grants and costs: its tools, model, effort, CLAUDE.md, and hooks."""

    name: str
    path: Path
    tools: str
    model: str
    effort: str | None
    omits_claude_md: bool
    hooks: list[tuple[Hook, str]]


@dataclass(frozen=True)
class UnreadableAgent:
    """An agent definition the audit cannot read: why, as AGENT_UNREADABLE prints it, which is its text, and the
    frontmatter reader's refusal of each of FRONTMATTER_SETTINGS the block writes more than once, which setting_lines
    prints as PINNED_UNREADABLE."""

    path: Path
    reason: str
    repeated: tuple[str, ...] = ()

    @override
    def __str__(self) -> str:
        return self.reason


def unquoted(value: str) -> str:
    value = value.strip()
    return value[1:-1] if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'" else value


def agent_hooks(lines: list[str]) -> list[tuple[Hook, str]]:
    """Each command hook a definition's hooks value declares, with its matcher, read from the value's lines: an
    event's key, a matcher group's item, and the keys of each hook in the group. A group without a matcher matches
    every tool call; a command written as a block scalar starts the program its first line names."""
    hooks: list[Hook] = []
    matchers: dict[int, str] = {}
    event, group, base = "", 0, None
    block: int | None = None
    for raw in lines:
        text = raw.strip()
        indent = len(raw) - len(raw.lstrip(" "))
        if not text or text.startswith("#"):
            continue
        if block is not None:
            if indent > block:
                if hooks and hooks[-1].program == "unknown":
                    hooks[-1].program = unquoted(text.split()[0])
                continue
            block = None
        match = HOOK_KEY.match(text)
        if match is None:
            continue
        item, key, value = bool(match.group(1)), match.group(2), unquoted(match.group(3) or "")
        base = indent if base is None else base
        if indent == base and not item:
            event = key
        elif item and key in ("matcher", "hooks"):
            group += 1
            matchers[group] = value if key == "matcher" else "*"
        elif key == "matcher":
            matchers[group] = value
        else:
            if item:
                hooks.append(Hook(event, group))
            if hooks and hook_field(hooks[-1], key, value):
                block = indent
    return [(hook, matchers.get(hook.group, "*")) for hook in hooks]


def hook_field(hook: Hook, key: str, value: str) -> bool:
    """Record one key of a hook; True when its command is a block scalar, whose first line names the program."""
    if key == "command" and BLOCK_SCALAR.fullmatch(value):
        return True
    if key == "command" and value:
        hook.program = unquoted(value.split()[0])
    elif key == "timeout":
        hook.timeout = value
    elif key == "onFailure":
        hook.on_failure = value
    return False


def frontmatter_setting(document: frontmatter.Frontmatter, key: str) -> tuple[str | None, str | None]:
    """The value of a setting key the frontmatter writes, then None; or None, then the reader's refusal, when the block
    writes the key more than once; or None twice when the key is absent or the reader refuses its value otherwise."""
    try:
        return document.string(key), None
    except frontmatter.FrontmatterError as exc:
        return None, str(exc) if document.repeats(key) else None


def read_agent(path: Path, name: str | None = None) -> AgentDefinition | UnreadableAgent:
    """An agent definition, under the name a skill names it by, or why it cannot be read, read once: a definition
    whose frontmatter the reader takes but one of whose values it refuses also names each setting key it repeats."""
    confine(path)
    try:
        document = frontmatter.read(path)
    except (OSError, UnicodeError, frontmatter.FrontmatterError) as exc:
        return UnreadableAgent(path, str(exc))
    try:
        tools_value = document.value_unless_null("tools")
        model = document.string_unless_null("model")
        effort = document.string_unless_null("effort")
        omits = (document.string("omitClaudeMd") or "").strip().casefold() == "true"
        hook_lines = document.lines("hooks") or []
    except frontmatter.FrontmatterError as exc:
        settings = (frontmatter_setting(document, key)[1] for key in FRONTMATTER_SETTINGS)
        return UnreadableAgent(path, str(exc), tuple(refusal for refusal in settings if refusal is not None))
    try:
        listed = None if tools_value is None else frontmatter.written_grants(tools_value)
    except frontmatter.FrontmatterError as exc:
        return UnreadableAgent(path, f"tools {exc}")
    # An agent with no tools key, or a null one, inherits every tool; one whose list is empty starts with none, as
    # Claude Code's errors page says (https://code.claude.com/docs/en/errors, "Agent would be spawned with zero tools").
    tools = "all" if listed is None else ",".join(listed) or "none"
    model = (model or "none").strip()
    return AgentDefinition(name or path.stem, path, tools, model, effort, omits, agent_hooks(hook_lines))


def delegates(line: str) -> bool:
    """Whether a prose line names a subagent or the tool that starts one."""
    return bool(DELEGATION.search(line) or line_references(line, None, ["Agent", "Task"], []))


def subagent_mentions(text: str) -> list[re.Match[str]]:
    """Each place the text names a subagent, or the Agent or Task tool where line_references reads the tool named."""
    found = list(DELEGATION.finditer(text))
    for name in line_references(text, None, ["Agent", "Task"], []):
        found += re.finditer(rf"(?<![\w-]){name}(?![\w-])", text)
    return sorted(found, key=lambda match: match.start())


def starts_subagent(text: str) -> bool:
    """Whether prose names a subagent, or the tool that starts one, as the doer of a task, as the comment above
    SUBAGENT_MODIFIER reads it: a line that only says what a subagent is, owns, or does elsewhere, such as what an
    agent definition is or what a check reports for another skill, starts none."""
    if STATUS_DESCRIPTION.match(text):
        return False
    mentions = subagent_mentions(text)
    places = ProsePlaces(text)
    negations = nearest_negations(negated_ranges(text), [mention.start() for mention in mentions])
    for mention, negation in zip(mentions, negations, strict=True):
        at = mention.start()
        if (
            SUBAGENT_MODIFIER.match(text, mention.end())
            or SUBAGENT_STRANDED.match(text, mention.end())
            or SUBAGENT_SUBJECT_OF_BE.match(text, mention.end())
            or (negation is not None and places.governs(negation, at))
        ):
            continue
        before = places.words_before(at)
        if SUBAGENT_PASSIVE_AGENT.search(before):
            return True
        if (
            QUOTED_WORD.search(before)
            or (LISTED_NOUN_BEFORE.search(before) and LISTED_NOUN_AFTER.match(text, mention.end()))
            or SUBAGENT_PREDICATE.search(before)
            or places.in_relative_clause(at)
            or places.in_subordinate_clause(at)
        ):
            continue
        return True
    return False


# More words than the patterns that judge the words right before a mention, such as SUBAGENT_PREDICATE, read.
WORDS_BEFORE = 8


class ProsePlaces:
    """Where a prose line's sentences, clauses, and words start, found once, so each mention on the line is judged by
    the places nearest it rather than by its whole sentence again."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.sentences = [0, *(match.end() for match in SENTENCE_START.finditer(text))]
        self.clauses = [match.end() for match in CLAUSE_START.finditer(text)]
        self.words = [match.start() for match in re.finditer(r"\S+", text)]
        self.commas = [match.start() for match in COMMA.finditer(text)]
        self.list_items = {match.start() for match in LIST_ITEM_OPENING.finditer(text)}
        self.relatives = [match.span() for match in SUBAGENT_RELATIVE.finditer(text)]
        self.subordinators = [
            match.start()
            for match in SUBORDINATOR.finditer(text)
            if not AT_ONCE.match(text, max(0, match.start() - 3), match.end())
        ]
        self.closings = [match.start() for match in SUBORDINATE_END.finditer(text)]

    def governs(self, negation: int, at: int) -> bool:
        """Whether the negation that starts its reach at `negation`, which holds the mention at `at`, governs it: the
        mention lies in the stretch a comma bounds that holds the negator, as "never start a subagent", or in a list
        item the negator heads that opens with "or" or "nor", as "do not read it, or start a subagent". "Without it,
        start a subagent" negates only "it"."""
        comma = last_before(self.commas, at)
        return comma < negation or comma in self.list_items

    def words_before(self, at: int) -> str:
        """The sentence's last words before `at`, at least as many as a pattern that ends there reads, or, where no
        blank stands before `at`, the one character there, all such a pattern reads then."""
        if not self.text[at - 1 : at].isspace():
            return self.text[max(at - 1, 0) : at]
        first = self.words[max(bisect_left(self.words, at) - WORDS_BEFORE, 0)]
        return self.text[max(first, last_before(self.sentences, at + 1)) : at]

    def in_relative_clause(self, at: int) -> bool:
        """Whether a relative clause's own verb stands before `at` in its clause."""
        index = bisect_right(self.relatives, at, key=itemgetter(1))
        clause = max(last_before(self.sentences, at + 1), last_before(self.clauses, at + 1))
        return index > 0 and self.relatives[index - 1][0] >= clause

    def in_subordinate_clause(self, at: int) -> bool:
        """Whether the text after a subordinator ("if", "while", "when", ...) in the sentence runs on to `at`, so that
        what stands there sits in the subordinate clause, which sets a condition or a time rather than gives a task."""
        opened = last_before(self.subordinators, at)
        return opened >= last_before(self.sentences, at + 1) and opened > last_before(self.closings, at)


def last_before(places: list[int], at: int) -> int:
    """The last of the places, given in ascending order, before `at`, or -1."""
    index = bisect_left(places, at)
    return places[index - 1] if index else -1


def skill_markdown(folder: Path) -> list[tuple[Path, list[str]]]:
    """A skill folder's SKILL.md and every doc file inventory lists, each with its lines, read through a reader bound
    to the folder; one that is not UTF-8 text fails, as the module docstring says tools and scan fail on one."""
    reader = SnapshotReader(folder)
    return [(path, text_lines(require_text(path, reader))) for path in scanned_files(folder)]


def prose_lines(lines: list[str]) -> list[int]:
    """The indexes of a Markdown file's body lines outside every code block, fenced or indented."""
    languages, _ = parse_fences(lines)
    return [index for index in range(body_start(lines), len(lines)) if languages[index] is None]


def agents_folder(folder: Path) -> Path:
    """Where the agent definitions sit beside a skill's root: agents/ in a source tree, ~/.claude/agents for a
    deployed skill, and a project's .claude/agents for one of its skills."""
    return folder.parent.parent / AGENTS_FOLDER


def defined_agents(folder: Path) -> dict[str, Path]:
    """Each agent definition beside the skill's root, by the name a skill names it by: in a plugin, the plugin's name,
    a colon, and the agent's, as Claude Code namespaces a plugin's agents."""
    root = agents_folder(folder)
    plugin = plugin_of(folder)
    prefix = f"{plugin[0]}:" if plugin is not None else ""
    confine(root)
    if not is_directory(root):
        confine_listing(root)
        return {}
    return {f"{prefix}{path.stem}": path for path in listed_entries(root, "*.md")}


def line_agents(line: str, defined: set[str]) -> list[str]:
    """The subagent types a prose line names: a type a delegation line names, as typed_agents reads it, and any code
    span that is the name of a defined agent."""
    found = typed_agents(line) if delegates(line) else []
    return found + [span.text.strip() for span in code_spans(line) if span.text.strip() in defined]


def typed_agents(line: str) -> list[str]:
    """The types a line names, in the order it names them: a code span whose whole text is an agent's name, after
    "type" or before "type", "subagent", or "agent", and the name after subagent_type."""
    typed = [
        (span.start, span.text)
        for span in code_spans(line)
        if AGENT_NAME_WHOLE.fullmatch(span.text)
        and (TYPE_BEFORE.search(line[: span.start]) or TYPE_AFTER.match(line, span.end))
    ]
    typed += [(match.start(1), match.group(1)) for match in SUBAGENT_TYPE.finditer(line)]
    return [name for _, name in sorted(typed)]


def named_agents(folder: Path, markdown: list[tuple[Path, list[str]]]) -> dict[str, tuple[Path, int]]:
    """Each subagent type the skill's Markdown names, with the file and line that first names it."""
    defined = set(defined_agents(folder))
    found: dict[str, tuple[Path, int]] = {}
    for path, lines in markdown:
        for index in prose_lines(lines):
            for name in line_agents(lines[index], defined):
                found.setdefault(name, (path, index + 1))
    return found


def field_text(value: str) -> str:
    """A value a definition or hooks file gives, as one field of a printed line: flattened, with no whitespace left
    inside it, so no value can end its line or read as two fields."""
    return flat_text(value).replace(" ", "")


def hook_text(hook: Hook, matcher: str) -> str:
    """A hook's event, matcher, program, and limits, as AGENT_HOOK and PLUGIN_HOOK print them."""
    event, program = field_text(hook.event), field_text(hook.program)
    limits = f"timeout={field_text(hook.timeout)} on_failure={field_text(hook.on_failure)}"
    return f"{event} {field_text(matcher)} {program} {limits}"


def definition_lines(definition: AgentDefinition) -> list[str]:
    name = field_text(definition.name)
    return [
        f"AGENT {name} {posix(definition.path)}",
        f"AGENT_TOOLS {name} {field_text(definition.tools)}",
        f"AGENT_MODEL {name} {field_text(definition.model)}",
        f"AGENT_CLAUDE_MD {name} {'omitted' if definition.omits_claude_md else 'loaded'}",
        *(f"AGENT_HOOK {name} {hook_text(hook, matcher)}" for hook, matcher in definition.hooks),
    ]


def json_hook(event: str, group: int, handler: dict[str, object]) -> Hook:
    """One command handler of a hooks file, read as agent_hooks reads a definition's, and a command the plugin build
    wrote to start Python in every shell as the Python it starts."""
    hook = Hook(event, group)
    command = handler.get("command")
    if isinstance(command, str) and skill_menu.plugin_hook_arguments(command) is not None:
        hook.program = skill_menu.PLUGIN_PYTHON
    elif isinstance(command, str) and command.split():
        hook.program = unquoted(command.split()[0])
    hook.timeout = str(handler["timeout"]) if "timeout" in handler else hook.timeout
    hook.on_failure = str(handler["onFailure"]) if "onFailure" in handler else hook.on_failure
    return hook


def hooks_file_hooks(path: Path, document: dict[str, object]) -> list[tuple[Hook, str]]:
    """Each command hook a plugin's hooks document holds, with its matcher, as Claude Code reads the file: `hooks` an
    object of events, each a list of matcher groups, each an object whose optional matcher is text and whose `hooks`
    is a list of handler objects, each naming its type as text and, for a command, its command as text. A member of
    any other kind raises InputError naming it, since the hooks Claude Code would run cannot be known without it."""

    def refused(member: str) -> InputError:
        return InputError(f"{posix(path)} is not a hooks file Claude Code reads: {member}")

    events = document.get("hooks")
    if events is None:
        return []
    if not isinstance(events, dict):
        raise refused("'hooks' must be an object mapping event names to matcher groups")
    found: list[tuple[Hook, str]] = []
    group = 0
    for event, groups in events.items():
        if not isinstance(groups, list):
            raise refused(f"hook event '{event}' must be a list of matcher groups")
        for entry in groups:
            group += 1
            if not isinstance(entry, dict):
                raise refused(f"each matcher group of hook event '{event}' must be an object")
            matcher, handlers = entry.get("matcher"), entry.get("hooks")
            if matcher is not None and not isinstance(matcher, str):
                raise refused(f"a matcher of hook event '{event}' must be text")
            if not isinstance(handlers, list):
                raise refused(f"each matcher group of hook event '{event}' needs a 'hooks' list")
            for handler in handlers:
                kind = handler.get("type") if isinstance(handler, dict) else None
                if not isinstance(handler, dict) or not isinstance(kind, str):
                    raise refused(f"each handler of hook event '{event}' must be an object naming its type as text")
                if kind != "command":
                    continue
                if not isinstance(handler.get("command"), str):
                    raise refused(f"a command hook of hook event '{event}' needs its command as text")
                found.append((json_hook(event, group, handler), matcher or "*"))
    return found


def plugin_hooks(folder: Path) -> list[tuple[Hook, str]]:
    """Each command hook the hooks file of the skill's plugin holds, with its matcher; none outside a plugin. A hooks
    file that cannot be read, is not JSON, is not a JSON object, or holds a member of another kind than Claude Code
    reads raises InputError."""
    plugin = plugin_of(folder)
    path = plugin[1] / skill_menu.PLUGIN_HOOKS if plugin is not None else None
    if path is None:
        return []
    confine(path)
    try:
        if not is_present(path):
            return []
    except OSError as exc:
        raise InputError(f"cannot read {posix(path)}: {exc.strerror or exc}") from exc
    try:
        document = json_reader.loads(required_text(path, outside_bytes))
    # ValueError covers a decode error, UnicodeError, an over-long integer, and nesting json_reader refuses
    except ValueError as exc:
        raise InputError(f"{posix(path)} is not JSON: {exc}") from exc
    if not isinstance(document, dict):
        raise InputError(f"{posix(path)} is not a JSON object")
    return hooks_file_hooks(path, document)


def started_agents(folder: Path, markdown: list[tuple[Path, list[str]]]) -> list[tuple[str, Path, int, object]]:
    """Each subagent type the skill names other than a built-in one it defines no agent of, with where it is first
    named and its definition: an AgentDefinition, the reason it cannot be read, or None when no definition exists. A
    definition of a built-in type's name overrides that type, as Claude Code's sub-agents page says, so the skill
    starts the definition."""
    definitions = defined_agents(folder)
    found: list[tuple[str, Path, int, object]] = []
    for name, (path, line) in named_agents(folder, markdown).items():
        if name in BUILTIN_AGENTS and name not in definitions:
            continue
        definition = definitions.get(name)
        found.append((name, path, line, read_agent(definition, name) if definition is not None else None))
    return found


def agent_lines(folder: Path) -> list[str]:
    """What each subagent type a skill names grants and costs, a type with no definition or, in a source tree, one no
    declared dependency installs, each hook its plugin runs in every session, and a general-purpose subagent started
    where a guarded type is at hand."""
    markdown = skill_markdown(folder)
    declared = declared_agents(folder)
    output: list[str] = []
    guarded: list[str] = []
    for name, path, line, definition in started_agents(folder, markdown):
        if definition is None:
            output.append(f"AGENT_UNDEFINED {posix(path)} {line} {name}")
            continue
        if declared is not None and name not in declared:
            output.append(f"AGENT_UNDECLARED {posix(path)} {line} {name}")
        if isinstance(definition, AgentDefinition):
            output += definition_lines(definition)
            guarded += [name] if definition.hooks else []
        else:
            output.append(f"AGENT_UNREADABLE {posix(defined_agents(folder)[name])} {definition}")
    for name in declared or {}:
        path = agents_folder(folder) / f"{name}.md"
        definition = read_agent(path) if name not in guarded and is_outside_file(path) else None
        guarded += [name] if isinstance(definition, AgentDefinition) and definition.hooks else []
    defined = set(defined_agents(folder))
    hooks = plugin_hooks(folder)
    output += [f"PLUGIN_HOOK {hook_text(hook, matcher)}" for hook, matcher in hooks]
    # The plugin build moves each agent's own hooks into the plugin's hooks file, so they guard every agent it carries.
    guarded += [name for name in defined if name not in guarded] if hooks else []
    for path, lines in markdown:
        for index in prose_lines(lines):
            text = lines[index]
            typed = [name for name in line_agents(text, defined) if name not in BUILTIN_AGENTS or name in defined]
            if guarded and GENERAL_PURPOSE.search(text) and starts_subagent(text) and not typed:
                output.append(f"UNGUARDED_SUBAGENT {posix(path)} {index + 1} {guarded[0]}")
    return output


# --- subagent models and efforts ------------------------------------------------------------------


def sentences(line: str) -> list[str]:
    """A prose line's sentences and clauses: split after a full stop, question or exclamation mark, or semicolon
    before the next one's capital, code span, emphasis, or parenthesis."""
    return re.split(r"(?<=[.!?;])\s+(?=[A-Z`*(])", line)


def stated_settings(markdown: list[tuple[Path, list[str]]]) -> list[tuple[str, Path, int, str, bool]]:
    """Each model and effort the skill's Markdown starts a subagent on, in a sentence that gives a subagent a task as
    starts_subagent reads one: the value of a printed line it relays, or a
    literal it names, as (kind, file, line, value, literal)."""
    found: list[tuple[str, Path, int, str, bool]] = []
    for path, lines in markdown:
        for index in prose_lines(lines):
            line = lines[index]
            # A line's code spans pair by whole backtick runs across the line, never within a sentence, since a sentence
            # may end inside a span; each belongs to the sentence it starts in.
            spans = code_spans(line)
            end = 0
            for sentence in sentences(line):
                start = line.index(sentence, end)
                end = start + len(sentence)
                if not starts_subagent(sentence):
                    continue
                statuses = (SPAN_STATUS.match(span.text) for span in spans if start <= span.start < end)
                for word in (match.group(1) for match in statuses if match is not None):
                    found += [
                        (kind, path, index + 1, f"printed {word}", False)
                        for kind in SETTING_WORDS
                        if kind.upper() in word
                    ]
                found += [
                    ("model", path, index + 1, value.casefold(), True) for value in LITERAL_MODEL.findall(sentence)
                ]
                found += [
                    ("effort", path, index + 1, value.casefold(), True) for value in LITERAL_EFFORT.findall(sentence)
                ]
    return list(dict.fromkeys(found))


def setting_kind(key: str, value: object) -> str | None:
    """Whether a key and its value set a subagent's model or effort: a model alias or ID, or an effort level."""
    kind = SETTING_KEYS.get(key)
    if not isinstance(value, str) or kind is None:
        return None
    if kind == "model":
        return kind if MODEL_VALUE.fullmatch(value.strip()) else None
    return kind if value.strip().casefold() in EFFORT_LEVELS else None


class SettingsRead(NamedTuple):
    """What one file sets for a subagent: each pin, as (kind, file, line, value), and each refusal of a setting the
    audit cannot read because a key repeats, as (file, reason), which PINNED_UNREADABLE prints beside the pins."""

    pins: list[tuple[str, Path, int, str]]
    refusals: list[tuple[Path, str]]


def json_settings(path: Path, text: str) -> SettingsRead:
    """Each model or effort a JSON data file sets, such as a manifest's per-role model or a configured effort, at the
    line the file writes it: a setting written for several roles is one setting for each, at each one's line. A file
    one of whose objects repeats a key, a setting key or not, sets nothing readable, and json_reader's refusal naming
    the key is its refusal; a file the reader refuses for anything else, or that is not JSON, such as a template, sets
    nothing and is not remarked on."""
    try:
        data = json_reader.loads(text)
    except json_reader.JsonRefused as exc:
        return SettingsRead([], [(path, str(exc))] if exc.repeated_key is not None else [])
    # ValueError covers a decode error, UnicodeError, and every other refusal json_reader makes. The reader stops at
    # its first refusal, so a key repeated after one of these is not reported.
    except ValueError:
        return SettingsRead([], [])
    found: list[tuple[str, Path, int, str]] = []
    # Every place each key and value pair is written, in the file's order, and where each line starts, counted at LF
    # alone, read once.
    places: dict[tuple[str, str], list[int]] = {}
    for pair in JSON_STRING_PAIR.finditer(text):
        places.setdefault((pair.group(1), pair.group(2)), []).append(pair.start())
    # Each member that sets a pair takes the next of its places, and one left without a place, as one written with an
    # escape, is numbered 1. json_reader refuses a key one object writes twice, so each place is one member's, and
    # since the members that set a pair differ only in their line, the order the walk meets them in changes nothing.
    unnumbered = {pair: iter(where) for pair, where in places.items()}
    starts = line_starts(text, LINE_FEED)
    stack: list[object] = [data]
    while stack:
        node = stack.pop()
        items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else []
        for key, value in items:
            kind = setting_kind(key, value) if isinstance(key, str) else None
            if kind is not None and isinstance(key, str) and isinstance(value, str):
                where = next(unnumbered.get((key, value), iter(())), None)
                found.append((kind, path, line_index(starts, where) + 1 if where is not None else 1, value))
            elif isinstance(value, dict | list):
                stack.append(value)
    return SettingsRead(sorted(found, key=lambda item: item[2]), [])


def python_settings(path: Path, text: str) -> SettingsRead:
    """Each model or effort a script sets as a literal: a dict entry or a keyword argument named for one. A dict
    literal that writes a key SETTING_KEYS names more than once keeps every entry's pin, though Python keeps the last,
    and adds a refusal naming the dict's line and the key; a script that does not parse sets nothing."""
    try:
        tree = python_reader.parse(text)
    except python_reader.CONTENT_ERRORS:
        return SettingsRead([], [])
    # A stated limit, since no script in this source writes either: an override outside one literal is no repeat, so
    # {**a, "model": ...}, dict(a, model=...), and a | b leave every literal value a pin, and a value set by
    # d["model"] = ... or setdefault is not read.
    pairs: list[tuple[str, ast.expr, int]] = []
    repeats: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            entries = [
                (key.value, value, key.lineno)
                for key, value in zip(node.keys, node.values, strict=True)
                if isinstance(key, ast.Constant) and isinstance(key.value, str)
            ]
            pairs += entries
            counts = Counter(key for key, _, _ in entries if key in SETTING_KEYS)
            repeats += [(node.lineno, key) for key, count in counts.items() if count > 1]
        elif isinstance(node, ast.keyword) and node.arg is not None:
            pairs.append((node.arg, node.value, node.value.lineno))
    pins = sorted(
        (
            (kind, path, line, value.value)
            for key, value, line in pairs
            if isinstance(value, ast.Constant)
            and isinstance(value.value, str)
            and (kind := setting_kind(key, value.value)) is not None
        ),
        key=lambda item: item[2],
    )
    return SettingsRead(
        pins, [(path, f"the dict at line {line} repeats the key {key!r}") for line, key in sorted(repeats)]
    )


def dependency_folders(folder: Path, markdown: list[tuple[Path, list[str]]]) -> list[Path]:
    """The folders of the skills this one depends on: the skill_deps its metadata reaches in a source tree, and each
    sibling its Markdown reaches through ${CLAUDE_SKILL_DIR}/../."""
    root = source_root(folder)
    found = skill_closure(root, folder.name)[1:] if root is not None else []
    found += [name for _, lines in markdown for line in lines for name in SIBLING_SKILL.findall(line)]
    folders = []
    for name in dict.fromkeys(found):
        sibling = folder.parent / name
        if name == folder.name:
            continue
        confine(sibling)
        if is_directory(sibling, other_is_absent=True):
            folders.append(sibling)
        else:
            # Under a review's confinement, a folder every file of which the snapshot leaves unread is withheld.
            confine_listing(sibling)
    return folders


def sets_settings(name: str) -> bool:
    """Whether a file of the name may set a subagent's model or effort, as `data_settings` reads one: Markdown, JSON
    data, or Python that is not a regression suite."""
    return Path(name).suffix.casefold() in (".md", ".json", ".py") and not is_suite_name(name)


def data_settings(folders: list[Path]) -> SettingsRead:
    """The models and efforts the skill's and its dependencies' files set for a subagent: a reference's frontmatter, as
    a reviewer profile's, a JSON data file, or a script's literal, with each refusal of a repeated key. A doc file that
    is not UTF-8 text fails, as the skill loads it; a helper or data file that is not sets nothing, since it is measured
    rather than loaded. A file of any other kind (`sets_settings`) is never opened, so one that cannot be read fails
    nothing here."""
    found = SettingsRead([], [])
    for folder in folders:
        reader = SnapshotReader(folder)
        for path in folder_files(folder, sets_settings):
            relative = path.relative_to(folder)
            kind = category(relative, folder)
            if kind == "main" or not sets_settings(path.name):
                continue
            text = require_text(path, reader) if kind == "doc" else measured(reader, path, kind)[1]
            if text is None:
                continue
            if kind == "doc":
                read = markdown_settings(path, text)
            elif path.suffix.casefold() == ".json":
                read = json_settings(path, text)
            else:
                read = python_settings(path, text)
            found.pins.extend(read.pins)
            found.refusals.extend(read.refusals)
    return found


def markdown_settings(path: Path, text: str) -> SettingsRead:
    """The model and effort a Markdown file's frontmatter sets, such as a reviewer profile's, each at the line the
    frontmatter reader reads its key from: the frontmatter line its KEY pattern reads that key on, blanks before the
    colon included, never a body line. Each key is read on its own: one the block writes twice is no pin but the
    reader's refusal, and one whose value the reader refuses otherwise sets nothing, and neither keeps the other key's
    pin from being read; a block the reader refuses whole sets nothing."""
    try:
        found = frontmatter.split(frontmatter.document_lines(text))
        block = found[0] if found else []
        document = frontmatter.Frontmatter(block)
    except frontmatter.FrontmatterError:
        # A quoted key, "model": opus, or an explicit ? model key lands here too, forms no file in this source writes.
        return SettingsRead([], [])
    # Each key read as a pin is on one line of the block, since a key written twice is a refusal instead; the opening
    # `---` is line 1, before the block. text_lines keeps no line break, so a line is matched as it is.
    numbers = {
        match.group(1): index + 2
        for index, line in enumerate(block)
        if (match := frontmatter.KEY.match(line)) is not None
    }
    read = SettingsRead([], [])
    for key in FRONTMATTER_SETTINGS:
        value, refusal = frontmatter_setting(document, key)
        if refusal is not None:
            read.refusals.append((path, refusal))
        elif value is not None and (kind := setting_kind(key, value)) is not None:
            read.pins.append((kind, path, numbers[key], value))
    return read


def setting_lines(folder: Path) -> list[str]:
    """Where each model and effort a subagent of the skill starts on comes from, each literal one it pins, and, beside
    those pins and never in place of one, each file whose setting the audit cannot read because a key repeats."""
    markdown = skill_markdown(folder)
    stated = stated_settings(markdown)
    output = [
        f"SUBAGENT_MODEL {posix(path)} {line} {value}"
        if kind == "model"
        else f"SUBAGENT_EFFORT {posix(path)} {line} {value}"
        for kind, path, line, value, _ in stated
    ]
    pinned = [(kind, path, line, value) for kind, path, line, value, literal in stated if literal]
    unread: list[tuple[Path, str]] = []
    for _, _, _, definition in started_agents(folder, markdown):
        # A readable definition repeats neither setting key, since read_agent reads both, so it has pins alone.
        if isinstance(definition, AgentDefinition):
            pinned += markdown_settings(definition.path, required_text(definition.path, outside_bytes)).pins
        elif isinstance(definition, UnreadableAgent):
            unread += [(definition.path, refusal) for refusal in definition.repeated]
    data = data_settings([folder, *dependency_folders(folder, markdown)])
    pinned += data.pins
    unread += data.refusals
    output += [
        f"PINNED_SUBAGENT {posix(path)} {line} {kind} {value}"
        for kind, path, line, value in dict.fromkeys(pinned)
        if value.strip().casefold() != "inherit"
    ]
    output += [f"PINNED_UNREADABLE {posix(path)} {reason}" for path, reason in dict.fromkeys(unread)]
    return output


# --- runtime support ------------------------------------------------------------------------------


def powershell_script_commands(script: str) -> list[list[str]]:
    """The words of each external command one PowerShell script runs, as ejryan89-skill-core's powershell_commands
    reads them with pwsh's parser, which repository validation's reader runs too. A script pwsh cannot read fails.
    Under a review's confinement no process starts, so the script is withheld unparsed."""
    if CONFINEMENT.get() is not None:
        raise Withheld(POWERSHELL_UNPARSED)
    try:
        return powershell_commands.read([script])[0]
    except powershell_commands.PowerShellUnread as exc:
        raise InputError(f"cannot read a PowerShell script's commands: {exc}") from exc


def script_git_subcommands(script: Path, text: str | None = None) -> set[str]:
    """The subcommand of each git command a Bash or PowerShell script runs, by ejryan89-skill-core's git_subcommands,
    the reader repository validation shares, or of each git call a Python script makes, by the shared derivation; any
    other script runs none this reads. A Python script that does not parse fails, as script_facts fails it, and so does
    a Bash script the Bash grammar refuses, the script its eval, a shell's -c, or a trap's action runs included, a
    PowerShell script whose Bash shell runs such a script, and a PowerShell script, or a script a Bash script starts
    PowerShell on, that pwsh cannot read; each failure names the script. `text` is the script's, which the caller
    read or `require_text` reads."""
    if text is None:
        text = require_text(script)
    suffix = script.suffix.casefold()
    if suffix in (".sh", ".bash"):
        try:
            return git_subcommands.bash_git_subcommands(text, powershell_script_commands)
        except BashSyntaxError as exc:
            raise InputError(f"cannot read {posix(script)}: not Bash the grammar reads ({exc})") from exc
        except Withheld as refused:
            raise Withheld(f"starts {refused.reason}", snapshot_name(script)) from refused
    if suffix == ".ps1":
        try:
            commands = powershell_script_commands(text)
        except Withheld as refused:
            raise Withheld(f"is {refused.reason}", snapshot_name(script)) from refused
        try:
            return git_subcommands.powershell_git_subcommands(commands, powershell_script_commands)
        except BashSyntaxError as exc:
            raise InputError(
                f"cannot read {posix(script)}: a Bash script it runs is not Bash the grammar reads ({exc})"
            ) from exc
    if suffix != ".py":
        return set()
    try:
        return runtime_support.python_git_subcommands(text)
    except python_reader.CONTENT_ERRORS as exc:
        raise InputError(f"cannot read {posix(script)}: {python_refusal(exc)}") from exc


def run_scripts(folder: Path, granted: list[str]) -> list[tuple[Path, str, str]]:
    """The scripts whose commands show what the skill needs, each with the skill holding it and its path from the skill
    folder: the skill's own, and each script of a sibling skill a grant runs, outside the examined folder by design, as
    TREE_READ_ALLOWED states."""
    own = opened_path(folder)
    found = [
        (script, folder.name, posix(script.relative_to(own))) for script in skill_scripts(folder, folder / "scripts")
    ]
    for skill, name in runtime_support.granted_sibling_scripts(granted):
        script = folder.parent / skill / "scripts" / name
        if script_is_present(script):
            found.append((script, skill, f"../{skill}/scripts/{name}"))
    return found


def outside_write_modules(folder: Path, script: Path, skill: str, shown: str) -> list[str]:
    """The modules a Python script the skill runs, held by the skill named `skill`, runs with that state a write outside
    the workspace, by ejryan89-skill-core's runtime_support, the derivation repository validation shares: each found
    in the script's own folder, ejryan89-skill-core's scripts, or those of a skill its own depends on, as Python finds
    it."""
    if script.suffix.casefold() != ".py":
        return []
    skills = folder.parent
    holders = [skills / name / "scripts" for name in (SKILL_CORE, *skill_closure(skills.parent, skill)[1:])]

    def module(name: str) -> str | None:
        paths = [place / f"{name}.py" for place in (script.parent, *holders)]
        found = next((path for path in paths if script_is_present(path)), None)
        return None if found is None else script_text(folder, found)

    try:
        return runtime_support.outside_writers(script_text(folder, script), script.stem, module)
    except python_reader.CONTENT_ERRORS as exc:
        raise InputError(f"cannot read a module {shown} runs with: {exc}") from exc


def needs_evidence(folder: Path, granted: list[str], user_only: bool, tools: list[str]) -> list[tuple[str, str]]:
    """Each runtime capability the skill needs, by the shared derivation, with what shows it: a grant, user-only
    start, a hooked agent it starts, a network tool it declares, a git subcommand that reaches a remote or writes the
    repository, or a module that states a write outside the workspace."""
    evidence = [
        (need, f"grant {grant}") for grant in granted for need in runtime_support.frontmatter_needs([grant], False)
    ]
    evidence += [(need, "user-only") for need in runtime_support.frontmatter_needs([], user_only)]
    for name, _, _, definition in started_agents(folder, skill_markdown(folder)):
        if isinstance(definition, AgentDefinition) and definition.hooks:
            hooked = runtime_support.frontmatter_needs(granted, False, starts_hooked_agent=True)
            evidence += [(need, f"agent {name}") for need in hooked - runtime_support.frontmatter_needs(granted, False)]
    for tool in tools:
        evidence += [
            (need, f"tool {tool}") for need in runtime_support.frontmatter_needs([], False, tools=frozenset({tool}))
        ]
    for script, skill, shown in run_scripts(folder, granted):
        for subcommand in sorted(script_git_subcommands(script, script_text(folder, script))):
            needs = runtime_support.frontmatter_needs([], False, git_subcommands=frozenset({subcommand}))
            evidence += [(need, f"git {subcommand} {shown}") for need in runtime_support.CAPABILITIES if need in needs]
        for name in outside_write_modules(folder, script, skill, shown):
            needs = runtime_support.frontmatter_needs([], False, writes_outside=True)
            evidence += [(need, f"module {name}.py") for need in needs]
    return list(dict.fromkeys(evidence))


def own_needs(folder: Path) -> set[str]:
    """The runtime capabilities a skill's own frontmatter, metadata, and scripts show it needs, as needs_evidence reads
    them for the skill audited."""
    path = folder / "SKILL.md"
    try:
        # The entry the folder gives for SKILL.md, read under the name it is listed by.
        path = next(iter(main_files(folder)), path)
    except OSError as exc:
        raise InputError(f"cannot read {posix(path)}: {exc}") from exc
    # Read through the folder's reader, a path it refuses or a file it does not read named as required_text names one.
    text = required_text(path, SnapshotReader(folder).contents)
    try:
        found = frontmatter.split(frontmatter.document_lines(text))
        if found is None:
            raise frontmatter.FrontmatterError("no frontmatter")
        document = frontmatter.Frontmatter(found[0])
        allowed = allowed_entries(document.value_unless_null("allowed-tools"))
        granted = [entry_text(name, pattern) for name, pattern in allowed]
        listed = listing(document)
    except frontmatter.FrontmatterError as exc:
        raise InputError(f"cannot read {posix(path)}: {exc}") from exc
    metadata = read_metadata(folder.parent.parent, folder.name)
    if metadata is None and unreadable_metadata(folder.parent.parent, folder.name):
        raise InputError(
            f"cannot read {posix(metadata_path(folder.parent.parent, folder.name))}: not metadata it reads"
        )
    tools = names(metadata, "tools") + names(metadata, "optional_tools")
    return {need for need, _ in needs_evidence(folder, granted, "INVOCATION model" not in listed, tools)}


def skill_folders(skills: Path) -> list[Path]:
    """The folders a skills folder holds, the skill audited and its siblings, which it may invoke: a place outside the
    examined folder, listed by design, as TREE_READ_ALLOWED states; each folder's own files are read through a reader
    bound to it."""
    confine(skills)
    entries = sorted(skills.iterdir(), key=path_order)
    confine_listing(skills, [entry.name for entry in entries])
    return [child for child in entries if is_directory(child, other_is_absent=True)]


def invoked_evidence(folder: Path) -> list[tuple[str, str]]:
    """Each runtime capability a skill the audited one invokes carries over to it, with that skill, by
    ejryan89-skill-core's runtime_support derivation, which repository validation shares."""
    skills = folder.parent
    # Each sibling by the entry its folder gives for SKILL.md, as the runtime that opens it finds it, read under the
    # name it is listed by, through a reader bound to the sibling's folder.
    main = {child.name: entry for child in skill_folders(skills) for entry in main_files(child)}

    def invokes(name: str) -> set[str]:
        if name not in main:
            return set()
        text = require_text(main[name], SnapshotReader(skills / name))
        return runtime_support.invoked_skills(text, set(main))

    carried = runtime_support.carried_needs(folder.name, lambda name: own_needs(skills / name), invokes)
    return [
        (need, f"skill {name}")
        for name, needs in carried.items()
        for need in runtime_support.CAPABILITIES
        if need in needs
    ]


def runtime_lines(folder: Path, granted: list[str], user_only: bool) -> list[str]:
    """In a source tree, each runtime's declared support, what the skill needs and why, and each runtime declared
    full that lacks a capability the skill needs."""
    root = source_root(folder)
    metadata = read_metadata(root, folder.name) if root is not None else None
    if metadata is None:
        unreadable = root is not None and unreadable_metadata(root, folder.name)
        return ["RUNTIME_UNREADABLE its metadata cannot be read"] if unreadable else []
    if "runtime_support" not in metadata:
        return ["RUNTIME_UNDECLARED"]
    try:
        declared = runtime_support.parse(metadata["runtime_support"])
    except runtime_support.RuntimeSupportError as exc:
        return [f"RUNTIME_UNREADABLE {exc}"]
    evidence = needs_evidence(folder, granted, user_only, names(metadata, "tools") + names(metadata, "optional_tools"))
    evidence += invoked_evidence(folder)
    needs = {need for need, _ in evidence}
    output = [
        f"RUNTIME {runtime} {support.level} needs={','.join(support.needs) or 'none'}"
        + (f" {support.reason}" if support.reason else "")
        for runtime, support in declared.items()
    ]
    output += [f"RUNTIME_NEEDS {need} {shown}" for need, shown in evidence]
    output += [
        f"RUNTIME_OVERCLAIMED {runtime} {','.join(lacking)}"
        for runtime, support in declared.items()
        if support.level == runtime_support.FULL and (lacking := runtime_support.lacking(runtime, needs))
    ]
    return output


# --- provenance -----------------------------------------------------------------------------------


def provenance(names: list[str], path: Path | None = None) -> list[str]:
    """What each named check rests on, from the skill's provenance file, and NOT_A_CHECK for a name that is a
    measurement, a location, or no line at all."""
    file = path if path is not None else Path(__file__).resolve().parents[1] / check_provenance.PROVENANCE_FILE
    confine(file)
    try:
        sources = check_provenance.load(file, CHECKS)
    except check_provenance.ProvenanceError as exc:
        raise InputError(str(exc)) from exc
    return [
        line
        for name in dict.fromkeys(names)
        for line in (check_provenance.lines(sources, name) if name in CHECKS else [f"NOT_A_CHECK {name}"])
    ]


# --- report and findings --------------------------------------------------------------------------------------------

# The report's name in the folder `report` makes; the findings file beside it is named after it.
REPORT_NAME = "report.md"
FINDINGS_SUFFIX = ".findings.json"


def report() -> list[str]:
    """A new owner-only folder under the temporary directory, as private_folder judges it, and the report's path in
    it, which the agent writes the rendered report to. A folder the temporary directory cannot hold, as on a full
    disk, raises InputError naming that, never a read."""
    try:
        folder = Path(tempfile.mkdtemp(prefix="audit-skill-", dir=private_folder.temporary_directory()))
    except OSError as exc:
        raise InputError(f"cannot make the report's folder: {exc.strerror or exc}") from exc
    return [f"REPORT {posix(folder / REPORT_NAME)}"]


def findings(report_path: Path, directory: Path, git: GitClient | None = None) -> list[str]:
    """Write the findings of the report at `report_path`, an audit of the skill folder `directory`, beside it as a
    reviewer result, and name the commit measured and the file; or name why no file is written, when the folder's
    files are not those of a commit. Every finding is read and its line found first, whatever the checkout holds. A
    report inside a skills directory is refused before anything is removed, so the findings file an earlier run left
    beside it stays."""
    holding = skills_directory_holding(report_path)
    if holding is not None:
        raise InputError(
            f"{posix(report_path)} lies inside the skills directory {posix(holding)}; write the report "
            "where REPORT names"
        )
    target = report_path.with_name(report_path.name.removesuffix(".md") + FINDINGS_SUFFIX)
    # A findings file an earlier run left holds no finding of this report, so it goes before anything else is read,
    # and a run that writes none, or fails, leaves none for a later reader to take as this report's.
    try:
        target.unlink(missing_ok=True)
    except OSError as error:
        reason = error.strerror or error
        raise InputError(f"cannot remove the earlier findings file {posix(target)}: {reason}") from error
    try:
        found = audit_findings.read_report(require_text(report_path))
    except audit_findings.ReportError as error:
        raise InputError(f"{posix(report_path)}: {error}") from error
    reader = SnapshotReader(directory)
    shown = [anchored_line(reader, directory, finding) for finding in found]
    git = git or GitClient()
    if git_toplevel(directory, git) is None:
        return [f"NO_FINDINGS_FILE {posix(directory)} lies in no git checkout, so its lines are no commit's"]
    try:
        # `@` is git's own name for HEAD, which keeps a word the audit would read as a printed line out of the script.
        commit = git.commit_of("@", directory=directory)
        prefix = git.output(["rev-parse", "--show-prefix"], directory=directory).rstrip("\n")
        changed = [change.path for change in git_worktrees.changes(git, directory, "--", ".")]
        tracked = set(git.names(["ls-files", "--", "."], directory=directory))
    except GitError as error:
        raise InputError(f"git could not read the checkout at {posix(directory)}: {error}") from error
    if commit is None:
        return [f"NO_FINDINGS_FILE the checkout at {posix(directory)} has no commit"]
    lines = [f"COMMIT {commit}"]
    if changed:
        return [*lines, f"NO_FINDINGS_FILE the skill folder differs from commit {commit}: {changed[0]}"]
    untracked = next((finding.file for finding in found if finding.file not in tracked), None)
    if untracked is not None:
        return [*lines, f"NO_FINDINGS_FILE {untracked} is not in commit {commit}"]
    result = audit_findings.reviewer_result(found, shown, prefix, commit, directory.name)
    try:
        audit_findings.validate(result, commit)
    except audit_findings.ReportError as error:
        raise InputError(str(error)) from error
    try:
        json_writer.write(target, result, indent=2)
    except OSError as exc:  # a write of the file or its temporary copy that failed, as on a full disk
        raise InputError(f"cannot write the findings file: {exc.strerror or exc}") from exc
    return [*lines, f"FINDINGS {posix(target)} {len(found)}"]


def anchored_line(reader: TreeReader, directory: Path, finding: audit_findings.ReportFinding) -> str:
    """The text of the line a finding anchors on, on one line, or InputError when its file is not a UTF-8 file of the
    skill folder or holds fewer lines."""
    anchor = f"report line {finding.report_line} anchors on {finding.file}:{finding.line}"
    try:
        lines = text_lines(require_text(directory / finding.file, reader))
    except InputError as error:
        raise InputError(f"{anchor}, but {error}") from error
    if finding.line > len(lines):
        raise InputError(f"{anchor}, past the file's {len(lines)} lines")
    return flat_text(lines[finding.line - 1]).strip()


# Why finding the home folder here is no write there.
HOME_READS_ALLOWED = {"user_home": "where locate looks for an installed skill, which the audit reads and never changes"}


def user_home() -> Path:
    """The user's home folder, or InputError naming its variable where it is not an absolute path, so no skill is
    looked for under the working directory."""
    try:
        return absolute_home()
    except RelativeEnvironmentPath as error:
        raise InputError(f"{error}; pass --home") from None


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    find = commands.add_parser("locate", help="find a skill's main file")
    find.add_argument("name", nargs="?", default="", help="[<plugin>:]<skill>, then optionally a plugin folder")
    find.add_argument("--repo", type=Path, help="project root; default: the Git root of the current directory")
    find.add_argument("--home", type=Path, help="the home folder to search; default: the user's own")
    commands.add_parser("inventory", help="size every file of a skill").add_argument("directory", type=Path)
    commands.add_parser("tools", help="compare referenced tools with allowed-tools").add_argument("file", type=Path)
    commands.add_parser("scan", help="list cost cues").add_argument("paths", type=Path, nargs="+")
    commands.add_parser("provenance", help="name the guidance a check derives from").add_argument("checks", nargs="+")
    commands.add_parser("report", help="make a folder for the report and name the report's path")
    write_findings = commands.add_parser("findings", help="write the report's findings beside it as a reviewer result")
    write_findings.add_argument("report", type=Path)
    write_findings.add_argument("directory", type=Path)
    args = parser.parse_args(arguments)
    try:
        if args.command == "locate":
            repo = given_path(args.repo) if args.repo is not None else git_toplevel(Path.cwd())
            # The argument as the user gave it: a name, then a plugin folder after the first space.
            name, _, folder = args.name.strip().partition(" ")
            home = given_path(args.home) if args.home is not None else user_home()
            output = locate(name, home, repo, given_path(Path(folder.strip())) if folder.strip() else None)
        elif args.command == "inventory":
            output = inventory(given_path(args.directory))
        elif args.command == "tools":
            output = tools(given_path(args.file))
        elif args.command == "provenance":
            output = provenance(args.checks)
        elif args.command == "report":
            output = report()
        elif args.command == "findings":
            output = findings(given_path(args.report), given_path(args.directory))
        else:
            output = scan([given_path(path) for path in args.paths])
    except (InputError, frontmatter.FrontmatterError) as exc:
        print(single_line(f"FAILED {exc}"))
        return 1
    except TreeRefused as exc:
        print(single_line(f"FAILED {refused_text(exc)}"))
        return 1
    except FileRefused as exc:
        print(single_line(f"FAILED cannot read {posix(exc.path)}: {exc.reason}"))
        return 1
    except json_writer.CONTENT_ERRORS as exc:
        print(single_line(f"FAILED cannot write the findings file: {exc}"))
        return 1
    except OSError as exc:
        where = f" {Path(exc.filename).as_posix()}" if exc.filename else ""
        print(single_line(f"FAILED cannot read{where}: {exc.strerror or exc}"))
        return 1
    # A line names paths, names, and values the audited files give; none of them may end the line it sits on.
    print("\n".join(single_line(line) for line in output))
    return 1 if any(line.startswith(("STOP ", "UNREADABLE ", "NOT_A_CHECK ")) for line in output) else 0


if __name__ == "__main__":
    run_main(main)
