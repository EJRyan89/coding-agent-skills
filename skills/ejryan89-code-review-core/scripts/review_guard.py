"""PreToolUse and PostToolUse hooks for the code-review-reviewer subagent: keep a reviewer inside its own role of its
review run, and count what it read of its diff.

A reviewer's prompt told it never to read the local checkout, and reviewers did anyway: they searched the live
working copy and the whole workspace, which may hold another branch's code. This hook enforces the boundary the
prompt describes. It reads the hook event as UTF-8 JSON on stdin, whatever the console's code page, and prints a
deny decision for any call outside it:

- Every path a call names is held, by its text alone and before anything resolves it, to a local absolute path under
  the temporary directory, where prepare makes every run, or this skill's folder. A network or device path, or any
  other path, is denied unresolved, because resolving a path to a host that does not answer can block past the hook's
  timeout, and Claude Code lets a call through when its hook times out.
- A `..` in a path names the folder above the one before it by its text, while a file system that follows a link
  before the `..` names the folder above the link's target, as `review_source.py`, which resolves the run it is given,
  does; and a tool may read it either way. So a `..` may step back out only of a folder that lies, by its text, in
  the folder holding this skill, the user's own, as the script a role's prompt names through review-prs's grant,
  `${CLAUDE_SKILL_DIR}/../ejryan89-code-review-core/scripts/...`, does, and only where both readings name one path;
  any other `..`, in the temporary directory, where another account may own a link in a shared one, included, is
  denied by its text, before anything resolves it. Nothing the pipeline writes names a run with a `..`. A part
  Windows reads as `..`, since it drops a part's trailing dots and spaces, such as `.. ` or `...`, is denied by
  its text wherever it stands.
- First, one Read of a role's prompt file, which binds the reviewer to that role and its run: its claim. The task
  names the prompt, and nothing else may be read before it, so no content from the pull request can choose the
  role. The run is the outermost `code-review-run-*` folder holding `run.json` under the temporary directory, the
  one prepare made; a snapshot can hold a folder of that shape, so a run folder inside another run's tree is denied.
  Every other call is denied until then.
- Read, Grep, and Glob only under the claimed review run folder (a `code-review-run-*` directory holding
  `run.json`: the snapshot, the trusted reviewer files, and the work files) or this skill's `references` folder.
  Nested source folders cannot redefine the claimed root. Grep and Glob must name their folder explicitly, because
  their default is the session's working directory. Below the run's source snapshot, a path, and the folders a
  Grep `glob` or Glob `pattern` names before its first wildcard, must be one the snapshot's manifest holds, spelled
  exactly: a file it holds or can fetch, the manifest, or a folder on such a file's way, since another spelling may
  open another file there; a manifest that cannot be read denies every such call (see `_check_snapshot`). Another
  role's result, and a folder holding one, is denied (see `_check_results`).
- Write and Edit only on the claimed role's result file, as the run's `run.json` names it.
- Bash only for the claimed role's self-check command, exactly as the pipeline writes it, and its `source-file` and
  `source-search` commands (review_source.py) on every snapshot, lazy or written whole (its suite holds both kinds),
  where `review_source.py` itself refuses `source-file` on one that holds every file already, with the one path or
  pattern the reviewer fills in, given after `--`. bash_syntax reads the whole command: it must be one simple command,
  with no redirection, pipeline, list, or expansion, and the value must be its last word, in single quotes and joined to
  nothing: PowerShell splits a word that a quoted string starts, and Claude Code reads braces around a comma or two
  dots, such as the interval `{0,4}`, as brace expansion in a word that joins a quoted string to anything, and refuses
  the command. So a value may hold no single quote, which no spelling keeps in one such word, and no line break, NUL, or
  PowerShell smart single quote, which ends a single-quoted string there. Claude Code asks before it runs a command in
  which a `$` stands before a letter, even in single quotes, so a pattern holding one is denied with the step to write
  it as `[$]`; a path holding one, which has no other spelling, is allowed and is asked about. The script and the run
  are in double quotes, and may hold no double quote (ASCII or PowerShell's smart variants), backtick, dollar sign, line
  break, or two backslashes in a row, which Bash reads as one, nor end in a backslash, which would escape the closing
  quote; `prepare` refuses, before any reviewer starts, a run whose run or script path breaks that rule
  (`unquotable_command_path`), before it makes the run's folder. The one exception is a repository reviewer on Copilot
  CLI, not inline, whose host gives no command: a run whose manifest turns out to name specialists, or that falls back
  to the generic reviewer, is refused only once its roles' commands are rendered, after the snapshot, as `_make_run` in
  review_pipeline.py says. Each command is read as the reviewer wrote it, less the ASCII spaces, tabs, and line feeds at
  either end, so a character Bash keeps there, such as a form feed, a carriage return, U+001C to U+001F, U+0085, or a
  Unicode space, is read, and no allowed form holds it.
  The guarded reviewer exposes Bash, not PowerShell; its values conservatively exclude delimiters from either shell.
- A role whose `run.json` entry declares its `self_check`, as the review-insights synthesis run does, runs that one
  command, exactly as declared, and none of the reviewer commands above. The run's author is the script that made
  the run, which the guard already trusts to name the one file the role may write.

Parallel reviewers share one session, so the hook tells them apart by the `agent_id` Claude Code puts in the hook event
of a subagent's tool call, and keeps each agent's claim in a file of its own in the folder `claims_location` names,
which no reviewer can write: a folder `private_folder.ensure` finds, before every read and write of a claim, to be
the user's own as that module judges one on each platform, so no other local account can remove a claim or plant
one. A call is denied
while it is not. A retry is a fresh agent that claims the same role through the retry's own prompt, which names a
result file of its own. A claim records the attempt it was made at, the role's entry in `run.json`'s `attempts`, read
with the prompt it binds to, so once `check` sets the role aside and `run.json` names the retry's attempt, every call of
the reviewer it set aside is denied, and so is every call of a `review-insights` synthesis agent once recording spent
its attempt, and of a reviewer holding a claim an earlier release of the guard made, which names no attempt. A claim is
created whole or not at all, through
`atomic_file.create_bytes`, so no reader, a parallel first call of the same agent included, ever sees part of one, and a
write that fails leaves no claim behind and denies its call, naming why. A claim made whole whose copy the create cannot
then remove, as where a file system refuses it while another reader holds the claim open, holds and allows its call, and
the copy is pruned with the leftovers of failed claims. The create puts the claim in place by a hard link, so a claims
folder whose file system has none denies every first read, naming that remedy; the create's empty reservation is never
allowed, since a claim seen empty would deny its reviewer as unreadable. Each first read prunes, under a lock, the
claims whose run is gone, the claims that do not parse once old, and the leftovers of failed claims, and prunes only
a file it judged, so a claim made after the judgment is never pruned. Such a claim is retired, never removed: the
prune moves it into the claims folder's `retired` folder, and every later call of its agent is denied naming that the
guard retired its claim, a first read of another run's prompt included, since that agent may have read what a pull
request holds, which must never choose a run.
The guard never removes a retired claim, so it relies on Claude Code never giving two agents one ID while the claims
folder keeps it. An operating system's cleaner of the folder may remove it, as macOS cleans its temporary directory of
files left unread for days, a Linux login session's runtime directory goes at logout, and Windows' Storage Sense
empties the temporary folder: that agent's next read is then a first read again, the one gap retiring leaves.

The hook also counts what a reviewer reads: a claim creates the read log of the role's attempt it claimed in the
run's `work` folder, and each allowed Read of a file, or Grep of one file, under the run's source snapshot appends that
file's path, relative to the snapshot, as one JSON string per line, and each allowed search of the snapshot, the
`source-search` command included, one search entry; a `source-file` fetch is counted by the Read of the file it
prints. Only the pipeline's `check` and `finalize` read the logs, and they keep nothing of them but counts. A log that
cannot be written is left short: counting never denies a call. The log is also the claim's proof: on Claude Code,
`check` refuses the result of a role whose current attempt the guard never claimed (`UNGUARDED`), since no hook held
its reviewer. So only a claim makes a log, and a read appends only to the log of the attempt its claim names, which is
there for good: no step moves or removes a log but the one that removes the run, so an attempt's log never stands for
another attempt's claim. The claim reserves the log by creating it exclusively before it makes the claim itself, and
removes that reservation only when the claim is then not made, so one attempt is one reviewer's: a first read of the
prompt of an attempt whose log is already there is denied, and that reviewer reads nothing toward another's result.

The agent's PreToolUse command passes `stops`, and a claim made through it writes `{"stops": true}` as its log's
first entry: that agent also carries the Stop hook, run as `review_guard.py stop`, which Claude Code fires as
SubagentStop when the reviewer ends and which appends `{"ended": true}` to the log of the attempt its claim names. So
`check` and `wait-reviewers` tell an attempt no reviewer started, which has no log, from one still running and one
whose reviewer ended. A claim made through an agent loaded before the Stop hook existed, whose command passes no
argument, writes no mark, and its attempt is judged as every earlier release judged it. The Stop hook never decides
anything: it prints nothing and exits 0 whatever happens, as the PostToolUse hook does.

The PostToolUse hook, run as `review_guard.py post`, counts what a reviewer read of its own diff, the role's
DIFF_FILE, which its `run.json` entry names as `diff_file`: after each Read of that file, it appends a diff entry,
`{"diff": [first, last, total]}`, for each run of lines Claude Code's own tool response says the Read returned whole,
from its `startLine` and `numLines`, and the file's line count as Read numbers it, its `totalLines`. A line counts
when its text in the response is one whole decoding of the diff's line: as UTF-8, or as Windows-1252, as Claude Code
on Windows may decode a UTF-8 file, each line judged on its own. When the Read's first line is neither, it also
appends `{"unmatched": [line, total]}`: Read cannot start inside a line and gives the same text again, so no further
Read can return that line whole. So a Read the tool rejected, which fires no PostToolUse, counts nothing, and one
Claude Code cut to its first page, as it cuts a whole read past its token cap, counts only that page; no reviewer's
text counts for anything. It never decides anything: it
prints nothing and exits 0 whatever happens, since the Read has already run, and an event it cannot read, a claim it
cannot load, or a log it cannot write leaves the read uncounted, which `check` and `finalize` take as a line not read.
It reads only the claim, through `_load_claim`, and never makes one or prunes any. A Grep of the diff, and any read
of OTHER_CHANGES_FILE, which a reviewer reads only in the part it needs, count nothing. What it counts is what Claude
Code returned to the reviewer, not what stayed in its context, which compaction may later clear.

Started by a Python older than the floor, the agent's hook commands answer as for a guard that cannot load: a call is
denied, and `post` and `stop` print nothing on stdout and exit 0.

Other tools pass. Anything the hook cannot evaluate is denied, a call without an agent ID included: a reviewer
reading the wrong code, or writing another role's result, produces a plausible but wrong review, which is worse
than a failed one that check reports and retries.

Installed as a Claude Code plugin, the agent cannot carry this hook: a plugin agent's own hooks are ignored, so the
plugin's hooks file runs it for every matching tool call of every session, and the guard keeps to the plugin's
reviewer itself. A call with no agent ID comes from the main session, and a call of any other agent type is another
agent's; both pass. A subagent's call that carries no agent type cannot be placed, so it is denied, and a call of
the plugin's reviewer, whose type Claude Code namespaces as `<plugin>:code-review-reviewer`, is held as above.

Exit status:
  0  the hook answered: a deny decision printed as JSON, or nothing, which lets the call through; `post` always
     exits 0 and prints nothing, counting the read or leaving it uncounted, and so does `stop`, marking the end or
     leaving it unmarked
  1  a last line FAILED <reason>, a PreToolUse hook that failed: the reviewer agent's hook declares onFailure: block,
     so Claude Code blocks the call, as it does when the hook cannot start or times out
"""

from __future__ import annotations

import sys
from pathlib import Path, PureWindowsPath

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

try:
    from console import read_utf8_input, run_main
except SystemExit as refusal:
    raise RuntimeError("the Python floor refused this interpreter") from refusal

import contextlib
import enum
import os
import re
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any, BinaryIO

# This skill's own scripts, where snapshot_manifest reads the snapshot's manifest: the agent's hook runs this file
# through runpy in isolated mode, which puts no folder of the script's on sys.path. Appended, so none of them shadows
# a library.
sys.path.append(str(Path(__file__).resolve().parent))

import atomic_file
import bash_syntax
import file_lock
import file_presence
import hook_decision
import json_reader
import json_writer
import private_folder
from double_quotes import QUOTE_BREAKS
from executable_locator import PYTHON, RelativeEnvironmentPath, absolute_home
from flat_text import reason_line
from path_containment import may_begin_as, may_lie_in, relative_within, resolved_path, within
from path_keys import from_shell_path, path_key, same_parts
from skill_roots import plugin_name
from snapshot_manifest import SOURCE_SNAPSHOT_MANIFEST, RuntimeContractError, snapshot_paths
from text_lines import LINE_FEED, line_starts
from typed_fields import FieldError, FieldReader

EXIT_CONTRACT_EXEMPT = (
    "Claude Code PreToolUse hook protocol: prints a JSON decision or nothing and exits 0, unless run_main reports a "
    "failure, which exits 1 and which the hook's onFailure: block turns into a blocked call; its PostToolUse hook, "
    "`post`, and its SubagentStop hook, `stop`, print nothing and exit 0"
)
PLATFORM_ALLOWED = {
    "pathlib.PureWindowsPath": "refuses a Glob pattern that opens with a drive or a share on every platform, whichever "
    "one the reviewer runs on"
}
# Why finding the home folder here is no write there.
HOME_READS_ALLOWED = {"unquotable_command_path": "names the home folder in a refusal's remedy, and opens nothing there"}
# The argument that runs the PostToolUse hook, which counts a reviewer's reads of its diff, in place of the PreToolUse
# guard: the agent's PostToolUse command passes it, so that hook never reaches `decide`, a claim, or a prune.
POST_ARGUMENT = "post"
# The argument the agent's PreToolUse command passes, with which a claim marks its attempt's log `stops` first: the
# agent that passes it also carries the Stop hook, so check may wait for that hook's end mark. An agent loaded before
# the hook existed runs the guard through its old command, which passes no argument, and its attempt is never waited on.
STOPS_ARGUMENT = "stops"
# The argument that runs the SubagentStop hook, which marks the end of the reviewer that claimed an attempt, in place of
# the PreToolUse guard: the agent's Stop command passes it, so that hook never reaches `decide`, a claim, or a prune.
STOP_ARGUMENT = "stop"
# The read log's first entry when a claim was made through the command that passes STOPS_ARGUMENT, and its entry for
# the end of the reviewer that claimed the attempt.
STOPS_ENTRY = {"stops": True}
# The stops mark as a tracked claim's log opens with it, one JSON line.
STOPS_LINE = (json_writer.dumps(STOPS_ENTRY) + "\n").encode("utf-8")
ENDED_ENTRY = {"ended": True}
SCRIPT_DIRECTORY = Path(__file__).resolve().parent
REFERENCES = SCRIPT_DIRECTORY.parent / "references"
PIPELINE = SCRIPT_DIRECTORY / "review_pipeline.py"
RUN_PREFIX = "code-review-run-"
RUN_FILE = "run.json"
# The schema version of the run.json of every run the guard binds a reviewer to: a review run `prepare` writes and a
# `review-insights` synthesis run `report` stages. Each reader of a review run, the pipeline's steps, the guard, and the
# source commands, refuses another version through `run_version_refusal`, and each reader of a synthesis run, the guard
# and recording, through `synthesis_run_refusal`, each naming the remedy for the run's own kind.
RUN_SCHEMA_VERSION = 3
# Why a run an earlier release prepared, whose schema version is below this one's, is not read, ending with the remedy:
# its reviewers' read logs and counts are in a form this release does not read, so its claims cannot be judged.
EARLIER_RUN = "was prepared by an earlier release of the review pipeline; prepare the review again"
# The same for a `review-insights` synthesis run, whose remedy is to stage it again: an earlier release wrote none of
# the schema version, the attempts, or the per-attempt read log, so no claim in it can be judged.
EARLIER_SYNTHESIS = "the synthesis run was staged by an earlier release of review-insights; run report again"
SOURCE = "source"  # the run's source snapshot
# What a glob pattern's name holds when it is not a literal folder: a wildcard, a class, a group, a negation, or an
# escape, any of which ends the folders `_pattern_folders` judges.
GLOB_SPECIAL = frozenset("*?[]{}!\\")
READ_TOOLS = {"Read", "Grep", "Glob"}
WRITE_TOOLS = {"Write", "Edit"}
# Each character no quoted script or run may hold, named as `quoted_value_refusal` names it: each of skill-core's
# QUOTE_BREAKS, which a double-quoted argument does not keep in Bash or PowerShell, and a line break, which ends the
# command.
QUOTE_BREAK_NAMES = {**QUOTE_BREAKS, "\r": "a line break", "\n": "a line break"}
SHELL_BREAKS = "".join(re.escape(character) for character in QUOTE_BREAK_NAMES)
# Two backslashes in a row, which Bash and zsh read inside double quotes as one, so the shell would pass another path
# than the one the guard judged by its text.
DOUBLE_BACKSLASH = "\\\\"
# A quoted script or run in any allowed command: none of SHELL_BREAKS, no DOUBLE_BACKSLASH, and no backslash at its end,
# which would escape its closing quote and leave what follows outside quotes, though the path still normalizes to the
# known script or run.
QUOTED_VALUE = rf"(?:[^{SHELL_BREAKS}\\]|\\(?!\\))*[^{SHELL_BREAKS}\\]"
# Each command names Python as review-prs's rendered grant does, by the platform's command.
# A retry's names its attempt last, in ASCII digits, which the guard holds as text to the attempt its claim holds.
SELF_CHECK = re.compile(
    rf'^{re.escape(PYTHON)} -B "(?P<script>{QUOTED_VALUE})" validate-result --run "(?P<run>{QUOTED_VALUE})" '
    rf'--role "(?P<role>[a-z0-9][a-z0-9-]*)"(?: --attempt (?P<attempt>[0-9]+))?\Z'
)
# The two commands review_source.py gives a reviewer: a lazy snapshot's both, or any other snapshot's search. The
# script and the run must be the known ones; the path or pattern, the one value the reviewer chooses, is in single
# quotes, and source_value holds it to one word.
SOURCE_COMMAND = re.compile(
    rf'^{re.escape(PYTHON)} -B "(?P<script>{QUOTED_VALUE})" (?P<command>source-file|source-search) '
    rf'--run "(?P<run>{QUOTED_VALUE})" --role "(?P<role>[a-z0-9][a-z0-9-]*)" '
    rf"-- '(?P<value>.*)'\Z",
    re.DOTALL,
)
# The form an earlier release gave them, its value joined to an option, which a run it prepared still teaches.
EARLIER_SOURCE_COMMAND = re.compile(
    rf'^{re.escape(PYTHON)} -B "(?P<script>{QUOTED_VALUE})" (?P<command>source-file|source-search) .*? '
    r"--(?P<option>path|pattern)[= ]",
    re.DOTALL,
)
# What the guard drops from either end of a command before it reads it: the ASCII spaces, tabs, and line feeds Bash
# reads as nothing there. Python's str.strip would also drop characters Bash keeps as a word or a command of their
# own, such as a form feed, U+001C to U+001F, U+0085, or a Unicode space, so any of those left at an end is read, and
# no allowed form holds one.
COMMAND_PADDING = " \t\n"
# What no path or pattern may hold beside a single quote, named as a denial names it: a line break or NUL, which ends
# the command or the argument, and PowerShell's smart single quotes, each of which ends a single-quoted string there
# while Bash reads it as text.
VALUE_BREAK_NAMES = {
    "\r": "a line break",
    "\n": "a line break",
    "\0": "a NUL",
    "\u2018": "a typographic single quote",
    "\u2019": "a typographic single quote",
    "\u201a": "a typographic single quote",
    "\u201b": "a typographic single quote",
}
VALUE_BREAKS = frozenset({"'", *VALUE_BREAK_NAMES})
# The way around a value holding one of VALUE_BREAKS, by the value's name: a lazy snapshot holds from the start
# every path holding one, as review_snapshot's UPFRONT_CHARACTERS gives them, and a whole snapshot holds every file.
VALUE_BREAK_REMEDIES = {
    "path": "read it from the snapshot, which holds from the start every file whose path holds one",
    "pattern": "write {form} in place of each, or of the whole bracket expression or escape that holds it, since "
    "source-search matches the bytes of one line at a time to an extended regular expression",
}
# A dollar sign before a letter, which Claude Code asks about before it runs a granted command even inside single
# quotes, so a headless review would deny it; a pattern writes a literal dollar sign as [$] instead.
DOLLAR_BEFORE_LETTER = re.compile(r"\$[A-Za-z]")
# The one value each source command takes, as its prompt names it.
SOURCE_VALUES = {"source-file": "path", "source-search": "pattern"}
SOURCE_SCRIPT = SCRIPT_DIRECTORY / "review_source.py"
# A normalized path that starts with two separators names a host or a device: `\\host\share`, `//host/share`, `\\?\`,
# and `\\.\` on Windows, and `//host` where POSIX leaves its meaning to the system.
NETWORK_OR_DEVICE = re.compile(r"^[\\/]{2}")
AGENT_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
# The reason a denial gives when its own holds what JSON cannot carry, such as a lone surrogate.
UNWRITABLE_REASON = (
    "Code-review reviewer boundary: the guard denied this call for a reason that holds what JSON cannot carry, such "
    "as a path whose name is not valid Unicode."
)
# The name of the user's own folder of claims, in their runtime directory or else the temporary directory, which on
# Linux with TMPDIR unset is the shared /tmp: every read and write goes through claims_folder, which refuses it unless
# it is a folder only the user owns and can write.
CLAIMS_NAME = "code-review-reviewer-claims"
# The claims folder to use instead of the user's own, as a test sets it; None, the default, is the user's own, which
# claims_location looks up at each use, never at import, so a temporary directory that cannot be found fails the
# call that needs it, inside the entry point's run_main, rather than every command that imports this module.
CLAIMS: Path | None = None
# The subagent every reviewer role runs as, deployed from agents/ with ejryan89-code-review-core. The plugin these
# scripts run from, if any, namespaces it; each call that needs the plugin reads its manifest then, through
# plugin_name, never at import, so a manifest that cannot be read fails that call, inside the entry point's run_main or
# as the hook's denial, rather than every command that imports this module.
REVIEWER = "code-review-reviewer"
FIRST = "read the prompt file your task names first"
# A role's ID, which names its files as `<ID>.<kind>`. It holds no dot, so no role's file begins with the name of
# another's result, which `holds_result` rests on: a reviewer manifest that gives another ID is refused by this pattern
# (`validate_adapter_manifest`), and so is a claim of one.
ROLE_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
Claim = tuple[Path, dict[str, Any]]
# How old, in seconds, a claim that does not parse must be before a new claim prunes it: many times the hook's
# timeout, so no guard that could still be writing it, such as an older version's beside this one, is running.
UNREADABLE_CLAIM_AGE = 600
# How old, in seconds, a copy a create left beside a claim must be before a new claim prunes it. A copy lives only while
# its create runs, inside one hook call, which Claude Code ends at the hook's timeout, so one past every guard's timeout
# is a killed create's, or one a made claim's create could not remove; the age is an unreadable claim's, many times
# that timeout. Pruning a copy sooner widens nothing, since a create whose copy is gone before its link fails and
# leaves no claim, but it would fail that create.
LEFTOVER_COPY_AGE = UNREADABLE_CLAIM_AGE
# The name `atomic_file.create_bytes` gives the copy it writes a claim through: `.<agent>.json.<random>.tmp`.
LEFTOVER_COPY = ".*.json.*.tmp"
# The file whose lock a guard holds while it prunes, so no two guards prune at once: only a prune removes a claim, and
# a claim's path is free for a new one only once it is removed, so no claim can appear where one a prune judged was
# while that prune holds the lock.
PRUNE_LOCK = ".prune.lock"
# Why a reviewer whose own claim does not parse is denied, ending with the remedy: no call can be judged against it.
UNREADABLE_CLAIM = (
    "this reviewer's claim could not be read; run the role again with a fresh reviewer, which claims it anew"
)
# Why a reviewer whose role `check` set aside is denied every call: its claim names an attempt the run
# has moved past, and the retry's reviewer, claiming through the retry's own prompt, writes the result it is judged by.
SET_ASIDE = (
    "check set this reviewer's role aside and handed it to a fresh reviewer with a prompt of its own; stop, and "
    "write nothing more"
)
# Why a `review-insights` synthesis agent is denied every call once recording judged its attempt: its claim names an
# attempt the synthesis run has moved past, and only a fresh agent's claim of the next one counts for a rerun.
SPENT = (
    "recording the synthesis already judged the attempt this agent claimed, so a rerun is a fresh agent's; stop, and "
    "write nothing more"
)
# Why a reviewer is denied every call once a prune retired its claim, its run gone or the claim unreadable once old: it
# may have read what a pull request holds, so it never claims another run. The guard tells reviewers apart by the agent
# ID alone, so this also holds an agent of a later session that Claude Code gave the same ID, which it never does, while
# the claim stays retired.
RETIRED = (
    "the guard retired this reviewer's claim, its review run gone or the claim unreadable; stop, and write nothing "
    "more: a rerun is a fresh reviewer's"
)
# The folder in the claims folder a retired claim is moved into, never removed from by the guard.
RETIRED_FOLDER = "retired"
# Why a reviewer is denied every call when an earlier release of the guard made its claim, binding it to a prompt
# rather than an attempt, so no call can be judged against it.
EARLIER_CLAIM = (
    "an earlier release of the reviewer guard made this reviewer's claim; stop, and write nothing more: the role runs "
    "again with a fresh reviewer"
)
# Why a reviewer is denied when the file system refuses the hard link a claim is made whole through, ending with the
# remedy; `{folder}` is the runtime or temporary directory the claims folder lies in.
NO_HARD_LINKS = (
    "the reviewer guard makes each claim whole through a hard link, which the file system holding {folder} refuses; "
    "give the guard a runtime or temporary directory on a file system with hard links, such as a local disk's"
)
# Why a claim is denied when its attempt's read log cannot be made, tracked or not: no claim is made without it.
UNLOGGED = "this reviewer's claim could not be made, since its attempt's read log could not be made: {reason}"
# Why a first read of a role's prompt is denied when another reviewer already holds the role's current attempt: one
# attempt is one reviewer's, so no reads count toward another's result. It tells the reviewer to stop nothing, since an
# agent's own parallel first read, racing its claim, may see it too.
ANOTHER_REVIEWER = (
    "this attempt at the role {role} is being claimed, or another reviewer holds it; if your task named this prompt "
    "file, read it again"
)


# Why the console import above makes the floor's refusal an exception.
FLOOR_ALLOWED = {
    "SystemExit": "the reviewer agent's hook commands deny the call, or end quietly after it, through sys.excepthook, "
    "which Python calls for an exception and never for the SystemExit the floor refuses with",
}

# The presence reads and removals here that read a path they cannot stat, list, or remove as nothing there,
# each with why that is the answer it should give.
PRESENCE_ALLOWED = {
    "_log_read": "counts a read the guard already allowed; a path it cannot stat goes uncounted, as one the JSON "
    "writer refuses does, and never turns the read into a denial",
    "_prune": "a claim, a copy, or a run.json it cannot open, stat, or read is kept, never pruned as one whose run is "
    "gone or removed unjudged",
    "_is_old_copy": "a copy it cannot stat is kept, never opened or removed unjudged",
}


def _spellings(root: Path) -> tuple[Path, ...]:
    """A trusted local folder as it is given and as it resolves, each in the case the file system compares, so a path
    in either spelling is held to it by its text."""
    return tuple(Path(path_key(form, textual=True)) for form in (root.absolute(), resolved_path(root)))


# This skill's folder, which holds the references and the scripts the allowed commands run.
SKILL_ROOTS = _spellings(Path(__file__).absolute().parents[1])
# The folder holding this skill, the only one a `..` may step back out of a folder in: review-prs's grant names this
# skill's scripts from its own folder, `${CLAUDE_SKILL_DIR}/../ejryan89-code-review-core/scripts/`. A `..` there is
# allowed where both readings of the path agree, which rests on the folder being the user's alone, as the deployer or
# a plugin install made it, even in a throwaway home under the temporary directory: anyone else who could write in it
# could replace the guard and the scripts its allowed commands run.
SKILLS_FOLDERS = _spellings(Path(__file__).absolute().parents[2])


def temporary_roots() -> tuple[Path, ...]:
    """The temporary directory, where prepare makes every run, in each of its spellings. It is looked up at each use,
    never at import, so a temporary directory that cannot be found fails the call that needs it, which `main` denies,
    rather than every command that imports this module."""
    return _spellings(Path(tempfile.gettempdir()))


def local_roots() -> tuple[Path, ...]:
    """The folders every path the guard accepts lies under: the temporary directory and this skill's folder. A run
    folder another local account made in a shared temporary directory lies under these roots too, but no reviewer
    reaches it: a run is chosen only by the reviewer's first read, of the prompt its task names in the run prepare
    made, before it has read anything a pull request holds; every later call is held to the run its claim names; and
    the claims lie in the user's own folder, so no other account can plant one binding a reviewer to its run."""
    return (*temporary_roots(), *SKILL_ROOTS)


class Denied(Exception):
    pass


class DeniedField(FieldError, Denied):
    """A hook event, run, or claim field of the wrong kind; the call is denied."""


READ = FieldReader(DeniedField)


def read_log(run: Path, role: str, attempt: int) -> Path:
    """The file the guard logs the snapshot reads of one attempt at a role in: 0 is the first attempt, and each retry
    `check` hands out is the next. A role ID holds no dot, so no two roles' logs share a name. `finalize` in
    review_pipeline.py reduces every attempt's log to counts."""
    return run / "work" / f"reads-{role}.{attempt}.log"


def attempt_files(folder: Path, name: str, attempt: int) -> dict[str, str]:
    """The prompt and result file, in `folder`, of one attempt at the role whose files are named `name`: 0 is the first
    attempt. No attempt's are a path an earlier attempt's prompt names, so a reviewer set aside that is still running
    never writes the result the retry's check judges."""
    stem = f"{name}.retry-{attempt}" if attempt else name
    return {"prompt_file": str(folder / f"{stem}.prompt.md"), "result_file": str(folder / f"{stem}.result.json")}


def assembled_result(run: Path) -> Path:
    """The run's own result, which finalize assembles from every role's, or an entrypoint's one role writes."""
    return run / "result.json"


def beside_result(result: Path, ending: str) -> Path:
    """The file a run keeps beside a role's `result` for `ending`, such as the copy check judged or a result it set
    aside. Its name begins with the result's, which is what keeps it from the run's other roles (`holds_result`), so
    every file that may hold a result's text is named here."""
    return result.with_name(f"{result.name}.{ending}")


def holds_result(path: Path, result: Path) -> bool:
    """Whether `path` may be, or lie in, `result` or a file kept beside it: one `beside_result` names, whatever its
    ending, or the copy, named with a dot before it, that `atomic_file` writes either through. No other role's own file
    is one, since a `ROLE_ID` holds no dot."""
    return any(may_begin_as(path, result.with_name(f"{start}{result.name}")) for start in ("", "."))


def claimed(run: Path, role: str, attempt: int) -> bool:
    """Whether the guard claimed this attempt at this role of the run: only that attempt's claim creates its log, and
    no step moves or removes a log but the one that removes the run. A folder in the log's place is no claim."""
    return file_presence.is_present(read_log(run, role, attempt), other_is_absent=True)


# Why a result is refused on Claude Code when the guard never claimed its role, ending with the remedy, which names how
# the skill runs the role without the agent. It names each setting Claude Code's settings reference gives that keeps
# the guard's hook from running on either install route: the hook in the agent's frontmatter, as the deployer installs
# it to ~/.claude/agents, or the plugin's hooks file.
UNGUARDED = (
    "the reviewer ran without its guard: the reviewer guard never claimed this role, as when a setting keeps its hook "
    "from running (disableAllHooks; allowManagedHooksOnly, which runs no hook an agent's frontmatter declares and no "
    "plugin's hook unless managed settings force-enable the plugin; or strictPluginOnlyCustomization locking hooks, "
    "which stops the frontmatter hooks of agents in ~/.claude/agents, or agents, which stops loading those agents), "
    "the code-review-reviewer agent or its hook did not load, or another agent type ran the role; let the "
    "code-review-reviewer agent load and run its hook, or {remedy}"
)


def reservation_marker(log: Path) -> Path:
    """The marker that reserves a tracked claim's attempt where the run folder's file system refuses the hard link its
    read log is made whole through: created exclusively before the log is reserved empty and filled, so check reads an
    empty or missing log beside it as a tracked claim being made, held as running, never as an untracked claim. No
    other writer makes one, so an empty log with none beside it stays an untracked claim's, as an agent loaded before
    the tracked command leaves it. It is removed only with a claim that was then not made, as its log is."""
    return log.with_name(f"{log.name}.reserving")


def _held(log: Path) -> bool:
    """Whether a claim holds or is being made of the attempt `log` is the read log of: the log or its marker is
    there."""
    return any(file_presence.is_present(path, other_is_absent=True) for path in (log, reservation_marker(log)))


class AttemptHeld(Exception):
    """The read log of the attempt a first read would claim, or its marker, is already there: a claim already holds
    the attempt, or is being made of it."""


def _start_log(run: Path, role: str, attempt: int, *, stops: bool = False) -> tuple[Path, ...]:
    """Create the read log of the attempt at the role a claim is being made at, exclusively, so a reviewer the guard
    held is told from one no guard held, which has none, and one attempt is one claim's: a log or its marker already
    there, a file, raises AttemptHeld. With `stops`, the log holds STOPS_ENTRY, as `_start_tracked_log` makes it;
    without it, the log is created empty. Either way, a role ID no log is named for, a log it could not create, or
    something other than a file in its place denies the claim naming why, as UNLOGGED: a claim left with no log would
    have its result refused at check as UNGUARDED, a guard that never ran, which sends the user to the hook settings.

    Returns the files it created, for `_drop_log` to remove should the claim then not be made."""
    if not ROLE_ID.fullmatch(role):
        raise Denied(UNLOGGED.format(reason=f"no read log is named for the role ID {role!r}"))
    log = read_log(run, role, attempt)
    if stops:
        return _start_tracked_log(log)
    try:
        with contextlib.suppress(FileExistsError):  # a `work` that is not a folder fails the create below
            log.parent.mkdir()
        os.close(atomic_file.create_exclusive(log, os.O_WRONLY))
    except FileExistsError:
        if _held(log):
            raise AttemptHeld from None
        raise Denied(UNLOGGED.format(reason=f"something other than a file is at {log}")) from None
    except OSError as exc:
        raise Denied(UNLOGGED.format(reason=exc)) from exc
    return (log,)


def _start_tracked_log(log: Path) -> tuple[Path, ...]:
    """The files `_make_tracked_log` created for a tracked claim's read log. A log or marker already there raises
    AttemptHeld; a log it could not make, or something other than a file in its place, denies the claim naming why,
    since a tracked claim with no log would leave its attempt reading as not started, which check hands out again to a
    second reviewer that would claim it too."""
    try:
        return _make_tracked_log(log)
    except FileExistsError:
        if _held(log):
            raise AttemptHeld from None
        raise Denied(UNLOGGED.format(reason=f"something other than a file is at {log}")) from None
    except atomic_file.UnfinishedCopyError as exc:  # the log is in place when made, its copy left for no reader
        if exc.made:
            return (log,)
        raise Denied(UNLOGGED.format(reason=exc)) from exc
    except OSError as exc:
        raise Denied(UNLOGGED.format(reason=exc)) from exc


def _make_tracked_log(log: Path) -> tuple[Path, ...]:
    """Create a tracked claim's read log holding STOPS_ENTRY, whole or not at all through `atomic_file.create_bytes`,
    so no reader sees it without its mark. Where the run folder's file system refuses the hard link that takes, the
    attempt is reserved instead by its `reservation_marker`, created exclusively, and the log is then reserved empty
    and filled; check reads the marker beside a missing or empty log as this claim being made. Returns the files it
    created; a failure once the marker is made removes the marker, unless the log is in place, and is raised as it
    was."""
    try:
        atomic_file.create_bytes(log, STOPS_LINE)
    except (FileExistsError, atomic_file.UnfinishedCopyError):
        raise
    except OSError as exc:
        if exc.errno not in atomic_file.NO_HARD_LINK_ERRNOS or exc.filename != str(log):
            raise
    else:
        return (log,)
    marker = reservation_marker(log)
    os.close(atomic_file.create_exclusive(marker, os.O_WRONLY))
    try:
        atomic_file.create_bytes(log, STOPS_LINE, allow_empty_reservation=True)
    except atomic_file.UnfinishedCopyError as exc:
        if exc.made:
            return (marker, log)
        _drop_log((marker,))
        raise
    except BaseException:
        _drop_log((marker,))
        raise
    return (marker, log)


def _drop_log(made: tuple[Path, ...]) -> None:
    """Remove the read log and marker `_start_log` created for a claim that was then not made, so the attempt is left
    for a reviewer whose claim is; a file it cannot remove stays, and the attempt is held as claimed."""
    for path in made:
        with contextlib.suppress(OSError):
            path.unlink()


def is_stops_entry(entry: object) -> bool:
    """Whether a log entry is STOPS_ENTRY: the one key `stops`, true."""
    return isinstance(entry, dict) and set(entry) == {"stops"} and entry["stops"] is True


def is_ended_entry(entry: object) -> bool:
    """Whether a log entry is ENDED_ENTRY: the one key `ended`, true."""
    return isinstance(entry, dict) and set(entry) == {"ended"} and entry["ended"] is True


def append_to_log(log: Path, line: str) -> None:
    """Append `line` to a read log only while the log is there: a missing log raises FileNotFoundError, and a folder in
    its place another OSError, never one made. Only a claim makes a log, so no read ever shows a claim of an attempt no
    claim was made at. It opens as `open` appends, with the flags `open` gives on each platform, binary and not
    inherited on Windows among them, less the one that creates. Something other than a file there, a FIFO, whose open
    would wait for a reader, among them, raises `file_presence.NotAFile` before anything opens it."""
    file_presence.is_present(log)
    with open(log, "a", encoding="utf-8", opener=_existing) as stream:
        stream.write(line)


def _existing(path: str, flags: int) -> int:
    """`open`'s opener for a file that must already be there: its flags without `O_CREAT`."""
    return os.open(path, flags & ~os.O_CREAT)


def diff_entry(first: int, last: int, total: int) -> dict[str, list[int]]:
    """The read log's entry for one Read of the role's diff: the first and last line it returned, and the diff's line
    count as Read numbered it."""
    return {"diff": [first, last, total]}


def is_diff_entry(entry: object) -> bool:
    """Whether a log entry is a diff entry as `diff_entry` writes it: three whole numbers, the first at least 1, the
    last at least the first, and the count at least the last."""
    if not isinstance(entry, dict) or set(entry) != {"diff"}:
        return False
    span = entry["diff"]
    if not isinstance(span, list) or len(span) != 3 or any(type(value) is not int for value in span):
        return False
    first, last, total = span
    return bool(1 <= first <= last <= total)


def unmatched_entry(line: int, total: int) -> dict[str, list[int]]:
    """The read log's entry for a line a Read of the role's diff started at and returned as neither decoding of it,
    with the diff's line count as Read numbered it: no further Read can return that line whole."""
    return {"unmatched": [line, total]}


def is_unmatched_entry(entry: object) -> bool:
    """Whether a log entry is an unmatched line as `unmatched_entry` writes it: two whole numbers, the line at least
    1 and the count at least the line."""
    if not isinstance(entry, dict) or set(entry) != {"unmatched"}:
        return False
    span = entry["unmatched"]
    if not isinstance(span, list) or len(span) != 2 or any(type(value) is not int for value in span):
        return False
    line, total = span
    return bool(1 <= line <= total)


def search_entry(tool: str) -> dict[str, str]:
    """The read log's entry for one search of the snapshot by `tool`, beside the path it holds for each file read."""
    return {"search": tool}


def is_search_entry(entry: object) -> bool:
    return isinstance(entry, dict) and set(entry) == {"search"} and isinstance(entry["search"], str)


def _log_read(tool: str, path: Path, claim: Claim) -> None:
    """Append what a reviewer examined under its run's snapshot to its role's read log: a file it read, by its path
    relative to the snapshot, for a Read or a Grep naming one file; or a search, for a Grep of a folder or a Glob
    whose path is the snapshot, a folder in it, or the run folder that holds it. A search names no file, so it is
    counted apart from the files read."""
    run, role = claim[0], claim[1]["id"]
    if not ROLE_ID.fullmatch(role):
        return
    source = run / SOURCE
    snapshot = resolved_path(source)
    entry: str | dict[str, str]
    relative = relative_within(path, snapshot)
    if tool != "Glob" and relative is not None and path.is_file():
        # As the reviewer spelled it: review_dispatch keys each entry as the snapshot's file system compares names.
        entry = relative.as_posix()
    elif tool != "Read" and (within(path, snapshot) or within(snapshot, path)) and path.is_dir():
        entry = search_entry(tool)
    else:
        return
    # The read is already allowed and the log only counts it, so a path the JSON writer refuses, such as one holding
    # a lone surrogate, stays uncounted, as review_source counts it, and never turns the read into a denial. An append
    # cut short leaves part of a line, which joins the next entry appended, and `check` passes over the joined line, so
    # both reads are left uncounted: the log only counts, and only whether it exists shows the claim, which
    # `_start_log` creates empty, so a read appends only to a log that is there and never makes one.
    _append_entry(claim, entry)


def _append_entry(claim: Claim, entry: str | dict[str, str] | dict[str, list[int]]) -> None:
    """Append one entry to the read log of the attempt `claim` was made at, which `_load_claim` found to be the role's
    current one. A log it cannot write, or an entry the JSON writer refuses, leaves the read uncounted."""
    _append_entries(claim, [entry])


def _append_entries(claim: Claim, entries: Sequence[str | dict[str, str] | dict[str, list[int]]]) -> None:
    """Append `entries`, one per line, to the read log of the attempt `claim` was made at, in one write, so a write cut
    short leaves the read's entries uncounted together rather than some of them."""
    run, role = claim[0], claim[1]
    with contextlib.suppress(OSError, json_writer.JsonWriteRefused):
        lines = "".join(json_writer.dumps(entry) + "\n" for entry in entries)
        append_to_log(read_log(run, role["id"], role["attempt"]), lines)


def _path(value: Any, cwd: Path) -> Path:
    return _resolve_local(*_given(value, cwd))


def _given(value: Any, cwd: Path) -> tuple[Path, Path]:
    """A path as the reviewer gave it, made absolute against `cwd` and normalized by its text alone, before anything
    resolves it: the spelling `_check_snapshot` judges, since resolving may give a left-out name the kept file's; and
    the same path made absolute but not normalized, each `..` in it one `_refuse_stepping_out` allowed."""
    try:
        value = READ.string(value, "the path")
    except FieldError as exc:
        raise Denied("give an absolute path inside the review run") from exc
    # Git Bash names a drive as /c/, which only Windows means; elsewhere /c/ is a directory of its own.
    path = Path(from_shell_path(value))
    if not path.is_absolute():
        path = cwd / path
    _refuse_stepping_out(path)
    return Path(os.path.normpath(path)), path


# A path part Windows reads as `..`: two dots, then only the dots and spaces it drops from the end of a part.
WINDOWS_DOT_DOT = re.compile(r"\.\.[. ]*")


def _refuse_stepping_out(path: Path) -> None:
    """Deny, by its text alone, an absolute path in which a `..` steps back out of a folder that does not lie strictly
    inside the folder holding this skill (`SKILLS_FOLDERS`), the folder itself included, whose parent is no longer one
    only the user can write: a link there could make the folder the `..` names by following it another than the one
    its text names. The folder a `..` steps out of is the path before it, normalized by its text.

    A part Windows reads as `..`, as it drops the trailing dots and spaces of a part, such as `.. `, `...`, or `.. .`,
    is denied wherever it stands, on every platform: the text reading takes it for a name, and on Windows it steps out
    of the folder before it."""
    folder = Path(path.anchor)
    for part in path.parts[1:]:
        if part != ".." and WINDOWS_DOT_DOT.fullmatch(part):
            raise Denied(f"give the path without {part!r}, which Windows reads as '..': {path} holds it")
        if part != "..":
            folder /= part
            continue
        if not any(within(folder, root, strict=True) for root in SKILLS_FOLDERS):
            raise Denied(
                f"give the path without '..': {path} steps back out of {folder}, and a link there could name another "
                "folder than its text does"
            )
        folder = folder.parent


def _resolve_local(path: Path, given: Path | None = None) -> Path:
    """Resolve a normalized path only once its text shows it local and under `local_roots`. Resolving a network path
    to a host that does not answer blocks for longer than the hook's timeout, and Claude Code lets a call through when
    its hook times out, so such a path is denied by its text alone. So is one holding a NUL, which Windows resolves
    without an error to a path no check below would match. Where the path was `given` with a `..`, which
    `_refuse_stepping_out` allowed only in the folder holding this skill, the given path is resolved too, following
    each link before the `..` after it, and denied unless both name one path as its file system compares them; on
    Windows, which reads every `..` by its text, they always do."""
    if any("\0" in str(one) for one in (path, given)):
        raise Denied("give the path without a NUL, which no file name holds")
    if NETWORK_OR_DEVICE.match(str(path)):
        raise Denied(f"give a local path, not a network or device path; {path} is one")
    if not any(within(path, root) for root in local_roots()):
        raise Denied(f"give an absolute path inside your review run folder; {path} is outside every folder it may use")
    resolved = resolved_path(path)
    if given is not None and ".." in given.parts and path_key(resolved_path(given)) != path_key(resolved):
        raise Denied(
            f"give the path without '..': {given} names another folder through a link than its text does, {path}"
        )
    return Path(os.path.normpath(resolved))


def _same(first: Path, second: Path) -> bool:
    """Whether `first`, a path the reviewer gave, is `second`, a path the run or this skill holds, by its exact
    spelling, part by part, neither normalized: a part differing only in the case of ASCII letters matches where the
    directory holding `second`'s part folds case, and one differing in any other letter's case or in Unicode
    normalization only where that directory finds one entry under both names, so a spelling its file system takes as
    another folder, such as the Kelvin sign for `K` on NTFS, never matches; only `second` is asked."""
    return same_parts(first.parts, second.parts)


def run_root(path: Path) -> Path | None:
    """Discover a run for a first prompt read or an explicit command root, never for a claimed source read: the
    outermost `code-review-run-*` folder holding `run.json` under the temporary directory, which prepare made. A pull
    request's snapshot can hold a folder of that shape, so one inside another run's tree is denied, never a run. The
    check for `run.json` is `atomic_file.present_when_replaced`'s, since `check`, `next_role`, and finalize replace the
    file while the guard reads it, so on Windows a run whose name is hidden for a moment is never denied as no run."""
    temporary = temporary_roots()
    runs = [
        candidate
        for candidate in (path, *path.parents)
        if candidate.name.startswith(RUN_PREFIX)
        and any(within(candidate, root) for root in temporary)
        and atomic_file.present_when_replaced(candidate / RUN_FILE, other_is_absent=True)
    ]
    if len(runs) > 1:
        raise Denied(f"{runs[0]} sits inside the review run {runs[-1]}, so it is not a review run")
    return runs[-1] if runs else None


def _roles(run: Path) -> list[dict[str, Any]]:
    """The roles a prepared run's `run.json` names, each with its ID, prompt file, and result file, and, as `attempt`,
    its current attempt, which `attempts` gives every role, from the same read, so a claim is bound to the attempt
    whose prompt it read: a run of another schema version than RUN_SCHEMA_VERSION, as a review run or a
    `review-insights` synthesis run an earlier release made, each refused naming the remedy for its kind, or one with no
    whole number of attempts for a role, cannot be read. Every read of run.json here is marked `replaced`, since `check`
    replaces the file while the guard reads it."""
    try:
        state = json_reader.read_file(run / RUN_FILE, replaced=True)
    except (OSError, ValueError) as exc:
        raise _unread_run(run, exc) from exc
    try:
        read = READ.json_object(state, "run")
        refusal = (
            synthesis_run_refusal(run, read)
            if _stages_a_synthesis(read)
            else run_version_refusal(run, READ.integer(read.get("schema_version"), "run.schema_version"))
        )
        if refusal is not None:
            raise Denied(f"the review run {run} could not be read: {refusal}")
        roles = READ.array(read.get("roles"), "run.roles", _role)
        attempts = READ.json_object(read.get("attempts"), "run.attempts")
        for role in roles:
            role["attempt"] = READ.integer(attempts.get(role["id"]), f"run.attempts.{role['id']}", minimum=0)
    except FieldError as exc:
        raise _unread_run(run, exc) from exc
    return roles


def run_version_refusal(run: Path, version: int) -> str | None:
    """Why a run whose run.json gives schema `version` is not read by this release, or None for this release's own:
    one below it an earlier release prepared, naming the remedy, and one above it no run this release prepares."""
    if version < RUN_SCHEMA_VERSION:
        return f"the run {EARLIER_RUN}"
    if version != RUN_SCHEMA_VERSION:
        return f"{run} is not a prepared review run"
    return None


def synthesis_run_refusal(run: Path, state: Mapping[str, Any]) -> str | None:
    """Why a `review-insights` synthesis run whose run.json holds `state` is not read by this release, or None for this
    release's own, each reason naming its remedy, running report again: one that names no schema version, as every
    earlier release staged, or one below this release's, was staged by an earlier release, and one above it, or one
    whose version is no whole number, is no run this release stages."""
    if "schema_version" not in state:
        return EARLIER_SYNTHESIS
    version = state["schema_version"]
    if type(version) is not int:
        return f"the synthesis run {run} names no whole schema version; run report again"
    if version < RUN_SCHEMA_VERSION:
        return EARLIER_SYNTHESIS
    if version != RUN_SCHEMA_VERSION:
        return f"{run} is not a synthesis run this release staged; run report again"
    return None


def _stages_a_synthesis(state: Mapping[str, Any]) -> bool:
    """Whether a run.json describes a `review-insights` synthesis run: one whose role declares its `self_check`, which
    no review run's role does, as `_load_claim` and `_check_bash` tell the two apart."""
    roles = state.get("roles")
    return isinstance(roles, list) and any(isinstance(role, dict) and "self_check" in role for role in roles)


def _unread_run(run: Path, error: Exception) -> Denied:
    """The denial of a read when the run's `run.json` could not be read, naming why on one bounded line: the operating
    system's reason, or what the JSON reader or the field reader refused. It changes no decision, only what the
    denial says."""
    said = error.strerror if isinstance(error, OSError) and error.strerror else str(error)
    return Denied(f"the review run {run} could not be read: {reason_line(said) or type(error).__name__}")


def _role(value: Any, path: str) -> dict[str, Any]:
    """One role of a run: its ID, prompt file, and result file, each a non-empty string, the self-check it declares,
    when it declares one, the paths it may read, a non-empty list of them, when the run withholds a pull-request text
    from it, its diff, the DIFF_FILE whose reads the PostToolUse hook counts, when it reviews one, and the files of
    each retry check may hand out, when it names them."""
    role = READ.json_object(value, path)
    for field in ("id", "prompt_file", "result_file"):
        READ.string(role.get(field), f"{path}.{field}")
    if "self_check" in role:
        READ.string(role["self_check"], f"{path}.self_check")
    if "reads" in role:
        READ.array(role["reads"], f"{path}.reads", READ.string, nonempty=True)
    if "diff_file" in role:
        READ.string(role["diff_file"], f"{path}.diff_file")
    if "retries" in role:
        READ.array(role["retries"], f"{path}.retries", READ.json_object)
    return role


def claims_location() -> Path:
    """Where the claims folder lies: `CLAIMS` when a caller set it, and the user's own folder otherwise."""
    return private_folder.location(CLAIMS_NAME) if CLAIMS is None else CLAIMS


def claims_folder() -> Path:
    """The claims folder, made owner only when it is missing; the call is denied, naming why, when no temporary
    directory can be found to hold it, and unless it is a folder only this user owns and can write, so no claim is read
    from or written to a folder another account could change."""
    try:
        claims = claims_location()
    except OSError as exc:
        raise Denied(
            f"the reviewer claims folder cannot be found: {exc}; set TMPDIR to a folder you can write"
        ) from exc
    try:
        return private_folder.ensure(claims)
    except private_folder.UnsafeFolderError as exc:
        raise Denied(f"the reviewer claims folder is not yours alone: {exc}") from exc
    except OSError as exc:
        raise Denied(f"the reviewer claims folder {claims} cannot be used: {exc}") from exc


def _load_claim(agent: str) -> Claim | None:
    """The run and role this agent claimed, with the run's other roles as the role's `others`, or None when it has
    claimed none.

    A claim that does not parse, or holds a field of the wrong kind, denies its agent's calls while it is there,
    naming the remedy, a fresh reviewer, rather than reading as no claim: no call can be judged against it, and an
    older guard beside this one may still be writing it in two steps. `_prune_claims` retires it once it is old, so
    its agent stays denied: a claim that was whole once may have let that agent read what a pull request holds."""
    claims = claims_folder()
    try:
        claim = json_reader.read_file(claims / f"{agent}.json")
    except FileNotFoundError:
        _refuse_retired(claims, agent)
        return None
    except (OSError, ValueError) as exc:
        raise Denied(UNREADABLE_CLAIM) from exc
    try:
        for key in ("run", "role"):
            READ.string(READ.json_object(claim, "claim").get(key), f"claim.{key}", empty=True)
        if "attempt" not in claim:  # an earlier release's guard made it, binding it to a prompt rather than an attempt
            raise Denied(EARLIER_CLAIM)
        attempt = READ.integer(claim["attempt"], "claim.attempt", minimum=0)
    except FieldError as exc:
        raise Denied(UNREADABLE_CLAIM) from exc
    run = Path(claim["run"])
    roles = _roles(run)
    role = next((role for role in roles if role["id"] == claim["role"]), None)
    if role is None:
        raise Denied(f"the review run no longer has the role {claim['role']}")
    if role["attempt"] != attempt:  # the run moved past the attempt this reviewer claimed
        raise Denied(SPENT if "self_check" in role else SET_ASIDE)
    role["others"] = [other for other in roles if other is not role]
    return run, role


def _refuse_retired(claims: Path, agent: str) -> None:
    """Deny the call of an agent whose claim a prune retired. It is read after the claim is found missing, and a prune
    moves a claim by one rename, so at every moment one of the two names is there. Anything but a file or nothing at
    the retired name, or a name that cannot be examined, denies too, since the agent may be one that was retired."""
    reason = file_presence.refusal_reason(claims / RETIRED_FOLDER / f"{agent}.json")
    if reason == file_presence.MISSING:
        return
    if reason is None:
        raise Denied(RETIRED)
    raise Denied(f"this reviewer's retired claim {reason}, so the guard cannot tell whether its run is gone")


def _prune_claims(claims: Path) -> None:
    """Retire each claim in `claims`, the folder claims_folder found the user's own, whose run is gone: finalize
    removes a run's folder, run.json with it; and each that does not parse, or holds a field of the wrong kind, once
    its modification time is `UNREADABLE_CLAIM_AGE` old. A younger one is kept, since an older guard beside this one
    may still be writing it in two steps. A retired claim is moved into `RETIRED_FOLDER`, where `_load_claim` finds
    it and denies its agent every call, so an agent that may have read a pull request's content never makes a first
    read again; a folder that cannot be made, or a move that fails, keeps the claim where it is, which denies the agent
    as one whose run cannot be read. A claim whose run.json it cannot stat, or finds something else in place of, is
    kept: the error leaves it, as one it cannot read or stat is.

    A copy a killed create left beside a claim, or one a made claim's create could not remove, named `LEFTOVER_COPY`,
    is never read as one, and is removed once it is `LEFTOVER_COPY_AGE` old.

    A prune removes or retires only the file it judged, so a claim made after it judged the path is never removed. It
    holds the lock of `PRUNE_LOCK` throughout, so no other guard prunes meanwhile: only a prune removes a claim, and a
    create never replaces one, so while the lock is held nothing can put a newer claim where a judged one is. A guard
    that finds the lock held leaves the prune to its holder, and one whose lock cannot be opened, or is refused for a
    reason that may pass, leaves it to a later claim; pruning is only clearing away, so neither denies the call. A file
    system that offers no lock at all lets no guard hold it, so each prunes unlocked there. Each removal is checked
    too: `_prune` removes a file only while its path still names the one judged. Where no lock holds, as on such a
    file system or beside an older guard, which prunes unlocked, that check is all that keeps a newer claim, and a
    claim removed and remade at the path between the check and the removal is still removed; an older guard's own
    prune, which checks nothing, can still remove a newer claim at any time after it judged the path.

    A copy is judged by its age from its path's status before it is opened, and a younger one is never opened: Windows
    refuses to remove a file's name while a handle without delete sharing holds it open, so opening a copy a create is
    still using would keep that create from removing its copy's name, and deny its call."""
    lock = claims / PRUNE_LOCK
    descriptor: int | None = None
    try:
        descriptor = file_lock.take(lock)
    except file_lock.FileLockError as exc:
        if not exc.unsupported:
            return
        # No guard can hold a lock the file system does not offer, so the file is no one's.
        with contextlib.suppress(OSError):
            lock.unlink()
    except OSError:
        return
    else:
        if descriptor is None:
            return
    try:
        for path in file_presence.matching(claims, "*.json"):
            _prune(path, _stale_claim)
        for path in file_presence.matching(claims, LEFTOVER_COPY):
            if _is_old_copy(path):
                _prune(path, _old_copy)
    finally:
        if descriptor is not None:
            file_lock.release(descriptor, lock)


# What a prune does with a file it judged: keep it, remove it, or retire it.
KEEP, REMOVE, RETIRE = "keep", "remove", "retire"


def _prune(path: Path, stale: Callable[[os.stat_result, BinaryIO], str]) -> None:
    """Remove or retire `path` as `stale`, given the status and the open content of the file there, judges it, and
    only while `path` still names that file, so a file put at `path` after the judgment is kept. The file is held open
    from the judgment to the comparison, so its identity is never reused for another meanwhile, and closed before the
    removal or the move, which Windows refuses while a handle without delete sharing holds it. Any OSError keeps the
    file."""
    with contextlib.suppress(OSError):
        file_presence.is_present(path)  # NotAFile, kept, for a FIFO whose open would wait for a writer
        with path.open("rb") as handle:
            judged = os.fstat(handle.fileno())
            verdict = stale(judged, handle)
            if verdict == KEEP or not os.path.samestat(judged, path.lstat()):
                return
        if verdict == RETIRE:
            _retire(path)
        else:
            path.unlink()


def _retire(claim: Path) -> None:
    """Move a claim whose run is gone, or that is unreadable and old, into `RETIRED_FOLDER`, made owner only inside
    the user's own claims folder, by one rename, so its agent's claim is never missing from both names. An OSError
    keeps the claim."""
    retired = claim.parent / RETIRED_FOLDER
    with contextlib.suppress(FileExistsError):  # a file in its place fails the move below
        retired.mkdir(mode=0o700)
    claim.replace(retired / claim.name)


def _stale_claim(status: os.stat_result, content: BinaryIO) -> str:
    """What a prune does with a claim: retire one whose run's run.json is gone, and one that does not parse, or holds
    a field of the wrong kind, once its modification time is `UNREADABLE_CLAIM_AGE` old, and keep any other.
    The check for the run's `run.json` is `atomic_file.present_when_replaced`'s, since `check` replaces the file while
    another agent's first read prunes claims, so on Windows a live reviewer's claim is never pruned for a name hidden
    for a moment. A run whose folder is gone, as finalize leaves it, is gone at once, never waited out: a replace hides
    a file's name, never its run's folder, so a prune of many finished runs' claims stays within the hook's time."""
    try:
        claim = json_reader.loads(content.read().decode("utf-8"))
        run = READ.string(READ.json_object(claim, "claim").get("run"), "claim.run", empty=True)
    except (ValueError, FieldError):
        return RETIRE if time.time() - status.st_mtime >= UNREADABLE_CLAIM_AGE else KEEP
    folder = Path(run)
    try:
        if not file_presence.is_directory(folder):
            return RETIRE
    except file_presence.NotADirectory:
        return RETIRE
    return KEEP if atomic_file.present_when_replaced(folder / RUN_FILE) else RETIRE


def _is_old_copy(path: Path) -> bool:
    """Whether the copy at `path`, by its own status, without opening it, is `LEFTOVER_COPY_AGE` old; one that cannot
    be statted is not."""
    try:
        return _leftover_copy(path.lstat())
    except OSError:
        return False


def _leftover_copy(status: os.stat_result) -> bool:
    """Whether a copy beside the claims is one a killed create left: `LEFTOVER_COPY_AGE` old."""
    return time.time() - status.st_mtime >= LEFTOVER_COPY_AGE


def _old_copy(status: os.stat_result, _content: BinaryIO) -> str:
    """What a prune does with a copy beside the claims: remove one a killed create left, and keep any other."""
    return REMOVE if _leftover_copy(status) else KEEP


def _claim(agent: str, path: Path, *, stops: bool = False) -> None:
    """Bind this agent to the role whose prompt it reads first, by reserving the attempt's read log and then creating
    its claim whole or not at all. One attempt is one reviewer's: a first read of the prompt of an attempt whose log is
    already there is denied, naming ANOTHER_REVIEWER, so a second reviewer started on an attempt reads nothing and
    claims nothing, and the first's reads and result stand. The log is reserved before the claim is made, so of two
    agents racing for one attempt only the one whose exclusive create made the log, or, where the run folder has no
    hard links, its `reservation_marker`, claims it; a pre-check of the log would let both through. When two first
    calls of one agent race, the one that finds the log reserved is judged against the agent's claim once that is in
    place, as a later read, and denied while it is not, which the agent's next read mends.

    With `stops`, as the agent's tracked command passes it, the log's first entry is STOPS_ENTRY, telling check that
    this reviewer's end will be marked, so check may wait for it.

    A create that fails before its claim is in place leaves none and denies the call, naming the error, and removes the
    log it reserved, so the next first read claims anew; where the file system refuses the hard link the claim is put
    in place by, the denial names the remedy too. One that finds the agent's claim already in place removes its
    reservation too, and judges the read against that claim. One that put its claim in place but could not remove the
    copy it wrote it through (`UnfinishedCopyError` with `made` set), as where a file system refuses that removal while
    another reader, another guard's prune or this agent's parallel first read, holds the claim open past the create's
    retries, holds as a claim made whole does: it keeps the role's read log and allows the call, and the copy, which no
    reader takes for a claim, is left for the prune of leftover copies. One an interrupt ended once its claim was in
    place still denies the call, keeping the log, since the claim holds and the reviewer's next read is judged against
    it."""
    run = run_root(path)
    role = None if run is None else next((r for r in _roles(run) if _same(path, Path(r["prompt_file"]))), None)
    if run is None or role is None:
        raise Denied(f"{FIRST}; {path} is not a reviewer prompt")
    # Serialized before the claim is created, so a run path the JSON writer refuses leaves no claim behind: the
    # refusal fails the guard's evaluation, which denies the call. The attempt read with the prompt binds the claim.
    claim = json_writer.dumps({"run": str(run), "role": role["id"], "attempt": role["attempt"]})
    claims = claims_folder()
    _prune_claims(claims)
    target = claims / f"{agent}.json"
    try:
        made = _start_log(run, role["id"], role["attempt"], stops=stops)
    except AttemptHeld:
        _judge_as_claimed(agent, path, Denied(ANOTHER_REVIEWER.format(role=role["id"])))
        return
    try:
        atomic_file.create_bytes(target, claim.encode("utf-8"), mode=0o600)
    except FileExistsError:
        _drop_log(made)
        _judge_as_claimed(agent, path, Denied(UNREADABLE_CLAIM))
    except atomic_file.UnfinishedCopyError as exc:
        if not exc.made:
            _drop_log(made)
            raise Denied(_unmade(target, exc)) from exc
        if not isinstance(exc.failure, OSError):
            raise Denied(
                f"this reviewer's claim is made, but the copy it was written through is left; {FIRST}"
            ) from exc
    except OSError as exc:
        _drop_log(made)
        raise Denied(_unmade(target, exc)) from exc
    except BaseException:
        if not _may_hold(target, claim):
            _drop_log(made)
        raise


def _may_hold(target: Path, claim: str) -> bool:
    """Whether the claim file `target` holds `claim`, as an interrupted create may have left it: False for none and
    for another, and True for one that cannot be read, which may be this one."""
    try:
        return bool(json_reader.read_file(target) == json_reader.loads(claim))
    except (FileNotFoundError, ValueError):
        return False
    except OSError:
        return True


def _judge_as_claimed(agent: str, path: Path, unclaimed: Denied) -> None:
    """Judge a first read of a prompt as any later read of the role this agent already claimed is, its `reads` and the
    run's restricted paths included, or raise `unclaimed` when the agent holds no claim. A prompt never lies in the
    snapshot, so its resolved path is the spelling judged."""
    claimed = _load_claim(agent)
    if claimed is None:
        raise unclaimed
    _check_allowed("Read", path, claimed, path)


def _unmade(target: Path, error: OSError) -> str:
    """Why a claim the create left unmade at `target` denies its call: the error, and, where the file system refused
    the hard link that puts a claim in place, which `atomic_file.create_bytes` raises with an errno of
    `NO_HARD_LINK_ERRNOS` naming `target`, the remedy."""
    reason = f"this reviewer's claim could not be made: {error}"
    if error.errno in atomic_file.NO_HARD_LINK_ERRNOS and error.filename == str(target):
        reason += f"; {NO_HARD_LINKS.format(folder=target.parent.parent)}"
    return reason


def _check_in_run(tool: str, path: Path, run: Path, reads: list[str] | None = None) -> None:
    """The path lies in the suite's references or the run; for a role the run withholds a pull-request text from, in
    the references or one of the paths its `reads` names, each of which lies in the run."""
    if within(path, resolved_path(REFERENCES)):
        return
    if reads is None:
        if within(path, resolved_path(run)):
            return
        raise Denied(f"{tool} may only look inside your own review run folder; {path} is outside it")
    allowed = [resolved_path(read) for read in reads]
    if within(path, resolved_path(run)) and any(within(path, root) for root in allowed):
        return
    raise Denied(f"{tool} may only look at the inputs your prompt names; {path} is not one of them")


def _check_results(tool: str, path: Path, claim: Claim) -> None:
    """Refuse `path` where it may be, or be a folder holding, the result of another role of the run, which may quote a
    text the claimed role is withheld: each attempt's, every file kept beside it, and the result finalize assembles
    from every role's. Each role's own lie in the run's work folder, so a path apart from that folder is judged by it
    alone."""
    run, role = claim
    if not role["others"]:
        return
    results = [assembled_result(resolved_path(run))]
    work = resolved_path(run / "work")
    if may_lie_in(path, work) or may_lie_in(work, path):
        results += [
            Path(attempt_files(work, other["id"], attempt)["result_file"])
            for other in role["others"]
            for attempt in range(max(other["attempt"], len(other.get("retries", []))) + 1)
        ]
    if any(holds_result(path, result) or may_lie_in(result, path) for result in results):
        raise Denied(
            f"{tool} may only look at the inputs your prompt names; {path} is or holds another reviewer's result. "
            "Search the source with the source-search command your prompt gives, and read each input at the path your "
            "prompt gives"
        )


def _restricted(run: Path) -> dict[str, list[str]]:
    """The run's restricted paths, each with the roles that may read it: a file of the run that only the roles given
    the text it holds may read, such as the closing issues."""
    try:
        state = READ.json_object(json_reader.read_file(run / RUN_FILE, replaced=True), "run")
        restricted = READ.json_object(state.get("restricted", {}), "run.restricted")
        return {
            READ.string(path, "a key of run.restricted"): READ.array(roles, f"run.restricted.{path}", READ.string)
            for path, roles in restricted.items()
        }
    except (OSError, ValueError, FieldError) as exc:
        raise _unread_run(run, exc) from exc


def _check_allowed(tool: str, path: Path, claim: Claim, given: Path, pattern: str | None = None) -> None:
    """A read the claimed role may make of `path`, which the reviewer gave as `given`, with a Grep `glob` or Glob
    `pattern`: inside its run, or its `reads` when it has them, never into another role's result, a restricted path the
    run does not give the role, or a folder holding either, and below its snapshot only a path the snapshot holds,
    spelled exactly."""
    run, role = claim
    _check_in_run(tool, path, run, role.get("reads"))
    for restricted, roles in _restricted(run).items():
        target = resolved_path(restricted)
        # Inside means refuse, so a spelling the run's file system may take as the restricted path's, such as the
        # long s APFS folds onto s, refuses too.
        if role["id"] not in roles and (may_lie_in(path, target) or may_lie_in(target, path)):
            raise Denied(f"{tool} may only look at the inputs your prompt names; {path} holds one it does not")
    _check_snapshot(tool, path, given, run, pattern)
    _check_results(tool, path, claim)


def _check_snapshot(tool: str, path: Path, given: Path, run: Path, pattern: str | None) -> None:
    """Refuse a path below the run's source snapshot that is not spelled exactly as its manifest holds a path.

    Below the snapshot a call may name only a file its manifest holds or can fetch, the manifest itself, or a folder
    on such a file's way, each spelled exactly as the manifest spells it. Any other spelling can open another file's
    bytes under its own name: a case-insensitive file system opens a left-out `name-collision` spelling, or the kept
    file in another case or normalization form, as the kept file; Windows opens `app/trailing.` or `app/trailing ` as
    `app/trailing`, and a short name such as `FOOIXT~1.TES` as the folder it shortens. An allowlist refuses each of
    them, and every spelling no one has listed, by one rule. The path is judged as the reviewer spelled it, its last
    names in `given`, and as it resolves, in `path`, since Windows resolves an alias to the kept file's name. So are
    the literal folders a Grep `glob` or a Glob `pattern` starts with (`_pattern_folders`), which a walk may open
    under the pattern's spelling. The snapshot itself, and a folder holding it, are not judged: a search of the whole
    snapshot walks only the names it holds. Only the paths the manifest holds are read from it, so a call costs no
    more for a manifest that leaves out many paths. A manifest that cannot be read denies the call, naming why, since
    no read of the snapshot can be judged without it. A path that may lie in the snapshot on some file system, though
    it does not spell the snapshot's folder as the snapshot does, such as `source` with its `s` as the long s, which
    APFS folds onto `s`, is refused, since its names below the snapshot cannot be judged as the manifest spells them.
    One spelling stays: on Windows, a left-out `unsafe-path` name that holds a backslash, such as `a\\b.txt`, is
    spelled exactly as the held `a/b.txt` its separators spell, so it opens that held file."""
    snapshot = resolved_path(run / SOURCE)
    folders = _pattern_folders(pattern) if pattern else []
    named = [(path, given)]
    if folders:
        named.append(
            (Path(os.path.normpath(path.joinpath(*folders))), Path(os.path.normpath(given.joinpath(*folders))))
        )
    spellings: list[str] = []
    for resolved, spelled in named:
        relative = relative_within(resolved, snapshot)
        if relative is None:
            # Inside means refuse: a spelling that may name the snapshot's folder, judged as given and as it
            # resolves, against the snapshot as the run names it and as it resolves.
            if any(may_lie_in(one, tree) for one in (resolved, spelled) for tree in (snapshot, run / SOURCE)):
                raise Denied(
                    f"{tool} may not open {spelled}: it may lie in the review's snapshot {run / SOURCE} but does not "
                    "spell the snapshot's folder as the snapshot does, and below the snapshot only a path its "
                    "manifest holds, spelled exactly, may be opened; name the snapshot's folder as the run spells it"
                )
        elif relative.parts:
            spellings += [relative.as_posix(), "/".join(spelled.parts[-len(relative.parts) :])]
    if not spellings:
        return
    try:
        held = snapshot_paths(run / SOURCE)
    except RuntimeContractError as exc:
        raise Denied(
            f"the manifest of the review's snapshot {run / SOURCE} could not be read, so no read of the snapshot can "
            f"be judged: {reason_line(str(exc))}"
        ) from exc
    allowed = {SOURCE_SNAPSHOT_MANIFEST, *(way for kept in held for way in _ways(kept))}
    for spelling in spellings:
        if spelling not in allowed:
            raise Denied(
                f"{tool} may not open {spelling}: the review's snapshot holds no file or folder spelled so, and below "
                "the snapshot only a path its manifest holds, spelled exactly, may be opened, since another spelling "
                "can open another file's bytes; review a path the snapshot leaves out from the diff, and name any "
                "other as the diff or a search of the whole snapshot spells it"
            )


def _pattern_folders(pattern: str) -> list[str]:
    """The folders a glob pattern names literally before its first wildcard, which a walk may open as they are
    spelled. The last name is not one: it only filters the names a folder lists. A negated pattern is judged as the
    folders it names, and a name holding a wildcard, a backslash, or nothing ends the literal folders."""
    names = pattern.removeprefix("!").split("/")[:-1]
    folders: list[str] = []
    for name in names:
        if not name or any(character in GLOB_SPECIAL for character in name):
            break
        folders.append(name)
    return folders


def _ways(relative: str) -> list[str]:
    """A path below the snapshot and each folder on its way, as the snapshot's manifest spells them."""
    names = relative.split("/")
    return ["/".join(names[:end]) for end in range(1, len(names) + 1)]


def _check_read(tool: str, tool_input: dict[str, Any], cwd: Path, claim: Claim | None) -> None:
    key = "file_path" if tool == "Read" else "path"
    given, absolute = _given(tool_input.get(key), cwd)
    path = _resolve_local(given, absolute)
    pattern: str | None = None
    if tool == "Glob":
        try:
            pattern = READ.string(tool_input.get("pattern"), "tool_input.pattern", empty=True)
        except FieldError as exc:
            raise Denied("Glob patterns must be relative to the run folder path, without '..'") from exc
        if ".." in pattern or PureWindowsPath(pattern).anchor or pattern.startswith("/"):
            raise Denied("Glob patterns must be relative to the run folder path, without '..'")
    elif tool == "Grep" and tool_input.get("glob") is not None:
        try:
            pattern = READ.string(tool_input.get("glob"), "tool_input.glob", empty=True)
        except FieldError as exc:
            raise Denied("a Grep glob must be a string") from exc
    if claim is None:
        raise Denied(f"{FIRST}; {path} is not a reviewer prompt")
    _check_allowed(tool, path, claim, given, pattern)
    _log_read(tool, path, claim)


def _check_write(tool_input: dict[str, Any], cwd: Path, claim: Claim) -> None:
    path = _path(tool_input.get("file_path"), cwd)
    result = claim[1]["result_file"]
    if not _same(path, _path(result, cwd)):
        raise Denied(f"write only your own result file, {result}; {path} is not it")


def _check_bash(tool_input: dict[str, Any], cwd: Path, claim: Claim) -> None:
    try:
        text = READ.string(tool_input.get("command"), "tool_input.command", empty=True).strip(COMMAND_PADDING)
    except FieldError:
        text = ""  # no command, which no allowed form matches
    declared = claim[1].get("self_check")
    if declared is not None:
        if text != declared:
            raise Denied("run no command except the self-check the prompt gives, exactly as written")
        return
    match = SELF_CHECK.match(text)
    if match is not None and _same(_path(match.group("script"), cwd), PIPELINE):
        _check_own_run(match, cwd, claim, "self-check")
        _check_own_attempt(match.group("attempt"), claim)
        return
    match = SOURCE_COMMAND.match(text)
    if match is not None and _same(_path(match.group("script"), cwd), SOURCE_SCRIPT):
        name = SOURCE_VALUES[match.group("command")]
        value = source_value(text)
        if value is None:
            _refuse_value_breaks(name, match.group("value"))
            raise Denied(
                f"give the {name} on one line between the command's single quotes, as the prompt gives it, as the "
                f"command's last word, with no single quote in it; {VALUE_BREAK_REMEDIES[name].format(form='.')}"
            )
        if name == "pattern" and DOLLAR_BEFORE_LETTER.search(value):
            raise Denied(
                "write each dollar sign in the pattern as [$], with no backslash, or last in a longer bracket "
                "expression: Claude Code asks before it runs a command in which a $ stands before a letter, even in "
                "single quotes"
            )
        _check_own_run(match, cwd, claim, match.group("command"))
        if match.group("command") == "source-search":
            # Counted as it is allowed, to the attempt this claim names: the process that runs the command cannot tell
            # which attempt started it, so it writes no log. A `source-file` fetch counts through the Read of the file
            # it prints, which is how a reviewer reaches its content.
            _append_entry(claim, search_entry("source-search"))
        return
    match = EARLIER_SOURCE_COMMAND.match(text)
    if (
        match is not None
        and _same(_path(match.group("script"), cwd), SOURCE_SCRIPT)
        and SOURCE_VALUES[match.group("command")] == match.group("option")
    ):
        name = match.group("option")
        raise Denied(
            f"give the {name} as a word of its own after --, as in -- '<{name}>'; a prompt that gives --{name}= is of "
            "a run an earlier release prepared, which has to be prepared again"
        )
    raise Denied("run no command except the self-check and source commands the prompt gives, exactly as written")


def quoted_value_refusal(value: str) -> str | None:
    """Why `value`, a script or run path, cannot stand in the double quotes of a command the guard allows, as
    QUOTED_VALUE holds it, naming each character that breaks them, or None when it can."""
    if re.fullmatch(QUOTED_VALUE, value):
        return None
    held = sorted({name for character, name in QUOTE_BREAK_NAMES.items() if character in value})
    if DOUBLE_BACKSLASH in value:
        held.append("two backslashes in a row")
    if held:
        return "holds " + " and ".join(held)
    return "ends in a backslash" if value else "is empty"


def unquotable_command_path(which: str, path: str | os.PathLike[str]) -> str | None:
    """Why no command a role's prompt gives could name `path`, the review `which` (`run` or `script`), so the run is
    refused before any reviewer starts, with the remedy, or None when it can: a command the guard then denied, or a
    shell ran with another path, would fail every source read and self-check, and the review would judge the change
    without them. A path the home folder puts the character in says so, since moving the run or the skills elsewhere
    under it would not help. The path is named as written, each backslash once, never as Python's repr spells it; a
    script prints the refusal through `single_line`, which keeps it on its line."""
    text = str(path)
    refusal = quoted_value_refusal(text)
    if refusal is None:
        return None
    remedy = (
        "set TMPDIR, or TEMP on Windows, to a folder whose path holds none, since prepare makes the run there"
        if which == "run"
        else "install the skills in a folder whose path holds none"
    )
    with contextlib.suppress(RelativeEnvironmentPath, OSError):  # no home folder can be found: the remedy stands alone
        home = absolute_home()
        held = quoted_value_refusal(str(home))
        if held is not None and within(text, home):
            remedy += f"; your home folder '{home}' {held} itself, so choose a folder outside it"
    return (
        f"the review {which} path '{text}' {refusal}, which a command's double quotes do not keep in Bash and "
        f"PowerShell, so no reviewer could run the commands its prompt gives; {remedy}"
    )


def _refuse_value_breaks(name: str, value: str) -> None:
    """Deny a source command whose path or pattern, `value` as it is written, holds a character no source command can
    carry, naming each one and the way around it: advice on spelling a single quote cannot get it through."""
    held = sorted({break_name for character, break_name in VALUE_BREAK_NAMES.items() if character in value})
    if held:
        # A . matches one byte, so it stands for no character outside ASCII.
        form = "." if "".join(VALUE_BREAKS.intersection(value)).isascii() else "(.{1,4})"
        raise Denied(
            f"the {name} holds {' and '.join(held)}, which no source command can carry; "
            f"{VALUE_BREAK_REMEDIES[name].format(form=form)}"
        )


def source_value(text: str) -> str | None:
    """The path or pattern of a source command, `text`, as Bash reads it: when the text is a source command whose last
    word, and only word after its role and `--`, is a single-quoted value of one line that holds none of VALUE_BREAKS,
    and bash_syntax reads it as one simple command with no redirection, pipeline, list, assignment, or expansion. None
    for any other text, and for text bash_syntax refuses. A word after the value, such as a comment, a glob, or
    PowerShell's --% or @args, needs a second single quote before the last, which no value holds.
    VALUE_BREAKS are read in the value alone: inside the double quotes of the script and the run both shells read a
    smart single quote as text, as QUOTED_VALUE and prepare's `unquotable_command_path` allow, and QUOTED_VALUE keeps
    a line break out of them; a NUL, which ends a program's argument, is refused anywhere in the command."""
    match = SOURCE_COMMAND.fullmatch(text)
    if match is None or VALUE_BREAKS.intersection(match.group("value")) or "\0" in text:
        return None
    try:
        tree = bash_syntax.parse(text)
    except bash_syntax.BashSyntaxError:
        return None
    if len(tree.items) != 1 or tree.items[0][1]:
        return None
    and_or = tree.items[0][0]
    if and_or.rest or and_or.first.negated or len(and_or.first.commands) != 1:
        return None
    command = and_or.first.commands[0]
    if not isinstance(command, bash_syntax.Simple) or command.redirects or not command.words:
        return None
    for word in command.words:
        if word.assignment is not None or word.substitutions or any(part.kind != "text" for part in word.parts):
            return None
    value: str = bash_syntax.word_text(command.words[-1])
    if not value or value != match.group("value"):
        return None
    return value


def _check_own_run(match: re.Match[str], cwd: Path, claim: Claim, name: str) -> None:
    """The command, named `name` in a denial, names the reviewer's own review run folder and role."""
    run = _path(match.group("run"), cwd)
    root = run_root(run)
    if root is None or not _same(root, run):
        raise Denied(f"the {name} must name the review run folder")
    if not _same(run, claim[0]) or match.group("role") != claim[1]["id"]:
        raise Denied(f"the {name} must name your own role and review run")


def _check_own_attempt(given: str | None, claim: Claim) -> None:
    """The self-check names the attempt the reviewer claimed as its prompt names it: none for attempt 0, and for a
    retry its attempt as `str` spells it, compared as text, so no other spelling or attempt is run."""
    attempt = claim[1]["attempt"]
    if given != (str(attempt) if attempt else None):
        raise Denied("the self-check must name your own attempt, as your prompt gives it")


def _check(tool: str, tool_input: dict[str, Any], cwd: Path, agent: str, *, stops: bool = False) -> None:
    claim = _load_claim(agent)
    if claim is None and tool == "Read":
        _claim(agent, _path(tool_input.get("file_path"), cwd), stops=stops)
    elif tool in READ_TOOLS:
        _check_read(tool, tool_input, cwd, claim)
    elif claim is None:
        raise Denied(FIRST)
    elif tool in WRITE_TOOLS:
        _check_write(tool_input, cwd, claim)
    else:
        _check_bash(tool_input, cwd, claim)


class _Manifest(enum.Enum):
    """The one value FROM_MANIFEST, which tells a hook's call to read the plugin it runs from from the manifest."""

    READ = "read"


FROM_MANIFEST = _Manifest.READ


def reviewer_agent_type(plugin: str | None) -> str:
    """The subagent type a reviewer role starts as: the deployed agent's name, or a plugin's namespaced one."""
    return REVIEWER if plugin is None else f"{plugin}:{REVIEWER}"


def _another_agents_call(event: dict[str, Any], plugin: str) -> bool:
    """Whether a call the plugin's hook sees is the main session's or another agent's, which the guard leaves alone.
    Denied when it is a subagent's whose type the event does not give."""
    if event.get("agent_id") in (None, ""):
        return True
    agent_type = event.get("agent_type")
    if not isinstance(agent_type, str) or not agent_type:
        raise Denied("the hook event names a subagent but not its type, so the guard cannot tell a reviewer apart")
    return agent_type != reviewer_agent_type(plugin)


def _runs_from(plugin: str | _Manifest | None) -> str | None:
    """The plugin a call names, or, for FROM_MANIFEST, the one plugin_name reads from the manifest now: a manifest it
    cannot read raises its ValueError, naming the manifest and why."""
    return plugin_name() if plugin is FROM_MANIFEST else plugin


def decide(event: dict[str, Any], plugin: str | _Manifest | None = FROM_MANIFEST, *, stops: bool = False) -> str | None:
    """The reason to deny this tool call, or None to allow it. `plugin` is the plugin the guard runs from, whose
    hook sees every session's calls, or None for the deployed agent's own hook; FROM_MANIFEST, the default, reads it
    from the plugin's manifest, and a manifest that cannot be read denies every call the guard holds, naming why, since
    the guard cannot tell whether the caller is the plugin's reviewer. `stops` is whether the hook's command passed
    STOPS_ARGUMENT, so a claim this call makes marks its log for the Stop hook's end mark."""
    tool = READ.string(event.get("tool_name", ""), "hook event.tool_name", empty=True)
    if tool not in READ_TOOLS | WRITE_TOOLS | {"Bash"}:
        return None
    try:
        try:
            plugin = _runs_from(plugin)
        except ValueError as exc:
            raise Denied(f"the guard cannot tell which plugin it runs from: {exc}") from exc
        if plugin is not None and _another_agents_call(event, plugin):
            return None
        try:
            tool_input = READ.json_object(event.get("tool_input"), "hook event.tool_input")
        except FieldError as exc:
            raise Denied("the tool input could not be read") from exc
        try:
            agent = READ.string(event.get("agent_id"), "hook event.agent_id")
        except FieldError:
            agent = ""
        if not AGENT_ID.fullmatch(agent):
            raise Denied("the hook event carries no agent ID, so the guard cannot tell which reviewer is calling")
        cwd = READ.optional(READ.string, event.get("cwd"), "hook event.cwd", empty=True)
        _check(tool, tool_input, Path(cwd or Path.cwd()), agent, stops=stops)
    except Denied as exc:
        return f"Code-review reviewer boundary: {exc}."
    return None


def count_diff_read(event: dict[str, Any], plugin: str | _Manifest | None = FROM_MANIFEST) -> None:
    """Append the diff entries, and any unmatched entry, to the read log of the attempt the calling reviewer claimed,
    for a Read of its own role's diff, from what Claude Code's tool response says the Read returned; do nothing for any
    other call. A call of
    another agent, as the plugin's hook sees every session's, an unclaimed agent, and a claim that cannot be loaded
    count nothing: the PostToolUse hook never decides anything, so a denial `_load_claim` or `_another_agents_call`
    raises only leaves the read uncounted, and so does a plugin manifest that cannot be read, as `decide` denies the
    Read itself."""
    try:
        plugin = _runs_from(plugin)
    except ValueError:
        return
    try:
        if event.get("tool_name") != "Read" or (plugin is not None and _another_agents_call(event, plugin)):
            return
        agent = event.get("agent_id")
        if not isinstance(agent, str) or not AGENT_ID.fullmatch(agent):
            return
        claim = _load_claim(agent)
        if claim is None:
            return
        entries = _diff_entries(event, claim)
    except (Denied, OSError):
        return
    if entries:
        _append_entries(claim, entries)


def _diff_entries(event: dict[str, Any], claim: Claim) -> list[dict[str, list[int]]]:
    """The log entries a Read of the claimed role's diff earns, from the tool response: an unmatched entry for a first
    line it returned as neither decoding of the diff's line, then a diff entry for each run of lines it returned whole,
    each with the diff's line count as Read numbered it. None for a Read of another file, a role with no diff, a
    response that is not the text of that file, or one whose numbers are not whole numbers in order. A Read that
    returned no line counts none.

    A Read that numbered the diff as its line feeds do is credited each line whose text in the response is one whole
    decoding of the diff's line, as `_diff_lines` gives them, each line on its own: a line Read gave in part, as Claude
    Code gives one when it cuts a whole read past its token cap inside a line it cannot page and still numbers that line
    as returned, is one the reviewer did not read, whatever cut it, and a line it gave otherwise is not counted either,
    but neither stops the lines after it. A cut that is the other decoding whole is credited: the reviewer was given
    the line whole in that decoding. The Read's first line, given as neither decoding, is unmatched only when the
    response holds text at all; a line merely missing from it, past the text a cut response holds, is not. A Read that
    numbered the diff otherwise is logged as it numbered it, its lines not the diff's, which check and finalize credit
    nothing for, and none of its lines is unmatched. The diff is read once for each Read of it that a claimed reviewer
    makes, and a diff that cannot be read raises OSError, which leaves the Read uncounted."""
    diff = claim[1].get("diff_file")
    tool_input, response = event.get("tool_input"), event.get("tool_response")
    if not isinstance(diff, str) or not isinstance(tool_input, dict) or not isinstance(response, dict):
        return []
    cwd = Path(event["cwd"]) if isinstance(event.get("cwd"), str) and event["cwd"] else Path.cwd()
    target = _path(diff, cwd)
    file = response.get("file")
    if response.get("type") != "text" or not isinstance(file, dict):
        return []
    if not all(_same(_path(named, cwd), target) for named in (tool_input.get("file_path"), file.get("filePath"))):
        return []
    first, count, total = (_whole(file.get(key)) for key in ("startLine", "numLines", "totalLines"))
    if first is None or count is None or total is None or count < 1 or first < 1 or first + count - 1 > total:
        return []
    own = _diff_lines(target)
    if total != len(own):
        return [diff_entry(first, first + count - 1, total)]
    content = file.get("content")
    given = _read_lines(content)[:count] if isinstance(content, str) else []
    matched = [line in own[first - 1 + index] for index, line in enumerate(given)]
    entries = [unmatched_entry(first, total)] if isinstance(content, str) and content and not matched[0] else []
    start: int | None = None
    for index, whole in enumerate([*matched, False]):
        if whole and start is None:
            start = first + index
        elif not whole and start is not None:
            entries.append(diff_entry(start, first + index - 1, total))
            start = None
    return entries


# Each byte Windows-1252 leaves undefined, as `surrogateescape` gives it, mapped to its C1 code point, as WHATWG's
# windows-1252 decoder maps it; Python's cp1252 codec gives every other byte as WHATWG does.
WINDOWS_1252_UNDEFINED = {0xDC00 + byte: byte for byte in range(0x80, 0xA0)}


def windows_1252(data: bytes) -> str:
    """`data` decoded as WHATWG's windows-1252, which maps every byte: as Python's cp1252 codec decodes it, with each
    byte the codec leaves undefined, 0x81, 0x8D, 0x8F, 0x90, and 0x9D, given as the C1 code point of its value."""
    return data.decode("cp1252", errors="surrogateescape").translate(WINDOWS_1252_UNDEFINED)


def _diff_lines(diff: Path) -> list[tuple[str, str]]:
    """Each line of the diff as Claude Code's Read may give it, numbered at line feeds alone, each without one CR before
    its LF, and the first without a UTF-8 byte-order mark: decoded as UTF-8, with U+FFFD for a byte that is not, and as
    Windows-1252, as Claude Code on Windows may decode a UTF-8 file. No byte but LF decodes to LF in either, so both
    number the lines alike. A diff that cannot be read raises OSError, and something other than a file in its place
    `file_presence.NotAFile`, before anything opens it."""
    file_presence.is_present(diff)
    lines = [line.removesuffix(b"\r") for line in diff.read_bytes().split(b"\n")]
    lines[0] = lines[0].removeprefix(b"\xef\xbb\xbf")
    return [(line.decode("utf-8", errors="replace"), windows_1252(line)) for line in lines]


def _read_lines(text: str) -> list[str]:
    """`text`'s lines as Claude Code's Read numbers them: ended at a line feed alone, every other character, a lone
    CR, U+2028, and the rest that str.splitlines breaks at included, part of its line, and the empty line after a
    last line feed counted."""
    starts = line_starts(text, LINE_FEED)
    return [
        text[start:end] for start, end in zip(starts, [start - 1 for start in starts[1:]] + [len(text)], strict=True)
    ]


def _whole(value: object) -> int | None:
    """A tool response's number as a whole number, or None for anything else, a boolean included."""
    return value if type(value) is int else None


def post(stream: str) -> int:
    """Count the Read the PostToolUse event on `stream` reports, if it is one of a reviewer's diff. It prints nothing
    and returns 0 whatever happens: the Read has already run, and a read left uncounted is one `check` and `finalize`
    take as not read."""
    with contextlib.suppress(Exception):
        event = json_reader.loads(stream)
        if isinstance(event, dict):
            count_diff_read(event)
    return 0


def post_hook() -> int:
    """Answer the PostToolUse event on stdin, read as UTF-8 whatever the console's code page, as `post` does; a stream
    that cannot be read, bytes that are not UTF-8 among them, counts nothing."""
    try:
        stream = read_utf8_input()
    except (OSError, ValueError):
        return 0
    return post(stream)


def stop(stream: str, plugin: str | _Manifest | None = FROM_MANIFEST) -> int:
    """Mark the end of the reviewer the SubagentStop event on `stream` reports: append ENDED_ENTRY to the read log of
    the attempt its claim names, so check and wait-reviewers know that reviewer will write nothing more. It never
    decides anything: it prints nothing and returns 0 whatever happens, since a SubagentStop hook that prints a
    decision could keep the subagent running, and an event it cannot read, an agent that never claimed, another agent
    type under the plugin's hook, a plugin manifest that cannot be read, a claim it cannot read, or a log it cannot
    write marks nothing, which leaves the attempt running until it is overdue.

    The claim is read as it stands, not through `_load_claim`, which refuses one whose attempt the run has moved past:
    the reviewer check set aside marks the end of the attempt it claimed, never its retry's, whose log is the retry's
    own claim's. A claim the prune retired is read where it was moved, once its own name is found gone, so an attempt
    whose run.json a prune read as gone while the run stayed still gets its mark. Its run is one the prune found gone,
    which another account may have made again in a shared temporary directory, with a log there that links to a file
    of this user's, so a retired claim marks only a run whose folder `private_folder` finds this user's own, no link
    and written by no one else, and that holds its run.json (`_own_run`). A mark only appends to a log that is there,
    as every read's does, so it never shows a claim."""
    with contextlib.suppress(Exception):
        event = json_reader.loads(stream)
        plugin = _runs_from(plugin)
        if not isinstance(event, dict) or (plugin is not None and _another_agents_call(event, plugin)):
            return 0
        agent = event.get("agent_id")
        if not isinstance(agent, str) or not AGENT_ID.fullmatch(agent):
            return 0
        found = _stopped_claim(claims_folder(), agent)
        if found is None:
            return 0
        stored, retired = found
        claim = READ.json_object(stored, "claim")
        run = Path(READ.string(claim.get("run"), "claim.run"))
        role = READ.string(claim.get("role"), "claim.role")
        attempt = READ.integer(claim.get("attempt"), "claim.attempt", minimum=0)
        if ROLE_ID.fullmatch(role) and (not retired or _own_run(run)):
            append_to_log(read_log(run, role, attempt), json_writer.dumps(ENDED_ENTRY) + "\n")
    return 0


def _stopped_claim(claims: Path, agent: str) -> tuple[Any, bool] | None:
    """The claim of the agent that stopped, read from its own name, else, once that is found gone, from the name a
    prune retired it to, with whether it was retired; None for a claim at its own name that cannot be read, and a
    retired one that cannot be read raises, so neither marks anything."""
    try:
        return json_reader.read_file(claims / f"{agent}.json"), False
    except FileNotFoundError:
        pass  # a prune retired it, before or while this hook read it, or the agent never claimed
    except (OSError, ValueError):
        return None
    return json_reader.read_file(claims / RETIRED_FOLDER / f"{agent}.json"), True


def _own_run(run: Path) -> bool:
    """Whether `run`, a retired claim's run, is a folder `private_folder` finds this user's own, no link and written by
    no one else, that holds its run.json, so a mark of its log reaches no file of another account's making. A run it
    cannot stat, or whose run.json it cannot tell is there, raises, which `stop` takes as a mark it cannot make."""
    return private_folder.refusal(run, os.lstat(run), private_folder.user_id()) is None and (
        atomic_file.present_when_replaced(run / RUN_FILE)
    )


def stop_hook() -> int:
    """Answer the SubagentStop event on stdin, read as UTF-8 whatever the console's code page, as `stop` does; a
    stream that cannot be read, bytes that are not UTF-8 among them, marks nothing."""
    try:
        stream = read_utf8_input()
    except (OSError, ValueError):
        return 0
    return stop(stream)


def main(stream: str, *, stops: bool = False) -> int:
    try:
        try:
            # An event holding a lone surrogate is refused, so the call is denied: Claude Code opens such a path with
            # U+FFFD in its place, another path than the one the guard would judge.
            event = READ.json_object(json_reader.loads(stream), "hook event")
        except FieldError:
            event = None
        reason = "the hook event could not be read" if event is None else decide(event, stops=stops)
    except (Exception, KeyboardInterrupt) as exc:  # noqa: BLE001 - fail closed: an unevaluated call could read the wrong code
        reason = f"Code-review reviewer boundary: the guard could not evaluate this call ({type(exc).__name__})."
    if reason:
        # A reason JSON cannot carry, such as one quoting a resolved path whose name decoded to a lone surrogate,
        # gives way to UNWRITABLE_REASON, so a denial is always written: a FAILED line instead would block the call,
        # as the reviewer agent's hook declares onFailure: block, but give the model a hook error, not the reason.
        print(hook_decision.denial(reason, UNWRITABLE_REASON))
    return 0


def hook(*, stops: bool = False) -> int:
    """Answer the hook event on stdin, read as UTF-8 whatever the console's code page. A stream that cannot be read,
    such as bytes that are not UTF-8, is an unreadable event, and is denied like one, never left to the runner's FAILED
    line: Claude Code reads that as a hook error, which blocks the call where the reviewer agent's hook declares
    onFailure: block, but the denial is written so its reason reaches the model."""
    try:
        stream = read_utf8_input()
    except (OSError, ValueError):
        stream = ""
    return main(stream, stops=stops)


def entry() -> int:
    """Run the PostToolUse count when the one argument is `post`, the SubagentStop mark when it is `stop`, and else
    answer the PreToolUse event, marking a claim's log when the one argument is `stops`."""
    arguments = sys.argv[1:]
    if arguments == [POST_ARGUMENT]:
        return post_hook()
    if arguments == [STOP_ARGUMENT]:
        return stop_hook()
    return hook(stops=arguments == [STOPS_ARGUMENT])


if __name__ == "__main__":
    run_main(entry)
