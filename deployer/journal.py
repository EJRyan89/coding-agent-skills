"""Write-ahead journal for deployments and recovery of interrupted runs."""

from __future__ import annotations

import contextlib
import errno
import functools
import os
import secrets
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, NotRequired, TypedDict, TypeGuard, assert_never

import file_presence
import json_writer
from name_lists import listed_names
from path_containment import posix_within

from . import fsops, hashing, lock, manifest, platform_support, state_files
from .errors import DEBUG_HINT, FINISH_THE_DEPLOYMENT, DeployError, os_error, see_recovery
from .kinds import KINDS
from .names import (
    BACKUP_SUFFIX,
    CHECKING_SUFFIX,
    JOURNAL_FILE,
    SPARE_DELETION_TOKEN,
    checking_name,
    deletion_name,
    safe_name_problem,
    spare_deletion_name,
    spare_deletion_token,
    transient_name,
)
from .paths import Paths
from .recovery_io import DISK, PreviewIO, RecoveryIO
from .render import ADAPTER_STAGING, AGENT_STAGING

# The journal records each change by root, which skills and shared assets share, in its on-disk format, so these name
# roots by the strings a journal holds rather than through the kinds table.
KINDS_ALLOWED = {
    "ROOT_PREFIXES": "a journal entry's paths begin with its root's prefix, part of the on-disk format",
    "LEGACY_STAGING": "a journal an earlier version wrote names these staging roots, and still recovers",
    "root_directory": "maps each root a journal entry may name to its directory",
}
ROOT_PREFIXES = {
    "claude": ("skills", "staging"),
    "agents": ("agents", f"staging/{ADAPTER_STAGING}"),
    "claude-agents": ("claude-agents", f"staging/{AGENT_STAGING}"),
}
# Earlier versions labeled staging roots that did not exist: "staging-wrappers" before runtime adapters were called
# adapters, then "staging-adapters" and "staging-claude-agents". A run interrupted under any of them still recovers.
LEGACY_STAGING = {"agents": ("staging-adapters", "staging-wrappers"), "claude-agents": ("staging-claude-agents",)}


# The skills root, which an entry for it leaves unrecorded, as every entry did before other roots were journaled.
DEFAULT_ROOT = "claude"

# Each line of a journal is one of these entries, told apart by its op. "from" is a keyword, so each is declared in the
# functional form. An entry for the skills root may leave root out, and recovery reads a preserve entry without one,
# though the deployer always writes it.
BackupEntry = TypedDict(
    "BackupEntry",
    {
        "op": Literal["backup"],
        "root": NotRequired[str],
        "item": str,
        "from": str,
        "to": str,
        "retain": bool,
        "backup_hash": str,
        "backup_dest": NotRequired[str],
    },
)
InstallEntry = TypedDict(
    "InstallEntry",
    {"op": Literal["install"], "root": NotRequired[str], "item": str, "from": str, "to": str, "staged_hash": str},
)
PreserveEntry = TypedDict(
    "PreserveEntry", {"op": Literal["preserve"], "root": NotRequired[str], "item": str, "from": str, "to": str}
)


# What a deletion read of a copy at its checking name, written before the copy goes to the deletion name `at`: each
# file's hash by its POSIX relative path, or by "" for a copy that is a file, against which the copy is deleted file by
# file and what a deletion stopped partway left is finished (_delete_recorded).
class DeleteEntry(TypedDict):
    op: Literal["delete"]
    root: NotRequired[str]
    item: str
    at: str
    files: dict[str, str]


JournalEntry = BackupEntry | InstallEntry | PreserveEntry | DeleteEntry
# The op that tells the entries apart.
Op = Literal["backup", "install", "preserve", "delete"]


# The presence reads here that read a path they cannot stat or list as nothing there, each with why that is
# the answer it should give.
PRESENCE_ALLOWED = {
    "journaled_runs": "None is its answer for staging runs it cannot read, apart from [] for none, and the report then"
    " says nothing about what is installed",
    "recover_incomplete": "a staging root it cannot list is reported as an ERROR and recovery answers False, that a "
    "run needs inspection, never that none was interrupted",
    "_read_journals": (
        "a journal it cannot stat, or one of another kind, is pending and needs inspection, as one it cannot read "
        "is; none is read as finished"
    ),
}
# The refusals caught beside them, which never reach the user, and the printed ERROR lines whose callers print the step.
STEP_ALLOWED = {
    "keep_backup": "its refusal is caught in the same function, whose warning names the step: move the kept copy out "
    "of the root after checking it",
    "_recovery_failure": "its refusal is never raised: _report prints it in recovery's report, and the run it fails "
    "returns False to _recover_run or recover_incomplete, which print the run's manual steps "
    "(_print_manual_steps) after it",
}
# How recovery's steps for a committed run ended: every backup settled, a step that failed, or an install that failed
# verification, which stops the run before any backup is touched.
Completion = Literal["settled", "unreconciled", "unverified"]


def entry_root(entry: JournalEntry) -> str:
    """The root an entry names, or the skills root for one that names none."""
    return entry.get("root", DEFAULT_ROOT)


def root_directory(paths: Paths, root: str) -> Path:
    return {"claude": paths.dest_dir, "agents": paths.adapter_dest_dir, "claude-agents": paths.agent_dest_dir}[root]


@dataclass
class Journal:
    path: Path
    run_id: str
    entries: list[JournalEntry] = field(default_factory=list)

    def create(self) -> None:
        fsops.make_directories(self.path.parent)
        fsops.write_file(self.path, b"")

    def write(self, entry: JournalEntry) -> None:
        """Append an entry before the change it records. An entry the JSON writer refuses is a DeployError naming
        the journal, raised before that change, which the run's journaled recovery handles."""
        try:
            line = json_writer.dumps(entry, separators=(",", ":"))
        except json_writer.JsonWriteRefused as exc:
            raise DeployError(
                f"ERROR: Cannot write the journal {platform_support.normalize(self.path)}: {exc}", DEBUG_HINT
            ) from exc
        fsops.append_line(self.path, line)
        self.entries.append(entry)

    def backup(self, root: str, item: str, backup_hash: str, retain: bool) -> None:
        prefix = ROOT_PREFIXES[root][0]
        entry: BackupEntry = {
            "op": "backup",
            "root": root,
            "item": item,
            "from": f"{prefix}/{item}",
            "to": f"{prefix}/{transient_name(item)}",
            "retain": retain,
            "backup_hash": backup_hash,
        }
        if root == DEFAULT_ROOT:
            del entry["root"]
        if retain:
            entry["backup_dest"] = f".backups/{self.run_id}/{item}"
        self.write(entry)

    def install(self, root: str, item: str, staged_hash: str) -> None:
        destination, staging = ROOT_PREFIXES[root]
        entry: InstallEntry = {
            "op": "install",
            "root": root,
            "item": item,
            "from": f"{staging}/{item}",
            "to": f"{destination}/{item}",
            "staged_hash": staged_hash,
        }
        if root == DEFAULT_ROOT:
            del entry["root"]
        self.write(entry)

    def preserve(self, root: str, item: str) -> None:
        prefix = ROOT_PREFIXES[root][0]
        self.write(
            {
                "op": "preserve",
                "root": root,
                "item": item,
                "from": f"{prefix}/{transient_name(item)}",
                "to": f".backups/{self.run_id}/{item}",
            }
        )


def valid_entry(entry: object, run_id: str) -> TypeGuard[JournalEntry]:
    if not isinstance(entry, dict):
        return False
    # Every field is read from the file, so its type is checked before a hashed lookup, which a list or an object fails.
    root = entry.get("root", DEFAULT_ROOT)
    if not isinstance(root, str) or root not in ROOT_PREFIXES:
        return False
    destination, staging = ROOT_PREFIXES[root]
    op, item = entry.get("op"), entry.get("item")
    if not isinstance(op, str) or not isinstance(item, str) or not op or not item:
        return False
    if safe_name_problem(item, "journal item") is not None:
        return False
    # The op is read from the file, so an op no entry has is a malformed entry, not a missing handler.
    match op:
        case "backup":
            retain = entry.get("retain")
            if not isinstance(retain, bool):
                return False
            if not hashing.HASH_PATTERN.fullmatch(str(entry.get("backup_hash", ""))):
                return False
            if retain and entry.get("backup_dest") != f".backups/{run_id}/{item}":
                return False
            return (
                entry.get("from") == f"{destination}/{item}"
                and entry.get("to") == f"{destination}/{transient_name(item)}"
            )
        case "install":
            if not hashing.HASH_PATTERN.fullmatch(str(entry.get("staged_hash", ""))):
                return False
            stagings = (staging, *LEGACY_STAGING.get(root, ()))
            origin = entry.get("from")
            return (
                isinstance(origin, str)
                and origin in {f"{label}/{item}" for label in stagings}
                and entry.get("to") == f"{destination}/{item}"
            )
        case "preserve":
            return (
                entry.get("from") == f"{destination}/{transient_name(item)}"
                and entry.get("to") == f".backups/{run_id}/{item}"
            )
        case "delete":
            return _valid_deletion(item, entry.get("at"), entry.get("files"))
        case _:
            return False


def _valid_deletion(item: str, at: object, files: object) -> bool:
    """Whether a delete entry names one of item's deletion names and records each file by a relative path below it."""
    if not isinstance(at, str) or not isinstance(files, dict):
        return False
    name = deletion_name(item)
    if at != name and not (at.startswith(f"{name}.") and SPARE_DELETION_TOKEN.fullmatch(at[len(name) + 1 :])):
        return False
    if not all(isinstance(value, str) and hashing.HASH_PATTERN.fullmatch(value) for value in files.values()):
        return False
    if "" in files:
        return len(files) == 1
    return all(
        isinstance(relative, str) and all(part not in {"", ".", ".."} for part in relative.split("/"))
        for relative in files
    )


BACKUP_PATH_REMEDY = "Replace it with a real directory after verifying its contents, then retry."
# The step a refusal of a backup destination a journal names ends with. Only a rollback prints a refusal's later lines,
# so the run it was rolling back is the user's to reconcile.
RECONCILE_BY_HAND = "Reconcile the run by hand, then rerun with --dry-run."


def _reject_backup_links(io: RecoveryIO, components: tuple[Path, ...], verb: str) -> None:
    for component in components:
        if io.is_link_or_junction(component):
            raise DeployError(
                f"ERROR: Backup path {verb} a symlink or junction: {platform_support.normalize(component)}",
                BACKUP_PATH_REMEDY,
            )


def check_backup_root(paths: Paths, root: str, run_id: str | None = None) -> None:
    """Refuse, creating nothing, a root's .backups that a retained backup could not move into: a symlink, a junction,
    or anything but a directory, and, given the run's ID, a .backups/<run-id> that is already there. A root or a
    .backups that does not exist yet passes, since the run creates it.

    The plan runs it for every root before the first change, so the deployment, and the dry run, refuse such a path
    while the home is unchanged, rather than after the manifest commit, when prepare_backup_destination meets it. Given
    the run's ID, as the deployment gives it under its lock before its first write, it also proves the run can create
    its own folder there; the dry run changes nothing, so it asks refuse_unwritable instead.
    """
    base = root_directory(paths, root)
    backups = base / ".backups"
    _refuse_backup_folder(DISK, base, backups)
    if run_id is None:
        return
    run_backups = backups / run_id
    if file_presence.is_occupied(run_backups):
        raise DeployError(
            f"ERROR: Permanent backup folder for this run already exists: {platform_support.normalize(run_backups)}",
            "Move it out of the deployment root after checking its contents, then retry.",
            see_recovery("Backups"),
        )
    if file_presence.is_directory(base, other_is_absent=True):
        _probe_backup_folder(backups, run_backups)


def _refuse_backup_folder(io: RecoveryIO, base: Path, backups: Path) -> None:
    """Refuse a root or its .backups that is a symlink or junction, and a .backups that is anything but a directory."""
    _reject_backup_links(io, (base, backups), "contains")
    if io.is_occupied(backups) and not io.is_directory(backups, other_is_absent=True):
        raise DeployError(
            f"ERROR: Backup path is not a directory: {platform_support.normalize(backups)}", BACKUP_PATH_REMEDY
        )


def _probe_backup_folder(backups: Path, run_backups: Path) -> None:
    """Create this run's backup folder, a file and a folder in it, as a kept file or folder would be, then remove what
    the probe made, .backups with it when the probe made that too, whether or not it succeeded, so a .backups the run
    cannot write, by its permissions or its owner, is refused before the first change and the home is left as found.

    What changes after the probe, before the run keeps a copy there, is met after the commit by keep_backup."""
    made = [run_backups] if file_presence.is_occupied(backups) else [run_backups, backups]
    try:
        fsops.make_directories(run_backups / PROBE_NAME)
        fsops.write_file(run_backups / f"{PROBE_NAME}.file", b"")
    except OSError as exc:
        raise _not_writable(backups, exc) from exc
    finally:
        for path in made:
            with contextlib.suppress(OSError):
                fsops.remove(path)


# The name of what the probe makes in this run's own backup folder, which no other run, and no item, shares.
PROBE_NAME = ".probe"


def _not_writable(backups: Path, error: OSError) -> DeployError:
    return DeployError(
        f"ERROR: Backup path is not writable: {platform_support.normalize(backups)}: {error.strerror or error}",
        "Give your account write access to it, or replace it with a directory you own, then retry.",
        see_recovery("Backups"),
    )


def prepare_roots(paths: Paths) -> None:
    """Make every root a run writes, and save the empty manifest when there is none, before the run writes its
    journal, so a journal is only ever written beside a manifest (manifest.save_if_missing)."""
    for root in dict.fromkeys(kind.root for kind in KINDS):
        fsops.make_directories(root_directory(paths, root))
    manifest.save_if_missing(paths.manifest_file)


def check_backup_roots(paths: Paths, run_id: str | None = None) -> None:
    """check_backup_root for every root a run writes."""
    for root in ROOT_PREFIXES:
        check_backup_root(paths, root, run_id)


def refuse_unwritable(paths: Paths, changed: Iterable[str]) -> None:
    """Refuse, for the dry run and changing nothing, the first place a run could not write once it holds its lock, with
    the run's own line, which names a file in the folder this names. `changed` names each root whose items the run
    changes, in the plan's order: any other root is written only for its .backups, and the skills root for the
    manifest too, so a read-only one the run leaves alone is not refused. Asked in the order a run writes."""
    bases = {root: root_directory(paths, root) for root in ROOT_PREFIXES}
    there = {root for root, base in bases.items() if file_presence.is_directory(base, other_is_absent=True)}
    for root in ROOT_PREFIXES:
        backups = bases[root] / ".backups"
        refusal = platform_support.refused_write(backups) if root in there else None
        if refusal is not None:
            raise _not_writable(backups, refusal)
    absent = [base for root, base in bases.items() if root not in there]
    for place in (paths.staging_root, *absent, *(bases[root] for root in changed), paths.dest_dir):
        refusal = platform_support.refused_write(place)
        if refusal is not None:
            raise os_error(refusal, FINISH_THE_DEPLOYMENT)


def prepare_backup_destination(io: RecoveryIO, paths: Paths, run_id: str, item: str, root: str) -> Path:
    """Create the only directory a retained backup may move to, rejecting links and escapes, through io."""
    base = root_directory(paths, root)
    for name, context in ((run_id, "journal run ID"), (item, "backup item")):
        problem = safe_name_problem(name, context)
        if problem is not None:
            raise DeployError(problem, RECONCILE_BY_HAND, see_recovery("When recovery fails"))
    # Something else in the folder's place is named as not a directory, never as missing, and a stat that fails reaches
    # the caller with its reason.
    try:
        state = "is missing" if not io.is_directory(base) else None
    except file_presence.NotADirectory:
        state = "is not a directory"
    if state is not None:
        raise DeployError(
            f"ERROR: Deployment destination {state}: {platform_support.normalize(base)}",
            "Put the folder back, or reconcile the run by hand, then rerun with --dry-run.",
            see_recovery("When recovery fails"),
        )
    backups = base / ".backups"
    _refuse_backup_folder(io, base, backups)
    run_backups = backups / run_id
    components = (base, backups, run_backups)

    def reject_links(verb: str) -> None:
        _reject_backup_links(io, components, verb)

    reject_links("contains")
    try:
        io.make_directories(run_backups)
    except OSError as exc:
        raise _not_writable(backups, exc) from exc
    reject_links("became")
    # Compared as the file system holding the root compares names: without regard to case only where it folds.
    base_canonical = platform_support.name_key(io.canonical_directory(base), base)
    parent_canonical = io.canonical_directory(run_backups)
    if not posix_within(platform_support.name_key(parent_canonical, base), base_canonical, strict=True):
        raise DeployError(
            f"ERROR: Backup path resolves outside deployment root: {parent_canonical}",
            BACKUP_PATH_REMEDY,
            see_recovery("Backups"),
        )
    return run_backups / item


UNSAFE_HASH = "unsafe"


def _hash_existing(io: RecoveryIO, path: Path, journaled: str) -> str | None:
    """Hash a recovery target against `journaled`, the hash the run's journal holds for it, as
    hashing.matches_recorded judges it; content containing a link never matches any journaled hash. A target whose
    metadata cannot be read raises its OSError, which fails the run, rather than reading as absent."""
    try:
        return io.hash_present(path, journaled)
    except DeployError as exc:
        io.report([f"  {line}" for line in exc.lines])
        return UNSAFE_HASH


def _digests_existing(io: RecoveryIO, path: Path, journaled: str) -> dict[str, str] | None:
    """What each file of a recovery target holds, as _hash_existing reads it: content containing a link is reported
    and read as None, matching no journaled hash."""
    try:
        return io.digests_present(path, journaled)
    except DeployError as exc:
        io.report([f"  {line}" for line in exc.lines])
        return None


def _unproven(io: RecoveryIO, path: Path, digests: dict[str, str] | None) -> list[str]:
    """What hashing.left_out names in a copy that `digests`, its files as read against the journaled hash, do not: that
    hash counts none of it, so nothing says the run wrote it."""
    return [name for name in io.left_out(path) if name not in (digests or {})]


def _report(io: RecoveryIO, error: DeployError) -> None:
    io.report(error.lines)


# What recovery meets that a retry would meet again, so it fails the step it hit and sends the user to the manual steps:
# an OSError, such as of a file another program holds open; a DeployError, a refusal of what stands on disk; and a
# UnicodeError, a name or text on disk the deployer cannot encode or decode. Anything else is a defect, which stops
# recovery with the report docs/recovery.md gives for an unexpected error.
RECOVERY_FAILURES = (OSError, DeployError, UnicodeError)


def _recovery_failure(run_id: str, path: Path, error: OSError | DeployError | UnicodeError) -> DeployError:
    """A failure recovery expects, named by its run and its path, an OSError's own path when it names one, and by its
    reason: a DeployError's first line, with the lines after it below."""
    more: tuple[str, ...] = ()
    if isinstance(error, OSError):
        where = os.fsdecode(error.filename) if error.filename is not None else path
        reason = error.strerror or str(error)
    elif isinstance(error, DeployError):
        first, *rest = error.lines or (str(error),)
        where, reason = path, first.removeprefix("ERROR: ")
        more = tuple(f"  {line}" for line in rest)
    else:
        where, reason = path, f"{type(error).__name__}: {error}"
    return DeployError(
        f"  ERROR: Recovery of run {run_id} failed at {platform_support.normalize(where)}: {reason}", *more
    )


def _guarded(io: RecoveryIO, run_id: str, path: Path, step: Callable[[], bool]) -> bool:
    """Run one recovery step; a failure RECOVERY_FAILURES names fails only that step, so the steps after it still run.

    Each step checks the tree before it changes anything, so replaying a run whose earlier attempt stopped partway
    reaches the same result; the failed step is left for the next run or for the user.
    """
    try:
        return step()
    except RECOVERY_FAILURES as error:
        _report(io, _recovery_failure(run_id, path, error))
        return False


def _item_path(paths: Paths, entry: JournalEntry, suffix: str = "") -> Path:
    return root_directory(paths, entry_root(entry)) / f"{entry['item']}{suffix}"


def _verify_install(io: RecoveryIO, paths: Paths, entry: InstallEntry) -> bool:
    target = _item_path(paths, entry)
    actual = _hash_existing(io, target, entry["staged_hash"])
    if actual is None and not io.is_occupied(target):
        io.warn(f"Installed destination missing for {entry['item']}")
        return False
    if actual is not None and actual != entry["staged_hash"]:
        io.warn(f"Installed {entry['item']} hash mismatch (expected {entry['staged_hash']}, got {actual})")
        return False
    return True


def backup_unchanged(io: RecoveryIO, paths: Paths, entry: BackupEntry) -> bool:
    """Whether a backup entry's transient backup is gone or still matches the hash the plan recorded for it.

    Only then may a backup the run does not keep be deleted: one that differs was changed after the plan read it, such
    as by an edit just before the move, and is kept as a modified item would have been. A copy whose metadata cannot be
    read raises its OSError, and one hashing refuses its DeployError, for backup_disposition to name as unreadable.
    """
    journaled = entry["backup_hash"]
    return io.hash_present(_item_path(paths, entry, BACKUP_SUFFIX), journaled) in (None, journaled)


# What finalization does with a committed run's transient backup: delete it, keep it, keep it because it holds what
# its hash leaves out ("hold"), or nothing, since it is gone.
Disposition = Literal["delete", "keep", "hold", "gone"]


def backup_disposition(io: RecoveryIO, paths: Paths, entry: BackupEntry) -> tuple[Disposition, str]:
    """What a committed run's finalization does with an entry's transient backup, with why: the reason it could not be
    read for a copy kept as unreadable, the first name hashing.left_out gives for one held, or "".

    It deletes one the run does not keep while it is unchanged and holds nothing its hash leaves out, holds one that
    does hold such a file, since a hash that leaves files out never decides alone that a copy may be deleted, as
    _undo_install holds for what a rollback removes, keeps one that is still there, and does nothing when it is gone.
    A copy whose stat fails, or whose content hashing refuses, such as one holding a link, is kept, never deleted or
    left unreported; the run is committed, so the refusal is its reason, never printed as an error to put right."""
    transient = _item_path(paths, entry, BACKUP_SUFFIX)
    try:
        if not entry["retain"] and backup_unchanged(io, paths, entry):
            held = io.left_out(transient) if io.is_occupied(transient) else ()
            return ("hold", held[0]) if held else ("delete", "")
        return ("keep" if io.is_occupied(transient) else "gone"), ""
    except OSError as error:
        return "keep", error.strerror or str(error)
    except DeployError as refusal:
        return "keep", refusal.lines[0].removeprefix("ERROR: ")


def keep_backup(
    io: RecoveryIO,
    paths: Paths,
    run_id: str,
    entry: BackupEntry,
    before_move: Callable[[], None] | None = None,
    source: Path | None = None,
) -> str | None:
    """Move a committed run's transient backup into .backups/<run-id>/ in its root and return where it went, as that
    root names it, after running before_move, which journals the move. Should the folder not be made, the move fail, or
    something already be there, the copy stays beside its item, a warning says why, and None is returned. `source` is
    where the copy stands when that is not its transient backup name: its checking name, when it changed while the
    deployer was deleting it and could not go back beside its item. The warning names that place, never a deletion
    name, and calls what stands there an empty folder, never a copy, when it holds no file (_holds_no_file), as
    fsops.move's reservation does.

    The run is committed, so its items stay, and no check before the commit covers what changes between it and this
    move. Every one of these ends the same way, after the commit as in recovery: the copy is never deleted, the run
    finishes, and the next deployment of the item refuses until the user moves the copy.
    """
    root, item = entry_root(entry), entry["item"]
    transient = _item_path(paths, entry, BACKUP_SUFFIX) if source is None else source
    kept_at = f".backups/{run_id}/{item}"
    try:
        destination = prepare_backup_destination(io, paths, run_id, item, root)
        if io.is_occupied(destination):
            raise DeployError(f"ERROR: Something is already at {platform_support.normalize(destination)}")
        if before_move is not None:
            before_move()
        io.relocate(transient, destination)
    except (DeployError, OSError) as exc:
        reason = exc.lines[0].removeprefix("ERROR: ") if isinstance(exc, DeployError) else exc.strerror or str(exc)
        if _holds_no_file(io, transient):
            io.warn(
                f"An empty folder was left at {platform_support.normalize(transient)}, since it could not be moved to "
                f"{kept_at}: {reason}. {EMPTY_FOLDER_LEFT}"
            )
        else:
            io.warn(
                f"{item}'s previous copy is kept at {platform_support.normalize(transient)}, since it could not be "
                f"moved to {kept_at}: {reason}. Move it out of the root after checking it. {see_recovery('Backups')}"
            )
        return None
    return kept_at


# What a warning of a folder holding no file says of it, rather than that a copy was kept: what fsops.move's
# reservation of a folder's destination leaves when a kill comes before its rename, which recovery never removes. It
# may be the user's own emptied copy too, so the warning claims neither that it is the deployer's nor that it is safe.
EMPTY_FOLDER_LEFT = "It holds no file. If you did not make it, remove it and rerun."


def _holds_no_file(io: RecoveryIO, path: Path) -> bool:
    """Whether a folder itself, never a link, stands at path holding no file, not even one the hash leaves out, as
    fsops.move's reservation does; a read that fails is no such folder, so the warning names a copy as before."""
    try:
        return (
            not io.is_link_or_junction(path)
            and io.is_directory(path, other_is_absent=True)
            and io.hash_present(path) == hashing.tree_hash({})
            and not io.left_out(path)
        )
    except RECOVERY_FAILURES:
        return False


@dataclass(frozen=True)
class Settled:
    """Each (item, backup destination) kept under .backups, and the (root, item) of each backup that no longer stands
    where the run left it, so the report claims none for it."""

    kept: list[tuple[str, str]]
    gone: frozenset[tuple[str, str]]


def finish_backup(
    io: RecoveryIO, paths: Paths, run_id: str, entry: BackupEntry, before_move: Callable[[], None] | None = None
) -> tuple[Disposition, str | None]:
    """Settle a committed run's transient backup, the one rule finalization and recovery share, and return what
    backup_disposition decided with where the copy was kept, or None when it was not moved under .backups.

    A copy the run does not keep is deleted while it matches the hash the plan recorded and holds nothing the hash
    leaves out. Any other copy is moved to .backups/<run-id>/ by keep_backup, whatever its content: one the run keeps,
    as a forced replacement's, one changed after the plan read it, one holding what the hash leaves out, and one whose
    stat fails. Only once keep_backup says where the copy went does a warning say that a changed, held, or unreadable
    copy was kept there; when it stays beside its item, keep_backup's warning says so.

    The run is committed, so a deletion that fails, such as of a file another program holds open, does not fail it:
    the copy stays beside its item, or what is left of it at its deletion name, named with the reason, as one
    keep_backup cannot move does. A copy is deleted only under its deletion name, so a deletion a kill stopped partway
    is finished by recovery, never read as a change made after the plan, and only once _delete_backup has judged it
    again at its checking name: one that changed there is kept as one that changed before is. A copy an earlier attempt
    left at its checking name is first put back beside its item (_settle_checked_backup), so the decision is always
    read from the copy as it now is. Where that copy cannot go back and is kept under .backups instead, that is the
    place returned: both keep to the same .backups/<run-id>/<item>, which keep_backup never overwrites, so an item
    has at most one.
    """
    item = entry["item"]
    settled = _settle_checked_backup(io, paths, run_id, entry, before_move)
    disposition, why = backup_disposition(io, paths, entry)
    source = None
    if disposition == "delete":
        found = _delete_backup(io, paths, run_id, entry)
        if found is None:
            return disposition, settled
        disposition, why, source = found
    if disposition == "gone":
        return disposition, settled
    kept_at = keep_backup(io, paths, run_id, entry, before_move, source)
    if kept_at is None:
        return disposition, settled
    if disposition == "hold":
        io.warn(
            f"{item}'s previous copy holds {why}, which the deployer's comparison leaves out, so it was kept at "
            f"{kept_at} instead of being deleted."
        )
    elif why:
        io.warn(
            f"Could not tell whether {item}'s previous copy changed after run {run_id} planned it ({why}), "
            f"so it was kept at {kept_at}."
        )
    elif not entry["retain"]:
        io.warn(
            f"{item} changed after run {run_id} planned it, so its previous copy was kept at {kept_at} "
            "instead of being deleted."
        )
    return disposition, kept_at


def _deletion_path(paths: Paths, entry: JournalEntry) -> Path:
    return root_directory(paths, entry_root(entry)) / deletion_name(entry["item"])


def _deletion_leftovers(io: RecoveryIO, deletion: Path) -> list[Path]:
    """What earlier deletions left beside an item: at its deletion name, and at each spare deletion name, which a
    deletion takes while what is at the first stays. Only the deletion name is looked at when the root is not a folder.

    A root that cannot be read or listed is named in a warning with what was found before, so a leftover holds up no
    run: what is left under a name the deployer could not list stays for a later run to finish."""
    root = deletion.parent
    found: list[Path] = []
    try:
        if io.is_occupied(deletion):
            found.append(deletion)
        if not io.is_directory(root, other_is_absent=True):
            return found
        named = io.matching(root, f"{deletion.name}.*")
    except OSError as error:
        io.warn(
            f"Could not look for what is left of copies the deployer was deleting at "
            f"{platform_support.normalize(deletion)}: {error.strerror or error}. {see_recovery('Backups')}"
        )
        return found
    deletion_key = platform_support.name_key(deletion.name, root)
    spares = [
        path
        for path in named
        if spare_deletion_token(platform_support.name_key(path.name, root), deletion_key) is not None
    ]
    return [*found, *spares]


@dataclass(frozen=True)
class _Deleting:
    """Where a run deletes copies of one item: its journal, which records what each deletion read, and the item's
    deletion name in its root."""

    journal_file: Path
    run_id: str
    root: str
    item: str
    deletion: Path


def _deleting(paths: Paths, run_id: str, entry: JournalEntry) -> _Deleting:
    return _Deleting(
        paths.staging_root / run_id / JOURNAL_FILE,
        run_id,
        entry_root(entry),
        entry["item"],
        _deletion_path(paths, entry),
    )


def _record_deletion(io: RecoveryIO, deleting: _Deleting, at: Path, files: dict[str, str]) -> None:
    """Journal what a copy held when it was judged the deployer's own, before it goes to its deletion name `at`.

    The line is appended whole and synced before the rename, so a kill before the rename leaves the copy at its
    checking name, where recovery judges it again, and one after leaves the record of what may be deleted at `at`. An
    append that fails, or a record the JSON writer refuses, raises an OSError, and the copy is not deleted."""
    entry: DeleteEntry = {"op": "delete", "root": deleting.root, "item": deleting.item, "at": at.name, "files": files}
    if deleting.root == DEFAULT_ROOT:
        del entry["root"]
    try:
        line = json_writer.dumps(entry, separators=(",", ":"))
    except json_writer.JsonWriteRefused as exc:
        raise OSError(errno.EINVAL, f"its record cannot be journaled: {exc}", os.fspath(deleting.journal_file)) from exc
    io.record_line(deleting.journal_file, line)


def _deletion_records(io: RecoveryIO, deleting: _Deleting) -> dict[str, dict[str, str]]:
    """The record the run's journal holds of each deletion of the item, by the deletion name's key, the last line
    for a name winning. Only complete lines are read: a cut last line records nothing, so what stands at its name has
    no record and is kept. A journal that cannot be read raises its OSError."""
    root = deleting.deletion.parent
    records: dict[str, dict[str, str]] = {}
    for line in io.recorded_lines(deleting.journal_file):
        entry = state_files.parse_json(line) if line else None
        if (
            valid_entry(entry, deleting.run_id)
            and entry["op"] == "delete"
            and entry_root(entry) == deleting.root
            and entry["item"] == deleting.item
        ):
            records[platform_support.name_key(entry["at"], root)] = entry["files"]
    return records


def _delete_recorded(io: RecoveryIO, at: Path, files: dict[str, str]) -> Path | None:
    """Delete what stands at a deletion name `at` file by file against the record `files` of what the copy held
    when it was judged, and return None once nothing is left there, or the path the deletion stopped at.

    Each file is hashed again just before its unlink, and only one matching its record is unlinked. The walk follows
    no link, takes each folder's files before its subfolders, in name order, and removes each folder once its walk is
    done. It stops, keeping that path and everything not yet deleted, at a file that changed or has no record, as one
    written or added after the judgment has, at a link or anything else that is no file or folder, which the copy did
    not hold when judged, and at a folder something was added to during its walk. A read or an unlink that fails, such
    as of a file another program holds open on Windows, raises its OSError.
    """
    if not io.is_occupied(at):
        return None
    if "" in files:
        if io.is_link_or_junction(at) or io.kind_of(at) != "a file" or io.hash_present(at) != files[""]:
            return at
        io.remove_file(at)
        return None
    return _delete_recorded_folder(io, at, "", files)


def _delete_recorded_folder(io: RecoveryIO, folder: Path, prefix: str, files: dict[str, str]) -> Path | None:
    if io.is_link_or_junction(folder) or io.kind_of(folder) != "a folder":
        return folder
    kinds = {child: "a link" if io.is_link_or_junction(child) else io.kind_of(child) for child in io.listing(folder)}
    for child in sorted(kinds, key=lambda path: (kinds[path] == "a folder", path.name.encode("utf-8"))):
        relative = f"{prefix}{child.name}"
        if kinds[child] == "a folder":
            stopped = _delete_recorded_folder(io, child, f"{relative}/", files)
            if stopped is not None:
                return stopped
        elif kinds[child] == "a file" and relative in files and io.hash_present(child) == files[relative]:
            io.remove_file(child)
        else:
            return child
    try:
        io.remove_empty_folder(folder)
    except OSError:
        added = sorted(io.listing(folder), key=lambda path: path.name.encode("utf-8"))
        if added:
            return added[0]
        raise
    return None


def _stopped_deletion(item: str, at: Path, stopped: Path) -> str:
    """The warning for a deletion _delete_recorded stopped at `stopped`, which names the one step left to the user."""
    shown, kept = platform_support.normalize(stopped), platform_support.normalize(at)
    return (
        f"What is left of a copy of {item} the deployer was deleting stays at {kept}: {shown} changed or was added "
        f"after the deployer last looked at the copy, so it is not deleted. Move {shown} elsewhere if you want it, "
        f"then delete {kept}. {see_recovery('Backups')}"
    )


def _finish_deletion(io: RecoveryIO, deleting: _Deleting) -> None:
    """Finish what deletions stopped partway, by a kill or an error, left at an item's deletion name and its spare
    deletion names, each against the record the run's journal holds of what that copy held (_delete_recorded).

    A leftover with no record, such as one an earlier run left whose journal is gone, or one a release before records
    were journaled left, is kept and named, never deleted unread; so is what a deletion stops at, and what cannot be
    deleted, such as a file another program has open. Each holds up no later run: the caller then deletes its own copy
    under a spare deletion name.
    """
    leftovers = _deletion_leftovers(io, deleting.deletion)
    if not leftovers:
        return
    root = deleting.deletion.parent
    unread = ""
    try:
        records = _deletion_records(io, deleting)
    except OSError as error:
        records, unread = {}, error.strerror or str(error)
    for leftover in leftovers:
        shown = platform_support.normalize(leftover)
        files = records.get(platform_support.name_key(leftover.name, root))
        if files is None:
            why = f"its record cannot be read ({unread})" if unread else "no record of what it held remains"
            io.warn(
                f"What is left of a copy of {deleting.item} the deployer was deleting stays at {shown}: {why}, so it "
                f"is not deleted. Move out of it anything you want to keep, then delete {shown}. "
                f"{see_recovery('Backups')}"
            )
            continue
        try:
            stopped = _delete_recorded(io, leftover, files)
        except OSError as error:
            io.warn(
                f"What is left of a copy the deployer was deleting stays at {shown}: {error.strerror or error}. "
                f"Delete it once nothing holds it open. {see_recovery('Backups')}"
            )
            continue
        if stopped is not None:
            io.warn(_stopped_deletion(deleting.item, leftover, stopped))


def _free_deletion_name(io: RecoveryIO, deletion: Path, item: str) -> Path:
    """The deletion name a copy of item takes now: its deletion name, or, while something an earlier deletion left
    stays there, a spare deletion name nothing stands at."""
    if not io.is_occupied(deletion):
        return deletion
    while True:
        spare = deletion.parent / spare_deletion_name(item, secrets.token_hex(4))
        if not io.is_occupied(spare):
            return spare


def _checking_path(paths: Paths, entry: JournalEntry) -> Path:
    return root_directory(paths, entry_root(entry)) / checking_name(entry["item"])


def _to_deletion_name(io: RecoveryIO, deleting: _Deleting, checking: Path, files: dict[str, str]) -> Path:
    """Journal a copy judged at its checking name the deployer's own, holding `files`, and rename it to a deletion
    name, or a spare one while what an earlier deletion left at the first stays, which is returned. An OSError of the
    record or the rename is raised, with the copy still at its checking name."""
    at = _free_deletion_name(io, deleting.deletion, deleting.item)
    _record_deletion(io, deleting, at, files)
    io.relocate(checking, at)
    return at


def _judged_backup(io: RecoveryIO, checking: Path, backup_hash: str) -> tuple[Disposition, str, dict[str, str]]:
    """What backup_disposition decides for a copy, read again at its checking name: "delete", with what each of its
    files held as that read found it, while it still matches backup_hash and holds nothing the hash leaves out, "hold"
    with the first such name, and "keep" for one that changed, or, with the reason, one that cannot be read."""
    try:
        files = io.digests_present(checking)
        if files is None or hashing.hash_of_digests(files) != backup_hash:
            return "keep", "", {}
        held = io.left_out(checking)
    except OSError as error:
        return "keep", error.strerror or str(error), {}
    except DeployError as refusal:
        return "keep", refusal.lines[0].removeprefix("ERROR: "), {}
    return ("hold", held[0], {}) if held else ("delete", "", files)


def _settle_checked_backup(
    io: RecoveryIO, paths: Paths, run_id: str, entry: BackupEntry, before_move: Callable[[], None] | None
) -> str | None:
    """Put back beside its item a copy an earlier attempt left at the item's checking name, killed after renaming it
    there, so backup_disposition reads it as it now is: one that changed there is kept, never deleted unread. When it
    cannot go back, since something stands at the transient backup name or the move fails, it is kept under .backups
    by keep_backup from where it stands, whose warning names that place should it stay there, and where it was kept is
    returned, else None. A folder holding no file kept there is named as an empty folder left there and never returned,
    so nothing calls it a preserved backup. The run is committed, so a checking name whose stat fails fails nothing: a
    warning names it, and _delete_backup's rename onto it is refused while anything stands there, so the backup is kept
    beside its item rather than judged there."""
    item = entry["item"]
    checking = _checking_path(paths, entry)
    try:
        if not io.is_occupied(checking):
            return None
    except OSError as error:
        io.warn(
            f"Could not tell whether a copy of {item} the deployer was checking stays at "
            f"{platform_support.normalize(checking)}: {error.strerror or error}. Check it, and move it out of the root "
            f"if it is there. {see_recovery('Backups')}"
        )
        return None
    try:
        io.relocate(checking, _item_path(paths, entry, BACKUP_SUFFIX))
    except OSError as error:
        empty = _holds_no_file(io, checking)
        kept_at = keep_backup(io, paths, run_id, entry, before_move, checking)
        if kept_at is not None and empty:
            io.warn(
                f"An empty folder was left at {kept_at}, moved there from {checking_name(item)} since it could not go "
                f"back beside {item}: {error.strerror or error}. {EMPTY_FOLDER_LEFT}"
            )
            # No copy was kept there, so the place is never returned as one.
            return None
        if kept_at is not None:
            io.warn(
                f"A copy of {item} the deployer was checking before deleting it could not go back beside it: "
                f"{error.strerror or error}. It was kept at {kept_at}."
            )
        return kept_at
    return None


def _delete_backup(
    io: RecoveryIO, paths: Paths, run_id: str, entry: BackupEntry
) -> tuple[Disposition, str, Path] | None:
    """Delete a committed run's transient backup that backup_disposition found the run may delete, once it is judged
    again at the item's checking name, where no writer reaching it by its path can change it. Returns None once it is
    settled: deleted, or left where a warning names. Returns the disposition, its reason, and where the copy stands when
    it changed there or holds what the hash leaves out, for finish_backup to keep it from there: back at its transient
    backup name, or, should it not go back, at its checking name.

    A copy proven the run's there is journaled with what each of its files held, then deleted file by file against
    that record under a deletion name (_delete_recorded), so a file written or added after the judgment, through a
    handle opened before the rename, from a working directory inside the copy, or during the deletion, is kept with
    what is left and named.

    The run is committed, so a failure, such as of a file another program holds open, does not fail it: the warning
    names where the copy, or what is left of it, stays, and never a deletion name for a copy not judged the run's.
    """
    item = entry["item"]
    transient = _item_path(paths, entry, BACKUP_SUFFIX)
    checking = _checking_path(paths, entry)
    deleting = _deleting(paths, run_id, entry)
    _finish_deletion(io, deleting)
    try:
        if not io.is_occupied(transient):
            return None
        io.relocate(transient, checking)
    except OSError as error:
        io.warn(
            f"{item}'s previous copy could not be deleted, so it stays at {platform_support.normalize(transient)}: "
            f"{error.strerror or error}. Delete it once nothing holds it open. {see_recovery('Backups')}"
        )
        return None
    disposition, why, files = _judged_backup(io, checking, entry["backup_hash"])
    if disposition != "delete":
        try:
            io.relocate(checking, transient)
        except OSError:
            return disposition, why, checking
        return disposition, why, transient
    try:
        at = _to_deletion_name(io, deleting, checking, files)
    except OSError as error:
        # Back beside its item, where the next deployment of the item refuses until the user deletes it, or, should
        # that fail too, at its checking name, which refuses it the same way: never under a deletion name unjudged.
        stays = transient
        try:
            io.relocate(checking, transient)
        except OSError:
            stays = checking
        io.warn(
            f"{item}'s previous copy could not be deleted, so it stays at {platform_support.normalize(stays)}: "
            f"{error.strerror or error}. Delete it once nothing holds it open. {see_recovery('Backups')}"
        )
        return None
    try:
        stopped = _delete_recorded(io, at, files)
    except OSError as error:
        io.warn(
            f"{item}'s previous copy could not be deleted, so what is left of it stays at "
            f"{platform_support.normalize(at)}: {error.strerror or error}. Delete it once nothing holds it open. "
            f"{see_recovery('Backups')}"
        )
        return None
    if stopped is not None:
        io.warn(_stopped_deletion(item, at, stopped))
    return None


def _finish_backup(io: RecoveryIO, paths: Paths, run_id: str, entry: BackupEntry) -> bool:
    """Settle a committed run's transient backup through finish_backup, or, for a kept one already gone, check the copy
    an earlier attempt moved to .backups/<run-id>/."""
    item = entry["item"]
    disposition, kept_at = finish_backup(io, paths, run_id, entry)
    if kept_at is not None:
        io.say(f"  Preserved backup: {item} -> {kept_at}")
    if disposition != "gone":
        return True
    # Only a kept backup gets here: one the run did not keep and that is gone has nothing left to delete. A kept copy is
    # kept whatever its content, so the one an earlier attempt moved is not judged by its hash: a retry after that move
    # completes as the attempt itself would have. What stands in its place is judged as the copy the run moved could
    # be, though: a real folder or file, as the item the run installed in its place is, reached through no link.
    base = root_directory(paths, entry_root(entry))
    destination = base / ".backups" / run_id / item
    kept_at = f".backups/{run_id}/{item}"
    if any(io.is_link_or_junction(path) for path in (destination.parent.parent, destination.parent)):
        io.warn(
            f"The kept backup of {item} at {kept_at} sits under a symlink or junction, so it is not the copy run "
            f"{run_id} kept"
        )
        return False
    if io.is_link_or_junction(destination):
        io.warn(
            f"The kept backup of {item} at {kept_at} is a symlink or junction, so it is not the copy run {run_id} kept"
        )
        return False
    found = io.kind_of(destination)
    if found == "nothing":
        io.warn(f"Cannot find backup for {item}")
        return False
    # A retained backup is written only by a replacement, which installs the item, so the installed copy is the kind
    # the run replaced.
    expected = io.kind_of(_item_path(paths, entry))
    if found != expected:
        io.warn(
            f"The kept backup of {item} at {kept_at} is {found}, not {expected} as {item} is, so it is not the copy "
            f"run {run_id} kept"
        )
        return False
    return True


def _complete_committed(io: RecoveryIO, paths: Paths, run_id: str, entries: list[JournalEntry]) -> Completion:
    """Verify each install a committed run made, then settle its backups, and say how that ended.

    An install that fails verification stops the run before any backup is touched. Its caller says so: recovery prints
    that it retains every backup and the journal (_recover_run), which a dry run, retaining nothing, does not.
    """
    io.say(f"Recovering committed run {run_id} (completing finalization)...")
    reconciled = True
    for entry in entries:
        if entry["op"] == "install":
            step = functools.partial(_verify_install, io, paths, entry)
            reconciled = _guarded(io, run_id, _item_path(paths, entry), step) and reconciled
    if not reconciled:
        return "unverified"
    for entry in entries:
        if entry["op"] == "backup":
            step = functools.partial(_finish_backup, io, paths, run_id, entry)
            reconciled = _guarded(io, run_id, _item_path(paths, entry, BACKUP_SUFFIX), step) and reconciled
    return "settled" if reconciled else "unreconciled"


def _is_put_back(
    io: RecoveryIO, target: Path, transient: Path, actual: str, staged_hash: str, backup_hash: str
) -> bool:
    """Whether the copy at target, whose hash against the run's own is `actual`, is to be kept as the replaced copy an
    earlier rollback put back, or as one neither hash proves the run's, as _undo_install says.

    With no transient backup beside it, it is read again against the replaced copy's hash: a copy can match both hashes
    while they differ, when one of them counts a `.DS_Store` it holds."""
    if io.is_occupied(transient):
        return actual == backup_hash == staged_hash and _hash_existing(io, transient, backup_hash) != backup_hash
    if actual in (backup_hash, UNSAFE_HASH):
        return actual == backup_hash
    return _hash_existing(io, target, backup_hash) == backup_hash


def _undo_install(io: RecoveryIO, paths: Paths, run_id: str, entry: InstallEntry, backup_hash: str | None) -> bool:
    """Remove what the run installed; backup_hash is the hash of the copy it replaced, if it replaced one.

    A copy an earlier attempt left at the item's checking name, killed while judging it there, is first put back at
    the item's path, so the steps below judge it as they judge any copy there; with something standing at the path,
    the step stops naming both, and nothing is moved or deleted. Nothing is ever deleted from the checking name unread.

    A copy that matches the replaced copy's hash, with no transient backup beside it, is one an earlier rollback put
    back, and is kept. That is tested before the staged hash, since an adopted item, or one force-replaced with a copy
    equal to the render, records one hash for both: a replay of its finished rollback would otherwise take the restored
    copy for the run's own and delete it. Where the two hashes are one, the copy is proven the run's only while the
    replaced copy itself stands at the transient backup name, matching its hash, and only then is it deleted. A copy
    matching both hashes is kept when nothing stands there, since its backup is gone by other hands, and when what
    stands there is not the replaced copy, such as a link, an item of another kind, or other content, which the backup
    step then refuses beside it; either way the copy holds what the copy the run replaced held, by the hash.

    A copy that matches the hash the run recorded is deleted only while it holds nothing that hash leaves out
    (hashing.left_out, but for a `.DS_Store` the recorded hash counts, as hashing.journaled_digests reads it): a hash
    that leaves files out never decides alone that a copy may be deleted, so one holding such a file, a `.pyc` written
    into it or a sidecar macOS wrote beside one of its files, is kept where it stands and the step fails, naming each
    such file and `__pycache__` folder, so one removal of what it names lets the next recovery roll the run back, or
    the user reconciles it by hand. A failed look at what it holds fails the step the same way, through _guarded. The
    copy is then judged again at its checking name (_delete_checked), where nothing that reaches it by its path can
    write, and only a copy proven the run's there is deleted.
    """
    item = entry["item"]
    target = _item_path(paths, entry)
    checking = _checking_path(paths, entry)
    deleting = _deleting(paths, run_id, entry)
    if io.is_occupied(checking):
        if io.is_occupied(target):
            io.warn(f"Both {item} and {checking_name(item)} exist during rollback")
            return False
        io.relocate(checking, target)
    actual = _hash_existing(io, target, entry["staged_hash"])
    if actual is None:
        if io.is_occupied(target):
            io.warn(f"Unexpected state for {item} during rollback")
            return False
        # A kill partway through deleting the copy left the rest of it at its deletion name.
        _finish_deletion(io, deleting)
        return True
    transient = _item_path(paths, entry, BACKUP_SUFFIX)
    if backup_hash is not None and _is_put_back(io, target, transient, actual, entry["staged_hash"], backup_hash):
        # An earlier rollback already put the replaced copy back, perhaps after its deletion of the copy the run
        # installed failed partway and left the rest of it under a deletion name; or, with the two hashes one, what
        # stands at the transient name is not the replaced copy, so neither hash proves this copy the run's. Tested
        # first: see the docstring.
        _finish_deletion(io, deleting)
        return True
    if actual == entry["staged_hash"]:
        held = _unproven(io, target, _digests_existing(io, target, entry["staged_hash"]))
        if held:
            io.warn(
                f"Cannot rollback install of {item}: it holds {listed_names(held, line=str)}, which the deployer's "
                "comparison leaves out"
            )
            return False
        return _delete_checked(io, target, checking, deleting, entry)
    io.warn(f"Cannot rollback install of {item} (hash mismatch)")
    return False


def _delete_checked(io: RecoveryIO, target: Path, checking: Path, deleting: _Deleting, entry: InstallEntry) -> bool:
    """Delete a copy the run installed, found unchanged at its path, once it is judged again at its checking name.

    The rename takes the copy out of reach of every writer that finds it by its path, an editor, Python's bytecode
    writer, or macOS writing a sidecar, so a write landing between the look at the path and the rename is seen here. A
    copy still matching the staged hash and holding nothing the hash leaves out is journaled with what each of its files
    held, goes to a deletion name, and is deleted there file by file against that record (_delete_recorded), so a file
    written or added after the judgment, through a handle opened before the rename, from a working directory inside the
    copy, or during the deletion, is kept with what is left and named; the rollback still succeeds, since nothing the
    run installed stays at the item's path. Any other is put back at its path and the step fails with the line a copy
    changed after the install gives; should something have taken the path meanwhile, it stays at the checking name and
    the step stops naming both, for the next recovery or the user. A look that fails puts the copy back the same way and
    raises its error for _guarded; should the put-back fail too, the copy stays at the checking name, where the next
    recovery puts it back first. A kill at any point leaves the copy at its path, at its checking name, or, once proven,
    under a deletion name, which _finish_deletion completes against the record.
    """
    item = entry["item"]
    _finish_deletion(io, deleting)
    io.relocate(target, checking)
    try:
        files = _digests_existing(io, checking, entry["staged_hash"])
        actual = None if files is None else hashing.hash_of_digests(files)
        held = _unproven(io, checking, files) if actual == entry["staged_hash"] else []
    except RECOVERY_FAILURES:
        with contextlib.suppress(OSError):
            io.relocate(checking, target)
        raise
    if files is not None and actual == entry["staged_hash"] and not held:
        at = _to_deletion_name(io, deleting, checking, files)
        stopped = _delete_recorded(io, at, files)
        if stopped is not None:
            io.warn(_stopped_deletion(item, at, stopped))
        return True
    try:
        io.relocate(checking, target)
    except FileExistsError:
        io.warn(f"Both {item} and {checking_name(item)} exist during rollback")
        return False
    if held:
        io.warn(
            f"Cannot rollback install of {item}: it holds {listed_names(held, line=str)}, which the deployer's "
            "comparison leaves out"
        )
    else:
        io.warn(f"Cannot rollback install of {item} (hash mismatch)")
    return False


def _restore_backup(io: RecoveryIO, paths: Paths, entry: BackupEntry) -> bool:
    """Put the copy the run replaced back at its item's path.

    Not while a copy the run installed stands at the item's checking name, where a rollback that could neither delete
    it nor put it back left it: the path is free only because that copy is away from it, and the next recovery puts it
    back and judges it first, as _undo_install says, so the step stops and leaves the backup where it is.
    """
    item = entry["item"]
    target = _item_path(paths, entry)
    transient = _item_path(paths, entry, BACKUP_SUFFIX)
    transient_exists = io.is_occupied(transient)
    target_exists = io.is_occupied(target)
    if transient_exists and not target_exists and io.is_occupied(_checking_path(paths, entry)):
        io.warn(f"Cannot restore {item} while {checking_name(item)} exists during rollback")
        return False
    if transient_exists and not target_exists:
        if _hash_existing(io, transient, entry["backup_hash"]) != entry["backup_hash"]:
            io.warn(f"Backup hash mismatch for {item} during rollback")
            return False
        # A move that fails, such as of a backup another program holds open, reaches _guarded, which names the path.
        io.relocate(transient, target)
        return True
    if transient_exists and target_exists:
        io.warn(f"Both {item} and {transient_name(item)} exist during rollback")
        return False
    if not transient_exists and not target_exists:
        io.warn(f"Both {item} and backup are missing during rollback")
        return False
    return True


def _undo_preserve(io: RecoveryIO, paths: Paths, run_id: str, entry: PreserveEntry) -> bool:
    """Move a backup the run had already preserved back beside its item, so the backup entry can restore it."""
    try:
        destination = prepare_backup_destination(io, paths, run_id, entry["item"], entry_root(entry))
    except DeployError as exc:
        _report(io, exc)
        return False
    transient = _item_path(paths, entry, BACKUP_SUFFIX)
    if io.is_occupied(destination) and not io.is_occupied(transient):
        io.relocate(destination, transient)
    return True


def _roll_back(io: RecoveryIO, paths: Paths, run_id: str, entries: list[JournalEntry]) -> bool:
    io.say(f"Recovering uncommitted run {run_id} (rolling back)...")
    reconciled = True
    replaced = {
        (entry_root(entry), entry["item"]): entry["backup_hash"] for entry in entries if entry["op"] == "backup"
    }
    for entry in reversed(entries):
        step: Callable[[], bool]
        match entry["op"]:
            case "install":
                backup_hash = replaced.get((entry_root(entry), entry["item"]))
                step = functools.partial(_undo_install, io, paths, run_id, entry, backup_hash)
            case "backup":
                step = functools.partial(_restore_backup, io, paths, entry)
            case "preserve":
                step = functools.partial(_undo_preserve, io, paths, run_id, entry)
            case "delete":
                # A deletion's record, which the steps that delete read; it changes nothing to undo.
                continue
            case _:
                assert_never(entry["op"])
        reconciled = _guarded(io, run_id, _item_path(paths, entry), step) and reconciled
    return reconciled


def _print_manual_steps(run_dir: Path, run_id: str, committed_run: str | None) -> None:
    """Say what a reconciled run looks like, since only the user can decide what an unexpected file is.

    committed_run is the run the manifest records as committed, as _committed_run_id answers: None, a manifest that is
    missing or cannot be read, decides nothing, so the steps then say so rather than guess either way.
    """
    if committed_run is None:
        state = (
            f"  Whether run {run_id} was committed cannot be told, since the manifest is missing or cannot be read: "
            "put the manifest back and rerun, or, if you know the run was committed, keep the copies it installed, "
            "and if it was not, put back the copies it replaced."
        )
    elif committed_run == run_id:
        state = f"  Run {run_id} was committed to the manifest, so keep the copies it installed."
    else:
        state = f"  Run {run_id} was not committed to the manifest, so put back the copies it replaced."
    print(
        f"{state} A replaced copy sits beside its item as {transient_name('<name>')}; a retained backup is under "
        f".backups/{run_id}/ in the same root. A copy the deployer was checking before deleting it sits beside its "
        f"item as {checking_name('<name>')}: compare it with the item, keep whichever copy you want, and move the "
        "other out of the root.",
        file=sys.stderr,
    )
    print(
        f"  When no {BACKUP_SUFFIX} or {CHECKING_SUFFIX} remains, delete {platform_support.normalize(run_dir)} and "
        "rerun with --dry-run. "
        f"{see_recovery('When recovery fails')}",
        file=sys.stderr,
    )


def _committed_run_id(paths: Paths, *, replaced: bool = False) -> str | None:
    """The run the manifest records as committed, "" when none, or None when the manifest cannot be trusted.

    It is read through the validated loader: a manifest the deployment would refuse decides no recovery either. A
    missing manifest decides none too: a run saves the manifest before it writes its journal, so a journal beside no
    manifest means the manifest was moved or lost, and whether its run was committed cannot be told. The dry run,
    which holds no lock, passes `replaced`, so a replace's moment is waited out rather than read as no manifest.
    """
    try:
        if not state_files.is_present(
            paths.manifest_file, "The manifest", *manifest.MANIFEST_REMEDY, replaced=replaced
        ):
            return None
        return manifest.load(paths.manifest_file, replaced=replaced).last_run_id()
    except DeployError:
        return None


def new_run_id(paths: Paths) -> str:
    """This run's ID: the time it starts, in UTC to the second, and a random token, drawn again while it is the ID of
    the run the manifest records as committed, or names a staging folder or a root's .backups/<run-id> folder an
    earlier run left.

    Recovery reads a run as committed when its ID is the manifest's last_run_id, so a run that drew the last committed
    run's ID, as two runs starting in the same second can, would be completed rather than rolled back when it failed
    before its own commit. Drawn under the lock and after recovery, before the run writes anything, it names no record
    an earlier run left, so the manifest names it only once it commits. UTC, like deployed_at, so run IDs sort in the
    order the runs started, across time zones and daylight saving.
    """
    committed = _committed_run_id(paths)
    while True:
        run_id = f"{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-{secrets.token_hex(2)}"
        if run_id != committed and not _run_id_left(paths, run_id):
            return run_id


def _run_id_left(paths: Paths, run_id: str) -> bool:
    """Whether a staging folder or a root's kept-backup folder an earlier run left is named run_id. A path whose stat
    fails raises its OSError, which fails the run before it writes anything."""
    folders = [paths.staging_root, *(root_directory(paths, root) / ".backups" for root in ROOT_PREFIXES)]
    return any(file_presence.is_occupied(folder / run_id) for folder in folders)


def check_manifest_beside_runs(paths: Paths, *, replaced: bool = False) -> None:
    """Refuse, before recovery and changing nothing, a run's journal beside no manifest, by the deployment and the dry
    run alike: recovery could only guess whether the run was committed, and rolling back a committed run, or
    completing one that was not, leaves the items and the manifest disagreeing. The dry run, which holds no lock,
    passes `replaced`, so a replace's moment is waited out rather than read as no manifest."""
    if state_files.is_present(paths.manifest_file, "The manifest", *manifest.MANIFEST_REMEDY, replaced=replaced):
        return
    pending = parsed_runs(paths)
    if not pending:
        return
    run_id = pending[0][0]
    raise DeployError(
        f"ERROR: The manifest {platform_support.normalize(paths.manifest_file)} is missing, but run {run_id}'s journal "
        "remains, so whether that run was committed cannot be told.",
        "Put back the manifest you moved, if you did. Otherwise reconcile the run by hand, then rerun with --dry-run: "
        "a run an earlier release left unfinished on a first deployment was not committed.",
        see_recovery("When recovery fails"),
    )


@dataclass
class Entries:
    """A journal as recovery reads it.

    entries are the valid lines up to the first malformed one, which is malformed (None when every line is valid).
    torn is a last line with no newline, set aside when every line before it is valid. Journal.write appends each
    entry in full, newline included, before the change it records, so a line without its newline was cut off by the
    interruption before that change began, and dropping it loses nothing. Anywhere else, a bad line stops recovery.
    """

    entries: list[JournalEntry]
    malformed: str | None = None
    torn: str | None = None


def _read_entries(journal_file: Path, run_id: str) -> Entries:
    lines = journal_file.read_text(encoding="utf-8", errors="replace").split("\n")
    torn = lines.pop()  # the text after the last newline, empty when the journal ends with one
    entries: list[JournalEntry] = []
    for line in lines:
        if not line:
            continue
        entry = state_files.parse_json(line)
        if not valid_entry(entry, run_id):
            return Entries(entries, malformed=line)
        entries.append(entry)
    return Entries(entries, torn=torn or None)


def clear_run(run_dir: Path) -> None:
    """Delete a reconciled run's journal, then the rest of its staging folder.

    A journal that cannot be deleted raises its OSError, which fails the run: one left behind would be replayed after a
    later commit, as a run that was not committed. The rest holds no record, so a folder that cannot be deleted, such as
    one holding a file another program has open, is left, named with the reason, and the next deployment's recovery
    deletes it as a run with no journal.
    """
    fsops.remove(run_dir / JOURNAL_FILE)
    _remove_leftover_run(run_dir)


def _remove_leftover_run(run_dir: Path) -> None:
    """Delete a staging folder that holds no journal, or say why it stays, since nothing is left in it to recover."""
    try:
        fsops.remove(run_dir)
    except OSError as error:
        DISK.warn(
            f"Could not delete the staging folder {platform_support.normalize(run_dir)}: {error.strerror or error}. "
            "It holds no journal, so the next deployment deletes it."
        )


def _recover_run(paths: Paths, run_dir: Path) -> bool:
    """Reconcile one interrupted run; return False when it needs manual inspection."""
    if platform_support.is_link_or_junction(run_dir):
        print(
            "  ERROR: Staging run is a symlink or junction and was "
            f"not replayed: {platform_support.normalize(run_dir)}",
            file=sys.stderr,
        )
        # The deployer never makes a link here, so what it points to is the user's to judge, never recovery's.
        print(
            "  Check what the link points to, remove the link, and reconcile the run by hand if what it pointed to "
            f"held a journal. {see_recovery('When recovery fails')}",
            file=sys.stderr,
        )
        return False
    journal_file = run_dir / JOURNAL_FILE
    # A journal whose stat fails raises here, failing the run, so a run is never deleted with a journal it could not
    # read.
    if not file_presence.is_occupied(journal_file):
        _remove_leftover_run(run_dir)
        return True
    run_id = run_dir.name
    committed = _committed_run_id(paths)
    if committed is None:
        print(
            f"  ERROR: The manifest is missing or cannot be read, so recovery cannot tell whether run {run_id} was "
            "committed.",
            file=sys.stderr,
        )
        _print_manual_steps(run_dir, run_id, committed)
        return False
    try:
        is_journal = file_presence.is_present(journal_file)
    except file_presence.NotAFile:
        is_journal = False
    if not is_journal:
        # A directory or anything else in the journal's place is no journal recovery can read, and deleting the run
        # with it could delete what the run moved aside, so it is kept for the user like a malformed line.
        print(
            f"  ERROR: Run {run_id}'s journal is not a file. Retaining {platform_support.normalize(run_dir)} "
            "for manual inspection.",
            file=sys.stderr,
        )
        _print_manual_steps(run_dir, run_id, committed)
        return False
    read = _read_entries(journal_file, run_id)
    entries, malformed = read.entries, read.malformed
    if read.torn is not None:
        DISK.warn(
            f"Dropped the unterminated last line of run {run_id}'s journal; the run stopped while writing it, "
            f"before the change it records: {read.torn}"
        )
    if malformed is not None:
        print(f"  ERROR: Malformed journal entry in run {run_id}: {malformed}", file=sys.stderr)
        print(
            f"  ERROR: Journal validation failed. Retaining {platform_support.normalize(journal_file)} "
            "for manual inspection.",
            file=sys.stderr,
        )
        _print_manual_steps(run_dir, run_id, committed)
        return False
    if read.torn is not None:
        # A deletion's record is appended as a line of its own, which the cut line would otherwise run into.
        content = journal_file.read_bytes()
        fsops.write_atomic(journal_file, content[: content.rfind(b"\n") + 1])
    if not entries:
        clear_run(run_dir)
        return True
    completion: Completion = "settled"
    if committed == run_id:
        completion = _complete_committed(DISK, paths, run_id, entries)
    elif not _roll_back(DISK, paths, run_id, entries):
        completion = "unreconciled"
    # Each branch prints its own lines, so each stop is read where it is printed, beside the return that makes it.
    if completion == "unverified":
        print("  ERROR: Install verification failed. Retaining all backups and journal.", file=sys.stderr)
        print(
            "  ERROR: Recovery has unreconciled entries. Journal retained at: "
            f"{platform_support.normalize(journal_file)}",
            file=sys.stderr,
        )
        _print_manual_steps(run_dir, run_id, committed)
        return False
    if completion == "unreconciled":
        print(
            "  ERROR: Recovery has unreconciled entries. Journal retained at: "
            f"{platform_support.normalize(journal_file)}",
            file=sys.stderr,
        )
        _print_manual_steps(run_dir, run_id, committed)
        return False
    clear_run(run_dir)
    print("  Recovery complete.")
    return True


def _run_folders(paths: Paths) -> list[Path]:
    """The folders in the staging root, by name: anything else there is no run, and an entry whose stat fails raises
    its OSError rather than reading as no run."""
    return [
        path
        for path in sorted(paths.staging_root.iterdir(), key=platform_support.path_order)
        if file_presence.is_directory(path, other_is_absent=True)
    ]


def _listed_run_folders(paths: Paths) -> list[Path]:
    """The run folders, none when the staging root is absent, refusing a listing that fails by name."""
    try:
        if not file_presence.is_directory(paths.staging_root):
            return []
        return _run_folders(paths)
    except OSError as error:
        raise DeployError(
            f"ERROR: Cannot list the staging runs in {platform_support.normalize(paths.staging_root)}: "
            f"{error.strerror or error}",
            see_recovery("When recovery fails"),
        ) from error


def run_folder_names(paths: Paths) -> frozenset[str]:
    """The names of the run folders, as pending_runs lists them before it leaves out a run with no journal entries:
    none when the staging root is absent, and a listing that fails refused by name. The dry run compares the names
    before and after it reads the home, since a deployment starting or finishing meanwhile adds or removes one."""
    return frozenset(path.name for path in _listed_run_folders(paths))


@dataclass(frozen=True)
class DryRunBaseline:
    """What the dry run found before its preview, which a deployment that runs meanwhile changes: the digest of the
    manifest that decided which checkout owns the source, its first read, and the run folders."""

    manifest_digest: str | None
    run_folders: frozenset[str]


def dry_run_baseline(paths: Paths, owner_read: manifest.Manifest) -> DryRunBaseline:
    """The manifest the dry run first read, `owner_read`, by its digest, and the run folders there now. Take it before
    the dry run judges any run folder, or refuse_a_deployment_meanwhile misses one added since that judgment."""
    return DryRunBaseline(owner_read.digest, run_folder_names(paths))


def refuse_a_deployment_meanwhile(paths: Paths, baseline: DryRunBaseline) -> None:
    """Refuse the dry run when a deployment ran while it read the home, once its last read is done: one holding the
    lock now, tried once with no wait; a manifest other than its first read, the one that decided which checkout owns
    the source, as a deployment that committed after that read leaves, whichever of the dry run's later reads it fell
    between, since each commit records its own run; or run folders other than the ones it found, as one that started
    or finished leaves. A deployment replaces the manifest only under the lock, so a replace in flight is refused by
    the lock first."""
    if (
        lock.held_now(paths)
        or manifest.current_digest(paths.manifest_file) != baseline.manifest_digest
        or run_folder_names(paths) != baseline.run_folders
    ):
        raise DeployError(
            "ERROR: A deployment ran while this dry run read the home, so this dry run cannot say what the next "
            "deployment does.",
            "Rerun the dry run once no deployment is running.",
            see_recovery("The deployment lock"),
        )


@contextlib.contextmanager
def unless_a_deployment_ran(paths: Paths, baseline: DryRunBaseline) -> Iterator[None]:
    """Report a deployment that ran meanwhile in place of a refusal the dry run met in the home it was changing, whose
    advice, such as to remove a transient backup, may destroy the only copy of an item. A second look that fails is
    reported in its place too."""
    try:
        yield
    except (DeployError, OSError):
        refuse_a_deployment_meanwhile(paths, baseline)
        raise


def _read_journals(paths: Paths, decided: bool) -> list[tuple[str, Entries | None]]:
    """Each run folder that holds a journal, with the journal the next deployment's recovery will replay, or None where
    it stops at the run's journal and the user must reconcile the run by hand, as at every one when the manifest cannot
    decide whether a run was committed (decided is false). Changes nothing."""
    run_dirs = _listed_run_folders(paths)
    journals: list[tuple[str, Entries | None]] = []
    for run_dir in run_dirs:
        if platform_support.is_link_or_junction(run_dir):
            journals.append((run_dir.name, None))
            continue
        journal_file = run_dir / JOURNAL_FILE
        try:
            journaled = file_presence.is_occupied(journal_file)
        except OSError:
            journals.append((run_dir.name, None))
            continue
        if not journaled:
            continue
        if not decided:
            journals.append((run_dir.name, None))
            continue
        if not journal_file.is_file():
            journals.append((run_dir.name, None))
            continue
        try:
            read = _read_entries(journal_file, run_dir.name)
        except OSError:
            journals.append((run_dir.name, None))
            continue
        journals.append((run_dir.name, None if read.malformed is not None else read))
    return journals


def parsed_runs(paths: Paths) -> list[tuple[str, bool]]:
    """Each interrupted run the next deployment's recovery will meet, with whether it can replay the run's journal:
    the journal's own verdict, before any step judges what stands on disk. A run that recorded no change is left out,
    since recovery only deletes it. Changes nothing."""
    decided = _committed_run_id(paths) is not None
    return [
        (run_id, read is not None) for run_id, read in _read_journals(paths, decided) if read is None or read.entries
    ]


@dataclass(frozen=True)
class PendingRun:
    """An interrupted run the next deployment will reconcile, whether its recovery will do so without the user, the
    WARNING and ERROR lines its steps print, as recovery prints them, which a run recovery reconciles can carry too,
    and, when the preview met a read it cannot answer as the disk would in this run or a run before it, why the dry
    run cannot tell whether recovery will reconcile it; such a run is not recoverable and carries no lines."""

    run_id: str
    recoverable: bool
    lines: tuple[str, ...] = ()
    cannot_tell: str | None = None


def _unwritable_run(paths: Paths, run_id: str) -> tuple[str, ...]:
    """The lines of a recovery that stops at the run's own folder because this account cannot write in it, or none."""
    run_dir = paths.staging_root / run_id
    refusal = platform_support.refused_write(run_dir)
    return () if refusal is None else _recovery_failure(run_id, run_dir, refusal).lines


def pending_runs(paths: Paths, *, replaced: bool = False) -> list[PendingRun]:
    """Each interrupted run the next deployment will reconcile, with whether it can do so without the user.

    Changes nothing, for --dry-run. A run whose journal recovery can replay is judged by recovery's own steps, in
    recovery's order, against a PreviewIO, which answers each read as the disk would stand after the steps before it
    and records their writes and lines instead of making them. One preview serves every run, as one recovery does,
    and a run's steps go on past one that stops, as _guarded's do, so a run is recoverable only when every step
    reconciles. A run whose steps meet a read the preview cannot answer as the disk would is one the dry run cannot tell
    about, and so is every run after it whose journal recovery can replay, since each is judged on the tree that run's
    recovery leaves. A run whose own folder this account cannot write in is one recovery stops on, naming the journal
    there where the line here names the folder. A run that recorded no change is listed only then. The dry run passes
    `replaced`, as for check_manifest_beside_runs.
    """
    committed = _committed_run_id(paths, replaced=replaced)
    preview = PreviewIO()
    pending: list[PendingRun] = []
    untold: str | None = None  # the first run the dry run cannot tell about
    for run_id, read in _read_journals(paths, committed is not None):
        if read is None:
            pending.append(PendingRun(run_id, recoverable=False))
            continue
        entries, unwritable = read.entries, _unwritable_run(paths, run_id)
        # Recovery drops a cut last line before the first step, and deletes the journal after the last.
        if unwritable and (read.torn is not None or not entries):
            pending.append(PendingRun(run_id, recoverable=False, lines=unwritable))
            continue
        if not entries:
            continue
        if untold is not None:
            reason = f"recovery of run {untold} comes first, and the dry run cannot tell what it leaves"
            pending.append(PendingRun(run_id, recoverable=False, cannot_tell=reason))
            continue
        before = len(preview.lines)
        if committed == run_id:
            recoverable = _complete_committed(preview, paths, run_id, entries) == "settled"
        else:
            recoverable = _roll_back(preview, paths, run_id, entries)
        if preview.cannot_tell is not None:
            untold = run_id
            pending.append(PendingRun(run_id, recoverable=False, cannot_tell=preview.cannot_tell))
            continue
        if recoverable:
            preview.report(unwritable)
        pending.append(PendingRun(run_id, recoverable and not unwritable, tuple(preview.lines[before:])))
    return pending


def journaled_runs(paths: Paths) -> list[tuple[str, bool]] | None:
    """Each run whose journal is still on disk, with whether the manifest records it as committed.

    Changes nothing, for the report after recovery stops; recovery decides the same way, by the manifest's last run ID.
    None when the manifest or the staging runs cannot be read, so the report then says nothing about what is installed.
    """
    committed = _committed_run_id(paths)
    if committed is None:
        return None
    try:
        if not file_presence.is_directory(paths.staging_root):
            return []
        run_dirs = [
            path
            for path in sorted(paths.staging_root.iterdir(), key=platform_support.path_order)
            if file_presence.is_occupied(path / JOURNAL_FILE)
        ]
    except OSError:
        return None
    return [(run_dir.name, run_dir.name == committed) for run_dir in run_dirs]


def recover_incomplete(paths: Paths) -> bool:
    """Reconcile every interrupted run; return False when any run needs manual inspection.

    A failure RECOVERY_FAILURES names, such as a file another program holds open, fails the run it hit, and recovery
    moves on to the next run, so one held file neither hides the state of the others nor prints a traceback in place of
    the guidance.
    """
    try:
        # Anything but a folder at the staging root is unexpected state, refused as one it cannot list.
        if not file_presence.is_directory(paths.staging_root):
            return True
        run_dirs = _run_folders(paths)
    # Only OSError, unlike the catch around each run below: listing and stat decode no name and read no file, and
    # refuse nothing, so neither a DeployError nor a UnicodeError can come from them. A name not valid in the file
    # system's encoding arrives as a surrogate escape on Linux, and Windows names are UTF-16, so it reaches the run it
    # names, whose catch handles what it raises.
    except OSError as error:
        print(
            f"  ERROR: Cannot list the staging runs in {platform_support.normalize(paths.staging_root)}: "
            f"{error.strerror or error}",
            file=sys.stderr,
        )
        print(f"  {see_recovery('When recovery fails')}", file=sys.stderr)
        return False
    succeeded = True
    for run_dir in run_dirs:
        try:
            recovered = _recover_run(paths, run_dir)
        except RECOVERY_FAILURES as error:
            _report(DISK, _recovery_failure(run_dir.name, run_dir, error))
            _print_manual_steps(run_dir, run_dir.name, _committed_run_id(paths))
            recovered = False
        succeeded = recovered and succeeded
    return succeeded
