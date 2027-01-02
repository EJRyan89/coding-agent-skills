"""The git client every skill script that runs git shares.

One runner, bounded and non-interactive (see `bounded_process`), and one failure classifier, so a failure means the
same thing in every skill and no git command waits on a credential prompt. The runner and `stream` start git without
its repository-selecting variables (`bounded_process.REPOSITORY_VARIABLES`), so a call reads the repository its
`directory` names, or the one it runs in, whatever `GIT_DIR` or `GIT_INDEX_FILE` the shell or a git hook exported, and
without a trace or a moved stream (`bounded_process.command_environment`), so git's quiet no stays one whatever trace
the environment or the configuration asks for. It reads each object as itself, whatever replace ref or grafts file the
repository holds (`bounded_process.OWN_OBJECTS`). A
client sets none of them and takes no keyword that would: `run_bounded`'s `index_file` is the one way to set one, and a
caller that needs another index, as `deploy.py --at` does, builds the client on a runner of its own that passes it.
Tests inject the runner.

A git exit status is often an answer, such as `merge-base --is-ancestor` saying no, so `run` returns every result
that git produced and raises only when git could not run or finish; `output` raises on a nonzero exit as well.
Where absence is a normal answer, a path query (`rev_parse_paths`), a ref lookup (`commit_of`), a file at a commit
(`file_at`), and any `--quiet` command (`quiet_output`) give three: what git found, None for what git reports as
absent, and a GitError with git's reason for every other failure, so a checkout or a ref git cannot read, one whose
object the repository does not hold included, is never taken for one that is not there.
stdout is decoded with surrogateescape, so `stdout.encode("utf-8", "surrogateescape")` is exactly what git printed;
stderr only feeds messages, so a byte that is not UTF-8 becomes U+FFFD there.

`input_bytes` gives a command such as `fast-import` its whole stdin up front; it then sees stdin closed,
and the time limit and the failure classification apply as without it. Tests inject `input_runner` for that form: a
client given a `runner` alone refuses a call with input rather than run real git under a test.

`stream` runs a git command that answers requests while it runs, such as `cat-file --batch`, with the same
environment; there the time limit bounds each wait for output rather than the whole command.

An `isolated` client is for git run against content it did not write, such as `grep --no-index` over a review's
snapshot. Each of its commands names the null device as its repository (`NO_REPOSITORY`), so git discovers none, in the
folder or above it, and reads no repository's configuration, and runs with `bounded_process.isolated_git_environment`,
so no system, global, or command-scope setting from the environment shapes what it prints. Only its arguments and the
files it reads decide its output. Its caller asks for it; a client that is not isolated refuses a `grep`, `diff`, or
`difftool` any of whose arguments spells `--no-index` or an abbreviation git accepts for it (`reads_no_repository`),
wherever it stands, since that form reads files rather than a repository, so a caller that forgets to ask fails instead
of running git unisolated. The refusal reads no option grammar: a search pattern is never among the arguments but the
client's own `pattern`, which it gives git as `-e <pattern>` right after the subcommand, so a pattern that reads
`--no-index` is searched for, and a caller that needs one inside its own arguments uses an isolated client. The
subcommand is read by name, so a plain client also refuses a `-c` or `--config-env` among git's own options that sets
anything in a section that can define an alias (`ALIAS_SECTIONS`): an alias, or a file included from the command line,
could make another name run `grep` or `diff`, and so does a `help.autocorrect` that runs the command git guesses a
misspelled name meant (`SUBCOMMAND_KEYS`). For the same reason it refuses an `--exec-path=<folder>`, which makes git run
a `git-<name>` program from that folder under a name the client cannot read.

A command git starts on a carrier's behalf runs outside the client, so a plain client refuses every form that starts a
command or a program a caller gives (`starts_unread_program`), since a `grep --no-index` inside it would read the
surrounding repository's configuration and the user's: it runs only a subcommand of `PLAIN_SUBCOMMANDS`, git's own
commands but the carriers, each one of git's own since 2.31, the oldest git `rev_parse_paths` works on, so `difftool`,
`mergetool`, `filter-branch`, an alias, and a `git-<name>` program on PATH never run under a name it reads; no
`--help` or `-h` that git reads as `git help` (`help_spelling`), which starts a viewer or a browser; of `submodule` and
`bisect` only an action of `PLAIN_ACTIONS`, so not `submodule foreach` or `bisect run`; none of the options of
`CARRIER_OPTIONS`, such as `rebase --exec` or `-x` and a transport's `--upload-pack`, in any abbreviation or bundle of
short options git takes; no strategy option, read the same way, that names a strategy outside git's own
(`GIT_STRATEGIES`), which runs a `git-merge-<strategy>` program from PATH; no address, on a subcommand of
`ADDRESS_SUBCOMMANDS`, spelled `<transport>::<address>` or with a scheme outside `GIT_TRANSPORTS`, which runs a
`git-remote-<transport>` program from PATH; no `git config` that writes such a setting to a file, for a later command
to run, or edits one, which starts an editor (`config_refusal`); and no setting on its command line that names a
program git starts, or a folder of hooks
(`starts_configured_program`), such as `core.editor`, `sequence.editor`, `core.sshCommand`, `core.hooksPath`, a
`hook.<name>.command`, a diff, merge, or filter driver's, or a remote's `url`, but a `core.hooksPath` of the null
device or an empty `core.fsmonitor`, which run none. The subcommands, actions, strategies, and transports are
allow-lists, so a name it has not read is refused rather than run; the options and the settings are catalogues read from
git's documentation. It still cannot see a hook in the repository's own hooks folder, nor a hook, an editor, a driver, a
helper, a strategy, or an address that git's configuration files or the environment name, as a remote named in place of
an address does; a caller over content it did not write asks for an isolated client. An alias
or an autocorrection that git's configuration files or the environment's `GIT_CONFIG_PARAMETERS` and
`GIT_CONFIG_COUNT` define never runs on it either, on git 2.31 or later, since git lets neither take the name of one
of its own commands. It cannot tell a folder of content it did not write from a repository, so a command that reads
the surrounding repository by design, such as `ls-files --others`, `grep --untracked`, or `check-ignore --no-index`,
runs on a plain client, and so does a `diff` run outside any repository, which git reads as `--no-index` without the
option; a caller over such content asks for an isolated client. Of git's commands, `grep`, `diff`, `difftool`, and
`check-ignore` take `--no-index`. An isolated client refuses a test's runner, which could not start git with the
isolated environment.

Both hold git in a process tree (`job_tree`), because git starts programs of its own: Git for Windows' launcher starts
the real git, a fetch starts its transport and pack programs, and a command may run a credential helper, a hook, or an
alias. So a call that times out, and a stream once closed, leave none of them running, and a tree that cannot be
ended fails the call as an `execution` error saying they may still run.

Both start git at the absolute path ejryan89-skill-core's `executable_locator` finds for it, never by its bare name,
which process creation on Windows looks up in the working directory before PATH, so a `git.exe` in the folder a skill
runs from is never the git it runs. The path is looked up once for each value of the variables the locator reads.

A transient failure of a command that only fetches from a remote, a connection dropped or a host briefly not found, is
retried a few times with short waits inside the call's own time limit, and `run` returns the last answer. Every other
command runs once, and `push` is never repeated. Tests inject the sleeper and the clock.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Literal, Protocol, TypeVar

from bounded_process import (
    Streaming,
    isolated_git_environment,
    non_interactive_environment,
    run_bounded,
    streaming,
)
from executable_locator import Found, located_command
from flat_text import REASON_BYTES, flat_text, reason_line
from job_tree import TreeNotEnded, process_tree
from process_exit import stated_exit
from text_lines import output_lines as output_lines
from text_lines import text_lines

T = TypeVar("T")

# Each class of failure a GitError names, as `GitError` describes them.
GitErrorKind = Literal["git", "prerequisite", "execution", "timeout", "not_repository"]

DEFAULT_TIMEOUT_SECONDS = 300.0
NOT_REPOSITORY_MARKERS = ("not a git repository",)
MISSING_GIT = "Git executable 'git' was not found; install Git first"
# The repository an isolated client's commands name: the null device is never a git directory, so git takes the
# command as run outside any repository and neither discovers one nor reads a repository's configuration.
NO_REPOSITORY = f"--git-dir={os.devnull}"
# The subcommands that, given `--no-index`, read the files they are pointed at rather than a repository, which only an
# isolated client runs. `check-ignore --no-index` still reads its repository's ignore rules, so it is not one.
ISOLATED_SUBCOMMANDS = frozenset({"grep", "diff", "difftool"})
# The prefix of the dashed program git installs for each of its commands, as git-fetch, which it runs as `git fetch`.
DASHED_PROGRAM = "git-"
# git's option that runs its `git-<name>` programs from another folder, given as `--exec-path=<folder>`; alone, it
# prints the folder and runs nothing.
EXEC_PATH_OPTION = "--exec-path="

# Every spelling git may take for --no-index: the option and each abbreviation of it from `--no-i` upward. git refuses
# the shorter ones it finds ambiguous, such as `--no-i` beside grep's `--no-ignore-case`, so refusing them too costs
# nothing, and git takes no abbreviation shorter than `--no-`. A plain client refuses each wherever it stands.
NO_INDEX_SPELLINGS = frozenset("--no-index"[:length] for length in range(len("--no-i"), len("--no-index") + 1))
# git's options that set a configuration value for one command, each spelled `<name>=<value>` or
# `<name>=<variable>`, and the settings, case-folded as git reads them, that can make a command line run another
# subcommand than the one it names: an alias (`alias.*`), a file `include.path` or an `includeIf.<condition>.path`
# includes, whose own settings may hold one, and `help.autocorrect`, which runs the command git guesses a misspelled
# name meant. Every other setting leaves the subcommand as named; one that names a program git starts, such as
# `diff.external`, is refused apart (`names_program`).
CONFIGURATION_OPTIONS = frozenset({"-c", "--config-env"})
# git's own options that run `git help`, as git.c's handle_options reads them before the subcommand.
HELP_OPTIONS = frozenset({"--help", "-h"})
# The spellings of `--help` after the subcommand: the option and its one abbreviation no other option shares.
HELP_SPELLINGS = frozenset({"--help", "--hel"})
ALIAS_SECTIONS = frozenset({"alias", "include", "includeif"})
SUBCOMMAND_KEYS = frozenset({"help.autocorrect"})

# The subcommands a plain client runs: git's own commands, as git 2.56 lists them, but those that start a command or a
# program a caller or the configuration gives them, whose own git calls the client cannot read, and those git added
# after 2.31. Every name here has been one of git's own commands since 2.31, the oldest git whose
# `rev-parse --path-format` `rev_parse_paths` relies on, so on any git the client works with no alias or
# `git-<name>` program can take one (git_worktrees' listing needs 2.36, and names an older git it runs on); the later
# ones (`replay`, `refs`, `backfill`, `diff-pairs`, `repo`, `last-modified`, `history`, `survey`, `format-rev`,
# `url-parse`) could be an alias or
# a program on an older git, so they are refused. Left out
# as well: `bisect run` aside, `difftool` and `mergetool` (a tool program for each file), `filter-branch` (shell
# filters), `for-each-repo` (git commands in each repository a setting lists), `merge-index` and `merge-one-file` (a
# merge program), `hook` (a hook by name), `credential` and its helpers, `help`, `instaweb`, and `web--browse` (a
# viewer or a browser), `maintenance` (the system scheduler), `daemon`, `http-backend`, `shell`, `upload-pack`,
# `receive-pack`, and `upload-archive` (a server side), `send-email` and `imap-send` (a mail program or tunnel), the
# bridges to other version control systems, the graphical tools, `scalar`, and every `git-<name>` program or alias
# that is not git's.
# A name a caller writes outside this list is refused, so an alias or a program on PATH never runs under a plain name.
PLAIN_SUBCOMMANDS = frozenset(
    {
        "add",
        "am",
        "annotate",
        "apply",
        "archive",
        "bisect",
        "blame",
        "branch",
        "bundle",
        "cat-file",
        "check-attr",
        "check-ignore",
        "check-mailmap",
        "check-ref-format",
        "checkout",
        "checkout-index",
        "cherry",
        "cherry-pick",
        "clean",
        "clone",
        "column",
        "commit",
        "commit-graph",
        "commit-tree",
        "config",
        "count-objects",
        "describe",
        "diff",
        "diff-files",
        "diff-index",
        "diff-tree",
        "fast-export",
        "fast-import",
        "fetch",
        "fetch-pack",
        "fmt-merge-msg",
        "for-each-ref",
        "format-patch",
        "fsck",
        "gc",
        "get-tar-commit-id",
        "grep",
        "hash-object",
        "index-pack",
        "init",
        "interpret-trailers",
        "log",
        "ls-files",
        "ls-remote",
        "ls-tree",
        "mailinfo",
        "mailsplit",
        "merge",
        "merge-base",
        "merge-file",
        "merge-tree",
        "mktag",
        "mktree",
        "multi-pack-index",
        "mv",
        "name-rev",
        "notes",
        "pack-objects",
        "pack-redundant",
        "pack-refs",
        "patch-id",
        "prune",
        "prune-packed",
        "pull",
        "push",
        "range-diff",
        "read-tree",
        "rebase",
        "reflog",
        "remote",
        "repack",
        "replace",
        "rerere",
        "reset",
        "restore",
        "rev-list",
        "rev-parse",
        "revert",
        "rm",
        "send-pack",
        "shortlog",
        "show",
        "show-branch",
        "show-index",
        "show-ref",
        "sparse-checkout",
        "stash",
        "status",
        "stripspace",
        "submodule",
        "switch",
        "symbolic-ref",
        "tag",
        "unpack-file",
        "unpack-objects",
        "update-index",
        "update-ref",
        "update-server-info",
        "var",
        "verify-commit",
        "verify-pack",
        "verify-tag",
        "version",
        "whatchanged",
        "worktree",
        "write-tree",
    }
)
# The actions a plain client runs of a subcommand that takes one as its first word that is not an option: every one
# but `submodule foreach` (a shell command in each submodule) and `bisect run` (a program at each step), `bisect
# replay` (a log of steps that may hold one), and `bisect visualize` and `view` (a viewer). Each refuses a word it does
# not list, and a subcommand with no action word runs, as git then prints its status or its usage.
PLAIN_ACTIONS = {
    "submodule": frozenset(
        {"add", "status", "init", "deinit", "update", "set-branch", "set-url", "summary", "sync", "absorbgitdirs"}
    ),
    "bisect": frozenset({"start", "bad", "good", "new", "old", "terms", "skip", "next", "reset", "log"}),
}


@dataclass(frozen=True)
class CarrierOptions:
    """A subcommand's options that start a command or a program the caller names: `long`, each the name a long option
    gives after its `--`, every abbreviation of which git accepts too, and `short`, alone or in a bundle of short
    options, where a letter of `valued` takes the rest of the bundle as its value."""

    long: frozenset[str]
    short: frozenset[str] = frozenset()
    valued: frozenset[str] = frozenset()


# git grep's option grammar, as `git grep -h` lists it, held once for every reader of a grep's words: the
# tree_readers validation policy and CARRIER_OPTIONS below. The long options that take the next word
# or a value after `=`; the letters that take the rest of their word when it holds more, as -A3 does, or else the next
# word, of which -e and -f give the pattern, a pattern and a file of them; the letter that takes only the rest of its
# word, as an optional pager; and ( and ), which group patterns as options spelled with no dash. GREP_VALUED spells
# every valued option as a word does alone.
GREP_VALUED_LONG = frozenset(
    {"--max-count", "--max-depth", "--threads", "--context", "--after-context", "--before-context"}
)
GREP_VALUED_SHORT = frozenset("efABCm")
GREP_PATTERN_SHORT = frozenset("ef")
GREP_OPTIONAL_SHORT = frozenset("O")
GREP_GROUPS = frozenset({"(", ")"})
GREP_VALUED = GREP_VALUED_LONG | {f"-{letter}" for letter in GREP_VALUED_SHORT}
# The options a plain client refuses, of the subcommands that take one, with every letter that takes a value bundled.
# Each long option is named without its `--`, as git's option tables name it.
CARRIER_OPTIONS = {
    "rebase": CarrierOptions(frozenset({"exec"}), frozenset("x"), frozenset("sXCSr")),
    "grep": CarrierOptions(frozenset({"open-files-in-pager"}), frozenset("O"), GREP_VALUED_SHORT),
    "fetch": CarrierOptions(frozenset({"upload-pack"})),
    "pull": CarrierOptions(frozenset({"upload-pack"})),
    "ls-remote": CarrierOptions(frozenset({"upload-pack", "exec"})),
    "fetch-pack": CarrierOptions(frozenset({"upload-pack", "exec"})),
    "push": CarrierOptions(frozenset({"receive-pack", "exec"})),
    "send-pack": CarrierOptions(frozenset({"receive-pack", "exec"})),
    "archive": CarrierOptions(frozenset({"exec"})),
    # The template option copies a folder's hooks into the new repository, and clone's config option sets them
    # before checkout.
    "clone": CarrierOptions(frozenset({"upload-pack", "template", "config"}), frozenset("uc"), frozenset("obj")),
    "init": CarrierOptions(frozenset({"template"})),
}

# git's own merge strategies. Any other name a strategy option gives makes git run `git-merge-<name>`, a program on
# PATH, so a plain client runs a strategy option only when it names one of these.
GIT_STRATEGIES = frozenset({"ort", "recursive", "resolve", "octopus", "ours", "subtree"})
# The subcommands that take a strategy option, read as CARRIER_OPTIONS are: the long `--strategy`, every abbreviation
# of it, and the short `-s` where the subcommand has one (cherry-pick's and revert's `-s` is `--signoff`), each
# letter of `valued` taking the rest of its bundle as its value, so an `s` after it is no strategy.
STRATEGY_OPTIONS = {
    "merge": CarrierOptions(frozenset({"strategy"}), frozenset("s"), frozenset("mFXS")),
    "pull": CarrierOptions(frozenset({"strategy"}), frozenset("s"), frozenset("XSrjo")),
    "rebase": CarrierOptions(frozenset({"strategy"}), frozenset("s"), frozenset("XCSrx")),
    "cherry-pick": CarrierOptions(frozenset({"strategy"})),
    "revert": CarrierOptions(frozenset({"strategy"})),
}
# The subcommands that take a remote's address, or store one that a later fetch or push uses. An address that starts
# `<transport>::`, or `<scheme>://` with a scheme outside GIT_TRANSPORTS, makes git run `git-remote-<transport>` or
# `git-remote-<scheme>`, a program on PATH, so a plain client refuses every word of these that spells one.
ADDRESS_SUBCOMMANDS = frozenset(
    {"archive", "clone", "fetch", "fetch-pack", "ls-remote", "pull", "push", "remote", "send-pack", "submodule"}
)
# The schemes git reads itself, or through a `git-remote-<scheme>` program of its own, as transport.c's transport_get
# does: every other one goes to an external helper.
GIT_TRANSPORTS = frozenset({"file", "git", "ssh", "git+ssh", "ssh+git", "http", "https", "ftp", "ftps"})
# An address's transport, as url.h's is_urlschemechar reads it: a letter or a digit, then letters, digits, `+`, `.`, and
# `-`, then `::` or `://`. git takes a digit first, looser than RFC 3986, so as not to break older remote helpers.
TRANSPORT_PREFIX = re.compile(r"([A-Za-z0-9][A-Za-z0-9+.-]*)(::|://)")
# How a plain client reads `git config`, which can write to a configuration file a setting the `-c` check refuses,
# for a later command to run: it is a read only where its action is `get` or `list`, or one of its options is one of
# CONFIG_READ_OPTIONS, each read after skipping the values of CONFIG_VALUE_OPTIONS, matched by any abbreviation, and
# of `-f`; every other form, `set`, `--add`, `--replace-all`, the legacy `<key> <value>`, and any form with `--file`,
# `--global`, or `--system`, is a write. A write naming a setting that names a program (`names_program`) or that
# includes another file (CONFIG_INCLUDE_SECTIONS) is refused, and so is every edit, which starts an editor, and every
# section rename, which can make a setting of one section another's. Skipping by prefix can only take a read for a
# write, which refuses more, never less.
# The settings, case-folded, whose value git takes as a remote's name, and, where no remote has that name, as an
# address (`foreign_address` reads it), so a value spelled as a foreign transport runs its helper.
REMOTE_KEYS = frozenset({"remote.pushdefault", "checkout.defaultremote"})
REMOTE_VARIABLES = frozenset({("branch", "remote"), ("branch", "pushremote")})
CONFIG_READ_ACTIONS = frozenset({"get", "list"})
CONFIG_READ_OPTIONS = frozenset(
    {"--get", "--get-all", "--get-regexp", "--get-urlmatch", "--get-color", "--get-colorbool", "--list", "-l"}
)
CONFIG_VALUE_OPTIONS = ("blob", "comment", "default", "file", "type", "url", "value")
CONFIG_REFUSED_ACTIONS = frozenset({"edit", "rename-section"})
CONFIG_REFUSED_OPTIONS = ("edit", "rename-section")
CONFIG_INCLUDE_SECTIONS = frozenset({"include", "includeif"})

# The settings on git's command line that name a program git starts, case-folded as git reads them: every key of a
# section in `PROGRAM_SECTIONS`, a whole key of `PROGRAM_KEYS`, such as `protocol.ext.allow`, which lets an `ext::`
# address run a command, and a variable of `PROGRAM_VARIABLES` in any subsection of its section, such as
# `diff.<driver>.textconv`. Read against every key `git help --config` lists on git 2.56: a `hook.<name>.command` runs
# its command as a hook does, `core.hooksPath` and `init.templateDir` name a folder whose hooks git runs, and
# `pull.twohead` and `pull.octopus` name a `git-merge-<strategy>` program, and so may a `branch.<name>.mergeOptions`
# that holds a strategy option; a remote's or a submodule's `url` and `pushurl`, and a `url.<base>.insteadOf` or
# `pushInsteadOf` that rewrites an address, may name a `git-remote-<transport>` program (TRANSPORT_PREFIX), so each is
# refused whatever its value. A `core.hooksPath` of exactly the null
# device (`NO_HOOKS`) names no folder, so it runs no hook, and a caller that must keep the user's hooks from running
# sets it so. An empty `core.fsmonitor` (`NO_MONITOR`) likewise runs no monitor on any git; a git before 2.36 reads
# `false` as a program's name. Left out, with the reason: `receive.procReceiveRefs`, which runs only the hooks folder's
# `proc-receive` and only in `receive-pack`, which a plain client refuses.
HOOKS_PATH = "core.hookspath"
NO_HOOKS = os.devnull
MONITOR = "core.fsmonitor"
NO_MONITOR = ""
PROGRAM_SECTIONS = frozenset(
    {
        "browser",
        "credential",
        "difftool",
        "filter",
        "gpg",
        "guitool",
        "hook",
        "instaweb",
        "man",
        "mergetool",
        "pager",
        "sendemail",
        "tar",
        "trailer",
        "web",
    }
)
PROGRAM_KEYS = frozenset(
    {
        "core.alternaterefscommand",
        "core.askpass",
        "core.editor",
        MONITOR,
        "core.gitproxy",
        HOOKS_PATH,
        "core.pager",
        "core.sshcommand",
        "diff.external",
        "diff.guitool",
        "diff.tool",
        "gc.recentobjectshook",
        "help.browser",
        "imap.tunnel",
        "init.templatedir",
        "interactive.difffilter",
        "merge.guitool",
        "merge.tool",
        "protocol.allow",
        "protocol.ext.allow",
        "pull.octopus",
        "pull.twohead",
        "sequence.editor",
        "uploadpack.packobjectshook",
    }
)
PROGRAM_VARIABLES = frozenset(
    {
        ("diff", "command"),
        ("diff", "textconv"),
        ("branch", "mergeoptions"),
        ("merge", "driver"),
        ("remote", "pushurl"),
        ("remote", "receivepack"),
        ("remote", "uploadpack"),
        ("remote", "url"),
        ("remote", "vcs"),
        ("submodule", "update"),
        ("submodule", "url"),
        ("url", "insteadof"),
        ("url", "pushinsteadof"),
    }
)
# A full object name, SHA-1 or SHA-256, as `rev-parse --verify` prints it.
OBJECT_NAME = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")

# The subcommands retried after a transient failure: each only reads from the remote, and a fetch cut off after it
# updated some refs leaves them where a second fetch of the same refspecs puts them, so a repeat is safe. `push` may
# have landed before its answer was lost, and `clone` runs through no skill's client, so neither is here.
RETRIED_SUBCOMMANDS = frozenset({"fetch", "ls-remote"})
# git's options that take their value as the next argument, so the subcommand is never read from a value: every one
# git.c reads that way.
GLOBAL_VALUE_OPTIONS = frozenset(
    {
        "-c",
        "-C",
        "--attr-source",
        "--config-env",
        "--git-dir",
        "--namespace",
        "--shallow-file",
        "--super-prefix",
        "--work-tree",
    }
)
# A dropped connection, a failed handshake, a host briefly not found, or a gateway briefly down clears in seconds; a
# longer outage should fail fast rather than hold a skill for minutes, leaving the rerun to the user.
TRANSIENT_RETRIES = 2
TRANSIENT_BASE_SECONDS = 2.0
# The lines git and its transports print themselves. A transient marker counts only on one of them, so the words in
# a line the remote sent (`remote:`) or a hook printed, such as a quoted commit message, never make a failure
# transient.
GIT_LINE_PREFIXES = ("fatal:", "error:", "fetch-pack:", "ssh:")
# Lowered markers of a transport failure that may clear on its own. Unlike gh's policy, a host git could not resolve
# is here: git looks the host up afresh on every fetch, and a lookup that fails while a network or VPN connection
# comes back is the commonest brief fault on a workstation; offline, the retries cost seconds.
TRANSIENT_MARKERS = (
    "rpc failed",
    "early eof",
    "unexpected disconnect",
    "remote end hung up",
    "could not resolve host",
    "connection reset",
    "connection was reset",
    "connection timed out",
    "failed to receive handshake",
    "gnutls_handshake() failed",
    "ssl_error_syscall",
    "returned error: 502",
    "returned error: 503",
    "returned error: 504",
)
# Lowered markers of an answer no retry changes: an unknown ref, a refused authentication, a missing repository, a
# bad object, a certificate problem, or any 4xx status. Read anywhere in stderr, the remote's lines included, and
# checked first, so a failure that names one is never retried whatever transport message comes with it.
PERMANENT_MARKERS = (
    "couldn't find remote ref",
    "authentication failed",
    "could not read username",
    "could not read password",
    "invalid username or password",
    "permission denied",
    "not found",
    "does not appear to be a git repository",
    "bad object",
    "not our ref",
    "ssl certificate problem",
    "returned error: 4",
)
# What tells a command that reached a remote but failed in the local repository from the remote's failure (see
# `local_failure`). In a repository whose git directory is a `.git` folder, as a clone's is, every local fault git
# reports while it writes what it fetched names the path it could not write, relative or absolute, inside that folder:
# a ref or its lock, FETCH_HEAD, a reflog, a pack or a temporary file beside it, the shallow file, the config.
LOCAL_GIT_PATH = re.compile(r"(?:^|[\s'\"/\\])\.git[/\\]")
# A URL a line quotes, such as the one `unable to access` names, whose path may hold `.git/` on the remote's side.
QUOTED_URL = re.compile(r"[a-z][a-z0-9+.-]*://\S*")
# A write git reports failing without a path, as its write_or_die does for a received pack (`fatal: write error:
# <reason>`), whatever the reason the file system gave: the remote cannot make a local write fail. A write to the
# remote fails too, but its line names the remote (`unable to write to remote`) or a connection fault, such as a
# broken pipe or a reset connection, and stays the remote's.
LOCAL_WRITE_FAILURE = re.compile(r"^(?:fatal|error): (?:write error|unable to write|could not write|failed to write)\b")
CONNECTION_FAULTS = ("remote", "broken pipe", "connection")
# Lowered markers of the other local faults git reports without such a path: a ref it could not lock or update in a
# git directory of another name, a temporary file it could not create, a file system that is full, over quota,
# read-only, or failing, a configuration file outside the repository it cannot parse or read, or a repository it
# refuses as another user's.
LOCAL_FAILURE_MARKERS = (
    "cannot lock ref",
    "unable to update local ref",
    "update_ref failed",
    "insufficient permission for adding an object",
    "unable to create temporary file",
    "no space left on device",
    "disk quota exceeded",
    "read-only file system",
    "input/output error",
    "bad config",
    "error occurred while reading the configuration files",
    "dubious ownership",
)
# Lowered text of git's own verdict that the remote end failed, or of a line that carries what the remote said. A
# remote's git, reached over ssh or a local path, writes its own `fatal:` lines into this stderr with no `remote:`
# before them, and git then says it could not read from the remote; over HTTP git says it could not access the URL,
# and quotes the remote's own message after `remote error:` or in an `RPC failed` line. Any of these makes the failure
# the remote's, whatever local-looking text the remote chose to send. `unable to access` is a verdict only before a
# quoted URL: git says the same of a local file it cannot read, such as `unable to access '.git/config'`. The other
# three name the remote or the HTTP transport, which no local file's failure does.
REMOTE_VERDICTS = re.compile(
    r"could not read from remote repository|remote error:|rpc failed|unable to access '[a-z][a-z0-9+.-]*://"
)


class GitError(RuntimeError):
    """A git command that could not run, did not finish, or failed, with its class in `kind`.

    `prerequisite` (git is not installed), `execution` (it could not start), `timeout`, `not_repository`, or `git`
    for any other failure. `stderr` is everything git wrote on stderr when it ran and failed, which the message gives
    as one bounded line (`failure_message`), so a reader of git's own lines reads them there.
    """

    def __init__(
        self, message: str, *, kind: GitErrorKind = "git", returncode: int | None = None, stderr: str | None = None
    ) -> None:
        super().__init__(message)
        self.kind: GitErrorKind = kind
        self.returncode = returncode  # git's exit code, when git ran and failed
        self.stderr = stderr

    @property
    def answered(self) -> bool:
        """Whether git ran and finished, so that the error is its answer about what it was asked, not that git is
        missing, could not start, or did not finish in time, which says nothing of it."""
        return self.kind not in {"prerequisite", "execution", "timeout"}

    def origin_failed(self, git_directory: str | Path | None) -> bool:
        """For a command that reaches a remote, such as a fetch or ls-remote: whether the remote is what failed. It did
        when the command did not finish in time, or when git ran and failed and none of its own lines names a fault
        in the local repository (`local_failure`). A git that is missing, could not start, could not end what it
        started, or found no repository, and a ref it could not lock or an object it could not write, say nothing of
        the remote. `git_directory` is the local repository's git directory, as GitClient.common_git_directory names
        it, so a fault git names only by a path inside it is local whatever the directory is called; a caller that
        reads no answered failure, or cannot learn the directory, passes None."""
        if self.kind == "timeout":
            return True
        return self.kind == "git" and not local_failure(
            str(self) if self.stderr is None else self.stderr, git_directory
        )


@dataclass(frozen=True)
class GitResult:
    returncode: int
    stdout: str
    stderr: str

    def output_bytes(self) -> bytes:
        """The exact bytes git printed on stdout."""
        return self.stdout.encode("utf-8", "surrogateescape")


Runner = Callable[[Sequence[str], float], GitResult]


class InputRunner(Protocol):
    """A runner that gives the command `input_bytes` as its whole stdin."""

    def __call__(self, command: Sequence[str], timeout: float, *, input_bytes: bytes) -> GitResult: ...


# The functions that start a command whose program tests/run_validation.py cannot read here, with the reason.
COMMANDS_ALLOWED = {
    "subprocess_runner": "GitClient's default runner, which runs the git commands GitClient builds; the policy "
    "reads every GitClient as running git",
    "isolated_runner": "the isolated GitClient's real runner, which passes the git commands GitClient builds to "
    "subprocess_runner with the isolated environment; the policy reads every GitClient as running git",
}


# The git the runner and `stream` found, kept so a run of many git commands looks it up once.
FOUND: Found = {}


def _located_git(command: Sequence[str]) -> list[str]:
    """`command` with git at the path the locator finds, or the prerequisite GitError when it finds none, the one
    place a missing Git is decided."""
    try:
        return located_command(command, kept=FOUND)
    except FileNotFoundError as exc:
        raise GitError(MISSING_GIT, kind="prerequisite") from exc


def subprocess_runner(
    command: Sequence[str],
    timeout: float,
    *,
    input_bytes: bytes | None = None,
    env: Mapping[str, str] | None = None,
    index_file: Path | None = None,
) -> GitResult:
    """Run a command through the bounded, non-interactive layer, its program at the path the locator finds,
    classifying why it could not run or finish.

    With `input_bytes`, the command's stdin is exactly those bytes and then closed. With `env`, that is its whole
    environment, and with `index_file`, that file is git's index, as `bounded_process.run_bounded` takes them. Every
    program the command started is ended with it, once it has finished or been killed. Only the locator finding no git
    is a missing Git: a FileNotFoundError from the run, such as a temporary file the runner cannot make, is a start that
    failed.
    """
    located = _located_git(command)
    tree = process_tree(hidden_window=True)
    try:
        if input_bytes is None:
            finished = run_bounded(located, timeout, env=env, tree=tree, index_file=index_file)
        else:
            finished = run_bounded(located, timeout, input_bytes=input_bytes, env=env, tree=tree, index_file=index_file)
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"{' '.join(command)} did not finish within {timeout:g} seconds", kind="timeout") from exc
    except TreeNotEnded as exc:
        raise GitError(_not_ended(command, exc), kind="execution") from exc
    except OSError as exc:
        raise GitError(f"Git could not be started: {exc}", kind="execution") from exc
    return GitResult(
        finished.returncode,
        finished.stdout.decode("utf-8", "surrogateescape"),
        finished.stderr.decode("utf-8", "replace"),
    )


def isolated_runner(command: Sequence[str], timeout: float, *, input_bytes: bytes | None = None) -> GitResult:
    """`subprocess_runner` with `bounded_process.isolated_git_environment`, the real runner of an isolated client."""
    return subprocess_runner(command, timeout, input_bytes=input_bytes, env=isolated_git_environment())


def _not_ended(command: Sequence[str], error: TreeNotEnded) -> str:
    """The message of a git command whose programs could not be ended."""
    return f"{' '.join(str(part) for part in command)} left programs it started that could not be ended: {error}"


def classify_failure(stderr: str) -> GitErrorKind:
    """The class of a git command that exited nonzero, from its stderr."""
    lowered = stderr.casefold()
    if any(marker in lowered for marker in NOT_REPOSITORY_MARKERS):
        return "not_repository"
    return "git"


def subcommand_index(arguments: Sequence[str]) -> int | None:
    """Where the git subcommand `arguments` run stands in them, after any of git's own options, or None when they
    name none."""
    index = 0
    while index < len(arguments):
        if arguments[index] in GLOBAL_VALUE_OPTIONS:
            index += 2
        elif not arguments[index].startswith("-"):
            return index
        else:
            index += 1
    return None


def subcommand(arguments: Sequence[str]) -> str | None:
    """The git subcommand `arguments` run, after any of git's own options, or None when they name none."""
    index = subcommand_index(arguments)
    return None if index is None else arguments[index]


def dashed_subcommand(program: str) -> str | None:
    """The subcommand git's dashed program runs, by the program's name, as `fetch` for git-fetch: git installs
    `git-<name>` for each of its commands and runs it as `git <name>`, with none of git's own options before the name.
    None for any other name, git's own included; the caller reads the name as it reads `git`'s, by its file name or as
    written."""
    name = program.removeprefix(DASHED_PROGRAM)
    return name if program.startswith(DASHED_PROGRAM) and name else None


def output_line(output: str) -> str:
    """The one line git wrote, with only the "\\n" that ends it taken off: never the spaces, tabs, or other
    characters str.strip() also drops, such as U+00A0 and U+2028, which a ref name or a path can hold."""
    return output.removesuffix("\n")


def nul_fields(listing: str, command: str) -> list[str]:
    """The fields of a git listing that ends every field with NUL, as `-z` and a format joined by NUL make git write
    one, or a GitError naming `command` when its last field has no NUL after it, as a listing cut short or another
    program's text has; an empty listing has none. The refusal names the listing by its end, on one bounded line."""
    fields = listing.split("\0")
    if fields.pop():
        raise GitError(f"{command} printed a listing this cannot read: {reason_line(listing, end=True)}")
    return fields


def nul_records(listing: str, width: int, command: str) -> list[tuple[str, ...]]:
    """The records of a git listing whose every record is `width` fields, each ended with NUL, as a log whose format
    joins `width` fields with %x00 prints one with `-z`, or a GitError naming `command` when a field has no NUL after
    it or the fields make no whole number of records, so a record cut short is never paired with the next."""
    fields = nul_fields(listing, command)
    if len(fields) % width:
        raise GitError(f"{command} printed a listing this cannot read: {reason_line(listing, end=True)}")
    return [tuple(fields[start : start + width]) for start in range(0, len(fields), width)]


def path_lines(paths: Iterable[str]) -> bytes:
    """The stdin of a git command that reads its paths there, one to a line, as `hash-object --stdin-paths` does, so no
    command line limits how many it is given. Each path, as git printed it, is quoted as git quotes one, since a line
    holds no line break, and git reads a line that starts with a quote as quoted and drops a carriage return that ends
    one."""
    lines = (path.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") for path in paths)
    return "".join(f'"{line}"\n' for line in lines).encode("utf-8", "surrogateescape")


def command_name(arguments: Sequence[str]) -> str:
    """`git` and the subcommand `arguments` run, past git's own options, the name a failure is labelled with; `git`
    alone when they name none."""
    return " ".join(["git", *filter(None, [subcommand(arguments)])])


def failure_message(arguments: Sequence[str], result: GitResult) -> str:
    """What a failed `git <arguments>` says, on one bounded line: git's stderr as `reason_line` gives it, or, when it
    printed none, the subcommand and the exit code. A caller that reads git's own lines reads `result.stderr`."""
    return (
        reason_line(result.stderr)
        or f"{command_name(arguments)} failed with exit code {stated_exit(result.returncode)}"
    )


def failure(arguments: Sequence[str], result: GitResult, message: str | None = None) -> GitError:
    """The classified GitError a failed `git <arguments>` raises, with git's whole stderr kept on it; `message` in
    place of `failure_message`'s when the caller words it."""
    return GitError(
        failure_message(arguments, result) if message is None else message,
        kind=classify_failure(result.stderr),
        returncode=result.returncode,
        stderr=result.stderr,
    )


def transient_failure(result: GitResult) -> bool:
    """Whether a git command's result is a transport failure that may clear on its own.

    A zero exit is an answer. A failure is transient when one of git's own lines names a transient fault and no line
    names a permanent one.
    """
    if result.returncode == 0:
        return False
    lowered = result.stderr.casefold()
    if any(marker in lowered for marker in PERMANENT_MARKERS):
        return False
    # git's progress meter rewrites its line after a lone CR, so a line of git's own may follow one, as a terminal
    # shows it; a line separator ends no line.
    own = [line for line in text_lines(lowered) if line.lstrip().startswith(GIT_LINE_PREFIXES)]
    return any(marker in line for line in own for marker in TRANSIENT_MARKERS)


def local_failure(stderr: str, git_directory: str | Path | None) -> bool:
    """Whether a failed command's stderr names a fault of the local repository rather than of a remote.

    It does when git gives no verdict that the remote failed (`REMOTE_VERDICTS`) and one of git's own `fatal:` or
    `error:` lines, a URL it quotes left out, names a path inside a `.git` folder or inside `git_directory`, the
    local repository's git directory as git names it, which lets a separate or bare git directory of any name be
    read; reports a write that failed and names neither the remote nor a connection fault (`LOCAL_WRITE_FAILURE`); or
    holds a `LOCAL_FAILURE_MARKERS` marker. A path is compared in any case and with either slash. A `remote:` line is
    never git's own. What a remote cannot be kept from is a transfer it breaks after writing local-looking lines of
    its own, with none of git's verdicts after them: that failure reads as local, and either reading stops the
    caller. Given no `git_directory`, a git directory not called `.git` is read only by the markers, and so is a file
    git names relative to the folder it runs in when that folder is the git directory, as it names `'FETCH_HEAD'` in a
    bare repository it runs at the top of, since a relative word such as `'origin'` names no path there.
    """
    lowered = stderr.casefold()
    if REMOTE_VERDICTS.search(lowered):
        return False
    inside = None if git_directory is None else str(git_directory).replace("\\", "/").rstrip("/").casefold()
    # As transient_failure reads them: a line of git's own may follow its progress meter's lone CR.
    own = [line.lstrip() for line in text_lines(lowered) if line.lstrip().startswith(("fatal:", "error:"))]
    return any(
        LOCAL_GIT_PATH.search(QUOTED_URL.sub("", line))
        or (bool(inside) and f"{inside}/" in QUOTED_URL.sub("", line).replace("\\", "/"))
        or (LOCAL_WRITE_FAILURE.match(line) is not None and not any(fault in line for fault in CONNECTION_FAULTS))
        or any(marker in line for marker in LOCAL_FAILURE_MARKERS)
        for line in own
    )


def transient_wait(retry: int) -> float:
    """The wait before transient retry `retry`, counted from 0, doubling from `TRANSIENT_BASE_SECONDS`."""
    return TRANSIENT_BASE_SECONDS * 2.0**retry


def _gave_up(result: GitResult, retries: int, why: str = "") -> GitResult:
    """`result` with the retries spent on it named on a line after git's own stderr."""
    stderr = result.stderr if result.stderr.endswith("\n") or not result.stderr else result.stderr + "\n"
    note = f"gave up after {retries} {'retry' if retries == 1 else 'retries'}{why}"
    return GitResult(result.returncode, result.stdout, f"{stderr}({note})\n")


def reads_no_repository(arguments: Sequence[str]) -> bool:
    """Whether `arguments` run a subcommand in `ISOLATED_SUBCOMMANDS` with any later argument in `NO_INDEX_SPELLINGS`,
    wherever it stands: before or after a pattern, a revision, or `--`. No option grammar is read, so no spelling git
    takes for the option is passed over."""
    index = subcommand_index(arguments)
    return (
        index is not None
        and arguments[index] in ISOLATED_SUBCOMMANDS
        and any(argument in NO_INDEX_SPELLINGS for argument in arguments[index + 1 :])
    )


def configured_settings(arguments: Sequence[str]) -> list[tuple[str, str | None]]:
    """The name, case-folded, and the value of each setting a `-c` or `--config-env` among git's own options in
    `arguments` makes, in either spelling: the setting as the next word or attached after `=`. The value is None where
    the command line does not hold it: a `-c <name>` with no `=`, which git reads as true, and every `--config-env`,
    whose value an environment variable holds."""
    end = subcommand_index(arguments)
    index, settings = 0, []
    while index < (len(arguments) if end is None else end):
        argument = arguments[index]
        option, attached, value = argument.partition("=")
        if argument in CONFIGURATION_OPTIONS and index + 1 < len(arguments):
            name, equals, given = arguments[index + 1].partition("=")
            settings.append((name.casefold(), given if equals and argument == "-c" else None))
        elif attached and option == "--config-env":
            settings.append((value.partition("=")[0].casefold(), None))
        index += 2 if argument in GLOBAL_VALUE_OPTIONS else 1
    return settings


def configured_keys(arguments: Sequence[str]) -> list[str]:
    """The name, case-folded, of each setting `configured_settings` reads in `arguments`."""
    return [key for key, _ in configured_settings(arguments)]


def starts_configured_program(key: str, value: str | None) -> bool:
    """Whether the setting `key`, case-folded, set to `value` (None when the command line does not hold it), names a
    program git starts: `names_program`, but a `core.hooksPath` of exactly the null device (`NO_HOOKS`), which names
    no folder of hooks and so runs none, and an empty `core.fsmonitor` (`NO_MONITOR`), and a setting `names_remote`
    reads whose value `foreign_address` reads as an address, or that the command line does not hold, since git takes a
    remote name no remote has as an address."""
    if names_remote(key) and (value is None or foreign_address([value]) is not None):
        return True
    return names_program(key) and (key, value) not in {(HOOKS_PATH, NO_HOOKS), (MONITOR, NO_MONITOR)}


def names_remote(key: str) -> bool:
    """Whether the case-folded setting `key` names a remote: one of REMOTE_KEYS, or a variable of
    REMOTE_VARIABLES in any subsection of its section, such as `branch.<name>.remote`."""
    section, _, rest = key.partition(".")
    variable = rest.rpartition(".")[2]
    return key in REMOTE_KEYS or (rest != variable and (section, variable) in REMOTE_VARIABLES)


def defines_alias(arguments: Sequence[str]) -> bool:
    """Whether `arguments` set, among git's own options, anything that can make the command line run another
    subcommand than it names, a key in a section of `ALIAS_SECTIONS` or one of `SUBCOMMAND_KEYS`, or name another
    folder of git programs with `--exec-path=`."""
    end = subcommand_index(arguments)
    own = arguments if end is None else arguments[:end]
    return any(
        key.partition(".")[0] in ALIAS_SECTIONS or key in SUBCOMMAND_KEYS for key in configured_keys(arguments)
    ) or any(argument.startswith(EXEC_PATH_OPTION) for argument in own)


def names_program(key: str) -> bool:
    """Whether the case-folded setting `key` names a program git starts: see `PROGRAM_SECTIONS`."""
    section, _, rest = key.partition(".")
    variable = rest.rpartition(".")[2]
    subsection = rest != variable
    return (
        section in PROGRAM_SECTIONS or key in PROGRAM_KEYS or (subsection and (section, variable) in PROGRAM_VARIABLES)
    )


def carried_option(words: Sequence[str], options: CarrierOptions) -> str | None:
    """The first of `words` that spells one of `options`, or None: a long option or any abbreviation of one, before
    an `=` and its value, or a bundle of short options holding a carrier letter before any letter that takes the rest
    as its value. Every word is read, wherever it stands, so no spelling git takes is passed over; a value spelled like
    one is refused too."""
    for word in words:
        if word.startswith("--"):
            name = word.partition("=")[0].removeprefix("--")
            if name and any(option.startswith(name) for option in options.long):
                return word
            continue
        if not word.startswith("-"):
            continue
        for letter in word[1:]:
            if letter in options.short:
                return word
            if letter in options.valued:
                break
    return None


def strategy_value(words: Sequence[str], index: int, options: CarrierOptions) -> tuple[bool, str | None]:
    """Whether `words[index]` spells one of the strategy `options`, as `carried_option` reads a carrier, and the
    strategy it gives: attached after `=` or after the letter, or the next word, None where there is none."""
    word = words[index]
    following = words[index + 1] if index + 1 < len(words) else None
    if word.startswith("--"):
        name, attached, given = word.removeprefix("--").partition("=")
        if name and any(option.startswith(name) for option in options.long):
            return True, given if attached else following
        return False, None
    if not word.startswith("-"):
        return False, None
    for position, letter in enumerate(word[1:], start=2):
        if letter in options.short:
            return True, word[position:] or following
        if letter in options.valued:
            break
    return False, None


def foreign_strategy(words: Sequence[str], options: CarrierOptions) -> str | None:
    """The first of `words` that spells a strategy option of `options` naming no strategy of `GIT_STRATEGIES`, or
    None. Every word is read, wherever it stands, as `carried_option` reads them, so a value spelled like one is
    refused too, and so is an option with no strategy after it."""
    for index, word in enumerate(words):
        spelled, strategy = strategy_value(words, index, options)
        if spelled and strategy not in GIT_STRATEGIES:
            return word
    return None


def foreign_address(words: Sequence[str]) -> str | None:
    """The first of `words` that is, or attaches after a long option's `=`, an address whose transport git hands to a
    `git-remote-<transport>` program (`TRANSPORT_PREFIX`): any `<transport>::` address, and a `<scheme>://` one whose
    scheme is outside `GIT_TRANSPORTS`; None where there is none. Every word is read, so a refspec, a path, or a value
    spelled like one is refused too."""
    for word in words:
        spellings = [word, word.partition("=")[2]] if word.startswith("--") else [word]
        for spelling in spellings:
            match = TRANSPORT_PREFIX.match(spelling)
            if match and (match[2] == "::" or match[1] not in GIT_TRANSPORTS):
                return word
    return None


def config_words(words: Sequence[str]) -> tuple[list[str], list[str]]:
    """`git config`'s words after the subcommand, as its options and its other words, past the value each of
    CONFIG_VALUE_OPTIONS, by any abbreviation, and `-f`, alone or ending a bundle, takes as the next word."""
    options: list[str] = []
    others: list[str] = []
    index = 0
    while index < len(words):
        word = words[index]
        index += 1
        if word.startswith("--"):
            options.append(word)
            name, attached, _ = word.removeprefix("--").partition("=")
            if name and not attached and any(option.startswith(name) for option in CONFIG_VALUE_OPTIONS):
                index += 1
        elif word.startswith("-") and len(word) > 1:
            options.append(word)
            index += 1 if word.endswith("f") else 0
        else:
            others.append(word)
    return options, others


def config_refusal(words: Sequence[str]) -> str | None:
    """What in `git config`'s words after the subcommand makes it start a program or write a setting a later command
    would start one by, or None: an edit or a section rename in any spelling (CONFIG_REFUSED_ACTIONS,
    CONFIG_REFUSED_OPTIONS), or a write, as CONFIG_READ_ACTIONS says one is told from a read, of a word naming a setting
    `names_program` reads as one, or one in CONFIG_INCLUDE_SECTIONS, or of a setting `names_remote` reads with no word
    after it or one `foreign_address` reads as an address. Every word that is no option is read as a setting's name,
    so a value spelled like one is refused too."""
    options, others = config_words(words)
    for option in options:
        name = option.removeprefix("--").partition("=")[0]
        if option.startswith("--") and bool(name) and any(o.startswith(name) for o in CONFIG_REFUSED_OPTIONS):
            return option
        if not option.startswith("--") and "e" in option[1:]:
            return option
    if others and others[0] in CONFIG_REFUSED_ACTIONS:
        return others[0]
    if (others and others[0] in CONFIG_READ_ACTIONS) or any(option in CONFIG_READ_OPTIONS for option in options):
        return None
    for position, word in enumerate(others):
        key = word.partition("=")[0].casefold()
        if names_program(key) or key.partition(".")[0] in CONFIG_INCLUDE_SECTIONS:
            return word
        values = others[position + 1 :]
        if names_remote(key) and (not values or foreign_address(values) is not None):
            return word
    return None


def help_spelling(arguments: Sequence[str], index: int | None) -> str | None:
    """The spelling in `arguments`, whose subcommand stands at `index`, that git turns into `git help`, which starts a
    viewer or a browser, or None: `--help` or `-h` among git's own options, before the subcommand, and `--help`, or
    its abbreviation `--hel`, anywhere after it. git.c reads one right after the subcommand as `git help <subcommand>`,
    and a command that parses its own options may do the same further on, so every one is refused. A `-h` after the
    subcommand is the subcommand's own option, such as `grep -h`, or prints its usage, and starts nothing."""
    position = 0
    while position < (len(arguments) if index is None else index):
        if arguments[position] in HELP_OPTIONS:
            return f"git {arguments[position]}"
        position += 2 if arguments[position] in GLOBAL_VALUE_OPTIONS else 1
    if index is not None:
        word = next((word for word in arguments[index + 1 :] if word in HELP_SPELLINGS), None)
        if word is not None:
            return f"git {arguments[index]} {word}"
    return None


def starts_unread_program(arguments: Sequence[str]) -> str | None:
    """What in `arguments` makes git start a command or a program whose git calls a plain client cannot read, or
    None: a setting on git's own command line that names one (`names_program`), a spelling git reads as `git help`
    (`help_spelling`), a subcommand outside `PLAIN_SUBCOMMANDS`, an action outside `PLAIN_ACTIONS`, an option of
    `CARRIER_OPTIONS`, a strategy option naming no strategy of git's own (`foreign_strategy`), an address whose
    transport runs a `git-remote-<transport>` program (`foreign_address`), or a `git config` that edits, renames a
    section, or writes a setting naming a program (`config_refusal`)."""
    key = next((key for key, value in configured_settings(arguments) if starts_configured_program(key, value)), None)
    if key is not None:
        return f"the setting {key}"
    index = subcommand_index(arguments)
    helped = help_spelling(arguments, index)
    if helped is not None:
        return helped
    if index is None:
        return None
    name, rest = arguments[index], arguments[index + 1 :]
    if name not in PLAIN_SUBCOMMANDS:
        return f"git {name}"
    action = next((word for word in rest if not word.startswith("-")), None)
    if name in PLAIN_ACTIONS and action is not None and action not in PLAIN_ACTIONS[name]:
        return f"git {name} {action}"
    option = carried_option(rest, CARRIER_OPTIONS[name]) if name in CARRIER_OPTIONS else None
    if option is None and name in STRATEGY_OPTIONS:
        option = foreign_strategy(rest, STRATEGY_OPTIONS[name])
    if option is None and name in ADDRESS_SUBCOMMANDS:
        option = foreign_address(rest)
    if option is None and name == "config":
        option = config_refusal(rest)
    return None if option is None else f"git {name} {option}"


def _command(arguments: Sequence[str], directory: str | Path | None, *, isolated: bool) -> list[str]:
    return [
        "git",
        *([NO_REPOSITORY] if isolated else []),
        *(["-C", str(directory)] if directory is not None else []),
        *arguments,
    ]


class GitStream:
    """A running git command's pipes: requests go to `stdin`, and each read waits at most the idle timeout."""

    def __init__(self, running: Streaming) -> None:
        self._running = running
        self.stdin: IO[bytes] = running.stdin

    def read(self, size: int) -> bytes:
        """The next `size` bytes of output, fewer only at its end."""
        return self._bounded(lambda: self._running.read(size), "gave no output for")

    def readline(self, limit: int | None = None) -> bytes:
        """The next line of output with its newline, or what is left at its end; with `limit`, at most that many
        bytes of it, leaving the rest of a longer line to the next read."""
        return self._bounded(lambda: self._running.readline(limit), "gave no output for")

    def wait(self) -> int:
        """The exit status once git has exited, or a `timeout` GitError when it has not exited within the idle
        timeout."""
        return self._bounded(self._running.wait, "had not exited after")

    def stderr(self) -> str:
        """The start of what git has written to stderr so far, at most the REASON_BYTES a reason is taken from, with
        each byte that is not UTF-8 as U+FFFD."""
        return self._running.errors(REASON_BYTES).decode("utf-8", "replace")

    def _bounded(self, call: Callable[[], T], waited: str) -> T:
        """`call`'s answer, or a `timeout` GitError naming what git `waited` through the time limit doing."""
        try:
            return call()
        except subprocess.TimeoutExpired as exc:
            command = " ".join(str(part) for part in exc.cmd) if isinstance(exc.cmd, list) else str(exc.cmd)
            raise GitError(f"{command} {waited} {exc.timeout:g} seconds", kind="timeout") from exc


def _refuse_input(command: Sequence[str], timeout: float, *, input_bytes: bytes) -> GitResult:
    raise TypeError("this GitClient was given a runner but no input_runner, so it takes no input_bytes")


class GitClient:
    """Runs git within a time limit, with no stdin but input given up front and no prompt, and classifies its
    failures.

    `input_runner` runs the calls given `input_bytes`. It defaults to the real runner only while `runner` is the real
    runner too, so a client built on a test's runner never reaches real git through a call with input. `sleeper`
    makes the waits between retries, and `clock` measures what is left of a call's time limit.

    With `isolated`, every command names `NO_REPOSITORY`, and the real runners and `stream` start it with
    `bounded_process.isolated_git_environment`, as the module's docstring describes; such a client takes only the real
    runners, and refuses another with a TypeError. Without it, a command `reads_no_repository` names is refused with a
    ValueError before git starts, and so is one `defines_alias` or `starts_unread_program` names. `run`, `output`, and
    `stream` take a search's `pattern` apart from its arguments and give it to git as `-e <pattern>` right after the
    subcommand, where the refusal never reads it.
    """

    def __init__(
        self,
        runner: Runner = subprocess_runner,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        input_runner: InputRunner | None = None,
        sleeper: Callable[[float], None] | None = None,
        clock: Callable[[], float] | None = None,
        isolated: bool = False,
    ) -> None:
        if isolated and (runner is not subprocess_runner or input_runner not in {None, subprocess_runner}):
            raise TypeError(
                "an isolated GitClient starts git itself, with the isolated environment, so it takes no runner"
            )
        self.isolated = isolated
        self.runner: Runner = isolated_runner if isolated else runner
        if input_runner is None:
            input_runner = subprocess_runner if runner is subprocess_runner else _refuse_input
        self.input_runner: InputRunner = isolated_runner if isolated else input_runner
        self.timeout = timeout
        # Looked up per client, so a test that patches time.sleep reaches a client built deep inside a call.
        self.sleeper = sleeper or time.sleep
        self.clock = clock or time.monotonic

    def run(
        self,
        arguments: Sequence[str],
        *,
        directory: str | Path | None = None,
        timeout: float | None = None,
        input_bytes: bytes | None = None,
        pattern: str | None = None,
    ) -> GitResult:
        """Run `git <arguments>`, in `directory` when given (as `git -C`), and return its result whatever its exit.

        With `input_bytes`, git's stdin is exactly those bytes and then closed, through `input_runner`.
        Raises GitError when git is missing, cannot start, or does not finish within `timeout` (the client's default
        when None). A subcommand in `RETRIED_SUBCOMMANDS` that fails transiently runs again within that limit: the
        result is the last attempt's, and one that outlasts the retries names them on its stderr.
        """
        command = self._command(arguments, directory, pattern)
        limit = self.timeout if timeout is None else timeout

        def attempt(seconds: float) -> GitResult:
            if input_bytes is None:
                return self.runner(command, seconds)
            return self.input_runner(command, seconds, input_bytes=input_bytes)

        if subcommand(arguments) not in RETRIED_SUBCOMMANDS:
            return attempt(limit)
        return self._retried(attempt, limit)

    def _command(self, arguments: Sequence[str], directory: str | Path | None, pattern: str | None) -> list[str]:
        """The command line of `git <arguments>` in `directory` on this client, with `-e <pattern>` right after the
        subcommand when given, or a ValueError for a command only an isolated client runs or a pattern with no
        subcommand to follow."""
        if not self.isolated and reads_no_repository(arguments):
            raise ValueError(
                "git grep, diff, or difftool --no-index reads files no repository holds; "
                "run it on GitClient(isolated=True)"
            )
        if not self.isolated and defines_alias(arguments):
            raise ValueError(
                "an alias, autocorrection, or a folder of git programs set on git's command line can run grep, "
                "diff, or difftool --no-index unseen; "
                "run it on GitClient(isolated=True)"
            )
        unread = None if self.isolated else starts_unread_program(arguments)
        if unread is not None:
            raise ValueError(
                f"{flat_text(unread)} starts a command or a program whose git calls a plain GitClient cannot read, "
                "so it refuses it"
            )
        given = list(arguments)
        if pattern is not None:
            index = subcommand_index(given)
            if index is None:
                raise ValueError("a pattern needs a subcommand to follow")
            given[index + 1 : index + 1] = ["-e", pattern]
        return _command(given, directory, isolated=self.isolated)

    def _retried(self, attempt: Callable[[float], GitResult], limit: float) -> GitResult:
        """Run `attempt` with the whole limit, then retry a transient failure with what is left of it.

        A wait that would leave no time is not made, and a retry that runs out the time left gives back the failure
        before it, so the call never runs longer than `limit`. A first attempt that runs out the limit still raises.
        """
        started = self.clock()
        result = attempt(limit)
        retries = 0
        while transient_failure(result):
            if retries == TRANSIENT_RETRIES:
                return _gave_up(result, retries)
            wait = transient_wait(retries)
            if limit - (self.clock() - started) <= wait:
                return _gave_up(result, retries, f": its {limit:g}-second time limit left no room for another")
            self.sleeper(wait)
            retries += 1
            try:
                result = attempt(limit - (self.clock() - started))
            except GitError as exc:
                if exc.kind != "timeout":
                    raise
                return _gave_up(result, retries, f": it ran out its {limit:g}-second time limit")
        return result

    def output(
        self,
        arguments: Sequence[str],
        *,
        directory: str | Path | None = None,
        timeout: float | None = None,
        input_bytes: bytes | None = None,
        pattern: str | None = None,
    ) -> str:
        """Run `git <arguments>` as `run` does and return its stdout; a nonzero exit raises a classified GitError."""
        result = self.run(arguments, directory=directory, timeout=timeout, input_bytes=input_bytes, pattern=pattern)
        if result.returncode != 0:
            raise failure(arguments, result)
        return result.stdout

    def names(
        self, arguments: Sequence[str], *, directory: str | Path | None = None, timeout: float | None = None
    ) -> list[str]:
        """The fields a name-listing command prints, such as `diff --name-only`, `diff --name-status`, `ls-files`,
        `ls-tree`, or `status --porcelain`, each exactly as git holds it.

        Runs the command as `output` does with `-z` after its subcommand, so git neither quotes a name holding a
        non-ASCII byte or a newline nor ends a field on a byte a name can hold, and splits on NUL, the one byte git
        refuses in a name, refusing a listing whose last name no NUL ends (`nul_fields`). Fields come in the order git
        prints them, in the command's own shape: `diff --name-status` gives a status as a field of its own, before its
        path or a rename's two, while `status --porcelain` gives its two-letter status, a space, and the path in one
        field, followed by a rename's original path in another.
        """
        index = subcommand_index(arguments)
        position = len(arguments) if index is None else index + 1
        command = list(arguments) if "-z" in arguments else [*arguments[:position], "-z", *arguments[position:]]
        return nul_fields(self.output(command, directory=directory, timeout=timeout), command_name(command))

    def rev_parse_paths(
        self, options: Sequence[str], *, directory: str | Path, timeout: float | None = None
    ) -> list[Path] | None:
        """The absolute path `git rev-parse` names for `directory` for each of `options`, in order, such as
        `--show-toplevel` (the root of its checkout or worktree) or `--git-common-dir` (the Git directory every
        worktree of it shares), within `timeout`, the client's own limit unless the caller names one.

        None only when git answers that `directory` lies in no repository. Every other failure, such as a checkout
        whose ownership git doubts or whose configuration it cannot parse, raises GitError with git's reason, and so
        does an answer that is not one path for each option.
        """
        try:
            output = self.output(
                ["rev-parse", "--path-format=absolute", *options], directory=directory, timeout=timeout
            )
        except GitError as exc:
            if exc.kind == "not_repository":
                return None
            raise
        paths = output_lines(output)
        if len(paths) != len(options) or not all(paths):
            raise GitError(
                f"git rev-parse answered {flat_text(output)!r} for {' '.join(options)} in {directory}, "
                "not one path for each"
            )
        return [Path(path) for path in paths]

    def rev_parse_path(self, option: str, *, directory: str | Path, timeout: float | None = None) -> Path | None:
        """The absolute path `git rev-parse <option>` names for `directory`; see `rev_parse_paths`."""
        paths = self.rev_parse_paths([option], directory=directory, timeout=timeout)
        return None if paths is None else paths[0]

    def common_git_directory(self, *, directory: str | Path, timeout: float | None = None) -> Path | None:
        """The git directory every worktree of `directory`'s repository shares, which holds each worktree's own, as
        git names it in its own lines, every link resolved: what GitError.origin_failed reads a local fault by. None
        when git names none or fails, so a second failure, read while a first is classified, never hides the first.
        `timeout` is the caller's limit for the lookup, the client's own unless it names one, so a lookup made while
        a failure is classified keeps the limit the failed command had."""
        try:
            return self.rev_parse_path("--git-common-dir", directory=directory, timeout=timeout)
        except GitError:
            return None

    def quiet_output(
        self,
        arguments: Sequence[str],
        *,
        directory: str | Path | None = None,
        timeout: float | None = None,
        input_bytes: bytes | None = None,
    ) -> str | None:
        """The stdout of a git command run with `--quiet`, such as `rev-parse --verify --quiet`, or None when it exits
        1 and prints nothing on stderr, which such a command, `grep` and `merge-base --is-ancestor` among them, does
        only when what it reads is not there. `input_bytes` is its stdin, as for `run`.

        Any other failure is git's, such as a broken ref it warns about or a configuration it cannot parse, and raises
        a classified GitError with git's reason.
        """
        result = self.run(arguments, directory=directory, timeout=timeout, input_bytes=input_bytes)
        if result.returncode == 0:
            return result.stdout
        if result.returncode == 1 and not result.stderr.strip():
            return None
        raise failure(arguments, result)

    def commit_of(self, reference: str, *, directory: str | Path) -> str | None:
        """The full name of the commit `reference` names in `directory`'s repository, or None when git answers that it
        names none; see `quiet_output`. An answer that is not one object name raises GitError. `rev-parse --verify
        --quiet` answers a ref whose object, or a tag's object on the way down from it, the repository does not hold
        as it answers an absent one, so where it names no commit, `_refuse_missing` asks whether that is why. A limit:
        git answers an expression past such a ref, as `<ref>~1`, as it answers one past an absent ref, so it reads as
        absent."""
        commit = self._object_of(f"{reference}^{{commit}}", directory)
        if commit is None:
            self._refuse_missing(reference, directory)
        return commit

    def ref_commit(self, ref: str, *, directory: str | Path) -> str | None:
        """The full name of the commit the ref whose full name is `ref` names, read by that name alone, or None when
        git holds no ref of exactly that name. `commit_of` alone, where `ref` is absent, goes on to `refs/<ref>`,
        `refs/tags/<ref>`, `refs/heads/<ref>`, and `refs/remotes/<ref>`, so a branch or a tag named `refs/heads/main`
        would stand in for an absent `main`. `show-ref --verify` reads the name alone but answers a broken ref as it
        answers an absent one, so it only confirms the name of what `commit_of`, which names a broken ref, found. Where
        a broken `ref` stands beside a lookalike, `commit_of` warns and answers with the lookalike's commit, and
        `show-ref` answers absent; so `ref` reads as absent only when `for-each-ref`, given its name, warns of nothing
        and lists no ref of that name, and otherwise raises GitError with git's warning. Where `commit_of` finds no
        commit, `show-ref` asks whether `ref` is there all the same, naming a tree or a blob as a tag may, and a ref
        that is there raises GitError saying it names no commit, so it never reads as absent. A failure of any of the
        three raises GitError, the second's and third's messages naming their command."""
        commit = self.commit_of(ref, directory=directory)
        arguments = ["show-ref", "--verify", "--quiet", "--end-of-options", ref]
        try:
            exact = self.quiet_output(arguments, directory=directory)
        except GitError as exc:
            raise GitError(f"git show-ref: {exc}", kind=exc.kind, returncode=exc.returncode, stderr=exc.stderr) from exc
        if commit is None:
            if exact is not None:
                raise GitError(f"{flat_text(ref)} names no commit")
            return None
        if exact is not None:
            return commit
        listing = ["for-each-ref", "--format=%(refname)", "--end-of-options", ref]
        result = self.run(listing, directory=directory)
        if result.returncode != 0:
            raise failure(listing, result, f"git for-each-ref: {failure_message(listing, result)}")
        if result.stderr.strip() or ref in output_lines(result.stdout):
            found = reason_line(result.stderr) or f"it lists {ref}, which show-ref --verify did not find"
            raise GitError(f"git for-each-ref: {found}")
        return None

    def file_at(self, commit: str, path: str, *, directory: str | Path) -> bytes | None:
        """The bytes of the file at `path` in `commit`, or None when git answers that `commit` holds nothing there or
        is no commit it knows; see `quiet_output`. Where git names nothing there, `_refuse_missing` asks whether
        `commit` is a ref whose object the repository does not hold, which raises GitError as `commit_of` does. A path
        that names a folder, and any other failure, raise GitError."""
        name = self._object_of(f"{commit}:{path}", directory)
        if name is None:
            self._refuse_missing(commit, directory)
            return None
        arguments = ["cat-file", "blob", name]
        result = self.run(arguments, directory=directory)
        if result.returncode != 0:
            raise failure(arguments, result, f"{commit}:{path}: {failure_message(arguments, result)}")
        return result.output_bytes()

    def _refuse_missing(self, reference: str, directory: str | Path) -> None:
        """Raises GitError where `reference` is a ref, HEAD included, from which an object the repository does not
        hold is on the way down: the ref's own object, or a tag's. A rev-parse asks which ref, if any, `reference`
        names, and where it names one, a second asks for the object its tags peel down to (`^{}`), which git finds
        only where it holds each object on the way; git's own message, as `missing object referenced by`, raises as
        itself. An object name, which no ref is, and a ref whose objects git holds, a tree or a blob among them, pass,
        so the caller's None stands."""
        arguments = ["rev-parse", "--verify", "--quiet", "--symbolic-full-name", "--end-of-options", reference]
        ref = output_line(self.quiet_output(arguments, directory=directory) or "")
        if ref and self._object_of(f"{reference}^{{}}", directory) is None:
            raise GitError(f"{reference} names {flat_text(ref)}, which leads to an object the repository does not hold")

    def _object_of(self, name: str, directory: str | Path) -> str | None:
        """The object name `git rev-parse --verify --quiet` gives `name`, or None when it names nothing."""
        output = self.quiet_output(["rev-parse", "--verify", "--quiet", "--end-of-options", name], directory=directory)
        if output is None:
            return None
        found = output.strip()
        if not OBJECT_NAME.fullmatch(found):
            raise GitError(f"git rev-parse --verify answered {flat_text(found)!r} for {name}, not one object name")
        return found

    @contextmanager
    def stream(
        self,
        arguments: Sequence[str],
        *,
        directory: str | Path | None = None,
        idle_timeout: float | None = None,
        pattern: str | None = None,
        match_bytes: bool = False,
    ) -> Iterator[GitStream]:
        """Start `git <arguments>` with a pipe for requests, and stop it on leaving the block; `pattern` as `run`
        takes it. With `match_bytes`, git runs in the C locale, so a search matches bytes whatever locale the
        environment sets.

        Each read fails as a `timeout` when no output arrives for `idle_timeout` seconds (the client's default when
        None), so a long answer that keeps arriving never times out. Leaving the block closes git's output, so git
        exits by itself; see `bounded_process.Streaming`. Every program git started is then ended with it, and a
        program that could not be ended fails the block as an `execution` GitError.
        """
        command = self._command(arguments, directory, pattern)
        located = _located_git(command)
        env = isolated_git_environment() if self.isolated else None
        if match_bytes:
            env = {**(env or non_interactive_environment()), "LC_ALL": "C"}
        try:
            with ExitStack() as stack:
                try:
                    running = stack.enter_context(
                        streaming(
                            located,
                            idle_timeout=self.timeout if idle_timeout is None else idle_timeout,
                            env=env,
                            tree=process_tree(hidden_window=True),
                        )
                    )
                except TreeNotEnded:
                    raise
                except OSError as exc:
                    raise GitError(f"Git could not be started: {exc}", kind="execution") from exc
                yield GitStream(running)
        except TreeNotEnded as exc:
            raise GitError(_not_ended(command, exc), kind="execution") from exc
