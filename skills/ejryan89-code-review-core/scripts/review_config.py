"""Versioned code-review configuration and repository-scope resolution.

Exit status:
  0  VALID <path> or WROTE <path>
  1  a last line FAILED <reason>
  2  a usage error
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import fnmatch
import ntpath
import os
import posixpath
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import file_presence
import json_reader
import json_writer
from atomic_file import refuse_unwritable, replaced_file
from device_names import is_reserved_device_name
from executable_locator import RelativeEnvironmentPath, absolute_home
from flat_text import LINE_UNSAFE, flat_text, prints_as_is, reason_line, single_line
from git_client import GitClient, GitError, Runner, output_line, subprocess_runner
from github_logins import LOGIN, is_login
from github_remote import REPOSITORY_CHARACTERS
from path_containment import refused_in, resolved_path, within
from path_keys import path_key
from review_io import CONTENT_ERRORS, PersistenceError, ResourceLock, atomic_write_json, locks_folder, read_json
from review_vocabularies import RUNTIMES, SEVERITIES, Severity
from skill_roots import skills_directory_holding
from typed_fields import FieldError, FieldReader, describe

SCHEMA_VERSION = 1
# A GitHub repository identity, `owner/name`, the one rule every reader of one here builds on. The owner is a user's
# or an organization's login, read by github_logins' rule, or LOCAL_OWNER. The name is at most 100 of the characters
# GitHub allows, letters, digits, `_`, `.`, and `-`. It may start with any of them, as an organization's `.github`
# starts with a dot, but is never made only of dots: GitHub refuses `.` and `..`, which would name the archive's
# folder or the one above it, and a longer run of dots is refused too, since Windows trims a name's trailing dots and
# an archive path built from one would not be the folder it names. repository_folders refuses the other names a
# folder cannot hold as written where an identity becomes folders.
# references/review-adapter.schema.json spells the same rule for an adapter's author, and the format-contract
# suite's repository probes hold the two in agreement. The characters are ejryan89-skill-core's
# github_remote.REPOSITORY_CHARACTERS, the one spelling every reader of an `owner/name` builds on.
# The owner of a review of something not on GitHub, as review-document's fixture of a local file is: no login holds a
# dot, so an identity it owns, and the pull request URL a record of it carries, names nobody's repository.
LOCAL_OWNER = "review-document.local"
# The repository and pull request audit-skill names in its findings file: an audit measures a commit, not a pull
# request, and the reviewer result format needs one, so it names this pair under LOCAL_OWNER, which no pull request
# has. review_post.py takes a file naming exactly this pair as one for the pull request its arguments name.
SKILL_AUDIT_REPOSITORY = f"{LOCAL_OWNER}/skill-audit"
SKILL_AUDIT_PULL_NUMBER = 1
REPOSITORY_OWNER = rf"(?:{LOGIN}|{re.escape(LOCAL_OWNER)})"
REPOSITORY_NAME = rf"(?!\.+(?![{REPOSITORY_CHARACTERS}]))[{REPOSITORY_CHARACTERS}]{{1,100}}"
REPOSITORY = rf"{REPOSITORY_OWNER}/{REPOSITORY_NAME}"
REPOSITORY_PATTERN = re.compile(REPOSITORY)
# A pull request's number: at most ten digits, as GitHub's 32-bit numbers have, so int() never meets the digit
# limit, and every key a status override is accepted with names a pull request update-pr-dashboard can read.
PULL_NUMBER = r"[1-9][0-9]{0,9}"
# A key of dashboard.status_overrides, as the configuration loads it. Looser than REPOSITORY, so every key an earlier
# release wrote still loads: a configuration every code-review skill reads is never refused for an override only
# update-pr-dashboard reads. That skill lists and clears a key by this rule, so every key that loads can be removed,
# matches a pull request only by a key whose repository is an identity, and sets only such a key.
STATUS_OVERRIDE_KEY_PATTERN = re.compile(rf"[{REPOSITORY_CHARACTERS}]+/[{REPOSITORY_CHARACTERS}]+#{PULL_NUMBER}")
RUNTIME_HOSTS = {"auto", *RUNTIMES}
# Pi (https://github.com/earendil-works/pi) reads the runtime adapters under ~/.agents/skills too, but code review does
# not run there yet: a Pi session cannot start the subagents a review's roles need, nor ask before a command runs, and a
# review records the runtime that runs it. `--host pi` is refused as support in progress until that support lands, and
# a session Pi started, which these variables mark in every process it starts (its environment-variables page), is
# refused whatever runtime it names. AI_AGENT is a name several runtimes set, so only Pi's value counts there.
PI_HOST = "pi"
PI_SUPPORT_URL = "https://github.com/EJRyan89/coding-agent-skills/issues/4072"
PI_MARKERS = ("AI_AGENT", "PI_CODING_AGENT")
TOP_LEVEL_KEYS = {
    "schema_version",
    "default_repository_set",
    "repository_sets",
    "repositories",
    "archive_root",
    "local_mirror_root",
    "summary_root",
    "dashboard_file",
    "github_login",
    "runtime",
    "verdict_policy",
    "dashboard",
    "operation_repository_sets",
    "reviewer_effort",
    "reviewer_model",
    "re_review_scope",
    "model_names",
    "unread_source_lines",
    "language_guidance_root",
}
# A model identifier reviewers report (up to the 200 characters a record allows) and the shorter name reports show.
MODEL_IDENTIFIER_MAXIMUM_LENGTH = 200
MODEL_NAME_MAXIMUM_LENGTH = 100
# Reasoning effort for the reviewers a session starts and the Copilot CLI host; null keeps the session's effort. The
# order ranks them, lowest first, so a specialist's size effort raises a reviewer's effort and never lowers it.
REVIEWER_EFFORT_ORDER = ("low", "medium", "high", "xhigh", "max")
REVIEWER_EFFORTS = set(REVIEWER_EFFORT_ORDER)
# The model aliases every way of starting a Claude subagent accepts (the Agent tool takes no other value; on Bedrock
# a bare model name can be silently ignored). The configuration's `reviewer_model` and a specialist's `model` also
# take `inherit` for the session's model.
MODEL_ALIASES = frozenset({"sonnet", "opus", "haiku", "fable"})
REVIEWER_MODELS = MODEL_ALIASES | {"inherit"}
# When an `auto` re-review reviews the whole pull request instead of only what changed since the last review:
# at least this share of its changed lines changed again, or at least this many lines did.
RE_REVIEW_SCOPE_DEFAULTS = {"full_share": 0.5, "full_lines": 1000}
# A report notes each reviewer that read no file of the source snapshot, whatever it searched, on a change of any size,
# and calls a pull request that changes at most this many lines a small change in that note.
UNREAD_SOURCE_LINES_DEFAULT = 200
OPERATIONS = {"review-prs", "update-pr-dashboard", "review-insights"}
# An operation a skill rename retired, with the name it has now: a configuration still naming it is refused with both
# names, as any unknown operation is refused, so the user renames the key rather than losing its set silently.
RENAMED_OPERATIONS = {"update-pr-tracker": "update-pr-dashboard"}
# The namespaces a reviewer's trusted_ref may name a ref in: a branch, a tag, or a remote-tracking branch. A pull
# request's own refs, refs/pull/, lie outside them, and so does every other spelling git would resolve, such as a
# short name, which git may find under refs/pull/.
TRUSTED_REF_NAMESPACES = ("refs/heads/", "refs/tags/", "refs/remotes/")
# What git reads in a name as revision syntax, reaching a commit other than the ref's own (`~1`, `^`, `:path`, `@{0}`),
# or never allows in a ref name at all (`..`, a wildcard, a backslash, whitespace, a control character).
REVISION_SYNTAX = re.compile(r"[~^:?*\[\\\s\x00-\x1f\x7f]|@\{|\.\.")
REPOSITORY_KEYS = {
    "reviewer",
    "checkout_path",
    "snapshot_exclude",
    "unreviewed_suffixes",
    "binary_reference_globs",
    "batch_size",
}
# A repository's snapshot_exclude: glob patterns over snapshot-relative paths, matched as review_runtime's
# configured_exclusion matches them.
MAX_SNAPSHOT_EXCLUDE_PATTERNS = 100
MAX_SNAPSHOT_EXCLUDE_PATTERN_LENGTH = 200
# A repository's unreviewed_suffixes: the file-name suffixes of binary file types the review does not read, beside
# the ones review_runtime's UNREVIEWED_SUFFIXES ships. Each is lowercase, a dot and then one or more dot-separated
# parts, such as `.nupkg` or `.tar.lz`, and a file name ending in it, ignoring case, matches it.
MAX_UNREVIEWED_SUFFIXES = 100
MAX_UNREVIEWED_SUFFIX_LENGTH = 32
UNREVIEWED_SUFFIX = re.compile(r"(?:\.[a-z0-9][a-z0-9_+-]*)+")
# A repository's binary_reference_globs: glob patterns over a file's name, matched ignoring case, naming the build and
# installer files an unreviewed binary's references are looked for in, beside the ones review_binaries'
# BINARY_REFERENCE_GLOBS ships.
MAX_BINARY_REFERENCE_GLOBS = 50
MAX_BINARY_REFERENCE_GLOB_LENGTH = 100
REVIEWER_KEYS = {
    "id",
    "protocol_version",
    "trusted_ref",
    "scope",
    "manifest_path",
    "skill",
    "manifest",
    "reviewer_root",
}
DASHBOARD_KEYS = {"start_marker", "end_marker", "status_overrides", "author_names", "ignored_repositories"}
# The lines that open and close the dashboard's owned section when the configuration names none. They live here,
# beside the validation that supplies them, and update-pr-dashboard renders and splices with these names, so the
# default a configuration loads with and the one the dashboard falls back to cannot drift.
DASHBOARD_START_MARKER = "<!-- code-review-pr-tracker:start -->"
DASHBOARD_END_MARKER = "<!-- code-review-pr-tracker:end -->"
# The repositories update-pr-dashboard's `collect` never names as untracked: each entry an `owner/repo` identity, or a
# pattern of one whose owner and name are each matched on their own, ignoring case, where `*` stands for any run of
# characters and `?` for any one.
# Built from REPOSITORY_CHARACTERS, so every identity REPOSITORY_PATTERN accepts is an entry that mutes it. It keeps
# the entries made only of dots an earlier release took, so a configuration that loaded still loads: an entry is only
# matched against an identity, never made into a path, and no identity it could match is made only of dots.
IGNORED_REPOSITORY_PATTERN = re.compile(rf"[*?{REPOSITORY_CHARACTERS}]{{1,100}}/[*?{REPOSITORY_CHARACTERS}]{{1,100}}")
MAX_IGNORED_REPOSITORIES = 1000
# The sections the pull-request tracker computes. update-pr-dashboard renders these names, and they live here, beside
# the validation that refuses a status override naming one, so the names refused and the names rendered cannot drift:
# an override named like a computed section rendered that section twice and dropped the rows placed in it.
DASHBOARD_SECTION_TO_REVIEW = "To Review"
DASHBOARD_SECTION_AWAITING = "Awaiting Response"
DASHBOARD_SECTION_MINE = "My PRs"
DASHBOARD_SECTION_DRAFTS = "Drafts"
DASHBOARD_SECTIONS = (
    DASHBOARD_SECTION_TO_REVIEW,
    DASHBOARD_SECTION_AWAITING,
    DASHBOARD_SECTION_MINE,
    DASHBOARD_SECTION_DRAFTS,
)
# The AI review states the tracker computes for each row, independently of its section: no review, a review of the
# current head, a review of an earlier head that has changed since, and a review of the current head that could not
# read every changed file in full. update-pr-dashboard returns only these, so a state it computes is refused as an
# override without a second list to keep in step.
DASHBOARD_AI_REVIEW_MISSING = "missing"
DASHBOARD_AI_REVIEW_CURRENT = "current"
DASHBOARD_AI_REVIEW_STALE = "stale"
DASHBOARD_AI_REVIEW_INCOMPLETE = "incomplete"
DASHBOARD_AI_REVIEW_STATES = (
    DASHBOARD_AI_REVIEW_MISSING,
    DASHBOARD_AI_REVIEW_CURRENT,
    DASHBOARD_AI_REVIEW_STALE,
    DASHBOARD_AI_REVIEW_INCOMPLETE,
)


def higher_effort(base: str, raised: str) -> str:
    """The higher of two efforts REVIEWER_EFFORT_ORDER ranks: `raised`, unless `base` ranks above it."""
    return max(base, raised, key=REVIEWER_EFFORT_ORDER.index)


def dashboard_status_heading(status: str) -> str:
    """The tracker's section heading for a status override: its words one space apart, each word's first letter
    capitalized and the rest as written."""
    return " ".join(word[:1].upper() + word[1:] for word in status.split())


def dashboard_status_key(status: str) -> str:
    """A status override's identity: its heading, `dashboard_status_heading`, ignoring case. Built from the heading,
    so two statuses are one exactly when their headings are the same ignoring case, even where capitalizing a word's
    first letter makes two letters one, as it makes the dotless i (U+0131) and i both I."""
    return dashboard_status_heading(status).casefold()


# The values a status override may not take, compared by `dashboard_status_key`: each computed section, the AI review
# states the tracker shows beside them, and the earlier name of the authored section.
COMPUTED_DASHBOARD_STATES = frozenset(
    {dashboard_status_key(section) for section in DASHBOARD_SECTIONS}
    | {"my pull requests"}
    | set(DASHBOARD_AI_REVIEW_STATES)
)


# What a refusal of the configuration's lock tells its user to keep on a local disk.
CONFIG_LOCK_PLACE = "the code-review configuration"


class ConfigurationError(ValueError):
    """Raised when configuration is invalid or unsafe."""


class ConfigurationFieldError(FieldError, ConfigurationError):
    """A configuration field of the wrong kind."""


READ = FieldReader(ConfigurationFieldError)


def pi_markers(environ: Mapping[str, str]) -> list[str]:
    """The variables in `environ` that mark a process Pi started: AI_AGENT naming Pi, in any case and spacing, and
    PI_CODING_AGENT set to any value, since Pi sets it to `true` and any other value fails closed."""
    agent, coding_agent = PI_MARKERS
    found = []
    if environ.get(agent, "").strip().casefold() == PI_HOST:
        found.append(agent)
    if environ.get(coding_agent, ""):
        found.append(coding_agent)
    return found


def refuse_pi(environ: Mapping[str, str], host: str | None) -> None:
    """Refuse code review in a Pi session, or for `--host pi`, before any work: the host as support still in progress,
    and a session Pi started as one that would record its review under another runtime's name."""
    if host == PI_HOST:
        raise ConfigurationError(
            f"code review does not run in Pi yet; Pi support is in progress ({PI_SUPPORT_URL}); run this review from "
            "Claude Code, Codex, or Copilot CLI and name that runtime with --host"
        )
    markers = pi_markers(environ)
    if markers:
        raise ConfigurationError(
            f"this session runs in Pi, which sets {' and '.join(markers)}, and a review records the runtime that runs "
            "it, so code review refuses to run here; run it from Claude Code, Codex, or Copilot CLI started outside Pi"
        )


# The default configuration file's name; update-pr-dashboard names its tracker record after the configuration file.
DEFAULT_CONFIG_NAME = "config.json"

PLATFORM_ALLOWED = {
    "sys.platform": "chooses the form a configured path must have, a drive-letter path on Windows and a POSIX path "
    "elsewhere, as the documented configuration says",
    "ntpath": "normalizes and splits a drive-letter path by Windows' rules, so a test of that form runs on every "
    "platform",
}
# Why finding the home folder here is no write a skill makes there, so a skill that runs with this module is not held to
# need write-outside-workspace for it.
HOME_READS_ALLOWED = {
    "default_config_path": "where the configuration is read; the user runs the `write` command that replaces it, which "
    "no skill does, and update-pr-dashboard's dashboard_pipeline states the change it makes itself"
}


def default_config_path() -> Path:
    override = os.environ.get("CODE_REVIEW_CONFIG")
    if override:
        return Path(override)
    return absolute_home() / ".coding-agent-skills" / "code-review" / DEFAULT_CONFIG_NAME


def validate_repository_identity(value: object, field: str = "repository") -> str:
    identity = READ.string(value, field)
    if not REPOSITORY_PATTERN.fullmatch(identity):
        raise ConfigurationError(f"Invalid repository identity: {value!r}")
    return identity.lower()


def validate_absolute_path(value: Any, field: str, *, nullable: bool = False) -> str | None:
    """An absolute path of this platform's form, normalized: a drive-letter path on Windows, and elsewhere a POSIX path
    from one leading slash, never a filesystem root. A path `prints_as_is` refuses is refused too, since a run prints
    the files it writes below it, such as a review's record, and an agent passes the printed path back to a later
    step, which would then name another file."""
    reader_path = f"config.{field}"
    path = READ.optional(READ.string, value, reader_path) if nullable else READ.string(value, reader_path)
    if path is None:
        return None
    # No file system names a path holding NUL; refused here, every later open or stat of it would raise ValueError.
    if "\x00" in path:
        raise ConfigurationError(f"{field} must not hold a NUL character")
    normalized = _posix_absolute_path(path, field) if sys.platform != "win32" else _windows_absolute_path(path, field)
    if not prints_as_is(normalized):
        raise ConfigurationError(
            f"{field} {normalized!r} holds a character a line shows only as a space or an escape, or ends in "
            "whitespace a line drops, so a path printed below it would name another file"
        )
    return normalized


def _windows_absolute_path(path: str, field: str) -> str:
    normalized = ntpath.normpath(path)
    drive, tail = ntpath.splitdrive(normalized)
    if not drive or not tail.startswith(("\\", "/")) or drive.startswith("\\"):
        raise ConfigurationError(f"{field} must be an absolute drive-letter path")
    if normalized in {f"{drive}\\", f"{drive}/"}:
        raise ConfigurationError(f"{field} must not be a filesystem root")
    return normalized


def read_source_root(reader: FieldReader, value: object, path: str) -> str:
    """The checkout a repository reviewer is read from, as configuration accepts its `reviewer_root` and every run and
    record names it as `source_root`: one trimmed line, so a root validation accepts is one each reader reads back."""
    return reader.string(value, path, single_line=True, trimmed=True)


def _posix_absolute_path(path: str, field: str) -> str:
    # POSIX leaves a path that starts with two slashes to the system, so one slash it is.
    normalized = posixpath.normpath(path)
    if not normalized.startswith("/") or normalized.startswith("//"):
        raise ConfigurationError(f"{field} must be an absolute path")
    if normalized == "/":
        raise ConfigurationError(f"{field} must not be a filesystem root")
    return normalized


def safe_repository_path(value: str) -> bool:
    """A non-empty repository-relative POSIX path that stays inside the repository."""
    return (
        bool(value)
        and "\\" not in value
        and not value.startswith("/")
        and not re.match(r"^[A-Za-z]:", value)
        and ".." not in value.split("/")
    )


def reviewable_path(value: str) -> str | None:
    """The path as reviewers see it, or None when no prompt, work file, or link may carry it: empty, absolute,
    with a backslash, an empty, `.`, or `..` segment, or a character `LINE_UNSAFE` matches."""
    if not safe_repository_path(value) or LINE_UNSAFE.search(value):
        return None
    if any(part in {"", ".", ".."} for part in value.split("/")):
        return None
    return value


def repository_folders(repository: str, under: Path | None = None) -> tuple[str, str]:
    """A repository identity's owner and name, each the name of a folder, as the review archive and a reviewer's
    manifest folder are built from them. A part no folder holds as written is refused, on every platform, so a folder
    is a repository's alone wherever the archive is read: Windows trims a name's trailing dots, so `a.` and `a..` would
    share `a`'s folder (the identity rule refuses a space, which it trims too), and opens a reserved device name, such
    as `con` or `nul.js`, as a device rather than a folder. The refusal names the folder under `under`, when given,
    that is neither read nor written, where an earlier release may have kept the repository's files."""
    identity = validate_repository_identity(repository)
    owner, name = identity.split("/", 1)
    for part in (owner, name):
        if part.endswith(".") or is_reserved_device_name(part):
            folder = "" if under is None else f"; {under / owner / name} is neither read nor written"
            raise ConfigurationError(
                f"Repository {identity} cannot have a folder of its own: Windows "
                + ("trims the trailing dots of " if part.endswith(".") else "opens as a device ")
                + f"{part!r}, so it is refused on every platform{folder}"
            )
    return owner, name


def default_manifest_path(config_path: Path, repository: str) -> Path:
    """Where `"manifest": true` looks: reviewers/<owner>/<repo>/manifest.json beside the configuration file."""
    owner, name = repository_folders(repository, config_path.parent / "reviewers")
    return config_path.parent / "reviewers" / owner / name / "manifest.json"


def validate_config(value: Any) -> dict[str, Any]:
    config = READ.json_object(value, "config", optional=TOP_LEVEL_KEYS)
    _validate_schema_version(config.get("schema_version"))
    normalized_sets = _validate_repository_sets(config.get("repository_sets"))
    _validate_default_set(config.get("default_repository_set"), normalized_sets)
    normalized_repositories = _validate_repositories(config.get("repositories", {}))
    _check_configured_repositories(normalized_sets, normalized_repositories)
    runtime = READ.one_of(config.get("runtime", "auto"), "config.runtime", RUNTIME_HOSTS)
    effort = READ.optional(READ.one_of, config.get("reviewer_effort"), "config.reviewer_effort", REVIEWER_EFFORTS)
    model = READ.optional(READ.one_of, config.get("reviewer_model"), "config.reviewer_model", REVIEWER_MODELS)
    scope = _validate_re_review_scope(config.get("re_review_scope", {}))
    verdict_policy = _validate_verdict_policy(config.get("verdict_policy", {}))
    operation_sets = _validate_operation_sets(config.get("operation_repository_sets", {}), normalized_sets)

    normalized = dict(config)
    normalized["operation_repository_sets"] = dict(operation_sets)
    normalized["repository_sets"] = normalized_sets
    normalized["repositories"] = normalized_repositories
    normalized["runtime"] = runtime
    normalized["reviewer_effort"] = effort
    normalized["reviewer_model"] = model
    normalized["re_review_scope"] = scope
    normalized["model_names"] = normalize_model_names(config.get("model_names", {}))
    normalized["unread_source_lines"] = READ.integer(
        config.get("unread_source_lines", UNREAD_SOURCE_LINES_DEFAULT), "config.unread_source_lines", minimum=1
    )
    normalized["archive_root"] = validate_absolute_path(config.get("archive_root"), "archive_root")
    normalized["local_mirror_root"] = validate_absolute_path(
        config.get("local_mirror_root"), "local_mirror_root", nullable=True
    )
    # A folder of language guidance this machine adds to the suite's for generic-scope reviews, read at prepare.
    normalized["language_guidance_root"] = validate_absolute_path(
        config.get("language_guidance_root"), "language_guidance_root", nullable=True
    )
    normalized["summary_root"] = validate_absolute_path(config.get("summary_root"), "summary_root")
    normalized["dashboard_file"] = validate_absolute_path(config.get("dashboard_file"), "dashboard_file")
    for field in ("archive_root", "local_mirror_root", "summary_root", "dashboard_file"):
        if normalized[field] is not None:  # local_mirror_root may be null, for no mirror
            _refuse_in_skills_directory(normalized[field], field)
    normalized["verdict_policy"] = verdict_policy
    READ.optional(READ.string, config.get("github_login"), "config.github_login")
    normalized["dashboard"] = _validate_dashboard(config.get("dashboard", {}))
    _check_ignored_repositories(normalized_sets, normalized["dashboard"]["ignored_repositories"])
    return normalized


def _refuse_in_skills_directory(path: str, field: str) -> None:
    """Refuse `field`, a configured path commands write in, when it lies inside a skills directory, the running
    skills' own or one the deployer owns: a file left inside a skill directory makes the deployer see that skill as
    modified and stop updating it. A home that is not an absolute path is refused too, since no skills directory the
    deployer owns can be found to judge the path against."""
    try:
        root = skills_directory_holding(Path(path))
    except RelativeEnvironmentPath as exc:
        raise ConfigurationError(f"{field} cannot be checked against the skills directories: {exc}") from exc
    if root is not None:
        raise ConfigurationError(f"{field} {path} is inside the skills directory {root}; configure another")


def _validate_schema_version(value: Any) -> None:
    version = READ.integer(value, "config.schema_version")
    if version > SCHEMA_VERSION:
        raise ConfigurationError(f"Unsupported future config schema version: {version}")
    if version != SCHEMA_VERSION:
        raise ConfigurationError(f"Unsupported config schema version: {version}")


def _validate_repository_sets(value: Any) -> dict[str, list[str]]:
    """Each named set's members as lowercase identities, in the order given."""
    sets = READ.json_object(value, "config.repository_sets")
    if not sets:
        raise ConfigurationError("repository_sets must not be empty")
    normalized_sets: dict[str, list[str]] = {}
    for key, repositories in sets.items():
        name = READ.string(key, "a key of config.repository_sets")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name):
            raise ConfigurationError(f"Invalid repository-set name: {name!r}")
        members = READ.array(
            repositories, f"config.repository_sets.{name}", validate_repository_identity, nonempty=True
        )
        if len(set(members)) != len(members):
            raise ConfigurationError(f"Repository set '{name}' contains duplicates")
        normalized_sets[name] = members
    return normalized_sets


def _validate_default_set(default_set: Any, normalized_sets: dict[str, list[str]]) -> None:
    if READ.string(default_set, "config.default_repository_set") not in normalized_sets:
        raise ConfigurationError("default_repository_set must name an existing set")


def _validate_repositories(value: Any) -> dict[str, Any]:
    """Each repository's normalized entry keyed by its lowercase identity, checked one entry at a time."""
    repository_config = READ.json_object(value, "config.repositories")
    normalized_repositories: dict[str, Any] = {}
    for identity, entry_value in repository_config.items():
        normalized_identity = validate_repository_identity(identity, "a key of config.repositories")
        if normalized_identity in normalized_repositories:
            raise ConfigurationError(f"Duplicate repository configuration after normalization: {normalized_identity}")
        normalized_repositories[normalized_identity] = _validate_repository(identity, entry_value)
    return normalized_repositories


def _validate_repository(identity: str, entry_value: Any) -> dict[str, Any]:
    field = f"repositories.{identity}"
    entry = READ.json_object(entry_value, f"config.{field}", optional=REPOSITORY_KEYS)
    reviewer = _validate_reviewer(identity, entry.get("reviewer"))
    checkout = validate_absolute_path(entry.get("checkout_path"), f"{field}.checkout_path", nullable=True)
    if reviewer["scope"] == "repository" and checkout is None:
        raise ConfigurationError(f"{field}.checkout_path is required for a repository reviewer")
    exclude = validate_glob_patterns(
        entry.get("snapshot_exclude", []),
        f"config.{field}.snapshot_exclude",
        maximum_patterns=MAX_SNAPSHOT_EXCLUDE_PATTERNS,
        maximum_length=MAX_SNAPSHOT_EXCLUDE_PATTERN_LENGTH,
    )
    unreviewed = validate_unreviewed_suffixes(
        entry.get("unreviewed_suffixes", []), f"config.{field}.unreviewed_suffixes"
    )
    globs = validate_file_name_globs(entry.get("binary_reference_globs", []), f"config.{field}.binary_reference_globs")
    # The most pull requests one batch run reviews; null or absent, a run takes every eligible one.
    batch_size = READ.optional(READ.integer, entry.get("batch_size"), f"config.{field}.batch_size", minimum=1)
    return {
        "reviewer": reviewer,
        "checkout_path": checkout,
        "snapshot_exclude": exclude,
        "unreviewed_suffixes": unreviewed,
        "binary_reference_globs": globs,
        "batch_size": batch_size,
    }


def validate_file_name_globs(value: Any, field: str) -> list[str]:
    """Distinct glob patterns over a file's name, ignoring case: no slash, backslash, control character, or line
    separator, since a file's name holds none, at most MAX_BINARY_REFERENCE_GLOBS of them."""
    patterns = READ.array(
        value,
        field,
        lambda pattern, path: READ.string(pattern, path, maximum=MAX_BINARY_REFERENCE_GLOB_LENGTH),
        maximum=MAX_BINARY_REFERENCE_GLOBS,
    )
    seen: set[str] = set()
    for index, pattern in enumerate(patterns):
        if "/" in pattern or "\\" in pattern or LINE_UNSAFE.search(pattern):
            raise READ.fail(
                f"{field}[{index}]",
                "a file-name glob pattern without a slash, a backslash, a control character, or a line separator",
                describe(pattern),
            )
        if pattern.casefold() in seen:
            raise READ.fail(field, "distinct glob patterns, ignoring case", f"{json_writer.dumps(pattern)} twice")
        seen.add(pattern.casefold())
    return patterns


def is_unreviewed_suffix(value: str) -> bool:
    """Whether a string is a file-name suffix an unreviewed file type may be named by (see UNREVIEWED_SUFFIX)."""
    return len(value) <= MAX_UNREVIEWED_SUFFIX_LENGTH and UNREVIEWED_SUFFIX.fullmatch(value) is not None


def validate_unreviewed_suffixes(value: Any, field: str, *, reader: FieldReader = READ) -> list[str]:
    """Distinct file-name suffixes of binary file types the review does not read, each lowercase, as
    `is_unreviewed_suffix` reads one; `reader` is the reader of the format that holds them."""
    suffixes = reader.array(
        value,
        field,
        lambda suffix, path: reader.string(suffix, path, maximum=MAX_UNREVIEWED_SUFFIX_LENGTH),
        maximum=MAX_UNREVIEWED_SUFFIXES,
    )
    for index, suffix in enumerate(suffixes):
        if not is_unreviewed_suffix(suffix):
            raise reader.fail(
                f"{field}[{index}]",
                "a lowercase file-name suffix: a dot, then letters, digits, '_', '+', or '-', in parts each starting "
                "with a letter or digit and joined by dots",
                describe(suffix),
            )
    for index, suffix in enumerate(suffixes):
        if suffix in suffixes[:index]:
            raise reader.fail(field, "distinct file-name suffixes", f"{json_writer.dumps(suffix)} twice")
    return suffixes


def validate_glob_patterns(
    value: Any,
    field: str,
    *,
    maximum_patterns: int,
    maximum_length: int,
    reader: FieldReader = READ,
) -> list[str]:
    """Distinct glob patterns, each a repository-relative POSIX path pattern that cannot name the snapshot's root or
    leave it: no backslash, leading slash, control character, line separator, or empty, `.`, or `..` segment. A
    repository's `snapshot_exclude` and a condition's `reads` are both such patterns; `reader` is the reader of the
    format that holds them, so a fault raises that format's error."""
    patterns = reader.array(
        value,
        field,
        lambda pattern, path: reader.string(pattern, path, maximum=maximum_length),
        maximum=maximum_patterns,
    )
    seen: set[str] = set()
    for index, pattern in enumerate(patterns):
        if (
            not safe_repository_path(pattern)
            or LINE_UNSAFE.search(pattern)
            or any(segment in {"", ".", ".."} for segment in pattern.split("/"))
        ):
            raise reader.fail(
                f"{field}[{index}]",
                "a repository-relative glob pattern without a backslash, a control character, a line separator, or an "
                "empty, '.', or '..' segment",
                describe(pattern),
            )
        if pattern.casefold() in seen:
            raise reader.fail(field, "distinct glob patterns, ignoring case", f"{json_writer.dumps(pattern)} twice")
        seen.add(pattern.casefold())
    return patterns


def _configured_reviewer_root(value: Any, field: str) -> str | None:
    """A reviewer's `reviewer_root`: an absolute path that prepare writes into the run as `source_root`, which check
    and finalize read back, so it is held to that reader's rule too."""
    root = validate_absolute_path(value, f"{field}.reviewer_root", nullable=True)
    return None if root is None else read_source_root(READ, root, f"config.{field}.reviewer_root")


def _validate_reviewer(identity: str, reviewer_value: Any) -> dict[str, Any]:
    field = f"repositories.{identity}.reviewer"
    path = f"config.{field}"
    reviewer = READ.json_object(reviewer_value, path, optional=REVIEWER_KEYS)
    reviewer_id = READ.string(reviewer.get("id"), f"{path}.id")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", reviewer_id):
        raise ConfigurationError(f"{field}.id is invalid")
    if READ.integer(reviewer.get("protocol_version"), f"{path}.protocol_version") != 1:
        raise ConfigurationError(f"{field} protocol is unsupported")
    trusted_ref = READ.optional(READ.string, reviewer.get("trusted_ref"), f"{path}.trusted_ref")
    refusal = None if trusted_ref is None else reviewer_ref_refusal(trusted_ref)
    if refusal is not None:
        raise ConfigurationError(f"{field}.trusted_ref {json_writer.dumps(trusted_ref)} {refusal}")
    reviewer_root = _configured_reviewer_root(reviewer.get("reviewer_root"), field)
    scope = READ.one_of(reviewer.get("scope", "repository"), f"{path}.scope", ("generic", "repository"))
    manifest_path = READ.optional(READ.string, reviewer.get("manifest_path"), f"{path}.manifest_path")
    skill = READ.optional(READ.string, reviewer.get("skill"), f"{path}.skill")
    manifest = reviewer.get("manifest")
    if manifest is not True:
        try:
            manifest = READ.optional(READ.string, manifest, f"{path}.manifest")
        except FieldError as exc:
            raise READ.fail(exc.path, "true, a non-empty string, or null", exc.found) from None
    if scope == "generic":
        if reviewer_id != "generic" or any(
            value is not None for value in (manifest_path, trusted_ref, skill, manifest, reviewer_root)
        ):
            raise ConfigurationError(
                f"{field} generic scope must use id 'generic' without manifest_path, skill, manifest, trusted_ref, or "
                "reviewer_root"
            )
    elif reviewer_root is not None and trusted_ref is None:
        # Another checkout's working tree is whatever branch it has checked out, so it is read only at a pinned ref.
        raise ConfigurationError(f"{field} sets reviewer_root, so it needs trusted_ref, the ref its files are read at")
    elif manifest_path is not None:
        # A manifest committed to the repository describes its reviewer on its own.
        if skill is not None or manifest is not None:
            raise ConfigurationError(f"{field} sets manifest_path, so it cannot also set skill or manifest")
        if not safe_repository_path(manifest_path):
            raise ConfigurationError(f"{field}.manifest_path is unsafe")
    else:
        # The repository's own review skill, optionally run through a manifest kept outside the repository.
        if skill is None:
            raise ConfigurationError(f"{field} needs skill (the repository's review skill) or manifest_path")
        if not safe_repository_path(skill):
            raise ConfigurationError(f"{field}.skill is unsafe")
        if manifest is not None and manifest is not True:
            manifest = validate_absolute_path(manifest, f"{field}.manifest")
    return {
        "id": reviewer_id,
        "protocol_version": 1,
        "trusted_ref": trusted_ref,
        "scope": scope,
        "manifest_path": manifest_path,
        "skill": skill,
        "manifest": manifest,
        "reviewer_root": reviewer_root,
    }


def reviewer_ref_refusal(ref: str) -> str | None:
    """Why `ref` cannot be a trusted ref as written, or None when its spelling may be one: a full ref under
    TRUSTED_REF_NAMESPACES with none of git's revision syntax, so the name is a ref and never a commit reached through
    one. `reviewer_ref_commit` judges the ref again after git resolves it."""
    if not ref.startswith(TRUSTED_REF_NAMESPACES):
        return f"is not a full ref under {', '.join(TRUSTED_REF_NAMESPACES)}"
    if REVISION_SYNTAX.search(ref):
        return "holds revision syntax, such as ~, ^, :, or @{, so it names a commit other than the ref's own"
    return None


def _check_ref_format(client: GitClient, ref: str, directory: Path | None) -> None:
    """Refuses a name `git check-ref-format` does not accept as a ref, such as `refs/heads/main.lock`,
    `refs/heads/.hidden`, `refs/heads//main`, or `refs/heads/main/`. It reads no repository, so `directory` may be
    None. check-ref-format exits 1, silently, for a name it refuses; any other failure is git's own and raises
    GitError."""
    if client.quiet_output(["check-ref-format", ref], directory=directory) is None:
        raise ConfigurationError(f"trusted_ref {ref} is not a ref name git check-ref-format accepts")


def check_reviewer_ref_names(config: dict[str, Any], runner: Runner = subprocess_runner) -> None:
    """Each configured trusted_ref is a name `git check-ref-format` accepts, as `reviewer_ref_commit` judges it when
    the ref is read, so validate and write hold the whole spelling rule with or without a reviewer_root; the first
    that is not raises ConfigurationError naming its repository."""
    client = GitClient(runner)
    for identity, entry in config["repositories"].items():
        ref = entry["reviewer"]["trusted_ref"]
        if ref is None:
            continue
        try:
            _check_ref_format(client, ref, None)
        except GitError as exc:
            raise ConfigurationError(
                f"repositories.{identity}.reviewer: trusted_ref {ref} cannot be checked: {reason_line(str(exc))}"
            ) from exc
        except ConfigurationError as exc:
            raise ConfigurationError(f"repositories.{identity}.reviewer: {exc}") from exc


def reviewer_ref_commit(ref: str, *, directory: Path, where: str, runner: Runner = subprocess_runner) -> str:
    """The commit a trusted ref names in `directory`'s repository, judged after git resolves it: the spelling
    `reviewer_ref_refusal` allows, a name `git check-ref-format` accepts, and a full name, once git follows a symbolic
    ref, still under TRUSTED_REF_NAMESPACES, so neither a pull request's ref nor a symbolic ref to one is read.

    Raises ConfigurationError naming the ref and `where`, such as `in reviewer_root <path>`, for a ref refused or
    absent there, or git's reason when git cannot read it."""
    refusal = reviewer_ref_refusal(ref)
    if refusal is not None:
        raise ConfigurationError(f"trusted_ref {json_writer.dumps(ref)} {refusal}")
    client = GitClient(runner)
    try:
        _check_ref_format(client, ref, directory)
        found = client.quiet_output(
            ["rev-parse", "--verify", "--quiet", "--symbolic-full-name", "--end-of-options", ref], directory=directory
        )
        full = output_line(found or "")
        if full and not full.startswith(TRUSTED_REF_NAMESPACES):
            raise ConfigurationError(
                f"trusted_ref {ref} resolves to {flat_text(full)}, which is not a ref under "
                f"{', '.join(TRUSTED_REF_NAMESPACES)} {where}"
            )
        commit = client.commit_of(full, directory=directory) if full else None
    except GitError as exc:
        raise ConfigurationError(f"trusted_ref {ref} cannot be read {where}: {reason_line(str(exc))}") from exc
    if commit is None:
        raise ConfigurationError(f"trusted_ref {ref} does not resolve to a commit {where}")
    return commit.lower()


def _nearest_folder(path: Path) -> Path:
    """The folder `path` names, or the nearest one above it, which git can be asked about before the path exists; the
    path itself when none is, which git then fails to read, refusing it."""
    return next((folder for folder in (path, *path.parents) if file_presence.is_directory(folder)), path)


def _enclosing_common_dirs(folder: Path, client: GitClient) -> Iterable[Path]:
    """The Git directory every worktree shares of each repository holding `folder`, nearest first: the repository git
    finds from the folder, then each one git finds from the folder above that repository, until git finds none. A
    repository nested in another, such as a submodule, a clone, or a bare repository inside a working tree, is left
    by its top folder, or by its Git directory when `folder` lies in that directory or the repository is bare.

    Raises GitError when git cannot read a repository on the way or names a top folder that does not hold the folder
    it was asked from, which would otherwise end the walk early."""
    directory = _nearest_folder(folder)
    while True:
        paths = client.rev_parse_paths(["--git-common-dir", "--absolute-git-dir"], directory=directory)
        if paths is None:
            return
        common, git_dir = paths
        yield common
        if within(directory, resolved_path(git_dir)):
            outside = resolved_path(git_dir).parent
        else:
            top = client.rev_parse_path("--show-toplevel", directory=directory)
            if top is None:
                raise GitError(f"git named no top folder for {directory}, inside a repository's working tree")
            if not within(directory, resolved_path(top)):
                raise GitError(f"git named the top folder {top} for {directory}, which does not hold it")
            outside = resolved_path(top).parent
        if not within(directory, outside, strict=True):  # the file system's root holds the last repository
            return
        directory = outside


def check_local_manifest(manifest: Path, checkout: Path, runner: Runner = subprocess_runner) -> None:
    """A local reviewer manifest lies outside the reviewed repository. Its folder holds the condition scripts and
    files a review runs and reads from the file system, so a folder inside `checkout`, or inside any working tree of the
    same repository, which git names by the Git directory every worktree shares, would let a checked-out pull request
    rewrite them. That holds for a folder in a repository nested inside such a working tree too, such as a submodule,
    the working tree's checkout of the repository's submodule, or an untracked clone, so every repository enclosing
    the folder, as `_enclosing_common_dirs` walks out to them, is compared with the checkout's. Both folders are
    compared as `refused_in` judges them, as given and once links are resolved, so a spelling a file system opens as
    the checkout's, such as a case or the long s APFS folds onto `s`, is refused before git is asked.

    Raises ConfigurationError naming the manifest and the checkout for a manifest inside, or when git or the file
    system cannot tell."""
    folder, tree = resolved_path(manifest.parent), resolved_path(checkout)
    if refused_in(manifest.parent, checkout):
        raise ConfigurationError(
            f"manifest {manifest} lies inside checkout_path {checkout}; keep it outside the repository"
        )
    client = GitClient(runner)
    try:
        ours = client.rev_parse_path("--git-common-dir", directory=tree) if file_presence.is_directory(tree) else None
        shared = ours is not None and any(
            path_key(theirs, resolve=True) == path_key(ours, resolve=True)
            for theirs in _enclosing_common_dirs(folder, client)
        )
    except (GitError, OSError) as exc:
        raise ConfigurationError(
            f"manifest {manifest} cannot be checked against checkout_path {checkout}: {reason_line(str(exc))}"
        ) from exc
    if shared:
        raise ConfigurationError(
            f"manifest {manifest} lies inside a working tree of the repository checkout_path {checkout} holds, whose "
            f"Git directory is {ours}; keep it outside the repository"
        )


def check_local_manifests(config: dict[str, Any], config_path: Path, runner: Runner = subprocess_runner) -> None:
    """Each repository reviewer's local manifest lies outside its repository, as `check_local_manifest` judges it,
    `true` naming the manifest beside `config_path`; the first that does not raises ConfigurationError naming its
    repository."""
    for identity, entry in config["repositories"].items():
        manifest = entry["reviewer"].get("manifest")
        if manifest is None:  # validation requires a checkout_path of every reviewer that names one
            continue
        try:
            # An identity no folder can hold names no default manifest; reviewing it fails with that reason.
            location = default_manifest_path(config_path, identity) if manifest is True else Path(manifest)
        except ConfigurationError:
            continue
        try:
            check_local_manifest(location, Path(entry["checkout_path"]), runner)
        except ConfigurationError as exc:
            raise ConfigurationError(f"repositories.{identity}.reviewer: {exc}") from exc


def reviewer_root_commit(root: Path, ref: str, runner: Runner = subprocess_runner) -> str:
    """The commit a reviewer root's trusted ref names, once the root is the top folder of a Git checkout; the review
    reads the root's files from that commit's objects, never from its working tree.

    Raises ConfigurationError for a root that is missing or not a folder, a folder that is not a checkout's top (git
    refuses it, or it is a folder inside another checkout, which git would otherwise read in its place), or a ref that
    does not resolve to a commit there."""
    try:
        if not file_presence.is_directory(root):
            raise ConfigurationError(f"reviewer_root {root} does not exist")
    except file_presence.NotADirectory as exc:
        raise ConfigurationError(f"reviewer_root {root} is not a folder") from exc
    except OSError as exc:
        raise ConfigurationError(f"reviewer_root {root} cannot be read: {flat_text(str(exc))}") from exc
    client = GitClient(runner)
    try:
        top = output_line(client.output(["rev-parse", "--show-toplevel"], directory=root))
    except GitError as exc:
        raise ConfigurationError(
            f"reviewer_root {root} is not a Git checkout git can read: {reason_line(str(exc))}"
        ) from exc
    if not top:
        raise ConfigurationError(f"reviewer_root {root} is not a Git checkout git can read: it named no top folder")
    if path_key(Path(top), resolve=True) != path_key(root, resolve=True):
        raise ConfigurationError(f"reviewer_root {root} is not a Git checkout's top folder; its checkout is {top}")
    return reviewer_ref_commit(ref, directory=root, where=f"in reviewer_root {root}", runner=runner)


def check_reviewer_roots(config: dict[str, Any], runner: Runner = subprocess_runner) -> None:
    """Each configured reviewer root is a Git checkout's top folder whose trusted ref resolves to a commit, as
    `reviewer_root_commit` reads it; the first one that is not raises ConfigurationError naming its repository."""
    for identity, entry in config["repositories"].items():
        reviewer = entry["reviewer"]
        if reviewer["reviewer_root"] is None:
            continue
        try:
            reviewer_root_commit(Path(reviewer["reviewer_root"]), reviewer["trusted_ref"], runner)
        except ConfigurationError as exc:
            raise ConfigurationError(f"repositories.{identity}.reviewer: {exc}") from exc


def _check_configured_repositories(
    normalized_sets: dict[str, list[str]], normalized_repositories: dict[str, Any]
) -> None:
    """Every repository a set names has its own entry."""
    configured = {repo for repos in normalized_sets.values() for repo in repos}
    missing = sorted(configured - set(normalized_repositories))
    if missing:
        raise ConfigurationError("Missing per-repository configuration for: " + ", ".join(missing))


def _validate_re_review_scope(value: Any) -> dict[str, Any]:
    """The given thresholds over their defaults."""
    given = READ.json_object(value, "config.re_review_scope", optional=set(RE_REVIEW_SCOPE_DEFAULTS))
    scope = {**RE_REVIEW_SCOPE_DEFAULTS, **given}
    share = READ.number(scope["full_share"], "config.re_review_scope.full_share")
    if not 0 < share <= 1:
        raise ConfigurationError("re_review_scope.full_share must be a number above 0 and at most 1")
    READ.integer(scope["full_lines"], "config.re_review_scope.full_lines", minimum=1)
    return scope


@dataclass(frozen=True)
class VerdictPolicy:
    """When the findings a review's verdict counts request changes: one of a severity in `request_changes_for`, or
    `should_fix_threshold` SHOULD_FIX findings. `verdict_policy` reads one, its defaults filled."""

    request_changes_for: frozenset[Severity]
    should_fix_threshold: int


def verdict_policy(value: Any) -> VerdictPolicy:
    """The policy a configuration's `verdict_policy` gives, read and checked as `validate_config` reads it."""
    policy = _validate_verdict_policy(value)
    return VerdictPolicy(frozenset(policy["request_changes_for"]), policy["should_fix_threshold"])


def _validate_verdict_policy(value: Any) -> dict[str, Any]:
    """Both policy fields, defaults filled; request_changes_for is the given list itself."""
    policy = READ.json_object(value, "config.verdict_policy", optional={"request_changes_for", "should_fix_threshold"})
    request_changes_for = policy.get("request_changes_for", ["MUST_FIX"])
    READ.array(
        request_changes_for,
        "config.verdict_policy.request_changes_for",
        lambda item, path: READ.one_of(item, path, SEVERITIES),
        nonempty=True,
    )
    threshold = READ.integer(
        policy.get("should_fix_threshold", 3), "config.verdict_policy.should_fix_threshold", minimum=1
    )
    return {
        "request_changes_for": request_changes_for,
        "should_fix_threshold": threshold,
    }


def _validate_operation_sets(value: Any, normalized_sets: dict[str, list[str]]) -> dict[str, Any]:
    for retired, current in RENAMED_OPERATIONS.items():
        if isinstance(value, dict) and retired in value:
            raise ConfigurationError(
                f"operation_repository_sets.{retired} names an operation renamed {current}; rename the key to {current}"
            )
    operation_sets = READ.json_object(value, "config.operation_repository_sets", optional=OPERATIONS)
    for operation, set_name in operation_sets.items():
        if READ.string(set_name, f"config.operation_repository_sets.{operation}") not in normalized_sets:
            raise ConfigurationError(f"operation_repository_sets.{operation} must name an existing set")
    return operation_sets


def _validate_dashboard(value: Any) -> dict[str, Any]:
    """The markers with their defaults, the status overrides as given, and the normalized author names."""
    dashboard = READ.json_object(value, "config.dashboard", optional=DASHBOARD_KEYS)
    start_marker = READ.string(
        dashboard.get("start_marker", DASHBOARD_START_MARKER),
        "config.dashboard.start_marker",
        single_line=True,
        trimmed=True,
    )
    end_marker = READ.string(
        dashboard.get("end_marker", DASHBOARD_END_MARKER),
        "config.dashboard.end_marker",
        single_line=True,
        trimmed=True,
    )
    if start_marker == end_marker:
        raise ConfigurationError("dashboard markers must be distinct")
    overrides = dashboard.get("status_overrides", {})
    _validate_status_overrides(overrides)
    return {
        "start_marker": start_marker,
        "end_marker": end_marker,
        "status_overrides": overrides,
        "author_names": normalize_author_names(dashboard.get("author_names", {})),
        "ignored_repositories": normalize_ignored_repositories(dashboard.get("ignored_repositories", [])),
    }


def normalize_ignored_repository(value: Any, field: str) -> str:
    """One `dashboard.ignored_repositories` entry, lowercase: an identity or a pattern of one, as
    `IGNORED_REPOSITORY_PATTERN` describes."""
    entry = READ.string(value, field)
    if not IGNORED_REPOSITORY_PATTERN.fullmatch(entry):
        raise READ.fail(
            field, "an owner/repo identity, or a pattern of one using only * and ? as wildcards", describe(entry)
        )
    return entry.lower()


def normalize_ignored_repositories(value: Any) -> list[str]:
    """The distinct ignored repository entries, lowercase, in the order given."""
    field = "config.dashboard.ignored_repositories"
    entries = READ.array(value, field, normalize_ignored_repository, maximum=MAX_IGNORED_REPOSITORIES)
    for index, entry in enumerate(entries):
        if entry in entries[:index]:
            raise READ.fail(field, "distinct entries, ignoring case", f"{json_writer.dumps(entry)} twice")
    return entries


def ignored_repository_match(identity: str, entries: Iterable[str]) -> str | None:
    """The first ignored repository entry that `identity` matches, its owner and name, everything after the first
    slash, each matched on their own and ignoring case, or None."""
    owner, name = identity.lower().split("/", 1)
    for entry in entries:
        owner_pattern, name_pattern = entry.lower().split("/", 1)
        if fnmatch.fnmatchcase(owner, owner_pattern) and fnmatch.fnmatchcase(name, name_pattern):
            return entry
    return None


def _check_ignored_repositories(normalized_sets: dict[str, list[str]], entries: list[str]) -> None:
    """Refuse an ignored entry that a repository of any set matches, so a repository is never both tracked and
    ignored."""
    for set_name, members in normalized_sets.items():
        for identity in members:
            entry = ignored_repository_match(identity, entries)
            if entry is not None:
                raise ConfigurationError(
                    f"Repository {identity} in repository set {set_name} matches "
                    f"config.dashboard.ignored_repositories entry {entry}; a tracked repository cannot be ignored"
                )


def _validate_status_overrides(value: Any) -> None:
    overrides = READ.json_object(value, "config.dashboard.status_overrides")
    for raw_key, raw_status in overrides.items():
        key = READ.string(raw_key, "a key of config.dashboard.status_overrides")
        if not STATUS_OVERRIDE_KEY_PATTERN.fullmatch(key):
            raise ConfigurationError(f"Invalid dashboard status override key: {key!r}")
        status = READ.string(raw_status, f"config.dashboard.status_overrides.{key}")
        if dashboard_status_key(status) in COMPUTED_DASHBOARD_STATES:
            raise ConfigurationError(f"Dashboard status override {key} duplicates a computed tracker state")


def normalize_model_names(value: Any) -> dict[str, str]:
    """Display names keyed by the model identifier a reviewer reports, such as an inference-profile ARN."""
    names = READ.json_object(value, "config.model_names")
    normalized: dict[str, str] = {}
    for key, name in names.items():
        identifier = READ.string(
            key, "a key of config.model_names", single_line=True, trimmed=True, maximum=MODEL_IDENTIFIER_MAXIMUM_LENGTH
        )
        label = READ.string(name, f"config.model_names.{identifier}", single_line=True).strip()
        if len(label) > MODEL_NAME_MAXIMUM_LENGTH:
            raise ConfigurationError(
                f"model_names.{identifier} must be a name of at most {MODEL_NAME_MAXIMUM_LENGTH} characters"
            )
        normalized[identifier] = label
    return normalized


def normalize_author_names(value: Any) -> dict[str, str]:
    """Display names keyed by GitHub login; logins are case-insensitive, so they must be unique ignoring case."""
    names = READ.json_object(value, "config.dashboard.author_names")
    normalized: dict[str, str] = {}
    seen: set[str] = set()
    for key, name in names.items():
        login = READ.string(key, "a key of config.dashboard.author_names")
        if not is_login(login):
            raise ConfigurationError(f"Invalid dashboard author name login: {login!r}")
        if login.casefold() in seen:
            raise ConfigurationError(f"Duplicate dashboard author name login ignoring case: {login}")
        seen.add(login.casefold())
        normalized[login] = READ.string(name, f"config.dashboard.author_names.{login}", single_line=True).strip()
    return normalized


def load_config(path: Path | None = None) -> dict[str, Any]:
    """The validated configuration at `path`, by default the standard one. The read is marked `replaced`, since
    `review_config.py write` and update-pr-dashboard's configuration changes replace the file while another run loads
    it, so on Windows a read that meets that replace waits out the name hidden for a moment rather than failing. A
    configuration missing throughout fails once the waits are spent."""
    selected_path = path or default_config_path()
    try:
        return validate_config(read_json(selected_path, replaced=True))
    except (PersistenceError, json_writer.JsonWriteRefused) as exc:
        raise ConfigurationError(str(exc)) from exc


def refuse_configuration_in_skills_directory(path: Path) -> None:
    """Refuse a configuration at `path` inside a skills directory, the running skills' own or one the deployer owns,
    before anything writes it or a record beside it: a file left inside a skill directory makes the deployer see that
    skill as modified and stop updating it. The path is compared resolved, so one that leads there through a link is
    refused too."""
    root = skills_directory_holding(path)
    if root is not None:
        raise ConfigurationError(
            f"{path} is inside the skills directory {root}; write the configuration outside every skills directory"
        )


def config_lock(path: Path) -> ResourceLock:
    """The lock every change to the configuration at `path` is made under, one for every path that leads to the file
    (`locks_folder`). It is not re-entrant: a holder that takes it again waits for itself."""
    return ResourceLock(
        locks_folder(path) / "config.lock", place=CONFIG_LOCK_PLACE, work="change to the code-review configuration"
    )


def write_config(value: Any, path: Path | None = None) -> dict[str, Any]:
    """Write `value`, once it validates, to `path`, by default the standard configuration; a path inside a skills
    directory is refused before anything is written, since the deployer would then see that skill as modified, and so
    is one `prints_as_is` refuses, since the WROTE line prints it and would then name another file. A link to a
    configuration stays, and the file it leads to is the one written, with the mode it has; a link to any other file
    is refused, since the path may lie in a checkout somebody else wrote, whose link may lead to any file. The write
    takes `config_lock`, so a caller that holds it must not call this."""
    selected_path = path or default_config_path()
    if not prints_as_is(str(selected_path)):
        raise ConfigurationError(
            f"{str(selected_path)!r} holds a character a line shows only as a space or an escape, or ends in whitespace"
            " a line drops, so the WROTE line would name another file; write the configuration to a path that prints"
            " as it is"
        )
    refuse_configuration_in_skills_directory(selected_path)
    normalized = validate_config(value)
    target, mode = replaced_file(selected_path)
    if target != selected_path:
        try:
            load_config(target)
        except ConfigurationError as exc:
            raise ConfigurationError(
                f"{selected_path} is a link to {target}, which is no configuration: {exc}; name that file itself to "
                "replace it"
            ) from exc
    try:  # before the lock, which makes a folder beside the file
        refuse_unwritable(target)
    except OSError as exc:
        raise PersistenceError(f"Cannot atomically replace {target}: {exc}") from exc
    with config_lock(selected_path):
        atomic_write_json(target, normalized, validator=validate_config, mode=mode)
    return normalized


def selected_repository_set(
    config: dict[str, Any], *, repository_set: str | None = None, operation: str | None = None
) -> str:
    """The named set, else the operation's configured set, else the default set."""
    return (
        repository_set
        or config.get("operation_repository_sets", {}).get(operation or "")
        or config["default_repository_set"]
    )


def resolve_repositories(
    config: dict[str, Any],
    *,
    explicit: Iterable[str] | None = None,
    repository_set: str | None = None,
    operation: str | None = None,
) -> list[str]:
    """Explicit repositories, else the named set, else the operation's configured set, else the default set."""
    if explicit is not None and repository_set is not None:
        raise ConfigurationError("Specify repositories or a repository set, not both")
    if explicit is not None:
        values = list(explicit)
        if not values:
            raise ConfigurationError("Explicit repository selection must not be empty")
        normalized = [validate_repository_identity(item) for item in values]
    else:
        selected_set = selected_repository_set(config, repository_set=repository_set, operation=operation)
        if selected_set not in config["repository_sets"]:
            raise ConfigurationError(f"Unknown repository set: {selected_set}")
        normalized = list(config["repository_sets"][selected_set])
    if len(set(normalized)) != len(normalized):
        raise ConfigurationError("Repository selection contains duplicates")
    return normalized


def _main(arguments: list[str] | None = None) -> int:
    """Prints `VALID <path>` or `WROTE <path>` and exits 0, or a last line `FAILED <reason>` and exits 1."""
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    validate_parser = subparsers.add_parser("validate")
    validate_parser.add_argument("path", type=Path, nargs="?")
    write_parser = subparsers.add_parser("write")
    write_parser.add_argument("input", type=Path)
    write_parser.add_argument("--output", type=Path)
    args = parser.parse_args(arguments)
    try:
        if args.command == "validate":
            path = args.path or default_config_path()
            config = load_config(path)
            check_reviewer_ref_names(config)
            check_reviewer_roots(config)
            check_local_manifests(config, path)
            print(single_line(f"VALID {path}"))
        else:
            path = args.output or default_config_path()
            file_presence.is_present(args.input)  # NotAFile for a FIFO or a folder, a FAILED line before any open
            value = json_reader.loads(args.input.read_text(encoding="utf-8-sig"))
            config = validate_config(value)
            check_reviewer_ref_names(config)
            check_reviewer_roots(config)
            check_local_manifests(config, path)
            write_config(value, path)
            print(single_line(f"WROTE {path}"))
        return 0
    except (ConfigurationError, PersistenceError, OSError, *CONTENT_ERRORS) as exc:
        print(single_line(f"FAILED {exc}"))
        return 1


if __name__ == "__main__":
    run_main(_main)
