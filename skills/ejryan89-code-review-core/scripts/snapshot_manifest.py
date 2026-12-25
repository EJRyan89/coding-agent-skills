"""A source snapshot's manifest, read and checked without walking or hashing the files it lists.

This module holds what the reviewer guard needs to judge a read of the snapshot: the manifest's name and fields, the
reader of its fields, and the paths it holds. It runs no program and imports no module that starts one, so a skill
that reaches the reviewer guard, such as review-insights, reaches neither gh nor pdftotext through it, and the guard,
which loads it on every tool call, loads no process machinery. review_runtime writes and verifies the whole snapshot
with it.
"""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import file_presence
from agent_configuration import HELD_TEXT_FOLDER
from review_json import CONTENT_ERRORS, content_reason, parse_json
from typed_fields import FieldError, FieldReader

# A repository's condition scripts read a snapshot's recorded exclusions from its manifest.
DUPLICATION_ALLOWED = {
    "SOURCE_SNAPSHOT_MANIFEST": (
        ".claude/skills/review-repository/scripts/conditions.py reads the manifest by this name, from a reviewer "
        "folder that holds only the resources its manifest declares, where this module and its imports are not"
    ),
}

SOURCE_SNAPSHOT_SCHEMA_VERSION = 1
SOURCE_SNAPSHOT_MANIFEST = "source-snapshot.json"
SOURCE_SNAPSHOT_FIELDS = frozenset({"schema_version", "repository", "source_commit", "source_hashes", "excluded_paths"})
# A lazy snapshot's manifest also lists, by blob id, each path it can hold that prepare did not write; review_source.py
# writes one when a reviewer asks for it.
SNAPSHOT_FETCHABLE = "fetchable"
# Why `unread_paths` names a path a lazy snapshot can fetch: it is listed, but nothing is written there until a
# reviewer asks for it.
NOT_FETCHED = "not fetched"
# The changed documents the snapshot holds as extracted text rather than their committed bytes, with their format.
SNAPSHOT_EXTRACTED = "extracted"
# The code files kept in agent-configuration folders the snapshot holds as text, each by its repository path with the
# path it holds it at, which names no agent folder: the held path is what `source_hashes` or `fetchable` lists.
SNAPSHOT_HELD = "held"
SNAPSHOT_OPTIONAL_FIELDS = frozenset({SNAPSHOT_FETCHABLE, SNAPSHOT_EXTRACTED, SNAPSHOT_HELD})
# The formats whose text is held in HELD_TEXT_FOLDER, at the document's path with this suffix added, rather than at
# the document's own path.
HELD_BESIDE = {"pdf": ".txt"}
# The exclusion reason of a path the configuration's `snapshot_exclude` leaves out, the one reason the trusted
# configuration sets rather than what a pull request changes.
CONFIGURED_EXCLUSION = "configured"
# The exclusion reason of a path the snapshot cannot hold as named, recorded and never written: the one reason a path
# holding a backslash or a colon is left out for.
UNSAFE_PATH_EXCLUSION = "unsafe-path"


class RuntimeContractError(ValueError):
    """Raised when a runtime or repository reviewer violates the trust contract."""


class RuntimeContractFieldError(FieldError, RuntimeContractError):
    """A reviewer manifest, source snapshot manifest, or review request field of the wrong kind."""


READ = FieldReader(RuntimeContractFieldError)
# A run file a reviewer outside the guard can rewrite, such as this manifest or the materialization record, chooses
# its keys and its text, so a refusal of a field it adds counts the fields and quotes none, and a refused string is
# named by its length.
REWRITABLE = FieldReader(RuntimeContractFieldError, name_unknown=False, quote_strings=False)


def _read_snapshot_metadata(root: Path) -> tuple[Any, str]:
    """The snapshot's manifest, once it holds exactly the contract's fields, and a lazy one's fetchable paths, at a
    supported schema version, and the SHA-256 of the bytes it was read from."""
    metadata_path = root / SOURCE_SNAPSHOT_MANIFEST
    try:
        file_presence.is_present(metadata_path)  # NotAFile for a FIFO or a folder, before anything opens it
        content = metadata_path.read_bytes()
        metadata = parse_json(content.decode("utf-8-sig"))
    except OSError as exc:
        raise RuntimeContractError(f"Source snapshot metadata is invalid: {exc}") from exc
    except CONTENT_ERRORS as exc:
        raise RuntimeContractError(f"Source snapshot metadata is invalid: {content_reason(exc)}") from exc
    REWRITABLE.json_object(
        metadata, SOURCE_SNAPSHOT_MANIFEST, required=SOURCE_SNAPSHOT_FIELDS, optional=SNAPSHOT_OPTIONAL_FIELDS
    )
    version = READ.integer(metadata["schema_version"], f"{SOURCE_SNAPSHOT_MANIFEST}.schema_version")
    if version != SOURCE_SNAPSHOT_SCHEMA_VERSION:
        raise RuntimeContractError("Source snapshot schema version is unsupported")
    return metadata, hashlib.sha256(content).hexdigest()


def _snapshot_maps(metadata: dict[str, Any]) -> tuple[Any, Any, Any]:
    """The source hashes, the exclusions, and a lazy snapshot's fetchable paths (empty for a full snapshot), once each
    is an object."""
    hashes = READ.json_object(metadata["source_hashes"], f"{SOURCE_SNAPSHOT_MANIFEST}.source_hashes")
    excluded = READ.json_object(metadata["excluded_paths"], f"{SOURCE_SNAPSHOT_MANIFEST}.excluded_paths")
    fetchable = READ.json_object(
        metadata.get(SNAPSHOT_FETCHABLE, {}), f"{SOURCE_SNAPSHOT_MANIFEST}.{SNAPSHOT_FETCHABLE}"
    )
    return hashes, excluded, fetchable


def snapshot_paths(root: Path) -> frozenset[str]:
    """The paths the snapshot at `root` holds or can hold, spelled as its manifest spells them, for the reviewer guard
    to judge a read of the snapshot by: each file `source_hashes` lists and each a lazy snapshot can fetch. A document
    held as extracted text is held where `source_hashes` lists its text, which is its own path only for a format held
    in place; a PDF's own path is never written, so it is not held, and on a case-insensitive file system it would
    open a file the snapshot holds under another case. A code file kept in an agent-configuration folder is held, and
    listed, only at its held path, which names no agent folder, never at its repository path.

    The manifest is read as review_runtime's `verify_source_snapshot` reads it, its fields, their kinds, and its schema
    version, so it raises RuntimeContractError, naming why, for a manifest that cannot be read or holds what those
    checks refuse. It reads no exclusion and skips the rest of that verification: it walks and hashes no file, and it
    checks neither the file-count limit nor each path, exclusion, and extracted document. `prepare` verifies those when
    it writes the snapshot; the reviewer guard reads the manifest on each call for the paths it holds alone, and opens
    only a path spelled as one of them, so a path the manifest does not hold, a left-out one among them, is refused
    without being read."""
    metadata, _ = _read_snapshot_metadata(root)
    hashes, _, fetchable = _snapshot_maps(metadata)
    for optional in (SNAPSHOT_EXTRACTED, SNAPSHOT_HELD):
        READ.json_object(metadata.get(optional, {}), f"{SOURCE_SNAPSHOT_MANIFEST}.{optional}")
    return frozenset({*hashes, *fetchable})


def configured_exclusions(root: Path) -> frozenset[str]:
    """The paths the snapshot at `root` leaves out because the configuration's `snapshot_exclude` does, spelled as its
    manifest records them, for `check` to tell a role none of whose files a trusted setting let into the snapshot. A
    path left out for any other reason, such as its size, its kind, or its name, is left out for what the pull request
    changes, so it is not among them. The manifest is read as `snapshot_paths` reads it, and raises
    RuntimeContractError the same way."""
    metadata, _ = _read_snapshot_metadata(root)
    _, excluded, _ = _snapshot_maps(metadata)
    return frozenset(path for path, reason in excluded.items() if reason == CONFIGURED_EXCLUSION)


def unread_paths(root: Path) -> dict[str, str]:
    """The paths the snapshot at `root` lists but holds no file at, spelled as its manifest records them, each with why
    a reader finds nothing there: each path `excluded_paths` leaves out, with its recorded reason, and each path a lazy
    snapshot can fetch but prepare did not write, as NOT_FETCHED. A reader judging the snapshot, such as audit-skill's
    review input, takes such a path as unread rather than missing. The manifest is read as `snapshot_paths` reads it,
    and each reason and blob id must be a string, so a manifest that cannot be read, or a map that is no path-to-string
    mapping, raises RuntimeContractError rather than give fewer unread paths. A path holding a backslash or a colon
    raises it too unless it is left out as UNSAFE_PATH_EXCLUSION: Windows reads either character as a separator, a
    drive, or a stream, so a caller compares such a path as text and never opens it."""
    metadata, _ = _read_snapshot_metadata(root)
    _, excluded, fetchable = _snapshot_maps(metadata)
    unread: dict[str, str] = {}
    for path, value in excluded.items():
        reason = READ.string(value, f"{SOURCE_SNAPSHOT_MANIFEST}.excluded_paths.{path}")
        if reason != UNSAFE_PATH_EXCLUSION:
            _require_plain_path(path, "excluded_paths")
        unread[path] = reason
    for path, blob in fetchable.items():
        READ.string(blob, f"{SOURCE_SNAPSHOT_MANIFEST}.{SNAPSHOT_FETCHABLE}.{path}")
        _require_plain_path(path, SNAPSHOT_FETCHABLE)
        unread[path] = NOT_FETCHED
    return unread


def _require_plain_path(path: str, field: str) -> None:
    """Refuse a `path` holding a backslash or a colon with RuntimeContractError."""
    if "\\" in path or ":" in path:
        raise RuntimeContractError(
            f"Source snapshot metadata is invalid: {SOURCE_SNAPSHOT_MANIFEST}.{field}.{path} holds a backslash or a"
            f" colon, which only an {UNSAFE_PATH_EXCLUSION} exclusion may"
        )


def held_path(relative: str, form: str) -> str:
    """Where the snapshot holds the extracted text of the document at `relative` in format `form`: its own path, or
    a path in HELD_TEXT_FOLDER for a format held beside it."""
    suffix = HELD_BESIDE.get(form)
    return relative if suffix is None else f"{HELD_TEXT_FOLDER}/{relative}{suffix}"


def held_sources(metadata: dict[str, Any], files: Sequence[str]) -> list[str]:
    """Where the snapshot whose manifest is `metadata` holds each of `files`, repository paths, in their order and
    spelled as the manifest spells them: a code file kept in an agent-configuration folder at its held path, a document
    held as extracted text where its text is held, which is a path in HELD_TEXT_FOLDER for a PDF, and any other file
    at its own path. A file it holds at none of them, as one the pull request deletes, one left out for its size, its
    kind, or its name, or one the configuration's `snapshot_exclude` leaves out, is left out, since no reviewer can read
    it there. A path a lazy snapshot can fetch counts as held, as `snapshot_paths` counts it. The manifest's maps are
    read as `snapshot_paths` reads them, so one of the wrong kind raises RuntimeContractError."""
    hashes, _, fetchable = _snapshot_maps(metadata)
    held = READ.json_object(metadata.get(SNAPSHOT_HELD, {}), f"{SOURCE_SNAPSHOT_MANIFEST}.{SNAPSHOT_HELD}")
    extracted = READ.json_object(
        metadata.get(SNAPSHOT_EXTRACTED, {}), f"{SOURCE_SNAPSHOT_MANIFEST}.{SNAPSHOT_EXTRACTED}"
    )
    places = [_held_place(path, held, extracted) for path in files]
    return [place for place in places if place in hashes or place in fetchable]


def _held_place(path: str, held: dict[str, Any], extracted: dict[str, Any]) -> str:
    """Where a snapshot whose `held` and `extracted` maps these are would hold the file at `path`, whether or not it
    holds it: a code file kept in an agent-configuration folder at its held path, a document held as extracted text
    where its text is held, and any other file at its own path."""
    if path in held:
        return str(held[path])
    if path in extracted:
        return held_path(path, READ.string(extracted[path], f"{SOURCE_SNAPSHOT_MANIFEST}.{SNAPSHOT_EXTRACTED}.{path}"))
    return path


def snapshot_sources(root: Path, files: Sequence[str]) -> list[str]:
    """`held_sources` of the snapshot at `root`, its manifest read as `snapshot_paths` reads it."""
    metadata, _ = _read_snapshot_metadata(root)
    return held_sources(metadata, files)
