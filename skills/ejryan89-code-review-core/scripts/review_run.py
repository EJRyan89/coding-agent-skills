"""A prepared review run: its errors, its external services, run.json, its dispatch, and its seal."""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
import stat
import sys
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, NotRequired, TypedDict, cast, get_origin, get_type_hints

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import file_presence
import json_writer
from executable_locator import PYTHON
from flat_text import flat_text, reason_line
from git_client import Runner, subprocess_runner
from github_client import UNKNOWN_OUTCOME, GitHubError
from link_probe import is_plain_file
from path_containment import resolved_path, within
from path_keys import path_key, path_order
from process_identity import ProcessStatus, process_status
from review_archive import ArchiveError
from review_canary import FixtureError
from review_config import ConfigurationError, read_source_root
from review_flags import FlagError
from review_github import GitHubClient
from review_guard import quoted_value_refusal, run_version_refusal, unquotable_command_path
from review_hosts import Runner as CopilotRunner
from review_hosts import subprocess_runner as copilot_subprocess_runner
from review_io import PersistenceError, atomic_write_json, read_json
from review_operation import ReviewOperationError
from review_process import start_detached
from review_records import ADAPTER_SOURCES, RE_REVIEW_SCOPES, SCOPE_FIELDS, RecordError, Scope
from review_runtime import (
    SUBAGENT_SETTINGS,
    RuntimeContractError,
    github_tarball_fetcher,
    resolve_runtime,
)
from review_specialists import SpecialistError
from review_state import StateError, utc_today
from review_vocabularies import DISPATCH_MODES, RUNTIMES, DispatchMode
from typed_fields import FieldError, FieldReader, describe

# The pipeline's command line, which a role's prompt names and the Copilot CLI host is started as.
PIPELINE_SCRIPT = Path(__file__).resolve().parent / "review_pipeline.py"


RUN_FILE = "run.json"


# A fixture's throwaway repository, moved into its run, which a lazy snapshot's reviewers fetch from.
SOURCE_REPOSITORY = "repository"


# Written in a run once finalize records it, so a run folder that survives its removal is not reported unfinalized.
RECORDED_FILE = "recorded.json"


MAX_RETRIES = 1


# A reviewer runs this on its own result before replying; check stays authoritative. Python is named as
# review-prs's rendered grant names it, by the platform's command.
SELF_CHECK_COMMAND = PYTHON + ' -B "{script}" validate-result --run "{run}" --role "{role}"'
# What a retry's self-check adds, naming the attempt its prompt was written for; a first attempt's names none, which
# means attempt 0, so the reviewer `check` sets aside is told to stop rather than about its retry's result.
SELF_CHECK_ATTEMPT = " --attempt {attempt}"


# The presence reads and removals here that read a path they cannot stat, list, or remove as nothing there,
# each with why that is the answer it should give.
PRESENCE_ALLOWED = {
    "remove_run": "making the source repository's read-only files writable is a best effort before the removal, and "
    "its caller passes ignore_errors only for a run it made and is removing because preparing it failed, before "
    "raising that failure, which an error of the removal must not replace",
}


def remove_run(run: Path, *, ignore_errors: bool = False) -> None:
    """Remove a run folder, its fixture repository included, whose object files git leaves read-only, which Windows
    will not delete until they are writable again."""
    with contextlib.suppress(OSError):
        for path in file_presence.matching(run / SOURCE_REPOSITORY, "**/*"):
            if is_plain_file(path):
                path.chmod(stat.S_IREAD | stat.S_IWRITE)
    shutil.rmtree(run, ignore_errors=ignore_errors)


def command_script(name: str) -> str:
    """The path a role's prompt gives for this folder's script `name`, spelled as this process was started.

    `review-prs` grants its pipeline commands as text, `${CLAUDE_SKILL_DIR}/../ejryan89-code-review-core/scripts/` with
    the skill's directory filled in, and an inline role runs its prompt's commands in that same session, so a command
    spelled as the session started `prepare` matches the grant where the resolved path, with no `..`, never does.
    The reviewer guard resolves either spelling to the same script. A start the prompt cannot reuse falls back to the
    resolved path: a relative path, a path to another file, or one holding a character a quoted command cannot, as the
    reviewer guard's `quoted_value_refusal` judges it."""
    pipeline = PIPELINE_SCRIPT
    resolved = str(pipeline.parent / name)
    started = sys.argv[0] if sys.argv else ""
    if not started.endswith(pipeline.name) or not Path(started).is_absolute() or quoted_value_refusal(started):
        return resolved
    if path_key(started, resolve=True) != path_key(pipeline, resolve=True):
        return resolved
    return started.removesuffix(pipeline.name) + name


def self_check_command(run: Path, role: str, attempt: int = 0) -> str:
    """The self-check the prompt of a role's `attempt` names: a retry's names its attempt, a first attempt's none. A
    run or script path its double quotes cannot keep, as the reviewer guard's `unquotable_command_path` judges it,
    raises PipelineError naming it and the remedy, so prepare refuses the run before any reviewer starts."""
    script = command_script("review_pipeline.py")
    for which, path in (("run", run), ("script", script)):
        refusal = unquotable_command_path(which, path)
        if refusal is not None:
            raise PipelineError(refusal)
    command = SELF_CHECK_COMMAND.format(script=script, run=run, role=role)
    return command + SELF_CHECK_ATTEMPT.format(attempt=attempt) if attempt else command


class RoleAttempt(TypedDict):
    """The prompt a retry of a role is handed and the result file that prompt names, which no earlier attempt's
    prompt names."""

    prompt_file: str
    result_file: str


class RunRole(TypedDict):
    """One reviewer role of a run: the prompt of its current attempt, where that attempt's result goes, and, for a
    specialist, the model and effort it starts on, either of which prepare may set to None, and, for one withheld a
    pull-request text, every path the reviewer guard lets it read. A role also names the prompt and result file of
    each retry, which check makes the role's own when it sets aside a role a subagent reviews, so a reviewer it set
    aside that still writes its result never writes the file the retry's check judges. A run prepared before retries
    had files of their own names none."""

    id: str
    prompt_file: str
    result_file: str
    model: NotRequired[str | None]
    effort: NotRequired[str | None]
    reads: NotRequired[list[str]]
    retries: NotRequired[list[RoleAttempt]]
    # The role's diff, its DIFF_FILE, whose reads the reviewer guard's PostToolUse hook counts; every role of a review
    # run prepare writes names one.
    diff_file: NotRequired[str]


class ReadCount(TypedDict):
    """The distinct snapshot files a role's attempts read, each attempt's counted apart and summed, their bytes, and
    how many times the guard allowed it a search of the snapshot."""

    files: int
    bytes: int
    searches: int


class Seal(TypedDict):
    """An inline run's sealed files by path relative to the run, and each result next-role sealed by its role."""

    files: dict[str, str]
    results: dict[str, str]


class Offer(TypedDict):
    """When a role's attempt was handed out: the attempt, and the clock's time then. A retry is timed from its own
    hand-out, so it is never overdue on an earlier attempt's clock."""

    attempt: int
    at: float


class RunState(TypedDict):
    """A prepared run's run.json, as prepare writes it and every later step reads and updates it.

    A run prepared before a field was recorded lacks it: its dispatch, the roles' dispatch times, the snapshot, its
    repository and stamp, the read counts, the archive base, which finalize then refuses to record without, the
    changed documents, and an inline run's seal. The reviewer adapter and a fixture canary's paths are read field by
    field, though typed as the mappings the steps that use them take; the patches, the archive base, and the snapshot
    stay open mappings, which those steps read.
    """

    schema_version: int
    selector: str
    mode: str
    canary: bool
    fixture: dict[str, Any] | None
    config_path: str
    host: str | None
    runtime: str
    dispatch: NotRequired[DispatchMode]
    kind: str
    request_path: str
    reviewer_root: str | None
    result_path: str
    adapter: dict[str, Any]
    roles: list[RunRole]
    attempts: dict[str, int]
    dispatched_at: NotRequired[dict[str, float]]
    # When each role's current attempt was handed out, which the reviewer limit runs from: prepare and workflow stamp
    # the first attempt, and check each retry it hands out.
    offered: NotRequired[dict[str, Offer]]
    # An inline run's attempt next-role last handed out for each role, so check tells an attempt its session took from
    # one it has not yet started.
    taken: NotRequired[dict[str, int]]
    # A Codex run's attempt check handed out again for each role, finding no result and no reviewer it could see start:
    # it is handed out again once, and spent at the next check that finds no result.
    rehanded: NotRequired[dict[str, int]]
    snapshot: NotRequired[dict[str, Any]]
    source_repository: NotRequired[str | None]
    snapshot_stamp: NotRequired[str | None]
    notes: list[str]
    patches: dict[str, dict[str, Any]]
    scope: Scope | None
    uncovered_files: list[str]
    # An entrypoint run's changed documents, which no document reviewer is given.
    documents_without_reviewer: NotRequired[list[str]]
    archive_base: NotRequired[dict[str, Any]]
    documents: NotRequired[dict[str, list[str]]]
    # Each file only some roles are given, such as the closing issues, with the roles given it.
    restricted: NotRequired[dict[str, list[str]]]
    seal: NotRequired[Seal]
    # A run no seal holds: the SHA-256 of each file prepare wrote, each prompt and every input it names, by path
    # relative to the run, which check, finalize, and the Copilot CLI host's start hold every such file to.
    prepared: NotRequired[dict[str, str]]
    # The SHA-256 of each copy check made of a role's result and accepted, which finalize verifies.
    accepted: NotRequired[dict[str, str]]
    # Each language guidance the prompts embed, by its reference, with the file it was read from, which every later
    # step holds to the hash `adapter.source_hashes` records for that reference.
    language_guidance: NotRequired[dict[str, str]]


def _fields(shape: type) -> tuple[frozenset[str], frozenset[str]]:
    """A TypedDict's required and optional fields, read from its annotations, which this module's postponed
    evaluation leaves as text its `__optional_keys__` does not see."""
    hints = get_type_hints(shape, include_extras=True)
    optional = frozenset(name for name, hint in hints.items() if get_origin(hint) is NotRequired)
    return frozenset(hints) - optional, optional


RUN_FIELDS, RUN_OPTIONAL_FIELDS = _fields(RunState)
ROLE_FIELDS, ROLE_OPTIONAL_FIELDS = _fields(RunRole)
# The reviewer adapter the record will name. A run prepared before its source, commit, and hashes were recorded lacks
# them, and the record then takes no source, no commit, and no hashes.
ADAPTER_FIELDS = frozenset({"name", "scope"})
ADAPTER_OPTIONAL_FIELDS = frozenset({"source", "source_root", "source_commit", "source_hashes"})
# A fixture canary's directory, the prior record it was given, and the run's copy of that record, which a run
# prepared before the copy was kept lacks.
FIXTURE_FIELDS = frozenset({"directory", "prior"})
FIXTURE_OPTIONAL_FIELDS = frozenset({"prior_record"})


class PipelineError(ValueError):
    pass


class PipelineFieldError(FieldError, PipelineError):
    """A run or batch file field of the wrong kind."""


READ = FieldReader(PipelineFieldError)


EXPECTED_ERRORS = (
    PipelineError,
    json_writer.JsonWriteRefused,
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
    UnicodeError,  # a decoding fault the boundary did not absorb still ends as FAILED, never a traceback
)


# The notes github_client's GitHubClient adds after gh's stderr, as `_gave_up` and `_unknown_outcome` write them,
# either or both, in that order; test_review_run reads them from the client itself, so a change to them fails it.
CLIENT_NOTES = re.compile(
    r"(?: \((?:gave up after \d+ retries|the outcome of this [^()]+ request is unknown: "
    + re.escape(UNKNOWN_OUTCOME)
    + r")\))+\Z"
)


def failure_reason(error: BaseException | None) -> str:
    """An expected error's message as the reason a FAILED line gives, any but a GitHubError's as it is. A GitHubError
    carries gh's stderr whole, followed by the notes the GitHub client adds, CLIENT_NOTES, which say what to do next,
    such as checking before a change is sent again: what precedes them goes through `reason_line`, and they follow it
    whole."""
    if not isinstance(error, GitHubError):
        return str(error)
    message = str(error)
    notes = CLIENT_NOTES.search(message)
    if notes is None:
        return reason_line(message)
    return f"{reason_line(message[: notes.start()])} {flat_text(notes.group().strip())}"


@dataclass
class Services:
    """External effects, replaceable in tests."""

    github: GitHubClient = field(default_factory=GitHubClient)
    git: Runner = subprocess_runner
    fetch_tarball: Callable[[str, str, Path], None] = github_tarball_fetcher
    resolve_runtime: Callable[[str, str | None], str] = resolve_runtime
    today: Callable[[], date] = utc_today
    # The detached Copilot CLI host: how it starts, how its process is probed, and the clock wait and check use.
    launch: Callable[[Sequence[str], Path, Path], int] = start_detached
    probe: Callable[[int], ProcessStatus] = process_status
    clock: Callable[[], float] = time.time
    sleep: Callable[[float], None] = time.sleep
    # The clock prepare times its phases with: fetching the head, materializing the snapshot, and writing prompts.
    timer: Callable[[], float] = time.monotonic
    copilot_runner: CopilotRunner = copilot_subprocess_runner
    copilot_executable: str | None = None
    # The environment the session runs in, which says whether Pi started it (review_config.refuse_pi).
    environ: Mapping[str, str] = field(default_factory=lambda: os.environ)


def _inside(path: Path, root: Path) -> bool:
    try:
        return within(resolved_path(path), resolved_path(root))
    except OSError:
        return False


def apply_default_model(roles: list[RunRole], configured: str | None) -> None:
    """Give each role whose specialist names no model the configuration's `reviewer_model`. A specialist's `inherit`
    asks for the session's model, so it keeps the default from reaching it, and the configuration's own `inherit`
    is the session's model too: neither is recorded. An entrypoint role records a model only when it has one."""
    for role in roles:
        model = role.get("model") or configured
        model = None if model == "inherit" else model
        if model is not None or "model" in role:
            role["model"] = model


def _write_run(run: Path, state: RunState, *, default_effort: str | None = None) -> None:
    """Write a prepared run's run.json. A run that cannot start a role on the model it asks for first notes that model
    in place of its `MODEL` line, so the role runs on the session's model; a run whose reviewers start at an effort
    they are given records each role's, its specialist's else `default_effort`, the configuration's `reviewer_effort`
    that prepare read; an inline run then seals every file prepare wrote, and any other run records the hash of each,
    which `verify_prepared` holds it to."""
    reason = _unapplied_model_reason(state["runtime"], state["dispatch"])
    if reason is not None:
        for role in state["roles"]:
            if role.get("model"):
                state["notes"].append(f"{role['id']} asks for model {role['model']}; {reason}")
                role["model"] = None
    if _starts_at_given_effort(state["runtime"], state["dispatch"]):
        for role in state["roles"]:
            role["effort"] = role.get("effort") or default_effort
    if state["dispatch"] == "inline":
        state["seal"] = {"files": sealed_files(run, state), "results": {}}
    else:
        state["prepared"] = sealed_files(run, state)
    atomic_write_json(run / RUN_FILE, state)


def _unapplied_model_reason(runtime: str, dispatch: DispatchMode) -> str | None:
    """Why no role of a run dispatched this way on this runtime starts on a model alias, or None when every role can."""
    if dispatch == "inline":
        # The orchestrating session works every role on its own model; no subagent can be started on another.
        return "an inline review works every role on this session's model"
    if "model" not in SUBAGENT_SETTINGS[runtime]:
        return f"{runtime} starts every reviewer on this session's model"
    return None


def started_efforts(state: RunState) -> dict[str, str]:
    """The reasoning effort each role of a run was started at, by role: none for a role started at the session's or
    its agent's own, and none for any role of a run whose reviewers start at no effort the pipeline gives them."""
    if not _starts_at_given_effort(state["runtime"], run_dispatch(state)):
        return {}
    return {role["id"]: effort for role in state["roles"] if (effort := role.get("effort"))}


def _starts_at_given_effort(runtime: str, dispatch: DispatchMode) -> bool:
    """Whether a run's reviewers start at a reasoning effort the pipeline gives them: a native subagent of a runtime
    whose SUBAGENT_SETTINGS hold it, from its `EFFORT` line, or the Copilot CLI host, from its command. The Workflow
    tool reads the configured effort when its script is written, and an inline role works at the session's."""
    return dispatch == "copilot-host" or (dispatch == "subagents" and "effort" in SUBAGENT_SETTINGS[runtime])


def load_run(run: Path) -> RunState:
    """A prepared run's state, read field by field once its schema version is one this pipeline prepares: a field
    missing, unknown, or of the wrong kind or shape fails with a PipelineFieldError naming the first such field.

    A run prepared before an optional field was recorded loads without it, as each step that reads the field expects.
    Its read of run.json is marked `replaced`, since dispatch and the host replace the file while other steps load it.
    """
    state = READ.json_object(read_json(run / RUN_FILE, replaced=True), "run")
    refusal = run_version_refusal(run, READ.integer(state.get("schema_version"), "run.schema_version"))
    if refusal is not None:
        raise PipelineError(refusal)
    return _read_run(READ.json_object(state, "run", required=RUN_FIELDS, optional=RUN_OPTIONAL_FIELDS))


def _read_run(state: dict[str, Any]) -> RunState:
    roles = READ.array(state["roles"], "run.roles", _read_role)
    identities: set[str] = set()
    for index, role in enumerate(roles):
        if role["id"] in identities:
            raise READ.fail(f"run.roles[{index}].id", "a role id no earlier role has", describe(role["id"]))
        identities.add(role["id"])
    read: RunState = {
        "schema_version": state["schema_version"],
        "selector": READ.string(state["selector"], "run.selector", single_line=True),
        "mode": READ.one_of(state["mode"], "run.mode", ("initial", "re-review")),
        "canary": READ.boolean(state["canary"], "run.canary"),
        "fixture": READ.optional(_read_fixture, state["fixture"], "run.fixture"),
        "config_path": READ.string(state["config_path"], "run.config_path"),
        "host": READ.optional(READ.string, state["host"], "run.host"),
        "runtime": READ.one_of(state["runtime"], "run.runtime", RUNTIMES),
        "kind": READ.one_of(state["kind"], "run.kind", ("entrypoint", "generic", "specialists")),
        "request_path": READ.string(state["request_path"], "run.request_path"),
        "reviewer_root": READ.optional(READ.string, state["reviewer_root"], "run.reviewer_root"),
        "result_path": READ.string(state["result_path"], "run.result_path"),
        "adapter": _read_adapter(state["adapter"], "run.adapter"),
        "roles": roles,
        "attempts": _by_role(state["attempts"], "run.attempts", identities, _attempt_count, every=True),
        "notes": READ.array(state["notes"], "run.notes", READ.string),
        "patches": _object_of(state["patches"], "run.patches", READ.json_object),
        "scope": READ.optional(_read_scope, state["scope"], "run.scope"),
        "uncovered_files": READ.array(state["uncovered_files"], "run.uncovered_files", READ.repository_path),
    }
    _read_optional(state, read, identities)
    return read


def _read_optional(state: dict[str, Any], read: RunState, identities: set[str]) -> None:
    """Add to `read` each field a run prepared before it was recorded may lack, read as its kind when it is there."""
    if "dispatch" in state:
        read["dispatch"] = READ.one_of(state["dispatch"], "run.dispatch", DISPATCH_MODES)
    _read_hand_outs(state, read, identities)
    if "snapshot" in state:
        read["snapshot"] = READ.json_object(state["snapshot"], "run.snapshot")
    if "source_repository" in state:
        read["source_repository"] = READ.optional(READ.string, state["source_repository"], "run.source_repository")
    if "snapshot_stamp" in state:
        read["snapshot_stamp"] = READ.optional(READ.string, state["snapshot_stamp"], "run.snapshot_stamp")
    if "archive_base" in state:
        read["archive_base"] = READ.json_object(state["archive_base"], "run.archive_base")
    if "documents" in state:
        read["documents"] = _object_of(state["documents"], "run.documents", _document_places)
    if "documents_without_reviewer" in state:
        read["documents_without_reviewer"] = READ.array(
            state["documents_without_reviewer"], "run.documents_without_reviewer", READ.repository_path
        )
    if "restricted" in state:
        read["restricted"] = _object_of(
            state["restricted"], "run.restricted", lambda value, path: READ.array(value, path, READ.string)
        )
    if "seal" in state:
        read["seal"] = _read_seal(state["seal"], "run.seal", identities)
    if "prepared" in state:
        read["prepared"] = _object_of(state["prepared"], "run.prepared", _sha256_digest)
    if "accepted" in state:
        read["accepted"] = _by_role(state["accepted"], "run.accepted", identities, _sha256_digest)
    if "language_guidance" in state:
        read["language_guidance"] = _object_of(
            state["language_guidance"], "run.language_guidance", lambda value, path: READ.string(value, path)
        )


def _read_hand_outs(state: dict[str, Any], read: RunState, identities: set[str]) -> None:
    """Add to `read` the record of each role's hand-outs, when and at which attempt it was handed out and which
    attempts a step saw start, each of which a run prepared before it was recorded may lack."""
    if "dispatched_at" in state:
        read["dispatched_at"] = _by_role(state["dispatched_at"], "run.dispatched_at", identities, READ.number)
    if "offered" in state:
        read["offered"] = _by_role(state["offered"], "run.offered", identities, _read_offer)
    if "taken" in state:
        read["taken"] = _by_role(state["taken"], "run.taken", identities, _attempt_count)
    if "rehanded" in state:
        read["rehanded"] = _by_role(state["rehanded"], "run.rehanded", identities, _attempt_count)


def _read_adapter(value: object, path: str) -> dict[str, Any]:
    adapter = READ.json_object(value, path, required=ADAPTER_FIELDS, optional=ADAPTER_OPTIONAL_FIELDS)
    read: dict[str, Any] = {
        "name": READ.string(adapter["name"], f"{path}.name"),
        "scope": READ.one_of(adapter["scope"], f"{path}.scope", ("generic", "repository")),
    }
    if "source" in adapter:
        read["source"] = READ.one_of(adapter["source"], f"{path}.source", tuple(ADAPTER_SOURCES))
    if "source_root" in adapter:
        read["source_root"] = read_source_root(READ, adapter["source_root"], f"{path}.source_root")
    if "source_commit" in adapter:
        read["source_commit"] = READ.optional(
            READ.hex_digest, adapter["source_commit"], f"{path}.source_commit", 40, 64
        )
    if "source_hashes" in adapter:
        read["source_hashes"] = _object_of(adapter["source_hashes"], f"{path}.source_hashes", _sha256_digest)
    return read


def _read_fixture(value: object, path: str) -> dict[str, Any]:
    fixture = READ.json_object(value, path, required=FIXTURE_FIELDS, optional=FIXTURE_OPTIONAL_FIELDS)
    read: dict[str, Any] = {
        "directory": READ.string(fixture["directory"], f"{path}.directory"),
        "prior": READ.optional(READ.string, fixture["prior"], f"{path}.prior"),
    }
    if "prior_record" in fixture:
        read["prior_record"] = READ.optional(READ.string, fixture["prior_record"], f"{path}.prior_record")
    return read


def _read_role(value: object, path: str) -> RunRole:
    entry = READ.json_object(value, path, required=ROLE_FIELDS, optional=ROLE_OPTIONAL_FIELDS)
    role: RunRole = {
        "id": READ.string(entry["id"], f"{path}.id", single_line=True, trimmed=True),
        "prompt_file": READ.string(entry["prompt_file"], f"{path}.prompt_file"),
        "result_file": READ.string(entry["result_file"], f"{path}.result_file"),
    }
    if "model" in entry:
        role["model"] = READ.optional(READ.string, entry["model"], f"{path}.model")
    if "effort" in entry:
        role["effort"] = READ.optional(READ.string, entry["effort"], f"{path}.effort")
    if "reads" in entry:
        role["reads"] = READ.array(entry["reads"], f"{path}.reads", READ.string, nonempty=True)
    if "retries" in entry:
        role["retries"] = READ.array(entry["retries"], f"{path}.retries", _read_attempt)
    if "diff_file" in entry:
        role["diff_file"] = READ.string(entry["diff_file"], f"{path}.diff_file")
    return role


ATTEMPT_FIELDS, _ = _fields(RoleAttempt)
OFFER_FIELDS = _fields(Offer)[0]


def _read_attempt(value: object, path: str) -> RoleAttempt:
    entry = READ.json_object(value, path, required=ATTEMPT_FIELDS)
    return {
        "prompt_file": READ.string(entry["prompt_file"], f"{path}.prompt_file"),
        "result_file": READ.string(entry["result_file"], f"{path}.result_file"),
    }


def _object_of[T](value: object, path: str, read: Callable[[object, str], T]) -> dict[str, T]:
    """An object whose every value `read` reads at `path.<key>`."""
    return {key: read(entry, f"{path}.{key}") for key, entry in READ.json_object(value, path).items()}


def _by_role[T](
    value: object, path: str, roles: Collection[str], read: Callable[[object, str], T], *, every: bool = False
) -> dict[str, T]:
    """An object keyed by the run's roles, every one of them when `every`, whose every value `read` reads."""
    return _object_of(READ.json_object(value, path, required=roles if every else (), optional=roles), path, read)


def _attempt_count(value: object, path: str) -> int:
    """A count of a role's attempts: a whole number, never negative."""
    return READ.integer(value, path, minimum=0)


def _read_offer(value: object, path: str) -> Offer:
    """A role's hand-out: the attempt handed out and the clock's time then."""
    offer = READ.json_object(value, path, required=OFFER_FIELDS)
    return {
        "attempt": _attempt_count(offer["attempt"], f"{path}.attempt"),
        "at": READ.number(offer["at"], f"{path}.at"),
    }


def _document_places(value: object, path: str) -> list[str]:
    """A changed document's place of each line, blank for a line that has none."""
    return READ.array(value, path, lambda place, at: READ.string(place, at, empty=True))


def _sha256_digest(value: object, path: str) -> str:
    return READ.hex_digest(value, path, 64)


def _read_seal(value: object, path: str, roles: Collection[str]) -> Seal:
    seal = READ.json_object(value, path, required=("files", "results"))
    return {
        "files": _object_of(seal["files"], f"{path}.files", _sha256_digest),
        "results": _by_role(seal["results"], f"{path}.results", roles, _sha256_digest),
    }


def _read_scope(value: object, path: str) -> Scope:
    """A re-review's scope as its record will hold it; the record's own validation checks the counts agree."""
    scope = READ.json_object(value, path, required=SCOPE_FIELDS)
    return {
        "requested": READ.one_of(scope["requested"], f"{path}.requested", RE_REVIEW_SCOPES),
        "used": READ.one_of(scope["used"], f"{path}.used", ("full", "incremental")),
        "reason": READ.string(scope["reason"], f"{path}.reason"),
        "since_version": READ.integer(scope["since_version"], f"{path}.since_version"),
        "files_changed": READ.optional(READ.integer, scope["files_changed"], f"{path}.files_changed", minimum=0),
        "files_total": READ.integer(scope["files_total"], f"{path}.files_total", minimum=0),
        "lines_changed": READ.optional(READ.integer, scope["lines_changed"], f"{path}.lines_changed", minimum=0),
        "lines_total": READ.integer(scope["lines_total"], f"{path}.lines_total", minimum=0),
    }


def mark_dispatched(run: Path) -> None:
    """Time every role of a run from now: its reviewers are about to start.

    A reviewer's time runs from here to its accepted result, so a rerun counts toward it and is never restarted.
    """
    state = load_run(run)
    now = time.time()
    state["dispatched_at"] = {role["id"]: now for role in state["roles"]}
    state["offered"] = {role["id"]: {"attempt": state["attempts"][role["id"]], "at": now} for role in state["roles"]}
    atomic_write_json(run / RUN_FILE, state)


def run_dispatch(state: Mapping[str, object]) -> DispatchMode:
    """How a run's roles are worked. A run prepared before the dispatch was recorded was dispatched as its runtime
    and reviewer kind decided then: a Copilot CLI entrypoint on its host, everything else as subagents."""
    if "dispatch" in state:
        return cast(DispatchMode, str(state["dispatch"]))  # prepare wrote it, and load_run reads it, as one
    return "copilot-host" if state["runtime"] == "copilot-cli" and state["kind"] == "entrypoint" else "subagents"


def _is_copilot_host_run(state: RunState) -> bool:
    return run_dispatch(state) == "copilot-host"


def _inline_only(state: RunState) -> PipelineError:
    return PipelineError(f"{state['selector']} is reviewed inline; work its roles with next-role")


def _raise(error: OSError) -> None:
    raise error


def _files_below(run: Path) -> list[Path]:
    """Every entry below a run folder that is not a folder, outside its source snapshot and fixture repository, which
    the seal leaves out. A folder it cannot list raises, where rglob would leave its files out of the seal, and an
    entry it cannot stat is given, so it fails at its read rather than leaving the seal."""
    found: list[Path] = []
    for folder, folders, files in os.walk(run, onerror=_raise):
        if Path(folder) == run:
            folders[:] = [name for name in folders if name not in {"source", SOURCE_REPOSITORY}]
        found.extend(Path(folder, name) for name in files)
    return found


def accepted_result(role: Mapping[str, Any]) -> Path:
    """Where check keeps the copy of a role's result it judged, beside the result: a path the reviewer guard never lets
    a reviewer write, so finalize records the bytes check accepted even while the reviewer still edits its own file."""
    result = Path(role["result_file"])
    return result.with_name(f"{result.name}.accepted")


def sealed_files(run: Path, state: RunState) -> dict[str, str]:
    """The SHA-256 of each file of an inline run its reviewers must not change, by path relative to the run.

    That is every file prepare wrote but run.json, which the pipeline itself updates; the source snapshot, which its
    own manifest hashes and which is too large to hash again before every role, and a fixture's repository, which a
    lazy snapshot's files are fetched from and checked against by blob id; and the reviewers' results, which
    next-role seals one by one as it moves past them.
    """
    results = {Path(role["result_file"]) for role in state["roles"]} | {Path(state["result_path"])}
    skipped = {(result.parent, result.name) for result in results}
    rejected = {(result.parent, f"{result.name}.rejected-") for result in results}
    digests = {}
    for path in sorted(_files_below(run), key=path_order):
        relative = path.relative_to(run)
        if relative.parts[0] in {"source", SOURCE_REPOSITORY, RUN_FILE, RECORDED_FILE}:
            continue
        if (path.parent, path.name) in skipped or any(
            path.parent == parent and path.name.startswith(prefix) for parent, prefix in rejected
        ):
            continue
        digests[relative.as_posix()] = _sha256(path)
    return digests


def verify_seal(run: Path, state: RunState) -> None:
    """Fail an inline run if a file it sealed changed or went missing.

    An inline reviewer is the orchestrating session, which no hook confines to its role, so this is what keeps a later
    role from rewriting an earlier role's result, the request's coverage or prior findings, the plan, or the next
    role's instructions: the pull request fails with nothing recorded rather than being retried.
    """
    seal = state["seal"]
    results = {role["id"]: Path(role["result_file"]) for role in state["roles"]}
    expected = [(run.joinpath(*relative.split("/")), digest) for relative, digest in seal["files"].items()]
    expected.extend((results[identity], digest) for identity, digest in seal["results"].items())
    changed = _changed(run, expected)
    if changed:
        raise PipelineError(f"{state['selector']}: run files changed during the inline review: {', '.join(changed)}")


# Why a run no seal holds is refused when it records no hash of the files prepare wrote, ending with the remedy.
UNPREPARED_HASHES = (
    "run.json records no hash of the files prepare wrote, as a run prepared before they were recorded, so the prompts "
    "its reviewers read cannot be checked; prepare the review again"
)


def verify_prepared(run: Path, state: RunState) -> None:
    """Fail a run its reviewers work as subagents or on the Copilot CLI host if a file prepare wrote changed or went
    missing: each role's prompt, the language guidance and every other text it embeds, and each input it names, such as
    the request, the diff, and the plan. A subagent reads its prompt and inputs where no seal holds them, so a prompt
    changed after prepare, by a reviewer outside the guard or by another process, fails the pull request with nothing
    recorded, as an inline run's seal does. An inline run is held to its seal instead. A run that records no hashes,
    as one prepared before they were recorded, is refused rather than taken as unchanged."""
    if run_dispatch(state) == "inline":
        return
    if "prepared" not in state:
        raise PipelineError(f"{state['selector']}: {UNPREPARED_HASHES}")
    expected = [(run.joinpath(*relative.split("/")), digest) for relative, digest in state["prepared"].items()]
    changed = _changed(run, expected)
    if changed:
        raise PipelineError(f"{state['selector']}: run files changed after prepare: {', '.join(changed)}")


def _changed(run: Path, expected: list[tuple[Path, str]]) -> list[str]:
    """Each of these files, relative to the run, that is gone, of another kind, or no longer has its digest."""
    return [
        path.relative_to(run).as_posix()
        for path, digest in expected
        if not file_presence.is_present(path, other_is_absent=True) or _sha256(path) != digest
    ]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
