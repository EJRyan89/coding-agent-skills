"""Regression tests for removed_statements.py: what a diff renames or removes, and which lines of a text still state
it."""

from __future__ import annotations

import sys
import tempfile
import unittest
from collections.abc import Mapping
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import removed_statements as statements
from unified_diff import FileDiff, read_files

ROOT = Path(tempfile.gettempdir())


def changed(path: str, lines: list[str], *, old: str | None = None, start: int = 1) -> str:
    """A diff of one file, its one hunk at `start`, each line with its marker; `old` names a renamed file's old path."""
    before = old or path
    header = f"diff --git a/{before} b/{path}\n"
    if old is not None:
        header += f"rename from {old}\nrename to {path}\n"
    header += f"--- a/{before}\n+++ b/{path}\n"
    removed = sum(1 for line in lines if not line.startswith("+"))
    added = sum(1 for line in lines if not line.startswith("-"))
    return header + f"@@ -{start},{removed} +{start},{added} @@\n" + "".join(f"{line}\n" for line in lines)


def deleted(path: str, lines: list[str]) -> str:
    return (
        f"diff --git a/{path} b/{path}\ndeleted file mode 100644\n--- a/{path}\n+++ /dev/null\n"
        f"@@ -1,{len(lines)} +0,0 @@\n" + "".join(f"-{line}\n" for line in lines)
    )


def found(diff: str, new_texts: Mapping[str, str | None] | None = None) -> list[tuple[str, str, str]]:
    """The statements the diff gives as (kind, text, source), each changed file's new text from `new_texts`, ""
    when it names none."""
    files, refused = read_files(diff, ROOT)
    assert not refused, refused
    texts = new_texts or {}

    def new_text(file: FileDiff) -> str | None:
        return "" if file.new is None else texts.get(file.path, "")

    return [(item.kind, item.text, item.source) for item in statements.statements(files, new_text)]


class ExtractionTests(unittest.TestCase):
    def test_a_renamed_option_is_its_old_spelling(self) -> None:
        diff = changed(
            "tools/sweep.py",
            ['-    parser.add_argument("--dry-run", action="store_true")', '+    parser.add_argument("--check")'],
        )
        self.assertEqual(
            [("option", "--dry-run", "tools/sweep.py")],
            found(diff, {"tools/sweep.py": 'parser.add_argument("--check")\n'}),
        )

    def test_an_option_the_new_text_still_quotes_is_no_statement(self) -> None:
        diff = changed(
            "tools/sweep.py",
            ["-    parser.add_argument('--dry-run')", "+    parser.add_argument('--dry-run', action='store_true')"],
        )
        self.assertEqual([], found(diff, {"tools/sweep.py": "parser.add_argument('--dry-run', action='store_true')\n"}))

    def test_an_option_the_script_passes_to_another_program_is_that_program_s(self) -> None:
        diff = changed("tools/sweep.py", ['-    git.output(["status", "--porcelain"])', "+    git.status()"])
        self.assertEqual([], found(diff, {"tools/sweep.py": "git.status()\n"}))

    def test_a_printed_word_the_script_no_longer_prints_is_a_statement(self) -> None:
        diff = changed(
            "skills/demo/scripts/run.py",
            ['-    print(f"NOT_READY {count}")', '+    print(f"UNFINISHED {count}")', "-    print('END')"],
        )
        self.assertEqual(
            [("word", "NOT_READY", "skills/demo/scripts/run.py")],
            found(diff, {"skills/demo/scripts/run.py": 'print(f"UNFINISHED {count}")\n'}),
        )

    def test_a_printed_word_of_four_letters_is_a_statement_and_one_of_three_is_not(self) -> None:
        diff = changed("tools/sweep.py", ['-    print("DONE")', '-    print("END")'])
        self.assertEqual([("word", "DONE", "tools/sweep.py")], found(diff))

    def test_a_word_printed_elsewhere_in_the_script_is_no_statement(self) -> None:
        diff = changed("tools/sweep.sh", ['-echo "FAILED $reason"', '+echo "FAILED: $reason"'])
        self.assertEqual([], found(diff, {"tools/sweep.sh": 'echo "FAILED: $reason"\n'}))

    def test_a_word_that_opens_no_string_is_no_statement(self) -> None:
        diff = changed("tools/sweep.py", ["-RUNNER_REMOTE = 1", "-    # READY when done", "+RUNNER_REMOTE = 2"])
        self.assertEqual([], found(diff))

    def test_an_exit_code_its_table_drops_is_a_statement_and_a_reworded_row_is_not(self) -> None:
        diff = changed(
            "tools/sweep.py",
            [
                " Exit status:",
                "   0  done",
                "-  1  a stale sample",
                "+  1  a stale or missing sample",
                "-  3  a timeout",
            ],
            start=3,
        )
        new = '"""Sweep.\n\nExit status:\n  0  done\n  1  a stale or missing sample\n'
        self.assertEqual([("exit", "3", "tools/sweep.py")], found(diff, {"tools/sweep.py": new}))

    def test_a_removed_numbered_row_outside_an_exit_table_is_no_exit_code(self) -> None:
        diff = changed(
            "tools/sweep.py",
            [
                " Steps:",
                "   1  read the tree",
                "-  2  read the tree, then write it",
                " ",
                " Exit status:",
                "   0  done",
            ],
            start=3,
        )
        new = '"""Sweep.\n\nSteps:\n  1  read the tree\n\nExit status:\n  0  done\n  1  a stale sample\n"""\n'
        self.assertEqual([], found(diff, {"tools/sweep.py": new}))

    def test_a_row_another_list_adds_keeps_no_code_its_exit_table_drops(self) -> None:
        diff = changed(
            "tools/sweep.py",
            [
                ' """Sweep.',
                " ",
                " Steps:",
                "   1  read",
                "+  3  then write it",
                " ",
                " Exit status:",
                "   0  done",
                "   1  a stale sample",
                "-  3  a timeout",
                ' """',
            ],
        )
        new = (
            '"""Sweep.\n\nSteps:\n  1  read\n  3  then write it\n\nExit status:\n  0  done\n  1  a stale sample\n"""\n'
        )
        self.assertEqual([("exit", "3", "tools/sweep.py")], found(diff, {"tools/sweep.py": new}))

    def test_an_exit_row_whose_heading_lies_above_its_hunk_is_read_in_its_table(self) -> None:
        diff = changed(
            "tools/sweep.py",
            ["   0  done", "   1  a stale sample", "   2  a bad argument", "-  3  a timeout", ' """'],
            start=4,
        )
        new = '"""Sweep.\n\nExit status:\n  0  done\n  1  a stale sample\n  2  a bad argument\n"""\n'
        self.assertEqual([("exit", "3", "tools/sweep.py")], found(diff, {"tools/sweep.py": new}))

    def test_a_hunk_with_no_context_that_keeps_no_line_is_placed_after_the_line_its_header_numbers(self) -> None:
        diff = (
            "diff --git a/tools/sweep.py b/tools/sweep.py\n--- a/tools/sweep.py\n+++ b/tools/sweep.py\n"
            "@@ -5 +4,0 @@\n-  3  a timeout\n"
        )
        new = '"""Sweep.\n\nExit status:\n  0  done\n"""\n'
        self.assertEqual([("exit", "3", "tools/sweep.py")], found(diff, {"tools/sweep.py": new}))

    def test_a_deleted_file_s_exit_rows_are_its_table_s_alone(self) -> None:
        diff = deleted(
            "tools/sweep.py", ['"""Sweep.', "", "Steps:", "  4  read", "", "Exit status:", "  0  done", '"""']
        )
        self.assertEqual([("path", "tools/sweep.py", "tools/sweep.py"), ("exit", "0", "tools/sweep.py")], found(diff))

    def test_without_a_new_text_its_diff_was_taken_against_an_exit_row_is_read_in_its_hunk_alone(self) -> None:
        # A new text that cannot be read, or that is not the one the hunks were taken against, is not read: a row
        # counts only under a heading its hunk shows, and a code an added row of that table gives is kept.
        shown = changed("tools/sweep.py", [" Exit status:", "   0  done", "-  3  a timeout"], start=3)
        hidden = changed("tools/sweep.py", ["   0  done", "-  3  a timeout"], start=4)
        moved = changed("tools/sweep.py", [" Exit status:", "-  3  a timeout", "+  3  a time-out"], start=3)
        for new in (None, '"""Sweep.\n\nSomething else:\n  0  done\n'):
            with self.subTest(new=new):
                self.assertEqual([("exit", "3", "tools/sweep.py")], found(shown, {"tools/sweep.py": new}))
                self.assertEqual([], found(hidden, {"tools/sweep.py": new}))
                self.assertEqual([], found(moved, {"tools/sweep.py": new}))

    def test_an_exit_row_whose_heading_lies_between_two_hunks_is_read_in_its_table(self) -> None:
        # The first hunk adds a step and the second removes a row; the heading lies in the lines between them, which
        # the new text gives.
        diff = (
            "diff --git a/tools/sweep.py b/tools/sweep.py\n--- a/tools/sweep.py\n+++ b/tools/sweep.py\n"
            "@@ -3,2 +3,3 @@\n Steps:\n   1  read\n+  2  write\n"
            '@@ -8,3 +9,2 @@\n   1  a stale sample\n-  3  a timeout\n """\n'
        )
        new = '"""Sweep.\n\nSteps:\n  1  read\n  2  write\n\nExit status:\n  0  done\n  1  a stale sample\n"""\n'
        self.assertEqual([("exit", "3", "tools/sweep.py")], found(diff, {"tools/sweep.py": new}))

    def test_hunks_whose_headers_overlap_are_read_alone(self) -> None:
        # The second hunk's header numbers a line the first already showed, so the new text is not the one the diff was
        # taken against, and its rows count only under a heading their own hunk shows, which the second shows none of.
        diff = (
            "diff --git a/tools/sweep.py b/tools/sweep.py\n--- a/tools/sweep.py\n+++ b/tools/sweep.py\n"
            "@@ -6,3 +7,3 @@\n Exit status:\n   0  done\n   1  a stale sample\n"
            '@@ -7,4 +8,3 @@\n   0  done\n   1  a stale sample\n-  3  a timeout\n """\n'
        )
        new = '"""Sweep.\n\nSteps:\n  1  read\n  2  write\n\nExit status:\n  0  done\n  1  a stale sample\n"""\n'
        self.assertEqual([], found(diff, {"tools/sweep.py": new}))

    def test_without_a_new_text_a_row_opening_the_next_hunk_is_no_row_of_the_table_ending_the_one_before(self) -> None:
        # Read from the hunks alone, the lines between two hunks are unknown, so a removed row the second hunk opens
        # with lies under no heading it shows, though the first hunk ends in an exit table.
        diff = (
            "diff --git a/tools/sweep.py b/tools/sweep.py\n--- a/tools/sweep.py\n+++ b/tools/sweep.py\n"
            "@@ -5,2 +5,2 @@\n Exit status:\n   0  done\n"
            '@@ -20,2 +20,1 @@\n-  3  a timeout\n """\n'
        )
        self.assertEqual([], found(diff, {"tools/sweep.py": None}))

    def test_a_removed_multi_part_definition_is_a_statement(self) -> None:
        diff = changed(
            "tools/sweep.py",
            [
                "-def run_check(check):",
                "-class FileDiff:",
                "-def render(found):",
                "-def _private_helper():",
                "-    def nested_helper():",
                "+def run_checks(checks):",
            ],
        )
        self.assertEqual(
            [("identifier", "run_check", "tools/sweep.py"), ("identifier", "FileDiff", "tools/sweep.py")], found(diff)
        )

    def test_a_definition_the_diff_adds_again_was_moved_not_removed(self) -> None:
        diff = changed("tools/sweep.py", ["-def run_check(check):", "-    return 0"]) + changed(
            "tools/checks.py", ["+def run_check(check):", "+    return 0"]
        )
        self.assertEqual([], found(diff))

    def test_a_deleted_or_renamed_file_s_old_path_is_a_statement(self) -> None:
        diff = deleted("docs/old-guide.md", ["# Old"]) + changed(
            "tools/new_name.py", ["-x = 1", "+x = 2"], old="tools/old_name.py"
        )
        self.assertEqual(
            [("path", "docs/old-guide.md", "docs/old-guide.md"), ("path", "tools/old_name.py", "tools/new_name.py")],
            found(diff),
        )

    def test_a_deleted_binary_or_empty_file_s_path_is_a_statement_though_git_writes_no_dash_line_for_it(self) -> None:
        diff = (
            "diff --git a/tools/empty.py b/tools/empty.py\ndeleted file mode 100644\nindex e69de29..0000000\n"
            "diff --git a/docs/logo.png b/docs/logo.png\ndeleted file mode 100644\nindex 1234567..0000000\n"
            "Binary files a/docs/logo.png and /dev/null differ\n"
        )
        self.assertEqual(
            [("path", "tools/empty.py", "tools/empty.py"), ("path", "docs/logo.png", "docs/logo.png")], found(diff)
        )

    def test_a_copy_removes_nothing_its_source_keeps(self) -> None:
        # The source stays, so neither its path nor a line the copy drops from it is gone from the repository.
        diff = (
            "diff --git a/tools/old_name.py b/tools/new_name.py\ncopy from tools/old_name.py\n"
            "copy to tools/new_name.py\n"
            "diff --git a/tools/sweep.py b/tools/sweep_copy.py\ncopy from tools/sweep.py\ncopy to tools/sweep_copy.py\n"
            "--- a/tools/sweep.py\n+++ b/tools/sweep_copy.py\n@@ -1,4 +1,1 @@\n-def run_check(check):\n"
            '-    parser.add_argument("--title-file")\n-    print("NOT_READY")\n+x = 1\n'
        )
        self.assertEqual([], found(diff))

    def test_a_suite_s_contents_are_left_out(self) -> None:
        diff = changed("tools/test_sweep.py", ['-    run("--dry-run")', "-def check_output_lines():"])
        self.assertEqual([], found(diff))

    def test_a_suite_in_a_nested_folder_is_left_out_by_its_file_name(self) -> None:
        self.assertEqual([], found(changed("tools/checks/test_sweep.py", ["-def check_output_lines():"])))

    def test_a_script_other_than_python_declares_no_option(self) -> None:
        diff = changed("tools/sweep.sh", ["-python -c 'parser.add_argument(\"--dry-run\")'"])
        self.assertEqual([], found(diff))

    def test_a_file_with_no_option_or_word_removed_leaves_the_next_file_s_read(self) -> None:
        diff = changed("tools/first.py", ["-def run_check():"]) + changed("tools/second.py", ['-    print("STALE")'])
        self.assertEqual(
            [("identifier", "run_check", "tools/first.py"), ("word", "STALE", "tools/second.py")], found(diff)
        )

    def test_a_new_text_it_cannot_read_gives_no_option_and_no_word(self) -> None:
        diff = changed(
            ".claude/skills/demo/scripts/run.py",
            [
                '-    parser.add_argument("--dry-run")',
                '-    print("NOT_READY")',
                "-def run_check():",
                "-Exit status:",
                "-  4  stale",
            ],
        )
        self.assertEqual(
            [
                ("identifier", "run_check", ".claude/skills/demo/scripts/run.py"),
                ("exit", "4", ".claude/skills/demo/scripts/run.py"),
            ],
            found(diff, {".claude/skills/demo/scripts/run.py": None}),
            "its exit codes come from its hunks alone",
        )

    def test_a_document_s_own_lines_give_only_its_path(self) -> None:
        diff = changed("docs/guide.md", ['-Run "--dry-run" first.', '-Prints "NOT_READY".', "-  2  usage"])
        self.assertEqual([], found(diff))

    def test_added_lines_are_numbered_as_the_new_text_numbers_them(self) -> None:
        diff = changed("docs/guide.md", [" one", "-two", "+deux", "\\ No newline at end of file", " three", "+four"])
        diff += "@@ -20,1 +21,2 @@\n x\n+y\n"
        files, _ = read_files(diff, ROOT)
        self.assertEqual({2: "deux", 4: "four", 22: "y"}, statements.added_lines(files[0]))


def stated(
    text: str, found: list[statements.Statement], skipped: frozenset[int] = frozenset()
) -> list[tuple[int, statements.Statement]]:
    """Each line `stated_at` finds, as its number and the statement it states."""
    return [(number, statement) for number, _, statement in statements.stated_at(text, found, skipped)]


class StatedTests(unittest.TestCase):
    def test_an_option_counts_only_in_a_text_that_names_its_script(self) -> None:
        option = statements.Statement("option", "--dry-run", "tools/sweep.py")
        self.assertEqual([(3, option)], stated("# Guide\n\nRun `sweep.py --dry-run` first.\n", [option]))
        self.assertEqual([], stated("Run `other.py --dry-run` first.\n", [option]))
        # A longer option is another option.
        self.assertEqual([], stated("Run `sweep.py --dry-run-all`.\n", [option]))

    def test_an_exit_code_counts_only_after_an_exit_word(self) -> None:
        code = statements.Statement("exit", "3", "tools/sweep.py")
        text = (
            "`sweep.py` reads 3 files.\nIt exits 3 on a timeout.\nExit status 3 means stale.\n"
            "It exits with `3`.\nexit code 30\n"
        )
        self.assertEqual([2, 3, 4], [number for number, _ in stated(text, [code])])

    def test_a_path_and_an_identifier_count_in_any_text(self) -> None:
        path = statements.Statement("path", "tools/old_name.py", "tools/new_name.py")
        name = statements.Statement("identifier", "run_check", "tools/sweep.py")
        text = (
            "See tools/old_name.py.\nSee tools/old_name.pyc.\nCall `run_check(x)`.\nCall run_checks.\n"
            "Call `runner.run_check()`.\n"
        )
        # An attribute of that name is another thing's.
        self.assertEqual([(1, path), (3, name)], stated(text, [path, name]))

    def test_a_skipped_line_is_left_out(self) -> None:
        name = statements.Statement("identifier", "run_check", "tools/sweep.py")
        self.assertEqual([(2, name)], stated("run_check\nrun_check\n", [name], skipped=frozenset({1})))

    def test_stated_at_numbers_a_line_as_git_does_and_gives_the_line_that_states_it(self) -> None:
        # A lone CR ends a line where CommonMark reads one, so each statement is still found on its own line, but git,
        # the diff's added lines, and the code-review core's cited lines number lines at LF alone.
        option = statements.Statement("option", "--dry-run", "tools/sweep.py")
        first, again = "Run `sweep.py --dry-run` first.", "Run `sweep.py --dry-run` again."
        text = f"# Guide\r{first}\r\n\n{again}\n"
        self.assertEqual([(1, first, option), (3, again, option)], statements.stated_at(text, [option]))
        # A skipped line is one git numbers so, as the change's added lines are.
        self.assertEqual([(1, first, option)], statements.stated_at(text, [option], skipped=frozenset({3})))
        self.assertEqual([(3, again, option)], statements.stated_at(text, [option], skipped=frozenset({1})))

    def test_within_keeps_the_lines_python_numbers_so(self) -> None:
        # A Python file's docstring lines are numbered as Python counts them, at a lone CR too, which git does not.
        name = statements.Statement("identifier", "run_check", "tools/sweep.py")
        text = '"""Calls run_check."""\rNAME = "run_check"\n"""Wraps run_check."""\n'
        self.assertEqual(
            [(1, '"""Calls run_check."""', name), (2, '"""Wraps run_check."""', name)],
            statements.stated_at(text, [name], within=frozenset({1, 3})),
        )
        self.assertEqual([], statements.stated_at(text, [name], within=frozenset()))

    def test_a_word_is_a_whole_word(self) -> None:
        word = statements.Statement("word", "READY", "tools/sweep.py")
        text = "`sweep.py` prints READY.\nIt prints NOT_READY.\nIt prints READY_SOON.\n"
        self.assertEqual([1], [number for number, _ in stated(text, [word])])

    def test_the_search_terms_are_a_path_s_or_identifier_s_text_and_a_script_kind_s_script_once(self) -> None:
        self.assertEqual(
            ["a.py", "b.py", "run_check", "tools/old.py"],
            statements.search_terms(
                [
                    statements.Statement("word", "READY", "tools/a.py"),
                    statements.Statement("option", "--dry-run", "tools/a.py"),
                    statements.Statement("exit", "3", "skills/x/scripts/b.py"),
                    statements.Statement("identifier", "run_check", "tools/a.py"),
                    statements.Statement("path", "tools/old.py", "tools/new.py"),
                ]
            ),
        )

    def test_a_line_stating_two_gives_each(self) -> None:
        code = statements.Statement("exit", "3", "tools/sweep.py")
        word = statements.Statement("word", "NOT_READY", "tools/sweep.py")
        self.assertEqual([(1, code), (1, word)], stated("`sweep.py` prints NOT_READY and exits 3.\n", [code, word]))

    def test_a_path_inside_a_longer_path_is_another_file_and_a_relative_link_is_the_same(self) -> None:
        path = statements.Statement("path", "CONTRIBUTING.md", ".github/CONTRIBUTING.md")
        text = (
            "See .github/CONTRIBUTING.md.\nSee [it](../CONTRIBUTING.md).\nSee ./CONTRIBUTING.md.\n"
            "See CONTRIBUTING.md.\n"
        )
        self.assertEqual([2, 3, 4], [number for number, _ in stated(text, [path])])

    def test_a_file_without_an_option_a_word_or_an_exit_row_removed_is_never_read(self) -> None:
        files, _ = read_files(changed("tools/sweep.py", ["-def run_check():", "-    return 3"]), ROOT)

        def unread(file: FileDiff) -> str | None:
            raise AssertionError(f"read {file.path}")

        self.assertEqual(
            [("identifier", "run_check")], [(item.kind, item.text) for item in statements.statements(files, unread)]
        )

    def test_a_hunk_header_numbering_past_any_file_is_refused(self) -> None:
        files, _ = read_files(changed("docs/guide.md", ["+one"], start=10**10), ROOT)
        with self.assertRaisesRegex(ValueError, "a hunk header numbers its lines past any file's: @@ -10000000000"):
            statements.added_lines(files[0])

    def test_a_script_is_named_by_its_whole_file_name(self) -> None:
        word = statements.Statement("word", "STALE", "deployer/config.py")
        text = "`review_config.py` prints STALE.\n`config.pyc` prints STALE.\n"
        self.assertEqual([], stated(text, [word]))
        self.assertEqual([(1, word)], stated("`deployer/config.py` prints STALE.\n`config.py` too.\n", [word]))

    def test_two_scripts_dropping_the_same_word_each_give_it(self) -> None:
        diff = changed("tools/first.py", ['-    print("STALE")']) + changed("tools/second.py", ['-    print("STALE")'])
        found_here = found(diff)
        self.assertEqual([("word", "STALE", "tools/first.py"), ("word", "STALE", "tools/second.py")], found_here)
        files, _ = read_files(diff, ROOT)
        removed = statements.statements(files, lambda file: "")
        # A document naming only the second script still states its word.
        self.assertEqual([(1, removed[1])], stated("`second.py` prints STALE.\n", removed))
