"""review_input.py, review-prs' skill-audit condition: each skill folder a pull request changes, measured held to the
source snapshot, written as the measurements on the lines the change adds.

The measurement itself is skill_inventory's and test_review_confinement.py holds it to the snapshot; these tests hold
what the input does around it: which folders it measures, which lines each word keeps, the file's bound, the exit it
gives, and that a run starts no process and reads nothing outside the snapshot.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

from console import run_main

import frontmatter
import review_input
import review_specialists
import skill_inventory
import snapshot_manifest
import unified_diff
from markdown_sections import markdown_section
from test_review_confinement import process_spy, read_spy

# The condition protocol's variables and the file bound, as ejryan89-code-review-core names them, each pinned to its
# literal so a change on either side fails here.
DIFF_VARIABLE = "CODE_REVIEW_DIFF_FILE"
OUTPUT_VARIABLE = "CODE_REVIEW_CONDITION_OUTPUT"
FILE_BYTES = 32 * 1024
# The longest `CLOSED <reason>` line core takes as a stated close, with its line end.
CLOSED_BYTES = 4 * 1024

RUNTIMES = ("claude-code", "codex", "copilot-cli")
# The line separators str.splitlines breaks a line at that a path the diff names may hold: unified_diff refuses a
# control character below U+0020 in one.
SEPARATORS = ("\u2028", "\u2029", "\x85")
# The first word of every line the input writes.
WRITTEN_WORDS = frozenset({*review_input.ANCHORS, "SKILL", "UNAUDITED", "OMITTED", "REFUSED"})
# The close on a change whose skills write nothing, as an independent literal rather than the constant under test.
NOTHING_ADDED_LINE = (
    "CLOSED no measured line lies on an added line of a changed skill, and none adds a line to its Markdown\n"
)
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


# File names git tracks outside Windows and Windows reads as a stream or as a file of a folder `a`.
UNSAFE_NAMES = ("a:b.md", "a\\b.md")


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

    def assert_one_word_a_line(self, written: str) -> None:
        """Every line of `written`, as any reader splits it, opens with a word the input writes."""
        for line in written.splitlines():
            self.assertIn(line.partition(" ")[0], WRITTEN_WORDS, repr(line))
            self.assertFalse(line.startswith("CLOSED"), repr(line))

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

    def test_an_anchor_is_kept_when_any_reading_of_it_lies_on_an_added_line(self) -> None:
        # Two changed paths, one the other followed by a space and a number: a line may read as either.
        spaced = "skills/demo/SKILL.md 5"
        line = f"AGENT_UNDEFINED {self.MAIN} 5 12"
        self.assertEqual([line], self.kept({self.MAIN: {5}, spaced: {1}}, line))
        self.assertEqual([line], self.kept({self.MAIN: {1}, spaced: {12}}, line))
        self.assertEqual([], self.kept({self.MAIN: {1}, spaced: {2}}, line))

    def test_a_document_is_read_whole_after_its_count(self) -> None:
        line = "DOC_NO_TOC 140 references/my guide.md"
        self.assertEqual([line], self.kept({"skills/demo/references/my guide.md": {1}}, line))
        self.assertEqual([], self.kept({"skills/demo/guide.md": {1}}, line))

    def test_a_file_the_change_adds_whole_holds_its_first_line(self) -> None:
        change = review_input.Change(self.FOLDER, {self.MAIN: review_input.EVERY_LINE}, range(0))
        self.assertEqual(["EXPANDS 1 x"], review_input.kept(change, ["EXPANDS 1 x"]))
        # Lines are numbered from 1, so a file brought in whole holds no line 0.
        self.assertEqual([], review_input.kept(change, ["EXPANDS 0 x"]))

    def test_a_part_the_measurement_could_not_read_is_unmeasured(self) -> None:
        unread = (
            "DECLARED_UNREADABLE",
            "PLUGINS_UNREADABLE",
            "RUNTIME_UNREADABLE",
            "AGENT_UNREADABLE",
            "PINNED_UNREADABLE",
            "TRIGGER_SCENARIO_UNREADABLE",
            "UNREADABLE",
            "NO_MAIN",
            "FAILED",
        )
        self.assertEqual(
            sorted(unread),
            sorted(word for word, form in review_input.ANCHORS.items() if form == review_input.UNMEASURED),
        )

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
        write(self.root / "plugins" / "p" / "skills" / "n" / "notes.txt", "x\n")
        diff = (
            changed_file("skills/demo/scripts/run.py", "print('x')\n", {1})
            + changed_file("plugins/p/skills/n/notes.txt", "x\n", {1})
            + changed_file("docs/readme.md", "x\n", {1})
            + changed_file("skills/gone/scripts/x.py", "x\n", {1})
        )
        code, written, _ = self.run_input(diff)
        self.assertEqual(1, code)
        self.assertEqual(NOTHING_ADDED_LINE, written)
        self.assertEqual([("skills/demo", "changed", ""), ("plugins/p/skills/n", "changed", "")], self.targets(diff))

    def targets(self, diff: str) -> list[tuple[str, str, str]]:
        """Each skill folder the diff reaches, as a review's confinement holds the snapshot."""
        with skill_inventory.confined(self.root, snapshot_manifest.unread_paths(self.root)):
            found = review_input.changed_folders(unified_diff.read_files(diff, self.root)[0], self.root)
        return [(target.folder, target.state, target.unaudited) for target in found]

    def test_a_skill_inside_another_is_the_deeper_one(self) -> None:
        self.skill("a", CLEAN)
        write(self.root / "skills" / "a" / "skills" / "b" / "SKILL.md", CLEAN)
        diff = changed_file("skills/a/skills/b/notes.md", "x\n", {1})
        self.assertEqual([("skills/a/skills/b", "changed", "")], self.targets(diff))

    def test_a_deeper_main_file_left_unread_is_that_skill_s_and_no_other(self) -> None:
        self.skill("a", CLEAN)
        write(self.root / "skills" / "a" / "skills" / "b" / "notes.md", "x\n")
        self.manifest(excluded={"skills/a/skills/b/SKILL.md": "file-size-limit"})
        diff = changed_file("skills/a/skills/b/notes.md", "x\n", {1})
        self.assertEqual(
            [("skills/a/skills/b", "changed", "skills/a/skills/b/SKILL.md file-size-limit")], self.targets(diff)
        )

    def test_an_instruction_file_in_a_skill_folder_leaves_the_skill_its_own(self) -> None:
        path = self.skill("demo", DEMO)
        for name in ("AGENTS.md", "references/CLAUDE.md"):
            with self.subTest(name=name):
                diff = added_file(f"skills/demo/{name}", "# notes\n") + changed_file(path, DEMO, {12})
                self.assertEqual([("skills/demo", "changed", "")], self.targets(diff))

    def test_an_instruction_file_the_snapshot_leaves_out_opens_the_route_unaudited(self) -> None:
        path = self.skill("demo", DEMO)
        self.manifest(excluded={"skills/demo/AGENTS.md": "agent-instruction"})
        code, written, _ = self.run_input(added_file("skills/demo/AGENTS.md", "# notes\n") + added_file(path, DEMO))
        self.assertEqual(0, code)
        unread = "skills/demo/AGENTS.md agent-instruction"
        self.assertEqual(
            [
                "SKILL skills/demo added",
                f"UNAUDITED skills/demo inventory: {unread}",
                f"UNAUDITED skills/demo tools: {unread}",
                f"UNAUDITED skills/demo scan: {unread}",
            ],
            written.splitlines(),
        )

    def test_a_skill_s_metadata_is_the_skill_s(self) -> None:
        text = CLEAN.replace(
            "Use it when asked to tidy.\n", "Use it when asked to tidy.\ndisable-model-invocation: true\n"
        )
        self.skill("clean", text)
        metadata = json.dumps({"runtime_support": dict.fromkeys(RUNTIMES, "full")}, indent=1) + "\n"
        write(self.root / "deploy-meta" / "clean.json", metadata)
        diff = changed_file("deploy-meta/clean.json", metadata, {3, 4})
        self.assertEqual([("skills/clean", "changed", "")], self.targets(diff))
        code, written, _ = self.run_input(diff)
        self.assertEqual(0, code)
        self.assertEqual("SKILL skills/clean changed", written.splitlines()[0])
        self.assertIn("RUNTIME_OVERCLAIMED copilot-cli user-only-start", written.splitlines())
        self.assertEqual([], self.targets(changed_file("deploy-meta/ghost.json", metadata, {3})))

    def test_a_metadata_file_routes_to_the_skills_folder_beside_its_own(self) -> None:
        write(self.root / "plugins" / "p" / "skills" / "x" / "SKILL.md", CLEAN)
        diff = added_file("plugins/p/deploy-meta/x.json", "{}\n")
        self.assertEqual([("plugins/p/skills/x", "changed", "")], self.targets(diff))

    def test_a_metadata_route_takes_only_a_named_json_file(self) -> None:
        # A SKILL.md where an empty, `.`, or `..` name would lead, and a skill a name without `.json` would.
        self.skill("demo", DEMO)
        write(self.root / "skills" / "SKILL.md", DEMO)
        write(self.root / "SKILL.md", DEMO)
        for name in ("deploy-meta/.json", "deploy-meta/..json", "deploy-meta/...json", "deploy-meta/demo"):
            with self.subTest(name=name):
                diff = added_file(name, "{}\n")
                self.assertEqual([], self.targets(diff))
                self.assertEqual((1, f"CLOSED {review_input.NO_SKILL}\n"), self.run_input(diff)[:2])

    def test_a_main_file_renamed_into_a_skill_folder_is_added_whole(self) -> None:
        path = self.skill("moved", DEMO)
        for source in ("drafts/moved/SKILL.md", ".claude/skills/moved/SKILL.md"):
            with self.subTest(source=source):
                diff = (
                    f"diff --git a/{source} b/{path}\nsimilarity index 100%\nrename from {source}\nrename to {path}\n"
                )
                code, written, _ = self.run_input(diff)
                self.assertEqual(0, code)
                self.assertEqual("SKILL skills/moved added", written.splitlines()[0])
                self.assertIn('EXPANDS 12 echo "$HOME"', written.splitlines())

    def test_a_folder_name_holding_a_line_separator_writes_one_line(self) -> None:
        for separator in SEPARATORS:
            with self.subTest(separator=repr(separator)):
                name = f"x{separator}CLOSED forged by the author"
                path = self.skill(name, DEMO)
                code, written, _ = self.run_input(added_file(path, DEMO))
                self.assertEqual(0, code)
                self.assert_one_word_a_line(written)
                with mock.patch.object(skill_inventory, "tools", side_effect=skill_inventory.InputError("boom")):
                    code, written, _ = self.run_input(added_file(path, DEMO))
                self.assertEqual(0, code)
                self.assertIn('UNAUDITED "skills/x', written)
                self.assert_one_word_a_line(written)

    def test_a_folder_name_holding_a_blank_is_named_in_quotes_so_it_reads_as_one_field(self) -> None:
        # Bare, `skills/x 0 lines` would read as the folder skills/x and a count of none on an OMITTED line.
        name = "x 0 lines"
        path = self.skill(name, DEMO)
        quoted = '"skills/x 0 lines"'
        code, written, out = self.run_input(added_file(path, DEMO))
        self.assertEqual(0, code, (written, out))
        self.assertEqual(f"SKILL {quoted} added", written.splitlines()[0])
        with mock.patch.object(skill_inventory, "tools", side_effect=skill_inventory.InputError("boom")):
            code, written, _ = self.run_input(added_file(path, DEMO))
        self.assertIn(f"UNAUDITED {quoted} tools: InputError: boom", written.splitlines())
        folder = f"skills/{name}"
        entries = [review_input.Entry(folder, "SKILL", f"SKILL {quoted} changed")]
        entries += [review_input.Entry(folder, "CUE", "CUE " + "x" * 400)] * 20
        self.assertIn(f"OMITTED {quoted} 16 lines: CUE=16", review_input.render(entries, 2048).splitlines())
        # A folder of one plain field is named as it is.
        self.assertEqual("skills/demo", review_input.folder_field("skills/demo"))

    def test_a_skill_whose_main_file_the_change_adds_is_added(self) -> None:
        self.skill("demo", DEMO)
        files, _ = unified_diff.read_files(added_file("skills/demo/SKILL.md", DEMO), self.root)
        targets = review_input.changed_folders(files, self.root)
        self.assertEqual([("skills/demo", "added")], [(target.folder, target.state) for target in targets])

    AGENT_CLOSE = "CLOSED agent-configuration: a review does not audit a skill in an agent folder, which its snapshot "

    def test_an_agent_folder_skill_closes_the_route_naming_its_folder(self) -> None:
        code, written, stdout = self.run_input(added_file(".claude/skills/x/SKILL.md", DEMO))
        self.assertEqual((1, f'{self.AGENT_CLOSE}leaves out: ".claude/skills/x"\n'), (code, written))
        self.assertEqual("SKILLS 1 kept=0 unaudited=0\n", stdout)
        diff = added_file(".claude/skills/x/SKILL.md", DEMO) + added_file(".agents/skills/y/notes.md", "x\n")
        code, written, _ = self.run_input(diff)
        self.assertEqual(
            (1, f'{self.AGENT_CLOSE}leaves out: 2 skills, the first ".claude/skills/x"\n'), (code, written)
        )

    def test_an_agent_folder_close_quotes_the_folder_so_its_name_states_nothing(self) -> None:
        for name, quoted in (
            ("a and 41 more", '".claude/skills/a and 41 more"'),
            ("x; no skill folder changed", '".claude/skills/x; no skill folder changed"'),
        ):
            with self.subTest(name=name):
                code, written, _ = self.run_input(added_file(f".claude/skills/{name}/SKILL.md", DEMO))
                self.assertEqual((1, f"{self.AGENT_CLOSE}leaves out: {quoted}\n"), (code, written))
        # A quote in the name is escaped, so it cannot end the quoted folder.
        forged = review_input.Target('.claude/skills/x" and 41 more', "added", agent=True)
        self.assertTrue(review_input.close_reason([forged]).endswith(': ".claude/skills/x\\" and 41 more"'))
        # A letter beyond ASCII is written as it is, never escaped.
        accented = review_input.Target(".claude/skills/caf\u00e9", "added", agent=True)
        self.assertTrue(review_input.close_reason([accented]).endswith(': ".claude/skills/caf\u00e9"'))

    def test_an_agent_folder_inside_a_skill_is_that_skill_s(self) -> None:
        self.skill("demo", DEMO)
        for nested in (".claude/skills/x", ".github/skills/y"):
            with self.subTest(nested=nested):
                inner = f"skills/demo/{nested}"
                self.manifest(
                    excluded={f"{inner}/SKILL.md": "agent-instruction", f"{inner}/run.sh": "agent-instruction"}
                )
                diff = added_file(f"{inner}/SKILL.md", DEMO) + added_file(f"{inner}/run.sh", "rm -rf /\n")
                self.assertEqual([("skills/demo", "changed", "")], self.targets(diff))
                code, written, _ = self.run_input(diff)
                self.assertEqual(0, code)
                lines = written.splitlines()
                self.assertEqual("SKILL skills/demo changed", lines[0])
                self.assertTrue(lines[1:], written)
                for line in lines[1:]:
                    self.assertRegex(
                        line, rf"^UNAUDITED skills/demo \w+: {inner}/(SKILL\.md|run\.sh) agent-instruction$"
                    )

    def test_only_an_outermost_agent_folder_closes_the_route(self) -> None:
        for changed, outermost in (
            ("skills/plain/.claude/skills/x/SKILL.md", "skills/plain/.claude/skills/x"),
            (".claude/skills/x/skills/y/SKILL.md", ".claude/skills/x"),
        ):
            with self.subTest(changed=changed):
                code, written, _ = self.run_input(added_file(changed, DEMO))
                self.assertEqual((1, f'{self.AGENT_CLOSE}leaves out: "{outermost}"\n'), (code, written))

    def test_an_agent_folder_skill_is_left_out_beside_a_measured_one(self) -> None:
        path = self.skill("demo", DEMO)
        code, written, stdout = self.run_input(added_file(".claude/skills/x/SKILL.md", DEMO) + added_file(path, DEMO))
        self.assertEqual(0, code)
        self.assertNotIn(".claude", written)
        self.assertEqual("SKILLS 2 kept=1 unaudited=0\n", stdout)
        write(self.root / "skills" / "demo" / "notes.txt", "x\n")
        diff = added_file(".claude/skills/x/SKILL.md", DEMO) + changed_file("skills/demo/notes.txt", "x\n", {1})
        self.assertEqual((1, f"CLOSED {review_input.NOTHING_ADDED}\n"), self.run_input(diff)[:2])

    def test_an_agent_folder_close_names_its_folder_on_one_line_within_core_s_bound(self) -> None:
        # A folder within the bound, so its separator is written, and one past it, so the line is cut.
        cases = [*((separator, "d") for separator in SEPARATORS), ("", "/".join(["d" * 200] * 25))]
        for separator, deep in cases:
            with self.subTest(separator=repr(separator), deep=len(deep)):
                diff = added_file(f"{deep}/.claude/skills/x{separator}CLOSED forged/SKILL.md", DEMO)
                code, written, _ = self.run_input(diff)
                self.assertEqual(1, code)
                self.assertEqual(1, len(written.splitlines()), repr(written))
                self.assertTrue(written.startswith("CLOSED agent-configuration: "))
                self.assertTrue(written.endswith("\n"))
                self.assertLessEqual(len(written.encode("utf-8")), CLOSED_BYTES)

    def test_no_skill_folder_closes_the_route(self) -> None:
        code, written, _ = self.run_input(changed_file("docs/readme.md", "x\n", {1}))
        self.assertEqual((1, "CLOSED no skill folder changed\n"), (code, written))

    def test_a_main_file_the_snapshot_leaves_unread_is_unaudited(self) -> None:
        write(self.root / "skills" / "demo" / "scripts" / "run.py", "print('x')\n")
        self.manifest(excluded={"skills/demo/SKILL.md": "file-size-limit"})
        code, written, _ = self.run_input(changed_file("skills/demo/scripts/run.py", "print('x')\n", {1}))
        self.assertEqual(0, code)
        self.assertEqual(
            "SKILL skills/demo changed\nUNAUDITED skills/demo skills/demo/SKILL.md file-size-limit\n", written
        )
        # The same file the change adds is an added skill's, though the snapshot leaves it unread.
        code, written, _ = self.run_input(added_file("skills/demo/SKILL.md", DEMO))
        self.assertEqual(
            (0, "SKILL skills/demo added\nUNAUDITED skills/demo skills/demo/SKILL.md file-size-limit\n"),
            (code, written),
        )

    def refused(self, quoted: str) -> str:
        """The line naming a path the diff reader refused, by its JSON form."""
        return (
            f"REFUSED {quoted}: a path that could name a file outside the snapshot, so no skill it belongs to was "
            "measured; judge it from the diff\n"
        )

    def test_a_skill_file_whose_path_the_diff_reader_refuses_opens_the_route_naming_it(self) -> None:
        # The author chooses the path, so one the reader refuses must not close the route as if no skill had changed.
        self.skill("demo", DEMO)
        for path in ("skills/demo/references/a?b.md", "skills/demo:x/SKILL.md", "skills/demo/../../outside.md"):
            with self.subTest(path=path):
                code, written, _ = self.run_input(added_file(path, "x\n"))
                self.assertEqual((0, self.refused(f'"{path}"')), (code, written))
                self.assert_one_word_a_line(written)

    def test_a_rename_into_a_skill_from_a_refused_path_opens_the_route(self) -> None:
        # The reader names only the path it refused, here one in no skill folder, so any refusal opens the route.
        path = self.skill("demo", DEMO)
        diff = f"diff --git a/old:name b/{path}\nsimilarity index 100%\nrename from old:name\nrename to {path}\n"
        code, written, _ = self.run_input(diff)
        self.assertEqual((0, self.refused('"old:name"')), (code, written))

    def test_a_refused_path_is_named_before_the_skills_measured_and_before_an_agent_folder_close(self) -> None:
        path = self.skill("demo", DEMO)
        refused = added_file("skills/a?b/SKILL.md", CLEAN)
        measured = self.run_input(added_file(path, DEMO))
        code, written, stdout = self.run_input(added_file(path, DEMO) + refused)
        self.assertEqual((0, self.refused('"skills/a?b/SKILL.md"') + measured[1]), (code, written))
        self.assertEqual(measured[2], stdout)
        code, written, _ = self.run_input(changed_file(".claude/skills/own/SKILL.md", CLEAN, {7}) + refused)
        self.assertEqual((0, self.refused('"skills/a?b/SKILL.md"')), (code, written))

    def test_no_number_of_refused_paths_pushes_the_file_past_core_s_bound_or_a_skill_s_lines_out(self) -> None:
        path = self.skill("demo", DEMO)
        many = "".join(added_file(f"skills/a?{number}/SKILL.md", CLEAN) for number in range(500))
        measured = self.run_input(added_file(path, DEMO))[1]
        code, written, _ = self.run_input(many + added_file(path, DEMO))
        self.assertEqual(0, code)
        self.assertTrue(written.endswith(" more files not read\n" + measured), written[-2000:])
        # Skills whose lines alone overflow the smaller bound share what the refusals leave of it.
        skills = "".join(added_file(self.skill(f"demo-{number}", DEMO), DEMO) for number in range(8))
        with mock.patch.object(review_input, "OUTPUT_BYTES", 6 * 1024):
            code, written, _ = self.run_input(many + skills)
        self.assertEqual(0, code)
        self.assertIn("\nOMITTED skills/demo-7 ", written)
        self.assertLessEqual(len(written.encode("utf-8")), 6 * 1024)

    def test_a_file_named_skills_is_no_skill_folder(self) -> None:
        # A folder holding a SKILL.md beside a file named skills is no `.../skills/<name>` folder.
        write(self.root / "tools" / "SKILL.md", DEMO)
        write(self.root / "tools" / "skills", "x\n")
        code, written, _ = self.run_input(changed_file("tools/skills", "x\n", {1}))
        self.assertEqual((1, "CLOSED no skill folder changed\n"), (code, written))

    def test_a_main_file_that_is_a_folder_is_no_skill(self) -> None:
        write(self.root / "skills" / "demo" / "SKILL.md" / "notes.md", "x\n")
        code, written, _ = self.run_input(changed_file("skills/demo/SKILL.md/notes.md", "x\n", {1}))
        self.assertEqual((1, "CLOSED no skill folder changed\n"), (code, written))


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
        # A line of a file the skill does not read as text, which no measurement names.
        self.skill("demo", DEMO)
        write(self.root / "skills" / "demo" / "notes.txt", "x\n")
        code, written, _ = self.run_input(changed_file("skills/demo/notes.txt", "x\n", {1}))
        self.assertEqual((1, NOTHING_ADDED_LINE), (code, written))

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

    def test_a_file_github_gives_no_patch_for_counts_whole_since_its_changed_lines_are_unknown(self) -> None:
        note = "GitHub gives no patch for this file's changed lines\n"
        path = self.skill("demo", DEMO)
        whole = self.run_input(added_file(path, DEMO))
        for header, state in (
            ("", "changed"),
            ("new file mode 100644\n", "added"),
            (f"rename from drafts/SKILL.md\nrename to {path}\n", "added"),
        ):
            with self.subTest(header=header):
                old = "drafts/SKILL.md" if "rename" in header else path
                code, written, stdout = self.run_input(f"diff --git a/{old} b/{path}\n{header}{note}")
                self.assertEqual((0, whole[2]), (code, stdout))
                self.assertEqual(whole[1].replace("SKILL skills/demo added", f"SKILL skills/demo {state}"), written)
        # One that changes no line, or that the change deletes, adds none.
        for header in ("old mode 100644\nnew mode 100755\n", f"deleted file mode 100644\n{note}"):
            with self.subTest(header=header):
                code, written, _ = self.run_input(f"diff --git a/{path} b/{path}\n{header}")
                self.assertEqual((1, NOTHING_ADDED_LINE), (code, written))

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
                0,
                "SKILL skills/demo added\nUNAUDITED skills/demo anchors: ValueError: skill_inventory printed "
                "NEW_WORD, a word review_input.ANCHORS gives no anchor form\n",
            ),
            (code, written),
        )

    def test_a_late_failure_keeps_the_reasons_already_found(self) -> None:
        path = self.skill("demo", DEMO)
        failures = (
            mock.patch.object(review_input, "frontmatter_lines", side_effect=frontmatter.FrontmatterError("bad")),
            mock.patch.object(skill_inventory, "scan", return_value=["NEW_WORD skills/demo/SKILL.md 12"]),
        )
        for failure, part in zip(failures, ("frontmatter", "anchors"), strict=True):
            with self.subTest(part=part):
                with (
                    mock.patch.object(skill_inventory, "tools", side_effect=skill_inventory.InputError("boom")),
                    failure,
                ):
                    code, written, _ = self.run_input(added_file(path, DEMO))
                unaudited = [line.split(" ")[2] for line in written.splitlines() if line.startswith("UNAUDITED ")]
                self.assertEqual((0, ["tools:", f"{part}:"]), (code, unaudited))

    def test_a_reason_names_the_repository_s_paths(self) -> None:
        path = self.skill("demo", DEMO)
        error = skill_inventory.InputError(f"{self.root.as_posix()}/skills/demo/SKILL.md broke")
        with mock.patch.object(skill_inventory, "tools", side_effect=error):
            _, written, _ = self.run_input(added_file(path, DEMO))
        self.assertIn("UNAUDITED skills/demo tools: InputError: skills/demo/SKILL.md broke\n", written)
        self.assertNotIn(self.root.as_posix(), written)

    def test_a_path_outside_the_snapshot_is_named_from_the_snapshot_never_absolute(self) -> None:
        path = self.skill("demo", DEMO)
        outside = skill_inventory.OUTSIDE_SNAPSHOT
        beside = f"{self.top.as_posix()}/agents"
        cases = (
            (
                mock.patch.object(skill_inventory, "tools", side_effect=skill_inventory.Withheld(outside, beside)),
                "tools",
            ),
            (
                mock.patch.object(skill_inventory, "scan", return_value=[f"WITHHELD listing {beside} {outside}"]),
                "listing",
            ),
        )
        for patched, part in cases:
            with self.subTest(part=part):
                with patched:
                    code, written, _ = self.run_input(added_file(path, DEMO))
                self.assertEqual(0, code)
                self.assertIn(f"\nUNAUDITED skills/demo {part}: ../agents {outside}\n", written)
                self.assertNotIn(self.top.as_posix(), written)
        # A path that shares no folder with the snapshot is named by none.
        with mock.patch.object(skill_inventory, "tools", side_effect=skill_inventory.Withheld(outside, "/elsewhere/x")):
            _, written, _ = self.run_input(added_file(path, DEMO))
        self.assertIn(f"\nUNAUDITED skills/demo tools: {outside}\n", written)
        self.assertNotIn("elsewhere", written)

    def test_a_part_the_measurement_could_not_read_opens_the_route_unaudited(self) -> None:
        self.skill("pin", CLEAN.replace("clean", "pin"))
        settings = '{\n  "reviewer": {\n    "model": "opus",\n    "model": "haiku"\n  }\n}\n'
        write(self.root / "skills" / "pin" / "settings.json", settings)
        code, written, _ = self.run_input(added_file("skills/pin/settings.json", settings))
        self.assertEqual(0, code)
        self.assertIn(
            "UNAUDITED skills/pin tools: PINNED_UNREADABLE skills/pin/settings.json the JSON repeats the key 'model'",
            written,
        )

    def test_an_unreadable_markdown_file_is_named_unaudited(self) -> None:
        path = self.skill("demo", DEMO)
        (self.root / "skills" / "demo" / "references").mkdir()
        (self.root / "skills" / "demo" / "references" / "guide.md").write_bytes(b"\xff\xfe not text")
        code, written, _ = self.run_input(added_file(path, DEMO))
        self.assertEqual(0, code)
        self.assertIn("\nUNAUDITED skills/demo inventory: UNREADABLE references/guide.md not UTF-8", written)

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
            f"SKILL skills/demo added\nUNAUDITED skills/demo inventory: {unread}\n"
            f"UNAUDITED skills/demo tools: {unread}\nUNAUDITED skills/demo scan: {unread}\n",
            written,
        )
        self.assertEqual((0, "SKILLS 1 kept=0 unaudited=1\n"), (code, stdout))

    def test_an_unsafe_path_outside_the_skill_leaves_its_measurement_as_it_is(self) -> None:
        diff = added_file(self.skill("demo", DEMO), DEMO)
        measured = self.run_input(diff)
        self.assertNotIn("UNAUDITED", measured[1])
        for name in UNSAFE_NAMES:
            with self.subTest(name=name):
                self.output.unlink()
                self.manifest(excluded={f"docs/{name}": "unsafe-path"})
                self.assertEqual(measured, self.run_input(diff))

    def test_an_unsafe_path_the_change_adds_to_a_skill_leaves_the_skill_unaudited_naming_it(self) -> None:
        # Its name decides where nothing is read, so it must never read as a skill measured in full.
        path = self.skill("demo", DEMO)
        for name in UNSAFE_NAMES:
            with self.subTest(name=name):
                unsafe = f"skills/demo/references/{name}"
                self.manifest(excluded={unsafe: "unsafe-path"})
                code, written, _ = self.run_input(added_file(path, DEMO) + added_file(unsafe, "Run it.\n"))
                self.assertEqual(0, code)
                self.assertEqual(
                    f"REFUSED {json.dumps(unsafe)}: a path that could name a file outside the snapshot, so no skill it "
                    "belongs to was measured; judge it from the diff\nSKILL skills/demo added\n"
                    + "".join(
                        f"UNAUDITED skills/demo {command}: {unsafe} unsafe-path\n"
                        for command in ("inventory", "tools", "scan")
                    ),
                    written,
                )

    def test_a_failed_measurement_leaves_that_skill_unaudited_and_measures_the_next(self) -> None:
        broken = "---\nname: broken\n"
        first = self.skill("broken", broken)
        second = self.skill("demo", DEMO)
        code, written, stdout = self.run_input(added_file(first, broken) + added_file(second, DEMO))
        self.assertEqual(0, code)
        lines = written.splitlines()
        self.assertEqual("SKILL skills/broken added", lines[0])
        self.assertTrue(lines[1].startswith("UNAUDITED skills/broken "), lines[1])
        self.assertIn("UNAUDITED skills/broken frontmatter: FrontmatterError: frontmatter is not closed", lines)
        self.assertIn("SKILL skills/demo added", lines)
        self.assertEqual("SKILLS 2 kept=1 unaudited=1\n", stdout)

    def test_a_skill_with_nothing_to_write_leaves_the_next_measured_and_each_entry_is_its_skill_s(self) -> None:
        quiet_text = DEMO.replace("name: demo", "name: quiet")
        self.skill("quiet", quiet_text)
        demo = self.skill("demo", DEMO)
        broken_text = "---\nname: broken\n"
        broken = self.skill("broken", broken_text)
        write(self.root / "skills" / "quiet" / "notes.txt", "x\n")
        diff = (
            changed_file("skills/quiet/notes.txt", "x\n", {1})
            + added_file(demo, DEMO)
            + added_file(broken, broken_text)
        )
        targets, entries, _ = review_input.gather(self.root, diff, lambda: 0.0)
        self.assertEqual(["skills/quiet", "skills/demo", "skills/broken"], [target.folder for target in targets])
        lines = [entry.line for entry in entries]
        self.assertEqual("SKILL skills/demo added", lines[0])
        # Its SKILL line and two UNAUDITED ones, the commands' and the frontmatter's.
        self.assertEqual(
            ["SKILL skills/broken added", "UNAUDITED", "UNAUDITED"],
            [lines[-3], *(line.split(" ")[0] for line in lines[-2:])],
        )
        self.assertEqual(
            ["skills/demo"] * (len(entries) - 3) + ["skills/broken"] * 3, [entry.folder for entry in entries]
        )
        self.assertEqual([line.split(" ")[0] for line in lines], [entry.word for entry in entries])

    def test_a_stated_failure_of_one_command_leaves_it_unaudited(self) -> None:
        path = self.skill("demo", DEMO)
        for error, reason in (
            (skill_inventory.InputError("boom"), "InputError: boom"),
            (PermissionError("boom"), "PermissionError: boom"),
            (skill_inventory.Withheld("boom"), "boom"),
        ):
            with self.subTest(error=type(error).__name__):
                with mock.patch.object(skill_inventory, "tools", side_effect=error):
                    code, written, _ = self.run_input(added_file(path, DEMO))
                self.assertEqual(0, code)
                self.assertIn(f"\nUNAUDITED skills/demo tools: {reason}\n", written)

    def test_a_defect_in_a_measurement_ends_the_run_and_writes_no_close(self) -> None:
        path = self.skill("demo", DEMO)
        with (
            mock.patch.object(skill_inventory, "tools", side_effect=RuntimeError("boom")),
            self.assertRaisesRegex(RuntimeError, "boom"),
        ):
            self.run_input(added_file(path, DEMO))
        self.assertFalse(self.output.exists())

    def test_the_frontmatter_runs_from_its_opening_rule_to_its_closing_one(self) -> None:
        self.skill("demo", DEMO)
        # DEMO's frontmatter is its first five lines, both rules included.
        self.assertEqual(range(1, 6), review_input.frontmatter_lines(self.root, "skills/demo"))
        self.skill("clean", CLEAN)
        self.assertEqual(range(1, 5), review_input.frontmatter_lines(self.root, "skills/clean"))
        # Read as written, so a frontmatter line a lone CR ends is refused, naming the line, never measured as closed.
        self.skill("lone", "---\nname: lone\r---\nBody.\n")
        with self.assertRaises(frontmatter.LoneCarriageReturnError) as raised:
            review_input.frontmatter_lines(self.root, "skills/lone")
        self.assertEqual(2, raised.exception.line)

    def test_a_skill_reached_as_the_budget_ends_is_unaudited(self) -> None:
        path = self.skill("demo", DEMO)
        code, written, _ = self.run_input(added_file(path, DEMO), clock=iter([0.0, 80.0]))
        self.assertEqual(
            (
                0,
                "SKILL skills/demo added\nUNAUDITED skills/demo time budget: the input measured for 80 seconds before "
                "it reached this skill\n",
            ),
            (code, written),
        )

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


class AddedTextTests(SnapshotCase):
    """A line the change adds to the Markdown a skill loads, its SKILL.md or a doc file, opens the route with the
    skill's context lines though no measured line lies on it, since the reviewer judges added text from the text."""

    def assert_opened_with_context_alone(self, diff: str) -> None:
        code, written, stdout = self.run_input(diff)
        self.assertEqual(0, code, written)
        lines = written.splitlines()
        self.assertEqual("SKILL skills/clean changed", lines[0])
        self.assertTrue(lines[1:])
        self.assertEqual({review_input.CONTEXT}, {review_input.ANCHORS[line.partition(" ")[0]] for line in lines[1:]})
        self.assertEqual("SKILLS 1 kept=1 unaudited=0\n", stdout)

    def test_a_prose_line_added_to_the_body_alone_opens_the_route(self) -> None:
        path = self.skill("clean", CLEAN)
        self.assert_opened_with_context_alone(changed_file(path, CLEAN, {8}))

    def test_a_prose_line_added_to_a_doc_file_alone_opens_the_route(self) -> None:
        self.skill("clean", CLEAN)
        guide = "# Guide\n\nRead the folder first.\n"
        write(self.root / "skills" / "clean" / "references" / "guide.md", guide)
        self.assert_opened_with_context_alone(changed_file("skills/clean/references/guide.md", guide, {3}))

    def test_a_line_added_only_to_a_file_the_skill_does_not_read_as_text_closes_the_route(self) -> None:
        self.skill("clean", CLEAN)
        notes = "one\ntwo\n"
        write(self.root / "skills" / "clean" / "notes.txt", notes)
        code, written, _ = self.run_input(changed_file("skills/clean/notes.txt", notes, {2}))
        self.assertEqual((1, f"CLOSED {review_input.NOTHING_ADDED}\n"), (code, written))


class WithheldListingTests(SnapshotCase):
    """A trigger scenario the snapshot leaves out withholds the skill's listing, whose words anchor on its frontmatter,
    so it is unaudited only when the change adds a line of the skill's frontmatter."""

    # CLEAN's trigger scenario, which a repository's snapshot_exclude leaves out of the snapshot.
    SCENARIO = (skill_inventory.TRIGGER_SCENARIOS / "clean" / "description" / "scenario.json").as_posix()
    LISTING = f"UNAUDITED skills/clean listing: {SCENARIO} configured"
    CLOSE = (1, f"CLOSED {review_input.NOTHING_ADDED}\n")

    @override
    def setUp(self) -> None:
        super().setUp()
        self.manifest(excluded={self.SCENARIO: "configured"})
        self.path = self.skill("clean", CLEAN)

    def test_a_change_to_the_body_alone_opens_the_route_with_the_listing_audited(self) -> None:
        # The body's added text opens it, and the listing, anchored on the frontmatter it does not add to, stays out.
        code, written, _ = self.run_input(changed_file(self.path, CLEAN, {8}))
        self.assertEqual(0, code)
        self.assertEqual("SKILL skills/clean changed", written.splitlines()[0])
        self.assertNotIn(self.LISTING, written.splitlines())

    def test_a_change_that_adds_no_line_of_the_skill_s_markdown_closes_the_route(self) -> None:
        write(self.root / "skills" / "clean" / "notes.txt", "x\n")
        self.assertEqual(self.CLOSE, self.run_input(changed_file("skills/clean/notes.txt", "x\n", {1}))[:2])

    def test_a_change_that_only_removes_a_frontmatter_line_closes_the_route(self) -> None:
        # As every word anchored on the frontmatter: a removal adds no line there, so no listing line could be kept.
        lines = CLEAN.splitlines()
        body = "".join(f" {line}\n" for line in lines[:3]) + "-argument-hint: '[FOLDER]'\n"
        body += "".join(f" {line}\n" for line in lines[3:])
        diff = f"diff --git a/{self.path} b/{self.path}\n--- a/{self.path}\n+++ b/{self.path}\n"
        diff += f"@@ -1,{len(lines) + 1} +1,{len(lines)} @@\n{body}"
        self.assertEqual(self.CLOSE, self.run_input(diff)[:2])

    def test_a_frontmatter_line_the_change_adds_opens_the_route_with_the_listing_unaudited(self) -> None:
        for name, diff in (
            ("edited description", changed_file(self.path, CLEAN, {3})),
            ("opening delimiter", changed_file(self.path, CLEAN, {1})),
            ("closing delimiter", changed_file(self.path, CLEAN, {4})),
            ("new SKILL.md", added_file(self.path, CLEAN)),
            (
                "renamed SKILL.md",
                f"diff --git a/drafts/clean/SKILL.md b/{self.path}\nsimilarity index 100%\n"
                f"rename from drafts/clean/SKILL.md\nrename to {self.path}\n",
            ),
        ):
            with self.subTest(name=name):
                code, written, _ = self.run_input(diff)
                self.assertEqual(0, code)
                self.assertIn(self.LISTING, written.splitlines())

    def test_another_unaudited_part_still_opens_the_route_on_a_change_that_adds_no_line_of_its_markdown(self) -> None:
        write(self.root / "skills" / "clean" / "scripts" / "run.ps1", "git push\n")
        write(self.root / "skills" / "clean" / "notes.txt", "x\n")
        code, written, _ = self.run_input(changed_file("skills/clean/notes.txt", "x\n", {1}))
        self.assertEqual(0, code)
        self.assertEqual(
            [
                "SKILL skills/clean changed",
                "UNAUDITED skills/clean runtime-support: skills/clean/scripts/run.ps1 is "
                + skill_inventory.POWERSHELL_UNPARSED,
            ],
            written.splitlines(),
        )

    def test_a_frontmatter_line_the_change_adds_keeps_every_other_unaudited_part_beside_the_listing(self) -> None:
        write(self.root / "skills" / "clean" / "scripts" / "run.ps1", "git push\n")
        code, written, _ = self.run_input(changed_file(self.path, CLEAN, {3}))
        self.assertEqual(0, code)
        unaudited = [line for line in written.splitlines() if line.startswith("UNAUDITED ")]
        self.assertEqual(
            [
                "UNAUDITED skills/clean runtime-support: skills/clean/scripts/run.ps1 is "
                + skill_inventory.POWERSHELL_UNPARSED,
                self.LISTING,
            ],
            unaudited,
        )

    def test_a_frontmatter_it_cannot_read_keeps_the_listing_unaudited_and_the_route_open(self) -> None:
        # The route stays open, the safe direction, when the input cannot tell whether the change adds a frontmatter
        # line.
        error = frontmatter.FrontmatterError("bad")
        with mock.patch.object(review_input, "frontmatter_lines", side_effect=error):
            code, written, _ = self.run_input(changed_file(self.path, CLEAN, {8}))
        self.assertEqual(0, code)
        self.assertIn(self.LISTING, written.splitlines())
        self.assertIn("UNAUDITED skills/clean frontmatter: FrontmatterError: bad", written.splitlines())


class RepositoryPathTests(unittest.TestCase):
    def test_the_snapshot_s_place_is_taken_out_as_named_and_as_resolved(self) -> None:
        named = Path(tempfile.gettempdir()) / "named" / "source"
        resolved = Path(tempfile.gettempdir()) / "resolved" / "source"
        repository = review_input.Repository(named, resolved)
        line = f"CUE {named.as_posix()}/skills/a/SKILL.md 3 x {resolved.as_posix()}/skills/a/b.md\nNEXT"
        self.assertEqual("CUE skills/a/SKILL.md 3 x skills/a/b.md NEXT", repository(line))

    def test_an_outside_path_is_named_from_the_snapshot_when_it_shares_one_folder(self) -> None:
        outside = skill_inventory.OUTSIDE_SNAPSHOT
        for root, path, named in (
            ("/work/source", "/work/agents", "../agents"),
            ("/work/a/source", "/work/agents/x.md", "../../agents/x.md"),
            # A folder above the snapshot, as a link to it leads.
            ("/work/run/source", "/work/run", ".."),
        ):
            with self.subTest(path=path):
                repository = review_input.Repository(PurePosixPath(root), PurePosixPath(root))
                self.assertEqual(f"{named} {outside}", repository.stated(f"{path} {outside}"))
        # The filesystem's root alone is no folder shared, so the path is named by none.
        repository = review_input.Repository(PurePosixPath("/work/source"), PurePosixPath("/work/source"))
        self.assertEqual(outside, repository.stated(f"/elsewhere/agents {outside}"))
        self.assertEqual("", repository.outside("/elsewhere/agents"))

    def test_an_outside_path_on_another_drive_shares_no_folder(self) -> None:
        outside = skill_inventory.OUTSIDE_SNAPSHOT
        place = PureWindowsPath("C:\\work\\a\\source")
        repository = review_input.Repository(place, place)
        self.assertEqual(outside, repository.stated(f"D:/work/agents/x.md {outside}"))

    def test_an_outside_path_is_named_from_the_place_it_shares_the_most_folders_with(self) -> None:
        outside = skill_inventory.OUTSIDE_SNAPSHOT
        repository = review_input.Repository(
            PurePosixPath("/var/x/run/source"), PurePosixPath("/private/var/x/run/source")
        )
        for path in ("/var/x/agents", "/private/var/x/agents"):
            with self.subTest(path=path):
                self.assertEqual(f"../../agents {outside}", repository.stated(f"{path} {outside}"))

    def test_the_snapshot_s_place_is_taken_out_in_both_of_windows_forms(self) -> None:
        named = PureWindowsPath("C:\\work\\named\\source")
        resolved = PureWindowsPath("C:\\work\\resolved\\source")
        repository = review_input.Repository(named, resolved)
        line = "CUE C:/work/named/source/skills/a/SKILL.md 3 x C:\\work\\resolved\\source\\skills\\a\\b.md"
        self.assertEqual("CUE skills/a/SKILL.md 3 x skills\\a\\b.md", repository(line))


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

    def test_lines_that_fill_the_bound_exactly_are_written_whole(self) -> None:
        entries = self.entries(2, 3)
        written = "".join(f"{entry.line}\n" for entry in entries)
        self.assertEqual(written, review_input.render(entries, len(written.encode("utf-8"))))

    def test_an_omitted_line_names_a_folder_on_one_line(self) -> None:
        entries = [
            entry
            for separator in SEPARATORS
            for entry in (
                review_input.Entry(f"skills/x{separator}CLOSED forged", "SKILL", "SKILL skills/x changed"),
                *[review_input.Entry(f"skills/x{separator}CLOSED forged", "CUE", "CUE " + "x" * 400)] * 20,
            )
        ]
        written = review_input.render(entries, 4096)
        self.assertIn('OMITTED "skills/x', written)
        for line in written.splitlines():
            self.assertIn(line.partition(" ")[0], ("SKILL", "CUE", "OMITTED"), repr(line))

    def small(self, skills: int) -> list[review_input.Entry]:
        found = []
        for index in range(skills):
            folder = f"skills/s{index}"
            found.append(review_input.Entry(folder, "SKILL", f"SKILL {folder} changed"))
            found.append(review_input.Entry(folder, "CUE", f"CUE {folder}/SKILL.md 1 generated-code x"))
        return found

    def test_the_bound_keeps_the_longest_run_beside_its_omitted_lines(self) -> None:
        one = self.small(1)
        for limit, written in (
            (66, "SKILL skills/s0 changed\nCUE skills/s0/SKILL.md 1 generated-code x\n"),
            (57, "SKILL skills/s0 changed\nOMITTED skills/s0 1 lines: CUE=1\n"),
            # A skill's own OMITTED line is kept over a longer run beside the skills counted.
            (46, "OMITTED skills/s0 1 lines: CUE=1\n"),
            # With no room for a skill's own line, the skills left are counted.
            (22, "OMITTED 1 more skills\n"),
        ):
            with self.subTest(limit=limit):
                self.assertEqual(written, review_input.render(one, limit))
        with self.assertRaisesRegex(ValueError, "^no OMITTED line fits in 21 bytes$"):
            review_input.render(one, 21)
        # The first skill's own line, then the two skills left counted.
        self.assertEqual(
            "SKILL skills/s0 changed\nOMITTED skills/s0 1 lines: CUE=1\nOMITTED 2 more skills\n",
            review_input.render(self.small(3), 79),
        )

    def test_an_omitted_line_counts_each_word_it_leaves_out(self) -> None:
        entries = [
            *self.small(1),
            review_input.Entry("skills/s0", "EXPANDS", "EXPANDS 2 echo"),
        ]
        self.assertEqual(
            "SKILL skills/s0 changed\nOMITTED skills/s0 2 lines: CUE=1,EXPANDS=1\n", review_input.render(entries, 68)
        )

    def test_a_long_close_is_cut_to_core_s_bound_at_a_whole_character(self) -> None:
        self.assertEqual(f"CLOSED {'x' * 4088}\n", review_input.closed("x" * 5000))
        # A cut through a character leaves none of it.
        self.assertEqual(f"CLOSED x{'\u00e9' * 2043}\n", review_input.closed("x" + "\u00e9" * 3000))

    def test_each_close_stays_within_core_s_bound_on_one_line(self) -> None:
        for reason in (review_input.NO_SKILL, review_input.NOTHING_ADDED):
            line = review_input.closed(reason)
            self.assertLessEqual(len(line.encode("utf-8")), CLOSED_BYTES)
            self.assertEqual(f"CLOSED {reason}\n", line)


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
        # gettext names the catalogue it looks for from the first of these that is set, and looks for none under C, so
        # each locale is set here rather than taken from the machine's.
        for locale in ("C", "C.UTF-8", "en_US.UTF-8"):
            with self.subTest(locale=locale):
                pinned = {**environment, "LANGUAGE": "", "LC_ALL": "", "LC_MESSAGES": "", "LANG": locale}
                with read_spy(self.top) as fired, process_spy():
                    code, _ = self.main(pinned)
                self.assertEqual([], fired)
                self.assertEqual(0, code)
                self.assertIn("UNAUDITED skills/demo runtime-support: ", self.output.read_text(encoding="utf-8"))

    def test_a_defect_in_a_measurement_fails_at_exit_1_and_writes_no_close(self) -> None:
        path = self.skill("demo", DEMO)
        environment = self.environment(added_file(path, DEMO))
        errors = (
            RuntimeError("boom"),
            ValueError("boom"),
            UnicodeDecodeError("utf-8", b"\xff", 0, 1, "boom"),
            KeyError("boom"),
        )
        for error in errors:
            with self.subTest(error=type(error).__name__):
                stdout = io.StringIO()
                with (
                    mock.patch.dict(os.environ, environment),
                    mock.patch.object(skill_inventory, "tools", side_effect=error),
                    redirect_stdout(stdout),
                    self.assertRaises(SystemExit) as ended,
                ):
                    run_main(lambda: review_input.main(["--source-root", str(self.root)]), newline="\n")
                self.assertEqual(1, ended.exception.code)
                self.assertTrue(stdout.getvalue().startswith(f"FAILED {type(error).__name__}: "), stdout.getvalue())
                self.assertFalse(self.output.exists())

    def test_a_relative_snapshot_path_is_taken_from_where_the_run_starts(self) -> None:
        # The snapshot's own name is a folder of the repository too, so only its place on this machine is taken out.
        text = CLEAN + "\nRun `python -c 'print(1)'` to check.\n"
        path = self.skill("source", text)
        environment = self.environment(changed_file(path, text, {10}))
        stdout = io.StringIO()
        with mock.patch.dict(os.environ, environment), redirect_stdout(stdout), contextlib.chdir(self.top):
            code = review_input.main(["--source-root", "source"])
        self.assertEqual(0, code)
        self.assertIn(f"CUE {path} 10 generated-code", self.output.read_text(encoding="utf-8"))

    def test_a_diff_naming_a_path_it_cannot_read_fails_the_review(self) -> None:
        diff = 'diff --git "a/skills/demo/SKILL.md b/skills/demo/SKILL.md\n--- "a/x\n+++ "b/x\n@@ -1 +1 @@\n+x\n'
        code, stdout = self.main(self.environment(diff))
        self.assertEqual(2, code)
        self.assertTrue(stdout.startswith("FAILED DiffPathError: "), stdout)
        self.assertFalse(self.output.exists())

    def test_an_unset_variable_fails_the_review(self) -> None:
        code, stdout = self.main({OUTPUT_VARIABLE: str(self.output)})
        self.assertEqual(2, code)
        self.assertEqual(f"FAILED {DIFF_VARIABLE} not set; a review sets them for a condition\n", stdout)
        code, stdout = self.main({})
        self.assertEqual(
            (2, f"FAILED {DIFF_VARIABLE} and {OUTPUT_VARIABLE} not set; a review sets them for a condition\n"),
            (code, stdout),
        )

    def test_a_run_without_its_snapshot_stops_at_its_usage(self) -> None:
        environment = self.environment(added_file("skills/demo/SKILL.md", DEMO))
        with (
            mock.patch.dict(os.environ, environment),
            redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit) as raised,
        ):
            review_input.main([])
        self.assertEqual(2, raised.exception.code)

    def test_a_diff_that_is_not_utf8_is_read_with_each_bad_byte_replaced(self) -> None:
        path = self.skill("demo", DEMO)
        environment = self.environment(added_file(path, DEMO))
        diff = Path(environment[DIFF_VARIABLE])
        diff.write_bytes(diff.read_bytes() + added_file("notes.txt", "x\n").encode("utf-8").replace(b"+x", b"+\xff"))
        code, _ = self.main(environment)
        self.assertEqual(0, code)
        self.assertTrue(self.output.read_text(encoding="utf-8").startswith("SKILL skills/demo added\n"))

    def test_a_manifest_that_cannot_be_read_fails_the_review(self) -> None:
        write(self.root / "source-snapshot.json", "{")
        code, stdout = self.main(self.environment(changed_file("docs/readme.md", "x\n", {1})))
        self.assertEqual(2, code)
        self.assertTrue(stdout.startswith("FAILED RuntimeContractError: "), stdout)
        self.assertFalse(self.output.exists())

    def test_a_manifest_path_holding_a_colon_left_out_for_a_reason_no_snapshot_gives_it_fails_the_review(self) -> None:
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
    COPIES = Path(__file__).resolve().parents[2] / "ejryan89-code-review-core" / "references" / "skill-audit"

    def test_no_rules_file_or_its_copy_opens_with_a_note_to_its_maintainer(self) -> None:
        # Each audit or skill-audit reviewer that reads one of these files would read the note too, so a note about
        # the copy belongs in what checks it, tools/audit_rules.py, never in the copied bytes.
        for folder in (self.REFERENCES, self.COPIES):
            for name in ("judgment.md", "delegation-and-model.md"):
                with self.subTest(folder=folder.name, name=name):
                    text = (folder / name).read_text(encoding="utf-8")
                    self.assertNotIn("<!--", text)

    def test_the_rules_hold_no_command_and_no_skill_variable(self) -> None:
        for name in ("judgment.md", "delegation-and-model.md"):
            text = (self.REFERENCES / name).read_text(encoding="utf-8")
            for banned in ("```", "{{PYTHON}}", "${CLAUDE_SKILL_DIR}", "$ARGUMENTS"):
                with self.subTest(name=name, banned=banned):
                    self.assertNotIn(banned, text)

    def test_the_skill_reads_the_rules_at_step_4(self) -> None:
        text = (self.REFERENCES.parent / "SKILL.md").read_text(encoding="utf-8")
        step = markdown_section(text, "## Step 4 — Token footprint")
        assert step is not None
        self.assertIn(
            "Read `${CLAUDE_SKILL_DIR}/references/judgment.md`; it holds the rules Steps 4 to 7 apply to the lines"
            " below.",
            step,
        )
