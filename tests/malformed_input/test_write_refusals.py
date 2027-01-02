"""Every place that catches json_writer's refusal, driven into it: each ends as its contract says, never a traceback.

json_writer refuses a value no JSON text can hold, such as one holding NaN or a lone surrogate, as JsonWriteRefused.
refusal_scan.py finds each place in the repository's code that catches it: an except clause, a suppress, or a tuple of
the errors an entry point ends as a FAILED line. Each row of REFUSALS names one such place, the step inside its handler
that the row makes refuse, and how the row drives the place; the test patches that step to raise the refusal, drives
the place, and holds what it ended with to the row's literal outcome: the exit code and the lines an entry point
prints, the error a converting function raises, by its type and message, or what a place that goes on past the
refusal, as a suppress does, returns or leaves behind. A place that writes again past the refusal, as a fallback does,
has its step refuse the first call alone. The step is json_writer.dumps itself where
the place calls it directly, and otherwise the call in the handler's try that would reach it, since a handler such as
skill_evals' that quotes its message through json_writer must still write its own line. A place the scan finds that no
row drives, or a row whose place the scan no longer finds, fails, so a new catch takes its row in the pull request
that adds it. The test also fails a row whose step the place never called, so a row cannot pass by never refusing.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import itertools
import json
import pkgutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import Any, cast
from unittest import mock

import pytest
import readers_repository
import refusal_scan
from reader_table import REPOSITORY

sys.path.insert(0, str(REPOSITORY / "skills" / "ejryan89-skill-core" / "scripts"))
sys.path.insert(0, str(REPOSITORY / "tests" / "deployer"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))
sys.path.insert(0, str(sibling_scripts("audit-ai-config")))
sys.path.insert(0, str(sibling_scripts("audit-skill")))
sys.path.insert(0, str(sibling_scripts("curate-agent-memory")))
sys.path.insert(0, str(sibling_scripts("flag-review-finding")))
sys.path.insert(0, str(sibling_scripts("review-document")))
sys.path.insert(0, str(sibling_scripts("review-insights")))
sys.path.insert(0, str(sibling_scripts("update-pr-dashboard")))

import audit_ai_config
import flag_review_finding
import hook_decision
import json_writer
import mcp_handshake
import memory_audit
import powershell_commands
import review_config
import review_dispatch
import review_document
import review_guard
import review_insights
import review_io
import review_pipeline
import review_run
import review_runtime
import review_source
import skill_inventory
from dashboard_pipeline import main as dashboard_main
from harness import Deployment, deployment
from json_writer import JsonWriteRefused

from deployer import journal, manifest
from deployer.errors import DeployError
from deployer.recovery_io import DISK
from tools import (
    checkout_trust,
    context_probe,
    deployable_report,
    new_skill,
    outside_review,
    outside_review_runs,
    plugin_build,
    plugin_canary,
    plugin_release,
    skill_evals,
    skill_reference,
)

REASON = "the value holds a lone surrogate U+D800, which UTF-8 cannot encode"
DUMPS = "json_writer.dumps"
DEBUG_HINT = "Rerun with --debug to see the traceback."
audit_repository = readers_repository.audit_repository


@dataclass(frozen=True)
class Row:
    """One place that catches the refusal: its name as refusal_scan.py gives it, the step patched to refuse, as a
    mock.patch target, how the row drives the place in a folder of its own, and the outcome it must end with."""

    place: str
    step: str
    drive: Callable[[Path], object]
    outcome: object
    # Which of the place's handlers the row drives, where it has more than one.
    label: str = ""
    # Whether the step refuses its first call alone, for a place that writes again past the refusal, as a fallback
    # does; otherwise it refuses every call.
    once: bool = False


def raised(expected: type[Exception], call: Callable[[], object]) -> str:
    """The error of the type the place's contract names that a call raised, by its type and message, or what it
    returned when it raised none; any other error escapes and fails the row with its traceback."""
    try:
        returned = call()
    except expected as error:
        return f"{type(error).__name__}: {error}"
    return f"returned {returned!r}"


def ended(call: Callable[[], int]) -> tuple[int, str, str]:
    """An entry point's exit code and what it printed to stdout and to stderr."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = call()
    return code, out.getvalue(), err.getvalue()


def forward(text: str, folder: PurePath) -> str:
    """Text with the row's folder, as a path is printed with either slash or as an OSError quotes it, doubling each
    backslash, written <tmp>, and each separator after it written as one slash."""
    for form in (str(folder).replace("\\", "\\\\"), str(folder), folder.as_posix()):
        text = text.replace(form, "<tmp>")
    return text.replace("\\\\", "/").replace("\\", "/")


@contextlib.contextmanager
def deployed(deploy_first: bool) -> Iterator[Deployment]:
    """A fixture source of one skill and a configured home in the harness's own folder, which checks that a run left
    the source as it was, deployed first when the place reads what it deployed."""
    with deployment() as deployer:
        deployer.make_source_json()
        deployer.make_skill("alpha", "Alpha")
        deployer.make_config()
        if deploy_first:
            deployer.deploy_ok("--all")
        yield deployer


# The lines a deployment prints of the fixture source before anything it selects.
FOUND = ("Source: Test Skills (test/skills)", "Home: <tmp>/home", "Found 1 skill.")


def printed(*blocks: tuple[str, ...]) -> str:
    """What the deployer prints as these blocks of lines, each after a blank line, and a blank line at the end."""
    return "".join("\n" + "\n".join(block) + "\n" for block in blocks) + "\n"


def deploy_run(*arguments: str, deploy_first: bool = False) -> Callable[[Path], object]:
    """A deployer command's exit code and its whole output, with the harness's folder written <tmp>."""

    def drive(_: Path) -> object:
        with deployed(deploy_first) as deployer:
            result = deployer.run_cli(*arguments)
            return result.code, forward(result.output, deployer.root)

    return drive


def _deployer_error(drive: Callable[[Path], None]) -> Callable[[Path], object]:
    def run(folder: Path) -> object:
        return forward(raised(DeployError, lambda: drive(folder)), folder)

    return run


def _journal(folder: Path) -> None:
    journal.Journal(folder / "journal.jsonl", "run").write(cast(journal.JournalEntry, {}))


def _record_deletion(folder: Path) -> object:
    """A deletion's record of a copy of alpha, which the deployer does not delete once its record cannot be written:
    the refusal reaches the caller as the OSError a failed append raises, naming the journal."""
    deleting = journal._Deleting(folder / "journal.jsonl", "run", "claude", "alpha", folder / ".alpha.deploying-del")
    return forward(raised(OSError, lambda: journal._record_deletion(DISK, deleting, deleting.deletion, {})), folder)


def _manifest(folder: Path) -> None:
    manifest.Manifest(folder / "manifest.json", {"manifest_version": manifest.MANIFEST_VERSION, "sources": {}}).save()


def _new_skill(*extra: str) -> Callable[[Path], object]:
    def drive(folder: Path) -> object:
        return ended(lambda: new_skill.main(["alpha", "--description", "Alpha.", "--root", str(REPOSITORY), *extra]))

    return drive


def _context_probe(folder: Path) -> object:
    """A preview of a repository of one file, with a term list, no review configuration, and no commit: the refusal
    reaches main as the profile is written as canonical JSON for its digest, and main names its class alone."""
    (folder / "repository").mkdir()
    (folder / "repository" / "CLAUDE.md").write_text("# Rules\n", encoding="utf-8")
    (folder / "terms.txt").write_text("absent-term\n", encoding="utf-8")
    services = context_probe.ProbeServices(
        commit=lambda: None, config_path=lambda: folder / "config.json", flags_path=lambda: folder / "flags.json"
    )
    arguments = ["preview", str(folder / "repository"), "--terms", str(folder / "terms.txt")]
    return ended(lambda: context_probe.main(arguments, services))


def _audit_ai_config(folder: Path) -> object:
    (folder / ".git").mkdir()
    with mock.patch.object(sys, "argv", ["audit_ai_config.py", "--json", "--root", str(folder)]):
        return ended(audit_ai_config.main)


def _plugin_canary(folder: Path) -> object:
    home = folder / "home"
    home.mkdir()
    with (
        mock.patch.object(checkout_trust, "refusal", return_value=None),
        mock.patch.object(plugin_canary, "create_home", return_value=home),
    ):
        code, out, err = ended(lambda: plugin_canary.main([]))
    return code, forward(out, folder), err


def _plugin_release_build(folder: Path) -> object:
    entries = [{"name": "alpha", "repository": "https://example.com/alpha"}]
    with (
        mock.patch.object(plugin_release, "archives", return_value={"alpha": b""}),
        mock.patch.object(plugin_release, "read_marketplace", return_value=({"plugins": entries}, entries)),
    ):
        outcome = raised(plugin_release.ReleaseError, lambda: plugin_release.build(folder, "v1.0.0", folder / "out"))
    return outcome, sorted(path.name for path in folder.iterdir())


def _skill_evals(folder: Path) -> object:
    results = folder / "results.md"
    results.write_text("results\n", encoding="utf-8")
    seams = skill_evals.Seams(results_root=folder, results_path=Path(results.name))
    outcome = ended(lambda: skill_evals.record_reading("alpha", "agrees", seams))
    return outcome, results.read_text(encoding="utf-8")


def _handshake_entry() -> dict[str, Any]:
    return {"command": "server"}


@contextlib.contextmanager
def _running_server() -> Iterator[mock.Mock]:
    """A started server that has not exited, so the session's failure is its own."""
    running = mock.Mock()
    running.wait.side_effect = subprocess.TimeoutExpired("server", 0)
    yield running


def _handshake(stream: Callable[..., Any] | None) -> Callable[[Path], object]:
    """The handshake with a server command that resolves, started by `stream`, or by the row's own patch of
    streaming when None."""

    def drive(folder: Path) -> object:
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(mcp_handshake, "resolve_command", return_value="server"))
            if stream is not None:
                stack.enter_context(mock.patch.object(mcp_handshake, "streaming", stream))
            return raised(RuntimeError, lambda: mcp_handshake.handshake(folder, _handshake_entry(), 5.0))

    return drive


def _memory_audit(folder: Path) -> object:
    arguments = argparse.Namespace(user_dir=folder, memory_dir=folder, repo=folder, instructions=[], output=None)
    with mock.patch.object(memory_audit, "audit", return_value={}):
        return memory_audit.audit_lines(arguments)


def _load_config(folder: Path) -> object:
    path = folder / "config.json"
    path.write_text("{}\n", encoding="utf-8")
    return raised(review_config.ConfigurationError, lambda: review_config.load_config(path))


def _append_entry(folder: Path) -> object:
    read = folder / review_guard.SOURCE / "read.txt"
    read.parent.mkdir()
    read.write_text("read\n", encoding="utf-8")
    log = review_guard.read_log(folder, "reviewer", 0)
    log.parent.mkdir()
    log.write_text("", encoding="utf-8")
    # The refused line is left uncounted and the read goes on: the call returns, and the log stays empty. A Read
    # reaches _append_entries through _log_read and _append_entry, as an allowed source-search does through
    # _check_bash, and a Read of the diff through count_diff_read.
    review_guard._log_read("Read", read, (folder, {"id": "reviewer", "attempt": 0}))
    return log.read_text(encoding="utf-8")


def _atomic_write_json(folder: Path) -> object:
    path = folder / "record.json"
    return forward(
        raised(review_io.PersistenceError, lambda: review_io.atomic_write_json(path, {})), folder
    ), path.exists()


def _reviewer_refusals(folder: Path) -> object:
    """verify_reviewer on an entrypoint run, whose first check is the one refusing."""
    state = cast(
        review_run.RunState,
        {
            "selector": "owner/name#1",
            "kind": "entrypoint",
            "reviewer_root": str(folder),
            # Every run records its adapter and roles; an entrypoint reviewer's one role is never the generic one.
            "adapter": {"name": "reviewer", "scope": "repository", "source_hashes": {}},
            "roles": [{"id": "reviewer", "prompt_file": "", "result_file": ""}],
        },
    )
    return raised(review_run.PipelineError, lambda: review_dispatch.verify_reviewer(state))


def _expected_errors_of_the_pipeline(folder: Path) -> object:
    def handler(*_: object) -> int:
        json_writer.dumps(None)
        return 0

    return ended(lambda: review_pipeline._translate_errors(handler, argparse.Namespace(), None))


def _tarball(folder: Path) -> object:
    return raised(
        review_runtime.RuntimeContractError,
        lambda: review_runtime.verify_github_tarball(
            folder / "archive.tar.gz", {}, repository="owner/name", commit="0123456789ab" + "0" * 28
        ),
    )


def _source_main(folder: Path) -> object:
    return ended(lambda: review_source.main(["source-file", "--run", str(folder), "--role", "r", "--", "a"]))


def _write_fixture(folder: Path) -> object:
    document = review_document.Document("notes.md", b"notes\n", None, review_document.Base(None, None, "new"))
    fixture = folder / "fixture"
    outcome = raised(
        review_document.DocumentError, lambda: review_document.write_fixture(fixture, document, {"number": 1}, None)
    )
    return outcome, fixture.exists()


def _document_main(folder: Path) -> object:
    document = folder / "notes.md"
    document.write_text("notes\n", encoding="utf-8")
    return ended(lambda: review_document.main(["build", str(document), "--output", str(folder / "out")], environ={}))


def _report(folder: Path) -> object:
    """A fixture's pull.json and a recorded report whose record names its review, so report reaches the pair's check;
    the row makes that check refuse, and nothing is copied beside the fixture."""
    pull = {
        "repository": "review-document.local/notes",
        "number": 1,
        "title": "notes.md",
        "base_ref": "a",
        "head_ref": "b",
    }
    fixture = folder / "fixture"
    fixture.mkdir()
    (fixture / "pull.json").write_text(json_writer.dumps(pull), encoding="utf-8")
    recorded = folder / "canary" / "review.md"
    recorded.parent.mkdir()
    recorded.write_text("# Review\n", encoding="utf-8")
    named = {field: pull[field] for field in ("number", "title", "base_ref", "head_ref")}
    record = {"repository": pull["repository"], "pull_request": named}
    recorded.with_suffix(".json").write_text(json_writer.dumps(record), encoding="utf-8")
    outcome = forward(raised(review_document.DocumentError, lambda: review_document.report(fixture, recorded)), folder)
    return outcome, sorted(item.name for item in folder.iterdir())


def _resolve_recorded(folder: Path) -> object:
    entries: list[dict[str, Any]] = [{"resolved_flags": ["F1"]}]
    services = mock.Mock()
    services.flags_path.return_value = folder / "flags.json"
    with mock.patch.object(review_insights, "write_report") as written:
        outcome = forward(
            raised(
                review_insights.InsightError,
                lambda: review_insights._resolve_recorded(folder / "insights.json", {}, entries, "text", services),
            ),
            folder,
        )
    return outcome, entries, written.call_count


def _write_briefs(folder: Path) -> object:
    briefs = folder / "briefs"
    briefs.mkdir()
    with mock.patch.object(audit_repository.tempfile, "mkdtemp", return_value=str(briefs)):
        return forward(
            raised(audit_repository.AuditError, lambda: audit_repository.write_briefs([("alpha", "brief")])), folder
        )


def _remove_briefs(folder: Path) -> object:
    """A briefs folder that cannot itself be removed once its marker is gone, whose marker cannot be put back: the
    removal ends with both reasons and the step that is left, and the folder is left empty."""
    del folder  # remove_briefs takes only a folder directly in the temporary directory
    directory = Path(tempfile.mkdtemp(prefix=audit_repository.BRIEFS_PREFIX, dir=tempfile.gettempdir()))
    resolved = audit_repository.resolved_path(directory)
    try:
        marker = {"directory": resolved.as_posix()}
        (resolved / audit_repository.BRIEFS_MARKER).write_text(json.dumps(marker), encoding="utf-8")
        with mock.patch("pathlib.Path.rmdir", side_effect=OSError("in use")):
            outcome = raised(audit_repository.AuditError, lambda: audit_repository.remove_briefs(directory))
        return outcome.replace(resolved.as_posix(), "<briefs>"), sorted(entry.name for entry in resolved.iterdir())
    finally:
        for entry in resolved.iterdir():
            entry.unlink()
        resolved.rmdir()


def _coverage(folder: Path) -> object:
    """A reader's report no write can save, which leaves the briefs directory as it was."""
    del folder  # coverage takes only a folder directly in the temporary directory
    directory = audit_repository.resolved_path(
        Path(tempfile.mkdtemp(prefix=audit_repository.BRIEFS_PREFIX, dir=tempfile.gettempdir()))
    )
    marker = directory / audit_repository.BRIEFS_MARKER
    try:
        plan = {
            "head": "0" * 40,
            "area": "deployer",
            "briefs": {"deployer": ["deploy.py"]},
            "questions": ["absence"],
            "whole": True,
        }
        marker.write_text(json.dumps({"directory": directory.as_posix(), **plan}), encoding="utf-8")
        outcome = raised(
            audit_repository.AuditError,
            lambda: audit_repository.coverage(mock.Mock(), directory, directory / "deployer.md", ["1=1"]),
        )
        return outcome.replace(directory.as_posix(), "<briefs>"), sorted(entry.name for entry in directory.iterdir())
    finally:
        for entry in directory.iterdir():
            entry.unlink()
        directory.rmdir()


def _write_json(folder: Path) -> object:
    path = folder / "record.json"
    return raised(OSError, lambda: audit_repository.write_json(folder, path.name, {})), path.exists()


OUTSIDE_SCOPE = outside_review_runs.Scope(
    {"deployer": "0" * 40},
    {},
    "1" * 40,
    None,
    False,
    [outside_review_runs.Listed("deployer/plan.py", "M", "0" * 40, 1)],
    [outside_review_runs.Listed("deployer/plan.py", "M", "0" * 40, 1)],
)

REFUSALS: tuple[Row, ...] = (
    Row(
        "tools.deployable_report._write_results",
        DUMPS,
        lambda folder: forward(
            raised(DeployError, lambda: deployable_report._write_results(folder / "results.json", [])), folder
        ),
        f"DeployError: ERROR: Cannot write the results file: <tmp>/results.json: {REASON}\n"
        "Check that you can write --results and the folder that holds it, then run the command again.",
    ),
    Row("tools.context_probe.main", DUMPS, _context_probe, (1, "FAILED JsonWriteRefused\n", "")),
    Row("tools.new_skill.main", "tools.new_skill.scaffold", _new_skill(), (2, "", f"FAILED {REASON}\n")),
    Row(
        "tools.new_skill._main_repository",
        "tools.new_skill.scaffold_repository",
        _new_skill("--repository"),
        (2, "", f"FAILED {REASON}\n"),
    ),
    Row(
        "tools.outside_review.main",
        "tools.outside_review_runs.due",
        lambda _: ended(lambda: outside_review.main(["due"])),
        (1, f"FAILED {REASON}\n", ""),
    ),
    Row(
        "tools.outside_review_runs.write_prompt",
        "json_writer.write",
        lambda folder: forward(
            raised(
                outside_review_runs.ReviewError, lambda: outside_review_runs.write_prompt(folder, OUTSIDE_SCOPE, "")
            ),
            folder,
        ),
        f"ReviewError: cannot write the prompt in <tmp>/.outside-review; give the run a new clone: {REASON}",
    ),
    Row(
        "tools.outside_review_runs.write_record",
        DUMPS,
        lambda folder: raised(
            outside_review_runs.ReviewError,
            lambda: outside_review_runs.write_record(folder, outside_review_runs.Record("0" * 40)),
        ),
        f"ReviewError: cannot write docs/outside-reviews.json, which is unchanged: {REASON}",
    ),
    Row(
        "tools.plugin_build._json_file",
        DUMPS,
        lambda _: raised(plugin_build.BuildError, lambda: plugin_build._json_file("alpha", "plugin.json", {})),
        f"BuildError: plugin alpha: plugin.json cannot be written: {REASON}",
    ),
    Row(
        "tools.plugin_build.main",
        "tools.plugin_build.load_source",
        lambda _: ended(lambda: plugin_build.main([])),
        (1, f"FAILED {REASON}\n", ""),
    ),
    Row(
        "tools.plugin_canary.main",
        "tools.plugin_canary.canary",
        _plugin_canary,
        (
            1,
            f'FAILED "{REASON}"\nHOME_KEPT "<tmp>/home" "the run failed, so its transcripts stay for reading; '
            'remove it with --remove-home"\n',
            "",
        ),
    ),
    Row(
        "tools.plugin_release.build",
        DUMPS,
        _plugin_release_build,
        (f"ReleaseError: .claude-plugin/marketplace.json cannot be written: {REASON}", []),
    ),
    Row(
        "tools.plugin_release.main",
        "tools.plugin_release.build",
        lambda _: ended(lambda: plugin_release.main(["build", "v1.0.0"])),
        (1, f"FAILED {REASON}\n", ""),
    ),
    Row(
        "tools.skill_evals.record_reading",
        "tools.skill_evals.read_sample",
        _skill_evals,
        ((1, f'FAILED "{REASON}"\n', ""), "results\n"),
    ),
    Row(
        "tools.skill_reference.main",
        "tools.skill_reference.problems",
        lambda _: ended(lambda: skill_reference.main(["--root", str(REPOSITORY)])),
        (2, "", f"FAILED {REASON}\n"),
    ),
    Row(
        "deployer.check.execute",
        "deployer.tools.probe",
        deploy_run("check"),
        (1, printed((f"ERROR: Could not finish the check: {REASON}", DEBUG_HINT))),
    ),
    Row(
        "deployer.journal.Journal.write",
        DUMPS,
        _deployer_error(_journal),
        f"DeployError: ERROR: Cannot write the journal <tmp>/journal.jsonl: {REASON}\n{DEBUG_HINT}",
    ),
    Row(
        "deployer.journal._record_deletion",
        DUMPS,
        _record_deletion,
        f"OSError: [Errno 22] its record cannot be journaled: {REASON}: '<tmp>/journal.jsonl'",
    ),
    Row(
        "deployer.manifest.Manifest.save",
        DUMPS,
        _deployer_error(_manifest),
        f"DeployError: ERROR: Cannot write the manifest <tmp>/manifest.json: {REASON}\n{DEBUG_HINT}",
    ),
    Row(
        "deployer.pipeline._execute",
        "deployer.pipeline._prepare",
        deploy_run("--all"),
        (1, printed((f"ERROR: Could not prepare the deployment: {REASON}", DEBUG_HINT))),
        "preparing",
    ),
    Row(
        "deployer.pipeline._execute",
        "deployer.pipeline._claim",
        deploy_run("--all"),
        (1, printed(FOUND, (f"ERROR: Could not prepare the deployment: {REASON}", DEBUG_HINT))),
        "claiming",
    ),
    Row(
        "deployer.pipeline._dry_run",
        "deployer.plan.build",
        deploy_run("--all", "--dry-run"),
        (
            1,
            printed(
                FOUND,
                ("Selected 1 item (1 skill):", "  alpha"),
                # The dry run's success line follows its last read of the home, so a refusal there comes first.
                (f"ERROR: Could not finish the dry run: {REASON}", DEBUG_HINT),
            ),
        ),
    ),
    Row(
        "deployer.source.discover",
        "deployer.source._discover_directories",
        deploy_run("--all", "--dry-run"),
        (
            1,
            printed(
                (
                    f"ERROR: Could not read the skill source: {REASON}",
                    "Check that this checkout is complete and that you can read it, then retry.",
                    DEBUG_HINT,
                )
            ),
        ),
    ),
    Row(
        "deployer.verify.execute",
        "deployer.verify._verify",
        deploy_run("verify", deploy_first=True),
        (1, printed((f"ERROR: Could not finish verifying the adapters: {REASON}", DEBUG_HINT))),
    ),
    Row(
        "audit_ai_config.main",
        "audit_ai_config.format_json",
        _audit_ai_config,
        (1, f"FAILED the JSON report cannot hold a value the audit found: {REASON}\n", ""),
    ),
    Row(
        "mcp_handshake.Session.send",
        DUMPS,
        lambda _: raised(RuntimeError, lambda: mcp_handshake.Session(mock.Mock()).send({"method": "initialize"})),
        f"RuntimeError: cannot send the server's value back: {REASON}",
    ),
    Row(
        "mcp_handshake.handshake",
        "mcp_handshake._initialize_and_list",
        _handshake(lambda *_, **__: _running_server()),
        f"RuntimeError: could not talk to the server: {REASON}",
        "talking",
    ),
    Row(
        "mcp_handshake.handshake",
        "mcp_handshake.streaming",
        _handshake(None),
        f"RuntimeError: could not start: {REASON}",
        "starting",
    ),
    Row(
        "memory_audit.audit_lines",
        DUMPS,
        _memory_audit,
        (1, [f"FAILED the audit report cannot be written: {REASON}"]),
    ),
    Row("review_config.load_config", "review_config.validate_config", _load_config, f"ConfigurationError: {REASON}"),
    Row(
        "powershell_commands.listed",
        DUMPS,
        lambda _: raised(powershell_commands.PowerShellUnread, lambda: powershell_commands.read(["Get-Item x"])),
        f"PowerShellUnread: the sources cannot be handed to pwsh: {REASON}",
    ),
    Row(
        "hook_decision.denial",
        "hook_decision._denial_text",
        lambda _: hook_decision.denial("refused", "fixed"),
        '{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", '
        '"permissionDecisionReason": "fixed"}}',
        once=True,
    ),
    Row(
        "review_dispatch.REVIEWER_REFUSALS",
        "review_dispatch.materialized_reviewer_entrypoint",
        _reviewer_refusals,
        f"PipelineError: owner/name#1: the reviewer is not what prepare materialized: {REASON}",
    ),
    Row("review_guard._append_entries", DUMPS, _append_entry, ""),
    Row(
        "review_io.atomic_write_json",
        DUMPS,
        _atomic_write_json,
        (f"PersistenceError: Cannot write <tmp>/record.json: {REASON}", False),
    ),
    Row("review_run.EXPECTED_ERRORS", DUMPS, _expected_errors_of_the_pipeline, (1, f"FAILED {REASON}\n", "")),
    Row(
        "review_runtime.verify_github_tarball",
        "review_runtime._listed_blobs",
        _tarball,
        f"RuntimeContractError: GitHub's tarball of owner/name@0123456789ab cannot be checked: {REASON}; set "
        "checkout_path for this repository to snapshot it from git objects",
    ),
    Row("review_source.main", "review_source.source_file", _source_main, (1, f"FAILED {REASON}\n", "")),
    Row(
        "skill_inventory.main",
        "skill_inventory.findings",
        lambda _: ended(lambda: skill_inventory.main(["findings", "report.md", "demo"])),
        (1, f"FAILED cannot write the findings file: {REASON}\n", ""),
    ),
    Row(
        "flag_review_finding.main",
        "flag_review_finding.run",
        lambda _: ended(lambda: flag_review_finding.main(["list"])),
        (1, f"FAILED {REASON}\n", ""),
    ),
    Row(
        "review_document.main",
        "review_document.write_fixture",
        _document_main,
        (1, f"FAILED {REASON}\n", ""),
    ),
    Row(
        "review_document.write_fixture",
        DUMPS,
        _write_fixture,
        (f"DocumentError: notes.md cannot be held in a fixture: {REASON}", False),
    ),
    Row(
        "review_document.report",
        "review_document.validate_record_pair",
        _report,
        (f"DocumentError: <tmp>/canary/review.md is not a report finalize recorded: {REASON}", ["canary", "fixture"]),
    ),
    Row(
        "review_insights.EXPECTED_ERRORS",
        "review_insights.working_scope",
        lambda _: ended(lambda: review_insights.main(["scope"], services=mock.Mock())),
        (1, f"FAILED {REASON}\n", ""),
    ),
    Row(
        "review_insights._resolve_recorded",
        "review_insights.resolve_flag",
        _resolve_recorded,
        (
            f"InsightError: The decision is recorded in <tmp>/insights.json, but flags F1 could not be resolved: "
            f"{REASON}; decide again to resolve them",
            [{"resolved_flags": []}],
            1,
        ),
    ),
    Row(
        "dashboard_pipeline.EXPECTED_ERRORS",
        "dashboard_pipeline.update",
        lambda folder: ended(lambda: dashboard_main(["update", "--input", str(folder / "input.json")], mock.Mock())),
        (1, f"FAILED {REASON}\n", ""),
    ),
    Row("audit_repository.write_json", DUMPS, _write_json, (f"OSError: {REASON}", False)),
    Row(
        "audit_repository.write_briefs",
        DUMPS,
        _write_briefs,
        f"AuditError: cannot write the briefs marker <tmp>/briefs/{audit_repository.BRIEFS_MARKER}: {REASON}",
    ),
    Row(
        "audit_repository.coverage",
        DUMPS,
        _coverage,
        (
            f"AuditError: cannot write a coverage report in <briefs>: {REASON}",
            [audit_repository.BRIEFS_MARKER],
        ),
    ),
    Row(
        "audit_repository.remove_briefs",
        DUMPS,
        _remove_briefs,
        (
            f"AuditError: cannot remove <briefs>: in use; its marker {audit_repository.BRIEFS_MARKER} cannot be put "
            f"back ({REASON}), so remove-briefs no longer knows the folder: delete it yourself",
            [],
        ),
    ),
)


def refusing(refusal: Exception, once: bool) -> Callable[..., object]:
    """A patched step's side effect: the refusal raised on every call, or, once, on the first call alone, after which
    mock.DEFAULT has the mock call the step it wraps, however many times the place calls it again."""
    calls = itertools.count()

    def effect(*_: object, **__: object) -> object:
        if not once or next(calls) == 0:
            raise refusal
        return mock.DEFAULT

    return effect


def _id(row: Row) -> str:
    return f"{row.place} {row.label}".strip()


@pytest.mark.parametrize("row", REFUSALS, ids=_id)
def test_each_place_ends_a_refused_write_as_its_contract_says(row: Row, tmp_path: Path) -> None:
    effect = refusing(JsonWriteRefused(REASON), row.once)
    with mock.patch(row.step, side_effect=effect, wraps=pkgutil.resolve_name(row.step)) as step:
        outcome = row.drive(tmp_path)
    assert step.called, f"{row.place} never reached {row.step}"
    assert outcome == row.outcome


@pytest.mark.parametrize("folder", [PurePosixPath("/srv/base"), PureWindowsPath("D:/base")], ids=str)
def test_a_folder_is_written_tmp_as_printed_and_as_an_os_error_quotes_it(folder: PurePath) -> None:
    printed = f"Cannot write {folder / 'journal.jsonl'}"
    quoted = f"OSError: {OSError(22, REASON, str(folder / 'journal.jsonl'))}"
    assert forward(printed, folder) == "Cannot write <tmp>/journal.jsonl"
    assert forward(quoted, folder) == f"OSError: [Errno 22] {REASON}: '<tmp>/journal.jsonl'"


def test_a_once_step_refuses_its_first_call_and_runs_the_step_it_wraps_on_every_later_call() -> None:
    step = mock.Mock(side_effect=refusing(JsonWriteRefused(REASON), True), wraps=lambda value: value * 2)
    with pytest.raises(JsonWriteRefused):
        step(1)
    assert [step(value) for value in range(2, 5)] == [4, 6, 8]


def test_any_other_step_refuses_every_call() -> None:
    step = mock.Mock(side_effect=refusing(JsonWriteRefused(REASON), False), wraps=lambda value: value * 2)
    for value in range(1, 4):
        with pytest.raises(JsonWriteRefused):
            step(value)
    assert step.call_count == 3


def test_every_place_that_catches_the_refusal_has_a_row_and_every_row_a_place() -> None:
    places = set(refusal_scan.repository_places())
    rows = {row.place for row in REFUSALS}
    assert sorted(places - rows) == [], "add a row to REFUSALS for each place that catches the refusal"
    assert sorted(rows - places) == [], "remove each row whose place no longer catches the refusal"


def test_the_scan_finds_each_spelling_of_the_refusal_and_nothing_else() -> None:
    source = (
        "import json_writer\n"
        "from json_writer import JsonWriteRefused as Refused\n"
        "ERRORS = (OSError, json_writer.JsonWriteRefused)\n"
        "OTHER = (OSError,)\n\n\n"
        "def caught():\n    try:\n        pass\n    except Refused:\n        pass\n\n\n"
        "def family():\n    try:\n        pass\n    except json_writer.CONTENT_ERRORS:\n        pass\n\n\n"
        "def written():\n    return json_writer.dumps({})\n\n\n"
        "class Holder:\n    def method(self):\n"
        "        with contextlib.suppress(json_writer.JsonWriteRefused):\n            pass\n"
    )
    assert refusal_scan.catching_places("module", source) == [
        "module.ERRORS",
        "module.caught",
        "module.family",
        "module.Holder.method",
    ]
    assert refusal_scan.catching_places("module", "def unrelated():\n    raise JsonWriteRefused\n") == []
