"""The plan file the confirmation commands take: they delete only what a sweep offered, so a plan this script did not
save, or one changed since it saved it, is refused before anything is deleted, and a missing or malformed field ends
in the documented refusal, never a traceback."""

from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import private_folder
import repo_cleanup as rc
from test_permission_denial import makes_file_links
from test_repo_cleanup import (
    GIT_CONFIG,
    UNNAMEABLE,
    CleanupTestCase,
    Fixture,
    build_template,
    facts,
    git,
    link_folder,
    written_plan,
)
from tree_removal import remove_tree

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = unittest.skipUnless(makes_file_links(), "Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}

# The settings conftest.py adds to the global configuration of every home this suite's git runs in.
git_config = GIT_CONFIG

# The refusals, by what they name after the plan's path; independent of the script's own wording constants.
NOT_SAVED = "is not a plan repo-cleanup saved at this path, so it may name what no sweep offered (the seals folder "
CHANGED = (
    "changed since repo-cleanup last saved this plan there, so it may name what no sweep offered; run the sweep again"
)
OTHER_AREAS = "names worktree areas other than the ones a sweep derives for"
NOT_A_PLAN = "is not a repo-cleanup plan: "
LINKED = "is a link or junction, which repo-cleanup never saves a "
FILE_LINKS = "a symbolic link to a file needs a privilege there, and a junction names only a folder"
# What a refusal of the seals folder asks of the user: every folder above it counts, and TMPDIR serves whenever
# XDG_RUNTIME_DIR is not followed, not only where it is unset.
SEALS_REMEDY = (
    "make it a folder only you own and can write, where only root or you can rename it or any folder above it, or run "
    "from a session whose XDG_RUNTIME_DIR names such a folder, or whose TMPDIR does whenever XDG_RUNTIME_DIR is unset "
    "or not followed, then run the sweep again"
)


# Starts repo_cleanup.py with the arguments it is given where no temporary directory can be found, as a sandbox that
# denies every write to TMPDIR, /tmp, /var/tmp, and the working directory leaves it: `tempfile.gettempdir` raises.
NO_TEMPORARY_DIRECTORY = (
    "import runpy, sys, tempfile\n"
    "def unusable():\n"
    "    raise FileNotFoundError(2, 'No usable temporary directory found')\n"
    "tempfile.gettempdir = unusable\n"
    "script = sys.argv[1]\n"
    "sys.argv = sys.argv[1:]\n"
    "sys.path.insert(0, script.rpartition('/')[0])\n"
    "runpy.run_path(script, run_name='__main__')\n"
)


def without_temporary_directory(*arguments: str) -> subprocess.CompletedProcess[str]:
    """Run repo_cleanup.py with `arguments` where no temporary directory can be found and no runtime directory is
    set."""
    script = Path(rc.__file__).resolve().as_posix()
    environment = {name: value for name, value in os.environ.items() if name != "XDG_RUNTIME_DIR"}
    return subprocess.run(
        [sys.executable, "-B", "-c", NO_TEMPORARY_DIRECTORY, script, *arguments],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**environment, "PYTHONIOENCODING": "utf-8"},
        check=False,
    )


def setUpModule() -> None:
    """Build the repositories every Fixture test starts from, with Git isolated as each test isolates it."""
    build_template()


class PlanSealTests(Fixture):
    """A swept repository offering a local-only branch and a leftover directory, beside a branch with an open pull
    request and a folder outside every worktree area, which the sweep offers neither of."""

    @override
    def setUp(self) -> None:
        super().setUp()
        git(self.clone, "branch", "scratch", "main")
        self.open_tip = self.push_branch("open-work")
        self.github.pull("open-work", "OPEN", self.open_tip)
        self.leftover = self.area / "leftover"
        self.leftover.mkdir(parents=True)
        (self.leftover / "notes.txt").write_text("left behind\n", encoding="utf-8")
        self.outside = self.root / "outside" / "kept"
        self.outside.mkdir(parents=True)
        (self.outside / "precious.txt").write_text("the user's\n", encoding="utf-8")
        code, lines = self.invoke("sweep", "--repos-root", str(self.repos), "my repo")
        self.assertEqual(0, code, lines)
        self.assertEqual([[self.plan_file.as_posix()]], facts(lines, "PLAN"))
        self.assertEqual([["scratch"]], facts(lines, "CONFIRM_LOCAL"))
        self.assertEqual([[self.leftover.as_posix()]], facts(lines, "ORPHAN"))
        self.swept = self.plan_file.read_bytes()

    def rewrite(self, change: Callable[[dict[str, Any]], None], path: Path | None = None) -> Path:
        """Write the swept plan, changed by `change`, to `path` (the plan file itself by default) without its seal, in
        JSON's compact form."""
        plan = json.loads(self.swept)
        change(plan)
        target = path or self.plan_file
        target.write_bytes(json.dumps(plan).encode("utf-8"))
        return target

    def confirmations(self, plan: Path) -> list[tuple[int, list[str]]]:
        """Each confirmation command on `plan`, naming what the sweep offered, what it kept, and what lies outside."""
        return [
            self.invoke("delete-local", "--plan", str(plan), "--branch", "scratch", "--branch", "open-work"),
            self.invoke("force-delete", "--plan", str(plan), "--branch", "open-work", "--branch", "scratch"),
            self.invoke(
                "remove-directory", "--plan", str(plan), "--path", str(self.leftover), "--path", str(self.outside)
            ),
        ]

    def assert_refused(self, plan: Path, refusal: str, *, printing: bool = False) -> None:
        """Each confirmation command, and with `printing` the report of the sweep whose record names the plan, ends in
        `refusal` alone, deleting nothing."""
        runs = [(str(plan), run) for run in self.confirmations(plan)]
        if printing:
            self.assertEqual(self.plan_file, plan, "the record names only the plan the sweep saved")
            # The report names the plan as the sweep printed it.
            runs.append((plan.as_posix(), self.invoke("report", "--record", str(plan.parent))))
        for named, (code, lines) in runs:
            self.assertEqual(1, code, lines)
            self.assertEqual(1, len(lines), lines)
            self.assertTrue(lines[0].startswith(f"FAILED\t{named} {refusal}"), lines)
        self.assert_untouched()

    def assert_untouched(self) -> None:
        self.assertEqual(self.open_tip, self.tip("open-work"))
        self.assertIsNotNone(self.tip("scratch"))
        self.assertTrue((self.leftover / "notes.txt").is_file())
        self.assertTrue((self.outside / "precious.txt").is_file())

    def test_an_untouched_plan_deletes_what_the_sweep_offered_and_each_command_reseals_it(self) -> None:
        code, lines = self.invoke("delete-local", "--plan", str(self.plan_file), "--branch", "scratch")
        self.assertEqual((0, [["scratch"]]), (code, facts(lines, "DELETED")), lines)
        self.assertNotEqual(self.swept, self.plan_file.read_bytes(), "the command recorded what it did")
        code, lines = self.invoke("remove-directory", "--plan", str(self.plan_file), "--path", str(self.leftover))
        self.assertEqual((0, [[self.leftover.as_posix()]]), (code, facts(lines, "DELETED_DIR")), lines)
        self.assertFalse(self.leftover.exists())
        code, lines = self.invoke("force-delete", "--plan", str(self.plan_file), "--branch", "open-work")
        self.assertEqual(
            (1, [["open-work", "not reported UNMERGED by this plan"]]), (code, facts(lines, "PRESERVED")), lines
        )
        self.assertEqual(self.open_tip, self.tip("open-work"))

    def test_a_confirmation_naming_what_the_plan_never_offered_returns_false_and_the_help_says_where_plans_go(
        self,
    ) -> None:
        services = rc.Services(gh=self.github)
        with contextlib.redirect_stdout(io.StringIO()):
            for force in (False, True):
                self.assertIs(False, rc.confirm(str(self.plan_file), ["open-work"], services, force=force))
            self.assertIs(False, rc.remove_directories(str(self.plan_file), [str(self.outside)], services))
            self.assertIs(True, rc.confirm(str(self.plan_file), ["scratch"], services, force=False))
        self.assert_untouched_but_scratch()
        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(SystemExit):
            rc.main(["sweep", "--help"])
        self.assertIn(
            "--record RECORD the directory an earlier sweep printed as PLANS, to keep this sweep's plans and record "
            "there; without it, a new temporary directory",
            " ".join(output.getvalue().split()),
        )

    def assert_untouched_but_scratch(self) -> None:
        self.assertEqual(self.open_tip, self.tip("open-work"))
        self.assertIsNone(self.tip("scratch"))
        self.assertTrue((self.outside / "precious.txt").is_file())

    def test_a_plan_changed_after_the_sweep_saved_it_is_refused_before_anything_is_deleted(self) -> None:
        other = self.repos / "other repo"
        git(self.root, "clone", "--quiet", str(self.remote), str(other))
        outside_area = str(self.outside.parent)

        def area_outside(plan: dict[str, Any]) -> None:
            plan["orphan_areas"] = [outside_area]
            plan["events"].append(["ORPHAN", self.outside.as_posix()])

        def other_root(plan: dict[str, Any]) -> None:
            plan["repo_root"] = other.as_posix()

        def unoffered_anchor(plan: dict[str, Any]) -> None:
            plan["worktree_area"] = str(self.root / "outside" / "Worktrees")
            plan["events"].append(["ORPHAN", self.outside.as_posix()])

        def unoffered_branch(plan: dict[str, Any]) -> None:
            plan["events"].append(["UNMERGED", "open-work", self.open_tip])
            plan["events"].append(["CONFIRM_LOCAL", "open-work"])

        def reformatted(plan: dict[str, Any]) -> None:
            del plan  # only the layout changes: the seal holds the plan's bytes, not its meaning

        tampers = {
            "an area outside the repository": area_outside,
            "another repository's root": other_root,
            "an anchor the sweep never offered": unoffered_anchor,
            "a branch the sweep never offered": unoffered_branch,
            "the same plan reformatted": reformatted,
        }
        for name, change in tampers.items():
            with self.subTest(name):
                self.assert_refused(self.rewrite(change), CHANGED, printing=True)
        self.plan_file.write_bytes(self.swept)
        code, lines = self.invoke("delete-local", "--plan", str(self.plan_file), "--branch", "scratch")
        self.assertEqual((0, [["scratch"]]), (code, facts(lines, "DELETED")), "the plan as saved still works")

    def test_a_plan_file_the_script_never_saved_there_is_refused(self) -> None:
        # Unchanged but elsewhere, as a copy inside a repository or a file the caller wrote would be.
        for copy in (self.clone / "plan.json", self.root / "plans" / "copy.json"):
            with self.subTest(copy=copy):
                shutil.copyfile(self.plan_file, copy)
                self.assert_refused(copy, NOT_SAVED)

    @unittest.skipIf(sys.platform == "win32", FILE_LINKS)
    def test_a_plan_named_through_a_link_to_its_file_is_refused_and_the_plan_it_names_stays_usable(self) -> None:
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        link = elsewhere / "link.json"
        link.symlink_to(self.plan_file)
        self.assert_refused(link, LINKED + "plan as; name the file itself, at the path the sweep printed")
        # A trailing separator makes lstat follow the link, while the read and the save open the link itself.
        for spelled in (f"{link}{os.sep}", f"{link}{os.sep}."):
            with self.subTest(spelled=spelled):
                code, lines = self.invoke("delete-local", "--plan", spelled, "--branch", "scratch")
                self.assertEqual(1, code, lines)
                self.assertEqual(1, len(lines), lines)
                self.assertTrue(lines[0].startswith(f"FAILED\t{spelled} {LINKED}plan as"), lines)
        self.assert_untouched()
        self.assertTrue(link.is_symlink(), "the refused commands left the link a link")
        self.assertEqual(self.swept, self.plan_file.read_bytes())
        code, lines = self.invoke("delete-local", "--plan", str(self.plan_file), "--branch", "scratch")
        self.assertEqual((0, [["scratch"]]), (code, facts(lines, "DELETED")), lines)
        code, lines = self.invoke("report", "--record", str(self.plan_file.parent))
        self.assertEqual(0, code, lines)

    def test_a_plan_named_through_a_linked_folder_is_read_and_saved_as_the_file_it_names(self) -> None:
        linked = self.root / "linked plans"
        link_folder(self.plan_file.parent, linked)
        code, lines = self.invoke("delete-local", "--plan", str(linked / self.plan_file.name), "--branch", "scratch")
        self.assertEqual((0, [["scratch"]]), (code, facts(lines, "DELETED")), lines)
        self.assertNotEqual(self.swept, self.plan_file.read_bytes(), "the save went to the file the folder holds")
        code, lines = self.invoke("report", "--record", str(self.plan_file.parent))
        self.assertEqual(0, code, lines)

    def test_a_resealed_plan_whose_areas_or_root_are_not_derived_from_its_repository_is_refused(self) -> None:
        # Saved through the script's own save, so the seal matches: the derived areas and the live repository are
        # checked as well.
        not_a_repository = self.root / "outside"

        def save(change: Callable[[dict[str, Any]], None]) -> None:
            plan = json.loads(self.swept)
            change(plan)
            rc.save_plan(self.plan_file, plan)

        def area_outside(plan: dict[str, Any]) -> None:
            plan["orphan_areas"] = [str(self.outside.parent), plan["orphan_areas"][1]]

        def unoffered_anchor(plan: dict[str, Any]) -> None:
            plan["worktree_area"] = str(not_a_repository / "Worktrees")

        def other_name(plan: dict[str, Any]) -> None:
            plan["repo_name"] = "other repo"

        def relative_root(plan: dict[str, Any]) -> None:
            plan["repo_root"] = "my repo"

        for name, change in {
            "an area outside the repository": area_outside,
            "an anchor the sweep never offered": unoffered_anchor,
            "another repository's name": other_name,
            "a relative root": relative_root,
        }.items():
            with self.subTest(name):
                save(change)
                self.assert_refused(self.plan_file, OTHER_AREAS)

        def moved_root(plan: dict[str, Any]) -> None:
            root = not_a_repository / "my repo"
            plan["repo_root"] = root.as_posix()
            plan["orphan_areas"][1] = str(root / ".claude" / "worktrees")

        save(moved_root)
        root = (not_a_repository / "my repo").as_posix()
        for code, lines in self.confirmations(self.plan_file):
            self.assertEqual((1, [f"FAILED\t{root} is not a git repository"]), (code, lines))
        self.assert_untouched()

    def test_a_plan_with_a_missing_or_malformed_field_ends_in_the_refusal_not_a_traceback(self) -> None:
        def without(field: str) -> Callable[[dict[str, Any]], None]:
            return lambda plan: plan.pop(field)

        def setting(path: list[Any], value: object) -> Callable[[dict[str, Any]], None]:
            def change(plan: dict[str, Any]) -> None:
                holder: Any = plan
                for key in path[:-1]:
                    holder = holder[key]
                holder[path[-1]] = value

            return change

        swept = json.loads(self.swept)
        self.assertTrue(swept["branches"] and swept["events"], "the sweep planned branches and recorded events")
        fields = [
            "schema_version",
            "repo_root",
            "repo_name",
            "worktree_area",
            "orphan_areas",
            "default",
            "branches",
            "worktrees",
            "fastforward",
            "fastforward_skipped",
            "diverged",
            "policy",
            "applied",
            "events",
        ]
        changes: dict[str, tuple[Callable[[dict[str, Any]], None], str]] = {
            **{f"no {field}": (without(field), f"plan must be an object with field {field}") for field in fields},
            "no branch sha": (
                lambda plan: plan["branches"][0].pop("sha"),
                "branches[0] must be an object with field sha",
            ),
            "a null repository root": (setting(["repo_root"], None), "repo_root must be a non-empty string"),
            "an area that is not a string": (setting(["orphan_areas", 0], 7), "orphan_areas[0] must be a non-empty"),
            "an event with too few fields": (
                setting(["events", 0], ["UNMERGED", "scratch"]),
                "events[0] must be a UNMERGED event with 2 fields",
            ),
            "an event of an unknown kind": (setting(["events", 0], ["DELETE_ALL", "x"]), "events[0][0] must be one"),
            "an events list that is an object": (setting(["events"], {}), "events must be an array"),
            "digests of what was offered that are not an object": (
                setting(["orphan_digests"], []),
                "orphan_digests must be an object, found an array",
            ),
            "a digest of what was offered that is not one": (
                setting(["orphan_digests", self.leftover.as_posix()], "ab"),
                f"orphan_digests[{self.leftover.as_posix()!r}] must be a lowercase hexadecimal digest of 64 characters",
            ),
            "an unknown field": (
                setting(["extra"], 1),
                'plan must be an object of known fields, found unknown field "',
            ),
        }
        for name, (change, detail) in changes.items():
            with self.subTest(name):
                plan = json.loads(self.swept)
                change(plan)
                rc.save_plan(self.plan_file, plan)
                runs = [(str(self.plan_file), run) for run in self.confirmations(self.plan_file)]
                report = self.invoke("report", "--record", str(self.plan_file.parent))
                runs.append((self.plan_file.as_posix(), report))
                for named, (code, lines) in runs:
                    self.assertEqual(1, code, lines)
                    self.assertEqual(1, len(lines), lines)
                    self.assertTrue(lines[0].startswith(f"FAILED\t{named} {NOT_A_PLAN}{detail}"), lines)
                self.assert_untouched()

    def test_a_sweep_record_changed_after_the_sweep_saved_it_is_refused_by_the_report_and_a_later_sweep(self) -> None:
        plans = self.root / "plans"
        record = plans / rc.SWEEP_RECORD
        saved = record.read_bytes()
        changed = json.loads(saved)
        changed["repositories"][0]["lines"] = ["SUMMARY\tmy repo cleanup complete:"]
        refusal = (
            f"FAILED\t{record} changed since repo-cleanup last saved this sweep record there, so it may name what no "
            "sweep offered; run the sweep again"
        )
        for name, data in {
            "changed": json.dumps(changed).encode("utf-8"),
            "reformatted": json.dumps(json.loads(saved)).encode("utf-8"),
        }.items():
            with self.subTest(name):
                record.write_bytes(data)
                for arguments in (
                    ["report", "--record", str(plans)],
                    ["sweep", "--repos-root", str(self.repos), "--record", str(plans), "--skip-checkout", "my repo"],
                ):
                    code, lines = self.invoke(*arguments)
                    self.assertEqual(1, code, lines)
                    self.assertEqual(1, len(lines), lines)
                    self.assertTrue(lines[0].startswith(refusal), lines)
                    self.assertEqual(data, record.read_bytes(), "the refused sweep wrote nothing")
        record.write_bytes(saved)
        code, lines = self.invoke("report", "--record", str(plans))
        self.assertEqual(0, code, lines)

    def test_the_report_refuses_a_changed_plan_its_sealed_record_names(self) -> None:
        self.rewrite(lambda plan: plan["events"].append(["DELETED", "scratch"]))
        code, lines = self.invoke("report", "--record", str(self.root / "plans"))
        self.assertEqual(1, code, lines)
        self.assertEqual(1, len(lines), lines)
        self.assertTrue(lines[0].startswith(f"FAILED\t{self.plan_file.as_posix()} {CHANGED}"), lines)

    def test_a_plan_whose_stat_fails_is_refused_as_unreadable_before_anything_is_deleted(self) -> None:
        # The plan reads, but every stat of it fails, as the save each command ends with does.
        real_stat = os.stat
        plan = os.path.normcase(str(self.plan_file))

        def stat(path: Any, *arguments: Any, **keywords: Any) -> os.stat_result:
            if os.path.normcase(os.fsdecode(path)) == plan:
                raise PermissionError(13, "Permission denied", os.fsdecode(path))
            return real_stat(path, *arguments, **keywords)

        with mock.patch("os.stat", stat):
            runs = [*self.confirmations(self.plan_file), self.invoke("report", "--record", str(self.plan_file.parent))]
        for code, lines in runs:
            self.assertEqual(1, code, lines)
            self.assertEqual(1, len(lines), lines)
            self.assertTrue(lines[0].startswith("FAILED\tcannot read plan "), lines)
            self.assertIn("Permission denied", lines[0])
        self.assert_untouched()
        self.assertEqual(self.swept, self.plan_file.read_bytes(), "no command saved the plan")

    def test_a_branch_named_only_by_unicode_whitespace_is_preserved_and_the_rest_cleaned(self) -> None:
        # Git accepts a name of a no-break space; its flattened form names nothing, so it is never offered.
        blank = "\u00a0"
        git(self.clone, "branch", blank, "main")
        code, lines = self.invoke("sweep", "--repos-root", str(self.repos), "my repo")
        self.assertEqual([[f"{self.repos.as_posix()}/my repo", "cleaned"]], facts(lines, "REPO"), lines)
        self.assertEqual([], facts(lines, "ERROR"), lines)
        plan = rc.load_plan(self.plan_file)
        self.assertIn(blank, [branch["name"] for branch in plan["branches"]])
        self.assertIn(["PRESERVED", "", UNNAMEABLE.format("")], plan["events"], "listed by its flattened form")
        code, lines = self.invoke("delete-local", "--plan", str(self.plan_file), "--branch", "scratch")
        self.assertEqual((0, [["scratch"]]), (code, facts(lines, "DELETED")), lines)
        self.assertIsNotNone(self.tip(blank))

    def test_a_record_directory_inside_a_skills_directory_is_refused_before_the_sweep_writes_there(self) -> None:
        home = self.root / "home"
        record = home / ".claude" / "skills" / "repo-cleanup" / "plans"
        record.mkdir(parents=True)
        shutil.copyfile(self.root / "plans" / rc.SWEEP_RECORD, record / rc.SWEEP_RECORD)
        before = sorted(path.name for path in record.iterdir())
        with mock.patch.dict(os.environ, {"USERPROFILE": str(home), "HOME": str(home)}):
            code, lines = self.invoke(
                "sweep", "--repos-root", str(self.repos), "--record", str(record), "--skip-checkout", "my repo"
            )
        self.assertEqual(1, code, lines)
        self.assertEqual(1, len(lines), lines)
        self.assertTrue(lines[0].startswith(f"FAILED\t{record} is inside the skills directory "), lines)
        self.assertEqual(before, sorted(path.name for path in record.iterdir()))


class PlanFieldTests(CleanupTestCase):
    """What the plan reader accepts and refuses, field by field, on plans saved with the script's own writer."""

    @override
    def setUp(self) -> None:
        super().setUp()
        root = Path(tempfile.mkdtemp(prefix="repo cleanup fields ")).resolve()
        self.addCleanup(remove_tree, root)
        self.plan = root / "plan.json"

    def read(self, plan: dict[str, Any]) -> dict[str, Any]:
        rc.save_plan(self.plan, plan)
        return rc.load_plan(self.plan)

    def refused(self, plan: dict[str, Any], detail: str) -> None:
        rc.save_plan(self.plan, plan)
        with self.assertRaises(rc.CleanupError) as raised:
            rc.load_plan(self.plan)
        self.assertTrue(str(raised.exception).startswith(f"{self.plan} {NOT_A_PLAN}{detail}"), raised.exception)

    def test_a_branch_name_of_unicode_whitespace_is_read_wherever_a_plan_names_a_branch(self) -> None:
        for blank in ("\u00a0", "\u3000", " "):
            with self.subTest(name=repr(blank)):
                plan = written_plan(
                    default={"name": blank, "status": "up to date"},
                    branches=[
                        {
                            "name": blank,
                            "category": "local",
                            "pr": "NONE",
                            "sha": "a" * 40,
                            "action": "ask-delete",
                            "detail": "",
                            "worktree": None,
                        }
                    ],
                    worktrees=[
                        {"path": "/repos/Worktrees/my repo/wt", "branch": blank, "action": "keep", "detail": ""}
                    ],
                    fastforward=[{"branch": blank, "sha": "a" * 40, "target": "b" * 40, "worktree": None}],
                    fastforward_skipped=[{"branch": blank, "behind": 1, "reason": "changes"}],
                    diverged=[{"branch": blank, "ahead": 1, "behind": 2}],
                    sync={
                        "default": {"name": blank, "note": ""},
                        "checkout": "current",
                        "fast_forward": ["current"],
                        "behind": 0,
                    },
                )
                self.assertEqual(plan, self.read(plan))

    def test_the_sync_record_is_read_and_a_failed_outcome_needs_its_reason(self) -> None:
        synced = {
            "default": {"name": "main", "note": ""},
            "checkout": "switched",
            "fast_forward": ["failed", "not a fast-forward"],
            "behind": 2,
        }
        self.assertEqual(synced, self.read(written_plan(sync=synced))["sync"])
        cases: dict[str, tuple[dict[str, Any], str]] = {
            "a failed outcome without its reason": (
                {**synced, "fast_forward": ["failed"]},
                "sync.fast_forward must be a failed outcome with its reason",
            ),
            "no outcome": ({**synced, "fast_forward": []}, "sync.fast_forward must be a non-empty array"),
            "no checkout": ({key: synced[key] for key in ("default", "fast_forward", "behind")}, "sync must be"),
            "a negative count behind": ({**synced, "behind": -1}, "sync.behind must be an integer of at least 0"),
            "a note that is not a string": (
                {**synced, "default": {"name": "main", "note": 3}},
                "sync.default.note must be a string",
            ),
            "a default with no note": (
                {**synced, "default": {"name": "main"}},
                "sync.default must be an object with field note",
            ),
            "an unknown default field": (
                {**synced, "default": {"name": "main", "note": "", "other": ""}},
                "sync.default must be an object of known fields",
            ),
        }
        for name, (value, detail) in cases.items():
            with self.subTest(name):
                self.refused(written_plan(sync=value), detail)

    def test_stopped_and_the_default_branch_are_read_by_their_kinds(self) -> None:
        for marker in ("stopped", "confirmation_stopped"):
            self.assertEqual("git vanished", self.read(written_plan(**{marker: "git vanished"}))[marker])
        refused = ["scratch", "/area/old task"]
        self.assertEqual(refused, self.read(written_plan(confirmation_refused=refused))["confirmation_refused"])
        cases: dict[str, tuple[dict[str, Any], str]] = {
            "a confirmation's refusals that are not a list": (
                written_plan(confirmation_refused="scratch"),
                "confirmation_refused must be",
            ),
            "a confirmation's refusal that is not a string": (
                written_plan(confirmation_refused=[1]),
                "confirmation_refused[0] must be",
            ),
            "a stopped marker that is not a string": (written_plan(stopped=1), "stopped must be a non-empty string"),
            "an empty stopped marker": (written_plan(stopped=""), "stopped must be a non-empty string"),
            "a confirmation's stopped marker that is not a string": (
                written_plan(confirmation_stopped=1),
                "confirmation_stopped must be a non-empty string",
            ),
            "an empty confirmation's stopped marker": (
                written_plan(confirmation_stopped=""),
                "confirmation_stopped must be a non-empty string",
            ),
            "no default status": (
                written_plan(default={"name": "main"}),
                "default must be an object with field status",
            ),
            "a null default name": (
                written_plan(default={"name": None, "status": "up to date"}),
                "default.name must be a string",
            ),
            "an empty default status": (
                written_plan(default={"name": "main", "status": ""}),
                "default.status must be a non-empty string",
            ),
        }
        for name, (plan, detail) in cases.items():
            with self.subTest(name):
                self.refused(plan, detail)

    def test_each_nested_entry_is_read_field_by_field(self) -> None:
        branch = {
            "name": "topic",
            "category": "gone",
            "pr": "MERGED",
            "sha": "a" * 40,
            "action": "delete",
            "detail": "",
            "worktree": None,
        }
        tree = {"path": "/repos/Worktrees/my repo/wt", "branch": None, "action": "ask", "detail": "clean", "sha": ""}
        move = {"branch": "topic", "sha": "a" * 40, "target": "b" * 40, "worktree": "/repos/Worktrees/my repo/wt"}
        plan = written_plan(
            branches=[branch],
            worktrees=[tree],
            fastforward=[move],
            fastforward_skipped=[{"branch": "topic", "behind": 3, "reason": "changes"}],
            diverged=[{"branch": "topic", "ahead": 1, "behind": 2}],
        )
        self.assertEqual(plan, self.read(plan))
        cases: dict[str, tuple[dict[str, Any], str]] = {
            "a branch of an unknown category": (
                written_plan(branches=[{**branch, "category": "remote"}]),
                "branches[0].category must be one of",
            ),
            "a branch with an empty sha": (
                written_plan(branches=[{**branch, "sha": ""}]),
                "branches[0].sha must be a non-empty string",
            ),
            "a branch whose worktree is a number": (
                written_plan(branches=[{**branch, "worktree": 1}]),
                "branches[0].worktree must be a non-empty string or null",
            ),
            "a worktree with no detail": (
                written_plan(worktrees=[{key: tree[key] for key in ("path", "branch", "action")}]),
                "worktrees[0] must be an object with field detail",
            ),
            "a worktree whose sha is null": (
                written_plan(worktrees=[{**tree, "sha": None}]),
                "worktrees[0].sha must be a string",
            ),
            "a worktree with an empty path": (
                written_plan(worktrees=[{**tree, "path": ""}]),
                "worktrees[0].path must be a non-empty string",
            ),
            "a fast-forward with no target": (
                written_plan(fastforward=[{key: move[key] for key in ("branch", "sha", "worktree")}]),
                "fastforward[0] must be an object with field target",
            ),
            "a skipped fast-forward behind by a boolean": (
                written_plan(fastforward_skipped=[{"branch": "topic", "behind": True, "reason": "changes"}]),
                "fastforward_skipped[0].behind must be an integer of at least 0",
            ),
            "a diverged branch ahead by a string": (
                written_plan(diverged=[{"branch": "topic", "ahead": "1", "behind": 2}]),
                "diverged[0].ahead must be an integer of at least 0",
            ),
            "an applied flag that is a number": (written_plan(applied=1), "applied must be a boolean"),
        }
        for name, (value, detail) in cases.items():
            with self.subTest(name):
                self.refused(value, detail)

    def test_a_path_with_no_seal_is_refused_as_never_saved_there_and_a_changed_one_as_changed(self) -> None:
        rc.save_plan(self.plan, written_plan())
        rc.seal_file(self.plan).unlink()
        with self.assertRaises(rc.CleanupError) as raised:
            rc.load_plan(self.plan)
        self.assertEqual(
            f"{self.plan} is not a plan repo-cleanup saved at this path, so it may name what no sweep offered (the "
            f"seals folder {rc.SEALS} holds no seal for it); run the sweep again for a new plan",
            str(raised.exception),
        )
        rc.save_plan(self.plan, written_plan())
        self.plan.write_bytes(self.plan.read_bytes() + b" ")
        with self.assertRaises(rc.CleanupError) as raised:
            rc.load_plan(self.plan)
        self.assertEqual(
            f"{self.plan} changed since repo-cleanup last saved this plan there, so it may name what no sweep "
            "offered; run the sweep again for a new plan",
            str(raised.exception),
        )

    @unittest.skipIf(sys.platform == "darwin", "APFS and HFS+ refuse a name that is not valid UTF-8")
    def test_a_plan_path_holding_a_lone_surrogate_is_sealed_and_read_back(self) -> None:
        # A name of bytes that are not UTF-8 reaches Python as a lone surrogate, which the seal's name must hash.
        plan = self.plan.with_name("plan \udce9.json")
        rc.save_plan(plan, written_plan())
        self.assertEqual(written_plan(), rc.load_plan(plan))
        self.assertNotEqual(rc.seal_file(plan), rc.seal_file(self.plan))

    def test_each_refusal_names_the_field_it_refuses_and_what_it_found(self) -> None:
        branch = {
            "name": "topic",
            "category": "gone",
            "pr": "MERGED",
            "sha": "a" * 40,
            "action": "delete",
            "detail": "",
            "worktree": None,
        }
        tree = {"path": "/repos/Worktrees/my repo/wt", "branch": "topic", "action": "keep", "detail": ""}
        move = {"branch": "topic", "sha": "a" * 40, "target": "b" * 40, "worktree": None}
        synced = {
            "default": {"name": "main", "note": ""},
            "checkout": "current",
            "fast_forward": ["current"],
            "behind": 0,
        }
        cases: list[tuple[dict[str, Any], str]] = [
            (written_plan(branches=[{**branch, "name": 1}]), "branches[0].name must be a string, found integer 1"),
            (
                written_plan(branches=[{**branch, "detail": 1}]),
                "branches[0].detail must be a string, found integer 1",
            ),
            (written_plan(worktrees=[{**tree, "branch": 1}]), "worktrees[0].branch must be a string, found integer 1"),
            (
                written_plan(worktrees=[{**tree, "action": 1}]),
                "worktrees[0].action must be a non-empty string, found integer 1",
            ),
            (written_plan(worktrees=[{**tree, "detail": 1}]), "worktrees[0].detail must be a string, found integer 1"),
            (
                written_plan(fastforward=[{**move, "branch": 1}]),
                "fastforward[0].branch must be a string, found integer 1",
            ),
            (
                written_plan(fastforward=[{**move, "target": 1}]),
                "fastforward[0].target must be a non-empty string, found integer 1",
            ),
            (
                written_plan(fastforward=[{**move, "worktree": 1}]),
                "fastforward[0].worktree must be a non-empty string or null, found integer 1",
            ),
            (
                written_plan(diverged=[{"ahead": 1, "behind": 2}]),
                "diverged[0] must be an object with field branch, found an object without it",
            ),
            (
                written_plan(diverged=[{"branch": 1, "ahead": 1, "behind": 2}]),
                "diverged[0].branch must be a string, found integer 1",
            ),
            (
                written_plan(fastforward_skipped=[{"branch": "topic", "behind": 1, "reason": 1}]),
                "fastforward_skipped[0].reason must be a non-empty string, found integer 1",
            ),
            (
                written_plan(sync={**synced, "default": {"name": 1, "note": ""}}),
                "sync.default.name must be a string, found integer 1",
            ),
            (written_plan(sync={**synced, "checkout": 1}), "sync.checkout must be a non-empty string, found integer 1"),
            (
                written_plan(sync={**synced, "fast_forward": [1]}),
                "sync.fast_forward[0] must be a non-empty string, found integer 1",
            ),
            (
                written_plan(sync={**synced, "fast_forward": ["failed"]}),
                "sync.fast_forward must be a failed outcome with its reason, found no reason",
            ),
        ]
        for plan, detail in cases:
            with self.subTest(detail):
                rc.save_plan(self.plan, plan)
                with self.assertRaises(rc.CleanupError) as raised:
                    rc.load_plan(self.plan)
                self.assertEqual(f"{self.plan} {NOT_A_PLAN}{detail}", str(raised.exception))

    def test_an_event_is_refused_when_empty_or_of_the_wrong_count_or_kind_of_field(self) -> None:
        cases: list[tuple[list[Any], str]] = [
            ([], "events[0] must be a non-empty array, found an empty array"),
            (["UNMERGED", "topic"], "events[0] must be a UNMERGED event with 2 fields, found 1 field"),
            (["DELETED"], "events[0] must be a DELETED event with 1 fields, found 0 fields"),
            (
                ["CONFIRM_LOCAL", "topic", "/repos/Worktrees/my repo/wt", "extra"],
                "events[0] must be a CONFIRM_LOCAL event with 1 to 2 fields, found 3 fields",
            ),
            (["PRESERVED", 1, "why"], "events[0][1] must be a string, found integer 1"),
            (["PRESERVED", "topic", None], "events[0][2] must be a string, found null"),
        ]
        for event, detail in cases:
            with self.subTest(detail):
                rc.save_plan(self.plan, written_plan(events=[event]))
                with self.assertRaises(rc.CleanupError) as raised:
                    rc.load_plan(self.plan)
                self.assertEqual(f"{self.plan} {NOT_A_PLAN}{detail}", str(raised.exception))


class SealReadingTests(CleanupTestCase):
    """A seal repo-cleanup cannot read is refused as that, never as a plan changed since its save, and no plan or
    record is saved where the seals lie."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.root = Path(tempfile.mkdtemp(prefix="repo cleanup seal reading ")).resolve()
        self.addCleanup(remove_tree, self.root)

    def test_a_seal_that_is_not_utf_8_or_not_a_file_is_refused_as_unreadable(self) -> None:
        plan = self.root / "plan.json"
        record = self.root / rc.SWEEP_RECORD
        rc.save_plan(plan, written_plan())
        rc.save_plan(record, {"schema_version": rc.RECORD_SCHEMA_VERSION, "repositories": [], "policy": []})

        def not_utf_8(seal: Path) -> None:
            seal.write_bytes(b"\xff\xfe" + seal.read_bytes())

        def a_directory(seal: Path) -> None:
            seal.unlink()
            seal.mkdir()

        readers: list[tuple[Path, Callable[[], object], str]] = [
            (plan, lambda: rc.load_plan(plan), "plan"),
            (record, lambda: rc.read_record(self.root), "sweep record"),
        ]
        spoilers: dict[str, Callable[[Path], None]] = {"not UTF-8": not_utf_8, "a directory": a_directory}
        for name, spoil in spoilers.items():
            for path, read, what in readers:
                with self.subTest(name, what=what):
                    seal = rc.seal_file(path)
                    spoil(seal)
                    with self.assertRaises(rc.CleanupError) as raised:
                        read()
                    self.assertTrue(
                        str(raised.exception).startswith(f"cannot read the seal of {what} {path}: "), raised.exception
                    )
                    if seal.is_dir():
                        seal.rmdir()
                    rc.save_plan(path, json.loads(path.read_bytes()))
                    read()

    def test_a_missing_seal_is_still_refused_as_a_file_the_script_never_saved(self) -> None:
        plan = self.root / "plan.json"
        rc.save_plan(plan, written_plan())
        rc.seal_file(plan).unlink()
        with self.assertRaises(rc.CleanupError) as raised:
            rc.load_plan(plan)
        self.assertTrue(str(raised.exception).startswith(f"{plan} {NOT_SAVED}"), raised.exception)

    def test_no_plan_or_record_is_saved_inside_the_seals_folder(self) -> None:
        seals = rc.seals_location()
        for path in (seals / "plan.json", seals / "plans" / rc.SWEEP_RECORD):
            with self.subTest(path=path):
                with self.assertRaises(rc.CleanupError) as raised:
                    rc.save_plan(path, written_plan())
                self.assertEqual(
                    f"{path} is inside the seals folder {seals}; run the sweep again for a new plan",
                    str(raised.exception),
                )
                self.assertFalse(path.exists())
        self.assertEqual([], list(seals.iterdir()), "no seal was written either")
        rc.save_plan(self.root / "plan.json", written_plan())
        rc.load_plan(self.root / "plan.json")

    def test_a_plan_spelled_so_a_file_system_merges_it_with_the_seals_folder_is_refused(self) -> None:
        # APFS opens the long s as s, and a case-insensitive file system folds case, so either spelling would save a
        # plan beside its seals.
        seals = rc.seals_location()
        for spelled in (
            seals.with_name(seals.name.replace("seals", "\u017feals", 1)),
            seals.with_name(seals.name.upper()),
        ):
            path = spelled / "plan.json"
            with self.subTest(path=path):
                with self.assertRaises(rc.CleanupError) as raised:
                    rc.save_plan(path, written_plan())
                self.assertEqual(
                    f"{path} is inside the seals folder {seals}; run the sweep again for a new plan",
                    str(raised.exception),
                )
                self.assertFalse((seals / "plan.json").exists())

    @unittest.skipIf(sys.platform == "win32", FILE_LINKS)
    def test_a_plan_or_record_whose_own_name_is_a_link_is_neither_read_nor_saved_even_a_link_to_nothing(self) -> None:
        real = self.root / "real"
        real.mkdir()
        plan, record = real / "plan.json", real / rc.SWEEP_RECORD
        rc.save_plan(plan, written_plan())
        rc.save_plan(record, {"schema_version": rc.RECORD_SCHEMA_VERSION, "repositories": [], "policy": []})
        linked = self.root / "linked"
        linked.mkdir()
        nothing = self.root / "nothing.json"
        for name, target in {"plan": plan, "nothing": nothing}.items():
            link = linked / f"{name}.json"
            link.symlink_to(target)
            with self.subTest(name), self.assertRaises(rc.CleanupError) as raised:
                rc.save_plan(link, written_plan())
            self.assertEqual(
                f"{link} {LINKED}plan or sweep record as; name the file itself, at the path the sweep printed",
                str(raised.exception),
            )
            self.assertTrue(link.is_symlink(), "the save left the link a link")
        self.assertFalse(nothing.exists(), "nothing was written through the link to nothing")
        self.assertEqual(written_plan(), rc.load_plan(plan), "the plan the link names is unchanged and still sealed")
        (linked / rc.SWEEP_RECORD).symlink_to(record)
        readers: dict[str, tuple[Path, Callable[[], object]]] = {
            "plan": (linked / "plan.json", lambda: rc.load_plan(linked / "plan.json")),
            "sweep record": (linked / rc.SWEEP_RECORD, lambda: rc.read_record(linked)),
        }
        for what, (path, read) in readers.items():
            with self.subTest(what), self.assertRaises(rc.CleanupError) as raised:
                read()
            self.assertEqual(
                f"{path} {LINKED}{what} as; name the file itself, at the path the sweep printed", str(raised.exception)
            )
        rc.read_record(real)

    def test_a_plan_whose_own_metadata_cannot_be_read_is_neither_read_nor_saved(self) -> None:
        plan = self.root / "plan.json"
        rc.save_plan(plan, written_plan())
        real_lstat = os.lstat
        named = os.path.normcase(str(plan))

        def lstat(path: Any, *arguments: Any, **keywords: Any) -> os.stat_result:
            if os.path.normcase(os.fsdecode(path)) == named:
                raise PermissionError(13, "Permission denied", os.fsdecode(path))
            return real_lstat(path, *arguments, **keywords)

        attempts: dict[str, tuple[str, Callable[[], object]]] = {
            "read": ("plan", lambda: rc.load_plan(plan)),
            "save": ("plan or sweep record", lambda: rc.save_plan(plan, {"changed": True})),
        }
        for name, (what, attempt) in attempts.items():
            with self.subTest(name), mock.patch("os.lstat", lstat), self.assertRaises(rc.CleanupError) as raised:
                attempt()
            self.assertTrue(str(raised.exception).startswith(f"cannot read {what} {plan}: "), raised.exception)
            self.assertIn("Permission denied", str(raised.exception))
        self.assertEqual(written_plan(), rc.load_plan(plan), "the refused save wrote nothing")

    def test_a_directory_in_the_sweep_records_place_is_refused_as_unreadable_naming_it_and_why(self) -> None:
        record = self.root / rc.SWEEP_RECORD
        record.mkdir()
        with self.assertRaises(rc.CleanupError) as raised:
            rc.read_record(self.root)
        self.assertTrue(str(raised.exception).startswith(f"cannot read the sweep record {record}: "), raised.exception)
        self.assertIn("not a file", str(raised.exception))

    def test_a_record_naming_the_seals_folder_is_refused_before_a_sweep_writes_there(self) -> None:
        with self.assertRaises(rc.CleanupError) as raised:
            rc.recorded_location(str(rc.SEALS))
        self.assertEqual(
            f"{rc.SEALS} holds no sweep record sweep.record; name the directory a sweep printed as PLANS",
            str(raised.exception),
        )


class SealsFolderTests(CleanupTestCase):
    """The seals lie in a folder of the user's own, named with their user id in the temporary directory, which on
    Linux with TMPDIR unset is the shared /tmp; one another account owns or can write, or a link, is refused before
    any seal is read or written, so no other account can empty the folder or fill it."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.root = Path(tempfile.mkdtemp(prefix="repo cleanup seals folder ")).resolve()
        self.addCleanup(remove_tree, self.root)
        self.plan = self.root / "plans" / "plan.json"
        self.plan.parent.mkdir()
        # A plan's bytes as a save writes them, which the load attempt finds in the plan's place.
        self.saved = (json.dumps(written_plan(), indent=2) + "\n").encode("utf-8")

    def use_seals(self, folder: Path | None) -> None:
        patcher = mock.patch.object(rc, "SEALS", folder)
        patcher.start()
        self.addCleanup(patcher.stop)

    def assert_refused(self, why: str) -> None:
        """Saving, loading, loading a plan that is not there, and starting a sweep each refuse the folder, naming
        `why`, and write nothing."""
        prefix = f"the seals folder is not yours alone: {why}"
        attempts: dict[str, Callable[[], object]] = {
            "save": lambda: rc.save_plan(self.plan, written_plan()),
            "load": lambda: rc.load_plan(self.plan),
            "load missing": lambda: rc.load_plan(self.root / "missing.json"),
            "sweep": lambda: rc.sweep(None, str(self.root), None, rc.Services()),
        }
        untouched = mock.Mock(side_effect=AssertionError("the sweep went on past the seals folder"))
        with mock.patch.object(rc, "discover", untouched), mock.patch.object(rc, "new_plans_directory", untouched):
            for name, attempt in attempts.items():
                with self.subTest(name), self.assertRaises(rc.CleanupError) as raised:
                    attempt()
                self.assertTrue(str(raised.exception).startswith(prefix), raised.exception)
                self.assertTrue(str(raised.exception).endswith(f"; {SEALS_REMEDY}"), raised.exception)
                if name == "save":
                    self.assertFalse(self.plan.exists(), "no plan was saved without its seal")
                    self.plan.write_bytes(self.saved)

    @unittest.skipIf(sys.platform == "win32", "the temporary directory there is the user's own and has no user ids")
    def test_the_seals_folder_is_named_with_the_user_s_id_in_the_runtime_or_temporary_directory(self) -> None:
        # Which folder is the base, and which id the user has, are private_folder's to read, and its suite holds both;
        # each is fixed here, so the name the test expects never depends on who runs it.
        self.use_seals(None)
        base = Path("runtime base")
        with (
            mock.patch.object(private_folder, "base", return_value=base),
            mock.patch.object(private_folder, "user_id", return_value=4321),
        ):
            self.assertEqual(base / "repo-cleanup-seals-4321", rc.seals_location())

    def test_no_seal_is_saved_or_read_where_no_temporary_directory_holds_the_seals_folder(self) -> None:
        self.use_seals(None)
        unusable = mock.Mock(side_effect=FileNotFoundError(errno.ENOENT, "No usable temporary directory found"))
        environment = {name: value for name, value in os.environ.items() if name != "XDG_RUNTIME_DIR"}
        attempts: dict[str, Callable[[], object]] = {
            "save": lambda: rc.save_plan(self.plan, written_plan()),
            "load": lambda: rc.load_plan(self.plan),
        }
        with mock.patch.dict(os.environ, environment, clear=True), mock.patch.object(tempfile, "gettempdir", unusable):
            for name, attempt in attempts.items():
                with self.subTest(name), self.assertRaises(rc.CleanupError) as raised:
                    attempt()
                self.assertEqual(
                    "cannot find the seals folder: [Errno 2] No usable temporary directory found; set TMPDIR to a "
                    "folder you can write",
                    str(raised.exception),
                )
        self.assertFalse(self.plan.exists(), "no plan was saved without its seal")

    def test_a_command_starts_where_no_temporary_directory_can_be_found_and_one_needing_it_fails(self) -> None:
        help_run = without_temporary_directory("--help")
        self.assertEqual((0, ""), (help_run.returncode, help_run.stderr))
        self.assertTrue(help_run.stdout.startswith("usage: "), help_run.stdout)
        confirm = without_temporary_directory("delete-local", "--plan", str(self.plan), "--branch", "topic")
        self.assertEqual((1, ""), (confirm.returncode, confirm.stderr))
        self.assertEqual(
            "FAILED\tcannot find the seals folder: [Errno 2] No usable temporary directory found; set TMPDIR to a "
            "folder you can write",
            confirm.stdout.splitlines()[-1],
        )

    def test_a_missing_seals_folder_is_made_owner_only(self) -> None:
        folder = self.root / "seals"
        self.use_seals(folder)
        rc.save_plan(self.plan, written_plan())
        self.assertEqual(written_plan(), rc.load_plan(self.plan))
        self.assertTrue(folder.is_dir())
        if sys.platform != "win32":
            self.assertEqual(0o700, folder.stat().st_mode & 0o777)

    @unittest.skipIf(
        sys.platform == "win32", "Windows has no user ids; private_folder's WindowsTests cover what holds there"
    )
    def test_a_seals_folder_another_account_owns_is_refused(self) -> None:
        folder = self.root / "seals"
        self.use_seals(folder)
        rc.save_plan(self.plan, written_plan())
        self.assertEqual(self.saved, self.plan.read_bytes())
        self.plan.unlink()
        # The parent is this user's, which the parent check would judge another's under the id the test pretends.
        with (
            mock.patch.object(private_folder, "user_id", return_value=4242),
            mock.patch.object(private_folder, "parent_refusal", return_value=None),
        ):
            self.assert_refused(f"{folder} is owned by user id ")

    @unittest.skipIf(
        sys.platform == "win32", "Windows has no user ids; private_folder's WindowsTests cover what holds there"
    )
    def test_a_seals_folder_in_a_parent_another_account_owns_is_refused(self) -> None:
        folder = self.root / "seals"
        self.use_seals(folder)
        with mock.patch.object(private_folder, "user_id", return_value=4242):
            self.assert_refused(f"{folder}: its parent {self.root} is owned by user id ")
        self.assertFalse(folder.exists(), "nothing was made in that parent")

    @unittest.skipIf(sys.platform == "win32", "Windows mode bits say nothing about who may write a folder")
    def test_a_seals_folder_in_a_parent_others_can_write_is_refused_unless_the_parent_is_sticky(self) -> None:
        parent = self.root / "open"
        parent.mkdir()
        parent.chmod(0o777)
        folder = parent / "seals"
        self.use_seals(folder)
        self.assert_refused(
            f"{folder}: its parent {parent} can be written by users other than its owner and is not sticky (mode 777)"
        )
        self.assertFalse(folder.exists(), "nothing was made in that parent")
        parent.chmod(0o1777)
        rc.save_plan(self.plan, written_plan())
        self.assertEqual(written_plan(), rc.load_plan(self.plan))

    def test_a_seals_folder_that_cannot_be_made_is_refused_naming_the_reason(self) -> None:
        folder = self.root / "missing" / "seals"
        self.use_seals(folder)
        attempts: dict[str, Callable[[], object]] = {
            "save": lambda: rc.save_plan(self.plan, written_plan()),
            "load missing": lambda: rc.load_plan(self.root / "missing.json"),
            "sweep": lambda: rc.sweep(None, str(self.root), None, rc.Services()),
        }
        for name, attempt in attempts.items():
            with self.subTest(name), self.assertRaises(rc.CleanupError) as raised:
                attempt()
            self.assertTrue(
                str(raised.exception).startswith(f"cannot use the seals folder {folder}: "), raised.exception
            )
        self.assertFalse(self.plan.exists(), "no plan was saved without its seal")

    @unittest.skipIf(sys.platform == "win32", "Windows mode bits say nothing about who may write a folder")
    def test_a_seals_folder_others_can_write_is_refused(self) -> None:
        folder = self.root / "seals"
        folder.mkdir()
        folder.chmod(0o777)
        self.use_seals(folder)
        self.assert_refused(f"{folder} can be written by users other than its owner (mode 777)")

    @LINKABLE
    def test_a_seals_folder_that_is_a_link_is_refused_even_to_a_folder_holding_the_plan_s_true_seal(self) -> None:
        target = self.root / "elsewhere"
        self.use_seals(target)
        rc.save_plan(self.plan, written_plan())
        self.assertEqual(self.saved, self.plan.read_bytes())
        self.plan.unlink()
        folder = self.root / "seals"
        folder.symlink_to(target, target_is_directory=True)
        self.use_seals(folder)
        self.assert_refused(f"{folder} is a link or junction, not a folder of this user's own")


class PlanOutsideASweepTests(Fixture):
    def test_a_plan_built_outside_a_sweep_leaves_out_only_sync_and_stopped_and_is_read(self) -> None:
        git(self.clone, "branch", "scratch", "main")
        plan = rc.build_plan(str(self.clone), str(self.repos), rc.Services(gh=self.github))
        self.assertTrue({"sync", "stopped", "confirmation_stopped"}.isdisjoint(plan), plan)
        path = self.root / "plan.json"
        rc.save_plan(path, plan)
        self.assertEqual(plan, rc.load_plan(path))
        self.assertEqual("up to date", rc.default_notes(plan), "no sync, so nothing a sync did is noted")


class SweepSealTests(Fixture):
    def test_a_seal_that_is_not_utf_8_ends_one_repositorys_run_and_the_sweep_goes_on(self) -> None:
        git(self.root, "clone", "--quiet", str(self.remote), str(self.repos / "other repo"))
        saving = rc.save_plan

        def spoiled(path: str | Path, document: dict[str, Any]) -> None:
            saving(path, document)
            if Path(path).name == "my repo.json":
                rc.seal_file(path).write_bytes(b"\xff\xfe")

        with mock.patch.object(rc, "save_plan", spoiled):
            code, lines = self.invoke("sweep", "--repos-root", str(self.repos))
        repos = self.repos.as_posix()
        self.assertEqual(1, code, lines)
        self.assertEqual([[f"{repos}/my repo", "error"], [f"{repos}/other repo", "quiet"]], facts(lines, "REPO"))
        (error,) = facts(lines, "ERROR")
        self.assertTrue(error[0].startswith(f"cannot read the seal of plan {self.plan_file}: "), error)
        self.assertEqual([], facts(lines, "FAILED"), "the sweep finished and recorded both repositories")
        self.assertEqual(2, len(rc.read_record(self.plan_file.parent)[0]))
