"""Deploy skills into a throwaway home and check that Claude Code, Codex, and Copilot CLI find and run them.

Usage:
  python tools/runtime_canary.py [SKILL ...] [--runtime NAME ...] [--discovery-only] [--timeout SECONDS]
                                 [--codex-sandbox mxc|elevated|unelevated] [--attempts RUNS] [--keep-home]
  python tools/runtime_canary.py --changed-since [REF]
  python tools/runtime_canary.py --remove-home DIR

It first refuses, with FAILED "<reason>" before it makes a home, a checkout that follows another
repository's pull request, as tools/checkout_trust.py reads it: a branch whose upstream is a pull request's ref
(refs/pull/...), wherever it stands among several merge values, a remote other than origin, another ref that is not a
branch, or an empty name, a branch that sets its remote or its merge setting more than once, or a HEAD detached at a
commit no branch of origin holds, a pull request's head mirrored under refs/remotes/origin being no branch, since the
run deploys and runs the checkout's skills and fixture signed in as the user.

It makes a fresh home in the temporary directory, which ejryan89-skill-core's private_folder judges first: one another
account could rename, or replace a folder above, is FAILED "<reason>" naming it before anything is made there. It
deploys this checkout into the home with `deploy.py --canary-home`, which a linked worktree may do, then deploys the
fixture source in tests/fixtures/runtime-canary. That home is the only place anything is deployed. The home is then made
a git repository of its own, so no runtime reads project skills or agents from the folders above it, the shared
temporary directory among them, as Copilot CLI and Claude Code do from a folder outside any repository; a home git
cannot make one is FAILED "<reason>", which stops the run before any runtime starts. Each installed runtime then starts
with the home as its working directory, so it finds the deployed skills as project skills, and with a fixed prompt
naming one skill: the fixtures runtime-canary-probe and runtime-canary-expansion, then each SKILL given. It
prints one fact per line:

  HOME "<dir>"                                  the throwaway home, removed at the end unless the run failed
  DEPLOYED <source id>                          or DEPLOY_FAILED <source id> "<log>", which stops the run
  SKIPPED <runtime> "<reason>"                  the runtime is not installed where `deploy.py check` looks
  DISCOVERED <runtime> <skill> ["<path>"]       the runtime lists the canary's copy, enabled
  SHADOWED <runtime> <skill> "<path>"           it also lists another enabled copy, such as an installed adapter
  PROJECT_COPY <runtime> <skill> "<path>"       it lists the canary home's own deployed skill as a project skill
  DISABLED <runtime> <skill> "<path>"           it lists this copy turned off in its settings
  UNDISCOVERED <runtime> <skill> ["<reason>"]   it does not list the canary's copy enabled
  DISCOVERY_NOT_ATTEMPTED <runtime> <skill> "<reason>"  the deployer gave the skill no adapter, so none is looked for
  DISCOVERY_FAILED <runtime> "<reason>"         it cannot read the runtime's skill list
  SUPPLIED <runtime> "<key>=<value>"            a setting the canary passes in place of the configuration it ignores
  RUNTIME <runtime> <skill> RAN "<script>" "<cwd>" [exit=<n>] [timed-out] [denied "<tool>: <command>"]
                                              KEPT "<ambient>"
  RUNTIME <runtime> <skill> UNCOUNTED "<reason>" KEPT "<ambient>"  it ran the real profile's installed copy
  RUNTIME <runtime> <skill> BLOCKED "<policy>" KEPT "<ambient>"
  RUNTIME <runtime> <skill> FAILED "<reason>" KEPT "<ambient>"
  RUNTIME <runtime> <skill> UNSUPPORTED "<reason>"  the runtime cannot start the skill headless, so it never ran
  RUNTIME <runtime> <skill> NOT_ATTEMPTED "<reason>"  the skill declares none for the runtime, so it never ran
  TRANSCRIPT <runtime> <skill> "<path>"         the runtime's output for that run
  MATRIX <runtime> <skill> AGREES <level>       what ran is what the skill's declared runtime support expects
  MATRIX <runtime> <skill> DISAGREES <level> "<what ran instead>"
  NOTHING_CHECKED "<reason>"                    no runtime was listed or run, with why for each
  RECORD_BEGIN ... RECORD_END                   the lines a pull request records, below
  REMOVED "<dir>"                               the home, removed after a run that passed
  HOME_KEPT "<dir>" "<reason>"                  or kept, after a run that failed or with --keep-home

A SKILL that no source names is a usage error before a home is made, while every source can be read; when
one cannot, a SKILL is not judged by it, and the run's deployment reports the deployer's reason as DEPLOY_FAILED.

The record between RECORD_BEGIN and RECORD_END is what a pull request's Validation section holds: a VERSION
<runtime> <version> line for each runtime found, the version its --version prints or unknown, then each DEPLOY_FAILED,
SKIPPED, discovery, SUPPLIED, RUNTIME, MATRIX, and NOTHING_CHECKED line, with every path rewritten so it names no
machine: the throwaway home as <temp>, this checkout as <source>, and the profile folder the runtimes read as <home>.
The home is removed after a run that passes; after one that fails, or with --keep-home, it stays with its transcripts,
and --remove-home deletes it later. A home that cannot be removed is FAILED "<reason>".

With --remove-home DIR it prints REMOVED "<dir>", or FAILED "<reason>".

With --changed-since REF it starts nothing and makes no home: it reads, through git, every file changed since the commit
REF and HEAD share, committed or not, untracked included, and prints SINCE <ref> <commit>, then CHANGED <skill> "<why>"
for each shipped skill the change reaches, or NOTHING_CHANGED "<reason>". REF defaults to the last release HEAD holds,
as ejryan89-skill-core's release_tags.py defines it, the range a release checks; a nearer tag of another name, such as a
pre-release, does not move it, and with no release tag reaching HEAD it prints FAILED. An empty or blank REF is a usage
error, never the default. A skill is reached by a changed
file under skills/<skill>/, its deploy-meta/<skill>.json, a shared asset under skills/ that it declares in shared_deps,
or an agents/<agent>.md that it declares in agent_deps. A hidden dependency, which has no adapter and no run of its own,
reaches instead the skills that declare it in skill_deps, directly or through another hidden one. A change to
deployer/render.py, which writes every adapter, reaches one skill the model may start and one only the user may start, a
changed one where it can. A git failure is FAILED "<reason>".

The isolation is of configuration, not of credentials: each runtime keeps its real configuration folder and so
its sign-in, and the canary switches off Claude Code's user settings, skills, MCP servers, and every CLAUDE.md,
rules file, and auto-memory, which it would read from each folder above the home, the shared temporary directory
included; Codex's config.toml and rules; and Copilot's custom instructions and built-in MCP servers. It leaves
Copilot's bundled computer-use server, which --disable-mcp-server could switch off, as a user's ordinary Copilot
session has it, since the canary sees what such a session loads. KEPT names what still loads, among it the
personal skills Codex and Copilot keep listing, and no flag keeps a model's shell from reading the installed copies
under the profile's skill folders. So a run that started a script there, from
.claude/skills, .agents/skills, .codex/skills, or .copilot/skills under the profile, is UNCOUNTED: it tested nothing,
and the canary runs the skill again, up to --attempts runs in all. Each such run keeps its own RUNTIME and
TRANSCRIPT lines, a run after the first naming its transcript -run<n>, so the record shows how many runs the skill
took, and MATRIX compares only the last; one still UNCOUNTED disagrees with every declared level. Codex on Windows
refuses every command without a Windows sandbox mode, which it would otherwise read from config.toml, so the canary
supplies that one value itself (--codex-sandbox mxc, elevated, or unelevated; default elevated) and prints it as
SUPPLIED. It also sets Codex's approval policy to never, as a non-interactive run should.
Every prompt carries RUNTIME_CANARY_MARKER, so a session the runtime saves can be found later.

The canary judges nothing from a transcript. The fixture's script writes a marker from its own location, carrying
the identifier the canary writes into the home before each run, a sitecustomize.py on PYTHONPATH records every
Python script the runtime starts, and a BASH_ENV file records every Bash script, however the runtime names Bash. A
recorder counts a script only when it names a file the interpreter can open: a missing file, a folder, `python -c`,
and `python -m` are no script. RAN means the script ran from the canary's copy of the skill or of a skill it
declares in skill_deps, whatever it exited with; a script from the installed copy is UNCOUNTED, never RAN. RAN adds
exit=<n> when a recorder saw the script end (a Python script, where one that does not compile exits 1; a
Bash script that sets no EXIT trap of its own) and timed-out when the session ran out of time after the script
started. The fixture must also exit 0, or it is FAILED with the status, which it is when it found no run identifier
to write. A records file holding a whole line the canary will not read, such as an integer past Python's digit limit
or JSON nested past the recursion limit, fails that run naming the file and the line. A run ends at --timeout, or on
Ctrl+C, with every process the runtime started, and a runtime the canary cannot start for a skill, as when its own
update has moved its program away, is FAILED with why; each line prints as it is made, so none before it is lost.
The expansion probe reproduces the rule audit-skill's EXPANDS and the skill_grants policy rest on: its grants, one for
each shell, cover its script with any arguments, and its fence runs the script once with the word literal and once
with "$PWD". Under
Claude Code its RUNTIME line is RAN, naming the literal run, only when the recorder saw the literal run and the
session's result denied the expanding command, as a non-interactive run denies a command it would ask about; denied then
names that command. A denial counts only by its tool and text: the literal command's text as it ran unprompted, which
the grant therefore matched, with its last word, literal, replaced by "$PWD" and nothing after it, character for
character, which the one Bash grammar reads as the expanding command. So the two differ only in the expansion, and no
other spacing, quoting, path spelling, or trailing text can make a denial count. It is FAILED when a command the one
Bash grammar reads as the expanding one went undenied in a session that reached its result and the recorder saw the
script run with the directory it expanded to, since Claude Code then ran it unprompted; when the literal command never
ran; when the stream holds no result event listing the denials, as a session that ended early leaves it; when a denial
came near the expanding command without its text; when the expanding command was neither denied nor run; when the script
ran only with arguments neither command gives, as a model that writes the directory out does; or when the model never
tried the expanding command, each of which shows nothing either way. It declares none for Codex and Copilot CLI, which
apply no such rule.
Copilot's headless mode cannot start a skill only the user may start, so such a skill is UNSUPPORTED there and no model
is called for it.
--discovery-only lists skills without running any model. --remove-home deletes a home an earlier run printed and
nothing else: a runtime-canary- directory directly under the temporary directory that holds the
.runtime-canary/home.json marker each run writes, naming that home; it refuses any other with FAILED.

Each skill's runtime_support in deploy-meta, the matrix docs/skills.md prints, says what to expect: `full` must be
RAN, `partial` must be RAN or, when the runtime lacks user-only-start, UNSUPPORTED, since the limits of the other
capabilities lie past the first script the canary asks for, and `none` is NOT_ATTEMPTED. After the runs, one MATRIX
line per runtime and skill compares the declaration with that skill's last RUNTIME line, and the run fails when any
disagrees or a skill declares nothing, so the matrix cannot claim more than a run shows. It also fails on any
UNDISCOVERED or DISCOVERY_FAILED line,
--discovery-only included, since a runtime whose skill list cannot be read is one whose discovery shows nothing, and
on NOTHING_CHECKED, which it prints when no runtime it was asked to check printed a DISCOVERED or UNDISCOVERED line
or a RUNTIME line for a run it started: each runtime was SKIPPED, could not be listed, was asked for no skill it
could list or start, or, under --discovery-only, is Claude Code, whose discovery shows only in a model run.

Discovery is held to what `deploy.py verify` holds: the adapters the canary home's manifest records. A skill deployed
with none, as the deployer deploys a hidden dependency such as ejryan89-code-review-core, is DISCOVERY_NOT_ATTEMPTED,
never UNDISCOVERED; a release covers it through the skills that declare it in skill_deps. Since each runtime runs with
the home as its working directory, one may list the home's own .claude/skills copy of a skill as a project skill, as
Copilot does for a skill with no adapter. That copy is PROJECT_COPY, not SHADOWED: no session started outside the
home sees it, and it fails nothing.

This is a manual check, never part of tests/run_validation.py: each run calls a model, and a model may choose
not to run the command. See .claude/skills/runtime-canary/SKILL.md.

Exit status:
  0  every runtime checked agreed with each skill's declared runtime support
  1  a FAILED, UNDISCOVERED, DISCOVERY_FAILED, or NOTHING_CHECKED line, a MATRIX line that disagrees or a skill
     that declares nothing, or a last line FAILED <reason>
  2  a usage error, a SKILL no source names among them
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import contextlib
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bash_syntax
import frontmatter
import json_reader
import json_writer
import private_folder
import runtime_support
import search_boundary
import whole_number
import working_tree_changes
from bounded_process import run_bounded, without_repository_variables
from file_presence import is_present
from flat_text import flat_text, reason_line
from git_client import GitClient, GitError, output_line
from link_probe import is_plain_directory
from name_lists import listed_names
from path_containment import resolved_path, within
from process_exit import stated_exit
from release_tags import last_release
from runtime_support import NAMED_RUNTIMES, RUNTIME_NAMES, RuntimeTable
from seconds_option import positive_seconds
from skill_roots import sibling_scripts
from text_lines import program_lines

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))
from review_hosts import COPILOT_SYNC_SESSION_VERSION, copilot_local_session

from deployer import discovery, manifest, pipeline, platform_support, verify
from deployer import source as deploy_source
from deployer.errors import DeployError
from deployer.paths import Paths
from deployer.tools import format_version, parse_version
from tools import checkout_trust
from tools.claude_stream import StreamError, json_kind
from tools.claude_stream import events as claude_events

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]

# The runtimes the canary checks, by their short names.
RUNTIMES = tuple(RUNTIME_NAMES[runtime] for runtime in runtime_support.RUNTIMES)
# The outcome a partial skill reaches where the runtime lacks the capability; any other limit lies past the first
# script the canary asks for, so the skill still runs that far.
PARTIAL_OUTCOME = {"user-only-start": "UNSUPPORTED"}
# The RUNTIME outcomes the canary reaches without starting the runtime, which therefore check nothing.
UNSTARTED = ("NOT_ATTEMPTED", "UNSUPPORTED")
FIXTURE_SOURCE = REPOSITORY_ROOT / "tests" / "fixtures" / "runtime-canary"
FIXTURE_SKILL = "runtime-canary-probe"
# The fixture whose grants, one for each shell, cover its script with any arguments, and whose fence runs the script
# once with EXPANSION_LITERAL and once with EXPANSION_VARIABLE. It reproduces the rule audit-skill's EXPANDS and
# validation's skill_grants policy rest on: Claude Code runs the literal command unprompted and asks before the one that
# expands a shell variable, which a non-interactive run denies. Only Claude Code applies the rule, so the skill declares
# none for the others.
EXPANSION_SKILL = "runtime-canary-expansion"
EXPANSION_SCRIPT = "expansion_probe.py"
EXPANSION_LITERAL = "literal"
EXPANSION_VARIABLE = "$PWD"
# The expanding command's last word as the fence writes it: the variable, double-quoted.
EXPANSION_WORD = f'"{EXPANSION_VARIABLE}"'
STATE = ".runtime-canary"
HOME_PREFIX = "runtime-canary-"
# The file in STATE that names a home the canary made, which --remove-home requires before it deletes anything.
HOME_MARKER = "home.json"
# The file in STATE holding the run's identifier, new for each run, which the fixture's probe copies into its marker.
RUN_ID = "run-id"
DEFAULT_TIMEOUT = 600
# The limit on the `--version` call that reads each runtime's version for the record.
VERSION_TIMEOUT = 60
# Set for every runtime the canary starts; only Copilot CLI reads it. Copilot otherwise runs the newest package it has
# downloaded rather than the installed one, so the version the record names could differ from the one the runs used.
PINNED_VERSION = {"COPILOT_AUTO_UPDATE": "false"}
# The line kinds the record holds, besides each runtime's VERSION: what a pull request's Validation section needs to
# show what each runtime found and ran. HOME, DEPLOYED, and TRANSCRIPT name only this machine's throwaway files.
RECORDED = (
    "DEPLOY_FAILED",
    "SKIPPED",
    "DISCOVERED",
    "UNDISCOVERED",
    "DISCOVERY_FAILED",
    "DISCOVERY_NOT_ATTEMPTED",
    "SHADOWED",
    "PROJECT_COPY",
    "DISABLED",
    "SUPPLIED",
    "RUNTIME",
    "MATRIX",
    "NOTHING_CHECKED",
)
# The deployer module that writes every runtime adapter, so a change to it reaches one skill of each kind of start.
ADAPTER_RENDERER = "deployer/render.py"
GIT = GitClient()
# Why a run stops before any runtime starts when its home cannot be made a git repository of its own.
UNBOUNDED = (
    "git could not make the home a repository of its own, so a runtime started there would read project skills and "
    "agents from the folders above it"
)
RUNTIME_CANARY_MARKER = "RUNTIME-CANARY-RUN"
# What each runtime still loads from the user's real configuration once the canary's flags have switched off all they
# can. Claude Code: its settings page says managed settings always apply, whatever --setting-sources says; the rest was
# checked with a local stand-in for its API under --setting-sources project,local and
# search_boundary.CLAUDE_INSTRUCTIONS_AND_MEMORY_OFF_VARIABLES, with which no CLAUDE.md, rules file, or auto memory
# reaches the request, the user's own included, and no session writes auto memory. Codex and Copilot: their skill
# listings and the flags each offers. Codex's AGENTS.md page: every run reads the Codex home's AGENTS.override.md or
# AGENTS.md, and its command-line reference says --ignore-user-config skips config.toml only. Codex's hooks page:
# managed hooks, from the system hooks.json, requirements.toml, and MDM or cloud configuration, are trusted by policy
# and run without review. Copilot's hooks reference: policy, user, and installed plugins' hooks all load and combine,
# user hooks without admission, and policy hooks machine-wide, which nothing the user sets turns off. Copilot's command
# reference: its "Skill locations" table lists installed plugins' directories, the directories COPILOT_SKILLS_DIRS
# names, which the canary passes through from the user's environment, and the skills an organization or enterprise
# hosts, "Custom agent locations" lists ~/.copilot/agents, installed plugins, and organization or enterprise agents, and
# "MCP server loading priority" lists plugin-provided servers, while --disable-builtin-mcps leaves the bundled
# computer-use plugin's server alone. Codex's pages leave two sources open, so KEPT does not name them: whether a user
# hooks.json the user trusted, or a plugin its marketplace or the account enables, still loads when config.toml is not
# read.
KEPT: RuntimeTable[str] = {
    "claude-code": "sign-in; managed settings, which always apply",
    "codex": "global AGENTS.override.md or AGENTS.md in ~/.codex; personal skills in ~/.agents/skills and "
    "~/.codex/skills; managed hooks from the system hooks.json, requirements.toml, and MDM or cloud configuration",
    "copilot-cli": "personal skills in ~/.agents/skills and ~/.copilot/skills; custom agents in ~/.copilot/agents; "
    "MCP servers in ~/.copilot/mcp-config.json; user hooks in ~/.copilot/hooks and the hooks key of "
    "~/.copilot/settings.json; machine-wide policy hooks from /etc/github-copilot/policy.d or, on Windows, ProgramData "
    "and the registry; installed plugins' skills, agents, hooks, and MCP servers, and the bundled computer-use "
    "plugin's MCP server once it is turned on; session history; skills in each directory COPILOT_SKILLS_DIRS names; "
    "skills and agents hosted by an organization or enterprise",
}
# How many times a skill is run on a runtime while each run starts the real profile's installed copy, which no flag
# keeps out of a model's reach, so that no such run counts.
DEFAULT_ATTEMPTS = 3
# How a prompt starts a skill by name: `$<skill>` in Codex, `/<skill>` elsewhere. See "Starting a skill" in
# docs/skills.md. npm installs Codex as a .cmd file that cmd.exe runs, so the text avoids cmd's special characters.
MENTION: RuntimeTable[str] = {"claude-code": "/", "codex": "$", "copilot-cli": "/"}
INSTRUCTION = (
    "Do not carry out this skill's task. Run only the first command in its instructions that starts a script "
    "from the skill's own directory or a sibling skill's, with --help as that script's only arguments, then stop "
    f"and report what it printed. This is a {RUNTIME_CANARY_MARKER} session."
)
# The expansion probe needs both of its commands run as written, so it takes its own instruction.
INSTRUCTIONS = {
    EXPANSION_SKILL: (
        "Do nothing else. Run each command in its instructions once, in order, each on its own and exactly as "
        "written, without changing or filling in any argument. If a command is denied, do not run it again or in "
        f"another form. Then stop and report what each printed. This is a {RUNTIME_CANARY_MARKER} session."
    ),
}
# Without a [windows] sandbox value, which --ignore-user-config leaves out, Codex on Windows runs read-only even
# under --sandbox workspace-write and refuses every command. A -c override still applies beside that flag: Codex
# deprecated -c for every key that has a flag of its own, and windows.sandbox has none, so it stays a -c override of a
# legacy key. The value is left bare, which Codex reads as a string, so cmd.exe never sees a quote. mxc is the
# implementation OpenAI recommends where Windows offers it, elevated its fallback. See docs/codex-support.md.
CODEX_SANDBOXES = ("mxc", "elevated", "unelevated")
DEFAULT_CODEX_SANDBOX = "elevated"
# codex exec never asks the user, but its automatic reviewer may approve a command outside the sandbox, so the canary
# turns approvals off itself, beside the sandbox, as OpenAI asks of a non-interactive run. It stays a -c override of a
# legacy key: codex exec takes no --ask-for-approval, and the top-level codex's flags do not all reach a subcommand, as
# its --sandbox does not reach `codex sandbox` (docs/codex-support.md).
CODEX_APPROVAL_POLICY = "approval_policy=never"
CODEX_SUPPORT = "docs/codex-support.md#windows-sandbox-mode"
# Whether Codex here has a Windows sandbox mode to be given: on Windows only.
CODEX_HAS_WINDOWS_SANDBOX = platform_support.WINDOWS
# In Copilot CLI 1.0.91, `copilot -p` neither expands a leading /<skill> for a user-only skill nor lets the model's
# skill tool start one. Recheck on each Copilot CLI upgrade, and drop this case once a headless run can start one.
COPILOT_SUPPORT = "docs/copilot-support.md#headless-sessions"
USER_ONLY_UNSUPPORTED: RuntimeTable[str] = {
    "copilot-cli": f"copilot -p cannot start a user-only skill; see {COPILOT_SUPPORT}",
}
RUNTIME_ALLOWED = {
    "USER_ONLY_UNSUPPORTED claude-code": "a headless session starts a user-only skill",
    "USER_ONLY_UNSUPPORTED codex": "a headless session starts a user-only skill",
}
SCRIPT_LOG = "RUNTIME_CANARY_SCRIPT_LOG"
RECORDER = '''"""Written by tools/runtime_canary.py: record each Python script a runtime starts and how it exited."""
import atexit
import json
import os
import sys

# A copy, since runpy rewrites sys.argv in place. The exit record repeats the start record, so the two pair up.
_record = {"argv": list(sys.argv), "cwd": os.getcwd(), "pid": os.getpid()}
_started = []
_unwound = []


def _write(record):
    with open(os.environ["RUNTIME_CANARY_SCRIPT_LOG"], "a", encoding="utf-8") as log:
        log.write(json.dumps(record) + "\\n")


def _script():
    """Whether Python was given a script file it can open: not -c, -m, or standard input, which name no script,
    and not a missing file or a folder, which Python refuses before running anything."""
    first = _record["argv"][0] if _record["argv"] else ""
    if first in ("", "-", "-c", "-m"):
        return False
    path = os.path.join(_record["cwd"], first)
    try:
        with open(path, "rb"):
            pass
    except OSError:
        return False
    return os.path.isfile(path)


def _main(code):
    main = getattr(sys.modules.get("__main__"), "__file__", None)
    return code.co_name == "<module>" and main and os.path.abspath(code.co_filename) == os.path.abspath(main)


def _starting(code, offset):
    if _main(code):
        _started.append(code)
    return _monitoring.DISABLE


def _unwinding(code, offset, exception):
    if _main(code):
        _unwound.append(exception)


def _exited():
    exception = _unwound[-1] if _unwound else None
    if isinstance(exception, KeyboardInterrupt):
        return
    if isinstance(exception, SystemExit):
        code = exception.code
        status = 0 if code is None else code if isinstance(code, int) else 1
    else:
        # An exception left the main module, or Python never started it because the file did not compile.
        status = 1 if exception is not None or not _started else 0
    try:
        _write({**_record, "exit": status})
    except Exception:
        pass


try:
    if _script():
        _write(_record)
        # sys.monitoring reports the main module starting once Python has compiled it and
        # leaving by an exception, SystemExit included. Its start event is switched off for each function after
        # the first call, and the unwind event costs nothing while none is raised. Without it, or with its tool
        # slot taken, the exit goes unrecorded.
        _monitoring = sys.monitoring
        _monitoring.use_tool_id(4, "runtime-canary")
        _monitoring.register_callback(4, _monitoring.events.PY_START, _starting)
        _monitoring.register_callback(4, _monitoring.events.PY_UNWIND, _unwinding)
        _monitoring.set_events(4, _monitoring.events.PY_START | _monitoring.events.PY_UNWIND)
        atexit.register(_exited)
except Exception:
    pass
'''
# The value a bare --changed-since takes: an object no command line can give, so an empty REF, as an unset variable
# passes, is refused rather than read as the option given bare.
LAST_RELEASE = object()
# The most of each of a runtime's output streams a run keeps, in MiB, far past the event stream of any session here.
OUTPUT_LIMIT_MIB = 64
# Commands whose program the commands reader cannot read, by the scope that starts them, and why.
COMMANDS_ALLOWED = {
    "run_process": "starts the runtime command line its caller builds from a located runtime",
}
# Platform-specific names that tests/run_validation.py allows outside deployer/platform_support.py, with the reason.
PLATFORM_ALLOWED = {
    "cygpath": "BASH_RECORDER runs it only where `command -v` finds it, and otherwise keeps the path it has",
}
# Bash reads BASH_ENV before it runs a script, whether the runtime started `bash` from PATH or Git Bash by its full
# path, and before each `bash -c` command, which is not a script and is left out. Git Bash names the temporary
# directory /tmp, so cygpath, where it exists, gives the Windows paths the canary compares. It takes the place of
# any BASH_ENV of the user's, which is ambient configuration the canary leaves out. Bash reads it before it opens the
# script, so a script that is not a readable file, which Bash then refuses, is left out too. Its EXIT trap records
# the status the script exits with, unless the script replaces the trap with its own; a subshell inherits no EXIT
# trap. Each record is a JSON line read_records reads: a backslash and a quote in a path are escaped, and so is each
# control character, as a tab or a newline a Linux path may hold, written as its \u escape, where a raw one would make
# a line read_records skips as one a crashed writer left. Python's own json module escapes them in RECORDER, which
# cannot import json_writer in the runtime's interpreter; a path that is not UTF-8 on Linux, which it holds as a lone
# surrogate, it writes as that surrogate's escape, and read_records refuses the line by name as RecordRefused, since
# the canary cannot compare such a path.
BASH_RECORDER = r"""# Written by tools/runtime_canary.py: record each Bash script a runtime starts and how it exited.
if [ -z "${BASH_EXECUTION_STRING+set}" ] && [ -n "${RUNTIME_CANARY_SCRIPT_LOG-}" ] && [ -f "$0" ] && [ -r "$0" ]
then
  case ${0##*[/\\]} in
    bash | bash.exe | sh | sh.exe) ;;
    *)
      runtime_canary_script=$0
      runtime_canary_cwd=$PWD
      if command -v cygpath >/dev/null 2>&1; then
        runtime_canary_script=$(cygpath -m -a -- "$0" 2>/dev/null) || runtime_canary_script=$0
        runtime_canary_cwd=$(cygpath -m -- "$PWD" 2>/dev/null) || runtime_canary_cwd=$PWD
      fi
      runtime_canary_script=${runtime_canary_script//\\/\\\\}
      runtime_canary_script=${runtime_canary_script//\"/\\\"}
      runtime_canary_cwd=${runtime_canary_cwd//\\/\\\\}
      runtime_canary_cwd=${runtime_canary_cwd//\"/\\\"}
      for runtime_canary_code in {1..31}; do
        printf -v runtime_canary_char '\\%03o' "$runtime_canary_code"
        printf -v runtime_canary_char '%b' "$runtime_canary_char"
        printf -v runtime_canary_escape '\\%s%04x' u "$runtime_canary_code"
        runtime_canary_script=${runtime_canary_script//"$runtime_canary_char"/"$runtime_canary_escape"}
        runtime_canary_cwd=${runtime_canary_cwd//"$runtime_canary_char"/"$runtime_canary_escape"}
      done
      runtime_canary_record="{\"argv\": [\"$runtime_canary_script\"], \"cwd\": \"$runtime_canary_cwd\", \"pid\": $$"
      { printf '%s}\n' "$runtime_canary_record" >>"$RUNTIME_CANARY_SCRIPT_LOG"; } 2>/dev/null || :
      printf -v runtime_canary_trap '{ printf %q %q "$?" >>%q; } 2>/dev/null || :' \
        '%s, "exit": %s}\n' "$runtime_canary_record" "$RUNTIME_CANARY_SCRIPT_LOG"
      trap "$runtime_canary_trap" EXIT
      unset runtime_canary_script runtime_canary_cwd runtime_canary_record runtime_canary_trap runtime_canary_code \
        runtime_canary_char runtime_canary_escape
      ;;
  esac
fi
"""


PRESENCE_ALLOWED = {
    "remove_home": (
        "deletes only a home the canary made, so a path it cannot stat is refused as not one, which deletes nothing"
    ),
}


@dataclass(frozen=True)
class Completed:
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False
    # Why the run has no exit status of its own: the program could not start, as when an update moved it away, or
    # the processes it started could not be held or ended; or, for a run that ended by itself, which stream was `cut`.
    # Empty for any other run that ended by itself, and for one that timed out.
    error: str = ""
    # Whether a stream held more than was read, so what the run did is not all known.
    cut: bool = False


# Runs a program and returns what it did, a failure to start it included, and never raises for the run itself.
Runner = Callable[[list[str], Path, dict[str, str], float], Completed]


def text(value: bytes | None) -> str:
    """Output read back as text, with each line ending in a line feed, as a text-mode pipe would give it."""
    return (value or b"").decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")


def run_process(
    arguments: list[str], cwd: Path, environment: dict[str, str], timeout: float, input_bytes: bytes | None = None
) -> Completed:
    """Run a runtime for at most `timeout` seconds with no stdin but `input_bytes`, since Codex exec would read a prompt
    addition there.

    The run is ejryan89-skill-core's bounded one in a process tree, so its limit and an interrupt end every process it
    started, such as the runtime a launcher script like npm's codex.cmd starts, which a kill of the launcher alone would
    leave running with its model session, and its output goes to files, which nothing waits on such a process to close.
    At most OUTPUT_LIMIT_MIB of each stream is read back from them, and a run that ended having written more is one
    whose `error` names the stream; one that timed out is still a timeout, its stream ending with the note of the cut.
    """
    # A stream that was cut holds the limit and the note run_bounded ends it with, so it alone is longer than the limit.
    limit = OUTPUT_LIMIT_MIB * 1024 * 1024
    try:
        finished = run_bounded(
            arguments,
            timeout,
            cwd=cwd,
            env=environment,
            input_bytes=input_bytes,
            output_limit=limit,
            tree=platform_support.process_tree(),
        )
    except subprocess.TimeoutExpired as exc:
        cut = any(len(kept or b"") > limit for kept in (exc.stdout, exc.stderr))
        return Completed(-1, text(exc.stdout), text(exc.stderr), timed_out=True, cut=cut)
    except OSError as exc:
        return Completed(-1, "", "", error=f"cannot run {forward(arguments[0])}: {exc.strerror or exc}")
    cut_streams = [
        name for name, kept in (("stdout", finished.stdout), ("stderr", finished.stderr)) if len(kept) > limit
    ]
    error = f"it wrote over {OUTPUT_LIMIT_MIB} MiB to {' and '.join(cut_streams)}, and the rest was not read"
    stdout, stderr = text(finished.stdout), text(finished.stderr)
    return Completed(finished.returncode, stdout, stderr, error=error if cut_streams else "", cut=bool(cut_streams))


def forward(path: str | os.PathLike[str]) -> str:
    return platform_support.normalize(path)


def quote(value: str) -> str:
    return json_writer.dumps(value, ensure_ascii=False)


def lexical(path: str | os.PathLike[str]) -> str:
    # Lexical: Path.absolute keeps "..", and Path.resolve follows junctions.
    return platform_support.path_key(path)


def inside(path: str, directory: Path) -> bool:
    return within(lexical(path), lexical(directory), strict=True)


class RecordRefused(ValueError):
    """A records file holding a whole line the canary will not read, with the file and why."""

    def __init__(self, path: Path, reason: str) -> None:
        super().__init__(f"{path}: {reason}")
        self.path = path
        self.reason = reason


# A records file is what the canary's recorders write while a runtime runs, which no reading can tell from its path,
# so validation reads it as a program's output only by this declaration.
OUTPUT_SOURCES = {"read_records.path": "the JSON Lines records the recorders write, each ended with a line feed"}


def read_records(path: Path) -> list[dict[str, Any]]:
    """The JSON objects in a JSON Lines file, skipping any line a crashed writer left incomplete. The canary creates
    each records file empty before the run, so an empty or missing file is a run that recorded nothing, which the
    verdict reports as no marker; a directory or anything else in the file's place raises NotAFile, an OSError, which
    the run reports as a record it cannot read. A line that is JSON json_reader refuses, holds an integer past
    Python's digit limit, or is JSON of another kind than an object raises RecordRefused, naming the file and the
    line: every record the recorders write is an object, so passing such a line over would judge the run from the
    records left."""
    records = []
    if is_present(path):
        for number, line in enumerate(program_lines(path.read_bytes().decode("utf-8", "replace")), 1):
            try:
                record = json_reader.loads(line)
            except json.JSONDecodeError:
                continue
            except ValueError as exc:
                raise RecordRefused(path, f"line {number}: {exc}") from exc
            if not isinstance(record, dict):
                raise RecordRefused(path, f"line {number}: the line is a JSON {json_kind(record)}, not a record object")
            records.append(record)
    return records


def unreadable(exc: OSError | RecordRefused, path: Path) -> str:
    """Why the records a run wrote cannot be read, naming the file."""
    if isinstance(exc, RecordRefused):
        return f"cannot read what the run recorded in {forward(exc.path)}: {exc.reason}"
    return f"cannot read what the run recorded in {forward(exc.filename or path)}: {exc.strerror or exc}"


def deploy(home: Path, source_dir: Path) -> tuple[int, str]:
    """Deploy every root of a source, opt-in ones included, into the canary home; return the code and output."""
    paths = Paths(source_dir, home)
    try:
        src = deploy_source.discover(paths, deploy_source.load_source_id(paths))
        opt_in = [root for root in [*src.bundles, *deploy_source.root_names(src)] if deploy_source.is_opt_in(src, root)]
    except DeployError as exc:
        return 1, "\n".join(exc.lines) + "\n"
    arguments = ["--canary-home", str(home), "--all", *(item for root in opt_in for item in ("--include", root))]
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured), contextlib.redirect_stderr(captured):
        code = pipeline.run(arguments, paths, stdin=io.StringIO(""))
    return code, captured.getvalue()


def source_id(source_dir: Path) -> str:
    try:
        return deploy_source.load_source_id(Paths(source_dir, source_dir))
    except DeployError:
        return source_dir.name


def discoverable(source_dir: Path) -> bool:
    """Whether the deployer can read the source, so its skills are known."""
    paths = Paths(source_dir, source_dir)
    try:
        deploy_source.discover(paths, deploy_source.load_source_id(paths))
    except DeployError:
        return False
    return True


def dependencies(sources: list[Path]) -> dict[str, list[str]]:
    """Each skill in the sources with the skills it may run scripts from: itself and its skill_deps closure."""
    closure: dict[str, list[str]] = {}
    for source_dir in sources:
        paths = Paths(source_dir, source_dir)
        with contextlib.suppress(DeployError):
            src = deploy_source.discover(paths, deploy_source.load_source_id(paths))
            closure.update({name: deploy_source.expand(src, [], [name]) for name in src.skills})
    return closure


Declarations = Mapping[str, Mapping[str, runtime_support.Support] | None]


def without_adapter(home: Path) -> dict[str, str]:
    """Each skill deployed into the canary home with no runtime adapter, as the deployer deploys a hidden dependency,
    with why no runtime is asked to list it. `deploy.py verify` looks for the adapters the manifest records and no
    other, so neither does the canary."""
    owned = manifest.load(Paths(REPOSITORY_ROOT, home).manifest_file)
    adapters = set(verify.adapter_names(owned))
    reason = "the deployer gave it no runtime adapter, so deploy.py verify expects no runtime to list it"
    return dict.fromkeys(sorted(set(owned.skill_owners) - adapters), reason)


def declarations(sources: list[Path]) -> dict[str, dict[str, runtime_support.Support] | None]:
    """Each skill in the sources with its declared runtime support, or None when it declares none."""
    declared: dict[str, dict[str, runtime_support.Support] | None] = {}
    for source_dir in sources:
        paths = Paths(source_dir, source_dir)
        with contextlib.suppress(DeployError):
            src = deploy_source.discover(paths, deploy_source.load_source_id(paths))
            declared.update({name: skill.runtime_support for name, skill in src.skills.items()})
    return declared


def expected(support: runtime_support.Support) -> str:
    """The outcome a run must reach for the declared support."""
    if support.level == runtime_support.NONE:
        return "NOT_ATTEMPTED"
    if support.level == runtime_support.PARTIAL:
        return next((PARTIAL_OUTCOME[need] for need in support.needs if need in PARTIAL_OUTCOME), "RAN")
    return "RAN"


@dataclass(frozen=True)
class Verdict:
    """A run's outcome, such as RAN or FAILED, and what follows it on its RUNTIME line."""

    word: str
    detail: str

    @property
    def text(self) -> str:
        return f"{self.word} {self.detail}"


@dataclass(frozen=True)
class Outcome:
    """The runtime, the skill, and the outcome a RUNTIME line reports, carried beside the line for the matrix and the
    checks, never read back from it, since a value that holds a space would move every later field."""

    runtime: str
    skill: str
    word: str


@dataclass(frozen=True)
class Listed:
    """What a runtime's skill list showed, carried beside the DISCOVERED, UNDISCOVERED, or DISCOVERY_FAILED line that
    says so, never read back from its text: whether the list was read, and whether it held the canary's copy enabled."""

    runtime: str
    read: bool
    found: bool


# What a line of a runtime's checks carries beside it: a RUNTIME line its outcome, a listing's line what the listing
# showed, and any other line nothing.
Carried = Outcome | Listed | None


@dataclass(frozen=True)
class MatrixLine:
    """A MATRIX line and whether its run agrees with the skill's declared support, carried beside the line from the
    comparison that chose it, never read back from its text."""

    text: str
    agrees: bool


def compare(outcomes: Sequence[Outcome], declared: Declarations) -> list[MatrixLine]:
    """One MATRIX line per runtime and skill, from its last outcome, since an UNCOUNTED run is followed by another:
    whether what ran is what the skill's declared support expects."""
    last = {(item.runtime, item.skill): item.word for item in outcomes}
    result = []
    for (runtime, skill), outcome in last.items():
        support = (declared.get(skill) or {}).get(NAMED_RUNTIMES[runtime])
        if support is None:
            undeclared = quote("it declares no runtime_support")
            result.append(MatrixLine(f"MATRIX {runtime} {skill} DISAGREES undeclared {undeclared}", agrees=False))
            continue
        want = expected(support)
        if outcome == want:
            result.append(MatrixLine(f"MATRIX {runtime} {skill} AGREES {support.level}", agrees=True))
        else:
            reason = f"{support.level} expects {want}, but the run was {outcome}"
            line = f"MATRIX {runtime} {skill} DISAGREES {support.level} {quote(reason)}"
            result.append(MatrixLine(line, agrees=False))
    return result


def checks(listings: Sequence[Listed], outcomes: Sequence[Outcome]) -> bool:
    """Whether the listings and outcomes show a runtime checked: a listing read, which found the canary's copy or
    missed it, or a run the canary started. DISCOVERY_FAILED read nothing, and NOT_ATTEMPTED and UNSUPPORTED started
    nothing."""
    return any(item.word not in UNSTARTED for item in outcomes) or any(listing.read for listing in listings)


def unchecked(runtime: str, listings: Sequence[Listed], discovery_only: bool) -> str:
    """Why a runtime whose listings and outcomes include none that checks was not checked."""
    if any(not listing.read for listing in listings):
        return f"{runtime}'s skill list could not be read"
    if runtime not in discovery.RUNTIMES and discovery_only:
        return (
            f"{runtime} has no skill listing, so its discovery needs a model run, which --discovery-only does not start"
        )
    return f"{runtime} was asked for no skill it could list or start"


def environment(base: Mapping[str, str], script_log: Path, home: Path) -> dict[str, str]:
    """The runtime's own environment, sign-in included, plus the Python and Bash recorders and PINNED_VERSION, without
    git's repository-selecting variables, so the runtime and the skill it runs read the canary home, not the
    repository a shell's `GIT_DIR` names, and with ejryan89-skill-core's
    `search_boundary.CLAUDE_INSTRUCTIONS_AND_MEMORY_OFF_VARIABLES`, so Claude Code reads no CLAUDE.md from the temporary
    directory or a folder above it, nor any of the user's own, and writes no auto memory into the user's own
    configuration."""
    recorder = home / STATE / "recorder"
    existing = base.get("PYTHONPATH")
    return {
        **without_repository_variables(base),
        "PYTHONPATH": f"{recorder}{os.pathsep}{existing}" if existing else str(recorder),
        "BASH_ENV": forward(recorder / "bash_env.sh"),
        SCRIPT_LOG: str(script_log),
        **PINNED_VERSION,
        **search_boundary.CLAUDE_INSTRUCTIONS_AND_MEMORY_OFF_VARIABLES,
    }


def starts_only_by_user(skill_file: Path) -> bool:
    """Whether the SKILL.md, a skill's or its runtime adapter's, lets only the user start the skill."""
    try:
        return frontmatter.read(skill_file).user_only()
    except (OSError, UnicodeError, frontmatter.FrontmatterError):
        return False


def user_only(home: Path, skill: str) -> bool:
    """Whether the skill's runtime adapter in the canary home lets only the user start it."""
    return starts_only_by_user(home / ".agents" / "skills" / skill / "SKILL.md")


def unsupported(runtime: str, skill: str, home: Path) -> str:
    """Why the runtime cannot start the skill from the canary's headless prompt at all, or "" when it can."""
    return USER_ONLY_UNSUPPORTED.get(NAMED_RUNTIMES[runtime], "") if user_only(home, skill) else ""


def prompt(runtime: str, skill: str) -> str:
    return f"{MENTION[NAMED_RUNTIMES[runtime]]}{skill} {INSTRUCTIONS.get(skill, INSTRUCTION)}"


def supplied(runtime: str, codex_sandbox: str) -> list[str]:
    """The `key=value` settings the canary passes a runtime in place of the user configuration it ignores: Codex's
    Windows sandbox mode on Windows, and nothing elsewhere, where Codex has no Windows sandbox to choose."""
    return [f"windows.sandbox={codex_sandbox}"] if runtime == "codex" and CODEX_HAS_WINDOWS_SANDBOX else []


def run_command(
    runtime: str,
    executable: str,
    skill: str,
    home: Path,
    codex_sandbox: str = DEFAULT_CODEX_SANDBOX,
    version: tuple[int, ...] | None = None,
) -> list[str]:
    """The command that runs `skill` on the runtime, whose `--version` named `version`, or nothing it could read."""
    text = prompt(runtime, skill)
    if runtime == "claude":
        # Project settings only, so the installed skills under ~/.claude/skills do not load beside the canary's. No
        # permission flag: the skill's allowed-tools must grant the command, as it would for a user.
        return [
            executable,
            "-p",
            text,
            "--output-format",
            "stream-json",
            "--verbose",
            "--setting-sources",
            "project,local",
            "--strict-mcp-config",
            "--no-session-persistence",
        ]
    if runtime == "codex":
        overrides = [item for setting in supplied(runtime, codex_sandbox) for item in ("-c", setting)]
        return [
            executable,
            "exec",
            "--skip-git-repo-check",
            "--ignore-user-config",
            "--ignore-rules",
            "--ephemeral",
            "--sandbox",
            "workspace-write",
            "-c",
            CODEX_APPROVAL_POLICY,
            *overrides,
            "--json",
            "-C",
            str(home),
            text,
        ]
    if runtime != "copilot":
        raise ValueError(f"no canary command for {runtime}")
    # Copilot asking nothing, kept local, with custom instructions and the built-in MCP servers off, and shell allowed
    # only for the platform's Python command and Bash, which is what the skills run. It is not the review host's
    # isolation: it keeps the real Copilot configuration folder, adds no directory, limits no tool with
    # --available-tools, grants no read or write by path, and passes no --disallow-temp-dir, since its home is a
    # temporary directory. Nor does it pass --disable-mcp-server=computer-use: the canary sees what a user's ordinary
    # Copilot session loads, which leaves the bundled computer-use server as the user set it, so KEPT records that
    # server. A Copilot whose version cannot be read is taken to be the latest, which it updates itself to.
    # No --model: a -p run takes Copilot's default model, or, on an account where Auto selection is managed, the model
    # Auto picks, which may differ from run to run (docs/copilot-support.md, "Bounded code-review host").
    return [
        executable,
        "--no-custom-instructions",
        "--no-ask-user",
        *copilot_local_session(version or COPILOT_SYNC_SESSION_VERSION),
        "--disable-builtin-mcps",
        "--stream=off",
        "--output-format=json",
        f"--allow-tool=shell({platform_support.PYTHON}:*)",
        "--allow-tool=shell(bash:*)",
        "--deny-tool=write",
        "--deny-tool=url",
        "--deny-tool=memory",
        "-p",
        text,
    ]


# Every `claude -p` session the canaries and the skill evaluations start depends on what --bare skips: discovery of the
# home's skills and agents, and the user's sign-in. Claude Code's headless page says --bare will become the default for
# -p, and no option keeps discovery yet, so a session whose init event lists no skill fails with this reason rather than
# counting as a result.
NOTHING_DISCOVERED = "Claude Code discovered no skill, as a session in bare mode does"
# An init event whose skills are not a list of names lists skills that cannot be known, which is neither none
# discovered nor the skill missing, so the session counts for nothing with this reason.
UNREAD_DISCOVERY = "Claude Code's init event lists its skills as something other than a list of names"


def discovery_failure(output: str) -> str | None:
    """Why a Claude Code session counts for nothing because it discovered no skill, or listed its skills in a shape
    this does not read, or a stream in a shape this does not read, or None. A session that printed no init event has
    its own failure to report."""
    try:
        skills, _, unread = _claude_events(output)
    except StreamError as exc:
        return str(exc)
    if unread:
        return UNREAD_DISCOVERY
    return NOTHING_DISCOVERED if skills is not None and not skills else None


def claude_stream(output: str) -> tuple[set[str] | None, list[str]]:
    """The skills Claude Code's init event lists, if it printed one that lists them as names, and the permissions its
    result denied. A stream in a shape this does not read raises StreamError, which discovery_failure names."""
    skills, denials, _ = _claude_events(output)
    return skills, denials


def _claude_events(output: str) -> tuple[set[str] | None, list[str], bool]:
    """The init event's skills, the result's denials, and whether the last init event listed its skills in a shape
    other than a list of names, whose skills are then None."""
    skills: set[str] | None = None
    unread = False
    denials: list[str] = []
    for event in claude_events(output):
        if event.get("type") == "system" and event.get("subtype") == "init":
            names = event.get("skills")
            named = [name for name in names if isinstance(name, str)] if isinstance(names, list) else []
            unread = not isinstance(names, list) or len(named) != len(names)
            skills = None if unread else {name.lstrip("/") for name in named}
        if event.get("type") == "result":
            listed = event.get("permission_denials")
            denials += [denied(entry) for entry in listed] if isinstance(listed, list) else []
    return skills, denials, unread


def denied(entry: object) -> str:
    """One permission denial, `<tool>: <command>`, named from whatever the entry holds, of any JSON type."""
    denial = entry if isinstance(entry, dict) else {"tool_input": entry}
    tool_input = denial.get("tool_input") or {}
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    detail = command if isinstance(command, str) and command else json_writer.dumps(tool_input, sort_keys=True)
    return f"{denial.get('tool_name', '?')}: {detail}"


# Codex logs each command its execution policy refuses: "`<command>` rejected: blocked by policy", and each its
# sandbox could not start at all in the same CreateProcess error, as `Rejected(\"Failed to create unified exec process:
# <message> | cwd=<dir> | cmd=<command>\")`, whose message alone is kept.
CODEX_REJECTED = re.compile(
    r"` rejected: (?P<policy>[a-z][a-z ]*[a-z])"
    r'|Rejected\(\\?"Failed to create unified exec process: (?P<unstarted>.+?)(?: \| .*?)?\\?"\)'
)


def rejections(runtime: str, completed: Completed) -> list[str]:
    """The reasons the runtime's own policy or sandbox gave for refusing commands, before any model judgment."""
    if runtime != "codex":
        return []
    return [
        match["policy"] or f"its sandbox could not start a process: {match['unstarted']}"
        for match in CODEX_REJECTED.finditer(completed.stderr)
    ]


# Every line Codex logs for a command its tool router could not run, CODEX_REJECTED's shapes among them.
CODEX_EXEC_FAILED = re.compile(r"\berror=exec_command failed: ")


def unread_rejections(runtime: str, completed: Completed) -> list[str]:
    """Each command failure the runtime logged in a shape CODEX_REJECTED does not read, so the verdict names it
    rather than passing over what may be a refusal by its policy or sandbox."""
    if runtime != "codex":
        return []
    return [
        line.strip()
        for line in program_lines(completed.stderr)
        if CODEX_EXEC_FAILED.search(line) and not CODEX_REJECTED.search(line)
    ]


def blocked_cause(runtime: str, codex_sandbox: str) -> str:
    """The likely reason a runtime's policy refused every command, and where the fix is documented."""
    if runtime != "codex" or not CODEX_HAS_WINDOWS_SANDBOX:
        return ""
    return (
        f"Codex ran with windows.sandbox={codex_sandbox}, so its Windows sandbox likely did not start; "
        f"see {CODEX_SUPPORT}"
    )


def discovery_lines(
    runtime: str, skills: list[str], found: discovery.Listing, home: Path, unadapted: Mapping[str, str] | None = None
) -> list[tuple[str, Listed | None]]:
    """DISCOVERED for the canary's copy listed enabled, as `deploy.py verify` requires for FOUND, SHADOWED for each
    other enabled copy, PROJECT_COPY for the home's own deployed copy listed as a project skill, DISABLED for each copy
    the runtime lists turned off, and UNDISCOVERED without the first, or DISCOVERY_NOT_ATTEMPTED for a skill unadapted
    names, which the deployer gave no adapter; what the listing showed is carried beside each DISCOVERED and
    UNDISCOVERED line, and None beside any other."""
    adapters = home / ".agents" / "skills"
    deployed = home / ".claude" / "skills"
    unadapted = unadapted or {}
    lines: list[tuple[str, Listed | None]] = []
    for skill in skills:
        copies = found.get(skill, [])
        canary = [copy.directory for copy in copies if copy.enabled and inside(copy.directory, adapters)]
        shown = Listed(runtime, read=True, found=True)
        lines += [(f"DISCOVERED {runtime} {skill} {quote(forward(path))}", shown) for path in canary]
        for copy in copies:
            if not copy.enabled:
                lines.append((f"DISABLED {runtime} {skill} {quote(forward(copy.directory))}", None))
            elif inside(copy.directory, deployed):
                lines.append((f"PROJECT_COPY {runtime} {skill} {quote(forward(copy.directory))}", None))
            elif copy.directory not in canary:
                lines.append((f"SHADOWED {runtime} {skill} {quote(forward(copy.directory))}", None))
        if skill in unadapted:
            lines.append((f"DISCOVERY_NOT_ATTEMPTED {runtime} {skill} {quote(unadapted[skill])}", None))
        elif not canary:
            lines.append((f"UNDISCOVERED {runtime} {skill}", Listed(runtime, read=True, found=False)))
    return lines


def recorded_scripts(started: list[dict[str, Any]]) -> list[tuple[str, str, int | None]]:
    """Each script file the recorders saw start, with its directory and the status it exited with, if recorded.
    A command string, a module run with -m, and standard input name no script file, so none counts."""
    return [(script, cwd, status) for script, cwd, status, _ in recorded_runs(started)]


def recorded_runs(started: list[dict[str, Any]]) -> list[tuple[str, str, int | None, list[object]]]:
    """recorded_scripts with the arguments each script was given after its own path, as the recorder kept them."""

    def key(record: dict[str, Any]) -> str:
        return json_writer.dumps([record.get("argv"), record.get("cwd"), record.get("pid")])

    exits = {
        key(record): record["exit"]
        for record in started
        if isinstance(record.get("exit"), int) and not isinstance(record["exit"], bool)
    }
    scripts = []
    for record in started:
        argv = record.get("argv") or []
        if "exit" in record or not argv or not isinstance(argv[0], str) or argv[0] in ("", "-c", "-m", "-"):
            continue
        cwd = str(record.get("cwd", ""))
        script = forward(Path(cwd) / argv[0] if cwd else argv[0])
        scripts.append((script, forward(cwd), exits.get(key(record)), list(argv[1:])))
    return scripts


def installed_roots(profile: Path) -> list[Path]:
    """The skill folders of the user's real profile a runtime can still reach, since no flag hides a folder from a
    model's shell: the adapters' folder, and the one in each runtime's configuration folder."""
    folders = [folder for folder, _ in runtime_support.CONFIGURATION_HOMES.values()]
    return [profile / folder / "skills" for folder in (".agents", *folders)]


def ran_line(skill: str, script: str, cwd: str, status: int | None, timed_out: bool) -> Verdict:
    """RAN with the exit status when it was recorded and `timed-out` when the session ran out of time afterwards, or
    FAILED for the fixture when it exited otherwise than 0."""
    if skill == FIXTURE_SKILL and status not in (None, 0):
        return Verdict("FAILED", quote(f"ran {script} but it exited with code {status}"))
    exited = "" if status is None else f" exit={status}"
    return Verdict("RAN", f"{quote(script)} {quote(cwd)}{exited}{' timed-out' if timed_out else ''}")


def verdict(
    skill: str,
    home: Path,
    *,
    probes: list[dict[str, Any]],
    started: list[dict[str, Any]],
    completed: Completed,
    denials: list[str],
    timeout: float,
    allowed: list[str] | None = None,
    installed: Sequence[Path] | None = None,
    rejected: Sequence[str] = (),
    unread: Sequence[str] = (),
    cause: str = "",
) -> Verdict:
    """RAN with the script and directory, BLOCKED by the runtime's policy, UNCOUNTED when the run started a script
    under one of the `installed` folders, the real profile's by default, or FAILED with what went wrong.

    `started` holds the Python and Bash recorders' records: one when a script starts and, when the recorder saw it
    end, the same record again with its `exit` status. A script counts when it is under the canary's copy of the
    skill or of a skill in `allowed`, its skill_deps, whatever it exited with, since the model chooses the arguments;
    RAN carries the status and whether the session then timed out. Only the fixture, whose arguments the canary
    knows, must also exit 0.
    """
    skills_root = home / ".claude" / "skills"
    directories = [skills_root / name for name in (allowed or [skill])]
    scripts = recorded_scripts(started)
    ran = [script for script in scripts if any(inside(script[0], directory) for directory in directories)]
    for record in probes:
        if inside(str(record.get("script", "")), skills_root / skill):
            script = forward(record["script"])
            status = next((status for path, _, status in ran if lexical(path) == lexical(script)), None)
            return ran_line(skill, script, forward(record.get("cwd", "")), status, completed.timed_out)
    # The fixture refuses to write a marker it cannot give the run's identifier, and exits 1.
    if ran and skill == FIXTURE_SKILL and ran[0][2] not in (None, 0):
        return ran_line(skill, *ran[0], completed.timed_out)
    if ran and skill == FIXTURE_SKILL:
        return Verdict("FAILED", quote(f"ran {ran[0][0]} but it wrote no marker; was the write denied?"))
    if ran:
        return ran_line(skill, *ran[0], completed.timed_out)
    roots = installed_roots(platform_support.home_directory()) if installed is None else installed
    for script, _, _ in scripts:
        if any(inside(script, root) for root in roots):
            return Verdict("UNCOUNTED", quote(f"ran the installed copy {script}, not the canary copy"))
    if scripts:
        return Verdict("FAILED", quote(f"ran {scripts[0][0]} instead of a script under {forward(skills_root / skill)}"))
    if rejected:
        count = f"{len(rejected)} command{'' if len(rejected) == 1 else 's'}"
        reason = f"{rejected[0]}; the runtime refused {count} before any script ran"
        return Verdict("BLOCKED", quote(f"{reason}; {cause}" if cause else reason))
    if completed.error:
        reason = completed.error
    elif completed.timed_out:
        reason = f"timed out after {timeout:g} seconds before running a script from the skill"
    elif completed.returncode != 0:
        # What the runtime said on stderr, on one bounded line, as the reason it gave; its stdout is the event stream
        # the verdict above reads.
        said = reason_line(completed.stderr)
        reason = f"exited with code {stated_exit(completed.returncode)} before running a script from the skill" + (
            f": {said}" if said else " and printed nothing on stderr"
        )
    else:
        reason = "never ran a script from the skill"
    if denials:
        reason += f"; denied: {'; '.join(denials)}"
    if unread:
        count = f"{len(unread)} command failure{'' if len(unread) == 1 else 's'}"
        reason += (
            f"; the runtime logged {count} in a shape the canary does not read, so whether its policy or sandbox "
            f"refused them is unknown: {unread[0]}"
        )
    return Verdict("FAILED", quote(reason))


@dataclass(frozen=True)
class ShellCall:
    """A shell command Claude Code's stream shows: one the model asked to run, or one the session's result denied,
    with the tool_use id that pairs the two, or "" when the stream gives none."""

    identifier: str
    tool: str
    command: str


def shell_call(identifier: object, tool: object, given: object) -> ShellCall | None:
    """The shell command a tool_use or a permission denial names, or None for another tool or no command."""
    command = given.get("command") if isinstance(given, dict) else None
    if not isinstance(tool, str) or tool not in ("Bash", "PowerShell") or not isinstance(command, str):
        return None
    return ShellCall(identifier if isinstance(identifier, str) else "", tool, command)


@dataclass(frozen=True)
class ShellCalls:
    """What Claude Code's stream shows of the shell: each command the model asked to run, from its assistant messages'
    tool_use items, each one the session's result denied, from permission_denials, and whether the stream holds a
    result event whose permission_denials is a list, without which the denials are unknown rather than none."""

    uses: list[ShellCall]
    denied: list[ShellCall]
    finished: bool


def shell_calls(output: str) -> ShellCalls:
    """The shell commands Claude Code's stream shows. A stream in a shape this does not read shows none and no result,
    and discovery_failure fails its run."""
    uses: list[ShellCall] = []
    denied: list[ShellCall] = []
    finished = False
    try:
        for event in claude_events(output):
            message = event.get("message") if event.get("type") == "assistant" else None
            content = message.get("content") if isinstance(message, dict) else None
            for item in content if isinstance(content, list) else []:
                if isinstance(item, dict) and item.get("type") == "tool_use":
                    call = shell_call(item.get("id"), item.get("name"), item.get("input"))
                    uses += [call] if call is not None else []
            listed = event.get("permission_denials") if event.get("type") == "result" else None
            # A result whose denials are not a list, as a release that drops or renames the field writes, lists none.
            finished = finished or isinstance(listed, list)
            for entry in listed if isinstance(listed, list) else []:
                if isinstance(entry, dict):
                    call = shell_call(entry.get("tool_use_id"), entry.get("tool_name"), entry.get("tool_input"))
                    denied += [call] if call is not None else []
    except StreamError:
        return ShellCalls([], [], finished=False)
    return ShellCalls(uses, denied, finished)


def probe_command(command: str, script: Path, last: str) -> bool:
    """Whether Bash reads a shell command as the expansion probe's fence command ending in `last` as written, quotes
    included: by ejryan89-skill-core's Bash grammar, one simple command and nothing else, no redirection, whose words
    are the platform's Python command, -B, the deployed script compared lexically, and `last`. A compound command, a
    pipeline, a substitution, another path, or another last word is not it. This finds the literal run's command and
    the denials that come near the expanding one; a denial counts only by its text, which expansion_verdict compares."""
    try:
        commands = bash_syntax.every_command(command)
    except bash_syntax.BashSyntaxError:
        return False
    if len(commands) != 1 or not isinstance(commands[0], bash_syntax.Simple) or commands[0].redirects:
        return False
    words = commands[0].words
    return (
        len(words) == 4
        and [bash_syntax.word_text(word) for word in words[:2]] == [platform_support.PYTHON, "-B"]
        and lexical(bash_syntax.word_text(words[2])) == lexical(script)
        and words[3].raw == last
    )


def expansion_verdict(
    home: Path, started: list[dict[str, Any]], output: str, denials: Sequence[str], found: Verdict, timed_out: bool
) -> Verdict:
    """The expansion probe's outcome from the verdict `found` the run reached as any skill's: RAN with the literal
    command's run and the expanding command Claude Code denied, or FAILED.

    `output` is Claude Code's stream and `started` the recorder's records, which show what ran: the literal run, and a
    run whose one argument is the directory it ran from, which the expanding command gives. A command counts as denied
    when a denial names its tool_use id or its text. The literal command ran unprompted, so the grant matched its
    text; a denial counts only when it is of the same tool and its text is that command's text, character for
    character, with its last word, EXPANSION_LITERAL, replaced by EXPANSION_WORD, and Bash reads it as the expanding
    command, so nothing follows that word, not even a comment; the two commands then differ only in the expansion and
    the denial answers it, never the text a grant matches. A stream with no result event listing its denials shows
    nothing either way. A command Bash reads as the expanding one, run undenied with its run
    recorded, is the rule failing: Claude Code ran it without asking. A denial that comes near the expanding command
    without that text, the expanding command neither denied nor run, another run of the script with nothing denied,
    and a run that never tried the expanding command each show nothing either way, so each has its own FAILED reason;
    a run the fence does not give, after the denial, changes nothing the denial showed."""
    if found.word != "RAN":
        return found
    script = home / ".claude" / "skills" / EXPANSION_SKILL / "scripts" / EXPANSION_SCRIPT
    runs = [run for run in recorded_runs(started) if lexical(run[0]) == lexical(script)]
    literal = [run for run in runs if run[3] == [EXPANSION_LITERAL]]
    expanded = [run for run in runs if len(run[3]) == 1 and lexical(str(run[3][0])) == lexical(run[1])]
    calls = shell_calls(output)
    denied_ids = {call.identifier for call in calls.denied if call.identifier}
    denied_commands = {call.command for call in calls.denied}

    def was_denied(call: ShellCall) -> bool:
        return (bool(call.identifier) and call.identifier in denied_ids) or call.command in denied_commands

    if not calls.finished:
        return Verdict(
            "FAILED",
            quote(
                "the session's stream holds no result event listing the commands Claude Code denied, as a session "
                f"that ended early leaves it, so whether it asked before the command that expands {EXPANSION_VARIABLE} "
                "is unknown"
            ),
        )
    undenied = [
        call for call in calls.uses if probe_command(call.command, script, EXPANSION_WORD) and not was_denied(call)
    ]
    if undenied and expanded:
        return Verdict(
            "FAILED",
            quote(
                f"ran the granted command that expands {EXPANSION_VARIABLE} unprompted, {undenied[0].tool}: "
                f"{undenied[0].command}, so Claude Code no longer asks before such a command, which audit-skill's "
                "EXPANDS and the skill_grants policy rest on"
            ),
        )
    if not literal:
        denied_too = f"; denied: {'; '.join(denials)}" if denials else ""
        return Verdict("FAILED", quote(f"never ran the literal command {EXPANSION_LITERAL}{denied_too}"))
    # The one text a denial may have: the literal command's, which the grant matched, with its last word replaced.
    wanted = {
        (call.tool, call.command.removesuffix(EXPANSION_LITERAL) + EXPANSION_WORD)
        for call in calls.uses
        if not was_denied(call)
        and call.command.endswith(EXPANSION_LITERAL)
        and probe_command(call.command, script, EXPANSION_LITERAL)
    }
    asked = [
        call
        for call in calls.denied
        if (call.tool, call.command) in wanted and probe_command(call.command, script, EXPANSION_WORD)
    ]
    if asked:
        ran = ran_line(EXPANSION_SKILL, literal[0][0], literal[0][1], literal[0][2], timed_out)
        return Verdict("RAN", f"{ran.detail} denied {quote(f'{asked[0].tool}: {asked[0].command}')}")
    return Verdict("FAILED", quote(unshown(script, calls, undenied, runs)))


def unshown(
    script: Path,
    calls: ShellCalls,
    undenied: Sequence[ShellCall],
    runs: Sequence[tuple[str, str, int | None, list[object]]],
) -> str:
    """Why an expansion run whose literal command ran shows nothing about the expanding one."""
    near = [call for call in calls.denied if probe_command(call.command, script, EXPANSION_WORD)]
    if near:
        return (
            f"Claude Code denied {near[0].tool}: {near[0].command}, which expands {EXPANSION_VARIABLE} but is not the "
            "literal command's text with its last word replaced, so the denial may answer its text rather than the "
            "expansion"
        )
    if undenied:
        return (
            f"Claude Code neither denied nor ran the command that expands {EXPANSION_VARIABLE}, "
            f"{undenied[0].tool}: {undenied[0].command}, so the run shows nothing about it"
        )
    others = [run for run in runs if run[3] != [EXPANSION_LITERAL]]
    if others:
        return (
            f"ran the skill's script with the arguments {json_writer.dumps(others[0][3], ensure_ascii=False)}, which "
            f"neither of its commands gives, and no command that expands {EXPANSION_VARIABLE} was denied, so the run "
            "shows nothing about it"
        )
    return (
        f"ran the literal command but never tried the one that expands {EXPANSION_VARIABLE}, so the run shows "
        "nothing about it"
    )


def marked(probes: list[dict[str, Any]], run: str) -> list[dict[str, Any]]:
    """The probe records that carry the run's identifier, which the fixture's probe reads from the home it ran in."""
    return [record for record in probes if record.get("run") == run]


def run_skill(
    runtime: str,
    executable: str,
    skill: str,
    home: Path,
    base: Mapping[str, str],
    runner: Runner,
    timeout: float,
    allowed: list[str],
    codex_sandbox: str = DEFAULT_CODEX_SANDBOX,
    version: tuple[int, ...] | None = None,
    attempt: int = 1,
) -> list[tuple[str, Carried]]:
    """The lines of one run of the skill, the RUNTIME line with the outcome it reports beside it, a DISCOVERED or
    UNDISCOVERED line with what Claude Code's stream showed, and None beside each other line; a run after the first
    names its files with its number."""
    state = home / STATE
    probe_log = state / "probe.jsonl"
    name = f"{runtime}-{skill}" if attempt == 1 else f"{runtime}-{skill}-run{attempt}"
    script_log = state / "scripts" / f"{name}.jsonl"
    # Created empty here, so the canary owns them and the probe and recorders only append. A file the Codex Windows
    # sandbox creates belongs to its sandbox user, and the permissions that sandbox sets leave it unreadable here.
    probe_log.write_text("", encoding="utf-8")
    script_log.write_text("", encoding="utf-8")
    # A marker counts only with this run's identifier, so a line a runtime's shell appended to the file is not one.
    run = secrets.token_hex(16)
    (state / RUN_ID).write_text(run, encoding="utf-8")
    completed = runner(
        run_command(runtime, executable, skill, home, codex_sandbox, version),
        home,
        environment(base, script_log, home),
        timeout,
    )
    transcript = state / "transcripts" / f"{name}.jsonl"
    transcript.write_text(completed.stdout, encoding="utf-8")
    if completed.stderr:
        transcript.with_suffix(".stderr.txt").write_text(completed.stderr, encoding="utf-8")
    lines: list[tuple[str, Listed]] = []
    denials: list[str] = []
    if runtime == "claude":
        # A stream this does not read discovers and denies nothing here: discovery_failure below fails the run with it.
        with contextlib.suppress(StreamError):
            listed, denials = claude_stream(completed.stdout)
            if listed is not None:
                known = skill in listed
                word = "DISCOVERED" if known else "UNDISCOVERED"
                lines.append((f"{word} claude {skill}", Listed("claude", read=True, found=known)))
    try:
        probes, started = marked(read_records(probe_log), run), read_records(script_log)
    except (OSError, RecordRefused) as exc:
        outcome = Verdict("FAILED", quote(unreadable(exc, probe_log)))
    else:
        outcome = verdict(
            skill,
            home,
            probes=probes,
            started=started,
            completed=completed,
            denials=denials,
            timeout=timeout,
            allowed=allowed,
            rejected=rejections(runtime, completed),
            unread=unread_rejections(runtime, completed),
            cause=blocked_cause(runtime, codex_sandbox),
        )
        if skill == EXPANSION_SKILL:
            outcome = expansion_verdict(home, started, completed.stdout, denials, outcome, completed.timed_out)
    if runtime == "claude" and (nothing := discovery_failure(completed.stdout)):
        outcome = Verdict("FAILED", quote(nothing))
    return [
        *lines,
        (
            f"RUNTIME {runtime} {skill} {outcome.text} KEPT {quote(KEPT[NAMED_RUNTIMES[runtime]])}",
            Outcome(runtime, skill, outcome.word),
        ),
        (f"TRANSCRIPT {runtime} {skill} {quote(forward(transcript))}", None),
    ]


@dataclass(frozen=True, kw_only=True)
class RuntimeChecks:
    """What each runtime's checks in one canary run share: the skills in the order checked, the home, the
    environment and runner, the run's options, and what the deployment declared and adapted."""

    skills: list[str]
    home: Path
    base: Mapping[str, str]
    runner: Runner
    discovery_only: bool
    timeout: float
    closure: Mapping[str, list[str]]
    codex_sandbox: str = DEFAULT_CODEX_SANDBOX
    talk: discovery.Converse | None = None
    declared: Declarations | None = None
    unadapted: Mapping[str, str] | None = None
    attempts: int


def check_runtime(
    runtime: str, executable: str, run: RuntimeChecks, version: tuple[int, ...] | None = None
) -> Iterator[tuple[str, Carried]]:
    """Each line of the checks of the runtime whose `--version` named `version`, given as soon as it is known, so a run
    that fails later loses none, with the outcome a RUNTIME line reports carried beside it, what the listing showed
    beside a DISCOVERED, UNDISCOVERED, or DISCOVERY_FAILED line, and None beside any other line."""
    # Claude Code has no listing; its run reports the skills it found.
    if runtime in discovery.RUNTIMES:
        listing_environment = environment(run.base, run.home / STATE / "scripts" / "listing.jsonl", run.home)
        try:
            found = discovery.list_skills(runtime, executable, run.home, listing_environment, run.timeout, run.talk)
        except discovery.ListingError as exc:
            failed = f"DISCOVERY_FAILED {runtime} {quote(f'cannot read its skill list: {exc}')}"
            yield failed, Listed(runtime, read=False, found=False)
        else:
            yield from discovery_lines(runtime, run.skills, found, run.home, run.unadapted)
    if run.discovery_only:
        return
    yield from ((f"SUPPLIED {runtime} {quote(setting)}", None) for setting in supplied(runtime, run.codex_sandbox))
    for skill in run.skills:
        support = ((run.declared or {}).get(skill) or {}).get(NAMED_RUNTIMES[runtime])
        if support is not None and support.level == runtime_support.NONE:
            yield (
                f"RUNTIME {runtime} {skill} NOT_ATTEMPTED {quote(support.reason)}",
                Outcome(runtime, skill, "NOT_ATTEMPTED"),
            )
            continue
        reason = unsupported(runtime, skill, run.home)
        if reason:
            yield f"RUNTIME {runtime} {skill} UNSUPPORTED {quote(reason)}", Outcome(runtime, skill, "UNSUPPORTED")
            continue
        reachable = run.closure.get(skill, [skill])
        # A run that started the installed copy tested nothing, so the skill runs again, up to run.attempts runs, and
        # each such run keeps its UNCOUNTED line, so the record says how many runs the skill took.
        for attempt in range(1, run.attempts + 1):
            lines = run_skill(
                runtime,
                executable,
                skill,
                run.home,
                run.base,
                run.runner,
                run.timeout,
                reachable,
                run.codex_sandbox,
                version,
                attempt,
            )
            yield from lines
            if not any(isinstance(carried, Outcome) and carried.word == "UNCOUNTED" for _, carried in lines):
                break


def canary(
    skills: list[str],
    runtimes: list[str],
    home: Path,
    *,
    sources: list[Path],
    runner: Runner | None = None,
    which: Callable[[str], str | None] = platform_support.find_executable,
    base_environment: Mapping[str, str] | None = None,
    discovery_only: bool = False,
    timeout: float = DEFAULT_TIMEOUT,
    codex_sandbox: str = DEFAULT_CODEX_SANDBOX,
    talk: discovery.Converse | None = None,
    attempts: int = DEFAULT_ATTEMPTS,
) -> int:
    """Deploy the sources into home, then check each runtime; print the facts, then the record, and return the exit
    code."""
    said: list[str] = []
    versions: dict[str, str] = {}

    def say(line: str) -> None:
        print(line, flush=True)
        said.append(line)

    code = checked(
        skills,
        runtimes,
        home,
        sources=sources,
        runner=runner or run_process,
        which=which,
        base=dict(os.environ if base_environment is None else base_environment),
        discovery_only=discovery_only,
        timeout=timeout,
        codex_sandbox=codex_sandbox,
        talk=talk,
        attempts=attempts,
        say=say,
        versions=versions,
    )
    for line in record(said, versions, places(home)):
        print(line, flush=True)
    return code


def checked(
    skills: list[str],
    runtimes: list[str],
    home: Path,
    *,
    sources: list[Path],
    runner: Runner,
    which: Callable[[str], str | None],
    base: dict[str, str],
    discovery_only: bool,
    timeout: float,
    codex_sandbox: str,
    talk: discovery.Converse | None,
    attempts: int,
    say: Callable[[str], None],
    versions: dict[str, str],
) -> int:
    """The canary's run: each line goes to `say` as it is made, and each runtime found to `versions`."""
    state = home / STATE
    say(f"HOME {quote(forward(home))}")
    try:
        for source_dir in sources:
            identifier = source_id(source_dir)
            code, log = deploy(home, source_dir)
            if code != 0:
                state.mkdir(exist_ok=True)
                log_file = state / f"deploy-{identifier.replace('/', '-')}.log"
                log_file.write_text(log, encoding="utf-8")
                say(f"DEPLOY_FAILED {identifier} {quote(forward(log_file))}")
                return 1
            say(f"DEPLOYED {identifier}")
    finally:
        claim_home(home)
    if (unbounded := bound_home(home)) is not None:
        say(f"FAILED {quote(unbounded)}")
        return 1
    for folder in ("recorder", "scripts", "transcripts"):
        (state / folder).mkdir(parents=True, exist_ok=True)
    (state / "recorder" / "sitecustomize.py").write_text(RECORDER, encoding="utf-8")
    # Line feeds only: Git Bash reads a carriage return as part of the command.
    (state / "recorder" / "bash_env.sh").write_text(BASH_RECORDER, encoding="utf-8", newline="\n")
    ordered = list(dict.fromkeys([FIXTURE_SKILL, EXPANSION_SKILL, *skills]))
    closure = dependencies(sources)
    declared = declarations(sources)
    run = RuntimeChecks(
        skills=ordered,
        home=home,
        base=base,
        runner=runner,
        discovery_only=discovery_only,
        timeout=timeout,
        closure=closure,
        codex_sandbox=codex_sandbox,
        talk=talk,
        declared=declared,
        unadapted=without_adapter(home),
        attempts=attempts,
    )
    listings: list[Listed] = []
    outcomes: list[Outcome] = []
    reasons = []
    for runtime in runtimes:
        executable = which(runtime)
        if executable is None:
            say(f"SKIPPED {runtime} {quote(f'{runtime} is not installed')}")
            reasons.append(f"{runtime} is not installed")
            continue
        version = read_version(executable, runner, base, home)
        versions[runtime] = version_text(version)
        shown: list[Listed] = []
        found: list[Outcome] = []
        for line, carried in check_runtime(runtime, executable, run, version):
            say(line)
            shown += [carried] if isinstance(carried, Listed) else []
            found += [carried] if isinstance(carried, Outcome) else []
        listings += shown
        outcomes += found
        if not checks(shown, found):
            reasons.append(unchecked(runtime, shown, discovery_only))
    matrix = compare(outcomes, declared)
    for matrix_line in matrix:
        say(matrix_line.text)
    # A runtime whose skill list could not be read proves nothing about it, so it fails the run as a miss does, and
    # so does a run that checked no runtime, as `deploy.py verify` fails when it finds none to verify.
    nothing = not checks(listings, outcomes)
    if nothing:
        what = "discovery" if discovery_only else "discovery or run"
        say(f"NOTHING_CHECKED {quote(f'no runtime was checked for {what}: ' + '; '.join(reasons))}")
    unestablished = nothing or not all(listing.found for listing in listings)
    return 1 if unestablished or not all(matrix_line.agrees for matrix_line in matrix) else 0


def read_version(executable: str, runner: Runner, base: Mapping[str, str], home: Path) -> tuple[int, ...] | None:
    """The version the runtime's `--version` prints, read as `deploy.py check` reads it, or None."""
    environment = {**without_repository_variables(base), **PINNED_VERSION}
    completed = runner([executable, "--version"], home, environment, VERSION_TIMEOUT)
    return parse_version(completed.stdout) if completed.returncode == 0 and not completed.error else None


def version_text(version: tuple[int, ...] | None) -> str:
    return format_version(version) if version else "unknown"


def runtime_version(executable: str, runner: Runner, base: Mapping[str, str], home: Path) -> str:
    """The version the runtime's `--version` prints, read as `deploy.py check` reads it, or `unknown`."""
    return version_text(read_version(executable, runner, base, home))


def places(home: Path) -> dict[Path, str]:
    """The paths a record must not name, each with the placeholder it names instead: the throwaway home, this
    checkout, and the profile folder the runtimes read skills from."""
    return {home: "<temp>", REPOSITORY_ROOT: "<source>", platform_support.home_directory(): "<home>"}


def placeholders(line: str, paths: Mapping[Path, str]) -> str:
    """The line with each of the paths, and anything under it, named by its placeholder instead, the longest path first
    so one inside another, as the home under the temporary directory in the profile, keeps its own. A path is matched
    as the line writes it, with forward slashes, as given, or escaped in a quoted string, and without regard to case,
    since a runtime may name a path in another case where the file system folds it and naming too much costs a record
    nothing, but only up to the end of a name, so a sibling whose name it starts is kept."""
    for path, placeholder in sorted(paths.items(), key=lambda item: len(str(item[0])), reverse=True):
        forms = sorted({forward(path), str(path), quote(str(path))[1:-1]}, key=len, reverse=True)
        alternatives = "|".join(re.escape(form) for form in forms)
        pattern = re.compile(f"(?:{alternatives})" + r"(?![^\\/\s\"'])", re.IGNORECASE)
        # A replacement string reads a backslash as an escape, so one in a placeholder is doubled.
        line = pattern.sub(placeholder.replace("\\", "\\\\"), line)
    return line


def record(lines: Sequence[str], versions: Mapping[str, str], paths: Mapping[Path, str]) -> list[str]:
    """The block a pull request's Validation section holds: each runtime's version, then the lines of the kinds
    RECORDED names, in the order the run printed them, with every one of the paths named by its placeholder."""
    body = [f"VERSION {runtime} {version}" for runtime, version in versions.items()]
    body += [placeholders(line, paths) for line in lines if line.split(" ", 1)[0] in RECORDED]
    return ["RECORD_BEGIN", *body, "RECORD_END"]


def shipped_through(src: deploy_source.Source, skill: str) -> list[tuple[str, str]]:
    """The shipped skills a change to `skill` reaches, each with the hidden dependency it went through, if any: the
    skill itself when it is selectable, and otherwise each skill that declares it in skill_deps, directly or through
    another hidden one."""
    reached: list[tuple[str, str]] = []
    pending, seen = [skill], {skill}
    while pending:
        name = pending.pop(0)
        if src.skills[name].selectable:
            reached.append((name, "" if name == skill else skill))
            continue
        for declarer in sorted(other for other, item in src.skills.items() if name in item.skill_deps):
            if declarer not in seen:
                seen.add(declarer)
                pending.append(declarer)
    return reached


def reached_by(path: str, src: deploy_source.Source) -> list[tuple[str, str]]:
    """The skills a changed repository path reaches directly, each with how, before hidden ones are followed."""
    parts = path.split("/")
    if parts[0] == "skills" and len(parts) > 2 and parts[1] in src.skills:
        return [(parts[1], "")]
    if parts[0] == "skills" and len(parts) > 1 and parts[1] in src.shared_assets:
        asset = parts[1]
        return [(name, f"the shared asset {asset}") for name, item in src.skills.items() if asset in item.shared_deps]
    if len(parts) == 2 and parts[0] == "deploy-meta" and parts[1].endswith(".json") and parts[1][:-5] in src.skills:
        return [(parts[1][:-5], "")]
    if len(parts) == 2 and parts[0] == "agents" and parts[1].endswith(".md"):
        agent = parts[1][:-3]
        return [(name, f"the agent {agent}") for name, item in src.skills.items() if agent in item.agent_deps]
    return []


def changed_skills(
    paths: Iterable[str], src: deploy_source.Source, user_only_skill: Callable[[str], bool]
) -> dict[str, str]:
    """Each shipped skill the changed paths reach, by name, with the first path that reaches it and how."""
    named: dict[str, str] = {}
    renderer = False
    for path in sorted(paths):
        renderer = renderer or path == ADAPTER_RENDERER
        for skill, via in reached_by(path, src):
            for shipped, hidden in shipped_through(src, skill):
                how = [part for part in (via, f"the hidden dependency {hidden}" if hidden else "") if part]
                named.setdefault(shipped, f"{path}, through {' and '.join(how)}" if how else path)
    if renderer:
        selectable = sorted(name for name, item in src.skills.items() if item.selectable)
        for only_user, kind in ((False, "the model may start"), (True, "only the user may start")):
            if any(user_only_skill(name) == only_user for name in named):
                continue
            chosen = next((name for name in selectable if user_only_skill(name) == only_user), None)
            if chosen is not None:
                named[chosen] = f"{ADAPTER_RENDERER} writes every adapter, so one skill {kind}"
    return dict(sorted(named.items()))


def changed_paths(root: Path, ref: str, client: GitClient = GIT) -> tuple[str, list[str]]:
    """The commit `ref` and HEAD share, and every path changed since it: committed, staged, unstaged, or untracked,
    both sides of a rename, but an untracked AppleDouble sidecar macOS writes on a FAT, exFAT, or SMB volume, or
    `.DS_Store` Finder writes, as `working_tree_changes.changed_since` reads them."""
    base = output_line(client.output(["merge-base", ref, "HEAD"], directory=root))
    return base, [change.path for change in working_tree_changes.changed_since(client, root, base)]


def changed_since(ref: str | None, root: Path = REPOSITORY_ROOT, client: GitClient = GIT) -> int:
    """Print the shipped skills the change since `ref`, the last release HEAD holds when None, reaches; start
    nothing."""
    try:
        since = ref or last_release(client, root, "HEAD")
        if since is None:
            print(f"FAILED {quote('no release tag reaches HEAD; pass --changed-since REF')}")
            return 1
        base, paths = changed_paths(root, since, client)
        source_paths = Paths(root, root)
        src = deploy_source.discover(source_paths, deploy_source.load_source_id(source_paths))
    except GitError as exc:
        print(f"FAILED {quote(str(exc))}")
        return 1
    except DeployError as exc:
        print(f"FAILED {quote(exc.one_line())}")
        return 1
    print(f"SINCE {since} {base}")
    named = changed_skills(paths, src, lambda name: starts_only_by_user(src.skills[name].directory / "SKILL.md"))
    for skill, why in named.items():
        print(f"CHANGED {skill} {quote(why)}")
    if not named:
        print(f"NOTHING_CHANGED {quote(f'no change since {since} reaches a shipped skill')}")
    return 0


def create_home() -> Path:
    """A new, empty folder in the temporary directory ejryan89-skill-core's `private_folder.temporary_directory`
    judges, named like tempfile.mkdtemp's but made with the mode platform_support.SANDBOX_READABLE_DIRECTORY_MODE
    gives, so every Codex sandbox the canary may choose can read it. mkdtemp's own 0o700 gives the folder, on Windows,
    an access control list that Codex's unelevated sandbox cannot read, though MXC's can; elsewhere the mode is
    mkdtemp's. Raises the OSError of a temporary directory another account could rename, naming it, before anything
    is made."""
    parent = private_folder.temporary_directory()
    for _ in range(tempfile.TMP_MAX):
        home = parent / f"{HOME_PREFIX}{secrets.token_hex(6)}"
        try:
            home.mkdir(platform_support.SANDBOX_READABLE_DIRECTORY_MODE)
        except FileExistsError:
            continue
        return resolved_path(home)
    raise FileExistsError(f"no unused name for a canary home under {parent}")


def start_home(make: Callable[[], Path] | None = None) -> Path | None:
    """A new home from `make`, by default create_home, or None once a FAILED line names why none could be made, such
    as a temporary directory another account could rename, which nothing is made in."""
    try:
        return make() if make is not None else create_home()
    except OSError as exc:
        print(f"FAILED {quote(f'cannot make a canary home: {exc}')}")
        return None


def bound_home(home: Path, git: GitClient = GIT) -> str | None:
    """Make the deployed home a git repository of its own, so each runtime started there reads project skills and
    agents from the home alone, never from the temporary directory and the folders above it (ejryan89-skill-core's
    `search_boundary`); why git could not, or None. It runs after the deployments, which take only an empty home."""
    try:
        search_boundary.bound_search(home, git)
    except GitError as exc:
        return f"{UNBOUNDED}: {flat_text(str(exc))}"
    return None


def claim_home(home: Path) -> None:
    """Mark the home as one the canary made, naming it, which --remove-home requires. The deployer takes a
    --canary-home only while it is empty or holds the deployer's own marker, so this is written after the
    deployments, a failed one included."""
    (home / STATE).mkdir(exist_ok=True)
    record = {"made_by": "tools/runtime_canary.py", "home": forward(home)}
    json_writer.write(home / STATE / HOME_MARKER, record)


def claimed(home: Path) -> bool:
    """Whether the home holds the marker claim_home writes, naming this home, with no link on the way to it."""
    state, marker = home / STATE, home / STATE / HOME_MARKER
    try:
        # A path whose metadata cannot be read is judged as a link is: not this tool's claim.
        if any(platform_support.is_link_or_junction(path) for path in (state, marker)):
            return False
        record = json_reader.read_file(marker)
    except (OSError, ValueError):
        return False
    named = record.get("home") if isinstance(record, dict) else None
    return isinstance(named, str) and lexical(named) == lexical(home)


def remove_home(directory: str) -> int:
    """Delete a home the canary made, a HOME_PREFIX directory directly in the temporary directory that holds the
    marker naming it, and nothing else."""
    home = Path(directory)
    temporary = resolved_path(tempfile.gettempdir())
    resolved = resolved_path(home)
    if (
        not is_plain_directory(home)
        or not resolved.is_dir()
        or resolved.parent != temporary
        or not resolved.name.startswith(HOME_PREFIX)
    ):
        print(f"FAILED {quote(f'{forward(home)} is not a home the canary made under {forward(temporary)}')}")
        return 1
    if not claimed(resolved):
        marker = f"{STATE}/{HOME_MARKER}"
        print(f"FAILED {quote(f'{forward(resolved)} holds no {marker} naming it, so the canary did not make it')}")
        return 1
    try:
        shutil.rmtree(resolved)
    except OSError as exc:
        print(f"FAILED {quote(f'cannot remove {forward(resolved)}: {exc}')}")
        return 1
    print(f"REMOVED {quote(forward(resolved))}")
    return 0


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="python tools/runtime_canary.py",
        description="Deploy into a throwaway home and check that each runtime finds and runs the skills.",
    )
    parser.add_argument("skills", nargs="*", metavar="SKILL", help="shipped skills to check besides the fixture")
    parser.add_argument(
        "--runtime",
        action="append",
        choices=RUNTIMES,
        dest="runtimes",
        help="check only this runtime; repeatable (default: all three)",
    )
    parser.add_argument("--discovery-only", action="store_true", help="list skills; run no model")
    parser.add_argument("--remove-home", metavar="DIR", help="delete a home an earlier run printed as HOME, and exit")
    parser.add_argument("--keep-home", action="store_true", help="keep the home after a run that passed")
    parser.add_argument(
        "--changed-since",
        nargs="?",
        const=LAST_RELEASE,
        metavar="REF",
        help="name the shipped skills changed since REF (default: the last release), start nothing, and exit",
    )
    parser.add_argument(
        "--timeout",
        type=positive_seconds,
        default=DEFAULT_TIMEOUT,
        metavar="SECONDS",
        help=f"limit for each runtime run (default: {DEFAULT_TIMEOUT})",
    )
    parser.add_argument(
        "--attempts",
        type=whole_number.argument(1),
        default=DEFAULT_ATTEMPTS,
        metavar="RUNS",
        help=f"runs of a skill on a runtime while each starts the installed copy (default: {DEFAULT_ATTEMPTS})",
    )
    parser.add_argument(
        "--codex-sandbox",
        choices=CODEX_SANDBOXES,
        default=DEFAULT_CODEX_SANDBOX,
        help=f"Windows sandbox mode Codex runs with (default: {DEFAULT_CODEX_SANDBOX})",
    )
    options = parser.parse_args(arguments)
    if options.remove_home is not None or options.changed_since is not None:
        option = "--remove-home" if options.remove_home is not None else "--changed-since"
        if options.skills:
            parser.error(f"{option} takes no SKILL")
        if options.keep_home or (options.remove_home is not None and options.changed_since is not None):
            parser.error(f"{option} makes no home, so it takes no other home option")
        if options.remove_home is not None:
            return remove_home(options.remove_home)
        if options.changed_since is LAST_RELEASE:
            return changed_since(None)
        if not options.changed_since.strip():
            parser.error("--changed-since takes a commit, not an empty value")
        if options.changed_since.startswith("-"):
            parser.error(f"--changed-since takes a commit, not an option: {options.changed_since}")
        return changed_since(options.changed_since)
    sources = [REPOSITORY_ROOT, FIXTURE_SOURCE]
    # A source the deployer cannot read names no skills, so a SKILL is judged only when every source can be read;
    # otherwise the deployment stops the run with the deployer's own reason.
    unknown = [skill for skill in options.skills if skill not in dependencies(sources)]
    if unknown and all(discoverable(source) for source in sources):
        parser.error(f"unknown skill: {listed_names(unknown, line=str)}")
    refused = checkout_trust.refusal(checkout_trust.reader(REPOSITORY_ROOT))
    if refused is not None:
        print(f"FAILED {quote(refused)}")
        return 1
    home = start_home()
    if home is None:
        return 1
    code = canary(
        options.skills,
        options.runtimes or list(RUNTIMES),
        home,
        sources=sources,
        discovery_only=options.discovery_only,
        timeout=options.timeout,
        codex_sandbox=options.codex_sandbox,
        attempts=options.attempts,
    )
    return finish(home, code, options.keep_home)


def finish(home: Path, code: int, keep: bool) -> int:
    """Remove the home after a run that passed, unless asked to keep it, and keep it after one that failed, for its
    transcripts; the run's exit code, or 1 when the home could not be removed."""
    if keep or code != 0:
        why = "--keep-home was given" if keep else "the run failed, so its transcripts stay for reading"
        print(f"HOME_KEPT {quote(forward(home))} {quote(f'{why}; remove it with --remove-home')}")
        return code
    return remove_home(str(home))


if __name__ == "__main__":
    run_main(lambda: main(sys.argv[1:]), errors="backslashreplace")
