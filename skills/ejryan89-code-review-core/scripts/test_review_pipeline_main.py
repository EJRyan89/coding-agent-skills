"""review_pipeline.main, pinned: for each subcommand stubbed here, the exact call it makes, the lines it prints, and its
exit code; which errors become a FAILED line and which escape as a traceback; and the usage errors that exit 2 before
any work. A recording stub replaces the function each such subcommand calls, so these tests exercise main alone;
next-role has none here, and test_review_pipeline.py holds it."""

from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any, ClassVar, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import review_batches
import review_dispatch
import review_io
import review_pipeline as rp
import review_run
from github_client import GitHubError
from json_writer import JsonWriteRefused
from review_archive import ArchiveError
from review_canary import FixtureError
from review_config import ConfigurationError
from review_flags import FlagError
from review_hosts import HostSuperseded
from review_io import PersistenceError
from review_operation import ReviewOperationError
from review_records import RecordError
from review_runtime import RuntimeContractError
from review_specialists import SpecialistError
from review_state import StateError
from test_review_config import PI_HOST_REFUSAL, pi_session_refusal
from test_review_run import prepared_state
from test_review_runtime import CUT_REASON, LONG_OUTPUT

Call = tuple[tuple[Any, ...], dict[str, Any]]

SERVICES_TYPE = review_run.Services  # setUp replaces review_pipeline's Services, so the class is kept here
UNFINALIZED_SELECTOR = review_dispatch.unfinalized_selector  # and these functions, which some tests run unstubbed
WORKED_BY_SUBAGENTS = review_batches.worked_by_subagents
SERVICES = SERVICES_TYPE()
CONFIG = "review config.json"
EXPECTED = (
    review_run.PipelineError,
    JsonWriteRefused,
    ConfigurationError,
    GitHubError,
    RuntimeContractError,
    SpecialistError,
    ReviewOperationError,
    RecordError,
    ArchiveError,
    PersistenceError,
    StateError,
    FlagError,
    FixtureError,
    OSError,
    UnicodeError,
)
# Everything main calls that does work; setUp makes each one fail the test unless a test installs its own stub.
STUBBED = (
    "inspect_reviewer",
    "validate_reviewer",
    "working_path",
    "enumerate_batch",
    "prepare",
    "prepare_fixture",
    "mark_dispatched",
    "remove_run",
    "validate_result",
    "workflow_script",
    "wait_for_reviewers",
    "unfinalized_selector",
    "worked_by_subagents",
    "dispatch_copilot",
    "run_host",
    "wait_for_host",
    "check_run",
    "finalize",
    "advance_watermarks",
    "Services",
)


class Stub:
    """Records every call under a lock, because prepare's calls run on worker threads."""

    def __init__(self, result: Any = None, effect: Callable[..., Any] | None = None) -> None:
        self.result = result
        self.effect = effect
        self.calls: list[Call] = []
        self._lock = threading.Lock()

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            self.calls.append((args, kwargs))
        if self.effect is not None:
            return self.effect(*args, **kwargs)
        return self.result


def raising(error: BaseException) -> Callable[..., Any]:
    def effect(*args: Any, **kwargs: Any) -> Any:
        raise error

    return effect


def by_first_argument(outcomes: dict[Any, Any]) -> Callable[..., Any]:
    """A stub effect that answers by its first argument, raising the outcome when it is an exception."""

    def effect(first: Any, *args: Any, **kwargs: Any) -> Any:
        outcome = outcomes[first]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    return effect


def finalizing(outcomes: dict[Any, Any]) -> Callable[..., Any]:
    """A `finalize` effect that answers as by_first_argument does, telling its caller of each review it archived."""
    answer = by_first_argument(outcomes)

    def effect(run: Path, services: Any, archived: Callable[[dict[str, Any]], None], *, recorded: Any) -> Any:
        result = answer(run)
        archived({"record_sha256": "0" * 64, **result})
        return {"kept": None, **result}

    return effect


class MainCase(unittest.TestCase):
    @override
    def setUp(self) -> None:
        for name in STUBBED:
            self.stub(name, effect=raising(AssertionError(f"main called {name} unexpectedly")))

    def stub(
        self, name: str, result: Any = None, *, effect: Callable[..., Any] | None = None, module: ModuleType = rp
    ) -> Stub:
        """Replace `name` where `module`, the pipeline's command line unless given, looks it up."""
        stub = Stub(result, effect)
        patcher = mock.patch.object(module, name, stub)
        patcher.start()
        self.addCleanup(patcher.stop)
        return stub

    def run_main(self, *arguments: str, services: review_run.Services | None = SERVICES) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = rp.main(list(arguments), services=services)
        return code, out.getvalue(), err.getvalue()

    def usage_error(self, *arguments: str) -> str:
        """The stderr of a call that must stop with argparse's exit 2, printing nothing on stdout."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop:
            rp.main(list(arguments), services=SERVICES)
        self.assertEqual(2, stop.exception.code)
        self.assertEqual("", out.getvalue())
        return err.getvalue()

    def assert_usage(self, message: str, *arguments: str) -> None:
        self.assertTrue(self.usage_error(*arguments).endswith(f"error: {message}\n"))


class ReviewerCommandTests(MainCase):
    def test_inspect_reviewer_prints_its_lines(self) -> None:
        stub = self.stub("inspect_reviewer", ["MODE single", "SKILL review"])
        result = self.run_main("--config", CONFIG, "inspect-reviewer", "--repository", "example/app", "--ref", "abc123")
        self.assertEqual((0, "MODE single\nSKILL review\n", ""), result)
        self.assertEqual(
            [(("example/app",), {"ref": "abc123", "config_path": Path(CONFIG), "services": SERVICES})], stub.calls
        )

    def test_a_command_gh_fails_at_length_ends_on_one_line_cut_after_500_characters(self) -> None:
        # gh's error is its stderr whole; a script's own error, however long, is given whole.
        own = "x " * 400
        for error, reason in (
            (GitHubError(LONG_OUTPUT.strip()), CUT_REASON),
            (review_run.PipelineError(own), own.strip()),
        ):
            with self.subTest(error=type(error).__name__):
                self.stub("inspect_reviewer", effect=lambda *_, error=error, **__: (_ for _ in ()).throw(error))
                self.assertEqual(
                    (1, f"FAILED {reason}\n", ""), self.run_main("inspect-reviewer", "--repository", "example/app")
                )

    def test_inspect_reviewer_defaults_and_no_lines(self) -> None:
        stub = self.stub("inspect_reviewer", [])
        self.assertEqual((0, "\n", ""), self.run_main("inspect-reviewer", "--repository", "example/app"))
        self.assertEqual([(("example/app",), {"ref": None, "config_path": None, "services": SERVICES})], stub.calls)

    def test_validate_reviewer_passes_pull_numbers(self) -> None:
        stub = self.stub("validate_reviewer", ["VALID example/app"])
        result = self.run_main(
            "--config", CONFIG, "validate-reviewer", "--repository", "example/app", "--pull", "3", "--pull", "5"
        )
        self.assertEqual((0, "VALID example/app\n", ""), result)
        self.assertEqual(
            [
                (
                    ("example/app",),
                    {"pulls": [3, 5], "ref": None, "host": None, "config_path": Path(CONFIG), "services": SERVICES},
                )
            ],
            stub.calls,
        )

    def test_validate_reviewer_refuses_a_pull_number_not_in_ascii_digits(self) -> None:
        # int() read "1_0" as pull request 10 and an Arabic-Indic three as 3.
        stub = self.stub("validate_reviewer", ["VALID example/app"])
        for value in ("0", "-3", "1_0", " 3", chr(0x0663)):
            with self.subTest(value=ascii(value)):
                self.assert_usage(
                    f"argument --pull: must be a whole number of at least 1 in ASCII digits, not {value!r}",
                    "validate-reviewer",
                    "--repository",
                    "example/app",
                    f"--pull={value}",
                )
        self.assertEqual([], stub.calls)

    def test_validate_reviewer_with_ref(self) -> None:
        stub = self.stub("validate_reviewer", ["VALID example/app"])
        self.assertEqual(
            (0, "VALID example/app\n", ""),
            self.run_main("validate-reviewer", "--repository", "example/app", "--ref", "abc123"),
        )
        self.assertEqual(
            [
                (
                    ("example/app",),
                    {"pulls": [], "ref": "abc123", "host": None, "config_path": None, "services": SERVICES},
                )
            ],
            stub.calls,
        )

    def test_validate_reviewer_passes_the_host(self) -> None:
        stub = self.stub("validate_reviewer", ["VALID example/app"])
        result = self.run_main(
            "validate-reviewer", "--repository", "example/app", "--pull", "3", "--host", "copilot-cli"
        )
        self.assertEqual((0, "VALID example/app\n", ""), result)
        self.assertEqual("copilot-cli", stub.calls[0][1]["host"])


class EnumerateTests(MainCase):
    BATCH: ClassVar[dict[str, Any]] = {
        "repositories": {
            "example/app": {
                "complete": True,
                "eligible": [{"number": 3}, {"number": 5}],
                "deferred": [{"number": 8}, {"number": 9}, {"number": 11}],
                "listing": {"scan": "watermark", "pages": 2, "pulls": 130, "read": 40},
            },
            "example/lib": {
                "complete": False,
                "error": "gh failed",
                "eligible": [{"number": 7}],
                "deferred": [],
                "listing": None,
            },
            "example/web": {
                "complete": True,
                "eligible": [],
                "deferred": [],
                "listing": {"scan": "full", "pages": 20, "pulls": 1803, "read": 30},
            },
        }
    }

    def test_prints_each_repository_then_the_batch_and_exits_1_after_a_failed_repository(self) -> None:
        location = self.stub("working_path", Path("batch.json"))
        batch = self.stub("enumerate_batch", self.BATCH)
        result = self.run_main(
            "--config",
            CONFIG,
            "enumerate",
            "--repository",
            "example/app",
            "--repository",
            "example/lib",
            "--force",
            "--batch-size",
            "2",
            "--output",
            "my batch.json",
        )
        # A failed repository is a batch item's failure, so the command exits 1, after still listing the others and
        # writing the batch, as the tracker's collect does.
        self.assertEqual(
            (
                1,
                "LISTED example/app scan=watermark pages=2 pulls=130 read=40 candidates=2 deferred=3\n"
                "PULL example/app#3\n"
                "PULL example/app#5\n"
                "REPOSITORY_FAILED example/lib gh failed\n"
                "PULL example/lib#7\n"
                "LISTED example/web scan=full pages=20 pulls=1803 read=30 candidates=0 deferred=0\n"
                "BATCH batch.json\n",
                "",
            ),
            result,
        )
        self.assertEqual([((Path("my batch.json"), "review-prs-batch-", "batch.json"), {})], location.calls)
        self.assertEqual(
            [
                (
                    (Path("batch.json"),),
                    {
                        "repositories": ["example/app", "example/lib"],
                        "repository_set": None,
                        "force": True,
                        "batch_size": 2,
                        "config_path": Path(CONFIG),
                        "services": SERVICES,
                    },
                )
            ],
            batch.calls,
        )

    def test_exits_0_when_every_repository_listed(self) -> None:
        self.stub("working_path", Path("batch.json"))
        listed = {name: entry for name, entry in self.BATCH["repositories"].items() if entry["complete"]}
        self.stub("enumerate_batch", {"repositories": listed})
        code, out, _ = self.run_main("enumerate")
        self.assertEqual(0, code)
        self.assertNotIn("REPOSITORY_FAILED", out)
        self.assertEqual("BATCH batch.json", out.splitlines()[-1])

    def test_defaults(self) -> None:
        location = self.stub("working_path", Path("batch.json"))
        batch = self.stub("enumerate_batch", {"repositories": {}})
        self.assertEqual((0, "BATCH batch.json\n", ""), self.run_main("enumerate", "--repository-set", "work"))
        self.assertEqual([((None, "review-prs-batch-", "batch.json"), {})], location.calls)
        self.assertEqual(
            [
                (
                    (Path("batch.json"),),
                    {
                        "repositories": None,
                        "repository_set": "work",
                        "force": False,
                        "batch_size": None,
                        "config_path": None,
                        "services": SERVICES,
                    },
                )
            ],
            batch.calls,
        )

    def test_batch_size_is_a_positive_integer(self) -> None:
        # int() read "1_0" as 10 and an Arabic-Indic three as 3.
        for value in ("0", "-1", "two", "2.5", "1_0", " 2", chr(0x0663)):
            with self.subTest(value=ascii(value)):
                self.assert_usage(
                    f"argument --batch-size: must be a whole number of at least 1 in ASCII digits, not {value!r}",
                    "enumerate",
                    f"--batch-size={value}",
                )

    def test_repository_and_repository_set_exclude_each_other(self) -> None:
        self.assert_usage(
            "argument --repository-set: not allowed with argument --repository",
            "enumerate",
            "--repository",
            "example/app",
            "--repository-set",
            "work",
        )


def ready(selector: str, run: str, runtime: str = "claude-code", dispatch: str | None = None) -> dict[str, Any]:
    return {
        "status": "ready",
        "selector": selector,
        "run": Path(run),
        "notes": ["first note", "second note"],
        "runtime": runtime,
        "dispatch": dispatch or ("copilot-host" if runtime == "copilot-cli" else "subagents"),
        "roles": [
            {"id": "generic-review", "prompt_file": "generic.md", "model": "opus"},
            {"id": "security", "prompt_file": "security.md"},
            {"id": "style", "prompt_file": "style.md", "model": ""},
        ],
    }


def run_lines(out: str) -> list[str]:
    return [line for line in out.splitlines() if line.startswith("RUN ")]


def batch_file(repositories: dict[str, Any]) -> dict[str, Any]:
    """A batch file as enumerate writes it, from entries that name each pull request by its number alone."""

    def pull(number: object) -> dict[str, Any]:
        return {
            "number": number,
            "title": "Change",
            "url": f"https://github.com/example/app/pull/{number}",
            "state": "OPEN",
            "isDraft": False,
            "baseRefName": "main",
            "baseRefOid": "a" * 40,
            "headRefName": "change",
            "headRefOid": "b" * 40,
            "mergedAt": None,
        }

    entries = {}
    for repository, entry in repositories.items():
        entries[repository] = {
            "previous_watermark": "2026-03-01" if entry["complete"] else None,
            "error": None,
            **entry,
            **{name: [pull(item["number"]) for item in entry[name]] for name in ("eligible", "deferred")},
        }
    return {"schema_version": 2, "today": "2026-03-10", "repositories": entries}


def prepare_call(
    selector: str,
    *,
    re_review: bool = False,
    follow: bool = False,
    scope: str | None = None,
    force: bool = False,
    canary: bool = False,
    host: str | None = None,
    inline: bool = False,
    config_path: Path | None = None,
) -> Call:
    return (
        (selector,),
        {
            "re_review": re_review,
            "follow": follow,
            "scope": scope,
            "force": force,
            "canary": canary,
            "host": host,
            "inline": inline,
            "config_path": config_path,
            "services": SERVICES,
        },
    )


AT_LEAST_ONE = "prepare takes at least one pull request, --fixture, --batch, or --runs"
CANARY_ALONE = (
    "--canary takes only pull requests to review for the first time: no --re-review, --scope, --fresh, or --force"
)
BATCH_ALONE = "--batch takes no other selector, no --scope, and no --canary"
RUNS_ALONE = "--runs takes no other option; the run list holds them"


class RunListCase(MainCase):
    """A case whose prepare writes its run list, or whose commands read one, in a temporary directory of its own."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.directory = Path(tempfile.mkdtemp(prefix="review-pipeline-main-"))
        self.addCleanup(shutil.rmtree, self.directory, ignore_errors=True)
        self.run_list = self.directory / "runs list.json"
        self.stub("working_path", self.run_list)

    def runs_line(self, pending: int = 0, *, unwritten: bool = False, unread: bool = False) -> str:
        """The RUNS line a prepare call ends with; `unwritten` when a write of its list failed, `unread` when the list
        it was given could not be read."""
        mark = " unwritten" if unwritten else " unread" if unread else ""
        return f"RUNS {self.run_list} pending={pending}{mark}\n"

    def listed(self) -> dict[str, Any]:
        return dict(json.loads(self.run_list.read_text(encoding="utf-8")))

    def write_list(
        self, runs: list[tuple[str, str]], pending: list[dict[str, str]] | None = None, *, named: bool = False
    ) -> None:
        """A run list naming each (run, status) pair as a run of example/app#<its place in the list>; `named` gives
        each the fixture, the report, and the record's hash a run list prepare and finalize write may name."""
        options: dict[str, Any] = dict.fromkeys(review_batches.RUN_LIST_OPTIONS)
        options.update(inline=False, force=False, canary=False)
        value = review_batches.new_run_list(pending or [], options)
        value["runs"] = [
            {
                "run": run,
                "selector": f"example/app#{index}",
                "status": status,
                **(
                    {"fixture": f"fixture {index}", "report": f"review {index}.md", "record_sha256": str(index) * 64}
                    if named
                    else {}
                ),
            }
            for index, (run, status) in enumerate(runs, 1)
        ]
        self.run_list.write_text(json.dumps(value), encoding="utf-8")

    def statuses(self) -> list[str]:
        return [entry["status"] for entry in self.listed()["runs"]]


class PrepareTests(RunListCase):
    def test_ready_skip_and_copilot_runs(self) -> None:
        prepare = self.stub(
            "prepare",
            effect=by_first_argument(
                {
                    "example/app#3": ready("example/app#3", "run three"),
                    "example/app#5": {"status": "skip", "selector": "example/app#5", "reason": "already reviewed"},
                    "example/lib#7": ready("example/lib#7", "run seven", "copilot-cli"),
                }
            ),
        )
        dispatched = self.stub("mark_dispatched")
        result = self.run_main(
            "--config",
            CONFIG,
            "prepare",
            "--pull",
            "example/app#3",
            "--re-review",
            "example/app#5",
            "--re-review",
            "example/lib#7",
            "--scope",
            "incremental",
            "--force",
            "--host",
            "copilot-cli",
        )
        self.assertEqual(
            (
                0,
                "RUN example/app#3 run three\n"
                "NOTE example/app#3 first note\n"
                "NOTE example/app#3 second note\n"
                "ROLE generic-review generic.md\n"
                "MODEL example/app#3 generic-review opus\n"
                "ROLE security security.md\n"
                "ROLE style style.md\n"
                "SKIP example/app#5 already reviewed\n"
                "RUN example/lib#7 run seven\n"
                "NOTE example/lib#7 first note\n"
                "NOTE example/lib#7 second note\n"
                "HOST copilot-cli run seven\n" + self.runs_line(),
                "",
            ),
            result,
        )
        common: dict[str, Any] = {"force": True, "host": "copilot-cli", "config_path": Path(CONFIG)}
        self.assertEqual(
            [
                prepare_call("example/app#3", **common),
                prepare_call("example/app#5", re_review=True, scope="incremental", **common),
                prepare_call("example/lib#7", re_review=True, scope="incremental", **common),
            ],
            sorted(prepare.calls, key=lambda call: call[0][0]),
        )
        self.assertEqual([((Path("run three"),), {}), ((Path("run seven"),), {})], dispatched.calls)

    def test_an_inline_run_prints_its_directory_and_starts_no_clock(self) -> None:
        prepare = self.stub(
            "prepare",
            effect=by_first_argument({"example/app#3": ready("example/app#3", "run three", dispatch="inline")}),
        )
        dispatched = self.stub("mark_dispatched")
        result = self.run_main("--config", CONFIG, "prepare", "--pull", "example/app#3", "--inline")
        self.assertEqual(
            (
                0,
                "RUN example/app#3 run three\n"
                "NOTE example/app#3 first note\n"
                "NOTE example/app#3 second note\n"
                "INLINE run three\n" + self.runs_line(),
                "",
            ),
            result,
        )
        self.assertEqual([prepare_call("example/app#3", inline=True, config_path=Path(CONFIG))], prepare.calls)
        self.assertEqual([], dispatched.calls, "next-role starts each inline role's clock")

    def test_canary_is_passed_through(self) -> None:
        prepare = self.stub("prepare", effect=by_first_argument({"example/app#3": ready("example/app#3", "run three")}))
        self.stub("mark_dispatched")
        code, _, _ = self.run_main("prepare", "--pull", "example/app#3", "--canary")
        self.assertEqual(0, code)
        self.assertEqual([prepare_call("example/app#3", canary=True)], prepare.calls)

    def test_a_fixture_canary_is_passed_through_and_prints_as_a_pull_request_does(self) -> None:
        prepare = self.stub("prepare_fixture", effect=lambda *_, **__: ready("example/app#3", "run three"))
        dispatched = self.stub("mark_dispatched")
        cases = {
            "initial": ([], None),
            "re-review": (["--re-review", "--prior", "prior record.json"], Path("prior record.json")),
            "re-review by its prior record alone": (["--prior", "prior record.json"], Path("prior record.json")),
        }
        for name, (extra, prior) in cases.items():
            with self.subTest(name):
                prepare.calls.clear()
                dispatched.calls.clear()
                arguments = ["prepare", "--host", "claude-code", "--canary", "--fixture", "fixture dir", *extra]
                result = self.run_main("--config", CONFIG, *arguments)
                self.assertEqual(
                    (
                        0,
                        "RUN example/app#3 run three\n"
                        "NOTE example/app#3 first note\n"
                        "NOTE example/app#3 second note\n"
                        "ROLE generic-review generic.md\n"
                        "MODEL example/app#3 generic-review opus\n"
                        "ROLE security security.md\n"
                        "ROLE style style.md\n" + self.runs_line(),
                        "",
                    ),
                    result,
                )
                expected = {
                    "prior": prior,
                    "host": "claude-code",
                    "inline": False,
                    "config_path": Path(CONFIG),
                    "services": SERVICES,
                }
                self.assertEqual([((Path("fixture dir"),), expected)], prepare.calls)
                self.assertEqual([((Path("run three"),), {})], dispatched.calls)
                listed = json.loads(self.run_list.read_text(encoding="utf-8"))
                self.assertEqual(None if prior is None else str(prior), listed["options"]["prior"])

    def test_a_failed_fixture_canary_is_one_line_naming_its_directory(self) -> None:
        self.stub("prepare_fixture", effect=raising(FixtureError("pull.json number must be a positive integer")))
        self.assertEqual(
            (1, "FAILED fixture dir pull.json number must be a positive integer\n" + self.runs_line(), ""),
            self.run_main("prepare", "--canary", "--fixture", "fixture dir"),
        )

    def test_failures_are_reported_per_pull_request_in_order(self) -> None:
        self.stub(
            "prepare",
            effect=by_first_argument(
                {
                    "example/app#3": ConfigurationError("bad config"),
                    "example/app#5": None,
                    "example/app#7": {"status": "skip", "selector": "example/app#7", "reason": "draft"},
                    "example/app#9": OSError("disk gone"),
                }
            ),
        )
        result = self.run_main(
            "prepare",
            "--pull",
            "example/app#3",
            "--pull",
            "example/app#5",
            "--pull",
            "example/app#7",
            "--pull",
            "example/app#9",
        )
        self.assertEqual(
            (
                1,
                "FAILED example/app#3 bad config\n"
                "FAILED example/app#5 None\n"
                "SKIP example/app#7 draft\n"
                "FAILED example/app#9 disk gone\n" + self.runs_line(),
                "",
            ),
            result,
        )

    def test_every_expected_error_fails_only_its_pull_request(self) -> None:
        for error_class in EXPECTED:
            with self.subTest(error=error_class.__name__):
                self.stub(
                    "prepare",
                    effect=by_first_argument(
                        {
                            "example/app#3": error_class("boom"),
                            "example/app#5": {"status": "skip", "selector": "example/app#5", "reason": "draft"},
                        }
                    ),
                )
                self.assertEqual(
                    (1, "FAILED example/app#3 boom\nSKIP example/app#5 draft\n" + self.runs_line(), ""),
                    self.run_main("prepare", "--pull", "example/app#3", "--pull", "example/app#5"),
                )

    def test_gh_s_long_stderr_fails_its_pull_request_on_one_line_cut_after_500_characters(self) -> None:
        # gh's error is its stderr whole; a script's own error, however long, is given whole.
        own = "x " * 400
        self.stub(
            "prepare",
            effect=by_first_argument(
                {"example/app#3": GitHubError(LONG_OUTPUT.strip()), "example/app#5": review_run.PipelineError(own)}
            ),
        )
        self.assertEqual(
            (1, f"FAILED example/app#3 {CUT_REASON}\nFAILED example/app#5 {own.strip()}\n" + self.runs_line(), ""),
            self.run_main("prepare", "--pull", "example/app#3", "--pull", "example/app#5"),
        )

    def test_an_unexpected_error_fails_only_its_pull_request_naming_its_type(self) -> None:
        # Escaping, it would leave the group pending, and a later call would meet it again without end.
        self.stub(
            "prepare",
            effect=by_first_argument(
                {
                    "example/app#3": RuntimeError("bug"),
                    "example/app#5": {"status": "skip", "selector": "example/app#5", "reason": "x"},
                }
            ),
        )
        self.assertEqual(
            (1, "FAILED example/app#3 RuntimeError: bug\nSKIP example/app#5 x\n" + self.runs_line(), ""),
            self.run_main("prepare", "--pull", "example/app#3", "--pull", "example/app#5"),
        )
        self.assertEqual([], self.listed()["pending"])

    def test_an_expected_error_while_marking_fails_only_its_pull_request(self) -> None:
        self.stub(
            "prepare",
            effect=by_first_argument(
                {
                    "example/app#3": {"status": "skip", "selector": "example/app#3", "reason": "draft"},
                    "example/app#5": ready("example/app#5", "run five"),
                    "example/app#7": ready("example/app#7", "run seven"),
                }
            ),
        )
        dispatched = self.stub(
            "mark_dispatched",
            effect=by_first_argument({Path("run five"): PersistenceError("disk full"), Path("run seven"): None}),
        )
        removed = self.stub("remove_run")
        self.assertEqual(
            (
                1,
                "SKIP example/app#3 draft\n"
                "FAILED example/app#5 disk full\n"
                "RUN example/app#7 run seven\n"
                "NOTE example/app#7 first note\n"
                "NOTE example/app#7 second note\n"
                "ROLE generic-review generic.md\n"
                "MODEL example/app#7 generic-review opus\n"
                "ROLE security security.md\n"
                "ROLE style style.md\n" + self.runs_line(),
                "",
            ),
            self.run_main("prepare", "--pull", "example/app#3", "--pull", "example/app#5", "--pull", "example/app#7"),
        )
        self.assertEqual([((Path("run five"),), {}), ((Path("run seven"),), {})], dispatched.calls)
        self.assertEqual([((Path("run five"),), {})], removed.calls)

    def test_every_expected_marking_error_is_selector_qualified_and_cleans_up(self) -> None:
        self.stub("prepare", ready("example/app#3", "run three"))
        removed = self.stub("remove_run")
        for error_class in EXPECTED:
            with self.subTest(error=error_class.__name__):
                removed.calls.clear()
                self.stub("mark_dispatched", effect=raising(error_class("boom")))
                self.assertEqual(
                    (1, "FAILED example/app#3 boom\n" + self.runs_line(), ""),
                    self.run_main("prepare", "--pull", "example/app#3"),
                )
                self.assertEqual([((Path("run three"),), {})], removed.calls)

    def test_a_fixture_marking_failure_names_its_directory_and_cleans_up(self) -> None:
        self.stub("prepare_fixture", ready("example/app#3", "run three"))
        self.stub("mark_dispatched", effect=raising(PersistenceError("disk full")))
        removed = self.stub("remove_run")
        self.assertEqual(
            (1, "FAILED fixture dir disk full\n" + self.runs_line(), ""),
            self.run_main("prepare", "--canary", "--fixture", "fixture dir"),
        )
        self.assertEqual([((Path("run three"),), {})], removed.calls)

    def test_an_unexpected_marking_error_removes_its_unpublished_run_and_escapes(self) -> None:
        error = RuntimeError("bug")
        self.stub("prepare", ready("example/app#3", "run three"))
        self.stub("mark_dispatched", effect=raising(error))
        removed = self.stub("remove_run")
        with self.assertRaises(RuntimeError) as caught:
            self.run_main("prepare", "--pull", "example/app#3")
        self.assertIs(error, caught.exception)
        self.assertEqual([((Path("run three"),), {"ignore_errors": True})], removed.calls)

    def test_a_malformed_selector_is_not_a_duplicate(self) -> None:
        prepare = self.stub(
            "prepare", effect=raising(ReviewOperationError("Pull selector must be owner/repository#number"))
        )
        self.assertEqual(
            (
                1,
                "FAILED not-a-pull Pull selector must be owner/repository#number\n"
                "FAILED not-a-pull Pull selector must be owner/repository#number\n" + self.runs_line(),
                "",
            ),
            self.run_main("prepare", "--pull", "not-a-pull", "--pull", "not-a-pull"),
        )
        self.assertEqual(2, len(prepare.calls))

    def test_more_than_four_pull_requests_are_prepared_four_at_a_time_from_the_run_list(self) -> None:
        selectors = [f"example/app#{number}" for number in range(1, 7)]
        prepare = self.stub(
            "prepare", effect=lambda selector, **_: ready(selector, f"run {selector[-1]}", dispatch="inline")
        )
        self.stub("mark_dispatched")
        arguments = [part for selector in selectors[:5] for part in ("--pull", selector)]
        code, out, _ = self.run_main(
            "--config", CONFIG, "prepare", *arguments, "--re-review", selectors[5], "--scope", "full", "--force"
        )
        self.assertEqual(0, code)
        self.assertEqual([f"RUN {selector} run {selector[-1]}" for selector in selectors[:4]], run_lines(out))
        self.assertTrue(out.endswith(self.runs_line(2)))
        common: dict[str, Any] = {"force": True, "config_path": Path(CONFIG)}
        self.assertEqual(
            [prepare_call(selector, **common) for selector in selectors[:4]],
            sorted(prepare.calls, key=lambda call: call[0][0]),
        )
        listed = self.listed()
        self.assertEqual(
            [{"kind": "pull", "target": selectors[4]}, {"kind": "re-review", "target": selectors[5]}],
            listed["pending"],
        )
        self.assertEqual(
            [{"run": f"run {selector[-1]}", "selector": selector, "status": "published"} for selector in selectors[:4]],
            listed["runs"],
        )
        # The next call takes the run list alone: the options are the first call's, and the list grows.
        prepare.calls.clear()
        code, out, _ = self.run_main("prepare", "--runs", str(self.run_list))
        self.assertEqual(0, code)
        self.assertEqual([f"RUN {selector} run {selector[-1]}" for selector in selectors[4:]], run_lines(out))
        self.assertTrue(out.endswith(self.runs_line()))
        self.assertEqual(
            [
                prepare_call(selectors[4], **common),
                prepare_call(selectors[5], re_review=True, scope="full", **common),
            ],
            sorted(prepare.calls, key=lambda call: call[0][0]),
        )
        self.assertEqual([], self.listed()["pending"])
        self.assertEqual(selectors, [entry["selector"] for entry in self.listed()["runs"]])
        # A list with nothing left to prepare prepares nothing.
        prepare.calls.clear()
        self.assertEqual((0, self.runs_line(), ""), self.run_main("prepare", "--runs", str(self.run_list)))
        self.assertEqual([], prepare.calls)

    def test_the_run_list_keeps_a_group_pending_while_it_is_prepared_and_drops_its_failures_after(self) -> None:
        seen: list[list[dict[str, str]]] = []

        def prepare(selector: str, **_: Any) -> dict[str, Any]:
            seen.append(self.listed()["pending"])
            raise GitHubError("gh down")

        self.stub("prepare", effect=prepare)
        arguments = [part for number in range(1, 6) for part in ("--pull", f"example/app#{number}")]
        code, out, _ = self.run_main("prepare", *arguments)
        self.assertEqual(1, code)
        self.assertEqual(
            "".join(f"FAILED example/app#{number} gh down\n" for number in range(1, 5)) + self.runs_line(1), out
        )
        # A call stopped mid-group leaves the group pending, so unfinalized reports it and a later call prepares it.
        every = [{"kind": "pull", "target": f"example/app#{number}"} for number in range(1, 6)]
        self.assertEqual([every] * 4, seen)
        self.assertEqual([], self.listed()["runs"], "a failed pull request publishes no run")
        self.assertEqual(every[4:], self.listed()["pending"], "a failed pull request is reported, not left pending")

    def failing_second_write(self, error: BaseException) -> list[Path]:
        """Make the run list's second write, the first run's record, raise `error`; returns the paths written."""
        real_write = review_io.atomic_write_json
        writes: list[Path] = []

        def write(path: Path, value: Any, **options: Any) -> None:
            writes.append(path)
            if len(writes) == 2:
                raise error
            real_write(path, value, **options)

        self.stub("atomic_write_json", effect=write)
        return writes

    def test_a_run_list_write_that_fails_part_way_leaves_every_unrecorded_pull_request_pending(self) -> None:
        self.stub("prepare", effect=lambda selector, **_: ready(selector, f"run {selector[-1]}"))
        self.stub("mark_dispatched")
        removed = self.stub("remove_run")
        self.failing_second_write(OSError(errno.ENOSPC, "No space left on device", str(self.run_list)))
        code, out, _ = self.run_main("prepare", "--pull", "example/app#1", "--pull", "example/app#2")
        self.assertEqual(1, code)
        # The run that could not be recorded is never printed as ready, and is removed, since no list names it; the
        # RUNS line is still the last, counting what the list holds. OSError names the file by its repr, which doubles
        # each backslash of a Windows path.
        self.assertEqual(
            f"FAILED [Errno 28] No space left on device: {str(self.run_list)!r}\n{self.runs_line(2, unwritten=True)}",
            out,
        )
        # The second run, prepared but never published, is removed too: no list would name it.
        self.assertEqual([((Path("run 1"),), {}), ((Path("run 2"),), {"ignore_errors": True})], removed.calls)
        pending = [{"kind": "pull", "target": "example/app#1"}, {"kind": "pull", "target": "example/app#2"}]
        self.assertEqual((pending, []), (self.listed()["pending"], self.listed()["runs"]))
        self.assertEqual(
            (1, "UNPREPARED example/app#1\nUNPREPARED example/app#2\n", ""),
            self.run_main("unfinalized", "--runs", str(self.run_list)),
        )

    def test_every_run_a_group_prepared_after_a_record_that_failed_is_removed(self) -> None:
        self.stub("prepare", effect=lambda selector, **_: ready(selector, f"run {selector[-1]}"))
        self.stub("mark_dispatched")
        removed = self.stub("remove_run")
        self.failing_second_write(OSError(errno.ENOSPC, "No space left on device"))
        arguments = [part for number in range(1, 4) for part in ("--pull", f"example/app#{number}")]
        code, out, _ = self.run_main("prepare", *arguments)
        self.assertEqual(
            (1, f"FAILED [Errno 28] No space left on device\n{self.runs_line(3, unwritten=True)}"), (code, out)
        )
        self.assertEqual(
            [((Path("run 1"),), {}), *(((Path(f"run {number}"),), {"ignore_errors": True}) for number in (2, 3))],
            removed.calls,
        )

    def test_the_cleanup_after_a_failed_record_passes_over_failed_and_skipped_outcomes(self) -> None:
        # A failed pull request has no result and a skipped one no run: only the two prepared runs are removed, and
        # the record's failure is the one the call ends with.
        def prepare(selector: str, **_: Any) -> dict[str, Any]:
            if selector == "example/app#2":
                raise GitHubError("gh down")
            if selector == "example/app#3":
                return {"status": "skip", "selector": selector, "reason": "already reviewed"}
            return ready(selector, f"run {selector[-1]}")

        self.stub("prepare", effect=prepare)
        self.stub("mark_dispatched")
        removed = self.stub("remove_run")
        self.failing_second_write(OSError(errno.ENOSPC, "No space left on device"))
        arguments = [part for number in range(1, 5) for part in ("--pull", f"example/app#{number}")]
        code, out, _ = self.run_main("prepare", *arguments)
        self.assertEqual(
            (1, f"FAILED [Errno 28] No space left on device\n{self.runs_line(4, unwritten=True)}"), (code, out)
        )
        self.assertEqual([((Path("run 1"),), {}), ((Path("run 4"),), {"ignore_errors": True})], removed.calls)

    def test_a_prepare_of_an_existing_list_leaves_it_unwritten_until_a_run_is_recorded(self) -> None:
        self.stub("prepare", effect=lambda selector, **_: {"status": "skip", "selector": selector, "reason": "x"})
        arguments = [part for number in range(1, 7) for part in ("--pull", f"example/app#{number}")]
        self.assertEqual(0, self.run_main("prepare", *arguments)[0])
        writes = self.failing_second_write(OSError(errno.EACCES, "Permission denied"))
        self.stub("prepare", effect=lambda selector, **_: ready(selector, f"run {selector[-1]}"))
        self.stub("mark_dispatched")
        self.stub("remove_run")
        code, out, _ = self.run_main("prepare", "--runs", str(self.run_list))
        # The first write is the first run's record, which succeeds; the second fails, and RUNS is still printed.
        self.assertEqual(2, len(writes))
        self.assertEqual(1, code)
        self.assertTrue(out.endswith(f"FAILED [Errno 13] Permission denied\n{self.runs_line(1, unwritten=True)}"), out)

    def test_a_call_whose_every_record_write_fails_says_its_list_is_unwritten_so_the_loop_ends(self) -> None:
        # Six pull requests: the first call records four and leaves two pending. Then every write fails: each later
        # call would prepare the same two and record neither, so its RUNS line says the list is unwritten.
        self.stub("prepare", effect=lambda selector, **_: ready(selector, f"run {selector[-1]}"))
        self.stub("mark_dispatched")
        removed = self.stub("remove_run")
        arguments = [part for number in range(1, 7) for part in ("--pull", f"example/app#{number}")]
        code, out, _ = self.run_main("prepare", *arguments)
        self.assertEqual((0, self.runs_line(2)), (code, out[-len(self.runs_line(2)) :]), "a call that writes its list")
        listed = self.listed()

        def refused(path: Path, value: Any, **options: Any) -> None:
            raise OSError(errno.ENOSPC, "No space left on device")

        self.stub("atomic_write_json", effect=refused)
        for call in range(2):
            with self.subTest(call=call):
                code, out, _ = self.run_main("prepare", "--runs", str(self.run_list))
                self.assertEqual(
                    (1, f"FAILED [Errno 28] No space left on device\n{self.runs_line(2, unwritten=True)}"),
                    (code, out),
                )
                self.assertEqual(listed, self.listed())
        self.assertEqual(Path("run 5"), removed.calls[0][0][0], "the run it could not record is removed")

    def test_a_group_that_records_no_run_and_whose_settling_write_fails_says_its_list_is_unwritten(self) -> None:
        # Every pull request of the group fails, so none is recorded, and the write that drops them fails too: the
        # list still holds them as pending, which a later call would meet again.
        self.stub("prepare", effect=lambda selector, **_: (_ for _ in ()).throw(GitHubError("gh down")))
        arguments = [part for number in range(1, 7) for part in ("--pull", f"example/app#{number}")]
        self.assertEqual(1, self.run_main("prepare", *arguments)[0])
        listed = self.listed()
        self.assertEqual(2, len(listed["pending"]))
        writes: list[Path] = []

        def refused(path: Path, value: Any, **options: Any) -> None:
            writes.append(path)
            raise PermissionError(errno.EACCES, "Permission denied")

        self.stub("atomic_write_json", effect=refused)
        code, out, _ = self.run_main("prepare", "--runs", str(self.run_list))
        self.assertEqual([self.run_list], writes)
        failures = "FAILED example/app#5 gh down\nFAILED example/app#6 gh down\nFAILED [Errno 13] Permission denied\n"
        self.assertEqual((1, failures + self.runs_line(2, unwritten=True)), (code, out))
        self.assertEqual(listed, self.listed())

    def test_an_unexpected_error_after_a_run_is_recorded_still_prints_the_runs_line(self) -> None:
        self.stub("prepare", effect=lambda selector, **_: ready(selector, f"run {selector[-1]}"))
        self.stub("remove_run")

        def mark(run: Path) -> None:
            if run == Path("run 2"):
                raise RuntimeError("bug")

        self.stub("mark_dispatched", effect=mark)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(RuntimeError):
            rp.main(["prepare", "--pull", "example/app#1", "--pull", "example/app#2"], services=SERVICES)
        # run_main prints the bug's own FAILED line after this; the list names the recorded run.
        self.assertTrue(out.getvalue().endswith(self.runs_line(1)), out.getvalue())
        self.assertEqual(["example/app#1"], [entry["selector"] for entry in self.listed()["runs"]])

    def test_an_interruption_during_a_record_removes_its_run_and_every_later_one(self) -> None:
        self.stub("prepare", effect=lambda selector, **_: ready(selector, f"run {selector[-1]}"))
        self.stub("mark_dispatched")
        removed = self.stub("remove_run")
        self.failing_second_write(KeyboardInterrupt())
        output = self.interrupted("--pull", "example/app#1", "--pull", "example/app#2")
        self.assertEqual(f"FAILED interrupted\n{self.runs_line(2)}", output)
        self.assertEqual(
            [((Path("run 1"),), {"ignore_errors": True}), ((Path("run 2"),), {"ignore_errors": True})], removed.calls
        )

    def test_a_run_the_list_may_name_is_kept_when_the_list_cannot_be_read_back(self) -> None:
        # The write that failed or was interrupted may have listed the run, and a list nobody can read cannot say so.
        self.stub("prepare", effect=lambda selector, **_: ready(selector, f"run {selector[-1]}"))
        self.stub("mark_dispatched")
        removed = self.stub("remove_run")
        self.stub("load_run_list", effect=raising(review_io.PersistenceError("held")))
        self.failing_second_write(KeyboardInterrupt())
        self.assertEqual(f"FAILED interrupted\n{self.runs_line(1)}", self.interrupted("--pull", "example/app#1"))
        self.failing_second_write(OSError(errno.ENOSPC, "No space left on device"))
        code, out, _ = self.run_main("prepare", "--pull", "example/app#1")
        self.assertEqual(
            (1, f"FAILED [Errno 28] No space left on device\n{self.runs_line(1, unwritten=True)}"), (code, out)
        )
        self.assertEqual([], removed.calls)

    def test_an_unrecorded_run_that_cannot_be_removed_is_named_with_the_write_that_failed(self) -> None:
        self.stub("prepare", effect=lambda selector, **_: ready(selector, f"run {selector[-1]}"))
        self.stub("mark_dispatched")
        self.stub("remove_run", effect=lambda run: (_ for _ in ()).throw(PermissionError(errno.EACCES, "denied")))
        self.failing_second_write(OSError(errno.ENOSPC, "No space left on device"))
        code, out, _ = self.run_main("prepare", "--pull", "example/app#1")
        self.assertEqual(1, code)
        self.assertEqual(
            "FAILED [Errno 28] No space left on device; unrecorded run run 1 could not be removed ([Errno 13] denied); "
            f"inspect or delete it.\n{self.runs_line(1, unwritten=True)}",
            out,
        )

    def test_an_unexpected_error_while_recording_removes_the_run_it_could_not_record_and_escapes(self) -> None:
        self.stub("prepare", effect=lambda selector, **_: ready(selector, f"run {selector[-1]}"))
        self.stub("mark_dispatched")
        removed = self.stub("remove_run")
        error = LookupError("no such key")
        self.failing_second_write(error)
        with self.assertRaises(LookupError) as caught:
            self.run_main("prepare", "--pull", "example/app#1")
        self.assertIs(error, caught.exception)
        self.assertEqual([((Path("run 1"),), {})], removed.calls)

    def test_a_pull_request_whose_preparation_raises_unexpectedly_fails_alone_and_leaves_the_list(self) -> None:
        def prepare(selector: str, **_: Any) -> dict[str, Any]:
            if selector == "example/app#1":
                raise ZeroDivisionError("division by zero")
            return ready(selector, f"run {selector[-1]}")

        self.stub("prepare", effect=prepare)
        self.stub("mark_dispatched")
        code, out, _ = self.run_main("prepare", "--pull", "example/app#1", "--pull", "example/app#2")
        self.assertEqual(1, code)
        self.assertEqual("FAILED example/app#1 ZeroDivisionError: division by zero", out.splitlines()[0])
        self.assertTrue(out.endswith(self.runs_line()), out)
        # It is reported and dropped, so a later call never meets it again and `pending` reaches 0.
        self.assertEqual([], self.listed()["pending"])
        self.assertEqual(["example/app#2"], [entry["selector"] for entry in self.listed()["runs"]])

    def interrupted(self, *arguments: str) -> str:
        """What an interrupted prepare printed; it exits as run_main exits on Ctrl+C."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as raised:
            rp.main(["prepare", *arguments], services=SERVICES)
        self.assertEqual(130, raised.exception.code)
        return out.getvalue()

    def test_a_call_stopped_while_preparing_leaves_its_group_pending_and_each_recorded_run_listed(self) -> None:
        selectors = [f"example/app#{number}" for number in range(1, 9)]
        self.stub("prepare", effect=lambda selector, **_: ready(selector, f"run {selector[-1]}"))
        self.stub("mark_dispatched")
        arguments = [part for selector in selectors for part in ("--pull", selector)]
        code, out, _ = self.run_main("prepare", *arguments)
        self.assertEqual((0, self.runs_line(4)), (code, out[-len(self.runs_line(4)) :]))

        def stopped(selector: str, **_: Any) -> dict[str, Any]:
            raise KeyboardInterrupt

        self.stub("prepare", effect=stopped)
        self.assertEqual(f"FAILED interrupted\n{self.runs_line(4)}", self.interrupted("--runs", str(self.run_list)))
        self.assertEqual([{"kind": "pull", "target": selector} for selector in selectors[4:]], self.listed()["pending"])
        self.assertEqual(selectors[:4], [entry["selector"] for entry in self.listed()["runs"]])
        self.stub("unfinalized_selector")  # the first group's runs are finalized
        self.assertEqual(
            (1, "".join(f"UNPREPARED {selector}\n" for selector in selectors[4:]), ""),
            self.run_main("unfinalized", "--runs", str(self.run_list)),
        )

    def test_a_run_stopped_after_its_record_keeps_the_runs_recorded_before_it(self) -> None:
        self.stub("prepare", effect=lambda selector, **_: ready(selector, f"run {selector[-1]}"))
        marked: list[Path] = []

        def mark(run: Path) -> None:
            marked.append(run)
            if len(marked) == 2:
                raise KeyboardInterrupt

        self.stub("mark_dispatched", effect=mark)
        removed = self.stub("remove_run")
        lines = self.interrupted("--pull", "example/app#1", "--pull", "example/app#2").splitlines()
        self.assertEqual([((Path("run 2"),), {"ignore_errors": True})], removed.calls, "the unpublished run")
        # The recorded run's lines, then the interruption, then the RUNS line, last.
        self.assertEqual("RUN example/app#1 run 1", lines[0])
        self.assertEqual(["FAILED interrupted", self.runs_line(1).rstrip("\n")], lines[-2:])
        self.assertEqual([{"kind": "pull", "target": "example/app#2"}], self.listed()["pending"])
        self.assertEqual([{"run": "run 1", "selector": "example/app#1", "status": "published"}], self.listed()["runs"])

    def test_a_batch_file_is_prepared_in_the_order_enumerate_printed_it(self) -> None:
        batch = self.directory / "batch.json"
        batch.write_text(json.dumps(batch_file(EnumerateTests.BATCH["repositories"])), encoding="utf-8")
        prepare = self.stub(
            "prepare", effect=lambda selector, **_: {"status": "skip", "selector": selector, "reason": "x"}
        )
        code, out, _ = self.run_main("prepare", "--batch", str(batch), "--force", "--host", "codex")
        self.assertEqual(
            (0, "SKIP example/app#3 x\nSKIP example/app#5 x\nSKIP example/lib#7 x\n" + self.runs_line()), (code, out)
        )
        self.assertEqual(
            [
                prepare_call(selector, force=True, host="codex")
                for selector in ("example/app#3", "example/app#5", "example/lib#7")
            ],
            sorted(prepare.calls, key=lambda call: call[0][0]),
        )

    def test_an_empty_batch_writes_an_empty_run_list(self) -> None:
        batch = self.directory / "batch.json"
        batch.write_text(json.dumps(batch_file({})), encoding="utf-8")
        self.assertEqual((0, self.runs_line(), ""), self.run_main("prepare", "--batch", str(batch)))
        self.assertEqual(([], []), (self.listed()["pending"], self.listed()["runs"]))
        self.assertEqual((0, "ALL_FINALIZED\n", ""), self.run_main("unfinalized", "--runs", str(self.run_list)))

    def test_a_batch_file_that_is_not_one_fails_before_any_run_list(self) -> None:
        batch = self.directory / "batch.json"
        for value, reason in (
            # Version 1 recorded no deferred pull requests, so reading one as this version would be a guess.
            ({"schema_version": 1}, f"{batch} is not a review batch file"),
            ({"schema_version": 3}, f"{batch} is not a review batch file"),
            (
                batch_file(
                    {"example/app": {"complete": True, "eligible": [{"number": "3"}], "deferred": [], "listing": None}}
                ),
                "pull.number must be an integer",
            ),
            ({"schema_version": 2, "repositories": {}}, "batch must be an object with field today"),
        ):
            with self.subTest(reason=reason):
                batch.write_text(json.dumps(value), encoding="utf-8")
                code, out, _ = self.run_main("prepare", "--batch", str(batch))
                self.assertEqual(1, code)
                self.assertTrue(out.startswith("FAILED ") and reason in out, out)
                self.assertFalse(self.run_list.exists())

    def test_canary_selectors_are_canaries_of_those_pull_requests(self) -> None:
        prepare = self.stub(
            "prepare", effect=lambda selector, **_: {"status": "skip", "selector": selector, "reason": "x"}
        )
        code, _, _ = self.run_main("prepare", "--canary", "example/app#3", "--canary", "example/lib#7")
        self.assertEqual(0, code)
        self.assertEqual(
            [prepare_call("example/app#3", canary=True), prepare_call("example/lib#7", canary=True)],
            sorted(prepare.calls, key=lambda call: call[0][0]),
        )
        self.assertTrue(self.listed()["options"]["canary"])

    def test_several_fixtures_are_prepared_as_one_run_list(self) -> None:
        directories = [f"fixture {number}" for number in range(1, 6)]
        prepare = self.stub(
            "prepare_fixture", effect=lambda directory, **_: ready("example/app#1", f"run of {directory.name}")
        )
        self.stub("mark_dispatched")
        arguments = [part for directory in directories for part in ("--fixture", directory)]
        code, out, _ = self.run_main("prepare", "--host", "claude-code", "--canary", *arguments)
        self.assertEqual(0, code)
        self.assertEqual([f"RUN example/app#1 run of {directory}" for directory in directories[:4]], run_lines(out))
        self.assertTrue(out.endswith(self.runs_line(1)))
        expected = {"prior": None, "host": "claude-code", "inline": False, "config_path": None, "services": SERVICES}
        self.assertEqual(
            [((Path(directory),), expected) for directory in directories[:4]],
            sorted(prepare.calls, key=lambda call: str(call[0][0])),
        )
        self.assertEqual([{"kind": "fixture", "target": directories[4]}], self.listed()["pending"])
        # Each fixture's run names the fixture it was prepared from, so a later command pairs its report with it.
        self.assertEqual(
            [
                {"run": f"run of {directory}", "selector": "example/app#1", "status": "published", "fixture": directory}
                for directory in directories[:4]
            ],
            self.listed()["runs"],
        )

    def test_a_run_list_that_is_not_one_is_refused(self) -> None:
        cases: list[tuple[Any, str]] = [
            ({"schema_version": 2}, "is not a review run list"),
            ([], "run list must be an object"),
            ({"schema_version": 1, "options": {}, "pending": [], "runs": []}, "run list.options"),
        ]
        for value, reason in cases:
            with self.subTest(reason=reason):
                self.run_list.write_text(json.dumps(value), encoding="utf-8")
                code, out, _ = self.run_main("prepare", "--runs", str(self.run_list))
                self.assertEqual(1, code)
                self.assertTrue(out.startswith("FAILED ") and reason in out, out)
                self.assertTrue(out.endswith(f"\n{self.runs_line(unread=True)}"), out)
                self.assertEqual(value, json.loads(self.run_list.read_text(encoding="utf-8")), "left as it was")

    def last_runs_line_goes_on(self, out: str) -> bool:
        """Whether the skills' prepare loop prepares again after `out`: while the last RUNS line's `pending` is above 0
        and the line ends neither `unwritten` nor `unread`, as review-prs and review-document say."""
        last = [line for line in out.splitlines() if line.startswith("RUNS ")][-1]
        if last.endswith((" unwritten", " unread")):
            return False
        return int(last.rsplit(" pending=", 1)[1]) > 0

    def test_a_run_list_that_cannot_be_read_ends_the_prepare_loop_and_leaves_its_pull_requests_unprepared(
        self,
    ) -> None:
        # Six pull requests: the first call records four and leaves two pending, so the loop goes on. Then the list
        # cannot be read: the call prepares nothing and its RUNS line ends the loop, never the earlier line's pending.
        prepare = self.stub("prepare", effect=lambda selector, **_: ready(selector, f"run {selector[-1]}"))
        self.stub("mark_dispatched")
        arguments = [part for number in range(1, 7) for part in ("--pull", f"example/app#{number}")]
        code, first, _ = self.run_main("prepare", *arguments)
        self.assertEqual((0, True), (code, self.last_runs_line_goes_on(first)))
        held = self.directory / "held.json"
        self.run_list.rename(held)
        self.run_list.mkdir()  # a folder in its place, which no read takes as the list
        prepared = len(prepare.calls)
        code, out, _ = self.run_main("prepare", "--runs", str(self.run_list))
        self.assertEqual(1, code)
        self.assertTrue(out.startswith("FAILED Cannot read valid JSON from "), out)
        self.assertEqual(2, len(out.splitlines()), out)
        self.assertTrue(out.endswith(self.runs_line(unread=True)), out)
        self.assertFalse(self.last_runs_line_goes_on(first + out))
        self.assertEqual(prepared, len(prepare.calls), "nothing is prepared")
        # Nothing reads the list as finished: unfinalized cannot read it either, and says so rather than ALL_FINALIZED.
        code, out, _ = self.run_main("unfinalized", "--runs", str(self.run_list))
        self.assertEqual(1, code)
        self.assertTrue(out.startswith("FAILED ") and "ALL_FINALIZED" not in out, out)
        # The call wrote nothing, so once the list reads again its two pull requests are still pending, reported as
        # UNPREPARED, and the first group's runs as they were.
        self.run_list.rmdir()
        held.rename(self.run_list)
        self.stub("unfinalized_selector")  # the first group's runs are finalized
        self.assertEqual(
            (1, "UNPREPARED example/app#5\nUNPREPARED example/app#6\n", ""),
            self.run_main("unfinalized", "--runs", str(self.run_list)),
        )

    def test_a_run_list_read_that_is_interrupted_or_meets_a_bug_still_ends_the_prepare_loop(self) -> None:
        self.write_list([], [{"kind": "pull", "target": "example/app#1"}])
        prepare = self.stub("prepare")
        self.stub("load_run_list", effect=lambda path: (_ for _ in ()).throw(KeyboardInterrupt()))
        interrupted = self.interrupted("--runs", str(self.run_list))
        self.assertEqual(f"FAILED interrupted\n{self.runs_line(unread=True)}", interrupted)
        self.stub("load_run_list", effect=lambda path: (_ for _ in ()).throw(RuntimeError("bug")))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(RuntimeError):
            rp.main(["prepare", "--runs", str(self.run_list)], services=SERVICES)
        # run_main prints the bug's own FAILED line after this one.
        self.assertEqual(self.runs_line(unread=True), out.getvalue())
        self.assertEqual([], prepare.calls)

    def test_gh_s_long_stderr_reading_the_run_list_is_cut_after_500_characters(self) -> None:
        # Each FAILED line of the prepare loop gives an expected error through failure_reason, as a pull request's does.
        self.write_list([], [{"kind": "pull", "target": "example/app#1"}])
        self.stub("prepare")
        self.stub("load_run_list", effect=raising(GitHubError(LONG_OUTPUT.strip())))
        self.assertEqual(
            (1, f"FAILED {CUT_REASON}\n{self.runs_line(unread=True)}", ""),
            self.run_main("prepare", "--runs", str(self.run_list)),
        )

    def test_gh_s_long_stderr_while_preparing_a_group_is_cut_after_500_characters(self) -> None:
        self.write_list([], [{"kind": "pull", "target": "example/app#1"}])
        self.stub("_prepare_group", effect=raising(GitHubError(LONG_OUTPUT.strip())))
        code, out, _ = self.run_main("prepare", "--runs", str(self.run_list))
        self.assertEqual((1, f"FAILED {CUT_REASON}"), (code, out.splitlines()[0]), out)

    def test_gh_s_long_stderr_while_marking_is_cut_after_500_characters(self) -> None:
        self.stub("prepare", ready("example/app#3", "run three"))
        self.stub("remove_run")
        self.stub("mark_dispatched", effect=raising(GitHubError(LONG_OUTPUT.strip())))
        self.assertEqual(
            (1, f"FAILED example/app#3 {CUT_REASON}\n" + self.runs_line(), ""),
            self.run_main("prepare", "--pull", "example/app#3"),
        )

    def test_a_run_list_inside_a_skills_directory_is_refused(self) -> None:
        self.write_list([])
        holding = self.stub("skills_directory_holding", Path("skills root"), module=review_batches)
        self.assertEqual(
            (
                1,
                f"FAILED {self.run_list} is inside the skills directory skills root; "
                f"pass the run list prepare printed\n{self.runs_line(unread=True)}",
                "",
            ),
            self.run_main("prepare", "--runs", str(self.run_list)),
        )
        self.assertEqual([((self.run_list,), {})], holding.calls)

    def test_usage_errors(self) -> None:
        cases = [
            (AT_LEAST_ONE, ["prepare"]),
            (AT_LEAST_ONE, ["prepare", "--canary", "--force", "--scope", "full"]),
            (AT_LEAST_ONE, ["prepare", "--canary", "--host", "codex", "--inline"]),
            (
                CANARY_ALONE,
                ["prepare", "--canary", "--pull", "example/app#1", "--force"],
            ),
            (
                CANARY_ALONE,
                ["prepare", "--canary", "--re-review", "example/app#1"],
            ),
            (
                CANARY_ALONE,
                ["prepare", "--canary", "example/app#1", "--force"],
            ),
            (
                "example/app#1 is named more than once",
                ["prepare", "--canary", "example/app#1", "--pull", "example/app#1"],
            ),
            (
                "example/app#1 is named more than once",
                ["prepare", "--canary", "example/app#1", "--canary", "example/app#1"],
            ),
            (BATCH_ALONE, ["prepare", "--batch", "batch.json", "--pull", "example/app#1"]),
            (BATCH_ALONE, ["prepare", "--batch", "batch.json", "--re-review", "example/app#1", "--scope", "full"]),
            (BATCH_ALONE, ["prepare", "--batch", "batch.json", "--canary"]),
            (BATCH_ALONE, ["prepare", "--batch", "batch.json", "--canary", "example/app#1"]),
            (BATCH_ALONE, ["prepare", "--batch", "batch.json", "--scope", "full"]),
            (RUNS_ALONE, ["prepare", "--runs", "runs.json", "--pull", "example/app#1"]),
            (RUNS_ALONE, ["prepare", "--runs", "runs.json", "--batch", "batch.json"]),
            (RUNS_ALONE, ["prepare", "--runs", "runs.json", "--host", "codex"]),
            (RUNS_ALONE, ["prepare", "--runs", "runs.json", "--inline"]),
            (RUNS_ALONE, ["prepare", "--runs", "runs.json", "--force"]),
            (RUNS_ALONE, ["prepare", "--runs", "runs.json", "--canary", "--fixture", "fixture"]),
            (
                "--scope is required with --re-review and does not apply to --pull",
                ["prepare", "--re-review", "example/app#1"],
            ),
            (
                "--scope is required with --re-review and does not apply to --pull",
                ["prepare", "--pull", "example/app#1", "--pull", "example/app#1", "--scope", "full"],
            ),
            (
                "example/app#1 is named more than once",
                ["prepare", "--pull", "example/app#1", "--re-review", "example/app#1", "--scope", "auto"],
            ),
            (
                "example/app#1 is named more than once",
                ["prepare", "--pull", "Example/App#1", "--pull", "example/app#1"],
            ),
            (
                "example/app#2 is named more than once",
                ["prepare", "--pull", "example/app#1", "--pull", "example/app#2", "--pull", "example/app#2"],
            ),
        ]
        for message, arguments in cases:
            with self.subTest(arguments=arguments):
                self.assert_usage(message, *arguments)

    def test_a_bare_pull_request_is_listed_as_a_review_the_archive_decides(self) -> None:
        for arguments, pending, options in (
            (["example/app#1"], [("review", "example/app#1")], {}),
            (["https://github.com/example/app/pull/1"], [("review", "example/app#1")], {}),
            (["https://GitHub.com/example/app/pull/1/"], [("review", "example/app#1")], {}),
            (["example/app#1", "--scope", "full"], [("review", "example/app#1")], {"scope": "full"}),
            (["example/app#1", "--force"], [("review", "example/app#1")], {"force": True}),
            (["example/app#1", "--fresh"], [("pull", "example/app#1")], {}),
            (["example/app#1", "--canary"], [("pull", "example/app#1")], {"canary": True}),
            (["--canary", "https://github.com/example/app/pull/1"], [("pull", "example/app#1")], {"canary": True}),
            (
                ["--re-review", "https://github.com/example/app/pull/1", "--scope", "full"],
                [("re-review", "example/app#1")],
                {"scope": "full"},
            ),
            (
                ["--canary", "example/app#1", "example/app#2"],
                [("pull", "example/app#2"), ("pull", "example/app#1")],
                {"canary": True},
            ),
            (
                ["example/app#1", "--pull", "example/app#2", "--re-review", "example/app#3", "--scope", "auto"],
                [("review", "example/app#1"), ("pull", "example/app#2"), ("re-review", "example/app#3")],
                {"scope": "auto"},
            ),
        ):
            with self.subTest(arguments=arguments):
                parser = rp._build_parser()
                args = parser.parse_args(["prepare", *arguments])
                rp._check_prepare(parser, args)
                listed = rp._first_run_list(args)
                self.assertEqual([{"kind": kind, "target": target} for kind, target in pending], listed["pending"])
                given = {"scope": None, "force": False, "canary": False, **options}
                self.assertEqual(given, {name: listed["options"][name] for name in given})

    def test_a_bare_pull_request_is_prepared_by_what_the_archive_holds_with_the_scope_given(self) -> None:
        for arguments, expected in (
            ([], {"follow": True}),
            (["--scope", "full"], {"follow": True, "scope": "full"}),
            (["--force"], {"follow": True, "force": True}),
            (["--fresh"], {}),
        ):
            with self.subTest(arguments=arguments):
                prepare = self.stub("prepare", {"status": "skip", "selector": "example/app#1", "reason": "reviewed"})
                code, _, _ = self.run_main("prepare", "example/app#1", *arguments)
                self.assertEqual(0, code)
                self.assertEqual([prepare_call("example/app#1", **expected)], prepare.calls)

    def test_a_run_list_written_before_the_review_kind_still_reads(self) -> None:
        older = {
            "schema_version": 1,
            "options": {
                "config": None,
                "host": None,
                "inline": False,
                "force": False,
                "canary": False,
                "scope": "auto",
                "prior": None,
            },
            "pending": [
                {"kind": "pull", "target": "example/app#1"},
                {"kind": "re-review", "target": "example/app#2"},
                {"kind": "fixture", "target": "fixture"},
            ],
            "runs": [],
        }
        self.run_list.write_text(json.dumps(older), encoding="utf-8")
        self.assertEqual(older, review_batches.load_run_list(self.run_list))

    def test_usage_errors_of_a_bare_pull_request(self) -> None:
        for message, arguments in (
            (BATCH_ALONE, ["example/app#1", "--batch", "batch.json"]),
            (RUNS_ALONE, ["example/app#1", "--runs", "runs.json"]),
            (RUNS_ALONE, ["--fresh", "--runs", "runs.json"]),
            (BATCH_ALONE, ["--fresh", "--batch", "batch.json"]),
            (CANARY_ALONE, ["example/app#1", "--canary", "--scope", "full"]),
            (CANARY_ALONE, ["example/app#1", "--canary", "--fresh"]),
            ("--fresh starts a first review, so it takes no --scope", ["example/app#1", "--fresh", "--scope", "full"]),
            ("--fresh takes a pull request given with no option", ["--pull", "example/app#1", "--fresh"]),
            (
                "example/app#1 is named more than once",
                ["example/app#1", "--pull", "https://github.com/example/app/pull/1"],
            ),
            (
                "argument pull-request: https://github.com/example/app/issues/1 is not a pull request URL; name one as "
                "https://github.com/<owner>/<repo>/pull/<number>",
                ["https://github.com/example/app/issues/1"],
            ),
        ):
            with self.subTest(arguments=arguments):
                self.assert_usage(message, "prepare", *arguments)

    def test_fixture_usage_errors(self) -> None:
        only = "--fixture takes --canary, and --prior for a re-review, and no other selector"
        paired = "a bare --re-review is given once, with --prior"
        elsewhere = "--prior and a bare --re-review are taken only with --fixture"
        fixture = ["prepare", "--fixture", "fixture"]
        cases = [
            (only, fixture),
            (only, [*fixture, "--canary", "--pull", "example/app#1"]),
            (only, [*fixture, "--canary", "--re-review", "example/app#1", "--prior", "prior.json"]),
            (only, [*fixture, "--canary", "--re-review", "--prior", "prior.json", "--scope", "full"]),
            (only, [*fixture, "--canary", "--force"]),
            (paired, [*fixture, "--canary", "--re-review"]),
            (only, [*fixture, "--canary", "--fresh"]),
            (only, [*fixture, "example/app#1", "--canary"]),
            (paired, [*fixture, "--canary", "--re-review", "--re-review", "--prior", "prior.json"]),
            (only, [*fixture, "--canary", "example/app#1"]),
            (only, [*fixture, "--canary", "--batch", "batch.json"]),
            (
                "--prior takes one --fixture",
                [*fixture, "--canary", "--fixture", "other", "--re-review", "--prior", "prior.json"],
            ),
            (elsewhere, ["prepare", "--canary", "--pull", "example/app#1", "--prior", "prior.json"]),
            (elsewhere, ["prepare", "--re-review", "--scope", "full"]),
        ]
        for message, arguments in cases:
            with self.subTest(arguments=arguments):
                self.assert_usage(message, *arguments)

    def test_choices_are_enforced_by_argparse(self) -> None:
        self.assertIn(
            "argument --scope: invalid choice: 'everything'",
            self.usage_error("prepare", "--re-review", "example/app#1", "--scope", "everything"),
        )
        self.assertIn(
            "argument --host: invalid choice: 'vim'",
            self.usage_error("prepare", "--pull", "example/app#1", "--host", "vim"),
        )


class ResultCommandTests(MainCase):
    def test_validate_result(self) -> None:
        for answer, expected in (
            ("bad json", (1, "INVALID bad json\n", "")),
            (None, (0, "VALID\n", "")),
            ("", (0, "VALID\n", "")),
        ):
            with self.subTest(answer=answer):
                stub = self.stub("validate_result", answer)
                self.assertEqual(
                    expected, self.run_main("validate-result", "--run", "run one", "--role", "generic-review")
                )
                self.assertEqual([((Path("run one"), "generic-review", 0), {})], stub.calls)

    def test_validate_result_passes_the_attempt_a_retry_s_self_check_names(self) -> None:
        stub = self.stub("validate_result", None)
        self.assertEqual(
            (0, "VALID\n", ""),
            self.run_main("validate-result", "--run", "run one", "--role", "generic-review", "--attempt", "1"),
        )
        self.assertEqual([((Path("run one"), "generic-review", 1), {})], stub.calls)

    def test_workflow_prints_the_script_between_markers(self) -> None:
        stub = self.stub("workflow_script", (Path("flow.js"), "line one\nline two\n", 3))
        self.assertEqual(
            (0, "WORKFLOW flow.js roles=3\nBEGIN_WORKFLOW_SCRIPT\nline one\nline two\nEND_WORKFLOW_SCRIPT\n", ""),
            self.run_main("workflow", "--run", "run one", "--run", "run two"),
        )
        self.assertEqual([(([Path("run one"), Path("run two")],), {})], stub.calls)

    def test_workflow_text_is_printed_without_an_added_newline(self) -> None:
        self.stub("workflow_script", (Path("flow.js"), "text", 1))
        self.assertEqual(
            (0, "WORKFLOW flow.js roles=1\nBEGIN_WORKFLOW_SCRIPT\ntextEND_WORKFLOW_SCRIPT\n", ""),
            self.run_main("workflow", "--run", "run one"),
        )


class WaitTests(MainCase):
    PROGRESS: ClassVar[list[tuple[str, dict[str, tuple[str, int]]]]] = [
        ("example/app#3", {"generic-review": ("ready", 10), "security": ("running", 42)}),
        ("example/app#5", {"generic-review": ("ready", 5)}),
        ("example/app#7", {}),
        ("example/app#9", {"generic-review": ("overdue", 3700), "security": ("ready", 8)}),
    ]

    def test_wait_reviewers_with_failures(self) -> None:
        stub = self.stub("wait_for_reviewers", (self.PROGRESS, {Path("run x"): "not prepared"}))
        self.assertEqual(
            (
                1,
                "FAILED run x not prepared\n"
                "RUNNING example/app#3 security 42s\n"
                "READY example/app#5\n"
                "READY example/app#7\n"
                "OVERDUE example/app#9 generic-review 3700s\n",
                "",
            ),
            self.run_main("wait-reviewers", "--run", "run one", "--run", "run two", "--timeout", "120"),
        )
        self.assertEqual([(([Path("run one"), Path("run two")], 120, SERVICES), {})], stub.calls)

    def test_wait_reviewers_running_is_not_a_failure(self) -> None:
        self.stub("wait_for_reviewers", (self.PROGRESS[:1], {}))
        self.assertEqual(
            (0, "RUNNING example/app#3 security 42s\n", ""),
            self.run_main("wait-reviewers", "--run", "run one", "--timeout", "1"),
        )

    def test_dispatch(self) -> None:
        stub = self.stub("dispatch_copilot", Path("host.log"))
        self.assertEqual((0, "STARTED host.log\n", ""), self.run_main("dispatch", "--run", "run one"))
        self.assertEqual([((Path("run one"), SERVICES), {})], stub.calls)

    def test_host(self) -> None:
        stub = self.stub("run_host", "completed")
        self.assertEqual(
            (0, "OUTCOME completed\n", ""), self.run_main("host", "--run", "run one", "--token", "a token")
        )
        self.assertEqual([((Path("run one"), "a token", SERVICES), {})], stub.calls)

    def test_wait(self) -> None:
        for answer, expected in (
            ((None, 12), (0, "RUNNING 12s\n", "")),
            ((Path("result.json"), 30), (0, "DISPATCHED result.json\n", "")),
        ):
            with self.subTest(answer=answer):
                stub = self.stub("wait_for_host", answer)
                self.assertEqual(expected, self.run_main("wait", "--run", "run one", "--timeout", "300"))
                self.assertEqual([((Path("run one"), 300, SERVICES), {})], stub.calls)

    def test_timeout_bounds(self) -> None:
        for command in (["wait", "--run", "run one"], ["wait-reviewers", "--run", "run one"]):
            for value in ("0", "301", "x", "1_0", " 30", chr(0x0663)):
                with self.subTest(command=command[0], value=ascii(value)):
                    self.assert_usage(
                        f"argument --timeout: must be a whole number from 1 to 300 in ASCII digits, not {value!r}",
                        *command,
                        f"--timeout={value}",
                    )


class RunListTests(MainCase):
    def test_unfinalized(self) -> None:
        stub = self.stub(
            "unfinalized_selector",
            effect=by_first_argument(
                {Path("run a"): "example/app#3", Path("run b"): None, Path("run c"): RecordError("broken run")}
            ),
        )
        self.assertEqual(
            (1, f"UNFINALIZED example/app#3 {Path('run a').resolve()}\nFAILED run c broken run\n", ""),
            self.run_main("unfinalized", "--run", "run a", "--run", "run b", "--run", "run c"),
        )
        self.assertEqual([((Path("run a"),), {}), ((Path("run b"),), {}), ((Path("run c"),), {})], stub.calls)

    def test_gh_s_long_stderr_on_a_run_s_failed_line_is_cut_after_500_characters(self) -> None:
        failing = raising(GitHubError(LONG_OUTPUT.strip()))
        for command, name in (
            ("unfinalized", "unfinalized_selector"),
            ("check", "check_run"),
            ("finalize", "finalize"),
        ):
            with self.subTest(command=command):
                self.stub(name, effect=failing)
                self.assertEqual((1, f"FAILED run a {CUT_REASON}\n", ""), self.run_main(command, "--run", "run a"))

    def test_unfinalized_outcomes(self) -> None:
        cases: list[tuple[dict[Path, Any], tuple[int, str, str]]] = [
            ({Path("run a"): None, Path("run b"): None}, (0, "ALL_FINALIZED\n", "")),
            (
                {Path("run a"): "example/app#3", Path("run b"): None},
                (1, f"UNFINALIZED example/app#3 {Path('run a').resolve()}\n", ""),
            ),
            ({Path("run a"): None, Path("run b"): StateError("gone")}, (1, "FAILED run b gone\n", "")),
        ]
        for outcomes, expected in cases:
            with self.subTest(outcomes=outcomes):
                self.stub("unfinalized_selector", effect=by_first_argument(outcomes))
                self.assertEqual(expected, self.run_main("unfinalized", "--run", "run a", "--run", "run b"))

    def test_check(self) -> None:
        stub = self.stub(
            "check_run",
            effect=by_first_argument(
                {
                    Path("run a"): {
                        "selector": "example/app#3",
                        "runtime": "codex",
                        "retry": [
                            {"id": "generic-review", "prompt_file": "generic.md", "model": "opus", "effort": None},
                            {"id": "security", "prompt_file": "security.md", "effort": "low"},
                        ],
                        "errors": {"generic-review": "bad json", "security": "missing", "style": "gave up"},
                        "failed": {"style": "gave up"},
                        "running": {"perf": 15},
                    },
                    Path("run b"): {
                        "selector": "example/app#5",
                        "retry": [],
                        "errors": {},
                        "failed": {},
                        "running": {},
                    },
                    Path("run c"): GitHubError("gh down"),
                }
            ),
        )
        self.assertEqual(
            (
                1,
                "RETRY example/app#3 generic-review generic.md bad json\n"
                "MODEL example/app#3 generic-review opus\n"
                "RETRY example/app#3 security security.md missing\n"
                "EFFORT example/app#3 security low\n"
                "FAILED example/app#3 style gave up\n"
                "RUNNING example/app#3 perf 15s\n"
                "ALL_VALID example/app#5\n"
                "FAILED run c gh down\n",
                "",
            ),
            self.run_main("check", "--run", "run a", "--run", "run b", "--run", "run c"),
        )
        self.assertEqual(
            [((Path(f"run {name}"), SERVICES), {}) for name in "abc"],
            stub.calls,
        )

    def test_check_exit_codes(self) -> None:
        role = {"id": "security", "prompt_file": "security.md"}
        cases: list[tuple[dict[str, Any], tuple[int, str]]] = [
            ({"retry": [], "errors": {}, "failed": {}, "running": {"perf": 3}}, (0, "RUNNING example/app#3 perf 3s\n")),
            (
                {"retry": [role], "errors": {"security": "bad"}, "failed": {}, "running": {}},
                (1, "RETRY example/app#3 security security.md bad\n"),
            ),
            (
                {"retry": [], "errors": {"security": "bad"}, "failed": {"security": "bad"}, "running": {}},
                (1, "FAILED example/app#3 security bad\n"),
            ),
            ({"retry": [], "errors": {"security": "bad"}, "failed": {}, "running": {}}, (0, "")),
        ]
        for outcome, (code, out) in cases:
            with self.subTest(outcome=outcome):
                self.stub("check_run", {"selector": "example/app#3", "runtime": "claude-code", **outcome})
                self.assertEqual((code, out, ""), self.run_main("check", "--run", "run a"))

    def test_finalize(self) -> None:
        stub = self.stub(
            "finalize",
            effect=finalizing(
                {
                    Path("run a"): {
                        "selector": "example/app#3",
                        "notes": ["first note"],
                        "canary_root": None,
                        "hashes": {},
                        "verdict": "approve",
                        "new": 2,
                        "open": 2,
                        "unverified": 0,
                        "flagged": 0,
                        "addressed": 0,
                        "noted": 0,
                        "diff": "full",
                        "markdown": "review.md",
                    },
                    Path("run b"): {
                        "selector": "example/app#5",
                        "notes": [],
                        "canary_root": "canary root",
                        "hashes": {"record.json": "d1", "review.md": "d2"},
                        "stats": ["snapshot source=checkout files=2", "reviewer generic files_read=unknown"],
                        "verdict": "request-changes",
                        "new": 0,
                        "open": 4,
                        "unverified": 2,
                        "flagged": 1,
                        "addressed": 1,
                        "noted": 3,
                        "diff": "partial",
                        "markdown": "canary.md",
                    },
                    Path("run c"): StateError("state locked"),
                }
            ),
        )
        self.assertEqual(
            (
                1,
                "NOTE example/app#3 first note\n"
                "RECORDED example/app#3 verdict=approve new=2 open=2 unverified=0 "
                "flagged=0 addressed=0 noted=0 diff=full review.md\n"
                "CANARY example/app#5 canary root\n"
                "SHA256 d1 record.json\n"
                "SHA256 d2 review.md\n"
                "STATS example/app#5 snapshot source=checkout files=2\n"
                "STATS example/app#5 reviewer generic files_read=unknown\n"
                "RECORDED example/app#5 verdict=request-changes new=0 open=4 unverified=2 "
                "flagged=1 addressed=1 noted=3 diff=partial "
                "canary.md\n"
                "FAILED run c state locked\n",
                "",
            ),
            self.run_main("finalize", "--run", "run a", "--run", "run b", "--run", "run c"),
        )
        self.assertEqual(
            [((Path(f"run {name}"), SERVICES), {"recorded": None}) for name in "abc"],
            [(call[0][:2], call[1]) for call in stub.calls],
        )

    def test_finalize_success_exits_0(self) -> None:
        self.stub(
            "finalize",
            effect=finalizing(
                {
                    Path("run a"): {
                        "selector": "example/app#3",
                        "notes": [],
                        "canary_root": "",
                        "hashes": {"ignored.json": "d1"},
                        "verdict": "approve",
                        "new": 0,
                        "open": 0,
                        "unverified": 0,
                        "flagged": 0,
                        "addressed": 0,
                        "noted": 0,
                        "diff": "full",
                        "markdown": "review.md",
                    }
                }
            ),
        )
        self.assertEqual(
            (
                0,
                "RECORDED example/app#3 verdict=approve new=0 open=0 unverified=0 "
                "flagged=0 addressed=0 noted=0 diff=full review.md\n",
                "",
            ),
            self.run_main("finalize", "--run", "run a"),
        )

    def test_every_expected_error_fails_only_its_run(self) -> None:
        commands = {
            "check": (
                "check_run",
                {"selector": "example/app#3", "retry": [], "errors": {}, "failed": {}, "running": {}},
            ),
            "finalize": (
                "finalize",
                {
                    "selector": "example/app#3",
                    "notes": [],
                    "canary_root": None,
                    "hashes": {},
                    "verdict": "approve",
                    "new": 0,
                    "open": 0,
                    "unverified": 0,
                    "flagged": 0,
                    "addressed": 0,
                    "noted": 0,
                    "diff": "full",
                    "markdown": "review.md",
                },
            ),
            "unfinalized": ("unfinalized_selector", None),
        }
        second = {
            "check": "ALL_VALID example/app#3\n",
            "finalize": (
                "RECORDED example/app#3 verdict=approve new=0 open=0 unverified=0 "
                "flagged=0 addressed=0 noted=0 diff=full review.md\n"
            ),
            "unfinalized": "",
        }
        for command, (name, success) in commands.items():
            for error_class in EXPECTED:
                with self.subTest(command=command, error=error_class.__name__):
                    answering = finalizing if command == "finalize" else by_first_argument
                    self.stub(name, effect=answering({Path("run a"): error_class("boom"), Path("run b"): success}))
                    self.assertEqual(
                        (1, f"FAILED run a boom\n{second[command]}", ""),
                        self.run_main(command, "--run", "run a", "--run", "run b"),
                    )

    def test_an_unexpected_error_in_a_run_escapes(self) -> None:
        for command, name in (
            ("check", "check_run"),
            ("finalize", "finalize"),
            ("unfinalized", "unfinalized_selector"),
        ):
            with self.subTest(command=command):
                error = KeyError("bug")
                self.stub(name, effect=raising(error))
                with self.assertRaises(KeyError) as caught:
                    self.run_main(command, "--run", "run a", "--run", "run b")
                self.assertIs(error, caught.exception)


class RunListCommandTests(RunListCase):
    """The commands that take a run list: which listed runs each works on, and the statuses it records."""

    def test_check_works_on_the_published_runs_and_records_what_it_found(self) -> None:
        self.write_list(
            [
                ("run a", "published"),
                ("run b", "valid"),
                ("run c", "failed"),
                ("run d", "published"),
                ("run e", "published"),
                ("run f", "recorded"),
                ("run g", "published"),
                ("run h", "published"),
            ]
        )
        valid: dict[str, Any] = {"retry": [], "errors": {}, "failed": {}, "running": {}}
        stub = self.stub(
            "check_run",
            effect=by_first_argument(
                {
                    Path("run a"): {"selector": "example/app#1", **valid},
                    Path("run d"): {
                        "selector": "example/app#4",
                        "retry": [],
                        "errors": {"x": "bad"},
                        "failed": {"x": "bad"},
                        "running": {},
                    },
                    Path("run e"): {
                        "selector": "example/app#5",
                        "runtime": "claude-code",
                        "retry": [{"id": "x", "prompt_file": "x.md", "effort": "high"}],
                        "errors": {"x": "bad"},
                        "failed": {},
                        "running": {},
                    },
                    Path("run g"): {
                        "selector": "example/app#7",
                        "retry": [],
                        "errors": {},
                        "failed": {},
                        "running": {"x": 4},
                    },
                    Path("run h"): review_run.PipelineError("run h is not a prepared review run"),
                }
            ),
        )
        self.assertEqual(
            (
                1,
                "ALL_VALID example/app#1\n"
                "FAILED example/app#4 x bad\n"
                "RETRY example/app#5 x x.md bad\n"
                "EFFORT example/app#5 x high\n"
                "RUNNING example/app#7 x 4s\n"
                "FAILED run h run h is not a prepared review run\n",
                "",
            ),
            self.run_main("check", "--runs", str(self.run_list)),
        )
        self.assertEqual([Path(f"run {name}") for name in "adegh"], [call[0][0] for call in stub.calls])
        self.assertEqual(
            ["valid", "valid", "failed", "failed", "published", "recorded", "published", "failed"], self.statuses()
        )

    def test_finalize_works_on_the_runs_check_accepted(self) -> None:
        self.write_list([("run a", "valid"), ("run b", "published"), ("run c", "valid"), ("run d", "failed")])
        recorded: dict[str, Any] = {
            "selector": "example/app#1",
            "notes": [],
            "canary_root": None,
            "hashes": {},
            "verdict": "approve",
            "new": 0,
            "open": 0,
            "unverified": 0,
            "flagged": 0,
            "addressed": 0,
            "noted": 0,
            "diff": "full",
            "markdown": "review.md",
        }
        stub = self.stub(
            "finalize", effect=finalizing({Path("run a"): recorded, Path("run c"): StateError("state locked")})
        )
        self.assertEqual(
            (
                1,
                "RECORDED example/app#1 verdict=approve new=0 open=0 unverified=0 "
                "flagged=0 addressed=0 noted=0 diff=full review.md\n"
                "FAILED run c state locked\n",
                "",
            ),
            self.run_main("finalize", "--runs", str(self.run_list)),
        )
        self.assertEqual([Path("run a"), Path("run c")], [call[0][0] for call in stub.calls])
        self.assertEqual(["recorded", "published", "failed", "failed"], self.statuses())
        # The run it recorded names its report; no other run names one.
        self.assertEqual(["review.md", None, None, None], [entry.get("report") for entry in self.listed()["runs"]])

    def test_every_command_reads_a_run_list_with_or_without_each_runs_optional_fields(self) -> None:
        """A run list written before prepare and finalize named a run's fixture, report, and record hash reads as one
        that names them: every command that takes one works on the same runs and prints the same lines."""
        valid: dict[str, Any] = {"selector": "example/app#1", "retry": [], "errors": {}, "failed": {}, "running": {}}
        recorded: dict[str, Any] = {
            "selector": "example/app#1",
            "notes": [],
            "canary_root": None,
            "hashes": {},
            "verdict": "approve",
            "new": 0,
            "open": 0,
            "unverified": 0,
            "flagged": 0,
            "addressed": 0,
            "noted": 0,
            "diff": "full",
            "markdown": "review 1.md",
        }
        self.stub("check_run", valid)
        self.stub("finalize", effect=finalizing({Path("run a"): recorded}))
        self.stub("unfinalized_selector", None)
        self.stub("worked_by_subagents", True)
        self.stub("workflow_script", (Path("flow.js"), "text\n", 1))
        self.stub("wait_for_reviewers", ([], {}))
        self.stub("prepare_fixture", effect=lambda directory, **_: ready("example/app#3", "run c"))
        self.stub("mark_dispatched")
        commands = (["workflow"], ["wait-reviewers", "--timeout", "5"], ["check"], ["finalize"], ["unfinalized"])
        outcomes: dict[bool, list[tuple[int, str, str]]] = {}
        for named in (False, True):
            self.write_list(
                [("run a", "published"), ("run b", "recorded")],
                pending=[{"kind": "fixture", "target": "fixture 3"}],
                named=named,
            )
            outcomes[named] = [self.run_main(*command, "--runs", str(self.run_list)) for command in commands]
            outcomes[named].append(self.run_main("prepare", "--runs", str(self.run_list)))
            # The fields each list held stay, and the run finalize recorded and the run prepare added name theirs.
            self.assertEqual(
                [
                    ("fixture 1" if named else None, "review 1.md", "0" * 64),
                    ("fixture 2", "review 2.md", "2" * 64) if named else (None, None, None),
                    ("fixture 3", None, None),
                ],
                [
                    tuple(entry.get(field) for field in ("fixture", "report", "record_sha256"))
                    for entry in self.listed()["runs"]
                ],
            )
        self.assertEqual(outcomes[False], outcomes[True])
        self.assertEqual(
            [
                "ALL_VALID example/app#1\n",
                "RECORDED example/app#1 verdict=approve new=0 open=0 unverified=0 "
                "flagged=0 addressed=0 noted=0 diff=full review 1.md\n",
                "UNPREPARED fixture 3\n",
            ],
            [outcomes[True][index][1] for index in (2, 3, 4)],
        )

    def test_a_listed_runs_optional_fields_are_each_held_to_their_form_and_no_other_field_is_taken(self) -> None:
        for field, value, reason in (
            ("fixture", 3, "run list.runs[0].fixture must be"),
            ("report", None, "run list.runs[0].report must be"),
            ("report", "a\nb", "run list.runs[0].report must be"),
            ("record_sha256", None, "run list.runs[0].record_sha256 must be"),
            ("record_sha256", "a" * 63, "run list.runs[0].record_sha256 must be"),
            ("record_sha256", "A" * 64, "run list.runs[0].record_sha256 must be"),
            ("prompt", "x", "run list.runs[0] must be an object of known fields"),
        ):
            with self.subTest(field=field, value=value):
                self.write_list([("run a", "published")])
                listed = self.listed()
                listed["runs"][0][field] = value
                self.run_list.write_text(json.dumps(listed), encoding="utf-8")
                code, out, _ = self.run_main("unfinalized", "--runs", str(self.run_list))
                self.assertEqual(1, code)
                self.assertTrue(out.startswith(f"FAILED {reason}"), out)

    def test_unfinalized_names_every_listed_run_and_every_pull_request_never_prepared(self) -> None:
        self.write_list(
            [("run a", "recorded"), ("run b", "failed"), ("run c", "published")],
            pending=[{"kind": "pull", "target": "example/app#9"}, {"kind": "fixture", "target": "fixture dir"}],
        )
        stub = self.stub(
            "unfinalized_selector",
            effect=by_first_argument({Path("run b"): "example/app#2", Path("run c"): None}),
        )
        self.assertEqual(
            (
                1,
                f"UNFINALIZED example/app#2 {Path('run b').resolve()}\n"
                "UNPREPARED example/app#9\n"
                "UNPREPARED fixture dir\n",
                "",
            ),
            self.run_main("unfinalized", "--runs", str(self.run_list)),
        )
        # The list itself says a run is recorded, whatever a finalize stopped after it left of the run's folder.
        self.assertEqual([Path("run b"), Path("run c")], [call[0][0] for call in stub.calls])

    def test_unfinalized_over_an_empty_run_list_is_all_finalized(self) -> None:
        self.write_list([])
        self.assertEqual((0, "ALL_FINALIZED\n", ""), self.run_main("unfinalized", "--runs", str(self.run_list)))

    def test_a_listed_directory_that_is_not_a_prepared_run_fails_alone(self) -> None:
        self.stub("unfinalized_selector", effect=UNFINALIZED_SELECTOR)
        stray = self.directory / "not a run"
        stray.mkdir()
        gone = self.directory / "recorded run"
        self.write_list([(str(stray), "published"), (str(gone), "recorded")])
        code, out, _ = self.run_main("unfinalized", "--runs", str(self.run_list))
        self.assertEqual(1, code)
        self.assertEqual(1, len(out.splitlines()), out)
        self.assertTrue(out.startswith(f"FAILED {stray} "), out)

    def test_a_malformed_run_list_fails_every_command_that_reads_it(self) -> None:
        self.write_list([("run a", "published")])
        value = self.listed()
        value["runs"][0]["status"] = "done"
        self.run_list.write_text(json.dumps(value), encoding="utf-8")
        for arguments in (["check"], ["finalize"], ["unfinalized"], ["workflow"], ["wait-reviewers", "--timeout", "5"]):
            with self.subTest(command=arguments[0]):
                code, out, _ = self.run_main(*arguments, "--runs", str(self.run_list))
                self.assertEqual(1, code)
                self.assertTrue(out.startswith("FAILED run list.runs[0].status must be one of"), out)

    def test_workflow_and_wait_reviewers_take_the_published_runs_started_as_subagents(self) -> None:
        self.write_list([("run a", "published"), ("run b", "published"), ("run c", "valid"), ("run d", "published")])
        self.stub(
            "worked_by_subagents",
            effect=by_first_argument({Path("run a"): True, Path("run b"): False, Path("run d"): True}),
        )
        workflow = self.stub("workflow_script", (Path("flow.js"), "text\n", 2))
        self.assertEqual(
            (0, "WORKFLOW flow.js roles=2\nBEGIN_WORKFLOW_SCRIPT\ntext\nEND_WORKFLOW_SCRIPT\n", ""),
            self.run_main("workflow", "--runs", str(self.run_list)),
        )
        self.assertEqual([(([Path("run a"), Path("run d")],), {})], workflow.calls)
        waited = self.stub("wait_for_reviewers", ([], {}))
        self.assertEqual((0, "", ""), self.run_main("wait-reviewers", "--runs", str(self.run_list), "--timeout", "5"))
        self.assertEqual([(([Path("run a"), Path("run d")], 5, SERVICES), {})], waited.calls)

    def test_workflow_with_no_run_started_as_subagents_prints_none(self) -> None:
        self.write_list([("run a", "published"), ("run b", "valid")])
        self.stub("worked_by_subagents", False)
        self.assertEqual((0, "WORKFLOW none\n", ""), self.run_main("workflow", "--runs", str(self.run_list)))

    def test_a_run_list_and_run_directories_exclude_each_other(self) -> None:
        for command in ("workflow", "check", "finalize", "unfinalized"):
            with self.subTest(command=command):
                self.assert_usage(
                    "argument --runs: not allowed with argument --run",
                    command,
                    "--run",
                    "run a",
                    "--runs",
                    "runs.json",
                )

    def test_worked_by_subagents_reads_the_run(self) -> None:
        self.stub("worked_by_subagents", effect=WORKED_BY_SUBAGENTS)
        cases = {"subagents": True, "inline": False, "copilot-host": False}
        for dispatch, expected in cases.items():
            with self.subTest(dispatch=dispatch):
                run = self.directory / dispatch
                run.mkdir()
                (run / review_run.RUN_FILE).write_text(
                    json.dumps(prepared_state(dispatch=dispatch)),
                    encoding="utf-8",
                )
                self.assertIs(expected, review_batches.worked_by_subagents(run))
        self.assertTrue(
            review_batches.worked_by_subagents(self.directory / "missing"), "the command it was listed for reports it"
        )


class AdvanceTests(MainCase):
    def test_advance(self) -> None:
        stub = self.stub(
            "advance_watermarks",
            {
                "example/app": review_batches.WatermarkChange("moved", "2026-01-01", "2026-02-01"),
                "example/lib": review_batches.WatermarkChange("failed", "2026-01-01", None),
                "example/web": review_batches.WatermarkChange("held", "2026-03-01", "2026-03-01"),
                "example/new": review_batches.WatermarkChange("failed", None, None),
            },
        )
        self.assertEqual(
            (
                0,
                "WATERMARK example/app 2026-01-01 -> 2026-02-01\n"
                "WATERMARK example/lib unchanged: enumeration failed\n"
                "WATERMARK example/web unchanged: the state holds 2026-03-01\n"
                "WATERMARK example/new unchanged: enumeration failed\n",
                "",
            ),
            self.run_main("--config", CONFIG, "advance", "--batch", "batch.json"),
        )
        self.assertEqual([((Path("batch.json"),), {"config_path": Path(CONFIG), "services": SERVICES})], stub.calls)

    def test_advance_with_nothing_to_move(self) -> None:
        stub = self.stub("advance_watermarks", {})
        self.assertEqual((0, "", ""), self.run_main("advance", "--batch", "batch.json"))
        self.assertEqual([((Path("batch.json"),), {"config_path": None, "services": SERVICES})], stub.calls)


# Each subcommand whose work can raise outside a per-item catch, with the stub that raises and a stub set that
# lets the call reach it.
TOP_LEVEL: list[tuple[str, list[str], str, dict[str, Any]]] = [
    ("inspect-reviewer", ["inspect-reviewer", "--repository", "example/app"], "inspect_reviewer", {}),
    ("validate-reviewer", ["validate-reviewer", "--repository", "example/app"], "validate_reviewer", {}),
    ("enumerate path", ["enumerate"], "working_path", {}),
    ("prepare path", ["prepare", "--pull", "example/app#1"], "working_path", {}),
    ("enumerate", ["enumerate"], "enumerate_batch", {"working_path": Path("batch.json")}),
    ("validate-result", ["validate-result", "--run", "run a", "--role", "security"], "validate_result", {}),
    ("workflow", ["workflow", "--run", "run a"], "workflow_script", {}),
    ("wait-reviewers", ["wait-reviewers", "--run", "run a", "--timeout", "5"], "wait_for_reviewers", {}),
    ("dispatch", ["dispatch", "--run", "run a"], "dispatch_copilot", {}),
    ("host", ["host", "--run", "run a", "--token", "token"], "run_host", {}),
    ("wait", ["wait", "--run", "run a", "--timeout", "5"], "wait_for_host", {}),
    ("advance", ["advance", "--batch", "batch.json"], "advance_watermarks", {}),
]


class ErrorTranslationTests(MainCase):
    def test_the_expected_errors_are_these(self) -> None:
        self.assertEqual(EXPECTED, review_run.EXPECTED_ERRORS)

    def test_every_expected_error_becomes_one_failed_line(self) -> None:
        errors: list[BaseException] = [error_class("boom") for error_class in EXPECTED]
        errors.append(HostSuperseded("boom"))
        for label, arguments, name, others in TOP_LEVEL:
            for error in errors:
                with self.subTest(command=label, error=type(error).__name__):
                    for other, result in others.items():
                        self.stub(other, result)
                    self.stub(name, effect=raising(error))
                    self.assertEqual((1, "FAILED boom\n", ""), self.run_main(*arguments))

    def test_an_errno_error_prints_as_python_formats_it(self) -> None:
        self.stub("advance_watermarks", effect=raising(FileNotFoundError(2, "No such file", "batch.json")))
        self.assertEqual(
            (1, "FAILED [Errno 2] No such file: 'batch.json'\n", ""),
            self.run_main("advance", "--batch", "batch.json"),
        )

    def test_an_unexpected_error_escapes_as_a_traceback(self) -> None:
        for label, arguments, name, others in TOP_LEVEL:
            for error in (RuntimeError("bug"), KeyError("bug"), TypeError("bug")):
                with self.subTest(command=label, error=type(error).__name__):
                    for other, result in others.items():
                        self.stub(other, result)
                    self.stub(name, effect=raising(error))
                    out = io.StringIO()
                    with contextlib.redirect_stdout(out), self.assertRaises(type(error)) as caught:
                        rp.main(arguments, services=SERVICES)
                    self.assertIs(error, caught.exception)
                    self.assertEqual("", out.getvalue())


class ServicesTests(RunListCase):
    def test_host_commands_build_services_when_none_are_given(self) -> None:
        cases = [
            (["dispatch", "--run", "run a"], "dispatch_copilot", Path("host.log"), (Path("run a"),)),
            (["host", "--run", "run a", "--token", "token"], "run_host", "done", (Path("run a"), "token")),
            (["wait", "--run", "run a", "--timeout", "5"], "wait_for_host", (None, 1), (Path("run a"), 5)),
            (
                ["wait-reviewers", "--run", "run a", "--timeout", "5"],
                "wait_for_reviewers",
                ([], {}),
                ([Path("run a")], 5),
            ),
        ]
        for arguments, name, result, leading in cases:
            with self.subTest(command=arguments[0]):
                built = SERVICES_TYPE()
                factory = self.stub("Services", built)
                stub = self.stub(name, result)
                self.assertEqual(0, self.run_main(*arguments, services=None)[0])
                self.assertEqual([((), {})], factory.calls)
                self.assertEqual([((*leading, built), {})], stub.calls)
                self.assertIsNot(SERVICES, built)

    def test_other_commands_pass_none_through(self) -> None:
        self.stub("inspect_reviewer", [])
        self.stub("validate_reviewer", [])
        self.stub("enumerate_batch", {"repositories": {}})
        self.stub("prepare", {"status": "skip", "selector": "example/app#3", "reason": "draft"})
        self.stub("check_run", {"selector": "example/app#3", "retry": [], "errors": {}, "failed": {}, "running": {}})
        cases = [
            (["inspect-reviewer", "--repository", "example/app"], "inspect_reviewer"),
            (["validate-reviewer", "--repository", "example/app"], "validate_reviewer"),
            (["enumerate"], "enumerate_batch"),
            (["prepare", "--pull", "example/app#3"], "prepare"),
            (["check", "--run", "run a"], "check_run"),
        ]
        for arguments, name in cases:
            with self.subTest(command=arguments[0]):
                stub = getattr(rp, name)
                self.assertEqual(0, self.run_main(*arguments, services=None)[0])
                args, kwargs = stub.calls[-1]
                self.assertIsNone(kwargs["services"] if "services" in kwargs else args[-1])


# Arguments each command accepts; the Pi tests hold that the refusal comes before any of them is acted on.
EVERY_COMMAND = {
    "enumerate": ["enumerate"],
    "prepare": ["prepare", "--pull", "example/app#3"],
    "dispatch": ["dispatch", "--run", "run a"],
    "next-role": ["next-role", "--run", "run a"],
    "wait": ["wait", "--run", "run a", "--timeout", "5"],
    "host": ["host", "--run", "run a", "--token", "token"],
    "workflow": ["workflow", "--run", "run a"],
    "wait-reviewers": ["wait-reviewers", "--run", "run a", "--timeout", "5"],
    "validate-result": ["validate-result", "--run", "run a", "--role", "generic"],
    "check": ["check", "--run", "run a"],
    "finalize": ["finalize", "--run", "run a"],
    "unfinalized": ["unfinalized", "--run", "run a"],
    "advance": ["advance", "--batch", "batch.json"],
    "inspect-reviewer": ["inspect-reviewer", "--repository", "example/app"],
    "validate-reviewer": ["validate-reviewer", "--repository", "example/app"],
}


class PiSessionTests(MainCase):
    """In a Pi session every command is refused before it does anything, and `--host pi` is refused anywhere, as
    support still in progress; the stubs setUp installs fail a test whose command reaches them."""

    def test_every_command_is_covered(self) -> None:
        self.assertEqual(set(rp.COMMANDS), set(EVERY_COMMAND))

    def test_every_command_is_refused_in_a_pi_session_before_it_does_anything(self) -> None:
        for environ, markers in (
            ({"AI_AGENT": "pi"}, "AI_AGENT"),
            ({"PI_CODING_AGENT": "true"}, "PI_CODING_AGENT"),
            ({"AI_AGENT": "pi", "PI_CODING_AGENT": "true"}, "AI_AGENT and PI_CODING_AGENT"),
        ):
            services = SERVICES_TYPE(environ=environ)
            for command, arguments in EVERY_COMMAND.items():
                with self.subTest(command=command, environ=environ):
                    self.assertEqual(
                        (1, f"FAILED {pi_session_refusal(markers)}\n", ""),
                        self.run_main(*arguments, services=services),
                    )

    def test_a_pi_session_naming_another_runtime_as_its_host_is_refused(self) -> None:
        services = SERVICES_TYPE(environ={"PI_CODING_AGENT": "true"})
        for host in ("claude-code", "codex", "copilot-cli"):
            for arguments in (
                ["prepare", "--pull", "example/app#3", "--host", host],
                ["prepare", "--pull", "example/app#3", "--host", host, "--inline"],
                ["validate-reviewer", "--repository", "example/app", "--host", host],
            ):
                with self.subTest(arguments=arguments):
                    self.assertEqual(
                        (1, f"FAILED {pi_session_refusal('PI_CODING_AGENT')}\n", ""),
                        self.run_main(*arguments, services=services),
                    )

    def test_the_pi_host_is_refused_as_support_in_progress_in_or_out_of_a_pi_session(self) -> None:
        for environ in ({}, {"AI_AGENT": "pi"}):
            services = SERVICES_TYPE(environ=environ)
            for arguments in (
                ["prepare", "--pull", "example/app#3", "--host", "pi"],
                ["validate-reviewer", "--repository", "example/app", "--host", "pi"],
            ):
                with self.subTest(arguments=arguments, environ=environ):
                    self.assertEqual(
                        (1, f"FAILED {PI_HOST_REFUSAL}\n", ""), self.run_main(*arguments, services=services)
                    )

    def test_without_services_the_process_environment_is_read(self) -> None:
        with mock.patch.dict(os.environ, {"AI_AGENT": "pi"}):
            self.assertEqual(
                (1, f"FAILED {pi_session_refusal('AI_AGENT')}\n", ""),
                self.run_main("check", "--run", "run a", services=None),
            )

    def test_a_session_outside_pi_runs_its_command(self) -> None:
        stub = self.stub("validate_reviewer", ["VALID example/app"])
        services = SERVICES_TYPE(environ={"AI_AGENT": "codex", "PI_CODING_AGENT": ""})
        result = self.run_main("validate-reviewer", "--repository", "example/app", "--host", "codex", services=services)
        self.assertEqual((0, "VALID example/app\n", ""), result)
        self.assertEqual("codex", stub.calls[0][1]["host"])

    def test_the_services_read_the_process_environment_by_default(self) -> None:
        self.assertIs(os.environ, SERVICES_TYPE().environ)


class UsageTests(MainCase):
    def test_a_command_is_required(self) -> None:
        self.assert_usage("the following arguments are required: command")

    def test_an_unknown_command_is_refused(self) -> None:
        self.assertIn("argument command: invalid choice: 'frobnicate'", self.usage_error("frobnicate"))

    def test_required_options(self) -> None:
        cases = [
            (["dispatch"], "the following arguments are required: --run"),
            (["wait", "--run", "run a"], "the following arguments are required: --timeout"),
            (["host", "--run", "run a"], "the following arguments are required: --token"),
            (["workflow"], "one of the arguments --run --runs is required"),
            (["wait-reviewers", "--timeout", "5"], "one of the arguments --run --runs is required"),
            (["wait-reviewers", "--run", "run a"], "the following arguments are required: --timeout"),
            (["validate-result", "--run", "run a"], "the following arguments are required: --role"),
            (["check"], "one of the arguments --run --runs is required"),
            (["finalize"], "one of the arguments --run --runs is required"),
            (["unfinalized"], "one of the arguments --run --runs is required"),
            (["advance"], "the following arguments are required: --batch"),
            (["inspect-reviewer"], "the following arguments are required: --repository"),
            (["validate-reviewer"], "the following arguments are required: --repository"),
        ]
        for arguments, message in cases:
            with self.subTest(arguments=arguments):
                self.assert_usage(message, *arguments)

    def test_a_pull_number_must_be_an_integer(self) -> None:
        self.assert_usage(
            "argument --pull: must be a whole number of at least 1 in ASCII digits, not 'x'",
            "validate-reviewer",
            "--repository",
            "example/app",
            "--pull",
            "x",
        )
