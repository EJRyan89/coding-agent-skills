"""A source snapshot's manifest, read and checked without walking or hashing the files it lists.

This module holds what the reviewer guard needs to judge a read of the snapshot: the manifest's names and limits,
the checks of its fields and exclusions, and the key the snapshot judges a name collision by. It runs no program and
imports no module that runs gh or pdftotext, so a skill that reaches the reviewer guard, such as review-insights,
reaches neither through it. review_runtime writes and verifies the whole snapshot with it.
"""

from __future__ import annotations

import hashlib
import re
import sys
import unicodedata
from pathlib import Path, PurePosixPath
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

from review_io import CONTENT_ERRORS, parse_json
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
# The changed documents the snapshot holds as extracted text rather than their committed bytes, with their format.
SNAPSHOT_EXTRACTED = "extracted"
# The folder at the snapshot's root that holds the text of a document whose own path a reviewer's file reader would
# parse as that format: Claude Code's Read takes any file named .pdf for a PDF and refuses text there. No path of
# the repository may be in it, as none may be the manifest.
HELD_TEXT_FOLDER = "source-snapshot-text"
# The formats whose text is held in HELD_TEXT_FOLDER, at the document's path with this suffix added, rather than at
# the document's own path.
HELD_BESIDE = {"pdf": ".txt"}
SNAPSHOT_OPTIONAL_FIELDS = frozenset({SNAPSHOT_FETCHABLE, SNAPSHOT_EXTRACTED})
# A path a case-insensitive file system, or a Windows short name, would merge with one the snapshot keeps.
NAME_COLLISION = "name-collision"
SNAPSHOT_EXCLUSION_REASONS = {
    "agent-instruction",
    "binary",
    "configured",
    "file-size-limit",
    NAME_COLLISION,
    "unsafe-path",
    "symbolic-link",
    "non-regular",
    "unextractable",
}
# A reserved character or a control character, DEL among them as diff_paths.unsafe_snapshot_name reads it, so the
# snapshot writer never holds a name a snapshot reader refuses.
WINDOWS_UNSAFE = re.compile(r'[:<>"|?*\x00-\x1f\x7f]')
DOCUMENT_FORMATS = {".docx": "docx", ".pdf": "pdf"}


class RuntimeContractError(ValueError):
    """Raised when a runtime or repository reviewer violates the trust contract."""


class RuntimeContractFieldError(FieldError, RuntimeContractError):
    """A reviewer manifest, source snapshot manifest, or review request field of the wrong kind."""


READ = FieldReader(RuntimeContractFieldError)


def _safe_relative_path(value: Any, field: str, reader: FieldReader = READ) -> str:
    """A repository-relative POSIX path that stays inside the repository, a blank one included, as git names a file;
    `reader` reads it as the format holding it."""
    text = reader.repository_path(value, field)
    if "\\" in text:
        raise RuntimeContractError(f"{field} must be a non-empty POSIX relative path")
    path = PurePosixPath(text)
    if path.is_absolute() or any(part in {"", ".", ".."} or WINDOWS_UNSAFE.search(part) for part in path.parts):
        raise RuntimeContractError(f"{field} is unsafe: {text!r}")
    return path.as_posix()


def _read_snapshot_metadata(root: Path) -> tuple[Any, str]:
    """The snapshot's manifest, once it holds exactly the contract's fields, and a lazy one's fetchable paths, at a
    supported schema version, and the SHA-256 of the bytes it was read from."""
    metadata_path = root / SOURCE_SNAPSHOT_MANIFEST
    try:
        content = metadata_path.read_bytes()
        metadata = parse_json(content.decode("utf-8-sig"))
    except (OSError, *CONTENT_ERRORS) as exc:
        raise RuntimeContractError(f"Source snapshot metadata is invalid: {exc}") from exc
    READ.json_object(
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


def _validate_snapshot_exclusion(relative: Any, reason: Any, hashes: dict[str, Any]) -> None:
    """One exclusion: an unsafe name the snapshot does not also hold, or a safe path it does not hold, excluded for a
    known reason."""
    path = f"{SOURCE_SNAPSHOT_MANIFEST}.excluded_paths"
    if reason == "unsafe-path":
        # Recorded, never written: the name itself is what could not be represented safely.
        if READ.string(relative, f"a key of {path}", empty=True) in hashes or not relative:
            raise RuntimeContractError(f"Source snapshot exclusion is invalid: {relative!r}")
        return
    normalized = _safe_relative_path(relative, f"a key of {SOURCE_SNAPSHOT_MANIFEST}.excluded_paths")
    READ.one_of(reason, f"{path}.{relative}", SNAPSHOT_EXCLUSION_REASONS)
    if normalized != relative or relative in hashes or _is_reserved_snapshot_path(relative):
        raise RuntimeContractError(f"Source snapshot exclusion is invalid: {relative!r}")


def held_path(relative: str, form: str) -> str:
    """Where the snapshot holds the extracted text of the document at `relative` in format `form`: its own path, or
    a path in HELD_TEXT_FOLDER for a format held beside it."""
    suffix = HELD_BESIDE.get(form)
    return relative if suffix is None else f"{HELD_TEXT_FOLDER}/{relative}{suffix}"


def _is_manifest_path(relative: str) -> bool:
    """Whether a path is the snapshot's manifest, in any case, since a case-insensitive file system merges the
    spellings."""
    return relative.casefold() == SOURCE_SNAPSHOT_MANIFEST


def _is_reserved_snapshot_path(relative: str) -> bool:
    """Whether a path is one the snapshot writes itself, in any case: its manifest or a path in HELD_TEXT_FOLDER."""
    return _is_manifest_path(relative) or _in_held_text_folder(relative)


def _in_held_text_folder(relative: str) -> bool:
    """Whether a path is in HELD_TEXT_FOLDER, in any case, since a case-insensitive file system merges the spellings."""
    return relative.split("/", 1)[0].casefold() == HELD_TEXT_FOLDER


def snapshot_name_key(relative: str) -> str:
    """The key the snapshot judges a name collision by, Unicode's canonical caseless match: two paths with one key are
    one file or folder to a case-insensitive file system, so review_runtime's `_claim_name` keeps the first and leaves
    the others out as `name-collision`. The reviewer guard compares a path a reviewer names with the paths the
    snapshot leaves out by it too, so a left-out spelling never opens the kept file."""
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", relative).casefold())


def document_format(path: str) -> str | None:
    """The format whose text the snapshot extracts from a changed file at `path`, by its suffix ignoring case."""
    dot = path.rfind(".")
    return None if dot == -1 or "/" in path[dot:] else DOCUMENT_FORMATS.get(path[dot:].casefold())


def snapshot_names(root: Path) -> tuple[dict[str, str], frozenset[str]]:
    """The paths the snapshot at `root` leaves out, each with the reason its manifest records, and the paths it holds or
    can hold, for the reviewer guard to judge a read of the snapshot by.

    The left-out paths are each of `excluded_paths`, and, for one that is a document whose format is held beside it,
    the path its text would be held at, which another document's text may hold. The held paths are each file
    `source_hashes` lists, each a lazy snapshot can fetch, and each document it holds as extracted text, by its own
    path. The manifest is read as review_runtime's `verify_source_snapshot` reads it: its fields, their kinds, and its
    schema version, and each exclusion is checked as it checks one, so it raises RuntimeContractError, naming why, for
    a manifest that cannot be read or holds what those checks refuse. It skips the rest of that verification: it
    walks and hashes no file, and it checks neither the file-count limit nor each extracted document's format and the
    place its text is held. Those bound the whole snapshot, which `prepare` verifies when it writes the snapshot; the
    reviewer guard reads the manifest on each call for its names alone, and opens only a name it lists."""
    metadata, _ = _read_snapshot_metadata(root)
    hashes, excluded, fetchable = _snapshot_maps(metadata)
    left_out: dict[str, str] = {}
    for relative, reason in excluded.items():
        _validate_snapshot_exclusion(relative, reason, hashes)
        left_out[relative] = reason
        form = document_format(relative)
        if form is not None:  # a format held in its own place adds no other path
            left_out.setdefault(held_path(relative, form), reason)
    extracted = READ.json_object(
        metadata.get(SNAPSHOT_EXTRACTED, {}), f"{SOURCE_SNAPSHOT_MANIFEST}.{SNAPSHOT_EXTRACTED}"
    )
    return left_out, frozenset({*hashes, *fetchable, *extracted})
