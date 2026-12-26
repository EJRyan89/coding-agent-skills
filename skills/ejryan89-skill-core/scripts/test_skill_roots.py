"""Regression tests for the sibling lookup and the skills directories scripts refuse to write inside."""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import skill_roots
from executable_locator import RelativeEnvironmentPath
from module_closure import copy_with_imports
from skill_roots import MissingSibling, deployed_skill_roots, plugin_name, sibling_scripts, skills_directory_holding
from test_path_containment import resolving_as_python_312
from test_permission_denial import makes_file_links

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = unittest.skipUnless(makes_file_links(), "Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}


class DeployedSkillRootsTests(unittest.TestCase):
    def test_the_two_roots_the_deployer_owns_under_the_home(self) -> None:
        home = Path(tempfile.gettempdir()).resolve() / "a home" / "with spaces"
        with mock.patch("pathlib.Path.home", return_value=home):
            self.assertEqual((home / ".claude" / "skills", home / ".agents" / "skills"), deployed_skill_roots())

    def test_a_relative_home_is_refused_by_its_variable_rather_than_read_under_the_working_directory(self) -> None:
        # Path.home() reads a relative profile folder as given, so a script judged a folder under its working
        # directory as the deployer's own.
        with mock.patch("pathlib.Path.home", return_value=Path("a home")), self.assertRaises(RelativeEnvironmentPath):
            deployed_skill_roots()

    def test_the_core_is_named_for_the_folder_it_is_deployed_in(self) -> None:
        self.assertEqual("ejryan89-skill-core", skill_roots.SKILL_CORE)
        self.assertEqual(skill_roots.SKILL_CORE, Path(skill_roots.__file__).resolve().parents[1].name)

    def test_the_running_skills_directory_is_the_one_holding_skill_core(self) -> None:
        self.assertEqual(Path(__file__).resolve().parents[2], skill_roots.SKILLS_ROOT)
        self.assertTrue((skill_roots.SKILLS_ROOT / "ejryan89-skill-core" / "scripts" / "skill_roots.py").is_file())


class SiblingScriptsTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def use_skills_root(self, root: Path) -> None:
        patch = mock.patch.object(skill_roots, "SKILLS_ROOT", root)
        patch.start()
        self.addCleanup(patch.stop)

    @staticmethod
    def make_skill(directory: Path) -> Path:
        (directory / "scripts").mkdir(parents=True)
        (directory / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")
        return directory / "scripts"

    def test_this_checkout_finds_a_sibling_beside_skill_core(self) -> None:
        here = Path(__file__).resolve()
        self.assertEqual(
            here.parents[2] / "ejryan89-code-review-core" / "scripts", sibling_scripts("ejryan89-code-review-core")
        )
        self.assertEqual(here.parent, sibling_scripts("ejryan89-skill-core"))

    def test_a_flat_checkout_finds_the_sibling_beside_the_skills_root(self) -> None:
        skills = self.root / "source tree" / "skills"
        scripts = self.make_skill(skills / "shared-dep")
        self.make_skill(skills / "ejryan89-skill-core")
        self.use_skills_root(skills)
        self.assertEqual(self.root / "source tree" / "skills" / "shared-dep" / "scripts", sibling_scripts("shared-dep"))
        self.assertEqual(scripts, sibling_scripts("shared-dep"))

    def test_a_deployed_home_finds_the_sibling_beside_skill_core(self) -> None:
        deployed = self.root / "a home" / ".claude" / "skills"
        self.make_skill(deployed / "ejryan89-skill-core")
        self.make_skill(deployed / "shared-dep")
        self.use_skills_root(deployed)
        self.assertEqual(
            self.root / "a home" / ".claude" / "skills" / "shared-dep" / "scripts", sibling_scripts("shared-dep")
        )

    def test_an_absent_sibling_raises_with_its_name(self) -> None:
        skills = self.root / "skills"
        self.make_skill(skills / "ejryan89-skill-core")
        (skills / "no-scripts").mkdir()
        # The skills directory is flat, so a skill nested under another folder is no sibling.
        self.make_skill(skills / "a category" / "nested-dep")
        self.use_skills_root(skills)
        for name in ("shared-dep", "no-scripts", "nested-dep"):
            with (
                self.subTest(name=name),
                contextlib.redirect_stdout(io.StringIO()) as printed,
                self.assertRaises(MissingSibling) as caught,
            ):
                sibling_scripts(name)
            self.assertEqual(name, caught.exception.name)
            self.assertEqual(1, caught.exception.code)
            self.assertEqual(f"FAILED MissingSibling: {caught.exception}\n", printed.getvalue())
            self.assertIn(f"skill {name} has no scripts under {skills}", str(caught.exception))
            self.assertIn("; deploy the skills that declare it in skill_deps again", str(caught.exception))

    def test_scripts_of_another_kind_or_that_a_stat_cannot_examine_are_named_so_never_as_missing(self) -> None:
        skills = self.root / "skills"
        self.make_skill(skills / "ejryan89-skill-core")
        (skills / "file-scripts").mkdir()
        (skills / "file-scripts" / "scripts").write_text("", encoding="utf-8")
        locked = self.make_skill(skills / "locked-dep")
        self.use_skills_root(skills)
        real_stat = Path.stat

        def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            if path == locked:
                raise PermissionError(13, "Permission denied", str(path))
            return real_stat(path, follow_symlinks=follow_symlinks)

        for name, scripts, reason in (
            ("file-scripts", skills / "file-scripts" / "scripts", "is not a folder"),
            ("locked-dep", locked, "cannot be examined: Permission denied"),
        ):
            with (
                self.subTest(name=name),
                mock.patch("pathlib.Path.stat", stat),
                contextlib.redirect_stdout(io.StringIO()) as printed,
                self.assertRaises(MissingSibling) as caught,
            ):
                sibling_scripts(name)
            self.assertEqual(f"skill {name}'s scripts {scripts} {reason}", str(caught.exception))
            self.assertEqual(f"FAILED MissingSibling: {caught.exception}\n", printed.getvalue())
            self.assertEqual((name, 1), (caught.exception.name, caught.exception.code))

    def test_the_quiet_lookup_returns_the_folder_or_the_reason_and_prints_and_raises_nothing(self) -> None:
        # A caller that runs a sibling's script, rather than importing it, refuses in its own words: the lookup it
        # asks prints no FAILED line on its stdout and ends nothing.
        skills = self.root / "skills"
        self.make_skill(skills / "ejryan89-skill-core")
        present = self.make_skill(skills / "present-dep")
        (skills / "file-scripts").mkdir()
        (skills / "file-scripts" / "scripts").write_text("", encoding="utf-8")
        self.use_skills_root(skills)
        for name, expected in (
            ("present-dep", present),
            (
                "absent-dep",
                f"skill absent-dep has no scripts under {skills}; "
                "deploy the skills that declare it in skill_deps again",
            ),
            ("file-scripts", f"skill file-scripts's scripts {skills / 'file-scripts' / 'scripts'} is not a folder"),
        ):
            with self.subTest(name=name), contextlib.redirect_stdout(io.StringIO()) as printed:
                self.assertEqual(expected, skill_roots.find_sibling_scripts(name))
            self.assertEqual("", printed.getvalue())

    def test_the_quiet_lookup_names_a_plugin_whose_name_cannot_be_known_without_raising(self) -> None:
        skills = self.root / "a plugin" / "skills"
        self.make_skill(skills / "ejryan89-skill-core")
        (skills.parent / ".claude-plugin").mkdir()
        (skills.parent / ".claude-plugin" / "plugin.json").write_text("{not json", encoding="utf-8")
        self.use_skills_root(skills)
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            reason = skill_roots.find_sibling_scripts("absent-dep")
        self.assertEqual("", printed.getvalue())
        self.assertIsInstance(reason, str)
        self.assertTrue(
            str(reason).startswith(f"skill absent-dep has no scripts under {skills}; reinstall the plugin: "), reason
        )

    @LINKABLE
    def test_scripts_that_are_a_link_to_nothing_are_missing(self) -> None:
        skills = self.root / "skills"
        self.make_skill(skills / "ejryan89-skill-core")
        (skills / "linked-dep").mkdir()
        (skills / "linked-dep" / "scripts").symlink_to(self.root / "nowhere", target_is_directory=True)
        self.use_skills_root(skills)
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(MissingSibling) as caught:
            sibling_scripts("linked-dep")
        self.assertEqual(
            f"skill linked-dep has no scripts under {skills}; deploy the skills that declare it in skill_deps again",
            str(caught.exception),
        )

    def test_a_script_whose_sibling_is_absent_ends_with_a_failed_line_and_exit_1(self) -> None:
        # A home no legacy code page can spell, so the line is shown to print in UTF-8 before run_main sets it up.
        deployed = self.root / "a home 家" / ".claude" / "skills"
        copy_with_imports(self.make_skill(deployed / "ejryan89-skill-core"), "skill_roots")
        script = self.make_skill(deployed / "dependent") / "run.py"
        script.write_text(
            "import sys\nfrom pathlib import Path\n"
            'sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))\n'
            "from skill_roots import sibling_scripts\n"
            'sys.path.insert(0, str(sibling_scripts("shared-dep")))\n',
            encoding="utf-8",
        )
        # A plugin's manifest beside the skills directory that is not JSON ends the script the same way.
        for manifest in (None, "{not json"):
            if manifest is not None:
                (deployed.parent / ".claude-plugin").mkdir()
                (deployed.parent / ".claude-plugin" / "plugin.json").write_text(manifest, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-B", str(script)],
                capture_output=True,
                env={**os.environ, "PYTHONIOENCODING": "cp1252"},
                check=False,
            )
            with self.subTest(manifest=manifest):
                self.assertEqual(1, result.returncode)
                self.assertEqual(b"", result.stderr)
                lines = result.stdout.decode("utf-8").splitlines()
                self.assertEqual(1, len(lines))
                self.assertTrue(
                    lines[0].startswith(
                        f"FAILED MissingSibling: skill shared-dep has no scripts under {deployed.resolve()}; "
                    ),
                    lines[0],
                )


class PluginNameTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.plugin = Path(temporary.name) / "a plugin" / "1.0.0"
        (self.plugin / "skills" / "ejryan89-skill-core" / "scripts").mkdir(parents=True)
        patch = mock.patch.object(skill_roots, "SKILLS_ROOT", self.plugin / "skills")
        patch.start()
        self.addCleanup(patch.stop)

    def write_manifest(self, text: str) -> None:
        (self.plugin / ".claude-plugin").mkdir(exist_ok=True)
        (self.plugin / ".claude-plugin" / "plugin.json").write_text(text, encoding="utf-8")

    def test_this_checkout_and_a_skills_directory_without_a_manifest_beside_it_are_no_plugin(self) -> None:
        self.assertIsNone(plugin_name())
        with mock.patch.object(skill_roots, "SKILLS_ROOT", Path(__file__).resolve().parents[2]):
            self.assertIsNone(plugin_name())

    def test_a_plugin_is_named_by_the_manifest_beside_its_skills_directory(self) -> None:
        self.write_manifest('{"name": "a-suite", "version": "1.0.0"}')
        self.assertEqual("a-suite", plugin_name())

    def test_a_manifest_that_names_no_plugin_raises(self) -> None:
        for text in ('{"version": "1.0.0"}', '{"name": ""}', '{"name": 3}', '["a-suite"]'):
            self.write_manifest(text)
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "names no plugin"):
                plugin_name()

    def test_a_manifest_that_cannot_be_read_or_parsed_raises_value_error(self) -> None:
        for text, reason in (("{not json", "is not JSON"), ("", "is not JSON")):
            self.write_manifest(text)
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, reason):
                plugin_name()
        (self.plugin / ".claude-plugin" / "plugin.json").write_bytes(b"\xff\xfe")
        with self.assertRaisesRegex(ValueError, "is not JSON"):
            plugin_name()
        with (
            mock.patch("pathlib.Path.read_bytes", side_effect=PermissionError(13, "Permission denied")),
            self.assertRaisesRegex(ValueError, "cannot be read: Permission denied"),
        ):
            plugin_name()

    def test_a_directory_in_the_manifest_place_raises_value_error_never_reads_as_no_plugin(self) -> None:
        (self.plugin / ".claude-plugin" / "plugin.json").mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "cannot be read: not a file"):
            plugin_name()

    def test_an_absent_sibling_beside_a_manifest_that_cannot_be_known_still_names_the_sibling(self) -> None:
        unreadable = mock.patch("pathlib.Path.read_bytes", side_effect=PermissionError(13, "Permission denied"))
        for text, reading, reason in (
            ("{not json", contextlib.nullcontext(), "is not JSON"),
            ('{"name": ""}', contextlib.nullcontext(), "names no plugin"),
            ('{"name": "a-suite"}', unreadable, "cannot be read"),
        ):
            self.write_manifest(text)
            with (
                self.subTest(reason=reason),
                reading,
                contextlib.redirect_stdout(io.StringIO()) as printed,
                self.assertRaises(MissingSibling) as caught,
            ):
                sibling_scripts("shared-dep")
            self.assertEqual(f"FAILED MissingSibling: {caught.exception}\n", printed.getvalue())
            self.assertEqual("shared-dep", caught.exception.name)
            self.assertIn("skill shared-dep has no scripts under", str(caught.exception))
            self.assertIn("; reinstall the plugin: ", str(caught.exception))
            self.assertIn(reason, str(caught.exception))

    def test_an_absent_sibling_in_a_plugin_asks_for_the_plugin_again_not_a_deployment(self) -> None:
        self.write_manifest('{"name": "a-suite"}')
        with contextlib.redirect_stdout(io.StringIO()) as printed, self.assertRaises(MissingSibling) as caught:
            sibling_scripts("shared-dep")
        self.assertEqual(f"FAILED MissingSibling: {caught.exception}\n", printed.getvalue())
        self.assertIn("; update or reinstall the plugin a-suite", str(caught.exception))
        self.assertNotIn("deploy", str(caught.exception))


class SkillsDirectoryHoldingTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "a home"
        self.source = self.root / "source tree" / "skills"
        patches = (
            mock.patch("pathlib.Path.home", return_value=self.home),
            mock.patch.object(skill_roots, "SKILLS_ROOT", self.source),
        )
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_path_inside_any_skills_directory_names_that_directory(self) -> None:
        for root in (self.home / ".claude" / "skills", self.home / ".agents" / "skills", self.source):
            for path in (root, root / "some-skill" / "out file.json"):
                with self.subTest(path=path):
                    self.assertEqual(root, skills_directory_holding(path))

    def test_parent_parts_are_resolved_first(self) -> None:
        inside = self.source / "some-skill"
        inside.mkdir(parents=True)
        self.assertEqual(self.source, skills_directory_holding(inside / ".." / "other" / "x"))
        self.assertIsNone(skills_directory_holding(inside / ".." / ".." / "beside skills"))

    def test_a_spelling_a_file_system_merges_with_a_skills_directory_s_names_it(self) -> None:
        # The long s, U+017F, which APFS opens as `s`, so `.claude/<long s>kills` is the real `.claude/skills` there.
        long_s = "\N{LATIN SMALL LETTER LONG S}"
        for root in (self.home / ".claude" / "skills", self.home / ".agents" / "skills", self.source):
            for name in (f"{long_s}kills", "SKILLS"):
                path = root.parent / name / "review-prs" / "config.json"
                with self.subTest(path=path):
                    self.assertEqual(root, skills_directory_holding(path))

    def test_a_path_outside_every_skills_directory_is_none(self) -> None:
        for path in (self.root / "elsewhere" / "out.json", self.home / ".claude" / "skills-old" / "x", self.home):
            with self.subTest(path=path):
                self.assertIsNone(skills_directory_holding(path))

    @unittest.skipIf(sys.platform == "win32", "a link loop, which test_path_containment reads there for every caller")
    def test_a_symbolic_link_loop_is_compared_as_written_on_every_python_version(self) -> None:
        # Python 3.12's Path.resolve raises RuntimeError for a loop, which no caller's handler of OSError caught, so
        # the run ended FAILED RuntimeError rather than in the caller's own refusal of the path.
        inside = self.source / "some-skill"
        inside.mkdir(parents=True)
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        outside, held = elsewhere / "loop", inside / "loop"
        for loop in (outside, held):
            loop.symlink_to(loop)
        for version, resolving in (("this Python", contextlib.nullcontext), ("Python 3.12", resolving_as_python_312)):
            with self.subTest(version), resolving():
                self.assertIsNone(skills_directory_holding(outside))
                self.assertIsNone(skills_directory_holding(outside / "out.json"))
                self.assertEqual(self.source, skills_directory_holding(held))

    @unittest.skipUnless(sys.platform == "win32", "only Windows spells a path with an extended-length prefix")
    def test_an_extended_length_spelling_of_a_path_or_a_root_is_found_alike(self) -> None:
        self.source.mkdir(parents=True)
        for root in (self.home / ".claude" / "skills", self.home / ".agents" / "skills", self.source):
            path = root / "some-skill" / "out file.json"
            with self.subTest(path=path):
                self.assertEqual(root, skills_directory_holding(extended(path)))
                self.assertEqual(root, skills_directory_holding(path))
        with mock.patch.object(skill_roots, "SKILLS_ROOT", extended(self.source)):
            self.assertEqual(extended(self.source), skills_directory_holding(self.source / "some-skill" / "x"))
            self.assertIsNone(skills_directory_holding(self.root / "elsewhere" / "x"))
        self.assertIsNone(skills_directory_holding(extended(self.root / "elsewhere" / "out.json")))
        self.assertIsNone(skills_directory_holding(extended(self.home / ".claude" / "skills-old" / "x")))


def extended(path: Path) -> Path:
    """`path`, resolved, written with Windows' extended-length prefix."""
    return Path("\\\\?\\" + str(path.resolve()))
