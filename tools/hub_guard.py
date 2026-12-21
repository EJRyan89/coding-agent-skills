"""The hub guard: the Claude Code PreToolUse hook .claude/settings.json runs, which reads the hook JSON on stdin.

Usage:
  python tools/hub_guard.py   reads one PreToolUse event on stdin and prints a deny decision, or nothing

The guard catches the accidents a session makes in the hub, and is no sandbox: while a hub is guarded it refuses an
Edit, Write, or NotebookEdit whose target lies in the hub, a git call that acts on the hub in any form but the read-only
ones READ_ONLY_FORMS declares, and a redirection whose target lies in the hub, whether the command runs through the Bash
tool, the PowerShell tool, or the Monitor tool, whose command runs in Bash. It reads a command for its git calls, where
each acts, and its redirections, Bash by ejryan89-skill-core's bash_syntax.py grammar and PowerShell by PowerShell's own
parser (tools/hub_guard-powershell.ps1); every other part is a program the guard does not read, which it allows, and
ejryan89-skill-core's hub_state.py check, which the shepherd and repo-cleanup run, reports a hub a missed write left
changed.
docs/parallel-sessions.md ("The guard's contract") states the contract. Every decision is made here. It finds the
checkout that holds a path, and runs git, through tools/worktrees.py, which owns the hub and its worktrees. It is inert
unless `git config coding-agent-skills.hubGuard true` was set in this clone.

Exit status:
  0  the hook answered: a deny decision printed, or nothing, which allows the call
  1  a last line FAILED <reason>
"""

from __future__ import annotations

import array
import base64
import contextlib
import enum
import functools
import math
import os
import re
import shlex
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, TypeGuard

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))

import bash_syntax
import command_wrappers
import executable_locator
import file_presence
import hook_decision
import json_reader
import json_writer
import whole_number
from bounded_process import run_bounded
from console import read_utf8_input, run_main
from flat_text import reason_line
from git_client import (
    CARRIER_OPTIONS,
    CONFIG_READ_ACTIONS,
    CONFIG_READ_OPTIONS,
    CONFIG_VALUE_OPTIONS,
    GREP_VALUED,
    PLAIN_ACTIONS,
    CarrierOptions,
    GitError,
    GitResult,
    carried_option,
    failure_message,
    output_line,
    output_lines,
)
from git_client import GLOBAL_VALUE_OPTIONS as GIT_OPTIONS_WITH_VALUE
from hub_state import GUARD_SETTING
from job_tree import process_tree
from option_reader import Word
from path_containment import may_lie_in, within
from path_keys import name_key
from powershell_startup import POWERSHELL_PROGRAMS, StartupCommand, UnknownWord, startup_command
from text_lines import text_lines

from deployer import platform_support
from tools import worktrees
from tools.worktrees import CLIENT, GUARD_GIT_TIMEOUT_SECONDS, MAIN, Checkout, same_path

FILE_TOOLS = {"Edit", "NotebookEdit", "Write"}
# The options of git's subcommands that write a file at a path they are given, read in every spelling git's option
# parser takes: a long option exactly, with its value after = or as the next word, or abbreviated to any prefix of its
# name; a short one alone, with its value attached, or in a bundle. Each written path is judged as a redirection's
# target is (read_written, hub_protected), from where git starts. GIT_OUTPUT is read in every subcommand, since each
# that reads git's diff or revision options takes it (GIT_OUTPUT_SUBCOMMANDS); config's --file is judged by
# config_refusal. A root, under which git writes the files it checks out or patches (checkout-index's --prefix, the
# --directory of am and apply), is judged the same way: a root in a hub's tracked surface writes there.
# `tests/tools/test_hub_guard_git_options.py` holds every option `git <subcommand> -h` lists with a path for its value,
# or named as a root, to one of these tables or GIT_PATH_OPTIONS_READ.
GIT_OUTPUT = "--output"
GIT_WRITING_OPTIONS: dict[str, frozenset[str]] = {
    "am": frozenset({"--directory"}),
    "apply": frozenset({"--build-fake-ancestor", "--directory"}),
    "archive": frozenset({"-o"}),
    "bugreport": frozenset({"-o", "--output-directory"}),
    "checkout--worker": frozenset({"--prefix"}),
    "checkout-index": frozenset({"--prefix"}),
    "clone": frozenset({"--separate-git-dir"}),
    "credential-cache": frozenset({"--socket"}),
    "credential-store": frozenset({"--file"}),
    "diagnose": frozenset({"-o", "--output-directory"}),
    "fast-export": frozenset({"--export-marks"}),
    "fast-import": frozenset({"--export-marks"}),
    "format-patch": frozenset({"-o", "--output-directory"}),
    "gc": frozenset({"--expire-to"}),
    "index-pack": frozenset({"-o"}),
    "init": frozenset({"--separate-git-dir"}),
    "init-db": frozenset({"--separate-git-dir"}),
    "mailsplit": frozenset({"-o"}),
    "read-tree": frozenset({"--index-output"}),
    "repack": frozenset({"--expire-to", "--filter-to"}),
}
# The subcommands that write a file in the directory git starts in when no option or operand names another: a patch
# per commit, a report, a diagnostics archive, a blob's temporary copy, a repository, and a clone's directory, named
# after its repository. format-patch's --stdout writes none.
GIT_DEFAULT_WRITES = frozenset({"bugreport", "clone", "diagnose", "format-patch", "init", "init-db", "unpack-file"})


PRESENCE_ALLOWED = {
    "moved_to": (
        "a target it cannot stat leaves both places open, as one that is no directory does, so a failed stat never "
        "settles where the shell is"
    ),
}


@dataclass(frozen=True)
class OperandWriter:
    """How a git subcommand writes a file at a path its operands name, read by operand_writes.

    first is the first of its operands it writes, and count how many from there, None for every one after it,
    counted after its own subcommand's word where the table's key names one; valued are the options that take the
    next word as their value, so that word is no operand; modes are the boolean options of which the last given must
    be on for it to write at all, as an in-place mode; stdout are the options with which it writes no operand,
    printing instead; repository says each operand it writes names a repository, which git looks for with `.git`
    after it too, and transport that git reads that operand as a transport's, which may be a URL (repository_paths);
    repository_options are the options whose value names that repository too, read in every spelling git's option
    parser takes (option_arguments); action is the word its first operand must be for it to write at all, for a
    subcommand whose own action stands among its operands wherever its options leave it, as git subtree's does. An
    empty modes writes without one."""

    first: int = 0
    count: int | None = None
    valued: frozenset[str] = frozenset()
    modes: frozenset[str] = frozenset()
    stdout: frozenset[str] = frozenset()
    repository: bool = False
    transport: bool = False
    repository_options: frozenset[str] = frozenset()
    action: str | None = None


# The git subcommands that write a file at a path an operand names, each keyed by its name, or by its name and the
# word of its own subcommand that writes: pack-objects a pack beside its base name, index-pack an index beside its pack,
# init a repository in its directory, clone its directory after the repository it copies, bundle create its bundle,
# worktree add the new worktree and worktree move the place it moves one to, mailinfo the message and the patch it
# splits a mail into, merge-file the merge into its first file unless it prints it or merges objects,
# interpret-trailers each file it is given in its in-place mode, and push and send-pack, and receive-pack on the side
# that receives, the refs and objects of the repository each names, whose hooks run there and whose work tree a
# receive.denyCurrentBranch of updateInstead updates; push's --repo names its repository too; subtree push hands
# the repository it names to git push, its action read as its first operand, since git subtree reads its options
# through git's own parser, which lets them stand before the action as after it. Each
# written operand is judged as a redirection's target is (read_written, hub_protected), from where git starts.
# `tests/tools/test_hub_guard_git_options.py` holds each writer's valued options to the ones its `-h` lists, and every
# operand its usage names with a path and every boolean option its `-h` says writes to a row here or to
# GIT_OPERANDS_READ or GIT_MODES_READ with a reason.
GIT_OPERAND_WRITERS: dict[str, OperandWriter] = {
    "bundle create": OperandWriter(count=1, valued=frozenset({"--version"})),
    "clone": OperandWriter(
        first=1,
        valued=frozenset(
            {
                *("-b", "--branch", "--bundle-uri", "-c", "--config", "--depth", "--filter", "-j", "--jobs", "-o"),
                *("--origin", "--ref-format", "--reference", "--reference-if-able", "--revision"),
                *("--separate-git-dir", "--server-option", "--shallow-exclude", "--shallow-since", "--template"),
                *("-u", "--upload-pack"),
            }
        ),
    ),
    "index-pack": OperandWriter(valued=frozenset({"-o"})),
    "init": OperandWriter(
        valued=frozenset(
            {"-b", "--initial-branch", "--object-format", "--ref-format", "--separate-git-dir", "--template"}
        )
    ),
    "init-db": OperandWriter(
        valued=frozenset(
            {"-b", "--initial-branch", "--object-format", "--ref-format", "--separate-git-dir", "--template"}
        )
    ),
    "interpret-trailers": OperandWriter(
        valued=frozenset({"--if-exists", "--if-missing", "--trailer", "--where"}), modes=frozenset({"--in-place"})
    ),
    "mailinfo": OperandWriter(valued=frozenset({"--encoding", "--quoted-cr"})),
    "merge-file": OperandWriter(
        count=1,
        valued=frozenset({"-L", "--diff-algorithm", "--marker-size"}),
        stdout=frozenset({"-p", "--stdout", "--object-id"}),
    ),
    "pack-objects": OperandWriter(
        valued=frozenset(
            {
                *("--compression", "--depth", "--filter", "--index-version", "--keep-pack", "--max-pack-size"),
                *("--missing", "--name-hash-version", "--threads", "--uri-protocol", "--window", "--window-memory"),
            }
        ),
        stdout=frozenset({"--stdout"}),
    ),
    "push": OperandWriter(
        count=1,
        valued=frozenset({"--exec", "-o", "--push-option", "--receive-pack", "--recurse-submodules", "--repo"}),
        repository=True,
        transport=True,
        repository_options=frozenset({"--repo"}),
    ),
    "receive-pack": OperandWriter(count=1, repository=True),
    "send-pack": OperandWriter(
        count=1,
        valued=frozenset({"--exec", "--push-option", "--receive-pack", "--remote"}),
        repository=True,
        transport=True,
    ),
    "subtree": OperandWriter(
        first=1,
        count=1,
        valued=frozenset({"-P", "--prefix", "-b", "--branch", "-m", "--message", "--annotate", "--onto"}),
        repository=True,
        transport=True,
        action="push",
    ),
    "worktree add": OperandWriter(count=1, valued=frozenset({"-b", "-B", "--reason"})),
    "worktree move": OperandWriter(first=1, count=1),
}
# A drive's letter and colon, as `C:` opens a Windows path.
DRIVE_LETTER = re.compile(r"[A-Za-z]:")
GIT_OPERAND_SUBCOMMANDS = frozenset(key.split(" ")[0] for key in GIT_OPERAND_WRITERS)
# The subcommands that write a file at a path a file they read names, in a mode their boolean option turns on, so the
# path is one the text does not settle: apply's --unsafe-paths lets a patch's own paths lie outside the work tree. Each
# row is read as a GIT_OPERAND_WRITERS row's modes are, by its modes and its options with a value, so a value spelled
# as the mode's --no- form is a value; it writes no operand.
GIT_UNREAD_MODES: dict[str, OperandWriter] = {
    "apply": OperandWriter(
        count=0,
        valued=frozenset({"--exclude", "--include", "--whitespace", "-C", "-p"}),
        modes=frozenset({"--unsafe-paths"}),
    ),
}
# The operands a subcommand's usage names with a path that it does not write outside the checkout it runs in: each is
# read, names a path in the repository, or is written only in the work tree of the checkout it runs in, which
# READ_ONLY_FORMS judges in a hub, whose git refuses a path outside it. A subcommand GIT_OPERAND_WRITERS names is held
# to its row there instead.
GIT_OPERANDS_READ: dict[str, str] = {
    **dict.fromkeys(
        ("am <mbox>", "am <Maildir>", "apply <patch>", "mailsplit <mbox>", "mailsplit <Maildir>"),
        "reads the mail or the patch",
    ),
    **dict.fromkeys(("bisect <logfile>", "hash-object <file>", "pack-redundant <pack-filename>"), "reads the file"),
    "fetch-pack <directory>": "names the repository it fetches from",
    "upload-pack <directory>": "names the repository it serves, which it only reads",
    "config <file-option>": "is judged by config_refusal",
    **dict.fromkeys(
        (
            *("add <pathspec>", "annotate <file>", "archive <path>", "bisect <pathspec>", "blame <file>"),
            *("cat-file <path|tree-ish>", "check-attr <pathname>", "check-ignore <pathname>", "checkout <file>"),
            *("checkout-index <file>", "clean <pathspec>", "commit <pathspec>", "diff <path>", "diff <pathspec>"),
            *("diff-files <path>", "diff-index <path>", "diff-tree <path>", "difftool <path>", "fast-export <path>"),
            *("grep <path>", "history <pathspec>", "last-modified <pathspec>", "log <path>", "ls-files <file>"),
            *("ls-tree <path>", "merge-index <filename>", "pickaxe <file>", "rerere <pathspec>", "reset <pathspec>"),
            *("rev-list <path>", "rm <pathspec>", "shortlog <path>", "show <path>", "stage <pathspec>"),
            *("stash <pathspec>", "status <pathspec>", "update-index <file>", "whatchanged <path>"),
        ),
        "names paths in the repository or in the work tree it runs in",
    ),
    **dict.fromkeys(
        ("mv <destination>", "mv <destination-directory>"),
        "moves within the work tree it runs in, and git refuses a destination outside it",
    ),
}
# The boolean options a subcommand's `-h` says write or overwrite that write nowhere a path names: in the work tree or
# the git directory of the repository the call runs in, which READ_ONLY_FORMS judges in a hub, or only refs or
# objects.
GIT_MODES_READ: dict[str, str] = {
    **dict.fromkeys(
        ("checkout-index -f", "checkout-index --force", "checkout-index --temp"),
        "writes in the work tree it runs in, or beside the prefix GIT_WRITING_OPTIONS judges",
    ),
    **dict.fromkeys(("fetch -f", "fetch --force", "pull -f", "pull --force"), "overwrites a ref"),
    **dict.fromkeys(("fsck --lost-found", "fsck-objects --lost-found"), "writes in the git directory it runs in"),
    "hash-object -w": "writes an object",
}
# The options of git's subcommands that start a command or a program their value names, which the guard does not
# read and which may run git: refused while a hub is guarded.
# ejryan89-skill-core's git_client.CARRIER_OPTIONS is the catalogue its plain client refuses; the guard adds the
# subcommands that client never runs at all, so its catalogue leaves them out: difftool's command, filter-branch's
# shell filters, init-db's template, whose hooks a later git call runs, and the command git shell's -c runs, which may
# be git-receive-pack naming any repository. A bisect or submodule action outside
# git_client.PLAIN_ACTIONS, `bisect run` and `submodule foreach` among them, runs a command too.
GIT_RUNNING_OPTIONS: dict[str, CarrierOptions] = {
    **CARRIER_OPTIONS,
    "difftool": CarrierOptions(frozenset({"extcmd"}), frozenset("x")),
    "filter-branch": CarrierOptions(
        frozenset(
            {"setup", "env-filter", "tree-filter", "index-filter", "parent-filter", "msg-filter", "commit-filter"}
            | {"tag-name-filter"}
        )
    ),
    "init-db": CarrierOptions(frozenset({"template"})),
    "shell": CarrierOptions(frozenset(), frozenset("c")),
}
# The subcommands whose words the guard cannot read as git's option parser reads them, and some of which run a
# command, so a call given any word is read as a running option's (running_spelling). remote-ext, the ext:: remote
# helper, starts the command line its address names, which may be git-receive-pack naming any repository; it takes no
# options, so every word is an operand, `--` and a word the text does not settle among them. send-email, a Perl
# script, runs the commands its --sendmail-cmd, --to-cmd, --cc-cmd, and --header-cmd name, and the program an absolute
# --smtp-server names, and reads its options as Getopt::Long does, with one dash, a `+`, or in any case, passing a word
# it does not know to git format-patch after its own output folder, so a --output-directory there writes the patches
# where it names. So the unsettled-word refusal never needs to name either.
GIT_RUNNING_OPERANDS = frozenset({"remote-ext", "send-email"})
# The subcommands that read git's diff or revision options, among them GIT_OUTPUT, found by running each builtin with
# it: a word of theirs the text does not settle may be that option, so one is refused while a hub is guarded, as it
# is for every subcommand the tables above name.
GIT_OUTPUT_SUBCOMMANDS = frozenset(
    {
        *("annotate", "archive", "backfill", "blame", "bundle", "cherry-pick", "diff", "diff-files", "diff-index"),
        *("diff-pairs", "diff-tree", "fast-export", "format-patch", "last-modified", "log", "pickaxe", "range-diff"),
        *("reflog", "rev-list", "revert", "shortlog", "show", "stash", "whatchanged"),
    }
)
# The options `git <subcommand> -h` lists with a path for its value that neither write a file nor run a command: each
# reads the file, or names a place in the repository rather than a file git writes.
GIT_PATH_OPTIONS_READ: dict[str, str] = {
    **dict.fromkeys(
        (
            *("add --pathspec-from-file", "checkout --pathspec-from-file", "commit --pathspec-from-file"),
            *("reset --pathspec-from-file", "restore --pathspec-from-file", "rm --pathspec-from-file"),
            "stage --pathspec-from-file",
        ),
        "reads the paths to act on from the file",
    ),
    **dict.fromkeys(
        ("am --exclude", "am --include", "apply --exclude", "apply --include"), "names the paths a patch applies to"
    ),
    **dict.fromkeys(
        (
            *("annotate --ignore-revs-file", "blame --ignore-revs-file", "pickaxe --ignore-revs-file"),
            *("annotate -S", "blame -S", "pickaxe -S", "annotate --contents", "blame --contents"),
            "pickaxe --contents",
        ),
        "reads the revisions or contents to blame from the file",
    ),
    "archive --add-file": "reads the file into the archive",
    "archive --prefix": "names a directory inside the archive",
    "write-tree --prefix": "names a directory of the index whose tree it writes as an object",
    "archive --add-virtual-file": "adds the content its value gives to the archive",
    "check-mailmap --mailmap-file": "reads the mailmap from the file",
    **dict.fromkeys(("clone --recurse-submodules", "clone --recursive"), "names the submodules to clone, by pathspec"),
    **dict.fromkeys(
        (
            *("commit -F", "commit --file", "commit -t", "commit --template", "commit-tree -F", "fmt-merge-msg -F"),
            *("fmt-merge-msg --file", "merge -F", "merge --file", "tag -F", "tag --file"),
        ),
        "reads a message from the file",
    ),
    **dict.fromkeys(
        ("commit-graph --object-dir", "multi-pack-index --object-dir"),
        "names the object store to read and write, which holds only objects and their indexes",
    ),
    **dict.fromkeys(
        (
            *("diff -O", "diff-files -O", "diff-index -O", "diff-pairs -O", "diff-tree -O", "range-diff -O"),
            *("diff --rotate-to", "diff --skip-to", "diff-pairs --rotate-to", "diff-pairs --skip-to"),
            *("range-diff --rotate-to", "range-diff --skip-to"),
        ),
        "reads the order of the paths it shows, or names a path to start at",
    ),
    **dict.fromkeys(
        ("fast-export --import-marks", "fast-export --import-marks-if-exists"), "reads marks from the file"
    ),
    **dict.fromkeys(
        ("fast-import --import-marks", "fast-import --import-marks-if-exists"), "reads marks from the file"
    ),
    **dict.fromkeys(
        ("fast-import --rewrite-submodules-from", "fast-import --rewrite-submodules-to"), "reads a marks file"
    ),
    **dict.fromkeys(("format-patch --description-file", "format-patch --signature-file"), "reads text for the patches"),
    "grep -f": "reads patterns from the file",
    "hash-object --path": "names the path whose attributes apply",
    **dict.fromkeys(("log -L", "show -L", "whatchanged -L"), "names a range of lines of a tracked file"),
    **dict.fromkeys(
        ("ls-files -X", "ls-files --exclude-from", "ls-files --exclude-per-directory"),
        "reads exclude patterns from the file",
    ),
    "read-tree --prefix": "names a directory inside the index",
}
# The settings a command line may hand git with -c or --config-env while a hub is guarded: the ones the guard reads
# itself (core.worktree, alias.<name>), and ones that change only how git prints, who a commit is by, or which
# repositories it trusts. Every other setting is refused, since many run a command (core.pager, pager.<command>,
# core.fsmonitor, core.sshCommand, diff.external, credential.helper, a filter's command) or choose where git writes
# (core.hooksPath, format.outputDirectory).
GIT_SETTINGS_UNDERSTOOD = frozenset(
    {
        *("core.worktree", "core.quotepath", "core.autocrlf", "core.safecrlf", "core.eol", "core.abbrev"),
        *("core.longpaths", "core.filemode", "core.ignorecase", "core.symlinks", "user.name", "user.email"),
        *("author.name", "author.email", "committer.name", "committer.email", "safe.directory"),
        *("init.defaultbranch", "log.date", "log.decorate", "log.abbrevcommit", "log.showroot", "log.follow"),
        *("log.mailmap", "diff.renames", "diff.algorithm", "diff.noprefix", "diff.mnemonicprefix", "diff.context"),
        *("diff.interhunkcontext", "diff.relative", "diff.statgraphwidth", "gc.auto", "maintenance.auto"),
        *("pull.rebase", "pull.ff", "fetch.prune", "fetch.prunetags", "fetch.parallel", "rebase.autosquash"),
        *("rebase.autostash", "versionsort.suffix", "tag.sort", "branch.sort", "status.showuntrackedfiles"),
        *("commit.gpgsign", "tag.gpgsign", "protocol.version"),
    }
)
# The sections every one of whose settings a command line may hand git: aliases, which the guard reads, and colors,
# advice, columns, and encodings, which change only how git prints.
GIT_SECTIONS_UNDERSTOOD = frozenset({"alias", "color", "advice", "column", "i18n"})
# git config's forms that only read: an action that reads, git_client's CONFIG_READ_OPTIONS, or a subcommand that does,
# its CONFIG_READ_ACTIONS, and beside it only the options that change what is read or how it prints, these and the
# ones that take a value as the next word or after =, git_client's CONFIG_VALUE_OPTIONS and -f. Any other option, an
# abbreviation included, may write, so a git config holding one is judged as one that writes (config_refusal).
CONFIG_MODIFIERS = frozenset(
    {
        *("--global", "--system", "--local", "--worktree", "--bool", "--int", "--bool-or-int", "--path"),
        *("--expiry-date", "-z", "--null", "--name-only", "--show-origin", "--show-scope", "--includes"),
        *("--no-includes", "--fixed-value", "--all", "--regexp", "--no-type"),
    }
)
CONFIG_SCOPES = frozenset({"--global", "--system", "--local", "--worktree"})
CONFIG_VALUED = frozenset({"-f", *(f"--{name}" for name in CONFIG_VALUE_OPTIONS)})
# git's own options, read as git.c reads them: no abbreviation, and a value either attached after = or the next word.
# Those that take a value are git_client's GLOBAL_VALUE_OPTIONS, imported above as GIT_OPTIONS_WITH_VALUE.
GIT_OPTIONS_WITHOUT_VALUE = {
    "-p",
    "--paginate",
    "-P",
    "--no-pager",
    "--bare",
    "--no-replace-objects",
    "--no-lazy-fetch",
    "--no-optional-locks",
    "--no-advice",
    "--literal-pathspecs",
    "--glob-pathspecs",
    "--noglob-pathspecs",
    "--icase-pathspecs",
}
# Options after which git prints something and runs no subcommand of the command's.
GIT_OPTIONS_THAT_PRINT = {"--version", "-v", "--help", "-h", "--exec-path", "--html-path", "--man-path", "--info-path"}
# The variables that choose the repository, work tree, or index file whose HEAD, index, and files a git command writes;
# index_reached judges the index GIT_INDEX_FILE names. GIT_COMMON_DIR is not one: it moves the store of objects,
# configuration, and refs every worktree shares, never a checkout's HEAD, index, or tree; STORE_VARIABLES judges it.
LOCATION_VARIABLES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")
# The inherited variables that name the store a git call writes its objects into, by what git writes there; each is
# judged by store_reached, against the call's own store and the guarded hubs (Judge.environment_refusal).
STORE_VARIABLES = {
    "GIT_OBJECT_DIRECTORY": "objects",
    "GIT_COMMON_DIR": "objects, configuration, and shared refs",
}
# The inherited variables that change which objects git takes its store to hold, or which parents it takes a commit to
# have, set even to an empty value, by what each does: a call that writes the refs a guarded hub's store holds may move
# them to objects that store lacks, or walk past objects it then prunes (Judge.environment_refusal).
OBJECT_VIEW_VARIABLES = {
    "GIT_ALTERNATE_OBJECT_DIRECTORIES": "names further stores git reads objects from",
    "GIT_SHALLOW_FILE": "names the commits git takes as having no parents, which a fetch tells the server it has",
    "GIT_GRAFT_FILE": "names parents git takes commits to have in place of their own",
    "GIT_REPLACE_REF_BASE": "names the refs git reads replacement objects from",
}
# git appends a trace to the absolute path any GIT_TRACE variable names, and trace2 makes a file inside one that is a
# directory (trace.c, trace2/tr2_dst.c); a relative path, a descriptor, a socket, and a switch write no file.
TRACE_VARIABLE = re.compile(r"GIT_TRACE[A-Z0-9_]*")
# trace2 also reads its three targets from the system and the global configuration, include.path followed, but never
# from a repository's or the command line's, and the variable of the same name outranks a setting whenever it holds a
# value (trace2/tr2_sysenv.c, read_very_early_config); the value 0 turns a target off.
TRACE2_SETTINGS = {
    "trace2.normaltarget": "GIT_TRACE2",
    "trace2.perftarget": "GIT_TRACE2_PERF",
    "trace2.eventtarget": "GIT_TRACE2_EVENT",
}
TRACE2_SCOPES = frozenset({"system", "global"})
# The other settings that name a file git writes, which git reads from every scope as a path (git_config_pathname): the
# cookie jar http.cookieFile or http.<url>.cookieFile names, which an https call writes back while an http.saveCookies
# or http.<url>.saveCookies setting is on, and the folder fsmonitor.socketDir names, where git's own file-system monitor
# makes its socket.
COOKIE_FILE = re.compile(r"http\.(?:.+\.)?cookiefile", re.DOTALL)
SAVE_COOKIES = re.compile(r"http\.(?:.+\.)?savecookies", re.DOTALL)
SOCKET_DIRECTORY = "fsmonitor.socketdir"
# The values git reads a boolean setting as false by; any other, a setting with no value among them, is on.
FALSE_SETTINGS = frozenset({"false", "no", "off", "0", ""})
# The setting names configured_written_targets asks git for, as one extended regular expression.
CONFIGURED_WRITES = (
    "^("
    + "|".join(re.escape(setting) for setting in TRACE2_SETTINGS)
    + r"|http\.(.+\.)?(cookiefile|savecookies)|fsmonitor\.socketdir)$"
)
# libcurl, which git's https transport runs, appends the keys of each TLS session to the file this variable names,
# opening a relative path from where it starts; so do other programs a command may start.
KEY_LOG_VARIABLE = "SSLKEYLOGFILE"
# The settings that name a further configuration file git reads, by their name as git lists it (section and name in
# lower case, a condition as written).
# The variables that locate the system and global configuration files, each read as a path git opens.
CONFIGURATION_LOCATIONS = ("GIT_CONFIG_SYSTEM", "GIT_CONFIG_GLOBAL", "HOME", "XDG_CONFIG_HOME")
INCLUDE_SETTING = re.compile(r"include\.path|includeif\..+\.path", re.DOTALL)
# git for Windows sends its output to the file these name, read from where it starts (compat/mingw.c), but for the
# values that name none; each is judged on every platform, since one git may be either build.
REDIRECT_VARIABLES = {"GIT_REDIRECT_STDOUT": frozenset({"off"}), "GIT_REDIRECT_STDERR": frozenset({"off", "2>&1"})}
# The variables that carry command-line configuration, which git reads for core.worktree and alias.<name>.
CONFIGURATION_VARIABLES = ("GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT")
CONFIGURATION_PAIR = re.compile(r"GIT_CONFIG_(?:KEY|VALUE)_[0-9]+")
# The environment variable by which Bash hands a shell it starts a function exported with export -f.
EXPORTED_FUNCTION = re.compile(r"^BASH_FUNC_(.+)%%$")

# ---------------------------------------------------------------------------------------------------------------
# What the readers follow
#
# The guard reads a command for its git calls, where each acts, and the files its redirections write; any other part
# of it is a program the guard does not read, which it allows ("The guard's contract" in docs/parallel-sessions.md).


# The blanks before a # that make a line of the PowerShell reader a comment (powershell_reader): the ones its lines
# are indented with.
COMMENT_INDENT = " \t"
# The variables an assignment before git may give it, each with the values it may take, or none for any literal
# value: who a commit is by and when, an editor that edits nothing, and no prompt. Every other variable git reads
# may change where it acts, what configuration and aliases it reads, or what program it runs.
GIT_PREFIXES: dict[str, frozenset[str]] = {
    **dict.fromkeys(
        (
            *("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_AUTHOR_DATE", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"),
            *("GIT_COMMITTER_DATE", "GIT_TERMINAL_PROMPT"),
        ),
        frozenset(),
    ),
    **dict.fromkeys(("GIT_EDITOR", "GIT_SEQUENCE_EDITOR"), frozenset({"true", ":"})),
    "GIT_PAGER": frozenset({"cat", ""}),
}
# gh runs git itself for these subcommands, which check a branch out in the checkout gh runs in.
GH_CHECKOUTS = {("pr", "checkout"), ("pr", "co"), ("repo", "sync")}
# The flags of gh read before its subcommand, each of which takes the next word as its value when written alone.
GH_VALUED_FLAGS = frozenset({"-R", "--repo", "--hostname"})
# The variables naming the system's temporary folder, whose value from the environment a redirection's target may
# take, as `> "$TMP/out.txt"` does.
TEMPORARY_VARIABLES = frozenset({"TMP", "TEMP", "TMPDIR"})
# Files a redirection may write that are no file of a checkout.
DEVICE_FILES = frozenset({"/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty", "nul", "NUL"})

# The catalogues this module decides, each with the test that holds every entry of it, which ejryan89-skill-core's
# catalogue_tests.py reads.
CATALOGUE_TESTS = {
    "Bash's builtins, as `compgen -b` prints them": (
        "tests/tools/test_hub_guard.py::test_every_builtin_bash_prints_is_followed_not_followed_or_moves_nothing"
    ),
    "git's options that take a path": (
        "tests/tools/test_hub_guard_git_options.py::CatalogueTests.test_every_option_git_lists_with_a_path_is_decided"
    ),
    "the operands git's usage names with a path": (
        "tests/tools/test_hub_guard_git_options.py::CatalogueTests."
        "test_every_operand_git_s_usage_names_with_a_path_is_decided"
    ),
    "git's boolean options its documentation says write": (
        "tests/tools/test_hub_guard_git_options.py::CatalogueTests.test_every_boolean_option_git_says_writes_is_decided"
    ),
    "PowerShell's AST node types": (
        "tests/tools/test_hub_guard_pwsh.py::NodeCatalogueTests."
        "test_every_node_type_powershell_has_has_a_sample_and_each_understood_one_is_a_type_it_has"
    ),
    "PowerShell's aliases, its own functions, and its verbs": (
        "tests/tools/test_hub_guard_pwsh.py::CommandNameTests."
        "test_every_alias_function_and_verb_powershell_lists_is_one_the_guard_keeps_for_its_own_commands"
    ),
    "git's builtin commands, as `git --list-cmds=builtins` prints them": (
        "tests/tools/test_hub_guard_git_options.py::ReadOnlyCatalogueTests.test_every_builtin_no_row_names_is_refused_in_a_hub"
    ),
    "each operand writer's and unread mode's options that take a value, as `git <command> -h` lists them": (
        "tests/tools/test_hub_guard_git_options.py::CatalogueTests."
        "test_each_operand_writer_and_unread_mode_skips_the_value_of_every_option_git_lists_with_one"
    ),
}
# Every Bash builtin is followed, not followed, or one that moves nothing, a decision tests/tools/test_hub_guard.py
# holds to each builtin the validated Bash's `compgen -b` prints and to a pinned list of the newest Bash's.
# The builtins the guard follows: cd, pushd, and popd move the shell, and dirs -c clears the stack a later popd reads.
FOLLOWED_BUILTINS = frozenset({"cd", "pushd", "popd", "dirs"})
# The Bash builtins that may move the shell in a way the guard does not follow: each leaves where the shell is after
# it unknown, so a git call placed after it is judged as one whose place the text does not settle. `command -v` and
# `command -V` only print.
BUILTINS_NOT_FOLLOWED = {
    **dict.fromkeys((".", "source"), "runs a file's commands"),
    "eval": "runs text as commands",
    **dict.fromkeys(("builtin", "command"), "runs the command its next word names, cd among them"),
    "trap": "runs text as commands when a signal or a command fires it",
    "fc": "runs commands again from the history",
    **dict.fromkeys(("alias", "unalias", "enable", "hash"), "changes what a later name runs"),
    **dict.fromkeys(("mapfile", "readarray"), "runs its -C callback in the shell itself, in Bash 4 and later"),
    "compgen": "runs its -F function in the shell itself",
    "jobs": "runs its -x command in the shell itself",
}
# The builtins of BUILTINS_NOT_FOLLOWED that run text in the shell itself only given one of these option letters, so
# without one they move nothing, as `mapfile -t lines` does not.
CALLBACK_OPTIONS = {"mapfile": "C", "readarray": "C", "compgen": "F", "jobs": "x"}


# The variable that holds the shell's directory stack, an assignment to which changes where a later popd goes.
DIRSTACK = "DIRSTACK"


def command_start(words: Sequence[bash_syntax.Word]) -> int:
    """The index of a simple command's name: the first word past the assignments before it, or len(words) where it
    has none."""
    index = 0
    while index < len(words) and words[index].assignment is not None:
        index += 1
    return index


def assigns_dirstack(words: Sequence[bash_syntax.Word]) -> bool:
    """Whether a command's assignments give DIRSTACK, or one of its elements, a value."""
    return any(word.assignment is not None and word.assignment.name == DIRSTACK for word in words)


def bare_name(name: str) -> bool:
    """Whether a command's name holds no directory, so Bash looks it up among its functions and builtins."""
    return "/" not in name and "\\" not in name


def may_move(name: str | None, arguments: list[Word]) -> bool:
    """Whether a command whose name is `name`, given `arguments`, may move the shell or its stack: a name the text does
    not settle, a builtin FOLLOWED_BUILTINS names, and one BUILTINS_NOT_FOLLOWED names, but one of CALLBACK_OPTIONS
    only given its letter in an option word, bundled or not, a word the text does not settle, which may be one, or a
    word naming DIRSTACK, which mapfile and readarray fill. Every word is read, since `--` may be an option's value, as
    in `mapfile -d -- -C cb`, so this errs toward moving."""
    if name is None:
        return True
    if name not in FOLLOWED_BUILTINS and name not in BUILTINS_NOT_FOLLOWED:
        return False
    letters = CALLBACK_OPTIONS.get(name)
    if letters is None:
        return True
    return any(
        word is None
        or word == DIRSTACK
        or word.startswith(f"{DIRSTACK}[")
        or (word.startswith("-") and bool(set(letters) & set(word[1:])))
        for word in arguments
    )


# The Bash builtins that run no command in the shell itself, so none moves the shell, each with why; a probe in
# tests/tools/test_hub_guard.py holds each to Bash, run with words that would move it if it ran them as a command. One
# that sets a variable may set an element of DIRSTACK, which moves a later popd: a stated limit in "What it does not
# see" in docs/parallel-sessions.md, read only for a plain assignment (read_simple).
MOVES_NOTHING = {
    **dict.fromkeys(
        (":", "true", "false", "[", "test", "echo", "printf", "pwd", "type", "help"), "only prints or tests"
    ),
    **dict.fromkeys(("caller", "times", "history", "ulimit", "umask"), "prints or sets process state"),
    **dict.fromkeys(
        ("break", "continue", "return", "exit", "logout", "shift"), "ends a loop, a function, or the shell"
    ),
    **dict.fromkeys(("bg", "fg", "wait", "disown", "kill", "suspend"), "acts on jobs, each in a process of its own"),
    **dict.fromkeys(
        ("declare", "typeset", "local", "export", "readonly", "unset", "let", "read", "getopts"),
        "sets variables, running no command but a command substitution in its words, in a subshell",
    ),
    **dict.fromkeys(("set", "shopt"), "sets options; one that changes a later cd is the set and shopt catalogue's"),
    **dict.fromkeys(
        ("bind", "complete", "compopt"), "runs a command only at an interactive prompt's key or completion"
    ),
    "exec": "runs the program it names in the shell's place, read as a wrapper's command, or only redirects",
}
# The names beyond GIT_* that git reads to choose a file it reads or writes, or a program it runs, each with why; an
# assignment to one before git is a part of the git call the guard does not settle (git_reads). A name git reads only
# for its messages, as LANG or LC_ALL, chooses neither.
GIT_READ_NAMES: dict[str, str] = {
    "HOME": "chooses where git reads its global configuration, attributes, and ignore files",
    "XDG_CONFIG_HOME": "chooses where git reads its global configuration, attributes, and ignore files",
    "XDG_CACHE_HOME": "chooses where git's credential cache makes its socket",
    **dict.fromkeys(
        sorted(platform_support.GIT_WINDOWS_HOME_VARIABLES),
        "chooses git for Windows' home, where it reads its global configuration, when HOME is unset",
    ),
    "TMPDIR": "chooses where git writes the temporary files an external diff or a textconv reads",
    **dict.fromkeys(("TEMP", "TMP"), "chooses git for Windows' TMPDIR when that is unset"),
    "PAGER": "names the pager git runs when no setting or GIT_PAGER names one",
    **dict.fromkeys(("EDITOR", "VISUAL"), "names the editor git runs when no setting or GIT_EDITOR names one"),
    "SSH_ASKPASS": "names the program git runs to ask for a credential when GIT_ASKPASS is unset",
    KEY_LOG_VARIABLE: "names the file libcurl, which git's https transport runs, writes each TLS session's keys to",
}

# The PowerShell AST node types (System.Management.Automation.Language, by reflection) the guard understands: a
# list of pipelines of commands, joined by && and ||, whose elements are constants, strings without expansions, and
# parameters, with redirections. A command holding any other type has only its git calls read, each placed where the
# text does not settle once any command in it may move the location (read_powershell).
POWERSHELL_UNDERSTOOD = {
    "ScriptBlockAst": "the command's text, whose statements are read",
    "NamedBlockAst": "the block the statements stand in",
    "PipelineAst": "a pipeline of commands",
    "PipelineChainAst": "pipelines joined by && or ||",
    "CommandAst": "a command and its elements",
    "CommandParameterAst": "a parameter, written as a word",
    "CommandExpressionAst": "an expression standing as a command, read by what it holds",
    "StringConstantExpressionAst": "a literal word or string",
    "ConstantExpressionAst": "a number",
    "ExpandableStringExpressionAst": "a double-quoted string, whose expansions leave its word unsettled",
    "AssignmentStatementAst": "an assignment, understood to a plain variable PowerShell neither sets nor reads itself",
    "MemberExpressionAst": "a property's value, understood for an instance's member a constant names, never a "
    "static one",
    **dict.fromkeys(
        ("ConvertExpressionAst", "TypeExpressionAst", "TypeConstraintAst"),
        "a cast or a type, understood for a type POWERSHELL_CASTS names",
    ),
    "ScriptBlockExpressionAst": "a script block, understood as an argument of a command "
    "POWERSHELL_BLOCK_COMMANDS names, "
    "whose commands are read",
    **dict.fromkeys(
        ("IfStatementAst", "ForEachStatementAst", "StatementBlockAst", "BreakStatementAst", "ContinueStatementAst"),
        "control flow, whose conditions and bodies are read, and a foreach's variable as an assignment",
    ),
    "VariableExpressionAst": "a variable's value, which leaves its word one the text does not settle",
    **dict.fromkeys(
        (
            *("ParenExpressionAst", "SubExpressionAst", "ArrayExpressionAst", "ArrayLiteralAst"),
            *("BinaryExpressionAst", "HashtableAst", "IndexExpressionAst", "TernaryExpressionAst"),
        ),
        "computes a value from what it holds, each command in it read, which leaves its word unsettled",
    ),
    "FileRedirectionAst": "a redirection to a file",
    "MergingRedirectionAst": "a redirection of one stream into another, as 2>&1",
}
# The PowerShell commands the guard understands, by every name and alias PowerShell gives them, lower-cased, each with
# the cmdlet it stands for. A program by any other name is read as in Bash, but for a name PowerShell keeps for its
# own commands (powershell_command), which is not read.
POWERSHELL_LOCATION = {**dict.fromkeys(("set-location", "cd", "chdir", "sl"), "set-location")}
POWERSHELL_PUSH = {**dict.fromkeys(("push-location", "pushd"), "push-location")}
POWERSHELL_POP = {**dict.fromkeys(("pop-location", "popd"), "pop-location")}
# The cmdlets the reader follows as moving the location.
POWERSHELL_MOVES = frozenset({"set-location", "push-location", "pop-location"})
# The extension of a PowerShell script file, which runs in the session itself, so a Set-Location in it moves the
# session, however it is invoked.
POWERSHELL_SCRIPT = ".ps1"
# PowerShell's stop-parsing token, after which it hands a native program the rest of the line verbatim, split and with
# each %NAME% expanded, and never the token itself. The reader reports it as a word, and the text after it as another.
STOP_PARSING = "--%"
# What a start-up's -Command script is read with in place of the text after --% that pwsh joins to it: a variable,
# which PowerShell's reader takes as a word the text does not settle wherever it stands as an argument.
UNSETTLED_TAIL = "$UnsettledTail"
# A PowerShell path on a provider other than the file system: a drive whose name is more than one letter, such as
# env:, alias:, or HKLM:, or a provider-qualified path such as Environment::. A location there is no checkout.
PROVIDER_PATH = re.compile(r"^(?:(?:[\w.]+\\)?[A-Za-z]\w*::|[A-Za-z][\w-]+:)")
POWERSHELL_COMMANDS = {
    **POWERSHELL_LOCATION,
    **POWERSHELL_PUSH,
    **POWERSHELL_POP,
    **dict.fromkeys(("get-childitem", "ls", "dir", "gci"), "get-childitem"),
    **dict.fromkeys(("get-content", "cat", "gc", "type"), "get-content"),
    **dict.fromkeys(("select-string", "sls"), "select-string"),
    **dict.fromkeys(("select-object", "select"), "select-object"),
    **dict.fromkeys(("sort-object", "sort"), "sort-object"),
    **dict.fromkeys(("measure-object", "measure"), "measure-object"),
    **dict.fromkeys(("write-output", "echo", "write"), "write-output"),
    **dict.fromkeys(("get-location", "pwd", "gl"), "get-location"),
    **dict.fromkeys(("get-item", "gi"), "get-item"),
    **dict.fromkeys(("get-command", "gcm"), "get-command"),
    **dict.fromkeys(("get-process", "gps", "ps"), "get-process"),
    **dict.fromkeys(("format-table", "ft"), "format-table"),
    **dict.fromkeys(("foreach-object", "%", "foreach"), "foreach-object"),
    **dict.fromkeys(("where-object", "?", "where"), "where-object"),
    **dict.fromkeys(("group-object", "group"), "group-object"),
    **dict.fromkeys(("format-list", "fl"), "format-list"),
    **dict.fromkeys(("start-sleep", "sleep"), "start-sleep"),
    **dict.fromkeys(("remove-item", "rm", "del", "erase", "rd", "ri", "rmdir"), "remove-item"),
    **dict.fromkeys(("copy-item", "cp", "copy", "cpi"), "copy-item"),
    **dict.fromkeys(("move-item", "mv", "move", "mi"), "move-item"),
    **dict.fromkeys(("new-item", "ni"), "new-item"),
    **dict.fromkeys(("resolve-path", "rvpa"), "resolve-path"),
    **{
        name: name
        for name in (
            *("write-host", "out-string", "out-null", "test-path", "join-path", "split-path", "get-date"),
            *("get-filehash", "convertfrom-json", "convertto-json", "set-content", "add-content", "out-file"),
            "mkdir",
        )
    },
}
# The module that defines each cmdlet POWERSHELL_COMMANDS holds, lower-cased, as Get-Command gives its Source in a pwsh
# started with no profile: PowerShell runs Module\Cmdlet, whatever the case of either part, as the cmdlet that module
# defines, and no command at all where the module does not define it. An alias, and mkdir, which is a function of no
# module on Windows and a program elsewhere, have no qualified form.
POWERSHELL_MODULES = {
    **dict.fromkeys(
        (
            *("set-location", "push-location", "pop-location", "get-childitem", "get-content", "get-location"),
            *("get-item", "get-process", "remove-item", "copy-item", "move-item", "new-item", "resolve-path"),
            *("test-path", "join-path", "split-path", "set-content", "add-content"),
        ),
        "microsoft.powershell.management",
    ),
    **dict.fromkeys(
        (
            *("select-string", "select-object", "sort-object", "measure-object", "write-output", "format-table"),
            *("group-object", "format-list", "start-sleep", "write-host", "out-string", "get-date", "get-filehash"),
            *("convertfrom-json", "convertto-json", "out-file"),
        ),
        "microsoft.powershell.utility",
    ),
    **dict.fromkeys(("get-command", "foreach-object", "where-object", "out-null"), "microsoft.powershell.core"),
}
# The variables PowerShell sets or reads itself, by Get-Variable in a pwsh started with no profile and by its
# documentation of the automatic and preference variables, lower-cased: an assignment to one, as to
# $PSDefaultParameterValues or $PSNativeCommandArgumentPassing, changes how a later command runs.
POWERSHELL_VARIABLES = frozenset(
    name.lower()
    for name in (
        *("$", "?", "^", "_", "args", "ConfirmPreference", "DebugPreference", "EnabledExperimentalFeatures", "Error"),
        *("ErrorActionPreference", "ErrorView", "Event", "EventArgs", "EventSubscriber", "ExecutionContext", "false"),
        *("foreach", "FormatEnumerationLimit", "HOME", "Host", "InformationPreference", "input", "IsCoreCLR"),
        *("IsLinux", "IsMacOS", "IsWindows", "LASTEXITCODE", "LogCommandHealthEvent", "LogCommandLifecycleEvent"),
        *("LogEngineHealthEvent", "LogEngineLifecycleEvent", "LogProviderHealthEvent", "LogProviderLifecycleEvent"),
        *("Matches", "MaximumHistoryCount", "MyInvocation", "NestedPromptLevel", "null", "OFS", "OutputEncoding"),
        *("PID", "PROFILE", "ProgressPreference", "PSBoundParameters", "PSCmdlet", "PSCommandPath", "PSCulture"),
        *("PSDebugContext", "PSDefaultParameterValues", "PSEdition", "PSEmailServer", "PSHOME", "PSItem"),
        *("PSModuleAutoLoadingPreference", "PSNativeCommandArgumentPassing"),
        *("PSNativeCommandUseErrorActionPreference", "PSScriptRoot", "PSSenderInfo", "PSSessionApplicationName"),
        *("PSSessionConfigurationName", "PSSessionOption", "PSStyle", "PSUICulture", "PSVersionTable", "PWD"),
        *("sender", "ShellId", "StackTrace", "switch", "this", "Transcript", "true", "VerbosePreference"),
        *("WarningPreference", "WhatIfPreference"),
    )
)
# The types a cast or a type expression may name, lower-cased as PowerShell's accelerators and their full names:
# converting to one runs no code the text does not show.
POWERSHELL_CASTS = frozenset(
    {
        *("string", "int", "int32", "bool", "boolean", "array", "object[]", "hashtable", "pscustomobject"),
        *("psobject", "datetime", "version", "collections.hashtable", "management.automation.pscustomobject"),
    }
)
# The commands whose script-block arguments the guard reads: each runs its block in the session, on its input.
POWERSHELL_BLOCK_COMMANDS = frozenset(
    {"foreach-object", "where-object", "sort-object", "select-object", "group-object"}
)
# The names PowerShell gives a command before it looks for a program, each held to the shell: every alias Get-Alias
# lists in a pwsh started with no profile, each function PowerShell itself defines with no verb in its name (as
# Get-Command lists those of no module), and every verb Get-Verb lists, which begins the name of each cmdlet and
# function. A command by such a name that POWERSHELL_COMMANDS does not hold is not read; any other name is a program.
POWERSHELL_ALIASES = frozenset(
    name.lower()
    for name in (
        *("%", "?", "ac", "cat", "cd", "chdir", "clc", "clear", "clhy", "cli", "clp", "cls", "clv", "cnsn", "compare"),
        *("copy", "cp", "cpi", "cpp", "cvpa", "dbp", "del", "diff", "dir", "dnsn", "ebp", "echo", "epal", "epcsv"),
        *("erase", "etsn", "exsn", "fc", "fhx", "fl", "foreach", "ft", "fw", "gal", "gbp", "gc", "gci", "gcm", "gcs"),
        *("gdr", "gerr", "ghy", "gi", "gin", "gjb", "gl", "gm", "gmo", "gp", "gps", "gpv", "group", "gsn", "gsv"),
        *("gtz", "gu", "gv", "h", "history", "icm", "iex", "ihy", "ii", "ipal", "ipcsv", "ipmo", "irm", "iwr", "kill"),
        *("lp", "ls", "man", "md", "measure", "mi", "mount", "move", "mp", "mv", "nal", "ndr", "ni", "nmo", "nsn"),
        *("nv", "ogv", "oh", "popd", "ps", "pushd", "pwd", "r", "rbp", "rcjb", "rcsn", "rd", "rdr", "ren", "ri"),
        *("rjb", "rm", "rmdir", "rmo", "rni", "rnp", "rp", "rsn", "rv", "rvpa", "sajb", "sal", "saps", "sasv", "sbp"),
        *("scb", "select", "set", "shcm", "si", "sl", "sleep", "sls", "sort", "sp", "spjb", "spps", "spsv", "start"),
        *("stz", "sv", "tee", "type", "where", "wjb", "write"),
    )
)
POWERSHELL_FUNCTIONS = frozenset(
    name.lower()
    for name in (
        *("cd..", "cd\\", "cd~", "help", "mkdir", "more", "oss", "Pause", "prompt", "TabExpansion2", "Configuration"),
        *("ImportSystemModules", "PSConsoleHostReadLine"),
        # pwsh off Windows: replaces the session with the program its words name, a runner the guard does not read.
        "exec",
        *(f"{letter}:" for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"),
    )
)

GIT_NAMES = {"git"}
# The prefix of git's dashed programs: git installs each of its commands under `git --exec-path` as `git-<name>`, which
# runs as `git <name>` does, taking none of git's own options, and runs a `git-<name>` on PATH that is not its own the
# same way.
GIT_DASHED = "git-"
# How deep a substitution and a shell alias are followed; deeper is a command the guard does not read.
NESTING_LIMIT = 4
POWERSHELL_READER = Path(__file__).with_name("hub_guard-powershell.ps1")
# How long the guard reads and judges one command, pwsh included, before it is a command the guard cannot read in
# time. The hook's own 30-second timeout in .claude/settings.json blocks a command it cuts short (onFailure), so this
# leaves room for starting Python and writing the decision; the hub lookups before and after reading, and each git
# call they start, are held to it too (lookups_within).
READING_SECONDS = 15
# How much of the reader's output is kept: far more than any command a tool call carries, and a reading cut short is
# not JSON, so it is a command the guard cannot read rather than one read in part.
POWERSHELL_OUTPUT_LIMIT = 1 << 22
# The step a refusal ends with when the session's own directory is in a guarded hub (closing_step); elsewhere each
# reason ends with a step of its own, and one that acts on a guarded hub with HUB_ELSEWHERE_IT, true wherever it is.
DENY_REASON = (
    "This checkout is the hub: it stays on main and is never edited, so parallel sessions cannot carry each "
    "other's changes (docs/parallel-sessions.md). Create a worktree with "
    "`python tools/worktrees.py new <kind> <name>`, enter it, and work there."
)
HUB_ELSEWHERE_IT = (
    "A guarded hub stays on main and is never edited, so parallel sessions cannot carry each other's changes "
    "(docs/parallel-sessions.md): make the change in a worktree, not the hub."
)
TERMINAL_IT = "Run it from a terminal."
PLACE_IT = "Write the directory into the command itself, as `git -C <dir>` or `cd <dir> &&`, and run it again."
INHERITED_IT = (
    "The session inherited the variable, which no command can unset here: restart the session from an environment "
    "without {name}, or run git from a terminal."
)
INDEX_IT = INHERITED_IT.format(name="GIT_INDEX_FILE")
CONFIGURED_TRACE_IT = (
    "No command can change the git configuration here: remove {name} from it from a terminal, or restart the session "
    "from an environment that sets {variable} to 0, which outranks it."
)
CONFIGURED_WRITE_IT = (
    "No command can change the git configuration here: remove {name} from it from a terminal, then run the command "
    "again."
)
UNREAD_CONFIGURATION_IT = "Repair the git configuration from a terminal, then run the command again."
UNREAD_CHECKOUT_IT = "Repair that checkout or git directory from a terminal, then run the command again."
# The refusal the guard gives when its own reason holds what JSON cannot carry, such as a lone surrogate.
UNWRITABLE = "The guard refused this command for a reason that holds what JSON cannot carry."
UNWRITABLE_REASON = f"{UNWRITABLE} {DENY_REASON}"
UNWRITABLE_ELSEWHERE = f"{UNWRITABLE} {TERMINAL_IT}"
REWRITE_IT = (
    "Write the git call with literal words and run it again; the guard's contract in docs/parallel-sessions.md lists "
    "what it reads."
)
# The steps a refusal of a command the guard could not read ends with (Reading.could_not_read), by what it could not
# read: Bash the grammar refuses, nesting past NESTING_LIMIT, a pwsh it could not find or start, and a pwsh that did not
# finish reading or whose reading it could not take.
BASH_SYNTAX_IT = (
    "If the shell would refuse it too, fix its syntax; otherwise write it in plain Bash with literal words, as "
    "zsh-only syntax such as `{ ... }` without `;` or a glob qualifier is not read, and run it again."
)
NESTED_IT = f"Write it with substitutions and shells nested no more than {NESTING_LIMIT} deep, and run it again."
NESTED_REASON = f"substitutions and shells nest more than {NESTING_LIMIT} deep, and the rest is not read"
PWSH_MISSING_IT = "Install PowerShell 7 (pwsh) so the guard can read PowerShell commands, or run it from a terminal."
PWSH_UNFINISHED_IT = "Run it again, as shorter commands if it is long."
PATTERN_IT = "Name the file it writes without a pattern, and run it again."
STOP_PARSING_IT = "Write the words after --% as arguments PowerShell reads, and run it again."
ENCODED_IT = "Write the script in plain text with -Command, and run it again."
# The blanks and line breaks .NET's Base64 reader passes over inside an -EncodedCommand's word.
BASE64_BLANKS = str.maketrans("", "", " \t\r\n")
# What may_write looks for in a command the guard could not read. The characters that may stand between the letters of
# a program's name a shell runs as one word: quotes, PowerShell's typographic ones (U+2018 to U+201B, read as ', and
# U+201C to U+201E, read as ") among them, a backslash, a `$` before an empty quoted string or expansion, a backquote's
# substitution or PowerShell escape, and a line continuation, Git Bash's `\<CR><LF>` included. Each may also end a word
# or begin one, as a backslash does in a Windows path, a quote around a name, or a newline, so at a word's edge it
# counts as a boundary.
SCAN_JOINERS = frozenset("'\"\\`$\r\n\u2018\u2019\u201a\u201b\u201c\u201d\u201e")
# The characters a name holds, so that git or gh beside one is part of a longer word, as in github or digit.
SCAN_WORD_CHARACTERS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")
# What ends a redirection's target: a blank, an operator, a newline, or the end of the text.
SCAN_TERMINATORS = frozenset(" \t;|&)\n")
SCAN_BLANKS = frozenset(" \t")
SCAN_DIGITS = frozenset("0123456789")
# The one file a redirection may name that writes nothing.
SCAN_NULL_DEVICE = "/dev/null"
GIT_TRIGGER = "the word git"
UNDECODED_TRIGGER = "an -EncodedCommand script the guard could not decode"
GH_TRIGGER = "the word gh"
REDIRECTION_TRIGGER = "a redirection `>`"
ANSI_C_TRIGGER = "an ANSI-C string `$'`"
CODE_POINT_TRIGGER = "a PowerShell escape `` `u{ ``"
# The program words may_write looks for, each with its trigger.
SCAN_WORDS = {"git": GIT_TRIGGER, "gh": GH_TRIGGER}


# The strings that spell gh's --limit, by the scope that holds them, and why each is no gh listing.
GH_LIMIT_ALLOWED = {
    "GIT_OPERAND_WRITERS": "holds git merge-file's -L, the label option, which takes a value; no gh call reads it",
}


# Commands whose program the commands reader cannot read, by the scope that starts them, and why.
COMMANDS_ALLOWED = {
    "powershell_events": "starts the pwsh platform_support.find_pwsh located on the session's PATH",
}


GIT_STATUS_ALLOWED = {
    "guard_enabled": (
        "reports git's reason to the user: exit 1 is git's answer that the opt-in is unset, and any other failure "
        "skips the guard with a note naming git's stderr, as the guard's contract says"
    ),
    "git_builtins": "fails closed: an empty list makes every subcommand a possible alias, which is read and judged",
    "shadowed_fast_forward": "fails closed: any failure to list the refs refuses the fast-forward",
    "Judge.alias_refusal": (
        "fails closed: any failure but exit 1 refuses the call; exit 1 is git's answer that no such alias is set, or "
        "that the name is one no alias can have, which git cannot run either"
    ),
}


def same_place(left: Path | None, right: Path | None) -> bool:
    return left is right or (left is not None and right is not None and same_path(left, right))


def guard_enabled(hub: Path) -> bool:
    """Reads the opt-in from the repository's own configuration file only: --local passes over command-line
    configuration, which GIT_CONFIG_PARAMETERS and GIT_CONFIG_COUNT carry and which would otherwise outrank it. git
    exits 1 for a setting that is not there; any other failure, such as a value that is no boolean, is a hub it cannot
    look up, allowed with a note rather than read as unguarded unseen."""
    result = git(hub, "config", "--local", "--type=bool", "--get", GUARD_SETTING)
    if result.returncode not in (0, 1):
        said = reason_line(result.stderr) or f"git config exited with {result.returncode}"
        print(f"hub guard skipped: the opt-in of {hub} could not be read: {said}", file=sys.stderr)
    return result.returncode == 0 and output_line(result.stdout) == "true"


@functools.cache
def guarded_hub_at(path: Path) -> Path | None:
    """The guarded hub git acts on from path: the one whose checkout holds it, or, inside a git directory, where git
    has no work tree and acts on that directory's repository, the one whose own git directory it is; None when it is
    a worktree, another repository, or none."""
    checkout = checkout_of(path)
    if checkout is None:
        repository = git_directory_holding(path)
        return None if repository is None else guarded_hub_of_repository(repository)
    if not checkout.is_hub or not guard_enabled(checkout.hub):
        return None
    return checkout.hub


def git_directory_holding(path: Path) -> Path | None:
    """The git directory git finds from path when path lies inside one; None in a work tree, outside every
    repository, and where nothing of path exists.

    Raises GitError when git answers otherwise with an error, or with lines other than the two asked for, so a start
    git cannot read is never read as one outside every repository."""
    directory = worktrees.existing_directory(path)
    if directory is None:
        return None
    arguments = ["rev-parse", "--path-format=absolute", "--is-inside-git-dir", "--git-dir"]
    try:
        output = CLIENT.output(arguments, directory=directory, timeout=lookup_timeout())
    except GitError as exc:
        if exc.kind == "not_repository":
            return None
        raise
    lines = output_lines(output)
    if len(lines) != 2:
        raise GitError(f"git rev-parse answered {len(lines)} lines for the git directory holding {path}, not two")
    return Path(lines[1]) if lines[0] == "true" else None


@functools.cache
def guarded_hub_of_repository(path: Path) -> Path | None:
    """The guarded hub whose own git directory path names, as --git-dir or GIT_DIR does; None for a worktree's, another
    repository's, or a path git answers names no repository, where git runs nothing.

    Raises GitError when git cannot tell, or the path or the folder above it cannot be looked at, so each caller
    refuses rather than read the path as no guarded hub's.
    """
    directory = path if worktrees.is_folder(path) else path.parent
    if not worktrees.is_folder(directory):
        return None
    arguments = ["--git-dir", str(path), "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir"]
    try:
        output = CLIENT.output(arguments, directory=directory, timeout=lookup_timeout())
    except GitError as exc:
        if exc.kind == "not_repository":
            return None
        raise
    lines = output_lines(output)
    if len(lines) != 2:
        raise GitError(f"git rev-parse answered {len(lines)} lines for the git directory {path}, not two")
    if not same_path(Path(lines[0]), Path(lines[1])):
        return None
    common = Path(lines[1])
    if platform_support.name_key(common.name, common.parent) != ".git":
        return None
    hub = guarded_hub_at(common.parent)
    return hub if hub is not None and same_path(hub, common.parent) else None


def resolve(value: str, cwd: Path) -> Path:
    path = Path(platform_support.from_shell_path(value))
    return path if path.is_absolute() else cwd / path


@functools.cache
def git_builtins() -> frozenset[str]:
    """The subcommands git runs itself, which no alias can stand for; empty when git cannot list them."""
    result = git(Path(__file__).resolve().parent, "--list-cmds=builtins")
    return frozenset(output_lines(result.stdout)) if result.returncode == 0 else frozenset()


def hub_protected(path: Path) -> bool | None:
    """Whether path lies in the tracked surface of a guarded hub or anywhere in its git directory (protecting_hub), as
    written or with every link on the way to it followed, since a write through a link reaches what the link names.
    Every answer but False protects the path.

    A checkout or git directory git answers with an error for may be a guarded hub's, so it is protected, as None
    rather than True; where git did not run or finish, the GitError goes to the hook, which allows the edit with a
    note."""
    try:
        if protecting_hub(path) is not None:
            return True
        real = Path(os.path.realpath(path))
        return real != Path(os.path.normpath(path)) and protecting_hub(real) is not None
    except GitError as exc:
        if not exc.answered:
            raise
        return None


# What a file hub_protected protects is: one of a guarded hub, True, or one that may be, None.
HUB_FILE = {
    True: "a file of a guarded hub",
    None: "a file in a checkout or git directory git answered with an error for, which may be a guarded hub's",
}


def acts_on_hub(call: GitCall) -> bool:
    """Whether a call's settled place is a guarded hub's (reached_hub), so a refusal of it gives the hub's step; a
    place git cannot read gives the call's own step, which holds wherever it is."""
    try:
        hub, _ = reached_hub(call.place)
    except GitError:
        return False
    return hub is not None


def hub_write_refusal(opening: str, path: Path, protected: bool | None, what: str = "a file") -> str:
    """The refusal of a write of path that lies in a guarded hub, protected True, or in a checkout or git directory git
    answered with an error for, None, which may be a hub's; the first's step is the caller's (Judge.on_hub)."""
    if protected:
        return f"{opening} {path}, {what} of a guarded hub."
    return (
        f"{opening} {path}, in a checkout or git directory git answered with an error for, which may be a guarded "
        f"hub's, so it is refused. {UNREAD_CHECKOUT_IT}"
    )


def protecting_hub(path: Path) -> Path | None:
    """The guarded hub whose git directory holds path, anywhere in it, or whose checkout holds it among the files it
    does not ignore; ignored files such as local settings are no hub's. None where no guarded hub holds it.

    Raises GitError where git cannot tell, as guarded_hub_of_repository and guarded_hub_at do, and where check-ignore
    answers neither, which hub_protected reads as a protected path when git answered."""
    normalized = Path(os.path.normpath(path))
    for directory in (normalized, *normalized.parents):
        if platform_support.name_key(directory.name, directory.parent) == ".git" and worktrees.is_folder(directory):
            return guarded_hub_of_repository(directory)
    hub = guarded_hub_at(normalized)
    if hub is None:
        return None
    # check-ignore exits 0 for an ignored path and 1, saying nothing, for one that is not; any other answer raises.
    arguments = ["check-ignore", "-q", "--no-index", str(normalized)]
    ignored = CLIENT.quiet_output(arguments, directory=hub, timeout=lookup_timeout()) is not None
    return None if ignored else hub


def hubs_in_view(cwd: Path, environment: Mapping[str, str]) -> set[Path]:
    """The guarded hubs a session can reach: the hub of its own directory's checkout, a worktree's included, and of
    its project's, or the guarded hub whose git directory holds one. A directory whose checkout git cannot read is
    noted and passed over, so the others still count."""
    directories = [cwd]
    project = environment.get("CLAUDE_PROJECT_DIR")
    if project:
        directories.append(Path(platform_support.from_shell_path(project)))
    found: set[Path] = set()
    for directory in directories:
        try:
            checkout = checkout_of(directory)
            hub = guarded_hub_at(directory) if checkout is None else checkout.hub
        except GitError as exc:
            print(f"hub guard could not look up the hub of {directory}: {exc}", file=sys.stderr)
            continue
        if hub is not None and guard_enabled(hub):
            found.add(hub)
    return found


# ---------------------------------------------------------------------------------------------------------------
# What the readers produce


@dataclass(frozen=True)
class Place:
    """Where one git call acts, as far as the text settles it.

    start is where git starts, after each -C; tree is the work tree whose files it writes; repository is the git
    directory whose HEAD and index it writes when one is named, and otherwise git finds it from start. None is a
    place the text does not settle. aliases holds the alias.<name> settings given on the command line, or is None when
    command-line configuration the text does not settle may hold any. index is the index file GIT_INDEX_FILE names, as
    written, when index_named, None where the text does not settle it; index_reached reads it.
    """

    start: Path | None
    tree: Path | None
    repository: Path | None = None
    repository_named: bool = False
    aliases: Mapping[str, str | None] | None = field(default_factory=dict)
    index_named: bool = False
    index: Word = None


@dataclass(frozen=True)
class GitCall:
    place: Place
    subcommand: str | None  # None when the text does not settle it
    arguments: list[str | None]  # None for a word the text does not settle
    # git's own options as read before the subcommand, from which an alias's expansion goes on reading.
    options: GitOptions | None = None
    # gh for a gh command that runs git itself to check a branch out.
    program: str = "git"

    @property
    def directory(self) -> Path | None:
        return self.place.tree


@dataclass(frozen=True)
class Write:
    """A file a redirection writes at a path its text names, and what a refusal says writes it, as `The command
    redirects its output into`; for a pattern, path is the folder its matches lie in or below, as pattern says."""

    path: Path
    opening: str
    pattern: Matches | None = None


@dataclass
class Reading:
    """What the guard read from one command: the git calls it makes, in order, the files its redirections write, the
    parts of a git call's own words the guard does not settle, which are refused while a guarded hub is in view, the
    first part it could not read, which refuses the command where its text may run git or write a file, and notes on
    what it passed over. Any other part it does not read is allowed."""

    environment: Mapping[str, str]
    text: str = ""
    calls: list[GitCall] = field(default_factory=list)
    writes: list[Write] = field(default_factory=list)
    unread: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    context_hubs: set[Path] = field(default_factory=set)
    # The session's own directory and project, where git may read the configuration otherwise than the guard does.
    places: list[Path] = field(default_factory=list)
    # When the guard's reading time ends, by reading_clock.
    deadline: float = math.inf
    # The step a refusal of the command ends with, by where the session's own directory is (closing_step): looked up
    # with the hubs in view, before the command is read, so a refusal at the reading's deadline needs no lookup.
    closing: str = DENY_REASON
    # Why the guard could not read part of the command, and the step a refusal ends with, the first such part's: the
    # command is refused where its text may run git or write a file (failed_read_refusal). None where it read it all.
    failed: tuple[str, str] | None = None
    # The scripts an -EncodedCommand in the command runs, as pwsh decodes them, scanned with its text where the guard
    # could not read part of it; None for one the guard could not decode.
    decoded: list[str | None] = field(default_factory=list)

    def cannot_read(self, what: str) -> None:
        """A part of a git call's own words the guard does not settle: refused while a guarded hub is in view."""
        if what not in self.unread:
            self.unread.append(what)

    def could_not_read(self, reason: str, step: str) -> None:
        """A part of the command the guard could not read, which Bash may run all the same: noted, and the command
        refused where its whole text may run git or write a file, whether or not a guarded hub is in view."""
        self.notes.append(reason)
        if self.failed is None:
            self.failed = (reason, step)

    def time_left(self) -> float:
        """The seconds left of the reading time; past it, raises ReadingTimeout, which the hook refuses as a failure
        of the guard's own when the command names git while a guarded hub is in view."""
        return time_left(self.deadline)


class ReadingTimeout(Exception):
    """The guard's reading time ended before the command was read and judged."""


def reading_clock() -> float:
    return time.monotonic()


def time_left(deadline: float) -> float:
    """The seconds until deadline, by reading_clock; past it, raises ReadingTimeout."""
    left = deadline - reading_clock()
    if left <= 0:
        raise ReadingTimeout(f"the guard did not finish reading it within {READING_SECONDS} seconds")
    return left


@dataclass
class LookupBound:
    """When the hub lookups must end, by reading_clock: the reading deadline of the command being read and judged,
    while it is, and no bound otherwise, as for a file event, whose git calls each keep GUARD_GIT_TIMEOUT_SECONDS."""

    deadline: float = math.inf


LOOKUPS = LookupBound()


def process_seconds(seconds: float) -> float:
    """The wall-clock limit handed to a process the guard starts, git or pwsh: seconds, the part of the reading time
    or of GUARD_GIT_TIMEOUT_SECONDS it may take. Every such limit passes through here, as every look at the time
    passes through reading_clock, so a test that holds the clock still also gives each process a limit of its own
    rather than race a real start against what is left of the reading time."""
    return seconds


def lookup_timeout() -> float:
    """How long one git call of a hub lookup may take: GUARD_GIT_TIMEOUT_SECONDS, or the reading time left when that
    is less; past the reading time, raises ReadingTimeout, so a lookup starts no git call the deadline has passed."""
    return process_seconds(min(time_left(LOOKUPS.deadline), GUARD_GIT_TIMEOUT_SECONDS))


@contextlib.contextmanager
def lookups_within(deadline: float) -> Iterator[None]:
    """Holds every hub lookup made inside the block, and each git call it starts, to deadline."""
    outer, LOOKUPS.deadline = LOOKUPS.deadline, deadline
    try:
        yield
    finally:
        LOOKUPS.deadline = outer


def git(cwd: Path, *arguments: str) -> GitResult:
    """A git call the guard makes, run as tools/worktrees.py runs one, within what lookup_timeout leaves it; the two
    lookups of a git directory, git_directory_holding and guarded_hub_of_repository, call CLIENT.output themselves,
    within the same limit."""
    return worktrees.git(cwd, *arguments, timeout=lookup_timeout())


def checkout_of(path: Path) -> Checkout | None:
    """The checkout holding path, as tools/worktrees.py finds it, its git call within what lookup_timeout leaves it."""
    return worktrees.checkout_of(path, lookup_timeout())


# The variables a shell has set, by name; a value is None when the text does not settle it.
Variables = Mapping[str, Word]


def moved(directory: Path | None, target: Word) -> Path | None:
    """directory after moving to target; an absolute target settles it even when directory is unknown."""
    if target is None:
        return None
    path = Path(platform_support.from_shell_path(target))
    if path.is_absolute():
        return path
    return None if directory is None else directory / path


def command_name(word: Word) -> str | None:
    """The lower-cased name a command is called by, without its directory, after either separator on every platform, or
    .exe; None when it is computed. The host's own path type would leave a Windows path whole on Linux, where a guard
    reading a command meant for Windows must still name its program."""
    if word is None:
        return None
    return platform_support.program_name(word.replace("\\", "/").rpartition("/")[2]).lower()


def git_words(program: str, arguments: list[Word]) -> list[Word] | None:
    """The words after git that a program's words stand for: its own for git, and the subcommand its name ends in before
    them for a dashed program (GIT_DASHED), which reads no option of git's own; None for any other program."""
    if program in GIT_NAMES:
        return arguments
    if program.startswith(GIT_DASHED) and len(program) > len(GIT_DASHED):
        return [program[len(GIT_DASHED) :], *arguments]
    return None


def folded(name: str) -> str:
    """The name git reads a variable by: in any case on Windows, where git takes git_dir as GIT_DIR, and only as
    written elsewhere."""
    return name.upper() if platform_support.ENVIRONMENT_NAMES_FOLD_CASE else name


def is_tracked(name: str) -> bool:
    """Whether git reads this variable to choose where it acts or which aliases it has."""
    canonical = folded(name)
    return (
        canonical in LOCATION_VARIABLES
        or canonical in CONFIGURATION_VARIABLES
        or bool(CONFIGURATION_PAIR.fullmatch(canonical))
    )


def tracked_variables(variables: Variables) -> dict[str, Word]:
    return {name: value for name, value in variables.items() if is_tracked(name)}


def git_variables(variables: Variables, notes: list[str]) -> dict[str, Word]:
    """The tracked variables git reads, by the name git reads them by.

    On Windows two spellings of one name can both reach git; git takes the upper-case one, so a conflict is judged by
    it, with a note, and when no upper-case spelling is among them their value is not settled.
    """
    spellings: dict[str, dict[str, Word]] = {}
    for name, value in tracked_variables(variables).items():
        spellings.setdefault(folded(name), {})[name] = value
    values: dict[str, Word] = {}
    for canonical, found in spellings.items():
        distinct = set(found.values())
        if len(distinct) == 1:
            values[canonical] = distinct.pop()
        elif canonical in found:
            values[canonical] = found[canonical]
            others = ", ".join(sorted(name for name in found if name != canonical))
            notes.append(
                f"{canonical} and {others} name different values; git reads {canonical}, so it was judged by it"
            )
        else:
            values[canonical] = None
    return values


def inherited_variables(environment: Mapping[str, str]) -> dict[str, Word]:
    """The tracked variables a shell starts with: those the guard's own process was given."""
    return {name: value for name, value in environment.items() if is_tracked(name)}


# ---------------------------------------------------------------------------------------------------------------
# The git reader


@dataclass
class Configuration:
    """Command-line configuration a git call sees: GIT_CONFIG_PARAMETERS, GIT_CONFIG_COUNT and its pairs, then each -c
    and --config-env, the later winning. settled is False once an entry's key is not settled by the text."""

    entries: list[tuple[str, Word]] = field(default_factory=list)
    settled: bool = True

    def add(self, setting: Word) -> None:
        if setting is None:
            self.settled = False
            return
        key, has_value, value = setting.partition("=")
        self.entries.append((key.lower(), value if has_value else "true"))

    def value(self, key: str) -> tuple[bool, Word]:
        """Whether key is set on the command line, and its value; a configuration not settled may set any key."""
        found = [value for name, value in self.entries if name == key]
        if found:
            return True, found[-1]
        return (False, None) if self.settled else (True, None)

    def aliases(self) -> dict[str, str | None] | None:
        if not self.settled:
            return None
        return {name.removeprefix("alias."): value for name, value in self.entries if name.startswith("alias.")}


def environment_configuration(values: Mapping[str, Word]) -> Configuration:
    """The command-line configuration git's environment carries, in the order git reads it."""
    configuration = Configuration()
    if "GIT_CONFIG_PARAMETERS" in values:
        parameters = values["GIT_CONFIG_PARAMETERS"]
        try:
            settings = shlex.split(parameters) if parameters is not None else None
        except ValueError:
            settings = None
        for setting in settings if settings is not None else [None]:
            configuration.add(setting)
    if "GIT_CONFIG_COUNT" in values:
        count = values["GIT_CONFIG_COUNT"]
        # git reads the count as an int, so six digits is generous, and a longer one would keep the loop below going
        # for practically ever; a count past it is one the guard cannot settle.
        entries = None if count is None else whole_number.parse(count.strip(), limit=6)
        if entries is None:
            configuration.settled = False
            return configuration
        for index in range(entries):
            key, value = values.get(f"GIT_CONFIG_KEY_{index}"), values.get(f"GIT_CONFIG_VALUE_{index}")
            configuration.add(None if key is None or value is None else f"{key}={value}")
    for key, _ in configuration.entries:
        if key.startswith(("include.", "includeif.")):
            configuration.settled = False
    return configuration


@dataclass
class GitOptions:
    """git's own options as read so far: where it starts, the git directory and work tree named, and configuration."""

    start: Path | None
    git_dir: tuple[bool, Word]
    work_tree: tuple[bool, Word]
    configuration: Configuration
    # The index file GIT_INDEX_FILE names, which no option of git's own does.
    index_file: tuple[bool, Word] = (False, None)

    @classmethod
    def initial(cls, cwd: Path | None, values: Mapping[str, Word], opaque: bool) -> GitOptions:
        if opaque:
            # Variables the text does not show may name any repository, work tree, or index file.
            return cls(cwd, (True, None), (True, None), Configuration(settled=False), (True, None))
        return cls(
            cwd,
            ("GIT_DIR" in values, values.get("GIT_DIR")),
            ("GIT_WORK_TREE" in values, values.get("GIT_WORK_TREE")),
            environment_configuration(values),
            ("GIT_INDEX_FILE" in values, values.get("GIT_INDEX_FILE")),
        )

    def copy(self) -> GitOptions:
        return replace(self, configuration=replace(self.configuration, entries=list(self.configuration.entries)))

    def place(self) -> Place:
        """Relative paths are read from where git finally starts, as git reads them once every -C has run."""
        named_dir, git_dir = self.git_dir
        repository = (
            None if not named_dir or (self.start is None and not is_absolute(git_dir)) else moved(self.start, git_dir)
        )
        named_tree, work_tree = self.work_tree
        configured, core_worktree = self.configuration.value("core.worktree")
        if named_tree:
            tree = moved(self.start, work_tree)
        elif configured:
            # A relative core.worktree is read from the git directory, which only a named one settles.
            base = repository if named_dir else None
            tree = moved(base, core_worktree)
        else:
            tree = self.start
        named_index, index = self.index_file
        return Place(self.start, tree, repository, named_dir, self.configuration.aliases(), named_index, index)


def is_absolute(value: Word) -> bool:
    return value is not None and Path(platform_support.from_shell_path(value)).is_absolute()


def read_git_options(arguments: list[Word], options: GitOptions, reading: Reading) -> int | None:
    """Reads git's own options into options; returns the index of the subcommand, or None when git runs none."""
    index = 0
    while index < len(arguments):
        word = arguments[index]
        if word is None or not word.startswith("-"):
            return index
        option, inline, inline_value = word.partition("=")
        separate = option in GIT_OPTIONS_WITH_VALUE and not inline
        value = inline_value if inline else (arguments[index + 1] if index + 1 < len(arguments) else None)
        if word in GIT_OPTIONS_THAT_PRINT:
            return None
        if word == "-C":
            options.start = moved(options.start, value) if value != "" else options.start
        elif option == "--git-dir":
            options.git_dir = (True, value)
        elif option == "--work-tree":
            options.work_tree = (True, value)
        elif word == "-c":
            options.configuration.add(value)
            read_setting(value, reading)
        elif option == "--config-env":
            # The value comes from a variable the text names, which the guard does not follow; the key it settles.
            if value is None:
                options.configuration.settled = False
            else:
                options.configuration.entries.append((value.partition("=")[0].lower(), None))
            read_setting(value, reading)
        elif word == "--bare":
            options.git_dir = options.git_dir if options.git_dir[0] else (True, ".")
        elif option not in GIT_OPTIONS_WITH_VALUE and word not in GIT_OPTIONS_WITHOUT_VALUE:
            reading.notes.append(f"git's option {word} is not one the guard reads")
            return -1
        index += 2 if separate else 1
    return None


def read_setting(setting: Word, reading: Reading) -> None:
    """A setting -c or --config-env hands git: understood when GIT_SETTINGS_UNDERSTOOD names its key or
    GIT_SECTIONS_UNDERSTOOD its section, in any case, and otherwise a part the guard does not read, since it may run a
    command or choose where git writes."""
    if setting is None:
        reading.cannot_read("git is handed a setting the text does not settle, which may run a command")
        return
    key = setting.partition("=")[0].lower()
    if key in GIT_SETTINGS_UNDERSTOOD or key.partition(".")[0] in GIT_SECTIONS_UNDERSTOOD:
        return
    reading.cannot_read(f"git is handed {key}, not a setting the guard knows to be safe; one may run a command")


def read_git(arguments: list[Word], cwd: Path | None, reading: Reading) -> None:
    """One git call: its place, from the variables the hook's environment gives it and its own options, and its
    subcommand. The command itself assigns none it is read with: an assignment before git, and every builtin that
    exports one, is a part the guard does not read."""
    values = git_variables(inherited_variables(reading.environment), reading.notes)
    record_git_call(arguments, GitOptions.initial(cwd, values, opaque=False), reading)


def record_git_call(arguments: list[Word], options: GitOptions, reading: Reading) -> None:
    index = read_git_options(arguments, options, reading)
    if index is None:
        return
    if index < 0 or arguments[index] is None:
        if index >= 0:
            reading.notes.append("a git subcommand is computed at run time")
        reading.calls.append(GitCall(options.place(), None, [], options.copy()))
        return
    # A word the text does not settle is kept as None, which refusal reads as any option.
    reading.calls.append(GitCall(options.place(), arguments[index], arguments[index + 1 :], options.copy()))


# ---------------------------------------------------------------------------------------------------------------
# Judging a call


def options(text: str) -> frozenset[str]:
    """The option spellings a whitespace-separated text names, so a table row reads as git's own help does."""
    return frozenset(text.split())


Operands = Callable[[Sequence[Word], frozenset[str]], str | None]


@dataclass(frozen=True)
class ReadOnlyForm:
    """One form of a git subcommand a guarded hub allows, read by read_only_refusal.

    Every option word is spelled in full, as one of these, or refused: flags take no value; valued take one, attached
    after = (a long option) or as the rest of the word (a letter), or as the next word, a call whose next word starts
    with a dash being refused, since git takes it as the value; attached take one only attached, and may stand alone.
    A bundle of letters is read only when every letter is a flag. required holds the options of which at least one must
    be given, as --ff-only for a fast-forward; counts allows a count such as -5; separator allows a `--`, after which
    every word is an operand; and operands judges the operands, given the options used, None allowing any. judge,
    where set, decides the call alone, as git config's reading forms do. values judges the value of the options it
    names, as the branch `worktree add -b` creates must be a task's (task_branch). listed says `git <form> -h` lists
    every option the row declares outside REVISION_OPTIONS and DIFF_OPTIONS, with the kind it declares, which
    tests/tools/test_hub_guard_git_options.py holds.
    """

    reason: str
    flags: frozenset[str] = frozenset()
    valued: frozenset[str] = frozenset()
    attached: frozenset[str] = frozenset()
    required: frozenset[str] = frozenset()
    counts: bool = False
    separator: bool = True
    operands: Operands | None = None
    judge: Callable[[Sequence[Word]], str | None] | None = None
    listed: bool = True
    values: Mapping[str, Callable[[str], str | None]] = field(default_factory=dict)


def exactly(*expected: str) -> Operands:
    """Operands that must be these words and no others."""

    def judge(operands: Sequence[Word], given: frozenset[str]) -> str | None:
        if list(operands) == list(expected):
            return None
        shown = " ".join("<unsettled>" if word is None else word for word in operands) or "no operand"
        return f"it takes only {' '.join(expected)}, not {shown}"

    return judge


def fast_forward(subcommand: str, *target: str) -> Operands:
    """The one fast-forward the hub takes: to origin/main, named in full, never to an upstream a setting chooses."""

    def judge(operands: Sequence[Word], given: frozenset[str]) -> str | None:
        if list(operands) == list(target):
            return None
        shown = " ".join("<unsettled>" if word is None else word for word in operands) or "its upstream"
        return f"`git {subcommand} --ff-only` moves the hub only to origin/main, not to {shown}."

    return judge


def no_operands(operands: Sequence[Word], given: frozenset[str]) -> str | None:
    return None if not operands else f"it takes no operand, and {operands[0]} would be one"


def fetched_refs(operands: Sequence[Word], given: frozenset[str]) -> str | None:
    """A fetch's repository and refspecs: none may name a ref to write, as `x:refs/remotes/origin/main` does, which a
    later fast-forward to origin/main would follow."""
    for word in operands:
        if word is None or ":" in word:
            return "a refspec with a destination, or one the text does not settle, writes a ref a fast-forward follows"
    return None


def listed_with(*listing: str) -> Operands:
    """Operands a listing reads as patterns only with one of its listing options; without one, they create a ref."""

    def judge(operands: Sequence[Word], given: frozenset[str]) -> str | None:
        if not operands or given & set(listing):
            return None
        return f"without {' or '.join(listing)} its operands create a ref"

    return judge


def branch_operands(operands: Sequence[Word], given: frozenset[str]) -> str | None:
    """git branch deletes the branches it names with -d, -D, or --delete, and otherwise lists them only with -l or
    --list; any other operand creates a branch."""
    if given & {"-d", "-D", "--delete"}:
        return None if operands else "it deletes no branch"
    return listed_with("-l", "--list")(operands, given)


def task_branch(name: str) -> str | None:
    """A branch a hub form creates must be a task's, `<kind>/<name>` as tools/worktrees.py names one, so it never
    shadows a ref the hub follows, as `origin/main` would shadow refs/remotes/origin/main."""
    kind, slash, rest = name.partition("/")
    if slash and kind in worktrees.KINDS and worktrees.SLUG.fullmatch(rest):
        return None
    return f"a branch the hub creates is a task's, <kind>/<name> as tools/worktrees.py names one, not {name or 'none'}"


def config_form(arguments: Sequence[Word]) -> str | None:
    """git config in one of its reading forms (config_reads); any other form may write a setting."""
    if config_reads(arguments)[0]:
        return None
    return "it may write a setting, which the configuration a hub shares with its worktrees holds"


# The revision options of log and the commands that read revisions as it does, none of which writes or runs a command;
# --output, --ext-diff, --textconv, and the options that run a program are not among them. -n is log's own and is
# added where a row takes it, since shortlog spells --numbered with it.
REVISION_OPTIONS = ReadOnlyForm(
    reason="",
    flags=options(
        "--oneline --graph --all --branches --tags --remotes --first-parent --merges --no-merges --reverse "
        "--topo-order --date-order --author-date-order --abbrev-commit --no-abbrev-commit --no-decorate --source "
        "--left-right --cherry-pick --cherry-mark --cherry --left-only --right-only --boundary --ancestry-path "
        "--full-history --simplify-by-decoration --follow --parents --children --relative-date -i "
        "--regexp-ignore-case -E --extended-regexp -F --fixed-strings --basic-regexp --all-match --invert-grep "
        "--no-notes --mailmap --no-mailmap --use-mailmap --dense --sparse --count --show-pulls"
    ),
    valued=options("--max-count --skip --since --after --until --before --author --committer --grep -L --exclude"),
    attached=options("--pretty --format --decorate --date --abbrev --glob --no-walk"),
)
# The diff options of diff, show, and log that change only what they print.
DIFF_OPTIONS = ReadOnlyForm(
    reason="",
    flags=options(
        "-p --patch -u --no-patch -s --raw --numstat --shortstat --summary --name-only --name-status --full-index "
        "--binary --no-color --no-renames --minimal --patience --histogram -w --ignore-all-space -b "
        "--ignore-space-change --ignore-blank-lines --ignore-space-at-eol --ignore-cr-at-eol -R --text -a "
        "--no-ext-diff --no-textconv --exit-code --quiet --check --cached --staged --no-prefix --cc -m "
        "--compact-summary --patch-with-stat --irreversible-delete -D --find-copies-harder --merge-base -z"
    ),
    valued=options("-S -G --diff-filter --diff-algorithm --src-prefix --dst-prefix --anchored"),
    attached=options(
        "--stat --dirstat --color --color-moved --word-diff --color-words --find-renames -M --find-copies -C "
        "--unified -U --abbrev --diff-merges --relative --submodule --ignore-submodules --inter-hunk-context"
    ),
)


def read_only(reason: str, *groups: ReadOnlyForm, **row: Any) -> ReadOnlyForm:
    """A row reading revisions or diffs: the options of each group, beside the row's own."""
    merged = {
        "flags": frozenset().union(row.get("flags", frozenset()), *(group.flags for group in groups)),
        "valued": frozenset().union(row.get("valued", frozenset()), *(group.valued for group in groups)),
        "attached": frozenset().union(row.get("attached", frozenset()), *(group.attached for group in groups)),
    }
    return ReadOnlyForm(reason, **{**row, **merged})


LOG_FORM = {"valued": options("-n"), "counts": True}
# The git forms a guarded hub allows: its subcommand, or its subcommand and the word of its own subcommand, as
# `worktree add`, with the options each may take and what it does. Every other subcommand, option, abbreviation, and
# form is refused in a hub, since git's whole surface is too wide to list what writes ("The guard's contract" in
# docs/parallel-sessions.md). Each row reads, or keeps the hub on main and current: pulling main, creating and removing
# the worktrees and branches of tasks, and surveying. A row may not name an option git's own help says writes or runs a
# command, nor one git does not list for it (tests/tools/test_hub_guard_git_options.py), and every git command the
# hub's documents and repository skills run is one of them (tests/tools/test_hub_guard.py).
READ_ONLY_FORMS: dict[str, ReadOnlyForm] = {
    "status": ReadOnlyForm(
        "shows the work tree's state",
        flags=options(
            "-v --verbose -s --short -b --branch --show-stash --ahead-behind --no-ahead-behind --long -z --null "
            "--no-renames --renames --no-column"
        ),
        attached=options("--porcelain -u --untracked-files --ignored --ignore-submodules --column -M --find-renames"),
    ),
    "log": read_only("shows history", REVISION_OPTIONS, DIFF_OPTIONS, **LOG_FORM, listed=False),
    "show": read_only("shows objects", REVISION_OPTIONS, DIFF_OPTIONS, **LOG_FORM, listed=False),
    "diff": read_only("shows changes", DIFF_OPTIONS, listed=False),
    "rev-list": read_only("lists commits", REVISION_OPTIONS, **LOG_FORM, flags=options("--objects"), listed=False),
    "shortlog": read_only(
        "summarizes history",
        REVISION_OPTIONS,
        flags=options("-c --committer -n --numbered -s --summary -e --email"),
        valued=options("--group"),
        attached=options("-w"),
    ),
    "reflog": read_only("shows a reflog", REVISION_OPTIONS, DIFF_OPTIONS, **LOG_FORM, listed=False),
    "reflog show": read_only("shows a reflog", REVISION_OPTIONS, DIFF_OPTIONS, **LOG_FORM, listed=False),
    "stash list": read_only("lists stashes", REVISION_OPTIONS, DIFF_OPTIONS, **LOG_FORM, listed=False),
    "stash show": read_only("shows a stash", DIFF_OPTIONS, listed=False),
    "rev-parse": ReadOnlyForm(
        "names objects and paths",
        flags=options(
            "--show-toplevel --git-dir --git-common-dir --absolute-git-dir --verify -q --quiet --symbolic "
            "--symbolic-full-name --is-inside-work-tree --is-inside-git-dir --is-bare-repository "
            "--is-shallow-repository --show-prefix --show-cdup --show-superproject-working-tree --local-env-vars "
            "--all --branches --tags --remotes --revs-only --no-revs --flags --no-flags --sq --not"
        ),
        valued=options("--git-path --default"),
        attached=options("--short --abbrev-ref --path-format --show-object-format"),
        listed=False,
    ),
    "ls-files": ReadOnlyForm(
        "lists the index's files",
        flags=options(
            "-z -t -v -f -c --cached -d --deleted -m --modified -o --others -i --ignored -s --stage -k --killed "
            "--directory --eol --no-empty-directory -u --unmerged --resolve-undo --exclude-standard --full-name "
            "--recurse-submodules --error-unmatch --debug --deduplicate --sparse"
        ),
        valued=options("-x --exclude -X --exclude-from --exclude-per-directory --with-tree --format"),
        attached=options("--abbrev"),
    ),
    "ls-tree": ReadOnlyForm(
        "lists a tree",
        flags=options("-d -r -t -z -l --long --name-only --name-status --object-only --full-name --full-tree"),
        valued=options("--format"),
        attached=options("--abbrev"),
    ),
    "cat-file": ReadOnlyForm(
        "prints objects",
        flags=options(
            "-e -p -t -s --use-mailmap --mailmap -Z --batch-all-objects --buffer --follow-symlinks --unordered"
        ),
        attached=options("--batch --batch-check --batch-command"),
    ),
    "show-ref": ReadOnlyForm(
        "lists refs",
        flags=options("--tags --branches --exists --verify --head -d --dereference -q --quiet"),
        attached=options("-s --hash --abbrev --exclude-existing"),
    ),
    "for-each-ref": ReadOnlyForm(
        "lists refs",
        flags=options("-s --shell -p --perl --python --tcl --omit-empty --ignore-case --include-root-refs"),
        valued=options("--count --format --sort --points-at --merged --no-merged --contains --no-contains --exclude"),
        attached=options("--color"),
    ),
    "merge-base": ReadOnlyForm(
        "finds common ancestors", flags=options("-a --all --octopus --independent --is-ancestor --fork-point")
    ),
    "describe": ReadOnlyForm(
        "names a commit by its tags",
        flags=options("--contains --all --tags --long --first-parent --exact-match --always"),
        valued=options("--candidates --match --exclude"),
        attached=options("--abbrev --dirty --broken"),
    ),
    "grep": ReadOnlyForm(
        "searches files",
        flags=options(
            "--cached --untracked --exclude-standard --no-exclude-standard --recurse-submodules -v --invert-match -i "
            "--ignore-case -w --word-regexp -a --text -I -r --recursive -E --extended-regexp -G --basic-regexp -F "
            "--fixed-strings -P --perl-regexp -n --line-number --column -h -H --full-name -l --files-with-matches "
            "--name-only -L --files-without-match -z --null -o --only-matching -c --count --no-color --break "
            "--heading -p --show-function -W --function-context --and --or --not -q --quiet --all-match"
        ),
        # git grep's valued options, held once in git_client for every reader of a grep's words.
        valued=GREP_VALUED,
        attached=options("--color"),
        counts=True,
    ),
    "blame": ReadOnlyForm(
        "shows who changed each line",
        flags=options(
            "-l -t -s -e -f -n -p -w -b --porcelain --line-porcelain --root --show-email --show-name --show-number "
            "--incremental --show-stats"
        ),
        valued=options("-L --ignore-rev"),
    ),
    "check-attr": ReadOnlyForm(
        "shows attributes", flags=options("-a --all --cached --stdin -z"), valued=options("--source")
    ),
    "check-ignore": ReadOnlyForm(
        "shows which paths are ignored",
        flags=options("-q --quiet -v --verbose --stdin -z -n --non-matching --no-index"),
    ),
    "ls-remote": ReadOnlyForm(
        "lists a remote's refs",
        flags=options("-q --quiet -t --tags -b --branches --refs --get-url --exit-code --symref"),
        valued=options("--sort -o --server-option"),
    ),
    "count-objects": ReadOnlyForm(
        "counts objects", flags=options("-v --verbose -H --human-readable"), operands=no_operands
    ),
    "cherry": ReadOnlyForm(
        "lists commits not yet upstream", flags=options("-v --verbose"), attached=options("--abbrev")
    ),
    "version": ReadOnlyForm("prints git's version", operands=no_operands, listed=False),
    "config": ReadOnlyForm("reads a setting", judge=config_form, listed=False),
    "remote": ReadOnlyForm("lists the remotes", flags=options("-v --verbose"), separator=False, operands=no_operands),
    "remote get-url": ReadOnlyForm("prints a remote's address", flags=options("--push --all"), separator=False),
    "remote show": ReadOnlyForm("describes a remote", flags=options("-n"), separator=False),
    "worktree list": ReadOnlyForm(
        "lists the worktrees",
        flags=options("--porcelain -v --verbose -z"),
        valued=options("--expire"),
        separator=False,
        operands=no_operands,
    ),
    "worktree add": ReadOnlyForm(
        "creates a task's worktree on a new task branch, never a second checkout of main, which -f would allow, nor a "
        "branch git names itself or one that shadows a ref the hub follows",
        flags=options("-q --quiet"),
        valued=options("-b"),
        required=options("-b"),
        separator=False,
        values={"-b": task_branch},
    ),
    "worktree remove": ReadOnlyForm(
        "removes a task's worktree, never one with changes, which -f would allow", separator=False
    ),
    "worktree prune": ReadOnlyForm(
        "forgets worktrees whose folders are gone",
        flags=options("-n --dry-run -v --verbose"),
        valued=options("--expire"),
        separator=False,
        operands=no_operands,
    ),
    "branch": ReadOnlyForm(
        "lists branches, and deletes any local branch git will delete, not only a task's, or with -r any "
        "remote-tracking ref; git refuses to delete a branch a worktree has checked out; never creates, renames, "
        "copies, or forces one, nor sets an upstream",
        flags=options(
            "-v --verbose -q --quiet -r --remotes -a --all -d --delete -D -l --list --show-current -i --ignore-case "
            "--no-color --omit-empty"
        ),
        valued=options("--contains --no-contains --merged --no-merged --sort --points-at --format"),
        attached=options("--color --abbrev --column"),
        separator=False,
        operands=branch_operands,
    ),
    "tag": ReadOnlyForm(
        "lists tags, never creating or deleting one",
        flags=options("-l --list -i --ignore-case --omit-empty"),
        valued=options("--contains --no-contains --merged --no-merged --sort --points-at --format"),
        attached=options("-n --column --color"),
        separator=False,
        operands=listed_with("-l", "--list"),
    ),
    "fetch": ReadOnlyForm(
        "updates the remote-tracking refs, never the branch HEAD names (-u) nor a ref a refspec names, nor an upstream",
        flags=options(
            "-v --verbose -q --quiet --all -t --tags -n --no-tags -p --prune --dry-run --porcelain --progress "
            "--no-progress --no-recurse-submodules -4 --ipv4 -6 --ipv6 --show-forced-updates "
            "--no-show-forced-updates"
        ),
        valued=options("-j --jobs -o --server-option"),
        operands=fetched_refs,
    ),
    "pull": ReadOnlyForm(
        "fast-forwards main to origin's main, named in full rather than an upstream a setting chooses",
        flags=options("--ff-only -q --quiet -v --verbose --no-rebase"),
        required=options("--ff-only"),
        separator=False,
        operands=fast_forward("pull", "origin", "main"),
    ),
    "merge": ReadOnlyForm(
        "fast-forwards main to origin/main",
        flags=options("--ff-only -q --quiet -v --verbose"),
        required=options("--ff-only"),
        separator=False,
        operands=fast_forward("merge", "origin/main"),
    ),
    "switch": ReadOnlyForm(
        "returns the hub to main", flags=options("-q --quiet"), separator=False, operands=exactly(MAIN)
    ),
    "checkout": ReadOnlyForm(
        "returns the hub to main", flags=options("-q --quiet"), separator=False, operands=exactly(MAIN)
    ),
    "apply": ReadOnlyForm(
        "checks a patch or shows its statistics, never applying it, which only --apply or a later --no-check does",
        flags=options(
            "--check --stat --numstat --summary -v --verbose -q --quiet -R --reverse -z --recount --inaccurate-eof "
            "--allow-empty --unidiff-zero --ignore-space-change --ignore-whitespace"
        ),
        valued=options("--exclude --include -p -C --whitespace"),
        required=options("--check --stat --numstat --summary"),
    ),
}
# The subcommands a row of READ_ONLY_FORMS names: none is an alias, since each is a builtin, which no alias can be.
READ_ONLY_SUBCOMMANDS = frozenset(key.split(" ")[0] for key in READ_ONLY_FORMS)


def read_only_form(subcommand: str, arguments: Sequence[Word]) -> tuple[str, ReadOnlyForm | None, Sequence[Word]]:
    """The row of READ_ONLY_FORMS a call is read by, its key, and the words after the key: a subcommand some row names
    with its own subcommand's word takes its first word as that word when it is no option, and a row of the
    subcommand alone is read only when the first word is an option or there is none, so `reflog delete` is no
    `reflog`."""
    first = arguments[0] if arguments else None
    if first is not None and not first.startswith("-") and f"{subcommand} {first}" in READ_ONLY_FORMS:
        key = f"{subcommand} {first}"
        return key, READ_ONLY_FORMS[key], arguments[1:]
    actions = any(key.startswith(f"{subcommand} ") for key in READ_ONLY_FORMS)
    if actions and first is not None and not first.startswith("-"):
        return f"{subcommand} {first}", None, arguments[1:]
    return subcommand, READ_ONLY_FORMS.get(subcommand), arguments


# Why a command substitution holding a case pattern whose `)` no `(` opened is refused while a hub is guarded.
BARE_CASE = (
    "a command substitution holds a case pattern whose `)` no `(` opens, which Bash 3.2, macOS's /bin/bash, reads as "
    "the substitution's end, running the rest of the line outside it, where Bash 4 and later run it inside"
)
# Why a here-document whose unquoted body holds an expansion it never closes is refused while a hub is guarded: Bash
# versions part on where such a body's expansions end, and the guard reads none of them after it.
UNCLOSED_BODY = "a here-document's body holds an expansion it never closes, so what it runs is not read"
# Why a word the text does not settle, before any `--`, is refused in a hub: it may be any option.
UNSETTLED_WORD = "is given a word the text does not settle, which may be any of its options."


def read_only_refusal(subcommand: str, arguments: Sequence[Word]) -> str | None:
    """Why a git call in a guarded hub is refused: unless READ_ONLY_FORMS declares its form and every option it uses,
    spelled in full (read_only_words), and its operands are ones the row allows; None when it is one of them."""
    key, form, words = read_only_form(subcommand, arguments)
    refused = f"`git {key}` is not a read-only form the hub allows"
    if form is None:
        return f"{refused}; the hub allows only the forms READ_ONLY_FORMS in tools/hub_guard.py declares."
    if form.judge is not None:
        why = form.judge(words)
        return None if why is None else f"{refused}: {why}."
    read = read_only_words(form, words)
    if read == UNSETTLED_WORD:
        return f"`git {key}` {read} {REWRITE_IT}"
    if isinstance(read, str):
        return f"{refused} {read}"
    given, operands = read
    if form.required and not given & form.required:
        return f"{refused} without {' or '.join(sorted(form.required))}."
    why = form.operands(operands, given) if form.operands is not None else None
    if why is None:
        return None
    return why if why.startswith("`git") else f"{refused}: {why}."


def read_only_words(form: ReadOnlyForm, words: Sequence[Word]) -> tuple[frozenset[str], list[Word]] | str:
    """The options a call gives and its operands, read by a READ_ONLY_FORMS row; or, for the first word the row does
    not declare, the end of the reason it is refused."""
    given: set[str] = set()
    operands: list[Word] = []
    index = 0
    while index < len(words):
        word = words[index]
        index += 1
        if word is None:
            return UNSETTLED_WORD
        if word == "--":
            if not form.separator:
                return "with `--`, after which its operands are paths."
            operands.extend(words[index:])
            break
        if word == "-" or not word.startswith("-"):
            operands.append(word)
            continue
        spelled = read_option(form, word)
        if spelled is None:
            return f"with {word}: its row declares no such option, spelled so."
        given.update(spelled)
        # A next word the text does not settle is never taken as a value: the next pass refuses it. git takes the next
        # word as a lone valued option's value whatever it holds, so one that starts with a dash is refused rather than
        # read as an option of its own, which git would not read.
        following = words[index] if index < len(words) else ""
        if following is not None and spelled[-1] == word and word in form.valued:
            if following.startswith("-"):
                return dash_value_refusal(word, following)
            index += 1
        why = value_refusal(form, word, spelled[-1], following or "")
        if why is not None:
            return why
    return frozenset(given), operands


def dash_value_refusal(option: str, following: str) -> str:
    """Why a valued option spelled alone is refused before a word that starts with a dash: git takes that word as its
    value, so the guard does not read it as an option; the value is to be attached instead."""
    attached = f"{option}=<value>" if option.startswith("--") else f"{option}<value>"
    return f"with {option} {following}: git takes {following} as the value of {option}; attach it, as {attached}."


def value_refusal(form: ReadOnlyForm, word: str, option: str, following: str) -> str | None:
    """Why the value a row judges (ReadOnlyForm.values) is refused: the value attached to the word, after = or as the
    rest of a letter's word, or else the word after it, which git takes whatever it holds."""
    judge = form.values.get(option)
    if judge is None:
        return None
    if word.startswith("--"):
        value = word.partition("=")[2] if "=" in word else following
    else:
        value = word[len(option) :] or following
    why = judge(value)
    return None if why is None else f"with {option} {value}: {why}."


def read_option(form: ReadOnlyForm, word: str) -> list[str] | None:
    """The options of a READ_ONLY_FORMS row one word spells in full, None where it spells none: a long option exactly
    or with its value after =; a count where the row takes one; a letter alone or with its value attached; or a bundle
    of letters each a flag, which spells each of them. A valued option spelled alone is the word itself, so its value
    is the next word."""
    if word.startswith("--"):
        name, attached, _ = word.partition("=")
        declared = form.valued | form.attached if attached else form.flags | form.valued | form.attached
        return [name] if name in declared else None
    if form.counts and word[1:].isdigit():
        return [word]
    letter = word[:2]
    if letter in form.valued | form.attached:
        return [letter]
    letters = [f"-{each}" for each in word[1:]]
    return letters if all(each in form.flags for each in letters) else None


# The refs git reads `origin/main` as before refs/remotes/origin/main, or as ambiguous beside it (gitrevisions): the
# fast-forward to origin/main is refused while any of them exists, since git would follow it instead.
FAST_FORWARD_SHADOWS = (
    "refs/origin/main",
    "refs/tags/origin/main",
    "refs/heads/origin/main",
    "refs/remotes/origin/main/HEAD",
)


def shadowed_fast_forward(hub: Path) -> str | None:
    """Why `merge --ff-only origin/main` in a hub is refused: a ref of that short name other than
    refs/remotes/origin/main exists, which git resolves first or reads as ambiguous, or git cannot list them."""
    result = git(hub, "for-each-ref", "--format=%(refname)", *FAST_FORWARD_SHADOWS)
    if result.returncode != 0:
        said = reason_line(result.stderr) or f"git for-each-ref exited with {result.returncode}"
        return (
            f"`git merge --ff-only origin/main` is refused: the guard could not list the refs it may follow ({said}). "
            f"{TERMINAL_IT}"
        )
    shadows = output_lines(result.stdout)
    if not shadows:
        return None
    return (
        f"`git merge --ff-only origin/main` would follow {shadows[0]}, not refs/remotes/origin/main; delete that ref "
        "from a terminal, or pull with `git pull --ff-only origin main`."
    )


def hub_refusal(call: GitCall) -> str | None:
    """Why a call that acts on a guarded hub is refused, or None: gh checking a branch out, and every git form
    READ_ONLY_FORMS does not declare."""
    if call.program == "gh":
        return f"`gh {call.subcommand}` checks a branch out in the checkout it runs in."
    if call.subcommand is None:
        return "The guard could not tell which git subcommand runs."
    return read_only_refusal(call.subcommand, call.arguments)


@dataclass
class GitEffects:
    """What a git call's words make it do beyond its subcommand: the paths it writes, as written, None for one the text
    does not settle; the option or word that makes it run a command; and whether a word the text does not settle may
    be an option that does either."""

    written: list[Word] = field(default_factory=list)
    runs: str | None = None
    unsettled: bool = False


def option_spelled(word: str, options: Iterable[str]) -> tuple[str, str | None] | None:
    """The option of options a word spells, in every spelling git's option parser reads, and its value when the word
    carries it: a long option exactly or abbreviated to a prefix of its name, its value after =; a short one alone,
    with its value attached, or in a bundle, where its letter ends the bundle and the rest is its value. None when the
    word spells none of them. A value of "" says the option takes the next word."""
    if word.startswith("--"):
        name, attached, value = word.partition("=")
        if len(name) > 2:
            for option in sorted(options):
                if option.startswith("--") and option.startswith(name):
                    return option, value if attached else ""
        return None
    if word.startswith("-") and len(word) > 1:
        for position, letter in enumerate(word[1:], start=1):
            if f"-{letter}" in options:
                return f"-{letter}", word[position + 1 :]
    return None


def running_spelling(subcommand: str, arguments: Sequence[Word]) -> str | None:
    """The word of a git call that makes it start a command or a program its words name: one spelling an option of
    GIT_RUNNING_OPTIONS, read by git_client's carried_option, which reads every word wherever it stands, and a bisect
    or submodule action outside git_client's PLAIN_ACTIONS, and every word given to a subcommand GIT_RUNNING_OPERANDS
    names, which takes no options, so neither `--` nor a word starting `-` is one; None where there is none."""
    if subcommand in GIT_RUNNING_OPERANDS and arguments:
        return " ".join("<unsettled>" if word is None else word for word in arguments)
    settled = [word for word in arguments if word is not None]
    if subcommand in GIT_RUNNING_OPTIONS:
        carried = carried_option(settled, GIT_RUNNING_OPTIONS[subcommand])
        if carried is not None:
            return carried
    action = next((word for word in settled if not word.startswith("-")), None)
    if subcommand in PLAIN_ACTIONS and action is not None and action not in PLAIN_ACTIONS[subcommand]:
        return action
    return None


def git_effects(subcommand: str, arguments: Sequence[Word]) -> GitEffects:
    """The files a git call writes at paths its words name, by GIT_OUTPUT, GIT_WRITING_OPTIONS, GIT_DEFAULT_WRITES,
    GIT_OPERAND_WRITERS, and GIT_UNREAD_MODES, and the command it runs (running_spelling). An option's value is the
    next word when the word carries none; words after `--` are operands. A path the text does not settle is None."""
    writing = {GIT_OUTPUT, *GIT_WRITING_OPTIONS.get(subcommand, ())}
    effects = GitEffects(runs=running_spelling(subcommand, arguments))
    effects.written, effects.unsettled = option_arguments(arguments, writing)
    named = bool(effects.written)
    unread = GIT_UNREAD_MODES.get(subcommand)
    if unread is not None:
        valued = unread.valued | GIT_WRITING_OPTIONS.get(subcommand, frozenset())
        if mode_given(option_words(arguments, valued, unread.modes)[0], valued, unread.modes, False):
            # The paths it writes are the ones a file it reads names.
            effects.written.append(None)
    if subcommand not in GIT_OPERAND_SUBCOMMANDS and stdout_given(arguments):
        # format-patch prints its patches; a writer's own row names the options with which it prints.
        return effects
    found = operand_writer(subcommand, arguments)
    if found is not None:
        written = operand_writes(found[0], found[1], frozenset(writing))
        effects.written.extend(written)
        named = bool(written) if subcommand in {"clone", "init", "init-db"} else named
    if subcommand in GIT_DEFAULT_WRITES and not named:
        effects.written.append(".")
    return effects


def option_arguments(arguments: Sequence[Word], options: Iterable[str]) -> tuple[list[Word], bool]:
    """The values a call's words give the options named, in every spelling git's option parser reads (option_spelled),
    each the rest of its word or else the next word, before `--`, a value the text does not settle as None, and an
    option given with no value, as the last word, naming none; and whether a word the text does not settle stands
    before `--` where it may be an option, rather than such a value."""
    values: list[Word] = []
    unsettled = False
    index = 0
    while index < len(arguments):
        word = arguments[index]
        index += 1
        if word is None:
            unsettled = True
            continue
        if word == "--":
            break
        spelled = option_spelled(word, options)
        if spelled is None:
            continue
        value: Word = spelled[1]
        if value == "" and index < len(arguments):
            value = arguments[index]
            index += 1
        if value != "":
            values.append(value)
    return values, unsettled


def operand_writer(subcommand: str, arguments: Sequence[Word]) -> tuple[OperandWriter, Sequence[Word]] | None:
    """The row of GIT_OPERAND_WRITERS a git call is read by, and the words after its own subcommand's word where the
    row's key names one; None for a call no row names."""
    if subcommand in GIT_OPERAND_WRITERS:
        return GIT_OPERAND_WRITERS[subcommand], arguments
    first = arguments[0] if arguments else None
    key = f"{subcommand} {first}"
    if first is not None and key in GIT_OPERAND_WRITERS:
        return GIT_OPERAND_WRITERS[key], arguments[1:]
    return None


def operand_writes(writer: OperandWriter, arguments: Sequence[Word], writing: frozenset[str]) -> list[Word]:
    """The operands a call a GIT_OPERAND_WRITERS row names writes: none where the last of its modes given is off, one
    of its stdout options is given, or its first operand is not the row's action, where it has one; otherwise the ones
    its first and count name, of the words that are no option and no option's value, after `--` every word. A word the
    text does not settle is kept as an operand, so the result may hold None."""
    valued = writer.valued | writing
    options, operands = option_words(arguments, valued, writer.modes | writer.stdout)
    if not mode_given(options, valued, writer.modes, not writer.modes) or mode_given(
        options, valued, writer.stdout, False
    ):
        return []
    if writer.action is not None and operands[:1] != [writer.action]:
        return []
    end = None if writer.count is None else writer.first + writer.count
    written = operands[writer.first : end]
    if not writer.repository:
        return written
    written = [*written, *option_arguments(arguments, writer.repository_options)[0]]
    return [path for operand in written for path in repository_paths(operand, transport=writer.transport)]


def repository_paths(value: Word, *, transport: bool) -> tuple[Word, ...]:
    """The paths a repository operand may name, as git finds a repository at a local path: the path, and the path with
    `.git` after it, which git also tries; and None, a place the text does not settle, for a path starting `~`, which
    git expands to a home folder. A transport's `[<host>:]<directory>`, as send-pack's, is such a path where git takes
    it as local, with no `:` before its first separator or with a drive, as written, or a `file:///` URL holding no
    `%`, as the path after `file://`, a drive's after the slash before it; every other form is None: another URL, a
    `file:` URL with a host or a `%` git may decode, an scp-like `<host>:<path>`, and a remote helper's
    `<transport>::<address>`, which may run a command, since a host is never placed and any name may reach this
    machine. Any other operand, as receive-pack's, is a path as written, which git parses as no URL."""
    if value is None:
        return (None,)
    if not transport:
        path = value
    elif value.startswith("file:///") and "%" not in value:
        path = value[len("file://") :]
        path = path[1:] if DRIVE_LETTER.fullmatch(path[1:3]) and Path(path[1:3]).drive else path
    else:
        # Git for Windows also ends the host at a backslash; reading up to the first slash alone only refuses more.
        head = value.split("/", 1)[0]
        if ":" in head and not Path(head).drive:
            return (None,)
        path = value
    return (None,) if path.startswith("~") else (path, f"{path}.git")


def stdout_given(arguments: Sequence[Word]) -> bool:
    """Whether a call that writes in the directory git starts in is told to print instead, by the last --stdout or
    --no-stdout before `--`, read fail-safe: format-patch takes git's revision and diff options, many of which take
    the next word as their value and no table lists, so --stdout counts only where the word before it can be no
    option awaiting one: none, a word that is no option, a count such as -1, an option whose value follows =, or
    --stdout or --no-stdout itself. A --no-stdout always counts, since it only makes the call write."""
    on = False
    previous: Word = ""
    for word in arguments:
        if word == "--":
            break
        if word is not None and word.startswith("--"):
            if option_spelled(word, {"--stdout"}) is not None:
                settled = previous is not None and (
                    not previous.startswith("-")
                    or previous[1:].isdigit()
                    or "=" in previous
                    or option_spelled(previous, {"--stdout", "--no-stdout"}) is not None
                )
                on = on or settled
            elif option_spelled(word, {"--no-stdout"}) is not None:
                on = False
        previous = word
    return on


def option_words(
    arguments: Sequence[Word], valued: frozenset[str], flags: frozenset[str]
) -> tuple[list[str], list[Word]]:
    """A call's option words before `--`, each option's value skipped (takes_next_word), and its operands: every other
    word, after `--` every word, a word the text does not settle kept as an operand. An option's value spelled as an
    option, as `--exclude --no-unsafe-paths`, is a value and so is neither."""
    operands: list[Word] = []
    options: list[str] = []
    words = iter(arguments)
    for word in words:
        if word is None or word == "-" or not word.startswith("-"):
            operands.append(word)
            continue
        if word == "--":
            operands.extend(words)
            break
        options.append(word)
        if takes_next_word(word, valued, flags):
            next(words, None)
    return options, operands


def takes_next_word(word: str, valued: frozenset[str], flags: frozenset[str]) -> bool:
    """Whether an option word takes the next word as its value: a long option of valued spelled with no `=`, or a
    bundle of letters whose first one valued names ends it; a letter flags names before it stands alone."""
    if word.startswith("--"):
        if word.startswith("--no-") and option_spelled(f"--{word[5:]}", flags | valued) is not None:
            return False
        spelled = option_spelled(word, valued)
        return spelled is not None and spelled[1] == ""
    for position, letter in enumerate(word[1:], start=1):
        if f"-{letter}" in valued:
            return position == len(word) - 1
    return False


def mode_given(options: Sequence[str], valued: frozenset[str], modes: frozenset[str], default: bool) -> bool:
    """Whether the last of a call's option words that turns one of modes on or off leaves it on; default where none
    does. A long option is read exactly or abbreviated, `--no-<name>` turning it off; a letter is read in a bundle up to
    the first letter valued names, whose value is the rest."""
    on = default
    for word in options:
        if not word.startswith("-") or word == "-":
            continue
        if word.startswith("--"):
            if option_spelled(word, modes) is not None:
                on = True
            elif word.startswith("--no-") and option_spelled(f"--{word[5:]}", modes) is not None:
                on = False
            continue
        for letter in word[1:]:
            if f"-{letter}" in modes:
                on = True
            if f"-{letter}" in valued:
                break
    return on


def config_reads(arguments: Sequence[Word]) -> tuple[bool, Word | None]:
    """Whether a git config only reads: with an action that reads (CONFIG_READ_OPTIONS), a subcommand that does
    (CONFIG_READ_ACTIONS), or one name and no action, and otherwise only CONFIG_MODIFIERS and CONFIG_VALUED; and the
    file --file or -f names, when one does and no scope does. A word the text does not settle and an option those
    tables do not hold, an abbreviation among them, make it one that may write."""
    names: list[str] = []
    action = False
    file: Word | None = None
    scoped = False
    words = iter(arguments)
    for word in words:
        if word is None:
            return False, None
        if word == "--":
            names.extend("" if name is None else name for name in words)
            break
        if not word.startswith("-") or word == "-":
            names.append(word)
            continue
        if word in CONFIG_READ_OPTIONS:
            action = True
            continue
        if word in CONFIG_MODIFIERS:
            scoped = scoped or word in CONFIG_SCOPES
            continue
        option, attached, value = word.partition("=")
        if word.startswith("-f") and len(word) > 2 and not word.startswith("--"):
            option, attached, value = "-f", "=", word[2:]
        if option not in CONFIG_VALUED:
            return False, None
        given = value if attached else next(words, None)
        if option in {"-f", "--file"}:
            file = given
    # A key holds a dot, so one name without one, as `git config edit`, is a subcommand.
    reads = action or (bool(names) and names[0] in CONFIG_READ_ACTIONS) or (len(names) == 1 and "." in names[0])
    return reads, None if scoped else file


def reached_hub(place: Place) -> tuple[Path | None, bool]:
    """The guarded hub a call at place writes, and whether part of the place is not settled.

    git writes the HEAD and index of its repository (the one named, or the one it finds from where it starts) and the
    files of its work tree, so either one in a guarded hub is a write there.
    """
    unknown = place.tree is None
    hub = guarded_hub_at(place.tree) if place.tree is not None else None
    if place.repository_named:
        if place.repository is None:
            unknown = True
        else:
            try:
                hub = hub or guarded_hub_of_repository(place.repository)
            except GitError:
                unknown = True  # a repository git cannot read may be a guarded hub
    elif place.start is None:
        unknown = True
    else:
        hub = hub or guarded_hub_at(place.start)
    return hub, unknown


def index_reached(place: Place) -> tuple[Path | None, bool]:
    """The guarded hub that holds the index file GIT_INDEX_FILE names for a call at place, unless that index lies in
    the call's own worktree's git directory, which git writes for the call anyway, and whether the text does not
    settle it.

    One form is accepted: an absolute path to an index no guarded hub holds (protecting_hub), or to any file in the
    per-worktree git directory of the linked worktree a call's repository is (own_paths), its own `index` and the lock
    files git writes beside it, as `index.lock` and `next-index-<pid>.lock`, among them, since a hook or an editor git
    starts mid-operation hands one on. Any other a guarded hub holds is that hub's: its own index, even from the hub,
    since a call such as `worktree add` or `worktree remove` starts a git that inherits the variable in another
    checkout, whose `reset --hard` or clean check then writes the hub's index out of step with its HEAD; another
    worktree's; and any file in its git directory or among the files of its checkout it does not ignore. git follows a
    symbolic link to write the index through its lock file, so each link is followed here too. A relative path is not
    settled: git reads it from whatever directory each process it starts works in, a child such as `worktree add`'s
    `reset --hard` in another one, and git exports a relative index only for a repository whose git directory is
    relative, which no worktree's is.
    """
    if not place.index_named:
        return None, False
    if place.index is None:
        return None, True
    named = Path(platform_support.from_shell_path(place.index))
    if not named.is_absolute():
        return None, True
    index = Path(os.path.realpath(named))
    try:
        hub = protecting_hub(index)
        if hub is None:
            return None, False
        own = own_paths(place)
        if own is not None and own.linked and within(index, own.git_dir):
            return None, False
        return hub, False
    except GitError:
        return None, True  # an index git cannot place may be a guarded hub's


@dataclass(frozen=True)
class OwnPaths:
    """Where git keeps the repository of a call when no variable names another place, as `git rev-parse` answers it:
    the per-worktree git directory, the common directory every worktree of it shares, and the object store."""

    git_dir: Path
    common_dir: Path
    objects: Path

    @property
    def linked(self) -> bool:
        """Whether the git directory is a linked worktree's own, apart from the common directory, which a main
        checkout's, a hub's among them, is."""
        return not same_path(self.git_dir, self.common_dir)


def own_paths(place: Place) -> OwnPaths | None:
    """Where git keeps the repository of a call at place (OwnPaths), the guard's own git being given none of git's
    repository-selecting variables; None at a place where git finds no repository, and where the text does not settle
    where git starts or the repository it is named. Each path is read with every symbolic link followed."""
    directory = place.start or place.tree
    if directory is None or (place.repository_named and place.repository is None) or not worktrees.is_folder(directory):
        return None
    repository = ["--git-dir", str(place.repository)] if place.repository_named and place.repository else []
    asked = ["--git-dir", "--git-common-dir", "--git-path", "objects"]
    try:
        output = CLIENT.output(
            [*repository, "rev-parse", "--path-format=absolute", *asked], directory=directory, timeout=lookup_timeout()
        )
    except GitError as exc:
        if exc.kind == "not_repository":
            return None
        raise
    lines = output_lines(output)
    if len(lines) != 3:
        raise GitError(f"git rev-parse answered {len(lines)} lines for the repository of {directory}, not three")
    git_dir, common_dir, objects = (Path(os.path.realpath(line)) for line in lines)
    return OwnPaths(git_dir, common_dir, objects)


def store_reached(place: Place, name: str, value: str) -> tuple[Path | None, bool, bool]:
    """For the store an inherited STORE_VARIABLES variable names for a call at place: the guarded hub that holds it
    (protecting_hub), unless it is the call's own (own_paths), which git writes anyway; whether the guard cannot place
    it, as a relative path, which git reads from wherever it works, or one git cannot answer for; and whether it is the
    call's own. Each symbolic link is followed, as git follows one."""
    given = Path(platform_support.from_shell_path(value))
    if not given.is_absolute():
        return None, True, False
    store = Path(os.path.realpath(given))
    try:
        own = own_paths(place)
        if own is not None and same_path(store, own.objects if name == "GIT_OBJECT_DIRECTORY" else own.common_dir):
            return None, False, True
        return protecting_hub(store), False, False
    except GitError:
        return None, True, False  # a store git cannot place may be a guarded hub's


def call_named(call: GitCall) -> str:
    """A call as a refusal names it."""
    return f"`git {call.subcommand or '<computed>'}`" if call.program == "git" else f"`gh {call.subcommand}`"


def git_writes_trace_at(value: str) -> bool:
    """Whether git writes a trace at the path a GIT_TRACE variable's value, or a trace2 target setting's, names: one git
    reads as absolute, starting with a separator or a drive, as git for Windows also reads one (is_absolute_path in
    git's sources)."""
    return value.startswith(("/", "\\")) or bool(re.match(r"[A-Za-z]:", value))


@dataclass(frozen=True)
class WrittenTarget:
    """A file the session's environment has every git write a trace or its output to: what names it, as a note says
    so, the sentence a refusal opens with, how to take it out, and the file with each symbolic link followed, None
    where the guard cannot place it."""

    source: str
    named: str
    remedy: str
    path: Path | None
    # Why a target the guard cannot place may lie in a guarded hub, as a refusal says it.
    unplaced: str = "a file git writes that the guard cannot place, which may lie in a guarded hub"
    # What writes there, as a refusal names it.
    writer: str = "every git a command starts, a program's own included,"


# What writes a file the session's environment or configuration names beyond git's trace and output files.
TLS_WRITER = "every https call a command makes, a git call's or another program's,"
COOKIE_WRITER = "every https git call a command starts, a program's own included,"
SOCKET_WRITER = "git's file-system monitor, which a git call a command starts may start,"


def placed_file(value: str) -> Path | None:
    """The absolute file a value names, with every symbolic link followed; None for a path this platform does not read
    as absolute."""
    path = Path(platform_support.from_shell_path(value))
    return Path(os.path.realpath(path)) if path.is_absolute() else None


def written_targets(variables: Mapping[str, str]) -> list[WrittenTarget]:
    """The files the inherited environment names for git to write its trace or its output to, by the name git reads
    (folded): the absolute path a GIT_TRACE variable names (TRACE_VARIABLE), and every value of a REDIRECT_VARIABLES
    one but those that name no file; and the file KEY_LOG_VARIABLE names for libcurl, which git's https transport runs,
    to write its TLS keys to. A path the guard cannot place is one this platform does not read as absolute, and a
    relative one git for Windows or libcurl reads from where it starts."""
    targets: list[WrittenTarget] = []
    for name, value in sorted(variables.items()):
        if value in DEVICE_FILES:
            continue
        if name == KEY_LOG_VARIABLE:
            if value:
                named = f"The session's environment holds {name}={value}"
                remedy = INHERITED_IT.format(name=name)
                unplaced = "a relative path each program opens from where it starts, which may lie in a guarded hub"
                targets.append(WrittenTarget(name, named, remedy, placed_file(value), unplaced, TLS_WRITER))
            continue
        if TRACE_VARIABLE.fullmatch(name):
            if not git_writes_trace_at(value):
                continue
        elif name not in REDIRECT_VARIABLES or value in REDIRECT_VARIABLES[name]:
            continue
        named = f"The session's environment holds {name}={value}"
        targets.append(WrittenTarget(name, named, INHERITED_IT.format(name=name), placed_file(value)))
    return targets


def configured_written_targets(
    variables: Mapping[str, str], start: Path | None, places: Iterable[Path] = ()
) -> list[WrittenTarget]:
    """The files the git configuration names for git to write to, as git reads them with the session's environment,
    include.path followed: each trace2 target the system and global configuration name (TRACE2_SETTINGS), but for one
    whose variable holds a value, which outranks the setting; and, from every scope the guard's own checkout reads, the
    hub's included, each cookie jar an http cookieFile setting names while an http saveCookies setting is on, and the
    folder fsmonitor.socketDir names. The guard's own git runs with every trace off, so this lookup writes no trace
    either. A relative path a CONFIGURATION_LOCATIONS variable holds is a target the guard cannot place, and so is a
    cookie jar or folder git reads from where it starts, start being the home a leading ~/ names.

    Raises GitError where git cannot read the configuration."""
    overridden = {variable for variable in TRACE2_SETTINGS.values() if variables.get(variable)}
    # A relative path among the variables that locate the system and global configuration is read from wherever each
    # git starts, never from the guard's own directory, so the targets the files there name cannot be placed.
    targets = [
        WrittenTarget(
            name,
            f"The session's environment holds {name}={variables[name]}",
            INHERITED_IT.format(name=name),
            None,
            "a relative path each git reads its configuration through from wherever it starts, which may name a "
            "trace2 target in a guarded hub",
        )
        for name in CONFIGURATION_LOCATIONS
        if variables.get(name) and placed_file(variables[name]) is None
    ]
    arguments = ["config", "--includes", "--show-scope", "--null", "--get-regexp", CONFIGURED_WRITES]
    # git reads an includeIf by where it runs, a gitdir or onbranch condition among them, so the settings are asked
    # from the guard's own checkout and from each place of the session's, its directory, its project, and each hub in
    # view; exit 1 with nothing on stderr is git finding no such setting.
    directories: list[Path] = []
    for directory in (Path(__file__).resolve().parent, *places):
        if worktrees.is_folder(directory) and not any(same_path(directory, each) for each in directories):
            directories.append(directory)
    fields: list[str] = []
    for directory in directories:
        output = CLIENT.quiet_output(arguments, directory=directory, timeout=lookup_timeout())
        # Each setting is its scope, then its name and value on two lines, each ended by a NUL.
        found = (output or "").split("\0")
        fields.extend(field for pair in zip(found[0::2], found[1::2], strict=False) for field in pair)
    entries = list(zip(fields[0::2], fields[1::2], strict=False))
    return targets + settings_targets(entries, overridden, start, "The session's {scope} git configuration")


def settings_targets(
    entries: Iterable[tuple[str, str]], overridden: Iterable[str], start: Path | None, holder: str
) -> list[WrittenTarget]:
    """The files the settings a git configuration listing gives, each its scope and its entry, name for git to write
    to (configured_written_targets): each trace2 target of the system or global scope, but for one whose variable
    overridden names, each cookie jar while a saveCookies setting is on, and the folder fsmonitor.socketDir names.
    holder names what sets them, its {scope} the setting's scope, as a refusal says it."""
    targets: list[WrittenTarget] = []
    cookie_jars: list[WrittenTarget] = []
    saving = False
    unplaced = "a path git reads from where each git starts, or expands for itself, which may lie in a guarded hub"
    # A setting with no value has no second line; one every checkout reads is judged once.
    seen: set[tuple[str, str]] = set()
    for scope, entry in entries:
        if (scope, entry) in seen:
            continue
        seen.add((scope, entry))
        setting, has_value, value = entry.partition("\n")
        named = f"{holder.format(scope=scope)} sets {setting} to {value}"
        if SAVE_COOKIES.fullmatch(setting):
            saving = saving or not has_value or value.strip().lower() not in FALSE_SETTINGS
        elif COOKIE_FILE.fullmatch(setting) and value and value not in DEVICE_FILES:
            remedy = CONFIGURED_WRITE_IT.format(name=setting)
            cookie_jars.append(
                WrittenTarget(setting, named, remedy, included_file(value, None, start), unplaced, COOKIE_WRITER)
            )
        elif setting == SOCKET_DIRECTORY and value:
            remedy = CONFIGURED_WRITE_IT.format(name=setting)
            targets.append(
                WrittenTarget(setting, named, remedy, included_file(value, None, start), unplaced, SOCKET_WRITER)
            )
        elif setting in TRACE2_SETTINGS:
            variable = TRACE2_SETTINGS[setting]
            if scope not in TRACE2_SCOPES or variable in overridden or not has_value:
                continue
            if value in DEVICE_FILES or not git_writes_trace_at(value):
                continue
            remedy = CONFIGURED_TRACE_IT.format(name=setting, variable=variable)
            targets.append(WrittenTarget(setting, named, remedy, placed_file(value)))
    # git writes a cookie jar back only while a saveCookies setting is on, which may be one for a URL of its own.
    return targets + (cookie_jars if saving else [])


@dataclass(frozen=True)
class RepositoryConfiguration:
    """What the configuration a git call reads where it runs holds for the guard (repository_configuration): the
    files its settings name for git to write to, and each file an include.path or includeIf.<condition>.path in it
    names, None for one the guard cannot place."""

    targets: list[WrittenTarget]
    includes: list[Path | None]


def repository_configuration(lookup: AliasLookup, start: Path | None) -> RepositoryConfiguration:
    """The configuration a git call reads at a place (alias_lookups), from every scope, its repository's own and a
    conditional include that holds only there among them, as git lists it with includes followed: the cookie jar and
    the socket folder its settings name (settings_targets), and the files its includes name, a relative one read from
    the directory of the file holding it, which a relative origin git lists names from the top of the work tree or the
    git directory it runs in, the nearest of lookup's directory and its parents that holds it, start being the home a
    leading ~/ names.

    Raises GitError where git cannot read the configuration, and OSError where the guard cannot look for an origin."""
    repository = () if lookup.repository is None else ("--git-dir", str(lookup.repository))
    arguments = [*repository, "config", "--includes", "--show-scope", "--show-origin", "--null", "--list"]
    output = CLIENT.quiet_output(arguments, directory=lookup.directory, timeout=lookup_timeout())
    fields = (output or "").split("\0")
    entries: list[tuple[str, str]] = []
    includes: list[Path | None] = []
    # Each setting is its scope, its origin, then its name and value on two lines, each ended by a NUL.
    for scope, origin, entry in zip(fields[0::3], fields[1::3], fields[2::3], strict=False):
        setting, has_value, value = entry.partition("\n")
        if re.fullmatch(CONFIGURED_WRITES, setting):
            entries.append((scope, entry))
        if has_value and INCLUDE_SETTING.fullmatch(setting):
            source = origin_file(origin, lookup.directory)
            includes.append(included_file(value, source, start))
    holder = f"The {{scope}} git configuration a git call in {lookup.directory} reads"
    return RepositoryConfiguration(settings_targets(entries, (), start, holder), includes)


def origin_file(origin: str, directory: Path) -> Path | None:
    """The file an origin git lists names, with every symbolic link followed: an absolute one as it is, and a relative
    one from the nearest of directory and its parents that holds it, where git read it from the top of the work tree
    or the git directory it moved to; None for an origin that is no file, as the command line, or that none holds.

    Raises OSError where a place on the way cannot be looked at, which may hold it."""
    if not origin.startswith("file:"):
        return None
    name = origin.removeprefix("file:")
    placed = placed_file(name)
    if placed is not None:
        return placed
    relative = Path(platform_support.from_shell_path(name))
    for each in (directory, *directory.parents):
        if file_presence.is_present(each / relative, other_is_absent=True):
            return Path(os.path.realpath(each / relative))
    return None


def included_file(value: str, source: Path | None, start: Path | None) -> Path | None:
    """The file an include.path or includeIf.<condition>.path setting names, as git reads it: a leading ~/ from the
    home start names, a relative path from the directory of the file source holding it; None where the guard cannot
    place it, as a ~user/ path or a %(prefix)/ path, which git expands for itself (interpolate_path)."""
    if value.startswith(("~/", "~\\")):
        return None if start is None else Path(os.path.realpath(start / value[2:]))
    if value.startswith(("~", "%(")):
        return None
    path = Path(platform_support.from_shell_path(value))
    if path.is_absolute():
        return Path(os.path.realpath(path))
    return None if source is None else Path(os.path.realpath(source.parent / path))


def configuration_files(start: Path | None) -> list[Path | None]:
    """The files git reads its system and global configuration from with the session's environment, the ones trace2
    reads its targets from: each `git var` names, whether or not it exists, every file the listing of those scopes
    names as an origin, and every file an include.path or includeIf.<condition>.path in them names, whether or not it
    exists. Each has every symbolic link followed; None is one the guard cannot place, start being the home a leading
    ~/ names.

    Raises GitError where git cannot name or read them."""
    directory = Path(__file__).resolve().parent
    files: list[Path | None] = []
    for variable in ("GIT_CONFIG_SYSTEM", "GIT_CONFIG_GLOBAL"):
        # Exit 1 with nothing on stderr is git reading no such file, as with GIT_CONFIG_NOSYSTEM.
        output = CLIENT.quiet_output(["var", variable], directory=directory, timeout=lookup_timeout())
        files += [placed_file(line) for line in output_lines(output or "")]
    arguments = ["config", "--includes", "--show-scope", "--show-origin", "--null", "--list"]
    fields = (CLIENT.quiet_output(arguments, directory=directory, timeout=lookup_timeout()) or "").split("\0")
    # Each setting is its scope, its origin, then its name and value on two lines, each ended by a NUL.
    for scope, origin, entry in zip(fields[0::3], fields[1::3], fields[2::3], strict=False):
        if scope not in TRACE2_SCOPES:
            continue
        source = placed_file(origin.removeprefix("file:")) if origin.startswith("file:") else None
        files.append(source)
        setting, has_value, value = entry.partition("\n")
        if has_value and INCLUDE_SETTING.fullmatch(setting):
            files.append(included_file(value, source, start))
    return files


def withhold_written_variables(environment: MutableMapping[str, str]) -> None:
    """Removes from environment each variable naming a file git writes its trace or output to (written_targets), and
    turns off each trace2 target (TRACE2_SETTINGS), which outranks one the configuration names, so the guard's own git
    calls, which run with this process's environment, write no trace or output anywhere; the guard judges the calls a
    command makes from the environment it was started with."""
    for name in list(environment):
        canonical = folded(name)
        if TRACE_VARIABLE.fullmatch(canonical) or canonical in REDIRECT_VARIABLES:
            del environment[name]
    environment.update(dict.fromkeys(TRACE2_SETTINGS.values(), "0"))


def shared_store_hub(place: Place) -> tuple[Path | None, bool]:
    """The guarded hub whose store, its shared refs among it, a call at place writes as its own: the hub's, for a call
    in the hub or in one of its linked worktrees (own_paths); and whether the text, or git, does not settle it."""
    if (place.start or place.tree) is None or (place.repository_named and place.repository is None):
        return None, True
    try:
        own = own_paths(place)
        return (None, False) if own is None else (guarded_hub_of_repository(own.common_dir), False)
    except GitError:
        return None, True  # a repository git cannot read may share a guarded hub's store


# The names of the files a repository's own git configuration is read from: its git directory's config, and a linked
# worktree's config.worktree.
REPOSITORY_CONFIGURATION_NAMES = frozenset({"config", "config.worktree"})


def configuration_file_writes(calls: Iterable[GitCall]) -> list[Path]:
    """The files the git config calls among calls write by --file, a relative one read from where git starts: a
    configuration a later git call may read, as a write by a redirection is."""
    paths: list[Path] = []
    for call in calls:
        if call.program != "git" or call.subcommand != "config":
            continue
        reads, file = config_reads(call.arguments)
        if reads or file is None:
            continue
        path = Path(platform_support.from_shell_path(file))
        if path.is_absolute() or call.place.start is not None:
            paths.append(path if path.is_absolute() else (call.place.start or Path()) / path)
    return paths


@dataclass
class Judge:
    """Judges a reading's calls against the guarded hubs in view of the session."""

    hubs: set[Path]
    environment: Mapping[str, str]
    notes: list[str]
    deadline: float
    # The files git reads its system and global configuration from (configuration_files), once a write asks for them.
    configuration: list[Path | None] | None = None
    # Whether the session's own directory lies outside every guarded hub (closing_step), so a refusal of what acts on
    # one ends with HUB_ELSEWHERE_IT, where the hook adds no DENY_REASON.
    outside: bool = False

    def on_hub(self, reason: str) -> str:
        """A refusal of what acts on a guarded hub, with HUB_ELSEWHERE_IT as its step when the session is outside it."""
        return f"{reason} {HUB_ELSEWHERE_IT}" if self.outside else reason

    def hub_write(self, opening: str, path: Path, protected: bool | None, what: str = "a file") -> str:
        """The refusal of a write into a guarded hub, or one that may lie in one (hub_write_refusal)."""
        refused = hub_write_refusal(opening, path, protected, what)
        return self.on_hub(refused) if protected else refused

    def own_words(self, call: GitCall, reason: str, step: str) -> str:
        """A refusal of a call for its own words, with step, and HUB_ELSEWHERE_IT after it where the call acts on a
        guarded hub; there a step that sends the command to a terminal (TERMINAL_IT) gives way to the hub's."""
        if not acts_on_hub(call):
            return f"{reason} {step}"
        return self.on_hub(reason if step == TERMINAL_IT else f"{reason} {step}")

    def denied(self, reading: Reading, depth: int = 0) -> str | None:
        if reading.unread:
            if self.hubs:
                refused = (
                    f"The guard does not settle part of a git call in this command ({reading.unread[0]}), so it is "
                    f"refused while a hub is guarded. {REWRITE_IT}"
                )
                return self.on_hub(refused) if any(map(acts_on_hub, reading.calls)) else refused
            self.notes.extend(reading.unread)
        writes = list(reading.writes)
        for write in writes:
            reading.time_left()
            reason = self.write_refusal(write)
            if reason is not None:
                return reason
        for call in reading.calls:
            reading.time_left()
            reason = self.judge(call, depth)
            if reason is not None:
                return reason
        return self.repository_refusal(reading, [write.path for write in writes])

    def repository_refusal(self, reading: Reading, written: list[Path]) -> str | None:
        """Why a command is refused for the configuration its git calls read where they run (repository_configuration),
        which the session's own places do not show: a cookie jar or a socket folder it names in a guarded hub, which
        a git call there writes, or, while a hub is guarded, one the guard cannot place or a configuration git cannot
        read. The guard reads each configuration as it stands when the command starts, so while a hub is guarded it
        also refuses a command that writes a file an include in one names, and one that runs git outside every guarded
        hub, where the guard does not know which repository's configuration the command makes or writes, and writes a
        file named config or config.worktree, or one in a folder named .git, as a repository's own configuration is."""
        if not reading.calls:
            return None
        written = written + configuration_file_writes(reading.calls)
        session = [Path(__file__).resolve().parent, *reading.places, *self.hubs]
        seen: list[AliasLookup] = []
        foreign = False
        for call in reading.calls:
            start = call.place.start or call.place.tree
            places = [start, call.place.repository] if call.place.repository_named else [start]
            # A git config that writes reads no setting that has git write a file; its --file is among the writes.
            outside = any(place is None or not any(within(place, hub) for hub in self.hubs) for place in places)
            foreign = foreign or (outside and not configuration_file_writes([call]))
            try:
                lookups = alias_lookups(call.place)
            except GitError as exc:
                lookups = []
                if self.hubs:
                    return (
                        f"The guard could not read where {call_named(call)} runs ({exc}), so it is refused. "
                        f"{TERMINAL_IT}"
                    )
                self.notes.append(f"could not read where {call_named(call)} runs")
            for lookup in lookups:
                if lookup in seen:
                    continue
                seen.append(lookup)
                reason = self.lookup_refusal(call, lookup, session, written)
                if reason is not None:
                    return reason
        if not (foreign and self.hubs):
            return None
        for path in written:
            # A file system that folds case reads Config or .GIT as git's own.
            parts = {name_key(part) for part in path.parts}
            if name_key(path.name) in REPOSITORY_CONFIGURATION_NAMES or name_key(".git") in parts:
                return (
                    f"The command writes {path}, which may be a repository's own git configuration, and runs git "
                    "outside every guarded hub, where a setting written there, such as a cookie jar in a hub, reaches "
                    "the git the rest of the command starts, though the guard read the configuration before the "
                    "command ran, so it is refused while a hub is guarded. Write the configuration in a command of its "
                    "own."
                )
        return None

    def lookup_refusal(
        self, call: GitCall, lookup: AliasLookup, session: Sequence[Path], written: Sequence[Path]
    ) -> str | None:
        """Why a command is refused for the configuration one git call reads at one place (repository_refusal): a target
        it names, judged where the session's places did not already judge it, as session_written_refusal judges one;
        and an include whose file, or a folder holding it, the command writes, or that the guard cannot place while the
        command writes any."""
        judged = lookup.repository is None and any(same_path(lookup.directory, place) for place in session)
        if judged and not (written and self.hubs):
            return None
        try:
            configuration = repository_configuration(lookup, home(self.environment))
        except (GitError, OSError) as exc:
            if self.hubs:
                return (
                    f"The guard could not read the git configuration {call_named(call)} reads in {lookup.directory} "
                    f"({exc}), which may name a file git writes in a guarded hub, so it is refused while a hub is "
                    f"guarded. {UNREAD_CONFIGURATION_IT}"
                )
            self.notes.append(f"could not read the git configuration {call_named(call)} reads")
            return None
        for target in [] if judged else configuration.targets:
            if target.path is None:
                if self.hubs:
                    return (
                        f"{target.named}, {target.unplaced}, and {target.writer} would write there, so the command is "
                        f"refused while a hub is guarded. {target.remedy}"
                    )
                self.notes.append(f"could not tell where {target.source} has git write")
            elif (protected := hub_protected(target.path)) is not False:
                return (
                    f"{target.named}, and {target.writer} writes there, into {HUB_FILE[protected]}, so the command "
                    f"is refused. {target.remedy}"
                )
        if not (written and self.hubs):
            return None
        for include in configuration.includes:
            if include is None:
                return (
                    f"The git configuration {call_named(call)} reads in {lookup.directory} includes a file the guard "
                    "cannot place, which the command may write, so it is refused while a hub is guarded. "
                    f"{UNREAD_CONFIGURATION_IT}"
                )
            # A folder a write names holds what a copy into it, a move, or a removal reaches. Inside refuses here, so
            # a spelling of the folder's that may_lie_in folds counts, the include's folder not yet made too.
            if any(may_lie_in(include, Path(os.path.realpath(path))) for path in written):
                return (
                    f"The command writes {include}, a file the git configuration {call_named(call)} reads in "
                    f"{lookup.directory} includes, and a setting written there, such as a cookie jar in a hub, reaches "
                    "that git though the guard read the configuration before the command ran, so it is refused while "
                    "a hub is guarded. Write the configuration in a command of its own."
                )
        return None

    def judge(self, call: GitCall, depth: int) -> str | None:
        reason = self.index_refusal(call) or self.environment_refusal(call) or self.effects_refusal(call)
        if reason is not None:
            return reason
        if call.subcommand is None and self.hubs:
            # Whatever place it runs in, a subcommand the text does not settle may be an alias that writes a hub.
            refused = "The guard could not tell which git subcommand runs, so it is refused while a hub is guarded."
            return self.own_words(call, refused, REWRITE_IT)
        hub, unknown = reached_hub(call.place)
        if hub is None and not (unknown and self.hubs):
            if unknown and hub_refusal(call) is not None:
                self.notes.append(f"could not tell where `git {call.subcommand or '<computed>'}` runs")
            if unknown or not may_be_alias(call):
                return None
            # Placed outside every guarded hub, the call writes no hub itself, but an alias may run what does.
            return self.alias_refusal(call, alias_lookups(call.place), depth)
        if call.subcommand is None:
            return (
                "The guard could not tell which git subcommand runs, and it refuses one it cannot read where it may "
                f"write a guarded hub. {PLACE_IT if hub is None else ''}".rstrip()
            )
        reason = hub_refusal(call)
        if reason is not None and hub is not None:
            reason = self.on_hub(reason)
        if reason is None and call.program == "git" and call.subcommand == "merge":
            reason = next(filter(None, map(shadowed_fast_forward, [hub] if hub else sorted(self.hubs))), None)
        if reason is not None and may_be_alias(call):
            # No read-only form names it, but an alias of that name may run one: the alias is judged by what it runs,
            # and a name that is no alias stays refused.
            hubs = [hub] if hub is not None else sorted(self.hubs)
            reason = self.alias_refusal(call, [AliasLookup(each, None, each) for each in hubs], depth, missing=reason)
        if reason is None or hub is not None:
            return reason
        return (
            f"The guard could not tell where `git {call.subcommand}` runs; since it cannot place it while a hub is "
            f"guarded, it allows it only in the hub's read-only forms: {reason} {PLACE_IT}"
        )

    def index_refusal(self, call: GitCall) -> str | None:
        """Why a call is refused for the index GIT_INDEX_FILE names (index_reached): every git call, wherever it runs
        and whatever its subcommand, while that index is one a guarded hub holds and not a file in the call's own
        linked worktree's git directory, since a form
        that only reads the hub, status or a fast-forward among them, still refreshes or rewrites the index it is
        given, out of step with the hub's HEAD; and, while a hub is guarded, every one whose index the guard cannot
        place."""
        hub, unknown = index_reached(call.place)
        named = call_named(call)
        if hub is not None:
            return (
                f"{named} would run with GIT_INDEX_FILE={call.place.index}, an index the guarded hub {hub} holds, and "
                f"any git call, or a git it starts in another checkout, may rewrite the index it is given. {INDEX_IT}"
            )
        if unknown and self.hubs:
            return (
                f"{named} would run with a GIT_INDEX_FILE the guard cannot place, a relative path among them, which "
                f"may be a guarded hub's, so it is refused while a hub is guarded. {INDEX_IT}"
            )
        if unknown:
            self.notes.append(f"could not tell where the index of {named} lies")
        return None

    def session_written_refusal(self, places: Iterable[Path] = ()) -> str | None:
        """Why every command is refused for a file the session's environment or configuration has git write: its
        trace or its output, or the keys of a TLS session, where an inherited variable names it (written_targets), or
        a trace2 target, a cookie jar, or the folder of a file-system monitor's socket, where the configuration names
        it (configured_written_targets). The environment and the configuration reach every git the command starts, a
        program's own and a `gh` subcommand's among them, which the text does not show, and no git call is ever owed
        such a file in a hub, so one that lies in a guarded hub refuses the command whatever it holds; one the guard
        cannot place, or a configuration git cannot read, is refused while a hub is guarded and otherwise noted."""
        variables = {folded(name): value for name, value in self.environment.items()}
        targets = written_targets(variables)
        try:
            targets += configured_written_targets(variables, home(self.environment), [*places, *sorted(self.hubs)])
        except GitError as exc:
            if self.hubs:
                return (
                    f"The guard could not read the files the git configuration names for git to write ({exc}), and "
                    "every git a command starts would write to them, so every command is refused while a hub is "
                    f"guarded. {UNREAD_CONFIGURATION_IT}"
                )
            self.notes.append("could not read the files the git configuration names for git to write")
        for target in targets:
            if target.path is None:
                if self.hubs:
                    return (
                        f"{target.named}, {target.unplaced}, and {target.writer} would write there, so every command "
                        f"is refused while a hub is guarded. {target.remedy}"
                    )
                self.notes.append(f"could not tell where {target.source} has git write")
            elif (protected := hub_protected(target.path)) is not False:
                return (
                    f"{target.named}, and {target.writer} writes there, into {HUB_FILE[protected]}, so every "
                    f"command is refused while it does. {target.remedy}"
                )
        return None

    def environment_refusal(self, call: GitCall) -> str | None:
        """Why a call is refused for where the inherited environment sends what git writes beyond a checkout's HEAD,
        index, and tree; a trace or output file is judged for the whole command (session_written_refusal). An object
        store or common directory (STORE_VARIABLES) other than the call's own (own_paths) is refused where a guarded
        hub holds it, since git writes its objects, configuration, or refs there. A call that acts on a guarded hub
        (reached_hub) runs only with the hub's own index, store, and common directory, and with the hub's own view of
        its objects: given any GIT_INDEX_FILE, another store, or one of OBJECT_VIEW_VARIABLES, a fast-forward moves
        the hub's HEAD and tree while the index it writes lies elsewhere, or its refs to objects its store lacks. And
        a call whose repository shares a guarded hub's store (shared_store_hub), in one of its linked worktrees,
        writes the refs that store holds, so it runs only with that store and that view of it. Where the guard cannot
        place one of these, it is refused while a hub is guarded and otherwise noted."""
        named = call_named(call)
        variables = {folded(name): value for name, value in self.environment.items()}
        foreign = [name for name in OBJECT_VIEW_VARIABLES if name in variables]
        for name, what in STORE_VARIABLES.items():
            if name not in variables:
                continue
            hub, unknown, own = store_reached(call.place, name, variables[name])
            if hub is not None:
                return (
                    f"{named} would run with {name}={variables[name]}, in the guarded hub {hub}, where git would write "
                    f"its {what}. {INHERITED_IT.format(name=name)}"
                )
            if unknown and self.hubs:
                return (
                    f"{named} would run with {name}={variables[name]}, a store the guard cannot place, which may be a "
                    f"guarded hub's, so it is refused while a hub is guarded. {INHERITED_IT.format(name=name)}"
                )
            if unknown:
                self.notes.append(f"could not tell where {name} has {named} write")
            if not own:
                foreign.append(name)
        given = ["GIT_INDEX_FILE", *foreign] if call.place.index_named else foreign
        if not given:
            return None
        hub, unknown = reached_hub(call.place)
        if hub is not None or (unknown and self.hubs):
            where = (
                f"the guarded hub {hub}" if hub is not None else "a place the guard cannot settle, which may be a hub"
            )
            return (
                f"{named} would act on {where} given {', '.join(given)} from the session's environment: git would "
                "move the hub's HEAD, tree, or refs while the index it writes lies elsewhere, or with a view of "
                "objects other than its store's, leaving the hub's own index out of step or its refs naming objects "
                f"its store lacks. {INHERITED_IT.format(name=given[0])}"
            )
        if not foreign:
            return None
        shared, unknown = shared_store_hub(call.place)
        if shared is None and not (unknown and self.hubs):
            return None
        where = (
            f"the refs the guarded hub {shared} shares with its worktrees"
            if shared is not None
            else "refs a guarded hub may share, from a place the guard cannot settle"
        )
        return (
            f"{named} would write {where} given {', '.join(foreign)} from the session's environment: git may move "
            "them to objects the hub's store lacks, or prune objects they still need. "
            f"{INHERITED_IT.format(name=foreign[0])}"
        )

    def effects_refusal(self, call: GitCall) -> str | None:
        """Why what a git call's words make it do is refused, wherever it runs: a file it writes at a path that lies in
        a guarded hub, judged as a redirection's target is; and, while a hub is guarded, a command it runs that its
        words name, a file it writes where the text does not settle, and a word the text does not settle given to a
        subcommand with an option that does either. A git config that may write is judged by config_refusal."""
        subcommand = call.subcommand
        if call.program != "git" or subcommand is None:
            return None
        if subcommand == "config":
            return self.config_refusal(call)
        effects = git_effects(subcommand, call.arguments)
        if effects.runs is not None and self.hubs:
            refused = (
                f"`git {subcommand} {effects.runs}` runs a command its words name, which may be git, so it is refused "
                "while a hub is guarded."
            )
            return self.own_words(call, refused, TERMINAL_IT)
        writes = GIT_OUTPUT_SUBCOMMANDS | GIT_WRITING_OPTIONS.keys() | GIT_RUNNING_OPTIONS.keys() | PLAIN_ACTIONS.keys()
        writes |= GIT_DEFAULT_WRITES | GIT_OPERAND_SUBCOMMANDS | GIT_UNREAD_MODES.keys()
        if effects.unsettled and self.hubs and subcommand in writes:
            refused = (
                f"`git {subcommand}` is given a word the text does not settle, which may be an option that writes a "
                "file or runs a command, so it is refused while a hub is guarded."
            )
            return self.own_words(call, refused, REWRITE_IT)
        for value in effects.written:
            reason = self.written_refusal(call, value)
            if reason is not None:
                return reason
        return None

    def written_refusal(self, call: GitCall, value: Word) -> str | None:
        """Why a file a git call writes at a path its words name is refused: one in a guarded hub's tracked files or
        anywhere in its git directory, as a redirection's target is, a relative path read from where git starts; and,
        while a hub is guarded, one whose path or directory the text does not settle."""
        if value in DEVICE_FILES:
            return None
        path = None if value is None else Path(platform_support.from_shell_path(value))
        if path is not None and not path.is_absolute():
            path = None if call.place.start is None else call.place.start / path
        if path is None:
            if not self.hubs:
                return None
            refused = f"`git {call.subcommand}` writes a file the text does not settle, which may lie in a hub."
            return self.own_words(call, refused, REWRITE_IT)
        protected = hub_protected(path)
        if protected is not False:
            return self.hub_write(f"`git {call.subcommand}` writes", path, protected)
        return self.configuration_write_refusal(path, f"`git {call.subcommand}` writes")

    def write_refusal(self, write: Write) -> str | None:
        """Why a file a redirection writes at a path the text names is refused: one in a guarded hub's tracked files or
        anywhere in its git directory, a link followed, and, while a hub is guarded, one git reads its system or global
        configuration from. For a pattern, the folder its matches lie in is judged, and one whose matches may lie below
        it is refused while it holds a guarded hub, which a match may lie in; and every pattern is refused while a hub
        is guarded, since a link at or below its match, which the guard does not follow, may lead into one."""
        opening = f"{write.opening} the file a pattern matches in" if write.pattern else write.opening
        protected = hub_protected(write.path)
        if protected is not False:
            return self.hub_write(opening, write.path, protected, "a folder" if write.pattern else "a file")
        held = self.held_hub(write.path) if write.pattern is Matches.BELOW else None
        if held is not None:
            return self.on_hub(
                f"{opening} or below {write.path}, a folder which holds the guarded hub {held}, so a match may lie in "
                "the hub."
            )
        if write.pattern is not None and self.hubs:
            return (
                f"{opening} or below {write.path}, and the guard follows no link at or below a pattern's match, where "
                f"one may lead into a guarded hub, so it is refused while a hub is guarded. {PATTERN_IT}"
            )
        return self.configuration_write_refusal(write.path, opening)

    def held_hub(self, folder: Path) -> Path | None:
        """A guarded hub a folder holds, below it, as written or with every link on the way to it followed."""
        folders = (folder, Path(os.path.realpath(folder)))
        return next(
            (hub for hub in sorted(self.hubs) if any(may_lie_in(hub, each, strict=True) for each in folders)), None
        )

    def configuration_write_refusal(self, path: Path, writer: str) -> str | None:
        """Why a file a command writes is refused, while a hub is guarded, for being one git reads its system or global
        configuration from (configuration_files), or a folder holding one: a trace2 target or another setting written
        there reaches every git the rest of the command starts, a program's own included, though the guard judged the
        configuration before the command ran. Where git cannot name those files, or the guard cannot place one, every
        file a command writes is refused while a hub is guarded."""
        if not self.hubs:
            return None
        if self.configuration is None:
            try:
                self.configuration = configuration_files(home(self.environment))
            except GitError as exc:
                return (
                    f"{writer} {path}, and the guard could not tell which files git reads its system and global "
                    f"configuration from ({exc}), so it is refused while a hub is guarded. {UNREAD_CONFIGURATION_IT}"
                )
        if None in self.configuration:
            return (
                f"{writer} {path}, and the guard cannot place a file git reads its system or global configuration "
                f"from, which may be this one, so it is refused while a hub is guarded. {UNREAD_CONFIGURATION_IT}"
            )
        written = Path(os.path.realpath(path))
        files = [file for file in self.configuration if file is not None]
        # Inside refuses here, so a spelling of the written folder's that may_lie_in folds counts.
        if not any(same_path(written, file) for file in files) and any(may_lie_in(file, written) for file in files):
            return (
                f"{writer} {path}, which holds a file git reads its system or global configuration from, and a "
                "setting written there, such as a trace2 target in a hub, reaches every git the rest of the command "
                "starts, so it is refused while a hub is guarded. Change the git configuration from a terminal."
            )
        if any(same_path(written, file) for file in files):
            return (
                f"{writer} {path}, a file git reads its system or global configuration from, and a setting written "
                "there, such as a trace2 target in a hub, reaches every git the rest of the command starts, so it is "
                "refused while a hub is guarded. Change the git configuration from a terminal."
            )
        return None

    def config_refusal(self, call: GitCall) -> str | None:
        """Why a git config is refused: one that only reads never is (config_reads); one that writes the file --file
        names is judged as any file a git call writes; and every other one that may write is refused while a hub is
        guarded, since the configuration a hub shares with its worktrees holds the guard's own opt-in, and the user's
        and the system's hold settings that run a command in the hub."""
        reads, file = config_reads(call.arguments)
        if reads:
            return None
        if file is not None:
            return self.written_refusal(call, file)
        if not self.hubs:
            return None
        return (
            "`git config` that may write a setting is refused while a hub is guarded: the configuration a hub shares "
            "with its worktrees holds the guard's own opt-in, and a setting may run a command. Change it from a "
            "terminal."
        )

    def unreadable(self, call: GitCall, why: str) -> str | None:
        """An alias that cannot be read is refused while a guarded hub is in view, whatever the command's text holds: it
        hides its subcommand. With none in view it is allowed with a note."""
        message = f"The alias `git {call.subcommand}` could not be read ({why})"
        if self.hubs:
            return f"{message}, so it is refused. Write out the git call it stands for and run it again."
        self.notes.append(message)
        return None

    def alias_refusal(
        self, call: GitCall, lookups: list[AliasLookup], depth: int, missing: str | None = None
    ) -> str | None:
        """Why the alias a call names would write a hub; None when it is one that would not, and missing when it is no
        alias at all.

        git runs a builtin before an alias, so only a subcommand that is no builtin is looked up: first among aliases
        given on the command line, then in the configuration of each place the lookups name.
        """
        subcommand = call.subcommand or ""
        aliases = call.place.aliases
        if aliases is None:
            return self.unreadable(call, "command-line configuration the text does not settle may define it")
        if subcommand.lower() in aliases:
            expansion = aliases[subcommand.lower()]
            if expansion is None:
                return self.unreadable(call, "its value is computed at run time")
            return self.expansion_refusal(call, expansion, depth, call.place.tree)
        found = False
        for lookup in lookups:
            repository = () if lookup.repository is None else ("--git-dir", str(lookup.repository))
            result = git(lookup.directory, *repository, "config", "--get", f"alias.{subcommand}")
            if result.returncode == 1:
                continue
            if result.returncode != 0:
                arguments = [*repository, "config", "--get", f"alias.{subcommand}"]
                return self.unreadable(call, reason_line(failure_message(arguments, result)))
            found = True
            reason = self.expansion_refusal(call, result.stdout.removesuffix("\n"), depth, lookup.top)
            if reason is not None:
                return reason
        return None if found else missing

    def expansion_refusal(self, call: GitCall, expansion: str, depth: int, top: Path | None) -> str | None:
        """Why what an alias expands to would write a hub; a shell alias runs at top, the top of the work tree."""
        if depth >= NESTING_LIMIT:
            return self.unreadable(call, f"it nests more than {NESTING_LIMIT} deep")
        reading = Reading(self.environment, expansion, deadline=self.deadline)
        if expansion.startswith("!"):
            if None in call.arguments:
                return self.unreadable(call, "a word after it is one the text does not settle")
            # git runs a shell alias at the top of the work tree, with the call's arguments after it.
            script = " ".join([expansion[1:], *(shlex.quote(argument or "") for argument in call.arguments)])
            reading.text = script
            read_bash(script, top, reading, depth + 1)
        else:
            try:
                words: list[Word] = list(shlex.split(expansion))
            except ValueError as exc:
                return self.unreadable(call, str(exc))
            options = call.options.copy() if call.options is not None else GitOptions.initial(None, {}, opaque=True)
            record_git_call([*words, *call.arguments], options, reading)
        reason = Judge(self.hubs, self.environment, [], self.deadline, outside=self.outside).denied(reading, depth + 1)
        if reason is not None:
            return f"`git {call.subcommand}` is an alias for `{expansion}`: {reason}"
        if reading.notes or reading.unread:
            return self.unreadable(call, (reading.unread or reading.notes)[0])
        return None


@dataclass(frozen=True)
class AliasLookup:
    """A place git reads an alias from: the directory it starts in, the git directory it is named, if any, and the top
    of the work tree, where a shell alias runs."""

    directory: Path
    repository: Path | None
    top: Path | None


def may_be_alias(call: GitCall) -> bool:
    """Whether a call's subcommand may be an alias: one neither READ_ONLY_FORMS names nor git lists among its builtins,
    which no alias can stand for."""
    return (
        call.program == "git"
        and call.subcommand is not None
        and call.subcommand not in READ_ONLY_SUBCOMMANDS | git_builtins()
    )


def alias_lookups(place: Place) -> list[AliasLookup]:
    """Where git reads the aliases of a call at a settled place: the configuration of the repository it uses, found
    from where it starts or named, which a worktree shares with its hub. A place that does not exist runs nothing; one
    that cannot be looked at raises GitError, as a place git cannot read does, never reads as one that runs nothing."""
    directory = place.start or place.tree
    if directory is None or not worktrees.is_folder(directory):
        return []
    checkout = checkout_of(place.tree) if place.tree is not None and place.tree == place.start else None
    top = checkout.toplevel if checkout is not None else place.tree
    return [AliasLookup(directory, place.repository if place.repository_named else None, top)]


def denied(reading: Reading, hubs: Iterable[Path] = (), depth: int = 0) -> str | None:
    """Why a reading's calls would write a guarded hub, or None; notes on what was passed over join the reading's."""
    judge = Judge(set(hubs), reading.environment, reading.notes, reading.deadline, outside=not reading.closing)
    with lookups_within(reading.deadline):
        return judge.session_written_refusal(reading.places) or judge.denied(reading, depth)


# ---------------------------------------------------------------------------------------------------------------
# Where a shell is


@dataclass(frozen=True)
class Directory:
    """Where a shell is, as far as the text settles it, and its pushd stack; None is a directory it does not. The
    stack holds the entries the text settles from its top, and known_below says whether it ends there: False where a
    command the guard does not follow may have pushed, popped, or set entries below them, so a popd past the last one
    the text settles goes where the text does not settle. unread_code says whether the shell may hold code the guard
    did not read that a later command runs in it, a function, an alias, or a trap, which may move it again: from
    there on no command settles where it is, a cd to a literal directory included (UNREAD_CODE)."""

    cwd: Path | None
    stack: tuple[Path | None, ...] = ()
    known_below: bool = True
    unread_code: bool = False


UNKNOWN = Directory(None, (), known_below=False)
# Where a shell is once it may hold code the guard did not read, for every command after it.
UNREAD_CODE = Directory(None, (), known_below=False, unread_code=True)


def unknown_from(directory: Directory) -> Directory:
    """A directory the text does not settle, after `directory`: UNREAD_CODE once the shell may hold code the guard did
    not read, so that a later command never settles it again, and UNKNOWN otherwise."""
    return UNREAD_CODE if directory.unread_code else UNKNOWN


def pushed(directory: Directory) -> Directory:
    """The stack a pushd or a Push-Location leaves: the directory it leaves on top of the one it had."""
    return Directory(None, (directory.cwd, *directory.stack), directory.known_below)


def popped(directory: Directory) -> Directory:
    """Where a plain popd or Pop-Location goes: the top entry, the place it is when the stack is known to be empty,
    since Bash's popd then fails and stays, or a place the text does not settle when it is not known."""
    if directory.stack:
        return Directory(directory.stack[0], directory.stack[1:], directory.known_below)
    return directory if directory.known_below else UNKNOWN


def elsewhere(directory: Directory) -> Directory:
    """The same stack, in a directory the text does not settle."""
    return replace(directory, cwd=None)


def stack_unknown(directory: Directory) -> Directory:
    """The same directory, with a stack the text does not settle."""
    return Directory(directory.cwd, (), known_below=False)


def joined(first: Directory, second: Directory) -> Directory:
    """A shell that may be in either directory: what the two agree on stays settled, and the rest is not; one that may
    hold code the guard did not read on either way holds it after both."""
    if first.unread_code or second.unread_code:
        return UNREAD_CODE
    cwd = first.cwd if same_place(first.cwd, second.cwd) else None
    if len(first.stack) != len(second.stack):
        return Directory(cwd, (None,) * min(len(first.stack), len(second.stack)), known_below=False)
    stack = tuple(
        entry if same_place(entry, other) else None for entry, other in zip(first.stack, second.stack, strict=True)
    )
    return Directory(cwd, stack, first.known_below and second.known_below)


@dataclass(frozen=True)
class Outcome:
    """Where a shell is after a command that succeeded, and after one that failed, which && and || go on from."""

    ok: Directory
    fail: Directory

    def merged(self) -> Directory:
        return joined(self.ok, self.fail)


def certain(directory: Directory) -> Outcome:
    return Outcome(directory, directory)


class Effect(enum.IntEnum):
    """What a command does to where the shell is, the one decision each reader both follows a command by and judges a
    compound command holding it by, so the two cannot differ: it moves NOTHING; it is FOLLOWED, as cd, pushd, popd,
    and dirs are, or a plain assignment to DIRSTACK; or it runs code the guard does not read (UNREAD) in the shell
    itself, which may move it, now or whenever a later command runs a function, an alias, or a trap it defines. A
    compound command's effect is the greatest of its commands'."""

    NOTHING = 0
    FOLLOWED = 1
    UNREAD = 2


def moved_to(directory: Directory, target: Path, stacked: Directory) -> Outcome:
    """A directory change to target, with the stack `stacked` holds: where it succeeds, the shell is there; a target
    that is no directory now fails, which leaves the shell where it was, unless an earlier command makes it one."""
    path = Path(os.path.normpath(target))
    arrived = replace(stacked, cwd=path)
    return certain(arrived) if path.is_dir() else Outcome(arrived, directory)


def home(environment: Mapping[str, str]) -> Path | None:
    """The home a shell started with `environment` takes `~` and a bare cd to: its HOME, else the variable Python's
    home lookup reads, or None where neither names an absolute path, so the place is left unknown rather than read
    relative to the guard's own working directory."""
    value = environment.get("HOME")
    if value:
        path = Path(platform_support.from_shell_path(value))
        return path if path.is_absolute() else None
    return executable_locator.environment_path(executable_locator.HOME_VARIABLE, environment)


def git_reads(name: str) -> bool:
    """Whether git reads a variable to choose where it acts, a file it reads or writes, or a program it runs: a GIT_
    name, or one GIT_READ_NAMES names."""
    canonical = folded(name)
    return canonical.startswith("GIT_") or canonical in GIT_READ_NAMES


# ---------------------------------------------------------------------------------------------------------------
# The Bash reader


@dataclass(frozen=True)
class BashStart:
    """What a bash takes from the environment it starts with that the reader needs: its home, whether it searches
    CDPATH, and the functions it is handed by name."""

    home: Path | None  # None where the home is not known, so a word or a directory holding it is unsettled
    cdpath: bool
    functions: frozenset[str]


def bash_start(reading: Reading) -> BashStart:
    """Reads the shell state the hook's environment hands the Bash tool's shell."""
    environment = reading.environment
    functions = frozenset(
        folded(match.group(1)) for match in (EXPORTED_FUNCTION.match(folded(name)) for name in environment) if match
    )
    return BashStart(home(environment), bool(environment.get("CDPATH")), functions)


class BashReader:
    """Reads a Bash command tree for the git calls it makes, where each acts, and the files its redirections write.

    Only a list of simple commands is placed exactly: a command that runs only when another succeeds or fails goes on
    from that outcome, a subshell, a pipeline's commands, and a background job run in a copy whose changes die with it,
    and a compound command that changes the directory leaves every git call in it, and every one after it, in a
    directory the text does not settle. A command that runs code the guard does not read in the shell itself, or
    defines a function, leaves every command after it there for good (UNREAD_CODE), since that code may define a
    function, an alias, or a trap a later command runs, which may move the shell again after a cd the guard follows.
    """

    def __init__(self, reading: Reading, depth: int, start: BashStart, bash_3_2: bool = False) -> None:
        self.reading = reading
        self.depth = depth
        self.start = start
        # Whether it reads as Bash 3.2 does, where a case pattern's `)` inside a `$( )` ends the substitution.
        self.bash_3_2 = bash_3_2

    def nested(self) -> BashReader:
        return BashReader(self.reading, self.depth + 1, self.start, self.bash_3_2)

    def read_text(self, text: str, directory: Directory) -> Directory:
        if self.depth > NESTING_LIMIT:
            self.reading.could_not_read(NESTED_REASON, NESTED_IT)
            return UNKNOWN
        if isinstance(text, bash_syntax.Source) and text.bare_case:
            # Bash 3.2 ends the substitution at the pattern's `)` and runs the rest of the line in the shell around it,
            # where Bash 4 and later run it inside, so where a git call in it acts depends on the Bash.
            self.reading.cannot_read(BARE_CASE)
        try:
            tree = bash_syntax.parse(text, bash_3_2=self.bash_3_2)
        except bash_syntax.BashSyntaxError as exc:
            # A substitution at any depth that held such a pattern before the text was refused, which Bash 3.2 may
            # have closed early and run past.
            if exc.bare_case or exc.holds_bare_case:
                self.reading.cannot_read(BARE_CASE)
            # Bash runs the lines before one it refuses, and the grammar refuses some text Bash reads, so what the guard
            # could not read may run.
            self.reading.could_not_read(
                f"Bash would not read it as written, or the guard cannot ({exc})", BASH_SYNTAX_IT
            )
            return UNKNOWN
        return self.read_list(tree, directory)

    def read_list(self, node: bash_syntax.CommandList, directory: Directory) -> Directory:
        for and_or, background in node.items:
            outcome = self.read_and_or(and_or, directory)
            if not background:
                directory = outcome.merged()
        return directory

    def read_and_or(self, node: bash_syntax.AndOr, directory: Directory) -> Outcome:
        outcome = self.read_pipeline(node.first, directory)
        for operator, pipeline in node.rest:
            if operator == "&&":
                after = self.read_pipeline(pipeline, outcome.ok)
                outcome = Outcome(after.ok, joined(outcome.fail, after.fail))
            else:
                after = self.read_pipeline(pipeline, outcome.fail)
                outcome = Outcome(joined(outcome.ok, after.ok), after.fail)
        return outcome

    def read_pipeline(self, node: bash_syntax.Pipeline, directory: Directory) -> Outcome:
        if len(node.commands) == 1:
            outcome = self.read_command(node.commands[0], directory)
        else:
            for command in node.commands:
                self.read_command(command, directory)
            outcome = certain(directory)
        return Outcome(outcome.fail, outcome.ok) if node.negated else outcome

    def read_command(self, node: bash_syntax.Command, directory: Directory) -> Outcome:
        """One command, from `directory`; once the shell may hold code the guard did not read, the command is read
        there and leaves the shell there, whatever it does."""
        self.reading.time_left()
        refusal = bash_syntax.option_refusal(node) or alias_refusal(node)
        if refusal is not None:
            # An option under which Bash reads the text after this command otherwise than the guard does, as extglob's
            # patterns or an alias expand_aliases expands, or an alias another shell expands: the rest is not read as
            # the shell runs it.
            self.unread_form(refusal)
        outcome = self.read_node(node, directory)
        return certain(UNREAD_CODE) if directory.unread_code else outcome

    def read_node(self, node: bash_syntax.Command, directory: Directory) -> Outcome:
        if isinstance(node, bash_syntax.Simple):
            return self.read_simple(node, directory)
        if isinstance(node, bash_syntax.FunctionDefinition):
            if node.refusal:
                # A form bash_syntax does not read in the name's word, as a `#` right after a CR, which Git Bash
                # reads as a comment, running the body's commands where they stand.
                self.unread_form(node.refusal)
            refusal = body_option_refusal(node.body)
            if refusal is not None:
                # A call runs the body in the shell itself, so the option holds for the text after the call.
                self.unread_form(refusal)
            # A later command may call the function by its name, which may run cd or define another by any name.
            return certain(UNREAD_CODE)
        self.read_redirects(node.redirects, directory)
        effect = self.compound_effect(node)
        # A loop runs its body again after code it does not read may have defined what an earlier command calls, so
        # every command of a compound command holding such code is read from there.
        inside = {
            Effect.NOTHING: directory,
            Effect.FOLLOWED: unknown_from(directory),
            Effect.UNREAD: UNREAD_CODE,
        }[effect]
        if isinstance(node, bash_syntax.Loop):
            # An arithmetic for's header is expanded before the first pass, so its substitutions run.
            self.read_words([*(node.words or []), *node.header], directory)
        if isinstance(node, bash_syntax.Case):
            self.read_words([node.word, *node.patterns], directory)
        if isinstance(node, bash_syntax.Arithmetic):
            self.read_words([node.expression], directory)
        for body in bash_syntax.command_bodies(node):
            self.read_list(body, inside)
        if effect is Effect.NOTHING or isinstance(node, bash_syntax.Subshell):
            return certain(directory)
        return certain(inside)

    def compound_effect(self, node: object) -> Effect:
        """What a compound command does to where the shell is (Effect): the greatest effect of each command it holds,
        each simple one read as read_simple reads it and judged by effect, as read_command_words follows it. A
        function definition runs code the guard does not read whenever a later command calls it, and a plain
        assignment to DIRSTACK or one of its elements moves the stack a later popd reads. A subshell, a coprocess,
        which is read as one, a pipeline of several commands, and a background job run in a copy of the shell, so what
        they hold moves nothing, as the reader reads them."""
        if isinstance(node, bash_syntax.FunctionDefinition):
            return Effect.UNREAD
        if isinstance(node, bash_syntax.Subshell) or (
            isinstance(node, bash_syntax.Pipeline) and len(node.commands) > 1
        ):
            return Effect.NOTHING
        if isinstance(node, bash_syntax.Simple):
            index = command_start(node.words)
            if index == len(node.words):
                return Effect.FOLLOWED if assigns_dirstack(node.words) else Effect.NOTHING
            return self.effect([self.word_value(word) for word in node.words[index:]])
        parts: Iterable[object] = ()
        if isinstance(node, bash_syntax.CommandList):
            parts = (and_or for and_or, background in node.items if not background)
        elif isinstance(node, bash_syntax.AndOr):
            parts = (node.first, *(pipeline for _, pipeline in node.rest))
        elif isinstance(node, bash_syntax.Pipeline):
            parts = node.commands
        elif isinstance(node, bash_syntax.Command):
            parts = bash_syntax.command_bodies(node)
        return max((self.compound_effect(part) for part in parts), default=Effect.NOTHING)

    def effect(self, values: list[Word]) -> Effect:
        """What a command, its words given name first, does to where the shell is (Effect): the one decision
        read_command_words follows it by and compound_effect judges a compound command holding it by. It runs code
        the guard does not read where its name is one the text does not settle, a function the environment hands the
        shell, a builtin BUILTINS_NOT_FOLLOWED names given words may_move reads as moving, or `command` or `builtin`
        whose words do not settle what it runs, or that runs such a command; cd, pushd, popd, and dirs are followed,
        through `command` or `builtin` too; and every other command moves nothing."""
        name, arguments = values[0], values[1:]
        if name is None:
            return Effect.UNREAD
        if not bare_name(name):
            return Effect.NOTHING
        if folded(name) in self.start.functions:
            return Effect.UNREAD
        wrapper = shell_wrapper(name)
        if wrapper is not None:
            wrapped = wrapped_command(wrapper, arguments)
            if wrapped is None:
                return Effect.UNREAD
            return self.effect(wrapped.words) if wrapped.words else Effect.NOTHING
        if name in FOLLOWED_BUILTINS:
            return Effect.FOLLOWED
        return Effect.UNREAD if name in BUILTINS_NOT_FOLLOWED and may_move(name, arguments) else Effect.NOTHING

    def unread_form(self, refusal: str) -> None:
        """A form bash_syntax keeps a refusal for, whose commands Bash may run where the guard does not read them:
        refused while a guarded hub is in view, and, as a part of the command the guard could not read, wherever the
        text may run git or write a file, since a git call inside may name a hub the guard never sees."""
        self.reading.cannot_read(refusal)
        self.reading.could_not_read(refusal, BASH_SYNTAX_IT)

    def read_words(self, words: Iterable[bash_syntax.Word], directory: Directory) -> list[Word]:
        """Each word's value, None where the text does not settle it, once every substitution in it is read."""
        values = []
        for word in words:
            if word.refusal:
                # A form bash_syntax does not read, as Bash 5.3's `${ command; }`: what it runs is not read.
                self.unread_form(word.refusal)
            for text in word.substitutions:
                self.nested().read_text(text, directory)
            values.append(self.word_value(word))
        return values

    def word_value(self, word: bash_syntax.Word) -> Word:
        """The text Bash makes of a word, or None where only running settles it: an expansion, a glob, or a brace
        expansion, each read in the word whole (bash_syntax.expands_to_words), so one a quoted part splits, as
        `{"/tmp",}`, is one too."""
        if bash_syntax.expands_to_words(word):
            return None
        pieces: list[str] = []
        for part in word.parts:
            if part.kind == "text":
                pieces.append(part.text)
            elif part.kind == "home" and self.start.home is not None:
                pieces.append(str(self.start.home))
            else:
                return None
        return "".join(pieces)

    def read_redirects(self, redirects: list[bash_syntax.Redirect], directory: Directory) -> None:
        for redirect in redirects:
            here = redirect.here
            if here is not None:
                if here.bare_case or here.holds_bare_case:
                    self.reading.cannot_read(BARE_CASE)
                if here.refusal:
                    # A form bash_syntax does not read in the body, as Bash 5.3's `${ command; }`, which Bash runs as it
                    # expands the body.
                    self.unread_form(here.refusal)
                elif here.unclosed:
                    # Bash runs nothing of an expansion the body never closes, so this stays a note.
                    self.reading.cannot_read(UNCLOSED_BODY)
                for text in here.substitutions:
                    self.nested().read_text(text, directory)
                continue
            if redirect.target is None:
                continue
            value = self.read_words([redirect.target], directory)[0]
            if redirect.operator in {"<", "<<<"} or (
                redirect.operator in {"<&", ">&"} and value is not None and DESCRIPTOR_TARGET.fullmatch(value)
            ):
                continue
            if value is None:
                value, pattern = self.written_value(redirect.target)
                read_written(value, directory, self.reading, pattern)
            else:
                read_written(value, directory, self.reading)

    def written_value(self, word: bash_syntax.Word) -> tuple[Word, Matches | None]:
        """A redirection's target, with where its matches lie when it is a pattern: the text the word makes but for the
        system's temporary folder, named by a variable TEMPORARY_VARIABLES lists that the environment holds; for a word
        Bash expands, by a glob or a brace expansion read in the word whole (bash_syntax.expansion_start), the folder
        its matches lie in or below (pattern_match); (None, None) where the text does not settle it."""
        start = bash_syntax.expansion_start(word)
        pieces: list[str] = []
        for index, part in enumerate(word.parts):
            if start is not None and index == start[0]:
                head = "".join(pieces) + part.text[: start[1]]
                tail = bash_syntax.Word("", (bash_syntax.Part("text", part.text[start[1] :]), *word.parts[index + 1 :]))
                return pattern_match(head, tail, None if self.start.home is None else str(self.start.home))
            if part.kind == "text":
                pieces.append(part.text)
            elif part.kind == "home" and self.start.home is not None:
                pieces.append(str(self.start.home))
            elif (
                part.kind == "parameter"
                and part.text in TEMPORARY_VARIABLES
                and self.reading.environment.get(part.text)
            ):
                pieces.append(self.reading.environment[part.text])
            else:
                return None, None
        return "".join(pieces), None

    def read_simple(self, node: bash_syntax.Simple, directory: Directory) -> Outcome:
        words = node.words
        values = self.read_words(words, directory)
        self.read_redirects(node.redirects, directory)
        index = command_start(words)
        if index == len(words):
            # An assignment to DIRSTACK, or to one of its elements, changes the stack a later popd reads.
            return certain(stack_unknown(directory) if assigns_dirstack(words) else directory)
        prefixes: list[tuple[str, Word]] = []
        for word in words[:index]:
            assignment = word.assignment
            if assignment is None:
                continue
            # An array's value, NAME=( ), or an element's, NAME[i]=, is one the text does not settle, which may still
            # reach git's environment under NAME, so it is judged by its name as any assignment before git is.
            whole = not word.array and not assignment.element
            prefixes.append(
                (assignment.name, self.word_value(bash_syntax.Word("", assignment.value)) if whole else None)
            )
        return self.read_command_words(values[index:], directory, prefixes)

    def read_git_prefixes(self, prefixes: list[tuple[str, Word]]) -> None:
        """The assignments before git, which its environment holds while it runs: one git reads to choose where it
        acts, what configuration it reads, or what program it runs (git_reads) is a part of the git call the guard
        does not settle, but for those GIT_PREFIXES names with a value it allows."""
        for name, value in prefixes:
            if name in GIT_PREFIXES:
                allowed = GIT_PREFIXES[name]
                if value is None or (allowed and value not in allowed):
                    self.reading.cannot_read(f"an assignment before git, {name}, which may change what git runs")
            elif git_reads(name):
                self.reading.cannot_read(
                    f"an assignment before git, {name}, which may change where it acts or what configuration it reads"
                )

    def read_command_words(
        self, values: list[Word], directory: Directory, prefixes: list[tuple[str, Word]] | None = None
    ) -> Outcome:
        """A command's words, its name first, followed by its effect (effect): one that runs code the guard does not
        read leaves the shell where no later command settles it (UNREAD_CODE); a wrapper is read as the command it
        runs; cd, pushd, popd, and dirs are followed; and git and a gh checkout are read as git calls. Any other command
        is a program the guard does not read."""
        name, arguments = values[0], values[1:]
        if name is None or self.effect(values) is Effect.UNREAD:
            return certain(UNREAD_CODE)
        program = command_name(name) or ""
        bare = bare_name(name)
        wrapper = command_wrappers.wrapper_name(program)
        if wrapper in command_wrappers.COMMAND_WRAPPERS and (bare or wrapper not in SHELL_WRAPPERS):
            return self.read_wrapped(wrapper, arguments, directory, prefixes or [])
        if bare and name in FOLLOWED_BUILTINS:
            return self.read_builtin(name, arguments, directory)
        self.read_program(program, arguments, directory, prefixes or [])
        return certain(directory)

    def read_builtin(self, name: str, arguments: list[Word], directory: Directory) -> Outcome:
        """A builtin FOLLOWED_BUILTINS names: cd, pushd, and popd, which move the shell, and dirs, whose -c clears the
        stack popd reads (dirs_stack)."""
        if name in {"cd", "pushd"}:
            return self.read_cd(arguments, directory, push=name == "pushd")
        if name == "dirs":
            return certain(dirs_stack(arguments, directory))
        # popd's +N, -N, and -n leave where it goes, or which entry it drops, to the stack's numbering.
        return certain(UNKNOWN if arguments else popped(directory))

    def read_program(
        self, program: str, arguments: list[Word], directory: Directory, prefixes: list[tuple[str, Word]]
    ) -> None:
        """A program the command starts: git and a gh checkout read as git calls, and a literal bash -c or pwsh
        -Command script by its shell's reader, in a shell of its own, so what it changes dies with it. A dashed git
        program is read as git with its subcommand (git_words). Any other program is one the guard does not read."""
        handed = git_words(program, arguments)
        if handed is not None:
            self.read_git_prefixes(prefixes)
            read_git(handed, directory.cwd, self.reading)
        elif program == "gh":
            read_gh(arguments, directory, self.reading)
        elif program in command_wrappers.SCRIPT_SHELLS:
            refusal = startup_option_refusal(program, arguments, prefixes)
            if refusal is not None:
                self.unread_form(refusal)
            script = shell_script(arguments)
            if script is not None:
                self.nested().read_text(script, directory)
        elif program in POWERSHELL_PROGRAMS and self.depth < NESTING_LIMIT:
            read_powershell_start(program, arguments, directory.cwd, self.reading, self.depth + 1)
        elif program in POWERSHELL_PROGRAMS:
            self.reading.could_not_read(NESTED_REASON, NESTED_IT)

    def read_wrapped(
        self, wrapper: str, arguments: list[Word], directory: Directory, prefixes: list[tuple[str, Word]]
    ) -> Outcome:
        """A wrapper COMMAND_WRAPPERS names, read as the command it runs, its assignments judged as ones before that
        command; one whose words do not settle its program is not read. Only `command` and `builtin` run their
        command in the shell itself, so only a cd they run moves it."""
        wrapped = wrapped_command(wrapper, arguments)
        if wrapped is None:
            return certain(UNKNOWN if wrapper in SHELL_WRAPPERS else directory)
        if not wrapped.words:
            return certain(directory)
        start = elsewhere(directory) if wrapped.moved else directory
        outcome = self.read_command_words(wrapped.words, start, [*prefixes, *wrapped.assignments])
        return outcome if wrapper in SHELL_WRAPPERS else certain(directory)

    def read_cd(self, arguments: list[Word], directory: Directory, push: bool) -> Outcome:
        """cd or pushd to a directory: a literal one settles where the shell goes; one the text does not settle, cd -,
        a CDPATH search, an option, and pushd's rotations leave it unknown. Given more than one word, a success goes
        where the text does not settle and a failure stays: Bash 4 and later refuse and stay, Bash 3.2 goes to the first
        word, and zsh and ksh, which the guard reads as Bash, replace the first word in the current path with the
        second."""
        if arguments[:1] == ["--"]:
            arguments = arguments[1:]
        elif arguments and arguments[0] is not None and arguments[0].startswith(("-", "+")) and arguments[0] != "-":
            return certain(UNKNOWN)
        stacked = pushed(directory) if push else directory
        # Where the text does not settle the target, a pushd whose cd fails pushes nothing and stays, as Bash's does.
        unsettled = Outcome(elsewhere(stacked), directory) if push else certain(elsewhere(stacked))
        if not arguments:
            if push:
                return Outcome(replace(directory, cwd=None, stack=(None, *directory.stack[1:])), directory)
            if self.start.home is None:
                return unsettled
            return moved_to(directory, self.start.home, stacked)
        if len(arguments) > 1:
            # Bash 4 and later refuse more than one word and stay; Bash 3.2, macOS's /bin/bash, goes to the first word;
            # zsh and ksh go where the second replaces the first in the current path. Each that fails stays.
            return Outcome(elsewhere(stacked), directory)
        target = arguments[0]
        # An empty target is one Bash 5.3 refuses, so its pushd pushes nothing, and Bash 3.2 reads as `.`.
        if target is None or target in {"-", ""}:
            return unsettled
        path = Path(platform_support.from_shell_path(target))
        if not path.is_absolute():
            relative_to_cwd = target.startswith(("./", "../")) or target in {".", ".."}
            if directory.cwd is None or (self.start.cdpath and not relative_to_cwd):
                return unsettled
            path = directory.cwd / path
        return moved_to(directory, path, stacked)


# What dirs reads as a word of its own: an option it takes alone, as Bash reads none bundled, or an entry's number
# well inside the range Bash takes. Bash reads a number word more loosely, as `+-1` or `'+1 '`, and refuses one past
# its range, so any other word that starts with + or - leaves the stack unknown.
DIRS_WORD = re.compile(r"-[clpv]|[+-][0-9]{1,18}")


def dirs_stack(arguments: list[Word], directory: Directory) -> Directory:
    """The stack after a dirs command, which never moves the shell: cleared where an exact -c stands and every word is
    one dirs reads (DIRS_WORD), as Bash clears it then; not settled where a word the text does not settle, `--`, or
    any other word starting with + or - stands among them; and as it was otherwise, where an operand dirs refuses ends
    it unrun, or where no -c stands."""
    if any(
        word is None or word == "--" or (word.startswith(("+", "-")) and not DIRS_WORD.fullmatch(word))
        for word in arguments
    ):
        return stack_unknown(directory)
    if all(DIRS_WORD.fullmatch(word) for word in arguments if word is not None) and "-c" in arguments:
        return Directory(directory.cwd, (), known_below=True)
    return directory


# A word the text does not settle, handed to command_wrappers, which reads words as text: no word Bash makes holds NUL.
UNSETTLED_TEXT = "\0"
# Each wrapper's options that move the command it runs to another directory: env's -C and sudo's -D, and both
# --chdir; the git call such a command makes is placed where the text does not settle.
CHDIR_LETTERS = {"env": "C", "sudo": "D"}
CHDIR_LONG = "--chdir"
# The wrappers that run their command in the shell itself, so a cd there moves it, rather than in a process of their
# own; exec replaces the shell, so nothing after it runs.
SHELL_WRAPPERS = frozenset({"command", "builtin"})


def shell_wrapper(name: str) -> str | None:
    """The wrapper of SHELL_WRAPPERS a command's name runs, by the name read_command_words reads a wrapper by, where
    the name holds no directory; None for any other name."""
    wrapper = command_wrappers.wrapper_name(command_name(name) or "")
    return wrapper if wrapper in SHELL_WRAPPERS and bare_name(name) else None


# The wrappers that add words from their input to the command they run.
INPUT_WRAPPERS = frozenset({"xargs"})


@dataclass(frozen=True)
class Wrapped:
    """The command a wrapper runs (command_wrappers.unwrapped): its words, None for one the text does not settle; the
    assignments the wrapper hands it, as env's NAME=VALUE; and whether the wrapper moves it to another directory."""

    words: list[Word]
    assignments: list[tuple[str, Word]]
    moved: bool


def wrapped_command(wrapper: str, arguments: list[Word]) -> Wrapped | None:
    """The command a wrapper COMMAND_WRAPPERS names runs, read by the shared reader of every wrapper; None where the
    wrapper's words do not settle which program it runs, which is a program the guard does not read. An empty command
    is one that names none, or `command -v`, which only looks one up."""
    handed = [UNSETTLED_TEXT if word is None else word for word in arguments]
    words = command_wrappers.unwrapped([wrapper, *handed])
    if words and (words[0] == UNSETTLED_TEXT or words[0].startswith(command_wrappers.UNREAD_PROGRAM)):
        return None
    consumed = handed[: len(handed) - len(words)]
    assignments: list[tuple[str, Word]] = []
    for word in consumed:
        matched = command_wrappers.ASSIGNMENT.match(word)
        if matched is not None and UNSETTLED_TEXT not in word:
            name = word[: matched.end()].rstrip("+=").partition("[")[0]
            value = None if matched.group(1) else word[matched.end() :]
            assignments.append((name, value))
        elif matched is not None:
            assignments.append((word[: matched.end()].rstrip("+=").partition("[")[0], None))
    letter = CHDIR_LETTERS.get(wrapper)
    moved = any(
        word == CHDIR_LONG
        or word.startswith(f"{CHDIR_LONG}=")
        or (letter is not None and word.startswith("-") and not word.startswith("--") and letter in word[1:])
        for word in consumed
    )
    command = [None if word == UNSETTLED_TEXT else word for word in words]
    if command and wrapper in INPUT_WRAPPERS:
        command.append(None)  # the words its input adds, which the text does not settle
    return Wrapped(command, assignments, moved)


def read_powershell_start(
    program: str,
    arguments: list[Word],
    cwd: Path | None,
    reading: Reading,
    depth: int,
    *,
    stopped: bool = False,
    tail: str | None = None,
) -> None:
    """The script a pwsh or Windows PowerShell start-up runs, read by PowerShell's reader where its text is literal:
    -Command, -CommandWithArgs, and -EncodedCommand by any prefix PowerShell reads as one, past every other start-up
    parameter and its value, as ejryan89-skill-core's powershell_startup.startup_command reads them for every reader
    in the repository, and Windows PowerShell's script given by position. An -EncodedCommand, whose text is Base64,
    runs a script the text does not settle, so it is read as a git call whose subcommand the text does not settle,
    refused while a hub is guarded, and as a part the guard could not read, its script decoded as pwsh decodes it
    (encoded_script) scanned with the command's text and read as a -Command script; a start-up that runs no script the
    words hold, and a script a word the text does not settle holds, are not read.

    A start-up PowerShell hands the text after --% (stopped), whose last word here stands for that text, runs words
    the text does not settle: they are read as a git call whose subcommand it does not settle, where the start-up
    starts, and a script its words before --% give is read as well, a -Command script with the tail pwsh joins to it
    read as an expression the text does not settle (UNSETTLED_TAIL). Where that does not parse, as when the script
    ends inside a quote or a comment the tail closes, it is read again with the tail's literal text, where tail gives
    it, as pwsh joins it."""
    command = startup_command(arguments, positional_command=program == "powershell", positional_file=program == "pwsh")
    if command is None or isinstance(command, UnknownWord):
        if stopped:
            read_git([None], cwd, reading)
        return
    start = startup_directory(program, arguments, command, cwd, reading.environment)
    if command.encoded:
        word = arguments[command.start] if command.start < len(arguments) else None
        decoded = encoded_script(word)
        reading.decoded.append(decoded)
        reading.could_not_read(f"{program} -EncodedCommand runs a script its text spells encoded", ENCODED_IT)
        if decoded is not None:
            read_powershell(decoded, start, reading, depth)
        read_git([None], start, reading)
        return
    script = arguments[command.start : command.start + 1 if command.with_arguments else len(arguments)]
    joined = stopped and not command.with_arguments and script[-1:] == [None]
    if joined:
        script = [*script[:-1], UNSETTLED_TAIL]
    if script and None not in script and script != ["-"]:
        parsed = read_powershell(" ".join(str(word) for word in script), start, reading, depth)
        if joined and not parsed and tail is not None:
            read_powershell(" ".join([*(str(word) for word in script[:-1]), tail]), start, reading, depth)
    if stopped:
        read_git([None], start, reading)


def encoded_script(word: Word) -> str | None:
    """The script an -EncodedCommand's word runs, as pwsh decodes it: Base64, past blanks and line breaks, of UTF-16LE
    text. None where the word is not settled, or is no Base64 or no UTF-16LE text, which pwsh may still decode
    otherwise, so its refusal names it as a script the guard could not decode."""
    if word is None:
        return None
    try:
        return base64.b64decode(word.translate(BASE64_BLANKS), validate=True).decode("utf-16-le")
    except ValueError:
        return None


def startup_directory(
    program: str, arguments: list[Word], command: StartupCommand, cwd: Path | None, environment: Mapping[str, str]
) -> Path | None:
    """Where a start-up's script starts: pwsh runs Set-Location -LiteralPath on the last -WorkingDirectory value it is
    given, in any spelling startup_command reads, from its parent's directory, cwd, before the script, the value's last
    character dropped under -RemoveWorkingDirectoryTrailingCharacter, as pwsh on Windows does; with none, the script
    starts in cwd. A value that is no directory now leaves pwsh in cwd unless an earlier command makes it one, so it
    leaves where the script starts unsettled, as a value the text does not settle does.

    Windows PowerShell has no -WorkingDirectory: it takes the first parameter it does not know as the start of its
    command, so it runs `-wd <dir>` as a command that fails and runs the script's later statements in cwd. A
    `powershell` that is pwsh, as on a host that names pwsh so, starts in the directory instead, so a Windows PowerShell
    start-up's script starts where both readings agree, and is unsettled wherever they differ."""
    if command.working_directory is None:
        return cwd
    value = arguments[command.working_directory]
    if value and command.trims_working_directory:
        value = value[:-1]
    start = location_after(value, Directory(cwd), Directory(cwd), home(environment)).merged().cwd
    return start if program != "powershell" or same_place(start, cwd) else None


def body_option_refusal(node: bash_syntax.Command | bash_syntax.CommandList) -> str | None:
    """Why the text after a call of a function is not read as Bash runs it: the first command of its body, at any
    depth, a function defined in it included, that turns on an option bash_syntax.option_refusal names or defines an
    alias (alias_refusal). A substitution's commands run in a copy of the shell, so an option they turn on or an alias
    they define reaches nothing after it."""
    if isinstance(node, bash_syntax.CommandList):
        commands = (
            command
            for and_or, _ in node.items
            for pipeline in (and_or.first, *(pipeline for _, pipeline in and_or.rest))
            for command in pipeline.commands
        )
        return next((refusal for command in commands if (refusal := body_option_refusal(command))), None)
    if isinstance(node, bash_syntax.FunctionDefinition):
        return body_option_refusal(node.body)
    refusal = bash_syntax.option_refusal(node) or alias_refusal(node)
    if refusal is not None:
        return refusal
    return next((found for body in bash_syntax.command_bodies(node) if (found := body_option_refusal(body))), None)


# Why an alias definition is a part the guard does not read.
ALIAS_DEFINITION = (
    "it defines an alias, which sh, dash, and ksh expand with no option set, and zsh, which runs the Bash tool's "
    "command, in a later eval, so a later word may run a command the guard reads as the name it is"
)


def alias_refusal(command: bash_syntax.Command) -> str | None:
    """Why a simple command that runs the builtin alias, behind builtin or command too, is a part the guard does not
    read: a word it is given holds `=`, so it defines an alias, or is one the text does not settle, which may. None
    for any other command, and for alias given no word, -p, or names alone, which only print. Bash expands no alias
    a script defines unless expand_aliases is on, which bash_syntax.option_refusal refuses, but sh, dash, and ksh
    expand one with no option set, and zsh in an eval after the definition, so the guard, which reads the alias's name
    as the name it is, would not read the command it runs."""
    if not isinstance(command, bash_syntax.Simple):
        return None
    words = list(command.words)
    while words and words[0].assignment is not None:
        words.pop(0)
    words = bash_syntax.builtin_words(words)
    if not words or bash_syntax.settled_text(words[0]) != "alias":
        return None
    texts = [bash_syntax.settled_text(word) for word in words[1:]]
    return ALIAS_DEFINITION if any(text is None or "=" in text for text in texts) else None


# The variables a shell reads at start-up for the options it turns on: SHELLOPTS names set -o options, BASHOPTS shopt's,
# each a colon-separated list.
STARTUP_OPTION_VARIABLES = {"SHELLOPTS": "set -o", "BASHOPTS": "shopt"}


def startup_option_refusal(program: str, arguments: list[Word], prefixes: list[tuple[str, Word]]) -> str | None:
    """Why a shell's start-up turns on an option bash_syntax.OPTIONS_REFUSED names, under which it reads its -c script
    otherwise than the guard does, or leaves its script unsettled: a word the text does not settle where the shell
    reads an option (unsettled_option_word), by its environment (environment_option_refusal), or by its own options
    (argument_option_refusal). None for a shell that runs no -c script, as one given a script file, whose text the
    guard reads none of."""
    if unsettled_option_word(arguments):
        return bash_syntax.unsettled_option(program)
    spelled = [UNSETTLED_TEXT if word is None else word for word in arguments]
    if command_wrappers.shell_script_index(spelled) is None:
        return None
    return environment_option_refusal(prefixes) or argument_option_refusal(program, arguments)


def unsettled_option_word(arguments: list[Word]) -> bool:
    """Whether a word the text does not settle stands where a shell reads an option, with a word after it: it may be
    -c or +c, which Bash reads before or after its other options, or any option, so which word is the -c script, and
    the options it starts with, are not settled. Read as command_wrappers.shell_script_index reads the options, a
    value -o, -O, --rcfile, or --init-file takes being no option, `--` or a lone `-` ending them, and a lone `+` being
    an option word with no letters. A last word is none, since no script follows it: a script file's name, or a -c
    given no script, which Bash refuses."""
    values_next = 0
    for at, word in enumerate(arguments):
        if values_next:
            values_next -= 1
        elif word is None:
            return at + 1 < len(arguments)
        elif word in {"-", "--"} or not word.startswith(("-", "+")):
            return False
        elif word.startswith("--"):
            values_next = int(word in command_wrappers.BASH_LONG_OPTIONS_WITH_VALUE)
        else:
            values_next = sum(letter in command_wrappers.SHELL_ARGUMENT_LETTERS for letter in word[1:])
    return False


def environment_option_refusal(prefixes: list[tuple[str, Word]]) -> str | None:
    """Why the assignments a shell starts with turn on such an option: one bash_syntax.OPTION_VARIABLES names, or a
    SHELLOPTS or BASHOPTS that names such an option or holds a value the text does not settle."""
    for name, value in prefixes:
        if name in bash_syntax.OPTION_VARIABLES:
            return f"it assigns {name}, which {bash_syntax.OPTION_VARIABLES[name]}"
        if name in STARTUP_OPTION_VARIABLES:
            if value is None:
                return f"it assigns {name} a value the text does not settle, which may turn on an option"
            for option in value.split(":"):
                refused = bash_syntax.refused_option(f"{STARTUP_OPTION_VARIABLES[name]} {option}")
                if refused is not None:
                    return f"it assigns {name}, which {refused.removeprefix('it ')}"
    return None


def argument_option_refusal(program: str, arguments: list[Word]) -> str | None:
    """Why a shell's own options turn on such an option, read as command_wrappers.shell_script_index reads them, one
    value for each -o and -O a bundle such as -oO holds: -O and -o with the option's name, a letter set takes for one
    (bash_syntax.SET_LETTERS), -i, which makes the shell interactive, so it expands aliases as -O expand_aliases does,
    each within a bundle too, and --posix; or a name the text does not settle after -O or -o. None for any other start,
    an option turned off by +O, +o, or a + letter included; a word the text does not settle where an option stands is
    startup_option_refusal's to judge first (unsettled_option_word)."""
    named: list[tuple[str, bool]] = []  # The -O or -o letters whose names come next, each turning the option on.
    for word in arguments:
        if named:
            letter, on = named.pop(0)
            if not letter:
                continue  # A long option's value, as --rcfile's file.
            if word is None:
                return bash_syntax.unsettled_option(program)
            refused = bash_syntax.refused_option(f"shopt {word}" if letter == "O" else f"set -o {word}")
            if on and refused is not None:
                return refused
        elif word is None or word in {"-", "--"} or not word.startswith(("-", "+")):
            return None
        elif word == "--posix":
            return bash_syntax.refused_option("set -o posix")
        elif word.startswith("--"):
            named += [("", False)] if word in command_wrappers.BASH_LONG_OPTIONS_WITH_VALUE else []
        else:
            on = word[0] == "-"
            named += [(letter, on) for letter in word[1:] if letter in command_wrappers.SHELL_ARGUMENT_LETTERS]
            refused_letter = next((letter for letter in word[1:] if letter in bash_syntax.SET_LETTERS), None)
            if on and refused_letter is not None:
                return bash_syntax.refused_option(f"set -o {bash_syntax.SET_LETTERS[refused_letter]}")
            if on and "i" in word[1:]:
                # An interactive shell expands aliases, as -O expand_aliases does, and reads its start-up file.
                return bash_syntax.refused_option("shopt expand_aliases")
    return None


def shell_script(arguments: list[Word]) -> str | None:
    """The literal script a shell's -c runs (command_wrappers.shell_script_index); None for a shell started without
    one, or one whose script or options the text does not settle."""
    if None in arguments[:1] or any(word is None for word in arguments if word is not None and word.startswith("-")):
        return None
    index = command_wrappers.shell_script_index([UNSETTLED_TEXT if word is None else word for word in arguments])
    if index is None or any(word is None for word in arguments[:index]):
        return None
    return arguments[index]


REDIRECTION = "The command redirects its output into"


def read_written(value: Word, directory: Directory, reading: Reading, pattern: Matches | None = None) -> None:
    """A file a redirection writes: one the text places in a guarded hub is refused, as a file tool's edit is
    (Judge.write_refusal); one whose path or directory the text does not settle is noted and allowed. For a pattern,
    value is the folder its matches lie in or below, as pattern says (pattern_match)."""
    if value is None:
        reading.notes.append("a redirection writes a file the text does not settle")
        return
    if value in DEVICE_FILES:
        return
    path = Path(platform_support.from_shell_path(value))
    if not path.is_absolute() and directory.cwd is None:
        reading.notes.append(f"a redirection writes {value} in a directory the text does not settle")
    else:
        written = path if path.is_absolute() else (directory.cwd or Path()) / path
        reading.writes.append(Write(written, REDIRECTION, pattern))


def pattern_folder(prefix: str) -> str:
    """The folder before a pattern's first glob or brace expansion, given the text before it: that text up to its last
    separator, which no expansion reaches back past, or `.`, the directory the command runs in, where it holds none.
    Its matches lie in it or below it, or, where a name may be `..`, anywhere below its root (pattern_match)."""
    cut = max(prefix.rfind("/"), prefix.rfind("\\"))
    return "." if cut < 0 else prefix[: cut + 1]


# The characters that make a PowerShell redirection's target a wildcard path, which its file is resolved from, as
# Out-File's -FilePath is: a backquote before one escapes it, which the guard reads as a wildcard still.
POWERSHELL_WILDCARDS = frozenset("*?[")


def powershell_pattern(value: str) -> tuple[str, Matches] | None:
    """A PowerShell redirection target's folder and where its matches lie, when it holds a wildcard: the folder before
    the first (pattern_folder), the matches in it when no separator follows, and below it otherwise. None for a target
    with none, which names its file."""
    index = next((at for at, character in enumerate(value) if character in POWERSHELL_WILDCARDS), None)
    if index is None:
        return None
    below = any(separator in value[index:] for separator in "/\\")
    return pattern_folder(value[:index]), Matches.BELOW if below else Matches.IN_FOLDER


class Matches(enum.Enum):
    """Where the files a redirection's pattern matches lie against its folder (pattern_folder): in it, as `*.txt`'s
    do, or perhaps in a folder below it, as `*/x`'s do, which may be a guarded hub the folder holds."""

    IN_FOLDER = "in"
    BELOW = "below"


def pattern_match(head: str, tail: bash_syntax.Word, home: str | None) -> tuple[str, Matches]:
    """A redirection pattern's folder and where its matches lie, given the text before its first glob or brace
    expansion, the parts from it on, and the home folder: the folder before the expansion (pattern_folder), the
    matches in it when no separator follows, and below it otherwise; or, when a name before the last may be `..`
    (may_climb), the root of the folder's drive, below which a match may lie anywhere; or, when a brace at the word's
    start holds an alternative that starts a path of its own, the root that path lies on (alternative_root)."""
    folder = pattern_folder(head)
    stem = head if folder == "." else head[len(folder) :]
    if any(part.kind != "text" for part in tail.parts):
        # An expansion after the pattern's start may hold `../` or any other names.
        return pattern_root(folder), Matches.BELOW
    root = alternative_root(tail, home) if head == "" else None
    if root is not None:
        return root, Matches.BELOW
    names = re.split(r"[/\\]", stem + "".join(part.text for part in tail.parts))
    if any(map(may_climb, names[:-1])):
        return pattern_root(folder), Matches.BELOW
    return folder, Matches.BELOW if len(names) > 1 else Matches.IN_FOLDER


def alternative_root(tail: bash_syntax.Word, home: str | None) -> str | None:
    """The root a brace alternative at a word's start may name a path on, given the word's parts from its first
    expansion on, all text: Bash expands a brace to each alternative, joined to the text after the brace, and then a
    `~` that starts a word, so an alternative after an unquoted `{` or `,` whose first two characters, quoted or not,
    read on past its brace (BraceWord.starts), start with a separator lies below the root of the path it starts, read
    to its third character, which holds a Git Bash drive's `/d/`, or, where two separators start it, to its fourth
    separator, which ends a `//<server>/<share>/` root, as a plain target's path names it (a Git Bash drive's, a
    share's, or the drive the command runs on), a `~` below the home folder's, and a drive below that drive's root;
    None where no alternative starts a path. A `{` or `,` that starts no alternative, one after other text, is taken
    as one, which only refuses more. Of several such alternatives, the first decides the root, and of an alternative's
    several starts, the first in order. Where an alternative's paths lie on several roots, or the brace expansions
    make more starts, or cost more work, than is read (BraceWord.starts), each of which only a target making several
    words reaches, the match is judged below the root of the drive the command runs on, as an
    expansion that may hold any names is (pattern_match): Git Bash, the shell on Windows, refuses such a target as an
    ambiguous redirection, and zsh, which writes each of its words, runs elsewhere, where that root is `/`, below
    which every path lies."""
    word = BraceWord(tuple((character, part.quoted) for part in tail.parts for character in part.text))
    try:
        for position, stack in word.alternatives():
            firsts = sorted(word.starts(position, stack, 2, 0))
            for following in firsts:
                if following[:1] in SEPARATORS:
                    share = any(len(each) == 2 and set(each) <= SEPARATORS for each in firsts)
                    paths = word.starts(position, stack, ROOT_READ if share else DRIVE_READ, ROOT_SEPARATORS)
                    roots = {pattern_root(path) for path in paths if path[:1] in SEPARATORS}
                    return roots.pop() if len(roots) == 1 else pattern_root(".")
                if following[:1] == "~":
                    return pattern_root(home or ".")
                if DRIVE_LETTER.fullmatch(following):
                    return pattern_root(f"{following}/")
    except TooManyWords:
        return pattern_root(".")
    return None


# A brace's sequence expression, `{a..e}` or `{1..9..2}`, which Bash expands to each letter, by its character code, or
# each number from the first to the last; Bash 5 also reads a step signed `+`, which Bash 3.2 reads as no sequence.
SEQUENCE = re.compile(r"([A-Za-z])\.\.([A-Za-z])(?:\.\.[-+]?\d+)?|(-?\d+)\.\.(-?\d+)(?:\.\.[-+]?\d+)?")

# The separators a path's text may spell, and how much of an alternative starting with one is read for the root of
# the path it starts: its first three characters, which hold a Git Bash drive's `/d/`, or, where it starts with two
# separators, up to its fourth separator, which ends a `//<server>/<share>/` root, or at most so many characters, past
# which a longer name is read as cut.
SEPARATORS = frozenset({"/", "\\"})
DRIVE_READ = 3
ROOT_SEPARATORS = 4
ROOT_READ = 1024
# How many starts a word's brace expansions may make before its match is judged below the root of the drive the
# command runs on (alternative_root).
WORDS_READ = 4096
# How much work BraceWord does for each character of the word, all of it charged to one budget (BraceWord.charge):
# a step from each point it reads and to each point it goes on to, and each character it joins to a start or spells.
# A word that makes one word costs a few for each character, and only braces making many words cost more.
WORK_READ = 32


@dataclass(frozen=True)
class BraceExpansion:
    """A brace expansion of a word: the index of its `}`, of each `,` that separates its alternatives, and a sequence
    expression's items, None for alternatives."""

    close: int
    commas: tuple[int, ...]
    items: tuple[str, ...] | None


def brace_expansions(characters: tuple[tuple[str, bool], ...]) -> dict[int, BraceExpansion]:
    """Each brace expansion of a word's characters, with whether each is quoted, by the index of its `{`: an unquoted
    `{` and the unquoted `}` that closes it, nested braces paired inside, holding an unquoted `,` outside every brace
    it holds or, unquoted, nothing but a sequence expression. A number's items are its first and last, whose first
    characters, a digit or `-`, are all any of them may start with."""
    opened: list[int] = []
    pairs: dict[int, int] = {}
    for index, (character, quoted) in enumerate(characters):
        if not quoted and character == "{":
            opened.append(index)
        elif not quoted and character == "}" and opened:
            pairs[opened.pop()] = index
    found: dict[int, BraceExpansion] = {}
    for start, close in pairs.items():
        commas: list[int] = []
        nested = False
        index = start + 1
        while index < close:
            character, quoted = characters[index]
            if not quoted and index in pairs:
                index = pairs[index]
                nested = True
            elif not quoted and character == ",":
                commas.append(index)
            index += 1
        if commas:
            found[start] = BraceExpansion(close, tuple(commas), None)
            continue
        # A sequence expression holds no brace, so a pair holding one is read as empty, which none is, and each
        # character of the word is read for one at most once.
        inner = () if nested else characters[start + 1 : close]
        sequence = (
            None if any(quoted for _, quoted in inner) else SEQUENCE.fullmatch("".join(each for each, _ in inner))
        )
        if sequence is not None and sequence[1]:
            first, last = sorted((ord(sequence[1]), ord(sequence[2])))
            found[start] = BraceExpansion(close, (), tuple(map(chr, range(first, last + 1))))
        elif sequence is not None:
            found[start] = BraceExpansion(close, (), (sequence[3], sequence[4]))
    return found


class TooManyWords(Exception):
    """A word's brace expansions make more than WORDS_READ starts, or cost BraceWord more work than it does."""


class BraceWord:
    """A word's characters, each with whether it is quoted, and its brace expansions (brace_expansions), read for the
    start of each word Bash may make from them (starts). A point of the word lies inside a stack of brace expansions,
    numbered once each: 0 is none, and any other names its innermost expansion's `{` (inner) and the stack around it
    (outer), so a point is held in the same small space however deep its braces nest. A start is held as a number,
    its first character and the number of the start after it (joined), so a point holds a number for each of its
    starts however long they run."""

    def __init__(self, characters: tuple[tuple[str, bool], ...]) -> None:
        self.characters = characters
        self.found = brace_expansions(characters)
        self.inner = [-1]
        self.outer = [0]
        self.stacks: dict[tuple[int, int], int] = {}
        self.read: dict[tuple[int, int, int, int, int], frozenset[int]] = {}
        # Each start's first character's code and the number of the start after it, by its number, in flat arrays so a
        # start costs a few bytes: 0 is the empty start. Two starts of the same text may hold two numbers, which only
        # makes more starts, and a root is read from each start's text.
        self.firsts = array.array("L", [0])
        self.rests = array.array("Q", [0])
        # The `{` of the expansion whose alternative each comma and `}` ends, so a point finds its end at once.
        self.ends = {end: start for start, brace in self.found.items() for end in (*brace.commas, brace.close)}
        # The work done, and the most that is done, in proportion to the word's length (charge).
        self.work = 0
        self.most = WORK_READ * (len(characters) + 1)

    def charge(self, work: int) -> None:
        """Charge work to the read's budget; raises TooManyWords once the work done passes WORK_READ for each character
        of the word, whatever shape of braces made it."""
        self.work += work
        if self.work > self.most:
            raise TooManyWords(f"a brace expansion costs more than {WORK_READ} steps for each character to read")

    def joined(self, text: str, rest: int) -> int:
        """The number of the start that is text followed by the start numbered rest."""
        self.charge(1 + len(text))
        for character in reversed(text):
            self.firsts.append(ord(character))
            self.rests.append(rest)
            rest = len(self.rests) - 1
        return rest

    def spelled(self, number: int) -> str:
        """The text of the start numbered number, each character charged as it is read, so no spelling outruns the
        read's budget."""
        self.charge(1)
        characters = []
        while number:
            self.charge(1)
            characters.append(chr(self.firsts[number]))
            number = self.rests[number]
        return "".join(characters)

    def inside(self, outer: int, start: int) -> int:
        """The number of the stack holding the expansion whose `{` is at start inside the stack outer."""
        number = self.stacks.setdefault((outer, start), len(self.inner))
        if number == len(self.inner):
            self.inner.append(start)
            self.outer.append(outer)
        return number

    def alternatives(self) -> Iterator[tuple[int, int]]:
        """Each point after an unquoted `{` or `,` an alternative may start at, in order, with its stack: a brace
        expansion's `{` is read from itself, so its sequence's items are read as its alternatives are."""
        stack = 0
        for index, (character, quoted) in enumerate(self.characters):
            while stack and self.found[self.inner[stack]].close < index:
                stack = self.outer[stack]
            if not quoted and character in "{,":
                # No expansion closes at a `{` or a `,`, so the point after one lies inside the stack it does.
                yield (index if character == "{" and index in self.found else index + 1), stack
            if index in self.found:
                stack = self.inside(stack, index)

    def steps(self, point: tuple[int, int, int, int, int]) -> list[tuple[str, tuple[int, int, int, int, int]]] | None:
        """The text a point's starts begin with and the point each goes on from; None where a start ends there."""
        index, stack, need, left, separators = point
        if need == 0 or (separators and left == 0) or index == len(self.characters):
            return None
        character, quoted = self.characters[index]
        brace = None if quoted else self.found.get(index)
        if brace is not None and brace.items is not None:
            return [
                (
                    item[:need],
                    (brace.close + 1, stack, need - len(item[:need]), left - (item in SEPARATORS), separators),
                )
                for item in brace.items
            ]
        if brace is not None:
            inside = self.inside(stack, index)
            return [("", (each + 1, inside, need, left, separators)) for each in (index, *brace.commas)]
        if stack and not quoted and self.ends.get(index) == self.inner[stack]:
            return [("", (self.found[self.inner[stack]].close + 1, self.outer[stack], need, left, separators))]
        return [(character, (index + 1, stack, need - 1, left - (character in SEPARATORS), separators))]

    def starts(self, index: int, stack: int, length: int, separators: int) -> frozenset[str]:
        """The start of each word Bash may make, read from index inside stack: its first length characters, or fewer
        where the word ends or, when separators is not 0, where so many separators are read. An alternative ends at its
        brace's `,` or `}`, past which the text after the brace follows, and a brace expansion read on the way gives
        each of its alternatives or items. Each point is read once, without recursion, so a brace nested however deep
        is read; raises TooManyWords where a point's starts number more than WORDS_READ, or the work of every step,
        join, and spelling, charged to one budget, passes WORK_READ for each character of the word (charge), as only
        braces making many words need."""
        wanted = (index, stack, length, separators, separators)
        # Every point a point goes on from lies further along the word, so each is read before the one it completes.
        pending = [wanted]
        while pending:
            point = pending[-1]
            if point in self.read:
                pending.pop()
                continue
            following = self.steps(point)
            self.charge(1 + sum(1 + len(each) for each, _ in following or ()))
            unread = [each for _, each in following or () if each not in self.read]
            if unread:
                pending.extend(unread)
                continue
            words = frozenset(self.joined(text, rest) for text, each in following or () for rest in self.read[each])
            if len(words) > WORDS_READ:
                raise TooManyWords(f"a brace expansion makes more than {WORDS_READ} words")
            self.read[point] = words if following is not None else frozenset({0})
            pending.pop()
        return frozenset(self.spelled(each) for each in self.read[wanted])


def may_climb(name: str) -> bool:
    """Whether a name of a redirection pattern, quotes removed, may be `..`, which climbs out of the folder before it:
    one holding `..`; one starting with the `.` Bash's glob matches only as itself and a wildcard or a bracket next,
    as Bash 3.2 matches `.*`, `.?`, `.[^x]`, and `.[[:punct:]]` to `..`, whatever the bracket holds; and one holding a
    brace and a `.`, of which a brace expansion may make `..`. A quoted wildcard is taken as one, which only refuses
    more."""
    dotted = name[:1] == "." and name[1:2] in {"*", "?", "["}
    return ".." in name or dotted or ("{" in name and "." in name)


def pattern_root(folder: str) -> str:
    """The root of the drive a pattern's folder lies on, `/` where the folder is relative, which a Windows path joined
    to the directory the command runs in reads as that directory's drive."""
    return Path(platform_support.from_shell_path(folder)).anchor or "/"


def powershell_command(name: str) -> bool:
    """Whether PowerShell may find a name among its own commands before it looks for a program: an alias, a function it
    defines itself, or any name holding a hyphen and no directory, as a cmdlet's or a function's verb-noun name does.
    A module PowerShell loads on demand may define a function by such a name whatever its verb, as Windows' own
    BitLocker, DeliveryOptimization, and EventTracing modules define Backup-, Delete-, and Flush- ones, and which
    modules a machine holds the text does not show. A program's name written with the extension Windows lets a caller
    add (platform_support.program_name), as dotnet-format.exe, or as a path names the program alone, unless the path
    is a single part before a backslash, which pwsh may take as a module by its name (qualified_name)."""
    lowered = name.lower()
    with_extension = platform_support.program_name(lowered) != lowered
    bare = "-" in lowered and "/" not in lowered and "\\" not in lowered and not with_extension
    own = lowered in POWERSHELL_ALIASES or lowered in POWERSHELL_FUNCTIONS or bare
    return own or qualified_name(name) is not None


def qualified_name(name: str) -> tuple[str, str] | None:
    """The module and the command a module-qualified PowerShell name may name, lower-cased, as
    Microsoft.PowerShell.Management\\Set-Location names Set-Location of that module: a name PowerShell keeps for its own
    commands (powershell_command) after the last backslash, and everything before it the module. PowerShell takes a
    module there by its name, by none, as in \\Set-Location, or by its path, a folder, a .psd1, or a .psm1, as in
    ./Place.psm1\\Enter-Place, and runs that module's command; which a path or a drive names, on Windows as elsewhere,
    the text does not settle, so every such module part is one, never matching the module that defines a cmdlet. A
    module by its path (module_path) or by its name (module_name) runs the command it exports by whatever name, git's
    and a hyphen-free function's included, as Fn3\\goplace3 runs goplace3 of the module Fn3 on PSModulePath. Any other
    name is None: one with no backslash, one whose last part is a program's name after a path of backslashes, as
    C:\\tools\\git, and . or .. before a single backslash, as .\\Set-Location, a file pwsh runs as a program."""
    lowered = name.lower()
    module, separator, command = lowered.rpartition("\\")
    if not separator:
        return None
    if module_path(module) or (module_name(module) and "/" not in command):
        return module, command
    if "/" in command or module in {".", ".."} or not powershell_command(command):
        return None
    return module, command


def module_name(module: str) -> bool:
    """Whether the part of a name before its last backslash names a module by its name, which pwsh looks for on
    PSModulePath and loads on demand: a single part holding no separator, no drive's colon, and none of `~`, `.`, or
    `..`, each of which names a folder by its path, as C:\\goplace does, which the text cannot tell from a program's."""
    return bool(module) and not any(mark in module for mark in "\\/:") and module not in {"~", ".", ".."}


def module_path(module: str) -> bool:
    """Whether the part of a name before its last backslash names a module by its path: one holding /, which no
    program's path written with backslashes does, or whose last part is a module file, a .psm1 or a .psd1, by any
    separator. A module folder by a path of backslashes alone the text cannot tell from a program's folder."""
    return "/" in module or module.rpartition("\\")[2].endswith((".psm1", ".psd1"))


def reads_native_words(program: str, wrapper: str) -> bool:
    """Whether the guard reads a native program's words for a git call: git's own, a dashed git program's (git_words),
    gh's, a wrapper's of command_wrappers.COMMAND_WRAPPERS, a shell's that runs a script, or a PowerShell start-up's."""
    return (
        git_words(program, []) is not None
        or program == "gh"
        or wrapper in command_wrappers.COMMAND_WRAPPERS
        or program in command_wrappers.SCRIPT_SHELLS
        or program in POWERSHELL_PROGRAMS
    )


def dashed_git(name: str) -> bool:
    """Whether a PowerShell command's name is a dashed git program's (git_words): it holds a hyphen, so pwsh may find a
    function by it first, and where it finds none it runs the program."""
    return git_words(command_name(name) or "", []) is not None


def runs_as_program(name: str) -> bool:
    """Whether a PowerShell command's name may run a program whose git call the guard reads: one PowerShell keeps for
    none of its own commands, a module's command by a name that may also be a program (also_a_program), or a dashed
    git program's (dashed_git). read_git_only asks it of a command in a tree the reader does not follow, and
    read_command's unread branch asks the last two of a name PowerShell keeps."""
    return not powershell_command(name) or also_a_program(name) or dashed_git(name)


def also_a_program(name: str) -> bool:
    """Whether a name of a module by its path or by its name, which PowerShell may run as that module's command, may
    also be a program, its last part a name PowerShell keeps for none of its own commands, as
    C:/Program Files/Git/cmd\\git.exe is on Windows and Fn3\\git is in a folder Fn3 where no module Fn3 is found: its
    git call is read as well, and the location is left where the text does not settle."""
    qualified = qualified_name(name)
    return qualified is not None and not powershell_command(qualified[1])


def powershell_cmdlet(name: str) -> str | None:
    """The cmdlet POWERSHELL_COMMANDS holds that a command's name runs: by its own name or an alias, or qualified by
    the module that defines it (POWERSHELL_MODULES). A name qualified any other way, by another module, by none, or
    naming an alias, runs a command the guard does not read, or none, and is None, as a name the table does not hold
    is."""
    qualified = qualified_name(name)
    if qualified is None:
        return POWERSHELL_COMMANDS.get(name.lower())
    module, command = qualified
    cmdlet = POWERSHELL_COMMANDS.get(command)
    return cmdlet if cmdlet == command and POWERSHELL_MODULES.get(cmdlet) == module else None


def powershell_runs_itself(name: str) -> bool:
    """Whether PowerShell runs a command's name as its own: a script file, which runs in the session, or a name it
    finds among its own commands first (powershell_command); any other name is a program's."""
    return name.lower().endswith(POWERSHELL_SCRIPT) or powershell_command(name)


def read_gh(arguments: list[Word], directory: Directory, reading: Reading) -> None:
    """gh, which runs git itself to check a branch out for the subcommands GH_CHECKOUTS names, in the checkout it runs
    in: read as a git call there. Its words are read up to its subcommand, past each flag GH_VALUED_FLAGS names with
    its value; a gh call whose subcommand the text does not settle, or that holds another flag before it, which cobra
    may read as taking the next word, as `gh pr -b x checkout 12` does, is a program the guard does not read."""
    named: list[Word] = []
    words = iter(arguments)
    for word in words:
        if len(named) == 2:
            break
        if word in GH_VALUED_FLAGS:
            next(words, None)
        elif word is None or not word.startswith("-"):
            named.append(word)
        elif not gh_flag_with_value(word):
            return
    if None not in named and tuple(named) in GH_CHECKOUTS:
        # gh runs git in its own directory with the environment it was given, so the inherited variables place it.
        values = git_variables(inherited_variables(reading.environment), reading.notes)
        place = GitOptions.initial(directory.cwd, values, opaque=False).place()
        reading.calls.append(GitCall(place, " ".join(str(word) for word in named), [], program="gh"))


def gh_flag_with_value(word: str) -> bool:
    """Whether a flag word of gh carries its value as one of GH_VALUED_FLAGS does: after = for a long one, or
    attached to -R."""
    name, equals, _ = word.partition("=")
    return (bool(equals) and name in GH_VALUED_FLAGS) or (word.startswith("-R") and len(word) > 2)


# A redirection's target that names a descriptor to duplicate or close, as in 2>&1 or >&-.
DESCRIPTOR_TARGET = re.compile(r"[0-9]+-?|-")


def read_bash(command: str, cwd: Path | None, reading: Reading, depth: int = 0) -> None:
    """Reads a Bash command started in cwd with the environment the hook was given: as Bash 4 and later read it, and,
    where it holds a case pattern those and Bash 3.2 read apart (BARE_CASE), as Bash 3.2 reads it too, so the git
    calls and places of both readings are judged."""
    start = bash_start(reading)
    BashReader(reading, depth, start).read_text(command, Directory(cwd))
    if BARE_CASE in reading.unread:
        BashReader(reading, depth, start, bash_3_2=True).read_text(command, Directory(cwd))


# ---------------------------------------------------------------------------------------------------------------
# The PowerShell reader


@functools.cache
def powershell_reader() -> str:
    """The reader as pwsh is handed it on its command line: without its comment lines, which run nothing and would
    otherwise bring it past the 32767 characters a command line Windows starts may hold. The reader holds no
    here-string, so no line of a string begins with #. Its lines break where PowerShell breaks them, at CR, LF, and
    CRLF alone (text_lines), and a comment line is one whose # follows only the spaces and tabs COMMENT_INDENT names:
    a line whose # follows a form feed, a file separator, or another character str.lstrip skips is kept, and so is
    one str.splitlines would end there, since keeping a comment costs only its length and dropping a line that is not
    one changes what the reader runs."""
    lines = text_lines(POWERSHELL_READER.read_text(encoding="utf-8"))
    return "\n".join(line for line in lines if not line.lstrip(COMMENT_INDENT).startswith("#"))


def powershell_events(command: str, reading: Reading) -> dict[str, Any] | None:
    """What PowerShell's own parser makes of one command, or None, with a note saying why, when it could not be read,
    which leaves a command the guard does not read.

    pwsh starts with -Command rather than -File, so no execution policy applies, and not with -EncodedCommand,
    which endpoint protection treats as a sign of malware. The command travels base64-encoded on stdin, past any
    console code page.
    """
    pwsh = platform_support.find_pwsh(reading.environment.get("PATH", ""))
    if pwsh is None:
        reading.could_not_read("could not find pwsh to read a PowerShell command", PWSH_MISSING_IT)
        return None
    try:
        # A command holding a lone surrogate has no JSON form, which json_writer refuses here.
        payload = json_writer.dumps({"command": command})
        # run_bounded takes git's repository-selecting variables out of the hook's environment, and the tree ends
        # every process pwsh starts once it has finished or been killed.
        result = run_bounded(
            [pwsh, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", powershell_reader()],
            process_seconds(min(reading.time_left(), READING_SECONDS)),
            input_bytes=base64.b64encode(payload.encode("utf-8")),
            env=reading.environment,
            output_limit=POWERSHELL_OUTPUT_LIMIT,
            tree=process_tree(hidden_window=True),
        )
    except subprocess.TimeoutExpired:
        reading.could_not_read(
            f"pwsh did not read the command in what was left of the guard's {READING_SECONDS} seconds",
            PWSH_UNFINISHED_IT,
        )
        return None
    except OSError as exc:
        reading.could_not_read(f"could not start pwsh ({exc})", PWSH_MISSING_IT)
        return None
    except json_writer.JsonWriteRefused as exc:
        reading.could_not_read(f"could not hand pwsh the command ({exc})", REWRITE_IT)
        return None
    try:
        output = json_reader.loads(result.stdout.decode("utf-8", "replace"))
    except ValueError:
        # Output cut at POWERSHELL_OUTPUT_LIMIT is not JSON either.
        reason = reason_line(result.stderr.decode("utf-8", "replace")) or f"exit code {result.returncode}"
        reading.could_not_read(f"pwsh could not read the command ({reason})", PWSH_UNFINISHED_IT)
        return None
    if not isinstance(output, dict):
        reading.could_not_read("pwsh answered with something other than the reader's object", PWSH_UNFINISHED_IT)
        return None
    if "error" in output:
        # PowerShell parses a whole script before it runs any of it, so a command that does not parse runs
        # nothing; a Bash command's lines before a syntax error do run.
        reading.notes.append(f"PowerShell would not parse the command, so none of it runs ({output['error']})")
        return None
    return output


def read_powershell(command: str, cwd: Path | None, reading: Reading, depth: int = 0) -> bool:
    """Reads a PowerShell command through PowerShell's own parser, statement by statement as Bash's commands are,
    where every node of its tree is one POWERSHELL_UNDERSTOOD names in a form it follows (read_forms). Where any other
    stands in it, only its git calls and its redirections are read, each placed where the text does not settle once
    any command in it may move the location. Whether pwsh gave the command's tree is returned: False where it did not
    parse, or pwsh could not read it (powershell_events)."""
    output = powershell_events(command, reading)
    if output is None:
        return False
    read_powershell_tree(output, cwd, reading, depth)
    return True


def read_powershell_tree(output: dict[str, Any], cwd: Path | None, reading: Reading, depth: int) -> None:
    """The commands of the tree pwsh gave for a command, read as read_powershell says."""
    nodes, statements, commands = output.get("nodes"), output.get("statements"), output.get("commands")
    if not isinstance(nodes, list) or not isinstance(commands, list):
        reading.could_not_read("pwsh answered without the nodes and commands the reader lists", PWSH_UNFINISHED_IT)
        return
    reader = PowerShellReader(reading, commands, depth)
    followed = all(node in POWERSHELL_UNDERSTOOD for node in nodes) and not reader.read_forms(output)
    if followed and isinstance(statements, list) and not reader.reaches_every_command(statements):
        # A command no statement lists would go unread, as a chain inside an expression once did, and one a statement
        # does not place beside its pipeline would be read from where it does not run, so the tree is read as one the
        # reader does not follow: a part of the command the guard could not read, refused where the text may run git
        # or write a file, whether or not a guarded hub is in view.
        reading.could_not_read(
            "the reader's statements do not list every PowerShell command where it runs", PWSH_UNFINISHED_IT
        )
        followed = False
    if not followed or not isinstance(statements, list):
        moves = any(reader.effect(command) is not Effect.NOTHING for command in commands)
        for command in commands:
            reader.read_git_only(command, Directory(None if moves else cwd))
        return
    directory = Directory(cwd)
    for statement in statements:
        directory = reader.read_statement(statement, directory)
    if reader.redirections_read < output.get("fileRedirections", 0):
        # A part of the command the guard could not read, refused where the text may run git or write a file.
        reading.could_not_read("a file redirection the reader did not reach", PWSH_UNFINISHED_IT)


class PowerShellReader:
    """Reads the statements of a PowerShell command, as BashReader reads Bash's."""

    def __init__(self, reading: Reading, commands: list[Any], depth: int = 0) -> None:
        self.reading = reading
        self.commands = commands
        self.depth = depth
        self.redirections_read = 0

    def reaches_every_command(self, statements: list[Any]) -> bool:
        """Whether the statements list every command of the tree, each in a statement's pipelines or its nested
        commands, and each statement is one read_statement reads whole: its pipelines lists of command indexes, its
        operators standing between them (operators_listed), and its stages and blocks listing its nested commands
        beside its pipelines (stages_listed)."""
        listed: set[int] = set()
        for statement in statements:
            if not isinstance(statement, dict):
                return False
            pipelines, nested = statement.get("pipelines"), statement.get("nested")
            if not isinstance(pipelines, list) or not self.operators_listed(statement.get("operators"), pipelines):
                return False
            if not all(isinstance(pipeline, list) for pipeline in pipelines):
                return False
            own = [index for pipeline in pipelines for index in pipeline]
            if not isinstance(nested, list) or not all(isinstance(index, int) for index in own):
                return False
            if not self.stages_listed(pipelines, statement.get("stages"), statement.get("blocks"), nested):
                return False
            listed.update(own, nested)
        return listed >= set(range(len(self.commands)))

    def read_forms(self, output: Mapping[str, Any]) -> list[str]:
        """Each form of an understood node type that may run code the guard does not follow, which may move the
        location: an assignment to the environment or to PowerShell's own variable, a static member or one the text
        does not name, a cast to a type POWERSHELL_CASTS does not name, and a script block handed to a command
        POWERSHELL_BLOCK_COMMANDS does not name."""
        found = [
            f"assigns {name if isinstance(name, str) else 'something other than a plain variable'}"
            for name, qualified in (
                (assigned.get("name"), assigned.get("qualified")) if isinstance(assigned, dict) else (None, False)
                for assigned in output.get("assigned") or []
            )
            if not isinstance(name, str) or qualified or name.lower() in POWERSHELL_VARIABLES
        ]
        found.extend(
            "a static member, or one the text does not name"
            for member in output.get("members") or []
            if not isinstance(member, dict) or member.get("static") or not member.get("constant")
        )
        found.extend(
            f"a cast or a type the guard does not follow ({name})"
            for name in output.get("types") or []
            if not isinstance(name, str) or name.lower().removeprefix("system.") not in POWERSHELL_CASTS
        )
        found.extend(
            f"a script block handed to {command or 'no command'}"
            for command in output.get("blocks") or []
            if (powershell_cmdlet(command) if isinstance(command, str) else None) not in POWERSHELL_BLOCK_COMMANDS
        )
        return found

    def element(self, element: Any) -> list[Word]:
        """A command element's words: its text, a list's each, or None where the text does not settle it."""
        if isinstance(element, dict) and element.get("kind") == "words":
            texts = element.get("texts")
            if isinstance(texts, list) and all(isinstance(text, str) for text in texts):
                return list(texts)
        if not isinstance(element, dict) or element.get("kind") not in {"word", "parameter"}:
            return [None]
        text = element.get("text")
        if not isinstance(text, str):
            return [None]
        if "argument" in element:
            # A native program is handed -Name:value as one word; one whose value the text does not settle is too.
            value = self.element(element.get("argument"))
            return [text + value[0] if len(value) == 1 and value[0] is not None else None]
        return [text]

    def attached(self, command: Any) -> list[Any]:
        """The value attached by a colon to each parameter of a command, as -MemberName:Delete attaches Delete."""
        elements = command.get("elements") if isinstance(command, dict) else None
        return [
            element.get("argument")
            for element in (elements if isinstance(elements, list) else [])[1:]
            if isinstance(element, dict) and element.get("kind") == "parameter" and "argument" in element
        ]

    def words(self, command: Any) -> list[Word]:
        elements = command.get("elements") if isinstance(command, dict) else None
        words: list[Word] = [
            word for element in (elements if isinstance(elements, list) else []) for word in self.element(element)
        ]
        return words or [None]

    def effect(self, command: Any) -> Effect:
        """What a command does to the session's location (Effect): the one decision read_command follows it by and a
        statement, a pipeline, or a command the reader does not follow is judged by. It runs code the guard does not
        read in the session where it is dot-sourced into it, its name is one the text does not settle, it is a script
        file, which runs in the session, ForEach-Object given a member's name, which it calls, or a name PowerShell
        keeps for its own commands that POWERSHELL_COMMANDS does not hold; a location cmdlet is followed; and an
        expression standing as a command, and every other command, move nothing."""
        if not isinstance(command, dict) or command.get("expression"):
            return Effect.NOTHING
        name = self.words(command)[0]
        if command.get("invocation") == "Dot" or name is None or name.lower().endswith(POWERSHELL_SCRIPT):
            return Effect.UNREAD
        cmdlet = powershell_cmdlet(name)
        if cmdlet is None:
            return Effect.UNREAD if powershell_command(name) else Effect.NOTHING
        if cmdlet == "foreach-object" and any(
            not isinstance(element, dict) or element.get("kind") not in {"block", "parameter"}
            for element in [*(command.get("elements") or [])[1:], *self.attached(command)]
        ):
            return Effect.UNREAD
        return Effect.FOLLOWED if cmdlet in POWERSHELL_MOVES else Effect.NOTHING

    def read_git_only(self, command: Any, directory: Directory) -> None:
        """A command's git call and its redirections, from a directory read_powershell settles or leaves unknown."""
        if isinstance(command, dict):
            self.read_redirections(command, directory)
        words = self.words(command)
        if words[0] is not None and runs_as_program(words[0]):
            self.read_native(words, directory)

    def read_statement(self, statement: Any, directory: Directory) -> Directory:
        pipelines = statement.get("pipelines") if isinstance(statement, dict) else None
        operators = statement.get("operators") if isinstance(statement, dict) else None
        nested = statement.get("nested") if isinstance(statement, dict) else None
        stages = statement.get("stages") if isinstance(statement, dict) else None
        blocks = statement.get("blocks") if isinstance(statement, dict) else None
        if (
            not isinstance(pipelines, list)
            or not self.operators_listed(operators, pipelines)
            or not isinstance(nested, list)
            or not isinstance(stages, list)
            or not isinstance(blocks, list)
            or not self.stages_listed(pipelines, stages, blocks, nested)
        ):
            self.reading.could_not_read("a PowerShell statement the reader could not list", PWSH_UNFINISHED_IT)
            return UNKNOWN
        if not pipelines:
            # An assignment, an if, or a foreach: what it runs is all nested, before the statement ends.
            return self.read_nested(nested, directory)
        # Each pipeline's nested commands run once the pipelines before it have run (read_stage), so each is read from
        # where its pipeline starts, never from where the statement does.
        start = directory
        outcome = self.read_stage(pipelines[0], stages[0], blocks[0], directory)
        for operator, pipeline, stage, block in zip(operators, pipelines[1:], stages[1:], blocks[1:], strict=True):
            if operator == "&&":
                after = self.read_stage(pipeline, stage, block, outcome.ok)
                outcome = Outcome(after.ok, joined(outcome.fail, after.fail))
            else:
                after = self.read_stage(pipeline, stage, block, outcome.fail)
                outcome = Outcome(joined(outcome.ok, after.ok), after.fail)
        return self.moved_by(nested, start) if statement.get("background") else outcome.merged()

    def read_stage(self, pipeline: Any, stage: list[Any], blocks: list[Any], directory: Directory) -> Outcome:
        """One pipeline of a statement, from where it starts, with its nested commands. Its stage, the commands of its
        arguments' expressions, runs before any command of the pipeline does, as PowerShell evaluates a pipeline's
        arguments first. Its blocks, the commands of the script blocks handed to its own commands, run while the
        pipeline runs, so where any command of the pipeline may move the location they are read from where the text
        does not settle; and where a block may move it, so are the pipeline's own commands, since a block such as
        ForEach-Object's -Begin runs before a later program in the pipeline starts."""
        directory = self.read_nested(stage, directory)
        self.read_nested(blocks, self.moved_by(pipeline if isinstance(pipeline, list) else [], directory))
        return self.read_pipeline(pipeline, self.moved_by(blocks, directory))

    @staticmethod
    def operators_listed(operators: Any, pipelines: list[Any]) -> TypeGuard[list[Any]]:
        """Whether a statement's operators stand one between each two of its pipelines, each && or ||, so every
        pipeline is read, on the side of its operator it runs on."""
        if not isinstance(operators, list) or len(operators) != max(len(pipelines) - 1, 0):
            return False
        return all(isinstance(operator, str) and operator in {"&&", "||"} for operator in operators)

    @staticmethod
    def stages_listed(pipelines: list[Any], stages: Any, blocks: Any, nested: list[Any]) -> bool:
        """Whether a statement's stages and blocks stand one of each beside each of its pipelines and together list
        its nested commands, each once, so reading each pipeline's stage and blocks reads every nested command."""
        if not isinstance(stages, list) or not isinstance(blocks, list):
            return False
        if not pipelines:
            return not stages and not blocks
        if len(stages) != len(pipelines) or len(blocks) != len(pipelines):
            return False
        if not all(isinstance(part, list) for part in [*stages, *blocks]):
            return False
        listed = [index for part in [*stages, *blocks] for index in part]
        if not all(isinstance(index, int) for index in [*listed, *nested]):
            return False
        return len(listed) == len(set(listed)) and set(listed) == set(nested)

    def moved_by(self, indexes: list[Any], directory: Directory) -> Directory:
        """Where commands run once these have run, in the session, in an order a pipeline does not show: where any
        may move the location, from where the text does not settle."""
        effect = max(
            (
                self.effect(self.commands[index])
                for index in indexes
                if isinstance(index, int) and index < len(self.commands)
            ),
            default=Effect.NOTHING,
        )
        if effect is Effect.UNREAD:
            return UNREAD_CODE
        if effect is Effect.FOLLOWED:
            return unknown_from(directory)
        return directory

    def read_nested(self, indexes: list[Any], directory: Directory) -> Directory:
        """Nested commands, read from where they start, each placed where the text does not settle once any of them
        may move the location (moved_by), which is where the commands after them run."""
        directory = self.moved_by(indexes, directory)
        if indexes:
            self.read_pipeline(indexes, directory)
        return directory

    def read_redirections(self, command: Mapping[str, Any], directory: Directory) -> None:
        """The one reading of a command's file redirections, whatever the command, through read_written; each is
        counted, so read_powershell can note one the tree holds that no statement reached."""
        for redirection in command.get("redirections") or []:
            if isinstance(redirection, dict) and redirection.get("kind") == "file":
                self.redirections_read += 1
                target = redirection.get("target")
                if isinstance(target, dict) and target.get("kind") == "null":
                    continue  # > $null discards the output and writes no file
                value = self.element(redirection.get("target"))[0]
                pattern = None if value is None else powershell_pattern(value)
                if pattern is None:
                    read_written(value, directory, self.reading)
                else:
                    read_written(pattern[0], directory, self.reading, pattern[1])

    def read_pipeline(self, pipeline: Any, directory: Directory) -> Outcome:
        indexes = pipeline if isinstance(pipeline, list) else []
        commands = [self.commands[index] for index in indexes if isinstance(index, int) and index < len(self.commands)]
        if len(commands) == 1:
            return self.read_command(commands[0], directory)
        for command in commands:
            self.read_command(command, directory)
        # Every command of a PowerShell pipeline runs in the session, so a location one sets outlives it.
        effect = max((self.effect(command) for command in commands), default=Effect.NOTHING)
        if effect is Effect.UNREAD:
            return certain(UNREAD_CODE)
        return certain(directory if effect is Effect.NOTHING else unknown_from(directory))

    def read_command(self, command: Any, directory: Directory) -> Outcome:
        """One command of a pipeline, followed by its effect (effect): one that runs code the guard does not read
        leaves the location where no later command settles it (UNREAD_CODE), the location cmdlets are followed, and
        git and a gh checkout are read as git calls. Any other command is a program the guard does not read. Once the
        session may hold code the guard did not read, the command is read there and leaves the location there."""
        self.reading.time_left()
        if not isinstance(command, dict):
            return certain(directory)
        self.read_redirections(command, directory)
        effect = self.effect(command)
        name, *arguments = self.words(command)
        if effect is Effect.UNREAD:
            dotted = command.get("invocation") == "Dot" and name is not None and not powershell_runs_itself(name)
            if dotted or (name is not None and (dashed_git(name) or also_a_program(name))):
                # A program dot-sourced into the session runs as it would without the dot, git among them; a module's
                # command by its path may be the program its name ends in; and a dashed git program's name, which
                # holds a hyphen, runs that program where pwsh finds no function by it.
                self.read_native([name, *arguments], directory)
            return certain(UNREAD_CODE)
        outcome = certain(directory)
        if name is not None and not command.get("expression"):
            cmdlet = powershell_cmdlet(name)
            if cmdlet is None:
                self.read_native([name, *arguments], directory)
            elif effect is Effect.FOLLOWED:
                outcome = self.read_cmdlet(cmdlet, arguments, directory)
        return certain(UNREAD_CODE) if directory.unread_code else outcome

    def read_native(self, words: list[Word], directory: Directory) -> None:
        """A native program a command starts, as PowerShell hands it its words (read_native_program). Where a word after
        the program is --% (STOP_PARSING) and the guard reads the program's words (reads_native_words), PowerShell
        hands the program the rest of the line after --% verbatim, split and with each %NAME% expanded, and never --%
        itself, so the words before it are read as written and the rest as one word the text does not settle, and as a
        part of the command the guard could not read. Only
        here, where PowerShell itself calls the program, is --% PowerShell's; one among the words a wrapper or a shell
        hands on, as in env -S 'git status -- --%', is a word like any other."""
        program = command_name(words[0]) or ""
        arguments = words[1:]
        if STOP_PARSING in arguments and reads_native_words(program, command_wrappers.wrapper_name(program)):
            self.reading.could_not_read(
                f"{program} is handed words after --% that the text does not settle", STOP_PARSING_IT
            )
            cut = arguments.index(STOP_PARSING)
            after = arguments[cut + 1 :]
            tail = None if None in after else " ".join(str(word) for word in after)
            self.read_native_program([words[0], *arguments[:cut], None], directory, stopped=True, tail=tail)
        else:
            self.read_native_program(words, directory, stopped=False)

    def past_nesting_limit(self, program: str) -> None:
        """A shell or a PowerShell started past NESTING_LIMIT, whose script is a part the guard could not read."""
        if program in command_wrappers.SCRIPT_SHELLS or program in POWERSHELL_PROGRAMS:
            self.reading.could_not_read(NESTED_REASON, NESTED_IT)

    def read_native_program(
        self,
        words: list[Word],
        directory: Directory,
        stopped: bool,
        tail: str | None = None,
        assignments: Sequence[tuple[str, Word]] = (),
    ) -> None:
        """A native program read as the Bash reader reads one: git and a gh checkout as git calls, a wrapper as the
        command it runs, and a literal bash -c or pwsh -Command script by its shell's reader, each from a directory of
        its own, since a native program never moves the session's location. A program whose words end in the text
        after --% (stopped) is read as git is, its location options before --% included, where it is git or a wrapper
        names git before --%; any other, gh, a shell, a start-up, or a wrapper whose program follows --%, runs words the
        text does not settle, read as a git call whose subcommand it does not settle, from where it starts, and a
        shell's or a start-up's script its words before --% give is read as well (read_powershell_start), with tail,
        the text after --% as PowerShell's reader reports it, where every word of it is literal."""
        program = command_name(words[0]) or ""
        arguments = words[1:]
        wrapper = command_wrappers.wrapper_name(program)
        git_arguments = git_words(program, arguments)
        if git_arguments is not None:
            # A native program is handed ~ as written; whether pwsh expands it first differs by release.
            handed = [None if word is not None and word.startswith("~") else word for word in git_arguments]
            read_git(handed, directory.cwd, self.reading)
        elif wrapper in command_wrappers.COMMAND_WRAPPERS and wrapper not in SHELL_WRAPPERS:
            wrapped = wrapped_command(wrapper, arguments)
            if wrapped is not None and wrapped.words and wrapped.words[0] is not None:
                if wrapped.assignments and git_words(command_name(wrapped.words[0]) or "", []) is not None:
                    names = ", ".join(name for name, _ in wrapped.assignments if git_reads(name))
                    if names:
                        self.reading.cannot_read(f"an assignment before git, {names}, which git reads")
                self.read_native_program(
                    wrapped.words,
                    elsewhere(directory) if wrapped.moved else directory,
                    stopped,
                    tail,
                    [*assignments, *wrapped.assignments],
                )
            elif stopped:
                read_git([None], directory.cwd, self.reading)
        elif stopped and (program == "gh" or wrapper in command_wrappers.COMMAND_WRAPPERS):
            read_git([None], directory.cwd, self.reading)
        elif program == "gh":
            read_gh(arguments, directory, self.reading)
        elif self.depth >= NESTING_LIMIT:
            self.past_nesting_limit(program)
            if stopped:
                read_git([None], directory.cwd, self.reading)
        elif program in command_wrappers.SCRIPT_SHELLS:
            self.read_shell_start(program, arguments, directory, stopped, assignments)
        elif program in POWERSHELL_PROGRAMS:
            read_powershell_start(
                program, arguments, directory.cwd, self.reading, self.depth + 1, stopped=stopped, tail=tail
            )

    def read_shell_start(
        self,
        program: str,
        arguments: list[Word],
        directory: Directory,
        stopped: bool,
        assignments: Sequence[tuple[str, Word]],
    ) -> None:
        """A script shell a native command starts: its start-up options judged as the Bash reader judges them
        (startup_option_refusal), refused as BashReader.unread_form refuses, while a hub is in view and by the scan
        elsewhere, and its literal -c script read by Bash's reader. A shell's -c script before --% runs as written, and
        the text after it, its positional parameters, may be handed to a command the script runs."""
        refusal = startup_option_refusal(program, arguments, list(assignments))
        if refusal is not None:
            self.reading.cannot_read(refusal)
            self.reading.could_not_read(refusal, BASH_SYNTAX_IT)
        script = shell_script(arguments)
        if script is not None:
            read_bash(script, directory.cwd, self.reading, self.depth + 1)
        if stopped:
            read_git([None], directory.cwd, self.reading)

    def read_cmdlet(self, cmdlet: str, arguments: list[Word], directory: Directory) -> Outcome:
        """A cmdlet POWERSHELL_MOVES names, followed."""
        if cmdlet in {"set-location", "push-location"}:
            return self.read_location(arguments, directory, push=cmdlet == "push-location")
        # Pop-Location's -StackName pops another stack, and -PassThru or another parameter is one the guard does not
        # read.
        return certain(UNKNOWN if arguments else popped(directory))

    def read_location(self, arguments: list[Word], directory: Directory, push: bool) -> Outcome:
        """Set-Location or Push-Location to a literal file-system path, by -Path, -LiteralPath, or position; a leading
        ~ is home; - and +, a path on another provider, and any other parameter leave the location unknown, as a path
        the text does not settle does."""
        if arguments and arguments[0] is not None and arguments[0].lower() in {"-path", "-literalpath"}:
            arguments = arguments[1:]
        stacked = pushed(directory) if push else directory
        start = home(self.reading.environment)
        if not arguments:
            return certain(elsewhere(stacked)) if start is None else moved_to(directory, start, stacked)
        target = arguments[0]
        if target is not None and target.startswith("-") and target != "-":
            return certain(UNKNOWN)
        if len(arguments) > 1:
            # A parameter beyond the path, as -StackName, which pushes onto another stack, is one not read.
            return certain(UNKNOWN)
        return location_after(target, directory, stacked, start)


def location_after(target: Word, directory: Directory, stacked: Directory, start: Path | None) -> Outcome:
    """Where Set-Location or Push-Location to the literal file-system path target leaves PowerShell from directory, with
    the stack `stacked` holds: a leading ~ is home, start; a relative path is read from directory; - and +, a path on
    another provider, and a path the text does not settle leave the location unknown, as ~ does with no home."""
    if target is None or target in {"-", "+"} or PROVIDER_PATH.match(target):
        return certain(elsewhere(stacked))
    if target == "~" or target.startswith(("~/", "~\\")):
        if start is None:
            return certain(elsewhere(stacked))
        path = start / target[2:]
    else:
        path = Path(target)
    if not path.is_absolute():
        if directory.cwd is None:
            return certain(elsewhere(stacked))
        path = directory.cwd / path
    return moved_to(directory, path, stacked)


ShellReader = Callable[[str, "Path | None", Reading, int], object]
# Monitor's command runs in the shell the Bash tool uses, so the guard reads it as Bash.
SHELL_READERS: dict[str, ShellReader] = {"Bash": read_bash, "Monitor": read_bash, "PowerShell": read_powershell}


def read_command(tool: str, command: str, cwd: Path, environment: Mapping[str, str]) -> Reading:
    """Every git call a shell tool's command makes, with where each acts, and what could not be read."""
    reading = start_reading(command, cwd, environment)
    read_into(reading, tool, cwd, environment)
    return reading


def read_into(reading: Reading, tool: str, cwd: Path, environment: Mapping[str, str]) -> None:
    """Reads the reading's command with the tool's shell reader, its hub lookups held to the reading time."""
    with lookups_within(reading.deadline):
        SHELL_READERS[tool](reading.text, cwd, reading, 0)


def start_reading(command: str, cwd: Path, environment: Mapping[str, str]) -> Reading:
    """A reading of one command, with the guarded hubs in view of the session, before any of it is read."""
    deadline = reading_clock() + READING_SECONDS
    guarded_hub_at.cache_clear()
    guarded_hub_of_repository.cache_clear()
    # The hubs in view decide whether a command the guard cannot read in time is refused, so their lookups keep
    # GUARD_GIT_TIMEOUT_SECONDS for each git call rather than end with the reading time; the session's own directories
    # bound them, never the command. So does the lookup of the step a refusal ends with (closing_step).
    project = environment.get("CLAUDE_PROJECT_DIR")
    places = [cwd, *([Path(platform_support.from_shell_path(project))] if project else [])]
    hubs = hubs_in_view(cwd, environment)
    return Reading(environment, command, context_hubs=hubs, places=places, deadline=deadline, closing=closing_step(cwd))


def reached_hubs(reading: Reading, found: set[Path] | None = None) -> set[Path]:
    """The guarded hubs a reading's settled places name, each looked up within the reading time, added to found.

    A place git answers with an error for, or whose git call the reading time cuts short, may be a guarded hub's, and
    is never read as a place outside every repository: every other place is still looked up, so the hubs it reaches
    join found, and then the first such error is raised."""
    found = set() if found is None else found
    failures: list[GitError] = []
    with lookups_within(reading.deadline):
        for call in reading.calls:
            reading.time_left()
            try:
                hub, _ = reached_hub(call.place)
            except GitError as exc:
                failures.append(exc)
                continue
            if hub is not None:
                found.add(hub)
    if failures:
        raise failures[0]
    return found


# ---------------------------------------------------------------------------------------------------------------
# A command the guard could not read


def may_write(text: str) -> str | None:
    """What in a command the guard could not read may run git or write a file, named for its refusal, or None: a word
    a shell runs as git or gh in any spelling the readers settle to one (git_words), a redirection other than a
    duplication (`2>&1`, `>&-`) or one to /dev/null, or an escape that may spell any letter. One pass over the text,
    reading each character once, so a text the guard could not read in time is scanned in a time its length bounds.

    A word is git when its letters stand with only SCAN_JOINERS between them, and no SCAN_WORD_CHARACTERS stand just
    before or after it but across a joiner: github, digit, and $xgit are not, while `git`, g''it, ${a}git,
    C:\\tools\\git, and a git after a newline are. A `>` quoted as text matches too, since telling it from a
    redirection needs the grammar that could not read the text."""
    word = ""  # The letters of git or gh met so far, folded.
    word_before = False  # Whether the last character that is no joiner was a word character.
    broken = False  # Whether a break stands since that character.
    previous = before = ""  # The two characters before this one, for the escapes.
    redirection = ""  # How much of a `>`'s target has been read: "", ">", "&", "digits", "blank", "null", "end".
    null = 0  # How much of SCAN_NULL_DEVICE a "null" target has matched.
    for character in text:
        if previous == "$" and character == "'":
            return ANSI_C_TRIGGER
        if before == "`" and previous in ("u", "U") and character == "{":
            return CODE_POINT_TRIGGER
        before, previous = previous, character
        if redirection:
            redirection, null = redirection_step(redirection, null, character)
            if redirection == REDIRECTION_TRIGGER:
                return REDIRECTION_TRIGGER
        elif character == ">":
            redirection = ">"
        if character in SCAN_JOINERS:
            broken = True
            continue
        in_word = character in SCAN_WORD_CHARACTERS
        if word in SCAN_WORDS:
            if broken or not in_word:
                return SCAN_WORDS[word]
            word = ""
        elif word == "g" and character in ("i", "I", "h", "H"):
            word = "gi" if character in ("i", "I") else "gh"
        elif word == "gi" and character in ("t", "T"):
            word = "git"
        else:
            word = "g" if character in ("g", "G") and (broken or not word_before) else ""
        word_before, broken = in_word, False
    if word in SCAN_WORDS:
        return SCAN_WORDS[word]
    return None if redirection in ("", "digits", "end") else REDIRECTION_TRIGGER


def redirection_step(state: str, null: int, character: str) -> tuple[str, int]:
    """The state of may_write's reading of a `>`'s target after one more character: "" where the target ended as one
    that writes no file, and REDIRECTION_TRIGGER where it may write one."""
    if state == ">" and character == "&":
        return "&", 0
    if state in (">", "blank") and character in SCAN_BLANKS:
        return "blank", 0
    if state in (">", "blank") and character == SCAN_NULL_DEVICE[0]:
        return "null", 1
    if state in ("&", "digits") and character in SCAN_DIGITS:
        return "digits", 0
    if state == "&" and character == "-":
        return "end", 0
    if state == "null" and character == SCAN_NULL_DEVICE[null]:
        return ("end", 0) if null + 1 == len(SCAN_NULL_DEVICE) else ("null", null + 1)
    if state in ("digits", "end") and character in SCAN_TERMINATORS:
        return "", 0
    return REDIRECTION_TRIGGER, 0


def failed_read_refusal(reading: Reading) -> str | None:
    """Why a command with a part the guard could not read is refused: its text may run git or write a file (may_write),
    and the guard cannot tell that it does not, whether or not a guarded hub is in view."""
    if reading.failed is None:
        return None
    trigger = may_write(reading.text)
    for decoded in reading.decoded:
        if trigger is not None:
            break
        trigger = UNDECODED_TRIGGER if decoded is None else may_write(decoded)
    if trigger is None:
        return None
    reason, step = reading.failed
    return (
        f"The guard could not read this command ({reason}), and it holds {trigger}, which may run git or write a file, "
        f"so it is refused. {step}"
    )


# ---------------------------------------------------------------------------------------------------------------
# The hook


def file_tool_refusal(tool: str, path: Path, cwd: Path, environment: Mapping[str, str]) -> str | None:
    """Why a file tool's edit outside every guarded hub is refused: while a hub of the session's own directory or
    project is guarded, an edit of a file git reads its system or global configuration from, as a redirection's write
    to one is (Judge.configuration_write_refusal), since a setting written there reaches every git a later command
    starts."""
    hubs = hubs_in_view(cwd, environment)
    if not hubs:
        return None
    return Judge(hubs, environment, [], math.inf).configuration_write_refusal(path, f"The {tool} tool writes")


def closing_step(cwd: Path) -> str:
    """The step the hook ends a refusal with for the session's own directory: DENY_REASON where it lies in a guarded
    hub's checkout or git directory, and nothing elsewhere, such as in a worktree, where each reason ends with a step
    of its own and one that acts on a guarded hub with HUB_ELSEWHERE_IT. Where git cannot tell, the refusal stands
    and only its wording is at stake, so it ends with the steps that hold wherever the session is, never DENY_REASON's
    claim that the session is in the hub."""
    try:
        return "" if guarded_hub_at(cwd) is None else DENY_REASON
    except (GitError, OSError):
        return ""


def closed(reason: str, closing: str) -> str:
    return f"{reason} {closing}" if closing else reason


def failure_refusal(exc: Exception, hub_in_view: bool, command: str | None) -> str | None:
    """Why a command the guard failed to read or judge is refused, or None where it is allowed with a note.

    Where a guarded hub is in view, or a lookup of the places the command names was cut short, it is refused, whether a
    reader fails on nesting past Python's recursion limit or on any other error: a guard that fails may have missed a
    git call it reads, which is unlike a part of the command it does not read. With none in view, or none known yet, it
    is refused where the command's text may run git or write a file (may_write), which may reach a guarded hub the
    guard has not looked up."""
    if hub_in_view:
        return (
            f"The guard failed reading this command ({type(exc).__name__}: {exc}), so it is refused while a hub is "
            f"guarded. {REWRITE_IT}"
        )
    trigger = None if command is None else may_write(command)
    if trigger is None:
        return None
    return (
        f"The guard failed reading this command ({type(exc).__name__}: {exc}), and it holds {trigger}, which may run "
        f"git or write a file, so it is refused. {REWRITE_IT}"
    )


def guard(stream: str) -> int:
    # The command and the guarded hubs in view, known before the command is read, so that a reader or a judgment that
    # fails leaves a command the guard cannot read; None until then.
    in_view: tuple[str, set[Path]] | None = None
    # Whether the hubs of the places the command's git calls act on are being looked up: a lookup the reading time cuts
    # short, or one git answers with an error for, leaves a place not looked up, which may be a guarded hub's.
    looking_up = False
    # The guard judges each call from the environment it was started with, and its own git calls run without the
    # variables that would have git write a trace or its output into a file they name.
    environment = dict(os.environ)
    withhold_written_variables(os.environ)
    # The step a refusal ends with (closing_step): until the session's own directory is looked up, none, so a refusal
    # then ends with the steps that hold wherever the session is, never the claim that it is in the hub.
    closing = ""
    # A shell tool's command, taken from the event before anything else in it is read, so that a failure before its hubs
    # in view are known, its folder included, still refuses one that may run git or write a file.
    command: str | None = None
    try:
        event = json_reader.loads(stream)
        tool = event.get("tool_name", "")
        tool_input = event.get("tool_input") or {}
        if tool in SHELL_READERS and isinstance(tool_input.get("command"), str):
            command = tool_input["command"]
        cwd = Path(platform_support.from_shell_path(event.get("cwd") or str(Path.cwd())))
        refused: str | None = None
        if tool in FILE_TOOLS:
            target = tool_input.get("file_path") or tool_input.get("notebook_path")
            if not isinstance(target, str):
                print(f"hub guard skipped: the {tool} event names no file path", file=sys.stderr)
            elif (protected := hub_protected(resolve(target, cwd))) is not False:
                closing = closing_step(cwd)
                written = hub_write_refusal(f"The {tool} tool writes", resolve(target, cwd), protected)
                # The refusal names its target before its step, as a redirection's does: from the hub, the hub's step;
                # elsewhere, the hub's own sentence for a hub's file, and the repair a file that may be one ends with.
                refused = closed(written, closing or (HUB_ELSEWHERE_IT if protected else ""))
            else:
                reason = file_tool_refusal(tool, resolve(target, cwd), cwd, environment)
                closing = closing_step(cwd) if reason is not None else closing
                refused = None if reason is None else closed(reason, closing)
        elif tool in SHELL_READERS and not isinstance(tool_input.get("command"), str):
            print(f"hub guard skipped: the {tool} event names no command", file=sys.stderr)
        elif tool in SHELL_READERS and command is not None:
            reading = start_reading(command, cwd, environment)
            hubs = set(reading.context_hubs)
            closing = reading.closing
            in_view = (reading.text, hubs)
            read_into(reading, tool, cwd, environment)
            looking_up = True
            reached_hubs(reading, hubs)
            looking_up = False
            reason = denied(reading, hubs) or failed_read_refusal(reading)
            refused = None if reason is None else closed(reason, closing)
            # A part both unread in a git call and not read at all, as a `${ command; }`, is noted once.
            for note in dict.fromkeys(reading.notes):
                print(f"hub guard could not judge part of the command: {note}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001 - a broken guard must not block every tool; the regression suite pins what it refuses
        cut_short = looking_up and isinstance(exc, (ReadingTimeout, GitError))
        failed = failure_refusal(exc, bool(in_view and in_view[1]) or cut_short, command)
        if failed is None:
            print(f"hub guard skipped: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 0
        refused = closed(failed, closing)
    if refused is not None:
        # A reason JSON cannot carry, such as one naming a path whose name decoded to a lone surrogate, gives way to
        # UNWRITABLE_REASON, so the refusal always gives a reason. A hook error blocks through onFailure: block.
        print(hook_decision.denial(refused, UNWRITABLE_REASON if closing else UNWRITABLE_ELSEWHERE))
    return 0


def main() -> int:
    """Judge the event on stdin, read as the UTF-8 Claude Code writes whatever the console's code page; bytes that are
    not UTF-8 raise, and the runner's FAILED line blocks the call through onFailure: block."""
    return guard(read_utf8_input())


if __name__ == "__main__":
    run_main(main, errors="backslashreplace")
