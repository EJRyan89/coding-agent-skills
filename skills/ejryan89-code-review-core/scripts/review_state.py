"""Versioned per-repository mutable review state."""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import calendar_date
from atomic_file import is_read_only, refuse_unwritable, replaced_file
from executable_locator import absolute_home
from review_config import validate_repository_identity
from review_io import ResourceLock, atomic_write_json, in_the_way, locks_folder, read_json, record_present
from skill_roots import skills_directory_holding
from typed_fields import FieldError, FieldReader

SCHEMA_VERSION = 1


class StateError(ValueError):
    pass


class StateFieldError(FieldError, StateError):
    """A review state field of the wrong kind."""


READ = FieldReader(StateFieldError)


# What a refused state lock tells the user to keep on a local disk.
STATE_LOCK_PLACE = "the review state"
# Codex's sandbox refuses this write, so runtime_support derives write-outside-workspace for each skill that runs it.
WRITES_OUTSIDE_WORKSPACE = "the review state and its lock, in .coding-agent-skills/code-review of the home folder"


def default_state_path() -> Path:
    override = os.environ.get("CODE_REVIEW_STATE")
    if override:
        return Path(override)
    return absolute_home() / ".coding-agent-skills" / "code-review" / "state.json"


def utc_today() -> date:
    """Today's date in UTC, the calendar GitHub's merge and update times are read on.

    A watermark set from the local date east of UTC would be a day ahead of a pull request merged later that UTC day.
    """
    return datetime.fromtimestamp(time.time(), UTC).date()


def utc_date(value: str) -> date:
    """The UTC date of an ISO 8601 time, such as GitHub's `mergedAt`; a time without an offset is already UTC."""
    return calendar_date.required_moment(value).date()


def watermark_date(identity: str, value: str) -> date:
    """The date a repository's merged_since watermark names: its first ten characters, as YYYY-MM-DD."""
    found = calendar_date.parse(value[:10])
    if found is not None:
        return found
    raise StateError(f"State {identity}.merged_since must begin with a YYYY-MM-DD date, not {value!r}")


def validate_state(value: Any) -> dict[str, Any]:
    """The state, its repositories keyed by their lowercase identities; a key in another case reads as that identity,
    and two spellings of one identity are refused."""
    state = READ.json_object(value, "state", optional={"schema_version", "repositories"})
    version = READ.integer(state.get("schema_version"), "state.schema_version")
    if version != SCHEMA_VERSION:
        raise StateError(f"Unsupported state schema version: {version!r}")
    repositories = READ.json_object(state.get("repositories"), "state.repositories")
    keyed: dict[str, Any] = {}
    for identity, entry in repositories.items():
        # Identities match ignoring case, so each entry is keyed by the lowercase form every lookup and write uses,
        # and two spellings of one repository are refused: which one's watermark holds cannot be told.
        key = validate_repository_identity(READ.string(identity, "a key of state.repositories"))
        if key in keyed:
            raise StateError(f"State repositories hold {key} under more than one spelling")
        keyed[key] = entry
        path = f"state.repositories.{identity}"
        READ.json_object(entry, path, optional={"merged_since", "updated_at"})
        for field in ("merged_since", "updated_at"):
            if field in entry:
                READ.string(entry[field], f"{path}.{field}", empty=True)
        if "merged_since" in entry:
            watermark_date(identity, entry["merged_since"])
    return {**state, "repositories": keyed}


def empty_state() -> dict[str, Any]:
    return {"schema_version": SCHEMA_VERSION, "repositories": {}}


def load_state(path: Path) -> dict[str, Any]:
    """The validated batch state, or an empty one before the first batch run writes it. A state file it cannot stat,
    or anything else in its place, is the FileUnreadable `record_present` raises, never a first run's empty state, which
    would start every repository's watermark over. The check and the read are each marked `replaced`, since a
    concurrent batch run replaces the state, and both `update_state`'s check before it takes the lock and a batch's
    own read of the state come before any lock, so on Windows a check or a read that meets that replace waits out the
    name hidden for a moment rather than taking the state for a first run's or failing."""
    if not record_present(path, replaced=True):
        return empty_state()
    return validate_state(read_json(path, replaced=True))


def changeable_state(path: Path) -> dict[str, Any]:
    """The state as `load_state` reads it, refused for every reason `update_state` refuses one before it takes the lock:
    a state inside a skills directory, one it cannot read, anything else in its place, a link to nothing, a read-only
    one, or a folder that takes no new file, the state's or its lock's. A command whose work ends in an update asks
    this before the work, and it makes no folder."""
    root = skills_directory_holding(path)
    if root is not None:
        raise StateError(
            f"{path} is inside the skills directory {root}; name a review state outside every skills directory"
        )
    state = load_state(path)
    target, _ = replaced_file(path)
    if is_read_only(target):
        raise StateError(f"The review state {path} is read-only; make it writable to record the batch")
    try:
        for written in (target, _state_lock(path).file_lock_path):
            refuse_unwritable(written)
    except OSError as exc:
        step = "move what stands in the way" if in_the_way(exc) else "make its folder writable"
        raise StateError(f"The review state {path} cannot be written: {exc}; {step} to record the batch") from exc
    return state


def _state_lock(path: Path) -> ResourceLock:
    return ResourceLock(locks_folder(path) / "state.lock", place=STATE_LOCK_PLACE, work="change to the review state")


def update_state(path: Path, update: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """Replace the state with `update`'s change of it, under the state lock. A state `changeable_state` refuses
    is refused before the lock makes the lock's folder, so a refusal leaves the folder as it was; the read under the
    lock is the one the change is made to. A link to a state stays, and the file it leads to is the one written, with
    the mode it has, under the lock beside that file."""
    changeable_state(path)
    with _state_lock(path):
        current = load_state(path)
        replacement = validate_state(update(current))
        target, mode = replaced_file(path)
        atomic_write_json(target, replacement, validator=validate_state, mode=mode)
        return replacement
