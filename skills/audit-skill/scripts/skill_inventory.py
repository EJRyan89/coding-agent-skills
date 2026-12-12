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
under the home, preferring any other copy to a plugin's. A plugin copy is SCOPE plugin, followed by
PLUGIN <name> <root>, the name from the plugin's manifest. inventory reports what the copy's plugin carries beside it,
CARRIED_BY <plugin> and PLUGIN_CARRIES skill|agent <name>, an agent by the namespaced name Claude Code gives it; in a
source tree that has a marketplace file, it reports CARRIED_BY for each plugin skill_menu plans to carry the skill, or,
when none does, LEFT_OUT <item> <reason> for each menu item that needs the skill and why no plugin carries it, or
PLUGINS_UNREADABLE <reason>. scan reads a plugin's agents by their namespaced names and prints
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
FAILED cannot read <path>: <reason>, and a helper or data file so large is sized from its status and counts 0. A folder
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

Token estimate: ceil(prose_chars / 4 + code_chars / 3), in characters of the UTF-8 text. Every
character of a helper script or data file is code. In Markdown, lines inside fenced code blocks,
including the fence lines, are code and the rest is prose. A helper script or data file that is not UTF-8 text
counts 0, since it is measured rather than loaded. A Markdown file the skill loads, its own or one it reads from
outside its folder, that is not UTF-8 text, or one outside its folder that cannot be examined, prints
UNREADABLE <path> <reason> instead of a cost, the path relative to the skill folder, and inventory exits 1 after it.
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
evaluator runs them, TRIGGER_SCENARIO_UNREADABLE <path> <reason> each scenario.json there the
audit cannot use, the reason naming why, and NO_TRIGGER_SCENARIO <path> names that folder when it holds neither.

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
when unquoted, before any *. NO_SCRIPT_ALLOWED <entry> is any other pattern with a * whose text before it names no
script: after the program, and capital-letter switches that take no value such as -B, no path ending in a script's
suffix, nor, for git or gh, a subcommand right after the program; so python *, bash -c *, or git * pre-approves any
code or subcommand the * supplies. A command is a fence command, each line of a shell or PowerShell fence that is
no comment, a console session's commands alone, as the Bash paragraph below reads them, and in a POSIX shell's, fish's,
or console fence a line a backslash continues joined with the next, as Bash joins them, on its first line; or a code
span outside a fence that runs a script: a program and a script's path as that rule reads them.
UNGRANTED <tool> <line> <command> is a command that no pattern of a shell with patterns matches, so running it through
that tool prompts. A pattern matches the command's text, quotes included, with * for any text, and one whose only *
ends it after a space also matches the bare command before it. A line that joins commands with &&, ||, ;, or | outside
quotes is judged one command at a time, as Claude Code checks it, and UNGRANTED names the command no pattern matches.
EXPANDS <line> <command> is a command line that expands a shell variable or command substitution other than
${CLAUDE_SKILL_DIR} or $ARGUMENTS, which prompts in both shells whatever is granted, so it is reported whether or not
the skill has allowed-tools. IDLE_ALLOWED <entry> is a scoped Bash or PowerShell pattern that matches no fence command
and no code span outside a fence, so it pre-approves a command the skill never asks for. HIDDEN_ALLOWED is a hidden
skill with any grant: no turn starts it, so its grants approve nothing, and it takes the place of its IDLE_ALLOWED
lines.
A script that starts code the target repository configures declares a module-level RUNS_REPOSITORY_CODE string
saying so, and its command must keep prompting. A command that runs one, through ${CLAUDE_SKILL_DIR}, is
REPOSITORY_CODE <tool> <line> <command> when no grant of that tool covers it, as intended, and
GRANTED_REPOSITORY_CODE <tool> <line> <command> when one does; it is never UNGRANTED.

Provenance: provenance prints, for each check it is given, a line per source references/provenance.json names for
it: PAGE <check> <url> <passage> for a published page and the passage the check rests on, or DECISION <check> <sentence>
for a decision of this source. A check is a line the audit judges, CHECK_LINES, or a cue; any other name prints
NOT_A_CHECK <name>, and the command then exits 1. A provenance file without an entry for every check, or with one for
no check, is a failure.

Runtime prompts: RUNTIME_PROMPT <file> <line> <writer> is a subagent told to read a prompt file that the named script
(or unknown) writes at runtime, which the skill's own files never show. A skill source tree keeps a rendered sample of
each such prompt as docs/runtime-prompts/<skill>/<name>.txt, naming the throwaway folder it was rendered in as <temp>
and the source tree as <source>. For each sample of the skill, scan prints RUNTIME_PROMPT_SAMPLE <sample> <tokens>,
one RUNTIME_PROMPT_READ <sample> <path> <tokens> per file of the source tree the prompt names other than a script,
which the subagent reads on every run, and REPLY_BOUNDED <sample> yes|no, whether the prompt bounds the reply, then a
CUE line for each candidate in the sample's order and wording: after-reply at the first text after a reply line that
comes after the output contract starts (an "Output contract" line, or "Write one ... object", file, or line),
untrusted-after-contract at each line after the contract starts that marks data untrusted, and emphasis at each line
holding an emphatic word in capitals, such as MUST or NOT, but not a status value such as MUST_FIX. A skill with no
sample prints RUNTIME_PROMPT_UNSAMPLED <file> <line> <reason> for each runtime prompt instead.

Bash: scan reads a fence BASH_FENCES labels whole through ejryan89-skill-core's Bash grammar, as Bash reads it, each
line as CommonMark gives it to the fence's content, and places the shell-file-command cue on the line each command
that runs a file command starts on, so a here-document's body, a comment, and a quoted string run nothing, and a
command after a continuation is placed on its own line; an untagged fence is read so when the grammar reads it, and
holds no Bash otherwise. A fence of any other shell, console, fish, cmd, or PowerShell, places the cue on each line
whose first word, after its prompt, names a file command, in any case in a cmd or PowerShell fence and as written in a
console or fish fence, as it reads a Bash fence. A console fence that holds a prompt line is a session, which both the
cue and the grant checks read on its prompted lines and the lines that continue them, after a backslash or with a `> `
prompt, without the prompt, the rest being output. A prompt takes a form Pygments' console lexer reads, `$`, `%`, or
U+276F, or one of those or `#` after a user and host, as `user@host:~$`, a bracketed one, as `[root@host dir]#`, or
`sh-5.2`, any of them after a virtual environment, as `(venv) `, and then a space; a bare `# ` starts a comment, and
markdown_sections' session_commands names where the two readings differ. A console fence
with no prompt line is read whole, and another shell's fence on every line, after any `$ ` or `> ` prompt. A fence of
any other language holds none. A Bash script given to scan is read whole the
same way. BASH_UNREADABLE <file> <line> <reason> is such a labelled fence, opened at that line, or a script, at its
first, that the grammar refuses, as Bash would, or a fence a here-document is still open at the end of, none of whose
commands are read.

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
A call reaches a print or an exit call by its name, or through a name bound to it, a getattr given a constant name, or a
functools.partial. It exits 0, a code an exit call takes or a function returns where an exit call or run_main reaches
it, 1 and 130 with run_main, and 2 with argparse; a code is a literal, negative or not, a name a constant binds, with a
sign before it or not, which ejryan89-skill-core's exit_constants reads as validation does, an int literal bound at the
module's top or in a module-level block, annotated or not, or one an import names in a script the scan reads, from the
script's own folder or ejryan89-skill-core's, or what a function of the script's own returns, as `sys.exit(main())`
exits. A call of a function or a class an import names exits with every code its body may exit with, where a script
the scan reads holds it, and a call of one from a module the scan cannot place is an unread exit. A code no such
reading settles, such as a name no constant reading reaches, a local or a parameter, another call,
arithmetic, a subscript, or an unpacked argument, is an unread exit, never one the script does not take, and so is an
exit call whose function a value chooses as chosen_callee reads it, an `or`, an if-expression, `:=`, or a subscript of a
literal, or a getattr of an exit call's module given a name no literal spells, or a subscript of a name bound to a
literal that holds an exit call, and so is a call followed through more links than nesting_depth's DEPTH_LIMIT. A Bash
script, read through the Bash grammar, holds the status words of its commands' words, its functions' names, and its
here-documents' bodies, but none of a comment's; prints a line starting with the word an echo or printf command's first
word after its options starts with; and exits with each code an exit command names, one in a trap's action included, and
one given anything but digits, as `exit "$rc"`, is an unread exit. A PowerShell script is read line by line, outside its
comments, without pwsh: its exit keyword in any case where a statement starts, outside strings, and
`[Environment]::Exit` and `$host.SetShouldExit` anywhere outside strings; an exit given anything but digits, as `exit
$rc`, `Exit 3.5`, or `[Environment]::Exit($rc)`, an exit inside an expanding string's `$(...)`, and an
`Invoke-Expression`, `iex`, or `[scriptblock]::Create` argument are unread exits. UNPRINTED <file> <line> <word> is a
word that leads a code span on a prose line about output (one that says print, line, output, report, ends with, or exit)
that no script prints, unless "such as" brings it in as an example. EXIT_MISMATCH <file> <line> <code> is an exit code
the prose states that no script uses, and EXIT_UNREAD <file> <line> <code> one when some script has an unread exit,
which may give it. UNEXPLAINED <script> <line> <word> is a line a script the Markdown runs starts with a word the
Markdown never names, for a script in the skill's folder or outside every skills folder, such as a repository tool; a
sibling skill's script is that skill's to explain. A skill with no script of its own that runs none prints none of
these. SCRIPT_MISSING <file> <line> <script> is a command that runs, through ${CLAUDE_SKILL_DIR} or from the repository
root, a script that does not exist, so nothing it would print is compared.

Runtime needs: in a skill source tree, tools derives what the skill needs through ejryan89-skill-core's
runtime_support, as repository validation does, and prints RUNTIME_NEEDS <capability> <evidence> for each: grant
<tool>, user-only, agent <name>, tool <name>, git <subcommand> <script>, or skill <name> for a skill it invokes that
needs it, without that skill's user-only start. It reads a Bash script through ejryan89-skill-core's Bash grammar, and
fails on one the grammar refuses, as on a Python script that does not parse, since the git commands of a script Bash
would refuse cannot be read.

Report and findings: report makes a folder under the temporary directory, owner only, through ejryan89-skill-core's
private_folder, and prints REPORT <path>, report.md in it, where the agent writes the rendered report. findings reads
that report as audit_findings reads one, refusing a report that lies inside a skills directory, and fails naming the
first line it cannot read as a finding, a bucket section the report lacks or repeats, or a finding whose file is not
a UTF-8 file of the skill folder or holds fewer lines than its anchor. Then, when the skill folder lies in a git
checkout, it prints COMMIT <commit>, the checkout's HEAD; when every file of the folder is that commit's, as git status
says, untracked files included and ignored ones not, and git tracks each file a finding names, it writes
report.findings.json beside the report, a reviewer result ejryan89-code-review-core's validate_adapter_result accepts,
and prints FINDINGS <path> <count>. A report with no finding writes a result with none. Otherwise it writes nothing and
prints NO_FINDINGS_FILE <reason>, since the lines it measured are no commit's: the folder lies in no checkout, the
checkout has no commit, a file of the folder differs from the commit, or a finding's file is not in it. Each finding
carries the path of its file in the repository, its line, its severity, its bucket as its category, a body of its
description and recommendation, and the line it anchors on as its evidence; audit_findings names the placeholder
repository and pull request number the result carries.
"""

from __future__ import annotations

import argparse
import ast
import errno
import fnmatch
import os
import re
import sys
import tempfile
from collections import Counter, deque
from collections.abc import Callable, Hashable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from itertools import dropwhile, pairwise
from pathlib import Path, PureWindowsPath
from typing import Any, NamedTuple, override

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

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
from console import run_main
from dotnet_solution import FileRefused, lexical_absolute
from executable_locator import RelativeEnvironmentPath, absolute_home, program_name
from file_presence import NotADirectory, NotAFile, is_directory, is_present, is_there, listed
from flat_text import flat_text, prints_as_is, single_line
from git_client import GitClient, GitError
from link_destinations import link_destinations
from markdown_sections import (
    BASH_PROMPT,
    FENCE_LANGUAGES,
    LINE_PROMPT,
    LIST_MARKER,
    POWERSHELL_FENCES,
    SHELL_FENCES,
    Fence,
    code_spans,
    continues,
    document_headings,
    find_fences,
    prompted_commands,
    prose_code_spans,
    session_commands,
)
from module_assignments import assigned_names, sole_assignment
from path_containment import resolved_path, within
from path_keys import path_key
from powershell_startup import POWERSHELL_PROGRAMS, StartupCommand, startup_command
from prose_paths import PATH_CHARACTER, RELATIVE_PATH
from python_names import (
    LITERAL_DISPLAYS,
    chosen_callables,
    chosen_callee,
    import_aliases,
    module_imports,
    qualified_name,
    type_parameter_names,
)
from skill_roots import skills_directory_holding
from suite_names import is_suite_name
from text_lines import LINE_BREAK, LINE_FEED, line_index, line_starts, text_lines
from tree_reader import TreeReader, TreeRefused

# Where Claude Code keeps the plugins it installs, under the home: each under its marketplace and version, so a plugin
# root lies PLUGIN_DEPTH folders down, as deep as locate searches any plugin folder.
PLUGIN_CACHE = Path(".claude") / "plugins" / "cache"
PLUGIN_DEPTH = 3
PLUGIN_SCOPE = "plugin"
SKILLS_FOLDER = "skills"
HELPER_SUFFIXES = frozenset({".sh", ".bash", ".ps1", ".py", ".js", ".mjs", ".cjs", ".ts"})
CATEGORIES = ("main", "helper", "doc", "data")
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
GOVERNED_DIRECTLY = re.compile(r"(?i)\s*(?:to\s+)?")
GOVERNED_LIST_ITEM = re.compile(r"(?i)(?:,\s*(?:(?:or|and|nor)\s+)?|\s(?:or|and|nor)\s+)$")
# What comes before the prompt a skill hands a subagent, on a line that names a subagent: "prompt ...:" and its blanks.
# The prompt is the code span, as markdown_sections' code_spans pairs whole backtick runs, or the double-quoted string,
# that starts right after it. Its verbs are the subagent's actions, not the skill's, so they neither use nor imply a
# tool.
SUBAGENT_PROMPT_LEAD = re.compile(r"(?i)\bprompts?\b[^`\"\n]*?:\s*")
QUOTED_PROMPT = re.compile(r"\"[^\"\n]+\"")
# Wording that marks a skill as internal; such a skill should not sit in the model's skill list.
INTERNAL_WORDING = re.compile(r"(?i)\binternal\b|not intended for direct invocation|do not invoke")
# The end of a description's first sentence: a full stop, question, or exclamation mark before the next sentence's
# capital or the end, so an abbreviation such as "e.g." inside a sentence does not end it.
SENTENCE_END = re.compile(r"[.!?](?=\s+[A-Z]|\s*$)")
MCP_TOOL = re.compile(r"\bmcp__[A-Za-z0-9_-]+")
ALLOWED_NAME = re.compile(r"[A-Za-z_][\w-]*")
SHELL_TOOLS = ("Bash", "PowerShell")
# Grant patterns that match every command, so they scope nothing.
UNSCOPED_PATTERNS = frozenset({"", "*", ":*"})
# How a command names a sibling skill's file. Claude Code normalizes no path in a shell grant, so a pattern that
# leaves the sibling's file open matches every script of that skill and every `..` path out of it.
SIBLING_PATH = "${CLAUDE_SKILL_DIR}/../"
# A trailing && or | joins a fence's command to the next line, which Claude Code checks as its own command.
COMMAND_JOIN = re.compile(r"\s*(?:&&|\|\||\||\\)\s*$")
# Shell expansion other than the values Claude Code fills in before the command runs. A command holding one is
# never pre-approved, so it prompts in both shells whatever allowed-tools grants.
SHELL_EXPANSION = re.compile(r"(?<!\\)\$(?!\{CLAUDE_SKILL_DIR\}|ARGUMENTS\b)(?:[A-Za-z_{(])")
# The module-level string a script declares when it starts code the target repository configures, and the script a
# fence command runs through the skill's directory.
REPOSITORY_CODE_DECLARATION = "RUNS_REPOSITORY_CODE"
SKILL_DIR_SCRIPT = re.compile(r"\$\{CLAUDE_SKILL_DIR\}/([^\"'\s]+\.py)")
# A command's words: a quoted string, or a run of other text up to a space or a quote.
COMMAND_WORD = re.compile(r"\"[^\"]*\"?|'[^']*'?|[^\s\"']+")
# A script's path, as a command or a grant names the file it runs.
SCRIPT_FILE = re.compile(
    rf"[^\s;&|<>()*`]+\.(?:{'|'.join(sorted(suffix[1:] for suffix in HELPER_SUFFIXES))})", re.IGNORECASE
)
# The switches an interpreter may take before the script it runs: capital-letter flags that take no value, such as
# Python's -B and -I. A lowercase switch such as -c, -e, or -m, a word such as -Command, or one that takes a value,
# such as -X, runs code, a module, or an option's value rather than the script.
SCRIPT_SWITCH = re.compile(r"-[BEIOPRS]+")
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
# The FIRST_WORD_FENCES labels whose shell finds a command in any case: cmd's and PowerShell's. Bash, which runs a
# console fence's commands, and fish match a function, an alias, or a builtin as written, and find a program in any
# case only where the file system ignores case; scan reads their first word as written, as it reads a Bash fence.
ANY_CASE_FENCES = FENCE_LANGUAGES["cmd"] | FENCE_LANGUAGES["powershell"]
# Where a command line read by its first word stops naming the command's own words: a redirection, a pipe, or the
# next command, in a POSIX shell's, fish's, cmd's, and PowerShell's own syntax.
COMMAND_END = re.compile(r"[>|;&]")
# The labels of a fence whose shell joins a line a backslash continues to the next: the POSIX shells', console's, and
# fish's. PowerShell continues a line with a backtick and cmd with a caret, which the grant checks do not join.
BACKSLASH_FENCES = FENCE_LANGUAGES["shell"] | FENCE_LANGUAGES["fish"]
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
    r"(?<![\w.{}$/\\-])[\"']?(?:[\w.:~/\\-]*[/\\])?"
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
LAUNCHER_VERSION = re.compile(r"-(?:\d[\w.-]*|V:\S+)")
# Node's options that run code from the command line, and those that take the next word as a value.
NODE_INLINE_OPTIONS = frozenset({"--eval", "--print"})
NODE_VALUE_OPTIONS = frozenset({"-r", "--require", "--import", "--input-type"})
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
            rf"(?i)<<-?\s*['\"]?[A-Z_]+['\"]?|"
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
STATUS_SPAN = r"`[A-Z][A-Z0-9_]+[^`\n]*`"
FLAG_SPAN = r"`--[\w-]+[^`\n]*`"
INSTRUCTION = rf"(?:^[ \t]*(?:{LIST_MARKER})?[ \t]*|[.:;]\s+|,\s+(?=print\b)|\b(?:then|and)\s+)"
# The cue patterns that find a code span by single backticks, VALUE_SPAN, STATUS_SPAN, and FLAG_SPAN among the cue
# table's fragments: each match is a candidate scan prints as a CUE for the agent to judge in its context, never a
# finding or a fact scan acts on, so they read no Markdown structure for a reader. Every span whose text the audit acts
# on, a subagent's prompt, type, or relayed setting, or a stated line, is read by markdown_sections' code_spans; a
# literal model or effort is read as its word, whether a span quotes it or not.
LANGUAGE_READER_ALLOWED = {
    "line_references": (
        "reads the spans of one line, as commands, a line parse_fences reads outside every fence; a line an "
        "indented code block holds is read as prose, a stated limit"
    ),
    "without_subagent_prompts": (
        "blanks a subagent's prompt by its span's columns on one line parse_fences reads outside every fence; "
        "a line an indented code block holds is read as prose, a stated limit"
    ),
    "negated_ranges": (
        "masks one line's spans by their columns, so a dot in one ends no clause, on a line parse_fences "
        "reads outside every fence; a line an indented code block holds is read as prose, a stated limit"
    ),
    "generated_code": (
        "reads each span of one line the scan reads outside every fence as code; a line an indented code "
        "block holds is read as prose, a stated limit"
    ),
    "scan": (
        "reads a shell command in a span of each line parse_fences reads outside every fence; a line an "
        "indented code block holds is read as prose, a stated limit"
    ),
    "stated_lines": (
        "reads a status word in a span by its column, on each line parse_fences reads outside every fence; a "
        "line an indented code block holds is read as prose, a stated limit"
    ),
    "line_agents": (
        "reads the agent names in the spans of one line prose_lines reads outside every fence; a line an "
        "indented code block holds is read as prose, a stated limit"
    ),
    "typed_agents": (
        "reads a span by its column beside a type word, on one line prose_lines reads outside every fence; a "
        "line an indented code block holds is read as prose, a stated limit"
    ),
    "stated_settings": (
        "pairs each span with the sentence it starts in by its column, on each line prose_lines reads outside "
        "every fence; a line an indented code block holds is read as prose, a stated limit"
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
            rf"(?-i:^[ \t]*{LIST_MARKER}[ \t]+\*\*`[a-z][^`]*\s[^`]*`)|\breport (?:it|them|that|this) as {STATUS_SPAN}"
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
            rf"{INSTRUCTION}(?:print|stop with|finish with|end with|reply with)\s+`[^`]*<[^`>]+>[^`]*`"
        ),
    ),
)
# A printed value split into its parts by hand: a span holding a space, a colon, and then two spans that are its parts,
# as "the label `v2 F002`: review version `2` and finding `F002`".
DECOMPOSED_VALUE = re.compile(r"`([^`\n]*\s[^`\n]*)`:\s([^.]*)")
VALUE_PART = re.compile(r"`([^`\s<-][^`\s]*)`")
# Inside code (fences and script files) only these cues apply; the rest describe prose.
CODE_CUES = frozenset({"wide-glob", "generated-code"})
# Cues scan names by a test of its own rather than by a pattern of CUES or PROSE_CUES.
SHELL_FILE_CUE = "shell-file-command"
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
WORD_PREFIX = re.compile(rf"({STATUS_WORD}_)$")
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
# What the statements view of a PowerShell script masks an expanding string's text with, and a verbatim one's.
POWERSHELL_EXPANDING = "~"
POWERSHELL_VERBATIM = "_"
# A PowerShell here-string's opening, `@"` or `@'` and the blanks before its line's end, by its quote.
POWERSHELL_HERE_STRING = re.compile(r"@([\"\u201c\u201d\u201e'\u2018\u2019\u201a\u201b])[ \t]*(?=\r\n|\r|\n)")
# The Bash builtins that print their words, and the option words each may take first, as `-n` or `-e`.
BASH_PRINTS = frozenset({"echo", "printf"})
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
# The last names a reference to an exit call or a print may end with, so a walk over a script's references asks
# CallTargets about these, and the names an assignment binds, alone.
REFERENCE_NAMES = frozenset(
    {name.rpartition(".")[2] for name in exit_calls.EXIT_CALLS} | {name.rpartition(".")[2] for name in PRINT_REFERENCES}
)
# The calls that take a function or an exception class to compare it, never to run it.
MATCHING_CALLS = frozenset({"isinstance", "issubclass", "raises", "assertRaises", "assertRaisesRegex", "suppress"})
# ejryan89-skill-core's console.run_main, by the dotted name a script's imports resolve it to, which exits with what
# the function a call gives it returns.
RUN_MAIN = f"{run_main.__module__}.{run_main.__name__}"
# The last names an exit call may be called by, so a chosen object's attribute by any other name is no exit call.
EXIT_CALL_NAMES = frozenset(name.rpartition(".")[2] for name in exit_calls.EXIT_CALLS)
# The exit calls a name alone stands for as a builtin: exit, quit, and SystemExit, which a module or a class body
# reads as the builtin until its own binding of the name runs.
BUILTIN_EXITS = frozenset(name for name in exit_calls.EXIT_CALLS if "." not in name)
# Each exit call a module holds, by the module and the attribute, as exit_calls' EXIT_CALLS names them: a getattr of
# such a module given a name no literal spells may be one.
MODULE_EXIT_CALLS = tuple(
    sorted(
        (module, attribute)
        for module, _, attribute in (name.rpartition(".") for name in exit_calls.EXIT_CALLS)
        if module
    )
)
# What every entry point gets from ejryan89-skill-core's run_main, a FAILED line and exits 1 and 130, and from argparse,
# 2.
RUN_MAIN_CODES = frozenset({1, 130})
USAGE_CODE = 2
# Lines that bound what a subagent sends back; without one, every reply lands in the orchestrator's context.
REPLY_BOUND = re.compile(r"(?i)\breply (?:with|only)\b|\brespond only\b|\breturn only\b|\bfinal (?:message|reply)\b")
DELEGATION = re.compile(r"(?i)\bsubagents?\b")
# A subagent told to read a prompt file: the real prompt is written at runtime and the audit cannot see it.
RUNTIME_PROMPT = re.compile(r"(?i)\bread <[^>]*\bprompt\b[^>]*>")
SCRIPT_PATH = re.compile(r"[\w./{}$-]*scripts/[\w.-]+\.(?:py|sh|bash|ps1|js|mjs)")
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
# claude-code-guide, and web-fetch. A type a delegation line names: "of type `x`", "`x` type", "`x` subagent", or
# subagent_type x.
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
HOOK_KEY = re.compile(r"^(-\s+)?([A-Za-z][\w-]*)\s*:(?:\s+(.*))?$")
BLOCK_SCALAR = re.compile(r"[|>][+-]?")
# A subagent's model or effort. A sentence that starts a subagent names a literal one as "on haiku" or "at low
# effort", or relays a printed line's value as a code span whose status word holds MODEL or EFFORT. A data file sets
# one under a key SETTING_KEYS names, to a model alias or ID or an effort level.
START_VERB = re.compile(r"(?i)\b(?:start|starts|starting|spawn|spawns|launch|launches|run|runs)\b")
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
        "runs from the repository root or another skill, or ejryan89-skill-core's; a file of the folder is read "
        "through its reader",
        (
            "measure_sample",
            "named_bytes",
            "outside_lines",
            "outside_text",
            "plugin_hooks",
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
            "in_skill",
            "linked_files",
            "markdown_links",
            "module_path",
            "needs_evidence",
            "nested_flags",
            "outside_lines",
            "outside_scripts",
            "passed_over",
            "python_trees",
            "repository_root",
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
        ("available_lines", "linked_files", "locate", "outside_lines"),
    ),
    "is_main_name": (
        "asks a folder whether a name it lists is its SKILL.md: agent_skills.is_skill_file reads the folder's own "
        "listing and the entry's own metadata, following no link",
        ("category", "main_files", "tools"),
    ),
    "script_is_present": (
        "whether a script a command names is there, as the runtime running the command finds it, its links followed; "
        "one leading out of the skill folder is a script outside it, which the status lines read by design",
        ("command_scripts", "runs_repository_code"),
    ),
    "listed_entries": (
        "lists a folder outside the examined one: the source tree's runtime prompt samples, its trigger scenarios, or "
        "the agent definitions beside the skill's root",
        ("defined_agents", "listed_in_folders", "sample_lines"),
    ),
    "listed_in_folders": (
        "lists the source tree's trigger scenario folders for the skill, outside the examined folder",
        ("trigger_scenario_lines",),
    ),
    "plugin_roots": (
        "locate's search of the plugin folder the user names, or of Claude Code's plugin cache in the home",
        ("plugin_skill_roots",),
    ),
    "manifest_name": (
        "a plugin's manifest, at the plugin root beside a skill folder or one locate searches",
        ("plugin_of", "plugin_skill_roots"),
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
            "sample_lines",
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
        ("tools",),
    ),
    "sample_lines": ("whether the source tree holds a folder of the skill's runtime prompt samples", ("scan",)),
    "repository_root": (
        "the nearest folder above the skill folder with a .git entry, from which its commands run repository tools",
        ("status_lines",),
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


class InputError(ValueError):
    pass


def posix(path: Path) -> str:
    return path.as_posix()


def require_kind(path: Path, what: str, shown: str, *, folder: bool) -> None:
    """Refuse `path` unless a file, or with `folder` a folder, is there: as `<what> not found: <shown>` only when
    nothing is, and as `<what> <shown> is not a file` or `is not a folder` when something else is, never as missing.
    A stat that fails raises its OSError, which main reports as a path it cannot read, as it does for every read."""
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
    states; a file of the folder is read through its reader."""
    return path.read_bytes()


def file_text(reader: TreeReader, path: Path) -> str | None:
    """The UTF-8 text of a file of the folder `reader` is bound to, or None for binary or undecodable content."""
    return utf8_text(reader.contents(path))


def measured(reader: TreeReader, path: Path, kind: str) -> tuple[int, str | None]:
    """The size and UTF-8 text of a file of the folder `reader` is bound to, of the inventory's category `kind`: a
    helper or data file larger than the reader's bound is sized from its status, through the reader, and counts as no
    text, since it is measured rather than loaded; a main or doc file is read whole, within the bound, or not at all."""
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
    return required_text(path, (reader or TreeReader(path.parent)).contents)


def refused_text(error: TreeRefused) -> str:
    """A path the reader does not touch, as `<path> cannot be examined: <reason>`, the path in forward slashes."""
    return f"{posix(error.path)} cannot be examined: {error.reason}"


@dataclass
class Block:
    line: int
    language: str
    body: list[str] = field(default_factory=list)


def parse_fences(lines: list[str]) -> tuple[list[str | None], list[Block]]:
    """Return each line's fence language (None outside fences) and every fenced block, as ejryan89-skill-core's fence
    reader finds them, each body line without the blockquote markers that hold it."""
    languages: list[str | None] = [None] * len(lines)
    blocks: list[Block] = []
    for fence in find_fences(lines):
        language = fence.language.casefold()
        for index in fence.lines():
            languages[index] = language
        blocks.append(Block(fence.opener + 1, language, [fence.text(lines[index]) for index in fence.body()]))
    return languages, blocks


def body_start(lines: list[str]) -> int:
    """The index of a Markdown file's first body line: 0 when it has no frontmatter, or one that is not closed."""
    try:
        found = frontmatter.split(lines)
    except frontmatter.FrontmatterError:
        return 0
    return found[1] if found else 0


def parse_allowed_tools(value: str | list[str] | None) -> list[str] | None:
    """Base tool names from a JSON-style, comma- or space-separated, or block-list allowed-tools value."""
    if value is None:
        return None
    return list(dict.fromkeys(name for name, _ in allowed_entries(value)))


def split_entries(text: str) -> list[tuple[str, str | None]]:
    """The entries of one allowed-tools text: each tool name, and the pattern its parentheses hold.

    A pattern ends at the parenthesis that closes its opening one, so `Bash(a), PowerShell(a)` is two entries and
    `Bash(echo $(date))` one. Between entries, separators, quotes, and stray text are skipped; a pattern left open
    runs to the end of the text.
    """
    entries: list[tuple[str, str | None]] = []
    position = 0
    while (name := ALLOWED_NAME.search(text, position)) is not None:
        position = name.end()
        if not text.startswith("(", position):
            entries.append((name.group(0), None))
            continue
        depth = 0
        for index in range(position, len(text)):
            depth += {"(": 1, ")": -1}.get(text[index], 0)
            if depth == 0:
                entries.append((name.group(0), text[position + 1 : index]))
                position = index + 1
                break
        else:
            entries.append((name.group(0), text[position + 1 :]))
            position = len(text)
    return entries


def allowed_entries(value: str | list[str] | None) -> list[tuple[str, str | None]]:
    """Each allowed-tools entry as its tool name and its pattern, or None for a bare tool name."""
    if value is None:
        return []
    entries: list[tuple[str, str | None]] = []
    for text in value if isinstance(value, list) else [value]:
        entries += [entry for entry in split_entries(text) if entry not in entries]
    return entries


def entry_text(name: str, pattern: str | None) -> str:
    return name if pattern is None else f"{name}({pattern})"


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
    """Whether a pattern matches one command, which joins no other."""
    pattern = trailing_wildcard(pattern)
    if pattern.endswith(" *") and pattern.count("*") == 1 and command == pattern[:-2]:
        return True
    expression = ".*".join(re.escape(part) for part in pattern.split("*"))
    return re.fullmatch(expression, command, re.DOTALL) is not None


def trailing_wildcard(pattern: str) -> str:
    """The pattern with the legacy `prefix:*` read as `prefix *`, which Claude Code treats alike."""
    return pattern[:-2] + " *" if pattern.endswith(":*") else pattern


def runs_repository_code(script: Path, skill: Path | None = None) -> bool:
    """Whether a Python script a command of the skill folder `skill` runs declares, as a module-level non-empty string,
    that it starts repository code: one statement at its top level binds the name, and module_assignments'
    sole_assignment reads it as that name alone, so a chained, unpacking, augmented, or repeated assignment declares
    nothing, which validation refuses. The script is read where the runtime opens it (`named_bytes`), of the skill
    folder holding it when no skill is given."""
    folder = skill if skill is not None else script.parent
    present = not passed_over(folder, script) and script_is_present(script)
    text = utf8_text(named_bytes(folder, opened_path(script))) if present else None
    try:
        tree = python_reader.parse(text or "")
    except python_reader.CONTENT_ERRORS:
        return False
    binding = [node for node in tree.body if REPOSITORY_CODE_DECLARATION in assigned_names(node)]
    if len(binding) != 1 or (assignment := sole_assignment(binding[0])) is None:
        return False
    value = assignment[1]
    return isinstance(value, ast.Constant) and isinstance(value.value, str) and bool(value.value.strip())


def repository_code_commands(skill_dir: Path, commands: list[tuple[int, str]]) -> frozenset[str]:
    """The commands, each part of a joined line on its own, that run a script, through the skill's directory, that
    declares it starts repository code."""
    return frozenset(
        command
        for _, line in commands
        for command in command_parts(line)
        if any(runs_repository_code(skill_dir / script, skill_dir) for script in SKILL_DIR_SCRIPT.findall(command))
    )


def fence_commands(body: list[str], start: int) -> list[tuple[int, str]]:
    """Each command line in a shell or PowerShell fence, wherever it sits, with its file line number: each line of
    the fence, or, in a session, each line session_commands reads, without its prompt, and in a BACKSLASH_FENCES fence
    joined with the lines a backslash continues it into, as continued_commands joins them."""
    commands: list[tuple[int, str]] = []
    for fence in find_fences(body):
        label = fence.language.casefold()
        if label not in SHELL_FENCES | POWERSHELL_FENCES:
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
    """Whether a command's words run a script by its path: as the program, or after the program and the switches
    SCRIPT_SWITCH allows."""
    if not words:
        return False
    if SCRIPT_FILE.fullmatch(words[0]):
        return True
    rest = list(dropwhile(SCRIPT_SWITCH.fullmatch, words[1:]))
    return bool(rest) and SCRIPT_FILE.fullmatch(rest[0]) is not None


def command_words(text: str) -> list[str]:
    return [word.strip("\"'") for word in COMMAND_WORD.findall(text)]


def span_commands(body: list[str], start: int) -> list[tuple[int, str]]:
    """Each code span outside a fence in which a program runs a script, as a fence command does, with its file line
    number. A span that starts with the script's path, such as `deploy.py verify`, names the file or one of its
    commands rather than running it."""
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
                covered = any(
                    pattern is None or pattern.strip() in UNSCOPED_PATTERNS or grants(pattern, command)
                    for pattern in patterns
                )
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
    """Every command the body shows: each shell or PowerShell fence command, and each code span outside a fence."""
    commands = [command for _, command in fence_commands(body, start)]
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
    try:
        return is_present(path)
    except NotAFile:
        return False


def is_main_name(path: Path) -> bool:
    """Whether a name a folder lists is the folder's SKILL.md, as `agent_skills.is_skill_file` asks the folder's own
    listing, following no link."""
    return is_skill_file(path)


def opened_path(path: Path) -> Path:
    """`path` as the runtime opens it, every link and `..` followed (`path_containment.resolved_path`): the examined
    folder's own place, a file of it the reader let through, or a path its Markdown names, one leading out of the
    folder being an outside read by design."""
    return resolved_path(path)


def listed_entries(folder: Path, pattern: str) -> list[Path]:
    """The entries of `folder` whose names match the one-segment glob `pattern`, in path order, as Path.glob matches
    them, but listed with `file_presence.listed`, which raises for a folder it cannot list, where glob matches nothing
    there and the audit would answer as though the folder were empty, and leaves out the AppleDouble sidecars macOS
    writes beside a file on a FAT, exFAT, or SMB volume."""
    return [path for path in listed(folder) if fnmatch.fnmatch(path.name, pattern)]


def listed_in_folders(folder: Path, name: str) -> list[Path]:
    """The entries named `name` in the folders `folder` holds, in path order, as Path.glob("*/<name>") matches them;
    `folder` or a folder in it that cannot be listed, or looked at, raises."""
    return sorted(
        path
        for child in folder.iterdir()
        if is_directory(child, other_is_absent=True)
        for path in listed_entries(child, name)
    )


def main_files(directory: Path) -> list[Path]:
    """A skill folder's SKILL.md, the entry its listing gives under that name, through a reader bound to the folder, so
    a SKILL.md that is a link leading out of it is none."""
    reader = TreeReader(directory)
    if not reader.folder(directory):
        return []
    return sorted(path for path in reader.listing(directory) if is_main_name(path) and is_listed_file(reader, path))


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
    return path_key(path, resolve=True)


def plugin_roots(folder: Path, depth: int = PLUGIN_DEPTH) -> list[Path]:
    """Each plugin root at or below folder, down to depth folders, never searching inside a plugin."""
    if is_present(folder / skill_menu.PLUGIN_MANIFEST):
        return [folder]
    if depth == 0 or not is_directory(folder):
        return []
    children = sorted(
        (child for child in folder.iterdir() if is_directory(child, other_is_absent=True)),
        key=lambda path: path.name.casefold(),
    )
    return [root for child in children for root in plugin_roots(child, depth - 1)]


def manifest_name(root: Path) -> str | None:
    """A plugin's name, from its manifest, or None when the manifest names none."""
    try:
        document = json_reader.read_file(root / skill_menu.PLUGIN_MANIFEST)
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
    a line cannot print as it is (`prints_as_is`) is refused with InputError, since its printed form names another
    folder."""
    for shown in (posix(path), posix(path.parent)):
        if not prints_as_is(shown):
            raise InputError(
                f"the skill's path {shown!r} holds a character a line shows only as a space or an escape, or ends in "
                "whitespace a line drops, so the path printed would name another folder; audit a copy at a path "
                "that prints as it is"
            )
    lines = [f"SKILL_FILE {posix(path)}", f"SKILL_DIR {posix(path.parent)}", f"SCOPE {scope}"]
    plugin = plugin_of(path.parent) if scope == PLUGIN_SCOPE else None
    return [*lines, f"PLUGIN {plugin[0]} {posix(plugin[1])}"] if plugin is not None else lines


def available_lines(name: str, roots: list[tuple[str, Path]]) -> list[str]:
    lines = [f"NOT_FOUND {name}"]
    listed: set[str] = set()
    available: dict[str, list[str]] = {}
    for scope, root in roots:
        if not is_directory(root):
            continue
        for directory in sorted(root.iterdir(), key=lambda path: path.name.casefold()):
            if (
                is_directory(directory, other_is_absent=True)
                and skill_files(scope, directory)
                and identity(directory) not in listed
            ):
                listed.add(identity(directory))
                lines.append(f"AVAILABLE {scope} {shown_name(scope, directory)}")
                available.setdefault(scope, []).append(shown_name(scope, directory))
    groups = " / ".join(f"{scope}: {', '.join(names)}" for scope, names in available.items()) or "none"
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
        paths = ", ".join(posix(path) for _, path in hits)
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
    """What a file of the skill folder `directory` is, by its path relative to the folder."""
    if len(relative.parts) == 1 and is_main_name(directory / relative):
        return "main"
    suffix = relative.suffix.casefold()
    if suffix in HELPER_SUFFIXES:
        return "helper"
    return "doc" if suffix == ".md" else "data"


def estimate_tokens(text: str | None, kind: str) -> int:
    """ceil(prose / 4 + code / 3) in characters, where only Markdown has prose (outside fences)."""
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


def folder_files(directory: Path) -> list[Path]:
    """Every file of a skill folder that inventory sizes, in the order it lists them, as `folder_walk` walks the folder:
    its one skip set, compared case-insensitively, and no nested checkout or link to a folder entered. A skipped folder
    is never listed, so a folder it cannot list inside one is never met; one elsewhere, or an entry the walk cannot
    examine, raises its own error, so no file the walk reaches is left out of the measure unreported. A Markdown file
    the skill's own Markdown links in the folder, which the runtime loads wherever it lies, is listed too, even where
    the walk passes over its folder, so a linked file is never left out of the measure either. The folder is read
    through a reader bound to it, so a file it holds through a link that leads out of it is passed over, as a link to a
    folder is, and never followed."""
    reader = TreeReader(directory)
    walk = reader.search(directory, lambda _name: True)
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
        found.append((index + 1, reference, opened_path(base / path)))
    return found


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
        label = fence.language.casefold()
        if fence.opener < start or label not in BASH_FENCES | FIRST_WORD_FENCES:
            continue
        body = list(fence.body())
        reads.update((index, Counter()) for index in body)
        session = None
        if label in BASH_FENCES:
            found = grammar_paths("\n".join(fence.content(lines[index]) for index in body))
            if found is not None:
                for line, path in found:
                    reads[body[line - 1]][path] += 1
                continue
            session = prompted_commands(fence, lines, BASH_PROMPT, bash_syntax.awaits_more)
        any_case = label in ANY_CASE_FENCES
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
    reader = TreeReader(directory)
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
    reader = TreeReader(directory)
    files = folder_files(directory)
    lines: list[str] = []
    totals = {name: [0, 0, 0] for name in CATEGORIES}
    flags: list[str] = []
    texts: dict[str, tuple[str, str]] = {}
    unreadable: list[str] = []
    has_main = False
    for path in files:
        relative = path.relative_to(directory)
        kind = category(relative, directory)
        has_main = has_main or kind == "main"
        size, text = measured(reader, path, kind)
        if text is None and kind in ("main", "doc"):
            # The runtime still loads it, so it has no measured cost: no FILE line, and nothing in TOTAL.
            unreadable.append(f"UNREADABLE {posix(relative)} {NOT_UTF8}")
            continue
        tokens = estimate_tokens(text, kind)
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
            key = identity(target)
            if within(target, root) or key in unreadable:
                continue
            where = f"{relative}:{number}"
            try:
                present = is_outside_file(target)
            except OSError as exc:
                unreadable[key] = f"UNREADABLE {outside_path(root, target)} {exc.strerror or exc}"
                continue
            if not present:
                lines.append(f"OUTSIDE_MISSING {where} {reference}")
                continue
            if key not in counted:
                data = outside_bytes(target)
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
    """The source tree a skill folder belongs to, which holds the skill's deploy metadata, or None."""
    root = directory.parent.parent
    return root if is_present(metadata_path(root, directory.name)) else None


# The metadata keys that hold a list of names, which the inventory reads.
NAME_LISTS = ("shared_deps", "skill_deps", "agent_deps", "tools", "optional_tools")


def read_metadata(root: Path, name: str) -> dict[str, object] | None:
    """A skill's deploy metadata in its source tree, or None when the file is missing, is not a JSON object, or holds
    a name list of another kind than a list of names, whose names cannot then be known. The file is read by
    skill_menu's read_source_file and a name list by its name_list, as the deployer's loader reads them, so a
    byte-order mark is passed over, and a null name list is none, as an absent one is."""
    try:
        metadata = skill_menu.read_source_file(metadata_path(root, name))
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
        skills = [
            child.name
            for child in sorted((plugin_root / SKILLS_FOLDER).iterdir(), key=lambda path: path.name.casefold())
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
    try:
        if not is_present(marketplace):
            return []
    except OSError as exc:
        return [f"PLUGINS_UNREADABLE {posix(marketplace)} cannot be read: {exc.strerror or exc}"]
    try:
        carried, reasons = skill_menu.carriers(skill_menu.read_menu(root), directory.name)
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
    output = []
    for spec_file in listed_in_folders(scenarios, "scenario.json") if is_directory(scenarios) else []:
        try:
            spec = json_reader.read_file(spec_file)
        except OSError as exc:
            output.append(f"TRIGGER_SCENARIO_UNREADABLE {posix(spec_file)} {exc.strerror or exc}")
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
    found: list[str] = []
    if language in SHELL_FENCES | POWERSHELL_FENCES:
        return [name for name in SHELL_TOOLS if name in allowed] or ["Bash"]
    spans = [] if language is not None else [span.text.strip().strip("\"'") for span in code_spans(line)]
    for name in names:
        escaped = re.escape(name)
        if (
            any(re.match(rf"{escaped}(?:$|[\s(])", span) for span in spans)
            or re.search(rf"(?<![\w-]){escaped}(?:\(|\s+(?:tools?|calls?|invocations?)\b)", line)
            or (
                (name in CONTEXT_FREE_TOOLS or name.startswith("mcp__"))
                and re.search(rf"(?<![\w-]){escaped}(?![\w-])", line)
            )
        ):
            found.append(name)
    return found


def blanked(text: str, start: int, end: int) -> str:
    return text[:start] + " " * (end - start) + text[end:]


def without_subagent_prompts(line: str) -> str:
    """The line with any prompt it hands a subagent blanked, keeping every other column in place."""
    if DELEGATION.search(line):
        spans = {span.start: span.end for span in code_spans(line)}
        for lead in SUBAGENT_PROMPT_LEAD.finditer(line):
            if (end := spans.get(lead.end())) is None and (quoted := QUOTED_PROMPT.match(line, lead.end())) is not None:
                end = quoted.end()
            if end is not None:
                line = blanked(line, lead.end(), end)
    return line


def negated_ranges(line: str) -> list[tuple[int, int]]:
    """The column ranges each negator in the line reaches, by the rule above NEGATOR."""
    masked = line
    for span in code_spans(line):  # a dot in a code span ends no clause
        masked = blanked(masked, span.text_start, span.end - span.run)
    bounds = [0, *(match.end() for match in CLAUSE_END.finditer(masked)), len(masked)]
    ranges: list[tuple[int, int]] = []
    for start, end in pairwise(bounds):
        for negator in NEGATOR.finditer(masked, start, end):
            reach = end
            for subordinator in SUBORDINATOR.finditer(masked, start, negator.start()):
                closing = SUBORDINATE_END.search(masked, subordinator.end(), end)
                if (closing.start() if closing else end) > negator.start():
                    reach = closing.start() if closing else end
                    break
            ranges.append((negator.end(), reach))
    return ranges


def affirmed(pattern: re.Pattern[str], line: str) -> bool:
    """Whether the line names an action of the pattern that no negation governs."""
    ranges = negated_ranges(line)
    return any(
        not any(
            start <= match.start() < end
            and (
                GOVERNED_DIRECTLY.fullmatch(line[start : match.start()])
                or GOVERNED_LIST_ITEM.search(line[start : match.start()])
            )
            for start, end in ranges
        )
        for match in pattern.finditer(line)
    )


def tools(path: Path) -> list[str]:
    require_kind(path, "skill file", str(path), folder=False)
    lines = text_lines(require_text(path, TreeReader(path.parent)))
    try:
        found = frontmatter.split(lines)
        document = frontmatter.Frontmatter(found[0] if found else [])
        model = document.string("model")
        allowed = parse_allowed_tools(document.value("allowed-tools"))
        entries = allowed_entries(document.value("allowed-tools"))
        listed = listing(document)
        invoked = invocation(document)
    except frontmatter.FrontmatterError as exc:
        raise InputError(f"{posix(path)}: {exc}") from exc
    start = found[1] if found else 0
    body = lines[start:]
    names = list(dict.fromkeys([*KNOWN_TOOLS, *(allowed or []), *MCP_TOOL.findall("\n".join(body))]))
    languages, _ = parse_fences(body)
    first_use: dict[str, int] = {}
    first_implied: dict[str, int] = {}
    for offset, (line, language) in enumerate(zip(body, languages, strict=True)):
        if language is None:
            line = without_subagent_prompts(line)
        for name in line_references(line, language, names, allowed or []):
            first_use.setdefault(name, start + offset + 1)
        if language is None:
            for name in allowed or []:
                if name in IMPLIED_BY and affirmed(IMPLIED_BY[name], line):
                    first_implied.setdefault(name, start + offset + 1)
    output = [f"MODEL {model or 'none'}"]
    if is_main_name(path):
        output += setting_lines(path.parent)
    output += [*listed, *trigger_scenario_lines(path.parent, invoked)]
    output += runtime_lines(path.parent, allowed or [], invoked != "model")
    output += [f"ALLOWED {name}" for name in allowed] if allowed is not None else ["NO_ALLOWED_TOOLS"]
    used = sorted(first_use.items(), key=lambda item: (item[1], item[0]))
    output += [f"USED {name} {line}" for name, line in used]
    if allowed is not None:
        implied = [name for name in allowed if name in first_implied and name not in first_use]
        output += [f"IMPLIED {name} {first_implied[name]}" for name in implied]
        output += [f"UNUSED_ALLOWED {name}" for name in allowed if name not in first_use and name not in implied]
        output += [f"MISSING_ALLOWED {name} {line}" for name, line in used if name not in allowed]
    # A command prompts or expands whether or not the skill grants anything, so its lines need no allowed-tools.
    commands = sorted(fence_commands(body, start) + span_commands(body, start))
    output += grant_findings(entries, commands, repository_code_commands(path.parent, commands))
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
    text = (document.string("description") or "").strip()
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
    the program on standard input, before any script."""
    rest = iter(words)
    for word in rest:
        if word == "-" or word.split("=", 1)[0] in NODE_INLINE_OPTIONS:
            return True
        if not word.startswith("-") or word == "--":
            return False
        if word in NODE_VALUE_OPTIONS:
            next(rest, None)
        elif not word.startswith("--") and ("e" in word or "p" in word):
            return True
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
    """A path the user names, its part up to its last `..` resolved as the system opens it
    (`path_containment.resolved_path`), the user's own choice of where to look, and the names after it kept as named,
    before any reader is bound to it: a reader judges each path below its tree as written, so a folder named through a
    `..` would hold no path it lets through, and a name after the last `..`, such as a SKILL.md that is a link leading
    out of its folder, is then judged by the reader as it would be named any other way. A path with no `..` is kept as
    named, so the lines it prints name it as the user did."""
    if ".." not in path.parts:
        return path
    last = max(index for index, part in enumerate(path.parts) if part == "..")
    return resolved_path(Path(*path.parts[: last + 1])).joinpath(*path.parts[last + 1 :])


def is_given_folder(path: Path) -> bool:
    """Whether a path the user names to scan is a folder, which a reader is then bound to; a folder whose stat fails
    raises, never read as a file to scan."""
    return is_directory(path, other_is_absent=True)


def scanned_files(path: Path) -> list[Path]:
    """A file as given, or a skill folder's main file followed by every doc file inventory lists."""
    if not is_given_folder(path):
        return [path]
    files = folder_files(path)
    main = [file for file in files if category(file.relative_to(path), path) == "main"]
    if not main:
        raise InputError(f"no SKILL.md in {posix(path)}")
    return [*main, *(file for file in files if category(file.relative_to(path), path) == "doc")]


def not_a_file(path: Path) -> bool:
    """Whether something other than a file is at a path the user names to scan: not nothing, and not a link to nothing,
    which file_presence reads as nothing there. A stat that fails raises."""
    try:
        is_present(path)
    except NotAFile:
        return True
    return False


def is_given_file(path: Path) -> bool:
    """Whether a file is at a path the user names to scan, following its links, the user's own choice of what to read;
    `not_a_file` has refused anything else there."""
    return is_present(path)


def scanned_texts(given: list[Path]) -> list[tuple[Path, str]]:
    """Each file scan reads, with its text: a folder's files, as `scanned_files` lists them, through a reader bound to
    the folder, and a file the user names, read as named."""
    folders = {path: TreeReader(path) for path in given if is_given_folder(path)}
    named = [path for path in given if path not in folders]
    # Something other than a file is named so, never as not found, a link to nothing is not found, as file_presence
    # reads it, and a stat that fails raises.
    if wrong := [posix(path) for path in named if not_a_file(path)]:
        raise InputError("not a file: " + ", ".join(wrong))
    if missing := [posix(path) for path in named if not is_given_file(path)]:
        raise InputError("file not found: " + ", ".join(missing))
    return [
        (file, require_text(file, folders[path]) if path in folders else required_text(file, outside_bytes))
        for path in given
        for file in scanned_files(path)
    ]


def scan(given: list[Path]) -> list[str]:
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
        file_commands, unread = shell_file_commands(path, text, lines, start)
        for index in range(start, len(lines)):
            line, language = lines[index], languages[index]
            if index in unread:
                output.append(f"BASH_UNREADABLE {posix(path)} {index + 1} {unread[index]}")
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
            if language is None and (DELEGATION.search(line) or line_references(line, None, ["Agent", "Task"], [])):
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
        + [line for path in given if is_given_folder(path) for line in status_lines(path)]
    )


def shell_file_commands(path: Path, text: str, lines: list[str], start: int) -> tuple[set[int], dict[int, str]]:
    """The indices of the lines on which a shell command of the file that runs one of SHELL_FILE_COMMANDS starts, and
    the reason for each Bash fence it cannot read, by the index of the fence's opening line: the grammar refuses it,
    or a here-document in it is still open where the fence ends. A Markdown file's Bash is each fence below its
    frontmatter that BASH_FENCES labels, read whole, as a model running it reads it, each line as CommonMark gives it
    to the fence's content; an untagged fence is read the same way when it is Bash the grammar reads, and holds no
    Bash otherwise, as it may hold none. A fence FIRST_WORD_FENCES labels runs the program the first word of each line
    first_word_file_command_lines reads names. A Bash script is its whole text, on the lines `lines` splits it into.
    Any other file, and a fence of any other language, holds no shell command."""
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
        untagged = fence.language == ""
        if fence.opener >= start and fence.language.casefold() in FIRST_WORD_FENCES:
            found.update(first_word_file_command_lines(fence, lines))
        if fence.opener < start or not (untagged or fence.language.casefold() in BASH_FENCES):
            continue
        body = list(fence.body())
        content = "\n".join(fence.content(lines[index]) for index in body)
        try:
            numbers = file_command_lines(content)
            if open_here_document(content):
                raise BashSyntaxError("a here-document is still open where the fence ends")
        except BashSyntaxError as exc:
            if not untagged:
                unread[fence.opener] = str(exc)
            continue
        found.update(body[number - 1] for number in numbers)
    return found, unread


def first_word_file_command_lines(fence: Fence, lines: list[str]) -> set[int]:
    """The indices of the body lines of a FIRST_WORD_FENCES fence whose first word names one of SHELL_FILE_COMMANDS,
    each line as CommonMark gives it to the fence's content. A session runs the lines session_commands reads, each
    without its prompt; any other fence runs every line, after its blanks and any `$ ` or `> ` prompt, since the other
    labels name a script. A continuation line's first word is read as a command name though it may be an argument of
    the command it continues, as `  head` after `$ git log --author \\`. A first word is matched in any case in an
    ANY_CASE_FENCES fence, and as written otherwise."""
    any_case = fence.language.casefold() in ANY_CASE_FENCES
    return {
        index
        for index, text in first_word_commands(fence, lines)
        if first_word_runs_file_command(text, any_case=any_case)
    }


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
    a program, and as written otherwise, as Bash and fish match a command."""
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


def file_command_lines(text: str) -> set[int]:
    """The line each command Bash runs for a text that runs one of SHELL_FILE_COMMANDS starts on, counted from 1. Raises
    BashSyntaxError where the grammar refuses the text, or the script eval, a shell's -c, or a trap's action runs in
    it."""
    return {
        line for line, words in bash_programs(text) if command_wrappers.bash_program(words[0]) in SHELL_FILE_COMMANDS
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
    delegations = [
        index
        for index in prose
        if DELEGATION.search(lines[index]) or line_references(lines[index], None, ["Agent", "Task"], [])
    ]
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
        if main_files(folder):
            return folder
    return None


def sample_lines(runtime_prompts: list[tuple[Path, int]]) -> list[str]:
    """Measure the rendered sample of each runtime prompt once per skill, or say why a prompt has none."""
    output: list[str] = []
    measured: set[Path] = set()
    for path, line in runtime_prompts:
        folder = skill_folder(path)
        root = None if folder is None else source_root(folder)
        if folder is None or root is None:
            output.append(f"RUNTIME_PROMPT_UNSAMPLED {posix(path)} {line} not in a skill source tree")
            continue
        samples_folder = root / RUNTIME_PROMPT_SAMPLES / folder.name
        samples = listed_entries(samples_folder, "*.txt") if is_directory(samples_folder) else []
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
# The scopes whose names are their own from their start, so a name one binds never reads as a builtin there.
FUNCTION_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, *COMPREHENSIONS)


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


def builtin_spelling(dotted: str) -> str:
    """A dotted name as the exit readers compare it with exit_calls' EXIT_CALLS: `builtins.SystemExit` as SystemExit,
    which it is, as `builtins.exit` is exit, and any other as it is."""
    return exit_calls.SYSTEM_EXIT if dotted == f"builtins.{exit_calls.SYSTEM_EXIT}" else dotted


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


# Where a raise or a call of a name an import gives leads, as CallTargets.placement reads it: a SystemExit subclass that
# keeps SystemExit's arguments, one whose own __init__ chooses its code, a class that is neither and whose call exits
# with nothing, whose attributes, such as a class it holds, are not read, a function or a value that is neither, and a
# name the scan cannot place, in a module it does not read or bound by a form it does not follow, which may be a
# function or a class that exits with any code. A function or a class whose call may exit, as ExitReading's
# `unit_exits` reads it, is EXITS, then each code it exits with, then UNREAD_CODE where a code is unread, as
# `exited_status` writes it.
PLAIN_EXIT, INITIALIZED_EXIT, OTHER_CLASS, NO_EXIT, UNPLACED = (
    "exit",
    "initialized exit",
    "class",
    "no exit",
    "unplaced",
)
EXITS, UNREAD_CODE = "exits", "unread"


def exited_status(codes: Iterable[int | None]) -> str:
    """The placement of a function or a class whose call exits with `codes`, None for an unread one."""
    kept = set(codes)
    numbers = sorted(code for code in kept if code is not None)
    return " ".join([EXITS, *map(str, numbers), *([UNREAD_CODE] if None in kept else [])])


def exited(status: str) -> list[int | None] | None:
    """The codes a call of a function or a class a placement names exits with, as `exited_status` wrote them, None
    for an unread one; None for any other placement."""
    words = status.split()
    if words[:1] != [EXITS]:
        return None
    return [None if word == UNREAD_CODE else int(word) for word in words[1:]]


def strongest(placed: Iterable[str]) -> str:
    """The placement a name with several readings has: UNPLACED, INITIALIZED_EXIT, or PLAIN_EXIT, the first of them
    any reading is; otherwise EXITS with every code any reading's call exits with; otherwise NO_EXIT."""
    readings = list(placed)
    for status in (UNPLACED, INITIALIZED_EXIT, PLAIN_EXIT):
        if status in readings:
            return status
    codes = [code for status in readings for code in exited(status) or ()]
    return exited_status(codes) if any(exited(status) is not None for status in readings) else NO_EXIT


# What each module-level name of a module the scan reads is, as PLAIN_EXIT and the rest name it, by the module's dotted
# name; None for a module the caller does not find.
ClassLocate = Callable[[str], dict[str, str] | None]
# The key of a module's names that says it star-imports a module, so a name it does not bind itself may be one the
# star import binds, which the reader does not place; no name a statement binds is spelled so.
STAR = "*"

# The modules an import may name that hold no SystemExit subclass: Python's own, which no scan reads.
STANDARD_MODULES = frozenset({*sys.stdlib_module_names, "builtins"})


def no_classes(_dotted: str) -> dict[str, str] | None:
    """A class locator that finds no module, so a raise of a class an import names, from a module outside Python's
    own, is unread."""
    return None


class CallTargets:
    """What a script's calls may run, past the forms that reach a function without naming it at the call: a name an
    assignment binds to it, an annotated one or an assignment expression included, read in the scope Python reads
    the name in, as NameScopes resolves it, so a function's own binding hides the module's and one function's
    bindings are never another's, and an attribute of such a name; a getattr given a constant name, read as that
    attribute; a functools.partial, read as its function given the partial's arguments first; and, as functions a
    value chooses, a getattr given any other name, which may be any of an exit module's exit calls, a subscript of a
    name bound to a literal display, and a name bound to a value python_names' chosen_callee reads. A name bound to
    anything else, such as a call's result or a parameter, is read as no function. A name its scope binds more than
    once, or both binds and may read as the builtin it names before the binding runs, is a choice, as `chooses` reads
    it, since which binding a call sees depends on the order the script runs in, which the reader does not follow.
    Validation's policies read the same forms through validation_support's resolved_calls in this repository's code;
    audit-skill reads them in any repository's."""

    def __init__(self, tree: ast.Module, classes: ClassLocate = no_classes) -> None:
        self.aliases = import_aliases(tree)
        self.names = NameScopes(tree)
        self.classes = classes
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
        self.choosing: dict[tuple[str, int, str], list[bool]] = {}
        self.placed: dict[str, str] = {}
        self.placements: dict[tuple[int, str, str], str] = {}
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
        # The script's own classes that subclass SystemExit as the reader can read them, and the super().__init__
        # call each one's code comes from, its own or the base's it inherits, or None for SystemExit's own arguments,
        # each by the class; those a base the scan cannot place may make one, as `placement` reads it; and those
        # below SystemExit that the reader reads as none, whose base leaves sight in the script, as `escapes` reads it.
        self.exit_inits: dict[int, ast.Call | None] = {}
        self.unplaced_classes: set[int] = set()
        self.unread_classes: set[int] = set()
        self.exit_classes = self.subclasses_of_exit(tree)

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

    def subclasses_of_exit(self, tree: ast.Module) -> dict[int, ast.ClassDef]:
        """The script's own classes that subclass SystemExit, at any remove, by bases CallTargets reads, and keep the
        code their bases give, as `exiting_init` reads them, by the class, with `exit_inits` set for each: raising or
        calling one exits as SystemExit does, given the arguments of the super().__init__ call it makes or inherits,
        or its own. A base is SystemExit, one of these classes as the base's name reads in its scope, or a class an
        import names that `placement` reads as a SystemExit subclass keeping SystemExit's arguments. One is read only
        where its __init__, if any, is the only one between it and SystemExit, so the call's arguments are SystemExit's:
        each of its bases is such a base, an __init__ it defines overrides none of theirs, one it inherits comes from
        its only base, and it names no metaclass and has no decorator, either of which may make the class anew. Any
        other class that subclasses SystemExit, such as one that assigns `code`, one after a mixin, one whose __init__
        calls another's, one below an imported class whose __init__ chooses its code, or a decorated one, is none, as
        is each class below it, and its base leaves the reader's sight, as `escapes` reads it, so raising or calling
        it is unread. A class one of whose bases the scan cannot place, or that is below such a class, is kept in
        `unplaced_classes`, so raising it is unread."""
        candidates: list[tuple[ast.ClassDef, bool, ast.Call | None, list[set[object]]]] = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef) or not node.bases:
                continue
            kept, init = exiting_init(node)
            try:
                bases = [self.base_kinds(base) for base in node.bases]
            except FollowedTooDeep:
                self.unread_classes.add(id(node))
                continue  # its base escapes, as escaping_references reads a reference followed past the bound
            plain = kept and not node.keywords and not node.decorator_list
            candidates.append((node, plain and all(bases), init, bases))
        found: dict[int, ast.ClassDef] = {}
        initialized: set[int] = set()  # each one whose code an __init__ of its own or a base's chooses
        changed = True
        while changed:
            changed = False
            for node, plain, init, bases in candidates:
                kinds: set[object] = set().union(*bases)
                if id(node) not in self.unplaced_classes and (UNPLACED in kinds or kinds & self.unplaced_classes):
                    self.unplaced_classes.add(id(node))
                    changed = True
                if not plain or id(node) in found or not kinds <= {exit_calls.SYSTEM_EXIT, *found}:
                    continue
                inheriting = [base for base in initialized if base in kinds]
                if inheriting and (init is not None or len(node.bases) != 1):
                    continue  # another __init__ lies between its call and SystemExit, or the order of bases picks one
                found[id(node)] = node
                self.exit_inits[id(node)] = (
                    init if init is not None else next((self.exit_inits[base] for base in inheriting), None)
                )
                if init is not None or inheriting:
                    initialized.add(id(node))
                changed = True
        exiting = {exit_calls.SYSTEM_EXIT, INITIALIZED_EXIT, *found}
        changed = True
        while changed:  # each class below SystemExit the reader does not read, which an importer reads as unread
            changed = False
            for node, _, _, bases in candidates:
                kinds = set().union(*bases)
                if (
                    id(node) not in found
                    and id(node) not in self.unread_classes
                    and kinds & {*exiting, *self.unread_classes}
                ):
                    self.unread_classes.add(id(node))
                    changed = True
        return found

    def base_kinds(self, base: ast.expr) -> set[object]:
        """What a class's base may be: the id of each of the script's own classes its name reads as, the dotted name
        of anything else, SystemExit for a class an import names that keeps SystemExit's arguments, as `placement`
        reads it, UNPLACED for one the scan cannot place or whose call may exit, which a subclass's call may run, and
        INITIALIZED_EXIT for one whose __init__ chooses its code or a base that is a choice, neither of which the reader
        reads as a base of its own classes."""
        if self.chooses(base):
            return {INITIALIZED_EXIT}
        kinds: set[object] = set()
        for each in self.targets(base):
            own = [definition for definition in self.defined(each.callee) if isinstance(definition, ast.ClassDef)]
            if own:
                kinds.update(map(id, own))
                continue
            placed = self.placement(each.callee)
            if placed == PLAIN_EXIT:
                kinds.add(exit_calls.SYSTEM_EXIT)
            elif placed in (UNPLACED, INITIALIZED_EXIT):
                kinds.add(placed)
            elif exited(placed) is not None:
                kinds.add(UNPLACED)  # a class whose call may exit, whose __init__ its subclass may run
            else:
                kinds.add(self.exit_name(each.callee))
        return kinds

    def exit_class(self, function: ast.expr) -> ast.ClassDef | None:
        """The one of `exit_classes` a name reads as where it is written, or None for any other expression."""
        return next(
            (self.exit_classes[id(each)] for each in self.defined(function) if id(each) in self.exit_classes), None
        )

    def resolved(self, node: ast.expr) -> list[str]:
        """Each dotted name an expression may stand for through the imports its first name reads, as python_names'
        qualified_name gives it: as written for a builtin, and then through each module a star import names; through
        each import of the scope that binds it, and as written too for an exit call a module or a class binds by its
        builtin name, which a call there may read before the binding runs; and none for a name the script binds
        otherwise or an expression that is no dotted name."""
        root = dotted_root(node)
        if root is None:
            return []
        key = self.key(root)
        text = qualified_name(node, {})
        if key is None:
            found = [text, *(f"{module}.{text}" for module in self.names.stars if module)]
        else:
            found = [qualified_name(node, {root.id: target}) for target in self.imports[key] if target]
            if text in BUILTIN_EXITS and self.builtin_first(key):
                found.append(text)  # read as the builtin until the binding runs
        return list(dict.fromkeys(map(builtin_spelling, found)))

    def dotted(self, node: ast.expr) -> str:
        """The first dotted name `resolved` gives, or "" for none."""
        return next(iter(self.resolved(node)), "")

    def exit_name(self, function: ast.expr) -> str:
        """The dotted name a callable expression stands for, as `resolved` gives it, an exit call's among them first,
        and SystemExit for a name of one of `exit_classes`, or for a class an import names that `placement` reads as a
        SystemExit subclass, each of which exits as SystemExit does."""
        if self.exit_class(function) is not None or self.placement(function) in (PLAIN_EXIT, INITIALIZED_EXIT):
            return exit_calls.SYSTEM_EXIT
        names = self.resolved(function)
        return next((name for name in names if name in exit_calls.EXIT_CALLS), next(iter(names), ""))

    def placement(self, function: ast.expr) -> str:
        """Where raising or calling a callable expression leads, as PLAIN_EXIT and the rest name it: for one of the
        script's own classes `unplaced_classes` holds, UNPLACED; for a dotted name an import gives, what the module
        the import names holds by that name, as `classes` reads a module the scan reads, NO_EXIT in a module of
        Python's own, and UNPLACED anywhere else, through a relative import included; for a name no scope binds, what
        a star import may bind it to, as `starred` reads it; for a subscript, UNPLACED where what it indexes is
        anything but NO_EXIT or OTHER_CLASS, since an item of a value that may exit, or hold an exit, may be one;
        NO_EXIT for anything else. A name with several readings is read as `strongest` reads them."""
        if isinstance(function, ast.Subscript):
            return NO_EXIT if self.placement(function.value) in (NO_EXIT, OTHER_CLASS) else UNPLACED
        root = dotted_root(function)
        key = None if root is None else self.key(root)
        if root is None:
            return NO_EXIT
        text = qualified_name(function, {})
        if key is None:
            return self.starred(root.id, text)
        if (*key, text) not in self.placements:
            placed = [UNPLACED for each in self.defined(function) if id(each) in self.unplaced_classes]
            placed += [
                UNPLACED if target is None else self.place(qualified_name(function, {root.id: target}))
                for target in self.imports[key]
            ]
            self.placements[(*key, text)] = strongest(placed)
        return self.placements[(*key, text)]

    def starred(self, name: str, text: str) -> str:
        """What a dotted name whose first name no scope binds is, through each star import of the module's scope:
        what a module the scan reads binds by that name, nothing where it binds none and star-imports nothing, UNPLACED
        where it star-imports a module itself, NO_EXIT through a module of Python's own, and UNPLACED through any
        other, a relative one included, which may rebind any name, a builtin exception's such as ValueError
        included."""
        if not self.names.stars:
            return NO_EXIT
        if (0, STAR, text) not in self.placements:
            placed: list[str] = []
            for module in self.names.stars:
                names = None if module is None else self.classes(module)
                if module is None or names is None:
                    standard = module is not None and module.split(".")[0] in STANDARD_MODULES
                    placed.append(NO_EXIT if standard else UNPLACED)
                elif name in names:
                    placed.append(self.place(f"{module}.{text}"))
                elif STAR in names:
                    placed.append(UNPLACED)
            self.placements[(0, STAR, text)] = strongest(placed)
        return self.placements[(0, STAR, text)]

    def star_may_bind(self, name: str, standard: bool = True) -> bool:
        """Whether a star import of the module's scope may bind a name: one of a module the scan cannot place,
        Python's own included unless `standard` is false, or a relative one, may bind any; one of a module the scan
        reads binds what that module binds, and any name where it star-imports a module itself."""
        for module in self.names.stars:
            names = None if module is None else self.classes(module)
            if names is None and not standard and module is not None and module.split(".")[0] in STANDARD_MODULES:
                continue
            if names is None or name in names or STAR in names:
                return True
        return False

    def star_exit(self, function: ast.expr) -> bool:
        """Whether a callable expression may be `exit`, `quit`, or SystemExit by its builtin name, read where no scope
        binds it, that a star import of a module other than Python's own may bind, as `star_may_bind` reads it,
        through any form CallTargets reads: the star import binds it in the module's scope, which `choice` reads as a
        choice; a reading followed past the bound may. Python's own modules are read as binding no such name
        otherwise than as the builtin, as `sys` binds `exit`."""
        try:
            for each in self.targets(function):
                root = dotted_root(each.callee)
                if root is None or self.key(root) is not None or root.id not in BUILTIN_EXITS:
                    continue
                if self.star_may_bind(root.id, standard=False):
                    return True
        except FollowedTooDeep:
            return True
        return False

    def place(self, dotted: str) -> str:
        """What a dotted name an import gives is, as `placement` reads it, read once a name: the longest leading
        part of it `classes` finds is the module, and the name after it what the module holds; an attribute of
        that, such as a method, is NO_EXIT when the name it is an attribute of is a function or a value that is no
        exit, and UNPLACED when it is a class, whose attribute may be a class it holds, or may be anything else. A
        name no leading part of which `classes` finds is NO_EXIT in a module of Python's own, unless `classes` finds
        something by its first part, a module of the scripts or a package beside them the scan does not read, which
        Python finds first, and UNPLACED anywhere else, a module the scan finds named alone, as `import code` gives,
        among them, since an attribute of it may be a class."""
        if dotted in self.placed:
            return self.placed[dotted]
        parts = dotted.split(".")
        standard = parts[0] in STANDARD_MODULES and self.classes(parts[0]) is None  # Python finds the script's first
        status = NO_EXIT if standard else UNPLACED
        for index in range(len(parts) - 1, 0, -1):
            names = self.classes(".".join(parts[:index]))
            if names is not None:
                held = names.get(parts[index], UNPLACED)
                status = held if index == len(parts) - 1 or held == NO_EXIT else UNPLACED
                status = NO_EXIT if status == OTHER_CLASS else status  # raising a class that is no exit exits with none
                break
        self.placed[dotted] = status
        return status

    def unplaced(self, function: ast.expr) -> bool:
        """Whether raising a callable expression may raise a class the scan cannot place, or one an import names
        whose __init__ chooses its code, through any form CallTargets reads; a reading followed past the bound may."""
        try:
            return any(self.placement(each.callee) in (UNPLACED, INITIALIZED_EXIT) for each in self.targets(function))
        except FollowedTooDeep:
            return True

    def raises_unplaced(self, raised: ast.expr) -> bool:
        """Whether a raise of an expression may raise a class the scan cannot place, as `unplaced` reads it, of the
        expression itself or of the function of each call it holds, or that a form a name bound to it holds, at any
        depth, such as `err = Usage(3)` before `raise err`, `raise Usage(3).with_traceback(None)`, `raise (err :=
        Usage(3))`, or `err = Usage(3) if quiet else ValueError()`; a reading followed past the bound may."""
        if self.unplaced(raised):
            return True
        try:
            return any(
                isinstance(node, ast.Call) and self.unplaced(node.func)
                for form in self.forms(raised)
                for node in ast.walk(form)
            )
        except FollowedTooDeep:
            return True

    def given_exit(self, function: ast.expr) -> bool:
        """Whether a callable expression may be an exit call a name was given by a binding the reader does not
        follow, such as a parameter or a loop target named as an exit call or its module, as `def stop(exit)` or
        `def stop(sys)` calling `sys.exit(3)`, through any form CallTargets reads; a reading followed past the bound
        may."""
        try:
            for each in self.targets(function):
                root = dotted_root(each.callee)
                key = None if root is None else self.key(root)
                given = key is not None and OTHER in self.kinds[key]
                if given and builtin_spelling(qualified_name(each.callee, {})) in exit_calls.EXIT_CALLS:
                    return True
        except FollowedTooDeep:
            return True
        return False

    def module_names(self, locate: exit_constants.Locate | None = None) -> dict[str, str]:
        """What each name the module's own scope binds is, as `placement` reads a name an import gives: one of
        `exit_classes` PLAIN_EXIT, or INITIALIZED_EXIT where its code comes from an __init__; a class `unplaced_classes`
        or `unread_classes` holds, a relative import, and a name bound by an assignment whose value may be an exit
        call, or holds a call that may exit or make one, as ExitReading's `value_exits` reads it, such as an instance
        of a class the scan cannot place, or by more than one binding or any other form, or one a star import may bind
        too, UNPLACED; what an import gives, as `placement` reads it; any other function or class whose call may exit,
        as ExitReading's `unit_exits` reads it, with a constant read through `locate`, or none when it is None, EXITS
        with the codes it exits with; any other class OTHER_CLASS; and a function or any other assignment's value
        NO_EXIT. A module that star-imports a module holds STAR, so a name it does not bind may be one the star import
        binds."""
        reading = ExitReading(self.names.module, locate or no_modules, self)
        found: dict[str, str] = {STAR: UNPLACED} if self.names.stars else {}
        for (scope, name), bindings in self.names.sites.items():
            if scope != id(self.names.module):
                continue
            node = bindings[0].node
            if len(bindings) != 1 or self.star_may_bind(name):
                found[name] = UNPLACED
            elif bindings[0].kind == DEFINITION and id(node) in self.exit_classes:
                found[name] = INITIALIZED_EXIT if self.exit_inits[id(node)] is not None else PLAIN_EXIT
            elif bindings[0].kind == DEFINITION and id(node) in self.unplaced_classes | self.unread_classes:
                found[name] = UNPLACED
            elif bindings[0].kind == DEFINITION:
                exits = reading.unit_exits(node)
                fallback = OTHER_CLASS if isinstance(node, ast.ClassDef) else NO_EXIT
                found[name] = exited_status(exits) if exits else fallback
            elif bindings[0].kind == IMPORT:
                target = import_target(node, name)
                found[name] = UNPLACED if target is None else self.place(target)
            elif bindings[0].kind == VALUE and isinstance(node, ast.expr):
                found[name] = UNPLACED if self.may_exit(node) or reading.value_exits(node) else NO_EXIT
            else:
                found[name] = UNPLACED
        return found

    def may_exit(self, node: ast.expr) -> bool:
        """Whether a value may be an exit call or a SystemExit subclass, one the reader reads as none among them, or a
        function or a class an import gives whose call may exit, through any form CallTargets reads; a reading
        followed past the bound may."""
        try:
            return any(
                self.exit_name(each.callee) in exit_calls.EXIT_CALLS
                or self.placement(each.callee) == UNPLACED
                or exited(self.placement(each.callee)) is not None
                or any(id(definition) in self.unread_classes for definition in self.defined(each.callee))
                for each in self.targets(node)
            )
        except FollowedTooDeep:
            return True

    def follows(self, node: ast.expr) -> bool:
        """Whether CallTargets reads more into a reference than its text: one whose first name an assignment binds
        where it is read, one of `exit_classes`, a name an import gives that `placement` reads as a SystemExit
        subclass, or as a function or a class whose call may exit, or one an import gives as an exit call or a print
        under a name of its own, as `from sys import exit as stop` binds `stop`."""
        root = dotted_root(node)
        key = None if root is None else self.key(root)
        return (
            (key is not None and key in self.bound)
            or self.exit_class(node) is not None
            or self.exits_when_called(node)
            or any(name in exit_calls.EXIT_CALLS or name in PRINT_REFERENCES for name in self.resolved(node))
        )

    def exits_when_called(self, node: ast.expr) -> bool:
        """Whether a name an import gives is, as `placement` reads it, a SystemExit subclass, or a function or a class
        whose call may exit."""
        placed = self.placement(node)
        return placed in (PLAIN_EXIT, INITIALIZED_EXIT) or exited(placed) is not None

    def choice(self, key: tuple[int, str]) -> bool:
        """Whether a name's scope binds it more than once, or binds it by an assignment while a call may read the
        builtin of its name before the assignment runs, as `kept` reads it, or binds an exit call's builtin name by any
        form but an import of an exit call, which exits as the builtin does, or a module binds a name a star import of
        its own may bind too, as `star_may_bind` reads it: which binding a call reads is then a matter of order."""
        bindings = self.names.sites[key]
        if len(bindings) > 1 or (key[0] == id(self.names.module) and self.star_may_bind(key[1])):
            return True
        if not self.builtin_first(key):
            return False
        if key in self.bound:
            return True
        binding, name = bindings[0], key[1]
        target = import_target(binding.node, name)
        agrees = binding.kind == IMPORT and target is not None and builtin_spelling(target) in exit_calls.EXIT_CALLS
        return name in BUILTIN_EXITS and not agrees

    def builtin_first(self, key: tuple[int, str]) -> bool:
        """Whether a name an assignment binds may read as the exit call or the print it is named as before the
        assignment runs: in a module's or a class's scope, where Python reads a name it has not yet bound as the
        builtin; a function's names are its own from its start."""
        scope, name = key
        return name in REFERENCE_NAMES and not isinstance(self.names.scopes[scope], FUNCTION_SCOPES)

    def chooses(self, node: ast.expr) -> bool:
        """Whether what a callable expression runs depends on which of several bindings of a name a call reads, at
        any link of the forms CallTargets follows: a name that is a choice, as `choice` reads it, or one bound to a
        value that chooses, an attribute of an expression that chooses, and a functools.partial or a getattr of one;
        a chain followed past the bound raises FollowedTooDeep, as `targets` does."""
        if isinstance(node, ast.Attribute | ast.Subscript):
            return self.chooses(node.value)
        if isinstance(node, ast.Call):
            wrapper = self.dotted(node.func)
            given = node.args[0] if node.args and wrapper in {"functools.partial", *GETATTR_CALLS} else None
            return given is not None and not isinstance(given, ast.Starred) and self.chooses(given)
        if not isinstance(node, ast.Name):
            return False
        key = self.key(node)
        if key is None:
            return False

        def read() -> list[bool]:
            if self.choice(key) or any(self.chooses(value) for value in self.bound.get(key, [])):
                return [True]
            return []

        return bool(self.whole(self.choosing, ("choice", *key), read))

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
        any other form, or it is named as a printing call is, or, in a module's or a class's scope, as an exit call or
        a print is, which a name there reads as before the assignment runs."""
        if not isinstance(form, ast.Name):
            return True
        key = self.key(form)
        if key is None or key not in self.bound:
            return True
        return self.kinds[key] != {VALUE} or form.id in PRINTING_CALLS or self.builtin_first(key)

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

    def whole[T](self, readings: dict[Any, list[T]], key: Hashable, read: Callable[[], list[T]]) -> list[T]:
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
    def deeper[K](self, readings: dict[K, Any], key: K) -> Iterator[None]:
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
        return [
            CallTarget(ast.Attribute(value=form, attr=attribute, ctx=ast.Load()), chosen=True)
            for form in self.forms(holder)
            for module, attribute in MODULE_EXIT_CALLS
            if module in self.resolved(form)
        ]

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


def string_facts(
    facts: ScriptFacts, node: ast.Constant, value: str, parents: dict[int, ast.AST], calls: CallTargets
) -> None:
    facts.words.update(ANY_STATUS_WORD.findall(value))
    if LOWER_VALUE.fullmatch(value):  # a state such as "overdue" the script may print upper-cased
        facts.words.add(value.upper())
    facts.prefixes.update(WORD_PREFIX.findall(value))
    text = printed_text(node, parents, calls)
    for match in LINE_WORD.finditer(text or ""):
        if len(match.group(1)) >= STATUS_WORD_LENGTH:
            facts.lines.setdefault(match.group(1), node.lineno)


def no_modules(_dotted: str) -> exit_constants.ModuleConstants | None:
    """A module locator that finds none, so a constant only an import names is unread."""
    return None


# Where a reference to a function runs nothing and is kept nowhere, so it stays in the reader's sight: a statement
# of its own, a test, a comparison, an except clause's class, a raise, and a formatted value. A class's base is in
# sight only where `escapes` reads the class as one of CallTargets' exit_classes.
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


class ExitReading:
    """The codes one script's exit expressions give: each literal, each name a constant binds, read by
    ejryan89-skill-core's exit_constants through the module's imports and the modules `locate` finds, and what each
    function of the script's own a call names returns; each expression no such reading settles is recorded as unread,
    by its line and the expression as written."""

    def __init__(self, tree: ast.Module, locate: exit_constants.Locate, calls: CallTargets | None = None) -> None:
        self.tree = tree
        self.calls = calls or CallTargets(tree)
        self.aliases = self.calls.aliases
        self.constants = exit_constants.read(tree, self.aliases)
        self.locate = locate
        self.parents = {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        self.locals_of: dict[int, set[str]] = {}
        self.unread: dict[tuple[int, str], None] = {}
        self.returned: dict[int, list[int]] = {}
        self.passing: set[int] = set()  # each run_main whose exit `passed_on` leaves to its callers
        # As `read_units` reads them: the outermost function, lambda, or class that holds each node, by the node; the
        # codes each one's own raises and calls exit with, None for an unread one, and each of the others its calls
        # may run, with whether a value chooses it, each by the unit; and, as `unit_exits` reads it, the codes a call
        # of each unit exits with.
        self.units: dict[int, ast.AST] | None = None
        self.values: dict[int, ast.expr] = {}  # each value a module-level assignment binds, a unit of its own
        self.owners: dict[int, ast.AST] = {}  # the unit or the module-level value that holds each node
        self.direct: dict[int, list[int | None]] = {}
        self.calling: dict[int, list[tuple[ast.AST, bool]]] = {}
        self.exiting: dict[ast.AST, list[int | None]] = {}
        # As `read_units` reads them: each unit or module-level value a reference that leaves the reader's sight may
        # keep in the module's state, by the unit; whether such a reference may be an exit call or a name the scan
        # cannot place; and the nodes of the module's `if __name__ == "__main__":` blocks, which run only when the
        # module is the program, never when it is imported.
        self.stored: dict[int, ast.AST] = {}
        self.stores_exit = False
        self.main_nodes: set[int] = set()

    def in_class(self, node: ast.AST) -> bool:
        """Whether a class holds the node, at any depth: a function a class holds is a method, which no bare call of
        its name runs."""
        holder = self.parents.get(id(node))
        while holder is not None and not isinstance(holder, ast.ClassDef):
            holder = self.parents.get(id(holder))
        return holder is not None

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
        constant as sys.exit takes it, None 0, a bool its int, and anything else, a string among them, a message it
        prints and exits 1 for, as it does a message an f-string formats, a constant's values, with a sign before it
        or not, and the codes a function of the script's own returns, which a call of its name gives. Any other
        expression, such as another call, arithmetic, a subscript, or a starred argument, is unread, never no exit."""
        if (number := exit_constants.int_literal(node)) is not None:
            return [number]
        if isinstance(node, ast.JoinedStr):
            return [exit_calls.MESSAGE_CODE]
        if isinstance(node, ast.Constant):
            fixed = exit_calls.fixed_code(node)
            if fixed is not None:
                return [fixed]
            return [int(node.value)] if isinstance(node.value, bool) else [exit_calls.MESSAGE_CODE]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub | ast.UAdd) and dotted_root(node.operand):
            sign = -1 if isinstance(node.op, ast.USub) else 1
            return [sign * value for value in self.named(node.operand, node)]
        if isinstance(node, ast.Call):
            try:
                if functions := self.own_functions(node.func):
                    return [code for function in functions for code in self.returns(function)]
            except FollowedTooDeep:
                self.unread[(node.lineno, ast.unparse(node))] = None
                return []
            if self.passed_on(node):
                return []
        if dotted_root(node) is None:
            self.unread[(node.lineno, ast.unparse(node))] = None
            return []
        return self.named(node, node)

    def named(self, node: ast.expr, written: ast.expr) -> list[int]:
        """The values a dotted name's constant holds, or, for a name a function binds itself, a local or a parameter,
        which the constant reading does not settle, and for one no constant reading reaches, [] with `written`
        recorded as unread, never no exit."""
        root = dotted_root(node)
        if root is not None and self.is_local(root) and self.passed_on(node):
            return []
        values = (
            None if root is None or self.is_local(root) else exit_constants.resolve(node, self.constants, self.locate)
        )
        if values is None:
            self.unread[(written.lineno, ast.unparse(written))] = None
            return []
        return sorted(values)

    def passed_on(self, node: ast.expr) -> bool:
        """Whether an exit expression, in a module-level function named run_main, is a call of one of its parameters or
        a local that only such calls bind, as ejryan89-skill-core's console.run_main exits with what the function it
        runs returns: those codes are read where run_main, ejryan89-skill-core's or the script's own, is called, as
        `ran` reads them, never here."""
        holder = self.parents.get(id(node))
        while holder is not None and not isinstance(holder, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            holder = self.parents.get(id(holder))
        if not isinstance(holder, ast.FunctionDef | ast.AsyncFunctionDef) or holder.name != RUN_MAIN.rpartition(".")[2]:
            return False
        if not isinstance(self.parents.get(id(holder)), ast.Module):
            return False  # a method or a nested run_main is no function a call by its name reaches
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

    def own_runners(self, function: ast.expr) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
        """The script's own functions named run_main a call of `function` may run, as own_functions reads them."""
        try:
            return [each for each in self.own_functions(function) if each.name == RUN_MAIN.rpartition(".")[2]]
        except FollowedTooDeep:
            return []

    def runner_parameter(self, function: ast.expr) -> str | None:
        """The parameter that takes the function a call of the script's own run_main runs, once the exits are read:
        the first of a run_main whose exit `passed_on` left to its callers, "" when it has none; None when no such
        run_main passed one on, so the call is any other call."""
        for each in self.own_runners(function):
            if id(each) in self.passing:
                arguments = [*each.args.posonlyargs, *each.args.args]
                return arguments[0].arg if arguments else ""
        return None

    def made(self, function: ast.expr) -> list[int] | None:
        """The codes calling or raising one of CallTargets' exit_classes exits with when a super().__init__ call it
        makes or inherits chooses them, read as SystemExit's own arguments; None for any other function, and for
        such a class that takes SystemExit's arguments as its own."""
        exit_class = self.calls.exit_class(function)
        init = None if exit_class is None else self.calls.exit_inits[id(exit_class)]
        if init is None:
            return None
        system_exit = ast.Name(id=exit_calls.SYSTEM_EXIT, ctx=ast.Load())
        given = ast.copy_location(ast.Call(func=system_exit, args=init.args, keywords=init.keywords), init)
        return self.call(given, exit_calls.SYSTEM_EXIT)

    def ran(self, node: ast.Call, parameter: str) -> list[int]:
        """The codes a call of run_main exits with for the function it is given, first or by its parameter's
        keyword: what that function returns, when it is one of the script's own, or what a lambda's body gives, and
        otherwise unread, by its line and the function as written, or the call when no argument names one."""
        keyword = next((each.value for each in node.keywords if each.arg == parameter), None)
        given = node.args[0] if node.args else keyword
        if given is None:
            if node.keywords:
                self.unread[(node.lineno, ast.unparse(node))] = None
            return []
        if isinstance(given, ast.Lambda):
            return self.literal(given.body)
        try:
            functions = self.own_functions(given)
            if functions:
                return [code for function in functions for code in self.returns(function)]
        except FollowedTooDeep:
            pass
        self.unread[(node.lineno, ast.unparse(given))] = None
        return []

    def own_functions(self, function: ast.expr) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
        """The script's own functions a call of `function` may run: each one a name it may stand for, as CallTargets
        reads it, defines in the scope the name is read in, a class's methods only in the class's own body, where a
        bare call of the name reaches them; none where what it runs is a choice, as CallTargets' `chooses` reads it,
        so its code is unread."""
        if self.calls.chooses(function):
            return []
        return [
            each
            for form in self.calls.forms(function)
            for each in self.calls.defined(form)
            if isinstance(each, ast.FunctionDef | ast.AsyncFunctionDef)
        ]

    def returns(self, function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[int]:
        """The codes each value the function's own returns give, outside the functions, lambdas, and classes it
        defines; a call it is already following gives none, so a recursion ends."""
        if id(function) not in self.returned:
            self.returned[id(function)] = []
            with self.calls.deeper(self.returned, id(function)):
                pending: list[ast.AST] = [*function.body]
                found: list[int] = []
                while pending:
                    node = pending.pop()
                    if isinstance(node, ast.Return) and node.value is not None:
                        found += self.literal(node.value)
                    if not isinstance(node, exit_constants.SCOPE_NODES):
                        pending.extend(ast.iter_child_nodes(node))
                self.returned[id(function)] = sorted(set(found))  # once each, so calls do not multiply
        return self.returned[id(function)]

    def uncertain(self, node: ast.Raise | ast.Call, function: ast.expr) -> bool:
        """Whether which exit a raise or a call reaches, through a function its exit_name reads as one, depends on
        which of several bindings of a name it reads, as CallTargets' `chooses` reads it, or on the __init__ of a
        class an import names: if so it is recorded as unread, by its line and the function as written."""
        try:
            uncertain = self.calls.chooses(function) or self.calls.placement(function) == INITIALIZED_EXIT
        except FollowedTooDeep:
            uncertain = True
        if uncertain:
            self.unread[(node.lineno, ast.unparse(function))] = None
        return uncertain

    def call(self, node: ast.Call, function: str) -> list[int]:
        """The codes an exit call, `function` by its dotted name, exits with, read by exit_calls."""
        fixed = exit_calls.call_code(node, function)
        if fixed is not None:
            return [fixed]
        argument = exit_calls.exit_argument(node, function)
        return [] if argument is None else self.literal(argument)

    def reached(self, node: ast.Call) -> list[int]:
        """The codes a call exits with through each exit call it reaches by a form CallTargets reads, given the
        arguments a functools.partial gives ahead of its own, and through each function or class an import gives
        whose call may exit, as CallTargets' `placement` reads it; one a value chooses, one a name bound more than once
        may reach, as CallTargets' `chooses` reads it, a class an import names whose __init__ chooses its code, a
        function or a class whose call exits with a code its reading left unread, and a name the scan cannot place,
        which may be a function that exits with any code, are unread, by its line and the function as written."""
        codes: list[int] = []
        try:
            targets = self.calls.targets(node.func)
            chosen = self.calls.chooses(node.func)
        except FollowedTooDeep:
            self.unread[(node.lineno, ast.unparse(node.func))] = None
            return []
        for target in targets:
            function = self.calls.exit_name(target.callee)
            if function not in exit_calls.EXIT_CALLS:
                codes += self.imported(node, target, chosen)
                continue
            if target.chosen or chosen or self.calls.placement(target.callee) == INITIALIZED_EXIT:
                self.unread[(node.lineno, ast.unparse(node.func))] = None
                continue
            if (made := self.made(target.callee)) is not None:
                codes += made
                continue
            given = ast.Call(
                func=target.callee, args=[*target.args, *node.args], keywords=[*target.keywords, *node.keywords]
            )
            codes += self.call(ast.copy_location(given, node), function)
        return codes

    def imported(self, node: ast.Call, target: CallTarget, chosen: bool) -> list[int]:
        """The codes a call exits with through one function it may run that is no exit call: what `placement` reads
        an import as giving, EXITS with its codes, or UNPLACED, which may be a function that exits with any code; each
        unread, by the call's line and its function as written, where that code is or a value chooses the function."""
        placed = self.calls.placement(target.callee)
        codes = [None] if placed == UNPLACED else exited(placed)
        if not codes:
            return []
        if None in codes or chosen or target.chosen:
            self.unread[(node.lineno, ast.unparse(node.func))] = None
            if chosen or target.chosen:
                return []
        return [code for code in codes if code is not None]

    def node_exits(self, node: ast.Raise | ast.Call) -> list[int | None]:
        """The codes one raise or one call exits with, as exit_codes reads them, and None where one is unread."""
        kept, self.unread = self.unread, {}
        codes: list[int | None] = [*node_codes(self, node)]
        if self.unread:
            codes.append(None)
        self.unread = kept
        return codes

    def called_units(self, call: ast.Call) -> list[tuple[ast.AST, bool]]:
        """The units `read_units` reads that a call may run: the outermost function, lambda, or class holding each
        function or class of the script's own its function may stand for, as CallTargets reads it, with whether which
        one it runs is a choice, as CallTargets' `chooses` reads it, and each value `read_values` reads that it may
        stand for where no function or class of the script's own is, as a choice; none for a reading followed past the
        bound, whose call `node_exits` reads as unread."""
        units = self.read_units()
        try:
            chosen = self.calls.chooses(call.func)
            forms = self.calls.forms(call.func)
            found = [each for form in forms for each in self.calls.defined(form)]
            held = [form for form in forms if id(form) in self.values and not self.calls.defined(form)]
        except FollowedTooDeep:
            return []
        called = [(units.get(id(each), each), chosen) for each in found if isinstance(each, exit_constants.SCOPE_NODES)]
        return [*called, *((each, True) for each in held)]

    def read_units(self) -> dict[int, ast.AST]:
        """Read, once, each unit of the script: an outermost function, lambda, or class, whose nodes run only once it is
        called, but for its decorators and defaults, read with it, and each value the module's own code binds, as
        `read_values` reads it, which runs as the module is imported and holds what the names it binds stand for. A
        unit's own exits are each raise and call it holds, at any depth, as `node_exits` reads them, a call of each
        decorator that is no call included, since the decorator's call makes what the name binds; an exit call or a
        SystemExit subclass whose reference leaves the reader's sight in it, as escaping_references reads it, as unread;
        and, for a run_main whose exit `passed_on` leaves to its callers, an unread one. A unit's calls of the script's
        own functions and classes are each unit `called_units` reads, and each reference it holds to one, or to a
        module-level value, that leaves the reader's sight, is raised, or is what a value binds a name to, as `flows`
        reads it, read as `referenced` reads it, is a call of it a value chooses, since what is done with it may call or
        raise it: a value an attribute's or an item's assignment binds, as `K.f = three`, is one of the unit or the
        value its first name stands for. What a reference that leaves the reader's sight, as `leaves` reads it, stands
        for, outside an `if __name__ == "__main__":` block, what a decorator `standard_decorator` does not read is
        given, and an exit call or a name the scan cannot place that leaves, may be kept in the module's state, as
        `keep_stores` reads it."""
        if self.units is not None:
            return self.units
        units: dict[int, ast.AST] = {}
        held: list[tuple[ast.AST, ast.AST]] = []
        pending: list[tuple[ast.AST, ast.AST | None]] = [(child, None) for child in ast.iter_child_nodes(self.tree)]
        while pending:
            node, unit = pending.pop()
            if unit is None and isinstance(node, exit_constants.SCOPE_NODES):
                unit = node
                self.direct[id(unit)], self.calling[id(unit)] = [], []
            if unit is not None:
                units[id(node)] = unit
                held.append((node, unit))
            pending.extend((child, unit) for child in ast.iter_child_nodes(node))
        self.units = units
        self.owners = dict(units)
        attached, loose = self.read_values(held)
        for node, unit in held:
            self.read_node(node, unit)
        for node in loose:
            if self.leaves(node):
                self.store(self.referenced(node))
        for value, holders in attached:
            for holder in holders:
                self.calling[id(holder)].append((value, True))
        for node, exits, _ in escaping_references(self.tree, self.calls, self.parents):
            if exits and id(node) in self.owners:
                self.direct[id(self.owners[id(node)])].append(None)
            self.stores_exit = self.stores_exit or (exits and id(node) not in self.main_nodes)
        for each in self.passing:  # a module-level run_main, which is a unit of its own
            self.direct[each].append(None)
        self.keep_stores(units)
        return units

    def store(self, found: list[ast.AST] | None) -> None:
        """Record what a reference that leaves the reader's sight stands for, as `referenced` reads it, as what the
        module's state may keep; a reading followed past the bound may keep an exit."""
        if found is None:
            self.stores_exit = True
            return
        self.stored.update((id(each), each) for each in found)

    def keep_stores(self, units: dict[int, ast.AST]) -> None:
        """Make each module-level value that may hold a function, as `may_hold` reads it, and each outermost class a
        call, a value chooses, of each unit and value the module's state may keep, as `read_units` reads them, and an
        unread exit where an exit call or a name the scan cannot place may be kept, through one unit that stands for
        the state, so a module of many values and stores takes time in proportion to them."""
        if not self.stored and not self.stores_exit:
            return
        state = ast.Pass()
        self.direct[id(state)] = [None] if self.stores_exit else []
        self.calling[id(state)] = [(each, True) for each in self.stored.values()]
        classes = {id(unit): unit for unit in units.values() if isinstance(unit, ast.ClassDef)}
        for holder in [*(value for value in self.values.values() if may_hold(value)), *classes.values()]:
            self.calling[id(holder)].append((state, True))

    def read_values(
        self, held: list[tuple[ast.AST, ast.AST]]
    ) -> tuple[list[tuple[ast.expr, list[ast.AST]]], list[ast.Name | ast.Attribute]]:
        """Make each value the module's own code binds, outside its functions and classes, at any depth of its `if`,
        `try`, `with`, and loop statements, a unit of its own, its nodes but the units it holds added to `held`: the
        value of an assignment, an annotated or augmented one included, and of an assignment expression, and the call
        of a method of a name a statement of its own makes, as `TABLE.append(three)`. A unit a value holds, such as a
        lambda, is a call of it a value chooses, and a value another holds, as an assignment expression's, is a call
        of it. Give each value an assignment to an attribute or an item binds, an augmented assignment's, and a
        method's call with each unit or value the first name of its target, or of the method's object, stands for;
        and each reference the module's own code holds outside every value and unit, as `three` in `register('a',
        three)`, `setattr(K, 'f', three)`, or `for f in (three,):`, but in an `if __name__ == "__main__":` block,
        whose nodes `main_nodes` keeps."""
        roots: dict[int, list[ast.Name]] = {}  # the first names of what each value is added to, by the value
        loose: list[ast.Name | ast.Attribute] = []
        pending: list[tuple[ast.AST, ast.expr | None, bool]] = [(each, None, False) for each in self.tree.body]
        while pending:
            node, owner, main = pending.pop()
            if main:
                self.main_nodes.add(id(node))
            if isinstance(node, exit_constants.SCOPE_NODES):  # a unit of its own, called where a value holds it
                if owner is not None:
                    self.calling[id(owner)].append((node, True))
                continue
            for value, added in module_values(node):
                self.values[id(value)] = value
                self.direct[id(value)], self.calling[id(value)] = [], []
                roots[id(value)] = added
            if id(node) in self.values:
                if owner is not None:
                    self.calling[id(owner)].append((node, False))
                owner = self.values[id(node)]
            if owner is not None:
                self.owners[id(node)] = owner
                held.append((node, owner))
            elif not main and isinstance(node, ast.Name | ast.Attribute) and isinstance(node.ctx, ast.Load):
                loose.append(node)
            program = owner is None and runs_as_program(node)
            pending.extend(
                (each, owner, main or (program and isinstance(node, ast.If) and each in node.body))
                for each in ast.iter_child_nodes(node)
                if not isinstance(each, ast.expr_context)
            )
        attached: list[tuple[ast.expr, list[ast.AST]]] = []
        for key, added in roots.items():
            holders = [each for root in added for each in self.referenced(root) or []]
            if holders:
                attached.append((self.values[key], holders))
        return attached, loose

    def read_node(self, node: ast.AST, unit: ast.AST) -> None:
        """Read one node a unit holds into the unit's own exits and the units it may run, as `read_units` says."""
        calls: list[ast.Raise | ast.Call] = [node] if isinstance(node, ast.Raise | ast.Call) else []
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            calls += [
                ast.copy_location(ast.Call(func=each, args=[], keywords=[]), each)
                for each in node.decorator_list
                if not isinstance(each, ast.Call)
            ]
        for call in calls:
            self.direct[id(unit)] += self.node_exits(call)
            if isinstance(call, ast.Call):
                self.calling[id(unit)] += self.called_units(call)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) and not all(
            map(self.standard_decorator, node.decorator_list)
        ):
            definition = self.read_units().get(id(node), node)
            self.store([definition])  # a decorator is given the definition, to keep
            for holder in self.decorated_holders(node):
                if holder is not definition:
                    self.calling[id(holder)].append((definition, True))
        if not isinstance(node, ast.Name | ast.Attribute) or not isinstance(node.ctx, ast.Load):
            return
        leaves = self.leaves(node)
        if (id(unit) in self.values and self.flows(node, unit)) or self.kept_away(node, leaves):
            found = self.referenced(node)
            if found is None:
                self.direct[id(unit)].append(None)
            else:
                self.calling[id(unit)] += [(each, True) for each in found if each is not unit]
            if leaves:
                self.store(found)

    def decorated_holders(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> list[ast.AST]:
        """The units and module-level values an attribute decorator `standard_decorator` does not read may keep a
        definition in, as `handle` in `@handle.register` or `@handle.register(int)` after `@functools.singledispatch`
        binds it, where a call of the object runs what it keeps: what the first name of the decorator's dotted name
        stands for, as `referenced` reads it. A value already holds the state `keep_stores` reads, but a function, as
        here, does not, so its call is read as one of the definition, a value choosing it. A first name followed past
        the bound may stand for anything, so the module's state is read as keeping an exit."""
        found: list[ast.AST] = []
        for decorator in node.decorator_list:
            function = decorator.func if isinstance(decorator, ast.Call) else decorator
            root = dotted_root(function)
            if isinstance(function, ast.Attribute) and root is not None and not self.standard_decorator(decorator):
                held = self.referenced(root)
                self.stores_exit = self.stores_exit or held is None
                found += held or []
        return found

    def leaves(self, node: ast.Name | ast.Attribute) -> bool:
        """Whether a reference leaves the reader's sight, as `escapes` reads it, so what it stands for may be kept
        anywhere, the module's state among them: the object of an attribute or an item where that leaves, as `K` in
        `run(K.f)`, whose attribute may be what a store kept, but never where it is assigned to, as `K.f = three`;
        never as a decorator, which `read_node` reads as a call."""
        held: ast.expr = node
        while isinstance(holder := self.parents.get(id(held)), ast.Attribute | ast.Subscript) and holder.value is held:
            held = holder
        if isinstance(held, ast.Attribute | ast.Subscript) and not isinstance(held.ctx, ast.Load):
            return False  # what is assigned to, as `K.f = three` or `REG['a'] = three`, and not passed on
        if isinstance(holder, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) and held in holder.decorator_list:
            return False
        return escapes(held, self.parents, self.calls)

    def kept_away(self, node: ast.Name | ast.Attribute, leaves: bool) -> bool:
        """Whether what is done with a reference may call or raise what it stands for where the reader does not
        follow it: it leaves the reader's sight, as `leaves` reads it and the caller gives, is raised, or is the object
        of an attribute or a subscript, whose call or reference runs or passes on what the object holds, as `K.f()`
        runs what a class K binds to f; never an annotation, which runs nothing."""
        if annotates(node, self.parents):
            return False
        holder = self.parents.get(id(node))
        if isinstance(holder, ast.Attribute | ast.Subscript) and holder.value is node:
            return True
        return leaves or isinstance(holder, ast.Raise)

    def standard_decorator(self, decorator: ast.expr) -> bool:
        """Whether a decorator, or the function a decorator's call is, is a builtin, as `property`, or a name an
        import of Python's own modules gives, as `functools.cache`, neither of which keeps what it is given in the
        module's state; any other, the module's own function among them, may."""
        function = decorator.func if isinstance(decorator, ast.Call) else decorator
        root = dotted_root(function)
        key = None if root is None else self.calls.key(root)
        if root is None or (key is None and self.calls.names.stars):
            return False
        if key is None:
            return True
        targets = self.calls.imports[key]
        return (
            self.calls.kinds[key] == {IMPORT}
            and all(target and target.split(".")[0] in STANDARD_MODULES for target in targets)
            and self.calls.placement(function) == NO_EXIT
        )

    def flows(self, node: ast.AST, value: ast.AST) -> bool:
        """Whether a reference is what a module-level value binds a name to, read up through what passes it on: an
        if-expression's arm, an `or`, a starred item, an assignment expression's value, and a functools.partial's
        function. The module's reader follows such a name within the module, but a module that imports it does not,
        so what the name stands for is kept where its reader does not follow it."""
        held = node
        while held is not value:
            parent = self.parents.get(id(held))
            partial = isinstance(parent, ast.Call) and bool(parent.args) and parent.args[0] is held
            if (
                isinstance(parent, ast.BoolOp | ast.Starred)
                or (isinstance(parent, ast.IfExp) and parent.test is not held)
                or (isinstance(parent, ast.NamedExpr) and parent.value is held)
                or (
                    partial and isinstance(parent, ast.Call) and "functools.partial" in self.calls.resolved(parent.func)
                )
            ):
                held = parent
            else:
                return False
        return True

    def referenced(self, node: ast.expr) -> list[ast.AST] | None:
        """The units and module-level values a reference may stand for, through any form CallTargets reads: each
        function or class of the script's own, by the unit that holds it, and each value a module-level assignment
        binds; None for a reading followed past the bound."""
        units = self.read_units()
        try:
            forms = self.calls.forms(node)
            found = [each for form in forms for each in self.calls.defined(form)]
        except FollowedTooDeep:
            return None
        held = [units.get(id(each), each) for each in found if isinstance(each, exit_constants.SCOPE_NODES)]
        return [*held, *(form for form in forms if id(form) in self.values)]

    def unit_exits(self, node: ast.AST) -> list[int | None]:
        """The codes a call of a function or a class of the script's own exits with, None for an unread one: those of
        the outermost function, lambda, or class that holds it, itself included, and of each unit its calls may run,
        at any remove, as `read_units` reads them, each cycle of calls read whole, as `components` finds it, so each
        unit is read once; a unit a value chooses gives an unread code where it exits at all."""
        units = self.read_units()
        start = units.get(id(node), node)
        if start not in self.exiting:
            for cycle in components(
                start, lambda unit: [each for each, _ in self.calling[id(unit)]], lambda unit: unit in self.exiting
            ):
                found = dict.fromkeys(code for unit in cycle for code in self.direct[id(unit)])
                within = False
                for unit in cycle:
                    for each, chosen in self.calling[id(unit)]:
                        if each in cycle:
                            within = within or chosen
                            continue
                        codes = self.exiting[each]
                        found.update(dict.fromkeys([None] if chosen and codes else codes))
                if within and found:
                    found[None] = None
                for unit in cycle:
                    self.exiting[unit] = list(found)
        return self.exiting[start]

    def value_exits(self, node: ast.expr) -> bool:
        """Whether a value a module-level assignment binds may exit, be an exit, or hold one: whether, as a unit
        `read_units` reads, its call of a unit, its raise or call, an exit call it keeps, or a function, a class, or
        another such value whose call may exit that it holds, may exit, as `unit_exits` reads it."""
        self.read_units()
        return id(node) in self.values and bool(self.unit_exits(node))


def may_hold(value: ast.expr) -> bool:
    """Whether a value a module-level assignment binds may be an object a store keeps a function in: any but a
    constant, a negative number, or a formatted string, which hold none, a name or an attribute, which stands for
    another object, read as its own, and a lambda, a unit of its own."""
    if isinstance(value, ast.Constant | ast.JoinedStr | ast.Name | ast.Attribute | ast.Lambda):
        return False
    return exit_constants.int_literal(value) is None


def runs_as_program(node: ast.AST) -> bool:
    """Whether a statement is `if __name__ == "__main__":`, whose body runs only when the module is the program."""
    test = node.test if isinstance(node, ast.If) else None
    if not isinstance(test, ast.Compare) or len(test.ops) != 1 or not isinstance(test.ops[0], ast.Eq):
        return False
    sides = [test.left, *test.comparators]
    names = [side.id for side in sides if isinstance(side, ast.Name)]
    texts = [side.value for side in sides if isinstance(side, ast.Constant)]
    return names == ["__name__"] and texts == ["__main__"]


def module_values(node: ast.AST) -> list[tuple[ast.expr, list[ast.Name]]]:
    """Each value a node of a module's own code binds, as ExitReading's `read_values` reads it, with the first names
    of what it is added to, where it is added to something rather than bound to a name alone: an attribute's, an
    item's, or an augmented assignment's target's, or the object of a method a statement of its own calls."""
    if isinstance(node, ast.Assign | ast.AnnAssign | ast.AugAssign) and node.value is not None:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        added = [each for each in targets if isinstance(node, ast.AugAssign) or not isinstance(each, ast.Name)]
        roots = [item_root(each) for each in added]
        return [(node.value, [each for each in roots if each is not None])]
    if isinstance(node, ast.NamedExpr):
        return [(node.value, [])]
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Attribute):
        root = item_root(node.value.func.value)
        return [(node.value, [] if root is None else [root])]
    return []


def item_root(node: ast.expr) -> ast.Name | None:
    """The name an expression of attributes and items starts at, as `TABLE` for `TABLE['a'].f`, or None for any
    other."""
    while isinstance(node, ast.Attribute | ast.Subscript | ast.Starred):
        node = node.value
    return node if isinstance(node, ast.Name) else None


def dotted_root(node: ast.expr) -> ast.Name | None:
    """The name a dotted name starts at, or None for any other expression: only a dotted name names a constant."""
    while isinstance(node, ast.Attribute):
        node = node.value
    return node if isinstance(node, ast.Name) else None


def exit_codes(
    tree: ast.Module, locate: exit_constants.Locate = no_modules, calls: CallTargets | None = None
) -> tuple[set[int], list[tuple[int, str]]]:
    """The literal codes a script exits with, and each exit whose code is an expression it cannot settle, by its line
    and the expression as written: what an exit call or SystemExit takes, and what a function returns where an exit
    call, SystemExit, or run_main reaches it, read by ejryan89-skill-core's exit_calls as validation's exit tables read
    it: no code, or a SystemExit raised as the class, exits 0, a message exits 1, a call Python refuses for its
    arguments, such as `sys.exit(code=4)`, exits 1, and otherwise a number, a name a constant binds, or a call of the
    script's own function, as ExitReading.literal reads it, with a constant read by ejryan89-skill-core's exit_constants
    as validation's exit tables read it: an int literal, negative or not, bound at the module's top or in a module-level
    block, annotated or not, or one an import names in a module `locate` finds. An expression no such reading settles is
    unread, never a code the script does not exit with, and so is a name a function binds itself, a local or a
    parameter, which no constant reading settles. A call is an exit call by the dotted name the module's imports
    resolve it to, so `from sys import exit as leave` is one and a method such as `smtp.quit()` or `parser.exit()` is
    not, and `builtins.SystemExit` is SystemExit, or by a form CallTargets reads, such as a name bound to it, a getattr,
    or a functools.partial; a call whose function a value chooses, as python_names' chosen_callee reads it, may be one,
    so it is unread, by its line and the function as written, and so is one CallTargets reads as choosing an exit call,
    such as a name its scope binds more than once, `exit`, `quit`, or SystemExit a module or a class body binds by
    anything but an import of an exit call, which a call there may read as the builtin before the binding runs, or a
    name a star import may bind too. A call of a name a parameter or another binding the reader does not follow gives,
    named as an exit call or its module, as `def stop(exit)` calling `exit(3)` or `def stop(sys)` calling `sys.exit(3)`,
    may be one, so it is unread, and a call of any other parameter is no exit. A class of the script's own that only
    subclasses SystemExit, as CallTargets' exit_classes reads it, is SystemExit, and so is one an import names, a star
    import included, from a module the CallTargets' class locator reads that only subclasses SystemExit there; a raise
    of a class an import names that the locator cannot place, such as one from a module outside the scan, or one whose
    own code the reader cannot settle, is unread, by its line and the class as written, and so is a raise of a class
    below one, or of a name bound to what one makes, as `err = Usage(3)` before `raise err`; a class from the standard
    library is no exit. A call of a function or a class an import names, from a module the class locator reads, exits
    with the codes a call of it exits with there, as ExitReading's `unit_exits` reads them, each unread where the
    module's reading of it is, as a code its parameter gives, and a raise of such a class exits as its call does; a
    reference to one kept where the reader does not follow it, as `atexit.register(fail)`, is unread, and so is an
    attribute of an exit call, as `sys.exit.__call__`, whatever is done with it, since what it runs is read nowhere.
    Within such a module, a function that passes on, returns, raises, or keeps one of the module's own functions or
    classes whose call exits, or a value a module-level assignment binds that may exit or holds an exit, as
    `run(three)`, `return three`, `[three]`, or `raise ERR` after `ERR = SystemExit(3)`, may run it, so its call is
    unread; so is a call of such a value, or an item of one, an import gives. Such a value is any the module's own code
    binds, at any depth of its `if`, `try`, and `with` statements: a name bound to such a function or class, as `go =
    three`, `go = three if quiet else ok`, or `F = functools.partial(three)`, and what an item's assignment, an
    augmented assignment, or a method a statement of its own calls adds to a value, as `TABLE['a'] = three`, `TABLE +=
    [three]`, or `TABLE.append(three)`; an annotation runs nothing, so a name in one is no reference. A reference
    anywhere in such a module that leaves the reader's sight, a function's body, a decorator of anything but a builtin
    or a name Python's own modules give, as `@register`, a module-level call, as `register('a', three)` or `setattr(K,
    'f', three)`, and a loop's iterable among them, may keep what it stands for in the module's state, so a call of each
    module-level class, of each module-level value that may hold a function, as `REG = {}`, and of the function an
    attribute decorator's first name stands for, as `handle` in `@handle.register`, may run it, and is unread where it
    may exit, or where such a reference may be an exit call or a name the scan cannot place; a module-level `if __name__
    == "__main__":` block runs only when the module is the program, so a reference in it keeps nothing an importer
    reads. A call of a name an import gives that the locator cannot place, such as a function from a module outside the
    scan, which may exit with any code, is unread, by its line and the function as written, and so is the call that
    makes an instance of a class the locator cannot place, wherever the instance goes, a function's return, an
    attribute, or a container among them; a reference to such a name kept where the reader does not follow it, as
    `run(yaml.safe_load)`, `s.err = yaml.ERR`, or `return yaml.ERR`, is unread too, but an exit call's code, which the
    exit reader reads, and a class's base, whose class is read as unplaced. A call of run_main, ejryan89-skill-core's or
    the script's own, a module-level function, exits with what the function it is given returns. Stated limits: an exit
    reached through a module object, or through text exec or eval runs, as escaping_references states, is not read; a
    SystemExit, or a subclass of one, whose code is set after it is made, as `e = SystemExit(); e.code = 3; raise e` or
    `setattr(self, 'code', 3)` in its __init__, is read as the code it was made with; a cycle of bindings or choices,
    which CallTargets' `whole` reads whole, is read one pass round where it runs through an attribute or a
    functools.partial, as `node = node.parent` holds `node.parent` but not `node.parent.parent`; console.run_main called
    through its module, as `console.run_main(main)`, reads what `main` returns but not run_main's own 1 and 130, which
    python_facts adds only for a run_main imported by name; a call of a name before its function's own binding of it
    runs is read through that binding, though Python raises UnboundLocalError there; a star import is read as binding
    every name its module binds, though Python binds only those `__all__` lists or, without one, those without a leading
    underscore; a builtin rebound through the builtins module, as `builtins.exit = print`, is read as the builtin; an
    exit a module runs when it is imported is read in that module, not in each script that imports it; an attribute a
    store sets on a module-level function, as `setattr(go, 'f', three)`, is not read, as a store keeps only a
    module-level class or value, or a unit an attribute decorator's first name stands for, as `handle` in
    `@handle.register`, so what a method call that is no decorator stores in such a function, as
    `handle.register(int)(three)` or `handle.register(int, three)` in a function's body, and a decorator whose object an
    item gives, as `@REGS[0].register`, are not read either; and a module's own function stored through the module's
    namespace, as `globals()['f'] = three`, `vars()['f'] = three`, or `sys.modules[__name__].f = three`, then called by
    that name, is not read. A module of a cycle of imports reads each module of its cycle as withheld, holding UNPLACED
    by every name, as read_modules reads a cycle, so a class it names from one, and a class below that, is unread, a
    module named as one of Python's own among them. A module below a folder named as one of Python's own, as
    `os/path.py`, or a module so named, as `os.py`, is read as the scan's, though Python finds its own `os`, which it
    imports before the script runs, or a package of its own, as `json`, where the folder holds no `__init__.py`, first.
    A compiled module beside a script named as one of Python's own, as `json.pyc` or an extension module, is read as
    Python's own. An attribute of a package naming a module below it is read as that module, though Python binds it only
    once something imports it. A call of a function or a class a module the locator reads holds exits with every code
    its body may exit with, a nested function's and a method's among them, whether or not the call reaches that exit. A
    name an import gives that one module binds to a SystemExit subclass and another to a function or a class whose call
    exits, as two star imports may, is read as the subclass, so the function's codes are not read."""
    reading = ExitReading(tree, locate, calls)
    codes: set[int] = set()
    runners: list[ast.Call] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and reading.own_runners(node.func):
            runners.append(node)  # read once every exit is, so passed_on has found each run_main that passes one on
        elif isinstance(node, ast.Raise | ast.Call):
            codes.update(node_codes(reading, node))
    for node in runners:
        parameter = reading.runner_parameter(node.func)
        codes.update(reading.reached(node) if parameter is None else reading.ran(node, parameter))
    for node, exits, _ in escaping_references(tree, reading.calls, reading.parents):
        if exits:
            reading.unread[(node.lineno, ast.unparse(node))] = None
    return codes, list(reading.unread)


def node_codes(reading: ExitReading, node: ast.Raise | ast.Call) -> list[int]:
    """The codes one raise or one call exits with, as exit_codes reads them."""
    if isinstance(node, ast.Raise):
        if node.exc is None:
            return []
        raised = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
        if reading.calls.raises_unplaced(raised) or reading.calls.given_exit(raised) or reading.calls.star_exit(raised):
            # A class an import names that the scan cannot place may subclass SystemExit, with any code, and so may
            # one a parameter is given, or SystemExit's name a star import may bind.
            reading.unread[(node.lineno, ast.unparse(raised))] = None
            return []
        if isinstance(node.exc, ast.Call):
            return []  # a raise of a call exits as the call does, which is read as a call
        if exited(reading.calls.placement(node.exc)) is not None:
            # A raise of a class makes it, so a class an import gives whose call may exit exits as its call does.
            return reading.reached(ast.copy_location(ast.Call(func=node.exc, args=[], keywords=[]), node))
        if reading.calls.exit_name(node.exc) != exit_calls.SYSTEM_EXIT:
            return []
        if reading.uncertain(node, node.exc):
            return []
        made = reading.made(node.exc)
        return [exit_calls.NO_CODE] if made is None else made
    if chosen_callee(node.func) and may_name_exit(node.func):
        # A function a value chooses may be an exit call, whose code is then unread.
        reading.unread[(node.lineno, ast.unparse(node.func))] = None
        return []
    if reading.calls.given_exit(node.func) or reading.calls.star_exit(node.func):
        # A parameter or a loop target named as an exit call may be given one, whose code is then unread, and a star
        # import may bind an exit call's builtin name to anything.
        reading.unread[(node.lineno, ast.unparse(node.func))] = None
        return []
    if RUN_MAIN in reading.calls.resolved(node.func):
        return [] if reading.uncertain(node, node.func) else reading.ran(node, "main")  # console.run_main's one
    function = reading.calls.exit_name(node.func)
    if function not in exit_calls.EXIT_CALLS:
        return reading.reached(node)
    if reading.uncertain(node, node.func):
        return []
    made = reading.made(node.func)
    return reading.call(node, function) if made is None else made


def may_name_exit(function: ast.expr) -> bool:
    """Whether a function a value chooses may be an exit call: any but an attribute by a name no exit call has, such
    as `(piece := read()).endswith`, which is the chosen object's method."""
    return not isinstance(function, ast.Attribute) or function.attr in EXIT_CALL_NAMES


def escaping_references(
    tree: ast.Module, calls: CallTargets, parents: dict[int, ast.AST]
) -> Iterator[tuple[ast.expr, bool, bool]]:
    """Each reference to an exit call or a print, through any form CallTargets reads, that leaves the reader's
    sight, as `escapes` reads it, with whether it may be an exit call and whether it may be a print: what is done
    with it may run it anywhere, so an exit's code is unread and a print may be any call. A reference to one of the
    script's own classes that subclass SystemExit, as CallTargets' exit_classes reads them, is one to an exit call, and
    so is one to a function or a class an import gives whose call may exit, as CallTargets' `placement` reads it, and
    one to a name the scan cannot place, which may be either, but where `followed_where_it_goes` reads it. An
    attribute of an exit call, as `sys.exit.__call__`, leaves the reader's sight wherever it is.
    Stated limits: a reference the script reaches through a module object rather than a name or an attribute, such
    as `importlib.import_module('sys').exit`, `__import__('sys').exit`, `sys.modules['sys'].exit`,
    `vars(sys)['exit']`, `sys.__dict__['exit']`, `__builtins__.exit`, `operator.attrgetter('exit')(sys)`, or
    `operator.methodcaller('exit', 3)(sys)`, or through text exec or eval runs, is no reference, so it is read as
    neither. An attribute of one of those classes or functions, such as a classmethod that makes or raises it, leaves
    the reader's sight wherever it is, since what it makes, raises, or runs is read nowhere."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Name | ast.Attribute) or not isinstance(node.ctx, ast.Load):
            continue
        holder = parents.get(id(node))
        attribute = isinstance(holder, ast.Attribute) and holder.value is node
        if attribute and (calls.exit_class(node) is not None or calls.exits_when_called(node)):
            yield node, True, False  # what its attribute makes, raises, or runs is read nowhere
            continue
        if not (last_name(node) in REFERENCE_NAMES or calls.follows(node)) and (
            attribute or calls.placement(node) != UNPLACED
        ):
            continue  # what holds an attribute is read only where it may be an exit call, a print, or a form followed
        try:
            targets = calls.targets(node)
            names = {calls.exit_name(each.callee) for each in targets}
            placed = [calls.placement(each.callee) for each in targets]
            exits = any(name in exit_calls.EXIT_CALLS for name in names) or any(
                exited(status) is not None for status in placed
            )
            unplaced = UNPLACED in placed
            prints = bool(names & PRINT_REFERENCES)
        except FollowedTooDeep:
            exits = unplaced = prints = True  # a reference followed past the bound may be either
        if attribute:
            if exits:
                yield node, True, False  # an exit call's attribute, as `sys.exit.__call__`, is read nowhere
            continue  # an attribute of a name the scan cannot place, such as a module's, is read as its own reference
        unplaced = unplaced and not followed_where_it_goes(node, parents, calls)
        if (exits or unplaced or prints) and escapes(node, parents, calls):
            yield node, exits or unplaced, prints


def followed_where_it_goes(node: ast.expr, parents: dict[int, ast.AST], calls: CallTargets) -> bool:
    """Whether the reader follows a reference where `escapes` reads it as leaving: a base of a class, which CallTargets
    reads as unplaced where the base is, so a call or a raise of the class is unread, and an exit call's argument,
    whose code the exit reader reads, and which the exit call runs nothing of."""
    parent = parents.get(id(node))
    if isinstance(parent, ast.ClassDef):
        return any(base is node for base in parent.bases)
    if isinstance(parent, ast.keyword):
        parent = parents.get(id(parent))
    return (
        isinstance(parent, ast.Call)
        and parent.func is not node
        and calls.exit_name(parent.func) in exit_calls.EXIT_CALLS
    )


def escapes(node: ast.expr, parents: dict[int, ast.AST], calls: CallTargets) -> bool:
    """Whether what is done with a reference to a function leaves the reader's sight, read up through the
    expressions that pass it on: an if-expression's arm, an `or`, a starred item, a subscript, and a
    functools.partial's function, each read further, and an assignment expression's value, read further unless a
    display holds the reference. It stays in sight as a call's function, which the exit and print readers read, as
    the whole value an assignment outside a class body binds to names, which CallTargets follows, as a function a
    call compares, such as isinstance's or pytest.raises' class, as a base of one of CallTargets' exit_classes,
    whose calls and raises the exit reader reads as SystemExit's, and where it runs nothing and is kept nowhere: a
    statement of its own, a test, a comparison, an except clause's class, a raise, and a formatted value. Anywhere
    else, such as a call's argument, a default, a return, a loop, an assignment to anything but names, a class
    body's name, which becomes the class's attribute, an element of a display an assignment binds, a decorator, or
    a base of any other class, it leaves. An annotation names a type and runs nothing, so one stays in sight."""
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
        elif isinstance(parent, ast.ClassDef):
            return not (any(base is held for base in parent.bases) and id(parent) in calls.exit_classes)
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
    text: str, locate: exit_constants.Locate = no_modules, classes: ClassLocate = no_classes
) -> ScriptFacts:
    """What a Python script prints and exits with, following an exit code an import names into each module `locate`
    finds, and a class an import names into each module `classes` finds."""
    tree = python_reader.parse(text)
    facts = ScriptFacts()
    docstrings = docstring_ids(tree)
    parents = {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    calls = CallTargets(tree, classes)
    for reference, _, prints in escaping_references(tree, calls, parents):
        if prints:
            calls.prints_escape = True
            calls.printing_attributes |= kept_names(reference, parents)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            string_facts(facts, node, node.value, parents, calls)
        elif isinstance(node, ast.Constant) and isinstance(node.value, bytes):
            string_facts(facts, node, node.value.decode("latin-1"), parents, calls)
    codes, facts.unread = exit_codes(tree, locate, calls)
    facts.codes |= codes
    names = {
        alias.name for node in ast.walk(tree) if isinstance(node, ast.Import | ast.ImportFrom) for alias in node.names
    }
    if "run_main" in names:
        facts.words.add("FAILED")
        facts.codes |= RUN_MAIN_CODES
    if "argparse" in names:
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
    settles the code."""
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
        ending = statement.rstrip()
        # A backtick or a pipe carries the statement on; `||` and `&&` end a pipeline, so what follows starts one.
        continued = ending.endswith("`") or (ending.endswith("|") and not ending.endswith("||"))
    return facts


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
    line its command starts on; and the code each exit command names, or, for one given anything but ASCII digits
    within the digit limit, an unread exit by its line and its word, each wherever a command runs, in a substitution,
    past a wrapper, and in the script eval, a shell's -c, or a trap's action runs. Raises BashSyntaxError where the
    grammar refuses the script."""
    facts = ScriptFacts()
    for command in bash_syntax.every_command(text):
        if isinstance(command, bash_syntax.FunctionDefinition):
            facts.words.update(ANY_STATUS_WORD.findall(command.name or ""))
            continue
        for word in bash_syntax.expanded_words(command):
            facts.words.update(ANY_STATUS_WORD.findall(bash_syntax.word_text(word)))
        for document in bash_syntax.here_documents(command):
            facts.words.update(ANY_STATUS_WORD.findall(document.body))
    for line, words in bash_programs(text):
        if command_wrappers.bash_program(words[0]) in BASH_PRINTS:
            printed = [PRINTED_STATUS.match(word) for word in dropwhile(PRINT_OPTION.fullmatch, words[1:])][:1]
            if printed and printed[0]:
                facts.lines.setdefault(printed[0].group(1), line)
        # A code past the digit limit, in digits other than ASCII, or given what only running settles is unread.
        elif words[0] == "exit" and len(words) > 1:
            if (code := whole_number.parse(words[1])) is None:
                facts.unread.append((line, words[1]))
            else:
                facts.codes.add(code)
    return facts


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
    classes: ClassLocate = no_classes,
) -> ScriptFacts:
    """What a script prints and exits with, from its text, which the caller read or `require_text` reads, a Python
    script's exit codes followed into each module `locate` finds, and a class an import names into each module
    `classes` finds. One that is not UTF-8 text, not valid Python or
    Python nested deeper than python_reader follows, or Bash the grammar refuses, fails: what it prints cannot be
    measured, and reading it as printing nothing would compare the Markdown with less than the skill runs."""
    if text is None:
        text = require_text(path)
    if path.suffix.casefold() != ".py":
        try:
            return shell_facts(text, path.suffix)
        except BashSyntaxError as exc:
            raise InputError(f"cannot read {posix(path)}: not Bash the grammar reads ({exc})") from exc
    try:
        return python_facts(text, locate, classes)
    except python_reader.CONTENT_ERRORS as exc:
        raise InputError(f"cannot read {posix(path)}: {python_refusal(exc)}") from exc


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


def module_path[T](path: Path, folders: list[Path], modules: dict[Path, T], dotted: str) -> Path | None:
    """The path of the module a script at `path` imports by its dotted name, as Python finds it from the script's
    own folder and then from `folders`, among `modules`, or None for one not among them."""
    relative = Path(*dotted.split("."))
    for folder in (path.parent, *folders):
        for candidate in (folder / relative.with_suffix(".py"), folder / relative / "__init__.py"):
            if opened_path(candidate) in modules:
                return opened_path(candidate)
    return None


# A module the class locator reads, or the modules below a dotted name as module_path finds them from a folder, as one
# node of the import graph, so the modules that each import one package join its modules through it once.
type ImportNode = Path | tuple[Path, str]


@dataclass
class ClassReads:
    """What class_locator has read, shared by every script of one scan, over the scan's one set of trees and folders:
    each module's names, by its path; the nodes each module may import, as `imported_modules` reads them; what
    module_path finds by each folder a script is in and each dotted name; each tree's path below a folder that holds a
    tree, with the dotted name of what it is below that folder, by each leading part of that name; the modules below
    each dotted name module_path finds from each folder, and those of them `read_modules` has finished; `packages`,
    what `status_lines` lists beside each script that is not a file, each a folder a package of its name may be; and
    `constants`, each module's constants, by its path, through which a module's function's exit code is read."""

    found: dict[Path, dict[str, str]] = field(default_factory=dict)
    imports: dict[Path, frozenset[ImportNode]] = field(default_factory=dict)
    paths: dict[tuple[Path, str], Path | None] = field(default_factory=dict)
    under: dict[str, list[tuple[Path, tuple[str, ...]]]] | None = None
    below: dict[tuple[Path, str], frozenset[Path]] = field(default_factory=dict)
    finished: set[tuple[Path, str]] = field(default_factory=set)
    packages: frozenset[Path] = frozenset()
    constants: dict[Path, exit_constants.ModuleConstants] = field(default_factory=dict)


def located(
    path: Path, folders: list[Path], trees: dict[Path, ast.Module], reads: ClassReads, dotted: str
) -> Path | None:
    """What module_path finds for a script at `path` by a dotted name, read once a folder and name a scan."""
    key = (path.parent, dotted)
    if key not in reads.paths:
        reads.paths[key] = module_path(path, folders, trees, dotted)
    return reads.paths[key]


def unfound(path: Path, folders: list[Path], reads: ClassReads, dotted: str) -> dict[str, str] | None:
    """What a module module_path does not find holds: UNPLACED by every name when its first part is named as one of
    Python's own and a folder module_path searches holds something of that name the scan does not read, such as a
    package, which Python finds before its own module; otherwise nothing, read as not found."""
    first = dotted.partition(".")[0]
    if first in STANDARD_MODULES and any(folder / first in reads.packages for folder in (path.parent, *folders)):
        return {STAR: UNPLACED}
    return None


def class_locator(path: Path, folders: list[Path], trees: dict[Path, ast.Module], reads: ClassReads) -> ClassLocate:
    """Find what each module-level name of a module a script at `path` imports is, as CallTargets' module_names
    reads it, among the scripts the audit read, found as module_locator finds a module, read as `read_modules` reads
    it and kept in `reads` for every script, so each module is read once a scan and reads the same whichever script
    the scan reads first; one it does not find is read as `unfound` reads it."""

    def locate(dotted: str) -> dict[str, str] | None:
        found = located(path, folders, trees, reads, dotted)
        if found is None:
            return unfound(path, folders, reads, dotted)
        if found not in reads.found:
            read_modules(found, folders, trees, reads)
        return reads.found[found]

    return locate


def import_edges(
    node: ImportNode, folders: list[Path], trees: dict[Path, ast.Module], reads: ClassReads
) -> frozenset[ImportNode]:
    """The nodes the import graph leads to from one: what a module may import, or the modules below a dotted name."""
    return reads.below[node] if isinstance(node, tuple) else imported_modules(node, folders, trees, reads)


def components[N: Hashable](
    start: N, edges: Callable[[N], Iterable[N]], done: Callable[[N], bool]
) -> Iterator[frozenset[N]]:
    """Each strongly connected component of the graph `edges` gives, reached from `start` through nodes `done` does not
    hold, each after every component it leads to, by Tarjan's reading with a stack of its own, so a chain of any length
    takes no recursion. The caller reads each component before the next is found, so a node of one it has read is
    `done`."""
    number: dict[N, int] = {start: 0}
    low: dict[N, int] = {start: 0}
    stack: list[N] = [start]
    place: dict[N, int] = {start: 0}  # each node on the stack, whose component is not yet whole, by its place there
    walk: list[tuple[N, Iterator[N]]] = [(start, iter(edges(start)))]
    while walk:
        node, following = walk[-1]
        for each in following:
            if done(each):
                continue
            if each not in number:
                number[each] = low[each] = len(number)
                place[each] = len(stack)
                stack.append(each)
                walk.append((each, iter(edges(each))))
                break
            if each in place:
                low[node] = min(low[node], number[each])
        else:
            walk.pop()
            if walk:
                low[walk[-1][0]] = min(low[walk[-1][0]], low[node])
            if low[node] == number[node]:  # the first node of its component the walk met: the component is whole
                cycle = frozenset(stack[place[node] :])
                del stack[place[node] :]
                for member in cycle:
                    del place[member]
                yield cycle


def read_modules(start: Path, folders: list[Path], trees: dict[Path, ast.Module], reads: ClassReads) -> None:
    """Read and keep the names of a module and of each module it may import, at any remove, as `imported_modules`
    reads them, that `reads` does not yet hold. Each cycle of imports, as `components` finds it, is finished after
    every module it imports from outside it; each module of a cycle, or a module alone, is then read once, with each
    module of its cycle, itself included, and each module it was not read as importing as withheld, holding UNPLACED
    by every name, as `kept_locator` reads it, and every other module it imports, directly or below a name it
    imports, as kept."""

    def done(each: ImportNode) -> bool:
        return each in reads.finished if isinstance(each, tuple) else each in reads.found

    def edges(each: ImportNode) -> frozenset[ImportNode]:
        return import_edges(each, folders, trees, reads)

    first: ImportNode = start
    for cycle in components(first, edges, done):
        read_cycle(cycle, folders, trees, reads)


def read_cycle(
    cycle: frozenset[ImportNode], folders: list[Path], trees: dict[Path, ast.Module], reads: ClassReads
) -> None:
    """Read and keep each module of a whole cycle of the import graph, each module it imports from outside the cycle,
    directly or below a name, kept already, and mark each name's modules of the cycle finished."""
    for member in cycle:
        if isinstance(member, tuple):
            reads.finished.add(member)
            continue
        imports = reads.imports[member]
        direct = frozenset(each for each in imports if not isinstance(each, tuple))
        through = [reads.below[each] for each in imports if isinstance(each, tuple)]

        def kept(found: Path, direct: frozenset[ImportNode] = direct, through: list[frozenset[Path]] = through) -> bool:
            return found not in cycle and (found in direct or any(found in below for below in through))

        locate = kept_locator(member, folders, trees, reads, kept)
        constants = module_locator(member, folders, reads.constants)
        reads.found[member] = CallTargets(trees[member], locate).module_names(constants)


def kept_locator(
    path: Path, folders: list[Path], trees: dict[Path, ast.Module], reads: ClassReads, kept: Callable[[Path], bool]
) -> ClassLocate:
    """Find, for a module `read_modules` reads, what each module it asks for holds, as class_locator does, among the
    modules `kept` keeps alone, which `reads` already holds: any other module the scan finds, one of its own cycle of
    imports among them, holds UNPLACED by every name and through a star import, and one it does not find is read as
    `unfound` reads it."""

    def locate(dotted: str) -> dict[str, str] | None:
        found = located(path, folders, trees, reads, dotted)
        if found is None:
            return unfound(path, folders, reads, dotted)
        return reads.found[found] if kept(found) else {STAR: UNPLACED}

    return locate


def imported_modules(
    module: Path, folders: list[Path], trees: dict[Path, ast.Module], reads: ClassReads
) -> frozenset[ImportNode]:
    """Each node of the import graph CallTargets reading the module at `module` may ask its class locator for, kept in
    `reads`: for each dotted name an absolute import names or binds, anywhere in the module, a module a star import
    names among them, the module each of its leading parts names, as module_path finds it, and the modules below the
    whole name, at any remove, as one node of the folder the module is in and that name, since an attribute of what an
    import binds, as `errs.sub.Usage`, may name a module below it. A module below the name is one of `trees` below a
    folder that holds one of `trees`, as the folders module_path searches each hold the module it is asked from or one
    of ejryan89-skill-core's, whose dotted name below that folder starts with the whole name, as module_path finds it
    from the module's folder, read once a folder and name a scan."""
    if module in reads.imports:
        return reads.imports[module]
    if reads.under is None:
        reads.under = {}
        holding = {each.parent for each in trees}
        for each in trees:
            steps = (each.parent if each.name == "__init__.py" else each.with_suffix("")).parts
            for index in range(len(steps) - 2):
                if Path(*steps[: index + 1]) in holding:
                    below = steps[index + 1 :]
                    for cut in range(1, len(below)):
                        reads.under.setdefault(".".join(below[:cut]), []).append((each, below[cut:]))
    found: set[ImportNode] = set()
    for statement in module_imports(trees[module]):
        for dotted in {statement.module, *(target.removesuffix(".*") for _, target in statement.bindings)}:
            parts = dotted.split(".")
            leading = (
                located(module, folders, trees, reads, ".".join(parts[:index])) for index in range(1, len(parts) + 1)
            )
            found.update(each for each in leading if each)
            key = (module.parent, dotted)
            if key not in reads.below:
                names = (".".join((dotted, *below)) for _, below in reads.under.get(dotted, []))
                reads.below[key] = frozenset(
                    each for each in (located(module, folders, trees, reads, name) for name in names) if each
                )
            if reads.below[key]:
                found.add(key)
    reads.imports[module] = frozenset(found)
    return reads.imports[module]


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
    the stat's OSError rather than passing to the folder above."""
    return next((parent for parent in opened_path(folder).parents if is_there(parent / ".git")), None)


def is_script_name(path: Path) -> bool:
    """Whether a listed name is a script whose output the audit compares: not a regression suite, no skill's output."""
    return path.suffix.casefold() in STATUS_SCRIPT_SUFFIXES and not is_suite_name(path.name)


def skill_scripts(skill: Path, folder: Path, packages: set[Path] | None = None) -> list[Path]:
    """The scripts of `folder`, a folder of the skill folder `skill` as it names it, resolved, through a reader bound to
    the skill folder: a folder, or a script, that is a link leading out of it is passed over, as the walk passes one.
    Each other entry the reader does not read as a file is added to `packages`, when given, by its name in the folder
    resolved, as a package of its name may be."""
    reader = TreeReader(skill)
    if leads_out(reader, folder) or not reader.folder(folder):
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
    if not is_directory(folder):
        return []
    scripts = []
    for path in listed(folder):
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
        reader = TreeReader(folder)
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
    return outside_bytes(path) if inside is None else TreeReader(skill).contents(inside)


def script_text(skill: Path, path: Path) -> str:
    """The text of a script the status lines or the runtime needs read, at `path` as the runtime opens it
    (`named_bytes`)."""
    return required_text(path, lambda named: named_bytes(skill, named))


def script_is_present(script: Path) -> bool:
    """Whether a script a command names is there, a name the platform answers EINVAL for being one no file holds."""
    try:
        return is_present(script)
    except NotAFile:
        raise
    except OSError as exc:
        if exc.errno == errno.EINVAL:
            return False
        raise


def command_scripts(
    folder: Path, root: Path | None, markdown: list[tuple[Path, list[str]]]
) -> tuple[list[Path], list[str]]:
    """The scripts the Markdown's commands run, through the skill-directory variable or from the repository root, as a
    repository skill runs a tool: those that exist, and a SCRIPT_MISSING line for each command naming one that does not.
    A script named in the skill folder that a link leads out of is passed over (`passed_over`). A directory in a
    script's place raises file_presence's NotAFile, and a stat that fails raises its OSError; a name the platform cannot
    hold, such as one with a `?` on Windows, names no file, so it is missing."""
    found: list[Path] = []
    missing: list[str] = []
    for path, lines in markdown:
        start = body_start(lines)
        body = lines[start:]
        for line, command in fence_commands(body, start) + span_commands(body, start):
            for match in SCRIPT_FILE.finditer(command):
                text = match.group(0).strip("\"'")
                # A suffix that runs on, as .js in "<report.json>", names no script.
                if re.match(r"[\w.-]", command[match.end() :]):
                    continue
                if text.startswith(SKILL_DIR_PREFIX):
                    script = folder / text.removeprefix(SKILL_DIR_PREFIX)
                elif root is not None and not text.startswith(("$", "~", "/")):
                    script = root / text
                else:
                    continue
                if passed_over(folder, script):
                    continue
                if script_is_present(script):
                    found.append(opened_path(script))
                # A bare name from the repository root, such as a value a span gives, names no tool's path.
                elif text.startswith(SKILL_DIR_PREFIX) or "/" in text:
                    missing.append(f"SCRIPT_MISSING {posix(path)} {line} {text}")
    return list(dict.fromkeys(found)), list(dict.fromkeys(missing))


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
    """Each status word a code span names on a prose line about output that no script prints, outside an example
    introduced by "such as", and outside the words a printed prefix such as CONFIG_ may complete."""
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
    """An EXIT_MISMATCH line for each exit code a prose line states that no script exits with, or, when some exit's
    code is an expression the scripts' reading could not settle, an EXIT_UNREAD line, since the code may be that one."""
    languages, _ = parse_fences(lines)
    return [
        f"EXIT_UNREAD {posix(path)} {index + 1} {code}" if unread else f"EXIT_MISMATCH {posix(path)} {index + 1} {code}"
        for index in range(body_start(lines), len(lines))
        if languages[index] is None
        for match in EXIT_STATED.finditer(lines[index])
        if (code := stated_code(match.group(1) or match.group(2))) not in codes
    ]


def status_lines(folder: Path) -> list[str]:
    """Compare the status lines and exit codes a skill's Markdown names with what its scripts print and exit with.

    The scripts read are the skill's own, every script its commands run and the scripts beside it, and
    ejryan89-skill-core's. UNPRINTED is a status word a code span names on a prose line about output that none of them
    prints; EXIT_MISMATCH an exit code the prose states that none of them uses, and EXIT_UNREAD one that none of the
    exits they read gives when some exit's code is unread, so the code may be that one; UNEXPLAINED a line that a
    script the skill runs, its own or a repository tool, starts with a status word the Markdown never names;
    SCRIPT_MISSING a command naming a script that does not exist. A skill with no script of its own that runs none has
    nothing else to compare.
    """
    markdown = skill_markdown(folder)
    root = repository_root(folder)
    bodies = [lines[body_start(lines) :] for _, lines in markdown]
    commands, missing = command_scripts(folder, root, markdown)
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
    classes = ClassReads(packages=frozenset(packages), constants=modules)
    for path, text in texts.items():
        found = script_facts(
            path, text, module_locator(path, cores, modules), class_locator(path, cores, trees, classes)
        )
        facts.words |= found.words
        facts.prefixes |= found.prefixes
        facts.codes |= found.codes
        facts.unread += found.unread
        if path in runs:
            for word, number in found.lines.items():
                first_lines.setdefault(word, (path, number))
    output = [
        line for path, lines in markdown for line in stated_lines(folder, path, lines, facts.words, facts.prefixes)
    ]
    output += [line for path, lines in markdown for line in stated_codes(path, lines, facts.codes, bool(facts.unread))]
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
    try:
        document = frontmatter.read(path)
    except (OSError, UnicodeError, frontmatter.FrontmatterError) as exc:
        return UnreadableAgent(path, str(exc))
    try:
        tools_value = document.value("tools")
        model = document.string("model")
        effort = document.string("effort")
        omits = (document.string("omitClaudeMd") or "").strip().casefold() == "true"
        hook_lines = document.lines("hooks") or []
    except frontmatter.FrontmatterError as exc:
        settings = (frontmatter_setting(document, key)[1] for key in FRONTMATTER_SETTINGS)
        return UnreadableAgent(path, str(exc), tuple(refusal for refusal in settings if refusal is not None))
    listed = tools_value if isinstance(tools_value, list) else re.split(r"[,\s]+", tools_value or "")
    tools = ",".join(name.strip() for name in listed if name.strip()) or "all"
    model = (model or "none").strip()
    return AgentDefinition(name or path.stem, path, tools, model, effort, omits, agent_hooks(hook_lines))


def delegates(line: str) -> bool:
    """Whether a prose line names a subagent or the tool that starts one."""
    return bool(DELEGATION.search(line) or line_references(line, None, ["Agent", "Task"], []))


def skill_markdown(folder: Path) -> list[tuple[Path, list[str]]]:
    """A skill folder's SKILL.md and every doc file inventory lists, each with its lines, read through a reader bound
    to the folder; one that is not UTF-8 text fails, as the module docstring says tools and scan fail on one."""
    reader = TreeReader(folder)
    return [(path, text_lines(require_text(path, reader))) for path in scanned_files(folder)]


def prose_lines(lines: list[str]) -> list[int]:
    """The indexes of a Markdown file's body lines outside fences."""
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
    return {f"{prefix}{path.stem}": path for path in listed_entries(root, "*.md")} if is_directory(root) else {}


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
    """Each subagent type the skill names other than a built-in one, with where it is first named and its definition:
    an AgentDefinition, the reason it cannot be read, or None when no definition exists."""
    definitions = defined_agents(folder)
    found: list[tuple[str, Path, int, object]] = []
    for name, (path, line) in named_agents(folder, markdown).items():
        if name in BUILTIN_AGENTS:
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
            typed = [name for name in line_agents(text, defined) if name not in BUILTIN_AGENTS]
            if guarded and GENERAL_PURPOSE.search(text) and delegates(text) and not typed:
                output.append(f"UNGUARDED_SUBAGENT {posix(path)} {index + 1} {guarded[0]}")
    return output


# --- subagent models and efforts ------------------------------------------------------------------


def sentences(line: str) -> list[str]:
    """A prose line's sentences and clauses: split after a full stop, question or exclamation mark, or semicolon
    before the next one's capital, code span, emphasis, or parenthesis."""
    return re.split(r"(?<=[.!?;])\s+(?=[A-Z`*(])", line)


def stated_settings(markdown: list[tuple[Path, list[str]]]) -> list[tuple[str, Path, int, str, bool]]:
    """Each model and effort the skill's Markdown starts a subagent on: the value of a printed line it relays, or a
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
                if not DELEGATION.search(sentence):
                    continue
                statuses = (SPAN_STATUS.match(span.text) for span in spans if start <= span.start < end)
                for word in (match.group(1) for match in statuses if match is not None):
                    found += [
                        (kind, path, index + 1, f"printed {word}", False)
                        for kind in SETTING_WORDS
                        if kind.upper() in word
                    ]
                if START_VERB.search(sentence):
                    found += [
                        ("model", path, index + 1, value.casefold(), True) for value in LITERAL_MODEL.findall(sentence)
                    ]
                    found += [
                        ("effort", path, index + 1, value.casefold(), True)
                        for value in LITERAL_EFFORT.findall(sentence)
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
    # ValueError covers a decode error, UnicodeError, and every other refusal json_reader makes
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
    return [
        folder.parent / name
        for name in dict.fromkeys(found)
        if name != folder.name and is_directory(folder.parent / name, other_is_absent=True)
    ]


def data_settings(folders: list[Path]) -> SettingsRead:
    """The models and efforts the skill's and its dependencies' files set for a subagent: a reference's frontmatter, as
    a reviewer profile's, a JSON data file, or a script's literal, with each refusal of a repeated key. A doc file that
    is not UTF-8 text fails, as the skill loads it; a helper or data file that is not sets nothing, since it is measured
    rather than loaded."""
    found = SettingsRead([], [])
    for folder in folders:
        reader = TreeReader(folder)
        for path in folder_files(folder):
            relative = path.relative_to(folder)
            kind = category(relative, folder)
            if kind == "main" or is_suite_name(path.name):
                continue
            text = require_text(path, reader) if kind == "doc" else measured(reader, path, kind)[1]
            if text is None:
                continue
            if kind == "doc":
                read = markdown_settings(path, text)
            elif path.suffix.casefold() == ".json":
                read = json_settings(path, text)
            elif path.suffix.casefold() == ".py":
                read = python_settings(path, text)
            else:
                continue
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
        found = frontmatter.split(text_lines(text))
        block = found[0] if found else []
        document = frontmatter.Frontmatter(block)
    except frontmatter.FrontmatterError:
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
    reads them with pwsh's parser, which repository validation's reader runs too. A script pwsh cannot read fails."""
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
    if suffix == ".ps1":
        commands = powershell_script_commands(text)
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


def needs_evidence(folder: Path, granted: list[str], user_only: bool, tools: list[str]) -> list[tuple[str, str]]:
    """Each runtime capability the skill needs, by the shared derivation, with what shows it: a grant, user-only
    start, a hooked agent it starts, a network tool it declares, or a git subcommand that reaches a remote."""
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
    for script in skill_scripts(folder, folder / "scripts"):
        for subcommand in sorted(script_git_subcommands(script, script_text(folder, script))):
            needs = runtime_support.frontmatter_needs([], False, git_subcommands=frozenset({subcommand}))
            evidence += [(need, f"git {subcommand} {posix(script.relative_to(opened_path(folder)))}") for need in needs]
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
    text = required_text(path, TreeReader(folder).contents)
    try:
        found = frontmatter.split(text_lines(text))
        if found is None:
            raise frontmatter.FrontmatterError("no frontmatter")
        document = frontmatter.Frontmatter(found[0])
        granted = parse_allowed_tools(document.value("allowed-tools")) or []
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
    return [child for child in sorted(skills.iterdir()) if is_directory(child, other_is_absent=True)]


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
        text = require_text(main[name], TreeReader(skills / name))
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
    it, which the agent writes the rendered report to."""
    folder = Path(tempfile.mkdtemp(prefix="audit-skill-", dir=private_folder.temporary_directory()))
    return [f"REPORT {posix(folder / REPORT_NAME)}"]


def findings(report_path: Path, directory: Path, git: GitClient | None = None) -> list[str]:
    """Write the findings of the report at `report_path`, an audit of the skill folder `directory`, beside it as a
    reviewer result, and name the commit measured and the file; or name why no file is written, when the folder's
    files are not those of a commit. Every finding is read and its line found first, whatever the checkout holds."""
    holding = skills_directory_holding(report_path)
    if holding is not None:
        raise InputError(
            f"{posix(report_path)} lies inside the skills directory {posix(holding)}; write the report "
            "where REPORT names"
        )
    try:
        found = audit_findings.read_report(require_text(report_path))
    except audit_findings.ReportError as error:
        raise InputError(f"{posix(report_path)}: {error}") from error
    reader = TreeReader(directory)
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
    target = report_path.with_name(report_path.name.removesuffix(".md") + FINDINGS_SUFFIX)
    json_writer.write(target, result, indent=2)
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
    except InputError as exc:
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
