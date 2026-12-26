"""audit-skill's measurement held to a source snapshot, as a review's input measures a pull request's skill.

Under `skill_inventory.confined`, every read TREE_READ_ALLOWED sanctions outside the examined folder is judged against
the snapshot before anything stats, resolves, opens, or lists it, a path the snapshot's manifest lists but holds no
file at is unread rather than missing, and no process starts. A spy over the file system's reads raises on a path
outside the snapshot, so a refusal must come before the read, and one over the process starts raises on any. The read
spy counts the reads the code under judgment makes, never a tool's, such as coverage.py's while it measures the suite.
"""

from __future__ import annotations

import ast
import builtins
import io
import json
import ntpath
import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, nullcontext, redirect_stdout, suppress
from pathlib import Path, PurePath
from types import FrameType
from typing import Any, ClassVar, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import powershell_commands
import skill_inventory
import skill_menu
import snapshot_manifest
import tree_reader
from folder_walk import SKIPPED_FOLDERS
from path_containment import within
from skill_inventory import Withheld, confined
from suite_names import is_suite_name
from test_permission_denial import makes_file_links

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = unittest.skipUnless(makes_file_links(), "Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}

# Where the source tree keeps the fixture skill's trigger scenarios, as skill_inventory names the folder.
SCENARIOS = (skill_inventory.TRIGGER_SCENARIOS / "alpha").as_posix()


class SpyFired(BaseException):
    """A read or a process start a spy caught; no handler of Exception takes it."""


# The file system calls the spy watches, each by its module and name, with the position of the path it is given.
READS = (
    (os, "stat"),
    (os, "lstat"),
    (os, "scandir"),
    (os, "listdir"),
    (os, "open"),
    (os, "readlink"),
    (io, "open"),
    (builtins, "open"),
    # Windows' own reads, which its os.path binds from nt rather than calling os.stat: realpath's, and the probes.
    *((ntpath, name) for name in ("_getfinalpathname", "_nt_readlink", "_findfirstfile")),
    *((ntpath, name) for name in ("exists", "lexists", "isdir", "isfile", "islink", "isjunction")),
)
# The process starts the spy watches; each one the platform has is patched.
STARTS = (
    (subprocess, "Popen"),
    *((os, name) for name in ("posix_spawn", "posix_spawnp", "system", "startfile")),
    *((os, name) for name in ("execv", "execve", "execvp", "execvpe", "spawnv", "spawnve", "spawnvp", "spawnvpe")),
)


def write(path: Path, text: str) -> Path:
    """`text` written byte for byte, each line ending as written, so a size or a byte the tests pin is the same on
    Windows, whose text mode would end each line with CRLF."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def lexical(path: object) -> str | None:
    """A path a call is given, absolute and normalized by its text, or None for a descriptor."""
    if not isinstance(path, str | bytes | os.PathLike):
        return None
    text = os.fsdecode(path)
    return os.path.normcase(os.path.normpath(os.path.abspath(text)))  # noqa: PTH100 - text only; resolving would read it


def judged(filename: str) -> bool:
    """Whether code from `filename` is under judgment: a module of a skill's scripts, never one of its suites. The
    frame tests read names as text alone, since a stat inside the spy would be spied on."""
    path = PurePath(filename)
    return path.parent.name == "scripts" and "skills" in path.parts and not is_suite_name(path.name)


def read_by_a_tool() -> bool:
    """Whether the read under way is a tool's: walking out from the read, a frame of neither the standard library nor
    the code under judgment nor this suite comes before any of the latter two, as coverage.py's does when its tracer
    resolves a file it first sees, a lazily imported codec's among them, which no audit asked for. A standard library
    frame is told by its module's name, since its file's path may be spelled through a link."""
    frame: FrameType | None = sys._getframe(2)
    while frame is not None:
        filename = frame.f_code.co_filename
        if judged(filename) or filename == __file__:
            return False
        module = str(frame.f_globals.get("__name__", "")).partition(".")[0]
        if module not in sys.stdlib_module_names:
            return True
        frame = frame.f_back
    return False


@contextmanager
def read_spy(root: Path) -> Iterator[list[str]]:
    """Raise SpyFired for a read of any path that is neither in `root` nor a folder above it, as resolving a path in it
    asks each of them, and list each such path first. path_keys asks each folder above the root how it compares names,
    from one of its entries, once, which is no read of a path the audit judges, so it is asked before the spy starts."""
    within(root / "x", root)
    tree = os.path.normcase(str(root))
    fired: list[str] = []

    def allowed(text: str) -> bool:
        return text == tree or text.startswith(tree + os.sep) or tree.startswith(text.rstrip(os.sep) + os.sep)

    def watched(real: Callable[..., Any]) -> Callable[..., Any]:
        def call(path: object, *arguments: object, **options: object) -> object:
            text = lexical(path)
            if text is not None and not allowed(text) and not read_by_a_tool():
                fired.append(text)
                raise SpyFired(text)
            return real(path, *arguments, **options)

        return call

    with ExitStack() as stack:
        for module, name in READS:
            if hasattr(module, name):
                stack.enter_context(mock.patch.object(module, name, watched(getattr(module, name))))
        yield fired


@contextmanager
def process_spy() -> Iterator[None]:
    """Raise SpyFired for any process start."""

    def start(*arguments: object, **options: object) -> object:
        raise SpyFired(repr(arguments))

    with ExitStack() as stack:
        for module, name in STARTS:
            if hasattr(module, name):
                stack.enter_context(mock.patch.object(module, name, start))
        yield


class SnapshotTestCase(unittest.TestCase):
    """A throwaway source snapshot under a folder that holds a .git, beside a folder outside it."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.top = Path(temporary.name).resolve()
        (self.top / ".git").mkdir()
        self.root = self.top / "run" / "source"
        self.outside = self.top / "outside"
        write(self.outside / "x.md", "Outside.\n")
        self.root.mkdir(parents=True)

    def skill(self, body: str, metadata: object = None, name: str = "alpha", frontmatter: str = "") -> Path:
        write(self.root / "deploy-meta" / f"{name}.json", json.dumps({} if metadata is None else metadata))
        return write(self.root / "skills" / name / "SKILL.md", f"---\ndescription: Run.\n{frontmatter}---\n{body}")

    def manifest(self, excluded: dict[str, str] | None = None, fetchable: tuple[str, ...] = ()) -> dict[str, str]:
        """The snapshot's manifest written as prepare writes it, and its unread paths as a review's input reads them."""
        manifest = {
            "schema_version": 1,
            "repository": "octo/product",
            "source_commit": "a" * 40,
            "source_hashes": {},
            "excluded_paths": excluded or {},
            "fetchable": dict.fromkeys(fetchable, "c" * 40),
        }
        write(self.root / "source-snapshot.json", json.dumps(manifest))
        return snapshot_manifest.unread_paths(self.root)


# The path forms a read outside the snapshot may take, each joined to the snapshot's root as a Markdown path is joined
# to the file naming it. Each leads out of the snapshot, or is a Windows form judged as text on every platform.
FORMS: dict[str, Callable[[Path, Path], Path]] = {
    "absolute": lambda _, outside: outside / "x",
    "dot-dot": lambda root, _: root / ".." / ".." / "outside" / "x",
    "drive": lambda root, _: root / "C:\\x",
    "root-relative": lambda root, _: root / "\\x",
    "extended-length": lambda root, _: root / "\\\\?\\C:\\x",
    "device": lambda root, _: root / "\\\\.\\C:\\x",
    "network-share": lambda root, _: root / "\\\\host\\share\\x",
    "stream": lambda root, _: root / "x.md::$DATA",
}
# A drive-relative form, which Windows joins to a root on the same drive as a name inside it, and every other platform
# refuses by its text.
DRIVE_RELATIVE = "drive-relative"


def drivers() -> dict[str, Callable[[Path], object]]:
    """A call of each function TREE_READ_ALLOWED names that reads at, or right below, the path it is given."""
    inventory = skill_inventory
    skill = Path("skills") / "x"
    return {
        "require_kind": lambda path: inventory.require_kind(path, "skill file", str(path), folder=False),
        "given_path": lambda path: inventory.given_path(path / "sub" / ".." / "x"),
        "is_given_folder": inventory.is_given_folder,
        "not_a_file": inventory.not_a_file,
        "is_given_file": inventory.is_given_file,
        "outside_bytes": inventory.outside_bytes,
        "is_outside_file": inventory.is_outside_file,
        "opened_path": inventory.opened_path,
        "identity": inventory.identity,
        # SKILL.md spelled otherwise, which the folder's file system is asked about.
        "is_main_name": lambda path: inventory.is_main_name(path / "Skill.md"),
        "script_is_present": inventory.script_is_present,
        "listed_entries": lambda path: inventory.listed_entries(path, "*"),
        "confined_entries": inventory.confined_entries,
        "listed_in_folders": lambda path: inventory.listed_in_folders(path, "scenario.json"),
        "plugin_roots": inventory.plugin_roots,
        "examined_json": lambda path: inventory.examined_json(path, path / ".claude-plugin" / "plugin.json"),
        "available_lines": lambda path: inventory.available_lines("x", [("source", path)]),
        "skill_folders": inventory.skill_folders,
        "dependency_folders": lambda path: inventory.dependency_folders(path / skill, []),
        "source_root": lambda path: inventory.source_root(path / skill),
        "read_metadata": lambda path: inventory.read_metadata(path, "x"),
        "unreadable_metadata": lambda path: inventory.unreadable_metadata(path, "x"),
        "plugin_lines": lambda path: inventory.plugin_lines(path / skill),
        "trigger_scenario_lines": lambda path: inventory.trigger_scenario_lines(path / skill, "model"),
        "sample_lines": lambda path: inventory.sample_lines([(path / skill / "SKILL.md", 1)]),
        "samples_root": lambda path: inventory.samples_root(path / ".claude" / "skills" / "x"),
        "repository_root": lambda path: inventory.repository_root(path / skill),
        "outside_scripts": inventory.outside_scripts,
        "defined_agents": lambda path: inventory.defined_agents(path / skill),
        "read_agent": inventory.read_agent,
        "plugin_hooks": lambda path: inventory.plugin_hooks(path / skill),
        "powershell_script_commands": lambda _: inventory.powershell_script_commands("git push\n"),
        "provenance": lambda path: inventory.provenance(["OUTSIDE_READ"], path),
    }


class OutsideReadTests(SnapshotTestCase):
    def test_every_read_tree_read_allowed_sanctions_has_a_driver(self) -> None:
        # A read added later fails here until it is confined and given a driver.
        self.assertEqual(sorted(skill_inventory.TREE_READ_ALLOWED), sorted(drivers()))

    def test_each_driver_reads_outside_the_snapshot_when_unconfined(self) -> None:
        # So the refusals below are each a read the confinement stopped, never one the driver did not make. pwsh's
        # parse reads no path; the process test below holds it.
        for key, driver in drivers().items():
            if key == "powershell_script_commands":
                continue
            with self.subTest(key=key), read_spy(self.root) as fired, self.assertRaises(SpyFired):
                driver(self.outside / "sub" / ".." / "x")
            self.assertNotEqual([], fired)

    def test_the_spy_sees_a_read_windows_resolves_a_path_through(self) -> None:
        # Windows' realpath asks the file system through ntpath's own bindings of nt, never os.stat, so a spy that
        # watched only os would see given_path read nothing outside the snapshot there.
        def final(path: str) -> str:
            raise FileNotFoundError(2, "absent", path)

        def realpath(path: str | os.PathLike[str], **_options: object) -> str:
            with suppress(OSError):
                vars(ntpath)["_getfinalpathname"](os.fspath(path))
            return os.path.abspath(os.fspath(path))  # noqa: PTH100 - text only, as Windows' realpath ends

        with (
            mock.patch.object(ntpath, "_getfinalpathname", final, create=True),
            mock.patch.object(os.path, "realpath", realpath),
            read_spy(self.root) as fired,
            self.assertRaises(SpyFired),
        ):
            skill_inventory.given_path(self.outside / "sub" / ".." / "x")
        self.assertNotEqual([], fired)

    def test_every_read_outside_the_snapshot_is_refused_before_it_is_made(self) -> None:
        forms = {name: form(self.root, self.outside) for name, form in FORMS.items()}
        forms[DRIVE_RELATIVE] = self.root / "C:x"
        # Windows joins C:x to a root on drive C: as the name x inside it: a read in the snapshot, of a file that is
        # not there, which may fail as any absent file does but reads nothing outside. On another drive, and on every
        # other platform, the form leads out and is refused.
        inside = {name for name, path in forms.items() if path == self.root / "x"}
        for key, driver in drivers().items():
            for name, path in forms.items():
                with self.subTest(key=key, form=name), confined(self.root, {}), read_spy(self.root) as fired:
                    refused = False
                    try:
                        with suppress(Exception) if name in inside else nullcontext():
                            driver(path)
                    except Withheld:
                        refused = True
                    self.assertEqual([], fired)
                    if name not in inside:
                        self.assertTrue(refused)

    def test_the_repository_root_is_the_snapshot_and_nothing_above_it_is_read(self) -> None:
        skill = self.skill("Run `python ${CLAUDE_SKILL_DIR}/scripts/run.py`.\n")
        write(skill.parent / "scripts" / "run.py", 'print("DONE")\n')
        self.assertEqual(self.top, skill_inventory.repository_root(skill.parent))
        with confined(self.root, {}), read_spy(self.root) as fired:
            self.assertEqual(self.root, skill_inventory.repository_root(skill.parent))
            skill_inventory.inventory(skill.parent)
            skill_inventory.tools(skill)
            skill_inventory.scan([skill.parent])
        self.assertEqual([], fired)

    @LINKABLE
    def test_a_snapshot_named_through_a_link_is_read_as_named_and_as_resolved(self) -> None:
        skill = self.skill("Run `python ${CLAUDE_SKILL_DIR}/scripts/run.py`.\n")
        write(skill.parent / "scripts" / "run.py", 'print("DONE")\n')
        named = self.top / "named"
        named.symlink_to(self.root, target_is_directory=True)
        through = named / "skills" / "alpha"
        with confined(named, {}):
            self.assertEqual(self.root, skill_inventory.repository_root(through))
            for folder in (through, skill.parent):
                with self.subTest(folder=folder.relative_to(self.top).as_posix()):
                    self.assertIn("FILE main", "\n".join(skill_inventory.inventory(folder)))
            with self.assertRaises(Withheld) as raised:
                skill_inventory.inventory(self.outside)
            self.assertEqual(skill_inventory.OUTSIDE_SNAPSHOT, raised.exception.reason)
            # A link in the snapshot is refused where it lies, before the resolve, under either spelling of the root.
            (skill.parent / "docs").symlink_to(self.outside, target_is_directory=True)
            for folder in (through, skill.parent):
                with self.subTest(link=folder.relative_to(self.top).as_posix()):
                    with self.assertRaises(Withheld) as raised:
                        skill_inventory.opened_path(folder / "docs" / "x.md")
                    self.assertEqual(
                        (skill_inventory.LINKED_IN_SNAPSHOT, "skills/alpha/docs"),
                        (raised.exception.reason, raised.exception.path),
                    )

    @LINKABLE
    def test_a_link_inside_the_snapshot_is_never_followed(self) -> None:
        skill = self.skill("Read [notes](docs/notes.md).\n")
        (skill.parent / "docs").symlink_to(self.outside, target_is_directory=True)
        with confined(self.root, {}), read_spy(self.root) as fired:
            with self.assertRaises(Withheld) as raised:
                skill_inventory.opened_path(skill.parent / "docs" / "x.md")
            self.assertEqual(skill_inventory.LINKED_IN_SNAPSHOT, raised.exception.reason)
        self.assertEqual([], fired)

    def test_an_agents_folder_outside_the_snapshot_is_refused_before_it_is_looked_at(self) -> None:
        # A skill folder not in a skills folder meets no plugin probe, so defined_agents' own judgment of the agents
        # folder beside its root is all that stands before the look.
        with confined(self.root, {}), read_spy(self.root) as fired, self.assertRaises(Withheld):
            skill_inventory.defined_agents(self.outside / "x")
        self.assertEqual([], fired)

    def test_a_tool_reading_while_the_audit_runs_is_no_read_of_the_audit(self) -> None:
        # A tool that runs inside the audit's calls, as coverage.py's tracer resolves each file it first sees and
        # mutmut's trampoline records each call, reads from a frame of its own, outside the standard library and every
        # skill's scripts; the spy counts only a read the code under judgment makes.
        skill = self.skill("Run it.\n")
        tool = self.top / "site-packages" / "tool" / "tracer.py"
        source = "import linecache, os\ndef traced(real, outside):\n"
        source += "    def call(*arguments, **options):\n"
        source += "        os.path.realpath(outside)\n        linecache.getline(outside, 1)\n"
        source += "        return real(*arguments, **options)\n    return call\n"
        namespace: dict[str, Any] = {"__name__": "tool.tracer"}
        exec(compile(source, str(tool), "exec"), namespace)  # noqa: S102 - a tool's frame, compiled from a fixed text
        wrapped = namespace["traced"](skill_inventory.category, str(self.outside / "x.md"))
        with (
            confined(self.root, {}),
            read_spy(self.root) as fired,
            mock.patch.object(skill_inventory, "category", wrapped),
        ):
            self.assertIn("FILE main", " ".join(skill_inventory.inventory(skill.parent)))
        self.assertEqual([], fired)

    def test_confinement_is_held_only_while_its_block_runs(self) -> None:
        with confined(self.root, {}):
            with self.assertRaises(Withheld):
                skill_inventory.outside_bytes(self.outside / "x.md")
            with self.assertRaises(RuntimeError), confined(self.root, {}):
                pass
        self.assertEqual(b"Outside.\n", skill_inventory.outside_bytes(self.outside / "x.md"))


class ProcessTests(SnapshotTestCase):
    """No process starts in a review: pwsh never parses a PowerShell script, so the runtime evidence is withheld."""

    FULL: ClassVar[dict[str, object]] = {
        "runtime_support": {"claude-code": "full", "codex": "full", "copilot-cli": "full"}
    }

    def powershell_skills(self) -> dict[str, Path]:
        alpha = self.skill("Run it.\n", self.FULL, "alpha")
        write(alpha.parent / "scripts" / "update.ps1", "git push\n")
        beta = self.skill("Run it.\n", self.FULL, "beta")
        write(beta.parent / "scripts" / "update.sh", "#!/usr/bin/env bash\npwsh -File ./push.ps1\n")
        write(beta.parent / "scripts" / "push.ps1", "git push\n")
        write(self.root / ".git", "gitdir: ../elsewhere\n")
        return {"a PowerShell script": alpha.parent, "a Bash script that starts pwsh": beta.parent}

    def test_no_process_starts_and_the_powershell_script_is_withheld(self) -> None:
        stated = {
            "a PowerShell script": "skills/alpha/scripts/update.ps1 is PowerShell, not parsed in a review",
            "a Bash script that starts pwsh": "skills/beta/scripts/push.ps1 is PowerShell, not parsed in a review",
        }
        for case, folder in self.powershell_skills().items():
            with self.subTest(case=case), confined(self.root, {}), process_spy(), read_spy(self.root) as fired:
                with self.assertRaises(Withheld) as raised:
                    skill_inventory.own_needs(folder)
                self.assertEqual(stated[case], raised.exception.stated)
                self.assertEqual([], fired)

    def test_a_bash_script_that_runs_a_powershell_command_is_named_as_starting_it(self) -> None:
        gamma = self.skill("Run it.\n", self.FULL, "gamma")
        write(gamma.parent / "scripts" / "update.sh", "#!/usr/bin/env bash\npwsh -Command 'git push'\n")
        with confined(self.root, {}), process_spy(), self.assertRaises(Withheld) as raised:
            skill_inventory.own_needs(gamma.parent)
        self.assertEqual(
            "skills/gamma/scripts/update.sh starts PowerShell, not parsed in a review", raised.exception.stated
        )

    def test_outside_a_review_the_powershell_script_is_parsed(self) -> None:
        for case, folder in self.powershell_skills().items():
            with (
                self.subTest(case=case),
                mock.patch.object(powershell_commands, "read", return_value=[[["git", "push"]]]) as read,
            ):
                skill_inventory.own_needs(folder)
                self.assertEqual([mock.call(["git push\n"])], read.call_args_list)


class UnreadTests(SnapshotTestCase):
    """A path the snapshot's manifest lists but holds no file at is unread, never missing."""

    def test_a_linked_file_the_snapshot_leaves_unread_is_named_unread_never_missing(self) -> None:
        skill = self.skill(
            "Read [the guide](../../docs/guide.md), [later](../../docs/later.md), [gone](../../docs/gone.md),\n"
            f"and [outside]({self.outside.as_posix()}/x.md).\n"
        )
        unread = self.manifest({"docs/guide.md": "file-size-limit"}, ("docs/later.md",))
        with confined(self.root, unread), read_spy(self.root) as fired:
            lines = skill_inventory.inventory(skill.parent)
        self.assertEqual([], fired)
        self.assertEqual(
            [
                "OUTSIDE_UNREAD SKILL.md:4 ../../docs/guide.md file-size-limit",
                "OUTSIDE_UNREAD SKILL.md:4 ../../docs/later.md not fetched",
                "OUTSIDE_MISSING SKILL.md:4 ../../docs/gone.md",
                f"OUTSIDE_UNREAD SKILL.md:5 {self.outside.as_posix()}/x.md {skill_inventory.OUTSIDE_SNAPSHOT}",
            ],
            [line for line in lines if line.startswith("OUTSIDE_")],
        )

    def test_a_link_to_a_file_found_unreadable_passes_on_to_the_next(self) -> None:
        skill = self.skill(
            "Read [one](../../docs/bad.md), [again](../../docs/bad.md), and [gone](../../docs/gone.md).\n"
        )
        (self.root / "docs").mkdir()
        (self.root / "docs" / "bad.md").write_bytes(b"\xff\n")
        with confined(self.root, {}):
            lines = skill_inventory.inventory(skill.parent)
        self.assertIn("OUTSIDE_MISSING SKILL.md:4 ../../docs/gone.md", lines)

    def test_a_command_naming_a_path_the_snapshot_refuses_makes_no_suite_of_its_name_a_helper(self) -> None:
        # The command's path is refused before it is resolved, and the inventory goes on; the suite the skill holds
        # under the same name is another file, so it stays a test.
        skill = self.skill(
            "Run `python ${CLAUDE_SKILL_DIR}/../../../../outside/load_test.py` and\n"
            "`python ${CLAUDE_SKILL_DIR}/scripts/other_test.py`.\n"
        )
        write(self.outside / "load_test.py", "x = 1\n")
        for name in ("load_test.py", "other_test.py"):
            write(skill.parent / "scripts" / name, "x = 1\n")
        with confined(self.root, {}), read_spy(self.root) as fired:
            lines = skill_inventory.inventory(skill.parent)
        self.assertEqual([], fired)
        self.assertEqual(
            ["FILE helper 6 2 scripts/other_test.py"], [line for line in lines if line.startswith("FILE helper")]
        )
        self.assertIn("TOTAL test 1 6 2", lines)

    def test_a_script_the_snapshot_leaves_unread_is_named_unread_and_the_comparison_is_withheld(self) -> None:
        skill = self.skill(
            "Run `python ${CLAUDE_SKILL_DIR}/scripts/big.py` and read its DONE line.\n"
            "Run `python ${CLAUDE_SKILL_DIR}/scripts/later.py`, `python ${CLAUDE_SKILL_DIR}/scripts/gone.py`.\n"
        )
        write(skill.parent / "scripts" / "own.py", 'print("UNNAMED")\n')
        unread = self.manifest({"skills/alpha/scripts/big.py": "file-size-limit"}, ("skills/alpha/scripts/later.py",))
        shown = skill.as_posix()
        with confined(self.root, unread), read_spy(self.root) as fired:
            lines = skill_inventory.status_lines(skill.parent)
        self.assertEqual([], fired)
        self.assertEqual(
            [
                f"SCRIPT_UNREAD {shown} 4 " + "${CLAUDE_SKILL_DIR}/scripts/big.py file-size-limit",
                f"SCRIPT_UNREAD {shown} 5 " + "${CLAUDE_SKILL_DIR}/scripts/later.py not fetched",
                f"SCRIPT_MISSING {shown} 5 " + "${CLAUDE_SKILL_DIR}/scripts/gone.py",
                "WITHHELD status-lines skills/alpha/scripts/big.py file-size-limit",
            ],
            lines,
        )

    def test_a_listing_that_misses_an_unread_path_is_withheld(self) -> None:
        skill = self.skill("Run.\n")
        scenario = f"{SCENARIOS}/description/scenario.json"
        with confined(self.root, self.manifest(fetchable=(scenario,))), read_spy(self.root) as fired:
            with self.assertRaises(Withheld) as raised:
                skill_inventory.trigger_scenario_lines(skill.parent, "model")
            self.assertEqual(f"{scenario} not fetched", raised.exception.stated)
        self.assertEqual([], fired)
        with confined(self.root, self.manifest()):
            self.assertEqual(
                [f"NO_TRIGGER_SCENARIO {self.root.as_posix()}/{SCENARIOS}"],
                skill_inventory.trigger_scenario_lines(skill.parent, "model"),
            )

    def test_a_listing_withholds_an_unread_file_in_it_and_an_unread_folder_it_misses(self) -> None:
        write(self.root / "agents" / "held.md", "---\nname: held\n---\n")
        write(self.root / "agents" / "kept" / "held.md", "Held.\n")
        cases = {
            "an unread file": ({"agents/big.md": "file-size-limit"}, "agents/big.md file-size-limit"),
            "a folder every file of which is unread": ({"agents/gone/a.md": "binary"}, "agents/gone/a.md binary"),
        }
        for case, (unread, reason) in cases.items():
            with self.subTest(case=case), confined(self.root, unread):
                with self.assertRaises(Withheld) as raised:
                    skill_inventory.listed_entries(self.root / "agents", "*.md")
                self.assertEqual(reason, raised.exception.stated)
        # An unread file in a folder the listing gives is that folder's to withhold.
        with confined(self.root, {"agents/kept/big.md": "binary"}):
            self.assertEqual(
                [self.root / "agents" / "held.md"], skill_inventory.listed_entries(self.root / "agents", "*.md")
            )


class InFolderTests(SnapshotTestCase):
    """A file of the skill's own folder, or of a folder it depends on, that the snapshot leaves unread is never read as
    absent: every read through the folder's reader judges it first, so the bucket or the command it was part of is
    withheld, never measured without it."""

    FULL: ClassVar[dict[str, object]] = {
        "runtime_support": {"claude-code": "full", "codex": "full", "copilot-cli": "full"}
    }

    def pushing_skill(self) -> Path:
        skill = self.skill("Run `bash ${CLAUDE_SKILL_DIR}/scripts/run.sh`.\n", self.FULL)
        write(skill.parent / "scripts" / "run.sh", '#!/usr/bin/env bash\nbash "$(dirname "$0")/push.sh"\n')
        return skill

    def test_an_unread_script_of_the_skill_withholds_its_runtime_support(self) -> None:
        skill = self.pushing_skill()
        unread = self.manifest({"skills/alpha/scripts/push.sh": "file-size-limit"})
        with confined(self.root, unread), read_spy(self.root) as fired:
            lines = skill_inventory.tools(skill)
        self.assertEqual([], fired)
        self.assertIn("WITHHELD runtime-support skills/alpha/scripts/push.sh file-size-limit", lines)
        self.assertEqual([], [line for line in lines if line.startswith("RUNTIME")])
        # The same skill holding the script needs the network its push reaches, which codex's full support lacks.
        write(skill.parent / "scripts" / "push.sh", "git push\n")
        with confined(self.root, self.manifest()):
            lines = skill_inventory.tools(skill)
        self.assertIn("RUNTIME_NEEDS sandbox-network git push scripts/push.sh", lines)
        self.assertIn("RUNTIME_OVERCLAIMED codex sandbox-network,write-outside-workspace", lines)

    def test_an_unread_module_of_a_sibling_the_skill_runs_with_is_withheld_never_read_as_writing_nothing(self) -> None:
        skill = self.skill("Body.\n", {**self.FULL, "skill_deps": ["store"]})
        write(skill.parent / "scripts" / "run.py", "import state\n")
        store = self.root / "skills" / "store" / "scripts" / "state.py"
        unread = self.manifest({"skills/store/scripts/state.py": "file-size-limit"})
        with confined(self.root, unread), self.assertRaises(skill_inventory.Withheld) as raised:
            skill_inventory.own_needs(skill.parent)
        self.assertEqual("skills/store/scripts/state.py file-size-limit", str(raised.exception))
        write(store, 'WRITES_OUTSIDE_WORKSPACE = "the store, in the home folder"\n')
        with confined(self.root, self.manifest()):
            self.assertEqual({"write-outside-workspace"}, skill_inventory.own_needs(skill.parent))

    def test_an_unread_file_of_the_skill_ends_the_inventory_rather_than_leaving_it_out(self) -> None:
        skill = self.skill("Run it.\n")
        write(skill.parent / "references" / "kept.md", "Kept.\n")
        unread = self.manifest({"skills/alpha/references/big.md": "file-size-limit"})
        with confined(self.root, unread), read_spy(self.root) as fired, self.assertRaises(Withheld) as raised:
            skill_inventory.inventory(skill.parent)
        self.assertEqual([], fired)
        self.assertEqual("skills/alpha/references/big.md file-size-limit", raised.exception.stated)
        with confined(self.root, self.manifest()):
            self.assertIn("FILE doc 6 2 references/kept.md", skill_inventory.inventory(skill.parent))

    @LINKABLE
    def test_outside_a_review_a_file_linked_to_another_of_the_skill_is_read_through_the_skills_reader(self) -> None:
        # The skill's Markdown is read through one reader bound to its folder, which a link inside the folder keeps
        # to, never through one bound to each file's own folder, which the same link leaves.
        skill = self.skill("Read [a](references/a.md).\n")
        write(skill.parent / "docs" / "b.md", "B.\n")
        (skill.parent / "references").mkdir()
        (skill.parent / "references" / "a.md").symlink_to(skill.parent / "docs" / "b.md")
        self.assertEqual([], [line for line in skill_inventory.scan([skill.parent]) if "references" in line])

    def test_a_plugins_skills_are_named_in_the_order_of_their_folded_names(self) -> None:
        plugin = self.root / "plug"
        write(plugin / ".claude-plugin" / "plugin.json", json.dumps({"name": "plug"}))
        for name in ("alpha", "Zeta", "beta"):
            write(plugin / "skills" / name / "SKILL.md", f"---\ndescription: {name}.\n---\nRun.\n")
        self.assertEqual(
            ["PLUGIN_CARRIES skill beta", "PLUGIN_CARRIES skill Zeta"],
            [
                line
                for line in skill_inventory.plugin_lines(plugin / "skills" / "alpha")
                if line.startswith("PLUGIN_CARRIES skill")
            ],
        )

    def test_a_skill_naming_its_own_folder_first_still_reaches_its_sibling(self) -> None:
        skill = self.skill("Run.\n")
        write(self.root / "skills" / "beta" / "SKILL.md", "---\ndescription: B.\n---\nB.\n")
        markdown = [(skill, ["${CLAUDE_SKILL_DIR}/../alpha/x.md", "${CLAUDE_SKILL_DIR}/../beta/y.md"])]
        with confined(self.root, {}):
            self.assertEqual(
                [self.root / "skills" / "beta"], skill_inventory.dependency_folders(skill.parent, markdown)
            )

    def test_the_skills_own_model_is_no_subagents_setting(self) -> None:
        skill = self.skill("Run.\n", frontmatter="model: opus\n")
        with confined(self.root, {}):
            lines = skill_inventory.tools(skill)
        self.assertIn("MODEL opus", lines)
        self.assertEqual([], [line for line in lines if line.startswith(("SUBAGENT_", "PINNED_"))])

    def test_an_unread_file_of_a_dependency_withholds_its_settings(self) -> None:
        skill = self.skill("Run it.\n", {"skill_deps": ["beta"]})
        self.skill("Run it.\n", {}, "beta")
        unread = self.manifest({"skills/beta/references/profile.md": "file-size-limit"})
        folders = [skill.parent, self.root / "skills" / "beta"]
        with confined(self.root, unread), self.assertRaises(Withheld) as raised:
            skill_inventory.data_settings(folders)
        self.assertEqual("skills/beta/references/profile.md file-size-limit", raised.exception.stated)

    def test_the_folders_reader_judges_every_read_it_offers(self) -> None:
        """Each public method of the shared TreeReader is judged by SnapshotReader's override of it, or reaches the
        file system only through one that is, so a method added to TreeReader fails here until it is judged."""
        public = {name for name in dir(tree_reader.TreeReader) if not name.startswith("_")}
        overridden = {name for name in vars(skill_inventory.SnapshotReader) if not name.startswith("_")}
        self.assertEqual(public, overridden | skill_inventory.SNAPSHOT_READER_REACHES_JUDGED)
        self.assertEqual(set(), overridden & skill_inventory.SNAPSHOT_READER_REACHES_JUDGED)
        source = Path(skill_inventory.__file__).read_text(encoding="utf-8")
        self.assertNotIn("TreeReader(", source.replace("class SnapshotReader(TreeReader):", ""))

    def test_each_read_of_the_folders_reader_withholds_an_unread_file(self) -> None:
        skill = self.skill("Run it.\n")
        folder = skill.parent / "scripts"
        write(folder / "kept.py", "pass\n")
        unread = folder / "big.py"
        reader = skill_inventory.SnapshotReader(skill.parent)
        reads: dict[str, Callable[[], object]] = {
            "refusal": lambda: reader.refusal(unread),
            "leads_out": lambda: reader.leads_out(unread),
            "occupied": lambda: reader.occupied(unread),
            "is_link": lambda: reader.is_link(unread),
            "link_text": lambda: reader.link_text(unread),
            "opens_as": lambda: reader.opens_as(unread, "BIG.py"),
            "matches": lambda: reader.matches(unread, "*.py"),
            "listing": lambda: reader.listing(folder),
            "search": lambda: reader.search(folder, lambda _name: True),
            "judged": lambda: reader.judged(unread),
            "missing_reason": lambda: reader.missing_reason(unread),
            "present": lambda: reader.present(unread),
            "contents": lambda: reader.contents(unread),
            "replaced_file": lambda: reader.replaced_file(unread),
            "climb": lambda: list(reader.climb(unread)),
        }
        for read, call in reads.items():
            with self.subTest(read=read):
                # Without the entry the read is made, finding nothing there.
                with confined(self.root, {}), suppress(OSError):
                    call()
                with confined(self.root, {"skills/alpha/scripts/big.py": "binary"}), self.assertRaises(Withheld):
                    call()
        # A read of a file another process replaces is judged as any other, so `replaced` never reads past the
        # snapshot: a file there is read, and withheld once the snapshot leaves it unread.
        swapped = folder / "swapped.py"
        write(swapped, "pass\n")
        replaced_reads: dict[str, Callable[[], object]] = {
            "present": lambda: reader.present(swapped, replaced=True),
            "contents": lambda: reader.contents(swapped, replaced=True),
        }
        for read, call in replaced_reads.items():
            with self.subTest(read=read, replaced=True):
                with confined(self.root, {}):
                    self.assertIn(call(), (True, b"pass\n"))
                with confined(self.root, {"skills/alpha/scripts/swapped.py": "binary"}), self.assertRaises(Withheld):
                    call()
        # A walk is withheld only by an unread file its caller reads, never by one in a folder it skips.
        # A walk below a folder whose name casefolding lengthens, as ß folds to ss, still reads each unread file's own
        # name: a.md, which a slice at the folded length would cut to .md, a name no Markdown predicate takes.
        folded = self.root / "docs" / "straße"
        write(folded / "kept.md", "Kept.\n")
        with confined(self.root, {"docs/straße/a.md": "binary"}), self.assertRaises(Withheld) as raised:
            skill_inventory.SnapshotReader(folded).search(
                folded, lambda _name: True, needed=skill_inventory.is_markdown_name
            )
        self.assertEqual("docs/straße/a.md binary", raised.exception.stated)
        with confined(self.root, {"skills/alpha/scripts/big.png": "binary", "skills/alpha/.git/x.md": "binary"}):
            reader.search(skill.parent, lambda _name: True, needed=lambda name: name.endswith(".md"))


class WalkedReadTests(SnapshotTestCase):
    """A walk under a review's confinement is withheld by an unread file its caller reads, and only by one: an unread
    file of each kind a command's walks read withholds the command, so a predicate the code passes that is narrower
    than what its caller reads fails here, and each file a caller of a walk opens is one its predicate takes, so one
    that reads more than its predicate fails here too."""

    # Each function that reads the files a walk of the skill folder gives, by the predicate its walk is judged by, None
    # for one judged by every file.
    def readers(self) -> dict[str, Callable[[str], bool] | None]:
        return {
            "inventory": None,
            "scanned_texts": skill_inventory.is_markdown_name,
            "skill_markdown": skill_inventory.is_markdown_name,
            "data_settings": skill_inventory.sets_settings,
        }

    def test_the_readers_are_every_function_that_reads_a_walk(self) -> None:
        tree = ast.parse(Path(skill_inventory.__file__).read_text(encoding="utf-8"))
        walks = {"folder_files", "scanned_files"}
        callers = {
            function.name
            for function in ast.walk(tree)
            if isinstance(function, ast.FunctionDef)
            for call in ast.walk(function)
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id in walks
        }
        # scanned_files passes its walk on to its callers, which read it.
        self.assertEqual(callers - {"scanned_files"}, set(self.readers()))

    def test_an_unread_file_of_each_kind_a_command_reads_withholds_it(self) -> None:
        # Each command and an unread file of a kind only the walk it reaches reads: inventory sizes every file, scan
        # and status read the skill's Markdown, and tools also reads a subagent's settings from JSON and Python.
        cases = {
            "inventory": ("assets/big.png", "references/big.txt", "references/big.md"),
            "scan": ("references/big.md",),
            "status": ("references/big.md",),
            "tools": ("references/big.md", "data/big.json", "data/big.py"),
        }
        skill = self.skill("Run it.\n")
        folder = skill.parent
        write(folder / "references" / "kept.md", "Kept.\n")
        commands: dict[str, Callable[[], list[str]]] = {
            "inventory": lambda: skill_inventory.inventory(folder),
            "scan": lambda: skill_inventory.scan([folder]),
            "status": lambda: skill_inventory.status_lines(folder),
            "tools": lambda: skill_inventory.tools(skill),
        }
        for command, names in cases.items():
            for name in names:
                unread = f"skills/alpha/{name}"
                with self.subTest(command=command, unread=name), confined(self.root, {unread: "file-size-limit"}):
                    try:
                        lines = commands[command]()
                    except Withheld as refused:
                        self.assertEqual(f"{unread} file-size-limit", refused.stated)
                    else:
                        self.assertIn(unread, " ".join(line for line in lines if line.startswith("WITHHELD")))

    def test_each_file_a_walks_caller_opens_is_one_its_predicate_takes(self) -> None:
        skill = self.skill(
            "Read [the guide](references/guide.md) and run `python ${CLAUDE_SKILL_DIR}/scripts/run.py`,\n"
            "`bash ${CLAUDE_SKILL_DIR}/scripts/run.sh`, and read its DONE line.\n",
            {"runtime_support": {"claude-code": "full", "codex": "full", "copilot-cli": "full"}},
        )
        folder = skill.parent
        files = {
            "references/guide.md": "---\nmodel: sonnet\n---\nGuide.\n",
            "references/notes.txt": "Notes.\n",
            "assets/logo.png": "png",
            "data/config.json": '{"model": "sonnet"}\n',
            "data/settings.yaml": "model: sonnet\n",
            "scripts/run.py": 'print("DONE")\n',
            "scripts/run.sh": "#!/usr/bin/env bash\necho DONE\n",
            "scripts/test_run.py": "def test_run() -> None:\n    pass\n",
            "scripts/tool.js": "console.log('DONE')\n",
            "node_modules/x.md": "Skipped.\n",
        }
        for name, content in files.items():
            write(folder / name, content)
        readers = {getattr(skill_inventory, name).__code__: predicate for name, predicate in self.readers().items()}
        opened: list[tuple[Path, str]] = []

        def reader_of() -> str | None:
            frame: FrameType | None = sys._getframe(2)
            while frame is not None:
                if frame.f_code in readers:
                    return frame.f_code.co_name
                frame = frame.f_back
            return None

        real = Path.open

        def recorded(path: Path, *arguments: Any, **options: Any) -> Any:
            if (reader := reader_of()) is not None:
                opened.append((path, reader))
            return real(path, *arguments, **options)

        commands: dict[str, Callable[[], object]] = {
            "inventory": lambda: skill_inventory.inventory(folder),
            "tools": lambda: skill_inventory.tools(skill),
            "scan": lambda: skill_inventory.scan([folder]),
            "status": lambda: skill_inventory.status_lines(folder),
        }
        with confined(self.root, {}), mock.patch.object(Path, "open", recorded):
            for command in commands.values():
                command()
        predicates = self.readers()
        self.assertEqual(set(predicates), {reader for _, reader in opened})
        for path, reader in opened:
            predicate = predicates[reader]
            if predicate is not None and within(path, folder):
                with self.subTest(reader=reader, path=path.relative_to(folder).as_posix()):
                    self.assertTrue(predicate(path.name))

    def test_a_file_whose_settings_are_never_read_is_never_opened_for_them(self) -> None:
        """tools reads a subagent's settings from Markdown, JSON, and Python alone, so a file of another kind that
        cannot be read no longer fails it, while inventory, which sizes every file, still fails on it."""
        skill = self.skill("Run it.\n")
        write(skill.parent / "assets" / "logo.png", "png")
        real = skill_inventory.SnapshotReader.contents

        def contents(reader: skill_inventory.SnapshotReader, path: Path) -> bytes:
            if path.name == "logo.png":
                raise PermissionError(13, "unreadable", os.fsdecode(path))
            return real(reader, path)

        with mock.patch.object(skill_inventory.SnapshotReader, "contents", contents):
            self.assertIn("MODEL none", skill_inventory.tools(skill))
            with self.assertRaises(PermissionError):
                skill_inventory.inventory(skill.parent)


class ListingTests(SnapshotTestCase):
    """Each listing an outside read makes withholds what the snapshot leaves unread below it, where a listing that
    passed it over would answer as though it were not there."""

    def cases(self) -> dict[str, tuple[str, Callable[[], object]]]:
        """Each listing check, with the unread path only it meets and the call that makes it."""
        inventory = skill_inventory
        skills = self.root / "skills"
        alpha = skills / "alpha"
        plugin = self.root / "plug"
        return {
            "available_lines": ("skills/beta/SKILL.md", lambda: inventory.available_lines("x", [("source", skills)])),
            "plugin_roots": (
                "plugins/b/.claude-plugin/plugin.json",
                lambda: inventory.plugin_roots(self.root / "plugins"),
            ),
            "skill_folders": ("skills/beta/SKILL.md", lambda: inventory.skill_folders(skills)),
            "plugin_lines skills": (
                "plug/skills/beta/SKILL.md",
                lambda: inventory.plugin_lines(plugin / "skills" / "alpha"),
            ),
            "plugin_lines source": ("source.json", lambda: inventory.plugin_lines(alpha)),
            "plugin_lines metadata": ("deploy-meta/beta.json", lambda: inventory.plugin_lines(alpha)),
            "outside_scripts": ("shared/b.py", lambda: inventory.outside_scripts(self.root / "shared")),
            "outside_scripts absent": ("gone/b.py", lambda: inventory.outside_scripts(self.root / "gone")),
            # A snapshot holds no empty folder, so a roots folder every file of which is unread is absent.
            "available_lines absent": (
                "gone/beta/SKILL.md",
                lambda: inventory.available_lines("x", [("source", self.root / "gone")]),
            ),
            "plugin_roots absent": (
                "gone/b/.claude-plugin/plugin.json",
                lambda: inventory.plugin_roots(self.root / "gone"),
            ),
            "skill_scripts absent": (
                "skills/alpha/scripts/x.py",
                lambda: inventory.skill_scripts(alpha, alpha / "scripts"),
            ),
            "main_files absent": ("gone/SKILL.md", lambda: inventory.main_files(self.root / "gone")),
            "trigger_scenario_lines": (
                f"{SCENARIOS}/other/scenario.json",
                lambda: inventory.trigger_scenario_lines(alpha, "model"),
            ),
            "dependency_folders": ("skills/beta/scripts/x.py", lambda: inventory.dependency_folders(alpha, [])),
            "defined_agents": ("agents/x.md", lambda: inventory.defined_agents(alpha)),
            "sample_lines": (
                "docs/runtime-prompts/alpha/role.txt",
                lambda: inventory.sample_lines([(alpha / "SKILL.md", 1)]),
            ),
        }

    @override
    def setUp(self) -> None:
        super().setUp()
        self.skill("Run it.\n", {"skill_deps": ["beta"]})
        write(self.root / "plugins" / "a" / "x.md", "A.\n")
        write(self.root / "plug" / ".claude-plugin" / "plugin.json", json.dumps({"name": "plug"}))
        write(self.root / "plug" / "skills" / "alpha" / "SKILL.md", "---\ndescription: Run.\n---\nRun it.\n")
        write(self.root / ".claude-plugin" / "marketplace.json", json.dumps({"name": "m", "plugins": []}))
        write(self.root / "shared" / "a.py", "pass\n")
        write(self.root / SCENARIOS / "description" / "scenario.json", json.dumps({"requests": []}))

    def kept(self) -> dict[str, tuple[str, Callable[[], object]]]:
        """Each listing check given the names it listed, with an unread path in a folder the listing gives, below
        every folder the call lists, and the call that makes it."""
        inventory = skill_inventory
        skills = self.root / "skills"
        alpha = skills / "alpha"
        deep = "/".join(["plugins", "a", *(["sub"] * skill_inventory.PLUGIN_DEPTH)])
        write(self.root / deep / "keep.md", "Kept.\n")
        write(alpha / "assets" / "logo.png", "png")
        write(self.root / "plug" / "skills" / "alpha" / "assets" / "logo.png", "png")
        write(self.root / "shared" / "pkg" / "a.py", "pass\n")
        write(self.root / SCENARIOS / "description" / "notes" / "keep.md", "Kept.\n")
        return {
            "listed_in_folders": (
                f"{SCENARIOS}/description/notes/big.md",
                lambda: inventory.listed_in_folders(self.root / SCENARIOS, "scenario.json"),
            ),
            "plugin_roots": (f"{deep}/big.md", lambda: inventory.plugin_roots(self.root / "plugins")),
            "available_lines": (
                "skills/alpha/assets/big.png",
                lambda: inventory.available_lines("x", [("source", skills)]),
            ),
            "plugin_lines skills": (
                "plug/skills/alpha/assets/big.png",
                lambda: inventory.plugin_lines(self.root / "plug" / "skills" / "alpha"),
            ),
            "outside_scripts": ("shared/pkg/big.py", lambda: inventory.outside_scripts(self.root / "shared")),
            "skill_folders": ("skills/alpha/assets/big.png", lambda: inventory.skill_folders(skills)),
        }

    def test_each_listing_leaves_an_unread_path_in_a_folder_it_gives_to_that_folder(self) -> None:
        for case, (unread, call) in self.kept().items():
            with self.subTest(case=case), confined(self.root, {unread: "file-size-limit"}):
                call()

    def test_each_listing_withholds_the_unread_path_only_it_meets(self) -> None:
        for case, (unread, call) in self.cases().items():
            with self.subTest(case=case):
                with confined(self.root, {}):
                    call()
                with confined(self.root, {unread: "file-size-limit"}), self.assertRaises(Withheld) as raised:
                    call()
                self.assertEqual(f"{unread} file-size-limit", raised.exception.stated)


class ProbeTests(ListingTests):
    """Each probe of whether a file is there withholds a file the snapshot leaves unread, where the probe would answer
    as though the file were not there, or were read."""

    @override
    def kept(self) -> dict[str, tuple[str, Callable[[], object]]]:
        return {}

    @override
    def cases(self) -> dict[str, tuple[str, Callable[[], object]]]:
        inventory = skill_inventory
        alpha = self.root / "skills" / "alpha"
        return {
            "source_root": ("deploy-meta/alpha.json", lambda: inventory.source_root(alpha)),
            "samples_root": (
                skill_menu.SOURCE_FILE,
                lambda: inventory.samples_root(self.root / ".claude" / "skills" / "alpha"),
            ),
            "read_metadata": ("deploy-meta/alpha.json", lambda: inventory.read_metadata(self.root, "alpha")),
            "plugin_lines marketplace": (skill_menu.PLUGIN_MARKETPLACE, lambda: inventory.plugin_lines(alpha)),
            "plugin_hooks": (
                f"plug/{skill_menu.PLUGIN_HOOKS}",
                lambda: inventory.plugin_hooks(self.root / "plug" / "skills" / "alpha"),
            ),
        }


class JudgeTests(SnapshotTestCase):
    """Each judge of a review's confinement, by the forms its callers give it."""

    def test_each_refusal_gives_its_reason_as_written(self) -> None:
        self.assertEqual("docs/a.md binary", str(Withheld("binary", "docs/a.md")))
        self.assertEqual("binary", str(Withheld("binary")))
        cases = {
            "outside": (self.outside / "x.md", "outside the source snapshot"),
            "colon": (
                self.root / "docs" / "a.md:s",
                "a colon in its path names a drive or a stream on Windows, which a review never reads",
            ),
        }
        for case, (path, reason) in cases.items():
            with self.subTest(case=case), confined(self.root, {}), self.assertRaises(Withheld) as raised:
                skill_inventory.confine(path)
            self.assertEqual(reason, raised.exception.reason)

    @LINKABLE
    def test_a_link_is_refused_by_its_reason_at_the_place_it_lies(self) -> None:
        (self.root / "docs").symlink_to(self.outside, target_is_directory=True)
        with confined(self.root, {}), self.assertRaises(Withheld) as raised:
            skill_inventory.opened_path(self.root / "docs" / "x.md")
        self.assertEqual(
            ("a symbolic link or junction lies on its path, which a review never follows", "docs"),
            (raised.exception.reason, raised.exception.path),
        )

    def test_a_path_whose_written_form_is_refused_is_withheld_by_that_refusal(self) -> None:
        with (
            confined(self.root, {}),
            mock.patch.object(skill_inventory, "written_refusal", return_value="a form refused"),
            self.assertRaises(Withheld) as raised,
        ):
            skill_inventory.confine(self.root / "docs" / "a.md")
        self.assertEqual(("a form refused", "docs/a.md"), (raised.exception.reason, raised.exception.path))

    def test_an_absent_path_resolves_as_written(self) -> None:
        with confined(self.root, {}):
            self.assertEqual(self.root / "gone" / "x.md", skill_inventory.opened_path(self.root / "gone" / "x.md"))

    def test_the_root_is_the_empty_path_and_a_listing_or_walk_of_it_judges_every_unread_path(self) -> None:
        with confined(self.root, {"big.md": "binary"}) as confinement:
            self.assertEqual("", confinement.relative(self.root))
            self.assertEqual("", skill_inventory.snapshot_name(self.root))
            judges: dict[str, Callable[[], None]] = {
                "listing": lambda: skill_inventory.confine_listing(self.root, ["docs"]),
                "walk": lambda: confinement.judge_search(self.root, lambda _: True, frozenset()),
            }
            for case, judge in judges.items():
                with self.subTest(case=case), self.assertRaises(Withheld) as raised:
                    judge()
                self.assertEqual("big.md binary", raised.exception.stated)
        self.assertEqual("skills/alpha", skill_inventory.snapshot_name(Path("skills") / "alpha"))

    def test_a_listing_or_walk_judges_each_unread_path_below_it_whatever_sorts_first(self) -> None:
        docs = self.root / "docs"
        with confined(self.root, {"aaa.md": "binary", "docs/big.md": "binary"}) as confinement:
            judges: dict[str, Callable[[], None]] = {
                "listing": lambda: skill_inventory.confine_listing(docs, ["kept.md"]),
                "walk": lambda: confinement.judge_search(docs, lambda _: True, frozenset()),
            }
            for case, judge in judges.items():
                with self.subTest(case=case), self.assertRaises(Withheld) as raised:
                    judge()
                self.assertEqual("docs/big.md binary", raised.exception.stated)
        # A path below a folder the listing gives is that folder's, however deep.
        with confined(self.root, {"docs/sub/deeper/big.md": "binary"}):
            skill_inventory.confine_listing(docs, ["sub"])

    def test_an_unsafe_path_is_never_matched_to_the_file_windows_reads_its_name_as(self) -> None:
        # Each path the snapshot leaves out, and the held file Windows would open by that name.
        for unread, held in (
            ("docs/a\\b.md", "docs/a/b.md"),
            ("skills\\alpha\\SKILL.md", "skills/alpha/SKILL.md"),
            ("x\\y/z.md", "x/y/z.md"),
            ("docs/n.md:s", "docs/n.md"),
            ("docs/n.md::$DATA", "docs/n.md"),
            ("C:n.md", "n.md"),
        ):
            with self.subTest(unread=unread), confined(self.root, {unread: "unsafe-path"}) as confinement:
                path = self.root / held
                self.assertEqual(held, confinement.judge(path))
                if "\\" in unread:
                    skill_inventory.confine_listing(path.parent, [path.name])
                    confinement.judge_search(path.parent, lambda _: True, frozenset())
                # A listing and a walk that miss it withhold it by its own name.
                with self.assertRaises(Withheld) as listing:
                    skill_inventory.confine_listing(self.root, [])
                with self.assertRaises(Withheld) as walk:
                    confinement.judge_search(self.root, lambda _: True, frozenset())
                stated = f"{unread} unsafe-path"
                self.assertEqual((stated, stated), (listing.exception.stated, walk.exception.stated))

    def test_a_walk_skips_only_the_folders_below_its_top(self) -> None:
        top = self.root / "node_modules" / "pkg"
        with confined(self.root, {"node_modules/pkg/big.md": "binary"}) as confinement:
            with self.assertRaises(Withheld) as raised:
                confinement.judge_search(top, lambda _: True, SKIPPED_FOLDERS)
            self.assertEqual("node_modules/pkg/big.md binary", raised.exception.stated)
        with confined(self.root, {"node_modules/pkg/node_modules/big.md": "binary"}) as confinement:
            confinement.judge_search(top, lambda _: True, SKIPPED_FOLDERS)


class WithheldTests(SnapshotTestCase):
    """A bucket of a skill's lines a refusal leaves incomplete is withheld whole, by one WITHHELD line in its place."""

    FULL: ClassVar[dict[str, object]] = {
        "runtime_support": {"claude-code": "full", "codex": "full", "copilot-cli": "full"}
    }

    def test_the_buckets_are_the_three_a_review_withholds_and_no_other_is_printed(self) -> None:
        self.assertEqual(frozenset({"runtime-support", "status-lines", "listing"}), skill_inventory.WITHHELD_BUCKETS)
        self.assertEqual("WITHHELD listing a b", skill_inventory.withheld_line("listing", "a\nb"))
        with self.assertRaisesRegex(ValueError, "'agents'"):
            skill_inventory.withheld_line("agents", "a")

    def test_a_refusal_names_the_path_it_refuses(self) -> None:
        with confined(self.root, {"docs/a.md": "binary"}):
            with self.assertRaises(Withheld) as raised:
                skill_inventory.confine(self.root / "docs" / "a.md")
            self.assertEqual(
                ("binary", "docs/a.md", "docs/a.md binary"),
                (raised.exception.reason, raised.exception.path, raised.exception.stated),
            )
            with self.assertRaises(Withheld) as raised:
                skill_inventory.confine(self.outside / "x.md")
            self.assertEqual(
                f"{(self.outside / 'x.md').as_posix()} {skill_inventory.OUTSIDE_SNAPSHOT}", raised.exception.stated
            )

    def test_a_resolve_that_lands_elsewhere_in_the_snapshot_is_refused_after_the_probe(self) -> None:
        # A link the probe does not see, as one made after it looked, which judge_resolved alone then refuses; a resolve
        # that lands on the path as written, in any case, passes.
        path = write(self.root / "docs" / "a.md", "A.\n")
        lands = {"elsewhere": self.root / "docs" / "b.md", "as written": self.root / "DOCS" / "A.md"}
        for case, resolved in lands.items():
            with (
                self.subTest(case=case),
                confined(self.root, {}),
                mock.patch.object(skill_inventory, "is_link_or_junction", return_value=False),
                mock.patch.object(skill_inventory, "resolved_path", return_value=resolved),
            ):
                if case == "as written":
                    self.assertEqual(resolved, skill_inventory.opened_path(path))
                    continue
                with self.assertRaises(Withheld) as raised:
                    skill_inventory.opened_path(path)
                self.assertEqual(
                    (skill_inventory.LINKED_IN_SNAPSHOT, "docs/a.md"), (raised.exception.reason, raised.exception.path)
                )

    def test_a_stream_of_an_unread_file_is_refused_rather_than_judged_absent(self) -> None:
        # Windows opens big.md::$DATA as big.md itself, which the snapshot leaves unread, where the name as written is
        # no path the manifest lists.
        with confined(self.root, {"docs/big.md": "file-size-limit"}), self.assertRaises(Withheld) as raised:
            skill_inventory.outside_bytes(self.root / "docs" / "big.md::$DATA")
        self.assertEqual("docs/big.md::$DATA", raised.exception.path)

    def test_a_link_state_that_cannot_be_read_withholds_the_path(self) -> None:
        write(self.root / "docs" / "a.md", "A.\n")
        denied = PermissionError(13, "denied")
        with (
            confined(self.root, {}),
            mock.patch.object(skill_inventory, "is_link_or_junction", side_effect=denied),
            self.assertRaises(Withheld) as raised,
        ):
            skill_inventory.opened_path(self.root / "docs" / "a.md")
        self.assertEqual(
            ("its link state cannot be read: denied", "docs"), (raised.exception.reason, raised.exception.path)
        )

    def test_a_recorded_reason_holding_a_line_break_stays_on_one_line(self) -> None:
        skill = self.skill(
            "Read [the guide](../../docs/guide.md) and run `python ${CLAUDE_SKILL_DIR}/scripts/big.py`.\n"
        )
        guide = {"docs/guide.md": "file-size\nlimit"}
        unread = self.manifest({**guide, "skills/alpha/scripts/big.py": "too\rbig"})
        # The inventory of a skill whose own file is unread is withheld whole, so the guide alone is unread for it.
        with confined(self.root, guide):
            lines = skill_inventory.inventory(skill.parent)
        with confined(self.root, unread):
            lines += skill_inventory.status_lines(skill.parent)
        self.assertEqual(
            [
                "OUTSIDE_UNREAD SKILL.md:4 ../../docs/guide.md file-size limit",
                f"SCRIPT_UNREAD {skill.as_posix()} 4 " + "${CLAUDE_SKILL_DIR}/scripts/big.py too big",
                "WITHHELD status-lines skills/alpha/scripts/big.py too big",
            ],
            [line for line in lines if line.startswith(("OUTSIDE_UNREAD", "SCRIPT_UNREAD", "WITHHELD"))],
        )

    def test_the_runtime_support_lines_are_withheld_and_the_rest_stand(self) -> None:
        skill = self.skill("Run it.\n", self.FULL, frontmatter="allowed-tools: Read\n")
        write(skill.parent / "scripts" / "update.ps1", "git push\n")
        with confined(self.root, self.manifest()), process_spy():
            lines = skill_inventory.tools(skill)
        self.assertIn(
            "WITHHELD runtime-support skills/alpha/scripts/update.ps1 is PowerShell, not parsed in a review", lines
        )
        self.assertEqual([], [line for line in lines if line.startswith("RUNTIME")])
        self.assertIn("ALLOWED Read", lines)

    def test_a_trigger_scenario_listing_the_snapshot_leaves_incomplete_is_withheld(self) -> None:
        skill = self.skill("Run it.\n")
        scenario = f"{SCENARIOS}/description/scenario.json"
        with confined(self.root, self.manifest(fetchable=(scenario,))):
            lines = skill_inventory.tools(skill)
        self.assertIn(f"WITHHELD listing {scenario} not fetched", lines)
        self.assertEqual([], [line for line in lines if "TRIGGER_SCENARIO" in line])

    def test_a_status_line_comparison_a_refusal_leaves_incomplete_is_withheld_and_one_review_skips(self) -> None:
        skill = self.skill("Run `python ${CLAUDE_SKILL_DIR}/scripts/run.py` and read its DONE line.\n")
        write(skill.parent / "scripts" / "run.py", 'print("DONE")\n')
        core = "skills/ejryan89-skill-core/scripts/console.py"
        with confined(self.root, self.manifest(fetchable=(core,))):
            self.assertEqual(
                [f"WITHHELD status-lines {core} not fetched"],
                [line for line in skill_inventory.scan([skill.parent]) if line.startswith("WITHHELD")],
            )
            self.assertEqual(
                [],
                [
                    line
                    for line in skill_inventory.scan([skill.parent], compare_status=False)
                    if line.startswith("WITHHELD")
                ],
            )


def run(*arguments: str) -> tuple[int, str]:
    stdout = io.StringIO()
    with redirect_stdout(stdout):
        code = skill_inventory.main(list(arguments))
    return code, stdout.getvalue()


class CommandLineTests(SnapshotTestCase):
    """The command line never enters a confinement, so a skill a review would withhold lines of prints what it printed
    before confinement was added: each expected output below is the one main printed at 942454e3."""

    def test_a_skill_a_review_would_withhold_lines_of_prints_as_before(self) -> None:
        full = {"runtime_support": {"claude-code": "full", "codex": "full", "copilot-cli": "full"}}
        skill = self.skill(
            "Run `python ${CLAUDE_SKILL_DIR}/scripts/run.py` and read its DONE line.\n"
            "Read [the guide](../../docs/guide.md).\n",
            full,
            frontmatter="allowed-tools: Read\n",
        )
        write(skill.parent / "scripts" / "run.py", 'print("DONE")\nprint("EXTRA")\n')
        write(skill.parent / "scripts" / "update.ps1", "git push\n")
        write(self.root / "docs" / "guide.md", "Guide.\n")
        root = self.root.as_posix()
        expected = {
            ("inventory", skill.parent): (
                "FILE helper 29 10 scripts/run.py\n"
                "FILE helper 9 3 scripts/update.ps1\n"
                "FILE main 157 40 SKILL.md\n"
                "TOTAL main 1 157 40\n"
                "TOTAL helper 2 38 13\n"
                "TOTAL test 0 0 0\n"
                "TOTAL doc 0 0 0\n"
                "TOTAL data 0 0 0\n"
                "TOTAL all 3 195 53\n"
                "OUTSIDE_READ SKILL.md:6 7 2 ../../docs/guide.md\n"
                "TOTAL outside 1 7 2\n"
            ),
            ("tools", skill): (
                "MODEL none\n"
                "DESCRIPTION 4 1\n"
                "INVOCATION model\n"
                "DESCRIPTION_LEAD Run.\n"
                f"NO_TRIGGER_SCENARIO {root}/{SCENARIOS}\n"
                "RUNTIME claude-code full needs=none\n"
                "RUNTIME codex full needs=none\n"
                "RUNTIME copilot-cli full needs=none\n"
                "RUNTIME_NEEDS sandbox-network git push scripts/update.ps1\n"
                "RUNTIME_NEEDS write-outside-workspace git push scripts/update.ps1\n"
                "RUNTIME_OVERCLAIMED codex sandbox-network,write-outside-workspace\n"
                "ALLOWED Read\n"
                "IMPLIED Read 5\n"
            ),
            ("scan", skill.parent): f"UNEXPLAINED {root}/skills/alpha/scripts/run.py 2 EXTRA\n",
        }
        with mock.patch.object(powershell_commands, "read", return_value=[[["git", "push"]]]):
            for (command, target), output in expected.items():
                with self.subTest(command=command):
                    self.assertEqual((0, output), run(command, str(target)))
        # The same skill under a review's confinement withholds its runtime support lines and reads no guide.
        unread = self.manifest({"docs/guide.md": "file-size-limit"})
        with confined(self.root, unread), process_spy():
            self.assertIn(
                "WITHHELD runtime-support skills/alpha/scripts/update.ps1 is PowerShell, not parsed in a review",
                skill_inventory.tools(skill),
            )
            self.assertIn(
                "OUTSIDE_UNREAD SKILL.md:6 ../../docs/guide.md file-size-limit", skill_inventory.inventory(skill.parent)
            )
