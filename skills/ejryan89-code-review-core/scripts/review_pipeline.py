"""Deterministic review steps, so an orchestrating agent only dispatches reviewers.

    enumerate  list the pull requests a batch run should review, to a batch file (by default in a new
               temporary directory): LISTED, or REPOSITORY_FAILED with the reason, for each repository, PULL for
               each pull request, and last BATCH <file>, which records a repository that failed for advance too
    prepare    fetch pull requests, snapshot each head, load its reviewer, write the request and prompts; or, as a
               fixture canary, read each pull request from a local fixture directory and nothing from GitHub
    dispatch   start the Copilot CLI host for a prepared run, detached, and return (copilot-cli runtime only)
    next-role  hand the orchestrating session the next role of an inline run to work itself, once the run's
               sealed files are unchanged
    wait       wait a bounded time for that host: its result, its failure, or how long it has run
    workflow   write a Claude Code Workflow script that starts every role of several runs at once
    wait-reviewers  wait a bounded time for the Workflow's reviewers: which roles are ready, running, or overdue
    check      validate reviewer results; set aside invalid ones and say which roles to rerun
    validate-result  tell a reviewer whether check would accept its result, changing nothing
    finalize   assemble each result and commit its review record (or a canary pair)
    unfinalized  list the prepared runs that never reached finalize, each its pull request's failure
    advance    move each fully enumerated repository's merged-pull watermark after a batch

    inspect-reviewer   say whether a repository's review skill runs as one reviewer or needs a manifest
    validate-reviewer  prove a repository reviewer's files, patterns, and routing without running a review

Every command prints machine-readable lines on stdout, an expected failure as a `FAILED <reason>` line.
`prepare` takes any number of pull requests, each as owner/repo#number or its URL, or a batch file. One given with no
option is re-reviewed when the archive holds a review of it, and reviewed for the first time otherwise. `prepare`
prepares them four at a time, and keeps the runs it publishes in a run list it names in a `RUNS <file> pending=<n>`
line, which ends `unwritten` when a write of the list failed; `prepare --runs <file>` prepares the next four, and one
that cannot read that list ends `RUNS <file> pending=0 unread`.
`workflow`, `wait-reviewers`, `check`, `finalize`, and `unfinalized` take that list as `--runs <file>` in place of
one `--run` per run directory, so the orchestrator never carries run directories from one command to the next. Each
pull request or run succeeds or fails on its own, and every line names its pull request. A fixture's listed run also
names its fixture directory, and a recorded run the Markdown report `finalize` recorded, so a caller pairs each report
with the fixture it reviewed from the run list alone.

Exit status:
  0  the command's result, a state to poll again (RUNNING) included
  1  findings to act on (RETRY, INVALID, UNFINALIZED, UNPREPARED), a REPOSITORY_FAILED line, or a FAILED <reason>
     line
  2  a usage error, before any work
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))
from console import INTERRUPTED_EXIT, INTERRUPTED_LINE, failed_line, run_main

import argparse
import contextlib
import functools
import os
import shutil
import tempfile
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, NamedTuple

import file_presence
import json_writer
import private_folder
import whole_number
from flat_text import single_line
from github_client import GitHubError
from path_containment import overlaps, refused_in, resolved_path
from review_archive import archive_head, commit_record, pull_directory, pull_records, record_paths, refuse_unrecordable
from review_batches import (
    LISTED_RUN_HASH,
    MAX_PREPARE_PULLS,
    RUN_LIST_FILE,
    RUN_LIST_PREFIX,
    RUN_STATUSES,
    advance_watermarks,
    batch_selectors,
    enumerate_batch,
    listed_runs,
    load_run_list,
    new_run_list,
    unchanged_contributions,
    worked_by_subagents,
)
from review_binaries import (
    BINARY_FACTS,
    BinaryFacts,
    Deletion,
    SearchError,
    checkout_deletions,
    gather,
    github_deletions,
)
from review_canary import (
    fixture_change,
    fixture_prior,
    read_fixture_pull,
    read_prior_records,
    require_prior_of,
    write_prior_records,
)
from review_config import PI_HOST, default_config_path, load_config, refuse_pi
from review_dispatch import (
    MAX_WAIT_SECONDS,
    SCRIPT_BEGIN,
    SCRIPT_END,
    check_run,
    checked_results,
    cited_failure,
    cited_source,
    count_reads,
    diff_reads,
    dispatch_copilot,
    guard_errors,
    next_role,
    read_plan,
    reviewer_seconds,
    role_errors,
    run_host,
    unfinalized_selector,
    validate_result,
    verify_reviewer,
    wait_for_host,
    wait_for_reviewers,
    workflow_script,
)
from review_flags import default_flags_path, load_store
from review_github import GitHubClient
from review_guard import RUN_PREFIX, RUN_SCHEMA_VERSION, assembled_result, attempt_files
from review_io import (
    PersistenceError,
    TooLargeToRead,
    atomic_write_json,
    atomic_write_text,
    map_in_order,
    read_diff,
    read_json,
    working_path,
)
from review_languages import Language, LanguageError, available_languages
from review_operation import (
    PlannedCoverage,
    ReportInputs,
    ReviewedCommits,
    ReviewOperationError,
    archive_base,
    commit_adapter_result,
    parse_pull_selector,
    pull_selector,
    reviewed_head,
    validate_canary_pull,
)
from review_records import (
    FAILING_CONCLUSIONS,
    RE_REVIEW_SCOPES,
    CarriedFinding,
    CiResults,
    ClosingIssues,
    Comment,
    LedgerEntry,
    MeasuredWith,
    ReviewRecord,
    Scope,
    another_review,
    carried_findings,
    describe_scope,
    diff_state,
    ledger_history,
    ledger_summary,
    noted_count,
    payload_hash,
    snapshot_seconds,
    validate_record_pair,
)
from review_reporting import _print_ready, _print_settings, reviewer_summaries, stats_lines
from review_reviewer_setup import (
    GENERIC_REVIEWER,
    _configured_entry,
    _materialize_reviewer,
    fixture_reviewer,
    inspect_reviewer,
    validate_reviewer,
)
from review_run import (
    EXPECTED_ERRORS,
    MAX_RETRIES,
    RECORDED_FILE,
    RUN_FILE,
    SOURCE_REPOSITORY,
    PipelineError,
    RunRole,
    RunState,
    Services,
    _sha256,
    _write_run,
    apply_default_model,
    command_script,
    failure_reason,
    load_run,
    mark_dispatched,
    remove_run,
    run_dispatch,
    self_check_command,
    started_efforts,
    verify_prepared,
    verify_seal,
)
from review_runtime import (
    CI_ANNOTATIONS_READ,
    CI_FAILING_GIVEN,
    CI_RESULTS_FILE,
    CLOSING_ISSUES_FILE,
    CLOSING_ISSUES_MAXIMUM,
    PULL_REQUEST_BODY_FILE,
    REVIEW_DISPATCHES,
    SNAPSHOT_FETCHABLE,
    SNAPSHOT_HELD,
    PrepareGitRunner,
    RuntimeContractError,
    build_adapter_request,
    choose_dispatch,
    given_body,
    given_ci_results,
    given_closing_issues,
    review_coverage,
    search_source,
    stamp_source_snapshot,
    write_adapter_request,
)

# Each gather catches its own module's SearchError, so the shared-path search raises that module's, by its own name.
from review_shared_paths import SHARED_PATH_LEADS, SharedPathLeads
from review_shared_paths import SearchError as SharedPathSearchError
from review_shared_paths import gather as gather_shared_paths
from review_snapshot import (
    ChangeRead,
    DocumentDiffs,
    PullDiff,
    _base_reader,
    _document_diffs,
    _fetch_diff,
    _retake_snapshot,
    _snapshot,
    _snapshot_reads,
    _write_diff,
    settle_gaps,
)
from review_source import source_commands
from review_specialists import (
    CitedFileError,
    adds_file,
    assemble,
    build_plan,
    changed_documents,
    generic_instructions_hashes,
    parse_unified_diff,
    raised_effort,
    renamed_from,
    render_entrypoint_prompt,
    reviewer_models,
    role_diff_file,
    role_summaries,
    write_entrypoint_analyzers,
)
from review_vocabularies import CoverageGapReason, guard_runs
from snapshot_manifest import held_sources

PRINT_ALLOWED = {
    "_print_workflow_script": "prints the Workflow script, many lines by design, between the markers the "
    "orchestrating session copies it whole from",
}
OPTION_DEFAULT_ALLOWED = {
    "--re-review": "the empty selector is the bare form, which prepare refuses without --fixture and, with one, takes "
    "only beside --prior",
    "--canary": "the empty selector is the bare form, which makes each other pull request or fixture an isolated "
    "canary review and names no pull request of its own",
}
# Seconds between finalize's attempts to remove a recorded run whose files another process, such as antivirus or the
# exiting Copilot CLI host, still holds open.
RUN_REMOVAL_DELAYS = (0.25, 0.5, 1.0, 2.0)


def choose_scope(
    requested: str,
    previous: ReviewRecord,
    patches: dict[str, dict[str, Any]],
    *,
    thresholds: dict[str, Any],
    entrypoint: bool,
) -> tuple[Scope, set[str] | None]:
    """How much of a pull request a re-review covers: the record's scope, and the files to review in full for
    an incremental pass (None for a full one).

    A file counts as changed when its patch fingerprint differs from the previous review's, or it was not in
    that review. A previous review recorded without fingerprints cannot be compared, so it gets a full pass.
    An incremental pass also reviews in full each file of the pull request the previous record left unreviewed,
    changed or not: no reviewer has seen it, so a reviewer that covers it on this head reviews it, and one that
    does not leaves it in this record's `uncovered_files` too.
    """
    earlier = previous["review"].get("patches")
    changed = (
        None
        if earlier is None
        else {
            path for path, patch in patches.items() if path not in earlier or earlier[path]["sha256"] != patch["sha256"]
        }
    )
    lines_total = sum(patch["lines"] for patch in patches.values())
    lines_changed = None if changed is None else sum(patches[path]["lines"] for path in changed)
    if requested == "full":
        used, reason = "full", "a full re-review was requested"
    elif changed is None:
        used, reason = "full", "the earlier review recorded no patches to compare with"
    elif entrypoint:
        used, reason = "full", "the repository's reviewer runs as one entrypoint, which always reviews everything"
    elif requested == "incremental":
        used, reason = "incremental", "an incremental re-review was requested"
    else:
        share = lines_changed / lines_total if lines_total else len(changed) / len(patches)
        if share >= thresholds["full_share"]:
            used, reason = "full", f"at least {thresholds['full_share']:.0%} of the changed lines differ"
        elif lines_changed >= thresholds["full_lines"]:
            used, reason = "full", f"at least {thresholds['full_lines']} changed lines differ"
        else:
            used, reason = "incremental", "the change since then is under the full-review thresholds"
    scope: Scope = {
        "requested": requested,
        "since_version": previous["review"]["version"],
        "files_changed": None if changed is None else len(changed),
        "files_total": len(patches),
        "lines_changed": lines_changed,
        "lines_total": lines_total,
        "used": used,
        "reason": reason,
    }
    if used != "incremental" or changed is None:
        return scope, None
    return scope, changed | unreviewed_files(previous, patches)


def unreviewed_files(previous: ReviewRecord, patches: Mapping[str, object]) -> set[str]:
    """Each file of the pull request, as `patches` names its files, that the previous record left unreviewed:
    no reviewer has seen it."""
    coverage = previous["review"].get("coverage")
    unseen = coverage.get("uncovered_files", []) if coverage else []
    return {path for path in unseen if path in patches}


def _skip(selector: str, reason: str) -> dict[str, Any]:
    return {"status": "skip", "selector": selector, "reason": reason}


def _already_reviewed(
    github: GitHubClient, repository: str, pull: dict[str, Any], reviewed: ReviewedCommits
) -> str | None:
    """Why `pull` needs no review, given the commits its latest review read; None when it needs one.

    Its head and base commit as that review read them, or its head under a legacy review, which recorded no base, need
    none. Its head on another base, as once GitHub retargets a pull request whose lower one in a stack was
    squash-merged, needs none only when `unchanged_contributions` finds its merge base with that base the one it had
    with the base it was reviewed on, which leaves its diff as reviewed: another merge base, one GitHub cannot name,
    or a comparison that fails for this pull request alone has it reviewed, and a failure every later GitHub call
    would meet too is raised. A moved head is always reviewed."""
    head = pull["headRefOid"]
    if reviewed.covers(pull):
        return f"head {head[:12]} is already reviewed"
    if reviewed.head_sha != head or reviewed.base_sha is None:
        return None
    if pull["number"] not in unchanged_contributions(github, repository, [(pull, reviewed)]):
        return None
    return f"head {head[:12]} is already reviewed, and its changes on base {pull['baseRefOid'][:12]} are unchanged"


# The note of a first review given a --scope, which only a re-review has a use for.
FIRST_REVIEW_NOTE = "This is a first review, which covers everything, so --scope does not apply."


def _passed_over(archive_root: Path, repository: str, number: int, reviewed: dict[str, Any] | None) -> list[str]:
    """A note for each trace the archive holds of a review `reviewed` does not account for, none of which can be read:
    the next version's report without its record, and a migrated index that is not valid."""
    directory = pull_directory(archive_root, repository, number)
    latest = reviewed["version"] if reviewed is not None else None
    _, report = record_paths(directory, 1 if latest is None else latest + 1)
    notes = []
    if file_presence.is_occupied(report):
        notes.append(
            f"{report.name} is in the archive without its record, so that review was interrupted or its record is "
            "gone; this review carries none of its findings."
        )
    legacy = directory / "legacy-review.json"
    if reviewed is None and file_presence.is_occupied(legacy):
        notes.append(f"{legacy.name} is not a valid legacy review index, so this first review starts without it.")
    return notes


def _review_history(
    archive_root: Path,
    repository: str,
    pull: dict[str, Any],
    github: GitHubClient,
    *,
    re_review: bool,
    follow: bool,
    force: bool,
    notes: list[str],
) -> tuple[str, ReviewRecord | None, list[CarriedFinding]] | str:
    """What the archive says a review of `pull` starts from: its mode, the previous record, and the prior findings.
    One that is to `follow` is a re-review when the archive holds a review of it, and an initial review otherwise.
    The reason to skip it instead when `_already_reviewed` gives one and the review is not forced."""
    number = pull["number"]
    selector = f"{repository}#{number}"
    reviewed = reviewed_head(archive_root, repository, number)
    if re_review and reviewed is None:
        raise PipelineError(f"{selector} has no review yet; run review-prs {selector}")
    re_review = re_review or (follow and reviewed is not None)
    passed_over = _passed_over(archive_root, repository, number, reviewed) if follow else []
    if reviewed is not None and not force:
        commits = ReviewedCommits(reviewed["head_sha"], reviewed["base_sha"])
        reason = _already_reviewed(github, repository, pull, commits)
        if reason is not None:
            return reason
    if follow and reviewed is not None and reviewed["source"] == "record":
        notes.append(
            f"This re-review follows review v{reviewed['version']} and carries its open findings; --fresh starts over."
        )
    notes.extend(passed_over)
    if re_review and reviewed is not None and reviewed["source"] == "legacy":
        notes.append("This initial review supersedes the migrated legacy review.")
        return "initial", None, []
    if re_review:
        # Every finding no review has closed, not only the latest review's: one a review only judged still
        # present would otherwise never be offered again.
        records = pull_records(archive_root, repository, number)
        return "re-review", records[-1], carried_findings(records, load_store(default_flags_path())["flags"])
    return "initial", None, []


def _write_request(
    request_path: Path,
    *,
    mode: str,
    repository: str,
    number: int,
    pull: dict[str, Any],
    diff_path: Path,
    source: Path,
    manifest: dict[str, Any],
    prior: list[CarriedFinding],
    comments: list[Comment],
    gaps: Mapping[str, CoverageGapReason],
    unreviewed_suffixes: tuple[str, ...] = (),
    closing_issues: tuple[list[dict[str, Any]], int] | None = None,
    ci: tuple[dict[str, Any], CiResults] | None = None,
    leads: SharedPathLeads | None = None,
    binaries: Mapping[str, BinaryFacts | None] | None = None,
) -> None:
    """The adapter request, whose unavailable sources include every changed path of `gaps`, whose change no reviewer
    could be given whole, with its reason there, which is then no unreviewed file, and beside it the file of the pull
    request's description, which is never prompt text, and, when `closing_issues` gives them with how many GitHub links,
    the file of the closing issues, which is never prompt text either, and, when `ci` gives the file and account
    `given_ci_results` writes of the head's check runs, the file of them. `leads`, the change's shared-path leads, are
    written under SHARED_PATH_LEADS when they name a lead or a candidate the run left unchecked. `binaries` holds the
    facts `_binary_facts` gathered for each unreviewed file, which the coverage holds under BINARY_FACTS when there is
    any."""
    body = pull.get("body", "")
    body_path = request_path.parent / PULL_REQUEST_BODY_FILE
    atomic_write_text(body_path, given_body(body))
    closing: tuple[Path, ClosingIssues] | None = None
    if closing_issues is not None:
        issues_file, account = given_closing_issues(*closing_issues, repository)
        closing = (request_path.parent / CLOSING_ISSUES_FILE, account)
        atomic_write_text(closing[0], json_writer.dumps(issues_file, indent=2, ensure_ascii=False) + "\n")
    ci_named: tuple[Path, CiResults] | None = None
    if ci is not None:
        ci_named = (request_path.parent / CI_RESULTS_FILE, ci[1])
        atomic_write_text(ci_named[0], json_writer.dumps(ci[0], indent=2, ensure_ascii=False) + "\n")
    request = build_adapter_request(
        mode=mode,
        repository=repository,
        pull_number=number,
        base_ref=pull["baseRefName"],
        head_ref=pull["headRefName"],
        base_sha=pull["baseRefOid"],
        head_sha=pull["headRefOid"],
        title=pull["title"],
        url=pull["url"],
        diff_path=diff_path,
        source_snapshot_root=source,
        prior_findings=prior,
        github_comments=comments,
        snapshot=manifest,  # prepare materialized and verified it, in this call
        body=(body_path, len(body)),
        closing_issues=closing,
        unreviewed_suffixes=unreviewed_suffixes,
    )
    if ci_named is not None:  # the file prepare wrote just above
        request["pull_request"]["ci"] = {"file": str(ci_named[0]), **ci_named[1]}
    coverage = request["coverage"]
    if reasons := {**coverage.get("unavailable_reasons", {}), **_gap_reasons(gaps, manifest)}:
        coverage["unavailable_sources"] = sorted(reasons)
        coverage["unavailable_reasons"] = dict(sorted(reasons.items()))
    coverage["unreviewed_files"] = {
        path: suffix for path, suffix in coverage["unreviewed_files"].items() if path not in gaps
    }
    if given := {path: (binaries or {}).get(path) for path in coverage["unreviewed_files"]}:
        coverage[BINARY_FACTS] = given
    if leads is not None and (leads["leads"] or leads["unchecked"]):
        request[SHARED_PATH_LEADS] = leads
    write_adapter_request(request_path, request)


def _gap_reasons(gaps: Mapping[str, CoverageGapReason], manifest: dict[str, Any]) -> dict[str, CoverageGapReason]:
    """`gaps` with each file whose patch GitHub left out told apart by whether the snapshot of `manifest` holds it for
    a reviewer to read in place of its patch."""
    return {
        path: "patch-and-source-left-out"
        if reason == "patch-left-out" and not held_sources(manifest, [path])
        else reason
        for path, reason in gaps.items()
    }


def _shared_path_leads(
    parsed: Mapping[str, Mapping[str, Any]],
    *,
    reviewed: set[str] | None,
    gaps: Collection[str],
    source: Path,
    held: Mapping[str, str],
    checkout: Path | None,
    repository: str,
    head: str,
) -> SharedPathLeads:
    """The change's shared-path leads, from the files a reviewer is given whole: on an incremental re-review only those
    changed since the last review, and never one of `gaps`, such as one the snapshot could not hold, whose function no
    reviewer can read. A file the change adds is no caller the base already had, one of `gaps` too.
    Callers are searched as `source-search` searches the head: in the checkout's commit when the snapshot is lazy."""

    def search(pattern: str) -> tuple[list[tuple[str, str, str]], bool]:
        try:
            return search_source(checkout, source, pattern, repository=repository, commit=head)
        except RuntimeContractError as exc:
            raise SharedPathSearchError(str(exc)) from exc

    blocks = {path: entry["block"] for path, entry in parsed.items() if path not in gaps}
    added = {path for path, entry in parsed.items() if adds_file(entry["block"])}
    return gather_shared_paths(blocks, new_files=added, reviewed=reviewed, search=search, held=held)


def _binary_facts(
    review: _Review,
    parsed: Mapping[str, Mapping[str, Any]],
    *,
    diff_path: Path,
    manifest: dict[str, Any],
    source: Path,
    gaps: Collection[str],
    repository_path: Path | None,
    lazy: bool,
    services: Services,
) -> dict[str, BinaryFacts | None]:
    """The facts of each changed binary the review does not read: its references searched in the head snapshot, as
    `source-search` searches it, and whether a commit of the pull request deleted an added one earlier, asked of the
    checkout's history when there is one and of GitHub otherwise."""
    unreviewed = review_coverage(diff_path, manifest, review.unreviewed_suffixes)["unreviewed_files"]
    unreviewed = {path: suffix for path, suffix in unreviewed.items() if path not in gaps}
    if not unreviewed:
        return {}
    head = review.pull["headRefOid"]

    def search(pattern: str) -> tuple[list[tuple[str, str, str]], bool]:
        try:
            return search_source(
                repository_path if lazy else None, source, pattern, repository=review.repository, commit=head
            )
        except RuntimeContractError as exc:
            raise SearchError(str(exc)) from exc

    def deletions(paths: list[str]) -> dict[str, Deletion]:
        if repository_path is not None:
            return checkout_deletions(repository_path, review.pull["baseRefOid"], head, paths, runner=services.git)
        github = services.github
        return github_deletions(
            paths,
            head=head,
            pull_commits=lambda: github.list_pull_commit_ids(review.repository, review.number),
            path_commits=lambda path: github.list_path_commit_ids(review.repository, head, path),
            removed_in=lambda commit: github.removed_paths(review.repository, commit),
        )

    blocks = {path: parsed[path]["block"] for path in unreviewed if path in parsed}
    return gather(unreviewed, blocks, search=search, deletions=deletions, globs=review.binary_reference_globs)


def _make_run(run: Path, given: Path | None, *, runtime: str, inline: bool, generic: bool) -> None:
    """Refuse a run whose prompts would give its reviewers a self-check or source command naming a run or script path
    their double quotes cannot keep, by rendering each, which raises the refusal naming the path and the remedy, and
    only then make the run's folder, so a refused run directory is never made; all before the snapshot is fetched.

    The commands are rendered by the dispatch the run's reviewers will have: the `generic` reviewer's, and a repository
    reviewer's as an entrypoint, which only reading its manifest, after the snapshot, tells. Only an entrypoint the
    Copilot CLI host reviews gives no command, since that host renders its prompt again without them. So a repository
    reviewer on Copilot CLI, not inline, whose manifest turns out to name specialists, or that falls back to the generic
    reviewer, is the one run refused for such a path only once `_write_roles` renders its commands, after the
    snapshot."""
    if choose_dispatch(runtime, "generic" if generic else "entrypoint", inline=inline) != "copilot-host":
        self_check_command(run, "role")
        source_commands(run, "role", script=command_script("review_source.py"))
    # A given run directory is made by the path as given, which never creates a folder through a link.
    (run if given is None else given).mkdir(parents=True, exist_ok=True)


def _source_commands(run: Path, role: str, script: str, lazy: bool) -> tuple[str | None, str]:
    """A role's `source-file` command, only for a lazy snapshot, which leaves files to fetch, and its `source-search`,
    for every snapshot, so a reviewer searches the code where the runtime gives it no Grep or Glob."""
    fetch, search = source_commands(run, role, script=script)
    return (fetch if lazy else None), search


class ReviewerDefaults(NamedTuple):
    """The configuration's model and effort for a reviewer whose specialist names neither: its `reviewer_model` and
    `reviewer_effort`, each None for the session's; and the language guidance the review's scope may give its roles,
    as `_languages` reads it."""

    model: str | None
    effort: str | None
    languages: Sequence[Language] = ()


class Hosting(NamedTuple):
    """How a run's reviewers are started: whether the reviewer guard holds them, and whether their prompts give the
    self-check and source commands, which the Copilot CLI host's prompt, rendered again by that host, does not."""

    guarded: bool
    commands: bool


class PlanChange(NamedTuple):
    """What the plan is given of the change beside its diff: the files a re-review reviews in full, None for every
    file; each changed file whose patch GitHub's files API left out, with the lines GitHub counts it adding, or None
    where it gives no count, which a specialist's size effort counts; the scope `run.json` records, None for an
    initial review; and each file of the pull request the previous record left unreviewed, empty for an initial
    review. The plan decides with the last two, once, whether each role is held to a source read."""

    review_files: set[str] | None
    omitted: Mapping[str, int | None]
    scope: Scope | None
    unseen: set[str]


def _guidance_root(config: dict[str, Any], run: Path) -> Path | None:
    """The configured `language_guidance_root` with its links followed, refused when it is, holds, or lies in the run,
    whose snapshot holds what the pull request's author wrote, the review archive, or its configured mirror: a
    guidance file there could be the author's. Checked before anything of the pull request is written, and the folder
    is read from this path."""
    configured = config.get("language_guidance_root")
    if configured is None:
        return None
    root = resolved_path(Path(configured))
    places = [("the run", run), ("the review archive", Path(config["archive_root"]))]
    if config.get("local_mirror_root") is not None:
        places.append(("the archive's mirror", Path(config["local_mirror_root"])))
    for what, other in places:
        held = resolved_path(other)
        if overlaps(configured, other):
            raise PipelineError(
                f"language_guidance_root {configured} overlaps {what}, {held}; keep the guidance in a folder outside it"
            )
    return root


def _languages(kind: str, root: Path | None) -> list[Language]:
    """The language guidance a review's roles may be given: none for an entrypoint reviewer, whose protocol is its
    own; the suite's for a specialists manifest, which applies those it names; and for the generic reviewer, a
    repository's that falls back to it included, the suite's and those of `root`, the configured
    `language_guidance_root` as `_guidance_root` admitted it. A map that cannot be read, or a guidance file it names
    that cannot be read, is not a contained regular file within its bound, or is not UTF-8, fails the review: every
    guidance file is read with its map, so whether the review refuses never depends on the files it changes."""
    if kind == "entrypoint":
        return []
    try:
        return available_languages(root if kind == "generic" else None)
    except LanguageError as exc:
        raise PipelineError(str(exc)) from exc


def _write_roles(
    kind: str,
    run: Path,
    request_path: Path,
    result_path: Path,
    *,
    adapter: dict[str, Any],
    reviewer_root: Path | None,
    entrypoint: str | None,
    links: dict[str, tuple[int, str] | None],
    checkout: Path | None,
    manifest: dict[str, Any],
    change: PlanChange,
    notes: list[str],
    lazy: bool = False,
    document_stage: str | None = None,
    hosting: Hosting,
    defaults: ReviewerDefaults,
    closing_issues: Callable[[], None] | None = None,
) -> tuple[list[RunRole], list[str], dict[str, list[str]], dict[str, dict[str, str]], MeasuredWith | None]:
    """Each reviewer role with its prompt written: an entrypoint's one, or the specialists plan's. Returns the roles,
    the changed files the plan leaves unreviewed, and the run's restricted paths, each with the roles that may read it.
    Where its `hosting` gives commands, every prompt names its self-check and the `source-search` command, and a `lazy`
    snapshot's its `source-file` command too, each refusing a run or script path its quotes cannot keep; the Copilot CLI
    host's prompt, which that host renders again without them, names none, so no such path refuses that run; a
    `document_stage` reaches the design-review specialist's. A role withheld a pull-request text keeps the paths it may
    read, and the closing issues' file is restricted to the roles given it, which the reviewer guard holds them to
    when `hosting` is guarded; when it is not, a note says so. `closing_issues` writes them into the request, which the
    plan calls only when it routes a role given them. A role its size effort raises starts at the higher of that and
    its specialist's effort, else the configuration's `reviewer_effort` that `defaults` gives, sized by the lines of
    its files, those `change` gives for a file whose patch GitHub's files API left out included. Each role is given the
    languages of `defaults` whose patterns match its files, of those its scope applies, and the language guidance the
    prompts embed is returned last, by reference, with each file's path and hash; an entrypoint reviewer is given
    none. Each retry `check` may hand a role out for gets a prompt of its own, naming a result file of its own, which
    `check` makes the role's own when a subagent reviews it. Last is which copy the plan's suite condition measured
    with and which of the snapshot's copies differ, or None when the plan says nothing of it."""
    retries = MAX_RETRIES
    script = command_script("review_source.py")
    if kind == "entrypoint":
        if reviewer_root is None or entrypoint is None:
            raise PipelineError("an entrypoint reviewer was prepared without its materialized entrypoint")
        prompt_path = run / "reviewer.prompt.md"
        attempts = [attempt_files(run, "reviewer", attempt) for attempt in range(1, retries + 1)]
        request = read_json(request_path, reviewer_written=True)
        analyzers = write_entrypoint_analyzers(run, Path(request["source_snapshot"]["root"]), manifest)
        files = [(prompt_path, result_path), *((Path(a["prompt_file"]), Path(a["result_file"])) for a in attempts)]
        for attempt, (prompt, result) in enumerate(files):
            atomic_write_text(
                prompt,
                render_entrypoint_prompt(
                    request,
                    request_path=request_path,
                    reviewer=adapter["name"],
                    reviewer_root=reviewer_root,
                    entrypoint=entrypoint,
                    result_file=result,
                    analyzers=analyzers,
                    self_check=self_check_command(run, adapter["name"], attempt) if hosting.commands else "",
                    links=links,
                    local_checkout=checkout,
                    source_commands=_source_commands(run, adapter["name"], script, lazy) if hosting.commands else None,
                    held_code=bool(manifest.get(SNAPSHOT_HELD)),
                ),
            )
        entrypoint_role: RunRole = {
            "id": adapter["name"],
            "prompt_file": str(prompt_path),
            "result_file": str(result_path),
            "diff_file": request["diff_path"],
        }
        if attempts:
            entrypoint_role["retries"] = [
                {"prompt_file": a["prompt_file"], "result_file": a["result_file"]} for a in attempts
            ]
        entrypoint_roles: list[RunRole] = [entrypoint_role]
        apply_default_model(entrypoint_roles, defaults.model)
        return entrypoint_roles, [], {}, {}, None
    plan = build_plan(
        request_path,
        reviewer_root,
        run / "work",
        self_check=(lambda identity, attempt: self_check_command(run, identity, attempt)) if hosting.commands else None,
        snapshot=manifest,
        local_checkout=checkout,
        review_files=change.review_files,
        scope=change.scope,
        unseen=change.unseen,
        source_commands=(lambda identity: _source_commands(run, identity, script, lazy)) if hosting.commands else None,
        document_stage=document_stage,
        closing_issues=closing_issues,
        languages=defaults.languages,
        retries=retries,
        omitted=change.omitted,
    )
    roles: list[RunRole] = []
    for planned in plan["roles"]:
        # A size effort raises the effort the role would start at without it, the specialist's else the
        # configuration's, and never lowers it; a role with neither keeps the session's, which a note explains.
        effort, note = (
            (planned["effort"], None)
            if "size_effort" not in planned
            else raised_effort(planned["id"], planned["effort"] or defaults.effort, planned["size_effort"])
        )
        notes.extend([note] if note else [])
        role: RunRole = {
            "id": planned["id"],
            "prompt_file": planned["prompt_file"],
            "result_file": planned["result_file"],
            "model": planned["model"],
            "effort": effort,
            "diff_file": str(role_diff_file(run / "work", planned["id"])),
        }
        if "reads" in planned:
            role["reads"] = planned["reads"]
        if "retries" in planned:
            role["retries"] = planned["retries"]
        roles.append(role)
    unheld = [role["id"] for role in roles if "reads" in role]
    if unheld and not hosting.guarded:
        notes.append(
            f"The {', '.join(unheld)} specialist{'s are' if len(unheld) != 1 else ' is'} withheld a pull-request text "
            "its prompt does not name, but no reviewer guard runs here to keep it from the rest of the run."
        )
    restricted: dict[str, list[str]] = plan.get("restricted", {})
    if restricted and not hosting.guarded:
        notes.append(
            "Only the specialists given the closing issues are told of their file, but no reviewer guard runs here to "
            "keep it from the other reviewers."
        )
    notes.extend(plan["notes"])
    apply_default_model(roles, defaults.model)
    return roles, plan["uncovered_files"], restricted, plan.get("language_guidance", {}), plan.get("measured_with")


def _read_ci(github: GitHubClient, repository: str, head: str) -> dict[str, Any]:
    """What a review reads of the head's checks, as `given_ci_results` takes it: the checks its check runs leave out,
    one page of the runs, and the first annotations of each failing run given its output; or `others_error` or
    `error`, why GitHub refused either listing, which the reviewers are told of as an unread state, never as passing.
    A run whose annotations GitHub refuses keeps its place among the failing runs, with why its annotations were not
    read, so no failure is lost to one failed read."""
    beside: dict[str, Any] = {}
    # Read before the runs, so a workflow that starts its jobs between the two reads is in both, never in neither.
    try:
        beside["others"], beside["others_unread"] = github.list_checks_without_runs(repository, head)
    except GitHubError as exc:
        beside["others_error"] = str(exc)
    try:
        runs, total = github.list_check_runs(repository, head)
    except GitHubError as exc:
        return {**beside, "error": str(exc)}
    annotations: dict[str, list[dict[str, Any]]] = {}
    errors: dict[str, str] = {}
    for run in [run for run in runs if run["conclusion"] in FAILING_CONCLUSIONS][:CI_FAILING_GIVEN]:
        if not run["annotations"]:
            continue
        try:
            annotations[str(run["id"])] = github.list_check_annotations(
                repository, run["id"], first=CI_ANNOTATIONS_READ
            )
        except GitHubError as exc:
            errors[str(run["id"])] = str(exc)
    return {**beside, "runs": runs, "total": total, "annotations": annotations, "annotation_errors": errors}


@dataclass
class _Review:
    """What a run prepares to review, read from GitHub or from a fixture."""

    selector: str
    repository: str
    number: int
    pull: dict[str, Any]  # validated by validate_canary_pull
    mode: str
    previous: ReviewRecord | None  # the record a re-review starts from
    prior: list[CarriedFinding]  # the findings it carries
    base: dict[str, Any]  # the archive state finalize must still find
    reviewer: dict[str, Any]
    checkout: Path | None  # the configured checkout, which reviewers are kept out of
    source: Path | None  # the repository the head is snapshotted from; None for GitHub's tarball
    # Writes the diff to the path it is given and returns what prepare reads of the change.
    read_diff: Callable[[Path], ChangeRead]
    # The first issues of the number it is given that the pull request closes, and how many it closes in all; read
    # only for a reviewer one of whose specialists is given them.
    read_closing_issues: Callable[[int], tuple[list[dict[str, Any]], int]]
    # What the review read of the head's check runs, as given_ci_results takes it, or None for a review given none, as
    # a fixture without check runs is.
    read_ci: Callable[[], dict[str, Any] | None]
    canary: bool
    fixture: dict[str, Any] | None = None  # run.json's record of a fixture canary
    # A fixture re-review's prior records, oldest first, which finalize archives before it.
    prior_records: list[ReviewRecord] = field(default_factory=list)
    # Whether `source` is a throwaway repository prepare moves into the run, as a fixture's is, so that a lazy
    # snapshot's reviewers can fetch from it until finalize removes the run.
    adopt_source: bool = False
    # The repository's configured snapshot_exclude globs; a fixture has none.
    snapshot_exclude: tuple[str, ...] = ()
    # The repository's own suffixes of binary file types the review does not read; a fixture has none.
    unreviewed_suffixes: tuple[str, ...] = ()
    # The repository's own file-name globs of the build and installer files a binary's references are looked for in;
    # a fixture has none.
    binary_reference_globs: tuple[str, ...] = ()
    # The stage of a fixture's design document, which the design-review specialist's prompt names; None for a pull
    # request read from GitHub.
    document_stage: str | None = None


FIXTURE_PRIOR_FOLDER = "prior"


def _run_fixture(review: _Review, run: Path) -> dict[str, Any] | None:
    """run.json's record of a fixture canary, naming the run's copy of the latest prior record it was given, which
    this writes with those before it; None for a pull request read from GitHub."""
    if review.fixture is None:
        return None
    fixture: dict[str, Any] = {**review.fixture, "prior_record": None}
    if review.prior_records:
        fixture["prior_record"] = str(write_prior_records(run / FIXTURE_PRIOR_FOLDER, review.prior_records))
    return fixture


def prepare(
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
    run_directory: Path | None = None,
    services: Services | None = None,
) -> dict[str, Any]:
    """Everything before semantic review. Returns a skip, or a ready run whose roles need reviewers.

    A review that is to `follow` is a re-review of a pull request the archive holds a review of, and its first review
    otherwise. Its `scope` (`auto`, `full`, or `incremental`) is `auto` when none is given, or `full` when forced,
    since an unchanged head gives `auto` nothing to judge by. A `re_review` names its scope itself. `host` is the
    runtime the orchestrating session says it runs in, which decides an `auto` runtime. `inline` has the orchestrating
    session work every role itself, as it does on a runtime whose reviewers do not start as subagents.
    """
    services = services or Services()
    config_path = resolved_path(config_path or default_config_path())
    config = load_config(config_path)
    repository, number = parse_pull_selector(selector)
    selector = f"{repository}#{number}"
    asked = scope
    if follow and scope is None:
        scope = "full" if force else "auto"
    entry = _configured_entry(
        config, repository, re_review=re_review or follow, scope=scope, force=force, canary=canary
    )
    pull = validate_canary_pull(services.github.get_pull(repository, number), repository=repository, number=number)
    mode = "re-review" if re_review else "initial"
    prior: list[CarriedFinding] = []
    previous: ReviewRecord | None = None
    notes: list[str] = []
    # A canary records under a new, empty archive root.
    base = archive_base(None, [])
    if not canary:
        # Read before the history the review starts from: a version recorded in between then fails finalize rather
        # than slipping under the review.
        base = archive_base(*archive_head(Path(config["archive_root"]), repository, number))
        history = _review_history(
            Path(config["archive_root"]),
            repository,
            pull,
            services.github,
            re_review=re_review,
            follow=follow,
            force=force,
            notes=notes,
        )
        if isinstance(history, str):
            return _skip(selector, history)
        mode, previous, prior = history
        if follow and mode == "initial" and asked is not None:
            notes.append(FIRST_REVIEW_NOTE)
        refuse_unrecordable(
            Path(config["archive_root"]),
            repository,
            number,
            base["version"],
            mirror=Path(config["local_mirror_root"]) if config["local_mirror_root"] else None,
        )
    checkout = Path(entry["checkout_path"]) if entry["checkout_path"] else None
    review = _Review(
        selector=selector,
        repository=repository,
        number=number,
        pull=pull,
        mode=mode,
        previous=previous,
        prior=prior,
        base=base,
        reviewer=entry["reviewer"],
        checkout=checkout,
        source=checkout,
        read_diff=lambda diff_path: _fetch_diff(repository, number, pull, checkout, diff_path, services, notes),
        read_closing_issues=lambda first: services.github.list_closing_issues(repository, number, first=first),
        read_ci=lambda: _read_ci(services.github, repository, pull["headRefOid"]),
        canary=canary,
        snapshot_exclude=tuple(entry["snapshot_exclude"]),
        unreviewed_suffixes=tuple(entry["unreviewed_suffixes"]),
        binary_reference_globs=tuple(entry["binary_reference_globs"]),
    )
    return _prepare_run(
        review,
        scope=scope,
        host=host,
        inline=inline,
        config=config,
        config_path=config_path,
        run_directory=run_directory,
        services=services,
        notes=notes,
    )


def _latest_ledger(records: list[ReviewRecord]) -> tuple[int | None, list[LedgerEntry]]:
    """The version and ledger of the last of a fixture's prior records, or none when it has none."""
    if not records:
        return None, []
    version = records[-1]["review"]["version"]
    return version, ledger_history(records)[version]


def prepare_fixture(
    directory: Path,
    *,
    prior: Path | None = None,
    host: str | None = None,
    inline: bool = False,
    config_path: Path | None = None,
    run_directory: Path | None = None,
    services: Services | None = None,
) -> dict[str, Any]:
    """A canary of the pull request a fixture directory holds (see review_canary.py), reading nothing from GitHub.

    With `prior`, or the `prior_record` its pull.json names, a review record of the same pull request at an earlier
    head, it is a re-review that carries that record's ledger and covers the full scope. finalize archives the prior
    record in the canary root first, with every version before it, which `read_prior_records` reads from beside it, so
    the re-review is recorded as a real one is. The suite's generic reviewer reviews a fixture, unless its pull.json
    names a `manifest_path`, which is read from the fixture's base commit as a configured repository's is.
    """
    services = services or Services()
    config_path = resolved_path(config_path or default_config_path())
    config = load_config(config_path)
    notes: list[str] = []
    # pull.json and the prior records are validated before the throwaway repository is written.
    fixture_pull = read_fixture_pull(directory)
    prior = fixture_prior(directory, fixture_pull, prior)
    records = [] if prior is None else read_prior_records(prior)
    if records:
        require_prior_of(records, repository=fixture_pull["repository"], number=fixture_pull["number"])
    record = records[-1] if records else None
    with fixture_change(directory, services.git, fixture_pull) as change:
        repository, number, pull = change.name, change.pull["number"], change.pull
        selector = f"{repository}#{number}"
        review = _Review(
            selector=selector,
            repository=repository,
            number=number,
            pull=validate_canary_pull(pull, repository=repository, number=number),
            mode="initial" if record is None else "re-review",
            previous=record,
            prior=carried_findings(records),  # a fixture reads no flag store
            base=archive_base(*_latest_ledger(records)),
            reviewer=GENERIC_REVIEWER if change.manifest_path is None else fixture_reviewer(change.manifest_path),
            checkout=None,
            source=change.repository,
            read_diff=lambda diff_path: ChangeRead(
                *_write_diff(selector, PullDiff(change.diff, change.undecodable), diff_path, notes),
                change.comments,
                None,
            ),
            read_closing_issues=lambda first: (change.closing_issues[:first], len(change.closing_issues)),
            read_ci=lambda: change.check_runs,
            canary=True,
            fixture={
                "directory": str(resolved_path(directory)),
                "prior": None if prior is None else str(resolved_path(prior)),
            },
            prior_records=records,
            adopt_source=True,
            document_stage=change.document_stage,
        )
        return _prepare_run(
            review,
            scope=None if record is None else "full",
            host=host,
            inline=inline,
            config=config,
            config_path=config_path,
            run_directory=run_directory,
            services=services,
            notes=notes,
        )


def _given_run(run_directory: Path) -> Path:
    """A run directory the caller names, resolved: refused when it is, or lies below, a link to nothing, which resolves
    to the place the link leads to that making the run would create, and when it is a folder that is not empty, as
    `file_presence.listed` reads it."""
    linked = file_presence.link_to_nothing_on(run_directory)
    if linked is not None:
        raise PipelineError(
            f"Run directory {run_directory} goes through {linked}, a link to nothing, which prepare would follow; "
            "remove the link or name another directory"
        )
    run = resolved_path(run_directory)
    if file_presence.is_directory(run) and file_presence.listed(run):
        raise PipelineError(f"Run directory must be empty: {run}")
    return run


def _with_suite_hashes(adapter: dict[str, Any], roles: list[Any], guidance: dict[str, Any]) -> dict[str, Any]:
    """The reviewer adapter with the hashes of the suite's files the prompts follow added to its source hashes.

    A generic role, alone or beside specialists, follows the suite's instructions where the suite keeps them, so
    their hash joins the reviewer's, which check, finalize, and next-role hold them to. So does each language guidance
    a prompt embeds, read once at prepare."""
    generic = {
        **generic_instructions_hashes(role["id"] for role in roles),
        **{reference: applied["sha256"] for reference, applied in guidance.items()},
    }
    return {**adapter, "source_hashes": {**adapter["source_hashes"], **generic}} if generic else adapter


def _prepare_run(
    review: _Review,
    *,
    scope: str | None,
    host: str | None,
    inline: bool,
    config: dict[str, Any],
    config_path: Path,
    run_directory: Path | None,
    services: Services,
    notes: list[str],
) -> dict[str, Any]:
    """Write the run of a review: its diff, snapshot, reviewer, request, prompts, and run.json.

    Its git runs through a PrepareGitRunner of its own, so an identical query it repeats is asked once until a command
    that is not a read, and nothing it was told outlives it."""
    services = replace(services, git=PrepareGitRunner(services.git))
    repository, number, pull, checkout = review.repository, review.number, review.pull, review.checkout
    if checkout is not None and refused_in(Path.cwd(), checkout):
        notes.append(
            f"This session runs inside {checkout}, so a Claude Code reviewer starts with the git status of that "
            "working copy, not of the commit it reviews; start review sessions from a directory outside the checkout."
        )
    runtime = services.resolve_runtime(config["runtime"], host)
    created = run_directory is None
    run = (
        resolved_path(Path(tempfile.mkdtemp(prefix=RUN_PREFIX, dir=private_folder.temporary_directory())))
        if run_directory is None
        else _given_run(run_directory)
    )
    try:
        _make_run(run, run_directory, runtime=runtime, inline=inline, generic=review.reviewer["scope"] == "generic")
        guidance_root = _guidance_root(config, run)
        diff_path = run / "diff.patch"
        parsed, changed, gaps, patches, comments, fallback, omitted = review.read_diff(diff_path)
        source = run / "source"
        head = pull["headRefOid"]
        repository_path = review.source
        if repository_path is not None and review.adopt_source:
            repository_path = Path(shutil.move(repository_path, run / SOURCE_REPOSITORY))
        links, snapshot, manifest = _snapshot(
            repository_path,
            repository,
            number,
            head,
            source,
            parsed,
            changed,
            services,
            notes,
            review.snapshot_exclude,
            review.unreviewed_suffixes,
            fallback,
        )
        kind, adapter, reviewer_root, entrypoint, dispatch = _materialize_reviewer(
            review.reviewer,
            # The repository the head is snapshotted from: the configured checkout, or a fixture's repository, which
            # holds the base commit a fixture's reviewer manifest is read from.
            checkout=repository_path,
            pull=pull,
            mode=review.mode,
            runtime=runtime,
            inline=inline,
            run=run,
            config_path=config_path,
            repository=repository,
            services=services,
            notes=notes,
        )
        reads = _snapshot_reads(manifest, dispatch, kind, reviewer_root, list(parsed), renamed_from(parsed))
        if repository_path is not None and reads != []:
            manifest = _retake_snapshot(
                repository_path,
                repository,
                head,
                source,
                changed,
                services,
                snapshot,
                review.snapshot_exclude,
                reads,
                review.unreviewed_suffixes,
            )
        documents, patches, whole, unread = _document_diffs(
            diff_path,
            parsed,
            manifest,
            source,
            _base_reader(repository_path, repository, pull, services),
            notes,
            patches,
            omitted,
        ) or DocumentDiffs({}, patches)
        gaps, omitted = settle_gaps(gaps, omitted, whole, unread, notes)
        lazy = SNAPSHOT_FETCHABLE in manifest
        # The Copilot CLI host starts in a process of its own, so it checks the snapshot against this stamp.
        stamp = (
            stamp_source_snapshot(source, expected_repository=repository, expected_commit=head)
            if dispatch == "copilot-host"
            else None
        )
        review_files: set[str] | None = None
        scope_record: Scope | None = None
        if review.previous is not None and scope is not None:  # a re-review, which always names its scope
            scope_record, review_files = choose_scope(
                scope, review.previous, patches, thresholds=config["re_review_scope"], entrypoint=kind == "entrypoint"
            )
            notes.append(f"Scope {describe_scope(scope_record)}.")
        request_path = run / "request.json"
        writing = services.timer()
        # Every reviewer of specialists is given the head's check runs; an entrypoint's protocol names no such input.
        read = review.read_ci() if kind != "entrypoint" else None
        write_request = functools.partial(
            _write_request,
            request_path,
            mode=review.mode,
            repository=repository,
            number=number,
            pull=pull,
            diff_path=diff_path,
            source=source,
            manifest=manifest,
            prior=review.prior,
            comments=comments,
            gaps=gaps,
            unreviewed_suffixes=review.unreviewed_suffixes,
            ci=None if read is None else given_ci_results(read),
            leads=_shared_path_leads(
                parsed,
                reviewed=review_files,
                gaps=gaps,
                source=source,
                held=manifest.get(SNAPSHOT_HELD, {}),
                checkout=repository_path if lazy else None,
                repository=repository,
                head=head,
            ),
            binaries=_binary_facts(
                review,
                parsed,
                diff_path=diff_path,
                manifest=manifest,
                source=source,
                gaps=gaps,
                repository_path=repository_path,
                lazy=lazy,
                services=services,
            ),
        )
        write_request()
        fixture = _run_fixture(review, run)
        result_path = assembled_result(run)
        roles, uncovered_files, restricted, guidance, measured = _write_roles(
            kind,
            run,
            request_path,
            result_path,
            adapter=adapter,
            reviewer_root=reviewer_root,
            entrypoint=entrypoint,
            links=links,
            checkout=checkout,
            manifest=manifest,
            change=PlanChange(
                review_files,
                omitted,
                scope_record,
                set() if review.previous is None else unreviewed_files(review.previous, patches),
            ),
            notes=notes,
            lazy=lazy,
            document_stage=review.document_stage,
            hosting=Hosting(guard_runs(runtime, dispatch), commands=dispatch != "copilot-host"),
            defaults=ReviewerDefaults(
                config["reviewer_model"], config["reviewer_effort"], _languages(kind, guidance_root)
            ),
            # Read only once the plan routes a specialist given them, never for one the manifest names but the plan
            # leaves out.
            closing_issues=(
                (lambda: write_request(closing_issues=review.read_closing_issues(CLOSING_ISSUES_MAXIMUM)))
                if kind == "specialists" and reviewer_root is not None
                else None
            ),
        )
        snapshot.update(
            seconds=snapshot_seconds({**snapshot["seconds"], "prompts": services.timer() - writing}),
            # Only a snapshot a suite condition measured against the suite's own copies says which copy measured.
            **({} if measured is None else {"measured_with": measured}),
        )
        adapter = _with_suite_hashes(adapter, roles, guidance)
        prepared_at = time.time()
        state: RunState = {
            "schema_version": RUN_SCHEMA_VERSION,
            "selector": review.selector,
            "mode": review.mode,
            "canary": review.canary,
            # A fixture canary's directory, the prior record it was given, and the run's copy of that record.
            "fixture": fixture,
            "config_path": str(config_path),
            "host": host,
            "runtime": runtime,
            "dispatch": dispatch,
            "kind": kind,
            "request_path": str(request_path),
            "reviewer_root": str(reviewer_root) if reviewer_root else None,
            "result_path": str(result_path),
            "adapter": adapter,
            "roles": roles,
            "attempts": {role["id"]: 0 for role in roles},
            # An inline role is handed out, and timed, by next-role, one at a time.
            "dispatched_at": {} if dispatch == "inline" else {role["id"]: prepared_at for role in roles},
            # Every role's first attempt is handed out now, an inline one included, whose session the bound also ends.
            "offered": {role["id"]: {"attempt": 0, "at": prepared_at} for role in roles},
            "snapshot": snapshot,
            # The repository a lazy snapshot's reviewers fetch files from, by blob id; None for a whole snapshot.
            "source_repository": str(repository_path) if lazy and repository_path is not None else None,
            # The snapshot's stamp, taken before anything untrusted ran, for the Copilot CLI host; None otherwise.
            "snapshot_stamp": stamp,
            "notes": notes,
            "patches": patches,
            "scope": scope_record,
            "uncovered_files": uncovered_files,
            "archive_base": review.base,
            # Each line's place in each changed document whose extracted text the reviewers read.
            "documents": documents,
            # Each file only some roles are given, with those roles, which the reviewer guard holds the others from.
            "restricted": restricted,
        }
        _add_reviewer_fields(state, parsed, guidance)
        _write_run(run, state, default_effort=config["reviewer_effort"])
    except BaseException:
        if created:
            remove_run(run, ignore_errors=True)
        raise
    return {"status": "ready", "run": run, **state}


def _add_reviewer_fields(
    state: RunState, parsed: dict[str, dict[str, Any]], guidance: dict[str, dict[str, str]]
) -> None:
    """Add to a run's state the fields only some kinds of reviewer have."""
    if state["kind"] == "entrypoint":
        state["documents_without_reviewer"] = changed_documents(parsed)
    if guidance:
        # Each language guidance the prompts embed, with the file later steps hold to the hash recorded for it.
        state["language_guidance"] = {reference: applied["path"] for reference, applied in guidance.items()}


def remove_recorded_run(run: Path, recorded: dict[str, str], sleep: Callable[[float], None]) -> str | None:
    """Remove a run finalize recorded, retrying while another process holds one of its files.

    The run is marked recorded first, so a run folder left by a crash or a held file is never reported unfinalized,
    and marked again if removal deleted the mark but not the folder. Returns a note when the folder survives.
    """
    with contextlib.suppress(PersistenceError):
        atomic_write_json(run / RECORDED_FILE, recorded)
    error: OSError | None = None
    for delay in (0.0, *RUN_REMOVAL_DELAYS):
        if delay:
            sleep(delay)
        try:
            remove_run(run)
        except FileNotFoundError:
            return None
        except OSError as exc:
            error = exc
        else:
            return None
    try:
        atomic_write_json(run / RECORDED_FILE, recorded)
    except PersistenceError as exc:
        return f"The recorded run {run} could not be removed ({error}) or marked recorded ({exc}); delete it."
    return f"The recorded run {run} could not be removed ({error}); it is marked recorded, so delete it later."


def _assembled(
    run: Path, state: RunState, results: Mapping[str, Path], request_path: Path
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, str], dict[str, str]]:
    """A specialist run's complete adapter result, which `finalize` writes, with its planned roles and each role's
    model and own summary, every one read from the results check accepted, `results`. A cited file the snapshot cannot
    give as it lists it fails finalize naming it."""
    plan = read_plan(run, results)
    request = read_json(request_path, reviewer_written=True)
    cited = cited_source(run, state, request)
    try:
        result = assemble(plan, request, cited)
        if result["status"] != "complete":
            raise PipelineError(result["summary"])
        return result, plan["roles"], reviewer_models(plan, cited), role_summaries(plan, cited)
    except CitedFileError as exc:
        raise cited_failure("finalize", exc) from exc


class RecordedReview(NamedTuple):
    """The review a finalize recorded and may never have reported: its Markdown report, and its record's
    `payload_hash`."""

    report: Path
    record_sha256: str


def _recorded_pair(run: Path, recorded: RecordedReview) -> tuple[Path, Path, ReviewRecord]:
    """The record pair of a review an earlier finalize archived, refused when another review holds its place."""
    json_path, markdown_path = recorded.report.with_suffix(".json"), recorded.report
    record = validate_record_pair(json_path, markdown_path)
    if (moved := another_review(json_path, record, recorded.record_sha256)) is not None:
        raise PipelineError(
            f"{moved}. Restore the recorded review and its report there and finalize again, or move both files out of "
            f"the archive and run finalize --run {run}"
        )
    return json_path, markdown_path, record


def finalize(
    run: Path,
    services: Services | None = None,
    archived: Callable[[dict[str, Any]], None] | None = None,
    *,
    recorded: RecordedReview | None = None,
) -> dict[str, Any]:
    """Commit a validated review. Nothing is archived unless every reviewer result is valid and the archive still
    holds the version prepare judged the review against, or this very review as the next one, which a finalize
    stopped part way left there. With `recorded`, the review such a call recorded, that review is read from the
    archive instead and nothing is archived; another review in its place is refused and the run's folder kept.

    `archived` is called with the result once the review is archived and before its run is marked and removed, so a
    run that is neither tells that the call ended before `archived` returned. The result's `kept` is a note when the
    run's folder survives, else None."""
    services = services or Services()
    run = resolved_path(run)
    # A marker it cannot stat is the stat's OSError, never a run not yet recorded, which would archive it twice.
    if file_presence.is_present(run / RECORDED_FILE):
        raise PipelineError(f"{run} is already recorded")
    state = load_run(run)
    if recorded is None:
        json_path, markdown_path, record, canary_root = _archived_review(run, state)
    else:
        json_path, markdown_path, record = _recorded_pair(run, recorded)
        below = pull_directory(Path(), record["repository"], record["pull_request"]["number"])
        canary_root = markdown_path.parents[len(below.parts)] if state["canary"] else None
    result = _finalized(state, json_path, markdown_path, record, canary_root)
    if archived is not None:
        archived(result)
    marker = {"selector": state["selector"], "json": str(json_path), "markdown": str(markdown_path)}
    return {**result, "kept": remove_recorded_run(run, marker, services.sleep)}


def _archived_review(run: Path, state: RunState) -> tuple[Path, Path, ReviewRecord, Path | None]:
    """The record pair a run's review is archived as, its record, and the new root a canary's pair lies under."""
    if run_dispatch(state) == "inline":
        verify_seal(run, state)
    verify_reviewer(state)  # in every dispatch mode, before the adapter result is committed
    verify_prepared(run, state)  # the prompts and inputs a subagent or the host read, which no seal holds
    # The copies check accepted, so a reviewer still writing its own file after check changes nothing recorded.
    results = checked_results(state)
    errors = role_errors(run, state, results, step="finalize")
    errors.update(guard_errors(run, state, results, errors))
    if errors:
        raise PipelineError("Reviewer results are invalid: " + "; ".join(f"{k}: {v}" for k, v in errors.items()))
    seconds = reviewer_seconds(state, results)
    # Every attempt's read log, as it stands now: nothing is recorded, so a finalize stopped part way counts the same.
    reads = count_reads(run, state)
    diffs = diff_reads(run, state)
    request_path = Path(state["request_path"])
    result_path = Path(state["result_path"])
    if state["kind"] != "entrypoint":
        result, roles, models, summaries = _assembled(run, state, results, request_path)
        atomic_write_json(result_path, result)
    else:
        # The entrypoint reviewer writes the result itself, so the copy check accepted is what is read and recorded.
        result_path = results[state["roles"][0]["id"]]
        result = read_json(result_path, reviewer_written=True)
        request = read_json(request_path, reviewer_written=True)
        roles = [
            {
                "id": state["adapter"]["name"],
                "category": "Repository reviewer",
                "dispositions_only": False,
                "files": list(parse_unified_diff(read_diff(Path(request["diff_path"])))),
            }
        ]
        models = None  # the repository entrypoint protocol has no model field
        summaries = {}
    reviewers = reviewer_summaries(
        roles,
        result["findings"],
        state["attempts"],
        single=state["kind"] == "entrypoint",
        seconds=seconds,
        models=models,
        efforts=started_efforts(state),
        own_summaries=summaries,
        reads=reads,
        diffs=diffs,
    )
    config = load_config(Path(state["config_path"]))
    canary_root = (
        resolved_path(tempfile.mkdtemp(prefix="code-review-canary-", dir=private_folder.temporary_directory()))
        if state["canary"]
        else None
    )
    prior_record = (state.get("fixture") or {}).get("prior_record")  # absent from runs prepared before fixtures
    if canary_root is not None and prior_record:
        # A fixture re-review's canary root first holds the reviews it starts from, as a real archive would.
        for prior in read_prior_records(Path(prior_record)):
            version = prior["review"]["version"]
            commit_record(
                canary_root,
                prior["repository"],
                prior["pull_request"]["number"],
                prior,
                expected_latest_version=version - 1 if version > 1 else None,
                model_names=config["model_names"],
            )
    json_path, markdown_path, record = commit_adapter_result(
        request_path=request_path,
        result_path=result_path,
        archive_root=canary_root or Path(config["archive_root"]),
        local_mirror_root=None
        if canary_root
        else (Path(config["local_mirror_root"]) if config["local_mirror_root"] else None),
        policy=config["verdict_policy"],
        adapter=state["adapter"],
        base=state.get("archive_base"),  # a run prepared before it was recorded fails rather than guess
        reviewers=reviewers,
        require_comment_dispositions=state["kind"] != "entrypoint",
        patches=state.get("patches"),  # absent from runs prepared before patches were recorded
        scope=state.get("scope"),
        # The first is absent from runs prepared before it was recorded, and the second from every run but an
        # entrypoint's.
        coverage=PlannedCoverage(state.get("uncovered_files"), state.get("documents_without_reviewer")),
        report=ReportInputs(
            model_names=config["model_names"],
            flags=[] if canary_root else load_store(default_flags_path())["flags"],  # a canary reads no flag store
            unread_source_lines=config["unread_source_lines"],
        ),
        dispatch=run_dispatch(state),
        runtime=state["runtime"],  # the runtime prepare resolved, which started the reviewers
        snapshot=state.get("snapshot"),  # absent from runs prepared before snapshots were measured
        documents=state.get("documents"),  # absent from runs prepared before documents were extracted
    )
    return json_path, markdown_path, record, canary_root


def _finalized(
    state: RunState, json_path: Path, markdown_path: Path, record: ReviewRecord, canary_root: Path | None
) -> dict[str, Any]:
    """What finalize reports of an archived review."""
    ledger = ledger_summary(record["ledger"], record["review"]["version"])
    return {
        "selector": state["selector"],
        "json": json_path,
        "markdown": markdown_path,
        "record_sha256": payload_hash(record),
        "verdict": record["review"]["verdict"],
        # The findings this review raised, and the ledger's open, unverified, and addressed entries after it, as its
        # report's verdict row counts them: an incremental re-review seeks new findings only in the files that changed,
        # and the verdict counts the open and unverified entries alike. `flagged` counts the entries the verdict set
        # aside, which `open` and `unverified` count too.
        "new": len(record["findings"]),
        "open": sum(ledger["open"].values()),
        "unverified": sum(ledger["unverified"].values()),
        "flagged": len(record["review"].get("flagged", {})),
        "addressed": ledger["addressed"],
        "noted": noted_count(record),
        # Whether every reviewer that reviews files read all of its diff, as the reviewer guard counted it.
        "diff": diff_state(record["review"]),
        "canary_root": canary_root,
        "hashes": {json_path: _sha256(json_path), markdown_path: _sha256(markdown_path)} if canary_root else {},
        "stats": stats_lines(record["review"]) if canary_root else [],
        "notes": list(state["notes"]),
    }


def _first_duplicate(selectors: list[str]) -> str | None:
    """The first pull request named twice; a malformed selector is left for prepare to report."""
    seen: set[tuple[str, int]] = set()
    for selector in selectors:
        try:
            key = parse_pull_selector(selector)
        except EXPECTED_ERRORS:
            continue
        if key in seen:
            return selector
        seen.add(key)
    return None


def _pull_argument(value: str) -> str:
    """The selector of a pull request argument, as an argparse type, which refuses any other URL."""
    try:
        return pull_selector(value)
    except ReviewOperationError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _add_runs(parser: argparse.ArgumentParser) -> None:
    """The runs a command works on: run directories, or the run list prepare printed, never both."""
    runs = parser.add_mutually_exclusive_group(required=True)
    runs.add_argument("--run", action="append", type=Path, dest="runs", help="prepared run directory; repeatable")
    runs.add_argument("--runs", type=Path, dest="run_list", help="the run list prepare printed")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, help="defaults to CODE_REVIEW_CONFIG or the standard config path")
    commands = parser.add_subparsers(dest="command", required=True)
    enumerate_parser = commands.add_parser("enumerate")
    scope = enumerate_parser.add_mutually_exclusive_group()
    scope.add_argument("--repository", action="append", dest="repositories")
    scope.add_argument("--repository-set")
    enumerate_parser.add_argument("--force", action="store_true")
    enumerate_parser.add_argument(
        "--batch-size",
        type=whole_number.argument(1),
        help="the most pull requests each repository's batch takes; overrides its configured batch_size",
    )
    enumerate_parser.add_argument("--output", type=Path, help="batch file; defaults to a new temporary directory")
    prepare_parser = commands.add_parser("prepare")
    prepare_parser.add_argument(
        "targets",
        nargs="*",
        type=_pull_argument,
        metavar="pull-request",
        help="owner/repo#number or its URL: a re-review when it has a review, and its first review otherwise",
    )
    prepare_parser.add_argument(
        "--fresh", action="store_true", help="review each pull request given with no option as if for the first time"
    )
    prepare_parser.add_argument(
        "--pull",
        action="append",
        type=_pull_argument,
        default=[],
        dest="pulls",
        help="owner/repo#number to review; repeatable",
    )
    prepare_parser.add_argument(
        "--re-review",
        action="append",
        nargs="?",
        const="",
        type=_pull_argument,
        default=[],
        dest="re_reviews",
        help="owner/repo#number to re-review; repeatable. Bare, with --fixture: re-review the fixture against --prior",
    )
    prepare_parser.add_argument(
        "--scope",
        choices=RE_REVIEW_SCOPES,
        help="how much a re-review covers; required with --re-review, and otherwise auto, or full under --force",
    )
    prepare_parser.add_argument("--force", action="store_true")
    prepare_parser.add_argument(
        "--canary",
        action="append",
        nargs="?",
        const="",
        type=_pull_argument,
        default=[],
        dest="canaries",
        help="owner/repo#number to review in isolation; repeatable. Bare: the others given, or fixtures, are canaries",
    )
    prepare_parser.add_argument(
        "--fixture",
        action="append",
        type=Path,
        default=[],
        dest="fixtures",
        help="with --canary: a fixture directory to review in place of a pull request; repeatable",
    )
    prepare_parser.add_argument(
        "--prior", type=Path, help="with --fixture: the earlier review record to re-review the fixture from"
    )
    prepare_parser.add_argument(
        "--batch", type=Path, help="review every pull request of the batch file enumerate wrote"
    )
    prepare_parser.add_argument(
        "--runs", type=Path, dest="run_list", help="prepare the next group of the run list an earlier prepare printed"
    )
    prepare_parser.add_argument(
        "--host",
        choices=sorted({*REVIEW_DISPATCHES, PI_HOST}),
        help="the runtime this session runs in; decides an auto runtime before PATH does",
    )
    prepare_parser.add_argument(
        "--inline", action="store_true", help="have this session work every reviewer role itself, one at a time"
    )
    commands.add_parser("dispatch").add_argument("--run", required=True, type=Path)
    commands.add_parser("next-role").add_argument("--run", required=True, type=Path)
    wait_parser = commands.add_parser("wait")
    wait_parser.add_argument("--run", required=True, type=Path)
    wait_parser.add_argument(
        "--timeout",
        required=True,
        type=whole_number.argument(1, MAX_WAIT_SECONDS),
        help=f"seconds to wait at most, from 1 to {MAX_WAIT_SECONDS}",
    )
    # Run only by dispatch, as the detached host process; never by an orchestrator.
    host_parser = commands.add_parser("host", help=argparse.SUPPRESS)
    host_parser.add_argument("--run", required=True, type=Path)
    host_parser.add_argument("--token", required=True)
    _add_runs(commands.add_parser("workflow"))
    wait_reviewers_parser = commands.add_parser("wait-reviewers")
    _add_runs(wait_reviewers_parser)
    wait_reviewers_parser.add_argument(
        "--timeout",
        required=True,
        type=whole_number.argument(1, MAX_WAIT_SECONDS),
        help=f"seconds to wait at most, from 1 to {MAX_WAIT_SECONDS}",
    )
    validate_result_parser = commands.add_parser("validate-result")
    validate_result_parser.add_argument("--run", required=True, type=Path)
    validate_result_parser.add_argument("--role", required=True)
    validate_result_parser.add_argument(
        "--attempt",
        type=whole_number.argument(1, MAX_RETRIES),
        default=0,
        help="the retry its prompt was written for; a first attempt's prompt names none",
    )
    for name in ("check", "finalize", "unfinalized"):
        _add_runs(commands.add_parser(name))
    commands.add_parser("advance").add_argument("--batch", required=True, type=Path)
    inspect_parser = commands.add_parser("inspect-reviewer")
    inspect_parser.add_argument("--repository", required=True)
    inspect_parser.add_argument(
        "--ref", help="commit to read the reviewer from; defaults to the trusted ref or origin's default branch"
    )
    validate_parser = commands.add_parser("validate-reviewer")
    validate_parser.add_argument("--repository", required=True)
    validate_parser.add_argument(
        "--pull",
        action="append",
        type=whole_number.argument(1),
        default=[],
        dest="pulls",
        help="pull request number to route; repeatable",
    )
    validate_parser.add_argument("--ref", help="commit to read the reviewer from when no --pull is given")
    validate_parser.add_argument(
        "--host",
        choices=sorted({*REVIEW_DISPATCHES, PI_HOST}),
        help="the runtime prepare would run in; decides an auto runtime before PATH does, as prepare's --host does",
    )
    return parser


def _check_prepare(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Refuse a prepare call argparse cannot judge alone, as a usage error that exits 2 before any work."""
    given = {
        "a pull request": bool(args.targets),
        "--fresh": args.fresh,
        "--pull": bool(args.pulls),
        "--re-review": bool(args.re_reviews),
        "--scope": args.scope is not None,
        "--force": args.force,
        "--canary": bool(args.canaries),
        "--fixture": bool(args.fixtures),
        "--prior": args.prior is not None,
        "--batch": args.batch is not None,
        "--host": args.host is not None,
        "--inline": args.inline,
    }
    if args.run_list is not None:
        # The run list holds the arguments the first call was given; every group takes the same.
        if any(given.values()):
            parser.error("--runs takes no other option; the run list holds them")
        return
    if args.fixtures:
        _check_prepare_fixtures(parser, args)
        return
    if args.prior is not None or "" in args.re_reviews:
        parser.error("--prior and a bare --re-review are taken only with --fixture")
    canary_selectors = [selector for selector in args.canaries if selector]
    if args.batch is not None:
        if args.targets or args.fresh or args.pulls or args.re_reviews or args.scope or args.canaries:
            parser.error("--batch takes no other selector, no --scope, and no --canary")
        return
    selectors = [*args.targets, *args.pulls, *args.re_reviews, *canary_selectors]
    if not selectors:
        parser.error("prepare takes at least one pull request, --fixture, --batch, or --runs")
    # A canary is an initial review of each pull request, written under its own temporary root.
    if args.canaries and (args.re_reviews or args.scope or args.fresh or args.force):
        parser.error(
            "--canary takes only pull requests to review for the first time: no --re-review, --scope, --fresh, or "
            "--force"
        )
    if args.fresh and not args.targets:
        parser.error("--fresh takes a pull request given with no option")
    if args.fresh and args.scope:
        parser.error("--fresh starts a first review, so it takes no --scope")
    if (args.re_reviews and args.scope is None) or (args.scope and not (args.re_reviews or args.targets)):
        parser.error("--scope is required with --re-review and does not apply to --pull")
    # Two runs of one pull request would race to record the same review version.
    duplicate = _first_duplicate(selectors)
    if duplicate is not None:
        parser.error(f"{duplicate} is named more than once")


def _check_prepare_fixtures(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """A fixture is one canary, an initial review or, with its prior record, a full re-review; several fixtures are
    initial reviews. A bare --re-review beside --prior adds nothing."""
    selectors = [selector for selector in args.canaries if selector]
    others = (args.targets, args.fresh, args.pulls, args.scope, args.force, args.batch, any(args.re_reviews))
    if not args.canaries or selectors or any(others):
        parser.error("--fixture takes --canary, and --prior for a re-review, and no other selector")
    if args.re_reviews and (len(args.re_reviews) > 1 or args.prior is None):
        parser.error("a bare --re-review is given once, with --prior")
    if args.prior is not None and len(args.fixtures) > 1:
        parser.error("--prior takes one --fixture")


def _run_inspect_reviewer(args: argparse.Namespace, services: Services | None) -> int:
    print(
        "\n".join(
            single_line(line)
            for line in inspect_reviewer(args.repository, ref=args.ref, config_path=args.config, services=services)
        )
    )
    return 0


def _run_validate_reviewer(args: argparse.Namespace, services: Services | None) -> int:
    lines = validate_reviewer(
        args.repository, pulls=args.pulls, ref=args.ref, host=args.host, config_path=args.config, services=services
    )
    print("\n".join(single_line(line) for line in lines))
    return 0


def _run_enumerate(args: argparse.Namespace, services: Services | None) -> int:
    output = working_path(args.output, "review-prs-batch-", "batch.json")
    try:
        batch = enumerate_batch(
            output,
            repositories=args.repositories,
            repository_set=args.repository_set,
            force=args.force,
            batch_size=args.batch_size,
            config_path=args.config,
            services=services,
        )
    except BaseException:
        if args.output is None:  # the folder made for the batch, which holds nothing
            with contextlib.suppress(OSError):
                output.parent.rmdir()
        raise
    failed = False
    for repository, entry in batch["repositories"].items():
        if not entry["complete"]:
            print(single_line(f"REPOSITORY_FAILED {repository} {entry['error']}"))
            failed = True
        else:
            found = entry["listing"]
            print(
                single_line(
                    f"LISTED {repository} scan={found['scan']} pages={found['pages']} pulls={found['pulls']} "
                    f"read={found['read']} candidates={len(entry['eligible'])} deferred={len(entry['deferred'])}"
                )
            )
        for pull in entry["eligible"]:
            print(single_line(f"PULL {repository}#{pull['number']}"))
    print(single_line(f"BATCH {output}"))
    # A repository that failed to list is a batch item's failure; the others are still listed and reviewable.
    return 1 if failed else 0


def _run_list_on_disk(path: Path) -> dict[str, Any] | None:
    """The run list as the disk holds it once a write of it failed or was interrupted, which may have replaced it all
    the same, or None when it cannot be read."""
    try:
        return load_run_list(path)
    except EXPECTED_ERRORS:
        return None


def _publish_prepared(
    result: dict[str, Any], failure_label: str | Path, record: Callable[[], None], run_list: Path
) -> bool:
    """Publish only after marking succeeds; a failed unpublished run has no reviewer work to keep. `record` writes
    the run to `run_list` before its lines are printed, so a run printed ready is always one the list holds. A run
    whose record failed or was interrupted is removed only when the list on disk can be read and does not name it: a
    listed run whose folder is gone would count as reviewed."""
    if result["dispatch"] != "inline":
        try:
            # Other pulls may have taken longer; every reviewer starts from publication, not preparation.
            mark_dispatched(result["run"])
        except EXPECTED_ERRORS as exc:
            reason = failure_reason(exc)
            try:
                remove_run(result["run"])
            except OSError as cleanup_error:
                reason += (
                    f"; unpublished run {result['run']} could not be removed ({cleanup_error}); inspect or delete it."
                )
            print(single_line(f"FAILED {failure_label} {reason}"))
            return False
        except BaseException:
            # A bug or an interruption ends the call; the run, never published, is removed first.
            remove_run(result["run"], ignore_errors=True)
            raise
    try:
        record()
    except BaseException as exc:
        held = _run_list_on_disk(run_list)
        if held is None or str(result["run"]) in {entry["run"] for entry in held["runs"]}:
            raise
        # A run the list could not record is in no list, so nothing would ever finalize or remove it.
        if not isinstance(exc, Exception):  # an interruption, which stays the error the call ends with
            remove_run(result["run"], ignore_errors=True)
            raise
        try:
            remove_run(result["run"])
        except OSError as cleanup_error:
            raise PipelineError(
                f"{exc}; unrecorded run {result['run']} could not be removed ({cleanup_error}); inspect or delete it."
            ) from exc
        raise
    _print_ready(result)
    return True


def _first_run_list(args: argparse.Namespace) -> dict[str, Any]:
    """The run list of a first prepare call: every pull request or fixture it names, in order, and its options."""
    if args.fixtures:
        pending = [{"kind": "fixture", "target": str(directory)} for directory in args.fixtures]
    elif args.batch is not None:
        pending = [{"kind": "pull", "target": selector} for selector in batch_selectors(args.batch)]
    else:
        # A canary reads no archive, so each of its pull requests is a first review.
        bare = "pull" if args.canaries or args.fresh else "review"
        pending = [
            *({"kind": bare, "target": selector} for selector in args.targets),
            *({"kind": "pull", "target": selector} for selector in args.pulls),
            *({"kind": "pull", "target": selector} for selector in args.canaries if selector),
            *({"kind": "re-review", "target": selector} for selector in args.re_reviews),
        ]
    options = {
        "config": None if args.config is None else str(args.config),
        "host": args.host,
        "inline": args.inline,
        "force": args.force,
        "canary": bool(args.canaries),
        "scope": args.scope,
        "prior": None if args.prior is None else str(args.prior),
    }
    return new_run_list(pending, options)


def _prepare_item(item: dict[str, str], options: dict[str, Any], services: Services | None) -> dict[str, Any]:
    config_path = None if options["config"] is None else Path(options["config"])
    if item["kind"] == "fixture":
        return prepare_fixture(
            Path(item["target"]),
            prior=None if options["prior"] is None else Path(options["prior"]),
            host=options["host"],
            inline=options["inline"],
            config_path=config_path,
            services=services,
        )
    re_review, follow = item["kind"] == "re-review", item["kind"] == "review"
    return prepare(
        item["target"],
        re_review=re_review,
        follow=follow,
        scope=options["scope"] if re_review or follow else None,
        force=options["force"],
        canary=options["canary"],
        host=options["host"],
        inline=options["inline"],
        config_path=config_path,
        services=services,
    )


# What ends the RUNS line of a prepare call in which a write of its run list failed, so the skills stop preparing.
UNWRITTEN_MARK = " unwritten"
# What ends the RUNS line of a prepare call that could not read the run list it was given, so the skills stop preparing.
UNREAD_MARK = " unread"


def _read_run_list(path: Path) -> dict[str, Any] | None:
    """The run list `prepare --runs` was given, or None once a read that failed is reported. A call that cannot read
    its list prints its RUNS line however the read ends, short of a killed process, as `RUNS <list> pending=0 unread`:
    with no RUNS line of its own the skills' loop would read the previous call's, whose pending count is still above 0,
    and prepare again from a list it cannot read without end. It is the last line, after the FAILED line of the read or
    of an interruption, except after an error no read expects, a bug whose FAILED line run_main prints after it."""
    read = False
    try:
        try:
            runs = load_run_list(path)  # left as it is until a run is recorded in it
        except KeyboardInterrupt:
            print(single_line(INTERRUPTED_LINE), flush=True)
            raise SystemExit(INTERRUPTED_EXIT) from None
        except EXPECTED_ERRORS as exc:
            print(single_line(f"FAILED {failure_reason(exc)}"))
            return None
        read = True
        return runs
    finally:
        if not read:
            print(single_line(f"RUNS {path} pending=0{UNREAD_MARK}"), flush=True)


def _run_prepare(args: argparse.Namespace, services: Services | None) -> int:
    """Prepare the next group of a run list, a new one from the arguments or the one --runs names, and record every
    run it publishes there. The group stays pending while it is prepared, and each run leaves `pending` in the same
    write that lists it, before its lines are printed, so a call stopped or failing part way leaves every pull request
    it did not record still pending, for `unfinalized` to report as UNPREPARED and a later call to prepare. Only once
    the whole group is settled are its failed and skipped pull requests dropped, as the lines printed for them: one
    whose preparation raised anything but an interruption is one of them, so a later call never meets it again. A
    call in which a write of the list failed says so on its RUNS line, which ends `unwritten`, since a later call
    could meet the same group again, never recording it, without end; one that cannot read the list it was given ends
    `RUNS <list> pending=0 unread`, as `_read_run_list` says."""
    if args.run_list is None:
        runs = _first_run_list(args)
        path = working_path(None, RUN_LIST_PREFIX, RUN_LIST_FILE)
        atomic_write_json(path, runs)  # a new list exists before anything is prepared
    else:
        path = args.run_list
        read = _read_run_list(path)
        if read is None:
            return 1
        runs = read
    group, rest = runs["pending"][:MAX_PREPARE_PULLS], runs["pending"][MAX_PREPARE_PULLS:]
    unrecorded = list(group)
    written = [len(runs["pending"])]  # what the list on disk counts as pending
    unwritten = [False]  # whether a write of the list failed, so a later call would meet the same group again

    def write(listed: dict[str, Any]) -> None:
        try:
            atomic_write_json(path, listed)
        except Exception:
            unwritten[0] = True
            raise

    def record(item: dict[str, str], entry: dict[str, str]) -> None:
        # Changed in memory only once the write holds it, so the list on disk is always what `written` counts.
        remaining = [pending for pending in unrecorded if pending is not item]
        listed = {**runs, "pending": [*remaining, *rest], "runs": [*runs["runs"], entry]}
        write(listed)
        unrecorded[:] = remaining
        runs.update(listed)
        written[0] = len(listed["pending"])

    # Once the list exists, its RUNS line is printed however the call ends, short of a killed process, so only a
    # prepare that failed before writing its list prints none, and `unfinalized` reports each pull request the list
    # still holds as pending. It is the last line, after the FAILED line of a write that failed or an interruption,
    # except after an error no prepare expects, a bug whose FAILED line run_main prints after it. A call in which a
    # write of the list failed ends the line with `unwritten`: its list may still hold the group it prepared as pending,
    # so a later call would prepare the same group and fail to write the list again, without end; the skills prepare
    # no more after it, and `unfinalized` reports what the list still holds as pending.
    failed = True
    try:
        try:
            failed = _prepare_group(group, runs["options"], services, record, path)
            runs["pending"] = rest
            write(runs)
            written[0] = len(rest)
        except KeyboardInterrupt:
            if (held := _run_list_on_disk(path)) is not None:  # a write it interrupted may have replaced the list
                written[0] = len(held["pending"])
            print(single_line(INTERRUPTED_LINE), flush=True)
            raise SystemExit(INTERRUPTED_EXIT) from None
        except EXPECTED_ERRORS as exc:
            print(single_line(f"FAILED {failure_reason(exc)}"))
    finally:
        print(single_line(f"RUNS {path} pending={written[0]}{UNWRITTEN_MARK if unwritten[0] else ''}"), flush=True)
    return 1 if failed else 0


def _item_reason(error: BaseException | None) -> str:
    """Why one pull request failed: an expected error's message, or an unexpected one's type and message, as
    run_main would name it."""
    if error is None or isinstance(error, EXPECTED_ERRORS):
        return failure_reason(error)
    return failed_line(error).removeprefix("FAILED ")


def _prepare_group(
    group: list[dict[str, str]],
    options: dict[str, Any],
    services: Services | None,
    record: Callable[[dict[str, str], dict[str, str]], None],
    run_list: Path,
) -> bool:
    """Prepare and publish each pull request of `group`, printing its lines, and record each run it publishes in
    `run_list` through `record` before its lines are printed. Returns whether any failed. A pull request whose
    preparation raises anything but an interruption fails alone, named with its error, and its type when it is not one
    prepare expects, so one that always raises is reported and dropped rather than met again by every later call. A call
    that ends after the group is prepared but before it is settled removes every run it prepared and never recorded,
    which no list would name, but for one `_publish_prepared` keeps because the list may name it; an interruption while
    `map_in_order` still prepares the group can leave a prepared run behind."""
    failed = False
    outcomes = map_in_order(lambda item: _prepare_item(item, options, services), group, catch=(Exception,))
    settled = 0  # how many of the group's outcomes are reported, published, or left to _publish_prepared
    try:
        for item, (result, error) in zip(group, outcomes, strict=True):
            # Whatever happens to this outcome is _publish_prepared's or this loop's to report or remove.
            settled += 1
            if error is not None or result is None:  # prepare returns a result whenever it raises nothing
                print(single_line(f"FAILED {item['target']} {_item_reason(error)}"))
                failed = True
            elif result["status"] == "skip":
                print(single_line(f"SKIP {result['selector']} {result['reason']}"))
            else:
                entry = {"run": str(result["run"]), "selector": result["selector"], "status": "published"}
                # A fixture's run names its fixture, so a later command pairs the run's report with the fixture it
                # reviewed.
                if item["kind"] == "fixture":
                    entry["fixture"] = item["target"]
                if not _publish_prepared(result, item["target"], functools.partial(record, item, entry), run_list):
                    failed = True
    finally:
        # Best effort while another error ends the call: that error is the one reported.
        for result, _ in outcomes[settled:]:
            if result is not None and result["status"] != "skip":
                remove_run(result["run"], ignore_errors=True)
    return failed


def _run_next_role(args: argparse.Namespace, services: Services | None) -> int:
    selector, role = next_role(args.run, services or Services())
    print(
        single_line(f"INLINE_ROLE {selector} {role['id']} {role['prompt_file']}" if role else f"INLINE_DONE {selector}")
    )
    return 0


def _run_validate_result(args: argparse.Namespace, services: Services | None) -> int:
    invalid = validate_result(args.run, args.role, args.attempt)
    print(single_line(f"INVALID {invalid}" if invalid else "VALID"))
    return 1 if invalid else 0


def _run_entries(
    args: argparse.Namespace, *statuses: str
) -> tuple[dict[str, Any] | None, list[tuple[Path, dict[str, str]]]]:
    """The runs a command works on, each with its run list entry: every --run, or the listed runs in `statuses`. A
    --run has an entry of its own that nothing keeps, so a command sets a status the same way for both."""
    if args.run_list is None:
        return None, [(run, {"status": "published"}) for run in args.runs]
    runs = load_run_list(args.run_list)
    return runs, [(Path(entry["run"]), entry) for entry in listed_runs(runs, *statuses)]


def _subagent_runs(args: argparse.Namespace) -> list[Path]:
    """The --run directories, or the published listed runs whose roles start as subagents."""
    _, entries = _run_entries(args, "published")
    if args.run_list is None:
        return [run for run, _ in entries]
    return [run for run, _ in entries if worked_by_subagents(run)]


def _save_run_list(args: argparse.Namespace, runs: dict[str, Any] | None) -> None:
    if runs is not None:
        atomic_write_json(args.run_list, runs)


def _run_workflow(args: argparse.Namespace, services: Services | None) -> int:
    runs = _subagent_runs(args)
    if not runs:
        # Every listed run is on the Copilot CLI host, inline, or already checked: no Workflow to start.
        print("WORKFLOW none")
        return 0
    script, text, count = workflow_script(runs)
    print(single_line(f"WORKFLOW {script} roles={count}"))
    _print_workflow_script(text)
    return 0


def _print_workflow_script(text: str) -> None:
    """Print the Workflow script between its markers, as the orchestrating session passes it to the Workflow tool."""
    print(SCRIPT_BEGIN)
    print(text, end="")
    print(SCRIPT_END)


def _run_wait_reviewers(args: argparse.Namespace, services: Services | None) -> int:
    progress, failures = wait_for_reviewers(_subagent_runs(args), args.timeout, services or Services())
    for run, reason in failures.items():
        print(single_line(f"FAILED {run} {reason}"))
    for selector, roles in progress:
        if all(status == "ready" for status, _ in roles.values()):
            print(single_line(f"READY {selector}"))
        for identity, (status, elapsed) in roles.items():
            if status != "ready":
                print(single_line(f"{status.upper()} {selector} {identity} {elapsed}s"))
    # RUNNING and OVERDUE are states the skill acts on by polling again or checking, not failures.
    return 1 if failures else 0


def _run_unfinalized(args: argparse.Namespace, services: Services | None) -> int:
    pending = failed = False
    runs, entries = _run_entries(args, *RUN_STATUSES)
    for run, entry in entries:
        try:
            # A run the list says is recorded is finalized once its lines were printed, whatever its folder still holds.
            reported = entry["status"] == "recorded" and not _unreported(entry)
            selector = None if reported else unfinalized_selector(run)
        except EXPECTED_ERRORS as exc:
            print(single_line(f"FAILED {run} {failure_reason(exc)}"))
            failed = True
            continue
        if selector is not None:
            print(single_line(f"UNFINALIZED {selector} {resolved_path(run)}"))
            pending = True
    # A pull request or fixture no prepare reached was never reviewed: its failure as much as an unfinalized run.
    for item in [] if runs is None else runs["pending"]:
        print(single_line(f"UNPREPARED {item['target']}"))
        pending = True
    if not pending and not failed:
        print("ALL_FINALIZED")
    return 1 if pending or failed else 0


def _run_dispatch(args: argparse.Namespace, services: Services | None) -> int:
    print(single_line(f"STARTED {dispatch_copilot(args.run, services or Services())}"))
    return 0


def _run_host(args: argparse.Namespace, services: Services | None) -> int:
    print(single_line(f"OUTCOME {run_host(args.run, args.token, services or Services())}"))
    return 0


def _run_wait(args: argparse.Namespace, services: Services | None) -> int:
    dispatched, elapsed = wait_for_host(args.run, args.timeout, services or Services())
    if dispatched is None:
        print(single_line(f"RUNNING {elapsed}s"))  # a state the skill polls again
        return 0
    print(single_line(f"DISPATCHED {dispatched}"))
    return 0


def _run_check(args: argparse.Namespace, services: Services | None) -> int:
    retry = failed = False
    # A listed run check accepted or failed is not checked again; one with a RETRY or RUNNING line is.
    runs, entries = _run_entries(args, "published")
    for run, entry in entries:
        try:
            outcome = check_run(run, services)
        except EXPECTED_ERRORS as exc:
            print(single_line(f"FAILED {run} {failure_reason(exc)}"))
            entry["status"] = "failed"
            failed = True
            continue
        selector = outcome["selector"]
        for role in outcome["retry"]:
            print(single_line(f"RETRY {selector} {role['id']} {role['prompt_file']} {outcome['errors'][role['id']]}"))
            _print_settings(selector, role, outcome["runtime"])
        for identity, error in outcome["failed"].items():
            print(single_line(f"FAILED {selector} {identity} {error}"))
        for identity, elapsed in outcome["running"].items():
            print(single_line(f"RUNNING {selector} {identity} {elapsed}s"))
        if outcome["failed"]:
            entry["status"] = "failed"
        elif not outcome["errors"] and not outcome["running"]:
            print(single_line(f"ALL_VALID {selector}"))
            entry["status"] = "valid"
        retry = retry or bool(outcome["retry"])
        failed = failed or bool(outcome["failed"])
    _save_run_list(args, runs)
    # A RETRY or FAILED line is for the skill to act on; RUNNING alone is a state it polls again.
    return 1 if failed or retry else 0


def _print_recorded(result: dict[str, Any]) -> None:
    """Print a finalized review's lines, flushed, so none is lost with a call that is stopped after it."""
    for note in result["notes"]:
        print(single_line(f"NOTE {result['selector']} {note}"))
    if result["canary_root"]:
        print(single_line(f"CANARY {result['selector']} {result['canary_root']}"))
        for path, digest in result["hashes"].items():
            print(single_line(f"SHA256 {digest} {path}"))
        for line in result["stats"]:
            print(single_line(f"STATS {result['selector']} {line}"))
    print(
        single_line(
            f"RECORDED {result['selector']} verdict={result['verdict']} new={result['new']} open={result['open']} "
            f"unverified={result['unverified']} flagged={result['flagged']} addressed={result['addressed']} "
            f"noted={result['noted']} diff={result['diff']} {result['markdown']}"
        ),
        flush=True,
    )


def _unreported(entry: dict[str, str]) -> bool:
    """Whether a listed run is recorded and its lines may never have been printed: finalize prints them before it
    marks and removes the run's folder, so one still there with its run file and no mark was stopped before."""
    run = Path(entry["run"])
    return (
        entry["status"] == "recorded"
        and "report" in entry
        and file_presence.is_present(run / RUN_FILE)
        and not file_presence.is_present(run / RECORDED_FILE)
    )


def _recorded_review(entry: dict[str, str]) -> RecordedReview | None:
    """The review a listed run was recorded as, or None for a run not recorded yet and for one whose list was written
    before the hash was kept: finalize then archives the review again, which finds the same one in place or refuses."""
    if entry["status"] != "recorded" or LISTED_RUN_HASH not in entry:
        return None
    return RecordedReview(Path(entry["report"]), entry[LISTED_RUN_HASH])


def _run_finalize(args: argparse.Namespace, services: Services | None) -> int:
    failed = False
    # From a run list, only the runs check accepted, and those an earlier call recorded and was stopped before it
    # printed.
    runs, entries = _run_entries(args, "valid", "recorded")
    for run, entry in entries:

        def archived(result: dict[str, Any], entry: dict[str, str] = entry) -> None:
            # The list first, so a call stopped here never meets the run as one to archive. A list that cannot be
            # written stops no review: the last write of it reports that.
            entry.update(
                {"status": "recorded", "report": str(result["markdown"]), LISTED_RUN_HASH: result["record_sha256"]}
            )
            with contextlib.suppress(PersistenceError):
                _save_run_list(args, runs)
            _print_recorded(result)

        try:
            if entry["status"] == "recorded" and not _unreported(entry):
                continue
            result = finalize(run, services, archived, recorded=_recorded_review(entry))
        except EXPECTED_ERRORS as exc:
            # finalize passes over a marker it cannot write once the pair is archived, so this one stopped it before.
            kept = (
                f"; nothing was archived, and the reviewers' results stay in {run}"
                if isinstance(exc, TooLargeToRead)
                else ""
            )
            print(single_line(f"FAILED {run} {failure_reason(exc)}{kept}"))
            if entry["status"] != "recorded":
                entry["status"] = "failed"
            failed = True
            continue
        if result["kept"] is not None:
            print(single_line(f"NOTE {result['selector']} {result['kept']}"))
    _save_run_list(args, runs)
    return 1 if failed else 0


def _run_advance(args: argparse.Namespace, services: Services | None) -> int:
    changes = advance_watermarks(args.batch, config_path=args.config, services=services)
    for repository, (outcome, previous, current) in changes.items():
        if outcome == "moved":
            line = f"WATERMARK {repository} {previous} -> {current}"
        elif outcome == "held":
            line = f"WATERMARK {repository} unchanged: the state holds {current}"
        else:
            line = f"WATERMARK {repository} unchanged: enumeration failed"
        print(single_line(line))
    return 0


# One handler per subcommand. Each prints its lines and returns the exit code; an expected error it does not report
# itself reaches _translate_errors.
COMMANDS: dict[str, Callable[[argparse.Namespace, Services | None], int]] = {
    "enumerate": _run_enumerate,
    "prepare": _run_prepare,
    "dispatch": _run_dispatch,
    "next-role": _run_next_role,
    "wait": _run_wait,
    "host": _run_host,
    "workflow": _run_workflow,
    "wait-reviewers": _run_wait_reviewers,
    "validate-result": _run_validate_result,
    "check": _run_check,
    "finalize": _run_finalize,
    "unfinalized": _run_unfinalized,
    "advance": _run_advance,
    "inspect-reviewer": _run_inspect_reviewer,
    "validate-reviewer": _run_validate_reviewer,
}


def _outside_pi(args: argparse.Namespace, services: Services | None) -> int:
    """Run the command, once code review is known not to run in a Pi session: every command is refused there, before
    it reads or writes anything, since this script runs only reviews, and `--host pi` is refused anywhere."""
    refuse_pi(os.environ if services is None else services.environ, getattr(args, "host", None))
    return COMMANDS[args.command](args, services)


def _translate_errors(
    handler: Callable[[argparse.Namespace, Services | None], int], args: argparse.Namespace, services: Services | None
) -> int:
    """Run a handler, ending an expected error as one FAILED line and exit 1; any other error is a bug and escapes."""
    try:
        return handler(args, services)
    except EXPECTED_ERRORS as exc:
        print(single_line(f"FAILED {failure_reason(exc)}"))
        return 1


def main(arguments: list[str] | None = None, services: Services | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(arguments)
    if args.command == "prepare":
        _check_prepare(parser, args)
    return _translate_errors(_outside_pi, args, services)


if __name__ == "__main__":
    run_main(main)
