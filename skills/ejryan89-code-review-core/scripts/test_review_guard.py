"""Regression tests for the reviewer boundary hook."""

from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from collections.abc import Callable, Iterator
from pathlib import Path, PureWindowsPath
from typing import Any, ClassVar, override
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import atomic_file
import file_lock
import file_presence
import json_reader
import json_writer
import path_containment
import path_keys
import private_folder
import review_dispatch
import review_guard as guard
import review_pipeline as rp
import review_run
import review_runtime
import skill_roots
import snapshot_manifest
from executable_locator import PYTHON
from review_source import source_commands
from test_atomic_file import BACK_OFF, hidden_for_a_moment
from test_file_lock import make_socket, writers_opened
from test_path_containment import nul_resolved_as_on_windows
from test_path_keys import case_sensitive_folder, hard_link_pair
from test_review_archive import unstatable
from test_review_io import UNPARSEABLE_JSON
from test_review_runtime_validation import directory_link
from test_review_source import CORPUS_PIECES, filled
from test_review_state import kept_out

SCRIPT_DIRECTORY = Path(__file__).resolve().parent
REAL_LINK = os.link
REAL_UNLINK = Path.unlink
# The reason a gone run's run.json reads as, raised by the test itself, since the operating system's wording differs.
RUN_GONE = "no run there, as the test says"
REAL_REPLACE = Path.replace
REAL_LSTAT = Path.lstat
AGENT = "a71dab35ebc1b97eb"  # the form Claude Code gives an agent ID
OTHER_AGENT = "a73176509870d6114"
OTHER_USER = 4242  # another local account's user id
CLAIMS_NAME = "code-review-reviewer-claims"
UNREADABLE_CLAIM = (
    "Code-review reviewer boundary: this reviewer's claim could not be read; run the role again with a fresh "
    "reviewer, which claims it anew."
)
RETIRED_CLAIM = (
    "Code-review reviewer boundary: the guard retired this reviewer's claim, its review run gone or the claim "
    "unreadable; stop, and write nothing more: a rerun is a fresh reviewer's."
)
# The age, in seconds, past which a claim that does not parse is pruned: the guard's UNREADABLE_CLAIM_AGE.
UNREADABLE_CLAIM_AGE = 600
# The age, in seconds, past which a copy a killed create left beside the claims is pruned: LEFTOVER_COPY_AGE.
LEFTOVER_COPY_AGE = 600
THIRD_AGENT = "a000000000000000f"


def age_by(path: Path, seconds: float) -> None:
    """Move `path`'s modification time `seconds` further into the past."""
    status = path.stat()
    os.utime(path, (status.st_atime - seconds, status.st_mtime - seconds))


def gone_runs_unread() -> Any:
    """The guard's JSON file reader, with a read of the run.json of a `code-review-run-gone`, a run that is gone,
    raising the test's own error, RUN_GONE."""
    read_file = json_reader.read_file

    def read(path: Path, **options: Any) -> Any:
        if (path.parent.name, path.name) == ("code-review-run-gone", guard.RUN_FILE):
            raise FileNotFoundError(errno.ENOENT, RUN_GONE, str(path))
        return read_file(path, **options)

    return read


def piece_run_folders(root: Path) -> list[tuple[int, str, Path]]:
    """Each piece of the builder corpus, numbered, with the run folder its case makes under `root`, under a folder named
    by its number, since two pieces may name one folder on Windows, as `\\` and `\\\\` do."""
    return [
        (number, piece, root / f"piece-{number}" / f"x{piece}y" / "code-review-run-e")
        for number, piece in enumerate(dict.fromkeys(CORPUS_PIECES))
    ]


def make_run(folder: Path, roles: list[str], *, entrypoint: bool = False) -> Path:
    """A prepared review run as the guard sees it: run.json naming each role's prompt and result file."""
    for sub in ("work", "source/app", "reviewer/.claude/agents"):
        (folder / sub).mkdir(parents=True, exist_ok=True)
    entries = (
        [
            {
                "id": roles[0],
                "prompt_file": str(folder / "reviewer.prompt.md"),
                "result_file": str(folder / "result.json"),
                "diff_file": str(folder / "pull.diff"),
            }
        ]
        if entrypoint
        else [
            {
                "id": role,
                "prompt_file": str(folder / "work" / f"{role}.prompt.md"),
                "result_file": str(folder / "work" / f"{role}.result.json"),
                "diff_file": str(folder / "work" / f"{role}.diff"),
            }
            for role in roles
        ]
    )
    attempts = {entry["id"]: 0 for entry in entries}
    state = {"schema_version": 3, "roles": entries, "attempts": attempts}
    (folder / "run.json").write_text(json.dumps(state), encoding="utf-8")
    # The snapshot holds the one file the tests read in it, so a read below it is a held path.
    write_manifest(folder / "source", source_hashes={"app/Service.cs": "b" * 64})
    return folder


def write_manifest(source: Path, **fields: object) -> None:
    """The snapshot's manifest as prepare writes it, holding `fields` over an empty snapshot's."""
    manifest = {
        "schema_version": 1,
        "repository": "octo/product",
        "source_commit": "a" * 40,
        "source_hashes": {},
        "excluded_paths": {},
        **fields,
    }
    (source / "source-snapshot.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")


class GuardFixture(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.run_directory = make_run(self.root / "code-review-run-abc", ["csharp-review", "sql-review"])
        self.other_run = make_run(self.root / "code-review-run-def", ["csharp-review"])
        self.checkout = self.root / "GitHub" / "product"
        (self.checkout / "app").mkdir(parents=True)
        self.outside_cwd = self.root / "GitHub"
        self.claims = self.root / "claims"
        patcher = mock.patch.object(guard, "CLAIMS", self.claims)
        patcher.start()
        self.addCleanup(patcher.stop)

    def decide(self, tool: str, agent: str | None = AGENT, **tool_input: object) -> str | None:
        event: dict[str, Any] = {"tool_name": tool, "tool_input": tool_input, "cwd": str(self.outside_cwd)}
        if agent is not None:
            event["agent_id"] = agent
        return guard.decide(event)

    def prompt(self, role: str = "csharp-review", run: Path | None = None) -> str:
        return str((run or self.run_directory) / "work" / f"{role}.prompt.md")

    def result(self, role: str = "csharp-review", run: Path | None = None) -> str:
        return str((run or self.run_directory) / "work" / f"{role}.result.json")

    def claim(self, role: str = "csharp-review", run: Path | None = None, agent: str = AGENT) -> None:
        """The reviewer's first call: reading the prompt its task names, which binds it to that role."""
        self.assertIsNone(self.decide("Read", agent=agent, file_path=self.prompt(role, run)))

    def unclaim(self, role: str = "csharp-review", agent: str = AGENT) -> None:
        """Remove this agent's claim of the role's first attempt and that attempt's read log, as though it never
        claimed it: the log holds the attempt for the one claim that made it, so another claim of it starts over."""
        (self.claims / f"{agent}.json").unlink()
        guard.read_log(self.run_directory, role, 0).unlink()

    def forget_claims(self) -> None:
        """Remove every claim, and every read log and reservation marker of the fixture's runs, as though no reviewer
        had claimed anything."""
        shutil.rmtree(self.claims, ignore_errors=True)
        for run in (self.run_directory, self.other_run):
            for log in (*(run / "work").glob("reads-*.log"), *(run / "work").glob("reads-*.log.reserving")):
                log.unlink()

    def set_aside(self, role: str = "csharp-review") -> tuple[str, str]:
        """What check does to a role it sets aside, as the guard sees it: run.json names the retry's own prompt and
        result file for the role, and its next attempt. Returns them."""
        state = json.loads((self.run_directory / "run.json").read_text(encoding="utf-8"))
        state["attempts"][role] += 1
        work = self.run_directory / "work"
        retry = {
            "prompt_file": str(work / f"{role}.retry-1.prompt.md"),
            "result_file": str(work / f"{role}.retry-1.result.json"),
        }
        for entry in state["roles"]:
            if entry["id"] == role:
                entry.update(retry)
        (self.run_directory / "run.json").write_text(json.dumps(state), encoding="utf-8")
        return retry["prompt_file"], retry["result_file"]

    def leave_one_role(self, role: str = "csharp-review") -> None:
        """Take every other role out of run.json, so no folder of the run holds another role's result and a search of
        the run's folder is judged by the other rules."""
        state = json.loads((self.run_directory / "run.json").read_text(encoding="utf-8"))
        state["roles"] = [entry for entry in state["roles"] if entry["id"] == role]
        (self.run_directory / "run.json").write_text(json.dumps(state), encoding="utf-8")

    def assert_no_claim(self, message: str = "a denied call claims nothing") -> None:
        """No claim file lies in the claims folder, which a call the guard got as far as judging made, empty and owner
        only, and one it denied before that left unmade."""
        self.assertEqual([], sorted(kept_out(self.claims.glob("*"))) if self.claims.is_dir() else [], message)

    def assert_denied(self, reason: str | None, text: str = "Code-review reviewer boundary") -> None:
        self.assertIsNotNone(reason)
        self.assertIn(text, reason or "")


class ReadTests(GuardFixture):
    def test_a_reviewer_reads_nothing_before_its_prompt(self) -> None:
        source = str(self.run_directory / "source" / "app" / "Service.cs")
        for tool, tool_input in (
            ("Read", {"file_path": source}),
            ("Read", {"file_path": str(self.run_directory / "work" / "csharp-review.diff")}),
            ("Read", {"file_path": str(guard.REFERENCES / "generic-reviewer.md")}),
            ("Grep", {"pattern": "x", "path": str(self.run_directory / "work")}),
            ("Glob", {"pattern": "*.prompt.md", "path": str(self.run_directory / "work")}),
            ("Grep", {"pattern": "repeats", "path": str(guard.REFERENCES)}),
            ("Glob", {"pattern": "*.md", "path": str(guard.REFERENCES)}),
        ):
            with self.subTest(tool=tool, input=tool_input):
                self.assert_denied(self.decide(tool, **tool_input), "read the prompt file your task names first")
        self.assert_no_claim("a denied read claims nothing")
        self.claim()
        self.assertIsNone(self.decide("Read", file_path=source))

    def test_reads_are_allowed_only_inside_its_own_run_or_the_references(self) -> None:
        self.claim()
        allowed = [
            ("Read", {"file_path": self.prompt()}),
            ("Read", {"file_path": str(self.run_directory / "source" / "app" / "Service.cs")}),
            ("Read", {"file_path": str(self.run_directory / "reviewer" / ".claude" / "agents" / "csharp-review.md")}),
            ("Read", {"file_path": str(guard.REFERENCES / "generic-reviewer.md")}),
            ("Grep", {"pattern": "repeats", "path": str(guard.REFERENCES)}),
            ("Glob", {"pattern": "*.md", "path": str(guard.REFERENCES)}),
            ("Grep", {"pattern": "class Role", "path": str(self.run_directory / "source")}),
            ("Glob", {"pattern": "**/*.cs", "path": str(self.run_directory / "source")}),
        ]
        for tool, tool_input in allowed:
            with self.subTest(tool=tool, input=tool_input):
                self.assertIsNone(self.decide(tool, **tool_input))
        denied = [
            # The reads a profiled canary made: the live checkout and the whole workspace.
            ("Read", {"file_path": str(self.checkout / "app" / "Collections.cs")}),
            ("Grep", {"pattern": "GetAssignments", "path": str(self.checkout)}),
            ("Grep", {"pattern": "GetAssignments", "path": str(self.outside_cwd)}),
            ("Grep", {"pattern": "anything"}),  # defaults to the session's working directory
            ("Glob", {"pattern": "**/*.cs"}),
            ("Read", {"file_path": "app/Collections.cs"}),  # relative to the session's working directory
            ("Read", {"file_path": str(self.run_directory / ".." / "GitHub" / "product" / "app" / "Collections.cs")}),
            ("Glob", {"pattern": "../GitHub/**", "path": str(self.run_directory / "source")}),
            ("Glob", {"pattern": str(self.checkout / "**"), "path": str(self.run_directory / "source")}),
            ("Read", {"file_path": str(self.root / "code-review-run-fake" / "x.cs")}),  # no run.json there
            # Another pull request's run: its untrusted diff and its prompt.
            ("Read", {"file_path": str(self.other_run / "source" / "app" / "Service.cs")}),
            ("Read", {"file_path": self.prompt(run=self.other_run)}),
            ("Grep", {"pattern": "x", "path": str(self.other_run)}),
            ("Read", {"file_path": str(guard.SCRIPT_DIRECTORY / "review_guard.py")}),
            ("Grep", {"pattern": "anything", "path": str(guard.REFERENCES.parent)}),
            ("Glob", {"pattern": "*.md", "path": str(guard.REFERENCES.parent.parent / "review-prs")}),
            ("Read", {"file_path": str(guard.REFERENCES / ".." / "SKILL.md")}),
            ("Glob", {"pattern": "../scripts/*", "path": str(guard.REFERENCES)}),
        ]
        for tool, tool_input in denied:
            with self.subTest(tool=tool, input=tool_input):
                self.assert_denied(self.decide(tool, **tool_input))

    if sys.platform == "win32":

        def test_a_shell_style_drive_path_is_understood(self) -> None:
            self.claim()
            drive, rest = str(self.checkout).replace("\\", "/").split(":", 1)
            self.assertIsNotNone(self.decide("Read", file_path=f"/{drive.lower()}{rest}/app/Collections.cs"))

    else:

        def test_a_drive_letter_path_is_a_relative_one_and_denied(self) -> None:
            # Off Windows no shell spells a drive, so `C:/...` names a folder `C:` below the working directory.
            self.claim()
            source = self.run_directory / "source" / "app" / "Service.cs"
            self.assertIsNone(self.decide("Read", file_path=str(source)))
            self.assertIsNotNone(self.decide("Read", file_path=f"C:{source}"))

    def test_nested_run_like_source_folders_do_not_redefine_the_claimed_root(self) -> None:
        nested = self.run_directory / "source" / "code-review-run-authored"
        nested.mkdir()
        metadata = nested / "run.json"
        metadata.write_text("not reviewer metadata", encoding="utf-8")
        source = nested / "Service.cs"
        source.write_text("class Service {}\n", encoding="utf-8")
        held = ("app/Service.cs", f"{nested.name}/run.json", f"{nested.name}/Service.cs")
        write_manifest(self.run_directory / "source", source_hashes=dict.fromkeys(held, "b" * 64))
        self.claim()
        claim = (self.claims / f"{AGENT}.json").read_bytes()
        for tool, tool_input in (
            ("Read", {"file_path": str(metadata)}),
            ("Read", {"file_path": str(source)}),
            ("Grep", {"pattern": "class", "path": str(source)}),
            ("Grep", {"pattern": "class", "path": str(nested)}),
            ("Grep", {"pattern": "class", "path": str(self.run_directory / "source")}),
            ("Glob", {"pattern": "**/*.cs", "path": str(nested)}),
            ("Glob", {"pattern": "**/*.cs", "path": str(self.run_directory / "source")}),
        ):
            with self.subTest(tool=tool, input=tool_input):
                self.assertIsNone(self.decide(tool, **tool_input))
        # A `..` under the temporary directory is denied by its text, wherever it leads, since a link before it
        # could name another folder.
        self.assert_denied(
            self.decide("Read", file_path=str(nested / ".." / nested.name / source.name)), "give the path without '..'"
        )
        self.assertEqual(claim, (self.claims / f"{AGENT}.json").read_bytes())
        logged = [
            json.loads(line)
            for line in guard.read_log(self.run_directory, "csharp-review", 0).read_text(encoding="utf-8").splitlines()
        ]
        self.assertEqual(
            [
                *[f"{nested.name}/{name}" for name in ("run.json", "Service.cs", "Service.cs")],
                *[guard.search_entry(tool) for tool in ("Grep", "Grep", "Glob", "Glob")],
            ],
            logged,
        )

    def test_a_run_name_prefix_or_a_junction_does_not_allow_an_outside_read(self) -> None:
        self.claim()
        outside = make_run(self.root / f"{self.run_directory.name}-outside", ["csharp-review"])
        (outside / "Service.cs").write_text("class Outside {}\n", encoding="utf-8")
        link = self.run_directory / "source" / "code-review-run-linked"
        directory_link(link, outside)
        for path in (outside, link, self.run_directory / "source" / ".." / ".." / outside.name):
            for tool, tool_input in (
                ("Read", {"file_path": str(path / "Service.cs")}),
                ("Grep", {"pattern": "class", "path": str(path)}),
                ("Glob", {"pattern": "*.cs", "path": str(path)}),
            ):
                with self.subTest(tool=tool, path=path):
                    self.assert_denied(self.decide(tool, **tool_input))


class WithheldInputTests(GuardFixture):
    """A role the run withholds a pull-request text from reads only the paths its `reads` names, so the description,
    the comments, and the request and other roles' prompts that carry them stay out of its reach, however spelled."""

    @override
    def setUp(self) -> None:
        super().setUp()
        run, work = self.run_directory, self.run_directory / "work"
        self.reads = [
            str(work / "sql-review.prompt.md"),
            str(work / "sql-review.diff"),
            str(work / "analyzers.json"),
            str(run / "source"),
            str(run / "reviewer"),
            str(run / "closing-issues.json"),
        ]
        state = json.loads((run / "run.json").read_text(encoding="utf-8"))
        state["roles"][1]["reads"] = self.reads
        # Only the withheld role is given the closing issues.
        state["restricted"] = {str(run / "closing-issues.json"): ["sql-review"]}
        (run / "run.json").write_text(json.dumps(state), encoding="utf-8")
        for name in ("pull-request-body.md", "request.json", "closing-issues.json"):
            (run / name).write_text("{}", encoding="utf-8")
        for name in ("github-comments.json", "csharp-review.prompt.md", "sql-review.diff", "analyzers.json"):
            (work / name).write_text("{}", encoding="utf-8")

    def test_a_withheld_role_reads_only_the_paths_its_run_names(self) -> None:
        run, work = self.run_directory, self.run_directory / "work"
        self.claim("sql-review")
        for tool, tool_input in (
            ("Read", {"file_path": str(work / "sql-review.diff")}),
            ("Read", {"file_path": str(work / "analyzers.json")}),
            ("Read", {"file_path": str(run / "closing-issues.json")}),
            ("Read", {"file_path": str(run / "source" / "app" / "Service.cs")}),
            ("Read", {"file_path": str(run / "reviewer" / ".claude" / "agents" / "sql-review.md")}),
            ("Read", {"file_path": str(guard.REFERENCES / "generic-reviewer.md")}),
            ("Grep", {"pattern": "class", "path": str(run / "source")}),
            ("Glob", {"pattern": "**/*.cs", "path": str(run / "source")}),
        ):
            with self.subTest(tool=tool, input=tool_input):
                self.assertIsNone(self.decide(tool, **tool_input))
        for tool, tool_input in (
            ("Read", {"file_path": str(run / "pull-request-body.md")}),
            ("Read", {"file_path": str(run / "request.json")}),
            ("Read", {"file_path": str(run / "run.json")}),
            ("Read", {"file_path": str(work / "github-comments.json")}),
            ("Read", {"file_path": str(work / "csharp-review.prompt.md")}),
            ("Read", {"file_path": str(run / "PULL-REQUEST-BODY.MD")}),
            ("Grep", {"pattern": "Closes", "path": str(run)}),
            ("Grep", {"pattern": "Closes", "path": str(work)}),
            ("Glob", {"pattern": "*.md", "path": str(run)}),
        ):
            with self.subTest(tool=tool, input=tool_input):
                self.assert_denied(self.decide(tool, **tool_input), "the inputs your prompt names")
        # A path that climbs out of an allowed folder is refused by its text, before its folder is judged.
        for climbing in (
            run / "source" / ".." / "pull-request-body.md",
            work / "sql-review.diff" / ".." / ".." / "request.json",
        ):
            with self.subTest(climbing=climbing):
                self.assert_denied(self.decide("Read", file_path=str(climbing)), "give the path without '..'")
        # A pattern that climbs out of an allowed folder is refused before its folder is judged, as for any role.
        self.assert_denied(self.decide("Glob", pattern="../*.md", path=str(run / "source")), "without '..'")

    def test_a_path_holding_a_nul_is_denied_whatever_resolving_it_answers(self) -> None:
        # Resolving a NUL raises on Linux and macOS alone, so the denial cannot rest on that.
        self.claim("csharp-review")
        withheld = str(self.run_directory / "closing-issues.json")
        stepped = str(guard.REFERENCES / "x\0" / ".." / "generic-reviewer.md")
        for resolving in (contextlib.nullcontext, nul_resolved_as_on_windows):
            for tool, key, extra in (("Read", "file_path", {}), ("Grep", "path", {"pattern": "x"})):
                with self.subTest(resolving=resolving.__name__, tool=tool), resolving():
                    self.assert_denied(self.decide(tool, **{key: withheld}, **extra), "holds one it does not")
                    for path in (f"{withheld}\0x", f"{withheld}\0", stepped):
                        self.assert_denied(self.decide(tool, **{key: path}, **extra), "give the path without a NUL")

    def test_a_role_with_no_reads_keeps_the_whole_run(self) -> None:
        # Only a withheld role is held to its reads; every other role still reads its own run but the other roles'
        # results.
        self.claim("csharp-review")
        for path in (self.run_directory / "pull-request-body.md", self.run_directory / "work" / "github-comments.json"):
            with self.subTest(path=path):
                self.assertIsNone(self.decide("Read", file_path=str(path)))

    def test_a_role_opens_its_own_results_and_no_other_role_s(self) -> None:
        # Both roles, so the rule holds for one with a list of reads and for one without. The other role's result may
        # quote a text this one is withheld. check keeps a copy of each beside it while a retry still runs, writes that
        # copy through one whose name starts with a dot, and renames the result of a role it sets aside. A name nobody
        # writes yet is refused with them, so the next file kept beside a result is too.
        work = self.run_directory / "work"
        names = [
            f"{start}{role}{retry}.result.json{ending}"
            for role in ("csharp-review", "sql-review")
            for retry in ("", ".retry-1")
            for start, ending in (
                ("", ""),
                ("", ".accepted"),
                ("", ".rejected-1"),
                ("", ".rejected-2"),
                ("", ".kept-some-other-way"),
                (".", ".accepted.x1y2.tmp"),
            )
        ]
        for name in names:
            (work / name).write_text("{}", encoding="utf-8")
        state = json.loads((self.run_directory / "run.json").read_text(encoding="utf-8"))
        for role in state["roles"]:
            role["retries"] = [
                {
                    "prompt_file": str(work / f"{role['id']}.retry-1.prompt.md"),
                    "result_file": str(work / f"{role['id']}.retry-1.result.json"),
                }
            ]
            role.pop("reads", None)
        state.pop("restricted")  # so a search of the run's folder is judged by this rule alone
        (self.run_directory / "run.json").write_text(json.dumps(state), encoding="utf-8")
        for agent, role, other in ((AGENT, "csharp-review", "sql-review"), ("b" * 17, "sql-review", "csharp-review")):
            self.claim(role, agent=agent)
            for name in names:
                with self.subTest(role=role, name=name):
                    decision = self.decide("Read", agent=agent, file_path=str(work / name))
                    if name.removeprefix(".").startswith(f"{role}."):
                        self.assertIsNone(decision)
                    else:
                        self.assert_denied(decision, f"{work / name} is or holds another reviewer's result")
            # A spelling some file system may take as the other role's result, there or not, and the path below it
            # by which macOS opens the file itself.
            for name in (
                f"{other}.RESULT.json",
                f"{other}.re\N{LATIN SMALL LETTER LONG S}ult.json",
                f"{other}.RESULT.json.rejected-1",
                f"{other}.re\N{LATIN SMALL LETTER LONG S}ult.json.rejected-1",
                f"{other}.result.json/..namedfork/data",
                f"{other}.result.json.rejected-1/..namedfork/data",
            ):
                with self.subTest(role=role, name=name):
                    self.assert_denied(self.decide("Read", agent=agent, file_path=str(work / name)))
            for folder in (work, self.run_directory):
                with self.subTest(role=role, folder=folder.name):
                    decision = self.decide("Grep", agent=agent, pattern="x", path=str(folder))
                    self.assert_denied(decision, f"{folder} is or holds another reviewer's result")

    @unittest.skipUnless(sys.platform == "win32", "only Windows opens a file by these spellings of its name")
    def test_a_windows_spelling_of_a_kept_file_is_refused_as_the_file_is(self) -> None:
        # NTFS opens a file's default stream as the file, and Windows drops a name's trailing dots and spaces. Each
        # spelling is first seen to open the file, so a refusal is never of a name Windows takes for nothing.
        self.claim("csharp-review")
        kept = (
            (Path(self.result("sql-review")), "is or holds another reviewer's result"),
            (self.run_directory / "closing-issues.json", "holds one it does not"),
        )
        for path, reason in kept:
            path.write_text("KEPT", encoding="utf-8")
            for ending in ("::$DATA", ".", " "):
                with self.subTest(name=path.name, ending=ending):
                    spelled = f"{path}{ending}"
                    with open(spelled, encoding="utf-8") as stream:  # noqa: PTH123 - the spelling as Windows opens it
                        self.assertEqual("KEPT", stream.read())
                    self.assert_denied(self.decide("Read", file_path=spelled), reason)

    def test_a_result_stays_out_of_reach_once_its_role_is_set_aside(self) -> None:
        # check then names the retry's result file for the role, and the first attempt's is still there.
        self.claim("csharp-review")
        first = Path(self.result("sql-review"))
        first.write_text("{}", encoding="utf-8")
        _, retry = self.set_aside("sql-review")
        for path in (first, Path(retry)):
            with self.subTest(path=path.name):
                self.assert_denied(self.decide("Read", file_path=str(path)))

    def test_a_search_of_a_folder_holding_another_role_s_result_is_told_where_to_search(self) -> None:
        self.claim("csharp-review")
        run, work = self.run_directory, self.run_directory / "work"
        for tool, tool_input in (
            ("Grep", {"pattern": "Closes", "path": str(work)}),
            ("Glob", {"pattern": "*.json", "path": str(work)}),
        ):
            with self.subTest(tool=tool):
                self.assertEqual(
                    f"Code-review reviewer boundary: {tool} may only look at the inputs your prompt names; {work} is "
                    "or holds another reviewer's result. Search the source with the source-search command your prompt "
                    "gives, and read each input at the path your prompt gives.",
                    (self.decide(tool, **tool_input) or "").partition(" Findings")[0],
                )
        # The snapshot, and the role's own files, hold no other role's result.
        self.assertIsNone(self.decide("Grep", pattern="class", path=str(run / "source")))
        for name in ("csharp-review.diff", "sql-review.prompt.md", "analyzers.json"):
            with self.subTest(name=name):
                self.assertIsNone(self.decide("Read", file_path=str(work / name)))

    def test_the_assembled_result_is_refused_to_every_role_of_a_run_of_several(self) -> None:
        # finalize writes every role's findings there, through a copy named with a dot before it.
        for name in ("result.json", ".result.json.x1y2.tmp", "RESULT.json"):
            (self.run_directory / name).write_text("{}", encoding="utf-8")
        for agent, role in ((AGENT, "csharp-review"), ("b" * 17, "sql-review")):
            self.claim(role, agent=agent)
            for name in ("result.json", ".result.json.x1y2.tmp", "RESULT.json"):
                with self.subTest(role=role, name=name):
                    self.assert_denied(self.decide("Read", agent=agent, file_path=str(self.run_directory / name)))
        reason = self.decide("Read", file_path=str(self.run_directory / "result.json"))
        self.assert_denied(reason, "is or holds another reviewer's result")

    def test_a_run_s_one_role_reads_the_assembled_result(self) -> None:
        # It holds no other role's findings, and an entrypoint's role writes it as its own.
        entrypoint = make_run(self.root / "code-review-run-ent", ["repository-review"], entrypoint=True)
        for number, (run, prompt) in enumerate(
            ((self.other_run, self.prompt(run=self.other_run)), (entrypoint, str(entrypoint / "reviewer.prompt.md")))
        ):
            with self.subTest(run=run.name):
                agent = f"{number}" * 17
                (run / "result.json").write_text("{}", encoding="utf-8")
                self.assertIsNone(self.decide("Read", agent=agent, file_path=prompt))
                self.assertIsNone(self.decide("Read", agent=agent, file_path=str(run / "result.json")))

    def test_the_one_role_of_a_run_searches_its_work_folder(self) -> None:
        self.claim(run=self.other_run)
        self.assertIsNone(self.decide("Grep", pattern="x", path=str(self.other_run / "work")))

    def test_a_named_path_outside_the_run_is_still_outside_it(self) -> None:
        # A path in `reads` widens nothing past the run: the run is the outer limit whatever the record names.
        state = json.loads((self.run_directory / "run.json").read_text(encoding="utf-8"))
        state["roles"][1]["reads"] = [*self.reads, str(self.checkout)]
        (self.run_directory / "run.json").write_text(json.dumps(state), encoding="utf-8")
        self.claim("sql-review")
        self.assert_denied(self.decide("Read", file_path=str(self.checkout / "app" / "Collections.cs")))

    def test_a_read_that_loses_the_claim_race_is_held_to_the_claimed_role_s_reads(self) -> None:
        # Two first reads race: the other one wrote the claim between this one's look and its own write, so this read,
        # of another role's prompt and its review comments, is judged against the claimed role, its reads included.
        self.claims.mkdir(exist_ok=True)
        claim = {
            "run": str(self.run_directory),
            "role": "sql-review",
            "attempt": 0,
        }
        (self.claims / f"{AGENT}.json").write_text(json.dumps(claim), encoding="utf-8")
        prompt = Path(self.prompt("csharp-review"))
        with self.assertRaises(guard.Denied) as caught:
            guard._claim(AGENT, prompt)
        self.assertEqual(
            f"Read may only look at the inputs your prompt names; {prompt} is not one of them", str(caught.exception)
        )
        guard._claim(AGENT, Path(self.prompt("sql-review")))  # its own prompt, which its reads name

    def test_the_closing_issues_reach_only_the_roles_the_run_gives_them(self) -> None:
        # A role with no reads keeps its run but the other roles' results, and the closing issues, which only the roles
        # given them read, and a search of a folder holding the file is refused as a read of the file is.
        run = self.run_directory
        self.claim("csharp-review")
        for tool, tool_input in (
            ("Read", {"file_path": str(run / "closing-issues.json")}),
            # The long s, which APFS folds onto s: a spelling that may name the file is refused wherever it does.
            ("Read", {"file_path": str(run / "clo\u017fing-i\u017f\u017fues.json")}),
            ("Grep", {"pattern": "Totals", "path": str(run)}),
            ("Glob", {"pattern": "*.json", "path": str(run)}),
        ):
            with self.subTest(tool=tool, input=tool_input):
                self.assert_denied(self.decide(tool, **tool_input), "holds one it does not")
        climbing = run / "source" / ".." / "closing-issues.json"
        self.assert_denied(self.decide("Read", file_path=str(climbing)), "give the path without '..'")
        self.assertIsNone(self.decide("Read", file_path=str(run / "pull-request-body.md")))
        self.assertIsNone(self.decide("Grep", pattern="class", path=str(run / "source")))

    def test_a_run_the_parser_refuses_denies_its_restricted_paths_as_unreadable(self) -> None:
        # The claim's own read of run.json refuses such a run first, so the restriction's reader is held here alone:
        # json_reader refuses nesting past the recursion limit as a ValueError, which it turns into its denial.
        for reason, content in UNPARSEABLE_JSON.items():
            with self.subTest(reason=reason):
                (self.run_directory / "run.json").write_bytes(content)
                with self.assertRaises(guard.Denied) as caught:
                    guard._restricted(self.run_directory)
                # The denial names what the JSON reader refused.
                self.assertRegex(
                    str(caught.exception),
                    rf"^the review run {re.escape(str(self.run_directory))} could not be read: \S",
                )

    def test_a_role_whose_diff_is_not_text_denies_naming_the_field(self) -> None:
        state = json.loads((self.run_directory / "run.json").read_text(encoding="utf-8"))
        for value in (5, "", None):
            with self.subTest(value=value):
                state["roles"][1]["diff_file"] = value
                (self.run_directory / "run.json").write_text(json.dumps(state), encoding="utf-8")
                with self.assertRaises(guard.Denied) as caught:
                    guard._roles(self.run_directory)
                self.assertIn(
                    "could not be read: run.roles[1].diff_file must be a non-empty string", str(caught.exception)
                )

    def test_a_run_json_whose_name_is_absent_for_a_moment_is_read_after_short_waits(self) -> None:
        # Holds on every platform, by injected refusals: `check` replaces run.json while the guard reads it, and on
        # Windows the replace may hide the name for a moment, in bursts under load, so each of the guard's reads of
        # run.json tries an absent name again after atomic_file.while_refused's waits rather than denying the call.
        for name, read in (("roles", guard._roles), ("restricted", guard._restricted)):
            with self.subTest(read=name):
                value, waits, absent = self.read_with_run_json_absent(read, 2)
                self.assertEqual(([0.01, 0.02], 2), (waits, absent))
                self.assertEqual(read(self.run_directory), value)

    def read_with_run_json_absent(self, read: Any, times: int) -> tuple[Any, list[float], int]:
        """What `read` gives for the run while run.json's read raises FileNotFoundError `times` times, the waits, and
        the absent reads."""
        real_read_bytes = Path.read_bytes
        run_file = self.run_directory / "run.json"
        absent: list[Path] = []
        waits: list[float] = []

        def read_bytes(path: Path) -> bytes:
            if path == run_file and len(absent) < times:
                absent.append(path)
                raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(path))
            return real_read_bytes(path)

        with mock.patch.object(Path, "read_bytes", read_bytes), mock.patch.object(time, "sleep", waits.append):
            value = read(self.run_directory)
        return value, waits, len(absent)

    def test_a_malformed_restriction_denies_every_read(self) -> None:
        self.claim("csharp-review")
        malformed: list[Any] = [[], {"x": "csharp-review"}, {"x": [5]}]
        for restricted in malformed:
            state = json.loads((self.run_directory / "run.json").read_text(encoding="utf-8"))
            state["restricted"] = restricted
            (self.run_directory / "run.json").write_text(json.dumps(state), encoding="utf-8")
            with self.subTest(restricted=restricted):
                self.assert_denied(self.decide("Read", file_path=str(self.run_directory / "pull-request-body.md")))


# Why the guard refuses a path below the snapshot that its manifest does not hold.
UNHELD = "the review's snapshot holds no file or folder spelled so"


@unittest.skipIf(sys.platform == "win32", "Windows has no FIFO a folder can hold")
class SpecialFileTests(unittest.TestCase):
    """Each file the guard and check read or append to in a run, or the guard prunes in its claims folder, with a FIFO
    in its place: refused as not a file before anything opens it, since the open would wait for the pipe's other
    end."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def fifo(self, name: str) -> Path:
        path = self.folder / name
        os.mkfifo(path)  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo
        return path

    def test_a_read_of_a_log_or_a_diff_is_refused_before_anything_opens_it(self) -> None:
        reads: dict[str, Callable[[Path], object]] = {
            "the guard's diff lines": guard._diff_lines,
            "check's log lines": review_dispatch._log_lines,
            "check's log lines of a log being filled": lambda path: review_dispatch._log_lines(path, replaced=True),
            "check's diff line counts": review_dispatch._diff_line_counts,
        }
        for name, read in reads.items():
            with self.subTest(name):
                path = self.fifo(name)
                with writers_opened(path) as opened, self.assertRaises(file_presence.NotAFile):
                    read(path)
                self.assertEqual([], opened)

    def test_an_append_to_a_read_log_is_refused_before_anything_opens_it(self) -> None:
        path = self.fifo("reads-csharp-review.0.log")
        with readers_opened(path) as opened, self.assertRaises(file_presence.NotAFile):
            guard.append_to_log(path, '"app/Role.cs"\n')
        self.assertEqual([], opened)

    def test_a_prune_keeps_a_fifo_unjudged_and_never_opens_it(self) -> None:
        path = self.fifo("agent.json")
        judged: list[os.stat_result] = []

        def stale(status: os.stat_result, _content: Any) -> str:
            judged.append(status)
            return guard.REMOVE

        with writers_opened(path) as opened:
            guard._prune(path, stale)
        self.assertEqual(([], []), (judged, opened))
        self.assertTrue(stat.S_ISFIFO(path.lstat().st_mode))


@contextlib.contextmanager
def readers_opened(fifo: Path) -> Iterator[list[Path]]:
    """While the block runs, open the FIFO's reading end without waiting, and close it, every fifth of a second, so an
    open of its writing end that would wait for a reader returns rather than hanging the test. Each time a writer had
    written into it meanwhile, the FIFO is added to the list given."""
    done, opened = threading.Event(), list[Path]()

    def release() -> None:
        while not done.wait(0.2):
            try:
                descriptor = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)  # type: ignore[attr-defined, unused-ignore]  # POSIX only
            except OSError:
                continue
            with contextlib.suppress(OSError):
                time.sleep(0.05)
                if os.read(descriptor, 1):
                    opened.append(fifo)
            os.close(descriptor)

    releaser = threading.Thread(target=release, daemon=True)
    releaser.start()
    try:
        yield opened
    finally:
        done.set()
        releaser.join()


class LeftOutPathTests(GuardFixture):
    """Below the snapshot a read or search may name only a path its manifest holds, spelled exactly, so a left-out
    spelling, or any other the manifest does not hold, is refused before a case-insensitive file system, or Windows,
    opens the kept file in its place."""

    HASH = "b" * 64
    HELD = (
        "Foo.IX.Test/.editorconfig",
        "app/Service.cs",
        "app/trailing",
        "docs/café.md",
        "docs/straße.md",
        "docs/na\u00efve.md",
        "lib/util.py",
        "source-snapshot-text/docs/spec.pdf.txt",
    )
    LEFT_OUT: ClassVar[dict[str, str]] = {
        "Foo.iX.Test/.editorconfig": "name-collision",  # kept first as Foo.IX.Test/.editorconfig
        "app/trailing.": "unsafe-path",  # Windows opens it as app/trailing
        "assets/logo.png": "binary",
        "docs/Café.md": "name-collision",
        "docs/STRASSE.md": "name-collision",  # one name with docs/straße.md by Unicode's caseless match
        "docs/Spec.pdf": "name-collision",  # its text would be held beside it, where docs/spec.pdf's is
    }
    # A lazy snapshot's file a reviewer fetches by its blob id, and a PDF held as its text, beside it in
    # source-snapshot-text, which HELD lists.
    FETCHABLE: ClassVar[dict[str, str]] = {"lib/fetched.py": "c" * 40}
    EXTRACTED: ClassVar[dict[str, str]] = {"docs/spec.pdf": "pdf"}

    @override
    def setUp(self) -> None:
        super().setUp()
        self.source = self.run_directory / "source"
        for relative in self.HELD:
            (self.source / relative).parent.mkdir(parents=True, exist_ok=True)
            (self.source / relative).write_text(f"{relative}\n", encoding="utf-8")
        write_manifest(
            self.source,
            source_hashes=dict.fromkeys(self.HELD, self.HASH),
            excluded_paths=self.LEFT_OUT,
            fetchable=self.FETCHABLE,
            extracted=self.EXTRACTED,
        )
        self.claim()

    def at(self, relative: str) -> str:
        return str(self.source.joinpath(*relative.split("/")))

    def test_the_manifest_gives_the_paths_it_holds_and_no_exclusion_is_read(self) -> None:
        self.assertEqual(frozenset({*self.HELD, *self.FETCHABLE}), snapshot_manifest.snapshot_paths(self.source))
        # The exclusions are prepare's to verify: the guard reads none, so a manifest leaving out many paths costs a
        # call nothing more, and one the guard would refuse leaves the held paths readable and the rest refused.
        for case, exclusions in (
            ("an exclusion for no known reason", {"assets/logo.png": "too-big"}),
            ("an exclusion that escapes", {"../outside.cs": "binary"}),
            ("an exclusion of a held file", {"app/Service.cs": "binary"}),
            ("an exclusion that is no string", {"assets/logo.png": 1}),
        ):
            with self.subTest(case=case):
                write_manifest(
                    self.source, source_hashes=dict.fromkeys(self.HELD, self.HASH), excluded_paths=exclusions
                )
                self.assertEqual(frozenset(self.HELD), snapshot_manifest.snapshot_paths(self.source))
                self.assertIsNone(self.decide("Read", file_path=self.at("app/Service.cs")))
                self.assert_denied(self.decide("Read", file_path=self.at("assets/logo.png")), UNHELD)

    def test_the_unread_paths_are_each_exclusion_with_its_reason_and_each_fetchable_path_not_fetched(self) -> None:
        self.assertEqual(
            {**self.LEFT_OUT, "lib/fetched.py": "not fetched"}, snapshot_manifest.unread_paths(self.source)
        )
        write_manifest(self.source, source_hashes=dict.fromkeys(self.HELD, self.HASH))
        self.assertEqual({}, snapshot_manifest.unread_paths(self.source))
        # An exclusion is never assumed: a manifest that cannot be read, or a map that is no path-to-string mapping,
        # raises rather than give fewer unread paths.
        # A path holding a backslash or a colon is refused too, unless it is left out as unsafe-path: prepare writes it
        # no other way.
        for case, fields, named in (
            ("an exclusion reason that is no string", {"excluded_paths": {"assets/logo.png": 1}}, "assets/logo.png"),
            ("exclusions that are no object", {"excluded_paths": ["assets/logo.png"]}, "excluded_paths"),
            ("a fetchable blob id that is no string", {"fetchable": {"lib/fetched.py": None}}, "lib/fetched.py"),
            ("fetchable paths that are no object", {"fetchable": ["lib/fetched.py"]}, "fetchable"),
            ("an exclusion holding a backslash", {"excluded_paths": {"assets\\logo.png": "big"}}, "assets\\\\logo"),
            ("an exclusion holding a colon", {"excluded_paths": {"assets/logo.png:x": "big"}}, "assets/logo.png:x"),
            ("a fetchable path holding a backslash", {"fetchable": {"lib\\a.py": "c" * 40}}, "lib\\\\a.py"),
            ("a fetchable path holding a colon", {"fetchable": {"lib/a:b.py": "c" * 40}}, "lib/a:b.py"),
        ):
            with self.subTest(case=case):
                write_manifest(self.source, **fields)
                with self.assertRaisesRegex(snapshot_manifest.RuntimeContractError, named):
                    snapshot_manifest.unread_paths(self.source)
        # The refusal names the manifest field and the path as written, and says why, so the entry can be found.
        for fields, named in (
            ({"excluded_paths": {"assets\\logo.png": "big"}}, "excluded_paths.assets\\logo.png"),
            ({"excluded_paths": {"assets/logo.png:x": "big"}}, "excluded_paths.assets/logo.png:x"),
            ({"fetchable": {"lib\\a.py": "c" * 40}}, "fetchable.lib\\a.py"),
            ({"fetchable": {"lib/a:b.py": "c" * 40}}, "fetchable.lib/a:b.py"),
        ):
            with self.subTest(named=named):
                write_manifest(self.source, **fields)
                with self.assertRaises(snapshot_manifest.RuntimeContractError) as raised:
                    snapshot_manifest.unread_paths(self.source)
                self.assertEqual(
                    f"Source snapshot metadata is invalid: source-snapshot.json.{named} holds a backslash or a colon,"
                    " which only an unsafe-path exclusion may",
                    str(raised.exception),
                )
        (self.source / "source-snapshot.json").write_text("{", encoding="utf-8")
        with self.assertRaises(snapshot_manifest.RuntimeContractError):
            snapshot_manifest.unread_paths(self.source)

    def test_an_unsafe_path_is_unread_as_the_manifest_spells_it(self) -> None:
        # git allows a backslash and a colon in a name outside Windows, and prepare records such a path whether or not
        # the pull request changes it, so refusing one would fail every review of a repository that tracks it.
        left_out = dict.fromkeys(("docs/a:b.md", "docs/a\\b.md", "C:x.md", "docs/a?b.md"), "unsafe-path")
        write_manifest(self.source, excluded_paths=left_out)
        self.assertEqual(left_out, snapshot_manifest.unread_paths(self.source))

    def test_a_grep_glob_or_a_path_of_the_wrong_kind_is_denied_unlogged(self) -> None:
        # A Grep glob's literal folders are judged as a path below the snapshot, so one that is no string denies the
        # call rather than leave its folders unjudged; a Read or Glob path that is no string denies as Grep's does.
        glob = "Code-review reviewer boundary: a Grep glob must be a string."
        path = "Code-review reviewer boundary: give an absolute path inside the review run."
        for tool, tool_input, reason in (
            ("Grep", {"pattern": "x", "path": str(self.source), "glob": 5}, glob),
            ("Grep", {"pattern": "x", "path": str(self.source), "glob": ["lib/*.py"]}, glob),
            ("Read", {"file_path": 5}, path),
            ("Glob", {"pattern": "*.py", "path": ["lib"]}, path),
        ):
            with self.subTest(tool=tool, input=tool_input):
                self.assertEqual(reason, self.decide(tool, **tool_input))
        self.assertEqual([], guard.read_log(self.run_directory, "csharp-review", 0).read_text("utf-8").splitlines())

    def test_a_fetchable_file_is_opened_in_its_own_spelling_alone(self) -> None:
        # A file a lazy snapshot fetches is a held path: a read of it spelled as the manifest spells it is allowed, and
        # in another case refused, like any held file.
        self.assertIsNone(self.decide("Read", file_path=self.at("lib/fetched.py")))
        self.assertIsNone(self.decide("Grep", pattern="x", path=self.at("lib/fetched.py")))
        self.assert_denied(
            self.decide("Read", file_path=self.at("lib/Fetched.py")), f"may not open lib/Fetched.py: {UNHELD}"
        )

    def test_a_pdf_is_opened_only_at_its_text(self) -> None:
        # A PDF's own path is never written: on a case-insensitive file system it would open a file the snapshot holds
        # in another case, so only the text held for it is read.
        for tool in ("Read", "Grep"):
            with self.subTest(tool=tool):
                key = "file_path" if tool == "Read" else "path"
                pattern = {} if tool == "Read" else {"pattern": "x"}
                reason = self.decide(tool, **{key: self.at("docs/spec.pdf")}, **pattern)
                self.assert_denied(reason, f"{tool} may not open docs/spec.pdf: {UNHELD}")
                text = self.decide(tool, **{key: self.at("source-snapshot-text/docs/spec.pdf.txt")}, **pattern)
                self.assertIsNone(text)

    def test_a_code_file_held_from_an_agent_folder_is_opened_only_at_its_held_path(self) -> None:
        # The snapshot holds .claude/scripts/tool.py only at a path naming no agent folder. The guard reads only the
        # paths the manifest hashes or can fetch, never `held`, so it opens the held path and its folders, and refuses
        # the agent-folder path and its folders in every spelling whether `held` records the file, is absent, or is
        # forged to map it onto its own path; a `held` that is not an object denies every read below the snapshot.
        code, held = ".claude/scripts/tool.py", "source-snapshot-text/dot-claude/scripts/tool.py"
        (self.source / held).parent.mkdir(parents=True, exist_ok=True)
        (self.source / held).write_text("print('tool')\n", encoding="utf-8")
        hashes = dict.fromkeys([*self.HELD, held], self.HASH)
        agent = (code, ".Claude/scripts/tool.py", ".claude/scripts", ".claude")
        for case, fields in (
            ("held recorded", {"held": {code: held}}),
            ("held absent", {}),
            ("held forged onto the agent path", {"held": {code: code}}),
        ):
            write_manifest(self.source, source_hashes=hashes, excluded_paths=self.LEFT_OUT, **fields)
            for tool in ("Read", "Grep"):
                key = "file_path" if tool == "Read" else "path"
                pattern = {} if tool == "Read" else {"pattern": "x"}
                with self.subTest(case=case, tool=tool):
                    self.assertIsNone(self.decide(tool, **{key: self.at(held)}, **pattern))
                    if tool == "Grep":
                        self.assertIsNone(
                            self.decide(tool, path=self.at("source-snapshot-text/dot-claude"), pattern="x")
                        )
                    for relative in agent if tool == "Grep" else agent[:2]:
                        reason = self.decide(tool, **{key: self.at(relative)}, **pattern)
                        self.assert_denied(reason, f"{tool} may not open {relative}: {UNHELD}")
        write_manifest(self.source, source_hashes=hashes, excluded_paths=self.LEFT_OUT, held=[code])
        for relative in (held, code):
            reason = self.decide("Read", file_path=self.at(relative))
            self.assert_denied(reason, f"the manifest of the review's snapshot {self.source} could not be read")

    def test_a_path_that_may_lie_in_the_snapshot_under_another_spelling_of_its_folder_is_refused(self) -> None:
        # The long s, which APFS folds onto s, names the snapshot's folder there, so no path below it can be judged as
        # the manifest spells it; it is refused wherever a file system may take it as the snapshot, as given and as it
        # resolves, and never logged.
        other = self.run_directory / "\u017fource"
        for tool, tool_input in (
            ("Read", {"file_path": str(other / "Foo.iX.Test" / ".editorconfig")}),
            ("Grep", {"pattern": "x", "path": str(other / "Foo.iX.Test")}),
            ("Glob", {"pattern": "\u017fource/Foo.iX.Test/*", "path": str(self.run_directory)}),
        ):
            with self.subTest(tool=tool, input=tool_input):
                self.assert_denied(self.decide(tool, **tool_input))
        self.assertEqual([], guard.read_log(self.run_directory, "csharp-review", 0).read_text("utf-8").splitlines())

    def test_a_read_or_search_naming_a_left_out_path_is_denied_unlogged_and_a_held_spelling_allowed(self) -> None:
        self.leave_one_role()
        for tool, relative, spelling in (
            ("Read", "Foo.iX.Test/.editorconfig", "Foo.iX.Test/.editorconfig"),
            ("Read", "foo.ix.test/.EDITORCONFIG", "foo.ix.test/.EDITORCONFIG"),  # a third spelling
            ("Grep", "Foo.iX.Test/.editorconfig", "Foo.iX.Test/.editorconfig"),
            ("Grep", "Foo.iX.Test", "Foo.iX.Test"),  # a folder on a left-out way
            ("Glob", "Foo.iX.Test", "Foo.iX.Test"),
            ("Read", "app/trailing.", "app/trailing."),
            ("Read", "assets/logo.png", "assets/logo.png"),
            ("Grep", "assets", "assets"),
            ("Read", "docs/Cafe\u0301.md", "docs/Cafe\u0301.md"),  # the decomposed form of a left-out name
            ("Read", "docs/Strasse.md", "docs/Strasse.md"),  # one name with docs/STRASSE.md by the caseless match
            ("Read", "docs/Spec.pdf", "docs/Spec.pdf"),
            # Where docs/Spec.pdf's text would be held.
            ("Read", "source-snapshot-text/docs/Spec.pdf.txt", "source-snapshot-text/docs/Spec.pdf.txt"),
        ):
            with self.subTest(tool=tool, relative=relative):
                key = "file_path" if tool == "Read" else "path"
                pattern = {} if tool == "Read" else {"pattern": "x"}
                reason = self.decide(tool, **{key: self.at(relative)}, **pattern)
                self.assert_denied(reason, f"{tool} may not open {spelling}: {UNHELD}")
        # A `..` is refused by its text before the spelling is judged.
        self.assert_denied(self.decide("Read", file_path=self.at("app/../Foo.iX.Test/.editorconfig")), "without '..'")
        self.assertEqual([], guard.read_log(self.run_directory, "csharp-review", 0).read_text("utf-8").splitlines())
        for tool, tool_input in (
            ("Read", {"file_path": self.at("Foo.IX.Test/.editorconfig")}),
            ("Grep", {"pattern": "x", "path": self.at("Foo.IX.Test")}),
            ("Read", {"file_path": self.at("app/trailing")}),
            ("Read", {"file_path": self.at("app/Service.cs")}),
            ("Read", {"file_path": self.at("docs/café.md")}),
            ("Read", {"file_path": self.at("docs/straße.md")}),
            ("Read", {"file_path": self.at("source-snapshot-text/docs/spec.pdf.txt")}),
            ("Read", {"file_path": self.at("source-snapshot.json")}),
            # A search of the whole snapshot, or of the run holding it, walks only the names the snapshot holds.
            ("Grep", {"pattern": "x", "path": str(self.source)}),
            ("Grep", {"pattern": "x", "path": str(self.run_directory)}),
        ):
            with self.subTest(tool=tool, input=tool_input):
                self.assertIsNone(self.decide(tool, **tool_input))

    def test_the_spelling_given_and_the_one_it_resolves_to_are_each_judged(self) -> None:
        # Windows resolves a left-out spelling, a trailing dot, or a short name to the kept file's name, and a link
        # could resolve a held spelling to a left-out one: either spelling the snapshot does not hold denies.
        alias, kept = self.at("Foo.iX.Test/.editorconfig"), self.at("Foo.IX.Test/.editorconfig")
        real = path_containment.resolved_path
        for given, resolves_to in (
            (self.at("Foo.IX.Test./.editorconfig"), kept),
            (self.at("FOOIXT~1.TES/.editorconfig"), kept),
            (self.at("lib/UTIL.py"), self.at("lib/util.py")),
        ):

            def resolves(path: Any, given: str = given, resolves_to: str = resolves_to) -> Path:
                return Path(resolves_to) if str(path) == given else real(path)

            with self.subTest(given=given), mock.patch.object(guard, "resolved_path", resolves):
                self.assert_denied(self.decide("Read", file_path=given), UNHELD)
        for given, resolves_to in ((alias, kept), (kept, alias)):

            def resolved(path: Any, given: str = given, resolves_to: str = resolves_to) -> Path:
                return Path(resolves_to) if str(path) == given else real(path)

            with self.subTest(given=given), mock.patch.object(guard, "resolved_path", resolved):
                self.assert_denied(
                    self.decide("Read", file_path=given), f"may not open Foo.iX.Test/.editorconfig: {UNHELD}"
                )

    def test_below_the_snapshot_only_a_path_its_manifest_holds_spelled_exactly_is_opened(self) -> None:
        self.leave_one_role()
        # Each spelling opens a held file, or a folder holding one, on some file system, though none is a path the
        # manifest leaves out: an allowlist refuses them, and a spelling no one has listed, by one rule.
        for tool, relative in (
            ("Read", "Foo.IX.Test./.editorconfig"),  # a trailing dot Windows drops
            ("Read", "app/trailing.."),
            ("Read", "app/trailing "),  # a trailing space Windows drops
            ("Read", "lib/util.py::$DATA"),  # the file's default stream on NTFS
            ("Read", "FOOIXT~1.TES/.editorconfig"),  # a Windows short name
            ("Read", "docs/nai\u0308ve.md"),  # the decomposed form of a held composed name
            ("Read", "lib/Util.py"),  # another case of a held file no exclusion names
            ("Read", "LIB/util.py"),
            ("Grep", "LIB"),  # another case of a held folder
            ("Glob", "Lib"),
            ("Read", "src/missing.py"),  # no path of the head at all
        ):
            with self.subTest(tool=tool, relative=relative):
                key = "file_path" if tool == "Read" else "path"
                pattern = {} if tool == "Read" else {"pattern": "x"}
                reason = self.decide(tool, **{key: self.at(relative)}, **pattern)
                self.assert_denied(reason, f"{tool} may not open {relative}: {UNHELD}")
        # A pattern's literal folders are judged as a path: a walk may open them as they are spelled.
        for tool, tool_input, spelling in (
            ("Grep", {"pattern": "x", "path": str(self.source), "glob": "LIB/*.py"}, "LIB"),
            ("Grep", {"pattern": "x", "path": str(self.source), "glob": "!Foo.iX.Test/**"}, "Foo.iX.Test"),
            ("Grep", {"pattern": "x", "path": self.at("lib"), "glob": "Sub/*.py"}, "lib/Sub"),
            ("Glob", {"pattern": "Foo.iX.Test/*", "path": str(self.source)}, "Foo.iX.Test"),
            ("Glob", {"pattern": "source/LIB/*", "path": str(self.run_directory)}, "LIB"),
            ("Glob", {"pattern": "Foo.IX.Test./*", "path": str(self.source)}, "Foo.IX.Test."),
        ):
            with self.subTest(tool=tool, input=tool_input):
                self.assert_denied(self.decide(tool, **tool_input), f"{tool} may not open {spelling}: ")
        self.assertEqual([], guard.read_log(self.run_directory, "csharp-review", 0).read_text("utf-8").splitlines())
        for tool, tool_input in (
            ("Read", {"file_path": self.at("lib/util.py")}),
            ("Read", {"file_path": self.at("docs/na\u00efve.md")}),
            ("Grep", {"pattern": "x", "path": self.at("lib")}),
            ("Glob", {"pattern": "*.py", "path": self.at("lib")}),
            # A pattern with no literal folder, or whose literal folders the snapshot holds, filters held names.
            ("Grep", {"pattern": "x", "path": str(self.source), "glob": "**/*.py"}),
            ("Grep", {"pattern": "x", "path": str(self.source), "glob": "*.MD"}),
            ("Grep", {"pattern": "x", "path": str(self.source), "glob": "lib/*.py"}),
            ("Grep", {"pattern": "x", "path": str(self.source), "glob": "Foo.IX.Test/**"}),
            ("Glob", {"pattern": "**/*", "path": str(self.source)}),
            ("Glob", {"pattern": "source/lib/*", "path": str(self.run_directory)}),
            ("Glob", {"pattern": "{lib,docs}/*", "path": str(self.source)}),
        ):
            with self.subTest(tool=tool, input=tool_input):
                self.assertIsNone(self.decide(tool, **tool_input))

    def test_a_manifest_the_guard_cannot_read_denies_every_read_below_the_snapshot_naming_why(self) -> None:
        manifest = self.source / "source-snapshot.json"
        cases: dict[str, Any] = {
            **{f"JSON the reader refuses: {reason}": content for reason, content in UNPARSEABLE_JSON.items()},
            "no manifest": None,
            "a folder in its place": "folder",
            "another schema version": {"schema_version": 2},
            "a field it does not know": {"retained": {}},
            "excluded_paths not an object": {"excluded_paths": ["assets/logo.png"]},
            "fetchable not an object": {"fetchable": []},
            "extracted not an object": {"extracted": []},
            "held not an object": {"held": []},
        }
        for case, content in cases.items():
            with self.subTest(case=case):
                if manifest.is_dir():
                    manifest.rmdir()
                manifest.unlink(missing_ok=True)
                if isinstance(content, bytes):
                    manifest.write_bytes(content)
                elif content == "folder":
                    manifest.mkdir()
                elif content is not None:
                    write_manifest(self.source, source_hashes=dict.fromkeys(self.HELD, self.HASH), **content)
                for tool, relative in (("Read", "app/Service.cs"), ("Grep", "app")):
                    key = "file_path" if tool == "Read" else "path"
                    reason = self.decide(tool, **{key: self.at(relative)}, pattern="x")
                    self.assert_denied(reason, f"the manifest of the review's snapshot {self.source} could not be read")
                # Nothing below the snapshot is named by a search of it whole, or a read elsewhere in the run.
                self.assertIsNone(self.decide("Grep", pattern="x", path=str(self.source)))
                self.assertIsNone(self.decide("Read", file_path=str(self.run_directory / "work" / "x.diff")))

    @unittest.skipIf(sys.platform == "win32", "Windows has no FIFO a folder can hold")
    def test_a_fifo_in_the_manifest_s_place_denies_a_read_below_the_snapshot_before_anything_opens_it(self) -> None:
        # read_bytes() on a FIFO with no writer held the hook until its timeout; its kind is judged before the read.
        manifest = self.source / "source-snapshot.json"
        manifest.unlink()
        os.mkfifo(manifest)  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo
        with writers_opened(manifest) as opened:
            reason = self.decide("Read", file_path=self.at("app/Service.cs"))
        self.assert_denied(reason, f"the manifest of the review's snapshot {self.source} could not be read")
        self.assertEqual([], opened)

    def test_the_hook_as_the_agent_runs_it_reads_the_manifest_and_denies_a_left_out_read(self) -> None:
        # The agent's hook runs the guard through runpy in isolated mode, which puts none of its folders on sys.path,
        # so the guard finds snapshot_manifest only through its own entry there.
        event = {
            "tool_name": "Read",
            "tool_input": {"file_path": self.at("Foo.iX.Test/.editorconfig")},
            "cwd": str(self.outside_cwd),
            "agent_id": OTHER_AGENT,
        }
        variables = dict.fromkeys(("TMPDIR", "TEMP", "TMP", "XDG_RUNTIME_DIR"), str(self.root))
        script = str(SCRIPT_DIRECTORY / "review_guard.py")
        command = [sys.executable, "-I", "-B", "-c", f"import runpy; runpy.run_path({script!r}, run_name='__main__')"]
        claims = private_folder.location(CLAIMS_NAME, self.root)
        for step, file_path, denied in (
            ("claim", self.prompt("sql-review"), None),  # setUp's reviewer holds csharp-review's attempt
            ("left out", self.at("Foo.iX.Test/.editorconfig"), f"may not open Foo.iX.Test/.editorconfig: {UNHELD}"),
            ("held", self.at("Foo.IX.Test/.editorconfig"), None),
        ):
            with self.subTest(step=step):
                stdin = json.dumps({**event, "tool_input": {"file_path": file_path}})
                done = subprocess.run(
                    command, input=stdin.encode(), capture_output=True, env={**os.environ, **variables}, check=False
                )
                self.assertEqual(0, done.returncode, done.stderr)
                if denied is None:
                    self.assertEqual(b"", done.stdout)
                else:
                    self.assertIn(denied, json.loads(done.stdout)["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertTrue((claims / f"{OTHER_AGENT}.json").is_file())


class LocalPathTests(GuardFixture):
    """A path is held to the temporary directory and the skill's folder by its text, before anything resolves it."""

    @contextlib.contextmanager
    def untouched(self, marker: str) -> Any:
        """Fail on any resolve or file test of a path holding `marker`: resolving a path to a host that does not
        answer blocks past the hook's timeout, and Claude Code lets a call through when its hook times out."""
        touched: list[str] = []
        resolve, is_file = path_containment.resolved_path, Path.is_file

        def spy(real: Any) -> Any:
            def call(path: Path, *args: Any, **kwargs: Any) -> Any:
                if marker in os.path.normcase(str(path)):
                    touched.append(str(path))
                return real(path, *args, **kwargs)

            return call

        with mock.patch("review_guard.resolved_path", spy(resolve)), mock.patch.object(Path, "is_file", spy(is_file)):
            yield
        self.assertEqual([], touched, "a path the guard refuses by its text is never resolved or tested")

    def calls(self, path: str) -> list[tuple[str, dict[str, str]]]:
        """Every guarded call that names `path`, as a file, a folder, or a command's run. The command is written as a
        reviewer could write it, not through `self_check_command`, which refuses a run named as a network share by its
        two leading backslashes before any reviewer starts, so the guard's own denial is what each call meets. The run
        is `path` as written, never through `Path`, which on Windows turns a share's leading `//` into the two
        backslashes no command the guard accepts can hold."""
        script = review_run.command_script("review_pipeline.py")
        return [
            ("Read", {"file_path": path}),
            ("Grep", {"pattern": "class", "path": path}),
            ("Glob", {"pattern": "*.cs", "path": path}),
            ("Write", {"file_path": path}),
            ("Edit", {"file_path": path}),
            ("Bash", {"command": review_run.SELF_CHECK_COMMAND.format(script=script, run=path, role="csharp-review")}),
        ]

    def test_network_and_device_paths_are_denied_by_their_text(self) -> None:
        marker = "unreachable.invalid"
        paths = [f"//{marker}/share/code-review-run-abc/work/csharp-review.prompt.md"]
        if sys.platform == "win32":
            paths += [
                f"\\\\{marker}\\share\\code-review-run-abc\\work\\csharp-review.prompt.md",
                f"\\\\?\\UNC\\{marker}\\share\\x.cs",
                f"//?/UNC/{marker}/share/x.cs",
                f"\\\\.\\{marker}\\x.cs",
                f"\\\\?\\{self.run_directory / marker}",  # a device spelling of a path in the run
            ]
        with self.untouched(marker):
            for path in paths:
                with self.subTest(path=path, claimed=False):
                    self.assert_denied(self.decide("Read", file_path=path), "not a network or device path")
            self.assert_no_claim("a denied first read claims nothing")
            self.claim()
            for path in paths:
                for tool, tool_input in self.calls(path):
                    with self.subTest(path=path, tool=tool):
                        expected = "not a network or device path"
                        if tool == "Bash" and "\\\\" in path:
                            # Bash reads two backslashes in a command's double quotes as one, so no command the guard
                            # accepts holds this spelling, and prepare refuses a run named by it: the exact-command
                            # rule denies it first. The share's `//` spellings keep the path rule for Bash.
                            expected = (
                                "run no command except the self-check and source commands the prompt gives, exactly "
                                "as written"
                            )
                        self.assert_denied(self.decide(tool, **tool_input), expected)
            # A relative path names the session's working directory, which a hook event may give as a network one.
            event = {"tool_name": "Read", "tool_input": {"file_path": "x.cs"}, "agent_id": AGENT}
            reason = guard.decide({**event, "cwd": f"//{marker}/share"})
            self.assert_denied(reason, "not a network or device path")

    def test_a_path_outside_the_temporary_directory_and_the_skill_is_denied_unresolved(self) -> None:
        marker = "unreachable-mount"
        outside = Path(self.root.anchor) / marker
        paths = [str(outside / "code-review-run-abc" / "work" / "csharp-review.prompt.md"), str(outside / "x.cs")]
        if sys.platform == "win32":
            drive = next(f"{letter}:" for letter in "ZYXWVUTSRQ" if not self.root.anchor.upper().startswith(letter))
            paths += [f"{drive}\\{marker}\\x.cs", f"{drive}{marker}\\x.cs"]  # another drive, and drive-relative
        with self.untouched(marker):
            for path in paths:
                with self.subTest(path=path, claimed=False):
                    self.assert_denied(self.decide("Read", file_path=path), "is outside every folder it may use")
            self.claim()
            for path in paths:
                for tool, tool_input in self.calls(path):
                    with self.subTest(path=path, tool=tool):
                        self.assert_denied(self.decide(tool, **tool_input), "is outside every folder it may use")
            event = {"tool_name": "Read", "tool_input": {"file_path": "x.cs"}, "agent_id": AGENT}
            self.assert_denied(guard.decide({**event, "cwd": str(outside)}), "is outside every folder it may use")

    def test_a_dot_dot_under_the_temporary_directory_is_denied_by_its_text_wherever_it_leads(self) -> None:
        # `<T>/link/..` is `<T>` by its text, and the folder holding the link's target through the link, where
        # review_source.py, which resolves the run it is given, and a file system that follows the link first read it;
        # another account may own such a link in a shared temporary directory and change it after any check. So a `..`
        # there is denied, as is one with no link before it, which nothing the pipeline writes holds either.
        elsewhere = self.root / "elsewhere"
        (elsewhere / "deep").mkdir(parents=True)
        directory_link(self.root / "link", elsewhere / "deep")
        decoy = make_run(elsewhere / self.run_directory.name, ["csharp-review"])
        (decoy / "source" / "app" / "Service.cs").write_text("class Decoy {}\n", encoding="utf-8")
        self.claim()
        for through in (self.root / "link" / ".." / self.run_directory.name, self.run_directory / "work" / ".."):
            fetch, search = source_commands(through, "csharp-review")
            for tool, tool_input in (
                ("Read", {"file_path": str(through / "source" / "app" / "Service.cs")}),
                ("Grep", {"pattern": "class", "path": str(through / "source")}),
                ("Glob", {"pattern": "*.cs", "path": str(through / "source" / "app")}),
                ("Write", {"file_path": str(through / "work" / "csharp-review.result.json")}),
                ("Edit", {"file_path": str(through / "work" / "csharp-review.result.json")}),
                ("Bash", {"command": review_run.self_check_command(through, "csharp-review")}),
                ("Bash", {"command": filled(fetch, "app/Service.cs")}),
                ("Bash", {"command": filled(search, "class")}),
            ):
                with self.subTest(tool=tool, tool_input=tool_input):
                    self.assert_denied(self.decide(tool, **tool_input), f"give the path without '..': {through.parent}")
        # The reason names the folder the `..` steps back out of and why its text is not enough, whole.
        given = self.root / "link" / ".." / self.run_directory.name / "source" / "app" / "Service.cs"
        self.assertEqual(
            f"Code-review reviewer boundary: give the path without '..': {given} steps back out of "
            f"{self.root / 'link'}, and a link there could name another folder than its text does.",
            self.decide("Read", file_path=str(given)),
        )
        # A first read through it claims nothing.
        self.unclaim()
        through = self.root / "link" / ".." / self.run_directory.name / "work" / "csharp-review.prompt.md"
        self.assert_denied(self.decide("Read", file_path=str(through)), "give the path without '..'")
        self.assert_no_claim()
        self.assertFalse(guard.claimed(decoy, "csharp-review", 0))
        self.assertFalse(guard.claimed(self.run_directory, "csharp-review", 0))

    def test_a_dot_dot_out_of_a_folder_outside_every_root_is_denied_unresolved(self) -> None:
        # A `..` may step back out of a folder no text gate judged, such as a mount, which a resolve would ask.
        marker = "unreachable-mount"
        outside = Path(self.root.anchor) / marker / "share"
        climbs = len(outside.parts) - 1
        back = outside.joinpath(*[".."] * climbs, *self.run_directory.relative_to(self.root.anchor).parts)
        self.assertEqual(self.run_directory, Path(os.path.normpath(back)))
        with self.untouched(marker):
            self.assert_denied(
                self.decide("Read", file_path=str(back / "work" / "csharp-review.prompt.md")),
                f"steps back out of {outside}",
            )
            self.assert_no_claim()
            self.claim()
            for tool, tool_input in self.calls(str(back / "source" / "app" / "Service.cs")):
                with self.subTest(tool=tool):
                    self.assert_denied(self.decide(tool, **tool_input), "give the path without '..'")

    def test_a_dot_dot_in_the_skills_folder_is_allowed_where_both_readings_agree(self) -> None:
        # review-prs's grant names this skill's scripts as `${CLAUDE_SKILL_DIR}/../ejryan89-code-review-core/...`, which
        # steps back out of a skill's folder in the user's own skills folder.
        self.claim()
        core = SCRIPT_DIRECTORY.parent
        script = core.parent / "review-prs" / ".." / core.name / "scripts" / "review_pipeline.py"
        command = review_run.SELF_CHECK_COMMAND.format(script=script, run=self.run_directory, role="csharp-review")
        self.assertIsNone(self.decide("Bash", command=command))
        self.assertIsNone(
            self.decide("Read", file_path=str(core / "scripts" / ".." / "references" / "generic-reviewer.md"))
        )

    def test_a_git_bash_drive_path_is_judged_as_the_drive_it_names_on_windows_alone(self) -> None:
        # Joined to the working directory, a drive path is itself on Windows, and on macOS and Linux, where no path has
        # a drive, a name under it: either way the spelling the guard read is seen.
        cwd = self.outside_cwd
        for platform, given, read in (
            ("win32", "/c/Review Runs/prompt.md", "C:/Review Runs/prompt.md"),
            ("win32", "/cd/Review Runs/prompt.md", "/cd/Review Runs/prompt.md"),
            ("linux", "/c/Review Runs/prompt.md", "/c/Review Runs/prompt.md"),
        ):
            with self.subTest(platform=platform, given=given), mock.patch.object(sys, "platform", platform):
                self.assertEqual((cwd / read, cwd / read), guard._given(given, cwd))

    def test_a_segment_windows_reads_as_dot_dot_is_denied_by_its_text_everywhere(self) -> None:
        # Windows drops a path segment's trailing dots and spaces, so `.. `, `...`, and `.. .` step back out of the
        # folder before them there, while the guard's text reading takes each for a name. Each is denied by its text,
        # on every platform and in every folder, the skills folder included, before anything resolves it.
        core = SCRIPT_DIRECTORY.parent
        self.claim()
        for segment in (".. ", "...", ".. .", "..  ", "....", ".. .."):
            with self.subTest(segment=segment):
                result = self.run_directory / "work" / segment / "work" / "csharp-review.result.json"
                script = core.parent / "review-prs" / segment / core.name / "scripts" / "review_pipeline.py"
                command = review_run.SELF_CHECK_COMMAND.format(
                    script=script, run=self.run_directory, role="csharp-review"
                )
                for tool, tool_input in (
                    ("Read", {"file_path": str(self.run_directory / "work" / segment / "work" / "x.md")}),
                    ("Write", {"file_path": str(result)}),
                    ("Read", {"file_path": str(core / "scripts" / segment / "references" / "generic-reviewer.md")}),
                    ("Bash", {"command": command}),
                ):
                    with self.subTest(tool=tool, tool_input=tool_input):
                        self.assert_denied(
                            self.decide(tool, **tool_input),
                            f"give the path without {segment!r}, which Windows reads as '..'",
                        )
        # A first read through one claims nothing.
        self.unclaim()
        through = self.run_directory / "work" / ".. " / "work" / "csharp-review.prompt.md"
        self.assert_denied(self.decide("Read", file_path=str(through)), "which Windows reads as '..'")
        self.assert_no_claim()

    def test_a_dot_dot_out_of_the_skills_folder_itself_is_denied_by_its_text(self) -> None:
        # No grant or prompt steps out of the skills folder itself, and the folder above it is no longer one only the
        # user can write, so a link there could name another folder than the text does.
        self.claim()
        core = SCRIPT_DIRECTORY.parent
        script = core.parent / ".." / core.parent.name / core.name / "scripts" / "review_pipeline.py"
        command = review_run.SELF_CHECK_COMMAND.format(script=script, run=self.run_directory, role="csharp-review")
        self.assert_denied(self.decide("Bash", command=command), "give the path without '..'")
        self.assert_denied(
            self.decide("Read", file_path=str(core.parent / ".." / core.parent.name / core.name / "SKILL.md")),
            "give the path without '..'",
        )

    def test_a_dot_dot_after_a_link_in_the_skills_folder_must_name_one_path_by_either_reading(self) -> None:
        # The skills folder stands in for the temporary root here, so the run lies in it; a `..` after a link there is
        # allowed only where following the link and reading the text name one path. On Windows, which reads every
        # `..` by its text, as the guard's resolve does there, a junction's `..` names the text's path, and is allowed.
        elsewhere = self.root / "elsewhere"
        (elsewhere / "deep").mkdir(parents=True)
        directory_link(self.root / "link", elsewhere / "deep")
        make_run(elsewhere / self.run_directory.name, ["csharp-review"])
        source = self.run_directory / "source" / "app" / "Service.cs"
        source.write_text("class Service {}\n", encoding="utf-8")
        through = self.root / "link" / ".." / self.run_directory.name / "source" / "app" / "Service.cs"
        with mock.patch.object(guard, "SKILLS_FOLDERS", (self.root,)):
            self.claim()
            self.assertIsNone(
                self.decide("Read", file_path=str(self.run_directory / "work" / ".." / "source" / "app" / "Service.cs"))
            )
            reason = self.decide("Read", file_path=str(through))
            if sys.platform == "win32":
                self.assertIsNone(reason)
            else:
                self.assert_denied(reason, f"give the path without '..': {through} names another folder through a link")

    def test_local_paths_under_the_run_and_the_skill_are_resolved_and_allowed(self) -> None:
        roundabout = self.run_directory / "work" / ".." / "work" / "csharp-review.prompt.md"
        self.assert_denied(self.decide("Read", file_path=str(roundabout)), "give the path without '..'")
        self.claim()
        self.assertIsNone(self.decide("Read", file_path=str(self.run_directory / "source" / "app" / "Service.cs")))
        self.assertIsNone(self.decide("Read", file_path=str(guard.REFERENCES / "generic-reviewer.md")))
        self.assertIsNone(self.decide("Grep", pattern="class", path=str(self.run_directory / "source")))
        self.assertIsNone(self.decide("Write", file_path=self.result()))
        self.assertIsNone(
            self.decide("Bash", command=review_run.self_check_command(self.run_directory, "csharp-review"))
        )
        event = {"tool_name": "Read", "tool_input": {"file_path": "app/Service.cs"}, "agent_id": AGENT}
        self.assertIsNone(guard.decide({**event, "cwd": str(self.run_directory / "source")}))
        # Inside the roots, the resolved path is still held to the claimed run.
        self.assert_denied(self.decide("Read", file_path=str(self.checkout / "app" / "x.cs")), "may only look inside")


class ReadLogTests(GuardFixture):
    """The guard logs each snapshot file a reviewer reads to the read log of the attempt it claimed, which only `check`
    and `finalize` read."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.source = self.run_directory / "source"
        (self.source / "app" / "Service.cs").write_text("class Service {}\n", encoding="utf-8")
        (self.source / "app" / "Role.cs").write_text("class Role {}\n", encoding="utf-8")
        write_manifest(self.source, source_hashes=dict.fromkeys(("app/Service.cs", "app/Role.cs"), "b" * 64))

    def logged(self, role: str = "csharp-review") -> list[str]:
        return [
            json.loads(line) for line in guard.read_log(self.run_directory, role, 0).read_text("utf-8").splitlines()
        ]

    def counts(self) -> dict[str, Any]:
        """What finalize counts of every attempt's log, for the roles and attempts run.json names."""
        state = json.loads((self.run_directory / "run.json").read_text(encoding="utf-8"))
        return dict(review_dispatch.count_reads(self.run_directory, state))

    @staticmethod
    def entry(relative: str) -> str:
        """A path as the log names it: relative to the snapshot, as the reviewer spelled it; review_dispatch keys it
        as the snapshot's file system compares names."""
        return Path(relative).as_posix()

    def test_counting_skips_a_log_line_the_parser_refuses_and_counts_the_others(self) -> None:
        log = guard.read_log(self.run_directory, "csharp-review", 0)
        lines = [json.dumps("app/Service.cs").encode(), *UNPARSEABLE_JSON.values(), json.dumps("app/Role.cs").encode()]
        log.write_bytes(b"\n".join(lines) + b"\n")
        size = sum((self.source / "app" / name).stat().st_size for name in ("Service.cs", "Role.cs"))
        self.assertEqual({"csharp-review": {"files": 2, "bytes": size, "searches": 0}}, self.counts())
        self.assertTrue(log.exists(), "counting only reads a log")

    def test_counting_refuses_a_log_line_that_is_json_of_another_shape_by_its_line(self) -> None:
        # A well-formed line the guard never writes is not a write it was stopped in: counting past it would judge the
        # log whole when something else wrote to it.
        counted = guard.read_log(self.run_directory, "csharp-review", 0)
        counted.write_text(json.dumps("app/Role.cs") + "\n", encoding="utf-8")
        log = guard.read_log(self.run_directory, "sql-review", 0)
        # Not a search either: an object with another key, or another value, or more keys; nor a read of the diff:
        # one whose lines are not three whole numbers, first at least 1, in order, or with another key beside them.
        shapes = (
            "[]",
            "1",
            "null",
            "true",
            '{"searched": "Grep"}',
            '{"search": 1}',
            '{"search": "Grep", "path": "a"}',
            '{"diff": [0, 1, 2]}',
            '{"diff": [2, 1, 3]}',
            '{"diff": [1, 3, 2]}',
            '{"diff": [1, 2]}',
            '{"diff": [1, true, 3]}',
            '{"diff": [1, 2.0, 3]}',
            '{"diff": "1-2"}',
            '{"diff": [1, 2, 3], "search": "Grep"}',
            '{"unmatched": [0, 2]}',
            '{"unmatched": [3, 2]}',
            '{"unmatched": [1, 2, 3]}',
            '{"unmatched": [1, true]}',
            '{"unmatched": [1, 2], "diff": [1, 1, 2]}',
        )
        for shape in shapes:
            with self.subTest(shape):
                log.write_text(f'"app/Service.cs"\n{{"search": "Grep"}}\n{shape}\n"app/Role.cs"\n', encoding="utf-8")
                with self.assertRaises(review_run.PipelineError) as raised:
                    self.counts()
                self.assertEqual(
                    f"{log} line 3 is JSON but not a snapshot path, a search, a read of the role's diff, a line of it "
                    "no Read returned whole, the stops mark of a claim made through the tracked command, or the ended "
                    "mark of its reviewer's end, the only entries the reviewer guard writes, so its reads cannot be "
                    "counted",
                    str(raised.exception),
                )
                self.assertTrue(log.exists() and counted.exists(), "no log is removed")

    def test_counting_accepts_an_unmatched_line_at_either_end_of_the_diffs_count(self) -> None:
        # A Read can start at the diff's first line and at its last, so the guard writes an unmatched entry at either;
        # the refusal above holds the entries just past each end, line 0 and a line past the count.
        log = guard.read_log(self.run_directory, "sql-review", 0)
        size = (self.source / "app" / "Service.cs").stat().st_size
        for shape in ('{"unmatched": [1, 1]}', '{"unmatched": [1, 2]}', '{"unmatched": [2, 2]}'):
            with self.subTest(shape):
                log.write_text(f'"app/Service.cs"\n{shape}\n', encoding="utf-8")
                self.assertEqual({"files": 1, "bytes": size, "searches": 0}, self.counts()["sql-review"])

    def test_a_claim_records_its_run_and_role_and_a_refused_one_leaves_no_claim(self) -> None:
        # A claim the JSON writer refuses fails the guard's evaluation, which the hook turns into a denial, and leaves
        # no empty claim file a later call would read as unreadable.
        refused = json_writer.JsonWriteRefused("the value holds a lone surrogate U+DCFF")
        with (
            mock.patch.object(json_writer, "dumps", side_effect=refused),
            self.assertRaises(json_writer.JsonWriteRefused),
        ):
            self.decide("Read", file_path=self.prompt("csharp-review"))
        self.assertFalse((self.claims / f"{AGENT}.json").exists())
        self.claim()
        claim = json.loads((self.claims / f"{AGENT}.json").read_text(encoding="utf-8"))
        self.assertEqual("csharp-review", claim["role"])
        self.assertEqual(guard.run_root(Path(self.prompt("csharp-review"))), Path(claim["run"]))

    def test_a_claim_starts_the_log_and_each_snapshot_file_read_is_logged(self) -> None:
        log = guard.read_log(self.run_directory, "csharp-review", 0)
        self.assertEqual(self.run_directory / "work" / "reads-csharp-review.0.log", log)
        self.assertFalse(log.exists())
        self.leave_one_role()
        self.claim()
        self.assertEqual([], self.logged(), "a claim starts an empty log, so a guarded reviewer is told from others")
        service = str(self.source / "app" / "Service.cs")
        for tool, tool_input in (
            ("Read", {"file_path": service}),
            ("Read", {"file_path": service, "offset": 10}),  # read again: check counts it once
            ("Grep", {"pattern": "class", "path": str(self.source / "app" / "Role.cs")}),  # a search of one file
            # Searches, each logged as one: of the snapshot, a folder in it, and the run folder holding it.
            ("Grep", {"pattern": "class", "path": str(self.source)}),
            ("Grep", {"pattern": "class", "path": str(self.source / "app")}),
            ("Glob", {"pattern": "**/*.cs", "path": str(self.source)}),
            ("Grep", {"pattern": "class", "path": str(self.run_directory)}),
            ("Glob", {"pattern": "**/*.cs", "path": str(self.run_directory)}),
            # Allowed, but neither a read of a snapshot file nor a search of the snapshot: a pattern under one file,
            # the work folder, and the work, reviewer, and reference files.
            ("Glob", {"pattern": "*", "path": service}),
            ("Read", {"file_path": str(self.source / "app")}),  # a Read of a folder reads no file and is no search
            ("Grep", {"pattern": "class", "path": str(self.run_directory / "work")}),
            ("Glob", {"pattern": "*", "path": str(self.run_directory / "work")}),
            ("Read", {"file_path": str(self.run_directory / "work" / "csharp-review.diff")}),
            ("Grep", {"pattern": "class", "path": str(self.run_directory / "work" / "csharp-review.diff")}),
            ("Read", {"file_path": str(self.run_directory / "reviewer" / ".claude" / "agents" / "csharp-review.md")}),
            ("Read", {"file_path": str(guard.REFERENCES / "generic-reviewer.md")}),
            ("Grep", {"pattern": "class", "path": str(guard.REFERENCES)}),
        ):
            with self.subTest(tool=tool, input=tool_input):
                self.assertIsNone(self.decide(tool, **tool_input))
        # A denied read or search is not logged, and a reviewer cannot write its log. A file or folder the snapshot
        # does not hold is denied, since another spelling of a held one would open it.
        self.assert_denied(self.decide("Read", file_path=str(self.source / "app" / "Missing.cs")))
        self.assert_denied(self.decide("Grep", pattern="class", path=str(self.source / "missing")))
        self.assert_denied(self.decide("Read", file_path=str(self.other_run / "source" / "app" / "Service.cs")))
        self.assert_denied(self.decide("Grep", pattern="class", path=str(self.other_run / "source")))
        self.assert_denied(self.decide("Write", file_path=str(log), content="[]"))
        self.assert_denied(self.decide("Read", file_path=str(self.source / "app" / ".." / "app" / "Service.cs")))
        self.assertEqual(
            [
                *[self.entry("app/Service.cs")] * 2,
                self.entry("app/Role.cs"),
                *[guard.search_entry(tool) for tool in ("Grep", "Grep", "Glob", "Grep", "Glob")],
            ],
            self.logged(),
        )
        size = sum((self.source / "app" / name).stat().st_size for name in ("Service.cs", "Role.cs"))
        self.assertEqual({"csharp-review": {"files": 2, "bytes": size, "searches": 5}}, self.counts())

    def test_counting_sums_each_attempt_s_log_each_counting_its_own_distinct_files(self) -> None:
        # Each attempt is a reviewer of its own: a file two attempts read counts once for each, and a file one
        # attempt read twice counts once. A log past the current attempt, which no claim makes, is never read.
        self.claim()
        service, role_file = (str(self.source / "app" / name) for name in ("Service.cs", "Role.cs"))
        self.assertIsNone(self.decide("Read", file_path=service))
        self.assertIsNone(self.decide("Grep", pattern="class", path=str(self.source)))
        retry_prompt, _ = self.set_aside()
        self.assertIsNone(self.decide("Read", agent=OTHER_AGENT, file_path=retry_prompt))
        for read in (service, service, role_file):
            self.assertIsNone(self.decide("Read", agent=OTHER_AGENT, file_path=read))
        guard.read_log(self.run_directory, "csharp-review", 2).write_text('"app/Role.cs"\n', encoding="utf-8")
        self.assertEqual([self.entry("app/Service.cs"), guard.search_entry("Grep")], self.logged())
        sizes = {name: (self.source / "app" / name).stat().st_size for name in ("Service.cs", "Role.cs")}
        self.assertEqual(
            {"csharp-review": {"files": 3, "bytes": 2 * sizes["Service.cs"] + sizes["Role.cs"], "searches": 1}},
            self.counts(),
        )
        self.assertEqual(self.counts(), self.counts(), "counting again gives the same counts")

    def test_a_read_file_it_cannot_stat_fails_the_count_and_keeps_every_log_for_the_rerun(self) -> None:
        logs = [guard.read_log(self.run_directory, role, 0) for role in ("csharp-review", "sql-review")]
        logs[0].write_text(json.dumps("app/Role.cs") + "\n", encoding="utf-8")
        logs[1].write_text("".join(json.dumps(entry) + "\n" for entry in ("app/Service.cs", "app")), encoding="utf-8")
        with unstatable(self.source / "app" / "Service.cs"), self.assertRaises(PermissionError) as raised:
            self.counts()
        self.assertIn("Service.cs", str(raised.exception))
        self.assertTrue(all(log.exists() for log in logs), "every log stays for the rerun")
        sizes = {name: (self.source / "app" / name).stat().st_size for name in ("Role.cs", "Service.cs")}
        self.assertEqual(
            {
                "csharp-review": {"files": 1, "bytes": sizes["Role.cs"], "searches": 0},
                "sql-review": {"files": 1, "bytes": sizes["Service.cs"], "searches": 0},
            },
            self.counts(),
            "the folder a log names is no file read",
        )

    def test_a_logged_path_holding_a_nul_counts_for_nothing_and_the_others_are_counted(self) -> None:
        log = guard.read_log(self.run_directory, "csharp-review", 0)
        log.write_text(
            "".join(json.dumps(entry) + "\n" for entry in ("app/Role.cs\0.txt", "app/Role.cs")), encoding="utf-8"
        )
        size = (self.source / "app" / "Role.cs").stat().st_size
        self.assertEqual({"csharp-review": {"files": 1, "bytes": size, "searches": 0}}, self.counts())
        self.assertTrue(log.exists(), "counting only reads a log")

    def test_each_role_has_its_own_log(self) -> None:
        self.claim()
        self.claim("sql-review", agent=OTHER_AGENT)
        self.assertIsNone(self.decide("Read", file_path=str(self.source / "app" / "Role.cs")))
        self.assertIsNone(self.decide("Read", agent=OTHER_AGENT, file_path=str(self.source / "app" / "Service.cs")))
        self.assertEqual([self.entry("app/Role.cs")], self.logged())
        self.assertEqual([self.entry("app/Service.cs")], self.logged("sql-review"))

    def test_only_a_claim_makes_a_log_and_a_set_aside_reviewer_never_writes_to_its_retry_s(self) -> None:
        # A read appends only to the log of the attempt its claim names, and only while that log is there; once
        # run.json names the next attempt, the set-aside reviewer is denied, so no read of it lands in the retry's log,
        # which only the retry's own claim starts.
        log = guard.read_log(self.run_directory, "csharp-review", 0)
        retry_log = guard.read_log(self.run_directory, "csharp-review", 1)
        self.claim()
        log.unlink()  # gone, as a log is only once its run is removed
        self.assertIsNone(self.decide("Read", file_path=str(self.source / "app" / "Service.cs")))
        self.assertIsNone(self.decide("Grep", pattern="class", path=str(self.source)))
        self.assertFalse(log.exists(), "a read or a search appends only to a log a claim made")
        log.touch()
        retry_prompt, _ = self.set_aside()
        self.assert_denied(self.decide("Read", file_path=str(self.source / "app" / "Service.cs")), "set this reviewer")
        self.assertFalse(retry_log.exists(), "a set-aside reviewer's call starts no log of the retry")
        self.assertFalse(guard.claimed(self.run_directory, "csharp-review", 1))
        self.assertIsNone(
            self.decide("Read", agent=OTHER_AGENT, file_path=retry_prompt)
        )  # the retry starts its own log
        self.assertIsNone(self.decide("Read", agent=OTHER_AGENT, file_path=str(self.source / "app" / "Role.cs")))
        self.assertEqual([], log.read_text(encoding="utf-8").splitlines())
        self.assertEqual(
            [self.entry("app/Role.cs")],
            [json.loads(line) for line in retry_log.read_text(encoding="utf-8").splitlines()],
        )

    def test_an_allowed_source_search_is_logged_to_the_claimed_attempt_and_a_fetch_is_not(self) -> None:
        # The process the source command starts cannot tell which attempt ran it, so the guard counts the search as
        # it allows the command; a fetch counts through the Read of the file it prints, and a denied command counts
        # nothing.
        fetch, search = source_commands(self.run_directory, "csharp-review")
        self.claim()
        self.assertIsNone(self.decide("Bash", command=search.replace("<pattern>", "Service")))
        self.assertIsNone(self.decide("Bash", command=fetch.replace("<path>", "app/Service.cs")))
        other_search = source_commands(self.other_run, "csharp-review")[1].replace("<pattern>", "x")
        self.assert_denied(self.decide("Bash", command=other_search))
        self.assertEqual([guard.search_entry("source-search")], self.logged())
        retry_prompt, _ = self.set_aside()
        self.assertIsNone(self.decide("Read", agent=OTHER_AGENT, file_path=retry_prompt))
        self.assertIsNone(self.decide("Bash", agent=OTHER_AGENT, command=search.replace("<pattern>", "Role")))
        self.assert_denied(self.decide("Bash", command=search.replace("<pattern>", "Role")), "set this reviewer")
        retry_log = guard.read_log(self.run_directory, "csharp-review", 1)
        self.assertEqual(
            [guard.search_entry("source-search")],
            [json.loads(line) for line in retry_log.read_text(encoding="utf-8").splitlines()],
        )
        self.assertEqual({"csharp-review": {"files": 0, "bytes": 0, "searches": 2}}, self.counts())

    def test_appending_to_a_read_log_never_creates_it(self) -> None:
        log = guard.read_log(self.run_directory, "csharp-review", 0)
        with self.assertRaises(FileNotFoundError):
            guard.append_to_log(log, '"app/Role.cs"\n')
        self.assertFalse(log.exists())
        log.parent.mkdir(exist_ok=True)
        log.mkdir()
        with self.assertRaises(OSError):
            guard.append_to_log(log, '"app/Role.cs"\n')
        log.rmdir()
        log.write_text('"app/Service.cs"\n', encoding="utf-8")
        guard.append_to_log(log, '"app/Role.cs"\n')
        self.assertEqual(['"app/Service.cs"', '"app/Role.cs"'], log.read_text(encoding="utf-8").splitlines())

    def test_a_log_that_cannot_be_written_never_denies_a_read(self) -> None:
        self.claim()
        log = guard.read_log(self.run_directory, "csharp-review", 0)
        log.unlink()
        log.mkdir()  # a folder where the claim's log was, which no read can append to
        self.assertIsNone(self.decide("Read", file_path=str(self.source / "app" / "Service.cs")))

    def test_a_folder_where_the_read_log_is_shows_no_claim(self) -> None:
        # Only the log the claim creates proves the guard held the role. A folder in its place, which the claim cannot
        # replace, proves nothing, so the role reads as unclaimed, never as one the guard held, and the claim it would
        # leave with no log is denied.
        guard.read_log(self.run_directory, "csharp-review", 0).mkdir(parents=True)
        self.assertIsNotNone(self.decide("Read", file_path=self.prompt()))
        self.claim("sql-review", agent=OTHER_AGENT)
        self.assertEqual(
            (False, True),
            (guard.claimed(self.run_directory, "csharp-review", 0), guard.claimed(self.run_directory, "sql-review", 0)),
        )

    def test_a_folder_where_the_read_log_is_counts_nothing_and_its_role_is_refused_as_unguarded(self) -> None:
        # check and finalize read the same evidence one way: a folder is no log, so finalize counts nothing for its
        # role, never failing on it, and check refuses the role as one no guard held.
        log = guard.read_log(self.run_directory, "csharp-review", 0)
        log.mkdir(parents=True)
        state: Any = {
            **json.loads((self.run_directory / "run.json").read_text(encoding="utf-8")),
            "runtime": "claude-code",
            "dispatch": "subagents",
        }
        self.assertEqual({}, self.counts())
        self.assertTrue(log.is_dir(), "a folder that is no log is left as it is")
        self.assertEqual(
            {"csharp-review": guard.UNGUARDED.format(remedy=review_dispatch.UNGUARDED_REMEDY)},
            review_dispatch.unguarded_roles(self.run_directory, state, ["csharp-review"]),
        )

    def test_a_read_the_log_cannot_hold_is_allowed_uncounted_and_the_boundary_still_holds(self) -> None:
        # A path holding a lone surrogate, which a file name on Linux may, is a line no UTF-8 log can hold.
        self.claim()
        refused = json_writer.JsonWriteRefused("the value holds a lone surrogate U+DC80, which UTF-8 cannot encode")
        with mock.patch.object(json_writer, "dumps", side_effect=refused):
            self.assertIsNone(self.decide("Read", file_path=str(self.source / "app" / "Service.cs")))
            self.assert_denied(self.decide("Read", file_path=str(self.checkout / "app" / "Service.cs")))
        self.assertEqual([], self.logged())


def read_lines(data: bytes) -> list[str]:
    """A file's lines as Claude Code's Read returns them: split at LF alone, each without one CR before its LF, the
    first without a byte-order mark, and the empty line after a last LF included."""
    lines = [line.removesuffix(b"\r").decode("utf-8") for line in data.split(b"\n")]
    return [lines[0].removeprefix("\ufeff"), *lines[1:]]


def returned(path: str | Path, first: int, lines: int) -> str:
    """The content a Read of `lines` lines from line `first` returns: the file's own lines where the file exists, as
    Read joins them, and synthetic text for a file the test never wrote."""
    target = Path(path)
    if not target.is_file():
        return "".join(f"+ {number} | synthetic line\n" for number in range(first, first + lines))
    return "\n".join(read_lines(target.read_bytes())[first - 1 : first - 1 + lines])


def read_event(
    path: str | Path, first: int, lines: int, total: int, *, agent: str | None = AGENT, cwd: Path | None = None
) -> dict[str, Any]:
    """A PostToolUse event of a Read, in the shape Claude Code gives it: `lines` lines returned from line `first` of a
    file Read numbers `total` lines, with the file's own text as Read returns it."""
    event: dict[str, Any] = {
        "hook_event_name": "PostToolUse",
        "tool_name": "Read",
        "tool_input": {"file_path": str(path), "offset": first, "limit": lines},
        "tool_response": {
            "type": "text",
            "file": {
                "filePath": str(path),
                "content": returned(path, first, lines),
                "numLines": lines,
                "startLine": first,
                "totalLines": total,
            },
        },
        "cwd": str(cwd or Path.cwd()),
    }
    if agent is not None:
        event["agent_id"] = agent
    return event


def console_stdin(event: dict[str, Any] | bytes) -> io.TextIOWrapper:
    """A hook's stdin as Windows gives it: the event's UTF-8 bytes, as Claude Code writes them, behind a text stream
    that decodes with the console's code page, cp1252, whatever this machine's locale is. Code page 1252 leaves 0x9D,
    the last byte of U+201D, undefined."""
    data = event if isinstance(event, bytes) else json.dumps(event, ensure_ascii=False).encode("utf-8")
    return io.TextIOWrapper(io.BytesIO(data), encoding="cp1252")


class DiffReadCountTests(GuardFixture):
    """The PostToolUse hook counts what each Read of a reviewer's own diff returned, as Claude Code's tool response
    says, in the read log of the attempt it claimed, and never decides anything."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.diff = self.run_directory / "work" / "csharp-review.diff"
        self.diff.write_text("".join(f"+ {number} | line\n" for number in range(1, 41)), encoding="utf-8")

    def logged(self, role: str = "csharp-review", attempt: int = 0) -> list[Any]:
        log = guard.read_log(self.run_directory, role, attempt)
        return [json.loads(line) for line in log.read_text("utf-8").splitlines()] if log.is_file() else []

    def test_each_read_of_the_diff_logs_the_lines_the_tool_returned(self) -> None:
        self.claim()
        guard.count_diff_read(read_event(self.diff, 1, 10, 41))
        guard.count_diff_read(read_event(self.diff, 31, 11, 41))  # the last page holds the empty line after the LF
        self.assertEqual([{"diff": [1, 10, 41]}, {"diff": [31, 41, 41]}], self.logged())

    def write_quoted_diff(self) -> None:
        """A diff each of whose lines holds U+201D, as UTF-8."""
        quoted = "".join(f"+ {number} | a \u201cquoted\u201d line\n" for number in range(1, 41))
        self.diff.write_text(quoted, encoding="utf-8")

    def test_the_hook_reads_its_event_as_utf8_whatever_the_console_code_page(self) -> None:
        # A diff holding U+201D, whose event the Windows console's code page cannot decode: the Read is counted
        # as for any other diff.
        self.write_quoted_diff()
        self.claim()
        event = {**read_event(self.diff, 1, 10, 41), "agent_type": guard.reviewer_agent_type(skill_roots.plugin_name())}
        with mock.patch.object(sys, "stdin", console_stdin(event)):
            self.assertEqual(0, guard.post_hook())
        self.assertEqual([{"diff": [1, 10, 41]}], self.logged())

    def test_an_event_that_is_not_utf8_counts_nothing(self) -> None:
        # Claude Code writes every event as UTF-8, so one that is not was not written by it whole: none of its Read is
        # credited, not even the lines its stray byte leaves alone, and check runs the role again.
        self.write_quoted_diff()
        self.claim()
        event = {**read_event(self.diff, 1, 10, 41), "agent_type": guard.reviewer_agent_type(skill_roots.plugin_name())}
        stray = json.dumps(event, ensure_ascii=False).encode("utf-8").replace("\u201d".encode(), b"\x9d", 1)
        with mock.patch.object(sys, "stdin", console_stdin(stray)):
            self.assertEqual(0, guard.post_hook())
        self.assertEqual([], self.logged())

    def test_a_whole_read_cut_to_its_first_page_counts_only_that_page(self) -> None:
        # Claude Code cuts a whole read past its token cap to a first page and says so; only the page returned counts,
        # whatever the Read asked for.
        self.claim()
        event = read_event(self.diff, 1, 12, 41)
        event["tool_input"] = {"file_path": str(self.diff)}
        event["tool_response"]["file"]["truncatedByTokenCap"] = True
        guard.count_diff_read(event)
        self.assertEqual([{"diff": [1, 12, 41]}], self.logged())

    def test_a_line_the_token_cap_cut_short_is_not_credited(self) -> None:
        # Claude Code cuts a whole read whose lines are too long to page at the token cap to its first characters,
        # numbering the cut line as returned: only the lines it gave whole count, and a cut first line counts none and
        # is logged unmatched, since a Read cannot start inside it.
        self.claim()
        self.diff.write_text("+ 1 | " + "x" * 5000 + "\n+ 2 | short\n", encoding="utf-8")
        for case, content, logged in (
            ("a cut first line", "+ 1 | " + "x" * 900, [{"unmatched": [1, 3]}]),
            ("a cut second line", "+ 1 | " + "x" * 5000 + "\n+ 2 | sh", [{"diff": [1, 1, 3]}]),
        ):
            with self.subTest(case=case):
                before = len(self.logged())
                event = read_event(self.diff, 1, content.count("\n") + 1, 3)
                event["tool_input"] = {"file_path": str(self.diff)}
                event["tool_response"]["file"].update(content=content, truncatedByTokenCap=True)
                guard.count_diff_read(event)
                self.assertEqual(logged, self.logged()[before:])

    def test_a_response_whose_text_is_not_the_diffs_credits_only_the_lines_it_holds_whole(self) -> None:
        # Each line is credited on its own, so a line that differs never stops the lines after it; a Read whose first
        # line differs logs that line as one no further Read can mend, since Read cannot start inside a line.
        self.claim()
        for case, content, logged in (
            ("other text", "+ 1 | something else", [{"unmatched": [1, 41]}]),
            ("not text", None, []),
            ("fewer lines than it numbers", "+ 1 | line\n+ 2 | line", [{"diff": [1, 2, 41]}]),
            (
                "a changed middle line",
                "+ 1 | line\n+ 2 | lime\n+ 3 | line",
                [{"diff": [1, 1, 41]}, {"diff": [3, 3, 41]}],
            ),
            (
                "a changed first line",
                "+ 1 | lime\n+ 2 | line\n+ 3 | line",
                [{"unmatched": [1, 41]}, {"diff": [2, 3, 41]}],
            ),
        ):
            with self.subTest(case=case):
                before = len(self.logged())
                event = read_event(self.diff, 1, 3, 41)
                event["tool_response"]["file"]["content"] = content
                guard.count_diff_read(event)
                self.assertEqual(logged, self.logged()[before:])

    def test_a_read_that_numbered_the_diff_otherwise_is_logged_as_it_numbered_it(self) -> None:
        # Its lines are not the diff's, so its text is not compared: the entry keeps the count it gave, which check and
        # finalize credit nothing for and record as mismatched.
        self.claim()
        event = read_event(self.diff, 1, 3, 42)
        event["tool_response"]["file"]["content"] = "a\nb\nc"
        guard.count_diff_read(event)
        self.assertEqual([{"diff": [1, 3, 42]}], self.logged())

    # A diff whose second line is long and holds U+00C2 U+00B5 as UTF-8, and that line as Claude Code on Windows
    # returned it, decoded as Windows-1252: written out here, never decoded by the code under test.
    LONG_LINE = "+ 2 | " + "x" * 500 + "\u00c2\u00b5" + "y" * 496
    LONG_LINE_1252 = "+ 2 | " + "x" * 500 + "\u00c3\u201a\u00c2\u00b5" + "y" * 496
    DECODED_DIFF = ("+ 1 | short\n" + LONG_LINE + "\n+ 3 | short\n").encode("utf-8")

    def logged_for(
        self, data: bytes | None, first: int, lines: int, total: int, content: str | None, **file: object
    ) -> list[Any]:
        """What one Read of `lines` lines from line `first` logs, with `content` as its response's text and `file`
        overriding other fields of the response's file, after the diff is written as `data` (None keeps it). The
        event is made from an empty diff before `data` is written, since `content` replaces the text it would read of
        it, which `read_event` decodes as UTF-8."""
        if data is not None:
            self.diff.write_bytes(b"")
        before = len(self.logged())
        event = read_event(self.diff, first, lines, total)
        event["tool_response"]["file"].update(content=content, **file)
        if data is not None:
            self.diff.write_bytes(data)
        guard.count_diff_read(event)
        return self.logged()[before:]

    def test_a_whole_read_decoded_as_windows_1252_credits_every_line(self) -> None:
        # The fixture's line is as long as the one Windows decoded: 1,004 characters, 1,006 bytes and 1252 characters.
        self.assertEqual(
            (1004, 1006, 1006), (len(self.LONG_LINE), len(self.LONG_LINE.encode()), len(self.LONG_LINE_1252))
        )
        self.claim()
        content = "+ 1 | short\n" + self.LONG_LINE_1252 + "\n+ 3 | short\n"
        self.assertEqual([{"diff": [1, 4, 4]}], self.logged_for(self.DECODED_DIFF, 1, 4, 4, content))

    def test_a_read_starting_at_a_line_decoded_as_windows_1252_credits_it(self) -> None:
        self.claim()
        self.assertEqual([{"diff": [2, 2, 4]}], self.logged_for(self.DECODED_DIFF, 2, 1, 4, self.LONG_LINE_1252))

    def test_a_shortened_line_stays_unread_under_either_decoding(self) -> None:
        self.claim()
        for case, first, lines, content, logged in (
            ("1252, first", 2, 1, self.LONG_LINE_1252[:600], [{"unmatched": [2, 4]}]),
            ("UTF-8, first", 2, 1, self.LONG_LINE[:600], [{"unmatched": [2, 4]}]),
            (
                "1252, inside a read",
                1,
                3,
                "+ 1 | short\n" + self.LONG_LINE_1252[:600] + "\n+ 3 | short",
                [{"diff": [1, 1, 4]}, {"diff": [3, 3, 4]}],
            ),
        ):
            with self.subTest(case=case):
                self.assertEqual(logged, self.logged_for(self.DECODED_DIFF, first, lines, 4, content))

    def test_windows_1252_bytes_it_leaves_undefined_and_bytes_that_are_not_utf_8_are_credited(self) -> None:
        # WHATWG's windows-1252 gives each byte the codec leaves undefined its C1 code point, where Python's strict
        # cp1252 raises; a byte that is not UTF-8 reads as U+FFFD in the UTF-8 view and as its 1252 character in the
        # other.
        self.claim()
        data = b"+ 1 | \xc2\x81\xc2\x8d\xc2\x8f\xc2\x90\xc2\x9d\n+ 2 | \x9d\n"
        for case, first, content in (
            ("undefined bytes", 1, "+ 1 | \u00c2\u0081\u00c2\u008d\u00c2\u008f\u00c2\u0090\u00c2\u009d"),
            ("not UTF-8, as 1252", 2, "+ 2 | \u009d"),
            ("not UTF-8, as UTF-8", 2, "+ 2 | \ufffd"),
        ):
            with self.subTest(case=case):
                self.assertEqual([{"diff": [first, first, 3]}], self.logged_for(data, first, 1, 3, content))

    def test_a_line_is_credited_when_its_text_is_one_whole_decoding(self) -> None:
        # c3 83 c6 92 is U+00C3 U+0192 as UTF-8 and U+00C3 U+0192 U+00C6 U+2019 as 1252, so a 1252 text cut after
        # two characters is the whole UTF-8 line: credited by choice, since the reviewer was given one whole decoding
        # of it.
        self.claim()
        data = b"+ 1 | \xc3\x83\xc6\x92\n"
        for case, content in (
            ("the whole 1252 text", "+ 1 | \u00c3\u0192\u00c6\u2019"),
            ("1252 cut to the UTF-8 text", "+ 1 | \u00c3\u0192"),
        ):
            with self.subTest(case=case):
                self.assertEqual([{"diff": [1, 1, 2]}], self.logged_for(data, 1, 1, 2, content))

    def test_a_first_line_is_logged_unmatched_only_from_a_response_every_credit_would_accept(self) -> None:
        self.claim()
        changed = "+ 1 | lime\n+ 2 | line\n+ 3 | line"
        for case, total, content, file, logged in (
            ("another line count", 42, changed, {}, [{"diff": [1, 3, 42]}]),
            ("no text", 41, None, {}, []),
            ("empty text", 41, "", {}, []),
            ("a path of another file", 41, changed, {"filePath": str(self.diff) + ".other"}, []),
            ("a count that is not whole", 41, changed, {"numLines": 3.0}, []),
        ):
            with self.subTest(case=case):
                self.assertEqual(logged, self.logged_for(None, 1, 3, total, content, **file))
        before = len(self.logged())
        event = read_event(self.diff, 1, 3, 41)
        event["tool_response"].update(type="image")
        event["tool_response"]["file"]["content"] = changed
        guard.count_diff_read(event)
        self.assertEqual([], self.logged()[before:], "a response that is not text")

    def test_a_crlf_line_decoded_as_windows_1252_is_credited(self) -> None:
        self.claim()
        data = b"+ 1 | \xc3\x82\xc2\xb5\r\n+ 2 | x\n"
        self.assertEqual([{"diff": [1, 1, 3]}], self.logged_for(data, 1, 1, 3, "+ 1 | \u00c3\u201a\u00c2\u00b5"))

    def test_a_byte_order_mark_the_1252_text_keeps_leaves_its_line_unmatched(self) -> None:
        # A file that starts with a UTF-8 byte-order mark is read as UTF-8, its mark dropped; a 1252 text that keeps
        # the mark as three characters is neither decoding of the line, so no further Read can mend it.
        self.claim()
        data = b"\xef\xbb\xbf+ 1 | x\n+ 2 | y\n"
        for case, content, logged in (
            ("the mark kept as 1252", "\u00ef\u00bb\u00bf+ 1 | x", [{"unmatched": [1, 3]}]),
            ("the mark dropped", "+ 1 | x", [{"diff": [1, 1, 3]}]),
        ):
            with self.subTest(case=case):
                self.assertEqual(logged, self.logged_for(data, 1, 1, 3, content))

    def test_each_character_read_numbers_inside_a_line_is_credited_with_its_line(self) -> None:
        # Claude Code's Read ends a line at LF alone, dropping one CR before it, and reads a byte-order mark as no
        # text: a lone CR, the other characters str.splitlines breaks at, a CRLF, and a CR left before a CRLF stay in
        # their lines, so a Read numbered as Read numbers is credited every line.
        self.claim()
        inside = ["\r", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"]
        body = "".join(f"+ {number} | before{character}after\n" for number, character in enumerate(inside, 1))
        self.diff.write_bytes(("\ufeff" + body + "+ 10 | crlf\r\n+ 11 | two\r\r\n").encode("utf-8"))
        total = self.diff.read_bytes().count(b"\n") + 1
        guard.count_diff_read(read_event(self.diff, 1, total, total))
        self.assertEqual([{"diff": [1, total, total]}], self.logged())

    def test_a_read_of_another_file_or_by_another_tool_counts_nothing(self) -> None:
        self.claim()
        other_changes = self.run_directory / "work" / "csharp-review.other-changes.diff"
        other_changes.write_text("+ 1 | x\n", encoding="utf-8")
        for path in (self.prompt(), other_changes, self.run_directory / "work" / "sql-review.diff"):
            with self.subTest(path=path):
                guard.count_diff_read(read_event(path, 1, 1, 2))
        grep = {**read_event(self.diff, 1, 10, 41), "tool_name": "Grep"}
        guard.count_diff_read(grep)
        # The input names the diff but the response another file, and the other way round.
        mixed = read_event(self.diff, 1, 10, 41)
        mixed["tool_response"]["file"]["filePath"] = self.prompt()
        guard.count_diff_read(mixed)
        mixed = read_event(self.prompt(), 1, 10, 41)
        mixed["tool_response"]["file"]["filePath"] = str(self.diff)
        guard.count_diff_read(mixed)
        self.assertEqual([], self.logged())

    def test_a_response_the_hook_cannot_read_as_lines_returned_counts_nothing(self) -> None:
        self.claim()
        changes: dict[str, Any] = {
            "no line returned": {"numLines": 0},
            "line 0": {"startLine": 0},
            "a negative count": {"numLines": -1},
            "a count past the file": {"startLine": 40, "numLines": 3},
            "a boolean": {"numLines": True},
            "a string": {"startLine": "1"},
            "a float": {"totalLines": 41.0},
            "no total": {"totalLines": None},
        }
        for case, change in changes.items():
            with self.subTest(case=case):
                event = read_event(self.diff, 1, 10, 41)
                event["tool_response"]["file"].update(change)
                guard.count_diff_read(event)
        for case, response in {
            "an image": {"type": "image", "file": {}},
            "no file": {"type": "text"},
            "a list": [],
        }.items():
            with self.subTest(case=case):
                guard.count_diff_read({**read_event(self.diff, 1, 10, 41), "tool_response": response})
        guard.count_diff_read({**read_event(self.diff, 1, 10, 41), "tool_input": "not an object"})
        self.assertEqual([], self.logged())

    def test_a_count_past_the_file_counts_nothing_though_its_text_is_the_diffs_last_lines(self) -> None:
        # The response's text is the diff's own from its first line, so only the numbers show the Read claims lines the
        # diff does not hold: one past its end, and as many past it as it returned.
        self.claim()
        for case, (first, count) in {"one past its end": (2, 41), "its whole count past it": (40, 3)}.items():
            with self.subTest(case=case):
                event = read_event(self.diff, first, count, 41)
                self.assertEqual(returned(self.diff, first, 41), event["tool_response"]["file"]["content"])
                guard.count_diff_read(event)
                self.assertEqual([], self.logged())

    def test_a_path_given_relative_is_read_against_the_events_working_directory(self) -> None:
        # The PreToolUse guard lets a Read name a path relative to the event's cwd, so the count reads it there too.
        self.claim()
        relative = str(self.diff.relative_to(self.run_directory))
        event = read_event(self.diff, 1, 10, 41, cwd=self.run_directory)
        event["tool_input"]["file_path"] = relative
        event["tool_response"]["file"]["filePath"] = relative
        guard.count_diff_read(event)
        self.assertEqual([{"diff": [1, 10, 41]}], self.logged())
        event["cwd"] = str(self.checkout)
        guard.count_diff_read(event)
        self.assertEqual([{"diff": [1, 10, 41]}], self.logged(), "read against another folder, it is another file")

    def test_an_event_whose_cwd_is_missing_empty_or_not_text_still_counts_a_read_named_absolutely(self) -> None:
        # The working directory only places a relative path, so an absolute one is read whatever the event gives.
        self.claim()
        for case, cwd in {"missing": None, "empty": "", "a number": 7, "a list": ["/"]}.items():
            with self.subTest(case=case):
                event = read_event(self.diff, 1, 10, 41)
                if cwd is None:
                    del event["cwd"]
                else:
                    event["cwd"] = cwd
                before = len(self.logged())
                guard.count_diff_read(event)
                self.assertEqual([{"diff": [1, 10, 41]}], self.logged()[before:])

    def test_a_byte_that_is_not_utf_8_is_read_as_the_replacement_character_read_gives(self) -> None:
        # Claude Code's Read decodes a byte that is not UTF-8 as U+FFFD, so a line holding one is the diff's own line.
        self.claim()
        event = read_event(self.diff, 1, 3, 3)
        self.diff.write_bytes(b"+ 1 | caf\xe9 \xff\n+ 2 | line\n")
        event["tool_response"]["file"]["content"] = "+ 1 | caf\ufffd \ufffd\n+ 2 | line\n"
        guard.count_diff_read(event)
        self.assertEqual([{"diff": [1, 3, 3]}], self.logged())

    def test_a_lone_cr_is_compared_inside_its_line_so_a_later_cut_line_is_still_found(self) -> None:
        # The diff is numbered as Read numbers it, at LF alone, so its text is compared line by line rather than
        # logged as numbered: a lone CR in the first line leaves the second, cut short, uncredited, and the third,
        # whole, credited on its own.
        self.claim()
        self.diff.write_bytes(b"+ 1 | a\rb\n+ 2 | two\n+ 3 | three\n")
        event = read_event(self.diff, 1, 3, 4)
        event["tool_response"]["file"]["content"] = "+ 1 | a\rb\n+ 2 | tw\n+ 3 | three"
        guard.count_diff_read(event)
        self.assertEqual([{"diff": [1, 1, 4]}, {"diff": [3, 3, 4]}], self.logged())

    def test_an_unclaimed_set_aside_or_unnamed_agent_counts_nothing_and_is_never_denied(self) -> None:
        guard.count_diff_read(read_event(self.diff, 1, 10, 41))  # no claim yet
        self.assertFalse(guard.claimed(self.run_directory, "csharp-review", 0), "the hook makes no claim")
        self.assert_no_claim("the hook makes no claim")
        self.claim()
        for agent in (None, "", "not an id!"):
            with self.subTest(agent=agent):
                guard.count_diff_read(read_event(self.diff, 1, 10, 41, agent=agent))
        self.set_aside()  # the claim now names an attempt the run moved past, which _load_claim denies
        guard.count_diff_read(read_event(self.diff, 1, 10, 41))
        self.assertEqual([], self.logged())
        self.assertEqual([], self.logged(attempt=1))

    def test_a_run_whose_role_names_no_diff_counts_nothing(self) -> None:
        state = json.loads((self.run_directory / "run.json").read_text(encoding="utf-8"))
        for role in state["roles"]:
            del role["diff_file"]
        (self.run_directory / "run.json").write_text(json.dumps(state), encoding="utf-8")
        self.claim()
        guard.count_diff_read(read_event(self.diff, 1, 10, 41))
        self.assertEqual([], self.logged())

    def test_as_a_plugins_hook_it_counts_only_the_plugins_reviewer(self) -> None:
        self.claim()
        for agent_type in ("Explore", "code-review-reviewer", None):
            with self.subTest(agent_type=agent_type):
                event = read_event(self.diff, 1, 10, 41)
                if agent_type is not None:
                    event["agent_type"] = agent_type
                guard.count_diff_read(event, "a-suite")
        self.assertEqual([], self.logged())
        guard.count_diff_read(
            {**read_event(self.diff, 1, 10, 41), "agent_type": "a-suite:code-review-reviewer"}, "a-suite"
        )
        self.assertEqual([{"diff": [1, 10, 41]}], self.logged())

    def test_a_log_it_cannot_write_leaves_the_read_uncounted(self) -> None:
        self.claim()
        log = guard.read_log(self.run_directory, "csharp-review", 0)
        log.unlink()
        log.mkdir()
        guard.count_diff_read(read_event(self.diff, 1, 10, 41))
        self.assertTrue(log.is_dir(), "the folder is left as it was")

    def test_the_hook_prints_nothing_and_exits_0_whatever_it_is_given(self) -> None:
        self.claim()
        temporary = str(self.root)
        variables = dict.fromkeys(("TMPDIR", "TEMP", "TMP", "XDG_RUNTIME_DIR"), temporary)
        streams: dict[str, str | bytes] = {
            "a read of the diff": json.dumps(read_event(self.diff, 1, 10, 41)),
            "not JSON": "{",
            "not an object": "[]",
            "bytes that are not UTF-8": b"\xff\xfe",
            "a read outside every root": json.dumps(read_event(self.checkout / "x.diff", 1, 1, 2)),
        }
        for case, stream in streams.items():
            with self.subTest(case=case):
                done = subprocess.run(
                    [sys.executable, "-B", str(SCRIPT_DIRECTORY / "review_guard.py"), guard.POST_ARGUMENT],
                    input=stream.encode("utf-8") if isinstance(stream, str) else stream,
                    capture_output=True,
                    env={**os.environ, **variables},
                    check=False,
                )
                self.assertEqual((0, b""), (done.returncode, done.stdout), done.stderr)
        self.assertEqual(0, guard.post("{"))
        for error in (OSError("the stream is closed"), ValueError("I/O operation on closed file")):
            with self.subTest(error=type(error).__name__), mock.patch.object(sys, "stdin") as stdin:
                stdin.buffer.read.side_effect = error
                self.assertEqual(0, guard.post_hook())

    def test_the_agents_post_tool_use_command_runs_this_hook(self) -> None:
        # The command the reviewer agent declares, its profile path pointed at this guard and its Python at the one
        # running the suite: it sets its own `post` argument inside its code, since a plugin hook takes none after it.
        agent = (SCRIPT_DIRECTORY.parents[2] / "agents" / "code-review-reviewer.md").read_text(encoding="utf-8")
        block = agent[agent.index("  PostToolUse:") : agent.index("\n---", agent.index("  PostToolUse:"))]
        folded = block[block.index("command: >-\n") + len("command: >-\n") : block.index("timeout:")]
        command = " ".join(line.strip() for line in folded.splitlines() if line.strip())
        code = command[command.index('-c "') + len('-c "') : command.rindex('"')]
        token = "{{" + "PYTHON}}"  # spelled apart, so the deployment's token check does not read this suite as using it
        self.assertEqual(command, f'{token} -I -B -c "{code}"')
        code = code.replace(
            "~/.claude/skills/ejryan89-code-review-core/scripts/review_guard.py",
            (SCRIPT_DIRECTORY / "review_guard.py").as_posix(),
        )
        # The guard claims the role in a process of its own, as Claude Code starts each hook, so both find the claim
        # where a hook process does, under the temporary directory.
        temporary = {**os.environ, **dict.fromkeys(("TMPDIR", "TEMP", "TMP", "XDG_RUNTIME_DIR"), str(self.root))}
        script = (SCRIPT_DIRECTORY / "review_guard.py").as_posix()
        claim = {"tool_name": "Read", "tool_input": {"file_path": self.prompt()}, "cwd": str(self.checkout)}
        for step, arguments, event in (
            ("claim", ["-c", f"import runpy; runpy.run_path({script!r}, run_name='__main__')"], claim),
            ("count", ["-c", code], read_event(self.diff, 1, 41, 41)),
        ):
            with self.subTest(step=step):
                done = subprocess.run(
                    [sys.executable, "-I", "-B", *arguments],
                    input=json.dumps({**event, "agent_id": AGENT}).encode("utf-8"),
                    capture_output=True,
                    env=temporary,
                    check=False,
                )
                self.assertEqual((0, b"", b""), (done.returncode, done.stdout, done.stderr))
        self.assertEqual([{"diff": [1, 41, 41]}], self.logged())

    def test_the_hook_is_its_own_entry_and_never_reaches_the_guards_decision(self) -> None:
        # Its event never claims: a first Read of a prompt, which decide would take as a claim, counts nothing.
        with (
            mock.patch.object(guard, "decide", side_effect=AssertionError("decide")),
            mock.patch.object(guard, "_claim", side_effect=AssertionError("_claim")),
            mock.patch.object(guard, "_prune_claims", side_effect=AssertionError("_prune_claims")),
        ):
            self.assertEqual(0, guard.post(json.dumps(read_event(self.prompt(), 1, 1, 2))))
        self.assert_no_claim("the hook makes no claim")


class WriteTests(GuardFixture):
    def test_a_reviewer_writes_only_its_own_roles_result_in_its_own_run(self) -> None:
        self.claim()
        for tool in ("Write", "Edit"):
            with self.subTest(tool=tool):
                self.assertIsNone(self.decide(tool, file_path=self.result()))
                for path in (
                    self.result("sql-review"),  # a sibling role's result
                    self.result(run=self.other_run),  # the same role in another pull request's run
                    str(self.run_directory / "result.json"),  # an entrypoint's result, which is not this role's
                    str(self.run_directory / "work" / "notes.txt"),
                    str(self.run_directory / "source" / "app" / "x.result.json"),
                    self.prompt(),
                    str(self.run_directory / "run.json"),
                    str(self.checkout / "result.json"),
                ):
                    with self.subTest(path=path):
                        self.assert_denied(self.decide(tool, file_path=path), "write only your own result file")

    def test_a_result_spelled_in_another_case_is_the_result_only_where_the_run_folds_case(self) -> None:
        # The run's file system decides, never the platform's name: on a case-sensitive one the other spelling is
        # another file, and on one that folds, as macOS's default APFS does, it is the result.
        self.claim()
        work = self.run_directory / "work"
        other = str(work / "CSHARP-REVIEW.result.json")
        for folds in (True, False):
            with self.subTest(folds=folds), mock.patch.dict(path_keys._FOLDS_CASE, {str(work): folds}):
                reason = self.decide("Write", file_path=other)
                if folds:
                    self.assertIsNone(reason)
                else:
                    self.assert_denied(reason, "write only your own result file")

    @unittest.skipUnless(sys.platform in ("win32", "linux"), "only a separate volume keeps case on macOS")
    def test_a_result_spelled_in_another_case_is_refused_where_two_hard_links_share_a_case_sensitive_folder(
        self,
    ) -> None:
        # Two hard links spelled in each other's case find one file, as one name would in a folder that folds case;
        # the folder still keeps case, so RESULT.JSON is another file and never the role's result.json.
        run = make_run(self.root / "code-review-run-ghi", ["csharp-review"])
        out = case_sensitive_folder(run / "out")
        hard_link_pair(out, "0A.txt", "0a.TXT")
        manifest = json.loads((run / "run.json").read_text(encoding="utf-8"))
        manifest["roles"][0]["result_file"] = str(out / "result.json")
        (run / "run.json").write_text(json.dumps(manifest), encoding="utf-8")
        self.enterContext(mock.patch.dict(path_keys._FOLDS_CASE, clear=True))
        self.claim(run=run)
        self.assert_denied(self.decide("Write", file_path=str(out / "RESULT.JSON")), "write only your own result file")
        self.assertIsNone(self.decide("Write", file_path=str(out / "result.json")))

    def test_a_result_below_a_folder_spelled_with_the_kelvin_sign_is_refused_where_the_run_keeps_it_apart(
        self,
    ) -> None:
        # str.lower takes the Kelvin sign to k, but NTFS and Linux's file systems keep it apart from K, so a folder
        # spelled with it is a sibling the reviewer would create, never the folder holding its result, even where the
        # run folds the case of ASCII letters.
        run = make_run(self.root / "code-review-run-kel", ["csharp-review"])
        out = run / "Kx"
        out.mkdir()
        manifest = json.loads((run / "run.json").read_text(encoding="utf-8"))
        manifest["roles"][0]["result_file"] = str(out / "result.json")
        (run / "run.json").write_text(json.dumps(manifest), encoding="utf-8")
        sibling = run / "\u212ax"
        try:
            one = os.path.samestat(os.lstat(sibling), os.lstat(out))
        except FileNotFoundError:
            one = False
        self.enterContext(mock.patch.dict(path_keys._FOLDS_CASE, {str(run): True}))
        self.claim(run=run)
        reason = self.decide("Write", file_path=str(sibling / "result.json"))
        if one:
            self.assertIsNone(reason)
        else:
            self.assert_denied(reason, "write only your own result file")
        self.assertIsNone(self.decide("Write", file_path=str(run / "kX" / "result.json")))
        self.assertIsNone(self.decide("Write", file_path=str(out / "result.json")))

    def test_a_reviewer_cannot_write_before_it_reads_its_prompt(self) -> None:
        self.assert_denied(self.decide("Write", file_path=self.result()), "read the prompt file your task names first")

    def test_reading_a_siblings_prompt_does_not_move_the_claim(self) -> None:
        self.claim()
        # A sibling's prompt is trusted text in the reviewer's own run, but reading it binds nothing.
        self.assertIsNone(self.decide("Read", file_path=self.prompt("sql-review")))
        self.assert_denied(self.decide("Write", file_path=self.result("sql-review")), "write only your own result file")
        self.assertIsNone(self.decide("Write", file_path=self.result()))

    def test_a_retry_claims_the_same_role_with_its_own_agent(self) -> None:
        self.claim()
        retry_prompt, retry_result = self.set_aside()
        self.assertIsNone(self.decide("Read", agent=OTHER_AGENT, file_path=retry_prompt))
        self.assertIsNone(self.decide("Write", agent=OTHER_AGENT, file_path=retry_result))

    def test_an_entrypoint_reviewer_writes_the_runs_result(self) -> None:
        run = make_run(self.root / "code-review-run-ghi", ["repository-review"], entrypoint=True)
        self.assertIsNone(self.decide("Read", file_path=str(run / "reviewer.prompt.md")))
        self.assertIsNone(self.decide("Write", file_path=str(run / "result.json")))
        self.assert_denied(self.decide("Write", file_path=str(run / "work" / "repository-review.result.json")))


class BashTests(GuardFixture):
    def test_smart_double_quotes_are_rejected_in_every_interpolated_value(self) -> None:
        self.claim()
        check = review_run.self_check_command(self.run_directory, "csharp-review")
        fetch, search = source_commands(self.run_directory, "csharp-review")
        for quote in ("\u201c", "\u201d", "\u201e"):
            for command, script in (
                (check, guard.PIPELINE),
                (fetch, guard.SOURCE_SCRIPT),
                (search, guard.SOURCE_SCRIPT),
            ):
                for bad in (
                    command.replace(f'"{script}"', f'"{script.parent / quote / ".." / script.name}"'),
                    command.replace(f'--run "{self.run_directory}"', f'--run "{self.run_directory / quote / ".."}"'),
                ):
                    if bad != command:
                        with self.subTest(quote=quote, command=bad):
                            self.assert_denied(self.decide("Bash", command=bad))

    def test_a_smart_single_quote_is_denied_in_a_path_or_pattern_and_a_smart_double_quote_is_kept(self) -> None:
        # PowerShell ends a single-quoted string at each smart single quote, which Bash reads as text; inside single
        # quotes it reads a smart double quote as text, as Bash does.
        self.claim()
        for command in source_commands(self.run_directory, "csharp-review"):
            for quote in ("\u2018", "\u2019", "\u201a", "\u201b"):
                with self.subTest(command=command, quote=quote):
                    self.assert_denied(
                        self.decide("Bash", command=filled(command, f"Service{quote}; Write-Output marker; #")),
                        "holds a typographic single quote, which no source command can carry",
                    )
            for quote in ("\u201c", "\u201d", "\u201e"):
                with self.subTest(command=command, quote=quote):
                    self.assertIsNone(self.decide("Bash", command=filled(command, f"Service{quote}; x; #")))

    def test_a_value_no_source_command_can_carry_is_denied_naming_its_character_and_the_way_around_it(self) -> None:
        # Advice about writing an ASCII single quote cannot get such a value through, so the denial names the
        # character, and the way to reach the file or the text without it.
        self.claim()
        fetch, search = source_commands(self.run_directory, "csharp-review")
        snapshot = "read it from the snapshot, which holds from the start every file whose path holds one"
        advised = (
            "in place of each, or of the whole bracket expression or escape that holds it, since source-search matches "
            "the bytes of one line at a time to an extended regular expression"
        )
        names = {
            "\r": "a line break",
            "\n": "a line break",
            "\0": "a NUL",
            "\u2018": "a typographic single quote",
            "\u2019": "a typographic single quote",
            "\u201a": "a typographic single quote",
            "\u201b": "a typographic single quote",
        }
        cases = [*((f"Today{character}s notes.md", name) for character, name in names.items())]
        cases.append(("one\ntwo\u2019s\0", "a NUL and a line break and a typographic single quote"))
        for command, option in ((fetch, "path"), (search, "pattern")):
            for value, named in cases:
                # A . matches one byte, and a typographic quote is three.
                form = "(.{1,4})" if "typographic" in named else "."
                remedy = snapshot if option == "path" else f"write {form} {advised}"
                with self.subTest(option=option, value=value):
                    self.assertEqual(
                        f"Code-review reviewer boundary: the {option} holds {named}, which no source command can "
                        f"carry; {remedy}.",
                        self.decide("Bash", command=filled(command, value)),
                    )
        self.assertEqual(
            "Code-review reviewer boundary: give the path on one line between the command's single quotes, as the "
            "prompt gives it, as the command's last word, with no single quote in it; read it from the snapshot, which "
            "holds from the start every file whose path holds one.",
            self.decide("Bash", command=filled(fetch, "app/it's.cs")),
        )

    def test_a_value_holding_a_single_quote_is_denied_however_it_is_spelled(self) -> None:
        # PowerShell splits the pieces of a quoted string that starts an argument, so no spelling is one word to both
        # shells.
        self.claim()
        fetch, search = source_commands(self.run_directory, "csharp-review")
        for command, step in (
            (fetch, "read it from the snapshot"),
            (search, "write . in place of each, or of the whole bracket"),
        ):
            for value in ("it's", "'", "''", "it'\"'\"'s", "it'\\''s", "[\"']x", "it\\'s"):
                written = filled(command, value)
                with self.subTest(command=written):
                    self.assert_denied(self.decide("Bash", command=written), f"with no single quote in it; {step}")
                    self.assertIsNone(guard.source_value(written))

    def test_a_smart_single_quote_in_the_run_or_script_path_keeps_every_source_command_prepare_gives(self) -> None:
        # Inside the double quotes of the run and the script, both shells read a smart single quote as text, and
        # prepare accepts such a path, as a Windows profile name or a TMPDIR holding one gives it; the guard refuses a
        # smart single quote only in the single-quoted path or pattern, where PowerShell ends the string.
        values = {"path": "app/Service.cs", "pattern": "def main"}
        for quote in ("\u2018", "\u2019", "\u201a", "\u201b"):
            run = make_run(self.root / f"Ed{quote}s temp" / "code-review-run-q", ["csharp-review"])
            script = guard.SOURCE_SCRIPT.parent / quote / ".." / guard.SOURCE_SCRIPT.name
            self.assertIsNone(guard.unquotable_command_path("run", run))
            self.assertIsNone(guard.unquotable_command_path("script", script))
            self.claim(run=run, agent=f"agent-{ord(quote)}")
            for commands in (
                source_commands(run, "csharp-review"),
                source_commands(self.run_directory, "csharp-review", script=script),
            ):
                for command, option in zip(commands, ("path", "pattern"), strict=True):
                    written = filled(command, values[option])
                    with self.subTest(quote=quote, command=written):
                        self.assertEqual(values[option], guard.source_value(written))
            for command in source_commands(run, "csharp-review", script=script):
                with self.subTest(quote=quote, command=command):
                    written = filled(command, values["path" if "<path>" in command else "pattern"])
                    self.assertIsNone(self.decide("Bash", agent=f"agent-{ord(quote)}", command=written))

    def test_each_piece_s_run_folder_is_a_folder_of_its_own_on_windows_too(self) -> None:
        # Windows reads `\` and `\\` in a path as one separator and compares names without case, so two pieces whose
        # folders it reads as one would share a run, and the second's claim would meet the first's held attempt.
        folders = [str(PureWindowsPath(folder)).casefold() for _, piece, folder in piece_run_folders(self.root)]
        self.assertEqual(len(folders), len(set(folders)), [f for f in folders if folders.count(f) > 1])

    def test_a_run_folder_holding_each_piece_prepare_accepts_keeps_both_source_commands(self) -> None:
        # One case of each piece of the builder corpus through the hook's own judgment, with a real run folder: a run
        # path prepare accepts gives commands the guard allows. Windows names no file with `*` or `?`.
        for number, piece, folder in piece_run_folders(self.root):
            if "\0" in piece or guard.unquotable_command_path("run", folder) is not None:
                continue
            if sys.platform == "win32" and piece in "*?":
                continue
            agent = f"agent-piece-{number}"
            run = make_run(folder, ["csharp-review"])
            self.claim(run=run, agent=agent)
            for command, value in zip(
                source_commands(run, "csharp-review"), ("app/Service.cs", "def main"), strict=True
            ):
                with self.subTest(piece=piece, command=command):
                    self.assertIsNone(self.decide("Bash", agent=agent, command=filled(command, value)))

    def test_a_nul_anywhere_in_a_source_command_is_denied(self) -> None:
        # A NUL ends a program's argument, so the guard would judge another path than the one the program reads. In the
        # script, resolving the path raises before source_value is asked, which the hook's main denies, failing closed.
        self.claim()
        fetch, _ = source_commands(self.run_directory, "csharp-review")
        written = filled(fetch, "app/Service.cs")
        in_script = written.replace(f'"{guard.SOURCE_SCRIPT}"', f'"{guard.SOURCE_SCRIPT}\0x"')
        self.assertIsNone(guard.source_value(in_script))
        for bad in (
            written.replace(f'"{self.run_directory}"', f'"{self.run_directory}\0x"'),
            filled(fetch, "app/Service.cs\0x"),
        ):
            with self.subTest(command=bad):
                self.assertIsNone(guard.source_value(bad))
                self.assert_denied(self.decide("Bash", command=bad))

    def test_bash_runs_only_the_self_check_of_its_own_role_and_run_with_every_value_kept_in_quotes(self) -> None:
        command = review_run.self_check_command(self.run_directory, "csharp-review")
        self.assert_denied(self.decide("Bash", command=command), "read the prompt file your task names first")
        self.claim()
        self.assertIsNone(self.decide("Bash", command=command))
        script = str(Path(rp.__file__).resolve())
        for bad in (
            # The run or the script ending in a backslash, which would shift every quote after it.
            command.replace(f'--run "{self.run_directory}"', f'--run "{self.run_directory}\\"'),
            command.replace(f'"{script}"', f'"{script}\\"'),
            command.replace(f'"{script}"', f'"{script}\\"').replace(
                f'--run "{self.run_directory}"', f'--run "{self.run_directory}\\x & whoami & \\..\\"'
            ),
            "cat source/app/Service.cs",
            f"{command} && git log",
            f"{command}; rm -rf /",
            command.replace("validate-result", "finalize"),
            command.replace(script, str(self.root / "review_pipeline.py")),
            review_run.self_check_command(self.checkout, "csharp-review"),
            review_run.self_check_command(self.run_directory / "work", "csharp-review"),
            command.replace('"csharp-review"', '"$(whoami)"'),
            review_run.self_check_command(self.run_directory, "sql-review"),
            review_run.self_check_command(self.other_run, "csharp-review"),
        ):
            with self.subTest(command=bad):
                self.assert_denied(self.decide("Bash", command=bad))

    def test_a_first_attempt_s_claim_runs_only_the_self_check_that_names_no_attempt(self) -> None:
        # A first attempt's prompt gives the self-check with no attempt, which means attempt 0; no prompt writes
        # `--attempt 0`, so only the command as the prompt gives it is allowed.
        command = review_run.self_check_command(self.run_directory, "csharp-review")
        self.claim()
        self.assertIsNone(self.decide("Bash", command=command))
        for bad in (f"{command} --attempt 1", f"{command} --attempt 0", f"{command} --attempt 2"):
            with self.subTest(command=bad):
                self.assert_denied(self.decide("Bash", command=bad), "the self-check must name your own attempt")

    def test_a_retry_s_claim_runs_only_the_self_check_that_names_its_own_attempt(self) -> None:
        # The retry's prompt gives the self-check with its attempt, spelled as the prompt spells it, after --role. Every
        # other spelling, attempt, or place of the option is denied, so the guard admits no command a reviewer could not
        # already run.
        prompt, _ = self.set_aside()
        self.assertIsNone(self.decide("Read", file_path=prompt))
        bare = review_run.self_check_command(self.run_directory, "csharp-review")
        own = f"{bare} --attempt 1"
        self.assertIsNone(self.decide("Bash", command=own))
        before_run = bare.replace(" --run ", " --attempt 1 --run ")
        between = bare.replace(" --role ", " --attempt 1 --role ")
        for bad, reason in (
            (bare, "the self-check must name your own attempt"),
            (f"{bare} --attempt 0", "the self-check must name your own attempt"),
            (f"{bare} --attempt 2", "the self-check must name your own attempt"),
            (f"{bare} --attempt 01", "the self-check must name your own attempt"),
            (f"{bare} --attempt {'1' * 5000}", "the self-check must name your own attempt"),
            (f"{bare} --attempt=1", "Code-review reviewer boundary"),
            (f"{bare} --attempt -1", "Code-review reviewer boundary"),
            (f"{bare} --attempt +1", "Code-review reviewer boundary"),
            (f"{bare} --attempt \u0661", "Code-review reviewer boundary"),  # ARABIC-INDIC DIGIT ONE
            (f"{bare} --attempt \uff11", "Code-review reviewer boundary"),  # FULLWIDTH DIGIT ONE
            (f"{bare} --attempt\t1", "Code-review reviewer boundary"),
            (f"{bare}  --attempt 1", "Code-review reviewer boundary"),
            (f"{own} --attempt 1", "Code-review reviewer boundary"),
            (before_run, "Code-review reviewer boundary"),
            (between, "Code-review reviewer boundary"),
            (f"{own}x", "Code-review reviewer boundary"),
            (f"{own} # a comment", "Code-review reviewer boundary"),
            (f"{own}; whoami", "Code-review reviewer boundary"),
            (f"{own} && git log", "Code-review reviewer boundary"),
            (f"{own}\nwhoami", "Code-review reviewer boundary"),
            (own.replace('"csharp-review"', '"sql-review"'), "Code-review reviewer boundary"),
        ):
            with self.subTest(command=bad):
                self.assert_denied(self.decide("Bash", command=bad), reason)

    def test_a_reviewer_set_aside_is_denied_its_self_check_with_or_without_an_attempt(self) -> None:
        # On Claude Code the guard stops a reviewer set aside at its next call, whichever attempt its command names.
        self.claim()
        _, _ = self.set_aside()
        bare = review_run.self_check_command(self.run_directory, "csharp-review")
        for command in (bare, f"{bare} --attempt 1"):
            with self.subTest(command=command):
                self.assert_denied(self.decide("Bash", command=command), guard.SET_ASIDE)

    def test_a_synthesis_run_of_another_schema_version_denies_naming_the_synthesis_remedy(self) -> None:
        # A review-insights synthesis run has no review to prepare: one an earlier release staged, which names no
        # schema version, or one of another version, is refused naming its own remedy, running report again.
        run = self.root / "code-review-run-synthesis"
        run.mkdir()
        role = {
            "id": "synthesis",
            "prompt_file": str(run / "synthesis-prompt.md"),
            "result_file": str(run / "synthesis-result.json"),
            "self_check": "python -B review_insights.py synthesize --check",
        }
        current = {"schema_version": 3, "roles": [role], "attempts": {"synthesis": 0}}
        earlier = (
            f"Code-review reviewer boundary: the review run {run} could not be read: the synthesis run was staged by "
            "an earlier release of review-insights; run report again."
        )
        cases: list[tuple[dict[str, Any], str]] = [
            ({"roles": [role]}, earlier),
            ({**current, "schema_version": 1}, earlier),
            ({**current, "schema_version": 2}, earlier),
            ({key: value for key, value in current.items() if key != "schema_version"}, earlier),
            (
                {**current, "schema_version": "2"},
                f"Code-review reviewer boundary: the review run {run} could not be read: the synthesis run {run} names "
                "no whole schema version; run report again.",
            ),
            (
                {**current, "schema_version": 4},
                f"Code-review reviewer boundary: the review run {run} could not be read: {run} is not a synthesis run "
                "this release staged; run report again.",
            ),
        ]
        for state, denial in cases:
            (run / "run.json").write_text(json.dumps(state), encoding="utf-8")
            with self.subTest(state=state):
                self.assertEqual(denial, self.decide("Read", agent=OTHER_AGENT, file_path=role["prompt_file"]))
                self.assertFalse(guard.claimed(run, "synthesis", 0), "no claim is made")
        (run / "run.json").write_text(json.dumps(current), encoding="utf-8")
        self.assertIsNone(self.decide("Read", agent=OTHER_AGENT, file_path=role["prompt_file"]))

    def test_a_role_that_declares_its_self_check_runs_that_command_alone(self) -> None:
        # The review-insights synthesis run: one role whose run.json entry names the one command it may run.
        run = self.root / "code-review-run-synthesis"
        run.mkdir()
        script, report = self.root / "review_insights.py", self.root / "insights.json"
        check = f'{PYTHON} -B "{script}" synthesize --report "{report}" --check'
        role = {
            "id": "synthesis",
            "prompt_file": str(run / "synthesis-prompt.md"),
            "result_file": str(run / "synthesis-result.json"),
            "self_check": check,
        }
        (run / "run.json").write_text(
            json.dumps({"schema_version": 3, "roles": [role], "attempts": {"synthesis": 0}}), encoding="utf-8"
        )
        self.assertIsNone(self.decide("Read", agent=OTHER_AGENT, file_path=role["prompt_file"]))
        self.assertIsNone(self.decide("Bash", agent=OTHER_AGENT, command=f"  {check}  "))
        for bad in (
            f"{check}; whoami",
            check.replace(" --check", ""),
            review_run.self_check_command(run, "synthesis"),  # the reviewer forms are not the declared role's
            "git status",
        ):
            with self.subTest(command=bad):
                self.assert_denied(self.decide("Bash", agent=OTHER_AGENT, command=bad))
        # A reviewer role declares none, so it keeps its own self-check and never runs another role's command.
        self.claim()
        self.assertIsNone(
            self.decide("Bash", command=review_run.self_check_command(self.run_directory, "csharp-review"))
        )
        self.assert_denied(self.decide("Bash", command=check))
        # Once recording spends the synthesis attempt this agent claimed, every call of it is denied as spent, and
        # only a fresh agent claims the next attempt through the same prompt.
        (run / "run.json").write_text(
            json.dumps({"schema_version": 3, "roles": [role], "attempts": {"synthesis": 1}}), encoding="utf-8"
        )
        spent = (
            "Code-review reviewer boundary: recording the synthesis already judged the attempt this agent claimed, so "
            "a rerun is a fresh agent's; stop, and write nothing more."
        )
        for tool, tool_input in (
            ("Bash", {"command": check}),
            ("Write", {"file_path": role["result_file"]}),
            ("Read", {"file_path": role["prompt_file"]}),
        ):
            with self.subTest(tool=tool):
                self.assertEqual(spent, self.decide(tool, agent=OTHER_AGENT, **tool_input))
        self.assertFalse(guard.claimed(run, "synthesis", 1), "a spent agent's call claims nothing")
        self.assertIsNone(self.decide("Read", agent=THIRD_AGENT, file_path=role["prompt_file"]))
        self.assertTrue(guard.claimed(run, "synthesis", 1), "a fresh agent claims the next attempt")
        self.assertIsNone(self.decide("Write", agent=THIRD_AGENT, file_path=role["result_file"]))

    def test_bash_runs_both_source_commands_on_a_lazy_snapshot_and_on_one_written_whole(self) -> None:
        # The guard reads no snapshot kind: the pipeline gives every role `source-search`, and `review_source.py`
        # itself refuses `source-file` on a snapshot that holds every file already.
        fetch, search = source_commands(self.run_directory, "csharp-review")
        manifest = self.run_directory / "source" / review_runtime.SOURCE_SNAPSHOT_MANIFEST
        self.claim()
        kinds: tuple[tuple[str, dict[str, Any]], ...] = (
            ("written whole", {}),
            ("lazy", {review_runtime.SNAPSHOT_FETCHABLE: {}}),
        )
        for kind, entries in kinds:
            manifest.write_text(json.dumps({"files": {}, **entries}), encoding="utf-8")
            for command in (search.replace("<pattern>", "Service"), fetch.replace("<path>", "app/Service.cs")):
                with self.subTest(snapshot=kind, command=command):
                    self.assertIsNone(self.decide("Bash", command=command))

    def test_bash_runs_the_source_commands_of_its_own_role_and_run_with_a_path_or_pattern_kept_in_quotes(
        self,
    ) -> None:
        fetch, search = source_commands(self.run_directory, "csharp-review")
        file_command = fetch.replace("<path>", "app/Old Service.cs")
        search_command = search.replace("<pattern>", "class [A-Z]+Service;|GetAssignments( |[(])")
        self.assert_denied(self.decide("Bash", command=file_command), "read the prompt file your task names first")
        self.claim()
        for allowed in (file_command, search_command, fetch, search):
            with self.subTest(command=allowed):
                self.assertIsNone(self.decide("Bash", command=allowed))
        other_fetch, other_search = source_commands(self.other_run, "csharp-review")
        sibling_fetch, _ = source_commands(self.run_directory, "sql-review")
        script = str(Path(rp.__file__).resolve().parent / "review_source.py")
        for bad in (
            # A value on more than one line, or none.
            fetch.replace("<path>", "a\nb"),
            fetch.replace("<path>", ""),
            f"{file_command}; rm -rf /",
            f"{file_command} | sh",
            # The run or the script ending in a backslash, which would shift every quote after it.
            file_command.replace(f'--run "{self.run_directory}"', f'--run "{self.run_directory}\\"'),
            file_command.replace(f'"{script}"', f'"{script}\\"'),
            # Another script, another run or role.
            file_command.replace(script, str(self.root / "review_source.py")),
            file_command.replace(script, str(Path(rp.__file__).resolve())),
            other_fetch.replace("<path>", "app/Service.cs"),
            other_search.replace("<pattern>", "x"),
            sibling_fetch.replace("<path>", "app/Service.cs"),
            source_commands(self.checkout, "csharp-review")[0].replace("<path>", "a.cs"),
        ):
            with self.subTest(command=bad):
                self.assert_denied(self.decide("Bash", command=bad))

    # What a reviewer may search for or fetch: each character either shell reads inside double quotes, and both quotes.
    LITERALS = (
        'a.cs" && whoami && echo "',
        "$(whoami)",
        "`whoami`",
        "a\\",
        "a\\.b",
        "print[ ]*[$]",
        '${x} `id` "q" \\ its [$]',
    )

    def test_a_path_or_pattern_holding_any_shell_character_is_allowed_as_the_literal_it_spells(self) -> None:
        self.claim()
        for command in source_commands(self.run_directory, "csharp-review"):
            for value in self.LITERALS:
                written = filled(command, value)
                with self.subTest(command=written):
                    self.assertIsNone(self.decide("Bash", command=written))
                    self.assertEqual(value, guard.source_value(written))

    def test_a_value_spelled_any_other_way_is_denied(self) -> None:
        self.claim()
        for command in source_commands(self.run_directory, "csharp-review"):
            placeholder = "'<path>'" if "<path>" in command else "'<pattern>'"
            for spelled in (
                # Another command after the value, or around it.
                "'a'; rm -rf x",
                "'a' && x",
                "'a' | sh",
                "'a' > x",
                "'a' &",
                "'a'$(x)",
                "'a'`x`",
                "'a'\"$x\"",
                "'a'$x",
                # A literal to Bash that PowerShell reads otherwise, or that is not the one spelling.
                "$'a'",
                "'a'\\''b'",
                "'a''b'",
                "'a'\"b\"",
                "'a'b",
                "'a' 'b'",
                # A quote never closed, or none.
                "'a",
                "'a'\"'",
                "'a'\"'\"'",
                "a",
                # A NUL, a line break, or nothing.
                "'a\0b'",
                "'a\nb'",
                "'a\rb'",
                "''",
            ):
                bad = command.replace(placeholder, spelled)
                with self.subTest(command=bad):
                    self.assert_denied(self.decide("Bash", command=bad))

    # Patterns recorded reviews searched for, each refused by Claude Code while the command joined it to an option, and
    # a path with the same braces.
    BRACED: ClassVar[tuple[str, ...]] = (
        'gh.{0,10}api|"--input"|--input ',
        'gh.{0,4}api|--input|-X[A-Z]|"-X"|--method|"-f"|"-F"|--field',
        '--method|-X[A-Za-z]|"-X"|--raw-field|--field|--input|gh.{0,20}api',
        "[Ii]mport.{0,40}(exist|missing|absent)|(exist|missing|absent).{0,40}[Ii]mport",
        "CLAUDE[.]md import.{0,80}(exist|resolve|present)|import.{0,30}(does not|doesn.t) exist",
        "dir/a{b,c}.txt",
    )

    def test_a_value_holding_braces_or_starting_like_an_option_is_allowed_as_a_word_of_its_own(self) -> None:
        self.claim()
        for command in source_commands(self.run_directory, "csharp-review"):
            for value in self.BRACED:
                written = f"{command.rpartition(' -- ')[0]} -- '{value}'"
                with self.subTest(command=written):
                    self.assertIsNone(self.decide("Bash", command=written))
                    self.assertEqual(value, guard.source_value(written))

    def test_a_value_not_given_as_the_one_word_after_the_dashes_is_denied(self) -> None:
        self.claim()
        for command in source_commands(self.run_directory, "csharp-review"):
            start = command.rpartition(" -- ")[0]
            for end in (
                "'a'",
                "-- -- 'a'",
                "-- 'a' -- 'b'",
                "-- 'a' --",
                "--",
                "--'a'",
                "--  'a'",
                "'--' 'a'",
                '-- "a"',
                "-- a",
                "-- a{b,c}",
                "-- --role 'sql-review'",
                "-- --role='sql-review'",
                "--role 'sql-review' -- 'a'",
            ):
                bad = f"{start} {end}"
                with self.subTest(command=bad):
                    self.assert_denied(self.decide("Bash", command=bad))
                    self.assertIsNone(guard.source_value(bad))

    def test_a_command_of_a_run_prepared_before_the_dashes_is_denied_with_the_step_to_prepare_it_again(self) -> None:
        self.claim()
        fetch, search = source_commands(self.run_directory, "csharp-review")
        for command, name in ((fetch, "path"), (search, "pattern")):
            for given in (f"--{name}='a'", f"--{name}='x{{0,4}}'", f"--{name} 'a'", f'--{name}="a"'):
                old = f"{command.rpartition(' -- ')[0]} {given}"
                with self.subTest(command=old):
                    self.assertEqual(
                        f"Code-review reviewer boundary: give the {name} as a word of its own after --, as in -- "
                        f"'<{name}>'; a prompt that gives --{name}= is of a run an earlier release prepared, which has "
                        "to be prepared again.",
                        self.decide("Bash", command=old),
                    )
                    self.assertIsNone(guard.source_value(old))

    def test_an_earlier_command_of_another_script_or_with_the_other_command_s_option_is_denied_as_no_command(
        self,
    ) -> None:
        # Preparing the run again would help neither, so neither is told to.
        self.claim()
        fetch, search = (
            command.rpartition(" -- ")[0] for command in source_commands(self.run_directory, "csharp-review")
        )
        other = str(guard.SOURCE_SCRIPT.with_name("review_post.py"))
        for old in (
            fetch.replace(str(guard.SOURCE_SCRIPT), other) + " --path='a'",
            search.replace(str(guard.SOURCE_SCRIPT), other) + " --pattern='a'",
            f"{fetch} --pattern='a'",
            f"{search} --path='a'",
        ):
            with self.subTest(command=old):
                self.assertEqual(
                    "Code-review reviewer boundary: run no command except the self-check and source commands the "
                    "prompt gives, exactly as written.",
                    self.decide("Bash", command=old),
                )

    def test_a_word_after_the_value_is_denied_so_argparse_never_reads_another_run_or_role(self) -> None:
        # argparse takes the last --run, --role, and option it reads, and an abbreviation of each, so any word after
        # the value could name another run or role than the one the guard checked.
        self.claim()
        other = self.other_run
        commands = source_commands(self.run_directory, "csharp-review")
        for command, option in zip(commands, ("path", "pattern"), strict=True):
            value = filled(command, "a")
            for bad in (
                f"{value} --run='{other}' --role='sql-review' --{option}='b'",
                f"{value} --{option}='b'",
                f"{value} --ru='{other}' --{option}='b'",
                f"{value} --ro='sql-review'",
                f"{value} * --{option}='b'",
                f"{value} {{x,y}} --{option}='b'",
                f"{value} #'",
                f"{value} --% --{option}='%HOME%'",
                f"{value} @args --{option}='b'",
            ):
                with self.subTest(command=bad):
                    self.assert_denied(self.decide("Bash", command=bad), "as the command's last word")

    def test_a_dollar_sign_before_a_letter_is_denied_in_a_pattern_and_allowed_in_a_path(self) -> None:
        # Claude Code asks before a command with a $ before a letter, even in single quotes; a pattern writes it as
        # [$], and a path, which has no other spelling, is left to that prompt.
        self.claim()
        fetch, search = source_commands(self.run_directory, "csharp-review")
        for pattern in ("$HOME", "a$b", "print[ ]*$x", "${HOME}$Z", "\\$HOME", "[$A-Z]HOME"):
            with self.subTest(pattern=pattern):
                self.assert_denied(
                    self.decide("Bash", command=filled(search, pattern)),
                    "write each dollar sign in the pattern as [$], with no backslash, or last in a longer bracket "
                    "expression",
                )
        for pattern in ("print[ ]*[$]", "a$", "$(", "${x}", "$1", "[$]HOME", "[A-Z$]HOME"):
            with self.subTest(pattern=pattern):
                self.assertIsNone(self.decide("Bash", command=filled(search, pattern)))
        self.assertIsNone(self.decide("Bash", command=filled(fetch, "app/routes/posts.$slug.tsx")))

    # Characters Python's str.strip drops that Bash keeps, as part of the last word or as a command of its own after a
    # line break: a form feed, a vertical tab, U+001C to U+001F, U+0085, Unicode spaces, and a carriage return.
    KEPT_BY_BASH = (
        "\x0c",
        "\x0b",
        "\x1c",
        "\x1d",
        "\x1e",
        "\x1f",
        "\x85",
        "\u00a0",
        "\u2003",
        "\u202f",
        "\u3000",
        "\r",
        "\r\n",
        "\n\x1c",
        "\n\u2003",
    )

    def test_a_character_bash_keeps_at_either_end_of_a_command_is_denied_and_ascii_padding_is_not(self) -> None:
        self.claim()
        check = review_run.self_check_command(self.run_directory, "csharp-review")
        commands = [check, *(filled(command, "a") for command in source_commands(self.run_directory, "csharp-review"))]
        for command in commands:
            for kept in self.KEPT_BY_BASH:
                for bad in (f"{command}{kept}", f"{kept}{command}"):
                    with self.subTest(command=bad):
                        self.assert_denied(self.decide("Bash", command=bad))
            for padded in (f"  {command}  ", f"\t{command}\n", f"\n{command} \n\n"):
                with self.subTest(command=padded):
                    self.assertIsNone(self.decide("Bash", command=padded))

    def test_a_declared_self_check_with_a_character_bash_keeps_at_its_end_is_denied(self) -> None:
        run = self.root / "code-review-run-synthesis"
        run.mkdir()
        check = f'{PYTHON} -B "{self.root / "review_insights.py"}" synthesize --report "{self.root / "i.json"}" --check'
        role = {
            "id": "synthesis",
            "prompt_file": str(run / "synthesis-prompt.md"),
            "result_file": str(run / "synthesis-result.json"),
            "self_check": check,
        }
        (run / "run.json").write_text(
            json.dumps({"schema_version": 3, "roles": [role], "attempts": {"synthesis": 0}}), encoding="utf-8"
        )
        self.assertIsNone(self.decide("Read", agent=OTHER_AGENT, file_path=role["prompt_file"]))
        self.assertIsNone(self.decide("Bash", agent=OTHER_AGENT, command=f"\t{check}\n"))
        for kept in self.KEPT_BY_BASH:
            with self.subTest(kept=kept):
                self.assert_denied(self.decide("Bash", agent=OTHER_AGENT, command=f"{check}{kept}"))


class ClaimTests(GuardFixture):
    def test_a_racing_first_read_keeps_the_first_written_run_and_role(self) -> None:
        for winner, allowed in ((self.run_directory, True), (self.other_run, False)):
            with self.subTest(winner=winner):
                claims = self.root / f"race-{winner.name}"
                winning_role = "sql-review" if allowed else "csharp-review"
                winning_claim = json.dumps({"run": str(winner), "role": winning_role, "attempt": 0})

                def racing_link(
                    copy: Path,
                    target: Path,
                    *,
                    destination: Path = claims / f"{AGENT}.json",
                    content: str = winning_claim,
                ) -> None:
                    destination.write_text(content, encoding="utf-8")
                    REAL_LINK(copy, target)

                with mock.patch.object(guard, "CLAIMS", claims), mock.patch.object(os, "link", racing_link):
                    reason = self.decide("Read", file_path=self.prompt())
                    if allowed:
                        self.assertIsNone(reason)
                    else:
                        self.assert_denied(reason)
                    self.assertEqual(winning_claim, (claims / f"{AGENT}.json").read_text(encoding="utf-8"))
                    self.assertIsNone(self.decide("Write", file_path=self.result(winning_role, winner)))
                    if allowed:
                        self.assert_denied(self.decide("Write", file_path=self.result()))

    def test_a_run_folder_inside_another_runs_tree_is_never_claimed(self) -> None:
        # A pull request's tree, copied into the snapshot, may hold a run folder whose run.json names a result file
        # of the author's choosing.
        chosen = self.root / "chosen" / "anywhere.txt"
        planted = [
            self.run_directory / "source" / "code-review-run-planted",
            self.run_directory / "source" / "app" / "code-review-run-planted",
            self.run_directory / "work" / "code-review-run-planted",
        ]
        for nested in planted:
            nested.mkdir(parents=True)
            role = {"id": "csharp-review", "prompt_file": str(nested / "p.md"), "result_file": str(chosen)}
            nested_state = {"schema_version": 3, "roles": [role], "attempts": {"csharp-review": 0}}
            (nested / "run.json").write_text(json.dumps(nested_state), encoding="utf-8")
            with self.subTest(nested=nested):
                self.assert_denied(
                    self.decide("Read", file_path=str(nested / "p.md")),
                    f"{nested} sits inside the review run {self.run_directory}",
                )
                self.assert_no_claim("a denied first read claims nothing")
                self.assert_denied(self.decide("Write", file_path=str(chosen)), "read the prompt file")
        self.claim()
        self.assertEqual(
            {
                "run": str(self.run_directory),
                "role": "csharp-review",
                "attempt": 0,
            },
            json.loads((self.claims / f"{AGENT}.json").read_text(encoding="utf-8")),
        )
        self.assertIsNone(self.decide("Write", file_path=self.result()))
        for nested in planted:
            with self.subTest(nested=nested, claimed=True):
                self.assert_denied(self.decide("Write", file_path=str(chosen)), "write only your own result file")
                command = review_run.self_check_command(nested, "csharp-review")
                self.assert_denied(self.decide("Bash", command=command), "sits inside the review run")

    def test_a_reviewer_whose_role_check_set_aside_is_denied_every_call_and_its_retry_writes_its_own_result(
        self,
    ) -> None:
        source = str(self.run_directory / "source" / "app" / "Service.cs")
        Path(source).write_text("class Service {}\n", encoding="utf-8")
        self_check = review_run.self_check_command(self.run_directory, "csharp-review")
        self.claim()
        self.assertEqual(
            {"run": str(self.run_directory), "role": "csharp-review", "attempt": 0},
            json.loads((self.claims / f"{AGENT}.json").read_text(encoding="utf-8")),
        )
        self.assertIsNone(self.decide("Write", file_path=self.result()))
        self.assertIsNone(self.decide("Read", file_path=source))
        self.assertIsNone(self.decide("Bash", command=self_check))
        prompt, result = self.set_aside()
        for tool, tool_input in (
            ("Write", {"file_path": self.result()}),
            ("Write", {"file_path": result}),
            ("Edit", {"file_path": self.result()}),
            ("Read", {"file_path": source}),
            ("Read", {"file_path": prompt}),
            ("Bash", {"command": self_check}),
        ):
            with self.subTest(tool=tool, tool_input=tool_input):
                self.assertEqual(
                    "Code-review reviewer boundary: check set this reviewer's role aside and handed it to a fresh "
                    "reviewer with a prompt of its own; stop, and write nothing more.",
                    self.decide(tool, **tool_input),
                )
        self.assert_denied(self.decide("Read", agent=OTHER_AGENT, file_path=self.prompt()), "is not a reviewer prompt")
        self.assertFalse((self.claims / f"{OTHER_AGENT}.json").exists(), "a set-aside prompt claims nothing")
        self.assertIsNone(self.decide("Read", agent=OTHER_AGENT, file_path=prompt))
        self.assertIsNone(self.decide("Write", agent=OTHER_AGENT, file_path=result))
        # The retry's prompt gives its self-check with its attempt, the only one its reviewer may run.
        self.assertIsNone(self.decide("Bash", agent=OTHER_AGENT, command=f"{self_check} --attempt 1"))
        self.assert_denied(self.decide("Bash", agent=OTHER_AGENT, command=self_check), "must name your own attempt")
        self.assert_denied(
            self.decide("Write", agent=OTHER_AGENT, file_path=self.result()), "write only your own result file"
        )
        # The other role, which check did not set aside, keeps its reviewer.
        self.assertIsNone(self.decide("Read", agent=THIRD_AGENT, file_path=self.prompt("sql-review")))
        self.assertIsNone(self.decide("Write", agent=THIRD_AGENT, file_path=self.result("sql-review")))

    def test_a_run_of_another_schema_version_denies_every_call_naming_why_and_claims_nothing(self) -> None:
        # A run an earlier release prepared is one this release judges no reviewer of: the guard binds no reviewer to
        # it, before or after a claim, and says to prepare the review again; a later version is no run it knows.
        state = json.loads((self.run_directory / "run.json").read_text(encoding="utf-8"))
        cases = {
            2: "the run was prepared by an earlier release of the review pipeline; prepare the review again",
            1: "the run was prepared by an earlier release of the review pipeline; prepare the review again",
            0: "the run was prepared by an earlier release of the review pipeline; prepare the review again",
            4: f"{self.run_directory} is not a prepared review run",
        }
        for version, reason in cases.items():
            (self.run_directory / "run.json").write_text(
                json.dumps({**state, "schema_version": version}), encoding="utf-8"
            )
            denied = f"Code-review reviewer boundary: the review run {self.run_directory} could not be read: {reason}."
            with self.subTest(version=version):
                self.assertEqual(denied, self.decide("Read", file_path=self.prompt()))
                self.assertFalse(self.claims.exists() and any(self.claims.iterdir()), "no claim is made")
                self.assertFalse(guard.claimed(self.run_directory, "csharp-review", 0), "no log is started")
        (self.run_directory / "run.json").write_text(json.dumps(state), encoding="utf-8")
        self.assertIsNone(self.decide("Read", file_path=self.prompt()))
        (self.run_directory / "run.json").write_text(json.dumps({**state, "schema_version": 1}), encoding="utf-8")
        self.assertEqual(
            f"Code-review reviewer boundary: the review run {self.run_directory} could not be read: {cases[1]}.",
            self.decide("Write", file_path=self.result()),
            "a claim made before the run was replaced is denied too",
        )

    def test_a_claim_an_earlier_release_made_which_names_no_attempt_denies_every_call_naming_why(self) -> None:
        # An earlier guard bound a claim to the prompt it read, or, before that, to nothing: neither names an attempt,
        # so no call can be judged against it, and the reviewer is told to stop while the role runs again.
        earlier = (
            "Code-review reviewer boundary: an earlier release of the reviewer guard made this reviewer's claim; stop, "
            "and write nothing more: the role runs again with a fresh reviewer."
        )
        self.claims.mkdir()
        for older in (
            {"run": str(self.run_directory), "role": "csharp-review"},
            {"run": str(self.run_directory), "role": "csharp-review", "prompt": self.prompt()},
        ):
            (self.claims / f"{AGENT}.json").write_text(json.dumps(older), encoding="utf-8")
            with self.subTest(claim=sorted(older)):
                self.assertEqual(earlier, self.decide("Write", file_path=self.result()))
                self.assertEqual(earlier, self.decide("Read", file_path=self.prompt()))
                self.assertFalse(guard.claimed(self.run_directory, "csharp-review", 0), "an earlier claim logs nothing")
        for attempt in (-1, True, "0", None, 0.0):
            claim = {"run": str(self.run_directory), "role": "csharp-review", "attempt": attempt}
            (self.claims / f"{AGENT}.json").write_text(json.dumps(claim), encoding="utf-8")
            with self.subTest(attempt=attempt):
                self.assertEqual(UNREADABLE_CLAIM, self.decide("Write", file_path=self.result()))
        claim = {"run": str(self.run_directory), "role": "csharp-review", "attempt": 0}
        (self.claims / f"{AGENT}.json").write_text(json.dumps(claim), encoding="utf-8")
        self.assertIsNone(self.decide("Write", file_path=self.result()))

    def test_a_claim_of_an_attempt_the_run_has_not_reached_is_denied_as_set_aside(self) -> None:
        # Only the attempt run.json names counts: a claim naming a later one, as no guard makes, holds nothing either.
        self.claims.mkdir()
        claim = {"run": str(self.run_directory), "role": "csharp-review", "attempt": 1}
        (self.claims / f"{AGENT}.json").write_text(json.dumps(claim), encoding="utf-8")
        self.assertEqual(
            "Code-review reviewer boundary: check set this reviewer's role aside and handed it to a fresh reviewer "
            "with a prompt of its own; stop, and write nothing more.",
            self.decide("Write", file_path=self.result()),
        )

    def test_a_run_is_found_only_under_the_temporary_directory(self) -> None:
        # The fixture's runs sit in a folder of the temporary directory; held to another one, they are no runs.
        elsewhere = guard._spellings(self.root / "elsewhere")
        with mock.patch.object(guard, "temporary_roots", return_value=elsewhere):
            self.assertIsNone(guard.run_root(Path(self.prompt())))
            self.assert_denied(self.decide("Read", file_path=self.prompt()), "is outside every folder it may use")
        self.assert_no_claim()
        self.claim()

    def test_without_an_agent_id_every_guarded_call_is_denied(self) -> None:
        for agent in (None, "", "../escape", "a b", 7):
            with self.subTest(agent=agent):
                event: dict[str, Any] = {
                    "tool_name": "Read",
                    "tool_input": {"file_path": self.prompt()},
                    "cwd": str(self.outside_cwd),
                }
                if agent is not None:
                    event["agent_id"] = agent
                self.assert_denied(guard.decide(event), "agent ID")
                for tool, tool_input in (
                    ("Write", {"file_path": self.result()}),
                    ("Bash", {"command": review_run.self_check_command(self.run_directory, "csharp-review")}),
                ):
                    self.assert_denied(guard.decide({**event, "tool_name": tool, "tool_input": tool_input}))
        self.assert_no_claim()

    def test_a_claim_is_one_file_per_agent_naming_its_run_and_role(self) -> None:
        self.claim()
        claim = json.loads((self.claims / f"{AGENT}.json").read_text(encoding="utf-8"))
        self.assertEqual(
            {
                "run": str(self.run_directory),
                "role": "csharp-review",
                "attempt": 0,
            },
            claim,
        )

    def test_an_unreadable_claim_denies(self) -> None:
        self.claims.mkdir()
        (self.claims / f"{AGENT}.json").write_text("not json", encoding="utf-8")
        self.assert_denied(self.decide("Read", file_path=self.prompt()))
        (self.claims / f"{AGENT}.json").write_text(json.dumps({"run": str(self.run_directory)}), encoding="utf-8")
        self.assert_denied(self.decide("Write", file_path=self.result()))

    def test_a_run_or_claim_the_parser_refuses_denies_as_unreadable_and_is_retired_only_once_it_is_old(self) -> None:
        run_file = self.run_directory / "run.json"
        run = run_file.read_bytes()
        stale = self.claims / f"{OTHER_AGENT}.json"
        for reason, content in UNPARSEABLE_JSON.items():
            with self.subTest(reason=reason):
                run_file.write_bytes(content)
                self.assertRegex(
                    self.decide("Read", file_path=self.prompt()) or "",
                    rf"^Code-review reviewer boundary: the review run {re.escape(str(self.run_directory))} could not "
                    r"be read: \S.*\.$",
                )
                run_file.write_bytes(run)
                self.claims.mkdir(exist_ok=True)
                (self.claims / f"{AGENT}.json").write_bytes(content)
                self.assertEqual(UNREADABLE_CLAIM, self.decide("Write", file_path=self.result()))
                (self.claims / f"{AGENT}.json").unlink()
                # A new claim prunes claims whose run is gone; one it cannot read is kept while a guard may still be
                # writing it, and retired once it is old.
                stale.write_bytes(content)
                self.claim()
                self.assertEqual(content, stale.read_bytes())
                self.unclaim()
                age_by(stale, UNREADABLE_CLAIM_AGE)
                self.claim()
                self.assertFalse(stale.exists())
                self.assertEqual(content, (self.claims / "retired" / stale.name).read_bytes())
                self.assertEqual(RETIRED_CLAIM, self.decide("Read", agent=OTHER_AGENT, file_path=self.prompt()))
                self.unclaim()

    def test_a_claim_the_parser_refuses_is_retired_from_exactly_the_age_on(self) -> None:
        # The age is a bound the claim reaches, not one it must pass: at exactly UNREADABLE_CLAIM_AGE seconds old it is
        # retired, and a second younger it is kept. The clock is fixed, so the ages are exact.
        stale = self.root / "stale.json"
        stale.write_bytes(next(iter(UNPARSEABLE_JSON.values())))
        os.utime(stale, (1_000_000, 1_000_000))
        status = stale.stat()
        for now, expected in (
            (1_000_000 + UNREADABLE_CLAIM_AGE, guard.RETIRE),
            (1_000_000 + UNREADABLE_CLAIM_AGE - 1, guard.KEEP),
        ):
            with self.subTest(now=now), mock.patch.object(time, "time", return_value=float(now)):
                self.assertEqual(expected, guard._stale_claim(status, io.BytesIO(stale.read_bytes())))

    def test_a_claim_whose_write_fails_after_the_create_or_part_way_leaves_none_and_a_retry_claims(self) -> None:
        # The disk fills once the claim's file is created, or part way through its write: whichever file the guard
        # writes the claim through, the failed call leaves no claim, so the retry is a first read that claims anew.
        claim = {
            "run": str(self.run_directory),
            "role": "csharp-review",
            "attempt": 0,
        }
        for fault, patches in (
            ("after the create", self.full_disk_after_the_create()),
            ("part way through the write", self.full_disk_part_way()),
        ):
            with self.subTest(fault=fault):
                self.forget_claims()
                with contextlib.ExitStack() as stack:
                    for patch in patches:
                        stack.enter_context(patch)
                    reason = self.decide("Read", file_path=self.prompt())
                self.assertEqual(
                    "Code-review reviewer boundary: this reviewer's claim could not be made: "
                    f"[Errno {errno.ENOSPC}] {os.strerror(errno.ENOSPC)}.",
                    reason,
                )
                self.assertFalse((self.claims / f"{AGENT}.json").exists(), "a failed write leaves no claim")
                self.assertFalse(guard.claimed(self.run_directory, "csharp-review", 0))
                self.claim()
                self.assertEqual(claim, json.loads((self.claims / f"{AGENT}.json").read_text(encoding="utf-8")))
                self.assertTrue(guard.claimed(self.run_directory, "csharp-review", 0))

    def full_disk_after_the_create(self) -> list[Any]:
        """os.open creating a file in the claims folder other than the prune's lock, then failing as a full disk does,
        the file left created."""
        real_open = os.open

        def full_disk(file: Any, flags: int, *args: Any, **kwargs: Any) -> int:
            descriptor = real_open(file, flags, *args, **kwargs)
            if flags & os.O_CREAT and Path(file).parent == self.claims and Path(file).name != guard.PRUNE_LOCK:
                os.close(descriptor)
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
            return descriptor

        return [mock.patch.object(os, "open", full_disk)]

    def full_disk_part_way(self) -> list[Any]:
        """Every write, through a descriptor or a stream os.fdopen made, writing the first half of what it is given
        and then failing as a full disk does."""
        real_write, real_fdopen = os.write, os.fdopen

        def full_disk(descriptor: int, data: Any) -> int:
            real_write(descriptor, bytes(data[: len(data) // 2]))
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

        class HalfStream:
            def __init__(self, stream: Any) -> None:
                self.stream = stream

            def __enter__(self) -> HalfStream:
                return self

            def __exit__(self, *exc: object) -> None:
                self.stream.close()

            def write(self, text: str) -> int:
                self.stream.write(text[: len(text) // 2])
                self.stream.flush()
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

        def half_stream(*args: Any, **kwargs: Any) -> HalfStream:
            return HalfStream(real_fdopen(*args, **kwargs))

        return [mock.patch.object(os, "write", full_disk), mock.patch.object(os, "fdopen", half_stream)]

    def test_a_parallel_first_call_at_any_step_of_a_claim_reads_the_whole_claim_or_none(self) -> None:
        # The agent's second first read runs in the middle of the first one's claim, at each step the claim takes: it
        # finds no claim and claims itself, or finds the whole claim, never part of one. Once the first has reserved the
        # attempt's read log, which it does before it writes the claim, the second finds the attempt held and its
        # agent's claim not yet in place, so it is denied, and the agent's next read is judged against the claim; the
        # first read holds either way, and the claim is made once.
        claim = {
            "run": str(self.run_directory),
            "role": "csharp-review",
            "attempt": 0,
        }
        held = (
            "Code-review reviewer boundary: this attempt at the role csharp-review is being claimed, or another "
            "reviewer holds it; if your task named this prompt file, read it again."
        )
        ran: list[str] = []
        # The prune's lock is opened before the log is reserved; the claim's copy is written after it.
        for step, parallel_reason in (
            ("open", None),
            ("fdopen", held),
            ("write", held),
            ("fsync", held),
            ("link", held),
        ):
            with self.subTest(step=step):
                self.forget_claims()
                parallel: list[str | None] = []
                with mock.patch.object(os, step, self.parallel_first_read(step, getattr(os, step), parallel, ran)):
                    self.assertIsNone(self.decide("Read", file_path=self.prompt()))
                self.assertEqual([parallel_reason] if parallel else [], parallel, "a step the claim takes")
                self.assertEqual(claim, json.loads((self.claims / f"{AGENT}.json").read_text(encoding="utf-8")))
                self.assertIsNone(self.decide("Read", file_path=self.prompt()), "the agent's next read holds")
        self.assertIn("link", ran, "the claim is linked into place")

    def parallel_first_read(self, step: str, real: Any, parallel: list[str | None], ran: list[str]) -> Any:
        """`real`, the os function named `step`, which first makes the agent's parallel first read, once, and keeps
        its denial reason, or None, in `parallel`, and `step` in `ran`."""

        def at_step(*args: Any, **kwargs: Any) -> Any:
            if not parallel:
                parallel.append("running")
                parallel[0] = self.decide("Read", file_path=self.prompt())
                ran.append(step)
            return real(*args, **kwargs)

        return at_step

    def test_a_claim_made_whose_copy_is_left_holds_and_is_allowed_and_one_not_made_leaves_none(self) -> None:
        # Holds on every platform. A claim made whose copy's name no try removed, as on Windows while another reader
        # holds the claim open, is allowed; one whose removal an interrupt ended still denies, and holds.
        real_create = atomic_file.create_bytes

        def unfinished(made: bool, failure: BaseException | None = None) -> Any:
            def create(path: Path, data: bytes, **kwargs: Any) -> None:
                copy = path.with_name(f".{path.name}.left.tmp")
                if made:
                    real_create(path, data, **kwargs)
                raise atomic_file.UnfinishedCopyError(
                    target=path,
                    copy=copy,
                    failure=failure or OSError(errno.EIO, "I/O error"),
                    removal=PermissionError(errno.EACCES, "Permission denied"),
                    made=made,
                )

            return create

        target = self.claims / f"{AGENT}.json"
        with mock.patch.object(atomic_file, "create_bytes", unfinished(made=False)):
            self.assertEqual(
                "Code-review reviewer boundary: this reviewer's claim could not be made: Cannot remove "
                f"{target.with_name(f'.{target.name}.left.tmp')}, the unfinished copy of {target}: [Errno "
                f"{errno.EACCES}] Permission denied.",
                self.decide("Read", file_path=self.prompt()),
            )
        self.assert_no_claim("a claim not made is no claim")
        self.assertFalse(guard.claimed(self.run_directory, "csharp-review", 0))
        with mock.patch.object(atomic_file, "create_bytes", unfinished(made=True, failure=KeyboardInterrupt())):
            self.assertEqual(
                "Code-review reviewer boundary: this reviewer's claim is made, but the copy it was written through is "
                "left; read the prompt file your task names first.",
                self.decide("Read", file_path=self.prompt()),
            )
        self.assertTrue(guard.claimed(self.run_directory, "csharp-review", 0), "the claim holds, so its log is started")
        self.assertIsNone(self.decide("Read", file_path=self.prompt()))
        self.assertIsNone(self.decide("Write", file_path=self.result()))
        self.assert_denied(self.decide("Write", file_path=self.result("sql-review")), "write only your own result file")
        with mock.patch.object(atomic_file, "create_bytes", unfinished(made=True)):
            self.assertIsNone(self.decide("Read", agent=OTHER_AGENT, file_path=self.prompt("sql-review")))
        self.assertTrue(guard.claimed(self.run_directory, "sql-review", 0), "the claim holds, so its log is started")
        self.assertIsNone(self.decide("Write", agent=OTHER_AGENT, file_path=self.result("sql-review")))
        self.assert_denied(self.decide("Write", agent=OTHER_AGENT, file_path=self.result()), "write only your own")

    def test_a_claim_whose_copy_a_reader_holds_past_every_try_is_allowed_and_the_copy_pruned_once_old(self) -> None:
        # Holds on every platform, by injected refusals of every try to remove the copy's name, as a file system may
        # refuse it while another guard's prune or this agent's parallel first read holds the claim open throughout.
        refused: list[Path] = []

        def unlink(path: Path, missing_ok: bool = False) -> None:
            if path.name.startswith(f".{AGENT}.json."):
                refused.append(path)
                raise PermissionError(errno.EACCES, "the file is being used by another process", str(path))
            REAL_UNLINK(path, missing_ok=missing_ok)

        with mock.patch.object(Path, "unlink", unlink), mock.patch.object(time, "sleep"):
            self.claim()
        self.assertGreater(len(refused), 2, "the copy's removal was tried after waits, and refused each time")
        self.assert_made_claim_with_its_copy_left(refused[:1])

    def test_a_reader_holding_the_claim_open_while_its_create_removes_the_copy_keeps_no_read_from_its_claim(
        self,
    ) -> None:
        # The race of a claim made while another reader, another guard's prune or this agent's parallel first read,
        # holds it open by its own name, as both do, with a real handle from the link until the call is decided. Holds
        # on every platform: where the file system removes the copy's name meanwhile, as Linux, macOS, and the NTFS of
        # CI's Windows runner all do, no copy is left; where one refuses it, the copy is left and pruned once old.
        reader = contextlib.ExitStack()
        held: list[Path] = []

        def link_then_hold(source: Any, target: Any, *args: Any, **kwargs: Any) -> None:
            REAL_LINK(source, target, *args, **kwargs)
            if Path(target).name == f"{AGENT}.json":
                reader.callback(os.close, os.open(target, os.O_RDONLY))
                held.append(Path(target))

        with reader, mock.patch.object(os, "link", link_then_hold), mock.patch.object(time, "sleep"):
            self.claim()
        self.assertEqual(1, len(held), "the reader held the claim from its link until the call was decided")
        left = sorted(self.claims.glob(f".{AGENT}.json.*.tmp"))
        self.assert_made_claim_with_its_copy_left(left)

    def assert_made_claim_with_its_copy_left(self, copies: list[Path]) -> None:
        """The agent's claim of the csharp-review role holds, its copies, if any, are left beside it, and a later
        claim prunes them once they are LEFTOVER_COPY_AGE old, keeping the claim they are names of."""
        claim = {
            "run": str(self.run_directory),
            "role": "csharp-review",
            "attempt": 0,
        }
        self.assertEqual(claim, json.loads((self.claims / f"{AGENT}.json").read_text(encoding="utf-8")))
        for copy in copies:
            self.assertTrue(copy.is_file(), "the copy is left for the prune of leftover copies")
        self.assertTrue(guard.claimed(self.run_directory, "csharp-review", 0), "the claim's read log is started")
        self.assertIsNone(self.decide("Read", file_path=self.prompt()))
        self.assertIsNone(self.decide("Write", file_path=self.result()))
        self.assert_denied(self.decide("Write", file_path=self.result("sql-review")), "write only your own result file")
        for copy in copies:
            age_by(copy, LEFTOVER_COPY_AGE)
        self.claim("sql-review", agent=OTHER_AGENT)
        self.assertEqual([], sorted(self.claims.glob(f".{AGENT}.json.*.tmp")), "a later claim prunes the old copy")
        self.assertEqual(claim, json.loads((self.claims / f"{AGENT}.json").read_text(encoding="utf-8")))

    def test_an_older_guard_s_empty_or_partial_claim_denies_naming_the_remedy_and_is_retired_once_old(self) -> None:
        # An older guard created a claim and then wrote it, so a write that failed or was killed left it empty or
        # partial. Its own agent is denied with the remedy; a new claim retires it once no guard can still be writing
        # it, and its agent stays denied for good, as one whose run is gone does: a claim that once was whole may have
        # let that agent read what a pull request holds.
        whole = json.dumps(
            {
                "run": str(self.run_directory),
                "role": "csharp-review",
                "attempt": 0,
            }
        ).encode()
        for content in (b"", whole[: len(whole) // 2]):
            with self.subTest(content=content):
                self.forget_claims()
                self.claims.mkdir()
                broken = self.claims / f"{OTHER_AGENT}.json"
                broken.write_bytes(content)
                for tool, tool_input in (
                    ("Read", {"file_path": self.prompt()}),
                    ("Write", {"file_path": self.result()}),
                ):
                    self.assertEqual(UNREADABLE_CLAIM, self.decide(tool, agent=OTHER_AGENT, **tool_input))
                age_by(broken, UNREADABLE_CLAIM_AGE - 60)
                self.claim()
                self.assertEqual(content, broken.read_bytes(), "a young claim is kept")
                age_by(broken, 120)
                self.unclaim()  # one attempt is one reviewer's
                self.claim(agent="a000000000000000f")
                self.assertFalse(broken.exists(), "an old claim is retired")
                self.assertEqual(content, (self.claims / "retired" / f"{OTHER_AGENT}.json").read_bytes())
                for tool, tool_input in (
                    ("Read", {"file_path": self.prompt("sql-review")}),
                    ("Read", {"file_path": self.prompt(run=self.other_run)}),
                    ("Write", {"file_path": self.result("sql-review")}),
                ):
                    with self.subTest(tool=tool, tool_input=tool_input):
                        self.assertEqual(RETIRED_CLAIM, self.decide(tool, agent=OTHER_AGENT, **tool_input))
                self.assertFalse((self.claims / f"{OTHER_AGENT}.json").exists(), "its agent makes no claim")
                fresh = "a0000000000000e0f"
                self.claim("sql-review", agent=fresh)
                self.assertIsNone(self.decide("Write", agent=fresh, file_path=self.result("sql-review")))

    def test_a_claim_on_a_role_the_run_no_longer_has_denies(self) -> None:
        self.claim()
        make_run(self.run_directory, ["sql-review"])
        self.assert_denied(self.decide("Write", file_path=self.result()))

    def test_a_new_claim_retires_claims_whose_run_is_gone(self) -> None:
        self.claims.mkdir()
        stale = self.claims / f"{OTHER_AGENT}.json"
        stale.write_text(
            json.dumps(
                {
                    "run": str(self.root / "code-review-run-gone"),
                    "role": "x",
                    "attempt": 0,
                }
            ),
            encoding="utf-8",
        )
        live = self.claims / "a000000000000000f.json"
        live.write_text(
            json.dumps(
                {
                    "run": str(self.other_run),
                    "role": "csharp-review",
                    "attempt": 0,
                }
            ),
            encoding="utf-8",
        )
        self.claim()
        self.assertEqual(
            sorted([f"{AGENT}.json", live.name, guard.RETIRED_FOLDER]),
            sorted(path.name for path in kept_out(self.claims.iterdir())),
        )
        self.assertEqual([stale.name], [path.name for path in (self.claims / guard.RETIRED_FOLDER).iterdir()])

    def test_a_new_claim_keeps_a_claim_whose_run_file_it_cannot_stat(self) -> None:
        # Its run is not known to be gone, so the claim another reviewer holds stays.
        self.claims.mkdir()
        live = self.claims / "a000000000000000f.json"
        live.write_text(
            json.dumps(
                {
                    "run": str(self.other_run),
                    "role": "csharp-review",
                    "attempt": 0,
                }
            ),
            encoding="utf-8",
        )
        with unstatable(self.other_run / "run.json"):
            self.claim()
        self.assertEqual(
            sorted([f"{AGENT}.json", live.name]), sorted(path.name for path in kept_out(self.claims.iterdir()))
        )


class RunFileReplacedForAMomentTests(GuardFixture):
    """The guard's checks that a run holds run.json, which `check`, `next_role`, and finalize replace through
    atomic_file while the guard reads it, made while Windows hides its name for a moment. Holds on every platform, by
    injected absences."""

    def assert_only_retired(self, count: int) -> None:
        """The claims folder holds this agent's claim and the retired folder, which holds `count` claims."""
        self.assertEqual(
            [f"{AGENT}.json", guard.RETIRED_FOLDER], sorted(path.name for path in kept_out(self.claims.iterdir()))
        )
        self.assertEqual(count, len(list((self.claims / guard.RETIRED_FOLDER).iterdir())))

    def test_a_run_whose_run_json_is_hidden_for_a_while_is_found_and_its_first_read_allowed(self) -> None:
        run_file = self.run_directory / "run.json"
        for tries in (1, 5):
            with self.subTest(tries=tries):
                with hidden_for_a_moment(run_file, tries) as waits:
                    self.assertEqual(self.run_directory, guard.run_root(Path(self.prompt())))
                self.assertEqual(BACK_OFF[:tries], waits)
        with hidden_for_a_moment(run_file, 2):
            self.claim()

    def test_a_run_whose_run_json_is_missing_throughout_is_none_once_the_back_off_is_spent(self) -> None:
        # The admitted form: a folder of a run's shape that holds no run.json is no run.
        with hidden_for_a_moment(self.run_directory / "run.json", None) as waits:
            self.assertIsNone(guard.run_root(Path(self.prompt())))
        self.assertEqual(BACK_OFF, waits)

    def test_a_folder_of_a_run_s_shape_holding_a_folder_named_run_json_is_no_run(self) -> None:
        # Only a file named run.json makes a run; a folder in its place is no run, answered at once, never raised and
        # never waited out.
        shaped = self.root / "code-review-run-folder"
        (shaped / "run.json").mkdir(parents=True)
        with hidden_for_a_moment(shaped / "absent", 0) as waits:
            self.assertIsNone(guard.run_root(shaped / "work" / "csharp-review.prompt.md"))
        self.assertEqual([], waits)

    def test_a_live_claim_whose_run_json_is_hidden_for_a_while_is_never_pruned(self) -> None:
        # Read as gone, the other reviewer's claim would be deleted, and its next call denied as a first one.
        self.claims.mkdir()
        live = self.claims / "a000000000000000f.json"
        live.write_text(
            json.dumps({"run": str(self.other_run), "role": "csharp-review", "attempt": 0}),
            encoding="utf-8",
        )
        with hidden_for_a_moment(self.other_run / "run.json", 2) as waits:
            self.claim()
        self.assertEqual(BACK_OFF[:2], waits)
        self.assertEqual(
            sorted([f"{AGENT}.json", live.name]), sorted(path.name for path in kept_out(self.claims.iterdir()))
        )

    def test_claims_whose_run_folder_is_gone_are_pruned_at_once_without_a_wait(self) -> None:
        # Finalize removes a run's folder, and a replace never hides a folder, so the claims of many finished runs
        # are pruned without the back-off a run.json alone would get, keeping the prune inside the hook's time.
        self.claims.mkdir()
        gone = [self.root / f"code-review-run-gone-{index}" for index in range(40)]
        for index, run in enumerate(gone):
            claim = self.claims / f"a{index:016x}.json"
            claim.write_text(
                json.dumps({"run": str(run), "role": "csharp-review", "attempt": 0}),
                encoding="utf-8",
            )
        self.assertEqual(len(gone), len(list(self.claims.glob("a*.json"))), "each planted claim is there to prune")
        with hidden_for_a_moment(gone[0] / "run.json", None) as waits:
            self.claim()
        self.assertEqual([], waits)
        self.assert_only_retired(len(gone))

    def test_a_claim_whose_run_is_a_regular_file_is_pruned_at_once_without_a_wait(self) -> None:
        # A file where the run's folder should be is no run, and a replace never puts one there, so it is not waited
        # out either.
        self.claims.mkdir()
        not_a_run = self.root / "code-review-run-file"
        not_a_run.write_text("", encoding="utf-8")
        stale = self.claims / "a000000000000000f.json"
        stale.write_text(
            json.dumps({"run": str(not_a_run), "role": "csharp-review", "attempt": 0}),
            encoding="utf-8",
        )
        self.assertTrue(stale.is_file(), "the planted claim is there to prune")
        with hidden_for_a_moment(not_a_run / "run.json", None) as waits:
            self.claim()
        self.assertEqual([], waits)
        self.assert_only_retired(1)

    def test_a_claim_whose_run_json_is_missing_throughout_is_pruned_once_the_back_off_is_spent(self) -> None:
        self.claims.mkdir()
        stale = self.claims / "a000000000000000f.json"
        stale.write_text(
            json.dumps({"run": str(self.other_run), "role": "csharp-review", "attempt": 0}),
            encoding="utf-8",
        )
        with hidden_for_a_moment(self.other_run / "run.json", None) as waits:
            self.claim()
        self.assertEqual(BACK_OFF, waits)
        self.assert_only_retired(1)


STALE_CLAIMS = ("unparseable and old", "of a run that is gone")


class PruneTests(GuardFixture):
    """A first read prunes under a lock and removes only the file it judged, so no claim made after the judgment is
    removed; it prunes a copy a killed create left; and a claim the file system cannot link into place denies naming
    the cause and the remedy."""

    def stale_claim(self, kind: str) -> tuple[Path, str]:
        """Agent OTHER_AGENT's claim, of `kind`, which a prune retires, in an otherwise empty claims folder, with the
        reason its agent's own read is denied while the claim is there."""
        self.forget_claims()
        self.claims.mkdir()
        stale = self.claims / f"{OTHER_AGENT}.json"
        if kind == "unparseable and old":
            stale.write_bytes(b'{"run": ')
            age_by(stale, UNREADABLE_CLAIM_AGE)
            return stale, UNREADABLE_CLAIM
        gone = self.root / "code-review-run-gone"
        stale.write_text(
            json.dumps({"run": str(gone), "role": "csharp-review", "attempt": 0}),
            encoding="utf-8",
        )
        return stale, f"Code-review reviewer boundary: the review run {gone} could not be read: {RUN_GONE}."

    def test_an_agent_whose_run_is_gone_claims_no_other_run_once_another_claim_prunes_its_own(self) -> None:
        # The agent has read what the pull request holds under its claim, so a run it claimed after its own was
        # pruned would be one that content chose. Every later call of it, a first read of another run's prompt included,
        # is denied naming why.
        held = str(self.run_directory / "source" / "app" / "Service.cs")
        Path(held).write_text("class Service {}\n", encoding="utf-8")
        self.claim()
        self.assertIsNone(self.decide("Read", file_path=held))
        shutil.rmtree(self.run_directory)  # as finalize removes it, while the reviewer still runs
        self.claim(run=self.other_run, agent=OTHER_AGENT)  # another reviewer's first read prunes
        later = make_run(self.root / "code-review-run-ghi", ["csharp-review"])
        for tool, tool_input in (
            ("Read", {"file_path": self.prompt(run=later)}),
            ("Read", {"file_path": self.prompt(run=self.other_run)}),
            ("Write", {"file_path": self.result(run=later)}),
        ):
            with self.subTest(tool=tool, tool_input=tool_input):
                self.assertEqual(RETIRED_CLAIM, self.decide(tool, **tool_input))
        log = guard.read_log(later, "csharp-review", 0)
        self.assertFalse(log.exists(), "the later run's attempt is left to its reviewer")
        self.assertFalse(guard.reservation_marker(log).exists(), "and no reservation of it is made")
        self.assertFalse((self.claims / f"{AGENT}.json").exists(), "no claim is made")
        self.claim(run=later, agent=THIRD_AGENT)
        self.assertIsNone(self.decide("Write", agent=THIRD_AGENT, file_path=self.result(run=later)))

    def test_a_claim_whose_move_fails_is_kept_and_its_agent_still_denied(self) -> None:
        self.claim()
        shutil.rmtree(self.run_directory)
        later = make_run(self.root / "code-review-run-ghi", ["csharp-review"])
        refused = PermissionError(errno.EACCES, "refused by the test")
        for name in ("the move", "the folder"):
            with self.subTest(name=name):
                if name == "the move":
                    with mock.patch.object(Path, "replace", side_effect=refused):
                        self.claim(run=self.other_run, agent=OTHER_AGENT)
                else:  # a file where the retired folder goes, so it cannot be made and the move fails
                    shutil.rmtree(self.claims / guard.RETIRED_FOLDER, ignore_errors=True)
                    (self.claims / guard.RETIRED_FOLDER).write_text("", encoding="utf-8")
                    self.claim(run=self.other_run, agent=OTHER_AGENT)
                self.assertTrue((self.claims / f"{AGENT}.json").is_file(), "the claim is kept")
                self.assert_denied(
                    self.decide("Read", file_path=self.prompt(run=later)),
                    f"the review run {self.run_directory} could not be read",
                )
                self.assertFalse(guard.claimed(later, "csharp-review", 0))
                (self.claims / f"{OTHER_AGENT}.json").unlink()
                guard.read_log(self.other_run, "csharp-review", 0).unlink()

    def test_a_retired_name_that_is_not_a_file_or_cannot_be_examined_denies(self) -> None:
        self.claims.mkdir()
        retired = self.claims / guard.RETIRED_FOLDER
        retired.mkdir()
        (retired / f"{AGENT}.json").mkdir()
        self.assert_denied(
            self.decide("Read", file_path=self.prompt()), "this reviewer's retired claim is not a file, so the guard"
        )
        self.assert_no_claim_of(AGENT)
        (retired / f"{AGENT}.json").rmdir()
        with unstatable(retired / f"{AGENT}.json"):
            self.assert_denied(self.decide("Read", file_path=self.prompt()), "this reviewer's retired claim cannot be")
        self.assert_no_claim_of(AGENT)
        self.claim()  # nothing at the retired name: a first read

    def assert_no_claim_of(self, agent: str) -> None:
        self.assertFalse((self.claims / f"{agent}.json").exists(), "a denied first read claims nothing")
        self.assertFalse(guard.claimed(self.run_directory, "csharp-review", 0))

    def test_a_retired_claim_still_marks_its_attempt_ended(self) -> None:
        # A run.json a prune read as gone while the run stays, as one hidden past its waits on Windows, retires a live
        # reviewer's claim: its end is still marked, so check does not wait the attempt out until it is overdue.
        self.claim(agent=OTHER_AGENT, role="sql-review")
        with hidden_for_a_moment(self.run_directory / "run.json", None):
            self.claim(run=self.other_run)
        self.assertTrue((self.claims / guard.RETIRED_FOLDER / f"{OTHER_AGENT}.json").is_file())
        self.assertEqual(0, guard.stop(json.dumps({"agent_id": OTHER_AGENT}), None))
        lines = guard.read_log(self.run_directory, "sql-review", 0).read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.dumps(guard.ENDED_ENTRY)], lines[-1:])

    def test_a_claim_at_its_own_name_that_cannot_be_read_marks_nothing(self) -> None:
        # A claim at the agent's own name that does not parse, or is no file, cannot say which attempt ended, so the
        # Stop hook marks nothing and exits 0. It is never passed over for a retired copy of the agent's claim, which
        # here names the run, so a hook that read that copy instead would mark it.
        self.claim(agent=OTHER_AGENT, role="sql-review")
        claim = self.claims / f"{OTHER_AGENT}.json"
        (self.claims / guard.RETIRED_FOLDER).mkdir(exist_ok=True)
        REAL_REPLACE(claim, self.claims / guard.RETIRED_FOLDER / claim.name)
        log = guard.read_log(self.run_directory, "sql-review", 0)
        before = log.read_text(encoding="utf-8")
        for kind in ("it does not parse", "it is a directory"):
            with self.subTest(kind=kind):
                if kind == "it does not parse":
                    claim.write_bytes(UNPARSEABLE_JSON["not JSON"])
                else:
                    claim.mkdir()
                self.assertEqual(0, guard.stop(json.dumps({"agent_id": OTHER_AGENT}), None))
                self.assertEqual(before, log.read_text(encoding="utf-8"), "no end is marked")
                if claim.is_dir():
                    claim.rmdir()
                else:
                    claim.unlink()

    def test_a_live_claim_marks_its_attempt_ended_though_its_run_json_is_gone(self) -> None:
        # Only a retired claim's run is judged before its end is marked, since a run a prune found gone may have been
        # made again by another account. A claim at its own name is the stopping reviewer's own, so its end is marked
        # even when the run's run.json is gone by then.
        self.claim(agent=OTHER_AGENT, role="sql-review")
        (self.run_directory / "run.json").unlink()
        self.assertEqual(0, guard.stop(json.dumps({"agent_id": OTHER_AGENT}), None))
        lines = guard.read_log(self.run_directory, "sql-review", 0).read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.dumps(guard.ENDED_ENTRY)], lines[-1:])

    def test_a_claim_retired_between_the_stop_hook_s_look_and_its_read_still_marks_its_attempt_ended(self) -> None:
        # A prune may retire the claim while the Stop hook reads it: the hook reads the claim's own name first and,
        # finding it gone, reads the retired one.
        self.claim(agent=OTHER_AGENT, role="sql-review")
        claim = self.claims / f"{OTHER_AGENT}.json"
        read_file = json_reader.read_file

        def retired_meanwhile(path: Path, **options: Any) -> Any:
            if path.name == claim.name and path.parent.name != guard.RETIRED_FOLDER and claim.exists():
                (self.claims / guard.RETIRED_FOLDER).mkdir(exist_ok=True)
                REAL_REPLACE(claim, self.claims / guard.RETIRED_FOLDER / claim.name)
            return read_file(path, **options)

        with mock.patch.object(json_reader, "read_file", retired_meanwhile):
            self.assertEqual(0, guard.stop(json.dumps({"agent_id": OTHER_AGENT}), None))
        lines = guard.read_log(self.run_directory, "sql-review", 0).read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.dumps(guard.ENDED_ENTRY)], lines[-1:])

    def test_a_retired_claim_marks_nothing_in_a_run_that_is_not_the_user_s_own_or_holds_no_run_json(self) -> None:
        # A retired claim names a run a prune found gone. Another account may make a folder by that name in a shared
        # temporary directory, with a log there that links to a file of this user's, so its end is marked only in a
        # folder this user owns, that no one else may write, that is no link, and that holds its run.json.
        kinds = ["its run.json is gone"]
        if sys.platform != "win32":  # Windows mode bits say nothing about who may write a folder
            kinds += ["others may write it", "it is a link"]
        for index, kind in enumerate(kinds):
            with self.subTest(kind=kind):
                run = make_run(self.root / f"code-review-run-retired-{index}", ["sql-review"])
                self.claim("sql-review", run=run, agent=OTHER_AGENT)
                (self.claims / guard.RETIRED_FOLDER).mkdir(exist_ok=True)
                claim = self.claims / f"{OTHER_AGENT}.json"
                REAL_REPLACE(claim, self.claims / guard.RETIRED_FOLDER / claim.name)
                log = guard.read_log(run, "sql-review", 0)
                before = log.read_text(encoding="utf-8")
                if kind == "its run.json is gone":
                    (run / guard.RUN_FILE).unlink()
                elif kind == "others may write it":
                    run.chmod(0o777)
                else:
                    real = run.with_name(f"{run.name}-real")
                    run.rename(real)
                    run.symlink_to(real, target_is_directory=True)
                    log = guard.read_log(real, "sql-review", 0)
                self.assertEqual(0, guard.stop(json.dumps({"agent_id": OTHER_AGENT}), None))
                self.assertEqual(before, log.read_text(encoding="utf-8"), "no end is marked")
                (self.claims / guard.RETIRED_FOLDER / claim.name).unlink()

    def test_no_guard_prunes_while_another_does_so_a_claim_made_meanwhile_is_never_removed(self) -> None:
        # Guard A judges agent X's claim one to prune. Just before A removes or retires it, guard B prunes it and X's
        # next read would claim anew at the same path. A holds the prune's lock, so B leaves the prune to A and claims,
        # and X's read is judged against the claim still there; without the lock, A would remove the claim X's read was
        # just let through on, and X's next read would be a first read again. Once A has pruned it, X's next read is
        # denied, its claim retired, whether its run is gone or its claim does not parse.
        for kind in STALE_CLAIMS:
            with self.subTest(kind=kind):
                stale, denied = self.stale_claim(kind)
                reads: dict[str, str | None] = {}

                def race(path: Path, *, stale: Path = stale, reads: dict[str, str | None] = reads) -> None:
                    if path == stale and not reads:
                        # Marked first, so a prune B or X makes, had it no lock to wait on, prunes for real.
                        reads["started"] = None
                        reads["B"] = self.decide("Read", agent=THIRD_AGENT, file_path=self.prompt("sql-review"))
                        reads["X"] = self.decide("Read", agent=OTHER_AGENT, file_path=self.prompt("sql-review"))

                def unlink_after_the_race(path: Path, missing_ok: bool = False) -> None:
                    race(path)
                    REAL_UNLINK(path, missing_ok=missing_ok)

                def replace_after_the_race(path: Path, target: Path) -> Path:
                    race(path)
                    return REAL_REPLACE(path, target)

                with (
                    mock.patch.object(Path, "unlink", unlink_after_the_race),
                    mock.patch.object(Path, "replace", replace_after_the_race),
                    mock.patch.object(json_reader, "read_file", gone_runs_unread()),
                ):
                    self.claim()
                self.assertEqual(
                    {"started": None, "B": None, "X": denied}, reads, "X's read is judged against the claim A holds"
                )
                self.assertFalse(stale.exists(), "A prunes the claim it judged")
                self.unclaim("sql-review", THIRD_AGENT)  # one attempt is one reviewer's
                self.assertEqual(
                    RETIRED_CLAIM, self.decide("Read", agent=OTHER_AGENT, file_path=self.prompt("sql-review"))
                )
                self.assertFalse(stale.exists(), "a retired agent claims nothing")
                self.assertFalse(guard.claimed(self.run_directory, "sql-review", 0))
                (self.claims / guard.RETIRED_FOLDER / stale.name).unlink()

    @unittest.skipIf(
        sys.platform == "win32",
        "Windows refuses to remove a file a handle without delete sharing holds open, as the prune holds the claim it "
        "judges until it compares it, so no claim can be removed and remade there meanwhile",
    )
    def test_a_prune_removes_only_the_file_it_judged_so_a_claim_remade_after_the_judgment_is_kept(self) -> None:
        # Holds on Linux and macOS. Where no lock holds, as beside an older guard, which prunes unlocked: between A's
        # judgment of X's claim and its removal, the older guard removes the claim and X's next read claims anew at
        # the same path. A compares the file it judged with the one at the path, and keeps the newer claim.
        for kind in STALE_CLAIMS:
            with self.subTest(kind=kind):
                stale, _denied = self.stale_claim(kind)
                raced: list[str | None] = []

                def lstat_after_the_race(
                    path: Path, *, stale: Path = stale, raced: list[str | None] = raced
                ) -> os.stat_result:
                    if path == stale and not raced:
                        raced.append("racing")
                        stale.unlink()
                        raced[0] = self.decide("Read", agent=OTHER_AGENT, file_path=self.prompt("sql-review"))
                    return REAL_LSTAT(path)

                with mock.patch.object(Path, "lstat", lstat_after_the_race):
                    self.claim()
                self.assertEqual([None], raced, "X's read claims anew")
                self.assertEqual(
                    {
                        "run": str(self.run_directory),
                        "role": "sql-review",
                        "attempt": 0,
                    },
                    json.loads(stale.read_text(encoding="utf-8")),
                    "the claim X's read was let through on holds",
                )
                self.assertIsNone(self.decide("Write", agent=OTHER_AGENT, file_path=self.result("sql-review")))

    def test_a_prune_another_guard_holds_the_lock_of_is_left_to_it_and_the_claim_is_made(self) -> None:
        stale, _denied = self.stale_claim("of a run that is gone")
        lock = self.claims / guard.PRUNE_LOCK
        descriptor = file_lock.take(lock)
        self.assertIsNotNone(descriptor)
        try:
            self.claim()
            self.assertTrue(stale.exists(), "the lock's holder prunes, not this guard")
        finally:
            file_lock.release(descriptor or 0, lock)
        self.claim("sql-review", agent=THIRD_AGENT)
        self.assertFalse(stale.exists())
        self.assertEqual([], kept_out(path for path in [lock] if path.exists()), "a prune leaves no lock behind")

    def test_a_lock_that_cannot_be_opened_or_is_refused_for_a_while_leaves_the_prune_to_a_later_claim(self) -> None:
        for name, failure in (
            ("cannot be opened", PermissionError(errno.EACCES, "Permission denied")),
            ("refused for a while", file_lock.FileLockError(errno.ENOLCK, "No locks available")),
        ):
            with self.subTest(name=name):
                stale, _denied = self.stale_claim("of a run that is gone")
                with mock.patch.object(file_lock, "take", side_effect=failure):
                    self.claim()
                self.assertTrue(stale.exists(), "the prune is left, and the claim is made")
                self.claim("sql-review", agent=THIRD_AGENT)
                self.assertFalse(stale.exists())

    @unittest.skipIf(sys.platform == "win32", "Windows has no FIFO, socket file, or device a folder can hold as one")
    def test_anything_but_a_regular_file_at_the_prune_lock_is_kept_and_leaves_the_prune(self) -> None:
        # macOS refused a FIFO's lock as a file system with no lock, so the guard deleted the FIFO and pruned unlocked.
        made: dict[str, Callable[[Path], object]] = {
            "a FIFO": os.mkfifo,  # type: ignore[attr-defined, unused-ignore]  # POSIX only: the test skips Windows
            "a socket": make_socket,
            "a link to a device": lambda path: path.symlink_to(os.devnull),
        }
        for kind, make in made.items():
            with self.subTest(kind):
                stale, _denied = self.stale_claim("of a run that is gone")
                lock = self.claims / guard.PRUNE_LOCK
                make(lock)
                with writers_opened(lock):
                    self.claim()
                self.assertFalse(stat.S_ISREG(lock.lstat().st_mode))
                self.assertTrue(stale.exists(), "the prune is left, and the claim is made")

    def test_a_file_system_with_no_lock_at_all_prunes_unlocked_and_keeps_no_lock_file(self) -> None:
        stale, _denied = self.stale_claim("of a run that is gone")
        unsupported = file_lock.FileLockError(errno.ENOTSUP, "Operation not supported")
        with mock.patch.object(file_lock, "try_lock", side_effect=unsupported):
            self.claim()
        self.assertFalse(stale.exists())
        self.assertEqual(
            [f"{AGENT}.json", guard.RETIRED_FOLDER], sorted(path.name for path in kept_out(self.claims.iterdir()))
        )

    def test_a_copy_a_killed_create_left_is_pruned_once_old_and_a_younger_one_and_its_claim_are_kept(self) -> None:
        # Holds on every platform CI runs, each of which keeps its temporary directory on a file system with hard
        # links. A create killed before it removed its copy's own name leaves `.<agent>.json.<random>.tmp` beside the
        # claims: once linked into place, the copy and the claim are one file, and before that, the copy alone.
        self.claims.mkdir()
        claim = self.claims / f"{OTHER_AGENT}.json"
        claim.write_text(
            json.dumps(
                {
                    "run": str(self.other_run),
                    "role": "csharp-review",
                    "attempt": 0,
                }
            ),
            encoding="utf-8",
        )
        linked = self.claims / f".{OTHER_AGENT}.json.k1l7ed.tmp"
        os.link(claim, linked)
        unlinked = self.claims / f".{THIRD_AGENT}.json.p4r7ly.tmp"
        young = self.claims / f".{THIRD_AGENT}.json.y0un9x.tmp"
        for copy in (unlinked, young):
            copy.write_bytes(b'{"run": ')
        for copy in (linked, unlinked):
            age_by(copy, LEFTOVER_COPY_AGE)
        age_by(young, LEFTOVER_COPY_AGE - 60)
        opened: list[Path] = []
        real_open = Path.open

        def recording_open(path: Path, *args: Any, **kwargs: Any) -> Any:
            opened.append(path)
            return real_open(path, *args, **kwargs)

        # Windows refuses to remove a name of a file a handle without delete sharing holds open, so a prune that
        # opened a copy a create is still using would keep that create from removing its copy's name.
        with mock.patch.object(Path, "open", recording_open):
            self.claim()
        self.assertNotIn(young, opened, "a copy younger than LEFTOVER_COPY_AGE is never opened")
        self.assertIn(unlinked, opened, "an old copy is judged open")
        self.assertEqual(
            sorted([f"{AGENT}.json", claim.name, young.name]),
            sorted(path.name for path in kept_out(self.claims.iterdir())),
        )
        self.assertEqual(
            {
                "run": str(self.other_run),
                "role": "csharp-review",
                "attempt": 0,
            },
            json.loads(claim.read_text(encoding="utf-8")),
        )

    def test_a_copy_gone_before_its_age_is_read_is_kept_and_the_claim_is_made(self) -> None:
        # Holds on every platform: a create removes its copy's name right after linking it into place, so a copy the
        # prune listed is often gone by the time its age is read. It is kept unjudged, never opened, and the read
        # claims as if it were not there.
        self.claims.mkdir()
        vanished = self.claims / f".{OTHER_AGENT}.json.g0n3xx.tmp"
        vanished.write_bytes(b'{"run": ')
        age_by(vanished, LEFTOVER_COPY_AGE)

        def gone(path: Path) -> os.stat_result:
            if path == vanished:
                raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(path))
            return REAL_LSTAT(path)

        with mock.patch.object(Path, "lstat", gone):
            self.claim()
        self.assertTrue(vanished.exists(), "a copy whose age cannot be read is kept")
        self.assertEqual(
            {
                "run": str(self.run_directory),
                "role": "csharp-review",
                "attempt": 0,
            },
            json.loads((self.claims / f"{AGENT}.json").read_text(encoding="utf-8")),
        )

    def test_a_claims_folder_whose_file_system_refuses_hard_links_denies_naming_the_cause_and_the_remedy(self) -> None:
        # Holds on every platform: os.link refuses as a file system without hard links does on each of them.
        target = self.claims / f"{AGENT}.json"

        def refusing(code: int) -> Any:
            def link(source: Any, destination: Any, *args: Any, **kwargs: Any) -> None:
                raise OSError(code, os.strerror(code), str(source), None, str(destination))

            return link

        for code in sorted(atomic_file.NO_HARD_LINK_ERRNOS):
            with self.subTest(errno=errno.errorcode[code]):
                with mock.patch.object(os, "link", refusing(code)):
                    reason = self.decide("Read", file_path=self.prompt())
                self.assertEqual(
                    "Code-review reviewer boundary: this reviewer's claim could not be made: "
                    f"[Errno {code}] the file system refused to link the finished copy into place: "
                    f"{os.strerror(code)}: {str(target)!r}; the reviewer guard makes each claim whole through a hard "
                    f"link, which the file system holding {self.root} refuses; give the guard a runtime or temporary "
                    "directory on a file system with hard links, such as a local disk's.",
                    reason,
                )
                self.assert_no_claim("no claim and no copy is left")
                self.assertFalse(guard.claimed(self.run_directory, "csharp-review", 0))

        # The same errno raised naming another path than the claim, such as the claims folder, is no refusal of the
        # claim's link, so it names its error alone.
        def elsewhere(*args: Any, **kwargs: Any) -> None:
            raise OSError(errno.EXDEV, os.strerror(errno.EXDEV), str(self.claims))

        with mock.patch.object(atomic_file, "create_bytes", elsewhere):
            self.assertEqual(
                "Code-review reviewer boundary: this reviewer's claim could not be made: "
                f"[Errno {errno.EXDEV}] {os.strerror(errno.EXDEV)}: {str(self.claims)!r}.",
                self.decide("Read", file_path=self.prompt()),
            )
        self.assert_no_claim()
        # Any other refusal of the link names its error alone.
        with mock.patch.object(os, "link", refusing(errno.EACCES)):
            self.assertEqual(
                "Code-review reviewer boundary: this reviewer's claim could not be made: "
                f"[Errno {errno.EACCES}] the file system refused to link the finished copy into place: "
                f"{os.strerror(errno.EACCES)}: {str(target)!r}.",
                self.decide("Read", file_path=self.prompt()),
            )
        self.assert_no_claim()
        self.claim()


class ClaimsFolderTests(GuardFixture):
    """The claims folder is the user's alone before every claim is read or written: one another local account made
    first, as it can at the predictable name in Linux's shared /tmp, denies every call rather than holding a claim
    that account could remove or plant."""

    def assert_folder_denied(self, why: str, tool: str = "Read", agent: str = AGENT, **tool_input: str) -> None:
        reason = self.decide(tool, agent, **(tool_input or {"file_path": self.prompt()}))
        self.assertIsNotNone(reason)
        self.assertTrue(
            (reason or "").startswith(
                f"Code-review reviewer boundary: the reviewer claims folder is not yours alone: {why}"
            ),
            reason,
        )

    @unittest.skipIf(sys.platform == "win32", "Windows has no user ids; private_folder's WindowsTests cover it")
    def test_a_claims_folder_another_account_owns_denies_the_claim_and_every_later_call(self) -> None:
        self.claim()
        # The parent is this user's, which the parent check would judge another's under the id the test pretends.
        with (
            mock.patch.object(private_folder, "user_id", return_value=OTHER_USER),
            mock.patch.object(private_folder, "parent_refusal", return_value=None),
        ):
            self.assert_folder_denied(f"{self.claims} is owned by user id ")
            self.assert_folder_denied(f"{self.claims} is owned by user id ", "Write", file_path=self.result())
            self.assert_folder_denied(
                f"{self.claims} is owned by user id ", "Read", agent=OTHER_AGENT, file_path=self.prompt("sql-review")
            )
        self.assertEqual(
            [f"{AGENT}.json"], [path.name for path in kept_out(self.claims.iterdir())], "no claim was written"
        )

    @unittest.skipIf(sys.platform == "win32", "Windows mode bits say nothing about who may write a folder")
    def test_a_claims_folder_its_group_or_anyone_can_write_denies_the_claim_and_every_later_call(self) -> None:
        for mode in (0o770, 0o707, 0o777):
            with self.subTest(mode=oct(mode)):
                self.claims.mkdir(mode=0o700)
                self.claims.chmod(mode)
                self.assert_folder_denied(f"{self.claims} can be written by users other than its owner (mode {mode:o})")
                self.assertEqual([], list(self.claims.iterdir()), "no claim was written")
                self.claims.chmod(0o700)
                self.claim()
                self.claims.chmod(mode)
                source = str(self.run_directory / "source" / "app" / "Service.cs")
                self.assert_folder_denied(f"{self.claims} can be written by users other than", file_path=source)
                self.assert_folder_denied(
                    f"{self.claims} can be written by users other than", "Write", file_path=self.result()
                )
                self.assertEqual(mode, stat.S_IMODE(self.claims.stat().st_mode), "the folder was left as it is")
                self.claims.chmod(0o700)
                self.forget_claims()

    def test_a_claims_folder_that_is_a_link_denies_the_claim_and_nothing_is_written_through_it(self) -> None:
        target = self.root / "elsewhere"
        target.mkdir(mode=0o700)
        directory_link(self.claims, target)
        self.assert_folder_denied(f"{self.claims} is a link or junction, not a folder of this user's own")
        self.assertEqual([], list(target.iterdir()), "no claim was written through the link")
        # A claim already behind the link, as another account would plant one, binds nobody.
        (target / f"{AGENT}.json").write_text(
            json.dumps(
                {
                    "run": str(self.run_directory),
                    "role": "csharp-review",
                    "attempt": 0,
                }
            ),
            encoding="utf-8",
        )
        self.assert_folder_denied(f"{self.claims} is a link or junction", "Write", file_path=self.result())

    def test_a_claims_folder_that_cannot_be_made_denies_naming_why(self) -> None:
        claims = self.root / "missing" / "claims"
        with mock.patch.object(guard, "CLAIMS", claims):
            reason = self.decide("Read", file_path=self.prompt())
        self.assertTrue(
            (reason or "").startswith(
                f"Code-review reviewer boundary: the reviewer claims folder {claims} cannot be used: "
            ),
            reason,
        )
        self.assertFalse(claims.parent.exists(), "nothing was made above the claims folder")

    def test_a_missing_claims_folder_is_made_owner_only(self) -> None:
        self.claim()
        self.assertTrue((self.claims / f"{AGENT}.json").is_file())
        if sys.platform != "win32":
            self.assertEqual(0o700, stat.S_IMODE(self.claims.stat().st_mode))


class FieldKindTests(GuardFixture):
    """A hook event, run, or claim field of the wrong kind denies the call with the guidance its own check gives."""

    def write_claim(self, claim: Any) -> None:
        self.claims.mkdir(exist_ok=True)
        (self.claims / f"{AGENT}.json").write_text(json.dumps(claim), encoding="utf-8")

    def test_hook_event_fields_of_the_wrong_kind_deny_with_their_guidance(self) -> None:
        tool_input = "Code-review reviewer boundary: the tool input could not be read."
        agent = (
            "Code-review reviewer boundary: the hook event carries no agent ID, so the guard cannot tell which "
            "reviewer is calling."
        )
        path = "Code-review reviewer boundary: give an absolute path inside the review run."
        base: dict[str, Any] = {"tool_name": "Read", "cwd": str(self.outside_cwd), "agent_id": AGENT}
        cases: list[tuple[dict[str, Any], str]] = [
            ({**base, "tool_input": "file_path"}, tool_input),
            ({**base, "tool_input": [self.prompt()]}, tool_input),
            ({**base, "tool_input": None}, tool_input),
            ({**base, "tool_input": {"file_path": self.prompt()}, "agent_id": 7}, agent),
            ({**base, "tool_input": {"file_path": self.prompt()}, "agent_id": [AGENT]}, agent),
            ({**base, "tool_input": {"file_path": self.prompt()}, "agent_id": {"id": AGENT}}, agent),
            ({**base, "tool_input": {"file_path": self.prompt()}, "agent_id": True}, agent),
            ({**base, "tool_input": {"file_path": 3}}, path),
            ({**base, "tool_input": {"file_path": None}}, path),
            ({**base, "tool_input": {"file_path": [self.prompt()]}}, path),
            ({**base, "tool_input": {"file_path": ""}}, path),
        ]
        for event, reason in cases:
            with self.subTest(event=event):
                self.assertEqual(reason, guard.decide(event))
        self.assert_no_claim("a denied call claims nothing")

    def test_tool_input_fields_of_the_wrong_kind_deny_a_claimed_reviewer(self) -> None:
        self.claim()
        glob = "Code-review reviewer boundary: Glob patterns must be relative to the run folder path, without '..'."
        command = (
            "Code-review reviewer boundary: run no command except the self-check and source commands the prompt "
            "gives, exactly as written."
        )
        path = "Code-review reviewer boundary: give an absolute path inside the review run."
        source = str(self.run_directory / "source")
        cases: list[tuple[str, dict[str, Any], str]] = [
            ("Glob", {"pattern": 5, "path": source}, glob),
            ("Glob", {"pattern": ["*.cs"], "path": source}, glob),
            ("Grep", {"pattern": "x", "path": 5}, path),
            ("Bash", {"command": 5}, command),
            ("Bash", {"command": None}, command),
            ("Bash", {"command": [review_run.self_check_command(self.run_directory, "csharp-review")]}, command),
            ("Write", {"file_path": {"path": self.result()}}, path),
        ]
        for tool, tool_input, reason in cases:
            with self.subTest(tool=tool, input=tool_input):
                self.assertEqual(reason, self.decide(tool, **tool_input))

    def test_run_fields_of_the_wrong_kind_deny_with_the_unreadable_run(self) -> None:
        # The denial names the field the run holds of the wrong kind.
        reason = f"Code-review reviewer boundary: the review run {self.run_directory} could not be read: "
        role = {
            "id": "csharp-review",
            "prompt_file": self.prompt(),
            "result_file": self.result(),
        }
        runs: list[tuple[Any, str]] = [
            ([], "run"),
            ({}, "run.schema_version"),
            ({"roles": {}}, "run.roles"),
            ({"roles": "csharp-review"}, "run.roles"),
            ({"roles": ["csharp-review"]}, "run.roles[0]"),
            ({"roles": [{**role, "id": 5}]}, "run.roles[0].id"),
            ({"roles": [{**role, "prompt_file": None}]}, "run.roles[0].prompt_file"),
            ({"roles": [{**role, "prompt_file": ""}]}, "run.roles[0].prompt_file"),
            (
                {"roles": [{key: value for key, value in role.items() if key != "result_file"}]},
                "run.roles[0].result_file",
            ),
            ({"roles": [{**role, "self_check": None}]}, "run.roles[0].self_check"),
            ({"roles": [{**role, "self_check": ""}]}, "run.roles[0].self_check"),
            # The paths a role withheld a pull-request text may read: a list that holds none, or that is no list of
            # paths, would otherwise read as no limit at all.
            ({"roles": [{**role, "reads": None}]}, "run.roles[0].reads"),
            ({"roles": [{**role, "reads": []}]}, "run.roles[0].reads"),
            ({"roles": [{**role, "reads": str(self.run_directory / "source")}]}, "run.roles[0].reads"),
            ({"roles": [{**role, "reads": [5]}]}, "run.roles[0].reads[0]"),
            ({"roles": [{**role, "reads": [""]}]}, "run.roles[0].reads[0]"),
            # The files of each retry, whose count says which results of a role the guard keeps from the others.
            ({"roles": [{**role, "retries": None}]}, "run.roles[0].retries"),
            ({"roles": [{**role, "retries": "x"}]}, "run.roles[0].retries"),
            ({"roles": [{**role, "retries": [5]}]}, "run.roles[0].retries[0]"),
            ({"roles": [role]}, "run.attempts"),
        ]
        # Each object holds this release's schema version, so the field it names is the one judged; the version
        # itself is one more field of a kind.
        versioned = [({"schema_version": 3, **run} if isinstance(run, dict) and run else run, at) for run, at in runs]
        versioned += [
            ({"roles": [role]}, "run.schema_version"),
            ({"schema_version": None, "roles": [role]}, "run.schema_version"),
            ({"schema_version": "2"}, "run.schema_version"),
        ]
        for run, field in versioned:
            with self.subTest(run=run):
                (self.run_directory / "run.json").write_text(json.dumps(run), encoding="utf-8")
                denial = self.decide("Read", file_path=self.prompt()) or ""
                self.assertTrue(denial.startswith(f"{reason}{field} must be "), denial)
        self.assert_no_claim("a denied first read claims nothing")

    def test_claim_fields_of_the_wrong_kind_deny_with_the_unreadable_claim(self) -> None:
        reason = UNREADABLE_CLAIM
        run = str(self.run_directory)
        claims: list[Any] = [
            [],
            "claim",
            {"run": 5, "role": "csharp-review"},
            {"run": [run], "role": "csharp-review"},
            {"run": run, "role": None},
            {"run": run},
        ]
        for claim in claims:
            with self.subTest(claim=claim):
                self.write_claim(claim)
                self.assertEqual(reason, self.decide("Write", file_path=self.result()))
                self.assertEqual(reason, self.decide("Read", file_path=self.prompt()))

    def test_a_tool_name_of_the_wrong_kind_denies_through_the_fail_closed_path(self) -> None:
        reason = "Code-review reviewer boundary: the guard could not evaluate this call (DeniedField)."
        for tool, found in ((7, "integer 7"), (["Read"], "an array"), (None, "null"), ({}, "an object")):
            event = {"tool_name": tool, "tool_input": {"file_path": self.prompt()}, "agent_id": AGENT}
            with self.subTest(tool=tool):
                with self.assertRaises(guard.Denied) as caught:
                    guard.decide(event)
                self.assertIs(guard.DeniedField, type(caught.exception))
                self.assertEqual(f"hook event.tool_name must be a string, found {found}", str(caught.exception))
                stdout = io.StringIO()
                with contextlib.redirect_stdout(stdout):
                    self.assertEqual(0, guard.main(json.dumps(event)))
                decision = json.loads(stdout.getvalue())["hookSpecificOutput"]
                self.assertEqual(
                    ("deny", reason), (decision["permissionDecision"], decision["permissionDecisionReason"])
                )
        self.assert_no_claim()


# A fresh interpreter's import of the named modules, with skill_roots.plugin_name made to raise as it does for a plugin
# manifest that cannot be read when the second argument is `broken`; it prints which watched modules the import loaded.
IMPORT_PROBE = """
import sys
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[2])
import skill_roots

def unreadable():
    raise ValueError("plugin.json names no plugin")

if sys.argv[3] == "broken":
    skill_roots.plugin_name = unreadable
for name in sys.argv[4:]:
    __import__(name)
watched = {"subprocess", "review_io", "review_process", "process_identity", "bounded_process", "job_tree"}
print(sorted(watched & set(sys.modules)))
"""


def import_probe(manifest: str, *modules: str) -> subprocess.CompletedProcess[str]:
    """Import `modules` in a fresh interpreter, as IMPORT_PROBE does."""
    skill_core = SCRIPT_DIRECTORY.parents[1] / "ejryan89-skill-core" / "scripts"
    return subprocess.run(
        [sys.executable, "-I", "-B", "-c", IMPORT_PROBE, str(SCRIPT_DIRECTORY), str(skill_core), manifest, *modules],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


class GuardImportTests(unittest.TestCase):
    """What importing the reviewer guard costs every hook call, and what it never does at import."""

    def test_importing_the_guard_loads_no_code_that_starts_a_process(self) -> None:
        # The guard runs on every Read, Grep, Glob, and Bash call of a reviewer, and needs none of it.
        done = import_probe("readable", "review_guard")
        self.assertEqual((0, "[]", ""), (done.returncode, done.stdout.strip(), done.stderr))

    def test_a_plugin_manifest_that_cannot_be_read_fails_no_import(self) -> None:
        # The lookup is made by the call that needs it, inside the entry point's run_main, never at import.
        done = import_probe("broken", "review_guard", "review_dispatch", "review_pipeline")
        self.assertEqual((0, ""), (done.returncode, done.stderr))


class PluginScopeTests(GuardFixture):
    """As a plugin's hook, the guard sees every session's calls and holds only the plugin's reviewer."""

    def test_a_plugin_that_cannot_be_told_denies_a_reviewer_s_call_with_its_reason(self) -> None:
        event = {"tool_name": "Read", "tool_input": {"file_path": self.prompt()}, "agent_id": AGENT}
        unreadable = ValueError("/plugin/.claude-plugin/plugin.json names no plugin")
        stdout = io.StringIO()
        with mock.patch.object(guard, "plugin_name", side_effect=unreadable), contextlib.redirect_stdout(stdout):
            self.assertEqual(0, guard.main(json.dumps(event)))
        decision = json.loads(stdout.getvalue())["hookSpecificOutput"]
        self.assertEqual(
            (
                "deny",
                "Code-review reviewer boundary: the guard cannot tell which plugin it runs from: "
                "/plugin/.claude-plugin/plugin.json names no plugin.",
            ),
            (decision["permissionDecision"], decision["permissionDecisionReason"]),
        )
        self.assertIsNone(guard.decide({"tool_name": "Task", "tool_input": {}}), "a tool the guard leaves alone")
        self.assert_no_claim()

    def test_a_plugin_that_cannot_be_told_counts_and_marks_nothing(self) -> None:
        # The claim is made first, so a count or a mark the manifest's failure did not stop would land in its log: a
        # diff read counted, or the attempt marked ended, for a reviewer the guard cannot tell is the plugin's.
        diff = self.run_directory / "work" / "csharp-review.diff"
        diff.write_text("".join(f"+ {number} | line\n" for number in range(1, 41)), encoding="utf-8")
        self.claim()
        log = guard.read_log(self.run_directory, "csharp-review", 0)
        claimed = log.read_text("utf-8")
        unreadable = ValueError("/plugin/.claude-plugin/plugin.json names no plugin")
        read = json.dumps(read_event(diff, 1, 10, 41))
        with mock.patch.object(guard, "plugin_name", side_effect=unreadable):
            self.assertEqual(0, guard.post(read))
            self.assertEqual(0, guard.stop(json.dumps({"agent_id": AGENT})))
        self.assertEqual(claimed, log.read_text("utf-8"), "no diff entry and no ended entry")
        # With the manifest read, the same calls count the read and mark the attempt, so the calls above reached both.
        self.assertEqual(0, guard.post(read))
        self.assertEqual(0, guard.stop(json.dumps({"agent_id": AGENT})))
        self.assertEqual(
            [{"diff": [1, 10, 41]}, guard.ENDED_ENTRY],
            [json.loads(line) for line in log.read_text("utf-8").splitlines()][-2:],
        )

    def plugin_decide(self, tool: str, agent: str | None, agent_type: str | None, **tool_input: object) -> str | None:
        event: dict[str, Any] = {"tool_name": tool, "tool_input": tool_input, "cwd": str(self.outside_cwd)}
        if agent is not None:
            event["agent_id"] = agent
        if agent_type is not None:
            event["agent_type"] = agent_type
        return guard.decide(event, "a-suite")

    def test_the_checkout_runs_the_deployed_agents_hook_and_names_the_bare_agent(self) -> None:
        self.assertIsNone(skill_roots.plugin_name())
        self.assertEqual("code-review-reviewer", guard.reviewer_agent_type(None))
        self.assertEqual("a-suite:code-review-reviewer", guard.reviewer_agent_type("a-suite"))

    def test_the_main_session_and_other_agents_pass_wherever_they_read(self) -> None:
        outside = str(self.checkout / "app" / "x.cs")
        for agent, agent_type in ((None, None), ("", None), (AGENT, "Explore"), (AGENT, "code-review-reviewer")):
            with self.subTest(agent=agent, agent_type=agent_type):
                self.assertIsNone(self.plugin_decide("Read", agent, agent_type, file_path=outside))
                self.assertIsNone(self.plugin_decide("Bash", agent, agent_type, command="git status"))
        self.assert_no_claim()

    def test_a_subagent_call_without_its_type_is_denied(self) -> None:
        for agent_type in (None, "", 3):
            with self.subTest(agent_type=agent_type):
                event: dict[str, Any] = {"tool_name": "Read", "tool_input": {"file_path": self.prompt()}}
                event["agent_id"] = AGENT
                if agent_type is not None:
                    event["agent_type"] = agent_type
                self.assert_denied(guard.decide(event, "a-suite"), "names a subagent but not its type")

    def test_the_plugins_reviewer_is_held_as_the_deployed_one_is(self) -> None:
        reviewer = "a-suite:code-review-reviewer"
        outside = str(self.checkout / "app" / "x.cs")
        self.assert_denied(self.plugin_decide("Bash", AGENT, reviewer, command="git status"), "read the prompt file")
        self.assertIsNone(self.plugin_decide("Read", AGENT, reviewer, file_path=self.prompt()))
        self.assert_denied(self.plugin_decide("Read", AGENT, reviewer, file_path=outside), "may only look inside")
        self.assertIsNone(self.plugin_decide("Write", AGENT, reviewer, file_path=self.result()))


class HookTests(GuardFixture):
    def hook(self, stdin: str | bytes, **environment: str) -> subprocess.CompletedProcess[Any]:
        # The hook process finds its runs under the system temporary directory, and its claims in the runtime
        # directory, here both this test's own unless the test names another.
        temporary = str(self.root)
        variables = dict.fromkeys(("TMPDIR", "TEMP", "TMP", "XDG_RUNTIME_DIR"), temporary)
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT_DIRECTORY / "review_guard.py")],
            input=stdin.encode("utf-8") if isinstance(stdin, str) else stdin,
            capture_output=True,
            env={**os.environ, **variables, **environment},
            check=False,
        )

    def test_other_tools_pass_and_unreadable_events_are_denied(self) -> None:
        self.assertIsNone(guard.decide({"tool_name": "SubagentHandback", "tool_input": {}}))
        self.assertIsNotNone(guard.decide({"tool_name": "Read", "tool_input": "not an object", "agent_id": AGENT}))
        self.assertIsNotNone(guard.decide({"tool_name": "Read", "tool_input": {"file_path": 3}, "agent_id": AGENT}))

    def test_the_hook_prints_a_deny_decision_and_fails_closed(self) -> None:
        event = {
            "tool_name": "Read",
            "tool_input": {"file_path": self.prompt()},
            "cwd": str(self.outside_cwd),
            "agent_id": AGENT,
        }
        self.assertEqual("", self.hook(json.dumps(event), PYTHONIOENCODING="utf-8").stdout.decode(), "allowed")
        self.assertTrue((private_folder.location(CLAIMS_NAME, self.root) / f"{AGENT}.json").is_file())
        outside = {**event, "tool_input": {"file_path": str(self.checkout / "app" / "x.cs")}}
        decision = json.loads(self.hook(json.dumps(outside)).stdout)["hookSpecificOutput"]
        self.assertEqual(("PreToolUse", "deny"), (decision["hookEventName"], decision["permissionDecision"]))
        self.assertIn("may only look inside your own review run", decision["permissionDecisionReason"])
        self.assertEqual("deny", json.loads(self.hook("not json").stdout)["hookSpecificOutput"]["permissionDecision"])

    @unittest.skipIf(sys.platform == "win32", "Windows has no user ids, so its runtime directory is never read")
    def test_the_hook_keeps_claims_in_the_runtime_directory_where_one_is_set_and_else_the_temporary_one(self) -> None:
        event = json.dumps(
            {
                "tool_name": "Read",
                "tool_input": {"file_path": self.prompt()},
                "cwd": str(self.outside_cwd),
                "agent_id": AGENT,
            }
        )
        runtime = self.root / "runtime"
        runtime.mkdir(mode=0o700)
        self.assertEqual(b"", self.hook(event, XDG_RUNTIME_DIR=str(runtime)).stdout)
        self.assertTrue((private_folder.location(CLAIMS_NAME, runtime) / f"{AGENT}.json").is_file())
        self.assertFalse(private_folder.location(CLAIMS_NAME, self.root).exists())
        # A relative runtime directory is never resolved against the working directory: the temporary one serves.
        other = json.dumps(
            {**json.loads(event), "agent_id": OTHER_AGENT, "tool_input": {"file_path": self.prompt("sql-review")}}
        )
        self.assertEqual(b"", self.hook(other, XDG_RUNTIME_DIR="runtime").stdout)
        self.assertTrue((private_folder.location(CLAIMS_NAME, self.root) / f"{OTHER_AGENT}.json").is_file())

    def test_a_stream_that_is_not_utf8_is_denied_not_left_to_the_runner(self) -> None:
        # The runner's FAILED line and exit 1 would block the call through onFailure: block without the guard's reason.
        # 0x81 alone is not UTF-8, which the guard reads whatever the console's code page, here one that leaves it
        # undefined too.
        result = self.hook(b'{"tool_name": "Read", "x": "\x81"}', PYTHONIOENCODING="cp1252")
        self.assertEqual((0, b""), (result.returncode, result.stderr))
        decision = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(
            ("deny", "Code-review reviewer boundary: the guard could not evaluate this call (JSONDecodeError)."),
            (decision["permissionDecision"], decision["permissionDecisionReason"]),
        )

    def test_the_hook_judges_an_event_the_console_code_page_cannot_decode(self) -> None:
        # An event holding U+201D, which the Windows console's code page cannot decode, is judged as any other:
        # the reviewer writes its own result file, and a read outside its run is denied for where it leads.
        self.claim()
        agent_type = guard.reviewer_agent_type(skill_roots.plugin_name())
        result = {"file_path": self.result(), "content": '{"summary": "a \u201cquoted\u201d finding"}'}
        outside = {"file_path": str(self.checkout / "app" / "\u201cx\u201d.cs")}
        for tool, tool_input, denied in (("Write", result, None), ("Read", outside, "may only look inside")):
            with self.subTest(tool=tool):
                event = {"tool_name": tool, "tool_input": tool_input, "cwd": str(self.outside_cwd), "agent_id": AGENT}
                stdout = io.StringIO()
                with (
                    mock.patch.object(sys, "stdin", console_stdin({**event, "agent_type": agent_type})),
                    contextlib.redirect_stdout(stdout),
                ):
                    self.assertEqual(0, guard.hook())
                if denied is None:
                    self.assertEqual("", stdout.getvalue(), "allowed")
                else:
                    decision = json.loads(stdout.getvalue())["hookSpecificOutput"]
                    self.assertEqual("deny", decision["permissionDecision"])
                    self.assertIn(denied, decision["permissionDecisionReason"])

    def test_an_event_holding_a_lone_surrogate_is_denied_wherever_its_path_leads(self) -> None:
        # A `\udc80` escape is a lone surrogate, which Claude Code's runtime opens as U+FFFD, so the path the guard
        # would judge is not the one opened: the event is refused, and the call denied even inside the snapshot.
        self.claim()
        for path in (self.run_directory / "source" / "app" / "x\udc80.cs", self.checkout / "app" / "x\udc80.cs"):
            with self.subTest(path=path):
                event = {"tool_name": "Read", "tool_input": {"file_path": str(path)}, "agent_id": AGENT}
                stdout = io.StringIO()
                with contextlib.redirect_stdout(stdout):
                    self.assertEqual(0, guard.main(json.dumps(event)))
                decision = json.loads(stdout.getvalue())["hookSpecificOutput"]
                self.assertEqual(
                    ("deny", "Code-review reviewer boundary: the guard could not evaluate this call (JsonRefused)."),
                    (decision["permissionDecision"], decision["permissionDecisionReason"]),
                )

    def test_ctrl_c_while_the_guard_decides_denies_the_call(self) -> None:
        event = {"tool_name": "Read", "tool_input": {"file_path": self.prompt()}, "agent_id": AGENT}
        stdout = io.StringIO()
        with mock.patch.object(guard, "decide", side_effect=KeyboardInterrupt), contextlib.redirect_stdout(stdout):
            self.assertEqual(0, guard.main(json.dumps(event)))
        decision = json.loads(stdout.getvalue())["hookSpecificOutput"]
        self.assertEqual(
            ("deny", "Code-review reviewer boundary: the guard could not evaluate this call (KeyboardInterrupt)."),
            (decision["permissionDecision"], decision["permissionDecisionReason"]),
        )

    def test_a_deny_reason_json_cannot_carry_still_denies_the_call_with_the_fixed_reason(self) -> None:
        # A path resolved through a link can name a file whose bytes are not UTF-8, which Python holds as a lone
        # surrogate; json_writer refuses one, and the guard must still print a denial rather than end in FAILED.
        event = {"tool_name": "Read", "tool_input": {"file_path": self.prompt()}, "agent_id": AGENT}
        stdout = io.StringIO()
        reason = "Code-review reviewer boundary: /outside/x\udcff is outside it."
        with mock.patch.object(guard, "decide", return_value=reason), contextlib.redirect_stdout(stdout):
            self.assertEqual(0, guard.main(json.dumps(event)))
        self.assertEqual(
            '{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", '
            '"permissionDecisionReason": "Code-review reviewer boundary: the guard denied this call for a reason that '
            'holds what JSON cannot carry, such as a path whose name is not valid Unicode."}}\n',
            stdout.getvalue(),
        )

    def test_a_decision_survives_a_console_that_cannot_encode_it(self) -> None:
        # A Windows pipe defaults to a legacy code page, and a deny reason names the path the reviewer asked for.
        outside = self.root / "repo → ✓" / "x.cs"
        event = {"tool_name": "Read", "tool_input": {"file_path": str(outside)}, "cwd": str(self.outside_cwd)}
        event["agent_id"] = AGENT
        result = self.hook(json.dumps(event).encode("utf-8"), PYTHONIOENCODING="cp1252")
        self.assertEqual(0, result.returncode, result.stderr.decode("utf-8", "replace"))
        decision = json.loads(result.stdout.decode("utf-8"))["hookSpecificOutput"]
        self.assertEqual("deny", decision["permissionDecision"])
        self.assertIn(f"{outside}", decision["permissionDecisionReason"])


class EvidenceAbsentTests(GuardFixture):
    """Each call whose evidence never existed, no hook event, no tool input, or no run.json beside the prompt, is
    denied, never allowed for want of a reason to deny it."""

    def test_an_empty_hook_event_is_denied(self) -> None:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(0, guard.main(""))
        self.assertEqual("deny", json.loads(stdout.getvalue())["hookSpecificOutput"]["permissionDecision"])
        # JSON that is no object is an event the guard cannot read, and the denial says so.
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(0, guard.main("[]"))
        decision = json.loads(stdout.getvalue())["hookSpecificOutput"]
        self.assertEqual(
            ("deny", "the hook event could not be read"),
            (decision["permissionDecision"], decision["permissionDecisionReason"]),
        )

    def test_a_hook_event_that_repeats_a_key_is_denied(self) -> None:
        # Which tool_input the call carries is ambiguous, so neither is judged as the one it runs.
        self.claim()
        inside = json.dumps({"file_path": self.prompt()})
        stream = f'{{"tool_name": "Read", "tool_input": {inside}, "tool_input": {inside}, "agent_id": "{AGENT}"}}'
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(0, guard.main(stream))
        decision = json.loads(stdout.getvalue())["hookSpecificOutput"]
        self.assertEqual(
            ("deny", "Code-review reviewer boundary: the guard could not evaluate this call (JsonRefused)."),
            (decision["permissionDecision"], decision["permissionDecisionReason"]),
        )

    def test_a_hook_event_with_no_tool_input_is_denied(self) -> None:
        self.claim()
        for tool in ("Read", "Write", "Bash"):
            with self.subTest(tool=tool):
                self.assertEqual(
                    "Code-review reviewer boundary: the tool input could not be read.",
                    guard.decide({"tool_name": tool, "agent_id": AGENT, "cwd": str(self.outside_cwd)}),
                )

    def test_a_prompt_in_a_run_with_no_run_json_claims_nothing(self) -> None:
        (self.run_directory / "run.json").unlink()
        self.assert_denied(self.decide("Read", file_path=self.prompt()), "is not a reviewer prompt")
        self.assert_no_claim("a denied read claims nothing")
        self.assert_denied(self.decide("Write", file_path=self.result()), "read the prompt file your task names first")


class AttemptMarkTests(GuardFixture):
    """A claim made through the agent's tracked command marks its attempt `stops`, the reviewer's end marks it
    `ended`, so check can tell an attempt that never started, one still running, and one that ended; and one attempt
    is one reviewer's, so a second claim of an attempt already logged is refused."""

    STOPS: ClassVar[dict[str, bool]] = {"stops": True}
    ENDED: ClassVar[dict[str, bool]] = {"ended": True}
    # The denial of a tracked claim whose read log cannot be made, up to the reason it names.
    UNLOGGED = (
        "Code-review reviewer boundary: this reviewer's claim could not be made, since its attempt's read log could "
        "not be made: "
    )

    def tracked_claim(self, role: str = "csharp-review", agent: str = AGENT, run: Path | None = None) -> None:
        """The reviewer's first Read of its prompt, judged by the PreToolUse command that passes `stops`."""
        event = {
            "tool_name": "Read",
            "tool_input": {"file_path": self.prompt(role, run)},
            "cwd": str(self.outside_cwd),
            "agent_id": agent,
        }
        self.assertIsNone(guard.decide(event, stops=True))

    def stopped(self, agent: str | None = AGENT, plugin: str | None = None, **fields: object) -> str:
        """The SubagentStop hook run on this agent's end, returning what it printed; it must exit 0."""
        event: dict[str, object] = {"hook_event_name": "SubagentStop", **fields}
        if agent is not None:
            event["agent_id"] = agent
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(0, guard.stop(json.dumps(event), plugin))
        return stdout.getvalue()

    def entries(self, role: str = "csharp-review", attempt: int = 0, run: Path | None = None) -> list[object]:
        log = guard.read_log(run or self.run_directory, role, attempt)
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    def agent_code(self, event: str) -> str:
        """The Python code of the reviewer agent's own hook command for `event`, as its frontmatter declares it, its
        profile path pointed at this guard."""
        agent = (SCRIPT_DIRECTORY.parents[2] / "agents" / "code-review-reviewer.md").read_text(encoding="utf-8")
        start = agent.index(f"\n  {event}:\n")
        ends = [agent.find(mark, start + 1) for mark in ("\n  PreToolUse:", "\n  PostToolUse:", "\n  Stop:", "\n---")]
        block = agent[start : min(end for end in ends if end != -1)]
        folded = block[block.index("command: >-\n") + len("command: >-\n") : block.index("timeout:")]
        command = " ".join(line.strip() for line in folded.splitlines() if line.strip())
        code = command[command.index('-c "') + len('-c "') : command.rindex('"')]
        token = "{{" + "PYTHON}}"  # spelled apart, so the deployment's token check does not read this suite as using it
        self.assertEqual(command, f'{token} -I -B -c "{code}"')
        return code.replace(
            "~/.claude/skills/ejryan89-code-review-core/scripts/review_guard.py",
            (SCRIPT_DIRECTORY / "review_guard.py").as_posix(),
        )

    def test_the_agents_own_pre_tool_use_and_stop_commands_track_a_claim_then_mark_its_end(self) -> None:
        # The commands the reviewer agent declares, each in a process of its own as Claude Code starts a hook, both
        # finding the claims folder under the temporary directory: the PreToolUse command's `stops` argument tracks the
        # claim it makes, and the Stop command, which prints nothing and exits 0, marks that claim's end.
        temporary = {**os.environ, **dict.fromkeys(("TMPDIR", "TEMP", "TMP", "XDG_RUNTIME_DIR"), str(self.root))}
        claim = {"tool_name": "Read", "tool_input": {"file_path": self.prompt()}, "cwd": str(self.outside_cwd)}
        end = {"hook_event_name": "SubagentStop", "agent_type": "code-review-reviewer"}
        for event, hook, expected in (
            ("PreToolUse", claim, [self.STOPS]),
            ("Stop", end, [self.STOPS, self.ENDED]),
        ):
            with self.subTest(event=event):
                done = subprocess.run(
                    [sys.executable, "-I", "-B", "-c", self.agent_code(event)],
                    input=json.dumps({**hook, "agent_id": AGENT}).encode("utf-8"),
                    capture_output=True,
                    env=temporary,
                    check=False,
                )
                self.assertEqual((0, b"", b""), (done.returncode, done.stdout, done.stderr))
                self.assertEqual(expected, self.entries())

    def claim_event(self, agent: str = AGENT) -> dict[str, object]:
        return {
            "tool_name": "Read",
            "tool_input": {"file_path": self.prompt()},
            "cwd": str(self.outside_cwd),
            "agent_id": agent,
        }

    def test_an_interrupt_as_the_claim_is_written_removes_its_reservation_so_the_next_reviewer_claims(self) -> None:
        # The tracked log is reserved before the claim is written; a claim the interrupt left unmade must not keep it,
        # or every reviewer of the attempt would be refused it until the reviewer limit.
        create = atomic_file.create_bytes

        def interrupted(path: Path, data: bytes, **kwargs: Any) -> None:
            if path.parent == self.claims:
                raise KeyboardInterrupt
            create(path, data, **kwargs)

        with mock.patch.object(atomic_file, "create_bytes", interrupted), self.assertRaises(KeyboardInterrupt):
            guard.decide(self.claim_event(), stops=True)
        self.assert_no_claim("the interrupted claim is not made")
        self.assertFalse(guard.claimed(self.run_directory, "csharp-review", 0), "its reservation is removed")
        self.tracked_claim(agent=OTHER_AGENT)
        self.assertEqual([self.STOPS], self.entries())

    def test_an_interrupt_once_the_claim_is_in_place_keeps_its_log_so_the_attempt_stays_its_own(self) -> None:
        def linked(source: Path, target: Path) -> None:
            REAL_LINK(source, target)
            if Path(target).parent == self.claims:
                raise KeyboardInterrupt

        with mock.patch.object(os, "link", linked), self.assertRaises(KeyboardInterrupt):
            guard.decide(self.claim_event(), stops=True)
        self.assertTrue((self.claims / f"{AGENT}.json").is_file(), "the claim was made before the interrupt")
        self.assertEqual([self.STOPS], self.entries())
        self.assert_denied(guard.decide(self.claim_event(OTHER_AGENT), stops=True), "another reviewer")
        source = str(self.run_directory / "source" / "app" / "Service.cs")
        self.assertIsNone(self.decide("Read", file_path=self.prompt()))
        self.assertIsNone(self.decide("Read", file_path=source))

    def test_an_interrupt_before_the_claim_is_in_place_drops_the_log_whatever_else_holds_its_name(self) -> None:
        # The agent's claim of another role, which a parallel first read made, is no claim of this attempt.
        target = self.claims / f"{AGENT}.json"
        self.claims.mkdir(mode=0o700, parents=True, exist_ok=True)
        for name, content in (("another role", b'{"run": "elsewhere"}'), ("torn", b"{"), ("nothing", None)):
            with self.subTest(name):
                target.unlink(missing_ok=True)
                if content is not None:
                    target.write_bytes(content)
                create = atomic_file.create_bytes

                def interrupted(path: Path, data: bytes, create: Any = create, **kwargs: Any) -> None:
                    if path.parent == self.claims:
                        raise KeyboardInterrupt
                    create(path, data, **kwargs)

                with mock.patch.object(atomic_file, "create_bytes", interrupted), self.assertRaises(KeyboardInterrupt):
                    guard._claim(AGENT, Path(self.prompt()), stops=True)
                self.assertFalse(guard.claimed(self.run_directory, "csharp-review", 0))

    def test_an_interrupted_claim_that_cannot_be_read_back_keeps_its_log(self) -> None:
        # What stands at the claim's name may be this claim, so its attempt is never handed to another reviewer.
        create = atomic_file.create_bytes

        def interrupted(path: Path, data: bytes, **kwargs: Any) -> None:
            if path.parent == self.claims:
                path.mkdir()
                raise KeyboardInterrupt
            create(path, data, **kwargs)

        with mock.patch.object(atomic_file, "create_bytes", interrupted), self.assertRaises(KeyboardInterrupt):
            guard._claim(AGENT, Path(self.prompt()), stops=True)
        self.assertTrue(guard.claimed(self.run_directory, "csharp-review", 0))

    def test_a_log_made_whose_copy_was_left_is_removed_when_the_claim_then_fails(self) -> None:
        # The log's create put it in place but could not remove the copy it was written through; the log stands, so a
        # claim that then fails must remove it like any log it reserved.
        create = atomic_file.create_bytes

        def leaving_a_copy(path: Path, data: bytes, **kwargs: Any) -> None:
            if path.parent == self.claims:
                raise OSError(errno.EACCES, os.strerror(errno.EACCES), str(path))
            create(path, data, **kwargs)
            copy = path.with_name(f".{path.name}.copy")
            raise atomic_file.UnfinishedCopyError(
                target=path, copy=copy, failure=OSError("removal"), removal=OSError("held"), made=True
            )

        with mock.patch.object(atomic_file, "create_bytes", leaving_a_copy):
            self.assertIsNotNone(guard.decide(self.claim_event(), stops=True))
        self.assert_no_claim("the failed claim is not made")
        self.assertFalse(guard.claimed(self.run_directory, "csharp-review", 0), "the log it made is removed")
        self.tracked_claim(agent=OTHER_AGENT)
        self.assertEqual([self.STOPS], self.entries())

    def marker(self) -> Path:
        """The marker the guard reserves attempt 0 at csharp-review with before it reserves the tracked log empty;
        spelled here, since no other writer makes a file of its name."""
        log = guard.read_log(self.run_directory, "csharp-review", 0)
        return log.with_name(f"{log.name}.reserving")

    @contextlib.contextmanager
    def no_hard_links_for_the_log(self) -> Iterator[None]:
        """The run folder's file system refusing the hard link that puts attempt 0's tracked log in place whole."""
        log = guard.read_log(self.run_directory, "csharp-review", 0)
        link = os.link

        def refusing_the_log(source: Any, destination: Any, *args: Any, **kwargs: Any) -> None:
            if Path(destination) == log:
                raise OSError(errno.EXDEV, os.strerror(errno.EXDEV), str(source), None, str(destination))
            link(source, destination, *args, **kwargs)

        with mock.patch.object(os, "link", refusing_the_log):
            yield

    def test_a_run_folder_that_refuses_hard_links_still_tracks_the_claim(self) -> None:
        # A tracked log is created whole through a hard link, which the run's folder may refuse where the claims
        # folder, on another file system, does not; the attempt is then reserved by a marker, the log reserved empty
        # beside it and filled, so the claim is still made and still tracked, and the marker stays, as the log does.
        with self.no_hard_links_for_the_log():
            self.tracked_claim()
        self.assertEqual([self.STOPS], self.entries())
        self.assertTrue(self.marker().is_file())
        self.assertEqual(
            {"run": str(self.run_directory), "role": "csharp-review", "attempt": 0},
            json.loads((self.claims / f"{AGENT}.json").read_text(encoding="utf-8")),
        )

    def test_a_marker_already_there_refuses_a_second_claim_of_its_attempt(self) -> None:
        # The marker is the reservation where the log cannot be made whole, so a second reviewer, or one after a guard
        # killed between its marker and its log, claims nothing and reads nothing of the attempt.
        self.marker().parent.mkdir(parents=True, exist_ok=True)
        self.marker().touch()
        with self.no_hard_links_for_the_log():
            reason = guard.decide(self.claim_event(OTHER_AGENT), stops=True)
        self.assert_denied(reason, "is being claimed, or another reviewer holds it")
        self.assert_no_claim("the second claim is not made")
        self.assertFalse(guard.read_log(self.run_directory, "csharp-review", 0).exists(), "nor its log")
        self.assertTrue(self.marker().is_file(), "and the marker stays")

    def log(self) -> Path:
        return guard.read_log(self.run_directory, "csharp-review", 0)

    def test_an_untracked_claim_that_takes_the_log_between_a_marker_and_its_reservation_leaves_no_marker(self) -> None:
        # An agent loaded before the tracked command claims through this guard with no marker, by the log's exclusive
        # create, which decides the race; the losing tracked claim must take its marker away, or check would hold the
        # winner's empty log as a tracked reviewer still running.
        log = self.log()
        create = atomic_file.create_exclusive
        raced: list[object] = []

        def racing(path: Path, flags: int, *args: Any, **kwargs: Any) -> int:
            if Path(path) == log and not raced:
                raced.append("racing")  # the untracked claim's own create of the log goes straight through
                raced[0] = guard.decide(self.claim_event(OTHER_AGENT), stops=False)
            return create(path, flags, *args, **kwargs)

        with self.no_hard_links_for_the_log(), mock.patch.object(atomic_file, "create_exclusive", racing):
            reason = guard.decide(self.claim_event(), stops=True)
        self.assertEqual([None], raced, "the untracked claim is made")
        self.assert_denied(reason, "is being claimed, or another reviewer holds it")
        self.assertEqual([f"{OTHER_AGENT}.json"], sorted(path.name for path in kept_out(self.claims.glob("*"))))
        self.assertFalse(self.marker().exists(), "the losing claim's marker is removed")
        self.assertEqual(b"", log.read_bytes(), "the winner's log is its own")

    def test_a_tracked_claim_whose_log_cannot_be_made_is_denied_naming_why(self) -> None:
        # A claim with no log would leave the attempt reading as not started, so check would hand it out again and a
        # second reviewer would claim it too; the claim is not made, and its marker, where one was made, is removed.
        log = self.log()
        create, exclusive = atomic_file.create_bytes, atomic_file.create_exclusive
        refusal = os.strerror(errno.ENOSPC)

        def full(path: Path, *args: Any, **kwargs: Any) -> Any:
            raise OSError(errno.ENOSPC, refusal, str(path))

        def failing_log(path: Path, data: bytes, **kwargs: Any) -> None:
            if path == log:
                full(path)
            create(path, data, **kwargs)

        def failing_reservation(path: Path, flags: int, *args: Any, **kwargs: Any) -> int:
            if Path(path) == log:
                full(path)
            return exclusive(path, flags, *args, **kwargs)

        for case, patched in (
            ("the log's create", mock.patch.object(atomic_file, "create_bytes", failing_log)),
            ("the fallback's reservation", mock.patch.object(atomic_file, "create_exclusive", failing_reservation)),
        ):
            with self.subTest(case=case):
                with self.no_hard_links_for_the_log(), patched:
                    reason = guard.decide(self.claim_event(), stops=True)
                self.assertEqual(f"{self.UNLOGGED}{OSError(errno.ENOSPC, refusal, str(log))}.", reason)
                self.assert_no_claim("the claim is not made")
                self.assertFalse(log.exists())
                self.assertFalse(self.marker().exists(), "nor is a marker left")
        with self.no_hard_links_for_the_log():
            self.tracked_claim(agent=OTHER_AGENT)
        self.assertEqual([self.STOPS], self.entries())

    def test_an_untracked_claim_whose_log_cannot_be_made_is_denied_naming_why(self) -> None:
        # A claim the hook made without `stops`, as an agent definition loaded before the Stop hook makes it, is denied
        # as a tracked one is when its log cannot be made, never made with no log for check to refuse as a guard that
        # never ran, which would send the user to the hook settings.
        log = self.log()
        exclusive = atomic_file.create_exclusive
        full = OSError(errno.ENOSPC, "injected: the disk is full", str(log))

        def failing(path: Path, flags: int, *args: Any, **kwargs: Any) -> int:
            if Path(path) == log:
                raise full
            return exclusive(path, flags, *args, **kwargs)

        with mock.patch.object(atomic_file, "create_exclusive", failing):
            reason = guard.decide(self.claim_event(), stops=False)
        self.assertEqual(f"{self.UNLOGGED}{full}.", reason)
        self.assert_no_claim("the claim is not made")
        log.mkdir(parents=True)
        reason = guard.decide(self.claim_event(), stops=False)
        self.assertEqual(f"{self.UNLOGGED}something other than a file is at {log}.", reason)
        self.assert_no_claim("the claim is not made")
        self.assertTrue(log.is_dir(), "the folder is left as it is")

    def test_an_untracked_claim_of_a_role_whose_id_names_no_log_is_denied_naming_it(self) -> None:
        # An ID holding a dot, such as another role's result name, is one.
        state = json.loads((self.run_directory / "run.json").read_text(encoding="utf-8"))
        for identity in ("C#-review", "sql-review.result.json"):
            with self.subTest(identity=identity):
                state["roles"][0]["id"] = identity
                state["attempts"] = {identity: 0, "sql-review": 0}
                (self.run_directory / "run.json").write_text(json.dumps(state), encoding="utf-8")
                reason = guard.decide(self.claim_event(), stops=False)
                self.assertEqual(f"{self.UNLOGGED}no read log is named for the role ID '{identity}'.", reason)
                self.assert_no_claim("the claim is not made")

    def test_a_tracked_claim_with_a_folder_where_its_log_goes_is_denied_naming_it(self) -> None:
        # A folder in the log's place is neither a claim held nor a log the claim can make, so the claim is denied
        # naming it, and the folder is left as it is.
        log = self.log()
        log.mkdir(parents=True)
        reason = guard.decide(self.claim_event(), stops=True)
        self.assertEqual(f"{self.UNLOGGED}something other than a file is at {log}.", reason)
        self.assert_no_claim("the claim is not made")
        self.assertTrue(log.is_dir())
        self.assertFalse(self.marker().exists())

    def test_a_log_create_that_fails_but_for_hard_links_is_denied_not_reserved_through_the_marker(self) -> None:
        # Only a refused hard link takes the marker's way; any other failure denies the claim, though a second create
        # would succeed, so the claim is not made in a way its own failure did not choose.
        log = self.log()
        create = atomic_file.create_bytes
        failure = OSError(errno.EIO, "injected I/O failure", str(log))
        failed: list[Path] = []

        def failing_once(path: Path, data: bytes, **kwargs: Any) -> None:
            if path == log and not failed:
                failed.append(path)
                raise failure
            create(path, data, **kwargs)

        with mock.patch.object(atomic_file, "create_bytes", failing_once):
            reason = guard.decide(self.claim_event(), stops=True)
        self.assertEqual(f"{self.UNLOGGED}{failure}.", reason)
        self.assert_no_claim("the claim is not made")
        self.assertFalse(log.exists())
        self.assertFalse(self.marker().exists(), "no marker is made")

    def test_a_tracked_claim_of_a_role_whose_id_names_no_log_is_denied_naming_it(self) -> None:
        # A role ID the read log's name cannot hold names no log, so a tracked claim of it, which needs its log, is
        # denied naming the ID.
        state = json.loads((self.run_directory / "run.json").read_text(encoding="utf-8"))
        state["roles"][0]["id"] = "C#-review"
        state["attempts"] = {"C#-review": 0, "sql-review": 0}
        (self.run_directory / "run.json").write_text(json.dumps(state), encoding="utf-8")
        reason = guard.decide(self.claim_event(), stops=True)
        self.assertEqual(f"{self.UNLOGGED}no read log is named for the role ID 'C#-review'.", reason)
        self.assert_no_claim("the claim is not made")

    def test_a_claim_whose_create_finds_one_already_there_removes_its_log(self) -> None:
        # A claim file appeared after the agent was found to hold none: the log this call reserved is removed, so the
        # attempt is left for a claim that is made, and with no claim then read, the call is denied as an unreadable
        # claim.
        create = atomic_file.create_bytes

        def claim_already_there(path: Path, data: bytes, **kwargs: Any) -> None:
            if path.parent == self.claims:
                raise FileExistsError(errno.EEXIST, "injected: the claim is there", str(path))
            create(path, data, **kwargs)

        with mock.patch.object(atomic_file, "create_bytes", claim_already_there):
            reason = guard.decide(self.claim_event(), stops=True)
        self.assertEqual(UNREADABLE_CLAIM, reason)
        self.assertFalse(guard.claimed(self.run_directory, "csharp-review", 0), "the log it reserved is removed")
        self.tracked_claim(agent=OTHER_AGENT)
        self.assertEqual([self.STOPS], self.entries())

    @contextlib.contextmanager
    def claim_found_late(self) -> Iterator[None]:
        """The agent's claim not yet in place when the call first looks for it, as when its own parallel first read
        puts it there, and in place from the next look on."""
        load = guard._load_claim
        looked: list[str] = []

        def late(agent: str) -> Any:
            looked.append(agent)
            return None if len(looked) == 1 else load(agent)

        with mock.patch.object(guard, "_load_claim", late):
            yield

    def test_a_first_read_that_finds_its_attempt_held_by_the_agents_own_claim_is_allowed(self) -> None:
        # The claim the agent's parallel first read put in place holds the attempt this read finds held, so the read
        # is judged against that claim, and allowed, rather than refused as another reviewer's.
        self.tracked_claim()
        with self.claim_found_late():
            self.assertIsNone(guard.decide(self.claim_event(), stops=True))
        self.assertEqual([self.STOPS], self.entries(), "the log is the claim's, as it made it")

    def test_an_unfinished_copy_of_the_fallback_s_log_keeps_its_marker_only_with_the_log(self) -> None:
        # Made, the log is in place and stays with its marker until a failed claim removes both; not made, there is no
        # log, so the claim is denied and the marker removed.
        log = self.log()
        create = atomic_file.create_bytes
        for made in (True, False):
            with self.subTest(made=made):

                def unfinished(path: Path, data: bytes, made: bool = made, **kwargs: Any) -> None:
                    if path.parent == self.claims:
                        raise OSError(errno.EACCES, os.strerror(errno.EACCES), str(path))
                    if path == log and kwargs.get("allow_empty_reservation"):
                        if made:
                            create(path, data, **kwargs)
                        raise atomic_file.UnfinishedCopyError(
                            target=path,
                            copy=path.with_name(".copy"),
                            failure=OSError("x"),
                            removal=OSError("y"),
                            made=made,
                        )
                    create(path, data, **kwargs)

                with self.no_hard_links_for_the_log(), mock.patch.object(atomic_file, "create_bytes", unfinished):
                    reason = guard.decide(self.claim_event(), stops=True)
                self.assertIsNotNone(reason)
                if not made:  # no log, so the claim is denied naming the copy that could not be removed
                    copy = log.with_name(".copy")
                    self.assertEqual(f"{self.UNLOGGED}Cannot remove {copy}, the unfinished copy of {log}: y.", reason)
                self.assert_no_claim("the claim is not made")
                self.assertFalse(log.exists(), "the log is removed or never made")
                self.assertFalse(self.marker().exists(), "and the marker with it")

    def test_a_claim_that_fails_after_its_marker_removes_the_marker_with_the_log(self) -> None:
        # A marker and log a failed claim leaves would hold the attempt from every reviewer until the reviewer limit.
        create = atomic_file.create_bytes

        def failing_claim(path: Path, data: bytes, **kwargs: Any) -> None:
            if path.parent == self.claims:
                raise OSError(errno.EACCES, os.strerror(errno.EACCES), str(path))
            create(path, data, **kwargs)

        with self.no_hard_links_for_the_log(), mock.patch.object(atomic_file, "create_bytes", failing_claim):
            self.assertIsNotNone(guard.decide(self.claim_event(), stops=True))
        self.assert_no_claim("the failed claim is not made")
        self.assertFalse(guard.read_log(self.run_directory, "csharp-review", 0).exists(), "its log is removed")
        self.assertFalse(self.marker().exists(), "and so is its marker")
        with self.no_hard_links_for_the_log():
            self.tracked_claim(agent=OTHER_AGENT)
        self.assertEqual([self.STOPS], self.entries())

    def test_a_tracked_reviewer_s_stop_marks_its_claimed_attempt_ended(self) -> None:
        # Another reviewer's live log beside it: a mark only appends to a log that is there, so only a log another
        # claim made shows a stop that marks a role it did not claim.
        self.tracked_claim()
        self.tracked_claim("sql-review", agent=OTHER_AGENT)
        self.assertEqual([self.STOPS], self.entries())
        self.assertEqual("", self.stopped(agent_type="code-review-reviewer"))
        self.assertEqual([self.STOPS, self.ENDED], self.entries())
        self.assertEqual([self.STOPS], self.entries("sql-review"), "the other reviewer's attempt is not marked")

    def test_a_plugin_reviewer_s_stop_marks_its_claimed_attempt_ended(self) -> None:
        # The plugin's hooks file runs SubagentStop for every subagent, so the guard tells its reviewer apart by the
        # namespaced type Claude Code gives a plugin's agent; that reviewer's end is marked as the deployed one's is.
        self.tracked_claim()
        self.tracked_claim("sql-review", agent=OTHER_AGENT)
        self.assertEqual("", self.stopped(plugin="a-suite", agent_type="a-suite:code-review-reviewer"))
        self.assertEqual([self.STOPS, self.ENDED], self.entries())
        self.assertEqual([self.STOPS], self.entries("sql-review"), "the other reviewer's attempt is not marked")

    def test_a_stop_of_an_unclaimed_agent_or_another_agent_type_marks_nothing(self) -> None:
        self.tracked_claim()
        cases: list[tuple[str | None, str | None, dict[str, object]]] = [
            (OTHER_AGENT, None, {"agent_type": "code-review-reviewer"}),  # an agent that never claimed
            (AGENT, "a-suite", {"agent_type": "Explore"}),  # another agent type, under the plugin's hook
            (None, None, {}),  # no agent ID: the main session
        ]
        for agent, plugin, fields in cases:
            with self.subTest(agent=agent, plugin=plugin, fields=fields):
                self.assertEqual("", self.stopped(agent, plugin, **fields))
                self.assertEqual([self.STOPS], self.entries(), "nothing is marked")

    def test_the_stop_hook_reads_its_event_as_utf8_whatever_the_console_code_page(self) -> None:
        # A reviewer's last message holding U+201D, which the Windows console's code page cannot decode, still
        # marks the end of its attempt.
        self.tracked_claim()
        event = {
            "hook_event_name": "SubagentStop",
            "agent_id": AGENT,
            "agent_type": guard.reviewer_agent_type(skill_roots.plugin_name()),
            "last_assistant_message": "Wrote the result: one \u201cquoted\u201d finding.",
        }
        stdout = io.StringIO()
        with mock.patch.object(sys, "stdin", console_stdin(event)), contextlib.redirect_stdout(stdout):
            self.assertEqual(0, guard.stop_hook())
        self.assertEqual(("", [self.STOPS, self.ENDED]), (stdout.getvalue(), self.entries()))

    def test_the_stop_hook_exits_0_and_prints_nothing_whatever_it_reads(self) -> None:
        self.tracked_claim()
        for stream in ("", "{", "[]", '{"agent_id": 3}', json.dumps({"agent_id": "not an id!"})):
            with self.subTest(stream=stream):
                stdout = io.StringIO()
                with contextlib.redirect_stdout(stdout):
                    self.assertEqual(0, guard.stop(stream, None))
                self.assertEqual("", stdout.getvalue())

    def test_a_stop_whose_agent_id_is_no_agent_id_reads_no_claim_file(self) -> None:
        # A claim file is named by its agent's ID, so an agent_id that is no ID, one leaving the claims folder among
        # them, names no claim: a file of its name holding a real claim marks nothing.
        self.tracked_claim()
        claim = (self.claims / f"{AGENT}.json").read_bytes()
        for agent in ("not an id!", "../stray"):
            with self.subTest(agent=agent):
                (self.claims / f"{agent}.json").write_bytes(claim)
                self.assertEqual("", self.stopped(agent, agent_type="code-review-reviewer"))
                self.assertEqual([self.STOPS], self.entries(), "nothing is marked")
        with self.subTest("an unloadable claim"):
            (self.claims / f"{OTHER_AGENT}.json").write_text("{", encoding="utf-8")
            self.assertEqual("", self.stopped(OTHER_AGENT))
        with self.subTest("a guard error"), mock.patch.object(guard, "claims_folder", side_effect=RuntimeError):
            self.assertEqual("", self.stopped())
        with self.subTest("an unwritable log"):
            log = guard.read_log(self.run_directory, "csharp-review", 0)
            log.unlink()
            log.mkdir()
            self.assertEqual("", self.stopped())
            self.assertTrue(log.is_dir())
        with self.subTest("the hook process"):
            for stdin in (b"{", b"\xff\xfe", b""):
                ended = subprocess.run(
                    [sys.executable, "-B", str(SCRIPT_DIRECTORY / "review_guard.py"), "stop"],
                    input=stdin,
                    capture_output=True,
                    env={**os.environ, **dict.fromkeys(("TMPDIR", "TEMP", "TMP", "XDG_RUNTIME_DIR"), str(self.root))},
                    check=False,
                )
                self.assertEqual((0, b""), (ended.returncode, ended.stdout))

    def test_the_set_aside_reviewer_s_stop_marks_nothing_in_its_retry_s_log(self) -> None:
        self.tracked_claim()
        retry_prompt, _ = self.set_aside()
        self.assertEqual("", self.stopped(agent_type="code-review-reviewer"))
        self.assertEqual([self.STOPS, self.ENDED], self.entries(attempt=0))
        self.assertFalse(guard.claimed(self.run_directory, "csharp-review", 1), "no claim of the retry is shown")
        # The retry's own reviewer claims and is marked on its own attempt alone.
        event = {"tool_name": "Read", "tool_input": {"file_path": retry_prompt}, "agent_id": OTHER_AGENT}
        self.assertIsNone(guard.decide({**event, "cwd": str(self.outside_cwd)}, stops=True))
        self.assertEqual([self.STOPS], self.entries(attempt=1))
        self.assertEqual("", self.stopped(OTHER_AGENT))
        self.assertEqual([self.STOPS, self.ENDED], self.entries(attempt=1))
        self.assertEqual([self.STOPS, self.ENDED], self.entries(attempt=0))

    def test_a_synthesis_agent_s_stop_marks_only_its_own_attempt(self) -> None:
        run = self.root / "code-review-run-synthesis"
        run.mkdir()
        role = {
            "id": "synthesis",
            "prompt_file": str(run / "synthesis-prompt.md"),
            "result_file": str(run / "synthesis-result.json"),
            "self_check": f'{PYTHON} -B "{self.root / "review_insights.py"}" synthesize --check',
        }
        (run / "run.json").write_text(
            json.dumps({"schema_version": 3, "roles": [role], "attempts": {"synthesis": 0}}), encoding="utf-8"
        )
        event = {"tool_name": "Read", "tool_input": {"file_path": role["prompt_file"]}, "agent_id": OTHER_AGENT}
        self.assertIsNone(guard.decide({**event, "cwd": str(self.outside_cwd)}, stops=True))
        before = (run / "run.json").read_bytes(), (self.claims / f"{OTHER_AGENT}.json").read_bytes()
        self.assertEqual("", self.stopped(OTHER_AGENT))
        self.assertEqual([self.STOPS, self.ENDED], self.entries("synthesis", run=run))
        self.assertTrue(guard.claimed(run, "synthesis", 0), "recording reads the claim as before")
        self.assertFalse(guard.claimed(run, "synthesis", 1))
        self.assertEqual(before, ((run / "run.json").read_bytes(), (self.claims / f"{OTHER_AGENT}.json").read_bytes()))

    def test_a_claim_through_the_stops_command_writes_the_marker_and_one_without_does_not(self) -> None:
        self.tracked_claim()
        self.assertEqual([self.STOPS], self.entries())
        self.claim("sql-review", agent=OTHER_AGENT)  # an agent loaded before the deploy, through the old command
        self.assertTrue(guard.claimed(self.run_directory, "sql-review", 0))
        self.assertEqual([], self.entries("sql-review"))
        # The real hook process reads `stops` as its one argument.
        self.assertEqual(guard.STOPS_ARGUMENT, "stops")
        self.assertEqual(guard.STOP_ARGUMENT, "stop")

    def test_a_second_claim_of_an_attempt_already_logged_is_denied(self) -> None:
        retry_prompt, retry_result = self.set_aside()
        event = {"tool_name": "Read", "tool_input": {"file_path": retry_prompt}, "cwd": str(self.outside_cwd)}
        self.assertIsNone(guard.decide({**event, "agent_id": AGENT}, stops=True))
        for stops in (True, False):
            with self.subTest(stops=stops):
                reason = guard.decide({**event, "agent_id": OTHER_AGENT}, stops=stops)
                self.assert_denied(reason, "is being claimed, or another reviewer holds it")
                self.assertFalse((self.claims / f"{OTHER_AGENT}.json").exists(), "the second reviewer claims nothing")
                self.assert_denied(
                    self.decide("Write", agent=OTHER_AGENT, file_path=retry_result), "read the prompt file"
                )
        self.assertEqual([self.STOPS], self.entries(attempt=1), "the first reviewer's log is as it made it")
        self.assertIsNone(self.decide("Write", file_path=retry_result))
        self.assertIsNone(self.decide("Read", file_path=retry_prompt))
        # Another role's attempt is another reviewer's to claim.
        self.assertIsNone(self.decide("Read", agent=THIRD_AGENT, file_path=self.prompt("sql-review")))

    def test_the_log_shapes_take_the_stops_and_ended_marks_and_refuse_any_other_form_of_them(self) -> None:
        log = guard.read_log(self.run_directory, "sql-review", 0)
        log.write_text('{"stops": true}\n"app/Service.cs"\n{"ended": true}\n{"ended": true}\n', encoding="utf-8")
        state = json.loads((self.run_directory / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(
            [{"stops": True}, "app/Service.cs", {"ended": True}, {"ended": True}],
            [entry for _, entry in review_dispatch._log_entries(log)],
        )
        self.assertEqual(
            {"files": 0, "bytes": 0, "searches": 0},
            review_dispatch.count_reads(self.run_directory, state)["sql-review"],
        )
        for shape in (
            '{"stops": false}',
            '{"stops": 1}',
            '{"stops": true, "x": 1}',
            '{"ended": false}',
            '{"ended": 1}',
            '{"ended": true, "x": 1}',
            '{"stops": true, "ended": true}',
        ):
            with self.subTest(shape):
                log.write_text(f'{{"stops": true}}\n"app/Service.cs"\n{shape}\n', encoding="utf-8")
                with self.assertRaises(review_run.PipelineError) as raised:
                    list(review_dispatch._log_entries(log))
                self.assertEqual(
                    f"{log} line 3 is JSON but not a snapshot path, a search, a read of the role's diff, a line of it "
                    "no Read returned whole, the stops mark of a claim made through the tracked command, or the ended "
                    "mark of its reviewer's end, the only entries the reviewer guard writes, so its reads cannot be "
                    "counted",
                    str(raised.exception),
                )


def link_folder(target: Path, link: Path) -> None:
    """A real link to a folder: a junction on Windows, which needs no privilege, else a symbolic link."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def test_a_read_in_a_run_reached_through_a_link_is_logged_by_its_place_in_the_snapshot(tmp_path: Path) -> None:
    real = tmp_path / "real run"
    read = real / guard.SOURCE / "src" / "a.py"
    read.parent.mkdir(parents=True)
    read.write_text("x\n", encoding="utf-8")
    (real / "work").mkdir()
    link = tmp_path / "linked run"
    link_folder(real, link)
    guard._start_log(link, "csharp-review", 0)  # as the claim does: a read appends only to a log that is there
    guard._log_read("Read", read.resolve(), (link, {"id": "csharp-review", "attempt": 0}))
    assert guard.read_log(link, "csharp-review", 0).read_text(encoding="utf-8").splitlines() == ['"src/a.py"']


# Windows drops a name's trailing dots and spaces when it makes a path absolute; the guard and the read count judge a
# path by its exact spelling, so these hold the textual key where the platform alone can tell it from the lexical one.


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows drops a name's trailing dots")
def test_a_trusted_folder_keeps_its_spelling_where_windows_would_drop_a_trailing_dot(tmp_path: Path) -> None:
    given = guard._spellings(tmp_path / "trusted.")[0]
    assert str(given) == os.path.normcase(str(tmp_path / "trusted."))


def counted_reads(run: Path, lines: list[str]) -> dict[str, int]:
    """The read counts `finalize` gives a role whose one attempt's log names `lines`, relative to the run's snapshot."""
    log = guard.read_log(run, "csharp-review", 0)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    state: Any = {"roles": [{"id": "csharp-review"}], "attempts": {"csharp-review": 0}}
    count = review_dispatch.count_reads(run, state)["csharp-review"]
    return {"files": count["files"], "bytes": count["bytes"], "searches": count["searches"]}


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows drops a name's trailing dots")
def test_a_read_is_counted_by_the_spelling_the_log_gives_it(tmp_path: Path) -> None:
    read = tmp_path / "run" / "source" / "app" / "a.py"
    read.parent.mkdir(parents=True)
    read.write_text("x\n", encoding="utf-8")
    counts = counted_reads(tmp_path / "run", ["app/a.py", "app/a.py."])
    assert counts == {"files": 2, "bytes": 2 * read.stat().st_size, "searches": 0}


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows drops a name's trailing dots")
def test_the_manifest_is_left_out_of_a_run_whose_folder_ends_in_a_dot(tmp_path: Path) -> None:
    # Windows makes `run.` as `run`; the run is still named `run.`, and its manifest is judged by that spelling.
    run = tmp_path / "run."
    manifest = run / "source" / review_runtime.SOURCE_SNAPSHOT_MANIFEST
    manifest.parent.mkdir(parents=True)
    manifest.write_text("{}\n", encoding="utf-8")
    assert counted_reads(run, [review_runtime.SOURCE_SNAPSHOT_MANIFEST]) == {"files": 0, "bytes": 0, "searches": 0}


# Starts the script its first argument names as its own `__main__`, with the rest as its arguments, where no temporary
# directory can be found, as a sandbox that denies every write to TMPDIR, /tmp, /var/tmp, and the working directory
# leaves it: `tempfile.gettempdir` raises FileNotFoundError.
NO_TEMPORARY_DIRECTORY = (
    "import runpy, sys, tempfile\n"
    "def unusable():\n"
    "    raise FileNotFoundError(2, 'No usable temporary directory found')\n"
    "tempfile.gettempdir = unusable\n"
    "script = sys.argv[1]\n"
    "sys.argv = sys.argv[1:]\n"
    "sys.path.insert(0, script.rpartition('/')[0])\n"
    "runpy.run_path(script, run_name='__main__')\n"
)


def without_temporary_directory(script: Path, *arguments: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    """Run `script` with `arguments` where no temporary directory can be found and no runtime directory is set."""
    environment = {name: value for name, value in os.environ.items() if name != "XDG_RUNTIME_DIR"}
    return subprocess.run(
        [sys.executable, "-B", "-c", NO_TEMPORARY_DIRECTORY, script.as_posix(), *arguments],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**environment, "PYTHONIOENCODING": "utf-8"},
        check=False,
    )


@pytest.mark.parametrize("script", ["review_pipeline.py", "review_source.py"])
def test_a_command_importing_the_guard_starts_where_no_temporary_directory_can_be_found(script: str) -> None:
    # Importing the guard looks up neither the claims folder nor the temporary directory, so a command that needs
    # neither, as --help needs none, runs.
    ran = without_temporary_directory(SCRIPT_DIRECTORY / script, "--help")
    assert (ran.returncode, ran.stderr) == (0, "")
    assert ran.stdout.startswith("usage: "), ran.stdout


def test_the_hook_denies_a_reviewer_where_no_temporary_directory_holds_its_claims() -> None:
    event = {"tool_name": "Read", "tool_input": {"file_path": "/nowhere/x.md"}, "cwd": "/", "agent_id": AGENT}
    ran = without_temporary_directory(SCRIPT_DIRECTORY / "review_guard.py", stdin=json.dumps(event))
    assert (ran.returncode, ran.stderr) == (0, "")
    decision = json.loads(ran.stdout)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    reason = decision["permissionDecisionReason"]
    assert reason.startswith("Code-review reviewer boundary: the reviewer claims folder cannot be found: "), reason
    assert reason.endswith("; set TMPDIR to a folder you can write."), reason


def test_the_claims_folder_is_the_users_own_named_folder_unless_a_caller_sets_one(tmp_path: Path) -> None:
    # Compared as text, so a name differing only in case is told apart even where the file system folds case.
    with mock.patch.object(guard, "CLAIMS", None):
        assert str(guard.claims_location()) == str(private_folder.location(CLAIMS_NAME))
    with mock.patch.object(guard, "CLAIMS", tmp_path):
        assert guard.claims_location() == tmp_path


def test_a_path_in_a_sibling_skill_is_outside_every_folder_a_reviewer_may_use(tmp_path: Path) -> None:
    # Only this skill's own folder and the temporary directory are roots; the skills directory around it is not.
    sibling = SCRIPT_DIRECTORY.parents[1] / "review-prs" / "SKILL.md"
    with mock.patch.object(tempfile, "tempdir", str(tmp_path)), pytest.raises(guard.Denied) as denied:
        guard._resolve_local(sibling)
    assert "is outside every folder it may use" in str(denied.value)
    assert guard._resolve_local(SCRIPT_DIRECTORY / "review_guard.py") == SCRIPT_DIRECTORY / "review_guard.py"


def test_a_claimed_reviewer_is_denied_where_no_temporary_directory_can_be_found(tmp_path: Path) -> None:
    # The claim is found, but no path can be judged inside the temporary directory, so the call fails closed.
    root = tmp_path.resolve()
    run = make_run(root / "code-review-run-abc", ["csharp-review"])
    claims = root / "claims"
    event = {
        "tool_name": "Read",
        "tool_input": {"file_path": str(run / "work" / "csharp-review.prompt.md")},
        "cwd": str(root),
        "agent_id": AGENT,
    }
    with mock.patch.object(guard, "CLAIMS", claims), mock.patch.object(tempfile, "tempdir", str(root)):
        assert guard.decide(event) is None
    unusable = mock.Mock(side_effect=FileNotFoundError(errno.ENOENT, "No usable temporary directory found"))
    output = io.StringIO()
    with (
        mock.patch.object(guard, "CLAIMS", claims),
        mock.patch.object(tempfile, "gettempdir", unusable),
        contextlib.redirect_stdout(output),
    ):
        assert guard.main(json.dumps(event)) == 0
    unusable.assert_called()
    decision = json.loads(output.getvalue())["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    assert decision["permissionDecisionReason"] == (
        "Code-review reviewer boundary: the guard could not evaluate this call (FileNotFoundError)."
    )
