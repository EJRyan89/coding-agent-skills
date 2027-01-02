"""Every reader of a commit's tree is named here, with the bytes it promises.

The code-review snapshot and deploy.py --at write a commit's tree to disk with different bytes on purpose: the snapshot
lists the tree with git ls-tree and reads each blob with git cat-file, so it holds the committed bytes, while --at runs
git archive, which writes each file as a checkout would. The row on readers of a commit's tree in docs/design.md's
Decisions records why both stay. This policy names every place in the repository that runs git archive, ls-tree,
cat-file, show, grep, diff, diff-tree, diff-index, log, format-patch, or whatchanged, or, in words known to be git's,
any subcommand NON_READER_SUBCOMMANDS does not name, or one of NON_READER_OPTIONS, a non-reader git gives an option that
writes a patch or reads a tree's entries or a file's bytes, given any option it does not name or an unread one, which
gives a checkout's bytes, or names a GitHub endpoint that reads a commit's tree, by its module and its scope, with the
bytes it promises, and fails on a reader the catalogue does not name, on one whose reads no longer give the bytes its
entry promises, and on an entry that names no reader, so a change to one reader is made with the others in view. archive
gives a checkout's bytes, and so does a grep that reads the working tree, given --no-index or no revision before `--`,
as git reads its options, its pattern, and its revisions, and not --cached, the last of each option and its negation
deciding; ls-tree gives entries, and so does cat-file given -e, -s, -t, or --batch-check; any other cat-file, show of
blobs, or grep gives the committed bytes. Each of ls-tree, cat-file, a show of blobs, and grep gives entries or the
committed bytes only given options its catalogue names, LS_TREE_OPTIONS, CAT_FILE_OPTIONS, SHOW_BLOB_OPTIONS, or
GREP_LONG and GREP_SHORT, each spelled whole, none of them --filters or --textconv, which apply what a checkout applies;
any other option, an abbreviation of a known one included, gives a checkout's bytes. A diff's listing gives entries
where git writes no patch beside it and every option is one the policy knows, --name-only or --name-status, or --raw or
the plumbing's default beside only options DIFF_NO_PATCH names; a diff's patch gives the committed bytes only where it
compares two commits' trees with no textconv or external driver, as DIFF_PLUMBING's comment says, never diff-index's,
which compares a tree with the index or the working tree, and a checkout's bytes in every other shape, one the policy
cannot place included: a revision is placed only before `--`, as a literal, an f-string that opens with text, or any
value between --end-of-options and `--`, where git reads no option and no path, and an option word only where DIFF_FLAGS
or DIFF_TAKES_NEXT names it, so any other, an abbreviation of a known one included, leaves the shape unplaced. Before
any reader gives entries or the committed bytes, no word before --end-of-options, or a grep's `--`, may be an unread
starred value or a word whose text opens with `-` after an unread part, either of which may be any option. A show is of
blobs only where each object it names is a path after its revision's `:` outside any `{...}` group, so `HEAD@{10:00}`
names a commit; an object that opens with `:` names the index's blob, of which a show or a diff gives a checkout's
bytes, unless it opens with `:/`, a search of messages, which names a commit; of a commit, or of no object, it writes
the commit's patch, so it gives entries given only options LOG_NO_PATCH names and one of SHOW_FORMATS, which replaces
the patch with a listing, the committed bytes given --no-textconv and --no-ext-diff last and only options the policy
knows, and a checkout's bytes otherwise. log and whatchanged give entries given only options LOG_NO_PATCH names and a
checkout's bytes given any other, a patch's among them, and format-patch, which always writes a patch, a checkout's
bytes. GitHub's tarball and zipball endpoints and github.com's archive downloads give a checkout's bytes, since GitHub
builds them as git archive does; its contents, readme, and blobs endpoints and its raw files give the committed bytes;
its trees endpoint gives entries. An archive gives the committed bytes only in a scope that calls the check
CHECKED_READERS names for it, a function its module defines, such as verify_github_tarball, which refuses a tarball
whose members are not exactly the blobs of the commit's tree; the policy fails an entry there whose scope no longer
calls its check, or reads no archive.

What counts as a reader's git words, in every Python file outside the suites, the root conftest.py, and tests/fixtures/:
the items of each list or tuple literal, and the positional arguments of each call whose name says git, as
ejryan89-skill-core's runtime_support.names_git reads it (`_git(source, "archive", ...)`, `GitClient().stream([...])`),
in order from the first string literal or a starred name read as below, with each other value standing for an unread
word, a starred one for an unread run of words, and an f-string for the text it renders, unread when it opens with a
formatted value or a `-`; a starred name a module binds at its top level to a tuple display of string literals, that
binding the name's only one anywhere in the module, in any scope, or imports by `from <module> import <name>` from a
module beside it that does, that import the name's only binding, is read as its words, and any other starred name, a
list's, whose items may change, and any name in a module that imports every name of another included, as an unread run
of words; and such a tuple the module splices into words it reads, a list, a tuple, or a call that names git, is read as
a diff where it is spliced, not at its binding; and each call of a method named file_at, GitClient's reader of a file's
committed bytes. Words known to be git's are a call's named for git itself or for a method of runtime_support's
GIT_ARGUMENT_METHODS, as `git.output`, every list or tuple such a call is given, in any position or by keyword, as in
`git_output(git, repository, ["blame", path])`, a list or tuple whose first item is a string literal that names the git
program, as `git` or `/usr/bin/git`, other than a subscript's, a shell's command, and a script's; another method of a
git client, as `commit_of`, names its own subcommand. Each operand of a `+` such a call is given is git's too, and a
list or tuple that is an operand of `+`, as `["diff-tree"] + options`, is read as followed by an unread run of words,
which fails closed. A first word that names the git program itself, as in `["git", "archive", ...]`, is passed over, and
git_client.subcommand reads past git's own options to the subcommand. The command string of each call_tables
PROCESS_STARTS runner that runs it through a shell, and each Bash or PowerShell script outside the suites, are read by
ejryan89-skill-core's git_subcommands, through skill_layout's script_git_subcommands for a script. A GitHub endpoint is
read from the text each string expression in a Python file renders, as python_checks reads one: a string literal, an
f-string, or a `%`, `+`, or `.format` of one, each part it formats read as one word, so
`f"...{repository}/tarball/{commit}"` after the API's repository path is read in the scope that writes it, whatever call
then hands it to GitHubClient or gh api.

Stated limits, each one a fixture in tests/validation/test_tree_readers.py shows:
- A subcommand that only a value names, as `verb` in `git.output([verb, commit])`, is not read, and a list or tuple no
  git call is given that does not open with `git`, as one a client held in a name that does not say git is given,
  `client.output(["range-diff", ...])`, is read only for a subcommand READER_SUBCOMMANDS names.
- A value that stands for one word, or an f-string that opens with one, is read as a revision or a path, since git
  refuses a ref or object name that opens with `-`: a caller that passes an option's text as a value in a revision's or
  path's place is read as that revision or path.
- A cat-file mode that only a value names is read as one that gives the committed bytes.
- A call named for git whose words start with a string literal before the subcommand, as
  `git_output("/repo", "cat-file", ...)`, takes that string for the subcommand.
- The words of a call whose name says no git, as `runner(arguments)`, are read only where a list or tuple literal holds
  them, and a file_at reached through a name bound to the method, as `read = client.file_at`, is not read.
- A command given as one string to a runner without a shell, or split from one string by str.split or shlex.split, is
  not read, and a command a runner runs through a shell is read only where it is one string literal.
- A shell's -c script inside a list, and a command in a Markdown fence, are not read.
- A Bash or PowerShell script's git, and a command a runner runs through a shell, are read by their subcommand alone, as
  followed by an unread run of words, so every reader there gives a checkout's bytes, which fails closed, a cat-file
  that answers with an object's size and a log's listing among them; a non-reader there is read with no words, so every
  non-reader reads as none whatever its options, one of NON_READER_OPTIONS given an option that writes a patch or reads
  a tree's entries or a file's bytes among them, as `git status -v` or `git rev-list --objects`, a form no repository
  script writes.
- A fast-import's commands on its stdin, as `cat-blob` and `ls`, and the atoms of a `--format` value given to
  for-each-ref, branch, or tag, as `%(raw)`, are not read, so each reads as none, forms no repository code writes.
- A git a shell function or array runs with the words it is given, as `g() { git -C x "$@"; }`,
  `cmd=(git archive HEAD); "${cmd[@]}"`, `"$GIT" archive`, or `& git @args`, is not read at its callers.
- A grep whose words one list or tuple literal ends before `--` is read as one over a commit, since a revision may
  follow in another list, and so is --no-index given in another list. The one place repository code reads files that
  way is search_source's snapshot search, which adds --no-index in a list of its own; its committed bytes hold there,
  since the snapshot it searches is written from git cat-file, the committed bytes.
- In a grep, a value is read as one word and no option, so one standing for an option, as
  `[GREP, option, "-e", pattern, "--"]`, is read as the pattern, and the grep as one over the working tree when nothing
  follows it before `--`, else as one over a commit, a form no repository code writes.
- A grep given a long option that abbreviates one deciding which files it reads or one taking a value, as `--cach`,
  `--no-ind`, or `--max-c 2`, is refused, since which option an abbreviation means depends on the git that reads it; no
  repository code writes one.
- A command that writes a commit's tree into a working tree, worktree add, checkout, switch, or restore, is not read: it
  writes what a checkout writes and hands its caller no bytes of its own, and a later read of that working tree reads
  files, not git.
- A starred name imported from another folder, or reached through an attribute of a module, is an unread run of
  words, which leaves its diff a checkout's bytes.
- A name rebound where no syntax of its module shows it, as through `globals()`, `setattr` on the module, or another
  module's assignment to it, is read as its one binding's words.
- A list, a tuple, or a call's arguments whose words are exactly a NOT_READERS entry is passed over wherever it sits,
  except in the catalogue's own NOT_READERS assignment, which is never read, for git words or endpoints,
  so a literal `("archive", "checkout")` meant as `git archive checkout` would be excused anywhere.
- A NOT_READERS entry added in another statement than the catalogue's own assignment, as `NOT_READERS[words] = reason`
  or `NOT_READERS.update(...)`, is read, so it excuses itself.
- An endpoint is read in the scope that writes its text, so one a module-level name holds is read at that name, as
  branch_protection's ISSUE_CONFIG_ENDPOINT is, not where GitHub is called with it, and an archive's check is held in
  the scope that writes the endpoint.
- An endpoint whose text no string expression spells, as one held in bytes, joined by str.join, built by a helper from
  its parts, or whose kind only a value names, as `f"...{repository}/{kind}/{commit}"`, is not read.
- A contents or readme endpoint is read as giving a file's committed bytes, even for a folder, whose entries it lists.
- A gh command other than gh api that reads a commit's tree, as `gh release download --archive=zip` or `gh repo clone`,
  is not read, and neither is a GitHub endpoint in a Bash or PowerShell script or a Markdown fence.
- An endpoint after a repository path a name holds, as `f"{base}/contents/{path}"` or `base + f"/contents/{path}"`, is
  not read.
- A file read through GraphQL's `object(expression:)`, or through github.com's `blob/<commit>/<path>?raw=true`, is not
  read.
- A check is held by the name a call in its scope gives it, so a call of the function its module defines by that name
  counts wherever in the scope it is made, in a branch that never runs or before the download, and whatever it is
  given, and it holds every archive its scope reads, a second archive beside the one it checks included.
"""

from __future__ import annotations

import ast
import functools
import re
import unittest
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import git_client
import runtime_support
from bash_syntax import BashSyntaxError, refusing
from call_tables import PROCESS_STARTS
from git_client import (
    GREP_GROUPS,
    GREP_OPTIONAL_SHORT,
    GREP_PATTERN_SHORT,
    GREP_VALUED_LONG,
    GREP_VALUED_SHORT,
)
from git_subcommands import UNREAD_PART, bash_git_subcommands, powershell_program
from python_checks import rendered_text
from python_names import string_literal
from skill_layout import UnreadScript, script_git_subcommands
from skill_scripts import powershell_script_commands
from validation_support import (
    MODULE_SCOPE,
    REPOSITORY_ROOT,
    CallableResolver,
    call_argument,
    code_files,
    python_trees,
    scoped_nodes,
    statement_scope,
)

POLICY = "tests/validation/tree_readers.py"
DECISION = "the row on readers of a commit's tree in docs/design.md's Decisions"

# The bytes a reader of a commit's tree promises the code that calls it.
COMMITTED = "committed"
CHECKOUT = "checkout"
ENTRIES = "entries"
PROMISES = {
    COMMITTED: "each blob as the object store holds it, with no attribute, configuration, or filter applied",
    CHECKOUT: (
        "each file as a checkout of the commit writes it, with line endings, ident, and filter drivers applied, or as "
        "the working tree, the index, or a user's textconv and external diff drivers give it"
    ),
    ENTRIES: "the tree's entries, their paths, modes, object names, kinds, or sizes, and never a file's bytes",
}
# The git subcommands that read a commit's tree.
READER_SUBCOMMANDS = frozenset(
    {
        "archive",
        "ls-tree",
        "cat-file",
        "show",
        "grep",
        "diff",
        "diff-tree",
        "diff-index",
        "log",
        "format-patch",
        "whatchanged",
    }
)
# The cat-file options that answer with an object's kind, size, or presence rather than its bytes; an option counts
# alone or with a value after =, as --batch-check=%(objectsize) does.
CAT_FILE_ENTRIES = frozenset({"-e", "-s", "-t", "--batch-check"})
# The options ls-tree and cat-file are known to read the committed bytes or entries with, each spelled whole: an option
# word these do not name, an abbreviation of one included, or --filters or --textconv, which apply the attributes and
# filters a checkout applies, leaves the read a checkout's bytes, as SHOW_BLOB_OPTIONS and grep's GREP_LONG and
# GREP_SHORT do for theirs.
LS_TREE_OPTIONS = frozenset(
    {
        "-r",
        "-t",
        "-d",
        "-z",
        "-l",
        "--long",
        "--name-only",
        "--name-status",
        "--object-only",
        "--full-name",
        "--full-tree",
        "--abbrev",
        "--format",
    }
)
CAT_FILE_OPTIONS = CAT_FILE_ENTRIES | {
    "-p",
    "-z",
    "-Z",
    "--batch",
    "--batch-command",
    "--buffer",
    "--follow-symlinks",
    "--allow-unknown-type",
    "--batch-all-objects",
    "--unordered",
}
CAT_FILE = "cat-file"
GIT = "git"
# git grep's option grammar, which options take a value and how, is git_client's GREP_VALUED_LONG, GREP_VALUED_SHORT,
# GREP_PATTERN_SHORT, GREP_OPTIONAL_SHORT, and GREP_GROUPS, held there once for this policy and its other readers. With
# no revision before `--`, or given --no-index, grep reads the files of the working tree, unless --cached sends it to
# the index's blobs; --index or --no-no-index undoes --no-index, and --no-cached undoes --cached, the last word
# deciding, as parse-options sets an OPT_NEGBIT and an OPT_BOOL. Each git resolves an abbreviated long option against
# its own options, so a proper prefix of any of these spellings, or of a valued option or its negation, is refused
# rather than read.
GREP = "grep"
GREP_FILES = "--no-index"
GREP_NOT_FILES = frozenset({"--index", "--no-no-index"})
GREP_INDEX = "--cached"
GREP_NOT_INDEX = "--no-cached"
GREP_SPELLED = frozenset(
    {GREP_FILES, *GREP_NOT_FILES, GREP_INDEX, GREP_NOT_INDEX}
    | GREP_VALUED_LONG
    | {f"--no-{option[2:]}" for option in GREP_VALUED_LONG}
)
# The grep options the policy knows, each spelled whole, and the short ones, bundled as `-nA3` is: none converts a blob
# as a checkout would, as --textconv does, or opens a program, as -O does. Any other option word leaves the grep a
# checkout's bytes.
GREP_LONG = frozenset(
    {GREP_FILES, *GREP_NOT_FILES, GREP_INDEX, GREP_NOT_INDEX}
    | GREP_VALUED_LONG
    | {
        "--line-number",
        "--null",
        "--text",
        "--fixed-strings",
        "--extended-regexp",
        "--basic-regexp",
        "--perl-regexp",
        "--ignore-case",
        "--word-regexp",
        "--invert-match",
        "--files-with-matches",
        "--name-only",
        "--files-without-match",
        "--count",
        "--full-name",
        "--heading",
        "--break",
        "--column",
        "--no-column",
        "--color",
        "--no-color",
        "--only-matching",
        "--quiet",
        "--all-match",
        "--and",
        "--or",
        "--not",
        "--recursive",
        "--no-recursive",
        "--no-recurse-submodules",
        "--no-textconv",
        "--exclude-standard",
        "--no-exclude-standard",
    }
)
GREP_SHORT = frozenset("nzIaFEGPiwvlLchHoqr") | GREP_VALUED_SHORT
# git diff, diff-tree, and diff-index's words. A listing of the files a diff changes gives entries whatever it compares,
# where git writes no patch beside it: DIFF_DROPS_PATCH always drop the patch, and --raw, or the plumbing, which lists
# entries by default, writes none only beside options DIFF_NO_PATCH names, so any other known option is read as one that
# may ask for a patch, as -p, --binary, and --word-diff do. A patch gives the committed bytes only where it compares two
# commits' trees, its revisions placed between DIFF_ENDS and `--`, and with no textconv or external driver: diff
# applies both unless given their negations, the last of each pair deciding, and diff-tree applies neither unless
# asked. diff-index compares a tree with the index or the working tree, never two commits' trees, so its patch gives a
# checkout's bytes, as diff --cached does. DIFF_FILES compare the index or the working tree's files instead, and
# DIFF_TAKES_NEXT, given alone, take the next word as their value, which would read as a revision, so any of them
# leaves a checkout's bytes.
DIFF = "diff"
DIFF_PLUMBING = frozenset({"diff-tree", "diff-index"})
DIFF_READERS = frozenset(f"git {subcommand}" for subcommand in {DIFF, *DIFF_PLUMBING})
DIFF_LISTINGS = frozenset({"--name-only", "--name-status", "--raw"})
DIFF_DROPS_PATCH = frozenset({"--name-only", "--name-status"})
RAW = "--raw"
DIFF_PATCHES = frozenset({"-p", "--patch", "-u", "-U", "--unified"})
DIFF_FILES = frozenset({"--cached", "--staged", "--merge-base", "--no-index", "--stdin"})
DIFF_DRIVERS = {"--textconv": "--no-textconv", "--ext-diff": "--no-ext-diff"}
DIFF_TAKES_NEXT = frozenset(
    {"-S", "-G", "-O", "-I", "-l", "-U"}
    | {
        "--output",
        "--output-indicator-new",
        "--output-indicator-old",
        "--output-indicator-context",
        "--diff-algorithm",
        "--anchored",
        "--color-moved-ws",
        "--word-diff-regex",
        "--diff-filter",
        "--find-object",
        "--skip-to",
        "--rotate-to",
        "--inter-hunk-context",
        "--ignore-matching-lines",
        "--src-prefix",
        "--dst-prefix",
        "--line-prefix",
        "--unified",
    }
)
# The diff options the policy knows that take no word after them: their value, where they take one, is given after
# `=`, or joined to a short option, as -U0 and -M50% are. DIFF_JOINED are the short options a value may be joined to.
# An option word neither these nor DIFF_TAKES_NEXT name, a prefix of a known one included, which git may take as its
# abbreviation, leaves a diff's shape unplaced, so it gives a checkout's bytes: git's options grow, and one the policy
# does not know may take the next word as its value, as --ws-error-highlight does, or turn a driver back on, as an
# abbreviated --textc does.
DIFF_FLAGS = (
    DIFF_LISTINGS
    | (DIFF_PATCHES - DIFF_TAKES_NEXT)
    | DIFF_FILES
    | set(DIFF_DRIVERS)
    | set(DIFF_DRIVERS.values())
    | {"-a", "-b", "-w", "-W", "-R", "-D", "-z", "-r", "-t", "-s", "-M", "-C", "-B"}
    | {
        "--text",
        "--no-patch",
        "--no-renames",
        "--no-color",
        "--color",
        "--no-abbrev",
        "--abbrev",
        "--full-index",
        "--binary",
        "--find-renames",
        "--find-copies",
        "--find-copies-harder",
        "--break-rewrites",
        "--irreversible-delete",
        "--submodule",
        "--ignore-submodules",
        "--relative",
        "--no-relative",
        "--color-moved",
        "--no-color-moved",
        "--word-diff",
        "--minimal",
        "--patience",
        "--histogram",
        "--ignore-all-space",
        "--ignore-space-change",
        "--ignore-space-at-eol",
        "--ignore-cr-at-eol",
        "--ignore-blank-lines",
        "--function-context",
        "--indent-heuristic",
        "--no-indent-heuristic",
        "--stat",
        "--numstat",
        "--shortstat",
        "--summary",
        "--check",
        "--exit-code",
        "--quiet",
        "--no-prefix",
        "--default-prefix",
        "--root",
        "--no-commit-id",
    }
)
DIFF_JOINED = frozenset({"-U", "-S", "-G", "-O", "-I", "-l", "-M", "-C", "-B"})
# git show, log, whatchanged, and format-patch's words. show writes a commit's patch, applying textconv and an external
# driver as diff does, unless given only options LOG_NO_PATCH names and one of SHOW_FORMATS, which replaces the patch
# with a listing; of objects that are each `<revision>:<path>`, it writes the blobs, as cat-file does. log and
# whatchanged list commits, and give entries given only options LOG_NO_PATCH names; any other option, a patch's
# among them, gives a checkout's bytes, and so does format-patch, which always writes a patch.
SHOW = "show"
FORMAT_PATCH = "format-patch"
LOG_READERS = frozenset({SHOW, "log", FORMAT_PATCH, "whatchanged"})
SHOW_FORMATS = frozenset({"-s", "--no-patch", "--name-only", "--name-status", "--raw"})
# The options a show of blobs is known to write them unconverted with; --textconv converts each, as a checkout would.
SHOW_BLOB_OPTIONS = frozenset({"--no-textconv", "--no-ext-diff", "--no-color"})
# The options each reader of blobs or entries other than grep, a diff, a log, or archive is known to read them with.
BLOB_READER_OPTIONS = {"ls-tree": LS_TREE_OPTIONS, CAT_FILE: CAT_FILE_OPTIONS, SHOW: SHOW_BLOB_OPTIONS}
# The prefix of an object that names the index's blob, `:<path>` or `:<stage>:<path>`, and of one that names the commit
# whose message a search finds, `:/<text>`.
INDEX_OBJECT = ":"
MESSAGE_SEARCH = ":/"
# The known options that never ask a raw listing for a patch: they choose which entries it lists, and how it names
# them, or compare the index or the working tree, which DIFF_FILES read.
DIFF_NO_PATCH = (
    DIFF_FILES
    | set(DIFF_DRIVERS)
    | set(DIFF_DRIVERS.values())
    | {"-z", "-r", "-t", "-R", "-M", "-C", "-B", "-s"}
    | {
        "--no-patch",
        "--no-renames",
        "--no-abbrev",
        "--abbrev",
        "--full-index",
        "--ignore-submodules",
        "--diff-filter",
        "--no-commit-id",
        "--root",
        "--relative",
        "--no-relative",
        "--find-renames",
        "--find-copies",
        "--find-copies-harder",
        "--break-rewrites",
        "--no-color",
        "--color",
    }
)
# How an option word reads: one that takes no word after it, and one that takes the next word as its value.
FLAG = "flag"
TAKES_NEXT = "takes next"
LOG_NO_PATCH = (
    DIFF_NO_PATCH
    | SHOW_FORMATS
    | {
        "--format",
        "--pretty",
        "--oneline",
        "--no-merges",
        "--merges",
        "--first-parent",
        "--reverse",
        "--no-show-signature",
    }
)
# The subcommands that read no commit's tree into bytes a caller is handed, each one the repository runs: words known to
# be git's that run any other subcommand, one READER_SUBCOMMANDS does not name, read as a checkout's bytes, which fails
# closed, so a subcommand that writes a blob's or a commit's content, as blame, range-diff, `stash show -p`,
# `reflog -p`, or diff-files does, is never passed by as one that reads none.
NON_READER_SUBCOMMANDS = frozenset(
    {
        "add",
        "branch",
        "checkout",
        "clean",
        "clone",
        "commit",
        "commit-tree",
        "config",
        "fast-import",
        "fetch",
        "for-each-ref",
        "hash-object",
        "init",
        "ls-files",
        "ls-remote",
        "merge",
        "merge-base",
        "push",
        "read-tree",
        "remote",
        "restore",
        "rev-list",
        "rev-parse",
        "show-ref",
        "status",
        "switch",
        "symbolic-ref",
        "tag",
        "update-index",
        "update-ref",
        "worktree",
        "write-tree",
    }
)
# The options of the non-readers git gives an option that writes a patch, as `status -v`, `commit -v`, and `-p` on add,
# checkout, and restore do, or one that reads a tree's entries or a file's bytes, as `rev-list --objects`, `ls-files
# --with-tree`, and `config --blob` do, each the repository passes, spelled whole: given any other option, an
# abbreviation, or an unread word before `--`, such a non-reader reads as a checkout's bytes. git gives the other
# NON_READER_SUBCOMMANDS no option that writes a file's bytes or lists a tree's entries, so they read as none whatever
# their words; reset and stash, which take -p too, are no non-readers, so words known to be git's read them as a
# checkout's bytes.
NON_READER_OPTIONS = {
    "add": frozenset({"-A", "--force"}),
    "checkout": frozenset({"-q", "--detach"}),
    "commit": frozenset({"-m", "--message", "-am", "-q", "--quiet", "--no-verify"}),
    "config": frozenset({"--add", "--file", "--get", "--get-all", "--list", "--local", "--remove-section", "-z"}),
    "ls-files": frozenset({"--cached", "--exclude-standard", "--full-name", "--others", "-s", "-v", "-z"}),
    "restore": frozenset(),
    "rev-list": frozenset(
        {"--count", "--first-parent", "--ignore-missing", "--left-right", "--max-count", "--not", "--parents", "--skip"}
    ),
    "status": frozenset({"--porcelain"}),
}
# The word after which git reads every word up to `--` as a revision, never an option, and `--`, after which it reads
# every word as a path.
DIFF_ENDS = "--end-of-options"
PATHS = "--"
# A starred value whose items the policy cannot read, which may stand for any number of words, options among them.
UNREAD_SPREAD = "%unread spread%"
# The name binding_counts counts an import of every name of another module under.
STAR_IMPORT = "*"
# The nodes that bind the name they hold as `name`: a def's or a class's, an except clause's, a match pattern's capture,
# and a type parameter.
BINDING_NAMED = (
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.ClassDef,
    ast.ExceptHandler,
    ast.MatchAs,
    ast.MatchStar,
    ast.TypeVar,
    ast.ParamSpec,
    ast.TypeVarTuple,
)
# GitClient's method that reads a file's committed bytes at a commit, whose every call is a reader of them.
FILE_AT = "file_at"
# The GitHub endpoints that read a commit's tree, found in the text a string expression renders, as python_checks reads
# one, each part it formats read as one word: the REST API's archives, contents, readme, blobs, and trees, whether
# `gh api` is given the path or a URL names it, after a repository given as one word or as its owner and name; and
# github.com's raw files and archive downloads. Each kind is named in GITHUB_READS by the group that matches it.
GITHUB_ENDPOINTS = re.compile(
    r"(?:^|/)repos/(?:[^/?#]+/){1,2}?(?P<api>tarball|zipball|contents|readme|git/blobs|git/trees)(?=[/?#]|$)"
    r"|(?P<raw>raw\.githubusercontent\.com/|github\.com/[^/?#]+/[^/?#]+/raw/)"
    r"|(?P<download>codeload\.github\.com/|github\.com/[^/?#]+/[^/?#]+/archive/)"
)
# What each kind of endpoint reads and the bytes it gives: GitHub builds its archives with git archive, so they give a
# checkout's bytes, its contents, readme, blobs, and raw files give a file's committed bytes, and its trees the entries.
GITHUB_READS = {
    "tarball": ("GitHub's tarball endpoint", CHECKOUT),
    "zipball": ("GitHub's zipball endpoint", CHECKOUT),
    "download": ("GitHub's archive download", CHECKOUT),
    "contents": ("GitHub's contents endpoint", COMMITTED),
    "readme": ("GitHub's readme endpoint", COMMITTED),
    "git/blobs": ("GitHub's blobs endpoint", COMMITTED),
    "raw": ("GitHub's raw download", COMMITTED),
    "git/trees": ("GitHub's trees endpoint", ENTRIES),
}
# The reads that give an archive of the tree, which a check its scope calls can hold to the committed bytes.
ARCHIVE_READS = frozenset({"git archive", *(how for how, given in GITHUB_READS.values() if given == CHECKOUT)})
# The scripts besides Python that the policy reads through git_subcommands.
SHELL_SCRIPTS = frozenset({".sh", ".bash", ".ps1"})

# Each reader of a commit's tree, by its module's path from the repository root and its scope, as scoped_nodes names
# it, with the bytes it promises: one of PROMISES.
TREE_READERS: dict[str, dict[str, str]] = {
    # The files a range changes, by status; a fix's removed lines, a diff of its commit against its parent; and the
    # names and messages of a range's commits, a log's listing; an object's type; a commit's files with their sizes, a
    # tree's listing; and how many lines each file holds, git grep's count of its committed bytes.
    ".claude/skills/audit-repository/scripts/audit_repository.py": {
        "tracked_files": ENTRIES,
        "file_sizes": ENTRIES,
        "line_counts": COMMITTED,
        "search_construct": COMMITTED,
        "changes": ENTRIES,
        "construct_of": COMMITTED,
        "merged_fixes": ENTRIES,
        "member_commit": ENTRIES,
    },
    ".claude/skills/change-skill/scripts/change_skill.py": {"Tree.base": COMMITTED},
    # The pre-push statement sweep, which asks git grep, with no revision, which files of the working tree hold an old
    # statement's search term: the files as the checkout holds them, which it then reads from there.
    # The change since a merge base, committed and uncommitted, is a diff against the working tree's files.
    ".claude/skills/implement-change/scripts/local_checks.py": {"swept_files": CHECKOUT, "change_diff": CHECKOUT},
    ".claude/skills/implement-change/scripts/pull_request.py": {"changed_files": ENTRIES},
    # deploy.py --at: the tree a deployment from a checkout of the commit reads, and the paths whose attributes it
    # asks git archive about.
    "deployer/source_ref.py": {"export": CHECKOUT, "_tree_paths": ENTRIES},
    "skills/dotnet-format/scripts/dotnet_format_targets.py": {"changed_files": ENTRIES},
    # A fixture pull request's diff of its base commit against its head, as GitHub's diff endpoint gives one.
    "skills/ejryan89-code-review-core/scripts/review_canary.py": {"fixture_change": COMMITTED},
    # The commits of a range that delete a path, a log's listing of their names given --full-history, --sparse,
    # --diff-merges, and --no-follow, options the policy does not read, so it stands for a checkout's bytes.
    "skills/ejryan89-code-review-core/scripts/review_binaries.py": {"checkout_deletions": CHECKOUT},
    # A pull request's modes, read from GitHub's trees endpoint at a commit: the entries.
    "skills/ejryan89-code-review-core/scripts/pr_change.py": {"ChangeDetector._read_modes": ENTRIES},
    # A file at a commit read through GitHub's contents and blobs endpoints: the bytes as committed.
    "skills/ejryan89-code-review-core/scripts/review_github.py": {"GitHubClient.get_file_blob": COMMITTED},
    "skills/ejryan89-code-review-core/scripts/review_reviewers.py": {"repository_files": ENTRIES},
    # A pull request's diff of its base commit against its head, computed from the checkout as GitHub computes it.
    "skills/ejryan89-code-review-core/scripts/review_snapshot.py": {"_checkout_diff": COMMITTED},
    # The code-review snapshot and the reviewer files read at a trusted commit: the bytes as committed.
    "skills/ejryan89-code-review-core/scripts/review_runtime.py": {
        "_tree_entries": ENTRIES,
        "_runner_blob_reader.read": COMMITTED,
        "git_blob_reader": COMMITTED,
        "git_blob_prefix": COMMITTED,
        "_commit_members": ENTRIES,
        "read_blob": COMMITTED,
        "_blob_binary_test": COMMITTED,
        "search_source": COMMITTED,
        # GitHub's tarball, held to the committed bytes by the check CHECKED_READERS names.
        "github_tarball_fetcher": COMMITTED,
    },
    "skills/ejryan89-skill-core/scripts/git_client.py": {"GitClient.file_at": COMMITTED},
    # The paths of a checkout that differ from a commit, a raw listing of their modes and object names, and the same
    # listing of a copy of the index, which settles which of the files whose times moved still match the commit.
    "skills/ejryan89-skill-core/scripts/working_tree_changes.py": {
        "changed_since": ENTRIES,
        "_stored_otherwise": ENTRIES,
    },
    "skills/review-document/scripts/review_document.py": {"committed_blob": ENTRIES, "committed_base": COMMITTED},
    "skills/repo-cleanup/scripts/pr_status.py": {"change_match.change": ENTRIES},
    "skills/review-insights/scripts/review_guidance.py": {"read_committed": COMMITTED},
    # The update's pin check from main's tree, for a clone on another tree: the deploy.py a checkout of main would run.
    "skills/update-coding-agent-skills/scripts/update.sh": {"<module>": CHECKOUT},
    "tests/validation/job_selection.py": {"changed_paths": ENTRIES},
    "tests/validation/pull_request_body.py": {"changed_records": ENTRIES},
    # Each path's earlier blobs, a log's raw listing given --diff-merges, an option the policy does not read, so it
    # stands for a checkout's bytes; and a branch's commit messages, a log's listing.
    "tests/validation/silent_reverts.py": {
        "current_blobs": ENTRIES,
        "changed_blobs": ENTRIES,
        "earlier_states": CHECKOUT,
        "silent_revert_problems": ENTRIES,
    },
    "tests/validation/upgrade_notes.py": {"revision_snapshot": COMMITTED},
    # The issue forms' configuration on the default branch, read through GitHub's contents endpoint.
    "tools/branch_protection.py": {"ISSUE_CONFIG_ENDPOINT": COMMITTED},
    # The probe's own file at its checkout's commit, compared with the running file once line endings are LF, so a
    # commit is recorded only when it holds the probe that ran: the bytes as committed.
    "tools/context_probe.py": {"checkout_commit": COMMITTED},
    # The modules a branch changes, and each one's changed lines, a diff of the branch's commits.
    "tools/mutation_gate.py": {"tree_files": ENTRIES, "changed_modules": ENTRIES, "Gate.select": COMMITTED},
    # What an outside review is given: each changed file's count of added lines, and the diff its prompt names, both
    # between the commit an area was last read at and the commit HEAD names; and the last release's copy of the record,
    # whose runs are counted.
    "tools/outside_review_runs.py": {"Checkout.added": COMMITTED, "diff_text": COMMITTED, "recorded_by": COMMITTED},
    # The private-name scan: its listing of the tree of the commit HEAD names or, for --push, of each commit the pushed
    # ones leave the remote at; the paths each pushed commit changes, a raw listing given -c and --always, options the
    # policy does not read, so it stands for a checkout's bytes; and its read of each object they name, with no
    # attribute or filter applied.
    "tools/private_scan.py": {"CAT_FILE": COMMITTED, "DIFF_TREE": CHECKOUT, "LS_TREE": ENTRIES},
    # The notes file at a revision, and the names, subjects, and messages of a range's commits, a log's listing.
    "tools/release_notes.py": {"_notes_at": COMMITTED, "commits": ENTRIES, "notes_commits": ENTRIES},
}
# Each reader whose promise rests on a check, by its module's path and its scope, with the check: a function its module
# defines that its scope calls by name. An archive's read gives the committed bytes in a scope that calls its check,
# and a checkout's anywhere else.
CHECKED_READERS: dict[str, dict[str, str]] = {
    # GitHub's tarball is built as git archive builds one, so export-ignore, export-subst, and eol could reach it; the
    # check refuses a tarball whose members are not exactly the blobs the commit's tree lists.
    "skills/ejryan89-code-review-core/scripts/review_runtime.py": {"github_tarball_fetcher": "verify_github_tarball"},
}
# The words that spell a reader's subcommand but never reach git, with the reason: a list, a tuple, or a call's
# positional arguments whose items are all string literals, exactly these words in this order, is passed over wherever
# it sits. A GitHub endpoint among those words is still read, since an entry names git's words only.
NOT_READERS_NAME = "NOT_READERS"
NOT_READERS: dict[tuple[str, ...], str] = {
    ("archive", "checkout"): "the folders a synthesis scenario's fixture copies, which a skill evaluation names",
    ("diff", "command"): "a git configuration key git_client's PROGRAM_VARIABLES names, diff.<driver>.command",
    ("diff", "textconv"): "a git configuration key git_client's PROGRAM_VARIABLES names, diff.<driver>.textconv",
}


def _words(values: Sequence[ast.expr], spliced: Mapping[str, tuple[str, ...]] | None = None) -> list[str]:
    """The words a sequence of values gives git, from its first string literal on, with a first word that names the git
    program passed over, and one that names its dashed program, as git-cat-file, read as its subcommand. A starred name
    `spliced` holds gives its words, and any other starred value is read as UNREAD_SPREAD; an f-string is read as the
    text it renders, each part it formats read as one word, after UNREAD_PART when it opens with a formatted value or a
    `-`, which may make it an option, unless its text up to an `=` is literal, as `f"--contains={commit}"`, which names
    that option; each other value is read as UNREAD_PART."""
    words: list[str] = []
    for value in values:
        name = value.value.id if isinstance(value, ast.Starred) and isinstance(value.value, ast.Name) else None
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            words.append(value.value)
        elif spliced is not None and name is not None and name in spliced:
            words += spliced[name]
        elif not words:
            continue
        elif isinstance(value, ast.Starred):
            words.append(UNREAD_SPREAD)
        elif isinstance(value, ast.JoinedStr) and (text := rendered_text(value)) is not None:
            literal = string_literal(value.values[0]) if value.values else None
            opens = literal is not None and not text.startswith("-")
            named = literal is not None and literal.startswith("-") and "=" in literal
            words.append(text if opens or named else UNREAD_PART + text)
        else:
            words.append(UNREAD_PART)
    if words and powershell_program(words[0]) == GIT:
        words = words[1:]
    elif words and (subcommand := git_client.dashed_subcommand(powershell_program(words[0]))) is not None:
        # git runs its dashed program, git-<name>, as `git <name>`, with none of git's own options before the name.
        words = [subcommand, *words[1:]]
    return words


def _reads(words: Sequence[str], line: int = 0, *, git: bool = False) -> tuple[str, str] | None:
    """The tree-reading subcommand git words run, as `git <subcommand>`, and the bytes it gives, or None for words that
    run none, a word that names the git program itself among them, since git has no such subcommand. Words known to be
    git's, `git`, read any subcommand NON_READER_SUBCOMMANDS does not name as a checkout's
    bytes; other words, a list no git call is given, only one of READER_SUBCOMMANDS. A reader of blobs or entries
    gives either only given options its catalogue names, each spelled whole, and none unread. Raises UnreadCommand,
    naming `line`, for a grep given an abbreviated long option."""
    index = git_client.subcommand_index(words)
    if index is None:
        return None
    subcommand = words[index]
    reader = f"{GIT} {subcommand}"
    if subcommand not in READER_SUBCOMMANDS:
        if (
            not git
            or runtime_support.SUBCOMMAND_NAME.fullmatch(subcommand) is None
            or powershell_program(subcommand) == GIT
        ):
            return None
        if subcommand in NON_READER_OPTIONS:
            return None if _known_options(words[index + 1 :], NON_READER_OPTIONS[subcommand]) else (reader, CHECKOUT)
        return None if subcommand in NON_READER_SUBCOMMANDS else (reader, CHECKOUT)
    rest = words[index + 1 :]
    if subcommand == DIFF or subcommand in DIFF_PLUMBING:
        return reader, _diff_gives(subcommand, rest)
    if subcommand in LOG_READERS and (given := _log_gives(subcommand, rest)) is not None:
        return reader, given
    if subcommand == "archive":
        return reader, CHECKOUT
    if subcommand == GREP:
        return reader, _grep_gives(rest, line)
    if not _known_options(rest, BLOB_READER_OPTIONS[subcommand]):
        return reader, CHECKOUT
    options = set(_option_words(rest))
    if subcommand == "ls-tree" or (subcommand == CAT_FILE and CAT_FILE_ENTRIES & options):
        return reader, ENTRIES
    return reader, COMMITTED


def _option_words(words: Sequence[str]) -> list[str]:
    """The names of the option words before `--` and --end-of-options, each the part before any `=`."""
    before = list(words[: words.index(PATHS)]) if PATHS in words else list(words)
    ended = before.index(DIFF_ENDS) if DIFF_ENDS in before else len(before)
    return [word.partition("=")[0] for word in before[:ended] if word.startswith("-")]


def _known_options(words: Sequence[str], known: frozenset[str]) -> bool:
    """Whether every option word before `--` and --end-of-options is one `known` names, spelled whole, and none there is
    unread, as `_unread_options` reads one."""
    before = list(words[: words.index(PATHS)]) if PATHS in words else list(words)
    ended = before.index(DIFF_ENDS) if DIFF_ENDS in before else len(before)
    return not _unread_options(before[:ended]) and set(_option_words(words)) <= known


def _diff_gives(subcommand: str, words: Sequence[str]) -> str:
    """The bytes a diff's words after its subcommand give: entries for a listing, the committed bytes for a patch that
    compares two commits' trees with no textconv or external driver, and a checkout's bytes for any other patch, a
    shape this cannot place included, an option this does not know or an object of the index's among them."""
    before = list(words[: words.index(PATHS)]) if PATHS in words else list(words)
    ended = before.index(DIFF_ENDS) if DIFF_ENDS in before else len(before)
    if _unread_options(before[:ended]) or UNREAD_SPREAD in before:
        return CHECKOUT
    given = [word for word in before[:ended] if word.startswith("-")]
    options = [_option_name(word) for word in given]
    if any(_diff_option(word) is None for word in given):
        return CHECKOUT
    if DIFF_DROPS_PATCH & set(options):
        return ENTRIES
    listing = RAW in options or subcommand in DIFF_PLUMBING
    if listing and all(option in DIFF_NO_PATCH for option in options if option != RAW):
        return ENTRIES
    if subcommand == "diff-index":
        return CHECKOUT
    drivers_off = _drivers_off(subcommand == DIFF, options)
    revisions = _diff_revisions(before, ended, PATHS in words)
    if not drivers_off or revisions is None or any(_names_index(revision) for revision in revisions):
        return CHECKOUT
    if subcommand == "diff-tree":
        trees = 1 <= len(revisions) <= 2
    else:
        ranges = [revision for revision in revisions if ".." in revision]
        trees = (len(revisions) == 2 and not ranges) or (len(revisions) == 1 and len(ranges) == 1)
    return COMMITTED if trees else CHECKOUT


def _drivers_off(porcelain: bool, options: Sequence[str]) -> bool:
    """Whether a diff's options leave out textconv and an external driver: diff and show apply each unless its negation
    is given last; the plumbing applies it only when it is."""
    return all(
        _last_of(options, on, off) == off if porcelain else _last_of(options, on, off) != on
        for on, off in DIFF_DRIVERS.items()
    )


def _log_gives(subcommand: str, words: Sequence[str]) -> str | None:
    """The bytes a show, log, whatchanged, or format-patch's words after its subcommand give, as LOG_READERS' comment
    says, or None for a show of blobs, which `_reads` reads by SHOW_BLOB_OPTIONS: each object a word that names a path
    after a revision's `:`. A show of the index's blob gives a checkout's bytes."""
    before = list(words[: words.index(PATHS)]) if PATHS in words else list(words)
    ended = before.index(DIFF_ENDS) if DIFF_ENDS in before else len(before)
    if subcommand == FORMAT_PATCH or _unread_options(before[:ended]) or UNREAD_SPREAD in before:
        return CHECKOUT
    given = [word for word in before[:ended] if word.startswith("-")]
    objects = [word for word in before[:ended] if not word.startswith("-")] + before[ended + 1 :]
    if subcommand == SHOW and any(_names_index(word) for word in objects):
        return CHECKOUT
    if subcommand == SHOW and objects and all(_names_blob(word) for word in objects):
        return None
    options = [_option_name(word) for word in given]
    listed = all(option in LOG_NO_PATCH for option in options)
    if listed and (subcommand != SHOW or SHOW_FORMATS & set(options)):
        return ENTRIES
    known = all(_diff_option(word) is not None for word in given)
    if subcommand == SHOW and known and _drivers_off(True, options):
        return COMMITTED
    return CHECKOUT


def _unread_options(words: Sequence[str]) -> bool:
    """Whether a word before the end of options may be an option the policy cannot read: an unread starred value, which
    may stand for any words, or a word whose text opens with `-` after an unread part, as `f'--{mode}'` does. A value
    that stands for one word, or an f-string that opens with one, is read as a revision or a path, since git refuses a
    ref or object name that opens with `-`; a caller that passes an option's text as a value in a revision's or path's
    place is read as that revision or path, a stated limit. Before a diff, show, or log is given entries or the
    committed bytes, no word there may be one of these."""
    return any(
        word == UNREAD_SPREAD or (word.startswith(UNREAD_PART) and word.removeprefix(UNREAD_PART).startswith("-"))
        for word in words
    )


def _names_index(word: str) -> bool:
    """Whether an object names the index's blob, as `:<path>` and `:<stage>:<path>` do, and not the commit a search of
    messages finds, as `:/<text>` does."""
    return word.startswith(INDEX_OBJECT) and not word.startswith(MESSAGE_SEARCH)


def _names_blob(word: str) -> bool:
    """Whether a show's object names a commit's blob: a `:` after its first character outside any `{...}` group, so a
    revision such as `HEAD@{10:00}` or `main^{/fix: a typo}`, whose `:` its group holds, names a commit, and an object
    that opens with `:`, the index's blob or `:/<text>`, a search of messages, is none."""
    if word.startswith(INDEX_OBJECT):
        return False
    depth = 0
    for index, character in enumerate(word):
        if character == "{":
            depth += 1
        elif character == "}":
            depth = max(depth - 1, 0)
        elif character == ":" and depth == 0 and index > 0:
            return True
    return False


def _option_name(word: str) -> str:
    """An option word's name: the part before `=`, or a short option of DIFF_JOINED a value is joined to."""
    name = word.partition("=")[0]
    return name[:2] if not name.startswith("--") and name[:2] in DIFF_JOINED else name


def _last_of(options: Sequence[str], on: str, off: str) -> str | None:
    """The later of an option and its negation among a diff's options, or None when neither is given."""
    given = [option for option in options if option in (on, off)]
    return given[-1] if given else None


def _diff_option(word: str) -> str | None:
    """How a diff reads an option word: FLAG for one DIFF_FLAGS names, given its value after `=` or joined to a short
    option of DIFF_JOINED, or one DIFF_TAKES_NEXT names given its value after `=`; TAKES_NEXT for one DIFF_TAKES_NEXT
    names given alone; and None for any other, which the policy does not know."""
    name, equals, _ = word.partition("=")
    if word.startswith("--"):
        if name in DIFF_TAKES_NEXT:
            return FLAG if equals else TAKES_NEXT
        return FLAG if name in DIFF_FLAGS else None
    if word in DIFF_TAKES_NEXT:
        return TAKES_NEXT
    if word in DIFF_FLAGS or (word[:2] in DIFF_JOINED and len(word) > 2):
        return FLAG
    return None


def _diff_revisions(before: Sequence[str], ended: int, paths: bool) -> list[str] | None:
    """The revisions a diff's words before `--` name, or None when this cannot place them: with no `--` after them,
    where a word may name a path; past an option of DIFF_FILES, which compare the index or the working tree, or one
    that takes the next word as its value; or where a word before DIFF_ENDS
    is a value, which may be an option, or a run of unread words. Each word between DIFF_ENDS and `--` is a revision,
    whatever a value holds. Its options are known ones, as `_diff_gives` holds them."""
    if not paths or UNREAD_SPREAD in before:
        return None
    revisions: list[str] = []
    for place, word in enumerate(before):
        if place > ended:
            revisions.append(word)
        elif place == ended:
            continue
        elif word.startswith(UNREAD_PART):
            return None
        elif word.startswith("-"):
            if word.partition("=")[0] in DIFF_FILES or _diff_option(word) == TAKES_NEXT:
                return None
        else:
            revisions.append(word)
    return revisions


def _short_options(word: str) -> tuple[bool, bool]:
    """Whether a word of git grep's short options gives a pattern, by -e or -f, and whether its last option takes the
    next word as its value, read as git reads `-nA3` or `-nC 3`: an option that takes a value takes the rest of the
    word when the word holds more, and -O takes the rest whatever it is."""
    for place, letter in enumerate(word[1:], start=1):
        if letter in GREP_OPTIONAL_SHORT:
            return False, False
        if letter in GREP_VALUED_SHORT:
            return letter in GREP_PATTERN_SHORT, place == len(word) - 1
    return False, False


def _abbreviates(name: str) -> bool:
    """Whether a long option's name, before any `=`, is a proper prefix of a GREP_SPELLED one, which a git may take for
    an abbreviation of it."""
    return (
        name.startswith("--") and name not in GREP_SPELLED and any(spelled.startswith(name) for spelled in GREP_SPELLED)
    )


def _grep_gives(words: Sequence[str], line: int) -> str:
    """The bytes the words after `grep` give: a checkout's where it reads the files of the working tree rather than a
    commit, given --no-index, or reaching `--` with no word where git takes a revision, as git reads them, its options
    up to the first other word, then the pattern unless -e or -f gave one, then each revision, --cached reading the
    index instead, and the last of an option and its negation deciding; where an option word is one GREP_LONG or
    GREP_SHORT does not name; and where a word before `--` is unread, as `_unread_options` reads one, or an unread
    starred value. The committed bytes otherwise. A value is read as one word and no option, and a list that ends
    before `--` as one a revision may follow. Raises UnreadCommand, naming `line`, for a long option abbreviating a
    GREP_SPELLED one."""
    before = list(words[: words.index(PATHS)]) if PATHS in words else list(words)
    if _unread_options(before):
        return CHECKOUT
    index, pattern, positionals, files, cached, known = 0, False, 0, False, False, True
    while index < len(words) and words[index] != "--":
        word = words[index]
        name = word.partition("=")[0]
        option = not positionals and (word.startswith("-") or word in GREP_GROUPS)
        if not option:
            positionals += 1
        elif _abbreviates(name):
            raise UnreadCommand(line, f"grep is given {name}, which each git reads as the option it abbreviates there")
        elif word in (GREP_FILES, *GREP_NOT_FILES):
            files = word == GREP_FILES
        elif word in (GREP_INDEX, GREP_NOT_INDEX):
            cached = word == GREP_INDEX
        elif word in GREP_VALUED_LONG:
            index += 1
        elif word.startswith("--"):
            known = known and name in GREP_LONG
        elif word not in GREP_GROUPS:
            gives, takes_next = _short_options(word)
            known = known and _short_known(word)
            pattern = pattern or gives
            index += takes_next
        index += 1
    revisions = positionals - (0 if pattern else 1)
    working_tree = files or (index < len(words) and revisions <= 0 and not cached)
    return CHECKOUT if working_tree or not known else COMMITTED


def _short_known(word: str) -> bool:
    """Whether each letter of a word of grep's short options is one GREP_SHORT names, up to the first that takes a
    value, which takes the rest of the word."""
    for letter in word[1:]:
        if letter not in GREP_SHORT:
            return False
        if letter in GREP_VALUED_SHORT:
            return True
    return len(word) > 1


def _github_reads(node: ast.AST) -> list[tuple[str, str]]:
    """Each GitHub endpoint that reads a commit's tree in the text a string expression renders, with the bytes it
    gives; none for any other node."""
    text = rendered_text(node) if isinstance(node, ast.expr) else None
    if text is None:
        return []
    return [GITHUB_READS[match.group("api") or match.lastgroup or ""] for match in GITHUB_ENDPOINTS.finditer(text)]


def _shell_command(call: ast.Call, resolver: CallableResolver) -> str | None:
    """The command string a call_tables runner runs through a shell, or None for any other call."""
    start = PROCESS_STARTS.get(resolver.name(call.func))
    if start is None:
        return None
    shell = next((keyword.value for keyword in call.keywords if keyword.arg == "shell"), None)
    shell_given = shell is not None and not (isinstance(shell, ast.Constant) and not shell.value)
    command = call_argument(call, *start.command)
    through_shell = start.through_shell or (start.popen_keywords and shell_given)
    if through_shell and isinstance(command, ast.Constant) and isinstance(command.value, str):
        return command.value
    return None


def _excused(
    values: Sequence[ast.expr], not_readers: Mapping[tuple[str, ...], str], used: set[tuple[str, ...]]
) -> bool:
    """Whether a sequence of values is exactly the words of a NOT_READERS entry, every one a string literal, the same
    in number and order; an entry it matches is added to `used`."""
    words = tuple(value.value for value in values if isinstance(value, ast.Constant) and isinstance(value.value, str))
    if len(words) != len(values) or words not in not_readers:
        return False
    used.add(words)
    return True


class UnreadCommand(ValueError):
    """Git words a Python module runs whose reads cannot be read: a shell command that is Bash the grammar refuses, or
    a grep given an abbreviated long option."""

    def __init__(self, line: int, reason: str) -> None:
        super().__init__(reason)
        self.line, self.reason = line, reason


def _unread_command(line: int, error: BashSyntaxError) -> UnreadCommand:
    return UnreadCommand(line, f"not Bash the grammar reads ({error})")


def literal_tuples(tree: ast.Module) -> dict[str, tuple[str, ...]]:
    """The names a module binds at its top level to a tuple display of string literals, with their words, each the
    name's one binding anywhere in the module's tree (`binding_counts`): a starred name `_words` reads in place of its
    items. A list is never read, since its items may change after it is bound, and no name is read in a module that
    imports every name of another, which may bind any."""
    counts = binding_counts(tree)
    if STAR_IMPORT in counts:
        return {}
    found: dict[str, tuple[str, ...]] = {}
    for statement in tree.body:
        if not isinstance(statement, ast.Assign | ast.AnnAssign) or not isinstance(statement.value, ast.Tuple):
            continue
        items = statement.value.elts
        if not all(isinstance(item, ast.Constant) and isinstance(item.value, str) for item in items):
            continue
        for target in _targets(statement):
            if isinstance(target, ast.Name) and counts[target.id] == 1:
                found[target.id] = tuple(str(item.value) for item in items if isinstance(item, ast.Constant))
    return found


def binding_counts(tree: ast.Module) -> dict[str, int]:
    """How many times each name is bound anywhere in a module's tree, in any scope: a store or a deletion of it, a
    parameter, a type parameter, an import, a `global` declaration, which `exec` may rebind it through, a def or class
    of its name, an except clause's name, and a match pattern's capture; an import of every name counts under
    STAR_IMPORT. A type alias's name is a store, and a `nonlocal` declaration compiles only beside a binding of its
    name in a function around it, so neither needs a count of its own."""
    counts: dict[str, int] = defaultdict(int)
    for node in ast.walk(tree):
        names: list[str | None] = []
        if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            names = [node.id]
        elif isinstance(node, ast.arg):
            names = [node.arg]
        elif isinstance(node, ast.alias):
            names = [node.asname or node.name.split(".")[0]]
        elif isinstance(node, ast.Global):
            names = list(node.names)
        elif isinstance(node, BINDING_NAMED):
            names = [node.name]
        elif isinstance(node, ast.MatchMapping):
            names = [node.rest]
        for name in names:
            if name is not None:
                counts[name] += 1
    return counts


def spliced_words(
    tree: ast.Module, path: Path, tables: Mapping[Path, Mapping[str, tuple[str, ...]]]
) -> dict[str, tuple[str, ...]]:
    """The starred names a module's words may splice, with their words: its own literal tuples, and each one a
    `from <module> import <name>` takes from a module beside it that `tables` holds, under the name it binds, where
    that import is the name's one binding in the module (`binding_counts`)."""
    spliced = dict(tables.get(path, {}))
    counts = binding_counts(tree)
    if STAR_IMPORT in counts:
        return spliced
    for statement in tree.body:
        if isinstance(statement, ast.ImportFrom) and statement.level == 0 and statement.module is not None:
            beside = tables.get(path.parent / f"{statement.module}.py", {})
            for alias in statement.names:
                bound = alias.asname or alias.name
                if alias.name in beside and counts[bound] == 1:
                    spliced[bound] = beside[alias.name]
    return spliced


def _splices(tree: ast.Module, spliced: Mapping[str, tuple[str, ...]]) -> set[int]:
    """The module-level literals of the tuples a module splices into its own words, by the id of each literal: a diff
    such a literal holds is read where it is spliced, with its revisions, not as a reader of its own."""
    starred = {
        value.value.id
        for node in ast.walk(tree)
        for value in _read_values(node)
        if isinstance(value, ast.Starred) and isinstance(value.value, ast.Name)
    }
    return {
        id(statement.value)
        for statement in tree.body
        if isinstance(statement, ast.Assign | ast.AnnAssign)
        and statement.value is not None
        and any(isinstance(target, ast.Name) and target.id in starred & set(spliced) for target in _targets(statement))
    }


def _read_values(node: ast.AST) -> Sequence[ast.expr]:
    """The values the policy reads as git's words at a node: a list's or a tuple's items, and the arguments of a call
    that names git. A starred name anywhere else, as a helper's argument, is no splice of its words."""
    if isinstance(node, ast.List | ast.Tuple):
        return node.elts
    if isinstance(node, ast.Call) and runtime_support.names_git(node.func):
        return node.args
    return ()


def _targets(statement: ast.Assign | ast.AnnAssign) -> list[ast.expr]:
    return statement.targets if isinstance(statement, ast.Assign) else [statement.target]


def python_tree_reads(
    tree: ast.Module,
    not_readers: Mapping[tuple[str, ...], str] = NOT_READERS,
    used: set[tuple[str, ...]] | None = None,
    spliced: Mapping[str, tuple[str, ...]] | None = None,
) -> list[tuple[int, str, str, str]]:
    """Each read of a commit's tree a Python module's git words and GitHub endpoints make, as (line, scope, reader,
    bytes), with the reader as `git <subcommand>` or the GitHub endpoint it names, in the order a walk of the module
    meets them, past each sequence of git's words that is exactly the words of a `not_readers` entry, which is added to
    `used`. Raises UnreadCommand, naming its line, for a command a call runs through a shell that is Bash the grammar
    refuses, as script_git_subcommands raises UnreadScript for such a script, and for a grep given an abbreviated long
    option."""
    resolver = CallableResolver(tree)
    excusing: set[tuple[str, ...]] = set() if used is None else used
    splicing = spliced if spliced is not None else literal_tuples(tree)
    splices = _splices(tree, splicing)
    given = _git_lists(tree)
    joined = _joined_lists(tree)
    subscripts = {id(node.slice) for node in ast.walk(tree) if isinstance(node, ast.Subscript)}
    found: list[tuple[int, str, str, str]] = []
    for node, scope in scoped_nodes(tree.body):
        readings: list[tuple[str, str] | None] = []
        if isinstance(node, ast.List | ast.Tuple):
            if not _excused(node.elts, not_readers, excusing):
                git = id(node) in given or (id(node) not in subscripts and _opens_with_git(node.elts))
                words = _words(node.elts, splicing)
                reading = _reads([*words, UNREAD_SPREAD] if id(node) in joined else words, node.lineno, git=git)
                if not (id(node) in splices and reading is not None and reading[0] in DIFF_READERS):
                    readings.append(reading)
        elif isinstance(node, ast.Call):
            if runtime_support.names_git(node.func) and not _excused(node.args, not_readers, excusing):
                readings.append(_reads(_words(node.args, splicing), node.lineno, git=_runs_git_words(node.func)))
            if isinstance(node.func, ast.Attribute) and node.func.attr == FILE_AT:
                readings.append((f"{GIT} {CAT_FILE}", COMMITTED))
            command = _shell_command(node, resolver)
            if command is not None:
                with refusing(functools.partial(_unread_command, node.lineno)):
                    subcommands = bash_git_subcommands(command, powershell_script_commands)
                readings += [_subcommand_reads(subcommand) for subcommand in subcommands]
        readings += _github_reads(node)
        found += [(getattr(node, "lineno", 0), scope, *reading) for reading in readings if reading is not None]
    return found


def _opens_with_git(values: Sequence[ast.expr]) -> bool:
    """Whether a list's or tuple's first item is a string literal that names the git program, as `_words` reads one, as
    in `subprocess.run(["git", "blame", path])`, `["/usr/bin/git", ...]`, or the dashed `["git-blame", ...]`, whose
    words are git's wherever the list is passed; a subscript's, as `Literal["git", ...]`, is a type or an index, never a
    command, and python_tree_reads passes it over."""
    first = values[0] if values else None
    if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
        return False
    program = powershell_program(first.value)
    return program == GIT or git_client.dashed_subcommand(program) is not None


def _runs_git_words(function: ast.expr) -> bool:
    """Whether a call named for git runs the words it is given: one named for git itself, as `git_output` or `git`, or a
    method of GIT_ARGUMENT_METHODS, as `git.output`; any other method of a git client, as `commit_of`, names its own
    subcommand, so a word given it, such as a ref, is no subcommand."""
    if not isinstance(function, ast.Attribute):
        return True
    named = ast.Name(id=function.attr, ctx=ast.Load())
    return function.attr in runtime_support.GIT_ARGUMENT_METHODS or runtime_support.names_git(named)


def _git_lists(tree: ast.Module) -> set[int]:
    """The lists and tuples a module gives a call as the words git runs: every list or tuple argument, in any position
    or by keyword, of a call named for git that runs the words it is given (`_runs_git_words`), as
    `git_output(git, repository, ["blame", path])`, or of a method of GIT_ARGUMENT_METHODS on a receiver names_git reads
    as a git client, as `git.output(["rev-parse", "HEAD"])`, each operand of a `+` such an argument is among them."""
    return {
        id(part)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and _gives_git_words(node.func)
        for argument in [*node.args, *(keyword.value for keyword in node.keywords)]
        for part in _joined_parts(argument)
        if isinstance(part, ast.List | ast.Tuple)
    }


def _joined_parts(value: ast.expr) -> list[ast.expr]:
    """A value's operands, read through every `+`, as `["rev-list"] + options` gives both; any other value alone."""
    if isinstance(value, ast.BinOp) and isinstance(value.op, ast.Add):
        return [*_joined_parts(value.left), *_joined_parts(value.right)]
    return [value]


def _joined_lists(tree: ast.Module) -> set[int]:
    """The lists and tuples that are an operand of `+`, as `["diff-tree"] + options`, whose words the other operand
    continues or precedes, so each is read as followed by an unread run of words, which fails closed."""
    return {
        id(operand)
        for node in ast.walk(tree)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add)
        for operand in (node.left, node.right)
        if isinstance(operand, ast.List | ast.Tuple)
    }


def _gives_git_words(function: ast.expr) -> bool:
    """Whether a call's lists and tuples are the words git runs: a call named for git that runs the words it is given,
    or a method of GIT_ARGUMENT_METHODS on a receiver names_git reads as a git client."""
    if runtime_support.names_git(function) and _runs_git_words(function):
        return True
    return (
        isinstance(function, ast.Attribute)
        and function.attr in runtime_support.GIT_ARGUMENT_METHODS
        and runtime_support.names_git(function.value)
    )


def _subcommand_reads(subcommand: str) -> tuple[str, str] | None:
    """The reading of a git a shell runs, read by its subcommand alone, as followed by an unread run of words, so a
    reader there gives a checkout's bytes; a non-reader of NON_READER_SUBCOMMANDS is read with no words, so it reads as
    none whatever its options, a stated limit."""
    return _reads([subcommand] if subcommand in NON_READER_SUBCOMMANDS else [subcommand, UNREAD_SPREAD], git=True)


def _script_reads(path: Path) -> list[tuple[int, str, str, str]]:
    """Each read of a commit's tree a Bash or PowerShell script makes, with the script itself as its scope."""
    readings = [_subcommand_reads(subcommand) for subcommand in sorted(script_git_subcommands(path))]
    return [(1, MODULE_SCOPE, *reading) for reading in readings if reading is not None]


def _promise(reads: Iterable[tuple[str, str]]) -> str | None:
    """The bytes a scope's reads promise: a checkout's when any gives them, else the committed bytes when any gives
    those, else the entries; None when it gives both a checkout's and the committed bytes."""
    given = {given for _, given in reads}
    if {CHECKOUT, COMMITTED} <= given:
        return None
    return CHECKOUT if CHECKOUT in given else COMMITTED if COMMITTED in given else ENTRIES


def checked_scopes(tree: ast.Module, checks: Mapping[str, str]) -> set[str]:
    """The scopes `checks` names that call their check by its name, where the module defines that check as a function
    at its top level."""
    defined = {
        statement.name for statement in tree.body if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef)
    }
    return {
        scope
        for node, scope in scoped_nodes(tree.body)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == checks.get(scope)
        and node.func.id in defined
    }


@dataclass(frozen=True)
class _Found:
    """Each scope's reads of a commit's tree as (line, reader, bytes), the NOT_READERS words a sequence spells, the
    scopes that call the check named for them, and the files whose reads are not known, whose entries no check calls
    stale."""

    reads: dict[tuple[str, str], list[tuple[int, str, str]]]
    used: set[tuple[str, ...]]
    checked: set[tuple[str, str]]
    unread: set[str]


def _found_reads(
    root: Path,
    paths: list[Path],
    not_readers: Mapping[tuple[str, ...], str],
    checks: Mapping[str, Mapping[str, str]],
    problems: list[str],
) -> _Found:
    """What the files hold; a file no reader can read, or one whose git cannot be read, is added to `problems` and
    named in the answer's `unread`, and its reads go unread."""
    unread: set[str] = set()
    found: dict[tuple[str, str], list[tuple[int, str, str]]] = defaultdict(list)
    for path in (path for path in paths if path.suffix in SHELL_SCRIPTS):
        name = path.relative_to(root).as_posix()
        try:
            script_reads = _script_reads(path)
        except UnreadScript as error:
            problems.append(f"{name}: cannot read the git it runs: {error.reason}")
            unread.add(name)
            continue
        for line, scope, reader, given in script_reads:
            found[(name, scope)].append((line, reader, given))
    used: set[tuple[str, ...]] = set()
    checked: set[tuple[str, str]] = set()
    modules = [path for path in paths if path.suffix == ".py"]
    trees = list(python_trees(modules, root, problems))
    unread |= {path.relative_to(root).as_posix() for path in modules} - {name for _, name, _ in trees}
    tables = {path: literal_tuples(tree) for path, _, tree in trees}
    for path, name, tree in trees:
        if name == POLICY:
            # The catalogue's own keys spell the words they excuse, so they would excuse themselves.
            body = [statement for statement in tree.body if statement_scope(statement) != NOT_READERS_NAME]
            tree = ast.Module(body=body, type_ignores=[])
        try:
            module_reads = python_tree_reads(tree, not_readers, used, spliced_words(tree, path, tables))
        except UnreadCommand as error:
            problems.append(f"{name}:{error.line}: cannot read the git it runs: {error.reason}")
            unread.add(name)
            continue
        for line, scope, reader, given in module_reads:
            found[(name, scope)].append((line, reader, given))
        checked |= {(name, scope) for scope in checked_scopes(tree, checks.get(name, {}))}
    return _Found(found, used, checked, unread)


def _reader_problem(name: str, scope: str, reads: list[tuple[int, str, str]], listed: str | None) -> str | None:
    """What is wrong with a scope's reads of a commit's tree against the bytes its entry promises, or None."""
    line, reader, _ = reads[0]
    promised = _promise((reader, given) for _, reader, given in reads)
    if promised is None:
        return (
            f"{name}:{line} {scope} reads both a checkout's bytes and the committed bytes of a commit's tree; "
            f"split it into one reader for each, each named in {POLICY}'s TREE_READERS; see {DECISION}"
        )
    if listed is None:
        excuse = ", or in NOT_READERS if the words never reach git" if reader.startswith(f"{GIT} ") else ""
        return (
            f"{name}:{line} {scope} reads a commit's tree with {reader}, which TREE_READERS in {POLICY} does not "
            f"name; name it there with the bytes it promises ({', '.join(sorted(PROMISES))}){excuse}; see {DECISION}"
        )
    if listed != promised:
        return (
            f"{name}:{line} {scope} reads {promised} bytes of a commit's tree, but TREE_READERS in {POLICY} "
            f"promises {listed}; keep the bytes its callers rely on, or change its entry with every caller in "
            f"view; see {DECISION}"
        )
    return None


def _check_problems(checks: Mapping[str, Mapping[str, str]], found: _Found) -> list[str]:
    """Each entry of `checks` whose scope reads no archive of a commit's tree, or does not call the check it names, a
    function its module defines."""
    problems: list[str] = []
    for name, scopes in sorted(checks.items()):
        if name in found.unread:
            continue
        for scope, check in sorted(scopes.items()):
            if not any(reader in ARCHIVE_READS for _, reader, _ in found.reads.get((name, scope), [])):
                problems.append(
                    f"{POLICY}: CHECKED_READERS names {name} {scope}, which reads no archive of a commit's tree; "
                    "remove the entry"
                )
            elif (name, scope) not in found.checked:
                problems.append(
                    f"{name} {scope} does not call {check!r} by its name, a function its module defines, which "
                    f"CHECKED_READERS in {POLICY} names as the check that holds its archive to the committed bytes; "
                    f"without it the archive gives a checkout's bytes; see {DECISION}"
                )
    return problems


def tree_reader_problems(
    root: Path,
    files: Iterable[Path] | None = None,
    readers: Mapping[str, Mapping[str, str]] = TREE_READERS,
    not_readers: Mapping[tuple[str, ...], str] = NOT_READERS,
    checks: Mapping[str, Mapping[str, str]] = CHECKED_READERS,
) -> list[str]:
    """Report each reader of a commit's tree that `readers` does not name, each one whose reads give other bytes than
    its entry promises, an archive's read giving the committed bytes only in a scope that calls the check `checks`
    names for it, each scope that gives both a checkout's and the committed bytes, each entry of `readers` that names no
    reader, each entry of `checks` whose scope reads no archive or does not call its check, each entry of `not_readers`
    that no sequence spells or that gives no reason, and each promise PROMISES does not name. A file whose git cannot
    be read is named, and no entry it may need is called stale."""
    problems: list[str] = []
    found = _found_reads(root, code_files(root, files, {".py", *SHELL_SCRIPTS}), not_readers, checks, problems)
    for (name, scope), reads in sorted(found.reads.items(), key=lambda item: (item[0][0], item[1][0][0], item[0][1])):
        if (name, scope) in found.checked:
            reads = [(line, reader, COMMITTED if reader in ARCHIVE_READS else given) for line, reader, given in reads]
        problem = _reader_problem(name, scope, reads, readers.get(name, {}).get(scope))
        if problem is not None:
            problems.append(problem)
    problems += [
        f"{POLICY}: TREE_READERS names {name} {scope}, which reads no commit's tree; remove the entry"
        for name, scopes in sorted(readers.items())
        for scope in sorted(scopes)
        if name not in found.unread and (name, scope) not in found.reads
    ]
    problems += _check_problems(checks, found)
    # Only a Python sequence can use a NOT_READERS entry, so an unread script leaves that check as it is.
    every_module_read = not any(name.endswith(".py") for name in found.unread)
    problems += [
        f"{POLICY}: NOT_READERS names the words {words!r}, which no sequence spells; remove the entry"
        for words in sorted(not_readers)
        if every_module_read and words not in found.used
    ]
    problems += [
        f"{POLICY}: NOT_READERS gives the words {words!r} no reason; state why they never reach git"
        for words, reason in sorted(not_readers.items())
        if not reason.strip()
    ]
    problems += [
        f"{POLICY}: TREE_READERS promises {promise!r} for {name} {scope}, which PROMISES does not name"
        for name, scopes in sorted(readers.items())
        for scope, promise in sorted(scopes.items())
        if promise not in PROMISES
    ]
    return problems


class TreeReaderPolicies(unittest.TestCase):
    def test_every_reader_of_a_commit_s_tree_is_named_with_the_bytes_it_promises(self) -> None:
        # The code-review snapshot promises the committed bytes and deploy.py --at a checkout's, on purpose; a reader
        # added or changed is checked against the others here.
        self.assertEqual([], tree_reader_problems(REPOSITORY_ROOT))
