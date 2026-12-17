"""review_input.py, review-prs' skill-audit condition: each skill folder a pull request changes, measured held to the
source snapshot, written as the measurements on the lines the change adds.

The measurement itself is skill_inventory's and test_review_confinement.py holds it to the snapshot; these tests hold
what the input does around it: which folders it measures, which lines each word keeps, the file's bound, the exit it
gives, and that a run starts no process and reads nothing outside the snapshot.
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import redirect_stdout
from pathlib import Path
from typing import override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import review_input
import review_specialists
import skill_inventory
from test_review_confinement import process_spy, read_spy

# The condition protocol's variables and the file bound, as ejryan89-code-review-core names them, each pinned to its
# literal so a change on either side fails here.
DIFF_VARIABLE = "CODE_REVIEW_DIFF_FILE"
OUTPUT_VARIABLE = "CODE_REVIEW_CONDITION_OUTPUT"
FILE_BYTES = 32 * 1024
# The longest `CLOSED <reason>` line core takes as a stated close, with its line end.
CLOSED_BYTES = 4 * 1024

RUNTIMES = ("claude-code", "codex", "copilot-cli")
DEMO = """---
name: demo
description: Demonstrate a skill. Use it when asked for a demo.
allowed-tools: ["Bash"]
---

# Demo

Run:

```bash
echo "$HOME"
```
"""
CLEAN = """---
name: clean
description: Tidy a folder. Use it when asked to tidy.
---

# Clean

Say what is untidy.
"""


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def added_file(path: str, text: str) -> str:
    """A unified diff that adds the file `path` holding `text`."""
    lines = text.splitlines()
    body = "".join(f"+{line}\n" for line in lines)
    header = f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n"
    return f"{header}@@ -0,0 +1,{len(lines)} @@\n{body}"


def changed_file(path: str, text: str, added: set[int]) -> str:
    """A unified diff of `path`, now holding `text`, that adds the lines numbered in `added` and keeps the rest."""
    lines = text.splitlines()
    body = "".join(f"{'+' if number in added else ' '}{line}\n" for number, line in enumerate(lines, 1))
    old = len(lines) - len(added)
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1,{old} +1,{len(lines)} @@\n{body}"


class SnapshotCase(unittest.TestCase):
    """A throwaway source snapshot with its manifest, a diff, and the file the condition writes."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.top = Path(temporary.name).resolve()
        self.root = self.top / "source"
        self.output = self.top / "conditions" / "skill-audit.condition.txt"
        self.output.parent.mkdir()
        self.manifest()

    def manifest(self, excluded: dict[str, str] | None = None, fetchable: tuple[str, ...] = ()) -> None:
        write(
            self.root / "source-snapshot.json",
            json.dumps(
                {
                    "schema_version": 1,
                    "repository": "octo/product",
                    "source_commit": "a" * 40,
                    "source_hashes": {},
                    "excluded_paths": excluded or {},
                    "fetchable": dict.fromkeys(fetchable, "c" * 40),
                }
            ),
        )

    def skill(self, name: str, text: str, folder: str = "skills") -> str:
        write(
            self.root / "deploy-meta" / f"{name}.json", json.dumps({"runtime_support": dict.fromkeys(RUNTIMES, "full")})
        )
        write(self.root / folder / name / "SKILL.md", text)
        return f"{folder}/{name}/SKILL.md"

    def run_input(self, diff: str, clock: Iterator[float] | None = None) -> tuple[int, str, str]:
        """The exit status, what the condition wrote, or "" for no file, and its stdout."""
        stdout = io.StringIO()
        ticks = clock if clock is not None else iter(lambda: 0.0, None)
        with redirect_stdout(stdout):
            code = review_input.run(self.root, diff, self.output, clock=lambda: next(ticks))
        written = self.output.read_text(encoding="utf-8") if self.output.exists() else ""
        return code, written, stdout.getvalue()


class ProtocolTests(unittest.TestCase):
    def test_the_protocol_names_are_core_s(self) -> None:
        self.assertEqual(DIFF_VARIABLE, review_specialists.CONDITION_DIFF_VARIABLE)
        self.assertEqual(OUTPUT_VARIABLE, review_specialists.CONDITION_OUTPUT_VARIABLE)
        self.assertEqual(FILE_BYTES, review_specialists.CONDITION_FILE_BYTES)
        self.assertEqual(FILE_BYTES, review_input.OUTPUT_BYTES)
        self.assertEqual(DIFF_VARIABLE, review_input.CONDITION_DIFF_VARIABLE)
        self.assertEqual(OUTPUT_VARIABLE, review_input.CONDITION_OUTPUT_VARIABLE)
        self.assertEqual(CLOSED_BYTES, review_input.CLOSED_LINE_BYTES)
        self.assertEqual(80, review_input.TIME_BUDGET_SECONDS)


class AnchorTests(unittest.TestCase):
    """Each word's anchor form, read by its known fields, against the lines a change adds."""

    FOLDER = "skills/demo"
    MAIN = "skills/demo/SKILL.md"
    DOC = "skills/demo/references/guide.md"
    SCRIPT = "skills/demo/scripts/run.py"
    METADATA = "deploy-meta/demo.json"

    def change(self, added: dict[str, set[int]]) -> review_input.Change:
        return review_input.Change(self.FOLDER, {path: frozenset(lines) for path, lines in added.items()}, range(1, 5))

    def kept(self, added: dict[str, set[int]], line: str) -> list[str]:
        return review_input.kept(self.change(added), [line])

    # Each word and a line it prints, its anchor added, then the same change with that anchor unchanged.
    ANCHORED = (
        ("CUE", f"CUE {MAIN} 7 generated-code Run `python -c` here", {MAIN: {7}}, {MAIN: {6}}),
        ("UNPRINTED", f"UNPRINTED {MAIN} 9 DONE", {MAIN: {9}}, {MAIN: {8}}),
        ("EXIT_MISMATCH", f"EXIT_MISMATCH {MAIN} 9 3", {MAIN: {9}}, {SCRIPT: {9}}),
        ("EXIT_UNREAD", f"EXIT_UNREAD {MAIN} 9 3", {MAIN: {9}}, {MAIN: {10}}),
        ("SCRIPT_MISSING", f"SCRIPT_MISSING {MAIN} 9 scripts/gone.py", {MAIN: {9}}, {MAIN: {1}}),
        ("SCRIPT_UNREAD", f"SCRIPT_UNREAD {MAIN} 9 scripts/big.py too large", {MAIN: {9}}, {MAIN: {2}}),
        ("BASH_UNREADABLE", f"BASH_UNREADABLE {MAIN} 9 an unterminated quote", {MAIN: {9}}, {MAIN: {3}}),
        ("AGENT_UNDEFINED", f"AGENT_UNDEFINED {MAIN} 9 helper", {MAIN: {9}}, {DOC: {9}}),
        ("AGENT_UNDECLARED", f"AGENT_UNDECLARED {MAIN} 9 helper", {MAIN: {9}}, {MAIN: {11}}),
        ("UNGUARDED_SUBAGENT", f"UNGUARDED_SUBAGENT {MAIN} 9 helper", {MAIN: {9}}, {MAIN: {12}}),
        ("RUNTIME_PROMPT", f"RUNTIME_PROMPT {MAIN} 9 scripts/run.py", {MAIN: {9}}, {MAIN: {13}}),
        ("RUNTIME_PROMPT_UNSAMPLED", f"RUNTIME_PROMPT_UNSAMPLED {MAIN} 9 no sample", {MAIN: {9}}, {MAIN: {14}}),
        ("SUBAGENT_MODEL", f"SUBAGENT_MODEL {MAIN} 9 printed MODEL", {MAIN: {9}}, {MAIN: {15}}),
        ("SUBAGENT_EFFORT", f"SUBAGENT_EFFORT {MAIN} 9 printed EFFORT", {MAIN: {9}}, {MAIN: {16}}),
        ("PINNED_SUBAGENT", f"PINNED_SUBAGENT {MAIN} 9 model opus", {MAIN: {9}}, {MAIN: {17}}),
        ("UNEXPLAINED", f"UNEXPLAINED {SCRIPT} 4 DONE", {SCRIPT: {4}}, {SCRIPT: {5}}),
        ("UNREAD_EXIT", f"UNREAD_EXIT {SCRIPT} 4 sys.exit(code)", {SCRIPT: {4}}, {MAIN: {4}}),
        # Skill-relative `<path>:<line>`, as the inventory names the files it reads.
        ("NESTED_REFERENCE", "NESTED_REFERENCE references/guide.md:3 more.md", {DOC: {3}}, {DOC: {4}}),
        ("DUPLICATE_BLOCK", "DUPLICATE_BLOCK SKILL.md:12 references/guide.md:3", {MAIN: {12}}, {DOC: {3}}),
        ("INLINED_HELPER", "INLINED_HELPER SKILL.md:12 scripts/run.py", {MAIN: {12}}, {SCRIPT: {12}}),
        ("OUTSIDE_READ", "OUTSIDE_READ SKILL.md:12 40 10 ../../docs/x.md", {MAIN: {12}}, {MAIN: {13}}),
        ("OUTSIDE_MISSING", "OUTSIDE_MISSING SKILL.md:12 ../../docs/x.md", {MAIN: {12}}, {MAIN: {11}}),
        ("OUTSIDE_UNREAD", "OUTSIDE_UNREAD SKILL.md:12 ../../docs/x.md not fetched", {MAIN: {12}}, {MAIN: {2}}),
        # A line of the skill's SKILL.md, named by its number alone.
        ("EXPANDS", 'EXPANDS 12 echo "$HOME"', {MAIN: {12}}, {MAIN: {11}}),
        ("UNGRANTED", "UNGRANTED Bash 12 python scripts/run.py", {MAIN: {12}}, {DOC: {12}}),
        ("GRANTED_REPOSITORY_CODE", "GRANTED_REPOSITORY_CODE Bash 12 python x.py", {MAIN: {12}}, {MAIN: {3}}),
        ("MISSING_ALLOWED", "MISSING_ALLOWED Read 12", {MAIN: {12}}, {MAIN: {13}}),
        # The frontmatter, lines 1 to 4 of the change's SKILL.md.
        ("UNSCOPED_ALLOWED", "UNSCOPED_ALLOWED Bash", {MAIN: {3}}, {MAIN: {5}}),
        ("UNPAIRED_ALLOWED", "UNPAIRED_ALLOWED Bash(python x.py *)", {MAIN: {4}}, {MAIN: {6}}),
        ("SIBLING_FOLDER_ALLOWED", "SIBLING_FOLDER_ALLOWED Bash(python ../x/*)", {MAIN: {1}}, {MAIN: {7}}),
        ("OPEN_PATH_ALLOWED", "OPEN_PATH_ALLOWED Bash(python x.py*)", {MAIN: {2}}, {MAIN: {8}}),
        ("NO_SCRIPT_ALLOWED", "NO_SCRIPT_ALLOWED Bash(python3 *)", {MAIN: {3}}, {DOC: {3}}),
        ("IDLE_ALLOWED", "IDLE_ALLOWED Bash(make *)", {MAIN: {3}}, {MAIN: {9}}),
        ("UNUSED_ALLOWED", "UNUSED_ALLOWED Write", {MAIN: {3}}, {MAIN: {10}}),
        ("HIDDEN_ALLOWED", "HIDDEN_ALLOWED", {MAIN: {3}}, {MAIN: {10}}),
        ("INTERNAL_LISTED", "INTERNAL_LISTED", {MAIN: {3}}, {MAIN: {10}}),
        ("DESCRIPTION", "DESCRIPTION 452 113", {MAIN: {3}}, {MAIN: {10}}),
        ("DESCRIPTION_LEAD", "DESCRIPTION_LEAD Demonstrate a skill.", {MAIN: {3}}, {MAIN: {10}}),
        ("INVOCATION", "INVOCATION model", {MAIN: {3}}, {MAIN: {10}}),
        ("MODEL", "MODEL none", {MAIN: {3}}, {MAIN: {10}}),
        ("NO_TRIGGER_SCENARIO", "NO_TRIGGER_SCENARIO evals/demo/description", {MAIN: {3}}, {MAIN: {10}}),
        # The frontmatter or the skill's metadata.
        ("RUNTIME_OVERCLAIMED", "RUNTIME_OVERCLAIMED codex agent-delegation", {METADATA: {2}}, {MAIN: {10}}),
        # A whole file.
        ("BODY_OVER_500_LINES", "BODY_OVER_500_LINES 512", {MAIN: {300}}, {DOC: {300}}),
        ("DOC_NO_TOC", "DOC_NO_TOC 140 references/guide.md", {DOC: {90}}, {MAIN: {90}}),
    )

    def test_each_word_is_kept_on_its_added_anchor_and_dropped_otherwise(self) -> None:
        for word, line, anchored, elsewhere in self.ANCHORED:
            with self.subTest(word=word):
                self.assertEqual([line], self.kept(anchored, line))
                self.assertEqual([], self.kept(elsewhere, line))

    def test_the_metadata_keeps_an_overclaim_and_so_does_the_frontmatter(self) -> None:
        line = "RUNTIME_OVERCLAIMED codex agent-delegation"
        self.assertEqual([line], self.kept({self.MAIN: {2}}, line))

    def test_every_anchored_word_has_its_case(self) -> None:
        anchored = {word for word, form in review_input.ANCHORS.items() if form in review_input.ANCHORED_FORMS}
        self.assertEqual(sorted(anchored), sorted(word for word, *_ in self.ANCHORED))

    def test_a_context_line_is_kept_only_beside_an_anchored_one(self) -> None:
        context = ["ALLOWED Bash", "NO_ALLOWED_TOOLS", "USED Read 9", "RUNTIME codex full needs=none"]
        cue = f"CUE {self.MAIN} 7 generated-code Run it"
        self.assertEqual([cue, *context], review_input.kept(self.change({self.MAIN: {7}}), [*context, cue]))
        self.assertEqual([], review_input.kept(self.change({self.MAIN: {8}}), [*context, cue]))

    def test_a_file_line_is_dropped_always(self) -> None:
        cue = f"CUE {self.MAIN} 7 generated-code Run it"
        lines = ["FILE main SKILL.md 400 100", cue]
        self.assertEqual([cue], review_input.kept(self.change({self.MAIN: {7}}), lines))

    def test_a_path_holding_a_space_or_a_colon_is_matched_whole(self) -> None:
        spaced = "skills/demo/my notes.md"
        colon = "skills/demo/a:b.md"
        change = self.change({spaced: {3}, colon: {4}})
        lines = [
            f"CUE {spaced} 3 generated-code a path with a space 9 in it",
            f"CUE {spaced} 4 generated-code not added",
            "NESTED_REFERENCE a:b.md:4 c.md",
            "NESTED_REFERENCE a:b.md:5 c.md",
        ]
        self.assertEqual([lines[0], lines[2]], review_input.kept(change, lines))

    def test_free_text_never_shifts_an_anchor(self) -> None:
        # The free text names an added line of another file; the anchor is the line's own.
        line = f"CUE {self.MAIN} 8 generated-code see {self.DOC} 3"
        self.assertEqual([], self.kept({self.DOC: {3}}, line))

    def test_a_word_no_form_names_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "NOT_A_WORD"):
            self.kept({self.MAIN: {1}}, "NOT_A_WORD x")


class DriftTests(unittest.TestCase):
    def test_every_word_the_inventory_prints_has_an_anchor_form(self) -> None:
        source = Path(skill_inventory.__file__).read_text(encoding="utf-8")
        printed = set(skill_inventory.python_facts(source).lines)
        words = printed | skill_inventory.CHECK_LINES | {"CUE"}
        self.assertEqual([], sorted(words - set(review_input.ANCHORS)))
        self.assertEqual([], sorted(set(review_input.ANCHORS) - words))

    def test_each_form_is_one_the_filter_reads(self) -> None:
        self.assertLessEqual(set(review_input.ANCHORS.values()), set(review_input.FORMS))


class FolderTests(SnapshotCase):
    def test_a_changed_path_is_in_the_deepest_skill_folder_the_snapshot_holds(self) -> None:
        self.skill("demo", CLEAN)
        write(self.root / "plugins" / "p" / "skills" / "n" / "SKILL.md", CLEAN)
        write(self.root / "skills" / "demo" / "scripts" / "run.py", "print('x')\n")
        diff = (
            changed_file("skills/demo/scripts/run.py", "print('x')\n", {1})
            + changed_file("plugins/p/skills/n/SKILL.md", CLEAN, {7})
            + changed_file("docs/readme.md", "x\n", {1})
            + changed_file("skills/gone/scripts/x.py", "x\n", {1})
        )
        code, written, _ = self.run_input(diff)
        self.assertEqual(1, code)
        self.assertEqual("CLOSED no measured line lies on an added line of a changed skill\n", written)
        targets = review_input.changed_folders(review_input.read_diff(diff, self.root), self.root)
        self.assertEqual(
            [("skills/demo", "changed", ""), ("plugins/p/skills/n", "changed", "")],
            [(target.folder, target.state, target.unaudited) for target in targets],
        )

    def test_a_skill_whose_main_file_the_change_adds_is_added(self) -> None:
        self.skill("demo", DEMO)
        files = review_input.read_diff(added_file("skills/demo/SKILL.md", DEMO), self.root)
        targets = review_input.changed_folders(files, self.root)
        self.assertEqual([("skills/demo", "added")], [(target.folder, target.state) for target in targets])

    def test_an_agent_folder_skill_is_unaudited_and_closes_the_route(self) -> None:
        diff = added_file(".claude/skills/x/SKILL.md", DEMO)
        code, written, _ = self.run_input(diff)
        self.assertEqual(1, code)
        self.assertEqual(f"CLOSED unaudited: .claude/skills/x {review_input.AGENT_FOLDER}\n", written)

    def test_no_skill_folder_closes_the_route(self) -> None:
        code, written, _ = self.run_input(changed_file("docs/readme.md", "x\n", {1}))
        self.assertEqual((1, "CLOSED no skill folder changed\n"), (code, written))

    def test_a_main_file_the_snapshot_leaves_unread_is_unaudited(self) -> None:
        write(self.root / "skills" / "demo" / "scripts" / "run.py", "print('x')\n")
        self.manifest(excluded={"skills/demo/SKILL.md": "file-size-limit"})
        code, written, _ = self.run_input(changed_file("skills/demo/scripts/run.py", "print('x')\n", {1}))
        self.assertEqual(1, code)
        self.assertEqual("CLOSED unaudited: skills/demo skills/demo/SKILL.md file-size-limit\n", written)


class MeasureTests(SnapshotCase):
    def test_a_skill_s_grant_and_expansion_on_added_lines_open_the_route(self) -> None:
        path = self.skill("demo", DEMO)
        code, written, stdout = self.run_input(added_file(path, DEMO))
        self.assertEqual(0, code)
        lines = written.splitlines()
        self.assertEqual("SKILL skills/demo added", lines[0])
        self.assertIn("UNSCOPED_ALLOWED Bash", lines)
        self.assertIn('EXPANDS 12 echo "$HOME"', lines)
        self.assertIn("ALLOWED Bash", lines)
        self.assertFalse([line for line in lines if line.startswith("FILE ")])
        # Every path is the repository's, never the snapshot's place on this machine.
        self.assertNotIn(self.root.as_posix(), written)
        # Check lines first, then the context, as written.
        self.assertLess(lines.index('EXPANDS 12 echo "$HOME"'), lines.index("ALLOWED Bash"))
        self.assertEqual("SKILLS 1 kept=1 unaudited=0\n", stdout)

    def test_a_cue_is_named_by_its_repository_path(self) -> None:
        text = CLEAN + "\nRun `python -c 'print(1)'` to check.\n"
        path = self.skill("clean", text)
        code, written, _ = self.run_input(changed_file(path, text, {10}))
        self.assertEqual(0, code)
        self.assertIn(f"CUE {path} 10 generated-code", written)

    def test_a_skill_with_nothing_on_its_added_lines_closes_the_route(self) -> None:
        path = self.skill("demo", DEMO)
        code, written, _ = self.run_input(changed_file(path, DEMO, {7}))
        self.assertEqual((1, "CLOSED no measured line lies on an added line of a changed skill\n"), (code, written))

    def test_a_copied_main_file_is_added_and_every_line_of_it_counts(self) -> None:
        self.skill("demo", DEMO)
        copy = DEMO.replace("name: demo", "name: copy")
        self.skill("copy", copy)
        diff = (
            "diff --git a/skills/demo/SKILL.md b/skills/copy/SKILL.md\nsimilarity index 95%\n"
            "copy from skills/demo/SKILL.md\ncopy to skills/copy/SKILL.md\n"
            "--- a/skills/demo/SKILL.md\n+++ b/skills/copy/SKILL.md\n@@ -2 +2 @@\n-name: demo\n+name: copy\n"
        )
        code, written, _ = self.run_input(diff)
        self.assertEqual(0, code)
        lines = written.splitlines()
        self.assertEqual("SKILL skills/copy added", lines[0])
        # Line 12 is no hunk's, but the copy adds the file whole.
        self.assertIn('EXPANDS 12 echo "$HOME"', lines)

    def test_measurement_leaves_out_the_status_line_comparison(self) -> None:
        path = self.skill("demo", DEMO)
        with mock.patch.object(skill_inventory, "scan", wraps=skill_inventory.scan) as scan:
            self.run_input(added_file(path, DEMO))
        scan.assert_called_once_with([self.root / "skills" / "demo"], compare_status=False)

    def test_a_word_no_form_reads_leaves_the_skill_unaudited(self) -> None:
        path = self.skill("demo", DEMO)
        with mock.patch.object(skill_inventory, "scan", return_value=["NEW_WORD skills/demo/SKILL.md 12"]):
            code, written, _ = self.run_input(added_file(path, DEMO))
        self.assertEqual(
            (
                1,
                "CLOSED unaudited: skills/demo anchors: ValueError: skill_inventory printed NEW_WORD, a word "
                "review_input.ANCHORS gives no anchor form\n",
            ),
            (code, written),
        )

    def test_an_unreadable_markdown_file_is_named_unaudited(self) -> None:
        path = self.skill("demo", DEMO)
        (self.root / "skills" / "demo" / "references").mkdir()
        (self.root / "skills" / "demo" / "references" / "guide.md").write_bytes(b"\xff\xfe not text")
        _, written, _ = self.run_input(added_file(path, DEMO))
        self.assertTrue(
            written.startswith("CLOSED unaudited: skills/demo inventory: UNREADABLE references/guide.md not UTF-8"),
            written,
        )

    def test_a_withheld_bucket_is_unaudited_beside_what_was_measured(self) -> None:
        path = self.skill("demo", DEMO)
        write(self.root / "skills" / "demo" / "scripts" / "run.ps1", "git push\n")
        code, written, _ = self.run_input(added_file(path, DEMO))
        self.assertEqual(0, code)
        self.assertIn('EXPANDS 12 echo "$HOME"', written)
        unaudited = [line for line in written.splitlines() if line.startswith("UNAUDITED ")]
        self.assertEqual(
            [
                "UNAUDITED skills/demo runtime-support: skills/demo/scripts/run.ps1 is "
                + skill_inventory.POWERSHELL_UNPARSED
            ],
            unaudited,
        )
        self.assertEqual(written.splitlines()[-1], unaudited[0])

    def test_a_file_the_snapshot_leaves_unread_withholds_each_command_whole(self) -> None:
        path = self.skill("demo", DEMO)
        self.manifest(fetchable=("skills/demo/references/later.md",))
        code, written, stdout = self.run_input(added_file(path, DEMO))
        unread = "skills/demo/references/later.md not fetched"
        self.assertEqual(
            f"CLOSED unaudited: skills/demo inventory: {unread}; skills/demo tools: {unread};"
            f" skills/demo scan: {unread}\n",
            written,
        )
        self.assertEqual((1, "SKILLS 1 kept=0 unaudited=1\n"), (code, stdout))

    def test_a_failed_measurement_leaves_that_skill_unaudited_and_measures_the_next(self) -> None:
        broken = "---\nname: broken\n"
        first = self.skill("broken", broken)
        second = self.skill("demo", DEMO)
        code, written, stdout = self.run_input(added_file(first, broken) + added_file(second, DEMO))
        self.assertEqual(0, code)
        lines = written.splitlines()
        self.assertEqual("SKILL skills/broken added", lines[0])
        self.assertTrue(lines[1].startswith("UNAUDITED skills/broken "), lines[1])
        self.assertIn("SKILL skills/demo added", lines)
        self.assertEqual("SKILLS 2 kept=1 unaudited=1\n", stdout)

    def test_a_stated_failure_of_one_command_leaves_it_unaudited(self) -> None:
        path = self.skill("demo", DEMO)
        for error in (skill_inventory.InputError("boom"), PermissionError("boom"), skill_inventory.Withheld("boom")):
            with self.subTest(error=type(error).__name__):
                with mock.patch.object(skill_inventory, "tools", side_effect=error):
                    code, written, _ = self.run_input(added_file(path, DEMO))
                self.assertEqual(1, code)
                self.assertEqual(f"CLOSED unaudited: skills/demo tools: {review_input._reason(error)}\n", written)
                self.assertIn("boom", written)

    def test_a_defect_in_a_measurement_ends_the_run_and_writes_no_close(self) -> None:
        path = self.skill("demo", DEMO)
        with (
            mock.patch.object(skill_inventory, "tools", side_effect=RuntimeError("boom")),
            self.assertRaisesRegex(RuntimeError, "boom"),
        ):
            self.run_input(added_file(path, DEMO))
        self.assertFalse(self.output.exists())

    def test_the_time_budget_starts_no_new_skill(self) -> None:
        first = self.skill("demo", DEMO)
        second = self.skill("other", DEMO.replace("name: demo", "name: other"))
        diff = added_file(first, DEMO) + added_file(second, DEMO)
        # The clock reads at the start, then before each skill: the second would start past the budget.
        code, written, _ = self.run_input(diff, clock=iter([0.0, 1.0, 81.0]))
        self.assertEqual(0, code)
        self.assertIn("SKILL skills/demo added", written)
        self.assertIn(
            f"UNAUDITED skills/other {review_input.OUT_OF_TIME}",
            written,
        )


class RepositoryPathTests(unittest.TestCase):
    def test_the_snapshot_s_place_is_taken_out_as_named_and_as_resolved(self) -> None:
        named = Path(tempfile.gettempdir()) / "named" / "source"
        resolved = Path(tempfile.gettempdir()) / "resolved" / "source"
        repository = review_input.Repository(named, resolved)
        line = f"CUE {named.as_posix()}/skills/a/SKILL.md 3 x {resolved.as_posix()}/skills/a/b.md\nNEXT"
        self.assertEqual("CUE skills/a/SKILL.md 3 x skills/a/b.md NEXT", repository(line))


class BoundTests(unittest.TestCase):
    def entries(self, skills: int, lines: int) -> list[review_input.Entry]:
        found = []
        for index in range(skills):
            folder = f"skills/s{index}"
            found.append(review_input.Entry(folder, "SKILL", f"SKILL {folder} changed"))
            found += [
                review_input.Entry(folder, "CUE", f"CUE {folder}/SKILL.md {n} generated-code {'x' * 80}")
                for n in range(lines)
            ]
        return found

    def test_everything_that_fits_is_written_as_it_is(self) -> None:
        entries = self.entries(2, 3)
        self.assertEqual("".join(f"{entry.line}\n" for entry in entries), review_input.render(entries, FILE_BYTES))

    def test_an_overflow_writes_whole_lines_and_counts_the_rest(self) -> None:
        entries = self.entries(4, 200)
        written = review_input.render(entries, FILE_BYTES)
        self.assertLessEqual(len(written.encode("utf-8")), FILE_BYTES)
        lines = written.splitlines()
        whole = {entry.line for entry in entries}
        body = [line for line in lines if not line.startswith("OMITTED ")]
        self.assertTrue(set(body) <= whole)
        self.assertEqual([entry.line for entry in entries[: len(body)]], body)
        omitted = [line for line in lines if line.startswith("OMITTED ")]
        cut = entries[len(body) :]
        counted = 0
        for line in omitted:
            folder, count = line.split(" ")[1:3]
            self.assertTrue(line.endswith(f" lines: CUE={count}"), line)
            counted += int(count)
            self.assertIn(folder, {entry.folder for entry in cut})
        self.assertEqual(sum(entry.word != "SKILL" for entry in cut), counted)

    def test_a_trailer_too_long_for_the_bound_ends_with_the_skills_it_leaves_out(self) -> None:
        entries = self.entries(300, 1)
        written = review_input.render(entries, 2048)
        self.assertLessEqual(len(written.encode("utf-8")), 2048)
        self.assertRegex(written.splitlines()[-1], r"^OMITTED \d+ more skills$")

    def test_a_closed_line_stays_within_core_s_bound_on_one_line(self) -> None:
        line = review_input.closed_line([f"skills/s{index} {'why ' * 40}" for index in range(100)])
        self.assertLessEqual(len(line.encode("utf-8")), CLOSED_BYTES)
        self.assertTrue(line.startswith("CLOSED unaudited: skills/s0 "))
        self.assertTrue(line.endswith("\n"))
        self.assertEqual(1, line.count("\n"))


class EntryPointTests(SnapshotCase):
    def environment(self, diff: str) -> dict[str, str]:
        write(self.top / "change.diff", diff)
        return {DIFF_VARIABLE: str(self.top / "change.diff"), OUTPUT_VARIABLE: str(self.output)}

    def main(self, environment: dict[str, str], *arguments: str) -> tuple[int, str]:
        stdout = io.StringIO()
        with mock.patch.dict(os.environ, environment, clear=False), redirect_stdout(stdout):
            for name in (DIFF_VARIABLE, OUTPUT_VARIABLE):
                if name not in environment:
                    os.environ.pop(name, None)
            code = review_input.main(["--source-root", str(self.root), *arguments])
        return code, stdout.getvalue()

    def test_a_run_reads_nothing_outside_the_snapshot_and_starts_no_process(self) -> None:
        path = self.skill("demo", DEMO)
        folder = self.root / "skills" / "demo"
        write(folder / "scripts" / "push.ps1", "git push origin main\n")
        write(folder / "scripts" / "start.sh", "#!/bin/bash\npwsh -File scripts/push.ps1\n")
        write(folder / "hooks" / "hooks.json", '{"hooks": {}}\n')
        write(folder / ".git", "gitdir: ../../../elsewhere\n")
        environment = self.environment(added_file(path, DEMO))
        with read_spy(self.top) as fired, process_spy():
            code, _ = self.main(environment)
        self.assertEqual([], fired)
        self.assertEqual(0, code)
        self.assertIn("UNAUDITED skills/demo runtime-support: ", self.output.read_text(encoding="utf-8"))

    def test_an_unset_variable_fails_the_review(self) -> None:
        code, stdout = self.main({OUTPUT_VARIABLE: str(self.output)})
        self.assertEqual(2, code)
        self.assertEqual(f"FAILED {DIFF_VARIABLE} not set; a review sets them for a condition\n", stdout)

    def test_a_manifest_that_cannot_be_read_fails_the_review(self) -> None:
        write(self.root / "source-snapshot.json", "{")
        code, stdout = self.main(self.environment(changed_file("docs/readme.md", "x\n", {1})))
        self.assertEqual(2, code)
        self.assertTrue(stdout.startswith("FAILED RuntimeContractError: "), stdout)
        self.assertFalse(self.output.exists())

    def test_a_manifest_path_holding_a_colon_fails_the_review(self) -> None:
        self.manifest(excluded={"skills/demo/a:b.md": "big"})
        code, stdout = self.main(self.environment(changed_file("docs/readme.md", "x\n", {1})))
        self.assertEqual(2, code)
        self.assertIn("holds a backslash or a colon", stdout)

    def test_an_output_it_cannot_write_fails_the_review(self) -> None:
        path = self.skill("demo", DEMO)
        self.output.mkdir()
        code, stdout = self.main(self.environment(added_file(path, DEMO)))
        self.assertEqual(2, code)
        self.assertTrue(stdout.splitlines()[-1].startswith("FAILED "), stdout)


class JudgmentTests(unittest.TestCase):
    """The rules a review's skill-audit reviewer reads from a byte-for-byte copy in ejryan89-code-review-core, so they
    hold nothing that names audit-skill's own folder or runs anything."""

    REFERENCES = Path(__file__).resolve().parents[1] / "references"
    BANNER = (
        "<!-- Copied byte for byte to ejryan89-code-review-core/references/skill-audit/ by tools/audit_rules.py"
        " --write; edit it here. -->"
    )

    def test_each_copied_file_opens_with_its_banner(self) -> None:
        for name in ("judgment.md", "delegation-and-model.md"):
            with self.subTest(name=name):
                text = (self.REFERENCES / name).read_text(encoding="utf-8")
                self.assertEqual(self.BANNER, text.splitlines()[0])

    def test_the_rules_hold_no_command_and_no_skill_variable(self) -> None:
        for name in ("judgment.md", "delegation-and-model.md"):
            text = (self.REFERENCES / name).read_text(encoding="utf-8")
            for banned in ("```", "{{PYTHON}}", "${CLAUDE_SKILL_DIR}", "$ARGUMENTS"):
                with self.subTest(name=name, banned=banned):
                    self.assertNotIn(banned, text)

    def test_the_skill_reads_the_rules_at_step_4(self) -> None:
        text = (self.REFERENCES.parent / "SKILL.md").read_text(encoding="utf-8")
        step = text.partition("## Step 4")[2].partition("## Step 5")[0]
        self.assertIn(
            "Read `${CLAUDE_SKILL_DIR}/references/judgment.md`; it holds the rules Steps 4 to 7 apply to the lines"
            " below.",
            step,
        )
