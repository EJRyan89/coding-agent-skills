from __future__ import annotations

import errno
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, override
from unittest import mock

import doc_passages
from conditions import read_files, snapshot_exclusions

SCRIPT = Path(__file__).resolve().parent / "doc_passages.py"
# A copy block as code-review-core's files_diff writes one GitHub's files API lists as copied, with no patch.
COPY = "diff --git a/tools/a.py b/tools/b.py\ncopy from tools/a.py\ncopy to tools/b.py\n"


def changed(path: str, *hunks: tuple[str, list[str]]) -> str:
    """A diff of one changed file, each hunk its header's context and its lines with their markers."""
    text = f"diff --git a/{path} b/{path}\nindex 1111111..2222222 100644\n--- a/{path}\n+++ b/{path}\n"
    for number, (context, lines) in enumerate(hunks):
        start = 10 * number + 1
        added = sum(1 for line in lines if not line.startswith("-"))
        removed = sum(1 for line in lines if not line.startswith("+"))
        text += f"@@ -{start},{removed} +{start},{added} @@{' ' + context if context else ''}\n"
        text += "".join(f"{line}\n" for line in lines)
    return text


class UnitTests(unittest.TestCase):
    def test_a_document_splits_into_headings_rows_items_paragraphs_and_fenced_blocks(self) -> None:
        text = (
            "# Title\n\nA paragraph\nthat wraps.\n\n- An item\n  that wraps.\n- Another item.\n\n"
            "| A | B |\n| --- | :-: |\n| one | two |\n\n```bash\nrun it\nthen stop\n```\n"
        )
        self.assertEqual(
            [
                (1, "# Title", False),
                (3, "A paragraph\nthat wraps.", False),
                (6, "- An item\n  that wraps.", False),
                (8, "- Another item.", False),
                (10, "| A | B |", False),
                (12, "| one | two |", False),
                # A code block keeps its lines, one to a line.
                (15, "run it\nthen stop", True),
            ],
            [(unit.line, unit.text, unit.code) for unit in doc_passages.units(text)],
        )

    def test_block_rules_are_read_as_commonmark_reads_them(self) -> None:
        # A no-break space or an Arabic-Indic digit opens no list item, `#tag` is no heading, and a fence inside a
        # blockquote or a list item is a fenced block whose closer ends it.
        text = (
            "Text\n-\u00a0dash\n\u0661. digit\n#tag\n\n> ```\n> quoted\n> ```\nAfter quote.\n\n- ```\n  listed\n  ```\n"
        )
        self.assertEqual(
            [
                (1, "Text\n-\u00a0dash\n\u0661. digit\n#tag", False),
                (7, "quoted", True),
                (9, "After quote.", False),
                (12, "  listed", True),
            ],
            [(unit.line, unit.text, unit.code) for unit in doc_passages.units(text)],
        )

    def test_units_split_as_every_markdown_block_reader_splits_them(self) -> None:
        # The documents every reader of Markdown's blocks splits alike, through markdown_sections' `blocks`: a quote
        # and a thematic break end a paragraph, a `1.` item interrupts one and a `2.` line continues it, and indented
        # code is a code block.
        for text, expected in (
            ("Text.\n> quoted\n", [(1, "Text.", False), (2, "> quoted", False)]),
            ("Text.\n***\nMore.\n", [(1, "Text.", False), (3, "More.", False)]),
            ("Text.\n1. first\n", [(1, "Text.", False), (2, "1. first", False)]),
            ("Text.\n2. second\n", [(1, "Text.\n2. second", False)]),
            ("Text.\n\n    code\n", [(1, "Text.", False), (3, "    code", True)]),
            (
                "1. Run it.\n\n   It prints.\n2. Then stop.\n",
                [(1, "1. Run it.", False), (3, "It prints.", False), (4, "2. Then stop.", False)],
            ),
        ):
            with self.subTest(text=text):
                self.assertEqual(expected, [(unit.line, unit.text, unit.code) for unit in doc_passages.units(text)])

    def test_a_span_pairs_whole_backtick_runs_and_starts_at_its_text(self) -> None:
        # The double run, which no other matches, is text; the old reader paired its first backtick with the single
        # one after it, so it read "`a" and "c" as code rather than "b".
        [unit] = doc_passages.units("``a` b `c`\n")
        self.assertEqual([(4, "b")], unit.spans())

    def test_indented_code_names_a_module_as_a_fenced_block_does(self) -> None:
        name = doc_passages.Name("doc_passages", "module", doc_passages.Hunk("x.py", "@@", 1, 1))
        for text in ("Run it:\n\n    doc_passages.main()\n", "Run it:\n\n```\ndoc_passages.main()\n```\n"):
            with self.subTest(text=text):
                units = list(doc_passages.units(text))
                self.assertTrue(any(name.pattern().search(span) for unit in units for _, span in unit.spans()))


class ConditionTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "source root"
        self.root.mkdir()
        self.diff = Path(temporary.name) / "diff.patch"
        self.output = Path(temporary.name) / "passages.txt"

    def names(self, diff: str) -> list[doc_passages.Name]:
        """The names the condition looks for in a diff whose paths all stay in the snapshot, a copy's heads read from
        it."""
        files, refused = read_files(diff, self.root)
        self.assertEqual([], refused)
        return doc_passages.names_to_find(files, doc_passages.head_texts(snapshot_exclusions(self.root)))

    def document(self, path: str, text: str) -> None:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))

    def run_condition(self, diff: str, environment: dict[str, str] | None = None) -> tuple[int, str, str]:
        """The condition's exit status and stdout, run as a review runs it, and the file it wrote, or ""."""
        self.diff.write_bytes(diff.encode("utf-8"))
        given = (
            {"CODE_REVIEW_DIFF_FILE": str(self.diff), "CODE_REVIEW_CONDITION_OUTPUT": str(self.output)}
            if environment is None
            else environment
        )
        clean = {key: value for key, value in os.environ.items() if not key.startswith("CODE_REVIEW_")}
        finished = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--source-root", str(self.root)],
            env={**clean, **given},
            capture_output=True,
            check=False,
            timeout=120,
        )
        written = self.output.read_bytes().decode("utf-8") if self.output.exists() else ""
        return finished.returncode, finished.stdout.decode("utf-8"), written

    def test_a_changed_script_a_guide_names_gives_the_passage_and_its_hunk(self) -> None:
        self.document(
            "docs/guide.md",
            "# Guide\n\nAn introduction.\n\nAfter a change, run `python -B tools/skill_evals.py --write`\n"
            "and commit what it wrote.\n",
        )
        diff = changed("tools/skill_evals.py", ("", [" x = 1", "-y = 2", "+y = 3"]))
        self.assertEqual(
            (
                0,
                "PASSAGES 1 given=1 excluded=0\n",
                "PASSAGE docs/guide.md:5 names skill_evals.py (script in tools/skill_evals.py), hunk @@ -1,2 +1,2 @@ "
                "at new lines 1-2\n"
                "After a change, run `python -B tools/skill_evals.py --write`\nand commit what it wrote.\n",
            ),
            self.run_condition(diff),
        )

    def test_a_changed_function_the_contract_names_gives_its_table_row(self) -> None:
        self.document(
            "docs/code-review-operations-contract.md",
            "| Field | Meaning |\n| --- | --- |\n"
            "| `when` | Run by `evaluate_condition`, which kills it at a limit. |\n",
        )
        self.document("README.md", "# Readme\n\nNothing about it.\n")
        diff = changed(
            "skills/ejryan89-code-review-core/scripts/review_specialists.py",
            (
                "def evaluate_condition(reviewer_root: Path) -> bool:",
                ["     path = 1", "-    return True", "+    return 0"],
            ),
        )
        code, out, written = self.run_condition(diff)
        self.assertEqual((0, "PASSAGES 1 given=1 excluded=0\n"), (code, out))
        self.assertEqual(
            "PASSAGE docs/code-review-operations-contract.md:3 names evaluate_condition (function in "
            "skills/ejryan89-code-review-core/scripts/review_specialists.py), hunk @@ -1,2 +1,2 @@ at new lines 1-2\n"
            "| `when` | Run by `evaluate_condition`, which kills it at a limit. |\n",
            written,
        )

    def test_a_definition_a_hunk_adds_or_removes_and_a_fenced_command_count(self) -> None:
        self.document("skills/demo/SKILL.md", "# Demo\n\n```bash\npython -B scripts/sweep.py --dry-run\n```\n")
        self.document("CLAUDE.md", "Call `sweep.Sweeper` to plan it.\n")
        diff = changed("skills/demo/scripts/sweep.py", ("", ["+class Sweeper:", "+    pass"]))
        code, out, written = self.run_condition(diff)
        self.assertEqual((0, "PASSAGES 2 given=2 excluded=0\n"), (code, out))
        self.assertIn("PASSAGE CLAUDE.md:1 names Sweeper (class in skills/demo/scripts/sweep.py)", written)
        self.assertIn("PASSAGE skills/demo/SKILL.md:4 names sweep.py (script in skills/demo/scripts/sweep.py)", written)

    def test_every_document_an_agent_or_a_user_acts_on_is_searched(self) -> None:
        # The top-level Markdown beside the README and the community files GitHub also reads from .github/, the agent
        # definitions, and the references a skill or a repository skill reads, at any depth below them, each name
        # scripts as the guides do.
        searched = [
            "SECURITY.md",
            ".github/CONTRIBUTING.md",
            "AGENTS.md",
            "agents/helper.md",
            "skills/demo/references/policy.md",
            "skills/demo/references/nested/policy.md",
            ".claude/skills/reviewer/references/brief.md",
        ]
        for path in searched:
            self.document(path, "# Notes\n\nRun `python -B tools/sweep.py` daily.\n")
        self.document("skills/demo/notes.md", "Run `python -B tools/sweep.py` daily.\n")
        diff = changed("tools/sweep.py", ("", ["-DAYS = 30", "+DAYS = 7"]))
        code, out, written = self.run_condition(diff)
        self.assertEqual((0, f"PASSAGES {len(searched)} given={len(searched)} excluded=0\n"), (code, out))
        self.assertEqual(
            sorted(f"{path}:3" for path in searched),
            sorted(line.split(" ", 2)[1] for line in written.splitlines() if line.startswith("PASSAGE ")),
        )

    def test_a_change_nothing_documents_closes_the_route_and_writes_nothing(self) -> None:
        self.document("docs/guide.md", "Run `python -B tools/other.py` first.\n")
        # A release's notes record what it shipped, so a name there is history, not a passage to keep current.
        self.document("docs/upgrade-notes.md", "Changed `tools/skill_evals.py`.\n")
        diff = changed("tools/skill_evals.py", ("def judge(record):", ["-    return 1", "+    return 2"]))
        self.assertEqual((1, "PASSAGES 0 given=0 excluded=0\n", ""), self.run_condition(diff))

    def exclude(self, excluded: object) -> None:
        """Write the snapshot manifest a review writes, recording `excluded` as the paths it leaves out."""
        manifest = {"schema_version": 1, "source_hashes": {}, "excluded_paths": excluded}
        (self.root / "source-snapshot.json").write_bytes(json.dumps(manifest).encode("utf-8"))

    def test_a_document_the_snapshot_leaves_out_opens_the_route_unsearched_and_listed_first(self) -> None:
        # The snapshot never holds an agent instruction document, so the condition cannot read whether one names the
        # change; it names each, rather than closing the route as though none did.
        self.document("docs/guide.md", "Run `python -B tools/other.py` first.\n")
        self.exclude(
            {
                ".claude/skills/demo/SKILL.md": "agent-instruction",
                ".claude/skills/demo/references/brief.md": "agent-instruction",
                ".claude/settings.json": "agent-instruction",
                "CLAUDE.md": "agent-instruction",
                "docs/huge.md": "file-size-limit",
                "docs/upgrade-notes.md": "configured",
                "tools/data.bin": "configured",
            }
        )
        diff = changed("tools/skill_evals.py", ("def judge(record):", ["-    return 1", "+    return 2"]))
        code, out, written = self.run_condition(diff)
        self.assertEqual((0, "PASSAGES 0 given=0 excluded=4\n"), (code, out))
        reason = "so no passage in it was searched; judge from the diff whether it may name what changed\n"
        self.assertEqual(
            f"EXCLUDED .claude/skills/demo/SKILL.md: the snapshot leaves it out (agent-instruction), {reason}"
            f"EXCLUDED .claude/skills/demo/references/brief.md: the snapshot leaves it out (agent-instruction), "
            f"{reason}"
            f"EXCLUDED CLAUDE.md: the snapshot leaves it out (agent-instruction), {reason}"
            f"EXCLUDED docs/huge.md: the snapshot leaves it out (file-size-limit), {reason}",
            written,
        )
        # A passage still follows the documents it could not search.
        self.document("docs/guide.md", "Then `judge` reads it.\n")
        code, out, written = self.run_condition(diff)
        self.assertEqual((0, "PASSAGES 1 given=1 excluded=4\n"), (code, out))
        self.assertIn(
            f"EXCLUDED docs/huge.md: the snapshot leaves it out (file-size-limit), {reason}\nPASSAGE ", written
        )
        # A diff that gives no name needs no document, read or not.
        self.output.unlink()
        self.assertEqual(
            (1, "PASSAGES 0 given=0 excluded=0\n", ""), self.run_condition(changed("data.json", ("", ["+{}"])))
        )

    def test_a_manifest_it_cannot_read_fails_the_review_rather_than_closing_the_route(self) -> None:
        self.document("docs/guide.md", "Run `python -B tools/other.py` first.\n")
        self.exclude(["CLAUDE.md"])
        diff = changed("tools/skill_evals.py", ("", ["+y = 3"]))
        self.assertEqual(
            (
                2,
                "FAILED MissingEvidence: the snapshot's source-snapshot.json records no excluded_paths mapping paths "
                "to reasons\n",
                "",
            ),
            self.run_condition(diff),
        )

    def test_a_name_that_is_also_a_common_word_matches_only_as_code(self) -> None:
        self.document(
            "docs/guide.md",
            "The hub stays on `main`, and you `run` it.\n\nRun the check before pushing: `python deploy.py check`.\n\n"
            "The service and service.py are described in prose only.\n",
        )
        diff = changed(
            "app/service.py",
            ("def main() -> int:", ["-    return 1", "+    return 0"]),
            ("", ["+def run():", "+    pass", "+def check():", "+    pass"]),
        )
        self.assertEqual((1, "PASSAGES 0 given=0 excluded=0\n", ""), self.run_condition(diff))
        self.document("docs/guide.md", "Its `check()` does it.\n")
        code, out, written = self.run_condition(diff)
        self.assertEqual((0, "PASSAGES 1 given=1 excluded=0\n"), (code, out))
        self.assertTrue(written.startswith("PASSAGE docs/guide.md:1 names check (function in app/service.py)"))

    def test_the_passages_are_bounded_and_the_rest_named(self) -> None:
        # Twenty passages at most, each cut to 1,200 characters around its name, so the file stays under the 32 KiB a
        # review gives a specialist.
        long = "x" * 3000
        for number in range(25):
            self.document(f"docs/guide-{number:02}.md", f"{long} `tools/skill_evals.py` {long}\n")
        code, out, written = self.run_condition(changed("tools/skill_evals.py", ("", ["+y = 3"])))
        self.assertEqual((0, "PASSAGES 25 given=20 excluded=0\n"), (code, out))
        self.assertEqual(20, written.count("\nPASSAGE ") + written.startswith("PASSAGE "))
        self.assertTrue(written.endswith("\nOMITTED 5 more passages past the first 20\n"), written[-200:])
        self.assertLess(len(written.encode("utf-8")), 32 * 1024)
        self.assertIn("…" + "x" * 10, written)

    def test_passages_are_taken_in_turn_from_each_name_the_rarest_first(self) -> None:
        # A script every command example names would fill the bound before the one passage a changed function has.
        self.document("docs/a.md", "".join(f"Line {n} runs `tools/skill_evals.py`.\n\n" for n in range(30)))
        self.document("docs/b.md", "Then `judge_record` reads it.\n")
        diff = changed("tools/skill_evals.py", ("def judge_record(record):", ["-    return 1", "+    return 2"]))
        code, out, written = self.run_condition(diff)
        self.assertEqual((0, "PASSAGES 31 given=20 excluded=0\n"), (code, out))
        self.assertTrue(
            written.startswith("PASSAGE docs/b.md:1 names judge_record (function in tools/skill_evals.py)"), written
        )

    def test_a_test_file_s_names_are_left_to_the_validation_that_holds_them(self) -> None:
        self.document("docs/contract.md", "Held by `test_specialists.py::test_route`, `test_route`.\n")
        diff = changed("tests/test_specialists.py", ("", ["+def test_route():", "+    pass"]))
        self.assertEqual((1, "PASSAGES 0 given=0 excluded=0\n", ""), self.run_condition(diff))

    def test_every_suite_name_validation_runs_is_left_out_and_another_script_is_not(self) -> None:
        for path in (
            "tests/test_run.sh",
            "tests/test-run.sh",
            "skills/x/scripts/check_test.py",
            "skills/x/scripts/check-test.ps1",
            "skills/x/scripts/a.test.sh",
        ):
            with self.subTest(path=path):
                self.assertEqual([], self.names(changed(path, ("", ["+def sweep_all():"]))))
        self.assertEqual(["contest.sh"], [name.text for name in self.names(changed("tools/contest.sh"))])

    def test_a_header_s_tab_and_quoting_are_not_part_of_the_path(self) -> None:
        diff = (
            "diff --git a/tools/report age.py b/tools/report age.py\n--- a/tools/report age.py\t\n"
            '+++ b/tools/report age.py\t\n@@ -1 +1 @@\n-DAYS = 30\n+DAYS = 7\ndiff --git "a/tools/r\\303\\251sum'
            '\\303\\251.sh" "b/tools/r\\303\\251sum\\303\\251.sh"\n--- "a/tools/r\\303\\251sum\\303\\251.sh"\n'
            '+++ "b/tools/r\\303\\251sum\\303\\251.sh"\n@@ -1 +1 @@\n-x=1\n+x=2\n'
        )
        self.assertEqual(
            [("report age.py", "script"), ("résumé.sh", "script"), ("report age", "module")],
            [(name.text, name.kind) for name in self.names(diff)],
        )

    def test_a_pure_rename_looks_for_the_old_names_and_the_new(self) -> None:
        self.document("docs/guide.md", "Run `python -B tools/old_name.py` first.\n")
        diff = (
            "diff --git a/tools/old_name.py b/tools/new_name.py\nsimilarity index 100%\n"
            "rename from tools/old_name.py\nrename to tools/new_name.py\n"
        )
        self.assertEqual(
            [
                ("new_name.py", "script", "tools/new_name.py", None),
                ("old_name.py", "script", "tools/new_name.py", "tools/old_name.py"),
                ("new_name", "module", "tools/new_name.py", None),
                ("old_name", "module", "tools/new_name.py", "tools/old_name.py"),
            ],
            [(name.text, name.kind, name.hunk.path, name.renamed_from) for name in self.names(diff)],
        )
        self.assertEqual(
            (
                0,
                "PASSAGES 1 given=1 excluded=0\nSTATEMENTS 1 given=1\n",
                # The line states the old path, which the sweep gives as well.
                "STATEMENT docs/guide.md:1 states path tools/old_name.py (removed from tools/new_name.py)\n"
                "Run `python -B tools/old_name.py` first.\n\n"
                "PASSAGE docs/guide.md:1 names old_name.py (script in tools/new_name.py, renamed from "
                "tools/old_name.py), hunk (no hunk) at new lines 0-0\nRun `python -B tools/old_name.py` first.\n",
            ),
            self.run_condition(diff),
        )

    def test_a_modified_script_with_no_hunk_gives_a_no_hunk_passage_with_no_rename(self) -> None:
        # documentation-drift.md lists each form that gives `(no hunk)`, besides a rename: among them a modified
        # script whose patch GitHub's files API left out, a block holding only its diff --git line, and a modified
        # binary script, which git writes on the checkout route.
        self.document("docs/guide.md", "Run `python -B tools/big.py` first.\n")
        omitted = "diff --git a/tools/big.py b/tools/big.py\n"
        binary = (
            "diff --git a/tools/big.py b/tools/big.py\nindex 1111111..2222222 100644\n"
            "Binary files a/tools/big.py and b/tools/big.py differ\n"
        )
        for diff in (omitted, binary):
            with self.subTest(diff=diff):
                self.assertEqual(
                    (
                        0,
                        "PASSAGES 1 given=1 excluded=0\n",
                        "PASSAGE docs/guide.md:1 names big.py (script in tools/big.py), hunk (no hunk) at new lines "
                        "0-0\nRun `python -B tools/big.py` first.\n",
                    ),
                    self.run_condition(diff),
                )

    def test_a_script_github_gives_no_patch_for_opens_the_route_naming_it(self) -> None:
        note = "GitHub gives no patch for this file's changed lines\n"
        self.document("docs/guide.md", "Run `report_tool.py`.\n")
        for path in ("tools/quiet_tool.py", "tools/new_tool.py", "tools/report_tool.py", "tests/test_quiet.py"):
            self.document(path, "x = 1\n")

        def line(path: str, where: str = "read it under SOURCE_ROOT") -> str:
            return (
                f'PATCH_LEFT_OUT "{path}": GitHub gives no patch for it, so only its file name was looked for; '
                f"{where}\n"
            )

        gone = "the change deletes it, so no line of it can be read"
        closed = "PASSAGES 0 given=0 excluded=0\n"
        for block, written in (
            ("a/tools/quiet_tool.py b/tools/quiet_tool.py\n", line("tools/quiet_tool.py")),
            (
                "a/tools/old_tool.py b/tools/new_tool.py\nrename from tools/old_tool.py\nrename to tools/new_tool.py\n",
                line("tools/new_tool.py"),
            ),
            # What a deleted script defined and printed went unread too.
            ("a/tools/gone_tool.py b/tools/gone_tool.py\ndeleted file mode 100644\n", line("tools/gone_tool.py", gone)),
        ):
            with self.subTest(block=block):
                self.assertEqual((0, closed, written), self.run_condition(f"diff --git {block}{note}"))
        status, stdout, written = self.run_condition(
            f"diff --git a/tools/report_tool.py b/tools/report_tool.py\n{note}"
        )
        self.assertEqual((0, "PASSAGES 1 given=1 excluded=0\n"), (status, stdout))
        self.assertTrue(
            written.startswith(line("tools/report_tool.py") + "\nPASSAGE docs/guide.md:1 names report_tool.py"), written
        )
        self.output.unlink()
        # A suite, a fixture, and a document give no name or statement but their path's; a copy is read whole.
        for closes in (
            "a/tests/test_quiet.py b/tests/test_quiet.py\n",
            "a/tests/fixtures/x.py b/tests/fixtures/x.py\n",
            "a/docs/guide.md b/docs/guide.md\n",
            "a/tools/quiet_tool.py b/tools/new_tool.py\ncopy from tools/quiet_tool.py\ncopy to tools/new_tool.py\n",
        ):
            with self.subTest(closes=closes):
                self.assertEqual((1, closed, ""), self.run_condition(f"diff --git {closes}{note}"))

    def test_a_copy_with_no_patch_looks_for_the_new_names(self) -> None:
        # As code-review-core's files_diff writes a copy GitHub's files API gives no patch for: only its copy lines
        # name it, so a reader of the rename lines alone passed over it.
        self.document("tools/longer_name.py", "x = 1\n")
        diff = (
            "diff --git a/tools/old_name.py b/tools/longer_name.py\n"
            "copy from tools/old_name.py\ncopy to tools/longer_name.py\n"
        )
        found = [(name.text, name.kind, name.hunk.path) for name in self.names(diff)]
        self.assertIn(("longer_name.py", "script", "tools/longer_name.py"), found)
        self.assertIn(("longer_name", "module", "tools/longer_name.py"), found)

    def test_a_copy_s_source_is_neither_removed_nor_renamed(self) -> None:
        # The source stays, so a document naming it has not drifted: no statement names it, and no passage calls the
        # copy a rename, whether or not GitHub gives the copy a patch.
        self.document("docs/guide.md", "Run `python -B tools/old_name.py` first.\n")
        self.document("tools/new_name.py", "x = 2\n")
        copy = (
            "diff --git a/tools/old_name.py b/tools/new_name.py\n"
            "copy from tools/old_name.py\ncopy to tools/new_name.py\n"
        )
        for diff in (
            copy,
            copy + "--- a/tools/old_name.py\n+++ b/tools/new_name.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n",
        ):
            with self.subTest(diff=diff):
                self.assertEqual(
                    [None, None], [name.renamed_from for name in self.names(diff) if name.kind != "function"]
                )
                self.assertEqual((1, "PASSAGES 0 given=0 excluded=0\n", ""), self.run_condition(diff))

    def test_a_copy_s_definitions_are_read_whole_so_one_it_keeps_from_its_source_is_named(self) -> None:
        # The files-API route writes a copy as git's copy block, whose hunk holds only its changes against its source;
        # the checkout route gives the same file as an added one, every line added, and names run_check.
        self.document("docs/guide.md", "Call `run_check` to check.\n")
        self.document("tools/b.py", "def run_check(check):\n    return 0\nX = 2\n")
        diff = COPY + (
            "--- a/tools/a.py\n+++ b/tools/b.py\n@@ -1,3 +1,3 @@\n def run_check(check):\n     return 0\n"
            "-X = 1\n+X = 2\n"
        )
        self.assertEqual(
            (
                0,
                "PASSAGES 1 given=1 excluded=0\n",
                "PASSAGE docs/guide.md:1 names run_check (function in tools/b.py, copied from tools/a.py), hunk "
                "@@ -1,3 +1,3 @@ at new lines 1-3\nCall `run_check` to check.\n",
            ),
            self.run_condition(diff),
        )

    def test_a_copy_s_definition_no_hunk_holds_is_named_with_hunk_none_at_its_own_line(self) -> None:
        # Whether GitHub gives the copy a patch or not, a definition outside its hunks has no added line in the diff.
        self.document("docs/guide.md", "Build a `Checker` first.\n")
        self.document("tools/b.py", "X = 2\n\n\nclass Checker:\n    pass\n")
        patched = COPY + "--- a/tools/a.py\n+++ b/tools/b.py\n@@ -1 +1 @@\n-X = 1\n+X = 2\n"
        for diff in (COPY, patched):
            with self.subTest(diff=diff):
                self.assertEqual(
                    (
                        0,
                        "PASSAGES 1 given=1 excluded=0\n",
                        "PASSAGE docs/guide.md:1 names Checker (class in tools/b.py, copied from tools/a.py), "
                        "hunk none at new lines 4-4\nBuild a `Checker` first.\n",
                    ),
                    self.run_condition(diff),
                )

    def test_a_copy_s_definition_after_a_lone_cr_is_named_at_the_line_git_numbers(self) -> None:
        # A lone CR ends a line where Python reads it, so the copy is read line by line at it, but git numbers lines at
        # LF alone: the class is on git's line 3, the fourth line read. A hunk none at its line names that line.
        self.document("docs/guide.md", "Build a `Checker` first.\n")
        self.document("tools/b.py", "X = 2\rY = 3\n\nclass Checker:\n    pass\n")
        self.assertEqual(
            (
                0,
                "PASSAGES 1 given=1 excluded=0\n",
                "PASSAGE docs/guide.md:1 names Checker (class in tools/b.py, copied from tools/a.py), "
                "hunk none at new lines 3-3\nBuild a `Checker` first.\n",
            ),
            self.run_condition(COPY),
        )

    def test_a_copy_in_an_agent_folder_is_read_where_the_snapshot_holds_it(self) -> None:
        # The snapshot holds a code file kept in an agent folder at a path naming no agent folder, which its manifest
        # records, and never at its own path, so the copy's definitions are read there.
        copied = ".claude/skills/demo/scripts/b.py"
        held = "source-snapshot-text/dot-claude/skills/demo/scripts/b.py"
        self.document("docs/guide.md", "Build a `Checker` first.\n")
        self.document(held, "X = 2\n\n\nclass Checker:\n    pass\n")
        manifest = {"schema_version": 1, "source_hashes": {}, "excluded_paths": {}, "held": {copied: held}}
        (self.root / "source-snapshot.json").write_bytes(json.dumps(manifest).encode("utf-8"))
        diff = f"diff --git a/tools/a.py b/{copied}\ncopy from tools/a.py\ncopy to {copied}\n"
        self.assertEqual(
            (
                0,
                "PASSAGES 1 given=1 excluded=0\n",
                f"PASSAGE docs/guide.md:1 names Checker (class in {copied}, copied from tools/a.py), "
                "hunk none at new lines 4-4\nBuild a `Checker` first.\n",
            ),
            self.run_condition(diff),
        )

    def test_a_copy_s_definition_on_its_hunk_s_last_line_is_named_with_that_hunk(self) -> None:
        # A context line ends the hunk, so no added or removed line names the definition; the whole read still finds
        # the hunk that holds its line, the last one included.
        self.document("docs/guide.md", "Call `run_check` to check.\n")
        self.document("tools/b.py", "X = 2\ndef run_check():\n")
        diff = COPY + "--- a/tools/a.py\n+++ b/tools/b.py\n@@ -1,2 +1,2 @@\n-X = 1\n+X = 2\n def run_check():\n"
        self.assertEqual(
            (
                0,
                "PASSAGES 1 given=1 excluded=0\n",
                "PASSAGE docs/guide.md:1 names run_check (function in tools/b.py, copied from tools/a.py), hunk "
                "@@ -1,2 +1,2 @@ at new lines 1-2\nCall `run_check` to check.\n",
            ),
            self.run_condition(diff),
        )

    def test_each_copy_the_snapshot_leaves_out_gets_its_line_after_a_copy_read_otherwise(self) -> None:
        # A copy whose definitions are no names, listed first, does not end the search for the excluded copies after
        # it, and each excluded copy's line is written whole, one after another.
        self.document("docs/guide.md", "Call `run_check` to check.\n")
        self.exclude({".claude/skills/demo/scripts/b.py": "agent-instruction", ".claude/skills/demo/scripts/c.py": "x"})
        diff = "diff --git a/tools/a.sh b/tools/b.sh\ncopy from tools/a.sh\ncopy to tools/b.sh\n" + "".join(
            f"diff --git a/.claude/skills/demo/scripts/a.py b/.claude/skills/demo/scripts/{name}.py\n"
            f"copy from .claude/skills/demo/scripts/a.py\ncopy to .claude/skills/demo/scripts/{name}.py\n"
            for name in ("b", "c")
        )
        self.assertEqual(
            (
                0,
                "PASSAGES 0 given=0 excluded=0\nCOPIES 2\n",
                "".join(
                    f"COPY .claude/skills/demo/scripts/{name}.py copied from .claude/skills/demo/scripts/a.py: the "
                    f"snapshot leaves it out ({reason}), and the diff gives no patch for it, so no function or class "
                    "in it was looked for; judge from the diff whether a document may name one\n"
                    for name, reason in (("b", "agent-instruction"), ("c", "x"))
                ),
            ),
            self.run_condition(diff),
        )

    def test_a_copy_gives_the_definitions_an_added_file_gives_on_the_checkout_route(self) -> None:
        # The routes agree: the checkout route's diff gives a copy as an added file, every line added. A nested
        # definition is no top-level one on either route, and a definition the copy's hunk removes stays named.
        text = (
            "import os\n\n\ndef run_check(check):\n    def inner_step():\n        pass\n\n\nclass Checker:\n    pass\n"
        )
        self.document("tools/b.py", text)
        lines = text.removesuffix("\n").split("\n")
        added = (
            "diff --git a/tools/b.py b/tools/b.py\nnew file mode 100644\n--- /dev/null\n+++ b/tools/b.py\n"
            f"@@ -0,0 +1,{len(lines)} @@\n" + "".join(f"+{line}\n" for line in lines)
        )
        removing = COPY + "--- a/tools/a.py\n+++ b/tools/b.py\n@@ -1,2 +1,1 @@\n-def gone_step():\n import os\n"
        definitions = [(name.text, name.kind) for name in self.names(added) if name.kind in {"function", "class"}]
        self.assertEqual([("run_check", "function"), ("Checker", "class")], definitions)
        self.assertEqual(
            definitions, [(name.text, name.kind) for name in self.names(COPY) if name.kind in {"function", "class"}]
        )
        self.assertEqual(
            [("gone_step", "function"), *definitions],
            [(name.text, name.kind) for name in self.names(removing) if name.kind in {"function", "class"}],
        )

    def test_a_copy_the_snapshot_leaves_out_is_named_as_read_only_in_its_hunks_and_opens_the_route(self) -> None:
        self.document("docs/guide.md", "Call `run_check` to check.\n")
        self.exclude({".claude/skills/demo/scripts/b.py": "agent-instruction"})
        header = (
            "diff --git a/.claude/skills/demo/scripts/a.py b/.claude/skills/demo/scripts/b.py\n"
            "copy from .claude/skills/demo/scripts/a.py\ncopy to .claude/skills/demo/scripts/b.py\n"
        )
        patch = (
            "--- a/.claude/skills/demo/scripts/a.py\n+++ b/.claude/skills/demo/scripts/b.py\n"
            "@@ -1 +1 @@\n-X = 1\n+X = 2\n"
        )
        start = (
            "COPY .claude/skills/demo/scripts/b.py copied from .claude/skills/demo/scripts/a.py: the snapshot leaves "
            "it out (agent-instruction), "
        )
        for diff, looked in (
            (
                header + patch,
                "so only the functions and classes its hunks add, remove, or change were looked for, not those it "
                "keeps",
            ),
            (header, "and the diff gives no patch for it, so no function or class in it was looked for"),
        ):
            with self.subTest(diff=diff):
                self.assertEqual(
                    (
                        0,
                        "PASSAGES 0 given=0 excluded=0\nCOPIES 1\n",
                        f"{start}{looked}; judge from the diff whether a document may name one\n",
                    ),
                    self.run_condition(diff),
                )

    def test_a_copy_the_snapshot_lacks_unrecorded_fails_the_review(self) -> None:
        self.document("docs/guide.md", "Call `run_check` to check.\n")
        self.assertEqual(
            (
                2,
                'FAILED MissingEvidence: the snapshot holds no "tools/b.py", which the diff leaves at the head\n',
                "",
            ),
            self.run_condition(COPY),
        )

    def test_a_copy_whose_definitions_are_never_names_is_not_read(self) -> None:
        # A shell script's or a suite's definitions are no names on either route, so its head is never read: the
        # snapshot lacking it fails nothing, and the route closes as it would for the added file.
        self.document("docs/guide.md", "Call `run_check` to check.\n")
        for source, target in (("tools/a.sh", "tools/b.sh"), ("tools/test_a.py", "tools/test_b.py")):
            diff = f"diff --git a/{source} b/{target}\ncopy from {source}\ncopy to {target}\n"
            with self.subTest(target=target):
                self.assertEqual((1, "PASSAGES 0 given=0 excluded=0\n", ""), self.run_condition(diff))

    def test_a_copy_s_script_and_module_names_say_it_is_a_copy(self) -> None:
        # documentation-drift.md reads `, copied from` on a script or module name as marking the copy alone, whether or
        # not its definitions were read.
        self.document("docs/guide.md", "Run `tools/b.sh` first.\n\nThen call `new_name.report`.\n")
        self.document("tools/new_name.py", "x = 1\n")
        diff = (
            "diff --git a/tools/a.sh b/tools/b.sh\ncopy from tools/a.sh\ncopy to tools/b.sh\n"
            "diff --git a/tools/old_name.py b/tools/new_name.py\ncopy from tools/old_name.py\n"
            "copy to tools/new_name.py\n"
        )
        self.assertEqual(
            (
                0,
                "PASSAGES 2 given=2 excluded=0\n",
                "PASSAGE docs/guide.md:1 names b.sh (script in tools/b.sh, copied from tools/a.sh), hunk (no hunk) at "
                "new lines 0-0\nRun `tools/b.sh` first.\n\n"
                "PASSAGE docs/guide.md:3 names new_name (module in tools/new_name.py, copied from tools/old_name.py), "
                "hunk (no hunk) at new lines 0-0\nThen call `new_name.report`.\n",
            ),
            self.run_condition(diff),
        )

    def test_a_copy_the_snapshot_leaves_out_still_names_what_its_hunks_define_beside_its_copy_line(self) -> None:
        # documentation-drift.md has the reviewer judge such a passage by the diff, since the copy line says the copy
        # was read only in its hunks.
        self.document("docs/guide.md", "Call `run_check` to check.\n")
        self.exclude({".claude/skills/demo/scripts/b.py": "agent-instruction"})
        diff = (
            "diff --git a/.claude/skills/demo/scripts/a.py b/.claude/skills/demo/scripts/b.py\n"
            "copy from .claude/skills/demo/scripts/a.py\ncopy to .claude/skills/demo/scripts/b.py\n"
            "--- a/.claude/skills/demo/scripts/a.py\n+++ b/.claude/skills/demo/scripts/b.py\n"
            "@@ -1 +1,2 @@\n X = 1\n+def run_check():\n"
        )
        code, out, written = self.run_condition(diff)
        self.assertEqual((0, "PASSAGES 1 given=1 excluded=0\nCOPIES 1\n"), (code, out))
        self.assertTrue(written.startswith("COPY .claude/skills/demo/scripts/b.py copied from "), written)
        self.assertIn(
            "\n\nPASSAGE docs/guide.md:1 names run_check (function in .claude/skills/demo/scripts/b.py, copied from "
            ".claude/skills/demo/scripts/a.py), hunk @@ -1 +1,2 @@ at new lines 1-2\nCall `run_check` to check.\n",
            written,
        )

    def test_a_rename_with_an_edit_looks_for_the_old_names_with_the_edit_s_hunk(self) -> None:
        self.document("docs/guide.md", "The `old_name.report` call writes it.\n")
        diff = (
            "diff --git a/tools/old_name.py b/tools/new_name.py\nsimilarity index 90%\n"
            "rename from tools/old_name.py\nrename to tools/new_name.py\nindex 1111111..2222222 100644\n"
            "--- a/tools/old_name.py\n+++ b/tools/new_name.py\n@@ -3,2 +3,2 @@\n x = 1\n-y = 2\n+y = 3\n"
        )
        self.assertEqual(
            ["new_name.py", "old_name.py", "new_name", "old_name"], [name.text for name in self.names(diff)]
        )
        self.assertEqual(
            (
                0,
                "PASSAGES 1 given=1 excluded=0\n",
                "PASSAGE docs/guide.md:1 names old_name (module in tools/new_name.py, renamed from "
                "tools/old_name.py), hunk @@ -3,2 +3,2 @@ at new lines 3-4\nThe `old_name.report` call writes it.\n",
            ),
            self.run_condition(diff),
        )

    def removal(self) -> str:
        """A diff that renames a script's option, a word it prints, and a function, and drops an exit code, with the
        script's new text in the snapshot."""
        self.document(
            "tools/sweep.py",
            'Exit status:\n  0  done\ndef run_checks():\n    print("UNFINISHED")\n    parser.add_argument("--check")\n',
        )
        return changed(
            "tools/sweep.py",
            (
                "",
                [
                    " Exit status:",
                    "   0  done",
                    "-  3  a timeout",
                    "-def run_check():",
                    "+def run_checks():",
                    '-    print("NOT_READY")',
                    '+    print("UNFINISHED")',
                    '-    parser.add_argument("--dry-run")',
                    '+    parser.add_argument("--check")',
                ],
            ),
        )

    def test_a_document_line_still_stating_what_the_change_removed_opens_the_route(self) -> None:
        self.document(
            "docs/guide.md",
            "# Sweeping\n\nRun sweep.py with --dry-run first.\n\nIt prints NOT_READY when work is left.\n\n"
            "It exits 3 on a timeout.\n\nCall run_check for one path.\n",
        )
        code, out, written = self.run_condition(self.removal())
        self.assertEqual((0, "PASSAGES 0 given=0 excluded=0\nSTATEMENTS 4 given=4\n"), (code, out))
        self.assertEqual(
            "STATEMENT docs/guide.md:3 states option --dry-run (removed from tools/sweep.py)\n"
            "Run sweep.py with --dry-run first.\n\n"
            "STATEMENT docs/guide.md:5 states word NOT_READY (removed from tools/sweep.py)\n"
            "It prints NOT_READY when work is left.\n\n"
            "STATEMENT docs/guide.md:7 states exit 3 (removed from tools/sweep.py)\nIt exits 3 on a timeout.\n\n"
            "STATEMENT docs/guide.md:9 states identifier run_check (removed from tools/sweep.py)\n"
            "Call run_check for one path.\n",
            written,
        )

    def test_a_passage_after_a_lone_cr_carries_the_line_git_numbers(self) -> None:
        self.document(
            "docs/guide.md",
            "# Guide\rAn introduction.\n\nAfter a change, run `python -B tools/skill_evals.py --write`\n",
        )
        diff = changed("tools/skill_evals.py", ("", [" x = 1", "-y = 2", "+y = 3"]))
        code, out, written = self.run_condition(diff)
        self.assertEqual((0, "PASSAGES 1 given=1 excluded=0\n"), (code, out))
        self.assertTrue(written.startswith("PASSAGE docs/guide.md:3 names skill_evals.py"), written)

    def test_a_passage_and_a_statement_after_a_lone_cr_carry_the_line_git_numbers(self) -> None:
        # The core quotes a cited line as git numbers it, at LF alone, so the line the condition names is that one.
        self.document(
            "docs/guide.md",
            "# Sweeping\rRun sweep.py with --dry-run first.\n\nIt prints NOT_READY when work is left.\n",
        )
        code, out, written = self.run_condition(self.removal())
        self.assertEqual((0, "PASSAGES 0 given=0 excluded=0\nSTATEMENTS 2 given=2\n"), (code, out))
        self.assertEqual(
            "STATEMENT docs/guide.md:1 states option --dry-run (removed from tools/sweep.py)\n"
            "Run sweep.py with --dry-run first.\n\n"
            "STATEMENT docs/guide.md:3 states word NOT_READY (removed from tools/sweep.py)\n"
            "It prints NOT_READY when work is left.\n",
            written,
        )
        # A line the pull request adds, numbered as the diff numbers it, line 3 here, states nothing.
        added = changed("docs/guide.md", ("", ["+It prints NOT_READY when work is left."]))
        self.assertIn("@@ -1,0 +1,1 @@", added)
        code, out, written = self.run_condition(self.removal() + added.replace("@@ -1,0 +1,1 @@", "@@ -2,0 +3,1 @@"))
        self.assertEqual((0, "PASSAGES 0 given=0 excluded=0\nSTATEMENTS 1 given=1\n"), (code, out))
        self.assertTrue(written.startswith("STATEMENT docs/guide.md:1 states option --dry-run"), written)

    def test_a_line_the_pull_request_adds_states_nothing_and_the_route_closes(self) -> None:
        self.document("docs/guide.md", "sweep.py no longer takes --dry-run.\n")
        diff = self.removal() + changed("docs/guide.md", ("", ["+sweep.py no longer takes --dry-run."]))
        self.assertEqual((1, "PASSAGES 0 given=0 excluded=0\n", ""), self.run_condition(diff))

    def test_a_changed_script_the_snapshot_leaves_out_gives_no_option_and_no_word(self) -> None:
        self.document("docs/guide.md", "Run sweep.py with --dry-run.\nIt prints NOT_READY.\nIt exits 3.\n")
        diff = self.removal()
        (self.root / "tools" / "sweep.py").unlink()
        self.exclude({"tools/sweep.py": "agent-instruction"})
        code, out, written = self.run_condition(diff)
        self.assertEqual((0, "PASSAGES 0 given=0 excluded=0\nSTATEMENTS 1 given=1\n"), (code, out))
        self.assertTrue(written.startswith("STATEMENT docs/guide.md:3 states exit 3 "), written)

    def test_a_changed_script_the_snapshot_lacks_unrecorded_fails_the_review(self) -> None:
        self.document("docs/guide.md", "Run sweep.py with --dry-run.\n")
        diff = self.removal()
        (self.root / "tools" / "sweep.py").unlink()
        self.assertEqual(
            (
                2,
                'FAILED MissingEvidence: the snapshot holds no "tools/sweep.py", which the diff leaves at the head\n',
                "",
            ),
            self.run_condition(diff),
        )

    def test_a_changed_script_the_snapshot_holds_as_a_folder_fails_the_review(self) -> None:
        self.document("docs/guide.md", "Run sweep.py with --dry-run.\n")
        diff = self.removal()
        (self.root / "tools" / "sweep.py").unlink()
        (self.root / "tools" / "sweep.py").mkdir()
        code, out, written = self.run_condition(diff)
        self.assertEqual((2, ""), (code, written))
        self.assertRegex(out, r'^FAILED MissingEvidence: the snapshot\'s "tools/sweep.py" ')

    def test_a_fixture_s_change_states_nothing(self) -> None:
        # A fixture is another repository's tree a review reads: what it stops printing is no statement of this one's.
        self.document("docs/fixtures.md", "planted.py prints PLANTED_WORD.\n")
        self.document("tests/fixtures/repo/tools/planted.py", 'print("OTHER_WORD")\n')
        diff = changed("tests/fixtures/repo/tools/planted.py", ("", ['-print("PLANTED_WORD")', '+print("OTHER_WORD")']))
        self.assertEqual((1, "PASSAGES 0 given=0 excluded=0\n", ""), self.run_condition(diff))

    def test_a_deleted_script_s_option_and_word_a_guide_keeps_are_named(self) -> None:
        # A deleted file has no head to read: its new text is empty, so each option and word it removed is gone.
        self.document("docs/guide.md", "Run sweep.py with --dry-run.\nIt prints NOT_READY.\n")
        diff = (
            "diff --git a/tools/sweep.py b/tools/sweep.py\ndeleted file mode 100644\n--- a/tools/sweep.py\n"
            '+++ /dev/null\n@@ -1,2 +0,0 @@\n-    parser.add_argument("--dry-run")\n-    print("NOT_READY")\n'
        )
        code, out, written = self.run_condition(diff)
        self.assertEqual((0, "PASSAGES 0 given=0 excluded=0\nSTATEMENTS 2 given=2\n"), (code, out))
        self.assertEqual(
            "STATEMENT docs/guide.md:1 states option --dry-run (removed from tools/sweep.py)\n"
            "Run sweep.py with --dry-run.\n\n"
            "STATEMENT docs/guide.md:2 states word NOT_READY (removed from tools/sweep.py)\nIt prints NOT_READY.\n",
            written,
        )

    def test_a_file_renamed_out_of_the_fixtures_states_nothing(self) -> None:
        # Its old side was a fixture, another repository's tree, so what it stopped printing is no statement here.
        self.document("docs/fixtures.md", "planted.py prints PLANTED_WORD.\n")
        self.document("tools/planted.py", 'print("OTHER_WORD")\n')
        diff = (
            "diff --git a/tests/fixtures/repo/tools/planted.py b/tools/planted.py\n"
            "rename from tests/fixtures/repo/tools/planted.py\nrename to tools/planted.py\n"
            "--- a/tests/fixtures/repo/tools/planted.py\n+++ b/tools/planted.py\n"
            '@@ -1 +1 @@\n-print("PLANTED_WORD")\n+print("OTHER_WORD")\n'
        )
        self.assertEqual((1, "PASSAGES 0 given=0 excluded=0\n", ""), self.run_condition(diff))

    def test_the_statements_are_bounded_and_the_rest_named(self) -> None:
        count = doc_passages.MAX_STATEMENTS + 2
        self.document("docs/guide.md", "".join(f"Call run_check, step {index}.\n" for index in range(count)))
        code, out, written = self.run_condition(self.removal())
        self.assertEqual(
            (0, f"PASSAGES 0 given=0 excluded=0\nSTATEMENTS {count} given={doc_passages.MAX_STATEMENTS}\n"),
            (code, out),
        )
        self.assertEqual(doc_passages.MAX_STATEMENTS, written.count("STATEMENT docs/guide.md:"))
        self.assertTrue(
            written.endswith(f"OMITTED 2 more statements past the first {doc_passages.MAX_STATEMENTS}\n"), written
        )

    def test_twenty_statements_are_given_whole_and_a_twenty_first_is_named_omitted(self) -> None:
        for count, omitted in ((20, ""), (21, "\nOMITTED 1 more statements past the first 20\n")):
            with self.subTest(count=count):
                self.document("docs/guide.md", "".join(f"Call run_check, step {index}.\n" for index in range(count)))
                code, out, written = self.run_condition(self.removal())
                self.assertEqual((0, f"PASSAGES 0 given=0 excluded=0\nSTATEMENTS {count} given=20\n"), (code, out))
                self.assertEqual(20, written.count("STATEMENT docs/guide.md:"))
                self.assertEqual(omitted, written[written.rindex("Call run_check, step") :].partition("\n")[2])

    def test_a_document_or_a_changed_script_that_is_not_utf_8_is_read_with_its_bad_bytes_replaced(self) -> None:
        diff = self.removal()
        with (self.root / "tools" / "sweep.py").open("ab") as script:
            script.write(b'    print("\xff")\n')
        (self.root / "docs").mkdir()
        (self.root / "docs" / "guide.md").write_bytes(b"Latin-1 \xe9t\xe9: call run_check for one path.\n")
        code, out, written = self.run_condition(diff)
        self.assertEqual((0, "PASSAGES 0 given=0 excluded=0\nSTATEMENTS 1 given=1\n"), (code, out))
        self.assertEqual(
            "STATEMENT docs/guide.md:1 states identifier run_check (removed from tools/sweep.py)\n"
            "Latin-1 �t�: call run_check for one path.\n",
            written,
        )

    def test_a_change_below_a_definition_the_hunk_holds_as_context_is_that_definition_s(self) -> None:
        # Git's header context is the last top-level line before the hunk's first line, so when the changed
        # function's def is among the hunk's leading context lines, the header names the function above it, which
        # the change does not touch.
        diff = (
            "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n"
            "@@ -10,6 +10,6 @@ def earlier_helper():\n def changed_function():\n-    a = 1\n+    a = 2\n"
        )
        self.assertEqual(
            [("changed_function", "function"), ("x.py", "script")],
            [(name.text, name.kind) for name in self.names(diff)],
        )
        # A change above the context def is still the header's function's, and a change after a second context
        # def is that def's alone.
        diff = (
            "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n"
            "@@ -10,8 +10,8 @@ def earlier_helper():\n-    b = 1\n+    b = 2\n \n def middle_function():\n"
            "     c = 3\n class Later:\n-    d = 4\n+    d = 5\n"
        )
        self.assertEqual(
            [("earlier_helper", "function"), ("Later", "class"), ("x.py", "script")],
            [(name.text, name.kind) for name in self.names(diff)],
        )

    def test_a_hunk_header_line_number_past_the_digit_limit_fails_the_review_naming_the_header(self) -> None:
        diff = changed("tools/report_tool.py", ("", ["+y = 2"])).replace("+1,1 @@", "+" + "9" * 5000 + ",1 @@")
        status, stdout, written = self.run_condition(diff)
        self.assertEqual((2, ""), (status, written))
        self.assertTrue(stdout.startswith("FAILED ValueError: the hunk header '@@ -1,0 +999"), stdout)
        self.assertNotIn("integer string conversion", stdout)
        # The count is held to the same reader.
        diff = changed("tools/report_tool.py", ("", ["+y = 2"])).replace("+1,1 @@", "+1," + "9" * 5000 + " @@")
        status, stdout, written = self.run_condition(diff)
        self.assertEqual((2, ""), (status, written))
        self.assertTrue(stdout.startswith("FAILED ValueError: the hunk header '@@ -1,0 +1,999"), stdout)

    def test_a_line_inside_a_hunk_is_content_however_it_begins(self) -> None:
        # An added `++ "x` line reads `+++ "x` and a removed `-- b/y` line reads `--- b/y`: neither is a header,
        # so neither is decoded nor names a file.
        diff = changed(
            "tools/quoted_text.py", ("", ['+++ "oops', "+++ b/tools/elsewhere.py", "--- a/tools/gone.py"])
        ) + changed("tools/next_tool.py", ("", ["+def write_all():"]))
        self.assertEqual(
            [
                ("write_all", "function"),
                ("quoted_text.py", "script"),
                ("next_tool.py", "script"),
                ("quoted_text", "module"),
                ("next_tool", "module"),
            ],
            [(name.text, name.kind) for name in self.names(diff)],
        )

    def test_a_changed_path_that_could_name_a_file_outside_the_snapshot_is_refused(self) -> None:
        self.document("docs/guide.md", "Run `outside.py` and `report_tool.py`.\n")
        for path in ("tools\\..\\..\\outside.py", "../outside.py", "C:/outside.py", "/outside.py"):
            quoted = '"b/' + path.replace("\\", "\\\\") + '"' if "\\" in path else f"b/{path}"
            section = f"diff --git a/x b/x\n--- a/x\n+++ {quoted}\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"
            refusal = (
                f"REFUSED {json.dumps(path)}: a path that could name a file outside the snapshot, so no name in it "
                "was looked for; judge it from the diff\n"
            )
            with self.subTest(path=path):
                status, stdout, written = self.run_condition(
                    section + changed("tools/report_tool.py", ("", ["+y = 2"]))
                )
                self.assertEqual((0, "PASSAGES 1 given=1 excluded=0\n"), (status, stdout))
                # The refusal is listed first in the file the reviewer reads, never on stdout, which no reader reads.
                self.assertTrue(written.startswith(refusal + "\nPASSAGE docs/guide.md:1 names report_tool.py"), written)
                # Alone, it still opens the route, so the route never closes over a file nothing looked in.
                self.assertEqual((0, "PASSAGES 0 given=0 excluded=0\n", refusal), self.run_condition(section))

    def test_a_refused_path_s_nearest_admitted_form_is_read_and_its_name_looked_for(self) -> None:
        # A name git allows on POSIX but the snapshot refuses opens the route; the same name without the refused
        # character is read as any other.
        self.document("docs/guide.md", "Run `why.py`.\n")
        for path, expected in (
            ("tools/why?.py", (0, "PASSAGES 0 given=0 excluded=0\n")),
            ("tools/why.py", (0, "PASSAGES 1 given=1 excluded=0\n")),
        ):
            with self.subTest(path=path):
                status, stdout, written = self.run_condition(changed(path, ("", ["+y = 2"])))
                self.assertEqual(expected, (status, stdout))
                self.assertEqual(path.endswith("?.py"), written.startswith(f"REFUSED {json.dumps(path)}"), written)

    def test_a_snapshot_it_cannot_read_fails_the_review_rather_than_closing_the_route(self) -> None:
        diff = changed("tools/skill_evals.py", ("def judge(record):", ["-    return 1", "+    return 2"]))
        # No document at all: the evidence is absent, not silent.
        code, out, written = self.run_condition(diff)
        self.assertEqual(
            (2, "FAILED MissingEvidence: the snapshot holds none of the documents the route searches\n", ""),
            (code, out, written),
        )
        # A diff that gives no name needs no document.
        self.assertEqual(
            (1, "PASSAGES 0 given=0 excluded=0\n", ""), self.run_condition(changed("data.json", ("", ["+{}"])))
        )
        self.root.rmdir()
        code, out, _ = self.run_condition(diff)
        self.assertEqual(2, code)
        self.assertEqual(f"FAILED MissingEvidence: the snapshot {json.dumps(self.root.as_posix())} is missing\n", out)

    def test_a_condition_run_without_its_inputs_fails_the_review(self) -> None:
        code, out, written = self.run_condition("", environment={})
        self.assertEqual(
            (
                2,
                "FAILED CODE_REVIEW_DIFF_FILE and CODE_REVIEW_CONDITION_OUTPUT not set; a review sets them for a "
                "condition\n",
                "",
            ),
            (code, out, written),
        )

    def test_an_unexpected_failure_fails_the_review_rather_than_closing_the_route(self) -> None:
        missing = {"CODE_REVIEW_DIFF_FILE": str(self.root / "absent.patch"), "CODE_REVIEW_CONDITION_OUTPUT": "x"}
        code, out, _ = self.run_condition("", environment=missing)
        self.assertEqual(2, code)
        self.assertTrue(out.startswith("FAILED FileNotFoundError: "), out)

    def test_a_folder_it_cannot_list_fails_the_search_rather_than_hiding_its_documents(self) -> None:
        # A glob matches nothing in a folder it cannot list, so the route would close over documents it never read.
        self.document("README.md", "# Readme\n")
        self.document("docs/guide.md", "Run `python -B tools/skill_evals.py` first.\n")
        folder = self.root / "docs"
        scandir = os.scandir

        def refused(path: Any = ".") -> Any:
            if isinstance(path, str | os.PathLike) and Path(path) == folder:
                raise PermissionError(errno.EACCES, "Permission denied", str(path))
            return scandir(path)

        with mock.patch.object(os, "scandir", refused), self.assertRaises(PermissionError) as raised:
            doc_passages.documents(self.root)
        self.assertEqual(str(folder), raised.exception.filename)
        listed = [relative for relative, _ in doc_passages.documents(self.root)]
        self.assertEqual(["README.md", "docs/guide.md"], listed)

    def test_a_folder_a_documents_glob_matches_is_passed_over_and_its_documents_still_searched(self) -> None:
        # A folder named like a document, such as `docs/archive.md`, is no document, but those below it are.
        self.document("docs/guide.md", "# Guide\n")
        self.document("docs/archive.md/old.md", "# Old\n")
        (self.root / "notes.md").mkdir()
        listed = [relative for relative, _ in doc_passages.documents(self.root)]
        self.assertEqual(["docs/archive.md/old.md", "docs/guide.md"], listed)

    @unittest.skipIf(
        sys.platform == "win32", "a symbolic link needs a privilege there, and only work on this repository runs this"
    )
    def test_a_link_to_a_folder_is_not_followed_into_its_documents(self) -> None:
        # A `**` step reaches the folders below, as a glob does, but never through a link out of the snapshot.
        self.document("docs/guide.md", "# Guide\n")
        outside = self.root.parent / "outside"
        outside.mkdir()
        (outside / "note.md").write_bytes(b"# Note\n")
        (self.root / "docs" / "linked").symlink_to(outside, target_is_directory=True)
        listed = [relative for relative, _ in doc_passages.documents(self.root)]
        self.assertEqual(["docs/guide.md"], listed)


def test_a_document_s_passages_end_where_commonmark_ends_a_line_and_are_numbered_as_git_numbers_lines() -> None:
    # A lone CR ends a line as LF does, so each heading is a passage of its own, but a passage is numbered at LF alone,
    # as git, the diff's hunks, and the code-review core's cited lines number it, so a finding can cite that line.
    units = [(unit.line, unit.text) for unit in doc_passages.units("# One\rtext\r\r# Two\r")]
    assert units == [(1, "# One"), (1, "text"), (1, "# Two")]
    units = [(unit.line, unit.text) for unit in doc_passages.units("# One\rtext\r\n\r\n# Two\n")]
    assert units == [(1, "# One"), (1, "text"), (3, "# Two")]
