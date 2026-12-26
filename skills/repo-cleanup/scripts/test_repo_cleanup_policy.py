"""What repo-cleanup may delete and protect beyond its shipped lists: the regenerable directories and branch prefixes
a user adds, each changing an outcome, and each added entry the sweep refuses, on the repositories and worktrees
test_repo_cleanup.py builds."""

from __future__ import annotations

import contextlib
import dataclasses
import io
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import override
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import cleanup_policy
import repo_cleanup as rc
from git_client import GitClient, GitResult
from test_permission_denial import makes_file_links
from test_repo_cleanup import (
    GIT_CONFIG,
    CleanupTestCase,
    Fixture,
    WorktreeTestCase,
    build_template,
    facts,
    git,
    link_folder,
    written_plan,
)
from tree_removal import remove_tree

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = pytest.mark.skipif(not makes_file_links(), reason="Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}

# The settings conftest.py adds to the global configuration of every home this suite's git runs in.
git_config = GIT_CONFIG


def setUpModule() -> None:
    """Build the repositories every Fixture test starts from, with Git isolated as each test isolates it."""
    build_template()


class PolicyReadingFailureTests(CleanupTestCase):
    """What a command reads of the lists fails closed: a record whose lists are not lines, and an added entry Git
    cannot be asked about."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.root = Path(tempfile.mkdtemp(prefix="repo cleanup policy reading ")).resolve()
        self.addCleanup(remove_tree, self.root)

    def test_a_sweep_record_whose_policy_is_not_a_list_of_lines_is_refused(self) -> None:
        record = self.root / rc.SWEEP_RECORD
        malformed_policies: list[object] = ["POLICY\tdefaults", [1], [None], {"lines": []}, [["POLICY"]]]
        for policy in malformed_policies:
            with self.subTest(policy=policy):
                rc.save_plan(record, {"schema_version": rc.RECORD_SCHEMA_VERSION, "repositories": [], "policy": policy})
                with self.assertRaises(rc.CleanupError) as raised:
                    rc.read_record(self.root)
                self.assertEqual(f"{record} is not a repo-cleanup sweep record", str(raised.exception))
        rc.save_plan(record, {"schema_version": rc.RECORD_SCHEMA_VERSION, "repositories": [], "policy": ["POLICY"]})
        self.assertEqual(([], ["POLICY"]), rc.read_record(self.root))

    def test_an_added_entry_git_cannot_be_asked_about_fails_rather_than_counting_as_regenerable(self) -> None:
        (self.root / ".venv").mkdir()

        def failing(command: Sequence[str], timeout: float) -> GitResult:
            return GitResult(128, "", "fatal: not a git repository")

        services = rc.Services(git=GitClient(failing))
        with self.assertRaises(rc.CleanupError) as raised:
            rc.regenerable_under(services, str(self.root), [".venv/"], cleanup_policy.configured(".venv"))
        self.assertEqual(f"git ls-files failed in {self.root}: fatal: not a git repository", str(raised.exception))
        shipped = cleanup_policy.configured()
        (self.root / "__pycache__").mkdir()
        self.assertEqual(
            ({"__pycache__/"}, {}), rc.regenerable_under(services, str(self.root), ["__pycache__/"], shipped)
        )


class RegenerableHelpTests(CleanupTestCase):
    def test_the_sweep_help_names_the_separator_an_added_entry_is_read_with(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(SystemExit):
            rc.main(["sweep", "--help"])
        text = " ".join(output.getvalue().split())
        self.assertIn("each <directory> or <directory>=<project file>,<project file>", text)
        self.assertIn("--regenerable-files REGENERABLE_FILES regenerable files to add to the shipped list", text)
        self.assertIn(
            "each a file name, or a file name pattern where * matches any run of characters and ? any one, matched in "
            "its letter case",
            text,
        )
        (entry,) = cleanup_policy.configured(".tox=tox.ini,setup.cfg").added_regenerable()
        self.assertEqual(".tox=tox.ini,setup.cfg", entry, "the form the help shows is read as one entry with projects")


class AddedRegenerableTests(WorktreeTestCase):
    """An added regenerable directory lets a worktree go that the shipped list keeps, and a refused one never does."""

    def test_an_added_regenerable_directory_lets_a_worktree_holding_only_it_and_caches_go(self) -> None:
        self.ignore(".venv/", "__pycache__/")
        path = self.add("venv")
        self.fill(path, ".venv/lib/site.py", "__pycache__/a.pyc")
        removed, events, _ = self.remove("venv")
        self.assertEqual(rc.Removal(removed=False, refused=False), removed, "the shipped list alone keeps it")
        self.assertEqual(
            f"worktree {path} holds 1 ignored path git worktree remove would delete: .venv/; also 1 regenerable "
            "path: __pycache__/",
            events[0][2],
        )
        self.plan["events"].clear()
        self.plan["policy"] = {"regenerable": ".venv", "protected": ""}
        removed, events, _ = self.remove("venv")
        self.assertEqual(rc.Removal(removed=True, refused=False), removed)
        self.assertEqual(
            [["REMOVED", str(path), "venv", "deleted 2 regenerable paths: .venv/, __pycache__/"], ["DELETED", "venv"]],
            events,
        )
        self.assertFalse(path.exists())

    def test_an_added_directory_with_project_files_counts_only_beside_one_of_them(self) -> None:
        (self.repo / "app").mkdir()
        (self.repo / "app" / "setup.cfg").write_text("[metadata]\n", encoding="utf-8")
        git(self.repo, "add", "app/setup.cfg")
        git(self.repo, "commit", "--quiet", "-m", "project")
        self.ignore(".tox/")
        self.plan["policy"] = {"regenerable": ".tox=tox.ini,setup.cfg", "protected": ""}
        alone = self.add("alone")
        self.fill(alone, "lib/.tox/py311/log")
        removed, events, _ = self.remove("alone")
        self.assertEqual(rc.Removal(removed=False, refused=False), removed, "no project beside it")
        self.assertEqual(
            [
                [
                    "PRESERVED",
                    "alone",
                    f"worktree {alone} holds 1 ignored path git worktree remove would delete: lib/.tox/",
                ]
            ],
            events,
        )
        self.plan["events"].clear()
        beside = self.add("beside")
        self.fill(beside, "app/.tox/py311/log")
        removed, events, _ = self.remove("beside")
        self.assertEqual(rc.Removal(removed=True, refused=False), removed)
        self.assertEqual(["REMOVED", str(beside), "beside", "deleted 1 regenerable path: app/.tox/"], events[0])
        self.assertFalse(beside.exists())
        self.assertTrue((alone / "lib" / ".tox" / "py311" / "log").is_file())

    def test_an_added_directory_holding_tracked_files_is_refused_and_named_and_the_worktree_kept(self) -> None:
        (self.repo / "config").mkdir()
        (self.repo / "config" / "app.json").write_text("{}\n", encoding="utf-8")
        git(self.repo, "add", "config/app.json")
        git(self.repo, "commit", "--quiet", "-m", "configuration")
        self.ignore("config/local.env", "build/")
        self.plan["policy"] = {"regenerable": "config build", "protected": ""}
        path = self.add("configured")
        self.fill(path, "config/local.env", "build/out.bin")
        removed, events, _ = self.remove("configured")
        self.assertEqual(rc.Removal(removed=False, refused=False), removed)
        self.assertEqual(
            [
                [
                    "PRESERVED",
                    "configured",
                    f"worktree {path} holds 1 ignored path git worktree remove would delete: config/local.env; "
                    "refused added regenerable entry config: config holds tracked files; also 1 regenerable path: "
                    "build/",
                ]
            ],
            events,
        )
        self.assertTrue((path / "config" / "local.env").is_file())
        self.assertIsNotNone(self.tip("configured"))

    def test_a_refused_added_entry_is_not_used_and_keeps_the_worktree_it_would_have_let_go(self) -> None:
        self.ignore("cache/")
        path = self.add("cached")
        self.fill(path, "cache/data.bin")
        for entry in ("/cache", "C:/cache", "../cache", "cache/../cache", "./cache", "cache//", "=cache", "*ache"):
            with self.subTest(entry=entry):
                self.plan["events"].clear()
                self.plan["policy"] = {"regenerable": entry, "protected": ""}
                self.assertEqual([entry], [refused.entry for refused in rc.policy_of(self.plan).refused])
                removed, events, _ = self.remove("cached")
                self.assertEqual(rc.Removal(removed=False, refused=False), removed)
                self.assertEqual(
                    [
                        [
                            "PRESERVED",
                            "cached",
                            f"worktree {path} holds 1 ignored path git worktree remove would delete: cache/",
                        ]
                    ],
                    events,
                )
        self.assertTrue((path / "cache" / "data.bin").is_file())


class ListedNameTests(WorktreeTestCase):
    """A name a comma, a semicolon, a double quote, or a leading "and " would blur in a list is quoted, so each name in
    a REMOVED or PRESERVED line, or in a refusal, reads as one."""

    def test_a_removed_worktrees_regenerable_path_holding_a_comma_is_quoted_so_it_reads_as_one(self) -> None:
        self.ignore("__pycache__/")
        path = self.add("comma")
        self.fill(path, "a, b/__pycache__/x.pyc", "p/__pycache__/y.pyc")
        removed, events, _ = self.remove("comma")
        self.assertEqual(rc.Removal(removed=True, refused=False), removed)
        self.assertEqual(
            [
                ["REMOVED", str(path), "comma", 'deleted 2 regenerable paths: "a, b/__pycache__/", p/__pycache__/'],
                ["DELETED", "comma"],
            ],
            events,
        )

    def test_a_preserved_worktrees_paths_holding_a_comma_or_semicolon_are_quoted_in_both_clauses(self) -> None:
        # Windows refuses a double quote in a file name, so the named test below covers it without a file.
        self.ignore("__pycache__/", "*.env")
        path = self.add("marks")
        self.fill(path, "say, hi.env", "x; y.env", "a, b/__pycache__/x.pyc", "__pycache__/y.pyc")
        removed, events, _ = self.remove("marks")
        self.assertEqual(rc.Removal(removed=False, refused=False), removed)
        self.assertEqual(
            f"worktree {path} holds 2 ignored paths git worktree remove would delete: "
            '"say, hi.env", "x; y.env"; also 2 regenerable paths: __pycache__/, "a, b/__pycache__/"',
            events[0][2],
        )

    def test_named_quotes_each_name_a_separator_quote_or_count_would_blur_and_leaves_the_rest_bare(self) -> None:
        names = ["plain", "a, b", "c;d", 'e"f', "ü, ï", "g\\h", "and 3 more"]
        self.assertEqual('plain, "a, b", "c;d", "e\\"f", "ü, ï", and 2 more', rc.named(names))
        # A name that begins as the count of the rest does is quoted too, so it never reads as that count.
        self.assertEqual('g\\h, "and 3 more", andy', rc.named(["g\\h", "and 3 more", "andy"]))
        # So is one that the printed line makes begin so, its tab or line break made a space, or its leading blanks
        # gone where a reader collapses them.
        for name, quoted in (
            ("and\t3 more", '"and\\t3 more"'),
            (" and 3 more", '" and 3 more"'),
            ("and\n3", '"and\\n3"'),
        ):
            with self.subTest(name=name):
                self.assertEqual(f"a, {quoted}", rc.named(["a", name]))
        self.assertEqual("", rc.named([]))
        # Only those marks quote: a name holding any other character, a letter X among them, stays bare.
        self.assertEqual("X, Y.txt", rc.named(["X", "Y.txt"]))
        # The count follows only names past the first NAMED_PATHS, one more included.
        names = [f"p{index}" for index in range(rc.NAMED_PATHS + 1)]
        self.assertEqual("p0, p1, p2, p3, p4", rc.named(names[: rc.NAMED_PATHS]))
        self.assertEqual("p0, p1, p2, p3, p4, and 1 more", rc.named(names))
        # A byte Git gave that is not UTF-8 is U+FFFD quoted or not, as the fact line prints it.
        self.assertEqual('"a,\ufffd", b\udcff', rc.named(["a,\udcff", "b\udcff"]))

    def test_still_dirty_quotes_a_repository_whose_path_holds_a_comma(self) -> None:
        entries = [{"root": "/repos/a, b", "state": "dirty"}, {"root": "/repos/c", "state": "dirty"}]
        with self.assertRaises(rc.CleanupError) as raised:
            rc.aborted_entries(entries, [])
        self.assertTrue(str(raised.exception).startswith('still dirty: "/repos/a, b", /repos/c; '), raised.exception)


class KeptWorktreeCase(WorktreeTestCase):
    """A worktree a test expects kept for its ignored paths."""

    def kept(self, name: str, path: Path, *ignored: str) -> None:
        removed, events, _ = self.remove(name)
        self.assertEqual(rc.Removal(removed=False, refused=False), removed)
        self.assertEqual(
            [
                [
                    "PRESERVED",
                    name,
                    f"worktree {path} holds {len(ignored)} ignored path{'' if len(ignored) == 1 else 's'} git worktree "
                    f"remove would delete: {', '.join(ignored)}",
                ]
            ],
            events,
        )
        self.assertTrue(path.is_dir())
        self.assertIsNotNone(self.tip(name))


class RegenerableFileTests(KeptWorktreeCase):
    """A regenerable file lets a worktree go only as a plain, untracked file its exact name names; anything else Git
    ignores keeps the worktree."""

    def test_a_worktree_whose_only_ignored_path_is_the_shipped_file_goes_and_names_it(self) -> None:
        self.ignore(".coverage")
        path = self.add("covered")
        self.fill(path, ".coverage")
        removed, events, _ = self.remove("covered")
        self.assertEqual(rc.Removal(removed=True, refused=False), removed)
        self.assertEqual(
            [["REMOVED", str(path), "covered", "deleted 1 regenerable path: .coverage"], ["DELETED", "covered"]],
            events,
        )
        self.assertFalse(path.exists())

    def test_the_file_counts_inside_plain_folders_beside_regenerable_directories(self) -> None:
        self.ignore(".coverage", "__pycache__/")
        path = self.add("nested")
        self.fill(path, "pkg/.coverage", "pkg/__pycache__/a.pyc", ".coverage")
        removed, events, _ = self.remove("nested")
        self.assertEqual(rc.Removal(removed=True, refused=False), removed)
        self.assertEqual(
            ["REMOVED", str(path), "nested", "deleted 3 regenerable paths: .coverage, pkg/.coverage, pkg/__pycache__/"],
            events[0],
        )

    def test_any_other_ignored_path_beside_the_file_keeps_the_worktree_and_names_both(self) -> None:
        self.ignore(".coverage", ".env")
        path = self.add("secret")
        self.fill(path, ".coverage", ".env")
        removed, events, _ = self.remove("secret")
        self.assertEqual(rc.Removal(removed=False, refused=False), removed)
        self.assertEqual(
            [
                [
                    "PRESERVED",
                    "secret",
                    f"worktree {path} holds 1 ignored path git worktree remove would delete: .env; also 1 regenerable "
                    "path: .coverage",
                ]
            ],
            events,
        )
        self.assertTrue((path / ".coverage").is_file())

    def test_only_the_exact_name_counts_never_a_pattern_or_another_letter_case(self) -> None:
        self.ignore(".coverage*", "*.coverage", ".Coverage")
        for index, name in enumerate((".coverage.1234", "x.coverage", ".Coverage")):
            with self.subTest(name=name):
                self.plan["events"].clear()
                path = self.add(f"near{index}")
                self.fill(path, name)
                self.kept(f"near{index}", path, name)

    def test_a_directory_with_the_file_s_name_keeps_the_worktree(self) -> None:
        self.ignore(".coverage/", "cache/")
        self.plan["policy"] = {"regenerable": "", "protected": "", "regenerable_files": "cache"}
        path = self.add("folders")
        self.fill(path, ".coverage/data", "cache/data")
        self.kept("folders", path, ".coverage/", "cache/")

    @LINKABLE
    def test_a_link_with_the_file_s_name_keeps_the_worktree_and_what_it_leads_to(self) -> None:
        self.ignore(".coverage")
        outside = self.root / "outside.dat"
        outside.write_text("work", encoding="utf-8")
        path = self.add("linked")
        (path / ".coverage").symlink_to(outside)
        self.kept("linked", path, ".coverage")
        self.assertEqual("work", outside.read_text(encoding="utf-8"))

    def test_a_file_reached_through_a_linked_folder_does_not_count(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        (outside / ".coverage").write_text("work", encoding="utf-8")
        path = self.add("through")
        link_folder(outside, path / "pkg")
        policy = cleanup_policy.configured()
        self.assertFalse(rc.regenerable_file(rc.Services(), str(path), "pkg/.coverage", policy))
        self.assertEqual((set(), {}), rc.regenerable_under(rc.Services(), str(path), ["pkg/.coverage"], policy))
        self.assertTrue((outside / ".coverage").is_file())

    def test_a_file_git_tracks_does_not_count_even_when_listed_as_ignored(self) -> None:
        (self.repo / ".coverage").write_text("tracked", encoding="utf-8")
        git(self.repo, "add", ".coverage")
        git(self.repo, "commit", "--quiet", "-m", "tracked data")
        path = self.add("tracked")
        policy = cleanup_policy.configured()
        self.assertTrue((path / ".coverage").is_file())
        self.assertFalse(rc.regenerable_file(rc.Services(), str(path), ".coverage", policy))
        self.assertEqual((set(), {}), rc.regenerable_under(rc.Services(), str(path), [".coverage"], policy))

    def test_a_file_git_cannot_be_asked_about_fails_rather_than_counting_and_keeps_the_worktree(self) -> None:
        self.ignore(".coverage")
        path = self.add("unasked")
        self.fill(path, ".coverage")

        def failing(command: Sequence[str], timeout: float) -> GitResult:
            return GitResult(128, "", "fatal: index file corrupt")

        services = rc.Services(git=GitClient(failing))
        with self.assertRaises(rc.CleanupError) as raised:
            rc.regenerable_file(services, str(path), ".coverage", cleanup_policy.configured())
        self.assertEqual(f"git ls-files failed in {path}: fatal: index file corrupt", str(raised.exception))
        with mock.patch.object(rc, "tracked_below", side_effect=rc.CleanupError("git ls-files failed")):
            removed, events, _ = self.remove("unasked")
        self.assertEqual(rc.Removal(removed=False, refused=False), removed)
        self.assertEqual([["PRESERVED", "unasked", "git ls-files failed"]], events)
        self.assertTrue((path / ".coverage").is_file())

    def test_a_listed_path_that_is_gone_or_not_a_plain_relative_path_does_not_count(self) -> None:
        path = self.add("odd")
        policy = cleanup_policy.configured()
        for listed in (".coverage", "pkg/.coverage", "./.coverage", "pkg/../.coverage", "pkg//.coverage", ".coverage/"):
            with self.subTest(listed=listed):
                self.assertFalse(rc.regenerable_file(rc.Services(), str(path), listed, policy))

    def test_a_listed_path_with_an_empty_dot_or_parent_component_does_not_count_where_the_file_it_reaches_would(
        self,
    ) -> None:
        path = self.add("spelled")
        (path / "pkg" / "sub").mkdir(parents=True)
        (path / "pkg" / ".coverage").write_text("data", encoding="utf-8")
        policy = cleanup_policy.configured()
        self.assertTrue(rc.regenerable_file(rc.Services(), str(path), "pkg/.coverage", policy))
        for listed in ("pkg//.coverage", "pkg/./.coverage", "pkg/sub/../.coverage"):
            with self.subTest(listed=listed):
                self.assertTrue((path / listed).is_file(), "each spelling reaches the file itself")
                self.assertFalse(rc.regenerable_file(rc.Services(), str(path), listed, policy))

    def test_an_added_file_lets_a_worktree_go_and_a_refused_one_never_does(self) -> None:
        self.ignore("coverage.xml")
        path = self.add("report")
        self.fill(path, "coverage.xml")
        self.kept("report", path, "coverage.xml")
        for policy in (
            {"regenerable_files": "*"},
            {"regenerable_files": "./coverage.xml"},
            {"regenerable_files": "../coverage.xml"},
            {"regenerable_files": "coverage.xml/"},
            {"regenerable": "coverage.xml"},
        ):
            with self.subTest(policy=policy):
                self.plan["events"].clear()
                self.plan["policy"] = policy
                self.kept("report", path, "coverage.xml")
        self.plan["events"].clear()
        self.plan["policy"] = {"regenerable": "", "protected": "", "regenerable_files": "coverage.xml"}
        removed, events, _ = self.remove("report")
        self.assertEqual(rc.Removal(removed=True, refused=False), removed)
        self.assertEqual(["REMOVED", str(path), "report", "deleted 1 regenerable path: coverage.xml"], events[0])
        self.assertFalse(path.exists())

    def test_the_lists_name_an_added_file_as_written_and_a_refused_one_with_its_reason(self) -> None:
        lines = rc.policy_lines(cleanup_policy.configured(regenerable_files="coverage.xml build/coverage.xml"))
        self.assertEqual(
            [
                f"POLICY\tdefaults+additions\t{cleanup_policy.POLICY_FILE.as_posix()}",
                "ADDED\tregenerable-files\tcoverage.xml",
                "REFUSED_ENTRY\tregenerable-files\tbuild/coverage.xml\tis not a file name; a file is matched by its "
                "file name alone, never a path",
            ],
            lines,
        )
        lines = rc.policy_lines(cleanup_policy.configured(regenerable_files=".coverage"))
        self.assertEqual(
            [
                f"POLICY\tdefaults\t{cleanup_policy.POLICY_FILE.as_posix()}",
                "REFUSED_ENTRY\tregenerable-files\t.coverage\tis a shipped entry",
            ],
            lines,
            "a refused file alone adds nothing to the defaults",
        )


class RegenerableFilePatternTests(KeptWorktreeCase):
    """An added file name pattern lets a worktree go only where every file it matches is one an exact name would
    count; anything else it reaches keeps the worktree."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.plan["policy"] = {"regenerable": "", "protected": "", "regenerable_files": "*.csproj.user"}

    def test_a_pattern_lets_a_worktree_go_and_the_removal_and_summary_name_every_file_it_matched(self) -> None:
        self.ignore("*.user", "__pycache__/")
        path = self.add("projects")
        matched = [f"{name}/{name}.csproj.user" for name in ("App", "Core", "Data", "Lib", "Tests", "Web")]
        self.fill(path, *matched, ".csproj.user", "App/__pycache__/a.pyc")
        removed, events, _ = self.remove("projects")
        self.assertEqual(rc.Removal(removed=True, refused=False), removed)
        every = [".csproj.user", "App/App.csproj.user", "App/__pycache__/", *matched[1:]]
        disposed = f"deleted 8 regenerable paths: {', '.join(every)}"
        self.assertEqual([["REMOVED", str(path), "projects", disposed], ["DELETED", "projects"]], events)
        summarized = {**self.plan, "branches": [], "worktrees": [], "fastforward_skipped": []}
        self.assertEqual([f"{path} (projects; {disposed})"], rc.summary_items(summarized)["Worktrees removed"])
        self.assertFalse(path.exists())

    def test_a_question_mark_matches_one_character(self) -> None:
        self.ignore("*.log")
        self.plan["policy"] = {"regenerable": "", "protected": "", "regenerable_files": "build?.log"}
        path = self.add("logs")
        self.fill(path, "build1.log", "sub/build2.log")
        removed, events, _ = self.remove("logs")
        self.assertEqual(rc.Removal(removed=True, refused=False), removed)
        self.assertEqual(
            ["REMOVED", str(path), "logs", "deleted 2 regenerable paths: build1.log, sub/build2.log"], events[0]
        )
        self.plan["events"].clear()
        path = self.add("longer")
        self.fill(path, "build12.log")
        self.kept("longer", path, "build12.log")

    def test_a_pattern_matches_in_its_letter_case_only(self) -> None:
        self.ignore("*.USER", "*.User")
        for index, name in enumerate(("App.CSPROJ.USER", "App.csproj.User")):
            with self.subTest(name=name):
                self.plan["events"].clear()
                path = self.add(f"case{index}")
                self.fill(path, name)
                self.kept(f"case{index}", path, name)

    def test_a_directory_a_pattern_matches_keeps_the_worktree(self) -> None:
        self.ignore("*.csproj.user/", "out*/")
        self.plan["policy"] = {"regenerable": "", "protected": "", "regenerable_files": "*.csproj.user out*"}
        path = self.add("folder")
        self.fill(path, "App.csproj.user/data", "output/App.csproj.user")
        self.kept("folder", path, "App.csproj.user/", "output/")
        self.assertTrue((path / "output" / "App.csproj.user").is_file())

    def test_a_pattern_never_matches_through_a_folder(self) -> None:
        path = self.add("through")
        (path / "App.csproj.user").mkdir()
        (path / "App.csproj.user" / "notes.txt").write_text("work", encoding="utf-8")
        policy = cleanup_policy.configured(regenerable_files="*.csproj.user *.txt")
        for listed in ("App.csproj.user/", "App.csproj.user", "App.csproj.user/notes.txt/"):
            with self.subTest(listed=listed):
                self.assertFalse(rc.regenerable_file(rc.Services(), str(path), listed, policy))
        self.assertTrue(rc.regenerable_file(rc.Services(), str(path), "App.csproj.user/notes.txt", policy))

    @LINKABLE
    def test_a_link_a_pattern_matches_keeps_the_worktree_and_what_it_leads_to(self) -> None:
        self.ignore("*.user")
        outside = self.root / "outside.dat"
        outside.write_text("work", encoding="utf-8")
        path = self.add("linked")
        (path / "App.csproj.user").symlink_to(outside)
        self.kept("linked", path, "App.csproj.user")
        self.assertEqual("work", outside.read_text(encoding="utf-8"))

    def test_a_file_a_pattern_matches_through_a_linked_folder_does_not_count(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "App.csproj.user").write_text("work", encoding="utf-8")
        path = self.add("through")
        link_folder(outside, path / "App")
        policy = cleanup_policy.configured(regenerable_files="*.csproj.user")
        self.assertFalse(rc.regenerable_file(rc.Services(), str(path), "App/App.csproj.user", policy))
        self.assertEqual((set(), {}), rc.regenerable_under(rc.Services(), str(path), ["App/App.csproj.user"], policy))
        self.assertTrue((outside / "App.csproj.user").is_file())

    def test_a_tracked_file_a_pattern_matches_does_not_count_even_when_listed_as_ignored(self) -> None:
        (self.repo / "App.csproj.user").write_text("tracked", encoding="utf-8")
        git(self.repo, "add", "App.csproj.user")
        git(self.repo, "commit", "--quiet", "-m", "tracked settings")
        path = self.add("tracked")
        policy = cleanup_policy.configured(regenerable_files="*.csproj.user")
        self.assertTrue((path / "App.csproj.user").is_file())
        self.assertFalse(rc.regenerable_file(rc.Services(), str(path), "App.csproj.user", policy))
        self.assertEqual((set(), {}), rc.regenerable_under(rc.Services(), str(path), ["App.csproj.user"], policy))

    def test_a_refused_pattern_never_lets_a_worktree_go(self) -> None:
        self.ignore("*.user")
        path = self.add("refused")
        self.fill(path, "App.csproj.user")
        for files in ("*", "*.*", ".*", "?", "*/*.user", "App/*.user", "../*.user", "[A]*.user", "*.user:x"):
            with self.subTest(files=files):
                self.plan["events"].clear()
                self.plan["policy"] = {"regenerable": "", "protected": "", "regenerable_files": files}
                self.kept("refused", path, "App.csproj.user")
        self.assertTrue((path / "App.csproj.user").is_file())

    def test_the_lists_name_an_added_pattern_as_written_and_a_refused_one_with_its_reason(self) -> None:
        lines = rc.policy_lines(cleanup_policy.configured(regenerable_files="*.csproj.user *.*"))
        self.assertEqual(
            [
                f"POLICY\tdefaults+additions\t{cleanup_policy.POLICY_FILE.as_posix()}",
                "ADDED\tregenerable-files\t*.csproj.user",
                "REFUSED_ENTRY\tregenerable-files\t*.*\tis a pattern with no literal part, which would match every "
                "file; name a part of the file name besides * ? and .",
            ],
            lines,
        )


class AddedProtectedTests(Fixture):
    """An added protected prefix keeps the branches and worktrees the shipped list lets go."""

    def test_an_added_protected_prefix_keeps_the_branches_and_worktrees_it_names(self) -> None:
        self.finished_branch("hotfix/login")
        self.finished_branch("topic")
        tree = self.area / "Hotfix" / "topic wt"
        git(self.clone, "worktree", "add", "--quiet", str(tree), "topic")
        finished, lines = self.sync()
        self.assertIsInstance(finished, dict, lines)
        shipped = rc.build_plan(str(self.clone), str(self.repos), rc.Services(gh=self.github))
        self.assertEqual(
            {"hotfix/login": "delete", "topic": "remove-worktree"},
            {branch["name"]: branch["action"] for branch in shipped["branches"]},
            "the shipped list alone lets both go",
        )
        policy = cleanup_policy.configured(protected="hotfix/")
        plan = rc.build_plan(str(self.clone), str(self.repos), rc.Services(gh=self.github), policy=policy)
        self.assertEqual(
            {"hotfix/login": ("keep", "protected"), "topic": ("keep", "worktree-protected")},
            {branch["name"]: (branch["action"], branch["detail"]) for branch in plan["branches"]},
        )
        self.assertEqual(["protected"], [entry["action"] for entry in plan["worktrees"]])
        self.assertEqual({"regenerable": "", "protected": "hotfix/", "regenerable_files": ""}, plan["policy"])
        rc.save_plan(self.plan_file, plan)
        _, applied = self.apply()
        self.assertEqual([], facts(applied, "DELETED") + facts(applied, "REMOVED"))
        self.assertIsNotNone(self.tip("hotfix/login"))
        self.assertIsNotNone(self.tip("topic"))
        self.assertTrue(tree.is_dir())
        self.assertIn(
            "  Protected worktrees:     1 (preserved)", "\n".join(fields[0] for fields in facts(applied, "SUMMARY"))
        )


class PolicyLinesTests(Fixture):
    """The lines a sweep and the report print naming the lists the sweep used."""

    def sweep(self, *extra: str) -> tuple[int, list[str]]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = rc.main(
                ["sweep", "--repos-root", str(self.repos), *extra],
                rc.Services(gh=self.github),
            )
        return code, output.getvalue().splitlines()

    def report(self) -> tuple[int, list[str]]:
        return self.invoke("report", "--record", str(self.root / "plans"))

    def test_the_sweep_names_the_lists_it_used_after_plans_and_the_report_repeats_them(self) -> None:
        policy_file = cleanup_policy.POLICY_FILE.as_posix()
        code, lines = self.sweep()
        self.assertEqual(0, code, lines)
        self.assertEqual(f"POLICY\tdefaults\t{policy_file}", lines[1], "it follows PLANS")
        self.assertEqual([], facts(lines, "ADDED") + facts(lines, "REFUSED_ENTRY"))
        self.assertEqual(
            {"regenerable": "", "protected": "", "regenerable_files": ""}, rc.load_plan(self.plan_file)["policy"]
        )

        code, lines = self.sweep(
            "--regenerable",
            ".venv ../cache bin .tox=tox.ini",
            "--regenerable-files",
            "coverage.xml * *.csproj.user",
            "--protected",
            "hotfix/ Release/",
        )
        self.assertEqual(0, code, lines)
        used = [
            f"POLICY\tdefaults+additions\t{policy_file}",
            "ADDED\tregenerable\t.venv",
            "ADDED\tregenerable\t.tox=tox.ini",
            "ADDED\tregenerable-files\tcoverage.xml",
            "ADDED\tregenerable-files\t*.csproj.user",
            "ADDED\tprotected\thotfix/",
            "REFUSED_ENTRY\tregenerable\t../cache\tis a parent-relative path, which reaches outside the worktree",
            "REFUSED_ENTRY\tregenerable\tbin\tis a shipped entry; an addition cannot change the project files it needs",
            "REFUSED_ENTRY\tregenerable-files\t*\tis a pattern with no literal part, which would match every file; "
            "name a part of the file name besides * ? and .",
        ]
        self.assertEqual(used, lines[1:10])
        self.assertEqual(
            {
                "regenerable": ".venv ../cache bin .tox=tox.ini",
                "protected": "hotfix/ Release/",
                "regenerable_files": "coverage.xml * *.csproj.user",
            },
            rc.load_plan(self.plan_file)["policy"],
        )
        code, reported = self.report()
        self.assertEqual(0, code, reported)
        self.assertEqual(used, reported[: len(used)])

    def test_lists_joined_to_their_options_read_as_the_skill_renders_them_empty_or_set(self) -> None:
        # SKILL.md joins each list to its option, so an empty setting arrives as --regenerable= in every shell.
        code, lines = self.sweep("--regenerable=", "--regenerable-files=", "--protected=")
        self.assertEqual(0, code, lines)
        self.assertEqual(f"POLICY\tdefaults\t{cleanup_policy.POLICY_FILE.as_posix()}", lines[1])
        self.assertEqual(
            {"regenerable": "", "protected": "", "regenerable_files": ""}, rc.load_plan(self.plan_file)["policy"]
        )
        code, lines = self.sweep(
            "--regenerable=.venv .tox=tox.ini", "--regenerable-files=coverage.xml .DS_Store", "--protected=hotfix/"
        )
        self.assertEqual(0, code, lines)
        self.assertEqual(
            [
                "ADDED\tregenerable\t.venv",
                "ADDED\tregenerable\t.tox=tox.ini",
                "ADDED\tregenerable-files\tcoverage.xml",
                "ADDED\tregenerable-files\t.DS_Store",
                "ADDED\tprotected\thotfix/",
            ],
            lines[2:7],
        )

    def test_a_broken_shipped_policy_stops_the_sweep_before_anything_runs(self) -> None:
        broken = self.root / "cleanup-policy.json"
        broken.write_text('{"schema_version": 2}\n', encoding="utf-8")
        output = io.StringIO()
        with mock.patch.object(cleanup_policy, "POLICY_FILE", broken), contextlib.redirect_stdout(output):
            code = rc.main(
                ["sweep", "--repos-root", str(self.repos)],
                rc.Services(gh=self.github),
            )
        self.assertEqual(1, code)
        self.assertEqual(["FAILED"], [line.split("\t")[0] for line in output.getvalue().splitlines()])
        self.assertFalse((self.root / "plans").exists())
        self.assertEqual([], self.github.calls)

    def test_a_refusal_s_reason_holding_a_line_break_stays_in_its_field(self) -> None:
        # Every field of a policy line passes the one flattener: a reason that names what it refused may hold a
        # break, which split the REFUSED_ENTRY line before.
        policy = dataclasses.replace(
            cleanup_policy.configured(), refused=(cleanup_policy.Refused("a\u2028b", "names\nPOLICY\tx"),)
        )
        self.assertEqual("REFUSED_ENTRY\tregenerable\ta b\tnames POLICY x", rc.policy_lines(policy)[-1])


class RecordedPolicyTests(CleanupTestCase):
    """The policy a plan records, which every later command on the plan rebuilds."""

    def test_a_plan_whose_policy_is_not_the_recorded_configured_values_is_refused(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="repo cleanup plan ")).resolve()
        self.addCleanup(remove_tree, root)
        plan = root / "plan.json"
        recorded = written_plan()
        for policy in (
            {},
            {"regenerable": ".venv"},
            {"regenerable": ".venv", "protected": "hotfix/"},
            {"regenerable_files": "coverage.xml"},
        ):
            with self.subTest(policy=policy):
                rc.save_plan(plan, {**recorded, "policy": policy})
                self.assertEqual(policy, rc.load_plan(plan)["policy"])
        malformed_policies: list[object] = [
            [],
            "x",
            {"regenerable": 1},
            {"regenerable": None},
            {"regenerable_files": ["coverage.xml"]},
            {"other": ""},
        ]
        for malformed in malformed_policies:
            with self.subTest(policy=malformed):
                rc.save_plan(plan, {**recorded, "policy": malformed})
                with self.assertRaisesRegex(rc.CleanupError, "is not a repo-cleanup plan"):
                    rc.load_plan(plan)
        without = {field: value for field, value in recorded.items() if field != "policy"}
        rc.save_plan(plan, without)
        with self.assertRaisesRegex(rc.CleanupError, "plan must be an object with field policy"):
            rc.load_plan(plan)
        self.assertEqual(cleanup_policy.configured(), rc.policy_of({"policy": {}}), "no configured additions")
        self.assertEqual(
            cleanup_policy.configured(".venv", "hotfix/"),
            rc.policy_of({"policy": {"regenerable": ".venv", "protected": "hotfix/"}}),
        )
        self.assertEqual(
            cleanup_policy.configured(".venv", "hotfix/", regenerable_files="coverage.xml"),
            rc.policy_of(
                {"policy": {"regenerable": ".venv", "protected": "hotfix/", "regenerable_files": "coverage.xml"}}
            ),
            "each recorded value reaches its own list",
        )
