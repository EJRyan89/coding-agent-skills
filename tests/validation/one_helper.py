"""Each concept read in one helper is read only through it: the place lookups, closing references, a
checkout's status, a checkout's changes against a commit, a pull request's files, a repository path read from a
snapshot, an owner/name pattern, a remote's URL, a review's identity, a Markdown escape, a written date or time, a
suite's listing of the checkout, the order a listing is sorted in, and an index file given to git.

Outside review passes kept finding one concept implemented twice, with one copy fixed and the other left behind. The
duplication policy catches a copied definition, not a concept implemented again with other code, so this policy holds
each concept below to its helper.

Place lookups. PLACE_LOOKUPS names them: checkout_of in tools/worktrees.py. Each raises git_client's GitError where git
cannot say where a call acts, and a place git cannot read is no answer that it lies outside every checkout, so every
path that reaches one treats any GitError, of any kind, as an unknown place. The policy reads the modules PLACE_LOOKUPS
names and follows each call in them that reaches a lookup: a function of the same module called by its name, a method
called through self or cls in its class, or through any other receiver when one class of the module alone defines a
method by that name, and a function of another module it names called through that module's name. A call is caught where
it stands in the body of a try whose first handler for a GitError, an except naming GitError or a class GitError derives
from, or a bare except, does not raise the error it caught again; a handler that raises another error converts every
kind alike and catches it. A scope with a call of a lookup, or of a scope that lets a lookup's GitError out, that is not
caught lets that GitError out itself. It fails:
- a handler that catches such a GitError and treats its kinds apart: one that reads, of the error it caught, an
  attribute that tells one GitError from another, each one a GitError holds that a RuntimeError does not, as git_client
  defines them, such as `kind` or `answered`, or that tests it with isinstance against no class GitError derives from;
- a scope nothing calls that lets one escape: a function no function of those modules calls, and a module's own
  statements, such as its `__main__` block, so every entry point ends a place lookup's GitError in a handler.
PLACE_LOOKUP_SANCTIONS names a scope held to neither, by its module and its scope, with the reason; an entry that
sanctions nothing, one with no reason, a module PLACE_LOOKUPS names that is not there or does not parse, and a lookup it
names that its module does not define or no call in those modules reaches, fail, so a path the policy cannot measure
never passes.

Closing references. ejryan89-skill-core's closing_references.py is the one reader of the issues a pull request closes,
and holds the one copy of GitHub's closing keywords, CLOSING_KEYWORDS, which this policy reads from it. In every
non-test module ruff formats but the helper, it fails:
- a string literal given as the pattern to a function of `re` that takes one, or bound once at module level to a name
  given so, that finds a closing keyword before an issue reference: for a keyword the literal spells, the pattern finds
  a match that runs from the keyword into the reference in the keyword followed by one of SAMPLE_REFERENCES, and none
  in the same text with the keyword's letters replaced;
- a string literal holding a closing keyword before the start of an issue reference, as the helper's CLOSING_START
  reads one, that is compared with `==`, `!=`, `in`, or `not in`, or given to a method of `str`;
- a call of the helper's closing_references, which reads one text, and a match of its CLOSING_REFERENCE over anything
  but the text pull_request_text joins from a title and a body, since a pull request's squash commit carries both;
- a call of pull_request_references or pull_request_text not given both a title and a body, or given a literal None for
  either.

Stated limits, each one a fixture in tests/validation/test_one_helper.py shows:
- A place lookup handed on as a value, as `map(checkout_of, paths)`, is not followed, and neither is a call from a
  module PLACE_LOOKUPS does not name. A method reached through a receiver whose method name more than one class of the
  module defines is not followed, so that method reads as an entry point.
- A handler that reads a kind through a function it hands the error to, or through an alias of the error it caught, as
  `error = exc; error.kind`, or tests the error's class other than by isinstance, as `type(error) is GitError`, is read
  as treating every kind alike, and so is a handler that raises a new GitError from the one it caught.
- A handler that catches only a class derived from GitError is read as not catching, so the error is followed to the
  next handler, and where that is an `except Exception`, nothing is refused.
- The rule reads whether a handler tells kinds apart, never what it makes of the place: `except GitError: hub = None`
  passes, and so does a lookup whose error reaches an `except Exception`.
- Only the lookups PLACE_LOOKUPS names are followed: a git call a scope makes itself is not.
- A GitError that `contextlib.suppress` catches is not read as caught, so its scope reads as letting it out.
- An error kept and raised after its handler, as a lookup that raises its first failure once every place is looked up
  would, is read as caught.
- A pattern built from names or formatted values, joined with `+`, bound to a name inside a function, or given by
  keyword as `pattern=`, a keyword written as a character class, as `[Cc]loses`, and a pattern that needs text before
  the keyword, as `^- closes #(\\d+)`, are not read, and neither is a keyword compared alone, as `word == "closes"`,
  since a state such as `"closed"` or a subcommand such as `resolve` is compared the same way.
- A title or a body given as a literal empty string is read as given.
- A module that applies the helper's own patterns, as implement-change's pull_request.py applies BARE_CLOSING_LINE to a
  body line, reads the keywords through the helper, and is not refused.
- A Bash or PowerShell script, a workflow, and a Markdown fence are not read.

Status reads. ejryan89-skill-core's git_worktrees.py is the one reader of what `git status` lists for a checkout: its
`changes` passes `--no-optional-locks`, since a status otherwise refreshes the checkout's index and writes it back
under its lock, which a session committing in that checkout at the same moment needs. In every non-test module ruff
formats but the helper, it fails a call given git arguments whose subcommand, as git_client's `subcommand` reads it
past git's own options, is `status`: a list or a tuple given by position, or a run of strings given one at a time to a
wrapper that takes `*arguments`, as `git(services, root, "status", "--porcelain")`, that holds an option after the
subcommand. An element that is not a string literal or a name the module binds once at its top level to one is read
as a value, so `["-C", path, "status"]` is read as `status`. A module states why a scope runs status itself in a
module-level STATUS_READ_ALLOWED = {scope: reason}; an entry that sanctions nothing, or one with no reason, fails. Its
stated limits, each one a fixture in tests/validation/test_one_helper.py shows:
- Arguments bound to a name first, joined with `+`, given by keyword, or led by a starred element are not read.
- A run of strings given one at a time ends at the first argument that is not one, so `git("-C", path, "status")` is
  not read, and a run with no option after `status`, as `git("status")`, is not read, since a word given alone, as
  `entry.get("status")`, is spelled alike.
- A run of strings given one at a time to a call that is not git's, where `status` is followed by a word that starts
  with `-`, as `entry.get("status", "-")` or `parser.add_argument("status", "-s")`, is refused all the same, and its
  scope states why in STATUS_READ_ALLOWED; no repository code writes one.
- An argument list that names the program first, as `["git", "status"]`, reads `git` as its subcommand, and one that
  names git's dashed program, as `["git-status"]`, reads that program as its subcommand; every git call goes through
  GitClient, which names the program itself.
- A Bash or PowerShell script, a workflow, and a Markdown fence are not read; no Bash or PowerShell script in the
  repository but the suites runs `git status` without `--no-optional-locks`, and the suites' own, as the update
  fixture's self-tests of its setup helper, read throwaway repositories.

Working-tree diff reads. ejryan89-skill-core's working_tree_changes.py is the one reader of what a checkout changed
against a commit: its `changed_since` reads `git diff` with `diff.autoRefreshIndex` off, its `NO_REFRESH`, since a
`diff` that compares the working tree otherwise refreshes the checkout's index and writes it back under its lock, which
`--no-optional-locks` does not stop, and settles the rest on a copied index. In every non-test module ruff formats but
the helper, it fails a call given git arguments, read as the status rule reads them, and a list or a tuple display no
call is given, as one bound to a name or looped over before a call takes it, that holds an option after its subcommand
and names a revision, whose subcommand is `diff` and that compare the working tree: no `--cached`, `--staged`, or
`--no-index` before `--`, and at most one revision there, a word that does not start with `-`, each element that spells
no string counting as one and a formatted string whose literal text holds `..` as two, unless git's own options before
`diff` hold `NO_REFRESH`'s pair, spelled out or as a leading `*NO_REFRESH`, as a caller that reads a patch, which
compares content itself, gives it. A module states why a scope runs such a diff itself in a module-level
WORKING_TREE_DIFF_ALLOWED = {scope: reason}; an entry that sanctions nothing, or one with no reason, fails. Its stated
limits, each one a fixture in tests/validation/test_one_helper.py shows:
- Arguments joined with `+` or given by keyword are not read, and neither is a list or a run that holds a starred
  element other than a leading `*NO_REFRESH`, whose revisions cannot be counted.
- A display no call is given that names no revision, as an options-only prefix a later call completes with a starred
  element, is not read, so a prefix completed with no revision is not either.
- A run of strings given one at a time with no option after `diff`, as `git("diff")`, is not read, since a word given
  alone, as `entry.get("diff")`, is spelled alike.
- A value that names two revisions without `..` in its literal text, as a name bound to `"a...b"`, counts as one, so a
  diff of two commits given that way is refused; no repository code writes one.
- A Bash or PowerShell script, a workflow, and a Markdown fence are not read.

Pull request files. ejryan89-code-review-core's review_github.py is the one reader of GitHub's files endpoint of a pull
request: its GitHubClient.list_pull_files reads the pull request's count of changed files and its head before the
pages, and answers with a PullFiles whose checks, each public method or property the class defines, which this policy
reads from the class, tell a caller whether the listing is cut short of that count (`cut`) and whether the head moved
from the one the caller reads the change at (`moved_from`). In every non-test module ruff formats but the helper, it
fails:
- a string literal, or an f-string read with each formatted value as a value, that spells `pulls/<number>/files` with
  the number a literal or a value, ending at a word end, so `pulls/{n}/filesystem` is not the endpoint;
- a call of a function or a method named list_pull_files whose result is not bound to one name, as by `listing = ...`
  or an assignment expression, or whose scope does not read every one of the checks as an attribute of that name or of
  the assignment expression that binds it, as `(listing := github.list_pull_files(...)).cut`.
PULL_FILES_SANCTIONS names a scope that reads the endpoint itself, by its module and its scope, with the reason; an
entry that sanctions nothing, or one with no reason, fails. It names the shepherd's every_file, which pages the
endpoint through ejryan89-skill-core's gh client: this policy holds only that the scope still reads the endpoint, and
the shepherd's own suite, in the test SHEPHERD_FILES_TEST names, which the fixture suite holds is there, holds that it
refuses a listing short of the count and one read while the head moved. Its stated limits, each one a fixture in
tests/validation/test_one_helper.py shows:
- An endpoint joined with `+`, built by `format()`, `%`, or `str.join`, or spelled as `/files` after a value that holds
  the rest, as `f"{pull}/files"`, is not read.
- gh's own reader of a pull request's files, `--json files`, and GraphQL's `files` connection are not read.
- A check anywhere in the scope counts, before the read or in a branch that never runs, and a check made in another
  function the listing is handed to does not.
- A Bash or PowerShell script, a workflow, and a Markdown fence are not read.

Snapshot paths. ejryan89-skill-core's diff_paths.py is the one reader of a snapshot's file by its repository path: its
snapshot_path judges the name with unsafe_snapshot_name, the rule the snapshot's writer applies, and then holds the
joined path inside the resolved root, so a name that leads out through a link is refused too. In every non-test module
ruff formats but the helper, it fails a scope that gives a name to the helper's unsafe_snapshot_name, resolved through
the module's imports, and joins that same name onto a path itself: by `/`, by a `joinpath` method, or by os.path's,
posixpath's, or ntpath's `join`, the name anywhere inside an operand. A scope that judges a name without joining it,
as a manifest's reader that refuses a listed name does, passes. A module states why a scope joins one itself in a
module-level SNAPSHOT_PATH_READ_ALLOWED = {scope: reason}; an entry that sanctions nothing, or one with no reason,
fails. Its stated limits, each one a fixture in tests/validation/test_one_helper.py shows:
- A name judged in one scope and joined in another, joined under another name, or judged as anything but a name, as
  `entry.path`, is not read.
- A join by `Path(root, name)`, by `/=`, or in an f-string, and a judge given the name by keyword, are not read.
- A join with no judge at all is not read: the rule finds a second judge of a snapshot path, never a reader that judges
  nothing.

Repository names. ejryan89-skill-core's github_remote.py holds the one spelling of the characters a repository's owner
and name hold, REPOSITORY_CHARACTERS, and OWNER_AND_NAME, an owner and a name of them, which closing_references.py,
repo-cleanup's pr_status.py, and the review core's review_config.py build on; review_config's repository identity keeps
its narrower rule, a login for the owner and a name never made only of dots, on top of the class. The policy reads the
class from the helper. In every non-test module ruff formats but the helper, it fails a string literal that spells an
owner/name pattern with its own class: a character class that takes exactly the characters the helper's takes, of
every ASCII character and a letter outside it, then a quantifier, lazy or not, a `/`, escaped or not, and the same class
again, its characters in any order, either class in a group or not: plain, non-capturing, or named, as
`(?P<owner>[...]+)/(?P<name>[...]+)` with the class in each group. A class `re` cannot compile, as `[\\q]`, measures
as nothing, so it neither raises nor reads as the helper's. A module states why a scope spells one in a module-level
REPOSITORY_PATTERN_ALLOWED = {scope: reason}; an entry that sanctions nothing, or one with no reason, fails. Its
stated limits, each one a fixture in tests/validation/test_one_helper.py shows:
- Each class is measured as written, under no flags, and the flags a pattern is compiled with are not read: a class
  that takes another set of characters is another class, so `[\\w.-]`, which takes letters outside ASCII unless
  `re.ASCII` is set, and `[a-z0-9_.-]`, which takes no capital unless `re.IGNORECASE` is set, are not read under those
  flags either. Neither is a class whose body holds what `re` reads as a set operation, as `--`.
- A pattern joined with `+`, split by an f-string's formatted value, spelled with spaces around the `/` in a verbose
  pattern, or with a possessive quantifier, as `++`, and a bytes literal are not read.
- A Bash or PowerShell script, a workflow, and a Markdown fence are not read.

Remote URLs. ejryan89-skill-core's github_remote.py is the one reader of the GitHub repository a checkout's remote
names: its `remote_repository` reads the URL git fetches from, `insteadOf` applied, before the configured one, and
refuses a remote with more than one URL. In every non-test module ruff formats but the helper, it fails git arguments
that read a remote's URL: a list or a tuple display, or a run of strings given a call one at a time, whose subcommand is
`remote` followed by `get-url`, or `config` reading `remote.<name>.url`, in any case and with the name formatted in or
not. A `config` reads by one of git_client's CONFIG_READ_ACTIONS or CONFIG_READ_OPTIONS, or by naming the setting alone
with no option that unsets it. A module states why a scope reads one itself in a module-level
REMOTE_URL_READ_ALLOWED = {scope: reason}; an entry that sanctions nothing, or one with no reason, fails. Its stated
limits, each one a fixture in tests/validation/test_one_helper.py shows:
- Arguments joined with `+`, and a setting's name built any way but as a string or a formatted string, are not read.
- A URL read another way, as by `ls-remote --get-url`, `remote -v`, `config --list`, or `config --get-regexp` with a
  pattern, is not read; no repository code reads one so.
- An argument list that names the program first, as `["git", "remote", "get-url", "origin"]`, reads `git` as its
  subcommand; every git call goes through GitClient, which names the program itself.
- A Bash or PowerShell script, a workflow, and a Markdown fence are not read.

Review identity. ejryan89-code-review-core's review_records.py is the one reader of a review's identity: its
review_identity gives a record's repository, in the one form a repository identity is compared in, its pull request
number, head, the base branch's tip when the review ran, and version. A reader that keys reviews by the head alone takes
a later review of that head, as a re-review on another base is, for the one before, so it keys them by the identity or
states why the head is its key: review-insights' verdict flips and reviewer disagreements do, since a record holds the
base branch's tip, not the merge base its review diffed against, and a key by that tip would split every rerun of an
unmoved head once main moved. In every non-test module ruff formats but the helper, it fails a scope that keys reviews
by a record's head, RECORD_HEAD read as `<expression>["pull_request"]["head_sha"]`, alone or beside other fields, read
there or through a name the scope binds by `=` to an expression holding it: a subscript's index; the first argument of a
dictionary's setdefault, get, or pop; a dictionary display's or comprehension's key; a set display's or comprehension's
element; the left side of an `in` or `not in` test; and the key of itertools.groupby, given by position or by keyword,
under any name it is imported by. A head read as a value, compared with `==`, or given to a call passes. A module states
why a scope keys one itself in a module-level
REVIEW_IDENTITY_ALLOWED = {scope: reason}; an entry that sanctions nothing, or one with no reason, fails. Its stated
limits, each one a fixture in tests/validation/test_one_helper.py shows:
- A head read by `.get("head_sha")`, or through the pull request bound to a name first, as `pull["head_sha"]`, is not
  read, and neither is a head held as an attribute, as the shepherd's `Reviewed.head` or a reviewed_head answer's
  `["head_sha"]`, which review_identity's own reader built.
- A name bound by unpacking, as `number, head = ...`, or bound in one scope and used as a key in another, is not
  followed, and neither is a name bound by an annotated assignment, a `for` or comprehension target, or a `match`
  capture.
- A head added to a set by a method, as `seen.add(...)`, is not read as a key, and neither is a head counted or
  deduplicated by `collections.Counter(...)` or `dict.fromkeys(...)`, or looked up by `list.index`.
- A comparison of two heads, as `since_sha == head_sha`, is not read: pr_change's Query decides it as one_comparison
  and same_head, the same head on the same base and on another one, which the fake change detectors in the suites
  call too.
- A Bash or PowerShell script, a workflow, and a Markdown fence are not read.

Markdown escapes. ejryan89-skill-core's markdown_literal.py is the one Markdown escaper for text a script did not
write: its markdown_literal and markdown_line encode every punctuation character as a character entity, so the text can
neither add a table cell nor open a comment, a link, or a mention. A hand-written escape of one character, as a pipe
escaped by a backslash or by `&#124;`, leaves every other one live. In every non-test module ruff formats but the
helper, it fails a replacement whose result holds MARKDOWN_ESCAPE, a pipe escaped by a backslash or a numeric character
reference: the second argument of re.sub or re.subn, under any name it is imported by, or their `repl`; the second
argument of a `replace` method, or the third of str.replace called unbound; the first argument or `repl` of any other
`sub` or `subn` method, a compiled pattern's; and a value of a dictionary display or comprehension given to a
`maketrans` or `translate` method. The replacement is read as a string literal, a name the module binds once at its
top level to one, an f-string with each value it fills in read as a digit, or a lambda's body. A module states why a
scope escapes by hand in a module-level MARKDOWN_ESCAPE_ALLOWED = {scope: reason}, as an escape inside a code span,
where an entity shows raw, must; an entry that sanctions nothing, or one with no reason, fails. A `replace` of a pipe
by any other text, which non-Markdown text also uses, is not refused. Its stated limits, each one a fixture in
tests/validation/test_one_helper.py shows:
- A named character reference, as `&lt;`, which an HTML or XML writer writes too, is not read.
- An escape built outside a replacement, as a join of each character's entity, is not read.
- A replacement given through a local name, a call's result, or a function other than a lambda is not read.
- A replacement built by an operator or an f-string's filled-in name, as `"&#%d;" % 124`, `"\\\\" + "|"`, or
  `f"{PIPE}"`, is not read.
- A mapping given to a `maketrans` or `translate` method through a name, a module-level one included, is not read.
- A Bash or PowerShell script, a workflow, and a Markdown fence are not read.

Written dates and times. ejryan89-skill-core's calendar_date.py is the one reader of a date or a time a script did not
write: each reader there takes one form, whatever the interpreter, and gives a time in UTC. `fromisoformat` alone also
reads a week date and the basic form, which a slice of the text's first ten characters then reads as another day or
none, and leaves each caller to decide what a time with no offset means. In every non-test module ruff formats but the
helper, it fails an attribute named `fromisoformat` or `strptime`, which datetime's classes and `time` have, called or
handed on, and a name the module's imports resolve to `time.strptime`. A module states why a scope reads one itself in a
module-level TIME_READ_ALLOWED = {scope: reason}, as a class's own method of either name must; an entry that sanctions
nothing, or one with no reason, fails. Its stated limits, each one a fixture in tests/validation/test_one_helper.py
shows:
- A parser reached by its name as a string, as `getattr(date, "fromisoformat")`, is not read, and neither is one
  imported under a name the module binds more than once.
- A date or a time read by hand, from a match's groups or a slice of the text, is not read.
- A Bash or PowerShell script, a workflow, and a Markdown fence are not read.

Checkout listings. ejryan89-skill-core's file_presence.py is the one lister of a folder that holds what macOS writes:
its matching and listed leave out the AppleDouble `._<name>` sidecar beside a file on a FAT, exFAT, or SMB volume and
Finder's `.DS_Store`, which a suite that lists the checkout itself reads as one of its files. In the root conftest.py,
every module under tests/ outside tests/fixtures/, and each suite of a skill's scripts, it fails a glob, rglob, iterdir,
or walk of a path, and an os.walk, os.scandir, or os.listdir, over a folder of the checkout: a path built from the
module's own `__file__` or from a name CHECKOUT_FOLDERS holds, imported or read from its module, through each name bound
to one, a parameter's default and a loop over a literal included. A glob or an rglob passes when its pattern is a string
literal whose last name opens with text no file macOS writes opens with, as `test_*.py` and `*/SKILL.md` do, so a
listing that passes needs no reason and the rule has no allowance. Its stated limits, each one a fixture in
tests/validation/test_one_helper.py shows:
- A root through a parameter with no default, held in an attribute, or given by a call is not followed, and neither is
  a folder a loop takes from a listing, or one imported under a name CHECKOUT_FOLDERS does not hold.
- The glob module, and a path's method called unbound, as `Path.glob(ROOT, "*")`, are not read.
- A Bash or PowerShell script is not read.

Listing order. ejryan89-skill-core's path_keys.py holds the one key a listing is sorted by, path_order, and
file_presence's matching and listed give their paths in it. `Path` objects compare as their platform does, on Windows
without regard to case, so paths sorted without a key print, write, and report in another order there. In every non-test
module ruff formats, it fails a call of `sorted` with no key, or a key of None, over the paths of a listing called
there: file_presence's matching or listed, or a glob, rglob, iterdir, or listing method; in a call of list, tuple, set,
or frozenset, unpacked in a literal, on either side of `+` or `|`, or in a conditional expression; and through a
comprehension whose element is the listing's path or a parent of it. A listing that needs no other order needs no sort,
and any key passes, so the rule has no allowance. Its stated limits, each one a fixture in
tests/validation/test_one_helper.py shows:
- A listing bound to a name first, or given by a function of the repository's own, is not followed.
- A list's own sort method, and min and max, are not read.
- An element that only holds the path, as a tuple of it and a number, is not read.
- os.walk, os.scandir, and os.listdir, and the glob module, whose results are no Path, are not read.

Index files. bounded_process's run_bounded takes the one keyword that sets a repository-selecting variable, index_file,
and the scopes that pass it on or choose an index are the ones INDEX_FILE_CALLERS names, each a decision the row on the
keyword in docs/design.md records. In every non-test module ruff formats, it fails a call given a keyword `index_file`
and a dictionary's key or a subscript that spells it, as a dictionary of keywords does, in a scope the table does not
name, so a caller cannot sanction itself, and an entry of the table that holds neither. Its stated limits, each one a
fixture in tests/validation/test_one_helper.py shows:
- A caller of a function that takes the index under another name, as deployer/source_ref.py's `_client(index)`, is not
  read; the scope that hands it on as `index_file` is.
- A keyword whose name is bound to a name first is not read.
- A Bash or PowerShell script is not read.
"""

from __future__ import annotations

import ast
import inspect
import re
import unittest
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import closing_references
import diff_paths
import file_presence
import git_client
import git_worktrees
import github_remote
import working_tree_changes
from duplication import COLLECTION_CALLS
from fsops_platform import PATH_KEEPING_CALLS
from kinds_table import LOOKUP_METHODS
from python_checks import GLOB_METHODS, formatted_modules, sanctioned_problems
from python_names import parent_nodes, string_literal
from suite_discovery import suite_python_modules
from validation_support import (
    REPOSITORY_ROOT,
    CallableResolver,
    bound_values,
    call_argument,
    is_test_script,
    nothing_read,
    parse_python,
    python_trees,
    repository_files,
    scope_problems,
    scoped_nodes,
    under,
)

POLICY = "tests/validation/one_helper.py"

# ---------------------------------------------------------------------------------------------------------------
# Place lookups

# The place lookups, by their module's path from the repository root.
PLACE_LOOKUPS: dict[str, frozenset[str]] = {
    "tools/worktrees.py": frozenset({"checkout_of"}),
}
# Each scope held to neither rule, by its module's path and its scope, with the reason.
PLACE_LOOKUP_SANCTIONS: dict[str, dict[str, str]] = {}
# The class whose every kind is an unknown place, and the names a handler catches it by: the class and each one it
# derives from, a builtin by its bare name.
GIT_ERROR = git_client.GitError
CATCHING = frozenset(
    cls.__qualname__ if cls.__module__ == "builtins" else f"{cls.__module__}.{cls.__qualname__}"
    for cls in GIT_ERROR.__mro__
)
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _class_definition(source: Path, name: str) -> ast.ClassDef:
    tree = parse_python(source)
    return next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == name)


def public_members(source: Path, name: str) -> frozenset[str]:
    """Each public method or property a class defines, read from its own definition."""
    defined = _class_definition(source, name)
    return frozenset(
        node.name for node in defined.body if isinstance(node, FUNCTIONS) and not node.name.startswith("_")
    )


def error_attributes(source: Path, name: str) -> frozenset[str]:
    """The attributes that tell one error of a class from another, read from the class's own definition: each one its
    methods assign on self, and each public method or property it defines, none of which RuntimeError holds."""
    defined = _class_definition(source, name)
    public = public_members(source, name)
    assigned = {
        node.attr
        for node in ast.walk(defined)
        if isinstance(node, ast.Attribute)
        and isinstance(node.ctx, ast.Store)
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
    }
    return frozenset(public | assigned)


# The attributes that tell one GitError from another, read from git_client's own definition of the class.
KIND_ATTRIBUTES = error_attributes(Path(git_client.__file__), GIT_ERROR.__name__)
SELF_RECEIVERS = frozenset({"self", "cls"})
LOCAL = "<local>."


@dataclass(frozen=True)
class Call:
    """A call in one of the modules that reaches a function of theirs: where it stands, and what it calls."""

    node: ast.Call
    caller: tuple[str, str]
    callee: tuple[str, str]


@dataclass
class Module:
    path: str
    tree: ast.Module
    resolver: CallableResolver
    functions: set[str]
    classes: set[str]
    enclosing: dict[int, ast.AST]


def _module(path: str, tree: ast.Module) -> Module:
    functions: set[str] = set()
    classes: set[str] = set()
    for node, scope in scoped_nodes(tree.body):
        if isinstance(node, FUNCTIONS):
            functions.add(scope)
        elif isinstance(node, ast.ClassDef):
            classes.add(scope)
    return Module(path, tree, CallableResolver(tree), functions, classes, parent_nodes(tree))


def _enclosing(scope: str, name: str, defined: set[str]) -> str | None:
    """The function `name` names from `scope`: one nested in it or a scope above it, or one at the top."""
    parts = scope.split(".")
    for depth in range(len(parts), 0, -1):
        candidate = ".".join([*parts[:depth], name])
        if candidate in defined:
            return candidate
    return name if name in defined else None


def _method(module: Module, scope: str, receiver: ast.expr, name: str) -> str | None:
    """The method a call of `receiver.name` from `scope` reaches: through self or cls, the one its class defines;
    through any other receiver, the one class of the module that alone defines a method by that name."""
    if isinstance(receiver, ast.Name) and receiver.id in SELF_RECEIVERS:
        parts = scope.split(".")
        for depth in range(len(parts) - 1, 0, -1):
            owner = ".".join(parts[:depth])
            if owner in module.classes and f"{owner}.{name}" in module.functions:
                return f"{owner}.{name}"
        return None
    owners = [owner for owner in module.classes if f"{owner}.{name}" in module.functions]
    return f"{owners[0]}.{name}" if len(owners) == 1 else None


def _callee(module: Module, modules: Mapping[str, Module], scope: str, call: ast.Call) -> tuple[str, str] | None:
    """The function of the modules a call reaches, by its module's path and its scope, or None."""
    name = module.resolver.name(call.func)
    stems = {PurePosixPath(path).stem: path for path in modules}
    head, _, rest = name.partition(".")
    if head in stems and rest and "." not in rest and stems[head] != module.path:
        other = modules[stems[head]]
        return (other.path, rest) if rest in other.functions else None
    if isinstance(call.func, ast.Name) and name.startswith(LOCAL):
        found = _enclosing(scope, name[len(LOCAL) :], module.functions)
        return None if found is None else (module.path, found)
    if isinstance(call.func, ast.Attribute):
        found = _method(module, scope, call.func.value, call.func.attr)
        return None if found is None else (module.path, found)
    return None


def _calls(modules: Mapping[str, Module]) -> list[Call]:
    found: list[Call] = []
    for module in modules.values():
        for node, scope in scoped_nodes(module.tree.body):
            if isinstance(node, ast.Call):
                callee = _callee(module, modules, scope, node)
                if callee is not None:
                    found.append(Call(node, (module.path, scope), callee))
    return found


def _catches(handler: ast.ExceptHandler, resolver: CallableResolver) -> bool:
    """Whether a handler catches a GitError: a bare except, or one naming GitError or a class it derives from."""
    if handler.type is None:
        return True
    types = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(resolver.name(each) in CATCHING for each in types)


def _handler_nodes(handler: ast.ExceptHandler) -> Iterator[ast.AST]:
    """The nodes of a handler's body, past any function or class it defines, whose body runs elsewhere."""
    pending: list[ast.AST] = list(handler.body)
    while pending:
        node = pending.pop()
        yield node
        pending += [child for child in ast.iter_child_nodes(node) if not isinstance(child, (*FUNCTIONS, ast.Lambda))]


def raises_again(handler: ast.ExceptHandler) -> bool:
    """Whether a handler raises the error it caught again, by a bare raise or by its name."""
    return any(
        isinstance(node, ast.Raise)
        and (node.exc is None or (isinstance(node.exc, ast.Name) and node.exc.id == handler.name))
        for node in _handler_nodes(handler)
    )


def kinds_apart(handler: ast.ExceptHandler, resolver: CallableResolver) -> list[str]:
    """How a handler that catches a GitError tells one kind from another: each attribute of KIND_ATTRIBUTES it reads of
    the error it caught, and each isinstance test of it against no class GitError derives from."""
    if handler.name is None:
        return []
    found: list[str] = []
    for node in _handler_nodes(handler):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == handler.name
            and node.attr in KIND_ATTRIBUTES
        ):
            found.append(f"reads {handler.name}.{node.attr}")
        elif (
            isinstance(node, ast.Call)
            and resolver.name(node.func) == "isinstance"
            and len(node.args) == 2
            and isinstance(node.args[0], ast.Name)
            and node.args[0].id == handler.name
        ):
            tested = node.args[1].elts if isinstance(node.args[1], ast.Tuple) else [node.args[1]]
            names = [resolver.name(each) for each in tested]
            if not CATCHING & set(names):
                found.append(f"tests {handler.name} with isinstance against {', '.join(names) or 'a computed class'}")
    return sorted(set(found))


def catching_handler(call: ast.Call, module: Module) -> ast.ExceptHandler | None:
    """The handler that catches a GitError the call raises within its own scope: the first that catches one of the
    innermost try whose body holds the call and that has one; None where none does."""
    node: ast.AST = call
    while id(node) in module.enclosing:
        holder = module.enclosing[id(node)]
        if isinstance(holder, (*FUNCTIONS, ast.Lambda, ast.ClassDef)):
            return None
        if isinstance(holder, (ast.Try, ast.TryStar)) and node in holder.body:
            handler = next((each for each in holder.handlers if _catches(each, module.resolver)), None)
            if handler is not None:
                return handler
        node = holder
    return None


def place_lookup_problems(
    root: Path,
    lookups: Mapping[str, frozenset[str]] = PLACE_LOOKUPS,
    allowed: Mapping[str, Mapping[str, str]] = PLACE_LOOKUP_SANCTIONS,
) -> list[str]:
    """Report each handler on a path to a place lookup that treats a GitError's kinds apart, each scope nothing calls
    that lets a place lookup's GitError escape, each lookup module that is not there or does not parse, each lookup its
    module does not define or no call in the modules reaches, and each entry of `allowed` that sanctions nothing or
    gives no reason. A module the policy cannot read is named, never measured as one whose paths pass."""
    problems: list[str] = []
    readable: list[Path] = []
    for path in sorted(lookups):
        reason = file_presence.refusal_reason(root / path)
        if reason is None:
            readable.append(root / path)
        else:
            problems.append(
                f"{POLICY}: PLACE_LOOKUPS names {path}, which {reason}, so no path to its lookups can be measured"
            )
    modules = {name: _module(name, tree) for _, name, tree in python_trees(readable, root, problems)}
    problems += [
        f"{POLICY}: PLACE_LOOKUPS names {path} {name}, which its module does not define; remove it or name the lookup "
        "by its scope"
        for path, names in sorted(lookups.items())
        for name in sorted(names)
        if path in modules and name not in modules[path].functions
    ]
    calls = _calls(modules)
    reaching = {(path, name) for path, names in lookups.items() for name in names}
    caught = {id(call.node): catching_handler(call.node, modules[call.caller[0]]) for call in calls}
    changed = True
    while changed:
        changed = False
        for call in calls:
            handler = caught[id(call.node)]
            if call.callee in reaching and call.caller not in reaching and (handler is None or raises_again(handler)):
                reaching.add(call.caller)
                changed = True
    found: dict[tuple[str, str], str] = {}
    for call in calls:
        handler = caught[id(call.node)]
        if call.callee not in reaching or handler is None or call.caller in found:
            continue
        apart = kinds_apart(handler, modules[call.caller[0]].resolver)
        if apart:
            found[call.caller] = (
                f"{call.caller[0]}:{handler.lineno} {call.caller[1]} catches the GitError of a place lookup that "
                f"{call.callee[1]} raises and treats its kinds apart ({'; '.join(apart)}); treat every GitError as an "
                f"unknown place, or name the scope with its reason in {POLICY}'s PLACE_LOOKUP_SANCTIONS"
            )
    called = {call.callee for call in calls}
    problems += [
        f"{POLICY}: PLACE_LOOKUPS names {path} {name}, which no call in {' or '.join(sorted(modules))} reaches, so no "
        "path to it is measured; remove it, or name the lookup its callers call"
        for path, names in sorted(lookups.items())
        for name in sorted(names)
        if path in modules and name in modules[path].functions and (path, name) not in called
    ]
    for call in sorted(calls, key=lambda each: (each.caller, each.node.lineno)):
        caller = call.caller
        handler = caught[id(call.node)]
        entry = caller[1] not in modules[caller[0]].functions or caller not in called
        escapes = call.callee in reaching and (handler is None or raises_again(handler))
        if entry and escapes and caller not in found:
            found[caller] = (
                f"{caller[0]}:{call.node.lineno} {caller[1]}, which nothing in {' or '.join(sorted(modules))} calls, "
                f"lets the GitError of a place lookup that {call.callee[1]} raises escape; catch it there and treat "
                "every kind as an unknown place, or name the scope with its reason in "
                f"{POLICY}'s PLACE_LOOKUP_SANCTIONS"
            )
    problems += [problem for key, problem in sorted(found.items()) if key[1] not in allowed.get(key[0], {})]
    problems += [
        f"{POLICY}: PLACE_LOOKUP_SANCTIONS names {path} {scope}, which neither treats a place lookup's GitError kinds "
        "apart nor lets one escape; remove the entry"
        if (path, scope) not in found
        else f"{POLICY}: PLACE_LOOKUP_SANCTIONS gives {path} {scope} no reason; state why it is held to neither rule"
        for path, scopes in sorted(allowed.items())
        for scope, reason in sorted(scopes.items())
        if (path, scope) not in found or not reason.strip()
    ]
    return problems


# ---------------------------------------------------------------------------------------------------------------
# Closing references

HELPER = "skills/ejryan89-skill-core/scripts/closing_references.py"
HELPER_MODULE = closing_references.__name__
# A closing keyword standing as a word, read with the helper's own table: after no letter or digit, or after a pattern's
# escape such as `\b`, and before none.
KEYWORD = re.compile(
    rf"(?:(?<!(?-i:[A-Za-z0-9]))|(?<=\\(?-i:[A-Za-z]))){closing_references.CLOSING_KEYWORDS}(?!(?-i:[A-Za-z0-9]))",
    re.IGNORECASE,
)
# A reference in each form the helper reads, an issue's or a pull request's, which a closing keyword before it closes.
SAMPLE_REFERENCES = ("#1", "o/r#1", "GH-1", "https://github.com/o/r/issues/1", "https://github.com/o/r/pull/1")


def pattern_functions(source: Path, exported: Iterable[str]) -> frozenset[str]:
    """The functions of a module, by name, that take a pattern first, read from its source: each one it exports whose
    first parameter is named pattern, and each exported name it binds at its top level to one, as re binds `match` to
    `prefixmatch` where it renamed it."""
    body = parse_python(source).body
    names = set(exported)
    defined = {
        node.name
        for node in body
        if isinstance(node, ast.FunctionDef) and [argument.arg for argument in node.args.args[:1]] == ["pattern"]
    }
    bound = {
        target.id
        for node in body
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Name) and node.value.id in defined
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    return frozenset(name for name in defined | bound if name in names)


# The functions of re that take a pattern first, read from re's own source.
PATTERN_FUNCTIONS = frozenset(f"{re.__name__}.{name}" for name in pattern_functions(Path(re.__file__), re.__all__))
COMPARISONS = (ast.Eq, ast.NotEq, ast.In, ast.NotIn)
STR_METHODS = frozenset(name for name in dir(str) if not name.startswith("_"))
# The helper's readers of a text's closing references, which a caller reads only over a title and a body together.
ONE_TEXT_READER = f"{HELPER_MODULE}.{closing_references.closing_references.__name__}"
# The helper's compiled reader of a closing reference, by the name it binds; the fixture suite holds that it binds one.
REFERENCE_PATTERN = f"{HELPER_MODULE}.CLOSING_REFERENCE"
JOINED_TEXT = f"{HELPER_MODULE}.{closing_references.pull_request_text.__name__}"
BOTH_READERS = frozenset({f"{HELPER_MODULE}.{closing_references.pull_request_references.__name__}", JOINED_TEXT})
BOTH_PARTS = tuple(inspect.signature(closing_references.pull_request_text).parameters)
READ_ONE_TEXT = (
    "read the issues a pull request closes from its title and its body together, through pull_request_references, "
    f"as the squash commit carries both; see {POLICY}"
)


def finds_closing_reference(pattern: str) -> bool:
    """Whether a pattern finds a closing keyword it spells before an issue reference: a match that runs from the
    keyword into the reference, in the keyword followed by a sample reference, and none in the same text with the
    keyword's letters replaced. A pattern that does not compile finds none."""
    try:
        compiled = re.compile(pattern)
    except (re.error, OverflowError, RecursionError):
        return False

    def spans_reference(text: str, length: int) -> bool:
        return any(match.start() < length and match.end() > length + 1 for match in compiled.finditer(text))

    for keyword in {match.group() for match in KEYWORD.finditer(pattern)}:
        for reference in SAMPLE_REFERENCES:
            if spans_reference(f"{keyword} {reference}", len(keyword)) and not spans_reference(
                f"{'x' * len(keyword)} {reference}", len(keyword)
            ):
                return True
    return False


def _module_strings(tree: ast.Module) -> dict[str, ast.Constant]:
    """Each name a module binds once at its top level to a string literal, with the literal."""
    bound: dict[str, list[ast.expr]] = {}
    for statement in tree.body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name):
                    bound.setdefault(target.id, []).append(statement.value)
        elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name) and statement.value:
            bound.setdefault(statement.target.id, []).append(statement.value)
    return {
        name: values[0]
        for name, values in bound.items()
        if len(values) == 1 and isinstance(values[0], ast.Constant) and isinstance(values[0].value, str)
    }


def _compared(node: ast.AST) -> list[ast.expr]:
    """The literals a comparison or a call of a str method reads text against."""
    if isinstance(node, ast.Compare) and any(isinstance(op, COMPARISONS) for op in node.ops):
        operands = [node.left, *node.comparators]
        return [
            item
            for operand in operands
            for item in (operand.elts if isinstance(operand, ast.Tuple | ast.List | ast.Set) else [operand])
        ]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in STR_METHODS:
        return list(node.args)
    return []


def _given_both(call: ast.Call) -> bool:
    """Whether a call is given a title and a body, each once, by position or by name, neither a literal None."""
    if any(isinstance(argument, ast.Starred) for argument in call.args):
        return False
    named = [keyword.arg for keyword in call.keywords]
    filled = [*BOTH_PARTS[: len(call.args)], *named]
    given = [*call.args, *(keyword.value for keyword in call.keywords)]
    return sorted(filled, key=str) == sorted(BOTH_PARTS) and not any(
        isinstance(argument, ast.Constant) and argument.value is None for argument in given
    )


def module_closing_problems(name: str, tree: ast.Module) -> list[str]:
    """Each place a module reads a closing reference other than through the helper, as its line and its refusal."""
    resolver = CallableResolver(tree)
    strings = _module_strings(tree)
    found: list[tuple[int, str]] = []
    for node, scope in scoped_nodes(tree.body):
        if isinstance(node, ast.Call):
            called = resolver.name(node.func)
            if called in PATTERN_FUNCTIONS and node.args:
                argument = node.args[0]
                literal = strings.get(argument.id) if isinstance(argument, ast.Name) else argument
                text = None if literal is None else string_literal(literal)
                if text is not None and finds_closing_reference(text):
                    found.append(
                        (
                            node.lineno,
                            f"{scope} matches a closing keyword before an issue reference with its own "
                            f"pattern; read closing references through {HELPER}",
                        )
                    )
            elif called == ONE_TEXT_READER:
                found.append((node.lineno, f"{scope} reads one text's closing references; {READ_ONE_TEXT}"))
            elif called in BOTH_READERS and not _given_both(node):
                found.append((node.lineno, f"{scope} gives {called} no title or no body; {READ_ONE_TEXT}"))
            elif called.startswith(f"{REFERENCE_PATTERN}.") and not (
                node.args
                and isinstance(node.args[0], ast.Call)
                and resolver.name(node.args[0].func) == JOINED_TEXT
                and _given_both(node.args[0])
            ):
                found.append((node.lineno, f"{scope} matches CLOSING_REFERENCE over one text; {READ_ONE_TEXT}"))
        for compared in _compared(node):
            text = string_literal(compared)
            if text is not None and closing_references.CLOSING_START.search(text):
                found.append(
                    (
                        compared.lineno,
                        f"{scope} compares text with a closing keyword before an issue "
                        f"reference, {text!r}; read closing references through {HELPER}",
                    )
                )
    return [f"{name}:{line} {refusal}" for line, refusal in sorted(set(found))]


def closing_modules(root: Path, files: Iterable[Path]) -> list[Path]:
    """The modules the closing-reference rule reads: every non-test module ruff formats but the helper."""
    return [root / name for name in formatted_modules(root, list(files)) if name != HELPER]


def closing_reference_problems(root: Path, files: Iterable[Path] | None = None) -> list[str]:
    """Report each place a module other than the helper reads a closing reference itself, or reads one text alone."""
    modules = closing_modules(root, repository_files(root) if files is None else list(files))
    if not modules:
        return [nothing_read("module this policy reads", "closing-reference")]
    problems: list[str] = []
    for _, name, tree in python_trees(modules, root, problems):
        problems += module_closing_problems(name, tree)
    return problems


# ---------------------------------------------------------------------------------------------------------------
# Status reads

STATUS_HELPER = "skills/ejryan89-skill-core/scripts/git_worktrees.py"
# The subcommand only the helper runs, read from the helper's own arguments.
STATUS = git_client.subcommand(git_worktrees.STATUS_ARGUMENTS)
# An element of an argument list that is not a string the module spells: a value, never an option or a subcommand
# git would read as `status`.
VALUE = "<value>"
# The module-level allowance by which a module states why a scope runs git status itself.
STATUS_ALLOWANCE = "STATUS_READ_ALLOWED"
READ_STATUS = (
    f"read a checkout's status through {STATUS_HELPER}'s changes, which passes --no-optional-locks so the read never "
    f"takes the checkout's index lock, or state why in {STATUS_ALLOWANCE}; see {POLICY}"
)


def _spelled(element: ast.expr, strings: Mapping[str, ast.Constant]) -> str | None:
    """The string an element spells, a literal or a name the module binds once to one, or None."""
    literal = strings.get(element.id) if isinstance(element, ast.Name) else element
    return None if literal is None else string_literal(literal)


def git_arguments(node: ast.expr, strings: Mapping[str, ast.Constant]) -> list[str] | None:
    """The arguments a list or a tuple display spells, up to its first starred element, each element that spells no
    string read as VALUE; None for anything else."""
    if not isinstance(node, ast.List | ast.Tuple):
        return None
    spelled: list[str] = []
    for element in node.elts:
        if isinstance(element, ast.Starred):
            break
        text = _spelled(element, strings)
        spelled.append(VALUE if text is None else text)
    return spelled


def separate_arguments(call: ast.Call, strings: Mapping[str, ast.Constant]) -> list[str]:
    """The run of a call's positional arguments that spell strings, from the first that does to the first after it
    that does not: git's arguments given one at a time, as `git(services, root, "status", "--porcelain")` gives them."""
    spelled: list[str] = []
    for argument in call.args:
        text = None if isinstance(argument, ast.Starred) else _spelled(argument, strings)
        if text is None:
            if spelled:
                break
            continue
        spelled.append(text)
    return spelled


def runs_status(call: ast.Call, strings: Mapping[str, ast.Constant]) -> ast.expr | None:
    """The argument at which a call gives git arguments whose subcommand is `status`, or None: a list or a tuple
    given by position, or a run of strings given one at a time with an option after the subcommand, since a word given
    alone, as `entry.get("status")`, is spelled alike."""
    for argument in call.args:
        listed = git_arguments(argument, strings)
        if listed is not None and git_client.subcommand(listed) == STATUS:
            return argument
    separate = separate_arguments(call, strings)
    index = git_client.subcommand_index(separate)
    if index is not None and separate[index] == STATUS and any(word.startswith("-") for word in separate[index + 1 :]):
        return call
    return None


def module_status_problems(name: str, tree: ast.Module) -> list[str]:
    """Each call in a module given git arguments that run `status`, as its line and its refusal, that the module's
    STATUS_READ_ALLOWED does not sanction, and each entry of it that sanctions nothing."""
    strings = _module_strings(tree)
    found: list[tuple[int, str, str]] = []
    for node, scope in scoped_nodes(tree.body):
        if isinstance(node, ast.Call) and (at := runs_status(node, strings)) is not None:
            found.append((at.lineno, scope, f"{scope} runs git {STATUS} itself; {READ_STATUS}"))
    return sanctioned_problems(name, tree, STATUS_ALLOWANCE, found)


def status_modules(root: Path, files: Iterable[Path]) -> list[Path]:
    """The modules the status rule reads: every non-test module ruff formats but the helper."""
    return [root / name for name in formatted_modules(root, list(files)) if name != STATUS_HELPER]


def status_problems(root: Path, files: Iterable[Path] | None = None) -> list[str]:
    """Report each place a module other than the helper runs git status itself that it does not sanction, and each
    sanction that holds nothing."""
    modules = status_modules(root, repository_files(root) if files is None else list(files))
    if not modules:
        return [nothing_read("module this policy reads", "git status")]
    problems: list[str] = []
    for _, name, tree in python_trees(modules, root, problems):
        problems += module_status_problems(name, tree)
    return problems


# ---------------------------------------------------------------------------------------------------------------
# Working-tree diff reads

DIFF_HELPER = "skills/ejryan89-skill-core/scripts/working_tree_changes.py"
DIFF = "diff"
# git's own options that turn off the index refresh, read from the helper's own constant, and the name it is bound to.
NO_REFRESH = list(working_tree_changes.NO_REFRESH)
NO_REFRESH_NAME = "NO_REFRESH"
# Options after which a diff compares no working tree.
NOT_WORKING_TREE = frozenset({"--cached", "--staged", "--no-index"})
# A formatted string whose literal text names a range: two revisions.
RANGE = "<range>"
# The module-level allowance by which a module states why a scope runs a working-tree diff itself.
DIFF_ALLOWANCE = "WORKING_TREE_DIFF_ALLOWED"
READ_CHANGES = (
    f"list a checkout's changes through {DIFF_HELPER}'s changed_since, or put its NO_REFRESH before a diff whose "
    f"patch compares content, so the read never writes the checkout's index, or state why in {DIFF_ALLOWANCE}; "
    f"see {POLICY}"
)


def _diff_word(element: ast.expr, strings: Mapping[str, ast.Constant]) -> str:
    """What an element of a diff's arguments reads as: the string it spells, RANGE for a formatted string whose
    literal text holds `..`, or VALUE."""
    if isinstance(element, ast.JoinedStr):
        literal = "".join(
            part.value for part in element.values if isinstance(part, ast.Constant) and isinstance(part.value, str)
        )
        return RANGE if ".." in literal else VALUE
    text = _spelled(element, strings)
    return VALUE if text is None else text


def _leads_with_no_refresh(element: ast.expr, first: bool) -> bool:
    """Whether a starred element is the `*NO_REFRESH` that opens an argument list or a run."""
    return (
        first
        and isinstance(element, ast.Starred)
        and isinstance(element.value, ast.Name)
        and element.value.id == NO_REFRESH_NAME
    )


def diff_list(node: ast.expr, strings: Mapping[str, ast.Constant]) -> list[str] | None:
    """The words a list or a tuple display gives git, a leading `*NO_REFRESH` read as its pair; None for anything
    else, and for one that holds any other starred element."""
    if not isinstance(node, ast.List | ast.Tuple):
        return None
    words: list[str] = []
    for index, element in enumerate(node.elts):
        if _leads_with_no_refresh(element, index == 0):
            words += NO_REFRESH
        elif isinstance(element, ast.Starred):
            return None
        else:
            words.append(_diff_word(element, strings))
    return words


def diff_run(call: ast.Call, strings: Mapping[str, ast.Constant]) -> list[str] | None:
    """The words a call gives git one at a time: its positional arguments from the first that spells a string, or a
    leading `*NO_REFRESH`, to its last; None when a starred element other than that one follows."""
    words: list[str] = []
    for argument in call.args:
        if _leads_with_no_refresh(argument, not words):
            words += NO_REFRESH
        elif isinstance(argument, ast.Starred):
            if words:
                return None
        elif words or _spelled(argument, strings) is not None:
            words.append(_diff_word(argument, strings))
    return words


def compares_working_tree(words: list[str], *, alone_is_a_field: bool, needs_revision: bool = False) -> bool:
    """Whether git arguments run a `diff` against the working tree that does not turn the index refresh off. With
    `alone_is_a_field`, a `diff` with no option after it is not read; with `needs_revision`, neither is one that names
    no revision, an options-only prefix a later call completes."""
    index = git_client.subcommand_index(words)
    if index is None or words[index] != DIFF:
        return False
    if any(words[at : at + 2] == NO_REFRESH for at in range(index)):
        return False
    after = words[index + 1 :]
    if alone_is_a_field and not any(word.startswith("-") for word in after):
        return False
    before_paths = after[: after.index("--")] if "--" in after else after
    if any(word in NOT_WORKING_TREE for word in before_paths):
        return False
    revisions = sum(2 if word == RANGE else 1 for word in before_paths if not word.startswith("-"))
    return (1 if needs_revision else 0) <= revisions <= 1


def runs_working_tree_diff(call: ast.Call, strings: Mapping[str, ast.Constant]) -> ast.expr | None:
    """The argument at which a call gives git a working-tree diff that may refresh the index, or None."""
    for argument in call.args:
        listed = diff_list(argument, strings)
        if listed is not None and compares_working_tree(listed, alone_is_a_field=False):
            return argument
    run = diff_run(call, strings)
    if run is not None and compares_working_tree(run, alone_is_a_field=True):
        return call
    return None


def module_diff_problems(name: str, tree: ast.Module) -> list[str]:
    """Each call in a module that runs a working-tree diff itself, as its line and its refusal, that the module's
    WORKING_TREE_DIFF_ALLOWED does not sanction, and each entry of it that sanctions nothing."""
    strings = _module_strings(tree)
    given = {id(argument) for node in ast.walk(tree) if isinstance(node, ast.Call) for argument in node.args}
    found: list[tuple[int, str, str]] = []
    for node, scope in scoped_nodes(tree.body):
        at = runs_working_tree_diff(node, strings) if isinstance(node, ast.Call) else None
        if (
            at is None
            and isinstance(node, ast.expr)
            and id(node) not in given
            and _built_working_tree_diff(node, strings)
        ):
            at = node
        if at is not None:
            found.append((at.lineno, scope, f"{scope} runs a working-tree git {DIFF} itself; {READ_CHANGES}"))
    return sanctioned_problems(name, tree, DIFF_ALLOWANCE, found)


def _built_working_tree_diff(node: ast.expr, strings: Mapping[str, ast.Constant]) -> bool:
    """Whether a list or a tuple display given to no call, as one bound to a name or looped over before a call takes
    it, spells a working-tree diff with an option after `diff` and a revision, as an argument list does."""
    words = diff_list(node, strings)
    return words is not None and compares_working_tree(words, alone_is_a_field=True, needs_revision=True)


def diff_modules(root: Path, files: Iterable[Path]) -> list[Path]:
    """The modules the working-tree diff rule reads: every non-test module ruff formats but the helper."""
    return [root / name for name in formatted_modules(root, list(files)) if name != DIFF_HELPER]


def diff_problems(root: Path, files: Iterable[Path] | None = None) -> list[str]:
    """Report each place a module other than the helper runs a working-tree diff that may write the index, which it
    does not sanction, and each sanction that holds nothing."""
    listed = repository_files(root) if files is None else list(files)
    modules = diff_modules(root, listed)
    if not modules:
        return [nothing_read("module this policy reads", "working-tree diff")]
    problems: list[str] = []
    for _, name, tree in python_trees(modules, root, problems):
        problems += module_diff_problems(name, tree)
    return problems


# ---------------------------------------------------------------------------------------------------------------
# Pull request file listings

PULL_FILES_HELPER = "skills/ejryan89-code-review-core/scripts/review_github.py"
# The helper's reader of the listing, the class it answers with, and the checks a caller makes of that answer: each
# public method or property the class defines over its fields, read from the class's own definition.
PULL_FILES_READER = "list_pull_files"
PULL_FILES_CLASS = "PullFiles"
LISTING_CHECKS = public_members(REPOSITORY_ROOT / PULL_FILES_HELPER, PULL_FILES_CLASS)
# What a formatted value of an f-string reads as where the rule reads the text it spells.
FORMATTED = "\0"
# GitHub's files endpoint of a pull request, its number a literal or a formatted value, ending at a word end.
FILES_ENDPOINT = re.compile(rf"pulls/(?:{FORMATTED}|[0-9]+)/files(?![A-Za-z0-9_-])")
# The shepherd suite's test that holds its own reader of the endpoint to a whole listing at an unmoved head, which
# the fixture suite holds is there.
SHEPHERD_FILES_TEST = (
    ".claude/skills/shepherd-pull-requests/scripts/test_shepherd_pull_requests.py::ReaderTest::"
    "test_files_that_cannot_be_read_whole_are_an_incomplete_answer"
)
# Each scope that reads a pull request's files itself, by its module's path and its scope, with the reason.
PULL_FILES_SANCTIONS: dict[str, dict[str, str]] = {
    ".claude/skills/shepherd-pull-requests/scripts/shepherd_pull_requests.py": {
        "every_file": "the shepherd reads pull requests through ejryan89-skill-core's gh client, not the review "
        "core's, and pages the endpoint only for a pull request gh's listing holds fewer files of than it changes; "
        "this policy holds only that the scope still reads the endpoint, and the shepherd's own suite, in "
        f"{SHEPHERD_FILES_TEST}, holds that it refuses a listing short of the count of changed files and one read "
        "while the head moved, as list_pull_files' callers do",
    },
}
READ_PULL_FILES = (
    f"read a pull request's files through {PULL_FILES_HELPER}'s {PULL_FILES_READER}, or name the scope with its "
    f"reason in {POLICY}'s PULL_FILES_SANCTIONS"
)


def spelled_text(node: ast.AST) -> str | None:
    """The text a string literal or an f-string spells, each formatted value read as FORMATTED; None for anything
    else."""
    if isinstance(node, ast.JoinedStr):
        return "".join(string_literal(part) or FORMATTED for part in node.values)
    return string_literal(node)


def _bound_name(call: ast.Call, parents: Mapping[int, ast.AST]) -> str | None:
    """The one name a call's result is bound to, as `listing = github.list_pull_files(...)` binds it, or None."""
    parent = parents.get(id(call))
    targets = (
        parent.targets
        if isinstance(parent, ast.Assign)
        else [parent.target]
        if isinstance(parent, ast.AnnAssign | ast.NamedExpr)
        else []
    )
    return targets[0].id if len(targets) == 1 and isinstance(targets[0], ast.Name) else None


def _named(node: ast.expr) -> str | None:
    """The name a check is read of: a name, or the one name an assignment expression binds, as
    `(listing := github.list_pull_files(...)).cut` binds it."""
    if isinstance(node, ast.NamedExpr):
        node = node.target
    return node.id if isinstance(node, ast.Name) else None


def _reads_listing(call: ast.Call) -> bool:
    function = call.func
    name = (
        function.attr if isinstance(function, ast.Attribute) else function.id if isinstance(function, ast.Name) else ""
    )
    return name == PULL_FILES_READER


def module_pull_files_problems(tree: ast.Module) -> list[tuple[int, str, str]]:
    """Each place a module spells GitHub's files endpoint of a pull request, and each call of the helper's reader whose
    listing its scope does not bind to a name and check with every one of LISTING_CHECKS, as its line, its scope, and
    its refusal."""
    parents = parent_nodes(tree)
    checked: dict[str, dict[str, set[str]]] = {}
    calls: list[tuple[ast.Call, str]] = []
    found: list[tuple[int, str, str]] = []
    for node, scope in scoped_nodes(tree.body):
        if isinstance(parents.get(id(node)), ast.JoinedStr):
            continue
        text = spelled_text(node)
        if text is not None and FILES_ENDPOINT.search(text):
            refusal = f"{scope} spells GitHub's files endpoint of a pull request; {READ_PULL_FILES}"
            found.append((getattr(node, "lineno", 0), scope, refusal))
        if isinstance(node, ast.Call) and _reads_listing(node):
            calls.append((node, scope))
        if isinstance(node, ast.Attribute) and node.attr in LISTING_CHECKS and (named := _named(node.value)):
            checked.setdefault(scope, {}).setdefault(named, set()).add(node.attr)
    for call, scope in calls:
        bound = _bound_name(call, parents)
        if bound is None:
            refusal = f"{scope} reads {PULL_FILES_READER}'s listing without binding it to a name its checks read"
        else:
            missing = sorted(LISTING_CHECKS - checked.get(scope, {}).get(bound, set()))
            if not missing:
                continue
            refusal = (
                f"{scope} reads {PULL_FILES_READER}'s listing without checking {', '.join(missing)}, so a listing "
                f"cut short of the files GitHub counts, or one read at another head, is taken as the whole change"
            )
        found.append((call.lineno, scope, f"{refusal}; {READ_PULL_FILES}"))
    return sorted(set(found))


def pull_files_modules(root: Path, files: Iterable[Path]) -> list[Path]:
    """The modules the pull-files rule reads: every non-test module ruff formats but the helper."""
    return [root / name for name in formatted_modules(root, list(files)) if name != PULL_FILES_HELPER]


def pull_files_problems(
    root: Path, files: Iterable[Path] | None = None, sanctions: Mapping[str, Mapping[str, str]] = PULL_FILES_SANCTIONS
) -> list[str]:
    """Report each place a module other than the helper reads a pull request's files itself, or reads the helper's
    listing without checking it, that `sanctions` does not name, and each entry of it that sanctions nothing, in a
    module the policy can read, or gives no reason."""
    listed = repository_files(root) if files is None else list(files)
    problems: list[str] = []
    held: set[tuple[str, str]] = set()
    paths = pull_files_modules(root, listed)
    unread = {path.relative_to(root).as_posix() for path in paths}
    for _, name, tree in python_trees(paths, root, problems):
        unread.remove(name)
        for line, scope, refusal in module_pull_files_problems(tree):
            if scope in sanctions.get(name, {}):
                held.add((name, scope))
            else:
                problems.append(f"{name}:{line} {refusal}")
    for name, scopes in sanctions.items():
        for scope, reason in scopes.items():
            if not reason.strip():
                problems.append(
                    f"{POLICY}: PULL_FILES_SANCTIONS gives {name} {scope} no reason; state why it reads "
                    "a pull request's files itself"
                )
            elif name not in unread and (name, scope) not in held:
                problems.append(
                    f"{POLICY}: PULL_FILES_SANCTIONS names {name} {scope}, which reads no pull request's "
                    "files itself; remove the entry"
                )
    return problems


# ---------------------------------------------------------------------------------------------------------------
# Snapshot paths

SNAPSHOT_HELPER = "skills/ejryan89-skill-core/scripts/diff_paths.py"
# The helper's judge of a name, which only its snapshot_path joins onto a snapshot's root.
SNAPSHOT_JUDGE = f"{diff_paths.__name__}.{diff_paths.unsafe_snapshot_name.__name__}"
SNAPSHOT_READER = f"{diff_paths.__name__}.{diff_paths.snapshot_path.__name__}"
# The joins of a path the rule reads besides `/`: a method of a path, and the functions of os.path's modules.
JOIN_METHOD = "joinpath"
JOIN_FUNCTIONS = frozenset({"os.path.join", "posixpath.join", "ntpath.join"})
SNAPSHOT_PATH_ALLOWANCE = "SNAPSHOT_PATH_READ_ALLOWED"
READ_SNAPSHOT_PATH = (
    f"judge a repository path read from a snapshot through {SNAPSHOT_READER}, which also holds it inside the "
    f"resolved root, or state why in {SNAPSHOT_PATH_ALLOWANCE}; see {POLICY}"
)


def _joined_operands(node: ast.AST, resolver: CallableResolver) -> list[ast.AST]:
    """The operands a node joins into a path: the two sides of a `/`, or the arguments of a joinpath or an os.path join;
    none for anything else."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return [node.left, node.right]
    if isinstance(node, ast.Call):
        function = node.func
        if (isinstance(function, ast.Attribute) and function.attr == JOIN_METHOD) or resolver.name(
            function
        ) in JOIN_FUNCTIONS:
            return list(node.args)
    return []


def module_snapshot_path_problems(name: str, tree: ast.Module) -> list[str]:
    """Each place a scope joins a name it judged with the helper's unsafe_snapshot_name itself, as its line and its
    refusal, that the module's SNAPSHOT_PATH_READ_ALLOWED does not sanction, and each entry of it that sanctions
    nothing."""
    resolver = CallableResolver(tree)
    judged: dict[str, set[str]] = {}
    joins: list[tuple[ast.AST, str, list[ast.AST]]] = []
    for node, scope in scoped_nodes(tree.body):
        if (
            isinstance(node, ast.Call)
            and resolver.name(node.func) == SNAPSHOT_JUDGE
            and node.args
            and isinstance(node.args[0], ast.Name)
        ):
            judged.setdefault(scope, set()).add(node.args[0].id)
        if operands := _joined_operands(node, resolver):
            joins.append((node, scope, operands))
    found: list[tuple[int, str, str]] = []
    for node, scope, operands in joins:
        names = {inner.id for operand in operands for inner in ast.walk(operand) if isinstance(inner, ast.Name)}
        if joined := sorted(names & judged.get(scope, set())):
            refusal = f"{scope} joins {', '.join(joined)}, a name it judges itself, onto a path; {READ_SNAPSHOT_PATH}"
            found.append((getattr(node, "lineno", 0), scope, refusal))
    return sanctioned_problems(name, tree, SNAPSHOT_PATH_ALLOWANCE, found)


def snapshot_path_modules(root: Path, files: Iterable[Path]) -> list[Path]:
    """The modules the snapshot-path rule reads: every non-test module ruff formats but the helper."""
    return [root / name for name in formatted_modules(root, list(files)) if name != SNAPSHOT_HELPER]


def snapshot_path_problems(root: Path, files: Iterable[Path] | None = None) -> list[str]:
    """Report each place a module other than the helper joins a snapshot path it judged itself that it does not
    sanction, and each sanction that holds nothing."""
    modules = snapshot_path_modules(root, repository_files(root) if files is None else list(files))
    if not modules:
        return [nothing_read("module this policy reads", "snapshot path")]
    problems: list[str] = []
    for _, name, tree in python_trees(modules, root, problems):
        problems += module_snapshot_path_problems(name, tree)
    return problems


# ---------------------------------------------------------------------------------------------------------------
# Repository names

REPOSITORY_HELPER = "skills/ejryan89-skill-core/scripts/github_remote.py"
# The helper's class of the characters an owner and a name hold, read from the helper.
REPOSITORY_CLASS = f"[{github_remote.REPOSITORY_CHARACTERS}]"
# The characters a class is measured over: every ASCII character, control characters among them, and a letter
# outside it, so `[\w.-]`, which also takes that letter, and a class that adds a tab or a space are other classes.
CLASS_SAMPLE = "".join(map(chr, range(0x80))) + "\u00e9"
# A character class as a pattern writes one, its body escapes included, and what may stand between an owner's class
# and a name's: a quantifier, lazy or not, then a `/`, escaped or not.
CHARACTER_CLASS = re.compile(r"\[(?:\\.|[^\]\\])+\]")
OWNER_NAME_JOIN = re.compile(
    # A quantifier, lazy or not, a group's close, a `/`, escaped or not, then a group's open: plain, non-capturing, or
    # named.
    r"(?:[+*?]|\{[0-9]*,?[0-9]*\})\??\)?\\?/(?:\((?:\?:|\?P<[A-Za-z_][A-Za-z0-9_]*>)?)?"
)
REPOSITORY_ALLOWANCE = "REPOSITORY_PATTERN_ALLOWED"
READ_REPOSITORY = (
    f"build an owner/name pattern on {REPOSITORY_HELPER}'s REPOSITORY_CHARACTERS or OWNER_AND_NAME, or state why in "
    f"{REPOSITORY_ALLOWANCE}; see {POLICY}"
)


# What a class body may hold that `re` warns a later Python will read as a nested set or a set operation: no class
# that holds one is measured, so the rule never compiles a pattern a warning filter would turn into an error.
SET_OPERATIONS = ("[", "--", "&&", "~~", "||")


def class_members(spelled: str) -> frozenset[str] | None:
    """The characters of CLASS_SAMPLE a character class takes, or None for a class `re` cannot compile or that holds
    one of SET_OPERATIONS in its body."""
    if any(operation in spelled[1:-1] for operation in SET_OPERATIONS):
        return None
    try:
        compiled = re.compile(spelled)
    except re.error:
        return None
    return frozenset(character for character in CLASS_SAMPLE if compiled.fullmatch(character))


REPOSITORY_MEMBERS = class_members(REPOSITORY_CLASS)


def spells_owner_and_name(text: str) -> bool:
    """Whether a pattern's text spells an owner and a name with the helper's class: a class taking exactly the
    characters it takes, a quantifier, a `/`, and the same class again."""
    classes = [(found.start(), found.end()) for found in CHARACTER_CLASS.finditer(text)]
    repository = [class_members(text[start:end]) == REPOSITORY_MEMBERS for start, end in classes]
    return any(
        repository[index]
        and repository[index + 1]
        and OWNER_NAME_JOIN.fullmatch(text, classes[index][1], classes[index + 1][0]) is not None
        for index in range(len(classes) - 1)
    )


def module_repository_problems(name: str, tree: ast.Module) -> list[str]:
    """Each string literal in a module that spells an owner and a name with the helper's class itself, as its line and
    its refusal, that the module's REPOSITORY_PATTERN_ALLOWED does not sanction, and each entry of it that sanctions
    nothing."""
    found = [
        (node.lineno, scope, f"{scope} spells an owner/name pattern with its own character class; {READ_REPOSITORY}")
        for node, scope in scoped_nodes(tree.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and spells_owner_and_name(node.value)
    ]
    return sanctioned_problems(name, tree, REPOSITORY_ALLOWANCE, found)


def repository_modules(root: Path, files: Iterable[Path]) -> list[Path]:
    """The modules the repository-name and remote-URL rules read: every non-test module ruff formats but the helper."""
    return [root / name for name in formatted_modules(root, list(files)) if name != REPOSITORY_HELPER]


def repository_problems(root: Path, files: Iterable[Path] | None = None) -> list[str]:
    """Report each owner/name pattern a module other than the helper spells with its own character class that it does
    not sanction, and each sanction that holds nothing."""
    modules = repository_modules(root, repository_files(root) if files is None else list(files))
    if not modules:
        return [nothing_read("module this policy reads", "repository name")]
    problems: list[str] = []
    for _, name, tree in python_trees(modules, root, problems):
        problems += module_repository_problems(name, tree)
    return problems


# ---------------------------------------------------------------------------------------------------------------
# Remote URLs

# A setting that holds a remote's URL.
REMOTE_URL_SETTING = re.compile(r"remote\..+\.url", re.IGNORECASE | re.DOTALL)
# The module-level allowance by which a module states why a scope reads a remote's URL itself.
REMOTE_URL_ALLOWANCE = "REMOTE_URL_READ_ALLOWED"
READ_REMOTE = (
    f"read the repository a remote names through {REPOSITORY_HELPER}'s remote_repository, which reads the URL git "
    f"fetches from first, or state why in {REMOTE_URL_ALLOWANCE}; see {POLICY}"
)


def _remote_word(element: ast.expr, strings: Mapping[str, ast.Constant]) -> str:
    """What an element of git's arguments reads as: the string it spells, a formatted string's text with VALUE for
    each value in it, or VALUE."""
    if isinstance(element, ast.JoinedStr):
        return "".join(
            part.value if isinstance(part, ast.Constant) and isinstance(part.value, str) else VALUE
            for part in element.values
        )
    text = _spelled(element, strings)
    return VALUE if text is None else text


def reads_remote_url(words: list[str]) -> bool:
    """Whether git arguments read a remote's URL, by `remote get-url` or by a `config` read of its setting."""
    index = git_client.subcommand_index(words)
    if index is None:
        return False
    after = words[index + 1 :]
    if words[index] == "remote":
        return next((word for word in after if not word.startswith("-")), None) == "get-url"
    if words[index] != "config":
        return False
    options, others = git_client.config_words(after)
    if not any(REMOTE_URL_SETTING.fullmatch(word) for word in others):
        return False
    return (
        others[0] in git_client.CONFIG_READ_ACTIONS
        or any(option in git_client.CONFIG_READ_OPTIONS for option in options)
        or (len(others) == 1 and not any(option.startswith("--unset") for option in options))
    )


def remote_words(node: ast.AST, strings: Mapping[str, ast.Constant]) -> list[str]:
    """The words a list or a tuple display holds, or a call's positional arguments from the first that spells a
    string, a starred element left out; none for anything else."""
    if isinstance(node, ast.List | ast.Tuple):
        return [_remote_word(element, strings) for element in node.elts if not isinstance(element, ast.Starred)]
    words: list[str] = []
    for argument in node.args if isinstance(node, ast.Call) else []:
        if not isinstance(argument, ast.Starred) and (words or _spelled(argument, strings) is not None):
            words.append(_remote_word(argument, strings))
    return words


def module_remote_url_problems(name: str, tree: ast.Module) -> list[str]:
    """Each place in a module that gives git arguments reading a remote's URL, as its line and its refusal, that the
    module's REMOTE_URL_READ_ALLOWED does not sanction, and each entry of it that sanctions nothing."""
    strings = _module_strings(tree)
    found = [
        (node.lineno, scope, f"{scope} reads a remote's URL itself; {READ_REMOTE}")
        for node, scope in scoped_nodes(tree.body)
        if isinstance(node, ast.List | ast.Tuple | ast.Call) and reads_remote_url(remote_words(node, strings))
    ]
    return sanctioned_problems(name, tree, REMOTE_URL_ALLOWANCE, found)


def remote_url_problems(root: Path, files: Iterable[Path] | None = None) -> list[str]:
    """Report each place a module other than the helper reads a remote's URL itself that it does not sanction, and
    each sanction that holds nothing."""
    modules = repository_modules(root, repository_files(root) if files is None else list(files))
    if not modules:
        return [nothing_read("module this policy reads", "remote URL")]
    problems: list[str] = []
    for _, name, tree in python_trees(modules, root, problems):
        problems += module_remote_url_problems(name, tree)
    return problems


# ---------------------------------------------------------------------------------------------------------------
# Review identity

REVIEW_IDENTITY_HELPER = "skills/ejryan89-code-review-core/scripts/review_records.py"
# The helper's reader of a review's identity, its head, base, and version, which a reader of review records keys by.
REVIEW_IDENTITY_READER = "review_records.review_identity"
# A record's head, as a reader spells it: the record's pull request, then its head commit.
RECORD_HEAD = ("pull_request", "head_sha")
GROUPBY = "itertools.groupby"
REVIEW_IDENTITY_ALLOWANCE = "REVIEW_IDENTITY_ALLOWED"
READ_REVIEW_IDENTITY = (
    f"key a review by {REVIEW_IDENTITY_READER}, its head, base, and version, so a later review of the same head is "
    f"another review, or state why in {REVIEW_IDENTITY_ALLOWANCE}; see {POLICY}"
)


def reads_record_head(node: ast.AST) -> bool:
    """Whether a node is a record's head as RECORD_HEAD spells it: `<expression>["pull_request"]["head_sha"]`."""
    if not isinstance(node, ast.Subscript) or string_literal(node.slice) != RECORD_HEAD[1]:
        return False
    return isinstance(node.value, ast.Subscript) and string_literal(node.value.slice) == RECORD_HEAD[0]


def _holds_head(node: ast.AST, heads: set[str]) -> bool:
    """Whether a key holds a record's head anywhere inside it, read there or through a name its scope bound to one."""
    return any(
        reads_record_head(inner) or (isinstance(inner, ast.Name) and inner.id in heads) for inner in ast.walk(node)
    )


def _keys(node: ast.AST, resolver: CallableResolver) -> list[ast.AST]:
    """The keys a node keys a dictionary or a set by, or groups by: a subscript's index, the first argument of a
    dictionary's setdefault, get, or pop, a dictionary display's or comprehension's keys, a set display's or
    comprehension's elements, the left side of a membership test, and the body of itertools.groupby's key, given by
    position or by keyword."""
    if isinstance(node, ast.Subscript) and not reads_record_head(node):
        return [node.slice]
    if isinstance(node, ast.Call):
        function = node.func
        if isinstance(function, ast.Attribute) and function.attr in LOOKUP_METHODS and node.args:
            return [node.args[0]]
        if resolver.name(function) == GROUPBY:
            given = [*node.args[1:2], *(keyword.value for keyword in node.keywords if keyword.arg == "key")]
            return [key.body if isinstance(key, ast.Lambda) else key for key in given]
    if isinstance(node, ast.Dict):
        return [key for key in node.keys if key is not None]
    if isinstance(node, ast.DictComp):
        return [node.key]
    if isinstance(node, ast.Set):
        return list(node.elts)
    if isinstance(node, ast.SetComp):
        return [node.elt]
    if isinstance(node, ast.Compare) and isinstance(node.ops[0], (ast.In, ast.NotIn)):
        return [node.left]
    return []


def module_review_identity_problems(name: str, tree: ast.Module) -> list[str]:
    """Each place a scope keys reviews by a record's head itself, as its line and its refusal, that the module's
    REVIEW_IDENTITY_ALLOWED does not sanction, and each entry of it that sanctions nothing."""
    resolver = CallableResolver(tree)
    nodes = list(scoped_nodes(tree.body))
    heads: dict[str, set[str]] = {}
    for node, scope in nodes:
        if isinstance(node, ast.Assign) and _holds_head(node.value, set()):
            heads.setdefault(scope, set()).update(target.id for target in node.targets if isinstance(target, ast.Name))
    found = [
        (getattr(key, "lineno", 0), scope, f"{scope} keys reviews by a record's head; {READ_REVIEW_IDENTITY}")
        for node, scope in nodes
        for key in _keys(node, resolver)
        if _holds_head(key, heads.get(scope, set()))
    ]
    return sanctioned_problems(name, tree, REVIEW_IDENTITY_ALLOWANCE, found)


def review_identity_modules(root: Path, files: Iterable[Path]) -> list[Path]:
    """The modules the review-identity rule reads: every non-test module ruff formats but the helper."""
    return [root / name for name in formatted_modules(root, list(files)) if name != REVIEW_IDENTITY_HELPER]


def review_identity_problems(root: Path, files: Iterable[Path] | None = None) -> list[str]:
    """Report each place a module other than the helper keys reviews by a record's head that it does not sanction,
    and each sanction that holds nothing."""
    modules = review_identity_modules(root, repository_files(root) if files is None else list(files))
    if not modules:
        return [nothing_read("module this policy reads", "review identity")]
    problems: list[str] = []
    for _, name, tree in python_trees(modules, root, problems):
        problems += module_review_identity_problems(name, tree)
    return problems


# ---------------------------------------------------------------------------------------------------------------
# Markdown escapes

MARKDOWN_ESCAPE_HELPER = "skills/ejryan89-skill-core/scripts/markdown_literal.py"
MARKDOWN_ESCAPE_ALLOWANCE = "MARKDOWN_ESCAPE_ALLOWED"
# What a hand-written Markdown escape writes: a pipe escaped by a backslash, or a numeric character reference, decimal
# or hexadecimal, as the helper writes each punctuation character.
MARKDOWN_ESCAPE = re.compile(r"\\\||&#(?:[0-9]+|[xX][0-9A-Fa-f]+);")
# re's substitutions, which take their replacement second or as `repl`.
RE_SUBSTITUTIONS = frozenset({"re.sub", "re.subn"})
# The methods that take a replacement: str.replace second, a compiled pattern's sub and subn first or as `repl`, and
# str.maketrans and str.translate as a mapping's values.
PATTERN_SUBSTITUTIONS = frozenset({"sub", "subn"})
TRANSLATIONS = frozenset({"maketrans", "translate"})
# The digit an f-string's filled-in value is read as, so `f"&#{ord(c)};"` reads as the entity it writes.
FILLED_IN = "0"
READ_MARKDOWN_ESCAPE = (
    f"write the text through {MARKDOWN_ESCAPE_HELPER}'s markdown_literal or markdown_line, which encodes every "
    f"punctuation character, or state why in {MARKDOWN_ESCAPE_ALLOWANCE}; see {POLICY}"
)


def _replacement_text(node: ast.AST, strings: Mapping[str, ast.Constant]) -> str | None:
    """The text a replacement writes: a string literal's, a module-level name's bound once to one, an f-string's with
    each filled-in value read as one digit, or a lambda's body's; None for any other."""
    if isinstance(node, ast.Lambda):
        return _replacement_text(node.body, strings)
    if isinstance(node, ast.Name) and node.id in strings:
        return string_literal(strings[node.id])
    if isinstance(node, ast.JoinedStr):
        return "".join(string_literal(part) or FILLED_IN for part in node.values)
    return string_literal(node)


def _mapped_values(argument: ast.expr) -> list[ast.expr]:
    """The values a dictionary display or comprehension maps its keys to; none for any other argument."""
    if isinstance(argument, ast.Dict):
        return list(argument.values)
    return [argument.value] if isinstance(argument, ast.DictComp) else []


def _replacements(call: ast.Call, resolver: CallableResolver) -> list[ast.expr]:
    """The replacements a call is given: re.sub's and re.subn's second argument or `repl`, a `replace` method's second
    argument, or its third when str.replace is called unbound with the text first, a compiled pattern's sub's or
    subn's first or `repl`, and the values of a mapping, a display or a comprehension, given to str.maketrans or
    str.translate."""
    function = call.func
    given = [keyword.value for keyword in call.keywords if keyword.arg == "repl"]
    if resolver.name(function) in RE_SUBSTITUTIONS:
        return [*call.args[1:2], *given]
    if not isinstance(function, ast.Attribute):
        return []
    if function.attr == "replace":
        unbound = isinstance(function.value, ast.Name) and function.value.id == "str"
        return call.args[2:3] if unbound else call.args[1:2]
    if function.attr in PATTERN_SUBSTITUTIONS:
        return [*call.args[:1], *given]
    if function.attr in TRANSLATIONS:
        return [value for argument in call.args for value in _mapped_values(argument)]
    return []


def module_markdown_escape_problems(name: str, tree: ast.Module) -> list[str]:
    """Each replacement in a module whose result holds a hand-written Markdown escape, as its line and its refusal,
    that the module's MARKDOWN_ESCAPE_ALLOWED does not sanction, and each entry of it that sanctions nothing."""
    resolver = CallableResolver(tree)
    strings = _module_strings(tree)
    found = [
        (call.lineno, scope, f"{scope} escapes Markdown by hand, writing {written[0]}; {READ_MARKDOWN_ESCAPE}")
        for call, scope in scoped_nodes(tree.body)
        if isinstance(call, ast.Call)
        for replacement in _replacements(call, resolver)
        if (written := MARKDOWN_ESCAPE.findall(_replacement_text(replacement, strings) or ""))
    ]
    return sanctioned_problems(name, tree, MARKDOWN_ESCAPE_ALLOWANCE, found)


def markdown_escape_modules(root: Path, files: Iterable[Path]) -> list[Path]:
    """The modules the Markdown escape rule reads: every non-test module ruff formats but the helper."""
    return [root / name for name in formatted_modules(root, list(files)) if name != MARKDOWN_ESCAPE_HELPER]


def markdown_escape_problems(root: Path, files: Iterable[Path] | None = None) -> list[str]:
    """Report each hand-written Markdown escape a module other than the helper writes that it does not sanction, and
    each sanction that holds nothing."""
    modules = markdown_escape_modules(root, repository_files(root) if files is None else list(files))
    if not modules:
        return [nothing_read("module this policy reads", "Markdown escape")]
    problems: list[str] = []
    for _, name, tree in python_trees(modules, root, problems):
        problems += module_markdown_escape_problems(name, tree)
    return problems


# ---------------------------------------------------------------------------------------------------------------
# Written dates and times

TIME_HELPER = "skills/ejryan89-skill-core/scripts/calendar_date.py"
TIME_ALLOWANCE = "TIME_READ_ALLOWED"
# The parsers of a written date or time: the methods of datetime's classes, and time's strptime, which a module may
# also import by its name.
TIME_PARSERS = frozenset({"fromisoformat", "strptime"})
TIME_FUNCTION = "time.strptime"
READ_TIME = f"read it through {TIME_HELPER}, or state why in {TIME_ALLOWANCE}; see {POLICY}"


def _time_parser(node: ast.AST, resolver: CallableResolver) -> str | None:
    """The parser of a written date or time a node names, or None."""
    if isinstance(node, ast.Attribute):
        return node.attr if node.attr in TIME_PARSERS else None
    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and resolver.name(node) == TIME_FUNCTION:
        return TIME_FUNCTION.rsplit(".", 1)[1]
    return None


def module_time_problems(name: str, tree: ast.Module) -> list[str]:
    """Each parser of a written date or time a module names, as its line and its refusal, that the module's
    TIME_READ_ALLOWED does not sanction, and each entry of it that sanctions nothing."""
    resolver = CallableResolver(tree)
    found = [
        (getattr(node, "lineno", 0), scope, f"{scope} reads a written date or time with {parser}; {READ_TIME}")
        for node, scope in scoped_nodes(tree.body)
        if (parser := _time_parser(node, resolver)) is not None
    ]
    return sanctioned_problems(name, tree, TIME_ALLOWANCE, found)


def time_modules(root: Path, files: Iterable[Path]) -> list[Path]:
    """The modules the time rule reads: every non-test module ruff formats but the helper."""
    return [root / name for name in formatted_modules(root, list(files)) if name != TIME_HELPER]


def time_problems(root: Path, files: Iterable[Path] | None = None) -> list[str]:
    """Report each parser of a written date or time a module other than the helper names that it does not sanction,
    and each sanction that holds nothing."""
    modules = time_modules(root, repository_files(root) if files is None else list(files))
    if not modules:
        return [nothing_read("module this policy reads", "written time")]
    problems: list[str] = []
    for _, name, tree in python_trees(modules, root, problems):
        problems += module_time_problems(name, tree)
    return problems


# ---------------------------------------------------------------------------------------------------------------
# Checkout listings

# The folders of the checkout a module names for others to import, each a path built from the module's own file.
CHECKOUT_FOLDERS = frozenset({"FIXTURE_SOURCE", "REPOSITORY", "REPOSITORY_ROOT", "SCENARIO_ROOT", "SKILLS_ROOT"})
# A path's listings, and os's, each with the keyword of the folder it takes first.
LISTING_METHODS = frozenset({"glob", "iterdir", "rglob", "walk"})
LISTING_FUNCTIONS = {"os.listdir": "path", "os.scandir": "path", "os.walk": "top"}
# The attributes and methods that give a path on the checkout from one.
STEP_ATTRIBUTES = frozenset({"parent", "parents"})
STEP_METHODS = frozenset({"absolute", JOIN_METHOD, "resolve"})
READ_LISTING = f"list it with file_presence.matching or file_presence.listed; see {POLICY}"


def _built_from(value: ast.expr, resolver: CallableResolver) -> ast.expr | None:
    """The path an expression joins onto, steps from, or gives in another form, or None for any other expression."""
    if isinstance(value, ast.BinOp) and isinstance(value.op, ast.Div):
        return value.left
    if isinstance(value, ast.Subscript):
        return value.value
    if isinstance(value, ast.Attribute) and value.attr in STEP_ATTRIBUTES:
        return value.value
    if isinstance(value, ast.Call):
        if resolver.name(value.func) in PATH_KEEPING_CALLS:
            return call_argument(value, 0)
        if isinstance(value.func, ast.Attribute) and value.func.attr in STEP_METHODS:
            return value.func.value
    return None


def _on_checkout(node: ast.expr, resolver: CallableResolver) -> bool:
    """Whether an expression may be a path built from the module's own file or an imported CHECKOUT_FOLDERS name."""
    pending = [node]
    seen: set[int] = set()
    while pending:
        for value in bound_values(pending.pop(), resolver):
            # A name a loop binds to a step from itself, as `top = top.parent`, leads back to a value read already.
            if id(value) in seen:
                continue
            seen.add(id(value))
            if isinstance(value, ast.Name) and value.id == "__file__":
                return True
            module, _, name = resolver.name(value).rpartition(".")
            if name in CHECKOUT_FOLDERS and not module.startswith("<local>"):
                return True
            base = _built_from(value, resolver)
            if base is not None:
                pending.append(base)
    return False


def _matches_system_file(pattern: ast.expr | None) -> bool:
    """Whether a glob pattern's last name may match a file macOS writes, a `._` sidecar or a `.DS_Store`: any but a
    string literal whose last name, up to its first wildcard, no such name starts with."""
    if not isinstance(pattern, ast.Constant) or not isinstance(pattern.value, str):
        return True
    literal = re.split(r"[*?\[]", pattern.value.rsplit("/", 1)[-1], maxsplit=1)[0]
    return literal.startswith("._") or any(name.startswith(literal) for name in ("._", ".DS_Store"))


def _checkout_listing(call: ast.Call, resolver: CallableResolver) -> str | None:
    """The listing a call makes of a folder of the checkout that may give a file macOS writes, or None."""
    function = resolver.name(call.func)
    if function in LISTING_FUNCTIONS:
        folder = call_argument(call, 0, LISTING_FUNCTIONS[function])
        return function if folder is not None and _on_checkout(folder, resolver) else None
    if not isinstance(call.func, ast.Attribute) or call.func.attr not in LISTING_METHODS:
        return None
    method = call.func.attr
    if method in GLOB_METHODS and not _matches_system_file(call_argument(call, 0, "pattern")):
        return None
    return method if _on_checkout(call.func.value, resolver) else None


def module_checkout_listing_problems(name: str, tree: ast.Module) -> list[str]:
    """Each call in a module that lists a folder of the checkout itself and may give a file macOS writes there."""
    resolver = CallableResolver(tree)
    return [
        f"{name}:{node.lineno} {scope} lists the checkout with {listing}, which also gives the ._ sidecars and "
        f".DS_Store macOS writes there; {READ_LISTING}"
        for node, scope in scoped_nodes(tree.body)
        if isinstance(node, ast.Call) and (listing := _checkout_listing(node, resolver)) is not None
    ]


def suite_modules(root: Path, files: Iterable[Path]) -> list[Path]:
    """The modules the checkout-listing rule reads: the root conftest.py, every module under tests/ outside
    tests/fixtures/, and each suite of a skill's scripts."""
    found: list[Path] = []
    for path in files:
        name = path.relative_to(root).as_posix()
        if path.suffix != ".py" or under(name, ["tests/fixtures"]):
            continue
        if name == "conftest.py" or under(name, ["tests"]) or is_test_script(path):
            found.append(path)
    return found


def checkout_listing_problems(root: Path, files: Iterable[Path] | None = None) -> list[str]:
    """Report each listing of the checkout a suite, or a module beside one, makes itself that may give a file macOS
    writes there."""
    modules = suite_modules(root, repository_files(root) if files is None else list(files))
    if not modules:
        return [nothing_read("suite", "checkout listing")]
    problems: list[str] = []
    for _, name, tree in python_trees(modules, root, problems):
        problems += module_checkout_listing_problems(name, tree)
    return problems


# ---------------------------------------------------------------------------------------------------------------
# Listing order

# The calls that give a listing's paths: file_presence's, and a path's or a tree reader's method.
PATH_LISTERS = frozenset({"file_presence.listed", "file_presence.matching"})
PATH_LISTING_METHODS = GLOB_METHODS | {"iterdir", "listing"}
COMPREHENSIONS = (ast.GeneratorExp, ast.ListComp, ast.SetComp)
SORT_LISTING = f"sort it by path_keys.path_order, or leave out a sort file_presence already made; see {POLICY}"


def _own_path(element: ast.expr) -> str | None:
    """The name of the path an element is, or is a parent of, or None for any other element."""
    while isinstance(element, ast.Attribute) and element.attr == "parent":
        element = element.value
    return element.id if isinstance(element, ast.Name) else None


def _gives_paths(node: ast.expr, resolver: CallableResolver) -> bool:
    """Whether an expression gives the paths of a listing it calls."""
    if isinstance(node, ast.Call):
        function = resolver.name(node.func)
        if function in COLLECTION_CALLS:
            return any(_gives_paths(argument, resolver) for argument in node.args)
        if isinstance(node.func, ast.Attribute) and node.func.attr in PATH_LISTING_METHODS:
            return function != f"glob.{node.func.attr}"
        return function in PATH_LISTERS
    if isinstance(node, COMPREHENSIONS):
        name = _own_path(node.elt)
        return any(
            isinstance(loop.target, ast.Name) and loop.target.id == name and _gives_paths(loop.iter, resolver)
            for loop in node.generators
        )
    if isinstance(node, ast.List | ast.Tuple | ast.Set):
        return any(isinstance(item, ast.Starred) and _gives_paths(item.value, resolver) for item in node.elts)
    if isinstance(node, ast.BinOp):
        return _gives_paths(node.left, resolver) or _gives_paths(node.right, resolver)
    if isinstance(node, ast.IfExp):
        return _gives_paths(node.body, resolver) or _gives_paths(node.orelse, resolver)
    return False


def _sorts_without_key(call: ast.Call, resolver: CallableResolver) -> bool:
    """Whether a call sorts by the values' own comparison."""
    key = call_argument(call, None, "key")
    return resolver.name(call.func) == "sorted" and (
        key is None or (isinstance(key, ast.Constant) and key.value is None)
    )


def module_listing_order_problems(name: str, tree: ast.Module) -> list[str]:
    """Each sort in a module of a listing's paths by their own comparison."""
    resolver = CallableResolver(tree)
    return [
        f"{name}:{node.lineno} {scope} sorts a listing's paths without a key, which orders them another way on "
        f"Windows; {SORT_LISTING}"
        for node, scope in scoped_nodes(tree.body)
        if isinstance(node, ast.Call)
        and node.args
        and _sorts_without_key(node, resolver)
        and _gives_paths(node.args[0], resolver)
    ]


def listing_order_problems(root: Path, files: Iterable[Path] | None = None) -> list[str]:
    """Report each sort of a listing's paths by their own comparison in a non-test module ruff formats."""
    listed = repository_files(root) if files is None else list(files)
    modules = [root / name for name in formatted_modules(root, listed)]
    if not modules:
        return [nothing_read("module this policy reads", "listing order")]
    problems: list[str] = []
    for _, name, tree in python_trees(modules, root, problems):
        problems += module_listing_order_problems(name, tree)
    return problems


# ---------------------------------------------------------------------------------------------------------------
# Index files

INDEX_FILE_KEYWORD = "index_file"
# Each scope that passes run_bounded's index_file on or chooses an index, by its module's path from the repository root.
INDEX_FILE_CALLERS: dict[str, frozenset[str]] = {
    "deployer/platform_support.py": frozenset({"run_tool"}),
    # deploy.py --at: the throwaway index a commit's attributes are read through.
    "deployer/source_ref.py": frozenset({"_run_git", "_git_runner"}),
    "skills/ejryan89-skill-core/scripts/git_client.py": frozenset({"subprocess_runner"}),
    # changed_since: a throwaway copy of the checkout's index.
    "skills/ejryan89-skill-core/scripts/working_tree_changes.py": frozenset({"_client_on.run"}),
}


def _gives_index_file(node: ast.AST) -> bool:
    """Whether a node is a call's `index_file` keyword, or a dictionary's key or a subscript that spells it."""
    if isinstance(node, ast.keyword):
        return node.arg == INDEX_FILE_KEYWORD
    spelled = node.keys if isinstance(node, ast.Dict) else [node.slice] if isinstance(node, ast.Subscript) else []
    return any(isinstance(key, ast.Constant) and key.value == INDEX_FILE_KEYWORD for key in spelled)


def index_file_problems(
    root: Path, files: Iterable[Path] | None = None, callers: Mapping[str, frozenset[str]] = INDEX_FILE_CALLERS
) -> list[str]:
    """Report each scope that gives a command an index file and that `callers` does not name, and each scope `callers`
    names that gives none."""
    listed = repository_files(root) if files is None else list(files)
    modules = [root / name for name in formatted_modules(root, listed)]
    if not modules:
        return [nothing_read("module this policy reads", "index file")]
    problems: list[str] = []
    held: set[tuple[str, str]] = set()
    for _, name, tree in python_trees(modules, root, problems):
        for node, scope in scoped_nodes(tree.body):
            if not _gives_index_file(node):
                continue
            held.add((name, scope))
            if scope not in callers.get(name, frozenset()):
                problems.append(
                    f"{name}:{getattr(node, 'lineno', 0)} {scope} gives git an index file; an index other than the "
                    f"checkout's is a decision docs/design.md records, and INDEX_FILE_CALLERS in {POLICY} then names it"
                )
    return problems + [
        f"{POLICY}: INDEX_FILE_CALLERS names {scope} in {name}, which gives git no index file; remove the entry"
        for name, scopes in sorted(callers.items())
        for scope in sorted(scopes)
        if (name, scope) not in held
    ]


class OneHelperPolicies(unittest.TestCase):
    def test_git_is_given_an_index_file_only_by_the_callers_decided_on(self) -> None:
        self.assertEqual([], index_file_problems(REPOSITORY_ROOT))

    def test_every_path_to_a_place_lookup_treats_any_git_error_as_an_unknown_place(self) -> None:
        self.assertEqual([], place_lookup_problems(REPOSITORY_ROOT))

    def test_closing_references_are_read_only_through_their_one_helper(self) -> None:
        self.assertEqual([], closing_reference_problems(REPOSITORY_ROOT))

    def test_a_checkout_s_status_is_read_only_through_its_one_helper(self) -> None:
        self.assertEqual([], status_problems(REPOSITORY_ROOT))

    def test_the_status_rule_reads_every_module_its_rule_speaks_of(self) -> None:
        listed = repository_files(REPOSITORY_ROOT)
        modules = formatted_modules(REPOSITORY_ROOT, listed)
        read = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in status_modules(REPOSITORY_ROOT, listed)]
        self.assertEqual([], scope_problems("the status rule", modules, read, {STATUS_HELPER: "the one helper itself"}))

    def test_a_checkout_s_changes_against_a_commit_are_read_only_through_their_one_helper(self) -> None:
        self.assertEqual([], diff_problems(REPOSITORY_ROOT))

    def test_the_working_tree_diff_rule_reads_every_module_its_rule_speaks_of(self) -> None:
        listed = repository_files(REPOSITORY_ROOT)
        modules = formatted_modules(REPOSITORY_ROOT, listed)
        read = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in diff_modules(REPOSITORY_ROOT, listed)]
        self.assertEqual(
            [], scope_problems("the working-tree diff rule", modules, read, {DIFF_HELPER: "the one helper itself"})
        )

    def test_a_pull_request_s_files_are_read_only_through_their_one_helper(self) -> None:
        self.assertEqual([], pull_files_problems(REPOSITORY_ROOT))

    def test_a_snapshot_path_is_read_only_through_its_one_helper(self) -> None:
        self.assertEqual([], snapshot_path_problems(REPOSITORY_ROOT))

    def test_an_owner_and_name_pattern_is_built_only_on_its_one_helper(self) -> None:
        self.assertEqual([], repository_problems(REPOSITORY_ROOT))

    def test_a_remote_s_url_is_read_only_through_its_one_helper(self) -> None:
        self.assertEqual([], remote_url_problems(REPOSITORY_ROOT))

    def test_the_repository_name_and_remote_url_rules_read_every_module_they_speak_of(self) -> None:
        listed = repository_files(REPOSITORY_ROOT)
        modules = formatted_modules(REPOSITORY_ROOT, listed)
        read = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in repository_modules(REPOSITORY_ROOT, listed)]
        self.assertEqual(
            [], scope_problems("the remote URL rule", modules, read, {REPOSITORY_HELPER: "the one helper itself"})
        )

    def test_reviews_are_keyed_only_by_their_one_helper_s_identity(self) -> None:
        self.assertEqual([], review_identity_problems(REPOSITORY_ROOT))

    def test_markdown_is_escaped_only_by_its_one_helper(self) -> None:
        self.assertEqual([], markdown_escape_problems(REPOSITORY_ROOT))

    def test_a_written_date_or_time_is_read_only_through_its_one_helper(self) -> None:
        self.assertEqual([], time_problems(REPOSITORY_ROOT))

    def test_the_time_rule_reads_every_module_its_rule_speaks_of(self) -> None:
        listed = repository_files(REPOSITORY_ROOT)
        modules = formatted_modules(REPOSITORY_ROOT, listed)
        read = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in time_modules(REPOSITORY_ROOT, listed)]
        self.assertEqual([], scope_problems("the time rule", modules, read, {TIME_HELPER: "the one helper itself"}))

    def test_a_suite_lists_the_checkout_only_through_its_one_helper(self) -> None:
        self.assertEqual([], checkout_listing_problems(REPOSITORY_ROOT))

    def test_a_listing_is_sorted_only_by_its_one_key(self) -> None:
        self.assertEqual([], listing_order_problems(REPOSITORY_ROOT))

    def test_the_checkout_listing_rule_reads_every_module_the_suites_run(self) -> None:
        run = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in suite_python_modules(REPOSITORY_ROOT)]
        modules = suite_modules(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT))
        read = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in modules]
        self.assertEqual([], scope_problems("the checkout-listing rule", run, read, {}))

    def test_the_pull_files_snapshot_path_repository_review_identity_and_markdown_escape_rules_read_every_module(
        self,
    ) -> None:
        listed = repository_files(REPOSITORY_ROOT)
        modules = formatted_modules(REPOSITORY_ROOT, listed)
        for policy, read_modules, helper in (
            ("the pull-files rule", pull_files_modules, PULL_FILES_HELPER),
            ("the snapshot-path rule", snapshot_path_modules, SNAPSHOT_HELPER),
            ("the repository-name rule", repository_modules, REPOSITORY_HELPER),
            ("the review-identity rule", review_identity_modules, REVIEW_IDENTITY_HELPER),
            ("the Markdown escape rule", markdown_escape_modules, MARKDOWN_ESCAPE_HELPER),
        ):
            with self.subTest(policy):
                read = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in read_modules(REPOSITORY_ROOT, listed)]
                self.assertEqual([], scope_problems(policy, modules, read, {helper: "the one helper itself"}))

    def test_the_closing_reference_rule_reads_every_module_its_rule_speaks_of(self) -> None:
        listed = repository_files(REPOSITORY_ROOT)
        modules = formatted_modules(REPOSITORY_ROOT, listed)
        read = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in closing_modules(REPOSITORY_ROOT, listed)]
        self.assertEqual(
            [], scope_problems("the closing-reference rule", modules, read, {HELPER: "the one helper itself"})
        )
