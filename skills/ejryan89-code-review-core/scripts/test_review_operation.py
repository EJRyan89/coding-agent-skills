"""A review operation's selection and archive: its selectors, the pull requests it selects, the watermarks it
advances over UTC merge dates, and archiving a reviewer's result as the next review record, with what the archive
reports."""

from __future__ import annotations

import contextlib
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import file_presence
import review_state
from review_archive import (
    ArchiveError,
    commit_record,
    latest_record,
    list_versions,
    pull_directory,
    refuse_unrecordable,
)
from review_io import PersistenceError
from review_operation import (
    MovedPull,
    ReviewedCommits,
    ReviewOperationError,
    ReviewOperationFieldError,
    archive_base,
    commit_adapter_result,
    latest_reviewed_commits,
    merged_date,
    parse_pull_selector,
    pull_selector,
    safe_watermark,
    select_eligible_pulls,
    validate_canary_pull,
    validate_pull,
)
from review_records import build_record, validate_adapter_result
from test_review_io import REPEATED_KEY_JSON, REPEATED_KEY_REASON
from test_review_records import field_message, field_pattern, valid_adapter_result, valid_request


def frozen_clock(seconds: int) -> contextlib.AbstractContextManager[Any]:
    """The clock `utc_today` reads, stopped at `seconds` since the epoch."""
    return mock.patch.object(review_state, "time", mock.Mock(time=mock.Mock(return_value=seconds)))


class ReviewOperationTests(unittest.TestCase):
    @staticmethod
    def _never_asked(moved: list[MovedPull]) -> set[int]:
        raise AssertionError(f"no contribution is compared: {moved}")

    @staticmethod
    def _pull(number: int, state: str = "OPEN", merged_at: str | None = None) -> dict[str, Any]:
        return {
            "number": number,
            "title": f"Pull {number}",
            "url": f"https://github.com/example/one/pull/{number}",
            "state": state,
            "isDraft": False,
            "baseRefName": "main",
            "baseRefOid": "a" * 40,
            "headRefOid": chr(98 + number) * 40,
            "headRefName": f"feature-{number}",
            "mergedAt": merged_at,
        }

    def test_single_pull_canary_selector_is_explicit_and_bounded(self) -> None:
        self.assertEqual(("example/one", 42), parse_pull_selector("Example/One#42"))
        # A number past the interpreter's digit limit ends in the same refusal, not int()'s ValueError.
        for value in ("example/one", "example/one#0", "#42", "example/one#42#43", "example/one#1" + "0" * 5000):
            with self.subTest(value=value), self.assertRaises(ReviewOperationError):
                parse_pull_selector(value)
        selected = validate_canary_pull(self._pull(42), repository="example/one", number=42)
        self.assertEqual(42, selected["number"])
        draft = self._pull(42)
        draft["isDraft"] = True
        self.assertTrue(validate_canary_pull(draft, repository="example/one", number=42)["isDraft"])
        with self.assertRaisesRegex(ReviewOperationError, "does not match"):
            validate_canary_pull(self._pull(41), repository="example/one", number=42)

    def test_a_pull_request_is_named_by_its_selector_or_by_its_url(self) -> None:
        for argument in (
            "Example/One#42",
            "https://github.com/Example/One/pull/42",
            "HTTPS://GitHub.com/Example/One/pull/42/",
        ):
            with self.subTest(argument=argument):
                self.assertEqual("Example/One#42", pull_selector(argument))
        # What is no URL is left for parse_pull_selector to refuse.
        for argument in ("", "example/one", "42", "github.com/example/one/pull/42"):
            with self.subTest(argument=argument):
                self.assertEqual(argument, pull_selector(argument))
        for argument in (
            "https://github.com/example/one/pull/42/files",
            "https://github.com/example/one/issues/42",
            "http://github.com/example/one/pull/42",
            "https://example.com/example/one/pull/42",
            # A host of its own, which Unicode case folding reads as github.com's.
            "https://g\u0131thub.com/example/one/pull/42",
        ):
            with self.subTest(argument=argument), self.assertRaises(ReviewOperationError) as context:
                pull_selector(argument)
            self.assertEqual(
                f"{argument} is not a pull request URL; name one as https://github.com/<owner>/<repo>/pull/<number>",
                str(context.exception),
            )

    def test_pull_metadata_and_selectors_of_the_wrong_kind_are_field_errors(self) -> None:
        def changed(**fields: Any) -> dict[str, Any]:
            return {**self._pull(42), **fields}

        merged = self._pull(42, "MERGED", "2026-01-05T00:00:00Z")
        cases: tuple[tuple[Any, str, str, str], ...] = (
            ([], "pull", "an object", "an array"),
            (changed(extra=1), "pull", "an object of known fields", 'unknown field "extra"'),
            (
                {key: value for key, value in self._pull(42).items() if key != "title"},
                "pull",
                "an object with field title",
                "an object without it",
            ),
            (changed(number="42"), "pull.number", "an integer of at least 1", 'string "42"'),
            (changed(number=True), "pull.number", "an integer of at least 1", "boolean true"),
            (changed(number=42.0), "pull.number", "an integer of at least 1", "number 42.0"),
            (changed(number=0), "pull.number", "an integer of at least 1", "integer 0"),
            (changed(state="open"), "pull.state", 'one of "OPEN", "MERGED"', 'string "open"'),
            (changed(state=["OPEN"]), "pull.state", 'one of "OPEN", "MERGED"', "an array"),
            (changed(isDraft="false"), "pull.isDraft", "a boolean", 'string "false"'),
            (changed(isDraft=0), "pull.isDraft", "a boolean", "integer 0"),
            (changed(title=7), "pull.title", "a non-empty string", "integer 7"),
            (changed(url=""), "pull.url", "a non-empty string", "an empty string"),
            (changed(headRefOid={}), "pull.headRefOid", "a non-empty string", "an object"),
            (changed(baseRefName=None), "pull.baseRefName", "a non-empty string", "null"),
            (changed(body=["text"]), "pull.body", "a string", "an array"),
            ({**merged, "mergedAt": None}, "pull.mergedAt", "a non-empty string", "null"),
            ({**merged, "mergedAt": 20260105}, "pull.mergedAt", "a non-empty string", "integer 20260105"),
        )
        for value, path, expected, found in cases:
            with self.subTest(path=path, found=found):
                with self.assertRaises(ReviewOperationFieldError) as context:
                    validate_pull(value)
                self.assertEqual(field_message(path, expected, found), str(context.exception))
        selectors: tuple[tuple[Any, str], ...] = (
            (42, "integer 42"),
            (None, "null"),
            ("", "an empty string"),
            (["a/b#1"], "an array"),
        )
        for selector, found in selectors:
            with self.subTest(selector=selector), self.assertRaises(ReviewOperationFieldError) as context:
                parse_pull_selector(selector)
            self.assertEqual(field_message("pull selector", "a non-empty string", found), str(context.exception))

    def test_selection_skips_current_heads_and_old_merges(self) -> None:
        pulls = [
            self._pull(1),
            self._pull(2, "MERGED", "2025-12-01T00:00:00Z"),
            self._pull(3, "MERGED", "2026-01-03T00:00:00Z"),
        ]
        selected = select_eligible_pulls(
            pulls,
            merged_since=date(2026, 1, 1),
            reviewed_commits=lambda numbers: {1: ReviewedCommits("c" * 40, "a" * 40)},
            unchanged=self._never_asked,
        )
        self.assertEqual([3], [item["number"] for item in selected])

    def test_selection_reads_the_archive_only_for_pulls_past_the_state_and_watermark_filters(self) -> None:
        draft = self._pull(4)
        draft["isDraft"] = True
        pulls = [
            self._pull(5, "MERGED", "2026-01-01T00:00:00Z"),  # merged on the watermark day
            self._pull(1),
            draft,
            # Merged before the watermark: a later comment or label lists it again, but it stays out.
            self._pull(2, "MERGED", "2025-12-31T23:59:59Z"),
            self._pull(3, "MERGED", "2026-01-03T00:00:00Z"),
        ]
        looked_up: list[list[int]] = []

        def heads(numbers: list[int]) -> dict[int, ReviewedCommits]:
            looked_up.append(list(numbers))
            return {5: ReviewedCommits(pulls[0]["headRefOid"], "a" * 40)}

        selected = select_eligible_pulls(
            pulls, merged_since=date(2026, 1, 1), reviewed_commits=heads, unchanged=self._never_asked
        )
        self.assertEqual([[1, 3, 5]], looked_up)
        self.assertEqual([1, 3], [item["number"] for item in selected])

        looked_up.clear()
        forced = select_eligible_pulls(
            pulls, merged_since=date(2026, 1, 1), reviewed_commits=heads, unchanged=self._never_asked, force=True
        )
        self.assertEqual([], looked_up)
        self.assertEqual([1, 3, 5], [item["number"] for item in forced])

    def test_selection_refuses_duplicate_and_malformed_pulls_before_reading_the_archive(self) -> None:
        def heads(numbers: list[int]) -> dict[int, ReviewedCommits]:
            raise AssertionError("the archive is read only after every pull is validated")

        for pulls in ([self._pull(1), self._pull(1)], [self._pull(1), {"number": 2}]):
            with self.subTest(pulls=pulls), self.assertRaises(ReviewOperationError):
                select_eligible_pulls(
                    pulls, merged_since=date(2026, 1, 1), reviewed_commits=heads, unchanged=self._never_asked
                )

    def test_a_moved_head_is_eligible_unless_its_contribution_is_unchanged(self) -> None:
        pulls = [self._pull(number) for number in (1, 2, 3, 4, 5)]
        reviewed = {
            1: ReviewedCommits("0" * 40, "a" * 40),  # moved, its contribution the same
            2: ReviewedCommits("0" * 40, "a" * 40),  # moved, its contribution changed or undecided
            3: ReviewedCommits("0" * 40, None),  # moved under a legacy review, which recorded no base
            4: ReviewedCommits(pulls[3]["headRefOid"], "a" * 40),  # not moved
        }
        asked: list[list[MovedPull]] = []

        def unchanged(moved: list[MovedPull]) -> set[int]:
            asked.append(moved)
            return {1}

        selected = select_eligible_pulls(
            pulls, merged_since=date(2026, 1, 1), reviewed_commits=lambda numbers: reviewed, unchanged=unchanged
        )
        self.assertEqual([2, 3, 5], [item["number"] for item in selected])
        self.assertEqual([[(pulls[0], reviewed[1]), (pulls[1], reviewed[2])]], asked)

    def test_a_reviewed_head_on_another_base_is_eligible_unless_its_contribution_is_unchanged(self) -> None:
        # GitHub retargets a pull request with no new head once the lower one of its stack is squash-merged.
        pulls = [self._pull(number) for number in (1, 2, 3, 4)]
        reviewed = {
            1: ReviewedCommits(pulls[0]["headRefOid"], "f" * 40),  # retargeted, its contribution the same
            2: ReviewedCommits(pulls[1]["headRefOid"], "f" * 40),  # retargeted, its contribution changed or undecided
            3: ReviewedCommits(pulls[2]["headRefOid"], None),  # a legacy review, which recorded no base to compare
            4: ReviewedCommits(pulls[3]["headRefOid"], "a" * 40),  # on the base it was reviewed on
        }
        asked: list[list[MovedPull]] = []

        def unchanged(moved: list[MovedPull]) -> set[int]:
            asked.append(moved)
            return {1}

        selected = select_eligible_pulls(
            pulls, merged_since=date(2026, 1, 1), reviewed_commits=lambda numbers: reviewed, unchanged=unchanged
        )
        self.assertEqual([2], [item["number"] for item in selected])
        self.assertEqual([[(pulls[0], reviewed[1]), (pulls[1], reviewed[2])]], asked)

    def test_a_review_covers_a_pull_request_on_its_own_head_and_base(self) -> None:
        pull = self._pull(1)
        head, base = pull["headRefOid"], pull["baseRefOid"]
        self.assertTrue(ReviewedCommits(head, base).covers(pull))
        self.assertTrue(ReviewedCommits(head, None).covers(pull), "a legacy review recorded no base")
        self.assertFalse(ReviewedCommits(head, "f" * 40).covers(pull))
        self.assertFalse(ReviewedCommits("0" * 40, base).covers(pull))
        self.assertFalse(ReviewedCommits("0" * 40, None).covers(pull))

    def test_an_answer_about_a_head_that_did_not_move_selects_nothing_it_would_not(self) -> None:
        pulls = [self._pull(1), self._pull(2)]
        reviewed = {1: ReviewedCommits("0" * 40, "a" * 40)}
        selected = select_eligible_pulls(
            pulls,
            merged_since=date(2026, 1, 1),
            reviewed_commits=lambda numbers: reviewed,
            unchanged=lambda moved: {2},  # never reviewed, so not the comparison's to drop
        )
        self.assertEqual([1, 2], [item["number"] for item in selected])

    def test_no_moved_head_with_a_recorded_base_asks_nothing(self) -> None:
        pulls = [self._pull(1), self._pull(2)]
        reviewed = {1: ReviewedCommits(pulls[0]["headRefOid"], "a" * 40), 2: ReviewedCommits("0" * 40, None)}
        selected = select_eligible_pulls(
            pulls, merged_since=date(2026, 1, 1), reviewed_commits=lambda numbers: reviewed, unchanged=self._never_asked
        )
        self.assertEqual([2], [item["number"] for item in selected])

    def test_watermark_retains_unreviewed_merges(self) -> None:
        merged = [self._pull(2, "MERGED", "2026-01-05T00:00:00Z"), self._pull(3, "MERGED", "2026-01-08T00:00:00Z")]
        previous = date(2026, 1, 1)
        self.assertEqual(
            date(2026, 1, 7),
            safe_watermark(previous=previous, today=date(2026, 1, 10), eligible_merged=merged, completed_numbers={2}),
        )

    def test_watermark_uses_the_earliest_pending_merge_date(self) -> None:
        self.assertEqual(
            date(2026, 1, 4),
            safe_watermark(
                previous=date(2026, 1, 1),
                today=date(2026, 1, 10),
                eligible_merged=[
                    self._pull(3, "MERGED", "2026-01-08T00:00:00Z"),
                    self._pull(2, "MERGED", "2026-01-05T23:59:59Z"),
                ],
                completed_numbers=set(),
            ),
        )

    def test_watermark_advances_to_today_without_pending_merges(self) -> None:
        for merged in ([], [self._pull(2, "MERGED", "2026-01-05T00:00:00Z")]):
            with self.subTest(merged=merged):
                self.assertEqual(
                    date(2026, 1, 10),
                    safe_watermark(
                        previous=date(2026, 1, 1),
                        today=date(2026, 1, 10),
                        eligible_merged=merged,
                        completed_numbers={2},
                    ),
                )

    def test_watermark_never_moves_backwards(self) -> None:
        for previous, merged in (
            (date(2026, 1, 11), []),
            (date(2026, 1, 1), [self._pull(2, "MERGED", "2026-01-01T00:00:00Z")]),
        ):
            with self.subTest(previous=previous, merged=merged):
                self.assertEqual(
                    previous,
                    safe_watermark(
                        previous=previous, today=date(2026, 1, 10), eligible_merged=merged, completed_numbers=set()
                    ),
                )

    def test_watermark_refuses_malformed_pending_merge_dates(self) -> None:
        for merged_at in ("not-a-date", "2026-02-30T00:00:00Z", "", None):
            with self.subTest(merged_at=merged_at), self.assertRaises(ReviewOperationError):
                safe_watermark(
                    previous=date(2026, 1, 1),
                    today=date(2026, 1, 10),
                    eligible_merged=[self._pull(2, "MERGED", merged_at)],
                    completed_numbers=set(),
                )

    def test_watermark_validates_completed_merge_metadata(self) -> None:
        pull = self._pull(2, "MERGED", "2026-01-05T00:00:00Z")
        del pull["headRefOid"]
        with self.assertRaisesRegex(
            ReviewOperationFieldError, field_pattern("pull", "an object with field headRefOid", "an object without it")
        ):
            safe_watermark(
                previous=date(2026, 1, 1), today=date(2026, 1, 10), eligible_merged=[pull], completed_numbers={2}
            )

    def test_today_is_the_utc_date_on_either_side_of_utc_midnight(self) -> None:
        # Seconds since the epoch, written out so the expected dates do not come from the code under test. East of
        # UTC the first is already the next local day; west of UTC the second is still the previous one.
        for seconds, expected in ((1773187199, date(2026, 3, 10)), (1773187200, date(2026, 3, 11))):
            with self.subTest(seconds=seconds), frozen_clock(seconds):
                self.assertEqual(expected, review_state.utc_today())

    def test_merge_dates_are_utc_dates_whatever_offset_the_time_carries(self) -> None:
        for merged_at, expected in (
            ("2026-03-10T23:59:59Z", date(2026, 3, 10)),
            ("2026-03-11T00:00:00Z", date(2026, 3, 11)),
            ("2026-03-11T01:30:00+02:00", date(2026, 3, 10)),  # the next local day east of UTC
            ("2026-03-10T20:30:00-05:00", date(2026, 3, 11)),  # the previous local day west of UTC
            ("2026-03-10T23:30:00", date(2026, 3, 10)),  # no offset is read as UTC
        ):
            with self.subTest(merged_at=merged_at):
                self.assertEqual(expected, merged_date(self._pull(2, "MERGED", merged_at)))

    def test_a_merge_time_in_another_form_or_outside_the_calendar_names_its_pull_request(self) -> None:
        for merged_at in ("2026-W47T10", "20261123T100000Z", "0001-01-01T00:00:00+01:00"):
            with (
                self.subTest(merged_at=merged_at),
                self.assertRaisesRegex(ReviewOperationError, "^Pull 2 has invalid mergedAt$"),
            ):
                merged_date(self._pull(2, "MERGED", merged_at))

    def test_generic_and_specialized_results_share_record_pipeline(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            request = {
                "protocol_version": 1,
                "mode": "initial",
                "repository": "example/one",
                "pull_number": 12,
                "pull_request": {
                    "title": "Improve behavior",
                    "url": "https://github.com/example/one/pull/12",
                    "base_ref": "main",
                    "base_sha": "a" * 40,
                    "head_sha": "b" * 40,
                },
                "diff_path": str(root / "diff.patch"),
                "prior_findings": [],
                "github_comments": [],
            }
            request_path = root / "request.json"
            request_path.write_text(json.dumps(request), encoding="utf-8")
            result_path = root / "result.json"
            result_path.write_text(json.dumps(valid_adapter_result()), encoding="utf-8")
            archive = root / "archive"
            json_path, markdown_path, persisted = commit_adapter_result(
                request_path=request_path,
                result_path=result_path,
                archive_root=archive,
                policy={"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3},
                adapter={
                    "name": "repository-specialist",
                    "scope": "repository",
                    "source_commit": "c" * 40,
                    "source_hashes": {"SKILL.md": "d" * 64},
                },
                base=archive_base(None, []),
                # A reviewer that read and searched nothing: without report inputs, the note does not call it small.
                reviewers=[
                    {
                        "id": "generic",
                        "category": "General",
                        "files": 1,
                        "findings": 1,
                        "retries": 0,
                        "dispositions_only": False,
                        "files_read": 0,
                        "bytes_read": 0,
                        "searches": 0,
                    }
                ],
                patches={"src/app.py": {"sha256": "e" * 64, "lines": 5000}},
            )
            self.assertTrue(json_path.is_file())
            self.assertTrue(markdown_path.is_file())
            self.assertEqual("F001", persisted["findings"][0]["id"])
            self.assertIn(
                "> **No source read:** reviewer `generic` read no file of the source beyond the diff of this "
                "5000-line change.\n",
                markdown_path.read_text(encoding="utf-8"),
            )

    def test_archive_retry_reuses_validated_pending_local_record(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            request = {
                "protocol_version": 1,
                "mode": "initial",
                "repository": "example/one",
                "pull_number": 12,
                "pull_request": {
                    "title": "Improve behavior",
                    "url": "https://github.com/example/one/pull/12",
                    "base_ref": "main",
                    "base_sha": "a" * 40,
                    "head_sha": "b" * 40,
                },
                "diff_path": str(root / "diff.patch"),
                "prior_findings": [],
                "github_comments": [],
            }
            request_path = root / "request.json"
            result_path = root / "result.json"
            request_path.write_text(json.dumps(request), encoding="utf-8")
            result_path.write_text(json.dumps(valid_adapter_result()), encoding="utf-8")
            archive = root / "archive"
            archive.write_text("in the archive's place", encoding="utf-8")
            local = root / "local"
            arguments: dict[str, Any] = {
                "request_path": request_path,
                "result_path": result_path,
                "archive_root": archive,
                "local_mirror_root": local,
                "policy": {"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3},
                "adapter": {"name": "generic", "scope": "generic", "source_commit": None, "source_hashes": {}},
                "base": archive_base(None, []),
            }
            # An archive whose folder is a file is refused before anything is recorded. The run keeps its result,
            # so the review is recorded once the folder is back.
            with self.assertRaisesRegex(file_presence.NotADirectory, "archive"):
                commit_adapter_result(**arguments)
            self.assertFalse(local.exists())
            archive.unlink()
            # One that cannot be written keeps the record in the local mirror.
            archive.mkdir()
            (archive / ".locks").write_text("blocks the lock's folder", encoding="utf-8")
            with self.assertRaises(PersistenceError):
                commit_adapter_result(**arguments)
            self.assertIsNotNone(latest_record(local, "example/one", 12))
            (archive / ".locks").unlink()
            json_path, _, persisted = commit_adapter_result(**arguments)
            self.assertTrue(json_path.is_file())
            latest = latest_record(local, "example/one", 12)
            if latest is None:
                self.fail("the retried commit is in the local mirror")
            self.assertEqual(latest["artifacts"], persisted["artifacts"])

    def test_a_result_or_request_that_repeats_a_key_is_refused_without_its_text(self) -> None:
        # The reviewer writes the result, and one outside the guard can rewrite the request.
        for written in ("result_path", "request_path"):
            with self.subTest(written), tempfile.TemporaryDirectory() as temporary:
                arguments = self._pending_mirror_commit(Path(temporary))
                arguments[written].write_bytes(REPEATED_KEY_JSON)
                with self.assertRaises(PersistenceError) as raised:
                    commit_adapter_result(**arguments)
                self.assertEqual(
                    f"Cannot read valid JSON from {arguments[written]}: {REPEATED_KEY_REASON}", str(raised.exception)
                )

    @staticmethod
    def _pending_mirror_commit(root: Path) -> dict[str, Any]:
        request = {
            "protocol_version": 1,
            "mode": "initial",
            "repository": "example/one",
            "pull_number": 12,
            "pull_request": {
                "title": "Improve behavior",
                "url": "https://github.com/example/one/pull/12",
                "base_ref": "main",
                "base_sha": "a" * 40,
                "head_sha": "b" * 40,
            },
            "diff_path": str(root / "diff.patch"),
            "prior_findings": [],
            "github_comments": [],
        }
        arguments: dict[str, Any] = {
            "request_path": root / "request.json",
            "result_path": root / "result.json",
            "archive_root": root / "archive",
            "local_mirror_root": root / "local",
            "policy": {"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3},
            "adapter": {"name": "generic", "scope": "generic", "source_commit": None, "source_hashes": {}},
            "base": archive_base(None, []),
        }
        arguments["request_path"].write_text(json.dumps(request), encoding="utf-8")
        arguments["result_path"].write_text(json.dumps(valid_adapter_result()), encoding="utf-8")
        unrelated = build_record(
            valid_request(number=13), valid_adapter_result(number=13), version=1, policy=arguments["policy"]
        )
        for archive in (arguments["archive_root"], arguments["local_mirror_root"]):
            commit_record(archive, "example/one", 13, unrelated, expected_latest_version=None)
        commit_adapter_result(
            **{**arguments, "archive_root": arguments["local_mirror_root"], "local_mirror_root": None}
        )
        return arguments

    def _assert_mirror_refusal(self, arguments: dict[str, Any], message: str) -> None:
        roots = [arguments["archive_root"], arguments["local_mirror_root"]]
        before = [
            {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()} for root in roots
        ]
        for files in before:
            self.assertIn(Path("example") / "one" / "pulls" / "13" / "review.json", files)
            self.assertIn(Path("example") / "one" / "pulls" / "13" / "review.md", files)
        with self.assertRaises(ReviewOperationError) as raised:
            commit_adapter_result(**arguments)
        self.assertIs(type(raised.exception), ReviewOperationError)
        self.assertEqual(message, str(raised.exception))
        for root, expected in zip(roots, before, strict=True):
            with self.subTest(archive=root.name):
                self.assertEqual(
                    expected, {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}
                )

    def test_mirror_refuses_a_reported_version_without_a_valid_record(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            arguments = self._pending_mirror_commit(Path(temporary))
            local = arguments["local_mirror_root"]
            directory = pull_directory(local, "example/one", 12)
            observed = list_versions(directory)
            self.assertEqual([1], observed)
            self.assertIsNotNone(latest_record(local, "example/one", 12))
            (directory / "review.json").unlink()
            self.assertIsNone(latest_record(local, "example/one", 12))
            # The record disappeared after the version scan; only that stale observation is simulated.
            with mock.patch("review_operation.list_versions", return_value=observed) as versions:
                self._assert_mirror_refusal(arguments, "Local mirror reports a version without a valid record")
            versions.assert_called_once_with(directory)

    def test_a_review_stopped_between_the_mirror_and_the_archive_is_still_recorded_by_its_own_run(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            arguments = self._pending_mirror_commit(Path(temporary))
            archive, local = arguments["archive_root"], arguments["local_mirror_root"]
            with self.assertRaisesRegex(ArchiveError, "holds version 1 of example/one#12 .* holds no review: finalize"):
                refuse_unrecordable(archive, "example/one", 12, None, mirror=local)
            commit_adapter_result(**arguments)
            self.assertEqual([1], list_versions(pull_directory(archive, "example/one", 12)))
            refuse_unrecordable(archive, "example/one", 12, 1, mirror=local)

    def test_mirror_refuses_a_different_pending_review(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            arguments = self._pending_mirror_commit(Path(temporary))
            result = valid_adapter_result()
            result["summary"] = "A different review of the same head."
            arguments["result_path"].write_text(json.dumps(result), encoding="utf-8")
            self._assert_mirror_refusal(
                arguments, "Local mirror contains a different pending review; reconcile before retrying"
            )

    def test_mirror_refuses_versions_that_differ_from_the_archive(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            arguments = self._pending_mirror_commit(Path(temporary))
            local = arguments["local_mirror_root"]
            record = build_record(valid_request(), valid_adapter_result(), version=2, policy=arguments["policy"])
            commit_record(local, "example/one", 12, record, expected_latest_version=1)
            self.assertEqual([1, 2], list_versions(pull_directory(local, "example/one", 12)))
            self.assertIsNotNone(latest_record(local, "example/one", 12))
            self.assertEqual([], list_versions(pull_directory(arguments["archive_root"], "example/one", 12)))
            self._assert_mirror_refusal(
                arguments, "Local mirror and archive versions differ; reconcile before committing"
            )

    def test_latest_reviewed_commits_ignores_missing_pull_records(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = validate_adapter_result(
                valid_adapter_result(),
                expected_repository="example/one",
                expected_number=12,
                expected_head_sha="b" * 40,
            )
            record = build_record(
                valid_request(),
                result,
                version=1,
                policy={"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3},
            )
            commit_record(root, "example/one", 12, record, expected_latest_version=None)
            self.assertEqual(
                {12: ReviewedCommits("b" * 40, "a" * 40)},
                latest_reviewed_commits(root, "example/one", [12, 13]),
            )
