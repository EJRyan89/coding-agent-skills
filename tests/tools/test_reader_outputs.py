"""Regression suite for tools/reader_outputs.py: recording each reader's output on its forms and reporting each output
a reader change moves."""

from __future__ import annotations

import ast
import contextlib
import importlib.util
import inspect
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import atomic_file
import catalogue_tests
import file_presence
from filling_disk import filling_disk
from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("audit-ai-config")))

import audit_ai_config

from tools import reader_outputs
from tools.reader_outputs import OutputError, Recorded

NAME = "alpha.read"
RECORD = Path("tests/fixtures/reader-outputs/alpha.read.txt")
FORMS = Path("tests/fixtures/reader-outputs/forms/alpha.read.json")
HINT = "run python tools/reader_outputs.py --write and say in the pull request why each move is right"


def upper(text: str) -> list[str]:
    return [line.upper() for line in text.splitlines()]


def entry(output: Callable[[str], list[str]] = upper, grid: dict[str, str] | None = None) -> Recorded:
    forms = {"one": "a\n", "two": "b\nc\n"} if grid is None else grid
    return Recorded(NAME, lambda: dict(forms), output)


class ReaderOutputsTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="reader-outputs-"))
        self.addCleanup(shutil.rmtree, self.root)
        (self.root / FORMS).parent.mkdir(parents=True)
        self.forms({})

    def forms(self, value: object) -> None:
        (self.root / FORMS).write_text(json.dumps(value), encoding="utf-8")

    def record(self) -> str:
        return (self.root / RECORD).read_text(encoding="utf-8")

    def test_a_written_record_holds_each_form_and_is_current(self) -> None:
        self.forms({"#12 a past defect": ["d", "e"]})
        written = reader_outputs.write(self.root, (entry(),))
        self.assertEqual(
            "# What alpha.read returns on each of its forms. Written by python tools/reader_outputs.py --write.\n"
            "== one\nA\n== two\nB\nC\n== #12 a past defect\nD\nE\n",
            self.record(),
        )
        self.assertEqual(
            ["alpha.read moved on 3 forms, 9 lines added and 0 removed: #12 a past defect | one | two"], written
        )
        self.assertEqual([], reader_outputs.problems(self.root, (entry(),)))
        self.assertEqual([], reader_outputs.write(self.root, (entry(),)))

    def test_a_missing_record_is_named(self) -> None:
        self.assertEqual(
            [f"{RECORD.as_posix()} does not exist; {HINT}"], reader_outputs.problems(self.root, (entry(),))
        )

    def test_a_moved_output_names_the_reader_each_moved_form_and_the_lines(self) -> None:
        reader_outputs.write(self.root, (entry(),))
        moved = entry(lambda text: ["X"] if text == "a\n" else upper(text))
        self.assertEqual(
            [
                f"{RECORD.as_posix()} is stale: alpha.read moved on 1 forms, 1 lines added and 1 removed: one; {HINT}",
            ],
            reader_outputs.problems(self.root, (moved,)),
        )

    def test_a_form_added_or_gone_is_a_move(self) -> None:
        reader_outputs.write(self.root, (entry(),))
        changed = entry(grid={"two": "b\nc\n", "three": "f\n"})
        self.assertEqual(
            [
                f"{RECORD.as_posix()} is stale: alpha.read moved on 2 forms, 2 lines added and 2 removed: three | one; "
                f"{HINT}"
            ],
            reader_outputs.problems(self.root, (changed,)),
        )

    def test_a_moved_reproduction_is_named_first_and_past_the_named_moves_the_rest_are_counted(self) -> None:
        grid = {f"form {number}": f"{number}\n" for number in range(12)}
        self.forms({"#7 the defect": ["r"]})
        reader_outputs.write(self.root, (entry(grid=grid),))
        moved = reader_outputs.problems(self.root, (entry(lambda text: ["Z"], grid),))
        self.assertEqual(1, len(moved))
        self.assertIn(
            "moved on 13 forms, 13 lines added and 13 removed: #7 the defect | form 0 | form 1 | form 2 | form 3 | "
            "form 4 | form 5 | form 6 | form 7 | form 8 | and 3 more;",
            moved[0],
        )

    def test_a_record_that_is_not_utf8_moves_every_form(self) -> None:
        (self.root / RECORD).write_bytes(b"\xff\n")
        self.assertEqual(
            [
                f"{RECORD.as_posix()} is stale: alpha.read moved on 2 forms, 6 lines added and 0 removed: one | two; "
                f"{HINT}"
            ],
            reader_outputs.problems(self.root, (entry(),)),
        )
        self.assertEqual(
            ["alpha.read moved on 2 forms, 6 lines added and 0 removed: one | two"],
            reader_outputs.write(self.root, (entry(),)),
        )

    def test_an_extra_record_is_named_and_write_removes_it(self) -> None:
        reader_outputs.write(self.root, (entry(),))
        extra = RECORD.with_name("gone.read.txt")
        (self.root / extra).write_text("old\n", encoding="utf-8")
        (self.root / RECORD.with_name("notes.md")).write_text("not a record\n", encoding="utf-8")
        self.assertEqual(
            [f"{extra.as_posix()} is no recorded reader's output; run python tools/reader_outputs.py --write"],
            reader_outputs.problems(self.root, (entry(),)),
        )
        reader_outputs.write(self.root, (entry(),))
        self.assertFalse((self.root / extra).exists())
        self.assertTrue((self.root / RECORD.with_name("notes.md")).exists())
        self.assertEqual([], reader_outputs.problems(self.root, (entry(),)))

    def test_a_reader_that_raises_outside_its_contract_fails_and_is_never_recorded(self) -> None:
        def broken(text: str) -> list[str]:
            raise KeyError(text)

        for run in (reader_outputs.problems, reader_outputs.write):
            with (
                self.subTest(run=run.__name__),
                self.assertRaisesRegex(OutputError, "alpha.read raised KeyError on one"),
            ):
                run(self.root, (entry(broken),))
        self.assertFalse((self.root / RECORD).exists())

    def test_an_output_line_that_is_not_one_printable_ascii_line_fails(self) -> None:
        for line in ("== forged", "caf\u00e9", "a\tb", "a\nb"):

            def output(text: str, line: str = line) -> list[str]:
                return [line]

            with self.subTest(line=line), self.assertRaisesRegex(OutputError, "not one printable ASCII line"):
                reader_outputs.problems(self.root, (entry(output),))

    def test_a_record_past_the_cap_fails(self) -> None:
        with (
            mock.patch.object(reader_outputs, "RECORD_CAP", 20),
            self.assertRaisesRegex(OutputError, "passes 20 bytes"),
        ):
            reader_outputs.problems(self.root, (entry(),))

    def test_a_forms_file_that_cannot_be_read_fails(self) -> None:
        cases: dict[str, tuple[bytes | None, str]] = {
            "missing": (None, "cannot read tests/fixtures/reader-outputs/forms/alpha.read.json"),
            "not JSON": (b"{", "is no JSON object"),
            "a repeated key": (b'{"#1 a": [], "#1 a": []}', "is no JSON object"),
            "not an object": (b"[]", "is no JSON object of reproductions"),
            "a name with no issue": (b'{"no issue": []}', 'names a form "no issue"'),
            "a name past ASCII": ('{"#1 caf\u00e9": []}'.encode(), "names a form"),
            "a form that is neither lines nor a text": (b'{"#1 a": 1}', "is neither a list of lines nor a text"),
            "a line that is no text": (b'{"#1 a": [1]}', "is neither a list of lines nor a text"),
        }
        for case, (content, message) in cases.items():
            with self.subTest(case=case):
                if content is None:
                    (self.root / FORMS).unlink()
                else:
                    (self.root / FORMS).write_bytes(content)
                with self.assertRaisesRegex(OutputError, message):
                    reader_outputs.problems(self.root, (entry(),))

    def test_a_reproduction_is_read_from_its_lines_ended_by_lf_or_from_its_text_as_written(self) -> None:
        self.forms({"#1 by lines": ["a", "b"], "#2 by text": "a\r\nb\rc", "#3 empty": ""})
        self.assertEqual(
            {"#1 by lines": "a\nb\n", "#2 by text": "a\r\nb\rc", "#3 empty": ""},
            reader_outputs.reproductions(self.root, NAME),
        )

    def test_a_forms_file_of_no_recorded_reader_fails(self) -> None:
        (self.root / FORMS.with_name("gone.read.json")).write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(OutputError, "forms/gone.read.json holds the forms of no recorded reader"):
            reader_outputs.problems(self.root, (entry(),))

    def test_a_record_folder_that_cannot_be_listed_fails(self) -> None:
        with (
            mock.patch.object(file_presence, "listed", side_effect=PermissionError("denied")),
            self.assertRaisesRegex(OutputError, "cannot read .*denied"),
        ):
            reader_outputs.problems(self.root, (entry(),))

    def test_no_record_folder_lists_no_extra_record(self) -> None:
        shutil.rmtree(self.root / "tests")
        self.assertEqual([], reader_outputs._listed(self.root / reader_outputs.RECORDS, ".txt"))

    def test_a_record_that_cannot_be_read_fails(self) -> None:
        (self.root / RECORD).mkdir()
        with self.assertRaisesRegex(OutputError, "cannot read tests/fixtures/reader-outputs/alpha.read.txt"):
            reader_outputs.problems(self.root, (entry(),))

    def test_a_record_that_cannot_be_written_fails(self) -> None:
        with (
            mock.patch.object(atomic_file, "replace_bytes", side_effect=PermissionError("read-only")),
            self.assertRaisesRegex(OutputError, "cannot write tests/fixtures/reader-outputs/alpha.read.txt"),
        ):
            reader_outputs.write(self.root, (entry(),))

    def test_a_read_only_record_or_extra_is_refused_before_any_record_is_written_or_removed(self) -> None:
        later = Recorded("beta.read", lambda: {"one": "a\n"}, upper)
        (self.root / FORMS.with_name("beta.read.json")).write_text("{}", encoding="utf-8")
        recorded = (entry(), later)
        reader_outputs.write(self.root, recorded)
        extra = RECORD.with_name("gone.read.txt")
        paths = (RECORD, RECORD.with_name("beta.read.txt"), extra)
        for locked, message in ((paths[1], "cannot write"), (extra, "cannot remove")):
            with self.subTest(locked=locked.name):
                for path in paths:
                    (self.root / path).write_text("stale\n", encoding="utf-8")
                (self.root / locked).chmod(0o444)
                try:
                    with self.assertRaisesRegex(OutputError, f"^{message} {locked.as_posix()}: .*read-only"):
                        reader_outputs.write(self.root, recorded)
                finally:
                    (self.root / locked).chmod(0o644)
                for path in paths:
                    self.assertEqual("stale\n", (self.root / path).read_text(encoding="utf-8"), path)

    def test_a_change_that_fails_after_others_names_each_record_already_changed(self) -> None:
        (self.root / FORMS.with_name("beta.read.json")).write_text("{}", encoding="utf-8")
        recorded = (entry(), Recorded("beta.read", lambda: {"one": "a\n"}, upper))
        second, extra = RECORD.with_name("beta.read.txt").as_posix(), RECORD.with_name("gone.read.txt")
        (self.root / extra).write_text("old\n", encoding="utf-8")

        with filling_disk(), self.assertRaises(OutputError) as failed:
            reader_outputs.write(self.root, recorded)
        self.assertEqual(
            f"cannot write {second}: the disk is full; already changed: {RECORD.as_posix()}", str(failed.exception)
        )
        unlink = Path.unlink

        def in_use(path: Path, missing_ok: bool = False) -> None:
            if path == self.root / extra:
                raise OSError("the file is in use")
            unlink(path, missing_ok=missing_ok)

        with mock.patch.object(Path, "unlink", in_use), self.assertRaises(OutputError) as failed:
            reader_outputs.write(self.root, recorded)
        self.assertEqual(
            f"cannot remove {extra.as_posix()}: the file is in use; already changed: {second}", str(failed.exception)
        )

    def test_a_removal_that_fails_after_another_names_the_record_already_removed(self) -> None:
        reader_outputs.write(self.root, (entry(),))
        first, second = (RECORD.with_name(f"{name}.read.txt") for name in ("gone", "lost"))
        for extra in (first, second):
            (self.root / extra).write_text("old\n", encoding="utf-8")
        unlink = Path.unlink

        def in_use(path: Path, missing_ok: bool = False) -> None:
            if path == self.root / second:
                raise OSError("the file is in use")
            unlink(path, missing_ok=missing_ok)

        with mock.patch.object(Path, "unlink", in_use), self.assertRaises(OutputError) as failed:
            reader_outputs.write(self.root, (entry(),))
        self.assertEqual(
            f"cannot remove {second.as_posix()}: the file is in use; already changed: {first.as_posix()}",
            str(failed.exception),
        )
        self.assertEqual((False, True), ((self.root / first).exists(), (self.root / second).exists()))

    def test_an_extra_record_that_cannot_be_removed_fails(self) -> None:
        reader_outputs.write(self.root, (entry(),))
        (self.root / RECORD.with_name("gone.read.txt")).write_text("old\n", encoding="utf-8")
        with (
            mock.patch.object(Path, "unlink", side_effect=PermissionError("read-only")),
            self.assertRaisesRegex(OutputError, "cannot remove tests/fixtures/reader-outputs/gone.read.txt"),
        ):
            reader_outputs.write(self.root, (entry(),))


class MainTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="reader-outputs-main-"))
        self.addCleanup(shutil.rmtree, self.root)
        (self.root / "source.json").write_text("{}", encoding="utf-8")
        (self.root / ".claude" / "skills").mkdir(parents=True)
        (self.root / FORMS).parent.mkdir(parents=True)
        (self.root / FORMS).write_text("{}", encoding="utf-8")
        patch = mock.patch.object(reader_outputs, "RECORDED", (entry(),))
        patch.start()
        self.addCleanup(patch.stop)

    def run_main(self, *arguments: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = reader_outputs.main([*arguments, "--root", str(self.root)])
        return code, out.getvalue(), err.getvalue()

    def test_a_stale_record_exits_1_and_write_exits_0(self) -> None:
        self.assertEqual((1, f"STALE {RECORD.as_posix()} does not exist; {HINT}\n", ""), self.run_main())
        self.assertEqual(
            (0, "MOVED alpha.read moved on 2 forms, 6 lines added and 0 removed: one | two\n", ""),
            self.run_main("--write"),
        )
        self.assertEqual((0, "", ""), self.run_main())

    @unittest.skipIf(
        sys.platform == "win32", "a symbolic link needs a privilege there, and only work on this repository runs this"
    )
    def test_a_link_at_the_records_folder_exits_2_and_nothing_is_written_or_removed_through_it(self) -> None:
        # The records' folder, moved out of the checkout with the forms it holds, and linked in its place.
        elsewhere = self.root.parent / f"{self.root.name}-elsewhere"
        records = self.root / RECORD.parent
        records.rename(elsewhere)
        self.addCleanup(shutil.rmtree, elsewhere)
        (elsewhere / "extra.json").write_text("{}", encoding="utf-8")
        records.symlink_to(elsewhere, target_is_directory=True)
        code, out, err = self.run_main("--write")
        refusal = f"{records} is a link, which a write of a tracked file never goes through"
        self.assertEqual((2, "", f"FAILED cannot write {RECORD.as_posix()}: {refusal}\n"), (code, out, err))
        self.assertEqual(["extra.json", "forms"], sorted(path.name for path in elsewhere.iterdir()))

    def test_a_link_at_the_records_folder_refuses_the_removal_of_a_stale_record_through_it(self) -> None:
        # Every record current, so the write loop writes nothing, and one stale record left to remove: the removal,
        # not a write, meets the link.
        self.assertEqual(0, self.run_main("--write")[0])
        elsewhere = self.root.parent / f"{self.root.name}-elsewhere"
        records = self.root / RECORD.parent
        records.rename(elsewhere)
        self.addCleanup(shutil.rmtree, elsewhere)
        (elsewhere / "stale.txt").write_text("old\n", encoding="utf-8")
        records.symlink_to(elsewhere, target_is_directory=True)
        code, out, err = self.run_main("--write")
        refusal = f"{records} is a link, which a write of a tracked file never goes through"
        stale = (RECORD.parent / "stale.txt").as_posix()
        self.assertEqual((2, "", f"FAILED cannot remove {stale}: {refusal}\n"), (code, out, err))
        self.assertTrue((elsewhere / "stale.txt").exists())

    def test_a_failure_exits_2_on_a_failed_line(self) -> None:
        (self.root / FORMS).write_text("[]", encoding="utf-8")
        for arguments in ((), ("--write",)):
            with self.subTest(arguments=arguments):
                code, out, err = self.run_main(*arguments)
                self.assertEqual((2, ""), (code, out))
                self.assertRegex(
                    err, r"\AFAILED tests/fixtures/reader-outputs/forms/alpha\.read\.json is no JSON object"
                )


class ProjectionTest(unittest.TestCase):
    def test_python_reader_parse_records_statements_and_names_its_own_refusals(self) -> None:
        self.assertEqual(["parsed: Assign"], reader_outputs.python_output("x = " + " + ".join(["1"] * 99) + "\n"))
        self.assertEqual(
            ['REFUSED PythonRefused: "nests deeper than the reader follows"'],
            reader_outputs.python_output("x = " + "-" * 250 + "1\n"),
        )
        # The parser's own text differs between Python versions, so it is never recorded.
        self.assertEqual(["REFUSED PythonRefused"], reader_outputs.python_output("x = (\n"))

    def test_catalogue_tests_refusal_records_each_name_by_its_reason(self) -> None:
        source = "class Helper:\n    def test_x(self):\n        pass\n\n\ndef test_top():\n    pass\n"
        self.assertEqual(
            [
                f"Helper.test_x: {json.dumps(catalogue_tests.UNCOLLECTED)}",
                "test_top: collected",
                f"test_missing: {json.dumps(catalogue_tests.NO_TEST)}",
            ],
            reader_outputs.catalogue_output(source),
        )
        self.assertEqual(["REFUSED PythonRefused"], reader_outputs.catalogue_output("class (\n"))

    def test_a_reason_no_constant_holds_is_recorded_as_its_text(self) -> None:
        with mock.patch.object(catalogue_tests, "refusal", return_value="a new reason"):
            self.assertEqual(
                ['test_x: "a new reason"', 'test_missing: "a new reason"'],
                reader_outputs.catalogue_output("def test_x():\n    pass\n"),
            )

    def test_frontmatter_parse_records_each_value_and_each_refusal(self) -> None:
        self.assertEqual(
            ['"name": "x"', '"tags": ["a", "b"]'],
            reader_outputs.frontmatter_output("---\nname: x\ntags: [a, b]\n---\n"),
        )
        lines = reader_outputs.frontmatter_output("---\nname: &a x\n---\n")
        self.assertEqual(1, len(lines))
        self.assertTrue(lines[0].startswith('"name": REFUSED FrontmatterError: "'), lines[0])
        whole = reader_outputs.frontmatter_output("---\n\tname: x\n---\n")
        self.assertEqual(1, len(whole))
        self.assertTrue(whole[0].startswith('REFUSED FrontmatterError: "'), whole[0])
        self.assertEqual(["no keys"], reader_outputs.frontmatter_output("no frontmatter\n"))

    def test_read_claude_imports_records_each_list_that_names_a_path(self) -> None:
        # A lone tag after a heading starts an HTML block, which may reach past a blank line.
        self.assertEqual(
            ['unknown: ["x.md"]', 'unknown_checked: ["x.md"]'],
            reader_outputs.claude_imports_output("# Heading\n<span>\n@x.md\n"),
        )
        self.assertEqual(['loaded: ["x.md"]'], reader_outputs.claude_imports_output("See @x.md\n"))
        self.assertEqual(['unknown: ["c.md"]'], reader_outputs.claude_imports_output("See *a @c.md*\n"))
        self.assertEqual(["no imports"], reader_outputs.claude_imports_output(""))
        every = audit_ai_config.ClaudeImports(["a"], ["b"], ["c"], ["d"], ["e"])
        with mock.patch.object(audit_ai_config, "read_claude_imports", return_value=every):
            self.assertEqual(
                ['loaded: ["a"]', 'unknown: ["b"]', 'unknown_checked: ["c"]', 'never: ["d"]', 'unsure: ["e"]'],
                reader_outputs.claude_imports_output("x\n"),
            )

    def test_shared_path_leads_record_the_function_a_header_names_or_that_it_names_none(self) -> None:
        self.assertEqual(['"cancel"'], reader_outputs.shared_path_output("def cancel(order):"))
        self.assertEqual(["no name"], reader_outputs.shared_path_output("class Gate(Base):"))

    def test_every_shared_path_name_recorded_holds_only_the_characters_the_contract_allows(self) -> None:
        # Literal: the `function` row of a shared-path lead in docs/code-review-operations-contract.md. The search for
        # callers puts the name in an expression as it is.
        allowed = re.compile(r"[\w-]{1,100}")
        name = "review_shared_paths.function_name"
        recorded = next(recorded for recorded in reader_outputs.RECORDED if recorded.name == name)
        forms = {**recorded.grid(), **reader_outputs.reproductions(reader_outputs.REPOSITORY_ROOT, name)}
        names = [json.loads(line) for text in forms.values() for line in recorded.output(text) if line != "no name"]
        self.assertTrue(names)
        self.assertEqual([], [found for found in names if not allowed.fullmatch(found)])

    def test_the_shared_path_grid_holds_each_header_whole_and_cut_inside_its_first_parenthesis(self) -> None:
        headers = "\n== Go\nfunc a(b int) {\nfunc a(\n== a type\ntype Gate struct {\n"
        with mock.patch.object(reader_outputs, "SHARED_PATH_HEADERS", headers):
            self.assertEqual(
                {
                    "Go: func a(b int) {": "func a(b int) {",
                    "Go, cut: func a(": "func a(",
                    "Go: func a(": "func a(",
                    "a type: type Gate struct {": "type Gate struct {",
                },
                reader_outputs.shared_path_grid(),
            )

    def test_shared_path_leads_record_the_function_each_added_line_stands_in_or_that_there_is_none(self) -> None:
        hunk = "@@ -4,2 +4,3 @@ def a(x):\n     y()\n def b(x):\n+    return x\n"
        self.assertEqual(['["b", "def b(x):", 6]'], reader_outputs.shared_path_hunk_output(f"a.py\n{hunk}"))
        self.assertEqual(["no candidate"], reader_outputs.shared_path_hunk_output("a.py\n@@ -4,1 +4,1 @@\n y()\n"))

    def test_the_shared_path_hunk_grid_holds_each_form_s_path_and_hunks(self) -> None:
        table = "\n== one\na.py\n@@ -1 +1 @@ a == b\n+c\n== two\nb.sql\n@@ -2 +2 @@\n+d\n"
        with mock.patch.object(reader_outputs, "SHARED_PATH_HUNKS", table):
            self.assertEqual(
                {"one": "a.py\n@@ -1 +1 @@ a == b\n+c\n", "two": "b.sql\n@@ -2 +2 @@\n+d\n"},
                reader_outputs.shared_path_hunk_grid(),
            )

    def test_every_grid_form_has_a_name_a_record_can_hold(self) -> None:
        for recorded in reader_outputs.RECORDED:
            for form in recorded.grid():
                with self.subTest(reader=recorded.name, form=form):
                    self.assertRegex(form, r"\A[ -~]+\Z")
                    self.assertNotIn(" | ", form)
                    self.assertIsNone(reader_outputs.REPRODUCTION_NAME.fullmatch(form))


# Literal: the files each recorded reader declares, which this repository's reviewer routes to its reader-change role.
SOURCES = {
    "audit_ai_config.read_claude_imports": (
        "skills/audit-ai-config/scripts/audit_ai_config.py",
        "skills/ejryan89-skill-core/scripts/hidden_comments.py",
        "skills/ejryan89-skill-core/scripts/markdown_sections.py",
    ),
    "catalogue_tests.refusal": (
        "skills/ejryan89-skill-core/scripts/catalogue_tests.py",
        "skills/ejryan89-skill-core/scripts/python_names.py",
    ),
    "frontmatter.parse": (
        "skills/ejryan89-skill-core/scripts/frontmatter.py",
        "skills/ejryan89-skill-core/scripts/json_reader.py",
        "skills/ejryan89-skill-core/scripts/text_lines.py",
    ),
    "python_reader.parse": (
        "skills/ejryan89-skill-core/scripts/python_reader.py",
        "skills/ejryan89-skill-core/scripts/nesting_depth.py",
    ),
    "remote_url.redacted": ("skills/ejryan89-skill-core/scripts/remote_url.py",),
    "review_shared_paths.function_name": ("skills/ejryan89-code-review-core/scripts/review_shared_paths.py",),
    "review_shared_paths.hunks": (
        "skills/ejryan89-code-review-core/scripts/review_shared_paths.py",
        "skills/ejryan89-skill-core/scripts/diff_paths.py",
        "skills/ejryan89-skill-core/scripts/whole_number.py",
    ),
}
REPOSITORY = Path(__file__).resolve().parents[2]
REVIEWER_MANIFEST = REPOSITORY / ".claude" / "skills" / "review-repository" / "references" / "specialists.json"


def _module_definitions(tree: ast.Module) -> tuple[dict[str, ast.AST], dict[str, str]]:
    """A module's top-level definitions by the names they bind (functions, classes, and assignments), and the module
    each name it imports by an absolute import comes from."""
    definitions: dict[str, ast.AST] = {}
    imported: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            definitions[node.name] = node
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                definitions.update({name.id: node for name in ast.walk(target) if isinstance(name, ast.Name)})
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            imported.update({alias.asname or alias.name: node.module for alias in node.names})
        elif isinstance(node, ast.Import):
            imported.update({(alias.asname or alias.name).partition(".")[0]: alias.name for alias in node.names})
    return definitions, imported


def reached_modules(text: str, function: str) -> set[str]:
    """Each module whose names the function `function` of the module whose source is `text` reaches, directly or
    through the module's own definitions it reaches: a name it uses, or the base of an attribute it reads. A local
    that shadows a module-level name counts as that name, so the reach errs toward more modules, never fewer."""
    definitions, imported = _module_definitions(ast.parse(text))
    seen: set[str] = set()
    pending = [function]
    modules: set[str] = set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        for node in ast.walk(definitions[name]):
            used = node.id if isinstance(node, ast.Name) else None
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                used = node.value.id
            if used in definitions:
                pending.append(used)
            if used in imported:
                modules.add(imported[used].partition(".")[0])
    return modules


def repository_files(modules: set[str]) -> set[str]:
    """Each of `modules` that is a file of this repository, as that file from the top of the repository."""
    files: set[str] = set()
    for name in modules:
        spec = importlib.util.find_spec(name)
        origin = Path(spec.origin).resolve() if spec and spec.has_location and spec.origin else None
        if origin is not None and origin.is_relative_to(REPOSITORY):
            files.add(origin.relative_to(REPOSITORY).as_posix())
    return files


class SourcesTest(unittest.TestCase):
    """The files a recorded reader declares as its sources, which this repository's reviewer routes to a role held to
    reading each."""

    def test_each_recorded_reader_declares_its_sources(self) -> None:
        self.assertEqual(SOURCES, {recorded.name: recorded.sources for recorded in reader_outputs.RECORDED})

    def test_a_reader_s_sources_are_its_own_file_then_each_repository_module_its_reading_reaches(self) -> None:
        for recorded in reader_outputs.RECORDED:
            with self.subTest(reader=recorded.name):
                module_name, _, function_name = recorded.name.rpartition(".")
                function = getattr(sys.modules[module_name], function_name)
                own = Path(inspect.getsourcefile(function) or "").resolve().relative_to(REPOSITORY).as_posix()
                self.assertEqual(own, recorded.sources[0], "the file defining the reader comes first")
                reached = reached_modules((REPOSITORY / own).read_text(encoding="utf-8"), function_name)
                self.assertEqual(sorted(repository_files(reached)), sorted(recorded.sources[1:]))

    def test_the_reach_follows_the_module_s_own_definitions_to_each_module_whose_names_they_use(self) -> None:
        text = (
            "import json_reader\n"
            "from text_lines import split_lines as lines\n"
            "from frontmatter import parse\n"
            "PATTERN = json_reader.LIMIT\n"
            "def helper(text):\n"
            "    return lines(text)\n"
            "def unused():\n"
            "    return parse('')\n"
            "def read(text):\n"
            "    return [helper(text), PATTERN]\n"
        )
        self.assertEqual({"json_reader", "text_lines"}, reached_modules(text, "read"))
        self.assertEqual({"frontmatter"}, reached_modules(text, "unused"))
        self.assertEqual(set(), reached_modules("import text_lines\ndef read(text):\n    return text\n", "read"))

    def test_the_reader_change_route_includes_exactly_the_files_the_recorded_readers_declare(self) -> None:
        manifest = json.loads(REVIEWER_MANIFEST.read_text(encoding="utf-8"))
        (specialist,) = [item for item in manifest["specialists"] if item["id"] == "reader-change"]
        sources = {path for recorded in reader_outputs.RECORDED for path in recorded.sources}
        patterns = [re.compile(pattern) for pattern in specialist["include"]]
        self.assertEqual(set(), {path for path in sources if not any(p.search(path) for p in patterns)})
        self.assertEqual(
            [],
            [p.pattern for p in patterns if not any(p.search(path) for path in sources)],
            "each pattern routes a declared source",
        )
        tracked = [
            path.relative_to(REPOSITORY).as_posix()
            for path in file_presence.matching(REPOSITORY, "skills/*/scripts/*.py")
        ]
        self.assertEqual(
            sorted(sources),
            sorted(path for path in tracked if any(p.search(path) for p in patterns)),
            "it routes no other script",
        )
