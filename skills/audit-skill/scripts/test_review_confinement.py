"""audit-skill's measurement held to a source snapshot, as a review's input measures a pull request's skill.

Under `skill_inventory.confined`, every read TREE_READ_ALLOWED sanctions outside the examined folder is judged against
the snapshot before anything stats, resolves, opens, or lists it, a path the snapshot's manifest lists but holds no
file at is unread rather than missing, and no process starts. A spy over the file system's reads raises on a path
outside the snapshot, so a refusal must come before the read, and one over the process starts raises on any.
"""

from __future__ import annotations

import builtins
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, redirect_stdout
from pathlib import Path
from typing import Any, ClassVar, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import powershell_commands
import skill_inventory
import snapshot_manifest
from path_containment import within
from skill_inventory import Withheld, confined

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
)
# The process starts the spy watches; each one the platform has is patched.
STARTS = (
    (subprocess, "Popen"),
    *((os, name) for name in ("posix_spawn", "posix_spawnp", "system", "startfile")),
    *((os, name) for name in ("execv", "execve", "execvp", "execvpe", "spawnv", "spawnve", "spawnvp", "spawnvpe")),
)


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def lexical(path: object) -> str | None:
    """A path a call is given, absolute and normalized by its text, or None for a descriptor."""
    if not isinstance(path, str | bytes | os.PathLike):
        return None
    text = os.fsdecode(path)
    return os.path.normcase(os.path.normpath(os.path.abspath(text)))  # noqa: PTH100 - text only; resolving would read it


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
            if text is not None and not allowed(text):
                fired.append(text)
                raise SpyFired(text)
            return real(path, *arguments, **options)

        return call

    with ExitStack() as stack:
        for module, name in READS:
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
        "listed_in_folders": lambda path: inventory.listed_in_folders(path, "scenario.json"),
        "plugin_roots": inventory.plugin_roots,
        "manifest_name": inventory.manifest_name,
        "available_lines": lambda path: inventory.available_lines("x", [("source", path)]),
        "skill_folders": inventory.skill_folders,
        "dependency_folders": lambda path: inventory.dependency_folders(path / skill, []),
        "source_root": lambda path: inventory.source_root(path / skill),
        "read_metadata": lambda path: inventory.read_metadata(path, "x"),
        "unreadable_metadata": lambda path: inventory.unreadable_metadata(path, "x"),
        "plugin_lines": lambda path: inventory.plugin_lines(path / skill),
        "trigger_scenario_lines": lambda path: inventory.trigger_scenario_lines(path / skill, "model"),
        "sample_lines": lambda path: inventory.sample_lines([(path / skill / "SKILL.md", 1)]),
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

    def test_every_read_outside_the_snapshot_is_refused_before_it_is_made(self) -> None:
        forms = {name: form(self.root, self.outside) for name, form in FORMS.items()}
        forms[DRIVE_RELATIVE] = self.root / "C:x"
        for key, driver in drivers().items():
            for name, path in forms.items():
                with self.subTest(key=key, form=name), confined(self.root, {}), read_spy(self.root) as fired:
                    try:
                        driver(path)
                    except Withheld:
                        refused = True
                    else:
                        refused = False
                    self.assertEqual([], fired)
                    # Windows joins C:x to a root on drive C: as a name inside it, which is then no outside read.
                    if name != DRIVE_RELATIVE or sys.platform != "win32":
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

    @unittest.skipIf(sys.platform == "win32", "a symbolic link needs a privilege on Windows")
    def test_a_link_inside_the_snapshot_is_never_followed(self) -> None:
        skill = self.skill("Read [notes](docs/notes.md).\n")
        (skill.parent / "docs").symlink_to(self.outside, target_is_directory=True)
        with confined(self.root, {}), read_spy(self.root) as fired:
            with self.assertRaises(Withheld) as raised:
                skill_inventory.opened_path(skill.parent / "docs" / "x.md")
            self.assertEqual(skill_inventory.LINKED_IN_SNAPSHOT, raised.exception.reason)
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
        for case, folder in self.powershell_skills().items():
            with self.subTest(case=case), confined(self.root, {}), process_spy(), read_spy(self.root) as fired:
                with self.assertRaises(Withheld) as raised:
                    skill_inventory.own_needs(folder)
                self.assertEqual(skill_inventory.POWERSHELL_UNPARSED, raised.exception.reason)
                self.assertEqual([], fired)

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
                "WITHHELD status-lines ${CLAUDE_SKILL_DIR}/scripts/big.py file-size-limit",
            ],
            lines,
        )

    def test_a_listing_that_misses_an_unread_path_is_withheld(self) -> None:
        skill = self.skill("Run.\n")
        scenario = f"{SCENARIOS}/description/scenario.json"
        with confined(self.root, self.manifest(fetchable=(scenario,))), read_spy(self.root) as fired:
            with self.assertRaises(Withheld) as raised:
                skill_inventory.trigger_scenario_lines(skill.parent, "model")
            self.assertEqual(f"{scenario} not fetched", raised.exception.reason)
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
                self.assertEqual(reason, raised.exception.reason)
        # An unread file in a folder the listing gives is that folder's to withhold.
        with confined(self.root, {"agents/kept/big.md": "binary"}):
            self.assertEqual(
                [self.root / "agents" / "held.md"], skill_inventory.listed_entries(self.root / "agents", "*.md")
            )


class WithheldTests(SnapshotTestCase):
    """A bucket of a skill's lines a refusal leaves incomplete is withheld whole, by one WITHHELD line in its place."""

    FULL: ClassVar[dict[str, object]] = {
        "runtime_support": {"claude-code": "full", "codex": "full", "copilot-cli": "full"}
    }

    def test_the_buckets_are_the_three_a_review_withholds_and_no_other_is_printed(self) -> None:
        self.assertEqual(frozenset({"runtime-support", "status-lines", "listing"}), skill_inventory.WITHHELD_BUCKETS)
        self.assertEqual("WITHHELD listing a b", skill_inventory.withheld_line("listing", "a\nb"))
        with self.assertRaises(ValueError):
            skill_inventory.withheld_line("agents", "a")

    def test_a_recorded_reason_holding_a_line_break_stays_on_one_line(self) -> None:
        skill = self.skill(
            "Read [the guide](../../docs/guide.md) and run `python ${CLAUDE_SKILL_DIR}/scripts/big.py`.\n"
        )
        unread = self.manifest({"docs/guide.md": "file-size\nlimit", "skills/alpha/scripts/big.py": "too\rbig"})
        with confined(self.root, unread):
            lines = [*skill_inventory.inventory(skill.parent), *skill_inventory.status_lines(skill.parent)]
        self.assertEqual(
            [
                "OUTSIDE_UNREAD SKILL.md:4 ../../docs/guide.md file-size limit",
                f"SCRIPT_UNREAD {skill.as_posix()} 4 " + "${CLAUDE_SKILL_DIR}/scripts/big.py too big",
                "WITHHELD status-lines ${CLAUDE_SKILL_DIR}/scripts/big.py too big",
            ],
            [line for line in lines if line.startswith(("OUTSIDE_UNREAD", "SCRIPT_UNREAD", "WITHHELD"))],
        )

    def test_the_runtime_support_lines_are_withheld_and_the_rest_stand(self) -> None:
        skill = self.skill("Run it.\n", self.FULL, frontmatter="allowed-tools: Read\n")
        write(skill.parent / "scripts" / "update.ps1", "git push\n")
        with confined(self.root, self.manifest()), process_spy():
            lines = skill_inventory.tools(skill)
        self.assertIn("WITHHELD runtime-support PowerShell is not parsed in a review", lines)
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
                "RUNTIME_OVERCLAIMED codex sandbox-network\n"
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
            self.assertIn("WITHHELD runtime-support PowerShell is not parsed in a review", skill_inventory.tools(skill))
            self.assertIn(
                "OUTSIDE_UNREAD SKILL.md:6 ../../docs/guide.md file-size-limit", skill_inventory.inventory(skill.parent)
            )
