"""What this skill's conditions share: the variables a review sets for a condition, the reader of the diff it names
(ejryan89-skill-core's unified_diff, which implement-change's local checks read too), the scripts they read, the
paths the snapshot records it leaves out and how a route's `reads` glob matches one, where it holds a code file kept in
an agent-configuration folder, this repository's rule for a suite, and how a condition fails.

doc_passages.py, untested_functions.py, and token_mentions.py import it, and the specialists manifest declares it as a
resource, so it sits beside them in the reviewer folder a review materializes.
"""

from __future__ import annotations

from console import failed_line

import dataclasses
import fnmatch
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import file_presence
import json_writer
import unified_diff
from agent_configuration import held_code_path
from diff_paths import snapshot_path
from json_reader import read_file
from suite_names import is_suite_name

# Re-exported: each condition reads the diff through this module, beside the rest it shares.
from unified_diff import FileDiff as FileDiff
from unified_diff import refusal_line as refusal_line
from unified_diff import unread_lines as unread_lines

# The variables are ejryan89-code-review-core's side of the condition protocol as much as this one's.
DUPLICATION_ALLOWED = {
    "DIFF_VARIABLE": (
        "skills/ejryan89-code-review-core/scripts/review_specialists.py sets it for a condition, and "
        "skills/audit-skill/scripts/review_input.py reads it too; a condition runs from a reviewer folder holding only "
        "the manifest's declared resources, and that module's imports reach most of ejryan89-code-review-core, so each "
        "side of the protocol names it"
    ),
    "OUTPUT_VARIABLE": (
        "skills/ejryan89-code-review-core/scripts/review_specialists.py sets it for a condition, and "
        "skills/audit-skill/scripts/review_input.py reads it too; a condition runs from a reviewer folder holding only "
        "the manifest's declared resources, and that module's imports reach most of ejryan89-code-review-core, so each "
        "side of the protocol names it"
    ),
    "SNAPSHOT_MANIFEST": (
        "skills/ejryan89-code-review-core/scripts/snapshot_manifest.py names the manifest a snapshot's root holds, "
        "which review_runtime.py writes by it; a condition runs from a reviewer folder holding only the manifest's "
        "declared resources, where those modules and their imports are not, so each side names it"
    ),
    "glob_matcher": (
        "skills/ejryan89-code-review-core/scripts/review_runtime.py matches a route's `reads` globs with it when it "
        "takes a lazy snapshot, and a condition must match a recorded exclusion against its own globs the same way; "
        "a condition runs from a reviewer folder holding only the manifest's declared resources, where that module "
        "and its imports are not, so each side holds it"
    ),
}

# The pull request's unified diff, and the file a condition writes for its route's reviewer.
DIFF_VARIABLE = "CODE_REVIEW_DIFF_FILE"
OUTPUT_VARIABLE = "CODE_REVIEW_CONDITION_OUTPUT"
# The manifest a review writes at the snapshot's root, whose `excluded_paths` records each path the snapshot leaves out
# and why.
SNAPSHOT_MANIFEST = "source-snapshot.json"
# The manifest's field that maps each code file kept in an agent-configuration folder the snapshot holds, by its
# repository path, to the path it holds it at, which names no agent folder.
SNAPSHOT_HELD = "held"
SCRIPT_SUFFIXES = (".py", ".ps1", ".sh")
# Review inputs: their trees are other repositories, and validation runs no suite there, so no condition reads
# their names or what they state.
FIXTURES = "tests/fixtures/"
# Whether a snapshot-relative path matches a glob.
Exclusion = Callable[[str], bool]
# A condition's exit status 1 closes its route, so a failure exits with this instead and fails the review.
FAILURE_STATUS = 2


def is_suite(relative: str) -> bool:
    """Whether a repository path names a suite by validation's rule, ejryan89-skill-core's suite_names."""
    return is_suite_name(relative.rsplit("/", 1)[-1])


def unset_variables_line() -> str | None:
    """The FAILED line for the variables a review sets for a condition that are not set, or None when both are."""
    missing = [variable for variable in (DIFF_VARIABLE, OUTPUT_VARIABLE) if not os.environ.get(variable)]
    return f"FAILED {' and '.join(missing)} not set; a review sets them for a condition" if missing else None


class MissingEvidence(Exception):
    """Evidence a condition reads that the snapshot does not hold. It fails the review, as run_condition reports any
    failure, rather than closing the route, where "nothing found" would mean "nothing looked at"."""


def require_snapshot(root: Path) -> None:
    """Raise MissingEvidence unless the snapshot at `root` is a directory, naming why: it is missing, it is not a
    folder, or a stat cannot examine it."""
    if reason := file_presence.refusal_reason(root, folder=True):
        raise MissingEvidence(f"the snapshot {json_writer.dumps(root.as_posix())} {reason}")


def _snapshot_manifest(root: Path) -> dict[str, Any] | None:
    """The manifest of the snapshot at `root`, or None when it holds none, as a link to none does. One that cannot be
    read raises MissingEvidence."""
    manifest = root / SNAPSHOT_MANIFEST
    try:
        metadata = read_file(manifest)
    except FileNotFoundError:  # no manifest, or a link to none
        return None
    except (OSError, ValueError) as error:  # UnicodeDecodeError and JsonRefused are ValueErrors
        raise MissingEvidence(f"the snapshot's {SNAPSHOT_MANIFEST} cannot be read: {error}") from error
    return metadata if isinstance(metadata, dict) else {}


def snapshot_exclusions(root: Path) -> dict[str, str]:
    """Each path the snapshot at `root` leaves out, with the reason its manifest records, such as `agent-instruction`
    for every instruction, definition, and settings file under `.claude/`; empty when the snapshot holds no manifest,
    so a file it lacks is still missing. A manifest that cannot be read, or whose `excluded_paths` does not map each
    path to a reason, raises MissingEvidence: an exclusion is never assumed."""
    metadata = _snapshot_manifest(root)
    if metadata is None:  # nothing is excluded, so an absent file stays missing
        return {}
    excluded = metadata.get("excluded_paths")
    if not isinstance(excluded, dict) or not all(
        isinstance(path, str) and isinstance(reason, str) for path, reason in excluded.items()
    ):
        raise MissingEvidence(f"the snapshot's {SNAPSHOT_MANIFEST} records no excluded_paths mapping paths to reasons")
    return excluded


def snapshot_held(root: Path) -> dict[str, Path]:
    """Where the snapshot at `root` holds each code file kept in an agent-configuration folder, such as a repository
    skill's script under `.claude/`, by its repository path: the file at the path its manifest's `held` records, which
    names no agent folder. Empty when the snapshot holds no manifest, or its manifest records none. A `held` that is
    not an object mapping paths to paths, an entry whose value is not the path ejryan89-skill-core's `held_code_path`
    gives its key, the one rule the snapshot holds a file by, or one that could land outside the snapshot, raises
    MissingEvidence, so a forged entry never moves a file a condition reads."""
    metadata = _snapshot_manifest(root)
    held = {} if metadata is None else metadata.get(SNAPSHOT_HELD, {})
    if not isinstance(held, dict) or not all(isinstance(target, str) for target in held.values()):
        raise MissingEvidence(f"the snapshot's {SNAPSHOT_MANIFEST} records no {SNAPSHOT_HELD} mapping paths to paths")
    found: dict[str, Path] = {}
    for relative, target in held.items():
        if held_code_path(relative) != target:
            raise MissingEvidence(
                f"the snapshot's {SNAPSHOT_MANIFEST} holds {json_writer.dumps(relative)} at "
                f"{json_writer.dumps(target)}, not the path the snapshot holds it at"
            )
        place = snapshot_path(root, target)
        if place is None:
            raise MissingEvidence(
                f"the snapshot's {SNAPSHOT_MANIFEST} holds {json_writer.dumps(relative)} at a path that could name a "
                "file outside the snapshot"
            )
        found[relative] = place
    return found


def read_files(text: str, root: Path) -> tuple[list[FileDiff], list[str]]:
    """The files of a unified diff, read by ejryan89-skill-core's unified_diff, and each path it refused, a changed
    file's head at the place the snapshot at `root` holds it: a code file kept in an agent-configuration folder at the
    path `snapshot_held` gives, every other file at its own path."""
    files, refused = unified_diff.read_files(text, root)
    held = snapshot_held(root) if files else {}
    placed = [
        dataclasses.replace(file, head=held[file.new]) if file.new is not None and file.new in held else file
        for file in files
    ]
    return placed, refused


def left_out_lines(files: list[FileDiff], root: Path, unread: str) -> list[str]:
    """The line a condition writes for its reviewer for each of `files` whose changed lines GitHub gives no patch for,
    saying what of it went `unread` and where the snapshot at `root` holds it, or why no line of it can be read: the
    reviewer is never sent to a file that is not there. The snapshot's manifest is read only when there is one."""
    left_out = [file for file in files if file.left_out]
    excluded = snapshot_exclusions(root) if left_out else {}
    return [
        f"PATCH_LEFT_OUT {json_writer.dumps(file.path)}: GitHub gives no patch for it, so {unread}; "
        f"{_where_to_read(file, root, excluded)}"
        for file in left_out
    ]


def _where_to_read(file: FileDiff, root: Path, excluded: dict[str, str]) -> str:
    """Where the reviewer reads a changed file under SOURCE_ROOT, or why it cannot."""
    reason: str | None
    if file.head is None:
        reason = "the change deletes it"
    elif file.path in excluded:  # even where a file answers at the path, as a name-collision's kept spelling does
        reason = f"the snapshot leaves it out ({excluded[file.path]})"
    elif refusal := file_presence.refusal_reason(file.head):
        reason = f"the snapshot's file {refusal}"
    else:
        place = file.head.relative_to(root.resolve()).as_posix()
        return "read it under SOURCE_ROOT" + ("" if place == file.path else f" at {json_writer.dumps(place)}")
    return f"{reason}, so no line of it can be read"


def glob_matcher(pattern: str) -> Exclusion:
    """Whether a snapshot-relative path matches one glob, ignoring case, as a whole path, as a lazy snapshot matches a
    route's `reads`.

    `*`, `?`, and `[...]` match within one segment, as fnmatch does; a `**` segment matches any number of segments,
    none included. So `*.resx` matches only a root file, and `**/*.resx` one at any depth.
    """
    segments = [
        None if part == "**" else re.compile(fnmatch.translate(part), re.IGNORECASE) for part in pattern.split("/")
    ]

    def matches(relative: str) -> bool:
        parts = relative.split("/")
        reached = {0}  # how many of the path's segments the pattern's segments so far can consume
        for segment in segments:
            if segment is None:
                reached = set(range(min(reached), len(parts) + 1))
            else:
                reached = {index + 1 for index in reached if index < len(parts) and segment.match(parts[index])}
            if not reached:
                return False
        return len(parts) in reached

    return matches


def run_condition(run: Callable[[], int]) -> int:
    """A condition's exit status from its work, a failure printed as a FAILED line and ending with FAILURE_STATUS,
    since the exit status 1 run_main would give it closes the route rather than failing the review."""
    try:
        return run()
    except Exception as error:  # noqa: BLE001 - a condition reports any failure as its FAILED line and FAILURE_STATUS
        print(failed_line(error))
        return FAILURE_STATUS
