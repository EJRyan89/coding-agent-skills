"""Building, rendering, and writing review records, and the verdict they carry."""

from __future__ import annotations

import contextlib
import copy
import json
import os
import re
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import file_presence
import review_records
from review_config import verdict_policy
from review_io import PersistenceError
from review_records import (
    READ,
    TITLE_MAXIMUM_LENGTH,
    AdapterResult,
    RecordError,
    RecordFieldError,
    ReviewIdentity,
    ReviewRecord,
    build_record,
    calculate_verdict,
    canonical_json,
    read_title,
    record_artifacts,
    render_markdown,
    review_identity,
    sha256_text,
    unread_lines,
    valid_analyzer,
    validate_adapter_result,
    validate_record,
    validate_record_pair,
    write_record_pair,
)
from test_file_lock import writers_opened

SCRIPT_DIRECTORY = Path(__file__).resolve().parent


# What a typed-field reader expects of a git object id, and what it finds in one with a character outside 0-9a-f.
OBJECT_ID = "a lowercase hexadecimal digest of 40 or 64 characters"


NOT_HEX = "a string with a character that is not a lowercase hexadecimal digit"


REVIEWED = "2026-01-01T00:00:00+00:00"


REVIEWER_MODEL = "a non-empty trimmed single-line string of at most 200 characters"


SEVERITIES = 'one of "MUST_FIX", "SHOULD_FIX", "SUGGESTION"'


DISPOSITIONS = 'one of "addressed", "partially_addressed", "still_present", "superseded", "unable_to_verify"'


def field_message(path: str, expected: str, found: str) -> str:
    """The one message a field of the wrong kind raises, built from literal kinds rather than the reader's own."""
    return f"{path} must be {expected}, found {found}"


def field_pattern(path: str, expected: str, found: str) -> str:
    """`field_message` as a regular expression that matches the whole message."""
    return f"^{re.escape(field_message(path, expected, found))}$"


def written_by_a_reviewer(found: str) -> str:
    """What a refusal of a reviewer's result says it found where a record's says `found`: a string the reviewer wrote,
    which a record quotes, by its length alone, so none of the reviewer's text reaches the line the refusal is on."""
    quoted = re.fullmatch(r'(?:string )?(".*")', found)
    if quoted is None:
        return found
    length = len(json.loads(quoted.group(1)))
    return "a string of 1 character" if length == 1 else f"a string of {length} characters"


@contextlib.contextmanager
def interrupted_once_replaced(name: str, call: int = 1) -> Iterator[None]:
    """Raise KeyboardInterrupt as the numbered replace of a file named `name` returns, once the file is in place, as
    Python raises a Ctrl+C that arrives during the rename."""
    replace, calls = Path.replace, [0]

    def replacing(source: Path, target: Path) -> Path:
        replaced = replace(source, target)
        calls[0] += Path(target).name == name
        if Path(target).name == name and calls[0] == call:
            raise KeyboardInterrupt
        return replaced

    with mock.patch.object(Path, "replace", replacing):
        yield


def valid_request(repository: str = "example/one", number: int = 12) -> dict[str, Any]:
    return {
        "repository": repository,
        "pull_number": number,
        "pull_url": f"https://github.com/{repository}/pull/{number}",
        "title": "Improve behavior",
        "base_ref": "main",
        "base_sha": "a" * 40,
        "head_sha": "b" * 40,
        "mode": "initial",
        "adapter": {"name": "generic", "scope": "generic", "source_commit": None, "source_hashes": {}},
    }


def valid_adapter_result(repository: str = "example/one", number: int = 12) -> Any:
    return {
        "protocol_version": 1,
        "repository": repository,
        "pull_number": number,
        "head_sha": "b" * 40,
        "summary": "One actionable issue was found.",
        "reviewer": "fixture-reviewer",
        "status": "complete",
        "findings": [
            {
                "candidate_key": "candidate-a",
                "severity": "SHOULD_FIX",
                "category": "Correctness",
                "path": "src/file.cs",
                "line": 42,
                "body": "Handle the boundary condition.",
                "evidence": "The added branch excludes zero.",
                "source": "generic",
            }
        ],
        "prior_dispositions": [],
        "usage": None,
    }


class RecordTests(unittest.TestCase):
    def test_canonical_json_is_this_text_and_its_digest_this_one(self) -> None:
        # Stored digests hash this text, so a change of key order, separators, or escaping fails here.
        text = canonical_json({"b": 1, "a": "é", "c": [1, {"z": None}]})
        self.assertEqual('{"a":"é","b":1,"c":[1,{"z":null}]}', text)
        self.assertEqual("0ac2f11fa3c121bad583a5115bd10500d532726acf5969be98db77911e21103c", sha256_text(text))

    def test_adapter_schema_matches_runtime_finding_contract(self) -> None:
        schema = json.loads(
            (SCRIPT_DIRECTORY.parent / "references" / "review-adapter.schema.json").read_text(encoding="utf-8")
        )
        finding = schema["properties"]["findings"]["items"]
        self.assertFalse(finding["additionalProperties"])
        self.assertEqual(
            {"candidate_key", "severity", "category", "path", "line", "body", "evidence", "source"},
            set(finding["required"]),
        )
        self.assertEqual({"MUST_FIX", "SHOULD_FIX", "SUGGESTION"}, set(finding["properties"]["severity"]["enum"]))
        title = finding["properties"]["title"]
        self.assertEqual((1, 120), (title["minLength"], title["maxLength"]))
        self.assertEqual(120, TITLE_MAXIMUM_LENGTH)
        for value, accepted in (("Headline", True), ("a b", True), (" padded", False), ("two\nlines", False)):
            self.assertEqual(accepted, re.fullmatch(title["pattern"], value) is not None, value)
            if accepted:
                self.assertEqual(value, read_title(READ, value, "record.findings[0].title"))
        expected = "a non-empty trimmed single-line string of at most 120 characters"
        refused: tuple[tuple[Any, str], ...] = (
            (" padded", "a string with whitespace around it"),
            ("two\nlines", "a string of more than one line"),
            ("x" * 121, "a string of 121 characters"),
            (None, "null"),
            (7, "integer 7"),
            ("", "an empty string"),
        )
        for value, found in refused:
            with self.subTest(value=value):
                with self.assertRaises(RecordFieldError) as raised:
                    read_title(READ, value, "record.findings[0].title")
                self.assertEqual(f"record.findings[0].title must be {expected}, found {found}", str(raised.exception))

    def test_finding_title_is_optional_but_validated_in_results_and_records(self) -> None:
        def validate(result: object) -> AdapterResult:
            return validate_adapter_result(
                result, expected_repository="example/one", expected_number=12, expected_head_sha="b" * 40
            )

        untitled = validate(valid_adapter_result())
        self.assertNotIn("title", build_record(valid_request(), untitled, version=1, policy={})["findings"][0])
        titled = valid_adapter_result()
        titled["findings"][0]["title"] = "Zero is not handled"
        record = build_record(valid_request(), validate(titled), version=1, policy={})
        self.assertEqual("Zero is not handled", validate_record(record)["findings"][0]["title"])
        title = "a non-empty trimmed single-line string of at most 120 characters"
        for bad, found in (
            ("", "an empty string"),
            ("x" * 121, "a string of 121 characters"),
            ("two\nlines", "a string of more than one line"),
            (7, "integer 7"),
        ):
            result = valid_adapter_result()
            result["findings"][0]["title"] = bad
            with self.assertRaisesRegex(
                RecordFieldError, field_pattern("adapter-result.findings[0].title", title, found)
            ):
                validate(result)
            tampered = json.loads(json.dumps(record))
            tampered["findings"][0]["title"] = bad
            with self.assertRaisesRegex(RecordFieldError, field_pattern("record.findings[0].title", title, found)):
                validate_record(tampered)

    def test_a_finding_location_comes_from_the_suite_never_a_reviewer_and_is_validated_in_records(self) -> None:
        def validate(result: object) -> AdapterResult:
            return validate_adapter_result(
                result, expected_repository="example/one", expected_number=12, expected_head_sha="b" * 40
            )

        given = valid_adapter_result()
        given["findings"][0]["location"] = "paragraph 2"
        with self.assertRaisesRegex(
            RecordFieldError,
            field_pattern("adapter-result.findings[0]", "an object of known fields", "an unknown field"),
        ):
            validate(given)
        result = validate(valid_adapter_result())
        result["findings"][0]["location"] = 'paragraph 2, under the heading "Scope"'
        record = build_record(valid_request(), result, version=1, policy={})
        self.assertEqual('paragraph 2, under the heading "Scope"', validate_record(record)["findings"][0]["location"])
        location = "a non-empty trimmed single-line string of at most 200 characters"
        for bad, found in (
            ("", "an empty string"),
            ("x" * 201, "a string of 201 characters"),
            ("two\nlines", "a string of more than one line"),
            (" padded", "a string with whitespace around it"),
            (7, "integer 7"),
        ):
            tampered = json.loads(json.dumps(record))
            tampered["findings"][0]["location"] = bad
            with self.assertRaisesRegex(
                RecordFieldError, field_pattern("record.findings[0].location", location, found)
            ):
                validate_record(tampered)

    def test_finding_analyzer_is_optional_but_validated_in_results_records_and_schema(self) -> None:
        schema = json.loads(
            (SCRIPT_DIRECTORY.parent / "references" / "review-adapter.schema.json").read_text(encoding="utf-8")
        )
        analyzer = schema["properties"]["findings"]["items"]["properties"]["analyzer"]
        self.assertEqual(["available", "known", "custom-candidate"], analyzer["properties"]["coverage"]["enum"])
        self.assertEqual({"coverage", "tool", "rule"}, set(analyzer["required"]))
        self.assertFalse(analyzer["additionalProperties"])
        name_pattern = analyzer["properties"]["tool"]["pattern"]
        self.assertEqual(name_pattern, analyzer["properties"]["rule"]["pattern"])
        custom_rule = analyzer["then"]["properties"]["rule"]
        self.assertEqual(60, custom_rule["maxLength"])
        for coverage, tool, rule, accepted in (
            ("available", "StyleCop.Analyzers", "SA1515", True),
            ("known", "@typescript-eslint/eslint-plugin", "no-floating-promises", True),
            ("custom-candidate", "Roslyn", "unbounded-retry-loop", True),
            ("custom-candidate", "Roslyn", "x" * 60, True),
            ("custom-candidate", "Roslyn", "x" * 61, False),
            ("custom-candidate", "Roslyn", "CA2000", False),
            ("custom-candidate", "Roslyn", "trailing-", False),
            ("known", "Roslynator Analyzers", "RCS1001", False),
            ("known", "Roslynator.Analyzers", "RCS|1001", False),
            ("known", "Roslynator.Analyzers", "x" * 101, False),
            ("known", "<b>", "RCS1001", False),
            ("known", "", "RCS1001", False),
            ("maybe", "Roslynator.Analyzers", "RCS1001", False),
        ):
            value = {"coverage": coverage, "tool": tool, "rule": rule}
            self.assertEqual(accepted, valid_analyzer(value), value)
            by_schema = (
                coverage in analyzer["properties"]["coverage"]["enum"]
                and all(re.fullmatch(name_pattern, text) for text in (tool, rule))
                and (
                    coverage != "custom-candidate"
                    or (len(rule) <= custom_rule["maxLength"] and re.fullmatch(custom_rule["pattern"], rule))
                )
            )
            self.assertEqual(accepted, bool(by_schema), value)
        self.assertFalse(valid_analyzer({"coverage": "known", "tool": "x", "rule": "y", "extra": 1}))
        self.assertFalse(valid_analyzer({"coverage": ["known"], "tool": "x", "rule": "y"}))
        self.assertFalse(valid_analyzer("known"))

        def validate(result: object) -> AdapterResult:
            return validate_adapter_result(
                result, expected_repository="example/one", expected_number=12, expected_head_sha="b" * 40
            )

        self.assertNotIn(
            "analyzer",
            build_record(valid_request(), validate(valid_adapter_result()), version=1, policy={})["findings"][0],
        )
        covered = valid_adapter_result()
        analyzer_coverage = {"coverage": "available", "tool": "Microsoft.CodeAnalysis.NetAnalyzers", "rule": "CA2000"}
        covered["findings"][0]["analyzer"] = analyzer_coverage
        record = build_record(valid_request(), validate(covered), version=1, policy={})
        self.assertEqual(analyzer_coverage, validate_record(record)["findings"][0]["analyzer"])
        markdown = render_markdown(record, record_payload_hash="0" * 64)
        self.assertIn(
            "> **Analyzer:** `CA2000` in `Microsoft.CodeAnalysis.NetAnalyzers`, which the repository "
            "already has, would catch this if enforced.\n",
            markdown,
        )
        name = "a name of at most 100 characters without whitespace, backticks, pipes, or angle brackets"
        for bad, field, expected, found in (
            ({"coverage": "known", "tool": "x"}, "", "an object with field rule", "an object without it"),
            ({"coverage": "custom-candidate", "tool": "Roslyn", "rule": "A B"}, ".rule", name, 'string "A B"'),
        ):
            result = valid_adapter_result()
            result["findings"][0]["analyzer"] = bad
            with self.assertRaisesRegex(
                RecordFieldError,
                field_pattern(f"adapter-result.findings[0].analyzer{field}", expected, written_by_a_reviewer(found)),
            ):
                validate(result)
            tampered = json.loads(json.dumps(record))
            tampered["findings"][0]["analyzer"] = bad
            with self.assertRaisesRegex(
                RecordFieldError, field_pattern(f"record.findings[0].analyzer{field}", expected, found)
            ):
                validate_record(tampered)
        unknown = valid_adapter_result()
        unknown["findings"][0]["note"] = "x"
        with self.assertRaisesRegex(
            RecordFieldError,
            field_pattern("adapter-result.findings[0]", "an object of known fields", "an unknown field"),
        ):
            validate(unknown)

    def test_finding_cited_is_optional_but_validated_in_results_records_and_the_report(self) -> None:
        def validate(result: object) -> AdapterResult:
            return validate_adapter_result(
                result, expected_repository="example/one", expected_number=12, expected_head_sha="b" * 40
            )

        plain = build_record(valid_request(), validate(valid_adapter_result()), version=1, policy={})
        self.assertNotIn("cited", plain["findings"][0])
        self.assertNotIn("**Cited:**", render_markdown(plain, record_payload_hash="0" * 64))
        cases = (
            ({"path": "src/other.cs", "line": 7, "end_line": 9}, "`src/other.cs:7-9`"),
            ({"path": "src/other.cs", "line": 7}, "`src/other.cs:7`"),
            ({"path": "src/file.cs", "line": 42, "end_line": 43}, "`src/file.cs:42-43`"),
            ({"path": "src/file.cs", "line": 40}, "`src/file.cs:40`"),
            ({"path": "src/a `b`.cs", "line": 1}, "``src/a `b`.cs:1``"),
        )
        for cited, place in cases:
            with self.subTest(cited=cited):
                result = valid_adapter_result()
                result["findings"][0]["cited"] = cited
                record = build_record(valid_request(), validate(result), version=1, policy={})
                self.assertEqual(cited, validate_record(record)["findings"][0]["cited"])
                markdown = render_markdown(record, record_payload_hash="0" * 64)
                self.assertIn(f"| **Source:** generic  \n> **Cited:** {place}\n>\n", markdown)
        # `cited` depends on no other field, so a record of an earlier version holding it, which no release wrote, is
        # read as it stands: no record version was bumped for it. This record holds no field a later version added.
        citing = valid_adapter_result()
        citing["findings"][0]["cited"] = {"path": "src/other.cs", "line": 7}
        written = build_record(valid_request(), validate(citing), version=1, policy={})
        self.assertNotIn("flagged", written["review"])
        self.assertNotIn("coverage", written["review"])
        for version in (1, 2):
            with self.subTest(schema_version=version):
                earlier = {**json.loads(json.dumps(written)), "schema_version": version}
                self.assertEqual({"path": "src/other.cs", "line": 7}, validate_record(earlier)["findings"][0]["cited"])
        anchor = valid_adapter_result()
        anchor["findings"][0]["cited"] = {"path": "src/file.cs", "line": 42}
        record = build_record(valid_request(), validate(anchor), version=1, policy={})
        markdown = render_markdown(record, record_payload_hash="0" * 64)
        self.assertNotIn("**Cited:**", markdown, "a finding citing its own line names nothing more")
        self.assertIn("> **Line:** 42 | **Source:** generic\n>\n", markdown)
        safe = "a path a diff header may name"
        for bad, field, expected, found in (
            ({"path": "a.cs"}, "", "an object with field line", "an object without it"),
            ({"path": "a.cs", "line": 1, "column": 2}, "", "an object of known fields", 'unknown field "column"'),
            ({"path": "a.cs", "line": 0}, ".line", "an integer of at least 1", "integer 0"),
            ({"path": "a.cs", "line": 3, "end_line": 2}, ".end_line", "an integer of at least 3", "integer 2"),
            ({"path": "", "line": 1}, ".path", "a non-empty string", "an empty string"),
            ({"path": 7, "line": 1}, ".path", "a non-empty string", "integer 7"),
            ({"path": "../a.cs", "line": 1}, ".path", safe, '"../a.cs"'),
            # What a diff header may not name, `reviewable_path` judges: each would break the one line a report, a
            # prompt, or a comment gives it, or name no file of its own.
            ({"path": "src/a\nb.cs", "line": 1}, ".path", safe, '"src/a\\nb.cs"'),
            ({"path": "src/a\r\nb.cs", "line": 1}, ".path", safe, '"src/a\\r\\nb.cs"'),
            ({"path": "src/a\u2028b.cs", "line": 1}, ".path", safe, '"src/a\\u2028b.cs"'),
            ({"path": "src/a\x00b.cs", "line": 1}, ".path", safe, '"src/a\\u0000b.cs"'),
            ({"path": "src/a\x7fb.cs", "line": 1}, ".path", safe, '"src/a\\u007fb.cs"'),
            ({"path": "src//a.cs", "line": 1}, ".path", safe, '"src//a.cs"'),
            ({"path": "src/", "line": 1}, ".path", safe, '"src/"'),
            ({"path": "src/./a.cs", "line": 1}, ".path", safe, '"src/./a.cs"'),
            ({"path": "./a.cs", "line": 1}, ".path", safe, '"./a.cs"'),
            ("a.cs:1", "", "an object", 'string "a.cs:1"'),
        ):
            with self.subTest(bad=bad):
                result = valid_adapter_result()
                result["findings"][0]["cited"] = bad
                # A reviewer's result counts the fields it adds and names a string it wrote by its length; a record,
                # which the pipeline writes, names them.
                counted = "an unknown field" if found.startswith("unknown field") else written_by_a_reviewer(found)
                with self.assertRaisesRegex(
                    RecordFieldError, field_pattern(f"adapter-result.findings[0].cited{field}", expected, counted)
                ):
                    validate(result)
                tampered = json.loads(json.dumps(record))
                tampered["findings"][0]["cited"] = bad
                with self.assertRaisesRegex(
                    RecordFieldError, field_pattern(f"record.findings[0].cited{field}", expected, found)
                ):
                    validate_record(tampered)

    def test_notes_are_validated_recorded_and_reported_and_change_no_verdict_count_or_ledger(self) -> None:
        def validate(result: object) -> AdapterResult:
            return validate_adapter_result(
                result, expected_repository="example/one", expected_number=12, expected_head_sha="b" * 40
            )

        note = {
            "path": "src/other.cs",
            "line": 7,
            "note": "The retry never stops.",
            "evidence": "src/other.cs:7 holds: while (true)",
            "source": "generic",
        }
        plain = build_record(
            valid_request(), validate(valid_adapter_result()), version=1, policy={}, reviewed_at=REVIEWED
        )
        self.assertEqual([], plain["noted"], "a review that could note and noted nothing says so")
        self.assertNotIn("## Noted", render_markdown(plain, record_payload_hash="0" * 64))
        noting = {**valid_adapter_result(), "noted": [note]}
        record = build_record(valid_request(), validate(noting), version=1, policy={}, reviewed_at=REVIEWED)
        self.assertEqual([note], validate_record(record)["noted"])
        self.assertEqual({**plain, "noted": [note]}, record)
        older = {key: value for key, value in record.items() if key != "noted"}
        self.assertNotIn("noted", validate_record(older))
        self.assertNotIn("## Noted", render_markdown(cast("ReviewRecord", older), record_payload_hash="0" * 64))
        text = "a non-empty trimmed single-line string of at most 300 characters"
        for bad, field, expected, found in (
            ({**note, "line": 0}, ".line", "an integer of at least 1", "integer 0"),
            ({**note, "path": "../a.cs"}, ".path", "a path a diff header may name", '"../a.cs"'),
            ({**note, "note": "a\nb"}, ".note", text, "a string of more than one line"),
            ({**note, "evidence": ""}, ".evidence", "a non-empty string", "an empty string"),
            ({**note, "source": 3}, ".source", "a non-empty string", "integer 3"),
            ({**note, "severity": "x"}, "", "an object of known fields", 'unknown field "severity"'),
            ("x", "", "an object", 'string "x"'),
        ):
            with self.subTest(bad=bad):
                counted = "an unknown field" if found.startswith("unknown field") else written_by_a_reviewer(found)
                with self.assertRaisesRegex(
                    RecordFieldError, field_pattern(f"adapter-result.noted[1]{field}", expected, counted)
                ):
                    validate({**noting, "noted": [note, bad]})
                with self.assertRaisesRegex(
                    RecordFieldError, field_pattern(f"record.noted[1]{field}", expected, found)
                ):
                    validate_record({**record, "noted": [note, bad]})

    def test_the_record_keeps_each_entry_s_answer_with_its_finding_s_id_and_one_without_entries_is_still_valid(
        self,
    ) -> None:
        def validate(result: object) -> AdapterResult:
            return validate_adapter_result(
                result, expected_repository="example/one", expected_number=12, expected_head_sha="b" * 40
            )

        answer = {"entry": "E1", "path": "a.py", "line": 1, "name": "f"}
        given = valid_adapter_result()
        key = given["findings"][0]["candidate_key"]
        entries: list[dict[str, Any]] = [
            {
                "reviewer": "generic",
                "found": 1,
                "not_given": [],
                "answers": [{**answer, "answer": "reported", "finding": key}],
            }
        ]
        plain = build_record(valid_request(), validate(given), version=1, policy={}, reviewed_at=REVIEWED)
        self.assertNotIn("entries", validate_record(plain))
        record = build_record(
            valid_request(), validate({**given, "entries": entries}), version=1, policy={}, reviewed_at=REVIEWED
        )
        kept = validate_record(record)["entries"]
        self.assertEqual("F001", kept[0]["answers"][0]["finding"])
        self.assertEqual(key, entries[0]["answers"][0]["finding"], "the result is left as it was")
        self.assertEqual(plain, {name: value for name, value in record.items() if name != "entries"})
        unknown = [{**entries[0], "answers": [{**answer, "answer": "reported", "finding": "SECRET"}]}]
        for root, read in (
            ("adapter-result", lambda: validate({**given, "entries": unknown})),
            ("record", lambda: validate_record({**record, "entries": unknown})),
        ):
            with (
                self.subTest(root=root),
                self.assertRaisesRegex(
                    RecordFieldError, rf"{root}\.entries\[0\]\.answers\[0\]\.finding must be a finding listed beside it"
                ) as raised,
            ):
                read()
            self.assertEqual(root == "record", "SECRET" in str(raised.exception))

    def test_published_adapter_fixture_satisfies_protocol(self) -> None:
        result = json.loads(
            (SCRIPT_DIRECTORY.parent / "references" / "fixtures" / "adapter-result.json").read_text(encoding="utf-8")
        )
        validate_adapter_result(
            result, expected_repository="example/example-repository", expected_number=17, expected_head_sha="b" * 40
        )

    def test_adapter_result_requires_every_prior_disposition(self) -> None:
        result = valid_adapter_result()
        with self.assertRaisesRegex(RecordError, "missing"):
            validate_adapter_result(
                result,
                expected_repository="example/one",
                expected_number=12,
                expected_head_sha="b" * 40,
                prior_ids=["F001"],
            )

    def test_comment_dispositions_are_required_except_from_older_repository_reviewers(self) -> None:
        arguments: dict[str, Any] = {
            "expected_repository": "example/one",
            "expected_number": 12,
            "expected_head_sha": "b" * 40,
            "comment_ids": ["C1", "C2"],
        }
        with self.assertRaisesRegex(RecordError, r"Comment dispositions mismatch; missing=\['C1', 'C2'\]"):
            validate_adapter_result(valid_adapter_result(), **arguments)
        # A repository entrypoint reviewer that predates comment dispositions may omit them all...
        validate_adapter_result(valid_adapter_result(), require_comment_dispositions=False, **arguments)
        # ...but one that gives any must cover every comment exactly once.
        partial = {
            **valid_adapter_result(),
            "comment_dispositions": [{"comment_id": "C1", "disposition": "addressed", "rationale": "Done."}],
        }
        with self.assertRaisesRegex(RecordError, r"missing=\['C2'\]"):
            validate_adapter_result(partial, require_comment_dispositions=False, **arguments)

    def test_record_patches_and_re_review_scope_are_validated(self) -> None:
        patches = {"src/file.cs": {"sha256": "c" * 64, "lines": 3}}
        scope = {
            "requested": "auto",
            "used": "incremental",
            "reason": "a small change",
            "since_version": 1,
            "files_changed": 1,
            "files_total": 1,
            "lines_changed": 3,
            "lines_total": 3,
        }
        request = {**valid_request(), "mode": "re-review", "patches": patches, "scope": scope}
        record = build_record(request, valid_adapter_result(), version=2, policy={})
        validate_record(record)
        self.assertEqual((patches, scope), (record["review"]["patches"], record["review"]["scope"]))
        self.assertIn(
            "| **Scope** | incremental&#44; 1 of 1 files and 3 of 3 changed lines differ from v1 &#40;requested "
            "auto&#58; a small change&#41; |\n",
            render_markdown(record, record_payload_hash="0" * 64),
        )
        uncompared = copy.deepcopy(record)
        uncompared["review"]["scope"].update({"used": "full", "files_changed": None, "lines_changed": None})
        validate_record(uncompared)
        self.assertIn("full&#44; could not compare with v1", render_markdown(uncompared, record_payload_hash="0" * 64))
        mutate: Callable[[ReviewRecord], object]
        for mutate, message in (
            (lambda r: r["review"].update(patches={}), "patches must be a non-empty object"),
            (lambda r: r["review"].update(patches={"../x.cs": patches["src/file.cs"]}), "patch path is unsafe"),
            (
                lambda r: r["review"]["patches"]["src/file.cs"].update(sha256="C" * 64),
                field_pattern(
                    "record.review.patches.src/file.cs.sha256",
                    "a lowercase hexadecimal digest of 64 characters",
                    NOT_HEX,
                ),
            ),
            (
                lambda r: r["review"]["patches"]["src/file.cs"].update(lines=-1),
                field_pattern("record.review.patches.src/file.cs.lines", "an integer of at least 0", "integer -1"),
            ),
            (lambda r: r["review"].update(mode="initial"), "Only a re-review has a scope"),
            (
                lambda r: r["review"]["scope"].update(requested="most"),
                field_pattern("record.review.scope.requested", 'one of "auto", "full", "incremental"', 'string "most"'),
            ),
            (
                lambda r: r["review"]["scope"].update(used="auto"),
                field_pattern("record.review.scope.used", 'one of "full", "incremental"', 'string "auto"'),
            ),
            (
                lambda r: r["review"]["scope"].update(reason=" "),
                field_pattern("record.review.scope.reason", "a non-empty string", "a blank string"),
            ),
            (lambda r: r["review"]["scope"].update(since_version=2), "since_version must be an earlier version"),
            (lambda r: r["review"]["scope"].update(since_version=0), "since_version must be an earlier version"),
            (
                lambda r: r["review"]["scope"].update(files_total=-1),
                field_pattern("record.review.scope.files_total", "an integer of at least 0", "integer -1"),
            ),
            (lambda r: r["review"]["scope"].update(files_changed=2), "within their totals"),
            (lambda r: r["review"]["scope"].update(lines_changed=None), "both be null"),
            (
                lambda r: r["review"]["scope"].update(files_changed=None, lines_changed=None),
                "incremental re-review must have compared",
            ),
            (
                lambda r: r["review"]["scope"].pop("reason"),
                field_pattern("record.review.scope", "an object with field reason", "an object without it"),
            ),
        ):
            broken = copy.deepcopy(record)
            mutate(broken)
            with self.subTest(message=message), self.assertRaisesRegex(RecordError, message):
                validate_record(broken)
        without = build_record(valid_request(), valid_adapter_result(), version=1, policy={})
        self.assertFalse({"patches", "scope"} & set(without["review"]), "older records have neither")

    def test_record_comments_and_reviewers_are_validated(self) -> None:
        request = {
            **valid_request(),
            "reviewers": [
                {
                    "id": "generic-review",
                    "category": "General",
                    "files": 2,
                    "findings": 1,
                    "retries": 0,
                    "dispositions_only": False,
                }
            ],
            "github_comments": [
                {
                    "id": "C1",
                    "author": "dev",
                    "path": "src/file.cs",
                    "line": None,
                    "outdated": False,
                    "body": "Why?",
                    "url": "https://example.invalid/1",
                }
            ],
        }
        result: Any = {
            **valid_adapter_result(),
            "comment_dispositions": [{"comment_id": "C1", "disposition": "still_present", "rationale": "Unchanged."}],
        }
        record = build_record(request, result, version=1, policy={"request_changes_for": ["MUST_FIX"]})
        validate_record(record)
        mutate: Callable[[ReviewRecord], object]
        for mutate, message in (
            (lambda r: r.pop("comment_dispositions"), field_pattern("record.comment_dispositions", "an array", "null")),
            (lambda r: r.pop("github_comments"), "need the comments"),
            (lambda r: r["comment_dispositions"].clear(), r"missing=\['C1'\]"),
            (lambda r: r["github_comments"][0].update(id="X1"), "C<n>"),
            (
                lambda r: r["review"]["reviewers"][0].update(retries=-1),
                field_pattern("record.review.reviewers[0].retries", "an integer of at least 0", "integer -1"),
            ),
            (lambda r: r["review"]["reviewers"].append(dict(r["review"]["reviewers"][0])), "unique"),
            (
                lambda r: r["review"].update(reviewers=[]),
                field_pattern("record.review.reviewers", "a non-empty array", "an empty array"),
            ),
            (
                lambda r: r["review"]["reviewers"][0].update(seconds=-1),
                field_pattern("record.review.reviewers[0].seconds", "an integer of at least 0", "integer -1"),
            ),
            (
                lambda r: r["review"]["reviewers"][0].update(seconds=1.5),
                field_pattern("record.review.reviewers[0].seconds", "an integer of at least 0", "number 1.5"),
            ),
            (
                lambda r: r["review"]["reviewers"][0].update(seconds=True),
                field_pattern("record.review.reviewers[0].seconds", "an integer of at least 0", "boolean true"),
            ),
            (
                lambda r: r["review"]["reviewers"][0].update(minutes=1),
                field_pattern("record.review.reviewers[0]", "an object of known fields", 'unknown field "minutes"'),
            ),
            (
                lambda r: r["review"]["reviewers"][0].update(model=""),
                field_pattern("record.review.reviewers[0].model", REVIEWER_MODEL, "an empty string"),
            ),
            (
                lambda r: r["review"]["reviewers"][0].update(model="a\nb"),
                field_pattern("record.review.reviewers[0].model", REVIEWER_MODEL, "a string of more than one line"),
            ),
            (
                lambda r: r["review"]["reviewers"][0].update(model=5),
                field_pattern("record.review.reviewers[0].model", REVIEWER_MODEL, "integer 5"),
            ),
            (lambda r: r["review"]["reviewers"][0].update(summary=" "), r"record\.review\.reviewers\[0\]\.summary"),
            (lambda r: r["review"]["reviewers"][0].update(summary=5), r"record\.review\.reviewers\[0\]\.summary"),
        ):
            broken = copy.deepcopy(record)
            mutate(broken)
            with self.subTest(message=message), self.assertRaisesRegex(RecordError, message):
                validate_record(broken)
        timed = copy.deepcopy(record)
        timed["review"]["reviewers"][0].update({"seconds": 0, "model": "claude-sonnet-5", "summary": "Its own."})
        validate_record(timed)  # a reviewer's time is optional and may be zero, and its own summary is optional
        without = build_record(valid_request(), valid_adapter_result(), version=1, policy={})
        self.assertNotIn("github_comments", without)
        self.assertNotIn("reviewers", without["review"])

        result["prior_dispositions"] = [{"finding_id": "v1:F001", "disposition": "addressed", "rationale": "Fixed."}]
        first = build_record(valid_request(), valid_adapter_result(), version=1, policy={})
        markdown = render_markdown(
            build_record({**request, "mode": "re-review"}, result, version=2, policy={}, prior_ledger=first["ledger"]),
            record_payload_hash="0" * 64,
            prior_records=[first],
        )
        # Prior findings are shown with the findings; review comments keep a section of their own.
        self.assertLess(markdown.index("Addressed in v2: Fixed&#46;"), markdown.index("## Review Comments"))
        self.assertIn(
            "| [C1](https://example.invalid/1) | &#64;dev on `src/file.cs`: Why&#63; "
            "| STILL PRESENT | Unchanged&#46; |",
            markdown,
        )
        self.assertIn("## Reviewers", markdown)
        self.assertLess(markdown.index("## Review Comments"), markdown.index("## Reviewers"))
        self.assertLess(markdown.index("## Reviewers"), markdown.index("Review Details</strong>"))
        self.assertIn("| STILL PRESENT | Unchanged&#46; |\n\n**0/1 addressed**\n", markdown)
        self.assertEqual(1, markdown.count(" addressed**"), "the prior findings' count is in the verdict row")

    def test_unhashable_values_are_validation_errors_not_crashes(self) -> None:
        arguments: dict[str, Any] = {
            "expected_repository": "example/one",
            "expected_number": 12,
            "expected_head_sha": "b" * 40,
        }
        mutate: Callable[[dict[str, Any]], object]
        for mutate, message in (
            (
                lambda r: r.update(status=["complete"]),
                field_pattern("adapter-result.status", 'one of "complete", "partial", "failed"', "an array"),
            ),
            (
                lambda r: r["findings"][0].update(severity=["MUST_FIX"]),
                field_pattern("adapter-result.findings[0].severity", SEVERITIES, "an array"),
            ),
            (
                lambda r: r.update(
                    prior_dispositions=[{"finding_id": "F001", "disposition": ["addressed"], "rationale": "x"}]
                ),
                field_pattern("adapter-result.prior_dispositions[0].disposition", DISPOSITIONS, "an array"),
            ),
            (
                lambda r: r.update(
                    comment_dispositions=[{"comment_id": ["C1"], "disposition": "addressed", "rationale": "x"}]
                ),
                field_pattern("adapter-result.comment_dispositions[0].comment_id", "a non-empty string", "an array"),
            ),
        ):
            result = valid_adapter_result()
            result["prior_dispositions"] = [{"finding_id": "F001", "disposition": "addressed", "rationale": "x"}]
            mutate(result)
            with self.subTest(message=message), self.assertRaisesRegex(RecordFieldError, message):
                validate_adapter_result(result, prior_ids=["F001"], comment_ids=["C1"], **arguments)
        record = build_record(valid_request(), valid_adapter_result(), version=1, policy={})
        for field, value, expected, found in (
            (
                "verdict",
                ["APPROVED"],
                'one of "APPROVED", "APPROVED_WITH_FLAGGED", "CHANGES_REQUESTED", "INCOMPLETE"',
                "an array",
            ),
            ("mode", {"initial": 1}, 'one of "initial", "re-review"', "an object"),
        ):
            broken: Any = copy.deepcopy(record)
            broken["review"][field] = value
            with (
                self.subTest(field=field),
                self.assertRaisesRegex(RecordFieldError, field_pattern(f"record.review.{field}", expected, found)),
            ):
                validate_record(broken)
        broken = copy.deepcopy(record)
        broken["prior_dispositions"] = [{"finding_id": "F001", "disposition": ["addressed"], "rationale": "x"}]
        with self.assertRaisesRegex(
            RecordFieldError, field_pattern("record.prior_dispositions[0].disposition", DISPOSITIONS, "an array")
        ):
            validate_record(broken)

    def test_adapter_result_rejects_unsafe_paths_and_mismatched_sha(self) -> None:
        result = valid_adapter_result()
        result["findings"][0]["path"] = "../outside.cs"
        with self.assertRaisesRegex(RecordError, "safe repository-relative"):
            validate_adapter_result(
                result, expected_repository="example/one", expected_number=12, expected_head_sha="b" * 40
            )

    def test_record_validation_rejects_count_tampering(self) -> None:
        result = validate_adapter_result(
            valid_adapter_result(), expected_repository="example/one", expected_number=12, expected_head_sha="b" * 40
        )
        record = build_record(
            valid_request(), result, version=1, policy={"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3}
        )
        record["review"]["counts"]["SHOULD_FIX"] = 0
        with self.assertRaisesRegex(RecordError, "counts"):
            write_record_pair(Path("unused.json"), Path("unused.md"), record)
        result = valid_adapter_result()
        result["head_sha"] = "c" * 40
        with self.assertRaisesRegex(RecordError, "head SHA"):
            validate_adapter_result(
                result, expected_repository="example/one", expected_number=12, expected_head_sha="b" * 40
            )

    def test_a_review_is_identified_by_its_pull_request_head_base_and_version(self) -> None:
        request = valid_request("Example/One")
        record = build_record(request, valid_adapter_result("Example/One"), version=1, policy={})
        identity = review_identity(record)
        # Pinned against literals, the repository in the one form a repository identity is compared in.
        self.assertEqual(ReviewIdentity("example/one", 12, "b" * 40, "a" * 40, 1), identity)
        # A re-review of the same head on the same base is another review.
        again = copy.deepcopy(record)
        again["review"]["version"] = 2
        self.assertEqual(ReviewIdentity("example/one", 12, "b" * 40, "a" * 40, 2), review_identity(again))
        # The same head on another base tip, reviewed at a new version, names that tip.
        retargeted = copy.deepcopy(again)
        retargeted["pull_request"]["base_sha"] = "c" * 40
        self.assertEqual(ReviewIdentity("example/one", 12, "b" * 40, "c" * 40, 2), review_identity(retargeted))

    def test_verdict_policy_is_centralized(self) -> None:
        ledger: Any = [{"severity": "SHOULD_FIX", "state": "open"}] * 2
        policy = verdict_policy({"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3})
        self.assertEqual("APPROVED", calculate_verdict(ledger, policy))
        ledger.append({"severity": "SHOULD_FIX", "state": "open"})
        self.assertEqual("CHANGES_REQUESTED", calculate_verdict(ledger, policy))

    def test_record_pair_detects_markdown_tampering(self) -> None:
        request = valid_request()
        result = validate_adapter_result(
            valid_adapter_result(), expected_repository="example/one", expected_number=12, expected_head_sha="b" * 40
        )
        record = build_record(
            request,
            result,
            version=1,
            policy={"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3},
            reviewed_at="2026-01-01T00:00:00+00:00",
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            json_path = root / "review.json"
            markdown_path = root / "review.md"
            write_record_pair(json_path, markdown_path, record)
            validated = validate_record_pair(json_path, markdown_path)
            self.assertEqual("F001", validated["findings"][0]["id"])
            markdown_path.write_text(markdown_path.read_text(encoding="utf-8") + "tampered\n", encoding="utf-8")
            with self.assertRaisesRegex(RecordError, "Markdown hash mismatch"):
                validate_record_pair(json_path, markdown_path)
            # Bytes that are not UTF-8 are bad content like a mismatch, never a decoding error its callers miss.
            markdown_path.write_bytes(markdown_path.read_bytes() + b"\xff")
            with self.assertRaisesRegex(RecordError, r"^Review Markdown .*review\.md is not UTF-8: "):
                validate_record_pair(json_path, markdown_path)

    @unittest.skipIf(sys.platform == "win32", "Windows has no FIFO a folder can hold")
    def test_a_fifo_in_the_markdown_s_place_is_refused_before_anything_opens_it(self) -> None:
        record = build_record(
            valid_request(),
            validate_adapter_result(
                valid_adapter_result(),
                expected_repository="example/one",
                expected_number=12,
                expected_head_sha="b" * 40,
            ),
            version=1,
            policy={"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3},
            reviewed_at="2026-01-01T00:00:00+00:00",
        )
        with tempfile.TemporaryDirectory() as temporary:
            json_path, markdown_path = Path(temporary) / "review.json", Path(temporary) / "review.md"
            write_record_pair(json_path, markdown_path, record)
            markdown_path.unlink()
            os.mkfifo(markdown_path)  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo
            with writers_opened(markdown_path) as opened, self.assertRaises(file_presence.NotAFile):
                validate_record_pair(json_path, markdown_path)
        self.assertEqual([], opened)

    def _built_record(self) -> ReviewRecord:
        result = validate_adapter_result(
            valid_adapter_result(),
            expected_repository="example/one",
            expected_number=12,
            expected_head_sha="b" * 40,
        )
        policy = {"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3}
        return build_record(valid_request(), result, version=1, policy=policy, reviewed_at="2026-01-01T00:00:00+00:00")

    def test_an_interrupt_once_the_record_is_in_place_leaves_the_pair_whole(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            json_path, markdown_path = Path(temporary) / "review.json", Path(temporary) / "review.md"
            with interrupted_once_replaced("review.json"), self.assertRaises(KeyboardInterrupt):
                write_record_pair(json_path, markdown_path, self._built_record())
            self.assertEqual(["review.json", "review.md"], sorted(path.name for path in Path(temporary).iterdir()))
            self.assertEqual("example/one", validate_record_pair(json_path, markdown_path)["repository"])

    def test_a_record_that_is_not_written_takes_its_report_back(self) -> None:
        for error in (PersistenceError("disk full"), KeyboardInterrupt()):
            with self.subTest(type(error).__name__), tempfile.TemporaryDirectory() as temporary:
                json_path, markdown_path = Path(temporary) / "review.json", Path(temporary) / "review.md"
                with (
                    mock.patch.object(review_records, "atomic_write_json", side_effect=error),
                    self.assertRaises(type(error)),
                ):
                    write_record_pair(json_path, markdown_path, self._built_record())
                self.assertEqual([], list(Path(temporary).iterdir()))

    def test_a_report_whose_record_cannot_be_told_from_none_is_kept_and_the_failure_is_the_write_s(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            json_path, markdown_path = Path(temporary) / "review.json", Path(temporary) / "review.md"
            with (
                mock.patch.object(review_records, "atomic_write_json", side_effect=KeyboardInterrupt),
                mock.patch.object(file_presence, "is_occupied", side_effect=PermissionError(13, "denied")),
                self.assertRaises(KeyboardInterrupt),
            ):
                write_record_pair(json_path, markdown_path, self._built_record())
            self.assertTrue(markdown_path.is_file())

    def test_a_record_whose_report_is_missing_is_refused_naming_both_and_the_remedy(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            json_path, markdown_path = Path(temporary) / "review.json", Path(temporary) / "review.md"
            write_record_pair(json_path, markdown_path, self._built_record())
            markdown_path.unlink()
            with self.assertRaises(RecordError) as refused:
                validate_record_pair(json_path, markdown_path)
        self.assertEqual(
            review_records.MISSING_REPORT.format(record=json_path, report="review.md"), str(refused.exception)
        )

    def test_a_record_pair_without_artifact_hashes_is_refused(self) -> None:
        # The contract reads a null `artifacts` as absent, and an archived pair without them cannot be verified.
        record = build_record(
            valid_request(),
            validate_adapter_result(
                valid_adapter_result(),
                expected_repository="example/one",
                expected_number=12,
                expected_head_sha="b" * 40,
            ),
            version=1,
            policy={"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3},
            reviewed_at="2026-01-01T00:00:00+00:00",
        )
        self.assertIsNone(record_artifacts(record))
        for case in ("null", "missing"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temporary:
                json_path = Path(temporary) / "review.json"
                markdown_path = Path(temporary) / "review.md"
                persisted = write_record_pair(json_path, markdown_path, record)
                self.assertEqual(persisted["artifacts"], record_artifacts(persisted))
                stored = json.loads(json_path.read_text(encoding="utf-8"))
                if case == "null":
                    stored["artifacts"] = None
                else:
                    del stored["artifacts"]
                json_path.write_text(json.dumps(stored), encoding="utf-8")
                with self.assertRaisesRegex(RecordError, "^Review record has no artifact hashes$"):
                    validate_record_pair(json_path, markdown_path)

    def test_markdown_groups_findings_by_severity_in_the_legacy_layout(self) -> None:
        request = valid_request()
        request["mode"] = "re-review"
        request["title"] = "Fix | split"
        result = valid_adapter_result()
        result["findings"] = [
            {
                **result["findings"][0],
                "candidate_key": "late",
                "severity": "SUGGESTION",
                "path": "src/z.cs",
                "line": 9,
                "body": "Prefer a constant.",
                "evidence": "z.cs:9 adds: x",
            },
            {
                **result["findings"][0],
                "candidate_key": "early",
                "severity": "MUST_FIX",
                "category": "A<B>",
                "path": "src/a.cs",
                "line": 3,
                "title": "List<T> & friends leak",
                "body": "First paragraph.\n\nSecond paragraph.",
                "evidence": "a.cs:3 adds: f(`x`) | y",
            },
        ]
        result["prior_dispositions"] = [
            {"finding_id": "v2:F001", "disposition": "partially_addressed", "rationale": "One | of two."}
        ]
        prior = build_record(valid_request(), valid_adapter_result(), version=2, policy={})
        record = build_record(
            request, result, version=3, policy={}, reviewed_at="2026-10-01T23:26:42+02:00", prior_ledger=prior["ledger"]
        )
        markdown = render_markdown(record, record_payload_hash="0" * 64, prior_records=[prior])
        self.assertTrue(markdown.startswith("# Code Review — example/one#12 (re-review v3)\n\n| | |\n|---|---|\n"))
        for expected in (
            "| **Title** | Fix &#124; split |",
            "| **Reviewed** | 01-Oct-2026 21:26 UTC |",
            "| **Verdict** | CHANGES REQUESTED, 3 open since v2 |",
            "<summary><strong>MUST FIX (1)</strong></summary>",
            "<summary>v3 F001. [A&lt;B&gt;] List&lt;T&gt; &amp; friends leak</summary>",
            "<summary>v3 F002. [Correctness] <code>z&#46;cs:9</code></summary>",
            "> **File:** `src/a.cs`  \n> **Line:** 3 | **Source:** generic\n>\n"
            "> First paragraph&#46;\n>\n> Second paragraph&#46;\n>\n> **Evidence:** ``a.cs:3 adds: f(`x`) | y``\n",
            "<summary><strong>SHOULD FIX (1)</strong></summary>",
            "> **Open since v2.** Partially addressed in v3: One &#124; of two&#46;\n",
            "<summary><strong>SUGGESTIONS (1)</strong></summary>",
            "| **Record payload SHA-256** | `" + "0" * 64 + "` |",
        ):
            self.assertIn(expected, markdown)
        self.assertLess(markdown.index("MUST FIX (1)"), markdown.index("SHOULD FIX (1)"))
        self.assertLess(markdown.index("SHOULD FIX (1)"), markdown.index("SUGGESTIONS (1)"))
        self.assertTrue(markdown.endswith(f"<!-- reviewed_head_sha: {'b' * 40} -->\n"))
        self.assertEqual(len(re.findall(r"<details[ >]", markdown)), markdown.count("</details>"))
        self.assertNotIn("addressed**", markdown)
        self.assertIn("<details>\n<summary><strong>Review Details</strong></summary>", markdown)
        self.assertIn("| **Base** | `main` |", markdown)
        empty = valid_adapter_result()
        empty["findings"] = []
        markdown = render_markdown(
            build_record(valid_request(), empty, version=1, policy={}), record_payload_hash="0" * 64
        )
        self.assertIn("## Findings\n\nNo findings.\n", markdown)
        self.assertNotIn("<details open>", markdown)
        self.assertNotIn("Prior Findings Status", markdown)

    def test_a_review_of_a_change_over_the_diff_endpoint_s_limit_says_so_in_one_line(self) -> None:
        snapshot = {
            "source": "tarball",
            "files": 2,
            "bytes": 30,
            "seconds": {"fetch": 1, "materialize": 0, "prompts": 0},
        }
        for source, words in (("files-api", "GitHub's files API"), ("checkout", "git's diff in the checkout")):
            with self.subTest(source=source):
                over = {**snapshot, "diff": {"source": source, "limit": "300 files"}}
                record = build_record(
                    {**valid_request(), "snapshot": over}, valid_adapter_result(), version=1, policy={}
                )
                self.assertEqual(over, validate_record(record)["review"]["snapshot"])
                markdown = render_markdown(record, record_payload_hash="0" * 64)
                note = (
                    "> **Large change:** GitHub's diff endpoint refuses a diff over 300 files, so this review read the "
                    f"diff from {words}.\n"
                )
                self.assertEqual(1, markdown.count(note))
        within = build_record({**valid_request(), "snapshot": snapshot}, valid_adapter_result(), version=1, policy={})
        self.assertNotIn("**Large change:**", render_markdown(within, record_payload_hash="0" * 64))

    def test_which_copy_measured_a_skill_audit_is_kept_and_shown_and_a_record_without_it_says_nothing(self) -> None:
        # A reader accepts a record that says which copy measured, so a rollback of the writer keeps reading the
        # records written since, and one written before the field, or by a rolled-back writer, renders as before.
        snapshot = {
            "source": "checkout",
            "files": 4,
            "bytes": 90,
            "seconds": {"fetch": 0, "materialize": 0, "prompts": 0},
        }
        rows = {
            "differs": (
                {"copy": "deployed", "differs": ["skills/audit-skill/scripts/skill_inventory.py", "skills/x|y.py"]},
                "| **Skill audit measured with** | the deployed audit-skill and the core modules it imports; the "
                "snapshot's copies differ: skills/audit-skill/scripts/skill_inventory.py, skills/x\\|y.py |\n",
            ),
            "matches": (
                {"copy": "deployed", "differs": []},
                "| **Skill audit measured with** | the deployed audit-skill and the core modules it imports, which "
                "match the snapshot's copies |\n",
            ),
        }
        for case, (measured, row) in rows.items():
            with self.subTest(case=case):
                request = {**valid_request(), "snapshot": {**snapshot, "measured_with": measured}}
                record = build_record(request, valid_adapter_result(), version=1, policy={})
                self.assertEqual(measured, validate_record(record)["review"]["snapshot"]["measured_with"])
                self.assertEqual(1, render_markdown(record, record_payload_hash="0" * 64).count(row))
        before = build_record({**valid_request(), "snapshot": snapshot}, valid_adapter_result(), version=1, policy={})
        self.assertNotIn("Skill audit measured with", render_markdown(before, record_payload_hash="0" * 64))

    def test_specialist_evidence_joins_the_line_and_the_head_branch_is_shown(self) -> None:
        request = {**valid_request(), "head_ref": "feature/zero-total"}
        result = valid_adapter_result()
        result["findings"][0]["evidence"] = "src/file.cs:42 adds:     return items.Sum();"
        record = build_record(request, result, version=1, policy={})
        validate_record(record)
        self.assertEqual("feature/zero-total", record["pull_request"]["head_ref"])
        markdown = render_markdown(record, record_payload_hash="0" * 64)
        self.assertIn("| **Branch** | `feature/zero-total` → `main` |", markdown)
        self.assertIn("> **Line 42:** `return items.Sum();` | **Source:** generic\n", markdown)
        self.assertNotIn("**Evidence:**", markdown)
        broken = copy.deepcopy(record)
        broken["pull_request"]["head_ref"] = " "
        with self.assertRaisesRegex(
            RecordFieldError, field_pattern("record.pull_request.head_ref", "a non-empty string", "a blank string")
        ):
            validate_record(broken)

    def test_the_record_keeps_how_much_of_the_description_reviewers_were_given_and_the_report_says_so(self) -> None:
        rows = {
            (0, 0): "| **Description** | none |",
            (1234, 1234): "| **Description** | 1,234 characters, given to reviewers whole |",
            (70_000, 24_000): "| **Description** | 70,000 characters, of which reviewers were given the first 24,000 |",
        }
        for (characters, given), row in rows.items():
            with self.subTest(characters=characters):
                request = {**valid_request(), "body_characters": characters, "body_given": given}
                record = build_record(request, valid_adapter_result(), version=1, policy={})
                validate_record(record)
                self.assertEqual(
                    (characters, given),
                    (record["pull_request"]["body_characters"], record["pull_request"]["body_given"]),
                )
                markdown = render_markdown(record, record_payload_hash="0" * 64)
                self.assertEqual(
                    [row], [line for line in markdown.splitlines() if line.startswith("| **Description**")]
                )
        older = build_record(valid_request(), valid_adapter_result(), version=1, policy={})
        self.assertNotIn("body_characters", older["pull_request"])
        self.assertNotIn("**Description**", render_markdown(older, record_payload_hash="0" * 64))
        faults: list[tuple[Any, Any]] = [(5, 6), (-1, 0), (True, 0), (5, "5")]
        for characters, given in faults:
            with self.subTest(characters=characters, given=given):
                broken = copy.deepcopy(older)
                broken["pull_request"].update({"body_characters": characters, "body_given": given})
                with self.assertRaisesRegex(RecordError, "body_"):
                    validate_record(broken)

    def test_the_record_keeps_how_much_of_each_closing_issue_a_specialist_was_given_and_the_report_says_so(
        self,
    ) -> None:
        def issue(number: int, characters: int, given: int, *, same: bool = True, state: str = "OPEN") -> Any:
            repository = "example/one" if same else "other/two"
            return {
                "repository": repository,
                "number": number,
                "state": state,
                "same_repository": same,
                "body_characters": characters,
                "body_given": given,
            }

        closing: dict[str, Any] = {
            "total": 4,
            "issues": [issue(1, 30_000, 24_000), issue(2, 0, 0, same=False), issue(3, 9, 9)],
        }
        request = {**valid_request(), "closing_issues": closing}
        record = build_record(request, valid_adapter_result(), version=1, policy={})
        validate_record(record)
        self.assertEqual(closing, record["pull_request"].get("closing_issues"))
        markdown = render_markdown(record, record_payload_hash="0" * 64)
        self.assertEqual(
            [
                # Each issue's name and how much of it was given, with punctuation written as character entities so
                # the cell renders as text, as the Title row's does.
                "| **Closing issues** | example&#47;one&#35;1 &#40;open&#41;&#44; the first 24&#44;000 of 30&#44;000 "
                "characters&#59; other&#47;two&#35;2 &#40;open&#41;&#44; another repository&#39;s&#44; not given&#59; "
                "example&#47;one&#35;3 &#40;open&#41;&#44; 9 characters&#44; given whole&#59; 1 more not given |"
            ],
            [line for line in markdown.splitlines() if line.startswith("| **Closing issues**")],
        )
        older = build_record(valid_request(), valid_adapter_result(), version=1, policy={})
        self.assertNotIn("closing_issues", older["pull_request"])
        self.assertNotIn("**Closing issues**", render_markdown(older, record_payload_hash="0" * 64))
        faults: list[tuple[Any, str]] = [
            ({"total": 1, "issues": [issue(1, 5, 5), issue(2, 5, 5)]}, "more issues than its total"),
            ({"total": 1, "issues": [issue(1, 5, 6)]}, "body_given is more"),
            ({"total": 1, "issues": [issue(1, 5, 5, same=False)]}, "body_given is more"),
            ({"total": 1, "issues": [issue(1, 5, 5, state="MERGED")]}, "state"),
            ({"total": -1, "issues": []}, "total"),
            ({"total": 1, "issues": [{**issue(1, 5, 5), "body": "text"}]}, "body"),
            ({"issues": []}, "total"),
        ]
        for value, message in faults:
            with self.subTest(value=value):
                broken = copy.deepcopy(older)
                broken["pull_request"]["closing_issues"] = value
                with self.assertRaisesRegex(RecordError, message):
                    validate_record(broken)
        # Each refusal names the field it read, whole.
        field = "record.pull_request.closing_issues"
        named: list[tuple[Any, str]] = [
            ("x", f'{field} must be an object, found string "x"'),
            ({"total": -1, "issues": []}, f"{field}.total must be an integer of at least 0, found integer -1"),
            ({"total": 1, "issues": "x"}, f'{field}.issues must be an array, found string "x"'),
            ({"total": 1, "issues": ["x"]}, f'{field}.issues[0] must be an object, found string "x"'),
            (
                {"total": 1, "issues": [{**issue(1, 5, 5), "number": 0}]},
                f"{field}.issues[0].number must be an integer of at least 1, found integer 0",
            ),
            (
                {"total": 1, "issues": [{**issue(1, 5, 5), "repository": 5}]},
                f"{field}.issues[0].repository must be a non-empty string, found integer 5",
            ),
            (
                {"total": 1, "issues": [{**issue(1, 5, 5), "extra": 1}]},
                f'{field}.issues[0] must be an object of known fields, found unknown field "extra"',
            ),
        ]
        for value, message in named:
            with self.subTest(message=message):
                broken = copy.deepcopy(older)
                broken["pull_request"]["closing_issues"] = value
                with self.assertRaises(RecordError) as caught:
                    validate_record(broken)
                self.assertEqual(message, str(caught.exception))
        # One GitHub did not let the reviewer's account read is marked so and given nothing.
        unreadable_cases: list[tuple[dict[str, Any], str | None]] = [
            ({**issue(1, 0, 0), "unreadable": True}, None),
            ({**issue(1, 0, 0), "unreadable": False}, f"{field}.issues[0].unreadable must be one of true"),
            ({**issue(1, 5, 5), "unreadable": True}, "body_given is more than the issue's body it could be given"),
        ]
        for value, expected in unreadable_cases:
            with self.subTest(value=value):
                marked: Any = copy.deepcopy(older)
                marked["pull_request"]["closing_issues"] = {"total": 1, "issues": [value]}
                if expected is None:
                    validate_record(marked)
                else:
                    with self.assertRaisesRegex(RecordError, re.escape(expected)):
                        validate_record(marked)
        # No closing issue at all is an account too.
        none = copy.deepcopy(older)
        none["pull_request"]["closing_issues"] = {"total": 0, "issues": []}
        validate_record(none)
        # The record holds its own copy: a later change to the request's account does not reach it.
        closing["issues"][0]["body_given"] = 0
        self.assertEqual(24_000, record["pull_request"]["closing_issues"]["issues"][0]["body_given"])

    def test_a_closing_issue_s_negative_body_count_is_refused_naming_the_field(self) -> None:
        record = build_record(valid_request(), valid_adapter_result(), version=1, policy={})
        issue = {
            "repository": "example/one",
            "number": 1,
            "state": "OPEN",
            "same_repository": True,
            "body_characters": 5,
            "body_given": 5,
        }
        where = "record.pull_request.closing_issues.issues[0]"
        for name, value in (("body_characters", -1), ("body_given", -1), ("body_characters", -7)):
            with self.subTest(name=name, value=value):
                broken: Any = copy.deepcopy(record)
                broken["pull_request"]["closing_issues"] = {"total": 1, "issues": [{**issue, name: value}]}
                with self.assertRaises(RecordError) as caught:
                    validate_record(broken)
                self.assertEqual(
                    f"{where}.{name} must be an integer of at least 0, found integer {value}", str(caught.exception)
                )

    def test_the_report_s_closing_issues_row_reads_none_for_a_pull_request_that_closes_none(self) -> None:
        request = {**valid_request(), "closing_issues": {"total": 0, "issues": []}}
        record = build_record(request, valid_adapter_result(), version=1, policy={})
        validate_record(record)
        markdown = render_markdown(record, record_payload_hash="0" * 64)
        self.assertEqual(
            ["| **Closing issues** | none |"],
            [line for line in markdown.splitlines() if line.startswith("| **Closing issues**")],
        )


class CoveragePathTests(unittest.TestCase):
    """A file the review leaves uncovered or cannot reach, named as git names it."""

    def record(self, **coverage: list[str]) -> ReviewRecord:
        result = validate_adapter_result(
            valid_adapter_result(), expected_repository="example/one", expected_number=12, expected_head_sha="b" * 40
        )
        return build_record({**valid_request(), **coverage}, result, version=1, policy={})

    def test_a_file_git_names_by_whitespace_alone_is_recorded_uncovered_or_unavailable(self) -> None:
        for path in (" ", "\N{NO-BREAK SPACE}", "folder/ "):
            for field in ("uncovered_files", "unavailable_sources"):
                with self.subTest(path=path, field=field):
                    record = validate_record(self.record(**{field: [path]}))
                    self.assertEqual([path], record["review"]["coverage"][field])

    def test_an_empty_path_is_refused_as_uncovered_or_unavailable(self) -> None:
        for field in ("uncovered_files", "unavailable_sources"):
            with self.subTest(field=field):
                record = self.record(**{field: ["src/file.cs"]})
                record["review"]["coverage"][field] = [""]
                with self.assertRaisesRegex(
                    RecordFieldError,
                    field_pattern(f"record.review.coverage.{field}[0]", "a non-empty string", "an empty string"),
                ):
                    validate_record(record)


class UnreadLinesTests(unittest.TestCase):
    """How a report and a retry name the lines of a diff a reviewer left: the first three ranges, then how many more."""

    def test_ranges_are_named_three_at_a_time_then_counted(self) -> None:
        cases = {
            "line 7": [[7, 7]],
            "lines 851-2679": [[851, 2679]],
            "lines 2, 4": [[2, 2], [4, 4]],
            "lines 1-3, 5, 9-12": [[1, 3], [5, 5], [9, 12]],
            "lines 1-3, 5, 9-12 and 1 more": [[1, 3], [5, 5], [9, 12], [20, 21]],
            "lines 1, 3, 5 and 3 more": [[1, 1], [3, 3], [5, 5], [7, 7], [9, 9], [11, 11]],
        }
        for said, unread in cases.items():
            with self.subTest(said):
                self.assertEqual(said, unread_lines(unread))

    def test_the_notes_name_every_reviewer_that_left_lines_and_every_one_not_counted(self) -> None:
        def reviewer(identity: str, diff_read: object, *, dispositions_only: bool = False) -> dict[str, Any]:
            return {"id": identity, "dispositions_only": dispositions_only, "diff_read": diff_read}

        left = {"lines": 17, "read": 13, "unread": [[4, 7]]}
        review = {
            "reviewers": [
                reviewer("python-review", left),
                reviewer("generic-review", {"lines": 9, "read": 8, "unread": [[9, 9]]}),
                reviewer("design-review", None),
                reviewer("docs-review", None),
                reviewer("dispositions", None, dispositions_only=True),
                reviewer("whole", {"lines": 3, "read": 3, "unread": []}),
            ]
        }
        self.assertEqual(
            [
                "> **Diff not read in full:** `python-review` read 13 of its 17 diff lines, not lines 4-7; "
                "`generic-review` read 8 of its 9 diff lines, not line 9.",
                "",
                "> **Diff read not counted:** no reviewer guard counted what reviewers `design-review`, `docs-review` "
                "read of their diff, so whether they read all of it is not known.",
                "",
            ],
            review_records._diff_notes(cast("review_records.Review", review)),
        )


class DispatchAttestationTests(unittest.TestCase):
    """What a record and its report say of who wrote each reviewer's result: the runtime that started the reviewers,
    and, where no reviewer guard ran, that nothing in the run shows a reviewer rather than the orchestrating session
    wrote it."""

    @staticmethod
    def record(**review: str) -> Any:
        # A record to change by hand: the fields set here are read back through validate_record.
        record: Any = build_record(
            valid_request(),
            validate_adapter_result(
                valid_adapter_result(),
                expected_repository="example/one",
                expected_number=12,
                expected_head_sha="b" * 40,
            ),
            version=1,
            policy={},
        )
        record["review"].update(review)
        return validate_record(record)

    @staticmethod
    def details(record: Any) -> list[str]:
        """The report's Dispatch and Runtime rows, and its note on the dispatch, in their order."""
        markdown = render_markdown(record, record_payload_hash="0" * 64)
        return [
            line
            for line in markdown.splitlines()
            if line.startswith(("| **Dispatch** |", "| **Runtime** |", "> **Dispatch not attested:**"))
        ]

    def test_the_record_copies_the_runtime_that_started_its_reviewers(self) -> None:
        request = {**valid_request(), "dispatch": "subagents", "runtime": "codex"}
        result = validate_adapter_result(
            valid_adapter_result(), expected_repository="example/one", expected_number=12, expected_head_sha="b" * 40
        )
        review = validate_record(build_record(request, result, version=1, policy={}))["review"]
        self.assertEqual(("subagents", "codex"), (review["dispatch"], review.get("runtime")))

    def test_a_dispatch_no_reviewer_guard_ran_on_is_reported_not_attested(self) -> None:
        # Read from a record that holds the field, apart from the writer, so a revert of the writer leaves it passing.
        # The note stands with the report's other notes, above the Review Details that hold the two rows.
        for runtime, dispatch in (
            ("codex", "subagents"),
            ("copilot-cli", "copilot-host"),
            ("copilot-cli", "subagents"),
        ):
            with self.subTest(runtime=runtime, dispatch=dispatch):
                self.assertEqual(
                    [
                        f"> **Dispatch not attested:** no reviewer guard ran on {runtime}, so nothing in the run shows "
                        "that a reviewer, rather than the orchestrating session, wrote each result.",
                        f"| **Dispatch** | {dispatch}, not attested |",
                        f"| **Runtime** | {runtime} |",
                    ],
                    self.details(self.record(dispatch=dispatch, runtime=runtime)),
                )

    def test_a_guarded_or_inline_dispatch_is_reported_as_recorded(self) -> None:
        # A guard held each Claude Code subagent, and an inline record says the orchestrating session wrote each result.
        for runtime, dispatch in (("claude-code", "subagents"), ("claude-code", "inline"), ("codex", "inline")):
            with self.subTest(runtime=runtime, dispatch=dispatch):
                self.assertEqual(
                    [f"| **Dispatch** | {dispatch} |", f"| **Runtime** | {runtime} |"],
                    self.details(self.record(dispatch=dispatch, runtime=runtime)),
                )

    def test_a_record_written_before_its_runtime_was_recorded_claims_nothing_of_its_dispatch(self) -> None:
        self.assertEqual(["| **Dispatch** | subagents |"], self.details(self.record(dispatch="subagents")))
