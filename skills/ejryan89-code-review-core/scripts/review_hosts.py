"""Closed runtime-host interface; native hosts delegate, Copilot CLI has a bounded driver.

The Copilot CLI host runs detached from the command that starts it, and keeps its claim and each attempt's files in
the run directory.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import file_presence
import versions
from atomic_file import present_when_replaced
from bounded_process import run_bounded, without_repository_variables
from executable_locator import COPILOT_LABEL, COPILOT_PROGRAM_INSTALL, ShellScriptsOnly, find_only_program
from flat_text import reason_line
from git_client import GitClient, GitError
from job_tree import JobRefused, process_tree
from path_containment import resolved_path, strictly_resolved_path, within
from path_keys import name_key, opens_as
from process_exit import stated_exit
from process_identity import ProcessStatus, read_pid
from review_config import REVIEWER_EFFORTS
from review_io import (
    CONTENT_ERRORS,
    ResourceLock,
    atomic_write_json,
    atomic_write_text,
    content_reason,
    parse_json,
    read_diff,
    read_json,
)
from review_process import same_process
from review_runtime import (
    MATERIALIZATION_FILE,
    READ,
    SOURCE_SNAPSHOT_MANIFEST,
    RuntimeContractError,
    _require_safe_snapshot_path,
    _safe_relative_path,
    _snapshot_files,
    negotiate_capabilities,
    verify_stamped_snapshot,
)
from review_specialists import entrypoint_analyzers_file, parse_unified_diff, render_entrypoint_prompt, symbolic_links
from search_boundary import bound_search
from snapshot_manifest import REWRITABLE, SNAPSHOT_HELD
from typed_fields import FieldError


@dataclass(frozen=True)
class ProcessResult:
    returncode: int
    stdout: str
    stderr: str


# A command's arguments, working directory, environment, and the text it reads on stdin, which is all it reads there.
Runner = Callable[[Sequence[str], Path, Mapping[str, str], str], ProcessResult]
Promote = Callable[[Path, Path], bool]

MINIMUM_COPILOT_CLI_VERSION = (1, 0, 88)
# The first Copilot CLI that retires the --remote and --no-remote startup flags: its command reference marks
# --no-remote removed and --no-remote-export renamed to --sync-session=off, which turns the session's export off.
COPILOT_SYNC_SESSION_VERSION = (1, 0, 103)
COPILOT_TIMEOUT_SECONDS = 1800
# Bytes of each of Copilot CLI's output streams kept for its diagnostic; the rest is cut and the cut named.
COPILOT_OUTPUT_BYTES = 1024 * 1024
HOST_CLAIM = "copilot-host.json"
HOST_LOCK = "copilot-host.lock"
# What a refused host lock tells the user to keep on a local disk: a run folder lives under the system temporary
# directory.
HOST_LOCK_PLACE = "the system temporary directory"
# A claimed host that has not recorded its process this long after dispatch never started.
HOST_START_GRACE_SECONDS = 60
# How long past the Copilot limit a host may take to record its outcome before it counts as gone.
HOST_EXIT_GRACE_SECONDS = 300
# The prefixes of Copilot CLI's own variables, matched in any case. Its command reference lists variables under both
# that grant every permission, choose the model or a provider, add skill and instruction folders, and load repository
# hooks, extensions, or MCP servers in prompt mode, so none of the caller's reaches the host but those it keeps.
COPILOT_VARIABLE_PREFIXES = ("COPILOT_", "GITHUB_COPILOT_")
# The Copilot variables the host keeps from the caller: the sign-in token, and the GitHub host Copilot signs in to,
# since the host isolates configuration, not credentials (docs/copilot-support.md).
COPILOT_KEPT_VARIABLES = frozenset({"COPILOT_GITHUB_TOKEN", "COPILOT_GH_HOST"})
# The isolated Copilot home's user settings: Copilot ignores every allow-all option, which the host never passes, so
# nothing else in the host's environment or command can lift its tool and path rules either. `copilot_settings` adds
# the skill folders it excludes.
COPILOT_SETTINGS = {"permissions": {"disableBypassPermissionsMode": "disable"}}
# The folders at the top of a directory added with --add-dir that Copilot CLI loads as trusted configuration: skills
# from `.github/skills/`, `.agents/skills/`, and `.claude/skills/`, and agents from `.github/agents/` and
# `.claude/agents/` (its command reference, "Skill locations" and "Custom agent locations"), and `.copilot`, whose
# `skills/` it loads as project skills in a trusted workspace (its changelog), which the reference does not
# yet say an added directory holds: refused, so the host fails closed until the reference says. The host refuses an
# added root that holds any of them, as its file system compares names.
COPILOT_CONFIGURATION_FOLDERS = frozenset({".github", ".agents", ".claude", ".copilot"})


class HostSuperseded(RuntimeContractError):
    """The host's claim was replaced or its role set aside, so its result is not promoted."""


@dataclass(frozen=True)
class HostState:
    """Where a run's Copilot CLI host stands: none, starting, running, done, or gone."""

    status: str
    elapsed: int = 0
    pid: int | None = None
    outcome: str | None = None  # done only: dispatched, failed, or superseded
    reason: str | None = None


# The functions that start a command whose program tests/run_validation.py cannot read here, with the reason.
COMMANDS_ALLOWED = {
    "subprocess_runner": "the default Copilot CLI runner, which this module's calls reach through _run_bounded, "
    "where the policy reads the program each passes",
}
PLATFORM_ALLOWED = {
    "USERPROFILE": "gives the Copilot process a home of its own by both names a program may read one from, `HOME` and "
    "this, on every platform alike"
}
# The messages that name a command's exit status without its output, with the reason.
REASON_ALLOWED = {
    "_require_copilot_result": "Copilot runs on a prompt that carries the pull request's diff, title, comments, and "
    "documents, so its output may quote the author's text; the failure names the diagnostic file that holds both "
    "streams whole, which _write_diagnostic writes before the check, and never their text",
}


def subprocess_runner(arguments: Sequence[str], cwd: Path, environment: Mapping[str, str], stdin: str) -> ProcessResult:
    """Run Copilot CLI with `stdin` as all it reads, without a window, keeping at most COPILOT_OUTPUT_BYTES of each
    output stream with the cut named; at COPILOT_TIMEOUT_SECONDS it is killed and subprocess.TimeoutExpired raised.
    Every process it started is ended with it either way, held in this platform's process tree, and one the tree
    cannot hold is ended before it runs and refused with JobRefused."""
    finished = run_bounded(
        arguments,
        COPILOT_TIMEOUT_SECONDS,
        cwd=cwd,
        env=environment,
        input_bytes=stdin.encode("utf-8"),
        output_limit=COPILOT_OUTPUT_BYTES,
        tree=process_tree(hidden_window=True),
    )
    return ProcessResult(finished.returncode, _text(finished.stdout), _text(finished.stderr))


def _text(output: bytes) -> str:
    """Copilot CLI's output as text, with Windows line endings read as newlines."""
    return output.decode("utf-8", "replace").replace("\r\n", "\n")


def staging_path(run: Path, attempt: int) -> Path:
    return run / f"copilot-result-{attempt}.json"


def host_log_path(run: Path, attempt: int) -> Path:
    return run / f"copilot-host-{attempt}.log"


def _outcome_path(run: Path, attempt: int) -> Path:
    return run / f"copilot-outcome-{attempt}.json"


def host_lock(run: Path) -> ResourceLock:
    """Held around every read-decide-write of a run's claim, its promotion, and check's set-aside."""
    return ResourceLock(run / HOST_LOCK, place=HOST_LOCK_PLACE, work="step of this review run")


def read_claim(run: Path) -> dict[str, Any] | None:
    """The run's host claim, or None when no host has claimed the run. The check and the read are each marked
    `replaced`, since a claim is replaced under the host lock while `wait_for_host` reads it without the lock, so on
    Windows a check or a read that meets that replace waits out the name hidden for a moment rather than taking the
    claim for none or failing. Something other than a file in its place, or a stat that fails, is the OSError
    `atomic_file.present_when_replaced` raises."""
    path = run / HOST_CLAIM
    return read_json(path, replaced=True) if present_when_replaced(path) else None


def new_claim(run: Path, *, generation: int, now: float) -> dict[str, Any]:
    """Claim the run for a new host attempt; a host with any other token, or a stale generation, is superseded.

    The generation is the role's retry count when the claim is made: check raises it when it sets the role aside.
    """
    previous = read_claim(run) or {}
    earlier = sum(1 for _ in file_presence.matching(run, "copilot-isolation-*"))
    claim = {
        "attempt": max(previous.get("attempt", 0), earlier) + 1,
        "token": secrets.token_hex(16),
        "generation": generation,
        "claimed_at": now,
        "pid": None,
        "start_time": None,
    }
    atomic_write_json(run / HOST_CLAIM, claim)
    return claim


def claim_holds(run: Path, token: str, generation: int) -> dict[str, Any] | None:
    """The claim, when it is still this host's and its role has not been set aside since."""
    claim = read_claim(run)
    if claim is None or claim["token"] != token or claim["generation"] != generation:
        return None
    return claim


def record_host_process(run: Path, token: str, pid: int, start_time: int | None) -> None:
    """Record the host's process on its claim, once: by dispatch, or by the host if dispatch was stopped first."""
    claim = read_claim(run)
    if claim is None or claim["token"] != token or claim["pid"] is not None:
        return
    claim.update(pid=pid, start_time=start_time)
    atomic_write_json(run / HOST_CLAIM, claim)


def write_outcome(run: Path, claim: dict[str, Any], status: str, reason: str | None) -> None:
    atomic_write_json(
        _outcome_path(run, claim["attempt"]), {"token": claim["token"], "status": status, "reason": reason}
    )


def host_state(run: Path, *, probe: Callable[[int], ProcessStatus], now: float) -> HostState:
    claim = read_claim(run)
    if claim is None:
        return HostState("none", reason="no Copilot CLI host was dispatched for this run")
    elapsed = max(0, round(now - claim["claimed_at"]))
    log = host_log_path(run, claim["attempt"])
    pid: int | None = None
    malformed = ""
    if claim["pid"] is not None:
        try:
            # A PID no process can have names none, and is never probed, nor truncated to another process's.
            pid = read_pid(claim["pid"], f"{HOST_CLAIM} pid")
        except FieldError as exc:
            malformed = f"the Copilot CLI host's claim is malformed: {exc}; see {log}"
    identity = None if pid is None else same_process(probe(pid), claim["start_time"])
    # Read after the probe, so a host that recorded its outcome and then exited is done, not gone. Its check and read
    # wait out no replace: each attempt's outcome is written once, under a name of its own, and never replaced.
    outcome_path = _outcome_path(run, claim["attempt"])
    outcome = read_json(outcome_path) if file_presence.is_present(outcome_path) else None
    if outcome is not None and outcome.get("token") == claim["token"]:
        return HostState("done", elapsed, pid, outcome["status"], outcome["reason"])
    if malformed:
        # No process can be followed by this claim, so it is gone, as a host that ended without a result is.
        return HostState("gone", elapsed, reason=malformed)
    if pid is None:
        if elapsed < HOST_START_GRACE_SECONDS:
            return HostState("starting", elapsed)
        return HostState("gone", elapsed, reason=f"the Copilot CLI host never started; see {log}")
    if identity is False:
        return HostState(
            "gone", elapsed, pid, reason=f"the Copilot CLI host (PID {pid}) ended without a result; see {log}"
        )
    if elapsed > COPILOT_TIMEOUT_SECONDS + HOST_EXIT_GRACE_SECONDS:
        return HostState(
            "gone",
            elapsed,
            pid,
            reason=f"the Copilot CLI host (PID {pid}) ran past its {COPILOT_TIMEOUT_SECONDS}s limit",
        )
    return HostState("running", elapsed, pid)


def _write_diagnostic(diagnostic_path: Path, result: ProcessResult) -> None:
    diagnostic = result.stdout
    if result.stderr:
        diagnostic += "\nSTDERR:\n" + result.stderr
    atomic_write_text(diagnostic_path, diagnostic)


def _run_bounded(
    runner: Runner,
    arguments: Sequence[str],
    cwd: Path,
    environment: Mapping[str, str],
    diagnostic_path: Path,
    stdin: str = "",
) -> ProcessResult:
    """Run Copilot; a timeout keeps its partial output and becomes a contract error, and so does a Copilot that no
    process tree could hold, which was ended before it ran."""
    try:
        return runner(arguments, cwd, environment, stdin)
    except JobRefused as exc:
        raise RuntimeContractError(f"GitHub Copilot CLI could not run: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        # The partial output is bytes or text depending on the platform, or absent.
        stdout, stderr = (
            part.decode("utf-8", "replace") if isinstance(part, bytes) else part or ""
            for part in (exc.output, exc.stderr)
        )
        _write_diagnostic(diagnostic_path, ProcessResult(-1, stdout, stderr))
        raise RuntimeContractError(
            f"GitHub Copilot CLI timed out after {exc.timeout:g}s; see {diagnostic_path}"
        ) from exc


def find_copilot() -> str:
    """Copilot CLI's own program: the first ejryan89-skill-core's locator finds, on PATH and then in WinGet's Links
    folder, that is no shell script, by `find_only_program`, the lookup `deploy.py check` reports it by. An npm
    install puts a `copilot.cmd` shim on PATH, which Windows would start through cmd.exe, so the lookup passes over
    every shell script, wherever it stands on PATH, and never returns one."""
    try:
        program = find_only_program("copilot", COPILOT_LABEL, COPILOT_PROGRAM_INSTALL)
    except ShellScriptsOnly as exc:
        raise RuntimeContractError(str(exc)) from exc
    if program is None:
        raise RuntimeContractError("GitHub Copilot CLI is not available")
    return program


def parse_copilot_version(output: str) -> versions.Version:
    """The first three-number version `copilot --version` prints, as ejryan89-skill-core's `versions` reads it."""
    version = versions.find(output, least=3)
    if version is None:
        raise RuntimeContractError("Cannot parse GitHub Copilot CLI version")
    return version


def isolated_copilot_environment(
    isolation_root: Path,
    base_environment: Mapping[str, str] | None = None,
    *,
    added_roots: Sequence[Path],
) -> tuple[Path, dict[str, str]]:
    """Make the isolation root's home, Copilot home, Copilot cache, and workspace, write the Copilot home's settings,
    which exclude every skill in or below `added_roots`, the directories the command adds, and return the workspace
    and Copilot CLI's environment: `base_environment`, or this process's, without git's repository-selecting
    variables, so neither Copilot nor a git it runs reads the repository a shell's `GIT_DIR` names, and without any of
    Copilot's own variables but COPILOT_KEPT_VARIABLES, so no permission, model, or folder the caller set for their own
    sessions reaches a host that reads pull request content. Both homes and the cache are in the isolation root, and
    Copilot's auto-update is off, so the Copilot CLI whose version the host checks is the one that reviews, not a newer
    package it has downloaded. The workspace is made a git repository of its own (`bounded_workspace`)."""
    if not isolation_root.is_absolute():
        raise RuntimeContractError("Copilot isolation root must be absolute")
    # A root whose stat fails raises, never reads as no root and so as empty.
    try:
        present = file_presence.is_directory(isolation_root)
    except file_presence.NotADirectory as exc:
        raise RuntimeContractError("Copilot isolation root must be a directory") from exc
    if present and any(isolation_root.iterdir()):
        raise RuntimeContractError("Copilot isolation root must be empty")
    home = isolation_root / "home"
    copilot_home = isolation_root / "copilot-home"
    copilot_cache = isolation_root / "copilot-cache"
    workspace = isolation_root / "workspace"
    for directory in (home, copilot_home, copilot_cache, workspace):
        directory.mkdir(parents=True, exist_ok=True)
    bounded_workspace(workspace)
    atomic_write_json(copilot_home / "settings.json", copilot_settings(added_roots))
    environment = {
        name: value
        for name, value in without_repository_variables(
            os.environ if base_environment is None else base_environment
        ).items()
        if not copilot_variable(name) or name.upper() in COPILOT_KEPT_VARIABLES
    }
    environment["HOME"] = str(home)
    environment["USERPROFILE"] = str(home)
    environment["COPILOT_HOME"] = str(copilot_home)
    environment["COPILOT_CACHE_HOME"] = str(copilot_cache)
    environment["COPILOT_AUTO_UPDATE"] = "false"
    return workspace, environment


def copilot_settings(added_roots: Sequence[Path]) -> dict[str, Any]:
    """The isolated Copilot home's settings: COPILOT_SETTINGS, and `ignoredSkillsLocations` naming each added root as
    the command spells it and as it resolves, so Copilot CLI discovers no skill in or below one. It matches a location
    by its text, in the case it is written, so the host names the spelling it passes as well as the one a link
    resolves to. No setting excludes an added root's agents, which `require_no_added_configuration` refuses."""
    ignored: list[str] = []
    for root in added_roots:
        for spelling in (str(root), str(strictly_resolved_path(root))):
            if spelling not in ignored:
                ignored.append(spelling)
    return {**COPILOT_SETTINGS, "ignoredSkillsLocations": ignored}


def bounded_workspace(workspace: Path) -> None:
    """Make the empty workspace a git repository of its own (ejryan89-skill-core's `search_boundary`), so Copilot
    CLI's search for project skills and agents ends there rather than in the run directory's parents."""
    try:
        bound_search(workspace, GitClient())
    except GitError as exc:
        raise RuntimeContractError(
            f"The Copilot workspace could not be made a git repository: {reason_line(str(exc))}"
        ) from exc


def _configuration_folder(path: Path) -> bool:
    """Whether Copilot CLI may open `path` as one of COPILOT_CONFIGURATION_FOLDERS: where its folder gives that entry
    for the name (`path_keys.opens_as`), as APFS gives a `.agents` spelled with the long s, or where the name's key is
    one, which merges more names than any file system does, so the refusal holds where the folder cannot be asked."""
    return name_key(path.name, path.parent) in COPILOT_CONFIGURATION_FOLDERS or any(
        opens_as(path, folder) for folder in sorted(COPILOT_CONFIGURATION_FOLDERS)
    )


def require_no_added_configuration(root: Path, label: str) -> None:
    """Refuse an added root whose top holds a folder of COPILOT_CONFIGURATION_FOLDERS, by any name Copilot CLI may
    open as one there (`_configuration_folder`), or that cannot be listed: Copilot CLI would load the skills and agents
    in it as trusted configuration."""
    try:
        names = sorted(entry.name for entry in root.iterdir())
    except OSError as exc:
        raise RuntimeContractError(f"Copilot {label} {root} cannot be listed: {exc.strerror or exc}") from exc
    found = [name for name in names if _configuration_folder(root / name)]
    if found:
        raise RuntimeContractError(
            f"Copilot {label} {root} holds {', '.join(found)}, whose skills and agents Copilot CLI would load from an "
            "added directory as trusted configuration"
        )


def copilot_variable(name: str) -> bool:
    """Whether `name`, in any case, is one of Copilot CLI's own variables."""
    return name.upper().startswith(COPILOT_VARIABLE_PREFIXES)


def materialized_reviewer_entrypoint(materialized_root: Path) -> Path:
    """The entrypoint of a materialized entrypoint reviewer, once every file its metadata hashes still has that hash
    and nothing else is under the root. The Copilot CLI host checks it when it starts, and check and finalize before
    any result counts, on every runtime. Anything but a regular file in the record's place, such as a FIFO, whose open
    would wait for a writer, is refused as invalid metadata before anything opens it."""
    metadata_path = materialized_root / MATERIALIZATION_FILE
    try:
        file_presence.is_present(metadata_path)  # NotAFile for a FIFO or a folder, before anything opens it
        metadata = parse_json(metadata_path.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise RuntimeContractError(f"Reviewer materialization metadata is invalid: {exc}") from exc
    except CONTENT_ERRORS as exc:
        raise RuntimeContractError(f"Reviewer materialization metadata is invalid: {content_reason(exc)}") from exc
    REWRITABLE.json_object(
        metadata,
        "materialization",
        required={"schema_version", "adapter_id", "entrypoint", "source_commit", "source_hashes"},
    )
    if READ.integer(metadata["schema_version"], "materialization.schema_version") != 1:
        raise RuntimeContractError("Reviewer materialization schema version is unsupported")
    READ.string(metadata["adapter_id"], "materialization.adapter_id")
    READ.hex_digest(metadata["source_commit"], "materialization.source_commit", 40, 64)
    relative_value = _safe_relative_path(metadata["entrypoint"], "materialization.entrypoint")
    relative = PurePosixPath(relative_value)
    materialized_resolved = strictly_resolved_path(materialized_root)
    source_hashes = READ.json_object(metadata["source_hashes"], "materialization.source_hashes")
    if relative_value not in source_hashes:
        raise RuntimeContractError("Reviewer materialization source hashes are invalid")
    expected_files = {MATERIALIZATION_FILE}
    for declared_path, expected_hash in source_hashes.items():
        normalized = _safe_relative_path(declared_path, "a key of materialization.source_hashes")
        # In any case, since a case-insensitive file system holds the record itself at each spelling.
        if normalized != declared_path or declared_path.casefold() == MATERIALIZATION_FILE:
            raise RuntimeContractError(f"Reviewer materialization path is invalid: {declared_path!r}")
        READ.hex_digest(expected_hash, f"materialization.source_hashes.{declared_path}", 64)
        target = materialized_root.joinpath(*PurePosixPath(declared_path).parts)
        _require_safe_snapshot_path(materialized_root, target)
        invalid = f"Reviewer materialization file is invalid: {declared_path}"
        file_presence.require(target, RuntimeContractError, invalid, f"Reviewer materialization file {declared_path}")
        if not within(strictly_resolved_path(target), materialized_resolved):
            raise RuntimeContractError(invalid)
        actual_hash = hashlib.sha256(target.read_bytes()).hexdigest()
        if actual_hash != expected_hash:
            raise RuntimeContractError(f"Reviewer materialization hash does not match: {declared_path}")
        expected_files.add(declared_path)
    actual_files = _snapshot_files(materialized_root)
    if actual_files != expected_files:
        raise RuntimeContractError("Reviewer materialization file set does not match its hashes")
    return strictly_resolved_path(materialized_root.joinpath(*relative.parts))


def copilot_added_roots(run_directory: Path) -> list[Path]:
    """The directories the review command adds with --add-dir, which the isolated settings exclude skills from: the
    run directory alone, which holds the materialized reviewer, the source snapshot, the diff, and the staging
    result."""
    return [run_directory]


def copilot_local_session(version: tuple[int, ...]) -> list[str]:
    """The flags that keep a Copilot CLI session of `version` local: not exported to the account's history on GitHub
    web and mobile, and not controlled from there. Before COPILOT_SYNC_SESSION_VERSION, --no-remote-export turns off
    the export and, with it, remote control, and --no-remote turns off remote control on its own. From that version
    --no-remote is removed and --no-remote-export is renamed to --sync-session=off, which turns off the export and,
    the reference says, enables no remote control. There remote control starts from the /remote command in an
    interactive session, or from --remote only in a legacy SDK server started with --server or --headless, which
    refuses it with -p or an interactive start; --connect joins another remote session rather than hosting this one.
    The session is given none of them."""
    if version >= COPILOT_SYNC_SESSION_VERSION:
        return ["--sync-session=off"]
    return ["--no-remote", "--no-remote-export"]


def copilot_command(
    executable: str,
    *,
    version: tuple[int, ...],
    run_directory: Path,
    materialized_root: Path,
    result_path: Path,
    effort: str | None = None,
) -> list[str]:
    """The Copilot CLI command that reviews one run on the Copilot CLI `version` names, at `effort` when one is given,
    else at the session's default. It names no --model, since a reviewer profile names a Claude alias, so the review
    runs on the model Copilot chooses for a prompt-mode run: its default, or the model Auto selection picks on an
    account where Auto is managed, which prompt mode honors for piped stdin (docs/copilot-support.md).

    It adds one directory, the run directory, which `copilot_added_roots` names: Copilot CLI loads the skills and
    agents at the top of an added directory as trusted configuration, and a materialized review skill keeps its
    repository paths, such as `.claude/skills/` and `.claude/agents/`, so the materialized root, which must be below
    the run directory, is read through it and never added itself. A run directory whose top holds such a folder is
    refused (`require_no_added_configuration`)."""
    negotiate_capabilities("copilot-cli", ["isolated-added-root", "read-diff", "write-result"])
    if effort is not None and effort not in REVIEWER_EFFORTS:
        raise RuntimeContractError(f"Copilot reasoning effort must be one of {', '.join(sorted(REVIEWER_EFFORTS))}")
    for folder, label in ((materialized_root, "materialized root"), (run_directory, "run directory")):
        refused = f"Copilot {label} must be an existing absolute directory"
        if not folder.is_absolute():
            raise RuntimeContractError(refused)
        file_presence.require(folder, RuntimeContractError, refused, f"Copilot {label} {folder}", folder=True)
    if not result_path.is_absolute():
        raise RuntimeContractError("Copilot result path must be absolute")
    run_directory_resolved = strictly_resolved_path(run_directory)
    if not within(strictly_resolved_path(materialized_root), run_directory_resolved, strict=True):
        raise RuntimeContractError("Copilot materialized root must be inside the run directory")
    result_path_resolved = resolved_path(result_path)
    if not within(result_path_resolved, run_directory_resolved):
        raise RuntimeContractError("Copilot result path must be inside the run directory")
    added = copilot_added_roots(run_directory)
    for root in added:
        require_no_added_configuration(root, "run directory")
    # No prompt argument: the prompt, which carries review-comment bodies, prior findings, and diff paths, goes on
    # stdin, which Copilot CLI reads as its prompt in non-interactive mode when no -p is given. A command line holds
    # none of that text, so no program's parsing of one can turn it into a command.
    return [
        executable,
        *(f"--add-dir={root}" for root in added),
        "--no-custom-instructions",
        "--no-ask-user",
        *copilot_local_session(version),
        "--disable-builtin-mcps",
        # The built-in set leaves the bundled computer-use server alone, which Copilot CLI's command reference turns
        # off for one run by its name.
        "--disable-mcp-server=computer-use",
        "--disallow-temp-dir",
        "--stream=off",
        "--output-format=json",
        "--available-tools",
        "view",
        "grep",
        "glob",
        "edit",
        "create",
        "--allow-tool=read",
        f"--allow-tool=write({result_path.as_posix()})",
        "--deny-tool=shell",
        "--deny-tool=url",
        "--deny-tool=memory",
        "--deny-tool=ask_user",
        # Copilot CLI's --reasoning-effort takes every value REVIEWER_EFFORTS names; one the model does not offer it
        # reports and leaves unapplied.
        *([f"--reasoning-effort={effort}"] if effort is not None else []),
    ]


def run_copilot(
    *,
    run_directory: Path,
    materialized_root: Path,
    request_path: Path,
    result_path: Path,
    diagnostic_path: Path,
    isolation_root: Path,
    promote: Promote,
    staging_path: Path | None = None,
    snapshot_stamp: str | None = None,
    effort: str | None = None,
    runner: Runner = subprocess_runner,
    executable: str | None = None,
    base_environment: Mapping[str, str] | None = None,
) -> None:
    """Run one Copilot CLI review. Copilot writes only the staging file; once it is a JSON object, the required
    `promote` callback checks the caller's claim and renames it to the result path, so a reader sees the whole
    result or none. A refused promotion is HostSuperseded. `snapshot_stamp` is the stamp `prepare` took of the
    source snapshot, so the snapshot is re-read
    before Copilot starts only as far as something can have changed since (see `verify_stamped_snapshot`). `effort`,
    when given, is the reasoning effort Copilot reviews at."""
    staging_path = staging_path or result_path.with_name(f"{result_path.stem}.staging{result_path.suffix}")
    materialized_resolved, entrypoint_resolved = _copilot_reviewer(
        run_directory, materialized_root, request_path, result_path, staging_path, diagnostic_path
    )
    request = _read_copilot_request(request_path)
    source_resolved, snapshot = _verified_copilot_source(run_directory, request, snapshot_stamp)
    execution_directory, environment = isolated_copilot_environment(
        isolation_root, base_environment, added_roots=copilot_added_roots(run_directory)
    )
    executable = executable or find_copilot()
    version = _copilot_version(runner, executable, execution_directory, environment, diagnostic_path)
    prompt = _copilot_prompt(
        request.value,
        request_path,
        entrypoint_resolved,
        materialized_resolved,
        source_resolved,
        snapshot,
        staging_path,
        entrypoint_analyzers_file(run_directory),
    )
    result = _run_bounded(
        runner,
        copilot_command(
            executable,
            version=version,
            run_directory=run_directory,
            materialized_root=materialized_root,
            result_path=staging_path,
            effort=effort,
        ),
        execution_directory,
        environment,
        diagnostic_path,
        stdin=prompt,
    )
    _write_diagnostic(diagnostic_path, result)
    _require_copilot_result(result, staging_path, diagnostic_path)
    if not promote(staging_path, result_path):
        raise HostSuperseded(
            f"the Copilot CLI host's result came after its role was set aside; it stays in {staging_path}"
        )


def _copilot_reviewer(
    run_directory: Path,
    materialized_root: Path,
    request_path: Path,
    result_path: Path,
    staging_path: Path,
    diagnostic_path: Path,
) -> tuple[Path, Path]:
    """The resolved materialized root and trusted entrypoint, once the inputs exist and every path is absolute."""
    for path, label, folder in (
        (run_directory, "run directory", True),
        (materialized_root, "materialized root", True),
        (request_path, "request", False),
    ):
        refused = f"Copilot {label} must exist and be absolute"
        if not path.is_absolute():
            raise RuntimeContractError(refused)
        file_presence.require(path, RuntimeContractError, refused, f"Copilot {label} {path}", folder=folder)
    materialized_resolved = strictly_resolved_path(materialized_root)
    entrypoint_resolved = materialized_reviewer_entrypoint(materialized_root)
    for path, label in ((result_path, "result"), (staging_path, "staging"), (diagnostic_path, "diagnostic")):
        if not path.is_absolute():
            raise RuntimeContractError(f"Copilot {label} path must be absolute")
    return materialized_resolved, entrypoint_resolved


@dataclass(frozen=True)
class _CopilotRequest:
    """The parts of a review request the Copilot CLI host checks before it starts Copilot."""

    value: dict[str, Any]
    source_snapshot: dict[str, Any]
    source_root: Path
    source_manifest: Path
    diff_path: Path
    repository: str
    head_sha: str


def _read_copilot_request(request_path: Path) -> _CopilotRequest:
    try:
        request = parse_json(request_path.read_text(encoding="utf-8-sig"))
        pull_request = request["pull_request"]
        source_snapshot = request["source_snapshot"]
        source_root = Path(source_snapshot["root"])
        source_manifest = Path(source_snapshot["manifest_path"])
        diff_path = Path(request["diff_path"])
        repository = request["repository"]
        head_sha = pull_request["head_sha"]
    except CONTENT_ERRORS as exc:
        raise RuntimeContractError(f"Copilot request source snapshot is invalid: {content_reason(exc)}") from exc
    except (OSError, KeyError, TypeError) as exc:
        raise RuntimeContractError(f"Copilot request source snapshot is invalid: {exc}") from exc
    return _CopilotRequest(request, source_snapshot, source_root, source_manifest, diff_path, repository, head_sha)


def _verified_copilot_source(
    run_directory: Path, request: _CopilotRequest, stamp: str | None
) -> tuple[Path, dict[str, Any]]:
    """The resolved source snapshot root and the snapshot's manifest, once the diff and the snapshot are inside the run
    directory and the snapshot verifies against the request's repository and head, and against `stamp` as far as it
    still holds."""
    run_resolved = strictly_resolved_path(run_directory)
    try:
        source_resolved = strictly_resolved_path(request.source_root)
        diff_resolved = strictly_resolved_path(request.diff_path)
    except OSError as exc:
        raise RuntimeContractError(f"Copilot request artifacts are invalid: {exc}") from exc
    refused = "Copilot request diff must be a file inside the run directory"
    file_presence.require(diff_resolved, RuntimeContractError, refused, f"Copilot request diff {diff_resolved}")
    if not within(diff_resolved, run_resolved):
        raise RuntimeContractError(refused)
    if not within(source_resolved, run_resolved):
        raise RuntimeContractError("Copilot source snapshot must be inside the run directory")
    if request.source_manifest != request.source_root / SOURCE_SNAPSHOT_MANIFEST:
        raise RuntimeContractError("Copilot source snapshot manifest path is invalid")
    if request.source_snapshot.get("source_commit") != request.head_sha:
        raise RuntimeContractError("Copilot source snapshot commit is invalid")
    snapshot = verify_stamped_snapshot(
        request.source_root,
        expected_repository=request.repository,
        expected_commit=request.head_sha,
        stamp=stamp,
    )
    return source_resolved, snapshot


def _copilot_version(
    runner: Runner, executable: str, execution_directory: Path, environment: Mapping[str, str], diagnostic_path: Path
) -> versions.Version:
    """The version the bounded `--version` run names, once the run succeeded and the version is at least the minimum.
    A failed run is named with the reason it gave: its stderr on one bounded line, as `reason_line` gives it, or its
    exit code when it printed none."""
    version_result = _run_bounded(runner, [executable, "--version"], execution_directory, environment, diagnostic_path)
    if version_result.returncode != 0:
        reason = reason_line(version_result.stderr) or f"exit code {stated_exit(version_result.returncode)}"
        raise RuntimeContractError(f"Cannot determine GitHub Copilot CLI version: {reason}")
    version = parse_copilot_version(version_result.stdout)
    if version < MINIMUM_COPILOT_CLI_VERSION:
        minimum = versions.text(MINIMUM_COPILOT_CLI_VERSION)
        raise RuntimeContractError(f"GitHub Copilot CLI {minimum} or newer is required")
    return version


def _copilot_prompt(
    request: dict[str, Any],
    request_path: Path,
    entrypoint_resolved: Path,
    materialized_resolved: Path,
    source_resolved: Path,
    snapshot: Mapping[str, Any],
    staging_path: Path,
    analyzers: Path,
) -> str:
    """The prepared entrypoint's contracts, with the host's staging destination, the run's analyzer inventory at
    `analyzers`, and no shell-based self-check or source commands. The caller has verified the reviewer and the source
    snapshot, whose manifest is `snapshot`, before rendering."""
    request = {**request, "source_snapshot": {**request["source_snapshot"], "root": str(source_resolved)}}
    metadata = read_json(materialized_resolved / MATERIALIZATION_FILE, reviewer_written=True)
    links = symbolic_links(parse_unified_diff(read_diff(Path(request["diff_path"]))), snapshot["excluded_paths"])
    try:
        prompt = render_entrypoint_prompt(
            request,
            request_path=request_path,
            reviewer=metadata["adapter_id"],
            reviewer_root=materialized_resolved,
            entrypoint=entrypoint_resolved.relative_to(materialized_resolved).as_posix(),
            result_file=staging_path,
            analyzers=analyzers,
            self_check="",
            links=links,
            held_code=bool(snapshot.get(SNAPSHOT_HELD)),
        )
    except (KeyError, TypeError) as exc:
        raise RuntimeContractError(f"Copilot request prompt inputs are invalid: {exc}") from exc
    return prompt + (
        "\nHost restrictions: Do not ask questions, run shell commands, use network tools, "
        "or modify any file other than RESULT_FILE."
    )


def _require_copilot_result(result: ProcessResult, staging_path: Path, diagnostic_path: Path) -> None:
    """Copilot exited cleanly and left a JSON object in the staging file."""
    if result.returncode != 0:
        raise RuntimeContractError(
            f"GitHub Copilot CLI failed with exit code {stated_exit(result.returncode)}; see {diagnostic_path}"
        )
    file_presence.require(
        staging_path,
        RuntimeContractError,
        "GitHub Copilot CLI did not produce the result file",
        f"GitHub Copilot CLI's result file {staging_path}",
    )
    try:
        parsed = parse_json(staging_path.read_text(encoding="utf-8-sig"))
    except OSError as exc:  # which names the file
        raise RuntimeContractError(f"GitHub Copilot CLI result is not valid JSON: {exc}") from exc
    except CONTENT_ERRORS as exc:
        raise RuntimeContractError(
            f"GitHub Copilot CLI result is not valid JSON: {content_reason(exc)}; see {staging_path}"
        ) from exc
    READ.json_object(parsed, "adapter-result")
