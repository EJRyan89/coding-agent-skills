"""pipeline.execute called directly, with every collaborator replaced: the calls it makes in order, where it releases
the lock, what it prints, and the exit code it returns, for each way a run ends."""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import secrets
import sys
import tempfile
import time
import unittest
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from harness import DEPLOY_COMMAND

from deployer import config, errors, journal, lock, pipeline, plan, platform_support, report, selection, source
from deployer.arguments import usage_error
from deployer.context import Options
from deployer.errors import RECOVERY_STOPPED, RUN_COMMITTED, RUN_NOT_COMMITTED, Cancelled, DeployError
from deployer.kinds import SHARED
from deployer.paths import Paths
from deployer.pipeline import RECOVERY_CANCELLED

SOURCE_ID = "test/skills"
RUN_ID = "19700101-000000-beef"
CHECK = "Check that the path exists and that you can read it, then retry."
HINT = "Rerun with --debug to see the traceback."
RECOVERY_FAILED = [
    "",
    "ERROR: Recovery failed, so this deployment stopped before deploying anything.",
    'Reconcile the run named above by hand, then rerun with --dry-run. See "When recovery fails" in docs/recovery.md.',
    "",
]
RECONCILING = "Deployment failed; reconciling the current journal before exit..."
# A file another program holds, as Windows reports it, at a path written the same on every platform.
HELD_FILE = "C:/home/.claude/skills/alpha/SKILL.md"
RETAINED = [
    "ERROR: Immediate recovery failed; deployment evidence and the lock's record were retained.",
    "The next run removes the record and retries recovery. If that fails too, reconcile the run by hand. "
    'See "When recovery fails" in docs/recovery.md.',
]


class Held(lock.Lock):
    """The deployer's lock, entered and exited as a run does, with its release recorded instead of done."""

    def __init__(self, calls: list[str]) -> None:
        super().__init__(Paths(Path("source"), Path("home")), "token")
        self.calls = calls

    @override
    def release(self) -> None:
        self.calls.append("release")


class ExecuteTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="execute.")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.paths = Paths(root / "source", root / "home")
        self.canary = root / "canary"
        self.stdin = io.StringIO()
        self.src = source.Source(SOURCE_ID)
        self.calls: list[str] = []

    def describe(self, value: Any) -> str:
        if isinstance(value, Paths):
            return f"paths({value.home.name})"
        if isinstance(value, Path):
            return value.name
        if isinstance(value, Options):
            return "options"
        if value is self.stdin:
            return "stdin"
        if value is sys.stdin:
            return "sys.stdin"
        if value is self.src:
            return "src"
        if value is ExecuteTests.probe:
            return "probe"
        if isinstance(value, argparse.Namespace):
            return "namespace"
        return repr(value)

    def step(self, name: str, outcome: Any) -> Callable[..., Any]:
        """A stand-in that records its call and returns outcome, raises it, or returns the next of a list."""
        outcomes = outcome if isinstance(outcome, list) else None

        def call(*arguments: Any, **keywords: Any) -> Any:
            described = [
                *(self.describe(argument) for argument in arguments),
                *(f"{keyword}={self.describe(value)}" for keyword, value in keywords.items()),
            ]
            self.calls.append(f"{name}({', '.join(described)})")
            result = outcomes.pop(0) if outcomes is not None else outcome
            if isinstance(result, BaseException):
                raise result
            return result

        return call

    @contextlib.contextmanager
    def replaced(self, options: Options, **outcomes: Any) -> Iterator[None]:
        held = Held(self.calls)
        steps: dict[tuple[Any, str], Any] = {
            (platform_support, "ensure_supported"): None,
            (source, "load_source_id"): SOURCE_ID,
            (pipeline, "parse_arguments"): options,
            (pipeline, "canary_home"): self.canary,
            (pipeline, "validate_managed_roots"): None,
            (config, "load"): {"VALUE": "configured"},
            (source, "discover"): self.src,
            (selection, "check_includes"): None,
            (plan, "check_source_forced_items"): None,
            (pipeline, "_print_source"): None,
            (report, "stop_for_pending_recovery"): False,
            (pipeline, "_deploy"): 0,
            (pipeline, "claim_canary_home"): None,
            (config, "canary"): {"VALUE": "canary"},
            (source, "reject_linked_worktree"): None,
            (lock, "acquire"): held,
            (lock, "check_holder"): None,
            # The manifest the ownership check read, which the dry run hands its baseline.
            (pipeline, "_reject_other_checkout"): "owner read",
            (journal, "check_manifest_beside_runs"): None,
            # The one return, a list of pending runs, is wrapped as journaled_runs' is.
            (journal, "pending_runs"): [[]],
            (journal, "dry_run_baseline"): "baseline",
            (journal, "refuse_a_deployment_meanwhile"): None,
            (journal, "recover_incomplete"): True,
            # A list outcome is a sequence of returns, so the one return, a list of runs, is wrapped.
            (journal, "journaled_runs"): [[]],
            (errors, "print_traceback"): None,
        }
        with contextlib.ExitStack() as stack:
            for (module, name), default in steps.items():
                stack.enter_context(mock.patch.object(module, name, self.step(name, outcomes.get(name, default))))
            stack.enter_context(mock.patch.object(secrets, "token_hex", return_value="beef"))
            stack.enter_context(mock.patch.object(time, "gmtime", return_value=time.gmtime(0)))
            stack.enter_context(mock.patch.dict(os.environ, {"DEPLOYER_DEBUG": ""}))
            yield

    def execute(
        self, options: Options, debug: bool = False, stdin: io.StringIO | None = None, **outcomes: Any
    ) -> tuple[int, list[str], list[str]]:
        """The exit code, the calls in order, and stderr's lines."""
        output, error = io.StringIO(), io.StringIO()
        with self.replaced(options, **outcomes), contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
            code = pipeline.execute(argparse.Namespace(debug=debug, at=None), self.paths, probe=self.probe, stdin=stdin)
        self.assertEqual("", output.getvalue())
        return code, self.calls, error.getvalue().split("\n")[:-1]

    @staticmethod
    def failing(name: str, failure: BaseException) -> dict[str, Any]:
        return {name: failure}

    @staticmethod
    def probe(pid: int) -> Any:
        raise AssertionError("the probe is only passed on")

    @staticmethod
    def dry_run_checks() -> list[str]:
        """What a dry run does before it reports a pending recovery: the deployment's own checks before it recovers,
        with the re-check's baseline taken before the first that judges a run folder, then the pending runs' preview,
        and the lock again, since a deployment that took it while the preview read would have its own journal judged
        as interrupted."""
        return [
            "check_holder(paths(home), probe)",
            f"_reject_other_checkout(paths(home), '{SOURCE_ID}', False, dry_run=True)",
            "dry_run_baseline(paths(home), 'owner read')",
            "check_manifest_beside_runs(paths(home), replaced=True)",
            "pending_runs(paths(home), replaced=True)",
            "check_holder(paths(home), probe)",
        ]

    def prepared(self, home: str = "home") -> list[str]:
        """The calls of a run that prepares, discovers, and prints its source."""
        loaded = [] if home == "canary" else [f"load(1a979a102ce5.config, '{SOURCE_ID}', home, source)"]
        canary = ["canary_home('throwaway')"] if home == "canary" else []
        return [
            "ensure_supported()",
            "load_source_id(paths(home))",
            f"parse_arguments(namespace, '{SOURCE_ID}')",
            *canary,
            f"validate_managed_roots(paths({home}))",
            *loaded,
            f"discover(paths({home}), '{SOURCE_ID}')",
            "check_includes(src, [])",
            "check_source_forced_items(src, [])",
            f"_print_source(src, {home})",
        ]

    def deployed(self, values: str = "{'VALUE': 'configured'}", stdin: str = "stdin") -> list[str]:
        return [
            "recover_incomplete(paths(home))",
            f"_deploy(paths(home), options, src, {values}, {stdin}, '{RUN_ID}', None)",
        ]

    def held(self, take_over: bool = False) -> list[str]:
        return [
            "reject_linked_worktree(paths(home))",
            "acquire(paths(home), probe)",
            f"_reject_other_checkout(paths(home), '{SOURCE_ID}', {take_over}, dry_run=False)",
            "check_manifest_beside_runs(paths(home))",
        ]

    def test_a_deployment_returns_what_it_deployed_with_and_releases_the_lock(self) -> None:
        self.assertEqual(
            (3, [*self.prepared(), *self.held(), *self.deployed(), "release"], []),
            self.execute(Options(), stdin=self.stdin, _deploy=3),
        )

    def test_without_stdin_the_deployment_reads_the_process_stdin(self) -> None:
        self.assertEqual(
            (0, [*self.prepared(), *self.held(), *self.deployed(stdin="sys.stdin"), "release"], []),
            self.execute(Options()),
        )

    def test_taking_over_the_source_is_passed_to_the_checkout_check(self) -> None:
        self.assertEqual(
            (0, [*self.prepared(), *self.held(take_over=True), *self.deployed(), "release"], []),
            self.execute(Options(take_over_source=True), stdin=self.stdin),
        )

    def test_a_dry_run_taking_over_the_source_refuses_a_linked_worktree_first_and_previews_the_takeover(self) -> None:
        # The deployment refuses a linked worktree before its lock whatever the flag, so the dry run with the flag
        # does too, before the checks the dry run makes in the deployment's order.
        self.assertEqual(
            (
                0,
                [
                    *self.prepared(),
                    "reject_linked_worktree(paths(home))",
                    "check_holder(paths(home), probe)",
                    f"_reject_other_checkout(paths(home), '{SOURCE_ID}', True, dry_run=True)",
                    "dry_run_baseline(paths(home), 'owner read')",
                    "check_manifest_beside_runs(paths(home), replaced=True)",
                    "pending_runs(paths(home), replaced=True)",
                    "check_holder(paths(home), probe)",
                    "stop_for_pending_recovery([])",
                    "_deploy(paths(home), options, src, {'VALUE': 'configured'}, stdin, None, None, "
                    "baseline='baseline')",
                ],
                [],
            ),
            self.execute(Options(dry_run=True, take_over_source=True), stdin=self.stdin),
        )

    def test_a_canary_home_is_claimed_and_its_values_set_after_every_check(self) -> None:
        code, calls, lines = self.execute(Options(canary_home="throwaway"), stdin=self.stdin)
        self.assertEqual((0, []), (code, lines))
        self.assertEqual(
            [
                "ensure_supported()",
                "load_source_id(paths(home))",
                f"parse_arguments(namespace, '{SOURCE_ID}')",
                "canary_home('throwaway')",
                "validate_managed_roots(paths(canary))",
                f"discover(paths(canary), '{SOURCE_ID}')",
                "check_includes(src, [])",
                "check_source_forced_items(src, [])",
                "_print_source(src, canary)",
                # The values are checked before the claim marks the home, so a refused one leaves it unmarked.
                f"canary('{SOURCE_ID}', canary, source)",
                "claim_canary_home(canary)",
                "acquire(paths(canary), probe)",
                f"_reject_other_checkout(paths(canary), '{SOURCE_ID}', False, dry_run=False)",
                "check_manifest_beside_runs(paths(canary))",
                "recover_incomplete(paths(canary))",
                f"_deploy(paths(canary), options, src, {{'VALUE': 'canary'}}, stdin, '{RUN_ID}', None)",
                "release",
            ],
            calls,
        )

    def test_unknown_forced_items_stop_before_claim_recovery_or_selection(self) -> None:
        error = usage_error(
            "--force-item names 'gamma', which this run does not install.",
            "Name one of: alpha.",
        )
        for options in (
            Options(force_items=["gamma"]),
            Options(select_all=True, force_items=["gamma"]),
            Options(dry_run=True, force_items=["gamma"]),
            Options(canary_home="throwaway", force_items=["gamma"]),
        ):
            self.calls = []
            with self.subTest(options=options):
                home = "canary" if options.canary_home else "home"
                prepared = self.prepared(home)[:-2]
                self.assertEqual(
                    (
                        2,
                        [*prepared, "check_source_forced_items(src, ['gamma'])"],
                        ["", *error.lines, ""],
                    ),
                    self.execute(options, stdin=self.stdin, check_source_forced_items=error),
                )

    def test_an_installable_item_whose_name_holds_the_separator_is_offered_as_one_name(self) -> None:
        # source.json's own spelling of a shared asset, which the plan holds to the naming rules only after this check.
        with self.assertRaises(DeployError) as refused:
            plan.check_forced_items(["gamma"], {SHARED: ["a, b.md", "c.md"]})
        self.assertIn('Name one of: "a, b.md", c.md.', str(refused.exception))

    def test_unknown_includes_stop_before_claim_recovery_or_selection(self) -> None:
        error = usage_error("--include names no bundle or skill in this source: missing")
        for options in (
            Options(select_all=True, include=["missing"]),
            Options(select_all=True, dry_run=True, include=["missing"]),
            Options(select_all=True, canary_home="throwaway", include=["missing"]),
        ):
            self.calls = []
            with self.subTest(options=options):
                home = "canary" if options.canary_home else "home"
                prepared = self.prepared(home)[:-3]
                self.assertEqual(
                    (2, [*prepared, "check_includes(src, ['missing'])"], ["", *error.lines, ""]),
                    self.execute(options, stdin=self.stdin, check_includes=error),
                )

    def test_preparation_failures_end_the_run_before_anything_else(self) -> None:
        unreadable = OSError(2, "No such file or directory", "C:/x/source.json")
        cases: list[tuple[str, BaseException, int, list[str]]] = [
            ("ensure_supported", DeployError("ERROR: unsupported"), 1, ["", "ERROR: unsupported", ""]),
            (
                "load_source_id",
                DeployError("ERROR: no source", "Fix it.", exit_code=2),
                2,
                ["", "ERROR: no source", "Fix it.", ""],
            ),
            ("parse_arguments", KeyboardInterrupt(), 130, ["", "Cancelled; nothing was changed.", ""]),
            (
                "canary_home",
                usage_error("not a canary"),
                2,
                ["", "ERROR: not a canary", f"Run '{DEPLOY_COMMAND} --help' for usage.", ""],
            ),
            ("validate_managed_roots", DeployError("ERROR: roots"), 1, ["", "ERROR: roots", ""]),
            ("load", DeployError("ERROR: configuration"), 1, ["", "ERROR: configuration", ""]),
            (
                "discover",
                unreadable,
                1,
                [
                    "",
                    "ERROR: Could not prepare the deployment: C:/x/source.json: No such file or directory",
                    CHECK,
                    HINT,
                    "",
                ],
            ),
        ]
        for name, failure, code, lines in cases:
            self.calls = []
            options = Options(canary_home="throwaway") if name == "canary_home" else Options()
            ran = self.prepared("canary" if name == "canary_home" else "home")
            expected_calls = ran[: next(index for index, call in enumerate(ran) if call.startswith(f"{name}(")) + 1]
            with self.subTest(name=name):
                self.assertEqual(
                    (code, expected_calls, lines),
                    self.execute(options, stdin=self.stdin, **self.failing(name, failure)),
                )

    def test_a_dry_run_deploys_without_a_run_id_or_the_lock(self) -> None:
        dry = Options(dry_run=True)
        self.assertEqual(
            (
                4,
                [
                    *self.prepared(),
                    *self.dry_run_checks(),
                    "stop_for_pending_recovery([])",
                    "_deploy(paths(home), options, src, {'VALUE': 'configured'}, stdin, None, None, "
                    "baseline='baseline')",
                ],
                [],
            ),
            self.execute(dry, stdin=self.stdin, _deploy=4),
        )

    def test_a_dry_run_stops_for_a_pending_recovery(self) -> None:
        self.assertEqual(
            (0, [*self.prepared(), *self.dry_run_checks(), "stop_for_pending_recovery([])"], []),
            self.execute(Options(dry_run=True), stdin=self.stdin, stop_for_pending_recovery=True),
        )

    def test_a_dry_run_that_fails_names_the_dry_run(self) -> None:
        stopped = [*self.prepared(), *self.dry_run_checks(), "stop_for_pending_recovery([])"]
        # A refused plan is only as good as the home it read, so the dry run looks for a deployment before it says so.
        looked_again = "refuse_a_deployment_meanwhile(paths(home), 'baseline')"
        deploy = "_deploy(paths(home), options, src, {'VALUE': 'configured'}, stdin, None, None, baseline='baseline')"
        cases: list[tuple[dict[str, Any], int, list[str], list[str]]] = [
            (
                {"_deploy": DeployError("ERROR: refused", exit_code=3)},
                3,
                [*stopped, deploy, looked_again],
                ["", "ERROR: refused", ""],
            ),
            (
                {"_deploy": OSError(13, "Access is denied", "C:/x/y")},
                1,
                [*stopped, deploy, looked_again],
                ["", "ERROR: Could not finish the dry run: C:/x/y: Access is denied", CHECK, HINT, ""],
            ),
            (
                {"stop_for_pending_recovery": KeyboardInterrupt()},
                130,
                stopped,
                ["", "Cancelled; nothing was changed.", ""],
            ),
        ]
        for outcomes, code, calls, lines in cases:
            self.calls = []
            with self.subTest(outcomes=outcomes):
                self.assertEqual(
                    (code, calls, lines), self.execute(Options(dry_run=True), stdin=self.stdin, **outcomes)
                )

    def test_a_failure_claiming_the_run_ends_it_before_the_lock_is_held(self) -> None:
        cases: list[tuple[Options, str, BaseException, int, list[str], list[str]]] = [
            (
                Options(),
                "reject_linked_worktree",
                DeployError("ERROR: linked worktree"),
                1,
                ["reject_linked_worktree(paths(home))"],
                ["", "ERROR: linked worktree", ""],
            ),
            (
                Options(),
                "acquire",
                KeyboardInterrupt(),
                130,
                ["reject_linked_worktree(paths(home))", "acquire(paths(home), probe)"],
                ["", "Cancelled; nothing was changed.", ""],
            ),
            (
                Options(canary_home="throwaway"),
                "claim_canary_home",
                OSError(5, "Access is denied", "C:/x/canary"),
                1,
                [f"canary('{SOURCE_ID}', canary, source)", "claim_canary_home(canary)"],
                ["", "ERROR: Could not prepare the deployment: C:/x/canary: Access is denied", CHECK, HINT, ""],
            ),
            (
                Options(canary_home="throwaway"),
                "canary",
                DeployError("ERROR: canary values"),
                1,
                # Refused values stop the run before the claim marks the home.
                [f"canary('{SOURCE_ID}', canary, source)"],
                ["", "ERROR: canary values", ""],
            ),
        ]
        for options, name, failure, code, claimed, lines in cases:
            self.calls = []
            home = "canary" if options.canary_home else "home"
            with self.subTest(name=name):
                self.assertEqual(
                    (code, [*self.prepared(home), *claimed], lines),
                    self.execute(options, stdin=self.stdin, **self.failing(name, failure)),
                )

    # The checks the deployment makes under its lock before it recovers, each ending the run where it refuses.
    PRE_RECOVERY_CHECKS = ("_reject_other_checkout", "check_manifest_beside_runs")

    def checked_until(self, check: str) -> list[str]:
        """The calls of a run whose pre-recovery check named check is the last it makes."""
        held = self.held()
        return held[: next(index for index, call in enumerate(held) if call.startswith(check)) + 1]

    def test_a_refused_pre_recovery_check_releases_the_lock_with_its_own_exit_code(self) -> None:
        refused = DeployError("ERROR: another checkout", "Take it over.", exit_code=4)
        for check in self.PRE_RECOVERY_CHECKS:
            self.calls = []
            with self.subTest(check=check):
                self.assertEqual(
                    (
                        4,
                        [*self.prepared(), *self.checked_until(check), "release"],
                        ["", "ERROR: another checkout", "Take it over.", ""],
                    ),
                    self.execute(Options(), stdin=self.stdin, **self.failing(check, refused)),
                )

    def test_any_failure_of_a_pre_recovery_check_is_reported_and_releases_the_lock(self) -> None:
        denied = OSError(5, "Access is denied", "skills")
        # Each check names its own step: the manifest check reads the staging runs, not the source checkout.
        steps = {
            "_reject_other_checkout": "check the source checkout",
            "check_manifest_beside_runs": "check the staging runs",
        }
        for check in self.PRE_RECOVERY_CHECKS:
            cases: list[tuple[BaseException, int, list[str]]] = [
                (denied, 1, ["", f"ERROR: Could not {steps[check]}: skills: Access is denied", CHECK, HINT, ""]),
                (KeyboardInterrupt(), 130, ["", "Cancelled; nothing was changed.", ""]),
            ]
            for failure, code, lines in cases:
                self.calls = []
                with self.subTest(check=check, failure=failure):
                    self.assertEqual(
                        (code, [*self.prepared(), *self.checked_until(check), "release"], lines),
                        self.execute(Options(), stdin=self.stdin, **self.failing(check, failure)),
                    )

    def test_a_failed_recovery_releases_the_lock_and_deploys_nothing(self) -> None:
        self.assertEqual(
            (1, [*self.prepared(), *self.held(), "recover_incomplete(paths(home))", "release"], RECOVERY_FAILED),
            self.execute(Options(), stdin=self.stdin, recover_incomplete=False),
        )

    def test_a_cancelled_selection_releases_the_lock_without_recovery(self) -> None:
        self.assertEqual(
            (
                130,
                [*self.prepared(), *self.held(), *self.deployed(), "release"],
                ["", "Cancelled; nothing was changed.", ""],
            ),
            self.execute(Options(), stdin=self.stdin, _deploy=Cancelled("Cancelled; nothing was changed.")),
        )
        self.calls = []
        self.assertEqual(
            (
                130,
                [
                    *self.prepared(),
                    *self.held(),
                    *self.deployed(),
                    "print_traceback(Cancelled('Cancelled.'))",
                    "release",
                ],
                ["", "Cancelled.", ""],
            ),
            self.execute(Options(), debug=True, stdin=self.stdin, _deploy=Cancelled("Cancelled.")),
        )

    def test_a_selection_specific_usage_error_releases_the_lock_without_failure_recovery(self) -> None:
        error = usage_error(
            "--force-item names 'alpha', which this run does not install.",
            "This run installs nothing, so --force-item has nothing to replace.",
        )
        self.assertEqual(
            (2, [*self.prepared(), *self.held(), *self.deployed(), "release"], ["", *error.lines, ""]),
            self.execute(Options(), stdin=self.stdin, _deploy=error),
        )

    def test_a_failed_deployment_is_recovered_before_the_lock_is_released(self) -> None:
        recovered = ["recover_incomplete(paths(home))", "release"]
        failure = DeployError("ERROR: apply failed", exit_code=3)
        boom = RuntimeError("boom")
        cases: list[tuple[BaseException, bool, int, list[str], list[str]]] = [
            (failure, False, 3, recovered, ["", "ERROR: apply failed", "", RECONCILING, ""]),
            (
                failure,
                True,
                3,
                ["print_traceback(DeployError('ERROR: apply failed'))", *recovered],
                ["", "ERROR: apply failed", "", RECONCILING, ""],
            ),
            # An exception the deployer has no message for ends as a refusal whose step is its traceback.
            (boom, False, 1, recovered, ["", "ERROR: Unexpected RuntimeError: boom", HINT, "", RECONCILING, ""]),
            (
                boom,
                True,
                1,
                [f"print_traceback({DeployError('ERROR: Unexpected RuntimeError: boom', HINT)!r})", *recovered],
                ["", "ERROR: Unexpected RuntimeError: boom", HINT, "", RECONCILING, ""],
            ),
            (
                KeyboardInterrupt(),
                False,
                130,
                recovered,
                [
                    "",
                    "Cancelled after the deployment began; its changes are reconciled before exit.",
                    "",
                    "Deployment cancelled; reconciling the current journal before exit...",
                    "",
                ],
            ),
            # What "When a command fails" in docs/installation.md promises: what failed, on which path, what next.
            (
                PermissionError(13, "Access is denied", HELD_FILE),
                False,
                1,
                recovered,
                [
                    "",
                    f"ERROR: Could not finish the deployment: {HELD_FILE}: Access is denied",
                    CHECK,
                    HINT,
                    "",
                    RECONCILING,
                    "",
                ],
            ),
            (
                OSError(5, "Access is denied"),
                False,
                1,
                recovered,
                ["", "ERROR: Could not finish the deployment: Access is denied", CHECK, HINT, "", RECONCILING, ""],
            ),
        ]
        for failure_raised, debug, code, after, lines in cases:
            self.calls = []
            with self.subTest(failure=failure_raised, debug=debug):
                self.assertEqual(
                    (code, [*self.prepared(), *self.held(), *self.deployed(), *after], lines),
                    self.execute(Options(), debug=debug, stdin=self.stdin, _deploy=failure_raised),
                )

    def test_a_failed_immediate_recovery_keeps_the_lock(self) -> None:
        self.assertEqual(
            (
                3,
                [*self.prepared(), *self.held(), *self.deployed(), "recover_incomplete(paths(home))"],
                ["", "ERROR: apply failed", "", RECONCILING, *RETAINED, ""],
            ),
            self.execute(
                Options(),
                stdin=self.stdin,
                _deploy=DeployError("ERROR: apply failed", exit_code=3),
                recover_incomplete=[True, False],
            ),
        )

    def test_an_exception_no_clause_names_still_releases_the_lock(self) -> None:
        with self.assertRaises(SystemExit):
            self.execute(Options(), stdin=self.stdin, _deploy=SystemExit(4))
        self.assertEqual([*self.prepared(), *self.held(), *self.deployed(), "release"], self.calls)

    def stopped_recovery_cases(self) -> list[tuple[BaseException, int, list[str]]]:
        """Each way recovery stops, its exit code, and the lines that open its report."""
        return [
            (
                KeyboardInterrupt(),
                130,
                [RECOVERY_CANCELLED],
            ),
            (
                RuntimeError("recovery defect"),
                1,
                [
                    "ERROR: Unexpected RuntimeError: recovery defect",
                    RECOVERY_STOPPED,
                ],
            ),
            (
                PermissionError(13, "Access is denied", HELD_FILE),
                1,
                [
                    f"ERROR: Could not finish recovery: {HELD_FILE}: Access is denied",
                    RECOVERY_STOPPED,
                ],
            ),
        ]

    def run_states(self) -> list[tuple[list[tuple[str, bool]] | None, list[str]]]:
        """What journaled_runs may find after recovery stops, and the lines that report it."""
        return [
            (
                [("20260101-000000-done", True), ("20260101-000000-kill", False)],
                [
                    RUN_COMMITTED.format(run_id="20260101-000000-done"),
                    RUN_NOT_COMMITTED.format(run_id="20260101-000000-kill"),
                ],
            ),
            ([], []),
            (None, []),
        ]

    def test_an_exception_in_startup_recovery_says_whether_each_run_was_committed_and_releases_the_lock(self) -> None:
        for recovery_error, code, opening in self.stopped_recovery_cases():
            for runs, states in self.run_states():
                for debug in (False, True):
                    self.calls = []
                    see = ['See "When recovery fails" in docs/recovery.md.'] if code == 1 else []
                    lines = [*opening, *states, *see]
                    with self.subTest(recovery_error=recovery_error, runs=runs, debug=debug):
                        # Ctrl+C is a cancellation, the user's own act, which exits 130 and asks no step.
                        printed_error = Cancelled(*lines) if code == 130 else DeployError(*lines, exit_code=code)
                        tracebacks = [f"print_traceback({printed_error!r})"] if debug else []
                        self.assertEqual(
                            (
                                code,
                                [
                                    *self.prepared(),
                                    *self.held(),
                                    "recover_incomplete(paths(home))",
                                    "journaled_runs(paths(home))",
                                    *tracebacks,
                                    "release",
                                ],
                                ["", *lines, ""],
                            ),
                            self.execute(
                                Options(),
                                debug=debug,
                                stdin=self.stdin,
                                recover_incomplete=recovery_error,
                                journaled_runs=[runs],
                            ),
                        )

    def test_an_exception_in_immediate_recovery_is_reported_and_releases_the_lock(self) -> None:
        failure = DeployError("ERROR: apply failed", exit_code=3)
        for recovery_error, code, opening in self.stopped_recovery_cases():
            for runs, states in self.run_states():
                for debug in (False, True):
                    self.calls = []
                    see = ['See "When recovery fails" in docs/recovery.md.'] if code == 1 else []
                    lines = [*opening, *states, *see]
                    with self.subTest(recovery_error=recovery_error, runs=runs, debug=debug):
                        # Ctrl+C is a cancellation, the user's own act, which exits 130 and asks no step.
                        printed_error = Cancelled(*lines) if code == 130 else DeployError(*lines, exit_code=code)
                        tracebacks = [f"print_traceback({printed_error!r})"] if debug else []
                        before_recovery = ["print_traceback(DeployError('ERROR: apply failed'))"] if debug else []
                        self.assertEqual(
                            (
                                code,
                                [
                                    *self.prepared(),
                                    *self.held(),
                                    *self.deployed(),
                                    *before_recovery,
                                    "recover_incomplete(paths(home))",
                                    "journaled_runs(paths(home))",
                                    *tracebacks,
                                    "release",
                                ],
                                ["", "ERROR: apply failed", "", RECONCILING, "", *lines, ""],
                            ),
                            self.execute(
                                Options(),
                                debug=debug,
                                stdin=self.stdin,
                                _deploy=failure,
                                recover_incomplete=[True, recovery_error],
                                journaled_runs=[runs],
                            ),
                        )
