from __future__ import annotations

import contextlib
import dataclasses
import errno
import io
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, cast, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import file_lock
import json_writer
import path_keys
import review_guidance
import review_insights as ri
import review_records
import review_synthesis
import skill_roots
import whole_number
from git_client import GitClient
from markdown_literal import markdown_line
from review_archive import commit_record, current_ledger, pull_directory, pull_records
from review_config import write_config
from review_flags import FlagError, add_flag, load_store, resolve_flag
from review_io import PersistenceError, ResourceLock
from review_records import LedgerEntry, ReviewRecord, build_record, carried_findings, validate_adapter_result
from test_atomic_file import hidden_for_a_moment, link_folder, without_waits
from test_file_presence import link_directory_to_nothing
from test_permission_denial import can_deny_access
from test_review_archive import unstatable
from test_review_io import assert_locks_folder_judged, deployed_skill

# Leaves out a test whose permission refuses root nothing on Linux and macOS, where no mode stops root.
DENIABLE = unittest.skipUnless(can_deny_access(), "a mode refuses root nothing on Linux and macOS")

SKIP_ALLOWED = {
    "<module>": "DENIABLE leaves out, for root on Linux and macOS, a test whose permission refuses root nothing "
    "there, so that its outcome never depends on who runs it, as test_permission_denial.can_deny_access reads the "
    "user",
}

SCRIPT_DIRECTORY = Path(__file__).resolve().parent

DECIDED_AT = datetime(2026, 2, 3, 9, 30, tzinfo=UTC)
# How a report refuses an analyzer recommendation's per-tool counts it cannot read.
TOOLS_REFUSED = "REC-003.tools must be its findings counted by coverage and tool"
# Each character Python's str.splitlines breaks a line at that record text, a path a pull request named, or an older
# flag's finding ID may hold.
LINE_BREAKS = ("\u2028", "\u2029", "\x85", "\r", "\n")
# Text a reviewer, a person, or the model wrote that Markdown would read as markup: an HTML comment that hides the rest
# of the report, a link, a mention, a table cell's border, and a backslash, which escapes what follows it.
UNTRUSTED = "<!-- hidden [x](https://example.com) @user | \\ end"
# The same text as insights.md must hold it, each ASCII punctuation character a character entity, so it renders as
# the text it is and nothing else.
LITERAL = (
    "&lt;&#33;&#45;&#45; hidden &#91;x&#93;&#40;https&#58;&#47;&#47;example&#46;com&#41; &#64;user &#124; &#92; end"
)
# Markup any of these would open, none of which a report the script writes holds.
MARKUP = ("<!--", "](", "@user", "\\|", "| \\")


def reviewer(identifier: str, model: str | None = None) -> dict[str, Any]:
    """A `review.reviewers` entry as `finalize` records it; a repository entrypoint reviewer names no model."""
    entry = {
        "id": identifier,
        "category": "Fixture",
        "files": 1,
        "findings": 0,
        "retries": 0,
        "dispositions_only": False,
    }
    return entry if model is None else {**entry, "model": model}


def covered(coverage: str, tool: str, rule: str) -> tuple[str, str, dict[str, str]]:
    """A Correctness finding from source `fixture` that an analyzer rule could catch."""
    return "Correctness", "fixture", {"coverage": coverage, "tool": tool, "rule": rule}


def record(
    repository: str,
    number: int,
    categories: list[str | tuple[str, str] | tuple[str, str, dict[str, str]]],
    *,
    version: int = 1,
    reviewed_at: str = "2026-01-15T12:00:00+00:00",
    reviewers: list[dict[str, Any]] | None = None,
    adapter: dict[str, Any] | None = None,
) -> ReviewRecord:
    """A record whose findings have these categories, each from source `fixture`, a (category, source) pair, or a
    (category, source, analyzer) triple; a finding with analyzer coverage also has a headline. The adapter is the
    generic reviewer unless one is given."""
    head = f"{version:x}" * 40
    request = {
        "repository": repository,
        "pull_number": number,
        "pull_url": f"https://github.com/{repository}/pull/{number}",
        "title": "Fixture",
        "base_ref": "main",
        "base_sha": "a" * 40,
        "head_sha": head,
        "mode": "initial",
        "adapter": adapter or {"name": "generic", "scope": "generic", "source_commit": None, "source_hashes": {}},
    }
    if reviewers:
        request["reviewers"] = reviewers
    items = [item if isinstance(item, tuple) else (item, "fixture") for item in categories]
    findings = [
        {
            "candidate_key": f"k{index}",
            "severity": "SHOULD_FIX",
            "category": item[0],
            "path": f"src/{index}.cs",
            "line": 3,
            "body": "Fix this.",
            "evidence": "Evidence.",
            "source": item[1],
            **({"analyzer": item[2], "title": f"Headline {index}"} if len(item) > 2 else {}),
        }
        for index, item in enumerate(items)
    ]
    result = validate_adapter_result(
        {
            "protocol_version": 1,
            "repository": repository,
            "pull_number": number,
            "head_sha": head,
            "summary": "Fixture",
            "reviewer": "fixture",
            "status": "complete",
            "findings": findings,
            "prior_dispositions": [],
            "usage": None,
        },
        expected_repository=repository,
        expected_number=number,
        expected_head_sha=head,
    )
    return build_record(
        request,
        result,
        version=version,
        policy={"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3},
        reviewed_at=reviewed_at,
    )


class ANCHORED:
    """The `flag` helper's default: the flag names its review by the archived record's hash."""


class InsightFixture(unittest.TestCase):
    @override
    def setUp(self) -> None:
        without_waits(self)  # no flag store is there, which a check of a replaced file finds missing after its waits
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "insights root with spaces"
        # The temporary directory the synthesis runs are made in, so each test's runs go with its folder.
        self.temporary = Path(temporary.name).resolve() / "temporary"
        self.temporary.mkdir()
        patcher = mock.patch.object(tempfile, "tempdir", str(self.temporary))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.archive = self.root / "archive"
        self.summary = self.root / "summary"
        self.flags = self.root / "flags" / "flags.json"
        self.config_path = self.root / "config.json"
        generic = {
            "reviewer": {
                "id": "generic",
                "protocol_version": 1,
                "trusted_ref": None,
                "scope": "generic",
                "manifest_path": None,
            },
            "checkout_path": None,
        }
        write_config(
            {
                "schema_version": 1,
                "default_repository_set": "primary",
                "repository_sets": {"primary": ["owner/repo"], "both": ["owner/repo", "owner/other"]},
                "repositories": {"owner/repo": generic, "owner/other": generic},
                "operation_repository_sets": {"review-insights": "both"},
                "archive_root": str(self.archive),
                "local_mirror_root": None,
                "summary_root": str(self.summary),
                "dashboard_file": str(self.root / "dashboard.md"),
                "github_login": "reviewer",
            },
            self.config_path,
        )
        self.services = ri.Services(now=lambda: DECIDED_AT, flags_path=lambda: self.flags)

    def commit(
        self,
        repository: str,
        number: int,
        categories: list[str | tuple[str, str] | tuple[str, str, dict[str, str]]],
        **options: Any,
    ) -> None:
        version = options.get("version", 1)
        commit_record(
            self.archive,
            repository,
            number,
            record(repository, number, categories, **options),
            expected_latest_version=None if version == 1 else version - 1,
        )

    def flag(
        self,
        category: str,
        *,
        repository: str | None = "owner/repo",
        pull: int | None = 7,
        version: int | None = 1,
        finding: str | None = "F001",
        review_sha256: str | type[ANCHORED] | None = ANCHORED,
    ) -> str:
        """Add an open flag; one naming a finding names its review by the archived record's hash, as
        flag-review-finding writes it, unless `review_sha256` gives another or None."""
        if review_sha256 is ANCHORED:
            review_sha256 = None
            if repository is not None and pull is not None and version is not None and finding:
                review_sha256 = review_records.review_hashes(pull_records(self.archive, repository, pull)).get(version)
        identifier: str = add_flag(
            self.flags,
            category=category,
            body="Observation.",
            repository=repository,
            pull_number=pull,
            review_version=version,
            finding_id=finding,
            review_sha256=cast(str | None, review_sha256),
        )["id"]
        return identifier

    def run_main(self, *arguments: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ri.main(["--config", str(self.config_path), *arguments], services=self.services)
        return code, out.getvalue(), err.getvalue()

    def assertFailed(self, result: tuple[int, str, str], message: str) -> None:
        """A failure exits 1 with a single `FAILED` line on stdout naming `message`, and nothing on stderr."""
        code, out, err = result
        self.assertEqual((1, ""), (code, err))
        lines = out.splitlines()
        self.assertEqual(1, len(lines), lines)
        self.assertTrue(lines[0].startswith("FAILED "), lines)
        self.assertIn(message, lines[0])

    def execute(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                "-B",
                str(SCRIPT_DIRECTORY / "review_insights.py"),
                "--config",
                str(self.config_path),
                *arguments,
            ],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            env={**os.environ, "CODE_REVIEW_FLAGS": str(self.flags)},
        )

    def custom_rules(self, json_path: Path) -> list[str]:
        """The `--rules` argument naming every custom-candidate recommendation the report at `json_path` gives."""
        report = json.loads(json_path.read_text(encoding="utf-8"))
        return ["--rules", ",".join(item["id"] for item in ri.custom_candidates(report))]

    def report(self, *arguments: str, reviewers: bool = False, decide: bool = False) -> tuple[Path, list[str]]:
        """The report's path and its RECOMMENDATION lines, with their REVIEWER lines when `reviewers` is set and their
        DECIDE and DECIDE_CUSTOM lines when `decide` is. The synthesis lines, `NO_PREVIOUS_PERIOD` among them, are
        left out; the synthesis and period tests read them."""
        code, out, err = self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31", *arguments)
        self.assertEqual(0, code, err)
        lines = out.splitlines()
        json_path = Path(lines[0].removeprefix("REPORT "))
        self.assertEqual(f"MARKDOWN {json_path.with_suffix('.md')}", lines[1])
        return json_path, [
            line
            for line in lines[2:]
            if not line.startswith(("SYNTHESIS", "NO_PREVIOUS_PERIOD "))
            and (reviewers or not line.startswith("REVIEWER "))
            and (decide or not line.startswith("DECIDE"))
        ]


class ReportTests(InsightFixture):
    def test_the_report_is_written_two_space_indented_with_sorted_keys_and_text_past_ascii_kept(self) -> None:
        # The report is a record a person reads and diffs across runs, so its bytes are fixed.
        json_path = self.summary / "insights.json"
        with mock.patch.object(ri, "render", return_value="# Report\n"):
            ri.write_report(json_path, {"synthesis": None, "title": "café", "counts": [1]})
        self.assertEqual(
            '{\n  "counts": [\n    1\n  ],\n  "synthesis": null,\n  "title": "café"\n}\n'.encode(),
            json_path.read_bytes(),
        )

    def test_report_reads_the_configured_scope_and_links_flags_by_finding_category(self) -> None:
        self.commit("owner/repo", 7, ["Correctness", "Style"])
        self.commit("owner/repo", 7, ["Style", "Correctness"], version=2)
        self.commit("owner/other", 3, ["Correctness"])
        self.commit("owner/repo", 9, ["Correctness"], reviewed_at="2026-02-15T12:00:00+00:00")
        latest_style = self.flag("guideline", version=2)
        latest_correctness = self.flag("guideline", version=2, finding="F002")
        other = self.flag("rule", repository="owner/other", pull=3)
        self.flag("unrelated", pull=9)
        self.flag("missing review", version=3)
        self.flag("general", repository=None, pull=None, version=None, finding=None)
        resolve_flag(self.flags, self.flag("done", version=2, finding="F002"), "Handled")
        json_path, lines = self.report()
        self.assertEqual(self.summary / "both" / "2026-01-01--2026-01-31" / "insights.json", json_path)
        self.assertEqual(
            [
                f"RECOMMENDATION REC-001 Correctness findings=3 decision=deferred flags={latest_correctness},{other}",
                f"RECOMMENDATION REC-002 Style findings=2 decision=deferred flags={latest_style}",
            ],
            lines,
        )
        report = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(11, report["schema_version"])
        self.assertEqual(3, report["record_count"], "the out-of-range review is excluded")
        self.assertEqual([], report["recommendations"][0]["decision_history"])
        markdown = json_path.with_suffix(".md").read_text(encoding="utf-8")
        self.assertIn(f"Linked flags: {latest_style}", markdown)
        self.assertIn("payload", markdown)

    def test_findings_are_counted_by_the_reviewer_and_model_that_raised_them(self) -> None:
        specialists = [
            reviewer("security", "claude-opus-5-5"),
            reviewer("style", "claude-haiku-4-5"),
            reviewer("database"),
        ]
        self.commit(
            "owner/repo",
            7,
            [
                ("Correctness", "security + style"),
                ("Correctness", "security"),
                ("Style", "style"),
                ("Correctness", "database"),
            ],
            reviewers=specialists,
        )
        # A repository entrypoint reviewer is the record's only reviewer, names no model, and writes its own source.
        self.commit("owner/repo", 8, [("Correctness", "Repository review pass")], reviewers=[reviewer("repo-reviewer")])
        # The same specialist on another model is counted apart.
        self.commit(
            "owner/repo",
            10,
            [("Correctness", "security")],
            reviewers=[reviewer("security", "claude-sonnet-5-5"), reviewer("style", "claude-haiku-4-5")],
        )
        # A record from before reviewers were recorded has only its source, which may be free text.
        self.commit("owner/other", 3, [("Correctness", "legacy-a + legacy|b")])
        merged = self.flag("guideline")  # F001 of pull 7, raised by both security and style
        again = self.flag("guideline")  # a second flag on the same finding counts it once
        style_flag = self.flag("guideline", finding="F003")
        resolve_flag(self.flags, self.flag("done", finding="F002"), "Handled")  # a resolved flag counts nothing
        json_path, lines = self.report(reviewers=True)
        self.assertEqual(
            [
                f"RECOMMENDATION REC-001 Correctness findings=6 decision=deferred flags={merged},{again}",
                "REVIEWER REC-001 security model=claude-opus-5-5 findings=2 flagged=1 addressed=0 still_present=0",
                "REVIEWER REC-001 database model=unknown findings=1 flagged=0 addressed=0 still_present=0",
                "REVIEWER REC-001 legacy-a model=unknown findings=1 flagged=0 addressed=0 still_present=0",
                "REVIEWER REC-001 legacy|b model=unknown findings=1 flagged=0 addressed=0 still_present=0",
                "REVIEWER REC-001 repo-reviewer model=unknown findings=1 flagged=0 addressed=0 still_present=0",
                "REVIEWER REC-001 security model=claude-sonnet-5-5 findings=1 flagged=0 addressed=0 still_present=0",
                "REVIEWER REC-001 style model=claude-haiku-4-5 findings=1 flagged=1 addressed=0 still_present=0",
                f"RECOMMENDATION REC-002 Style findings=1 decision=deferred flags={style_flag}",
                "REVIEWER REC-002 style model=claude-haiku-4-5 findings=1 flagged=1 addressed=0 still_present=0",
            ],
            lines,
        )
        style = json.loads(json_path.read_text(encoding="utf-8"))["recommendations"][1]
        self.assertEqual(
            [
                {
                    "reviewer": "style",
                    "model": "claude-haiku-4-5",
                    "findings": 1,
                    "flagged_findings": 1,
                    "addressed": 0,
                    "still_present": 0,
                }
            ],
            style["reviewers"],
        )
        markdown = json_path.with_suffix(".md").read_text(encoding="utf-8")
        self.assertIn(
            "| Reviewer | Model | Findings | Flagged | Addressed | Still present |\n"
            "| --- | --- | --- | --- | --- | --- |\n| security | claude&#45;opus&#45;5&#45;5 | 2 | 1 | 0 | 0 |\n",
            markdown,
        )
        self.assertIn("| legacy&#124;b | unknown | 1 | 0 | 0 | 0 |\n", markdown)

    def test_later_dispositions_count_findings_addressed_and_still_present_by_reviewer_and_category(self) -> None:
        policy = {"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3}
        reviewers = [reviewer("security", "claude-opus-5-5"), reviewer("style", "claude-haiku-4-5")]
        ledger: list[LedgerEntry] = []
        # Version 1 is in range; the re-reviews that judged its findings come after it and are read all the same.
        for version, reviewed_at, findings, dispositions in (
            (
                1,
                "2026-01-15T12:00:00+00:00",
                [("Correctness", "security"), ("Correctness", "security"), ("Style", "style")],
                [],
            ),
            (
                2,
                "2026-02-10T12:00:00+00:00",
                [],
                [("v1:F001", "addressed"), ("v1:F002", "still_present"), ("v1:F003", "still_present")],
            ),
            (3, "2026-02-11T12:00:00+00:00", [], [("v1:F002", "still_present"), ("v1:F003", "addressed")]),
        ):
            head = f"{version:x}" * 40
            request = {
                "repository": "owner/repo",
                "pull_number": 7,
                "pull_url": "https://github.com/owner/repo/pull/7",
                "title": "Fixture",
                "base_ref": "main",
                "base_sha": "a" * 40,
                "head_sha": head,
                "mode": "initial" if version == 1 else "re-review",
                "reviewers": reviewers,
                "adapter": {"name": "generic", "scope": "generic", "source_commit": None, "source_hashes": {}},
            }
            result: Any = {
                "protocol_version": 1,
                "repository": "owner/repo",
                "pull_number": 7,
                "head_sha": head,
                "summary": "Fixture",
                "reviewer": "fixture",
                "status": "complete",
                "usage": None,
                "findings": [
                    {
                        "candidate_key": f"k{index}",
                        "severity": "SHOULD_FIX",
                        "category": category,
                        "path": f"src/{index}.cs",
                        "line": 3,
                        "body": "Fix this.",
                        "evidence": "Evidence.",
                        "source": source,
                    }
                    for index, (category, source) in enumerate(findings)
                ],
                "prior_dispositions": [
                    {"finding_id": identifier, "disposition": value, "rationale": "Checked."}
                    for identifier, value in dispositions
                ],
            }
            built = build_record(
                request, result, version=version, policy=policy, reviewed_at=reviewed_at, prior_ledger=ledger
            )
            commit_record(
                self.archive, "owner/repo", 7, built, expected_latest_version=None if version == 1 else version - 1
            )
            ledger = built["ledger"]
        json_path, lines = self.report(reviewers=True)
        self.assertEqual(
            [
                "RECOMMENDATION REC-001 Correctness findings=2 decision=deferred flags=none",
                "REVIEWER REC-001 security model=claude-opus-5-5 findings=2 flagged=0 addressed=1 still_present=1",
                "RECOMMENDATION REC-002 Style findings=1 decision=deferred flags=none",
                "REVIEWER REC-002 style model=claude-haiku-4-5 findings=1 flagged=0 addressed=1 still_present=0",
            ],
            lines,
        )
        report = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(1, report["record_count"], "the later re-reviews are outside the range")
        self.assertEqual(
            [
                {
                    "reviewer": "security",
                    "model": "claude-opus-5-5",
                    "findings": 2,
                    "flagged_findings": 0,
                    "addressed": 1,
                    "still_present": 1,
                }
            ],
            report["recommendations"][0]["reviewers"],
        )
        self.assertIn(
            "| Reviewer | Model | Findings | Flagged | Addressed | Still present |\n"
            "| --- | --- | --- | --- | --- | --- |\n| security | claude&#45;opus&#45;5&#45;5 | 2 | 0 | 1 | 1 |\n",
            json_path.with_suffix(".md").read_text(encoding="utf-8"),
        )

    def commit_repeats(self, *, judged_after: bool) -> None:
        """owner/repo#7 in range: v1 raises a Correctness and a Style finding; v2 and v3 each judge the Correctness
        one still present and repeat it, v2 repeating it as v2 F001 and v3 (a repeat of a repeat) as v3 F001; v3 also
        judges the Style one addressed. With `judged_after`, v4, after the range, judges the Correctness one
        addressed."""
        security = [reviewer("security", "claude-opus-5-5")]
        repeat = ("Correctness", "src/repeat.cs", "v1:F001")
        reviews: list[tuple[str, list[tuple[str, str, str | None]], list[tuple[str, str]]]] = [
            ("2026-01-10", [("Correctness", "src/a.cs", None), ("Style", "src/b.cs", None)], []),
            ("2026-01-12", [repeat], [("v1:F001", "still_present"), ("v1:F002", "still_present")]),
            ("2026-01-14", [repeat], [("v1:F001", "still_present"), ("v1:F002", "addressed")]),
        ]
        if judged_after:
            reviews.append(("2026-02-10", [], [("v1:F001", "addressed")]))
        for version, (day, findings, dispositions) in enumerate(reviews, start=1):
            head = f"{version:x}" * 40
            prior = carried_findings(pull_records(self.archive, "owner/repo", 7))
            result = validate_adapter_result(
                {
                    "protocol_version": 1,
                    "repository": "owner/repo",
                    "pull_number": 7,
                    "head_sha": head,
                    "summary": "Fixture",
                    "reviewer": "fixture",
                    "status": "complete",
                    "usage": None,
                    "findings": [
                        {
                            "candidate_key": f"k{index}",
                            "severity": "SHOULD_FIX",
                            "category": category,
                            "path": path,
                            "line": 3,
                            "body": "Fix this.",
                            "evidence": "Evidence.",
                            "source": "security",
                            **({"repeats": repeats} if repeats else {}),
                        }
                        for index, (category, path, repeats) in enumerate(findings)
                    ],
                    "prior_dispositions": [
                        {"finding_id": identifier, "disposition": value, "rationale": "Checked."}
                        for identifier, value in dispositions
                    ],
                },
                expected_repository="owner/repo",
                expected_number=7,
                expected_head_sha=head,
                prior_ids=[item["id"] for item in prior],
                prior_severities={item["id"]: item["severity"] for item in prior},
            )
            request = {
                "repository": "owner/repo",
                "pull_number": 7,
                "pull_url": "https://github.com/owner/repo/pull/7",
                "title": "Fixture",
                "base_ref": "main",
                "base_sha": "a" * 40,
                "head_sha": head,
                "mode": "initial" if version == 1 else "re-review",
                "reviewers": security,
                "adapter": {"name": "generic", "scope": "generic", "source_commit": None, "source_hashes": {}},
            }
            built = build_record(
                request,
                result,
                version=version,
                policy={"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3},
                reviewed_at=f"{day}T12:00:00+00:00",
                prior_ledger=current_ledger(self.archive, "owner/repo", 7),
            )
            commit_record(
                self.archive, "owner/repo", 7, built, expected_latest_version=None if version == 1 else version - 1
            )

    def test_a_finding_and_its_repeats_count_once_and_a_flag_on_any_of_them_links_it(self) -> None:
        self.commit_repeats(judged_after=True)
        original = self.flag("noise")  # v1 F001
        on_repeat = self.flag("noise", version=3)  # v3 F001, the repeat of a repeat
        json_path, lines = self.report(reviewers=True)
        self.assertEqual(
            [
                f"RECOMMENDATION REC-001 Correctness findings=1 decision=deferred flags={original},{on_repeat}",
                "REVIEWER REC-001 security model=claude-opus-5-5 findings=1 flagged=1 addressed=1 still_present=0",
                "RECOMMENDATION REC-002 Style findings=1 decision=deferred flags=none",
                "REVIEWER REC-002 security model=claude-opus-5-5 findings=1 flagged=0 addressed=1 still_present=0",
            ],
            lines,
        )
        report = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual((3, 2), (report["record_count"], report["finding_count"]))
        self.assertEqual({"SHOULD_FIX": 2}, report["severity_counts"])

    def test_each_record_pair_is_validated_once_a_report(self) -> None:
        # Collection, the ledgers, and the synthesis's guidance files all read the pairs, in range or not.
        self.commit_repeats(judged_after=True)
        self.commit("owner/other", 3, ["Style"])
        with (
            mock.patch.object(ri, "validate_record_pair", wraps=review_records.validate_record_pair) as pair,
            mock.patch.object(review_records, "validate_record", wraps=review_records.validate_record) as record,
        ):
            self.report()
        validated = sorted(str(call.args[0]) for call in pair.call_args_list)
        self.assertEqual(5, len(validated), "four versions of owner/repo#7, one of owner/other#3")
        self.assertEqual(sorted(set(validated)), validated)
        self.assertEqual(5, record.call_count, "no stage validates a record a second time")

    def test_a_version_one_record_and_one_with_unreviewed_files_are_both_analyzed(self) -> None:
        older = record("owner/repo", 7, ["Correctness"])
        older["schema_version"] = 1  # written before unreviewed files were recorded
        commit_record(self.archive, "owner/repo", 7, older, expected_latest_version=None)
        newer = record("owner/other", 3, ["Correctness"])
        self.assertEqual(5, newer["schema_version"])
        newer["review"]["coverage"] = {"unavailable_sources": [], "unreviewed_files": {"dist/Setup.MSI": ".msi"}}
        commit_record(self.archive, "owner/other", 3, newer, expected_latest_version=None)
        json_path, lines = self.report()
        self.assertEqual(["RECOMMENDATION REC-001 Correctness findings=2 decision=deferred flags=none"], lines)
        report = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(2, report["record_count"])

    def test_a_finding_no_later_review_judged_has_no_outcome(self) -> None:
        # v3 judged the Correctness finding still present in the review that repeated it, so no later review has.
        self.commit_repeats(judged_after=False)
        _, lines = self.report(reviewers=True)
        self.assertEqual(
            [
                "RECOMMENDATION REC-001 Correctness findings=1 decision=deferred flags=none",
                "REVIEWER REC-001 security model=claude-opus-5-5 findings=1 flagged=0 addressed=0 still_present=0",
                "RECOMMENDATION REC-002 Style findings=1 decision=deferred flags=none",
                "REVIEWER REC-002 security model=claude-opus-5-5 findings=1 flagged=0 addressed=1 still_present=0",
            ],
            lines,
        )

    def test_a_record_without_artifact_hashes_fails(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"])
        json_path = self.archive / "owner" / "repo" / "pulls" / "7" / "review.json"
        for case in ("null", "missing"):
            with self.subTest(case=case):
                stored = json.loads(json_path.read_text(encoding="utf-8"))
                if case == "null":
                    stored["artifacts"] = None
                else:
                    stored.pop("artifacts", None)
                json_path.write_text(json.dumps(stored), encoding="utf-8")
                self.assertFailed(
                    self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31"),
                    "Review record has no artifact hashes",
                )

    def test_an_invalid_record_outside_the_range_fails_the_report_naming_it(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"])
        self.commit("owner/repo", 8, ["Correctness"], reviewed_at="2025-06-01T12:00:00+00:00")
        json_path = self.archive / "owner" / "repo" / "pulls" / "8" / "review.json"
        stored_json = json_path.read_bytes()
        markdown_path = json_path.with_suffix(".md")
        stored_markdown = markdown_path.read_bytes()
        cases: dict[str, Callable[[], int]] = {
            "Markdown changed since its hash": lambda: markdown_path.write_bytes(stored_markdown + b"\nEdited.\n"),
            "an unsupported schema version": lambda: json_path.write_text(
                json.dumps({**json.loads(stored_json), "schema_version": 99}), encoding="utf-8"
            ),
        }
        for name, tamper in cases.items():
            with self.subTest(name):
                tamper()
                self.assertFailed(
                    self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31"),
                    f"Invalid review pair {json_path}: ",
                )
                json_path.write_bytes(stored_json)
                markdown_path.write_bytes(stored_markdown)
        code, out, err = self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31")
        self.assertEqual(0, code, out + err)

    def test_the_records_are_read_in_one_order_on_every_platform(self) -> None:
        # A separator sorts before a digit in a POSIX path and after it in a Windows one, so a path ordered as text
        # puts pull request 10 before 1 there, and a dash before a separator puts `app-two` first on both.
        expected = [("owner/app", 1), ("owner/app", 10), ("owner/app-two", 1), ("owner/app2", 1)]
        for repository, number in reversed(expected):
            self.commit(repository, number, ["Correctness"])
        repositories = ["owner/app2", "owner/app-two", "owner/app"]
        records = ri.collect_records(
            ri.dated_records(self.archive, repositories, ri.RecordPairs()), date(2026, 1, 1), date(2026, 1, 31)
        )
        self.assertEqual(expected, [(record["repository"], record["pull_request"]["number"]) for _, record in records])

    def test_a_record_whose_json_cannot_be_read_fails_as_an_invalid_pair_in_each_stage(self) -> None:
        # review_io.read_json raises PersistenceError for each way its file holds no JSON it reads; each stage that
        # reads a pair through it names the pair, or the pull request's history, as the skill says.
        skill = (Path(__file__).resolve().parents[1] / "SKILL.md").read_text(encoding="utf-8")
        [pair_line] = re.findall(r"`FAILED (Invalid review pair )<path>: <reason>`", skill)
        [history_line] = re.findall(r"`FAILED (Invalid review history for )<repo>#<number>: <reason>`", skill)
        self.commit("owner/repo", 7, ["Correctness"], reviewed_at="2025-06-01T12:00:00+00:00")
        self.commit("owner/repo", 7, ["Correctness"], version=2)
        earlier = self.archive / "owner" / "repo" / "pulls" / "7" / "review.json"
        records = ri.collect_records(
            ri.dated_records(self.archive, ["owner/repo"], ri.RecordPairs()), date(2026, 1, 1), date(2026, 1, 31)
        )
        unreadable = {
            "not JSON": b"{not json",
            "not UTF-8": b'{"schema_version": "\xff"}',
            "past the size limit": b" " * (4 * 1024 * 1024 + 1),
        }
        for name, content in unreadable.items():
            with self.subTest(name):
                earlier.write_bytes(content)
                self.assertFailed(
                    self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31"),
                    f"FAILED {pair_line}{earlier}: ",
                )
                # The ledgers read the history through pairs collection has not validated, as a later stage may.
                with self.assertRaises(ri.InsightError) as raised:
                    ri.read_ledgers(self.archive, records, ri.RecordPairs())
                self.assertTrue(str(raised.exception).startswith(f"{history_line}owner/repo#7: "), raised.exception)

    def test_an_invalid_earlier_review_fails_as_a_pair_and_an_unlistable_history_as_the_skill_says(self) -> None:
        # Every pair is validated before the ledgers read a pull request's history, so an invalid earlier review of
        # an analyzed pull request fails as a pair; the history line is a pull request folder that cannot be listed.
        skill = (Path(__file__).resolve().parents[1] / "SKILL.md").read_text(encoding="utf-8")
        [history] = re.findall(r"`FAILED (Invalid review history for )<repo>#<number>: <reason>`", skill)
        self.commit("owner/repo", 7, ["Correctness"], reviewed_at="2025-06-01T12:00:00+00:00")
        self.commit("owner/repo", 7, ["Correctness"], version=2)
        earlier = self.archive / "owner" / "repo" / "pulls" / "7" / "review.json"
        stored = earlier.read_bytes()
        earlier.write_text(json.dumps({**json.loads(stored), "schema_version": 99}), encoding="utf-8")
        self.assertFailed(
            self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31"), f"Invalid review pair {earlier}: "
        )
        earlier.write_bytes(stored)
        with mock.patch.object(ri, "every_version", side_effect=PermissionError("Access is denied")):
            self.assertFailed(
                self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31"),
                f"FAILED {history}owner/repo#7: Access is denied",
            )

    def test_a_review_record_missing_below_the_latest_fails_the_history_naming_it(self) -> None:
        # The ledgers read every review of a pull request; a record gone from below the latest is refused, never read
        # as a shorter history whose outcomes the report would compute from part of the chain.
        for version in (1, 2, 3):
            self.commit("owner/repo", 7, ["Correctness"], version=version)
        directory = self.archive / "owner" / "repo" / "pulls" / "7"
        (directory / "review.json").unlink()
        self.assertEqual(
            (
                1,
                f"FAILED Invalid review history for owner/repo#7: {directory} holds review version 3 but no"
                " review.json: a review record is missing\n",
                "",
            ),
            self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31"),
        )

    def test_a_value_the_json_writer_refuses_fails_the_report_naming_it(self) -> None:
        # The synthesis stage writes the report's evidence and the run's paths, which may hold what no JSON file can.
        self.commit("owner/repo", 7, ["Correctness"])
        reason = "the value holds a lone surrogate U+DC80, which UTF-8 cannot encode"
        with mock.patch.object(review_synthesis, "prepare", side_effect=json_writer.JsonWriteRefused(reason)):
            self.assertFailed(self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31"), reason)

    def test_guidance_git_cannot_read_fails_the_report_naming_git(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"])
        reason = "git could not read docs/checklist.md at 1111111 in C:/checkout: fatal: bad config line 1"
        with mock.patch.object(review_guidance, "read_guidance", side_effect=review_guidance.GuidanceError(reason)):
            self.assertFailed(self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31"), reason)

    def test_output_survives_a_console_that_cannot_encode_it(self) -> None:
        # Windows pipes default to a legacy code page; RECOMMENDATION quotes a reviewer's category as written.
        self.commit("owner/repo", 7, ["Naming → clarity ✓"])
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                str(SCRIPT_DIRECTORY / "review_insights.py"),
                "--config",
                str(self.config_path),
                "report",
                "--start",
                "2026-01-01",
                "--end",
                "2026-01-31",
            ],
            capture_output=True,
            env={
                **os.environ,
                "PYTHONIOENCODING": "cp1252",
                "CODE_REVIEW_FLAGS": str(self.flags),
                # The child makes its synthesis run in the test's own temporary directory, which goes with the test.
                **dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(self.temporary)),
            },
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stderr.decode("utf-8", "replace"))
        self.assertEqual(1, len(list(self.temporary.glob("code-review-run-*"))))
        self.assertEqual(
            [
                "RECOMMENDATION REC-001 Naming → clarity ✓ findings=1 decision=deferred flags=none",
                "REVIEWER REC-001 fixture model=unknown findings=1 flagged=0 addressed=0 still_present=0",
                'DECIDE REC-001 --category "Naming → clarity ✓" --flags "none"',
            ],
            result.stdout.decode("utf-8").splitlines()[-3:],
        )

    def test_a_flag_follows_the_review_it_names_after_a_re_review_renumbers_findings(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"])
        original = self.flag("guideline")  # F001 of the first review is Correctness
        self.commit("owner/repo", 7, ["Style"], version=2)  # F001 of the re-review is Style
        json_path, lines = self.report()
        self.assertEqual(
            [
                f"RECOMMENDATION REC-001 Correctness findings=1 decision=deferred flags={original}",
                "RECOMMENDATION REC-002 Style findings=1 decision=deferred flags=none",
            ],
            lines,
        )
        code, out, err = self.run_main(
            "decide", "--report", str(json_path), "REC-002", "--category", "Style", "--flags", "none", "accepted"
        )
        self.assertEqual((0, "DECIDED REC-002 accepted\n"), (code, out), err)
        self.assertEqual({"open"}, {flag["status"] for flag in load_store(self.flags)["flags"]})

    def test_a_flag_links_only_the_finding_of_the_review_its_hash_names(self) -> None:
        # A flag left from an archive that started again names v1 F001 by another record's hash, and one written before
        # flags named their review by hash names none: neither links the new review's F001, as the verdict reads them.
        self.commit("owner/repo", 8, ["Style"])
        self.commit("owner/repo", 7, ["Correctness"])
        other = review_records.review_hashes(pull_records(self.archive, "owner/repo", 8))[1]
        self.flag("guideline", review_sha256=other)
        self.flag("guideline", review_sha256=None)
        _, lines = self.report()
        self.assertEqual(
            [
                "RECOMMENDATION REC-001 Correctness findings=1 decision=deferred flags=none",
                "RECOMMENDATION REC-002 Style findings=1 decision=deferred flags=none",
            ],
            lines,
        )
        anchored = self.flag("guideline")
        self.assertIn(
            f"RECOMMENDATION REC-001 Correctness findings=1 decision=deferred flags={anchored}", self.report()[1]
        )

    def test_a_review_is_in_the_range_its_utc_date_is_in(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"], reviewed_at="2025-12-31T23:30:00-05:00")  # 1 January in UTC
        self.commit("owner/repo", 8, ["Style"], reviewed_at="2026-01-31T23:30:00-05:00")  # 1 February in UTC
        self.commit("owner/repo", 9, ["Naming"], reviewed_at="2026-02-01T01:00:00+02:00")  # 31 January in UTC
        _, lines = self.report()
        self.assertEqual(["Correctness", "Naming"], sorted(line.split()[2] for line in lines))

    def test_legacy_flags_without_a_review_version_are_never_linked(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"])
        self.flags.parent.mkdir(parents=True)
        self.flags.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "next_id": 2,
                    "flags": [
                        {
                            "id": "RF-000001",
                            "status": "open",
                            "created_at": "2026-01-16T00:00:00+00:00",
                            "resolved_at": None,
                            "repository": "owner/repo",
                            "pull_number": 7,
                            "finding_id": "F001",
                            "category": "guideline",
                            "body": "Observation.",
                            "resolution": None,
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        _, lines = self.report()
        self.assertEqual(["RECOMMENDATION REC-001 Correctness findings=1 decision=deferred flags=none"], lines)

    def test_explicit_repositories_get_their_own_summary_directory(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"])
        json_path, lines = self.report("--repository", "Owner/Repo")
        self.assertRegex(json_path.parent.parent.name, r"^repositories-[0-9a-f]{12}$")
        self.assertEqual(["RECOMMENDATION REC-001 Correctness findings=1 decision=deferred flags=none"], lines)
        named, _ = self.report("--repository-set", "primary")
        self.assertEqual("primary", named.parent.parent.name)

    def test_an_explicit_list_is_summarized_under_the_digest_of_its_sorted_comma_joined_identities(self) -> None:
        # The literals are the first twelve hexadecimal digits of the SHA-256 of "owner/other,owner/repo" and of
        # "owner/repo", worked out apart from the code: a change to how the digest is computed moves every earlier
        # report of the list to a new folder, so it fails here.
        self.commit("owner/repo", 7, ["Correctness"])
        for name, arguments, expected in (
            ("one repository", ["--repository", "owner/repo"], "repositories-65e817eec8cd"),
            (
                "two, in order",
                ["--repository", "owner/other", "--repository", "owner/repo"],
                "repositories-5a0e54342040",
            ),
            (
                "two, reversed",
                ["--repository", "owner/repo", "--repository", "owner/other"],
                "repositories-5a0e54342040",
            ),
        ):
            with self.subTest(name):
                json_path, _ = self.report(*arguments)
                self.assertEqual(expected, json_path.parent.parent.name)

    def test_invalid_scopes_and_dates_fail(self) -> None:
        for arguments, message in (
            (["--start", "2026-02-01", "--end", "2026-01-01"], "FAILED Start date must not be after end date"),
            (
                ["--start", "2026-01-01", "--end", "2026-01-31", "--repository-set", "missing"],
                "FAILED Unknown repository set",
            ),
        ):
            with self.subTest(message=message):
                self.assertFailed(self.run_main("report", *arguments), message)
        with self.assertRaisesRegex(ri.InsightError, "non-empty unique"):
            ri.create_report(
                archive_root=self.root,
                summary_root=self.summary,
                repository_set="primary",
                repositories=[],
                start=date(2026, 1, 1),
                end=date(2026, 1, 31),
            )

    def test_a_range_with_no_end_runs_through_the_utc_day_the_reviews_are_dated_by(self) -> None:
        # The clock reads the last UTC minutes of January 31, which a clock east of UTC calls February.
        self.commit("owner/repo", 7, ["Correctness"])
        self.services.now = lambda: datetime(2026, 1, 31, 23, 59, tzinfo=UTC)
        _, expected = self.report()
        code, out, err = self.run_main("report", "--start", "2026-01-01")
        self.assertEqual(0, code, err)
        json_path = Path(out.splitlines()[0].removeprefix("REPORT "))
        self.assertEqual("2026-01-01--2026-01-31", json_path.parent.name)
        self.assertEqual(1, len(expected))
        self.assertIn(expected[0], out.splitlines())

    def test_a_start_after_today_with_no_end_fails(self) -> None:
        self.services.now = lambda: datetime(2026, 1, 31, 12, tzinfo=UTC)
        self.assertFailed(
            self.run_main("report", "--start", "2026-02-01"), "FAILED Start date must not be after end date"
        )

    def test_a_runtime_failure_exits_1_with_failed_on_stdout(self) -> None:
        result = self.execute("report", "--start", "2026-01-01", "--end", "2026-01-31", "--repository-set", "missing")
        self.assertEqual((1, ""), (result.returncode, result.stderr))
        self.assertTrue(result.stdout.splitlines()[-1].startswith("FAILED Unknown repository set"), result.stdout)

    def test_a_malformed_date_is_a_usage_error(self) -> None:
        for start, end in (
            ("2026-13-01", "2026-01-31"),
            ("2026-01-01", "soon"),
            ("20260101", "2026-01-31"),
            ("2026-W01-4", "2026-01-31"),
        ):
            arguments = ["--start", start, "--end", end]
            with self.subTest(arguments=arguments):
                result = self.execute("report", *arguments)
                self.assertEqual((2, ""), (result.returncode, result.stdout))
                self.assertIn("usage:", result.stderr)
                self.assertIn("invalid ISO date", result.stderr)

    def test_other_usage_errors_exit_2(self) -> None:
        for arguments in ((), ("unknown",), ("report", "--end", "2026-01-31")):
            with self.subTest(arguments=arguments):
                result = self.execute(*arguments)
                self.assertEqual((2, ""), (result.returncode, result.stdout))
                self.assertIn("usage:", result.stderr)


class RecommendationNumberTests(unittest.TestCase):
    def test_the_next_number_follows_every_one_used(self) -> None:
        self.assertEqual(1, ri.next_rec_number([]))
        self.assertEqual(13, ri.next_rec_number([{"id": "REC-012"}, {"id": "REC-003"}, {"id": "other"}, {}]))

    def test_an_id_past_the_digit_limit_or_in_other_digits_is_refused_by_name(self) -> None:
        # The pattern's `\d` admits Arabic-Indic digits, which no ID this writes holds.
        for number in ("1" * 5000, chr(0x0663) * 3):
            with self.subTest(number=number[:4]), self.assertRaises(ri.InsightError) as raised:
                ri.next_rec_number([{"id": "REC-001"}, {"id": f"REC-{number}"}])
            refusal = f"a recommendation ID's number is not at most {whole_number.DIGIT_LIMIT} ASCII digits"
            self.assertEqual(refusal, str(raised.exception))


class ReportReplacedForAMomentTests(InsightFixture):
    """The report, which a command replaces under the report lock while `decide`'s check before the lock and
    `previous_period`'s read run without it, met while Windows hides its name for a moment. Holds on every platform,
    by injected absences; the fixture makes each wait zero-length, so each try is counted."""

    def test_a_decision_on_a_report_hidden_from_its_check_is_recorded_never_refused_as_missing(self) -> None:
        self.commit("owner/repo", 7, ["Style"])
        json_path, _ = self.report()
        with hidden_for_a_moment(json_path, 3) as waits:
            code, out, err = self.run_main(
                "decide", "--report", str(json_path), "REC-001", "--category", "Style", "--flags", "none", "rejected"
            )
        self.assertEqual((0, "DECIDED REC-001 rejected\n"), (code, out), err)
        self.assertEqual(3, len(waits))

    def test_a_report_hidden_from_its_read_is_loaded_after_short_waits(self) -> None:
        self.commit("owner/repo", 7, ["Style"])
        json_path, _ = self.report()
        with hidden_for_a_moment(json_path, 2) as waits:
            self.assertEqual("2026-01-01", ri.load_report(json_path)["start_date"])
        self.assertEqual(2, len(waits))


class DecideTests(InsightFixture):
    def decide(
        self, json_path: Path, recommendation: str, category: str, flags: str, *arguments: str
    ) -> tuple[int, str, str]:
        return self.run_main(
            "decide", "--report", str(json_path), recommendation, "--category", category, "--flags", flags, *arguments
        )

    def test_accepting_resolves_linked_flags_and_appends_history(self) -> None:
        self.commit("owner/repo", 7, ["Correctness", "Style"])
        correctness = self.flag("guideline")
        style = self.flag("guideline", finding="F002")
        json_path, _ = self.report()
        code, out, err = self.decide(json_path, "REC-001", "Correctness", correctness, "rejected")
        self.assertEqual((0, "DECIDED REC-001 rejected\n"), (code, out), err)
        self.assertEqual({"open"}, {flag["status"] for flag in load_store(self.flags)["flags"]})
        code, out, err = self.decide(
            json_path, "REC-001", "Correctness", correctness, "accepted", "--note", "Add a null-check rule"
        )
        self.assertEqual(0, code, err)
        self.assertEqual([f"FLAG_RESOLVED {correctness}", "DECIDED REC-001 accepted"], out.splitlines())
        flags = {flag["id"]: flag for flag in load_store(self.flags)["flags"]}
        self.assertEqual("resolved", flags[correctness]["status"])
        self.assertIn("REC-001 (Correctness)", flags[correctness]["resolution"])
        self.assertIn("Add a null-check rule", flags[correctness]["resolution"])
        self.assertEqual("open", flags[style]["status"], "only the accepted recommendation's flags are resolved")
        item = json.loads(json_path.read_text(encoding="utf-8"))["recommendations"][0]
        self.assertEqual("accepted", item["decision"])
        self.assertEqual(
            [
                {"decision": "rejected", "decided_at": DECIDED_AT.isoformat(), "note": None, "resolved_flags": []},
                {
                    "decision": "accepted",
                    "decided_at": DECIDED_AT.isoformat(),
                    "note": "Add a null-check rule",
                    "resolved_flags": [correctness],
                },
            ],
            item["decision_history"],
        )
        markdown = json_path.with_suffix(".md").read_text(encoding="utf-8")
        self.assertIn(f"accepted — Add a null&#45;check rule (resolved {correctness})", markdown)
        code, out, _ = self.decide(json_path, "REC-001", "Correctness", correctness, "accepted")
        self.assertEqual([f"FLAG_ALREADY_RESOLVED {correctness}", "DECIDED REC-001 accepted"], out.splitlines())

    def test_a_note_holding_what_its_double_quotes_do_not_keep_is_refused_and_nothing_is_decided(self) -> None:
        # SKILL.md passes the user's reason as --note "<the user's reason>", where Bash and PowerShell expand a dollar
        # sign and a backtick and end the quotes at a double quote, PowerShell at a curly one too, and Bash reads a
        # backslash as an escape before some; one that reaches the script was escaped or never expanded, so the note
        # the user gave is not the one the shell would pass in every case.
        self.commit("owner/repo", 7, ["Correctness"])
        json_path, _ = self.report()
        before = json_path.read_bytes()
        refusal = (
            "A decision note must hold no quotes, backticks, dollar signs, backslashes, the line separators U+2028 and "
            "U+2029, or control characters such as tabs and line breaks, which the shell expands or ends its double "
            "quotes at or a line cannot carry; restate the reason without them"
        )
        for character in ("$", "`", '"', "\u201c", "\u201d", "\u201e", "\\", "\t"):
            with self.subTest(character=ascii(character)):
                note = f"Costs {character}5 a run"
                self.assertFailed(
                    self.decide(json_path, "REC-001", "Correctness", "none", "rejected", "--note", note), refusal
                )
                custom = ("decide-custom", "--report", str(json_path), *self.custom_rules(json_path), "--flags", "none")
                self.assertFailed(self.run_main(*custom, "deferred", "--note", note), refusal)
                self.assertEqual(before, json_path.read_bytes(), "nothing is decided")
        code, _, err = self.decide(json_path, "REC-001", "Correctness", "none", "rejected", "--note", "It's 5 dollars")
        self.assertEqual(0, code, err)

    def test_a_subject_or_note_that_begins_with_a_dash_is_read_as_its_value(self) -> None:
        # A category or an analyzer name is whatever a record holds, and a note whatever the user said.
        self.commit("owner/repo", 7, ["-Style", covered("available", "-Roslyn", "-RS0001")])
        json_path, lines = self.report()
        self.assertIn("RECOMMENDATION REC-001 -Style findings=1 decision=deferred flags=none", lines)
        report = str(json_path)
        result = self.execute(
            "decide",
            "--report",
            report,
            "REC-001",
            "--category",
            "-Style",
            "--flags",
            "none",
            "accepted",
            "--note",
            "-x",
        )
        self.assertEqual((0, "DECIDED REC-001 accepted\n", ""), (result.returncode, result.stdout, result.stderr))
        code, out, err = self.run_main(
            "decide",
            "--report",
            report,
            "REC-003",
            "--analyzer",
            "available",
            "-Roslyn",
            "-RS0001",
            "--flags",
            "none",
            "rejected",
            "--note",
            "-y",
        )
        self.assertEqual((0, "DECIDED REC-003 rejected\n"), (code, out), err)
        items = {item["id"]: item for item in json.loads(json_path.read_text(encoding="utf-8"))["recommendations"]}
        self.assertEqual(
            [("accepted", "-x"), ("rejected", "-y")],
            [
                (entry["decision"], entry["note"])
                for key in ("REC-001", "REC-003")
                for entry in items[key]["decision_history"]
            ],
        )

    def test_regenerating_keeps_decisions_and_ids_by_category(self) -> None:
        self.commit("owner/repo", 7, ["Style"])
        json_path, _ = self.report()
        self.assertEqual(0, self.decide(json_path, "REC-001", "Style", "none", "deferred", "--note", "Revisit")[0])
        self.commit("owner/repo", 8, ["Correctness", "Correctness"])
        _, lines = self.report()
        # Correctness now ranks first, but REC-001 still names Style: an ID the user saw never moves.
        self.assertEqual(
            [
                "RECOMMENDATION REC-002 Correctness findings=2 decision=deferred flags=none",
                "RECOMMENDATION REC-001 Style findings=1 decision=deferred flags=none",
            ],
            lines,
        )
        style = json.loads(json_path.read_text(encoding="utf-8"))["recommendations"][1]
        self.assertEqual(["Revisit"], [entry["note"] for entry in style["decision_history"]])

    def test_a_report_it_cannot_stat_fails_its_regeneration_and_keeps_its_decisions(self) -> None:
        # Read as no earlier report, it would be written over with every decision and ID it held gone, once the stat
        # its write makes succeeds, as it does when another process held the report only for a moment.
        self.commit("owner/repo", 7, ["Style"])
        json_path, _ = self.report()
        self.assertEqual(0, self.decide(json_path, "REC-001", "Style", "none", "deferred", "--note", "Revisit")[0])

        def period() -> dict[str, bytes]:
            return {str(path): path.read_bytes() for path in json_path.parent.rglob("*") if path.is_file()}

        before = period()
        with unstatable(json_path, times=1):
            result = self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31")
        # The stat that fails is the one the check before the report lock makes, which refuses it as unexamined.
        self.assertFailed(result, f"{json_path} cannot be examined: Permission denied")
        self.assertEqual(before, period())

    def test_a_decision_for_another_category_is_refused(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"])
        self.flag("guideline")
        json_path, _ = self.report()
        before = json_path.read_text(encoding="utf-8")
        self.assertFailed(
            self.decide(json_path, "REC-001", "Style", "none", "accepted"),
            "REC-001 is now category 'Correctness', not category 'Style'",
        )
        self.assertEqual(before, json_path.read_text(encoding="utf-8"))
        self.assertEqual({"open"}, {flag["status"] for flag in load_store(self.flags)["flags"]})

    def test_a_flag_linked_after_the_user_saw_the_report_is_never_resolved(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"])
        shown = self.flag("guideline")
        json_path, lines = self.report()
        self.assertEqual([f"RECOMMENDATION REC-001 Correctness findings=1 decision=deferred flags={shown}"], lines)
        later = self.flag("guideline")
        _, lines = self.report()  # regenerated before the user's answer is recorded: same ID, one more flag
        self.assertEqual(
            [f"RECOMMENDATION REC-001 Correctness findings=1 decision=deferred flags={shown},{later}"], lines
        )
        before = json_path.read_text(encoding="utf-8")
        self.assertFailed(
            self.decide(json_path, "REC-001", "Correctness", shown, "accepted"),
            f"REC-001 now links flags {shown},{later}, not {shown}",
        )
        self.assertEqual(before, json_path.read_text(encoding="utf-8"))
        self.assertEqual({"open"}, {flag["status"] for flag in load_store(self.flags)["flags"]})
        code, out, err = self.decide(json_path, "REC-001", "Correctness", f"{later},{shown}", "accepted")
        self.assertEqual(0, code, err)
        self.assertEqual(
            [f"FLAG_RESOLVED {shown}", f"FLAG_RESOLVED {later}", "DECIDED REC-001 accepted"], out.splitlines()
        )

    def test_version_one_reports_are_read_and_upgraded(self) -> None:
        json_path = self.summary / "primary" / "2026-01-01--2026-01-31" / "insights.json"
        json_path.parent.mkdir(parents=True)
        json_path.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "repository_set": "primary",
                    "repositories": ["owner/repo"],
                    "start_date": "2026-01-01",
                    "end_date": "2026-01-31",
                    "record_count": 1,
                    "finding_count": 1,
                    "severity_counts": {"SHOULD_FIX": 1},
                    "category_counts": {"Style": 1},
                    "recommendations": [
                        {
                            "id": "REC-001",
                            "category": "Style",
                            "finding_count": 1,
                            "recommendation": "Review recurring Style findings.",
                            "decision": "rejected",
                        }
                    ],
                    "records": [],
                }
            ),
            encoding="utf-8",
        )
        code, out, err = self.decide(json_path, "REC-001", "Style", "none", "accepted")
        self.assertEqual((0, "DECIDED REC-001 accepted\n"), (code, out), err)
        report = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(11, report["schema_version"])
        self.assertEqual([], report["recommendations"][0]["linked_flags"])
        self.assertEqual([], report["recommendations"][0]["reviewers"])
        self.assertEqual(1, len(report["recommendations"][0]["decision_history"]))

    def test_version_three_reports_keep_their_links_and_gain_an_empty_breakdown(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"])
        flag = self.flag("guideline")
        json_path, _ = self.report()
        report = json.loads(json_path.read_text(encoding="utf-8"))
        report["schema_version"] = 3
        del report["recommendations"][0]["reviewers"]
        json_path.write_text(json.dumps(report), encoding="utf-8")
        code, out, err = self.decide(json_path, "REC-001", "Correctness", flag, "accepted")
        self.assertEqual(0, code, err)
        self.assertEqual([f"FLAG_RESOLVED {flag}", "DECIDED REC-001 accepted"], out.splitlines())
        upgraded = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(
            (11, [], "category"),
            (
                upgraded["schema_version"],
                upgraded["recommendations"][0]["reviewers"],
                upgraded["recommendations"][0]["kind"],
            ),
        )
        self.assertNotIn("| Reviewer |", json_path.with_suffix(".md").read_text(encoding="utf-8"))
        _, lines = self.report(reviewers=True)  # regenerating fills the breakdown and keeps the decision
        self.assertEqual(
            [
                "RECOMMENDATION REC-001 Correctness findings=1 decision=accepted flags=none",
                "REVIEWER REC-001 fixture model=unknown findings=1 flagged=0 addressed=0 still_present=0",
            ],
            lines,
        )

    def test_version_five_reports_have_no_outcome_counts_until_regenerated(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"])
        json_path, _ = self.report()
        report = json.loads(json_path.read_text(encoding="utf-8"))
        report["schema_version"] = 5
        for row in report["recommendations"][0]["reviewers"]:
            del row["addressed"], row["still_present"]
        json_path.write_text(json.dumps(report), encoding="utf-8")
        code, _, err = self.decide(json_path, "REC-001", "Correctness", "none", "deferred")
        self.assertEqual(0, code, err)
        upgraded = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(
            (11, None, None),
            (
                upgraded["schema_version"],
                upgraded["recommendations"][0]["reviewers"][0]["addressed"],
                upgraded["recommendations"][0]["reviewers"][0]["still_present"],
            ),
        )
        self.assertIn(
            "| fixture | unknown | 1 | 0 | - | - |\n", json_path.with_suffix(".md").read_text(encoding="utf-8")
        )

    def test_an_invalid_reviewers_breakdown_is_refused(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"])
        json_path, _ = self.report()
        report = json.loads(json_path.read_text(encoding="utf-8"))
        valid = report["recommendations"][0]["reviewers"][0]
        for broken in (
            {**valid, "findings": -1},
            {**valid, "findings": True},
            {**valid, "model": ""},
            {**valid, "addressed": -1},
            {**valid, "still_present": "1"},
            {key: value for key, value in valid.items() if key != "flagged_findings"},
        ):
            with self.subTest(row=broken):
                report["recommendations"][0]["reviewers"] = [broken]
                json_path.write_text(json.dumps(report), encoding="utf-8")
                self.assertFailed(
                    self.decide(json_path, "REC-001", "Correctness", "none", "rejected"),
                    "REC-001.reviewers must be a list of reviewer counts",
                )

    def test_links_in_version_two_reports_are_dropped_and_never_resolved(self) -> None:
        # A version 2 report linked a flag to whatever finding had its ID in the latest review: here a flag on the
        # first review's Correctness F001 was linked to the re-review's Style F001.
        self.commit("owner/repo", 7, ["Correctness"])
        self.commit("owner/repo", 7, ["Style"], version=2)
        stale = self.flag("guideline")
        json_path, _ = self.report()
        report = json.loads(json_path.read_text(encoding="utf-8"))
        report["schema_version"] = 2
        for item in report["recommendations"]:
            item["linked_flags"] = [stale] if item["category"] == "Style" else []
        json_path.write_text(json.dumps(report), encoding="utf-8")
        recommendation = next(item["id"] for item in report["recommendations"] if item["category"] == "Style")
        before = json_path.read_text(encoding="utf-8")
        self.assertFailed(
            self.decide(json_path, recommendation, "Style", stale, "accepted"),
            f"{recommendation} now links flags none, not {stale}; run report again",
        )
        self.assertEqual(before, json_path.read_text(encoding="utf-8"))
        code, out, err = self.decide(json_path, recommendation, "Style", "none", "accepted")
        self.assertEqual((0, f"DECIDED {recommendation} accepted\n"), (code, out), err)
        self.assertEqual({"open"}, {flag["status"] for flag in load_store(self.flags)["flags"]})
        upgraded = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(11, upgraded["schema_version"])
        self.assertEqual([[], []], [item["linked_flags"] for item in upgraded["recommendations"]])

    def test_failures_leave_report_and_flags_unchanged(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"])
        flag = self.flag("guideline")
        json_path, _ = self.report()
        before = json_path.read_text(encoding="utf-8")
        self.assertFailed(
            self.decide(json_path, "REC-404", "Correctness", flag, "accepted"), "FAILED Unknown recommendation: REC-404"
        )
        self.flags.unlink()
        self.assertFailed(
            self.decide(json_path, "REC-001", "Correctness", flag, "accepted"), "Linked flags are not in the flag store"
        )
        self.assertEqual(before, json_path.read_text(encoding="utf-8"))
        json_path.write_text(json.dumps({"schema_version": 9}), encoding="utf-8")
        self.assertFailed(
            self.decide(json_path, "REC-001", "Style", "none", "rejected"), "not a supported insights report"
        )
        self.assertFailed(
            self.decide(json_path.with_name("absent.json"), "REC-001", "Style", "none", "rejected"), "absent.json"
        )
        mistyped = self.root / "no such directory" / "insights.json"
        self.assertFailed(self.decide(mistyped, "REC-001", "Style", "none", "rejected"), "it is missing")
        self.assertFalse(mistyped.parent.exists(), "the report's lock is never made beside a missing report")
        folder = self.root / "folder.json"
        folder.mkdir()
        self.assertFailed(self.decide(folder, "REC-001", "Style", "none", "rejected"), "it is not a file")
        with unstatable(json_path):
            self.assertFailed(
                self.decide(json_path, "REC-001", "Style", "none", "rejected"),
                f"Cannot read insights report {json_path}: it cannot be examined: Permission denied",
            )


class MarkdownLiteralTests(InsightFixture):
    def assertLiteral(self, markdown: str) -> None:
        """No text a record or a person wrote opens markup in the report."""
        for markup in MARKUP:
            with self.subTest(markup=markup):
                self.assertNotIn(markup, markdown)

    def test_record_text_and_a_decision_note_reach_the_markdown_as_literal_text(self) -> None:
        # A reviewer's finding headline, category, analyzer tool and rule, reviewer ID, and model, and the note a person
        # decides with, are each text the script did not write.
        tool, rule, category = "[x](https://example.com)", "@user", f"Cat {UNTRUSTED}"
        shared = record(
            "owner/repo",
            7,
            [covered("available", tool, rule), category],
            reviewers=[reviewer(f"rev {UNTRUSTED}", f"model {UNTRUSTED}")],
        )
        shared["findings"][0]["title"] = f"Title {UNTRUSTED}"
        commit_record(self.archive, "owner/repo", 7, shared, expected_latest_version=None)
        json_path, lines = self.report()
        identifier = next(line.split(" ")[1] for line in lines if line.startswith("RECOMMENDATION "))
        code, out, err = self.run_main(
            "decide",
            "--report",
            str(json_path),
            identifier,
            "--category",
            category,
            "--flags",
            "none",
            "accepted",
            "--note",
            # A note holds no backslash, which decide refuses, since the shell may read it as an escape.
            f"Note {UNTRUSTED.replace(' \\', '')}",
        )
        self.assertEqual((0, f"DECIDED {identifier} accepted\n"), (code, out), err)
        # insights.json keeps the record's text: only the Markdown is literal.
        stored = next(
            item
            for item in json.loads(json_path.read_text(encoding="utf-8"))["recommendations"]
            if item["id"] == identifier
        )
        self.assertEqual(
            f"Review recurring {category} findings and decide whether guidance or reviewer rules should change.",
            stored["recommendation"],
        )
        markdown = json_path.with_suffix(".md").read_text(encoding="utf-8")
        self.assertLiteral(markdown)
        link, mention = "&#91;x&#93;&#40;https&#58;&#47;&#47;example&#46;com&#41;", "&#64;user"
        for expected in (
            f"### {identifier} — Cat {LITERAL}\n",
            f"Review recurring Cat {LITERAL} findings and decide whether guidance or reviewer rules should change.\n",
            f"| rev {LITERAL} | model {LITERAL} | 1 | 0 | 0 | 0 |\n",
            f": accepted — Note {LITERAL.replace(' &#92;', '')}\n",
            f"— available: {mention} ({link})\n",
            f"{link}, which owner/repo already has, provides {mention}, but the rule is not enforced.",
            f"- owner/repo#7 v1 F001 Title {LITERAL}\n",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, markdown)


class AnalyzerTests(InsightFixture):
    def commit_covered(self) -> None:
        stylecop = {"coverage": "available", "tool": "StyleCop.Analyzers", "rule": "SA1515"}
        self.commit(
            "owner/repo",
            7,
            [
                covered("custom-candidate", "Roslyn", "unbounded-retry-loop"),  # F001
                ("Style", "fixture", stylecop),  # F002
                # Another reviewer's spelling of the same rule: analyzer names are matched without regard to case.
                ("Style", "fixture", {"coverage": "available", "tool": "stylecop.analyzers", "rule": "sa1515"}),  # F003
                "Correctness",  # F004, no analyzer could catch it
            ],
        )
        self.commit(
            "owner/other",
            3,
            [
                covered("known", "Roslynator.Analyzers", "RCS1001"),
                covered("custom-candidate", "Roslyn", "unbounded-retry-loop"),
            ],
        )

    def test_record_values_print_on_one_line_and_decide_as_printed(self) -> None:
        # The record contract allows shell punctuation and control characters in an analyzer name and anything
        # non-blank in a category; the report screens them where it prints them, and a decision names them as printed.
        tool, rule, category = 'Tool$;"\x1bx', "R'(1)&", "Two\nlines"
        self.commit("owner/repo", 7, [covered("available", tool, rule), category])
        json_path, lines = self.report()
        self.assertEqual(
            ["RECOMMENDATION", "RECOMMENDATION", "ANALYZER", "EXAMPLE"], [line.split(" ", 1)[0] for line in lines]
        )
        shown_category = re.fullmatch(r"RECOMMENDATION (\S+) (.+) findings=1 decision=deferred flags=none", lines[1])
        shown_analyzer = re.fullmatch(r"ANALYZER (\S+) coverage=(\S+) tool=(\S+) rule=(\S+) findings=1 .*", lines[2])
        if shown_category is None or shown_analyzer is None:
            self.fail(lines)
        self.assertEqual("Two lines", shown_category[2])
        self.assertEqual(("available", "Tool?;??x", "R'(1)&"), shown_analyzer.groups()[1:])
        stored = {item["id"]: item for item in json.loads(json_path.read_text(encoding="utf-8"))["recommendations"]}
        self.assertEqual(category, stored[shown_category[1]]["category"], "the record's value is kept as it was")

        # Each block's DECIDE line names its subject as the block printed it, double-quoted, and its arguments, split
        # as a shell splits them, record the decision.
        _, printed = self.report(decide=True)
        decide_lines = [line.removeprefix("DECIDE ") for line in printed if line.startswith("DECIDE ")]
        self.assertEqual(
            [
                f'{shown_category[1]} --category "{shown_category[2]}" --flags "none"',
                '{} --analyzer "{}" "{}" "{}" --flags "none"'.format(shown_analyzer[1], *shown_analyzer.groups()[1:]),
            ],
            decide_lines[1:],
        )
        for line in decide_lines[1:]:
            arguments = shlex.split(line)
            self.assertFalse(any(review_synthesis.UNSAFE_ARGUMENT.search(value) for value in arguments), arguments)
            code, out, err = self.run_main("decide", "--report", str(json_path), *arguments, "accepted")
            self.assertEqual((0, [f"DECIDED {arguments[0]} accepted"]), (code, out.splitlines()), err)
        # The record's value names the subject too, as it did before.
        code, out, err = self.run_main(
            "decide",
            "--report",
            str(json_path),
            shown_category[1],
            "--category",
            category,
            "--flags",
            "none",
            "rejected",
        )
        self.assertEqual(0, code, err)

    def test_each_decide_line_records_the_decision_for_a_subject_that_begins_with_a_dash(self) -> None:
        # A category and an analyzer's tool and rule that begin with `-` would read as options; the command binds them.
        self.commit("owner/repo", 7, [covered("available", "-Tool", "--rule"), "-Werror"])
        flag = self.flag("-Werror", finding="F002")
        json_path, lines = self.report(decide=True)
        decide_lines = [line.removeprefix("DECIDE ") for line in lines if line.startswith("DECIDE ")]
        self.assertEqual(
            [
                f'REC-001 --category "-Werror" --flags "{flag}"',
                'REC-002 --category "Correctness" --flags "none"',
                'REC-003 --analyzer "available" "-Tool" "--rule" --flags "none"',
            ],
            decide_lines,
        )
        decisions = ("accepted", "rejected", "deferred")
        for line, decision in zip(decide_lines, decisions, strict=True):
            identifier = line.split(" ", 1)[0]
            result = self.execute("decide", "--report", str(json_path), *shlex.split(line), decision)
            self.assertEqual(
                (0, f"DECIDED {identifier} {decision}"), (result.returncode, result.stdout.splitlines()[-1])
            )
        report = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(list(decisions), [item["decision"] for item in report["recommendations"]])
        self.assertEqual("resolved", {item["id"]: item["status"] for item in load_store(self.flags)["flags"]}[flag])

    def test_record_text_holding_a_line_break_prints_one_fact_per_line_and_one_markdown_line(self) -> None:
        # A reviewer ID, a finding's source in a record without reviewers, a category, and the path of a
        # finding with no headline are record text, and a path is whatever a pull request named.
        for index, character in enumerate(LINE_BREAKS, start=1):
            forged = f"{character}FORGED"
            shared = record(
                "owner/repo",
                index,
                [covered("available", "Tool", f"R{index}"), "Correctness"],
                reviewers=[reviewer(f"rev{index}{forged} a", "model-b"), reviewer("other")],
            )
            older = record("owner/other", index, [(f"Cat{index}{forged}", f"old{index}{forged} c")])
            for finding in shared["findings"]:
                finding["source"] = f"rev{index}{forged} a + other"
            shared["findings"][0].pop("title")
            shared["findings"][0]["path"] = f"src/a{index}{forged} b.cs"
            commit_record(self.archive, "owner/repo", index, shared, expected_latest_version=None)
            commit_record(self.archive, "owner/other", index, older, expected_latest_version=None)
        code, out, err = self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31")
        self.assertEqual(0, code, err)
        lines = out.splitlines()
        markdown = Path(lines[1].removeprefix("MARKDOWN ")).read_text(encoding="utf-8").splitlines()
        for printed in (lines, markdown):
            self.assertEqual([], [line for line in printed if line.startswith("FORGED")])
        self.assertEqual(["SYNTHESIS_PROMPT", "SYNTHESIS_RESULT"], [line[:16] for line in lines if "SYNTHESIS" in line])
        # Each line and Markdown line with its recommendation's ID left out, which the order of the subjects decides.
        unnumbered = [re.sub(r" REC-\d{3}( —)?", "", line, count=1) for line in [*lines, *markdown]]
        for index, character in enumerate(LINE_BREAKS, start=1):
            with self.subTest(character=repr(character)):
                location = f"owner/repo#{index} v1 F001"
                path = f"src/a{index} FORGED b.cs:3"
                for start in (
                    f"REVIEWER rev{index} FORGED a model=model-b ",
                    f"REVIEWER old{index} FORGED c model=unknown ",
                    f"EXAMPLE {location} {path}",
                    f"| rev{index} FORGED a | {markdown_line('model-b')} |",
                    f"### Cat{index} FORGED",
                    f"- {location} {markdown_line(path)}",
                ):
                    self.assertTrue(any(line.startswith(start) for line in unnumbered), (start, unnumbered))

    def test_analyzer_findings_become_recommendations_ranked_cheapest_first(self) -> None:
        self.commit_covered()
        style_flag = self.flag("guideline", finding="F002")
        json_path, lines = self.report()
        self.assertEqual(
            [
                "RECOMMENDATION REC-001 Correctness findings=4 decision=deferred flags=none",
                f"RECOMMENDATION REC-002 Style findings=2 decision=deferred flags={style_flag}",
                "ANALYZER REC-003 coverage=available tool=StyleCop.Analyzers rule=SA1515 findings=2 "
                f"repositories=owner/repo decision=deferred flags={style_flag}",
                "EXAMPLE REC-003 owner/repo#7 v1 F002 Headline 1",
                "EXAMPLE REC-003 owner/repo#7 v1 F003 Headline 2",
                "ANALYZER REC-004 coverage=known tool=Roslynator.Analyzers rule=RCS1001 findings=1 "
                "repositories=owner/other decision=deferred flags=none",
                "EXAMPLE REC-004 owner/other#3 v1 F001 Headline 0",
                # Custom-candidate rules are one summary line, decided together; the Markdown lists each one.
                "CUSTOM_CANDIDATES rules=1 findings=2 decision=deferred flags=none",
            ],
            lines,
        )
        report = json.loads(json_path.read_text(encoding="utf-8"))
        available = report["recommendations"][2]
        self.assertEqual("analyzer", available["kind"])
        self.assertEqual(
            "StyleCop.Analyzers, which owner/repo already has, provides SA1515, but the rule is not enforced. Enable "
            "it or raise its severity in the analyzer's configuration so the build reports it instead of a reviewer.",
            available["recommendation"],
        )
        self.assertEqual(
            {
                "repository": "owner/repo",
                "pull_number": 7,
                "review_version": 1,
                "finding_id": "F002",
                "path": "src/1.cs",
                "line": 3,
                "title": "Headline 1",
            },
            available["evidence"][0],
        )
        self.assertEqual(
            [
                {
                    "reviewer": "fixture",
                    "model": "unknown",
                    "findings": 2,
                    "flagged_findings": 1,
                    "addressed": 0,
                    "still_present": 0,
                }
            ],
            available["reviewers"],
        )
        self.assertIn("owner/other and owner/repo", report["recommendations"][4]["recommendation"])
        self.assertIn("Consider writing a custom Roslyn rule", report["recommendations"][4]["recommendation"])
        self.assertIn("after checking its license, cost, and telemetry", report["recommendations"][3]["recommendation"])
        markdown = json_path.with_suffix(".md").read_text(encoding="utf-8")
        self.assertLess(markdown.index("### REC-002 — Style"), markdown.index("## Analyzer opportunities"))
        self.assertIn(
            "### REC-003 — available: SA1515 (StyleCop&#46;Analyzers)\n\nFinding count: 2\nRepositories: owner/repo\n",
            markdown,
        )
        self.assertIn("Findings:\n\n- owner/repo#7 v1 F002 Headline 1\n- owner/repo#7 v1 F003 Headline 2\n", markdown)
        self.assertLess(markdown.index("REC-003 — available"), markdown.index("REC-004 — known"))
        self.assertLess(markdown.index("REC-004 — known"), markdown.index("REC-005 — custom-candidate"))

    def test_custom_candidates_are_decided_together_and_resolve_the_union_of_their_flags(self) -> None:
        self.commit_covered()
        self.commit("owner/repo", 9, [covered("custom-candidate", "Roslyn", "missing-cancellation")])
        first = self.flag("rule", finding="F001")
        second = self.flag("rule", pull=9, finding="F001")
        json_path, lines = self.report(decide=True)
        self.assertIn(f"CUSTOM_CANDIDATES rules=2 findings=3 decision=deferred flags={first},{second}", lines)
        rules = [item["id"] for item in ri.custom_candidates(json.loads(json_path.read_text(encoding="utf-8")))]
        self.assertEqual(2, len(rules))
        shown = ",".join(sorted(rules))
        self.assertEqual(f'DECIDE_CUSTOM --rules "{shown}" --flags "{first},{second}"', lines[-1])
        self.assertFailed(
            self.run_main("decide-custom", "--report", str(json_path), "--rules", shown, "--flags", first, "accepted"),
            f"now link flags {first},{second}, not {first}",
        )
        printed = shlex.split(lines[-1].removeprefix("DECIDE_CUSTOM "))
        code, out, err = self.run_main(
            "decide-custom", "--report", str(json_path), *printed, "accepted", "--note", "Batch"
        )
        self.assertEqual(
            (
                0,
                [f"FLAG_RESOLVED {first}", f"FLAG_RESOLVED {second}", "DECIDED custom-candidates rules=2 accepted"],
                "",
            ),
            (code, out.splitlines(), err),
        )
        report = json.loads(json_path.read_text(encoding="utf-8"))
        custom = [item for item in report["recommendations"] if item.get("coverage") == "custom-candidate"]
        self.assertEqual(
            [("accepted", "Batch", [first]), ("accepted", "Batch", [second])],
            [
                (item["decision"], item["decision_history"][-1]["note"], item["decision_history"][-1]["resolved_flags"])
                for item in custom
            ],
        )
        others = [item for item in report["recommendations"] if item.get("coverage") != "custom-candidate"]
        self.assertTrue(all(item["decision"] == "deferred" for item in others), "only custom-candidates are decided")
        self.assertEqual("resolved", {flag["id"]: flag["status"] for flag in load_store(self.flags)["flags"]}[first])

    def test_custom_candidates_a_regenerated_report_added_are_refused_and_nothing_is_decided(self) -> None:
        self.commit_covered()
        first = self.flag("rule", finding="F001")
        json_path, lines = self.report(decide=True)
        printed = shlex.split(lines[-1].removeprefix("DECIDE_CUSTOM "))
        shown = printed[printed.index("--rules") + 1]
        # A rule the user was never asked about, linked to no flag, so the union of flags is still the one shown.
        self.commit("owner/repo", 9, [covered("custom-candidate", "Roslyn", "missing-cancellation")])
        json_path, lines = self.report(decide=True)
        before = json_path.read_bytes()
        current = ",".join(
            sorted(item["id"] for item in ri.custom_candidates(json.loads(json_path.read_text(encoding="utf-8"))))
        )
        self.assertEqual(f'DECIDE_CUSTOM --rules "{current}" --flags "{first}"', lines[-1])
        self.assertFailed(
            self.run_main("decide-custom", "--report", str(json_path), *printed, "accepted"),
            f"The custom-candidate recommendations are now {current}, not {shown}; run report again and confirm the "
            "decision with the user",
        )
        self.assertEqual(before, json_path.read_bytes(), "nothing is decided")
        self.assertEqual("open", {flag["id"]: flag["status"] for flag in load_store(self.flags)["flags"]}[first])
        for rules, named in (("", "none"), (f"REC-999,{current}", f"{current},REC-999")):
            with self.subTest(rules=rules):
                self.assertFailed(
                    self.run_main(
                        "decide-custom", "--report", str(json_path), "--rules", rules, "--flags", first, "accepted"
                    ),
                    f"The custom-candidate recommendations are now {current}, not {named}; run report again and "
                    "confirm the decision with the user",
                )
        # A command without the rules, as one written before they were printed, is refused before the report is read.
        err = io.StringIO()
        arguments = ["--config", str(self.config_path), "decide-custom", "--report", str(json_path), "--flags", first]
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as exited:
            ri.main([*arguments, "accepted"], services=self.services)
        self.assertEqual(2, exited.exception.code)
        self.assertIn("the following arguments are required: --rules", err.getvalue())
        self.assertEqual(before, json_path.read_bytes(), "nothing is decided")

    def test_analyzer_decisions_name_the_rule_and_survive_regeneration(self) -> None:
        self.commit_covered()
        style_flag = self.flag("guideline", finding="F002")
        json_path, _ = self.report()

        def decide(*subject: str, flags: str = style_flag, decision: str = "accepted") -> tuple[int, str, str]:
            return self.run_main("decide", "--report", str(json_path), "REC-003", *subject, "--flags", flags, decision)

        before = json_path.read_text(encoding="utf-8")
        self.assertFailed(
            decide("--category", "Style"),
            "REC-003 is now analyzer 'available StyleCop.Analyzers SA1515', not category 'Style'",
        )
        self.assertFailed(
            decide("--analyzer", "known", "StyleCop.Analyzers", "SA1515"),
            "not analyzer 'known StyleCop.Analyzers SA1515'",
        )
        self.assertEqual(before, json_path.read_text(encoding="utf-8"))
        code, out, err = decide("--analyzer", "available", "stylecop.analyzers", "sa1515")
        self.assertEqual(0, code, err)
        self.assertEqual([f"FLAG_RESOLVED {style_flag}", "DECIDED REC-003 accepted"], out.splitlines())
        flag = next(item for item in load_store(self.flags)["flags"] if item["id"] == style_flag)
        self.assertIn("REC-003 (available StyleCop.Analyzers SA1515)", flag["resolution"])
        # The finding is also in its category's recommendation, whose acceptance finds the flag already resolved.
        code, out, err = self.run_main(
            "decide", "--report", str(json_path), "REC-002", "--category", "Style", "--flags", style_flag, "accepted"
        )
        self.assertEqual(
            (0, [f"FLAG_ALREADY_RESOLVED {style_flag}", "DECIDED REC-002 accepted"]), (code, out.splitlines()), err
        )
        self.commit(
            "owner/repo",
            8,
            [
                covered("available", "Microsoft.CodeAnalysis.NetAnalyzers", "CA2000"),
                covered("available", "STYLECOP.ANALYZERS", "SA1515"),
            ],
        )
        _, lines = self.report()
        self.assertIn(
            "ANALYZER REC-003 coverage=available tool=StyleCop.Analyzers rule=SA1515 findings=3 "
            "repositories=owner/repo decision=accepted flags=none",
            lines,
        )
        self.assertIn(
            "ANALYZER REC-006 coverage=available tool=Microsoft.CodeAnalysis.NetAnalyzers rule=CA2000 "
            "findings=1 repositories=owner/repo decision=deferred flags=none",
            lines,
        )
        recommendations = json.loads(json_path.read_text(encoding="utf-8"))["recommendations"]
        history = next(item for item in recommendations if item["id"] == "REC-003")["decision_history"]
        self.assertEqual(["accepted"], [entry["decision"] for entry in history])
        with self.assertRaisesRegex(ri.InsightError, "exactly one subject"):
            ri.decide(
                json_path, "REC-003", "Style", [], "rejected", analyzer=("available", "x", "y"), services=self.services
            )

    def test_a_report_with_a_malformed_analyzer_recommendation_is_refused(self) -> None:
        self.commit_covered()
        json_path, _ = self.report()
        original = json.loads(json_path.read_text(encoding="utf-8"))
        cases: tuple[tuple[Callable[[dict[str, Any]], object], str], ...] = (
            (lambda item: item.update(tool="Style Cop"), "REC-003 has an invalid analyzer subject"),
            (lambda item: item.update(repositories=[]), "REC-003 has an invalid analyzer subject"),
            (lambda item: item["evidence"][0].pop("title"), "REC-003.evidence must be a list of findings"),
            (lambda item: item.update(kind="rule"), "REC-003 has an invalid kind"),
            (lambda item: item.pop("tools"), TOOLS_REFUSED),
            (lambda item: item.update(tools=[]), TOOLS_REFUSED),
            (lambda item: item.update(tools={}), TOOLS_REFUSED),
            (lambda item: item["tools"][0].update(coverage="enforced"), TOOLS_REFUSED),
            (lambda item: item["tools"][0].update(tool="Style Cop"), TOOLS_REFUSED),
            (lambda item: item["tools"][0].update(findings=True), TOOLS_REFUSED),
            (lambda item: item["tools"][0].update(findings=0), TOOLS_REFUSED),
            (lambda item: item["tools"][0].update(findings=3), TOOLS_REFUSED),  # more findings than it covers
            (lambda item: item["tools"][0].update(extra=1), TOOLS_REFUSED),
            # One coverage and tool counted twice, as two spellings of one tool.
            (
                lambda item: item.update(
                    tools=[
                        {"coverage": "available", "tool": "StyleCop.Analyzers", "findings": 1},
                        {"coverage": "available", "tool": "stylecop.analyzers", "findings": 1},
                    ]
                ),
                TOOLS_REFUSED,
            ),
            # Rows that count every finding but not under the tool or coverage the recommendation is shown under.
            (lambda item: item.update(tool="Other.Analyzers"), TOOLS_REFUSED),
            (lambda item: item.update(coverage="known"), TOOLS_REFUSED),
        )
        for case, (change, message) in enumerate(cases):
            with self.subTest(case=case):
                tampered = json.loads(json.dumps(original))
                change(tampered["recommendations"][2])
                json_path.write_text(json.dumps(tampered), encoding="utf-8")
                with self.assertRaisesRegex(ri.InsightError, message):
                    ri.load_report(json_path)

    def test_one_rule_under_several_tools_is_one_recommendation_with_its_tools_counted(self) -> None:
        code_style = "Microsoft.CodeAnalysis.CSharp.CodeStyle"
        self.commit(
            "owner/repo",
            7,
            [
                covered("known", "Roslyn", "ide0005"),  # F001: the rule under another tool, in another case
                covered("available", code_style, "IDE0005"),  # F002
                covered("available", code_style.lower(), "IDE0005"),  # F003: the same tool, in another case
            ],
        )
        self.commit("owner/other", 3, [covered("known", "Roslyn", "IDE0005")])
        json_path, lines = self.report()
        self.assertEqual(
            [
                "RECOMMENDATION REC-001 Correctness findings=4 decision=deferred flags=none",
                # The cheapest coverage any finding gave, under the tool most of those findings named; the rule in
                # its first spelling in review order.
                f"ANALYZER REC-002 coverage=available tool={code_style} rule=IDE0005 findings=4 "
                "repositories=owner/other,owner/repo decision=deferred flags=none",
                f"ANALYZER_TOOL REC-002 coverage=available tool={code_style} findings=2",
                "ANALYZER_TOOL REC-002 coverage=known tool=Roslyn findings=2",
                "EXAMPLE REC-002 owner/other#3 v1 F001 Headline 0",
                "EXAMPLE REC-002 owner/repo#7 v1 F001 Headline 0",
                "EXAMPLE REC-002 owner/repo#7 v1 F002 Headline 1",
            ],
            lines,
        )
        report = json.loads(json_path.read_text(encoding="utf-8"))
        analyzer = report["recommendations"][1]
        self.assertEqual(
            [
                {"coverage": "available", "tool": code_style, "findings": 2},
                {"coverage": "known", "tool": "Roslyn", "findings": 2},
            ],
            analyzer["tools"],
        )
        self.assertEqual(4, len(analyzer["evidence"]))
        markdown = json_path.with_suffix(".md").read_text(encoding="utf-8")
        literal_style = code_style.replace(".", "&#46;")
        self.assertIn(f"Tools: {literal_style} (available, 2); Roslyn (known, 2)\n", markdown)
        self.assertEqual(1, markdown.count("— available: IDE0005"), "the rule has one section")

    def test_a_rule_given_under_one_tool_prints_no_tool_lines(self) -> None:
        self.commit("owner/repo", 7, [covered("known", "Roslyn", "IDE0005"), covered("known", "roslyn", "ide0005")])
        json_path, lines = self.report()
        self.assertFalse([line for line in lines if line.startswith("ANALYZER_TOOL")], lines)
        tools = json.loads(json_path.read_text(encoding="utf-8"))["recommendations"][1]["tools"]
        self.assertEqual([{"coverage": "known", "tool": "Roslyn", "findings": 2}], tools)
        self.assertIn("Tools: Roslyn (known, 2)\n", json_path.with_suffix(".md").read_text(encoding="utf-8"))

    def test_the_headline_tool_is_the_first_in_review_order_when_tools_tie(self) -> None:
        self.commit("owner/repo", 7, [covered("known", "SonarAnalyzer.CSharp", "S1481")])
        self.commit("owner/repo", 8, [covered("known", "Roslyn", "S1481")])
        _, lines = self.report()
        self.assertEqual(
            [
                "ANALYZER REC-002 coverage=known tool=SonarAnalyzer.CSharp rule=S1481 findings=2 "
                "repositories=owner/repo decision=deferred flags=none",
                # Rows of one coverage, most findings first, then by tool.
                "ANALYZER_TOOL REC-002 coverage=known tool=Roslyn findings=1",
                "ANALYZER_TOOL REC-002 coverage=known tool=SonarAnalyzer.CSharp findings=1",
            ],
            [line for line in lines if line.startswith("ANALYZER")],
        )

    def test_custom_candidates_stay_apart_by_tool_and_from_a_rule_id_of_the_same_name(self) -> None:
        # A custom-candidate's rule is a pattern a reviewer named, not a rule ID: the same name under two tools is two
        # proposals, and a rule ID spelled the same is another subject.
        self.commit(
            "owner/repo",
            7,
            [
                covered("custom-candidate", "Roslyn", "unbounded-retry-loop"),
                covered("custom-candidate", "ruff", "unbounded-retry-loop"),
                covered("known", "Example.Analyzers", "unbounded-retry-loop"),
            ],
        )
        json_path, lines = self.report()
        self.assertIn("CUSTOM_CANDIDATES rules=2 findings=2 decision=deferred flags=none", lines)
        report = json.loads(json_path.read_text(encoding="utf-8"))
        analyzers = [item for item in report["recommendations"] if item["kind"] == "analyzer"]
        self.assertEqual(
            [("known", "Example.Analyzers"), ("custom-candidate", "Roslyn"), ("custom-candidate", "ruff")],
            [(item["coverage"], item["tool"]) for item in analyzers],
        )

    def earlier_rule_report(self, roslyn: str, code_style: str) -> Path:
        """A version-9 report of one rule as two recommendations, under two tools, decided `roslyn` (REC-002, the
        earlier decision) and `code_style` (REC-004), as a report written before rules were grouped holds them."""
        style = "Microsoft.CodeAnalysis.CSharp.CodeStyle"
        self.commit("owner/repo", 7, [covered("known", "Roslyn", "IDE0005"), covered("available", style, "IDE0005")])
        json_path, _ = self.report()
        report = json.loads(json_path.read_text(encoding="utf-8"))
        merged = report["recommendations"][1]
        del merged["tools"]

        def entry(decision: str, day: int) -> dict[str, Any]:
            return {
                "decision": decision,
                "decided_at": f"2026-02-0{day}T00:00:00+00:00",
                "note": None,
                "resolved_flags": [],
            }

        rows = {
            "REC-002": ("known", "Roslyn", roslyn, 1),
            "REC-004": ("available", style, code_style, 2),
        }
        report["recommendations"][1:] = [
            {
                **merged,
                "id": identifier,
                "coverage": coverage,
                "tool": tool,
                "rule": "IDE0005",
                "finding_count": 1,
                "decision": decision,
                "decision_history": [entry(decision, day)],
                "evidence": merged["evidence"][day - 1 : day],
            }
            for identifier, (coverage, tool, decision, day) in rows.items()
        ]
        json_path.write_text(
            json.dumps({**report, "schema_version": 9, "next_recommendation_number": 5}), encoding="utf-8"
        )
        return json_path

    def test_earlier_decisions_on_one_rule_under_several_tools_carry_to_its_one_subject(self) -> None:
        json_path = self.earlier_rule_report("accepted", "accepted")
        upgraded = ri.load_report(json_path)
        # Read before it is regenerated, each keeps its own subject, counted under its own tool.
        self.assertEqual(
            [
                [{"coverage": "known", "tool": "Roslyn", "findings": 1}],
                [{"coverage": "available", "tool": "Microsoft.CodeAnalysis.CSharp.CodeStyle", "findings": 1}],
            ],
            [item["tools"] for item in upgraded["recommendations"][1:]],
        )
        _, lines = self.report()
        # One subject, under the lowest ID, keeping the decision both had and every entry of their histories.
        self.assertEqual(
            "ANALYZER REC-002 coverage=available tool=Microsoft.CodeAnalysis.CSharp.CodeStyle rule=IDE0005 "
            "findings=2 repositories=owner/repo decision=accepted flags=none",
            lines[1],
        )
        report = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(["REC-001", "REC-002"], [item["id"] for item in report["recommendations"]])
        self.assertEqual(
            [("accepted", "2026-02-01T00:00:00+00:00"), ("accepted", "2026-02-02T00:00:00+00:00")],
            [(entry["decision"], entry["decided_at"]) for entry in report["recommendations"][1]["decision_history"]],
        )
        # REC-004 is never given again.
        self.assertEqual(5, report["next_recommendation_number"])

    def test_differing_earlier_decisions_on_one_rule_leave_it_deferred_with_both_in_its_history(self) -> None:
        json_path = self.earlier_rule_report("rejected", "accepted")
        _, lines = self.report()
        self.assertIn("decision=deferred", lines[1])
        report = json.loads(json_path.read_text(encoding="utf-8"))
        merged = report["recommendations"][1]
        self.assertEqual(
            ("REC-002", ["rejected", "accepted"]),
            (merged["id"], [entry["decision"] for entry in merged["decision_history"]]),
        )
        self.assertFailed(
            self.run_main(
                "decide",
                "--report",
                str(json_path),
                "REC-004",
                "--analyzer",
                "available",
                "Microsoft.CodeAnalysis.CSharp.CodeStyle",
                "IDE0005",
                "--flags",
                "none",
                "accepted",
            ),
            "Unknown recommendation: REC-004",
        )

    def test_tools_and_rules_group_as_nuget_and_the_compiler_compare_them(self) -> None:
        # A long s and the Kelvin sign spell other packages, and the compiler lowers a dotted capital I to an i.
        other, kelvin = "\u017ftylecop.analyzers", "\u212aestrel.Analyzers"
        self.commit(
            "owner/repo",
            7,
            [
                covered("available", "StyleCop.Analyzers", "IDE0005"),
                covered("available", other, "\u0130DE0005"),
                covered("available", "stylecop.analyzers", "ide0005"),
                covered("custom-candidate", "Kestrel.Analyzers", "unbounded-retry-loop"),
                covered("custom-candidate", kelvin, "unbounded-retry-loop"),
            ],
        )
        json_path, lines = self.report()
        items = [
            item
            for item in json.loads(json_path.read_text(encoding="utf-8"))["recommendations"]
            if item["kind"] == "analyzer"
        ]
        self.assertEqual(
            [
                (
                    "IDE0005",
                    [
                        {"coverage": "available", "tool": "StyleCop.Analyzers", "findings": 2},
                        {"coverage": "available", "tool": other, "findings": 1},
                    ],
                ),
                (
                    "unbounded-retry-loop",
                    [{"coverage": "custom-candidate", "tool": "Kestrel.Analyzers", "findings": 1}],
                ),
                ("unbounded-retry-loop", [{"coverage": "custom-candidate", "tool": kelvin, "findings": 1}]),
            ],
            [(item["rule"], item["tools"]) for item in items],
            lines,
        )

        def decide(tool: str, rule: str) -> tuple[int, str, str]:
            subject = ("--analyzer", "available", tool, rule)
            return self.run_main(
                "decide", "--report", str(json_path), items[0]["id"], *subject, "--flags", "none", "accepted"
            )

        self.assertEqual(1, decide(other, "IDE0005")[0], "another package's name is not the one the line printed")
        code, _, err = decide("STYLECOP.analyzers", "\u0130DE0005")
        self.assertEqual(0, code, err)

    def test_a_fold_keeps_the_lowest_rec_number_before_an_id_of_another_form(self) -> None:
        def item(identifier: str, tool: str) -> dict[str, Any]:
            return {
                "id": identifier,
                "kind": "analyzer",
                "coverage": "known",
                "tool": tool,
                "rule": "IDE0005",
                "decision": "deferred",
                "decision_history": [],
            }

        for order in (
            (item("legacy", "Roslyn"), item("REC-007", "Other")),
            (item("REC-007", "Other"), item("legacy", "Roslyn")),
        ):
            with self.subTest(first=order[0]["id"]):
                self.assertEqual("REC-007", ri.carried(order)[("analyzer", "rule", "ide0005")]["id"])

    def test_a_decision_names_the_rule_as_its_line_printed_it(self) -> None:
        # The subject is the rule, but a decision still names the coverage, tool, and rule the user was shown, so a
        # regeneration that moved the headline tool asks for the report again.
        self.commit("owner/repo", 7, [covered("known", "Roslyn", "IDE0005")])
        json_path, _ = self.report()

        def decide(coverage: str, tool: str) -> tuple[int, str, str]:
            return self.run_main(
                "decide",
                "--report",
                str(json_path),
                "REC-002",
                "--analyzer",
                coverage,
                tool,
                "IDE0005",
                "--flags",
                "none",
                "rejected",
            )

        style = "Microsoft.CodeAnalysis.CSharp.CodeStyle"
        self.commit("owner/repo", 8, [covered("available", style, "IDE0005")])
        self.report()
        self.assertFailed(
            decide("known", "Roslyn"),
            f"REC-002 is now analyzer 'available {style} IDE0005', not analyzer 'known Roslyn IDE0005'",
        )
        code, out, err = decide("available", style.upper())
        self.assertEqual((0, ["DECIDED REC-002 rejected"]), (code, out.splitlines()), err)

    def test_evidence_of_a_kind_the_example_lines_cannot_read_is_refused(self) -> None:
        self.commit_covered()
        json_path, _ = self.report()
        original = json.loads(json_path.read_text(encoding="utf-8"))
        for field, value in (
            ("repository", None),
            ("finding_id", 1),
            ("path", None),
            ("pull_number", "7"),
            ("review_version", 0),
            ("line", None),
            ("line", 0),
            ("line", True),
            ("title", 3),
        ):
            tampered = json.loads(json.dumps(original))
            tampered["recommendations"][2]["evidence"][0][field] = value
            json_path.write_text(json.dumps(tampered), encoding="utf-8")
            with self.assertRaisesRegex(ri.InsightError, "^REC-003.evidence must be a list of findings$"):
                ri.load_report(json_path)
        tampered = json.loads(json.dumps(original))
        entry = tampered["recommendations"][2]["evidence"][0]
        entry.update(title=None, line=1, pull_number=1, review_version=1)
        json_path.write_text(json.dumps(tampered), encoding="utf-8")
        loaded = ri.load_report(json_path)["recommendations"][2]["evidence"][0]
        self.assertEqual(f"{entry['path']}:1", ri._example(loaded).rsplit(" ", 1)[-1])

    def test_a_report_missing_a_field_a_command_reads_fails_naming_it(self) -> None:
        # Each field render, the report's own lines, and the synthesis input read, removed or of another kind: every
        # command that loads the report ends with a FAILED line naming it, where it raised a KeyError before.
        self.commit_covered()
        json_path, _ = self.report()
        original = json.loads(json_path.read_text(encoding="utf-8"))
        change: Callable[[dict[str, Any]], object]
        for change, message in (
            (lambda report: report.pop("repository_set"), "repository_set is missing or not of its kind"),
            (lambda report: report.update(repository_set=""), "repository_set is missing or not of its kind"),
            (lambda report: report.update(repository_set=5), "repository_set is missing or not of its kind"),
            (lambda report: report.update(repositories="owner/repo"), "repositories is missing or not of its kind"),
            (lambda report: report.pop("start_date"), "start_date is missing or not of its kind"),
            (lambda report: report.update(end_date="2026-13-01"), "end_date is missing or not of its kind"),
            (lambda report: report.update(record_count=-1), "record_count is missing or not of its kind"),
            (lambda report: report.update(finding_count=True), "finding_count is missing or not of its kind"),
            (lambda report: report.pop("severity_counts"), "severity_counts is missing or not of its kind"),
            (lambda report: report.update(category_counts={"Style": "1"}), "category_counts is missing or not"),
            (lambda report: report["records"][0].pop("path"), r"records\[0\] must name a record's path"),
            (lambda report: report["records"][0].update(payload_sha256="x"), r"records\[0\] must name"),
            (lambda report: report["recommendations"][0].pop("finding_count"), "REC-001.finding_count must be"),
            (lambda report: report["recommendations"][2].update(finding_count=-1), "REC-003.finding_count must be"),
            (lambda report: report["recommendations"][0].pop("recommendation"), "REC-001.recommendation must be"),
        ):
            tampered = json.loads(json.dumps(original))
            change(tampered)
            json_path.write_text(json.dumps(tampered), encoding="utf-8")
            with self.subTest(message=message):
                with self.assertRaisesRegex(ri.InsightError, message) as raised:
                    ri.load_report(json_path)
                if not message.startswith("REC-"):
                    self.assertTrue(str(raised.exception).startswith(f"{json_path}."), raised.exception)
                code, out, err = self.run_main(
                    "decide",
                    "--report",
                    str(json_path),
                    "REC-001",
                    "--category",
                    "Style",
                    "--flags",
                    "none",
                    "accepted",
                )
                self.assertEqual((1, ""), (code, err))
                self.assertRegex(out.splitlines()[-1], f"^FAILED .*{message}")
        # A count of zero is a count: a range with no records, or a category that no longer has a finding.
        zero = json.loads(json.dumps(original))
        zero.update(record_count=0, finding_count=0, category_counts={"Style": 0}, severity_counts={"MUST_FIX": 0})
        zero["recommendations"][0]["finding_count"] = 0
        json_path.write_text(json.dumps(zero), encoding="utf-8")
        self.assertEqual(0, ri.load_report(json_path)["category_counts"]["Style"])

    def test_custom_candidates_decided_apart_print_a_mixed_decision(self) -> None:
        self.commit_covered()
        self.commit("owner/repo", 9, [covered("custom-candidate", "Roslyn", "missing-cancellation")])
        json_path, lines = self.report()
        self.assertIn("CUSTOM_CANDIDATES rules=2 findings=3 decision=deferred flags=none", lines)
        identifier = next(
            item["id"]
            for item in json.loads(json_path.read_text(encoding="utf-8"))["recommendations"]
            if item.get("rule") == "missing-cancellation"
        )
        code, _, err = self.run_main(
            "decide",
            "--report",
            str(json_path),
            identifier,
            "--analyzer",
            "custom-candidate",
            "Roslyn",
            "missing-cancellation",
            "--flags",
            "none",
            "rejected",
        )
        self.assertEqual(0, code, err)
        _, lines = self.report()
        self.assertIn("CUSTOM_CANDIDATES rules=2 findings=3 decision=mixed flags=none", lines)


class RecordingTests(InsightFixture):
    """How a report is written: the order of a decision and its flags, the report's lock, its IDs, and its size."""

    def decide(self, json_path: Path, identifier: str, category: str, flags: str) -> tuple[int, str, str]:
        return self.run_main(
            "decide", "--report", str(json_path), identifier, "--category", category, "--flags", flags, "accepted"
        )

    @contextlib.contextmanager
    def competing_resolution(self, flag_id: str) -> Iterator[list[dict[str, Any]]]:
        resolve = resolve_flag
        winners: list[dict[str, Any]] = []

        def before_resolve(path: Path, identifier: str, resolution: str) -> dict[str, Any]:
            if identifier == flag_id:
                winners.append(resolve(path, identifier, "Resolved elsewhere"))
            return resolve(path, identifier, resolution)

        with mock.patch.object(ri, "resolve_flag", before_resolve):
            yield winners

    def test_a_competing_resolution_is_reported_without_claiming_it_in_the_decision_history(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"])
        first, second = self.flag("guideline"), self.flag("noise")
        json_path, _ = self.report()
        with self.competing_resolution(first) as winners:
            code, out, err = self.decide(json_path, "REC-001", "Correctness", f"{first},{second}")
        self.assertEqual(
            (0, [f"FLAG_RESOLVED {second}", f"FLAG_ALREADY_RESOLVED {first}", "DECIDED REC-001 accepted"]),
            (code, out.splitlines()),
            err,
        )
        self.assertEqual(winners[0], next(flag for flag in load_store(self.flags)["flags"] if flag["id"] == first))
        item = ri.load_report(json_path)["recommendations"][0]
        self.assertEqual("accepted", item["decision"])
        self.assertEqual([[second]], [entry["resolved_flags"] for entry in item["decision_history"]])
        self.assertIn(f"accepted (resolved {second})", json_path.with_suffix(".md").read_text(encoding="utf-8"))

    def test_custom_decisions_do_not_claim_a_competing_resolution_in_any_history(self) -> None:
        self.commit(
            "owner/repo",
            7,
            [covered("custom-candidate", "Roslyn", "first-rule"), covered("custom-candidate", "Roslyn", "second-rule")],
        )
        first, second = self.flag("guideline"), self.flag("noise", finding="F002")
        json_path, _ = self.report()
        with self.competing_resolution(first) as winners:
            code, out, err = self.run_main(
                "decide-custom",
                "--report",
                str(json_path),
                *self.custom_rules(json_path),
                "--flags",
                f"{first},{second}",
                "accepted",
            )
        self.assertEqual(
            (
                0,
                [
                    f"FLAG_RESOLVED {second}",
                    f"FLAG_ALREADY_RESOLVED {first}",
                    "DECIDED custom-candidates rules=2 accepted",
                ],
            ),
            (code, out.splitlines()),
            err,
        )
        self.assertEqual(winners[0], next(flag for flag in load_store(self.flags)["flags"] if flag["id"] == first))
        items = [
            item for item in ri.load_report(json_path)["recommendations"] if item.get("coverage") == "custom-candidate"
        ]
        self.assertEqual([[], [second]], [item["decision_history"][-1]["resolved_flags"] for item in items])
        self.assertTrue(all(item["decision"] == "accepted" for item in items))

    def test_a_genuine_store_failure_after_a_competing_resolution_still_fails(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"])
        first, second = self.flag("guideline"), self.flag("noise")
        json_path, _ = self.report()
        resolve = resolve_flag
        winners: list[dict[str, Any]] = []

        def before_resolve(path: Path, flag_id: str, resolution: str) -> dict[str, Any]:
            if flag_id == second:
                raise FlagError(f"Flag is already resolved: {second}")
            winners.append(resolve(path, flag_id, "Resolved elsewhere"))
            return resolve(path, flag_id, resolution)

        with mock.patch.object(ri, "resolve_flag", before_resolve):
            result = self.decide(json_path, "REC-001", "Correctness", f"{first},{second}")
        self.assertFailed(result, f"but flags {second} could not be resolved: Flag is already resolved: {second}")
        self.assertNotIn(f"but flags {first}", result[1])
        self.assertEqual(winners[0], next(flag for flag in load_store(self.flags)["flags"] if flag["id"] == first))
        item = ri.load_report(json_path)["recommendations"][0]
        self.assertEqual("accepted", item["decision"])
        self.assertEqual([[]], [entry["resolved_flags"] for entry in item["decision_history"]])
        code, out, err = self.decide(json_path, "REC-001", "Correctness", f"{first},{second}")
        self.assertEqual(
            (0, [f"FLAG_RESOLVED {second}", f"FLAG_ALREADY_RESOLVED {first}", "DECIDED REC-001 accepted"]),
            (code, out.splitlines()),
            err,
        )

    def test_a_store_failure_partway_leaves_the_decision_recorded_and_deciding_again_resolves_the_rest(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"])
        first, second = self.flag("guideline"), self.flag("noise")
        json_path, _ = self.report()
        resolve = resolve_flag

        def fail_on_second(path: Path, flag_id: str, resolution: str) -> dict[str, Any]:
            if flag_id == second:
                raise PersistenceError("the store is locked by another process")
            return resolve(path, flag_id, resolution)

        with mock.patch.object(ri, "resolve_flag", fail_on_second):
            self.assertFailed(
                self.decide(json_path, "REC-001", "Correctness", f"{first},{second}"),
                f"The decision is recorded in {json_path}, but flags {second} could not be resolved",
            )
        status = {flag["id"]: flag["status"] for flag in load_store(self.flags)["flags"]}
        self.assertEqual({first: "resolved", second: "open"}, status)
        item = json.loads(json_path.read_text(encoding="utf-8"))["recommendations"][0]
        self.assertEqual("accepted", item["decision"])
        self.assertEqual([[first]], [entry["resolved_flags"] for entry in item["decision_history"]])
        self.assertIn(f"accepted (resolved {first})", json_path.with_suffix(".md").read_text(encoding="utf-8"))
        code, out, err = self.decide(json_path, "REC-001", "Correctness", f"{first},{second}")
        self.assertEqual(
            (0, [f"FLAG_RESOLVED {second}", f"FLAG_ALREADY_RESOLVED {first}", "DECIDED REC-001 accepted"]),
            (code, out.splitlines()),
            err,
        )
        item = json.loads(json_path.read_text(encoding="utf-8"))["recommendations"][0]
        self.assertEqual([[first], [second]], [entry["resolved_flags"] for entry in item["decision_history"]])

    def written(self, *paths: Path) -> list[bytes | None]:
        return [path.read_bytes() if path.is_file() else None for path in paths]

    def test_a_read_only_flag_store_is_refused_before_the_decision_is_recorded(self) -> None:
        # Refused only when its turn came, the store would leave the decision recorded and its flag open, though the
        # platform reports a read-only store before anything is written.
        self.commit("owner/repo", 7, ["Correctness"])
        flag = self.flag("guideline")
        json_path, _ = self.report()
        paths = (json_path, json_path.with_suffix(".md"), self.flags)
        before = self.written(*paths)
        self.flags.chmod(stat.S_IREAD)
        try:
            self.assertFailed(
                self.decide(json_path, "REC-001", "Correctness", flag),
                f"The flag store {self.flags} is read-only; make it writable to change it",
            )
        finally:
            self.flags.chmod(stat.S_IREAD | stat.S_IWRITE)
        self.assertEqual(before, self.written(*paths))

    @DENIABLE
    @unittest.skipIf(sys.platform == "win32", "Windows gives a folder no permission that refuses a new file in it")
    def test_a_flag_store_whose_folder_takes_no_new_file_is_refused_before_the_decision_is_recorded(self) -> None:
        # Linux and macOS: the store's replace writes its copy beside it, which its folder's permission refuses, and the
        # report lies in another folder, so the decision would be recorded before the store refused.
        self.commit("owner/repo", 7, ["Correctness"])
        flag = self.flag("guideline")
        json_path, _ = self.report()
        paths = (json_path, json_path.with_suffix(".md"), self.flags)
        before = self.written(*paths)
        self.flags.parent.chmod(stat.S_IRUSR | stat.S_IXUSR)
        try:
            self.assertFailed(
                self.decide(json_path, "REC-001", "Correctness", flag),
                f"Cannot write {self.flags}: [Errno 13] its folder takes no new file, so it cannot be replaced",
            )
        finally:
            self.flags.parent.chmod(stat.S_IRWXU)
        self.assertEqual(before, self.written(*paths))

    @DENIABLE
    @unittest.skipIf(sys.platform == "win32", "Windows gives a folder no permission that refuses a new file in it")
    def test_a_linked_flag_store_is_judged_by_the_folder_it_is_written_in(self) -> None:
        # Linux and macOS: the store's replace writes its copy beside the file the link leads to, so that folder's
        # permission decides, before the decision is recorded, and the link's own folder's never does.
        self.commit("owner/repo", 7, ["Correctness"])
        flag = self.flag("guideline")
        json_path, _ = self.report()
        kept = self.flags.parent / "synced" / self.flags.name
        kept.parent.mkdir()
        (kept.parent / ".locks").mkdir()  # so the lock's own folder refuses nothing
        self.flags.rename(kept)
        self.flags.symlink_to(kept)
        paths = (json_path, json_path.with_suffix(".md"), kept)
        before = self.written(*paths)
        kept.parent.chmod(stat.S_IRUSR | stat.S_IXUSR)
        try:
            self.assertFailed(
                self.decide(json_path, "REC-001", "Correctness", flag), "its folder takes no new file, so it cannot"
            )
        finally:
            kept.parent.chmod(stat.S_IRWXU)
        self.assertEqual(before, self.written(*paths))
        self.flags.parent.chmod(stat.S_IRUSR | stat.S_IXUSR)
        try:
            code, out, err = self.decide(json_path, "REC-001", "Correctness", flag)
        finally:
            self.flags.parent.chmod(stat.S_IRWXU)
        self.assertEqual((0, [f"FLAG_RESOLVED {flag}", "DECIDED REC-001 accepted"]), (code, out.splitlines()), err)

    def assertLockRefusedBeforeRecording(self, deny: Callable[[Path], None]) -> None:
        """Deny the flag store's lock with `deny`, given the lock folder, and show an accepted decision is refused with
        nothing written, then recorded once the lock is allowed again."""
        self.commit("owner/repo", 7, ["Correctness"])
        flag = self.flag("guideline")
        json_path, _ = self.report()
        locks = self.flags.parent / ".locks"
        locks.mkdir(exist_ok=True)
        paths = (json_path, json_path.with_suffix(".md"), self.flags)
        before = self.written(*paths)
        deny(locks)
        try:
            self.assertFailed(self.decide(json_path, "REC-001", "Correctness", flag), ".locks")
        finally:
            locks.chmod(stat.S_IRWXU)
            for held in locks.iterdir():
                held.chmod(stat.S_IREAD | stat.S_IWRITE)
                held.unlink()
        self.assertEqual(before, self.written(*paths), "nothing is written")
        self.assertEqual({"open"}, {item["status"] for item in load_store(self.flags)["flags"]})
        code, out, err = self.decide(json_path, "REC-001", "Correctness", flag)
        self.assertEqual((0, [f"FLAG_RESOLVED {flag}", "DECIDED REC-001 accepted"]), (code, out.splitlines()), err)

    @DENIABLE
    @unittest.skipIf(sys.platform == "win32", "Windows gives a folder no permission that refuses a new file in it")
    def test_a_flag_lock_folder_that_takes_no_new_file_is_refused_before_the_decision_is_recorded(self) -> None:
        # Linux and macOS: the store's lock is taken only when a flag is resolved, after the decision is written, so a
        # lock folder that takes no new file would leave the decision recorded and its flag open.
        self.assertLockRefusedBeforeRecording(lambda locks: locks.chmod(stat.S_IRUSR | stat.S_IXUSR))

    @DENIABLE
    def test_a_flag_lock_whose_held_file_does_not_open_for_writing_is_refused_before_the_decision_is_recorded(
        self,
    ) -> None:
        # The lock opens its held file for writing; a read-only one refuses it only once the decision is written.
        def read_only_held(locks: Path) -> None:
            held = locks / "flags.lock.held"
            held.write_bytes(b"")
            held.chmod(stat.S_IREAD)

        self.assertLockRefusedBeforeRecording(read_only_held)

    def test_a_markdown_it_cannot_replace_is_refused_before_the_report_is(self) -> None:
        # The report is written first, so a Markdown refused only when its turn came would leave the report replaced.
        self.commit("owner/repo", 7, ["Correctness"])
        json_path, _ = self.report()
        markdown = json_path.with_suffix(".md")
        before = self.written(json_path)
        markdown.chmod(stat.S_IREAD)
        try:
            self.assertFailed(
                self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31"),
                f"{markdown} is read-only; make it writable for the report to be written",
            )
        finally:
            markdown.chmod(stat.S_IREAD | stat.S_IWRITE)
        self.assertEqual(before, self.written(json_path))
        markdown.unlink()
        markdown.mkdir()
        self.assertFailed(
            self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31"),
            f"{markdown} is not a file, so the report cannot be written",
        )
        self.assertEqual(before, self.written(json_path))

    def test_a_synthesis_file_it_cannot_replace_is_refused_before_the_context_beside_it_is(self) -> None:
        # The context is replaced before the input, so an input refused only when its turn came would leave the context
        # changed and the earlier report's seal no longer matching it.
        self.commit("owner/repo", 7, ["Correctness"])
        self.flag("guideline")
        json_path, _ = self.report()
        context, staged = (json_path.parent / name for name in ri.SYNTHESIS_FILES)
        context.write_bytes(b"stale\n")
        before = self.written(context, json_path)
        staged.chmod(stat.S_IREAD)
        try:
            self.assertFailed(
                self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31"),
                f"{staged} is read-only; make it writable for the report to be written",
            )
        finally:
            staged.chmod(stat.S_IREAD | stat.S_IWRITE)
        self.assertEqual(before, self.written(context, json_path))

    def test_a_report_or_store_it_cannot_change_is_refused_before_the_lock_makes_its_folder(self) -> None:
        # Refused only under the lock, each command would leave the lock's folder beside the report.
        self.commit("owner/repo", 7, ["Correctness"])
        flag = self.flag("guideline")
        json_path, _ = self.report()
        markdown, locks = json_path.with_suffix(".md"), json_path.parent / ".locks"
        cases: dict[str, tuple[Path, Callable[[], tuple[int, str, str]], str]] = {
            "report": (
                markdown,
                lambda: self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31"),
                f"{markdown} is read-only",
            ),
            "decide": (
                markdown,
                lambda: self.decide(json_path, "REC-001", "Correctness", flag),
                f"{markdown} is read-only",
            ),
            "decide's flag store": (
                self.flags,
                lambda: self.decide(json_path, "REC-001", "Correctness", flag),
                f"The flag store {self.flags} is read-only",
            ),
        }
        for name, (path, call, refusal) in cases.items():
            with self.subTest(name):
                shutil.rmtree(locks)
                path.chmod(stat.S_IREAD)
                try:
                    self.assertFailed(call(), refusal)
                finally:
                    path.chmod(stat.S_IREAD | stat.S_IWRITE)
                self.assertFalse(locks.exists())
                locks.mkdir(exist_ok=True)

    def test_a_read_only_store_is_left_alone_when_every_flag_it_names_is_resolved_already(self) -> None:
        # A decision that resolves no flag changes no store, so a read-only one is no refusal.
        self.commit("owner/repo", 7, ["Correctness"])
        flag = self.flag("guideline")
        json_path, _ = self.report()
        resolve_flag(self.flags, flag, "Resolved elsewhere")
        store = self.flags.read_bytes()
        self.flags.chmod(stat.S_IREAD)
        try:
            code, out, err = self.decide(json_path, "REC-001", "Correctness", flag)
        finally:
            self.flags.chmod(stat.S_IREAD | stat.S_IWRITE)
        self.assertEqual(
            (0, [f"FLAG_ALREADY_RESOLVED {flag}", "DECIDED REC-001 accepted"], ""), (code, out.splitlines(), err)
        )
        self.assertEqual(store, self.flags.read_bytes())

    def test_decide_custom_refuses_a_read_only_store_before_the_lock_makes_its_folder(self) -> None:
        self.commit("owner/repo", 7, [covered("custom-candidate", "Roslyn", "missing-cancellation")])
        self.flag("rule", finding="F001")
        json_path, lines = self.report(decide=True)
        printed = shlex.split(lines[-1].removeprefix("DECIDE_CUSTOM "))
        locks = json_path.parent / ".locks"
        shutil.rmtree(locks)
        before = self.written(json_path, json_path.with_suffix(".md"), self.flags)
        self.flags.chmod(stat.S_IREAD)
        try:
            self.assertFailed(
                self.run_main("decide-custom", "--report", str(json_path), *printed, "accepted"),
                f"The flag store {self.flags} is read-only; make it writable to change it",
            )
        finally:
            self.flags.chmod(stat.S_IREAD | stat.S_IWRITE)
        self.assertFalse(locks.exists())
        self.assertEqual(before, self.written(json_path, json_path.with_suffix(".md"), self.flags))

    @DENIABLE
    @unittest.skipIf(sys.platform == "win32", "Windows gives a folder no permission that refuses a new file in it")
    def test_a_report_whose_folder_takes_no_new_file_is_refused_and_nothing_changes(self) -> None:
        # Linux and macOS: the folder's permission refuses the copy each replace writes beside the report.
        self.commit("owner/repo", 7, ["Correctness"])
        self.flag("guideline")
        json_path, _ = self.report()
        folder = json_path.parent

        def period() -> dict[str, bytes]:
            return {str(path): path.read_bytes() for path in folder.rglob("*") if path.is_file()}

        before = period()
        folder.chmod(stat.S_IRUSR | stat.S_IXUSR)
        try:
            result = self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31")
        finally:
            folder.chmod(stat.S_IRWXU)
        self.assertFailed(result, f"Cannot write {json_path}: [Errno 13] its folder takes no new file")
        self.assertEqual(before, period())

    def test_a_store_made_read_only_after_the_check_before_the_lock_is_refused_under_it(self) -> None:
        # The check before the lock passed; the store turned read-only once the lock was taken is caught by the check
        # under it, before the decision is recorded.
        self.commit("owner/repo", 7, ["Correctness"])
        flag = self.flag("guideline")
        json_path, _ = self.report()
        markdown = json_path.with_suffix(".md")
        before = self.written(json_path, markdown)
        taken = self.services.report_lock

        @contextlib.contextmanager
        def locked_then_read_only(path: Path) -> Iterator[None]:
            with taken(path):
                self.flags.chmod(stat.S_IREAD)
                yield

        self.services.report_lock = locked_then_read_only
        try:
            self.assertFailed(
                self.decide(json_path, "REC-001", "Correctness", flag),
                f"The flag store {self.flags} is read-only; make it writable to change it",
            )
        finally:
            self.flags.chmod(stat.S_IREAD | stat.S_IWRITE)
            self.services.report_lock = taken
        self.assertEqual(before, self.written(json_path, markdown))

    def test_a_flag_is_resolved_only_after_its_decision_is_written(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"])
        flag = self.flag("guideline")
        json_path, _ = self.report()
        resolve = resolve_flag
        seen: list[list[str]] = []

        def record_then_resolve(path: Path, flag_id: str, resolution: str) -> dict[str, Any]:
            report = json.loads(json_path.read_text(encoding="utf-8"))
            seen.append(report["recommendations"][0]["decision_history"][-1]["resolved_flags"])
            return resolve(path, flag_id, resolution)

        with mock.patch.object(ri, "resolve_flag", record_then_resolve):
            self.assertEqual(0, self.decide(json_path, "REC-001", "Correctness", flag)[0])
        self.assertEqual([[flag]], seen)

    def test_a_report_lock_the_file_system_refuses_names_the_review_insights_reports(self) -> None:
        # Pinned against a literal: the step names the reports, under summary_root, to keep on a local disk.
        self.commit("owner/repo", 7, ["Correctness"])
        with mock.patch.object(file_lock, "_lock", side_effect=OSError(errno.ENOTSUP, "No locks available")):
            result = self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31")
        self.assertFailed(result, ".locks")
        step = (
            "insights.lock.held: No locks available; a review lock needs a folder on a file system that supports file "
            "locks, which some network and synced folders do not; keep the review-insights reports on a local disk\n"
        )
        self.assertTrue(result[1].endswith(step), result[1])

    def test_every_report_write_reads_the_report_only_once_it_holds_the_lock(self) -> None:
        # Another run's decision, recorded while this run waits for the lock, is in the report this run reads, so
        # neither run's write loses the other's.
        self.commit("owner/repo", 7, ["Correctness", "Style"])
        json_path, _ = self.report()
        lock = ri.Services().report_lock(json_path)
        self.assertIsInstance(lock, ResourceLock)
        self.assertEqual(json_path.parent / ".locks" / "insights.lock", getattr(lock, "directory", None))
        self.assertEqual("step on this insights report", getattr(lock, "work", None))
        services = self.services

        class Interloper(contextlib.AbstractContextManager[None]):
            def __init__(self, path: Path) -> None:
                self.path = path

            @override
            def __enter__(self) -> None:
                ri.decide(self.path, "REC-002", "Style", [], "rejected", note="Meanwhile", services=services)

            @override
            def __exit__(self, *exc: object) -> None:
                return None

        self.services = dataclasses.replace(services, report_lock=Interloper)
        for command in ("decide", "report"):
            with self.subTest(command):
                if command == "decide":
                    self.assertEqual(0, self.decide(json_path, "REC-001", "Correctness", "none")[0])
                else:
                    self.report()
                history = {
                    item["id"]: [entry["note"] for entry in item["decision_history"]]
                    for item in json.loads(json_path.read_text(encoding="utf-8"))["recommendations"]
                }
                self.assertEqual("Meanwhile", history["REC-002"][-1])
                self.assertEqual([None], history["REC-001"])

    def test_a_subject_a_regeneration_drops_never_has_its_id_given_again(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"])
        self.commit("owner/repo", 8, ["Style"])
        json_path, lines = self.report()
        self.assertIn("RECOMMENDATION REC-002 Style findings=1 decision=deferred flags=none", lines)
        shutil.rmtree(self.archive / "owner" / "repo" / "pulls" / "8")
        _, lines = self.report()
        self.assertEqual(
            ["RECORDS_MISSING 1", "RECOMMENDATION REC-001 Correctness findings=1 decision=deferred flags=none"], lines
        )
        self.commit("owner/repo", 9, ["Security"])
        _, lines = self.report()
        self.assertIn("RECOMMENDATION REC-003 Security findings=1 decision=deferred flags=none", lines)
        self.assertEqual(4, json.loads(json_path.read_text(encoding="utf-8"))["next_recommendation_number"])

    def test_a_version_seven_report_gains_the_number_after_every_id_it_holds(self) -> None:
        self.commit("owner/repo", 7, ["Correctness", "Style"])
        json_path, _ = self.report()
        report = json.loads(json_path.read_text(encoding="utf-8"))
        report["schema_version"] = 7
        del report["next_recommendation_number"]
        json_path.write_text(json.dumps(report), encoding="utf-8")
        self.assertEqual(0, self.decide(json_path, "REC-001", "Correctness", "none")[0])
        upgraded = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual((11, 3), (upgraded["schema_version"], upgraded["next_recommendation_number"]))
        for broken in (2, "3", None):
            with self.subTest(number=broken):
                json_path.write_text(json.dumps({**upgraded, "next_recommendation_number": broken}), encoding="utf-8")
                self.assertFailed(
                    self.decide(json_path, "REC-001", "Correctness", "none"),
                    "next_recommendation_number must be a number after every recommendation ID",
                )

    def test_a_schema_version_that_is_not_a_supported_integer_is_refused_unchanged(self) -> None:
        # A boolean or an integral float compares equal to a supported version, and a list cannot be hashed.
        self.commit("owner/repo", 7, ["Correctness"])
        json_path, _ = self.report()
        report = json.loads(json_path.read_text(encoding="utf-8"))
        for version in (True, False, 11.0, 10.0, 9.0, 1.0, "11", [11], {"version": 11}, None, 0, 12):
            with self.subTest(version=version):
                json_path.write_text(json.dumps({**report, "schema_version": version}), encoding="utf-8")
                before = json_path.read_text(encoding="utf-8")
                with self.assertRaisesRegex(ri.InsightError, "is not a supported insights report"):
                    ri.load_report(json_path)
                self.assertFailed(
                    self.decide(json_path, "REC-001", "Correctness", "none"), "is not a supported insights report"
                )
                self.assertEqual(before, json_path.read_text(encoding="utf-8"))

    def test_a_report_is_written_only_when_it_could_be_read_back(self) -> None:
        # Analyzer recommendations keep every finding they cover as evidence, so a report can grow large; the cap it
        # is written under is the cap it is read with.
        self.commit("owner/repo", 7, ["Correctness"])
        json_path, _ = self.report()
        size = json_path.stat().st_size
        report = ri.load_report(json_path)
        with mock.patch.object(review_synthesis, "MAXIMUM_BYTES", size):
            self.assertEqual(report, ri.load_report(json_path), "a report at the cap is read")
            ri.write_report(json_path, report)
        self.assertEqual(size, json_path.stat().st_size, "and written")
        before = json_path.read_text(encoding="utf-8")
        with mock.patch.object(review_synthesis, "MAXIMUM_BYTES", size - 1):
            self.assertFailed(self.decide(json_path, "REC-001", "Correctness", "none"), f"exceeds {size - 1} bytes")
            with self.assertRaises(ri.InsightError) as raised:
                ri.write_report(json_path, report)
        self.assertIn(f"would exceed {size - 1} bytes", str(raised.exception))
        self.assertEqual(before, json_path.read_text(encoding="utf-8"))

    def test_a_summary_root_inside_a_skills_directory_is_refused_before_anything_is_written(self) -> None:
        deployed = self.root / "deployed skills"
        config = json.loads(self.config_path.read_text(encoding="utf-8"))
        write_config({**config, "summary_root": str(deployed / "insights")}, self.config_path)
        self.commit("owner/repo", 7, ["Correctness"])
        with mock.patch.object(skill_roots, "deployed_skill_roots", return_value=(deployed,)):
            self.assertFailed(
                self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31"),
                f"is inside the skills directory {deployed}",
            )
        self.assertFalse(deployed.exists())

    def test_a_report_inside_a_skills_directory_is_refused_by_every_command_that_rewrites_it(self) -> None:
        deployed = self.root / "deployed skills"
        self.commit("owner/repo", 7, ["Correctness"])
        json_path, _ = self.report()
        report = deployed / "review-insights" / "insights.json"
        report.parent.mkdir(parents=True)
        shutil.copyfile(json_path, report)
        shutil.copyfile(json_path.with_suffix(".md"), report.with_suffix(".md"))
        before = {path.name: path.read_bytes() for path in report.parent.iterdir()}
        commands = {
            "decide": (
                *("decide", "--report", str(report), "REC-001", "--category", "Correctness", "--flags", "none"),
                "deferred",
            ),
            "synthesize": (
                *("synthesize", "--report", str(report), "--result", str(self.root / "result.json")),
                *("--host", "codex"),
            ),
            "decide-custom": (
                *("decide-custom", "--report", str(report), "--rules", "none", "--flags", "none"),
                "accepted",
            ),
        }
        with mock.patch.object(skill_roots, "deployed_skill_roots", return_value=(deployed,)):
            for name, arguments in commands.items():
                with self.subTest(name):
                    self.assertFailed(
                        self.run_main(*arguments),
                        f"{report} is inside the skills directory {deployed}; pass the insights.json a report printed",
                    )
                    self.assertEqual(before, {path.name: path.read_bytes() for path in report.parent.iterdir()})

    def test_a_report_whose_folder_leads_into_a_skill_is_refused_before_its_folder_is_probed(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"])
        json_path, _ = self.report()
        shutil.rmtree(json_path.parent)
        with deployed_skill() as (deployed, skill):
            link_folder(skill, json_path.parent)
            self.assertFailed(
                self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31"),
                f"{json_path} is inside the skills directory {deployed}",
            )
            json_path.parent.unlink()

    def test_each_command_judges_where_a_linked_locks_folder_of_the_report_or_the_flag_store_leads(self) -> None:
        self.commit("owner/repo", 7, ["Correctness", covered("custom-candidate", "Roslyn", "missing-cancellation")])
        flag = self.flag("guideline")
        json_path, _ = self.report()
        custom = ("decide-custom", "--report", str(json_path), *self.custom_rules(json_path), "--flags", "none")
        subject = ("decide", "--report", str(json_path), "REC-001", "--category", "Correctness", "--flags", flag)
        for folder, arguments in (
            (json_path.parent, ("report", "--start", "2026-01-01", "--end", "2026-01-31")),
            (json_path.parent, (*subject, "deferred")),
            (json_path.parent, (*custom, "deferred")),
            (self.flags.parent, (*subject, "accepted")),
        ):

            def run(arguments: tuple[str, ...] = arguments) -> str:
                code, out, err = self.run_main(*arguments)
                self.assertEqual("", err)
                return out if code else ""

            with self.subTest(command=arguments[0], decision=arguments[-1]):
                assert_locks_folder_judged(self, folder, run)

    def test_an_accepted_decision_refuses_a_flag_store_inside_a_skills_directory_before_anything_is_written(
        self,
    ) -> None:
        deployed = self.root / "deployed skills"
        self.commit("owner/repo", 7, ["Correctness"])
        flag = self.flag("guideline")
        json_path, _ = self.report()
        store = deployed / "flag-review-finding" / "flags.json"
        store.parent.mkdir(parents=True)
        shutil.copyfile(self.flags, store)
        self.flags = store
        report, held = json_path.read_bytes(), store.read_bytes()
        with mock.patch.object(skill_roots, "deployed_skill_roots", return_value=(deployed,)):
            self.assertFailed(
                self.run_main(
                    "decide",
                    "--report",
                    str(json_path),
                    "REC-001",
                    "--category",
                    "Correctness",
                    "--flags",
                    flag,
                    "accepted",
                ),
                f"{store} is inside the skills directory {deployed}; name a flag store outside every skills directory",
            )
        self.assertEqual((report, held), (json_path.read_bytes(), store.read_bytes()))
        self.assertEqual(["flags.json"], sorted(path.name for path in store.parent.iterdir()))


class KeptDecisionTests(InsightFixture):
    """A decision the user recorded is never lost, whatever became of the records it was made on."""

    def decide(self, json_path: Path, *arguments: str) -> None:
        code, _, err = self.run_main("decide", "--report", str(json_path), *arguments)
        self.assertEqual(0, code, err)

    def reviewed(self) -> Path:
        """A report of two repositories, its Correctness recommendation, REC-001, accepted with a note."""
        self.commit("owner/repo", 7, ["Correctness"])
        self.commit("owner/other", 3, ["Style"])
        json_path, _ = self.report()
        self.decide(json_path, "REC-001", "--category", "Correctness", "--flags", "none", "accepted", "--note", "Mine")
        return json_path

    def payload(self, json_path: Path, repository: str) -> str:
        """The hash of the one review of `repository` the report analyzed."""
        records = json.loads(json_path.read_text(encoding="utf-8"))["records"]
        [payload] = [record["payload_sha256"] for record in records if record["repository"] == repository]
        return str(payload)

    def written(self) -> dict[str, bytes]:
        return {str(path): path.read_bytes() for path in self.summary.rglob("*") if path.is_file()}

    def scope(self, repositories: list[str]) -> None:
        """Give the set the report covers these repositories, its name, and so its report's folder, unchanged."""
        config = json.loads(self.config_path.read_text(encoding="utf-8"))
        config["repository_sets"]["both"] = repositories
        write_config(config, self.config_path)

    def assertKept(self, json_path: Path, *, recommendation: str = "REC-001", title: str = "Correctness") -> str:
        """The report holds the decision apart from its recommendations and shows it; returns its Markdown."""
        report = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertNotIn(recommendation, [item["id"] for item in report["recommendations"]])
        self.assertEqual(
            [(recommendation, "accepted", ["Mine"])],
            [
                (item["id"], item["decision"], [entry["note"] for entry in item["decision_history"]])
                for item in report["not_raised"]
            ],
        )
        markdown = json_path.with_suffix(".md").read_text(encoding="utf-8")
        _, _, section = markdown.partition("\n## Earlier decisions\n")
        self.assertIn(f"### {recommendation} — {title}\n", section)
        self.assertIn("accepted — Mine", section)
        return markdown

    def assertRaisedAgain(self, json_path: Path, line: str) -> None:
        """A report whose records raise the subject again gives it its ID, decision, and history back."""
        _, lines = self.report()
        self.assertIn(line, lines)
        report = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual([], report["not_raised"])
        item = next(item for item in report["recommendations"] if item["id"] == "REC-001")
        self.assertEqual(["Mine"], [entry["note"] for entry in item["decision_history"]])
        self.assertNotIn("## Earlier decisions", json_path.with_suffix(".md").read_text(encoding="utf-8"))

    def test_a_report_is_refused_while_the_archive_it_was_made_from_is_away(self) -> None:
        json_path = self.reviewed()
        before = self.written()
        places = {
            "the archive": self.archive,
            "the owner": self.archive / "owner",
            "the repository": self.archive / "owner" / "repo",
            "its pulls": self.archive / "owner" / "repo" / "pulls",
        }
        aside = self.root / "aside"
        for name, place in places.items():
            for in_its_place in ("nothing", "a file", "a link to nothing"):
                with self.subTest(place=name, there=in_its_place):
                    place.rename(aside)
                    if in_its_place == "a file":
                        place.write_text("not a folder", encoding="utf-8")
                    elif in_its_place == "a link to nothing":
                        link_directory_to_nothing(self.root / "away", place)
                    result = self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31")
                    if in_its_place == "a file":
                        self.assertFailed(result, f"not a directory: {str(place)!r}")
                    elif in_its_place == "a link to nothing" and name != "its pulls":
                        self.assertFailed(
                            result,
                            "a link to a folder that is not there; bring the folder back, or remove the link: "
                            f"{str(place)!r}",
                        )
                    else:
                        gone = "owner/other" if name in {"the archive", "the owner"} else "owner/repo"
                        self.assertFailed(
                            result,
                            f"{json_path} was made from reviews of {gone}, and the archive {self.archive} has no "
                            "folder for it; put the archive back, or move that report's folder aside to start a new "
                            "report",
                        )
                    self.assertEqual(before, self.written(), "a refused report changes nothing")
                    place.unlink(missing_ok=True)
                    aside.rename(place)
        self.assertRaisedAgain(json_path, "RECOMMENDATION REC-001 Correctness findings=1 decision=accepted flags=none")

    def test_a_decision_outlives_a_record_moved_out_of_the_archive(self) -> None:
        json_path = self.reviewed()
        pull = self.archive / "owner" / "repo" / "pulls" / "7"
        aside = self.root / "aside"
        pull.rename(aside)
        # The second report no longer names the record, so what the archive lacks is carried from the first.
        for run in ("first", "second"):
            with self.subTest(run=run):
                _, lines = self.report()
                self.assertEqual(
                    ["RECORDS_MISSING 1", "RECOMMENDATION REC-002 Style findings=1 decision=deferred flags=none"], lines
                )
                markdown = self.assertKept(json_path)
                self.assertIn(
                    "Findings analyzed: 1\nRecords no longer in the archive: 1, so these counts are not complete\n",
                    markdown,
                )
                missing = json.loads(json_path.read_text(encoding="utf-8"))["missing_records"]
                self.assertEqual(
                    [("owner/repo", 7, 1)],
                    [(item["repository"], item["pull_number"], item["review_version"]) for item in missing],
                )
        aside.rename(pull)
        self.assertRaisedAgain(json_path, "RECOMMENDATION REC-001 Correctness findings=1 decision=accepted flags=none")
        self.assertEqual([], json.loads(json_path.read_text(encoding="utf-8"))["missing_records"])
        self.assertNotIn("no longer in the archive", json_path.with_suffix(".md").read_text(encoding="utf-8"))

    def test_a_review_an_archive_that_started_again_gave_the_same_version_is_not_the_lost_one(self) -> None:
        json_path = self.reviewed()
        lost = [self.payload(json_path, "owner/repo")]
        for run, category in (("once", "Security"), ("again", "Naming")):
            with self.subTest(started=run):
                shutil.rmtree(self.archive / "owner" / "repo" / "pulls" / "7")
                self.commit("owner/repo", 7, [category])
                _, lines = self.report()
                self.assertEqual(f"RECORDS_MISSING {len(lost)}", lines[0])
                markdown = self.assertKept(json_path)
                self.assertIn(
                    f"\nRecords no longer in the archive: {len(lost)}, so these counts are not complete\n", markdown
                )
                missing = json.loads(json_path.read_text(encoding="utf-8"))["missing_records"]
                self.assertEqual(
                    [("owner/repo", 7, 1, payload) for payload in sorted(lost)],
                    [
                        (item["repository"], item["pull_number"], item["review_version"], item["payload_sha256"])
                        for item in missing
                    ],
                )
                lost.append(self.payload(json_path, "owner/repo"))

    def test_the_line_on_missing_reviews_the_skill_names_follows_the_gap(self) -> None:
        skill = (Path(__file__).resolve().parents[1] / "SKILL.md").read_text(encoding="utf-8")
        [named] = re.findall(r"`(RECORDS_MISSING) <count>`", skill)
        self.assertEqual(0, self.run_main("report", "--start", "2025-12-01", "--end", "2025-12-10")[0])
        self.reviewed()
        shutil.rmtree(self.archive / "owner" / "repo" / "pulls" / "7")
        shutil.rmtree(self.archive / "owner" / "other" / "pulls" / "3")
        _, lines = self.report()
        self.assertEqual(["GAP 2025-12-11 2025-12-31", f"{named} 2"], lines)

    def test_an_archive_that_goes_away_after_every_record_was_moved_out_is_still_refused(self) -> None:
        json_path = self.reviewed()
        shutil.rmtree(self.archive / "owner" / "repo" / "pulls" / "7")
        self.report()
        shutil.rmtree(self.archive / "owner" / "repo")
        self.assertFailed(
            self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31"),
            f"{json_path} was made from reviews of owner/repo, and the archive",
        )

    def test_a_decision_outlives_its_repository_leaving_the_set(self) -> None:
        json_path = self.reviewed()
        self.scope(["owner/other"])
        shutil.move(self.archive / "owner" / "repo", self.root / "aside")
        _, lines = self.report()
        # A repository out of the scope is not asked for, so its records are neither refused nor counted missing.
        self.assertEqual(["RECOMMENDATION REC-002 Style findings=1 decision=deferred flags=none"], lines)
        self.assertNotIn("no longer in the archive", self.assertKept(json_path))
        shutil.move(self.root / "aside", self.archive / "owner" / "repo")
        self.scope(["Owner/Repo", "owner/other"])
        self.assertRaisedAgain(json_path, "RECOMMENDATION REC-001 Correctness findings=1 decision=accepted flags=none")

    def test_an_analyzer_decision_is_kept_and_a_recommendation_never_decided_is_not(self) -> None:
        analyzer = {"coverage": "available", "tool": "Roslyn", "rule": "CA2007"}
        self.commit("owner/repo", 7, [("Correctness", "Lost context", analyzer)])
        self.commit("owner/other", 3, ["Style"])
        json_path, _ = self.report()
        items = json.loads(json_path.read_text(encoding="utf-8"))["recommendations"]
        identifier = next(item["id"] for item in items if item["kind"] == "analyzer")
        subject = ("--analyzer", "available", "Roslyn", "CA2007", "--flags", "none")
        self.decide(json_path, identifier, *subject, "accepted", "--note", "Mine")
        shutil.rmtree(self.archive / "owner" / "repo" / "pulls" / "7")
        self.report()
        # Correctness was never decided, so it goes with its record and only the rule stays.
        self.assertKept(json_path, recommendation=identifier, title="available: CA2007 (Roslyn)")

    def test_an_answer_of_defer_is_a_decision_and_is_kept(self) -> None:
        json_path = self.reviewed()
        style = ("REC-002", "--category", "Style", "--flags", "none")
        self.decide(json_path, *style, "deferred", "--note", "Later")
        shutil.rmtree(self.archive / "owner" / "other" / "pulls" / "3")
        self.report()
        kept = json.loads(json_path.read_text(encoding="utf-8"))["not_raised"]
        self.assertEqual([("REC-002", "deferred")], [(item["id"], item["decision"]) for item in kept])

    def test_deciding_a_kept_decision_again_says_why_it_is_refused(self) -> None:
        json_path = self.reviewed()
        shutil.rmtree(self.archive / "owner" / "repo" / "pulls" / "7")
        self.report()
        before = json_path.read_bytes()
        arguments = ("decide", "--report", str(json_path), "REC-001", "--category", "Correctness", "--flags", "none")
        self.assertFailed(
            self.run_main(*arguments, "rejected"),
            "FAILED REC-001 is an earlier decision this report keeps, not a recommendation it makes now, so it cannot "
            "be decided again here",
        )
        self.assertEqual(before, json_path.read_bytes())

    def test_kept_decisions_are_listed_by_their_number(self) -> None:
        json_path = self.reviewed()
        self.decide(json_path, "REC-002", "--category", "Style", "--flags", "none", "rejected")
        shutil.rmtree(self.archive / "owner" / "repo" / "pulls" / "7")
        self.report()
        # Style, REC-002, is raised by this report alone, and Correctness, REC-001, kept from the one before.
        shutil.rmtree(self.archive / "owner" / "other" / "pulls" / "3")
        self.report()
        kept = json.loads(json_path.read_text(encoding="utf-8"))["not_raised"]
        self.assertEqual(["REC-001", "REC-002"], [item["id"] for item in kept])

    def test_a_version_one_reports_decision_is_kept_without_a_history(self) -> None:
        json_path = self.reviewed()
        report = json.loads(json_path.read_text(encoding="utf-8"))
        for item in report["recommendations"]:
            del item["decision_history"], item["linked_flags"]
        json_path.write_text(json.dumps({**report, "schema_version": 1}), encoding="utf-8")
        shutil.rmtree(self.archive / "owner" / "repo" / "pulls" / "7")
        self.report()
        kept = json.loads(json_path.read_text(encoding="utf-8"))["not_raised"]
        self.assertEqual([("REC-001", "accepted", [])], [(i["id"], i["decision"], i["decision_history"]) for i in kept])

    def test_a_record_the_report_names_in_another_case_is_held(self) -> None:
        json_path = self.reviewed()
        report = json.loads(json_path.read_text(encoding="utf-8"))
        for entry in report["records"]:
            entry["repository"] = entry["repository"].title()
        json_path.write_text(json.dumps(report), encoding="utf-8")
        self.report()
        self.assertEqual([], json.loads(json_path.read_text(encoding="utf-8"))["missing_records"])

    def test_a_kept_decisions_id_is_never_given_to_another_subject(self) -> None:
        json_path = self.reviewed()
        shutil.rmtree(self.archive / "owner" / "repo" / "pulls" / "7")
        self.report()
        self.commit("owner/repo", 9, ["Security"])
        _, lines = self.report()
        self.assertIn("RECOMMENDATION REC-003 Security findings=1 decision=deferred flags=none", lines)
        self.assertKept(json_path)
        report = json.loads(json_path.read_text(encoding="utf-8"))
        kept = [{**report["not_raised"][0], "id": "REC-009"}]
        json_path.write_text(json.dumps({**report, "not_raised": kept}), encoding="utf-8")
        with self.assertRaisesRegex(ri.InsightError, "must be a number after every recommendation ID"):
            ri.load_report(json_path)

    def test_a_report_with_no_archive_is_an_answer_when_no_earlier_one_was_made_from_it(self) -> None:
        for run in ("first", "again"):
            with self.subTest(run=run):
                self.assertEqual([], self.report()[1])

    def test_an_archive_moved_whole_is_the_same_archive(self) -> None:
        json_path = self.reviewed()
        self.archive.rename(self.root / "moved")
        config = json.loads(self.config_path.read_text(encoding="utf-8"))
        write_config({**config, "archive_root": str(self.root / "moved")}, self.config_path)
        self.assertRaisedAgain(json_path, "RECOMMENDATION REC-001 Correctness findings=1 decision=accepted flags=none")
        self.assertEqual([], json.loads(json_path.read_text(encoding="utf-8"))["missing_records"])

    def test_a_version_ten_report_holds_no_kept_decision_and_keeps_its_own(self) -> None:
        json_path = self.reviewed()
        report = json.loads(json_path.read_text(encoding="utf-8"))
        del report["not_raised"], report["missing_records"]
        json_path.write_text(json.dumps({**report, "schema_version": 10}), encoding="utf-8")
        upgraded = ri.load_report(json_path)
        self.assertEqual(
            (11, [], []), tuple(upgraded[key] for key in ("schema_version", "not_raised", "missing_records"))
        )
        shutil.rmtree(self.archive / "owner" / "repo" / "pulls" / "7")
        self.report()
        self.assertKept(json_path)

    def test_a_report_whose_kept_decisions_or_missing_records_are_malformed_is_refused_unchanged(self) -> None:
        json_path = self.reviewed()
        shutil.rmtree(self.archive / "owner" / "repo" / "pulls" / "7")
        self.report()
        report = json.loads(json_path.read_text(encoding="utf-8"))
        kept, missing = report["not_raised"][0], report["missing_records"][0]
        without = {key: value for key, value in report.items() if key != "not_raised"}
        broken: dict[str, tuple[dict[str, Any], str]] = {
            "no kept decisions": (without, "not_raised must be a list"),
            "kept decisions of another kind": ({**report, "not_raised": {}}, "not_raised must be a list"),
            "a kept decision that is no object": ({**report, "not_raised": [1]}, "has an invalid recommendation"),
            "a kept decision of no known word": (
                {**report, "not_raised": [{**kept, "decision": "maybe"}]},
                "REC-001 has an invalid decision",
            ),
            "a synthesized one, which its synthesis keeps": (
                {**report, "not_raised": [{**kept, "kind": "synthesized"}]},
                "REC-001 is a synthesized recommendation, which not_raised never holds",
            ),
            "missing records of another kind": ({**report, "missing_records": None}, "missing_records must be a list"),
            "a missing record with no version": (
                {**report, "missing_records": [{**missing, "review_version": "1"}]},
                "missing_records[0] must name",
            ),
            "an analyzed record with no repository": (
                {**report, "records": [{**report["records"][0], "repository": None}]},
                "records[0] must name",
            ),
        }
        for field, entry in (("records", report["records"][0]), ("missing_records", missing)):
            for number in ("7", True):
                broken[f"{field} with pull request {number!r}"] = (
                    {**report, field: [{**entry, "pull_number": number}]},
                    f"{field}[0] must name",
                )
        for name, (value, reason) in broken.items():
            with self.subTest(report=name):
                json_path.write_text(json.dumps(value), encoding="utf-8")
                before = json_path.read_bytes()
                self.assertFailed(self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31"), reason)
                self.assertEqual(before, json_path.read_bytes())


class SignalsLoadTests(InsightFixture):
    """A report's signals are read field by field, as every other format is."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.commit("owner/repo", 7, ["Correctness"])
        self.json_path, _ = self.report()
        self.written = json.loads(self.json_path.read_text(encoding="utf-8"))

    def with_signals(self, **changes: Any) -> None:
        report = json.loads(json.dumps(self.written))
        report["signals"].update(changes)
        self.json_path.write_text(json.dumps(report), encoding="utf-8")

    def test_a_generated_report_loads_with_its_signals(self) -> None:
        self.assertEqual(self.written["signals"], ri.load_report(self.json_path)["signals"])

    def test_a_malformed_signal_is_refused_on_load_naming_its_field(self) -> None:
        drift = {
            "id": "D1",
            "basis": "group",
            "repository": "owner/repo",
            "category": "Correctness",
            "headline": "Alpha",
            "severity": {"MUST_FIX": 1, "SHOULD_FIX": 1},
            "examples": ["MUST_FIX owner/repo#7 v1 F001"],
        }
        counts = {**self.written["signals"]["counts"], "severity_drift": 1}
        cases: dict[str, tuple[dict[str, Any], str]] = {
            "a signal that is not an array": ({"severity_drift": 7}, "signals.severity_drift must be an array"),
            "an entry that is not an object": ({"verdict_flips": [7]}, "signals.verdict_flips[0] must be an object"),
            "an entry missing a field": (
                {
                    "severity_drift": [{key: value for key, value in drift.items() if key != "examples"}],
                    "counts": counts,
                },
                "signals.severity_drift[0] must be an object with field examples",
            ),
            "an entry field of the wrong kind": (
                {"severity_drift": [{**drift, "severity": {"MUST_FIX": "1"}}], "counts": counts},
                "signals.severity_drift[0].severity.MUST_FIX must be an integer of at least 1",
            ),
            "a count that is not an integer": (
                {"counts": {**self.written["signals"]["counts"], "verdict_flips": "0"}},
                "signals.counts.verdict_flips must be an integer of at least 0",
            ),
            "a count below the items kept": (
                {"severity_drift": [drift]},
                "signals.counts.severity_drift must be an integer of at least 1",
            ),
            "counts missing a kind": (
                {"counts": {"severity_drift": 0}},
                "signals.counts must be an object with fields",
            ),
        }
        for name, (changes, message) in cases.items():
            with self.subTest(name):
                self.with_signals(**changes)
                with self.assertRaises(ri.InsightError) as raised:
                    ri.load_report(self.json_path)
                self.assertIn(f"{self.json_path} has invalid signals: {message}", str(raised.exception))
                self.assertFailed(
                    self.run_main(
                        "decide",
                        "--report",
                        str(self.json_path),
                        "REC-001",
                        "--category",
                        "Correctness",
                        "--flags",
                        "none",
                        "accepted",
                    ),
                    message,
                )
        with self.subTest("a well-formed entry"):
            self.with_signals(severity_drift=[drift], counts=counts)
            self.assertEqual([drift], ri.load_report(self.json_path)["signals"]["severity_drift"])


class ScopeTests(InsightFixture):
    @override
    def setUp(self) -> None:
        super().setUp()
        self.checkouts = self.root / "checkouts"
        config = json.loads(self.config_path.read_text(encoding="utf-8"))
        config["repositories"]["owner/repo"]["checkout_path"] = str(self.checkouts / "repo")
        config["repositories"]["owner/other"]["checkout_path"] = str(self.checkouts / "repo" / "vendor" / "other")
        write_config(config, self.config_path)
        self.today("2026-03-05")

    def today(self, day: str) -> None:
        self.at(f"{day}T12:00:00+00:00")

    def at(self, moment: str) -> None:
        now = datetime.fromisoformat(moment)
        self.services = dataclasses.replace(self.services, now=lambda: now)

    def named(self, *arguments: str) -> list[str]:
        code, out, err = self.run_main("scope", *(arguments or ("--repository-set", "primary")))
        self.assertEqual((0, ""), (code, err), out)
        return out.splitlines()

    def test_a_failure_holding_a_line_break_is_one_failed_line(self) -> None:
        # A synthesis, guidance, or OSError's text may carry a path or a result's own text across lines.
        refusal = ri.InsightError("Cannot read the scope:\nSCOPE_ARGUMENTS x\u2028y")
        with mock.patch.object(ri, "working_scope", side_effect=refusal):
            self.assertEqual((1, "FAILED Cannot read the scope: SCOPE_ARGUMENTS x y\n", ""), self.run_main("scope"))

    def scope(self, cwd: Path, common: Path | None = None) -> list[str]:
        self.services = dataclasses.replace(self.services, cwd=lambda: cwd, git_common_dir=lambda _: common)
        code, out, err = self.run_main("scope")
        self.assertEqual((0, ""), (code, err))
        return out.splitlines()

    def test_a_checkout_git_cannot_read_fails_naming_git_instead_of_dropping_the_main_checkout(self) -> None:
        worktree = self.root / "a checkout"
        GitClient().output(["init", "--quiet", str(worktree)])
        (worktree / ".git" / "config").write_text("[core\nbogus\n", encoding="utf-8")
        self.services = dataclasses.replace(self.services, cwd=lambda: worktree)
        code, out, err = self.run_main("scope")
        self.assertEqual((1, ""), (code, err))
        lines = out.splitlines()
        self.assertEqual(1, len(lines), lines)
        self.assertTrue(lines[0].startswith(f"FAILED git could not read the checkout at {worktree.as_posix()}: "))
        self.assertIn("bad config line 1", lines[0])

    def test_a_directory_inside_a_checkout_names_its_repository_and_the_set_of_just_it(self) -> None:
        self.assertEqual(
            [
                "CURRENT_REPOSITORY owner/repo set=primary",
                'SCOPE_ARGUMENTS current --repository-set "primary"',
                "NO_PERIOD current",
                "DEFAULT_SET both owner/repo,owner/other",
                'SCOPE_ARGUMENTS default --repository-set "both"',
                "NO_PERIOD default",
            ],
            self.scope(self.checkouts / "repo" / "src"),
        )

    def test_each_choice_reports_with_the_reports_of_its_scope(self) -> None:
        # A repository a set holds alone reports with that set, one no set holds alone apart from every set, and the
        # default set where a report naming no scope does.
        cases = {
            "the set of just the repository": (self.checkouts / "repo", "current", ["--repository-set", "primary"]),
            "a repository no set holds alone": (
                self.checkouts / "repo" / "vendor" / "other",
                "current",
                ["--repository", "owner/other"],
            ),
            "the default set": (self.root / "elsewhere", "default", []),
        }
        for name, (cwd, choice, expected) in cases.items():
            with self.subTest(name):
                printed = [line for line in self.scope(cwd) if line.startswith(f"SCOPE_ARGUMENTS {choice} ")]
                self.assertEqual(1, len(printed), printed)
                arguments = shlex.split(printed[0].removeprefix(f"SCOPE_ARGUMENTS {choice} "))
                self.assertEqual(self.report(*expected)[0], self.report(*arguments)[0])

    def test_the_innermost_of_nested_checkouts_wins_and_names_no_set_when_none_holds_it_alone(self) -> None:
        self.assertEqual(
            ["CURRENT_REPOSITORY owner/other set=none", 'SCOPE_ARGUMENTS current --repository "owner/other"'],
            self.scope(self.checkouts / "repo" / "vendor" / "other")[:2],
        )

    def test_a_worktree_names_the_repository_of_its_main_checkout(self) -> None:
        worktree = self.root / "worktrees" / "repo" / "feature"
        self.assertEqual(
            "CURRENT_REPOSITORY owner/repo set=primary",
            self.scope(worktree, common=self.checkouts / "repo" / ".git")[0],
        )

    def test_a_common_directory_spelled_in_another_case_names_its_checkout_only_where_its_folder_folds_case(
        self,
    ) -> None:
        # git names the common directory as it was given, so on a folding file system .GIT is the checkout's.
        worktree = self.root / "worktrees" / "repo" / "feature"
        checkout = self.checkouts / "repo"
        for folds in (True, False):
            with self.subTest(folds=folds), mock.patch.dict(path_keys._FOLDS_CASE, {str(checkout): folds}):
                expected = "CURRENT_REPOSITORY owner/repo set=primary" if folds else "NO_CURRENT_REPOSITORY"
                self.assertEqual(expected, self.scope(worktree, common=checkout / ".GIT")[0])

    def test_a_directory_in_no_checkout_names_none(self) -> None:
        for name, cwd in (
            ("elsewhere", self.root / "elsewhere"),
            ("a sibling whose name starts the same", self.checkouts / "repository"),
        ):
            with self.subTest(name):
                self.assertEqual(
                    [
                        "NO_CURRENT_REPOSITORY",
                        "DEFAULT_SET both owner/repo,owner/other",
                        'SCOPE_ARGUMENTS default --repository-set "both"',
                        "NO_PERIOD default",
                    ],
                    self.scope(cwd),
                )
        self.assertEqual("NO_CURRENT_REPOSITORY", self.scope(self.root, common=self.root / "bare.git")[0])

    def recorded(self, set_name: str, *periods: tuple[str, str]) -> None:
        """A report of the set for each period, as `report` writes it."""
        for first, last in periods:
            code, out, err = self.run_main("report", "--start", first, "--end", last, "--repository-set", set_name)
            self.assertEqual((0, ""), (code, err), out)

    def test_each_choice_prints_its_latest_recorded_period_and_the_day_after_it(self) -> None:
        self.recorded("primary", ("2026-01-01", "2026-01-14"), ("2026-01-15", "2026-01-28"))
        self.recorded("both", ("2025-12-01", "2025-12-31"))
        self.assertEqual(
            [
                "CURRENT_REPOSITORY owner/repo set=primary",
                'SCOPE_ARGUMENTS current --repository-set "primary"',
                "LAST_PERIOD current 2026-01-15 2026-01-28",
                "NEXT_START current 2026-01-29",
                "DEFAULT_SET both owner/repo,owner/other",
                'SCOPE_ARGUMENTS default --repository-set "both"',
                "LAST_PERIOD default 2025-12-01 2025-12-31",
                "NEXT_START default 2026-01-01",
            ],
            self.scope(self.checkouts / "repo" / "src"),
        )

    def test_the_latest_period_is_the_one_ending_last_ties_to_the_earlier_start(self) -> None:
        self.recorded(
            "both",
            ("2026-01-01", "2026-01-31"),
            ("2026-01-20", "2026-01-31"),
            ("2026-01-10", "2026-01-25"),
            ("2026-02-01", "2026-02-10"),
        )
        # A folder that names no period, or holds no report, is no recorded period.
        (self.summary / "both" / "2026-03-01--2026-03-31").mkdir()
        (self.summary / "both" / "notes").mkdir()
        (self.summary / "both" / "notes" / "insights.json").write_text("{}", encoding="utf-8")
        self.assertEqual(
            ["LAST_PERIOD default 2026-02-01 2026-02-10", "NEXT_START default 2026-02-11"],
            self.scope(self.root / "elsewhere")[3:],
        )
        (self.summary / "both" / "2026-02-01--2026-02-10" / "insights.json").unlink()
        self.assertEqual(
            ["LAST_PERIOD default 2026-01-01 2026-01-31", "NEXT_START default 2026-02-01"],
            self.scope(self.root / "elsewhere")[3:],
        )

    def test_a_period_starting_last_but_ending_earlier_is_not_the_latest(self) -> None:
        self.recorded("both", ("2026-01-01", "2026-01-31"), ("2026-01-15", "2026-01-20"))
        self.assertEqual(
            ["LAST_PERIOD default 2026-01-01 2026-01-31", "NEXT_START default 2026-02-01"],
            self.scope(self.root / "elsewhere")[3:],
        )

    def test_a_current_repository_no_set_holds_alone_prints_the_period_of_its_own_report(self) -> None:
        # Its SCOPE_ARGUMENTS name it explicitly, so its period is that of the folder `report --repository` writes,
        # apart from every set, the set of both included.
        other = self.checkouts / "repo" / "vendor" / "other"
        self.recorded("both", ("2026-02-01", "2026-02-28"))
        self.assertEqual(["NO_PERIOD current"], self.scope(other)[2:3])
        self.commit("owner/other", 7, ["Correctness"])
        code, out, err = self.run_main(
            "report", "--start", "2026-01-01", "--end", "2026-01-31", "--repository", "owner/other"
        )
        self.assertEqual((0, ""), (code, err), out)
        self.assertEqual(
            [
                "CURRENT_REPOSITORY owner/other set=none",
                'SCOPE_ARGUMENTS current --repository "owner/other"',
                "LAST_PERIOD current 2026-01-01 2026-01-31",
                "NEXT_START current 2026-02-01",
            ],
            self.scope(other)[:4],
        )

    def test_a_named_scope_prints_only_the_period_of_the_folder_its_report_writes(self) -> None:
        # The repositories a report names explicitly are summarized apart from every set, so `scope` given them reads
        # the folder that report wrote.
        self.commit("owner/other", 7, ["Correctness"])
        code, out, err = self.run_main(
            "report", "--start", "2026-01-01", "--end", "2026-01-31", "--repository", "owner/other"
        )
        self.assertEqual((0, ""), (code, err), out)
        self.recorded("primary", ("2025-11-01", "2025-11-30"))
        cases = {
            "an explicit repository": (
                ["--repository", "owner/other"],
                "LAST_PERIOD named 2026-01-01 2026-01-31\nNEXT_START named 2026-02-01\n",
            ),
            "a set": (
                ["--repository-set", "primary"],
                "LAST_PERIOD named 2025-11-01 2025-11-30\nNEXT_START named 2025-12-01\n",
            ),
            "a set with no report": (["--repository-set", "both"], "NO_PERIOD named\n"),
            "two repositories, apart from the set of both": (
                ["--repository", "owner/repo", "--repository", "owner/other"],
                "NO_PERIOD named\n",
            ),
        }
        for name, (arguments, expected) in cases.items():
            with self.subTest(name):
                self.assertEqual((0, expected, ""), self.run_main("scope", *arguments))

    def test_a_named_scope_is_refused_as_the_report_refuses_it(self) -> None:
        for arguments, message in (
            (["--repository", "not a repository"], "Invalid repository identity: 'not a repository'"),
            (["--repository", "owner/repo", "--repository", "owner/repo"], "duplicates"),
            (["--repository-set", "missing"], "Unknown repository set: missing"),
        ):
            with self.subTest(arguments=arguments):
                self.assertFailed(self.run_main("scope", *arguments), message)
                report = self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31", *arguments)
                self.assertEqual(report, self.run_main("scope", *arguments))

    def test_a_period_covering_today_or_later_has_nothing_new_and_no_next_start(self) -> None:
        self.recorded("primary", ("2026-02-01", "2026-03-04"))
        self.assertEqual(["LAST_PERIOD named 2026-02-01 2026-03-04", "NEXT_START named 2026-03-05"], self.named())
        for end in ("2026-03-05", "2026-03-06", "9999-12-31"):
            with self.subTest(end):
                self.recorded("primary", ("2026-02-01", end))
                self.assertEqual([f"LAST_PERIOD named 2026-02-01 {end}", "NOTHING_NEW named"], self.named())

    def test_the_offered_start_is_one_a_report_through_today_takes_on_either_side_of_midnight(self) -> None:
        self.recorded("primary", ("2026-02-01", "2026-03-05"))
        for moment, expected in (
            ("2026-03-05T23:59:59+00:00", "NOTHING_NEW named"),
            ("2026-03-06T00:00:00+00:00", "NEXT_START named 2026-03-06"),
        ):
            self.at(moment)
            with self.subTest(moment):
                self.assertEqual(expected, self.named()[1])
        code, out, _ = self.run_main("report", "--start", "2026-03-06", "--repository-set", "primary")
        self.assertEqual(0, code, out)

    def test_a_review_recorded_after_a_report_on_its_last_day_has_that_day_offered_again(self) -> None:
        self.today("2026-01-31")
        self.commit("owner/repo", 7, ["Correctness"], reviewed_at="2026-01-31T09:00:00+00:00")
        self.recorded("primary", ("2026-01-01", "2026-01-31"))
        self.assertEqual(["LAST_PERIOD named 2026-01-01 2026-01-31", "NOTHING_NEW named"], self.named())
        # Committed after the report ran, though its review ended before the last one the report lists.
        self.commit("owner/repo", 8, ["Security"], reviewed_at="2026-01-31T08:00:00+00:00")
        for day in ("2026-01-31", "2026-02-03"):
            with self.subTest(day):
                self.today(day)
                self.assertEqual(
                    ["LAST_PERIOD named 2026-01-01 2026-01-31", "NEXT_START named 2026-01-31"], self.named()
                )
        self.recorded("primary", ("2026-01-31", "2026-02-03"))
        self.assertEqual(["LAST_PERIOD named 2026-01-31 2026-02-03", "NOTHING_NEW named"], self.named())
        self.today("2026-02-04")
        self.assertEqual("NEXT_START named 2026-02-04", self.named()[1])

    def test_a_review_recorded_after_a_report_whose_end_was_ahead_has_its_day_offered(self) -> None:
        self.today("2026-02-10")
        self.commit("owner/repo", 7, ["Correctness"], reviewed_at="2026-02-09T09:00:00+00:00")
        self.recorded("primary", ("2026-02-01", "2026-02-28"))
        for number, day in ((8, "2026-02-25"), (9, "2026-02-20")):
            self.commit("owner/repo", number, ["Security"], reviewed_at=f"{day}T09:00:00+00:00")
        self.today("2026-03-03")
        self.assertEqual(["LAST_PERIOD named 2026-02-01 2026-02-28", "NEXT_START named 2026-02-20"], self.named())

    def test_a_report_that_lists_no_review_covers_the_days_before_the_first_one_recorded_since(self) -> None:
        self.recorded("primary", ("2026-02-01", "2026-02-28"))
        self.assertEqual("NEXT_START named 2026-03-01", self.named()[1])
        self.commit("owner/repo", 8, ["Security"], reviewed_at="2026-02-12T09:00:00+00:00")
        self.assertEqual("NEXT_START named 2026-02-12", self.named()[1])
        self.commit("owner/repo", 9, ["Security"], reviewed_at="2026-02-01T09:00:00+00:00")
        self.assertEqual("NEXT_START named 2026-02-01", self.named()[1])

    def test_a_review_recorded_late_for_a_day_before_the_last_listed_one_names_the_period_to_run_again(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"], reviewed_at="2026-02-20T09:00:00+00:00")
        self.recorded("primary", ("2026-02-01", "2026-02-28"))
        complete = ["LAST_PERIOD named 2026-02-01 2026-02-28", "NEXT_START named 2026-03-01"]
        self.assertEqual(complete, self.named())
        for number in (8, 9):
            self.commit("owner/repo", number, ["Security"], reviewed_at="2026-02-19T09:00:00+00:00")
        self.assertEqual([*complete, "LATE_REVIEWS named 2026-02-01 2026-02-28 2"], self.named())
        self.recorded("primary", ("2026-02-01", "2026-02-28"))
        self.assertEqual(complete, self.named())

    def test_a_review_recorded_after_its_report_is_named_once_a_later_report_passed_its_day(self) -> None:
        # The state the offer of the day after a report left behind, and that of a report whose end was ahead.
        self.today("2026-02-04")
        self.commit("owner/repo", 7, ["Correctness"], reviewed_at="2026-01-31T09:00:00+00:00")
        self.recorded("primary", ("2026-01-01", "2026-01-31"))
        self.commit("owner/repo", 8, ["Security"], reviewed_at="2026-01-31T18:00:00+00:00")
        self.assertEqual(["LAST_PERIOD named 2026-01-01 2026-01-31", "NEXT_START named 2026-01-31"], self.named())
        self.recorded("primary", ("2026-02-01", "2026-02-03"))
        passed = ["LAST_PERIOD named 2026-02-01 2026-02-03", "NEXT_START named 2026-02-04"]
        late = "LATE_REVIEWS named 2026-01-01 2026-01-31 1"
        self.assertEqual([*passed, late], self.named())
        self.today("2026-02-03")
        self.assertEqual([passed[0], "NOTHING_NEW named", late], self.named())
        self.recorded("primary", ("2026-01-01", "2026-01-31"))
        self.assertEqual([passed[0], "NOTHING_NEW named"], self.named())

    def test_each_period_to_run_again_is_named_once_with_the_reviews_no_report_lists(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"], reviewed_at="2026-01-31T09:00:00+00:00")
        self.recorded(
            "primary", ("2026-01-15", "2026-01-31"), ("2026-02-10", "2026-02-28"), ("2026-01-01", "2026-01-31")
        )
        # In both January periods, in the days no report holds, before every period, and in February's.
        for number, day in ((8, "2026-01-20"), (9, "2026-02-05"), (10, "2025-12-20"), (11, "2026-02-12")):
            self.commit("owner/repo", number, ["Security"], reviewed_at=f"{day}T09:00:00+00:00")
        self.recorded("primary", ("2026-03-01", "2026-03-04"))
        self.assertEqual(
            [
                "LAST_PERIOD named 2026-03-01 2026-03-04",
                "NEXT_START named 2026-03-05",
                "LATE_REVIEWS named 2026-01-01 2026-01-31 1",
                "LATE_REVIEWS named 2026-02-10 2026-02-28 1",
            ],
            self.named(),
        )
        # One report of the two that hold the day lists the review, so it is in a report.
        self.recorded("primary", ("2026-01-15", "2026-01-31"))
        self.assertEqual("LATE_REVIEWS named 2026-02-10 2026-02-28 1", self.named()[2])

    def test_a_damaged_older_report_costs_the_late_reviews_line_alone_and_gives_its_reason(self) -> None:
        self.recorded("primary", ("2026-01-01", "2026-01-31"), ("2026-02-01", "2026-02-28"))
        path = self.summary / "primary" / "2026-01-01--2026-01-31" / "insights.json"
        path.write_text("{}", encoding="utf-8")
        self.assertEqual(
            [
                "LAST_PERIOD named 2026-02-01 2026-02-28",
                "NEXT_START named 2026-03-01",
                f"LATE_UNREADABLE named {path} is not a supported insights report",
            ],
            self.named(),
        )

    def test_a_report_whose_archive_is_absent_is_unreadable_never_nothing_new(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"], reviewed_at="2026-02-20T09:00:00+00:00")
        self.recorded("primary", ("2026-02-01", "2026-03-05"))
        self.assertEqual("NOTHING_NEW named", self.named()[1])
        shutil.rmtree(self.archive)
        lines = self.named()
        self.assertEqual(2, len(lines), lines)
        self.assertRegex(lines[1], "^PERIOD_UNREADABLE named .* was made from reviews of owner/repo, and the archive ")
        reason = lines[1].removeprefix("PERIOD_UNREADABLE named ")
        result = self.run_main("report", "--start", "2026-03-06", "--end", "2026-03-07", "--repository-set", "primary")
        self.assertEqual((1, f"FAILED {reason}\n", ""), result)

    def test_an_absent_folder_of_a_repository_the_scope_no_longer_holds_is_no_absent_archive(self) -> None:
        self.commit("owner/other", 7, ["Correctness"], reviewed_at="2026-02-20T09:00:00+00:00")
        self.recorded("both", ("2026-02-01", "2026-02-28"))
        config = json.loads(self.config_path.read_text(encoding="utf-8"))
        config["repository_sets"]["both"] = ["owner/repo"]
        write_config(config, self.config_path)
        shutil.rmtree(self.archive / "owner" / "other")
        self.assertEqual("NEXT_START named 2026-03-01", self.named("--repository-set", "both")[1])

    def test_another_report_that_covers_a_later_review_s_day_is_the_one_the_next_start_follows(self) -> None:
        self.commit("owner/repo", 7, ["Correctness"], reviewed_at="2026-01-10T09:00:00+00:00")
        self.recorded("primary", ("2026-01-01", "2026-02-28"))
        self.commit("owner/repo", 8, ["Security"], reviewed_at="2026-01-20T09:00:00+00:00")
        self.recorded("primary", ("2026-01-20", "2026-01-31"))
        self.assertEqual(["LAST_PERIOD named 2026-01-01 2026-02-28", "NEXT_START named 2026-02-01"], self.named())

    def test_an_unreadable_period_s_reason_is_printed_on_one_line(self) -> None:
        self.recorded("primary", ("2026-02-01", "2026-02-28"))
        with mock.patch.object(ri, "load_report", side_effect=ri.InsightError("Cannot read:\nNEXT_START x\u2028y")):
            self.assertEqual("PERIOD_UNREADABLE named Cannot read: NEXT_START x y", self.named()[1])

    def test_a_repository_the_report_was_not_made_of_or_the_scope_no_longer_holds_reopens_no_day(self) -> None:
        self.recorded("both", ("2026-02-01", "2026-02-28"))
        self.recorded("primary", ("2026-02-01", "2026-02-28"))
        self.commit("owner/other", 8, ["Security"], reviewed_at="2026-02-12T09:00:00+00:00")
        config = json.loads(self.config_path.read_text(encoding="utf-8"))
        config["repository_sets"] = {"primary": ["owner/repo", "owner/other"], "both": ["owner/repo"]}
        write_config(config, self.config_path)
        for name, why in (("primary", "added to the set since"), ("both", "taken out of the set since")):
            with self.subTest(why):
                self.assertEqual(["NEXT_START named 2026-03-01"], self.named("--repository-set", name)[1:])

    def test_a_choice_whose_period_cannot_be_read_says_why_and_the_other_choice_is_still_printed(self) -> None:
        self.recorded("primary", ("2026-02-01", "2026-02-28"))
        self.recorded("both", ("2026-02-01", "2026-02-28"))
        complete = ["LAST_PERIOD {0} 2026-02-01 2026-02-28", "NEXT_START {0} 2026-03-01"]

        def periods(unreadable: dict[str, str]) -> list[str]:
            return [
                line.format(choice)
                for choice in ("current", "default")
                for line in (
                    [complete[0], f"PERIOD_UNREADABLE {{0}} {unreadable[choice]}"] if choice in unreadable else complete
                )
            ]

        def printed() -> list[str]:
            kinds = ("LAST_PERIOD", "NEXT_START", "PERIOD_UNREADABLE", "NOTHING_NEW", "NO_PERIOD", "FAILED")
            return [line for line in self.scope(self.checkouts / "repo" / "src") if line.startswith(kinds)]

        def refused(repository_set: str) -> str:
            """The reason `report` prints for the set."""
            code, out, _ = self.run_main("report", "--start", "2026-03-01", "--repository-set", repository_set)
            self.assertEqual(1, code, out)
            return out.strip().removeprefix("FAILED ")

        def invalid(repository: str) -> Callable[[], None]:
            path = pull_directory(self.archive, repository, 9) / "review-v1.json"
            path.parent.mkdir(parents=True)
            path.write_text("{}", encoding="utf-8")
            path.with_suffix(".md").write_text("", encoding="utf-8")
            return lambda: shutil.rmtree(path.parent)

        def unsupported(set_name: str) -> Callable[[], None]:
            path = self.summary / set_name / "2026-02-01--2026-02-28" / "insights.json"
            written = path.read_bytes()
            path.write_text("{}", encoding="utf-8")
            return lambda: cast(None, path.write_bytes(written))

        self.assertEqual(periods({}), printed())
        cases: tuple[tuple[str, Callable[[str], Callable[[], None]], str, dict[str, str]], ...] = (
            ("a record only the default set holds", invalid, "owner/other", {"default": "both"}),
            ("a record both hold", invalid, "owner/repo", {"current": "primary", "default": "both"}),
            ("the default set's report", unsupported, "both", {"default": "both"}),
            ("the current repository's report", unsupported, "primary", {"current": "primary"}),
        )
        for name, harm, where, choices in cases:
            with self.subTest(name):
                restore = harm(where)
                reasons = {choice: refused(set_name) for choice, set_name in choices.items()}
                self.assertEqual(periods(reasons), printed())
                restore()
        self.assertEqual(periods({}), printed())

    def test_a_set_root_or_report_it_cannot_stat_fails_never_read_as_no_period(self) -> None:
        self.recorded("primary", ("2026-01-01", "2026-01-31"))
        self.services = dataclasses.replace(
            self.services, cwd=lambda: self.checkouts / "repo", git_common_dir=lambda _: None
        )
        for path in (self.summary / "primary", self.summary / "primary" / "2026-01-01--2026-01-31" / "insights.json"):
            # The line is the refused stat's own error, which quotes its file name as Python's repr does, doubling
            # each backslash of a Windows path.
            refused = str(PermissionError(errno.EACCES, "Permission denied", str(path)))
            with self.subTest(path=path.name), unstatable(path):
                self.assertEqual((1, f"FAILED {refused}\n", ""), self.run_main("scope", "--repository-set", "primary"))
                self.assertEqual((1, f"FAILED {refused}\n", ""), self.run_main("scope"))


class ReportPeriodTests(InsightFixture):
    """`report` names the days before its start that no recorded period of its set covers, and a synthesis staged with
    no earlier period to compare."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.commit("owner/repo", 7, ["Correctness"])  # in January, so a January report stages a synthesis

    def run_report(self, start: str, end: str) -> list[str]:
        code, out, err = self.run_main("report", "--start", start, "--end", end)
        self.assertEqual((0, ""), (code, err), out)
        return out.splitlines()

    def periods(self, lines: list[str]) -> list[str]:
        """The period lines, each with the line beside it: `GAP` follows `MARKDOWN`, and `NO_PREVIOUS_PERIOD`
        precedes `SYNTHESIS_PROMPT`."""
        shown = []
        for index, line in enumerate(lines):
            if line.startswith("GAP "):
                shown.append(f"{lines[index - 1].split(' ', 1)[0]} -> {line}")
            if line.startswith("NO_PREVIOUS_PERIOD "):
                shown.append(f"{line} -> {lines[index + 1].split(' ', 1)[0]}")
        return shown

    def test_the_first_report_of_a_set_has_no_gap_and_says_it_has_no_earlier_period(self) -> None:
        for run in ("first", "its own period written again, which is no earlier one"):
            with self.subTest(run):
                self.assertEqual(
                    ["NO_PREVIOUS_PERIOD no earlier period is recorded -> SYNTHESIS_PROMPT"],
                    self.periods(self.run_report("2026-01-01", "2026-01-31")),
                )

    def test_days_no_period_covers_before_the_start_are_a_gap(self) -> None:
        self.run_report("2025-12-01", "2025-12-10")
        self.assertEqual(
            [
                "MARKDOWN -> GAP 2025-12-11 2025-12-31",
                "NO_PREVIOUS_PERIOD the latest earlier period ends 2025-12-10, more than 7 days before 2026-01-01 "
                "-> SYNTHESIS_PROMPT",
            ],
            self.periods(self.run_report("2026-01-01", "2026-01-31")),
        )

    def test_an_earlier_period_eight_days_before_is_not_compared_and_seven_days_before_is(self) -> None:
        self.run_report("2025-12-01", "2025-12-24")
        self.assertEqual(
            [
                "MARKDOWN -> GAP 2025-12-25 2025-12-31",
                "NO_PREVIOUS_PERIOD the latest earlier period ends 2025-12-24, more than 7 days before 2026-01-01 "
                "-> SYNTHESIS_PROMPT",
            ],
            self.periods(self.run_report("2026-01-01", "2026-01-31")),
        )
        self.run_report("2025-12-01", "2025-12-25")
        self.assertEqual(
            ["MARKDOWN -> GAP 2025-12-26 2025-12-31"], self.periods(self.run_report("2026-01-01", "2026-01-31"))
        )

    def test_a_start_on_the_day_after_the_latest_period_has_no_gap(self) -> None:
        self.run_report("2025-12-01", "2025-12-31")
        self.assertEqual([], self.periods(self.run_report("2026-01-01", "2026-01-31")))

    def test_a_period_written_again_names_the_same_gap_before_it_and_none_of_its_own(self) -> None:
        self.run_report("2025-12-01", "2025-12-10")
        expected = [
            "MARKDOWN -> GAP 2025-12-11 2025-12-31",
            "NO_PREVIOUS_PERIOD the latest earlier period ends 2025-12-10, more than 7 days before 2026-01-01 "
            "-> SYNTHESIS_PROMPT",
        ]
        for run in ("first", "written again over its recorded period"):
            with self.subTest(run):
                self.assertEqual(expected, self.periods(self.run_report("2026-01-01", "2026-01-31")))

    def test_an_earlier_period_ending_on_the_start_day_covers_the_days_before_and_is_no_previous_period(self) -> None:
        self.run_report("2025-12-20", "2026-01-01")
        self.assertEqual(
            ["NO_PREVIOUS_PERIOD no earlier period is recorded -> SYNTHESIS_PROMPT"],
            self.periods(self.run_report("2026-01-01", "2026-01-31")),
        )

    def test_an_earlier_period_ending_two_days_before_the_start_leaves_a_one_day_gap(self) -> None:
        self.run_report("2025-12-01", "2025-12-30")
        self.assertEqual(
            ["MARKDOWN -> GAP 2025-12-31 2025-12-31"], self.periods(self.run_report("2026-01-01", "2026-01-31"))
        )

    def test_a_period_overlapping_the_days_before_the_start_covers_them(self) -> None:
        self.run_report("2025-12-01", "2025-12-10")
        self.run_report("2025-12-20", "2026-01-05")
        self.assertEqual(
            [
                "NO_PREVIOUS_PERIOD the latest earlier period ends 2025-12-10, more than 7 days before 2026-01-01 "
                "-> SYNTHESIS_PROMPT"
            ],
            self.periods(self.run_report("2026-01-01", "2026-01-31")),
        )

    def test_a_report_after_one_run_again_from_its_gap_is_compared_with_the_wider_one(self) -> None:
        self.commit("owner/repo", 8, ["Security"], reviewed_at="2025-12-20T09:00:00+00:00")
        self.commit("owner/repo", 9, ["Style"], reviewed_at="2026-02-02T09:00:00+00:00")
        self.run_report("2025-12-01", "2025-12-10")
        self.assertIn("GAP 2025-12-11 2026-01-09", self.run_report("2026-01-10", "2026-01-31"))
        self.run_report("2025-12-11", "2026-01-31")
        code, out, err = self.run_main("scope", "--repository-set", "both")
        self.assertEqual(
            (0, "LAST_PERIOD named 2025-12-11 2026-01-31\nNEXT_START named 2026-02-01\n", ""), (code, out, err)
        )
        self.run_report("2026-02-01", "2026-02-03")
        self.assertEqual(
            [("2025-12-11", "2026-01-31", {"Correctness": 1, "Security": 1})], self.previous("2026-02-01--2026-02-03")
        )

    def previous(self, name: str) -> list[tuple[str, str, dict[str, int]]]:
        """The period the report's synthesis input compares with."""
        written = self.summary / "both" / name / "synthesis-input.jsonl"
        lines = [json.loads(line) for line in written.read_text(encoding="utf-8").splitlines()]
        return [(line["start"], line["end"], line["category_counts"]) for line in lines if line["kind"] == "previous"]

    def test_a_day_reviewed_after_its_report_is_a_gap_and_a_report_from_it_keeps_the_comparison(self) -> None:
        self.run_report("2026-01-01", "2026-01-31")
        self.commit("owner/repo", 8, ["Security"], reviewed_at="2026-01-31T18:00:00+00:00")
        self.commit("owner/repo", 9, ["Style"], reviewed_at="2026-02-02T09:00:00+00:00")
        lines = self.run_report("2026-02-01", "2026-02-03")
        self.assertEqual(["MARKDOWN -> GAP 2026-01-31 2026-01-31"], self.periods(lines))
        for run in ("first", "written again"):
            with self.subTest(run):
                self.assertEqual([], self.periods(self.run_report("2026-01-31", "2026-02-03")))
                self.assertEqual(
                    [("2026-01-01", "2026-01-31", {"Correctness": 1})], self.previous("2026-01-31--2026-02-03")
                )

    def test_a_report_is_compared_with_the_one_that_covers_the_latest_day_not_the_one_that_ends_last(self) -> None:
        self.run_report("2026-01-01", "2026-01-31")
        self.commit("owner/repo", 8, ["Security"], reviewed_at="2026-01-16T09:00:00+00:00")
        self.commit("owner/repo", 9, ["Style"], reviewed_at="2026-01-22T09:00:00+00:00")
        self.run_report("2026-01-16", "2026-01-20")
        self.run_report("2026-01-21", "2026-02-03")
        self.assertEqual([("2026-01-16", "2026-01-20", {"Security": 1})], self.previous("2026-01-21--2026-02-03"))

    def test_a_report_is_never_its_own_previous_period(self) -> None:
        # Its first day was reviewed after it was made, so it covers no day, its first one included.
        self.run_report("2026-01-10", "2026-01-31")
        self.commit("owner/repo", 8, ["Security"], reviewed_at="2026-01-10T09:00:00+00:00")
        shutil.rmtree(pull_directory(self.archive, "owner/repo", 7))
        self.assertEqual(
            ["NO_PREVIOUS_PERIOD no earlier period is recorded -> SYNTHESIS_PROMPT"],
            self.periods(self.run_report("2026-01-10", "2026-01-31")),
        )
        self.assertEqual([], self.previous("2026-01-10--2026-01-31"))

    def test_an_earlier_report_that_cannot_be_read_fails_the_report_and_writes_nothing(self) -> None:
        self.run_report("2025-11-01", "2025-11-30")
        (self.summary / "both" / "2025-11-01--2025-11-30" / "insights.json").write_text("{}", encoding="utf-8")
        result = self.run_main("report", "--start", "2026-01-01", "--end", "2026-01-31")
        self.assertFailed(result, "is not a supported insights report")
        self.assertFalse((self.summary / "both" / "2026-01-01--2026-01-31" / "insights.json").exists())

    def test_a_skipped_synthesis_says_nothing_of_an_earlier_period(self) -> None:
        self.run_report("2026-01-01", "2026-01-31")
        # No finding and no flag in range: the synthesis is skipped, so no comparison was dropped.
        lines = self.run_report("2026-03-01", "2026-03-31")
        self.assertIn("SYNTHESIS skipped", lines)
        self.assertEqual(["MARKDOWN -> GAP 2026-02-01 2026-02-28"], self.periods(lines))
