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
            mock.patch.object(atomic_file, "replace_text", side_effect=PermissionError("read-only")),
            self.assertRaisesRegex(OutputError, "cannot write tests/fixtures/reader-outputs/alpha.read.txt"),
        ):
            reader_outputs.write(self.root, (entry(),))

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
        # A lone tag after a heading starts an HTML block.
        self.assertEqual(['in_html: ["x.md"]'], reader_outputs.claude_imports_output("# Heading\n<span>\n@x.md\n"))
        self.assertEqual(['loaded: ["x.md"]'], reader_outputs.claude_imports_output("See @x.md\n"))
        self.assertEqual(
            ['in_unsure_markup: ["c.md", "c.md*"]'],
            reader_outputs.claude_imports_output("[see *a] @c.md*\n\n> [see *a]: /u\n"),
        )
        self.assertEqual(
            ['in_unsure_code: ["x.md"]', 'unsure_checked: ["x.md"]'], reader_outputs.claude_imports_output("> @x.md\n")
        )
        self.assertEqual(["no imports"], reader_outputs.claude_imports_output(""))
        every = audit_ai_config.ClaudeImports(["a"], ["b"], ["c"], ["d"], ["e"])
        with mock.patch.object(audit_ai_config, "read_claude_imports", return_value=every):
            self.assertEqual(
                [
                    'loaded: ["a"]',
                    'in_html: ["b"]',
                    'in_unsure_code: ["c"]',
                    'in_unsure_markup: ["d"]',
                    'unsure_checked: ["e"]',
                ],
                reader_outputs.claude_imports_output("x\n"),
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
        "skills/audit-ai-config/scripts/marked_block.py",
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
}
# Each repository module a recorded reader's own module imports whose names its reading never reaches, with why, so a
# module the reader starts importing fails the test until it is declared a source or named here.
NOT_SOURCES = {
    "audit_ai_config.read_claude_imports": dict.fromkeys(
        (
            "agent_skills",
            "check_provenance",
            "console",
            "dotnet_solution",
            "file_presence",
            "flat_text",
            "folder_walk",
            "frontmatter",
            "json_reader",
            "json_writer",
            "markdown_literal",
            "module_assignments",
            "path_containment",
            "python_reader",
            "text_lines",
            "tree_reader",
            "typed_fields",
        ),
        "read_claude_imports reaches none of its names",
    ),
    "catalogue_tests.refusal": {"python_reader": "refusal reads a tree its caller parsed"},
    "frontmatter.parse": {},
    "python_reader.parse": {},
}
REPOSITORY = Path(__file__).resolve().parents[2]
REVIEWER_MANIFEST = REPOSITORY / ".claude" / "skills" / "review-repository" / "references" / "specialists.json"


def repository_imports(path: Path) -> dict[str, str]:
    """Each module the file at `path` imports by an absolute import, at any depth of the file, that is a file of this
    repository, with that file from the top of the repository."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name.partition(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.partition(".")[0])
    found: dict[str, str] = {}
    for name in sorted(names):
        spec = importlib.util.find_spec(name)
        origin = Path(spec.origin).resolve() if spec and spec.has_location and spec.origin else None
        if origin is not None and origin.is_relative_to(REPOSITORY):
            found[name] = origin.relative_to(REPOSITORY).as_posix()
    return found


class SourcesTest(unittest.TestCase):
    """The files a recorded reader declares as its sources, which this repository's reviewer routes to a role held to
    reading each."""

    def test_each_recorded_reader_declares_its_sources(self) -> None:
        self.assertEqual(SOURCES, {recorded.name: recorded.sources for recorded in reader_outputs.RECORDED})

    def test_a_reader_s_sources_are_its_own_file_then_modules_it_imports_and_every_import_is_judged(self) -> None:
        for recorded in reader_outputs.RECORDED:
            with self.subTest(reader=recorded.name):
                module_name, _, function_name = recorded.name.rpartition(".")
                function = getattr(sys.modules[module_name], function_name)
                own = Path(inspect.getsourcefile(function) or "").resolve().relative_to(REPOSITORY).as_posix()
                self.assertEqual(own, recorded.sources[0], "the file defining the reader comes first")
                imported = repository_imports(REPOSITORY / own)
                declared = set(recorded.sources[1:])
                self.assertEqual(set(), declared - set(imported.values()), "each other source is a module it imports")
                judged = {name for name, path in imported.items() if path in declared} | set(NOT_SOURCES[recorded.name])
                self.assertEqual(set(imported), judged, "each module it imports is a source or named as none")
                self.assertEqual(set(), set(NOT_SOURCES[recorded.name]) - set(imported), "each named one it imports")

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
        tracked = [path.relative_to(REPOSITORY).as_posix() for path in REPOSITORY.glob("skills/*/scripts/*.py")]
        self.assertEqual(
            sorted(sources),
            sorted(path for path in tracked if any(p.search(path) for p in patterns)),
            "it routes no other script",
        )
