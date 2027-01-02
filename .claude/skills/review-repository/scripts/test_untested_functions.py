from __future__ import annotations

import base64
import contextlib
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "skills" / "ejryan89-skill-core" / "scripts"))

import diff_paths

SCRIPT = Path(__file__).resolve().parent / "untested_functions.py"


def diff_of(before: dict[str, str], after: dict[str, str]) -> str:
    """A git-style unified diff from one set of files to the other, three lines of context."""
    text = ""
    for path in sorted({*before, *after}):
        old, new = before.get(path), after.get(path)
        if old == new:
            continue
        hunks = difflib.unified_diff(
            (old or "").splitlines(),
            (new or "").splitlines(),
            "/dev/null" if old is None else f"a/{path}",
            "/dev/null" if new is None else f"b/{path}",
            lineterm="",
        )
        text += f"diff --git a/{path} b/{path}\n" + "".join(f"{line}\n" for line in hunks)
    return text


SERVICE = """\
import subprocess


def total(values):
    return sum(values)


def run(command):
    return subprocess.run(command, check=False)
"""


class ConditionTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "source root"
        self.root.mkdir()
        self.diff = Path(temporary.name) / "diff.patch"
        self.output = Path(temporary.name) / "untested.txt"

    def head(self, files: dict[str, str]) -> None:
        # A lone surrogate in a text stands for the byte it escapes, so a test can write bytes that are not UTF-8.
        # The snapshot's writer leaves out every name it refuses, and no Windows file system holds one, so a head
        # holding one is no snapshot a review reads.
        for path, text in files.items():
            if diff_paths.unsafe_snapshot_name(path):
                raise AssertionError(f"no snapshot holds {path!r}: give its file through the diff alone")
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(text.encode("utf-8", "surrogateescape"))

    def run_condition(
        self,
        before: dict[str, str],
        after: dict[str, str],
        environment: dict[str, str] | None = None,
        extra: str = "",
    ) -> tuple[int, str, str]:
        """The condition's exit status, its stdout, and the file it wrote, or "", run as a review runs it on a head
        holding `after` with the diff from `before`, and `extra` after it."""
        shutil.rmtree(self.root)
        self.root.mkdir()
        self.output.unlink(missing_ok=True)
        self.head(after)
        self.diff.write_bytes((diff_of(before, after) + extra).encode("utf-8"))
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

    def test_a_changed_function_no_test_names_is_listed_with_its_added_lines_and_hunk(self) -> None:
        after = {"app/service.py": SERVICE.replace("sum(values)", "sum(values) or 0")}
        code, out, written = self.run_condition({"app/service.py": SERVICE}, after)
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertEqual(
            "UNTESTED app/service.py:4 function total, added lines 5, hunk @@ -2,7 +2,7 @@, tests of its file none\n"
            "@@ -2,7 +2,7 @@\n \n \n def total(values):\n-    return sum(values)\n+    return sum(values) or 0\n"
            " \n \n def run(command):\n",
            written,
        )

    def test_an_untested_entry_names_the_suites_the_snapshot_leaves_out_which_may_test_it(self) -> None:
        # A suite the snapshot leaves out, as it leaves out one whose held path is too long for its room, is never
        # read, so the entry says it may test the definition, or a definition only it tests reads as untested with no
        # word that its tests went unread; a suite outside every suite root, a fixture, and a script that is no suite
        # are not named.
        excluded = {
            ".claude/skills/tool/scripts/helper.py": "agent-instruction",
            ".claude/skills/tool/scripts/test_other.py": "agent-instruction",
            ".claude/skills/tool/scripts/test_service.py": "agent-instruction",
            "app/test_big.py": "file-size-limit",
            "tests/fixtures/repo/test_x.py": "fixture",
            "tests/test_huge.py": "file-size-limit",
        }
        manifest = json.dumps({"excluded_paths": excluded})
        before = {"app/service.py": SERVICE, "source-snapshot.json": manifest}
        after = {**before, "app/service.py": SERVICE.replace("sum(values)", "sum(values) or 0")}
        code, out, written = self.run_condition(before, after)
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertEqual(
            "UNTESTED app/service.py:4 function total, added lines 5, hunk @@ -2,7 +2,7 @@, tests of its file none, "
            "suites the snapshot leaves out 3 (agent-instruction, file-size-limit), such as "
            ".claude/skills/tool/scripts/test_service.py, .claude/skills/tool/scripts/test_other.py, "
            "tests/test_huge.py",
            written.split("\n", 1)[0],
        )

    def test_a_test_whose_path_holds_the_separator_reads_as_one_test(self) -> None:
        name = "tests/a, b/test_service.py"
        excluded = json.dumps({"excluded_paths": {"tests/c, d/test_huge.py": "file-size-limit"}})
        before = {"app/service.py": SERVICE, name: "import service\n", "source-snapshot.json": excluded}
        after = {**before, "app/service.py": SERVICE.replace("sum(values)", "sum(values) or 0")}
        code, out, written = self.run_condition(before, after)
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertTrue(
            written.split("\n", 1)[0].endswith(
                f', tests of its file "{name}", suites the snapshot leaves out 1 (file-size-limit), such as '
                '"tests/c, d/test_huge.py"'
            ),
            written,
        )

    def test_a_changed_function_a_test_names_through_its_module_closes_the_route(self) -> None:
        after = {
            "app/service.py": SERVICE.replace("sum(values)", "sum(values) or 0"),
            "tests/test_service.py": "import service\n\nassert service.total([]) == 0\n",
        }
        before = {"app/service.py": SERVICE, "tests/test_service.py": after["tests/test_service.py"]}
        self.assertEqual((1, "UNTESTED 0 given=0\n", ""), self.run_condition(before, after))
        # An import of the name counts as naming it.
        after["tests/test_service.py"] = "from app.service import total\n\nassert total([]) == 0\n"
        self.assertEqual((1, "UNTESTED 0 given=0\n", ""), self.run_condition(before, after))

    def test_a_definition_inside_a_module_level_if_try_or_with_is_listed_as_any_other(self) -> None:
        service = """\
if FAST:
    def in_if():
        return 1
else:
    def in_else():
        return 1

try:
    def in_try():
        return 1
except ImportError:
    def in_handler():
        return 1
else:
    def in_try_else():
        return 1
finally:
    def in_finally():
        return 1

with suppress(ImportError):
    def in_with():
        return 1


def outer():
    if FAST:
        def nested():
            return 1
"""
        before = {"app/service.py": service}
        code, _, written = self.run_condition(before, {"app/service.py": service.replace("return 1", "return 2")})
        self.assertEqual(0, code)
        listed = re.findall(r"^UNTESTED app/service\.py:\d+ (\w+ \w+),", written, re.MULTILINE)
        self.assertEqual(
            [
                "function in_if",
                "function in_else",
                "function in_try",
                "function in_handler",
                "function in_try_else",
                "function in_finally",
                "function in_with",
                "function outer",
            ],
            listed,
        )

    def test_a_test_only_change_closes_the_route(self) -> None:
        test = "import service\n\nassert service.total([1]) == 1\n"
        after = {"app/service.py": SERVICE, "tests/test_service.py": test + "assert service.total([]) == 0\n"}
        before = {"app/service.py": SERVICE, "tests/test_service.py": test}
        self.assertEqual((1, "UNTESTED 0 given=0\n", ""), self.run_condition(before, after))

    def test_a_converted_call_site_in_a_function_a_test_names_opens_the_route(self) -> None:
        # A conversion inside a named function must still reach the reviewer who checks its output is pinned.
        report = "import json\nimport json_writer\n\n\ndef save(path, data):\n"
        report += "    path.write_text(json.dumps(data, indent=2))\n    return path\n"
        converted = report.replace("path.write_text(json.dumps(data, indent=2))", "json_writer.write(path, data)")
        # The test names save but asserts nothing about the bytes it writes.
        test = {"tests/test_report.py": "import report\n\n\ndef test_save(path):\n    assert report.save(path, {})\n"}
        code, out, written = self.run_condition(
            {"tools/report.py": report, **test}, {"tools/report.py": converted, **test}
        )
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertEqual(
            "CONVERTED tools/report.py:5 function save, a test names it, converted calls json_writer.write at line 6, "
            "hunk @@ -3,5 +3,5 @@, tests of its file tests/test_report.py\n"
            "@@ -3,5 +3,5 @@\n \n \n def save(path, data):\n-    path.write_text(json.dumps(data, indent=2))\n"
            "+    json_writer.write(path, data)\n     return path\n",
            written,
        )

    def test_a_conversion_beside_a_site_that_already_called_the_helper_opens_the_route(self) -> None:
        # The replaced block already calls json_writer.write at one site, so a set of callee names sees nothing new;
        # counted as call sites, the block's one call became two.
        report = "import json\nimport json_writer\n\n\ndef save(path, data):\n"
        report += (
            "    path.write_text(json.dumps(data, indent=2))\n    json_writer.write(path.with_suffix('.b'), data)\n"
        )
        report += "    return path\n"
        converted = report.replace("path.write_text(json.dumps(data, indent=2))", "json_writer.write(path, data)")
        converted = converted.replace("'.b'), data)", "'.b'), data, indent=4)")
        test = {"tests/test_report.py": "import report\n\n\ndef test_save(path):\n    assert report.save(path, {})\n"}
        code, out, written = self.run_condition(
            {"tools/report.py": report, **test}, {"tools/report.py": converted, **test}
        )
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        # The diff does not pair the lines, so both sites of the grown callee are named.
        self.assertTrue(
            written.startswith(
                "CONVERTED tools/report.py:5 function save, a test names it, converted calls json_writer.write at "
                "line 6, json_writer.write at line 7, hunk @@ -3,6 +3,6 @@, tests of its file tests/test_report.py\n"
            ),
            written,
        )
        # Two sites on one line, where the replaced line made one, count as a conversion too.
        one_line = "import json_writer\n\n\ndef save(path, data):\n    json_writer.write(path, data); path.touch()\n"
        two_sites = one_line.replace("path.touch()", "json_writer.write(path, {})")
        code, out, written = self.run_condition(
            {"tools/report.py": one_line, **test}, {"tools/report.py": two_sites, **test}
        )
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertIn("converted calls json_writer.write at line 5, hunk", written)

    def test_removing_one_site_of_the_helper_and_converting_another_opens_the_route(self) -> None:
        # The helper's count is unchanged, one site gone and one converted, so the pairing is ambiguous.
        test = {"tests/test_report.py": "import report\n\nassert report.save\n"}
        source = "import json\nimport json_writer\n\n\ndef save(first, second, a, b):\n"
        source += '    json_writer.write(first, a)\n    second.write_text(json.dumps(b), encoding="utf-8")\n'
        converted = "import json\nimport json_writer\n\n\ndef save(first, second, a, b):\n"
        converted += "    json_writer.write(second, b)\n"
        code, out, written = self.run_condition(
            {"tools/report.py": source, **test}, {"tools/report.py": converted, **test}
        )
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertTrue(
            written.startswith(
                "CONVERTED tools/report.py:5 function save, a test names it, converted calls json_writer.write at "
                "line 6, hunk @@ -3,5 +3,4 @@, tests of its file tests/test_report.py\n"
            ),
            written,
        )
        # A removed site's text the replacing lines keep, beside another call dropped, is no converted site.
        moved = source.replace(
            '    json_writer.write(first, a)\n    second.write_text(json.dumps(b), encoding="utf-8")\n',
            "    second.touch()\n    json_writer.write(first, a)\n",
        )
        self.assertEqual(
            (1, "UNTESTED 0 given=0\n", ""),
            self.run_condition({"tools/report.py": source, **test}, {"tools/report.py": moved, **test}),
        )

    def test_a_kept_site_or_rewritten_sites_beside_no_dropped_call_convert_nothing(self) -> None:
        test = {"tests/test_report.py": "import report\n\nassert report.save\n"}
        source = "import json\nimport json_writer\n\n\ndef save(first, second, a, b):\n"
        source += '    json_writer.write(first, a)\n    second.write_text(json.dumps(b), encoding="utf-8")\n'
        # The helper's site moves into a block, its text kept, while another call is dropped: nothing converted.
        indented = source.replace(
            '    json_writer.write(first, a)\n    second.write_text(json.dumps(b), encoding="utf-8")\n',
            "    if first:\n        json_writer.write(first, a)\n",
        )
        # Two imported helpers' sites each rewritten, their counts held and no call dropped: nothing converted.
        both = "import json_writer\nimport logs\n\n\ndef save(path, data):\n"
        both += "    json_writer.write(path, data)\n    logs.note(path)\n"
        rewritten = both.replace("(path, data)\n", "(path, data, indent=4)\n").replace("note(path)", "note(path, 1)")
        for name, before, after in (("indented", source, indented), ("rewritten", both, rewritten)):
            with self.subTest(name=name):
                self.assertEqual(
                    (1, "UNTESTED 0 given=0\n", ""),
                    self.run_condition({"tools/report.py": before, **test}, {"tools/report.py": after, **test}),
                )

    def test_reordering_or_rewriting_sites_that_already_called_the_helper_closes_the_route(self) -> None:
        test = {"tests/test_report.py": "import report\n\nassert report.save\n"}
        source = "import json_writer\n\n\ndef save(path, data):\n"
        source += "    json_writer.write(path, data)\n    json_writer.write(path.parent, data)\n    return path\n"
        swapped = source.replace(
            "    json_writer.write(path, data)\n    json_writer.write(path.parent, data)\n",
            "    json_writer.write(path.parent, data, indent=4)\n    json_writer.write(path, data, indent=4)\n",
        )
        self.assertEqual(
            (1, "UNTESTED 0 given=0\n", ""),
            self.run_condition({"tools/report.py": source, **test}, {"tools/report.py": swapped, **test}),
        )

    def test_a_converted_method_names_each_call_its_class_and_every_test_of_its_file(self) -> None:
        store = (
            "from json_writer import write\nfrom records import Record\n\n\nclass Store:\n"
            "    def save(self, path, data):\n        self.log(path)\n        path.write_text(str(data))\n"
        )
        # A line inserted above, which replaces nothing, does not end the search for the converted line below it.
        converted = store.replace("        self.log(path)\n", "        self.count = 1\n        self.log(path)\n")
        converted = converted.replace("path.write_text(str(data))", "write(path, Record(data))")
        tests = {
            "tests/test_store.py": "from store import Store\n\nStore().save\n",
            "tests/test_store_more.py": "from store import Store\n\nStore().save\n",
        }
        code, out, written = self.run_condition({"app/store.py": store, **tests}, {"app/store.py": converted, **tests})
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertTrue(
            written.startswith(
                "CONVERTED app/store.py:6 method Store.save, a test names it, converted calls Record at line 9, "
                "write at line 9, hunk @@ -4,5 +4,6 @@, tests of its file tests/test_store.py, "
                "tests/test_store_more.py\n"
            ),
            written,
        )

    def test_a_call_through_a_dotted_import_is_found_by_the_name_the_import_binds(self) -> None:
        source = "import xml.etree.ElementTree\n\n\ndef load(text):\n    return parse(text)\n"
        converted = source.replace("parse(text)", "xml.etree.ElementTree.fromstring(text)")
        test = {"tests/test_loader.py": "import loader\n\nloader.load\n"}
        code, out, written = self.run_condition({"app/loader.py": source, **test}, {"app/loader.py": converted, **test})
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertTrue(
            written.startswith(
                "CONVERTED app/loader.py:4 function load, a test names it, converted calls "
                "xml.etree.ElementTree.fromstring at line 5, "
            ),
            written,
        )

    def test_a_named_function_s_change_that_converts_no_call_site_still_closes_the_route(self) -> None:
        test = {"tests/test_report.py": "import report\n\nassert report.save\n"}
        source = "import json_writer\n\n\ndef save(path, data):\n    json_writer.write(path, data)\n    return path\n"
        cases = {
            # The replaced line already made the call.
            "same call": source.replace("(path, data)\n    return", "(path, data, indent=4)\n    return"),
            # A call through a name no import binds is the module's own.
            "own call": source.replace("json_writer.write(path, data)", "helper(path, data)"),
            # An added line that replaces nothing is new code, not a converted site.
            "inserted": source.replace("    return path", "    json_writer.flush(path)\n    return path"),
        }
        # The replaced block already made the call, on a continuation line that starts at the first column.
        continued = "import json_writer\n\n\ndef save(path, data):\n    value = (\njson_writer.write(path, data))\n"
        continued += "    return value\n"
        rewritten = continued.replace("value", "result").replace("data))", "data, indent=4))")
        for name, before, after in [
            *((name, source, after) for name, after in cases.items()),
            ("continued", continued, rewritten),
        ]:
            with self.subTest(name=name):
                self.assertEqual(
                    (1, "UNTESTED 0 given=0\n", ""),
                    self.run_condition({"tools/report.py": before, **test}, {"tools/report.py": after, **test}),
                )

    def test_a_removed_function_needs_no_test_and_lines_removed_inside_one_change_it(self) -> None:
        before = {"app/service.py": SERVICE}
        removed = SERVICE.replace("\n\ndef run(command):\n    return subprocess.run(command, check=False)\n", "\n")
        self.assertEqual((1, "UNTESTED 0 given=0\n", ""), self.run_condition(before, {"app/service.py": removed}))
        body = "def total(values):\n    values = list(values)\n    return sum(values)\n"
        trimmed = "def total(values):\n    return sum(values)\n"
        for name, old, new in (("inside", body, trimmed), ("at the end", trimmed, "def total(values):\n    pass\n")):
            with self.subTest(name=name):
                code, out, written = self.run_condition({"app/total.py": old}, {"app/total.py": new})
                self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
                if name == "inside":
                    self.assertTrue(
                        written.startswith(
                            "UNTESTED app/total.py:1 function total, added lines none (it only removes lines), "
                        ),
                        written,
                    )

    def test_a_renamed_function_is_the_new_name_and_a_test_of_the_old_name_does_not_cover_it(self) -> None:
        test = "import service\n\nassert service.total([]) == 0\n"
        before = {"app/service.py": SERVICE, "tests/test_service.py": test}
        after = {"app/service.py": SERVICE.replace("def total(", "def summed("), "tests/test_service.py": test}
        code, out, written = self.run_condition(before, after)
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertTrue(written.startswith("UNTESTED app/service.py:4 function summed, added lines 4, "), written)
        self.assertIn(", tests of its file tests/test_service.py\n", written)

    def test_related_tests_past_the_bound_are_counted_as_cut(self) -> None:
        shown = "tests/test_service_0.py, tests/test_service_1.py, tests/test_service_2.py"
        # The bound is three: three suites are shown whole, and one past it is already a cut.
        for count, ending in ((3, ""), (4, ", and 1 more"), (5, ", and 2 more")):
            with self.subTest(count=count):
                others = {f"tests/test_service_{index}.py": "import service\n" for index in range(count)}
                before = {"app/service.py": SERVICE, **others}
                after = {"app/service.py": SERVICE.replace("def total(", "def summed("), **others}
                code, out, written = self.run_condition(before, after)
                self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
                self.assertIn(f", tests of its file {shown}{ending}\n", written)

    def test_a_common_name_counts_only_as_its_own_module_s_and_never_in_a_string_or_comment(self) -> None:
        before = {"app/service.py": SERVICE}
        after = {"app/service.py": SERVICE.replace("check=False", "check=True")}
        tests = {
            # Another module's run, and this module's run named only in a string and a comment.
            "tests/test_other.py": "import subprocess\nimport other\n\nsubprocess.run(['x'])\nother.run()\n",
            "tests/test_service.py": (
                "import subprocess\n\nimport service  # service.run is covered elsewhere\n\n"
                "subprocess.run(['x'])\nassert service.total([]) == 0, 'service.run'\n"
            ),
        }
        code, out, written = self.run_condition({**before, **tests}, {**after, **tests})
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertTrue(written.startswith("UNTESTED app/service.py:8 function run, added lines 9, "), written)
        tests["tests/test_service.py"] += "service.run(['y'])\n"
        self.assertEqual((1, "UNTESTED 0 given=0\n", ""), self.run_condition({**before, **tests}, {**after, **tests}))

    def test_a_function_named_only_by_a_test_the_pull_request_deletes_is_listed(self) -> None:
        test = "import service\n\nservice.run(['x'])\n"
        before = {"app/service.py": SERVICE, "tests/test_service.py": test}
        after = {"app/service.py": SERVICE.replace("check=False", "check=True")}
        code, out, written = self.run_condition(before, after)
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertIn("function run, added lines 9, hunk @@ -6,4 +6,4 @@, tests of its file none\n", written)

    def test_a_change_inside_a_method_is_the_method_s_and_a_test_of_its_class_names_it(self) -> None:
        source = (
            "from dataclasses import dataclass\n\n\n@dataclass\nclass Point:\n    x: int\n\n\n"
            "class Shape:\n    sides = 3\n\n    def __init__(self):\n        self.n = 1\n\n"
            "    def area(self):\n        return 1\n"
        )
        changed = source.replace("x: int", "x: int = 0").replace("self.n = 1", "self.n = 2")
        changed = changed.replace("return 1", "return 2")
        code, out, written = self.run_condition({"app/shape.py": source}, {"app/shape.py": changed})
        # A class that only declares fields has nothing of its own to test.
        self.assertEqual((0, "UNTESTED 2 given=2\n"), (code, out))
        self.assertIn("UNTESTED app/shape.py:12 method Shape.__init__, added lines 13, ", written)
        self.assertIn("UNTESTED app/shape.py:15 method Shape.area, added lines 16, ", written)
        test = {"tests/test_shape.py": "from shape import Shape\n\nassert Shape().area() == 2\n"}
        self.assertEqual(
            (1, "UNTESTED 0 given=0\n", ""),
            self.run_condition({"app/shape.py": source, **test}, {"app/shape.py": changed, **test}),
        )

    def test_a_script_s_main_is_named_by_a_test_that_runs_the_script(self) -> None:
        source = "def main():\n    return 0\n"
        before, after = {"tools/tool.py": source}, {"tools/tool.py": source.replace("0", "1")}
        # A comment, or another script whose name ends the same, does not run it.
        others = {"tests/tools/test_tool.py": "# tools/tool.py\nSCRIPT = 'tools/mytool.py'\n"}
        self.assertEqual((0, "UNTESTED 1 given=1\n"), self.run_condition({**before, **others}, {**after, **others})[:2])
        test = {"tests/tools/test_tool.py": "SCRIPT = 'tools/tool.py'  # run as a program\n"}
        self.assertEqual((1, "UNTESTED 0 given=0\n", ""), self.run_condition({**before, **test}, {**after, **test}))

    def test_shell_functions_are_named_by_their_file_and_a_whole_word_a_powershell_one_ignoring_case(self) -> None:
        bash = "#!/usr/bin/env bash\ndays_old() {\n  echo 1\n}\n"
        # pwsh reads its keywords in any case, so a header whose keyword is capitalized names its function too.
        powershell = "Function Get-ReportAge {\n    param($Path)\n    1\n}\n"
        before = {"tools/report.sh": bash, "tools/Report.ps1": powershell}
        after = {"tools/report.sh": bash.replace("echo 1", "echo 2"), "tools/Report.ps1": powershell.replace("1", "2")}
        code, out, written = self.run_condition(before, after)
        self.assertEqual((0, "UNTESTED 2 given=2\n"), (code, out))
        self.assertIn("UNTESTED tools/Report.ps1:1 function Get-ReportAge, added lines 3, ", written)
        self.assertIn("UNTESTED tools/report.sh:2 function days_old, added lines 3, ", written)
        tests = {
            # A comment names neither; a Python test calls a Bash function from a string.
            "tests/test_report.py": "# days_old\nRUN = ['bash', '-c', 'source tools/report.sh; days_old x']\n",
            "tests/test-report.ps1": "# Get-ReportAge\n. ./tools/report.ps1\nget-reportage -Path x\n",
        }
        self.assertEqual((1, "UNTESTED 0 given=0\n", ""), self.run_condition({**before, **tests}, {**after, **tests}))
        tests["tests/test_report.py"] = "# days_old, from report.sh\nRUN = ['bash', 'tools/report.sh']\n"
        code, out, written = self.run_condition({**before, **tests}, {**after, **tests})
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertIn(
            "function days_old, added lines 3, hunk @@ -1,4 +1,4 @@, tests of its file tests/test_report.py\n", written
        )

    def test_a_powershell_comment_or_header_is_read_only_after_the_blanks_pwsh_skips(self) -> None:
        # pwsh reads a `#` or a `function` after a file, group, record, or unit separator as part of a word, so the
        # line runs: `\x1c#x; Invoke-Helper` calls Invoke-Helper, and `\x1cfunction Get-Gone {` defines nothing.
        powershell = "function Invoke-Helper {\n    1\n}\n"
        before = {"tools/helper.ps1": powershell}
        after = {"tools/helper.ps1": powershell.replace("1", "2")}
        test = {"tests/test-helper.ps1": ". ./tools/helper.ps1\n\x1c#x; Invoke-Helper\n"}
        self.assertEqual((1, "UNTESTED 0 given=0\n", ""), self.run_condition({**before, **test}, {**after, **test}))
        # After a tab and a no-break space, both blanks pwsh skips, the line is a comment, which names nothing.
        test = {"tests/test-helper.ps1": ". ./tools/helper.ps1\n\t\xa0# Invoke-Helper\n"}
        code, out, written = self.run_condition({**before, **test}, {**after, **test})
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertTrue(written.startswith("UNTESTED tools/helper.ps1:1 function Invoke-Helper, added lines 2, "))
        # Removed lines holding `\x1ffunction Get-Gone` remove no definition: they were the body of the one around them.
        # (U+001F, since str.splitlines, which diff_of reads with, breaks a line at U+001C to U+001E and git does not.)
        outer = "function Get-Outer {\n    1\n\x1ffunction Get-Gone {\n    2\n}\n}\n"
        before = {"tools/outer.ps1": outer}
        after = {"tools/outer.ps1": outer.replace("\x1ffunction Get-Gone {\n    2\n}\n", "")}
        code, out, written = self.run_condition(before, after)
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertTrue(written.startswith("UNTESTED tools/outer.ps1:1 function Get-Outer, added lines none "), written)

    def test_a_powershell_function_after_another_statement_or_named_on_the_next_line_is_read(self) -> None:
        # pwsh defines a function whose header follows another statement's end on its line, or whose name follows
        # `function` on the next line, so a change inside either is a change to that function.
        for name, script, line in (
            ("after a statement", "Set-StrictMode -Version Latest; function Get-Age {\n    1\n}\n", 2),
            ("name on the next line", "function\nGet-Age {\n    1\n}\n", 3),
        ):
            with self.subTest(name=name):
                after = {"tools/age.ps1": script.replace("1", "2")}
                code, out, written = self.run_condition({"tools/age.ps1": script}, after)
                self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
                self.assertTrue(
                    written.startswith(f"UNTESTED tools/age.ps1:1 function Get-Age, added lines {line}, "), written
                )
        # Removed lines holding either form remove a definition, so the function around them is not changed.
        for name, inner in (
            ("after a statement", "    Set-Location .; function Get-Gone {\n        2\n    }\n"),
            ("name on the next line", "    function\n    Get-Gone {\n        2\n    }\n"),
        ):
            with self.subTest(name=f"removed, {name}"):
                outer = f"function Get-Outer {{\n    1\n{inner}}}\n"
                after = {"tools/outer.ps1": outer.replace(inner, "")}
                self.assertEqual((1, "UNTESTED 0 given=0\n", ""), self.run_condition({"tools/outer.ps1": outer}, after))

    def test_a_brace_in_a_powershell_string_or_comment_ends_no_function(self) -> None:
        script = "function Get-Age {\n    '}' # }\n    1\n}\nfunction Get-Next {\n    3\n}\n"
        after = {"tools/age.ps1": script.replace("    1", "    2")}
        code, out, written = self.run_condition({"tools/age.ps1": script}, after)
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertTrue(written.startswith("UNTESTED tools/age.ps1:1 function Get-Age, added lines 3, "), written)

    def test_a_removed_powershell_header_is_read_in_the_text_around_it(self) -> None:
        # The removed lines are read where they stood in the base: a header inside a block comment or a here-string
        # the lines around them open is no definition, so the function around them is changed; and a header after a
        # string the removed lines open and lines after them close is no definition either.
        for name, outer, removed in (
            (
                "inside a block comment",
                "function Get-Outer {\n    <#\n    function Old {\n    }\n    #>\n    1\n}\n",
                "    function Old {\n    }\n",
            ),
            (
                "inside a here-string",
                "function Get-Outer {\n    $text = @'\n    function Old {\n    }\n'@\n    1\n}\n",
                "    function Old {\n    }\n",
            ),
        ):
            with self.subTest(name=name):
                after = {"tools/outer.ps1": outer.replace(removed, "")}
                code, out, written = self.run_condition({"tools/outer.ps1": outer}, after)
                self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
                self.assertTrue(
                    written.startswith("UNTESTED tools/outer.ps1:1 function Get-Outer, added lines none "), written
                )
        # A removed block that opens a here-string its last removed line closes, then removes a real header: the
        # header is a definition removed, read after the string the block itself closes.
        outer = "function Get-Outer {\n    1\n}\n$text = @'\nfunction Fake {\n'@\nfunction Get-Gone {\n    2\n}\n"
        after = {"tools/outer.ps1": "function Get-Outer {\n    1\n}\n"}
        self.assertEqual((1, "UNTESTED 0 given=0\n", ""), self.run_condition({"tools/outer.ps1": outer}, after))

    def test_a_powershell_test_s_comments_are_read_as_pwsh_reads_them(self) -> None:
        powershell = "function Invoke-Helper {\n    1\n}\n"
        before = {"tools/helper.ps1": powershell}
        after = {"tools/helper.ps1": powershell.replace("1", "2")}
        # A `<#` inside a line comment or a string opens no block comment, so the call between them is code.
        for name, text in (
            ("in a line comment", "# see <#\nInvoke-Helper\n# end #>\n"),
            ("in a string", "Write-Host '<#'\nInvoke-Helper\nWrite-Host '#>'\n"),
        ):
            with self.subTest(name=name):
                test = {"tests/test-helper.ps1": f". ./tools/helper.ps1\n{text}"}
                self.assertEqual(
                    (1, "UNTESTED 0 given=0\n", ""), self.run_condition({**before, **test}, {**after, **test})
                )
        # A comment after a command names nothing.
        test = {"tests/test-helper.ps1": ". ./tools/helper.ps1\nInvoke-Other # Invoke-Helper\n"}
        code, out, written = self.run_condition({**before, **test}, {**after, **test})
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertTrue(written.startswith("UNTESTED tools/helper.ps1:1 function Invoke-Helper, added lines 2, "))

    def test_a_bash_function_spans_the_lines_bash_reads_it_over(self) -> None:
        # A brace in a quoted string ends nothing, and a header-shaped line in a here-document's body defines nothing.
        script = "#!/usr/bin/env bash\nf() {\n  echo \"}\" # }\n  git push\n}\ncat <<'EOF'\nk() {\n  text\nEOF\n"
        after = script.replace("git push", "git push --dry-run").replace("  text", "  other")
        code, out, written = self.run_condition({"tools/tool.sh": script}, {"tools/tool.sh": after})
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertTrue(written.startswith("UNTESTED tools/tool.sh:2 function f, added lines 4, "), written)

    def test_a_removed_bash_function_needs_no_test(self) -> None:
        kept = "#!/usr/bin/env bash\nf() {\n  echo 1\n}\n"
        before = {"tools/tool.sh": f"{kept}\ng() {{\n  echo 2\n}}\n"}
        self.assertEqual((1, "UNTESTED 0 given=0\n", ""), self.run_condition(before, {"tools/tool.sh": kept}))

    def test_removed_bash_lines_the_grammar_cannot_read_alone_change_the_function_around_them(self) -> None:
        # `if true; then` and `fi`, each removed alone, are no Bash the grammar reads, so neither is a definition of
        # its own, and each is a change to the function that held it.
        before = {"tools/tool.sh": "#!/usr/bin/env bash\nf() {\n  echo 1\n  if true; then\n    echo 2\n  fi\n}\n"}
        after = {"tools/tool.sh": "#!/usr/bin/env bash\nf() {\n  echo 1\n    echo 2\n}\n"}
        code, out, written = self.run_condition(before, after)
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertTrue(
            written.startswith("UNTESTED tools/tool.sh:2 function f, added lines none (it only removes lines), "),
            written,
        )

    def test_a_bash_test_s_comment_inside_a_substitution_or_an_array_names_nothing(self) -> None:
        tool = {"tools/report.sh": "#!/usr/bin/env bash\ndays_old() {\n  echo 1\n}\n"}
        changed = {"tools/report.sh": tool["tools/report.sh"].replace("echo 1", "echo 2")}
        test = {
            "tests/test-report.sh": (
                "#!/usr/bin/env bash\nout=$(\n  # days_old is not run here\n  bash tools/report.sh --check\n)\n"
                "args=(\n  # days_old\n  --flag\n)\n"
            )
        }
        code, out, written = self.run_condition({**tool, **test}, {**changed, **test})
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertTrue(written.startswith("UNTESTED tools/report.sh:2 function days_old, "), written)

    def test_a_bash_file_the_grammar_refuses_is_listed_as_unparsed(self) -> None:
        before = {"tools/broken.sh": "#!/usr/bin/env bash\nf() {\n  echo 1\n}\n"}
        after = {"tools/broken.sh": "#!/usr/bin/env bash\nf() {\n  echo 'x\n}\n"}
        code, out, written = self.run_condition(before, after)
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertEqual("UNPARSED tools/broken.sh: BashSyntaxError: a single quote is not closed\n", written)

    def test_a_lone_cr_ends_no_line_where_the_diff_numbers_lines(self) -> None:
        # git ends a line at LF alone, so the function starts on line 2 of the hunk git wrote, as Bash reads it too.
        bash = "# note\rmore\nf() {\n  echo changed\n}\n"
        diff = (
            "diff --git a/tools/tool.sh b/tools/tool.sh\n--- a/tools/tool.sh\n+++ b/tools/tool.sh\n"
            "@@ -1,4 +1,4 @@\n # note\rmore\n f() {\n-  echo old\n+  echo changed\n }\n"
        )
        code, out, written = self.run_condition({"tools/tool.sh": bash}, {"tools/tool.sh": bash}, extra=diff)
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertIn("UNTESTED tools/tool.sh:2 function f, added lines 3, ", written)

    def test_fixtures_are_neither_code_to_test_nor_tests(self) -> None:
        fixture = "tests/fixtures/skill-evals/x/head"
        before = {f"{fixture}/app/service.py": SERVICE, "app/service.py": SERVICE}
        after = {
            f"{fixture}/app/service.py": SERVICE.replace("check=False", "check=True"),
            "app/service.py": SERVICE.replace("check=False", "check=True"),
            f"{fixture}/tests/test_service.py": "import service\n\nservice.run(['x'])\n",
        }
        code, out, written = self.run_condition(before, after)
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertTrue(written.startswith("UNTESTED app/service.py:8 function run, "), written)
        self.assertIn(", tests of its file none\n", written)

    def test_a_python_file_ast_cannot_read_is_listed_as_unparsed(self) -> None:
        code, out, written = self.run_condition({"app/broken.py": "x = 1\n"}, {"app/broken.py": "def x(:\n"})
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertTrue(written.startswith("UNPARSED app/broken.py: PythonRefused: "), written)

    def test_python_nested_past_the_parsers_stack_is_unparsed_or_unreadable_rather_than_a_failure(self) -> None:
        # ast raises MemoryError for a unary chain this long, which python_reader refuses as source it cannot parse.
        nested = "x = " + "-" * 100_000 + "1\n"
        code, out, written = self.run_condition({"app/deep.py": "x = 1\n"}, {"app/deep.py": nested})
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertEqual("UNPARSED app/deep.py: PythonRefused: nests deeper than the Python parser can read\n", written)
        service = {"app/service.py": SERVICE}
        changed = {"app/service.py": SERVICE.replace("sum(values)", "sum(values) or 0")}
        deep_test = {"tests/test_service.py": "import service\n\n" + nested}
        code, out, written = self.run_condition({**service, **deep_test}, {**changed, **deep_test})
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertTrue(
            written.startswith(
                'UNREADABLE "tests/test_service.py": PythonRefused: nests deeper than the Python parser can read\n'
                "\nUNTESTED app/service.py:4 function total, "
            ),
            written,
        )

    def test_a_test_ast_or_tokenize_cannot_read_names_nothing_and_is_reported_by_name(self) -> None:
        tool, report = "def main():\n    return 0\n", "#!/usr/bin/env bash\ndays_old() {\n  echo 1\n}\n"
        before = {"tools/tool.py": tool, "tools/report.sh": report}
        after = {"tools/tool.py": tool.replace("0", "1"), "tools/report.sh": report.replace("echo 1", "echo 2")}
        # tokenize cannot finish an unterminated string, so the comment is all that names the script and the function.
        tests = {"tests/test_tool.py": '# runs tools/tool.py and tools/report.sh: days_old\nx = """\n'}
        code, out, written = self.run_condition({**before, **tests}, {**after, **tests})
        # The line goes to the file the reviewer reads, first, never to stdout, which no reader reads.
        self.assertEqual((0, "UNTESTED 2 given=2\n"), (code, out))
        self.assertTrue(written.startswith('UNREADABLE "tests/test_tool.py": TokenError: '), written)
        self.assertIn("UNTESTED tools/tool.py:1 function main, ", written)
        self.assertIn("UNTESTED tools/report.sh:2 function days_old, ", written)
        # A test ast cannot read names nothing through its imports either, and says so.
        service = {"app/service.py": SERVICE}
        changed = {"app/service.py": SERVICE.replace("sum(values)", "sum(values) or 0")}
        broken = {"tests/test_service.py": "import service\n\nassert service.total([]) == 0\ndef x(:\n"}
        code, out, written = self.run_condition({**service, **broken}, {**changed, **broken})
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertTrue(written.startswith('UNREADABLE "tests/test_service.py": PythonRefused: '), written)
        self.assertIn("\n\nUNTESTED app/service.py:4 function total, ", written)

    def test_the_entries_are_bounded_and_the_rest_named(self) -> None:
        # Twenty entries at most, each hunk cut to 900 characters, so the file stays under the 32 KiB a review gives a
        # specialist even when every entry's header and hunk are long.
        name = "a_function_with_a_long_name_" + "x" * 40
        body = "".join(f"    value_{line} = {'y' * 60}\n" for line in range(30))
        before = {f"app/module_{n:02}.py": f"def {name}():\n{body}" for n in range(25)}
        after = {path: text.replace("value_", "changed_") for path, text in before.items()}
        code, out, written = self.run_condition(before, after)
        self.assertEqual((0, "UNTESTED 25 given=20\n"), (code, out))
        self.assertEqual(20, written.count("\nUNTESTED ") + written.startswith("UNTESTED "))
        self.assertTrue(written.endswith("\nOMITTED 5 more entries past the first 20\n"), written[-200:])
        self.assertLess(len(written.encode("utf-8")), 32 * 1024)
        self.assertIn("y…\n", written)

    def entries(self, before: dict[str, str], after: dict[str, str]) -> tuple[int, str, list[dict[str, Any]], str]:
        """The condition's exit status, its stdout, the entries it gave as data, and its text, run as a review that
        reads entries runs it."""
        data = self.output.with_name("entries.json")
        data.unlink(missing_ok=True)
        environment = {
            "CODE_REVIEW_DIFF_FILE": str(self.diff),
            "CODE_REVIEW_CONDITION_OUTPUT": str(self.output),
            "CODE_REVIEW_CONDITION_ENTRIES": str(data),
        }
        code, out, written = self.run_condition(before, after, environment)
        return code, out, json.loads(data.read_bytes()) if data.exists() else [], written

    def test_a_review_that_reads_entries_is_given_each_as_data_and_no_list_in_the_text(self) -> None:
        after = {"app/service.py": SERVICE.replace("sum(values)", "sum(values) or 0")}
        code, out, entries, written = self.entries({"app/service.py": SERVICE}, after)
        self.assertEqual((0, "UNTESTED 1 given=1\n", ""), (code, out, written))
        text = self.run_condition({"app/service.py": SERVICE}, after)[2]
        self.assertEqual(
            [{"path": "app/service.py", "line": 4, "name": "function total", "text": text.removesuffix("\n")}],
            entries,
        )

    def test_every_entry_is_given_as_data_and_those_past_two_hundred_without_text(self) -> None:
        before = {"app/service.py": "".join(f"def f{n}():\n    return 1\n" for n in range(205))}
        after = {"app/service.py": before["app/service.py"].replace("return 1", "return 2")}
        code, out, entries, written = self.entries(before, after)
        self.assertEqual((0, "UNTESTED 205 given=200\n", ""), (code, out, written))
        self.assertEqual([f"function f{n}" for n in range(205)], [entry["name"] for entry in entries])
        self.assertEqual([True] * 200 + [False] * 5, ["text" in entry for entry in entries])

    def test_entries_no_test_names_come_before_converted_ones(self) -> None:
        source = (
            "import json_writer\nimport json\n\n\ndef save(value):\n    return json.dumps(value)\n\n\n"
            "class Store:\n    def put(self, value):\n        return 1\n"
        )
        test = {"tests/test_service.py": "import service\n\nservice.save(1)\n"}
        before = {"app/service.py": source, **test}
        changed = source.replace("return json.dumps(value)", "return json_writer.dumps(value)")
        after = {"app/service.py": changed.replace("return 1", "return 2"), **test}
        _, _, entries, _ = self.entries(before, after)
        self.assertEqual(["method Store.put", "function save"], [entry["name"] for entry in entries])
        self.assertTrue(entries[1]["text"].startswith("CONVERTED "))
        text = self.run_condition(before, after)[2]
        self.assertLess(text.index("CONVERTED "), text.index("UNTESTED "), "an older review's file keeps its order")

    def test_a_file_s_own_entry_has_no_line_and_a_long_name_is_cut(self) -> None:
        name = "f" * 300
        after = {"app/bad.py": "def (:\n", "app/long.py": f"def {name}():\n    return 1\n"}
        _, _, entries, _ = self.entries({}, after)
        self.assertEqual(
            [("app/bad.py", None, "the whole file"), ("app/long.py", 1, f"function {'f' * 190}…")],
            [(entry["path"], entry["line"], entry["name"]) for entry in entries],
        )
        self.assertEqual(200, len(entries[1]["name"]))

    def test_lines_about_unread_files_stay_in_the_text_beside_entries(self) -> None:
        before = {"app/service.py": SERVICE, "tests/test_service.py": "import service\ndef x(:\n"}
        after = {**before, "app/service.py": SERVICE.replace("sum(values)", "sum(values) or 0")}
        _, _, entries, written = self.entries(before, after)
        self.assertEqual(1, len(entries))
        self.assertTrue(written.startswith('UNREADABLE "tests/test_service.py": '), written)
        self.assertNotIn("UNTESTED", written)

    def test_a_route_that_closes_gives_no_entries(self) -> None:
        self.assertEqual((1, "UNTESTED 0 given=0\n", [], ""), self.entries({}, {"README.md": "x\n"}))

    def test_a_header_is_read_only_before_a_file_s_first_hunk_and_a_quoted_one_is_decoded(self) -> None:
        # Added lines that begin `++ ` read `+++ ` in the diff, as a removed `-- ` line reads `--- `: content, which
        # names no file and holds no quoting to decode, however it is written.
        text = 'TEXT = """\n++ "oops\n++ b/app/other.py\n"""\n' + SERVICE.replace("sum(values)", "sum(values) or 0")
        name, quoted = "app/résumé.py", "app/r\\303\\251sum\\303\\251.py"
        diff = diff_of({name: '"""\n-- "gone\n"""\n' + SERVICE}, {name: text})
        diff = diff.replace(f"--- a/{name}\n", f'--- "a/{quoted}"\n').replace(f"+++ b/{name}\n", f'+++ "b/{quoted}"\n')
        self.assertIn('\n+++ "oops\n+++ b/app/other.py\n', diff)
        self.assertIn('\n--- "gone\n', diff)
        code, out, written = self.run_condition({name: text}, {name: text}, extra=diff)
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertTrue(written.startswith(f"UNTESTED {name}:8 function total, added lines 9, hunk "), written)

    def test_a_changed_path_that_could_name_a_file_outside_the_snapshot_is_refused_and_never_read(self) -> None:
        outside = self.root.parent / "outside.py"
        outside.write_text("def private_name_xyz():\n    pass\n", encoding="utf-8")
        safe = {"app/service.py": SERVICE.replace("sum(values)", "sum(values) or 0")}
        # This platform's absolute path to the file, in its own form and with forward slashes: a drive and
        # backslashes on Windows, a root elsewhere.
        for path in (
            "tools\\..\\..\\outside.py",
            "../outside.py",
            "tools/../../outside.py",
            str(outside.resolve()),
            outside.resolve().as_posix(),
        ):
            quoted = '"b/' + path.replace("\\", "\\\\") + '"' if "\\" in path else f"b/{path}"
            section = (
                f"diff --git a/x b/x\nnew file mode 100644\n--- /dev/null\n+++ {quoted}\n"
                "@@ -0,0 +1,2 @@\n+def something_else():\n+    pass\n"
            )
            refusal = (
                f"REFUSED {json.dumps(path)}: a path that could name a file outside the snapshot, so no definition "
                "in it was read; judge it from the diff\n"
            )
            with self.subTest(path=path):
                code, out, written = self.run_condition({"app/service.py": SERVICE}, safe, extra=section)
                self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
                self.assertTrue(written.startswith(refusal + "\nUNTESTED app/service.py:4 function total"), written)
                self.assertNotIn("private_name_xyz", written)
                # Alone, it still opens the route, naming the file, so the route never closes over a file nothing
                # read.
                self.assertEqual((0, "UNTESTED 0 given=0\n", refusal), self.run_condition({}, {}, extra=section))

    def test_a_refused_path_s_nearest_admitted_form_is_read(self) -> None:
        # A name git allows on POSIX but the snapshot refuses opens the route; the same name without the refused
        # character is read as any other. The snapshot holds no file under the refused name, so its change comes in
        # through the diff alone.
        for name in ("app/why?.py", "app/why.py"):
            with self.subTest(name=name):
                before, after = {name: SERVICE}, {name: SERVICE.replace("sum(values)", "0")}
                refused = name.endswith("?.py")
                if refused:
                    code, out, written = self.run_condition({}, {}, extra=diff_of(before, after))
                else:
                    code, out, written = self.run_condition(before, after)
                self.assertEqual((0, f"UNTESTED {0 if refused else 1} given={0 if refused else 1}\n"), (code, out))
                self.assertEqual(refused, written.startswith(f"REFUSED {json.dumps(name)}"), written)

    def test_a_hunk_header_line_number_past_the_digit_limit_fails_the_review_naming_the_header(self) -> None:
        section = (
            "diff --git a/app/a.py b/app/a.py\n--- a/app/a.py\n+++ b/app/a.py\n"
            f"@@ -1,1 +{'9' * 5000},1 @@\n-x = 1\n+x = 2\n"
        )
        same = {"app/a.py": "x = 2\n"}
        code, out, written = self.run_condition(same, same, extra=section)
        self.assertEqual((2, ""), (code, written))
        self.assertTrue(out.startswith("FAILED ValueError: the hunk header '@@ -1,1 +999"), out)
        self.assertNotIn("integer string conversion", out)

    def test_a_snapshot_it_cannot_read_fails_the_review_rather_than_closing_the_route(self) -> None:
        before = {"app/service.py": SERVICE}
        after = {"app/service.py": SERVICE.replace("check=False", "check=True")}
        # The diff leaves app/service.py at the head, but the snapshot does not hold it.
        diff = diff_of(before, after)
        self.diff.write_bytes(diff.encode("utf-8"))
        environment = {"CODE_REVIEW_DIFF_FILE": str(self.diff), "CODE_REVIEW_CONDITION_OUTPUT": str(self.output)}
        clean = {key: value for key, value in os.environ.items() if not key.startswith("CODE_REVIEW_")}
        for root, reason in (
            (self.root, 'the snapshot holds no "app/service.py", which the diff leaves at the head'),
            (self.root / "absent", f"the snapshot {json.dumps((self.root / 'absent').as_posix())} is missing"),
        ):
            with self.subTest(reason=reason):
                finished = subprocess.run(
                    [sys.executable, "-B", str(SCRIPT), "--source-root", str(root)],
                    env={**clean, **environment},
                    capture_output=True,
                    check=False,
                    timeout=120,
                )
                self.assertEqual(
                    (2, f"FAILED MissingEvidence: {reason}\n"), (finished.returncode, finished.stdout.decode("utf-8"))
                )
                self.assertFalse(self.output.exists())

    def test_a_changed_script_the_snapshot_records_as_excluded_opens_the_route_for_review_from_the_diff(self) -> None:
        before = {"app/service.py": SERVICE, "app/other.py": SERVICE}
        after = {
            "app/service.py": SERVICE.replace("check=False", "check=True"),
            "app/other.py": SERVICE.replace("sum(values)", "sum(values) or 0"),
        }
        self.diff.write_bytes(diff_of(before, after).encode("utf-8"))
        self.head({"app/other.py": after["app/other.py"]})
        manifest = {"excluded_paths": {"app/service.py": "file-size-limit"}}
        (self.root / "source-snapshot.json").write_bytes(json.dumps(manifest).encode("utf-8"))
        environment = {"CODE_REVIEW_DIFF_FILE": str(self.diff), "CODE_REVIEW_CONDITION_OUTPUT": str(self.output)}
        clean = {key: value for key, value in os.environ.items() if not key.startswith("CODE_REVIEW_")}
        finished = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--source-root", str(self.root)],
            env={**clean, **environment},
            capture_output=True,
            check=False,
            timeout=120,
        )
        self.assertEqual((0, "UNTESTED 2 given=2\n"), (finished.returncode, finished.stdout.decode("utf-8")))
        written = self.output.read_bytes().decode("utf-8")
        self.assertTrue(
            written.startswith(
                "EXCLUDED app/service.py: the snapshot leaves it out (file-size-limit), so no definition in it was "
                "read; review its hunks from the diff, hunks @@ -6,4 +6,4 @@\n@@ -6,4 +6,4 @@\n"
            ),
            written,
        )
        self.assertIn("\n\nUNTESTED app/other.py:4 function total, added lines 5, ", written)
        # Recorded for another path, the exclusion excuses nothing: a file the snapshot lacks is still missing.
        manifest = {"excluded_paths": {"app/elsewhere.py": "file-size-limit"}}
        (self.root / "source-snapshot.json").write_bytes(json.dumps(manifest).encode("utf-8"))
        self.output.unlink()
        finished = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--source-root", str(self.root)],
            env={**clean, **environment},
            capture_output=True,
            check=False,
            timeout=120,
        )
        self.assertEqual(
            (2, 'FAILED MissingEvidence: the snapshot holds no "app/service.py", which the diff leaves at the head\n'),
            (finished.returncode, finished.stdout.decode("utf-8")),
        )
        self.assertFalse(self.output.exists())

    def run_held(
        self, before: dict[str, str], after: dict[str, str], absent: tuple[str, ...] = ()
    ) -> tuple[int, str, str]:
        """The condition's result, run as a review runs it on a head holding `after`, each file under an agent folder at
        the path the snapshot holds it at, which its manifest records, and each path in `absent` recorded but not
        fetched, as a lazy snapshot leaves an unchanged file it has not fetched."""
        shutil.rmtree(self.root)
        self.root.mkdir()
        held = {
            relative: "source-snapshot-text/"
            + "/".join("dot-claude" if part == ".claude" else part for part in relative.split("/"))
            for relative in after
            if ".claude" in relative.split("/")
        }
        self.diff.write_bytes(diff_of(before, after).encode("utf-8"))
        self.head({held.get(relative, relative): text for relative, text in after.items() if relative not in absent})
        self.head({"source-snapshot.json": json.dumps({"excluded_paths": {}, "held": held})})
        environment = {"CODE_REVIEW_DIFF_FILE": str(self.diff), "CODE_REVIEW_CONDITION_OUTPUT": str(self.output)}
        clean = {key: value for key, value in os.environ.items() if not key.startswith("CODE_REVIEW_")}
        finished = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--source-root", str(self.root)],
            env={**clean, **environment},
            capture_output=True,
            check=False,
            timeout=120,
        )
        self.assertFalse((self.root / ".claude").exists())
        written = self.output.read_bytes().decode("utf-8") if self.output.exists() else ""
        self.output.unlink(missing_ok=True)
        return finished.returncode, finished.stdout.decode("utf-8"), written

    def test_a_changed_script_in_an_agent_folder_is_read_where_the_snapshot_holds_it(self) -> None:
        script = ".claude/skills/tool/scripts/tool.py"
        before = {script: SERVICE}
        after = {script: SERVICE.replace("sum(values)", "sum(values) or 0")}
        code, out, written = self.run_held(before, after)
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertTrue(
            written.startswith(f"UNTESTED {script}:4 function total, added lines 5, hunk @@ -2,7 +2,7 @@, "), written
        )

    def test_a_suite_in_an_agent_folder_is_read_where_the_snapshot_holds_it_and_names_what_it_tests(self) -> None:
        script = ".claude/skills/tool/scripts/tool.py"
        naming = "import tool\n\nassert tool.total([]) == 0\n"
        changed = SERVICE.replace("sum(values)", "sum(values) or 0")
        suite = ".claude/skills/tool/scripts/test_tool.py"
        self.assertEqual(
            (1, "UNTESTED 0 given=0\n", ""),
            self.run_held({script: SERVICE, suite: naming}, {script: changed, suite: naming}),
        )
        # A held file that is no suite, one outside every suite root, a held fixture, and a suite the lazy snapshot
        # records but has not fetched name nothing, so the function stays listed.
        for unread, absent in (
            (".claude/skills/tool/scripts/helper.py", ()),
            (".claude/tools/test_tool.py", ()),
            ("tests/fixtures/repo/.claude/test_tool.py", ()),
            (suite, (suite,)),
        ):
            with self.subTest(unread=unread, absent=absent):
                code, out, _written = self.run_held(
                    {script: SERVICE, unread: naming}, {script: changed, unread: naming}, absent
                )
                self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))

    def test_a_held_suite_holding_bytes_that_are_not_utf_8_is_read_and_names_what_it_tests(self) -> None:
        script = ".claude/skills/tool/scripts/tool.py"
        naming = "import tool\n\nassert tool.total([]) == 0\n# \udcff\n"
        changed = SERVICE.replace("sum(values)", "sum(values) or 0")
        suite = ".claude/skills/tool/scripts/test_tool.py"
        self.assertEqual(
            (1, "UNTESTED 0 given=0\n", ""),
            self.run_held({script: SERVICE, suite: naming}, {script: changed, suite: naming}),
        )

    def test_an_excluded_script_s_entry_names_every_hunk_and_gives_the_first(self) -> None:
        before = {"app/long.py": "".join(f"VALUE_{index} = {index}\n" for index in range(30))}
        after = {"app/long.py": before["app/long.py"].replace("VALUE_1 = 1", "VALUE_1 = 10").replace("= 25", "= 250")}
        self.diff.write_bytes(diff_of(before, after).encode("utf-8"))
        manifest = {"excluded_paths": {"app/long.py": "agent-instruction"}}
        (self.root / "source-snapshot.json").write_bytes(json.dumps(manifest).encode("utf-8"))
        environment = {"CODE_REVIEW_DIFF_FILE": str(self.diff), "CODE_REVIEW_CONDITION_OUTPUT": str(self.output)}
        clean = {key: value for key, value in os.environ.items() if not key.startswith("CODE_REVIEW_")}
        finished = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--source-root", str(self.root)],
            env={**clean, **environment},
            capture_output=True,
            check=False,
            timeout=120,
        )
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (finished.returncode, finished.stdout.decode("utf-8")))
        self.assertEqual(
            "EXCLUDED app/long.py: the snapshot leaves it out (agent-instruction), so no definition in it was read; "
            "review its hunks from the diff, hunks @@ -1,5 +1,5 @@, @@ -23,7 +23,7 @@\n"
            "@@ -1,5 +1,5 @@\n VALUE_0 = 0\n-VALUE_1 = 1\n+VALUE_1 = 10\n VALUE_2 = 2\n VALUE_3 = 3\n VALUE_4 = 4\n",
            self.output.read_bytes().decode("utf-8"),
        )

    def test_a_changed_script_its_manifest_records_excluded_is_withheld_though_a_file_answers_at_its_path(self) -> None:
        # The snapshot keeps the first spelling of a case-colliding path and leaves the other out as name-collision; on
        # a case-insensitive file system the kept file answers at the left-out path. Its bytes are another file's, so
        # the left-out script is withheld, never read: neither an UNTESTED entry for the kept file's definitions nor an
        # UNPARSED one for its text.
        manifest = json.dumps({"excluded_paths": {"tools/build.py": "name-collision"}})
        before = {"tools/build.py": SERVICE, "source-snapshot.json": manifest}
        after = {"tools/build.py": SERVICE.replace("sum(values)", "sum(values) or 0"), "source-snapshot.json": manifest}
        for kept in (SERVICE.replace("sum(values)", "sum(values) or 0"), "def (\n"):
            with self.subTest(kept=kept):
                self.diff.write_bytes(diff_of(before, after).encode("utf-8"))
                shutil.rmtree(self.root)
                self.head({"tools/build.py": kept, "source-snapshot.json": manifest})
                self.output.unlink(missing_ok=True)
                environment = {
                    "CODE_REVIEW_DIFF_FILE": str(self.diff),
                    "CODE_REVIEW_CONDITION_OUTPUT": str(self.output),
                }
                clean = {key: value for key, value in os.environ.items() if not key.startswith("CODE_REVIEW_")}
                finished = subprocess.run(
                    [sys.executable, "-B", str(SCRIPT), "--source-root", str(self.root)],
                    env={**clean, **environment},
                    capture_output=True,
                    check=False,
                    timeout=120,
                )
                self.assertEqual((0, "UNTESTED 1 given=1\n"), (finished.returncode, finished.stdout.decode("utf-8")))
                self.assertEqual(
                    "EXCLUDED tools/build.py: the snapshot leaves it out (name-collision), so no definition in it was "
                    "read; review its hunks from the diff, hunks @@ -2,7 +2,7 @@\n@@ -2,7 +2,7 @@\n \n \n def total("
                    "values):\n-    return sum(values)\n+    return sum(values) or 0\n \n \n def run(command):\n",
                    self.output.read_bytes().decode("utf-8"),
                )

    def test_a_copy_is_read_whole_so_a_definition_it_keeps_unchanged_from_its_source_is_listed(self) -> None:
        # The files-API route writes a copied file as git's copy block, whose patch holds only its changes against its
        # source. The checkout route gives the same file as an added one, every line added, so the copy is read whole
        # from the snapshot: a definition its patch leaves unchanged is listed too, with no hunk, since none of its
        # lines is an added line the reviewer could anchor on, and the definition's own lines in place of a hunk.
        source = "def run_check(check):\n    return 0\nX = 1\n"
        copy = "def run_check(check):\n    return 0\nX = 2\n"
        files = {"tools/a.py": source, "tools/b.py": copy}
        block = (
            "diff --git a/tools/a.py b/tools/b.py\ncopy from tools/a.py\ncopy to tools/b.py\n--- a/tools/a.py\n"
            "+++ b/tools/b.py\n@@ -1,3 +1,3 @@\n def run_check(check):\n     return 0\n-X = 1\n+X = 2\n"
        )
        code, out, written = self.run_condition(files, files, extra=block)
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertEqual(
            "UNTESTED tools/b.py:1 function run_check, added lines none in its hunks, hunk none, tests of its file "
            "none, copied from tools/a.py and read whole, so a line outside its hunks is no added line\n"
            "def run_check(check):\n    return 0\n",
            written,
        )

    def test_a_copy_s_definition_its_patch_changes_keeps_its_added_lines_and_hunk(self) -> None:
        source = "def run_check(check):\n    return 0\nX = 1\n"
        copy = "def run_check(check):\n    return 1\nX = 1\n"
        files = {"tools/a.py": source, "tools/b.py": copy}
        block = (
            "diff --git a/tools/a.py b/tools/b.py\ncopy from tools/a.py\ncopy to tools/b.py\n--- a/tools/a.py\n"
            "+++ b/tools/b.py\n@@ -1,3 +1,3 @@\n def run_check(check):\n-    return 0\n+    return 1\n X = 1\n"
        )
        code, out, written = self.run_condition(files, files, extra=block)
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertEqual(
            "UNTESTED tools/b.py:1 function run_check, added lines 2, hunk @@ -1,3 +1,3 @@, tests of its file none, "
            "copied from tools/a.py and read whole, so a line outside its hunks is no added line\n"
            "@@ -1,3 +1,3 @@\n def run_check(check):\n-    return 0\n+    return 1\n X = 1\n",
            written,
        )

    def test_a_copy_s_definition_a_hunk_only_removes_lines_from_names_that_hunk_with_no_added_line(self) -> None:
        source = "def run_check(check):\n    x = 1\n    return 0\n"
        copy = "def run_check(check):\n    return 0\n"
        files = {"tools/a.py": source, "tools/b.py": copy}
        block = (
            "diff --git a/tools/a.py b/tools/b.py\ncopy from tools/a.py\ncopy to tools/b.py\n--- a/tools/a.py\n"
            "+++ b/tools/b.py\n@@ -1,3 +1,2 @@\n def run_check(check):\n-    x = 1\n     return 0\n"
        )
        code, out, written = self.run_condition(files, files, extra=block)
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertEqual(
            "UNTESTED tools/b.py:1 function run_check, added lines none in its hunks, hunk @@ -1,3 +1,2 @@, tests of "
            "its file none, copied from tools/a.py and read whole, so a line outside its hunks is no added line\n"
            "@@ -1,3 +1,2 @@\n def run_check(check):\n-    x = 1\n     return 0\n",
            written,
        )

    def test_a_copy_github_gives_no_patch_for_is_read_whole_and_a_tested_definition_in_it_is_not_listed(self) -> None:
        source = "def run_check(check):\n    return 0\n\n\ndef helper():\n    return 1\n"
        block = (
            "diff --git a/tools/a.py b/tools/b.py\nsimilarity index 100%\ncopy from tools/a.py\ncopy to tools/b.py\n"
        )
        files = {"tools/a.py": source, "tools/b.py": source}
        code, out, written = self.run_condition(files, files, extra=block)
        self.assertEqual((0, "UNTESTED 2 given=2\n"), (code, out))
        self.assertEqual(
            "UNTESTED tools/b.py:1 function run_check, added lines none in its hunks, hunk none, tests of its file "
            "none, copied from tools/a.py and read whole, so a line outside its hunks is no added line\n"
            "def run_check(check):\n    return 0\n\n"
            "UNTESTED tools/b.py:5 function helper, added lines none in its hunks, hunk none, tests of its file "
            "none, copied from tools/a.py and read whole, so a line outside its hunks is no added line\n"
            "def helper():\n    return 1\n",
            written,
        )
        # A definition a test names is not listed, so a copy whose every definition is tested closes the route.
        tested = {**files, "tests/test_b.py": "from b import helper, run_check\n"}
        self.assertEqual((1, "UNTESTED 0 given=0\n", ""), self.run_condition(tested, tested, extra=block))

    def test_a_script_whose_block_holds_no_hunk_and_is_no_copy_is_never_read(self) -> None:
        # A mode change or a binary modification changes no definition, so its head is never parsed: one ast cannot
        # read gives no UNPARSED entry.
        files = {"app/broken.py": "def x(:\n"}
        blocks = {
            "mode": "diff --git a/app/broken.py b/app/broken.py\nold mode 100644\nnew mode 100755\n",
            "binary": "diff --git a/app/broken.py b/app/broken.py\nindex 1111111..2222222 100644\n"
            "Binary files a/app/broken.py and b/app/broken.py differ\n",
        }
        for form, block in blocks.items():
            with self.subTest(form=form):
                self.assertEqual((1, "UNTESTED 0 given=0\n", ""), self.run_condition(files, files, extra=block))

    def test_a_copy_the_snapshot_leaves_out_is_named_as_read_only_in_its_hunks_or_not_at_all(self) -> None:
        # An excluded copy is never read from the snapshot, so its entry says its hunks hold only its changes against
        # its source, and a copy GitHub gave no patch for, which no hunk reads, is named rather than passed over.
        manifest = json.dumps({"excluded_paths": {".claude/tools/b.py": "agent-instruction"}})
        files = {".claude/tools/a.py": "def run_check(check):\n    return 0\nX = 1\n", "source-snapshot.json": manifest}
        header = "diff --git a/.claude/tools/a.py b/.claude/tools/b.py\n"
        moves = "copy from .claude/tools/a.py\ncopy to .claude/tools/b.py\n"
        patch = (
            "--- a/.claude/tools/a.py\n+++ b/.claude/tools/b.py\n@@ -1,3 +1,3 @@\n def run_check(check):\n"
            "     return 0\n-X = 1\n+X = 2\n"
        )
        code, out, written = self.run_condition(files, files, extra=header + moves + patch)
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertEqual(
            "EXCLUDED .claude/tools/b.py: the snapshot leaves it out (agent-instruction), so no definition in it was "
            "read; review its hunks from the diff, hunks @@ -1,3 +1,3 @@, copied from .claude/tools/a.py, so they "
            "hold only its changes against it and no line it keeps\n"
            "@@ -1,3 +1,3 @@\n def run_check(check):\n     return 0\n-X = 1\n+X = 2\n",
            written,
        )
        code, out, written = self.run_condition(files, files, extra=header + "similarity index 100%\n" + moves)
        self.assertEqual((0, "UNTESTED 1 given=1\n"), (code, out))
        self.assertEqual(
            "EXCLUDED .claude/tools/b.py: the snapshot leaves it out (agent-instruction), so no definition in it was "
            "read; review its hunks from the diff, hunks none, copied from .claude/tools/a.py with no patch, so no "
            "line of it is in the diff\n",
            written,
        )

    def test_a_condition_run_without_its_inputs_fails_the_review(self) -> None:
        self.assertEqual(
            (
                2,
                "FAILED CODE_REVIEW_DIFF_FILE and CODE_REVIEW_CONDITION_OUTPUT not set; a review sets them for a "
                "condition\n",
                "",
            ),
            self.run_condition({}, {}, environment={}),
        )

    def test_an_unexpected_failure_fails_the_review_rather_than_closing_the_route(self) -> None:
        missing = {"CODE_REVIEW_DIFF_FILE": str(self.root / "absent.patch"), "CODE_REVIEW_CONDITION_OUTPUT": "x"}
        code, out, _ = self.run_condition({}, {}, environment=missing)
        self.assertEqual(2, code)
        self.assertTrue(out.startswith("FAILED FileNotFoundError: "), out)


@contextlib.contextmanager
def unlistable(folder: Path) -> Iterator[None]:
    """`folder` as one whose listing is refused: os.scandir and os.listdir raise PermissionError naming it, so
    Path.iterdir raises on every supported Python, while Path.glob and Path.rglob match nothing in it. Its stat, and
    every other folder, are read as they are."""

    def refusing(real: Callable[..., Any]) -> Callable[..., Any]:
        def call(path: Any = ".", *rest: Any, **options: Any) -> Any:
            if isinstance(path, (str, os.PathLike)) and Path(path) == folder:
                raise PermissionError(13, "Permission denied", str(path))
            return real(path, *rest, **options)

        return call

    with contextlib.ExitStack() as stack:
        for name in ("scandir", "listdir"):
            stack.enter_context(mock.patch.object(os, name, refusing(getattr(os, name))))
        yield


class PresenceReadTests(unittest.TestCase):
    """suites() lists the suite roots through file_presence.matching, and entries() asks file_presence whether each
    changed script is at its head, so a folder it cannot list raises, and a head of another kind or that it cannot
    stat is named so, rather than reading as no suite or as a script the snapshot lacks."""

    @override
    def setUp(self) -> None:
        sys.path.insert(0, str(SCRIPT.parent))
        sys.path.insert(0, str(SCRIPT.parents[4] / "skills" / "ejryan89-skill-core" / "scripts"))
        import conditions
        import file_presence
        import untested_functions

        self.module = untested_functions
        self.file_presence = file_presence
        self.missing_evidence = conditions.MissingEvidence
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_a_comment_after_a_lone_cr_is_a_comment_as_python_reads_it(self) -> None:
        # Python ends a line at a lone CR, so the call after `#` is a comment's text, never a call a test makes.
        self.assertNotIn("f", self.module._code_text("tests/test_x.py", "import x\r# f()\n").split())

    def test_a_powershell_function_named_outside_ascii_is_read_by_its_whole_name(self) -> None:
        # A dotless i folds to an ASCII letter when case is ignored, and \u00d6 does not.
        for name in ("\u0131ptal", "\u00d6deme", "Get-\u00d6deme"):
            with self.subTest(name=name):
                self.assertEqual([(0, name)], self.module.powershell_headers(f"function {name} {{\n}}\n"))

    def test_a_lone_cr_ends_a_powershell_comment_and_no_bash_one(self) -> None:
        # PowerShell ends a line at a lone CR, so the call after it is code; Bash reads the CR as part of the comment.
        self.assertIn("Invoke-Thing", self.module._code_text("tests/test_x.ps1", "# note\rInvoke-Thing\n").split())
        self.assertNotIn("run_thing", self.module._code_text("tests/test_x.sh", "# note\rrun_thing\n").split())

    def test_a_bash_test_s_comments_are_read_as_bash_reads_them(self) -> None:
        code = self.module._code_text("tests/test_x.sh", "run_thing # days_old\necho '# kept'\n").split()
        self.assertIn("run_thing", code)
        self.assertNotIn("days_old", code)
        self.assertIn("kept'", code)

    def test_a_bash_test_the_grammar_refuses_raises_rather_than_naming_anything(self) -> None:
        with self.assertRaises(ValueError):
            self.module._code_text("tests/test_x.sh", "days_old 'x\n")

    def test_suites_keeps_each_suite_file_and_passes_over_a_folder_named_like_one(self) -> None:
        (self.root / "tests" / "deep").mkdir(parents=True)
        (self.root / "tests" / "deep" / "test_real.py").write_text(
            "def test_x():\n    pass\n", encoding="utf-8", newline="\n"
        )
        (self.root / "tests" / "test_folder.py").mkdir()
        self.assertEqual({"tests/deep/test_real.py": "def test_x():\n    pass\n"}, self.module.suites(self.root))

    def test_suites_passes_over_a_file_under_a_suite_root_that_is_not_a_suite(self) -> None:
        (self.root / "tests").mkdir()
        (self.root / "tests" / "helper.py").write_text("def run():\n    pass\n", encoding="utf-8", newline="\n")
        (self.root / "tests" / "test_real.py").write_text("pass\n", encoding="utf-8", newline="\n")
        self.assertEqual({"tests/test_real.py": "pass\n"}, self.module.suites(self.root))

    def test_suites_refuses_a_folder_it_cannot_list(self) -> None:
        deep = self.root / "tests" / "deep"
        deep.mkdir(parents=True)
        (deep / "test_real.py").write_text("pass\n", encoding="utf-8", newline="\n")
        with unlistable(deep), self.assertRaises(PermissionError) as raised:
            self.module.suites(self.root)
        self.assertEqual(str(deep), raised.exception.filename)

    def test_suites_never_lists_the_fixtures_so_a_folder_it_cannot_list_inside_them_is_passed_over(self) -> None:
        fixture = self.root / "tests" / "fixtures" / "deep"
        fixture.mkdir(parents=True)
        (fixture / "test_fixture.py").write_text("pass\n", encoding="utf-8", newline="\n")
        (self.root / "tests" / "test_real.py").write_text("pass\n", encoding="utf-8", newline="\n")
        with unlistable(fixture):
            self.assertEqual({"tests/test_real.py": "pass\n"}, self.module.suites(self.root))

    def test_entries_names_a_head_it_cannot_stat_so_never_counts_it_absent(self) -> None:
        head = self.root / "tool.py"
        head.write_text("def run():\n    return 1\n", encoding="utf-8")
        change = self.module.FileChange("tool.py", head)
        real_stat, real_is_file = Path.stat, Path.is_file

        def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            if path == head:
                raise PermissionError(13, "Permission denied", str(path))
            return real_stat(path, follow_symlinks=follow_symlinks)

        def is_file(path: Path, *rest: Any, **options: Any) -> bool:
            return False if path == head else real_is_file(path, *rest, **options)

        with (
            mock.patch.object(Path, "stat", stat),
            mock.patch.object(Path, "is_file", is_file),
            self.assertRaises(self.missing_evidence) as raised,
        ):
            self.module.entries(self.root, [change])
        self.assertEqual('the snapshot\'s "tool.py" cannot be examined: Permission denied', str(raised.exception))

    def test_entries_names_a_head_of_another_kind_so_and_a_link_to_nothing_as_not_held(self) -> None:
        (self.root / "folder.py").mkdir()
        cases = [("folder.py", 'the snapshot\'s "folder.py" is not a file')]
        if sys.platform != "win32":  # a symbolic link to a file needs a privilege on Windows
            (self.root / "linked.py").symlink_to(self.root / "nowhere.py")
            cases.append(("linked.py", 'the snapshot holds no "linked.py", which the diff leaves at the head'))
        for name, reason in cases:
            with self.subTest(name=name), self.assertRaises(self.missing_evidence) as raised:
                self.module.entries(self.root, [self.module.FileChange(name, self.root / name)])
            self.assertEqual(reason, str(raised.exception))

    def test_entries_withholds_an_excluded_script_whose_head_is_a_folder_rather_than_refusing_it(self) -> None:
        (self.root / "folder.py").mkdir()
        manifest = {"excluded_paths": {"folder.py": "file-size-limit"}}
        (self.root / "source-snapshot.json").write_bytes(json.dumps(manifest).encode("utf-8"))
        hunk = self.module.Hunk("@@ -1 +1 @@", "@@ -1 +1 @@\n-A = 1\n+A = 2\n")
        change = self.module.FileChange("folder.py", self.root / "folder.py", [hunk])
        self.assertEqual(
            [
                "EXCLUDED folder.py: the snapshot leaves it out (file-size-limit), so no definition in it was read; "
                "review its hunks from the diff, hunks @@ -1 +1 @@\n@@ -1 +1 @@\n-A = 1\n+A = 2\n\n"
            ],
            [found.text for found in self.module.entries(self.root, [change])],
        )


# The characters pwsh's own parser reads as blanks before a comment's `#`, before `function`, and between `function`
# and its name, each printed as a code point: every character of the Basic Multilingual Plane but a surrogate and a
# line break, placed there in turn.
# pwsh's own parser, compiled once, finds the characters it skips before a `#` and around `function`: run as script,
# its many parses outlast a busy runner. A name is compared ordinally, since PowerShell's `-eq` ignores a NUL.
PWSH_BLANKS = """\
Add-Type -TypeDefinition @'
using System.Collections.Generic;
using System.Management.Automation.Language;

public static class BlankProbe
{
    static bool DefinesFoo(string text)
    {
        Token[] tokens;
        ParseError[] errors;
        Ast ast = Parser.ParseInput(text, out tokens, out errors);
        var defined = ast.Find(node => node is FunctionDefinitionAst, true) as FunctionDefinitionAst;
        return defined != null && defined.Name == "Foo";
    }

    public static Dictionary<string, List<int>> Run()
    {
        var found = new Dictionary<string, List<int>> {
            { "comment", new List<int>() }, { "after", new List<int>() }, { "lead", new List<int>() },
            { "between", new List<int>() } };
        for (int code = 0; code <= 0xFFFF; code++)
        {
            if ((code >= 0xD800 && code <= 0xDFFF) || code == 10 || code == 13) continue;
            string c = ((char)code).ToString();
            Token[] tokens;
            ParseError[] errors;
            Parser.ParseInput(c + "#x", out tokens, out errors);
            if (tokens[0].Kind == TokenKind.Comment) found["comment"].Add(code);
            Parser.ParseInput("Foo" + c + "#x", out tokens, out errors);
            foreach (Token token in tokens)
                if (token.Kind == TokenKind.Comment && token.Text == "#x") found["after"].Add(code);
            if (DefinesFoo(c + "function Foo { 1 }")) found["lead"].Add(code);
            if (DefinesFoo("function" + c + "Foo { 1 }")) found["between"].Add(code);
        }
        return found;
    }
}
'@
[BlankProbe]::Run() | ConvertTo-Json -Compress
"""


class LineRangeTests(unittest.TestCase):
    def test_an_entry_names_at_most_max_line_ranges_runs_and_marks_the_cut(self) -> None:
        sys.path.insert(0, str(SCRIPT.parent))
        sys.path.insert(0, str(SCRIPT.parents[4] / "skills" / "ejryan89-skill-core" / "scripts"))
        import untested_functions

        self.assertEqual(10, untested_functions.MAX_LINE_RANGES)
        # Ten runs of added lines are all named; an eleventh is cut, and the cut says so.
        self.assertEqual(
            "1,3,5-6,8,10,12,14,16,18,20", untested_functions._line_ranges([1, 3, 5, 6, 8, *range(10, 21, 2)])
        )
        self.assertEqual("1,3,5,7,9,11,13,15,17,19,…", untested_functions._line_ranges(list(range(1, 22, 2))))
        self.assertEqual("none (it only removes lines)", untested_functions._line_ranges([]))


class BaseTextTests(unittest.TestCase):
    """The base a PowerShell file's removed lines are read in is rebuilt from the head and the diff, line for line."""

    def test_the_rebuilt_base_is_the_file_before_the_change(self) -> None:
        sys.path.insert(0, str(SCRIPT.parent))
        sys.path.insert(0, str(SCRIPT.parents[4] / "skills" / "ejryan89-skill-core" / "scripts"))
        import untested_functions

        base = "".join(f"line {number}\n" for number in range(1, 21))
        heads = {
            "a change at the start": base.replace("line 1\n", "first\n\n"),
            "a change in the middle": base.replace("line 10\n", "").replace("line 12\n", "twelve\nmore\n"),
            "a change at the end": base.replace("line 19\nline 20\n", "nineteen\n"),
            "only removals": base.replace("line 2\n", "").replace("line 15\nline 16\n", ""),
            "only additions": base.replace("line 5\n", "line 5\nadded\n\n").replace("line 20\n", "line 20\nlast\n"),
            "everything": "other\n",
        }
        for name, head in heads.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                (root / "tools").mkdir()
                (root / "tools" / "x.ps1").write_text(head, encoding="utf-8")
                changes, refused = untested_functions.read_diff(
                    diff_of({"tools/x.ps1": base}, {"tools/x.ps1": head}), root
                )
                self.assertEqual([], refused)
                [change] = changes
                rebuilt, held = untested_functions.base_text(change, head)
                self.assertEqual(base, rebuilt)
                lines = base.split("\n")
                self.assertEqual(
                    [list(removal.lines) for removal in change.removals], [lines[r.start : r.stop] for r in held]
                )


# The forms the PowerShell reader is held to pwsh's parser on: the forms each issue it fixed names, and the strings,
# here-strings, quotes, and escapes a comment or a header may sit in.
POWERSHELL_FORMS = [
    "Set-StrictMode -Version Latest; function Get-Age { 1 }\n",
    "function\nGet-Age { 1 }\n",
    "# see <#\nInvoke-Helper\n# end #>\n",
    "Write-Host '<#'\nInvoke-Helper\nWrite-Host '#>'\n",
    "Invoke-Other # Invoke-Helper\n",
    "$text = @'\nfunction Fake {\n'@\nfunction Real { 1 }\n",
    '$t = @"\n# not a comment `"\n"@\n# a comment\n',
    "Write-Host 'it''s # here' # there\n",
    'Write-Host "a`"#b" # c\n',
    "a#b c #d\n",
    "function Get-A { '}' } <# block\nfunction Hidden { } #> function Get-B { 2 }\n",
    "Write-Host \u2018curly # quote\u2019 # comment\n",
    "Invoke-A;#x\nInvoke-B|#y\n",
    "function global:Get-Scoped { 1 }\n",
    "{ function Inner { 1 } }\n",
    "Write-Host `#literal # comment\n",
    'Write-Host "x"#y\r# after a lone CR\n',
    "Write-Host @'x' # c\n",
    "Write-Host @'  \nbody # no\n'@ # yes\n",
    "Write-Host @'",
    "$text = @'\nfunction Fake { 1 }\n# no comment\n",
    '$text = @"\nfunction Fake { 1 }\n',
]
PWSH_FORMS = """\
$forms = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('@PAYLOAD@')) | ConvertFrom-Json
$kinds = 'StringLiteral', 'StringExpandable', 'HereStringLiteral', 'HereStringExpandable'
$found = foreach ($text in $forms) {
    $tokens = $null
    $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseInput($text, [ref]$tokens, [ref]$errors)
    $extent = { , @($_.Extent.StartOffset, $_.Extent.EndOffset) }
    $comments = @($tokens | Where-Object Kind -eq 'Comment' | ForEach-Object $extent)
    $strings = @($tokens | Where-Object { $kinds -contains $_.Kind } | ForEach-Object $extent)
    $isFunction = { param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] }
    $names = @($ast.FindAll($isFunction, $true) | ForEach-Object Name)
    [ordered]@{ comments = $comments; strings = $strings; names = $names }
}
ConvertTo-Json -InputObject @($found) -Depth 5 -Compress
"""


class PowerShellBlankTests(unittest.TestCase):
    """The PowerShell comment line and function header are read after the blanks pwsh's own parser skips there, held
    character by character to pwsh itself, which validation requires."""

    @override
    def setUp(self) -> None:
        sys.path.insert(0, str(SCRIPT.parent))
        sys.path.insert(0, str(SCRIPT.parents[4] / "skills" / "ejryan89-skill-core" / "scripts"))
        import untested_functions

        self.module = untested_functions

    def pwsh_blanks(self) -> dict[str, set[str]]:
        from executable_locator import find_program

        pwsh = find_program("pwsh")
        if pwsh is None:
            self.fail("validation requires PowerShell 7")
        encoded = base64.b64encode(PWSH_BLANKS.encode("utf-16-le")).decode("ascii")
        finished = subprocess.run(
            [pwsh, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            capture_output=True,
            check=False,
            timeout=300,
        )
        self.assertEqual(0, finished.returncode, finished.stderr.decode("utf-8", errors="replace"))
        found = json.loads(finished.stdout.decode("utf-8"))
        return {form: {chr(code) for code in codes} for form, codes in found.items()}

    def header(self, text: str) -> str | None:
        """The name of the first function header the reader finds in `text`, or None."""
        found = self.module.powershell_headers(text)
        return found[0][1] if found else None

    def comment_at(self, text: str, start: int) -> bool:
        return any(span == start and comment for span, _, comment in self.module._powershell_spans(text))

    def test_the_comment_and_function_header_follow_pwsh_s_own_blanks_and_statement_ends(self) -> None:
        pwsh = self.pwsh_blanks()
        every = [chr(code) for code in range(0x10000) if not 0xD800 <= code <= 0xDFFF and code not in {10, 13}]
        comment = {c for c in every if self.comment_at(f"{c}#x", 0) or self.comment_at(f"{c}#x", 1)}
        # `<#` opens a block comment, whose first token is `<#x`, not `#x`; after the end of a statement, pwsh's first
        # token is that end, and the comment after it is held below.
        self.assertEqual(pwsh["comment"] - {"<"}, comment - {"<"} - self.module.POWERSHELL_COMMENT_AFTER)
        # After a command's word, as in `Foo;#x`, a `#` opens a comment after a blank or the end of a statement.
        after = {c for c in every if self.comment_at(f"Foo{c}#x", 4)}
        self.assertEqual(pwsh["after"], after)
        lead = {c for c in every if self.header(f"{c}function Foo {{ 1 }}") == "Foo"}
        self.assertEqual(pwsh["lead"], lead)
        between = {c for c in every if self.header(f"function{c}Foo {{ 1 }}") == "Foo"}
        # pwsh reads a NUL after `function` as the name's first character; the header reads it as a blank, so the
        # function is still named, without the NUL, rather than left unread.
        self.assertEqual({"\0"}, between - pwsh["between"])
        self.assertEqual(set(), pwsh["between"] - between)

    def test_a_separator_before_a_powershell_hash_or_function_leaves_the_line_code(self) -> None:
        for separator in "\x1c\x1d\x1e\x1f":
            with self.subTest(separator=separator):
                self.assertIn("Invoke-Helper", self.module._code_text("tests/t.ps1", f"{separator}#x; Invoke-Helper"))
                self.assertIsNone(self.header(f"{separator}function Invoke-Helper {{"))
        blanks = " \t\x0b\x0c\x85\xa0\u1680\u2000\u200a\u2028\u2029\u202f\u205f\u3000"
        self.assertNotIn("Invoke-Helper", self.module._code_text("tests/t.ps1", f"{blanks}# Invoke-Helper"))
        self.assertEqual("Invoke-Helper", self.header(f"{blanks}function{blanks}Invoke-Helper {{"))

    def test_an_unterminated_here_string_runs_to_the_text_s_end(self) -> None:
        # A here-string whose opener ends the text, and one no closing line ends, each hold the rest of the text, so
        # a header or a comment after the opener is no header and no comment.
        for text in ("Write-Host @'", "$text = @'\nfunction Fake { 1 }\n# no comment\n", '$t = @"\nfunction F { }\n'):
            with self.subTest(text=text):
                opener = text.index("@")
                self.assertEqual(len(text), self.module._powershell_string_end(text, opener))
                self.assertEqual([(opener, len(text), False)], self.module._powershell_spans(text))
                self.assertEqual([], list(self.module.powershell_headers(text)))

    def test_comments_strings_and_function_names_match_pwsh_s_parser_on_each_form(self) -> None:
        from executable_locator import find_program

        pwsh = find_program("pwsh")
        if pwsh is None:
            self.fail("validation requires PowerShell 7")
        payload = base64.b64encode(json.dumps(POWERSHELL_FORMS).encode("utf-8")).decode("ascii")
        script = PWSH_FORMS.replace("@PAYLOAD@", payload)
        finished = subprocess.run(
            [pwsh, "-NoProfile", "-NonInteractive", "-EncodedCommand", base64.b64encode(script.encode("utf-16-le"))],
            capture_output=True,
            check=False,
            timeout=300,
        )
        self.assertEqual(0, finished.returncode, finished.stderr.decode("utf-8", errors="replace"))
        for text, parsed in zip(POWERSHELL_FORMS, json.loads(finished.stdout.decode("utf-8")), strict=True):
            with self.subTest(text=text):
                spans = self.module._powershell_spans(text)
                self.assertEqual(parsed["comments"], [[start, end] for start, end, comment in spans if comment])
                self.assertEqual(parsed["strings"], [[start, end] for start, end, comment in spans if not comment])
                scoped = [
                    re.sub(r"^(?:global|script|local|private):", "", name, flags=re.I) for name in parsed["names"]
                ]
                self.assertEqual(sorted(scoped), sorted(name for _, name in self.module.powershell_headers(text)))
