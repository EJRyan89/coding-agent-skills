"""Fixture tests for tests/validation/tree_readers.py.

The policy fails on a reader of a commit's tree its catalogue does not name, through git or a GitHub endpoint, on one
whose reads give other bytes than its entry promises, on an archive whose scope no longer calls the check that holds it
to the committed bytes, and on an entry that names no reader, and passes on a catalogue that names each reader with the
bytes it gives.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from collections.abc import Mapping
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import git_client
import tree_readers
from tree_readers import CHECKOUT, COMMITTED, ENTRIES, GITHUB_READS, UnreadCommand, tree_reader_problems
from validation_support import MODULE_SCOPE, write_fixture_tree

# A module with one reader of each kind of bytes, each spelled as the repository spells one.
READERS = (
    "import subprocess\n"  # 1
    "from git_client import GitClient\n"  # 2
    "\n"  # 3
    "\n"  # 4
    "def _git(source, *arguments):\n"  # 5
    "    return subprocess.run([GIT, '-C', str(source), *arguments], check=False)\n"  # 6
    "\n"  # 7
    "\n"  # 8
    "def export(source, commit):\n"  # 9
    "    return _git(source, 'archive', '--format=tar', commit)\n"  # 10: a call named for git, a checkout's bytes
    "\n"  # 11
    "\n"  # 12
    "def listing(checkout, commit):\n"  # 13
    "    return GitClient().names(['ls-tree', '-r', '--full-tree', commit], directory=checkout)\n"  # 14: entries
    "\n"  # 15
    "\n"  # 16
    "class Snapshot:\n"  # 17
    "    def read(self, blob):\n"  # 18
    "        reading = ('cat-file', 'blob', blob)\n"  # 19: a tuple bound to a name, the committed bytes
    "        sizing = ('cat-file', '-s', blob)\n"  # 20: the size alone
    "        return self.run(*sizing), self.run(*reading)\n"  # 21
)
CATALOGUE = {"tool.py": {"export": CHECKOUT, "listing": ENTRIES, "Snapshot.read": COMMITTED}}
# A module that reads a commit's tree through GitHub's API as the repository does: a tarball held to the committed
# bytes by a check, a file through the contents and blobs endpoints, a tree's entries, and an endpoint a module constant
# holds.
GITHUB = (
    "from github_client import GitHubClient\n"  # 1
    "\n"  # 2
    "CONFIG = f'repos/{{owner}}/{{repo}}/contents/{NAME}?ref=main'\n"  # 3
    "\n"  # 4
    "\n"  # 5
    "def verify_tarball(target, tree):\n"  # 6
    "    return None\n"  # 7
    "\n"  # 8
    "\n"  # 9
    "def fetch(client, repository, commit, target):\n"  # 10
    "    client.download(['api', f'repos/{repository}/tarball/{commit}'], target)\n"  # 11
    "    tree = client.json(['api', f'repos/{repository}/git/trees/{commit}?recursive=1'])\n"  # 12
    "    verify_tarball(target, tree)\n"  # 13
    "\n"  # 14
    "\n"  # 15
    "class Client:\n"  # 16
    "    def blob(self, repository, commit, path):\n"  # 17
    "        entry = self.api_json(f'repos/{repository}/contents/{path}?ref={commit}')\n"  # 18
    "        return self.api_json(f\"repos/{repository}/git/blobs/{entry['sha']}\")\n"  # 19
    "\n"  # 20
    "    def modes(self, repository, sha):\n"  # 21
    "        return self._evidence(f'repos/{repository}/git/trees/{sha}?recursive=1')\n"  # 22
)
GITHUB_CATALOGUE = {
    "github.py": {"CONFIG": COMMITTED, "fetch": COMMITTED, "Client.blob": COMMITTED, "Client.modes": ENTRIES}
}
GITHUB_CHECKS = {"github.py": {"fetch": "verify_tarball"}}


class TreeReaderCase(unittest.TestCase):
    """Runs the policy over fixture files written to a temporary root."""

    def problems(
        self,
        files: dict[str, str],
        readers: Mapping[str, Mapping[str, str]],
        not_readers: Mapping[tuple[str, ...], str] | None = None,
        checks: Mapping[str, Mapping[str, str]] | None = None,
    ) -> list[str]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, files, newline="\n")
            return tree_reader_problems(root, [root / name for name in files], readers, not_readers or {}, checks or {})


_TUPLE = "OPTIONS = ('--no-color', '--no-ext-diff', '--no-textconv')\n"
_LIST = "OPTIONS = ['--no-color', '--no-ext-diff', '--no-textconv']\n"
# The forms that bind OPTIONS again, or let its items change, after the module binds it to one literal: each makes a
# splice of it an unread run of words.
STARRED_REBINDINGS = {
    "a list": _LIST,
    "a list an item is removed from": _LIST + "OPTIONS.remove('--no-textconv')\n",
    "a list an item is added to": _LIST + "OPTIONS.append('--textconv')\n",
    "a list whose items are replaced": _LIST + "OPTIONS[:] = ['--textconv']\n",
    "rebound under an if": _TUPLE + "if ready:\n    OPTIONS = ('--textconv',)\n",
    "rebound in a try": _TUPLE + "try:\n    OPTIONS = ('--textconv',)\nexcept ImportError:\n    pass\n",
    "rebound in a for loop's body": _TUPLE + "for _ in range(1):\n    OPTIONS = ('--textconv',)\n",
    "rebound by a function that declares it global": (
        _TUPLE + "\n\ndef widen():\n    global OPTIONS\n    OPTIONS = ('--textconv',)\n"
    ),
    "rebound through a global declaration": (
        _TUPLE + "\n\ndef widen():\n    global OPTIONS\n    exec(\"OPTIONS = ('--textconv',)\")\n"
    ),
    "rebound by unpacking": _TUPLE + "OPTIONS, OTHER = ('--textconv',), ()\n",
    "rebound as a for loop's target": _TUPLE + "for OPTIONS in [('--textconv',)]:\n    pass\n",
    "rebound as a with statement's target": _TUPLE + "with opened() as OPTIONS:\n    pass\n",
    "rebound by a def": _TUPLE + "\n\ndef OPTIONS():\n    pass\n",
    "rebound by an async def": _TUPLE + "\n\nasync def OPTIONS():\n    pass\n",
    "rebound by a class": _TUPLE + "\n\nclass OPTIONS:\n    pass\n",
    "rebound by an import": _TUPLE + "from flags import OPTIONS\n",
    "rebound by an import of every name": _TUPLE + "from flags import *\n",
    "deleted": _TUPLE + "del OPTIONS\n",
    "rebound by an assignment expression": _TUPLE + "if (OPTIONS := ('--textconv',)):\n    pass\n",
    "rebound by a nonlocal declaration's function": (
        _TUPLE + "\n\ndef outer():\n    OPTIONS = ()\n\n    def inner():\n        nonlocal OPTIONS\n"
    ),
    "rebound by a type alias": _TUPLE + "type OPTIONS = tuple[str, ...]\n",
    "rebound by a match pattern's capture": _TUPLE + "match ready:\n    case OPTIONS:\n        pass\n",
    "rebound by a match pattern's starred capture": _TUPLE + "match ready:\n    case [*OPTIONS]:\n        pass\n",
    "rebound by a match mapping's rest": _TUPLE + "match ready:\n    case {**OPTIONS}:\n        pass\n",
    "bound by a type parameter": _TUPLE + "\n\ndef widen[OPTIONS]():\n    pass\n",
    "bound by a parameter specification": _TUPLE + "\n\ndef widen[**OPTIONS]():\n    pass\n",
    "bound by a type variable tuple": _TUPLE + "\n\ndef widen[*OPTIONS]():\n    pass\n",
    "rebound by an except clause": _TUPLE + "try:\n    pass\nexcept OSError as OPTIONS:\n    pass\n",
}
# The splicing scope's own bindings of OPTIONS, each a change to the call that splices it.
STARRED_SHADOWS = {
    "shadowed by a local of the splicing scope": (
        "def compare(base, head):\n",
        "def compare(base, head):\n    OPTIONS = ('--textconv',)\n",
    ),
    "shadowed by a parameter of the splicing scope": ("def compare(base, head):", "def compare(base, head, OPTIONS):"),
}


class TreeReaderFixtures(TreeReaderCase):
    def test_a_catalogue_naming_each_reader_with_the_bytes_it_gives_passes(self) -> None:
        self.assertEqual([], self.problems({"tool.py": READERS}, CATALOGUE))

    def test_a_reader_the_catalogue_does_not_name_fails(self) -> None:
        problems = self.problems({"tool.py": READERS}, {"tool.py": {"export": CHECKOUT, "listing": ENTRIES}})
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("tool.py:19 Snapshot.read reads a commit's tree with git cat-file,"))
        self.assertIn("TREE_READERS in tests/validation/tree_readers.py does not name", problems[0])
        self.assertIn("the row on readers of a commit's tree in docs/design.md's Decisions", problems[0])

    def test_a_reader_whose_words_give_other_bytes_than_its_entry_promises_fails(self) -> None:
        # The snapshot reader moved to git archive would hand its callers a checkout's bytes.
        moved = READERS.replace("('cat-file', 'blob', blob)", "('archive', '--format=tar', blob)")
        problems = self.problems({"tool.py": moved}, CATALOGUE)
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("tool.py:19 Snapshot.read reads checkout bytes of a commit's tree, "))
        self.assertIn("promises committed", problems[0])

    def test_a_cat_file_mode_that_applies_filters_gives_a_checkout_s_bytes(self) -> None:
        converted = READERS.replace("('cat-file', 'blob', blob)", "('cat-file', '--filters', blob)")
        problems = self.problems({"tool.py": converted}, {"tool.py": {**CATALOGUE["tool.py"]}})
        self.assertEqual(1, len(problems), problems)
        self.assertIn("Snapshot.read reads checkout bytes", problems[0])
        self.assertEqual(
            [], self.problems({"tool.py": converted}, {"tool.py": {**CATALOGUE["tool.py"], "Snapshot.read": CHECKOUT}})
        )

    def test_a_scope_that_gives_both_a_checkout_s_and_the_committed_bytes_fails(self) -> None:
        both = READERS.replace("('cat-file', '-s', blob)", "('archive', blob)")
        problems = self.problems({"tool.py": both}, CATALOGUE)
        self.assertEqual(1, len(problems), problems)
        self.assertIn("Snapshot.read reads both a checkout's bytes and the committed bytes", problems[0])

    def test_an_entry_that_names_no_reader_and_a_promise_of_no_kind_fail(self) -> None:
        readers = {"tool.py": {**CATALOGUE["tool.py"], "gone": ENTRIES}, "other.py": {"listing": "bytes"}}
        not_readers: dict[tuple[str, ...], str] = {("archive", "folders"): "names folders", ("ls-tree", "x"): " "}
        problems = self.problems({"tool.py": READERS}, readers, not_readers)
        self.assertEqual(
            [
                "tests/validation/tree_readers.py: TREE_READERS names other.py listing, which reads no commit's tree; "
                "remove the entry",
                "tests/validation/tree_readers.py: TREE_READERS names tool.py gone, which reads no commit's tree; "
                "remove the entry",
                "tests/validation/tree_readers.py: NOT_READERS names the words ('archive', 'folders'), which no "
                "sequence spells; remove the entry",
                "tests/validation/tree_readers.py: NOT_READERS names the words ('ls-tree', 'x'), which no sequence "
                "spells; remove the entry",
                "tests/validation/tree_readers.py: NOT_READERS gives the words ('ls-tree', 'x') no reason; state why "
                "they never reach git",
                "tests/validation/tree_readers.py: TREE_READERS promises 'bytes' for other.py listing, which PROMISES "
                "does not name",
            ],
            problems,
        )

    def test_words_that_never_reach_git_pass_only_when_they_are_exactly_a_not_readers_entry(self) -> None:
        excused: dict[tuple[str, ...], str] = {("archive", "checkout"): "a fixture's folders"}
        files = {"scenarios.py": "FOLDERS = ('archive', 'checkout')\n"}
        self.assertIn("scenarios.py:1 FOLDERS reads a commit's tree with git archive", self.problems(files, {})[0])
        self.assertEqual([], self.problems(files, {}, excused))
        for words in ("('archive', 'HEAD')", "('archive', 'checkout', 'x')", "('archive', 'checkout', name)"):
            with self.subTest(words=words):
                problems = self.problems({"scenarios.py": f"FOLDERS = {words}\n"}, {}, excused)
                self.assertEqual(2, len(problems), problems)
                self.assertIn("scenarios.py:1 FOLDERS reads a commit's tree with git archive", problems[0])
                self.assertIn("NOT_READERS names the words ('archive', 'checkout'), which no sequence", problems[1])

    def test_the_policy_s_own_not_readers_keys_never_excuse_themselves(self) -> None:
        excused: dict[tuple[str, ...], str] = {("archive", "checkout"): "a fixture's folders"}
        policy = {
            "tests/validation/tree_readers.py": "NOT_READERS = {('archive', 'checkout'): \"a fixture's folders\"}\n"
        }
        self.assertEqual(
            [
                "tests/validation/tree_readers.py: NOT_READERS names the words ('archive', 'checkout'), which no "
                "sequence spells; remove the entry"
            ],
            self.problems(policy, {}, excused),
        )
        self.assertEqual(
            [], self.problems({**policy, "scenarios.py": "FOLDERS = ('archive', 'checkout')\n"}, {}, excused)
        )
        name = "tests/validation/tree_readers.py"
        assignment = policy[name]
        with self.subTest("the rest of the policy module is still read"):
            self.assertEqual([], self.problems({name: f"{assignment}WORDS = ('archive', 'checkout')\n"}, {}, excused))
            reader = f"{assignment}\n\ndef export(git):\n    return git.output(['archive', 'HEAD'])\n"
            problems = self.problems({name: reader}, {}, excused)
            self.assertEqual(2, len(problems), problems)
            self.assertTrue(problems[0].startswith(f"{name}:5 export reads a commit's tree with git archive,"))
        with self.subTest("an entry added in another statement excuses itself, as its stated limit says"):
            for addition in (
                "NOT_READERS[('archive', 'checkout')] = \"a fixture's folders\"\n",
                "NOT_READERS.update({('archive', 'checkout'): \"a fixture's folders\"})\n",
            ):
                self.assertEqual([], self.problems({name: f"NOT_READERS = {{}}\n{addition}"}, {}, excused))

    def test_an_excused_sequence_is_passed_over_wherever_it_sits_as_its_stated_limit_says(self) -> None:
        excused: dict[tuple[str, ...], str] = {("archive", "checkout"): "a fixture's folders"}
        files = {
            "tool.py": (
                "def export(git):\n    return git.output(['archive', 'checkout']), git_output('archive', 'checkout')\n"
            )
        }
        self.assertEqual([], self.problems(files, {}, excused))

    def test_each_spelling_that_reaches_git_is_read(self) -> None:
        files = {
            "spellings.py": (
                "import os\n"  # 1
                "import subprocess as run_module\n"  # 2
                "\n"  # 3
                "\n"  # 4
                "def program_first(commit):\n"  # 5
                "    return run_module.run(['/usr/bin/git', 'cat-file', 'blob', commit])\n"  # 6
                "\n"  # 7
                "\n"  # 8
                "def options_first(git, checkout, commit):\n"  # 9
                "    return run_module.run([git, '-C', checkout, 'ls-tree', commit])\n"  # 10
                "\n"  # 11
                "\n"  # 12
                "def through_a_shell(commit):\n"  # 13
                "    run_module.run(f'git archive {commit}', shell=True)\n"  # 14: a formatted string is not read
                "    return run_module.run('git archive HEAD > tree.tar', shell=True)\n"  # 15
                "\n"  # 16
                "\n"  # 17
                "def system():\n"  # 18
                "    return os.system('git ls-tree HEAD')\n"  # 19
                "\n"  # 20
                "\n"  # 21
                "def committed(client, checkout):\n"  # 22
                "    return client.file_at('HEAD', 'README.md', directory=checkout)\n"  # 23
                "\n"  # 24
                "\n"  # 25
                "def dashed(commit):\n"  # 26
                "    return run_module.run(['git-cat-file', 'blob', commit])\n"  # 27: git runs it as git cat-file
                "\n"  # 28
                "\n"  # 29
                "def dashed_by_path(commit):\n"  # 30
                "    return run_module.run(['C:/Program Files/Git/libexec/git-core/git-ls-tree.exe', commit])\n"  # 31
            ),
            "scripts/export.sh": '#!/usr/bin/env bash\ngit -C "$1" archive HEAD\n',
        }
        problems = self.problems(files, {})
        self.assertEqual(
            [
                ("scripts/export.sh:1 <module>", "git archive"),
                ("spellings.py:6 program_first", "git cat-file"),
                ("spellings.py:10 options_first", "git ls-tree"),
                ("spellings.py:15 through_a_shell", "git archive"),
                ("spellings.py:19 system", "git ls-tree"),
                ("spellings.py:23 committed", "git cat-file"),
                ("spellings.py:27 dashed", "git cat-file"),
                ("spellings.py:31 dashed_by_path", "git ls-tree"),
            ],
            [(problem.split(" reads ")[0], problem.split(" with ")[1].split(",")[0]) for problem in problems],
        )

    def test_a_call_named_for_no_git_and_words_no_reader_runs_are_not_read(self) -> None:
        files = {
            "paths.py": (
                "from pathlib import Path\n"
                "\n"
                "\n"
                "def folders(root, commit, git):\n"
                "    git.output(['rev-parse', commit])\n"  # another subcommand
                "    git.output(['-C', root, 'rev-list', 'archive'])\n"  # a reader's name as a later word
                "    return Path(root, 'archive'), print('ls-tree', commit)\n"  # calls that name no git
            ),
        }
        self.assertEqual([], self.problems(files, {}))

    def test_each_cat_file_show_and_grep_option_gives_the_bytes_the_policy_names(self) -> None:
        rows = {
            "'cat-file', '--filters', blob": CHECKOUT,
            "'cat-file', '--textconv', blob": CHECKOUT,
            "'cat-file', '-e', blob": ENTRIES,
            "'cat-file', '-s', blob": ENTRIES,
            "'cat-file', '-t', blob": ENTRIES,
            "'cat-file', '--batch-check=%(objectsize)'": ENTRIES,
            "'cat-file', '-p', blob": COMMITTED,
            "'show', f'HEAD:{blob}'": COMMITTED,
            "'show', '--textconv', blob": CHECKOUT,
            "'grep', '-z', '-e', 'x', blob": COMMITTED,
            "'grep', '--textconv', '-e', 'x', blob": CHECKOUT,
            # Nothing short of an option the policy knows by its whole spelling gives committed bytes or entries.
            "'cat-file', '--textc', blob": CHECKOUT,
            "'cat-file', '--frobnicate', blob": CHECKOUT,
            "'cat-file', '-s', '--frobnicate', blob": CHECKOUT,
            "'cat-file', f'--{blob}', blob": CHECKOUT,
            "'cat-file', '--batch'": COMMITTED,
            "'ls-tree', '--frobnicate', blob": CHECKOUT,
            "'ls-tree', '--full-t', blob": CHECKOUT,
            "'ls-tree', f'--{blob}', blob": CHECKOUT,
            "'ls-tree', '-r', '-t', '-z', '-l', '--name-only', '--full-tree', blob": ENTRIES,
            "'show', '--textc', f'HEAD:{blob}'": CHECKOUT,
            "'show', '--frobnicate', f'HEAD:{blob}'": CHECKOUT,
            "'show', '--no-textconv', f'HEAD:{blob}'": COMMITTED,
            "'grep', '--textc', '-e', 'x', blob, '--'": CHECKOUT,
            "'grep', '--frobnicate', '-e', 'x', blob, '--'": CHECKOUT,
            "'grep', '-Y', '-e', 'x', blob, '--'": CHECKOUT,
            "'grep', '-nY', '-e', 'x', blob, '--'": CHECKOUT,
            "'grep', f'--{blob}', '-e', 'x', 'HEAD', '--'": CHECKOUT,
            "'grep', '-nA3', '--null', '--full-name', '-e', 'x', blob, '--'": COMMITTED,
            "'grep', '-e', 'x', '-', 'HEAD', '--'": CHECKOUT,
            "'archive', '--frobnicate', blob": CHECKOUT,
        }
        for words, given in rows.items():
            module = {"tool.py": f"def read(git, blob):\n    return git.output([{words}])\n"}
            with self.subTest(words=words):
                self.assertEqual([], self.problems(module, {"tool.py": {"read": given}}))
                wrong = COMMITTED if given != COMMITTED else ENTRIES
                self.assertEqual(1, len(self.problems(module, {"tool.py": {"read": wrong}})))

    def test_a_grep_with_no_revision_before_its_double_dash_reads_the_working_tree(self) -> None:
        # git grep takes its options, then the pattern unless -e or -f gave one, then each revision, up to `--`: with
        # no revision it reads the files of the working tree, as a checkout of the commit wrote them, never a commit.
        module = "def read(git, pattern, commit):\n    return git.output([{}])\n"
        working_tree = "'grep', '-n', '-z', '-e', 'x', '--'"
        self.assertEqual(
            1, len(self.problems({"tool.py": module.format(working_tree)}, {"tool.py": {"read": COMMITTED}}))
        )
        self.assertEqual([], self.problems({"tool.py": module.format(working_tree)}, {"tool.py": {"read": CHECKOUT}}))
        given = "'grep', '-n', '-z', '-e', 'x', commit, '--'"
        self.assertEqual([], self.problems({"tool.py": module.format(given)}, {"tool.py": {"read": COMMITTED}}))
        rows = {
            "'grep', '-n', 'pattern', '--'": CHECKOUT,
            "'grep', '-n', pattern, '--'": CHECKOUT,
            "'grep', '-e', pattern, '--', 'a.py'": CHECKOUT,
            "'grep', '-f', '-', '--'": CHECKOUT,
            "'grep', '-fpatterns.txt', '--'": CHECKOUT,
            "'grep', '-nepattern', '--'": CHECKOUT,
            "'grep', '-A', '3', 'pattern', '--'": CHECKOUT,
            "'grep', '-nC', '3', 'pattern', '--'": CHECKOUT,
            "'grep', '-A3', 'pattern', '--'": CHECKOUT,
            "'grep', '--max-count', '2', '-e', 'x', '--'": CHECKOUT,
            "'grep', '--max-count=2', 'pattern', '--'": CHECKOUT,
            "'grep', '-Oless', 'pattern', '--'": CHECKOUT,
            "'grep', '-e', 'a', '--and', '(', '-e', 'b', ')', '--'": CHECKOUT,
            "'grep', '--untracked', '-e', 'x', '--'": CHECKOUT,
            "'grep', '--no-index', '-e', 'x'": CHECKOUT,
            "'--no-replace-objects', 'grep', '-e', 'x', '--'": CHECKOUT,
            "'grep', '-n', '--max-depth', '2', 'pattern', '--'": CHECKOUT,
            "'grep', '-n', '--threads', '2', 'pattern', '--'": CHECKOUT,
            "'grep', '-n', '--context', '2', 'pattern', '--'": CHECKOUT,
            "'grep', '-n', '--after-context', '2', 'pattern', '--'": CHECKOUT,
            "'grep', '-n', '--before-context', '2', 'pattern', '--'": CHECKOUT,
            "'grep', '-e', 'x', 'HEAD', '--'": COMMITTED,
            # A starred value before `--` may hold any option, --no-index among them.
            "'grep', '-e', 'x', *revisions, '--'": CHECKOUT,
            "'grep', '--max-depth', '2', 'pattern', 'HEAD', '--'": COMMITTED,
            # -O opens the files it matches in a program, so it is no option the policy knows.
            "'grep', '-Oless', 'pattern', 'HEAD', '--'": CHECKOUT,
            "'grep', '-n', 'pattern', 'HEAD', '--'": COMMITTED,
            "'grep', 'pattern', 'HEAD', '--'": COMMITTED,
            "'grep', 'pattern', commit, '--'": COMMITTED,
            "'grep', '-f', '-', commit, '--'": COMMITTED,
            "'grep', '-nA', '3', '-e', 'x', commit, '--'": COMMITTED,
            "'grep', '--cached', '-e', 'x', '--'": COMMITTED,
            "'grep', '--cached', '--no-cached', '-e', 'x', '--'": CHECKOUT,
            "'grep', '--no-cached', '--cached', '-e', 'x', '--'": COMMITTED,
            "'grep', '--cached', '--no-cached', '--cached', '-e', 'x', '--'": COMMITTED,
            "'grep', '--no-index', '--index', '--cached', '-e', 'x', '--'": COMMITTED,
            "'grep', '--no-index', '--no-no-index', '--cached', '-e', 'x', '--'": COMMITTED,
            "'grep', '--no-index', '--index', '-e', 'x', 'HEAD', '--'": COMMITTED,
            "'grep', '--index', '--no-index', '-e', 'x'": CHECKOUT,
            "'grep', '--no-index', '--index', '-e', 'x'": COMMITTED,
            "'grep', '--no-max-count', 'pattern', '--'": CHECKOUT,
            "'grep', '--max-count=2', 'pattern', 'HEAD', '--'": COMMITTED,
            "'grep', '-e', 'x', 'HEAD', '--', '--no-index'": COMMITTED,
        }
        for words, given_bytes in rows.items():
            with self.subTest(words=words):
                read = {"tool.py": module.format(words)}
                self.assertEqual([], self.problems(read, {"tool.py": {"read": given_bytes}}))
                wrong = COMMITTED if given_bytes == CHECKOUT else CHECKOUT
                self.assertEqual(1, len(self.problems(read, {"tool.py": {"read": wrong}})))

    def test_a_grep_given_an_abbreviated_long_option_is_refused(self) -> None:
        # Each git resolves an abbreviation against its own options, so one of an option that decides which files grep
        # reads, or of one taking a value, may mean another option in another git: it is refused, never read.
        module = "def read(git, commit):\n    return git.output(['grep', {}, '-e', 'x', '--'])\n"
        for word in (
            *("--cach", "--no-cach", "--no-c", "--ind", "--no-ind", "--no-no-ind", "--n", "--no", "--no-"),
            *("--max-c', '2", "--max-c=2", "--cont', '3", "--threa', '2", "--no-max-c"),
        ):
            with self.subTest(word=word):
                problems = self.problems({"tool.py": module.format(f"'{word}'")}, {})
                name = word.partition("'")[0].partition("=")[0]
                reason = f"grep is given {name}, which each git reads as the option it abbreviates there"
                self.assertEqual([f"tool.py:2: cannot read the git it runs: {reason}"], problems)

    def test_each_stated_limit_reads_as_its_docstring_says(self) -> None:
        # Each passes unread, or with the bytes its entry names: the committed bytes for a cat-file mode only a value
        # names, and a checkout's for a script's git, read by its subcommand alone, as followed by unread words.
        python = "import shlex\nimport subprocess\n\n\ndef limit(git, client, verb, mode, commit):\n    {}\n"
        rows = {
            "a subcommand only a value names": ("py", "git.output([verb, commit])", None),
            "a cat-file mode only a value names": ("py", "git.output(['cat-file', mode, commit])", COMMITTED),
            "a string literal before the subcommand": ("py", "git_output('/repo', 'cat-file', 'blob', commit)", None),
            "a call named for no git": ("py", "runner('archive', commit)", None),
            "a file_at bound to a name": ("py", "read = client.file_at", None),
            "one string without a shell": ("py", "subprocess.run('git archive HEAD')", None),
            "a string split by str.split": ("py", "subprocess.run('git archive HEAD'.split())", None),
            "a string split by shlex.split": ("py", "subprocess.run(shlex.split('git archive HEAD'))", None),
            "a formatted shell command": ("py", "subprocess.run(f'git archive {commit}', shell=True)", None),
            "a shell's -c script in a list": ("py", "subprocess.run(['bash', '-c', 'git archive HEAD'])", None),
            "a shell command's mode": ("py", "subprocess.run('git cat-file -s HEAD:a', shell=True)", CHECKOUT),
            "a script's mode": ("sh", "git cat-file --filters HEAD:a", CHECKOUT),
            "a script's listing": ("sh", "git ls-tree -r HEAD", CHECKOUT),
            "a shell function": ("sh", 'g() { git -C x "$@"; }\ng archive HEAD', None),
            "a shell array": ("sh", 'cmd=(git archive HEAD)\n"${cmd[@]}"', None),
            "a program a variable names": ("sh", '"$GIT" archive HEAD', None),
            "a PowerShell splat": ("ps1", "function g { & git @args }\ng archive HEAD", None),
            "a working tree written from a commit": ("sh", "git worktree add --detach x HEAD\ngit checkout HEAD", None),
            "a branch switched or files restored": ("sh", "git switch main\ngit restore --source HEAD -- .", None),
            "a command in a Markdown fence": ("md", "```bash\ngit archive HEAD\n```", None),
            "a grep list ending before --": ("py", "git.output(['grep', '-e', 'x'])", COMMITTED),
            "a value standing for options": (
                "py",
                "git.output(['grep', *verb, '-e', 'x', '--'])",
                CHECKOUT,
            ),
            "a value standing for an option": ("py", "git.output(['grep', verb, '-e', 'x', '--'])", COMMITTED),
            "a value standing for options in the pattern's place": (
                "py",
                "git.output(['grep', '-n', *verb, '--'])",
                CHECKOUT,
            ),
            "a lone - pattern": ("py", "git.output(['grep', '-n', '-', 'HEAD', '--'])", CHECKOUT),
            "--end-of-options": ("py", "git.output(['grep', '--end-of-options', '-x', 'HEAD', '--'])", CHECKOUT),
            "a script's grep": ("sh", "git grep -e x --", CHECKOUT),
            # A script's git that may write a patch reads as a checkout's bytes, whatever words follow it.
            "a script's diff": ("sh", "git diff main topic", CHECKOUT),
            "a script's diff-tree patch": ("sh", "git diff-tree -p main topic", CHECKOUT),
            "a script's diff-index patch": ("sh", "git diff-index -p --cached main", CHECKOUT),
            "a script's show of a blob": ("sh", "git show HEAD:a", CHECKOUT),
            "a script's log given a patch": ("sh", "git log -p", CHECKOUT),
            "a script's whatchanged given a patch": ("sh", "git whatchanged -p", CHECKOUT),
            "a script's format-patch": ("sh", "git format-patch main", CHECKOUT),
            "a PowerShell script's diff-tree patch": ("ps1", "git diff-tree -p main topic", CHECKOUT),
            # Words known to be git's read any subcommand NON_READER_SUBCOMMANDS does not name as a checkout's bytes.
            "a script's blame": ("sh", "git blame a", CHECKOUT),
            "a script's range-diff": ("sh", "git range-diff main...topic", CHECKOUT),
            "a script's stash shown as a patch": ("sh", "git stash show -p", CHECKOUT),
            "a script's reflog given a patch": ("sh", "git reflog -p", CHECKOUT),
            "a script's diff-files": ("sh", "git diff-files -p", CHECKOUT),
            "a PowerShell script's blame": ("ps1", "git blame a", CHECKOUT),
            "a git call's blame": ("py", "git_output('blame', commit)", CHECKOUT),
            "a git call's list after its arguments": ("py", "git_output(git, repository, ['blame', commit])", CHECKOUT),
            "a git call's tuple after its arguments": (
                "py",
                "git_output(git, repository, ('range-diff', commit, commit))",
                CHECKOUT,
            ),
            "a git call's list given by keyword": ("py", "git_output(git, words=['blame', commit])", CHECKOUT),
            "a git call's non-reader list after its arguments": (
                "py",
                "git_output(git, repository, ['status', '--porcelain'])",
                None,
            ),
            "a git client's list that opens with a revision": ("py", "git.output(['HEAD~1'])", None),
            # A list that is an operand of + is read as followed by unread words.
            "a diff-tree list joined to a patch's options": (
                "py",
                "git.output(['diff-tree'] + ['-p', '--textconv', commit])",
                CHECKOUT,
            ),
            "a diff-tree list joined to unread words": (
                "py",
                "git.output(['diff-tree', '-r', commit] + verb)",
                CHECKOUT,
            ),
            "a diff-tree list joined after unread words": ("py", "git.output(verb + ['diff-tree', commit])", CHECKOUT),
            "a log list joined to options": ("py", "git.output(['log'] + ['-p'])", CHECKOUT),
            "a cat-file list joined to options": ("py", "git.output(['cat-file'] + ['blob', commit])", CHECKOUT),
            "a rev-list list joined to options": ("py", "git.output(['rev-list'] + ['--objects', commit])", CHECKOUT),
            "a joined list given to no call": ("py", "words = ['diff-tree'] + verb", CHECKOUT),
            "a rev-list list joined after unread words": (
                "py",
                "git.output(verb + ['rev-list', '--objects'])",
                CHECKOUT,
            ),
            "a push list joined to options": ("py", "git.output(['push'] + verb)", None),
            "a list a client held in another name is given": (
                "py",
                "client.output(['range-diff', commit, commit])",
                None,
            ),
            "a list a git client's own reader is given": ("py", "git.commit_of(('range-diff', commit))", None),
            "a git call's list that opens with a revision": ("py", "git_output(git, ['HEAD~1', commit])", None),
            "a git client's range-diff": ("py", "git.output(['range-diff', 'main...topic'])", CHECKOUT),
            "a git client's stash shown as a patch": ("py", "git.run(('stash', 'show', '-p'))", CHECKOUT),
            "a shell command's reflog given a patch": ("py", "subprocess.run('git reflog -p', shell=True)", CHECKOUT),
            "a git call's diff-files": ("py", "run_git('diff-files', '-p')", CHECKOUT),
            "a script's subcommands that read no tree": ("sh", "git status --short\ngit rev-parse HEAD", None),
            "a git client's subcommand that reads no tree": ("py", "git.output(['rev-parse', commit])", None),
            "a git client's method that names its own subcommand": ("py", "git.commit_of('main')", None),
            # A non-reader git gives an option that writes a patch is one only given options NON_READER_OPTIONS names.
            "a git client's status given -v": ("py", "git.output(['status', '-v'])", CHECKOUT),
            "a git client's status given -vv": ("py", "git.output(['status', '--porcelain', '-vv'])", CHECKOUT),
            "a git client's commit given -v": ("py", "git.output(['commit', '-v', '-m', 'x'])", CHECKOUT),
            "a git client's add given -p": ("py", "git.output(['add', '-p'])", CHECKOUT),
            "a git client's checkout given -p": ("py", "git.run(['checkout', '-p', 'HEAD'])", CHECKOUT),
            "a git call's restore given -p": ("py", "git_output('restore', '-p')", CHECKOUT),
            "a status given an option the policy does not know": (
                "py",
                "git.output(['status', '--frobnicate'])",
                CHECKOUT,
            ),
            "a status given an abbreviated option": ("py", "git.output(['status', '--porc'])", CHECKOUT),
            "a commit given an unread starred value": ("py", "git.output(['commit', *verb, '-m', 'x'])", CHECKOUT),
            "a status given an option an f-string formats": ("py", "git.output(['status', f'--{mode}'])", CHECKOUT),
            "the status the repository runs": ("py", "git.output(['status', '--porcelain'])", None),
            "the add the repository runs": ("py", "git.output(['add', '-A', '--force'])", None),
            "the checkout the repository runs": ("py", "git.output(['checkout', '-q', '--detach', commit])", None),
            "the commit the repository runs": ("py", "git.output(['commit', '-q', '--no-verify', '-am', 'x'])", None),
            "the commit given its message spelled out": (
                "py",
                "git.output(['commit', '--quiet', '--message', 'x'])",
                None,
            ),
            "the restore the repository runs": ("py", "git.output(['restore', '--', 'a'])", None),
            "a commit given a message an f-string formats": ("py", "git.output(['commit', f'--message={mode}'])", None),
            # rev-list, ls-files, and config are non-readers only given options NON_READER_OPTIONS names.
            "a git client's rev-list given --objects": (
                "py",
                "git.output(['rev-list', '--objects', commit])",
                CHECKOUT,
            ),
            "a git client's rev-list given --objects-edge": (
                "py",
                "git.output(['rev-list', '--objects-edge', commit])",
                CHECKOUT,
            ),
            "a rev-list given an unread starred value": ("py", "git.output(['rev-list', *verb, commit])", CHECKOUT),
            "a git client's ls-files given a tree": (
                "py",
                "git.output(['ls-files', f'--with-tree={commit}'])",
                CHECKOUT,
            ),
            "a git client's config read from a blob": (
                "py",
                "git.output(['config', '--blob', f'{commit}:.gitmodules', '--list'])",
                CHECKOUT,
            ),
            "the rev-list the repository runs": (
                "py",
                "git.output(['rev-list', '--parents', '--ignore-missing', '--end-of-options', *verb, f'^{commit}'])",
                None,
            ),
            "the rev-list's count the repository runs": (
                "py",
                "git.output(['rev-list', '--count', '--first-parent', '--left-right', '--max-count=1', '--not', mode])",
                None,
            ),
            "the rev-list's skip the repository runs": (
                "py",
                "git.output(['rev-list', f'--skip={mode}', commit])",
                None,
            ),
            "the ls-files the repository runs": (
                "py",
                "git.output(['ls-files', '-z', '--cached', '--others', '--exclude-standard', '--full-name'])",
                None,
            ),
            "the ls-files of the index's stages the repository runs": (
                "py",
                "git.output(['ls-files', '-s', '-v'])",
                None,
            ),
            "the config the repository runs": (
                "py",
                "git.output(['config', '--local', '--get-all', '-z', 'a.b'])",
                None,
            ),
            "the config the repository writes": (
                "py",
                "git.output(['config', '--file', mode, '--add', 'a.b', 'c'])",
                None,
            ),
            "the config section the repository removes": (
                "py",
                "git.output(['config', '--local', '--remove-section', section])",
                None,
            ),
            "the config the repository lists": ("py", "git.output(['config', '--get', '--list'])", None),
            # Stated limits: a fast-import's stdin commands and a format's atoms are not read.
            "a fast-import's stdin commands": ("py", "git.output(['fast-import', '--quiet', '--cat-blob-fd=1'])", None),
            "a for-each-ref format's atoms": ("py", "git.output(['for-each-ref', '--format=%(raw)', 'refs/x/'])", None),
            "a branch format's atoms": ("py", "git.output(['branch', '--format=%(raw)'])", None),
            "a shell's rev-list given --objects": (
                "py",
                "subprocess.run('git rev-list --objects HEAD', shell=True)",
                None,
            ),
            # git gives the other non-readers no option that writes a file's bytes or lists a tree's entries.
            "a rev-parse given any words": ("py", "git.output(['rev-parse', '--frobnicate', *verb])", None),
            "a push given an unread starred value": ("py", "git.output(['push', '-q', *verb, 'fork'])", None),
            # A stated limit: a script's or shell's non-reader is read by its subcommand alone.
            "a script's status given -v": ("sh", "git status -v", None),
            "a shell command's add given -p": ("py", "subprocess.run('git add -p', shell=True)", None),
            # A stated limit: a list no git call is given that does not open with git is read only for a subcommand
            # READER_SUBCOMMANDS names.
            "a list no git call is given": ("py", "words = ['blame', commit]", None),
            "a list that opens with git, given to a runner": (
                "py",
                "subprocess.run(['git', 'blame', commit])",
                CHECKOUT,
            ),
            "a list that opens with git, given to no call": ("py", "words = ('git', 'range-diff', commit)", CHECKOUT),
            "a list that opens with git's path": ("py", "subprocess.run(['/usr/bin/git', 'blame', commit])", CHECKOUT),
            "a list that opens with git.exe": ("py", "subprocess.run(['git.exe', 'blame', commit])", CHECKOUT),
            "a list that opens with Git": ("py", "subprocess.run(['Git', 'blame', commit])", CHECKOUT),
            # git runs its dashed program, git-<name>, as `git <name>`.
            "a list that opens with git's dashed program": ("py", "subprocess.run(['git-blame', commit])", CHECKOUT),
            "a list that opens with git's dashed program, given to no call": (
                "py",
                "words = ('git-range-diff', commit)",
                CHECKOUT,
            ),
            "a runner's arguments that open with git": ("py", "runner('git', 'blame', commit)", None),
            "a subscript that opens with git": ("py", "kind = Literal['git', 'blame']", None),
            "a program's name before its command": ("py", "programs = [('Git', 'git'), ('GitHub CLI', 'gh')]", None),
            "a shell command's diff-index patch": (
                "py",
                "subprocess.run('git diff-index -p --cached main', shell=True)",
                CHECKOUT,
            ),
        }
        for label, (kind, code, given) in rows.items():
            name = f"limit.{kind}"
            text = python.format(code) if kind == "py" else f"{code}\n"
            if kind == "sh":
                text = f"#!/usr/bin/env bash\n{text}"
            readers = {} if given is None else {name: {MODULE_SCOPE if kind != "py" else "limit": given}}
            with self.subTest(label):
                self.assertEqual([], self.problems({name: text}, readers))

    def test_a_script_whose_git_cannot_be_read_is_named(self) -> None:
        self.assertEqual(
            ["broken.sh: cannot read the git it runs: not Bash the grammar reads (expected `fi`)"],
            self.problems({"broken.sh": "#!/usr/bin/env bash\nif then\n"}, {}),
        )

    def test_a_python_shell_command_the_grammar_refuses_is_named(self) -> None:
        tool = 'import subprocess\n\n\ndef run():\n    subprocess.run("echo \'unclosed", shell=True)\n'
        self.assertEqual(
            ["tool.py:5: cannot read the git it runs: not Bash the grammar reads (a single quote is not closed)"],
            self.problems({"tool.py": tool}, {}),
        )

    def test_a_module_after_one_whose_shell_command_is_refused_is_still_read(self) -> None:
        refused = 'import subprocess\n\n\ndef run():\n    subprocess.run("echo \'unclosed", shell=True)\n'
        problems = self.problems({"a.py": refused, "b.py": READERS}, {"b.py": {"export": CHECKOUT, "listing": ENTRIES}})
        self.assertEqual(2, len(problems), problems)
        self.assertTrue(problems[0].startswith("a.py:5: cannot read the git it runs: "), problems)
        self.assertTrue(
            problems[1].startswith("b.py:19 Snapshot.read reads a commit's tree with git cat-file,"), problems
        )

    def test_a_python_shell_command_that_starts_powershell_is_read_through_powershell(self) -> None:
        tool = (
            "import subprocess\n\n\ndef run():\n    subprocess.run(\"pwsh -Command 'git archive HEAD'\", shell=True)\n"
        )
        self.assertEqual([], self.problems({"tool.py": tool}, {"tool.py": {"run": CHECKOUT}}))
        self.assertTrue(self.problems({"tool.py": tool}, {}))

    def test_a_file_whose_git_cannot_be_read_has_no_entry_reported_as_stale(self) -> None:
        # Each file holds a valid entry of every table it can, and only the file itself is a problem.
        refused = 'import subprocess\n\n\ndef run():\n    subprocess.run("echo \'unclosed", shell=True)\n\n\n'
        module = f"FOLDERS = ('archive', 'folders')\n{GITHUB}"
        readers = {"tool.py": GITHUB_CATALOGUE["github.py"]}
        checks = {"tool.py": GITHUB_CHECKS["github.py"]}
        not_readers: dict[tuple[str, ...], str] = {("archive", "folders"): "a fixture's folders"}
        self.assertEqual([], self.problems({"tool.py": module}, readers, not_readers, checks))
        rows = {
            "a shell command the grammar refuses": (refused + module, "tool.py:5: cannot read the git it runs: "),
            "a module that does not parse": (f"{module}def broken(:\n", "tool.py does not parse: "),
        }
        for label, (text, opening) in rows.items():
            with self.subTest(label):
                problems = self.problems({"tool.py": text}, readers, not_readers, checks)
                self.assertEqual(1, len(problems), problems)
                self.assertTrue(problems[0].startswith(opening), problems)
        with self.subTest("a script the grammar refuses"):
            script = "#!/usr/bin/env bash\ngit archive HEAD\nif then\n"
            self.assertEqual(
                ["broken.sh: cannot read the git it runs: not Bash the grammar reads (expected `fi`)"],
                self.problems({"broken.sh": script}, {"broken.sh": {MODULE_SCOPE: CHECKOUT}}),
            )

    def test_an_unread_file_hides_no_other_file_s_stale_entry(self) -> None:
        files = {"broken.sh": "#!/usr/bin/env bash\nif then\n", "tool.py": READERS}
        readers = {"broken.sh": {MODULE_SCOPE: CHECKOUT}, "tool.py": {**CATALOGUE["tool.py"], "gone": ENTRIES}}
        checks = {"tool.py": {"listing": "check"}}
        self.assertEqual(
            [
                "broken.sh: cannot read the git it runs: not Bash the grammar reads (expected `fi`)",
                "tests/validation/tree_readers.py: TREE_READERS names tool.py gone, which reads no commit's tree; "
                "remove the entry",
                "tests/validation/tree_readers.py: CHECKED_READERS names tool.py listing, which reads no archive of a "
                "commit's tree; remove the entry",
                "tests/validation/tree_readers.py: NOT_READERS names the words ('archive', 'folders'), which no "
                "sequence spells; remove the entry",
            ],
            self.problems(files, readers, {("archive", "folders"): "a script holds no such sequence"}, checks),
        )

    def test_an_unread_command_carries_its_line_and_its_reason(self) -> None:
        error = UnreadCommand(5, "not Bash the grammar reads (why)")
        self.assertEqual((5, "not Bash the grammar reads (why)"), (error.line, error.reason))
        self.assertEqual("not Bash the grammar reads (why)", str(error))

    def test_suites_and_fixtures_are_not_read(self) -> None:
        reader = "def listing(git, commit):\n    return git.output(['ls-tree', commit])\n"
        files = {"test_tool.py": reader, "tests/fixtures/tool.py": reader, "conftest.py": reader}
        self.assertEqual([], self.problems(files, {}))


class GitHubTreeReaderFixtures(TreeReaderCase):
    """GitHub's endpoints that read a commit's tree, read from the text each string expression renders."""

    def test_a_catalogue_naming_each_github_reader_with_the_bytes_it_gives_passes(self) -> None:
        self.assertEqual([], self.problems({"github.py": GITHUB}, GITHUB_CATALOGUE, checks=GITHUB_CHECKS))

    def test_a_github_reader_the_catalogue_does_not_name_fails(self) -> None:
        readers = {"github.py": {**GITHUB_CATALOGUE["github.py"]}}
        del readers["github.py"]["Client.modes"]
        problems = self.problems({"github.py": GITHUB}, readers, checks=GITHUB_CHECKS)
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("github.py:22 Client.modes reads a commit's tree with GitHub's trees "))
        self.assertIn("TREE_READERS in tests/validation/tree_readers.py does not name", problems[0])
        self.assertNotIn("NOT_READERS", problems[0])

    def test_each_github_endpoint_gives_the_bytes_the_policy_names(self) -> None:
        # Each fails unnamed, so a kind dropped from the endpoints the policy reads fails here.
        rows = {
            "f'repos/{repository}/tarball/{commit}'": ("GitHub's tarball endpoint", CHECKOUT),
            "f'repos/{repository}/zipball/{commit}'": ("GitHub's zipball endpoint", CHECKOUT),
            "f'https://github.com/{owner}/{name}/archive/{commit}.tar.gz'": ("GitHub's archive download", CHECKOUT),
            "f'https://codeload.github.com/{repository}/tar.gz/{commit}'": ("GitHub's archive download", CHECKOUT),
            "f'repos/{repository}/contents/{path}?ref={commit}'": ("GitHub's contents endpoint", COMMITTED),
            "f'repos/{repository}/readme?ref={commit}'": ("GitHub's readme endpoint", COMMITTED),
            "f'repos/{repository}/git/blobs/{sha}'": ("GitHub's blobs endpoint", COMMITTED),
            "f'https://raw.githubusercontent.com/{repository}/{commit}/{path}'": ("GitHub's raw download", COMMITTED),
            "f'https://github.com/{owner}/{name}/raw/{commit}/{path}'": ("GitHub's raw download", COMMITTED),
            "f'repos/{repository}/git/trees/{commit}'": ("GitHub's trees endpoint", ENTRIES),
        }
        self.assertEqual({how for how, _ in rows.values()}, {how for how, _ in GITHUB_READS.values()})
        for endpoint, (how, given) in rows.items():
            module = {
                "tool.py": f"def read(client, repository, owner, name, commit, path, sha):\n    return {endpoint}\n"
            }
            with self.subTest(endpoint=endpoint):
                self.assertEqual([], self.problems(module, {"tool.py": {"read": given}}))
                wrong = COMMITTED if given != COMMITTED else ENTRIES
                self.assertEqual(1, len(self.problems(module, {"tool.py": {"read": wrong}})))
                unnamed = self.problems(module, {})
                self.assertEqual(1, len(unnamed), unnamed)
                self.assertIn(f"tool.py:2 read reads a commit's tree with {how}, which TREE_READERS", unnamed[0])

    def test_each_spelling_of_a_github_endpoint_is_read(self) -> None:
        rows = {
            "an f-string after a repository of one word": "f'repos/{repository}/contents/{path}'",
            "an f-string after an owner and a name": "f'repos/{owner}/{name}/contents/{path}'",
            "a string literal": "'repos/o/r/contents/README.md'",
            "a URL": "f'https://api.github.com/repos/{repository}/contents/{path}'",
            "a % of a literal": "'repos/%s/contents/%s' % (repository, path)",
            "a + of literals": "'repos/' + repository + '/contents/' + path",
            "a .format of a literal": "'repos/{}/contents/{}'.format(repository, path)",
            "an item of gh api's words": "['gh', 'api', '-H', 'Accept: x', f'repos/{repository}/contents/{path}']",
            "a query and no path": "f'repos/{repository}/contents?ref={commit}'",
        }
        for label, endpoint in rows.items():
            module = {"tool.py": f"def read(repository, owner, name, path, commit):\n    return {endpoint}\n"}
            with self.subTest(label):
                self.assertEqual([], self.problems(module, {"tool.py": {"read": COMMITTED}}))
                problems = self.problems(module, {})
                self.assertEqual(1, len(problems), problems)
                self.assertIn("read reads a commit's tree with GitHub's contents endpoint", problems[0])

    def test_paths_that_name_no_tree_reading_endpoint_are_not_read(self) -> None:
        rows = (
            "f'repos/{repository}/pulls/{number}/files'",
            "f'repos/{repository}/compare/{base}...{head}'",
            "f'repos/{repository}/commits/{sha}/contents'",
            "'raw.githubusercontent.com'",
            "f'myrepos/{repository}/tarball/{commit}'",
            "f'repos/{repository}/tarballs/{commit}'",
        )
        for endpoint in rows:
            module = {"tool.py": f"def read(repository, number, base, head, sha, commit):\n    return {endpoint}\n"}
            with self.subTest(endpoint=endpoint):
                self.assertEqual([], self.problems(module, {}))

    def test_an_archive_gives_the_committed_bytes_only_in_a_scope_that_calls_its_check(self) -> None:
        unchecked = GITHUB.replace("    verify_tarball(target, tree)\n", "    return tree\n")
        problems = self.problems({"github.py": unchecked}, GITHUB_CATALOGUE, checks=GITHUB_CHECKS)
        self.assertEqual(2, len(problems), problems)
        self.assertTrue(problems[0].startswith("github.py:11 fetch reads checkout bytes of a commit's tree, "))
        self.assertIn("promises committed", problems[0])
        self.assertTrue(problems[1].startswith("github.py fetch does not call 'verify_tarball' by its name, "))
        with self.subTest("an archive with no check named gives a checkout's bytes"):
            problems = self.problems({"github.py": GITHUB}, GITHUB_CATALOGUE)
            self.assertEqual(1, len(problems), problems)
            self.assertIn("fetch reads checkout bytes of a commit's tree", problems[0])
            readers = {"github.py": {**GITHUB_CATALOGUE["github.py"], "fetch": CHECKOUT}}
            self.assertEqual([], self.problems({"github.py": GITHUB}, readers))
        with self.subTest("git archive is held by its check too"):
            module = "def check(target):\n    pass\n\n\ndef export(git, target):\n    git.output(['archive', 'HEAD'])\n"
            readers = {"tool.py": {"export": COMMITTED}}
            checks = {"tool.py": {"export": "check"}}
            self.assertEqual(2, len(self.problems({"tool.py": module}, readers, checks=checks)))
            checked = f"{module}    check(target)\n"
            self.assertEqual([], self.problems({"tool.py": checked}, readers, checks=checks))

    def test_a_check_its_module_does_not_define_or_calls_by_another_name_does_not_hold_the_archive(self) -> None:
        rows = {
            "a check imported from another module": GITHUB.replace(
                "def verify_tarball(target, tree):\n    return None\n", "from checks import verify_tarball\n"
            ),
            "a check called as a method": GITHUB.replace("    verify_tarball(target", "    self.verify_tarball(target"),
            "a check called in another scope": GITHUB.replace(
                "    verify_tarball(target, tree)\n", "    return tree\n"
            ).replace("    return None\n", "    return verify_tarball(target, tree)\n"),
        }
        for label, module in rows.items():
            with self.subTest(label):
                problems = self.problems({"github.py": module}, GITHUB_CATALOGUE, checks=GITHUB_CHECKS)
                self.assertEqual(2, len(problems), problems)
                self.assertIn("fetch does not call 'verify_tarball' by its name", problems[1])

    def test_a_check_named_for_a_scope_that_reads_no_archive_fails(self) -> None:
        checks = {"github.py": {**GITHUB_CHECKS["github.py"], "Client.modes": "verify_tarball", "gone": "check"}}
        self.assertEqual(
            [
                "tests/validation/tree_readers.py: CHECKED_READERS names github.py Client.modes, which reads no "
                "archive of a commit's tree; remove the entry",
                "tests/validation/tree_readers.py: CHECKED_READERS names github.py gone, which reads no archive of a "
                "commit's tree; remove the entry",
            ],
            self.problems({"github.py": GITHUB}, GITHUB_CATALOGUE, checks=checks),
        )

    def test_the_policy_s_own_text_is_read_for_endpoints(self) -> None:
        name = "tests/validation/tree_readers.py"
        policy = "NOT_READERS = {}\nENDPOINT = 'repos/o/r/tarball/HEAD'\n"
        problems = self.problems({name: policy}, {})
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith(f"{name}:2 ENDPOINT reads a commit's tree with GitHub's tarball "))
        with self.subTest("a NOT_READERS entry never excuses an endpoint"):
            words = ("repos/o/r/tarball/HEAD",)
            problems = self.problems({"tool.py": f"ENDPOINT = {words!r}\n"}, {}, {words: "never reaches GitHub"})
            self.assertEqual(1, len(problems), problems)
            self.assertTrue(problems[0].startswith("tool.py:1 ENDPOINT reads a commit's tree with GitHub's tarball "))

    def test_each_github_stated_limit_reads_as_its_docstring_says(self) -> None:
        # Each passes unread, or with the bytes its entry names.
        python = "import subprocess\n\n\ndef limit(client, repository, kind, commit, path):\n    {}\n"
        rows = {
            "an endpoint read where a constant holds it": (
                "py",
                "return client.json(['api', ENDPOINT])\n\n\nENDPOINT = 'repos/o/r/contents/a'",
                {"ENDPOINT": COMMITTED},
            ),
            "an endpoint held in bytes": ("py", "return b'repos/o/r/tarball/HEAD'", None),
            "an endpoint joined by str.join": ("py", "return '/'.join(['repos', repository, 'tarball', commit])", None),
            "an endpoint a helper builds": ("py", "return endpoint(repository, 'tarball', commit)", None),
            "a kind only a value names": ("py", "return f'repos/{repository}/{kind}/{commit}'", None),
            "a contents read of a folder": ("py", "return f'repos/{repository}/contents/skills'", {"limit": COMMITTED}),
            "a gh release download": ("py", "subprocess.run(['gh', 'release', 'download', '--archive=zip'])", None),
            "a gh repo clone": ("py", "subprocess.run(['gh', 'repo', 'clone', repository])", None),
            "an endpoint in a Bash script": ("sh", "gh api repos/o/r/tarball/HEAD > tree.tar", None),
            "an endpoint in a PowerShell script": ("ps1", "gh api repos/o/r/tarball/HEAD", None),
            "an endpoint in a Markdown fence": ("md", "```bash\ngh api repos/o/r/tarball/HEAD\n```", None),
            "a repository path a name holds": ("py", "return f'{base}/contents/{path}'", None),
            "a repository path a name holds, then a +": ("py", "return base + f'/contents/{path}'", None),
            "a file read through GraphQL": (
                "py",
                "return client.json(['api', 'graphql', '-f', 'query=query($e: String!) "
                "{ repository(owner: $o, name: $r) { object(expression: $e) { ... on Blob { text } } } }'])",
                None,
            ),
            "a file read through a blob page's raw view": (
                "py",
                "return f'https://github.com/{repository}/blob/{commit}/{path}?raw=true'",
                None,
            ),
        }
        for label, (kind, code, scopes) in rows.items():
            name = f"limit.{kind}"
            text = python.format(code) if kind == "py" else f"{code}\n"
            if kind == "sh":
                text = f"#!/usr/bin/env bash\n{text}"
            with self.subTest(label):
                self.assertEqual([], self.problems({name: text}, {} if scopes is None else {name: scopes}))
        call = "    verify_tarball(target, tree)\n"
        download = "    client.download(['api', f'repos/{repository}/tarball/{commit}'], target)\n"
        checks = {
            "a check given other values": GITHUB.replace(call, "    verify_tarball(None, None)\n"),
            "a check in a branch that never runs": GITHUB.replace(
                call, "    if False:\n        verify_tarball(target, tree)\n"
            ),
            "a check before the download": GITHUB.replace(call, "").replace(download, call + download),
            "a second archive beside the one it checks": GITHUB.replace(
                download, download + "    client.download(['api', f'repos/{repository}/zipball/{commit}'], target)\n"
            ),
        }
        for label, module in checks.items():
            with self.subTest(f"a check is held by the name its scope calls: {label}"):
                self.assertNotEqual(GITHUB, module)
                self.assertEqual([], self.problems({"github.py": module}, GITHUB_CATALOGUE, checks=GITHUB_CHECKS))


class GrepGrammarTests(unittest.TestCase):
    """The policy reads git grep's option grammar from ejryan89-skill-core's git_client, its one home, so a valued
    option taught there is taught to the policy."""

    def test_the_policy_reads_git_grep_s_grammar_from_git_client(self) -> None:
        for name in (
            "GREP_VALUED_LONG",
            "GREP_VALUED_SHORT",
            "GREP_PATTERN_SHORT",
            "GREP_OPTIONAL_SHORT",
            "GREP_GROUPS",
        ):
            with self.subTest(name=name):
                self.assertIs(getattr(git_client, name), getattr(tree_readers, name))


# Each shape of a diff's words, as a list literal in a function of its own, with the bytes the policy reads it as
# giving: a patch gives the committed bytes only where it compares two commits' trees with no textconv or external
# diff driver, and a checkout's bytes in every other shape, one the policy cannot place included; a listing gives
# entries whatever it compares.
OFF = "'--no-textconv', '--no-ext-diff', "
# git show of a commit writes its patch, through textconv unless given --no-textconv; of `<revision>:<path>`, the
# blob's bytes. log and whatchanged list commits unless asked for a patch, and format-patch always writes one.
LOG_SHAPES = {
    "show of a commit": ("['show', 'HEAD']", CHECKOUT),
    "show of a commit a value names": ("['show', commit]", CHECKOUT),
    "show with no object, of HEAD": ("['show']", CHECKOUT),
    "show of a commit with no textconv or external driver": (
        "['show', '--no-textconv', '--no-ext-diff', 'HEAD']",
        COMMITTED,
    ),
    "show of a commit given --textconv last": (
        "['show', '--no-textconv', '--textconv', '--no-ext-diff', 'HEAD']",
        CHECKOUT,
    ),
    "show of a commit given an option the policy does not know": (
        "['show', '--no-textconv', '--no-ext-diff', '--frobnicate', 'HEAD']",
        CHECKOUT,
    ),
    "show of a commit given an unread starred value": (
        "['show', '--no-textconv', '--no-ext-diff', *options, 'HEAD']",
        CHECKOUT,
    ),
    "show of a commit with no patch": ("['show', '-s', '--format=%H', 'HEAD']", ENTRIES),
    "show of a commit's names": ("['show', '--name-only', 'HEAD']", ENTRIES),
    "show of a commit's names given a patch": ("['show', '--name-only', '-p', 'HEAD']", CHECKOUT),
    "show of a blob": ("['show', 'HEAD:a.py']", COMMITTED),
    "show of a blob an f-string that opens with text names": ("['show', f'HEAD:{path}']", COMMITTED),
    "show of a blob an f-string that opens with a value names": ("['show', f'{commit}:{path}']", COMMITTED),
    "show of a blob after a reflog entry": ("['show', 'HEAD@{1}:a.py']", COMMITTED),
    # A colon inside a `{...}` group is part of the revision, so the object is a commit.
    "show of a reflog entry at a time": ("['show', 'HEAD@{yesterday 10:00}']", CHECKOUT),
    "show of the commit a message search names": ("['show', 'main^{/fix: a typo}']", CHECKOUT),
    "show of the commit a message search names, with no textconv or external driver": (
        "['show', '--no-textconv', '--no-ext-diff', 'main^{/fix: a typo}']",
        COMMITTED,
    ),
    "show given an option an f-string formats": (
        "['show', '--no-textconv', '--no-ext-diff', f'--{path}', 'HEAD']",
        CHECKOUT,
    ),
    "show's names given an option an f-string formats": ("['show', '--name-only', f'--{path}', 'HEAD']", CHECKOUT),
    "show of a blob and a commit": ("['show', 'HEAD:a.py', 'HEAD']", CHECKOUT),
    "show of the index's blob": ("['show', ':a.py']", CHECKOUT),
    "show of the index's blob with no textconv or external driver": (f"['show', {OFF}':a.py']", CHECKOUT),
    "show of an index stage's blob": ("['show', ':0:a.py']", CHECKOUT),
    "show of the commit a search of messages names": ("['show', ':/fix: a typo']", CHECKOUT),
    "show of the commit a search of messages names, with no textconv or external driver": (
        f"['show', {OFF}':/fix: a typo']",
        COMMITTED,
    ),
    # F002: --end-of-options leaves each word after it an object.
    "show of a blob after the end of options": ("['show', '--end-of-options', 'HEAD:a.py']", COMMITTED),
    "show of a commit after the end of options": ("['show', '--end-of-options', 'HEAD']", CHECKOUT),
    "show of a blob given an abbreviated option": ("['show', '--textc', 'HEAD:a.py']", CHECKOUT),
    "log's listing": ("['log', '--format=%H', f'{base}..{head}']", ENTRIES),
    "log with no option": ("['log']", ENTRIES),
    "log's names": ("['log', '--name-only', 'main']", ENTRIES),
    "log given an option an f-string formats": ("['log', f'--{path}', 'main']", CHECKOUT),
    "log's listing given a format an f-string formats": ("['log', f'--format={path}', 'main']", ENTRIES),
    "log given an option an f-string names before its value": ("['log', f'--{path}=x', 'main']", CHECKOUT),
    "log's listing given an unread starred value": ("['log', '--format=%H', *options, 'main']", CHECKOUT),
    "log of the commits that delete a path": (
        "['log', '--format=%H', '--diff-filter=D', '--no-renames', f'{base}..{head}', '--', path]",
        ENTRIES,
    ),
    "log's fields": ("['log', '-z', '--no-merges', '--format=%H%x00%s%x00%B', f'{base}..{head}']", ENTRIES),
    "log of the first parents, oldest first": (
        "['log', '--first-parent', '--reverse', '-z', '--no-show-signature', '--format=%H%x00%s', f'{base}..{head}']",
        ENTRIES,
    ),
    "log's patch": ("['log', '-p', 'main']", CHECKOUT),
    "log's patch, spelled out": ("['log', '--patch', 'main']", CHECKOUT),
    "log's patch with no textconv or external driver": (
        "['log', '-p', '--no-textconv', '--no-ext-diff', 'main']",
        CHECKOUT,
    ),
    "log's patch with three lines of context": ("['log', '-U3', 'main']", CHECKOUT),
    "log given an option the policy does not know": ("['log', '--frobnicate', 'main']", CHECKOUT),
    "log given an unread starred value": ("['log', *options, 'main']", CHECKOUT),
    "whatchanged's listing": ("['whatchanged', 'main']", ENTRIES),
    "whatchanged's patch": ("['whatchanged', '-p', 'main']", CHECKOUT),
    "format-patch with no option": ("['format-patch', 'main..topic']", CHECKOUT),
    "format-patch": ("['format-patch', '--stdout', 'main..topic']", CHECKOUT),
    "format-patch with no textconv or external driver": (
        "['format-patch', '--no-textconv', '--no-ext-diff', '--stdout', 'main..topic']",
        CHECKOUT,
    ),
}
DIFF_SHAPES = {
    "two revisions": (f"['diff', {OFF}'main', 'topic', '--']", COMMITTED),
    "a two-dot range": (f"['diff', {OFF}'main..topic', '--']", COMMITTED),
    "a three-dot range": (f"['diff', {OFF}'main...topic', '--']", COMMITTED),
    "an f-string range that opens with text": (f"['diff', {OFF}f'v{{n}}...topic', '--', path]", COMMITTED),
    "one revision, against the working tree": (f"['diff', {OFF}'main', '--']", CHECKOUT),
    "no revision, the index against the working tree": (f"['diff', {OFF}'--']", CHECKOUT),
    "the index against a revision": (f"['diff', {OFF}'--cached', 'main', '--']", CHECKOUT),
    "the index, staged": (f"['diff', {OFF}'--staged', 'main', '--']", CHECKOUT),
    "a merge base against the working tree": (f"['diff', {OFF}'--merge-base', 'main', '--']", CHECKOUT),
    "two files": (f"['diff', {OFF}'--no-index', 'a', 'b', '--']", CHECKOUT),
    "the index's blob against a commit's": (f"['diff', {OFF}':a.py', 'HEAD:a.py', '--']", CHECKOUT),
    "an index stage's blob against a commit's": (f"['diff', {OFF}':2:a.py', 'HEAD:a.py', '--']", CHECKOUT),
    "the commits searches of messages name": (f"['diff', {OFF}':/fix', ':/feat', '--']", COMMITTED),
    "a listing beside an option the policy does not know": (
        "['diff', '--name-only', '--frobnicate', 'main', 'topic', '--']",
        CHECKOUT,
    ),
    "a listing beside an abbreviated option": ("['diff', '--name-status', '--textc', 'main', 'topic', '--']", CHECKOUT),
    "diff-tree's listing beside an option the policy does not know": (
        "['diff-tree', '--name-only', '--frobnicate', 'main', 'topic']",
        CHECKOUT,
    ),
    "two revisions with no -- after them": (f"['diff', {OFF}'main', 'topic']", CHECKOUT),
    "textconv left on": ("['diff', '--no-ext-diff', 'main', 'topic', '--']", CHECKOUT),
    "the external driver left on": ("['diff', '--no-textconv', 'main', 'topic', '--']", CHECKOUT),
    "textconv turned off, then on again": (f"['diff', {OFF}'--textconv', 'main', 'topic', '--']", CHECKOUT),
    "a name in a revision's place": (f"['diff', {OFF}'main', head, '--']", CHECKOUT),
    "an f-string that opens with a value": (f"['diff', {OFF}f'{{base}}...topic', '--']", CHECKOUT),
    "names between --end-of-options and --": (f"['diff', {OFF}'--end-of-options', base, head, '--']", COMMITTED),
    "a range a value-first f-string holds, between the markers": (
        f"['diff', {OFF}'--end-of-options', f'{{base}}...HEAD', '--']",
        COMMITTED,
    ),
    "names after --end-of-options with no -- after them": (f"['diff', {OFF}'--end-of-options', base, head]", CHECKOUT),
    "a revision behind an unread starred value": (f"['diff', {OFF}*options, 'main', 'topic', '--']", CHECKOUT),
    "diff-tree given an unread starred value": ("['diff-tree', *options, 'main', 'topic', '--']", CHECKOUT),
    "diff-index given an unread starred value": ("['diff-index', *options, 'main', '--']", CHECKOUT),
    # A word the policy cannot read before the end of options may be any option, so the bytes are a checkout's.
    "the names of the files beside an unread starred value": (
        "['diff', '--name-only', *options, 'main', 'topic']",
        CHECKOUT,
    ),
    "diff-tree given an option an f-string formats": ("['diff-tree', f'--{n}', 'main', 'topic']", CHECKOUT),
    # A stated limit: a caller that passes an option's text as a value in a revision's or path's place is read as that
    # revision or path, since git refuses a ref or object name that opens with `-`.
    "the names of the files between two values in the revisions' places": (
        "['diff', '--name-only', base, head, '--']",
        ENTRIES,
    ),
    "the names of the files from a range an f-string that opens with a value formats": (
        "['diff', '--name-only', f'{base}...{head}', '--']",
        ENTRIES,
    ),
    "diff-index given an option an f-string formats": ("['diff-index', f'--{n}', 'main']", CHECKOUT),
    "the names of the files beside an option an f-string formats": (
        "['diff', '--name-only', f'--{n}', 'main', 'topic', '--']",
        CHECKOUT,
    ),
    "an option that takes the next word, before one revision": (f"['diff', {OFF}'-S', 'word', 'main', '--']", CHECKOUT),
    "a long option that takes the next word": (f"['diff', {OFF}'--output', 'out.txt', 'main', '--']", CHECKOUT),
    "an abbreviation of --cached": (f"['diff', {OFF}'--cach', 'main', '--']", CHECKOUT),
    # The policy reads only the options it knows, so any other option word, a prefix of a known one included, leaves
    # the shape unplaced.
    "an abbreviated --textconv after the negations": (f"['diff', {OFF}'--textc', 'main', 'topic', '--']", CHECKOUT),
    "an abbreviated --ext-diff after the negations": (f"['diff', {OFF}'--ext-d', 'main', 'topic', '--']", CHECKOUT),
    "--ws-error-highlight and the value it takes": (
        f"['diff', {OFF}'--ws-error-highlight', 'all', 'main', '--']",
        CHECKOUT,
    ),
    "a --stat-width and the value it takes": (f"['diff', {OFF}'--stat-width', '80', 'main', '--']", CHECKOUT),
    "an option the policy does not know": (f"['diff', {OFF}'--frobnicate', 'main', 'topic', '--']", CHECKOUT),
    "an option it does not know, given its value by =": (
        f"['diff', {OFF}'--ws-error-highlight=all', 'main', 'topic', '--']",
        CHECKOUT,
    ),
    "a short option it does not know": (f"['diff', {OFF}'-Q', 'main', 'topic', '--']", CHECKOUT),
    "diff-tree given an abbreviated --patch": ("['diff-tree', '--pat', 'main', 'topic', '--']", CHECKOUT),
    "the options the repository's own patches pass, between two revisions": (
        "['diff', '-U0', '--text', '--inter-hunk-context=0', '--no-renames', '--no-color', '--find-renames', "
        f"'--src-prefix=a/', '--dst-prefix=b/', '--submodule=short', '--unified=3', '-z', {OFF}'main', 'topic', '--']",
        COMMITTED,
    ),
    "the options after --end-of-options are revisions": (
        f"['diff', {OFF}'--end-of-options', '--cached', 'main', '--']",
        COMMITTED,
    ),
    "the names of the files two revisions change": ("['diff', '--name-only', 'main', 'topic']", ENTRIES),
    "the status of each file against the working tree": ("['diff', '--name-status', 'main']", ENTRIES),
    "raw entries": ("['diff', '--raw', '--no-abbrev', base, head]", ENTRIES),
    "diff-tree's entries": ("['diff-tree', '-r', '-z', '--raw', commit]", ENTRIES),
    "diff-tree's patch of one commit": ("['diff-tree', '-p', 'main', '--']", COMMITTED),
    "diff-tree's patch of two trees": ("['diff-tree', '-p', 'main', 'topic', '--']", COMMITTED),
    "diff-tree's patch asked for by its context lines": ("['diff-tree', '-U0', 'main', 'topic', '--']", COMMITTED),
    "diff-tree's patch with no tree-ish": ("['diff-tree', '-p', '--']", CHECKOUT),
    "diff-tree's patch through textconv": ("['diff-tree', '-p', '--textconv', 'main', 'topic', '--']", CHECKOUT),
    "diff-tree's patch from its standard input": ("['diff-tree', '-p', '--stdin']", CHECKOUT),
    # diff-index compares a tree with the index or the working tree, never two commits' trees.
    "diff-index's patch against the index": ("['diff-index', '-p', '--cached', 'main', '--']", CHECKOUT),
    "diff-index --cached given two revisions": ("['diff-index', '-p', '--cached', 'main', 'topic', '--']", CHECKOUT),
    "diff-index given two words and no --cached": ("['diff-index', '-p', 'main', 'topic', '--']", CHECKOUT),
    # A listing gives entries only where git drops the patch: --name-only and --name-status always, and --raw, or the
    # plumbing's default, only beside options that never ask for one.
    "a raw listing with a patch": (f"['diff', '--raw', '-p', {OFF}'main', 'topic', '--']", COMMITTED),
    "diff-tree's raw listing with a patch": ("['diff-tree', '--raw', '-p', 'main', 'topic', '--']", COMMITTED),
    "diff-tree's binary patch": ("['diff-tree', '--binary', 'main', 'topic', '--']", COMMITTED),
    "diff-tree's word diff": ("['diff-tree', '--word-diff', 'main', 'topic', '--']", COMMITTED),
    "a raw listing beside an option that never asks for a patch": (
        "['diff', '--raw', '--no-renames', 'main', 'topic']",
        ENTRIES,
    ),
    "the names of the files beside a patch": ("['diff', '--name-only', '-p', 'main', 'topic']", ENTRIES),
    # The revision-count edges.
    "diff-tree given three tree-ish words": ("['diff-tree', '-p', 'main', 'topic', 'next', '--']", CHECKOUT),
    "a range beside a revision": (f"['diff', {OFF}'main..topic', 'next', '--']", CHECKOUT),
    # An f-string that opens with a `-` may render any option, so it is never read as the one its text spells.
    "an f-string whose text opens with a -": (
        "['diff', f'--no-textconv', '--no-ext-diff', 'main', 'topic', '--']",
        CHECKOUT,
    ),
    "diff-index's patch against the working tree": ("['diff-index', '-p', 'main', '--']", CHECKOUT),
}


class DiffShapeTests(TreeReaderCase):
    """git diff, diff-tree, and diff-index read a commit's tree, with the bytes the shape of their words gives."""

    def test_each_shape_of_a_log_or_show_s_words_gives_its_bytes(self) -> None:
        for label, (words, given) in LOG_SHAPES.items():
            with self.subTest(label):
                module = f"def read(base, head, commit, path, options):\n    return {words}\n"
                problems = self.problems({"tool.py": module}, {"tool.py": {"read": given}})
                self.assertEqual([], problems)

    def test_each_shape_of_a_diff_s_words_gives_its_bytes(self) -> None:
        for label, (words, given) in DIFF_SHAPES.items():
            with self.subTest(label):
                module = f"def compare(base, head, commit, path, n, options):\n    return {words}\n"
                problems = self.problems({"tool.py": module}, {"tool.py": {"compare": given}})
                self.assertEqual([], problems)

    def test_a_starred_tuple_the_module_binds_or_imports_is_read_as_its_words(self) -> None:
        options = "OPTIONS = ('--no-color', '--no-ext-diff', '--no-textconv')\n"
        call = "def compare(base, head):\n    return ['diff', *OPTIONS, '--end-of-options', base, head, '--']\n"
        imported = {"scripts/options.py": options, "scripts/tool.py": "from options import OPTIONS\n\n\n" + call}
        cases = {
            "bound in the module": ({"scripts/tool.py": options + "\n\n" + call}, COMMITTED),
            "imported from a module beside it": (imported, COMMITTED),
            "imported from a module the scan does not read": (
                {"scripts/tool.py": imported["scripts/tool.py"]},
                CHECKOUT,
            ),
            "imported from a module in another folder": (
                {"other/options.py": options, "scripts/tool.py": imported["scripts/tool.py"]},
                CHECKOUT,
            ),
            "bound twice": ({"scripts/tool.py": options + options + "\n\n" + call}, CHECKOUT),
            "bound with an annotation": (
                {"scripts/tool.py": "OPTIONS: tuple[str, ...] = " + options.partition(" = ")[2] + "\n\n" + call},
                COMMITTED,
            ),
            "added to after its binding": (
                {"scripts/tool.py": options + "OPTIONS += ('--textconv',)\n\n\n" + call},
                CHECKOUT,
            ),
            "imported by a relative import": (
                {"scripts/options.py": options, "scripts/tool.py": "from .options import OPTIONS\n\n\n" + call},
                CHECKOUT,
            ),
            "imported under another name": (
                {
                    "scripts/options.py": options,
                    "scripts/tool.py": "from options import OPTIONS as FLAGS\n\n\n" + call.replace("OPTIONS", "FLAGS"),
                },
                COMMITTED,
            ),
            # A stated limit: a binding no syntax of the module shows is not read.
            "rebound through globals()": (
                {"scripts/tool.py": options + "globals()['OPTIONS'] = ('--textconv',)\n\n\n" + call},
                COMMITTED,
            ),
            "bound to anything but a literal of strings": (
                {"scripts/tool.py": "OPTIONS = ('--no-ext-diff', TEXTCONV)\n\n\n" + call},
                CHECKOUT,
            ),
            **{
                label: ({"scripts/tool.py": text + "\n\n" + call}, CHECKOUT)
                for label, text in STARRED_REBINDINGS.items()
            },
            **{
                label: ({"scripts/tool.py": options + "\n\n" + call.replace(*change)}, CHECKOUT)
                for label, change in STARRED_SHADOWS.items()
            },
            "imported, then rebound in the importing module": (
                {
                    "scripts/options.py": options,
                    "scripts/tool.py": "from options import OPTIONS\n\nif ready:\n    OPTIONS = ()\n\n\n" + call,
                },
                CHECKOUT,
            ),
            "imported beside an import of every name of another module": (
                {
                    "scripts/options.py": options,
                    "scripts/tool.py": "from options import OPTIONS\nfrom flags import *\n\n\n" + call,
                },
                CHECKOUT,
            ),
            "imported from a module that rebinds it": (
                {
                    "scripts/options.py": options + "\n\ndef widen():\n    global OPTIONS\n    OPTIONS = ()\n",
                    "scripts/tool.py": imported["scripts/tool.py"],
                },
                CHECKOUT,
            ),
        }
        for label, (files, given) in cases.items():
            with self.subTest(label):
                self.assertEqual([], self.problems(files, {"scripts/tool.py": {"compare": given}}))

    def test_a_diff_tuple_its_module_splices_is_read_where_it_is_spliced(self) -> None:
        module = (
            "DIFF = ('diff', '-U0', '--no-ext-diff', '--no-textconv')\n\n\n"
            "def removed(commit, paths):\n    return [*DIFF, '--end-of-options', f'{commit}^', commit, '--', *paths]\n"
        )
        self.assertEqual([], self.problems({"tool.py": module}, {"tool.py": {"removed": COMMITTED}}))
        alone = "DIFF = ('diff', '-U0', '--no-ext-diff', '--no-textconv')\n"
        self.assertEqual([], self.problems({"tool.py": alone}, {"tool.py": {"DIFF": CHECKOUT}}))

    def test_a_diff_tuple_spliced_into_a_call_that_names_git_is_read_at_the_call(self) -> None:
        module = (
            "DIFF = ('diff', '-U0', '--no-ext-diff', '--no-textconv')\n\n\n"
            "def removed(git, base, head):\n    return git(*DIFF, '--end-of-options', base, head, '--')\n"
        )
        self.assertEqual([], self.problems({"tool.py": module}, {"tool.py": {"removed": COMMITTED}}))

    def test_a_diff_tuple_starred_only_where_the_policy_reads_no_words_is_a_reader_of_its_own(self) -> None:
        # A call that names no git is no splice the policy reads, so the tuple's own words are what it reads.
        module = (
            "DIFF = ('diff', '-U0', '--no-ext-diff', '--no-textconv')\n\n\n"
            "def removed(helper, commit):\n    return helper(*DIFF, commit)\n"
        )
        self.assertEqual([], self.problems({"tool.py": module}, {"tool.py": {"DIFF": CHECKOUT}}))
