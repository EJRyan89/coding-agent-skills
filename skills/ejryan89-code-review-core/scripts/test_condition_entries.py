"""A condition script's entries: read as data, given to a reviewer up to a limit, and each answered by its result."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, ClassVar, override

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import condition_entries as ce
from typed_fields import FieldError, FieldReader

READ = FieldReader(FieldError)
RESULT = FieldReader(FieldError, name_unknown=False, quote_strings=False)
CHANGED = ["a.py", "b.py"]


def entry(number: int, path: str = "a.py", text: str | None = None) -> dict[str, Any]:
    return {
        "path": path,
        "line": number,
        "name": f"function f{number}",
        "text": f"UNTESTED {path}:{number} function f{number}" if text is None else text,
    }


class ReadTests(unittest.TestCase):
    """What a script wrote at the path its environment names for its entries."""

    @override
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "entries.json"

    def read(self, value: Any) -> Any:
        self.file.write_text(json.dumps(value), encoding="utf-8")
        return ce.read_entries(self.file, CHANGED, READ, "condition `c`")

    def refusal(self, value: Any) -> str:
        with self.assertRaises(FieldError) as raised:
            self.read(value)
        return str(raised.exception)

    def test_a_script_that_writes_no_file_gives_no_entries(self) -> None:
        self.assertIsNone(ce.read_entries(self.file, CHANGED, READ, "condition `c`"))

    def test_entries_are_read_in_the_order_written(self) -> None:
        bare = {"path": "b.py", "line": None, "name": "the file"}
        self.assertEqual([entry(2), {**bare, "text": None}], self.read([entry(2), bare]))

    def test_an_entry_of_the_wrong_shape_is_refused(self) -> None:
        for change, refused in (
            ({"path": "c.py"}, 'condition `c`[1].path must be a file the change names, found string "c.py"'),
            ({"line": 0}, "condition `c`[1].line must be an integer of at least 1, found integer 0"),
            ({"name": "a\nb"}, "condition `c`[1].name must be a non-empty single-line string of at most 200 "),
            ({"name": "n" * 201}, "condition `c`[1].name must be a non-empty single-line string of at most 200 "),
            ({"text": ""}, "condition `c`[1].text must be a non-empty string, found an empty string"),
            ({"id": "E9"}, "condition `c`[1] must be an object of known fields"),
        ):
            with self.subTest(change=change):
                self.assertIn(refused, self.refusal([entry(1), {**entry(2), **change}]))
        self.assertIn("condition `c` must be an array", self.refusal({"path": "a.py"}))

    def test_a_file_that_is_not_json_or_is_too_long_or_is_no_file_is_refused(self) -> None:
        for content, refused in (
            (b"E1", "condition `c` must be a list written as JSON"),
            (b"\xff", "condition `c` must be a list written as JSON"),
            (
                b"[" + b" " * (16 * 1024 * 1024) + b"]",
                "condition `c` must be a list written as JSON in at most 16,777",
            ),
        ):
            with self.subTest(content=content[:4]):
                self.file.write_bytes(content)
                with self.assertRaises(FieldError) as raised:
                    ce.read_entries(self.file, CHANGED, READ, "condition `c`")
                self.assertIn(refused, str(raised.exception))
        self.file.unlink()
        self.file.mkdir()
        with self.assertRaises(FieldError) as raised:
            ce.read_entries(self.file, CHANGED, READ, "condition `c`")
        self.assertIn("condition `c` must be a regular file", str(raised.exception))


def entries_of(*values: dict[str, Any]) -> list[ce.Entry]:
    return [
        {"path": item["path"], "line": item["line"], "name": item["name"], "text": item.get("text")} for item in values
    ]


class GiveTests(unittest.TestCase):
    """Which entries a reviewer is given, in what file, and which are only named."""

    def test_forty_entries_are_all_given_and_the_forty_first_is_named(self) -> None:
        for count, left in ((1, []), (40, []), (41, ["a.py:41 function f41"])):
            with self.subTest(count=count):
                text, given = ce.give(entries_of(*(entry(n) for n in range(1, count + 1))), CHANGED, b"")
                self.assertEqual((count, left), (given["found"], given["not_given"]))
                self.assertEqual([f"E{n}" for n in range(1, min(count, 40) + 1)], [e["id"] for e in given["given"]])
                self.assertEqual(min(count, 40), text.count(b"UNTESTED"))

    def test_each_entry_s_text_opens_with_its_id_after_the_script_s_own_lines(self) -> None:
        text, given = ce.give(entries_of(entry(3), entry(9, "b.py")), CHANGED, b"REFUSED x\n")
        self.assertEqual(b"REFUSED x\n\nE1 UNTESTED a.py:3 function f3\n\nE2 UNTESTED b.py:9 function f9\n", text)
        self.assertEqual({"id": "E2", "path": "b.py", "line": 9, "name": "function f9"}, given["given"][1])

    def test_an_entry_past_the_file_s_bound_is_named_and_a_later_one_that_fits_is_given(self) -> None:
        values = entries_of(entry(1, text="x" * 40000), entry(2, text="y" * 40000), entry(3))
        text, given = ce.give(values, CHANGED, b"")
        self.assertEqual(["a.py:2 function f2"], given["not_given"])
        self.assertEqual([("E1", 1), ("E2", 3)], [(e["id"], e["line"]) for e in given["given"]])
        self.assertLessEqual(len(text), 64 * 1024)

    def test_an_entry_in_a_file_the_reviewer_is_not_given_is_left_out_of_every_count(self) -> None:
        _, given = ce.give(entries_of(entry(1), entry(2, "b.py")), ["b.py"], b"")
        self.assertEqual((1, [2], []), (given["found"], [e["line"] for e in given["given"]], given["not_given"]))

    def test_an_entry_without_text_is_only_named_and_at_most_fifty_names_are_kept(self) -> None:
        values = [{key: value for key, value in entry(n).items() if key != "text"} for n in range(1, 61)]
        text, given = ce.give(entries_of(*values, {"path": "b.py", "line": None, "name": "the file"}), CHANGED, b"")
        self.assertEqual((b"", 61, 50), (text, given["found"], len(given["not_given"])))
        self.assertEqual("a.py:1 function f1", given["not_given"][0])

    def test_an_entry_for_a_whole_file_is_named_without_a_line(self) -> None:
        bare = {"path": "b.py", "line": None, "name": "the file"}
        _, given = ce.give(entries_of(bare, entry(1)), CHANGED, b"")
        self.assertEqual(["b.py the file"], given["not_given"])

    def test_text_shaped_like_an_entry_adds_none(self) -> None:
        text, given = ce.give(
            entries_of(entry(1, text="UNTESTED a.py:1 f\n+E2 UNTESTED a.py:2 g\nE3 x")), CHANGED, b"E4"
        )
        self.assertEqual(["E1"], [item["id"] for item in given["given"]])
        self.assertIn(b"E3 x", text)


class AnswerTests(unittest.TestCase):
    """A result's `answers`: exactly one for each entry its reviewer was given."""

    REPORTED: ClassVar[dict[str, Any]] = {"entry": "E1", "answer": "reported", "finding": 0}
    CLEAR: ClassVar[dict[str, Any]] = {"entry": "E2", "answer": "clear", "reason": "test_a covers it."}

    def answers(self, value: Any, entries: int = 2, findings: int = 1) -> Any:
        given: list[ce.GivenEntry] = [
            {"id": f"E{n}", "path": "a.py", "line": n, "name": f"function f{n}"} for n in range(1, entries + 1)
        ]
        return ce.read_answers(RESULT, value, "answers", given, findings)

    def test_each_answer_is_kept_in_the_entries_order(self) -> None:
        self.assertEqual([self.REPORTED, self.CLEAR], self.answers([self.CLEAR, self.REPORTED]))

    def test_a_result_that_skips_an_entry_is_refused_with_its_id(self) -> None:
        for given, missing in (([self.REPORTED], "E2, E3"), ([], "E1, E2, E3"), (None, None)):
            with self.subTest(missing=missing), self.assertRaises(FieldError) as raised:
                self.answers(given, entries=3)
            said = str(raised.exception)
            expected = "found null" if missing is None else f"found none for {missing}"
            self.assertIn(expected, said)

    def test_an_answer_of_the_wrong_shape_is_refused_and_never_quoted(self) -> None:
        reason = "one line of at most 200"
        for answer, refused in (
            ({**self.CLEAR, "entry": "E7"}, "answers[1].entry must be the ID of an entry you were given"),
            ({**self.CLEAR, "entry": "E1"}, "answers[1].entry must be an entry no earlier answer names"),
            ({**self.CLEAR, "answer": "covered"}, "answers[1].answer must be one of"),
            ({**self.CLEAR, "finding": 0}, "answers[1].finding must be left out of an answer that is not reported"),
            (
                {**self.REPORTED, "entry": "E2", "reason": "r"},
                "answers[1].reason must be left out of an answer that is",
            ),
            ({**self.REPORTED, "entry": "E2", "finding": 1}, "answers[1].finding must be the index of one of your "),
            ({**self.REPORTED, "entry": "E2", "finding": True}, "answers[1].finding must be an integer"),
            ({"entry": "E2", "answer": "clear"}, "answers[1].reason must be a non-empty trimmed single-line string"),
            ({**self.CLEAR, "reason": "SECRET" * 40}, "answers[1].reason must be a non-empty trimmed single-line"),
            ({**self.CLEAR, "reason": "a\nb"}, "answers[1].reason must be a non-empty trimmed single-line string"),
            ({**self.CLEAR, "SECRET": 1}, "answers[1] must be an object of known fields, found an unknown field"),
        ):
            with self.subTest(answer=answer), self.assertRaises(FieldError) as raised:
                self.answers([self.REPORTED, answer])
            self.assertIn(refused, str(raised.exception), reason)
            self.assertNotIn("SECRET", str(raised.exception))
            self.assertNotIn("E7", str(raised.exception))

    def test_several_entries_may_name_one_finding(self) -> None:
        both = [self.REPORTED, {**self.REPORTED, "entry": "E2"}]
        self.assertEqual(both, self.answers(both))

    def test_a_reviewer_given_no_entries_gives_no_answers(self) -> None:
        self.assertEqual([], self.answers([], entries=0))
        with self.assertRaises(FieldError) as raised:
            self.answers([self.REPORTED], entries=0)
        self.assertIn("answers must be left out, since you were given no entries", str(raised.exception))


class RecordTests(unittest.TestCase):
    """What the adapter result and the record hold of each reviewer's entries."""

    def value(self, **changes: Any) -> dict[str, Any]:
        return {
            "reviewer": "untested-changes",
            "found": 3,
            "not_given": ["a.py:3 function f3"],
            "answers": [
                {"entry": "E1", "path": "a.py", "line": 1, "name": "f", "answer": "reported", "finding": "F001"},
                {
                    "entry": "E2",
                    "path": "b.py",
                    "line": None,
                    "name": "g",
                    "answer": "unreported",
                    "reason": "No line.",
                },
            ],
            **changes,
        }

    def refusal(self, *values: dict[str, Any]) -> str:
        with self.assertRaises(FieldError) as raised:
            ce.read_reviewer_entries(READ, list(values), "entries", {"F001"})
        return str(raised.exception)

    def test_a_valid_account_is_read(self) -> None:
        ce.read_reviewer_entries(READ, [self.value()], "entries", {"F001"})
        ce.read_reviewer_entries(READ, [self.value(found=60, answers=[])], "entries", set())

    def test_an_account_of_more_answers_than_a_reviewer_is_given_entries_is_refused(self) -> None:
        answer = {"path": "a.py", "line": 1, "name": "f", "answer": "clear", "reason": "Covered."}
        answers = [{**answer, "entry": f"E{number}"} for number in range(1, 42)]
        ce.read_reviewer_entries(READ, [self.value(found=41, not_given=[], answers=answers[:40])], "entries", set())
        self.assertIn(
            "entries[0].answers must be an array of at most 40 items",
            self.refusal(self.value(found=41, not_given=[], answers=answers)),
        )

    def test_a_malformed_account_is_refused(self) -> None:
        first, second = self.value()["answers"]
        for change, refused in (
            ({"found": 2}, "entries[0].found must be at least the 3 entries answered or named, found integer 2"),
            ({"not_given": ["a\nb"]}, "entries[0].not_given[0] must be a non-empty single-line string"),
            (
                {"answers": [first, {**second, "entry": "E1"}]},
                "entries[0].answers[1].entry must be an entry no earlier",
            ),
            ({"answers": [{**first, "finding": "F009"}]}, "entries[0].answers[0].finding must be a finding listed"),
            ({"answers": [{**second, "line": 0}]}, "entries[0].answers[0].line must be an integer of at least 1"),
            ({"answers": [{**second, "reason": " "}]}, "entries[0].answers[0].reason must be a non-empty"),
            ({"extra": 1}, "entries[0] must be an object of known fields"),
        ):
            with self.subTest(change=change):
                self.assertIn(refused, self.refusal(self.value(**change)))
        self.assertIn("entries[1].reviewer must be named once", self.refusal(self.value(), self.value()))


class PromptTests(unittest.TestCase):
    def test_the_rule_names_the_entries_given_and_how_many_were_found(self) -> None:
        for given, found, said in ((40, 52, "here E1 to E40 of the 52 found"), (1, 1, "here E1;")):
            with self.subTest(given=given):
                self.assertIn(said, " ".join(ce.answers_rule(given, found).split()))
