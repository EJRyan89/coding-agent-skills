"""Trusted reviewer materialization and runtime-host capability negotiation."""

from __future__ import annotations

import fnmatch
import hashlib
import os
import re
import shutil
import stat
import sys
import tarfile
import tempfile
import threading
import unicodedata
from collections import Counter
from collections.abc import Callable, Generator, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import IO, Any, NamedTuple, NotRequired, TypedDict

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import file_presence
import json_writer
import module_closure
import private_folder
import skill_roots
import whole_number
from agent_configuration import HELD_TEXT_FOLDER as HELD_TEXT_FOLDER
from agent_configuration import held_code_path as held_code_path
from agent_configuration import is_agent_instruction_path
from device_names import is_reserved_device_name
from diff_paths import MAX_SEGMENT_UNITS, snapshot_path, unsafe_snapshot_name
from executable_locator import find_executable
from flat_text import flat_text, reason_line
from git_client import OBJECT_NAME as GIT_OBJECT_ID
from git_client import (
    GitClient,
    GitError,
    GitResult,
    GitStream,
    Runner,
    command_name,
    failure_message,
    output_line,
    subprocess_runner,
)
from github_client import GitHubClient, GitHubError, replace_undecodable
from github_remote import github_repository
from link_probe import is_link_or_junction, is_plain_file
from name_lists import listed_name, listed_names
from path_containment import posix_within, relative_within, resolved_path, strictly_resolved_path, within
from process_exit import stated_exit
from process_identity import long_paths_enabled
from review_binaries import BinaryFacts
from review_config import (
    REVIEWER_EFFORT_ORDER,
    REVIEWER_EFFORTS,
    REVIEWER_MODELS,
    ConfigurationError,
    reviewer_ref_commit,
    validate_glob_patterns,
    validate_repository_identity,
)
from review_documents import DOCUMENT_FORMATS, EXTRACTED_WHEN_TEXT, ExtractionRefused, document_format, extract
from review_guard import ROLE_ID as SLUG
from review_io import CONTENT_ERRORS, PersistenceError, atomic_write_json, parse_json, read_diff, read_text_at_most
from review_languages import LanguageError, suite_language_names
from review_records import (
    FAILING_CONCLUSIONS,
    SUITE_PROFILE_PREFIX,
    CarriedFinding,
    CiResults,
    CiRun,
    ClosingIssue,
    ClosingIssues,
    Comment,
    is_suite_profile,
)
from review_shared_paths import SharedPathLeads
from review_vocabularies import COVERAGE_GAPS, CoverageGapReason, DispatchMode
from runtime_support import RUNTIME_NAMES, RuntimeTable
from snapshot_manifest import (
    CONFIGURED_EXCLUSION,
    SOURCE_SNAPSHOT_SCHEMA_VERSION,
    UNSAFE_PATH_EXCLUSION,
    _read_snapshot_metadata,
    _snapshot_maps,
)
from snapshot_manifest import HELD_BESIDE as HELD_BESIDE
from snapshot_manifest import READ as READ
from snapshot_manifest import SNAPSHOT_EXTRACTED as SNAPSHOT_EXTRACTED
from snapshot_manifest import SNAPSHOT_FETCHABLE as SNAPSHOT_FETCHABLE
from snapshot_manifest import SNAPSHOT_HELD as SNAPSHOT_HELD
from snapshot_manifest import SOURCE_SNAPSHOT_MANIFEST as SOURCE_SNAPSHOT_MANIFEST
from snapshot_manifest import RuntimeContractError as RuntimeContractError
from snapshot_manifest import RuntimeContractFieldError as RuntimeContractFieldError
from snapshot_manifest import held_path as held_path
from text_lines import LINE_BREAK
from typed_fields import FieldReader

# A repository's condition scripts read a snapshot's recorded exclusions from its manifest.
DUPLICATION_ALLOWED = {
    "glob_matcher": (
        ".claude/skills/review-repository/scripts/conditions.py matches a snapshot's recorded exclusions against a "
        "route's `reads` globs with it, from a reviewer folder that holds only the resources its manifest declares, "
        "where this module and its imports are not"
    ),
}

ADAPTER_PROTOCOL_VERSION = 1
# The record of what prepare wrote under a reviewer root, which lists every other file there.
MATERIALIZATION_FILE = "materialization.json"
MAX_SOURCE_SNAPSHOT_FILES = 50_000
MAX_SOURCE_SNAPSHOT_BYTES = 256 * 1024 * 1024
MAX_SOURCE_FILE_BYTES = 1024 * 1024
BINARY_PROBE_BYTES = 8000
MAX_SEARCH_MATCHES = 200
MAX_MATCH_CHARACTERS = 300
SNAPSHOT_WRITE_WORKERS = 8
GIT_WRITER_SECONDS = 10  # how long the id writer gets to finish once git is gone
MAX_CHANGED_FILE_BYTES = 16 * 1024 * 1024
# The options of a diff git computes as GitHub's diff endpoint does, so a user's configuration cannot change it: no
# color, external diff, or textconv, renames found, three lines of context, the a/ and b/ prefixes, and every
# submodule's change as its commits. GIT_DIFF_SETTINGS, which git takes before the subcommand, keeps git's own size past
# which it takes a file for a binary one, which has no option.
GIT_DIFF_SETTINGS = ("-c", "core.bigFileThreshold=512m")
GIT_DIFF_OPTIONS = (
    "--no-color",
    "--no-ext-diff",
    "--no-textconv",
    "--find-renames",
    "--unified=3",
    "--submodule=short",
    "--ignore-submodules=none",
    "--src-prefix=a/",
    "--dst-prefix=b/",
)
# A path a case-insensitive file system, or a Windows short name, would merge with one the snapshot keeps.
NAME_COLLISION = "name-collision"
# Why a finding's `cited` path names no file whose lines can be quoted, beside an exclusion's reason and
# NAME_COLLISION: a path the snapshot writes itself (its manifest, or HELD_TEXT_FOLDER, where it holds a document's
# extracted text or an agent folder's code), a document held as its extracted text, whose lines are not the committed
# file's, and a path the head commit holds no file the snapshot can hold at.
SNAPSHOT_WRITTEN = "written-by-the-snapshot"
EXTRACTED_TEXT = "extracted-text"
NOT_HELD = "not-in-the-head"


class SnapshotFull(RuntimeContractError):
    """A fetch that would take the source snapshot past MAX_SOURCE_SNAPSHOT_BYTES: the file is left unfetched."""


SNAPSHOT_EXCLUSION_REASONS = {
    "agent-instruction",
    "binary",
    CONFIGURED_EXCLUSION,
    "file-size-limit",
    NAME_COLLISION,
    UNSAFE_PATH_EXCLUSION,
    "symbolic-link",
    "non-regular",
    "unextractable",
}
# A reserved character or a control character, DEL among them as diff_paths.unsafe_snapshot_name reads it, so the
# snapshot writer never holds a name a snapshot reader refuses.
WINDOWS_UNSAFE = re.compile(r'[:<>"|?*\x00-\x1f\x7f]')
MAX_PATH = 260  # a Windows path without long-path support, its terminating NUL included
LONG_PATH_UNITS = 32_767  # an NT path with long-path support, counted with the volume's device name for the drive
# What each runtime gives a review, which is not everything it can do: Copilot CLI starts subagents, but its hooks let a
# tool call through when they time out, so its reviewers stay inline under the seal rather than start as subagents
# whose guard holds only when it runs (the fail-closed decision in docs/design.md).
RUNTIME_CAPABILITIES: RuntimeTable[set[str]] = {
    "claude-code": {"agent-delegation", "read-diff", "write-result"},
    "codex": {"agent-delegation", "read-diff", "write-result"},
    "copilot-cli": {"isolated-added-root", "read-diff", "write-result"},
}
# How each runtime works a review's roles unless the review is asked for inline, by the kind of its reviewer: the
# suite's own roles, generic and specialists, and a repository's entrypoint. The rows are in the order an `auto`
# configuration looks for their programs. Code review refuses a runtime with no row, so one added to the catalogue is
# never reviewed inline without someone deciding it.
REVIEW_DISPATCHES: RuntimeTable[Mapping[str, DispatchMode]] = {
    "claude-code": {"generic": "subagents", "specialists": "subagents", "entrypoint": "subagents"},
    "codex": {"generic": "subagents", "specialists": "subagents", "entrypoint": "subagents"},
    "copilot-cli": {"generic": "inline", "specialists": "inline", "entrypoint": "copilot-host"},
}
# An inline reviewer is the orchestrating session: it reads the run and writes its result, and it starts no agent
# and has no isolated host, so a manifest that needs either cannot run inline.
INLINE_CAPABILITIES = frozenset({"read-diff", "write-result"})
MANIFEST_KEYS = {
    "schema_version",
    "id",
    "protocol_version",
    "supports",
    "required_capabilities",
    "entrypoint",
    "resources",
    "agent_profiles",
}
SPECIALIST_MANIFEST_KEYS = {
    "schema_version",
    "id",
    "protocol_version",
    "kind",
    "supports",
    "required_capabilities",
    "resources",
    "specialists",
    "conditions",
}
# `uncovered` says what happens to changed files no specialist matches when others match: `review` (the default) gives
# them to the generic reviewer, `ignore` leaves them unreviewed and lists them in the record.
# `finding_categories` names the kinds of problem a finding may be, such as Style or Security; when a manifest gives
# them, every specialist names one per finding instead of each finding taking its specialist's category.
# `fallback_finding_category`, one of them, is the one a reviewer uses when no other fits, such as Other.
# `design_pass` gives the generic reviewer, beside whoever else reviews them, the changed files the pull request
# adds whose path its `include` matches and its `exclude` does not, for a design and ownership review of each new
# type. The manifest's `exclude` says which added files are tests or are otherwise left out.
# `language_guidance` names the suite's languages, as `suite:<name>`, whose guidance its reviewers are given for the
# changed files each reviews that the language's patterns match (`review_languages`); without it they are given none.
OPTIONAL_SPECIALIST_MANIFEST_KEYS = {
    "uncovered",
    "finding_categories",
    "fallback_finding_category",
    "design_pass",
    "language_guidance",
}
FINDING_CATEGORY_MAXIMUM_LENGTH = 60
UNCOVERED_POLICIES = ("review", "ignore")
SPECIALIST_KEYS = {"id", "category", "profile", "include", "exclude", "resources", "when"}
# Optional per-specialist settings a manifest may give. `model` takes the aliases every way of starting a Claude
# subagent accepts (the Agent tool takes no other value; on Bedrock a bare model name can be silently ignored), or
# `inherit` to use the session's model whatever the profile says. `effort` reaches reviewers the Workflow tool starts
# and those a runtime whose SUBAGENT_SETTINGS hold it starts.
# Either may be null, which validates to an absent key, so a maintainer can keep both keys in the manifest and set or
# clear them without removing them; the configuration's own `reviewer_effort` takes null the same way.
# `shares_files`, when true, has the specialist review its matched files beside whoever else reviews them: its matches
# take no file from the generic reviewer, skip none when its condition is closed, and own no comment; it is handed a
# prior finding only as a reviewer that raised it, as review_specialists' `_assign` decides.
# `title_types`, conventional-commit types from TITLE_TYPES, routes the specialist only to a pull request whose title
# opens with one of them, as `title_type` reads it. The author writes the title, so a specialist that uses it shares
# its files, and a title of another type takes no file's review away.
# `inputs` names the pull-request texts the specialist is given, from PULL_REQUEST_INPUTS; without it the specialist
# is given DEFAULT_PULL_REQUEST_INPUTS. One without `comments` shares its files, so it owns no comment to disposition.
# `size_effort` raises the specialist's effort for a large change: its `effort` applies when the files the specialist
# reviews add more lines in all than its `added_lines`, or one of them is a new file adding more than its
# `new_file_lines`. It names at least one threshold, and its effort ranks above the specialist's own `effort`; a
# reviewer then starts at the higher of it and the effort it would have started at without it.
# `reads_source`, when true, holds the specialist to a source read: its profile cannot conclude from the diff alone,
# so where the reviewer guard counts reads, check and finalize refuse a result whose attempt read no file of the source
# snapshot, and its prompt says so. READS_EACH_FILE holds it to reading each file it reviews that the snapshot holds,
# which suits a narrowly routed specialist. It is the adapter's decision, so a role whose reads are conditional leaves
# it out.
# `cites`, when true, holds the specialist to naming, in each finding's `cited`, the code the finding is about, which
# may lie outside its added lines: check refuses a finding of its without one, and only its prompt shows the field.
# Any other specialist's `cited` is refused, so no role re-anchors an issue it was not asked to report.
OPTIONAL_SPECIALIST_KEYS = {
    "model",
    "effort",
    "shares_files",
    "title_types",
    "inputs",
    "size_effort",
    "reads_source",
    "cites",
}
READS_EACH_FILE = "files"
SIZE_EFFORT_THRESHOLDS = ("added_lines", "new_file_lines")
MAX_SIZE_THRESHOLD = 1_000_000
PULL_REQUEST_INPUTS = ("description", "comments", "closing-issues")
DEFAULT_PULL_REQUEST_INPUTS = ("description", "comments")
# What each runtime's native delegation starts a subagent with when the pipeline gives it: `model`, one of
# MODEL_ALIASES, and `effort`, a reasoning effort in the values REVIEWER_EFFORTS names. Codex's takes only its own model
# identifiers, so there a reviewer starts on the session's model. Claude Code's Agent tool takes `effort`, over the
# agent's own, and Codex's spawn_agent takes `reasoning_effort`. The Workflow tool reads a role's effort from the run,
# and the Copilot CLI host, which is no native delegation, takes `--reasoning-effort`.
SUBAGENT_SETTINGS: RuntimeTable[set[str]] = {
    "claude-code": {"model", "effort"},
    "codex": {"effort"},
    "copilot-cli": set(),
}
GENERIC_SPECIALIST = "generic-review"
# Profiles the suite ships, which a specialist names as `suite:<name>` in place of a repository path. Each is read from
# this skill's references folder, never from the repository, and only the names here resolve, so a manifest can reach
# no other file through one.
SUITE_PROFILES = {"design-review": "design-reviewer.md", "skill-audit": "skill-audit-reviewer.md"}
SUITE_REFERENCES = Path(__file__).resolve().parents[1] / "references"
# The other files of the suite's references a suite profile's reviewer follows, which its prompt names beside the
# profile: the rules it judges by, then the file it reads only when those rules send it there. Each is hashed with the
# profile under its `suite:` reference, the path below the references folder.
SUITE_PROFILE_FILES: dict[str, tuple[str, str]] = {
    "skill-audit": ("skill-audit/judgment.md", "skill-audit/delegation-and-model.md")
}
# The skills whose modules a suite condition's owner imports, in the order its scripts put their folders first on
# sys.path, each found beside this skill: this skill's own scripts, then ejryan89-skill-core's, the folder this skill
# imports its own from. The record names their modules beside the owner's scripts.
SUITE_CORES = (
    ("ejryan89-code-review-core", Path(__file__).resolve().parent),
    ("ejryan89-skill-core", module_closure.SCRIPTS),
)


class SuiteCondition(NamedTuple):
    """A condition script the suite ships, which a manifest names as `suite:<name>` in place of a repository path.

    `owner` is the skill that ships it, which this skill cannot import, since the owner depends on it: the run starts
    `entry` from the owner's scripts folder by its path, under the condition protocol, and never puts that folder on
    sys.path. `hashed` names the owner's scripts the record identifies it by: the entry and every module of the
    owner's scripts folder it imports, which a cross-skill test holds to the entry's imports; the record names beside
    them every module of the SUITE_CORES they import, which `suite_condition_files` derives. `reads` are the
    snapshot paths it reads in any repository, declared by the suite so a manifest cannot narrow them; a manifest's
    own `reads` add the paths only that repository keeps, such as its trigger scenarios. A specialist it runs follows
    the suite profile of the same name and no other."""

    owner: str
    entry: str
    hashed: tuple[str, ...]
    reads: tuple[str, ...]


SUITE_CONDITIONS = {
    "skill-audit": SuiteCondition(
        owner="audit-skill",
        entry="review_input.py",
        hashed=("review_input.py", "skill_inventory.py", "audit_findings.py"),
        reads=(
            "**/skills/**",
            "deploy-meta/**",
            "agents/**",
            "docs/runtime-prompts/**",
            ".claude-plugin/**",
            "source.json",
        ),
    )
}
# The specialist a fixture's document stage reaches.
DESIGN_REVIEW_PROFILE = f"{SUITE_PROFILE_PREFIX}design-review"
# The stage a fixture's design document is at, which its pull.json may name as `document_stage`, and the one fixed
# sentence prepare puts in the design-review specialist's prompt for it. The stage is one of these names and never
# text a user wrote, so nothing but the document reaches a reviewer from the person who asked for the review. Each
# sentence points at the bar the profile's "Document stage" section sets.
DOCUMENT_STAGES = {
    "draft": (
        "Document stage: draft. The author marks this document an early iteration, so hold it to the draft bar under "
        '"Document stage" in your instructions: a section it has not written yet, an open question without an owner, '
        "and a requirement it says it will state later are SUGGESTION, while what it has written is judged in full."
    ),
    "review": (
        "Document stage: review. The document is meant to be built from as written, so hold it to the review bar "
        'under "Document stage" in your instructions, the severities they give.'
    ),
    "final": (
        "Document stage: final. The document is about to be built or is already approved, so hold it to the final "
        'bar under "Document stage" in your instructions: a placeholder such as TBD, TODO, or an empty section, and an '
        "open question without an owner that decides what is built, are MUST_FIX."
    ),
}
DEFAULT_DOCUMENT_STAGE = "review"
# The snapshot paths a condition may declare it reads: glob patterns, bounded as a repository's snapshot_exclude is.
MAX_CONDITION_READS = 100
MAX_READ_PATTERN_LENGTH = 200


GIT_STATUS_ALLOWED = {
    "PrepareGitRunner.__call__": (
        "passes git's result on unread: it keeps only a successful answer for reuse and returns every answer to its "
        "caller"
    ),
    "_run_git": "fails closed: any failure raises a RuntimeContractError naming git's stderr",
    "_runner_blob_reader.read": "fails closed: a blob git cannot print fails the runtime contract",
    "read_blob": "fails closed: a size or a blob git cannot give fails the runtime contract",
}
REMOTE_URL_READ_ALLOWED = {
    "verify_checkout_remote": "accepts a checkout by the URL git fetches from alone, since a github.com URL that git "
    "rewrites to a mirror or a path does not say where the checkout's commits came from",
}


# The presence reads and removals here that read a path they cannot stat, list, or remove as nothing there,
# each with why that is the answer it should give.
PRESENCE_ALLOWED = {
    "materialize_reviewer": "removes the folder it made, part way filled, before raising the failure that stopped it, "
    "which an error of the removal must not replace",
    "materialize_source_snapshot": "removes the folder it made, part way filled, before raising the failure that "
    "stopped it, which an error of the removal must not replace",
    "materialize_source_snapshot_from_github": "removes the folder it made, part way filled, before raising the "
    "failure that stopped it, which an error of the removal must not replace",
    "fetch_source_file": (
        "raises the replace's own PermissionError again unless the same content is already at the target; a target "
        "it cannot stat raises it again too"
    ),
}


# The schema version each reviewer manifest format has, by the name the contract's tables give it.
MANIFEST_FORMATS = {1: "entrypoint-manifest", 2: "specialists-manifest"}


# Reads blobs by id from a checkout's object store, yielding each one's exact bytes in the order asked.
BlobReader = Callable[[Path, Sequence[str]], Iterable[bytes]]
# Reads the first BINARY_PROBE_BYTES of one blob of a checkout's object store, given its id and its size, and no more.
BlobPrefixReader = Callable[[Path, str, int], bytes]
# A snapshot path with its content bytes when the snapshot keeps it, or the reason it leaves the path out.
SnapshotMember = tuple[str, bytes | str]


def output_bytes(text: str) -> bytes:
    """The exact bytes a runner decoded to `text`."""
    return text.encode("utf-8", "surrogateescape")


def has_undecodable(text: str) -> bool:
    """Whether a runner's output holds a byte that is not UTF-8, which surrogateescape keeps as a lone surrogate."""
    return any("\udc80" <= character <= "\udcff" for character in text)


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


@dataclass(frozen=True)
class PathRoom:
    """How long a path below a snapshot root may be, in UTF-16 code units: a file's, and the folder it is in."""

    file: int
    folder: int


def path_room(destination: Path) -> PathRoom:
    """The room a snapshot written at `destination` leaves each path below it, once the root and the separator after
    it are counted against what this process can write."""
    used = _utf16_units(str(destination.absolute())) + 1
    file_limit, folder_limit = _path_limits()
    return PathRoom(file_limit - used, folder_limit - used)


def _path_limits() -> tuple[int, int]:
    """The longest whole path, in UTF-16 code units, at which this process can write a file and create a folder.

    Without long-path support, MAX_PATH holds a path and its terminating NUL, and CreateDirectory keeps 12 more of it
    for an 8.3 file name. With it, an NT path holds 32,767 units counted with the volume's device name, such as
    `\\Device\\HarddiskVolume3`, in place of the drive, so MAX_PATH of them are left for that name.
    The shorter limits hold on macOS and Linux too, so a snapshot holds the paths a Windows reviewer could write
    wherever it is made.
    """
    if long_paths_enabled():
        return LONG_PATH_UNITS - MAX_PATH, LONG_PATH_UNITS - MAX_PATH
    return MAX_PATH - 1, MAX_PATH - 12 - 1


def _utf16_units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _segments(relative: str) -> list[str]:
    return relative.split("/")


# Every reason the snapshot cannot hold a head path as it is named, in the order they are checked. A path one applies
# to is an `unsafe-path` exclusion: recorded, never written, and a coverage gap only for a pull request that changes it,
# so every other file is still reviewed. The first rule comes first because its path has no UTF-16 length.
UNSAFE_PATH_RULES: tuple[tuple[str, Callable[[str, PathRoom], bool]], ...] = (
    (
        "bytes that are not UTF-8: the path has no exact name to write, so it is recorded with U+FFFD for each byte",
        lambda relative, room: has_undecodable(relative),
    ),
    (
        'a reserved character (< > : " | ? *) or a control character in a segment: Windows refuses it in a name',
        lambda relative, room: any(WINDOWS_UNSAFE.search(segment) for segment in _segments(relative)),
    ),
    (
        "a backslash in a segment: Windows reads it as a folder separator, so the file would land in another folder",
        lambda relative, room: "\\" in relative,
    ),
    (
        "a segment ending in a dot or a space: Windows drops it, so the file would be written under another name",
        lambda relative, room: any(segment.endswith((".", " ")) for segment in _segments(relative)),
    ),
    (
        "a reserved device name as a segment, with or without an extension: Windows opens the device, not a file",
        lambda relative, room: any(is_reserved_device_name(segment) for segment in _segments(relative)),
    ),
    (
        f"a segment over {MAX_SEGMENT_UNITS} UTF-16 code units: no Windows file system holds a longer name",
        lambda relative, room: any(_utf16_units(segment) > MAX_SEGMENT_UNITS for segment in _segments(relative)),
    ),
    (
        "a path longer than the room the snapshot root leaves a file",
        lambda relative, room: _utf16_units(relative) > room.file,
    ),
    (
        "a folder longer than the room the snapshot root leaves a folder",
        lambda relative, room: _utf16_units(relative.rpartition("/")[0]) > room.folder,
    ),
)


def unsafe_path_reason(relative: str, room: PathRoom) -> str | None:
    """Why the snapshot cannot hold this head path as named, from UNSAFE_PATH_RULES, or None when it can."""
    return next((reason for reason, applies in UNSAFE_PATH_RULES if applies(relative, room)), None)


# A path the snapshot leaves out because the repository's configured snapshot_exclude matches it.
Exclusion = Callable[[str], bool]


def _never_excluded(relative: str) -> bool:
    return False


def glob_matcher(pattern: str) -> Exclusion:
    """Whether a snapshot-relative path matches one snapshot_exclude glob, ignoring case, as a whole path.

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


def configured_exclusion(patterns: Sequence[str]) -> Exclusion:
    """Whether any of a repository's snapshot_exclude globs matches a snapshot-relative path."""
    matchers = [glob_matcher(pattern) for pattern in patterns]
    if not matchers:
        return _never_excluded
    return lambda relative: any(matches(relative) for matches in matchers)


def suite_profile_path(profile: str) -> Path:
    """The suite's file a `suite:<name>` profile names."""
    name = profile.removeprefix(SUITE_PROFILE_PREFIX)
    if not is_suite_profile(profile) or name not in SUITE_PROFILES:
        raise RuntimeContractError(f"No suite profile is named {profile!r}")
    return SUITE_REFERENCES / SUITE_PROFILES[name]


def suite_profile_files(profile: str) -> dict[str, Path]:
    """Each file of the suite a `suite:<name>` profile's reviewer reads, by the `suite:` reference its hash is kept
    under: the profile, then the files SUITE_PROFILE_FILES gives it."""
    files = {profile: suite_profile_path(profile)}
    for relative in SUITE_PROFILE_FILES.get(profile.removeprefix(SUITE_PROFILE_PREFIX), ()):
        files[f"{SUITE_PROFILE_PREFIX}{relative}"] = SUITE_REFERENCES.joinpath(*PurePosixPath(relative).parts)
    return files


def suite_profile_hashes(manifest: dict[str, Any]) -> dict[str, str]:
    """The SHA-256 of each file of each suite profile a validated manifest names, by its `suite:` reference."""
    return {
        reference: hashlib.sha256(path.read_bytes()).hexdigest()
        for profile in suite_profiles(manifest)
        for reference, path in suite_profile_files(profile).items()
    }


def suite_condition_hashes(manifest: dict[str, Any]) -> dict[str, str]:
    """The SHA-256 of each script of each suite condition a validated manifest names, by its `suite:` reference."""
    return {
        reference: hashlib.sha256(path.read_bytes()).hexdigest()
        for script in suite_condition_scripts(manifest)
        for reference, path in suite_condition_files(script).items()
    }


def is_suite_condition(condition: dict[str, Any]) -> bool:
    """Whether a validated condition runs a script the suite ships rather than a repository file."""
    return bool(condition["script"].startswith(SUITE_PROFILE_PREFIX))


def suite_condition(reference: str) -> SuiteCondition:
    """The condition a validated `suite:<name>` script names."""
    name = reference.removeprefix(SUITE_PROFILE_PREFIX)
    if not reference.startswith(SUITE_PROFILE_PREFIX) or name not in SUITE_CONDITIONS:
        raise RuntimeContractError(f"No suite condition is named {reference!r}")
    return SUITE_CONDITIONS[name]


def suite_condition_files(reference: str) -> dict[str, Path]:
    """Each script a `suite:<name>` condition is identified by, the entry first, by the `suite:` reference its hash is
    kept under, `suite:<owner>/scripts/<file>`, found in the owner's scripts folder beside this skill, then each module
    of the SUITE_CORES those scripts import, directly or through another, under `suite:<core>/scripts/<module>.py`.
    An owner that is not deployed there, or a script it lacks, is refused with the remedy, so no review runs without
    the condition its manifest asks for."""
    condition = suite_condition(reference)
    found = skill_roots.find_sibling_scripts(condition.owner)
    if isinstance(found, str):
        raise RuntimeContractError(f"{reference} needs the {condition.owner} skill deployed beside this one: {found}")
    files: dict[str, Path] = {}
    for name in condition.hashed:
        path = found / name
        reason = file_presence.refusal_reason(path)
        if reason is not None:
            raise RuntimeContractError(
                f"{reference} needs {condition.owner}'s {name}, but {path} {reason}; "
                f"deploy {condition.owner} from a source that ships it"
            )
        files[f"{SUITE_PROFILE_PREFIX}{condition.owner}/scripts/{name}"] = path
    return {**files, **_core_modules(files.values())}


def _core_modules(scripts: Iterable[Path]) -> dict[str, Path]:
    """Each module of the SUITE_CORES the files at `scripts` import, directly or through another, by the `suite:`
    reference its hash is kept under, sorted; a name is taken from the first core that has it, as the owner's
    sys.path finds it. The owner imports the cores beside it, which are this skill's, since a deployment puts every
    skill of a source in one skills folder."""
    found: dict[str, Path] = {}
    seen: set[str] = set()
    pending = list(scripts)
    while pending:
        for name in sorted(module_closure.imported_names(pending.pop().read_text(encoding="utf-8")) - seen):
            seen.add(name)
            for skill, folder in SUITE_CORES:
                if file_presence.is_present(path := folder / f"{name}.py", other_is_absent=True):
                    found[f"{SUITE_PROFILE_PREFIX}{skill}/scripts/{name}.py"] = path
                    pending.append(path)
                    break
    return dict(sorted(found.items()))


def suite_copies_differ(reference: str, source_root: Path) -> list[str] | None:
    """The source path, `skills/<skill>/scripts/<file>`, of each file a `suite:<name>` condition measures with whose
    copy in `source_root`, a pull request's snapshot, is not the same bytes, sorted; None when nothing stands in the
    snapshot at any of those paths or at the entry's skill folder, as in every repository but the suite's own. Only
    the suite's own file names are compared, the snapshot's bytes are only compared, and a copy that is not a plain
    file inside the snapshot, a link, a folder, or nothing included, differs and is never read, the entry's too, so
    a pull request that takes the entry away has the rest compared still."""
    root = resolved_path(source_root)
    copies = {
        f"skills/{name.removeprefix(SUITE_PROFILE_PREFIX)}": deployed
        for name, deployed in suite_condition_files(reference).items()
    }
    entry_skill = PurePosixPath(next(iter(copies))).parts[:2]
    places = [*(PurePosixPath(relative).parts for relative in copies), entry_skill]
    if not any(file_presence.is_occupied(source_root.joinpath(*parts)) for parts in places):
        return None
    differs: list[str] = []
    for relative, deployed in copies.items():
        copy = source_root.joinpath(*PurePosixPath(relative).parts)
        held = within(resolved_path(copy), root, strict=True) and is_plain_file(copy)
        if not held or copy.read_bytes() != deployed.read_bytes():
            differs.append(relative)
    return sorted(differs)


def suite_condition_scripts(manifest: dict[str, Any]) -> list[str]:
    """The distinct suite condition scripts a validated manifest's conditions name, in order."""
    if manifest.get("kind") != "specialists":
        return []
    conditions = manifest["conditions"].values()
    return list(dict.fromkeys(condition["script"] for condition in conditions if is_suite_condition(condition)))


def suite_profiles(manifest: dict[str, Any]) -> list[str]:
    """The distinct suite profiles a validated manifest's specialists name, in order."""
    if manifest.get("kind") != "specialists":
        return []
    profiles = [specialist["profile"] for specialist in manifest["specialists"]]
    return list(dict.fromkeys(profile for profile in profiles if is_suite_profile(profile)))


def _profile(value: Any, field: str) -> str:
    """A specialist's profile: a repository path, or `suite:<name>` for one the suite ships."""
    profile = READ.string(value, field)
    if profile.startswith(SUITE_PROFILE_PREFIX):
        if profile.removeprefix(SUITE_PROFILE_PREFIX) not in SUITE_PROFILES:
            shipped = ", ".join(f"{SUITE_PROFILE_PREFIX}{name}" for name in sorted(SUITE_PROFILES))
            raise RuntimeContractError(f"{field} names no suite profile: {profile!r}; the suite ships {shipped}")
        return profile
    return _safe_relative_path(profile, field)


def _path_list(value: Any, field: str) -> list[str]:
    return READ.array(value, field, _safe_relative_path)


def _regex_list(value: Any, field: str, *, required: bool) -> list[str]:
    patterns = READ.array(value, field, READ.string, nonempty=required)
    for index, pattern in enumerate(patterns):
        try:
            re.compile(pattern)
        except (re.error, OverflowError, RecursionError) as exc:
            raise RuntimeContractError(f"{field}[{index}] is not a valid regular expression: {exc}") from exc
    return patterns


# The conventional-commit types a title route may name: those of the Conventional Commits specification and the
# convention it grew from, which a pull request's title opens with, as in `fix(scope): ...`.
TITLE_TYPES = ("build", "chore", "ci", "docs", "feat", "fix", "perf", "refactor", "revert", "style", "test")


def title_type(title: str) -> str | None:
    """The conventional-commit type a pull request's title opens with: the lowercase letters before an optional
    `(scope)`, an optional `!`, a colon, and a space, as in `fix(code-review): ...`; None for a title with none. Read
    by position, one character at a time, with no regular expression, so a title of any length is read in one pass."""
    letters = len(title) - len(title.lstrip("abcdefghijklmnopqrstuvwxyz"))
    kind, rest = title[:letters], title[letters:]
    if not kind:
        return None
    if rest.startswith("("):
        close = rest.find(")")
        if close <= 1 or "(" in rest[1:close]:
            return None
        rest = rest[close + 1 :]
    rest = rest.removeprefix("!")
    return kind if rest.startswith(": ") else None


def _reads_source(value: object, path: str) -> bool | str:
    """A specialist's `reads_source`: true, READS_EACH_FILE, or false for null or absent. Any other value is refused,
    as `true` never passes for `1`, so a manifest a later release writes with a hold this one does not know is never
    taken for a weaker one."""
    read = READ.optional(READ.one_of, value, path, (True, False, READS_EACH_FILE))
    return read if read is not None else False


def _pull_request_inputs(specialist: dict[str, Any], path: str, *, shares: bool) -> dict[str, Any]:
    """A specialist's `title_types` and `inputs`, each left out when the manifest leaves it out or null; each in its
    catalogue's order.

    Either one that leaves a file or a comment to the author's say, a title route or withheld comments, needs
    `shares_files`, so another reviewer still reviews every file and gives every comment its disposition."""
    settings: dict[str, Any] = {}
    types = READ.optional(
        READ.array,
        specialist.get("title_types"),
        f"{path}.title_types",
        lambda value, where: READ.one_of(value, where, TITLE_TYPES),
        nonempty=True,
    )
    if types is not None:
        if len(set(types)) != len(types):
            raise RuntimeContractError(f"{path}.title_types names a type twice")
        if not shares:
            raise RuntimeContractError(f"{path}.title_types routes on the author's title, so it needs shares_files")
        settings["title_types"] = [kind for kind in TITLE_TYPES if kind in types]
    given = READ.optional(
        READ.array,
        specialist.get("inputs"),
        f"{path}.inputs",
        lambda value, where: READ.one_of(value, where, PULL_REQUEST_INPUTS),
    )
    if given is not None:
        if len(set(given)) != len(given):
            raise RuntimeContractError(f"{path}.inputs names an input twice")
        if "comments" not in given and not shares:
            raise RuntimeContractError(f"{path}.inputs leaves out comments, so it needs shares_files")
        settings["inputs"] = [name for name in PULL_REQUEST_INPUTS if name in given]
    return settings


def _size_effort(value: object, path: str, effort: str | None) -> dict[str, Any]:
    """A specialist's `size_effort`, as `{"size_effort": {...}}` with only the thresholds it gives, or nothing when
    the manifest leaves it out or null. Its effort must rank above the specialist's own `effort`, which it would
    otherwise never raise."""
    given = READ.optional(READ.json_object, value, path, required={"effort"}, optional=SIZE_EFFORT_THRESHOLDS)
    if given is None:
        return {}
    raised = READ.one_of(given["effort"], f"{path}.effort", REVIEWER_EFFORTS)
    size: dict[str, Any] = {
        name: READ.integer(given[name], f"{path}.{name}", minimum=1, maximum=MAX_SIZE_THRESHOLD)
        for name in SIZE_EFFORT_THRESHOLDS
        if name in given
    }
    if not size:
        raise RuntimeContractError(f"{path} needs {' or '.join(SIZE_EFFORT_THRESHOLDS)}")
    if effort is not None and REVIEWER_EFFORT_ORDER.index(raised) <= REVIEWER_EFFORT_ORDER.index(effort):
        raise RuntimeContractError(f"{path}.effort must be above the specialist's effort, {effort}")
    return {"size_effort": {**size, "effort": raised}}


def specialist_inputs(specialist: dict[str, Any]) -> tuple[str, ...]:
    """The pull-request texts a validated specialist, or a planned role, is given."""
    return tuple(specialist.get("inputs", DEFAULT_PULL_REQUEST_INPUTS))


def _require_suite_pairing(path: str, profile: str, script: str | None, *, shares: bool, cites: bool) -> None:
    """A suite condition and the suite profile of its name go together: the profile judges only the lines the
    condition measured, and the condition's lines are untrusted measurements no other profile is written to judge.
    Its specialist shares its files, since the condition closes its route whenever nothing it measured changed, which
    would otherwise leave a file only it matched unreviewed, and cites, since a finding about a line a status line
    names sits on the script's added line and cites the Markdown line."""
    paired = profile.removeprefix(SUITE_PROFILE_PREFIX) if is_suite_profile(profile) else None
    if paired in SUITE_CONDITIONS and script != profile:
        raise RuntimeContractError(
            f"{path}.profile {profile} judges what its suite condition measured, so its when must name a condition "
            f"whose script is {profile}"
        )
    if script is None or not script.startswith(SUITE_PROFILE_PREFIX):
        return
    if profile != script:
        raise RuntimeContractError(
            f"{path}.when names a condition whose script is {script}, whose lines only the profile {script} is "
            f"written to judge, so its profile must be {script}"
        )
    if not shares:
        raise RuntimeContractError(
            f"{path} runs {script}, which closes its route when nothing it measured changed, so it needs shares_files"
        )
    if not cites:
        raise RuntimeContractError(f"{path}.profile {profile} cites the line each finding judges, so it needs cites")


def _validate_specialists(value: dict[str, Any]) -> dict[str, Any]:
    root = MANIFEST_FORMATS[2]
    conditions = READ.json_object(value["conditions"], f"{root}.conditions")
    normalized_conditions: dict[str, dict[str, Any]] = {}
    for key, condition in conditions.items():
        name = READ.string(key, f"a key of {root}.conditions")
        if not SLUG.fullmatch(name):
            raise RuntimeContractError(f"Adapter condition name is invalid: {name!r}")
        path = f"{root}.conditions.{name}"
        READ.json_object(condition, path, required={"script"}, optional={"reads"})
        script = READ.string(condition["script"], f"{path}.script")
        if script.startswith(SUITE_PROFILE_PREFIX):
            if script.removeprefix(SUITE_PROFILE_PREFIX) not in SUITE_CONDITIONS:
                shipped = ", ".join(f"{SUITE_PROFILE_PREFIX}{shipped}" for shipped in sorted(SUITE_CONDITIONS))
                raise RuntimeContractError(
                    f"{path}.script names no suite condition: {script!r}; the suite ships {shipped}"
                )
            normalized_conditions[name] = {"script": script}
        else:
            normalized_conditions[name] = {"script": _safe_relative_path(script, f"{path}.script")}
        if "reads" in condition:
            # Matched as snapshot_exclude globs are (`glob_matcher`), so validated as they are.
            normalized_conditions[name]["reads"] = validate_glob_patterns(
                condition["reads"],
                f"{path}.reads",
                maximum_patterns=MAX_CONDITION_READS,
                maximum_length=MAX_READ_PATTERN_LENGTH,
                reader=READ,
            )
    specialists = READ.array(value["specialists"], f"{root}.specialists", nonempty=True)
    normalized_specialists = []
    seen: set[str] = set()
    for index, specialist in enumerate(specialists):
        path = f"{root}.specialists[{index}]"
        READ.json_object(specialist, path, required=SPECIALIST_KEYS, optional=OPTIONAL_SPECIALIST_KEYS)
        model = READ.optional(READ.one_of, specialist.get("model"), f"{path}.model", REVIEWER_MODELS)
        effort = READ.optional(READ.one_of, specialist.get("effort"), f"{path}.effort", REVIEWER_EFFORTS)
        shares = READ.optional(READ.boolean, specialist.get("shares_files"), f"{path}.shares_files")
        reads_source = _reads_source(specialist.get("reads_source"), f"{path}.reads_source")
        cites = READ.optional(READ.boolean, specialist.get("cites"), f"{path}.cites")
        identity = READ.string(specialist["id"], f"{path}.id")
        if not SLUG.fullmatch(identity) or identity in seen | {GENERIC_SPECIALIST}:
            raise RuntimeContractError(f"{path}.id is invalid or duplicated")
        seen.add(identity)
        category = READ.string(specialist["category"], f"{path}.category")
        when = READ.optional(READ.string, specialist["when"], f"{path}.when")
        if when is not None and when not in normalized_conditions:
            raise RuntimeContractError(f"{path}.when names an undeclared condition")
        profile = _profile(specialist["profile"], f"{path}.profile")
        _require_suite_pairing(
            path,
            profile,
            None if when is None else normalized_conditions[when]["script"],
            shares=bool(shares),
            cites=bool(cites),
        )
        normalized_specialists.append(
            {
                "id": identity,
                "category": category.strip(),
                "profile": profile,
                "include": _regex_list(specialist["include"], f"{path}.include", required=True),
                "exclude": _regex_list(specialist["exclude"], f"{path}.exclude", required=False),
                "resources": _path_list(specialist["resources"], f"{path}.resources"),
                "when": when,
                **({"model": model} if model is not None else {}),
                **({"effort": effort} if effort is not None else {}),
                **({"shares_files": True} if shares else {}),
                **({"reads_source": reads_source} if reads_source else {}),
                **({"cites": True} if cites else {}),
                **_pull_request_inputs(specialist, path, shares=bool(shares)),
                **_size_effort(specialist.get("size_effort"), f"{path}.size_effort", effort),
            }
        )
    return {
        "conditions": normalized_conditions,
        "specialists": normalized_specialists,
    }


def declared_reviewer_files(manifest: dict[str, Any]) -> list[str]:
    """Every trusted repository file a validated manifest declares, once each, in order. A suite profile is not one."""
    if manifest.get("kind") == "specialists":
        files = list(manifest["resources"])
        for specialist in manifest["specialists"]:
            profile = specialist["profile"]
            files.extend([*([] if is_suite_profile(profile) else [profile]), *specialist["resources"]])
        files.extend(
            condition["script"] for condition in manifest["conditions"].values() if not is_suite_condition(condition)
        )
        return list(dict.fromkeys(files))
    return [manifest["entrypoint"], *manifest["resources"], *manifest["agent_profiles"]]


def _specialists_manifest_roles(manifest: dict[str, Any]) -> list[list[str]]:
    """A specialists manifest's repository files by role, each read from its own commit: the top-level resources,
    the specialists' profiles, their own resources (guidelines, read from the base when it has them), and the
    condition scripts (read from beside a local manifest when there is one). Several specialists may name one
    profile or guideline, and several conditions one script; a suite profile is no repository file."""
    specialists = manifest["specialists"]
    return [
        list(manifest["resources"]),
        [specialist["profile"] for specialist in specialists if not is_suite_profile(specialist["profile"])],
        [path for specialist in specialists for path in specialist["resources"]],
        [condition["script"] for condition in manifest["conditions"].values() if not is_suite_condition(condition)],
    ]


def validate_adapter_manifest(value: Any) -> dict[str, Any]:
    version = _manifest_version(value)
    root = MANIFEST_FORMATS[version]
    _validate_supports(value["supports"], root)
    _validate_capabilities(value["required_capabilities"], root)
    if version == 2:
        return _normalized_specialists_manifest(value)
    return _normalized_entrypoint_manifest(value)


def _manifest_version(value: Any) -> int:
    """The schema version of a manifest whose fields match it and whose protocol version and id are valid."""
    manifest = READ.json_object(value, "manifest")
    version = READ.integer(manifest.get("schema_version"), "manifest.schema_version")
    root = MANIFEST_FORMATS.get(version, MANIFEST_FORMATS[1])
    expected_keys = SPECIALIST_MANIFEST_KEYS if version == 2 else MANIFEST_KEYS
    optional_keys = OPTIONAL_SPECIALIST_MANIFEST_KEYS if version == 2 else set()
    READ.json_object(manifest, root, required=expected_keys, optional=optional_keys)
    if (
        version not in MANIFEST_FORMATS
        or READ.integer(manifest["protocol_version"], f"{root}.protocol_version") != ADAPTER_PROTOCOL_VERSION
    ):
        raise RuntimeContractError("Adapter manifest protocol version is unsupported")
    if not SLUG.fullmatch(READ.string(manifest["id"], f"{root}.id")):
        raise RuntimeContractError("Adapter manifest id is invalid")
    return version


def _validate_supports(supports: Any, root: str) -> None:
    modes = READ.array(
        supports,
        f"{root}.supports",
        lambda item, path: READ.one_of(item, path, ("initial", "re-review")),
        nonempty=True,
    )
    if len(set(modes)) != len(modes):
        raise RuntimeContractError("Adapter supports must contain unique supported modes")


def _validate_capabilities(capabilities: Any, root: str) -> None:
    names = READ.array(capabilities, f"{root}.required_capabilities", READ.string)
    if len(set(names)) != len(names):
        raise RuntimeContractError("Adapter required_capabilities is invalid")


def _normalized_specialists_manifest(value: dict[str, Any]) -> dict[str, Any]:
    """A specialists manifest (schema 2) with its paths normalized, once its kind, uncovered policy, specialists, and
    declared files are valid. Whether it lists agent-delegation is negotiated when a review starts: listing it keeps
    its specialists off an inline review."""
    root = MANIFEST_FORMATS[2]
    READ.one_of(value["kind"], f"{root}.kind", ("specialists",))
    if "uncovered" in value:
        READ.one_of(value["uncovered"], f"{root}.uncovered", UNCOVERED_POLICIES)
    if "finding_categories" in value:
        _validate_finding_categories(value["finding_categories"])
    if "fallback_finding_category" in value and READ.string(
        value["fallback_finding_category"], f"{root}.fallback_finding_category"
    ) not in value.get("finding_categories", []):
        raise RuntimeContractError("Adapter fallback_finding_category must be one of its finding_categories")
    normalized = dict(value)
    normalized["resources"] = _path_list(value["resources"], f"{root}.resources")
    normalized.update(_validate_specialists(value))
    design = READ.optional(
        READ.json_object, value.get("design_pass"), f"{root}.design_pass", required={"include"}, optional={"exclude"}
    )
    if design is None:
        normalized.pop("design_pass", None)
    else:
        normalized["design_pass"] = {
            "include": _regex_list(design["include"], f"{root}.design_pass.include", required=True),
            "exclude": _regex_list(design.get("exclude", []), f"{root}.design_pass.exclude", required=False),
        }
    # Null, as for design_pass, validates to an absent key: the manifest opts into no language.
    if value.get("language_guidance") is None:
        normalized.pop("language_guidance", None)
    else:
        normalized["language_guidance"] = _language_guidance(value["language_guidance"], f"{root}.language_guidance")
    # A file has one role, so one purpose and one source: a guideline that is also a shared resource would be read
    # from the base for one and the trusted ref for the other. A list that names a file twice is a mistake.
    roles = [set(role) for role in _specialists_manifest_roles(normalized)]
    lists = [normalized["resources"], *(specialist["resources"] for specialist in normalized["specialists"])]
    if sum(map(len, roles)) != len(set().union(*roles)) or any(len(set(paths)) != len(paths) for paths in lists):
        raise RuntimeContractError("Adapter declares a file more than once")
    _refuse_reserved_paths(declared_reviewer_files(normalized))
    return normalized


def _language_guidance(value: Any, field: str) -> list[str]:
    """A manifest's `language_guidance`: distinct `suite:<name>` references to languages the suite ships, from a fixed
    catalogue (the suite's language map), never a path, so a manifest reaches no other file through one."""
    names = READ.array(value, field, READ.string, nonempty=True)
    if len(set(names)) != len(names):
        raise RuntimeContractError(f"{field} names a language twice")
    try:
        shipped = suite_language_names()
    except LanguageError as exc:
        raise RuntimeContractError(f"{field} cannot be checked: {exc}") from exc
    for index, name in enumerate(names):
        if name not in shipped:
            raise RuntimeContractError(
                f"{field}[{index}] names no language the suite ships: {name!r}; the suite ships {', '.join(shipped)}"
            )
    return names


def _validate_finding_categories(categories: Any) -> None:
    """A non-empty list of distinct category names, each one line of plain text a prompt can list."""
    names = READ.array(
        categories,
        f"{MANIFEST_FORMATS[2]}.finding_categories",
        lambda item, path: READ.string(item, path, trimmed=True, maximum=FINDING_CATEGORY_MAXIMUM_LENGTH),
        nonempty=True,
    )
    if any(re.search(r'[\r\n`"|]', name) for name in names) or len({name.casefold() for name in names}) != len(names):
        raise RuntimeContractError(
            "Adapter finding_categories must be a non-empty list of distinct one-line names of at most "
            f"{FINDING_CATEGORY_MAXIMUM_LENGTH} characters, without backticks, quotes, or pipes"
        )


def _refuse_reserved_paths(declared: list[str]) -> None:
    """Refuse a declared file at the path of the materialization record, in any case: on a file system that ignores
    case, the record would replace it after its hash is taken."""
    if any(path.casefold() == MATERIALIZATION_FILE for path in declared):
        raise RuntimeContractError("Adapter declares a reserved path")


def _normalized_entrypoint_manifest(value: dict[str, Any]) -> dict[str, Any]:
    """An entrypoint manifest (schema 1) with its paths normalized, once each is safe, none is declared twice, and
    none is the reserved materialization record."""
    root = MANIFEST_FORMATS[1]
    entrypoint = _safe_relative_path(value["entrypoint"], f"{root}.entrypoint")
    normalized_resources = _path_list(value["resources"], f"{root}.resources")
    normalized_agents = _path_list(value["agent_profiles"], f"{root}.agent_profiles")
    declared = [entrypoint, *normalized_resources, *normalized_agents]
    if len(set(declared)) != len(declared):
        raise RuntimeContractError("Adapter declares a file more than once")
    _refuse_reserved_paths(declared)
    normalized = dict(value)
    normalized["entrypoint"] = entrypoint
    normalized["resources"] = normalized_resources
    normalized["agent_profiles"] = normalized_agents
    return normalized


def negotiate_capabilities(runtime: str, required: Iterable[str], *, dispatch: DispatchMode = "subagents") -> set[str]:
    """The capabilities a review dispatched this way on this runtime offers, once it offers every required one.

    An inline review offers only what its runtime and INLINE_CAPABILITIES both do. The runtime's own lack is named
    first, so a runtime that cannot delegate says so whichever way its review is dispatched.
    """
    available = RUNTIME_CAPABILITIES.get(runtime)
    if available is None:
        raise RuntimeContractError(f"Unknown runtime host: {runtime}")
    wanted = set(required)
    missing = sorted(wanted - available)
    if missing:
        raise RuntimeContractError(f"Runtime {runtime} lacks required capabilities: {listed_names(missing, line=str)}")
    if dispatch != "inline":
        return available
    missing = sorted(wanted - INLINE_CAPABILITIES)
    if missing:
        raise RuntimeContractError(f"Inline review lacks required capabilities: {', '.join(missing)}")
    return available & INLINE_CAPABILITIES


def _stated_dispatches(runtime: str) -> Mapping[str, DispatchMode]:
    """A runtime's row of REVIEW_DISPATCHES; a runtime with none is refused."""
    dispatches = REVIEW_DISPATCHES.get(runtime)
    if dispatches is None:
        raise RuntimeContractError(f"Unknown runtime host: {runtime}")
    return dispatches


def choose_dispatch(runtime: str, kind: str, *, inline: bool = False) -> DispatchMode:
    """How a run's roles are worked: inline when asked, otherwise as REVIEW_DISPATCHES states for the runtime and the
    reviewer's kind."""
    dispatches = _stated_dispatches(runtime)
    return "inline" if inline else dispatches[kind]


def resolve_runtime(configured: str, host: str | None = None) -> str:
    """The configured runtime, else the host the orchestrating session states, else the first CLI installed, as
    ejryan89-skill-core's locator finds it: on PATH, else in WinGet's Links folder.

    What is installed does not say which CLI is orchestrating, so it is only the fallback.
    """
    if configured != "auto":
        _stated_dispatches(configured)
        return configured
    if host is not None:
        _stated_dispatches(host)
        return host
    for runtime in REVIEW_DISPATCHES:
        if find_executable(RUNTIME_NAMES[runtime]):
            return runtime
    raise RuntimeContractError("No supported local runtime host is available")


def git_in(checkout: Path, runner: Runner, *arguments: str) -> GitResult:
    """Run git in the checkout through ejryan89-skill-core's client, whose `runner` tests replace.

    git reads no stdin, shows no prompt, and stops at the client's time limit, so a fetch from a private remote with
    an expired credential fails instead of waiting on a credential prompt. git that cannot run or finish breaks the
    contract like a failed command; one that runs and fails returns its result for the caller to judge.
    """
    try:
        return GitClient(runner).run(arguments, directory=checkout)
    except GitError as exc:
        raise RuntimeContractError(f"{command_name(arguments)} failed in {checkout}: {exc}") from exc


def git_reason(arguments: Sequence[str], result: GitResult) -> str:
    """Why a git command that ran failed, on one bounded line, as `reason_line` gives it: git's stderr, or, when it
    printed none, the subcommand and the exit code, as git_client's failure_message gives them."""
    return reason_line(failure_message(arguments, result))


# A full object id, alone or peeled to a kind: what it names cannot change while the object exists.
FULL_OBJECT_NAME = re.compile(f"(?:{GIT_OBJECT_ID.pattern})" + r"(?:\^\{(?:commit|tree|blob)\})?")
# The git subcommands that only read: run through a PrepareGitRunner, they leave its kept answers in place.
READ_ONLY_GIT = frozenset({"cat-file", "check-ref-format", "ls-remote", "ls-tree", "rev-parse"})


def _reused_query(arguments: Sequence[str]) -> bool:
    """Whether one prepare may answer these git arguments from an earlier identical call: origin's URL, which only a
    command that is not a read can change, or a query of an object by its full id, whose answer never changes."""
    match list(arguments):
        case ["remote", "get-url", "origin"]:
            return True
        case ["rev-parse", "--verify", name] | ["cat-file", "-e", name]:
            return bool(FULL_OBJECT_NAME.fullmatch(name))
        case ["ls-tree", *rest]:
            treeish = next((argument for argument in rest if not argument.startswith("-")), "")
            return bool(FULL_OBJECT_NAME.fullmatch(treeish))
        case _:
            return False


def _read_only(arguments: Sequence[str]) -> bool:
    """Whether git only reads with these arguments; one this cannot tell is taken as one that may write."""
    match list(arguments):
        case [command, *_] if command in READ_ONLY_GIT:
            return True
        case ["remote", "get-url", name]:
            return not name.startswith("-")
        case _:
            return False


class PrepareGitRunner:
    """The git runner of one prepare, used by one thread: a query `_reused_query` accepts is answered from the first
    successful answer to the identical command, `git -C <checkout>` and every argument, so the same checkout's origin
    and the same full object id are asked once. A failed answer is never kept. Any command that is not a read, such
    as a fetch or `remote set-url`, drops every kept answer before and after it runs, so nothing a ref or the remote
    could have changed outlives it. Each prepare makes its own, so nothing outlives the prepare either.

    It keeps git's answers, never a verdict: verify_checkout_remote still compares a kept URL with the repository it
    is asked about, and a commit's resolution is still compared with the commit expected."""

    def __init__(self, runner: Runner) -> None:
        self.runner = runner
        self._answers: dict[tuple[str, ...], GitResult] = {}

    def __call__(self, command: Sequence[str], timeout: float) -> GitResult:
        key = tuple(command)
        named = len(key) >= 3 and key[0] == "git" and key[1] == "-C"  # git in a named checkout, as GitClient runs it
        arguments = key[3:] if named else ()
        if not _read_only(arguments):
            self._answers.clear()
            try:
                return self.runner(command, timeout)
            finally:
                self._answers.clear()
        if not _reused_query(arguments):
            return self.runner(command, timeout)
        kept = self._answers.get(key)
        if kept is not None:
            return kept
        result: GitResult = self.runner(command, timeout)
        if result.returncode == 0:
            self._answers[key] = result
        return result


def _run_git(checkout: Path, runner: Runner, *arguments: str) -> str:
    """What git printed on stdout, whole, so a name it lists keeps every character; a one-line answer is read through
    git_client.output_line. A failure is named by git's stderr on one bounded line, as `reason_line` gives it, its first
    stdout line when it printed no stderr, or the subcommand and the exit code when it printed neither."""
    result = git_in(checkout, runner, *arguments)
    if result.returncode != 0:
        detail = reason_line(result.stderr) or reason_line(output_line(result.stdout)) or git_reason(arguments, result)
        raise RuntimeContractError(output_bytes(detail).decode("utf-8", "replace"))
    return result.stdout


def _normalize_remote(value: str) -> str:
    repository = github_repository(value)
    if repository is None:
        raise RuntimeContractError("Checkout origin is not a recognizable GitHub remote")
    return repository.lower()


def verify_checkout_remote(checkout: Path, repository: str, runner: Runner = subprocess_runner) -> None:
    expected = validate_repository_identity(repository)
    actual = _normalize_remote(output_line(_run_git(checkout, runner, "remote", "get-url", "origin")))
    if actual != expected:
        raise RuntimeContractError(f"Checkout origin mismatch: expected {expected}, found {actual}")


def resolve_reviewer_commit(
    checkout: Path,
    trusted_ref: str,
    *,
    head_sha: str,
    runner: Runner = subprocess_runner,
) -> str:
    """The commit a trusted ref names in the checkout, judged after git resolves it as `reviewer_ref_commit` judges
    one, and never the pull request's head."""
    try:
        commit = reviewer_ref_commit(trusted_ref, directory=checkout, where=f"in {checkout}", runner=runner)
    except ConfigurationError as exc:
        raise RuntimeContractError(str(exc)) from exc
    if commit == head_sha.lower():
        raise RuntimeContractError("Trusted reviewer ref resolves to the pull-request head")
    return commit


def resolve_base_commit(
    checkout: Path,
    base_sha: str,
    *,
    head_sha: str,
    runner: Runner = subprocess_runner,
) -> str:
    """The pull request's base commit, a full object name GitHub reports, once the checkout holds it, and never the
    pull request's head. No configured value reaches it: a trusted ref goes through `resolve_reviewer_commit`."""
    if not GIT_OBJECT_ID.fullmatch(base_sha.lower()):
        raise RuntimeContractError(f"The base {flat_text(base_sha)} is not a full commit name")
    commit = output_line(_run_git(checkout, runner, "rev-parse", "--verify", f"{base_sha}^{{commit}}"))
    if not GIT_OBJECT_ID.fullmatch(commit.lower()):
        raise RuntimeContractError("The base did not resolve to a commit")
    if commit.lower() == head_sha.lower():
        raise RuntimeContractError("The base resolves to the pull-request head")
    return commit.lower()


# The path characters one `git ls-tree` call is given, well inside what a Windows command line holds.
LS_TREE_PATH_UNITS = 8_000


@dataclass(frozen=True)
class TreeEntry:
    """One entry of a commit's tree, as `git ls-tree` lists it."""

    mode: str
    kind: str
    object_id: str


def _ls_tree_calls(paths: Iterable[str]) -> list[list[str]]:
    """The paths split into as few `git ls-tree` calls as hold them, each within LS_TREE_PATH_UNITS, and none holding
    a path and a path under it: given both, ls-tree lists the folder's entries rather than the folder itself."""
    calls: list[list[str]] = []
    units: list[int] = []
    for path in dict.fromkeys(paths):
        size = _utf16_units(path) + 3  # its quotes and the space before it
        for index, call in enumerate(calls):
            nested = any(
                posix_within(path, other, strict=True) or posix_within(other, path, strict=True) for other in call
            )
            if not nested and units[index] + size <= LS_TREE_PATH_UNITS:
                call.append(path)
                units[index] += size
                break
        else:
            calls.append([path])
            units.append(size)
    return calls


def _tree_entries(checkout: Path, commit: str, paths: Iterable[str], runner: Runner) -> dict[str, TreeEntry]:
    """The entry the commit's tree holds at each path, from `git ls-tree`, which matches each path literally, with no
    wildcard; a path it does not hold is left out. A call per batch of paths, not per path."""
    entries: dict[str, TreeEntry] = {}
    for call in _ls_tree_calls(paths):
        # -z ends each entry with NUL and quotes no name, and the listing is read whole, so no path loses a character.
        listing = _run_git(checkout, runner, "ls-tree", "-z", commit, "--", *call)
        for record in listing.split("\0"):
            if not record:
                continue
            fields, separator, name = record.partition("\t")
            parts = fields.split()
            if not separator or len(parts) != 3 or not GIT_OBJECT_ID.fullmatch(parts[2]):
                raise RuntimeContractError(f"git ls-tree printed an unexpected entry: {record!r}")
            if name not in call or name in entries:
                raise RuntimeContractError(f"git ls-tree listed a path it was not asked for: {name!r}")
            entries[name] = TreeEntry(*parts)
    return entries


def _regular_blob(entry: TreeEntry | None, relative: str) -> str:
    """The blob id of a declared reviewer file's tree entry, refusing a missing path, a symbolic link, a folder, and a
    submodule."""
    if entry is None:
        raise RuntimeContractError(f"Declared reviewer file is missing: {relative}")
    if entry.kind != "blob" or entry.mode == "120000":
        raise RuntimeContractError(f"Declared reviewer file is not a regular file: {relative}")
    return entry.object_id


def _read_reviewer_blobs(checkout: Path, blobs: dict[str, str], blob_reader: BlobReader) -> dict[str, bytes]:
    """Each declared reviewer file's exact bytes, read by the blob id its tree entry gave, never by its path again:
    each id once, and each content must hash to its id. A caller that needs text decodes them inside its own
    UnicodeError handler."""
    ids = list(dict.fromkeys(blobs.values()))
    if not ids:
        return {}
    paths = {blob: relative for relative, blob in reversed(blobs.items())}  # the first path naming each id
    contents: dict[str, bytes] = {}
    reader = iter(blob_reader(checkout, ids))
    try:
        for blob in ids:
            try:
                content = next(reader, None)
            except RuntimeContractError as exc:
                raise RuntimeContractError(f"Cannot read declared reviewer file: {paths[blob]}: {exc}") from exc
            if content is None:
                raise RuntimeContractError(
                    f"Cannot read declared reviewer file: {paths[blob]}: the checkout returned no blob {blob}"
                )
            if not blob_matches(blob, content):
                raise RuntimeContractError(
                    f"Cannot read declared reviewer file: {paths[blob]}: the checkout returned content that does not "
                    f"hash to blob {blob}"
                )
            contents[blob] = content
    finally:
        close = getattr(reader, "close", None)
        if close is not None:  # a generator reader ends its git process
            close()
    return {relative: contents[blob] for relative, blob in blobs.items()}


def _runner_blob_reader(runner: Runner) -> BlobReader:
    """A reader of each blob by its id with `git cat-file blob` through `runner`, for a read of one file, where a
    batch saves no git start."""

    def read(checkout: Path, blobs: Sequence[str]) -> Iterator[bytes]:
        for blob in blobs:
            arguments = ("cat-file", "blob", blob)
            result = git_in(checkout, runner, *arguments)
            if result.returncode != 0:
                raise RuntimeContractError(f"The checkout did not return blob {blob}: {git_reason(arguments, result)}")
            yield result.output_bytes()

    return read


def _read_git_file(checkout: Path, commit: str, relative: str, runner: Runner) -> bytes:
    """The committed blob's exact bytes; a caller that needs text decodes them inside its own UnicodeError handler."""
    blob = _regular_blob(_tree_entries(checkout, commit, [relative], runner).get(relative), relative)
    return _read_reviewer_blobs(checkout, {relative: blob}, _runner_blob_reader(runner))[relative]


def load_manifest_from_commit(
    checkout: Path,
    commit: str,
    manifest_path: str,
    *,
    runner: Runner = subprocess_runner,
) -> dict[str, Any]:
    relative = _safe_relative_path(manifest_path, "manifest_path")
    content = _read_git_file(checkout, commit, relative, runner)  # its own refusals are RuntimeContractErrors already
    try:
        manifest = parse_json(content.decode("utf-8-sig"))
    except CONTENT_ERRORS as exc:
        raise RuntimeContractError(f"Adapter manifest is not valid UTF-8 JSON: {exc}") from exc
    return validate_adapter_manifest(manifest)


MAX_LOCAL_MANIFEST_BYTES = 1024 * 1024


def load_manifest_from_file(path: Path) -> dict[str, Any]:
    """A reviewer manifest kept outside the reviewed repository, beside the condition scripts it names.

    Profiles and resources it names are still read from the repository's trusted commit; only its condition
    scripts come from this folder, so each must be a regular file there and not also a repository file.
    """
    if not path.is_absolute():
        raise RuntimeContractError(f"Local reviewer manifest path must be absolute: {path}")
    try:
        file_presence.require(
            path, RuntimeContractError, f"Local reviewer manifest is missing: {path}", f"Local reviewer manifest {path}"
        )
        if is_link_or_junction(path):
            raise RuntimeContractError(f"Local reviewer manifest is not a regular file: {path}")
        too_large = RuntimeContractError(f"Local reviewer manifest is too large: {path}")
        if path.stat().st_size > MAX_LOCAL_MANIFEST_BYTES:
            raise too_large
        text = read_text_at_most(path, MAX_LOCAL_MANIFEST_BYTES, encoding="utf-8-sig")
        if text is None:  # it grew past the bound after the size check
            raise too_large
        value = parse_json(text)
    except RuntimeContractError:
        raise
    except (OSError, *CONTENT_ERRORS) as exc:
        raise RuntimeContractError(f"Local reviewer manifest is not valid UTF-8 JSON: {path}: {exc}") from exc
    manifest = validate_adapter_manifest(value)
    for relative in local_reviewer_files(manifest):
        target = path.parent.joinpath(*PurePosixPath(relative).parts)
        # A path whose stat fails raises, never reported as one that is not there, and a directory in its place is not
        # a file, never a missing one.
        try:
            present = file_presence.is_present(target)
        except file_presence.NotAFile as exc:
            raise RuntimeContractError(f"Local condition script beside the manifest is not a file: {relative}") from exc
        if not present:
            raise RuntimeContractError(f"Local condition script is missing beside the manifest: {relative}")
        for part in reversed([target, *target.parents[: len(PurePosixPath(relative).parts)]]):
            if is_link_or_junction(part):
                raise RuntimeContractError(
                    f"Local reviewer manifest {path} names the condition script {relative}, which is reached through a "
                    f"link at {part}; keep the manifest and its scripts, as files that are not links, in a folder that "
                    "is not a link"
                )
        _require_safe_snapshot_path(path.parent, target)
    return manifest


def local_reviewer_files(manifest: dict[str, Any]) -> list[str]:
    """Files a validated local manifest supplies itself: its condition scripts. Everything else comes from the
    repository, and validation has refused a script that is also a profile or resource, since no file is declared
    twice."""
    if manifest.get("kind") != "specialists":
        return []
    return sorted(
        {condition["script"] for condition in manifest["conditions"].values() if not is_suite_condition(condition)}
    )


def specialist_guidelines(manifest: dict[str, Any]) -> set[str]:
    """Documents specialists declare as their own resources (the rules a review applies). Validation has refused one
    that is also a shared resource, a profile, or a condition script, which are read from the trusted commit."""
    if manifest.get("kind") != "specialists":
        return set()
    return {path for specialist in manifest["specialists"] for path in specialist["resources"]}


def _reviewer_contents(
    checkout: Path,
    commit: str,
    declared: list[str],
    *,
    runner: Runner,
    guideline_commit: str | None,
    guidelines: set[str],
    local_root: Path | None,
    local: set[str],
    blob_reader: BlobReader,
) -> tuple[dict[str, bytes], dict[str, str]]:
    """Each declared reviewer file's exact bytes, and the commit each guideline came from.

    local is empty without local_root, and guidelines without guideline_commit. A guideline the base holds in any form
    is read from the base, and refused there if it is not a regular file; one it lacks, from the trusted commit. Every
    refusal is raised in declared order before any blob is read.
    """
    committed = [relative for relative in declared if relative not in local]
    at_base: dict[str, TreeEntry] = {}
    sources: dict[str, str] = {}
    if guideline_commit is not None:
        at_base = _tree_entries(checkout, guideline_commit, [path for path in committed if path in guidelines], runner)
        sources = {path: guideline_commit if path in at_base else commit for path in committed if path in guidelines}
    trusted = _tree_entries(checkout, commit, [path for path in committed if path not in at_base], runner)
    entries = {**trusted, **at_base}
    contents: dict[str, bytes] = {}
    blobs: dict[str, str] = {}
    for relative in declared:
        if local_root is not None and relative in local:
            source_file = local_root.joinpath(*PurePosixPath(relative).parts)
            _require_safe_snapshot_path(local_root, source_file)
            contents[relative] = source_file.read_bytes()
        else:
            blobs[relative] = _regular_blob(entries.get(relative), relative)
    contents.update(_read_reviewer_blobs(checkout, blobs, blob_reader))
    return contents, sources


def materialize_reviewer(
    checkout: Path,
    commit: str,
    manifest: dict[str, Any],
    destination: Path,
    *,
    runner: Runner = subprocess_runner,
    guideline_commit: str | None = None,
    local_root: Path | None = None,
    blob_reader: BlobReader | None = None,
) -> dict[str, str]:
    """Materialize declared reviewer files from the trusted commit.

    Each commit's entries come from one `git ls-tree` for its files (see `_ls_tree_calls` for when it takes more),
    and every file's bytes from one `git cat-file --batch` (`blob_reader`, by default `git_blob_reader`), by the blob
    id its entry gave.

    For a specialist manifest, guideline_commit (the pull request's base commit) supplies each specialist
    guideline document it contains, so a pull request into a release branch is reviewed against that
    branch's rules. Profiles and shared resources always come from the trusted commit. Condition scripts do
    too, unless the manifest is kept outside the repository: then local_root (the manifest's folder)
    supplies them, and the metadata names them under local_files. Never the pull-request head.

    A suite profile is read where it is, from the suite's references, and never copied: the metadata keeps its
    hash, and each of the files it comes with, under suite_profiles, and the hashes returned, which the record keeps,
    name each by its `suite:` reference. A suite condition's scripts are likewise hashed where their owner keeps
    them, under suite_conditions, and an owner that is not deployed beside this skill refuses the reviewer.
    """
    normalized = validate_adapter_manifest(manifest)
    if file_presence.is_directory(destination) and any(destination.iterdir()):
        raise RuntimeContractError("Reviewer materialization destination must be empty")
    if guideline_commit is not None:
        if not GIT_OBJECT_ID.fullmatch(guideline_commit):
            raise RuntimeContractError("Guideline commit is invalid")
        resolved = output_line(
            _run_git(checkout, runner, "rev-parse", "--verify", f"{guideline_commit}^{{commit}}")
        ).lower()
        if resolved != guideline_commit:
            raise RuntimeContractError("Guideline commit did not resolve exactly")
    guidelines = specialist_guidelines(normalized) if guideline_commit is not None else set()
    local = set(local_reviewer_files(normalized)) if local_root is not None else set()
    declared = declared_reviewer_files(normalized)
    _require_distinct_names(declared)
    destination.mkdir(parents=True, exist_ok=True)
    hashes: dict[str, str] = {}
    try:
        contents, guideline_sources = _reviewer_contents(
            checkout,
            commit,
            declared,
            runner=runner,
            guideline_commit=guideline_commit,
            guidelines=guidelines,
            local_root=local_root,
            local=local,
            blob_reader=git_blob_reader if blob_reader is None else blob_reader,
        )
        for relative in declared:
            content = contents[relative]
            _require_own_name(destination, relative)
            destination.joinpath(*PurePosixPath(relative).parts).parent.mkdir(parents=True, exist_ok=True)
            _write_new_file(destination, relative, content)
            hashes[relative] = hashlib.sha256(content).hexdigest()
        suite = suite_profile_hashes(normalized)
        conditions = suite_condition_hashes(normalized)
        metadata: dict[str, Any] = {
            "schema_version": 1,
            "adapter_id": normalized["id"],
            "entrypoint": normalized.get("entrypoint"),
            "source_commit": commit,
            "source_hashes": hashes,
        }
        if normalized.get("kind") == "specialists":
            metadata["manifest"] = normalized
            if guideline_sources:
                metadata["guideline_sources"] = guideline_sources
            if local:
                metadata["local_files"] = sorted(local)
            if suite:
                metadata["suite_profiles"] = suite
            if conditions:
                metadata["suite_conditions"] = conditions
        atomic_write_json(destination / MATERIALIZATION_FILE, metadata)
    except BaseException:
        shutil.rmtree(destination, ignore_errors=True)
        raise
    return {**hashes, **suite, **conditions}


def _require_safe_snapshot_path(root: Path, target: Path) -> None:
    """Refuse `target` unless it lies in `root` as written, with no symbolic link, junction, or other reparse point on
    its way from `root`, the root and the target included, and still lies in the resolved root once resolved. Each is
    asked from the target up, so a part that cannot be read raises its OSError as the nearest to the target. A target
    whose own parts below the root hold `..` is refused first: the walk asks the parts `relative_within` gives, with
    `..` folded, so a link the written path climbs back out of, as `link/../a`, would go unasked while opening the
    target follows it. Every caller builds the target as the root joined with a relative path, so its leading parts are
    the root's, which a configuration may spell with `..` of its own."""
    if ".." in target.parts[len(root.parts) :]:
        raise RuntimeContractError(f"Source snapshot path holds a parent segment: {target}")
    resolved_root = strictly_resolved_path(root)
    relative = relative_within(target, root)
    if relative is None:
        raise RuntimeContractError(f"Source snapshot path escapes its root: {target}")
    for depth in range(len(relative.parts), -1, -1):
        if is_link_or_junction(root.joinpath(*relative.parts[:depth])):
            raise RuntimeContractError(f"Source snapshot path contains a reparse point: {target}")
    resolved = strictly_resolved_path(target)
    if not within(resolved, resolved_root):
        raise RuntimeContractError(f"Source snapshot path escapes its root: {target}")


def _require_own_name(root: Path, relative: str) -> None:
    """Refuse a path under `root` whose part already there the file system names otherwise (see `_other_name`)."""
    actual = _other_name(root, relative)
    if actual is not None:
        raise _alias_error(relative, actual)


def _other_name(root: Path, relative: str) -> str | None:
    """The path, as the file system names it, that a path under `root` is another spelling of, or None when its parts
    already there are named as given: another spelling of a file or folder written before it, in another case, or as
    its 8.3 short name on Windows, such as `SOURCE~1.JSO` for `source-snapshot.json`. Writing it would replace that
    file, or put the file in that folder, under a name nothing lists. The parts not there yet are kept as given. Raises
    for a path that resolves out of `root`."""
    resolved_root = strictly_resolved_path(root)
    resolved = resolved_path(root.joinpath(*PurePosixPath(relative).parts))
    if not within(resolved, resolved_root):
        raise RuntimeContractError(f"Source snapshot path escapes its root: {relative}")
    actual = resolved.relative_to(resolved_root).as_posix()
    return None if actual == relative else actual


def _alias_error(relative: str, actual: str) -> RuntimeContractError:
    """The refusal of a path that is another spelling of `actual`, which is already written."""
    return RuntimeContractError(
        f"Source snapshot path {json_writer.dumps(relative)} is another name, in another case or as a short name, for "
        f"{json_writer.dumps(actual)}, which the snapshot already holds"
    )


def _write_new_file(root: Path, relative: str, content: bytes) -> None:
    """Write a file the snapshot has not written, refusing one whose name the file system finds already there, which
    is another spelling of a file written before it (see `_require_own_name`)."""
    if not _write_free_name(root, relative, content):
        target = root.joinpath(*PurePosixPath(relative).parts)
        actual = resolved_path(target).relative_to(resolved_path(root)).as_posix()
        raise _alias_error(relative, actual)


def _write_free_name(root: Path, relative: str, content: bytes) -> bool:
    """Write a file the snapshot has not written, or write nothing and return False when the file system finds its name
    already there: another spelling of a file written before it."""
    try:
        with root.joinpath(*PurePosixPath(relative).parts).open("xb") as stream:
            stream.write(content)
    except FileExistsError:
        return False
    return True


@dataclass
class _SnapshotTree:
    """What one walk of a snapshot found: each regular file with its size and its modification time in nanoseconds, as
    its directory listing gives them, the entries it refused to enter or count (a reparse point, a folder that resolves
    outside the root, anything else that is neither a folder nor a regular file), and a fault for each refused entry,
    in the order the walk met them."""

    root: Path
    files: dict[str, int] = field(default_factory=dict)
    modified: dict[str, int] = field(default_factory=dict)
    reparse: set[str] = field(default_factory=set)
    escaping: set[str] = field(default_factory=set)
    irregular: set[str] = field(default_factory=set)
    faults: list[str] = field(default_factory=list)

    def size(self, relative: str) -> int:
        """A listed file's size, or the reason it is not a regular file inside the root: the first folder above it, or
        the file itself, that is a reparse point or escapes, else that it is not a regular file, else missing.

        Only a listed file the walk did not count reaches the disk again: the file and each folder above it are
        checked for a reparse point the walk could not see, such as one made after it, before it is called missing.
        """
        size = self.files.get(relative)
        if size is not None:
            return size
        target = self.root.joinpath(*PurePosixPath(relative).parts)
        segments = relative.split("/")
        for depth in range(1, len(segments) + 1):
            above = "/".join(segments[:depth])
            if above in self.reparse:
                raise RuntimeContractError(f"Source snapshot path contains a reparse point: {target}")
            if above in self.escaping:
                raise RuntimeContractError(f"Source snapshot path escapes its root: {target}")
        for depth in range(1, len(segments) + 1):
            with suppress(OSError):  # a path that cannot be read is no reparse point found; it is missing below
                if is_link_or_junction(self.root.joinpath(*segments[:depth])):
                    raise RuntimeContractError(f"Source snapshot path contains a reparse point: {target}")
        if relative in self.irregular:
            raise RuntimeContractError(f"Source snapshot contains a non-regular file: {target}")
        raise RuntimeContractError(f"Source snapshot file is missing: {relative}")

    def require_clean(self) -> None:
        """The walk met nothing it refused."""
        if self.faults:
            raise RuntimeContractError(self.faults[0])


# The walk's refusal of a link or junction among a folder's entries: the walk cannot tell a symbolic link to a folder
# from one to a file without following it, so every one is refused alike, naming the entry.
REPARSE_ENTRY = "Source snapshot contains a reparse point"


def _walk_snapshot(root: Path) -> _SnapshotTree:
    """Walk the snapshot once, folder by folder, classifying each entry from its directory listing's own metadata of
    it, never by following it: a symbolic link, a junction, or another reparse point, whatever it leads to, is refused
    as REPARSE_ENTRY and never entered or stat through.

    The root is resolved once. Each folder below it is entered only once its listing entry shows no reparse point and
    it resolves inside the root, so the cost is a listing and a resolve per folder, never a call per file or per
    ancestor of a file. A folder that cannot be listed fails the walk.
    """
    tree = _SnapshotTree(root)
    resolved_root = strictly_resolved_path(root)
    pending: list[tuple[Path, str]] = [(root, "")]
    while pending:
        folder, prefix = pending.pop()
        try:
            if prefix and not within(strictly_resolved_path(folder), resolved_root):
                tree.escaping.add(prefix.removesuffix("/"))
                tree.faults.append(f"Source snapshot path escapes its root: {folder}")
                continue
            with os.scandir(folder) as listing:
                entries = [(entry.name, entry.stat(follow_symlinks=False)) for entry in listing]
        except OSError as exc:
            raise RuntimeContractError(f"Source snapshot folder cannot be read: {folder}: {exc}") from exc
        subfolders: list[tuple[Path, str]] = []
        for name, metadata in entries:
            if not stat.S_ISDIR(metadata.st_mode):
                continue
            child, relative = folder / name, prefix + name
            if is_link_or_junction(child, metadata):
                tree.reparse.add(relative)
                tree.faults.append(f"{REPARSE_ENTRY}: {child}")
            else:
                subfolders.append((child, relative + "/"))
        for name, metadata in entries:
            if stat.S_ISDIR(metadata.st_mode):
                continue
            child, relative = folder / name, prefix + name
            if is_link_or_junction(child, metadata):
                tree.reparse.add(relative)
                tree.faults.append(f"{REPARSE_ENTRY}: {child}")
                continue
            if stat.S_ISREG(metadata.st_mode):
                tree.files[relative] = metadata.st_size
                tree.modified[relative] = metadata.st_mtime_ns
                continue
            tree.irregular.add(relative)
            tree.faults.append(f"Source snapshot contains a non-regular file: {child}")
        pending.extend(reversed(subfolders))  # depth first, in listing order
    return tree


def _snapshot_files(root: Path) -> set[str]:
    """The regular files under `root`, once no entry is a reparse point, escapes it, or is neither a folder nor a
    regular file."""
    tree = _walk_snapshot(root)
    tree.require_clean()
    return set(tree.files)


def verify_source_snapshot(
    root: Path,
    *,
    expected_repository: str,
    expected_commit: str,
    contents: bool = True,
) -> dict[str, Any]:
    """Verify a snapshot against its manifest and return the manifest.

    The structure is always checked: the manifest, the exact file set, sizes against the limits, and that no
    path is a reparse point or escapes the root. One walk of the snapshot supplies all of it (see
    `_walk_snapshot`); each listed file is then looked up in what the walk found, and anything the walk refused
    that no listed file explains fails after the manifest's own checks. `contents=False` skips re-reading and
    re-hashing every file, for a step that runs in the same process as the write with nothing untrusted in
    between. Under real-time antivirus each file read costs milliseconds, so a full pass over a large repository
    takes minutes, and it walks the snapshot again after the reads to check the file set against what is there then.

    A lazy snapshot (see `materialize_source_snapshot`) may also hold any of the files its manifest lists as
    fetchable, each within the per-file and total limits, and `contents` checks each one held against its blob id.
    """
    return _verify_snapshot(
        root, expected_repository=expected_repository, expected_commit=expected_commit, contents=contents
    )[0]


def stamp_source_snapshot(root: Path, *, expected_repository: str, expected_commit: str) -> str:
    """The snapshot's stamp, once its structure verifies, for `verify_stamped_snapshot` to tell that no file the
    snapshot was written with has changed since. `prepare` takes it, after writing the snapshot and before anything
    untrusted runs, for a reviewer that starts in a process of its own."""
    metadata, tree, _, manifest_digest = _verify_snapshot(
        root, expected_repository=expected_repository, expected_commit=expected_commit, contents=False
    )
    return _snapshot_stamp(metadata, tree, manifest_digest)


def verify_stamped_snapshot(
    root: Path, *, expected_repository: str, expected_commit: str, stamp: str | None
) -> dict[str, Any]:
    """Verify a snapshot a reviewer in another process is about to read, and return its manifest: the Copilot CLI
    host's check before it starts its reviewer.

    The structure is checked as `verify_source_snapshot` checks it, so a file added, removed, or replaced by a link
    fails here. When `stamp` still matches, every file the snapshot was written with keeps the size and modification
    time it had when `prepare` took the stamp, so the hashes `prepare` computed as it wrote them still hold, and only
    the files a time cannot vouch for are read: each one dated no earlier than the manifest, which `prepare` writes
    last, since a rewrite in the clock tick it was written in keeps its time, and each file a lazy snapshot fetched
    since, against its blob id. A stamp that no longer matches, or none (a run prepared before stamps), has every file
    read and hashed, as `verify_source_snapshot` does by default, so a file changed since `prepare` is refused.
    """
    metadata, tree, _, manifest_digest = _verify_snapshot(
        root, expected_repository=expected_repository, expected_commit=expected_commit, contents=False
    )
    if stamp != _snapshot_stamp(metadata, tree, manifest_digest):
        return verify_source_snapshot(
            root, expected_repository=expected_repository, expected_commit=expected_commit, contents=True
        )
    written = tree.modified[SOURCE_SNAPSHOT_MANIFEST]
    for relative, expected_hash in metadata["source_hashes"].items():
        if tree.modified[relative] < written:
            continue
        _require_hash(root, relative, expected_hash)
    for relative, blob in metadata.get(SNAPSHOT_FETCHABLE, {}).items():
        if relative in tree.files:
            _require_blob(root, relative, blob)
    return metadata


def _snapshot_stamp(metadata: dict[str, Any], tree: _SnapshotTree, manifest_digest: str) -> str:
    """One SHA-256 over the manifest's own SHA-256 and the path, size, and modification time, as the walk listed them,
    of the manifest and of each file it lists by hash. A lazy snapshot's fetched files are left out, since a fetch adds
    them."""
    digest = hashlib.sha256(manifest_digest.encode("ascii"))
    for relative in sorted([SOURCE_SNAPSHOT_MANIFEST, *metadata["source_hashes"]]):
        entry = [relative, tree.files[relative], tree.modified[relative]]
        digest.update(json_writer.dumps(entry).encode("ascii") + b"\n")
    return digest.hexdigest()


def _snapshot_path(root: Path, relative: str) -> Path:
    """Where a listed or fetched file lies in the snapshot at `root`, as written below it, once ejryan89-skill-core's
    `diff_paths.snapshot_path`, the one reader of a snapshot's file by its repository path, finds the name safe and
    inside the resolved root; the snapshot's writer excludes any other name, so a manifest that lists one is refused.
    The path is returned as written, not resolved, since a write into it checks each of its parts from `root` up."""
    if snapshot_path(root, relative) is None:
        raise RuntimeContractError(f"Source snapshot path is unsafe: {relative!r}")
    return root.joinpath(*PurePosixPath(relative).parts)


def _require_hash(root: Path, relative: str, expected_hash: str) -> None:
    """A listed file's bytes hash to its SHA-256 hash."""
    if hashlib.sha256(_snapshot_path(root, relative).read_bytes()).hexdigest() != expected_hash:
        raise RuntimeContractError(f"Source snapshot hash mismatch: {relative}")


def _require_blob(root: Path, relative: str, blob: str) -> None:
    """A fetched file's bytes hash to its blob id."""
    if not blob_matches(blob, _snapshot_path(root, relative).read_bytes()):
        raise RuntimeContractError(f"Source snapshot file does not match its blob: {relative}")


def _verify_snapshot(
    root: Path, *, expected_repository: str, expected_commit: str, contents: bool
) -> tuple[dict[str, Any], _SnapshotTree, int, str]:
    """`verify_source_snapshot`'s manifest, the walk the file set was checked against, the bytes the files it holds
    total, and the SHA-256 of the manifest's bytes."""
    refused = "Source snapshot root must be an existing absolute non-reparse directory"
    if not root.is_absolute():
        raise RuntimeContractError(refused)
    file_presence.require(root, RuntimeContractError, refused, f"Source snapshot root {root}", folder=True)
    if is_link_or_junction(root):
        raise RuntimeContractError(refused)
    metadata, manifest_digest = _read_snapshot_metadata(root)
    require_snapshot_source(metadata, expected_repository, expected_commit)
    hashes, excluded, fetchable = _snapshot_maps(metadata)
    if len(hashes) + len(fetchable) > MAX_SOURCE_SNAPSHOT_FILES:
        raise RuntimeContractError("Source snapshot exceeds the file-count limit")
    tree = _walk_snapshot(root)
    expected_files, total_bytes = _verify_snapshot_files(tree, hashes, contents=contents)
    for relative, reason in excluded.items():
        _validate_snapshot_exclusion(relative, reason, hashes)
    held = _validate_held(metadata.get(SNAPSHOT_HELD, {}), hashes, excluded, fetchable)
    _validate_extracted(metadata.get(SNAPSHOT_EXTRACTED, {}), hashes, held)
    total_bytes = _verify_fetched_files(tree, fetchable, metadata, total_bytes, held, contents=contents)
    if contents:  # the reads took time, so the file set is checked against a walk made after them
        tree = _walk_snapshot(root)
    _require_snapshot_file_set(tree, expected_files, set(fetchable))
    return metadata, tree, total_bytes, manifest_digest


def require_snapshot_source(metadata: dict[str, Any], expected_repository: str, expected_commit: str) -> None:
    """The snapshot is of the requested repository at the requested head."""
    repository = READ.string(metadata["repository"], f"{SOURCE_SNAPSHOT_MANIFEST}.repository")
    if validate_repository_identity(repository) != validate_repository_identity(expected_repository):
        raise RuntimeContractError("Source snapshot repository does not match the request")
    commit = READ.hex_digest(metadata["source_commit"], f"{SOURCE_SNAPSHOT_MANIFEST}.source_commit", 40, 64)
    if commit != expected_commit:
        raise RuntimeContractError("Source snapshot commit does not match the request head")


def _verify_snapshot_files(tree: _SnapshotTree, hashes: dict[str, Any], *, contents: bool) -> tuple[set[str], int]:
    """The paths the snapshot holds, its manifest included, and their total size, once every listed file checks out
    and the total is within the limit. `contents` also compares each file's hash."""
    expected_files = {SOURCE_SNAPSHOT_MANIFEST}
    total_bytes = 0
    for relative, expected_hash in hashes.items():
        total_bytes += _snapshot_file_size(tree, relative, expected_hash)
        if total_bytes > MAX_SOURCE_SNAPSHOT_BYTES:
            raise RuntimeContractError("Source snapshot exceeds the size limit")
        if contents:
            _require_hash(tree.root, relative, expected_hash)
        expected_files.add(relative)
    return expected_files, total_bytes


def _blob_algorithm(blob: str) -> str:
    """The hash a git object id of this length is: SHA-1 for 40 hexadecimal digits, SHA-256 for 64."""
    return "sha1" if len(blob) == 40 else "sha256"


def _verify_fetched_files(
    tree: _SnapshotTree,
    fetchable: dict[str, Any],
    metadata: dict[str, Any],
    total_bytes: int,
    held: set[str],
    *,
    contents: bool,
) -> int:
    """The bytes the snapshot holds once the fetched files are added to `total_bytes`, once each fetchable path is a
    safe name the snapshot neither holds from the start, in any spelling its name key merges with one it holds, nor
    excludes, nor reserves, but a held code file's path in `held`, with a blob id of the commit's hash, and each one
    fetched is within the per-file and total limits. `contents` also compares each fetched file's blob id."""
    excluded = metadata["excluded_paths"]
    kept = {snapshot_name_key(relative) for relative in metadata["source_hashes"]}
    length = len(metadata["source_commit"])
    for relative, value in fetchable.items():
        normalized = _safe_relative_path(relative, f"a key of {SOURCE_SNAPSHOT_MANIFEST}.{SNAPSHOT_FETCHABLE}")
        blob = READ.hex_digest(value, f"{SOURCE_SNAPSHOT_MANIFEST}.{SNAPSHOT_FETCHABLE}.{relative}", length)
        if (
            normalized != relative
            or (_is_reserved_snapshot_path(relative) and relative not in held)
            or snapshot_name_key(relative) in kept
            or relative in excluded
            or is_agent_instruction_path(relative)
            or unsafe_snapshot_name(relative)
        ):
            raise RuntimeContractError(f"Source snapshot fetchable path is invalid: {relative!r}")
        size = tree.files.get(relative)
        if size is None:
            continue
        total_bytes += size
        if size > MAX_SOURCE_FILE_BYTES or total_bytes > MAX_SOURCE_SNAPSHOT_BYTES:
            raise RuntimeContractError(f"Source snapshot file exceeds the size limit: {relative}")
        if contents:
            _require_blob(tree.root, relative, blob)
    return total_bytes


def _snapshot_file_size(tree: _SnapshotTree, relative: str, expected_hash: Any) -> int:
    """A listed file's size, once its name, its hash's format, its place under the root, and its size check out."""
    normalized = _safe_relative_path(relative, f"a key of {SOURCE_SNAPSHOT_MANIFEST}.source_hashes")
    if normalized != relative or _is_manifest_path(relative) or unsafe_snapshot_name(relative):
        raise RuntimeContractError(f"Source snapshot path is invalid: {relative!r}")
    if is_agent_instruction_path(relative):
        raise RuntimeContractError(f"Source snapshot includes an agent-instruction path: {relative}")
    READ.hex_digest(expected_hash, f"{SOURCE_SNAPSHOT_MANIFEST}.source_hashes.{relative}", 64)
    size = tree.size(relative)
    if size > MAX_CHANGED_FILE_BYTES:
        raise RuntimeContractError(f"Source snapshot file exceeds the size limit: {relative}")
    return size


def _validate_snapshot_exclusion(relative: Any, reason: Any, hashes: dict[str, Any]) -> None:
    """One exclusion: an unsafe name the snapshot does not also hold, or a safe path it does not hold, excluded for a
    known reason."""
    path = f"{SOURCE_SNAPSHOT_MANIFEST}.excluded_paths"
    if reason == UNSAFE_PATH_EXCLUSION:
        # Recorded, never written: the name itself is what could not be represented safely.
        if READ.string(relative, f"a key of {path}", empty=True) in hashes or not relative:
            raise RuntimeContractError(f"Source snapshot exclusion is invalid: {relative!r}")
        return
    normalized = _safe_relative_path(relative, f"a key of {SOURCE_SNAPSHOT_MANIFEST}.excluded_paths")
    READ.one_of(reason, f"{path}.{relative}", SNAPSHOT_EXCLUSION_REASONS)
    if normalized != relative or relative in hashes or _is_reserved_snapshot_path(relative):
        raise RuntimeContractError(f"Source snapshot exclusion is invalid: {relative!r}")


def _validate_held(value: Any, hashes: dict[str, Any], excluded: dict[str, Any], fetchable: dict[str, Any]) -> set[str]:
    """The paths the snapshot holds code files kept in agent-configuration folders at, once each one is exactly the
    held path of its repository path (see `held_code_path`), so names no agent configuration; the snapshot holds it as
    a file its manifest hashes or can fetch; no other repository path is held there; and the repository path itself is
    not excluded. The manifest's own checks refuse that path where it hashes or fetches a file."""
    path = f"{SOURCE_SNAPSHOT_MANIFEST}.{SNAPSHOT_HELD}"
    entries = READ.json_object(value, path)
    targets: set[str] = set()
    for key, target in entries.items():
        relative = READ.repository_path(key, f"a key of {path}")
        READ.repository_path(target, f"{path}.{relative}")
        if (
            held_code_path(relative) != target
            or relative in excluded
            or target in targets
            or (target not in hashes and target not in fetchable)
        ):
            raise RuntimeContractError(f"Source snapshot held file is invalid: {relative!r}")
        targets.add(target)
    return targets


def _validate_extracted(extracted: Any, hashes: dict[str, Any], held: set[str]) -> None:
    """The documents held as extracted text: each one in a format the snapshot extracts, with its text held where
    that format's text is, and, for a format held beside it, nothing held at its own path. Every file in
    HELD_TEXT_FOLDER is one of theirs, or a code file kept in an agent folder that `held` lists."""
    path = f"{SOURCE_SNAPSHOT_MANIFEST}.{SNAPSHOT_EXTRACTED}"
    documents = READ.json_object(extracted, path)
    beside: set[str] = set()
    for key, value in documents.items():
        relative = READ.repository_path(key, f"a key of {path}")
        form = READ.one_of(value, f"{path}.{relative}", tuple(DOCUMENT_FORMATS.values()))
        if _in_held_text_folder(relative):
            raise RuntimeContractError(f"Source snapshot extracted document is invalid: {relative!r}")
        text = held_path(relative, form)
        if text not in hashes or (text != relative and relative in hashes):
            raise RuntimeContractError(f"Source snapshot extracted document is invalid: {relative!r}")
        if text != relative:
            beside.add(text)
    stray = sorted(
        relative
        for relative in hashes
        if _in_held_text_folder(relative) and relative not in beside and relative not in held
    )
    if stray:
        raise RuntimeContractError(f"Source snapshot holds text of no extracted document: {stray[0]}")


def _require_snapshot_file_set(tree: _SnapshotTree, expected_files: set[str], fetchable: set[str]) -> None:
    """The snapshot holds exactly the files its manifest lists, and any of those it lists as fetchable, none of them
    a reparse point or other non-regular file."""
    tree.require_clean()
    actual_files = set(tree.files)
    missing = sorted(expected_files - actual_files)
    extra = sorted(actual_files - expected_files - fetchable)
    if missing or extra:
        raise RuntimeContractError(f"Source snapshot file set mismatch; missing={missing}, extra={extra}")


def _entry_exclusion(
    name: str, kind: str, size: int, changed_paths: frozenset[str], room: PathRoom, configured: Exclusion
) -> tuple[str, str | None]:
    """A head path's name in the manifest, and why the snapshot leaves it out, or None when its bytes are to be read.

    `kind` is "file", "symbolic-link", or "non-regular". A path one of UNSAFE_PATH_RULES applies to, in `room`, is an
    unsafe path, so a changed file with such a name is a coverage gap and every other pull request is unaffected. A
    name that is not UTF-8 is named with one U+FFFD per undecodable byte, the form the GitHub client gives it in the
    diff. A symbolic link, and any other entry that is not a regular file, is excluded without being read, written,
    or followed; reviewers see a link only as diff text. Raises for a name that would leave the snapshot or name its
    root (an absolute path, or an empty, `.`, or `..` segment), which no tree git accepts holds, and for the reserved
    manifest path and any path in HELD_TEXT_FOLDER. An agent-configuration path is an `agent-instruction` exclusion,
    but a code file `held_code_path` holds as text at a path that fits in `room`, which is then judged as any other
    file. A regular file the repository's snapshot_exclude matches, changed or not, is a `configured` exclusion.
    """
    if name.startswith("/") or any(segment in {"", ".", ".."} for segment in _segments(name)):
        raise RuntimeContractError(f"source snapshot member is unsafe: {name!r}")
    if unsafe_path_reason(name, room) is not None:
        return replace_undecodable(name)[0], UNSAFE_PATH_EXCLUSION
    relative = _safe_relative_path(name, "source snapshot member")
    if _is_reserved_snapshot_path(relative):
        raise RuntimeContractError(f"Repository contains reserved snapshot path: {relative}")
    if kind != "file":
        return relative, kind
    if is_agent_instruction_path(relative):
        held = held_code_path(relative)
        if held is None or unsafe_path_reason(held, room) is not None:
            return relative, "agent-instruction"
    if configured(relative):
        return relative, CONFIGURED_EXCLUSION
    limit = MAX_CHANGED_FILE_BYTES if relative in changed_paths else MAX_SOURCE_FILE_BYTES
    if size > limit:
        return relative, "file-size-limit"
    return relative, None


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


@dataclass
class _Documents:
    """The changed documents a snapshot reads: each one it holds as extracted text, with its format, and why each
    one it could not extract was refused; and each code file kept in an agent-configuration folder it holds as text,
    with the path it holds it at (see `held_code_path`). `room` is the room the snapshot leaves a path, which a
    document's text held beside it must fit too."""

    changed: frozenset[str]
    room: PathRoom
    extracted: dict[str, str] = field(default_factory=dict)
    refused: dict[str, str] = field(default_factory=dict)
    held: dict[str, str] = field(default_factory=dict)


def _kept_content(
    relative: str, content: bytes, written: dict[str, str], documents: _Documents
) -> tuple[str, bytes | str]:
    """The path the snapshot writes a file it reads at, once `written` records it, and its content, or the file's
    own path and why the snapshot leaves it out.

    A file with a NUL byte near its start is `binary`, unless the pull request changes it and it is a document whose
    text the snapshot extracts; a PDF the pull request changes is extracted whether or not it has one. The text is
    written in the document's place, or, for a format held beside it, at its path in HELD_TEXT_FOLDER; the document
    is `unextractable` when the extraction is refused. A code file kept in an agent-configuration folder is written at
    its held path, which `documents` records (see `held_code_path`). A path, or the path its text or its code is held
    at, that a case-insensitive file system would merge with one kept before it is a `name-collision` (see
    `_claim_name`).
    """
    form = document_format(relative) if relative in documents.changed else None
    binary = is_binary(content)
    if form is None or not (binary or form in EXTRACTED_WHEN_TEXT):
        if binary:
            return relative, "binary"
        target = held_code_path(relative) or relative
        if not _claim_name(target, written):
            return relative, NAME_COLLISION
        if target != relative:
            documents.held[relative] = target
        return target, content
    held = held_path(relative, form)
    try:
        if unsafe_path_reason(held, documents.room) is not None:
            raise ExtractionRefused(f"the path its text would be held at, in {HELD_TEXT_FOLDER}, is too long")
        content = extract(form, content)
    except ExtractionRefused as exc:
        documents.refused[relative] = str(exc)
        return relative, "unextractable"
    if not _claim_name(held, written):
        return relative, NAME_COLLISION
    documents.extracted[relative] = form
    return held, content


def is_binary(content: bytes) -> bool:
    """The snapshot's test of whether a file is binary: a NUL byte in its first BINARY_PROBE_BYTES bytes."""
    return b"\0" in content[:BINARY_PROBE_BYTES]


def snapshot_name_key(relative: str) -> str:
    """The key the snapshot judges a name collision by, Unicode's canonical caseless match: two paths with one key are
    one file or folder to a case-insensitive file system, so `_claim_name` keeps the first and leaves the others out as
    `name-collision`, and `_verify_fetched_files` refuses a fetchable path with the key of one the snapshot holds."""
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", relative).casefold())


def _claim_name(relative: str, written: dict[str, str]) -> bool:
    """Record a kept path in `written`, with each folder on its way, keyed as a case-insensitive file system names
    them, and return True; or return False, leaving `written` as it was, when the file system would merge it with a
    path recorded before it: a file of the same name in any case or normalization form, or a folder on its way, or a
    file there, spelled otherwise. The first spelling is kept, so which one is depends only on the order of the paths,
    on every platform. The key is Unicode's canonical caseless match, which merges a few names a file system keeps
    apart, such as `ß` and `ss`: that only leaves out a file the snapshot could have held. A folder is recorded with a
    slash after it, so a file of its very name, as a held path can be, is refused too. The writer's own check of each
    new folder and file (see `_other_name`) catches a merge it misses, such as a Windows short name."""
    # A name ending in a dot or a space, which Windows would also merge, is never kept.
    claims = _name_claims(relative)
    for key, spelling in claims:
        held = written.get(key)
        if held is not None and (held != spelling or spelling == relative):
            return False
    written.update(claims)
    return True


def _name_claims(relative: str) -> list[tuple[str, str]]:
    """The names a kept path takes, as `_claim_name` records them: each folder on its way, spelled with a slash after
    it, then the path itself, each with its `snapshot_name_key`."""
    parts = relative.split("/")
    prefixes = ["/".join(parts[: index + 1]) for index in range(len(parts))]
    spelled = [f"{prefix}/" for prefix in prefixes[:-1]] + [relative]
    return [(snapshot_name_key(prefix), spelling) for prefix, spelling in zip(prefixes, spelled, strict=True)]


def _require_distinct_names(declared: Sequence[str]) -> None:
    """Refuse a reviewer's declared files when a file system that ignores case or Unicode form would merge two of them,
    or two folders on their way, naming both as `_name_claims` spells them. Judged by name alone, so the same reviewer
    is refused on every platform. A file declared at a folder's very name is left to the commit, which holds no such
    file."""
    names: dict[str, str] = {}
    for relative in declared:
        for key, spelling in _name_claims(relative):
            first = names.setdefault(key, spelling)
            if first.rstrip("/") != spelling.rstrip("/"):
                raise RuntimeContractError(
                    f"The reviewer declares {json_writer.dumps(first)} and {json_writer.dumps(spelling)}, which a file "
                    "system that ignores case or Unicode form holds as one; spell them one way, or rename one"
                )


def _case_twins(pending: Sequence[tuple[str, str, int]], documents: _Documents) -> set[str]:
    """The paths of `pending` that a case-insensitive file system could merge with another, as `_claim_name` judges
    them: two places a path may be written at that share a name key, as a file or as a folder on its way, spelled
    otherwise or claimed by two paths. A path may be written at its own path or its held code path, and a changed
    document at the path its text is held at too. Any other path takes names no other path takes, so its claim can
    never fail. Each entry of `pending` counts apart."""
    owners: dict[str, dict[str, set[int]]] = {}
    for index, (relative, _, _) in enumerate(pending):
        places = {held_code_path(relative) or relative}
        form = document_format(relative) if relative in documents.changed else None
        if form is not None:
            places.add(held_path(relative, form))
        for place in places:
            for key, spelling in _name_claims(place):
                owners.setdefault(key, {}).setdefault(spelling, set()).add(index)
    twins: set[int] = set()
    for spellings in owners.values():
        shared_file = any(not spelling.endswith("/") and len(by) > 1 for spelling, by in spellings.items())
        if len(spellings) > 1 or shared_file:
            twins.update(*spellings.values())
    return {pending[index][0] for index in twins}


def _write_object_ids(stdin: IO[bytes], blobs: Sequence[str]) -> None:
    """Feed `git cat-file --batch` its requests, then close its input so it exits once it has answered them.

    A broken pipe means the reader stopped and ended git; the reader reports why, so the error is not repeated here.
    """
    with suppress(OSError), stdin:
        for blob in blobs:
            stdin.write(f"{blob}\n".encode("ascii"))


def _batch_blob_size(stdout: GitStream, blob: str) -> int:
    """The size a `git cat-file --batch` answer's `<id> blob <size>` line gives the blob it names."""
    header = stdout.readline()
    if not header:
        # Git ended before it answered, as it does on a checkout it cannot read: its reason is the failure.
        code = stdout.wait()
        reason = reason_line(stdout.stderr()) or f"exit code {stated_exit(code)}"
        raise RuntimeContractError(f"git cat-file ended before it answered {blob}: {reason}")
    fields = header.split()
    if len(fields) == 2 and fields[1] == b"missing":
        raise RuntimeContractError(f"Blob {blob} is missing from the checkout's object store")
    size = whole_number.parse(fields[2].decode("ascii", "replace")) if len(fields) == 3 else None
    if size is None or fields[0] != blob.encode("ascii") or fields[1] != b"blob":
        raise RuntimeContractError(f"git cat-file answered {blob} unexpectedly: {header[:200]!r}")
    return size


def _read_batch_blob(stdout: GitStream, blob: str) -> bytes:
    """One `git cat-file --batch` answer: a `<id> blob <size>` line, exactly that many bytes, and a newline."""
    size = _batch_blob_size(stdout, blob)
    content = stdout.read(size)
    if len(content) != size or stdout.read(1) != b"\n":
        raise RuntimeContractError(f"git cat-file cut blob {blob} short")
    return content


def git_blob_reader(checkout: Path, blobs: Sequence[str]) -> Generator[bytes]:
    """The exact bytes of each blob, in order, streamed from one `git cat-file --batch`.

    cat-file applies no attribute, filter, or line-ending conversion. It runs through ejryan89-skill-core's client, with
    no prompt, and each wait for its output is bounded, so a large tree that keeps arriving is never cut off while a
    stalled git is. The ids are written from a thread, so a large answer never waits on a full input pipe. Stopping
    early closes git's output, so its next write fails and it exits by itself; it is killed only if it has not
    exited a minute later. A killed process can hold its working directory, the checkout, for a moment after it is
    reported gone, which made removing the checkout fail.
    """
    for blob in blobs:
        if not GIT_OBJECT_ID.fullmatch(blob):
            raise RuntimeContractError(f"Not a git object id: {blob!r}")
    writer: threading.Thread | None = None
    try:
        with GitClient().stream(["cat-file", "--batch"], directory=checkout) as stream:
            writer = threading.Thread(target=_write_object_ids, args=(stream.stdin, blobs), daemon=True)
            writer.start()
            for blob in blobs:
                yield _read_batch_blob(stream, blob)
            if stream.read(1):
                raise RuntimeContractError("git cat-file printed more than it was asked for")
            if (code := stream.wait()) != 0:
                reason = reason_line(stream.stderr()) or f"exit code {stated_exit(code)}"
                raise RuntimeContractError(f"git cat-file failed: {reason}")
    except GitError as exc:
        raise RuntimeContractError(str(exc)) from exc
    finally:
        if writer is not None:
            writer.join(GIT_WRITER_SECONDS)  # git is gone, so a write it was blocked on has failed


def git_blob_prefix(checkout: Path, blob: str, size: int) -> bytes:
    """The first BINARY_PROBE_BYTES of a blob of `size` bytes, from one `git cat-file --batch` that is stopped once
    they have arrived, so the rest of a large blob is never read whole.

    It runs through ejryan89-skill-core's client as `git_blob_reader` does, with no prompt and each wait for output
    bounded, and applies no attribute, filter, or line-ending conversion. Raises unless the object store answers with a
    blob of exactly `size` bytes.
    """
    if not GIT_OBJECT_ID.fullmatch(blob):
        raise RuntimeContractError(f"Not a git object id: {blob!r}")
    wanted = min(size, BINARY_PROBE_BYTES)
    try:
        with GitClient().stream(["cat-file", "--batch"], directory=checkout) as stream:
            stream.stdin.write(f"{blob}\n".encode("ascii"))
            stream.stdin.close()
            if _batch_blob_size(stream, blob) != size:
                raise RuntimeContractError(f"Source blob size changed: {blob}")
            prefix = stream.read(wanted)
    except GitError as exc:
        raise RuntimeContractError(str(exc)) from exc
    if len(prefix) != wanted:
        raise RuntimeContractError(f"git cat-file cut blob {blob} short")
    return prefix


def _size_limit_reason(prefix: bytes) -> str:
    """Why the snapshot leaves out a probed file over the size limit, from its first BINARY_PROBE_BYTES: `binary` when
    the snapshot's own test finds it binary, so coverage can name it as unreviewed, or else `file-size-limit`."""
    return "binary" if is_binary(prefix) else "file-size-limit"


def _commit_members(
    checkout: Path,
    commit: str,
    runner: Runner,
    blob_reader: BlobReader,
    changed_paths: frozenset[str],
    room: PathRoom,
    *,
    upfront: Callable[[str], bool] | None = None,
    fetchable: dict[str, str] | None = None,
    configured: Exclusion = _never_excluded,
    documents: _Documents | None = None,
    probed: Exclusion = _never_excluded,
    prefix_reader: BlobPrefixReader = git_blob_prefix,
) -> Generator[SnapshotMember]:
    """Each path of the commit's tree, as (path, content bytes) when the snapshot keeps it or (path, reason) when not.
    A changed document's content is its extracted text, which `documents` records (see `_kept_content`).

    The paths come from `git ls-tree` and the bytes from the object store, never from `git archive` or a working
    tree, so no .gitattributes entry (export-ignore, export-subst, eol, a filter) and no line-ending setting can leave
    a file out or change a byte. A submodule has no blob here and is skipped. The count and size limits are the
    caller's to apply.

    With `upfront`, the snapshot is lazy: only the changed paths and those it accepts are written, and every other path
    the snapshot would keep by its name, kind, and size goes into `fetchable` with its blob id, at its held path for a
    code file kept in an agent folder, which `documents` records. Names are claimed once, in git's order, by the path
    each file is written at, as in a snapshot written whole (see `_kept_content`). A path set aside to fetch is
    claimed where git lists it. One that is a case twin (see `_case_twins`) is read first, but never written, so that
    when it is binary it is left out as `binary` and claims no name, as a snapshot written whole leaves it out. So a
    lazy snapshot keeps and leaves out what a whole one does, for every merge the name key states.

    A changed file over the size limit that `probed` accepts has only its first BINARY_PROBE_BYTES read, through
    `prefix_reader`, and is `binary` when they are (see `_size_limit_reason`).
    """
    # -z ends each entry with NUL and quotes no name, and the listing is read whole, so no path loses a character.
    listing = _run_git(checkout, runner, "ls-tree", "-r", "-z", "-l", "--full-tree", commit)
    pending: list[tuple[str, str, int]] = []
    for record in listing.split("\0"):
        if not record:
            continue
        fields, separator, name = record.partition("\t")
        parts = fields.split()
        if not separator or len(parts) != 4:
            raise RuntimeContractError(f"git ls-tree printed an unexpected entry: {record!r}")
        mode, kind, blob, size = parts
        if kind == "commit":
            continue
        length = whole_number.parse(size)
        if kind != "blob" or not GIT_OBJECT_ID.fullmatch(blob) or length is None:
            raise RuntimeContractError(f"git ls-tree printed an unexpected entry: {record!r}")
        entry = "symbolic-link" if mode == "120000" else "file" if mode.startswith("100") else "non-regular"
        relative, reason = _entry_exclusion(name, entry, length, changed_paths, room, configured)
        if reason == "file-size-limit" and relative in changed_paths and probed(relative):
            reason = _size_limit_reason(prefix_reader(checkout, blob, length))
        if reason is None:
            pending.append((relative, blob, length))
        else:
            yield relative, reason
    written: dict[str, str] = {}
    documents = documents or _Documents(changed_paths, room)
    later: dict[str, str] = fetchable if fetchable is not None else {}
    planned = [(relative, blob, size, _WRITE) for relative, blob, size in pending]
    if upfront is not None and fetchable is not None:
        planned = _set_aside_fetchable(pending, upfront, documents)
    blobs = iter(blob_reader(checkout, [blob for _, blob, _, way in planned if way != _FETCH]))
    try:
        for relative, blob, length, way in planned:
            member = _planned_member(relative, blob, length, way, blobs, later, written, documents)
            if member is not None:
                yield member
    finally:
        close = getattr(blobs, "close", None)
        if close is not None:  # a generator reader ends its git process
            close()


# How a lazy snapshot takes a path it keeps: written now, read for its binary test and then set aside to fetch, or set
# aside to fetch unread.
_WRITE, _PROBE, _FETCH = "write", "probe", "fetch"


def _planned_member(
    relative: str,
    blob: str,
    length: int,
    way: str,
    blobs: Iterator[bytes],
    fetchable: dict[str, str],
    written: dict[str, str],
    documents: _Documents,
) -> SnapshotMember | None:
    """One path of a snapshot's plan taken as `way` says (see `_set_aside_fetchable`): the member a path read from
    `blobs` gives, as `_kept_content` gives it, or None for a path listed in `fetchable` instead. A case twin read for
    its binary test alone is that member when it is binary, and otherwise is set aside, or is a `name-collision` when a
    path before it took its name. A path set aside unread can take no name another path takes, so its claim failing
    refuses the snapshot rather than leave out a file a snapshot written whole might hold."""
    if way == _FETCH:
        if not _fetch_later(relative, blob, fetchable, written, documents):
            raise RuntimeContractError(
                f"Source snapshot path {relative} was set aside to fetch, but a case-insensitive file system merges it "
                "with a path the snapshot holds"
            )
        return None
    content = next(blobs, None)
    if content is None:
        raise RuntimeContractError("git cat-file returned fewer blobs than the commit's tree lists")
    if len(content) != length:
        raise RuntimeContractError(f"Source blob size changed: {relative}")
    if way == _PROBE and not is_binary(content):
        return None if _fetch_later(relative, blob, fetchable, written, documents) else (relative, NAME_COLLISION)
    return _kept_content(relative, content, written, documents)


def _set_aside_fetchable(
    pending: list[tuple[str, str, int]], upfront: Callable[[str], bool], documents: _Documents
) -> list[tuple[str, str, int, str]]:
    """A lazy snapshot's plan for the paths it keeps, in git's order: a changed path, or one `upfront` accepts, is
    written now (`_WRITE`); any other is set aside to fetch (see `_fetch_later`), unread (`_FETCH`), or, when it is a
    case twin (see `_case_twins`), read first for the binary test alone (`_PROBE`), so it claims a name only where a
    snapshot written whole would."""
    twins = _case_twins(pending, documents)
    planned: list[tuple[str, str, int, str]] = []
    for relative, blob, size in pending:
        written_now = relative in documents.changed or upfront(relative)
        planned.append((relative, blob, size, _WRITE if written_now else _PROBE if relative in twins else _FETCH))
    return planned


def _fetch_later(
    relative: str, blob: str, fetchable: dict[str, str], written: dict[str, str], documents: _Documents
) -> bool:
    """Claim a path a lazy snapshot sets aside in `written`, by the path it would be written at, and list it in
    `fetchable` with its blob id, at its held path for a code file kept in an agent folder, which `documents` records;
    or return False, listing nothing, when a path git lists before it was claimed at a path a case-insensitive file
    system would merge with it (see `_claim_name`), as a snapshot written whole leaves it out."""
    target = held_code_path(relative) or relative
    if not _claim_name(target, written):
        return False
    fetchable[target] = blob
    if target != relative:
        documents.held[relative] = target
    return True


def _tarball_members(
    archive: Path,
    changed_paths: frozenset[str],
    room: PathRoom,
    configured: Exclusion = _never_excluded,
    documents: _Documents | None = None,
    probed: Exclusion = _never_excluded,
) -> Generator[SnapshotMember]:
    """Each entry of GitHub's tarball below its top folder, as (path, content bytes) when the snapshot keeps it or
    (path, reason) when not, a changed document's content being its extracted text, which `documents` records. A
    changed file over the size limit that `probed` accepts has only the first BINARY_PROBE_BYTES of its entry read
    (see `_size_limit_reason`). The count and size limits are the caller's to apply."""
    written: dict[str, str] = {}
    documents = documents or _Documents(changed_paths, room)
    with tarfile.open(archive, mode="r:gz") as source:
        for member in source:
            parts = PurePosixPath(member.name).parts[1:]
            if member.isdir() or not parts:
                continue
            kind = "file" if member.isfile() else "symbolic-link" if member.issym() else "non-regular"
            name = PurePosixPath(*parts).as_posix()
            relative, reason = _entry_exclusion(name, kind, member.size, changed_paths, room, configured)
            if reason == "file-size-limit" and relative in changed_paths and probed(relative):
                reason = _size_limit_reason(_member_bytes(source, member, relative, BINARY_PROBE_BYTES))
            if reason is not None:
                yield relative, reason
                continue
            content = _member_bytes(source, member, relative)
            if len(content) != member.size:
                raise RuntimeContractError(f"Source snapshot member size changed: {relative}")
            yield _kept_content(relative, content, written, documents)


def _member_bytes(source: tarfile.TarFile, member: tarfile.TarInfo, relative: str, limit: int = -1) -> bytes:
    """A tarball entry's bytes, or with `limit` only its first that many, the rest never read."""
    extracted = source.extractfile(member)
    if extracted is None:
        raise RuntimeContractError(f"Cannot read source snapshot member: {relative}")
    with extracted:
        return extracted.read(limit)


def _populate_snapshot(
    members: Iterable[SnapshotMember],
    destination: Path,
    *,
    repository: str,
    commit: str,
    fetchable: dict[str, str] | None = None,
    extracted: dict[str, str] | None = None,
    held: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Write the members and the manifest, which lists `fetchable` when it is given, once the members have filled it:
    the snapshot is then lazy. It lists `extracted` and `held` too, once the members have filled them, when they name
    a document or a held code file.

    A member the file system finds is another spelling of a folder or file already written, which `_claim_name` let
    through (a Windows short name, or a case it folds otherwise), is written nowhere and excluded as a
    `name-collision`, a document or a held code file by its own path, so nothing written before it is replaced."""
    hashes: dict[str, str] = {}
    excluded: dict[str, str] = {}
    total_bytes = 0
    directories: set[str] = set()
    pending: list[tuple[str, int, Future[bool]]] = []

    def settle(relative: str, length: int, write: Future[bool]) -> None:
        nonlocal total_bytes
        if not write.result():
            del hashes[relative]
            total_bytes -= length
            _collided(relative, excluded, extracted, held)

    # Real-time antivirus scans each new file, which costs milliseconds of latency per file but little CPU, so
    # overlapping the writes hides most of it. Directories are created and checked once, before their files.
    with ThreadPoolExecutor(SNAPSHOT_WRITE_WORKERS) as pool:
        for relative, content in members:
            if isinstance(content, str):
                excluded[relative] = content
                continue
            folder = relative.rpartition("/")[0]
            # By name, since a Windows path equals its other spellings.
            if folder not in directories and not _made_own_folder(destination, relative):
                _collided(relative, excluded, extracted, held)
                continue
            directories.add(folder)
            if len(hashes) >= MAX_SOURCE_SNAPSHOT_FILES:
                raise RuntimeContractError("Source snapshot exceeds the file-count limit")
            total_bytes += len(content)
            if total_bytes > MAX_SOURCE_SNAPSHOT_BYTES:
                raise RuntimeContractError("Source snapshot exceeds the size limit")
            hashes[relative] = hashlib.sha256(content).hexdigest()
            pending.append((relative, len(content), pool.submit(_write_free_name, destination, relative, content)))
            if len(pending) >= SNAPSHOT_WRITE_WORKERS * 4:  # bound the file contents held in memory
                settle(*pending.pop(0))
        for entry in pending:
            settle(*entry)
    metadata: dict[str, Any] = {
        "schema_version": SOURCE_SNAPSHOT_SCHEMA_VERSION,
        "repository": repository,
        "source_commit": commit,
        "source_hashes": hashes,
        "excluded_paths": excluded,
    }
    if fetchable is not None:
        if len(hashes) + len(fetchable) > MAX_SOURCE_SNAPSHOT_FILES:
            raise RuntimeContractError("Source snapshot exceeds the file-count limit")
        metadata[SNAPSHOT_FETCHABLE] = fetchable
    if extracted:
        metadata[SNAPSHOT_EXTRACTED] = dict(sorted(extracted.items()))
    if held:
        metadata[SNAPSHOT_HELD] = dict(sorted(held.items()))
    # Written whatever its size, since every script that reads the manifest takes it whole. The file-count limit holds
    # the files it keeps and can fetch, but only the head's own tree bounds the paths it lists as excluded.
    atomic_write_json(destination / SOURCE_SNAPSHOT_MANIFEST, metadata, maximum_bytes=None)
    # The hashes were computed from the bytes just written, in this process; re-reading them proves nothing more.
    return verify_source_snapshot(destination, expected_repository=repository, expected_commit=commit, contents=False)


def _made_own_folder(destination: Path, relative: str) -> bool:
    """Make the folder of a member about to be written, checked for reparse points and escape, and return True; or make
    nothing and return False when the file system finds the member's path is another spelling of a folder or file
    already written (see `_other_name`)."""
    if _other_name(destination, relative) is not None:
        return False
    parent = destination.joinpath(*PurePosixPath(relative).parts).parent
    parent.mkdir(parents=True, exist_ok=True)
    _require_safe_snapshot_path(destination, parent)
    return True


def _collided(
    relative: str, excluded: dict[str, str], extracted: dict[str, str] | None, held: dict[str, str] | None
) -> None:
    """Exclude a member written nowhere as a `name-collision`: a document's text by the document's own path, which
    `extracted` then no longer lists, and a held code file by its repository path, which `held` then no longer
    lists."""
    documents = extracted if extracted is not None else {}
    document = next((path for path, form in documents.items() if held_path(path, form) == relative), None)
    if document is not None:
        del documents[document]
    code = next((path for path, target in (held or {}).items() if target == relative), None)
    if held is not None and code is not None:
        del held[code]
    excluded[document or code or relative] = NAME_COLLISION


def snapshot_bytes(root: Path, metadata: dict[str, Any]) -> int:
    """The total size of the files a snapshot its manifest verified holds, its manifest left out."""
    return sum(root.joinpath(*PurePosixPath(relative).parts).stat().st_size for relative in metadata["source_hashes"])


def _prepare_destination(destination: Path) -> None:
    if file_presence.is_directory(destination) and any(destination.iterdir()):
        raise RuntimeContractError("Source snapshot destination must be empty")
    destination.mkdir(parents=True, exist_ok=True)


def materialize_source_snapshot(
    checkout: Path,
    repository: str,
    commit: str,
    destination: Path,
    *,
    runner: Runner = subprocess_runner,
    changed_paths: Iterable[str] = (),
    blob_reader: BlobReader = git_blob_reader,
    upfront: Callable[[str], bool] | None = None,
    exclude: Sequence[str] = (),
    refused: dict[str, str] | None = None,
    unreviewed_suffixes: Iterable[str] = (),
    prefix_reader: BlobPrefixReader = git_blob_prefix,
) -> dict[str, Any]:
    """Snapshot the exact commit from a local checkout's object store (no worktree or branch change).

    It promises the committed bytes: each file's blob as the object store holds it, read with `git ls-tree` and
    `git cat-file`, with no .gitattributes entry, Git setting, or filter applied, so the reviewer reads exactly what
    the author committed. `deploy.py --at` promises a checkout's bytes instead, on purpose, through `git archive`, and
    tests/validation/tree_readers.py names each reader of a commit's tree with the bytes it promises.

    With `upfront`, the snapshot is lazy: it holds the changed files and the paths `upfront` accepts, and its
    manifest lists every other path it would hold, with its blob id, under `fetchable`, for `fetch_source_file`.
    A path one of the `exclude` globs matches is a `configured` exclusion, never written or fetchable. A changed
    document is held as its extracted text, which the manifest lists under `extracted`, and `refused` is given why
    each one whose extraction was refused is `unextractable`. A changed file over the size limit is read only as far
    as `probes` says, through `prefix_reader`, with the repository's `unreviewed_suffixes`.
    """
    repository = validate_repository_identity(repository)
    if not GIT_OBJECT_ID.fullmatch(commit):
        raise RuntimeContractError("Source snapshot commit is invalid")
    verify_checkout_remote(checkout, repository, runner)
    resolved_commit = output_line(_run_git(checkout, runner, "rev-parse", "--verify", f"{commit}^{{commit}}")).lower()
    if resolved_commit != commit:
        raise RuntimeContractError("Source snapshot commit did not resolve exactly")
    _prepare_destination(destination)
    try:
        room = path_room(destination)
        fetchable: dict[str, str] | None = None if upfront is None else {}
        documents = _Documents(frozenset(changed_paths), room)
        members = _commit_members(
            checkout,
            commit,
            runner,
            blob_reader,
            frozenset(changed_paths),
            room,
            upfront=upfront,
            fetchable=fetchable,
            configured=configured_exclusion(exclude),
            documents=documents,
            probed=probes(unreviewed_suffixes),
            prefix_reader=prefix_reader,
        )
        with closing(members):
            snapshot = _populate_snapshot(
                members,
                destination,
                repository=repository,
                commit=commit,
                fetchable=fetchable,
                extracted=documents.extracted,
                held=documents.held,
            )
        if refused is not None:
            refused.update(documents.refused)
        return snapshot
    except BaseException:
        shutil.rmtree(destination, ignore_errors=True)
        raise


ABBREVIATED_OBJECT_ID = re.compile(r"[0-9a-f]{7,64}")


def blob_matches(blob: str, content: bytes) -> bool:
    """Whether `content` hashes to the full git blob id `blob`."""
    return bool(GIT_OBJECT_ID.fullmatch(blob)) and _git_blob_id(_blob_algorithm(blob), len(content), [content]) == blob


def read_blob(
    checkout: Path, abbreviation: str, runner: Runner = subprocess_runner, *, maximum: int | None = None
) -> bytes | None:
    """The exact bytes of the blob a diff's `index` line names by its abbreviated id, from the checkout's object store,
    once the id resolves to exactly one blob and the bytes hash to it.

    With `maximum`, a blob over that many bytes is None: its size is read first, by the full id it resolved to, and its
    content is never asked for. The size and the content are read by that one id, so they are of one object.
    """
    if not ABBREVIATED_OBJECT_ID.fullmatch(abbreviation):
        raise RuntimeContractError(f"Not an abbreviated blob id: {abbreviation!r}")
    blob = output_line(_run_git(checkout, runner, "rev-parse", "--verify", f"{abbreviation}^{{blob}}")).lower()
    if not blob.startswith(abbreviation) or not GIT_OBJECT_ID.fullmatch(blob):
        raise RuntimeContractError(f"Blob {abbreviation} did not resolve exactly")
    if maximum is not None:
        sizing = ("cat-file", "-s", blob)
        size = git_in(checkout, runner, *sizing)
        if size.returncode != 0:
            reason = git_reason(sizing, size)
            raise RuntimeContractError(f"The checkout did not return the size of blob {blob}: {reason}")
        length = whole_number.parse(output_line(size.stdout))
        if length is None:
            raise RuntimeContractError(f"The checkout did not return the size of blob {blob}")
        if length > maximum:
            return None
    reading = ("cat-file", "blob", blob)
    result = git_in(checkout, runner, *reading)
    if result.returncode != 0:
        raise RuntimeContractError(f"The checkout did not return blob {blob}: {git_reason(reading, result)}")
    content = result.output_bytes()
    if not blob_matches(blob, content):
        raise RuntimeContractError(f"The checkout returned content that does not hash to blob {blob}")
    return content


def fetch_source_file(
    checkout: Path,
    root: Path,
    relative: str,
    *,
    repository: str,
    commit: str,
    staging: Path,
    blob_reader: BlobReader = git_blob_reader,
) -> Path | str:
    """A head file's path in the snapshot at `root`, written there from the commit when a lazy snapshot lists it as
    fetchable, or the reason the snapshot leaves it out (an exclusion's, `binary`, or `name-collision` for a fetchable
    path the file system finds is another spelling of a file or folder the snapshot already holds, such as a Windows
    short name, which is written nowhere).

    Only a path the manifest names is looked up, so nothing a caller passes becomes a file name: a path the commit
    does not hold as a file, in any other spelling, raises with nothing written. The blob is read from `checkout`'s
    object store by the id the manifest lists, and its bytes must hash to that id. It is written through a temporary
    file in `staging`, which must be on the snapshot's volume, into a folder checked for reparse points and escape,
    and the snapshot's total size limit holds. A file already there is checked against its id instead. A document
    held as extracted text is returned as that text, wherever the snapshot holds it, and a code file kept in an agent
    folder, named by its repository path, as the file at its held path, fetched and checked as any other.
    """
    metadata, tree, held, _ = _verify_snapshot(
        root, expected_repository=repository, expected_commit=commit, contents=False
    )
    form = metadata.get(SNAPSHOT_EXTRACTED, {}).get(relative)
    if form is not None:
        _snapshot_path(root, relative)  # the document's own name is judged before its text's is joined
        return root.joinpath(*PurePosixPath(held_path(relative, form)).parts)
    named = relative
    relative = metadata.get(SNAPSHOT_HELD, {}).get(named, named)
    if relative in metadata["source_hashes"]:
        return _snapshot_path(root, relative)
    if relative in metadata["excluded_paths"]:
        return str(metadata["excluded_paths"][relative])
    blob = metadata.get(SNAPSHOT_FETCHABLE, {}).get(relative)
    if blob is None:
        raise RuntimeContractError(f"The head commit has no file {json_writer.dumps(named)} the snapshot can hold")
    target = _snapshot_path(root, relative)
    if _other_name(root, relative) is not None:
        return NAME_COLLISION
    if relative in tree.files:
        _require_blob(root, relative, blob)
        return target
    blobs = iter(blob_reader(checkout, [blob]))
    try:
        content = next(blobs, None)
    finally:
        close = getattr(blobs, "close", None)
        if close is not None:  # a generator reader ends its git process
            close()
    if content is None:
        raise RuntimeContractError(f"The checkout did not return blob {blob} of {json_writer.dumps(named)}")
    if not blob_matches(blob, content):
        raise RuntimeContractError(
            f"The checkout returned content that does not hash to blob {blob} of {json_writer.dumps(named)}"
        )
    if is_binary(content):
        return "binary"
    if held + len(content) > MAX_SOURCE_SNAPSHOT_BYTES:
        raise SnapshotFull("Source snapshot would exceed the size limit")
    target.parent.mkdir(parents=True, exist_ok=True)
    _require_safe_snapshot_path(root, target.parent)
    handle, name = tempfile.mkstemp(prefix="fetch-", dir=staging)
    temporary = Path(name)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(content)
        try:
            temporary.replace(target)
        except PermissionError:  # another reviewer fetched it first and the file is open
            if not target.is_file() or target.read_bytes() != content:
                raise
    finally:
        temporary.unlink(missing_ok=True)
    return target


def cited_file(
    checkout: Path | None,
    root: Path,
    relative: str,
    *,
    repository: str,
    commit: str,
    staging: Path,
    blob_reader: BlobReader = git_blob_reader,
) -> bytes | str:
    """The committed bytes of the head file at repository path `relative`, as the snapshot at `root` holds them, for a
    finding's `cited`, or why no line of it can be cited.

    The path is judged by its spelling alone before anything is opened: one the snapshot writes itself, its manifest
    or a path in HELD_TEXT_FOLDER in any case, is SNAPSHOT_WRITTEN, since `cited` names a repository path and never
    where the snapshot holds a document's text or an agent folder's code; a document held as extracted text is
    EXTRACTED_TEXT; a path is then mapped, as `fetch_source_file` maps it, to where the snapshot holds it, and that
    path must be a key of the manifest's `source_hashes`, `excluded_paths`, or `fetchable`, compared as strings, so a
    spelling another file system merges with a held file's, such as another case or a short name, is NOT_HELD and
    never opens that file. An excluded path gives its exclusion's reason. A held file's bytes must hash as the
    manifest lists them; a fetchable one is fetched as `source-file` fetches it, which gives NAME_COLLISION or
    `binary`, or raises SnapshotFull at the snapshot's size limit, and its bytes must hash to its blob id. A mismatch,
    a checkout that does not return the blob, and a manifest that does not verify raise RuntimeContractError. Anything
    but a regular file where a held file lies, such as a FIFO, whose open would wait for a writer, raises
    `file_presence.NotAFile`, an OSError, before anything opens it."""
    if _is_reserved_snapshot_path(relative):
        return SNAPSHOT_WRITTEN
    metadata, _ = _read_snapshot_metadata(root)
    require_snapshot_source(metadata, repository, commit)
    hashes, excluded, fetchable = _snapshot_maps(metadata)
    if relative in metadata.get(SNAPSHOT_EXTRACTED, {}):
        return EXTRACTED_TEXT
    place = metadata.get(SNAPSHOT_HELD, {}).get(relative, relative)
    if not isinstance(place, str):
        raise RuntimeContractError(f"Source snapshot holds {json_writer.dumps(relative)} at no path")
    if place in excluded:
        return str(excluded[place])
    if place in hashes:
        held = _snapshot_path(root, place)
        file_presence.is_present(held)  # NotAFile for a FIFO or a folder, before anything opens it
        content = held.read_bytes()
        if hashlib.sha256(content).hexdigest() != hashes[place]:
            raise RuntimeContractError(f"Source snapshot hash mismatch: {place}")
        return content
    if place not in fetchable:
        return NOT_HELD
    if checkout is None:
        raise RuntimeContractError(
            f"Source snapshot lists {json_writer.dumps(relative)} to fetch but names no checkout"
        )
    found = fetch_source_file(
        checkout, root, relative, repository=repository, commit=commit, staging=staging, blob_reader=blob_reader
    )
    if isinstance(found, str):
        return found
    content = found.read_bytes()
    if not blob_matches(str(fetchable[place]), content):
        raise RuntimeContractError(f"Source snapshot file does not match its blob: {place}")
    return content


def search_source(
    checkout: Path | None, root: Path, pattern: str, *, repository: str, commit: str
) -> tuple[list[tuple[str, str, str]], bool]:
    """Matches of an extended regular expression in the head commit's files, as (path, line number, text), in the
    paths the snapshot at `root` can hold only, and whether more than MAX_SEARCH_MATCHES were found.

    `git grep` searches the commit's tree in `checkout`, so a lazy snapshot is searched whole. Without a checkout, the
    snapshot holds every file, and `git grep --no-index` searches its files as written, each one the manifest hashes,
    through an isolated `GitClient`, so no repository in the snapshot or above it, and no configuration, shapes what it
    prints. A search git reports an error in, such as a file or a blob it could not read, fails rather than answering
    for fewer files than it covers, and so does one in which git prints output of another shape than a match's
    (`_grep_record`), naming only the path it printed. It matches bytes, so the locale changes nothing it finds and a
    line holding a byte that is not UTF-8 is matched past it: a `.` or a bracket expression matches one byte of a
    character outside ASCII. It treats every file as text, so no attribute the checkout sets decides what is binary; the
    snapshot's own test does. A file the snapshot holds passed it when it was written, and a file it lists to fetch
    later is read by its blob id from one `git cat-file --batch` and tested the first time it matches. No textconv
    applies. Each line is read only as far
    as a match can show, so a long line of a binary file is never held whole, and its text is read as UTF-8 with
    U+FFFD for any other byte, cut at MAX_MATCH_CHARACTERS. A path the snapshot excludes, such as an agent
    instruction file, is left out, and so is a document the snapshot holds as its extracted text, wherever it holds
    that text: the commit holds the document's own bytes, not the text a reviewer reads. A code file kept in an agent
    folder is searched as the file its held path names: by its repository path in the commit, which `source-file`
    takes, and by its held path in a snapshot that holds every file, which a reviewer reads.
    """
    metadata = _verify_snapshot(root, expected_repository=repository, expected_commit=commit, contents=False)[0]
    fetchable: dict[str, str] = metadata.get(SNAPSHOT_FETCHABLE, {}) if checkout is not None else {}
    held: dict[str, str] = metadata.get(SNAPSHOT_HELD, {}) if checkout is not None else {}
    text = dict.fromkeys(metadata["source_hashes"], True)  # path -> whether the snapshot's test finds it text
    for path, form in metadata.get(SNAPSHOT_EXTRACTED, {}).items():
        text.update({path: False, held_path(path, form): False})
    prefix = f"{commit}:".encode("ascii") if checkout is not None else b""
    # The commit, the longest path, two NULs, a line number, and enough bytes of text to run past
    # MAX_MATCH_CHARACTERS however they decode.
    longest = max((len(path.encode("utf-8", "surrogateescape")) for path in [*text, *fetchable]), default=0)
    limit = len(prefix) + longest + 32 + 4 * (MAX_MATCH_CHARACTERS + 1)
    # Every option that shapes the output is given, so no configuration git reads adds a column or a submodule's lines.
    arguments = ["grep", "--null", "--line-number", "-a", "-E", "--no-color", "--no-column", "--no-recurse-submodules"]
    if checkout is None:
        arguments += ["--no-index"]
    else:
        arguments += ["--full-name", commit]
    # In the snapshot, git runs isolated: it finds no repository there or above it and reads no configuration.
    client = GitClient(isolated=checkout is None)
    matches: list[tuple[str, str, str]] = []
    try:
        with ExitStack() as processes:
            stream = processes.enter_context(
                client.stream([*arguments, "--"], directory=checkout or root, pattern=pattern, match_bytes=True)
            )
            stream.stdin.close()
            binary: Callable[[str], bool] | None = None
            # A path the snapshot writes holds no line break, so only the checkout route reads one across lines.
            while (record := _grep_record(stream, limit, prefix, across_lines=checkout is not None)) is not None:
                name, number, found = record
                if name is None:
                    continue  # a path holding a line break, or longer than any the snapshot holds
                path = name.decode("utf-8", "surrogateescape")
                kept = held.get(path, path)
                if kept not in text and kept not in fetchable:
                    continue
                if kept not in text and checkout is not None:
                    binary = binary or processes.enter_context(_blob_binary_test(checkout))
                    text[kept] = not binary(fetchable[kept])
                if not text[kept]:
                    continue
                if len(matches) == MAX_SEARCH_MATCHES:
                    _require_whole_search(stream)
                    return matches, True
                matches.append((path, number, _match_text(found)))
            status = stream.wait()
            if status not in {0, 1}:  # 1 is no match
                raise RuntimeContractError(
                    reason_line(stream.stderr()) or f"git grep failed with exit code {stated_exit(status)}"
                )
            _require_whole_search(stream)
    except GitError as exc:
        raise RuntimeContractError(str(exc)) from exc
    return matches, False


def _require_whole_search(stream: GitStream) -> None:
    """Fail a search git reported an error in. git grep prints `error: ...` for a file or blob it cannot read and goes
    on, exiting 0 when another file matched and 1 when none did, so its status alone would report a result over fewer
    files than it was asked to search. Its matches go to stdout, so any line on stderr fails the search, as one the
    search cannot tell from such an error. Checked at the match limit too, for the errors printed by then."""
    errors = reason_line(stream.stderr())
    if errors:
        raise RuntimeContractError(f"git grep could not search every file: {errors}")


def _grep_record(
    stream: GitStream, limit: int, prefix: bytes, *, across_lines: bool
) -> tuple[bytes | None, str, bytes] | None:
    """The next match `git grep --null --line-number` printed, as its path after `prefix`, its line number, and its
    text as far as one read of at most `limit` bytes holds it; None at the end of the output.

    git prints each match as `prefix`, its path, a NUL, its line number, a NUL, and its text, ended by a newline, and
    quotes no path, so a path holds any byte but NUL, a line break included, a number only digits, and a text any byte
    but a newline. So the path is read up to its NUL, past the read limit, and with `across_lines` past a line break;
    one that runs past either is given as None, since the snapshot holds no such path: a line break makes it an
    `unsafe-path` exclusion, and a read of `limit` bytes holds the prefix and the longest path the snapshot holds or
    lists. What protects the reading after such a path is that the next match must start with `prefix` again. A line
    after a line break that starts with `prefix` is no part of a path, since no path holds the id of the commit that
    holds it: it starts a record, so the line before it, which has no NUL, is no match git prints. The number is read
    up to its NUL, past the read limit too, and the rest of a text the read cut is read past.

    Raises RuntimeContractError for output of any other shape, naming the path field alone, never a text, which may be
    an excluded file's: a match that does not start with `prefix`, a path that runs past a line break without
    `across_lines` or into a line that starts with `prefix`, a number that is no whole number or that a line break or
    the output ends, and output that ends inside a path."""
    piece = stream.readline(limit)
    if not piece:
        return None
    field = piece.partition(b"\0")[0]
    if not piece.startswith(prefix):
        raise _unreadable_match(field)
    within = True  # the path fits in the first read
    while b"\0" not in piece:
        if piece.endswith(b"\n") and not across_lines:
            raise _unreadable_match(field)
        ended = piece.endswith(b"\n")
        piece = stream.readline(limit)
        if not piece or (ended and piece.startswith(prefix)):
            raise _unreadable_match(field)
        within = False
    name, _, rest = piece.partition(b"\0")
    number, separator, found = rest.partition(b"\0")
    while not separator and not piece.endswith(b"\n") and len(number) <= whole_number.DIGIT_LIMIT:
        piece = stream.readline(limit)
        if not piece:
            break
        number, separator, found = (number + piece).partition(b"\0")
    line = whole_number.parse(number.decode("ascii", "replace")) if separator else None
    if line is None:
        raise _unreadable_match(field)
    if not piece.endswith(b"\n"):
        _skip_line(stream)
    return (name[len(prefix) :] if within else None), number.decode("ascii"), found.rstrip(b"\r\n")


def _unreadable_match(field: bytes) -> RuntimeContractError:
    """The refusal of git grep output of another shape than a match's, naming its path field: the bytes before its
    first NUL, never its text."""
    return RuntimeContractError(f"git grep printed a line this cannot read: {field.decode('utf-8', 'replace')!r}")


def _skip_line(stream: GitStream) -> None:
    """Read past the rest of a line a limited `readline` cut, a mebibyte at a time."""
    while (piece := stream.readline(1024 * 1024)) and not piece.endswith(b"\n"):
        pass


@contextmanager
def _blob_binary_test(checkout: Path) -> Iterator[Callable[[str], bool]]:
    """The snapshot's binary test of a blob, read by its id from one `git cat-file --batch` that stays open."""
    with GitClient().stream(["cat-file", "--batch"], directory=checkout) as stream:

        def binary(blob: str) -> bool:
            if not GIT_OBJECT_ID.fullmatch(blob):
                raise RuntimeContractError(f"Not a git object id: {blob!r}")
            stream.stdin.write(f"{blob}\n".encode("ascii"))
            stream.stdin.flush()
            return is_binary(_read_batch_blob(stream, blob))

        yield binary
        stream.stdin.close()


def match_cut(text: str) -> str:
    """`text` cut to MAX_MATCH_CHARACTERS, with `...` after a cut, as a search's matched line and a cited line are."""
    return text if len(text) <= MAX_MATCH_CHARACTERS else text[:MAX_MATCH_CHARACTERS] + "..."


def _match_text(text: bytes) -> str:
    """A matched line as one line of text, cut to MAX_MATCH_CHARACTERS."""
    return match_cut(text.decode("utf-8", "replace").replace("\r", " ").replace("\0", " "))


@dataclass(frozen=True)
class SnapshotSize:
    """What a source snapshot of one commit would hold, measured with the snapshot's own rules."""

    files: int
    bytes: int
    excluded: dict[str, int]  # exclusion reason -> file count
    directories: dict[str, int]  # top-level directory ("" for root files) -> bytes kept
    fetchable: int = 0  # the files a lazy snapshot lists to fetch later, which count toward the file-count limit only

    def limit_error(self) -> str | None:
        """Why prepare would refuse this snapshot, naming the largest directories, or None when it fits."""
        files = self.files + self.fetchable
        if files > MAX_SOURCE_SNAPSHOT_FILES:
            return f"it would hold {files} files, over the {MAX_SOURCE_SNAPSHOT_FILES}-file limit"
        if self.bytes <= MAX_SOURCE_SNAPSHOT_BYTES:
            return None
        largest = sorted(self.directories.items(), key=lambda item: (-item[1], item[0]))[:5]
        return (
            f"it would hold {self.bytes / 2**20:.1f} MiB, over the {MAX_SOURCE_SNAPSHOT_BYTES / 2**20:.0f} MiB limit; "
            "largest top-level directories: "
            + ", ".join(f"{listed_name(name, str) or '(root)'} {size / 2**20:.1f} MiB" for name, size in largest)
        )


def measure_source_snapshot(
    checkout: Path,
    commit: str,
    *,
    destination: Path,
    runner: Runner = subprocess_runner,
    changed_paths: Iterable[str] = (),
    blob_reader: BlobReader = git_blob_reader,
    exclude: Sequence[str] = (),
    upfront: Callable[[str], bool] | None = None,
    unreviewed_suffixes: Iterable[str] = (),
) -> SnapshotSize:
    """Measure the snapshot materialize_source_snapshot would write for a commit at `destination`, without writing it.

    It applies the same exclusions, the room `destination` leaves each path included, and fails on the same
    unrepresentable entries, but not on the count or size limits, so a commit over them reports how far over it is.
    With `upfront`, it measures the lazy snapshot: the files it would write, read and sized, and the files it would
    list as fetchable, counted without being read, as the snapshot counts them against its limits. A changed file
    over the size limit is probed as the snapshot probes it, with the repository's `unreviewed_suffixes`.
    """
    excluded: dict[str, int] = {}
    directories: dict[str, int] = {}
    files = 0
    room = path_room(destination)
    fetchable: dict[str, str] | None = None if upfront is None else {}
    members = _commit_members(
        checkout,
        commit,
        runner,
        blob_reader,
        frozenset(changed_paths),
        room,
        upfront=upfront,
        fetchable=fetchable,
        configured=configured_exclusion(exclude),
        probed=probes(unreviewed_suffixes),
    )
    with closing(members):
        for relative, content in members:
            if isinstance(content, str):
                excluded[content] = excluded.get(content, 0) + 1
                continue
            files += 1
            top = relative.split("/", 1)[0] if "/" in relative else ""
            directories[top] = directories.get(top, 0) + len(content)
    return SnapshotSize(files, sum(directories.values()), excluded, directories, len(fetchable or {}))


def _git_blob_id(algorithm: str, size: int, chunks: Iterable[bytes]) -> str:
    """The git object id of a blob of `size` bytes, hashed as git hashes it: a `blob <size>` header, NUL, content."""
    digest = hashlib.new(algorithm)
    digest.update(f"blob {size}\0".encode("ascii"))
    total = 0
    for chunk in chunks:
        digest.update(chunk)
        total += len(chunk)
    if total != size:
        raise RuntimeContractError("A tarball entry's size changed while it was read")
    return digest.hexdigest()


def _chunks(stream: IO[bytes]) -> Iterator[bytes]:
    while chunk := stream.read(1024 * 1024):
        yield chunk


def _listed_blobs(tree: Any) -> Counter[tuple[str, str, str]]:
    """Each blob GitHub's trees API lists, as (path, kind, id); folders and submodules have none."""
    listing = READ.json_object(tree, "tree listing")
    entries = READ.array(listing.get("tree"), "tree listing.tree")
    if listing.get("truncated") is not False:
        raise RuntimeContractError("GitHub truncated the tree listing")
    blobs: Counter[tuple[str, str, str]] = Counter()
    for index, value in enumerate(entries):
        path = f"tree listing.tree[{index}]"
        entry = READ.json_object(value, path)
        if READ.one_of(entry.get("type"), f"{path}.type", ("blob", "tree", "commit")) != "blob":
            continue
        name = READ.repository_path(entry.get("path"), f"{path}.path")
        mode = READ.string(entry.get("mode"), f"{path}.mode", empty=True)
        blob = READ.hex_digest(entry.get("sha"), f"{path}.sha", 40, 64)
        blobs[(name, "symbolic-link" if mode == "120000" else "file", blob)] += 1
    return blobs


def _tarball_blobs(archive: Path, algorithm: str) -> Counter[tuple[str, str, str]]:
    """Each entry of GitHub's tarball below its top folder as (path, kind, git object id), a name that is not UTF-8
    with one U+FFFD per undecodable byte, as GitHub's listing gives it. An entry a tree cannot hold has no id."""
    blobs: Counter[tuple[str, str, str]] = Counter()
    with tarfile.open(archive, mode="r:gz") as source:
        for member in source:
            parts = PurePosixPath(member.name).parts[1:]
            if member.isdir() or not parts:
                continue
            name = replace_undecodable(PurePosixPath(*parts).as_posix())[0]
            if member.issym():
                target = member.linkname.encode("utf-8", "surrogateescape")
                blobs[(name, "symbolic-link", _git_blob_id(algorithm, len(target), [target]))] += 1
            elif member.isfile():
                extracted = source.extractfile(member)
                if extracted is None:
                    raise RuntimeContractError(f"Cannot read tarball entry {json_writer.dumps(name)}")
                blobs[(name, "file", _git_blob_id(algorithm, member.size, _chunks(extracted)))] += 1
            else:
                blobs[(name, "non-regular", "")] += 1
    return blobs


def verify_github_tarball(archive: Path, tree: Any, *, repository: str, commit: str) -> None:
    """Fail unless GitHub's tarball holds exactly the blobs of the commit's tree, as GitHub's trees API lists them.

    GitHub builds the tarball with `git archive`, which honours the commit's own .gitattributes: export-ignore leaves
    a file out, and export-subst and eol rewrite one. A tarball that is not the exact tree is refused, never
    snapshotted, so reviewers never read bytes the commit does not hold or miss a file it does.
    """
    where = f"GitHub's tarball of {repository}@{commit[:12]}"
    fix = "set checkout_path for this repository to snapshot it from git objects"
    try:
        expected = _listed_blobs(tree)
        actual = _tarball_blobs(archive, "sha1" if len(commit) == 40 else "sha256")
    except (RuntimeContractError, tarfile.TarError, EOFError, OSError, json_writer.JsonWriteRefused) as exc:
        raise RuntimeContractError(f"{where} cannot be checked: {exc}; {fix}") from exc
    differing = sorted({path for path, _, _ in (expected - actual) + (actual - expected)})
    if differing:
        named = ", ".join(json_writer.dumps(path) for path in differing[:5])
        more = f" and {len(differing) - 5} more" if len(differing) > 5 else ""
        raise RuntimeContractError(
            f"{where} is not the commit's exact tree: {named}{more} differ. The repository's .gitattributes can leave "
            f"a file out of an archive or rewrite it (export-ignore, export-subst, eol); {fix}"
        )


def github_tarball_fetcher(repository: str, commit: str, target: Path, github: GitHubClient | None = None) -> None:
    """Download GitHub's tarball of the commit to `target`, checked against the commit's tree."""
    client = github or GitHubClient()
    try:
        client.download(["api", f"repos/{repository}/tarball/{commit}"], target)
        tree = client.json(["api", f"repos/{repository}/git/trees/{commit}?recursive=1"])
    except GitHubError as exc:
        raise RuntimeContractError(f"Cannot download {repository}@{commit}: {reason_line(str(exc))}") from exc
    verify_github_tarball(target, tree, repository=repository, commit=commit)


def materialize_source_snapshot_from_github(
    repository: str,
    commit: str,
    destination: Path,
    *,
    fetcher: Callable[[str, str, Path], None] = github_tarball_fetcher,
    changed_paths: Iterable[str] = (),
    exclude: Sequence[str] = (),
    refused: dict[str, str] | None = None,
    unreviewed_suffixes: Iterable[str] = (),
) -> dict[str, Any]:
    """Snapshot the exact commit from GitHub's tarball, for repositories without a configured checkout.

    The fetcher is responsible for the tarball being the exact commit; `github_tarball_fetcher` checks it against
    the commit's tree. A path one of the `exclude` globs matches is a `configured` exclusion, never written. Changed
    documents are extracted as `materialize_source_snapshot` extracts them, and `refused` is given the same reasons,
    and a changed file over the size limit is probed as it probes one, with the repository's `unreviewed_suffixes`.
    """
    repository = validate_repository_identity(repository)
    if not GIT_OBJECT_ID.fullmatch(commit):
        raise RuntimeContractError("Source snapshot commit is invalid")
    _prepare_destination(destination)
    try:
        with tempfile.TemporaryDirectory(
            prefix="code-review-source-", dir=private_folder.temporary_directory()
        ) as temporary:
            archive = Path(temporary) / "source.tar.gz"
            fetcher(repository, commit, archive)
            documents = _Documents(frozenset(changed_paths), path_room(destination))
            members = _tarball_members(
                archive,
                documents.changed,
                documents.room,
                configured_exclusion(exclude),
                documents,
                probes(unreviewed_suffixes),
            )
            with closing(members):
                snapshot = _populate_snapshot(
                    members,
                    destination,
                    repository=repository,
                    commit=commit,
                    extracted=documents.extracted,
                    held=documents.held,
                )
        if refused is not None:
            refused.update(documents.refused)
        return snapshot
    except BaseException:
        shutil.rmtree(destination, ignore_errors=True)
        raise


# A pull request's description is written by its author and runs to GitHub's 65,536 characters; prepare gives
# reviewers this many, room for any description the pull request template asks for, so one cannot fill their context.
PULL_REQUEST_BODY_CHARACTERS = 24_000
# The run's file of the description reviewers are given.
PULL_REQUEST_BODY_FILE = "pull-request-body.md"
# A lone surrogate, which a JSON string can spell but no UTF-8 file can hold.
LONE_SURROGATE = re.compile(r"[\ud800-\udfff]")


def given_body(body: str) -> str:
    """The part of a pull request's description reviewers are given: its first PULL_REQUEST_BODY_CHARACTERS, with each
    lone surrogate replaced by U+FFFD."""
    return LONE_SURROGATE.sub("�", body[:PULL_REQUEST_BODY_CHARACTERS])


# The issues GitHub links as closing a pull request, which their authors write: a specialist whose `inputs` name
# `closing-issues` is given the first this many, each body cut as a description is, in the run's file of them.
CLOSING_ISSUES_MAXIMUM = 10
CLOSING_ISSUES_FILE = "closing-issues.json"
# Characters of a body in each item of the file's `body_lines`. Claude Code's Read tool cuts a line past 2,000
# characters, and JSON may spell a character in six, so a piece this long stays one whole line of the indented file.
CLOSING_ISSUE_LINE_CHARACTERS = 300


def body_lines(body: str) -> list[str]:
    """A body as the file holds it: its lines, each split into pieces of at most CLOSING_ISSUE_LINE_CHARACTERS, so
    the body reads whole a line at a time and none of it lies past where a reader cuts a line."""
    pieces: list[str] = []
    for line in LINE_BREAK.split(body):
        pieces.extend(
            [
                line[start : start + CLOSING_ISSUE_LINE_CHARACTERS]
                for start in range(0, len(line), CLOSING_ISSUE_LINE_CHARACTERS)
            ]
            or [""]
        )
    return pieces


def given_closing_issues(
    issues: Sequence[dict[str, Any]], total: int, repository: str
) -> tuple[dict[str, Any], ClosingIssues]:
    """The closing issues' file and the request's account of it, from `issues`, each a `repository`, `number`,
    `state`, `title`, and `body`, of the `total` GitHub links.

    The file holds the first CLOSING_ISSUES_MAXIMUM issues, each title whole and each body cut as `given_body` cuts a
    description, with lone surrogates replaced. An issue of another repository keeps its repository, number, and
    state but none of its text, which that repository's authors wrote and its permissions guard. The account names
    each issue and how much of its body the file holds, so a prompt states it from the request, never from the file.
    """
    listed = list(issues[:CLOSING_ISSUES_MAXIMUM])
    entries: list[dict[str, Any]] = []
    account: list[ClosingIssue] = []
    for issue in listed:
        name = {"repository": issue["repository"], "number": issue["number"], "state": issue["state"]}
        same = issue["repository"].casefold() == repository.casefold()
        unreadable = bool(issue.get("unreadable"))
        body = issue["body"] if same and not unreadable else ""
        given = min(len(body), PULL_REQUEST_BODY_CHARACTERS)
        if not same:
            entries.append({**name, "text": "not given: the issue is in another repository"})
        elif unreadable:
            entries.append({**name, "text": "not given: GitHub did not let the viewer read it"})
        else:
            title = LONE_SURROGATE.sub("�", issue["title"])
            entries.append({**name, "title": title, "body_lines": body_lines(given_body(issue["body"]))})
        named: ClosingIssue = {
            "repository": issue["repository"],
            "number": issue["number"],
            "state": issue["state"],
            "same_repository": same,
            "body_characters": len(body),
            "body_given": given,
        }
        if unreadable:
            named["unreadable"] = True
        account.append(named)
    return (
        {"total": max(total, len(issues)), "issues": entries},
        {"total": max(total, len(issues)), "issues": account},
    )


# The head's checks, its check runs and what they leave out, which a review gives every specialist and the generic
# reviewer in the run's file of them.
# Their names, output, and annotations come from CI, which runs the author's code and prints its tests' names and
# messages, so the file is untrusted, and each text in it is bounded: a name and a title to CI_TEXT_CHARACTERS, a
# summary to CI_SUMMARY_CHARACTERS, a message to CI_MESSAGE_CHARACTERS, and each split into lines as an issue's body
# is. The first CI_FAILING_GIVEN failing checks are given their output and up to CI_ANNOTATIONS_GIVEN of their
# failure annotations, of the first CI_ANNOTATIONS_READ GitHub lists; every failing check is named.
CI_RESULTS_FILE = "ci-results.json"
CI_FAILING_GIVEN = 10
CI_ANNOTATIONS_READ = 50
CI_ANNOTATIONS_GIVEN = 20
CI_TEXT_CHARACTERS = 200
CI_SUMMARY_CHARACTERS = 2000
CI_MESSAGE_CHARACTERS = 500
# The characters of a failed read's reason the file and the record keep.
CI_REASON_CHARACTERS = 500
# The conclusions of a completed run that has not finished either: none at all, which GitHub gives no completed run
# but this reader does not take on trust, and `stale`, which GitHub sets on a run it left incomplete for 14 days.
UNFINISHED_CONCLUSIONS = (None, "stale")


def _unfinished(run: Mapping[str, Any]) -> bool:
    """Whether a check has not finished: still queued or running, or completed with no conclusion or stale."""
    return run["status"] != "completed" or run["conclusion"] in UNFINISHED_CONCLUSIONS


# A run's name in place of one whose first CI_TEXT_CHARACTERS are whitespace, which the reader accepts whole but
# which is blank once cut, as the record refuses.
CI_BLANK_NAME = "(blank name)"


def _ci_name(name: str) -> str:
    """A run's name as the file, the request, and the record give it: cut as every text CI wrote is, and
    CI_BLANK_NAME when what is left is blank."""
    cut, _ = _ci_text(name, CI_TEXT_CHARACTERS)
    return cut if cut.strip() else CI_BLANK_NAME


def _ci_text(text: str, limit: int) -> tuple[str, bool]:
    """A text CI wrote, cut to `limit` characters with lone surrogates replaced, and whether it was cut."""
    return LONE_SURROGATE.sub("�", text[:limit]), len(text) > limit


def _ci_state(
    failing: Sequence[CiRun], total: int, read: int, unfinished: bool, refused: str | None
) -> tuple[str, str | None]:
    """The state of a head's checks and, when some were left unread, the reason: a failing check makes it `failing`
    whatever else was read; with none, a listing GitHub `refused`, or checks past the page read, make it `unread`,
    never passing, a head with no checks is `none`, one with a check not finished or cancelled is `pending`, and the
    rest `passing`."""
    if failing:
        return "failing", None
    if refused is not None:
        return "unread", refused
    if total == 0:
        return "none", None
    if total > read:
        return "unread", (
            f"GitHub lists {total} checks at the head and the review read the first {read}, none failing; "
            "the rest were not read"
        )
    return ("pending" if unfinished else "passing"), None


def _ci_refusal(read: Mapping[str, Any]) -> str | None:
    """Why a listing of the head's checks could not be read, the check runs' first, on one bounded line; None when
    each was."""
    for key, listed in (("error", "check runs"), ("others_error", "commit statuses and workflows")):
        if key in read:
            why, _ = _ci_text(flat_text(read[key]), CI_REASON_CHARACTERS)
            return f"the {listed} could not be read: {why}"
    return None


def _ci_outcome(run: Mapping[str, Any]) -> str:
    """What a check came to: `failing`, `unfinished`, `cancelled`, or `passed`."""
    if run["conclusion"] in FAILING_CONCLUSIONS:
        return "failing"
    if _unfinished(run):
        return "unfinished"
    return "cancelled" if run["conclusion"] == "cancelled" else "passed"


def _beside_runs(runs: Sequence[Mapping[str, Any]], others: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The checks without a check run that no run already states. Some services report one check both as a run and as
    a commit status of the same name: a status that came to what its run did is that run, and one that did not is
    kept, so neither hides the other."""
    stated = {(run["name"], _ci_outcome(run)) for run in runs}
    return [other for other in others if other["kind"] != "status" or (other["name"], _ci_outcome(other)) not in stated]


def given_ci_results(read: Mapping[str, Any]) -> tuple[dict[str, Any], CiResults]:
    """The CI results' file and the request's account of it, from what a review read of the head's checks: `runs`, as
    `GitHubClient.list_check_runs` gives them, of the `total` GitHub counts, with the `annotations` read of each
    failing run by its ID, and optionally `annotation_errors`, why a run's annotations could not be read, by its ID;
    or `error`, why that listing failed. Optionally `others`, as `GitHubClient.list_checks_without_runs` gives them,
    with the `others_unread` it counts, or `others_error`, why that listing failed. A listing that failed counts as
    one check not read, and makes a head with nothing failing `unread`, never passing.

    The account names each failing check, as K1, K2, and so on, the runs first, each in GitHub's order, by which
    reviewers account for it, and the checks not finished and cancelled, so a prompt states them from the request,
    never from the file."""
    listed = list(read.get("runs", []))
    runs = [*listed, *_beside_runs(listed, read.get("others", []))]
    unread = read.get("others_unread", 0) + sum(key in read for key in ("error", "others_error"))
    total = max(read.get("total", 0), len(listed)) + len(runs) - len(listed) + unread
    failing_runs = [run for run in runs if run["conclusion"] in FAILING_CONCLUSIONS]
    failing: list[CiRun] = [
        {
            "id": f"K{index}",
            "name": _ci_name(run["name"]),
            "conclusion": run["conclusion"],
            "url": run["url"],
        }
        for index, run in enumerate(failing_runs, start=1)
    ]
    pending = [_ci_name(run["name"]) for run in runs if _unfinished(run)]
    cancelled = [_ci_name(run["name"]) for run in runs if run["conclusion"] == "cancelled"]
    state, reason = _ci_state(failing, total, len(runs), bool(pending or cancelled), _ci_refusal(read))
    account: CiResults = {
        "state": state,
        "total": total,
        "read": len(runs),
        "failing": failing,
        "pending": pending,
        "cancelled": cancelled,
    }
    if reason is not None:
        account["reason"] = reason
    errors = read.get("annotation_errors", {})
    entries = [
        {
            **named,
            **_ci_output(
                run,
                read.get("annotations", {}).get(str(run["id"]), []),
                index < CI_FAILING_GIVEN,
                errors.get(str(run["id"])),
            ),
        }
        for index, (named, run) in enumerate(zip(failing, failing_runs, strict=True))
    ]
    return {**account, "failing": entries}, account


def _ci_output(
    run: Mapping[str, Any], annotations: Sequence[Mapping[str, Any]], given: bool, unread: str | None = None
) -> dict[str, Any]:
    """A failing check's output as the file gives it: its title, its summary's lines, and its failure annotations,
    each bounded and saying whether it was cut, with how many failure annotations it had of those read; or, past the
    runs given their output, why none is. When its annotations could not be read, `unread` says why, in their place."""
    if not given:
        return {"output": f"not given: the file gives the output of the first {CI_FAILING_GIVEN} failing checks"}
    title, title_cut = _ci_text(run["title"], CI_TEXT_CHARACTERS)
    summary, summary_cut = _ci_text(run["summary"], CI_SUMMARY_CHARACTERS)
    failures = [annotation for annotation in annotations if annotation["level"] == "failure"]
    given_annotations = []
    for annotation in failures[:CI_ANNOTATIONS_GIVEN]:
        message, message_cut = _ci_text(annotation["message"], CI_MESSAGE_CHARACTERS)
        given_annotations.append(
            {
                "path": _ci_text(annotation["path"], CI_TEXT_CHARACTERS)[0],
                "line": annotation["line"],
                "title": _ci_text(annotation["title"], CI_TEXT_CHARACTERS)[0],
                "message_lines": body_lines(message),
                "message_cut": message_cut,
            }
        )
    output = {
        "title": title,
        "title_cut": title_cut,
        "summary_lines": body_lines(summary),
        "summary_cut": summary_cut,
        "annotations": given_annotations,
        "annotations_total": max(run["annotations"], len(annotations)),
        "annotations_read": len(annotations),
        "failures_total": len(failures),
    }
    if unread is not None:
        output["annotations_unread"] = f"annotations not read: {_ci_text(flat_text(unread), CI_REASON_CHARACTERS)[0]}"
    return output


class RequestCiResults(CiResults):
    """The CI results as an adapter request names them: the run's file of them, then the account
    `given_ci_results` gives of it."""

    file: str


class RequestClosingIssues(ClosingIssues):
    """The closing issues as an adapter request names them: the run's file of them, then the account
    `given_closing_issues` gives of it."""

    file: str


class RequestPullRequest(TypedDict):
    """The pull request as an adapter request names it: the description's file and length only when one is given, and
    the closing issues' file with the account `given_closing_issues` gives of it only for a reviewer given them."""

    title: str
    url: str
    base_ref: str
    base_sha: str
    head_sha: str
    head_ref: NotRequired[str]
    body_file: NotRequired[str]
    body_characters: NotRequired[int]
    body_given: NotRequired[int]
    closing_issues: NotRequired[RequestClosingIssues]
    ci: NotRequired[RequestCiResults]


class RequestSnapshot(TypedDict):
    root: str
    manifest_path: str
    source_commit: str


class RequestCoverage(TypedDict):
    """The changed files reviewers are not given whole, as `review_coverage` gives them."""

    unavailable_sources: list[str]
    # Each unavailable source's reason, a key of COVERAGE_GAPS, when there is any.
    unavailable_reasons: NotRequired[dict[str, CoverageGapReason]]
    unreviewed_files: dict[str, str]
    # Each unreviewed file's facts, as `review_binaries.gather` gives them, which prepare adds when there is any.
    binary_facts: NotRequired[dict[str, BinaryFacts | None]]


class AdapterRequest(TypedDict):
    """What `build_adapter_request` returns and `write_adapter_request` writes."""

    protocol_version: int
    mode: str
    repository: str
    pull_number: int
    pull_request: RequestPullRequest
    diff_path: str
    source_snapshot: RequestSnapshot
    prior_findings: list[CarriedFinding]
    github_comments: list[Comment]
    coverage: RequestCoverage
    shared_path_leads: NotRequired[SharedPathLeads]


def build_adapter_request(
    *,
    mode: str,
    repository: str,
    pull_number: int,
    base_ref: str,
    base_sha: str,
    head_sha: str,
    title: str,
    url: str,
    diff_path: Path,
    source_snapshot_root: Path,
    prior_findings: list[CarriedFinding] | None = None,
    github_comments: list[Comment] | None = None,
    head_ref: str | None = None,
    snapshot: dict[str, Any] | None = None,
    body: tuple[Path, int] | None = None,
    closing_issues: tuple[Path, ClosingIssues] | None = None,
    unreviewed_suffixes: Iterable[str] = (),
) -> AdapterRequest:
    """`snapshot` is for a caller that materialized the snapshot itself, moments earlier: the manifest its
    materialization verified, which is only checked to name this request's repository and head. Without it the
    snapshot is verified here, contents included. `body` names the file holding the description reviewers are given
    and the description's full length. `closing_issues`, for a reviewer that gives some specialist the issues the pull
    request closes, names the file of them and its account, as `given_closing_issues` writes them.
    `unreviewed_suffixes` are the repository's own suffixes of binary file types the review does not read (see
    `review_coverage`)."""
    READ.one_of(mode, "request.mode", ("initial", "re-review"))
    repository = validate_repository_identity(repository)
    READ.integer(pull_number, "request.pull_number", minimum=1)
    for value, name in ((base_sha, "base_sha"), (head_sha, "head_sha")):
        READ.hex_digest(value, f"request.pull_request.{name}", 40, 64)
    given = ((diff_path, "diff_path"), (body[0] if body else None, "body"))
    for path, name in (*given, (closing_issues[0] if closing_issues else None, "closing_issues")):
        if path is None:
            continue
        refused = f"{name} must name an existing absolute file"
        if not path.is_absolute():
            raise RuntimeContractError(refused)
        file_presence.require(path, RuntimeContractError, refused, f"{name} {path}")
    if body is not None:
        READ.integer(body[1], "request.pull_request.body_characters", minimum=0)
    if snapshot is None:
        snapshot = verify_source_snapshot(
            source_snapshot_root, expected_repository=repository, expected_commit=head_sha, contents=True
        )
    else:
        require_snapshot_source(snapshot, repository, head_sha)
    pull_request: RequestPullRequest = {
        "title": title,
        "url": url,
        "base_ref": base_ref,
        "base_sha": base_sha,
        "head_sha": head_sha,
    }
    if head_ref:
        pull_request["head_ref"] = head_ref
    if body is not None:
        pull_request["body_file"] = str(body[0])
        pull_request["body_characters"] = body[1]
        pull_request["body_given"] = min(body[1], PULL_REQUEST_BODY_CHARACTERS)
    if closing_issues is not None:
        pull_request["closing_issues"] = {"file": str(closing_issues[0]), **closing_issues[1]}
    return {
        "protocol_version": ADAPTER_PROTOCOL_VERSION,
        "mode": mode,
        "repository": repository,
        "pull_number": pull_number,
        "pull_request": pull_request,
        "diff_path": str(diff_path),
        "source_snapshot": {
            "root": str(source_snapshot_root),
            "manifest_path": str(source_snapshot_root / SOURCE_SNAPSHOT_MANIFEST),
            "source_commit": head_sha,
        },
        "prior_findings": prior_findings or [],
        "github_comments": github_comments or [],
        "coverage": review_coverage(diff_path, snapshot, unreviewed_suffixes),
    }


# The file-name suffixes of the binary file types the review knows it does not read: archives, installers and
# packages, images, fonts, compiled binaries and symbol files, and media. A changed file the snapshot finds binary
# whose name ends in one, ignoring case, is an unreviewed file rather than a coverage gap; a repository's
# unreviewed_suffixes adds its own. The contract document lists them, and a test holds the two to each other.
UNREVIEWED_SUFFIXES = frozenset(
    " ".join(
        (
            ".7z .bz2 .cab .gz .jar .rar .tar .tgz .xz .zip .zst",  # archives
            ".apk .appx .deb .dmg .msi .msix .msp .nupkg .pkg .rpm .snupkg .vsix .whl",  # installers and packages
            ".bmp .gif .icns .ico .jpeg .jpg .png .psd .tif .tiff .webp",  # images
            ".eot .otf .ttf .woff .woff2",  # fonts
            ".a .class .dll .dylib .exe .lib .o .obj .pdb .pyc .pyd .so .wasm",  # compiled binaries and symbol files
            ".aac .avi .flac .m4a .mkv .mov .mp3 .mp4 .ogg .wav .webm",  # media
        )
    ).split()
)


def unreviewed_suffix(path: str, suffixes: Iterable[str]) -> str | None:
    """The longest of `suffixes` the path's file name ends in, ignoring case, with a name before it, or None."""
    name = path.rpartition("/")[2].lower()
    matched = [suffix for suffix in suffixes if len(name) > len(suffix) and name.endswith(suffix)]
    return max(matched, key=len, default=None)


def probes(suffixes: Iterable[str] = ()) -> Exclusion:
    """Whether the snapshot reads the first BINARY_PROBE_BYTES of a changed file it leaves out as over the size limit,
    so a binary of a type the review does not read is found binary and named as unreviewed rather than left a gap.

    Only a name ending in one of UNREVIEWED_SUFFIXES or `suffixes` (the repository's own) is probed, and never a
    document the snapshot extracts, whose oversized bytes no extractor reads. Every other oversized file is never read.
    """
    known = UNREVIEWED_SUFFIXES | set(suffixes)
    return lambda relative: document_format(relative) is None and unreviewed_suffix(relative, known) is not None


def review_coverage(diff_path: Path, snapshot: dict[str, Any], suffixes: Iterable[str] = ()) -> RequestCoverage:
    """The changed files reviewers are not given whole: `unavailable_sources`, whose source the snapshot could not
    provide, with each one's reason in `unavailable_reasons` when there is any, and `unreviewed_files`, each binary
    file of a type the review does not read, by its path, with the suffix it matched.

    A changed file is a coverage gap when the snapshot leaves it out as too large, for an unsafe name, as a document
    whose text could not be extracted, by the repository's snapshot_exclude, which the pull request's author cannot
    hide a change behind, or as binary. A binary one whose name ends in one of UNREVIEWED_SUFFIXES or `suffixes`
    (the repository's own) is unreviewed instead: the suffix decides only once the snapshot has found the file binary,
    so a text file is never unreviewed. Agent-instruction, symbolic-link, and non-regular exclusions are deliberate
    and reviewed from the diff alone.
    """
    from review_specialists import SpecialistError, parse_unified_diff

    try:
        changed = parse_unified_diff(read_diff(diff_path))
    except SpecialistError as exc:
        raise RuntimeContractError(f"Cannot read changed paths from the diff: {exc}") from exc
    reasons: dict[str, set[str]] = {}
    for path, reason in snapshot["excluded_paths"].items():
        reasons.setdefault(_undecodable_form(path), set()).add(reason)
    known = UNREVIEWED_SUFFIXES | set(suffixes)
    unavailable: dict[str, CoverageGapReason] = {}
    unreviewed: dict[str, str] = {}
    for path in sorted(changed):
        # Every reason any spelling of the name has, so a name merged with a gap's never hides it.
        found = reasons.get(_undecodable_form(path), set())
        gaps = [reason for reason in COVERAGE_GAPS if reason in found]
        suffix = unreviewed_suffix(path, known) if gaps == ["binary"] else None
        if suffix is not None:
            unreviewed[path] = suffix
        elif gaps:
            unavailable[path] = gaps[0]
    coverage: RequestCoverage = {"unavailable_sources": list(unavailable), "unreviewed_files": unreviewed}
    if unavailable:
        coverage["unavailable_reasons"] = unavailable
    return coverage


REPLACEMENT_RUN = re.compile(f"{chr(0xFFFD)}+")


def _undecodable_form(path: str) -> str:
    """The path with each run of U+FFFD as one, so the forms of one undecodable name match: the snapshot and the
    GitHub client replace each byte that is not UTF-8, and the diff parser an octal-quoted name's whole invalid
    sequence. Two names this merges can only make a review INCOMPLETE that would not be, never hide a gap."""
    return REPLACEMENT_RUN.sub(chr(0xFFFD), path)


def write_adapter_request(path: Path, request: AdapterRequest) -> None:
    try:
        atomic_write_json(path, request)
    except PersistenceError as exc:
        raise RuntimeContractError(str(exc)) from exc
