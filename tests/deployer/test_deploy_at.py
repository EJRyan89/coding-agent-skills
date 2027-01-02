"""deploy.py --at <ref>: a commit of the checkout deployed from its exported tree, with the checkout's HEAD unmoved."""

from __future__ import annotations

import ast
import io
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import private_folder
from git_client import GitError
from harness import (
    DEPLOY_COMMAND,
    REPOSITORY_ROOT,
    SOURCE_ID,
    DeployerTestCase,
    Result,
    forward,
    git,
    make_directory_link,
    recorded_temporary_directories,
)
from test_installed_update import latest_release
from test_private_folder import recording_temporary_folders
from test_special_files import make_fifo

from deployer import fsops, hashing, platform_support, render, source_ref
from deployer.errors import DeployError, SourceRefusal
from deployer.source import SOURCE_JSON_REMEDY

# The last line of a refusal that --at's own context gives a step, written out here rather than read from the deployer.
SEE_EARLIER_COMMIT = 'See "Deploying an earlier commit" in docs/recovery.md.'


def commit_step(commit: str) -> str:
    """The step a refusal of the files --at exported ends with, written out here rather than read from the deployer."""
    return (
        f"The refused files are commit {commit}'s, which no change to the checkout reaches; name with --at another "
        "commit, one the deployer at this checkout's HEAD accepts, since it may refuse what an older deployer accepted."
    )


# The prefix of the directory --at reads a commit's attributes through, apart from the export's.
ATTRIBUTE_INDEX_PREFIX = "deploy-at-attributes-"
# The deployer's modules whose refusals the --at export path reaches through source.discover, plan's shared-asset and
# ownership checks, and rendering, where every refusal of the tree's content must be a SourceRefusal.
REACHED_MODULES = (
    "deployer/source.py",
    "deployer/plan.py",
    "deployer/render.py",
    "deployer/names.py",
    "deployer/hashing.py",
)
# Each raise site among them that stays a plain DeployError, by its module, its innermost function, and its last line
# as written, with why it is not of the tree's content, so --at keeps its step.
# Stated limits, none of which these modules write: the guard reads DeployError and state_files.is_present by those
# names where they are called, so it does not see an alias such as `DeployError as E`, a subclass of DeployError other
# than SourceRefusal, functools.partial, `type(exc)(...)`, a bare `raise DeployError`, `is_present` imported bare, or
# a refusal another module's helper builds, and a second plain site with the function and step of an entry below is
# taken for that entry.
NOT_CONTENT = {
    (
        "deployer/source.py",
        "is_linked_worktree",
        "'Put back the gitdir line Git wrote there, or deploy from a fresh clone.'",
    ): "a .git file Git wrote in the clone, which --at reads in the clone",
    (
        "deployer/source.py",
        "reject_linked_worktree",
        "'Deploy from the main checkout on main instead. See docs/parallel-sessions.md.'",
    ): "where the checkout lies, not what the tree holds",
    (
        "deployer/source.py",
        "_reject_links",
        "COMPLETE_CHECKOUT",
    ): "a skills folder that is there but cannot be listed, the machine's fault",
    ("deployer/source.py", "discover", "DEBUG_HINT"): "a value json_writer would not write, which no source.json holds",
    ("deployer/hashing.py", "_refusal", "step"): "a tree of the home's, read without of_source",
    ("deployer/hashing.py", "_refuse_unlisted", "UNLISTED_REMEDY"): "a folder it cannot list, the machine's fault",
    ("deployer/hashing.py", "file_digests", "read_tree: path"): (
        "a copy in the home, which recovery and the journal hash, through hash_path or file by file"
    ),
    ("deployer/plan.py", "_tree_diff", "read_tree: destination"): "the home's deployed copy the dry run compares",
    ("deployer/plan.py", "_check_dependency", "first"): "a dependency the home lacks or no source owns",
    ("deployer/plan.py", "_check_dependency", "is_present: first"): "a dependency in the home that is no file",
    ("deployer/plan.py", "_check_dependency", "redeploy"): "an owner's record in the manifest",
    (
        "deployer/plan.py",
        "_check_dependency",
        "RESTORE_OWNERS_COPY.format(asset=asset, owner=owner)",
    ): "the home's copy of a dependency",
    ("deployer/plan.py", "_ensure_transient_available", "see_recovery('Backups')"): "a backup left in the home",
    ("deployer/plan.py", "transfer", "ownership"): "an item the manifest records another source owning",
    ("deployer/plan.py", "collision", "ownership"): "an item of another kind the manifest records",
    (
        "deployer/plan.py",
        "check_ownership",
        "'Remove it or restore the deployed copy after verifying its contents, then retry.'",
    ): "a link in the home",
    ("deployer/render.py", "_escape", "_value_remedy(key)"): "a configured or derived value, which configure changes",
    ("deployer/render.py", "_require_tools", "'This run installed nothing.'"): "a tool the machine lacks",
    ("deployer/render.py", "_run_shellcheck", "SHELLCHECK_FAILED_REMEDY"): "ShellCheck failing with no finding",
    (
        "deployer/render.py",
        "_check_bash_syntax",
        "tool_failed_remedy(platform_support.BASH_NAME, bash)",
    ): "Bash failing without naming a rendered file",
    (
        "deployer/render.py",
        "_parse_powershell",
        "tool_failed_remedy('PowerShell', powershell)",
    ): "pwsh failing without naming a rendered file",
}
# The last line of a refusal whose lines are not written out at its raise site, which the guard cannot classify.
UNCLASSIFIED = "<lines not written out>"


def refusal_sites(module: str, text: str) -> tuple[set[tuple[str, str, str]], int]:
    """Each plain DeployError a module constructs, by its module, its innermost function, and its last line as
    written, and how many SourceRefusals it constructs. A call of state_files.is_present or hashing.read_tree counts as
    one when told of_source=True, and is otherwise a plain site, named by its step or by the tree it reads. A refusal
    whose last line is unpacked, or that has none, is named by UNCLASSIFIED, so it is never taken for an allowed site.
    """
    plain: set[tuple[str, str, str]] = set()
    content = 0

    def visit(node: ast.AST, function: str) -> None:
        nonlocal content
        for child in ast.iter_child_nodes(node):
            inner = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else function
            if isinstance(child, ast.Call):
                called = child.func.id if isinstance(child.func, ast.Name) else getattr(child.func, "attr", "")
                if called == "DeployError":
                    last = child.args[-1] if child.args else None
                    step = UNCLASSIFIED if last is None or isinstance(last, ast.Starred) else ast.unparse(last)
                    plain.add((module, function, step))
                content += called == "SourceRefusal"
                if called == "is_present" and ast.unparse(child.func).startswith("state_files."):
                    # state_files.is_present refuses something other than a file there as the source's content only
                    # when told of_source, so a call without it is a plain refusal, named by its step.
                    source = any(
                        word.arg == "of_source" and ast.unparse(word.value) == "True" for word in child.keywords
                    )
                    step = ast.unparse(child.args[2]) if len(child.args) > 2 else UNCLASSIFIED
                    content += source
                    if not source:
                        plain.add((module, function, f"is_present: {step}"))
                if called == "read_tree":
                    # hashing.read_tree refuses what a tree holds as the source's content only when told of_source, so
                    # a call without it, the home's copy read, is a plain refusal, named by the tree it reads.
                    source = any(
                        word.arg == "of_source" and ast.unparse(word.value) == "True" for word in child.keywords
                    )
                    tree = ast.unparse(child.args[0]) if child.args else UNCLASSIFIED
                    content += source
                    if not source:
                        plain.add((module, function, f"read_tree: {tree}"))
            visit(child, inner)

    visit(ast.parse(text), "<module>")
    return plain, content


class SourceRefusalTests(unittest.TestCase):
    def test_every_refusal_of_the_source_s_content_is_a_source_refusal(self) -> None:
        """A refusal of the tree's content raised as a plain DeployError keeps the checkout's step under --at, which
        names a file no change to the checkout reaches, so each module the export path reaches raises every refusal
        but the sites NOT_CONTENT names as a SourceRefusal, and NOT_CONTENT names no site that is gone."""
        found: set[tuple[str, str, str]] = set()
        for module in REACHED_MODULES:
            plain, content = refusal_sites(module, (REPOSITORY_ROOT / module).read_text(encoding="utf-8"))
            with self.subTest(module=module):
                self.assertGreater(content, 0)
            found |= plain
        self.assertEqual(set(), found - set(NOT_CONTENT), "a plain DeployError NOT_CONTENT does not name")
        self.assertEqual(set(), set(NOT_CONTENT) - found, "a NOT_CONTENT site the module no longer raises")

    def test_the_guard_refuses_a_plain_content_refusal_and_one_it_cannot_classify(self) -> None:
        violating = (
            "def _load(name):\n"
            '    raise DeployError(f"ERROR: Skill {name} is wrong", "Fix deploy-meta.")\n'
            "def _unpacked(lines):\n"
            "    raise errors.DeployError(*lines)\n"
            "def _owned(path):\n"
            '    return state_files.is_present(path, "The asset", "Add it.")\n'
            "def _shipped(directory):\n"
            "    return hashing.read_tree(directory)\n"
            "def _hashed(path):\n"
            "    return read_tree(path, of_source=False)\n"
        )
        self.assertEqual(
            (
                {
                    ("m.py", "_load", "'Fix deploy-meta.'"),
                    ("m.py", "_unpacked", UNCLASSIFIED),
                    ("m.py", "_owned", "is_present: 'Add it.'"),
                    ("m.py", "_shipped", "read_tree: directory"),
                    ("m.py", "_hashed", "read_tree: path"),
                },
                0,
            ),
            refusal_sites("m.py", violating),
        )
        conforming = (
            "def _load(name):\n"
            '    raise SourceRefusal(f"ERROR: Skill {name} is wrong", "Fix deploy-meta.")\n'
            "def _require_tools():\n"
            '    raise DeployError("ERROR: Tools missing", "This run installed nothing.")\n'
            "def _owned(path):\n"
            '    return state_files.is_present(path, "The asset", "Add it.", of_source=True)\n'
            "def shipped_files(directory):\n"
            "    return hashing.read_tree(directory, of_source=True)\n"
        )
        plain, content = refusal_sites("deployer/render.py", conforming)
        self.assertEqual(
            ({("deployer/render.py", "_require_tools", "'This run installed nothing.'")}, 3),
            (plain, content),
        )
        self.assertLessEqual(plain, set(NOT_CONTENT))

    def test_a_source_tree_s_hashing_refusals_are_source_refusals_and_a_home_tree_s_are_plain(self) -> None:
        # rendering reads the source's skill folders with of_source; plan and the journal read the home's without it.
        with tempfile.TemporaryDirectory() as temporary:
            tree = Path(temporary) / "alpha"
            tree.mkdir()
            target = Path(temporary) / "elsewhere"
            target.mkdir()
            make_directory_link(tree / "linked", target)
            with self.assertRaises(SourceRefusal) as source_read:
                hashing.read_tree(tree, of_source=True)
            self.assertEqual(hashing.LINKED_REMEDY, source_read.exception.lines[-1])
            with self.assertRaises(DeployError) as home_read:
                hashing.read_tree(tree)
            self.assertNotIsInstance(home_read.exception, SourceRefusal)
            self.assertEqual(source_read.exception.lines, home_read.exception.lines)
            # Rendering reads a source skill's folder as the source's.
            with self.assertRaises(SourceRefusal) as rendered:
                render.shipped_files(tree)
            self.assertEqual(source_read.exception.lines, rendered.exception.lines)
            # A name UTF-8 cannot encode, which a commit can hold and Linux checks out as its bytes.
            unencodable = tree / "notes-\udcff.md"
            with self.assertRaises(SourceRefusal) as source_name:
                hashing._hashable_name(tree, unencodable, of_source=True)
            self.assertEqual(hashing.UNENCODABLE_REMEDY, source_name.exception.lines[-1])
            with self.assertRaises(DeployError) as home_name:
                hashing._hashable_name(tree, unencodable)
            self.assertNotIsInstance(home_name.exception, SourceRefusal)
            # read_tree hands of_source on to the name check of each file it reads.
            named = Path(temporary) / "named"
            named.mkdir()
            (named / "notes.md").write_text("Notes\n", encoding="utf-8")
            for of_source in (True, False):
                with (
                    self.subTest(of_source=of_source),
                    mock.patch.object(hashing, "_hashable_name", wraps=hashing._hashable_name) as checked,
                ):
                    hashing.read_tree(named, of_source=of_source)
                    checked.assert_called_once_with(named, named / "notes.md", of_source=of_source)

    @unittest.skipIf(sys.platform == "win32", "Windows makes no FIFO")
    def test_a_source_tree_s_special_file_is_a_source_refusal_and_a_home_tree_s_is_plain(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tree = Path(temporary) / "alpha"
            tree.mkdir()
            make_fifo(tree / "pipe")
            with self.assertRaises(SourceRefusal) as source_read:
                hashing.read_tree(tree, of_source=True)
            with self.assertRaises(DeployError) as home_read:
                hashing.read_tree(tree)
            self.assertNotIsInstance(home_read.exception, SourceRefusal)
            self.assertEqual(source_read.exception.lines, home_read.exception.lines)

    def test_only_a_pinned_run_gives_a_refusal_of_the_tree_the_step_naming_its_commit(self) -> None:
        refusal = SourceRefusal("ERROR: What is wrong", "  a finding", "Fix the file in the checkout.")
        with self.assertRaises(SourceRefusal) as unpinned, source_ref.exported_refusals(None):
            raise refusal
        self.assertIs(refusal, unpinned.exception)
        commit = "a" * 40
        with self.assertRaises(DeployError) as pinned, source_ref.exported_refusals(source_ref.Pin("v1", commit)):
            raise refusal
        self.assertEqual(
            ("ERROR: What is wrong", "  a finding", commit_step(commit), SEE_EARLIER_COMMIT), pinned.exception.lines
        )
        self.assertNotIsInstance(pinned.exception, SourceRefusal)
        with self.assertRaises(DeployError) as other, source_ref.exported_refusals(source_ref.Pin("v1", commit)):
            raise DeployError("ERROR: The home is wrong", "Fix the home.")
        self.assertEqual(("ERROR: The home is wrong", "Fix the home."), other.exception.lines)


class RefValidationTests(unittest.TestCase):
    def test_a_ref_is_a_git_revision_that_cannot_be_read_as_an_option(self) -> None:
        for ref in ("v0.5.0", "main", "origin/main", "HEAD~2", "v1.0.0^{commit}", "@{u}", "a1b2c3d", "release_1+x"):
            with self.subTest(ref=ref):
                source_ref.check_ref(ref)
        refused = ("", "-x", "--upload-pack=evil", "-", "a b", "a\nb", "HEAD:path", "a;b", "$(x)", "x" * 256)
        for ref in refused:
            with self.subTest(ref=ref), self.assertRaises(DeployError) as raised:
                source_ref.check_ref(ref)
            self.assertEqual(2, raised.exception.exit_code)
            self.assertEqual(
                (
                    f"ERROR: --at must name a branch, tag, or commit of this checkout (got: {ref!r})",
                    "A ref may not start with '-' and may hold only letters, digits, and . _ / @ { } ~ ^ + -.",
                    f"Run '{DEPLOY_COMMAND} --help' for usage.",
                ),
                raised.exception.lines,
            )

    def test_git_is_asked_for_the_commit_with_the_options_ended_before_the_ref(self) -> None:
        commit = "0123456789abcdef0123456789abcdef01234567"
        with tempfile.TemporaryDirectory() as directory:
            checkout = Path(directory)
            (checkout / ".git").mkdir()
            # A warning git prints on stderr beside the answer, such as an ambiguous name's, is no part of the answer.
            result = platform_support.ToolResult(0, f"{commit}\n", "warning: refname 'v1.0.0' is ambiguous.\n")
            with (
                mock.patch.object(platform_support, "find_program", return_value="git"),
                mock.patch.object(platform_support, "run_tool", return_value=result) as run_tool,
            ):
                self.assertEqual(source_ref.Pin("v1.0.0", commit), source_ref.resolve(checkout, "v1.0.0"))
        run_tool.assert_called_once_with(
            ["git", "-C", str(checkout), "rev-parse", "--verify", "--quiet", "--end-of-options", "v1.0.0^{commit}"],
            timeout=platform_support.TOOL_DEADLINE_SECONDS,
            separate_errors=True,
        )

    def test_only_a_full_commit_name_is_accepted_from_git(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            checkout = Path(directory)
            (checkout / ".git").mkdir()
            for output in ("abc1234\n", "0123456789abcdef0123456789abcdef01234567\nsecond line\n", ""):
                with (
                    self.subTest(output=output),
                    mock.patch.object(platform_support, "find_program", return_value="git"),
                    mock.patch.object(
                        platform_support, "run_tool", return_value=platform_support.ToolResult(0, output)
                    ),
                    self.assertRaisesRegex(DeployError, r"Git could not read --at main .*not one object name"),
                ):
                    source_ref.resolve(checkout, "main")

    def test_only_gits_quiet_answer_is_a_ref_that_names_no_commit(self) -> None:
        # Exit 1 with nothing printed is git's answer under --quiet; a warning beside exit 1, or any other exit, is a
        # failure of git's own, refused with its reason and never with the advice to fetch.
        failures = {
            (1, ""): ("ERROR: --at main names no commit in",),
            (1, "warning: ignoring broken ref refs/heads/main\n"): (
                "ERROR: Git could not read --at main in",
                ": warning: ignoring broken ref refs/heads/main",
            ),
            (128, "fatal: bad config line 1 in file .git/config\n"): (
                "ERROR: Git could not read --at main in",
                ": fatal: bad config line 1 in file .git/config",
            ),
            (128, "fatal: not a git repository: .git\n"): (
                "ERROR: --at needs a Git checkout, and",
                "is not one: fatal: not a git repository: .git",
            ),
        }
        with tempfile.TemporaryDirectory() as directory:
            checkout = Path(directory)
            (checkout / ".git").mkdir()
            for (code, output), expected in failures.items():
                with (
                    self.subTest(code=code, output=output),
                    mock.patch.object(platform_support, "find_program", return_value="git"),
                    mock.patch.object(
                        platform_support, "run_tool", return_value=platform_support.ToolResult(code, "", output)
                    ),
                    self.assertRaises(DeployError) as raised,
                ):
                    source_ref.resolve(checkout, "main")
                first = raised.exception.lines[0]
                for part in expected:
                    self.assertIn(part, first)
                fetch = any("does not fetch" in line for line in raised.exception.lines)
                self.assertEqual(code == 1 and not output, fetch, raised.exception.lines)
                if first.startswith("ERROR: Git could not read"):
                    self.assertEqual(
                        (
                            "Put right what Git reports in the checkout, then retry.",
                            'See "Deploying an earlier commit" in docs/recovery.md.',
                        ),
                        raised.exception.lines[1:],
                    )


class DeployAtTests(DeployerTestCase):
    """A fixture repository with a tagged release and a later commit on main that changes alpha and adds beta."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.make_config()
        self.make_source_json()
        self.make_skill("alpha", "Alpha at the release")
        # Bytes as written, whatever the developer's core.autocrlf says.
        self.write(self.source / ".gitattributes", "* -text\n")
        git(self.source, "init", "-q", "-b", "main")
        git(self.source, "add", "-A")
        git(self.source, "commit", "-q", "-m", "Release")
        git(self.source, "tag", "v1.0.0")
        self.release = git(self.source, "rev-parse", "HEAD")
        self.make_skill("alpha", "Alpha on main")
        self.make_skill("beta", "Beta on main")
        git(self.source, "add", "-A")
        git(self.source, "commit", "-q", "-m", "Later work")
        self.head = git(self.source, "rev-parse", "HEAD")
        self.exports: list[Path] = []

    @override
    def deploy(self, *arguments: str, stdin: str = "", **options: Any) -> Result:
        """Deploy as the harness does, recording each directory an --at run exports into."""
        real = source_ref.export

        def export(source_dir: Path, commit: str) -> Path:
            made = real(source_dir, commit)
            self.exports.append(made)
            return made

        with mock.patch.object(source_ref, "export", export):
            return super().deploy(*arguments, stdin=stdin, **options)

    def check(self) -> Result:
        return self.run_cli("check")

    def assert_head_unmoved(self) -> None:
        self.assertEqual(self.head, git(self.source, "rev-parse", "HEAD"))
        self.assertEqual("main", git(self.source, "symbolic-ref", "--short", "HEAD"))
        self.assertEqual("", git(self.source, "status", "--porcelain"))

    def assert_exports_removed(self, count: int = 1) -> None:
        self.assertEqual(count, len(self.exports))
        for export in self.exports:
            self.assertFalse(export.exists(), export)

    def test_a_release_tag_deploys_its_skills_and_check_reports_it_with_the_head_unmoved(self) -> None:
        output = self.deploy_ok("--all", "--at", "v1.0.0").output
        self.assertIn(f"At: v1.0.0 ({self.release})", output)
        self.assertIn("Alpha at the release", self.skill_text("alpha"))
        self.assertFalse((self.skills_dir / "beta").exists())
        entry = self.manifest()["sources"][SOURCE_ID]
        self.assertEqual(
            (str(self.source).replace("\\", "/"), self.release, "v1.0.0"),
            (entry["source_dir"], entry["source_commit"], entry["source_ref"]),
        )
        self.assert_head_unmoved()
        self.assert_exports_removed()
        self.assertIn(f"Deployed commit: v1.0.0 ({self.release}), pinned with --at v1.0.0\n", self.check().output)

    def refusal(self) -> str:
        """The lines a deployment without --at prints over the v1.0.0 pin, which only --unpin lets it replace."""
        return (
            f"ERROR: Refusing to replace the deployment pinned with --at v1.0.0 to v1.0.0 ({self.release}) without "
            "--unpin.\n"
            f"To move it to this checkout's HEAD, rerun with --unpin, as in '{DEPLOY_COMMAND} --all --unpin'; to "
            "keep the pin, change nothing.\n"
            'See "Deploying an earlier commit" in docs/recovery.md.\n'
        )

    def assert_pinned_at_the_release(self) -> None:
        entry = self.manifest()["sources"][SOURCE_ID]
        self.assertEqual((self.release, "v1.0.0"), (entry["source_commit"], entry["source_ref"]))
        self.assertIn("Alpha at the release", self.skill_text("alpha"))
        self.assertFalse((self.skills_dir / "beta").exists())

    def test_a_deployment_without_at_over_a_pin_is_refused_before_it_changes_anything(self) -> None:
        # An update skill from a commit before its own PINNED stop runs exactly `deploy.py --all </dev/null` from the
        # clone, so this refusal is what keeps a pin to such a commit; the harness holds the home unchanged.
        self.deploy_ok("--all", "--at", "v1.0.0")
        for arguments in (
            ("--all",),
            ("--all", "--dry-run"),
            ("--all", "--force"),
            ("--all", "--force-item", "alpha"),
        ):
            with self.subTest(arguments=arguments):
                result = self.deploy_fails(*arguments, pattern=r"ERROR: Refusing to replace the deployment pinned")
                self.assertEqual(1, result.code)
                self.assertIn(self.refusal(), result.output)
                self.assertNotIn("Rendered and validated", result.output)
                self.assertNotIn("Traceback", result.output)
                self.assert_pinned_at_the_release()
        selected = self.deploy_fails(
            stdin=f"{self.selection_number('alpha')}\n", pattern=r"ERROR: Refusing to replace the deployment pinned"
        )
        self.assertIn(self.refusal(), selected.output)
        self.assert_pinned_at_the_release()

    def test_unpin_replaces_the_pin_and_says_so(self) -> None:
        self.deploy_ok("--all", "--at", "v1.0.0")
        replaced = f"the deployment pinned with --at v1.0.0 to v1.0.0 ({self.release})."
        self.assertIn(f"\nWould replace {replaced}\n", self.deploy_ok("--all", "--dry-run", "--unpin").output)
        self.assert_pinned_at_the_release()
        self.assertIn(f"\nReplaced {replaced}\n", self.deploy_ok("--all", "--unpin").output)
        entry = self.manifest()["sources"][SOURCE_ID]
        self.assertEqual(self.head, entry["source_commit"])
        self.assertNotIn("source_ref", entry)
        self.assertIn("Alpha on main", self.skill_text("alpha"))
        self.assertTrue((self.skills_dir / "beta" / "SKILL.md").is_file())
        # Over a deployment that is not pinned, --unpin changes nothing about the run, so the update skill passes it on.
        for arguments in (("--all",), ("--all", "--unpin")):
            with self.subTest(arguments=arguments):
                self.assertNotIn("Replaced the deployment pinned", self.deploy_ok(*arguments).output)

    def canary_entry(self, canary: Path) -> dict[str, Any]:
        """This source's entry in the manifest of the canary home `canary`."""
        manifest_file = canary / ".claude" / "skills" / ".deploy-manifest.json"
        entry: dict[str, Any] = json.loads(manifest_file.read_text(encoding="utf-8"))["sources"][SOURCE_ID]
        return entry

    def test_unpin_release_replaces_the_updates_own_pin_and_says_so(self) -> None:
        # update-coding-agent-skills on the main channel passes --unpin-release over the pin check named as its
        # own, and the deployer decides whose the pin is from the manifest it reads under its lock.
        canary = self.root / "canary"
        canary.mkdir()
        self.deploy_ok("--all", "--at", "refs/tags/v1.0.0", "--canary-home", str(canary))
        output = self.deploy_ok("--all", "--unpin-release", "--canary-home", str(canary)).output
        self.assertIn(
            f"\nReplaced the deployment pinned with --at refs/tags/v1.0.0 to v1.0.0 ({self.release}).\n", output
        )
        entry = self.canary_entry(canary)
        self.assertEqual(self.head, entry["source_commit"])
        self.assertNotIn("source_ref", entry)
        skill = canary / ".claude" / "skills" / "alpha" / "SKILL.md"
        self.assertIn("Alpha on main", skill.read_text(encoding="utf-8"))
        # Over a deployment that is not pinned, it changes nothing about the run.
        self.assertNotIn("Replaced", self.deploy_ok("--all", "--unpin-release", "--canary-home", str(canary)).output)

    def test_unpin_release_previews_the_replacement_and_changes_nothing(self) -> None:
        self.deploy_ok("--all", "--at", "refs/tags/v1.0.0")
        output = self.deploy_ok("--all", "--dry-run", "--unpin-release").output
        self.assertIn(
            f"\nWould replace the deployment pinned with --at refs/tags/v1.0.0 to v1.0.0 ({self.release}).\n", output
        )
        entry = self.manifest()["sources"][SOURCE_ID]
        self.assertEqual((self.release, "refs/tags/v1.0.0"), (entry["source_commit"], entry["source_ref"]))

    def test_unpin_release_over_a_users_pin_made_since_the_updates_check_is_refused_until_unpin(self) -> None:
        # The race the option closes: check named the update's own pin, then the user pinned by hand, here with the
        # tag's short name at the same commit, which records the user's ref, a tag that is not a release, a commit, a
        # release's short name at another commit, or a branch. The run is refused as any run over a user's pin is,
        # with the line the update reads as DEPLOY_PINNED, and the user's pin stays.
        git(self.source, "tag", "latest", self.release)
        git(self.source, "tag", "v1.1.0", self.head)
        at_release = (self.release, "Alpha at the release")
        at_head = (self.head, "Alpha on main")
        canary = self.root / "canary"
        canary.mkdir()
        pins = (
            ("v1.0.0", *at_release),
            ("refs/tags/latest", *at_release),
            (self.release, *at_release),
            ("v1.1.0", *at_head),
            ("main", *at_head),
        )
        for pin, commit, alpha in pins:
            described = f"{git(self.source, 'describe', '--tags', '--always', commit)} ({commit})"
            with self.subTest(pin=pin):
                self.deploy_ok("--all", "--at", "refs/tags/v1.0.0", "--unpin", "--canary-home", str(canary))
                self.deploy_ok("--all", "--at", pin, "--canary-home", str(canary))
                self.assertEqual(pin, self.canary_entry(canary)["source_ref"])
                result = self.deploy_fails(
                    "--all",
                    "--unpin-release",
                    "--canary-home",
                    str(canary),
                    pattern=r"ERROR: Refusing to replace the deployment pinned",
                )
                self.assertEqual(1, result.code)
                self.assertIn(
                    f"\nERROR: Refusing to replace the deployment pinned with --at {pin} to {described} without "
                    "--unpin.\n"
                    f"To move it to this checkout's HEAD, rerun with --unpin, as in '{DEPLOY_COMMAND} --all --unpin'; "
                    "to keep the pin, change nothing.\n",
                    result.output,
                )
                self.assertNotIn("Rendered and validated", result.output)
                entry = self.canary_entry(canary)
                self.assertEqual((commit, pin), (entry["source_commit"], entry["source_ref"]))
                skill = canary / ".claude" / "skills" / "alpha" / "SKILL.md"
                self.assertIn(alpha, skill.read_text(encoding="utf-8"))
        self.deploy_ok("--all", "--at", "v1.0.0")
        self.deploy_fails("--all", "--dry-run", "--unpin-release", pattern="without --unpin")
        self.assert_pinned_at_the_release()

    def test_unpin_release_over_a_pin_whose_tags_git_cannot_read_is_refused_with_gits_reason(self) -> None:
        # Whose the pin is cannot be told, so the run is refused and the pin kept, never replaced on a guess.
        canary = self.root / "canary"
        canary.mkdir()
        self.deploy_ok("--all", "--at", "refs/tags/v1.0.0", "--canary-home", str(canary))
        with self.tags_unreadable():
            result = self.deploy_fails(
                "--all", "--unpin-release", "--canary-home", str(canary), pattern=r"ERROR: Refusing to replace"
            )
        self.assertEqual(1, result.code)
        self.assertIn(
            f"\nERROR: Refusing to replace the deployment pinned with --at refs/tags/v1.0.0 to v1.0.0 ({self.release})"
            ": Git could not read the release tags naming it, so whether it is update-coding-agent-skills' own pin "
            "is unknown: fatal: refused by the test\n"
            "Put right what Git reports in the checkout, then retry; nothing was replaced.\n",
            result.output,
        )
        entry = self.canary_entry(canary)
        self.assertEqual((self.release, "refs/tags/v1.0.0"), (entry["source_commit"], entry["source_ref"]))
        self.assertFalse((canary / ".claude" / "skills" / "beta").exists())

    def test_unpin_release_cannot_be_combined_with_at_unpin_or_migrate_from(self) -> None:
        # --at already moves the update's own release pin and no other, and --unpin replaces every pin, so beside
        # either the option would mean nothing; it is refused rather than ignored.
        for other, arguments in (
            ("--at", ("--all", "--at", "v1.0.0")),
            ("--unpin", ("--all", "--unpin")),
            ("--migrate-from", ("--migrate-from", "old/skills")),
        ):
            with self.subTest(other=other):
                self.deploy_fails(
                    "--unpin-release",
                    *arguments,
                    code=2,
                    pattern=f"ERROR: --unpin-release cannot be combined with {other}",
                )

    def test_another_ref_over_a_users_pin_is_refused_until_unpin(self) -> None:
        # update-coding-agent-skills' release channel deploys with --at, so a copy of it that could not read a pin, or
        # one from a commit before it stopped at a pin on that channel, is held here: the refusal ends that update with
        # DEPLOY_PINNED. A pin with a tag's short name, a commit, or a tag that is not a release is the user's.
        git(self.source, "tag", "latest", self.release)
        described = f"{git(self.source, 'describe', '--tags', '--always', self.release)} ({self.release})"
        for pin in ("v1.0.0", "refs/tags/latest", self.release):
            with self.subTest(pin=pin):
                self.deploy_ok("--all", "--at", pin, "--unpin")
                for arguments in (("--all", "--at", "main"), ("--all", "--at", "main", "--dry-run")):
                    result = self.deploy_fails(*arguments, pattern=r"ERROR: Refusing to replace the deployment pinned")
                    self.assertEqual(1, result.code)
                    self.assertIn(
                        f"ERROR: Refusing to replace the deployment pinned with --at {pin} to {described} without "
                        "--unpin.\n"
                        f"To move it to main, rerun with --unpin, as in '{DEPLOY_COMMAND} --all --at main --unpin'; to "
                        "keep the pin, change nothing.\n"
                        'See "Deploying an earlier commit" in docs/recovery.md.\n',
                        result.output,
                    )
                    entry = self.manifest()["sources"][SOURCE_ID]
                    self.assertEqual((self.release, pin), (entry["source_commit"], entry["source_ref"]))
                output = self.deploy_ok("--all", "--at", "main", "--unpin").output
                self.assertIn(f"\nReplaced the deployment pinned with --at {pin} to {described}.\n", output)
                entry = self.manifest()["sources"][SOURCE_ID]
                self.assertEqual((self.head, "main"), (entry["source_commit"], entry["source_ref"]))

    def test_a_later_release_tagged_on_the_pinned_commit_leaves_the_pin_the_updates_own_to_the_next_release(
        self,
    ) -> None:
        # update-coding-agent-skills deploys the later release at the same commit, which records its ref over the
        # update's own, and the next release, on a new commit, moves the pin without --unpin.
        self.deploy_ok("--all", "--at", "refs/tags/v1.0.0")
        git(self.source, "tag", "v1.0.1", self.release)
        self.assertNotIn("Replaced", self.deploy_ok("--all", "--at", "refs/tags/v1.0.1").output)
        entry = self.manifest()["sources"][SOURCE_ID]
        self.assertEqual((self.release, "refs/tags/v1.0.1"), (entry["source_commit"], entry["source_ref"]))
        git(self.source, "tag", "v1.1.0")
        self.assertIn(
            "\nReplaced the deployment pinned with --at refs/tags/v1.0.1 to ",
            self.deploy_ok("--all", "--at", "refs/tags/v1.1.0").output,
        )
        entry = self.manifest()["sources"][SOURCE_ID]
        self.assertEqual((self.head, "refs/tags/v1.1.0"), (entry["source_commit"], entry["source_ref"]))

    def test_a_later_release_on_the_pinned_commit_and_the_next_release_move_the_updates_own_pin_in_one_run(
        self,
    ) -> None:
        # Both releases are tagged before the update runs again, so the pin it replaces names an older release on its
        # commit: still the update's own, which the next release's --at moves without --unpin.
        self.deploy_ok("--all", "--at", "refs/tags/v1.0.0")
        git(self.source, "tag", "v1.0.1", self.release)
        git(self.source, "tag", "v1.1.0")
        self.assertIn(
            "\nReplaced the deployment pinned with --at refs/tags/v1.0.0 to ",
            self.deploy_ok("--all", "--at", "refs/tags/v1.1.0").output,
        )
        entry = self.manifest()["sources"][SOURCE_ID]
        self.assertEqual((self.head, "refs/tags/v1.1.0"), (entry["source_commit"], entry["source_ref"]))

    def test_a_release_pin_is_the_full_name_of_any_release_naming_its_commit(self) -> None:
        git(self.source, "tag", "v1.1.0")
        git(self.source, "tag", "v0.9.0", self.release)
        git(self.source, "tag", "-a", "-m", "annotated", "v1.0.1", self.release)
        git(self.source, "tag", "v1.0.2-rc.1", self.release)
        for ref, commit in (
            ("refs/tags/v0.9.0", self.release),
            ("refs/tags/v1.0.0", self.release),
            ("refs/tags/v1.0.1", self.release),
            ("refs/tags/v1.1.0", self.head),
        ):
            with self.subTest(ref=ref, commit=commit):
                self.assertTrue(source_ref.is_release_pin(self.source, ref, commit))
        for ref, commit in (
            ("v1.0.0", self.release),
            ("refs/tags/v1.0.2-rc.1", self.release),
            ("refs/tags/v1.0.0", self.head),
            ("refs/tags/v1.1.0", self.release),
            ("refs/heads/main", self.head),
        ):
            with self.subTest(ref=ref, commit=commit):
                self.assertFalse(source_ref.is_release_pin(self.source, ref, commit))
        # A pin whose tags Git cannot read is neither owner's: the caller hears Git's reason.
        with self.tags_unreadable(), self.assertRaises(source_ref.TagsUnreadable) as raised:
            source_ref.is_release_pin(self.source, "refs/tags/v1.0.0", self.release)
        self.assertEqual("fatal: refused by the test", str(raised.exception))

    def test_a_release_pin_asks_release_tags_for_the_releases_naming_its_commit(self) -> None:
        # The one definition of the releases naming a commit answers, through the deployer's own git runner.
        with mock.patch.object(source_ref, "releases_naming", return_value=["v8.0.0", "v9.0.0"]) as asked:
            self.assertTrue(source_ref.is_release_pin(self.source, "refs/tags/v8.0.0", self.release))
            self.assertTrue(source_ref.is_release_pin(self.source, "refs/tags/v9.0.0", self.release))
            self.assertFalse(source_ref.is_release_pin(self.source, "refs/tags/v1.0.0", self.release))
        client, repository, commit = asked.call_args.args
        self.assertEqual((self.source, self.release), (repository, commit))
        self.assertEqual(platform_support.TOOL_DEADLINE_SECONDS, client.timeout)
        result = client.run(["rev-parse", "--verify", "--quiet", "nothing-by-this-name"], directory=self.source)
        self.assertEqual((1, "", ""), (result.returncode, result.stdout, result.stderr))

    def test_the_release_tag_runner_holds_git_to_the_clients_time_limit(self) -> None:
        # A hung git ends at the client's limit: the runner hands it to run_tool, which ends the process tree.
        # Its stdout is the answer and its stderr apart from it.
        ran = platform_support.ToolResult(0, "listed\n", "warning: aside\n")
        with (
            mock.patch.object(platform_support, "find_program", return_value="git"),
            mock.patch.object(platform_support, "run_tool", return_value=ran) as run_tool,
        ):
            result = source_ref._git_runner(["git", "-C", str(self.source), "for-each-ref"], 7.0)
        run_tool.assert_called_once_with(
            ["git", "-C", str(self.source), "for-each-ref"], timeout=7.0, separate_errors=True
        )
        self.assertEqual((0, "listed\n", "warning: aside\n"), (result.returncode, result.stdout, result.stderr))

    def tags_unreadable(self) -> Any:
        """Git fails, with its reason, every listing of the tags reaching a commit; every other git call runs."""
        real = source_ref._run_git

        def run_git(
            arguments: Any,
            timeout: float | None = None,
            *,
            separate_errors: bool = False,
            index_file: Path | None = None,
        ) -> platform_support.ToolResult:
            if "for-each-ref" in arguments:
                return platform_support.ToolResult(128, "", "fatal: refused by the test\n")
            return real(arguments, timeout, separate_errors=separate_errors, index_file=index_file)

        return mock.patch.object(source_ref, "_run_git", run_git)

    def test_a_pin_whose_tags_git_cannot_read_is_refused_with_gits_reason(self) -> None:
        # The update's own pin, whose release Git cannot read, is refused naming Git's fault, never with the user-pin
        # advice to pass --unpin, which update-coding-agent-skills would report as DEPLOY_PINNED over a pin nobody made.
        self.deploy_ok("--all", "--at", "refs/tags/v1.0.0")
        git(self.source, "tag", "v1.1.0")
        with self.tags_unreadable():
            result = self.deploy_fails("--all", "--at", "refs/tags/v1.1.0", pattern=r"ERROR: Refusing to replace")
        self.assertEqual(1, result.code)
        self.assertIn(
            f"\nERROR: Refusing to replace the deployment pinned with --at refs/tags/v1.0.0 to v1.0.0 ({self.release})"
            ": Git could not read the release tags naming it, so whether it is update-coding-agent-skills' own pin "
            "is unknown: fatal: refused by the test\n"
            "Put right what Git reports in the checkout, then retry; nothing was replaced.\n"
            'See "Deploying an earlier commit" in docs/recovery.md.\n',
            result.output,
        )
        self.assertNotIn("without --unpin", result.output)
        entry = self.manifest()["sources"][SOURCE_ID]
        self.assertEqual((self.release, "refs/tags/v1.0.0"), (entry["source_commit"], entry["source_ref"]))
        self.assertFalse((self.skills_dir / "beta").exists())

    def test_a_users_pin_at_the_updates_own_pin_is_recorded_as_the_users_when_git_cannot_read_its_tags(self) -> None:
        # Whose the recorded refs/tags/v1.0.0 is cannot be told, but a short name or a commit is only ever the user's,
        # so it is recorded, and the next release's update is refused without --unpin rather than moving the pin.
        for given in ("v1.0.0", self.release):
            with self.subTest(given=given):
                self.deploy_ok("--all", "--at", "refs/tags/v1.0.0")
                with self.tags_unreadable():
                    self.assertNotIn("Replaced", self.deploy_ok("--all", "--at", given).output)
                entry = self.manifest()["sources"][SOURCE_ID]
                self.assertEqual((self.release, given), (entry["source_commit"], entry["source_ref"]))
                git(self.source, "tag", "v1.1.0")
                self.deploy_fails("--all", "--at", "refs/tags/v1.1.0", pattern="without --unpin")
                self.assertEqual(given, self.manifest()["sources"][SOURCE_ID]["source_ref"])
                git(self.source, "tag", "-d", "v1.1.0")
                self.deploy_ok("--all", "--unpin")

    def test_a_pin_named_in_full_at_its_commit_whose_tags_git_cannot_read_keeps_its_recorded_ref(self) -> None:
        # A ref --at names in full may be either's, so the ref recorded, the user's or the update's, is kept as written.
        pin = source_ref.Pin("refs/tags/v1.0.0", self.release)
        for recorded in ("refs/tags/v0.9.0", "refs/tags/v1.0.0"):
            with self.subTest(recorded=recorded), self.tags_unreadable():
                self.assertEqual(
                    recorded, source_ref.recorded_ref(self.source, pin, recorded, self.release, unpin=False)
                )

    def test_the_uninstall_removes_a_pinned_deployment_without_unpin(self) -> None:
        # Answering none is the explicit removal, so it needs no flag; the pin goes with the items it pinned.
        self.deploy_ok("--all", "--at", "v1.0.0")
        self.deploy_ok(stdin="none\n")
        self.assertFalse((self.skills_dir / "alpha").exists())
        self.assertNotIn("source_ref", self.manifest()["sources"][SOURCE_ID])
        self.assertNotIn("pinned with --at", self.check().output)

    def test_an_uninstall_given_at_records_no_pin_and_the_next_deployment_needs_no_unpin(self) -> None:
        # A run that leaves the source nothing deploys nothing at --at's commit, so it pins nothing, whether it
        # uninstalls with --uninstall or by answering none, over no pin or over one the user made.
        cases = {
            "--uninstall, no earlier pin": ((), ("--uninstall", "--at", "v1.0.0"), ""),
            "none answered, no earlier pin": ((), ("--at", "v1.0.0"), "none\n"),
            "--uninstall over a pin": (("--at", "v1.0.0"), ("--uninstall", "--at", "main"), ""),
            "none answered over a pin": (("--at", "v1.0.0"), ("--at", "main"), "none\n"),
        }
        for name, (first, uninstall, stdin) in cases.items():
            with self.subTest(name):
                self.deploy_ok("--all", *first, "--unpin")
                self.deploy_ok(*uninstall, stdin=stdin)
                self.assertFalse((self.skills_dir / "alpha").exists())
                self.assertNotIn("source_ref", self.manifest()["sources"][SOURCE_ID])
                self.assertNotIn("pinned with --at", self.check().output)
                self.deploy_ok("--all")
                self.assertIn("Alpha on main", self.skill_text("alpha"))

    def test_an_uninstall_names_the_pin_it_removes_whatever_at_names(self) -> None:
        # An uninstall records no pin, so it removes the one it finds even where --at names the pinned commit, which a
        # deployment there would keep; over no pin it replaces none.
        pin = f"the deployment pinned with --at v1.0.0 to v1.0.0 ({self.release})."
        for name, at in {
            "no --at": (),
            "the pinned commit by its ref": ("--at", "v1.0.0"),
            "the pinned commit by another ref": ("--at", self.release),
            "another commit": ("--at", "main"),
        }.items():
            for answer, stdin in ((("--uninstall",), ""), ((), "none\n")):
                with self.subTest(at=name, answer=answer):
                    self.deploy_ok("--all", "--at", "v1.0.0")
                    previewed = self.deploy_ok(*answer, *at, "--dry-run", stdin=stdin).output
                    self.assertIn(f"\nWould replace {pin}\n", previewed)
                    self.assert_pinned_at_the_release()
                    self.assertIn(f"\nReplaced {pin}\n", self.deploy_ok(*answer, *at, stdin=stdin).output)
                    self.assertNotIn("source_ref", self.manifest()["sources"][SOURCE_ID])
                    self.assertNotIn("Replaced", self.deploy_ok(*answer, *at, stdin=stdin).output)

    def test_the_update_skill_reports_the_line_the_deployer_prints_over_a_pin(self) -> None:
        # update-coding-agent-skills started with --unpin deploys main's tip with --unpin and quotes this line.
        skill = REPOSITORY_ROOT / "skills" / "update-coding-agent-skills" / "SKILL.md"
        quoted = "If the deployer printed `Replaced the deployment pinned with --at <ref> ...`"
        self.assertIn(quoted, skill.read_text(encoding="utf-8"))
        self.deploy_ok("--all", "--at", "v1.0.0")
        self.assertIn(
            "\nReplaced the deployment pinned with --at v1.0.0 to ", self.deploy_ok("--all", "--unpin").output
        )

    def test_the_update_skill_reads_the_pin_from_the_line_check_prints(self) -> None:
        # update-coding-agent-skills stops with PINNED <ref> <commit>, and reads the deployed commit its major-version
        # stop compares, from this line of check's output.
        script = REPOSITORY_ROOT / "skills" / "update-coding-agent-skills" / "scripts" / "update.sh"
        text = script.read_text(encoding="utf-8")
        self.assertIn('PIN_MARK=", pinned with --at "', text)
        self.assertIn('grep -m 1 -e "^Deployed commit: " <<<"$CHECK_OUTPUT")', text)
        self.assertIn('*"$PIN_MARK"*) PIN_REF=', text)
        self.deploy_ok("--all", "--at", "v1.0.0")
        self.assertIn(f"\nDeployed commit: v1.0.0 ({self.release}), pinned with --at v1.0.0\n", self.check().output)

    def test_the_update_skill_pins_a_release_by_its_tags_full_name_and_moves_it_without_unpin(self) -> None:
        # update-coding-agent-skills on the release channel deploys with --at refs/tags/<tag>, which the manifest and
        # check keep as given, so the update tells its own pin from one made with the tag's short name; the next
        # release's --at moves it without --unpin, and the main channel replaces it with --unpin-release.
        script = REPOSITORY_ROOT / "skills" / "update-coding-agent-skills" / "scripts" / "update.sh"
        text = script.read_text(encoding="utf-8")
        self.assertIn('RELEASE_REF="refs/tags/$TARGET"', text)
        self.assertIn('DEPLOY_OPTIONS+=(--at "$RELEASE_REF")', text)
        self.assertIn("DEPLOY_OPTIONS+=(--unpin-release)", text)
        self.assertIn('[ "$PIN_REF" = "refs/tags/$PINNED_RELEASE" ]', text)
        self.assertIn('helper "$RELEASE_TAGS" --naming "$CLONE" "$1"', text)
        self.deploy_ok("--all", "--at", "refs/tags/v1.0.0")
        self.assertEqual("refs/tags/v1.0.0", self.manifest()["sources"][SOURCE_ID]["source_ref"])
        self.assertIn(
            f"\nDeployed commit: v1.0.0 ({self.release}), pinned with --at refs/tags/v1.0.0\n", self.check().output
        )
        git(self.source, "tag", "v1.1.0")
        self.assertIn(
            f"\nReplaced the deployment pinned with --at refs/tags/v1.0.0 to v1.0.0 ({self.release}).\n",
            self.deploy_ok("--all", "--at", "refs/tags/v1.1.0").output,
        )
        self.assertEqual("refs/tags/v1.1.0", self.manifest()["sources"][SOURCE_ID]["source_ref"])
        self.assertIn(
            "\nReplaced the deployment pinned with --at refs/tags/v1.1.0 to ",
            self.deploy_ok("--all", "--unpin-release").output,
        )
        self.assertNotIn("source_ref", self.manifest()["sources"][SOURCE_ID])

    def test_the_update_skill_reads_the_pin_from_the_deployers_refusal(self) -> None:
        # When check names no pin, update-coding-agent-skills reads the ref and the commit from this refusal, between
        # these two fixed parts, and ends with DEPLOY_PINNED <ref> <commit>. An installation runs its
        # release's copy against the newer deployer, so the latest release's copy is held to the refusal too.
        script = "skills/update-coding-agent-skills/scripts/update.sh"
        release = latest_release()
        for holder, text in (
            ("this checkout", (REPOSITORY_ROOT / script).read_text(encoding="utf-8")),
            (release, git(REPOSITORY_ROOT, "show", f"refs/tags/{release}:{script}")),
        ):
            with self.subTest(holder=holder):
                self.assertIn('PIN_REFUSAL="ERROR: Refusing to replace the deployment pinned with --at "', text)
                self.assertIn('PIN_REFUSAL_END=" without --unpin."', text)
        self.deploy_ok("--all", "--at", "v1.0.0")
        result = self.deploy_fails("--all", pattern=r"ERROR: Refusing to replace the deployment pinned")
        self.assertEqual(1, result.code)
        self.assertIn(
            f"\nERROR: Refusing to replace the deployment pinned with --at v1.0.0 to v1.0.0 ({self.release}) without "
            "--unpin.\n",
            result.output,
        )

    def test_deploying_the_pinned_commit_again_keeps_the_pin_as_written_without_a_notice(self) -> None:
        # The ref's form tells the update skill's own pin from the user's, so another name for the pinned commit,
        # update-coding-agent-skills' refs/tags/<tag> among them, leaves the recorded ref as the user wrote it.
        self.deploy_ok("--all", "--at", "v1.0.0")
        for ref in (self.release, "refs/tags/v1.0.0", "v1.0.0"):
            with self.subTest(ref=ref):
                self.assertNotIn("Replaced", self.deploy_ok("--all", "--at", ref).output)
                self.assert_pinned_at_the_release()
        # --unpin hands the pin over, so the ref it names is recorded.
        self.assertNotIn("Replaced", self.deploy_ok("--all", "--at", "refs/tags/v1.0.0", "--unpin").output)
        self.assertEqual("refs/tags/v1.0.0", self.manifest()["sources"][SOURCE_ID]["source_ref"])

    def test_a_users_pin_the_update_deployed_its_release_over_is_refused_at_the_next_release_until_unpin(self) -> None:
        # update-coding-agent-skills does not stop at a user's pin at the release's own commit and deploys it with
        # --at refs/tags/<tag>; the pin stays the user's, so the next release's --at is refused, which the update
        # reports as DEPLOY_PINNED, until the user passes --unpin.
        self.deploy_ok("--all", "--at", "v1.0.0")
        self.deploy_ok("--all", "--at", "refs/tags/v1.0.0")
        git(self.source, "tag", "v1.1.0")
        result = self.deploy_fails("--all", "--at", "refs/tags/v1.1.0", pattern=r"ERROR: Refusing to replace")
        self.assertIn(
            f"\nERROR: Refusing to replace the deployment pinned with --at v1.0.0 to v1.0.0 ({self.release}) without "
            "--unpin.\n",
            result.output,
        )
        self.assert_pinned_at_the_release()
        output = self.deploy_ok("--all", "--at", "refs/tags/v1.1.0", "--unpin").output
        self.assertIn(f"\nReplaced the deployment pinned with --at v1.0.0 to v1.0.0 ({self.release}).\n", output)
        entry = self.manifest()["sources"][SOURCE_ID]
        self.assertEqual((self.head, "refs/tags/v1.1.0"), (entry["source_commit"], entry["source_ref"]))

    def assert_a_users_pin_over_the_updates_is_refused_at_the_next_release_until_unpin(self, user_ref: str) -> None:
        # The reverse order: the update's own release pin is recorded first, then the user pins the same commit by
        # hand. The user's ref is recorded, so the pin is the user's and the next release's --at is refused.
        self.deploy_ok("--all", "--at", "refs/tags/v1.0.0")
        self.assertNotIn("Replaced", self.deploy_ok("--all", "--at", user_ref).output)
        entry = self.manifest()["sources"][SOURCE_ID]
        self.assertEqual((self.release, user_ref), (entry["source_commit"], entry["source_ref"]))
        git(self.source, "tag", "v1.1.0")
        result = self.deploy_fails("--all", "--at", "refs/tags/v1.1.0", pattern=r"ERROR: Refusing to replace")
        self.assertIn(
            f"\nERROR: Refusing to replace the deployment pinned with --at {user_ref} to v1.0.0 ({self.release}) "
            "without --unpin.\n",
            result.output,
        )
        entry = self.manifest()["sources"][SOURCE_ID]
        self.assertEqual((self.release, user_ref), (entry["source_commit"], entry["source_ref"]))
        self.assertFalse((self.skills_dir / "beta").exists())
        output = self.deploy_ok("--all", "--at", "refs/tags/v1.1.0", "--unpin").output
        self.assertIn(f"\nReplaced the deployment pinned with --at {user_ref} to v1.0.0 ({self.release}).\n", output)
        entry = self.manifest()["sources"][SOURCE_ID]
        self.assertEqual((self.head, "refs/tags/v1.1.0"), (entry["source_commit"], entry["source_ref"]))

    def test_a_users_short_name_pin_over_the_updates_own_pin_is_refused_at_the_next_release_until_unpin(self) -> None:
        self.assert_a_users_pin_over_the_updates_is_refused_at_the_next_release_until_unpin("v1.0.0")

    def test_a_users_commit_pin_over_the_updates_own_pin_is_refused_at_the_next_release_until_unpin(self) -> None:
        self.assert_a_users_pin_over_the_updates_is_refused_at_the_next_release_until_unpin(self.release)

    def assert_the_pipeline_refuses(self, recorded: str | None, ref: str) -> None:
        """A user's pin at the release, recorded by a deployment, then --at ref at another commit without --unpin: the
        run is refused before it records anything."""
        assert recorded is not None
        self.deploy_ok("--all", "--at", recorded, "--unpin")
        self.deploy_fails(
            "--all", "--at", ref, pattern=r"ERROR: Refusing to replace the deployment pinned .* --unpin\."
        )
        entry = self.manifest()["sources"][SOURCE_ID]
        self.assertEqual((self.release, recorded), (entry["source_commit"], entry["source_ref"]))

    def test_the_recorded_ref_and_its_owner_for_every_pin_transition(self) -> None:
        # Every combination of the recorded pin (none, the update's own at the last release its commit holds or at an
        # older release on it, or a user's by short name or by commit), the form of --at's ref, whether it names the
        # recorded commit, and --unpin. A user's pin keeps its ref only at its own commit without --unpin, and is
        # refused at another commit without it (_refuse_unpinning), so the pipeline never records those runs; every
        # other run records --at's ref, whose form then names the owner.
        git(self.source, "tag", "v1.1.0")
        git(self.source, "tag", "v0.9.0", self.release)
        recorded_refs = {
            "none": None,
            "update": "refs/tags/v1.0.0",
            "update older": "refs/tags/v0.9.0",
            "user short": "v1.0.0",
            "user commit": self.release,
        }
        new_refs = {
            ("short", True): "v1.0.0",
            ("full", True): "refs/tags/v1.0.0",
            ("commit", True): self.release,
            ("short", False): "v1.1.0",
            ("full", False): "refs/tags/v1.1.0",
            ("commit", False): self.head,
        }
        # (recorded, --at's form, same commit, --unpin) -> (the ref recorded, its owner), or ("refused", None) for a run
        # the pipeline refuses before it records anything
        expected = {
            ("none", "short", True, False): ("new", "user"),
            ("none", "short", True, True): ("new", "user"),
            ("none", "short", False, False): ("new", "user"),
            ("none", "short", False, True): ("new", "user"),
            ("none", "full", True, False): ("new", "update"),
            ("none", "full", True, True): ("new", "update"),
            ("none", "full", False, False): ("new", "update"),
            ("none", "full", False, True): ("new", "update"),
            ("none", "commit", True, False): ("new", "user"),
            ("none", "commit", True, True): ("new", "user"),
            ("none", "commit", False, False): ("new", "user"),
            ("none", "commit", False, True): ("new", "user"),
            ("update", "short", True, False): ("new", "user"),
            ("update", "short", True, True): ("new", "user"),
            ("update", "short", False, False): ("new", "user"),
            ("update", "short", False, True): ("new", "user"),
            ("update", "full", True, False): ("new", "update"),
            ("update", "full", True, True): ("new", "update"),
            ("update", "full", False, False): ("new", "update"),
            ("update", "full", False, True): ("new", "update"),
            ("update", "commit", True, False): ("new", "user"),
            ("update", "commit", True, True): ("new", "user"),
            ("update", "commit", False, False): ("new", "user"),
            ("update", "commit", False, True): ("new", "user"),
            ("update older", "short", True, False): ("new", "user"),
            ("update older", "short", True, True): ("new", "user"),
            ("update older", "short", False, False): ("new", "user"),
            ("update older", "short", False, True): ("new", "user"),
            ("update older", "full", True, False): ("new", "update"),
            ("update older", "full", True, True): ("new", "update"),
            ("update older", "full", False, False): ("new", "update"),
            ("update older", "full", False, True): ("new", "update"),
            ("update older", "commit", True, False): ("new", "user"),
            ("update older", "commit", True, True): ("new", "user"),
            ("update older", "commit", False, False): ("new", "user"),
            ("update older", "commit", False, True): ("new", "user"),
            ("user short", "short", True, False): ("recorded", "user"),
            ("user short", "short", True, True): ("new", "user"),
            ("user short", "short", False, False): ("refused", None),
            ("user short", "short", False, True): ("new", "user"),
            ("user short", "full", True, False): ("recorded", "user"),
            ("user short", "full", True, True): ("new", "update"),
            ("user short", "full", False, False): ("refused", None),
            ("user short", "full", False, True): ("new", "update"),
            ("user short", "commit", True, False): ("recorded", "user"),
            ("user short", "commit", True, True): ("new", "user"),
            ("user short", "commit", False, False): ("refused", None),
            ("user short", "commit", False, True): ("new", "user"),
            ("user commit", "short", True, False): ("recorded", "user"),
            ("user commit", "short", True, True): ("new", "user"),
            ("user commit", "short", False, False): ("refused", None),
            ("user commit", "short", False, True): ("new", "user"),
            ("user commit", "full", True, False): ("recorded", "user"),
            ("user commit", "full", True, True): ("new", "update"),
            ("user commit", "full", False, False): ("refused", None),
            ("user commit", "full", False, True): ("new", "update"),
            ("user commit", "commit", True, False): ("recorded", "user"),
            ("user commit", "commit", True, True): ("new", "user"),
            ("user commit", "commit", False, False): ("refused", None),
            ("user commit", "commit", False, True): ("new", "user"),
        }
        combinations = itertools.product(recorded_refs, ("short", "full", "commit"), (True, False), (True, False))
        self.assertEqual(set(combinations), set(expected))
        self.assertTrue(source_ref.is_release_pin(self.source, recorded_refs["update"], self.release))
        self.assertTrue(source_ref.is_release_pin(self.source, recorded_refs["update older"], self.release))
        for (recorded, form, same, unpin), (kept, owner) in expected.items():
            with self.subTest(recorded=recorded, form=form, same=same, unpin=unpin):
                pin = source_ref.Pin(new_refs[form, same], self.release if same else self.head)
                if kept == "refused":
                    self.assert_the_pipeline_refuses(recorded_refs[recorded], pin.ref)
                    continue
                result = source_ref.recorded_ref(self.source, pin, recorded_refs[recorded], self.release, unpin=unpin)
                self.assertEqual(recorded_refs[recorded] if kept == "recorded" else pin.ref, result)
                self.assertEqual(owner == "update", source_ref.is_release_pin(self.source, result, pin.commit))
                # A run without --at records no pin, whatever was recorded.
                self.assertIsNone(
                    source_ref.recorded_ref(self.source, None, recorded_refs[recorded], self.release, unpin=unpin)
                )

    def test_a_dry_run_at_a_ref_previews_that_tree_and_changes_nothing(self) -> None:
        before = self.deploy_ok("--all", "--at", "v1.0.0", "--dry-run").output
        self.assertIn(f"At: v1.0.0 ({self.release})", before)
        self.assertIn("Rendered and validated in memory (dry run).", before)
        self.assertNotIn("beta", before)
        self.assertFalse(self.manifest_file.exists())
        self.assertFalse((self.skills_dir / "alpha").exists())
        self.assert_head_unmoved()
        self.assert_exports_removed()

    def test_a_canary_home_deploys_a_ref(self) -> None:
        canary = self.root / "canary"
        canary.mkdir()
        self.deploy_ok("--all", "--at", "v1.0.0", "--canary-home", str(canary))
        self.assertIn(
            "Alpha at the release", (canary / ".claude" / "skills" / "alpha" / "SKILL.md").read_text(encoding="utf-8")
        )
        self.assert_exports_removed()

    def test_a_ref_that_reads_as_an_option_is_refused_before_git_runs(self) -> None:
        with mock.patch.object(platform_support, "run_tool") as run_tool:
            for ref in ("-x", "--upload-pack=evil"):
                self.deploy_fails("--all", f"--at={ref}", code=2, pattern=r"--at must name a branch, tag, or commit")
        run_tool.assert_not_called()
        self.assert_exports_removed(0)

    def test_a_ref_the_clone_does_not_hold_is_refused_with_the_fetch_remedy(self) -> None:
        output = self.deploy_fails("--all", "--at", "v9.9.9", pattern=r"ERROR: --at v9\.9\.9 names no commit").output
        self.assert_refusal(
            output,
            f"ERROR: --at v9.9.9 names no commit in {forward(self.source)}.",
            "The deployer does not fetch: run 'git fetch --tags origin' in the checkout, or name a commit it holds, "
            "then retry.",
            'See "Deploying an earlier commit" in docs/recovery.md.',
        )
        self.assert_exports_removed(0)

    def test_a_ref_git_cannot_read_is_refused_with_gits_reason_not_the_fetch_remedy(self) -> None:
        # A tag file holding no object name, and a configuration git cannot parse: the ref may be there, so the refusal
        # names git's fault, before anything is exported or the home changes.
        tag = self.source / ".git" / "refs" / "tags" / "broken"
        tag.write_text("not an object name\n", encoding="utf-8")
        output = self.deploy_fails("--all", "--at", "broken", pattern=r"ERROR: Git could not read --at broken").output
        self.assertIn("broken", output.split("ERROR: Git could not read --at broken in ", 1)[1].splitlines()[0])
        self.assertNotIn("does not fetch", output)
        tag.unlink()
        config = self.source / ".git" / "config"
        config.write_bytes(config.read_bytes() + b"[unclosed\n")
        output = self.deploy_fails("--all", "--at", "v1.0.0", pattern=r"ERROR: Git could not read --at v1\.0\.0").output
        self.assertIn("bad config line", output)
        self.assertNotIn("does not fetch", output)
        self.assert_exports_removed(0)

    def test_check_refuses_a_deployed_commit_git_cannot_read_with_gits_reason(self) -> None:
        self.deploy_ok("--all", "--at", "v1.0.0")
        config = self.source / ".git" / "config"
        config.write_bytes(config.read_bytes() + b"[unclosed\n")
        result = self.check()
        self.assertEqual(1, result.code, result.output)
        self.assertIn(f"ERROR: Cannot describe the deployed commit {self.release} in ", result.output)
        self.assertIn("bad config line", result.output)

    def test_check_names_a_deployed_commit_the_checkout_does_not_hold_by_its_full_name(self) -> None:
        # Git's quiet answer that the checkout holds no such commit, as after a reset and a prune, is no failure.
        self.deploy_ok("--all", "--at", "v1.0.0")
        absent = "0123456789abcdef0123456789abcdef01234567"
        data = self.manifest()
        data["sources"][SOURCE_ID]["source_commit"] = absent
        self.write_manifest(data)
        result = self.check()
        self.assertEqual(0, result.code, result.output)
        self.assertIn(f"\nDeployed commit: {absent}, pinned with --at v1.0.0\n", result.output)

    def test_a_ref_whose_source_json_names_another_source_is_refused(self) -> None:
        git(self.source, "switch", "-q", "-c", "other")
        self.make_source_json("other/skills")
        git(self.source, "commit", "-q", "-am", "Another source")
        git(self.source, "switch", "-q", "main")
        output = self.deploy_fails("--all", "--at", "other", pattern=r"has source ID 'other/skills'").output
        self.assertIn(f"not this checkout's '{SOURCE_ID}'", output)
        self.assert_head_unmoved()
        self.assert_exports_removed()

    def test_a_ref_whose_source_json_does_not_read_is_refused_with_a_step_naming_its_commit(self) -> None:
        # The checkout's own source.json reads, so putting it back changes nothing: the step is another commit.
        git(self.source, "switch", "-q", "-c", "broken")
        self.write(self.source / "source.json", "{not json")
        git(self.source, "commit", "-q", "-am", "Malformed source.json")
        malformed = git(self.source, "rev-parse", "HEAD")
        git(self.source, "rm", "-q", "source.json")
        git(self.source, "commit", "-q", "-m", "No source.json")
        missing = git(self.source, "rev-parse", "HEAD")
        self.write(self.source / "source.json" / "inside", "a folder in source.json's place")
        git(self.source, "add", "-A")
        git(self.source, "commit", "-q", "-m", "A folder for source.json")
        folder = git(self.source, "rev-parse", "HEAD")
        git(self.source, "switch", "-q", "main")
        for ref, commit, error in (
            ("broken~2", malformed, "ERROR: source.json is malformed: "),
            ("broken~1", missing, "ERROR: source.json not found at "),
            ("broken", folder, "ERROR: source.json at "),
        ):
            with self.subTest(ref=ref):
                output = self.deploy_fails("--all", "--at", ref, pattern=error).output
                lines = output.splitlines()
                at = next(index for index, line in enumerate(lines) if line.startswith(error))
                self.assertEqual([commit_step(commit), SEE_EARLIER_COMMIT], lines[at + 1 : at + 3])
                self.assertNotIn(SOURCE_JSON_REMEDY, output)
        self.assert_head_unmoved()
        self.assert_exports_removed(3)

    def refused_at_its_commit(self, change: Callable[[], object], error: str, checkout_step: str) -> None:
        """Commit `change` on a branch, then hold that the checkout's deployment of it refuses with `error` and the
        step its author takes there, and that a deployment and a dry run of it with --at refuse with `error` and the
        step naming the commit, since no change to the checkout reaches the commit's files."""
        git(self.source, "switch", "-q", "-c", "refused")
        change()
        git(self.source, "add", "-A")
        git(self.source, "commit", "-q", "-m", "Content the deployer refuses")
        commit = git(self.source, "rev-parse", "HEAD")
        self.assertIn(checkout_step, self.deploy_fails("--all", pattern=re.escape(error)).output)
        git(self.source, "switch", "-q", "main")
        for dry_run in ((), ("--dry-run",)):
            with self.subTest(dry_run=dry_run):
                output = self.deploy_fails("--all", "--at", "refused", *dry_run, pattern=re.escape(error)).output
                self.assertIn(f"\n{commit_step(commit)}\n{SEE_EARLIER_COMMIT}\n", output)
                self.assertNotIn(checkout_step, output)
        self.assert_head_unmoved()
        self.assert_exports_removed(2)

    def test_a_ref_whose_source_json_is_spelled_otherwise_is_refused_with_a_step_naming_its_commit(self) -> None:
        def respell() -> None:
            git(self.source, "mv", "source.json", "Source.json")

        self.refused_at_its_commit(respell, "is spelled in another case than source.json.", "Rename it source.json")

    def test_a_ref_whose_skill_frontmatter_does_not_read_is_refused_with_a_step_naming_its_commit(self) -> None:
        def unclosed() -> None:
            self.write(self.source / "skills" / "alpha" / "SKILL.md", "---\nname: alpha\n")

        self.refused_at_its_commit(
            unclosed, "ERROR: Skill 'alpha' frontmatter cannot be read", "Correct the frontmatter of "
        )

    def test_a_ref_whose_skill_metadata_the_deployer_refuses_is_refused_with_a_step_naming_its_commit(self) -> None:
        self.refused_at_its_commit(
            lambda: self.make_skill("alpha", "Alpha", required_vars=["NOT_A_VARIABLE"]),
            "ERROR: Skill 'alpha' requires unknown variable 'NOT_A_VARIABLE'",
            "Remove it from required_vars in deploy-meta/alpha.json",
        )

    def test_a_ref_whose_skill_folder_has_no_metadata_is_refused_with_a_step_naming_its_commit(self) -> None:
        def unlisted() -> None:
            self.write(self.source / "skills" / "gamma" / "SKILL.md", "---\nname: gamma\ndescription: G\n---\n")

        self.refused_at_its_commit(
            unlisted, "ERROR: Skill 'gamma' has no matching deploy-meta/gamma.json", "Add deploy-meta/gamma.json"
        )

    def test_a_ref_whose_bundle_the_deployer_refuses_is_refused_with_a_step_naming_its_commit(self) -> None:
        self.refused_at_its_commit(
            lambda: self.make_source_json(bundles={"pack": {"members": ["missing"]}}),
            "ERROR: Bundle 'pack' references unknown member 'missing'",
            "Remove 'missing' from the bundle's members in source.json",
        )

    def test_a_ref_whose_renamed_the_deployer_refuses_is_refused_with_a_step_naming_its_commit(self) -> None:
        self.refused_at_its_commit(
            lambda: self.make_source_json(renamed={"old-name": "missing"}),
            "ERROR: source.json renames 'old-name' to \"missing\", which is no skill of this source",
            "Make renamed in source.json map each old name",
        )

    def test_a_ref_whose_skill_deps_the_deployer_refuses_is_refused_with_a_step_naming_its_commit(self) -> None:
        self.refused_at_its_commit(
            lambda: self.make_skill("alpha", "Alpha", skill_deps=["missing"]),
            "ERROR: Skill 'alpha' depends on unknown skill 'missing'",
            "Remove 'missing' from skill_deps in deploy-meta/alpha.json",
        )

    def test_a_ref_whose_agent_the_deployer_refuses_is_refused_with_a_step_naming_its_commit(self) -> None:
        def misnamed() -> None:
            self.make_agent("helper", declared="other")
            self.make_skill("alpha", "Alpha", agent_deps=["helper"])

        self.refused_at_its_commit(
            misnamed,
            "ERROR: Agent 'helper' frontmatter name 'other' does not match its file name",
            "Set name to 'helper' in agents/helper.md's frontmatter",
        )

    def a_folder_replaced_by_a_file(self, folder: str, checkout_step: str) -> None:
        """Hold that a commit with a file in a source folder's place is refused as what it holds, as a file in agents/'s
        place is: no incomplete or unreadable checkout, so the checkout's step names the folder, and --at's the
        commit."""

        def replaced() -> None:
            git(self.source, "rm", "-q", "-r", folder)
            self.write(self.source / folder, "a file in the folder's place\n")

        self.refused_at_its_commit(replaced, f"ERROR: {folder} is not a directory: ", checkout_step)

    def test_a_ref_whose_skills_is_a_file_is_refused_with_a_step_naming_its_commit(self) -> None:
        self.a_folder_replaced_by_a_file("skills", "Replace it with a folder holding each skill as skills/<name>/")

    def test_a_ref_whose_deploy_meta_is_a_file_is_refused_with_a_step_naming_its_commit(self) -> None:
        self.a_folder_replaced_by_a_file(
            "deploy-meta", "Replace it with a folder holding each skill's metadata as deploy-meta/<name>.json"
        )

    def test_a_ref_without_skills_is_refused_with_a_step_naming_its_commit(self) -> None:
        # A commit whose skills/ holds only empty folders exports with none, since git tracks no empty folder.
        self.refused_at_its_commit(
            lambda: git(self.source, "rm", "-q", "-r", "skills"),
            "ERROR: No skills folder at ",
            "Add a skills folder holding each skill as skills/<name>/",
        )

    @unittest.skipUnless(sys.platform == "linux", "only Linux keeps a file name that is not UTF-8 as its bytes")
    def test_a_ref_whose_skill_holds_a_name_that_is_not_utf8_is_refused_with_a_step_naming_its_commit(self) -> None:
        def misnamed() -> None:
            self.write(self.source / "skills" / "alpha" / os.fsdecode(b"notes-\xff.md"), "Notes\n")

        self.refused_at_its_commit(misnamed, "is not valid UTF-8", hashing.UNENCODABLE_REMEDY)

    def test_a_ref_whose_shared_assets_the_deployer_refuses_is_refused_with_a_step_naming_its_commit(self) -> None:
        self.refused_at_its_commit(
            lambda: self.make_skill("alpha", "Alpha", shared_deps=["guide.md"]),
            "ERROR: Skill 'alpha' declares shared_dep 'guide.md' but it is not in source.json shared_assets",
            "Add 'guide.md' to shared_assets in source.json",
        )

    def test_a_ref_whose_rendered_skill_the_deployer_refuses_is_refused_with_a_step_naming_its_commit(self) -> None:
        self.refused_at_its_commit(
            lambda: self.make_skill("alpha", "Alpha {{NOT_A_VARIABLE}}"),
            "ERROR: Unexpanded tokens found in staged output:",
            "Declare each token above in its skill's required_vars",
        )

    def test_a_ref_whose_staged_names_differ_only_in_case_is_refused_with_a_step_naming_its_commit(self) -> None:
        # Such a pair can be committed and exported only where the file system keeps case, so the rendered tree takes
        # the pair here, and the staging root reads as one that folds case.
        real = render.render

        def colliding(*arguments: Any, **options: Any) -> render.Staged:
            staged = real(*arguments, **options)
            staged.skills["alpha"].update({"scripts/Notes.txt": b"one\n", "scripts/notes.txt": b"two\n"})
            return staged

        with mock.patch.object(render, "render", colliding), mock.patch("path_keys.folds_case", return_value=True):
            self.refused_at_its_commit(
                lambda: self.write(self.source / "skills" / "alpha" / "notes.md", "Notes\n"),
                "alpha/scripts/Notes.txt and alpha/scripts/notes.txt name one file where the deployer stages them",
                "Rename one of them in the source so that no two names differ only in letter case, then rerun.",
            )

    def test_a_bash_check_that_fails_printing_nothing_is_refused_with_the_step_for_bash_not_for_the_commit(
        self,
    ) -> None:
        # A Bash that printed nothing found nothing wrong with the commit's files, so neither the checkout nor --at
        # sends the user to change the source or another commit: the step is the one for the tool.
        git(self.source, "switch", "-q", "-c", "script")
        self.write(self.source / "skills" / "alpha" / "scripts" / "run.sh", "#!/usr/bin/env bash\necho alpha\n")
        git(self.source, "add", "-A")
        git(self.source, "commit", "-q", "-m", "A script")
        silent = platform_support.ToolResult(2, "")
        error = f"ERROR: {platform_support.BASH_NAME} failed checking rendered Bash syntax: alpha/scripts/run.sh"
        for arguments in (("--all",), ("--all", "--at", "script"), ("--all", "--at", "script", "--dry-run")):
            if arguments == ("--all", "--at", "script"):
                git(self.source, "switch", "-q", "main")
            with (
                self.subTest(arguments=arguments),
                mock.patch.object(render, "run_bash_syntax_check", return_value=silent),
            ):
                output = self.deploy_fails(*arguments, pattern=re.escape(error)).output
                self.assertIn("\nbash exited with code 2 and printed nothing\n", output)
                self.assertRegex(output, rf"\nCheck that the {platform_support.BASH_NAME} at .+ runs, then retry\.\n")
                self.assertNotIn(render.RENDERED_CHECK_REMEDY, output)
                self.assertNotIn(SEE_EARLIER_COMMIT, output)
        self.assert_head_unmoved()
        self.assert_exports_removed(2)

    def test_a_folder_that_is_not_a_git_checkout_is_refused(self) -> None:
        plain = self.snapshot_source("plain")
        fsops.remove(plain / ".git")
        self.deploy_fails("--all", "--at", "main", source=plain, pattern=r"--at needs a Git checkout")

    def test_a_machine_without_git_is_refused_with_the_install_remedy_before_anything_runs(self) -> None:
        real = platform_support.find_program

        def find_program(name: str) -> str | None:
            return None if name == "git" else real(name)

        with (
            mock.patch.object(platform_support, "find_program", side_effect=find_program),
            mock.patch.object(platform_support, "run_tool") as run_tool,
        ):
            result = self.deploy_fails("--all", "--at", "v1.0.0", pattern=r"--at needs Git")
        self.assert_refusal(
            result.output,
            "ERROR: --at needs Git, which was not found.",
            'Install it as "Installing the tools" in docs/installation.md says, then retry.',
        )
        run_tool.assert_not_called()
        self.assert_exports_removed(0)

    def shared_temporary_directory(self) -> tuple[Path, Path]:
        """A temporary directory of the user's own below a folder anyone can write that is not sticky, made the one
        tempfile names until the test ends, and the shared folder, both resolved."""
        shared = Path(tempfile.mkdtemp(prefix="deploy shared ")).resolve()
        self.addCleanup(shutil.rmtree, shared, True)
        own = shared / "u" / "tmp"
        own.mkdir(parents=True)
        shared.chmod(0o777)
        self.addCleanup(shared.chmod, 0o755)
        patcher = mock.patch.object(tempfile, "tempdir", str(own))
        patcher.start()
        self.addCleanup(patcher.stop)
        return own, shared

    def test_the_export_and_the_attributes_index_each_lie_in_the_temporary_directory_private_folder_judged(
        self,
    ) -> None:
        # Each is held on its own, since a refusal of either stops the run before the other is made.
        with recording_temporary_folders() as calls:
            self.deploy_ok("--all", "--at", "v1.0.0")
        judged = os.fspath(private_folder.temporary_directory())
        for prefix in ("deploy-at-", "deploy-at-attributes-"):
            with self.subTest(prefix):
                folders = [folder for given, folder in calls if given == prefix]
                self.assertEqual([judged], folders, calls)
        self.assert_exports_removed()

    @unittest.skipIf(sys.platform == "win32", "Windows mode bits say nothing about who may write a folder")
    def test_an_export_in_a_temporary_directory_another_account_could_rename_is_refused_before_it_is_made(
        self,
    ) -> None:
        # The export is the tree the run deploys, so another account that could swap it would choose what is deployed.
        own, shared = self.shared_temporary_directory()
        output = self.deploy_fails(
            "--all",
            "--at",
            "v1.0.0",
            pattern=r"ERROR: Could not export the commit --at names: a folder made in the temporary directory",
        ).output
        self.assertIn(
            f"a folder made in the temporary directory {own} could be replaced by another account: its ancestor "
            f"{shared} can be written by users other than its owner and is not sticky (mode 777)",
            output,
        )
        self.assertEqual([], list(own.iterdir()), "no export or attributes index was made there")
        self.assert_exports_removed(0)

    @unittest.skipIf(sys.platform == "win32", "Windows mode bits say nothing about who may write a folder")
    def test_the_rendered_script_check_in_a_temporary_directory_another_account_could_rename_is_refused(
        self,
    ) -> None:
        # The check reads the rendered scripts back from its folder, so another account could swap what it passes.
        own, shared = self.shared_temporary_directory()
        output = self.deploy_fails("--all", pattern=r"a folder made in the temporary directory").output
        self.assertIn(
            f"a folder made in the temporary directory {own} could be replaced by another account: its ancestor "
            f"{shared} can be written by users other than its owner and is not sticky (mode 777)",
            output,
        )
        self.assertEqual([], list(own.iterdir()), "no rendered script was written there")

    def test_an_export_git_refuses_leaves_no_directory_behind(self) -> None:
        patch, made = recorded_temporary_directories()
        # The refusal carries git's reason, which git prints on stderr; the attributes are read first, so they are
        # taken as read here to reach git archive.
        with (
            patch,
            mock.patch.object(source_ref, "refuse_archive_attributes"),
            self.assertRaisesRegex(DeployError, "git archive could not export 0{40}: fatal: ") as raised,
        ):
            source_ref.export(self.source, "0" * 40)
        self.assertEqual(
            (
                "Put right what Git reports in the checkout, then retry.",
                'See "Deploying an earlier commit" in docs/recovery.md.',
            ),
            raised.exception.lines[1:],
        )
        self.assertEqual(1, len(made))
        self.assertFalse(made[0].exists())

    def test_an_export_git_fails_is_named_by_git_s_reason_on_one_line_or_by_its_exit_code(self) -> None:
        # git killed, or exiting, without printing leaves its exit code as the reason; lines it printed are one line.
        for result, reason in (
            (platform_support.ToolResult(128, ""), "exit code 128"),
            (platform_support.ToolResult(-15, " \r\n"), "exit code -15 (status SIGTERM)"),
            (platform_support.ToolResult(3_221_225_477, ""), "exit code 3221225477 (status 0xC0000005)"),
            (
                platform_support.ToolResult(128, "fatal: bad object\r\nerror: \x1b  short read\n"),
                "fatal: bad object error: short read",
            ),
        ):
            with (
                self.subTest(result=result),
                mock.patch.object(source_ref, "refuse_archive_attributes"),
                mock.patch.object(source_ref, "_git", return_value=result),
                self.assertRaises(DeployError) as raised,
            ):
                source_ref.export(self.source, "0" * 40)
            self.assertEqual(f"ERROR: git archive could not export {'0' * 40}: {reason}", raised.exception.lines[0])

    def commit_attributes(self, branch: str, attributes: str) -> None:
        """Commit, on a new branch, a .gitattributes holding these lines after the fixture's, and a SKILL.md for alpha
        holding an export-subst placeholder, then return to main."""
        git(self.source, "switch", "-q", "-c", branch)
        self.write(self.source / ".gitattributes", f"* -text\n{attributes}")
        self.make_skill("alpha", "Alpha $Format:%H$")
        git(self.source, "add", "-A")
        git(self.source, "commit", "-q", "-m", "Attributes")
        git(self.source, "switch", "-q", "main")

    def archived(self, ref: str) -> dict[str, bytes]:
        """Each file `git archive` itself writes for the ref, by path, with the bytes it writes."""
        written = subprocess.run(
            ["git", "-C", str(self.source), "archive", "--format=tar", ref], capture_output=True, check=True
        ).stdout
        files: dict[str, bytes] = {}
        with tarfile.open(fileobj=io.BytesIO(written), mode="r:") as handle:
            for member in handle:
                data = handle.extractfile(member) if member.isfile() else None
                if data is not None:
                    files[member.name] = data.read()
        return files

    def assert_archive_acts(self, ref: str, path: str, acts: bool) -> None:
        """Whether git archive itself leaves out or rewrites a file at or under the path, the differential the
        refusal is held to: it refuses exactly where git archive would not write the commit's file."""
        archived = self.archived(ref)
        changed = []
        for name in git(self.source, "ls-tree", "-r", "--name-only", ref).splitlines():
            if name != path and not (path.endswith("/") and name.startswith(path)):
                continue
            blob = ["git", "-C", str(self.source), "cat-file", "blob", f"{ref}:{name}"]
            if archived.get(name) != subprocess.run(blob, capture_output=True, check=True).stdout:
                changed.append(name)
        self.assertEqual(acts, bool(changed), (ref, path, changed))

    def assert_only_indexes_removed(self, made: list[Path], count: int = 1) -> None:
        """The attributes were read through `count` throwaway indexes, each removed, and no export was made."""
        self.assertEqual(count, len(made), made)
        for directory in made:
            self.assertTrue(directory.name.startswith(ATTRIBUTE_INDEX_PREFIX), directory)
            self.assertFalse(directory.exists(), directory)

    def assert_attribute_refused(self, ref: str, path: str, attribute: str, more: str = "") -> None:
        self.assert_archive_acts(ref, path, acts=True)
        patch, made = recorded_temporary_directories()
        with patch:
            result = self.deploy_fails("--all", "--at", ref, pattern=r"ERROR: The tree of [0-9a-f]{40} sets ")
        commit = git(self.source, "rev-parse", ref)
        done = source_ref.ARCHIVE_ONLY_ATTRIBUTES[attribute]
        self.assert_refusal(
            result.output,
            f"ERROR: The tree of {commit} sets {attribute} on {path!r}{more}; git archive would {done}, so the "
            "exported tree would not be the commit's.",
            "Deploy a commit whose .gitattributes, the checkout's .git/info/attributes, and Git's attributes files set "
            "neither export-ignore nor export-subst.",
            'See "Deploying an earlier commit" in docs/recovery.md.',
        )
        self.assert_only_indexes_removed(made)
        self.assertFalse(self.manifest_file.exists())
        self.assertFalse((self.skills_dir / "alpha").exists())
        self.assert_head_unmoved()

    def test_a_commit_that_sets_export_ignore_or_export_subst_is_refused_by_path_before_anything_is_made(self) -> None:
        # git archive leaves an export-ignore path out of the export and rewrites an export-subst file's placeholder,
        # so either would deploy a tree other than the commit's; a folder is asked with its slash, as git archive asks.
        skill = "skills/alpha/SKILL.md"
        for index, (attributes, path, attribute, more) in enumerate(
            (
                (f"{skill} export-ignore\n", skill, "export-ignore", ""),
                (f"{skill} export-subst\n", skill, "export-subst", ""),
                ("skills/alpha/ export-ignore\n", "skills/alpha/", "export-ignore", ""),
                (f"[attr]hidden export-ignore\n{skill} hidden\n", skill, "export-ignore", ""),
                (
                    f"{skill} export-subst\n.gitattributes export-ignore\n",
                    ".gitattributes",
                    "export-ignore",
                    ", among 2 such paths and attributes",
                ),
            )
        ):
            with self.subTest(attributes=attributes):
                self.commit_attributes(f"attributes-{index}", attributes)
                self.assert_attribute_refused(f"attributes-{index}", path, attribute, more)

    def test_the_checkouts_info_attributes_are_read_as_git_archive_reads_them(self) -> None:
        info = self.source / ".git" / "info" / "attributes"
        self.write(info, "skills/alpha/SKILL.md export-ignore\n")
        self.assert_attribute_refused("v1.0.0", "skills/alpha/SKILL.md", "export-ignore")
        info.unlink()
        self.deploy_ok("--all", "--at", "v1.0.0")

    def test_the_attributes_file_gits_configuration_names_is_read_as_git_archive_reads_it(self) -> None:
        self.commit_attributes("configured", "")
        attributes = self.root / "configured attributes"
        self.write(attributes, "skills/alpha/SKILL.md export-subst\n")
        git(self.source, "config", "core.attributesFile", str(attributes))
        self.assert_attribute_refused("configured", "skills/alpha/SKILL.md", "export-subst")
        git(self.source, "config", "--unset", "core.attributesFile")
        self.deploy_ok("--all", "--at", "configured")

    def test_an_archive_attribute_git_archive_does_not_act_on_exports_the_commits_bytes(self) -> None:
        # git archive acts only on a set attribute, and rewrites only a file's bytes, so a value, an unset attribute,
        # or export-subst on a folder leaves every file as the commit holds it.
        for index, attributes in enumerate(
            (
                "skills/alpha/SKILL.md export-ignore=no -export-subst\n",
                "skills/alpha/ export-subst\n",
                "skills/alpha/SKILL.md !export-ignore export-subst=yes\n",
            )
        ):
            with self.subTest(attributes=attributes):
                self.commit_attributes(f"unset-{index}", attributes)
                self.assert_archive_acts(f"unset-{index}", "skills/alpha/", acts=False)
                self.deploy_ok("--all", "--at", f"unset-{index}", *(["--unpin"] if index else []))
                deployed = (self.skills_dir / "alpha" / "SKILL.md").read_text(encoding="utf-8")
                self.assertIn("Alpha $Format:%H$", deployed)
                self.assert_exports_removed(index + 1)

    def test_a_commit_whose_attributes_git_cannot_read_is_refused_with_gits_reason_before_anything_is_made(
        self,
    ) -> None:
        patch, made = recorded_temporary_directories()
        with patch, self.assertRaises(DeployError) as raised:
            source_ref.export(self.source, "0" * 40)
        lines = raised.exception.lines
        self.assertTrue(lines[0].startswith(f"ERROR: Git could not read the attributes of the tree of {'0' * 40}: "))
        self.assertEqual("Put right what Git reports in the checkout, then retry.", lines[1])
        # git ls-tree refuses the commit before any index is made.
        self.assertEqual([], made)

    def test_an_index_or_attribute_read_git_refuses_is_refused_with_gits_reason_and_leaves_no_index(self) -> None:
        # git read-tree writes the throwaway index and git check-attr reads it; either one's failure is refused with
        # Git's reason, the index's directory is removed, and no export is made.
        reason = "fatal: synthetic failure"
        listing = [f"100644 blob {'a' * 40}\tREADME.md"]
        for step in ("read-tree", "check-attr"):
            with self.subTest(step=step):
                client = mock.Mock()
                client.output.side_effect = GitError(reason, returncode=128) if step == "read-tree" else None
                client.names.side_effect = [listing, GitError(reason, returncode=129)]
                patch, made = recorded_temporary_directories()
                with (
                    patch,
                    mock.patch.object(source_ref, "_client", return_value=client),
                    self.assertRaises(DeployError) as raised,
                ):
                    source_ref.export(self.source, self.release)
                self.assertEqual(
                    (
                        f"ERROR: Git could not read the attributes of the tree of {self.release}: {reason}",
                        "Put right what Git reports in the checkout, then retry.",
                        'See "Deploying an earlier commit" in docs/recovery.md.',
                    ),
                    raised.exception.lines,
                )
                called = [call.args[0] for call in (*client.output.call_args_list, *client.names.call_args_list)]
                self.assertIn(step, [argument for arguments in called for argument in arguments])
                self.assert_only_indexes_removed(made)

    def commit_tree(self, branch: str, files: dict[str, str]) -> None:
        """Commit these files, on a new branch, over the fixture's tree, then return to main, whose worktree and index
        hold none of them."""
        git(self.source, "switch", "-q", "-c", branch)
        for name, text in files.items():
            self.write(self.source / name, text)
        git(self.source, "add", "-A")
        git(self.source, "commit", "-q", "-m", branch)
        git(self.source, "switch", "-q", "main")

    def test_the_commits_attributes_are_read_from_an_index_of_its_tree_as_git_archive_reads_them(self) -> None:
        # Real git read-tree and check-attr --cached, with nothing stubbed. Each commit's attributes are its own, not
        # the worktree's or the checkout's index's, which hold none of them: a nested .gitattributes overrides the
        # top-level one for the paths under it, a macro sets what it names, and .git/info/attributes counts.
        skill, nested = "skills/alpha/SKILL.md", "skills/alpha/notes.md"
        rows = {
            "file": ({".gitattributes": f"{skill} export-ignore\n"}, "", [(skill, "export-ignore")]),
            "folder": ({".gitattributes": "skills/alpha/ export-ignore\n"}, "", [("skills/alpha/", "export-ignore")]),
            "macro": (
                {".gitattributes": f"[attr]packed export-subst\n{skill} packed\n"},
                "",
                [(skill, "export-subst")],
            ),
            "nested precedence": (
                {".gitattributes": "*.md export-ignore\n", "skills/alpha/.gitattributes": "*.md -export-ignore\n"},
                "",
                [("README.md", "export-ignore"), ("skills/beta/SKILL.md", "export-ignore")],
            ),
            "info/attributes": ({}, f"{nested} export-subst\n", [(nested, "export-subst")]),
        }
        info = self.source / ".git" / "info" / "attributes"
        for name, (files, information, expected) in rows.items():
            with self.subTest(row=name):
                branch = f"read-{name.replace(' ', '-').replace('/', '-')}"
                self.commit_tree(branch, {"README.md": "Readme\n", nested: "Notes\n", **files})
                self.write(info, information)
                commit = git(self.source, "rev-parse", branch)
                index = (self.source / ".git" / "index").read_bytes()
                patch, made = recorded_temporary_directories()
                with patch:
                    found = source_ref.archive_attributes(self.source, commit)
                self.assertEqual(expected, found)
                self.assert_only_indexes_removed(made)
                # git read-tree wrote the throwaway index, never the checkout's: a GIT_INDEX_FILE left out of its
                # environment once made it overwrite this one with the commit's tree.
                self.assertEqual(index, (self.source / ".git" / "index").read_bytes())
        info.unlink()
        self.assert_head_unmoved()

    def test_only_the_attribute_reads_are_given_the_throwaway_index_and_it_is_removed_after_an_export(self) -> None:
        calls: list[tuple[list[str], dict[str, str] | None, Path | None]] = []
        real = platform_support.run_tool

        def run_tool(
            arguments: list[str], environment: dict[str, str] | None = None, **options: Any
        ) -> platform_support.ToolResult:
            calls.append((arguments, environment, options.get("index_file")))
            return real(arguments, environment, **options)

        patch, made = recorded_temporary_directories()
        with patch, mock.patch.object(platform_support, "run_tool", run_tool):
            export = source_ref.export(self.source, self.release)
        source_ref.remove(export)
        steps = {"ls-tree", "read-tree", "check-attr", "archive"}
        indexed = {
            next(argument for argument in arguments if argument in steps)
            for arguments, _, index_file in calls
            if index_file is not None
        }
        self.assertEqual({"read-tree", "check-attr"}, indexed)
        self.assertLessEqual({"ls-tree", "archive"}, {argument for arguments, _, _ in calls for argument in arguments})
        # The index is named through run_tool's keyword alone, never through an environment.
        self.assertEqual([], [environment for _, environment, _ in calls if environment])
        self.assertEqual(2, len(made))
        index, exported = made
        self.assertTrue(index.name.startswith(ATTRIBUTE_INDEX_PREFIX))
        self.assertFalse(index.exists())
        self.assertFalse(exported.exists())
        self.assertEqual({index / "index"}, {index_file for _, _, index_file in calls if index_file is not None})

    def test_an_export_holds_the_commit_s_own_tree_whatever_replace_ref_stands_in_for_it(self) -> None:
        self.commit_tree("replacement", {"skills/alpha/SKILL.md": "Another commit's text\n"})
        git(self.source, "replace", self.release, git(self.source, "rev-parse", "replacement"))
        skill = f"{self.release}:skills/alpha/SKILL.md"
        self.assertEqual("Another commit's text", git(self.source, "show", skill), "git reads the replacement")
        export = source_ref.export(self.source, self.release)
        exported = (export / "tree" / "skills" / "alpha" / "SKILL.md").read_text(encoding="utf-8")
        source_ref.remove(export)
        self.assertEqual(git(self.source, "--no-replace-objects", "show", skill), exported.strip())

    def test_a_submodule_is_asked_for_its_attributes_with_a_slash_as_git_archive_asks(self) -> None:
        # A pattern for a folder, which only a path ending in a slash matches, reaches a submodule's entry too.
        git(self.source, "switch", "-q", "-c", "submodule")
        self.write(self.source / ".gitattributes", "* -text\nvendor/sub/ export-ignore\n")
        head = git(self.source, "rev-parse", "HEAD")
        git(self.source, "update-index", "--add", "--cacheinfo", f"160000,{head},vendor/sub")
        git(self.source, "add", ".gitattributes")
        git(self.source, "commit", "-q", "-m", "A submodule")
        git(self.source, "switch", "-q", "main")
        commit = git(self.source, "rev-parse", "submodule")
        paths = source_ref._tree_paths(self.source, commit)
        self.assertIn("vendor/sub/", paths)
        self.assertNotIn("vendor/sub", paths)
        self.assertEqual([("vendor/sub/", "export-ignore")], source_ref.archive_attributes(self.source, commit))

    def test_an_index_folder_that_cannot_be_removed_is_warned_of_and_leaves_the_answer_as_it_was(self) -> None:
        real = fsops.remove

        def remove(path: Path) -> None:
            if path.name.startswith(ATTRIBUTE_INDEX_PREFIX):
                raise OSError("access is denied")
            real(path)

        # An answer that holds a path, so one lost in the removal's failure cannot pass as none set.
        self.commit_attributes("kept-answer", "skills/alpha/SKILL.md export-ignore\n")
        commit = git(self.source, "rev-parse", "kept-answer")
        patch, made = recorded_temporary_directories()
        errors = io.StringIO()
        with patch, mock.patch.object(fsops, "remove", remove), mock.patch.object(sys, "stderr", errors):
            found = source_ref.archive_attributes(self.source, commit)
        self.assertEqual([("skills/alpha/SKILL.md", "export-ignore")], found)
        self.assertEqual(1, len(made))
        self.addCleanup(real, made[0])
        self.assertTrue(made[0].exists())
        shown = platform_support.normalize(made[0])
        self.assertEqual(
            f"WARNING: Could not remove the attributes index {shown}: access is denied. Delete it by hand.\n",
            errors.getvalue(),
        )
        # A refusal git raises inside the index's reading still comes through, the warning after it.
        failing = mock.Mock()
        failing.output.side_effect = GitError("fatal: read-tree failed")
        patch, made = recorded_temporary_directories()
        errors = io.StringIO()
        with (
            patch,
            mock.patch.object(fsops, "remove", remove),
            mock.patch.object(sys, "stderr", errors),
            mock.patch.object(source_ref, "_client", side_effect=[source_ref._client(), failing]),
            self.assertRaises(DeployError) as raised,
        ):
            source_ref.archive_attributes(self.source, commit)
        self.assertEqual(
            f"ERROR: Git could not read the attributes of the tree of {commit}: fatal: read-tree failed",
            raised.exception.lines[0],
        )
        self.addCleanup(real, made[0])
        shown = platform_support.normalize(made[0])
        self.assertEqual(
            f"WARNING: Could not remove the attributes index {shown}: access is denied. Delete it by hand.\n",
            errors.getvalue(),
        )

    def test_an_answer_check_attr_did_not_give_for_each_path_and_attribute_is_refused(self) -> None:
        answers = {
            "missing an attribute": ["README.md", "export-ignore", "unspecified"],
            "another path": ["OTHER.md", "export-ignore", "unspecified", "OTHER.md", "export-subst", "unspecified"],
            "attributes swapped": ["README.md", "export-subst", "unspecified", "README.md", "export-ignore", "set"],
        }
        listing = [f"100644 blob {'a' * 40}\tREADME.md"]
        for name, answer in answers.items():
            with self.subTest(name):
                client = mock.Mock()
                client.names.side_effect = [listing, answer]
                with (
                    mock.patch.object(source_ref, "_client", return_value=client),
                    self.assertRaises(DeployError) as raised,
                ):
                    source_ref.archive_attributes(self.source, self.release)
                self.assertIn("git check-attr did not answer for each path and attribute", raised.exception.lines[0])

    def test_a_listing_entry_of_a_shape_ls_tree_does_not_print_is_refused(self) -> None:
        client = mock.Mock()
        client.names.return_value = [f"100644 blob {'a' * 40} README.md"]
        with mock.patch.object(source_ref, "_client", return_value=client), self.assertRaises(DeployError) as raised:
            source_ref.archive_attributes(self.source, self.release)
        self.assertIn("git ls-tree listed an entry the deployer cannot read", raised.exception.lines[0])

    def test_the_paths_are_split_into_check_attr_calls_within_the_bound_in_order(self) -> None:
        paths = [f"skills/{index:04}/{'x' * 90}.md" for index in range(400)]
        calls = source_ref._attribute_calls(paths)
        self.assertGreater(len(calls), 1)
        self.assertEqual(paths, [path for call in calls for path in call])
        for call in calls:
            self.assertLessEqual(sum(len(path) + 1 for path in call), source_ref.ATTRIBUTE_PATH_UNITS)
        self.assertEqual([], source_ref._attribute_calls([]))

    def commit_link(self, branch: str, name: str, target: str) -> None:
        """Commit a symbolic link to target on a new branch through the index alone, as a checkout on Windows may not
        be able to make one, then return to main."""
        blob_file = self.root / "link-target"
        blob_file.write_bytes(target.encode("utf-8"))
        blob = git(self.source, "hash-object", "-w", str(blob_file))
        git(self.source, "switch", "-q", "-c", branch)
        git(self.source, "update-index", "--add", "--cacheinfo", f"120000,{blob},{name}")
        git(self.source, "commit", "-q", "-m", "A link")
        git(self.source, "switch", "-q", "--discard-changes", "main")

    def test_a_link_in_the_tree_is_refused_by_name_before_anything_is_extracted_or_deployed(self) -> None:
        patch, made = recorded_temporary_directories()
        for index, target in enumerate(("../../outside", "/etc/passwd", "C:/Windows")):
            with self.subTest(target=target):
                branch = f"link-{index}"
                self.commit_link(branch, "skills/alpha/escape", target)
                with patch:
                    result = self.deploy_fails(
                        "--all", "--at", branch, pattern=r"ERROR: The tree of [0-9a-f]{40} holds 'skills/alpha/escape'"
                    )
                self.assertEqual(1, result.code)
                self.assertIn(
                    "holds 'skills/alpha/escape', a symbolic link, which the deployer does not extract.\n"
                    "A deployable tree holds only files and folders; deploy a commit without links or special files.",
                    result.output,
                )
                self.assertNotIn("Traceback", result.output)
                self.assertFalse(self.manifest_file.exists())
                self.assertFalse((self.skills_dir / "alpha").exists())
                self.assert_head_unmoved()
        exports = [directory for directory in made if not directory.name.startswith(ATTRIBUTE_INDEX_PREFIX)]
        self.assertEqual(3, len(exports))
        for directory in made:
            self.assertFalse(directory.exists(), directory)

    def export_archive(self, members: list[tuple[tarfile.TarInfo, bytes]]) -> tuple[DeployError, list[Path]]:
        """Export a commit whose git archive holds exactly these members, returning the refusal and each directory the
        export made."""
        patch, made = recorded_temporary_directories()

        def archive(source_dir: Path, *arguments: str) -> platform_support.ToolResult:
            output = next(argument for argument in arguments if argument.startswith("--output="))
            with tarfile.open(output.removeprefix("--output="), "w") as handle:
                for info, content in members:
                    info.size = len(content)
                    handle.addfile(info, io.BytesIO(content) if info.isfile() else None)
            return platform_support.ToolResult(0, "")

        with (
            patch,
            mock.patch.object(source_ref, "_git", archive),
            mock.patch.object(source_ref, "refuse_archive_attributes"),
            self.assertRaises(DeployError) as raised,
        ):
            source_ref.export(self.source, self.release)
        return raised.exception, made

    @staticmethod
    def member(name: str, kind: bytes = tarfile.REGTYPE, linkname: str = "") -> tarfile.TarInfo:
        info = tarfile.TarInfo(name)
        info.type = kind
        info.linkname = linkname
        return info

    def test_a_member_tarfile_data_filter_refuses_is_named_with_the_filters_reason(self) -> None:
        # git archive writes no such member, so the filter stands behind the deployer's own check of each member.
        for name in ("../escape.txt", "skills/../../escape.txt"):
            with self.subTest(name=name):
                refusal, made = self.export_archive([(self.member("README.md"), b"kept\n"), (self.member(name), b"x")])
                self.assertEqual(1, refusal.exit_code)
                self.assertEqual(
                    (
                        "Deploy a commit whose files all extract inside the folder they belong to.",
                        'See "Deploying an earlier commit" in docs/recovery.md.',
                    ),
                    refusal.lines[1:],
                )
                prefix = (
                    f"ERROR: The deployer refused to extract the tree of {self.release}: {name!r} would be extracted"
                )
                self.assertTrue(refusal.lines[0].startswith(prefix), refusal.lines)
                self.assertTrue(refusal.lines[0].endswith(", which is outside the destination."), refusal.lines)
                self.assertEqual(1, len(made))
                self.assertFalse(made[0].exists())

    def test_a_hard_link_or_special_file_is_refused_by_name(self) -> None:
        for info, kind in (
            (self.member("skills/alpha/copy", tarfile.LNKTYPE, "skills/alpha/SKILL.md"), "a hard link"),
            (self.member("skills/alpha/pipe", tarfile.FIFOTYPE), "a special file"),
            (self.member("skills/alpha/tty", tarfile.CHRTYPE), "a special file"),
        ):
            with self.subTest(name=info.name):
                refusal, made = self.export_archive([(self.member("skills/alpha/SKILL.md"), b"x\n"), (info, b"")])
                self.assertEqual(
                    (
                        f"ERROR: The tree of {self.release} holds {info.name!r}, {kind}, which the deployer does not "
                        "extract.",
                        "A deployable tree holds only files and folders; deploy a commit without links or special "
                        "files.",
                    ),
                    refusal.lines,
                )
                self.assertFalse(made[0].exists())

    def test_a_recorded_ref_is_validated_when_the_manifest_is_read(self) -> None:
        self.deploy_ok("--all", "--at", "v1.0.0")
        data = self.manifest()
        for entry in ({"source_ref": "-x"}, {"source_ref": 1}, {"source_ref": "v1.0.0", "source_commit": None}):
            with self.subTest(entry=entry):
                broken = {**data, "sources": {SOURCE_ID: {**data["sources"][SOURCE_ID], **entry}}}
                if entry.get("source_commit", "") is None:
                    del broken["sources"][SOURCE_ID]["source_commit"]
                self.write_manifest(broken)
                self.deploy_fails("--all", "--dry-run", pattern=f"Manifest source '{SOURCE_ID}' source_.* is malformed")

    def test_at_cannot_be_combined_with_migrate_from(self) -> None:
        self.deploy_fails(
            "--at",
            "v1.0.0",
            "--migrate-from",
            "old/skills",
            code=2,
            pattern=r"--at cannot be combined with --migrate-from",
        )

    def test_unpin_cannot_be_combined_with_migrate_from(self) -> None:
        self.deploy_fails(
            "--unpin", "--migrate-from", "old/skills", code=2, pattern="--unpin cannot be combined with --migrate-from"
        )
