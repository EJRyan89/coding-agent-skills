"""Working a run's roles: checking results, handing out inline roles, Workflow scripts, and the Copilot CLI host."""

from __future__ import annotations

import contextlib
import hashlib
import os
import sys
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import file_presence
import json_reader
import json_writer
from atomic_file import replace_bytes
from path_containment import resolved_path
from path_keys import path_key
from review_config import ConfigurationError, load_config
from review_guard import PLUGIN, UNGUARDED, claimed, is_search_entry, read_log, reviewer_agent_type
from review_hosts import (
    HostSuperseded,
    claim_holds,
    host_lock,
    host_log_path,
    host_state,
    materialized_reviewer_entrypoint,
    new_claim,
    record_host_process,
    run_copilot,
    staging_path,
    write_outcome,
)
from review_io import CONTENT_ERRORS, PersistenceError, atomic_write_json, atomic_write_text, read_diff, read_json
from review_languages import LanguageError, verify_guidance
from review_operation import prior_severities
from review_records import RecordError, validate_adapter_result
from review_run import (
    EXPECTED_ERRORS,
    MAX_RETRIES,
    PIPELINE_SCRIPT,
    RECORDED_FILE,
    RUN_FILE,
    PipelineError,
    ReadCount,
    RunRole,
    RunState,
    Services,
    _inline_only,
    _inside,
    _is_copilot_host_run,
    _sha256,
    accepted_result,
    load_run,
    mark_dispatched,
    run_dispatch,
    verify_prepared,
    verify_seal,
)
from review_runtime import (
    GENERIC_SPECIALIST,
    MATERIALIZATION_FILE,
    SOURCE_SNAPSHOT_MANIFEST,
    RuntimeContractError,
    _snapshot_files,
)
from review_specialists import (
    GENERIC_INSTRUCTIONS_KEY,
    SpecialistError,
    check,
    holds_source_read,
    load_materialized_manifest,
    parse_unified_diff,
    verify_generic_instructions,
)
from snapshot_manifest import configured_exclusions
from text_lines import program_lines

# What the reviewer's checks raise when a file is not what prepare materialized, a refusal they word through
# json_writer, as of a name a lone surrogate holds, included.
REVIEWER_REFUSALS: tuple[type[Exception], ...] = (
    SpecialistError,
    LanguageError,
    RuntimeContractError,
    PersistenceError,
    OSError,
    *json_writer.CONTENT_ERRORS,
)


def verify_reviewer(state: RunState) -> None:
    """Fail a run whose reviewer no longer holds what prepare materialized, in every dispatch mode.

    Reviewers follow the files under the run's reviewer root, a specialist's suite profile where the suite keeps it,
    and the generic reviewer's instructions where the suite keeps them, when they review, while the record names the
    hashes prepare took. A reviewer's prompt makes every trusted file under the root its instructions, so a file added
    there reaches it as surely as one changed. So every file is hashed again: an entrypoint reviewer's by the check the
    Copilot CLI host runs when it starts, and a specialists reviewer's by the one prepare ran, which covers its suite
    profiles too; the root must hold only the files its materialization lists; and the generic reviewer's instructions,
    whenever a generic role is planned, alone or beside specialists, must still have the hash prepare recorded. The
    hashes the record will name must then be the materialization's and that one. A file changed, added, or gone since
    prepare fails the pull request with nothing recorded, as an inline run's seal does, naming a changed or missing
    file, and an added one for a specialists reviewer; an entrypoint reviewer's check names no added file. Each
    language guidance file a prompt embeds is held to the hash prepare recorded for it the same way. A run whose
    record names no hashes is held to its files alone here; one prepared before they were
    recorded lacks `prepared` too, which `verify_prepared` refuses.
    """
    selector = state["selector"]
    recorded = state["adapter"].get("source_hashes")
    generic = GENERIC_SPECIALIST in {role["id"] for role in state["roles"]}
    languages = state.get("language_guidance", {})
    try:
        if generic and recorded is not None:
            verify_generic_instructions(recorded)
        if languages:
            verify_guidance(recorded or {}, languages)
        materialized = _materialized_hashes(state)
    except REVIEWER_REFUSALS as exc:
        raise PipelineError(f"{selector}: the reviewer is not what prepare materialized: {exc}") from exc
    if recorded is None:  # a run prepared before the hashes were recorded, whose record names none
        return
    if generic:  # just checked against the file the role follows
        materialized[GENERIC_INSTRUCTIONS_KEY] = recorded[GENERIC_INSTRUCTIONS_KEY]
    for reference in languages:  # each just checked against the file its prompt embeds
        materialized[reference] = recorded[reference]
    differing = sorted(
        path for path in materialized.keys() | recorded.keys() if materialized.get(path) != recorded.get(path)
    )
    if differing:
        raise PipelineError(
            f"{selector}: the reviewer hashes the record would name are not the materialized reviewer's: "
            + ", ".join(differing)
        )


def _materialized_hashes(state: RunState) -> dict[str, str]:
    """The hashes of the files under the run's reviewer root and of its suite profiles, each checked against the file
    again, refusing a file the root holds that its materialization does not list; none without a reviewer root."""
    if state["reviewer_root"] is None:
        return {}
    root = Path(state["reviewer_root"])
    if state["kind"] == "entrypoint":
        materialized_reviewer_entrypoint(root)  # which also refuses a file it does not list
    else:
        load_materialized_manifest(root)
    metadata = read_json(root / MATERIALIZATION_FILE)
    added = sorted(_snapshot_files(root) - {*metadata["source_hashes"], MATERIALIZATION_FILE})
    if added:
        raise SpecialistError(f"files it does not list: {', '.join(added)}")
    return {**metadata["source_hashes"], **metadata.get("suite_profiles", {})}


def with_results(plan: dict[str, Any], results: Mapping[str, Path] | None) -> dict[str, Any]:
    """`plan` with each role's result read from the path `results` names for it, as check's copy, instead of the file
    its reviewer writes; `plan` itself when `results` is None."""
    if results is None:
        return plan
    roles = [{**role, "result_file": str(results.get(role["id"], role["result_file"]))} for role in plan["roles"]]
    return {**plan, "roles": roles}


def read_plan(run: Path, results: Mapping[str, Path] | None = None) -> dict[str, Any]:
    """A specialist run's plan, each role's result read from `results` where it names one."""
    return with_results(read_json(run / "work" / "plan.json", maximum_bytes=64 * 1024 * 1024), results)


def current_results(state: RunState) -> dict[str, Path]:
    """The result file of each role's current attempt, as run.json names it: a retry's own once check set the role
    aside, never the file the plan or an earlier attempt's prompt names."""
    return {role["id"]: Path(role["result_file"]) for role in state["roles"]}


def role_errors(run: Path, state: RunState, results: Mapping[str, Path] | None = None) -> dict[str, str]:
    """Each role whose result is missing or invalid, with the reason, each result read from the path `results` names
    for its role, by default the file its current attempt's reviewer writes."""
    results = current_results(state) if results is None else results
    if state["kind"] != "entrypoint":
        return check(read_plan(run, results))
    role = state["roles"][0]
    request = read_json(Path(state["request_path"]))
    value, unread = _entrypoint_result(role["id"], results.get(role["id"], Path(role["result_file"])))
    if unread is not None:
        return {role["id"]: unread}
    try:
        result = validate_adapter_result(
            value,
            expected_repository=request["repository"],
            expected_number=request["pull_number"],
            expected_head_sha=request["pull_request"]["head_sha"],
            prior_ids=[finding["id"] for finding in request["prior_findings"]],
            prior_severities=prior_severities(request),
            comment_ids=[comment["id"] for comment in request["github_comments"]],
            # A repository entrypoint reviewer may predate comment dispositions; if it gives any, it gives all.
            require_comment_dispositions=False,
        )
    except (PersistenceError, RecordError, ConfigurationError) as exc:
        return {role["id"]: str(exc)}
    if result["status"] != "complete":
        return {role["id"]: f"result status is {result['status']}"}
    # As a specialist's finding must sit in its own files, an entrypoint's must sit in a file the diff changes.
    changed = parse_unified_diff(read_diff(Path(request["diff_path"])))
    for finding in result["findings"]:
        if finding["path"] not in changed:
            return {
                role["id"]: f"Finding {finding['candidate_key']} at {finding['path']}:{finding['line']} is not on a "
                "file the pull request changes; take the path from a `diff --git` header in DIFF_FILE"
            }
    return {}


def _entrypoint_result(identity: str, path: Path) -> tuple[Any, str | None]:
    """An entrypoint reviewer's result as JSON, or why it has none, worded as a specialist's is and naming no path:
    the reason reaches the reviewer through its self-check, and a reviewer `check` set aside, told to fix its result,
    must never be handed the path of the file its retry is judged by. A result it cannot stat raises, never reads as
    missing."""
    try:
        present = file_presence.is_present(path)
    except file_presence.NotAFile:
        return None, f"{identity}: result file is not a file"
    if not present:
        return None, f"{identity}: result file is missing"
    try:
        return read_json(path), None
    except PersistenceError as exc:
        if isinstance(exc.__cause__, CONTENT_ERRORS):
            return None, f"{identity}: result file is not valid JSON: {exc.__cause__}"
        return None, f"{identity}: result file could not be read, as one past the size bound or one refused"


def count_reads(run: Path, state: RunState, roles: Sequence[str]) -> list[Path]:
    """Reduce each named role's read log, which the reviewer guard writes, to the distinct snapshot files it names and
    their bytes and the searches it holds, and add them to the role's counts in run.json's `reads`. Returns the logs it
    counted, which it leaves where they are: its caller writes run.json inside `counted_aside`, which moves them off
    where a count reads them first and removes them once run.json records them, so no path outlives the step, a log
    is never counted twice, and a step stopped before it records the counts leaves every log for the rerun to count
    whole, never a count or a claim lost with the log. A role counted before searches were keeps no
    `searches`, since its earlier searches are unknown. A role without a log is not counted: no guard ran for it, and on
    Claude Code `unguarded_roles` refuses its result. A run prepared before reads were counted has no `reads` and
    counts nothing. The snapshot's own manifest is not a file of the snapshot, as `review.snapshot.files` leaves it
    out, so reading it counts for nothing. A folder where a role's log should be is no log, as `claimed` reads it: the
    claim never makes one, so it shows no guard held the role, and the role is not counted, so `unguarded_roles` refuses
    its result on Claude Code. A logged path where nothing is, or a folder, which a search names, is not a file read and
    counts for nothing; a log or a logged path it cannot stat raises the stat's OSError, and a log line that is JSON
    but neither a path nor a search raises PipelineError naming its line, before any log is counted, so the
    step fails naming it and a rerun counts every log whole, never a count short of a file the reviewer read. check
    counts the log of a role it sets aside as well as one it accepts, and moves it off before it records the role set
    aside, so the next claim starts a log of the retry's own; counting a log forgets the role's mark in `read_marks`,
    since the attempt it counts is the one a guard claimed."""
    if "reads" not in state:
        return []
    read = [
        (role, log, *_read_log(log, run / "source"))
        for role in roles
        if file_presence.is_present(log := read_log(run, role), other_is_absent=True)
    ]
    for role, _, sizes, searches in read:
        total: ReadCount = state["reads"].get(role, {"files": 0, "bytes": 0, "searches": 0})
        count: ReadCount = {"files": total["files"] + len(sizes), "bytes": total["bytes"] + sum(sizes.values())}
        if "searches" in total:
            count["searches"] = total["searches"] + searches
        state["reads"][role] = count
        state.get("read_marks", {}).pop(role, None)
    return [log for _, log, _, _ in read]


def remove_logs(logs: Iterable[Path]) -> None:
    """Remove the read logs a step counted, or check moved aside, once run.json records them. One it cannot remove is
    left under the name it was moved to, which no count reads: the next check removes it, never counting it or
    putting it back, as run.json already records it."""
    for log in logs:
        with contextlib.suppress(OSError):
            log.unlink(missing_ok=True)


def counted_log(log: Path) -> Path:
    """Where a step moves a read log it counted while it records the count: off the path `count_reads` and a claim
    read, so a log run.json records is never counted again."""
    return log.with_name(f"{log.name}.counted")


@contextlib.contextmanager
def counted_aside(logs: Iterable[Path]) -> Iterator[None]:
    """Move each counted log to `counted_log` before the body, which writes run.json, and remove them all once it has.

    A log it cannot move, as one a reviewer's write holds open on Windows, raises OSError before run.json records any
    count, so the rerun counts it whole where it stands. A body that raises puts each moved log back where it was, after
    the lines of any log a claim started since, so the rerun counts it whole; one it cannot put back is left, the next
    check removes it, and its count is lost, so its role shows no claim and is refused rather than counted twice."""
    moved: list[tuple[Path, Path]] = []
    try:
        for log in logs:
            log.replace(aside := counted_log(log))
            moved.append((log, aside))
        yield
    except BaseException:
        for log, aside in moved:
            with contextlib.suppress(OSError):
                _put_back(aside, log)
        raise
    remove_logs(aside for _, aside in moved)


def _put_back(moved: Path, log: Path) -> None:
    """Return a moved log to where a claim is read: after the lines of a log a claim started since, which keeps both,
    or in its place; something other than a file there is no claim, so the moved log is left beside it."""
    if file_presence.is_present(log, other_is_absent=True):
        with log.open("ab") as stream:
            stream.write(moved.read_bytes())
        moved.unlink()
    elif not file_presence.is_occupied(log):
        moved.replace(log)


def set_aside_log(run: Path, role: str, attempt: int) -> Path:
    """Where check moves the read log of the attempt before `attempt` of a role it sets aside, named as its result is
    set aside: off the path a claim is read at, so the retry shows a claim of its own."""
    log = read_log(run, role)
    return log.with_name(f"{log.name}.rejected-{attempt}")


def _restore_set_aside_logs(run: Path, state: RunState) -> None:
    """Undo what a check stopped before it wrote run.json left of the logs it moved aside, before anything is judged.

    run.json records setting a role aside for attempt N, the name its log was moved to, only for a role it retries, as
    `attempts` N: such a log of an attempt run.json does not record yet is put back where a claim is read, after the
    lines of any log a claim started since, so the next check counts and judges it as if no check had run. A log of an
    attempt run.json records is removed, as one check could not remove after writing it. So is the log of a role check
    fails rather than retries, which run.json never records setting aside: once moved, it is no claim, so such a role
    shows none unless its count does, and is set aside again. Something other than a file where a claim is read is no
    claim: the log is left beside it, so the role shows none. A log it cannot put back raises OSError. A log a step
    left at `counted_log` is removed uncounted, never put back: run.json records its count, or `counted_aside` could
    not put it back, and then its role shows no claim, so it is refused rather than counted twice."""
    for role in state["roles"]:
        identity, attempts = role["id"], state["attempts"][role["id"]]
        remove_logs([counted_log(read_log(run, identity))])
        for attempt in range(1, attempts + 2):
            moved = set_aside_log(run, identity, attempt)
            if not file_presence.is_present(moved, other_is_absent=True):
                continue
            if attempt <= attempts or attempt > MAX_RETRIES or not _has_retry_files(state, role, attempt):
                remove_logs([moved])
                continue
            _put_back(moved, read_log(run, identity))


# A read log is what the reviewer guard's hook and the source scripts write, which no reading can tell from its path,
# so validation reads it as a program's output only by this declaration.
OUTPUT_SOURCES = {"_read_log.log": "the read log the guard's hook and the source scripts write, one JSON line each"}


def _log_lines(log: Path) -> list[str]:
    """A read log's lines, a byte that is not UTF-8 kept as a lone surrogate; a log it cannot read raises OSError."""
    return program_lines(log.read_bytes().decode("utf-8", "surrogateescape"))


def _read_log(log: Path, source: Path) -> tuple[dict[str, int], int]:
    """A read log's distinct snapshot files with their bytes, keyed as the file system compares paths, and the count
    of its searches.

    A line that is not UTF-8, or that json_reader refuses, is passed over: it holds no entry at all, as a write the
    guard's hook was stopped in the middle of leaves, so it is a read left uncounted, as a path the JSON writer refuses
    is. A line that is well-formed JSON but neither a path string nor a search object is refused by its line number
    before any log is counted: the guard, `source-file`, and `source-search` write only
    those two shapes, so such a line was written by something else, and counting the entries around it would judge the
    log whole when it is not.
    """
    manifest = path_key(source / SOURCE_SNAPSHOT_MANIFEST, textual=True)
    sizes: dict[str, int] = {}
    searches = 0
    for number, line in enumerate(_log_lines(log), start=1):
        try:
            line.encode("utf-8")  # a byte that is not UTF-8 was decoded to a lone surrogate
            entry = json_reader.loads(line)
        except (UnicodeEncodeError, *CONTENT_ERRORS):
            continue
        if is_search_entry(entry):
            searches += 1
            continue
        if not isinstance(entry, str):
            raise PipelineError(
                f"{log} line {number} is JSON but neither a snapshot path nor a search, the only entries the reviewer "
                "guard writes, so its reads cannot be counted"
            )
        # A path holding a NUL names no file, which file_presence refuses as an OSError: count it as nothing.
        target = source.joinpath(entry) if "\0" not in entry else source
        key = path_key(target, textual=True)
        if (
            key not in sizes
            and key != manifest
            and _inside(target, source)
            and file_presence.is_present(target, other_is_absent=True)
        ):
            sizes[key] = target.stat().st_size
    return sizes, searches


# What a refused role's reviewer does instead of the agent: work the review inline, where the seal holds it.
UNGUARDED_REMEDY = "prepare the review again with --inline"


def guard_runs(runtime: str, dispatch: str) -> bool:
    """Whether the reviewer guard holds a run's roles: only on Claude Code, to a role dispatched as a native subagent,
    one by one or by a Workflow. An inline role, the Copilot CLI host, and a Codex subagent run no guard."""
    return runtime == "claude-code" and dispatch == "subagents"


def unguarded_roles(run: Path, state: RunState, roles: Sequence[str]) -> dict[str, str]:
    """Each of these roles that its guard should have claimed and never did, with the reason its result is refused.

    On Claude Code a role dispatched as a native subagent, whether started one by one or by a Workflow, runs as the
    code-review-reviewer agent, whose hook, or the plugin's, runs the guard; the guard's claim creates the role's read
    log, and check counts the log into run.json's `reads` and removes it once run.json records the count. A role with
    neither ran with no hook, bound by its prompt alone. A count shows a claim only for the attempt check counted: once
    check sets the role aside it marks it in `read_marks`, having counted its log and moved it off where a claim is
    read, so the retry, a fresh reviewer, shows its own claim
    by the log that claim starts, and a retry no guard claimed is refused whatever an earlier attempt left. An inline
    role, the Copilot CLI host, and a Codex subagent run no guard, so they are never held to a claim.
    """
    if not guard_runs(state["runtime"], run_dispatch(state)):
        return {}
    counted, marked = state.get("reads", {}), state.get("read_marks", {})
    reason = UNGUARDED.format(remedy=UNGUARDED_REMEDY)
    return {role: reason for role in roles if (role not in counted or role in marked) and not claimed(run, role)}


# Why check and finalize refuse the result of a role its reviewer manifest holds to a source read when the attempt
# they judge read no file of the source snapshot, ending with the remedy, which review-prs's SKILL.md retries as any
# other reason.
UNREAD_SOURCE = (
    "the reviewer read no file of the source snapshot, and its reviewer manifest holds this role to a source read "
    "(reads_source): its instructions read files under SOURCE_ROOT before they conclude; rerun the role"
)


def planned_roles(run: Path, state: RunState, results: Mapping[str, Path] | None = None) -> list[dict[str, Any]]:
    """A specialist run's planned roles, as its plan names them; none for an entrypoint run, which plans none."""
    if state["kind"] == "entrypoint":
        return []
    roles: list[dict[str, Any]] = read_plan(run, results)["roles"]
    return roles


def unread_source_roles(
    run: Path, state: RunState, planned: Sequence[Mapping[str, Any]], roles: Sequence[str]
) -> dict[str, str]:
    """Each of `roles` that its reviewer manifest holds to a source read (`holds_source_read`) and whose attempt read
    no file of the source snapshot, with the reason its result is refused, recording in run.json's `source_reads` the
    files each held role's attempt read.

    Only a run the reviewer guard holds is judged: nothing counts what an inline role, the Copilot CLI host, or a Codex
    subagent read, so their reads are unknown, as their records say. A role every one of whose files the
    configuration's `snapshot_exclude` leaves out of the snapshot is not held, since a trusted setting chose that its
    files' source is not there to read; a file left out for any other reason, such as its size or its kind, is left
    out for what the pull request changes, and the reads its profile names lie elsewhere in the snapshot, so it holds
    the role as a file the snapshot holds does, and so does a role that names no file. The attempt's reads are its read
    log's entries, counted as `count_reads` counts them, and the log is the attempt's own, since check counts the log
    of an attempt it sets aside and moves it off where a claim is read: a search, a path that names no file of the
    snapshot, and the snapshot's own manifest are no file read. With
    no log, which check removes once run.json records its count, the attempt is judged by the files `source_reads`
    recorded when check
    judged it; with a log, by the larger of that record and the log, since a log another reviewer's claim of the
    accepted attempt starts after check counted it never takes back a read check recorded; with neither, it
    read nothing, so it is refused. A log it cannot read raises OSError, and one holding JSON of another shape raises
    PipelineError, never a read of nothing."""
    if not guard_runs(state["runtime"], run_dispatch(state)):
        return {}
    held = [role for role in planned if role["id"] in roles and holds_source_read(role)]
    if not held:
        return {}
    configured = configured_exclusions(run / "source")
    recorded = state.setdefault("source_reads", {})
    refused: dict[str, str] = {}
    for role in held:
        identity = role["id"]
        if role["files"] and all(path in configured for path in role["files"]):
            continue
        log = read_log(run, identity)
        if file_presence.is_present(log, other_is_absent=True):
            sizes, _ = _read_log(log, run / "source")
            recorded[identity] = max(recorded.get(identity, 0), len(sizes))
        if not recorded.get(identity):
            refused[identity] = UNREAD_SOURCE
    return refused


def guard_errors(run: Path, state: RunState, results: Mapping[str, Path], errors: Mapping[str, str]) -> dict[str, str]:
    """What check and finalize refuse, among the roles `errors` names no reason for, for what the reviewer guard shows
    of them: a role it never claimed, then a role held to a source read whose attempt read no file of the snapshot."""
    unguarded = unguarded_roles(run, state, [role["id"] for role in state["roles"] if role["id"] not in errors])
    judged = [role["id"] for role in state["roles"] if role["id"] not in {**errors, **unguarded}]
    return {**unguarded, **unread_source_roles(run, state, planned_roles(run, state, results), judged)}


def reviewer_seconds(state: RunState, results: Mapping[str, Path] | None = None) -> dict[str, int]:
    """Whole seconds from each role's dispatch to the last write of its result; untimed roles are left out. Each
    result is dated at the path `results` names for its role, as finalize reads check's copy, which check dates as the
    result it copied, so a reviewer that removes or rewrites its own file after check changes nothing.

    Windows dates a file from a coarser clock than the one dispatch reads, so a result written at once can carry an
    mtime a few milliseconds early: under a second early counts as zero. A second or more early is a result written
    before the role was handed out, which is not timed.
    """
    seconds = {}
    for role in state["roles"]:
        started = state.get("dispatched_at", {}).get(role["id"])
        if started is None:
            continue
        elapsed = (results or {}).get(role["id"], Path(role["result_file"])).stat().st_mtime - started
        if elapsed > -1:
            seconds[role["id"]] = max(0, round(elapsed))
    return seconds


def next_role(run: Path, services: Services) -> tuple[str, RunRole | None]:
    """An inline run's selector and the next role its orchestrating session works, or None once every role has a
    result.

    The run's sealed files must be unchanged. Every result written so far is sealed before the next role is handed
    out, so the roles after it cannot change it. A role is timed from its first hand-out, so a rerun counts toward it.
    """
    run = resolved_path(run)
    state = load_run(run)
    if run_dispatch(state) != "inline":
        raise PipelineError(f"{state['selector']} is not reviewed inline; dispatch its roles as prepare printed them")
    verify_seal(run, state)
    verify_reviewer(state)  # a suite profile lies outside the seal
    following = None
    for role in state["roles"]:
        result = Path(role["result_file"])
        # A result it cannot stat is the stat's OSError, never a role without one to hand out again unsealed.
        if file_presence.is_present(result):
            state["seal"]["results"].setdefault(role["id"], _sha256(result))
        elif file_presence.is_occupied(result):
            # A link to nothing reads as no result, but the reviewer's write would follow it and create the file it
            # leads to, so the role is never handed out with one in its result's place.
            raise PipelineError(
                f"{role['id']}'s result file {result} is a link to nothing, which a reviewer's write would follow; "
                "remove it, then run next-role again"
            )
        elif following is None:
            following = role
    if following is not None:
        state["dispatched_at"].setdefault(following["id"], services.clock())
    atomic_write_json(run / RUN_FILE, state)
    return state["selector"], following


def check_run(run: Path, services: Services | None = None) -> dict[str, Any]:
    """Validate results. An invalid result is set aside so a fresh reviewer can rerun that role, once.

    A Copilot CLI host still starting or running is not ready: its role is reported as running and left alone.
    Setting the role aside raises its attempt count, which a late host finds and so never promotes its result.
    """
    run = resolved_path(run)
    state = load_run(run)
    if run_dispatch(state) == "inline":
        verify_seal(run, state)
    if not _is_copilot_host_run(state):
        return _check_roles(run, state)
    services = services or Services()
    with host_lock(run):
        state = load_run(run)  # dispatch and the host change it under this lock
        host = host_state(run, probe=services.probe, now=services.clock())
        if host.status in {"starting", "running"}:
            return {
                "selector": state["selector"],
                "errors": {},
                "retry": [],
                "failed": {},
                "running": {state["roles"][0]["id"]: host.elapsed},
                "runtime": state["runtime"],
            }
        return _check_roles(run, state)


def take_results(state: RunState) -> dict[str, Path]:
    """Copy each role's result, as it stands now, to the path check keeps it at, and name the path each role's result
    is then judged at: its copy, or, for a result that is missing or not a file, its own path, so the reason given is
    the one it always was, with any copy an earlier check left removed. The copy is judged rather than the file, so a
    reviewer still writing after wait-reviewers reported it ready changes nothing check accepted or finalize records.
    An inline run's results are its own session's, written before check and held by its seal, which a copy would
    escape: each is judged as itself, and no copy is made."""
    if run_dispatch(state) == "inline":
        return {role["id"]: Path(role["result_file"]) for role in state["roles"]}
    paths: dict[str, Path] = {}
    digests = state.setdefault("accepted", {})
    for role in state["roles"]:
        result, copy = Path(role["result_file"]), accepted_result(role)
        try:
            present = file_presence.is_present(result)
        except file_presence.NotAFile:
            present = False
        if present:
            status = result.stat()
            data = result.read_bytes()
            replace_bytes(copy, data)
            # Dated as the result it copies, so a role's time is its reviewer's, not check's.
            os.utime(copy, ns=(status.st_atime_ns, status.st_mtime_ns))
            # The digest of the bytes written, so a copy rewritten before or after it is judged fails finalize: no
            # guard holds a Codex subagent or the Copilot CLI host to its own result file.
            digests[role["id"]] = hashlib.sha256(data).hexdigest()
            paths[role["id"]] = copy
        else:
            copy.unlink(missing_ok=True)
            digests.pop(role["id"], None)
            paths[role["id"]] = result
    return paths


def checked_results(state: RunState) -> dict[str, Path]:
    """The path finalize reads each role's result at: the copy check accepted, or, for a run no check copied, as one
    checked by an earlier version, the result itself; once a check of this version ran, every role must have the
    copy it accepted, matching its digest, so a role it set aside, or never accepted, is refused rather than read from
    the file its reviewer writes. A copy it cannot stat raises, never reads as no copy. An inline run's results are
    read as themselves, whatever stands at a copy's path: its seal, which finalize verifies first, holds each result,
    and nothing holds a copy, which another run's inline role could write."""
    if run_dispatch(state) == "inline":
        return {role["id"]: Path(role["result_file"]) for role in state["roles"]}
    if "accepted" not in state:  # no check of this version copied this run's results
        return {role["id"]: Path(role["result_file"]) for role in state["roles"]}
    digests = state["accepted"]
    paths: dict[str, Path] = {}
    for role in state["roles"]:
        copy, digest = accepted_result(role), digests.get(role["id"])
        if digest is None:
            raise PipelineError(
                f"{state['selector']} {role['id']}: check has accepted no result of this role; run check, and rerun "
                "the role for any RETRY it prints"
            )
        if not file_presence.is_present(copy) or _sha256(copy) != digest:
            raise PipelineError(
                f"{state['selector']} {role['id']}: {copy}, the copy of its result check accepted, changed or is gone "
                "since check; run check again"
            )
        paths[role["id"]] = copy
    return paths


# Why a role set aside is failed rather than retried when its run names no prompt of the retry's own, ending with the
# remedy: a retry handed the first prompt would write the result a reviewer set aside may still write.
NO_RETRY_FILES = (
    "this run names no prompt of the retry's own, as one prepared before retries had their own result file, so a "
    "reviewer set aside could still write the result its retry is judged by; prepare the review again"
)


def _has_retry_files(state: RunState, role: RunRole, attempt: int) -> bool:
    """Whether retry `attempt` of a role has files of its own, or needs none, as a role no subagent reviews."""
    return run_dispatch(state) != "subagents" or len(role.get("retries", [])) >= attempt


def _own_retry(state: RunState, role: RunRole, attempt: int) -> bool:
    """Make the prompt and result file prepare wrote for retry `attempt` the role's own, unless no reviewer can still
    be writing its earlier result: an inline role, which its own session works one at a time, and the Copilot CLI host,
    which promotes its result only while its claim holds that attempt, keep their files. Returns False for a role a
    subagent reviews whose run names no such files, which is not retried. A file already where the retry's result goes
    is removed, so the retry's check judges only what its reviewer writes; one it cannot remove raises."""
    if run_dispatch(state) != "subagents":
        return True
    if not _has_retry_files(state, role, attempt):
        return False
    files = role["retries"][attempt - 1]
    Path(files["result_file"]).unlink(missing_ok=True)
    role["prompt_file"], role["result_file"] = files["prompt_file"], files["result_file"]
    return True


def _check_roles(run: Path, state: RunState) -> dict[str, Any]:
    # Before any result counts: the reviewer files they follow, named as such, then every other file prepare wrote, the
    # prompts and inputs the reviewers read among them.
    verify_reviewer(state)
    verify_prepared(run, state)
    _restore_set_aside_logs(run, state)
    results = take_results(state)
    errors = role_errors(run, state, results)
    if run_dispatch(state) != "inline":
        # A result that appeared after take_results found none was judged as its reviewer may still write it, with no
        # copy for finalize to read, so its role is set aside like any other result check cannot accept.
        for role in state["roles"]:
            if role["id"] not in errors and role["id"] not in state.get("accepted", {}):
                errors[role["id"]] = "result file appeared while check ran, after it looked for one; rerun the role"
    errors.update(guard_errors(run, state, results, errors))
    retry: list[RunRole] = []
    failed: dict[str, str] = {}
    seal = state.get("seal")  # an inline run's
    # Every role's reads are counted now, an accepted role's and a role set aside's, and no log is removed until
    # run.json records the counts, so a check stopped before then leaves each log for the next check to count and
    # judge.
    counted = count_reads(run, state, [role["id"] for role in state["roles"]])
    guarded = guard_runs(state["runtime"], run_dispatch(state))
    if seal is not None:
        for role in state["roles"]:
            if role["id"] in errors:
                seal["results"].pop(role["id"], None)  # set aside, so next-role hands the role out again
            else:
                seal["results"].setdefault(role["id"], _sha256(Path(role["result_file"])))
    # Each role set aside, with its result and check's copy of it as they were, its next attempt, and whether it is
    # retried: every retry's files are taken before any log is moved or any result removed or renamed, so a retry's
    # result file it cannot clear stops check with every log where the guard and the next check read it.
    aside = [
        (role, Path(role["result_file"]), accepted_result(role), state["attempts"][role["id"]] + 1)
        for role in state["roles"]
        if role["id"] in errors
    ]
    retried = {role["id"]: attempt <= MAX_RETRIES and _own_retry(state, role, attempt) for role, _, _, attempt in aside}
    claims = {read_log(run, role["id"]) for role, _, _, _ in aside}
    # An accepted role's counted log leaves where a count reads it before run.json records the count, and is removed
    # once it does, so a log it cannot remove is never counted again; one it cannot move stops check unrecorded.
    with counted_aside(log for log in counted if log not in claims):
        # Each set-aside attempt's log leaves the place a claim is read before run.json records the role set aside,
        # named by that attempt, so a check stopped before the record leaves it for the next check to put back.
        moved = []
        for role, _, _, attempt in aside:
            if file_presence.is_present(log := read_log(run, role["id"]), other_is_absent=True):
                log.replace(moved_log := set_aside_log(run, role["id"], attempt))
                moved.append(moved_log)
        for role, result, copy, attempt in aside:
            identity = role["id"]
            copy.unlink(missing_ok=True)
            state.get("accepted", {}).pop(identity, None)
            state.get("source_reads", {}).pop(identity, None)
            if guarded:  # set aside since check counted its log: its next result needs a claim of its own
                state.setdefault("read_marks", {})[identity] = 0
            if file_presence.is_occupied(result):  # a result it cannot stat raises, never stays to pass as the retry's
                result.replace(result.with_name(f"{result.name}.rejected-{attempt}"))
            if attempt > MAX_RETRIES:
                failed[identity] = errors[identity]
            elif not retried[identity]:
                failed[identity] = f"{errors[identity]}; {NO_RETRY_FILES}"
            else:
                state["attempts"][identity] = attempt
                retry.append(role)
        atomic_write_json(run / RUN_FILE, state)
    # Then the set-aside logs run.json now records, and any log a claim started where a set-aside role's claim is read
    # while check ran: the retry starts only once check prints it, so such a log was never the retry's claim.
    remove_logs([*moved, *claims])
    return {
        "selector": state["selector"],
        "errors": errors,
        "retry": retry,
        "failed": failed,
        "running": {},
        "runtime": state["runtime"],
    }


def validate_result(run: Path, role: str) -> str | None:
    """Why check would reject this role's result for what it holds, or None. It only reads: no rename, no retry
    counted. It is the reviewer's self-check, so it leaves the guard's claim to check: a reviewer is never told how to
    show one."""
    run = resolved_path(run)
    state = load_run(run)
    if role not in {entry["id"] for entry in state["roles"]}:
        raise PipelineError(f"{role} is not a reviewer role of {run}")
    return role_errors(run, state).get(role)


# The exact task each reviewer receives, on the native-subagent path and in a Workflow alike.
REVIEWER_TASK = "Read {prompt} and follow it exactly. It is your complete task."


# The subagent type that runs each role, deployed from agents/ with ejryan89-code-review-core, or namespaced by the
# plugin these scripts run from. Its hook, or the plugin's, runs review_guard.py.
REVIEWER_AGENT = reviewer_agent_type(PLUGIN)


WORKFLOW_SCRIPT = """export const meta = {{
  name: 'review-prs-reviewers',
  description: 'Run every prepared reviewer role of a review-prs batch',
  phases: [{{ title: 'Review' }}],
}}
// Generated by review_pipeline.py workflow. Each role is one reviewer; check and finalize run afterwards.
// Each run: [pull request, run folder, [[role, prompt relative to the run folder, model or null, effort or null]]]
const RUNS = [
{runs}
]
const [BEFORE, AFTER, SEP] = {task_parts}
const ROLES = RUNS.flatMap(([pull, run, roles]) => roles.map(([id, prompt, model, effort]) =>
  ({{ label: pull + ' ' + id, task: BEFORE + run + SEP + prompt + AFTER, model, effort }})))
const start = (role, agentType) =>
  agent(role.task, {{ label: role.label, phase: 'Review', agentType,
    ...(role.model ? {{ model: role.model }} : {{}}), ...(role.effort ? {{ effort: role.effort }} : {{}}) }})
// A role whose guarded reviewer fails is left unfinished, never rerun unguarded: check retries it.
const replies = await parallel(ROLES.map(role => () => start(role, '{reviewer_agent}').catch(() => null)))
return {{ roles: ROLES.length, unfinished: ROLES.filter((role, index) => !replies[index]).map(role => role.label) }}
"""


# The script is passed to the Workflow tool inline: it refuses a script path in a run folder under the system temp
# directory, which is neither one it returned nor under the session's working directory.
SCRIPT_BEGIN = "BEGIN_WORKFLOW_SCRIPT"


SCRIPT_END = "END_WORKFLOW_SCRIPT"


def workflow_script(runs: list[Path]) -> tuple[Path, str, int]:
    """Write and return a Workflow script that starts every role of these runs at once, with no barrier between
    pulls. It is compact, because the orchestrator passes it to the Workflow tool as text: each role is its id,
    its prompt's path relative to the run folder, and its model, and the script builds each task from them.

    A Workflow can only start agents, so prepare, check, retries, and finalize stay with the orchestrator, and
    check remains the authority on every result.
    """
    entries: list[str] = []
    count = 0
    states = [(resolved_path(run), load_run(resolved_path(run))) for run in runs]
    for _, state in states:
        if run_dispatch(state) == "inline":
            raise _inline_only(state)
        if state["runtime"] == "copilot-cli":
            raise PipelineError(f"{state['selector']} runs on the Copilot CLI host; dispatch it instead")
    # Every configuration is read before any run is marked, so one that cannot be read leaves every run as it was.
    efforts = [load_config(Path(state["config_path"])).get("reviewer_effort") for _, state in states]
    for (run, state), default_effort in zip(states, efforts, strict=True):
        # Every prepared run waited for the whole batch to be prepared; its reviewers start with this script.
        mark_dispatched(run)
        # A specialist's own effort from the manifest wins over the configured default for every reviewer.
        roles = [
            [
                role["id"],
                str(Path(role["prompt_file"]).relative_to(run)),
                role.get("model"),
                role.get("effort") or default_effort,
            ]
            for role in state["roles"]
        ]
        count += len(roles)
        entries.append(json_writer.dumps([state["selector"], str(run), roles], ensure_ascii=False))
    if not count:
        raise PipelineError("No reviewer roles to run")
    before, after = REVIEWER_TASK.split("{prompt}")
    text = WORKFLOW_SCRIPT.format(
        runs=",\n".join(entries), reviewer_agent=REVIEWER_AGENT, task_parts=json_writer.dumps([before, after, os.sep])
    )
    # Kept with the first run for inspection; finalize removes it with the run.
    script = resolved_path(runs[0]) / "reviewers.workflow.js"
    atomic_write_text(script, text)
    return script, text, count


WAIT_POLL_SECONDS = 2


MAX_WAIT_SECONDS = 300


def _copilot_run(run: Path) -> tuple[Path, RunState, str]:
    """A Copilot CLI host run, its state, and its one reviewer, whose name every host failure carries."""
    run = resolved_path(run)
    state = load_run(run)
    if run_dispatch(state) == "inline":
        raise _inline_only(state)
    if not _is_copilot_host_run(state):
        raise PipelineError("dispatch runs only a Copilot CLI entrypoint reviewer; delegate the ROLE prompts instead")
    return run, state, state["roles"][0]["id"]


def dispatch_copilot(run: Path, services: Services) -> Path:
    """Start the Copilot CLI host detached and return at once; refuse while an earlier host is still going."""
    run, _, reviewer = _copilot_run(run)
    with host_lock(run):
        host = host_state(run, probe=services.probe, now=services.clock())
        if host.status == "running":
            raise PipelineError(f"{reviewer}: the Copilot CLI host is still running (PID {host.pid})")
        if host.status == "starting":
            raise PipelineError(f"{reviewer}: the Copilot CLI host is still starting")
        claim = new_claim(run, generation=load_run(run)["attempts"][reviewer], now=services.clock())
        if claim["attempt"] == 1:
            mark_dispatched(run)
    pid = services.launch(
        [sys.executable, "-B", str(PIPELINE_SCRIPT), "host", "--run", str(run), "--token", claim["token"]],
        run,
        host_log_path(run, claim["attempt"]),
    )
    with host_lock(run):
        record_host_process(run, claim["token"], pid, services.probe(pid).start_time)
    return run


def run_host(run: Path, token: str, services: Services) -> str:
    """The detached host dispatch starts: run Copilot, promote its result only while the claim holds, and record
    the outcome. Returns the outcome, or `superseded` without running when the claim no longer holds."""
    run, state, reviewer = _copilot_run(run)

    def generation() -> int:
        return load_run(run)["attempts"][reviewer]

    with host_lock(run):
        claim = claim_holds(run, token, generation())
        if claim is None:
            return "superseded"
        # Dispatch records the host; this covers a dispatch stopped between starting it and recording it.
        record_host_process(run, token, os.getpid(), services.probe(os.getpid()).start_time)
    try:
        # The host builds its reviewer's prompt from the request prepare wrote, which no seal holds.
        verify_prepared(run, state)
    except EXPECTED_ERRORS as exc:
        write_outcome(run, claim, "failed", str(exc))
        return "failed"

    def promote(staging: Path, result: Path) -> bool:
        with host_lock(run):
            if claim_holds(run, token, generation()) is None:
                return False
            staging.replace(result)
            return True

    attempt = claim["attempt"]
    try:
        run_copilot(
            run_directory=run,
            # A host run's reviewer is an entrypoint, which prepare materialized, so its root is recorded.
            materialized_root=Path(cast(str, state["reviewer_root"])),
            request_path=Path(state["request_path"]),
            result_path=Path(state["result_path"]),
            staging_path=staging_path(run, attempt),
            snapshot_stamp=state.get("snapshot_stamp"),  # a run prepared before stamps has none
            effort=state["roles"][0].get("effort"),  # a run prepared before efforts reached the host has none
            promote=promote,
            diagnostic_path=run / f"copilot-diagnostic-{attempt}.jsonl",
            isolation_root=run / f"copilot-isolation-{attempt}",
            runner=services.copilot_runner,
            executable=services.copilot_executable,
        )
        status, reason = "dispatched", None
    except HostSuperseded as exc:
        status, reason = "superseded", str(exc)
    except EXPECTED_ERRORS as exc:
        status, reason = "failed", str(exc)
    write_outcome(run, claim, status, reason)
    return status


def wait_for_host(run: Path, timeout: int, services: Services) -> tuple[Path | None, int]:
    """Wait at most `timeout` seconds for the host: its result file when it is done, or None and the seconds it
    has run so far. A host that failed, ended without a result, or was never dispatched is a PipelineError naming
    the reviewer."""
    run, state, reviewer = _copilot_run(run)
    deadline = services.clock() + timeout
    while True:
        host = host_state(run, probe=services.probe, now=services.clock())
        if host.status == "done" and host.outcome == "dispatched":
            return Path(state["result_path"]), host.elapsed
        if host.status not in {"starting", "running"}:
            raise PipelineError(f"{reviewer}: {host.reason}")
        remaining = deadline - services.clock()
        if remaining <= 0:
            return None, host.elapsed
        services.sleep(min(WAIT_POLL_SECONDS, remaining))


# A Workflow role without a valid result this long after it was handed out is no longer waited for, so the wait ends
# even when the Workflow's completion never reaches the session. Longer than the Copilot host's 30 minutes, because a
# role's clock starts when workflow writes the script and a role queued behind the tool's concurrency limit starts late.
REVIEWER_LIMIT_SECONDS = 3600


def reviewer_progress(run: Path, state: RunState, now: float) -> dict[str, tuple[str, int]]:
    """Each role's state, `ready`, `running`, or `overdue`, and its whole seconds since it was handed out.

    It only reads, as validate-result does. An invalid result may be one its reviewer is still fixing, so it counts as
    running and is left alone: check stays the only step that sets a result aside and counts a retry, and the only
    one that holds a role to its guard's claim and to its manifest's source read, so a valid result the guard never
    claimed, or one whose reviewer read no source file it was held to, is ready for check to refuse.
    """
    errors = role_errors(run, state)
    started = state.get("dispatched_at", {})
    progress = {}
    for role in state["roles"]:
        elapsed = max(0, round(now - started.get(role["id"], now)))
        if role["id"] not in errors:
            status = "ready"
        elif elapsed >= REVIEWER_LIMIT_SECONDS:
            status = "overdue"
        else:
            status = "running"
        progress[role["id"]] = (status, elapsed)
    return progress


def wait_for_reviewers(
    runs: list[Path], timeout: int, services: Services
) -> tuple[list[tuple[str, dict[str, tuple[str, int]]]], dict[Path, str]]:
    """Wait at most `timeout` seconds until no role of these runs is running.

    The orchestrator runs this while the Workflow's reviewers work, so it never has to end its turn to wait: the
    skill's tool grants last only for the turn that invoked it, and check and finalize must run in that turn.
    Returns each run's selector and role progress, in the given order, and the reason for each run that cannot be read.
    """
    loaded: list[tuple[Path, RunState]] = []
    failures: dict[Path, str] = {}
    for run in runs:
        try:
            resolved = resolved_path(run)
            state = load_run(resolved)
            if run_dispatch(state) == "inline":
                raise _inline_only(state)
            if _is_copilot_host_run(state):
                raise PipelineError(f"{state['selector']} runs on the Copilot CLI host; wait for it with wait")
            loaded.append((resolved, state))
        except EXPECTED_ERRORS as exc:
            failures[run] = str(exc)
    deadline = services.clock() + timeout
    while True:
        now = services.clock()
        progress = []
        for run, state in loaded:
            try:
                progress.append((run, state["selector"], reviewer_progress(run, state, now)))
            except EXPECTED_ERRORS as exc:
                failures[run] = str(exc)
        loaded = [(run, state) for run, state in loaded if run not in failures]
        running = any(status == "running" for _, _, roles in progress for status, _ in roles.values())
        remaining = deadline - services.clock()
        if not running or remaining <= 0:
            return [(selector, roles) for _, selector, roles in progress], failures
        services.sleep(min(WAIT_POLL_SECONDS, remaining))


def unfinalized_selector(run: Path) -> str | None:
    """The pull request a run directory still holds unfinalized, or None once finalize has removed the run.

    finalize is the only step that removes a published run, and prepare never prints RUN for a directory it removed,
    so a run directory that is gone was recorded, and so is one finalize marked recorded because it could not remove
    it. One that remains otherwise, after a failure or with nobody finalizing it, is its pull request's failure, and
    one it cannot stat is the OSError file_presence raises, never a recorded run.
    """
    run = resolved_path(run)
    if not file_presence.is_directory(run) or file_presence.is_present(run / RECORDED_FILE):
        return None
    return load_run(run)["selector"]
