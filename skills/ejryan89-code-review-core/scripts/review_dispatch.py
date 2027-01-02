"""Working a run's roles: checking results, handing out inline roles, Workflow scripts, and the Copilot CLI host."""

from __future__ import annotations

import hashlib
import os
import sys
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import file_presence
import json_reader
import json_writer
from atomic_file import read_refusals, replace_bytes, while_refused
from name_lists import listed_names
from path_containment import resolved_path
from path_keys import path_key
from review_config import load_config
from review_guard import (
    UNGUARDED,
    beside_result,
    claimed,
    is_diff_entry,
    is_ended_entry,
    is_search_entry,
    is_stops_entry,
    is_unmatched_entry,
    read_log,
    reservation_marker,
    reviewer_agent_type,
)
from review_hosts import (
    HostSuperseded,
    claim_holds,
    host_lock,
    host_log_path,
    host_state,
    materialized_reviewer_entrypoint,
    new_claim,
    read_claim,
    record_host_process,
    run_copilot,
    staging_path,
    write_outcome,
)
from review_io import (
    CONTENT_ERRORS,
    PersistenceError,
    atomic_write_json,
    atomic_write_text,
    content_reason,
    read_diff,
    read_json,
)
from review_languages import LanguageError, verify_guidance
from review_operation import prior_severities
from review_records import DiffRead, RecordError, unread_lines, validate_adapter_result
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
    READS_EACH_FILE,
    SOURCE_SNAPSHOT_MANIFEST,
    RuntimeContractError,
    _snapshot_files,
)
from review_specialists import (
    GENERIC_INSTRUCTIONS_KEY,
    PLAN_BYTES,
    AnalyzerListingError,
    CitedFileError,
    CitedSource,
    SpecialistError,
    check,
    entrypoint_analyzer_error,
    holds_source_read,
    load_materialized_manifest,
    parse_unified_diff,
    quoted_path,
    verify_generic_instructions,
)
from review_vocabularies import guard_runs
from skill_roots import plugin_name
from snapshot_manifest import configured_exclusions, snapshot_sources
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
            + listed_names(differing, line=str)
        )


def _materialized_hashes(state: RunState) -> dict[str, str]:
    """The hashes of the files under the run's reviewer root, of its suite profiles, and of its suite conditions'
    scripts, each checked against the file again, refusing a file the root holds that its materialization does not
    list; none without a reviewer root."""
    if state["reviewer_root"] is None:
        return {}
    root = Path(state["reviewer_root"])
    if state["kind"] == "entrypoint":
        materialized_reviewer_entrypoint(root)  # which also refuses a file it does not list
    else:
        load_materialized_manifest(root)
    metadata = read_json(root / MATERIALIZATION_FILE, reviewer_written=True)
    added = sorted(_snapshot_files(root) - {*metadata["source_hashes"], MATERIALIZATION_FILE})
    if added:
        raise SpecialistError(f"files it does not list: {listed_names(added, line=str)}")
    return {**metadata["source_hashes"], **metadata.get("suite_profiles", {}), **metadata.get("suite_conditions", {})}


def with_results(plan: dict[str, Any], results: Mapping[str, Path] | None) -> dict[str, Any]:
    """`plan` with each role's result read from the path `results` names for it, as check's copy, instead of the file
    its reviewer writes; `plan` itself when `results` is None."""
    if results is None:
        return plan
    roles = [{**role, "result_file": str(results.get(role["id"], role["result_file"]))} for role in plan["roles"]]
    return {**plan, "roles": roles}


def read_plan(run: Path, results: Mapping[str, Path] | None = None) -> dict[str, Any]:
    """A specialist run's plan, each role's result read from `results` where it names one."""
    return with_results(read_json(run / "work" / "plan.json", maximum_bytes=PLAN_BYTES), results)


def current_results(state: RunState) -> dict[str, Path]:
    """The result file of each role's current attempt, as run.json names it: a retry's own once check set the role
    aside, never the file the plan or an earlier attempt's prompt names."""
    return {role["id"]: Path(role["result_file"]) for role in state["roles"]}


def cited_source(run: Path, state: RunState, request: Mapping[str, Any]) -> CitedSource:
    """Where `check` and `finalize` read the code a finding cites: the run's own source snapshot, fetched from the
    run's source repository when it is lazy, at the request's repository and head, through the run folder, which is
    on the snapshot's volume, as a reviewer's `source-file` fetch is, each spelled as `source-file` spells it."""
    run = resolved_path(run)
    repository = state.get("source_repository")
    return CitedSource(
        root=run / "source",
        checkout=None if repository is None else Path(repository),
        repository=request["repository"],
        commit=request["pull_request"]["head_sha"],
        staging=run,
    )


def cited_failure(step: str, error: CitedFileError) -> PipelineError:
    """The failure of a step that could not read a cited file as the snapshot lists it, which no retry of a role can
    fix."""
    return PipelineError(f"{step} could not read the code a finding cites: {error}")


def role_errors(run: Path, state: RunState, results: Mapping[str, Path] | None = None, *, step: str) -> dict[str, str]:
    """Each role whose result is missing or invalid, with the reason, each result read from the path `results` names
    for its role, by default the file its current attempt's reviewer writes. A cited file the snapshot lists but
    cannot give as it lists it fails `step`, the command judging the results, with PipelineError."""
    results = current_results(state) if results is None else results
    request = read_json(Path(state["request_path"]), reviewer_written=True)
    if state["kind"] != "entrypoint":
        try:
            return check(read_plan(run, results), cited_source(run, state, request))
        except CitedFileError as exc:
            raise cited_failure(step, exc) from exc
    role = state["roles"][0]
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
    except (PersistenceError, RecordError) as exc:
        return {role["id"]: str(exc)}
    if result["status"] != "complete":
        return {role["id"]: f"result status is {result['status']}"}
    if result.get("ci_dispositions"):  # an empty list accounts for none, and the record leaves it out
        reason = (
            "The result gives ci_dispositions, but an entrypoint reviewer is given no check runs to account for; "
            "leave ci_dispositions out"
        )
        return {role["id"]: reason}
    if result.get("noted"):
        reason = "The result gives noted, which the entrypoint protocol does not take; leave noted out"
        return {role["id"]: reason}
    if result.get("entries"):
        reason = "The result gives entries, which the entrypoint protocol does not take; leave entries out"
        return {role["id"]: reason}
    # As a specialist's finding must sit in its own files, an entrypoint's must sit in a file the diff changes, and its
    # analyzer coverage is held to the run's analyzer listing as a specialist's is. Its protocol takes no `cited`, which
    # only a specialist whose manifest sets `cites` gives.
    changed = parse_unified_diff(read_diff(Path(request["diff_path"])))
    for index, finding in enumerate(result["findings"]):
        if "cited" in finding:
            return {
                role["id"]: f"Finding {index} gives cited, which the entrypoint protocol does not "
                "take; leave cited out and name the site in the finding's body"
            }
        if finding["path"] not in changed:
            return {
                role["id"]: f"Finding {index} is not on a file the pull request changes; take its path from a "
                "`diff --git` header in DIFF_FILE"
            }
    try:
        error = entrypoint_analyzer_error(run, result["findings"])
    except AnalyzerListingError as exc:
        raise PipelineError(
            f"{step} could not read the run's analyzer listing: {exc}; prepare the review again"
        ) from exc
    return {} if error is None else {role["id"]: error}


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
        return read_json(path, reviewer_written=True), None
    except PersistenceError as exc:
        if isinstance(exc.__cause__, CONTENT_ERRORS):
            return None, f"{identity}: result file is not valid JSON: {content_reason(exc.__cause__)}"
        return None, f"{identity}: result file could not be read, as one past the size bound or one refused"


def count_reads(run: Path, state: RunState) -> dict[str, ReadCount]:
    """The reads of each role whose attempts the reviewer guard logged, for its record: the distinct snapshot files
    each attempt's read log names, with their bytes, and the searches it holds, summed over the role's attempts, the
    first through the current one. A role no attempt of which has a log is left out, so its record gives its counts as
    null: no guard ran for it, and on Claude Code `unguarded_roles` refuses its result.

    It only reads: run.json records no count, and no log is moved or removed, so a step stopped part way leaves nothing
    to restore, and counting again gives the same counts. A log only grows, so the counts are of the logs as they stand
    when finalize runs: a read the accepted reviewer made after check, and one a reviewer check set aside made before
    check recorded that, count for the attempt that made them. The snapshot's own manifest is not a file of the
    snapshot, as `review.snapshot.files` leaves it out, so reading it counts for nothing. A folder where a log should
    be is no log, as `claimed` reads it. A logged path where nothing is, or a folder, which a search names, is not a
    file read and counts for nothing; a log or a logged path it cannot stat raises the stat's OSError, and a log line
    that is JSON but none of the guard's entries, as `_log_entries` reads them, raises PipelineError naming its line,
    so the step fails naming it, never a count short of a file the reviewer read."""
    counts: dict[str, ReadCount] = {}
    for role in state["roles"]:
        identity = role["id"]
        for attempt in range(state["attempts"][identity] + 1):
            log = read_log(run, identity, attempt)
            if not file_presence.is_present(log, other_is_absent=True):
                continue
            sizes, searches = _read_log(log, run / "source")
            total = counts.get(identity, {"files": 0, "bytes": 0, "searches": 0})
            counts[identity] = {
                "files": total["files"] + len(sizes),
                "bytes": total["bytes"] + sum(sizes.values()),
                "searches": total["searches"] + searches,
            }
    return counts


def attempt_log(run: Path, state: RunState, role: str) -> Path:
    """The read log of the role's current attempt, the one check and finalize judge."""
    return read_log(run, role, state["attempts"][role])


# A read log is what the reviewer guard's hook writes, which no reading can tell from its path, so validation reads it
# as a program's output only by this declaration.
OUTPUT_SOURCES = {"_read_log.log": "the read log the reviewer guard's hook writes, one JSON line each"}


def _log_lines(log: Path, *, replaced: bool = False) -> list[str]:
    """A read log's lines, a byte that is not UTF-8 kept as a lone surrogate; a log it cannot read raises OSError. A
    log the guard is `replaced` filling, its reservation beside its marker, is read through `while_refused`, since
    Windows refuses an open that meets the replace, or hides the name for a moment. Something other than a file in its
    place raises `file_presence.NotAFile` before anything opens it, as a FIFO's open would wait for a writer."""

    def read() -> bytes:
        file_presence.is_present(log)
        return log.read_bytes()

    data = while_refused(read, read_refusals(replaced=True)) if replaced else read()
    return program_lines(data.decode("utf-8", "surrogateescape"))


# The guard's log entries other than a snapshot path, each by the reader that tells it.
LOG_SHAPES = (is_search_entry, is_diff_entry, is_unmatched_entry, is_stops_entry, is_ended_entry)


def _log_entries(log: Path, *, replaced: bool = False) -> Iterator[tuple[int, object]]:
    """Each entry of a read log with its line number, the guard's six shapes alone: a snapshot path, a search, a
    read of the role's diff, a line of it a Read returned as neither decoding, the stops mark a claim made through the
    agent's tracked command writes first, and the ended mark its Stop hook writes.

    A line that is not UTF-8, or that json_reader refuses, is passed over: it holds no entry at all, as a write the
    guard's hook was stopped in the middle of leaves, so it is a read left uncounted, as a path the JSON writer refuses
    is. A line that is well-formed JSON of any other shape is refused by its line number: the guard writes only those
    six, so such a line was written by something else, and counting the entries around it would judge the log whole
    when it is not.
    """
    for number, line in enumerate(_log_lines(log, replaced=replaced), start=1):
        try:
            line.encode("utf-8")  # a byte that is not UTF-8 was decoded to a lone surrogate
            entry = json_reader.loads(line)
        except (UnicodeEncodeError, *CONTENT_ERRORS):
            continue
        if not (isinstance(entry, str) or any(shape(entry) for shape in LOG_SHAPES)):
            raise PipelineError(
                f"{log} line {number} is JSON but not a snapshot path, a search, a read of the role's diff, a line of "
                "it no Read returned whole, the stops mark of a claim made through the tracked command, or the ended "
                "mark of its reviewer's end, the only entries the reviewer guard writes, so its reads cannot be counted"
            )
        yield number, entry


def _read_log(log: Path, source: Path) -> tuple[dict[str, int], int]:
    """A read log's distinct snapshot files with their bytes, keyed as the file system compares paths, and the count
    of its searches, its entries read as `_log_entries` reads them. A read of the role's diff is neither."""
    manifest = path_key(source / SOURCE_SNAPSHOT_MANIFEST, textual=True)
    sizes: dict[str, int] = {}
    searches = 0
    for _, entry in _log_entries(log):
        if is_search_entry(entry):
            searches += 1
            continue
        if not isinstance(entry, str):
            continue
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


def _diff_line_counts(diff: Path) -> tuple[int, int]:
    """A diff's lines a reviewer must read, split at LF as every DIFF_FILE reader splits them, and its line count as
    Claude Code's Read numbers it, one more than its LFs: every DIFF_FILE prepare writes ends in one, so its last line
    as Read numbers it is the empty one after that LF, which holds nothing to read. Something other than a file in its
    place raises `file_presence.NotAFile` before anything opens it."""
    file_presence.is_present(diff)
    data = diff.read_bytes()
    breaks = data.count(b"\n")
    return (breaks if not data or data.endswith(b"\n") else breaks + 1), breaks + 1


def diff_coverage(run: Path, state: RunState, role: RunRole) -> DiffRead | None:
    """What the role's current attempt read of its diff, as `diff_judgment` gives it, or None where nothing counted
    it."""
    judgment = diff_judgment(run, state, role)
    return None if judgment is None else judgment[0]


def diff_judgment(run: Path, state: RunState, role: RunRole) -> tuple[DiffRead, list[list[int]]] | None:
    """What the role's current attempt read of its diff, as the reviewer guard's PostToolUse hook logged it, and the
    lines it still owes, or None where nothing counted it: a run no guard holds, a role whose run.json entry names no
    diff, or an attempt with no log, which `unguarded_roles` refuses.

    A logged read is credited for the lines it returned whole only when the line count it logged is the diff's as Read
    numbers it, at line feeds alone: a Read that numbered the diff otherwise, as a later Read that also broke lines
    elsewhere would, gives line numbers that are not the diff's, so it is credited nothing and the result says
    `mismatched`. With it come the lines the attempt still owes, each range first and last: the lines it left unread,
    save each one a Read of the same count started at and returned as neither decoding of it, which the guard logs
    unmatched and no further Read can return whole, so it is recorded unread but never asked for again. Only the current
    attempt's log counts; an earlier attempt's reads were another reviewer's. A log it cannot read, or a diff, raises
    OSError, and a log line of another shape, or an empty diff, PipelineError, never a read of nothing: prepare writes
    no diff without a file's `diff --git` line, so an empty one is a run file changed after it, with no line a reviewer
    could read."""
    if not guard_runs(state["runtime"], run_dispatch(state)) or "diff_file" not in role:
        return None
    log = attempt_log(run, state, role["id"])
    if not file_presence.is_present(log, other_is_absent=True):
        return None
    lines, numbered = _diff_line_counts(Path(role["diff_file"]))
    if not lines:
        raise PipelineError(f"{role['id']}'s DIFF_FILE {role['diff_file']} is empty")
    # Each entry is_diff_entry accepts is a dict holding three whole numbers in order, and each is_unmatched_entry
    # accepts two.
    entries = [entry for _, entry in _log_entries(log)]
    spans = [cast("dict[str, list[int]]", entry)["diff"] for entry in entries if is_diff_entry(entry)]
    unmatched = [cast("dict[str, list[int]]", entry)["unmatched"] for entry in entries if is_unmatched_entry(entry)]
    settled = {line for line, total in unmatched if total == numbered}
    credited = sorted((first, min(last, lines)) for first, last, total in spans if total == numbered and first <= lines)
    unread: list[list[int]] = []
    next_line = 1
    for first, last in credited:
        if first > next_line:
            unread.append([next_line, first - 1])
        next_line = max(next_line, last + 1)
    if next_line <= lines:
        unread.append([next_line, lines])
    coverage: DiffRead = {
        "lines": lines,
        "read": lines - sum(last - first + 1 for first, last in unread),
        "unread": unread,
    }
    if any(total != numbered for _, _, total in spans):
        coverage["mismatched"] = True
    return coverage, _owed(unread, settled)


def _owed(unread: list[list[int]], settled: set[int]) -> list[list[int]]:
    """The ranges of `unread` left once each line of `settled` is taken out of them."""
    owed: list[list[int]] = []
    for first, last in unread:
        cursor = first
        for line in sorted(line for line in settled if first <= line <= last):
            if line > cursor:
                owed.append([cursor, line - 1])
            cursor = line + 1
        if cursor <= last:
            owed.append([cursor, last])
    return owed


def judged_diff_roles(run: Path, state: RunState) -> list[RunRole]:
    """The roles whose reads of their diff are judged: each that reviews files, which a role that only gives
    dispositions does not, as the plan records it; an entrypoint run's one reviewer is always judged."""
    planned = {role["id"]: role for role in planned_roles(run, state)}
    return [
        role for role in state["roles"] if role["id"] not in planned or not planned[role["id"]]["dispositions_only"]
    ]


# Why the self-check and `check` hold a role that did not read all of its diff, naming the lines it did not read, before
# the remedy each adds: the self-check's, to run it again, and check's, to rerun the role.
UNREAD_DIFF = (
    "the reviewer has not read {lines} of its DIFF_FILE's {total} lines; read them, in pages with Read's offset and "
    "limit, before you conclude"
)


def owed_diff_reason(judgment: tuple[DiffRead, list[list[int]]] | None) -> str | None:
    """Why a role's reads of its diff hold its result, naming the lines it still owes, or None: none counted, none
    owed, as when every line left unread is one no further Read can return whole, or a Read that numbered the diff
    otherwise, which no further read can mend either. Those are recorded, never asked for again or retried."""
    if judgment is None:
        return None
    coverage, owed = judgment
    if not owed or coverage.get("mismatched"):
        return None
    return UNREAD_DIFF.format(lines=unread_lines(owed), total=coverage["lines"])


def owed_diff_roles(run: Path, state: RunState, roles: Sequence[str]) -> dict[str, str]:
    """Each of `roles` whose current attempt still owes lines of its diff, with the reason: what the self-check tells
    its reviewer, and so what wait-reviewers takes as a result still being worked on and check sets aside."""
    owed: dict[str, str] = {}
    for role in judged_diff_roles(run, state):
        if role["id"] in roles:
            reason = owed_diff_reason(diff_judgment(run, state, role))
            if reason is not None:
                owed[role["id"]] = reason
    return owed


def diff_reads(run: Path, state: RunState) -> dict[str, DiffRead | None]:
    """What each role's current attempt read of its diff, for its record, None where nothing counted it."""
    return {role["id"]: diff_coverage(run, state, role) for role in state["roles"]}


# What a refused role's reviewer does instead of the agent: work the review inline, where the seal holds it.
UNGUARDED_REMEDY = "prepare the review again with --inline"


def unguarded_roles(run: Path, state: RunState, roles: Sequence[str]) -> dict[str, str]:
    """Each of these roles that its guard should have claimed and never did, with the reason its result is refused.

    On Claude Code a role dispatched as a native subagent, whether started one by one or by a Workflow, runs as the
    code-review-reviewer agent, whose hook, or the plugin's, runs the guard; the guard's claim of an attempt creates
    that attempt's read log, which no step moves or removes but the one that removes the run. A role whose current
    attempt has no log ran with no hook, bound by its prompt alone. A retry is the next attempt, a fresh reviewer whose
    claim starts a log of its own, so a retry no guard claimed is refused whatever an earlier attempt left. An inline
    role, the Copilot CLI host, and a Codex subagent run no guard, so they are never held to a claim.
    """
    if not guard_runs(state["runtime"], run_dispatch(state)):
        return {}
    reason = UNGUARDED.format(remedy=UNGUARDED_REMEDY)
    return {role: reason for role in roles if not claimed(run, role, state["attempts"][role])}


# Why check and finalize refuse the result of a role its reviewer manifest holds to a source read when the attempt
# they judge read no file of the source snapshot, ending with the remedy, which review-prs's SKILL.md retries as any
# other reason.
UNREAD_SOURCE = (
    "the reviewer read no file of the source snapshot, and its reviewer manifest holds this role to a source read "
    "(reads_source): its instructions read files under SOURCE_ROOT before they conclude; rerun the role"
)
# Why they refuse the result of a role its reviewer manifest holds to reading each file it reviews (READS_EACH_FILE)
# when the attempt they judge did not read each of them, naming the first NAMED_UNREAD_FILES it did not read.
UNREAD_FILES = (
    "the reviewer did not read {files} under SOURCE_ROOT, and its reviewer manifest holds this role to reading each "
    "file it reviews (reads_source: files); rerun the role"
)
NAMED_UNREAD_FILES = 3


def unread_files_reason(paths: Sequence[str]) -> str:
    """The reason a role held to reading each file it reviews is refused, naming the first NAMED_UNREAD_FILES of the
    snapshot paths it did not read, each a JSON string as its prompt names it, then how many more there are."""
    named = ", ".join(quoted_path(path) for path in paths[:NAMED_UNREAD_FILES])
    more = len(paths) - NAMED_UNREAD_FILES
    return UNREAD_FILES.format(files=named + (f" and {more} more" if more > 0 else ""))


def planned_roles(run: Path, state: RunState, results: Mapping[str, Path] | None = None) -> list[dict[str, Any]]:
    """A specialist run's planned roles, as its plan names them; none for an entrypoint run, which plans none."""
    if state["kind"] == "entrypoint":
        return []
    roles: list[dict[str, Any]] = read_plan(run, results)["roles"]
    return roles


def unread_source_roles(
    run: Path, state: RunState, planned: Sequence[Mapping[str, Any]], roles: Sequence[str]
) -> dict[str, str]:
    """Each of `roles` that its reviewer manifest holds to a source read (`holds_source_read`) and whose current
    attempt read no file of the source snapshot, with the reason its result is refused; for a role held to reading
    each file it reviews (READS_EACH_FILE), each whose attempt did not read every one of its files the snapshot holds,
    where `snapshot_sources` says it holds it, with the reason naming those it did not read. Such a role none of whose
    files the snapshot holds is held as any other: to reading a file of the snapshot.

    Whether a role is held is the plan's record, which prepare decided once (`source_read_exempt`): an incremental
    re-review, whose roles review files already reviewed or a small change by the operator's choice of scope, exempts
    each role it gives no file the previous record left unreviewed, and finalize still counts each role's reads and
    the report's note names one that read none. A record absent or other than true holds the role.

    Only a run the reviewer guard holds is judged: nothing counts what an inline role, the Copilot CLI host, or a Codex
    subagent read, so their reads are unknown, as their records say. A role every one of whose files the
    configuration's `snapshot_exclude` leaves out of the snapshot is not held, since a trusted setting chose that its
    files' source is not there to read; a file left out for any other reason, such as its size or its kind, is left
    out for what the pull request changes, and the reads its profile names lie elsewhere in the snapshot, so it holds
    the role as a file the snapshot holds does, and so does a role that names no file. The attempt's reads are its own
    read log's entries, counted as `count_reads` counts them: a search, a path that names no file of the snapshot, and
    the snapshot's own manifest are no file read, and an earlier attempt's log is another file. A log only grows, so a
    read check judged is still there when finalize judges it again. With no log, or a folder in its place, the attempt
    read nothing, so it is refused. A log it cannot read raises OSError, and one holding JSON of another shape raises
    PipelineError, never a read of nothing."""
    if not guard_runs(state["runtime"], run_dispatch(state)):
        return {}
    held = [role for role in planned if role["id"] in roles and holds_source_read(role)]
    if not held:
        return {}
    source = run / "source"
    configured = configured_exclusions(source)
    refused: dict[str, str] = {}
    for role in held:
        identity = role["id"]
        if role["files"] and all(path in configured for path in role["files"]):
            continue
        log = attempt_log(run, state, identity)
        read = _read_log(log, source)[0] if file_presence.is_present(log, other_is_absent=True) else {}
        required = snapshot_sources(source, role["files"]) if role.get("reads_source") == READS_EACH_FILE else []
        # Keyed as `_read_log` keys a logged path, so a path is compared as the file system compares it.
        unread = [path for path in required if path_key(source.joinpath(path), textual=True) not in read]
        if unread:
            refused[identity] = unread_files_reason(unread)
        elif not read:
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
        # The attempt this hands out is taken, so check tells it from a retry it handed out that no session started.
        state.setdefault("taken", {})[following["id"]] = state["attempts"][following["id"]]
    atomic_write_json(run / RUN_FILE, state)
    return state["selector"], following


def check_run(run: Path, services: Services | None = None) -> dict[str, Any]:
    """Validate results. An invalid result is set aside so a fresh reviewer can rerun that role, once.

    An attempt is spent only once its reviewer is known to have ended, or is overdue, as `attempt_state` reads it: one
    no reviewer has started is handed out again with the same prompt, and one whose reviewer is still running is
    reported as running and left alone, as a Copilot CLI host still starting or running is. Setting the role aside
    raises its attempt count, which a late host finds and so never promotes its result.
    """
    run = resolved_path(run)
    state = load_run(run)
    if run_dispatch(state) == "inline":
        verify_seal(run, state)
    services = services or Services()
    if not _is_copilot_host_run(state):
        return _check_roles(run, state, services.clock())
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
        return _check_roles(run, state, services.clock())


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


# Why check hands a role's current attempt out again rather than spending it: no reviewer it can see has started it, as
# when its caller checked again before starting the RETRY it printed, or before a Workflow's reviewer made its first
# call. A caller that did start one waits for it; the guard refuses a second reviewer's claim of the same attempt.
NOT_STARTED = "no reviewer has started this attempt; start one if you have not started it"
# Why check sets aside a role whose result appeared after it looked for one: the reviewer may still be writing it.
APPEARED = "result file appeared while check ran, after it looked for one; rerun the role"

# What check and wait-reviewers know of a role's current attempt, as `attempt_state` reads it.
NOT_STARTED_STATE = "not-started"
RUNNING_STATE = "running"
ENDED_STATE = "ended"
UNTRACKED_STATE = "untracked"
OVERDUE_STATE = "overdue"


def handed_out(state: RunState, role: str) -> float | None:
    """When the role's current attempt was handed out: its own `offered` stamp, or, for a run whose stamp names an
    earlier attempt or that has none, as one prepared before stamps, the role's first hand-out, or None when neither
    is recorded."""
    offer = state.get("offered", {}).get(role)
    if offer is not None and offer["attempt"] == state["attempts"][role]:
        return offer["at"]
    return state.get("dispatched_at", {}).get(role)


def _started(run: Path, state: RunState, role: str) -> str:
    """Whether the role's current attempt has started, is running, or ended, from what its runtime leaves:

    - Claude Code's guarded subagents: no read log is an attempt no reviewer claimed; a log whose first entry is the
      stops mark is a reviewer whose Stop hook marks its end, running until that `ended` mark; a log missing or empty
      beside its `reservation_marker` is such a claim still being made where the run folder has no hard links,
      running; any other log is a claim made through an agent loaded before the Stop hook existed, untracked.
    - An inline run: the attempt next-role last handed out, `taken`, ended once check runs, since the session is the
      reviewer and works one role at a time; any other is not started.
    - The Copilot CLI host: a claim older than the attempt is a retry no dispatch started; the claim of this attempt
      ended, since check_run reports a host still starting or running before it gets here.
    - Any other run, as a Codex subagent's, which runs no guard: not started until check has handed the attempt out
      again once, `rehanded`, then untracked.

    A log it cannot read raises OSError, and one holding another entry, PipelineError, as counting it does."""
    attempt = state["attempts"][role]
    dispatch = run_dispatch(state)
    if dispatch == "inline":
        return ENDED_STATE if state.get("taken", {}).get(role) == attempt else NOT_STARTED_STATE
    if _is_copilot_host_run(state):
        claim = read_claim(run)
        return NOT_STARTED_STATE if claim is None or claim.get("generation", 0) < attempt else ENDED_STATE
    if guard_runs(state["runtime"], dispatch):
        log = read_log(run, role, attempt)
        reserving = file_presence.is_present(reservation_marker(log), other_is_absent=True)
        if not file_presence.is_present(log, other_is_absent=True):
            return RUNNING_STATE if reserving else NOT_STARTED_STATE
        entries = [entry for _, entry in _log_entries(log, replaced=reserving)]
        if not entries:
            return RUNNING_STATE if reserving else UNTRACKED_STATE
        if not is_stops_entry(entries[0]):
            return UNTRACKED_STATE
        return ENDED_STATE if any(is_ended_entry(entry) for entry in entries) else RUNNING_STATE
    return NOT_STARTED_STATE if state.get("rehanded", {}).get(role) != attempt else UNTRACKED_STATE


def attempt_state(run: Path, state: RunState, role: str, now: float) -> str:
    """The role's current attempt as check and wait-reviewers judge it: `not-started`, `running`, `ended`, or
    `untracked`, as `_started` reads them, or `overdue`, an attempt not started or still running REVIEWER_LIMIT_SECONDS
    after its hand-out, as `handed_out` gives it, which counts as ended, so nothing waits on a reviewer for good."""
    started = _started(run, state, role)
    since = handed_out(state, role)
    if started in {NOT_STARTED_STATE, RUNNING_STATE} and since is not None and now - since >= REVIEWER_LIMIT_SECONDS:
        return OVERDUE_STATE
    return started


def _elapsed(state: RunState, role: str, now: float) -> int:
    """Whole seconds since the role's current attempt was handed out, 0 where no hand-out is recorded or the clock
    stands behind it."""
    since = handed_out(state, role)
    return 0 if since is None else max(0, round(now - since))


def _judge_pending(
    run: Path, state: RunState, errors: dict[str, str], owed: Mapping[str, str], at_once: set[str], now: float
) -> tuple[list[str], dict[str, int]]:
    """Which roles check hands out again and which it holds, by the state of their current attempt, removing each
    from `errors`, or adding to it a role whose owed lines spend its attempt.

    A role `at_once` names is judged as it is: a result its guard never claimed, or one that appeared while check ran.
    A role with an error whose attempt has not started is handed out again, unless something stands where its result
    goes, a result written with no reviewer seen to start it, which is judged. A role with an error, or a result that
    owes lines of its diff, whose reviewer is still running is held. Once its reviewer ended, is untracked, or is
    overdue, an error spends the attempt, and so do owed lines while attempts remain; on the last attempt owed lines
    are accepted, and finalize records them."""
    rehanded: list[str] = []
    held: dict[str, int] = {}
    for role in state["roles"]:
        identity = role["id"]
        if identity in at_once or (identity not in errors and identity not in owed):
            continue
        progress = attempt_state(run, state, identity, now)
        if progress == NOT_STARTED_STATE and not file_presence.is_occupied(Path(role["result_file"])):
            rehanded.append(identity)
            errors[identity] = NOT_STARTED
        elif progress == RUNNING_STATE:
            held[identity] = _elapsed(state, identity, now)
            errors.pop(identity, None)
        elif identity not in errors and state["attempts"][identity] < MAX_RETRIES:
            errors[identity] = f"{owed[identity]}; rerun the role"
    return rehanded, held


def _check_roles(run: Path, state: RunState, now: float) -> dict[str, Any]:
    # Before any result counts: the reviewer files they follow, named as such, then every other file prepare wrote, the
    # prompts and inputs the reviewers read among them.
    verify_reviewer(state)
    verify_prepared(run, state)
    results = take_results(state)
    errors = role_errors(run, state, results, step="check")
    at_once: set[str] = set()
    if run_dispatch(state) != "inline":
        # A result that appeared after take_results found none was judged as its reviewer may still write it, with no
        # copy for finalize to read, so its role is set aside like any other result check cannot accept.
        for role in state["roles"]:
            if role["id"] not in errors and role["id"] not in state.get("accepted", {}):
                errors[role["id"]] = APPEARED
                at_once.add(role["id"])
    # A refusal for what the guard shows is judged at once: no later event supplies a claim, and a reviewer whose result
    # passes its self-check is done reading.
    guarded = guard_errors(run, state, results, errors)
    errors.update(guarded)
    at_once.update(guarded)
    owed = owed_diff_roles(run, state, [role["id"] for role in state["roles"] if role["id"] not in errors])
    rehanded, held = _judge_pending(run, state, errors, owed, at_once, now)
    retry: list[RunRole] = []
    failed: dict[str, str] = {}
    # A role handed out again or held is neither renamed nor counted: check's copy of its result, the digest of that
    # copy, and its seal's digest go, so its next check judges what its reviewer has written by then.
    for role in state["roles"]:
        if role["id"] in held or role["id"] in rehanded:
            accepted_result(role).unlink(missing_ok=True)
            state.get("accepted", {}).pop(role["id"], None)
        if role["id"] in rehanded:
            retry.append(role)
            if not guard_runs(state["runtime"], run_dispatch(state)) and run_dispatch(state) == "subagents":
                state.setdefault("rehanded", {})[role["id"]] = state["attempts"][role["id"]]
    seal = state.get("seal")  # an inline run's
    if seal is not None:
        for role in state["roles"]:
            if role["id"] in errors or role["id"] in held:
                seal["results"].pop(role["id"], None)  # set aside or handed out again, so next-role hands it out
            else:
                seal["results"].setdefault(role["id"], _sha256(Path(role["result_file"])))
    # Each role set aside, with its result and check's copy of it as they were, its next attempt, and whether it is
    # retried: every retry's files are taken before any result is removed or renamed, so a retry's result file it
    # cannot clear stops check with every result where the next check reads it. No read log is touched: the retry's
    # claim starts the next attempt's own.
    aside = [
        (role, Path(role["result_file"]), accepted_result(role), state["attempts"][role["id"]] + 1)
        for role in state["roles"]
        if role["id"] in errors and role["id"] not in rehanded
    ]
    retried = {role["id"]: attempt <= MAX_RETRIES and _own_retry(state, role, attempt) for role, _, _, attempt in aside}
    for role, result, copy, attempt in aside:
        identity = role["id"]
        copy.unlink(missing_ok=True)
        state.get("accepted", {}).pop(identity, None)
        if file_presence.is_occupied(result):  # a result it cannot stat raises, never stays to pass as the retry's
            result.replace(beside_result(result, f"rejected-{attempt}"))
        if attempt > MAX_RETRIES:
            failed[identity] = errors[identity]
        elif not retried[identity]:
            failed[identity] = f"{errors[identity]}; {NO_RETRY_FILES}"
        else:
            state["attempts"][identity] = attempt
            # The retry is timed from its own hand-out, so it is never overdue on the attempt it replaces.
            state.setdefault("offered", {})[identity] = {"attempt": attempt, "at": now}
            retry.append(role)
    atomic_write_json(run / RUN_FILE, state)
    order = [role["id"] for role in state["roles"]]
    return {
        "selector": state["selector"],
        "errors": errors,
        "retry": sorted(retry, key=lambda role: order.index(role["id"])),
        "failed": failed,
        "running": held,
        "runtime": state["runtime"],
    }


# What the self-check of an attempt `check` has moved past answers, on a run whose retries have prompts of their own:
# the reviewer that runs it was set aside, so it is told to stop, and no path, since its retry's result is not its own.
SET_ASIDE_SELF_CHECK = "check set this role aside and handed it to a fresh reviewer; stop, and write nothing more"


def validate_result(run: Path, role: str, attempt: int = 0) -> str | None:
    """Why check would reject this role's result for what it holds, or else the lines of its diff the role still owes,
    or None. Check sets a result that left lines aside while the role has attempts left, and accepts it on the last
    one, recording what it left unread; the self-check names the lines owed on every attempt, so a reviewer may still
    read them, and wait-reviewers reports the role running while it does, as it reports a role whose result is
    invalid. It only reads: no rename, no retry counted. It leaves the guard's claim to check: a reviewer is never told
    how to show one.

    `attempt` is the one the self-check's prompt was written for, 0 for a first attempt's. An attempt the run has moved
    past is answered `SET_ASIDE_SELF_CHECK` where each retry has a prompt of its own, as subagents review it; an inline
    role, whose retry keeps its first prompt, is judged at its current attempt. One the run has not reached raises."""
    run = resolved_path(run)
    state = load_run(run)
    if role not in {entry["id"] for entry in state["roles"]}:
        raise PipelineError(f"{role} is not a reviewer role of {run}")
    current = state["attempts"][role]
    if attempt > current:
        raise PipelineError(f"{role} has no attempt {attempt} yet; its current attempt is {current}")
    if attempt < current and run_dispatch(state) == "subagents":
        return SET_ASIDE_SELF_CHECK
    error = role_errors(run, state, step="validate-result").get(role)
    if error is not None:
        return error
    # Only the diff's lines owed, never the claim, which the self-check leaves to check: a reviewer whose attempt has
    # no log has nothing counted, so it is told nothing here.
    reason = owed_diff_roles(run, state, [role]).get(role)
    return None if reason is None else f"{role}: {reason}, then run this check again"


# The exact task each reviewer receives, on the native-subagent path and in a Workflow alike.
REVIEWER_TASK = "Read {prompt} and follow it exactly. It is your complete task."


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
    # Every configuration is read before any run is marked, so one that cannot be read leaves every run as it was, and
    # so is the plugin manifest: the subagent type that runs each role is the agent deployed from agents/ with
    # ejryan89-code-review-core, or namespaced by the plugin these scripts run from, whose hook, or the plugin's, runs
    # review_guard.py.
    efforts = [load_config(Path(state["config_path"])).get("reviewer_effort") for _, state in states]
    reviewer_agent = reviewer_agent_type(plugin_name())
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
        runs=",\n".join(entries), reviewer_agent=reviewer_agent, task_parts=json_writer.dumps([before, after, os.sep])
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
    """Each role's state, `ready`, `running`, or `overdue`, and its whole seconds since its current attempt was handed
    out.

    It only reads, as validate-result does, and judges a role as validate-result does. An invalid result may be one
    its reviewer is still fixing, so it counts as running and is left alone, and so does a valid one whose reviewer
    the self-check still sends to read lines of its diff, on every attempt, the last included, which check accepts
    whatever it left: a role reported ready while its reviewer still read would be set aside, or finalized, under it.
    So does a role whose attempt no reviewer has started, as one queued behind a Workflow's concurrency limit, so check
    never hands it out early. A role whose reviewer has ended, as `attempt_state` reads it, is ready whatever its result
    holds: nothing more will be written for check to wait on. A role whose attempt is not tracked, as one an agent
    loaded before the Stop hook claimed, counts as running until it is overdue, and a role not started or still running
    is overdue REVIEWER_LIMIT_SECONDS after its attempt's hand-out. Check stays the only step that sets a result aside
    and counts a retry, and the only one that holds a role to its guard's claim and to its manifest's source read, so a
    valid result the guard never claimed, or one whose reviewer read no source file it was held to, is ready for check
    to refuse.
    """
    errors = role_errors(run, state, step="wait")
    errors.update(owed_diff_roles(run, state, [role["id"] for role in state["roles"] if role["id"] not in errors]))
    progress = {}
    for role in state["roles"]:
        identity = role["id"]
        elapsed = _elapsed(state, identity, now)
        phase = None if identity not in errors else attempt_state(run, state, identity, now)
        if phase is None or phase == ENDED_STATE:
            status = "ready"
        elif phase == OVERDUE_STATE or (phase == UNTRACKED_STATE and elapsed >= REVIEWER_LIMIT_SECONDS):
            status = "overdue"
        else:
            status = "running"
        progress[identity] = (status, elapsed)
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
