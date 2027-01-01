from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import override
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "skills" / "ejryan89-skill-core" / "scripts"))

import conditions


class GlobTests(unittest.TestCase):
    def test_a_glob_matches_a_whole_path_by_segment_ignoring_case_as_a_lazy_snapshot_matches_reads(self) -> None:
        cases = {
            "*.md": {"CLAUDE.md": True, "readme.MD": True, "docs/guide.md": False},
            "docs/**/*.md": {"docs/guide.md": True, "docs/a/b/guide.md": True, "docs.md": False, "tools/x.md": False},
            ".claude/skills/*/SKILL.md": {
                ".claude/skills/demo/SKILL.md": True,
                ".claude/skills/demo/nested/SKILL.md": False,
                ".claude/skills/SKILL.md": False,
            },
            "skills/?/[ab].md": {"skills/x/a.md": True, "skills/xy/a.md": False, "skills/x/c.md": False},
            # A `**` resumes where the segments before it stopped, so they are never matched twice.
            "*/**/*.md": {"docs/guide.md": True, "docs/a/guide.md": True, "guide.md": False},
        }
        for pattern, paths in cases.items():
            matches = conditions.glob_matcher(pattern)
            for path, expected in paths.items():
                with self.subTest(pattern=pattern, path=path):
                    self.assertEqual(expected, matches(path))


class FailureTests(unittest.TestCase):
    def test_a_failure_prints_its_failed_line_and_exits_2_since_1_closes_the_route(self) -> None:
        def broken() -> int:
            raise LookupError("no diff")

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(2, conditions.run_condition(broken))
            self.assertEqual(1, conditions.run_condition(lambda: 1))
        self.assertEqual("FAILED LookupError: no diff\n", output.getvalue())

    def test_the_unset_variables_line_names_each_variable_a_review_did_not_set(self) -> None:
        both = {"CODE_REVIEW_DIFF_FILE": "diff.txt", "CODE_REVIEW_CONDITION_OUTPUT": "out.txt"}
        with mock.patch.dict(os.environ, both, clear=True):
            self.assertIsNone(conditions.unset_variables_line())
        with mock.patch.dict(os.environ, {"CODE_REVIEW_DIFF_FILE": "diff.txt"}, clear=True):
            self.assertEqual(
                "FAILED CODE_REVIEW_CONDITION_OUTPUT not set; a review sets them for a condition",
                conditions.unset_variables_line(),
            )
        with mock.patch.dict(os.environ, {"CODE_REVIEW_DIFF_FILE": ""}, clear=True):
            self.assertEqual(
                "FAILED CODE_REVIEW_DIFF_FILE and CODE_REVIEW_CONDITION_OUTPUT not set; a review sets them for a "
                "condition",
                conditions.unset_variables_line(),
            )


class ReadFilesTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "snapshot"
        self.root.mkdir()

    def test_a_file_any_of_whose_paths_could_land_outside_the_snapshot_is_refused_once(self) -> None:
        sections = [
            'diff --git a/x b/x\n--- a/x\n+++ "b/tools\\\\..\\\\..\\\\outside.py"\n@@ -1 +1 @@\n-a\n+b\n',
            'diff --git a/x b/x\n--- a/x\n+++ "b/tools\\\\..\\\\..\\\\outside.py"\n@@ -1 +1 @@\n-a\n+b\n',
            "diff --git a/x b/x\nrename from ../outside.py\nrename to tools/inside.py\n",
            "diff --git a/x b/x\n--- a/C:/outside.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-a\n",
            "diff --git a/x b/x\n--- /dev/null\n+++ b//outside.py\n@@ -0,0 +1 @@\n+a\n",
            "diff --git a/x b/x\n--- a/kept.py\n+++ b/kept.py\n@@ -1 +1 @@\n-a\n+b\n",
        ]
        files, refused = conditions.read_files("".join(sections), self.root)
        self.assertEqual(["tools\\..\\..\\outside.py", "../outside.py", "C:/outside.py", "/outside.py"], refused)
        self.assertEqual(["kept.py"], [file.path for file in files])

    def test_a_held_code_file_s_head_is_where_the_snapshot_holds_it_and_every_other_file_s_its_own_path(self) -> None:
        held = "source-snapshot-text/dot-claude/skills/demo/scripts/tool.py"
        (self.root / "source-snapshot.json").write_text(
            '{"excluded_paths": {}, "held": {".claude/skills/demo/scripts/tool.py": "' + held + '"}}',
            encoding="utf-8",
        )
        diff = "".join(
            f"diff --git a/{name} b/{name}\n--- a/{name}\n+++ b/{name}\n@@ -1 +1 @@\n-a\n+b\n"
            for name in (".claude/skills/demo/scripts/tool.py", "tools/kept.py")
        )
        files, refused = conditions.read_files(diff, self.root)
        self.assertEqual([], refused)
        root = self.root.resolve()
        self.assertEqual(
            [
                (".claude/skills/demo/scripts/tool.py", root.joinpath(*held.split("/"))),
                ("tools/kept.py", root / "tools" / "kept.py"),
            ],
            [(file.path, file.head) for file in files],
        )

    def test_a_diff_naming_no_file_reads_no_manifest(self) -> None:
        (self.root / "source-snapshot.json").write_text('{"held": []}', encoding="utf-8")
        self.assertEqual(([], []), conditions.read_files("", self.root))


class LeftOutTests(unittest.TestCase):
    """The line naming each file whose patch GitHub left out sends the reviewer only to a file the snapshot holds."""

    NOTE = "GitHub gives no patch for this file's changed lines\n"

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "snapshot"
        self.root.mkdir()

    def lines(self, diff: str) -> list[str]:
        files, _ = conditions.read_files(diff, self.root)
        return conditions.left_out_lines(files, self.root, "no line it adds was read")

    def write(self, path: str, text: str) -> None:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def test_each_file_is_named_with_where_to_read_it_or_why_no_line_of_it_can_be_read(self) -> None:
        place = "source-snapshot-text/dot-claude/skills/demo/scripts/tool.py"
        excluded = {"docs/big.md": "file-size-limit", ".claude/settings.json": "agent-instruction"}
        held = {".claude/skills/demo/scripts/tool.py": place}
        self.write("source-snapshot.json", json.dumps({"excluded_paths": excluded, "held": held}))
        for path in ("tools/kept.py", "tools/new.py", "docs/big.md", place):  # big.md as another spelling's file
            self.write(path, "x\n")
        (self.root / "vendor").mkdir()
        named = "GitHub gives no patch for it, so no line it adds was read; "
        unread = ", so no line of it can be read"
        for header, line in (
            ("a/tools/kept.py b/tools/kept.py\n", f'"tools/kept.py": {named}read it under SOURCE_ROOT'),
            (
                "a/tools/old.py b/tools/new.py\nrename from tools/old.py\nrename to tools/new.py\n",
                f'"tools/new.py": {named}read it under SOURCE_ROOT',
            ),
            (
                "a/.claude/skills/demo/scripts/tool.py b/.claude/skills/demo/scripts/tool.py\n",
                f'".claude/skills/demo/scripts/tool.py": {named}read it under SOURCE_ROOT at "{place}"',
            ),
            (
                "a/docs/big.md b/docs/big.md\n",
                f'"docs/big.md": {named}the snapshot leaves it out (file-size-limit){unread}',
            ),
            (
                "a/tools/lost.py b/tools/lost.py\n",
                f'"tools/lost.py": {named}the snapshot\'s file is missing{unread}',
            ),
            ("a/vendor b/vendor\n", f'"vendor": {named}the snapshot\'s file is not a file{unread}'),
            (
                "a/tools/gone.py b/tools/gone.py\ndeleted file mode 100644\n",
                f'"tools/gone.py": {named}the change deletes it{unread}',
            ),
        ):
            with self.subTest(header=header):
                self.assertEqual([f"PATCH_LEFT_OUT {line}"], self.lines(f"diff --git {header}{self.NOTE}"))

    def test_a_file_whose_patch_is_there_gets_no_line_and_none_reads_no_manifest(self) -> None:
        self.write("tools/kept.py", "x\n")
        files, _ = conditions.read_files("diff --git a/tools/kept.py b/tools/kept.py\nold mode 1\n", self.root)
        self.write("source-snapshot.json", "{not json")
        self.assertEqual([], conditions.left_out_lines(files, self.root, "nothing"))


class SnapshotExclusionTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.manifest = self.root / "source-snapshot.json"

    def test_the_exclusions_are_the_ones_the_snapshot_s_manifest_records(self) -> None:
        self.manifest.write_bytes(
            b'{"excluded_paths": {".claude/x.py": "agent-instruction", "big.py": "file-size-limit"}}'
        )
        self.assertEqual(
            {".claude/x.py": "agent-instruction", "big.py": "file-size-limit"},
            conditions.snapshot_exclusions(self.root),
        )

    def test_a_snapshot_with_no_manifest_records_no_exclusion(self) -> None:
        self.assertEqual({}, conditions.snapshot_exclusions(self.root))

    def test_a_manifest_it_cannot_read_raises_missing_evidence_rather_than_excluding_nothing(self) -> None:
        unreadable = "the snapshot's source-snapshot.json cannot be read: "
        unmapped = "the snapshot's source-snapshot.json records no excluded_paths mapping paths to reasons"
        for content, message in (
            (b"not json", unreadable),
            (b"\xff", unreadable),
            (b'{"excluded_paths": {"a": "configured"}, "excluded_paths": {}}', unreadable),
            (b"[]", unmapped),
            (b"{}", unmapped),
            (b'{"excluded_paths": []}', unmapped),
            (b'{"excluded_paths": {"a": 1}}', unmapped),
        ):
            with self.subTest(content=content):
                self.manifest.write_bytes(content)
                with self.assertRaises(conditions.MissingEvidence) as raised:
                    conditions.snapshot_exclusions(self.root)
                self.assertTrue(str(raised.exception).startswith(message), str(raised.exception))
                self.assertEqual(message == unmapped, str(raised.exception) == unmapped)
        self.manifest.unlink()
        self.manifest.mkdir()
        with self.assertRaises(conditions.MissingEvidence) as raised:
            conditions.snapshot_exclusions(self.root)
        self.assertTrue(str(raised.exception).startswith(unreadable), str(raised.exception))


class SnapshotHeldTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.manifest = self.root / "source-snapshot.json"

    def test_each_held_code_file_is_at_the_path_its_manifest_records(self) -> None:
        self.manifest.write_bytes(
            b'{"excluded_paths": {}, "held": {".claude/x.py": "source-snapshot-text/dot-claude/x.py"}}'
        )
        self.assertEqual(
            {".claude/x.py": self.root.resolve() / "source-snapshot-text" / "dot-claude" / "x.py"},
            conditions.snapshot_held(self.root),
        )

    def test_a_snapshot_with_no_manifest_or_none_recorded_holds_nothing_elsewhere(self) -> None:
        self.assertEqual({}, conditions.snapshot_held(self.root))
        self.manifest.write_bytes(b'{"excluded_paths": {}}')
        self.assertEqual({}, conditions.snapshot_held(self.root))

    def test_a_held_record_it_cannot_trust_raises_missing_evidence_rather_than_reading_elsewhere(self) -> None:
        unreadable = "the snapshot's source-snapshot.json cannot be read: "
        unmapped = "the snapshot's source-snapshot.json records no held mapping paths to paths"
        outside = 'the snapshot\'s source-snapshot.json holds ".claude/../../x.py" at a path that could name a file'
        forged = "the snapshot's source-snapshot.json holds {} at {}, not the path the snapshot holds it at"
        for content, message in (
            (b"not json", unreadable),
            (b'{"held": []}', unmapped),
            (b'{"held": "x"}', unmapped),
            (b'{"held": {".claude/x.py": 1}}', unmapped),
            (b'{"held": {".claude/../../x.py": "source-snapshot-text/dot-claude/../../x.py"}}', outside),
            (b'{"held": {".claude/x.py": "../outside.py"}}', forged.format('".claude/x.py"', '"../outside.py"')),
            (b'{"held": {".claude/x.py": "/outside.py"}}', forged.format('".claude/x.py"', '"/outside.py"')),
            (
                b'{"held": {".claude/skills/x/scripts/a.py": "src/innocent.py"}}',
                forged.format('".claude/skills/x/scripts/a.py"', '"src/innocent.py"'),
            ),
            (
                b'{"held": {".claude/x.py": "source-snapshot-text/dot-claude/y.py"}}',
                forged.format('".claude/x.py"', '"source-snapshot-text/dot-claude/y.py"'),
            ),
            (
                b'{"held": {".claude/x.py": "source-snapshot-text/dot-Claude/x.py"}}',
                forged.format('".claude/x.py"', '"source-snapshot-text/dot-Claude/x.py"'),
            ),
            (
                b'{"held": {"src/x.py": "source-snapshot-text/src/x.py"}}',
                forged.format('"src/x.py"', '"source-snapshot-text/src/x.py"'),
            ),
            (
                b'{"held": {".claude/x.md": "source-snapshot-text/dot-claude/x.md"}}',
                forged.format('".claude/x.md"', '"source-snapshot-text/dot-claude/x.md"'),
            ),
            (
                b'{"held": {".claude/CLAUDE.md/x.py": "source-snapshot-text/dot-claude/CLAUDE.md/x.py"}}',
                forged.format('".claude/CLAUDE.md/x.py"', '"source-snapshot-text/dot-claude/CLAUDE.md/x.py"'),
            ),
        ):
            with self.subTest(content=content):
                self.manifest.write_bytes(content)
                with self.assertRaises(conditions.MissingEvidence) as raised:
                    conditions.snapshot_held(self.root)
                self.assertTrue(str(raised.exception).startswith(message), str(raised.exception))


class RequireSnapshotTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def refusal(self, root: Path) -> str:
        with self.assertRaises(conditions.MissingEvidence) as raised:
            conditions.require_snapshot(root)
        return str(raised.exception)

    def test_each_cause_is_named_and_only_a_snapshot_with_nothing_there_is_missing(self) -> None:
        conditions.require_snapshot(self.root)
        absent, file = self.root / "absent", self.root / "file"
        file.write_bytes(b"")
        self.assertEqual(f'the snapshot "{absent.as_posix()}" is missing', self.refusal(absent))
        self.assertEqual(f'the snapshot "{file.as_posix()}" is not a folder', self.refusal(file))
        real_stat = Path.stat

        def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            if path == self.root:
                raise PermissionError(13, "denied")
            return real_stat(path, follow_symlinks=follow_symlinks)

        with mock.patch.object(Path, "stat", stat):
            message = self.refusal(self.root)
        self.assertEqual(f'the snapshot "{self.root.as_posix()}" cannot be examined: denied', message)


@pytest.mark.parametrize(
    "path",
    [
        "tests/test_a.py",
        "tests/deployer/test-b.sh",
        "skills/x/scripts/c_test.ps1",
        "skills/x/scripts/d-test.py",
        "skills/x/scripts/e.test.sh",
        "tests/TEST_F.PY",
    ],
)
def test_a_suite_is_named_as_validation_names_one_ignoring_case(path: str) -> None:
    assert conditions.is_suite(path)


@pytest.mark.parametrize(
    "path", ["tests/harness.py", "tests/test_a.txt", "tests/contest.py", "tests/a.tests.py", "test_a.js"]
)
def test_a_file_named_otherwise_is_not_a_suite(path: str) -> None:
    assert not conditions.is_suite(path)
