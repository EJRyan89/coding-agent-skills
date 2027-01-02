"""prepare for a pull request over a limit of GitHub's diff endpoint: its diff from git in the checkout or from GitHub's
files API, a changed file GitHub gives no patch for, the refusal when neither source serves, and the record saying
which source it was."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import review_pipeline as rp
import review_runtime
import review_snapshot
from git_client import GitClient
from github_client import CommandResult
from review_archive import pull_directory
from review_documents import document_format
from review_github import GitHubClient, PullFiles
from review_specialists import LeftOut, build_plan, design_files, parse_unified_diff, patch_fingerprints
from snapshot_manifest import SNAPSHOT_EXTRACTED
from test_review_documents import paragraph, word_document
from test_review_pipeline import checked_run_list
from test_review_pipeline_prepare import (
    DIFF,
    HEAD_FILES,
    LINK_NOTE,
    NUMBER,
    REPOSITORY,
    SELECTOR,
    PrepareFixture,
    RecordingGitHub,
    git,
    request,
)
from test_review_runtime import CUT_REASON, LONG_OUTPUT
from unified_diff import read_files

# gh's answer to the diff of a pull request over the diff endpoint's file limit.
REFUSAL = CommandResult(
    1,
    "",
    "gh: Sorry, the diff exceeded the maximum number of files (300). Consider using 'List pull requests files' API "
    "or locally cloning the repository instead. (HTTP 406)",
)
DIFF_COMMAND = ("gh", "api", "-H", "Accept: application/vnd.github.diff", f"repos/{REPOSITORY}/pulls/{NUMBER}")
PULL_COMMAND = ("gh", "api", f"repos/{REPOSITORY}/pulls/{NUMBER}")
FILES_COMMAND = ("gh", "api", "--paginate", "--slurp", f"repos/{REPOSITORY}/pulls/{NUMBER}/files?per_page=100")
# The change DIFF makes, as GitHub's files API lists it, over two pages; GitHub names no file mode or base blob.
FILES = [
    [
        {
            "filename": "CLAUDE.md",
            "status": "added",
            "changes": 1,
            "additions": 1,
            "sha": "1" * 40,
            "patch": "@@ -0,0 +1 @@\n+Project notes",
        },
        {
            "filename": "app/cache",
            "status": "added",
            "changes": 1,
            "additions": 1,
            "sha": "2" * 40,
            "patch": "@@ -0,0 +1 @@\n+/opt/tool/cache\n\\ No newline at end of file",
        },
    ],
    [
        {
            "filename": "app/service.py",
            "status": "modified",
            "changes": 2,
            "additions": 2,
            "sha": "4" * 40,
            "patch": (
                "@@ -1,2 +1,4 @@\n def total(items):\n+    if not items:\n+        return 0\n     return sum(items)"
            ),
        }
    ],
]
FILES_NOTE = "GitHub's diff endpoint refuses a diff over 300 files, so the diff was read from GitHub's files API."
LOCAL_NOTE = (
    "GitHub's diff endpoint refuses a diff over 300 files, so the diff was read from git's diff in the checkout."
)
# The members of the head's tarball the change needs.
MEMBERS: list[tuple[str, bytes | str | None, str]] = [
    ("CLAUDE.md", HEAD_FILES["CLAUDE.md"].encode("utf-8"), "file"),
    ("app/service.py", HEAD_FILES["app/service.py"].encode("utf-8"), "file"),
    ("app/cache", "/opt/tool/cache", "symlink"),
]


class OverLimitGitHub(RecordingGitHub):
    """RecordingGitHub, whose diff GitHub's diff endpoint refuses over its file limit. The real reads then run, each
    gh command they make served from `served` and recorded in `commands`."""

    def __init__(self, head: str, base: str) -> None:
        super().__init__()
        self.github.runner = self._serve
        self.commands: list[tuple[str, ...]] = []
        self.pages: list[list[dict[str, Any]]] = FILES
        self.changed = 3
        self.served: dict[tuple[str, ...], CommandResult] = {
            DIFF_COMMAND: REFUSAL,
            ("gh", "api", f"repos/{REPOSITORY}/compare/{base}...{head}?per_page=1"): CommandResult(
                0, json.dumps({"merge_base_commit": {"sha": base}}), ""
            ),
        }
        self.head = head

    def _serve(self, arguments: Sequence[str]) -> CommandResult:
        command = tuple(arguments)
        self.commands.append(command)
        if command == PULL_COMMAND:
            return CommandResult(0, json.dumps({"changed_files": self.changed, "head": {"sha": self.head}}), "")
        if command == FILES_COMMAND:
            return CommandResult(0, json.dumps(self.pages), "")
        if command not in self.served:
            raise AssertionError(f"unexpected gh call: {list(arguments)}")
        return self.served[command]

    @override
    def get_pull_diff(self, repository: str, number: int) -> tuple[str, int]:
        self.calls.append(("get_pull_diff", repository, number))
        return GitHubClient.get_pull_diff(self, repository, number)

    @override
    def list_pull_files(self, repository: str, number: int) -> PullFiles:
        self.calls.append(("list_pull_files", repository, number))
        return super().list_pull_files(repository, number)


class LargeChangeFixture(PrepareFixture):
    @override
    def setUp(self) -> None:
        super().setUp()
        self.over = OverLimitGitHub(self.head, self.base)
        self.over.pulls = self.github.pulls
        self.services.github = self.over

    def main_prepare(self) -> str:
        """What `prepare` prints for the pull request, its run list's line left off, once it has failed."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = rp.main(["--config", str(self.config_path), "prepare", "--pull", SELECTOR], services=self.services)
        self.assertEqual((1, ""), (code, err.getvalue()))
        return checked_run_list(self, ["prepare"], out.getvalue())


class FilesApiTests(LargeChangeFixture):
    """Without a checkout, GitHub's files API serves the change, every page of it."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.configure(checkout=False)
        self.tarball.members = list(MEMBERS)

    def test_a_change_over_the_limit_is_prepared_from_the_files_api_as_the_diff_endpoint_would_prepare_it(self) -> None:
        self.services.github = self.github  # the diff endpoint serves the change, as below the limit
        within, _ = self.prepare(run_directory=self.root / "within")
        expected = self.normalize(json.loads((self.root / "within" / "request.json").read_text(encoding="utf-8")))
        self.services.github = self.over
        result, printed = self.prepare()
        self.assertEqual("", printed)
        self.assertEqual([FILES_NOTE, LINK_NOTE], result["notes"])
        self.assertEqual({"source": "files-api", "limit": "300 files"}, result["snapshot"]["diff"])
        self.assertNotIn("diff", within["snapshot"])
        # The same request, coverage included, for the same change, but for where the run is.
        self.assertEqual(
            json.loads(json.dumps(expected).replace("<root>/within", "<root>/run")), self.json_file("request.json")
        )
        self.assertEqual(
            self.text_file("work/generic-review.files.txt"),
            (self.root / "within" / "work" / "generic-review.files.txt").read_text(encoding="utf-8"),
        )
        served = parse_unified_diff((self.run_dir / "diff.patch").read_text(encoding="utf-8"))
        self.assertEqual(
            {path: entry["added"] for path, entry in parse_unified_diff(DIFF).items()},
            {path: entry["added"] for path, entry in served.items()},
        )
        self.assertEqual(
            [
                ("get_pull", REPOSITORY, NUMBER),
                ("get_pull_diff", REPOSITORY, NUMBER),
                ("list_pull_files", REPOSITORY, NUMBER),
                ("get_pull", REPOSITORY, NUMBER),
                ("list_open_review_threads", REPOSITORY, NUMBER),
                ("list_checks_without_runs", REPOSITORY),
                ("list_check_runs", REPOSITORY),
            ],
            self.over.calls,
        )
        self.assertEqual([DIFF_COMMAND, PULL_COMMAND, FILES_COMMAND], self.over.commands)

    def test_the_files_api_s_diff_is_git_s_form_of_each_entry(self) -> None:
        self.over.pages = [
            [
                *FILES[0],
                # A binary file, an empty one, a pure rename with a name git quotes, and a deletion.
                {"filename": "assets/logo.png", "status": "added", "changes": 0, "sha": "5" * 40},
                {
                    "filename": "app/__init__.py",
                    "status": "added",
                    "changes": 0,
                    "sha": "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391",
                },
                {
                    "filename": "docs/résumé b.md",
                    "previous_filename": "docs/old.md",
                    "status": "renamed",
                    "changes": 0,
                    "sha": "6" * 40,
                },
                {
                    "filename": "docs/gone.md",
                    "status": "removed",
                    "changes": 1,
                    "sha": "7" * 40,
                    "patch": "@@ -1 +0,0 @@\n-Gone",
                },
            ],
            FILES[1],
        ]
        self.over.changed = 7
        self.tarball.members = [
            *MEMBERS,
            ("assets/logo.png", b"\x89PNG\0data", "file"),
            ("app/__init__.py", b"", "file"),
            ("docs/résumé b.md", b"Notes\n", "file"),
        ]
        self.prepare()
        self.assertEqual(
            "diff --git a/CLAUDE.md b/CLAUDE.md\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/CLAUDE.md\n"
            "@@ -0,0 +1 @@\n"
            "+Project notes\n"
            "diff --git a/app/cache b/app/cache\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/app/cache\n"
            "@@ -0,0 +1 @@\n"
            "+/opt/tool/cache\n"
            "\\ No newline at end of file\n"
            "diff --git a/assets/logo.png b/assets/logo.png\n"
            "new file mode 100644\n"
            "Binary files /dev/null and b/assets/logo.png differ\n"
            "diff --git a/app/__init__.py b/app/__init__.py\n"
            "new file mode 100644\n"
            'diff --git a/docs/old.md "b/docs/r\\303\\251sum\\303\\251 b.md"\n'
            "rename from docs/old.md\n"
            'rename to "docs/r\\303\\251sum\\303\\251 b.md"\n'
            "diff --git a/docs/gone.md b/docs/gone.md\n"
            "deleted file mode 100644\n"
            "--- a/docs/gone.md\n"
            "+++ /dev/null\n"
            "@@ -1 +0,0 @@\n"
            "-Gone\n"
            "diff --git a/app/service.py b/app/service.py\n"
            "--- a/app/service.py\n"
            "+++ b/app/service.py\n"
            "@@ -1,2 +1,4 @@\n"
            " def total(items):\n"
            "+    if not items:\n"
            "+        return 0\n"
            "     return sum(items)\n",
            (self.run_dir / "diff.patch").read_text(encoding="utf-8"),
        )
        # A binary of a type the review does not read is named as unreviewed, as from the diff endpoint, and its facts
        # read its change from the diff the files endpoint's entries make.
        self.assertEqual(
            {
                "unavailable_sources": [],
                "unreviewed_files": {"assets/logo.png": ".png"},
                "binary_facts": {
                    "assets/logo.png": {
                        "change": "added",
                        "references": [],
                        "references_unnamed": 0,
                        "references_complete": True,
                        "deleted_earlier": {"state": "no", "detail": ""},
                    }
                },
            },
            self.json_file("request.json")["coverage"],
        )
        self.assertEqual(
            [
                "CLAUDE.md",
                "app/cache",
                "assets/logo.png",
                "app/__init__.py",
                "docs/résumé b.md",
                "docs/gone.md",
                "app/service.py",
            ],
            list(parse_unified_diff((self.run_dir / "diff.patch").read_text(encoding="utf-8"))),
        )

    def test_a_changed_file_github_gives_no_patch_for_is_a_coverage_gap_and_noted(self) -> None:
        service = {key: value for key, value in FILES[1][0].items() if key != "patch"}
        self.over.pages = [FILES[0], [service]]
        with mock.patch("review_pipeline.build_plan", wraps=build_plan) as planned:
            result, _ = self.prepare()
        # The lines GitHub counts for the file reach the plan, which sizes a specialist's effort with them.
        self.assertEqual({"app/service.py": 2}, planned.call_args.kwargs["omitted"])
        self.assertIn(
            "diff --git a/app/service.py b/app/service.py\n", (self.run_dir / "diff.patch").read_text(encoding="utf-8")
        )
        self.assertEqual(
            {
                "unavailable_sources": ["app/service.py"],
                "unavailable_reasons": {"app/service.py": "patch-left-out"},
                "unreviewed_files": {},
            },
            self.json_file("request.json")["coverage"],
        )
        self.assertEqual(
            [
                FILES_NOTE,
                LINK_NOTE,
                "Not reviewed in full: 1 changed file whose patch GitHub's files API leaves out, as it does for a diff "
                'too large to show, recorded as unavailable sources: "app/service.py".',
            ],
            result["notes"],
        )

    def test_a_new_file_github_gives_no_patch_for_is_no_caller_the_base_already_had(self) -> None:
        service = {**FILES[1][0], "patch": str(FILES[1][0]["patch"]).replace(" @@\n", " @@ def total(items):\n", 1)}
        unpatched = {key: value for key, value in FILES[1][0].items() if key != "patch"}
        added = {**unpatched, "filename": "app/new_report.py", "status": "added", "sha": "7" * 40}
        copied = {**added, "filename": "app/copied.py", "status": "copied", "previous_filename": "app/old.py"}
        changed = {**unpatched, "filename": "app/report.py", "sha": "8" * 40}
        self.over.pages = [FILES[0], [service, added, copied, changed]]
        self.over.changed = 6
        calls = b"from app.service import total\n"
        callers = [(f"app/{name}.py", calls, "file") for name in ("new_report", "copied", "report")]
        self.tarball.members = [*MEMBERS, *callers]
        self.prepare()
        [lead] = self.json_file("request.json")["shared_path_leads"]["leads"]
        self.assertEqual(
            (1, [{"path": "app/report.py", "line": 1}]),
            (lead["callers"], lead["caller_locations"]),
            "only the file the change modifies was there before it",
        )

    def test_a_block_says_its_patch_was_left_out_only_where_github_counts_changed_lines(self) -> None:
        def entry(status: str, path: str, changes: int, **more: str) -> dict[str, Any]:
            listed = {"previous_filename": None, "patch": None, "sha": "4" * 40, "additions": changes}
            return {**listed, "filename": path, "status": status, "changes": changes, **more}

        note = "GitHub gives no patch for this file's changed lines\n"
        before = {"previous_filename": "app/old.py"}
        for listed, left_out in (
            (entry("modified", "app/large.py", 900), True),
            (entry("added", "app/large.py", 900), True),
            (entry("removed", "app/large.py", 900), True),
            (entry("renamed", "app/large.py", 900, **before), True),
            (entry("copied", "app/large.py", 900, **before), True),
            (entry("modified", "docs/plan.docx", 900), True),
            (entry("modified", "app/small.py", 1, patch="@@ -1 +1 @@\n-a\n+b"), False),
            (entry("changed", "app/mode.py", 0), False),
            (entry("added", "app/empty.py", 0, sha="e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"), False),
            (entry("renamed", "app/moved.py", 0, **before), False),
            (entry("copied", "app/copied.py", 0, **before), False),
            (entry("modified", "app/logo.png", 0), False),
            # A PDF takes git's binary line, whose text the review extracts in its place.
            (entry("modified", "docs/plan.pdf", 900), False),
        ):
            with self.subTest(status=listed["status"], path=listed["filename"], changes=listed["changes"]):
                text, _ = review_snapshot.files_diff([listed])
                self.assertEqual(left_out, text.endswith("\n" + note), text)
                [file], refused = read_files(text, self.root)
                given = (*listed["patch"].split("\n"), "") if listed["patch"] else ()
                self.assertEqual(([], left_out, given), (refused, file.left_out, file.lines))
                self.assertEqual([listed["filename"]], list(parse_unified_diff(text)))

    def test_a_copied_file_github_gives_no_patch_for_is_read_by_its_new_name(self) -> None:
        # Names of different lengths leave the block's `diff --git` line ambiguous, so only its copy lines name it.
        # A copy whose change GitHub leaves out stays unread and is named, as any file with a left-out patch is.
        copied = {"previous_filename": "app/a.py", "status": "copied", "sha": "8" * 40}
        self.over.pages = [
            [
                *FILES[0],
                {**copied, "filename": "app/longer_name.py", "changes": 0, "additions": 0},
                {**copied, "filename": "app/copied_and_large.py", "changes": 900, "additions": 900},
            ],
            FILES[1],
        ]
        self.over.changed = 5
        self.tarball.members = [
            *MEMBERS,
            ("app/longer_name.py", b"VALUE = 1\n", "file"),
            ("app/copied_and_large.py", b"VALUE = 2\n", "file"),
        ]
        result, printed = self.prepare()
        self.assertEqual("", printed)
        diff = (self.run_dir / "diff.patch").read_text(encoding="utf-8")
        self.assertIn(
            "diff --git a/app/a.py b/app/longer_name.py\ncopy from app/a.py\ncopy to app/longer_name.py\n"
            "diff --git a/app/a.py b/app/copied_and_large.py\ncopy from app/a.py\ncopy to app/copied_and_large.py\n",
            diff,
        )
        self.assertEqual(
            ["CLAUDE.md", "app/cache", "app/longer_name.py", "app/copied_and_large.py", "app/service.py"],
            list(parse_unified_diff(diff)),
        )
        self.assertEqual(
            {
                "unavailable_sources": ["app/copied_and_large.py"],
                "unavailable_reasons": {"app/copied_and_large.py": "patch-left-out"},
                "unreviewed_files": {},
            },
            self.json_file("request.json")["coverage"],
        )
        self.assertEqual(900, result["patches"]["app/copied_and_large.py"]["lines"])

    def test_a_renamed_or_copied_document_github_gives_no_patch_for_is_extracted_or_its_base_named(self) -> None:
        # GitHub lists a binary rename or copy with no patch and no changed line, whether or not its bytes changed.
        # A document's block takes git's binary line, so its text is given: a rename's base, which the listing names
        # no blob for, is named as not extracted and leaves the rename a gap, as a modified document's does; a copy is
        # an added document, as the checkout's diff, detecting no copy, gives it, and its text is its whole change. A
        # renamed binary of a type the review does not read is still named unreviewed, which the snapshot finds by its
        # bytes, not by the diff's binary line.
        moved = {"changes": 0, "additions": 0, "sha": "8" * 40}
        self.over.pages = [
            [
                *FILES[0],
                {**moved, "filename": "docs/design.docx", "previous_filename": "docs/d.docx", "status": "renamed"},
                {**moved, "filename": "docs/new_design.docx", "previous_filename": "docs/d.docx", "status": "copied"},
                {**moved, "filename": "assets/logo2.png", "previous_filename": "assets/logo.png", "status": "renamed"},
            ],
            FILES[1],
        ]
        self.over.changed = 6
        self.tarball.members = [
            *MEMBERS,
            ("docs/design.docx", word_document(paragraph("Renamed text.")), "file"),
            ("docs/new_design.docx", word_document(paragraph("Copied text.")), "file"),
            ("assets/logo2.png", b"\x89PNG\0data", "file"),
        ]
        result, printed = self.prepare()
        self.assertEqual("", printed)
        diff = (self.run_dir / "diff.patch").read_text(encoding="utf-8")
        parsed = parse_unified_diff(diff)
        self.assertEqual(
            {"docs/design.docx": {1: "[P1] Renamed text."}, "docs/new_design.docx": {1: "[P1] Copied text."}},
            {path: parsed[path]["added"] for path in ("docs/design.docx", "docs/new_design.docx")},
        )
        self.assertIn("--- a/docs/d.docx\n+++ b/docs/design.docx\n", diff)
        self.assertIn("embedded objects and files\n--- /dev/null\n+++ b/docs/new_design.docx\n", diff)
        self.assertIn(
            "diff --git a/assets/logo.png b/assets/logo2.png\nrename from assets/logo.png\nrename to assets/logo2.png\n"
            "diff --git",
            diff,
        )
        self.assertIn(
            'The base version of document "docs/design.docx" could not be extracted (its diff names no base blob).',
            result["notes"],
        )
        self.assertNotIn('new_design.docx" could not be extracted', "\n".join(result["notes"]))
        self.assertEqual(
            {
                "unavailable_sources": ["docs/design.docx"],
                "unavailable_reasons": {"docs/design.docx": "patch-left-out"},
                "unreviewed_files": {"assets/logo2.png": ".png"},
                "binary_facts": {
                    "assets/logo2.png": {
                        "change": "renamed",
                        "renamed_from": "assets/logo.png",
                        "references": [],
                        "references_unnamed": 0,
                        "references_complete": True,
                    }
                },
            },
            self.json_file("request.json")["coverage"],
        )

    def test_the_files_api_s_binary_line_is_written_for_a_renamed_or_copied_document_alone(self) -> None:
        # The issue's reproduction: a modified document's block names it binary, and so now does a renamed or a
        # copied one's, while a renamed file that is no document, which may be text unchanged, takes none.
        def block(status: str, path: str) -> str:
            entry = {
                "filename": path,
                "previous_filename": None if status == "modified" else "docs/d" + path[path.rindex(".") :],
                "status": status,
                "patch": None,
                "changes": 0,
                "additions": 0,
                "sha": "1" * 40,
            }
            text, _ = review_snapshot.files_diff([entry])
            return str(parse_unified_diff(text)[path]["block"])

        for status in ("modified", "renamed", "copied"):
            for path in ("docs/new_design.docx", "docs/new_design.pdf"):
                with self.subTest(status=status, path=path):
                    form = document_format(path)
                    self.assertIsNotNone(form)
                    self.assertIsNotNone(review_snapshot._document_block(block(status, path), str(form)))
        self.assertNotIn("Binary files", block("renamed", "docs/new_name.md"))
        self.assertNotIn("Binary files", block("copied", "docs/new_name.md"))

    def test_a_pdf_whose_patch_github_leaves_out_takes_the_binary_line_and_is_still_left_out(self) -> None:
        # A PDF with no NUL byte is text to GitHub, which counts its changed lines, but no reviewer reads its bytes: the
        # snapshot extracts it. Whether its text can stand for its patch is known only once it is extracted.
        entry = {"previous_filename": None, "patch": None, "changes": 900, "additions": 600, "sha": "1" * 40}
        for status in ("added", "modified", "removed", "changed"):
            with self.subTest(status=status):
                text, omitted = review_snapshot.files_diff(
                    [{**entry, "filename": name, "status": status} for name in ("docs/spec.pdf", "docs/spec.md")]
                )
                self.assertEqual({"docs/spec.pdf": 600, "docs/spec.md": 600}, omitted)
                blocks = parse_unified_diff(text)
                self.assertIsNotNone(review_snapshot._document_block(blocks["docs/spec.pdf"]["block"], "pdf"))
                self.assertNotIn("Binary files", blocks["docs/spec.md"]["block"])

    def test_a_document_listed_with_no_patch_and_no_changed_line_is_left_out_unless_it_is_an_empty_file(self) -> None:
        # GitHub lists a binary with no changed line, whether or not its bytes changed. A head blob of an empty file
        # says a document changed in place lost its text, and any other listed so never had any.
        empty = min(review_snapshot.EMPTY_BLOBS, key=len)
        lost = ("modified", "changed")
        for name in ("docs/spec.pdf", "docs/spec.docx", "docs/image.png"):
            for status in ("added", "modified", "removed", "renamed", "copied", "changed", "unchanged"):
                for blob in ("1" * 40, empty):
                    previous = f"docs/before{Path(name).suffix}" if status in ("renamed", "copied") else None
                    entry = {"filename": name, "previous_filename": previous, "status": status, "sha": blob}
                    text, omitted = review_snapshot.files_diff([{**entry, "patch": None, "changes": 0, "additions": 0}])
                    left_out = not name.endswith(".png") and (
                        status in lost if blob == empty else status != "unchanged"
                    )
                    with self.subTest(name=name, status=status, empty=blob == empty):
                        self.assertEqual({name: 0 if status == "removed" else None} if left_out else {}, omitted)
                        if left_out:
                            block = parse_unified_diff(text)[name]["block"]
                            form = str(document_format(name))
                            self.assertIsNotNone(review_snapshot._document_block(block, form))

    def test_a_document_is_given_whole_only_when_its_text_is_held_on_every_side_of_its_change(self) -> None:
        path = "docs/spec.pdf"
        source = self.root / "sides source"
        held = source / review_runtime.held_path(path, "pdf")
        held.parent.mkdir(parents=True)
        index = "index 1234567..89abcde 100644\n"
        old, new = f"a/{path}", f"b/{path}"
        with mock.patch.object(review_snapshot, "extract", lambda form, content: content):
            for form, header, sides, base, head, whole in (
                ("both sides", index, (old, new), b"[p1 l1] Old\n", "[p1 l1] New\n", True),
                ("base with no text", index, (old, new), b"", "[p1 l1] New\n", False),
                ("base too large", index, (old, new), None, "[p1 l1] New\n", False),
                ("base not named", "", (old, new), b"[p1 l1] Old\n", "[p1 l1] New\n", False),
                ("head with no text", index, (old, new), b"[p1 l1] Old\n", "", False),
                ("added", "new file mode 100644\n", ("/dev/null", new), None, "[p1 l1] New\n", True),
                ("added with no text", "new file mode 100644\n", ("/dev/null", new), None, "", False),
                ("deleted", f"deleted file mode 100644\n{index}", (old, "/dev/null"), b"[p1 l1] Old\n", None, True),
                ("deleted, base not named", "deleted file mode 100644\n", (old, "/dev/null"), None, None, False),
            ):
                with self.subTest(form=form):
                    held.write_text(head or "", encoding="utf-8")
                    block = f"diff --git {old} {new}\n{header}Binary files {sides[0]} and {sides[1]} differ\n"
                    diff_path = self.root / "sides.patch"
                    diff_path.write_text(block, encoding="utf-8")
                    parsed = parse_unified_diff(block)
                    result = review_snapshot._document_diffs(
                        diff_path,
                        parsed,
                        {SNAPSHOT_EXTRACTED: {} if head is None else {path: "pdf"}},
                        source,
                        lambda *_, content=base: content,
                        [],
                        patch_fingerprints(parsed),
                        [path],
                    )
                    self.assertEqual({path} if whole else set(), set() if result is None else result.whole)
                    # A block with no text to show stays as GitHub's listing gave it.
                    self.assertEqual(not base and not head, diff_path.read_text(encoding="utf-8") == block)

    def test_a_copied_file_the_files_api_lists_is_a_new_file_to_the_design_pass_as_an_added_one_is(self) -> None:
        # The checkout's diff detects no copy, so it gives the same file as added, which the design pass selects.
        selecting = {"design_pass": {"include": [r"\.docx$"], "exclude": []}}
        for status in ("added", "copied"):
            entry = {
                "filename": "docs/new_design.docx",
                "previous_filename": "docs/d.docx" if status == "copied" else None,
                "status": status,
                "patch": None,
                "changes": 0,
                "additions": 0,
                "sha": "1" * 40,
            }
            with self.subTest(status=status):
                diff = parse_unified_diff(review_snapshot.files_diff([entry])[0])
                self.assertEqual(["docs/new_design.docx"], design_files(selecting, diff))

    def left_out_service(self, blob: str | None) -> None:
        """List app/service.py as GitHub lists a change too large to show: no patch, 900 changed lines, 600 of them
        added, and `blob` as its head blob."""
        service = {key: value for key, value in FILES[1][0].items() if key != "patch"}
        self.over.pages = [FILES[0], [{**service, "changes": 900, "additions": 600, "sha": blob}]]

    def test_a_left_out_file_is_fingerprinted_by_its_head_blob_and_counts_so_a_re_review_sees_its_change(self) -> None:
        # The other two files are unchanged since version 1; app/service.py's 900 lines are past half the change.
        unchanged = patch_fingerprints(
            parse_unified_diff(
                review_snapshot.files_diff([{"previous_filename": None, **entry} for entry in FILES[0]])[0]
            )
        )
        recorded = hashlib.sha256(f"omitted blob {'4' * 40} changes 900 additions 600".encode()).hexdigest()
        header_only = hashlib.sha256(b"").hexdigest()  # what a record before this fingerprinted the header alone as
        for title, earlier, blob, used, differs in (
            ("the same head blob and counts", recorded, "4" * 40, "incremental", (0, 0)),
            ("a new head blob", recorded, "5" * 40, "full", (1, 900)),
            ("a record from before, of the header alone", header_only, "4" * 40, "full", (1, 900)),
            ("no head blob", recorded, None, "full", (1, 900)),
        ):
            with self.subTest(title):
                shutil.rmtree(pull_directory(self.archive, REPOSITORY, NUMBER), ignore_errors=True)
                self.seed_review(patches={**unchanged, "app/service.py": {"sha256": earlier, "lines": 900}})
                self.left_out_service(blob)
                result, _ = self.prepare(re_review=True, scope="auto", run_directory=self.root / title)
                scope = result["scope"]
                self.assertEqual(
                    (used, *differs, 3, 902),
                    (
                        scope["used"],
                        scope["files_changed"],
                        scope["lines_changed"],
                        scope["files_total"],
                        scope["lines_total"],
                    ),
                )
                self.assertEqual(900, result["patches"]["app/service.py"]["lines"])
                if blob is not None:
                    self.assertEqual(
                        hashlib.sha256(f"omitted blob {blob} changes 900 additions 600".encode()).hexdigest(),
                        result["patches"]["app/service.py"]["sha256"],
                    )

    def test_a_binary_the_files_api_lists_is_fingerprinted_by_its_head_blob(self) -> None:
        # GitHub leaves a binary's patch out too, with no changed line, and the listing names no base blob, so its
        # block is git's header and binary line alone, the same on every head: its head blob stands for its content.
        self.tarball.members = [*MEMBERS, ("assets/logo.png", b"\x89PNG\0data", "file")]
        self.over.changed = 4
        fingerprints: list[dict[str, Any]] = []
        for index, blob in enumerate(("5" * 40, "5" * 40, "8" * 40, None, None)):
            logo = {"filename": "assets/logo.png", "status": "modified", "changes": 0, "additions": 0, "sha": blob}
            self.over.pages = [[*FILES[0], logo], FILES[1]]
            result, _ = self.prepare(run_directory=self.root / f"run {index}")
            fingerprints.append(result["patches"]["assets/logo.png"])
        spelled = (
            "Binary files a/assets/logo.png and b/assets/logo.png differ\n"
            f"omitted blob {'5' * 40} changes 0 additions 0"
        )
        self.assertEqual({"sha256": hashlib.sha256(spelled.encode("utf-8")).hexdigest(), "lines": 0}, fingerprints[0])
        self.assertEqual(fingerprints[0], fingerprints[1], "the same head blob")
        self.assertNotEqual(fingerprints[0]["sha256"], fingerprints[2]["sha256"], "a new head blob")
        # With no head blob, nothing stands for its content: it matches no fingerprint, its own included, so the five
        # hold four, the first two being one.
        self.assertEqual(4, len({entry["sha256"] for entry in fingerprints}))

    def test_a_removed_binary_the_files_api_lists_is_fingerprinted_without_its_base_blob(self) -> None:
        # For a removed file GitHub's `sha` is the blob being deleted, its base side, so a fixed marker stands in for
        # the head blob it has none of: a base merge that edits the file upstream leaves its fingerprint as it was.
        self.over.changed = 4
        fingerprints: list[dict[str, Any]] = []
        for index, blob in enumerate(("5" * 40, "8" * 40, None)):
            logo = {"filename": "assets/logo.png", "status": "removed", "changes": 0, "additions": 0, "sha": blob}
            self.over.pages = [[*FILES[0], logo], FILES[1]]
            result, _ = self.prepare(run_directory=self.root / f"run {index}")
            fingerprints.append(result["patches"]["assets/logo.png"])
        spelled = (
            "deleted file mode 100644\nBinary files a/assets/logo.png and /dev/null differ\n"
            f"omitted blob {'0' * 40} changes 0 additions 0"
        )
        self.assertEqual({"sha256": hashlib.sha256(spelled.encode("utf-8")).hexdigest(), "lines": 0}, fingerprints[0])
        self.assertEqual(fingerprints[0], fingerprints[1], "a new base blob")
        self.assertEqual(fingerprints[0], fingerprints[2], "no base blob")

    def test_a_document_s_rewritten_diff_keeps_a_left_out_file_s_fingerprint(self) -> None:
        # An added Word document's diff is rewritten as its extracted text, and fingerprinted again from its new block;
        # every other file keeps the fingerprint the diff gave it, a left-out file's head blob and counts included,
        # which the rewritten diff's header-only block could not give again.
        held = review_runtime.held_path("docs/design.docx", "docx")
        source = self.root / "documents source"
        (source / Path(held).parent).mkdir(parents=True)
        (source / held).write_text("[P1] Scope\n", encoding="utf-8")
        diff_path = self.root / "documents.patch"
        diff_path.write_text(
            "diff --git a/docs/design.docx b/docs/design.docx\nnew file mode 100644\nindex 0000000..1234567\n"
            "Binary files /dev/null and b/docs/design.docx differ\ndiff --git a/app/big.py b/app/big.py\n",
            encoding="utf-8",
        )
        parsed = parse_unified_diff(diff_path.read_text(encoding="utf-8"))
        given = patch_fingerprints(parsed, {"app/big.py": LeftOut("4" * 40, 900, 600)})
        snapshot = {SNAPSHOT_EXTRACTED: {"docs/design.docx": held}}

        def unread(path: str, blob: str) -> bytes | None:
            raise AssertionError("an added document has no base to read")

        result = review_snapshot._document_diffs(diff_path, parsed, snapshot, source, unread, [], given)
        assert result is not None
        rewritten = patch_fingerprints(parse_unified_diff(diff_path.read_text(encoding="utf-8")))
        recorded = hashlib.sha256(f"omitted blob {'4' * 40} changes 900 additions 600".encode()).hexdigest()
        self.assertEqual({"sha256": recorded, "lines": 900}, result[1]["app/big.py"])
        self.assertEqual(rewritten["docs/design.docx"], result[1]["docs/design.docx"])
        self.assertNotEqual(given["docs/design.docx"], result[1]["docs/design.docx"])

    def test_a_held_file_s_note_ends_each_kind_of_header_git_writes(self) -> None:
        # A file git takes for binary, as a `binary` attribute makes it, has no `---` line: its header ends at the
        # line that says so, in either form, and the note goes before that line.
        header = "diff --git a/.claude/a.py b/.claude/a.py\nindex 1234567..89abcde 100644\n"
        for end in (
            "--- a/.claude/a.py\n+++ b/.claude/a.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n",
            "Binary files a/.claude/a.py and b/.claude/a.py differ\n",
            "GIT binary patch\nliteral 5\nMcmZQzU|?Vb004jh\n\n",
            "@@ -1 +1 @@\n-x = 1\n+x = 2\n",
        ):
            with self.subTest(end=end.split("\n", 1)[0]):
                self.assertEqual(f"{header}NOTE\n{end}", review_snapshot._noted_block(header + end, "NOTE"))

    def test_a_held_file_s_note_keeps_the_fingerprint_its_diff_gave_and_sits_at_the_end_of_its_header(self) -> None:
        # The note is the review's own line, not the pull request's change, so the file's fingerprint stays the one
        # its block gave before the note, and a re-review scopes it as before. A block that ends with its header, as
        # a rename with no patch does, gets the note last; a block that is no held file's gets none.
        held = {
            ".claude/a.py": "source-snapshot-text/dot-claude/a.py",
            ".claude/b.py": "source-snapshot-text/dot-claude/b.py",
            ".claude/c.py": "source-snapshot-text/dot-claude/c.py",
        }
        blocks = [
            "diff --git a/.claude/a.py b/.claude/a.py\nindex 1234567..89abcde 100644\n--- a/.claude/a.py\n"
            "+++ b/.claude/a.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n",
            "diff --git a/tools/b.py b/.claude/b.py\nsimilarity index 100%\nrename from tools/b.py\n"
            "rename to .claude/b.py\n",
            "diff --git a/app/c.py b/app/c.py\nindex 1234567..89abcde 100644\n--- a/app/c.py\n+++ b/app/c.py\n"
            "@@ -1 +1 @@\n-y = 1\n+y = 2\n",
            "diff --git a/.claude/c.py b/.claude/c.py\nold mode 100644\nnew mode 100755",
        ]
        diff_path = self.root / "held.patch"
        diff_path.write_text("".join(blocks), encoding="utf-8")
        parsed = parse_unified_diff(diff_path.read_text(encoding="utf-8"))
        given = patch_fingerprints(parsed)

        def unread(path: str, blob: str) -> bytes | None:
            raise AssertionError("no document is changed")

        result = review_snapshot._document_diffs(diff_path, parsed, {"held": held}, self.root, unread, [], given)
        self.assertEqual(review_snapshot.DocumentDiffs({}, given), result)
        note = review_snapshot.HELD_NOTE.format
        self.assertEqual(
            blocks[0].replace("\n--- ", f"\n{note(held=held['.claude/a.py'])}\n--- ", 1)
            + blocks[1]
            + f"{note(held=held['.claude/b.py'])}\n"
            + blocks[2]
            + blocks[3]
            + f"\n{note(held=held['.claude/c.py'])}",
            diff_path.read_text(encoding="utf-8"),
        )
        self.assertEqual(list(parsed), list(parse_unified_diff(diff_path.read_text(encoding="utf-8"))))
        # A diff holding no held file and no document is left as it is.
        untouched = self.root / "plain.patch"
        untouched.write_text(blocks[2], encoding="utf-8")
        plain = parse_unified_diff(blocks[2])
        self.assertIsNone(review_snapshot._document_diffs(untouched, plain, {"held": held}, self.root, unread, [], {}))

    def test_a_file_github_gives_neither_a_patch_nor_a_count_for_reaches_the_plan_with_no_count(self) -> None:
        # The plan, given no count, applies a size effort the file could pass, with a note, never counting it as no
        # lines added; a file GitHub patches, or one changing no line, is not given to it.
        service = {key: value for key, value in FILES[1][0].items() if key not in ("patch", "additions")}
        logo = {"filename": "assets/logo.png", "status": "added", "changes": 0, "sha": "5" * 40}
        self.over.pages = [[*FILES[0], logo], [service]]
        self.over.changed = 4
        self.tarball.members = [*MEMBERS, ("assets/logo.png", b"\x89PNG\0data", "file")]
        with mock.patch("review_pipeline.build_plan", wraps=build_plan) as planned:
            self.prepare()
        self.assertEqual({"app/service.py": None}, planned.call_args.kwargs["omitted"])
        self.assertEqual(
            {"app/service.py": None}, review_snapshot.files_diff(self.over.list_pull_files(REPOSITORY, NUMBER).files)[1]
        )

    def test_a_left_out_file_whose_path_no_reviewer_can_be_given_brings_no_count_to_the_plan(self) -> None:
        # A path with a backslash is a coverage gap the parsed diff does not hold, so its count, past any threshold,
        # never reaches the plan, which sizes only the files it gives a reviewer.
        service = {key: value for key, value in FILES[1][0].items() if key != "patch"}
        unsafe = {**service, "filename": "app\\evil.py", "additions": 900, "changes": 900, "sha": "6" * 40}
        self.over.pages = [FILES[0], [service, unsafe]]
        self.over.changed = 4
        with mock.patch("review_pipeline.build_plan", wraps=build_plan) as planned:
            self.prepare()
        listed = review_snapshot.files_diff(self.over.list_pull_files(REPOSITORY, NUMBER).files)[1]
        self.assertEqual({"app/service.py": 2, "app\\evil.py": 900}, listed)
        self.assertEqual({"app/service.py": 2}, planned.call_args.kwargs["omitted"])
        self.assertEqual(
            {"app/service.py": "patch-left-out", "app\\evil.py": "unsafe-prompt-path"},
            self.json_file("request.json")["coverage"]["unavailable_reasons"],
        )

    def test_a_change_the_files_api_does_not_list_whole_fails_naming_the_limit_and_the_pull_request(self) -> None:
        self.over.changed = 3_512
        self.assertEqual(
            "FAILED example/one#12 example/one#12 is over GitHub's diff limit of 300 files, and GitHub's files API "
            "lists 3 of its 3,512 changed files; set checkout_path for example/one so prepare reads its diff from the "
            "checkout\n",
            self.main_prepare(),
        )
        self.assertFalse(self.run_dir.exists())
        self.assertEqual([], self.tarball.calls)

    def test_a_push_before_the_files_are_listed_fails_as_a_moved_pull_request(self) -> None:
        self.over.head = "f" * 40
        self.assertEqual(
            "FAILED example/one#12 example/one#12 changed while it was being prepared (head <head12> is now "
            "ffffffffffff); run prepare again\n",
            self.normalize(self.main_prepare()),
        )


class CheckoutDiffTests(LargeChangeFixture):
    """With a checkout, git's diff from the merge base to the head serves the change, and the files API is not read."""

    def test_a_change_over_the_limit_is_prepared_from_git_s_diff_in_the_checkout(self) -> None:
        result, printed = self.prepare()
        self.assertEqual("", printed)
        self.assertEqual([LOCAL_NOTE, LINK_NOTE], result["notes"])
        self.assertEqual({"source": "checkout", "limit": "300 files"}, result["snapshot"]["diff"])
        # The request the diff endpoint's diff of the same change gives.
        self.assertEqual(request(), self.json_file("request.json"))
        # git's own diff, with none of the options a configuration could change, as GitHub computes it.
        options = ("--no-color", "--no-ext-diff", "--no-textconv", "--find-renames", "--unified=3", "--submodule=short")
        expected = git(self.checkout, "diff", *options, "--src-prefix=a/", "--dst-prefix=b/", self.base, self.head)
        self.assertEqual(expected + "\n", (self.run_dir / "diff.patch").read_text(encoding="utf-8"))
        self.assertEqual(
            {path: entry["added"] for path, entry in parse_unified_diff(DIFF).items()},
            {path: entry["added"] for path, entry in parse_unified_diff(expected + "\n").items()},
        )
        compare = ("gh", "api", f"repos/{REPOSITORY}/compare/{self.base}...{self.head}?per_page=1")
        self.assertEqual([DIFF_COMMAND, compare], self.over.commands)
        self.assertNotIn(("list_pull_files", REPOSITORY, NUMBER), self.over.calls)

    def test_a_setting_that_hides_a_change_from_git_s_diff_changes_nothing_the_review_reads(self) -> None:
        # diff.ignoreSubmodules leaves a submodule's change out with no line saying so, and a file past
        # core.bigFileThreshold is a binary one to git's diff.
        entry = f"160000,{self.base},vendor/library"
        index = {"GIT_INDEX_FILE": str(self.root / "a throwaway index")}
        with mock.patch.dict(os.environ, index):
            git(self.checkout, "read-tree", self.head)
            git(self.checkout, "update-index", "--add", "--cacheinfo", entry)
            tree = git(self.checkout, "write-tree")
        head = git(self.checkout, "commit-tree", tree, "-p", self.base, "-m", "a submodule")
        compare = ("gh", "api", f"repos/{REPOSITORY}/compare/{self.base}...{head}?per_page=1")
        self.over.served[compare] = CommandResult(0, json.dumps({"merge_base_commit": {"sha": self.base}}), "")
        pull = {"headRefOid": head, "baseRefOid": self.base}

        def read() -> str:
            return review_snapshot._checkout_diff(self.checkout, REPOSITORY, NUMBER, pull, self.services, "over")[0]

        unset, plain = read(), git(self.checkout, "diff", self.base, head)
        self.assertIn(f"+Subproject commit {self.base}\n", unset)
        self.assertIn("+    if not items:\n", unset)
        for name, value in (("diff.ignoreSubmodules", "all"), ("core.bigFileThreshold", "1")):
            with self.subTest(setting=name):
                git(self.checkout, "config", name, value)
                self.assertNotEqual(plain, git(self.checkout, "diff", self.base, head), "git obeys it")
                self.assertEqual(unset, read())
                git(self.checkout, "config", "--unset", name)

    def test_a_failed_git_diff_is_named_by_its_stderr_on_one_line_cut_after_500_characters_or_its_code(self) -> None:
        class Stream:
            def __init__(self, code: int, errors: str) -> None:
                self.stdin, self.code, self.errors = io.BytesIO(), code, errors

            def read(self, size: int) -> bytes:
                return b""

            def wait(self) -> int:
                return self.code

            def stderr(self) -> str:
                return self.errors

        for code, errors, reason in (
            (128, LONG_OUTPUT, CUT_REASON),
            (128, "", "exit code 128"),
            (-15, "", "exit code -15 (status SIGTERM)"),
            (3_221_225_477, "", "exit code 3221225477 (status 0xC0000005)"),
        ):

            class Client(GitClient):
                # The diff's stream alone fails; every other git call runs as it does.
                failing = Stream(code, errors)

                @override
                @contextlib.contextmanager
                def stream(self, arguments: Sequence[str], **options: Any) -> Any:
                    yield self.failing

            with self.subTest(reason=reason), mock.patch.object(review_snapshot, "GitClient", Client):
                printed = self.normalize(self.main_prepare())
                self.assertEqual(
                    "FAILED example/one#12 example/one#12 is over GitHub's diff limit of 300 files, and git diff "
                    f"failed in <root>/checkout: {reason}\n",
                    printed,
                )
                self.assertFalse(self.run_dir.exists())

    def test_a_merge_base_the_checkout_lacks_fails_naming_the_limit_and_the_pull_request(self) -> None:
        compare = ("gh", "api", f"repos/{REPOSITORY}/compare/{self.base}...{self.head}?per_page=1")
        self.over.served[compare] = CommandResult(0, json.dumps({"merge_base_commit": {"sha": "f" * 40}}), "")
        self.assertEqual(
            "FAILED example/one#12 example/one#12 is over GitHub's diff limit of 300 files, and its merge base "
            "ffffffffffff is not in <root>/checkout\n",
            self.normalize(self.main_prepare()),
        )
        self.assertFalse(self.run_dir.exists())


def step_two_reasons() -> list[str]:
    """The over-limit reason texts review-prs's SKILL.md step 2 quotes, in its order: the text every such reason
    contains, the end of the one a checkout serves, and the two texts of a checkout's state."""
    skill = (Path(__file__).resolve().parents[2] / "review-prs" / "SKILL.md").read_text(encoding="utf-8")
    [sentence] = re.findall(r"of the reasons that contain .*? no route can serve\.", skill)
    return re.findall(r"`([^`]+)`", sentence)


class StepTwoReasonTests(LargeChangeFixture):
    """Each reason text review-prs's step 2 tells apart is in the failure it names, so the step's wording cannot drift
    from review_snapshot's."""

    def reasons(self) -> list[str]:
        filled = (reason.replace("<repository>", REPOSITORY) for reason in step_two_reasons())
        return [reason.replace("<checkout>", "<root>/checkout") for reason in filled]

    def test_the_reason_a_checkout_serves_contains_the_over_limit_text_and_ends_with_the_checkout_text(self) -> None:
        self.configure(checkout=False)
        self.over.changed = 3_512
        over, checkout, _, _ = self.reasons()
        failed = self.main_prepare().rstrip("\n")
        self.assertIn(over, failed)
        self.assertTrue(failed.endswith(checkout), failed)

    def test_a_merge_base_the_checkout_lacks_is_a_checkout_state_reason(self) -> None:
        compare = ("gh", "api", f"repos/{REPOSITORY}/compare/{self.base}...{self.head}?per_page=1")
        self.over.served[compare] = CommandResult(0, json.dumps({"merge_base_commit": {"sha": "f" * 40}}), "")
        over, _, missing, _ = self.reasons()
        failed = self.normalize(self.main_prepare())
        self.assertIn(over, failed)
        self.assertIn(missing, failed)

    def test_a_git_diff_that_fails_in_the_checkout_is_a_checkout_state_reason(self) -> None:
        over, _, _, diff_failed = self.reasons()
        with mock.patch.object(review_snapshot, "GIT_DIFF_OPTIONS", (*review_runtime.GIT_DIFF_OPTIONS, "--no-such")):
            failed = self.normalize(self.main_prepare())
        self.assertIn(over, failed)
        self.assertIn(diff_failed, failed)
