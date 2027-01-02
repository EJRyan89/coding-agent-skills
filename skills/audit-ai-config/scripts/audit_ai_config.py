#!/usr/bin/env python3
"""Deterministic read-only audit engine for AI agent configuration.

Owned by the audit-ai-config skill. It needs the standard library and the
ejryan89-skill-core modules it imports, which deployment installs beside the skill. It
checks any repository, and checks the generated layout described in
references/generated-layout.md where a repository's own ai_config.py generator
produced one.

Usage:
    python audit_ai_config.py [--json | --relay] [--provenance] [--root <path>]

Without --root, the root is the nearest of the working directory and the folders above it that holds a .git, as
enclosing_checkout finds it; with none, the run fails naming the working directory.

A --root holding `..` is read as the system opens it: on Linux and macOS a `..` after a link steps back from where the
link leads.

With --relay the report is the plain lines the skill relays as printed: REPOSITORY, AUTHORITY, and SCOPE lines, the
RESULT and SUMMARY lines, and a tab-separated FINDING line for every ERROR and WARNING finding and every limitation
and layering INFO finding, its path and message as plain text on one line.

With --provenance the report also names, for each check its findings name, the guidance the check derives from, read
from references/provenance.json: a published page and the passage it rests on, or this source's decision.

The Markdown and relay reports state the result on one line, before the SUMMARY lines:

    RESULT COMPLIANT      compliant within statically verifiable scope
    RESULT ERRORS         one or more ERROR-level findings
    RESULT INCONCLUSIVE   no ERROR, but nothing to audit, no runtime the files show outside the generator scheme,
                          or an alternative canonical source whose generated files the audit cannot check

Exit status:
  0  RESULT COMPLIANT
  1  RESULT ERRORS or RESULT INCONCLUSIVE, or a last line FAILED <reason>, which names why there is no report
  2  a usage error
"""

from __future__ import annotations

import sys
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import ast
import contextlib
import errno
import fnmatch
import functools
import hashlib
import ipaddress
import re
import tomllib
from collections import Counter, deque
from collections.abc import Callable, Collection, Iterator
from dataclasses import asdict, dataclass, field, replace
from itertools import accumulate, islice, pairwise
from typing import Any, NamedTuple, TypeGuard
from urllib.parse import urlsplit

import check_provenance
import json_reader
import json_writer
import python_reader
from agent_skills import (
    CODEX_METADATA,
    MAX_DESCRIPTION,
    MAX_NAME,
    NAME_PATTERN,
    RESERVED_WORDS,
    SKILL_FILE,
    XML_TAG_PATTERN,
)
from check_provenance import Source
from dotnet_solution import FileRefused
from file_presence import NotAFile
from flat_text import LINE_UNSAFE, fact_line, flat_text, prints_as_is, single_line
from folder_walk import LINKED, LOOP, NESTED_CHECKOUT, SKIPPED_FOLDERS, UNEXAMINED, UNLISTABLE, names_below
from frontmatter import (
    BLANKS,
    COMMENT,
    KEY,
    NESTED_KEY,
    QUOTED_SPAN,
    SEQUENCE_ITEM,
    USER_ONLY_KEY,
    Frontmatter,
    FrontmatterError,
    LoneCarriageReturnError,
    document_lines,
    is_delimiter,
    is_null,
    non_printable,
    user_only_value,
)
from frontmatter import split as split_frontmatter
from hidden_comments import (
    COMMENT_CLOSER,
    COMMENT_OPENER,
    hidden_spans,
)
from markdown_literal import markdown_line
from markdown_sections import (
    BACKTICK_RUN,
    document_headings,
    top_level_sections,
)
from module_assignments import assigned_names, sole_assignment
from name_lists import listed_names
from path_containment import posix_within, resolved_path
from text_lines import text_lines
from tree_reader import TreeReader
from typed_fields import FieldError, FieldReader

# ---------------------------------------------------------------------------
# Finding model
# ---------------------------------------------------------------------------

# Every stat, listing, walk, and read of a path below the repository goes through its tree reader (`tree_reader`). The
# reads that do not, each with why.
TREE_READ_ALLOWED = {
    "examined_root": (
        "resolves, its links followed, the repository the user names, before a reader is bound to it, since it chooses "
        "the tree the reader is bound to",
        ("audit", "main"),
    ),
    "reported_sources": (
        "reads references/provenance.json, the skill's own file, or the file a caller names: no file of the repository",
        ("main",),
    ),
}

PRINT_ALLOWED = {
    "print_report": "prints the relay, Markdown, or JSON report the user asked for, as it is, over many lines",
}
SEVERITY_ORDER = {"ERROR": 0, "WARNING": 1, "INFO": 2}

# Every check a finding can name, each with an entry in references/provenance.json naming the guidance it derives from.
CHECKS = frozenset(
    {
        "agent-skill",
        "authority",
        "behavioral",
        "claude-agent",
        "claude-hook",
        "claude-memory",
        "claude-settings",
        "claude-skill",
        "codex-agent",
        "codex-config",
        "codex-hook",
        "codex-rule",
        "codex-skill",
        "collision",
        "copilot-agent",
        "copilot-config",
        "copilot-hook",
        "copilot-skill",
        "inventory",
        "layering",
        "limitation",
        "mcp",
        "orphan",
        "ownership",
        "parity",
        "provenance",
        "runtime",
        "runtime-role",
        "scope",
        "trust-boundary",
        "vocabulary",
    }
)
PROVENANCE = Path(__file__).resolve().parents[1] / check_provenance.PROVENANCE_FILE

OWNERSHIP_MARKER = "AUTO-GENERATED from CLAUDE.md"

# Canonical vocabulary of the generated manifest (references/generated-layout.md).
VALID_RUNTIMES: set[str] = {"claude", "codex"}
VALID_SURFACES: set[str] = {
    "copilot_cli",
    "copilot_app",
    "vscode",
    "jetbrains",
    "cloud_agent",
    "code_review",
}
VALID_MCP_TARGETS: set[str] = {
    "claude",
    "codex",
    "copilot_local",
    "vscode",
    "copilot_repository",
}

# The transport table in references/generated-layout.md; test_audit_ai_config.py pins both.
TRANSPORT_COMPATIBILITY: dict[str, set[str]] = {
    "stdio": {"claude", "codex", "copilot_local", "vscode", "copilot_repository"},
    "local": {"copilot_local", "copilot_repository"},
    "http": {"claude", "codex", "copilot_local", "vscode", "copilot_repository"},
    "sse": {"claude", "copilot_local", "vscode", "copilot_repository"},
}


@dataclass
class Finding:
    severity: str  # ERROR, WARNING, INFO
    check: str
    path: str | None = None
    line: int | None = None
    message: str = ""

    def sort_key(self) -> tuple[int, str, int]:
        return (
            SEVERITY_ORDER.get(self.severity, 99),
            self.path or "",
            self.line or 0,
        )


# The scope statuses references/report-schema.md names; a reason the generator's scope could not be derived goes in
# the scope WARNING's message, never in the status.
SCOPE_STATUSES = (
    "independently-derived",
    "manifest-declared-only",
    "file-derived",
    "no-declared-scope",
    "not-applicable",
)


@dataclass(frozen=True)
class ReviewFile:
    """A source a surface's effective-sources layering finding counts, which the skill's step 2 reads for
    contradictions: `unreviewed` is None for one the engine would read itself, else why step 2 must not open it."""

    path: str
    unreviewed: str | None = None


@dataclass
class AuditResult:
    repository: str = ""
    root: str = ""
    authority: str = "unknown"
    scope_status: str = "not-applicable"
    findings: list[Finding] = field(default_factory=list)
    review: list[ReviewFile] = field(default_factory=list)

    @property
    def result(self) -> str:
        """COMPLIANT, ERRORS, or INCONCLUSIVE; the report prints it as a RESULT line.

        Any ERROR is ERRORS, since the checks that found it ran. Without one the run is INCONCLUSIVE when the
        inventory found nothing to check (scope not-applicable), when outside the generator scheme nothing at its
        root shows a runtime or surface (no-declared-scope), so no instruction-layering check ran for any, though the
        checks of the files the repository holds, such as its Claude Code settings or MCP configuration, did, or when a
        manifest names another canonical source, whose generated files the audit cannot check; else COMPLIANT.
        """
        if any(f.severity == "ERROR" for f in self.findings):
            return "ERRORS"
        if (
            self.scope_status == "not-applicable"
            or self.authority == "alternative"
            or (self.authority != "conforming" and self.scope_status == "no-declared-scope")
        ):
            return "INCONCLUSIVE"
        return "COMPLIANT"

    @property
    def exit_code(self) -> int:
        return 0 if self.result == "COMPLIANT" else 1

    def sorted_findings(self) -> list[Finding]:
        return sorted(self.findings, key=Finding.sort_key)


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------


class OutsideLinkError(OSError):
    """A read refused because its path is, or lies below, a link that leads out of the root. It is an OSError, so each
    check that reports a file it could not read reports this one too, and none reads through the link."""


@functools.cache
def tree_reader(root: Path) -> TreeReader:
    """The one reader of the repository the audit examines: every stat, listing, walk, and read of a path below `root`
    goes through it, so nothing is followed out of the root, not even to learn where a link leads."""
    return TreeReader(root)


def read_bytes(root: Path, path: Path) -> bytes:
    """The bytes of `path`, a file below `root`, through the root's reader, within its bound and from a regular file
    only; the one read of a file's contents, with read_text. Raises OutsideLinkError for a path behind a link that
    leads out of the root, whether a walk found it or a check names it, since a walk's check covers only the paths it
    finds, and the reader's refusal, an OSError, for a path it does not read."""
    _refuse_outside_link(root, path)
    try:
        return tree_reader(root).contents(path)
    except FileRefused as refused:
        # A read the operating system refused is reported by its own error, as every check names one; the reader's
        # own refusals, a file that is not regular or past its bound, by the reader's words.
        if isinstance(refused.__context__, OSError):
            raise refused.__context__ from None
        raise


def read_text(root: Path, path: Path) -> str:
    """The text of `path`, a file below `root`, refused as read_bytes refuses one, decoded as Path.read_text decodes
    UTF-8 with a byte-order mark: each line ending read as `\\n`."""
    return read_bytes(root, path).decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")


def _refuse_outside_link(root: Path, path: Path) -> None:
    link = link_out(root, path)
    if link is not None:
        raise OutsideLinkError(
            f"it lies behind {link.relative_to(root).as_posix()}, a link that leads out of the repository, which the "
            "audit does not follow"
        )


def file_at(root: Path, path: Path, *, other_is_absent: bool = False) -> bool:
    """`file_presence.is_present` of `path` through the root's reader: whether a regular file is there. A path behind a
    link that leads out of the root is there as far as the audit looks, which never looks past the link, so the read
    that follows refuses it with OutsideLinkError."""
    if link_out(root, path) is not None:
        return True
    return tree_reader(root).present(path, other_is_absent=other_is_absent)


def folder_at(root: Path, path: Path, *, other_is_absent: bool = False) -> bool:
    """`file_presence.is_directory` of `path` through the root's reader, a path behind a link that leads out of the
    root answering as `file_at` answers, so the listing or walk that follows names the link."""
    if link_out(root, path) is not None:
        return True
    return tree_reader(root).folder(path, other_is_absent=other_is_absent)


def config_at(root: Path, path: Path) -> bool:
    """`file_at` of a configuration file, which raises for something else in its folder's place too: file_at answers
    that nothing is there, and a reader that reports only the file would pass by it."""
    return folder_at(root, path.parent) and file_at(root, path)


def anything_at(root: Path, path: Path) -> bool:
    """`file_presence.is_there` of `path` through the root's reader, a path behind a link that leads out of the root
    answering as `file_at` answers."""
    if link_out(root, path) is not None:
        return True
    return tree_reader(root).there(path)


def found_file(root: Path, path: Path) -> bool:
    """Whether a regular file is at `path`, for a check that only names or counts what it finds. One whose stat fails,
    or something else in its place, is not found here: the inventory, or the check that reads the file, reports it as
    an ERROR, so the audit never passes by it."""
    try:
        return file_at(root, path)
    except OSError:
        return False


def found_folder(root: Path, path: Path) -> bool:
    """Whether a folder is at `path`, for a check that only names or counts what it finds, as found_file answers for a
    file: the inventory or check_copilot_configuration reports a folder that cannot be examined as an ERROR."""
    try:
        return folder_at(root, path)
    except OSError:
        return False


def read_written_or_none(root: Path, path: Path) -> str | None:
    """The file's text with each line break as written, decoded as read_text decodes it, or None when it cannot be read
    or decoded: the text a frontmatter is read from, where read_text's normalized line endings would make a lone
    carriage return, which ejryan89-skill-core's reader refuses, a line feed first."""
    try:
        return read_bytes(root, path).decode("utf-8-sig")
    except (OSError, UnicodeError):
        return None


def read_text_or_none(root: Path, path: Path) -> str | None:
    """The file's text, or None when it cannot be read or decoded; the caller has reported that, or ignores it."""
    try:
        return read_text(root, path)
    except (OSError, UnicodeError):
        return None


def outside_link(root: Path, path: Path) -> Path | None:
    """The symbolic link or junction that leads out of `root` on the way to `path`, a path below it: `path` itself or a
    folder above it, the first one, or None when there is none, as `link_out` finds it, a step that cannot be examined
    ending the search too: a check that names what it finds asks this, and the read that follows refuses such a step,
    naming why."""
    try:
        return link_out(root, path)
    except OSError:
        return None


def link_out(root: Path, path: Path) -> Path | None:
    """`outside_link`'s answer, judged step by step through the root's reader, each name from its own metadata and a
    link by its text alone, so nothing it leads to is looked at and a link whose target stays inside the root is no
    such link; a step that does not exist ends the search, since nothing behind it can be read. A step whose metadata
    cannot be read raises the OSError that names it, so a path whose kind could not be examined is never read, nor
    taken for there or not there, as one with no link on its way."""
    reader = tree_reader(root)
    current = root
    for part in path.relative_to(root).parts:
        current = current / part
        try:
            linked = reader.is_link(current)
        except (FileNotFoundError, NotADirectoryError):
            return None
        if linked and reader.leads_out(current):
            return current
    return None


def leaves_root(root: Path, path: Path) -> bool:
    """Whether `path` lies outside `root`, by its text or through a symbolic link or junction on its way that leads out
    of the repository, judged by the root's reader from each link's text, so nothing outside is looked at to decide. A
    symbolic link loop is no such path, nor a link whose metadata or text cannot be read, nor one on the way to a name
    whose metadata cannot be read: the reader refuses each, but not as a way out (`TreeReader.leads_out`), so the read
    that follows refuses it, naming why, rather than a warning reporting it as a link that leads out."""
    return tree_reader(root).leads_out(path)


@dataclass
class Listing:
    """The paths a walk or listing found inside the root, the links it did not follow because they lead out, each
    folder it could not list or entry it could not examine, with the reason, and each folder a walk did not enter
    because it holds another checkout or leads back into a folder the walk is inside, with the reason, which the
    inventory reports."""

    paths: list[Path] = field(default_factory=list)
    outside: list[Path] = field(default_factory=list)
    unread: list[tuple[Path, str]] = field(default_factory=list)
    skipped: list[tuple[Path, str]] = field(default_factory=list)

    def add(self, root: Path, path: Path) -> None:
        (self.outside if leaves_root(root, path) else self.paths).append(path)


def list_directory(root: Path, directory: Path, pattern: str | None = None) -> Listing:
    """The entries of `directory`, or those `pattern` matches as the directory compares names, sorted, never listing or
    naming one through a link that leads out of the root, which goes in `outside`, the directory's own link when it lies
    behind one; raises OSError when the directory cannot be listed. It lists with `file_presence.listed`, which raises
    there, where glob matches nothing."""
    listing = Listing()
    if leaves_root(root, directory):
        listing.outside.append(outside_link(root, directory) or directory)
        return listing
    reader = tree_reader(root)
    for path in reader.listing(directory):
        if pattern is None or reader.matches(path, pattern):
            listing.add(root, path)
    return listing


def regular_files(root: Path, listing: Listing) -> Listing:
    """The entries of a listing a check reads as files: each regular file, and each entry whose stat fails, which may
    be one and whose read reports itself, also kept in `unread` with the reason for the inventory. An entry that is
    something else, a folder or a link to nothing, is no such file."""
    files = Listing(outside=listing.outside, unread=list(listing.unread), skipped=list(listing.skipped))
    for path in listing.paths:
        try:
            if file_at(root, path):
                files.add(root, path)
        except NotAFile:
            continue
        except OSError as error:
            files.add(root, path)
            files.unread.append((path, str(error)))
    return files


def walk_files(
    root: Path,
    base: Path,
    wanted: Callable[[str], bool],
    skipped: frozenset[str] = frozenset(),
    *,
    keep_unexamined: bool = False,
) -> Listing:
    """Every file below `base` whose name `wanted` accepts, outside folders named in `skipped` and nested checkouts,
    in the order of ejryan89-skill-core's folder walk. With `keep_unexamined`, an entry that cannot be examined, which
    may be such a file and whose read reports itself, is kept among the paths too, as regular_files keeps one.

    A folder or wanted file that leads out of the root is neither entered nor read: the link it is, or lies behind when
    `base` does, goes in `outside`. A link that
    stays inside the root is followed, but never back into a folder the walk is inside. A folder that cannot be
    listed, `base` included, an entry that cannot be examined, and a link the reader refuses for another reason than
    leading out, such as a link to itself, go in `unread` with the reason, never read as empty.
    A nested checkout, and a link back into a folder the walk is inside, go in `skipped` with the reason.
    """
    listing = Listing()
    if leaves_root(root, base):
        listing.outside.append(outside_link(root, base) or base)
        return listing
    reader = tree_reader(root)
    walk = reader.search(base, wanted, skipped=skipped, follow=lambda _path: True)
    for entry in walk.not_entered:
        if entry.kind == LINKED:
            # A link entry the walk did not follow: one leading out of the root is the link the inventory warns of,
            # and any other the reader refuses, such as a link to itself, is an entry it cannot examine.
            refused = reader.refusal(entry.path)
            if refused is None or reader.leads_out(entry.path):
                listing.outside.append(entry.path)
            else:
                listing.unread.append((entry.path, f"the entry cannot be examined: {refused}"))
    listing.unread.extend(
        (entry.path, entry.reason) for entry in walk.not_entered if entry.kind in (UNLISTABLE, UNEXAMINED)
    )
    listing.skipped.extend(
        (entry.path, entry.reason) for entry in walk.not_entered if entry.kind in (NESTED_CHECKOUT, LOOP)
    )
    for path in walk.files:
        listing.add(root, path)
    if keep_unexamined:
        for entry in walk.not_entered:
            if entry.kind == UNEXAMINED and wanted(entry.path.name):
                listing.add(root, entry.path)
    return listing


def named_walk(root: Path, names: Collection[str]) -> Listing:
    """Every file below the root a runtime opens as one of `names`, outside the folders ejryan89-skill-core's folder
    walk skips by name (`SKIPPED_FOLDERS`) and nested checkouts, in a stable order, never through a link that leads out
    of the root, which goes in `outside`.

    A file is one of `names` when its folder gives that entry for the name (`opened_name`), as Codex opens AGENTS.md
    in each folder it reads: exactly as spelled where the folder keeps case, and in any case where it folds, so a
    nested `agents.md` there is audited as the AGENTS.md it is. A file link the rule turns away leaves `outside` too,
    so a name no runtime opens draws no finding; the folders and entries the walk could not list or examine stay in
    `unread` whatever their names, as walk_files gives them."""
    folded = {name.casefold() for name in names}
    walk = walk_files(root, root, lambda name: name.casefold() in folded, SKIPPED_FOLDERS)
    walk.paths = [path for path in walk.paths if opened_name(root, path, names)]
    walk.outside = [
        path for path in walk.outside if path.name.casefold() not in folded or opened_name(root, path, names)
    ]
    return walk


def opened_name(root: Path, path: Path, names: Collection[str]) -> str | None:
    """Which of `names` a runtime opening it in `path`'s folder reaches `path` by, as the folder's file system gives
    the entry (`path_keys.opens_as`), or None when it is none of them."""
    return next((name for name in sorted(names) if tree_reader(root).opens_as(path, name)), None)


def as_spelled(root: Path, path: Path) -> Path:
    """`path` as its folder spells the entry a runtime opens by that name, such as agents.md for AGENTS.md where the
    folder folds case, so a finding names a file the repository holds; `path` itself where no entry is found."""
    try:
        entries = tree_reader(root).listing(path.parent)
        return next((entry for entry in entries if tree_reader(root).opens_as(entry, path.name)), path)
    except OSError:
        return path


def named_files(root: Path, *names: str) -> list[Path]:
    """Every file below the root a runtime opens as one of these names, as `named_walk` finds them; the inventory
    reports each link that leads out of the root."""
    return named_walk(root, names).paths


OUTSIDE_LINK = "Link leads out of the repository; the audit does not follow it"


def outside_link_findings(root: Path, listing: Listing) -> list[Finding]:
    """One inventory WARNING per link a walk or listing did not follow; audit() keeps one per path."""
    return [outside_link_finding(root, path) for path in listing.outside]


def unread_findings(root: Path, listing: Listing) -> list[Finding]:
    """One inventory ERROR per folder a walk or listing could not list and entry it could not examine; audit() keeps
    one per path."""
    return [_unreadable_finding(root, path, reason) for path, reason in listing.unread]


SKIPPED_FOLDER = "Folder not audited: "


def skipped_folder_findings(root: Path, listing: Listing) -> list[Finding]:
    """One inventory WARNING per folder a walk of a configuration folder did not enter, a nested checkout or a link
    back into a folder the walk is inside, whose files a runtime may read but the audit does not, so a report with
    nothing found there is told from one that did not look."""
    return [
        Finding("WARNING", "inventory", path.relative_to(root).as_posix(), message=f"{SKIPPED_FOLDER}{reason}")
        for path, reason in listing.skipped
    ]


def outside_link_finding(root: Path, link: Path) -> Finding:
    """The inventory WARNING for a link that leads out of the root, which a walk skips and a read refuses."""
    return Finding("WARNING", "inventory", link.relative_to(root).as_posix(), message=OUTSIDE_LINK)


def content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


MANIFEST_ALLOWED_PATHS: list[str] = [
    ".github/copilot-instructions.md",
    ".github/ai-config-manifest.json",
    ".github/mcp.json",
    ".github/workflows/copilot-setup-steps.yml",
    ".github/workflows/ai-config-parity.yml",
    ".github/workflows/ai-config-parity-pr.yml",
    "AGENTS.md",
    ".mcp.json",
    ".vscode/mcp.json",
    ".codex/config.toml",
    ".agents/skills/*/SKILL.md",
    ".github/skills/*/SKILL.md",
    ".github/agents/*.md",
    ".claude/agents/*.md",
]

# Copilot CLI's built-in agents, from the "Built-in agents" table of its command reference. A custom agent named after
# one is a collision (_copilot_agent_fields).
COPILOT_BUILTIN_AGENTS: frozenset[str] = frozenset(
    {"code-review", "explore", "general-purpose", "research", "rubber-duck", "security-review", "task"}
)
COPILOT_ROLE_BY_SURFACE: dict[str, str] = {
    "copilot_cli": "full_local_host",
    "copilot_app": "full_local_host",
    "cloud_agent": "deferred_remote_worker",
    "code_review": "advisory_evidence_only",
}
VALID_COPILOT_ROLES = set(COPILOT_ROLE_BY_SURFACE.values())


def validate_manifest_path(path_str: str) -> str | None:
    if not path_str:
        return "empty path"
    if "\\" in path_str:
        return f"backslash not allowed in manifest path: {path_str}"
    if re.match(r"^[A-Za-z]:", path_str):
        return f"drive-qualified path not allowed: {path_str}"
    if path_str.startswith("//"):
        return f"UNC path not allowed: {path_str}"
    posix = PurePosixPath(path_str)
    if posix.is_absolute():
        return f"absolute path not allowed: {path_str}"
    if ".." in posix.parts:
        return f"path traversal not allowed: {path_str}"
    if not any(fnmatch.fnmatchcase(path_str, pat) for pat in MANIFEST_ALLOWED_PATHS):
        return f"path not in manifest allowlist: {path_str}"
    if path_str.startswith(".agents/skills/"):
        segments = path_str.split("/")
        if len(segments) != 4:
            return f"skill shim path must have exactly one skill-name segment: {path_str}"
    if path_str.startswith(".github/skills/") and len(path_str.split("/")) != 4:
        return f"skill projection path must have exactly one skill-name segment: {path_str}"
    if path_str.startswith((".github/agents/", ".claude/agents/")) and (
        len(path_str.split("/")) != 3 or not path_str.endswith(".md")
    ):
        return f"agent projection must be a direct Markdown file: {path_str}"
    return None


def has_ownership_marker(content: str) -> bool:
    return OWNERSHIP_MARKER in content


def manifest_mcp_targets(manifest: dict[str, Any]) -> set[str]:
    """Extract the set of MCP targets declared in the manifest."""
    targets: set[str] = set()
    servers = manifest.get("mcp_servers", [])
    if not isinstance(servers, list):
        return targets
    for server in servers:
        if not isinstance(server, dict):
            continue
        server_targets = server.get("targets", [])
        if isinstance(server_targets, list):
            targets.update(t for t in server_targets if isinstance(t, str))
    return targets


def validate_manifest_vocabulary(manifest: dict[str, Any]) -> list[Finding]:
    """Check that manifest runtimes, surfaces, and MCP targets use canonical names."""
    findings: list[Finding] = []
    runtimes = manifest.get("runtimes", [])
    if isinstance(runtimes, list):
        findings.extend(
            Finding(
                severity="ERROR",
                check="vocabulary",
                path=".github/ai-config-manifest.json",
                message=f"Unknown runtime in manifest: '{r}'",
            )
            for r in runtimes
            if isinstance(r, str) and r not in VALID_RUNTIMES
        )
    surfaces = manifest.get("surfaces", [])
    if isinstance(surfaces, list):
        findings.extend(
            Finding(
                severity="ERROR",
                check="vocabulary",
                path=".github/ai-config-manifest.json",
                message=f"Unknown surface in manifest: '{s}'",
            )
            for s in surfaces
            if isinstance(s, str) and s not in VALID_SURFACES
        )
    findings.extend(
        Finding(
            severity="ERROR",
            check="vocabulary",
            path=".github/ai-config-manifest.json",
            message=f"Unknown MCP target in manifest: '{t}'",
        )
        for t in manifest_mcp_targets(manifest)
        if t not in VALID_MCP_TARGETS
    )
    return findings


def is_redirecting_agents_md(content: str) -> bool:
    """Check if AGENTS.md is an adapter that redirects to CLAUDE.md: it names CLAUDE.md and tells the agent to read and
    follow it, or to take it as authoritative."""
    lower = content.lower()
    return "claude.md" in lower and ("read and follow" in lower or "authoritative" in lower)


# ---------------------------------------------------------------------------
# Inventory
# ---------------------------------------------------------------------------

# The project configuration Copilot CLI's pages say it loads beside its instructions, agents, skills, and .github MCP
# servers: its repository settings (the configuration directory reference), its language servers (the LSP servers
# page), its extensions (its changelog), its repository hook files (the hooks reference), and the skills and MCP
# servers of a project .copilot folder (its changelog).
COPILOT_SETTINGS = ".github/copilot/settings.json"
COPILOT_LSP = ".github/lsp.json"
COPILOT_EXTENSIONS = ".github/extensions"
COPILOT_HOOKS = ".github/hooks"
COPILOT_PROJECT_SKILLS = ".copilot/skills"
COPILOT_MCP_CONFIG = ".copilot/mcp-config.json"
COPILOT_SETUP_STEPS = ".github/workflows/copilot-setup-steps.yml"

# Fixed and recursively discovered configuration files. A personal file, CLAUDE.local.md or a settings.local.json, is
# inventoried as any other: committed, it loads for everyone who clones the repository, and absent, it says nothing.
INVENTORY_FILES: list[str] = [
    "CLAUDE.md",
    ".claude/CLAUDE.md",
    "CLAUDE.local.md",
    ".claude/settings.json",
    ".claude/settings.local.json",
    "GEMINI.md",
    "REVIEW.md",
    ".codex/config.toml",
    ".codex/hooks.json",
    ".mcp.json",
    ".github/mcp.json",
    ".vscode/mcp.json",
    COPILOT_MCP_CONFIG,
    COPILOT_LSP,
    ".github/copilot-instructions.md",
    COPILOT_SETTINGS,
    ".github/copilot/settings.local.json",
    COPILOT_SETUP_STEPS,
    ".github/ai-config-manifest.json",
]
RECURSIVE_INVENTORY_NAMES: list[str] = ["AGENTS.md", "AGENTS.override.md"]
# Every name a nested-file check walks the repository for; the inventory's walk reports a link to one that leads out.
NESTED_FILE_NAMES: frozenset[str] = frozenset({*RECURSIVE_INVENTORY_NAMES, ".mcp.json"})
GENERATOR_CANDIDATES: list[str] = [".github/scripts/ai_config.py", "scripts/ai_config.py"]
# The literal declarations a generator's scope is read from, each assigned once at module level.
GENERATOR_TARGETS = frozenset({"TARGET_RUNTIMES", "TARGET_SURFACES", "TARGET_FEATURES"})
# The text a CLAUDE.md's level-two heading opens with when it holds the generated layout's maintenance section.
MAINTAINING_SECTION = re.compile(r"Maintaining[ \t]+AI[ \t]+Agent[ \t]+Config", re.IGNORECASE | re.ASCII)
# Each folder the checks read files or folders in, which read one with a file in its place as holding nothing; the
# inventory reports that file, and a folder it cannot examine. The folders below these report their own.
INVENTORY_FOLDERS: list[str] = [
    ".agents",
    ".claude",
    ".codex",
    ".copilot",
    ".github",
    ".github/copilot",
    ".vscode",
]


# The fixed files a check reads with no finding of its own when it cannot read or decode one, or with only a WARNING:
# the canonical source, which the authority signals, the behavioral checks, and Copilot parity read, CLAUDE.local.md,
# whose length and imports the memory check reads, GEMINI.md and REVIEW.md, whose length the code-review check reads,
# the manifest, the Copilot instructions, and each generator. The inventory reports each of them, every AGENTS.md, and
# every workflow it cannot read as an ERROR, so an audit that skipped the checks reading one is never COMPLIANT.
READ_FILES: list[str] = [
    "CLAUDE.md",
    ".claude/CLAUDE.md",
    "CLAUDE.local.md",
    "GEMINI.md",
    "REVIEW.md",
    ".github/ai-config-manifest.json",
    ".github/copilot-instructions.md",
]
# Where Claude Code's memory page reads a project's CLAUDE.md: the root, or .claude/CLAUDE.md.
CLAUDE_MD_FILES: tuple[str, ...] = ("CLAUDE.md", ".claude/CLAUDE.md")
# The file the memory page has Claude Code read as the project's instructions when no CLAUDE.md is present, from
# CLAUDE_AGENTS_MD_SINCE on, and while no CLAUDE_LOCAL_MD is.
CLAUDE_AGENTS_MD = "AGENTS.md"
CLAUDE_LOCAL_MD = "CLAUDE.local.md"
CLAUDE_AGENTS_MD_SINCE = "v2.1.277"


def check_inventory(root: Path) -> list[Finding]:
    walk = named_walk(root, NESTED_FILE_NAMES)
    return _one_unread_error_per_path(
        [
            *_inventory_unreadable(root, [root / rel for rel in (*READ_FILES, *GENERATOR_CANDIDATES)]),
            *_inventory_fixed_files(root),
            *_inventory_folders(root),
            *_inventory_recursive_files(root, walk),
            *_inventory_skill_directories(root),
            *_inventory_agent_directories(root),
            *_inventory_claude_rules(root),
            *_inventory_codex_folders(root),
            *_inventory_copilot_folders(root),
            *_inventory_path_instructions(root),
            *_inventory_generator_scripts(root),
            *_inventory_parity_workflows(root),
            # Every folder below the root the repository walk could not list, and every entry it could not examine,
            # which a nested-file check skips; last, so a folder a reporter above names keeps that one's reason.
            *unread_findings(root, walk),
        ]
    )


def _inventory_finding(path: str, message: str) -> Finding:
    return Finding(severity="INFO", check="inventory", path=path, message=message)


def _inventory_unreadable(root: Path, paths: list[Path], *, read: bool = True) -> list[Finding]:
    """An ERROR for each of these files that is there but cannot be read or decoded, or, without `read`, examined:
    one whose stat fails, or a folder or anything else in a file's place, is not taken for no file."""
    findings: list[Finding] = []
    for path in paths:
        try:
            if file_at(root, path) and read:
                read_text(root, path)
        except (OSError, UnicodeError) as error:
            findings.append(_unreadable_finding(root, path, error))
    return findings


UNREAD = "Could not read, so the checks that read it did not run: "
# The start of the parity ERROR for a generated artifact that is there but cannot be read, before the reason.
UNREADABLE_ARTIFACT = "Generated artifact exists but could not be read: "
# The start of the authority WARNING for a manifest that is there but cannot be read or parsed, before the reason.
MALFORMED_MANIFEST = "Manifest exists but is malformed: "


def _unreadable_finding(root: Path, path: Path, error: Exception | str) -> Finding:
    """The inventory ERROR for a file or folder a check reads that is there but cannot be read, examined, or listed."""
    return Finding("ERROR", "inventory", path.relative_to(root).as_posix(), message=f"{UNREAD}{error}")


def _below_any(path: str | None, message: str, unread: dict[str, set[str]]) -> bool:
    """Whether the repository-relative `path` lies strictly below a folder in `unread` reported with this same
    `message`: the folder's own failure, naming the folder, which every path below it meets when its metadata cannot
    be read. A path below a folder that cannot be listed, or whose entries the walk cannot examine, is kept: it fails
    for a reason of its own, or the walk and the reader word one failure differently, and a finding carries no cause to
    match beyond its message."""
    return path is not None and any(
        message in messages and posix_within(path, folder, strict=True) for folder, messages in unread.items()
    )


def _one_unread_error_per_path(findings: list[Finding]) -> list[Finding]:
    """The findings with each path that could not be read, examined, or listed reported once, by the first reporter,
    though several listings or checks meet it, and none below a folder reported with the same failure: the reader
    examines each folder on a path's way, so a folder whose metadata cannot be read fails every path below it with
    the folder's own error, which the folder's ERROR names."""
    unread: dict[str, set[str]] = {}
    for finding in findings:
        if finding.severity == "ERROR" and finding.message.startswith((UNREAD, UNLISTED)) and finding.path:
            unread.setdefault(finding.path, set()).add(finding.message)
    seen: set[str | None] = set()
    kept: list[Finding] = []
    for finding in findings:
        if finding.severity == "ERROR" and finding.message.startswith((UNREAD, UNLISTED)):
            if finding.path in seen or _below_any(finding.path, finding.message, unread):
                continue
            seen.add(finding.path)
        kept.append(finding)
    return kept


def _inventory_fixed_files(root: Path) -> list[Finding]:
    return _fixed_files(root, INVENTORY_FILES, "Found {}")


def _fixed_files(root: Path, rel_paths: list[str], found: str) -> list[Finding]:
    """An INFO for each of these files found, or, in its place, the WARNING for the link that leads out of the root on
    the way to it, which every read of the file refuses."""
    findings: list[Finding] = []
    for rel_path in rel_paths:
        link = outside_link(root, root / rel_path)
        if link is not None:
            findings.append(outside_link_finding(root, link))
            continue
        try:
            if file_at(root, root / rel_path):
                findings.append(_inventory_finding(rel_path, found.format(rel_path)))
        except OSError as error:
            findings.append(_unreadable_finding(root, root / rel_path, error))
    return findings


def _inventory_folders(root: Path) -> list[Finding]:
    """An ERROR for each of INVENTORY_FOLDERS that cannot be examined or has a file in its place."""
    findings: list[Finding] = []
    for rel in INVENTORY_FOLDERS:
        try:
            folder_at(root, root / rel)
        except OSError as error:
            findings.append(_unreadable_finding(root, root / rel, error))
    return findings


def _inventory_recursive_files(root: Path, walk: Listing) -> list[Finding]:
    """Each nested instruction file the repository walk found, an ERROR for each file it found that cannot be
    examined, or, for an AGENTS.md, read, and each directory or nested-file link that leads out of the repository,
    which the nested-file checks' walks do not follow either."""
    opened = {path: opened_name(root, path, NESTED_FILE_NAMES) for path in walk.paths}
    found = [
        _inventory_finding(rel, f"Found {rel}")
        for name in RECURSIVE_INVENTORY_NAMES
        for rel in (path.relative_to(root).as_posix() for path in walk.paths if opened[path] == name)
    ]
    # The root's own instruction files, which the walk passes by when a folder or anything else stands in a file's
    # place: examined here, so such a thing is reported as CLAUDE.md's is and never taken for no file.
    at_root = {opened[path] for path in walk.paths if path.parent == root}
    passed_by = [root / name for name in RECURSIVE_INVENTORY_NAMES if name not in at_root]
    unreadable = [
        *_inventory_unreadable(root, [path for path in walk.paths if opened[path] == "AGENTS.md"]),
        *_inventory_unreadable(root, [path for path in walk.paths if opened[path] != "AGENTS.md"], read=False),
        *_inventory_unreadable(root, passed_by, read=False),
    ]
    return [*unreadable, *found, *outside_link_findings(root, walk)]


def skill_files(root: Path, directory: Path) -> Listing:
    """`<directory>/<name>/SKILL.md` for each folder directly in `directory`, as `glob("*/SKILL.md")` finds them, but
    never through a link that leads out of the root. A directory that cannot be listed, and a SKILL.md whose stat
    fails or with something else in its place, go in `unread`; one whose stat fails is kept too, as regular_files
    keeps one."""
    try:
        folders = list_directory(root, directory)
    except OSError as error:
        return Listing(unread=[(directory, str(error))])
    listing = Listing(outside=folders.outside)
    for folder in folders.paths:
        skill = folder / "SKILL.md"
        try:
            if file_at(root, skill):
                listing.add(root, skill)
        except NotAFile as error:
            listing.unread.append((skill, str(error)))
        except OSError as error:
            listing.add(root, skill)
            listing.unread.append((skill, str(error)))
    return listing


def _inventory_skill_directories(root: Path) -> list[Finding]:
    """The skills in each skill folder, and an ERROR for a folder, or a skill's SKILL.md, that cannot be examined or
    listed, or holds the wrong kind."""
    findings: list[Finding] = []
    for skill_dir in (".claude/skills", ".agents/skills", ".github/skills", COPILOT_PROJECT_SKILLS):
        d = root / skill_dir
        try:
            if not folder_at(root, d):
                continue
        except OSError as error:
            findings.append(_unreadable_finding(root, d, error))
            continue
        listing = skill_files(root, d)
        skills = [p.parent.name for p in listing.paths]
        if skills:
            findings.append(_inventory_finding(skill_dir, f"Skills found: {listed_names(sorted(skills), line=str)}"))
        findings.extend(outside_link_findings(root, listing))
        findings.extend(unread_findings(root, listing))
    return findings


def _inventory_agent_directories(root: Path) -> list[Finding]:
    """The custom agent files in each agent folder, and an ERROR for a folder, or an entry in it, that cannot be
    examined or listed, or a file in the folder's place."""
    findings: list[Finding] = []
    for agent_dir in (".github/agents", ".claude/agents"):
        d = root / agent_dir
        try:
            listing = agent_files(root, d)
        except OSError as error:
            findings.append(_unreadable_finding(root, d, error))
            continue
        agents = [p.relative_to(d).as_posix() for p in listing.paths]
        if agents:
            findings.append(
                _inventory_finding(agent_dir, f"Custom agent files found: {listed_names(sorted(agents), line=str)}")
            )
        findings.extend(outside_link_findings(root, listing))
        findings.extend(unread_findings(root, listing))
        findings.extend(skipped_folder_findings(root, listing))
    return findings


def _inventory_claude_rules(root: Path) -> list[Finding]:
    """Claude Code's rules, every Markdown file below .claude/rules; the rule check reports a link this walk skips."""
    base = root / ".claude/rules"
    try:
        if not folder_at(root, base):
            return []
    except OSError as error:
        return [_unreadable_finding(root, base, error)]  # _claude_rules leaves a folder it cannot read to this ERROR
    walk = walk_files(root, base, _is_markdown)
    rules = sorted(path.relative_to(base).as_posix() for path in walk.paths)
    found = [_inventory_finding(".claude/rules", f"Rules found: {listed_names(rules, line=str)}")] if rules else []
    return [*found, *unread_findings(root, walk), *skipped_folder_findings(root, walk)]


def _inventory_copilot_folders(root: Path) -> list[Finding]:
    """Copilot CLI's repository hook files, the `.json` files directly in .github/hooks its hooks reference names, and
    its project extensions, each entry directly in .github/extensions, which its changelog names; and an ERROR for
    either folder that cannot be examined or listed, or has a file in its place, and for each entry in it that cannot
    be examined."""
    findings: list[Finding] = []
    for folder, kind in ((COPILOT_HOOKS, "Copilot hook files"), (COPILOT_EXTENSIONS, "Copilot extensions")):
        try:
            if folder == COPILOT_HOOKS:
                listing = _folder_files(root, folder, "*.json")
            elif folder_at(root, root / folder):
                listing = list_directory(root, root / folder)
            else:
                continue
        except OSError as error:
            findings.append(_unreadable_finding(root, root / folder, error))
            continue
        names = [path.name for path in listing.paths]
        if names:
            findings.append(_inventory_finding(folder, f"{kind} found: {listed_names(names, line=str)}"))
        findings.extend(outside_link_findings(root, listing))
        findings.extend(unread_findings(root, listing))
    return findings


def _inventory_codex_folders(root: Path) -> list[Finding]:
    """Codex's custom agents and rules, the files directly in .codex/agents and .codex/rules its pages describe, and
    an ERROR for either folder that cannot be examined or listed, or has a file in its place, and for each entry in it
    that cannot be examined, which the Codex checks leave to it; the Codex checks report a link either listing skips."""
    findings: list[Finding] = []
    for folder, pattern, kind in ((".codex/agents", "*.toml", "Custom agents"), (".codex/rules", "*.rules", "Rules")):
        try:
            listing = _folder_files(root, folder, pattern)
        except OSError as error:
            findings.append(_unreadable_finding(root, root / folder, error))
            continue
        names = [path.name for path in listing.paths]
        if names:
            findings.append(_inventory_finding(folder, f"{kind} found: {listed_names(names, line=str)}"))
        findings.extend(unread_findings(root, listing))
    return findings


def _is_markdown(name: str) -> bool:
    return name.endswith(".md")


def _inventory_path_instructions(root: Path) -> list[Finding]:
    """Path-specific Copilot instructions."""
    instructions_dir = root / ".github/instructions"
    try:
        if not folder_at(root, instructions_dir):
            return []
    except OSError as error:
        return [_unreadable_finding(root, instructions_dir, error)]
    walk = walk_files(root, instructions_dir, _is_path_instructions)
    findings = [*outside_link_findings(root, walk), *unread_findings(root, walk), *skipped_folder_findings(root, walk)]
    if walk.paths:
        findings.insert(
            0, _inventory_finding(".github/instructions", f"{len(walk.paths)} path-specific instruction file(s)")
        )
    return findings


def _is_path_instructions(name: str) -> bool:
    return name.endswith(".instructions.md")


def _inventory_generator_scripts(root: Path) -> list[Finding]:
    return _fixed_files(root, GENERATOR_CANDIDATES, "Generator script found: {}")


def _inventory_parity_workflows(root: Path) -> list[Finding]:
    """Workflows under .github/workflows that name ai-config or ai_config, and an ERROR for each one that cannot be
    read, which the CI parity signal cannot read either."""
    workflows_dir = root / ".github/workflows"
    try:
        if not folder_at(root, workflows_dir):
            return []
        listings = [list_directory(root, workflows_dir, pattern) for pattern in ("*.yml", "*.yaml")]
    except OSError as error:
        return [_unreadable_finding(root, workflows_dir, error)]  # _has_ci_parity_workflow leaves it to this ERROR
    findings: list[Finding] = []
    for listing in listings:
        # A folder the listing found by a workflow's name is no workflow; an entry it cannot examine is reported.
        workflows = regular_files(root, listing)
        findings.extend(_inventory_unreadable(root, workflows.paths))
        for wf in workflows.paths:
            wf_content = read_text_or_none(root, wf)
            if wf_content is not None and ("ai-config" in wf_content.lower() or "ai_config" in wf_content.lower()):
                rel = wf.relative_to(root).as_posix()
                findings.append(_inventory_finding(rel, "AI config parity workflow found"))
        findings.extend(outside_link_findings(root, listing))
    return findings


# ---------------------------------------------------------------------------
# Copilot skills, agents, projections, and roles
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Nested:
    """A value that is neither text nor a list of text: a nested mapping, such as the Agent Skills specification's
    metadata, or a list of mappings, both accepted unread, or a list reported as unreadable."""


NESTED = Nested()


class Unset(str):
    """The empty text of a key with no value or YAML's null, which YAML reads as unset, told apart from one written as
    `""`."""


class NotText(str):
    """The text of a value YAML does not read as text, kept as written, and why: a form the shared reader refuses, or
    a plain scalar a YAML reader may resolve to another type."""

    reason: str

    def __new__(cls, written: str, reason: str) -> NotText:
        value = super().__new__(cls, written)
        value.reason = reason
        return value


UNSET = Unset()
# What a plain scalar is when it is no text, by the spellings YAML 1.1 and 1.2 give each type beside null, since
# readers differ in the version they follow.
YAML_BOOLEANS = ("true", "false", "yes", "no", "on", "off", "y", "n")
PLAIN_TYPES = {
    "a boolean": re.compile("|".join(f"{word}|{word.capitalize()}|{word.upper()}" for word in YAML_BOOLEANS)),
    "a number": re.compile(
        r"[-+]?(?:0b[01_]+|0o[0-7_]+|0x[0-9a-fA-F_]+"
        r"|[0-9][0-9_]*+(?:(?::[0-5]?[0-9])+(?:\.[0-9_]*)?|(?:\.[0-9_]*)?(?:[eE][-+]?[0-9]+)?)"
        r"|\.[0-9][0-9_]*(?:[eE][-+]?[0-9]+)?|\.(?:inf|Inf|INF))|\.(?:nan|NaN|NAN)"
    ),
    "a date": re.compile(
        r"[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}"
        r"(?:(?:[Tt]|[ \t]+)[0-9]{1,2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]*)?"
        r"(?:[ \t]*(?:Z|[-+][0-9]{1,2}(?::?[0-9]{2})?))?)?"
    ),
}
FrontmatterValue = str | list[str] | Nested
UNREADABLE_ENTRY = "Frontmatter must use key: value entries, block scalars, block lists, or nested mappings"
# A frontmatter entry's line: its key, a colon, and its value without the spaces and tabs around it. The value is read
# greedily to its last character other than a space or a tab, and the spaces before it are taken possessively, so a run
# of them inside or around the value is read once; a lazy value, tried one character longer at a time, read the rest of
# the run again at each step.
FRONTMATTER_ENTRY = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*):[ \t]*+((?:.*[^ \t\n])?)[ \t]*$")


# The line walk is kept beside ejryan89-skill-core's frontmatter.py by decision
# (https://github.com/EJRyan89/coding-agent-skills/issues/27#issuecomment-6022293710): this audit is a lint policy that
# reports each frontmatter problem at its line number, which the shared reader does not give. The walk finds each
# entry's lines and hands quoted values, lists, continued scalars, and block scalars to the shared reader, so both read
# them alike. What the walk still reads itself: a one-line plain value, kept as written even where YAML would refuse
# it (references/known-limitations.md), a NotText then saying why, and the two block scalar shapes the shared reader
# refuses rather than guess at for the deployer (an explicit indentation indicator, and a folded scalar with
# more-indented lines), which are valid YAML a repository's skills and agents may use.
def _frontmatter(root: Path, path: Path) -> tuple[dict[str, FrontmatterValue], list[Finding]]:
    """Read YAML frontmatter line by line without executing or loading YAML tags.

    A one-line plain value is kept as written, without the trailing comment YAML ends it at, as a NotText where YAML
    does not read it as text. A block scalar (| or >),
    a quoted value, a list, or a scalar continued on indented lines is read by ejryan89-skill-core's reader, a block
    scalar it refuses is read here as YAML reads it, and a nested mapping is accepted without reading its entries.
    """
    rel = path.as_posix()
    try:
        # As written, without read_text's normalized line endings, so a lone carriage return reaches document_lines.
        text = read_bytes(root, path).decode("utf-8-sig")
    except (OSError, UnicodeError) as error:
        return {}, [Finding("ERROR", "copilot-config", rel, message=f"Could not read: {error}")]
    # A delimiter is judged as ejryan89-skill-core's reader and YAML judge one: `---` and spaces or tabs alone; and a
    # frontmatter line a lone carriage return ends, which Codex reads as no break, is refused as that reader refuses it.
    try:
        lines = document_lines(text)
        if not lines or not is_delimiter(lines[0], 1):
            return {}, [Finding("ERROR", "copilot-config", rel, message="Missing YAML frontmatter")]
        end = next((index for index in range(1, len(lines)) if is_delimiter(lines[index], index + 1)), None)
    except FrontmatterError as error:
        return {}, [Finding("ERROR", "copilot-config", rel, message=f"Invalid YAML frontmatter: {error}")]
    if end is None:
        return {}, [Finding("ERROR", "copilot-config", rel, message="Unterminated YAML frontmatter")]
    values: dict[str, FrontmatterValue] = {}
    findings: list[Finding] = []
    index = 1
    while index < end:
        line = lines[index]
        index += 1
        number = index
        # YAML's blanks are a space and a tab: a line of them alone is blank, a line whose `#` follows them alone is a
        # comment, and a line holding U+00A0 or another character str.strip takes off is text.
        if not line.strip(BLANKS) or line.lstrip(BLANKS).startswith("#"):
            continue
        match = FRONTMATTER_ENTRY.match(line)
        if not match:
            findings.append(Finding("ERROR", "copilot-config", rel, number, UNREADABLE_ENTRY))
            continue
        key, written = match.groups()
        inline = _without_comment(written)
        value: FrontmatterValue
        header = BLOCK_SCALAR_HEADER.fullmatch(inline)
        if header:
            body = _block_scalar_lines(lines[index:end], header)
            value = _block_scalar(key, inline, body, header)
        else:
            body = _entry_lines(lines[index:end], listed=not inline)
            value, problem = _entry_value(key, inline, body, written)
            if problem:
                offset, message = problem
                findings.append(Finding("ERROR", "copilot-config", rel, number + offset, message))
        index += len(body)
        if key in values:
            findings.append(Finding("ERROR", "copilot-config", rel, number, f"Duplicate frontmatter key '{key}'"))
        values[key] = value
    return values, findings


def _without_comment(inline: str) -> str:
    """An entry's inline text without the comment YAML ends a plain value or a block scalar header at: a # at its start
    or after a space. A quoted value or flow list keeps it, for ejryan89-skill-core's reader, which knows where they
    close."""
    if inline.startswith("#"):
        return ""
    if inline.startswith(('"', "'", "[")):
        return inline
    return COMMENT.sub("", inline)


def _entry_lines(lines: list[str], listed: bool) -> list[str]:
    """The lines after a key that belong to its value: indented lines, and list items at the key's own indentation
    when the key has no inline value, with the blank and comment lines between them."""
    count = 0
    for position, line in enumerate(lines, start=1):
        if line.startswith((" ", "\t")) or (listed and line.startswith("-")):
            count = position
        elif line.strip(BLANKS) and not line.startswith("#"):
            break
    return lines[:count]


def _indentation(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _entry_value(
    key: str, inline: str, body: list[str], commented: str
) -> tuple[FrontmatterValue, tuple[int, str] | None]:
    """An entry's value, and the offset from its key line and the message of the problem that makes it an ERROR.
    `commented` is its inline text with any comment after it, which ends a plain value, so lines after one are refused
    as YAML refuses them."""
    content = [
        (offset, line)
        for offset, line in enumerate(body, start=1)
        if line.strip(BLANKS) and not line.lstrip(BLANKS).startswith("#")
    ]
    written = [text for text in (inline, *(line for _, line in content)) if text]
    if not written or (len(written) == 1 and is_null(written[0])):
        return UNSET, None
    if not content and inline[0] not in "\"'[":
        try:
            return _resolved(inline, _shared_value(key, inline, [])), None
        except FrontmatterError as error:
            return NotText(inline, str(error)), None
    if not inline:
        first = content[0][1]
        indent = _indentation(first)
        if SEQUENCE_ITEM.match(first.strip(BLANKS)):
            for offset, line in content:
                if _indentation(line) < indent or (
                    _indentation(line) == indent and not SEQUENCE_ITEM.match(line.strip(BLANKS))
                ):
                    return NESTED, (offset, UNREADABLE_ENTRY)
            if any(
                _indentation(line) > indent or NESTED_KEY.match(line.strip(BLANKS)[1:].strip(BLANKS))
                for _, line in content
            ):
                return NESTED, None
        elif NESTED_KEY.match(first.strip(BLANKS)):
            stray = next((offset for offset, line in content if _indentation(line) < indent), None)
            return NESTED, (stray, UNREADABLE_ENTRY) if stray else None
    try:
        value = _shared_value(key, commented, [line for _, line in content])
    except FrontmatterError as error:
        if inline.startswith("[") and not content:
            # Kept as text, as Claude Code reads an argument-hint such as [pr-number] [priority].
            return NotText(inline, str(error)), None
        problem = (0, f"Frontmatter entry cannot be read as YAML: {error}")
        return (NotText(inline, str(error)) if inline else NESTED), problem
    return _resolved(written[0], value), None


def _shared_value(key: str, inline: str, lines: list[str]) -> str | list[str] | None:
    """An entry's value as ejryan89-skill-core's reader gives it, a character YAML forbids refused here, since that
    reader would name the line by its place in the entry."""
    for line in (inline, *lines):
        if found := non_printable(line):
            raise FrontmatterError(f"{key}: a line holds U+{ord(found):04X}, which YAML forbids")
    return Frontmatter([f"{key}: {inline}", *lines]).value(key)


def _resolved(first: str, value: str | list[str] | None) -> str | list[str]:
    """An entry's value, whose first written line is `first`, as a NotText where it is a plain scalar a YAML reader may
    resolve to another type. A quoted scalar is text whatever it holds."""
    if value is None:
        return UNSET
    if isinstance(value, list) or first.strip(BLANKS).startswith(('"', "'")):
        return value
    kind = next((kind for kind, spelled in PLAIN_TYPES.items() if spelled.fullmatch(value)), None)
    return value if kind is None else NotText(value, f"a YAML reader may read it as {kind}")


# A block scalar header: | (literal) or > (folded), then a chomping and an indentation indicator in either order.
BLOCK_SCALAR_HEADER = re.compile(
    r"(?P<style>[|>])(?:(?P<chomp>[+-])?(?P<indent>[1-9])?|(?P<indent2>[1-9])(?P<chomp2>[+-]))"
)


INT_PARSE_ALLOWED = {
    "_block_scalar_indent": "the pattern takes one digit from 1 to 9",
}


def _block_scalar_indent(lines: list[str], header: re.Match[str]) -> int:
    """The block's content indentation: the indicator's, or the first non-blank line's."""
    explicit = header.group("indent") or header.group("indent2")
    if explicit:
        return int(explicit)
    for line in lines:
        if line.strip(BLANKS):
            return len(line) - len(line.lstrip(" "))
    return 0


def _block_scalar_lines(lines: list[str], header: re.Match[str]) -> list[str]:
    """The lines a block scalar spans: blank lines and lines indented at least as far as its content."""
    indent = _block_scalar_indent(lines, header)
    body: list[str] = []
    if indent == 0:
        return body
    for line in lines:
        if line.strip(BLANKS) and not line.startswith(" " * indent):
            break
        body.append(line)
    return body


def _block_scalar(key: str, inline: str, body: list[str], header: re.Match[str]) -> str:
    """A block scalar's value: ejryan89-skill-core's reading, or this module's for a shape ejryan89-skill-core
    refuses."""
    try:
        value = Frontmatter([f"{key}: {inline}", *body]).value(key)
    except FrontmatterError:
        return _block_scalar_value(body, header)
    return value if isinstance(value, str) else ""


def _block_scalar_value(body: list[str], header: re.Match[str]) -> str:
    """The value YAML gives a block scalar, with its chomping applied."""
    indent = _block_scalar_indent(body, header)
    content = [line[indent:] if line.strip(BLANKS) else "" for line in body]
    trailing = len(content)
    while trailing and not content[trailing - 1]:
        trailing -= 1
    text = "\n".join(content[:trailing]) if header.group("style") == "|" else _fold(content[:trailing])
    chomp = header.group("chomp") or header.group("chomp2")
    if not text or chomp == "-":
        return text
    if chomp == "+":
        return text + "\n" * (len(content) - trailing + 1)
    return text + "\n"


def _fold(content: list[str]) -> str:
    """Folded style: a break between two lines of text becomes a space, each blank line a newline, and the breaks
    around a more-indented line are kept."""
    text = ""
    previous: str | None = None
    blank = 0
    for line in content:
        if not line:
            blank += 1
            continue
        if previous is None:
            text += "\n" * blank
        elif previous.startswith((" ", "\t")) or line.startswith((" ", "\t")):
            text += "\n" * (blank + 1)
        else:
            text += "\n" * blank if blank else " "
        text += line
        previous = line
        blank = 0
    return text


def _text(values: dict[str, FrontmatterValue], key: str) -> str:
    """A key's value when it is text, and an empty string when it is absent, a list, or a nested mapping."""
    value = values.get(key)
    return value if isinstance(value, str) else ""


def _is_tool_list(tools: FrontmatterValue) -> bool:
    """A list of non-empty names, empty to disable every tool, or text other than a flow list the reader could not
    read."""
    if isinstance(tools, list):
        return all(tools)
    return isinstance(tools, str) and not tools.startswith("[")


def _agent_id(agents: Path, path: Path) -> str:
    """Copilot's ID for the custom agent at `path` below the agents folder `agents`. Its custom-agents page: the file
    name without its .agent.md or .md extension, and for a file in a subfolder the folder names before it, the
    separator replaced with '--', so agents/team/reviewer.agent.md is team--reviewer."""
    *folders, name = path.relative_to(agents).parts
    return "--".join([*folders, name[:-9] if name.endswith(".agent.md") else name[:-3]])


def agent_files(root: Path, agents: Path) -> Listing:
    """The files below an agents folder, in its subfolders too, since Copilot CLI and Claude Code read both folders'
    agents recursively, never through a link that leads out of the root, an entry that cannot be examined kept too, as
    regular_files keeps one; raises OSError when the folder cannot be examined, or a file is in its place."""
    if not folder_at(root, agents):
        return Listing()
    return regular_files(root, walk_files(root, agents, lambda _name: True, keep_unexamined=True))


def _validate_skill(path: Path, root: Path) -> list[Finding]:
    rel = path.relative_to(root).as_posix()
    values, findings = _frontmatter(root, path)
    for finding in findings:
        finding.path = rel
    name = values.get("name", "")
    if not name:
        findings.append(Finding("ERROR", "copilot-skill", rel, message="Skill frontmatter requires name"))
    elif not isinstance(name, str) or not NAME_PATTERN.fullmatch(name):
        # Copilot's add-skills page: the name must be lowercase with hyphens, and typically, not necessarily, matches
        # its directory; Codex's rule that it match is _codex_skill_rules'.
        findings.append(Finding("ERROR", "copilot-skill", rel, message="Skill name must be lowercase hyphenated"))
    if not _text(values, "description").strip():
        findings.append(Finding("ERROR", "copilot-skill", rel, message="Skill frontmatter requires description"))
    if values.get("allowed-tools") in ("", []):
        findings.append(Finding("ERROR", "copilot-skill", rel, message="allowed-tools must not be empty"))
    # A skill takes no agent ID: GitHub's code review page recommends a review-focused skill directory name such as
    # code-review, so only a custom agent can collide with a built-in agent (_copilot_agent_fields).
    return findings


def _validate_agent(path: Path, root: Path, agents: Path) -> list[Finding]:
    rel = path.relative_to(root).as_posix()
    findings: list[Finding] = []
    if not (path.name.endswith(".agent.md") or path.suffix == ".md"):
        return [Finding("ERROR", "copilot-agent", rel, message="Custom agent filenames must end in .md or .agent.md")]
    agent_id = _agent_id(agents, path)
    if not agent_id or not re.fullmatch(r"[A-Za-z0-9._-]+", agent_id):
        findings.append(
            Finding(
                "ERROR",
                "copilot-agent",
                rel,
                message=f"Custom agent ID '{agent_id}', which Copilot takes from the file's path, holds characters "
                "other than letters, digits, '.', '_', and '-'",
            )
        )
    values, frontmatter_findings = _frontmatter(root, path)
    for finding in frontmatter_findings:
        finding.path = rel
    findings.extend(frontmatter_findings)
    if not _text(values, "description").strip():
        findings.append(Finding("ERROR", "copilot-agent", rel, message="Agent frontmatter requires description"))
    return [*findings, *_copilot_agent_fields(rel, agent_id, values)]


def _copilot_agent_fields(rel: str, agent_id: str, values: dict[str, FrontmatterValue]) -> list[Finding]:
    """The fields of a custom agent Copilot reads, whose ID is `agent_id`, beside the description each runtime
    requires: its target, switches, tools, and model policy, and a name its built-in agents take."""
    findings: list[Finding] = []
    if "target" in values and _text(values, "target") not in {"vscode", "github-copilot"}:
        findings.append(Finding("ERROR", "copilot-agent", rel, message="target must be 'vscode' or 'github-copilot'"))
    findings.extend(
        Finding("ERROR", "copilot-agent", rel, message=f"{key} must be a boolean")
        for key in ("include-custom-instructions", "infer", "disable-model-invocation", "user-invocable")
        if key in values and _text(values, key) not in {"true", "false"}
    )
    # GitHub's custom-agents reference: an unset tools enables every tool and an empty list disables every tool. An
    # empty value says neither: YAML reads it as unset, so it enables every tool its author may have meant to remove.
    tools = values.get("tools")
    if tools == "":
        findings.append(
            Finding(
                "ERROR",
                "copilot-agent",
                rel,
                message="tools must not be empty; write [] to disable every tool, or omit tools to enable every tool",
            )
        )
    elif tools is not None and not _is_tool_list(tools):
        findings.append(
            Finding(
                "ERROR", "copilot-agent", rel, message="tools must be a list of tool names or a comma-separated string"
            )
        )
    if "modelPolicy" in values and _text(values, "modelPolicy") not in {"preferred", "required"}:
        findings.append(Finding("ERROR", "copilot-agent", rel, message="modelPolicy must be 'preferred' or 'required'"))
    # The command reference: a custom agent's name is its name field, else its ID. Copilot CLI's changelog: a custom
    # agent sharing a built-in agent's name is not offered to the model, since delegating to that name always runs
    # the built-in agent. Copilot CLI compares the names in their own case.
    name = _text(values, "name").strip() or agent_id
    if name in COPILOT_BUILTIN_AGENTS:
        findings.append(Finding("ERROR", "collision", rel, message=_builtin_agent_collision(name)))
    return findings


def _builtin_agent_collision(name: str) -> str:
    return (
        f"Custom agent '{name}' takes the name of a Copilot CLI built-in agent, which delegating to '{name}' always "
        "runs, so Copilot CLI never offers this agent to the model; rename it"
    )


def manifest_name(root: Path, path: Path) -> str:
    """The path the manifest records a Copilot projection under: a `.github/skills` skill's main file as the runtime
    opens it, `SKILL.md`, which is this file in any case where its folder folds case, and any other file as it is
    spelled on disk. Every lookup of a found projection among the manifest's artifacts goes through it."""
    skill = path.parent.parent == root / ".github/skills" and tree_reader(root).opens_as(path, SKILL_FILE)
    return (path.with_name(SKILL_FILE) if skill else path).relative_to(root).as_posix()


def _provenance(root: Path, path: Path, kind: str, manifest_paths: set[str]) -> list[Finding]:
    """A marker-bearing Copilot projection must be owned by the manifest, looked up under manifest_name.

    The converse, a manifest-owned projection without the marker, is check_ownership's finding. An unreadable file is
    skipped: it is an ERROR from its frontmatter check, and from parity when the manifest owns it.
    """
    rel = path.relative_to(root).as_posix()
    content = read_text_or_none(root, path)
    if content is None or not has_ownership_marker(content) or manifest_name(root, path) in manifest_paths:
        return []
    return [
        Finding("ERROR", "provenance", rel, message=f"Generated Copilot {kind} projection is not owned by the manifest")
    ]


def skill_walk(root: Path, directory: Path) -> Listing:
    """Each skill main file below a skills folder, as walk_files finds it, with the links that lead out of the root.

    A file directly in a skill's folder is its SKILL.md as the folder compares names (`TreeReader.opens_as`), the file a
    runtime opens by that name, so any case where the folder folds case; one deeper is taken only as spelled
    `SKILL.md`, since no runtime opens it as a skill's main file, so a lowercase `skill.md` template is never audited.
    A file link the rule turns away leaves `outside` too, so a name no runtime opens draws no finding; the folders
    and entries the walk could not list or examine stay in `unread` whatever their names, as walk_files gives them.
    """
    walk = walk_files(root, directory, lambda name: name.casefold() == SKILL_FILE.casefold())

    def taken(path: Path) -> bool:
        return (
            tree_reader(root).opens_as(path, SKILL_FILE) if path.parent.parent == directory else path.name == SKILL_FILE
        )

    walk.paths = [path for path in walk.paths if taken(path)]
    walk.outside = [path for path in walk.outside if path.name.casefold() != SKILL_FILE.casefold() or taken(path)]
    return walk


def check_copilot_configuration(root: Path, manifest: dict[str, Any], *, scheme: bool = True) -> list[Finding]:
    """Statically validate Copilot-discovered repository skills and agents; with `scheme`, where the generator scheme is
    the authority, also that each marker-bearing projection is the manifest's."""
    findings: list[Finding] = []
    manifest_paths = {
        artifact["path"]
        for artifact in manifest.get("artifacts", [])
        if isinstance(artifact, dict) and isinstance(artifact.get("path"), str)
    }
    for skill_dir in (".github/skills", ".claude/skills", ".agents/skills", COPILOT_PROJECT_SKILLS):
        directory = root / skill_dir
        try:
            if not folder_at(root, directory):
                continue
        except OSError as error:
            findings.append(_unlistable_finding(skill_dir, error))
            continue
        walk = skill_walk(root, directory)
        findings.extend(outside_link_findings(root, walk))
        # A folder below it the walk cannot list, which the repository walk skips by its name or reports too.
        findings.extend(
            Finding("ERROR", "copilot-config", path.relative_to(root).as_posix(), message=f"{UNREAD}{reason}")
            for path, reason in walk.unread
        )
        # A skill in a nested checkout, which the inventory's one-level listing names but this walk does not enter.
        findings.extend(skipped_folder_findings(root, walk))
        for path in sorted(walk.paths):
            findings.extend(_validate_skill(path, root))
            if skill_dir == ".github/skills":
                findings.extend(_provenance(root, path, "skill", manifest_paths) if scheme else [])
            elif skill_dir != COPILOT_PROJECT_SKILLS:  # Copilot's own folder, which no other runtime reads
                findings.extend(_agent_skill_rules(path, root, skill_dir))
    for agent_dir in (".github/agents", ".claude/agents"):
        directory = root / agent_dir
        try:
            listing = agent_files(root, directory)
        except OSError as error:
            findings.append(_unlistable_finding(agent_dir, error))
            continue
        findings.extend(outside_link_findings(root, listing))
        # The inventory reports a subfolder it cannot list and an entry it cannot examine, whose read reports itself.
        for path in listing.paths:
            if agent_dir == ".claude/agents":
                # Claude Code's sub-agents page reads a project agent from a Markdown file here, and Copilot CLI's
                # command reference reads its custom agents from here after .github/agents.
                if path.suffix != ".md":
                    continue
                findings.extend(_validate_claude_agent(path, root, directory))
            else:
                findings.extend(_validate_agent(path, root, directory))
            findings.extend(_provenance(root, path, "agent", manifest_paths) if scheme else [])
    return findings


UNLISTED = "Could not list the directory: "


def _unlistable_finding(directory: str, error: OSError) -> Finding:
    """The ERROR for a skill or agent folder that is there but cannot be listed, or a file in a folder's place."""
    return Finding("ERROR", "copilot-config", directory, message=f"{UNLISTED}{error.strerror}")


def _agent_skill_rules(path: Path, root: Path, skill_dir: str) -> list[Finding]:
    """A skill under .claude/skills or .agents/skills, judged by the rules of the runtimes that read its folder
    besides Copilot: the Agent Skills field requirements for both, Claude Code's for .claude/skills, and Codex's for
    .agents/skills. The frontmatter's own problems are _validate_skill's findings."""
    rel = path.relative_to(root).as_posix()
    values, _ = _frontmatter(root, path)
    name = _text(values, "name")
    description = _text(values, "description").strip()
    findings: list[Finding] = []
    if len(name) > MAX_NAME:
        findings.append(Finding("ERROR", "agent-skill", rel, message=f"Skill name is over {MAX_NAME} characters"))
    reserved = [word for word in RESERVED_WORDS if word in name.lower()]
    if reserved:
        findings.append(
            Finding("ERROR", "agent-skill", rel, message=f"Skill name contains the reserved word '{reserved[0]}'")
        )
    findings.extend(
        Finding("ERROR", "agent-skill", rel, message=f"Skill {key} contains an XML tag")
        for key, value in (("name", name), ("description", description))
        if XML_TAG_PATTERN.search(value)
    )
    if len(description) > MAX_DESCRIPTION:
        findings.append(
            Finding(
                "ERROR",
                "agent-skill",
                rel,
                message=f"Skill description is {len(description)} characters, over {MAX_DESCRIPTION}",
            )
        )
    if skill_dir == ".claude/skills":
        findings.extend(_claude_skill_rules(root, path, rel, values))
    else:
        findings.extend(_codex_skill_rules(path, root, rel, values))
    return findings


def _claude_skill_rules(root: Path, path: Path, rel: str, values: dict[str, FrontmatterValue]) -> list[Finding]:
    """A skill that reads $ARGUMENTS without the argument-hint Claude Code shows during autocomplete."""
    text = read_written_or_none(root, path)  # _validate_skill reports a skill it cannot read
    reads_arguments = text is not None and any("$ARGUMENTS" in line for line in _skill_body(text))
    if not reads_arguments or _text(values, "argument-hint").strip():
        return []
    return [
        Finding(
            "WARNING",
            "claude-skill",
            rel,
            message="Skill reads $ARGUMENTS but gives no argument-hint, so Claude Code's autocomplete shows no "
            "expected arguments",
        )
    ]


def _skill_body(text: str) -> list[str]:
    """The lines after a skill's frontmatter, as ejryan89-skill-core's reader finds where it closes: all of them when
    there is no frontmatter, and none when the frontmatter never closes, which _validate_skill reports."""
    try:
        lines = document_lines(text)
        parts = split_frontmatter(lines)
    except FrontmatterError:
        return []
    return lines if parts is None else lines[parts[1] :]


METADATA_KEY = "metadata"
SHORT_DESCRIPTION_KEY = "short-description"
QUOTED_SHORT_DESCRIPTION = re.compile(rf"""(["']){SHORT_DESCRIPTION_KEY}\1""")
# The colon that ends a mapping's key, before a blank or the line's end.
KEY_COLON = re.compile(r":(?:[ \t]|$)")
# A one-line flow mapping's own short-description opening a list or a mapping, once its quoted text is blanked: the
# entries before it hold no mapping, and no list but a flat one, so the key is never one nested deeper.
_FLOW_ENTRIES = r"(?:[^{}\[\]]|\[[^{}\[\]]*\])*"
FLOW_SHORT_DESCRIPTION = re.compile(rf"\{{(?:{_FLOW_ENTRIES},)?[ \t]*{SHORT_DESCRIPTION_KEY}[ \t]*:[ \t]+[\[{{]")


def _codex_metadata_problem(root: Path, path: Path) -> str | None:
    """What about the skill's metadata makes Codex refuse to load the skill, or None. Codex reads metadata as a mapping
    and its short-description as text, and nothing else of it; a key with no value at all is unset to it."""
    text = read_written_or_none(root, path)  # _validate_skill reports a skill it cannot read
    try:
        parts = None if text is None else split_frontmatter(document_lines(text))
    except FrontmatterError:
        return None
    entry = None if parts is None else _written_entry(parts[0], METADATA_KEY)
    if entry is None:
        return None
    inline, *below = (QUOTED_SHORT_DESCRIPTION.sub(SHORT_DESCRIPTION_KEY, line) for line in (entry[0], *entry[1]))
    inline = _without_comment(inline)
    content = [line for line in below if _is_content(line)]
    first = inline or (content[0].strip(BLANKS) if content else "")
    if not first or first.startswith(("&", "!", "*")):
        return None  # no value, or an anchor, a tag, or an alias, which this reader does not resolve
    if first.startswith("{"):
        flow = "".join([inline, *content])
        for span in QUOTED_SPAN.values():
            flow = span.sub("", flow)
        refused = FLOW_SHORT_DESCRIPTION.match(flow.strip(BLANKS)) is not None
    elif inline or not _opens_mapping(first):
        return "metadata is not a mapping"
    else:
        refused = _short_description_refused(content)
    return f"metadata's {SHORT_DESCRIPTION_KEY} is not text" if refused else None


def _opens_mapping(line: str) -> bool:
    """Whether a line stripped of its indentation starts a block mapping's entry, its key plain or quoted."""
    if SEQUENCE_ITEM.match(line) or line.startswith("["):
        return False
    span = QUOTED_SPAN.get(line[:1])
    if span is None:
        return KEY_COLON.search(COMMENT.sub("", line)) is not None
    quoted = span.match(line)
    return quoted is not None and KEY_COLON.match(line[quoted.end() :].lstrip(BLANKS)) is not None


def _short_description_refused(content: list[str]) -> bool:
    """Whether a block mapping's own short-description is a list or a mapping. Codex reads a value on the key's line
    that holds a `: ` as text, whatever bracket opens it."""
    indent = _indentation(content[0])
    for index, line in enumerate(content):
        found = KEY.match(line[indent:])
        if found is None or found.group(1) != SHORT_DESCRIPTION_KEY:
            continue
        value = COMMENT.sub("", _without_comment(found.group(2) or ""))
        if value:
            return value.startswith(("[", "{")) and KEY_COLON.search(value) is None
        below = content[index + 1] if index + 1 < len(content) else ""
        item = below.strip(BLANKS)
        if _indentation(below) <= indent:
            return _indentation(below) == indent and SEQUENCE_ITEM.match(item) is not None
        return SEQUENCE_ITEM.match(item) is not None or item.startswith(("[", "{")) or _opens_mapping(item)
    return False


def _codex_skill_rules(path: Path, root: Path, rel: str, values: dict[str, FrontmatterValue]) -> list[Finding]:
    """A skill Codex reads from .agents/skills: whether Codex can read its metadata, whether a user-only skill keeps
    Codex from invoking it, whether a shim says what the .claude/skills skill it stands for says, and whether its name
    matches its folder, as the Agent Skills specification Codex builds on requires."""
    findings: list[Finding] = []
    problem = _codex_metadata_problem(root, path)
    if problem:
        findings.append(Finding("ERROR", "codex-skill", rel, message=f"Codex does not load the skill: its {problem}"))
    name = _text(values, "name")
    if name and name != path.parent.name:
        findings.append(
            Finding(
                "ERROR",
                "codex-skill",
                rel,
                message="Skill name must match its directory, as the Agent Skills specification Codex builds on "
                "requires",
            )
        )
    canonical_path = root / ".claude/skills" / path.parent.name / "SKILL.md"
    # Nothing when there is no such skill or it cannot be read; the .claude/skills checks report one they cannot read.
    canonical = _frontmatter(root, canonical_path)[0]
    user_only = any(user_only_value(found.get(USER_ONLY_KEY)) for found in (values, canonical))
    if user_only:
        policy = path.parent / CODEX_METADATA
        implicit, problem = _codex_implicit_invocation(root, policy)
        if problem:
            findings.append(Finding("ERROR", "codex-skill", policy.relative_to(root).as_posix(), message=problem))
            link = outside_link(root, policy)
            if link is not None:
                findings.append(outside_link_finding(root, link))
        elif implicit:
            findings.append(
                Finding(
                    "WARNING",
                    "codex-skill",
                    rel,
                    message="Skill is user-only (disable-model-invocation: true), which Codex does not read; without "
                    f"{CODEX_METADATA} setting policy.allow_implicit_invocation: false, Codex may invoke it on "
                    "its own",
                )
            )
    shim_description = _text(values, "description").strip()
    canonical_description = _text(canonical, "description").strip()
    if canonical and shim_description and canonical_description and shim_description != canonical_description:
        findings.append(
            Finding(
                "WARNING",
                "codex-skill",
                rel,
                message=f"Skill description differs from .claude/skills/{path.parent.name}/SKILL.md, the skill it "
                "stands for, so Codex and Copilot choose it on other words than Claude Code",
            )
        )
    return findings


POLICY_KEY = "policy"
IMPLICIT_KEY = "allow_implicit_invocation"
# The one value that settles a key as off: YAML's false, written as Codex's skills page writes it, and a comment after.
SETTLED_FALSE = re.compile(r"false(?:[ \t]+#.*)?")
# The lines that open and close a YAML document, each with a comment after it.
DOCUMENT_START = re.compile(r"---(?:[ \t]+#.*)?")
DOCUMENT_END = re.compile(r"\.\.\.(?:[ \t]+#.*)?")
# Any line that starts or ends a document, with or without content after it.
DOCUMENT_MARKER = re.compile(r"(?:---|\.\.\.)(?:[ \t].*)?")
# A one-line flow mapping, `{...}` holding no brace, with a comment after it, which is the only flow mapping read.
FLOW_MAPPING = re.compile(r"\{([^{}]*)\}(?:[ \t]+#.*)?")
# One item of it, `key: value` and the comma after it, whose value is a quoted scalar or a plain one of words: a plain
# scalar that starts with an indicator, holds a bracket or a comment, or holds `: ` is no item read, so the mapping
# is no settled spelling.
_PLAIN_CHARACTER = r"(?:(?!:(?:[ \t,]|$))[^\s,\[\]{}#])"
_FLOW_VALUE = (
    r"\"(?:[^\"\\]|\\.)*\"|'(?:[^']|'')*'"
    rf"|(?![&*!|>%@`\"'])(?![?:-](?:[ \t,]|$)){_PLAIN_CHARACTER}+(?:[ \t]+{_PLAIN_CHARACTER}+)*"
)
FLOW_ITEM = re.compile(rf"[ \t]*([A-Za-z0-9_][A-Za-z0-9_.-]*)[ \t]*:[ \t]+({_FLOW_VALUE})[ \t]*(?:,|$)")


def _codex_implicit_invocation(root: Path, policy: Path) -> tuple[bool, str | None]:
    """Whether Codex may invoke the skill on its own, which its skills page makes the default unless
    agents/openai.yaml sets policy.allow_implicit_invocation to false, and a problem reading that file."""
    try:
        if not file_at(root, policy):
            return True, None
        text = read_text(root, policy)
    except OSError as error:
        # The operating system's reason, or the error's type where the audit raised it itself, never a message that
        # could quote the examined repository's names.
        reason = flat_text(error.strerror or type(error).__name__)
        return True, f"Could not read {CODEX_METADATA} ({reason}), so the skill's invocation policy was not checked"
    except UnicodeError:
        return True, (
            f"Could not read {CODEX_METADATA} (it is not UTF-8 text), so the skill's invocation policy was not checked"
        )
    return not _implicit_off(text), None


def _implicit_off(text: str) -> bool:
    """Whether the file settles policy's own allow_implicit_invocation key as false: the top-level keys of its one
    document as ejryan89-skill-core's frontmatter reader reads them, then the policy mapping's own keys, never a key
    nested below one of them or a comment. Any spelling it does not settle, a repeated key, a quoted one, or a flow
    mapping holding more than scalars among them, reads as on, Codex's default, so the warning stands rather than a
    pass."""
    lines = _document_lines(text)
    if lines is None:
        return False
    entry = _written_entry(lines, POLICY_KEY)
    if entry is None:
        return False
    inline, following = entry
    if inline and not inline.startswith("#"):
        flow = FLOW_MAPPING.fullmatch(inline)
        if flow is None or any(_is_content(line) for line in following):
            return False
        items = _flow_items(flow.group(1))
        return items is not None and [value for key, value in items if key == IMPLICIT_KEY] == ["false"]
    return _block_child_off(following)


def _written_entry(lines: list[str], key: str) -> tuple[str, list[str]] | None:
    """The text on a top-level key's own line and the lines below it, as written, or None when the key is absent,
    repeated, or among lines ejryan89-skill-core's frontmatter reader refuses."""
    try:
        following = Frontmatter(lines).lines(key)
    except FrontmatterError:
        return None
    if following is None:
        return None
    inline = next((found.group(2) or "" for line in lines if (found := KEY.match(line)) and found.group(1) == key), "")
    return inline, following


def _document_lines(text: str) -> list[str] | None:
    """The lines of the file's YAML document: after the directives, comments, and blank lines before a `---` that
    opens it, and before a `...` that closes it with nothing but comments and blank lines after. None when a line
    between them starts or ends a document, since the file then holds more than one document, or one this reader does
    not bound, and its policy is no settled spelling."""
    lines = text_lines(text)
    start = 0
    for number, line in enumerate(lines):
        if DOCUMENT_START.fullmatch(line):
            start = number + 1
            break
        if _is_content(line) and not line.startswith("%"):
            break
    end = len(lines)
    for number in range(len(lines) - 1, start - 1, -1):
        if _is_content(lines[number]):
            if DOCUMENT_END.fullmatch(lines[number]):
                end = number
            break
    document = lines[start:end]
    if any(DOCUMENT_MARKER.fullmatch(line) for line in document):
        return None
    return document


def _is_content(line: str) -> bool:
    """Whether a YAML line holds more than blanks and a comment."""
    stripped = line.strip(BLANKS)
    return bool(stripped) and not stripped.startswith("#")


def _flow_items(body: str) -> list[tuple[str, str]] | None:
    """Each `key: value` of a one-line flow mapping's body, a trailing comma allowed, or None when any part of it is
    no item FLOW_ITEM reads."""
    body = body.rstrip(BLANKS)
    items: list[tuple[str, str]] = []
    position = 0
    while position < len(body):
        found = FLOW_ITEM.match(body, position)
        if found is None:
            return None
        items.append((found.group(1), found.group(2)))
        position = found.end()
    return items


def _block_child_off(lines: list[str]) -> bool:
    """Whether a block mapping's lines, as written below its key, give its own allow_implicit_invocation key, once and
    with no line continuing it, the value false."""
    content = [line for line in lines if _is_content(line)]
    if not content:
        return False
    indent = len(content[0]) - len(content[0].lstrip(" "))
    settled: list[bool] = []
    continuing = False
    for line in content:
        depth = len(line) - len(line.lstrip(" "))
        if depth < indent or line[depth] in BLANKS:
            return False
        if depth > indent:
            if continuing:
                return False  # a plain scalar continued on the next line is no boolean
            continue
        found = KEY.match(line[indent:])
        if found is None:
            return False
        continuing = found.group(1) == IMPLICIT_KEY
        if continuing:
            settled.append(SETTLED_FALSE.fullmatch(found.group(2) or "") is not None)
    return settled == [True]


# Claude Code's sub-agents page: a project agent's name, which need not match its file, is at most 256 characters,
# holds no ':', and does not start with '-', or Claude Code skips the file.
CLAUDE_AGENT_NAME_MAX = 256


def _validate_claude_agent(path: Path, root: Path, agents: Path) -> list[Finding]:
    """A Claude Code project agent, read with the fields Claude Code's sub-agents page gives it, and an INFO naming
    what it may do: its tools, model, and hooks; then with the fields Copilot CLI, which reads this folder too, gives a
    custom agent."""
    rel = path.relative_to(root).as_posix()
    values, findings = _frontmatter(root, path)
    for finding in findings:
        finding.path, finding.check = rel, "claude-agent"
    if findings and not values:
        return findings  # unreadable, or no frontmatter to judge
    return [
        *_claude_agent_fields(rel, values, findings),
        *_copilot_agent_fields(rel, _agent_id(agents, path), values),
    ]


def _claude_agent_fields(rel: str, values: dict[str, FrontmatterValue], findings: list[Finding]) -> list[Finding]:
    """The sub-agents page's fields of an agent whose frontmatter has `findings`, or the INFO naming what it may do."""
    name = _text(values, "name").strip()
    if not name:
        findings.append(Finding("ERROR", "claude-agent", rel, message="Agent frontmatter requires name"))
    elif len(name) > CLAUDE_AGENT_NAME_MAX or ":" in name or name.startswith("-"):
        findings.append(
            Finding(
                "ERROR",
                "claude-agent",
                rel,
                message=f"Agent name must be at most {CLAUDE_AGENT_NAME_MAX} characters, hold no ':', and not start "
                "with '-', or Claude Code skips the file",
            )
        )
    if not _text(values, "description").strip():
        findings.append(Finding("ERROR", "claude-agent", rel, message="Agent frontmatter requires description"))
    if findings:
        return findings
    granted = _claude_agent_tools(values.get("tools", UNSET))
    hooks = values.get("hooks", "")
    # An empty mapping on the key's line is the text it is written as, blanks included.
    no_hooks = not hooks or (isinstance(hooks, str) and "".join(hooks.split()) == "{}")
    model = _text(values, "model") or "the default model"
    return [
        Finding(
            "INFO",
            "claude-agent",
            rel,
            message=f"Claude Code agent '{name}': tools {granted}; {model}; "
            f"{'no hooks of its own' if no_hooks else 'its own hooks'}",
        )
    ]


def _claude_agent_tools(tools: FrontmatterValue) -> str:
    """The tools a Claude Code agent's `tools` gives it, as its INFO names them."""
    # An agent with no tools key inherits every tool; one whose list is empty has none, as Claude Code's errors page
    # says (https://code.claude.com/docs/en/errors, "Agent would be spawned with zero tools").
    if isinstance(tools, Unset):
        return "every tool (inherited)"
    if isinstance(tools, Nested):
        return "unknown, since the value is neither text nor a list of names"
    granted = tools if isinstance(tools, str) else listed_names((name for name in tools if name.strip()), line=str)
    return granted if granted.strip(", ") else "none"


def derive_generator_scope(root: Path) -> tuple[dict[str, list[str]] | None, str]:
    """Safely extract literal TARGET_* declarations from the local generator."""
    for candidate in GENERATOR_CANDIDATES:
        path = root / candidate
        try:
            if not file_at(root, path):
                continue
            tree = python_reader.parse(read_text(root, path), candidate)
        except (UnicodeError, OSError, python_reader.PythonRefused):
            return None, "generator-scope-unreadable"
        values: dict[str, list[str]] = {}
        for node in tree.body:
            if not GENERATOR_TARGETS.intersection(assigned_names(node)):
                continue
            # module_assignments reads which statements assign one name alone, so a chained, unpacking, augmented,
            # or repeated assignment, or an annotation without a value, is refused rather than read by position.
            assignment = sole_assignment(node)
            if assignment is None or assignment[0].id in values:
                return None, "generator-scope-not-literal"
            target, value = assignment
            try:
                literal = python_reader.literal(value)
            except python_reader.CONTENT_ERRORS:
                return None, "generator-scope-not-literal"
            if not isinstance(literal, list) or not all(isinstance(item, str) for item in literal):
                return None, "generator-scope-invalid"
            values[target.id] = literal
        if len(values) != 3:
            return None, "generator-scope-incomplete"
        return {
            "runtimes": values["TARGET_RUNTIMES"],
            "surfaces": values["TARGET_SURFACES"],
            "features": values["TARGET_FEATURES"],
        }, "independently-derived"
    return None, "manifest-declared-only"


# The files and folders that show a repository configures Copilot, for a repository outside the generator scheme,
# where a .github folder alone, which most repositories hold for their workflows, shows nothing: its instructions, its
# path-specific instructions, its custom agents and skills, its MCP configuration, the cloud agent's setup steps, and
# the project configuration Copilot CLI's pages say it loads besides: its repository settings, its language servers,
# its extensions, its hook files, and the skills and MCP servers of a project .copilot folder. A personal
# settings.local.json shows no surface on its own, as CLAUDE.local.md shows no Claude Code.
COPILOT_FILES = (
    ".github/copilot-instructions.md",
    ".github/mcp.json",
    COPILOT_SETUP_STEPS,
    COPILOT_SETTINGS,
    COPILOT_LSP,
    COPILOT_MCP_CONFIG,
)
# .github/prompts is not among them: GitHub's prompt-file tutorial says prompt files are only available in VS Code,
# Visual Studio, and JetBrains IDEs, so none shows Copilot CLI
# (https://docs.github.com/en/copilot/tutorials/customization-library/prompt-files/your-first-prompt-file).
COPILOT_FOLDERS = (".github/agents", ".github/skills", COPILOT_EXTENSIONS, COPILOT_PROJECT_SKILLS)


def configures_copilot(root: Path) -> bool:
    """Whether the repository configures Copilot by a file of its own: one of COPILOT_FILES, path-specific instructions,
    one of COPILOT_FOLDERS, or a hook file in COPILOT_HOOKS, which a git hook kept there is not. The inventory reports
    each of these that cannot be examined."""
    instructions = root / ".github/instructions"
    return (
        any(found_file(root, root / name) for name in COPILOT_FILES)
        or any(found_folder(root, root / name) for name in COPILOT_FOLDERS)
        or (found_folder(root, instructions) and bool(walk_files(root, instructions, _is_path_instructions).paths))
        or _has_copilot_hook_file(root)
    )


def _has_copilot_hook_file(root: Path) -> bool:
    try:
        return bool(_folder_files(root, COPILOT_HOOKS, "*.json").paths)
    except OSError:
        return False  # the inventory reports a hooks folder it cannot list as an ERROR


def derive_file_scope(root: Path, *, scheme: bool = True) -> dict[str, list[str]]:
    """The runtimes and surfaces the repository's own files show it serves, for a repository without a manifest or a
    recognized generator, or, without `scheme`, one outside the generator scheme: check 3 of
    references/audit-policy.md.

    Claude Code by a CLAUDE.md where its memory page reads one, or by a root AGENTS.md, which the page has it read in
    place of a CLAUDE.md while no CLAUDE.local.md is present; Codex by a root AGENTS.md or AGENTS.override.md, a .codex
    folder, or skills under .agents/skills; and Copilot CLI and app and code review by a .github folder, since a
    repository hosted on GitHub has its CLAUDE.md and AGENTS.md read by them without any setting of its own. The cloud
    agent needs its setup workflow. Outside the scheme a .github folder alone shows no Copilot surface: Copilot CLI and
    app need a file of Copilot's own (`configures_copilot`), and code review, on GitHub.com, is outside the audit's
    compatibility window there, by the maintainer's decision.
    JetBrains and VS Code read instructions only through settings and Copilot's own files, which no file shows, so only
    a manifest targets them.
    """
    runtimes: list[str] = []
    # The inventory reports each of these paths that cannot be examined, or holds the wrong kind, as an ERROR.
    if any(found_file(root, root / name) for name in CLAUDE_MD_FILES) or (
        found_file(root, root / CLAUDE_AGENTS_MD) and not found_file(root, root / CLAUDE_LOCAL_MD)
    ):
        runtimes.append("claude")
    if (
        any(found_file(root, root / name) for name in CODEX_INSTRUCTION_FILES)
        or found_folder(root, root / ".codex")
        or found_folder(root, root / ".agents/skills")
    ):
        runtimes.append("codex")
    surfaces: list[str] = []
    if found_folder(root, root / ".github") if scheme else configures_copilot(root):
        surfaces.extend(("copilot_cli", "code_review") if scheme else ("copilot_cli",))
        if found_file(root, root / COPILOT_SETUP_STEPS):
            surfaces.append("cloud_agent")
    return {"runtimes": runtimes, "surfaces": surfaces} if runtimes or surfaces else {}


def _file_scope_finding(scope: dict[str, list[str]]) -> tuple[str, Finding]:
    """The scope status a repository without a manifest or generator gets, and the INFO finding naming its scope."""
    if not scope:
        return "no-declared-scope", Finding(
            "INFO",
            "scope",
            message=(
                "No AI-config manifest or recognized generator declares target runtimes or surfaces, and nothing at "
                "the root shows one; target-specific checks were not run"
            ),
        )
    shown = "; ".join(f"{key} {', '.join(values)}" for key, values in scope.items() if values)
    return "file-derived", Finding(
        "INFO",
        "scope",
        message=(
            "No AI-config manifest or recognized generator declares target runtimes or surfaces; the layering checks "
            f"cover what the repository's files show it serves: {shown}"
        ),
    )


def file_scope(root: Path, *, scheme: bool = True) -> tuple[str, list[Finding]]:
    """The scope status the runtimes and surfaces the repository's files show give it, with the findings naming them:
    a repository without the generator scheme's manifest or generator, or one outside the scheme, whose declarations
    are no authority over it, which `scheme` false names. When the files show none, the finding says what was
    skipped."""
    scope = derive_file_scope(root, scheme=scheme)
    status, finding = _file_scope_finding(scope)
    findings = [finding]
    if "claude" in scope.get("runtimes", ()) and not _has_claude_md(root):
        findings.append(
            Finding(
                "INFO",
                "scope",
                CLAUDE_AGENTS_MD,
                message=f"Claude Code reads {CLAUDE_AGENTS_MD} as the project's instructions, since no CLAUDE.md "
                f"is at the root or in .claude, from {CLAUDE_AGENTS_MD_SINCE} on and while no CLAUDE.local.md is at "
                "the root; an earlier Claude Code reads no project instructions here",
            )
        )
    return status, findings


def _manifest_is_there(root: Path) -> bool:
    """Whether a manifest is at its path: one that cannot be examined, or a folder in its place, is there, as
    _manifest_signal reports it malformed, never missing."""
    try:
        return file_at(root, root / ".github/ai-config-manifest.json")
    except OSError:
        return True


def check_scope_and_roles(root: Path, manifest: dict[str, Any]) -> tuple[str, list[Finding]]:
    findings: list[Finding] = []
    derived, status = derive_generator_scope(root)
    manifest_exists = _manifest_is_there(root)
    if derived is None and not manifest_exists:
        # With no manifest there is no editable scope that could narrow checks: the repository's files show it.
        status, file_findings = file_scope(root)
        findings.extend(file_findings)
    elif derived is None:
        findings.append(
            Finding(
                "WARNING",
                "scope",
                message=(
                    f"Audit scope is manifest-declared only; editable manifest scope can suppress checks ({status})"
                ),
            )
        )
        status = "manifest-declared-only"
    elif not manifest:
        # Comparing with an absent or rejected manifest would report every field; say once why nothing was compared.
        problem = "is not a valid ai_config.py manifest" if manifest_exists else "is missing"
        findings.append(
            Finding(
                "ERROR",
                "scope",
                ".github/ai-config-manifest.json",
                message=f"Manifest {problem}, so the derived generator scope was not compared",
            )
        )
        status = "independently-derived"
    else:
        for scope_field, expected in derived.items():
            actual = manifest.get(scope_field)
            if actual != expected:
                findings.append(
                    Finding(
                        "ERROR",
                        "scope",
                        ".github/ai-config-manifest.json",
                        message=f"Manifest {scope_field} differs from independently derived generator scope",
                    )
                )
        status = "independently-derived"
    roles = manifest.get("runtimeRoles")
    copilot_surfaces = set(manifest.get("surfaces", [])) & set(COPILOT_ROLE_BY_SURFACE)
    if copilot_surfaces and not isinstance(roles, dict):
        findings.append(
            Finding(
                "WARNING",
                "runtime-role",
                ".github/ai-config-manifest.json",
                message="Copilot surfaces lack explicit runtimeRoles declarations",
            )
        )
    elif isinstance(roles, dict):
        for surface in sorted(copilot_surfaces):
            role = roles.get(surface)
            expected_role = COPILOT_ROLE_BY_SURFACE[surface]
            if role not in VALID_COPILOT_ROLES:
                findings.append(
                    Finding(
                        "ERROR",
                        "runtime-role",
                        ".github/ai-config-manifest.json",
                        message=f"{surface} has an unknown runtime role",
                    )
                )
            elif role != expected_role:
                findings.append(
                    Finding(
                        "ERROR",
                        "runtime-role",
                        ".github/ai-config-manifest.json",
                        message=f"{surface} must declare role '{expected_role}', not '{role}'",
                    )
                )
    return status, findings


# ---------------------------------------------------------------------------
# Authority classification
# ---------------------------------------------------------------------------


def _validate_manifest_schema(data: dict[str, Any]) -> list[str]:
    """Validate manifest structure recursively. Returns error messages."""
    return [
        *_schema_version_errors(data),
        *_string_list_errors(data),
        *_artifact_errors(data),
        *_mcp_server_errors(data),
        *_runtime_role_errors(data),
        *_copilot_section_errors(data),
    ]


def _schema_version_errors(data: dict[str, Any]) -> list[str]:
    if type(data.get("schemaVersion")) is not int:
        return ["schemaVersion must be an integer"]
    if data["schemaVersion"] != 1:
        return [f"schemaVersion {data['schemaVersion']} is not supported (expected 1)"]
    return []


def _string_list_errors(data: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for name in ("runtimes", "surfaces", "features"):
        val = data.get(name)
        if val is None:
            errors.append(f"{name} is required")
            continue
        if not isinstance(val, list):
            errors.append(f"{name} must be a list")
            continue
        for i, item in enumerate(val):
            if not isinstance(item, str):
                errors.append(f"{name}[{i}] must be a string")
    return errors


def _artifact_errors(data: dict[str, Any]) -> list[str]:
    artifacts = data.get("artifacts")
    if artifacts is None:
        return ["artifacts is required"]
    if not isinstance(artifacts, list):
        return ["artifacts must be a list"]
    return [error for i, art in enumerate(artifacts) for error in _artifact_entry_errors(i, art)]


def _artifact_entry_errors(i: int, art: Any) -> list[str]:
    if not isinstance(art, dict):
        return [f"artifacts[{i}] must be an object"]
    path_val = art.get("path")
    if not isinstance(path_val, str):
        return [f"artifacts[{i}].path must be a string"]
    hash_val = art.get("hash")
    is_json = path_val.endswith(".json") and path_val != ".github/ai-config-manifest.json"
    if is_json:
        if not isinstance(hash_val, str) or not hash_val:
            return [f"artifacts[{i}].hash is required for JSON artifact '{path_val}'"]
    elif hash_val is not None and not isinstance(hash_val, str):
        return [f"artifacts[{i}].hash must be a string or absent"]
    return []


def _mcp_server_errors(data: dict[str, Any]) -> list[str]:
    mcp_servers = data.get("mcp_servers")
    if mcp_servers is None:
        return ["mcp_servers is required"]
    if not isinstance(mcp_servers, list):
        return ["mcp_servers must be a list"]
    return [error for i, srv in enumerate(mcp_servers) for error in _mcp_server_entry_errors(i, srv)]


def _mcp_server_entry_errors(i: int, srv: Any) -> list[str]:
    if not isinstance(srv, dict):
        return [f"mcp_servers[{i}] must be an object"]
    errors: list[str] = []
    srv_name = srv.get("name")
    if not isinstance(srv_name, str) or not srv_name.strip():
        errors.append(f"mcp_servers[{i}].name must be a non-empty string")
    srv_transport = srv.get("transport")
    if not isinstance(srv_transport, str):
        errors.append(f"mcp_servers[{i}].transport must be a string")
    targets = srv.get("targets")
    if not isinstance(targets, list):
        errors.append(f"mcp_servers[{i}].targets must be a list")
    else:
        for j, t in enumerate(targets):
            if not isinstance(t, str):
                errors.append(f"mcp_servers[{i}].targets[{j}] must be a string")
    return errors


def _runtime_role_errors(data: dict[str, Any]) -> list[str]:
    roles = data.get("runtimeRoles")
    if roles is None:
        return []
    if not isinstance(roles, dict):
        return ["runtimeRoles must be an object when present"]
    errors: list[str] = []
    for surface, role in roles.items():
        if surface not in COPILOT_ROLE_BY_SURFACE:
            errors.append(f"runtimeRoles has unknown Copilot surface '{surface}'")
        if not isinstance(role, str):
            errors.append(f"runtimeRoles.{surface} must be a string")
    return errors


def _copilot_section_errors(data: dict[str, Any]) -> list[str]:
    copilot_sections = data.get("copilot_sections")
    if copilot_sections is not None and (
        not isinstance(copilot_sections, list) or not all(isinstance(section, str) for section in copilot_sections)
    ):
        return ["copilot_sections must be a list of strings when present"]
    return []


def _manifest_authority_finding(severity: str, message: str) -> Finding:
    return Finding(severity, "authority", ".github/ai-config-manifest.json", message=message)


def _manifest_signal(root: Path) -> tuple[str | None, dict[str, Any], list[Finding]]:
    """Return ("manifest", "alternative", or None), the manifest data that signal carries, and findings."""
    manifest_path = root / ".github/ai-config-manifest.json"
    try:
        if not file_at(root, manifest_path):
            return None, {}, []
        return _judge_manifest(root, json_reader.loads(read_text(root, manifest_path)))
    # ValueError covers the decode errors, UnicodeError, an over-long integer, and nesting json_reader refuses; the
    # error's own text, on one line, tells them, a denied read, and a folder in the manifest's place apart.
    except (KeyError, OSError, ValueError) as error:
        reason = flat_text(str(error)) or type(error).__name__
        return None, {}, [_manifest_authority_finding("WARNING", f"{MALFORMED_MANIFEST}{reason}")]


def _judge_manifest(root: Path, data: Any) -> tuple[str | None, dict[str, Any], list[Finding]]:
    if not isinstance(data, dict):
        return None, {}, [_manifest_authority_finding("WARNING", "Manifest is not a JSON object")]
    canonical = data.get("canonicalSource")
    if not data.get("generatedBy") or not canonical:
        return None, {}, []
    if not isinstance(data["generatedBy"], str) or not isinstance(canonical, str):
        # A generator or source that is not a name signals nothing: read as one, it would name an alternative source.
        return None, {}, [_manifest_authority_finding("WARNING", "Manifest names its generator or source in no text")]
    if canonical != "CLAUDE.md":
        return (
            "alternative",
            data,
            [_manifest_authority_finding("INFO", f"Manifest declares alternative canonical source: {canonical}")],
        )
    if data["generatedBy"] != "ai_config.py":
        return None, {}, []
    return _validate_claude_manifest(root, data)


def _validate_claude_manifest(root: Path, data: dict[str, Any]) -> tuple[str | None, dict[str, Any], list[Finding]]:
    """A manifest that names CLAUDE.md is a signal only when its schema, source, and artifacts hold."""
    schema_errors = _validate_manifest_schema(data)
    if schema_errors:
        return None, {}, [_manifest_authority_finding("ERROR", f"Manifest schema: {msg}") for msg in schema_errors]
    if not _claude_md_there(root):
        return (
            None,
            {},
            [
                _manifest_authority_finding(
                    "ERROR", "Manifest declares canonical source 'CLAUDE.md' but it does not exist"
                )
            ],
        )
    if not any(
        isinstance(a, dict) and isinstance(a.get("path"), str) and a["path"] != ".github/ai-config-manifest.json"
        for a in data.get("artifacts", [])
    ):
        return None, {}, [_manifest_authority_finding("ERROR", "Manifest declares no derived artifacts")]
    return "manifest", data, []


def _claude_md_there(root: Path) -> bool:
    """Whether the root CLAUDE.md a manifest names is there: one that cannot be examined is, since only its read can
    tell, and the inventory reports it as an ERROR; a folder in its place is not."""
    try:
        return file_at(root, root / "CLAUDE.md")
    except NotAFile:
        return False
    except OSError:
        return True


def _has_claude_md(root: Path) -> bool:
    return any(found_file(root, root / name) for name in CLAUDE_MD_FILES)


def claude_md_text(root: Path, view: Callable[[str], str] | None = None) -> tuple[str, str] | None:
    """The first CLAUDE.md Claude Code reads, as a path, and the text of every one it reads, each through `view` when
    one is given, or None when there is none it can read; the inventory reports one it cannot read or examine as an
    ERROR."""
    found = [(name, read_text_or_none(root, root / name)) for name in CLAUDE_MD_FILES if found_file(root, root / name)]
    texts = [text if view is None else view(text) for _, text in found if text is not None]
    return (found[0][0], "\n".join(texts)) if texts else None


def _has_maintaining_section(root: Path) -> bool:
    claude_md = claude_md_text(root)
    if claude_md is None:
        return False
    # The text comes through read_text(), whose universal newlines already end a lone CR, so this split is exact.
    return any(
        heading.group("marks") == "##" and MAINTAINING_SECTION.match(heading.group("text")) is not None
        for _, heading in document_headings(heading_lines(claude_md[1].split("\n")))
    )


def heading_lines(lines: list[str]) -> list[str]:
    """The lines with each comment GitHub hides, as hidden_comments reads them, blanked in place, line breaks kept, so
    markdown_sections' document_headings reads a heading-shaped line inside one as no heading, at the line it stands
    on."""
    text = "\n".join(lines)
    return _blanked(text, hidden_spans(text)).split("\n")


def _blanked(text: str, spans: list[tuple[int, int]], fill: str = " ") -> str:
    """`text` with each character of each span but a line break written as `fill`, so every line keeps its place."""
    if not spans:
        return text
    characters = list(text)
    for start, end in spans:
        characters[start:end] = [character if character == "\n" else fill for character in characters[start:end]]
    return "".join(characters)


def _has_generator_script(root: Path) -> bool:
    """True when a generator candidate references CLAUDE.md."""
    for candidate in GENERATOR_CANDIDATES:
        gen_path = root / candidate
        try:
            if file_at(root, gen_path) and "CLAUDE.md" in read_text(root, gen_path):
                return True
        except (OSError, UnicodeError):
            pass  # the inventory reports a generator it cannot read as an ERROR
    return False


def _has_ci_parity_workflow(root: Path) -> bool:
    """True when a workflow runs the generator's parity check."""
    workflows_dir = root / ".github/workflows"
    try:
        if not folder_at(root, workflows_dir):
            return False
        listings = [list_directory(root, workflows_dir, pattern) for pattern in ("*.yml", "*.yaml")]
    except OSError:
        return False  # the inventory reports a workflows folder it cannot read as an ERROR
    for listing in listings:
        for wf in listing.paths:  # the inventory reports a link it skips
            try:
                wf_content = read_text(root, wf)
            except (OSError, UnicodeError):
                continue
            if "ai_config" in wf_content and "--check" in wf_content:
                return True
    return False


def _classify_signals(signals: list[str]) -> str:
    if "manifest" in signals or len(signals) >= 2:
        return "conforming"
    if not signals:
        return "unconfigured"
    return "ambiguous"


def classify_authority(root: Path) -> tuple[str, dict[str, Any], list[Finding]]:
    """Return (classification, manifest_data_or_empty, findings)."""
    manifest_signal, manifest_data, findings = _manifest_signal(root)
    if manifest_signal == "alternative":
        return "alternative", manifest_data, findings
    signals = [manifest_signal] if manifest_signal else []
    signals.extend(
        name
        for name, present in (
            ("claude_md_exists", _has_claude_md(root)),
            ("maintaining_section", _has_maintaining_section(root)),
            ("generator_script", _has_generator_script(root)),
            ("ci_parity", _has_ci_parity_workflow(root)),
        )
        if present
    )
    classification = _classify_signals(signals)
    findings.append(
        Finding(
            severity="INFO",
            check="authority",
            message=f"Authority classification: {classification} (signals: {', '.join(signals) or 'none'})",
        )
    )
    return classification, manifest_data, findings


# ---------------------------------------------------------------------------
# Parity validation
# ---------------------------------------------------------------------------

DEFAULT_COPILOT_SECTIONS: list[str] = [
    "Overview",
    "Build and Test Commands",
    "Formatting Rules",
    "CI / Quality Gates",
]

COPILOT_BANNER = "> AUTO-GENERATED from CLAUDE.md. Do not edit directly — update CLAUDE.md instead."


# How the repository's generator starts a CLAUDE.md section it projects into Copilot's instructions: the line starts
# with this, and the rest of the line, stripped, names the section.
GENERATOR_SECTION_PREFIX = "## "


def _extract_sections(content: str, section_names: list[str]) -> str:
    """Extract named H2 sections from Markdown content as the repository's generator projected them, so the parity
    check compares like with like: a section starts at a line the generator reads as a heading, `## ` and a name at
    the line's start, named by the rest of the line stripped, and runs to the next such line. A level-two heading the
    generator does not read so, indented or with a tab after its marks, is the section's text, as is a `# ` heading.
    Its headings are those markdown_sections' top_level_sections reads, so a heading-shaped line inside a code block,
    a list item, a blockquote, or a comment GitHub hides is the text around it, never a heading."""
    lines = text_lines(content)
    sections: dict[str, list[str]] = {}
    current: list[str] | None = None
    for index, _, end in top_level_sections(heading_lines(lines), 2):
        if lines[index].startswith(GENERATOR_SECTION_PREFIX):
            current = sections.setdefault(lines[index][len(GENERATOR_SECTION_PREFIX) :].strip(), [])
        if current is not None:
            current.extend(lines[index:end])
    parts: list[str] = []
    for name in section_names:
        if name in sections:
            text = "\n".join(sections[name]).strip()
            if text:
                parts.append(text)
    return "\n\n".join(parts)


NO_PROJECTED_SECTION = (
    "CLAUDE.md holds none of the sections the manifest projects, so the Copilot instructions were not compared"
)


def _expected_agents_adapter(repo_name: str) -> str:
    """Reconstruct the deterministic AGENTS.md adapter for parity comparison."""
    return (
        f"<!-- {OWNERSHIP_MARKER}. Do not edit directly"
        " — update CLAUDE.md instead. -->\n\n"
        f"# {repo_name}\n\n"
        "Read and follow `CLAUDE.md` as the authoritative source for all "
        "repository instructions, conventions, and workflows.\n\n"
        "All build commands, formatting rules, test conventions, architecture "
        "guidance, and behavioral constraints are maintained in `CLAUDE.md`. "
        "Do not duplicate or contradict its content here.\n"
    )


def _expected_skill_shim(
    root: Path,
    skill_name: str,
) -> str | None:
    """Reconstruct the deterministic shim content for a skill, or None."""
    canonical = root / f".claude/skills/{skill_name}/SKILL.md"
    try:
        if not file_at(root, canonical):
            return None
        # As written, so a frontmatter line a lone CR ends, which Codex reads as no frontmatter, builds no shim.
        lines = document_lines(read_bytes(root, canonical).decode("utf-8-sig"))
    except (OSError, UnicodeError, FrontmatterError):
        return None  # the .claude/skills checks report a canonical skill they cannot read
    if not lines or lines[0] != "---":
        return None
    try:
        end = lines.index("---", 1)
    except ValueError:
        return None
    fm = lines[1:end]
    name_lines = [line for line in fm if line.startswith("name:")]
    desc_lines = [line for line in fm if line.startswith("description:")]
    if len(name_lines) != 1 or len(desc_lines) != 1:
        return None
    return (
        "---\n"
        f"{name_lines[0]}\n"
        f"{desc_lines[0]}\n"
        "---\n\n"
        f"<!-- {OWNERSHIP_MARKER}. Do not edit directly"
        f" — update the canonical skill at .claude/skills/{skill_name}/SKILL.md"
        " and regenerate. -->\n\n"
        f"Read and follow `../../../.claude/skills/{skill_name}/SKILL.md`"
        " as the authoritative workflow.\n"
        f"Resolve all relative paths and supporting resources"
        f" from `../../../.claude/skills/{skill_name}/`.\n"
    )


def _read_artifact(root: Path, path_str: str) -> tuple[str | None, str | None]:
    """Return (content, None) for a readable artifact, or (None, why it cannot be compared): one that is there but
    cannot be read is named with the error's own text on one line, so a decode failure, a denied read, and a folder
    in the file's place are told apart."""
    full_path = root / path_str
    try:
        if not file_at(root, full_path):
            return None, f"Generated artifact missing: {path_str}"
        return read_text(root, full_path), None
    except (OSError, UnicodeError) as error:
        reason = flat_text(str(error)) or type(error).__name__
        return None, f"{UNREADABLE_ARTIFACT}{reason}"


def _hash_problem(content: str, stored_hash: Any) -> str | None:
    if stored_hash and content_hash(content) != stored_hash:
        return "Artifact modified (hash mismatch with manifest)"
    return None


def _copilot_content_problem(root: Path, manifest: dict[str, Any], content: str) -> str | None:
    """The banner, then the sections the manifest projects from CLAUDE.md, which the schema holds to a list of names.

    Only the projected sections are compared: the title line is repository-specific and allowed to vary. A canonical
    source that projects no section leaves nothing to compare, which is a problem rather than a pass.
    """
    if COPILOT_BANNER not in content:
        return "Copilot instructions missing banner"
    claude_content = read_text_or_none(root, root / "CLAUDE.md")
    if claude_content is None:
        return None  # the inventory reports the canonical source it cannot read as an ERROR
    projected = _extract_sections(claude_content, manifest.get("copilot_sections", DEFAULT_COPILOT_SECTIONS))
    if not projected:
        return NO_PROJECTED_SECTION
    after_banner = content[content.index(COPILOT_BANNER) + len(COPILOT_BANNER) :].strip()
    if after_banner != projected.strip():
        return "Copilot instructions sections do not match CLAUDE.md content"
    return None


def _expected_artifact(root: Path, path_str: str) -> str | None:
    """The deterministic content of AGENTS.md or a skill shim, or None for other artifacts."""
    if path_str == "AGENTS.md":
        return _expected_agents_adapter(root.name)
    match = re.match(r"\.agents/skills/([^/]+)/SKILL\.md$", path_str)
    return _expected_skill_shim(root, match.group(1)) if match else None


def _content_problem(root: Path, manifest: dict[str, Any], path_str: str, content: str) -> str | None:
    """Compare known comment-supporting artifacts with the content they are generated to hold."""
    if path_str.endswith(".json"):
        return None
    if path_str == ".github/copilot-instructions.md":
        return _copilot_content_problem(root, manifest, content)
    expected = _expected_artifact(root, path_str)
    if expected is not None and content != expected:
        return "Content does not match deterministic template"
    return None


def _artifact_problem(root: Path, manifest: dict[str, Any], artifact: dict[str, Any]) -> str | None:
    """The first check a manifest artifact fails, in order: path, existence, hash, content.

    The ownership marker is check_ownership's, so a file that also fails here is still told it lacks one.
    """
    path_str = artifact.get("path", "")
    path_error = validate_manifest_path(path_str)
    if path_error:
        return f"Manifest path rejected: {path_error}"
    content, read_problem = _read_artifact(root, path_str)
    if content is None:
        return read_problem
    return _hash_problem(content, artifact.get("hash")) or _content_problem(root, manifest, path_str, content)


def check_parity(
    root: Path,
    manifest: dict[str, Any],
) -> list[Finding]:
    findings: list[Finding] = []
    for artifact in manifest.get("artifacts", []):
        problem = _artifact_problem(root, manifest, artifact)
        if problem:
            findings.append(Finding("ERROR", "parity", artifact.get("path", ""), message=problem))
    return findings


# ---------------------------------------------------------------------------
# Orphan detection
# ---------------------------------------------------------------------------


def check_orphans(root: Path, manifest: dict[str, Any] | None = None) -> list[Finding]:
    findings: list[Finding] = []

    # Skill shims without canonical sources
    agents_dir = root / ".agents/skills"
    claude_dir = root / ".claude/skills"
    orphan_shims: set[str] = set()
    if found_folder(root, agents_dir):
        canonical_names = set()
        if found_folder(root, claude_dir):  # the inventory reports a link either skill listing skips
            canonical_names = {p.parent.name for p in skill_files(root, claude_dir).paths}
        for shim in skill_files(root, agents_dir).paths:
            if shim.parent.name not in canonical_names:
                rel = shim.relative_to(root).as_posix()
                orphan_shims.add(rel)
                findings.append(
                    Finding(
                        severity="WARNING",
                        check="orphan",
                        path=rel,
                        message="Skill shim has no matching canonical skill",
                    )
                )

    # Marker-bearing generated files the manifest no longer lists. Copilot skill and
    # agent projections are reported by the provenance check instead.
    if manifest:
        listed = {artifact.get("path") for artifact in manifest.get("artifacts", []) if isinstance(artifact, dict)}
        candidates = [
            root / pattern for pattern in MANIFEST_ALLOWED_PATHS if "*" not in pattern and not pattern.endswith(".json")
        ]
        if found_folder(root, agents_dir):
            candidates.extend(skill_files(root, agents_dir).paths)
        for path in candidates:
            rel = path.relative_to(root).as_posix()
            if rel in listed or rel in orphan_shims:
                continue
            try:
                if not file_at(root, path):
                    continue
                generated = has_ownership_marker(read_text(root, path))
            except (OSError, UnicodeError):
                continue  # the check that reads the candidate reports one it cannot read
            if generated:
                findings.append(
                    Finding(
                        severity="WARNING",
                        check="orphan",
                        path=rel,
                        message="Generated file is no longer listed in the manifest",
                    )
                )

    return findings


# ---------------------------------------------------------------------------
# MCP configuration
# ---------------------------------------------------------------------------


# Each JSON MCP configuration file and the key its servers sit under. The audit and the handshake read every one of
# them through read_mcp_json, so both report the same problems for the same file.
MCP_JSON_FILES: dict[str, str] = {
    ".mcp.json": "mcpServers",
    ".github/mcp.json": "mcpServers",
    ".vscode/mcp.json": "servers",
}
# The files whose missing wrapper is an ERROR, with its message: VS Code reads no other key, and the 'mcpServers' the
# other files use is the usual mistake.
MISSING_WRAPPER_ERRORS: dict[str, str] = {
    ".vscode/mcp.json": "VS Code MCP must use 'servers' wrapper (not 'mcpServers')"
}


# The MCP files read with comments and trailing commas: Copilot CLI's by its command reference, and VS Code's by its
# JSON page, which says so of its configuration files and names some of them, not this one.
COMMENTED_MCP_FILES = frozenset({".github/mcp.json", ".vscode/mcp.json"})
# Said of a .mcp.json only comments or trailing commas keep from being JSON.
COMMENTED_MCP_JSON = (
    "; Copilot CLI accepts comments and trailing commas here, but Claude Code's documentation does not say whether it "
    "does, so write plain JSON"
)
JSON_STRING = r'"(?:[^"\\]|\\.)*+"?'
# A string or a comment, each running to the text's end when it does not close, so neither is looked for inside the
# other and no character is read twice.
STRING_OR_COMMENT = re.compile(rf"{JSON_STRING}|(?P<line>//[^\r\n]*)|/\*(?:[^*]|\*(?!/))*+(?P<closed>\*/)?", re.DOTALL)
# Once the comments are out: a string, a comment that does not close, a comma with no value before it, which stays for
# the JSON reader to refuse, or a trailing comma.
STRING_OR_COMMA = re.compile(
    rf"{JSON_STRING}|/\*.*|[\[{{:,][ \t\r\n]*+,|(?P<trailing>,)(?=[ \t\r\n]*+[\]}}])", re.DOTALL
)
NOT_LINE_END = re.compile(r"[^\r\n]")


def without_comments(text: str) -> str:
    """JSON text with each // and /* */ comment and each trailing comma outside a string replaced by spaces, its line
    ends kept, so an error in what is left names the place in `text`. What does not close stays as it is."""

    def blanked(found: re.Match[str]) -> str:
        return NOT_LINE_END.sub(" ", found.group()) if found["line"] or found["closed"] else found.group()

    uncommented = STRING_OR_COMMENT.sub(blanked, text)
    return STRING_OR_COMMA.sub(lambda found: " " if found["trailing"] else found.group(), uncommented)


def _mcp_json_value(rel_path: str, text: str) -> Any:
    """The JSON value of an MCP file, read as its runtimes' documentation says they read it; ValueError otherwise."""
    if rel_path in COMMENTED_MCP_FILES:
        return json_reader.loads(without_comments(text))
    try:
        return json_reader.loads(text)
    except ValueError as error:
        try:
            json_reader.loads(without_comments(text))
        except ValueError:
            raise error from None
        raise ValueError(f"{error}{COMMENTED_MCP_JSON}") from error


def read_mcp_json(root: Path, rel_path: str) -> tuple[dict[str, Any], list[Finding]]:
    """Parse one of MCP_JSON_FILES with full type guards. Returns (servers, findings)."""
    path = root / rel_path
    wrapper_key = MCP_JSON_FILES[rel_path]
    findings: list[Finding] = []
    try:
        if not config_at(root, path):
            return {}, findings
        data = _mcp_json_value(rel_path, read_text(root, path))
    # ValueError covers the decode errors, UnicodeError, an over-long integer, and nesting json_reader refuses
    except (OSError, ValueError) as e:
        findings.append(
            Finding(
                severity="ERROR",
                check="mcp",
                path=rel_path,
                message=f"Could not read or parse: {e}",
            )
        )
        return {}, findings
    if not isinstance(data, dict):
        findings.append(
            Finding(
                severity="ERROR",
                check="mcp",
                path=rel_path,
                message="Top-level value must be an object",
            )
        )
        return {}, findings
    if wrapper_key not in data:
        if rel_path in MISSING_WRAPPER_ERRORS:
            findings.append(Finding("ERROR", "mcp", rel_path, message=MISSING_WRAPPER_ERRORS[rel_path]))
        else:
            findings.append(
                Finding(
                    severity="WARNING",
                    check="mcp",
                    path=rel_path,
                    message=f"'{wrapper_key}' key not found",
                )
            )
        return {}, findings
    servers = data[wrapper_key]
    if not isinstance(servers, dict):
        findings.append(
            Finding(
                severity="ERROR",
                check="mcp",
                path=rel_path,
                message=f"'{wrapper_key}' must be an object",
            )
        )
        return {}, findings
    for name, entry in servers.items():
        if not isinstance(entry, dict):
            findings.append(
                Finding(
                    severity="WARNING",
                    check="mcp",
                    path=rel_path,
                    message=f"Server '{name}': entry must be an object, got {type(entry).__name__}",
                )
            )
            continue
        problem = server_problem(name, entry, claude_code=rel_path == ".mcp.json")
        if problem is not None:
            findings.append(Finding(severity="ERROR", check="mcp", path=rel_path, message=problem))
    return servers, findings


# The built-in server names Claude Code's MCP page lists as reserved; it skips a configured server with one of them.
CLAUDE_CODE_RESERVED_SERVER_NAMES = frozenset(
    {"workspace", "claude-in-chrome", "computer-use", "Claude Preview", "Claude Browser"}
)


def declared_type(entry: dict[str, Any]) -> str | None:
    """The entry's non-blank `type`, stripped and lowercased, or None when it declares none."""
    declared = entry.get("type")
    if isinstance(declared, str) and declared.strip():
        return declared.strip().lower()
    return None


# The server types Claude Code takes in .mcp.json, compared as written, with the field each needs, as `claude mcp list`
# answers: it skips a server of any other type, or without that field.
CLAUDE_CODE_SERVER_TYPES = {"stdio": "command", "http": "url", "streamable-http": "url", "sse": "url", "ws": "url"}
REMOTE_SERVER_TYPES = frozenset(CLAUDE_CODE_SERVER_TYPES) - {"stdio"}
OAUTH_SERVER_TYPES = REMOTE_SERVER_TYPES - {"ws"}
# The largest whole number a .mcp.json field takes, JavaScript's Number.MAX_SAFE_INTEGER.
LARGEST_WHOLE_NUMBER = 2**53 - 1
WHOLE_NUMBER = f"be a whole number from 1 to {LARGEST_WHOLE_NUMBER}"


def _is_strings(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _is_string_map(value: Any) -> bool:
    return isinstance(value, dict) and all(isinstance(item, str) for item in value.values())


def _is_whole_number(value: Any) -> bool:
    """Whether a value is a JSON number that is whole, 1000.0 as well as 1000, above 0, and none too large."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    return value == int(value) and 0 < value <= LARGEST_WHOLE_NUMBER


def _is_https(value: Any) -> bool:
    """Whether a string opens with https:// once cleaned as Claude Code cleans it, of the space around it and each tab
    and line break in it. Whether it is a URL is not judged."""
    return isinstance(value, str) and re.sub(r"[\t\n\r]", "", value).strip(JS_SPACE_CHARACTERS).startswith("https://")


class ServerField(NamedTuple):
    """A field of a .mcp.json server for whose value Claude Code skips it: the types it reads the field for, passing
    over it for any other, what the value must do, and whether a value does."""

    types: Collection[str]
    must: str
    accepts: Callable[[Any], bool]


# Each as `claude mcp list` answers for that type of server, a member of `oauth` by its dotted name, after `oauth`.
CLAUDE_CODE_SERVER_FIELDS = {
    "args": ServerField({"stdio"}, "be a list of strings", _is_strings),
    "env": ServerField({"stdio"}, "map names to strings", _is_string_map),
    "headers": ServerField(REMOTE_SERVER_TYPES, "map names to strings", _is_string_map),
    "headersHelper": ServerField(REMOTE_SERVER_TYPES, "be a string", lambda value: isinstance(value, str)),
    "alwaysLoad": ServerField(CLAUDE_CODE_SERVER_TYPES, "be true or false", lambda value: isinstance(value, bool)),
    "timeout": ServerField(CLAUDE_CODE_SERVER_TYPES, WHOLE_NUMBER, _is_whole_number),
    "oauth": ServerField(OAUTH_SERVER_TYPES, "be an object", lambda value: isinstance(value, dict)),
    "oauth.clientId": ServerField(OAUTH_SERVER_TYPES, "be a string", lambda value: isinstance(value, str)),
    "oauth.callbackPort": ServerField(OAUTH_SERVER_TYPES, WHOLE_NUMBER, _is_whole_number),
    "oauth.scopes": ServerField(
        OAUTH_SERVER_TYPES, "be a string that is not empty", lambda value: isinstance(value, str) and value != ""
    ),
    "oauth.authServerMetadataUrl": ServerField(OAUTH_SERVER_TYPES, "start with https://, in lower case", _is_https),
}


def server_problem(name: str, entry: dict[str, Any], *, claude_code: bool) -> str | None:
    """The first reason a server entry never loads, or None (`_server_problems`)."""
    problem = next(_server_problems(name, entry, claude_code=claude_code), None)
    return None if problem is None else f"Server '{name}': {problem}"


def _server_problems(name: str, entry: dict[str, Any], *, claude_code: bool) -> Iterator[str]:
    """Each reason a server entry never loads. Every file needs a command or a url; in .mcp.json, which Claude Code
    reads, also each part of a shape it skips, a type only an SDK host registers first."""
    has = {field: isinstance(entry.get(field), str) and bool(entry[field].strip()) for field in ("command", "url")}
    missing = None if any(has.values()) else "must have 'command' (STDIO/local) or 'url' (HTTP/SSE)"
    skipped = _skipped_type(entry, has) if claude_code else None
    yield from filter(None, (skipped, missing) if entry.get("type") == "sdk" else (missing, skipped))
    if claude_code:
        yield from _skipped_fields(entry, _read_type(entry, has))
    if claude_code and name in CLAUDE_CODE_RESERVED_SERVER_NAMES:
        yield "Claude Code reserves this name for a built-in server and skips it; rename it"


def _skipped_type(entry: dict[str, Any], has: dict[str, bool]) -> str | None:
    """What about a server's type has Claude Code skip the server, but for a server with neither a command nor a url
    for it to need."""
    kind = entry.get("type", "stdio")
    if kind == "sdk":
        return "declares type 'sdk', which only an SDK host application can register, so Claude Code skips it"
    if "type" not in entry and has["url"] and not has["command"]:
        return (
            "has a 'url' but no 'type', which Claude Code reads as stdio and skips; "
            'add "type": "http" (or "sse" / "ws") to this entry'
        )
    if not isinstance(kind, str):
        return "'type' must be a string, or Claude Code skips the server"
    if kind not in CLAUDE_CODE_SERVER_TYPES:
        return (
            f"Claude Code does not know the type '{kind}' and skips the server; its types are \"stdio\" for a "
            '\'command\' and "http", "sse", and "ws" for a \'url\', matched as written'
        )
    named_by = CLAUDE_CODE_SERVER_TYPES[kind]
    if has[named_by] or not any(has.values()):
        return None
    return f"type '{kind}' needs a '{named_by}', or Claude Code skips the server"


def _read_type(entry: dict[str, Any], has: dict[str, bool]) -> str:
    """The type whose fields a server is judged by: its own, or, for one Claude Code skips, the one its command, or else
    its url, calls for, and stdio, which Claude Code reads a server of no type as, where it has neither."""
    if _skipped_type(entry, has) is None:
        return str(entry.get("type", "stdio"))
    return "http" if has["url"] and not has["command"] else "stdio"


def _skipped_fields(entry: dict[str, Any], kind: str) -> Iterator[str]:
    """What about each field Claude Code reads for a server of type `kind` has it skip the server."""
    for key, rule in CLAUDE_CODE_SERVER_FIELDS.items():
        if kind not in rule.types:
            continue
        parent, _, member = key.rpartition(".")
        fields = entry.get(parent) if parent else entry
        if isinstance(fields, dict) and member in fields and not rule.accepts(fields[member]):
            yield f"'{key}' must {rule.must}, or Claude Code skips the server"


def _has_tools_allowlist(server: dict[str, Any]) -> bool:
    """Whether a server's `tools` names some of its tools rather than all of them."""
    return server.get("tools") is not None and server.get("tools") != ["*"]


def _move_to_mcp_json(name: str, server: dict[str, Any]) -> str:
    """What to do for a .github/mcp.json server that must move to .mcp.json, which Claude Code reads too and which
    cannot enforce a tools allowlist, naming each problem .mcp.json would then have with it."""
    changes = []
    if declared_type(server) == "local":
        server = {**server, "type": "stdio"}
        changes.append('as type "stdio", since Claude Code, which also reads that file, does not support "local"')
    if _has_tools_allowlist(server):
        changes.append(
            "without its tools allowlist, which that shared file cannot enforce, or keep the allowlist and have no "
            ".mcp.json here"
        )
    advice = ", ".join(["declare it in .mcp.json", *([", and ".join(changes)] if changes else [])])
    problems = "; ".join(_server_problems(name, server, claude_code=True))
    if not problems:
        return advice
    return f"{advice}; Claude Code also reads that file and would skip the server until this is fixed: {problems}"


def _check_ignored_github_mcp(
    root: Path,
    mcp_servers: dict[str, Any],
    github_mcp_servers: dict[str, Any],
) -> list[Finding]:
    """Each .github/mcp.json server Copilot CLI never loads because a .mcp.json is there, whatever that file holds."""
    if not found_file(root, root / ".mcp.json"):
        return []
    duplicates = set(mcp_servers) & set(github_mcp_servers)
    messages = [
        f"Duplicate server name '{dup}' — .mcp.json takes precedence, making .github/mcp.json entry unreachable"
        for dup in sorted(duplicates)
    ]
    messages.extend(
        f"Server '{name}': Copilot CLI ignores .github/mcp.json when the same directory has a .mcp.json, so it never "
        f"loads this server; {_move_to_mcp_json(name, github_mcp_servers[name])}"
        for name in sorted(set(github_mcp_servers) - duplicates)
        if isinstance(github_mcp_servers[name], dict)
    )
    return [Finding("ERROR", "mcp", ".github/mcp.json", message=message) for message in messages]


CODEX_CONFIG = ".codex/config.toml"


def _read_codex_mcp(root: Path) -> tuple[dict[str, dict[str, Any]], list[Finding]]:
    """Read the table-valued mcp_servers entries of .codex/config.toml, reporting what is not a table as
    read_mcp_json reports what is not an object."""
    servers, findings = codex_mcp_entries(root)
    return {name: server for name, server in servers.items() if isinstance(server, dict)}, findings


def codex_mcp_entries(root: Path) -> tuple[dict[str, Any], list[Finding]]:
    """Every mcp_servers entry of .codex/config.toml, a table or not, as read_mcp_json returns every entry of a JSON
    file, with a WARNING for each that is not a table. The handshake reads Codex servers through this, so it can name
    an entry that is not a server by its warning."""
    rel = CODEX_CONFIG
    path = root / rel
    try:
        if not config_at(root, path):
            return {}, []
        config = tomllib.loads(read_bytes(root, path).decode())
    # ValueError covers the decode errors, UnicodeError, and an over-long integer; RecursionError, deep TOML
    except (ValueError, RecursionError) as e:
        message = f"Invalid TOML: {e}"
    except OSError as e:
        message = f"Error reading config: {e}"
    else:
        servers = config.get("mcp_servers", {})
        if not isinstance(servers, dict):
            return {}, [Finding(severity="ERROR", check="mcp", path=rel, message="'mcp_servers' must be a table")]
        findings = [
            Finding(
                severity="WARNING",
                check="mcp",
                path=rel,
                message=f"Server '{name}': entry must be a table, got {type(server).__name__}",
            )
            for name, server in servers.items()
            if not isinstance(server, dict)
        ]
        return servers, findings
    return {}, [Finding(severity="ERROR", check="mcp", path=rel, message=message)]


def _check_codex_http_env(codex_servers: dict[str, dict[str, Any]]) -> list[Finding]:
    """env and env_vars configure a STDIO process, so a Codex server with a url must not carry them."""
    return [
        Finding(
            severity="ERROR",
            check="mcp",
            path=".codex/config.toml",
            message=f"Server '{name}': {key} is STDIO-only, must not be present on HTTP transport",
        )
        for name, server in codex_servers.items()
        if "url" in server
        for key in ("env", "env_vars")
        if key in server
    ]


def _check_manifest_transports(manifest: dict[str, Any]) -> list[Finding]:
    """Every manifest server's transport must be known and support each of its targets."""
    findings: list[Finding] = []
    for server in manifest.get("mcp_servers", []):
        name = server.get("name", "<unnamed>")
        transport = server.get("transport", "")
        if transport not in TRANSPORT_COMPATIBILITY:
            findings.append(
                Finding(
                    severity="ERROR",
                    check="mcp",
                    message=f"Server '{name}': unknown transport '{transport}'",
                )
            )
            continue
        supported = TRANSPORT_COMPATIBILITY[transport]
        findings.extend(
            Finding(
                severity="ERROR",
                check="mcp",
                message=f"Server '{name}': transport '{transport}' not supported for target '{target}'",
            )
            for target in server.get("targets", [])
            if target not in supported
        )
    return findings


def _check_copilot_local_tools(manifest: dict[str, Any], mcp_servers: dict[str, Any]) -> list[Finding]:
    """The shared .mcp.json cannot enforce a Copilot tool allowlist."""
    if "copilot_local" not in manifest_mcp_targets(manifest):
        return []
    return [
        Finding(
            severity="ERROR",
            check="mcp",
            path=".mcp.json",
            message=f"Server '{name}': copilot_local.tools allowlist cannot be enforced in shared .mcp.json",
        )
        for name, server in mcp_servers.items()
        if isinstance(server, dict) and _has_tools_allowlist(server)
    ]


def _copilot_repository_mcp_warnings(manifest: dict[str, Any]) -> list[Finding]:
    """Repository MCP lives in repository settings, which a static audit cannot read."""
    if "copilot_repository" not in manifest_mcp_targets(manifest):
        return []
    findings = [
        Finding(
            severity="WARNING",
            check="mcp",
            message="Copilot repository MCP (cloud agent/code review) "
            "configured via repository settings — cannot validate statically",
        )
    ]
    if "code_review" in manifest.get("surfaces", []):
        findings.append(
            Finding(
                severity="WARNING",
                check="mcp",
                message="Code-review tool set derived from repository allowlist "
                "intersected with readOnlyHint: true — cannot verify "
                "tool annotations statically",
            )
        )
    return findings


def _normalize_server(server: dict[str, Any]) -> dict[str, Any]:
    """The connection fields that every copy of one server must agree on."""
    return {key: server[key] for key in ("command", "args", "url", "cwd", "env") if key in server}


def _check_mcp_parity(sources: list[tuple[str, dict[str, Any]]]) -> list[Finding]:
    """Warn when one server name has different connection fields in two configuration files."""
    copies: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for source, servers in sources:
        for name, server in servers.items():
            if isinstance(server, dict):
                copies.setdefault(name, []).append((source, _normalize_server(server)))
    findings: list[Finding] = []
    for name, entries in copies.items():
        base_source, base = entries[0]
        for other_source, other in entries[1:]:
            if base != other:
                findings.append(
                    Finding(
                        severity="WARNING",
                        check="mcp",
                        message=f"Server '{name}': connection fields differ between {base_source} and {other_source}",
                    )
                )
    return findings


def check_mcp(root: Path, manifest: dict[str, Any]) -> list[Finding]:
    mcp_servers, findings = read_mcp_json(root, ".mcp.json")
    github_mcp_servers, github_findings = read_mcp_json(root, ".github/mcp.json")
    findings.extend(github_findings)
    findings.extend(_check_ignored_github_mcp(root, mcp_servers, github_mcp_servers))
    vscode_servers, vscode_findings = read_mcp_json(root, ".vscode/mcp.json")
    findings.extend(vscode_findings)
    codex_servers, codex_findings = _read_codex_mcp(root)
    findings.extend(codex_findings)
    findings.extend(_check_codex_http_env(codex_servers))
    findings.extend(_check_manifest_transports(manifest))
    findings.extend(_check_copilot_local_tools(manifest, mcp_servers))
    findings.extend(_copilot_repository_mcp_warnings(manifest))
    findings.extend(
        _check_mcp_parity(
            [
                (".mcp.json", mcp_servers),
                (".github/mcp.json", github_mcp_servers),
                (".vscode/mcp.json", vscode_servers),
                (".codex/config.toml", codex_servers),
            ]
        )
    )
    return findings


# ---------------------------------------------------------------------------
# Instruction layering
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class InstructionSources:
    """The instruction files at a repository's root that the layering checks consider."""

    claude_md: bool
    dot_claude_md: bool
    agents_md: bool
    agents_redirects: bool
    copilot_instructions: bool
    gemini_md: bool
    path_instructions: bool
    claude_rules: bool

    @property
    def project_claude_md(self) -> bool:
        """Whether the repository holds the project CLAUDE.md, at its root or at .claude/CLAUDE.md, the two places
        Claude Code's memory page reads it from, and so a CLAUDE.md for a redirect or a root file to stand beside."""
        return self.claude_md or self.dot_claude_md

    @property
    def redirects_to_nothing(self) -> bool:
        """Whether the root AGENTS.md only redirects to a CLAUDE.md the repository does not hold."""
        return self.agents_md and self.agents_redirects and not self.project_claude_md


def _instruction_sources(root: Path) -> InstructionSources:
    agents_md = found_file(root, root / "AGENTS.md")
    agents_redirects = False
    if agents_md:
        with contextlib.suppress(OSError, UnicodeError):
            agents_redirects = is_redirecting_agents_md(read_text(root, root / "AGENTS.md"))
    instructions = root / ".github/instructions"
    rules = root / CLAUDE_RULES
    return InstructionSources(
        claude_md=found_file(root, root / "CLAUDE.md"),
        dot_claude_md=found_file(root, root / ".claude/CLAUDE.md"),
        agents_md=agents_md,
        agents_redirects=agents_redirects,
        copilot_instructions=found_file(root, root / ".github/copilot-instructions.md"),
        gemini_md=found_file(root, root / "GEMINI.md"),
        # The inventory reports a link this walk skips.
        path_instructions=found_folder(root, instructions)
        and bool(walk_files(root, instructions, _is_path_instructions).paths),
        claude_rules=found_folder(root, rules) and bool(walk_files(root, rules, _is_markdown).paths),
    )


def _nested_files(root: Path, name: str) -> list[Path]:
    """Every file a runtime opens by this name below the repository root, outside SKIPPED_FOLDERS and nested
    checkouts, as `named_walk` recognizes it."""
    return [path for path in named_files(root, name) if path.parent != root]


# The most nested files a finding names before it says how many more there are.
NAMED_NESTED = 5


def _nested_listed(root: Path, paths: list[Path]) -> str:
    """The paths a finding names, sorted, and how many more there are; "" for none."""
    names = sorted(path.relative_to(root).as_posix() for path in paths)
    return listed_names(names, limit=NAMED_NESTED, line=str)


def _redirects_to_no_claude_md(root: Path, nested: Path) -> bool:
    """Whether a nested file is an AGENTS.md that only redirects to a CLAUDE.md found neither in its folder nor in one
    above it, up to the root, and so gives no instructions. One that cannot be read is none, as at the root."""
    if nested.name.casefold() != "agents.md":
        return False
    try:
        if not is_redirecting_agents_md(read_text(root, nested)):
            return False
    except (OSError, UnicodeError):
        return False
    folders = nested.parents[: len(nested.relative_to(root).parts)]
    return not any(found_file(root, folder / rel) for folder in folders for rel in ("CLAUDE.md", ".claude/CLAUDE.md"))


# The nested files Copilot CLI discovers, but path-specific instructions; the last only in a .github folder.
COPILOT_NESTED_FILES = ("AGENTS.md", "CLAUDE.md", "GEMINI.md", "copilot-instructions.md")


def _copilot_nested(root: Path, names: Collection[str], unread: list[Finding]) -> list[Path]:
    """The nested files of these names, some of COPILOT_NESTED_FILES, that give a Copilot surface instructions: neither
    one of whitespace alone nor a redirect to nothing. One that cannot be read counts as a source, and its inventory
    ERROR is added to `unread`."""
    sources = []
    for nested in named_files(root, *names):
        if nested.parent == root or _redirects_to_no_claude_md(root, nested):
            continue
        if nested.name.casefold() == "copilot-instructions.md" and nested.parent.name != ".github":
            continue
        try:
            if not read_text(root, nested).strip():
                continue
        except (OSError, UnicodeError) as error:
            unread.append(_unreadable_finding(root, nested, error))
        sources.append(nested)
    return sources


def _copilot_nested_clause(root: Path, paths: list[Path]) -> str:
    """Where the nested files a Copilot surface reads apply, naming them; "" for none."""
    listed = _nested_listed(root, paths)
    return listed and f"nested files apply only to work in their part of the repository: {listed}"


def _only_nested_finding(agent: str, clause: str) -> Finding:
    """The INFO for a Copilot surface whose only sources are the nested files `clause` names."""
    return Finding("INFO", "layering", message=f"{agent}: no instruction sources at the root — {clause}")


# The files Codex looks for in each directory from the project root to its working directory, before the fallbacks
# its project_doc_fallback_filenames setting names: it takes the first that exists, at most one per directory.
CODEX_INSTRUCTION_FILES = ("AGENTS.override.md", "AGENTS.md")
CODEX_FALLBACK_SETTING = "project_doc_fallback_filenames"
# Codex stops adding instructions at this many bytes unless its configuration sets another value.
CODEX_SIZE_SETTING = "project_doc_max_bytes"
CODEX_DEFAULT_MAX_BYTES = 32 * 1024


def _codex_config(root: Path) -> dict[str, Any]:
    """The repository's .codex/config.toml, or nothing when it cannot be read; check_mcp reports that."""
    try:
        return tomllib.loads(read_bytes(root, root / CODEX_CONFIG).decode())
    # ValueError covers the decode errors, UnicodeError, and an over-long integer; RecursionError, deep TOML
    except (OSError, ValueError, RecursionError):
        return {}


def _codex_max_bytes(root: Path) -> int:
    """The instruction size cap the repository's .codex/config.toml gives Codex, or Codex's default. A user's own
    Codex configuration may set another, which a static audit cannot read."""
    cap = _codex_config(root).get(CODEX_SIZE_SETTING)
    if isinstance(cap, int) and not isinstance(cap, bool) and cap > 0:
        return cap
    return CODEX_DEFAULT_MAX_BYTES


def _codex_fallback_filenames(root: Path) -> list[str]:
    """The fallback names the repository's .codex/config.toml gives Codex, keeping only the plain file names Codex
    keeps. A config that cannot be read names none. A user's own Codex configuration may name others, which a static
    audit cannot read."""
    names = _codex_config(root).get(CODEX_FALLBACK_SETTING, [])
    if not isinstance(names, list):
        return []
    return [
        name
        for name in names
        if isinstance(name, str)
        and name not in ("", ".", "..", *CODEX_INSTRUCTION_FILES)
        and not any(character in name for character in "/\\:\0")
    ]


class CodexChoice(NamedTuple):
    """The instruction file Codex chooses in a folder, whether it holds text, and the inventory ERROR for one the audit
    cannot read, but for one behind a link that leads out of the root, whose link the inventory names."""

    name: str
    holds_text: bool
    unread: tuple[Finding, ...] = ()


def _codex_choice(root: Path, directory: Path, fallbacks: list[str]) -> CodexChoice | None:
    """The file Codex chooses in `directory`, or None when it chooses none.

    Codex takes the first of its instruction files and fallbacks that exists and skips it, without trying the next,
    when it holds only whitespace; it reads bytes, so no file is undecodable to it. A file this audit must not read, one
    behind a link that leads out of the root or one it cannot open, counts as holding text.
    """
    for name in (*CODEX_INSTRUCTION_FILES, *fallbacks):
        candidate = as_spelled(root, directory / name)
        try:
            if not file_at(root, candidate):
                continue
            return CodexChoice(name, bool(read_bytes(root, candidate).decode("utf-8", "replace").strip()))
        except OutsideLinkError:
            return CodexChoice(name, holds_text=True)
        except OSError as error:
            if isinstance(error, NotAFile) and error.errno == errno.EISDIR:
                continue  # a folder by the name holds no instructions, so the next name is tried
            return CodexChoice(name, holds_text=True, unread=(_unreadable_finding(root, candidate, error),))
    return None


def no_source_severity(scheme: bool) -> str:
    """The severity of the layering finding that a runtime or surface in scope has no instruction source it can read:
    an ERROR where the generator scheme governs the repository and declares what it serves; elsewhere a WARNING, by the
    maintainer's decision, since an agent with no instruction file still works, so the gap breaks nothing."""
    return "ERROR" if scheme else "WARNING"


def _codex_layering_finding(severity: str, message: str, path: str | None = None) -> list[Finding]:
    return [Finding(severity=severity, check="layering", path=path, message=message)]


def _layering_codex(
    root: Path, sources: InstructionSources, no_source: str = "ERROR", *, scheme: bool = True
) -> list[Finding]:
    """The root file Codex loads, whether CLAUDE.md reaches it through that file, and whether Codex reads it whole;
    with none, a finding of severity `no_source`."""
    choice = _codex_choice(root, root, _codex_fallback_filenames(root))
    unread = list(choice.unread) if choice is not None else []
    findings = _codex_root_selection(root, sources, choice, no_source, unread, scheme=scheme)
    if choice is not None and choice.holds_text:
        findings.extend(_codex_size(root, choice.name))
    return [*findings, *unread]


def _codex_size(root: Path, name: str) -> list[Finding]:
    """A root file over the cap is read in part. A user's own Codex configuration may raise the cap, so the finding is
    a warning; a file behind a link that leads out of the root is not measured, and one whose size cannot be read is
    an ERROR, never measured as within the cap."""
    path = root / name
    if outside_link(root, path) is not None:
        return []
    try:
        size = tree_reader(root).status(path).st_size
    except OSError as error:
        return _codex_layering_finding(
            "ERROR",
            f"Codex: the size of the root {name} cannot be read ({flat_text(error.strerror or str(error))}), so whether"
            " Codex reads it whole is not known",
            name,
        )
    cap = _codex_max_bytes(root)
    if size <= cap:
        return []
    return _codex_layering_finding(
        "WARNING",
        f"Codex: the root {name} is {size} bytes, over the {cap}-byte {CODEX_SIZE_SETTING} cap"
        f" — Codex reads only its first {cap} bytes",
        name,
    )


def _redirect_finding(agent: str, sources: InstructionSources, no_source: str, nested: str) -> list[Finding]:
    """A root AGENTS.md that only redirects to CLAUDE.md: the adapter, or, with no project CLAUDE.md, a redirect to
    nothing, which leaves the agent no root instructions but the redirect, so a finding of severity `no_source`, with
    the clause `nested` where nested files give it some."""
    if sources.project_claude_md:
        return [Finding("INFO", "layering", message=f"{agent}: AGENTS.md adapter redirects to CLAUDE.md")]
    return [
        Finding(
            no_source,
            "layering",
            "AGENTS.md",
            message=f"{agent}: AGENTS.md redirects to CLAUDE.md, which is missing — "
            + (nested or f"the redirect is all {agent} loads"),
        )
    ]


def _effective_sources(agent: str, names: list[str], sources: InstructionSources) -> Finding:
    """The sources a surface combines, and a root AGENTS.md that redirects to nothing beside them, which no other
    finding names where Codex loads an override in its place."""
    redirect = " — AGENTS.md redirects to CLAUDE.md, which is missing, so it adds none"
    message = f"{agent}: effective sources: {', '.join(names)}{redirect if sources.redirects_to_nothing else ''}"
    return Finding("INFO", "layering", message=message)


def _codex_nested_clause(root: Path, unread: list[Finding]) -> str:
    """Which sessions load the nested files Codex takes instructions from, naming them, or "" for none: in each folder
    the file it chooses, where that holds text and is no redirect to nothing. The ERROR for each the audit cannot read
    is added to `unread`."""
    fallbacks = _codex_fallback_filenames(root)
    folders = {path.parent for path in named_files(root, *CODEX_INSTRUCTION_FILES, *fallbacks)} - {root}
    nested = []
    for folder in folders:
        choice = _codex_choice(root, folder, fallbacks)
        if choice is None:
            continue
        unread.extend(choice.unread)
        if choice.holds_text and not _redirects_to_no_claude_md(root, folder / choice.name):
            nested.append(folder / choice.name)
    listed = _nested_listed(root, nested)
    return listed and f"only a session started in or below the folder of a nested file loads that file: {listed}"


def _codex_root_selection(
    root: Path,
    sources: InstructionSources,
    choice: CodexChoice | None,
    no_source: str,
    unread: list[Finding],
    *,
    scheme: bool,
) -> list[Finding]:
    """The root file Codex chooses, and whether CLAUDE.md reaches it through that file, with the ERROR for each nested
    file read in its place that the audit cannot read added to `unread`.

    A root AGENTS.override.md beside the project CLAUDE.md masks it, an ERROR where the generator scheme governs the
    repository. Outside the scheme, by the maintainer's decision, it is a WARNING where a root AGENTS.md redirects to
    CLAUDE.md, which shows its author meant Codex to follow it, and otherwise an INFO, since nothing there declares
    that Codex should read CLAUDE.md."""
    if choice is None:
        nested = _codex_nested_clause(root, unread)
        if sources.claude_md:
            return _codex_layering_finding(
                "WARNING",
                "Codex: no AGENTS.md at the root, and .codex/config.toml does not name CLAUDE.md in"
                f" {CODEX_FALLBACK_SETTING} — Codex loads CLAUDE.md only when a user's own configuration names it"
                + (nested and f"; {nested}"),
            )
        return _codex_layering_finding(
            no_source,
            "Codex: no AGENTS.override.md, AGENTS.md, or CLAUDE.md at the root — "
            + (nested or "no instructions available"),
        )
    name, holds_text = choice.name, choice.holds_text
    if name == "AGENTS.override.md" and sources.agents_md and sources.agents_redirects and sources.project_claude_md:
        if not scheme:
            return _codex_layering_finding(
                "WARNING",
                "AGENTS.override.md masks the AGENTS.md redirect to CLAUDE.md — Codex will not load CLAUDE.md through"
                " the redirect",
                name,
            )
        return _codex_layering_finding(
            "ERROR",
            "AGENTS.override.md masks the generated AGENTS.md adapter"
            " — Codex will not load CLAUDE.md through the adapter",
            name,
        )
    if (
        scheme
        and name == "AGENTS.override.md"
        and sources.agents_md
        and sources.agents_redirects
        and not sources.project_claude_md
    ):
        # The scheme requires the CLAUDE.md its adapter redirects to: the override masks the adapter, and with no
        # CLAUDE.md the adapter would load nothing, so the missing source is the ERROR the override must not hide.
        return _codex_layering_finding(
            "ERROR",
            "AGENTS.override.md masks the generated AGENTS.md adapter, and the CLAUDE.md the adapter redirects to is"
            " missing",
            name,
        )
    if not holds_text:
        # A root file Codex chooses and skips leaves it no root instructions: a missing source.
        nested = _codex_nested_clause(root, unread)
        return _codex_layering_finding(
            no_source,
            f"Codex: the root {name} is empty — Codex chooses it, skips it, and loads no root instructions"
            + (nested and f"; {nested}"),
            name,
        )
    if name == "AGENTS.md" and sources.agents_redirects:
        # Beside the project CLAUDE.md the redirect is the adapter, whose finding names no nested file, so none is read.
        nested = "" if sources.project_claude_md else _codex_nested_clause(root, unread)
        return _redirect_finding("Codex", sources, no_source, nested)
    if not scheme and not sources.project_claude_md:
        # Outside the generator scheme, without a project CLAUDE.md there is none for the file Codex chooses to leave
        # unloaded: it is the source. The scheme requires its CLAUDE.md, so there these findings stand.
        return _codex_layering_finding("INFO", f"Codex: effective root source: {name}", name)
    if name == "AGENTS.override.md" and not scheme:
        return _codex_layering_finding(
            "INFO", "Codex: effective root source: AGENTS.override.md, which Codex loads in place of CLAUDE.md", name
        )
    if name == "AGENTS.override.md":
        return _codex_layering_finding(
            "ERROR",
            "AGENTS.override.md masks CLAUDE.md — Codex loads the root override instead of AGENTS.md or a fallback",
            name,
        )
    if name == "AGENTS.md":
        return _codex_layering_finding(
            "WARNING", "Codex: non-redirecting AGENTS.md — CLAUDE.md not loaded through adapter"
        )
    if name == "CLAUDE.md":
        return _codex_layering_finding(
            "INFO",
            f"Codex: no AGENTS.md at the root, CLAUDE.md loaded as a {CODEX_FALLBACK_SETTING} entry in"
            " .codex/config.toml",
        )
    return _codex_layering_finding(
        "WARNING",
        f"Codex: no AGENTS.md at the root, {name} loaded as a {CODEX_FALLBACK_SETTING} entry in .codex/config.toml"
        " — CLAUDE.md not loaded",
        name,
    )


def _nested_codex_instructions(root: Path, sources: InstructionSources) -> list[Finding]:
    """Codex concatenates instruction files from the root to the working directory."""
    findings = [
        Finding(
            severity="WARNING",
            check="layering",
            path=override.relative_to(root).as_posix(),
            message="Nested AGENTS.override.md takes precedence over "
            "AGENTS.md in this subtree — review for conflicting "
            "guidance with the root adapter",
        )
        for override in _nested_files(root, "AGENTS.override.md")
    ]
    if not (sources.agents_md and sources.agents_redirects and sources.project_claude_md):
        # A root adapter is one only while the CLAUDE.md it redirects to is there: a redirect to a missing one gives
        # a nested AGENTS.md no root instructions to conflict with.
        return findings
    for nested in _nested_files(root, "AGENTS.md"):
        if found_file(root, nested.parent / "AGENTS.override.md"):
            continue  # Codex takes the override beside it, which the warning above names; the inventory reports one
            # it cannot examine
        try:
            if is_redirecting_agents_md(read_text(root, nested)):
                continue
        except (OSError, UnicodeError):
            continue
        findings.append(
            Finding(
                severity="WARNING",
                check="layering",
                path=nested.relative_to(root).as_posix(),
                message="Nested AGENTS.md adds instructions alongside "
                "the root adapter in this subtree — review "
                "for conflicting or redundant guidance",
            )
        )
    return findings


def _copilot_cli_sources(sources: InstructionSources) -> list[str]:
    """The instruction files and folders Copilot CLI and the Copilot app load, in the order their finding names them:
    a root AGENTS.md that only redirects to a CLAUDE.md the repository does not hold is none."""
    return [
        name
        for name, present in (
            ("CLAUDE.md", sources.claude_md),
            (".claude/CLAUDE.md", sources.dot_claude_md),
            ("AGENTS.md", sources.agents_md and not sources.redirects_to_nothing),
            (".github/copilot-instructions.md", sources.copilot_instructions),
            ("GEMINI.md", sources.gemini_md),
            (".github/instructions", sources.path_instructions),
            (CLAUDE_RULES, sources.claude_rules),
        )
        if present
    ]


def _copilot_cli_nested_clause(root: Path, unread: list[Finding]) -> str:
    """The clause for the nested files Copilot CLI discovers on the path of a file it works on, but path-specific
    instructions, with each it cannot read added to `unread`."""
    return _copilot_nested_clause(root, _copilot_nested(root, COPILOT_NESTED_FILES, unread))


def _layering_copilot_cli(root: Path, sources: InstructionSources, no_source: str) -> list[Finding]:
    """The instruction files Copilot CLI and the Copilot app load: its command reference reads the rules under
    .claude/rules the way it reads .github/instructions. A root AGENTS.md that only redirects to a CLAUDE.md the
    repository does not hold is no source of its own; when the root holds no other, it is a finding of severity
    `no_source`, as for Codex."""
    effective = _copilot_cli_sources(sources)
    unread: list[Finding] = []
    if sources.redirects_to_nothing and not effective:
        first = _redirect_finding("Copilot CLI/app", sources, no_source, _copilot_cli_nested_clause(root, unread))[0]
    elif effective:
        first = _effective_sources("Copilot CLI/app", effective, sources)
    elif nested := _copilot_cli_nested_clause(root, unread):
        first = _only_nested_finding("Copilot CLI/app", nested)
    else:
        first = Finding(
            severity=no_source, check="layering", message="Copilot CLI/app: no instruction sources available"
        )
    return [
        first,
        Finding(
            severity="WARNING",
            check="layering",
            message="Copilot CLI/app folder trust status cannot be determined "
            "statically — .mcp.json silently skipped in untrusted directories",
        ),
        *unread,
    ]


def _layering_jetbrains(sources: InstructionSources) -> list[Finding]:
    """JetBrains cannot read CLAUDE.md: it reads personal instructions and Copilot's repository instruction files."""
    if sources.copilot_instructions:
        return [
            Finding(severity="INFO", check="layering", message="JetBrains: .github/copilot-instructions.md available")
        ]
    if sources.path_instructions:
        return [
            Finding(
                severity="INFO",
                check="layering",
                message="JetBrains: path-specific instructions without .github/copilot-instructions.md",
            )
        ]
    return [
        Finding(
            severity="ERROR",
            check="layering",
            message="JetBrains: no .github/copilot-instructions.md or "
            "path-specific instructions — JetBrains cannot "
            "load CLAUDE.md directly",
        )
    ]


def _cloud_agent_selection(
    root: Path, sources: InstructionSources, no_source: str, unread: list[Finding], *, scheme: bool
) -> Finding:
    """The one root agent instruction file the cloud agent selects, or, with none that holds instructions, the files of
    Copilot's own it reads beside one, with the ERROR for each nested file it names and cannot read added to
    `unread`."""
    no_agent_file = not (sources.agents_md or sources.claude_md or sources.gemini_md)
    copilot_files = _copilot_files(sources)
    if copilot_files and (sources.redirects_to_nothing or no_agent_file):
        return _effective_sources("Cloud agent", copilot_files, sources)
    nested = ""
    if sources.redirects_to_nothing or no_agent_file:
        nested = _copilot_nested_clause(root, _copilot_nested(root, ("AGENTS.md",), unread))
    if sources.redirects_to_nothing and sources.gemini_md:
        return Finding(
            no_source,
            "layering",
            "AGENTS.md",
            message="Cloud agent: AGENTS.md redirects to CLAUDE.md, which is missing, and GitHub's pages do not say "
            "whether it or the GEMINI.md beside it is read — "
            + (nested or "the redirect may be all Cloud agent loads"),
        )
    if sources.agents_md and sources.agents_redirects:
        return _redirect_finding("Cloud agent", sources, no_source, nested)[0]
    if not scheme and sources.agents_md and not sources.project_claude_md:
        # Outside the generator scheme, without a project CLAUDE.md there is none for AGENTS.md to leave unloaded: it is
        # the source. The scheme requires its CLAUDE.md, so there the finding that names it stands.
        return Finding("INFO", "layering", "AGENTS.md", message="Cloud agent: effective root source: AGENTS.md")
    if sources.agents_md:
        return Finding(
            severity="INFO",
            check="layering",
            message="Cloud agent: non-redirecting AGENTS.md — CLAUDE.md not loaded directly",
        )
    if sources.claude_md:
        return Finding(
            severity="INFO",
            check="layering",
            message="Cloud agent: no AGENTS.md at the root, CLAUDE.md selected directly",
        )
    if sources.gemini_md:
        return Finding(
            severity="INFO",
            check="layering",
            message="Cloud agent: no AGENTS.md or CLAUDE.md at the root, GEMINI.md selected as alternative",
        )
    if nested:
        return _only_nested_finding("Cloud agent", nested)
    return Finding(
        severity=no_source,
        check="layering",
        message="Cloud agent: no AGENTS.md, CLAUDE.md, GEMINI.md, or Copilot instructions at the root — no "
        "instructions available",
    )


def _layering_cloud_agent(root: Path, sources: InstructionSources, no_source: str, *, scheme: bool) -> list[Finding]:
    """The cloud agent's root selection, and the nested AGENTS.md files that supersede the root adapter, which is one
    only while the CLAUDE.md it redirects to is there: a redirect to a missing one is no source to supersede."""
    unread: list[Finding] = []
    selection = _cloud_agent_selection(root, sources, no_source, unread, scheme=scheme)
    findings = [selection, *unread]
    if sources.agents_md and sources.agents_redirects and sources.project_claude_md:
        findings.extend(
            Finding(
                severity="WARNING",
                check="layering",
                path=nested.relative_to(root).as_posix(),
                message="Nested AGENTS.md supersedes root adapter for cloud agent sessions in this subtree",
            )
            for nested in _nested_files(root, "AGENTS.md")
        )
    return findings


def _code_review_sources(root: Path, sources: InstructionSources) -> list[str]:
    """The instruction files and folder Copilot code review reads, in the order its finding names them: a root
    AGENTS.md that only redirects adds nothing of its own."""
    return [
        name
        for name, present in (
            ("AGENTS.md", sources.agents_md and not sources.agents_redirects),
            ("CLAUDE.md", sources.claude_md),
            ("GEMINI.md", sources.gemini_md),
            ("REVIEW.md", found_file(root, root / "REVIEW.md")),
            (".github/copilot-instructions.md", sources.copilot_instructions),
            (".github/instructions", sources.path_instructions),
        )
        if present
    ]


def _claude_md_files(sources: InstructionSources) -> list[str]:
    """The project's CLAUDE.md, at the root, in .claude, or both, which a redirecting AGENTS.md sends an agent to."""
    return [
        name
        for name, present in (("CLAUDE.md", sources.claude_md), (".claude/CLAUDE.md", sources.dot_claude_md))
        if present
    ]


def _claude_code_sources(root: Path, sources: InstructionSources) -> list[str]:
    """The project files Claude Code's memory page has it load: CLAUDE.md, .claude/CLAUDE.md, CLAUDE.local.md, and the
    rules below .claude/rules, and a root AGENTS.md only where none of the three files is there, which it reads in
    their place (provenance.json's AGENTS.md passage)."""
    local = found_file(root, root / CLAUDE_LOCAL_MD)
    in_place = sources.agents_md and not (sources.project_claude_md or local)
    return [
        name
        for name, present in (
            ("CLAUDE.md", sources.claude_md),
            (".claude/CLAUDE.md", sources.dot_claude_md),
            (CLAUDE_LOCAL_MD, local),
            (CLAUDE_RULES, sources.claude_rules),
            (CLAUDE_AGENTS_MD, in_place),
        )
        if present
    ]


def _codex_sources(root: Path, sources: InstructionSources) -> list[str]:
    """The root file Codex loads, as its layering finding chooses it, and the CLAUDE.md it redirects to when it is an
    AGENTS.md that only redirects; none when Codex chooses no file or skips the one it chooses as empty."""
    choice = _codex_choice(root, root, _codex_fallback_filenames(root))
    if choice is None or not choice.holds_text:
        return []
    name = choice.name
    return [name, *(_claude_md_files(sources) if name == "AGENTS.md" and sources.agents_redirects else [])]


def _cloud_agent_sources(sources: InstructionSources) -> list[str]:
    """The root file the cloud agent selects, as its layering finding does: AGENTS.md, with the CLAUDE.md a redirecting
    one sends it to, else CLAUDE.md, else GEMINI.md; and Copilot's own files, which it reads beside that one."""
    copilot_files = _copilot_files(sources)
    if sources.agents_md:
        return ["AGENTS.md", *(_claude_md_files(sources) if sources.agents_redirects else []), *copilot_files]
    selected = next(
        ([name] for name, present in (("CLAUDE.md", sources.claude_md), ("GEMINI.md", sources.gemini_md)) if present),
        [],
    )
    return [*selected, *copilot_files]


def _copilot_files(sources: InstructionSources) -> list[str]:
    """The instruction file and folder of Copilot's own, which are all JetBrains reads."""
    return [
        name
        for name, present in (
            (".github/copilot-instructions.md", sources.copilot_instructions),
            (".github/instructions", sources.path_instructions),
        )
        if present
    ]


def _vscode_sources(root: Path, sources: InstructionSources) -> list[str]:
    """The repository files VS Code reads as its settings allow, as check 7's table in audit-policy.md gives them."""
    return [
        name
        for name, present in (
            ("CLAUDE.md", sources.claude_md),
            (".claude/CLAUDE.md", sources.dot_claude_md),
            (CLAUDE_LOCAL_MD, found_file(root, root / CLAUDE_LOCAL_MD)),
            ("AGENTS.md", sources.agents_md),
            (CLAUDE_RULES, sources.claude_rules),
        )
        if present
    ] + _copilot_files(sources)


def review_files(root: Path, scope: dict[str, Any]) -> list[ReviewFile]:
    """The files the skill's step 2 reads for contradictions: each source a runtime or surface in `scope` loads, as
    its layering check resolves it (Claude Code's memory files, Codex's and the cloud agent's root selection, the
    sources JetBrains reads, and the effective sources of Copilot CLI and app, code review, and VS Code, behind its
    settings), a folder by the files
    its own walk finds, which leaves out a link that leads out, a nested checkout, and a loop. A fixed file behind a
    link that leads out, which the runtime loads, or one a line cannot print as it is, is listed with why step 2 must
    not open it, so the skill reads only what the engine would read itself."""
    surfaces = set(scope.get("surfaces", []))
    sources = _instruction_sources(root)
    names: set[str] = set()
    if "claude" in set(scope.get("runtimes", [])):
        names.update(_claude_code_sources(root, sources))
    if "codex" in set(scope.get("runtimes", [])):
        names.update(_codex_sources(root, sources))
    if {"copilot_cli", "copilot_app"} & surfaces:
        names.update(_copilot_cli_sources(sources))
    if "vscode" in surfaces:
        names.update(_vscode_sources(root, sources))
    if "jetbrains" in surfaces:
        names.update(_copilot_files(sources))
    if "cloud_agent" in surfaces:
        names.update(_cloud_agent_sources(sources))
    if "code_review" in surfaces:
        names.update(_code_review_sources(root, sources))
    paths: set[Path] = set()
    for name in names:
        if name == ".github/instructions":
            paths.update(walk_files(root, root / name, _is_path_instructions).paths)
        elif name == CLAUDE_RULES:
            paths.update(walk_files(root, root / name, _is_markdown).paths)
        else:
            paths.add(root / name)
    return [_review_file(root, path) for path in sorted(paths, key=lambda path: path.relative_to(root).as_posix())]


def _review_file(root: Path, path: Path) -> ReviewFile:
    """`path` as step 2 may read it, or with why it must not: behind a link that leads out, with a step that cannot be
    examined, refused by the engine's own read, as one that is not a regular file or is past the reader's bound, which
    a list made from the files present can still name, or one a line cannot print as it is."""
    relative = path.relative_to(root).as_posix()
    try:
        _refuse_outside_link(root, path)
    except OSError as error:
        # OutsideLinkError names the link; any other error is a step whose kind could not be examined.
        reason = str(error) if isinstance(error, OutsideLinkError) else f"it cannot be examined: {error}"
        return ReviewFile(relative, reason)
    try:
        read_bytes(root, path)
    except OSError as error:
        return ReviewFile(relative, f"it cannot be read: {error}")
    if not prints_as_is(relative, flat_text):
        return ReviewFile(relative, UNPRINTABLE_REASON)
    return ReviewFile(relative)


def _layering_code_review(root: Path, sources: InstructionSources) -> list[Finding]:
    """Code review reads a root AGENTS.md, CLAUDE.md, GEMINI.md, REVIEW.md, copilot-instructions, and path-specific
    instructions from the pull request's head branch, so a redirect-only AGENTS.md adds nothing of its own but the
    CLAUDE.md it names is read directly."""
    review_sources = _code_review_sources(root, sources)
    if review_sources:
        first = _effective_sources("Code review", review_sources, sources)
    else:
        first = Finding(
            severity="ERROR",
            check="layering",
            message="Code review: no project instructions it can read — no CLAUDE.md, GEMINI.md, or "
            "REVIEW.md at the root, no Copilot instructions, and the root AGENTS.md "
            + ("only redirects to CLAUDE.md" if sources.agents_md else "is absent"),
        )
    findings = [
        first,
        *_code_review_lengths(root, [name for name in review_sources if name != ".github/instructions"], sources),
        Finding(
            severity="WARNING",
            check="layering",
            message="Code-review custom-instructions enablement cannot be verified statically",
        ),
        Finding(
            severity="WARNING",
            check="trust-boundary",
            message="Copilot code review loads instructions, agents, and skills from the PR head; "
            "this is advisory context, not a trusted-base or trusted-ref review contract",
        ),
    ]
    if found_folder(root, root / ".github/skills"):
        findings.append(
            Finding(
                severity="INFO",
                check="layering",
                path=".github/skills",
                message="Code review can use relevant .github/skills entries; .claude/skills "
                "and .agents/skills are not its documented automatic skill location",
            )
        )
    return findings


# GitHub's customize-code-review page: limit any single instruction file to about this many lines, beyond which the
# quality of its reviews may deteriorate.
CODE_REVIEW_MAX_LINES = 1000


def _code_review_lengths(root: Path, names: list[str], sources: InstructionSources) -> list[Finding]:
    """A WARNING for each instruction file code review reads that is longer than its page advises: the fixed files it
    found, and each path-specific instruction file. The inventory reports a fixed one it cannot read; a path-specific
    one it cannot read is an ERROR here."""
    paths = [root / name for name in names]
    if sources.path_instructions:
        paths += sorted(walk_files(root, root / ".github/instructions", _is_path_instructions).paths)
    findings: list[Finding] = []
    for path in paths:
        rel = path.relative_to(root).as_posix()
        text = read_text_or_none(root, path)
        if text is None:
            if rel not in names:
                findings.append(
                    Finding("ERROR", "layering", rel, message="Could not read, so its length was not checked")
                )
            continue
        lines = len(text_lines(text))
        if lines > CODE_REVIEW_MAX_LINES:
            findings.append(
                Finding(
                    "WARNING",
                    "layering",
                    rel,
                    message=f"{lines} lines, over the about {CODE_REVIEW_MAX_LINES:,} lines GitHub advises for one "
                    "instruction file Copilot code review reads; beyond it the quality of its reviews may deteriorate",
                )
            )
    return findings


def _claude_md_unread_by_codex(root: Path) -> list[Finding]:
    """Outside the generator scheme, a root CLAUDE.md where no file shows Codex: a fact about what Codex loads, which
    changes no result, by the maintainer's decision, with the nested files it loads, and the ERROR for each of those
    the audit cannot read. Where a file shows Codex, its root selection reports the same."""
    unread: list[Finding] = []
    nested = _codex_nested_clause(root, unread)
    note = Finding(
        severity="INFO",
        check="layering",
        path="CLAUDE.md",
        message="Codex: loads none of CLAUDE.md's instructions — it reads AGENTS.override.md or AGENTS.md, and"
        f" CLAUDE.md only where .codex/config.toml names it in {CODEX_FALLBACK_SETTING}, and the root has none of them"
        + (nested and f"; {nested}"),
    )
    return [note, *unread]


def check_instruction_layering(root: Path, manifest: dict[str, Any], *, scheme: bool = True) -> list[Finding]:
    """Each surface in scope resolved by its own algorithm; a runtime or surface with no source it reads is a finding
    of `no_source_severity(scheme)`."""
    surfaces = set(manifest.get("surfaces", []))
    sources = _instruction_sources(root)
    no_source = no_source_severity(scheme)
    findings: list[Finding] = []
    if "codex" in set(manifest.get("runtimes", [])):
        findings.extend(_layering_codex(root, sources, no_source, scheme=scheme))
        findings.extend(_nested_codex_instructions(root, sources))
    elif not scheme and sources.claude_md:
        findings.extend(_claude_md_unread_by_codex(root))
    if {"copilot_cli", "copilot_app"} & surfaces:
        findings.extend(_layering_copilot_cli(root, sources, no_source))
    if "jetbrains" in surfaces:
        findings.extend(_layering_jetbrains(sources))
    if "cloud_agent" in surfaces:
        findings.extend(_layering_cloud_agent(root, sources, no_source, scheme=scheme))
    if "code_review" in surfaces:
        findings.extend(_layering_code_review(root, sources))
    if {"copilot_cli", "copilot_app", "cloud_agent", "code_review"} & surfaces:
        findings.append(
            Finding(
                severity="WARNING",
                check="runtime",
                message="Copilot repository settings, organization policy, authentication, model availability, "
                "runtime enablement, and actual operational use cannot be verified statically",
            )
        )
    if "vscode" in surfaces:
        findings.append(
            Finding(
                severity="WARNING",
                check="layering",
                message="VS Code instruction settings (chat.useClaudeMdFile, "
                "chat.useAgentsMdFile, useInstructionFiles, "
                "includeApplyingInstructions) cannot be verified statically",
            )
        )
    return findings


# ---------------------------------------------------------------------------
# Claude Code's project configuration
# ---------------------------------------------------------------------------

CLAUDE_SETTINGS = ".claude/settings.json"
CLAUDE_RULES = ".claude/rules"
# The memory page's target length for a CLAUDE.md file or a rule.
CLAUDE_MD_TARGET_LINES = 200
# The permissions defaultMode values the settings reference lists, and those it says do not take effect from project
# or local settings.
CLAUDE_DEFAULT_MODES = frozenset({"default", "acceptEdits", "plan", "auto", "dontAsk", "bypassPermissions", "manual"})
PROJECT_INEFFECTIVE_MODES = ("auto", "bypassPermissions")
# The permissions entries the permissions page says grant capability, applied only once the workspace is trusted.
TRUST_GATED_PERMISSIONS = ("allow", "additionalDirectories")


@dataclass(frozen=True)
class HookRules:
    """What one runtime's hooks page says a hooks configuration holds: the shape both Claude Code and Codex read,
    `{"hooks": {"<event>": [{"matcher": ..., "hooks": [{"type": ..., "timeout": ...}]}]}}`, or, when `flat`, Copilot
    CLI's, `{"hooks": {"<event>": [{"type": ..., "matcher": ..., "timeoutSec": ...}]}}`."""

    runtime: str
    events: frozenset[str]
    # The handler types the runtime reads, and the fields each requires.
    types: dict[str, tuple[str, ...]]
    # The types among them it reads but never runs.
    skipped_types: frozenset[str]
    # The types each event supports, for the events whose hooks page limits them.
    event_types: dict[str, frozenset[str]]
    # What the page says becomes of a handler of a type its event does not support, by event, where it says.
    unsupported_outcomes: dict[str, str]
    # Events whose handlers default to a short timeout; every other handler without one runs up to DEFAULT_HOOK_TIMEOUT.
    short_timeout_events: frozenset[str]
    # Events whose handlers take a timeout of at most so many seconds, by event.
    timeout_limits: dict[str, int]
    long_timeout_types: frozenset[str]
    on_failure: bool
    # Events whose hooks guard the operation, which a hook run in the background, with async set, cannot block.
    guard_events: frozenset[str]
    # The handler fields that run a hook in the background, each read as set when it is true.
    background_fields: tuple[str, ...]
    # Events on which the page says onFailure has no effect.
    on_failure_ignored_events: frozenset[str]
    # Events the page says evaluate a handler's if field, a hook that sets it elsewhere never running; None where the
    # page gives the runtime no if field, which is then not read.
    if_events: tuple[str, ...] | None
    # Events the page gives no matcher support, which ignore a group's matcher and run its hooks on every occurrence.
    matcherless_events: frozenset[str]
    # Events the page gives no matcher support without saying what becomes of a matcher set on them.
    matcher_unstated_events: frozenset[str]
    # Events whose mcp_tool hooks the page says are skipped when the session starts, continues, or resumes: each value
    # the event's matcher takes, with what the page says such a hook runs after on that value, or None.
    launch_skipped_mcp_events: dict[str, dict[str, str | None]]
    flat: bool = False
    # The type of a handler that names none, where the page gives one.
    default_type: str | None = None
    # The fields that give a handler's timeout, the one read first ahead.
    timeout_fields: tuple[str, ...] = ("timeout",)
    # Event names the page neither gives nor rules out, each with the name it gives for the event.
    unnamed_events: dict[str, str] = field(default_factory=dict)
    # Whether the cloud agent, which of a command hook's fields runs only bash or command, reads the file too.
    cloud_agent: bool = False


DEFAULT_HOOK_TIMEOUT = 600
# The handler types whose names start with a vowel sound, read with "an": an agent, an http, an mcp_tool hook.
VOWEL_SOUND_TYPES = frozenset({"agent", "http", "mcp_tool"})


def a_hook(kind: str) -> str:
    """A handler type named with its article, as a finding's message reads it: "a command hook", "an http hook"."""
    return f"{'an' if kind in VOWEL_SOUND_TYPES else 'a'} {kind} hook"


# The reader of a hook's timeout, which a number must pass before it is compared.
FIELDS = FieldReader()
CLAUDE_HOOKS = HookRules(
    runtime="Claude Code",
    events=frozenset(
        {
            "SessionStart",
            "Setup",
            "UserPromptSubmit",
            "UserPromptExpansion",
            # From Claude Code v2.1.332 on; an earlier version ignores it and warns as Claude Code starts.
            "PreSkillShellCommand",
            "PreToolUse",
            "PermissionRequest",
            "PermissionDenied",
            "PostToolUse",
            "PostToolUseFailure",
            "PostToolBatch",
            "Notification",
            "MessageDisplay",
            "SubagentStart",
            "SubagentStop",
            "TaskCreated",
            "TaskCompleted",
            "Stop",
            "StopFailure",
            # From Claude Code v2.1.335 on.
            "Interrupt",
            "TeammateIdle",
            "InstructionsLoaded",
            "ConfigChange",
            "CwdChanged",
            "DirectoryAdded",
            "FileChanged",
            "WorktreeCreate",
            "WorktreeRemove",
            "PreCompact",
            "PostCompact",
            "PreModelSwitch",
            "PostModelSwitch",
            "Elicitation",
            "ElicitationResult",
            "SessionEnd",
        }
    ),
    types={
        "command": ("command",),
        "http": ("url",),
        "mcp_tool": ("server", "tool"),
        "prompt": ("prompt",),
        "agent": ("prompt",),
    },
    skipped_types=frozenset(),
    # "Prompt-based hooks": the events that support some of the five types; every other event supports all five.
    event_types={
        "PermissionRequest": frozenset({"command", "http", "mcp_tool", "prompt"}),
        "SessionStart": frozenset({"command", "mcp_tool"}),
        "Setup": frozenset({"command"}),
        **dict.fromkeys(
            (
                "ConfigChange",
                "CwdChanged",
                "DirectoryAdded",
                "Elicitation",
                "ElicitationResult",
                "FileChanged",
                "InstructionsLoaded",
                "Interrupt",
                "MessageDisplay",
                "Notification",
                "PostCompact",
                "PostModelSwitch",
                "PreCompact",
                "PreModelSwitch",
                "PreSkillShellCommand",
                "SessionEnd",
                "StopFailure",
                "SubagentStart",
                "WorktreeCreate",
                "WorktreeRemove",
            ),
            frozenset({"command", "http", "mcp_tool"}),
        ),
    },
    unsupported_outcomes={
        # "If you configure an agent hook on this event, Claude Code skips it and the permission flow proceeds
        # unchanged."
        "PermissionRequest": "it never runs",
        # "Only type: "command" hooks run on Setup."
        "Setup": "it never runs",
        # "If you configure a prompt or agent hook on this event, Claude Code can't run it and blocks each command the
        # hook matches."
        "PreSkillShellCommand": "it blocks each command the hook matches",
    },
    short_timeout_events=frozenset(
        {"UserPromptSubmit", "Interrupt", "PreModelSwitch", "PostModelSwitch", "MessageDisplay", "SessionEnd"}
    ),
    timeout_limits={},
    long_timeout_types=frozenset({"command", "http", "mcp_tool"}),
    on_failure=True,
    # The events "Exit code 2 behavior per event" says a hook can block, and PermissionRequest, whose hook decides
    # through its decision object: "Async hooks can't block or control Claude's behavior".
    guard_events=frozenset(
        {
            "PreToolUse",
            "PermissionRequest",
            "UserPromptSubmit",
            "UserPromptExpansion",
            "PreSkillShellCommand",
            "Stop",
            "SubagentStop",
            "TeammateIdle",
            "TaskCreated",
            "TaskCompleted",
            "ConfigChange",
            "PostToolBatch",
            "PreCompact",
            "PreModelSwitch",
            "Elicitation",
            "ElicitationResult",
            "WorktreeCreate",
            "WorktreeRemove",
        }
    ),
    background_fields=("async", "asyncRewake"),
    # "Block the action when a hook fails": "The field has no effect on these hooks: Stop, SubagentStop,
    # TaskCompleted, and TeammateIdle hooks", and on command hooks that set async or asyncRewake.
    on_failure_ignored_events=frozenset({"Stop", "SubagentStop", "TaskCompleted", "TeammateIdle"}),
    # Common fields, if: "Only evaluated on PreToolUse, PostToolUse, PostToolUseFailure, PermissionRequest,
    # PermissionDenied, and PreSkillShellCommand. On other events, a hook with if set doesn't run".
    if_events=(
        "PreToolUse",
        "PostToolUse",
        "PostToolUseFailure",
        "PermissionRequest",
        "PermissionDenied",
        "PreSkillShellCommand",
    ),
    # Matcher patterns: the events the table gives "no matcher support", and "If you add a matcher field to an event
    # without matcher support, it is silently ignored."
    matcherless_events=frozenset(
        {
            "UserPromptSubmit",
            "PostToolBatch",
            "Stop",
            "TeammateIdle",
            "TaskCreated",
            "TaskCompleted",
            "WorktreeCreate",
            "WorktreeRemove",
            "MessageDisplay",
            "CwdChanged",
        }
    ),
    matcher_unstated_events=frozenset(),
    # Events that fire before MCP servers are available: "SessionStart at launch, including with --continue or
    # --resume ... Claude Code skips their mcp_tool hooks without calling the tool"; Setup supports no mcp_tool hook.
    # "When SessionStart fires again later in the session, after /clear or a compaction, its mcp_tool hooks run." The
    # matcher table gives the event these values.
    launch_skipped_mcp_events={
        "SessionStart": {"startup": None, "resume": None, "clear": "/clear", "compact": "a compaction", "fork": None}
    },
)
ON_FAILURE_VALUES = ("continue", "block")
# The hooks page: "set "onFailure": "block" on a command, http, or mcp_tool hook"; mcp_tool from Claude Code v2.1.328.
ON_FAILURE_TYPES = ("command", "http", "mcp_tool")


def check_claude_code(root: Path, named: Path | None = None) -> list[Finding]:
    """Claude Code's project configuration: the shared settings and their hooks, the CLAUDE.md files and rules its
    memory page loads, and their @path imports, for the repository at `root`, the path the user `named` resolved."""
    return [*_claude_settings(root), *_claude_memory(root, named), *_claude_rules(root)]


def _claude_settings(root: Path) -> list[Finding]:
    path = root / CLAUDE_SETTINGS
    try:
        if not file_at(root, path):
            return []
        data = json_reader.loads(read_text(root, path))
    # ValueError covers the decode errors, UnicodeError, an over-long integer, and nesting json_reader refuses
    except (OSError, ValueError) as error:
        return [Finding("ERROR", "claude-settings", CLAUDE_SETTINGS, message=f"Could not read or parse: {error}")]
    if not isinstance(data, dict):
        return [Finding("ERROR", "claude-settings", CLAUDE_SETTINGS, message="Top-level value must be an object")]
    hooks = [
        Finding(severity, "claude-hook", CLAUDE_SETTINGS, message=message)
        for severity, message in hook_problems(CLAUDE_HOOKS, data.get("hooks"))
    ]
    return [*_claude_permissions(data.get("permissions")), *hooks]


def _claude_permissions(permissions: Any) -> list[Finding]:
    """The settings page commits .claude/settings.json for everyone who opens the folder, and keeps personal
    overrides in .claude/settings.local.json: a shared grant is everyone's."""
    if permissions is None:
        return []

    def finding(severity: str, message: str) -> Finding:
        return Finding(severity, "claude-settings", CLAUDE_SETTINGS, message=message)

    if not isinstance(permissions, dict):
        return [finding("ERROR", "'permissions' must be an object")]
    findings: list[Finding] = []
    mode = permissions.get("defaultMode")
    # A mode that is not text, such as a list, is no mode, and is never looked up by its value.
    if mode is not None and (not isinstance(mode, str) or mode not in CLAUDE_DEFAULT_MODES):
        findings.append(finding("ERROR", f"permissions.defaultMode {mode!r} is not a mode Claude Code knows"))
    elif mode in PROJECT_INEFFECTIVE_MODES:
        findings.append(
            finding(
                "WARNING",
                f"permissions.defaultMode '{mode}' does not take effect from project settings; "
                "set it in ~/.claude/settings.json",
            )
        )
    granted = [key for key in TRUST_GATED_PERMISSIONS if permissions.get(key)]
    if granted:
        findings.append(
            finding(
                "WARNING",
                f"The shared settings grant permissions.{' and permissions.'.join(granted)} to everyone who trusts "
                "this folder; personal approvals belong in .claude/settings.local.json or ~/.claude/settings.json",
            )
        )
    elif set_keys := [key for key, value in permissions.items() if value not in (None, "", [], {})]:
        findings.append(
            finding(
                "INFO",
                f"The shared settings set {listed_names((f'permissions.{key}' for key in set_keys), line=str)} "
                "for everyone who opens the repository",
            )
        )
    return findings


def hook_problems(rules: HookRules, hooks: Any) -> list[tuple[str, str]]:
    """The severity and message of each problem in a hooks configuration, read as `rules`' runtime reads it: an event
    it does not know, a handler it cannot run, and a handler that leaves its timeout to the long default."""
    if hooks is None:
        return []
    holds = "hooks" if rules.flat else "matcher groups"
    if not isinstance(hooks, dict):
        mapped = "lists of hooks" if rules.flat else holds
        return [("ERROR", f"'hooks' must be an object mapping event names to {mapped}")]
    problems: list[tuple[str, str]] = []
    for event, entries in hooks.items():
        if event in rules.unnamed_events:
            problems.append(
                (
                    "WARNING",
                    f"Hook event '{event}' is not a name GitHub's hooks reference gives, so whether {rules.runtime} "
                    f"runs its hooks is unknown; '{rules.unnamed_events[event]}' is one it does",
                )
            )
        elif event not in rules.events:
            problems.append(("ERROR", f"Hook event '{event}' is not one {rules.runtime} knows, so its hooks never run"))
            continue
        if not isinstance(entries, list):
            problems.append(("ERROR", f"Hook event '{event}': must be a list of {holds}"))
            continue
        for entry in entries:
            if rules.flat:
                problems.extend(_copilot_entry_problems(rules, event, entry))
            else:
                problems.extend(_hook_group_problems(rules, event, entry))
    return problems


def _hook_group_problems(rules: HookRules, event: str, group: Any) -> list[tuple[str, str]]:
    """The severity and message of each problem one matcher group and its handlers have."""
    handlers = group.get("hooks") if isinstance(group, dict) else None
    if not isinstance(handlers, list):
        return [("ERROR", f"Hook event '{event}': each matcher group needs a 'hooks' list")]
    problems: list[tuple[str, str]] = []
    # A matcher that is not text matches no tool the runtime names, so its hooks never run.
    matcher = group.get("matcher", "")
    if not isinstance(matcher, str):
        problems.append(("ERROR", f"Hook event '{event}': a matcher must be text naming the tools it matches"))
    elif matcher not in ("", "*") and event in rules.matcherless_events:
        problems.append(
            (
                "WARNING",
                f"Hook event '{event}' has no matcher support, so {rules.runtime} ignores the matcher "
                f"{matcher!r} and runs the group's hooks on every {event}",
            )
        )
    elif matcher not in ("", "*") and event in rules.matcher_unstated_events:
        problems.append(_matcher_unstated(rules, event, matcher, "the group's hooks run"))
    for handler in handlers:
        problems.extend(_hook_handler_problems(rules, event, handler, matcher))
    return problems


def _matcher_unstated(rules: HookRules, event: str, matcher: str, runs: str) -> tuple[str, str]:
    return (
        "WARNING",
        f"Hook event '{event}' has no matcher support, and {rules.runtime}'s hooks page does not say what "
        f"{rules.runtime} does with the matcher {matcher!r}, so whether {runs} on every {event} or never is unknown",
    )


def _positive_seconds(value: object) -> bool:
    """Whether a hook's timeout is a positive number of seconds: finite, as a TOML `inf` or `nan` is not, and never a
    boolean."""
    try:
        return FIELDS.number(value, "timeout") > 0
    except FieldError:
        return False


def _hook_handler_problems(rules: HookRules, event: str, handler: Any, matcher: object = "") -> list[tuple[str, str]]:
    """The severity and message of each problem one hook handler has, in a group whose matcher is `matcher`."""
    if not isinstance(handler, dict):
        return [("ERROR", f"Hook on '{event}': each handler must be an object")]
    kind = handler.get("type", rules.default_type)
    # A type that is not text, such as a list, is no type the runtime knows, and is never looked up by its value.
    if not isinstance(kind, str) or kind not in rules.types:
        return [("ERROR", f"Hook on '{event}': type {kind!r} is not one {rules.runtime} runs")]
    if kind in rules.skipped_types:
        return [("ERROR", f"Hook on '{event}': {rules.runtime} reads {a_hook(kind)} but skips it, so it never runs")]
    if kind not in rules.event_types.get(event, rules.types.keys()):
        outcome = f", so {rules.unsupported_outcomes[event]}" if event in rules.unsupported_outcomes else ""
        return [("ERROR", f"Hook on '{event}': {rules.runtime} does not support {a_hook(kind)} on this event{outcome}")]
    problems = [
        ("ERROR", f"Hook on '{event}': {a_hook(kind)} needs '{name}'")
        for name in rules.types[kind]
        if not (isinstance(handler.get(name), str) and handler[name].strip())
    ]
    # Each runtime's hooks page makes running in the background a command hook's field.
    background = next((name for name in rules.background_fields if handler.get(name) is True), None)
    background = background if kind == "command" else None
    limit = next((name for name in rules.timeout_fields if handler.get(name) is not None), rules.timeout_fields[0])
    return [
        *problems,
        *_hook_scope_problems(rules, event, kind, handler, background),
        *(_launch_skip_problems(rules, event, matcher) if kind == "mcp_tool" else ()),
        *_hook_timeout_problems(rules, event, kind, limit, handler.get(limit)),
        *_hook_on_failure_problems(rules, event, kind, handler.get("onFailure"), background),
    ]


def _hook_scope_problems(
    rules: HookRules, event: str, kind: str, handler: dict[str, Any], background: str | None
) -> list[tuple[str, str]]:
    """A handler the page says runs other than its author meant: in the background on an event whose hooks guard the
    operation (`background`, the field that sets it, or None), or one whose if field its event does not evaluate, which
    never runs."""
    problems: list[tuple[str, str]] = []
    if background is not None and event in rules.guard_events:
        problems.append(
            (
                "WARNING",
                f"Hook on '{event}' runs in the background ({background}), so it cannot block or control the "
                "operation; a guard must run synchronously",
            )
        )
    if rules.if_events is not None and handler.get("if") is not None and event not in rules.if_events:
        events = f"{', '.join(rules.if_events[:-1])}, and {rules.if_events[-1]}"
        problems.append(
            (
                "ERROR",
                f"Hook on '{event}': {rules.runtime} evaluates 'if' only on {events}, and does not run a hook that "
                "sets it on another event",
            )
        )
    return problems


# The page's "Matcher patterns": a matcher of these characters alone is an exact string, or a list of them.
EXACT_MATCHER = re.compile(r"[A-Za-z0-9_\-,| ]*")
# The regular expressions whose matches are read without running one: alternatives in one group or none, each literal
# text with an anchor or `.*` before or after it.
GROUPED_MATCHER = re.compile(r"(?P<before>\^?(?:\.\*)?)\((?:\?:)?(?P<body>[^()]*)\)(?P<after>(?:\.\*)?\$?)")
MATCHER_ALTERNATIVE = re.compile(
    r"(?P<start>\^?)(?P<lead>(?:\.\*)?)(?P<text>[A-Za-z0-9_-]*)(?P<trail>(?:\.\*)?)(?P<end>\$?)"
)


def _matched_values(matcher: str, values: Collection[str]) -> list[str] | None:
    """The values a matcher takes in, or None for a regular expression this does not read: a repository's own
    expression is never run, since one can be written to take without end."""
    if matcher in ("", "*"):
        return list(values)
    if EXACT_MATCHER.fullmatch(matcher):
        names = {name.strip() for name in matcher.replace(",", "|").split("|")}
        return [value for value in values if value in names]
    group = GROUPED_MATCHER.fullmatch(matcher)
    before, body, after = group.group("before", "body", "after") if group else ("", matcher, "")
    alternatives = [MATCHER_ALTERNATIVE.fullmatch(f"{before}{text}{after}") for text in body.split("|")]
    read = [alternative for alternative in alternatives if alternative is not None]
    if len(read) < len(alternatives):
        return None
    return [value for value in values if any(_alternative_matches(alternative, value) for alternative in read)]


def _alternative_matches(alternative: re.Match[str], value: str) -> bool:
    text = alternative["text"]
    starts = bool(alternative["start"]) and not alternative["lead"]
    ends = bool(alternative["end"]) and not alternative["trail"]
    if starts and ends:
        return value == text
    return value.startswith(text) if starts else value.endswith(text) if ends else text in value


def _launch_skip_problems(rules: HookRules, event: str, matcher: object) -> list[tuple[str, str]]:
    """An mcp_tool hook the page says is skipped when the session starts, continues, or resumes, unless its group's
    matcher takes in only what it runs after. A matcher that is not text, an ERROR already, takes in nothing."""
    if event not in rules.launch_skipped_mcp_events or not isinstance(matcher, str):
        return []
    sources = rules.launch_skipped_mcp_events[event]
    every = " or ".join(after for after in sources.values() if after)
    matched = _matched_values(matcher, sources)
    advice = "use a command hook for what the session needs at launch"
    if matched is None:
        names = " or ".join(name for name, after in sources.items() if after)
        runs = (
            f"{every}; the audit does not read the regular expression {matcher!r}, so check that it takes in {names} "
            f"alone, and {advice}"
        )
    elif later := [after for name in matched if (after := sources[name])]:
        if len(later) == len(matched):
            return []
        runs = f"{' or '.join(later)}; {advice}"
    else:
        runs = f"{every}, which the matcher {matcher!r} leaves out; {advice}"
    return [
        (
            "WARNING",
            f"Hook on '{event}': {rules.runtime} skips an mcp_tool hook when the session starts, continues, or "
            f"resumes, since the session's MCP servers are not yet available, and runs it only after {runs}",
        )
    ]


def _hook_timeout_problems(
    rules: HookRules, event: str, kind: str, name: str, timeout: object
) -> list[tuple[str, str]]:
    """A handler that leaves its timeout to the long default, gives one that is not a positive number of seconds, or
    gives one over its event's limit."""
    problems: list[tuple[str, str]] = []
    if timeout is None:
        if kind in rules.long_timeout_types and event not in rules.short_timeout_events:
            problems.append(
                (
                    "WARNING",
                    f"Hook on '{event}' sets no timeout, so {rules.runtime} waits up to {DEFAULT_HOOK_TIMEOUT} "
                    "seconds for it",
                )
            )
    elif not _positive_seconds(timeout):
        problems.append(("ERROR", f"Hook on '{event}': {name} must be a positive number of seconds"))
    elif event in rules.timeout_limits and FIELDS.number(timeout, "timeout") > rules.timeout_limits[event]:
        problems.append(
            (
                "WARNING",
                f"Hook on '{event}' sets a timeout of {timeout} seconds, over the {rules.timeout_limits[event]} "
                f"seconds {rules.runtime} supports for {event} hooks",
            )
        )
    return problems


def _hook_on_failure_problems(
    rules: HookRules, event: str, kind: str, on_failure: object, background: str | None
) -> list[tuple[str, str]]:
    """An onFailure the runtime does not read on this handler, of a value it does not know, or one the page says has no
    effect: on its event, or on a command hook run in the background (`background`)."""
    problems: list[tuple[str, str]] = []
    if rules.on_failure and on_failure is not None:
        if kind not in ON_FAILURE_TYPES:
            kinds = f"{', '.join(ON_FAILURE_TYPES[:-1])}, and {ON_FAILURE_TYPES[-1]}"
            problems.append(("ERROR", f"Hook on '{event}': onFailure applies to {kinds} hooks only"))
        elif on_failure not in ON_FAILURE_VALUES:
            problems.append(("ERROR", f"Hook on '{event}': onFailure must be 'continue' or 'block'"))
        elif event in rules.on_failure_ignored_events:
            problems.append(
                (
                    "WARNING",
                    f"Hook on '{event}': onFailure has no effect on {event} hooks, so a failure of this hook blocks "
                    "nothing",
                )
            )
        elif background is not None:
            problems.append(
                (
                    "WARNING",
                    f"Hook on '{event}': onFailure has no effect on a command hook that runs in the background "
                    f"({background}), so a failure of this hook blocks nothing",
                )
            )
    return problems


# An @path import: a path the memory page resolves relative to the file holding it. Claude Code's own reader lexes the
# file as marked does with GitHub's extensions off and scans each text token, code and code spans skipped: the text
# token of a list item raw too, and of an HTML token only one whose raw text, trimmed at its start, starts with
# <!-- and holds -->, what is left once its comments are taken out. In each text token it scans as RAW_IMPORT does: an
# import starts where its token starts or after whitespace, and its path runs to the first space a backslash does not
# escape, to a backslash before anything else, or to its token's end. It drops what follows a #, turns each "\ " into a
# space but one at the path's end, and loads the path only when IMPORT_START matches it: ./, ~/, or / with more after
# it, or an ASCII letter, digit, ".", "_", or "-"; and only as its name's ending lets it (`_import_kind`). This reader
# lexes no Markdown: it places an import only in the forms every reading of marked's rules agrees on, and names each
# other import as unknown (read_claude_imports).
IMPORT_START = re.compile(r"~/|/.|[a-zA-Z0-9._-]")
# A character a path ends in that the file's author may have meant as the sentence's, which a WARNING says is read with
# the path.
IMPORT_TRAILING_PUNCTUATION = re.compile(r"[^\w/-]$")
# What a file's name ends in where Claude Code loads the file, and where it does not, in either case: each one seen in a
# run on a file so named. Any other ending is unknown.
_LOADED_ENDINGS = """
.md .txt .text .json .yaml .yml .toml .xml .csv .html .htm .css .scss .sass .less .js .ts .tsx .jsx .mjs .cjs .mts
.cts .py .pyi .pyw .rb .erb .rake .go .rs .java .kt .kts .scala .c .cpp .cc .cxx .h .hpp .hxx .cs .swift .sh .bash
.zsh .fish .ps1 .bat .cmd .env .ini .cfg .conf .config .properties .sql .graphql .gql .proto .vue .svelte .astro .ejs
.hbs .pug .jade .php .pl .pm .lua .r .dart .ex .exs .erl .hrl .clj .cljs .cljc .edn .hs .lhs .elm .ml .mli .f .f90
.f95 .for .cmake .make .makefile .gradle .sbt .rst .adoc .asciidoc .org .tex .latex .lock .log .diff .patch
"""
_NEVER_ENDINGS = """
. .png .jpg .jpeg .gif .webp .svg .ico .bmp .tif .tiff .heic .avif .psd .ai .drawio .excalidraw .fig .mmd .puml .pdf
.doc .docx .xls .xlsx .ppt .pptx .odt .ods .odp .rtf .epub .pages .numbers .key .zip .gz .tgz .tar .bz2 .xz .7z .rar
.jar .war .whl .nupkg .exe .dll .so .dylib .a .o .bin .dat .db .sqlite .wasm .class .pyc .mp3 .mp4 .wav .mov .avi
.webm .ogg .ttf .otf .woff .woff2 .eot .markdown .mdx .mdc .mkd .mdown .ipynb .jsonl .ndjson .jsonc .json5 .tsv .tf
.tfvars .hcl .bicep .nix .zig .jl .m .mm .fs .fsx .vb .csproj .fsproj .vbproj .sln .slnx .props .targets .resx .razor
.cshtml .xaml .psm1 .psd1 .groovy .bzl .bazel .mk .am .in .ac .m4 .tpl .tmpl .j2 .jinja .mustache .liquid .twig .haml
.slim .styl .coffee .cr .nim .v .sv .vhd .asm .s .sol .cairo .move .prisma .cue .rego .dhall .ron .plist .xsd .xsl
.xslt .wsdl .rss .atom .srt .vtt .po .pot .pem .crt .cer .gitignore .dockerignore .editorconfig .gitattributes .npmrc
.nvmrc .example .sample .template .bak .old .orig .tmp .swp .map .snap .out .err .pid .local .dev .com .name .io
"""
IMPORT_LOADED_ENDINGS = frozenset(_LOADED_ENDINGS.split())
IMPORT_NEVER_ENDINGS = frozenset(_NEVER_ENDINGS.split())
# The marks a newer Claude Code release drops from the end of a path when .md is before them, and an older one reads
# with it; and the punctuation, alone or after a ), with which no loaded ending loads, each pairing run.
IMPORT_MARKS = ")]},.;:!?"
IMPORT_ENDING_MARK = re.compile(r"\)?[!-.:-@\[\]-`{-~]")

# JavaScript's \s, the spaces Claude Code's lexer and import reader read: not Python's, since it holds U+FEFF and not
# U+001C to U+001F.
JS_SPACE = "\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
# The characters of JS_SPACE, one by one, for str.strip and a test of one character.
JS_SPACE_CHARACTERS = "\t\n\v\f\r \u00a0\u1680\u2028\u2029\u202f\u205f\u3000\ufeff" + "".join(
    chr(code) for code in range(0x2000, 0x200B)
)
# Claude Code's own scan of a text token (read_claude_imports): an @ at the start of what it scans or after a JavaScript
# space, its path running to the first space a backslash does not escape or to a backslash before anything else.
RAW_IMPORT = re.compile(rf"(?:^|(?<=[{JS_SPACE}]))@((?:[^{JS_SPACE}\\]|\\ )+)")
# A comment closed by -->, as JavaScript's lazy match reads one.
CLOSED_COMMENT = re.compile(r"<!--[\s\S]*?-->")
# A run of text an import's path may fill: as RAW_IMPORT's path does, and through each backslash before ASCII
# punctuation, an escape marked reads as the character escaped (ESCAPED_PUNCTUATION). A character an @ that may start
# an import stands after none of: a letter or a digit.
ESCAPED_PUNCTUATION = re.compile(r"\\([!-/:-@\[-`{-~])")
PATH_RUN = re.compile(rf"(?:[^{JS_SPACE}\\]|\\[ !-/:-@\[-`{{-~])+")
WORD_CHARACTER = re.compile(r"[^\W_]")
# The characters an unknown import's path may end before, each where a token may end.
MARKUP_CHARACTERS = frozenset("*_[]()<>!`\\")
# How many of those an unknown import is cut before, its first ones, besides its last one and the whole path: a path
# the file's author fills with markup would otherwise give a candidate per character, each as long as the path, so the
# reading and the INFO naming them would grow with the square of the path.
UNSURE_CUTS = 8

# The front matter Claude Code's loader takes off a CLAUDE.md before it lexes the rest, whether or not it is YAML: from
# a --- at the file's start, after any byte order mark, to the next ---, which may stand within a line. The loader
# takes it only when a --- stands at or past the fourth character.
FRONT_MATTER = re.compile(rf"---(?:(?!\n)[{JS_SPACE}])*+\n[\s\S]*?---[{JS_SPACE}]*")

# What may stand at a line's start before the opener of a construct reaching past a blank line: indentation, the
# characters of list markers, and a blockquote's > (`_crosses_blanks`).
OPENER_PREFIX = " \t>*+-0123456789.)"
# The openers that may follow that prefix: a fence's, and an HTML block's.
PREFIXED_OPENERS = ("```", "~~~", "<")
# A link reference definition's label, after up to three spaces.
LINK_LABEL = re.compile(r" {0,3}\[")
# The JavaScript line terminators a split at line feeds leaves inside a line, where marked's `.` stops.
LINE_TERMINATORS = re.compile("[\u2028\u2029]")
# What may open an inline construct other than a code span, by marked's inline rules: an escape, a backslash before
# anything but a space and more text, since the space of an escaped space that ends a line or an item is trimmed and a
# tab after a backslash may be read as spaces; an HTML tag or an autolink; a link or an image; and an emphasis
# delimiter, _ only outside a word, where emphasis may open or close.
INLINE_MARKUP = re.compile(rf"\\(?! [^{JS_SPACE}])|[<\[*]|(?<![A-Za-z0-9])_|_(?![A-Za-z0-9])")
# What may close an inline construct around an @ before it: a code span's backticks, an HTML tag's or an autolink's >,
# and a link's ) or ]. An import written with no markup, ending at a space or at its block's end, with none of these
# after it in its block, stands in a text token whatever the markup before it, so it loads in a list item read raw or
# not, as in any other block.
CONSTRUCT_CLOSERS = re.compile(r"[`>)\]]")

# The rules of marked the import reader keeps, transcribed from marked v15.0.0 (https://github.com/markedjs/marked), the
# lexer Claude Code's own Markdown lexer derives from: in rules.ts, its newline, heading, hr, lheading, and list
# bullet rules (BLANK_LINE, SPACE_LINE, ATX_MARKS, THEMATIC_BREAK, UNDERLINE, LIST_BULLET, READ_ITEM, and
# INTERRUPTING_BULLETS), its fences rule's opening and closing (FENCE_OPENING and `_fence_end`), and the comment form
# of its html rule (COMMENT_BLOCK); and in Tokenizer.ts, its heading tokenizer's trim of a heading's text
# (`_heading_text`). marked's licence, from its LICENSE.md at v15.0.0, follows as it is written there, its two
# sections each under its name, the second rewrapped to this file's width.
#
# Marked:
#
# Copyright (c) 2018+, MarkedJS (https://github.com/markedjs/)
# Copyright (c) 2011-2018, Christopher Jeffrey (https://github.com/chjj/)
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in
# all copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
# THE SOFTWARE.
#
# Markdown:
#
# Copyright © 2004, John Gruber
# http://daringfireball.net/
# All rights reserved.
#
# Redistribution and use in source and binary forms, with or without modification, are permitted provided that the
# following conditions are met:
#
# * Redistributions of source code must retain the above copyright notice, this list of conditions and the following
#   disclaimer.
# * Redistributions in binary form must reproduce the above copyright notice, this list of conditions and the
#   following disclaimer in the documentation and/or other materials provided with the distribution.
# * Neither the name “Markdown” nor the names of its contributors may be used to endorse or promote products derived
#   from this software without specific prior written permission.
#
# This software is provided by the copyright holders and contributors “as is” and any express or implied
# warranties, including, but not limited to, the implied warranties of merchantability and fitness for a particular
# purpose are disclaimed. In no event shall the copyright owner or contributors be liable for any direct, indirect,
# incidental, special, exemplary, or consequential damages (including, but not limited to, procurement of substitute
# goods or services; loss of use, data, or profits; or business interruption) however caused and on any theory of
# liability, whether in contract, strict liability, or tort (including negligence or otherwise) arising in any way out
# of the use of this software, even if advised of the possibility of such damage.
#
# The forms of a line the import reader reads, each at the line's start, as marked v15.0.0's block rules read them with
# GitHub's extensions off, each named after its rule in marked's rules.ts: a blank line, and one of tabs and spaces
# (newline); an ATX heading's marks (heading); a thematic break (hr); a line of = or - (lheading's underline); a list
# marker (list's bullet), and the one form of item the reader places imports in, a marker, one space, and text.
BLANK_LINE = re.compile(r" *")
SPACE_LINE = re.compile(r"[ \t]*")
ATX_MARKS = re.compile(rf"#{{1,6}}(?=[{JS_SPACE}]|\Z)")
THEMATIC_BREAK = re.compile(r"(?:-[\t ]*){3,}|(?:_[ \t]*){3,}|(?:\*[ \t]*){3,}")
UNDERLINE = re.compile(rf"[=-]+[{JS_SPACE}]*")
LIST_BULLET = re.compile(r"(?:[-*+]|[0-9]{1,9}[.)])(?=[ \t]|\Z)")
READ_ITEM = re.compile(r"(?:[-*+]|[0-9]{1,9}[.)]) (?=[^ \t])")
# The bullets that start a list inside a paragraph, as marked's paragraph rule reads them: an ordered one only at 1.
INTERRUPTING_BULLETS = frozenset({"-", "*", "+", "1.", "1)"})
# A fence's opening at a line's start: backticks with none after them on the line, or tildes. Its closing is a line of
# up to three spaces, the opening's run, any backticks or tildes, and spaces (`_fence_end`). marked's `$` is `\Z`.
FENCE_OPENING = re.compile(r"`{3,}(?=[^`]*\Z)|~{3,}")
LANGUAGE_READER_ALLOWED = {
    "ATX_MARKS": (
        "is marked v15.0.0's ATX heading rule, which Claude Code's import reader lexes with; markdown_sections reads "
        "CommonMark's headings, where marked's rule reads JavaScript's spaces after the #s"
    ),
}
DUPLICATION_ALLOWED = {
    "find_fences": (
        "FENCE_OPENING is marked v15.0.0's fence opening, which Claude Code's import reader lexes with, and "
        "PREFIXED_OPENERS spells its run again to name a fence that may open past a blank line; "
        "skills/ejryan89-skill-core/scripts/markdown_sections.py's find_fences reads CommonMark's fences, which "
        "marked's rule parts from: its close takes any run of backticks or tildes after the opener's, and a fence a "
        "list item holds is read inside that item's own lexing"
    ),
}
# A comment block at a line's start: its comment, which closes at its first -->, or at once as <!--> or <!--->, or not
# at all to the end of the text, then the rest of its line and the line feeds after it.
COMMENT_BLOCK = re.compile(r"<!--(?:-?>|[\s\S]*?(?:-->|\Z))[^\n]*(?:\n+|\Z)")


@dataclass(frozen=True)
class ClaudeImports:
    """The @path imports a CLAUDE.md file holds, in order, as `read_claude_imports` reads them: those that load; and
    each path an import the reader does not place may load as, with those of them written with no markup, which are
    still examined for a missing file, in `unknown_checked` too; those that never load, by their names' endings; and
    those placed whose names' endings leave unknown whether they load, as written. A path that loads is not named again
    as unknown."""

    loaded: list[str]
    unknown: list[str] = field(default_factory=list)
    unknown_checked: list[str] = field(default_factory=list)
    never: list[str] = field(default_factory=list)
    unsure: list[str] = field(default_factory=list)


def claude_imports(text: str) -> list[str]:
    """The @path imports in a CLAUDE.md file that load, in order (`read_claude_imports`)."""
    return read_claude_imports(text).loaded


def read_claude_imports(text: str) -> ClaudeImports:
    """The @path imports in a CLAUDE.md file, in order. What Claude Code's loader leaves of the file (`_lexed_body`),
    its line ends read as marked reads them, is read from its start: blank lines are passed over, a fence at a line's
    start is skipped to its closing, a comment block at a line's start to its end, what is left of it once its comments
    are taken out named as unknown, and any other line starts a chunk, read by `_ImportReading.chunk`."""
    return _claude_reading(text).result()


def claude_injected_text(text: str) -> str:
    """A CLAUDE.md as Claude Code injects it into the agent's context, as far as the import reader reads its blocks:
    what its loader leaves of the file (`_lexed_body`), line ends read as marked reads them, without each comment a
    comment block at a block's start closes, which the memory page says are stripped: after a blank line, at the file's
    start, or on the line after a heading, a paragraph, or a list item the reader reads. A comment in code, one within
    a line, one under a line the reader does not read surely, and one that does not close are kept, where the reader
    does not place a comment block surely, so a rule they hold is read as the agent's."""
    reading = _claude_reading(text)
    kept = reading.text
    for start, end in reversed(reading.stripped):
        kept = kept[:start] + kept[end:]
    return kept


def _claude_reading(text: str) -> _ImportReading:
    """The import reader's walk of a CLAUDE.md (`read_claude_imports`)."""
    lines = _lexed_body(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    reading = _ImportReading(lines)
    index = 0
    while index < len(lines):
        kind = _line_kind(lines[index])
        if kind in ("blank", "space"):
            index += 1
        elif kind == "fence" and index < len(lines) - 1:
            index = _fence_end(lines, index)
        elif kind == "comment":
            index = reading.comment(index)
        else:
            index = reading.chunk(index)
    return reading


def _lexed_body(text: str) -> str:
    """What Claude Code's lexer reads of a CLAUDE.md: the text without a leading byte order mark, and without the front
    matter its loader takes off when a --- stands at or past the fourth character (FRONT_MATTER)."""
    body = text.removeprefix("\ufeff")
    match = FRONT_MATTER.match(body) if body.find("---", 3) >= 0 else None
    return body[match.end() :] if match else body


def _line_kind(line: str, *, in_item: bool = False) -> str:
    """What a line is at a block's start, read at its first column: blank, space (tabs and spaces), fence, comment,
    heading, break, item, underline, or text, a paragraph's line; or refused, a line the reader does not read, which
    the text of an item (`in_item`) is when it is an item too."""
    if BLANK_LINE.fullmatch(line):
        return "blank"
    if SPACE_LINE.fullmatch(line):
        return "space"
    if line[0] in JS_SPACE_CHARACTERS or line[0] in ">[" or LINE_TERMINATORS.search(line):
        return "refused"
    if line[0] == "<":
        return "comment" if line.startswith(COMMENT_OPENER) else "refused"
    if FENCE_OPENING.match(line):
        return "fence"
    if ATX_MARKS.match(line):
        return "heading"
    if THEMATIC_BREAK.fullmatch(line):
        return "break"
    if LIST_BULLET.match(line):
        item = READ_ITEM.match(line)
        sure = not in_item and item is not None and _line_kind(line[item.end() :], in_item=True) == "text"
        return "item" if sure else "refused"
    if UNDERLINE.fullmatch(line):
        return "underline"
    return "text"


def _fence_end(lines: list[str], index: int) -> int:
    """The index of the line after the fence that opens at `index`, its opening the run of backticks or tildes that
    starts the line: after its closing, or the end of the lines."""
    line = lines[index]
    opening = line[: len(line) - len(line.lstrip(line[0]))]
    closing = re.compile(rf" {{0,3}}{re.escape(opening)}[~`]* *")
    index += 1
    while index < len(lines) and not closing.fullmatch(lines[index]):
        index += 1
    return min(index + 1, len(lines))


@dataclass
class _Block:
    """A block of a chunk: a paragraph, a heading, a list item, or a break; its lines of inline text, an item's after
    its marker and the indentation that continues it; and the column an item's continuing lines are indented to."""

    kind: str
    lines: list[str]
    indent: int = 0


@dataclass
class _ImportReading:
    """The imports read so far in a CLAUDE.md's `lines`: those the reader places, in order, and the paths the others may
    load as, each with whether it was written with no markup."""

    lines: list[str]
    placed: list[str] = field(default_factory=list)
    unknown: dict[str, bool] = field(default_factory=dict)
    # Where each comment a comment block closes starts and ends in `text`, which Claude Code strips.
    stripped: list[tuple[int, int]] = field(default_factory=list)
    # False once every import to the end is named unknown and the walk reads on only for the comments it strips.
    placing: bool = True
    text: str = field(init=False)
    starts: list[int] = field(init=False)

    def __post_init__(self) -> None:
        self.text = "\n".join(self.lines)
        self.starts = list(accumulate((len(line) + 1 for line in self.lines), initial=0))

    def name(self, paths: list[tuple[str, bool]]) -> None:
        """Name each path unknown, with whether it was written with no markup, while the walk places imports."""
        if not self.placing:
            return
        for path, plain in paths:
            self.unknown[path] = self.unknown.get(path, False) or plain

    def name_unknown(self, text: str) -> None:
        """Name each path an @ in `text` may load as unknown (`_unknown_paths`)."""
        self.name(_unknown_paths(text))

    def to_end(self, index: int) -> int:
        """Name every import from the line at `index` to the end as unknown; the index past the lines."""
        self.name_unknown(self.text[self.starts[index] :])
        return len(self.lines)

    def comment(self, index: int) -> int:
        """Skip the comment block at the line at `index` (COMMENT_BLOCK), naming each import in what is left of it once
        its comments are taken out as unknown; the index of the line after it. A comment that does not close reaches to
        the end."""
        # _line_kind read the line as a comment's opening, where the first match starts.
        block = next(COMMENT_BLOCK.finditer(self.text, self.starts[index]))
        raw = block.group()
        if COMMENT_CLOSER not in raw:
            return self.to_end(index)
        self.name_unknown(_without_closed_comments(raw))
        closed = raw[: raw.rfind(COMMENT_CLOSER) + len(COMMENT_CLOSER)]
        self.stripped.extend(
            (block.start() + comment.start(), block.start() + comment.end())
            for comment in CLOSED_COMMENT.finditer(closed)
        )
        return index + raw.count("\n") + (0 if raw.endswith("\n") else 1)

    def chunk(self, index: int) -> int:
        """Read the chunk that starts at `index`, its lines up to a blank line or a fence that ends a paragraph; the
        index after it. Where every line is a form the reader reads (`_chunk_blocks`), each block's imports are placed
        by `_block_imports`; otherwise every import of the chunk is named unknown, and of the rest of the file too
        when a line of the chunk may open a construct that reaches past a blank line (`_crosses_blanks`). Where that
        line is a comment's opening at a line's start under lines the reader reads (`_comment_under_read_lines`), the
        comment block is one Claude Code strips, so the walk reads on from it for the comments it strips alone."""
        end = index + 1
        while end < len(self.lines) and not _ends_chunk(self.lines, end):
            end += 1
        chunk = self.lines[index:end]
        blocks = _chunk_blocks(chunk)
        if blocks is None:
            opening = _comment_under_read_lines(chunk)
            if opening is not None:
                self.to_end(index)
                self.placing = False
                return index + opening
            if any(_crosses_blanks(line) for line in chunk):
                return self.to_end(index)
            self.name_unknown("\n".join(chunk))
            return end
        if self.placing:
            for block in blocks:
                placed, unknown = _block_imports(block)
                self.placed.extend(placed)
                self.name([(path, plain) for path, plain in unknown if path not in placed])
        return end

    def result(self) -> ClaudeImports:
        """Every path named, each sorted by whether a file of its name loads (`_import_kind`). Of the paths the reader
        does not place, one that never loads is named so only where it was written with no markup, since a cut at markup
        is one guess at where a path ends, and one with marks a release may drop is named without them."""
        by_kind: dict[str, list[str]] = {"loads": [], "never": [], "marked": [], "unsure": []}
        for path in self.placed:
            by_kind[_import_kind(path)].append(path)
        unknown: dict[str, bool] = {}
        for path, plain in self.unknown.items():
            kind = _import_kind(path)
            if kind == "never":
                by_kind[kind].extend([path] if plain else [])
                continue
            named = path.rstrip(IMPORT_MARKS) if kind == "marked" else path
            if named not in by_kind["loads"]:
                unknown[named] = unknown.get(named, False) or plain
        unsure = [path for path in dict.fromkeys(self.placed) if _import_kind(path) in ("marked", "unsure")]
        never = list(dict.fromkeys(by_kind["never"]))
        return ClaudeImports(
            by_kind["loads"], list(unknown), [path for path in unknown if unknown[path]], never, unsure
        )


def _comment_under_read_lines(chunk: list[str]) -> int | None:
    """The index in a chunk of the first line that opens a comment at its start under lines the reader reads
    (`_chunk_blocks`), or None. marked v15.0.0 ends a heading at its line, a paragraph at a line its html interruption
    matches, and a list item at one its htmlBeginRegex matches, each of which <!-- at a line's start is, so the comment
    opens an HTML block of its own, which Claude Code strips."""
    return next(
        (
            number
            for number in range(1, len(chunk))
            if _line_kind(chunk[number]) == "comment" and _chunk_blocks(chunk[:number]) is not None
        ),
        None,
    )


def _crosses_blanks(line: str) -> bool:
    """Whether a line may open a construct reaching past a blank line, after any indentation and list markers
    (OPENER_PREFIX): a blockquote, a > among them; a fence or an HTML block, its opener after them (PREFIXED_OPENERS);
    or a link reference definition (LINK_LABEL), whose title, and the line after its label, may cross one. The reader
    names every import from such a line's chunk to the file's end as unknown."""
    opener = line.lstrip(OPENER_PREFIX)
    quoted = ">" in line[: len(line) - len(opener)]
    return quoted or opener.startswith(PREFIXED_OPENERS) or LINK_LABEL.match(line) is not None


def _ends_chunk(lines: list[str], index: int) -> bool:
    """Whether the line at `index` ends the chunk before it: a blank line, or a fence a line feed follows."""
    kind = _line_kind(lines[index])
    return kind == "blank" or (kind == "fence" and index < len(lines) - 1)


def _chunk_blocks(chunk: list[str]) -> list[_Block] | None:
    """The blocks of a chunk, or None where a line of it is not a form the reader reads (`_add_line`)."""
    blocks: list[_Block] = []
    for number, line in enumerate(chunk):
        if not _add_line(blocks, line, first=number == 0):
            return None
    return blocks


def _add_line(blocks: list[_Block], line: str, *, first: bool) -> bool:
    """Add a chunk's line to its blocks, or say it is not a form the reader reads: a heading; a break or an underline
    only as the chunk's `first` line, since under a paragraph either makes it a heading; a paragraph's line, starting
    one after a heading or a break; an item (`_add_item`); or a line continuing a paragraph or an item, indented past
    the item's marker (`_continues`). A paragraph's line after an item, which marked reads into the item, is not."""
    kind = _line_kind(line)
    last = blocks[-1] if blocks else None
    if kind == "heading":
        blocks.append(_Block("heading", [_heading_text(line)]))
    elif kind == "break" and first:
        blocks.append(_Block("break", []))
    elif kind in ("text", "underline") and (first or (kind == "text" and last and last.kind in ("heading", "break"))):
        blocks.append(_Block("paragraph", [line]))
    elif kind == "text" and last and last.kind == "paragraph":
        last.lines.append(line)
    elif kind == "item":
        return _add_item(blocks, line)
    elif kind == "refused" and last and last.kind in ("paragraph", "item"):
        return _continues(last, line)
    else:
        return False
    return True


def _add_item(blocks: list[_Block], line: str) -> bool:
    """Add a list item, its marker the text before its one space (READ_ITEM), or say it is not read: an ordered item
    other than 1 does not start a list after a paragraph's line, which reads it as its own."""
    marker = line[: line.index(" ")]
    if blocks and blocks[-1].kind == "paragraph" and marker not in INTERRUPTING_BULLETS:
        return False
    blocks.append(_Block("item", [line[len(marker) + 1 :]], len(marker) + 1))
    return True


def _continues(block: _Block, line: str) -> bool:
    """Add a line indented by spaces to the paragraph or item before it, or say it is not read: its text, its spaces
    taken off, must be a paragraph's line, and an item's must be indented at least to the item's text."""
    text = line.lstrip(" ")
    if line[0] != " " or _line_kind(text) != "text" or len(line) - len(text) < block.indent:
        return False
    block.lines.append(text)
    return True


def _heading_text(line: str) -> str:
    """An ATX heading's text after its marks (ATX_MARKS), as marked's heading tokenizer takes it: trimmed, and without
    its closing #s where they stand alone or after a space."""
    text = line.lstrip("#").strip(JS_SPACE_CHARACTERS)
    if text.endswith("#"):
        trimmed = text.rstrip("#")
        if not trimmed or trimmed.endswith(" "):
            text = trimmed.strip(JS_SPACE_CHARACTERS)
    return text


def _block_imports(block: _Block) -> tuple[list[str], list[tuple[str, bool]]]:
    """The paths of a block's imports that load, in order, and each path its other imports may load as, with whether
    it was written with no markup. A block with no inline markup but its code spans (`_code_spans`) is read as marked
    reads it, each run of text between its code spans scanned as Claude Code scans a text token, and its other imports
    load nowhere, but an item's: the paths its raw text gives, which load where the item's text stays a text token,
    as marked's releases part on for a loose list, but those that never load, which are code. In any other block,
    an import loads where `_stands_in_text` says it does, and the others may (`_unknown_paths`)."""
    text = "\n".join(block.lines)
    if "@" not in text:
        return [], []
    spans = _code_spans(text)
    if spans is None:
        closer = max((match.start() for match in CONSTRUCT_CLOSERS.finditer(text)), default=-1)
        sure = [path for match in RAW_IMPORT.finditer(text) if (path := _stands_in_text(text, match, closer))]
        return sure, _unknown_paths(text)
    placed: list[str] = []
    position = 0
    for start, end in [*spans, (len(text), len(text))]:
        between = text[position:start]
        placed.extend(path for match in RAW_IMPORT.finditer(between) if (path := _import_path(match.group(1))))
        position = end
    if block.kind != "item":
        return placed, []
    raw = [path for match in RAW_IMPORT.finditer(text) if (path := _import_path(match.group(1)))]
    return placed, [(path, True) for path in raw if _import_kind(path) != "never"]


def _code_spans(text: str) -> list[tuple[int, int]] | None:
    """Where each code span of a block's inline text starts and ends, each run of backticks closed by the block's next
    run as long, as marked pairs them; or None where the text outside them holds other inline markup (INLINE_MARKUP)."""
    runs = list(BACKTICK_RUN.finditer(text))
    following: list[int | None] = [None] * len(runs)
    latest: dict[int, int] = {}
    for index in reversed(range(len(runs))):
        size = len(runs[index].group())
        following[index] = latest.get(size)
        latest[size] = index
    spans: list[tuple[int, int]] = []
    position = 0
    index = 0
    while index < len(runs):
        closer = following[index]
        if closer is None:
            index += 1
            continue
        if INLINE_MARKUP.search(text, position, runs[index].start()):
            return None
        spans.append((runs[index].start(), runs[closer].end()))
        position = runs[closer].end()
        index = closer + 1
    return None if INLINE_MARKUP.search(text, position) else spans


def _stands_in_text(text: str, match: re.Match[str], closer: int) -> str | None:
    """The path an import Claude Code's scan finds in a block's raw `text` loads as, where it stands in a text token
    whatever the markup around it: written with no markup (`_cut_paths`), ending at a space or the block's end, and
    before none of the characters that may close a construct around it (CONSTRUCT_CLOSERS), the last of which in the
    block stands at `closer`; or None."""
    written = match.group(1)
    if not _cut_paths(written)[1] or text.startswith("\\", match.end()) or closer >= match.end():
        return None
    return _import_path(written)


def _without_closed_comments(raw: str) -> str:
    """`raw`, which holds a `-->`, as each caller has checked, without each comment it closes, as JavaScript's replace
    with CLOSED_COMMENT gives it. Only the text up to the last `-->` is searched: an opener after it closes nowhere,
    and searched, each such opener would read the rest of the text again."""
    end = raw.rfind(COMMENT_CLOSER) + len(COMMENT_CLOSER)
    return CLOSED_COMMENT.sub("", raw[:end]) + raw[end:]


def _unknown_paths(text: str) -> list[tuple[str, bool]]:
    """Each path an @ in `text` may load as (`_region_reading`), in order, with whether it was written with no markup:
    read as written, and then without its closed comments, as Claude Code reads an HTML block that opens with one, where
    a path only that reading gives was written with a comment's markup."""
    named = [pair for paths in _region_reading(text) for pair in paths]
    if COMMENT_CLOSER in text:
        uncommented = _region_reading(_without_closed_comments(text))
        named.extend((path, False) for paths in uncommented for path, _ in paths)
    return named


def _region_reading(text: str) -> list[list[tuple[str, bool]]]:
    """Each @ after no letter or digit, in order, an @ inside an earlier one's path included, with each path it may load
    as (`_cut_paths`) and whether it was written with no markup, read as written and again with each tab read as a
    space, since Claude Code's lexer may end a text token at a tab where marked does not, and read the tab as a space
    then. Each of the first UNSURE_CUTS @s of a run of text a path may fill (PATH_RUN) takes its path to the run's end;
    a later one's is cut before the run's next @ and is never taken as written with no markup, so that what a run's @s
    name grows with the run, never with its square."""
    by_at: dict[int, dict[str, bool]] = {}
    for reading in (text, text.replace("\t", " ")):
        for run in PATH_RUN.finditer(reading):
            ats = [index for index in range(run.start(), run.end()) if reading[index] == "@"]
            following = dict(pairwise([*ats, run.end()]))
            starts = [index for index in ats if index == 0 or not WORD_CHARACTER.match(reading, index - 1)]
            for number, at in enumerate(starts):
                end = run.end() if number < UNSURE_CUTS else following[at]
                paths, plain = _cut_paths(reading[at + 1 : end])
                known = by_at.setdefault(at, {})
                for path in paths:
                    known[path] = known.get(path, False) or (plain and end == run.end())
    return [list(known.items()) for _, known in sorted(by_at.items()) if known]


def _cut_paths(written: str) -> tuple[list[str], bool]:
    """The paths an import written as `written` may load as, cut at each of its first UNSURE_CUTS cut points
    (`_cut_points`) and at its last, and not cut, each escaped punctuation character read as the character, and whether
    it holds no markup."""
    points = _cut_points(written)
    cuts = [*islice(points, UNSURE_CUTS), *deque(points, maxlen=1)]
    paths = [
        path for cut in (*cuts, len(written)) if (path := _import_path(ESCAPED_PUNCTUATION.sub(r"\1", written[:cut])))
    ]
    return list(dict.fromkeys(paths)), not cuts


def _cut_points(written: str) -> Iterator[int]:
    """Where an import written as `written` may end, in order: before each markup character (MARKUP_CHARACTERS) but
    the one a backslash escapes, and after each escaped space, whose space is trimmed where it ends a line or an item
    and which a tab after the backslash may give before more spaces. An _ with a letter or digit on both sides is no
    cut, since marked's emphasis neither opens nor closes there, so Claude Code's lexer never ends a path at one, and
    counting it would spend the cuts before the character that does end the path."""
    escaped = False
    for index, character in enumerate(written):
        if escaped:
            escaped = False
            if character == " ":
                yield index + 1
        elif character in MARKUP_CHARACTERS and not _inside_word(written, index):
            yield index
            escaped = character == "\\"


def _inside_word(written: str, index: int) -> bool:
    """Whether the character at `index` is an _ with a letter or digit of the Basic Multilingual Plane on both sides,
    as JavaScript reads one string unit at a time."""
    return (
        written[index] == "_"
        and 0 < index < len(written) - 1
        and all(
            neighbour.isalnum() and ord(neighbour) <= 0xFFFF for neighbour in (written[index - 1], written[index + 1])
        )
    )


def _import_path(written: str) -> str | None:
    """The path Claude Code loads for what is written after an @ up to where its text token ends: what follows a # is
    dropped and each escaped space read as a space, those at its end dropped, or None when it starts as no path Claude
    Code loads."""
    path = written.split("#", 1)[0].replace("\\ ", " ").rstrip(" ")
    return path if IMPORT_START.match(path) else None


def _import_ending(path: str) -> str:
    """What the name of the file at `path` ends in, as JavaScript's path.extname reads it, in lower case: from its last
    dot, or nothing when it has none but at its start."""
    name = path.rstrip("/").rpartition("/")[2]
    at = name.rfind(".")
    return name[at:].lower() if at > 0 and name != ".." else ""


def _import_kind(path: str) -> str:
    """Whether Claude Code loads a file at `path` by its name's ending: loads, never, or unsure where no run has shown
    it, or where releases part; or marked, a path whose .md marks follow that a newer release drops (IMPORT_MARKS)."""
    ending = _import_ending(path)
    bare = path.rstrip(IMPORT_MARKS)
    if bare != path and _import_ending(bare) == ".md":
        return "marked"
    if ending in IMPORT_LOADED_ENDINGS or (not ending and bare == path):
        return "loads"
    if ending in IMPORT_NEVER_ENDINGS or any(
        ending[:-size] in IMPORT_LOADED_ENDINGS and IMPORT_ENDING_MARK.fullmatch(ending[-size:]) for size in (1, 2)
    ):
        return "never"
    return "unsure"


def _as_written(path: str) -> str:
    """An import as a CLAUDE.md spells it: each space its path holds escaped, as Claude Code reads it, and each
    control character or line separator written as its escape (`_escaped`), so the line stays one plain line."""
    return "@" + _escaped(path.replace(" ", "\\ "))


def _escaped(text: str) -> str:
    """`text` with each character flat_text's LINE_UNSAFE matches written as Python writes it in a string literal,
    such as \\x00 or \\x1b."""
    return LINE_UNSAFE.sub(lambda found: "".join(repr(char)[1:-1] for char in found.group()), text)


def _claude_memory(root: Path, named: Path | None = None) -> list[Finding]:
    """Each CLAUDE.md Claude Code loads at launch: its length against the memory page's target, and its imports, which
    load with it, an absolute one below the repository's path as `named` judged as one below `root`."""
    named = named or root
    findings: list[Finding] = []
    for rel in (*CLAUDE_MD_FILES, CLAUDE_LOCAL_MD):
        text = read_text_or_none(root, root / rel)  # the inventory reports each one it cannot read as an ERROR
        if text is None:
            continue
        findings.extend(_length_finding(rel, claude_injected_text(text)))
        read = read_claude_imports(text)
        imports = [name for name in read.loaded if not _names_folder(root, _import_place(root, named, rel, name))]
        if read.unknown:
            findings.append(Finding("INFO", "limitation", rel, message=_unknown_imports_message(read.unknown)))
        if imports:
            findings.append(
                Finding(
                    "INFO",
                    "claude-memory",
                    rel,
                    message=f"Imports {', '.join(_as_written(name) for name in imports)}; imported files load together "
                    "with this file, so they organize it without reducing its context cost",
                )
            )
        for name in read.never:
            message = (
                f"Import {_as_written(name)} loads nothing: Claude Code never loads a file whose name ends in "
                f"'{_escaped(_import_ending(name))}'{_punctuation_note(name)}"
            )
            if _names_folder(root, _import_place(root, named, rel, name)):
                message = _folder_message(name)
            findings.append(Finding("WARNING", "claude-memory", rel, message=message))
        findings.extend(_missing_imports(root, rel, read.loaded, named=named))
        findings.extend(_missing_imports(root, rel, read.unsure, _unsure_message, named))
        findings.extend(_missing_imports(root, rel, read.unknown_checked, _unknown_message, named))
    return findings


def _unknown_imports_message(paths: list[str]) -> str:
    """The INFO naming the imports `read_claude_imports` does not place, with how to write one it places."""
    return (
        f"Holds {', '.join(_as_written(name) for name in paths)} where the audit does not read the Markdown as Claude "
        "Code's lexer may, so whether each loads is unknown, and one holding markup was not examined for a missing "
        "file; to import a file surely, write the import at a line's start or after a space in a paragraph, heading, "
        "or list item at the line's start with one space after its marker; with no *, _, [, ], (, ), <, >, !, `, or "
        "backslash in its path where that paragraph holds markup, and no `, >, ), or ] after it there; with no "
        "underline or break line directly beneath it and a blank line before each comment above it; and above the "
        "file's first blockquote, HTML, indented fence, or link reference definition; known-limitations.md names "
        "each form the audit reads"
    )


def _length_finding(rel: str, loaded: str) -> list[Finding]:
    """The WARNING for a file whose text, as Claude Code loads it, is longer than the memory page targets."""
    lines = len(text_lines(loaded))
    if lines <= CLAUDE_MD_TARGET_LINES:
        return []
    return [
        Finding(
            "WARNING",
            "claude-memory",
            rel,
            message=f"{lines} lines as Claude Code loads it, over the {CLAUDE_MD_TARGET_LINES} lines its memory page "
            "targets; longer files consume more context and reduce adherence",
        )
    ]


# Asks whether a file is at an import's path, or gives why that path was not examined.
Presence = Callable[[str], bool | str]
# What a finding says of an import, given its path and how to ask whether a file is at one, or None for no finding.
ImportMessage = Callable[[str, Presence], str | None]


def _punctuation_note(name: str) -> str:
    """What a finding adds for an import ending in punctuation, which Claude Code reads with the path."""
    if not IMPORT_TRAILING_PUNCTUATION.search(name):
        return ""
    mark = name[len(name.rstrip(IMPORT_MARKS)) :] or name[-1]
    return f"; the '{mark}' is part of the path, so put a space before it"


def _import_place(root: Path, named: Path, rel: str, name: str) -> Path | None:
    """Where the import `name` of the file `rel` is judged: from that file's folder, or, for an absolute path whose
    leading parts name the repository, as `named` or as `root`, below `root`, with what follows kept as written, `..`
    included. None for any other absolute path, one starting `~`, and one that cannot be examined, which are not looked
    at."""
    path = Path(name)
    if name.startswith("~") or LINE_UNSAFE.search(name):
        return None
    if not path.anchor:
        return (root / rel).parent / path
    for known in (root, named.absolute()):
        if (below := names_below(path, known)) is not None:
            return root.joinpath(*below)
    return None


def _names_folder(root: Path, path: Path | None) -> bool:
    """Whether a folder of the repository is at an import's `path` (`_import_place`): not for one that leads outside it,
    which is not looked at."""
    return path is not None and not leaves_root(root, path) and found_folder(root, path)


def _folder_message(name: str) -> str:
    return f"Import {_as_written(name)} names a folder, and Claude Code loads nothing for one; name each file to import"


def _loading_message(name: str, there: Presence) -> str | None:
    if there(name) is not False:
        return None
    return f"Import {_as_written(name)} names no file, so nothing loads for it{_punctuation_note(name)}"


def _unknown_message(name: str, there: Presence) -> str | None:
    """An import that may not load is said to name no file only if it loads."""
    if there(name) is not False:
        return None
    return (
        f"Import {_as_written(name)} stands where the audit does not read the Markdown as Claude Code's lexer may, so "
        f"whether it loads is unknown; if it does, it names no file{_punctuation_note(name)}"
    )


def _unsure_message(name: str, there: Presence) -> str | None:
    """What each release does with an import whose name's ending leaves unknown whether it loads (`_import_kind`)."""
    written, ending = _as_written(name), _escaped(_import_ending(name))
    bare = name.rstrip(IMPORT_MARKS)
    marks = name[len(bare) :]
    marked = _import_kind(name) == "marked"
    found = there(bare if marked else name)
    held = "," if found is True else ", if one is there, and"
    ends = f"ends in '{marks}'" if found is True else f"ends in '{marks}' and {found}"
    if marked and found is not False:
        return (
            f"Import {written} {ends}: newer Claude Code releases drop the mark and load the file{held} "
            "older ones load nothing; put a space before the mark"
        )
    if marked and there(name) is not False:
        return (
            f"Import {written} ends in '{marks}': newer Claude Code releases drop the mark and find no file, and older "
            f"ones never load a file whose name ends in '{ending}', so nothing loads for it"
        )
    if marked:
        return f"Import {written} names no file, with or without the '{marks}' it ends with, so nothing loads for it"
    if found is False:
        return _loading_message(name, there)
    if marks and not ending:
        return (
            f"Import {written} {ends}: older Claude Code releases load the file of that name{held} "
            "newer ones load nothing"
        )
    if found is not True:
        return (
            f"Import {written} {found}, and whether Claude Code loads a file whose name ends in '{ending}' is unknown"
        )
    return f"Import {written} names a file whose name ends in '{ending}', and whether Claude Code loads one is unknown"


def _missing_imports(
    root: Path,
    rel: str,
    imports: list[str],
    message_of: ImportMessage = _loading_message,
    named: Path | None = None,
) -> list[Finding]:
    """That an import a CLAUDE.md names is a folder, or what `message_of` says of it, given how to ask whether a file is
    at a path (`Presence`). A name with no folder, extension, or space, such as a handle, is taken for a path only where
    a folder is at it; a space comes only from an escaped one, which only a path holds. A path holding a control
    character or a line separator, such as NUL, which no file name can hold and the probe would raise on, or ESC, is
    reported as not examined before anything looks for it, its characters escaped."""
    named = named or root

    def there(name: str) -> bool | str:
        path = _import_place(root, named, rel, name)
        if path is None:
            return "is not written below the repository's path as it was audited, so it was not examined"
        if leaves_root(root, path):
            return "leads outside the repository, so it was not examined"
        return anything_at(root, path) and not _names_folder(root, path)

    findings: list[Finding] = []
    for name in imports:
        folder = _names_folder(root, _import_place(root, named, rel, name))
        if not (folder or "/" in name or "." in name or " " in name):
            continue
        message: str | None = (
            f"Import {_as_written(name)} names a path holding a control character or a line separator, so it was not "
            "examined and whether it loads is unknown"
        )
        if not LINE_UNSAFE.search(name):
            try:
                message = _folder_message(name) if folder else message_of(name, there)
            except OSError as error:
                message = (
                    f"Import {_as_written(name)} names a path that could not be examined, so whether it loads is "
                    f"unknown: {error}"
                )
        if message:
            findings.append(Finding("WARNING", "claude-memory", rel, message=message))
    return findings


def _claude_rules(root: Path) -> list[Finding]:
    """Each rule under .claude/rules, found recursively as the memory page says: unconditional, or scoped by the
    globs its paths frontmatter gives."""
    base = root / CLAUDE_RULES
    try:
        if not folder_at(root, base):
            return []
    except OSError:
        return []  # the inventory reports a rules folder it cannot read as an ERROR
    walk = walk_files(root, base, _is_markdown)
    findings = outside_link_findings(root, walk)
    for path in sorted(walk.paths):
        rel = path.relative_to(root).as_posix()
        text = read_text_or_none(root, path)
        if text is None:
            findings.append(
                Finding("ERROR", "claude-memory", rel, message="Could not read, so the rule was not checked")
            )
            continue
        # The memory page has a rule's front matter removed before it loads, and names no comment stripped from one.
        findings.extend(_length_finding(rel, _lexed_body(text)))
        findings.extend(_rule_scope(root, path, rel, text))
    return findings


def _split_globs(text: str) -> list[str] | None:
    """The globs of a comma-separated string, or None where a comma stands inside braces or brackets, or after a
    backslash, since the memory page does not say whether such a comma separates two. A backslash takes the next
    character as text."""
    depth = 0
    escaped = False
    for character in text:
        if character == "," and (escaped or depth):
            return None
        if escaped:
            escaped = False
        elif character == "\\":
            escaped = True
        elif character in "{[":
            depth += 1
        elif character in "}]":
            depth = max(depth - 1, 0)
    return [glob.strip() for glob in text.split(",")]


def _paths_scope(rel: str, paths: FrontmatterValue) -> Finding:
    """What a rule's paths value, as `_frontmatter` reads it, scopes the rule to: a YAML list's globs, or a
    comma-separated string's."""
    if isinstance(paths, NotText):
        return Finding(
            "WARNING",
            "claude-memory",
            rel,
            message="The audit could not read paths as YAML text, so the rule's scope was not checked: "
            f"{paths.reason}; quote each glob pattern YAML does not read as text",
        )
    globs = paths if isinstance(paths, list) else []
    string = paths.strip() if isinstance(paths, str) else ""
    if string and "\n" not in string:
        split = _split_globs(string)
        if split is None:
            return Finding(
                "INFO",
                "claude-memory",
                rel,
                message=f"Rule scoped by the string {listed_names([string], line=str)}; the memory page does not say "
                "how a comma inside braces or brackets, or after a backslash, is split in a string, so its globs are "
                "not named; write them as a YAML list",
            )
        globs = split
    if globs and all(globs):
        return Finding("INFO", "claude-memory", rel, message=f"Rule scoped to {listed_names(globs, line=str)}")
    return Finding(
        "WARNING",
        "claude-memory",
        rel,
        message="paths should be a YAML list or a comma-separated string of glob patterns on one line, each of them "
        "named, as the memory page gives it",
    )


def _rule_scope(root: Path, path: Path, rel: str, text: str) -> list[Finding]:
    """Whether a rule loads at launch or by the globs its paths frontmatter gives. A frontmatter line a lone carriage
    return ends is reported unchecked: the memory page states no line-ending rule and loads a rule whose frontmatter
    it cannot parse as one with no paths, so whether Claude Code reads those paths is unknown, and Codex, whose
    reading the frontmatter reader's refusal names, does not read .claude/rules."""
    written = read_written_or_none(root, path)
    try:
        document_lines(written or "")
    except LoneCarriageReturnError as error:
        return [
            Finding(
                "ERROR",
                "claude-memory",
                rel,
                message=f"Frontmatter line {error.line} ends with a carriage return alone, and the memory page does "
                "not say how Claude Code reads one, so whether the rule loads at launch or by its paths was not "
                "checked; end the line with LF or CRLF",
            )
        ]
    except FrontmatterError:
        pass  # _frontmatter reports it
    if not text.startswith("---"):
        values: dict[str, FrontmatterValue] = {}
        problems: list[Finding] = []
    else:
        values, problems = _frontmatter(root, path)
        for problem in problems:
            problem.path, problem.check = rel, "claude-memory"
    if "paths" not in values:
        return [*problems, Finding("INFO", "claude-memory", rel, message="Rule without paths: loads at launch")]
    return [*problems, _paths_scope(rel, values["paths"])]


# ---------------------------------------------------------------------------
# Codex's project configuration
# ---------------------------------------------------------------------------

CODEX_HOOKS_FILE = ".codex/hooks.json"
CODEX_AGENTS = ".codex/agents"
CODEX_RULES = ".codex/rules"
# The hooks page's events, the two model-request events among them; its handler types, of which it parses prompt and
# agent but skips them; and the guards it says a background hook cannot be: tool policies, permission decisions,
# prompt rejection, and turn continuation.
CODEX_HOOKS = HookRules(
    runtime="Codex",
    events=frozenset(
        {
            "PreModelRequest",
            "PostModelRequest",
            "PreToolUse",
            "PermissionRequest",
            "PostToolUse",
            "PreCompact",
            "PostCompact",
            "UserPromptSubmit",
            "SubagentStop",
            "Stop",
            "Interrupt",
            "SessionStart",
            "SubagentStart",
            "SessionEnd",
        }
    ),
    types={"command": ("command",), "mcp_tool": ("server", "tool"), "prompt": (), "agent": ()},
    skipped_types=frozenset({"prompt", "agent"}),
    # "SessionEnd doesn't support MCP tool hooks", under MCP tool hooks; prompt and agent, skipped everywhere, are named
    # before an event's types are read.
    event_types={"SessionEnd": frozenset({"command"})},
    # The page does not say whether Codex skips an mcp_tool hook on SessionEnd or refuses the configuration.
    unsupported_outcomes={},
    short_timeout_events=frozenset({"SessionEnd", "Interrupt"}),
    # "SessionEnd and Interrupt use 1 second by default and support up to 3 seconds."
    timeout_limits={"SessionEnd": 3, "Interrupt": 3},
    long_timeout_types=frozenset({"command", "mcp_tool"}),
    on_failure=False,
    guard_events=frozenset({"PreToolUse", "PermissionRequest", "UserPromptSubmit", "Stop"}),
    background_fields=("async",),
    on_failure_ignored_events=frozenset(),
    if_events=None,
    # Matcher patterns: "Only some current Codex events honor matcher". Its table gives these "not supported", noting
    # "Any configured matcher is ignored for this event".
    matcherless_events=frozenset({"UserPromptSubmit", "Stop", "Interrupt"}),
    # The table gives the model-request events "not supported" too, without that note.
    matcher_unstated_events=frozenset({"PreModelRequest", "PostModelRequest"}),
    launch_skipped_mcp_events={},
)
# The fields Codex's subagents page requires of a custom agent file, and the session settings it says such a file
# cannot override.
CODEX_AGENT_REQUIRED = ("name", "description", "developer_instructions")
CODEX_AGENT_IGNORED = ("sandbox_mode", "approval_policy", "model_provider", "mcp_servers")
CODEX_RULE_DECISIONS = ("allow", "prompt", "forbidden")
# The approval_policy values Codex's configuration reference no longer takes, with the severity and the reason each
# draws: "untrusted is unsupported, and on-failure is deprecated", and its approvals page says the retired untrusted
# "can prevent either client from starting".
CODEX_RETIRED_APPROVALS = {
    "untrusted": ("ERROR", "Codex no longer supports it, and the retired setting can prevent Codex from starting"),
    "on-failure": ("WARNING", "Codex has deprecated it"),
}
# The keys the configuration reference says Codex ignores in a project-local .codex/config.toml, reading them only from
# user-level config: machine-local provider, auth, host-owned app request metadata, notification, configuration profile
# selection, and telemetry routing keys.
CODEX_PROJECT_IGNORED = (
    "openai_base_url",
    "chatgpt_base_url",
    "apps_mcp_product_sku",
    "model_provider",
    "model_providers",
    "notify",
    "profile",
    "profiles",
    "experimental_realtime_ws_base_url",
    "otel",
)
# The configuration reference says not to combine default_permissions with either of these.
CODEX_LEGACY_SANDBOX = {"sandbox_mode": "sandbox_mode", "sandbox_workspace_write": "a [sandbox_workspace_write] table"}


def check_codex(root: Path) -> list[Finding]:
    """Codex's project configuration under .codex: the settings of config.toml, and its hooks, custom agents, and
    rules, each of which Codex loads once the project's .codex layer is trusted."""
    return [*_codex_settings(root), *_codex_hooks(root), *_codex_agents(root), *_codex_rules(root)]


def _codex_settings(root: Path) -> list[Finding]:
    """The session settings of .codex/config.toml the configuration reference ignores, retires, or says not to
    combine: a key Codex ignores in a project's config, a retired approval_policy, and default_permissions beside
    sandbox_mode or a [sandbox_workspace_write] table. What its profiles hold is not read, since the reference says
    Codex ignores profiles in a project's config. check_mcp reports a config.toml that does not parse."""
    config = _codex_config(root)
    findings = [
        Finding(
            "WARNING",
            "codex-config",
            CODEX_CONFIG,
            message=f"{key} is set in the project's .codex/config.toml, where Codex ignores it; Codex reads it only "
            "from the user-level ~/.codex/config.toml",
        )
        for key in CODEX_PROJECT_IGNORED
        if key in config
    ]
    approval = config.get("approval_policy")
    if isinstance(approval, str) and approval in CODEX_RETIRED_APPROVALS:
        severity, reason = CODEX_RETIRED_APPROVALS[approval]
        findings.append(
            Finding(
                severity,
                "codex-config",
                CODEX_CONFIG,
                message=f"approval_policy = '{approval}': {reason}; use 'on-request' for interactive runs or 'never' "
                "for non-interactive runs",
            )
        )
    if "default_permissions" in config:
        findings.extend(
            Finding(
                "WARNING",
                "codex-config",
                CODEX_CONFIG,
                message=f"default_permissions is set together with {label}, which Codex's configuration reference "
                "says not to combine; set either default_permissions and its [permissions] tables, or sandbox_mode "
                "and [sandbox_workspace_write]",
            )
            for key, label in CODEX_LEGACY_SANDBOX.items()
            if key in config
        )
    return findings


def _codex_hooks(root: Path) -> list[Finding]:
    """Hooks from .codex/hooks.json and from the [hooks] tables of .codex/config.toml, which Codex merges, warning at
    startup, when one layer holds both. check_mcp reports a config.toml that does not parse."""
    findings: list[Finding] = []
    path = root / CODEX_HOOKS_FILE
    file_hooks = None
    try:
        present = file_at(root, path)
        data = json_reader.loads(read_text(root, path)) if present else None
    # ValueError covers the decode errors, UnicodeError, an over-long integer, and nesting json_reader refuses
    except (OSError, ValueError) as error:
        return [Finding("ERROR", "codex-hook", CODEX_HOOKS_FILE, message=f"Could not read or parse: {error}")]
    if present:
        if not isinstance(data, dict):
            return [Finding("ERROR", "codex-hook", CODEX_HOOKS_FILE, message="Top-level value must be an object")]
        file_hooks = data.get("hooks")
        findings.extend(
            Finding(severity, "codex-hook", CODEX_HOOKS_FILE, message=message)
            for severity, message in hook_problems(CODEX_HOOKS, file_hooks)
        )
    table_hooks = _codex_config(root).get("hooks")
    findings.extend(
        Finding(severity, "codex-hook", CODEX_CONFIG, message=message)
        for severity, message in hook_problems(CODEX_HOOKS, table_hooks)
    )
    if file_hooks is not None and table_hooks is not None:
        findings.append(
            Finding(
                "WARNING",
                "codex-hook",
                CODEX_HOOKS_FILE,
                message="Hooks are configured in both .codex/hooks.json and .codex/config.toml; Codex merges them "
                "and warns at startup",
            )
        )
    return findings


def _folder_files(root: Path, folder: str, pattern: str) -> Listing:
    """The files directly in a runtime's folder, one of Codex's or Copilot's hooks folder, that match `pattern`, or
    none when there is no such folder.
    Raises OSError for one that cannot be examined or listed, or a file in its place, which the inventory reports."""
    directory = root / folder
    if not folder_at(root, directory):
        return Listing()
    return regular_files(root, list_directory(root, directory, pattern))


def _codex_agents(root: Path) -> list[Finding]:
    """Each custom agent TOML file: one that does not parse, a required field it lacks, and a session setting it
    sets that Codex ignores there."""
    try:
        listing = _folder_files(root, CODEX_AGENTS, "*.toml")
    except OSError:
        return []  # the inventory reports a Codex folder it cannot read as an ERROR
    findings = outside_link_findings(root, listing)
    for path in listing.paths:
        rel = path.relative_to(root).as_posix()
        try:
            agent = tomllib.loads(read_bytes(root, path).decode())
        # ValueError covers the decode errors, UnicodeError, and an over-long integer; RecursionError, deep TOML
        except (OSError, ValueError, RecursionError) as error:
            findings.append(Finding("ERROR", "codex-agent", rel, message=f"Could not read or parse: {error}"))
            continue
        findings.extend(
            Finding("ERROR", "codex-agent", rel, message=f"Custom agent requires {key}")
            for key in CODEX_AGENT_REQUIRED
            if not (isinstance(agent.get(key), str) and agent[key].strip())
        )
        findings.extend(
            Finding(
                "WARNING",
                "codex-agent",
                rel,
                message=f"{key} has no effect in a custom agent file; the parent session's setting applies",
            )
            for key in CODEX_AGENT_IGNORED
            if key in agent
        )
    return findings


def _codex_rules(root: Path) -> list[Finding]:
    """Each rules file, read as the Starlark it is with Python's parser, which never runs it: one that does not parse,
    and each prefix_rule, whose decision defaults to allow, that lets a command run outside the sandbox."""
    try:
        listing = _folder_files(root, CODEX_RULES, "*.rules")
    except OSError:
        return []  # the inventory reports a Codex folder it cannot read as an ERROR
    findings = outside_link_findings(root, listing)
    for path in listing.paths:
        rel = path.relative_to(root).as_posix()
        try:
            tree = python_reader.parse(read_text(root, path), rel)
        except (OSError, UnicodeError, python_reader.PythonRefused) as error:
            findings.append(Finding("ERROR", "codex-rule", rel, message=f"Could not read or parse: {error}"))
            continue
        called = {id(node.func) for node in ast.walk(tree) if _is_prefix_rule_call(node)}
        for node in ast.walk(tree):
            if _is_prefix_rule_call(node):
                findings.extend(
                    Finding(severity, "codex-rule", rel, node.lineno, message)
                    for severity, message in _prefix_rule_problems(node)
                )
            elif (
                isinstance(node, ast.Name)
                and node.id == PREFIX_RULE
                and isinstance(node.ctx, ast.Load)
                and id(node) not in called
            ):
                findings.append(Finding("ERROR", "codex-rule", rel, node.lineno, PREFIX_RULE_UNCALLED))
    return findings


PREFIX_RULE = "prefix_rule"
# A rule made through another name, a list, or a function the file passes prefix_rule to is one the audit cannot read,
# so it is never taken for no rule: an alias that allows a command would otherwise pass unseen.
PREFIX_RULE_UNCALLED = "prefix_rule is used other than in a direct call, so the rule it makes is not read"
PREFIX_RULE_UNPLACED = (
    "prefix_rule gives a field without a keyword where the audit cannot tell which it is, so the rule is not read"
)


def _is_prefix_rule_call(node: ast.AST) -> TypeGuard[ast.Call]:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == PREFIX_RULE


def _literal(node: ast.expr | None) -> Any:
    """A node's literal value, or the node itself when it is not a literal."""
    if node is None:
        return None
    try:
        return python_reader.literal(node)
    except python_reader.CONTENT_ERRORS:
        return node


def _prefix_rule_problems(call: ast.Call) -> list[tuple[str, str]]:
    """A rule's problems, its pattern read by keyword or as its one positional argument, as Codex accepts it, and its
    other fields by keyword only."""
    keywords = {keyword.arg: keyword.value for keyword in call.keywords if keyword.arg}
    if (
        len(call.args) > 1
        or any(isinstance(argument, ast.Starred) for argument in call.args)
        or (call.args and "pattern" in keywords)
    ):
        return [("ERROR", PREFIX_RULE_UNPLACED)]
    pattern = _literal(keywords["pattern"] if "pattern" in keywords else (call.args[0] if call.args else None))
    decision = _literal(keywords.get("decision")) if "decision" in keywords else "allow"
    if not isinstance(pattern, list) or not pattern:
        return [("ERROR", "prefix_rule needs a non-empty literal pattern list")]
    if decision not in CODEX_RULE_DECISIONS:
        return [("ERROR", "prefix_rule decision must be 'allow', 'prompt', or 'forbidden'")]
    if decision != "allow":
        return []
    shown = " ".join(token if isinstance(token, str) else str(token) for token in pattern)
    return [
        (
            "WARNING",
            f"prefix_rule allows '{shown}' to run outside the sandbox without prompting, for everyone who trusts "
            "this project",
        )
    ]


# ---------------------------------------------------------------------------
# Copilot CLI hooks
# ---------------------------------------------------------------------------

# Hook events: the table of "every supported event", each with the PascalCase name a heading or the Claude-format
# matchers note pairs with it, or None where the page gives the camelCase name alone.
COPILOT_HOOK_EVENTS: dict[str, str | None] = {
    "agentStop": "Stop",
    "errorOccurred": "ErrorOccurred",
    "notification": None,
    "permissionRequest": "PermissionRequest",
    "postToolUse": "PostToolUse",
    "postToolUseFailure": "PostToolUseFailure",
    "preCompact": "PreCompact",
    "preToolUse": "PreToolUse",
    "sessionEnd": "SessionEnd",
    "sessionStart": "SessionStart",
    "subagentStart": None,
    "subagentStop": "SubagentStop",
    "userPromptSubmitted": "UserPromptSubmit",
    "userPromptTransformed": None,
}
# The page says an event's name may be configured in PascalCase, so the PascalCase form of a listed name that it does
# not itself give, such as AgentStop beside Stop, is one it leaves open.
COPILOT_UNNAMED_EVENTS = {
    pascal: event for event, paired in COPILOT_HOOK_EVENTS.items() if (pascal := event[0].upper() + event[1:]) != paired
}
# Each name of an event, as the event the page's table lists it under.
COPILOT_EVENT_OF = {
    **{event: event for event in COPILOT_HOOK_EVENTS},
    **{paired: event for event, paired in COPILOT_HOOK_EVENTS.items() if paired},
    **COPILOT_UNNAMED_EVENTS,
}
# Matcher filtering: the events whose hooks take a matcher.
COPILOT_MATCHER_EVENTS = frozenset(
    {"notification", "permissionRequest", "postToolUse", "preCompact", "preToolUse", "subagentStart"}
)
# Claude-format matchers: the names on which `*`, `**`, or an empty matcher fires for every tool. On any other a matcher
# is a regular expression, which neither `*` nor `**` is.
COPILOT_CLAUDE_MATCHERS = frozenset({"PreToolUse", "PermissionRequest"})
COPILOT_EVERY_TOOL = ("*", "**")
# HTTP hooks: "For preToolUse and permissionRequest, must use https:// because the response can grant tool permissions".
COPILOT_HTTPS_EVENTS = frozenset({"preToolUse", "permissionRequest"})
# Command hooks: the fields a shell runs, one of which is required unless exec is given.
COPILOT_SHELL_FIELDS = ("bash", "powershell", "command")
COPILOT_FILE_HOOKS = HookRules(
    runtime="Copilot CLI",
    events=frozenset(COPILOT_EVENT_OF) - frozenset(COPILOT_UNNAMED_EVENTS),
    # What a command hook requires is one of several fields, which _copilot_command_problems reads.
    types={"command": (), "http": ("url",), "prompt": ("prompt",)},
    skipped_types=frozenset(),
    # Prompt hooks "are only supported on sessionStart".
    event_types={
        name: frozenset({"command", "http"}) for name, event in COPILOT_EVENT_OF.items() if event != "sessionStart"
    },
    unsupported_outcomes={},
    short_timeout_events=frozenset(),
    timeout_limits={},
    long_timeout_types=frozenset(),
    on_failure=False,
    guard_events=frozenset(),
    background_fields=(),
    on_failure_ignored_events=frozenset(),
    if_events=None,
    matcherless_events=frozenset(),
    matcher_unstated_events=frozenset(
        name for name, event in COPILOT_EVENT_OF.items() if event not in COPILOT_MATCHER_EVENTS
    ),
    launch_skipped_mcp_events={},
    flat=True,
    default_type="command",
    timeout_fields=("timeoutSec", "timeout"),
    unnamed_events=COPILOT_UNNAMED_EVENTS,
    cloud_agent=True,
)
# "Cloud agent does not load settings.json."
COPILOT_SETTINGS_HOOKS = replace(COPILOT_FILE_HOOKS, cloud_agent=False)


def check_copilot_hooks(root: Path) -> list[Finding]:
    """The hooks Copilot CLI reads from the repository: the .json files directly in .github/hooks, and the hooks field
    of .github/copilot/settings.json."""
    try:
        listing = _folder_files(root, COPILOT_HOOKS, "*.json")
    except OSError:
        listing = Listing()  # the inventory reports a hooks folder it cannot list as an ERROR
    return [
        *(finding for path in listing.paths for finding in _copilot_hook_file(root, path)),
        *_copilot_settings_hooks(root),
    ]


def _copilot_hook_file(root: Path, path: Path) -> list[Finding]:
    rel = path.relative_to(root).as_posix()
    try:
        data = json_reader.loads(read_text(root, path))
    # ValueError covers the decode errors, UnicodeError, an over-long integer, and nesting json_reader refuses
    except (OSError, ValueError) as error:
        return [Finding("ERROR", "copilot-hook", rel, message=f"Could not read or parse: {error}")]
    if not isinstance(data, dict):
        return [Finding("ERROR", "copilot-hook", rel, message="Top-level value must be an object")]
    problems: list[tuple[str, str]] = []
    if "version" not in data:
        problems.append(
            (
                "WARNING",
                "The file sets no version; GitHub's hooks reference gives a hook file version 1, and does not say what "
                "Copilot CLI does with one that sets none",
            )
        )
    elif data["version"] != 1 or isinstance(data["version"], bool):
        problems.append(("ERROR", "version must be 1, or Copilot CLI rejects the file"))
    if data.get("disableAllHooks") is True:
        problems.append(("INFO", "disableAllHooks is true, so none of this file's hooks run"))
    problems.extend(hook_problems(COPILOT_FILE_HOOKS, data.get("hooks")))
    return [Finding(severity, "copilot-hook", rel, message=message) for severity, message in problems]


def _copilot_settings_hooks(root: Path) -> list[Finding]:
    path = root / COPILOT_SETTINGS
    try:
        if not file_at(root, path):
            return []
        text = read_text(root, path)
    except (OSError, UnicodeError) as error:
        return [Finding("ERROR", "copilot-hook", COPILOT_SETTINGS, message=f"Could not read: {error}")]
    try:
        # Copilot CLI's configuration directory reference has its settings file hold comments, and its changelog names
        # trailing commas in a repository's.
        data = json_reader.loads(without_comments(text))
    except ValueError as error:
        message = f"Its hooks were not checked, since it does not parse: {error}"
        return [Finding("WARNING", "copilot-hook", COPILOT_SETTINGS, message=message)]
    if not isinstance(data, dict):
        return [Finding("ERROR", "copilot-hook", COPILOT_SETTINGS, message="Top-level value must be an object")]
    problems: list[tuple[str, str]] = []
    if data.get("disableAllHooks") is True:
        problems.append(
            (
                "INFO",
                "disableAllHooks is true, so Copilot CLI runs no hook in this repository, from any source, but an "
                "administrator's policy hooks",
            )
        )
    problems.extend(hook_problems(COPILOT_SETTINGS_HOOKS, data.get("hooks")))
    if any(severity == "ERROR" for severity, _ in problems):
        problems.append(
            (
                "WARNING",
                "Copilot CLI rejects the whole 'hooks' field of a settings file for one malformed entry, so an error "
                "in it can stop every hook the file sets",
            )
        )
    return [Finding(severity, "copilot-hook", COPILOT_SETTINGS, message=message) for severity, message in problems]


def _copilot_entry_problems(rules: HookRules, event: str, entry: Any) -> list[tuple[str, str]]:
    """The severity and message of each problem one hook of Copilot CLI's flat list has."""
    if isinstance(entry, dict) and isinstance(entry.get("hooks"), list):
        return [
            (
                "WARNING",
                f"Hook on '{event}': an entry nests its handlers in a 'hooks' list, as Claude Code's do, and GitHub's "
                "hooks reference does not say whether Copilot CLI reads that form; list each hook directly under its "
                "event",
            )
        ]
    problems = _hook_handler_problems(rules, event, entry)
    if not isinstance(entry, dict):
        return problems
    kind = entry.get("type", rules.default_type)
    prompt = entry.get("prompt")
    if kind == "command":
        problems.extend(_copilot_command_problems(rules, event, entry))
    elif kind == "http" and isinstance(entry.get("url"), str) and entry["url"].strip():
        problems.extend(_copilot_url_problems(event, entry["url"], entry.get("allowedEnvVars")))
    elif (
        kind == "prompt"
        and rules.cloud_agent
        and COPILOT_EVENT_OF[event] == "sessionStart"
        and isinstance(prompt, str)
        and prompt.strip()
    ):
        problems.append(
            (
                "WARNING",
                f"Hook on '{event}': the cloud agent, which reads this file too, runs non-interactively, so this "
                "prompt hook may not fire there",
            )
        )
    # The page gives a timeout the type number, which JSON's null is not, and reads the alias only where the first
    # field is absent.
    limit = next((name for name in rules.timeout_fields if name in entry), None)
    if limit and entry[limit] is None:
        problems.append(("ERROR", f"Hook on '{event}': {limit} must be a positive number of seconds"))
    if "matcher" in entry:
        problems.extend(_copilot_matcher_problems(rules, event, entry["matcher"]))
    return problems


def _copilot_command_problems(rules: HookRules, event: str, entry: dict[str, Any]) -> list[tuple[str, str]]:
    """A command hook that runs nothing, gives an executable beside a shell command, or runs on Copilot CLI alone from
    a file the cloud agent reads too."""
    given = [
        name for name in (*COPILOT_SHELL_FIELDS, "exec") if isinstance(entry.get(name), str) and entry[name].strip()
    ]
    shells = [name for name in given if name != "exec"]
    if not given:
        return [("ERROR", f"Hook on '{event}': a command hook needs 'bash', 'powershell', 'command', or 'exec'")]
    if "exec" in given and shells:
        names = " or ".join(f"'{name}'" for name in shells)
        return [("ERROR", f"Hook on '{event}': 'exec' cannot be combined with {names}")]
    if rules.cloud_agent and "bash" not in given and "command" not in given:
        return [
            (
                "WARNING",
                f"Hook on '{event}': the cloud agent, which reads this file too, runs only a hook's 'bash' or "
                "'command', so it does not run this one",
            )
        ]
    return []


def _copilot_url_problems(event: str, url: str, allowed_variables: object) -> list[tuple[str, str]]:
    """An http hook's url that Copilot CLI rejects, or sends to only where a variable allows this machine."""
    try:
        parts = urlsplit(url)
        scheme, host = parts.scheme, parts.hostname or ""
    except ValueError:
        scheme, host = "", ""
    if scheme == "https" and host:
        return []
    if scheme != "http" or not _is_this_machine(host):
        return [("ERROR", f"Hook on '{event}': url must be an https URL")]
    if COPILOT_EVENT_OF[event] in COPILOT_HTTPS_EVENTS:
        reason = "url must use https on this event, since the response can grant tool permissions"
        return [("ERROR", f"Hook on '{event}': {reason}")]
    if allowed_variables:
        return [("ERROR", f"Hook on '{event}': url must use https when allowedEnvVars is set")]
    return [
        (
            "WARNING",
            f"Hook on '{event}': Copilot CLI sends to an http URL on this machine only where "
            "COPILOT_HOOK_ALLOW_LOCALHOST=1 is set, and rejects it elsewhere",
        )
    ]


def _is_this_machine(host: str) -> bool:
    """Whether a URL's host is one the page lets an http URL name: localhost, an address in 127.0.0.0/8, or ::1."""
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False  # a name, whatever address it starts with
    return address == ipaddress.IPv6Address("::1") or (address.version == 4 and address.is_loopback)


def _copilot_matcher_problems(rules: HookRules, event: str, matcher: object) -> list[tuple[str, str]]:
    if not isinstance(matcher, str):
        return [("ERROR", f"Hook on '{event}': a matcher must be text")]
    if event in rules.matcher_unstated_events:
        return [_matcher_unstated(rules, event, matcher, "the hook runs")]
    if matcher == "" and event not in COPILOT_CLAUDE_MATCHERS:
        # Matcher filtering: a matcher "is compiled as ^(?:PATTERN)$ and must match the full value".
        return [
            (
                "ERROR",
                f"Hook on '{event}': an empty matcher must match the whole value, so it matches none and the hook "
                "never fires; leave matcher out to run it every time",
            )
        ]
    if matcher in COPILOT_EVERY_TOOL and event not in COPILOT_CLAUDE_MATCHERS:
        return [
            (
                "ERROR",
                f"Hook on '{event}': the matcher {matcher!r} is no regular expression, so Copilot CLI skips the hook; "
                "leave matcher out to run it every time",
            )
        ]
    return []


# ---------------------------------------------------------------------------
# Behavioral constraints
# ---------------------------------------------------------------------------

QUALITY_GATE_PATTERNS = (
    # Coverage threshold: "coverage must stay at or above 80%", "90% branch coverage".
    re.compile(
        r"\bcoverage\b[^\n]{0,80}?\b\d{1,3}(?:\.\d+)?\s*%"
        r"|\b\d{1,3}(?:\.\d+)?\s*%\s+(?:line\s+|branch\s+|statement\s+|test\s+)?coverage\b",
        re.IGNORECASE,
    ),
    # Lint severity level: "--severity=warning", "treat warnings as errors", "--max-warnings 0".
    re.compile(
        r"--severity[= ](?:style|info|warning|error)\b|\bwarnings?\s+as\s+errors\b"
        r"|\bTreatWarningsAsErrors\b|-Werror\b|--max-warnings[= ]0\b",
        re.IGNORECASE,
    ),
    # Pass/fail gate: "every check must pass", "all tests pass".
    re.compile(
        r"\b(?:every|all)\s+(?:required\s+)?(?:checks?|tests?|gates?)\s+(?:must\s+|should\s+)?pass(?:es)?\b",
        re.IGNORECASE,
    ),
)


def check_behavioral_constraints(root: Path) -> list[Finding]:
    """The rules the agent reads in CLAUDE.md, each file read as Claude Code injects it (`claude_injected_text`)."""
    findings: list[Finding] = []
    claude_md = claude_md_text(root, claude_injected_text)
    if claude_md is None:  # absent, or unreadable, which the inventory reports as an ERROR
        return findings
    path, content = claude_md

    lower = content.lower()

    if "never disable" not in lower and "never suppress" not in lower:
        findings.append(
            Finding(
                severity="WARNING",
                check="behavioral",
                path=path,
                message="No 'never disable/suppress' rule found",
            )
        )

    if not re.search(r"\b(?:never|do not|don't)\s+work\s*around\b", lower):
        findings.append(
            Finding(
                severity="WARNING",
                check="behavioral",
                path=path,
                message=(
                    "No rule forbidding workarounds for failing checks "
                    "(skip or expected-failure markers, weakened gates, TODO comments)"
                ),
            )
        )

    if not any(pattern.search(content) for pattern in QUALITY_GATE_PATTERNS):
        findings.append(
            Finding(
                severity="WARNING",
                check="behavioral",
                path=path,
                message=(
                    "No quality gate found (a coverage threshold, a lint severity level, "
                    "or a rule that every check must pass)"
                ),
            )
        )

    return findings


# ---------------------------------------------------------------------------
# Ownership tracking
# ---------------------------------------------------------------------------


def check_ownership(
    root: Path,
    manifest: dict[str, Any],
) -> list[Finding]:
    """Every comment-supporting manifest artifact carries the ownership marker.

    A JSON artifact is owned through its manifest hash, which the manifest schema requires, and a path that is
    rejected, missing, or unreadable is parity's finding.
    """
    findings: list[Finding] = []
    for artifact in manifest.get("artifacts", []):
        path_str = artifact.get("path", "")
        if path_str.endswith(".json") or validate_manifest_path(path_str):
            continue
        content = read_text_or_none(root, root / path_str)
        if content is not None and not has_ownership_marker(content):
            findings.append(
                Finding(
                    severity="ERROR",
                    check="ownership",
                    path=path_str,
                    message="Generated file missing embedded ownership marker",
                )
            )
    return findings


# ---------------------------------------------------------------------------
# User-authored collisions
# ---------------------------------------------------------------------------


def check_collisions(
    root: Path,
    manifest: dict[str, Any],
) -> list[Finding]:
    """An unmarked AGENTS.md or Copilot instructions file; one that cannot be read is the inventory's ERROR, since
    whether it carries the marker is unknown."""
    findings: list[Finding] = []
    runtimes = manifest.get("runtimes", [])

    content = read_text_or_none(root, root / "AGENTS.md")
    if "codex" in runtimes and content is not None and not has_ownership_marker(content):
        findings.append(
            Finding(
                severity="ERROR",
                check="collision",
                path="AGENTS.md",
                message="User-authored AGENTS.md would conflict with generated adapter",
            )
        )

    copilot_surfaces = {"vscode", "jetbrains", "copilot_app", "copilot_cli", "cloud_agent", "code_review"}
    content = read_text_or_none(root, root / ".github/copilot-instructions.md")
    if (
        copilot_surfaces & set(manifest.get("surfaces", []))
        and content is not None
        and not has_ownership_marker(content)
    ):
        findings.append(
            Finding(
                severity="ERROR",
                check="collision",
                path=".github/copilot-instructions.md",
                message="User-authored copilot-instructions.md would conflict with generated projection",
            )
        )
    return findings


# ---------------------------------------------------------------------------
# Known limitations that apply to this repository
# ---------------------------------------------------------------------------


def check_limitations(root: Path, manifest: dict[str, Any], *, scheme: bool = True) -> list[Finding]:
    """Report each documented static-audit limitation this repository actually hits; the provenance-only note on a
    generated Copilot projection only with `scheme`, where the provenance check runs."""
    findings: list[Finding] = []

    def note(path: str | None, message: str) -> None:
        findings.append(Finding(severity="INFO", check="limitation", path=path, message=message))

    artifact_paths = [
        artifact["path"]
        for artifact in manifest.get("artifacts", [])
        if isinstance(artifact, dict) and isinstance(artifact.get("path"), str)
    ]
    for path in sorted(artifact_paths):
        if path.endswith((".toml", ".yml", ".yaml")):
            note(path, "Only the ownership marker is checked; content drift inside this file is not detected")
    if manifest and "copilot_sections" not in manifest and ".github/copilot-instructions.md" in artifact_paths:
        note(
            ".github/ai-config-manifest.json",
            "Manifest predates copilot_sections; Copilot parity assumes the default sections",
        )
    projection_folders = (".github/skills", ".github/agents") if scheme else ()
    for directory in projection_folders:
        base = root / directory
        try:
            if not folder_at(root, base):
                continue
        except OSError:
            continue  # check_copilot_configuration reports a folder it cannot list as an ERROR
        for path in sorted(regular_files(root, walk_files(root, base, lambda name: name.endswith(".md"))).paths):
            rel = path.relative_to(root).as_posix()
            try:
                generated = has_ownership_marker(read_text(root, path))
            except (OSError, UnicodeError):
                generated = False
            if generated or manifest_name(root, path) in artifact_paths:
                note(rel, "Generated Copilot projection is provenance-checked only, not reconstructed")
    instructions = root / ".github/instructions"
    if found_folder(root, instructions) and walk_files(root, instructions, _is_path_instructions).paths:
        note(".github/instructions", "Path-specific instructions are not checked for contradictions or overlap")
    for nested in _nested_files(root, ".mcp.json"):
        note(nested.relative_to(root).as_posix(), "Nested .mcp.json files are not validated")
    return findings


# ---------------------------------------------------------------------------
# Main audit orchestrator
# ---------------------------------------------------------------------------


def examined_root(root: Path) -> Path:
    """The repository the user names, made absolute with its links followed, since a relative root such as "." has no
    name of its own; the tree the audit's reader is then bound to."""
    return resolved_path(root)


def audit(root: Path) -> AuditResult:
    """Run all audit checks and return the result."""
    named, root = root, examined_root(root)  # an absolute import may be written below either
    result = AuditResult(repository=root.name, root=str(root))

    # Step 1: Inventory
    result.findings.extend(check_inventory(root))
    _authority_and_checks(root, result, named)
    result.findings = _left_to_reading_check(_one_unread_error_per_path(_one_finding_per_link(result.findings)))
    return result


# The fixed files whose own check asks whether the file is there inside the handler that reports its read failure, so
# its ERROR names every failure the inventory's examination of the file meets: a stat that fails, or a folder or
# anything else in the file's place.
SELF_REPORTED_FILES: frozenset[str] = frozenset(
    {*MCP_JSON_FILES, CODEX_CONFIG, CLAUDE_SETTINGS, CODEX_HOOKS_FILE, COPILOT_SETTINGS}
)


def _left_to_reading_check(findings: list[Finding]) -> list[Finding]:
    """The findings without the inventory's ERROR at one of SELF_REPORTED_FILES its own check reported as an ERROR,
    so the path is reported once, by the check that reads it. Where that check did not report it, the inventory's
    ERROR stays, so the file is never passed by."""
    reported = {
        finding.path
        for finding in findings
        if finding.severity == "ERROR" and finding.check != "inventory" and finding.path in SELF_REPORTED_FILES
    }
    return [
        finding
        for finding in findings
        if not (finding.severity == "ERROR" and finding.check == "inventory" and finding.path in reported)
    ]


def _one_finding_per_link(findings: list[Finding]) -> list[Finding]:
    """The findings with each link that leads out of the repository reported once, though several listings skip it."""
    seen: set[str | None] = set()
    kept: list[Finding] = []
    for finding in findings:
        if finding.message == OUTSIDE_LINK:
            if finding.path in seen:
                continue
            seen.add(finding.path)
        kept.append(finding)
    return kept


def _authority_and_checks(root: Path, result: AuditResult, named: Path) -> None:
    """Classify the authority into `result`, then, when the inventory found anything to check, add the findings of
    every agent-support check, given the repository's path as `named`, and of the generator scheme's own checks where
    the scheme is the authority."""
    # Step 2: Authority classification, which selects the generator scheme's checks and gates none of the others
    classification, manifest, authority_findings = classify_authority(root)
    result.authority = classification
    result.findings.extend(authority_findings)
    if not any(finding.check == "inventory" for finding in result.findings):
        return  # nothing to check: the scope stays not-applicable, and the result INCONCLUSIVE
    if classification == "conforming":
        _scheme_checks(root, result, manifest, named)
    else:
        # The scheme's declarations, a manifest or a generator's TARGET_ values, are no authority here: the files show
        # the scope, and no check reads the manifest, which for an alternative source is unvalidated.
        result.scope_status, scope_findings = file_scope(root, scheme=False)
        result.findings.extend(scope_findings)
        layering_scope = derive_file_scope(root, scheme=False)
        result.findings.extend(_support_checks(root, {}, layering_scope, named, scheme=False))
        result.review = review_files(root, layering_scope)
        result.findings.extend(check_limitations(root, {}, scheme=False))


def _scheme_checks(root: Path, result: AuditResult, manifest: dict[str, Any], named: Path) -> None:
    """Checks 3 to 14 for a repository the generator scheme governs: the scheme's own checks around every
    agent-support check."""
    # Vocabulary validation (before any checks that depend on manifest values)
    if manifest:
        result.findings.extend(validate_manifest_vocabulary(manifest))

    result.scope_status, scope_findings = check_scope_and_roles(root, manifest or {})
    result.findings.extend(scope_findings)

    # Step 3: Parity validation
    if manifest:
        result.findings.extend(check_parity(root, manifest))

    # Step 4: Orphan detection
    result.findings.extend(check_orphans(root, manifest))

    # Step 6: Instruction layering, over the scope the repository's files show when nothing declares one. The
    # collision check below keeps to a declared scope: it guards a generator's writes, and without one nothing writes.
    layering_scope = derive_file_scope(root) if result.scope_status == "file-derived" else manifest or {}
    result.findings.extend(_support_checks(root, manifest or {}, layering_scope, named, scheme=True))
    result.review = review_files(root, layering_scope)

    # Step 7: Behavioral constraints, the rules of the scheme's own repository
    result.findings.extend(check_behavioral_constraints(root))

    # Step 8: Ownership tracking
    if manifest:
        result.findings.extend(check_ownership(root, manifest))

    # Step 9: User-authored collisions
    result.findings.extend(check_collisions(root, manifest or {}))

    result.findings.extend(check_limitations(root, manifest or {}))


def _support_checks(
    root: Path, manifest: dict[str, Any], layering_scope: dict[str, Any], named: Path, *, scheme: bool
) -> list[Finding]:
    """The agent-support checks, which run on any repository, with instruction layering read over `layering_scope`.
    Outside the scheme the manifest is empty and the provenance check does not run."""
    return [
        # Step 5: MCP configuration
        *check_mcp(root, manifest),
        *check_instruction_layering(root, layering_scope, scheme=scheme),
        *check_copilot_configuration(root, manifest, scheme=scheme),
        *check_claude_code(root, named),
        *check_codex(root),
        *check_copilot_hooks(root),
    ]


# ---------------------------------------------------------------------------
# Output formatting
# ---------------------------------------------------------------------------


def summary_lines(findings: list[Finding]) -> list[str]:
    """Count findings per severity, then INFO findings per check."""
    severities = Counter(f.severity for f in findings)
    info_checks = Counter(f.check for f in findings if f.severity == "INFO")
    lines = [f"SUMMARY {severity} {severities[severity]}" for severity in SEVERITY_ORDER]
    lines.extend(f"SUMMARY INFO {check} {info_checks[check]}" for check in sorted(info_checks))
    return lines


def _validated_scope_status(status: str) -> str:
    if status not in SCOPE_STATUSES:
        raise ValueError(f"Unknown scope status: {status!r}")
    return status


def reported_sources(result: AuditResult, path: Path | None = None) -> dict[str, tuple[Source, ...]]:
    """What each check the findings name derives from, by check name, read from `path` or the skill's own file."""
    sources = check_provenance.load(PROVENANCE if path is None else path, CHECKS)
    return {check: sources[check] for check in sorted({finding.check for finding in result.findings})}


def source_markdown(sources: dict[str, tuple[Source, ...]]) -> list[str]:
    """The report's Sources section: a line per source of each check the findings name."""
    lines = ["", "### Sources", ""]
    if not sources:
        return [*lines, "No findings, so no check to name a source for."]
    return lines + [
        f"- `{check}`: {source.page} — {source.text}" if source.page else f"- `{check}`: decision — {source.text}"
        for check, found in sources.items()
        for source in found
    ]


def format_markdown(result: AuditResult, sources: dict[str, tuple[Source, ...]] | None = None) -> str:
    sorted_findings = result.sorted_findings()
    lines = [
        f"## AI Config Audit — {result.repository}",
        "",
        f"Authority: **{result.authority}**",
        f"Scope: **{_validated_scope_status(result.scope_status)}**",
        "",
        f"RESULT {result.result}",
        *summary_lines(sorted_findings),
        "",
    ]

    if not sorted_findings:
        lines.append("No findings.")
        lines += [] if sources is None else source_markdown(sources)
        return "\n".join(lines) + "\n"

    lines.append("### Findings")
    lines.append("")
    lines.append("| Severity | Check | Path | Line | Message |")
    lines.append("|---|---|---|---|---|")
    for f in sorted_findings:
        line = "" if f.line is None else str(f.line)
        # A path and a message are text the audited repository controls, so each is a literal cell on one line.
        lines.append(
            f"| {f.severity} | {f.check} | {markdown_line(f.path or '')} | {line} | {markdown_line(f.message)} |"
        )
    lines += [] if sources is None else source_markdown(sources)
    return "\n".join(lines) + "\n"


# The INFO findings the relay names too, which the SUMMARY lines alone would hide: each applicable limitation, and the
# layering findings, whose effective sources for each surface the skill's step 2 reads.
RELAYED_INFO_CHECKS = frozenset({"limitation", "layering"})


def relayed(finding: Finding) -> bool:
    """Whether the relay names a finding: every ERROR and WARNING, and each INFO finding of a check in
    RELAYED_INFO_CHECKS."""
    return finding.severity != "INFO" or finding.check in RELAYED_INFO_CHECKS


# What a relayed FINDING's message adds when its path would not print as it is, so the agent, which reads the file a
# finding names by its printed path, never opens another file in its place.
UNPRINTABLE_REASON = (
    "its path holds a character a line shows only as a space or an escape, or ends in whitespace a line drops, so the "
    "path printed names another file"
)
UNPRINTABLE_PATH = " — " + UNPRINTABLE_REASON


def relayed_message(finding: Finding) -> str:
    """A relayed finding's message, ending with `UNPRINTABLE_PATH` when its path would not print as it is."""
    if finding.path and not prints_as_is(finding.path, flat_text):
        return finding.message + UNPRINTABLE_PATH
    return finding.message


def format_relay(result: AuditResult, sources: dict[str, tuple[Source, ...]] | None = None) -> str:
    """The report the skill relays as printed: the authority and scope, the RESULT and SUMMARY lines, a FINDING line
    for each finding `relayed` keeps, a REVIEW line for each file step 2 reads and an UNREVIEWED line, with why, for
    each it must not, and with `sources` a SOURCE line for each source of a check the findings name.
    Every field the repository controls is plain text on its line, through flat_text, never a character entity; a
    finding whose path that changes says so (`relayed_message`)."""
    lines = [
        fact_line("REPOSITORY", result.repository),
        fact_line("AUTHORITY", result.authority),
        fact_line("SCOPE", _validated_scope_status(result.scope_status)),
        f"RESULT {result.result}",
    ]
    sorted_findings = result.sorted_findings()
    lines += summary_lines(sorted_findings)
    lines += [
        fact_line("FINDING", f.severity, f.check, f.path or "", "" if f.line is None else f.line, relayed_message(f))
        for f in sorted_findings
        if relayed(f)
    ]
    lines += [
        fact_line("REVIEW", review.path)
        if review.unreviewed is None
        else fact_line("UNREVIEWED", review.path, review.unreviewed)
        for review in result.review
    ]
    if sources is not None:
        lines += [
            fact_line("SOURCE", check, source.page or "decision", source.text)
            for check, found in sources.items()
            for source in found
        ]
    return "\n".join(lines) + "\n"


def format_json(result: AuditResult, sources: dict[str, tuple[Source, ...]] | None = None) -> str:
    output: dict[str, Any] = {
        "repository": result.repository,
        "root": result.root,
        "authority": result.authority,
        "scopeStatus": _validated_scope_status(result.scope_status),
        "exitCode": result.exit_code,
        "findings": [asdict(f) for f in result.sorted_findings()],
        "review": [asdict(review) for review in result.review],
    }
    if sources is not None:
        output["provenance"] = {
            check: [{"page": s.page, "passage": s.text} if s.page else {"decision": s.text} for s in found]
            for check, found in sources.items()
        }
    return json_writer.dumps(output, indent=2, ensure_ascii=False) + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def print_report(report: str) -> None:
    """Print the report the user asked for, the relay, Markdown, or JSON, as it is."""
    print(report, end="")


def not_a_checkout(root: Path) -> str | None:
    """Why `root` is refused as a repository to audit, or None when a `.git` is in it: no `.git` at all, a link to
    nothing included, since git reads nothing through it; a `.git` that is a link leading out of the root, which the
    audit does not follow to learn what is there; or a `.git` whose stat fails, named with the error rather than read
    as none."""
    marker = root / ".git"
    try:
        if link_out(root, marker) is not None:
            return (
                f"{root} is not a Git repository the audit reads: its .git is a link that leads out of the repository, "
                "which the audit does not follow"
            )
        checkout = anything_at(root, marker)
    except OSError as error:
        return f"{root} could not be examined for a .git: {error}"
    return None if checkout else f"{root} {NO_CHECKOUT}"


# not_a_checkout's reason for a folder with no .git at all, the one reason the search for a repository passes upward.
NO_CHECKOUT = "is not a Git repository (no .git found)"


def enclosing_checkout(start: Path) -> tuple[Path, str | None]:
    """The repository holding the absolute folder `start`: the nearest of it and the folders above it whose .git is a
    checkout's, with None; or the folder where the search stopped, with why. Each folder is judged as `--root` is, by
    not_a_checkout, which reads only its .git entry's own metadata. Only a folder with no .git passes to the one above:
    a .git that leads out of its folder, or that cannot be examined, stops the search there, since one above may be
    another repository the user did not mean. With none up to the file system's root, the reason names `start`."""
    for folder in (start, *start.parents):
        refusal = not_a_checkout(folder)
        if refusal is None:
            return folder, None
        if refusal != f"{folder} {NO_CHECKOUT}":
            return folder, refusal
    return start, f"{start} is in no Git repository (no .git in it or a folder above it)"


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only audit of AI agent configuration")
    output = parser.add_mutually_exclusive_group()
    output.add_argument(
        "--json",
        action="store_true",
        help="output JSON instead of Markdown",
    )
    output.add_argument(
        "--relay",
        action="store_true",
        help="output the plain lines the skill relays: authority, scope, result, summary, and every ERROR and "
        "WARNING finding and every limitation and layering INFO finding",
    )
    parser.add_argument(
        "--provenance",
        action="store_true",
        help="also name the guidance each reported check derives from",
    )
    parser.add_argument(
        "--root",
        type=Path,
        help="repository root (defaults to the repository holding the current directory)",
    )
    args = parser.parse_args()
    if args.root is None:
        root, refusal = enclosing_checkout(Path.cwd())
    else:
        # A root holding `..` is resolved as the system opens it before a reader is bound to it, since the reader takes
        # a `..` in its tree's own path as text; any other spelling is kept as given.
        root = examined_root(args.root) if ".." in args.root.parts else args.root
        refusal = not_a_checkout(root)
    if refusal is not None:
        print(single_line(f"FAILED {refusal}"))
        return 1

    result = audit(root)
    sources = None
    if args.provenance:
        try:
            sources = reported_sources(result)
        except check_provenance.ProvenanceError as exc:
            print(single_line(f"FAILED {exc}"))
            return 1

    if args.json:
        # The JSON report is the report the user asked for in another form, for CI, not data a later step of the
        # skill reads, so the skill contract's "A script prints no JSON" leaves it as the report it is. The script
        # declares no EXIT_CONTRACT_EXEMPT, which would also lift the exit-code checks it keeps to.
        try:
            report = format_json(result, sources)
        except json_writer.JsonWriteRefused as exc:
            # A name the repository holds may hold what no JSON text can, such as one that is not UTF-8 on Linux,
            # which Python reads as a lone surrogate.
            print(single_line(f"FAILED the JSON report cannot hold a value the audit found: {exc}"))
            return 1
        print_report(report)
    elif args.relay:
        print_report(format_relay(result, sources))
    else:
        print_report(format_markdown(result, sources))

    return result.exit_code


if __name__ == "__main__":
    run_main(main)
